"""Verify release identity and additive migrations without live services."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest

import wecom_customer_service_demo as app


def test_verified_source_release_overrides_stale_local_version(tmp_path, monkeypatch):
    (tmp_path / "scrm_source_release.json").write_text(json.dumps({"version": "1.0.106"}), encoding="utf-8")
    monkeypatch.setattr(app, "SOURCE_DIR", tmp_path)
    monkeypatch.setattr(app, "IS_FROZEN", False)
    assert app.normalize_runtime_config({"app_version": "1.0.86"})["app_version"] == "1.0.106"


@pytest.mark.parametrize("metadata", [{}, {"version": "1.0.106-extra"}, {"version": 106}, {"version": "1.0"}])
def test_invalid_source_release_uses_code_history(tmp_path, monkeypatch, metadata):
    (tmp_path / "scrm_source_release.json").write_text(json.dumps(metadata), encoding="utf-8")
    monkeypatch.setattr(app, "SOURCE_DIR", tmp_path)
    monkeypatch.setattr(app, "IS_FROZEN", False)
    assert app.normalize_runtime_config({})["app_version"] == app.VERSION_HISTORY[0]["version"]


def test_frozen_version_still_comes_from_packaged_configuration(tmp_path, monkeypatch):
    (tmp_path / "scrm_source_release.json").write_text(json.dumps({"version": "9.9.9"}), encoding="utf-8")
    monkeypatch.setattr(app, "SOURCE_DIR", tmp_path)
    monkeypatch.setattr(app, "IS_FROZEN", True)
    configured = app.normalize_runtime_config({"app_version": "1.0.1"})
    assert app.pin_packaged_runtime_config(configured, {"app_version": "1.0.106"}, True)["app_version"] == "1.0.106"


def test_original_106_database_accepts_personal_additions_without_losing_messages(tmp_path, monkeypatch):
    schema = app.SCHEMA_PATH.read_text(encoding="utf-8")
    schema = schema.replace("    task_json TEXT,\n", "").replace("    handoff_key TEXT,\n", "")
    before, separator, remainder = schema.partition("CREATE TABLE IF NOT EXISTS personal_callback_handoffs (")
    assert separator
    schema = before + remainder.partition(");")[2]
    database = tmp_path / "migration.sqlite"
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.executescript(schema)
        connection.execute("INSERT INTO conversations (conversation_id,conversation_type,created_at,updated_at) VALUES (?,?,?,?)",
                           ("PS:wxid_fixture:wxid_peer", "private", 1, 1))
        connection.execute("INSERT INTO messages (message_id,conversation_id,conversation_type,content,received_at,raw_json,created_at) "
                           "VALUES (?,?,?,?,?,?,?)", ("fixture-id", "PS:wxid_fixture:wxid_peer", "private", "synthetic", 1, "{}", 1))
    monkeypatch.setattr(app, "DB_PATH", database)
    app.ensure_database()
    app.ensure_database()
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT content FROM messages WHERE message_id='fixture-id'").fetchone()[0] == "synthetic"
        columns = {entry[1] for entry in connection.execute("PRAGMA table_info(reply_records)")}
        assert {"task_json", "handoff_key"} <= columns
        assert connection.execute("SELECT COUNT(*) FROM personal_callback_handoffs").fetchone()[0] == 0


def test_source_identity_matches_verified_original_program():
    release = json.loads((Path(app.__file__).parent / "scrm_source_release.json").read_text(encoding="utf-8"))
    assert release["version"] == "1.0.106"
    assert release["original_binary_sha256"] == "424cf577f5d6d94b45f33355e268578fdef176d33d2d59b2c67f48df9a36760e"
