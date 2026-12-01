"""Turn an Autoloop command-agent round into one authenticated business call."""
from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


USER_CONFIG = {
    "context_file": os.environ.get("AGENT_AUTOLOOP_CONTEXT", ""),
    "run_id": os.environ.get("AGENT_AUTOLOOP_RUN", ""),
    "trade_url": os.environ.get("TRADE_INTERNAL_URL", "http://trade:8000"),
    "internal_key_file": os.environ.get("TRADE_INTERNAL_KEY_FILE", "/run/trade-secrets/internal.key"),
    "timeout_seconds": 180,
    "ready_timeout_seconds": 90,
    "ready_poll_seconds": 0.5,
    "max_context_bytes": 1024 * 1024,
    "rule": "trade-events",
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def wait_until_ready(trade_url: str, *, timeout_seconds: float = 90, poll_seconds: float = 0.5) -> None:
    parsed = urllib.parse.urlsplit(trade_url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("invalid trade service URL")
    if not 0 < timeout_seconds <= 90 or not 0 < poll_seconds <= 1:
        raise ValueError("invalid readiness budget")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    deadline = time.monotonic() + timeout_seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("trade startup readiness deadline exceeded")
        try:
            with opener.open(trade_url.rstrip("/") + "/healthz", timeout=min(3, remaining)) as response:
                raw = response.read(4097)
            health = json.loads(raw) if len(raw) <= 4096 else None
            if isinstance(health, dict) and health.get("status") == "ok" and health.get("component") == "trade-middle-platform":
                return
        except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
            pass
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(poll_seconds, remaining))


def execute(context: dict, *, run_id: str, rule: str, trade_url: str,
            internal_key_file: str | Path, timeout_seconds: float = 180) -> dict:
    if not isinstance(context, dict) or not str(run_id).isdigit() or int(run_id) <= 0:
        raise ValueError("invalid round context")
    if rule not in {"trade-events", "trade-maintenance"}:
        raise ValueError("invalid trusted rule")
    parsed = urllib.parse.urlsplit(trade_url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("invalid trade service URL")
    key = Path(internal_key_file).read_text(encoding="utf-8").strip()
    if len(key) < 32 or any(character.isspace() for character in key):
        raise ValueError("invalid internal key")
    body = {**context, "_run_id": str(run_id), "_rule": rule}
    request = urllib.request.Request(trade_url.rstrip("/") + "/internal/run", method="POST",
                                     data=json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                                     headers={"Authorization": "Bearer " + key,
                                              "Content-Type": "application/json", "Accept": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=timeout_seconds) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("trade result too large")
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get("outcome") not in {"done", "nothing", "failed", "cancelled"}:
        raise ValueError("trade service returned an invalid Result")
    return result


def render_result(result: dict) -> str:
    outcome = result["outcome"]
    if outcome == "failed":
        first = "FAILED: trade round did not complete"
    elif outcome == "cancelled":
        first = "FAILED: trade round cancelled"
    else:
        summary = " ".join(str(result.get("summary") or "Trade round processed").split())[:500]
        first = ("NOTHING: " if outcome == "nothing" else "") + summary
        if outcome == "done" and first.upper().startswith(("FAILED", "NOTHING")):
            first = "Trade completed: " + first
    source = result.get("receipt", result)
    receipt = {name: source[name] for name in ("ask", "notice", "resolve", "later", "events") if name in source}
    return first + "\n```agent-autoloop\n" + json.dumps(receipt, ensure_ascii=False, allow_nan=False) + "\n```\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("context-file", "run-id", "trade-url", "internal-key-file", "rule"):
        parser.add_argument("--" + option, default=USER_CONFIG[option.replace("-", "_")])
    parser.add_argument("--timeout-seconds", type=float, default=USER_CONFIG["timeout_seconds"])
    parser.add_argument("--ready-timeout-seconds", type=float, default=USER_CONFIG["ready_timeout_seconds"])
    parser.add_argument("--ready-poll-seconds", type=float, default=USER_CONFIG["ready_poll_seconds"])
    parser.add_argument("--max-context-bytes", type=int, default=USER_CONFIG["max_context_bytes"])
    arguments = parser.parse_args(argv)
    try:
        raw = Path(arguments.context_file).read_bytes()
        if len(raw) > arguments.max_context_bytes:
            raise ValueError("context too large")
        context = json.loads(raw)
        if not 0 < arguments.timeout_seconds <= 180:
            raise ValueError("invalid processing deadline")
        wait_until_ready(arguments.trade_url, timeout_seconds=arguments.ready_timeout_seconds,
                         poll_seconds=arguments.ready_poll_seconds)
        result = execute(context, run_id=arguments.run_id, rule=arguments.rule, trade_url=arguments.trade_url,
                         internal_key_file=arguments.internal_key_file, timeout_seconds=arguments.timeout_seconds)
        output = render_result(result)
    except (OSError, ValueError, TypeError, urllib.error.URLError, http.client.HTTPException):
        output = 'FAILED: trade service result unconfirmed; retry the same durable round\n```agent-autoloop\n{}\n```\n'
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
