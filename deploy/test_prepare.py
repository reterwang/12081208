import subprocess

import pytest

from deploy.prepare import REQUIRED_INPUTS, UPSTREAM_ENTRYPOINTS, prepare


def git(directory, *arguments):
    return subprocess.check_output([
        "git", "-C", str(directory), "-c", "core.autocrlf=false", "-c", "core.ignorecase=false", "-c", "user.name=Fixture",
        "-c", "user.email=fixture@example.invalid", *arguments,
    ]).decode("utf-8").strip()


def write(directory, name, text):
    target = directory / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="")


def test_context_uses_only_regular_allowlisted_index_blobs_and_preserves_manual_files(tmp_path, monkeypatch):
    workspace, upstream = (tmp_path / folder for folder in ("workbench", "autoloop"))
    for directory in (workspace, upstream):
        directory.mkdir()
        git(directory, "init", "-q")
    for name in UPSTREAM_ENTRYPOINTS:
        write(upstream, name, "export {};\n")
    git(upstream, "add", "--", "bin", "host", "protocol")
    pinned = git(upstream, "commit-tree", git(upstream, "write-tree"), "-m", "synthetic upstream")
    for name in REQUIRED_INPUTS:
        write(workspace, name, f"AGENT_AUTOLOOP_COMMIT={pinned}\n" if name.endswith(".hub") else "sample\n")
    assets = {
        "middle_platform/web/workbench/style.css": "staged CSS\n",
        "middle_platform/web/workbench/icons/test.svg": "<svg/>\n",
        "middle_platform/web/workbench/fonts/Test.ttf": "synthetic font\n",
        "middle_platform/web/workbench/fonts/OFL-Test.txt": "synthetic license\n",
        "middle_platform/web/workbench/fonts/SOURCES.md": "synthetic font source\n",
    }
    for name, contents in assets.items():
        write(workspace, name, contents)
    write(workspace, "middle_platform/web/private-log.txt", "excluded even when indexed\n")
    git(workspace, "add", "--", "deploy", "middle_platform")
    write(workspace, "middle_platform/web/workbench/untracked.js", "excluded untracked JavaScript\n")
    write(workspace, "middle_platform/web/workbench/style.css", "excluded unstaged edit\n")

    target = workspace / "deploy/build-context"
    with monkeypatch.context() as temporary:
        temporary.setenv("GIT_INDEX_FILE", str(tmp_path / "wrong-index"))
        listing = prepare(upstream, pinned, workspace, target, dry_run=True)["files"]
    assert listing == sorted(REQUIRED_INPUTS | assets.keys())
    assert not target.exists()
    prepare(upstream, pinned, workspace, target)
    assert all((target / name).read_text(encoding="utf-8") == contents for name, contents in assets.items())
    assert not (target / "middle_platform/web/workbench/untracked.js").exists()
    assert (target / "autoloop.tar").is_file()
    prepare(upstream, pinned, workspace, target, force=True)

    write(target, "private.txt", "unrelated file\n")
    with pytest.raises(ValueError, match="unlisted entries"):
        prepare(upstream, pinned, workspace, target, force=True)
    assert (target / "private.txt").read_text(encoding="utf-8") == "unrelated file\n"

    blob = git(workspace, "rev-parse", ":middle_platform/web/workbench/style.css")
    case_alias = "middle_platform/web/workbench/STYLE.css"
    git(workspace, "update-index", "--add", "--cacheinfo", f"100644,{blob},{case_alias}")
    with pytest.raises(ValueError, match="case-insensitive filesystems"):
        prepare(upstream, pinned, workspace, target, dry_run=True)
    git(workspace, "update-index", "--force-remove", "--", case_alias)
    git(workspace, "update-index", "--add", "--cacheinfo", f"120000,{blob},middle_platform/web/workbench/linked.css")
    with pytest.raises(ValueError, match="regular, resolved Git index file"):
        prepare(upstream, pinned, workspace, target, dry_run=True)
