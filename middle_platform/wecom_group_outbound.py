"""Offline native group actions, durable one-shot reservation and scoped receipts."""

from copy import deepcopy
import hashlib
import re

from .inbound import is_wecom_recovery
from .posting_compliance import PUBLICATION_REMINDER_TEXT, PUBLICATION_VIOLATIONS, valid_id, wecom_event_id
from .store import encode
from .wecom_group_channel import (ARRIVAL_PURPOSE, CORRECTION_PURPOSE, MATCHED_PURPOSE, NEW_SELLER_PURPOSE,
                                  PURPOSE, TRANSPORT, ScrmWeComGroupChannel)
from .wecom_group_rules import ROUTE_FIELDS
from .wecom_new_seller_evidence import valid_new_seller_decision


NATIVE_QUOTE = "native_quote"
NATIVE_MENTION_AND_QUOTE = "native_mention_and_quote"


def outbound_key(*parts):
    return hashlib.sha256(encode(parts).encode()).hexdigest()


def valid_correction_decision(decision, quote):
    if (not isinstance(decision, dict)
            or decision.keys() != {"kind", "source_event_id", "violation_reason", "record_version", "authorization"}
            or decision["kind"] != CORRECTION_PURPOSE or decision["source_event_id"] != quote.get("event_id")
            or not isinstance(decision["violation_reason"], str) or decision["violation_reason"] not in PUBLICATION_VIOLATIONS
            or type(decision["record_version"]) is not int or decision["record_version"] < 1):
        return False
    authorization = decision["authorization"]
    return (isinstance(authorization, dict) and authorization.keys() == {
                "route_epoch", "patrol_activation_id", "reminder_activation_id", "roster_version", "membership_id", "process_activation"}
            and type(authorization["roster_version"]) is int and authorization["roster_version"] >= 1
            and all(valid_id(authorization[field]) for field in authorization if field != "roster_version"))


class OfflineWeComChannel:
    """Explicit fixture only; no transport, endpoint or production fallback."""

    def __init__(self, capabilities, roster, respond=None):
        self.capabilities = capabilities
        self.roster = roster
        self.respond = respond
        self.calls = []

    def submit(self, action):
        self.calls.append(deepcopy(action))
        if self.respond is not None:
            return self.respond(deepcopy(action))
        return {"action": action, "status": "submitted", "receipt_id": "offline:" + action["action_key"]}


