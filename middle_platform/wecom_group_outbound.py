"""Offline native group actions, durable one-shot reservation and scoped receipts."""

from copy import deepcopy
import hashlib
import re

from .posting_compliance import valid_id, wecom_event_id
from .store import encode
from .wecom_group_rules import ROUTE_FIELDS


NATIVE_QUOTE = "native_quote"
NATIVE_MENTION_AND_QUOTE = "native_mention_and_quote"


def outbound_key(*parts):
    return hashlib.sha256(encode(parts).encode()).hexdigest()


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

    def __init__(self, store, clock, channel=None):
        if channel is not None and type(channel) is not OfflineWeComChannel:
            raise ValueError("native outbound requires an explicit offline channel")
        self.store, self.clock, self.channel = store, clock, channel

    def native_action(self, *, key, route, quote, text, merchant=None, sender=None, mention=False):
        """Validate native capability and (when targeted) the exact current group member."""
        channel = self.channel
        if channel is None:
            return None, "offline_channel_unavailable"
        if (set(route) != set(ROUTE_FIELDS) or route["scope"] != self.store.scope
                or not all(valid_id(value) for value in route.values()) or not route["group_id"].startswith("R:")
                or not isinstance(text, str) or not text.strip() or not isinstance(quote.get("text"), str)
                or not quote["text"].strip() or not valid_id(quote.get("sender_id")) or not valid_id(quote.get("message_id"))
                or quote.get("event_id") != wecom_event_id(route["binding_id"], route["account_id"],
                                                          route["group_id"], quote["message_id"])):
            return None, "native_action_unverified"
        operation = NATIVE_MENTION_AND_QUOTE if mention else NATIVE_QUOTE
        proof = channel.capabilities(dict(route))
        if (not isinstance(proof, dict) or proof.get("route") != route
                or not isinstance(proof.get("operations"), (list, tuple)) or operation not in proof["operations"]):
            return None, "native_capability_unverified"
        if merchant is not None or mention:
            if not valid_id(merchant) or not valid_id(sender):
                return None, "current_member_unverified"
            proof = channel.roster(dict(route))
            members = proof.get("members") if isinstance(proof, dict) and proof.get("route") == route else None
            if not isinstance(members, (list, tuple)) or any(not isinstance(member, dict) for member in members):
                return None, "current_member_unverified"
            current = [member for member in members if member.get("current") is True]
            targets = [member for member in current if member.get("merchant_id") == merchant]
            if (len(targets) != 1 or targets[0].get("member_id") != sender or targets[0].get("verified") is not True
                    or mention and targets[0].get("mentionable") is not True
                    or sum(member.get("member_id") == sender for member in current) != 1):
                return None, "current_member_unverified"
        return {"action_key": key, "route": dict(route), "operation": operation,
                "mention_member_ids": [sender] if mention else [],
                "quote": {field: quote[field] for field in ("event_id", "message_id", "sender_id", "text")},
                "text": text}, None

    def attempt(self, key, identity, prepare):
        """Reserve durably; prepare and submit under the same ingest transaction lock."""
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
            entry = {**entry, "operation": action["operation"], "mention_member_ids": action["mention_member_ids"],
                     "quoted_message_id": action["quote"]["message_id"], "attempted_at": self.clock()}
            try:
                receipt = self.channel.submit(action)
            except Exception:
                receipt = None
            receipt_id = receipt.get("receipt_id") if isinstance(receipt, dict) else None
            if (isinstance(receipt_id, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", receipt_id)
                    and receipt.get("action") == action and receipt.get("status") in ("submitted", "failed")):
                entry.update(status=receipt["status"], reason="offline_receipt_verified", receipt_id=receipt_id)
            else:
                entry["reason"] = "offline_receipt_unverified"
            return self.store.put(self.kind, key, entry)
