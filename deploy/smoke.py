"""Verify native event and cron delivery in disposable, fake-only containers."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import subprocess
import time
from collections import Counter
from pathlib import Path

from prepare import USER_CONFIG as PREPARE_CONFIG, prepare


USER_CONFIG = {
    "workspace": str(Path(__file__).resolve().parent.parent),
    "upstream_dir": PREPARE_CONFIG["upstream_dir"],
    "upstream_commit": PREPARE_CONFIG["upstream_commit"],
    "artifacts_dir": str(Path(__file__).resolve().parent / "artifacts"),
    "hub_image": "trade-automation-hub:c9ec4a187cab",
    "trade_image": "trade-automation-app:components-20261116",
    "build": True,
    "timeout_seconds": 100,
    "restart": True,
    "dry_run": False,
}


PROBE = r'''
import collections
import hashlib
import http.cookiejar
import json
import pathlib
import sys
import time
import urllib.request

mode, raw_route, occurred_at = sys.argv[1:]
route = json.loads(raw_route)
keys = pathlib.Path("/run/trade-secrets")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

def request(url, key_name=None, payload=None, *, method=None, csrf=None):
    headers = {"Content-Type": "application/json"}
    if key_name:
        headers["Authorization"] = "Bearer " + (keys / (key_name + ".key")).read_text().strip()
    if csrf:
        headers["X-CSRF-Token"] = csrf
    raw = json.dumps(payload).encode() if payload is not None else None
    with opener.open(urllib.request.Request(url, raw, headers, method=method), timeout=10) as response:
        return json.load(response)

session = request("http://trade:8000/api/session", payload={"username": "pilot-operator",
    "password": (keys / "operator.key").read_text().strip()})
if mode == "authorize":
    url = "http://trade:8000/api/workbench/bridge/wecom-group-whitelist"
    snapshot = request(url)
    routes = snapshot["routes"]
    if (snapshot["available"] is not True or snapshot["mode"] != "production"
            or len(routes) != 1 or routes[0]["route"] != route or routes[0]["category"] != "off"):
        raise AssertionError("synthetic trusted route must begin disabled")
    saved = request(url, payload={"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
        "selections": [{"route": route, "category": "production"}]}, method="PUT", csrf=session["csrf"])
    if len(saved["routes"]) != 1 or saved["routes"][0]["route"] != route or saved["routes"][0]["active"] is not True:
        raise AssertionError("synthetic group activation was not confirmed")
    print(json.dumps({"occurred_at": time.time()}))
    sys.exit(0)

message_id = "synthetic-inbound-1"
event_id = "scrm:wecom:" + hashlib.sha256(json.dumps([
    route["binding_id"], route["account_id"], route["group_id"], message_id], separators=(",", ":")).encode()).hexdigest()
event = {**route, "event_id": event_id, "message_id": message_id, "type": "wechat.message",
    "conversation_id": route["group_id"], "sender_id": "synthetic-buyer",
    "occurred_at": float(occurred_at), "direction": "in",
    "content": {"text": "\u6c42\u8d2d iPhone 14\uff0c2500\u4ee5\u5185", "media": []}}
result = {}
if mode in {"seed", "replay"}:
    result["admission"] = request("http://trade:8000/api/events", "api", event)
    result["duplicate"] = request("http://trade:8000/api/events", "api", event)
state = request("http://trade:8000/api/state")
hub = request("http://hub:3350/v1/state", "owner")
result.update({"demand_count": len(state["demands"]), "batch_count": len(state["batches"]),
    "batches": [{"id": item["id"], "state": item["state"]} for item in state["batches"]],
    "demands": [{field: item.get(field) for field in ("id", "state", "match_count", "match_quantity", "result_id")}
        for item in state["demands"]],
    "issues": [{"reason": item["reason"], "state": item["state"]} for item in state["issues"]],
    "actions": [{"kind": item["kind"], "state": item["state"], "attempts": item["attempts"]}
        for item in state["actions"]],
    "sending_enabled": state["readiness"]["sending_enabled"],
    "metrics": request("http://fake:8080/metrics", "api"),
    "runs": [{field: item.get(field) for field in ("id", "rule", "state", "summary", "error", "attempts")}
        for item in hub["runs"]]})
if mode == "debug":
    result["why"] = {str(item["id"]): [{field: fact.get(field) for field in ("seq", "type", "at")}
        for fact in request("http://hub:3350/v1/runs/" + str(item["id"]) + "/why", "owner")]
        for item in hub["runs"]}
print(json.dumps(result, ensure_ascii=False))
'''


def port() -> int:
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        return reservation.getsockname()[1]


def run(arguments, *, environment, stdin=None, timeout=180):
    result = subprocess.run(arguments, env=environment, input=stdin, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode:
        raise RuntimeError("command failed: " + " ".join(arguments[:6]) + "\n" + result.stdout[-4000:] + result.stderr[-4000:])
    return result.stdout


def verify(observed, *, complete=False):
    if observed["sending_enabled"] is not False:
        raise AssertionError("sending must stay disabled")
    if observed["metrics"].get("/v1/channel/send", 0) or observed["metrics"].get("/v1/trade/execute", 0):
        raise AssertionError("synthetic verification attempted an external write")
    if observed["demand_count"] > 1 or observed["batch_count"] != 1:
        raise AssertionError("event replay created duplicate business state")
    if complete:
        if observed["demand_count"] != 1 or observed["demands"][0]["match_count"] != 1 or observed["demands"][0]["match_quantity"] != 2:
            raise AssertionError("authoritative synthetic matching did not finish")
        if not observed["demands"][0]["result_id"] or any(item["state"] != "processed" for item in observed["batches"]):
            raise AssertionError("persistent result or processed batch is missing")
        if not any(item["kind"] == "message" and item["state"] == "blocked" for item in observed["actions"]):
            raise AssertionError("outbound dry run was not visibly blocked")
        if observed["metrics"].get("/v1/chat/completions") != 1:
            raise AssertionError("maintenance or replay reran model recognition")
        event_runs = [item for item in observed["runs"] if item["rule"] == "trade-events"]
        if len(event_runs) != 1 or event_runs[0]["state"] != "done":
            raise AssertionError("native event did not complete exactly once")
        if not any(item["rule"] == "trade-maintenance" and item["state"] in {"done", "nothing"} for item in observed["runs"]):
            raise AssertionError("native cron did not complete a maintenance round")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("workspace", "upstream-dir", "upstream-commit", "artifacts-dir", "hub-image", "trade-image"):
        parser.add_argument("--" + option, default=USER_CONFIG[option.replace("-", "_")])
    parser.add_argument("--timeout-seconds", type=int, default=USER_CONFIG["timeout_seconds"])
    for option in ("build", "restart", "dry-run"):
        parser.add_argument("--" + option, action=argparse.BooleanOptionalAction, default=USER_CONFIG[option.replace("-", "_")])
    arguments = parser.parse_args(argv)
    if arguments.build and not arguments.dry_run and not arguments.upstream_dir:
        parser.error("--upstream-dir must name a separate AutoLoop checkout when building images")
    workspace = Path(arguments.workspace).resolve()
    artifacts = Path(arguments.artifacts_dir).resolve()
    if not artifacts.is_relative_to(workspace / "deploy") or artifacts == workspace / "deploy":
        raise ValueError("artifacts must be inside the workspace deploy directory")
    if not 20 <= arguments.timeout_seconds <= 300:
        raise ValueError("verification timeout must be between 20 and 300 seconds")
    project = "trade-smoke-" + secrets.token_hex(5)
    if arguments.dry_run:
        print(json.dumps({"project": project, "build": arguments.build, "restart": arguments.restart,
                          "sending_enabled": False, "fake_only": True, "cleanup": "exact disposable project and volumes"}))
        return 0
    directory = artifacts / project
    directory.mkdir(parents=True)
    (directory / "external-secrets").mkdir()
    (directory / "external-catalog").mkdir()
    context = directory / "build-context"
    scope = project
    route = {"scope": scope, "account_id": "synthetic-receiver", "binding_id": "synthetic-binding",
             "group_id": "R:synthetic-room"}
    route_catalog = "smoke-wecom-routes.json"
    (directory / "external-catalog" / route_catalog).write_text(json.dumps([
        {"route": route, "name": "Synthetic smoke room"}]), encoding="utf-8")
    hub_image = project + "-hub:smoke" if arguments.build else arguments.hub_image
    trade_image = project + "-trade:smoke" if arguments.build else arguments.trade_image
    environment = {**os.environ, "AUTOLOOP_HOST_PORT": str(port()), "TRADE_HOST_PORT": str(port()),
                   "TRADE_EXTERNAL_SECRETS_DIR": str(directory / "external-secrets"),
                   "TRADE_EXTERNAL_CATALOG_DIR": str(directory / "external-catalog"), "TRADE_OPERATOR_ID": "pilot-operator"}
    override = {"services": {
        "hub": {"image": hub_image, "build": {"context": str(context)}, "restart": "no"},
        "trade": {"image": trade_image, "build": {"context": str(context)}, "restart": "no",
                  "environment": {"TRADE_SCOPE": scope, "TRADE_PLATFORM_URL": "http://fake:8080",
                      "TRADE_PLATFORM_KEY_FILE": "/run/trade-secrets/api.key", "TRADE_MODEL_URL": "http://fake:8080/v1",
                      "TRADE_MODEL_KEY_FILE": "/run/trade-secrets/api.key", "TRADE_MODEL_NAME": "synthetic",
                       "TRADE_PHONE_CATALOG_FILE": "", "TRADE_SANDBOX_MODEL_ALLOWED_URL": "",
                      "TRADE_VISION_MODEL_NAME": "", "TRADE_MEDIA_DIR": "", "TRADE_FEISHU_ENABLED": "false",
                      "TRADE_FEISHU_APP_ID": "", "TRADE_FEISHU_SECRET_FILE": "", "TRADE_FEISHU_CHAT_ID": "",
                      "TRADE_WORKBENCH_URL": "",
                      "TRADE_CUSTOMER_SERVICE_URL": "", "TRADE_CUSTOMER_SERVICE_KEY_FILE": "",
                      "TRADE_MESSENGER_URL": "http://fake:8080", "TRADE_MESSENGER_KEY_FILE": "/run/trade-secrets/api.key",
                      "TRADE_WECOM_GROUP_MODE": "production", "TRADE_WECOM_GROUP_ROUTES_FILE": "/run/external-catalog/" + route_catalog,
                      "TRADE_POSTING_COMPLIANCE_ENABLED": "false", "TRADE_POSTING_REMINDERS_ENABLED": "false",
                      "TRADE_SEND_ENABLED": "false", "TRADE_BACKGROUND_ENABLED": "true", "TRADE_BATCH_SECONDS": "0", "TRADE_AGGREGATE_SECONDS": "1800"},
                  "depends_on": {"fake": {"condition": "service_healthy"}}},
        "fake": {"image": trade_image, "command": ["python", "/fixture/smoke_fake.py", "--group-id", route["group_id"]],
                 "volumes": ["service_secrets:/run/trade-secrets:ro", {"type": "bind",
                     "source": str(workspace / "deploy/smoke_fake.py"), "target": "/fixture/smoke_fake.py", "read_only": True}],
                 "depends_on": {"hub": {"condition": "service_healthy"}},
                 "healthcheck": {"test": ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).close()"],
                                 "interval": "2s", "timeout": "5s", "retries": 15}, "restart": "no"}},
        "networks": {"default": {"internal": True}}}
    override_file = directory / "override.json"
    override_file.write_text(json.dumps(override, ensure_ascii=False, indent=2), encoding="utf-8")
    compose = ["docker", "compose", "-p", project, "-f", str(workspace / "deploy/compose.yaml"), "-f", str(override_file)]
    report = {"project": project, "scope": scope, "fake_only": True, "sending_enabled": False,
              "hub_port": int(environment["AUTOLOOP_HOST_PORT"]), "trade_port": int(environment["TRADE_HOST_PORT"])}
    started = False
    try:
        if arguments.build:
            report["source"] = prepare(arguments.upstream_dir, arguments.upstream_commit, workspace, context)
            print("Building isolated smoke images", flush=True)
            run(compose + ["build", "hub", "trade"], environment=environment, timeout=600)
        run(compose + ["config", "--quiet"], environment=environment)
        print("Starting isolated fake-only containers", flush=True)
        started = True
        run(compose + ["up", "-d", "--no-build", "--wait", "--wait-timeout", "90"], environment=environment)
        occurred_at = "0"

        def probe(mode="observe"):
            raw = run(compose + ["exec", "-T", "hub", "python3", "-c", PROBE, mode, json.dumps(route), occurred_at],
                      environment=environment, timeout=30)
            return json.loads(raw)

        occurred_at = str(probe("authorize")["occurred_at"])
        initial = probe("seed")
        if initial["admission"].get("status") != "accepted" or initial["duplicate"].get("status") != "duplicate":
            raise AssertionError("source event admission and duplicate receipts are inconsistent")
        verify(initial)
        report["admission"] = {"first": initial["admission"]["status"], "replay": initial["duplicate"]["status"]}
        deadline = time.monotonic() + arguments.timeout_seconds
        next_progress = time.monotonic() + 20
        while True:
            observed = probe()
            verify(observed)
            if observed["issues"]:
                raise AssertionError("synthetic business integration raised an issue: " + json.dumps(observed["issues"]))
            if any(item["error"] for item in observed["runs"]):
                report["debug"] = probe("debug")
                raise AssertionError("native round failed: " + json.dumps(observed["runs"]))
            has_event = any(item["rule"] == "trade-events" and item["state"] == "done" for item in observed["runs"])
            has_cron = any(item["rule"] == "trade-maintenance" and item["state"] in {"done", "nothing"} for item in observed["runs"])
            if has_event and has_cron:
                verify(observed, complete=True)
                break
            if time.monotonic() >= deadline:
                raise AssertionError("native event/cron did not complete in time: " + json.dumps(observed))
            if time.monotonic() >= next_progress:
                print("Waiting for native cron; observed " + json.dumps(Counter(item["state"] for item in observed["runs"])), flush=True)
                next_progress = time.monotonic() + 20
            time.sleep(1)
        report["before_restart"] = observed
        if arguments.restart:
            print("Restarting hub/trade and verifying persisted duplicate protection", flush=True)
            run(compose + ["restart", "hub", "trade"], environment=environment)
            run(compose + ["up", "-d", "--no-build", "--wait", "--wait-timeout", "90"], environment=environment)
            observed = probe("replay")
            if observed["admission"].get("status") != "duplicate" or observed["duplicate"].get("status") != "duplicate":
                raise AssertionError("restart lost the persisted event identity")
            verify(observed, complete=True)
            report["after_restart"] = observed
        report["images"] = [json.loads(line) for line in run(["docker", "image", "inspect", hub_image, trade_image,
            "--format", "{{json .Id}}"], environment=environment).splitlines()]
        report["passed"] = True
    except Exception as error:
        report.update(passed=False, error=str(error))
        if started:
            try:
                report["container_logs"] = run(compose + ["logs", "--no-color", "--tail", "80", "hub", "trade"], environment=environment)
            except Exception:
                pass
        raise
    finally:
        if started:
            print("Removing exact disposable smoke containers and volumes", flush=True)
            try:
                run(compose + ["down", "--volumes", "--remove-orphans"], environment=environment)
                report["cleaned_up"] = True
            except Exception as error:
                report["cleaned_up"] = False
                report["cleanup_error"] = str(error)
        report_file = directory / "report.json"
        report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"passed": report.get("passed", False), "cleaned_up": report.get("cleaned_up", False),
                          "report": str(report_file)}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
