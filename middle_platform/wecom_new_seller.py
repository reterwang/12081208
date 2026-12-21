"""Offline one-shot reminders driven only by newly admitted product originals."""

from datetime import datetime, timedelta

from .inbound import is_wecom_recovery
from .posting_compliance import CLAIM_TEXT, unavailable_plan, valid_id
from .wecom_group_outbound import outbound_key
from .wecom_group_rules import BEIJING, EVIDENCE_ERRORS, _coordinates, _minutes, route_key
from .wecom_reply_configuration import NEW_SELLER_SCENARIO


SEGMENTS = ("quote", "mention")


def city_time(timestamp):
    return datetime.fromtimestamp(timestamp, BEIJING)


def post_reference(post):
    return {field: post[field] for field in ("event_id", "message_id", "occurred_at")}


class WeComNewSeller:
    kind = "wecom_new_seller_reminder"

    def __init__(self, trade, reader=None, *, local=None):
        self.trade, self.store, self.reader = trade, trade.store, reader
        self.rules, self.posts = trade.group_rules, trade.group_product_posts
        self.outbound = trade.group_replies.outbound
        self.local = local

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
        local = city_time(event["occurred_at"])
        end = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
            minutes=_minutes(config["work_end"], end=True))
        return {"activation_id": active["activation_id"],
                "trigger_in_window": self._window_at(config, event["occurred_at"]),
                "work_start": config["work_start"], "work_end": config["work_end"],
                "window_ends_at": int(end.timestamp())}

    def freeze_gate(self, event, gate):
        try:
            gate["reply_plan"] = self.trade.reply_configuration.plan(
                _coordinates(event), NEW_SELLER_SCENARIO, event=event)
        except EVIDENCE_ERRORS:
            gate["reply_plan"] = unavailable_plan(NEW_SELLER_SCENARIO)

    def capture(self, original):
        if not self.rules.routes:
            return
        source_event_id = original.get("source_event_id", original["event_id"])
        source = self.store.event_record(source_event_id)
        if source is None:
            return
        route = _coordinates(source["payload"])
        batch = self.store.get("batch", source["result"]["batch_id"])
        gate = (batch or {}).get("new_seller_intake", {}).get(source_event_id)
        if not gate or self.rules.routes.get(route_key(route)) != route:
            return
        key = outbound_key(self.kind, route_key(route), original["event_id"])
        live = self.rules.automatic_window(route, "new_seller")
        reason = ("silent_at_trigger" if not gate["trigger_in_window"] else
                  "activation_changed" if live.get("activation_id") != gate["activation_id"] else
                  "silent_at_admission" if not live["in_window"] else
                  "reply_plan_missing" if "reply_plan" not in gate or "window_ends_at" not in gate else None)
        self.store.put(self.kind, key, {"route": route, "merchant_id": original["merchant_id"],
            "sender_id": original["sender_id"], "trigger": {**post_reference(original), "event_id": source_event_id},
            "gate": gate,
            "received_at": source["created_at"], "status": "not_sent" if reason else "ready",
            "reason": reason, "gaps": []}, expected_version=0)

    def _live(self, row):
        route = row["route"]
        if self.rules.routes.get(route_key(route)) != route:
            return "route_not_authorized"
        live = self.rules.automatic_window(route, "new_seller")
        if live.get("activation_id") != row["gate"]["activation_id"] or live.get("enabled") is not True:
            return "activation_changed"
        if not live["allowed"] or self.trade.clock() >= row["gate"]["window_ends_at"]:
            return "silent_at_decision_or_attempt"
        control = self.trade.workbench_control
        if control and not control.group_allowed(route["group_id"]):
            return "automatic_paused_or_disabled"
        if self.local is not None:
            return self.local.live(row)
        if self.trade.settings.send_enabled is not True or not self.trade.group_whitelist.permit(route, sending=True):
            return "automatic_paused_or_disabled"
        if self.outbound.channel is None:
            return "offline_channel_unavailable"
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
        since = int(self.trade.clock())
        proof = self.reader({**key, "route": dict(key["route"])}) if self.reader is not None else None
        if not isinstance(proof, dict) or not valid_id(proof.get("source")):
            return None, [], "membership_source_unavailable"
        if proof.get("key") != key:
            return None, [], "membership_identity_unverified"
        joined = proof.get("joined_at")
        if type(joined) is not int or not 0 < joined <= since:
            return None, [], "join_time_unverified"
        if trigger["occurred_at"] < joined:
            return None, [], "trigger_before_join"
        through = proof.get("complete_through")
        if (type(proof.get("complete_from")) is not int or proof["complete_from"] != joined
                or type(through) is not int or not max(since, trigger["occurred_at"]) <= through <= int(self.trade.clock())):
            return None, [], "original_history_uncovered"
        first, identifiers = proof.get("first_event_id"), proof.get("event_ids")
        if not valid_id(first):
            return None, [], "first_original_unverified"
        if (not isinstance(identifiers, list) or not all(valid_id(identifier) for identifier in identifiers)
                or len(set(identifiers)) != len(identifiers)):
            return None, [], "original_set_unverified"
        history = [post for post in self.store.list(self.posts.kind) if post["merchant_id"] == row["merchant_id"]
                   and _coordinates({**post, "scope": self.store.scope}) == row["route"]
                   and joined <= post["occurred_at"] <= through]
        if (set(identifiers) != {post["event_id"] for post in history} or trigger["event_id"] not in identifiers
                or any(post["sender_id"] != row["sender_id"] or not self._source(row["route"], post) for post in history)):
            return None, [], "original_set_unverified"
        earliest = min(post["occurred_at"] for post in history)
        first_post = next((post for post in history if post["event_id"] == first and post["occurred_at"] == earliest), None)
        if first_post is None:
            return None, [], "first_original_unverified"
        return {"source": proof["source"], "joined_at": joined, "complete_through": through,
                "first_post": post_reference(first_post), "event_ids": sorted(identifiers)}, history, None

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
        facts = {"qualified": False, "gaps": [], "first_post": None, "day": None, "window": None,
                 "membership": None, "first_sale": None, "sale_coverage": {}}
        if reason := self._live(row):
            return None, reason, facts
        route = row["route"]
        trigger = self.posts.get(row["trigger"]["event_id"])
        source = self._source(route, trigger) if trigger else None
        if (not source or post_reference(trigger) != row["trigger"] or trigger["merchant_id"] != row["merchant_id"]
                or trigger["sender_id"] != row["sender_id"]):
            return None, "native_quote_unverified", facts
        config = self.rules._settings(route_key(route))
        facts["window"] = {"first_day": config["new_seller_gap_days"] + 1, "last_day": config["new_seller_last_day"]}
        membership, history, gap = self._history(row, trigger)
        if gap:
            facts["gaps"] = [gap]
            return None, "membership_history_unverified", facts
        facts.update(membership=membership, first_post=membership["first_post"])
        first_date = city_time(membership["first_post"]["occurred_at"]).date()
        day = (city_time(trigger["occurred_at"]).date() - first_date).days + 1
        live_day = (city_time(self.trade.clock()).date() - first_date).days + 1
        facts["day"] = day
        if not facts["window"]["first_day"] <= day <= live_day <= facts["window"]["last_day"]:
            return None, "outside_new_seller_days", facts
        target = None
        for original in history:
            since = int(self.trade.clock())
            evidence = self.posts.recheck(original["event_id"])
            sale = evidence["first_sale"]
            facts["sale_coverage"][original["event_id"]] = sale["coverage"]
            if sale["state"] == "confirmed":
                facts["first_sale"] = {"post": post_reference(original), "evidence": sale["first"]}
                return None, "first_sale_confirmed", facts
            if not sale["coverage"].get("claims_complete"):
                facts["gaps"].append("claims_uncovered")
            if not sale["coverage"].get("orders_complete"):
                facts["gaps"].append("shipment_history_uncovered")
            checked = sale["coverage"].get("observed_at")
            if type(checked) is not int or not since <= checked <= int(self.trade.clock()):
                facts["gaps"].append("sale_coverage_stale")
            if original["event_id"] == trigger["event_id"]:
                target = evidence["recommendation"]
        if self._pending_claim(route, history):
            facts["gaps"].append("accepted_claim_pending")
        facts["gaps"] = sorted(set(facts["gaps"]))
        if facts["gaps"]:
            return None, "first_sale_unverified", facts
        if target["state"] != "recommendable":
            facts["gaps"] = target["reasons"]
            return None, "trigger_not_recommendable", facts
        facts["qualified"] = True
        plan = row["gate"]["reply_plan"]
        if not plan["valid"]:
            return None, "reply_configuration_invalid", facts
        if not any(plan[name + "_enabled"] for name in SEGMENTS):
            return None, "configured_disabled", facts
        if self.local is not None:
            actions, reason = self.local.prepare(row, source, plan)
        else:
            actions, reason = {}, None
            for name in SEGMENTS:
                if not plan[name + "_enabled"]:
                    continue
                action, reason = self.outbound.native_action(key=row["id"] + ":" + name, route=route,
                    quote={**source, "text": trigger["text"]}, text=plan[name + "_text"],
                    merchant=row["merchant_id"], sender=row["sender_id"], mention=name == "mention",
                    mention_only=name == "mention")
                if reason:
                    break
                actions[name] = action
        if not reason and self._pending_claim(route, history):
            facts["gaps"] = ["accepted_claim_pending"]
            facts["qualified"] = False
            return None, "first_sale_unverified", facts
        return (None if reason else actions), reason, facts

    def _consumed(self, row):
        for other in self.store.list(self.kind):
            if (other["id"] != row["id"] and other["route"] == row["route"]
                    and other["merchant_id"] == row["merchant_id"] and other["status"] == "planned"):
                receipt = self.store.get(self.outbound.kind, other["id"])
                if not receipt:
                    return True
                if (receipt["opportunity"] != "available" if "opportunity" in receipt
                        else receipt["status"] != "not_sent"):
                    return True
        return False

    def _evaluate_safely(self, row):
        if "reply_plan" not in row["gate"] or "window_ends_at" not in row["gate"]:
            return None, "reply_plan_missing", {"qualified": False, "gaps": []}
        try:
            return self._evaluate(row)
        except EVIDENCE_ERRORS:
            return None, "preflight_evidence_unavailable", {"qualified": False, "gaps": ["evidence_reader_unavailable"]}

    def _prepare(self, key):
        row = self.store.get(self.kind, key)
        actions, reason, facts = self._evaluate_safely(row)
        reason = reason or self._live(row)
        self.store.put(self.kind, row["id"], {**row, **facts, "reason": reason})
        return (None if reason else actions), reason

    @staticmethod
    def _steps(plan, reason="not_attempted"):
        return {name: {"state": "not_sent", "reason": reason if plan[name + "_enabled"] else "configured_disabled",
                       "proof_level": "none"} for name in SEGMENTS}

    def _native_step(self, key, name):
        actions, reason = self._prepare(key)
        return (actions[name] if actions else None), reason

    def _save_result(self, key, receipt):
        entry = self.store.get(self.outbound.kind, key)
        return self.store.put(self.outbound.kind, key, {**entry, **receipt})

    def _native_attempt(self, row, identity):
        key = row["id"]
        steps = self._steps(row["gate"]["reply_plan"])
        receipts = []
        for name in SEGMENTS:
            if steps[name]["reason"] == "configured_disabled":
                continue
            receipt = self.outbound.attempt(key + ":" + name, {**identity, "track_call_boundary": True,
                "call_deadline": row["gate"]["window_ends_at"]},
                lambda: self._native_step(key, name))
            receipts.append(receipt)
            steps[name] = self._native_step_view(receipt)
            if receipt["status"] != "submitted":
                if name == "quote" and steps["mention"]["reason"] != "configured_disabled":
                    steps["mention"]["reason"] = "quote_not_submitted"
                break
        latest = receipts[-1]
        successful = next((receipt for receipt in receipts if receipt["status"] == "submitted"), None)
        documented = successful or latest
        self._save_result(key, {"steps": steps, "reason": latest["reason"],
            "status": "partial" if successful and latest["status"] != "submitted" else latest["status"],
            "opportunity": "available" if all(receipt.get("never_called") is True for receipt in receipts) else "consumed",
            **{field: latest[field] for field in ("attempted_at",) if field in latest},
            **{field: documented[field] for field in ("receipt_id", "quoted_message_id") if field in documented},
            "mention_member_ids": latest.get("mention_member_ids", [])})

    @staticmethod
    def _native_step_view(receipt):
        return {"state": receipt["status"], "reason": receipt["reason"],
                "proof_level": "submission" if receipt["status"] == "submitted" else "none",
                **{field: receipt[field] for field in ("receipt_id", "call_started_at") if field in receipt}}

    def _local_attempt(self, row):
        key = row["id"]
        with self.trade._catalog_transaction():
            actions, reason = self._prepare(key)
            started = self.trade.clock()
            expires = min(row["gate"]["window_ends_at"], int(started + 60))
            if reason or expires <= started:
                reason = reason or "request_expired_before_call"
                self._save_result(key, {"status": "not_sent", "reason": reason, "opportunity": "available",
                                        "steps": self._steps(row["gate"]["reply_plan"], reason)})
                return
            self._save_result(key, {"call_started_at": started, "expires_at": expires, "opportunity": "consumed"})
        if self.trade.clock() >= expires:
            reason = "request_expired_before_call"
            self._save_result(key, {"status": "not_sent", "reason": reason, "opportunity": "available",
                                    "steps": self._steps(row["gate"]["reply_plan"], reason), "never_called": True})
            return
        result = self.local.submit(actions, expires)
        with self.trade._catalog_transaction():
            parent = self._save_result(key, result)
            identity = {field: parent[field] for field in ("route", "merchant_id", "trigger")}
            for name, step in result["steps"].items():
                if step["reason"] == "configured_disabled":
                    continue
                self.store.put(self.outbound.kind, key + ":" + name, {**identity, **step,
                    "status": step["state"], "transport_call_started_at": started}, expected_version=0)

    def run(self):
        if not self.rules.routes:
            return
        for saved in self.store.list(self.kind):
            if saved["status"] != "ready":
                continue
            with self.trade._catalog_transaction():
                row = self.store.get(self.kind, saved["id"])
                if row["status"] != "ready":
                    continue
                if self._consumed(row):
                    action, reason, facts = None, "seller_attempt_already_reserved", {}
                else:
                    action, reason, facts = self._evaluate_safely(row)
                row = self.store.put(self.kind, row["id"], {**row, **facts, "reason": reason,
                    "status": "planned" if action else "not_sent"}, expected_version=row["_version"])
                if action:
                    identity = {field: row[field] for field in ("route", "merchant_id", "trigger")}
                    self.store.put(self.outbound.kind, row["id"], {**identity, "status": "unknown",
                        "reason": "attempt_not_reconciled", "opportunity": "reserved", "reserved_at": self.trade.clock()},
                        expected_version=0)
            if action and self.local is not None:
                self._local_attempt(row)
            elif action:
                self._native_attempt(row, identity)

    def snapshot(self, route):
        rows = []
        for row in reversed(self.store.list(self.kind)):
            if row["route"] != route:
                continue
            receipt = self.store.get(self.outbound.kind, row["id"]) if row["status"] == "planned" else None
            review = {field: row.get(field) for field in ("merchant_id", "sender_id", "trigger", "first_post", "day", "window",
                "first_sale", "status", "reason", "gaps", "received_at", "qualified")}
            review["work_window"] = {field: row["gate"][field] for field in ("work_start", "work_end")}
            plan = row["gate"].get("reply_plan")
            if plan:
                review["reply_plan"] = {**plan, "variables": {name: {"source": value["source"]}
                    if name == "原消息内容" else value for name, value in plan.get("variables", {}).items()},
                    "quote_target": {"message_id": row["trigger"]["message_id"], "event_id": row["trigger"]["event_id"]},
                    "mention_target": row["sender_id"]}
                review["steps"] = self._steps(plan, row["reason"] or "not_attempted")
                review["opportunity"] = "available"
                review["receiver_visible"] = review["recipient_read"] = False
            if receipt and all(receipt[field] == row[field] for field in ("route", "merchant_id", "trigger")):
                review.update(status=receipt["status"], reason=receipt["reason"], receipt={field: receipt[field]
                    for field in ("status", "receipt_id", "attempted_at", "quoted_message_id", "mention_member_ids",
                                  "call_started_at", "expires_at", "quote_local_echo_confirmed")
                    if field in receipt})
                if "opportunity" in receipt:
                    review["opportunity"] = receipt["opportunity"]
                    if "steps" in receipt:
                        review["steps"] = receipt["steps"]
                    elif plan:
                        for name, step in self._steps(plan).items():
                            child = self.store.get(self.outbound.kind, row["id"] + ":" + name)
                            if child:
                                step = self._native_step_view(child)
                            elif receipt.get("call_started_at") and step["reason"] != "configured_disabled":
                                step.update(state="unknown", reason="attempt_not_reconciled")
                            review["steps"][name] = step
                        quote, mention = (review["steps"][name] for name in SEGMENTS)
                        enabled = [step for step in (quote, mention) if step["reason"] != "configured_disabled"]
                        if any(step["state"] == "submitted" for step in enabled):
                            incomplete = next((step for step in enabled if step["state"] != "submitted"), None)
                            review.update(status="partial" if incomplete else "submitted",
                                          reason=(incomplete or enabled[-1])["reason"])
                        if quote["state"] in ("unknown", "failed", "blocked") and mention["reason"] == "not_attempted":
                            mention["reason"] = "quote_not_submitted"
                        if any(step["state"] == "submitted" or step.get("call_started_at") for step in (quote, mention)):
                            review["opportunity"] = "consumed"
            elif row["status"] == "planned":
                review.update(status="unknown", reason="attempt_not_reconciled")
            rows.append(review)
            if len(rows) == 50:
                break
        return rows
