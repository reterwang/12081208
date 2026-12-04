from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import state_backup


class StateBackupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.runtime = self.root / "runtime"
        self.data = self.root / "state"
        self.frontend = self.root / "frontend"
        self.output = self.root / "backups"
        for directory in (self.runtime, self.data, self.frontend):
            directory.mkdir()
        for name in state_backup.DATABASES:
            with contextlib.closing(sqlite3.connect(self.data / name)) as connection, connection:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("CREATE TABLE records (scope TEXT, id INTEGER, body BLOB, PRIMARY KEY (scope,id))")
                connection.execute("INSERT INTO records VALUES ('synthetic-private-id',1,?)", (b"synthetic-private-content",))
        self.key = self.root / "source.key"
        self.key.write_text("synthetic-secret-never-print", encoding="utf-8")
        self.params = self.runtime / "params.json"
        self.params.write_text(json.dumps({"Q13_SOURCE_KEY_FILE": str(self.key)}), encoding="utf-8")
        self.roles = self.runtime / "roles.json"
        self.roles.write_text('{"members":{"synthetic-private-id":"merchant"}}', encoding="utf-8")
        self.deployment = self.runtime / "backend.settings.json"
        self.deployment.write_text(json.dumps({
            "environment": {"TRADE_DATA_DIR": str(self.data), "TRADE_SCOPE": "synthetic-scope",
                            "TRADE_API_KEY_FILE": str(self.key)},
            "authorized_route_params_file": str(self.params), "test_member_roles": {"file": self.roles.name},
        }), encoding="utf-8")
        (self.runtime / "group_rule_settings_backend.py").write_text("synthetic wrapper", encoding="utf-8")
        (self.root / "instance.json").write_text("{}", encoding="utf-8")
        (self.data / ".q13-acceptance").write_text("synthetic marker", encoding="utf-8")
        (self.data / ".q13-inventory-adoption").write_text("synthetic adoption", encoding="utf-8")
        (self.frontend / "remember-login.key").write_bytes(b"synthetic-remember-private-key")
        self.unrelated_log = self.runtime / "private.log"
        self.unrelated_log.write_text("must not copy recursively", encoding="utf-8")

    def make_backup(self):
        return state_backup.backup(self.deployment, self.frontend, self.output)

    def test_dry_run_does_not_open_databases_write_or_print_private_data(self):
        with patch.dict(state_backup.USER_CONFIG, {"extra_files": ()}):
            with patch.object(state_backup.sqlite3, "connect", side_effect=AssertionError("No database read expected")):
                with contextlib.redirect_stdout(io.StringIO()) as captured:
                    result = state_backup.main(["--deployment-file", str(self.deployment),
                                                "--frontend-dir", str(self.frontend), "--output-root", str(self.output)])
        self.assertEqual(result, 0)
        self.assertFalse(self.output.exists())
        self.assertEqual(json.loads(captured.getvalue())["mode"], "dry-run")
        self.assertNotIn("synthetic-secret", captured.getvalue())
        self.assertNotIn("synthetic-private", captured.getvalue())

    def test_backup_is_complete_integral_and_referenced_files_only(self):
        receipt_path = self.make_backup()
        receipt = state_backup.read_json(receipt_path)
        self.assertEqual(receipt["scope"], "synthetic-scope")
        self.assertEqual(len(receipt["databases"]), 2)
        self.assertTrue(state_backup.verify(self.data, receipt_path)["ok"])
        saved_files = {entry["source"]: entry for entry in receipt["files"]}
        self.assertIn(str(self.key.resolve()), saved_files)
        self.assertIn(str((self.frontend / "remember-login.key").resolve()), saved_files)
        self.assertNotIn(str(self.unrelated_log.resolve()), saved_files)
        for saved in receipt["files"]:
            self.assertEqual(state_backup.file_digest(saved["source"]), state_backup.file_digest(saved["backup"]))
        for saved in receipt["databases"]:
            with state_backup.readonly(saved["backup"]) as connection:
                state_backup.quick_check(connection)
                self.assertEqual(state_backup.database_summary(connection), saved["tables"])
        serialized = receipt_path.read_text(encoding="utf-8")
        self.assertNotIn("synthetic-secret-never-print", serialized)
        self.assertNotIn("synthetic-private-content", serialized)

    def test_verify_allows_new_rows_and_columns_but_rejects_rewrites_and_deletes(self):
        receipt = self.make_backup()
        database = self.data / state_backup.DATABASES[0]
        with contextlib.closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("INSERT INTO records VALUES ('synthetic-private-id',2,'appended')")
            connection.execute("ALTER TABLE records ADD COLUMN extra TEXT")
        report = state_backup.verify(self.data, receipt)
        self.assertTrue(report["ok"])
        self.assertEqual(report["databases"][0]["tables"][0]["added_rows"], 1)
        with contextlib.closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("UPDATE records SET body='rewritten' WHERE id=1")
        report = state_backup.verify(self.data, receipt)
        self.assertFalse(report["ok"])
        self.assertEqual(report["databases"][0]["tables"][0]["changed_rows"], 1)
        with contextlib.closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("DELETE FROM records WHERE id=1")
        report = state_backup.verify(self.data, receipt)
        self.assertFalse(report["ok"])
        self.assertEqual(report["databases"][0]["tables"][0]["missing_rows"], 1)

    def test_wal_backup_contains_committed_rows_without_source_changes(self):
        database = self.data / state_backup.DATABASES[0]
        writer = sqlite3.connect(database)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO records VALUES ('synthetic-private-id',2,'committed-in-wal')")
        writer.commit()
        before = database.read_bytes()
        receipt = state_backup.read_json(self.make_backup())
        self.assertEqual(receipt["databases"][0]["tables"][0]["count"], 2)
        self.assertEqual(database.read_bytes(), before)

    def test_cli_verification_reports_only_summary_and_nonzero_failure(self):
        receipt = self.make_backup()
        with contextlib.closing(sqlite3.connect(self.data / state_backup.DATABASES[1])) as connection, connection:
            connection.execute("DELETE FROM records")
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            result = state_backup.main(["--verify", str(receipt), "--source", str(self.data)])
        self.assertEqual(result, 1)
        self.assertFalse(json.loads(captured.getvalue())["ok"])
        self.assertNotIn("synthetic-private", captured.getvalue())
        self.assertNotIn("synthetic-secret", captured.getvalue())


if __name__ == "__main__":
    unittest.main()
