"""Observe a first empty-to-matched transition without planning any delivery."""

import hashlib
from datetime import datetime

from .store import TradeConflict, encode
from .wecom_group_rules import BEIJING, ROUTE_FIELDS, SOURCE_FIELDS, route_key


def _day(timestamp):
    return datetime.fromtimestamp(timestamp, BEIJING).date()


class WeComGroupArrivals:
    transition_kind = "wecom_group_arrival_transition"
    suggestion_kind = "wecom_group_arrival_suggestion"

    def __init__(self, trade):
        self.trade, self.store, self.rules = trade, trade.store, trade.group_rules

    def _policy(self, route):
        key = self.rules._authorize(route)
        state = self.rules._activation(key)
        return state.get("purchase_followup", {}), state.get("purchase_lookup", {}), self.rules._settings(key)

    def _context(self, transition):
        route, purchase, empty = (transition[field] for field in ("route", "purchase", "empty"))
        active, lookup, config = self._policy(route)
        demand = self.store.get("demand", empty["demand_id"])
        decision = self.store.get(self.rules.decision_kind, purchase["event_id"])
        settings = self.store.get(self.rules.settings_kind, route_key(route))
        deadline = purchase["occurred_at"] + 3600 * config["followup_hours"]
        control = self.trade.workbench_control
        source = self.store.event_record(purchase["event_id"])
        reasons = []
        if self.trade.group_whitelist.managed and (not source or not self.trade.wecom_source_current(source["payload"])):
            reasons.append("purchase_source_no_longer_current")
        if active.get("enabled") is not True:
            reasons.append("followup_disabled")
        elif (active.get("activated_at") != transition["activated_at"]
                or transition.get("activation_id", active.get("activation_id")) != active.get("activation_id")):
            reasons.append("followup_activation_changed")
        if lookup.get("enabled") is not True or lookup.get("activated_at") != empty["activated_at"]:
            reasons.append("lookup_activation_changed")
        if not decision or decision["_version"] != empty["version"] or decision["state"] != "empty":
            reasons.append("empty_decision_no_longer_effective")
        if (not demand or demand.get("group_rule_source") != purchase["event_id"]
                or demand.get("merchant_id") != empty["merchant_id"] or demand.get("group_id") != route["group_id"]
                or demand.get("state") not in ("active", "partial")):
            reasons.append("purchase_no_longer_effective")
        elif demand.get("human_paused"):
            reasons.append("purchase_paused")
        if demand:
            if (demand.get("condition_version") != empty["condition_version"]
                    or self.rules._conditions(demand) != empty["filters"]):
                reasons.append("purchase_conditions_changed")
            if self.rules._remaining(demand) != empty["quantity"]:
                reasons.append("purchase_quantity_changed")
        if control is not None and not control.group_allowed(route["group_id"], route["account_id"]):
            reasons.append("automation_paused")
        return {"reasons": reasons, "deadline": {"followup_hours": config["followup_hours"],
            "settings_version": settings["_version"] if settings else 0,
            "purchase_occurred_at": purchase["occurred_at"], "configured_expires_at": deadline,
            "created_expires_at": transition.get("created_expires_at", transition.get("expires_at", deadline))},
            "current_purchase": {"demand_id": empty["demand_id"], "state": demand.get("state") if demand else None,
                "source_event_id": demand.get("group_rule_source") if demand else None,
                "condition_version": demand.get("condition_version") if demand else None,
                "filters": self.rules._conditions(demand) if demand else None,
                "quantity": self.rules._remaining(demand) if demand else None}}

    def _live(self, transition):
        context = self._context(transition)
        return None if context["reasons"] else context["deadline"]["configured_expires_at"]

    def _verified(self, transition):
        return (self.rules.before_send(transition["purchase"]["event_id"])["state"] == "empty"
                and self._live(transition) is not None)

    def _verified_manual_follow(self, transition):
        return (self.rules.review_manual_follow(transition["purchase"]["event_id"])["state"] == "empty"
                and self._live(transition) is not None)

    def observe_batch(self, admitted):
        originals = self.trade.group_product_posts.list()
        for post in sorted(admitted, key=lambda item: item["occurred_at"]):
            def same_group(item):
                return all(item[field] == post[field] for field in ROUTE_FIELDS[1:])

            later = {item["event_id"]: item["short_link"] for item in admitted
                     if item["occurred_at"] > post["occurred_at"] and same_group(item)}
            visible = [item for item in originals if item["event_id"] not in later
                       and item.get("wecom_group_current", True) and same_group(item)]
            visible_links = {item["short_link"] for item in visible}
            if not visible_links.isdisjoint(later.values()):
                continue
            self._observe(post, visible, visible_links)

    def _observe(self, post, visible, visible_links):
        route = {"scope": self.store.scope, **{field: post[field] for field in ROUTE_FIELDS[1:]}}
        if self.rules.routes.get(route_key(route)) != route:
            return
        activation, _, _ = self._policy(route)
        start = activation.get("activated_at")
        if activation.get("enabled") is not True or not start < post["occurred_at"] <= self.trade.clock():
            return
        now = self.trade.clock()
        other_links = {item["short_link"] for item in visible if item["event_id"] != post["event_id"]}
        if post["short_link"] in other_links:
            return
        for row in self.store.list(self.rules.decision_kind):
            if (row["state"] != "empty" or row["reason"] != "complete_group_post_check"
                    or any(row.get(field) != value for field, value in route.items())
                    or not start < row["occurred_at"] <= row["decided_at"] < post["occurred_at"]):
                continue
            identifier = hashlib.sha256(encode([row["event_id"], row["demand_id"], row["condition_version"]]).encode()).hexdigest()
            if self.store.get(self.transition_kind, identifier):
                continue
            transition = {"route": route, "activated_at": start, "activation_id": activation.get("activation_id"),
                          "purchase": {field: row[field] for field in SOURCE_FIELDS},
                          "empty": {**{field: row[field] for field in ("state", "reason", "decided_at", "demand_id", "merchant_id",
                                     "activated_at", "condition_version", "filters", "quantity")}, "version": row["_version"]}}
            expires = self._live(transition)
            if expires is None or now >= expires or not self._verified(transition):
                continue
            source = self.store.event_record(row["event_id"])["payload"]
            transition["purchase"]["text"] = source["content"].get("text", "")
            args = (row, row["filters"], row["quantity"])
            if self.rules._lookup(*args, links=other_links)[:2] != ("empty", "complete_group_post_check"):
                continue
            state, reason, matches = self.rules._lookup(*args, links=visible_links)
            if state != "matched" or len(matches) != 1 or matches[0]["event_id"] != post["event_id"]:
                continue
            transition = {**transition, "id": identifier, "match": matches[0],
                "state": state, "reason": reason, "checked_at": now,
                "without_arrival": {"state": "empty", "reason": "complete_group_post_check", "checked_at": now}}
            transition = self.trade.group_arrival_push.capture(transition, activation, expires)
            transition = self.store.put(self.transition_kind, identifier, transition, expected_version=0)
            if _day(post["occurred_at"]) > _day(row["occurred_at"]):
                self._create(transition, expires)

    def _create(self, transition, expires):
        return self.store.put(self.suggestion_kind, transition["id"], {**transition, "expires_at": expires,
                              "created_expires_at": expires, "state": "pending"},
                              expected_version=0)

    def shorten_deadlines(self, route, hours):
        for row in self.store.list(self.suggestion_kind):
            if row["route"] != route or row["state"] == "followed":
                continue
            expires = min(row["expires_at"], row["purchase"]["occurred_at"] + 3600 * hours)
            if expires < row["expires_at"]:
                self.store.put(self.suggestion_kind, row["id"], {**row, "expires_at": expires},
                               expected_version=row["_version"])

    def _still_matched(self, transition):
        empty, match, purchase = (transition[field] for field in ("empty", "match", "purchase"))
        state, _, matches = self.rules._lookup(purchase, empty["filters"], empty["quantity"], links={match["short_link"]})
        return state == "matched" and any((item["event_id"], item["product_id"]) == (match["event_id"], match["product_id"])
                                          for item in matches)

    def suggest(self, transition_id):
        """Explicit 07 seam: existing transition only, no scheduling or sending."""
        with self.store.transaction():
            transition = self.store.get(self.transition_kind, transition_id)
            if not transition:
                raise KeyError(transition_id)
            self.rules._authorize(transition["route"])
            existing = self.store.get(self.suggestion_kind, transition_id)
            if existing:
                return self._view(existing)
            now = self.trade.clock()
            expiry = self._live(transition)
            if (expiry is None or now >= expiry or _day(now) <= _day(transition["purchase"]["occurred_at"])
                    or not self._verified(transition) or not self._still_matched(transition)):
                return None
            return self._view(self._create(transition, expiry))

    def _view(self, row):
        context = self._context(row)
        expires = row["expires_at"] if row["state"] == "followed" else min(
            context["deadline"]["configured_expires_at"], row["expires_at"])
        reasons = list(context["reasons"])
        original = self.trade.group_product_posts.get(row["match"]["event_id"])
        current = None
        if original and all(original[field] == row["route"][field] for field in ROUTE_FIELDS[1:]):
            public = self.trade.group_product_posts.public(original)
            current = {field: public[field] for field in ("event_id", "message_id", "occurred_at", "merchant_id", "text",
                "short_link", "recommendation", "first_sale", "evidence_check", "recheck_revision", "wecom_group_current")}
            recommendation = current["recommendation"]
            reasons.extend(recommendation["reasons"])
            product_id = recommendation.get("product_id")
            if product_id is not None and product_id != row["match"]["product_id"]:
                reasons.append("candidate_association_changed")
        else:
            reasons.append("candidate_not_available")
        if self.trade.clock() >= expires:
            state = "expired"
            reasons.insert(0, "suggestion_expired")
        elif context["reasons"] or "candidate_association_changed" in reasons:
            state = "inactive"
        elif current is None or current["recommendation"]["state"] == "unknown":
            state = "needs_review"
        elif current["recommendation"]["state"] != "recommendable":
            state = "inactive"
        else:
            state = "pending"
        return {**row, "state": "followed" if row["state"] == "followed" else state, "expires_at": expires,
                "current_candidate": current, "current_purchase": context["current_purchase"],
                "deadline": context["deadline"], "eligibility": {"state": state, "reasons": list(dict.fromkeys(reasons))}}

    def list(self):
        with self.store.transaction():
            return [self._view(row) for row in reversed(self.store.list(self.suggestion_kind))
                    if self.rules.routes.get(route_key(row["route"])) == row["route"]]

    def _review_versions(self, row):
        posts = self.trade.group_product_posts
        event_id = row["match"]["event_id"]
        key = route_key(row["route"])
        targets = ((self.suggestion_kind, row["id"]), (self.rules.decision_kind, row["purchase"]["event_id"]),
                   ("demand", row["empty"]["demand_id"]), (self.rules.settings_kind, key),
                   (self.rules.activation_kind, key), ("wecom_group_whitelist", "current"), (posts.kind, event_id),
                   *((kind, event_id) for kind in (posts.evidence.read_kind, posts.evidence.claim_kind,
                                                  posts.evidence.recommendation_kind, posts.evidence.sale_kind)))
        control = self.trade.workbench_control
        return {"entities": [(kind, identifier, (self.store.get(kind, identifier) or {}).get("_version", 0))
                             for kind, identifier in targets],
                "batches": [(batch["id"], batch["_version"]) for batch in self.store.list("batch")
                            if batch["group_id"] == row["route"]["group_id"]],
                "controls": None if control is None else {"policy": control.policy(),
                    "scopes": control._scope_controls(row["route"]["group_id"], row["route"]["account_id"])}}

    def follow(self, identifier, operator):
        with self.store.transaction():
            row = self.store.get(self.suggestion_kind, identifier)
            if not row or self.rules.routes.get(route_key(row["route"])) != row["route"]:
                raise KeyError(identifier)
            current = self._view(row)
            if current["state"] == "followed":
                return current
            if current["state"] != "pending":
                raise TradeConflict("跟进建议已失效或当前证据无法核实")
        verified = self._verified_manual_follow(row) and self._still_matched(row)
        with self.store.transaction():
            expected = self._review_versions(row)
        current = self._view(row)
        verified = verified and current["state"] == "pending" and self._verified_manual_follow(row)
        with self.store.transaction():
            latest = self.store.get(self.suggestion_kind, identifier)
            if latest and latest["state"] == "followed":
                return {**current, **latest}
            if (not verified or self._review_versions(row) != expected or self.trade.clock() >= current["expires_at"]):
                raise TradeConflict("跟进建议在复核期间已失效，请刷新核对当前原因")
            saved = self.store.put(self.suggestion_kind, identifier, {**row, "state": "followed", "followed_by": operator,
                                  "followed_at": self.trade.clock(), "expires_at": current["expires_at"]},
                                   expected_version=row["_version"])
            return {**current, **saved, "expires_at": current["expires_at"]}
