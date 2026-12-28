"""Offline native group actions, durable one-shot reservation and scoped receipts."""

from copy import deepcopy
import hashlib
import re
import time

from .inbound import is_wecom_recovery
from .posting_compliance import valid_id, wecom_event_id
from .store import encode
from .wecom_group_rules import ROUTE_FIELDS


NATIVE_QUOTE = "native_quote"
NATIVE_MENTION_AND_QUOTE = "native_mention_and_quote"
NATIVE_MENTION = "native_mention"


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


class WeComExecChannel:
    """Live Weiling ExecCommand loopback channel for native group replies.

    Holds no credentials or endpoints; the runtime injects the loopback
    transport, live Client ID, native roster and merchant mapping. Quote uses
    command 11068 (reply to message) and mention uses 11069 (group @),
    matching the SCRM loopback conventions.
    """

    def __init__(self, *, transport, client_for, roster_reader, merchant_for,
                 mention_text="请查看上面的回复。", receipt_check=None):
        if not all(callable(item) for item in (transport, client_for, roster_reader, merchant_for)):
            raise ValueError("Weiling ExecCommand channel requires injected transport and readers")
        if not isinstance(mention_text, str) or not mention_text.strip() or len(mention_text) > 200:
            raise ValueError("native mention text must be a short printable string")
        self.transport = transport
        self.client_for = client_for
        self.roster_reader = roster_reader
        self.merchant_for = merchant_for
        self.mention_text = mention_text
        self.receipt_check = receipt_check

    def capabilities(self, route):
        return {"route": dict(route), "operations": [NATIVE_QUOTE, NATIVE_MENTION_AND_QUOTE, NATIVE_MENTION]}

    def roster(self, route, sender=None):
        proof = self.roster_reader(dict(route))
        if not isinstance(proof, dict) or proof.get("route") != route or not isinstance(proof.get("members"), list):
            raise ValueError("native roster proof is unavailable")
        members = []
        for member in proof["members"]:
            if (not isinstance(member, dict) or member.get("current") is not True
                    or member.get("verified") is not True or not valid_id(member.get("member_id"))):
                continue
            if sender is not None and member["member_id"] != sender:
                continue
            try:
                merchant = self.merchant_for(dict(route), member["member_id"])
            except Exception:
                merchant = ""
            if not isinstance(merchant, str) or not merchant.strip():
                continue
            members.append({"member_id": member["member_id"], "merchant_id": merchant,
                            "current": True, "verified": True, "mentionable": True})
        return {"route": dict(route), "members": members}

    def submit(self, action, *, save_steps=None, verify=None, timings=None):
        route, operation = action["route"], action["operation"]
        receipt_id = "wecom:" + action["action_key"]
        commands = []
        if operation in (NATIVE_QUOTE, NATIVE_MENTION_AND_QUOTE):
            commands.append(("quote", 11068, {"conversation_id": route["group_id"],
                "message_id": action["quote"]["message_id"], "text": action["text"]}))
        if operation in (NATIVE_MENTION, NATIVE_MENTION_AND_QUOTE):
            commands.append(("mention", 11069, {"conversation_id": route["group_id"],
                "content": self.mention_text if operation == NATIVE_MENTION_AND_QUOTE else action["text"],
                "at_list": action["mention_member_ids"]}))
        steps = {}
        status = "failed"
        reason = ""
        for step, command, data in commands:
            try:
                client = self.client_for(dict(route))
                if verify:
                    verify()
            except Exception:
                steps[step] = "not_sent"
                reason = "authorization_unverified"
                if self.receipt_check is not None and steps == {"quote": "not_sent"}:
                    status = "not_sent"
                    break
            else:
                steps[step] = "unknown"
                if save_steps:
                    save_steps(dict(steps))
                started = time.monotonic()
                try:
                    response = self.transport(client, command, data)
                    if self.receipt_check is not None:
                        steps[step], reason = self.receipt_check(response, client, command, route)
                    elif self._submitted(response, client, command):
                        steps[step] = "submitted"
                except TimeoutError:
                    reason = "transport_timeout"
                except ValueError:
                    reason = "response_invalid"
                except Exception:
                    reason = "transport_error"
                finally:
                    if timings is not None:
                        timings[step + "_ms"] = round((time.monotonic() - started) * 1000)
            if save_steps:
                save_steps(dict(steps))
            if steps[step] != "submitted":
                status = "partial" if "submitted" in steps.values() else (
                    "unknown" if steps[step] == "unknown" else "failed")
                break
            status = "submitted"
        receipt = {"action": action, "status": status, "receipt_id": receipt_id, "steps": steps}
        if reason and self.receipt_check is not None:
            receipt["reason"] = f"weiling_{step}_{reason}"
        return receipt

    @staticmethod
    def _submitted(response, client, command):
        code = response.get("code") if isinstance(response, dict) else None
        if type(code) not in (int, str) or code not in (200, "200"):
            return False
        data = response.get("data")
        for layer in (response, data if isinstance(data, dict) else {}):
            if ("success" in layer and layer["success"] is not True or layer.get("error")
                    or layer.get("error_code") not in (None, "", 0, "0")):
                return False
        if data is None:
            return True
        if not isinstance(data, dict):
            return False
        data_code = data.get("code")
        return data_code is None or type(data_code) in (int, str) and data_code in (0, "0", 200, "200")

    @staticmethod
    def _identity_submitted(response, client, command):
        """Strict loopback identity check for read-back commands such as 11035.

        Identity probes must echo the exact command type and client so a reply
        from another account is never mistaken for the requested one; send
        receipts use the looser :meth:`_submitted` because the bridge does not
        echo those fields reliably.
        """
        if not isinstance(response, dict) or str(response.get("code")) != "200":
            return False
        if str(response.get("type", command)) != str(command) or str(response.get("client", client)) != str(client):
            return False
        data = response.get("data")
        if data is not None and not isinstance(data, dict):
            return False
        return all(layer.get("success", True) is True and not layer.get("error")
                   and layer.get("error_code") in (None, "", 0, "0")
                   and str(layer.get("code", 200)) in ("0", "200") for layer in (response, data or {}))


