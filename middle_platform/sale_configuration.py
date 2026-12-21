"""Scoped sale announcement settings. Editing and enabling are separate operations."""
from __future__ import annotations

from uuid import uuid4

from .sale_copy import compose_sale
from .sale_metrics import sale_metrics
from .store import TradeConflict
from .wecom_group_whitelist import ROUTE_FIELD_SET, SALE_ACTIVATION, route_key


DEFAULTS = {
    "tracking_hours": 24, "freshness_minutes": 30,
    "group_interval_minutes": 5, "seller_interval_minutes": 30,
    "hourly_limit": 6, "daily_limit": 30, "fast_minutes": 10,
}
LEGACY_FIELDS = {"normal_enabled", "normal_every", "fast_enabled", "fast_every", "purchase_enabled",
                 "purchase_every", "restock_enabled", "restock_every", "prompt"}
SETTINGS = "sale_announcement_settings"
ACTIVATION = SALE_ACTIVATION


def _settings(values, defaults=DEFAULTS):
    """Project stored or validated legacy settings onto the current form without rewriting history."""
    settings = {key: values.get(key, defaults[key]) for key in DEFAULTS}
    settings["fast_minutes"] = min(settings["fast_minutes"], 10)
    return settings


def _validate(values):
    if not isinstance(values, dict) or values.keys() not in (DEFAULTS.keys(), DEFAULTS.keys() | LEGACY_FIELDS):
        raise ValueError("请提交完整的成交播报配置")
    for key, value in values.items():
        if key == "fast_minutes" and "prompt" not in values:
            if type(value) is not int or not 1 <= value <= 10:
                raise ValueError("“秒出”时间上限须为 1 至 10 分钟的整数")
        elif key == "prompt":
            if (not isinstance(value, str) or not value.strip() or len(value) > 2000
                    or any(not c.isprintable() and c not in "\n\r\t" for c in value)):
                raise ValueError("旧版成交播报配置无效")
        elif key.endswith("_enabled"):
            if type(value) is not bool:
                raise ValueError("旧版成交播报配置无效")
        elif type(value) is not int or not 1 <= value <= 100000:
            raise ValueError("时间和次数须为 1 至 100000 的整数")


def _resolve(values, modes, defaults):
    effective, sources = {}, {}
    for key in DEFAULTS:
        override = modes.get(key) == "override"
        effective[key] = values[key] if override else defaults[key]
        sources[key] = "group_override" if override else "global_default"
    return effective, sources


def _check_version(expected, version):
    if type(expected) is not int or expected != version:
        raise TradeConflict("成交播报配置已变更，请重新读取")