class WeComGroupOutbound:
    kind = "wecom_group_native_outbound"

    def __init__(self, store, clock, channel=None, source_current=None, *, submission_guard=None):
        if channel is not None and type(channel) not in (OfflineWeComChannel, ScrmWeComGroupChannel):
            raise ValueError("native outbound requires a named scoped channel")
        self.store, self.clock, self.channel = store, clock, channel
        self.source_current = source_current
        self.submission_guard = submission_guard

    def native_action(self, *, key, route, quote, text, merchant=None, sender=None, mention=False, member_only=False,
                      purpose=None, decision=None, target_epoch=None):
        """Validate native capability and (when targeted) the exact current group member."""
        channel = self.channel
        if channel is None:
            return None, "offline_channel_unavailable"
        native = type(channel) is ScrmWeComGroupChannel
        if native:
            authorized = (purpose == PURPOSE and isinstance(decision, dict) and decision.get("kind") == "empty"
                          and decision.get("purchase_event_id") == quote.get("event_id"))
            authorized = authorized or purpose == NEW_SELLER_PURPOSE and valid_new_seller_decision(decision, quote)
            matched = (purpose == MATCHED_PURPOSE and isinstance(decision, dict) and decision.get("kind") == "matched"
                       and valid_id(decision.get("purchase_event_id")) and mention is True and member_only is False
                       and valid_id(merchant) and valid_id(sender))
            arrival = (purpose == ARRIVAL_PURPOSE and isinstance(decision, dict)
                       and decision.keys() == {"kind", "purchase_event_id", "arrival_event_id", "condition_version", "reply_text_version"}
                       and decision["kind"] == ARRIVAL_PURPOSE and valid_id(decision["purchase_event_id"])
                       and valid_id(decision["arrival_event_id"]) and decision["purchase_event_id"] != decision["arrival_event_id"]
                       and decision["purchase_event_id"] != quote.get("event_id")
                       and type(decision["condition_version"]) is int and decision["condition_version"] >= 1
                       and isinstance(decision["reply_text_version"], dict)
                       and decision["reply_text_version"].keys() == {"group", "global"}
                       and type(decision["reply_text_version"]["group"]) is int and decision["reply_text_version"]["group"] >= 0
                       and (decision["reply_text_version"]["global"] is None or type(decision["reply_text_version"]["global"]) is int
                            and decision["reply_text_version"]["global"] >= 0)
                       and mention is True and member_only is False and valid_id(merchant) and valid_id(sender))
            correction = (purpose == CORRECTION_PURPOSE and isinstance(quote, dict)
                          and valid_correction_decision(decision, quote) and text == PUBLICATION_REMINDER_TEXT
                          and mention is True and member_only is True and merchant is None and sender == quote.get("sender_id"))
            if not matched and not arrival and not correction and (
                    not authorized or mention is not False or member_only is not False or merchant is not None):
                return None, "native_quote_purpose_not_supported"
        if (type(member_only) is not bool or member_only and (
                not isinstance(route, dict) or not isinstance(quote, dict) or not valid_id(key)
                or mention is not True or merchant is not None or sender != quote.get("sender_id"))):
            return None, "native_action_unverified"
        if (set(route) != set(ROUTE_FIELDS) or route["scope"] != self.store.scope
                or not all(valid_id(value) for value in route.values()) or not route["group_id"].startswith("R:")
                or not isinstance(text, str) or not text.strip() or not isinstance(quote.get("text"), str)
                or not quote["text"].strip() or not valid_id(quote.get("sender_id")) or not valid_id(quote.get("message_id"))
                or quote.get("event_id") != wecom_event_id(route["binding_id"], route["account_id"],
                                                          route["group_id"], quote["message_id"])):
            return None, "native_action_unverified"
        operation = NATIVE_MENTION_AND_QUOTE if mention else NATIVE_QUOTE
        capability = channel.capabilities(dict(route), purpose=purpose) if native else channel.capabilities(dict(route))
        if (not isinstance(capability, dict) or capability.get("route") != route
                or not isinstance(capability.get("operations"), (list, tuple)) or operation not in capability["operations"]):
            return None, capability.get("reason", "native_capability_unverified") if isinstance(capability, dict) else "native_capability_unverified"
        if native and capability.get("purposes") != [purpose]:
            return None, "native_quote_purpose_not_supported"
        if native and mention:
            try:
                target = (channel.member_target(dict(route), sender, target_epoch) if purpose == CORRECTION_PURPOSE
                          else channel.target(dict(route), merchant, sender, target_epoch))
            except Exception as error:
                reason = str(error)
                prefix = "native_correction_" if purpose == CORRECTION_PURPOSE else "native_matched_"
                return None, reason if re.fullmatch(prefix + r"[a-z_]{1,80}", reason) else prefix + "target_unverified"
            if purpose == CORRECTION_PURPOSE and (
                    target["target_epoch"] != decision["authorization"]["route_epoch"]
                    or target["membership_id"] != decision["authorization"]["membership_id"]):
                return None, "native_correction_target_unverified"
            decision = {**decision, "target": target}
        elif merchant is not None or mention:
            if not valid_id(sender) or (not member_only and not valid_id(merchant)):
                return None, "current_member_unverified"
            proof = channel.roster(dict(route))
            members = proof.get("members") if isinstance(proof, dict) and proof.get("route") == route else None
            if not isinstance(members, (list, tuple)) or any(not isinstance(member, dict) for member in members):
                return None, "current_member_unverified"
            current = [member for member in members if member.get("current") is True]
            target_field, target_id = ("member_id", sender) if member_only else ("merchant_id", merchant)
            targets = [member for member in current if member.get(target_field) == target_id]
            if (len(targets) != 1 or targets[0].get("member_id") != sender or targets[0].get("verified") is not True
                    or mention and targets[0].get("mentionable") is not True
                    or sum(member.get("member_id") == sender for member in current) != 1):
                return None, "current_member_unverified"
        return {"action_key": key, "route": dict(route), "operation": operation,
                "mention_member_ids": [sender] if mention else [],
                "quote": {field: quote[field] for field in ("event_id", "message_id", "sender_id", "text")},
                "text": text, **({"purpose": purpose, "decision": decision, "contract": capability["contract"]} if native else {})}, None

    def _approved_source(self, route, event_id, *, local=False):
        if not valid_id(event_id):
            return None
        receipt = self.store.event_record(event_id)
        if not receipt or receipt["result"].get("accepted") is not True or receipt["result"].get("ignored"):
            return None
        event = receipt["payload"]
        if (event.get("type") != "wechat.message" or event.get("direction") != "in"
                or event.get("conversation_id") != route["group_id"]
                or any(event.get(field) != route[field] for field in ROUTE_FIELDS)
                or event.get("event_id") != event_id or not valid_id(event.get("message_id"))
                or not valid_id(event.get("sender_id")) or event_id != wecom_event_id(
                    route["binding_id"], route["account_id"], route["group_id"], event["message_id"])
                or local and is_wecom_recovery(event)
                or not local and self.source_current(event, sending=True) is not True):
            return None
        return event

    def _sources_current(self, action, identity, *, sources_local=None):
        route, quote = action["route"], action["quote"]
        event_id = quote["event_id"]
        correction = action.get("purpose") == CORRECTION_PURPOSE
        if correction and not callable(sources_local):
            return False
        if any(field in identity and identity[field] != event_id for field in ("source_event_id", "target_event_id")):
            return False
        source = self._approved_source(route, event_id, local=correction)
        if (not source or any(quote[field] != source[field] for field in ("sender_id", "message_id"))
                or quote["text"] != source["content"].get("text")):
            return False
        trigger = identity.get("trigger")
        if trigger and any(trigger[field] != source[field] for field in ("event_id", "message_id", "occurred_at")):
            return False
        if correction:
            return identity.get("source_event_id") == event_id and sources_local(source) is True
        purchase = identity.get("purchase_event_id", event_id)
        if action.get("purpose") == ARRIVAL_PURPOSE:
            decision = action["decision"]
            arrival = identity.get("arrival_event_id")
            if (purchase != decision["purchase_event_id"] or arrival != decision["arrival_event_id"]
                    or purchase == event_id or self._approved_source(route, arrival) is None):
                return False
        return purchase == event_id or self._approved_source(route, purchase) is not None

    def attempt(self, key, identity, prepare, *, sources_local=None):
        """Reserve durably; correction preparation and guards use only local evidence."""
        with self.store.transaction():
            prior = self.store.get(self.kind, key)
            if prior is not None:
                return prior
            self.store.put(self.kind, key, {**identity, "status": "unknown", "reason": "attempt_not_reconciled",
                                           "reserved_at": self.clock()}, expected_version=0)
        with self.store.transaction():
            entry = self.store.get(self.kind, key)
            try:
                action, reason = prepare()
            except Exception:
                action, reason = None, "preflight_evidence_unavailable"
            if action is None:
                return self.store.put(self.kind, key, {**entry, "status": "not_sent", "reason": reason})
            if action["action_key"] != key or action["route"] != identity["route"] or self.channel is None:
                return self.store.put(self.kind, key, {**entry, "status": "not_sent", "reason": "native_action_unverified"})
            if type(self.channel) is ScrmWeComGroupChannel and entry.get("action") != action:
                return self.store.put(self.kind, key, {**entry, "status": "not_sent", "reason": "native_quote_reserved_action_changed"})
            sources = {action["quote"]["event_id"], identity.get("purchase_event_id"), identity.get("arrival_event_id")} - {None}
            for source_id in sources:
                source = self.store.event_record(source_id)
                if source and is_wecom_recovery(source["payload"]):
                    return self.store.put(self.kind, key, {**entry, "status": "not_sent", "reason": "wecom_recovery_no_send"})
            if self.source_current is not None or action.get("purpose") == CORRECTION_PURPOSE:
                try:
                    sources_current = self._sources_current(action, identity, sources_local=sources_local)
                except Exception:
                    sources_current = False
                if not sources_current:
                    return self.store.put(self.kind, key, {**entry, "status": "not_sent", "reason": "native_source_not_authorized"})
            if self.submission_guard is not None:
                try:
                    eligible = self.submission_guard(identity) is True
                except Exception:
                    eligible = False
                if not eligible:
                    return self.store.put(self.kind, key, {**entry, "status": "not_sent", "reason": "runtime_trigger_not_current"})
            entry = {**entry, "operation": action["operation"], "mention_member_ids": action["mention_member_ids"],
                     "quoted_message_id": action["quote"]["message_id"], "attempted_at": self.clock(),
                     "action": action, "quote": action["quote"], "text": action["text"], "receiver_visible": False,
                     "transport": TRANSPORT if type(self.channel) is ScrmWeComGroupChannel else "offline_fixture",
                     **{field: action[field] for field in ("purpose", "contract", "decision") if field in action}}
            try:
                receipt = self.channel.submit(action)
            except Exception:
                receipt = None
            return self.store.put(self.kind, key, self._result(entry, action, receipt))

    def _result(self, entry, action, receipt):
        native = type(self.channel) is ScrmWeComGroupChannel
        receipt_id = receipt.get("receipt_id") if isinstance(receipt, dict) else None
        matches = isinstance(receipt, dict) and receipt.get("action") == action
        if native:
            matches = (matches and receipt.get("transport") == TRANSPORT and receipt.get("contract") == action["contract"]
                       and receipt.get("receiver_visible") is False)
        if (matches and isinstance(receipt_id, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", receipt_id)
                and receipt.get("status") in ("submitted", "failed")):
            entry.update(status=receipt["status"], reason=receipt["reason"] if native else "offline_receipt_verified", receipt_id=receipt_id)
        elif native and matches and receipt.get("status") == "not_sent":
            entry.update(status="not_sent", reason=receipt["reason"])
        else:
            entry["reason"] = receipt["reason"] if native and matches else "native_quote_receipt_unverified" if native else "offline_receipt_unverified"
        return entry

    def reconcile(self, key):
        entry = self.store.get(self.kind, key)
        if (type(self.channel) is not ScrmWeComGroupChannel or not entry or entry["status"] != "unknown"
                or not entry.get("action")):
            return entry
        try:
            receipt = self.channel.receipt(entry["action"])
        except Exception:
            return entry
        with self.store.transaction():
            current = self.store.get(self.kind, key)
            if current["_version"] != entry["_version"]:
                return current
            result = self._result(dict(current), current["action"], receipt)
            return self.store.put(self.kind, key, result, expected_version=current["_version"]) if result != current else current
