"""Prepare a Docker context from the Git index and a pinned upstream Git archive."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath


USER_CONFIG = {
    "upstream_dir": None,
    "upstream_commit": "c9ec4a187cab49627947e7e33db265ec143db3b8",
    "workspace": str(Path(__file__).resolve().parent.parent),
    "output_dir": "deploy/build-context",
    "force": False,
    "dry_run": False,
}

FIXED_INPUTS = {
    "deploy/Dockerfile.hub", "deploy/Dockerfile.trade", "deploy/bootstrap.mjs",
    "middle_platform/requirements.txt", "middle_platform/data/phone_catalog.json",
}
REQUIRED_INPUTS = FIXED_INPUTS | {
    "middle_platform/__init__.py", "middle_platform/server.py", "middle_platform/worker.py",
    "middle_platform/web/workbench/index.html",
}
APP_ROOT = PurePosixPath("middle_platform")
WEB_ASSETS = {
    APP_ROOT / "web": {".css", ".html", ".js"},
    APP_ROOT / "web/workbench": {".css", ".html", ".js"},
    APP_ROOT / "web/workbench/fonts": {".otf", ".ttf", ".woff", ".woff2"},
    APP_ROOT / "web/workbench/icons": {".svg"},
}
UPSTREAM_ENTRYPOINTS = {"bin/agent-autoloop.ts", "host/runtime.ts", "protocol/rules.ts"}
PORTABLE_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
WINDOWS_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", re.IGNORECASE)
GIT_CONTEXT_VARIABLES = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
}
MARKER = ".trade-build-context"
MANIFEST = "source-manifest.json"
ARCHIVE = "autoloop.tar"


def _git(directory, *arguments):
    environment = {name: value for name, value in os.environ.items() if name.upper() not in GIT_CONTEXT_VARIABLES}
    command = ["git", "--no-replace-objects", "-c", "core.longpaths=true", "-C", str(directory), *arguments]
    return subprocess.run(command, check=True, capture_output=True, env=environment).stdout


def _allowed(name):
    relative = PurePosixPath(name)
    if relative.as_posix() != name or not all(
            PORTABLE_PART.fullmatch(part) and not part.endswith(".") and not WINDOWS_DEVICE.fullmatch(part)
            for part in relative.parts):
        return False
    if name in FIXED_INPUTS or relative.parent == APP_ROOT and relative.suffix == ".py":
        return True
    if relative.parent == APP_ROOT / "web/workbench/fonts":
        if relative.name == "SOURCES.md" or relative.name.startswith("OFL-") and relative.suffix == ".txt":
            return True
    return relative.suffix in WEB_ASSETS.get(relative.parent, ())


def _staged_inputs(workspace):
    root = Path(_git(workspace, "rev-parse", "--show-toplevel").decode("utf-8").rstrip("\r\n")).resolve()
    if root != workspace:
        raise ValueError("workspace must be the root of the application Git repository")
    entries, folded_names = {}, {}
    for entry in _git(workspace, "ls-files", "--stage", "-z", "--", "deploy", "middle_platform").split(b"\0"):
        if not entry:
            continue
        metadata, raw_name = entry.split(b"\t", 1)
        name = raw_name.decode("utf-8")
        if not _allowed(name):
            continue
        mode, blob, stage = metadata.decode("ascii").split()
        if mode not in {"100644", "100755"} or stage != "0":
            raise ValueError(f"build input must be a regular, resolved Git index file: {name}")
        previous = folded_names.setdefault(name.casefold(), name)
        if previous != name:
            raise ValueError(f"build input paths collide on case-insensitive filesystems: {previous}, {name}")
        entries[name] = blob
    missing = REQUIRED_INPUTS - entries.keys()
    if missing:
        raise ValueError("commit or stage required build inputs: " + ", ".join(sorted(missing)))
    return dict(sorted(entries.items()))


def _target_path(workspace, requested):
    path = workspace / Path(requested).expanduser()
    target = path.resolve()
    if target != path or not target.is_relative_to(workspace / "deploy") or target.name != "build-context":
        raise ValueError("build context must be an unlinked build-context directory inside workspace deploy/")
    return target


def _digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _archive_check(archive):
    names = set()
    with tarfile.open(archive, "r:") as bundle:
        for item in bundle:
            relative = PurePosixPath(item.name)
            if (not (item.isfile() or item.isdir()) or relative.is_absolute() or ".." in relative.parts
                    or "\\" in item.name or ":" in item.name):
                raise ValueError("upstream archive contains a link or unsafe path")
            if item.isfile():
                names.add(relative.as_posix())
    if UPSTREAM_ENTRYPOINTS - names:
        raise ValueError("upstream archive is missing AutoLoop entrypoints")


def _replacement_entries(target, force):
    if target.resolve() != target or target.is_symlink() or target.exists() and not target.is_dir():
        raise ValueError("build context must be an unlinked directory")
    if not target.exists():
        return None
    pending = list(target.iterdir())
    if not pending:
        return [], []
    if not force:
        raise ValueError("build context exists; use --force to replace an unchanged generated context")
    files, directories = {}, set()
    while pending:
        path = pending.pop()
        metadata = path.lstat()
        if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("refusing to replace a build context containing a link")
        if stat.S_ISDIR(metadata.st_mode):
            directories.add(path)
            pending.extend(path.iterdir())
        elif stat.S_ISREG(metadata.st_mode):
            files[path.relative_to(target).as_posix()] = path
        else:
            raise ValueError("refusing to replace a build context containing a non-regular entry")
    if MARKER not in files or MANIFEST not in files or files[MARKER].read_text(encoding="utf-8") != "trade-automation\n":
        raise ValueError("refusing to replace an unrecognized build context")
    payload = json.loads(files[MANIFEST].read_text(encoding="utf-8"))
    hashes = payload.get("files") if isinstance(payload, dict) and payload.get("project") == "trade-automation" else None
    if not isinstance(hashes, dict) or not hashes or not all(_allowed(name) for name in hashes):
        raise ValueError("refusing to replace a build context with an invalid manifest")
    expected = {**hashes, ARCHIVE: payload.get("upstream_archive_sha256")}
    expected_files = {*expected, MARKER, MANIFEST}
    expected_dirs = {target / parent for name in expected for parent in PurePosixPath(name).parents if parent.parts}
    if files.keys() != expected_files or directories != expected_dirs:
        raise ValueError("refusing to replace a build context containing unlisted entries")
    if any(_digest(files[name]) != digest for name, digest in expected.items()):
        raise ValueError("refusing to replace a modified build context")
    return files.values(), sorted(directories, key=lambda path: len(path.parts), reverse=True)


def prepare(upstream_dir: str | Path, upstream_commit: str, workspace: str | Path,
            output_dir: str | Path, *, force: bool = False, dry_run: bool = False) -> dict:
    if not upstream_dir:
        raise ValueError("an explicit external --upstream-dir is required")
    if not re.fullmatch(r"[0-9a-f]{40}", upstream_commit):
        raise ValueError("a full pinned upstream commit is required")
    workspace = Path(workspace).expanduser().resolve(strict=True)
    upstream_dir = Path(upstream_dir).expanduser().resolve(strict=True)
    output_dir = _target_path(workspace, output_dir)
    if upstream_dir.is_relative_to(workspace) or workspace.is_relative_to(upstream_dir):
        raise ValueError("the AutoLoop checkout must be separate from the application workspace")
    upstream_root = Path(_git(upstream_dir, "rev-parse", "--show-toplevel").decode("utf-8").rstrip("\r\n")).resolve()
    if upstream_root != upstream_dir:
        raise ValueError("--upstream-dir must be the root of the external AutoLoop checkout")
    actual_commit = _git(upstream_dir, "rev-parse", "--verify", upstream_commit + "^{commit}").decode("ascii").strip()
    if actual_commit != upstream_commit:
        raise ValueError("a full pinned upstream commit is required")
    entries = _staged_inputs(workspace)
    hub_file = _git(workspace, "cat-file", "blob", entries["deploy/Dockerfile.hub"]).decode("utf-8")
    if "AGENT_AUTOLOOP_COMMIT=" + actual_commit not in hub_file:
        raise ValueError("upstream commit differs from the pinned hub image")
    _replacement_entries(output_dir, force)
    if dry_run:
        return {"upstream_commit": actual_commit, "output_dir": str(output_dir),
                "files": list(entries), "dry_run": True}
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".context-", dir=output_dir.parent) as temporary:
        staging = Path(temporary).resolve() / "build-context"
        staging.mkdir()
        archive = staging / ARCHIVE
        _git(upstream_dir, "archive", "--format=tar", "--output=" + str(archive), actual_commit)
        _archive_check(archive)
        manifest = {"project": "trade-automation", "upstream_commit": actual_commit,
                    "upstream_archive_sha256": _digest(archive), "files": {}}
        for name, blob in entries.items():
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = _git(workspace, "cat-file", "blob", blob)
            target.write_bytes(data)
            manifest["files"][name] = hashlib.sha256(data).hexdigest()
        (staging / MARKER).write_text("trade-automation\n", encoding="utf-8", newline="\n")
        (staging / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8", newline="\n")
        existing = _replacement_entries(output_dir, force)
        if existing is not None:
            files, directories = existing
            for path in files:
                path.unlink()
            for path in directories:
                path.rmdir()
            output_dir.rmdir()
        staging.rename(output_dir)
    return {"upstream_commit": actual_commit, "output_dir": str(output_dir), "file_count": len(entries),
            "upstream_archive_sha256": manifest["upstream_archive_sha256"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("upstream-dir", "upstream-commit", "workspace", "output-dir"):
        parser.add_argument("--" + option, default=USER_CONFIG[option.replace("-", "_")])
    parser.add_argument("--force", action=argparse.BooleanOptionalAction, default=USER_CONFIG["force"])
    parser.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=USER_CONFIG["dry_run"])
    arguments = parser.parse_args(argv)
    if not arguments.upstream_dir:
        parser.error("--upstream-dir must name a separate AutoLoop checkout")
    result = prepare(arguments.upstream_dir, arguments.upstream_commit, arguments.workspace, arguments.output_dir,
                     force=arguments.force, dry_run=arguments.dry_run)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
