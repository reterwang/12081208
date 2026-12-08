"""Resolve scoped, versioned reply plans without scheduling channel work."""
from __future__ import annotations

import time
from uuid import uuid4

from .store import TradeConflict
from .wecom_group_whitelist import ROUTE_FIELDS, _route_valid, route_key
from .wecom_reply_template import MAX_TEXT_LENGTH, printable, render_segments, system_fields, valid_variable_name


SCENARIO = "publication_link_missing"
FIELDS = ("quote_enabled", "mention_enabled", "quote_text", "mention_text")
DEFAULT_VALUES = {
    "quote_enabled": True,
    "mention_enabled": True,
    "quote_text": "老板，这条商品帖不满足我们的要求，请重新发送。",
    "mention_text": "请查看上面的回复。",
}
VARIABLE_LIMIT = 64
SAVE_FIELDS = frozenset({"scenario", "route", "values", "modes", "expected_version", "expected_global_version"})
ERROR_LABELS = {"enabled_text_empty": "已开启段正文不能为空", "invalid_placeholder": "占位符语法无效",
                "unknown_variable": "未知变量", "variable_missing": "变量缺值",
                "invalid_rendered_characters": "含不可用字符", "rendered_text_too_long": "渲染正文超过 2000 字"}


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
        if not isinstance(text, str) or len(text) > MAX_TEXT_LENGTH or not printable(text):
            raise ValueError(f"S03 {field} 正文需要不超过 {MAX_TEXT_LENGTH} 字的可显示文字")
    return dict(values)


def _variables(variables, *, group):
    if not isinstance(variables, dict) or len(variables) > VARIABLE_LIMIT:
        raise ValueError(f"S03 文字变量最多 {VARIABLE_LIMIT} 项")
    result = {}
    for name, item in variables.items():
        if not valid_variable_name(name):
            raise ValueError(f"S03 文字变量名称无效或与系统字段冲突：{name!r}")
        if group and (not isinstance(item, dict) or item.keys() != {"mode", "value"}
                      or item["mode"] not in ("inherit", "override")):
            raise ValueError(f"S03 文字变量 {name} 需要本群来源和备用值")
        value = item["value"] if group else item
        if not isinstance(value, str) or len(value) > MAX_TEXT_LENGTH or not printable(value):
            raise ValueError(f"S03 文字变量 {name} 需要不超过 {MAX_TEXT_LENGTH} 字的可显示文字")
        result[name] = dict(item) if group else item
    return result


