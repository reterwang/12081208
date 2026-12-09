from pathlib import Path

import pytest

import patch_scrm_release as patcher


def source_text():
    return (patcher.IMPORT_AFTER + "\n\n"
        "def trade_inbox_local_read_only():\n    return True\n\n\n"
        "def trade_inbox_local_test_quote():\n    return True\n\n\n"
        "def validate_trade_inbox_local_options():\n    return None\n\n\n"
        "def trade_inbox_local_db():\n    return 'existing-db'\n\n\n"
        "def validate_trade_inbox_local_instance():\n    return 'reviewed-instance'\n\n\n"
        "def trade_inbox_local_quote_authorized():\n    return True\n\n\n"
        "def trade_inbox_connected_client():\n    return 'existing-client'\n\n\n"
        "def wecom_test_quote_executor():\n    return 'reviewed-executor'\n\n\n"
        "class CallbackHandler:\n    def do_POST(self):\n"
        "        unchanged_before = 'synthetic-private-content'\n" + patcher.POST_AFTER
        + "        if trade_inbox_enabled(CONFIG):\n" + patcher.ROUTES_AFTER
        + "                            '/unchanged-route'}:\n                return\n"
        + patcher.QUOTE_GATE_AFTER + "            if True:\n" + patcher.DISPATCH_AFTER
        + "        unchanged_after = True\n\n\n"
        "if __name__ == '__main__':\n" + patcher.OPTIONS_AFTER + "    unchanged_startup = True\n")


def original_text(source):
    ranges = patcher.function_ranges(source)
    edits = []
    for name in patcher.NEW_FUNCTIONS:
        start, end = ranges[name]
        edits.append((start, end + 2, ""))
    for name in patcher.REPLACED_FUNCTIONS:
        edits.append((*ranges[name], f"def {name}():\n    return 'old-reviewed-release'\n"))
    result = source
    for start, end, replacement in sorted(edits, reverse=True):
        result = result[:start] + replacement + result[end:]
    for before, after in patcher.EXACT_CHANGES:
        assert result.count(after) == 1
        result = result.replace(after, before)
    return result


@pytest.fixture
def files(tmp_path):
    source, target = tmp_path / "source.py", tmp_path / "release.py"
    content = source_text()
    source.write_bytes(content.encode("utf-8"))
    target.write_bytes(original_text(content).encode("utf-8"))
    return source, target, tmp_path / "backups"


def test_dry_run_is_default_and_prints_only_hash_count_metadata(files, capsys):
    source, target, backups = files
    before = target.read_bytes()
    assert patcher.main(["--source-file", str(source), "--target-file", str(target),
                         "--expected-sha256", patcher.digest(before), "--backup-dir", str(backups)]) == 0
    output = capsys.readouterr().out
    assert '"mode": "dry-run"' in output and '"audited_changed_functions": 6' in output
    assert "synthetic-private-content" not in output
    assert target.read_bytes() == before and not backups.exists()


def test_apply_reconstructs_source_exactly_and_preserves_original_backup(files):
    source, target, backups = files
    before = target.read_bytes()
    report = patcher.patch_release(source, target, patcher.digest(before), backups, apply=True)
    assert target.read_bytes() == source.read_bytes()
    assert Path(report["backup_file"]).read_bytes() == before
    assert report["after_sha256"] == patcher.digest(source.read_bytes())
    assert len(list(backups.iterdir())) == 1


def test_unknown_hash_refuses_all_writes(files):
    source, target, backups = files
    before = target.read_bytes()
    with pytest.raises(ValueError, match="target SHA256 differs"):
        patcher.patch_release(source, target, "0" * 64, backups, apply=True)
    assert target.read_bytes() == before and not backups.exists()


@pytest.mark.parametrize("changed_side", ["source", "target"])
def test_unknown_changes_are_rejected_even_with_current_hash(files, changed_side):
    source, target, backups = files
    changed = source if changed_side == "source" else target
    changed.write_bytes(changed.read_bytes() + b"\nunknown_global = True\n")
    before = target.read_bytes()
    with pytest.raises(ValueError, match="unreviewed changes remain"):
        patcher.patch_release(source, target, patcher.digest(before), backups, apply=True)
    assert target.read_bytes() == before and not backups.exists()


@pytest.mark.parametrize("backups", ["", "relative-backup"])
def test_apply_requires_explicit_absolute_backup_directory(files, backups):
    source, target, _ = files
    before = target.read_bytes()
    with pytest.raises(ValueError, match="backup_dir"):
        patcher.patch_release(source, target, patcher.digest(before), backups, apply=True)
    assert target.read_bytes() == before


def test_line_endings_may_normalize_to_source_lf(files):
    source, target, backups = files
    before = target.read_bytes().replace(b"\n", b"\r\n")
    target.write_bytes(before)
    report = patcher.patch_release(source, target, patcher.digest(before), backups, apply=True)
    assert target.read_bytes() == source.read_bytes()
    assert Path(report["backup_file"]).read_bytes() == before


def test_real_workspace_source_can_be_patched_in_temporary_files_only(tmp_path):
    workspace_source = Path(patcher.USER_CONFIG["source_file"])
    source = workspace_source.read_bytes()
    temporary_source, temporary_target = tmp_path / "source.py", tmp_path / "release.py"
    temporary_source.write_bytes(source)
    temporary_target.write_bytes(original_text(patcher.normalized(source)).encode("utf-8"))
    before = temporary_target.read_bytes()
    backup_dir = tmp_path / "backup"
    planned = patcher.patch_release(temporary_source, temporary_target, patcher.digest(before), backup_dir)
    assert planned["mode"] == "dry-run" and planned["exact_fragments"] == 6
    assert temporary_target.read_bytes() == before and not backup_dir.exists()
    result = patcher.patch_release(temporary_source, temporary_target, patcher.digest(before), backup_dir, apply=True)
    assert temporary_target.read_bytes() == patcher.normalized(source).encode("utf-8")
    assert Path(result["backup_file"]).read_bytes() == before
    assert workspace_source.read_bytes() == source


def test_modified_exact_post_gate_is_not_treated_as_an_approved_function_replacement(files):
    source, target, backups = files
    before = target.read_bytes().replace(b'"/wecom"', b'"/unknown-route"', 1)
    target.write_bytes(before)
    with pytest.raises(ValueError, match="reviewed exact"):
        patcher.patch_release(source, target, patcher.digest(before), backups, apply=True)
    assert target.read_bytes() == before and not backups.exists()


@pytest.mark.parametrize("fragment", [patcher.ROUTES_BEFORE, patcher.QUOTE_GATE_BEFORE, patcher.DISPATCH_BEFORE])
def test_modified_inspection_route_fragments_are_rejected(files, fragment):
    source, target, backups = files
    changed = fragment.replace("WECOM_TEST_QUOTE_PATH", "WECOM_UNREVIEWED_PATH").replace("executor.send(", "executor.inspect(")
    before = target.read_bytes().replace(fragment.encode("utf-8"), changed.encode("utf-8"))
    target.write_bytes(before)
    with pytest.raises(ValueError, match="reviewed exact"):
        patcher.patch_release(source, target, patcher.digest(before), backups, apply=True)
    assert target.read_bytes() == before and not backups.exists()
