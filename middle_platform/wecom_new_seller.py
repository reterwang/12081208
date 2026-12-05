"""One-shot reminders driven only by newly admitted and verified seller originals."""

from copy import deepcopy
from datetime import datetime

from .posting_compliance import CLAIM_TEXT, valid_id
from .wecom_group_channel import NEW_SELLER_PURPOSE, ScrmWeComGroupChannel
from .wecom_group_outbound import outbound_key
from .wecom_group_rules import BEIJING, EVIDENCE_ERRORS, _coordinates, _minutes, route_key
from .wecom_inventory_reply import render_reply_text
from .wecom_new_seller_evidence import history_revision, seller_history


def city_time(timestamp):
    return datetime.fromtimestamp(timestamp, BEIJING)


def post_reference(post):
    return {field: post[field] for field in ("event_id", "message_id", "occurred_at")}


class WeComNewSeller:
    kind = "wecom_new_seller_reminder"

    def __init__(self, trade, reader=None):
        self.trade, self.store, self.reader = trade, trade.store, reader
        self.rules, self.posts = trade.group_rules, trade.group_product_posts
        self.outbound = trade.group_replies.outbound

    @staticmethod
    def _window_at(config, timestamp):
        local = city_time(timestamp)
        minute = local.hour * 60 + local.minute
        return _minutes(config["work_start"]) <= minute < _minutes(config["work_end"], end=True)

    def intake_gate(self, event):
        route = self.rules._native_route(event)
        if not route:
            return None
        key = route_key(route)
        active = self.rules._activation(key).get("new_seller", {})
        if (active.get("enabled") is not True or not active.get("activation_id")
                or min(event["occurred_at"], self.trade.clock()) <= active["activated_at"]):
            return None
        config = self.rules._settings(key)
        return {"activation_id": active["activation_id"],
                "trigger_in_window": self._window_at(config, event["occurred_at"]),
                "work_start": config["work_start"], "work_end": config["work_end"]}

    def capture(self, original):
        if not self.rules.routes:
            return
        source = self.store.event_record(original["event_id"])
        route = _coordinates(source["payload"])
        batch = self.store.get("batch", source["result"]["batch_id"])
        gate = (batch or {}).get("new_seller_intake", {}).get(original["event_id"])
        if not gate or self.rules.routes.get(route_key(route)) != route:
            return
        key = outbound_key(self.kind, route_key(route), original["event_id"])
        live = self.rules.automatic_window(route, "new_seller")
        reason = ("silent_at_trigger" if not gate["trigger_in_window"] else
                  "activation_changed" if live.get("activation_id") != gate["activation_id"] else
                  "silent_at_admission" if not live["in_window"] else None)
        self.store.put(self.kind, key, {"route": route, "merchant_id": original["merchant_id"],
            "sender_id": original["sender_id"], "trigger": post_reference(original), "gate": gate,
            "route_epoch": self.trade.group_whitelist.epoch(route),
            "received_at": source["created_at"], "status": "not_sent" if reason else "ready",
            "reason": reason, "gaps": []}, expected_version=0)

    def _live(self, row):
        route = row["route"]
        if self.rules.routes.get(route_key(route)) != route:
            return "route_not_authorized"
        if self.trade.group_whitelist.epoch(route) != row.get("route_epoch"):
            return "route_epoch_changed"
        live = self.rules.automatic_window(route, "new_seller")
        if live.get("activation_id") != row["gate"]["activation_id"] or live.get("enabled") is not True:
            return "activation_changed"
        if not live["allowed"]:
            return "silent_at_decision_or_attempt"
        control = self.trade.workbench_control
        if (self.trade.settings.send_enabled is not True or not self.trade.group_whitelist.permit(route, sending=True)
                or (control and not control.group_allowed(route["group_id"]))):
            return "automatic_paused_or_disabled"
        if self.outbound.channel is None:
            return "offline_channel_unavailable"
        return None

    def _context(self, row):
        route = row["route"]
        key = route_key(route)
        settings = self.store.get(self.rules.settings_kind, key)
        config = self.rules._settings(key)
        return {"route_epoch": self.trade.group_whitelist.epoch(route),
                "activation": self.rules._activation(key).get("new_seller", {}),
                "settings_version": settings["_version"] if settings else 0,
                "window": {"first_day": config["new_seller_gap_days"] + 1, "last_day": config["new_seller_last_day"]},
                "work_window": {field: config[field] for field in ("work_start", "work_end")},
                "reply_text": self.rules.effective_reply_text(route, "new_seller")}

    def _identity_current(self, row):
        try:
            member = self.trade._resolve(row["sender_id"], row["route"]["group_id"])
        except EVIDENCE_ERRORS:
            return False
        return (member.get("approved") is True and member.get("member_role") == "merchant"
                and member.get("membership_state") != "left" and member.get("merchant_id") == row["merchant_id"])

    def _context_reason(self, row, expected):
        if reason := self._live(row):
            return reason
        if not self._identity_current(row):
            return "membership_identity_unverified"
        current = self._context(row)
        if current["reply_text"] != expected["reply_text"]:
            return "new_seller_text_changed"
        if current != expected:
            return "new_seller_context_changed"
        return None

    def _source(self, route, post):
        stored = self.store.event_record(post["event_id"])
        source = stored["payload"] if stored else None
        if (source and _coordinates(source) == route and self.rules._accepted(source)
                and all(source[field] == post[field] for field in ("message_id", "sender_id", "occurred_at"))
                and source["content"].get("text") == post["text"]):
            return source
        return None

    def _history(self, row, trigger):
        key = {field: row[field] for field in ("route", "merchant_id", "sender_id")}
        proof, gaps = seller_history(self.reader, key, after=int(self.trade.clock()), clock=self.trade.clock)
        membership = proof["membership"]
        if membership is None:
            return proof, [], gaps
        joined = membership["joined_at"]
        if trigger["occurred_at"] < joined:
            gaps.append("trigger_before_join")
        through = proof["coverage"]["originals"]["complete_through"]
        if through is None:
            return proof, [], gaps
        history = [post for post in self.store.list(self.posts.kind) if post["merchant_id"] == row["merchant_id"]
                   and _coordinates({**post, "scope": self.store.scope}) == row["route"]
                   and joined <= post["occurred_at"] <= through]
        if (set(proof["event_ids"]) != {post["event_id"] for post in history} or trigger["event_id"] not in proof["event_ids"]
                or any(post["sender_id"] != row["sender_id"] or not self._source(row["route"], post) for post in history)):
            gaps.append("original_set_unverified")
        earliest = min((post["occurred_at"] for post in history), default=None)
        first_post = next((post for post in history if post["event_id"] == proof["first_event_id"]
                           and post["occurred_at"] == earliest), None)
        if first_post is None:
            gaps.append("first_original_unverified")
        else:
            proof["first_post"] = post_reference(first_post)
        return proof, history, gaps

    def _pending_claim(self, route, history):
        originals = {post["message_id"]: post for post in history}
        for batch in self.store.list("batch"):
            if batch["group_id"] != route["group_id"] or batch["state"] == "processed":
                continue
            for event in batch["events"]:
                posting = event.get("content", {}).get("wecom_posting")
                if not isinstance(posting, dict) or posting.get("quote_status") != "linked" or event["content"].get("media"):
                    continue
                reply, target = posting.get("reply_text"), posting.get("quoted_message_id")
                if not isinstance(reply, str) or len(reply) > 4096 or reply.strip() not in CLAIM_TEXT or not valid_id(target):
                    continue
                original = originals.get(target)
                if (original and _coordinates(event) == route and self.rules._accepted(event)
                        and original["occurred_at"] <= event["occurred_at"] and event["sender_id"] != original["sender_id"]
                        and posting.get("quoted_event_id", original["event_id"]) == original["event_id"]
                        and posting.get("quoted_sender_id", original["sender_id"]) == original["sender_id"]
                        and all(posting.get("quoted_" + field, route[field]) == route[field]
                                for field in ("group_id", "account_id", "binding_id"))):
                    return True
        return False

    def _evaluate(self, row):
        facts = {"gaps": [], "first_post": None, "day": None, "window": None,
                 "membership": None, "coverage": {}, "first_sale": None, "sale_coverage": {}}
        if reason := self._live(row):
            return None, reason, facts
        route = row["route"]
        trigger = self.posts.get(row["trigger"]["event_id"])
        source = self._source(route, trigger) if trigger else None
        if not source or post_reference(trigger) != row["trigger"] or trigger["merchant_id"] != row["merchant_id"]:
            return None, "native_quote_unverified", facts
        if not self._identity_current(row):
            return None, "membership_identity_unverified", facts
        context = self._context(row)
        facts.update(context=context, window=context["window"], settings_version=context["settings_version"],
                     reply_text=context["reply_text"], text=render_reply_text(context["reply_text"]))
        proof, history, gaps = self._history(row, trigger)
        facts.update(membership=proof["membership"], coverage=proof["coverage"], first_post=proof.get("first_post"))
        if reason := self._context_reason(row, context):
            facts["gaps"] = sorted(set(gaps))
            return None, reason, facts
        known = [post for post in self.store.list(self.posts.kind) if post["merchant_id"] == row["merchant_id"]
                 and post["sender_id"] == row["sender_id"]
                 and _coordinates({**post, "scope": self.store.scope}) == route]
        target = None
        negatives, revisions = [], {}
        for original in known:
            since = int(self.trade.clock())
            evidence = self.posts.recheck(original["event_id"])
            sale = evidence["first_sale"]
            facts["sale_coverage"][original["event_id"]] = sale["coverage"]
            if sale["state"] in ("confirmed", "claimed"):
                negatives.append((sale["state"], {"post": post_reference(original), "evidence": sale["first"]}))
            if original["event_id"] in proof["event_ids"]:
                if not sale["coverage"].get("claims_complete"):
                    gaps.append("claims_uncovered")
                if not sale["coverage"].get("orders_complete"):
                    gaps.append("shipment_history_uncovered")
                checked = sale["coverage"].get("observed_at")
                if type(checked) is not int or not since <= checked <= int(self.trade.clock()):
                    gaps.append("sale_coverage_stale")
                revisions[original["event_id"]] = {"recommendation": {field: evidence["recommendation"][field]
                    for field in ("state", "reasons", "product_id", "evidence")},
                    "source": sale["coverage"].get("source"), "sale_state": sale["state"]}
            if original["event_id"] == trigger["event_id"]:
                target = evidence["recommendation"]
        if self._pending_claim(route, known):
            gaps.append("accepted_claim_pending")
        facts["gaps"] = sorted(set(gaps))
        if negatives:
            state, negative = min(negatives, key=lambda item: (item[0] != "confirmed", item[1]["post"]["occurred_at"]))
            facts["first_sale"] = negative
            return None, "first_sale_confirmed" if state == "confirmed" else "transaction_claimed", facts
        if proof.get("first_post"):
            first_date = city_time(proof["first_post"]["occurred_at"]).date()
            day = (city_time(trigger["occurred_at"]).date() - first_date).days + 1
            live_day = (city_time(self.trade.clock()).date() - first_date).days + 1
            facts["day"] = day
        if facts["gaps"]:
            history_gaps = set(facts["gaps"]) - {"claims_uncovered", "shipment_history_uncovered", "sale_coverage_stale", "accepted_claim_pending"}
            return None, "membership_history_unverified" if history_gaps else "first_sale_unverified", facts
        if trigger["event_id"] == proof["first_event_id"]:
            return None, "first_post", facts
        if not facts["window"]["first_day"] <= day <= live_day <= facts["window"]["last_day"]:
            return None, "outside_new_seller_days", facts
        if target["state"] != "recommendable":
            facts["gaps"] = target["reasons"]
            return None, "trigger_not_recommendable", facts
        if reason := self._context_reason(row, context):
            return None, reason, facts
        revision = outbound_key(history_revision(proof), revisions, context, row["trigger"], row["merchant_id"], row["sender_id"])
        effective = context["reply_text"]
        decision = {"kind": NEW_SELLER_PURPOSE, "trigger_event_id": trigger["event_id"], "merchant_id": row["merchant_id"],
            "membership_epoch": proof["membership"]["membership_epoch"], "first_event_id": proof["first_event_id"],
            "day": day, "window": facts["window"], "settings_version": context["settings_version"],
            "reply_text_version": {"group": effective["group_version"], "global": effective["global_version"]},
            "evidence_revision": revision}
        native = type(self.outbound.channel) is ScrmWeComGroupChannel
        action, reason = self.outbound.native_action(key=row["id"], route=route, quote={**source, "text": trigger["text"]},
            text=facts["text"], merchant=None if native else row["merchant_id"], sender=row["sender_id"], mention=False,
            purpose=NEW_SELLER_PURPOSE if native else None, decision=decision if native else None)
        facts.update(evidence_revision=revision, decision=decision)
        if action:
            current_history, _history, changed_gaps = self._history(row, trigger)
            if changed_gaps or history_revision(current_history) != history_revision(proof):
                facts["gaps"] = sorted(set([*facts["gaps"], *changed_gaps, "seller_history_changed"]))
                return None, "new_seller_evidence_changed", facts
        if action and self._pending_claim(route, known):
            facts["gaps"] = ["accepted_claim_pending"]
            return None, "first_sale_unverified", facts
        if action and (reason := self._context_reason(row, context)):
            return None, reason, facts
        return action, reason, facts

    def _consumed(self, row):
        for other in self.store.list(self.kind):
            if (other["id"] != row["id"] and other["route"] == row["route"]
                    and other["merchant_id"] == row["merchant_id"] and other["status"] == "planned"):
                receipt = self.store.get(self.outbound.kind, other["id"])
                if not receipt or receipt["status"] != "not_sent":
                    return True
        return False

    def _evaluate_safely(self, row):
        try:
            return self._evaluate(row)
        except EVIDENCE_ERRORS:
            return None, "preflight_evidence_unavailable", {"gaps": ["evidence_reader_unavailable"]}

    def _prepare(self, row):
        if reason := self._context_reason(row, row["context"]):
            return None, reason
        action, reason, facts = self._evaluate_safely(row)
        reason = reason or self._live(row)
        if action and action != row["action"]:
            action, reason = None, "new_seller_evidence_changed"
        self.store.put(self.kind, row["id"], {**row, "last_check": facts, "reason": reason,
            "gaps": facts.get("gaps", row["gaps"]), "first_sale": facts.get("first_sale", row.get("first_sale"))})
        return (None if reason else action), reason

    def run(self):
        if not self.rules.routes:
            return
        for saved in self.store.list(self.kind):
            if saved["status"] == "planned":
                self.outbound.reconcile(saved["id"])
                continue
            if saved["status"] != "ready":
                continue
            with self.store.transaction():
                row = self.store.get(self.kind, saved["id"])
                if row["status"] != "ready":
                    continue
                if self._consumed(row):
                    action, reason, facts = None, "seller_attempt_already_reserved", {}
                else:
                    action, reason, facts = self._evaluate_safely(row)
                row = self.store.put(self.kind, row["id"], {**row, **facts, "reason": reason,
                    "action": action, "status": "planned" if action else "not_sent"}, expected_version=row["_version"])
            if action:
                identity = {field: row[field] for field in ("route", "merchant_id", "trigger")}
                identity.update(action=deepcopy(action), text=action["text"], quote=action["quote"],
                    reply_text=row["reply_text"], receiver_visible=False,
                    **{field: action[field] for field in ("purpose", "contract", "decision") if field in action})
                self.outbound.attempt(row["id"], identity, lambda: self._prepare(row))

    def snapshot(self, route):
        rows = []
        for row in reversed(self.store.list(self.kind)):
            if row["route"] != route:
                continue
            receipt = self.store.get(self.outbound.kind, row["id"]) if row["status"] == "planned" else None
            review = {field: row.get(field) for field in ("merchant_id", "trigger", "first_post", "day", "window",
                "first_sale", "status", "reason", "gaps", "received_at", "membership", "coverage", "sale_coverage",
                "settings_version", "reply_text", "text", "decision", "evidence_revision")}
            action = row.get("action") or {}
            if action.get("purpose") == NEW_SELLER_PURPOSE:
                review.update({field: action[field] for field in ("purpose", "contract", "quote")})
            review["work_window"] = {field: row["gate"][field] for field in ("work_start", "work_end")}
            if receipt and all(receipt[field] == row[field] for field in ("route", "merchant_id", "trigger")):
                review.update(status=receipt["status"], reason=receipt["reason"], receipt={field: receipt[field]
                    for field in ("status", "reason", "receipt_id", "reserved_at", "attempted_at", "quoted_message_id",
                                  "mention_member_ids", "receiver_visible", "transport", "contract", "purpose")
                    if field in receipt})
            elif row["status"] == "planned":
                review.update(status="unknown", reason="attempt_not_reconciled")
            rows.append(review)
            if len(rows) == 50:
                break
        return rows
