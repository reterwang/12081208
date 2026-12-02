"""Independent, receipt-aware Feishu notifications for human decisions."""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .posting_compliance import ISSUE_REASON


FEISHU_API = "https://open.feishu.cn/open-apis"
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_ATTEMPTS = 3
RETRY_SECONDS = 5
RETRY_CODES = frozenset({99991400, 99991401, 99991402})
REJECTION_CODES = frozenset({230001, 230002, 230006, 230013, 230017,
                             99991661, 99991663, 99991664, 99991668, 99991669, 99991671, 99991672})
REASON_KINDS = frozenset({"integration_unavailable", "recognition_invalid", "customer_service_review", "clarify",
                          "unsupported_intent", "buy_conditions_missing", "demand_ambiguous",
                          "stale_before_manual_correction", "matching_unavailable", "product_ambiguous",
                          "linking_unavailable", "product_reference_invalid", "combined_link_unavailable",
                          "retry_requires_decision", "operator_outbound_review", "execution_blocked",
                          "execution_failed", "execution_unknown", "execution_submitted"})


def _reason_kind(value) -> str:
    if isinstance(value, str) and value in REASON_KINDS:
        return value
    if isinstance(value, str) and re.fullmatch(r"intent_[0-9]{1,6}", value):
        return "intent_invalid"
    return "other_review"


def _outcome(state: str, reason: str, *, definitely_not_sent: bool = False, retryable: bool = False,
             http_status: int | None = None, api_code: int | None = None) -> dict:
    result = {"state": state, "reason": reason, "definitely_not_sent": definitely_not_sent,
              "retryable": retryable, "api_accepted": False, "receiver_visible": False, "read": False}
    if http_status is not None:
        result["http_status"] = http_status
    if api_code is not None:
        result["api_code"] = api_code
    return result


