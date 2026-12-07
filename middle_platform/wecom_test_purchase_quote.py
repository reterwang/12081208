"""One native quote per fresh CSV-test purchase, independent of ordinary senders."""

import hashlib
import math
from datetime import datetime, timedelta
from uuid import uuid4

from .contracts import JsonEndpoint
from .inbound import is_wecom_recovery
from .wecom_group_rules import BEIJING, _coordinates, _minutes, route_key


PATH = "/v1/channel/wecom-test-purchase-quote"
INSPECT_PATH = PATH + "/inspect"
KEY_PREFIX = "wecom-purchase-quote:"
MAX_INTAKE_DELAY = 30
MAX_DECISION_DELAY = 60
INSPECT_INTERVAL = 15


class WeComTestPurchaseQuotes:
    kind = "wecom_test_purchase_quote"

    def __init__(self, trade):
        self.trade, self.store = trade, trade.store
        settings = trade.settings
        self.started_at = trade.clock()
        self.session = uuid4().hex
        self._next_inspections = {}
        self.endpoint = (JsonEndpoint(settings.wecom_test_quote_url, settings.wecom_test_quote_key_file, timeout=12)
                         if settings.wecom_test_quote_enabled else None)

    @property
    def configured(self):
        settings = self.trade.settings
        return (self.endpoint is not None and settings.wecom_test_quote_enabled is True
                and settings.wecom_group_mode == "test" and not settings.send_enabled
                and not settings.posting_reminders_enabled and not settings.reply_planning_enabled
                and self.endpoint.url == settings.wecom_test_quote_url.rstrip("/")
                and self.endpoint.key_file == settings.wecom_test_quote_key_file)

    def _expires(self, row, due):
        now = datetime.fromtimestamp(self.trade.clock(), BEIJING)
        rules = self.trade.group_rules
        work_end = _minutes(rules._settings(route_key(row))["work_end"], end=True)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return min(due + MAX_DECISION_DELAY, int((midnight + timedelta(minutes=work_end)).timestamp()))

    def _block(self, row, due):
        route, rules = _coordinates(row), self.trade.group_rules
        whitelist = self.trade.group_whitelist
        if (not self.configured or not rules.test_inventory or route != rules.test_inventory.route
                or whitelist.mode != "test" or not whitelist.epoch(route)):
            return "test_quote_route_not_enabled"
        receipt = self.store.event_record(row["event_id"])
        if receipt and is_wecom_recovery(receipt["payload"]):
            return "wecom_recovery_no_send"
        if (not receipt or not self.trade.wecom_source_current(receipt["payload"])
                or row["occurred_at"] <= self.started_at
                or not 0 <= receipt["created_at"] - row["occurred_at"] <= MAX_INTAKE_DELAY):
            return "test_quote_source_not_fresh"
        window = rules.automatic_window(route, "purchase_lookup")
        if not window.get("activation_id") or window["activation_id"] != row.get("activation_id"):
            return "activation_changed"
        if not window["in_window"] or not rules.automatic_window(route, "purchase_lookup", at=due)["in_window"]:
            return "silent_outside_work_hours"
        if not due <= self.trade.clock() < self._expires(row, due):
            return "test_quote_window_elapsed"
        if self.trade.workbench_control is None or not self.trade.group_replies._workbench_allowed(row):
            return "automation_paused"
        return None

    def decision_gate(self, row, due):
        return {"session": self.session, "reason": self._block(row, due)}

    def snapshot(self, row):
        receipt = self.store.get(self.kind, row["event_id"])
        if receipt and receipt["route"] == _coordinates(row):
            return {**{field: receipt[field] for field in ("status", "reason", "action_key", "quoted_message_id", "updated_at")},
                    **{field: receipt[field] for field in ("submission", "local_echo") if field in receipt},
                    "receiver_visible": False, "recipient_read": False}
        return None

    def run(self):
        if not self.configured:
            return
        self.reconcile()
        for row in self.store.list(self.trade.group_rules.decision_kind):
            if row["state"] in ("matched", "empty") and "test_quote_gate" in row:
                self._attempt(row)

    def reconcile(self):
        if not self.configured:
            return
        for entry in self.store.list(self.kind):
            event_id = entry["id"]
            if (entry["status"] not in ("unknown", "submitted")
                    or self._next_inspections.get(event_id, 0) > self.trade.clock()):
                continue
            row = self.store.get(self.trade.group_rules.decision_kind, event_id)
            key = KEY_PREFIX + event_id.removeprefix("scrm:wecom:")
            if (not row or entry["route"] != _coordinates(row) or entry["action_key"] != key
                    or entry["quoted_message_id"] != row["message_id"]):
                continue
            self._next_inspections[event_id] = self.trade.clock() + INSPECT_INTERVAL
            body = {**{field: row[field] for field in ("scope", "binding_id", "account_id")},
                    "conversation_id": row["group_id"], "source_event_id": event_id,
                    "action_key": key, "quoted_message_id": row["message_id"]}
            try:
                receipt = self.endpoint.request("POST", INSPECT_PATH, body)
            except Exception:
                continue
            updated = dict(entry)
            expected = {**body, "message_id": row["message_id"], "text": row.get("reply_preview", {}).get("text")}
            if not self._apply_receipt(receipt, expected, key, updated) or updated == entry:
                continue
            with self.store.transaction():
                if self.store.get(self.kind, event_id) == entry:
                    self.store.put(self.kind, event_id, updated, expected_version=entry["_version"])

    def _attempt(self, row):
        event_id, route = row["event_id"], _coordinates(row)
        key = KEY_PREFIX + event_id.removeprefix("scrm:wecom:")
        with self.store.transaction():
            if self.store.get(self.kind, event_id) or self.store.get(self.trade.group_rules.decision_kind, event_id) != row:
                return
            gate = row["test_quote_gate"]
            reason = gate["reason"] if gate["session"] == self.session else "test_quote_from_previous_start"
            entry = self.store.put(self.kind, event_id, {"route": route, "action_key": key,
                "quoted_message_id": row["message_id"], "status": "not_sent" if reason else "unknown",
                "reason": reason or "test_quote_submission_unknown"}, expected_version=0)
            if reason:
                return
        with self.store.transaction():
            try:
                body, reason = self._prepare(row)
            except Exception:
                body, reason = None, "test_quote_preflight_unavailable"
            if body is None:
                entry.update(status="not_sent", reason=reason)
            else:
                self._submit(body, key, entry)
            self.store.put(self.kind, event_id, entry, expected_version=entry["_version"])

    def _prepare(self, row):
        rules = self.trade.group_rules
        due = row["occurred_at"] + rules._settings(route_key(row))["purchase_wait_minutes"] * 60
        if due != row["due_at"]:
            return None, "purchase_wait_changed"
        if reason := self._block(row, due):
            return None, reason
        verdict = rules._review_before_send(row["event_id"])
        if not verdict["allowed"] or verdict.get("record") != row:
            return None, verdict["reason"]
        state, _, matches = rules._lookup(row, row["filters"], row["quantity"])
        if state != row["state"] or [post["event_id"] for post in matches] != [post["event_id"] for post in row["matches"]]:
            return None, "lookup_result_changed"
        preview = rules._test_reply_preview(row, state)
        if not preview or preview != row["reply_preview"]:
            return None, "test_quote_preview_changed"
        if reason := self._block(row, due):
            return None, reason
        return {"scope": row["scope"], "binding_id": row["binding_id"], "account_id": row["account_id"],
                "conversation_id": row["group_id"], "source_event_id": row["event_id"],
                "message_id": row["message_id"], "sender_id": row["sender_id"], "text": preview["text"],
                "expires_at": int(self._expires(row, due))}, None

    def _submit(self, body, key, entry):
        self._next_inspections[body["source_event_id"]] = self.trade.clock() + INSPECT_INTERVAL
        try:
            receipt = self.endpoint.request("POST", PATH, body)
        except Exception:
            return
        self._apply_receipt(receipt, body, key, entry)

    def _apply_receipt(self, receipt, body, key, entry):
        if not isinstance(receipt, dict):
            return False
        if (any(receipt.get(field) != body[field] for field in ("scope", "binding_id", "account_id", "conversation_id", "source_event_id"))
                or receipt.get("action_key") != key or receipt.get("quoted_message_id") != body["message_id"]
                or receipt.get("receiver_visible") is not False or receipt.get("recipient_read", False) is not False):
            return False
        submission = receipt.get("submission")
        if submission is None and receipt.get("state") in ("submitted", "blocked", "unknown"):
            submission = {field: receipt.get(field) for field in ("state", "reason", "proof_level")}
        valid_submission = (isinstance(submission, dict) and isinstance(submission.get("reason"), str)
                            and (submission.get("state"), submission.get("proof_level"))
                            in (("submitted", "submission"), ("blocked", "none"), ("unknown", "none")))
        if receipt.get("state") == "local_echo_confirmed" and receipt.get("proof_level") == "local_echo_confirmed":
            echo = receipt.get("local_echo")
            if (not isinstance(echo, dict) or not valid_submission or submission["state"] == "blocked"
                    or not isinstance(body.get("text"), str)):
                return False
            message, observed = echo.get("message_id"), echo.get("observed_at")
            if (echo.get("status") != "confirmed" or not isinstance(message, str) or not 0 < len(message) <= 20 or not message.isascii()
                    or not message.isdecimal() or not 0 < int(message) <= 2**64 - 1 or message == body["message_id"]
                    or type(observed) not in (int, float) or not math.isfinite(observed) or not 0 < observed <= self.trade.clock()
                    or echo.get("text_sha256") != hashlib.sha256(body["text"].encode("utf-8")).hexdigest()):
                return False
            entry.update(status="local_echo_confirmed", reason="native_quote_local_echo_not_delivered",
                         submission=submission, local_echo=echo)
            return True
        if valid_submission:
            entry["submission"] = submission
        if receipt.get("state") == "submitted" and receipt.get("proof_level") == "submission":
            entry.update(status="submitted", reason="native_quote_submitted_not_delivered")
        elif receipt.get("state") == "blocked" and receipt.get("proof_level") == "none":
            entry.update(status="not_sent", reason="native_quote_rejected_by_channel")
        return True