class SaleConfiguration:
    def __init__(self, trade):
        self.trade = trade
        self.store = trade.store

    def _authorize(self, route):
        if not isinstance(route, dict) or route.keys() != ROUTE_FIELD_SET:
            raise PermissionError("请选择已获准的群")
        key = route_key(route)
        if self._state()[1].get(key, {}).get("route") != route:
            raise PermissionError("当前群接入状态已变更")
        return key

    def _offline_activations(self):
        saved = self.store.get(ACTIVATION, "current") or {}
        routes = dict(saved.get("routes", {}))
        if saved.get("route"):
            routes[route_key(saved["route"])] = {field: saved[field]
                for field in ("route", "activation_id", "activated_at", "epoch_id")}
        return saved.get("_version", 0), routes

    def _state(self):
        if self.trade.group_whitelist.managed:
            return self.trade.group_whitelist.sale_state()
        version, activations = self._offline_activations()
        entries = {}
        for key, route in self.trade.group_rules.routes.items():
            activation = activations.get(key, {})
            enabled = activation.get("route") == route and not activation.get("epoch_id")
            entries[key] = {"route": route, "sale_announcement": enabled, **(activation if enabled else {})}
        return version, entries

    def active_routes(self):
        return [entry["route"] for entry in self._state()[1].values() if entry.get("activation_id")]

    def _entry(self, route=None, defaults=None):
        key = route_key(route) if route else "global"
        row = self.store.get(SETTINGS, key) or {}
        values = _settings(row.get("values", {}), defaults or DEFAULTS)
        modes = {field: row.get("modes", {}).get(field, "inherit") for field in DEFAULTS} if route else {}
        effective, sources = _resolve(values, modes, defaults or values)
        return {"route": route, "version": row.get("_version", 0), "values": values, "modes": modes,
                "effective": effective, "sources": sources}

    def effective(self, route):
        with self.store.transaction():
            activation = self._state()[1].get(route_key(route), {}) if route else {}
            if activation.get("route") != route or not activation.get("activation_id"):
                return {"enabled": False}
            entry = self._entry(route, self._entry()["values"])
            return {**entry["effective"], "enabled": True, "activation_id": activation["activation_id"],
                    "activated_at": activation["activated_at"]}

    def snapshot(self):
        with self.store.transaction():
            version, entries = self._state()
            defaults = self._entry()
            routes = []
            for key, entry in entries.items():
                route = entry["route"]
                window = self.trade.group_rules._settings(key)
                routes.append({**self._entry(route, defaults["values"]), "enabled": entry["sale_announcement"],
                               "name": entry.get("name") or route["group_id"], "work_start": window["work_start"],
                               "work_end": window["work_end"], "outbound": entry.get("outbound"),
                               "intake": entry.get("intake"), "activated_at": entry.get("activated_at")})
            return {"global": defaults, "routes": routes, "activation_version": version}

    def _draft(self, payload):
        if set(payload) != {"route", "values", "modes", "expected_version", "expected_global_version"}:
            raise ValueError("成交播报配置字段不完整")
        route, values, modes = payload["route"], payload["values"], payload["modes"]
        key = self._authorize(route) if route is not None else "global"
        _validate(values)
        if (not isinstance(modes, dict) or set(modes) != (set(values) if route else set())
                or any(value not in ("inherit", "override") for value in modes.values())):
            raise ValueError("请指定各项配置的生效来源")
        defaults = self._entry()
        current = self._entry(route, defaults["values"]) if route else defaults
        _check_version(payload["expected_global_version"], defaults["version"])
        _check_version(payload["expected_version"], current["version"])
        draft = {"values": _settings(values), "modes": {field: modes[field] for field in DEFAULTS} if route else {}}
        effective, _ = _resolve(draft["values"], draft["modes"], defaults["values"] if route else draft["values"])
        return key, current, draft, effective

    def save(self, payload, operator):
        with self.store.transaction():
            key, current, draft, _ = self._draft(payload)
            if any(current[field] != draft[field] for field in draft):
                row = self.store.put(SETTINGS, key, draft, expected_version=current["version"])
                self.store.audit("sale-settings:" + uuid4().hex, "sale_announcement_settings_changed",
                                 (payload["route"] or {}).get("group_id", ""), key, "authenticated_operator",
                                 {"operator": operator, "version": row["_version"], "before": {
                                     field: current[field] for field in draft}, "after": draft})
            return self.snapshot()

    def activate(self, payload, operator):
        if set(payload) != {"route", "enabled", "expected_version"} or type(payload["enabled"]) is not bool:
            raise ValueError("启停请求无效")
        route = payload["route"]
        if self.trade.group_whitelist.managed:
            self.trade.group_whitelist.activate_sale(route, payload["enabled"], payload["expected_version"], operator)
            return self.snapshot()
        with self.store.transaction():
            key = self._authorize(route)
            version, routes = self._offline_activations()
            _check_version(payload["expected_version"], version)
            current = routes.get(key, {})
            active = current.get("route") == route and not current.get("epoch_id")
            if payload["enabled"] == active:
                return self.snapshot()
            activation_id = uuid4().hex
            if payload["enabled"]:
                routes[key] = {"route": route, "activation_id": activation_id,
                               "activated_at": self.trade.clock(), "epoch_id": None}
            else:
                routes.pop(key, None)
            self.store.put(ACTIVATION, "current", {"routes": routes, "route": None, "activation_id": activation_id},
                           expected_version=version)
            self.store.audit("sale-activation:" + activation_id, "sale_announcement_activation_changed",
                             route["group_id"], key, "authenticated_operator", {"operator": operator, **payload})
            return self.snapshot()

    def preview(self, payload):
        with self.store.transaction():
            _, current, _, effective = self._draft(payload)
            route = current["route"]
            engine = self.trade.sale_announcements
            number = 1
            if route:
                number += sum(action["status"] == "submitted" for action in engine.snapshot(route)["actions"])
        title = "iPhone 15 Pro 256G"
        item = {"commodity_id": "preview", "commodity_title": title, "elapsed_seconds": 480,
                "text": title, "slot_index": 1, "slot_count": 1}
        single = compose_sale(self.trade, route, effective, [item], number)
        multi = compose_sale(self.trade, route, effective, [{**item, "slot_count": 2}], number)
        return {**single, "number": number, "quote": title + " 现货一台", "synthetic": True,
                "multi": {**multi, "quote": title + "\niPhone 14 128G"}}

    def records(self, payload):
        if set(payload) != {"route"}:
            raise ValueError("请选择一个群查看播报记录")
        with self.store.transaction():
            route = payload["route"]
            self._authorize(route)
            data = self.trade.sale_announcements.snapshot(route)
            data["metrics"] = sale_metrics(self.trade, route, data)
            return data
