from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path


USER_CONFIG = {
    "deployment_file": "",
    "frontend_dir": "",
    "output_root": "",
    "extra_files": (),
    "backup": False,
    "timeout_seconds": 10.0,
}
DATABASES = ("trade.sqlite3", "workbench-management.sqlite3")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def identifier(name):
    return '"' + name.replace('"', '""') + '"'


def json_value(value):
    if isinstance(value, bytes):
        return {"sqlite_blob_hex": value.hex()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    return value


def canonical(value):
    return json.dumps(json_value(value), ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


@contextmanager
def readonly(path, timeout=USER_CONFIG["timeout_seconds"]):
    connection = sqlite3.connect(Path(path).resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=timeout)
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        yield connection
    finally:
        connection.rollback()
        connection.close()


def quick_check(connection):
    if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite quick_check failed")


def table_summary(connection, name, columns=None):
    information = connection.execute("PRAGMA table_info(" + identifier(name) + ")").fetchall()
    available = [column[1] for column in information]
    primary_key = [column[1] for column in sorted(information, key=lambda column: column[5]) if column[5]]
    if not primary_key or columns is not None and not set(columns) <= set(available):
        raise ValueError("A preserved table requires its original columns and a primary key")
    columns = available if columns is None else columns
    positions = [columns.index(column) for column in primary_key]
    statement = "SELECT " + ",".join(map(identifier, columns)) + " FROM " + identifier(name)
    statement += " ORDER BY " + ",".join(map(identifier, primary_key))
    rows, digest = [], hashlib.sha256()
    for row in connection.execute(statement):
        serialized = canonical(row)
        digest.update(len(serialized).to_bytes(8, "big"))
        digest.update(serialized)
        rows.append({"key": json_value([row[position] for position in positions]),
                     "sha256": hashlib.sha256(serialized).hexdigest()})
    return {"name": name, "columns": columns, "primary_key": primary_key,
            "count": len(rows), "sha256": digest.hexdigest(), "rows": rows}


def database_summary(connection):
    names = connection.execute("SELECT name FROM sqlite_master WHERE type='table' "
                               "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    return [table_summary(connection, name) for name, in names]


def plan(deployment_file, frontend_dir, extra_files=()):
    if not Path(deployment_file).is_absolute() or not Path(frontend_dir).is_absolute():
        raise ValueError("Explicit absolute deployment_file and frontend_dir paths are required")
    deployment_file = Path(deployment_file).resolve(strict=True)
    deployment = read_json(deployment_file)
    environment = deployment["environment"]
    data_dir = Path(environment["TRADE_DATA_DIR"])
    if not data_dir.is_absolute() or not isinstance(environment["TRADE_SCOPE"], str):
        raise ValueError("An absolute existing data directory and scope are required")
    data_dir = data_dir.resolve(strict=True)
    database_paths = [data_dir / name for name in DATABASES]
    if any(not path.is_file() or path.is_symlink() for path in database_paths):
        raise ValueError("Both original databases must exist without symlinks")
    files = [deployment_file]

    def add_reference(value, base, required=True):
        path = Path(value)
        path = (path if path.is_absolute() else base / path).resolve(strict=required)
        if not path.exists() and not required:
            return
        if not path.is_file() or path.suffix.lower() in {".sqlite3", ".sqlite", ".db", ".log"}:
            raise ValueError("Private references must be individual configuration or credential files")
        files.append(path)

    runtime_dir = deployment_file.parent
    for path in (runtime_dir / "group_rule_settings_backend.py", runtime_dir.parent / "instance.json",
                 data_dir / ".q13-acceptance", data_dir / ".q13-inventory-adoption",
                 Path(frontend_dir).resolve() / "remember-login.key"):
        add_reference(path, runtime_dir, required=False)
    for name, value in environment.items():
        if name.endswith("_FILE") and isinstance(value, str) and value:
            add_reference(value, runtime_dir)
    params_path = deployment.get("authorized_route_params_file")
    if params_path:
        add_reference(params_path, runtime_dir)
        params_path = (runtime_dir / params_path).resolve(strict=True)
        for name, value in read_json(params_path).items():
            if name.endswith("_FILE") and isinstance(value, str) and value:
                add_reference(value, params_path.parent)
    roles = deployment.get("test_member_roles", {})
    if isinstance(roles, dict) and roles.get("file"):
        add_reference(roles["file"], runtime_dir)
    for path in extra_files:
        add_reference(path, runtime_dir)
    unique_files = sorted(set(files), key=str)
    return {"scope": environment["TRADE_SCOPE"], "databases": database_paths, "files": unique_files}


def backup(deployment_file, frontend_dir, output_root, extra_files=(), timeout=USER_CONFIG["timeout_seconds"]):
    if not Path(output_root).is_absolute():
        raise ValueError("An explicit absolute output_root is required")
    planned = plan(deployment_file, frontend_dir, extra_files)
    directory = Path(output_root).resolve() / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    directory.mkdir(parents=True, mode=0o700, exist_ok=False)
    database_dir, private_dir = directory / "databases", directory / "private_files"
    database_dir.mkdir(mode=0o700)
    private_dir.mkdir(mode=0o700)
    receipt = {"version": 1, "created_at": datetime.now(timezone.utc).isoformat(), "scope": planned["scope"],
               "consistency": "Per-database read snapshots; callers must stop writers for cross-database consistency.",
               "databases": [], "files": []}
    with ExitStack() as stack:
        sources = [(path, stack.enter_context(readonly(path, timeout))) for path in planned["databases"]]
        for source, connection in sources:
            quick_check(connection)
            tables = database_summary(connection)
            target = database_dir / source.name
            destination = sqlite3.connect(target, timeout=timeout)
            try:
                connection.backup(destination)
            finally:
                destination.close()
            with readonly(target, timeout) as checked:
                quick_check(checked)
                if database_summary(checked) != tables:
                    raise ValueError("Backup differs from its source snapshot")
            receipt["databases"].append({"source": str(source), "backup": str(target),
                                         "quick_check": "ok", "tables": tables})
        for position, source in enumerate(planned["files"], start=1):
            target = private_dir / (str(position).zfill(3) + "_" + source.name)
            before = file_digest(source)
            shutil.copy2(source, target)
            if file_digest(source) != before or file_digest(target) != before:
                raise ValueError("A private referenced file changed during backup")
            receipt["files"].append({"source": str(source), "backup": str(target),
                                      "bytes": target.stat().st_size, "sha256": before})
    receipt_path = directory / "receipt.json"
    temporary = directory / "receipt.json.tmp"
    temporary.write_text(json.dumps(receipt, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, receipt_path)
    return receipt_path


def verify(source, receipt, timeout=USER_CONFIG["timeout_seconds"]):
    receipt = read_json(receipt) if not isinstance(receipt, dict) else receipt
    if receipt.get("version") != 1:
        raise ValueError("Unsupported backup receipt version")
    report = {"ok": True, "databases": []}
    for saved in receipt["databases"]:
        database_path = Path(source) / Path(saved["source"]).name if source is not None else Path(saved["source"])
        checked = {"name": database_path.name, "ok": True, "tables": []}
        with readonly(database_path, timeout) as connection:
            quick_check(connection)
            for table in saved["tables"]:
                item = {"name": table["name"], "before_count": table["count"]}
                try:
                    current = table_summary(connection, table["name"], table["columns"])
                    before = {canonical(row["key"]): row["sha256"] for row in table["rows"]}
                    after = {canonical(row["key"]): row["sha256"] for row in current["rows"]}
                    missing = len(before.keys() - after.keys())
                    changed = sum(after[key] != digest for key, digest in before.items() if key in after)
                    item.update(after_count=current["count"], missing_rows=missing, changed_rows=changed,
                                added_rows=len(after.keys() - before.keys()),
                                ok=not missing and not changed and current["primary_key"] == table["primary_key"])
                except (ValueError, sqlite3.OperationalError):
                    item.update(ok=False, reason="original_schema_unavailable")
                checked["tables"].append(item)
                checked["ok"] = checked["ok"] and item["ok"]
        report["databases"].append(checked)
        report["ok"] = report["ok"] and checked["ok"]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Dry-run by default. Stop all workbench writers before --backup.")
    for name in ("deployment_file", "frontend_dir", "output_root"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path, default=USER_CONFIG[name])
    parser.add_argument("--extra-file", type=Path, action="append", default=None)
    parser.add_argument("--timeout-seconds", type=float, default=USER_CONFIG["timeout_seconds"])
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--backup", action="store_true", default=USER_CONFIG["backup"])
    modes.add_argument("--verify", type=Path, metavar="RECEIPT")
    parser.add_argument("--source", type=Path, help="Verify a database directory instead of the original receipt paths")
    arguments = parser.parse_args(argv)
    if arguments.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be positive")
    extras = USER_CONFIG["extra_files"] if arguments.extra_file is None else arguments.extra_file
    try:
        if arguments.verify is not None:
            report = verify(arguments.source, arguments.verify, arguments.timeout_seconds)
            print(json.dumps(report, ensure_ascii=True))
            return 0 if report["ok"] else 1
        if arguments.backup:
            receipt = backup(arguments.deployment_file, arguments.frontend_dir, arguments.output_root,
                             extras, arguments.timeout_seconds)
            print(json.dumps({"mode": "backup", "ok": True, "receipt": str(receipt)}, ensure_ascii=True))
        else:
            planned = plan(arguments.deployment_file, arguments.frontend_dir, extras)
            print(json.dumps({"mode": "dry-run", "database_count": len(planned["databases"]),
                              "private_file_count": len(planned["files"]), "writes": False}))
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(json.dumps({"ok": False, "error": type(error).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
