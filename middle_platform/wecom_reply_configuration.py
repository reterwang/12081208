"""Resolve scoped, versioned reply plans without scheduling channel work."""
from __future__ import annotations

import time
from uuid import uuid4

from .store import TradeConflict
from .wecom_group_whitelist import ROUTE_FIELDS, _route_valid, route_key


SCENARIO = "publication_link_missing"
FIELDS = ("quote_enabled", "mention_enabled", "quote_text", "mention_text")
DEFAULT_VALUES = {
    "quote_enabled": True,
    "mention_enabled": True,
    "quote_text": "老板，这条商品帖不满足我们的要求，请重新发送。",
    "mention_text": "请查看上面的回复。",
}
MAX_TEXT_LENGTH = 2000
SAVE_FIELDS = frozenset({"scenario", "route", "values", "modes", "expected_version", "expected_global_version"})


def require_reply_configuration_actor(operator, *, editing=False):
    roles = {"admin", "reply_admin"} if editing else {"admin", "operator", "reply_admin"}
    if (not isinstance(operator, dict) or not isinstance(operator.get("id"), str)
            or not operator["id"].strip() or len(operator["id"]) > 200
            or any(not character.isprintable() for character in operator["id"])
            or operator.get("role") not in roles):
        raise PermissionError("当前角色无权修改群回复配置" if editing else "当前角色无权查看群回复配置")
    return operator["id"]


def reply_configuration_shell(operator, mode):
    require_reply_configuration_actor(operator)
    if operator["role"] != "reply_admin":
        raise PermissionError("此入口仅提供文案配置视图")
    collections = ("demands", "publications", "issues", "actions", "batches", "results", "messages", "products",
                   "evidence", "notifications", "controls", "runs", "scenarios", "notification_delivery")
    return {"mode": mode, "synthetic": True if mode == "simulation" else None, "operator": dict(operator), "now": time.time(),
            "reply_configuration_only": True, "connection": {"mode": mode}, "readiness": {},
            "directory": {"accounts": [], "groups": [], "merchants": []},
            "policies": {"values": {}, "version": None, "history": []},
            **{collection: [] for collection in collections}}


def _values(values):
    if not isinstance(values, dict) or set(values) != set(FIELDS):
        raise ValueError("S03 需要两个开关和两份正文")
    for field in FIELDS[:2]:
        if type(values[field]) is not bool:
            raise ValueError(f"S03 {field} 必须是开关")
    for field in FIELDS[2:]:
        text = values[field]
        if (not isinstance(text, str) or len(text) > MAX_TEXT_LENGTH
                or any(not character.isprintable() and character not in "\r\n\t" for character in text)):
            raise ValueError(f"S03 {field} 正文需要不超过 {MAX_TEXT_LENGTH} 字的可显示文字")
    return dict(values)


def _errors(values):
    errors = []
    for name in ("quote", "mention"):
        if not values[name + "_enabled"]:
            continue
        field, text = name + "_text", values[name + "_text"]
        if not text.strip():
            errors.append({"field": field, "reason": "enabled_text_empty"})
        elif "{" in text or "}" in text:
            errors.append({"field": field, "reason": "placeholder_not_available"})
    return errors


