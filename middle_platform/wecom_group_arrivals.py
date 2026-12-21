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

    def _live(self, transition):
        route, purchase, empty = (transition[field] for field in ("route", "purchase", "empty"))
        if self.trade.group_whitelist.managed:
            source = self.store.event_record(purchase["event_id"])
            if not source or not self.trade.wecom_source_current(source["payload"]):
                return None
        active, lookup, config = self._policy(route)
        demand = self.store.get("demand", empty["demand_id"])
        decision = self.store.get(self.rules.decision_kind, purchase["event_id"])
        control = self.trade.workbench_control
        if (active.get("enabled") is not True or active.get("activated_at") != transition["activated_at"]
                or lookup.get("enabled") is not True or lookup.get("activated_at") != empty["activated_at"]
                or not decision or decision["_version"] != empty["version"] or decision["state"] != "empty"
                or not demand or demand.get("group_rule_source") != purchase["event_id"]
                or demand.get("merchant_id") != empty["merchant_id"] or demand.get("group_id") != route["group_id"]
                or demand.get("state") not in ("active", "partial") or demand.get("human_paused")
                or demand.get("condition_version") != empty["condition_version"]
                or self.rules._conditions(demand) != empty["filters"] or self.rules._remaining(demand) != empty["quantity"]
                or control is not None and not control.group_allowed(route["group_id"])):
            return None
        return purchase["occurred_at"] + 3600 * config["followup_hours"]

    def _verified(self, transition):
        return (self.rules.before_send(transition["purchase"]["event_id"])["state"] == "empty"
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
            if (row["state"] != "empty" or row["reason"] != self.rules.arrival_empty_reason
                    or any(row.get(field) != value for field, value in route.items())
                    or not start < row["occurred_at"] <= row["decided_at"] < post["occurred_at"]):
                continue
            identifier = hashlib.sha256(encode([row["event_id"], row["demand_id"], row["condition_version"]]).encode()).hexdigest()
            if self.store.get(self.transition_kind, identifier):
                continue
            transition = {"route": route, "activated_at": start, "purchase": {field: row[field] for field in SOURCE_FIELDS},
                          "empty": {**{field: row[field] for field in ("state", "reason", "decided_at", "demand_id", "merchant_id",
                                     "activated_at", "condition_version", "filters", "quantity")}, "version": row["_version"]}}
            expires = self._live(transition)
            if expires is None or now >= expires or not self._verified(transition):
                continue
            source = self.store.event_record(row["event_id"])["payload"]
            transition["purchase"]["text"] = source["content"].get("text", "")
            args = (row, row["filters"], row["quantity"])
            without = self.rules._lookup(*args, links=other_links)[:2]
            if without != ("empty", self.rules.arrival_empty_reason):
                continue
            state, reason, matches = self.rules._lookup(*args, links=visible_links)
            if state != "matched" or len(matches) != 1 or matches[0]["event_id"] != post["event_id"]:
                continue
            transition = {**transition, "id": identifier, "match": matches[0],
                "state": state, "reason": reason, "checked_at": now,
                "without_arrival": {"state": without[0], "reason": without[1], "checked_at": now}}
            transition = self.trade.group_arrival_push.capture(transition, activation, expires)
            transition = self.store.put(self.transition_kind, identifier, transition, expected_version=0)
            if _day(post["occurred_at"]) > _day(row["occurred_at"]):
                self._create(transition, expires)

    def _create(self, transition, expires):
        return self.store.put(self.suggestion_kind, transition["id"], {**transition, "expires_at": expires, "state": "pending"},
                              expected_version=0)

    def _still_matched(self, transition):
        empty, match, purchase = (transition[field] for field in ("empty", "match", "purchase"))
        state, _, matches = self.rules._lookup({**purchase, "merchant_id": empty["merchant_id"]},
                                              empty["filters"], empty["quantity"], links={match["short_link"]})
        return state == "matched" and any((item["event_id"], item["product_id"]) == (match["event_id"], match["product_id"])
                                          for item in matches)

    def suggest(self, transition_id):
        """Explicit 07 seam: existing transition only, no scheduling or sending."""
        with self.trade._catalog_transaction():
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
            return self._create(transition, expiry)

    def _view(self, row):
        if row["state"] == "followed":
            return row
        deadline = self._live(row)
        if self.trade.clock() >= row["expires_at"] or deadline is not None and self.trade.clock() >= deadline:
            return {**row, "state": "expired"}
        if deadline is None:
            return {**row, "state": "inactive"}
        return {**row, "expires_at": min(deadline, row["expires_at"])}

    def list(self):
        with self.trade._catalog_transaction():
            return [self._view(row) for row in reversed(self.store.list(self.suggestion_kind))
                    if self.rules.routes.get(route_key(row["route"])) == row["route"]]

    def follow(self, identifier, operator):
        with self.trade._catalog_transaction():
            row = self.store.get(self.suggestion_kind, identifier)
            if not row or self.rules.routes.get(route_key(row["route"])) != row["route"]:
                raise KeyError(identifier)
            current = self._view(row)
            if current["state"] == "followed":
                return current
            if current["state"] != "pending" or not self._verified(row) or not self._still_matched(row):
                raise TradeConflict("跟进建议已失效或当前证据无法核实")
            return self.store.put(self.suggestion_kind, identifier, {**row, "state": "followed", "followed_by": operator,
                                  "followed_at": self.trade.clock()}, expected_version=row["_version"])
