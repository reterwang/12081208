"""Offline acceptance for copying the local reply runtime."""

import hashlib
import json
from pathlib import Path

import pytest

import configure_local_reply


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
