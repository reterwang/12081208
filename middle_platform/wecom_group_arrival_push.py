"""Freeze and consume one arrival reply for the first proven seller post."""

from datetime import datetime, time, timedelta

from .inbound import is_wecom_recovery
from .posting_compliance import unavailable_plan
from .wecom_group_arrivals import WeComGroupArrivals, _day
from .wecom_group_outbound import outbound_key
from .wecom_group_rules import BEIJING, EVIDENCE_ERRORS, _coordinates, _minutes, route_key
from .wecom_reply_configuration import ARRIVAL_SCENARIO


POST_IDENTITY = ("event_id", "product_id", "message_id", "text", "short_link", "merchant_id", "occurred_at")
TARGET_FIELDS = ("event_id", "message_id", "sender_id")
COMMANDS = {"quote": 11068, "mention": 11069}


class WeComGroupArrivalPush:
    kind = "wecom_group_arrival_push"

    def __init__(self, trade, *, local=None):
        self.trade, self.store, self.local = trade, trade.store, local
        self.outbound = trade.group_replies.outbound

    @property
    def rules(self):
        return self.trade.group_rules

    def _source(self, route, target, *, sender):
        record = self.store.event_record(target["event_id"])
        event = record["payload"] if record else None
        if (not event or record["result"].get("ignored") or _coordinates(event) != route
                or not self.rules._accepted(event) or event["sender_id"] != sender
                or any(event[field] != target[field] for field in ("message_id", "occurred_at"))
                or not target.get("text") or event["content"].get("text") != target["text"]):
            return None
        return event

    def _source_pair(self, transition):
        route, match, purchase = (transition[field] for field in ("route", "match", "purchase"))
        original = self.trade.group_product_posts.get(match["event_id"])
        seller = self._source(route, match, sender=original["sender_id"]) if original and all(
            original.get(field) == match[field] for field in ("message_id", "text", "occurred_at", "merchant_id")) else None
        return seller, self._source(route, purchase, sender=purchase["sender_id"])

    def sources(self, transition):
        seller, purchase = self._source_pair(transition)
        return (seller, purchase) if seller and purchase else None

    def capture(self, transition, activation, expires):
        day = _day(transition["purchase"]["occurred_at"])
        if not activation.get("activation_id"):
            return transition
        route, match = transition["route"], transition["match"]
        config = self.rules._settings(route_key(route))
        midnight = datetime.combine(day, time(), BEIJING)
        gate = {"activation_id": activation["activation_id"], "expires_at": expires,
                "opens_at": (midnight + timedelta(minutes=_minutes(config["work_start"]))).timestamp(),
                "closes_at": (midnight + timedelta(minutes=_minutes(config["work_end"], end=True))).timestamp()}
        seller = purchase = None
        try:
            seller, purchase = self._source_pair(transition)
            plan = self.trade.reply_configuration.plan(route, ARRIVAL_SCENARIO, event=seller, purchase_event=purchase)
        except EVIDENCE_ERRORS:
            plan = unavailable_plan(ARRIVAL_SCENARIO)
        plan.update(quote_target={field: seller[field] for field in TARGET_FIELDS} if seller else None,
                    mention_target=purchase["sender_id"] if purchase else None,
                    purchase_target={field: purchase[field] for field in TARGET_FIELDS} if purchase else None)
        if _day(match["occurred_at"]) != day:
            return {**transition, "reply_plan": plan}
        key = outbound_key(self.kind, route_key(route), match["event_id"], transition["empty"]["merchant_id"], match["product_id"])
        reason = None
        if not plan["valid"]:
            reason = plan["reason"]
        elif not any(plan[name + "_enabled"] for name in COMMANDS):
            reason = "configured_disabled"
        elif not seller or not purchase:
            reason = "native_source_not_authorized"
        elif self.local is None and self.outbound.channel is None:
            reason = "offline_channel_unavailable"
        elif not self._automatic(transition):
            reason = "automatic_paused_or_disabled"
        self.store.put(self.kind, transition["id"], {"route": route, "purchase_event_id": transition["purchase"]["event_id"],
            "status": "not_sent" if reason else "ready", "reason": reason, "action_key": key, "reply_plan": plan}, expected_version=0)
        return {**transition, "arrival_push_gate": gate, "reply_plan": plan}

    def _automatic(self, transition):
        row = {**transition["purchase"], **transition["empty"]}
        if not self.trade.group_replies._workbench_allowed(row):
            return False
        if self.local is not None:
            return self.local.authorized(transition["route"])
        return self.trade.settings.send_enabled is True and self.trade.group_whitelist.permit(transition["route"], sending=True)

    def _live(self, transition):
        if not transition or not transition.get("reply_plan") or not transition.get("arrival_push_gate"):
            return None, "transition_unverified"
        if (_day(transition["match"]["occurred_at"]) != _day(transition["purchase"]["occurred_at"])
                or transition["state"] != "matched" or transition["empty"]["state"] != "empty"
                or transition["empty"]["reason"] != self.rules.arrival_empty_reason
                or transition.get("without_arrival", {}).get("reason") != self.rules.arrival_empty_reason):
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
        return (window, expiry), None

    def _verified_sources(self, transition, plan, *, matched=None):
        match, empty = transition["match"], transition["empty"]
        args = {**transition["purchase"], "merchant_id": empty["merchant_id"]}, empty["filters"], empty["quantity"]
        identity = (*POST_IDENTITY, "sku", "excel_version", "excel_sha256")

        def same(item):
            return all(item.get(field) == match.get(field) for field in identity)

        state, _, matches = self.rules._lookup(*args)
        if state == "matched" and not any(map(same, matches)):
            state, _, matches = self.rules._lookup(*args, links={match["short_link"]})
        if state != "matched" or not any(map(same, matches)):
            return None, "trigger_or_target_no_longer_recommendable"
        sources = self.sources(transition)
        if not sources or any({field: event[field] for field in TARGET_FIELDS} != plan[target]
                              for event, target in zip(sources, ("quote_target", "purchase_target"))):
            return None, "native_source_not_authorized"
        seller, purchase = sources
        if (not self.rules._member(seller, match["merchant_id"])
                or not self.rules._member(purchase, empty["merchant_id"])):
            return None, "current_member_unverified"
        if matched is not None:
            matched.append(next(item for item in matches if same(item)))
        return sources, None

    def _native(self, transition, plan, sources, key, step):
        seller, purchase = sources
        route = transition["route"]
        roster = self.outbound.channel.roster(dict(route))
        members = roster.get("members") if isinstance(roster, dict) and roster.get("route") == route else None
        if not isinstance(members, (list, tuple)) or any(not isinstance(member, dict) for member in members):
            return None, "current_member_unverified"
        current = [member for member in members if member.get("current") is True]
        merchant, sender = transition["match"]["merchant_id"], seller["sender_id"]
        sellers = [member for member in current if member.get("merchant_id") == merchant or member.get("member_id") == sender]
        if (len(sellers) != 1 or sellers[0].get("merchant_id") != merchant or sellers[0].get("member_id") != sender
                or sellers[0].get("verified") is not True):
            return None, "current_member_unverified"
        mention = step == "mention"
        return self.outbound.native_action(key=key, route=route,
            quote={**seller, "text": seller["content"]["text"]}, text=plan[step + "_text"],
            merchant=transition["empty"]["merchant_id"], sender=purchase["sender_id"], mention=mention, mention_only=mention)

    def _window_bounds(self, transition):
        gate = transition["arrival_push_gate"]
        config = self.rules._settings(route_key(transition["route"]))
        midnight = datetime.combine(_day(transition["purchase"]["occurred_at"]), time(), BEIJING)
        opens = (midnight + timedelta(minutes=_minutes(config["work_start"]))).timestamp()
        closes = (midnight + timedelta(minutes=_minutes(config["work_end"], end=True))).timestamp()
        return max(opens, gate["opens_at"]), min(closes, gate["closes_at"])

    def _in_window(self, transition, window):
        opens, closes = self._window_bounds(transition)
        return window["allowed"] and opens <= self.trade.clock() < closes

    def _prepare(self, transition, plan, key, step=None, *, capture=None):
        if _day(self.trade.clock()) != _day(transition["purchase"]["occurred_at"]):
            return None, "beijing_day_ended"
        live, reason = self._live(transition)
        if reason:
            return None, reason
        if not self._in_window(transition, live[0]) or not self._automatic(transition):
            return None, "automatic_paused_or_silent"
        matched = [] if capture is not None else None
        sources, reason = self._verified_sources(transition, plan, matched=matched)
        if reason:
            return None, reason
        if any(is_wecom_recovery(event) for event in sources):
            return None, "wecom_recovery_no_send"
        if step is None:
            action, reason = self.local.prepare(transition, plan, sources, key, min(live[1], self._window_bounds(transition)[1]))
        else:
            action, reason = self._native(transition, plan, sources, key, step)
        if reason:
            return None, reason
        live, reason = self._live(transition)
        if reason:
            return None, reason
        if not self._in_window(transition, live[0]) or not self._automatic(transition):
            return None, "automatic_paused_or_silent"
        if step is None and not self.trade.clock() < action["expires_at"] <= min(live[1], self._window_bounds(transition)[1]):
            return None, "followup_expired"
        if capture is not None:
            row = self.store.get(self.rules.decision_kind, transition["purchase"]["event_id"])
            capture.update(snapshot=self.trade.purchase_followup.capture(row, matched), action=action)
        return action, None

    def _prepare_native_snapshot(self, transition, plan, parent, step):
        child = parent + ":" + step
        snapshot = {}
        action, reason = self._prepare(transition, plan, child, step, capture=snapshot)
        if reason:
            return action, reason
        kind = "wecom_purchase_arrival_recommendation_request"
        prior = self.store.get(kind, child)
        quote = self.store.get(kind, parent + ":quote") if step == "mention" else None
        first = prior or quote
        if (prior and prior["action"] != action or first and self.trade.purchase_followup.numbers(first["snapshot"])
                != self.trade.purchase_followup.numbers(snapshot["snapshot"])):
            return None, "arrival_request_changed"
        if not prior:
            self.store.put(kind, child, {**snapshot, **({"snapshot": first["snapshot"]} if first else {})}, expected_version=0)
        return action, None

    def _promote_native(self, key, plan):
        snapshot = None
        for segment in COMMANDS:
            if not plan[segment + "_enabled"]:
                continue
            child = key + ":" + segment
            entry = self.store.get(self.outbound.kind, child)
            frozen = self.store.get("wecom_purchase_arrival_recommendation_request", child)
            if not entry or not frozen or not frozen["snapshot"]:
                return
            action = frozen["action"]
            if (entry["status"] != "submitted" or entry["reason"] != "offline_receipt_verified" or not entry.get("receipt_id")
                    or entry["route"] != action["route"] or entry["operation"] != action["operation"]
                    or entry["quoted_message_id"] != action["quote"]["message_id"]
                    or entry["mention_member_ids"] != action["mention_member_ids"] or snapshot and snapshot != frozen["snapshot"]):
                return
            snapshot = frozen["snapshot"]
        self.trade.purchase_followup.promote(snapshot, key)

    def _plan(self, row, transition):
        live, reason = self._live(transition)
        if reason:
            return {"status": "not_sent", "reason": reason}
        window, expires = live
        now = self.trade.clock()
        day = _day(transition["purchase"]["occurred_at"])
        if _day(now) > day:
            suggestion = WeComGroupArrivals(self.trade).suggest(row["id"])
            return {"status": "suggested", "reason": "cross_day_suggestion"} if suggestion else {
                "status": "not_sent", "reason": "cross_day_evidence_unverified"}
        if _day(now) != day or not self._automatic(transition):
            return {"status": "not_sent", "reason": "automatic_paused_or_disabled"}
        plan, key = row["reply_plan"], row["action_key"]
        sources, reason = self._verified_sources(transition, plan)
        if reason:
            return {"status": "not_sent", "reason": reason}
        if self.local is None:
            if self.outbound.channel is None:
                return {"status": "not_sent", "reason": "offline_channel_unavailable"}
            for step in COMMANDS:
                if plan[step + "_enabled"]:
                    _, reason = self._native(transition, plan, sources, key + ":" + step, step)
                    if reason:
                        return {"status": "not_sent", "reason": reason}
        if not self._in_window(transition, window):
            opening, closing = self._window_bounds(transition)
            midnight = datetime.combine(day + timedelta(days=1), time(), BEIJING).timestamp()
            return {"status": "waiting", "reason": "silent_until_open_or_midnight",
                    "due_at": min(expires, opening if now < opening < closing else midnight)}
        return {"status": "planned", "reason": "see_action_results"}

    def run(self):
        if not self.rules.routes:
            return []
        pending = []
        for row in self.store.list(self.kind):
            if row["status"] not in ("ready", "waiting"):
                if self.local is None and self.trade.purchase_followup.native_enabled and row["status"] == "planned":
                    self._promote_native(row["action_key"], row["reply_plan"])
                continue
            request = None
            capture = {} if self.trade.purchase_followup.local is not None else None
            with self.store.transaction():
                current = self.store.get(self.kind, row["id"])
                if current["status"] not in ("ready", "waiting"):
                    continue
                transition = self.store.get(WeComGroupArrivals.transition_kind, row["id"])
                key = current.get("action_key")
                try:
                    update = self._plan(current, transition)
                    if update["status"] == "planned" and self.store.get(self.outbound.kind, key):
                        update = {"status": "not_sent", "reason": "duplicate_arrival_merchant_product"}
                    if update["status"] == "planned" and self.local is not None:
                        request, reason = self._prepare(transition, current["reply_plan"], key, capture=capture)
                        if reason:
                            update = {"status": "not_sent", "reason": reason}
                except EVIDENCE_ERRORS:
                    update = {"status": "not_sent", "reason": "preflight_evidence_unavailable"}
                if any(current.get(field) != value for field, value in update.items()):
                    self.store.put(self.kind, row["id"], {**current, **update}, expected_version=current["_version"])
                if update["status"] == "planned":
                    identity = {"route": transition["route"], "transition_id": transition["id"],
                        "purchase_event_id": transition["purchase"]["event_id"], "arrival_event_id": transition["match"]["event_id"],
                        "target_event_id": transition["match"]["event_id"], "product_id": transition["match"]["product_id"]}
                    self.store.put(self.outbound.kind, key, {**identity, "status": "unknown", "reason": "attempt_not_reconciled",
                        "reserved_at": self.trade.clock(), **({"expires_at": request["expires_at"]} if request else {})}, expected_version=0)
                    if request is not None and capture and capture["snapshot"]:
                        self.store.put("wecom_purchase_arrival_recommendation_request", key, capture, expected_version=0)
            if update["status"] == "waiting":
                pending.append(update["due_at"])
            elif update["status"] == "planned":
                if request is not None:
                    result = self.local.submit(request)
                    with self.store.transaction():
                        self.store.put(self.outbound.kind, key, {**self.store.get(self.outbound.kind, key), **result})
                        if capture and result["status"] == "submitted" and result.get("receipt_id") == "wecom-purchase-arrival:" + key:
                            self.trade.purchase_followup.promote(capture["snapshot"], key)
                else:
                    plan = current["reply_plan"]
                    for step in COMMANDS:
                        if not plan[step + "_enabled"]:
                            continue
                        child = key + ":" + step
                        if self.trade.purchase_followup.native_enabled:
                            result = self.outbound.attempt(child, {**identity, "track_call_boundary": True},
                                                           lambda: self._prepare_native_snapshot(transition, plan, key, step))
                        else:
                            result = self.outbound.attempt(child, identity, lambda: self._prepare(transition, plan, child, step))
                        if result["status"] != "submitted":
                            break
                    if self.trade.purchase_followup.native_enabled:
                        self._promote_native(key, plan)
        return pending

    def snapshot(self, decision):
        route = _coordinates(decision)
        identifier = outbound_key(decision["event_id"], decision["demand_id"], decision.get("condition_version"))
        row = self.store.get(self.kind, identifier)
        if not row or row["route"] != route:
            return None
        transition = self.store.get(WeComGroupArrivals.transition_kind, identifier)
        plan, key = row.get("reply_plan"), row.get("action_key")
        status, reason, actions = row["status"], row["reason"], []
        steps = {}
        if plan:
            parent = self.store.get(self.outbound.kind, key) if status == "planned" else None
            if parent and parent.get("transition_id") != identifier:
                parent = None
            for name, command in COMMANDS.items():
                active = plan[name + "_enabled"]
                child = self.store.get(self.outbound.kind, key + ":" + name) if parent and active else None
                if parent and "steps" in parent:
                    steps[name] = parent["steps"][name]
                elif child and child.get("transition_id") == identifier:
                    steps[name] = {"state": child["status"], "reason": child["reason"], "command": command,
                                   "proof_level": "submission" if child["status"] == "submitted" else "none"}
                else:
                    waiting = active and parent and not (name == "mention" and plan["quote_enabled"] and
                                                         steps["quote"]["state"] != "submitted" and "expires_at" not in parent)
                    steps[name] = {"state": "unknown" if waiting else "not_sent", "command": command, "proof_level": "none",
                                   "reason": ("configured_disabled" if not active else "attempt_not_reconciled" if waiting else
                                              "quote_not_confirmed" if parent else reason)}
            if status == "planned":
                enabled = [steps[name] for name in COMMANDS if plan[name + "_enabled"]]
                remaining = next((step for step in enabled if step["state"] != "submitted"), None)
                status = ("submitted" if remaining is None else "partial" if any(step["state"] == "submitted" for step in enabled)
                          else remaining["state"])
                reason = remaining["reason"] if remaining else "submitted_not_delivered"
                actions.append({"action_key": key, "product_id": transition["match"]["product_id"],
                    "status": status, "reason": reason, "steps": steps,
                    **{field: parent[field] for field in ("expires_at", "receipt_id") if parent and field in parent}})
        elif status in ("ready", "waiting"):
            status, reason = "not_sent", "transition_unverified"
        else:
            for target in row.get("targets", []):
                saved = self.store.get(self.outbound.kind, target["action_key"])
                if saved and saved.get("route") == route and saved.get("transition_id") == identifier:
                    actions.append({field: saved[field] for field in ("action_key", "status", "reason", "receipt_id",
                        "attempted_at", "mention_member_ids", "quoted_message_id", "product_id") if field in saved})
            states = {action["status"] for action in actions}
            if states:
                status = next(iter(states)) if len(states) == 1 else "mixed"
        return {"status": status, "reason": reason, "at": transition["checked_at"],
                "route": route, "purchase_event_id": transition["purchase"]["event_id"],
                "due_at": row.get("due_at") if status == "waiting" else None, "transition_id": identifier,
                "transition_reason": transition["reason"], "empty": transition["empty"],
                "without_arrival": transition["without_arrival"],
                "trigger": {field: value for field, value in transition["match"].items() if field != "text"},
                "merchant_id": transition["empty"]["merchant_id"], "actions": actions,
                "reply_plan": plan, "steps": steps, "receiver_visible": False, "recipient_read": False}
