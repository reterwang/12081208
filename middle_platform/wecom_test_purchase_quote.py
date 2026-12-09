"""One optional quote-and-mention reply per fresh test purchase."""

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
OPERATION = "native_quote_then_mention"
COMMANDS = {"quote": 11068, "mention": 11069}


class WeComTestPurchaseQuotes:
    kind = "wecom_test_purchase_quote"

    def __init__(self, trade):
        self.trade, self.store = trade, trade.store
        settings = trade.settings
        self.started_at = trade.clock()
        self.session = uuid4().hex
        self._next_inspections = {}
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
            return {**{field: receipt[field] for field in (
                "status", "reason", "action_key", "quoted_message_id", "updated_at", "submission", "local_echo",
                "operation", "mention_member_ids", "steps", "reply_plan") if field in receipt},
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
            if (entry["status"] not in ("unknown", "submitted", "partial")
                    or entry["status"] == "submitted" and "local_echo" in entry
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
            expected = {**body, "message_id": row["message_id"], "sender_id": row["sender_id"],
                        "text": entry.get("reply_plan", {}).get("quote_text", row.get("reply_preview", {}).get("text"))}
            if not self._apply_receipt(receipt, expected, key, updated) or updated == entry:
                continue
            with self.store.transaction():
                if self.store.get(self.kind, event_id) == entry:
                    self.store.put(self.kind, event_id, updated, expected_version=entry["_version"])
                    frozen = self.store.get("wecom_purchase_first_local_request", event_id)
                    if frozen:
                        self._baseline_receipt(receipt, frozen["request"], entry, frozen["snapshot"])

    def _attempt(self, row):
        event_id, route = row["event_id"], _coordinates(row)
        key = KEY_PREFIX + event_id.removeprefix("scrm:wecom:")
        with self.store.transaction():
            if self.store.get(self.kind, event_id) or self.store.get(self.trade.group_rules.decision_kind, event_id) != row:
                return
            gate = row["test_quote_gate"]
            reason = gate["reason"] if gate["session"] == self.session else "test_quote_from_previous_start"
            preview = row.get("reply_preview", {})
            plan = preview.get("reply_plan")
            operation = preview.get("operation", "native_quote")
            configured = preview.get("legacy_contract") is False and plan is not None
            enabled = {"quote": plan["quote_enabled"] if plan else True,
                       "mention": plan["mention_enabled"] if plan else operation == OPERATION}
            if plan and not reason:
                reason = (plan["reason"] if not plan["valid"] else "configured_disabled" if not any(enabled.values()) else None)
            if operation not in ("native_quote", OPERATION):
                reason = "test_quote_operation_unsupported"
            commands = {"quote": 11068} if operation != OPERATION else COMMANDS
            first = next((name for name in commands if enabled[name]), None)
            entry = self.store.put(self.kind, event_id, {"route": route, "action_key": key,
                "quoted_message_id": row["message_id"], "status": "not_sent" if reason else "unknown",
                "operation": operation,
                **({"mention_member_ids": [row["sender_id"]] if enabled["mention"] else []} if operation == OPERATION else {}),
                **({"reply_plan": plan, "configured_segments": configured} if plan else {}),
                "steps": {name: {"command": command, "state": "unknown" if name == first and not reason else "not_sent",
                                 "proof_level": "none", "reason": "configured_disabled" if not enabled[name] and plan and plan["valid"]
                                 else reason or (f"native_{name}_submission_unknown" if name == first else "quote_not_submitted")}
                          for name, command in commands.items()},
                "reason": reason or "test_quote_submission_unknown"}, expected_version=0)
            if reason:
                return
        capture = {} if self.trade.purchase_followup.local is not None and row["state"] == "matched" else None
        with self.store.transaction():
            try:
                body, reason = self._prepare(row) if capture is None else self._prepare(row, capture=capture)
            except Exception:
                body, reason = None, "test_quote_preflight_unavailable"
            if body is None:
                entry.update(status="not_sent", reason=reason)
                for step in entry["steps"].values():
                    if step["reason"] != "configured_disabled":
                        step.update(state="not_sent", reason=reason)
            elif capture is None:
                self._submit(body, key, entry)
            else:
                self.store.put("wecom_purchase_first_local_request", event_id, {"request": body,
                    "snapshot": capture.get("snapshot")}, expected_version=0)
            if body is None or capture is None:
                self.store.put(self.kind, event_id, entry, expected_version=entry["_version"])
                return
        receipt = self._submit(body, key, entry)
        with self.store.transaction():
            self.store.put(self.kind, event_id, entry, expected_version=entry["_version"])
            self._baseline_receipt(receipt, body, entry, capture.get("snapshot"))

    def _prepare(self, row, *, capture=None):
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
        if preview.get("operation") not in ("native_quote", OPERATION):
            return None, "test_quote_operation_unsupported"
        if reason := self._block(row, due):
            return None, reason
        if capture is not None and len(matches) == len(preview.get("inventory_versions", [])) and all(
                {field: match.get(field) for field in ("sku", "excel_version", "excel_sha256")} == version
                for match, version in zip(matches, preview["inventory_versions"])):
            capture["snapshot"] = self.trade.purchase_followup.capture(row, matches)
        options = {"mention_author": preview["operation"] == OPERATION}
        if preview.get("legacy_contract") is False:
            plan = preview["reply_plan"]
            options = {field: plan[field] for field in ("quote_enabled", "mention_enabled", "mention_text")}
        return {"scope": row["scope"], "binding_id": row["binding_id"], "account_id": row["account_id"],
                "conversation_id": row["group_id"], "source_event_id": row["event_id"],
                "message_id": row["message_id"], "sender_id": row["sender_id"], "text": preview["text"],
                "expires_at": int(self._expires(row, due)), **options}, None

    def _submit(self, body, key, entry):
        try:
            receipt = self.endpoint.request("POST", PATH, body)
        except Exception:
            return
        self._apply_receipt(receipt, body, key, entry)
        return receipt

    def _baseline_receipt(self, receipt, body, entry, snapshot):
        if not snapshot:
            return
        from .wecom_purchase_followup import complete_submission, request_fingerprint

        expected = {**{field: body[field] for field in ("scope", "binding_id", "account_id", "conversation_id",
                    "source_event_id", "sender_id", "expires_at")}, "action_key": entry["action_key"],
                    "quoted_message_id": body["message_id"], "request_hash": request_fingerprint(body),
                    "operation": entry["operation"]}
        if (not isinstance(receipt, dict) or any(receipt.get(field) != value for field, value in expected.items())
                or type(receipt.get("expires_at")) is not int or receipt.get("receiver_visible") is not False
                or receipt.get("recipient_read") is not False):
            return
        enabled = {"quote": body.get("quote_enabled", True),
                   "mention": body.get("mention_enabled", body.get("mention_author", True))}
        if entry["operation"] == OPERATION and receipt.get("mention_member_ids") != ([body["sender_id"]] if enabled["mention"] else []):
            return
        if entry["operation"] == "native_quote" and isinstance(receipt.get("steps"), dict) and set(receipt["steps"]) == {"quote"}:
            receipt = {**receipt, "steps": {**receipt["steps"], "mention": {"command": COMMANDS["mention"],
                "state": "not_sent", "proof_level": "none", "reason": "configured_disabled"}}}
        submission = receipt.get("submission")
        if receipt.get("state") == "local_echo_confirmed" and self._valid_echo(receipt.get("local_echo"), body) and isinstance(submission, dict):
            receipt = {**receipt, **submission}
        if complete_submission(receipt, enabled):
            self.trade.purchase_followup.promote(snapshot, entry["action_key"])

    def _apply_receipt(self, receipt, body, key, entry):
        if (not isinstance(receipt, dict)
                or any(receipt.get(field) != body[field] for field in (
                    "scope", "binding_id", "account_id", "conversation_id", "source_event_id"))
                or receipt.get("action_key") != key or receipt.get("quoted_message_id") != body["message_id"]
                or receipt.get("receiver_visible") is not False or receipt.get("recipient_read", False) is not False):
            return False
        if entry.get("operation") == OPERATION:
            return self._apply_mention_receipt(receipt, body, entry)
        if entry.get("operation") not in (None, "native_quote") or receipt.get("operation") not in (None, "native_quote"):
            return False
        submission = receipt.get("submission")
        if submission is None and receipt.get("state") in ("submitted", "blocked", "unknown"):
            submission = {"state": receipt["state"], "reason": receipt.get("reason", ""),
                          "proof_level": receipt.get("proof_level")}
        if (not isinstance(submission, dict) or not isinstance(submission.get("reason"), str)
                or len(submission["reason"]) > 128 or (submission.get("state"), submission.get("proof_level"))
                not in (("submitted", "submission"), ("blocked", "none"), ("unknown", "none"))):
            return False
        echo = receipt.get("local_echo")
        if receipt.get("state") == "local_echo_confirmed":
            if (receipt.get("proof_level") != "local_echo_confirmed" or submission["state"] == "blocked"
                    or not self._valid_echo(echo, body)):
                return False
            entry.update(status="local_echo_confirmed", reason="native_quote_local_echo_not_delivered",
                         submission=submission, local_echo=echo)
            return True
        if (receipt.get("state"), receipt.get("proof_level")) != (submission["state"], submission["proof_level"]):
            return False
        status = {"submitted": "submitted", "blocked": "not_sent", "unknown": "unknown"}[submission["state"]]
        reason = {"submitted": "native_quote_submitted_not_delivered", "blocked": "native_quote_rejected_by_channel",
                  "unknown": "test_quote_submission_unknown"}[submission["state"]]
        entry.update(status=status, reason=reason, submission=submission)
        if "steps" in entry:
            entry["steps"] = {"quote": {"command": 11068, "state": status,
                                       "proof_level": submission["proof_level"],
                                       "reason": "" if status == "submitted" else reason}}
        return True

    def _valid_echo(self, echo, body):
        if not isinstance(echo, dict) or not isinstance(body.get("text"), str):
            return False
        message, observed = echo.get("message_id"), echo.get("observed_at")
        return (echo.get("status") == "confirmed" and isinstance(message, str) and 0 < len(message) <= 20
                and message.isascii() and message.isdecimal() and 0 < int(message) <= 2**64 - 1
                and message != body["message_id"] and type(observed) in (int, float) and math.isfinite(observed)
                and 0 < observed <= self.trade.clock()
                and echo.get("text_sha256") == hashlib.sha256(body["text"].encode("utf-8")).hexdigest())

    def _apply_mention_receipt(self, receipt, body, entry):
        steps, submission = receipt.get("steps"), receipt.get("submission")
        if submission is None:
            submission = {"state": receipt.get("state"), "reason": receipt.get("reason", ""),
                          "proof_level": receipt.get("proof_level")}
        plan = entry.get("reply_plan") if entry.get("configured_segments") else None
        enabled = {name: plan[name + "_enabled"] if plan else True for name in COMMANDS}
        if (receipt.get("operation") != OPERATION
                or receipt.get("mention_member_ids") != ([body["sender_id"]] if enabled["mention"] else [])
                or not isinstance(steps, dict) or steps.keys() != COMMANDS.keys()
                or not isinstance(submission, dict) or not isinstance(submission.get("reason"), str)
                or len(submission["reason"]) > 128):
            return False
        for name, command in COMMANDS.items():
            step = steps[name]
            if (not isinstance(step, dict) or type(step.get("command")) is not int or step["command"] != command
                    or step.get("state") not in ("submitted", "unknown", "blocked", "not_sent")
                    or step.get("proof_level") != ("submission" if step["state"] == "submitted" else "none")
                    or not isinstance(step.get("reason"), str) or len(step["reason"]) > 128):
                return False
            disabled = step["reason"] == "configured_disabled" and step["state"] == "not_sent"
            if disabled == enabled[name]:
                return False
        quote, mention = steps["quote"], steps["mention"]
        if not enabled["quote"]:
            state = {"not_sent": "blocked"}.get(mention["state"], mention["state"])
            proof = "submission" if state == "submitted" else "none"
        elif quote["state"] == "submitted":
            state, proof = ("submitted" if not enabled["mention"] or mention["state"] == "submitted" else "partial"), "submission"
        else:
            if mention["state"] != "not_sent":
                return False
            state, proof = ("blocked" if quote["state"] in ("blocked", "not_sent") else "unknown"), "none"
        if (submission.get("state"), submission.get("proof_level")) != (state, proof):
            return False
        echo = receipt.get("local_echo")
        if echo is not None:
            if quote["state"] not in ("submitted", "unknown") or not self._valid_echo(echo, body):
                return False
            if not enabled["mention"]:
                state, proof = "local_echo_confirmed", "local_echo_confirmed"
            elif quote["state"] == "unknown":
                state, proof = "partial", "local_echo_confirmed"
        if (receipt.get("state"), receipt.get("proof_level")) != (state, proof):
            return False
        reason = {"submitted": "native_quote_and_mention_submitted_not_delivered",
                  "blocked": "native_quote_rejected_by_channel", "unknown": "test_quote_submission_unknown"}.get(state)
        if state == "partial":
            reason = ("native_quote_local_echo_mention_not_sent" if quote["state"] == "unknown" else
                      "native_quote_submitted_mention_unknown" if mention["state"] == "unknown" else
                      "native_quote_submitted_mention_not_sent")
        if state == "submitted" and not all(enabled.values()):
            reason = "native_quote_submitted_not_delivered" if enabled["quote"] else "native_mention_submitted_not_delivered"
        if state == "local_echo_confirmed":
            reason = "native_quote_local_echo_not_delivered"
        entry.update(status="not_sent" if state == "blocked" else state, reason=reason, submission=submission,
                     steps={name: {field: step[field] for field in ("command", "state", "proof_level", "reason")}
                            for name, step in steps.items()})
        if echo is not None:
            entry["local_echo"] = echo
        return True
