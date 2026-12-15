"""Prepare and configure the original local test workbench without replaying messages."""

from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import json
import os
import re
import secrets
from pathlib import Path
import shutil
import sqlite3
import sys
import urllib.parse
import urllib.request


USER_CONFIG = {
    "deployment_root": "",
    "source_commit": "",
    "inventory_file": "",
    "inventory_sha256": "",
    "roles_file": "",
    "quote_key_file": "",
    "backend_port": 19484,
    "ui_port": 19483,
    "scrm_port": 18082,
    "poll_seconds": 1,
    "timeout_seconds": 30,
    "purchase_wait_minutes": 1,
    "work_start": "00:00",
    "work_end": "24:00",
    "max_batches_per_tick": 1,
    "dry_run": True,
}
RUNTIME_FILES = ("main_backend.py", "local_reply_backend.py", "local_posting_remediation.py",
                 "sample_inventory.py", "wecom_members.py", "local_admin_ui.py", "start_workbench.py")
DORIS_RUNTIME_SOURCES = tuple(Path(__file__).with_name(name) for name in RUNTIME_FILES) + tuple(
    Path(__file__).parent.parent / "local-excel-mock-data" / name
    for name in ("excel_reply_backend.py", "excel_inventory.py"))


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, data):
    temporary = path.with_suffix(path.suffix + ".local-reply.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def paths(root):
    if not Path(root).is_absolute():
        raise ValueError("An explicit absolute deployment_root is required")
    if not re.fullmatch(r"[0-9a-f]{40}", USER_CONFIG["source_commit"]):
        raise ValueError("An explicit full reviewed source commit is required")
    if (any(type(USER_CONFIG[name]) is not int or not 1 <= USER_CONFIG[name] <= 65535
            for name in ("backend_port", "ui_port", "scrm_port"))
            or USER_CONFIG["timeout_seconds"] <= 0 or not 0.5 <= USER_CONFIG["poll_seconds"] <= 10
            or not 1 <= USER_CONFIG["max_batches_per_tick"] <= 20):
        raise ValueError("Invalid local runtime ports, timing or batch limit")
    root = Path(root).resolve(strict=True)
    filename = root / "main-runtime" / "deployment.json"
    config = read(filename)
    if (config["source_commit"] != USER_CONFIG["source_commit"]
            or config["backend_port"] != USER_CONFIG["backend_port"] or config["ui_port"] != USER_CONFIG["ui_port"]):
        raise ValueError("the original reviewed main deployment changed")
    return root, filename, config


def prepare(root, apply):
    root, filename, config = paths(root)
    if "doris" in config:
        raise ValueError("sample inventory preparation cannot replace an existing Doris deployment")
    if any(not Path(USER_CONFIG[name]).is_absolute() for name in ("inventory_file", "roles_file")):
        raise ValueError("Explicit absolute sample inventory and reviewed role files are required")
    if not re.fullmatch(r"[0-9a-f]{64}", USER_CONFIG["inventory_sha256"]):
        raise ValueError("An explicit full reviewed sample inventory SHA256 is required")
    inventory = Path(USER_CONFIG["inventory_file"]).resolve(strict=True)
    roles = Path(USER_CONFIG["roles_file"]).resolve(strict=True)
    if hashlib.sha256(inventory.read_bytes()).hexdigest() != USER_CONFIG["inventory_sha256"]:
        raise ValueError("the historically adopted sample inventory changed")
    key = Path(USER_CONFIG["quote_key_file"]) if USER_CONFIG["quote_key_file"] else filename.with_name("local-test-quote.key")
    if not key.is_absolute():
        raise ValueError("The local quote key path must be absolute")
    if key.exists() and not config.get("local_reply", {}).get("enabled"):
        raise ValueError("an unexplained local quote key already exists")
    reply = {"enabled": True, "inventory_file": str(inventory), "inventory_sha256": USER_CONFIG["inventory_sha256"],
        "roles_file": str(roles), "roles_sha256": hashlib.sha256(roles.read_bytes()).hexdigest(),
        "quote_url": f'http://127.0.0.1:{USER_CONFIG["scrm_port"]}', "quote_key_file": str(key),
        "poll_seconds": USER_CONFIG["poll_seconds"],
        "max_batches_per_tick": USER_CONFIG["max_batches_per_tick"]}
    if apply:
        if not key.exists():
            with key.open("x", encoding="ascii") as stream:
                stream.write(secrets.token_urlsafe(48) + "\n")
        for name in RUNTIME_FILES:
            shutil.copy2(Path(__file__).with_name(name), filename.with_name(name))
        config["frontend"]["local_admin_auto_login_enabled"] = True
        config["local_reply"] = reply
        write(filename, config)
    print(json.dumps({"mode": "prepared" if apply else "planned", "sample_products": len(read(inventory)["products"]),
        "employee_count": sum(role == "employee" for role in read(roles)["members"].values()),
        "merchant_count": sum(role == "merchant" for role in read(roles)["members"].values()),
        "ordinary_sends_enabled": False, "local_test_quote_enabled": True}))


def bootstrap(root, apply):
    root, filename, config = paths(root)
    sys.path.insert(0, config["source_directory"])
    from middle_platform.wecom_group_rules import SETTINGS, route_key

    original = read(config["original_settings_file"])
    roles = read(config["local_reply"]["roles_file"])
    route = roles["route"]
    old_store = Path(original["environment"]["TRADE_DATA_DIR"]) / "trade.sqlite3"
    with sqlite3.connect(old_store.resolve().as_uri() + "?mode=ro", uri=True) as connection:
        saved = connection.execute("SELECT body FROM trade_entities WHERE scope=? AND kind=? AND id=?",
            (route["scope"], "wecom_group_rule_settings", route_key(route))).fetchone()
    values = {**SETTINGS, **(json.loads(saved[0])["settings"] if saved else {}),
        "purchase_wait_minutes": USER_CONFIG["purchase_wait_minutes"], "work_start": USER_CONFIG["work_start"],
        "work_end": USER_CONFIG["work_end"], "matched_text": "模拟小程序查询，符合条件的样本商品：",
        "empty_text": "模拟小程序查询：样本货盘中暂无符合条件的商品。"}
    if not apply:
        print(json.dumps({"mode": "planned", "purchase_wait_minutes": values["purchase_wait_minutes"],
            "work_start": values["work_start"], "work_end": values["work_end"]}))
        return
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    csrf = None

    def request(method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if csrf:
            headers["X-CSRF-Token"] = csrf
        url = f'http://127.0.0.1:{USER_CONFIG["backend_port"]}' + path
        with opener.open(urllib.request.Request(url, data=data, method=method, headers=headers),
                         timeout=USER_CONFIG["timeout_seconds"]) as response:
            if response.geturl() != url:
                raise ValueError("unexpected local runtime redirect")
            return json.load(response)

    environment = original["environment"]
    login = request("POST", "/api/session", {"username": environment["TRADE_OPERATOR_ID"],
        "password": Path(environment["TRADE_OPERATOR_KEY_FILE"]).read_text(encoding="utf-8").strip()})
    csrf = login["csrf"]
    prefix = "/api/workbench/bridge/"
    current = request("GET", prefix + "wecom-group-rules")["routes"][0]
    if current["route"] != route or current["inventory_source"] != "sample-miniapp-json":
        raise ValueError("live rules do not use the explicitly authorized sample inventory")
    request("PUT", prefix + "wecom-group-rules/settings", {"route": route, "settings": values})
    roster = request("GET", prefix + "wecom-patrol-members?group_id=" + urllib.parse.quote(route["group_id"]))
    if not roster["available"] or {row["member_id"] for row in roster["members"]} != set(roles["members"]):
        raise ValueError("the live roster no longer matches the original reviewed roles")
    result = request("PUT", prefix + "wecom-patrol-members", {"route": route,
        "roster_revision": roster["roster_revision"], "expected_version": roster["version"],
        "employee_ids": [sender for sender, role in roles["members"].items() if role == "employee"]})
    active = request("PUT", prefix + "wecom-group-rules/activation",
        {"route": route, "rule": "purchase_lookup", "enabled": True})
    print(json.dumps({"mode": "configured", "members_confirmed": sum(member["confirmed"] for member in result["members"]),
        "employees": sum(member["employee"] for member in result["members"]),
        "purchase_lookup_enabled": active["activation"]["purchase_lookup"]["enabled"],
        "purchase_wait_minutes": values["purchase_wait_minutes"], "work_start": values["work_start"],
        "work_end": values["work_end"]}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "bootstrap"))
    for name in ("deployment_root", "source_commit", "inventory_file", "inventory_sha256", "roles_file", "quote_key_file"):
        parser.add_argument("--" + name.replace("_", "-"), default=USER_CONFIG[name])
    for name in ("backend_port", "ui_port", "scrm_port"):
        parser.add_argument("--" + name.replace("_", "-"), type=int, default=USER_CONFIG[name])
    for name in ("poll_seconds", "timeout_seconds"):
        parser.add_argument("--" + name.replace("_", "-"), type=float, default=USER_CONFIG[name])
    parser.add_argument("--purchase-wait-minutes", type=int, default=USER_CONFIG["purchase_wait_minutes"])
    parser.add_argument("--work-start", default=USER_CONFIG["work_start"])
    parser.add_argument("--work-end", default=USER_CONFIG["work_end"])
    parser.add_argument("--max-batches-per-tick", type=int, default=USER_CONFIG["max_batches_per_tick"])
    parser.add_argument("--apply", action="store_true", default=not USER_CONFIG["dry_run"])
    arguments = parser.parse_args()
    for name in USER_CONFIG.keys() - {"dry_run"}:
        USER_CONFIG[name] = getattr(arguments, name)
    try:
        (prepare if arguments.action == "prepare" else bootstrap)(arguments.deployment_root, arguments.apply)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
