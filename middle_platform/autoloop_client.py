"""Server-side Autoloop access and durable event outbox delivery."""
from __future__ import annotations

import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class AutoloopError(RuntimeError):
    def __init__(self, code: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.status = status
        self.retryable = retryable


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class AutoloopClient:
    def __init__(self, base_url: str, source_key_file: str | Path, owner_key_file: str | Path,
                 *, timeout_seconds: float = 10):
        parsed = urllib.parse.urlsplit(base_url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("invalid Autoloop URL")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.base_url = base_url.rstrip("/")
        self.source_key_file = Path(source_key_file)
        self.owner_key_file = Path(owner_key_file)
        self.timeout_seconds = timeout_seconds
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _request(self, method: str, endpoint: str, *, role: str = "owner", body: dict | None = None,
                 expect_list: bool = False) -> dict | list:
        key_file = self.source_key_file if role == "source" else self.owner_key_file
        try:
            key = key_file.read_text(encoding="utf-8").strip()
        except OSError:
            raise AutoloopError("autoloop_key_unavailable", retryable=True) from None
        if len(key) < 32 or re.search(r"\s", key):
            raise AutoloopError("autoloop_key_invalid")
        data = None if body is None else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        request = urllib.request.Request(self.base_url + endpoint, data=data, method=method,
                                         headers={"Authorization": "Bearer " + key,
                                                  "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with self._opener.open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(1024 * 1024 + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            raise AutoloopError(f"autoloop_http_{status}", status=status,
                                retryable=status in {408, 425, 429} or status >= 500) from None
        except (OSError, urllib.error.URLError, TimeoutError, http.client.HTTPException):
            raise AutoloopError("autoloop_transport_unconfirmed", retryable=True) from None
        if len(raw) > 1024 * 1024:
            raise AutoloopError("autoloop_response_too_large", retryable=True)
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError):
            raise AutoloopError("autoloop_response_invalid", retryable=True) from None
        if expect_list and isinstance(result, list):
            return result
        if expect_list or not isinstance(result, dict) or "error" in result:
            raise AutoloopError("autoloop_response_invalid", retryable=True)
        return result

    @staticmethod
    def event_payload(event: dict) -> dict:
        if not isinstance(event, dict):
            raise ValueError("Autoloop event must be an object")
        allowed = {"id", "type", "subject", "summary", "data", "detail", "link", "hops"}
        if set(event) - allowed or ("data" in event and "detail" in event):
            raise ValueError("unsupported Autoloop event fields")
        payload = {name: event.get(name, "") for name in ("id", "type", "subject", "summary", "link")}
        payload["detail"] = (json.dumps(event["data"], ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                             if "data" in event else event.get("detail", ""))
        limits = {"id": 200, "subject": 100, "summary": 200, "detail": 4000, "link": 500, "type": 64}
        if any(not isinstance(payload[name], str) or len(payload[name]) > limit for name, limit in limits.items()):
            raise ValueError("Autoloop event text exceeds protocol limits")
        if not payload["id"] or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", payload["type"]):
            raise ValueError("invalid Autoloop event identity")
        if not re.fullmatch(r"[A-Za-z0-9#._:/@-]*", payload["subject"]):
            raise ValueError("invalid Autoloop event subject")
        if payload["link"] and not re.fullmatch(r"https?://[\x21-\x7e]+", payload["link"]):
            raise ValueError("invalid Autoloop event link")
        if any(0xD800 <= ord(character) <= 0xDFFF for character in payload["id"]):
            raise ValueError("invalid Autoloop event identity")
        if "hops" in event:
            hops = event["hops"]
            if type(hops) is not int or not 0 <= hops <= 2**53 - 1:
                raise ValueError("invalid Autoloop event hops")
            payload["hops"] = hops
        return payload

    def emit(self, event: dict) -> dict:
        result = self._request("POST", "/v1/events", role="source", body=self.event_payload(event))
        if (type(result.get("event")) is not int or result["event"] <= 0 or type(result.get("duplicate")) is not bool
                or not isinstance(result.get("routed"), list)):
            raise AutoloopError("autoloop_admission_unconfirmed", retryable=True)
        return result

    def state(self, before: int | None = None) -> dict:
        suffix = "" if before is None else "?before=" + str(self._identifier(before))
        return self._request("GET", "/v1/state" + suffix)

    def why(self, round_id: int) -> list:
        return self._request("GET", f"/v1/runs/{self._identifier(round_id)}/why", expect_list=True)

    def answer(self, card_id: int, choice: int | None = None, text: str | None = None) -> dict:
        if choice is not None and (type(choice) is not int or choice < 0):
            raise ValueError("choice must be a nonnegative integer")
        if choice is None and (not isinstance(text, str) or not text.strip()):
            raise ValueError("answer requires a choice or text")
        body = {name: value for name, value in (("choice", choice), ("text", text)) if value is not None}
        return self._request("POST", f"/v1/cards/{self._identifier(card_id)}/answer", body=body)

    def resolve(self, card_id: int, reason: str) -> dict:
        return self._request("POST", f"/v1/cards/{self._identifier(card_id)}/resolve", body={"reason": reason})

    def stop(self, round_id: int) -> dict:
        return self._request("POST", f"/v1/runs/{self._identifier(round_id)}/cancel", body={})

    def _control(self, action: str, rule: str, body: dict) -> dict:
        if not isinstance(rule, str) or not rule.strip():
            raise ValueError("rule is required")
        return self._request("POST", "/v1/rules/" + urllib.parse.quote(rule, safe="") + "/" + action, body=body)

    def pause(self, rule: str, reason: str = "", until: str | None = None) -> dict:
        return self._control("pause", rule, {name: value for name, value in (("reason", reason), ("until", until)) if value})

    def resume(self, rule: str) -> dict:
        return self._control("resume", rule, {})

    def run(self, rule: str, subject: str = "", reason: str = "") -> dict:
        return self._control("run", rule, {"subject": subject, "reason": reason})

    def replay(self, rule: str, since: str) -> dict:
        return self._control("replay", rule, {"since": since})

    @staticmethod
    def _identifier(value: int) -> int:
        if type(value) is not int or value <= 0:
            raise ValueError("identifier must be a positive integer")
        return value


class OutboxDispatcher:
    def __init__(self, store, client: AutoloopClient, *, retry_seconds: float = 5):
        self.store = store
        self.client = client
        self.retry_seconds = retry_seconds
        self._lock = threading.Lock()

    def flush(self, limit: int = 50) -> dict:
        counts = {"checked": 0, "submitted": 0, "retried": 0, "failed": 0, "skipped": 0}
        if not self._lock.acquire(blocking=False):
            return counts
        try:
            for action in self.store.actions(states=("queued", "unknown", "executing")):
                if action["kind"] != "orchestrator" or counts["checked"] >= limit:
                    continue
                counts["checked"] += 1
                timestamp = float(self.store.clock())
                if action["outcome"].get("retry_at", 0) > timestamp:
                    counts["skipped"] += 1
                    continue
                if action["state"] == "executing" and action["lease_until"] > timestamp:
                    counts["skipped"] += 1
                    continue
                key = action["action_key"]
                if action["state"] in {"unknown", "executing"}:
                    self.store.settle(key, "queued", {"recovered": True})
                claimed = self.store.claim(key)
                if not claimed:
                    counts["skipped"] += 1
                    continue
                token = claimed["lease_token"]
                event = claimed["payload"].get("event", claimed["payload"])
                try:
                    result = self.client.emit(event)
                except AutoloopError as error:
                    state = "queued" if error.retryable else "blocked"
                    outcome = {"error": error.code, "retry_at": timestamp + self.retry_seconds}
                    self.store.settle(key, state, outcome, token=token)
                    counts["retried" if error.retryable else "failed"] += 1
                except (ValueError, TypeError):
                    self.store.settle(key, "blocked", {"error": "invalid_orchestrator_event"}, token=token)
                    counts["failed"] += 1
                else:
                    settled = self.store.settle(key, "submitted", {"hub_event": result}, token=token)
                    counts["submitted" if settled else "skipped"] += 1
            return counts
        finally:
            self._lock.release()
