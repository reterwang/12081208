"""Source-bound arrival transport for the explicitly enabled Excel test lane."""

import re

from middle_platform.inbound import is_wecom_recovery
from middle_platform.wecom_group_arrival_push import COMMANDS
from middle_platform.wecom_reply_configuration import ARRIVAL_SCENARIO


PATH = "/v1/channel/wecom-test-purchase-quote"
PREFIX = "wecom-purchase-arrival:"


class LocalArrivalPush:
    def __init__(self, trade):
        self.trade, self.quotes = trade, trade.test_purchase_quotes
        self.route = dict(trade.backend.route)

    def authorized(self, route):
        whitelist = self.trade.group_whitelist
        return (route == self.route and self.quotes is self.trade.test_purchase_quotes and whitelist.managed
                and whitelist.mode == "test" and whitelist.permit(route) and self.trade.settings.send_enabled is False
                and self.quotes.configured and self.quotes.endpoint.url == "http://127.0.0.1:18082")

    def prepare(self, transition, plan, sources, key, deadline):
        seller, buyer = sources
        for event, merchant, roles in ((seller, transition["match"]["merchant_id"], {"merchant"}),
                                       (buyer, transition["empty"]["merchant_id"], {"buyer", "merchant"})):
            record = self.trade.store.event_record(event["event_id"])
            received, occurred = record["created_at"], event["occurred_at"]
            if (is_wecom_recovery(event) or not self.quotes.started_at < min(received, occurred)
                    or not 0 <= received - occurred <= 30 or occurred > self.trade.clock()
                    or event["content"].get("wecom_posting") != {"quote_status": "none"}
                    or not self.trade.wecom_source_current(event)):
                return None, "native_source_not_authorized"
            member = self.trade.backend.resolve_member(event["sender_id"], self.route["group_id"])
            if (member.get("approved") is not True or member.get("membership_verified") is not True
                    or member.get("membership_state") != "joined" or member.get("member_role") not in roles
                    or member.get("merchant_id") != merchant):
                return None, "current_member_unverified"
        now = self.trade.clock()
        expires = int(min(now + 60, deadline, transition["arrival_push_gate"]["closes_at"]))
        if now >= expires:
            return None, "followup_expired"
        return {**{field: self.route[field] for field in ("scope", "binding_id", "account_id")},
                "conversation_id": self.route["group_id"], "source_event_id": seller["event_id"],
                "message_id": seller["message_id"], "sender_id": seller["sender_id"], "text": plan["quote_text"],
                "purchase_source_event_id": buyer["event_id"], "purchase_message_id": buyer["message_id"],
                "purchase_sender_id": buyer["sender_id"], "arrival_action_key": key, "purpose": ARRIVAL_SCENARIO,
                "expires_at": expires, **{field: plan[field] for field in ("quote_enabled", "mention_enabled", "mention_text")}}, None

    def submit(self, body):
        failure = "arrival_submission_unknown"
        result = {"status": "unknown", "reason": failure,
                  "steps": {name: {"state": "unknown" if body[name + "_enabled"] else "not_sent",
                                    "reason": failure if body[name + "_enabled"] else "configured_disabled",
                                    "command": command, "proof_level": "none"} for name, command in COMMANDS.items()}}
        try:
            receipt = self.quotes.endpoint.request("POST", PATH, body)
        except Exception:
            return result
        key = PREFIX + body["arrival_action_key"]
        expected = {**{field: body[field] for field in ("scope", "binding_id", "account_id", "conversation_id", "purpose",
                    "source_event_id", "sender_id", "purchase_source_event_id", "purchase_message_id", "purchase_sender_id",
                    "arrival_action_key", "expires_at")}, "quoted_message_id": body["message_id"],
                    "mention_member_ids": [body["purchase_sender_id"]] if body["mention_enabled"] else [],
                    "action_key": key, "operation": "native_quote_then_mention"}
        if (not isinstance(receipt, dict) or any(receipt.get(field) != value for field, value in expected.items())
                or type(receipt.get("expires_at")) is not int or receipt.get("receiver_visible") is not False
                or receipt.get("recipient_read") is not False):
            return result
        steps = receipt.get("steps")
        if not isinstance(steps, dict) or steps.keys() != COMMANDS.keys():
            return result
        for name, command in COMMANDS.items():
            step = steps[name]
            if (not isinstance(step, dict) or step.keys() != {"state", "reason", "command", "proof_level"}
                    or type(step["command"]) is not int or step["command"] != command
                    or step["state"] not in ("submitted", "blocked", "unknown", "not_sent")
                    or step["proof_level"] != ("submission" if step["state"] == "submitted" else "none")
                    or not isinstance(step["reason"], str) or not re.fullmatch(r"[a-z0-9_]{0,128}", step["reason"])
                    or (not step["reason"]) != (step["state"] == "submitted")
                    or (step["reason"] == "configured_disabled") == body[name + "_enabled"]
                    or not body[name + "_enabled"] and step["state"] != "not_sent"):
                return result
        if body["quote_enabled"] and steps["quote"]["state"] != "submitted" and steps["mention"]["state"] != "not_sent":
            return result
        enabled = [steps[name] for name in COMMANDS if body[name + "_enabled"]]
        incomplete = next((step for step in enabled if step["state"] != "submitted"), None)
        submitted = any(step["state"] == "submitted" for step in enabled)
        state = ("submitted" if not incomplete else "partial" if submitted else
                 "unknown" if incomplete["state"] == "unknown" else "blocked")
        proof = "submission" if submitted else "none"
        reason = incomplete["reason"] if incomplete else ""
        echo = receipt.get("arrival_quote_local_echo_confirmed")
        if (receipt.get("state") != state or receipt.get("proof_level") != proof or receipt.get("reason") != reason
                or receipt.get("submission") != {"state": state, "proof_level": proof, "reason": reason}
                or type(echo) is not bool or echo and steps["quote"]["state"] != "submitted"):
            return result
        if echo:
            steps["quote"]["confirmation"] = "local_outbound_echo"
        return {"steps": steps, "status": state, "receipt_id": key, "reason": reason or "submitted_not_delivered"}
