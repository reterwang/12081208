"""Read back local test readiness and preservation without creating business inputs."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import http.cookiejar
import json
from pathlib import Path
import urllib.parse
import urllib.request

from state_backup import read_json, verify


USER_CONFIG = {
    "deployment_root": "",
    "backup_directory": "",
    "backend_port": 19484,
    "ui_port": 19483,
    "expected_product_count": 7,
    "purchase_wait_minutes": 1,
    "work_start": "00:00",
    "work_end": "24:00",
    "allowed_changed_files": (),
    "timeout_seconds": 30,
    "save_receipt": False,
}


def run(root, backup, timeout, save, *, options=None):
    options = {**USER_CONFIG, **(options or {})}
    if not Path(root).is_absolute() or not Path(backup).is_absolute():
        raise ValueError("Explicit absolute deployment and backup directories are required")
    if (timeout <= 0 or any(type(options[name]) is not int or not 1 <= options[name] <= 65535
                           for name in ("backend_port", "ui_port"))):
        raise ValueError("Invalid local runtime ports or readback timeout")
    if any(not Path(path).is_absolute() for path in options["allowed_changed_files"]):
        raise ValueError("Additional allowed changes must be explicit absolute file paths")
    root, backup = Path(root).resolve(strict=True), Path(backup).resolve(strict=True)
    config = read_json(root / "main-runtime" / "deployment.json")
    backend_port, ui_port = options["backend_port"], options["ui_port"]
    if config["backend_port"] != backend_port or config["ui_port"] != ui_port:
        raise ValueError("The reviewed runtime ports do not match the deployment")
    original = read_json(config["original_settings_file"])
    roles = read_json(config["local_reply"]["roles_file"])
    route = roles["route"]

    def client():
        return urllib.request.build_opener(urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(opener, port, path, body=None):
        payload = None if body is None else json.dumps(body).encode("utf-8")
        url = f"http://127.0.0.1:{port}" + path
        with opener.open(urllib.request.Request(url, data=payload,
                headers={"Content-Type": "application/json"}), timeout=timeout) as response:
            if response.geturl() != url:
                raise ValueError("unexpected local redirect")
            return json.load(response)

    ui = client()
    with ui.open(f"http://127.0.0.1:{ui_port}/", timeout=timeout) as response:
        if response.status != 200:
            raise ValueError("local administrator entry unavailable")
        response.read()
    identity = request(ui, ui_port, "/api/session")
    assert identity["authenticated"] and identity["role"] == "admin"
    assert identity["operator"] == config["frontend"]["admin_username"]
    opener = client()
    environment = original["environment"]
    request(opener, backend_port, "/api/session", {"username": environment["TRADE_OPERATOR_ID"],
        "password": Path(environment["TRADE_OPERATOR_KEY_FILE"]).read_text(encoding="utf-8").strip()})
    health = request(opener, backend_port, "/healthz")
    sample = health["local_sample_reply"]
    assert sample["enabled"] and sample["product_count"] == options["expected_product_count"]
    assert sample["inventory_source"] == "sample-miniapp-json"
    prefix = "/api/workbench/bridge/"
    rules = request(opener, backend_port, prefix + "wecom-group-rules")
    assert len(rules["routes"]) == 1
    rule = rules["routes"][0]
    assert rule["route"] == route and rule["test_quote_configured"] is True
    assert rule["inventory_source"] == "sample-miniapp-json"
    assert rule["activation"]["purchase_lookup"]["enabled"] is True
    assert rule["settings"]["purchase_wait_minutes"] == options["purchase_wait_minutes"]
    assert (rule["settings"]["work_start"], rule["settings"]["work_end"]) == (options["work_start"], options["work_end"])
    roster = request(opener, backend_port, prefix + "wecom-patrol-members?group_id=" + urllib.parse.quote(route["group_id"]))
    assert roster["available"] and {row["member_id"] for row in roster["members"]} == set(roles["members"])
    assert all(row["confirmed"] for row in roster["members"])
    assert all(row["employee"] == (roles["members"][row["member_id"]] == "employee") for row in roster["members"])
    state = request(opener, backend_port, prefix + "state")
    assert state["policies"]["values"]["automation_enabled"] is True
    assert not state["controls"]
    assert all(not group["effective_paused"] for group in state["directory"]["groups"])
    for flag in ("TRADE_SEND_ENABLED", "TRADE_POSTING_REMINDERS_ENABLED", "TRADE_REPLY_PLANNING_ENABLED"):
        assert environment.get(flag, "false") == "false"
    assert hashlib.sha256(Path(config["original_settings_file"]).read_bytes()).hexdigest() == config["original_settings_sha256"]
    workbench = verify(None, backup / "receipt.json")
    scrm = verify(None, backup / "scrm-receipt.json")
    assert workbench["ok"] and scrm["ok"]
    changed = []
    for item in read_json(backup / "receipt.json")["files"]:
        path = Path(item["source"])
        if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            changed.append(path)
    allowed = {root / "main-runtime" / name for name in
        ("deployment.json", "main_backend.py", "wecom_members.py", "start_workbench.py")}
    allowed.update(Path(path).resolve() for path in options["allowed_changed_files"])
    allowed.add(root / "instance.json")
    assert all(any(path.resolve() == target or target.is_file() and path.samefile(target)
                   for target in allowed) for path in changed)
    chat_tables = {table["name"]: table for table in scrm["databases"][0]["tables"]}
    receipt = {"verified_at": datetime.now(timezone.utc).isoformat(), "source_commit": config["source_commit"],
        "administrator_fresh_cookie_navigation": True, "sample": sample,
        "members": {"confirmed": len(roster["members"]),
            "employees": sum(row["employee"] for row in roster["members"]),
            "merchants": sum(not row["employee"] for row in roster["members"])},
        "purchase_lookup_enabled": True, "test_quote_configured": True,
        "wait_minutes": options["purchase_wait_minutes"],
        "work_window": options["work_start"] + "-" + options["work_end"], "automation_enabled": True,
        "ordinary_sends_enabled": False, "original_backend_settings_unchanged": True,
        "preserved_workbench": workbench, "preserved_scrm": scrm,
        "messages": chat_tables["messages"]["after_count"],
        "conversations": chat_tables["conversations"]["after_count"],
        "authorized_changed_files": [path.name for path in changed],
        "live_delivery": "awaiting a new merchant-originated test message"}
    if save:
        (root / "main-runtime" / "local-reply-verification.json").write_text(
            json.dumps(receipt, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in receipt.items()
        if key not in {"preserved_workbench", "preserved_scrm"}}, ensure_ascii=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment-root", default=USER_CONFIG["deployment_root"])
    parser.add_argument("--backup-directory", default=USER_CONFIG["backup_directory"])
    for name in ("backend_port", "ui_port", "expected_product_count", "purchase_wait_minutes"):
        parser.add_argument("--" + name.replace("_", "-"), type=int, default=USER_CONFIG[name])
    for name in ("work_start", "work_end"):
        parser.add_argument("--" + name.replace("_", "-"), default=USER_CONFIG[name])
    parser.add_argument("--allowed-changed-file", dest="allowed_changed_files", action="append",
                        default=list(USER_CONFIG["allowed_changed_files"]))
    parser.add_argument("--timeout-seconds", type=float, default=USER_CONFIG["timeout_seconds"])
    parser.add_argument("--save-receipt", action="store_true", default=USER_CONFIG["save_receipt"])
    arguments = parser.parse_args()
    try:
        run(arguments.deployment_root, arguments.backup_directory, arguments.timeout_seconds,
            arguments.save_receipt, options=vars(arguments))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
