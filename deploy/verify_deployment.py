"""Inspect an isolated installation from its hub container without exposing keys."""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import time
import urllib.request
from pathlib import Path


USER_CONFIG = {
    "trade_url": "http://trade:8000",
    "hub_url": "http://hub:3350",
    "secret_dir": "/run/trade-secrets",
    "scope": "pilot",
    "operator": "pilot-operator",
    "event_id": "deployment-selfcheck-20261113",
    "wait_seconds": 40,
    "seed": False,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("trade-url", "hub-url", "secret-dir", "scope", "operator", "event-id"):
        parser.add_argument("--" + option, default=USER_CONFIG[option.replace("-", "_")])
    parser.add_argument("--wait-seconds", type=int, default=USER_CONFIG["wait_seconds"])
    parser.add_argument("--seed", action=argparse.BooleanOptionalAction, default=USER_CONFIG["seed"])
    arguments = parser.parse_args()
    keys = Path(arguments.secret_dir)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(url, role=None, payload=None):
        headers = {"Content-Type": "application/json"}
        if role:
            headers["Authorization"] = "Bearer " + (keys / (role + ".key")).read_text().strip()
        request = urllib.request.Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                                         headers=headers)
        with opener.open(request, timeout=10) as response:
            return json.load(response)

    admission = None
    if arguments.seed:
        event = {"event_id": arguments.event_id, "scope": arguments.scope, "type": "catalog.changed",
                 "conversation_id": "deployment-check", "group_id": "", "sender_id": "deployment-check",
                 "occurred_at": 1794566200, "direction": "in", "content": {"text": "", "media": []}}
        first = call(arguments.trade_url + "/api/events", "api", event)
        replay = call(arguments.trade_url + "/api/events", "api", event)
        admission = {"first": first["status"], "replay": replay["status"]}
    call(arguments.trade_url + "/api/session", payload={"username": arguments.operator,
                                                      "password": (keys / "operator.key").read_text().strip()})
    deadline = time.monotonic() + max(1, min(arguments.wait_seconds, 120))
    while True:
        state = call(arguments.trade_url + "/api/state")
        hub = call(arguments.hub_url + "/v1/state", "owner")
        events_done = any(item["rule"] == "trade-events" and item["state"] == "done" for item in hub["runs"])
        cron_done = any(item["rule"] == "trade-maintenance" and item["state"] in {"nothing", "done"} for item in hub["runs"])
        processed = all(item["state"] == "processed" for item in state["batches"])
        if (not arguments.seed or events_done and processed) and cron_done:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("deployment rounds have not completed within the bounded verification window")
        time.sleep(1)
    assert state["readiness"]["sending_enabled"] is False
    assert not state["demands"] and not state["publications"]
    assert not [item for item in state["actions"] if item["kind"] in {"message", "backend"}]
    print(json.dumps({"admission": admission, "scope": state["scope"], "readiness": state["readiness"],
                      "batch_states": [item["state"] for item in state["batches"]], "demand_count": 0,
                      "external_actions": 0, "rounds": [{field: item.get(field) for field in
                      ("id", "rule", "state", "summary", "error", "attempts")} for item in hub["runs"]],
                      "distinct_service_credentials": len({(keys / (name + ".key")).read_text()
                                                           for name in ("api", "internal", "operator")}) == 3},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
