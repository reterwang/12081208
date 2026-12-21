"""Scoped purchase decisions over accepted WeCom sources and injected read-only evidence."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .contracts import IntegrationUnavailable, STRUCTURED_CONDITION_KEYS, match_conditions, validate_filters
from .group_product_csv import PREVIEW_NOTICE, SOURCE as TEST_INVENTORY_SOURCE
from .inbound import extract_source_links, native_reply_text_matches
from .posting_compliance import valid_id, wecom_event_id
from .store import TradeConflict
from .wecom_group_whitelist import ROUTE_FIELDS, route_key
from .wecom_inventory_reply import (DEFAULT_REPLY_TEMPLATES, resolve_reply_text,
                                     validate_reply_text)
from .wecom_reply_configuration import PURCHASE_SCENARIOS
from .wecom_reply_template import MAX_TEXT_LENGTH, printable


RULES = ("purchase_lookup", "purchase_followup", "new_seller")
SETTINGS = {"purchase_wait_minutes": 5, "followup_hours": 12, "new_seller_gap_days": 3,
            "new_seller_last_day": 14, "work_start": "09:00", "work_end": "21:00",
            "purchase_reply_mention": False,
            "matched_text": "本群有符合条件的商品，请核对原帖。",
            "empty_text": "暂未查到符合条件的本群商品。",
            "new_seller_text": DEFAULT_REPLY_TEMPLATES["new_seller"]}
BEIJING = timezone(timedelta(hours=8))
SOURCE_FIELDS = (*ROUTE_FIELDS, "event_id", "message_id", "sender_id", "occurred_at")
EVIDENCE_ERRORS = (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError)


def _minutes(value, *, end=False):
    if end and value == "24:00":
        return 1440
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError("invalid Beijing work time")
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def _config(values):
    if isinstance(values, dict) and values.keys() == SETTINGS.keys() - {"purchase_reply_mention"}:
        values = {**values, "purchase_reply_mention": False}
    if not isinstance(values, dict) or values.keys() != SETTINGS.keys():
        raise ValueError("rule settings require the complete settings fields only")
    if type(values["purchase_reply_mention"]) is not bool:
        raise ValueError("purchase reply mention requires a boolean")
    for field, limit in {"purchase_wait_minutes": 1440, "followup_hours": 168,
                         "new_seller_gap_days": 14, "new_seller_last_day": 14}.items():
        if type(values[field]) is not int or not 1 <= values[field] <= limit:
            raise ValueError("invalid rule duration")
    if (values["new_seller_gap_days"] > values["new_seller_last_day"]
            or _minutes(values["work_start"]) >= _minutes(values["work_end"], end=True)):
        raise ValueError("invalid rule time window")
    for field in ("matched_text", "empty_text", "new_seller_text"):
        text = values[field]
        if (not isinstance(text, str) or not text.strip() or len(text) > 2000
                or any(not char.isprintable() and char not in "\r\n\t" for char in text)):
            raise ValueError("invalid rule copy")
    return dict(values)


def _coordinates(event):
    return {field: event.get(field) for field in ROUTE_FIELDS}


class WeComGroupRules:
    arrival_empty_reason = "complete_group_post_check"
    settings_kind = "wecom_group_rule_settings"
    activation_kind = "wecom_group_rule_activation"
    decision_kind = "wecom_group_purchase_decision"
    replies_kind = "wecom_group_purchase_replies"

    def __init__(self, trade, routes=(), catalog=None, reply=None, *, test_inventory=None):
        self.trade, self.store = trade, trade.store
        self.catalog, self.reply = catalog, reply
        self.test_inventory = test_inventory
        self.available_rules = RULES
        if test_inventory is not None:
            self.activation_kind += "_test"
            self.decision_kind += "_test"
            self.settings_kind += "_test"
            self.available_rules = ("purchase_lookup",)
        self._legacy_routes = {}
        for route in routes:
            if (not isinstance(route, dict) or set(route) != set(ROUTE_FIELDS)
                    or not all(valid_id(value) for value in route.values()) or route["scope"] != self.store.scope
                    or not route["group_id"].startswith("R:") or len(route["group_id"]) <= 2):
                raise ValueError("invalid trusted WeCom group rule route")
            self._legacy_routes[route_key(route)] = dict(route)

    @property
    def routes(self):
        whitelist = self.trade.group_whitelist
        if not whitelist.managed:
            return self._legacy_routes
        routes = whitelist.routes()
        return {key: route for key, route in routes.items() if not self.test_inventory or route == self.test_inventory.route}

    def _authorize(self, route):
        if (not isinstance(route, dict) or set(route) != set(ROUTE_FIELDS)
                or not all(valid_id(value) for value in route.values())):
            raise PermissionError("unapproved WeCom group rule route")
        key = route_key(route)
        if self.routes.get(key) != route:
            raise PermissionError("unapproved WeCom group rule route")
        return key

    def _settings(self, key):
        row = self.store.get(self.settings_kind, key)
        return {**SETTINGS, **(row["settings"] if row else {})}

    def _reply_defaults(self):
        reader = getattr(getattr(self.trade, "runtime", None), "wecom_reply_templates", None)
        return reader() if reader else {**DEFAULT_REPLY_TEMPLATES, "_version": 0}

    def effective_reply_text(self, route, branch):
        key = self._authorize(route)
        row = self.store.get(self.settings_kind, key)
        return self._effective_reply_text(branch, row, self._reply_defaults())

    @staticmethod
    def _effective_reply_text(branch, row, defaults):
        return resolve_reply_text(branch, defaults, group_settings=row["settings"] if row else None,
                                  group_version=row["_version"] if row else 0, modes=row.get("reply_modes") if row else None)

    def _settings_view(self, key, defaults):
        row = self.store.get(self.settings_kind, key)
        return {"settings": {**SETTINGS, **(row["settings"] if row else {})}, "settings_version": row["_version"] if row else 0,
                "global_reply_version": defaults["_version"], "reply_text": {
                    branch: self._effective_reply_text(branch, row, defaults) for branch in DEFAULT_REPLY_TEMPLATES}}

    def _activation(self, key):
        row = self.store.get(self.activation_kind, key)
        return row["rules"] if row else {}

    def snapshot(self):
        with self.trade._catalog_transaction():
            snapshot = self._snapshot()
            for entry in self._window_routes().values():
                route = entry["route"]
                key = route_key(route)
                row = self.store.get(self.settings_kind, key)
                values = self._settings(key)
                snapshot["routes"].append({"route": route, "name": entry.get("name"), "window_only": True,
                    "settings_version": row["_version"] if row else 0,
                    "settings": {field: values[field] for field in ("work_start", "work_end")}})
            return snapshot

    def _window_routes(self):
        whitelist = self.trade.group_whitelist
        if not self.test_inventory or not whitelist.managed or getattr(self.trade, "alliance_recall", None) is None:
            return {}
        return {route_key(entry["route"]): entry for entry in whitelist.snapshot()["routes"]
                if entry["active"] and entry["route"] != self.test_inventory.route}

    def _save_window(self, payload, operator):
        route, window = payload["route"], payload["work_window"]
        if not isinstance(route, dict) or route.keys() != set(ROUTE_FIELDS) or not all(valid_id(val) for val in route.values()):
            raise PermissionError("invalid work window route")
        if not isinstance(window, dict) or window.keys() != {"work_start", "work_end"}:
            raise ValueError("work window requires start and end")
        key = route_key(route)
        with self.trade._catalog_transaction():
            if self._window_routes().get(key, {}).get("route") != route:
                raise PermissionError("inactive work window route")
            row = self.store.get(self.settings_kind, key)
            version = row["_version"] if row else 0
            if type(payload["expected_version"]) is not int or payload["expected_version"] != version:
                raise TradeConflict("时段已更新，请载入最新版本")
            current = self._settings(key)
            values = _config({**current, **window})
            if current != values:
                saved = self.store.put(self.settings_kind, key, {"settings": values, "operator": operator,
                    **({"reply_modes": row["reply_modes"]} if row and "reply_modes" in row else {})}, expected_version=version)
                self.store.audit("group-work-window:" + uuid4().hex, "wecom_group_rule_settings_changed",
                    route["group_id"], key, "authenticated_operator", {"operator": operator,
                    "before": {field: current[field] for field in window}, "after": window})
                version = saved["_version"]
            return {"route": route, "window_only": True, "settings": window, "settings_version": version}

    def _snapshot(self):
        records = self.store.list(self.decision_kind) if self.routes else []
        def review(row):
            reply = self.trade.group_replies.snapshot(row)
            arrival = self.trade.group_arrival_push.snapshot(row)
            test_quote = self.trade.test_purchase_quotes.snapshot(row) if self.test_inventory else None
            alliance = getattr(self.trade, "alliance_recall", None)
            alliance_check = alliance.record(row["demand_id"]) if alliance is not None else None
            return {**row, **({"first_reply": reply} if reply else {}), **({"arrival_push": arrival} if arrival else {}),
                    **({"test_quote_reply": test_quote} if test_quote else {}),
                    **({"alliance_check": alliance_check} if alliance_check else {})}
        defaults = self._reply_defaults()
        alliance = getattr(self.trade, "alliance_recall", None)
        return {"rules": list(self.available_rules), **({"alliance_onsale": alliance.status()} if alliance is not None else {}),
                 "routes": [{"route": dict(route), **self._settings_view(key, defaults),
                 **({"inventory_source": "group_message" if self.trade.message_supplies.enabled else TEST_INVENTORY_SOURCE,
                     "test_quote_configured": bool(self.test_inventory and self.trade.test_purchase_quotes.configured)}
                    if self.test_inventory or self.trade.message_supplies.enabled else {}),
                 "activation": self._activation(key), "new_seller_records": self.trade.new_seller.snapshot(route),
                 "records": [review(row) for row in reversed(records)
                     if _coordinates(row) == route][:50]} for key, route in self.routes.items()]}

    def save(self, payload, operator):
        if set(payload) == {"route", "work_window", "expected_version"}:
            return self._save_window(payload, operator)
        basic = {"route", "settings"}
        versioned = {"expected_version", "expected_global_version", "reply_modes"}
        legacy = set(payload) == basic
        if not legacy and set(payload) != basic | versioned:
            raise ValueError("save settings and activation separately")
        key = self._authorize(payload["route"])
        values = _config(payload["settings"])
        with self.trade._catalog_transaction():
            row = self.store.get(self.settings_kind, key)
            defaults = self._reply_defaults()
            version = row["_version"] if row else 0
            if legacy:
                if row and "reply_modes" in row:
                    raise TradeConflict("群规则参数已更新，请载入最新版本")
                modes = None
            else:
                modes = payload["reply_modes"]
                if (not isinstance(modes, dict) or modes.keys() != DEFAULT_REPLY_TEMPLATES.keys()
                        or any(mode not in ("inherit", "override") for mode in modes.values())):
                    raise ValueError("select inheritance or override for every reply branch")
                if (type(payload["expected_version"]) is not int or payload["expected_version"] != version
                        or type(payload["expected_global_version"]) is not int
                        or ("inherit" in modes.values() and payload["expected_global_version"] != defaults["_version"])):
                    raise TradeConflict("群规则或全局文案已更新，请载入最新版本")
            for branch in DEFAULT_REPLY_TEMPLATES:
                field = branch + "_text"
                if row and values[field] == row["settings"][field]:
                    continue
                validate_reply_text(branch, values[field], group=True)
            if row is None or row["settings"] != values or row.get("reply_modes") != modes:
                self.store.put(self.settings_kind, key, {"settings": values, "operator": operator,
                    **({"reply_modes": modes} if modes is not None else {})}, expected_version=version)
                self.store.audit("group-rule-settings:" + uuid4().hex, "wecom_group_rule_settings_changed",
                    payload["route"]["group_id"], key, "authenticated_operator", {"operator": operator,
                    "before": row, "after": self._settings_view(key, defaults)})
            return {"route": payload["route"], **self._settings_view(key, defaults)}

    def activate(self, payload, operator):
        if (set(payload) != {"route", "rule", "enabled"} or payload["rule"] not in self.available_rules
                or type(payload["enabled"]) is not bool):
            raise ValueError("activation requires one rule and one boolean")
        key = self._authorize(payload["route"])
        with self.trade._catalog_transaction():
            rules = self._activation(key)
            previous = rules.get(payload["rule"], {})
            if previous.get("enabled", False) != payload["enabled"]:
                rules[payload["rule"]] = {"enabled": payload["enabled"], "activated_at": self.trade.clock()
                                          if payload["enabled"] else None, "operator": operator,
                                          "activation_id": uuid4().hex if payload["enabled"] else None}
                self.store.put(self.activation_kind, key, {"rules": rules})
        return {"route": payload["route"], "activation": rules}

    def automatic_window(self, route, rule, *, at=None):
        key = self._authorize(route)
        if rule not in RULES:
            raise ValueError("unknown rule")
        city_time = datetime.fromtimestamp(self.trade.clock() if at is None else at, BEIJING)
        minute = city_time.hour * 60 + city_time.minute
        values = self._settings(key)
        active = self._activation(key).get(rule, {})
        in_window = _minutes(values["work_start"]) <= minute < _minutes(values["work_end"], end=True)
        return {"allowed": active.get("enabled") is True and in_window, "in_window": in_window, **active}

    def _native_route(self, event):
        route = self._inbound_route(event)
        if (not route or event.get("direction") != "in" or not valid_id(event.get("sender_id"))
                or event["sender_id"] == route["account_id"] or type(event.get("occurred_at")) is not int
                or not 0 < event["occurred_at"] <= self.trade.clock() + 5 or not valid_id(event.get("message_id"))
                or event["event_id"] != wecom_event_id(route["binding_id"], route["account_id"], route["group_id"], event["message_id"])):
            return None
        return route

    def _inbound_route(self, event):
        route = _coordinates(event)
        if (not self.routes or not all(valid_id(value) for value in route.values())
                or self.routes.get(route_key(route)) != route
                or event.get("type") != "wechat.message" or event.get("direction", "in") != "in"
                or event.get("conversation_id") != route["group_id"]
                or not self.trade.group_whitelist.permit(route)):
            return None
        return route

    def isolate_purchase_source(self, event):
        route = self._native_route(event)
        if not route:
            return False
        active = self._activation(route_key(route)).get("purchase_lookup", {})
        quote = event["content"].get("wecom_posting")
        return (active.get("enabled") is True and event["occurred_at"] > active["activated_at"]
                and not event["content"].get("media") and isinstance(quote, dict) and quote.get("quote_status") == "none")

    def _accepted(self, event):
        if not self._native_route(event):
            return None
        return self._accepted_inbound(event)

    def _accepted_inbound(self, event):
        stored = self.store.event_record(event["event_id"])
        return stored if (stored and stored["result"].get("accepted") is True and stored["payload"] == event
                          and self.trade.wecom_source_current(event)) else None

    def purchase_takeover(self, intent, batch):
        if not self.routes:
            return []
        events = batch["events"]
        ids = intent.get("source_message_ids")
        if isinstance(ids, list) and ids and all(valid_id(identifier) for identifier in ids):
            attributed = [event for event in events if event["event_id"] in ids]
            if len(attributed) == len(set(ids)):
                events = attributed
        owned = []
        for event in events:
            route = self._inbound_route(event)
            if not route or event["sender_id"] != batch["sender_id"]:
                continue
            active = self._activation(route_key(route)).get("purchase_lookup", {})
            enabled = active.get("enabled") is True
            accepted = self._accepted_inbound(event) if enabled or self.test_inventory else None
            if accepted and accepted["result"].get("batch_id") == batch["id"]:
                owned.append((event, route, active["activated_at"] if enabled else None, accepted["created_at"]))
        return owned

    @staticmethod
    def purchase_fields(source, owned):
        fields = {"group_rule_source": source["event_id"]} if source else {}
        if owned:
            routes = {route_key(route): route for _, route, _, _ in owned}
            fields.update(group_rule_routes=list(routes.values()), group_rule_source=fields.get("group_rule_source"))
        return fields

    def record_unverified_purchase(self, owned, demand):
        for event, _, start, accepted_at in owned:
            occurred = event.get("occurred_at")
            if (start is None or accepted_at < start or type(occurred) is int and 0 < occurred <= start
                    or self.store.get(self.decision_kind, event["event_id"]) is not None):
                continue
            evidence = {field: event.get(field) for field in SOURCE_FIELDS}
            evidence["occurred_at"] = occurred if type(occurred) is int and 0 < occurred <= self.trade.clock() + 5 else None
            self.store.put(self.decision_kind, event["event_id"], {**evidence, "demand_id": demand["id"],
                "merchant_id": demand["merchant_id"], "activated_at": start, "recognized_at": self.trade.clock(),
                "decided_at": self.trade.clock(), "state": "unknown", "reason": "purchase_source_unverified",
                "matches": []}, expected_version=0)

    def purchase_source(self, intent, batch):
        if not self.routes or batch.get("corrected_by"):
            return None
        events = batch["events"]
        buy_intents = [item for item in batch["recognition"]["intents"] if isinstance(item, dict) and item.get("intent") == "buy"]
        ids = intent.get("source_message_ids")
        if not ids and len(events) == len(buy_intents) == 1:
            ids = [events[0]["event_id"]]
        if not isinstance(ids, list) or len(ids) != 1 or not valid_id(ids[0]):
            return None
        if len(buy_intents) > 1 and sum(isinstance(item.get("source_message_ids"), list)
                                       and ids[0] in item["source_message_ids"] for item in buy_intents) != 1:
            return None
        event = next((item for item in events if item["event_id"] == ids[0]), None)
        if not event or not self._accepted(event):
            return None
        if self.trade.group_whitelist.managed and self._activation(route_key(event)).get("purchase_lookup", {}).get("enabled") is not True:
            return None
        content = event["content"]
        quote = content.get("wecom_posting")
        if (event["group_id"] != batch["group_id"] or event["sender_id"] != batch["sender_id"]
                or content.get("media") or not isinstance(content.get("text"), str) or not content["text"].strip()
                or not isinstance(quote, dict) or quote.get("quote_status") != "none"
                or "quoted_message_id" in quote or "reply_text" in quote
                or not self._member(event, batch["merchant_id"])):
            return None
        return event

    def _member(self, event, merchant=None):
        try:
            member = self.trade._resolve(event["sender_id"], event["group_id"], event=event)
        except EVIDENCE_ERRORS:
            return None
        if (member.get("member_role") not in ("merchant", "buyer") or member.get("membership_state") == "left"
                or not valid_id(member.get("merchant_id")) or merchant is not None and member["merchant_id"] != merchant):
            return None
        return member["merchant_id"]

    def register(self, event, demand):
        key = self._authorize(_coordinates(event))
        source = self._accepted(event)
        active = self._activation(key).get("purchase_lookup", {})
        start = active.get("activated_at")
        if (not source or active.get("enabled") is not True or event["occurred_at"] <= start
                or source["created_at"] < start or not self._conditions(demand)):
            return
        if self.store.get(self.decision_kind, event["event_id"]) is None:
            self.store.put(self.decision_kind, event["event_id"], {**{field: event[field] for field in SOURCE_FIELDS},
                "demand_id": demand["id"], "merchant_id": demand["merchant_id"], "activated_at": start,
                "activation_id": active.get("activation_id"),
                "recognized_at": self.trade.clock(), "state": "waiting", "reason": "waiting_for_native_reply",
                "matches": []}, expected_version=0)

    def permits_demand_update(self, demand, batch):
        source_id = demand.get("group_rule_source")
        if not source_id:
            routes = demand.get("group_rule_routes")
            return not routes or bool(batch["events"] and all(self._inbound_route(event) in routes
                         and self._accepted_inbound(event) for event in batch["events"]))
        original = self.store.event_record(source_id)
        return bool(original and batch["events"] and all(self._accepted(event)
                    and _coordinates(event) == _coordinates(original["payload"]) for event in batch["events"]))

    def is_newer_purchase_source(self, event, demand):
        source_id = demand.get("group_rule_source")
        if not source_id:
            return True
        previous = self.store.event_record(source_id)
        return bool(previous and event["occurred_at"] > previous["payload"]["occurred_at"])

    @staticmethod
    def _conditions(demand):
        try:
            filters = validate_filters(demand["filters"])
        except (KeyError, ValueError, TypeError):
            return None
        return filters if filters.get("model") or filters.get("model_options") else None

    @staticmethod
    def _remaining(demand):
        return None if demand.get("quantity") is None else demand["quantity"] - demand.get("completed_quantity", 0)

    def observe(self, event):
        if not self._accepted(event):
            return
        content = event["content"]
        quote = content.get("wecom_posting")
        text = content.get("text")
        if (not isinstance(quote, dict) or quote.get("quote_status") != "linked" or content.get("media")
                or not valid_id(quote.get("quoted_message_id")) or not isinstance(quote.get("reply_text"), str)
                or not 0 < len(quote["reply_text"].strip()) <= 4096 or not isinstance(text, str)
                or any(quote.get("quoted_" + field, event[field]) != event[field] for field in ROUTE_FIELDS)):
            return
        target = wecom_event_id(event["binding_id"], event["account_id"], event["group_id"], quote["quoted_message_id"])
        if target == event["event_id"] or quote.get("quoted_event_id", target) != target:
            return
        if quote["reply_text"].strip() != text.strip():
            source = self.store.event_record(target) if self.test_inventory else None
            if not source or not self._accepted(source["payload"]) or not native_reply_text_matches(
                    text, quote["reply_text"], source["payload"]["content"].get("text")):
                return
        prior = self.store.get(self.replies_kind, target) or {}
        self.store.put(self.replies_kind, target, {"events": [*prior.get("events", []), event["event_id"]]})

    def _reply(self, row, filters, quantity):
        indexed = self.store.get(self.replies_kind, row["event_id"]) or {}
        events = []
        for identifier in indexed.get("events", []):
            stored = self.store.event_record(identifier)
            event = stored["payload"] if stored else None
            if (not event or _coordinates(row) != _coordinates(event) or not self._accepted(event)
                    or event["sender_id"] == row["sender_id"] or event["occurred_at"] < row["occurred_at"]
                    or event["occurred_at"] > self.trade.clock()):
                continue
            events.append(event)
        for event in sorted(events, key=lambda item: (item["occurred_at"], item["event_id"])):
            quote = event["content"]["wecom_posting"]
            merchant = self._member(event)
            if (not merchant or merchant == row["merchant_id"] or quote.get("quoted_sender_id", row["sender_id"]) != row["sender_id"]):
                continue
            text = quote["reply_text"].strip()
            if re.fullmatch(r"(?:收到|帮你?看看|我看看|无货|没货|没有货|稍等)[！!。,.，\s]*", text):
                continue
            try:
                evidence = self.reply(event, row) if self.reply else None
            except EVIDENCE_ERRORS:
                continue
            base = {**{field: event[field] for field in SOURCE_FIELDS}, "merchant_id": merchant,
                    "text": text, "target_event_id": row["event_id"], "quoted_message_id": row["message_id"]}
            if (isinstance(evidence, dict) and evidence.get("event_id") == event["event_id"]
                    and evidence.get("target_event_id") == row["event_id"] and valid_id(evidence.get("source"))
                    and self._match(evidence.get("product"), filters, quantity) is True):
                return {**base, "source": evidence["source"], "product": evidence["product"]}
            links = extract_source_links(text)
            if links:
                verdict, _, candidates = self._lookup(row, filters, quantity, links=links)
                matched = next((post for post in candidates if post["merchant_id"] == merchant), None)
                if verdict == "matched" and matched:
                    return {**base, "source": "verified_group_product_link", "post": matched}
        return None

    @staticmethod
    def _match(specs, filters, quantity):
        if not isinstance(specs, dict):
            return None
        matched = match_conditions(specs, filters)
        if matched is False:
            return False
        count = specs.get("quantity")
        if type(count) is not int or count < 0:
            return None
        if count < (quantity or 1):
            return False
        return None if matched is None else specs.get("status") == "available"

    def _lookup(self, row, filters, quantity, *, links=None):
        if self.trade.message_supplies.enabled:
            return self.trade.message_supplies.lookup(row, filters, quantity, links=links)
        route = _coordinates(row)
        originals = self.trade.group_product_posts
        if (not (self.catalog or self.test_inventory)
                or originals._coordinates(route) != {field: route[field] for field in ROUTE_FIELDS if field != "scope"}):
            return "unknown", "group_post_coverage_unavailable", []
        posts = [post for post in originals.list() if all(post[field] == route[field] for field in ROUTE_FIELDS[1:])
                 and post.get("wecom_group_current", True)
                 and post["occurred_at"] <= self.trade.clock() and (links is None or post["short_link"] in links)]
        observed = int(self.trade.clock())
        reader = None
        try:
            if self.test_inventory:
                claim_gaps = originals.evidence.test_claim_gaps(posts)
                evidence, reader = self.test_inventory.snapshot(route, posts, claim_gaps)
            else:
                evidence = self.catalog(route, posts)
        except EVIDENCE_ERRORS:
            return "unknown", "group_post_read_failed", []
        if (not isinstance(evidence, dict) or evidence.get("route") != route or not valid_id(evidence.get("source"))
                or type(evidence.get("observed_at")) is not int or evidence["observed_at"] < observed
                or evidence["observed_at"] > self.trade.clock() + 5 or not isinstance(evidence.get("products"), dict)):
            return "unknown", "group_post_read_unverified", []
        uncertain = evidence.get("complete") is not True
        matches = []
        excluded_products = set()
        for post in posts:
            try:
                recommendation = originals.recheck(post["event_id"], reader=reader)["recommendation"]
            except EVIDENCE_ERRORS:
                uncertain = True
                continue
            specs = evidence["products"].get(post["event_id"])
            if recommendation["state"] == "excluded":
                if self.test_inventory and specs:
                    excluded_products.add(specs["product_id"])
                continue
            if (not isinstance(specs, dict) or not valid_id(recommendation.get("product_id"))
                    or specs.get("product_id") != recommendation["product_id"]):
                uncertain = True
                continue
            match = self._match({**specs, "status": "available"}, filters, quantity)
            if match is False:
                continue
            coverage = recommendation["coverage"]
            if (match is not True or recommendation["state"] != "recommendable"
                    or type(coverage.get("observed_at")) is not int or coverage["observed_at"] < observed):
                uncertain = True
                continue
            matches.append({**{field: post[field] for field in ("event_id", "message_id", "occurred_at", "merchant_id", "text", "short_link")},
                            "product_id": recommendation["product_id"], "reason": "exact_conditions_and_recommendable",
                            "coverage": coverage, "specification_source": evidence["source"],
                            "specification_observed_at": evidence["observed_at"]})
        if self.test_inventory:
            latest = {}
            for post in matches:
                if post["product_id"] not in excluded_products:
                    latest.setdefault(post["product_id"], post)
            matches = list(latest.values())[:3]
            if not matches and originals.has_unprocessed_originals():
                return "unknown", "group_product_intake_pending", []
        if uncertain and STRUCTURED_CONDITION_KEYS & filters.keys():
            return "unknown", "group_post_coverage_incomplete", []
        if matches:
            return "matched", "confirmed_group_posts", matches
        return ("unknown", "group_post_coverage_incomplete", []) if uncertain else ("empty", "complete_group_post_check", [])

    def _current(self, row):
        try:
            key = self._authorize(_coordinates(row))
        except PermissionError:
            return None, None, "route_not_authorized"
        active = self._activation(key).get("purchase_lookup", {})
        if not self.trade.group_whitelist.permit(_coordinates(row)):
            return None, None, "route_not_authorized"
        if (active.get("enabled") is not True or active.get("activated_at") != row["activated_at"]
                or "activation_id" in row and row["activation_id"] != active.get("activation_id")):
            return None, None, "activation_changed"
        demand = self.store.get("demand", row["demand_id"])
        original = self.store.event_record(row["event_id"])
        if (not original or not self._accepted(original["payload"]) or not self._member(original["payload"], row["merchant_id"])
                or not demand or demand.get("state") not in ("active", "partial") or demand.get("human_paused")
                or demand.get("merchant_id") != row["merchant_id"] or demand.get("group_rule_source") != row["event_id"]):
            return None, None, "purchase_source_no_longer_effective"
        filters = self._conditions(demand)
        if not filters:
            return None, None, "purchase_conditions_unverified"
        remaining = self._remaining(demand)
        if remaining is not None and remaining <= 0:
            return None, None, "purchase_no_remaining_quantity"
        return demand, filters, None

    def _finish(self, row, state, reason, **facts):
        if self.trade.message_supplies.enabled and state in {"matched", "empty"}:
            demand = self.store.get("demand", row["demand_id"])
            if demand and demand["condition_version"] == facts.get("condition_version"):
                matches = facts.get("matches", [])
                supplies = [self.store.get("publication", match["supply_id"]) for match in matches]
                products = [{**supply["filters"], "id": supply["id"], "supply_id": supply["id"],
                    "seller_id": supply["merchant_id"], "price": supply["quoted_price"], "status": "available",
                    "quantity": match["quantity"]} for supply, match in zip(supplies, matches)]
                quantity = sum(product["quantity"] for product in products)
                origin = {"data_source": "group_message", "dataset_id": self.store.scope}
                self.store.put("match_check", demand["id"], {**origin, "status": "checked", "permission_checked": True,
                    "condition_version": demand["condition_version"], "checked_at": self.trade.clock(),
                    "count": len(products), "quantity": quantity, "quantity_reliable": True, "products": products,
                    "preferred_group_id": row["group_id"], "group_count": len(products), "group_quantity": quantity})
                self.store.put("demand", demand["id"], {**demand, **origin, "match_status": "checked",
                    "match_condition_version": demand["condition_version"], "match_count": len(products),
                    "match_quantity": quantity, "quantity_reliable": True})
        if state == "unknown" and (self.trade.message_supplies.enabled or STRUCTURED_CONDITION_KEYS & facts.get("filters", {}).keys()):
            demand = self.store.get("demand", row["demand_id"])
            if demand and demand["condition_version"] == facts.get("condition_version"):
                origin = {"data_source": "group_message", "dataset_id": self.store.scope} if self.trade.message_supplies.enabled else {}
                self.store.put("match_check", demand["id"], {**origin, "status": "unavailable",
                    "condition_version": demand["condition_version"], "checked_at": self.trade.clock(),
                    "reason": reason})
                self.store.put("demand", demand["id"], {**demand, **origin, "match_status": "unavailable",
                    "match_condition_version": demand["condition_version"], "match_count": None,
                    "match_quantity": None, "quantity_reliable": False})
                self.trade._issue("demand", demand["id"], "matching_unavailable",
                    "求购条件或货源覆盖尚未核实，不能视为无货；请核对全部机型、电池、原机和任选条件。", demand)
        return self.store.put(self.decision_kind, row["event_id"], {**row, "state": state, "reason": reason,
            "decided_at": self.trade.clock(), **facts}, expected_version=row["_version"])

    def _purchase_preview(self, row, state, *, draft=None):
        if not self.test_inventory:
            return self._purchase_reply(row, state, draft=draft)
        return self._test_reply_preview(row, state) if draft is None else self._test_reply_preview(row, state, draft=draft)

    def _purchase_reply(self, row, state, *, draft=None, verified_result=None, source=None, notice="", compose=None):
        if state not in ("matched", "empty"):
            return None
        accepted = self.store.event_record(row["event_id"])
        event = accepted["payload"] if accepted else None
        if (not event or not self._accepted(event) or any(event[field] != row[field] for field in SOURCE_FIELDS)
                or accepted["result"].get("event_id") != row["event_id"]):
            return None
        text = event["content"].get("text")
        if not isinstance(text, str) or not text.strip():
            return None
        route = _coordinates(row)
        try:
            plan = self.trade.reply_configuration.plan(route, PURCHASE_SCENARIOS[state], event=event,
                verified_result=verified_result or SETTINGS[state + "_text"].removesuffix("。"), draft=draft)
        except (AttributeError, KeyError, PermissionError, TypeError, ValueError):
            plan = {"scenario": PURCHASE_SCENARIOS[state], "valid": False, "reason": "reply_configuration_invalid",
                    "quote_enabled": False, "mention_enabled": False, "quote_text": "", "mention_text": ""}
        legacy = draft is None and all(version <= 0 for version in plan.get("config_versions", {}).values())
        for name in ("quote", "mention"):
            enabled, field = plan[name + "_enabled"], name + "_text"
            if not plan["valid"] or not enabled:
                continue
            rendered = plan[field]
            if compose is not None and name == "quote":
                rendered = compose(rendered, plan["sources"][field])
            if notice and (name == "quote" or not legacy):
                rendered = notice + rendered
            if not rendered.strip() or len(rendered) > MAX_TEXT_LENGTH or not printable(rendered):
                reason = ("enabled_text_empty" if not rendered.strip() else "rendered_text_too_long"
                          if len(rendered) > MAX_TEXT_LENGTH else "invalid_rendered_characters")
                plan.update(valid=False, reason=f"{field}:{reason}", errors=[{"field": field, "reason": reason}])
            else:
                plan[field] = rendered
        quote, mention = plan["quote_enabled"], plan["mention_enabled"]
        plan["quote_target"] = {field: event[field] for field in ("event_id", "message_id", "sender_id")}
        plan["mention_target"] = event["sender_id"]
        return {"source": source, "sendable": False,
                "operation": "native_quote" if legacy and quote and not mention else "native_quote_then_mention",
                "route": route, "legacy_contract": legacy,
                "mention_member_ids": [event["sender_id"]] if mention else [],
                "quote": {**plan["quote_target"], "text": text},
                "text": plan["quote_text"], "reply_plan": plan, "reply_text": self.effective_reply_text(route, state)}

    def _test_reply_preview(self, row, state, *, draft=None, verified_result=None):
        if self.trade.message_supplies.enabled:
            from .group_message_supplies import NOTICE, SOURCE
            source, notice = SOURCE, NOTICE
        else:
            source, notice = TEST_INVENTORY_SOURCE, PREVIEW_NOTICE
        return self._purchase_reply(row, state, source=source, notice=notice, draft=draft,
                                    verified_result=verified_result or SETTINGS.get(state + "_text"))

    def run(self):
        if not self.routes:
            return []
        pending = []
        for candidate in self.store.list(self.decision_kind):
            if candidate["state"] != "waiting":
                continue
            with self.trade._catalog_transaction():
                row = self.store.get(self.decision_kind, candidate["event_id"])
                if row["state"] != "waiting":
                    continue
                demand, filters, reason = self._current(row)
                if reason:
                    self._finish(row, "unknown", reason)
                    continue
                due = row["occurred_at"] + self._settings(route_key(row))["purchase_wait_minutes"] * 60
                if due > self.trade.clock():
                    pending.append(due)
                    continue
                facts = {"filters": filters, "quantity": self._remaining(demand),
                         "condition_version": demand["condition_version"], "due_at": due}
                reply = self._reply(row, filters, facts["quantity"])
                if reply:
                    self._finish(row, "skipped", "verified_native_reply", reply=reply, **facts)
                else:
                    state, reason, matches = self._lookup(row, filters, facts["quantity"])
                    if self.test_inventory and state in ("matched", "empty"):
                        if preview := self._purchase_preview(row, state):
                            facts["reply_preview"] = preview
                            if self.trade.test_purchase_quotes.configured:
                                facts["test_quote_gate"] = self.trade.test_purchase_quotes.decision_gate(row, due)
                        else:
                            state, reason, matches = "unknown", "purchase_source_unverified", []
                    elif "activation_id" in row and state in ("matched", "empty"):
                        preview = self._purchase_preview(row, state)
                        if preview is not None:
                            facts["first_reply_gate"] = {**self.trade.group_replies.decision_gate(row),
                                "text": preview["text"], "reply_text": preview["reply_text"],
                                "reply_plan": preview["reply_plan"]}
                    self._finish(row, state, reason, matches=matches, **facts)
        return pending

    def before_send(self, event_id):
        """Read accepted replies again; this is a gate, not dispatch or delivery proof."""
        with self.trade._catalog_transaction():
            verdict = self._review_before_send(event_id)
            if verdict["allowed"]:
                row = verdict["record"]
                verdict["allowed"] = self.trade.group_demand_reply_current(_coordinates(row), event_id)
            return verdict

    def _review_before_send(self, event_id):
        with self.trade._catalog_transaction():
            row = self.store.get(self.decision_kind, event_id)
            if not row:
                return {"allowed": False, "state": "unknown", "reason": "purchase_not_recorded"}
            if row["reason"] == "purchase_source_unverified":
                return {"allowed": False, "state": "unknown", "reason": row["reason"]}
            demand, filters, reason = self._current(row)
            if reason:
                return {"allowed": False, "state": "unknown", "reason": reason}
            remaining = self._remaining(demand)
            if row["state"] != "skipped" and (reply := self._reply(row, filters, remaining)):
                row = self._finish(row, "skipped", "verified_native_reply", reply=reply, lookup_state=row["state"],
                                   lookup_decided_at=row.get("decided_at"), reply_filters=filters,
                                   reply_quantity=remaining)
            if row["state"] in ("matched", "empty") and (row.get("condition_version") != demand["condition_version"]
                    or row.get("filters") != filters or row.get("quantity") != remaining):
                return {"allowed": False, "state": "unknown", "reason": "purchase_conditions_changed"}
            window = self.automatic_window(_coordinates(row), "purchase_lookup")
            return {"allowed": row["state"] in ("matched", "empty") and window["allowed"],
                    "state": row["state"], "reason": row["reason"], "record": row, "window": window}
