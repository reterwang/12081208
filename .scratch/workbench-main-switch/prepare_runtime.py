from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


USER_CONFIG = {
    "deployment_root": "",
    "registry_db": "",
    "python_executable": sys.executable,
    "source_commit": "",
    "operator_password_file": "",
    "admin_username": "admin",
    "operator_username": "operator",
    "backend_port": 19484,
    "ui_port": 19483,
    "scrm_port": 18082,
    "native_scrm_port": None,
    "native_binding_id": None,
    "native_account_id": None,
    "cache_seconds": 0,
    "page_size": 100,
    "max_members": 1000,
    "timeout_seconds": 5,
    "native_group_onboarding": True,
    "dry_run": True,
}


def read_object(path):
    value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("a deployment input is not an object")
    return value


def prepare(root, registry_db, python_executable, commit, *, write=False, options=None):
    options = {**USER_CONFIG, **(options or {})}
    if any(not Path(value).is_absolute() for value in (root, registry_db, python_executable,
                                                     options["operator_password_file"])):
        raise ValueError("Explicit absolute deployment, registry, Python and operator credential paths are required")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("An explicit full source commit is required")
    if any(type(options[name]) is not int or not 1 <= options[name] <= 65535
           for name in ("backend_port", "ui_port", "scrm_port")):
        raise ValueError("Valid explicit runtime ports are required")
    if (options["timeout_seconds"] <= 0 or options["cache_seconds"] < 0
            or not 1 <= options["page_size"] <= 100 or options["max_members"] < options["page_size"]):
        raise ValueError("Invalid native member query limits")
    if type(options["native_group_onboarding"]) is not bool:
        raise ValueError("native group onboarding requires an explicit boolean")
    root = Path(root).resolve(strict=True)
    original_file = root / "q13-inbound-runtime" / "backend.settings.json"
    original = read_object(original_file)
    environment = original["environment"]
    params = read_object(original["authorized_route_params_file"])
    route = {"scope": environment["TRADE_SCOPE"], **{
        field: params["Q13_WECOM_" + field.upper()] for field in ("account_id", "binding_id", "group_id")}}
    source = (root / ("source-" + commit[:12])).resolve(strict=True)
    archive = source.with_suffix(".zip")
    if original["backend_port"] != options["backend_port"] or not route["group_id"].startswith("R:"):
        raise ValueError("the original workbench binding is invalid")
    registry_db = Path(registry_db).resolve(strict=True)
    with closing(sqlite3.connect(registry_db.as_uri() + "?mode=ro", uri=True,
                                timeout=options["timeout_seconds"])) as connection:
        connection.row_factory = sqlite3.Row
        registered = connection.execute(
            "SELECT s.base_dir,s.db_path,s.listen_port,b.client_id,w.endpoint FROM bindings b "
            "JOIN scrm_instances s ON s.instance_id=b.instance_id "
            "JOIN weling_instances w ON w.weling_id=b.weling_id WHERE b.binding_id=? AND b.state='active'",
            (route["binding_id"],),
        ).fetchone()
    if not registered or registered["listen_port"] != options["scrm_port"]:
        raise ValueError("the original SCRM binding is unavailable")
    state_file = Path(registered["base_dir"]) / "state" / "runtime-client.json"
    state = read_object(state_file)
    client = int(registered["client_id"])
    if (state.get("binding_id") != route["binding_id"] or state.get("weling_user_id") != route["account_id"]
            or int(state.get("client_id") or 0) != client):
        raise ValueError("the original SCRM runtime identity changed")
    with closing(sqlite3.connect(Path(registered["db_path"]).resolve(strict=True).as_uri() + "?mode=ro", uri=True,
                                timeout=options["timeout_seconds"])) as connection:
        name = connection.execute(
            "SELECT display_name FROM conversations WHERE conversation_id=? AND account_id=? AND conversation_type='group'",
            (route["group_id"], route["account_id"]),
        ).fetchone()
    runtime = root / "main-runtime"
    frontend = {
        "data_dir": str(root / "frontend-data"), "admin_username": options["admin_username"],
        "admin_password_file": str(Path(environment["TRADE_DATA_DIR"]).parent / "ui-admin.key"),
        "operator_username": options["operator_username"],
        "operator_password_file": str(Path(options["operator_password_file"]).resolve(strict=True)),
        "remote_username": environment["TRADE_OPERATOR_ID"],
        "remote_password_file": environment["TRADE_OPERATOR_KEY_FILE"],
        "remember_login_key_file": str(root / "frontend-data" / "remember-login.key"),
    }
    config = {
        "original_settings_file": str(original_file),
        "original_settings_sha256": hashlib.sha256(original_file.read_bytes()).hexdigest(),
        "source_directory": str(source), "source_commit": commit,
        "snapshot_archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "python_executable": str(Path(python_executable).resolve(strict=True)),
        "group_routes_file": str(runtime / "group-routes.json"),
        "backend_port": options["backend_port"], "ui_port": options["ui_port"], "frontend": frontend,
        "hold_reason": "商户与员工身份待重新配置；历史批次与队列保留，暂不重新识别或提交旧任务。",
        "members_options": {"route": route, "endpoint": registered["endpoint"], "client_id": client,
                            "registry_db": str(registry_db), "runtime_state_file": str(state_file),
                            "cache_seconds": options["cache_seconds"], "page_size": options["page_size"],
                            "max_members": options["max_members"], "timeout": options["timeout_seconds"]},
        **({"native_group_onboarding": True} if options["native_group_onboarding"] else {}),
    }
    selection = {"listen_port": options["native_scrm_port"], "binding_id": options["native_binding_id"],
                 "account_id": options["native_account_id"]}
    if any(value is not None for value in selection.values()):
        if not options["native_group_onboarding"]:
            raise ValueError("native SCRM requires native group onboarding")
        from wecom_members import native_scrm_options

        native_scrm_options(config["members_options"], selection, options["backend_port"])
        config["native_scrm"] = selection
    for field in ("admin_password_file", "operator_password_file", "remote_password_file", "remember_login_key_file"):
        if not Path(frontend[field]).is_file():
            raise ValueError("an original frontend credential file is unavailable")
    if write:
        runtime.mkdir(exist_ok=True)
        target = runtime / "deployment.json"
        if target.exists() or Path(config["group_routes_file"]).exists():
            raise ValueError("a main deployment configuration already exists")
        group_name = (name[0] if name else "") or "原已授权测试群"
        Path(config["group_routes_file"]).write_text(json.dumps([{"route": route, "name": group_name}],
                                                             ensure_ascii=False, indent=2), encoding="utf-8")
        target.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "prepared" if write else "planned", "source_commit": commit,
                      "runtime_directory": str(runtime), "existing_data_retained": True,
                      "authorized_group_count": 1, "identity_confirmation_required": True}))


def main():
    parser = argparse.ArgumentParser(description="Prepare a new local main deployment using existing private references")
    for name in ("deployment_root", "registry_db", "python_executable", "source_commit", "operator_password_file",
                 "admin_username", "operator_username", "native_binding_id", "native_account_id"):
        parser.add_argument("--" + name.replace("_", "-"), default=USER_CONFIG[name])
    for name in ("backend_port", "ui_port", "scrm_port", "native_scrm_port", "page_size", "max_members"):
        parser.add_argument("--" + name.replace("_", "-"), type=int, default=USER_CONFIG[name])
    for name in ("cache_seconds", "timeout_seconds"):
        parser.add_argument("--" + name.replace("_", "-"), type=float, default=USER_CONFIG[name])
    parser.add_argument("--native-group-onboarding", action=argparse.BooleanOptionalAction,
                        default=USER_CONFIG["native_group_onboarding"])
    parser.add_argument("--write", action="store_true", default=not USER_CONFIG["dry_run"])
    options = parser.parse_args()
    try:
        prepare(options.deployment_root, options.registry_db, options.python_executable, options.source_commit,
                write=options.write, options=vars(options))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
