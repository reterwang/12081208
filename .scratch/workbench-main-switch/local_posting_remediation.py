"""Submit one scoped product correction through the existing quote-then-mention transport."""

import hashlib

from middle_platform.config import read_secret
from middle_platform.contracts import JsonEndpoint
from middle_platform.inbound import is_wecom_recovery
from middle_platform.posting_compliance import (
    CORRECTION_DECISION_GRACE, CORRECTION_MAX_INTAKE_DELAY, CORRECTION_VIOLATIONS, PUBLICATION_REMINDER_TEXT,
    configured_publication_plan, wecom_event_id,
)
from middle_platform.wecom_group_whitelist import ROUTE_FIELDS
from middle_platform.wecom_reply_configuration import ADVERTISEMENT_SCENARIO, PROMOTION_SCENARIO


USER_CONFIG = {
    "request_timeout_seconds": 20,
    "max_intake_delay_seconds": CORRECTION_MAX_INTAKE_DELAY,
    "submission_ttl_seconds": 45,
    "decision_grace_seconds": CORRECTION_DECISION_GRACE,
}
PATH = "/v1/channel/wecom-test-purchase-quote"
PURPOSE = "posting_publication_correction"
OPERATION = "native_quote_then_mention"
KEY_PREFIX = "wecom-posting-correction:"
COMMANDS = {"quote": 11068, "mention": 11069}


