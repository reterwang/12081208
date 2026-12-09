"""The explicitly enabled local test lane for S09."""

import hmac
import re

from middle_platform.config import read_secret
from middle_platform.group_message_supplies import GroupMessageSupplies
from middle_platform.inbound import is_wecom_recovery
from middle_platform.wecom_purchase_followup import CATEGORY, PREFIX, request_fingerprint
from middle_platform.wecom_test_purchase_quote import COMMANDS, INSPECT_PATH, OPERATION, PATH


class LocalPurchaseFollowup:
    def __init__(self, trade, *, excel=None, stock_source=None):
        self.trade, self.quotes = trade, trade.test_purchase_quotes
        self.backend, self.rules, self.supplies = trade.backend, trade.group_rules, trade.message_supplies
        self.route, self.excel, self.stock_source = dict(self.backend.route), excel, stock_source

    def bound(self):
        return (self.trade.backend is self.backend and self.trade.group_rules is self.rules
                and self.trade.message_supplies is self.supplies and self.trade.test_purchase_quotes is self.quotes
                and self.quotes.configured and self.quotes.endpoint.url == "http://127.0.0.1:18082")

    def authorized(self, route):
        whitelist = self.trade.group_whitelist
        return (route == self.route and self.bound() and whitelist.managed and whitelist.mode == "test"
                and whitelist.permit(route) and self.trade.settings.send_enabled is False
                and self.trade.settings.reply_planning_enabled is False)

    def authenticate(self, authorization):
        if not self.bound() or not isinstance(authorization, str) or not authorization.isascii():
            return False
        credential = read_secret(self.quotes.endpoint.key_file)
        return hmac.compare_digest(authorization, "Bearer " + credential) and self.bound()

    def source_current(self, source):
        evidence = self.trade.store.event_record(source["event_id"])
        received, occurred = evidence["created_at"], source["occurred_at"]
        return (not is_wecom_recovery(source) and self.quotes.started_at < min(received, occurred)
                and 0 <= received - occurred <= 30 and occurred <= self.trade.clock()
                and source["content"].get("wecom_posting") == {"quote_status": "none"})

    def accepts_stock(self, match):
        return (self.excel is not None and match.get("synthetic") is True and match.get("data_source") == "sample"
                and match.get("coverage", {}).get("source") == self.stock_source
                and isinstance(match.get("specs"), dict))

    def proves_stock(self, row, filters, remaining, stocks):
        if not self.excel or not stocks:
            return False
        snapshot = self.excel.snapshot()
        state, _, matches = GroupMessageSupplies.lookup(self.supplies, row, filters, remaining,
                                                       pending_batch_eligible=self.supplies.pending_batch_eligible)
        if state != "matched":
            return False
        recommendable = {match["product_id"] for match in matches}
        for stock in stocks:
            product = snapshot["products"].get(stock["sku"])
            supply = self.trade.store.get("publication", stock["product_id"])
            if (snapshot["sha256"] != stock.get("excel_sha256") or not product or product["status"] != "available"
                    or product["state"]["version"] != stock.get("excel_version") or not supply or supply["id"] not in recommendable
                    or supply.get("human_paused") or supply["state"] != "reported" or not self.trade._entity_group_current(supply)
                    or not supply.get("local_excel_managed") or supply.get("event_id") != stock["event_id"]
                    or supply.get("merchant_id") != stock["merchant_id"] or supply.get("quoted_price") != stock["price"]
                    or supply.get("source_links") != [product["link"]] or product["specs"]["price"] != stock["price"]
                    or supply.get("inventory_check", {}).get("excel_sha256") != snapshot["sha256"]
                    or type(supply.get("quantity")) is not int or min(product["state"]["stock"], supply["quantity"]) != stock["quantity"]
                    or self.supplies._claim_pending(supply)):
                return False
        return True

    def prepare(self, action, source, expiry):
        payload, route, now = action["payload"], self.route, self.trade.clock()
        if not now < expiry or not self.source_current(source):
            return None
        plan = payload["reply_plan"]
        return {**{field: route[field] for field in ("scope", "binding_id", "account_id")},
                "conversation_id": route["group_id"], "source_event_id": source["event_id"],
                "message_id": source["message_id"], "sender_id": source["sender_id"],
                "text": plan["quote_text"], "expires_at": expiry, "purpose": CATEGORY,
                "followup_action_id": action["action_key"].removeprefix(PREFIX), "claim": action["lease_token"],
                **{field: plan[field] for field in ("quote_enabled", "mention_enabled", "mention_text")}}

    def _receipt(self, receipt, body, action):
        if not isinstance(receipt, dict):
            return None
        expected = {**{field: body[field] for field in ("scope", "binding_id", "account_id", "conversation_id", "purpose",
                    "source_event_id", "sender_id", "followup_action_id", "expires_at", "claim")},
                    "quoted_message_id": body["message_id"], "action_key": action["action_key"],
                    "operation": OPERATION, "request_hash": request_fingerprint(body),
                    "mention_member_ids": [body["sender_id"]] if body["mention_enabled"] else [],
                    "receiver_visible": False, "recipient_read": False}
        if any(receipt.get(field) != value for field, value in expected.items()) or type(receipt.get("expires_at")) is not int:
            return None
        if receipt.get("receiver_visible") is not False or receipt.get("recipient_read") is not False:
            return None
        steps = receipt.get("steps")
        if not isinstance(steps, dict) or steps.keys() != COMMANDS.keys():
            return None
        for name, command in COMMANDS.items():
            step = steps[name]
            if (not isinstance(step, dict) or set(step) != {"command", "state", "proof_level", "reason"}
                    or type(step["command"]) is not int or step["command"] != command
                    or step["state"] not in {"not_sent", "blocked", "unknown", "submitted"}
                    or not isinstance(step["reason"], str) or not re.fullmatch(r"[a-z0-9_]{0,128}", step["reason"])
                    or step["proof_level"] != ("submission" if step["state"] == "submitted" else "none")
                    or bool(step["reason"]) == (step["state"] == "submitted")
                    or (step["reason"] == "configured_disabled") == body[name + "_enabled"]
                    or not body[name + "_enabled"] and step["state"] != "not_sent"):
                return None
        if body["quote_enabled"] and steps["quote"]["state"] != "submitted" and steps["mention"]["state"] != "not_sent":
            return None
        enabled = [steps[name] for name in COMMANDS if body[name + "_enabled"]]
        incomplete = next((step for step in enabled if step["state"] != "submitted"), None)
        submitted = any(step["state"] == "submitted" for step in enabled)
        aggregate = {"state": "submitted" if not incomplete else "partial" if submitted else
                     "unknown" if incomplete["state"] == "unknown" else "blocked",
                     "reason": incomplete["reason"] if incomplete else "", "proof_level": "submission" if submitted else "none"}
        if not enabled or receipt.get("submission") != aggregate or any(receipt.get(field) != value for field, value in aggregate.items()):
            return None
        return {**{field: value for field, value in expected.items() if field != "claim"},
                **aggregate, "submission": aggregate, "steps": steps}

    def submit(self, body, action):
        try:
            receipt = self.quotes.endpoint.request("POST", PATH, body)
            result = self._receipt(receipt, body, action)
        except Exception:
            result = None
        reason = "purchase_followup_submission_unverified"
        return result or {"state": "unknown", "reason": reason, "proof_level": "none",
            "steps": {name: {"command": command, "proof_level": "none", "state": "unknown" if body[name + "_enabled"] else "not_sent",
                             "reason": reason if body[name + "_enabled"] else "configured_disabled"}
                      for name, command in COMMANDS.items()}}

    def inspect(self, frozen, action):
        body = frozen["request"]
        request = {**{field: body[field] for field in ("scope", "binding_id", "account_id", "conversation_id", "purpose",
                     "source_event_id", "sender_id", "followup_action_id", "claim")},
                   "action_key": action["action_key"], "quoted_message_id": body["message_id"],
                   "request_hash": request_fingerprint(body), "expires_at": body["expires_at"]}
        try:
            receipt = self.quotes.endpoint.request("POST", INSPECT_PATH, request)
            result = self._receipt(receipt, body, action)
            if (result and body["quote_enabled"] and self.quotes._valid_echo(receipt.get("local_echo"), body)
                    and result["steps"]["quote"]["state"] in {"submitted", "unknown"}):
                result["quote_message_id"] = receipt["local_echo"]["message_id"]
            return result
        except Exception:
            return None