class _DeliveryError(RuntimeError):
    def __init__(self, outcome: dict):
        super().__init__(outcome["reason"])
        self.outcome = outcome


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class FeishuIssueNotifier:
    """Send only fixed issue metadata to the operator-configured bot chat.

    An injected transport receives method, full URL, headers, body bytes and
    timeout, and returns an HTTP status and response bytes. It must not retry.
    """

    def __init__(self, app_id: str, secret_file: str | Path, chat_id: str, workbench_url: str,
                 enabled: bool = False, timeout: float = 20, transport=None):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("notification timeout must be positive")
        self.app_id = app_id.strip() if isinstance(app_id, str) else ""
        self.secret_file = str(secret_file) if secret_file else ""
        self.chat_id = chat_id.strip() if isinstance(chat_id, str) else ""
        self.workbench_url = workbench_url.strip() if isinstance(workbench_url, str) else ""
        self.enabled = enabled is True
        self.timeout = timeout
        self.transport = transport
        self._token = ""
        self._token_until = 0.0
        self._lock = threading.Lock()
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    @property
    def configured(self) -> bool:
        """Report configuration presence, without claiming link reachability."""
        try:
            parsed = urllib.parse.urlsplit(self.workbench_url)
            return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,200}", self.app_id)
                        and re.fullmatch(r"oc_[A-Za-z0-9_-]{1,200}", self.chat_id)
                        and self.secret_file and Path(self.secret_file).is_file()
                        and parsed.scheme in {"http", "https"} and parsed.hostname
                        and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment
                        and not any(character.isspace() for character in self.workbench_url))
        except (OSError, ValueError):
            return False

    @property
    def ready(self) -> bool:
        return self.enabled and self.configured

    def _http(self, method: str, url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=timeout) as response:
                return response.status, response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            try:
                return error.code, error.read(MAX_RESPONSE_BYTES + 1)
            finally:
                error.close()

    def _request(self, endpoint: str, payload: dict, *, token: str = "", auth: bool = False) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            status, raw = (self.transport or self._http)("POST", FEISHU_API + endpoint, headers, body, self.timeout)
            if type(status) is not int or not 100 <= status <= 599 or not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError("invalid notification response")
        except Exception:
            raise _DeliveryError(_outcome("failed" if auth else "unknown", "feishu_transport_unconfirmed",
                                          definitely_not_sent=auth, retryable=auth)) from None
        try:
            response = json.loads(raw)
            api_code = response.get("code") if isinstance(response, dict) else None
            if type(api_code) is not int:
                raise ValueError("invalid notification receipt")
        except (ValueError, UnicodeError):
            response, api_code = {}, None
        if 200 <= status < 300 and api_code == 0:
            return response
        if auth:
            retryable = status in {408, 425, 429} or status >= 500 or api_code in RETRY_CODES or api_code is None
            raise _DeliveryError(_outcome("failed" if retryable else "blocked", "feishu_auth_rejected",
                                          definitely_not_sent=True, retryable=retryable,
                                          http_status=status, api_code=api_code))
        if api_code in RETRY_CODES and (200 <= status < 300 or status == 429):
            raise _DeliveryError(_outcome("failed", "feishu_rate_limited", definitely_not_sent=True,
                                          retryable=True, http_status=status, api_code=api_code))
        if 300 <= status < 400 or status in {400, 401, 403, 404, 405, 413, 415, 422} or api_code in REJECTION_CODES:
            raise _DeliveryError(_outcome("blocked", "feishu_send_rejected", definitely_not_sent=True,
                                          http_status=status, api_code=api_code))
        raise _DeliveryError(_outcome("unknown", "feishu_send_unconfirmed", http_status=status, api_code=api_code))

    def _access_token(self) -> str:
        if self._token and self._token_until > time.monotonic():
            return self._token
        try:
            with Path(self.secret_file).open(encoding="utf-8") as source:
                secret = source.read(8193).strip()
            if not secret or len(secret) > 8192 or any(character.isspace() for character in secret):
                raise ValueError("invalid credential")
        except (OSError, ValueError, UnicodeError):
            raise _DeliveryError(_outcome("blocked", "feishu_credentials_unavailable", definitely_not_sent=True)) from None
        response = self._request("/auth/v3/tenant_access_token/internal", {"app_id": self.app_id, "app_secret": secret}, auth=True)
        token, expire = response.get("tenant_access_token"), response.get("expire")
        if (not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,4096}", token)
                or isinstance(expire, bool) or not isinstance(expire, (int, float)) or not math.isfinite(expire) or expire <= 0):
            raise _DeliveryError(_outcome("failed", "feishu_auth_incomplete", definitely_not_sent=True, retryable=True))
        self._token, self._token_until = token, time.monotonic() + max(0, expire - 60)
        return token

    def send(self, action_key: str, issue: dict) -> dict:
        """Return API acceptance separately from receiver visibility and reading."""
        if not self.ready:
            return _outcome("blocked", "feishu_not_configured", definitely_not_sent=True)
        identifier = issue.get("id")
        if (not isinstance(action_key, str) or not action_key or not isinstance(identifier, str)
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", identifier) or issue.get("state") != "open"):
            return _outcome("blocked", "notification_issue_invalid", definitely_not_sent=True)
        card = {"config": {"wide_screen_mode": True, "enable_forward": False},
                "header": {"template": "orange", "title": {"tag": "plain_text", "content": "贸易事项待人工决定"}},
                "elements": [{"tag": "div", "text": {"tag": "plain_text", "content":
                    "事项ID：" + identifier + "\n原因类型：" + _reason_kind(issue.get("reason")) + "\n状态：open"}},
                    {"tag": "action", "actions": [{"tag": "button", "type": "primary",
                        "text": {"tag": "plain_text", "content": "打开工作台"},
                        "url": self.workbench_url.rstrip("/") + "#issue=" + urllib.parse.quote(identifier, safe="")}]}]}
        payload = {"receive_id": self.chat_id, "msg_type": "interactive",
                   "content": json.dumps(card, ensure_ascii=False, allow_nan=False),
                   "uuid": hashlib.sha256(action_key.encode("utf-8")).hexdigest()[:40]}
        with self._lock:
            try:
                token = self._access_token()
                response = self._request("/im/v1/messages?receive_id_type=chat_id", payload, token=token)
                data = response.get("data")
                message_id = data.get("message_id") if isinstance(data, dict) else None
                if (not isinstance(message_id, str) or not re.fullmatch(r"om_[A-Za-z0-9_-]{1,128}", message_id)
                        or token in message_id):
                    return _outcome("unknown", "feishu_message_receipt_missing")
                return {**_outcome("submitted", "feishu_api_accepted"), "message_id": message_id, "api_accepted": True}
            except _DeliveryError as error:
                return error.outcome
            except Exception:
                return _outcome("unknown", "feishu_send_unconfirmed")


class IssueNotificationDispatcher:
    """Persist each open issue version once and send only safely claimable work."""

    def __init__(self, store, notifier: FeishuIssueNotifier, clock=None):
        self.store = store
        self.notifier = notifier
        self.clock = clock or store.clock
        self._lock = threading.Lock()

    def _queue_open(self) -> int:
        queued = 0
        with self.store.transaction():
            for issue in self.store.list("issue"):
                if issue.get("state") != "open" or issue.get("reason") == ISSUE_REASON:
                    continue
                identity = json.dumps([self.store.scope, issue["id"], issue["_version"]], ensure_ascii=False)
                key = "notification:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:40]
                if self.store.action(key):
                    continue
                payload = {"scope": self.store.scope, "issue_id": issue["id"], "issue_version": issue["_version"],
                           "reason": _reason_kind(issue.get("reason")), "state": "open"}
                self.store.queue(key, "notification", issue["id"], payload,
                                 group_id=issue.get("group_id", ""), merchant_id=issue.get("merchant_id", ""))
                self.store.audit(key + ":queued", "human_notification_queued", issue.get("group_id", ""), issue["id"],
                                 "feishu_notification", payload)
                queued += 1
        return queued

    def _audit(self, action: dict, state: str, outcome: dict) -> None:
        self.store.audit(action["action_key"] + ":" + state + ":" + str(action["attempts"]),
                         "human_notification_" + state, action["group_id"], action["subject"], "feishu_notification", outcome)

    def _current_issue(self, action: dict) -> dict | None:
        payload = action["payload"]
        issue = self.store.get("issue", payload.get("issue_id", "")) if payload.get("scope") == self.store.scope else None
        return issue if issue and issue.get("state") == "open" and issue.get("reason") != ISSUE_REASON and issue["_version"] == payload.get("issue_version") else None

    def flush(self, limit: int = 50) -> dict:
        if type(limit) is not int or limit < 0:
            raise ValueError("notification limit must be a nonnegative integer")
        counts = {name: 0 for name in ("queued", "checked", "submitted", "retried", "blocked", "failed", "unknown", "cancelled", "skipped")}
        if not self._lock.acquire(blocking=False):
            return counts
        try:
            counts["queued"] = self._queue_open()
            if limit == 0:
                return counts
            for action in self.store.actions(("queued", "executing")):
                if action["kind"] != "notification" or counts["checked"] >= limit:
                    continue
                timestamp = self.clock()
                if ((action["state"] == "queued" and action["due_at"] > timestamp)
                        or (action["state"] == "executing" and action["lease_until"] > timestamp)):
                    continue
                counts["checked"] += 1
                key = action["action_key"]
                with self.store.transaction():
                    if self.store.recover_expired(key):
                        outcome = _outcome("unknown", "notification_lease_expired")
                        self.store.settle(key, "unknown", outcome)
                        self._audit(action, "unknown", outcome)
                        counts["unknown"] += 1
                    current = self.store.action(key)
                    if current["state"] != "queued":
                        counts["skipped"] += 1
                        continue
                    issue = self._current_issue(current)
                    if not issue:
                        outcome = _outcome("cancelled", "notification_issue_stale", definitely_not_sent=True)
                        if self.store.settle(key, "cancelled", outcome):
                            self._audit(current, "cancelled", outcome)
                            counts["cancelled"] += 1
                        continue
                    if not self.notifier.ready or current["due_at"] > self.clock():
                        counts["skipped"] += 1
                        continue
                    claimed = self.store.claim(key, lease_seconds=max(120, math.ceil(self.notifier.timeout * 2 + 30)))
                if not claimed:
                    counts["skipped"] += 1
                    continue
                with self.store.transaction():
                    issue = self._current_issue(claimed)
                    if not issue:
                        outcome = _outcome("cancelled", "notification_issue_stale", definitely_not_sent=True)
                        if self.store.settle(key, "cancelled", outcome, token=claimed["lease_token"]):
                            self._audit(claimed, "cancelled", outcome)
                            counts["cancelled"] += 1
                        continue
                try:
                    outcome = self.notifier.send(key, issue)
                except Exception:
                    outcome = _outcome("unknown", "feishu_send_unconfirmed")
                state = outcome["state"]
                retry = outcome.get("retryable") is True and outcome.get("definitely_not_sent") is True
                if retry and claimed["attempts"] < MAX_ATTEMPTS:
                    state = "queued"
                    outcome = {**outcome, "state": state, "retry_at": self.clock() + RETRY_SECONDS * 2 ** (claimed["attempts"] - 1)}
                elif retry:
                    state = "failed"
                    outcome = {**outcome, "state": state, "reason": "feishu_retry_limit", "retryable": False}
                with self.store.transaction():
                    if self.store.settle(key, state, outcome, token=claimed["lease_token"]):
                        if state == "queued":
                            self.store.reschedule(key, outcome["retry_at"])
                        self._audit(claimed, state, outcome)
                        counts["retried" if state == "queued" else state] += 1
                    else:
                        counts["skipped"] += 1
            return counts
        finally:
            self._lock.release()