class LocalPostingRemediation:
    def __init__(self, trade, configuration, route):
        self.trade, self.store = trade, trade.store
        self.configuration, self.route = dict(configuration), dict(route)
        self.started_at, self.activation = trade.posting.started_at, trade.posting.activation
        self.key_digest = trade.test_purchase_quotes.key_digest
        self.endpoint = JsonEndpoint(configuration["quote_url"], configuration["quote_key_file"],
                                     timeout=USER_CONFIG["request_timeout_seconds"])

    @property
    def configured(self):
        settings, patrol = self.trade.settings, getattr(self.trade, "local_test_patrol", None)
        try:
            credential = read_secret(self.configuration["quote_key_file"])
            if hashlib.sha256(credential.encode()).hexdigest() != self.key_digest:
                return False
        except ValueError:
            return False
        return bool(isinstance(patrol, dict) and set(patrol) == {"enabled", "reminders_enabled", "route"}
            and patrol["enabled"] is True and patrol["reminders_enabled"] is True and patrol["route"] == self.route
            and settings.wecom_group_mode == self.trade.group_whitelist.mode == "test"
            and settings.posting_compliance_enabled and settings.posting_reminders_enabled
            and not settings.send_enabled and not settings.reply_planning_enabled
            and self.route == self.trade.backend.route and self.activation == self.trade.posting.activation
            and self.configuration["enabled"] is True
            and self.endpoint.url == self.configuration["quote_url"]
            and self.endpoint.key_file == self.configuration["quote_key_file"])

    def source_current(self, event):
        if not self.configured or not isinstance(event, dict) or is_wecom_recovery(event):
            return False
        source = self.store.event_record(event.get("event_id", ""))
        occurred, now = event.get("occurred_at"), self.trade.clock()
        return bool(source and source["result"].get("accepted") is True and not source["result"].get("ignored")
            and source["payload"] == event and event.get("type") == "wechat.message" and event.get("direction") == "in"
            and all(event.get(field) == value for field, value in self.route.items())
            and event.get("conversation_id") == self.route["group_id"]
            and event.get("event_id") == wecom_event_id(self.route["binding_id"], self.route["account_id"],
                                                       self.route["group_id"], event.get("message_id"))
            and type(occurred) is int and self.started_at < occurred <= now + 5
            and 0 <= source["created_at"] - occurred <= USER_CONFIG["max_intake_delay_seconds"]
            and now <= occurred + self.trade.settings.batch_seconds + USER_CONFIG["decision_grace_seconds"]
            and self.trade.wecom_source_current(event))

    @staticmethod
    def _outcome(action, event):
        return {"state": "unknown", "remediation_status": "unknown", "reason": "posting_correction_submission_unknown",
            "action_key": action["action_key"], "purpose": PURPOSE, "operation": OPERATION,
            "quoted_message_id": event["message_id"], "mention_member_ids": [event["sender_id"]],
            "receiver_visible": False, "recipient_read": False, "synthetic": False,
            "proof_level": "none", "definitely_not_sent": False,
            "steps": {name: {"command": command, "state": "unknown", "proof_level": "none",
                             "reason": "posting_correction_submission_unknown"} for name, command in COMMANDS.items()}}

    def send(self, action, event, reason, eligible):
        outcome = self._outcome(action, event)
        plan = action["payload"].get("reply_plan")
        quote_enabled = plan["quote_enabled"] if plan is not None else True
        mention_enabled = plan["mention_enabled"] if plan is not None else True
        for name, enabled in (("quote", quote_enabled), ("mention", mention_enabled)):
            if not enabled:
                outcome["steps"][name].update(state="not_sent", reason="configured_disabled")
        if not mention_enabled:
            outcome["mention_member_ids"] = []
        if plan is not None and (not plan["valid"] or not (quote_enabled or mention_enabled)):
            outcome.update(state="blocked", remediation_status="not_sent", definitely_not_sent=True,
                           reason="configured_disabled" if plan["valid"] else "reply_configuration_invalid")
            for name, enabled in (("quote", quote_enabled), ("mention", mention_enabled)):
                if enabled:
                    outcome["steps"][name].update(state="not_sent", reason=outcome["reason"])
            return outcome
        if (reason not in CORRECTION_VIOLATIONS or (reason == ADVERTISEMENT_SCENARIO
                and (plan or {}).get("scenario") != ADVERTISEMENT_SCENARIO) or not self.source_current(event) or not eligible()):
            outcome.update(state="blocked", remediation_status="not_sent", reason="posting_correction_no_longer_eligible",
                           definitely_not_sent=True)
            for name, enabled in (("quote", quote_enabled), ("mention", mention_enabled)):
                if enabled:
                    outcome["steps"][name].update(state="not_sent", reason=outcome["reason"])
            return outcome
        body = {**{field: self.route[field] for field in ROUTE_FIELDS if field != "group_id"},
            "conversation_id": self.route["group_id"], "source_event_id": event["event_id"],
            "message_id": event["message_id"], "sender_id": event["sender_id"],
            "text": plan["quote_text"] if plan is not None else PUBLICATION_REMINDER_TEXT,
            "expires_at": int(self.trade.clock()) + USER_CONFIG["submission_ttl_seconds"],
            "purpose": PURPOSE, "reason": reason}
        if plan is not None and (reason != PROMOTION_SCENARIO or configured_publication_plan(plan)):
            body.update(quote_enabled=quote_enabled, mention_enabled=mention_enabled,
                        mention_text=plan["mention_text"])
        key = KEY_PREFIX + event["event_id"].removeprefix("scrm:wecom:")
        outcome["transport_action_key"] = key
        try:
            receipt = self.endpoint.request("POST", PATH, body)
        except Exception:
            return outcome
        expected = {field: body[field] for field in ("scope", "binding_id", "account_id", "conversation_id", "source_event_id")}
        expected.update(action_key=key, purpose=PURPOSE, operation=OPERATION, quoted_message_id=event["message_id"],
                        mention_member_ids=[event["sender_id"]] if mention_enabled else [], receiver_visible=False)
        if not isinstance(receipt, dict) or any(receipt.get(field) != value for field, value in expected.items()):
            return outcome
        steps = receipt.get("steps")
        if not isinstance(steps, dict) or set(steps) != set(COMMANDS):
            return outcome
        for name, command in COMMANDS.items():
            step = steps[name]
            if (not isinstance(step, dict) or type(step.get("command")) is not int or step["command"] != command
                    or step.get("state") not in ("submitted", "unknown", "blocked", "not_sent")
                    or step.get("proof_level") != ("submission" if step["state"] == "submitted" else "none")
                    or not isinstance(step.get("reason"), str) or len(step["reason"]) > 128):
                return outcome
            if plan is not None and not plan[name + "_enabled"] and (
                    step["state"] != "not_sent" or step["reason"] != "configured_disabled"):
                return outcome
        quote, mention = steps["quote"], steps["mention"]
        if (quote_enabled and quote["state"] == "submitted") or not quote_enabled:
            complete = (not mention_enabled or mention["state"] == "submitted")
            if not quote_enabled and not complete:
                blocked = mention["state"] in ("blocked", "not_sent")
                if receipt.get("state") != ("blocked" if blocked else "unknown") or receipt.get("proof_level") != "none":
                    return outcome
                outcome.update(state="blocked" if blocked else "unknown", remediation_status="not_sent" if blocked else "unknown",
                               definitely_not_sent=blocked, reason="posting_correction_rejected_by_channel" if blocked else
                               "posting_correction_submission_unknown")
                outcome["steps"] = {name: {field: step[field] for field in ("command", "state", "proof_level", "reason")}
                                    for name, step in steps.items()}
                return outcome
            if receipt.get("state") != ("submitted" if complete else "partial") or receipt.get("proof_level") != "submission":
                return outcome
            outcome.update(state="submitted" if complete else "unknown", remediation_status="submitted" if complete else "partial",
                           proof_level="submission", reason="posting_correction_submitted_not_delivered" if complete else
                           "posting_correction_quote_submitted_mention_incomplete")
        else:
            blocked = quote["state"] in ("blocked", "not_sent")
            if (mention["state"] != "not_sent" or receipt.get("state") != ("blocked" if blocked else "unknown")
                    or receipt.get("proof_level") != "none"):
                return outcome
            outcome.update(state="blocked" if blocked else "unknown", remediation_status="not_sent" if blocked else "unknown",
                           definitely_not_sent=blocked, reason="posting_correction_rejected_by_channel" if blocked else
                           "posting_correction_submission_unknown")
        outcome["steps"] = {name: {field: step[field] for field in ("command", "state", "proof_level", "reason")}
                            for name, step in steps.items()}
        if quote["state"] == "submitted" and receipt.get("quote_local_echo_confirmed") is True:
            outcome["local_echo_confirmed"] = True
            outcome["steps"]["quote"]["confirmation"] = "local_outbound_echo"
        return outcome
