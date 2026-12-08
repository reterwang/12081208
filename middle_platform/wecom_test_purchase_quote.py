"""One quote-then-mention reply per fresh test purchase, independent of ordinary senders."""

from datetime import datetime, timedelta
from uuid import uuid4

from .contracts import JsonEndpoint
from .inbound import is_wecom_recovery
from .wecom_group_rules import BEIJING, _coordinates, _minutes, route_key


PATH = "/v1/channel/wecom-test-purchase-quote"
KEY_PREFIX = "wecom-purchase-quote:"
MAX_INTAKE_DELAY = 30
MAX_DECISION_DELAY = 60
OPERATION = "native_quote_then_mention"
COMMANDS = {"quote": 11068, "mention": 11069}


class WeComTestPurchaseQuotes:
    kind = "wecom_test_purchase_quote"

    def __init__(self, trade):
        self.trade, self.store = trade, trade.store
        settings = trade.settings
        self.started_at = trade.clock()
        self.session = uuid4().hex
        self.endpoint = (JsonEndpoint(settings.wecom_test_quote_url, settings.wecom_test_quote_key_file, timeout=20)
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
            return {field: receipt[field] for field in ("status", "reason", "action_key", "quoted_message_id", "updated_at",
                                                       "operation", "mention_member_ids", "steps") if field in receipt}
        return None

    def run(self):
        if not self.configured:
            return
        for row in self.store.list(self.trade.group_rules.decision_kind):
            if row["state"] in ("matched", "empty") and "test_quote_gate" in row:
                self._attempt(row)

    def _attempt(self, row):
        event_id, route = row["event_id"], _coordinates(row)
        key = KEY_PREFIX + event_id.removeprefix("scrm:wecom:")
        with self.store.transaction():
            if self.store.get(self.kind, event_id) or self.store.get(self.trade.group_rules.decision_kind, event_id) != row:
                return
            gate = row["test_quote_gate"]
            reason = gate["reason"] if gate["session"] == self.session else "test_quote_from_previous_start"
            operation = "native_quote" if row.get("reply_preview", {}).get("operation") == "native_quote" else OPERATION
            commands = {"quote": 11068} if operation == "native_quote" else COMMANDS
            entry = self.store.put(self.kind, event_id, {"route": route, "action_key": key,
                "quoted_message_id": row["message_id"], "status": "not_sent" if reason else "unknown",
                "operation": operation,
                **({"mention_member_ids": [row["sender_id"]]} if operation == OPERATION else {}),
                "steps": {name: {"command": command, "state": "not_sent" if reason else "unknown",
                                 "proof_level": "none", "reason": reason or "test_quote_submission_unknown"}
                          for name, command in commands.items()},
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
                for step in entry["steps"].values():
                    step.update(state="not_sent", reason=reason)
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
        try:
            receipt = self.endpoint.request("POST", PATH, body)
        except Exception:
            return
        if (any(receipt.get(field) != body[field] for field in ("scope", "binding_id", "account_id", "conversation_id", "source_event_id"))
                or receipt.get("action_key") != key or receipt.get("quoted_message_id") != body["message_id"]
                or receipt.get("receiver_visible") is not False):
            return
        if entry.get("operation") == "native_quote":
            if receipt.get("operation") not in (None, "native_quote"):
                return
            if receipt.get("state") == "submitted" and receipt.get("proof_level") == "submission":
                entry.update(status="submitted", reason="native_quote_submitted_not_delivered")
                entry["steps"]["quote"].update(state="submitted", proof_level="submission", reason="")
            elif receipt.get("state") == "blocked" and receipt.get("proof_level") == "none":
                entry.update(status="not_sent", reason="native_quote_rejected_by_channel")
                entry["steps"]["quote"].update(state="not_sent", reason=entry["reason"])
            return
        steps = receipt.get("steps")
        if receipt.get("operation") != OPERATION:
            if receipt.get("operation") not in (None, "native_quote"):
                return
            if receipt.get("state") == "submitted" and receipt.get("proof_level") == "submission":
                entry.update(status="partial", reason="native_quote_submitted_mention_unverified")
                entry["steps"]["quote"].update(state="submitted", proof_level="submission", reason="")
            elif receipt.get("state") == "blocked" and receipt.get("proof_level") == "none":
                entry.update(status="not_sent", reason="native_quote_rejected_by_channel")
                for step in entry["steps"].values():
                    step.update(state="not_sent", reason=entry["reason"])
            return
        if (receipt.get("mention_member_ids") != [body["sender_id"]] or not isinstance(steps, dict)
                or set(steps) != set(COMMANDS)):
            return
        for name, command in COMMANDS.items():
            step = steps[name]
            if (not isinstance(step, dict) or type(step.get("command")) is not int or step["command"] != command
                    or step.get("state") not in ("submitted", "unknown", "blocked", "not_sent")
                    or step.get("proof_level") != ("submission" if step["state"] == "submitted" else "none")
                    or not isinstance(step.get("reason"), str) or len(step["reason"]) > 128):
                return
        quote, mention = steps["quote"], steps["mention"]
        if quote["state"] == "submitted":
            complete = mention["state"] == "submitted"
            if receipt.get("state") != ("submitted" if complete else "partial") or receipt.get("proof_level") != "submission":
                return
            status = "submitted" if complete else "partial"
            reason = ("native_quote_and_mention_submitted_not_delivered" if complete else
                      "native_quote_submitted_mention_unknown" if mention["state"] == "unknown" else
                      "native_quote_submitted_mention_not_sent")
        else:
            blocked = quote["state"] in ("blocked", "not_sent")
            if (mention["state"] != "not_sent" or receipt.get("state") != ("blocked" if blocked else "unknown")
                    or receipt.get("proof_level") != "none"):
                return
            status, reason = ("not_sent", "native_quote_rejected_by_channel") if blocked else ("unknown", "test_quote_submission_unknown")
        entry.update(status=status, reason=reason,
                     steps={name: {field: step[field] for field in ("command", "state", "proof_level", "reason")}
                            for name, step in steps.items()})
