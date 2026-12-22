"""Offline acceptance for copying the local reply runtime."""

import hashlib
import json
from pathlib import Path

import pytest

import configure_local_reply
import start_workbench


@pytest.mark.parametrize("apply", [False, True])
def test_prepare_includes_remediation_without_enabling_patrol(tmp_path, monkeypatch, capsys, apply):
    runtime = tmp_path / "main-runtime"
    runtime.mkdir()
    deployment = runtime / "deployment.json"
    initial = {
        "source_commit": "a" * 40,
        "backend_port": 19484,
        "ui_port": 19483,
        "frontend": {},
    }
    deployment.write_text(json.dumps(initial), encoding="utf-8")
    inventory = tmp_path / "sample-inventory.json"
    inventory.write_text(json.dumps({"products": []}), encoding="utf-8")
    roles = tmp_path / "reviewed-roles.json"
    roles.write_text(json.dumps({"members": {
        "synthetic-employee": "employee",
        "synthetic-merchant": "merchant",
    }}), encoding="utf-8")
    values = {
        "source_commit": initial["source_commit"],
        "inventory_file": str(inventory),
        "inventory_sha256": hashlib.sha256(inventory.read_bytes()).hexdigest(),
        "roles_file": str(roles),
        "quote_key_file": "",
    }
    for name, value in values.items():
        monkeypatch.setitem(configure_local_reply.USER_CONFIG, name, value)

    configure_local_reply.prepare(str(tmp_path), apply)

    saved = json.loads(deployment.read_text(encoding="utf-8"))
    assert "local_patrol" not in saved
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == ("prepared" if apply else "planned")
    assert report["ordinary_sends_enabled"] is False
    assert report["employee_count"] == report["merchant_count"] == 1
    if apply:
        assert saved["local_reply"]["enabled"] is True
        assert saved["frontend"]["local_admin_auto_login_enabled"] is True
        assert (runtime / "local-test-quote.key").is_file()
        assert "local_posting_remediation.py" in configure_local_reply.RUNTIME_FILES
        for filename in configure_local_reply.RUNTIME_FILES:
            source = Path(configure_local_reply.__file__).with_name(filename)
            assert (runtime / filename).read_bytes() == source.read_bytes()
    else:
        assert saved == initial
        assert set(path.name for path in runtime.iterdir()) == {"deployment.json"}


@pytest.mark.parametrize("local,doris,entry", [
    (None, True, "main_backend.py"),
    (False, True, "main_backend.py"),
    (1, True, "main_backend.py"),
    (True, None, "local_reply_backend.py"),
    (True, False, "local_reply_backend.py"),
    (True, 1, "local_reply_backend.py"),
    (True, "true", "local_reply_backend.py"),
])
def test_non_doris_commands_keep_original_switches(tmp_path, local, doris, entry):
    config = {"alliance_onsale": {"enabled": True}, "alliance_shortlink": {"enabled": True}}
    if local is not None:
        config["local_reply"] = {"enabled": local}
    if doris is not None:
        config["doris"] = {"enabled": doris}
    path = tmp_path / "deployment.json"
    backend, ui = start_workbench.commands(path, config, "python")
    assert backend == ["python", "-u", "-B", "-X", "utf8", str(tmp_path / entry), "--config", str(path)]
    assert ui == ["python", "-u", "-B", "-X", "utf8", str(tmp_path / "local_admin_ui.py"), "--config", str(path)]


def test_explicit_doris_uses_the_installed_scripts_without_other_switches(tmp_path):
    for source in configure_local_reply.DORIS_RUNTIME_SOURCES:
        assert source.is_file()
        (tmp_path / source.name).touch()
    config = {"local_reply": {"enabled": True}, "doris": {"enabled": True}}
    path = tmp_path / "deployment.json"
    backend, ui = start_workbench.commands(path, config, "python")
    assert backend == ["python", "-u", "-B", "-X", "utf8", str(tmp_path / "excel_reply_backend.py"), "--config", str(path)]
    assert ui == ["python", "-u", "-B", "-X", "utf8", str(tmp_path / "local_admin_ui.py"), "--config", str(path)]
    assert config == {"local_reply": {"enabled": True}, "doris": {"enabled": True}}


@pytest.mark.parametrize("missing", ["excel_reply_backend.py", "excel_inventory.py", "local_reply_backend.py",
                                      "main_backend.py", "sample_inventory.py", "wecom_members.py",
                                      "local_admin_ui.py", "local_posting_remediation.py"])
def test_doris_missing_script_stops_before_startup(tmp_path, missing, monkeypatch):
    for source in configure_local_reply.DORIS_RUNTIME_SOURCES:
        if source.name != missing:
            (tmp_path / source.name).touch()
    config = {"local_reply": {"enabled": True}, "doris": {"enabled": True}, "local_patrol": {"enabled": True}}
    path = tmp_path / "deployment.json"
    monkeypatch.setattr(start_workbench, "read_config", lambda filename: (path, config, tmp_path, "python"))
    monkeypatch.setattr(start_workbench, "port_open", lambda port: pytest.fail("unexpected port check"))
    with pytest.raises(ValueError, match=missing):
        start_workbench.start(path, 1)


def test_doris_dry_run_reports_missing_scripts(tmp_path, monkeypatch, capsys):
    config = {"local_reply": {"enabled": True}, "doris": {"enabled": True}}
    path = tmp_path / "deployment.json"
    monkeypatch.setattr(start_workbench, "read_config", lambda filename: (path, config, tmp_path, "python"))
    monkeypatch.setattr(start_workbench.sys, "argv", ["start_workbench.py", "--config", str(path)])
    with pytest.raises(SystemExit) as error:
        start_workbench.main()
    assert error.value.code == 1
    output = capsys.readouterr()
    assert not output.out and "excel_reply_backend.py" in output.err and "excel_inventory.py" in output.err


def test_sample_prepare_never_overwrites_existing_doris_deployment(tmp_path, monkeypatch):
    runtime = tmp_path / "main-runtime"
    runtime.mkdir()
    deployment = runtime / "deployment.json"
    config = {"source_commit": "a" * 40, "backend_port": 19484, "ui_port": 19483,
              "local_reply": {"enabled": False}, "doris": {"enabled": True}}
    deployment.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setitem(configure_local_reply.USER_CONFIG, "source_commit", config["source_commit"])
    with pytest.raises(ValueError, match="Doris"):
        configure_local_reply.prepare(str(tmp_path), True)
    assert list(runtime.iterdir()) == [deployment]
    assert json.loads(deployment.read_text(encoding="utf-8")) == config
