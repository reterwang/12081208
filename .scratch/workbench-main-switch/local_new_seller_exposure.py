"""S08-only transport bound to the reviewed local reply channel."""

from middle_platform.inbound import is_wecom_recovery
from middle_platform.wecom_reply_configuration import NEW_SELLER_SCENARIO


PATH = "/v1/channel/wecom-test-purchase-quote"
KEY_PREFIX = "wecom-new-seller-exposure:"
COMMANDS = {"quote": 11068, "mention": 11069}


class LocalNewSellerExposure:
    def __init__(self, trade):
        self.trade = trade
        self.quotes = trade.test_purchase_quotes
        self.route = dict(trade.backend.route)

    def live(self, row):
        whitelist = self.trade.group_whitelist
        if (row["route"] != self.route or self.quotes is not self.trade.test_purchase_quotes
                or whitelist.mode != "test" or not whitelist.managed or not whitelist.permit(self.route)
                or not self.quotes.configured or self.quotes.endpoint.url != "http://127.0.0.1:18082"):
            return "local_new_seller_channel_not_authorized"
        return None

    def prepare(self, row, source, plan):
        if is_wecom_recovery(source):
            return None, "wecom_recovery_no_send"
        if (not self.quotes.started_at < min(source["occurred_at"], row["received_at"])
                or not 0 <= row["received_at"] - source["occurred_at"] <= 30
                or source["occurred_at"] > self.trade.clock()
                or source["content"].get("wecom_posting") != {"quote_status": "none"}
                or not self.trade.wecom_source_current(source)):
            return None, "native_source_not_authorized"
        member = self.trade.backend.resolve_member(source["sender_id"], self.route["group_id"])
        if (member.get("approved") is not True or member.get("membership_verified") is not True
                or member.get("membership_state") != "joined" or member.get("member_role") != "merchant"
                or member.get("merchant_id") != row["merchant_id"] or source["sender_id"] != row["sender_id"]):
            return None, "current_member_unverified"
        return {**{field: self.route[field] for field in ("scope", "binding_id", "account_id")},
                "conversation_id": self.route["group_id"], "source_event_id": source["event_id"],
                "message_id": source["message_id"], "sender_id": source["sender_id"], "text": plan["quote_text"],
                "purpose": NEW_SELLER_SCENARIO, **{field: plan[field] for field in
                                                ("quote_enabled", "mention_enabled", "mention_text")}}, None

    def submit(self, body, expires):
        key = KEY_PREFIX + body["source_event_id"].removeprefix("scrm:wecom:")
        targets = {"quoted_message_id": body["message_id"],
                   "mention_member_ids": [body["sender_id"]] if body["mention_enabled"] else []}
        failure = "new_seller_submission_unknown"
        result = {**targets, "status": "unknown", "reason": failure,
                  "steps": {name: {"state": "unknown" if body[name + "_enabled"] else "not_sent",
                                    "reason": failure if body[name + "_enabled"] else "configured_disabled",
                                    "command": command, "proof_level": "none"}
                            for name, command in COMMANDS.items()}}
        try:
            receipt = self.quotes.endpoint.request("POST", PATH, {**body, "expires_at": expires})
        except Exception:
            return result
        expected = {**{field: body[field] for field in ("scope", "binding_id", "account_id", "conversation_id",
                    "source_event_id", "purpose")}, **targets, "action_key": key, "expires_at": expires,
                    "operation": "native_quote_then_mention", "receiver_visible": False, "recipient_read": False}
        if (any(receipt.get(field) != value for field, value in expected.items())
                or receipt.get("receiver_visible") is not False or receipt.get("recipient_read") is not False):
            return result
        steps = receipt.get("steps")
        if not isinstance(steps, dict) or steps.keys() != COMMANDS.keys():
            return result
        for name, command in COMMANDS.items():
            step = steps[name]
            if not isinstance(step, dict) or set(step) != {"state", "reason", "command", "proof_level"}:
                return result
            if (step["command"] != command or step["state"] not in ("submitted", "blocked", "unknown", "not_sent")
                    or step["proof_level"] != ("submission" if step["state"] == "submitted" else "none")
                    or not isinstance(step["reason"], str) or len(step["reason"]) > 128
                    or (step["reason"] == "configured_disabled") == body[name + "_enabled"]
                    or not body[name + "_enabled"] and step["state"] != "not_sent"):
                return result
        if body["quote_enabled"] and steps["quote"]["state"] != "submitted" and steps["mention"]["state"] != "not_sent":
            return result
        enabled = [steps[name] for name in COMMANDS if body[name + "_enabled"]]
        first_unsubmitted = next((step for step in enabled if step["state"] != "submitted"), None)
        has_submission = any(step["state"] == "submitted" for step in enabled)
        status = ("submitted" if first_unsubmitted is None else "partial" if has_submission else
                  "unknown" if first_unsubmitted["state"] == "unknown" else "blocked")
        if receipt.get("state") != status or receipt.get("proof_level") != ("submission" if has_submission else "none"):
            return result
        echo = (receipt.get("new_seller_quote_local_echo_confirmed") is True and steps["quote"]["state"] == "submitted")
        if echo:
            steps["quote"]["confirmation"] = "local_outbound_echo"
        return {**targets, "steps": steps, "status": status, "receipt_id": key,
                "quote_local_echo_confirmed": echo, "reason": first_unsubmitted["reason"] if first_unsubmitted else
                "new_seller_submitted_not_delivered"}