class WeComReplyConfiguration:
    kind = "wecom_reply_configuration"

    def __init__(self, service):
        self.service, self.store = service, service.store

    @property
    def routes(self):
        routes = dict(self.service.group_rules.routes)
        if not self.service.group_whitelist.managed:
            settings = self.service.settings
            route = {"scope": settings.scope, "account_id": settings.posting_account_id,
                     "binding_id": settings.posting_binding_id, "group_id": settings.posting_group_id}
            if _route_valid(route, self.store.scope):
                routes.setdefault(route_key(route), route)
        return routes

    @staticmethod
    def _scenario(scenario):
        if scenario != SCENARIO:
            raise ValueError("当前仅支持 S03 商品帖缺合规链接的回复配置")

    def _authorize(self, route):
        if not _route_valid(route, self.store.scope) or self.routes.get(route_key(route)) != route:
            raise PermissionError("群回复配置需要完整的已授权路由")
        return route_key(route)

    @staticmethod
    def _key(route):
        return SCENARIO + ":" + (route_key(route) if route is not None else "global")

    def _global(self):
        row = self.store.get(self.kind, self._key(None))
        return {"values": dict(row["values"] if row else DEFAULT_VALUES), "version": row["_version"] if row else 0}

    def _group(self, route, global_settings):
        row = self.store.get(self.kind, self._key(route))
        return {"route": dict(route), "values": dict(row["values"] if row else global_settings["values"]),
                "modes": dict(row["modes"] if row else {field: "inherit" for field in FIELDS}),
                "version": row["_version"] if row else 0}

    @staticmethod
    def _resolve(global_settings, group=None):
        values = global_settings["values"]
        sources = {field: "global_default" for field in FIELDS}
        if group is not None:
            sources = {field: "group_override" if group["modes"][field] == "override" else "global_default"
                       for field in FIELDS}
            values = {field: group["values"][field] if sources[field] == "group_override" else values[field]
                      for field in FIELDS}
        errors = _errors(_values(values))
        return {"scenario": SCENARIO, **values, "valid": not errors,
                "reason": "" if not errors else errors[0]["field"] + ":" + errors[0]["reason"], "errors": errors,
                "config_versions": {"global": global_settings["version"], "group": group["version"] if group else 0},
                "sources": sources}

    def plan(self, route, scenario=SCENARIO):
        self._scenario(scenario)
        with self.store.transaction():
            self._authorize(route)
            global_settings = self._global()
            return self._resolve(global_settings, self._group(route, global_settings))

    def snapshot(self):
        with self.store.transaction():
            global_settings = self._global()
            routes = []
            for route in self.routes.values():
                self._authorize(route)
                group = self._group(route, global_settings)
                routes.append({**group, "effective": self._resolve(global_settings, group)})
            return {"scenario": SCENARIO, "text_limit": MAX_TEXT_LENGTH,
                    "global": {**global_settings, "modes": {}, "effective": self._resolve(global_settings)},
                    "routes": routes}

    def _draft(self, payload):
        if not isinstance(payload, dict) or set(payload) != SAVE_FIELDS:
            raise ValueError("群回复配置需要完整的场景、范围、配置及版本")
        self._scenario(payload["scenario"])
        route, values, modes = payload["route"], _values(payload["values"]), payload["modes"]
        if route is not None:
            self._authorize(route)
        if (not isinstance(modes, dict) or (route is None and modes != {})
                or route is not None and (set(modes) != set(FIELDS)
                    or any(mode not in ("inherit", "override") for mode in modes.values()))):
            raise ValueError("请逐项选择沿用全局或本群单独设置")
        global_settings = self._global()
        current = self._group(route, global_settings) if route is not None else global_settings
        if (type(payload["expected_version"]) is not int or payload["expected_version"] != current["version"]
                or type(payload["expected_global_version"]) is not int
                or payload["expected_global_version"] != global_settings["version"]):
            raise TradeConflict("群回复配置或通用文案已更新，本次草稿未保存，请载入最新配置")
        candidate = {"values": values, "version": current["version"], "modes": dict(modes)}
        if route is not None:
            candidate["route"] = dict(route)
            effective = self._resolve(global_settings, candidate)
        else:
            effective = self._resolve(candidate)
            for group_route in self.routes.values():
                if not effective["valid"]:
                    break
                group = self._group(group_route, global_settings)
                resolved = self._resolve(candidate, group)
                if not resolved["valid"]:
                    effective = {**effective, "valid": False, "reason": resolved["reason"],
                                 "errors": [*effective["errors"], *({**error, "route": dict(group_route)}
                                            for error in resolved["errors"])]}
        return current, candidate, effective

    def preview(self, payload):
        with self.store.transaction():
            return self._draft(payload)[2]

    def save(self, payload, actor):
        with self.store.transaction():
            before, candidate, effective = self._draft(payload)
            if not effective["valid"]:
                error = effective["errors"][0]
                group = error.get("route", {}).get("group_id", "当前范围")
                detail = "已开启段正文不能为空" if error["reason"] == "enabled_text_empty" else "当前固定文案尚不支持占位符"
                raise ValueError(f"S03 {group} {error['field']}：{detail}")
            route = payload["route"]
            changed = before["values"] != candidate["values"] or before.get("modes", {}) != candidate["modes"]
            if changed:
                key = self._key(route)
                saved = self.store.put(self.kind, key, {"scenario": SCENARIO, "route": route,
                    "values": candidate["values"], "modes": candidate["modes"], "operator": actor},
                    expected_version=before["version"])
                self.store.audit("reply-configuration:" + uuid4().hex, "wecom_reply_configuration_changed",
                    route["group_id"] if route is not None else "", key, "authenticated_operator",
                    {"operator": actor, "before": before, "after": saved})
            return self.snapshot()