def _effective_variables(global_settings, group):
    defaults = _variables(global_settings.get("variables", {}), group=False)
    overrides = _variables(group.get("variables", {}) if group else {}, group=True)
    return {name: ({"value": overrides[name]["value"], "source": "group_override"}
                   if name in overrides and overrides[name]["mode"] == "override"
                   else {"value": defaults.get(name), "source": "global_default" if name in defaults else "missing"})
            for name in sorted(defaults.keys() | overrides.keys())}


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
        return {"values": dict(row["values"] if row else DEFAULT_VALUES),
                "variables": row.get("variables", {}) if row else {}, "version": row["_version"] if row else 0}

    def _group(self, route, global_settings):
        row = self.store.get(self.kind, self._key(route))
        return {"route": dict(route), "values": dict(row["values"] if row else global_settings["values"]),
                "modes": dict(row["modes"] if row else {field: "inherit" for field in FIELDS}),
                "variables": row.get("variables", {}) if row else {},
                "version": row["_version"] if row else 0}

    @staticmethod
    def _resolve(global_settings, group=None, *, context_reader=None):
        values = global_settings["values"]
        sources = {field: "global_default" for field in FIELDS}
        if group is not None:
            sources = {field: "group_override" if group["modes"][field] == "override" else "global_default"
                       for field in FIELDS}
            values = {field: group["values"][field] if sources[field] == "group_override" else values[field]
                      for field in FIELDS}
        variables = _effective_variables(global_settings, group)
        rendered, errors, pending, used = render_segments(SCENARIO, _values(values), variables, context_reader)
        return {"scenario": SCENARIO, **rendered, "valid": not errors, "pending": pending, "variables": used,
                "reason": "" if not errors else ":".join(errors[0][key] for key in ("field", "reason", "variable")
                                                       if key in errors[0]), "errors": errors,
                "config_versions": {"global": global_settings["version"], "group": group["version"] if group else 0},
                "sources": sources}

    def plan(self, route, scenario=SCENARIO, *, event=None, roster_version=None):
        self._scenario(scenario)
        with self.store.transaction():
            self._authorize(route)
            global_settings = self._global()
            context_reader = None if event is None else lambda fields: self.service.posting.reply_context(
                route, event, fields, roster_version=roster_version)
            return self._resolve(global_settings, self._group(route, global_settings), context_reader=context_reader)

    def snapshot(self):
        with self.store.transaction():
            global_settings = self._global()
            routes = []
            for route in self.routes.values():
                self._authorize(route)
                group = self._group(route, global_settings)
                routes.append({**group, "effective": self._resolve(global_settings, group),
                               "effective_variables": _effective_variables(global_settings, group)})
            return {"scenario": SCENARIO, "text_limit": MAX_TEXT_LENGTH, "system_fields": system_fields(SCENARIO),
                    "global": {**global_settings, "modes": {}, "effective": self._resolve(global_settings),
                               "effective_variables": _effective_variables(global_settings, None)},
                    "routes": routes}

    def _draft(self, payload):
        if not isinstance(payload, dict) or set(payload) - {"variables"} != SAVE_FIELDS:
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
        variables = _variables(payload.get("variables", current["variables"]), group=route is not None)
        candidate = {"values": values, "version": current["version"], "modes": dict(modes), "variables": variables}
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

    def preview(self, payload, *, allow_event=False):
        with self.store.transaction():
            if not isinstance(payload, dict) or "preview_event_id" not in payload:
                return self._draft(payload)[2]
            if not allow_event:
                raise PermissionError("当前角色无权读取原消息进行预览")
            event_id = payload["preview_event_id"]
            draft = {key: value for key, value in payload.items() if key != "preview_event_id"}
            _before, candidate, effective = self._draft(draft)
            route = draft["route"]
            if route is None or not isinstance(event_id, str) or not event_id or len(event_id) > 128:
                raise ValueError("S03 原消息预览需要选择一个群并填写有效事件 ID")
            record = self.store.get("posting_record", event_id)
            source = self.store.event_record(event_id)
            event = source["payload"] if source and source["result"].get("accepted") is True else None
            if (not record or record["reason"] != SCENARIO or not event
                    or any(event.get(field) != route[field] for field in ROUTE_FIELDS)
                    or not self.service.wecom_source_current(event)):
                raise ValueError("S03 在所选群内未找到可预览的违规原消息")
            if effective["valid"]:
                effective = self._resolve(self._global(), candidate,
                    context_reader=lambda fields: self.service.posting.reply_context(route, event, fields))
            return {**effective, "preview_target": {"message_id": event["message_id"], "sender_id": event["sender_id"]}}

    def save(self, payload, actor):
        with self.store.transaction():
            before, candidate, effective = self._draft(payload)
            if not effective["valid"]:
                error = effective["errors"][0]
                group = error.get("route", {}).get("group_id", "当前范围")
                detail = ERROR_LABELS[error["reason"]]
                if "variable" in error:
                    detail += f"：{error['variable']}"
                raise ValueError(f"S03 {group} {error['field']}：{detail}")
            route = payload["route"]
            changed = (before["values"] != candidate["values"] or before.get("modes", {}) != candidate["modes"]
                       or before["variables"] != candidate["variables"])
            if changed:
                key = self._key(route)
                saved = self.store.put(self.kind, key, {"scenario": SCENARIO, "route": route,
                    "values": candidate["values"], "modes": candidate["modes"],
                    "variables": candidate["variables"], "operator": actor},
                    expected_version=before["version"])
                self.store.audit("reply-configuration:" + uuid4().hex, "wecom_reply_configuration_changed",
                    route["group_id"] if route is not None else "", key, "authenticated_operator",
                    {"operator": actor, "before": before, "after": saved})
            return self.snapshot()