class WeComGroupOutbound:
    kind = "wecom_group_native_outbound"

    def __init__(self, store, clock, channel=None, source_current=None, transaction_context=None):
        if channel is not None and not isinstance(channel, (OfflineWeComChannel, WeComExecChannel)):
            raise ValueError("native outbound requires an explicit offline or Weiling loopback channel")
        self.store, self.clock, self.channel = store, clock, channel
        self.source_current = source_current
        service = getattr(source_current, "__self__", None)
        factory = getattr(type(service), "_catalog_transaction", None)
        inferred_context = factory.__get__(service, type(service)) if callable(factory) else None
        self.transaction_context = transaction_context or inferred_context or store.transaction

    def native_action(self, *, key, route, quote, text, merchant=None, sender=None, mention=False, member_only=False,
                      mention_only=False):
        """Validate native capability and (when targeted) the exact current group member."""
        channel = self.channel
        if channel is None:
            return None, "offline_channel_unavailable"
        if (type(mention_only) is not bool or mention_only and mention is not True
                or type(member_only) is not bool or member_only and (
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
        operation = NATIVE_MENTION if mention_only else NATIVE_MENTION_AND_QUOTE if mention else NATIVE_QUOTE
        proof = channel.capabilities(dict(route))
        if (not isinstance(proof, dict) or proof.get("route") != route
                or not isinstance(proof.get("operations"), (list, tuple)) or operation not in proof["operations"]):
            return None, "native_capability_unverified"
        if merchant is not None or mention:
            if not valid_id(sender) or (not member_only and not valid_id(merchant)):
                return None, "current_member_unverified"
            proof = channel.roster(dict(route), sender) if isinstance(channel, WeComExecChannel) else channel.roster(dict(route))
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
                "text": text}, None

    def _approved_source(self, route, event_id):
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
                or self.source_current(event, sending=True) is not True):
            return None
        return event

    def _sources_current(self, action, identity):
        route, quote = action["route"], action["quote"]
        event_id = quote["event_id"]
        if any(field in identity and identity[field] != event_id for field in ("source_event_id", "target_event_id")):
            return False
        source = self._approved_source(route, event_id)
        if (not source or any(quote[field] != source[field] for field in ("sender_id", "message_id"))
                or quote["text"] != source["content"].get("text")):
            return False
        trigger = identity.get("trigger")
        if trigger and any(trigger[field] != source[field] for field in ("event_id", "message_id", "occurred_at")):
            return False
        purchase = identity.get("purchase_event_id", event_id)
        return purchase == event_id or self._approved_source(route, purchase) is not None

    @staticmethod
    def can_retry(entry, max_attempts):
        retries = entry.get("retries", 0)
        steps = entry.get("steps", {})
        return (entry.get("status") == "not_sent" and type(retries) is int and 0 <= retries < max_attempts - 1
                and isinstance(steps, dict) and all(status == "not_sent" for status in steps.values()))

    def attempt(self, key, identity, prepare, *, verify=None, retry_not_sent=False, timings=None, max_attempts=None):
        """Reserve durably; prepare and submit under the same ingest transaction lock.

        ``retry_not_sent`` re-opens a reservation whose preflight failed before any
        channel call (status ``not_sent``), so recoverable failures such as an
        expired short-link cookie do not permanently consume the send slot.
        """
        with self.transaction_context():
            prior = self.store.get(self.kind, key)
            if prior is not None:
                if (not retry_not_sent or prior.get("status") != "not_sent"
                        or max_attempts is not None and not self.can_retry(prior, max_attempts)):
                    return prior
                self.store.put(self.kind, key, {**identity, "status": "unknown",
                                                "reason": "attempt_not_reconciled",
                                                "retries": prior.get("retries", 0) + 1,
                                                "reserved_at": self.clock()},
                               expected_version=prior["_version"])
            else:
                self.store.put(self.kind, key, {**identity, "status": "unknown",
                                                "reason": "attempt_not_reconciled",
                                                "reserved_at": self.clock()}, expected_version=0)
        if isinstance(self.channel, WeComExecChannel):
            return self._attempt_live(key, identity, prepare, verify, timings)
        if identity.get("track_call_boundary") is True:
            with self.transaction_context():
                entry = self.store.get(self.kind, key)
                action, reason = self._prepare_action(key, identity, prepare)
                if action is None:
                    return self._not_called(key, entry, reason)
                self.store.put(self.kind, key, {**entry, "call_started_at": self.clock()})
        with self.transaction_context():
            entry = self.store.get(self.kind, key)
            action, reason = self._prepare_action(key, identity, prepare)
            if action is None:
                return self._not_called(key, entry, reason)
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

    def _attempt_live(self, key, identity, prepare, verify, timings):
        entry = self.store.get(self.kind, key)
        action, reason = self._prepare_action(key, identity, prepare)
        if action is None:
            return self._not_called(key, entry, reason)
        entry.update(operation=action["operation"], quoted_message_id=action["quote"]["message_id"],
                     mention_member_ids=action["mention_member_ids"], attempted_at=self.clock())

        def save_steps(steps):
            entry["steps"] = steps
            self.store.put(self.kind, key, entry)

        receipt = self.channel.submit(action, save_steps=save_steps, verify=verify, timings=timings)
        status = receipt["status"]
        return self.store.put(self.kind, key, {**entry, "status": status,
                                               "reason": receipt.get("reason", "weiling_" + status),
                                               "receipt_id": receipt["receipt_id"], "steps": receipt["steps"]})

    def _not_called(self, key, entry, reason):
        if entry.get("track_call_boundary") is True:
            entry = {**entry, "never_called": True}
        return self.store.put(self.kind, key, {**entry, "status": "not_sent", "reason": reason})

    def _prepare_action(self, key, identity, prepare):
        try:
            action, reason = prepare()
        except Exception:
            return None, "preflight_evidence_unavailable"
        if action is None:
            return None, reason
        if action["action_key"] != key or action["route"] != identity["route"] or self.channel is None:
            return None, "native_action_unverified"
        sources = {action["quote"]["event_id"], identity.get("purchase_event_id"), identity.get("arrival_event_id")} - {None}
        for source_id in sources:
            source = self.store.event_record(source_id)
            if source and is_wecom_recovery(source["payload"]):
                return None, "wecom_recovery_no_send"
        if self.source_current is not None:
            try:
                sources_current = self._sources_current(action, identity)
            except Exception:
                sources_current = False
            if not sources_current:
                return None, "native_source_not_authorized"
        if "call_deadline" in identity and self.clock() >= identity["call_deadline"]:
            return None, "silent_at_decision_or_attempt"
        return action, None
