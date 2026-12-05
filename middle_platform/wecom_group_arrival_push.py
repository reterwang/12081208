"""One-shot native delivery of newly attributed same-day group arrivals."""

from datetime import datetime, time, timedelta

from .inbound import is_wecom_recovery
from .wecom_group_arrivals import WeComGroupArrivals, _day
from .wecom_group_channel import ARRIVAL_PURPOSE, TRANSPORT, ScrmWeComGroupChannel
from .wecom_group_outbound import outbound_key
from .wecom_group_rules import BEIJING, EVIDENCE_ERRORS, _coordinates, _minutes, route_key
from .wecom_inventory_reply import render_reply_text


POST_IDENTITY = ("event_id", "product_id", "message_id", "text", "short_link", "merchant_id", "occurred_at")


def same_post(left, right):
    return all(left[field] == right[field] for field in POST_IDENTITY)


class WeComGroupArrivalPush:
    kind = "wecom_group_arrival_push"

    def __init__(self, trade):
        self.trade, self.store = trade, trade.store
        self.outbound = trade.group_replies.outbound

    @property
    def rules(self):
        return self.trade.group_rules

    def capture(self, transition, activation, expires):
        """Bind new evidence inside admission; never call the channel here."""
        if (_day(transition["match"]["occurred_at"]) != _day(transition["purchase"]["occurred_at"])
                or not activation.get("activation_id")):
            return transition
        route = transition["route"]
        evidence = {"activation_id": activation["activation_id"], "expires_at": expires,
                    "in_window": self.rules.automatic_window(route, "purchase_followup")["in_window"]}
        reason = None
        if self.outbound.channel is None:
            reason = "offline_channel_unavailable"
        elif not self._automatic(transition):
            reason = "automatic_paused_or_disabled"
        elif any(is_wecom_recovery((self.store.event_record(event_id) or {}).get("payload", {}))
                for event_id in (transition["purchase"]["event_id"], transition["match"]["event_id"])):
            reason = "wecom_recovery_no_send"
        self.store.put(self.kind, transition["id"], {"route": route, "purchase_event_id": transition["purchase"]["event_id"],
            "status": "not_sent" if reason else "ready", "reason": reason, "targets": []}, expected_version=0)
        return {**transition, "arrival_push_gate": evidence}

    def _automatic(self, transition):
        row = {**transition["purchase"], **transition["empty"]}
        return (self.trade.settings.send_enabled is True and self.trade.group_replies._workbench_allowed(row)
                and self.trade.group_whitelist.permit(transition["route"], sending=True))

    def _live(self, transition):
        if not transition or not transition.get("arrival_push_gate"):
            return None, "transition_unverified"
        if (_day(transition["match"]["occurred_at"]) != _day(transition["purchase"]["occurred_at"])
                or not transition["purchase"]["occurred_at"] < transition["match"]["occurred_at"] <= self.trade.clock()
                or transition["state"] != "matched" or transition["empty"]["state"] != "empty"):
            return None, "transition_unverified"
        route = transition["route"]
        if self.rules.routes.get(route_key(route)) != route:
            return None, "route_not_authorized"
        gate = transition["arrival_push_gate"]
        window = self.rules.automatic_window(route, "purchase_followup")
        if window.get("activation_id") != gate["activation_id"] or window.get("enabled") is not True:
            return None, "activation_changed"
        arrivals = WeComGroupArrivals(self.trade)
        expiry = arrivals._live(transition)
        if expiry is None:
            return None, "purchase_no_longer_effective"
        expiry = min(expiry, gate["expires_at"])
        if self.trade.clock() >= expiry:
            return None, "followup_expired"
        if not arrivals._verified(transition):
            return None, "purchase_or_native_reply_changed"
        if self.outbound.submission_guard is not None and not self.outbound.submission_guard({"route": route,
                "purchase_event_id": transition["purchase"]["event_id"], "arrival_event_id": transition["match"]["event_id"]}):
            return None, "runtime_trigger_not_current"
        return (window, expiry), None

    def _matches(self, transition):
        empty = transition["empty"]
        _, _, matches = self.rules._lookup(transition["purchase"], empty["filters"], empty["quantity"])
        trigger = transition["match"]
        return matches if (any(same_post(item, trigger) for item in matches)
                           and self._source(transition["route"], trigger)) else []

    def _source(self, route, post):
        accepted = self.store.event_record(post["event_id"])
        source = accepted["payload"] if accepted else None
        if (not source or _coordinates(source) != route or not self.rules._accepted(source)
                or source["message_id"] != post["message_id"] or source["occurred_at"] != post["occurred_at"]
                or source["content"].get("text") != post["text"]):
            return None
        return source

    def _action(self, transition, post, key, text, effective):
        route, purchase, empty = (transition[field] for field in ("route", "purchase", "empty"))
        source = self._source(route, post)
        if not source:
            return None, "native_quote_unverified"
        native = type(self.outbound.channel) is ScrmWeComGroupChannel
        decision = {"kind": ARRIVAL_PURPOSE, "purchase_event_id": purchase["event_id"],
            "arrival_event_id": transition["match"]["event_id"], "condition_version": empty["condition_version"],
            "reply_text_version": {"group": effective["group_version"], "global": effective["global_version"]}}
        return self.outbound.native_action(key=key, route=route, quote={**source, "text": post["text"]},
            text=text, merchant=empty["merchant_id"], sender=purchase["sender_id"], mention=True,
            purpose=ARRIVAL_PURPOSE if native else None, decision=decision if native else None,
            target_epoch=self.trade.group_whitelist.epoch(route) if native else None)

    def _gate(self, transition, text, effective, *, allow_silent=False):
        if _day(self.trade.clock()) != _day(transition["purchase"]["occurred_at"]):
            return "beijing_day_ended"
        live, reason = self._live(transition)
        if reason:
            return reason
        if not self._automatic(transition) or not allow_silent and not live[0]["allowed"]:
            return "automatic_paused_or_silent"
        current = self.rules.effective_reply_text(transition["route"], "matched")
        if current != effective or render_reply_text(current, verified_group_result="已查到符合条件的本群商品原帖") != text:
            return "arrival_reply_text_changed"
        return None

    def _prepare(self, transition, key, post, text, effective, *, allow_silent=False):
        if reason := self._gate(transition, text, effective, allow_silent=allow_silent):
            return None, reason
        current = next((item for item in self._matches(transition) if same_post(item, post)), None)
        if current is None:
            return None, "trigger_or_target_no_longer_recommendable"
        action, reason = self._action(transition, current, key, text, effective)
        if not action:
            return None, reason
        native = type(self.outbound.channel) is ScrmWeComGroupChannel
        frozen = post.get("action")
        if native and frozen:
            if action["contract"] != frozen["contract"]:
                return None, "native_quote_contract_changed"
            if action["decision"]["target"] != frozen["decision"]["target"]:
                return None, "native_matched_target_changed"
        if reason := self._gate(transition, text, effective, allow_silent=allow_silent):
            return None, reason
        if not any(same_post(item, post) for item in self._matches(transition)):
            return None, "trigger_or_target_no_longer_recommendable"
        route = transition["route"]
        targets = tuple(dict.fromkeys((transition["match"]["event_id"], post["event_id"])))
        projections = {target: self.trade.group_replies._local_product_projection(route, target) for target in targets} if native else {}
        if reason := self._gate(transition, text, effective, allow_silent=allow_silent):
            return None, reason
        if native:
            try:
                target = self.outbound.channel.target(route, transition["empty"]["merchant_id"],
                    transition["purchase"]["sender_id"], self.trade.group_whitelist.epoch(route))
            except Exception as error:
                reason = str(error)
                return None, reason if reason in {"native_matched_target_reader_missing", "native_matched_target_unverified",
                    "native_matched_mapping_unverified", "native_matched_mapping_ambiguous", "native_matched_target_changed"} else "native_matched_target_unverified"
            if target != action["decision"]["target"]:
                return None, "native_matched_target_changed"
            if reason := self._gate(transition, text, effective, allow_silent=allow_silent):
                return None, reason
            if target["target_epoch"] != (self.trade.group_whitelist.epoch(route) or {}).get("id"):
                return None, "native_matched_target_changed"
            if any(projection is None or self.trade.group_replies._local_product_projection(route, target) != projection
                   for target, projection in projections.items()):
                return None, "trigger_or_target_no_longer_recommendable"
        return action, None

    def run(self):
        if not self.rules.routes:
            return []
        pending = []
        for row in self.store.list(self.kind):
            if row["status"] == "planned":
                for post in row["targets"]:
                    self.outbound.reconcile(post["action_key"])
                continue
            if row["status"] not in ("ready", "waiting"):
                continue
            with self.store.transaction():
                current = self.store.get(self.kind, row["id"])
                if current["status"] not in ("ready", "waiting"):
                    continue
                transition = self.store.get(WeComGroupArrivals.transition_kind, row["id"])
                try:
                    plan = self._plan(current, transition)
                except EVIDENCE_ERRORS:
                    plan = {"status": "not_sent", "reason": "preflight_evidence_unavailable"}
                if any(current.get(field) != value for field, value in plan.items()):
                    self.store.put(self.kind, row["id"], {**current, **plan}, expected_version=current["_version"])
            if plan["status"] == "waiting":
                pending.append(plan["due_at"])
            if plan["status"] == "planned":
                for post in plan["targets"]:
                    key = post["action_key"]
                    action = post["action"]
                    identity = {"route": transition["route"], "transition_id": transition["id"],
                        "purchase_event_id": transition["purchase"]["event_id"],
                        "arrival_event_id": transition["match"]["event_id"],
                        "target_event_id": post["event_id"], "product_id": post["product_id"],
                        "buyer_id": transition["purchase"]["sender_id"], "merchant_id": transition["empty"]["merchant_id"],
                        "reply_text": plan["reply_text"], "action": action, "quote": action["quote"], "text": action["text"],
                        "operation": action["operation"], "mention_member_ids": action["mention_member_ids"],
                        "quoted_message_id": action["quote"]["message_id"], "receiver_visible": False,
                        "transport": TRANSPORT if type(self.outbound.channel) is ScrmWeComGroupChannel else "offline_fixture",
                        **{field: action[field] for field in ("purpose", "decision", "contract") if field in action}}
                    self.outbound.attempt(key, identity,
                        lambda: self._prepare(transition, key, post, plan["text"], plan["reply_text"]))
        return pending

    def _plan(self, row, transition):
        live, reason = self._live(transition)
        if reason:
            return {"status": "not_sent", "reason": reason}
        window, expires = live
        now = datetime.fromtimestamp(self.trade.clock(), BEIJING)
        day = _day(transition["purchase"]["occurred_at"])
        if now.date() > day:
            suggestion = WeComGroupArrivals(self.trade).suggest(row["id"])
            return {"status": "suggested", "reason": "cross_day_suggestion"} if suggestion else {
                "status": "not_sent", "reason": "cross_day_evidence_unverified"}
        if now.date() != day or not self._automatic(transition):
            return {"status": "not_sent", "reason": "automatic_paused_or_disabled"}
        route = transition["route"]
        config = self.rules._settings(route_key(route))
        effective = self.rules.effective_reply_text(route, "matched")
        text = render_reply_text(effective, verified_group_result="已查到符合条件的本群商品原帖")
        if not text or row.get("reply_text", effective) != effective or row.get("text", text) != text:
            return {"status": "not_sent", "reason": "arrival_reply_text_changed"}
        matches = self._matches(transition)
        if not matches:
            return {"status": "not_sent", "reason": "arrival_no_longer_recommendable"}
        if row["targets"] and self.rules.automatic_window(route, "purchase_followup")["allowed"]:
            if reason := self._gate(transition, text, effective):
                return {"status": "not_sent", "reason": reason}
            if type(self.outbound.channel) is ScrmWeComGroupChannel:
                epoch = self.trade.group_whitelist.epoch(route)
                if any(post["action"]["decision"]["target"]["target_epoch"] != (epoch or {}).get("id") for post in row["targets"]):
                    return {"status": "not_sent", "reason": "native_matched_target_changed"}
            return {"targets": row["targets"], "text": text, "reply_text": effective,
                "status": "planned", "reason": "see_action_results"}
        targets = {post["product_id"]: post for post in row["targets"]}
        if not targets:
            for post in sorted(matches, key=lambda item: (item["occurred_at"], item["event_id"]), reverse=True):
                product_id = post["product_id"]
                key = outbound_key(self.kind, route_key(route), transition["match"]["event_id"],
                                   transition["empty"]["merchant_id"], product_id)
                targets.setdefault(product_id, {**post, "action_key": key})
                if len(targets) == 3:
                    break
        prepared = []
        for post in targets.values():
            action, reason = self._prepare(transition, post["action_key"], post, text, effective, allow_silent=True)
            if reason:
                return {"status": "not_sent", "reason": reason}
            prepared.append({**post, "action": action})
        plan = {"targets": prepared, "text": text, "reply_text": effective}
        window = self.rules.automatic_window(route, "purchase_followup")
        if not window["allowed"]:
            midnight = datetime.combine(day, time(), BEIJING)
            opening = midnight + timedelta(minutes=_minutes(config["work_start"]))
            wake = opening if now < opening else midnight + timedelta(days=1)
            return {**plan, "status": "waiting", "reason": "silent_until_open_or_midnight", "due_at": min(expires, wake.timestamp())}
        return {**plan, "status": "planned", "reason": "see_action_results"}

    def snapshot(self, decision):
        route = _coordinates(decision)
        identifier = outbound_key(decision["event_id"], decision["demand_id"], decision.get("condition_version"))
        row = self.store.get(self.kind, identifier)
        if not row or row["route"] != route:
            return None
        transition = self.store.get(WeComGroupArrivals.transition_kind, identifier)
        actions = []
        for target in row["targets"]:
            saved = self.store.get(self.outbound.kind, target["action_key"])
            planned = target.get("action", {})
            action = {**planned, "status": "not_sent", "reason": row["reason"] if row["status"] == "not_sent" else "plan_not_completed",
                "id": target["action_key"], "purchase_event_id": transition["purchase"]["event_id"],
                "buyer_id": transition["purchase"]["sender_id"], "reply_text": row.get("reply_text"), "receiver_visible": False,
                "transport": TRANSPORT if planned.get("purpose") == ARRIVAL_PURPOSE else "offline_fixture"}
            if saved and saved["route"] == route:
                if saved["transition_id"] == identifier:
                    action = {field: saved[field] for field in ("id", "status", "reason", "receipt_id", "attempted_at", "mention_member_ids",
                        "purpose", "transport", "contract", "decision", "quote", "reply_text", "purchase_event_id", "buyer_id", "operation", "receiver_visible")
                              if field in saved}
                else:
                    action["reason"] = "duplicate_arrival_merchant_product"
            actions.append({**action, "action_key": target["action_key"], "product_id": target["product_id"],
                            "quoted_message_id": target["message_id"], "original_text": target["text"], "text": row["text"]})
        states = {action["status"] for action in actions}
        status = (next(iter(states)) if len(states) == 1 else "mixed" if states else row["status"]) if row["status"] == "planned" else row["status"]
        return {"status": status, "reason": row["reason"], "at": transition["checked_at"],
                "due_at": row.get("due_at") if status == "waiting" else None,
                "transition_id": identifier, "transition_reason": transition["reason"], "empty": transition["empty"],
                "trigger": transition["match"], "purchase": transition["purchase"],
                "merchant_id": transition["empty"]["merchant_id"], "actions": actions}
