"""Resolve scoped, versioned reply plans without scheduling channel work."""
from __future__ import annotations

import time
from uuid import uuid4

from .store import TradeConflict
from .wecom_group_whitelist import ROUTE_FIELDS, _route_valid, route_key
from .wecom_inventory_reply import has_unverified_inventory_claim
from .wecom_reply_template import MAX_TEXT_LENGTH, printable, render_segments, system_fields, valid_variable_name


SCENARIO = "publication_link_missing"
PROMOTION_SCENARIO = "publication_unrelated_promotion"
ADVERTISEMENT_SCENARIO = "independent_advertisement"
PUBLICATION_SCENARIOS = (SCENARIO, PROMOTION_SCENARIO)
POSTING_CORRECTION_SCENARIOS = (*PUBLICATION_SCENARIOS, ADVERTISEMENT_SCENARIO)
PURCHASE_SCENARIOS = {"matched": "purchase_first_matched", "empty": "purchase_first_empty"}
NEW_SELLER_SCENARIO = "new_seller_exposure"
ARRIVAL_SCENARIO = "purchase_arrival"
FOLLOWUP_SCENARIO = "purchase_followup"
SCENARIO_LABELS = {SCENARIO: "商品帖缺合规链接", PROMOTION_SCENARIO: "商品帖夹带无关引流",
                   ADVERTISEMENT_SCENARIO: "独立广告或引流",
                   NEW_SELLER_SCENARIO: "新卖家曝光",
                   ARRIVAL_SCENARIO: "到货提醒",
                   FOLLOWUP_SCENARIO: "求购后续跟进",
                   PURCHASE_SCENARIOS["matched"]: "求购首查有货",
                   PURCHASE_SCENARIOS["empty"]: "求购首查无货"}
PURCHASE_BRANCHES = {scenario: branch for branch, scenario in PURCHASE_SCENARIOS.items()}
LEGACY_BRANCHES = {**PURCHASE_BRANCHES, NEW_SELLER_SCENARIO: "new_seller"}
LEGACY_RESULT_FIELDS = ("group_result", "other_result")
FIELDS = ("quote_enabled", "mention_enabled", "quote_text", "mention_text")
DEFAULT_VALUES = {
    "quote_enabled": True,
    "mention_enabled": True,
    "quote_text": "老板，这条商品帖不满足我们的要求，请重新发送。",
    "mention_text": "请查看上面的回复。",
}
ADVERTISEMENT_DEFAULTS = {"quote_enabled": False, "mention_enabled": False,
                          "quote_text": "本群禁止发布无关广告或引流，请勿再发此类消息。",
                          "mention_text": "请遵守本群禁止无关广告和引流的规则。"}
VARIABLE_LIMIT = 64
NO_PURCHASE_SOURCE = object()
SAVE_FIELDS = frozenset({"scenario", "route", "values", "modes", "expected_version", "expected_global_version"})
ERROR_LABELS = {"enabled_text_empty": "已开启段正文不能为空", "invalid_placeholder": "占位符语法无效",
                "unknown_variable": "未知变量", "variable_missing": "变量缺值",
                "invalid_rendered_characters": "含不可用字符", "rendered_text_too_long": "渲染正文超过 2000 字",
                "unverified_inventory_claim": "首查正文不能添加未经核实的数字、链接或可售承诺"}


class UnverifiedInventoryClaim(ValueError):
    reason = "unverified_inventory_claim"

    def __init__(self, scenario, field):
        self.scenario, self.field = scenario, field
        super().__init__(f"{scenario} {field}：{ERROR_LABELS[self.reason]}")

    def response(self):
        return {"error": str(self), "scenario": self.scenario, "field": self.field, "reason": self.reason}

    @classmethod
    def from_response(cls, payload):
        if isinstance(payload, dict) and payload.get("reason") == cls.reason:
            scenario, field = payload.get("scenario"), payload.get("field")
            if isinstance(scenario, str) and scenario in PURCHASE_BRANCHES and field in FIELDS[2:]:
                return cls(scenario, field)
        return None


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


def _changed(before, candidate):
    return (before["values"] != candidate["values"] or before.get("modes", {}) != candidate["modes"]
            or before["variables"] != candidate["variables"])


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
        if not isinstance(scenario, str) or scenario not in SCENARIO_LABELS:
            raise ValueError("未知群回复场景")

    def _authorize(self, route):
        if not _route_valid(route, self.store.scope) or self.routes.get(route_key(route)) != route:
            raise PermissionError("群回复配置需要完整的已授权路由")
        return route_key(route)

    @staticmethod
    def _key(route, scenario=SCENARIO):
        return scenario + ":" + (route_key(route) if route is not None else "global")

    def _global(self, scenario=SCENARIO):
        row = self.store.get(self.kind, self._key(None, scenario))
        branch = LEGACY_BRANCHES.get(scenario)
        legacy = self.service.group_rules._reply_defaults() if branch and not row else None
        values = row["values"] if row else DEFAULT_VALUES if not branch else {
            "quote_enabled": True, "mention_enabled": False, "quote_text": legacy[branch],
            "mention_text": DEFAULT_VALUES["mention_text"]}
        if not row and scenario == ADVERTISEMENT_SCENARIO:
            values = ADVERTISEMENT_DEFAULTS
        if not row and scenario == FOLLOWUP_SCENARIO:
            values = {**DEFAULT_VALUES, "quote_enabled": False, "mention_enabled": False,
                      "quote_text": "此前推荐的货源有变动，请核对最新报价或可推荐数量。"}
        if not row and scenario == ARRIVAL_SCENARIO:
            from .wecom_group_rules import SETTINGS

            values = {**DEFAULT_VALUES, "quote_enabled": False, "mention_enabled": False,
                      "quote_text": SETTINGS["matched_text"]}
        return {"values": dict(values), "variables": row.get("variables", {}) if row else {},
                "version": row["_version"] if row else -legacy["_version"] if legacy else 0,
                **({"legacy": True} if legacy or scenario == PROMOTION_SCENARIO and not row else {})}

    def _group(self, route, global_settings, scenario=SCENARIO):
        row = self.store.get(self.kind, self._key(route, scenario))
        if not row and scenario == ARRIVAL_SCENARIO:
            from .wecom_group_rules import SETTINGS

            rules = self.service.group_rules
            legacy = self.store.get(rules.settings_kind, route_key(route))
            copy = (legacy or {}).get("settings", {}).get("matched_text")
            if copy is not None:
                default_mode = "override" if copy != SETTINGS["matched_text"] else "inherit"
                override = legacy.get("reply_modes", {}).get("matched", default_mode) == "override"
                return {"route": dict(route), "values": {**global_settings["values"], "quote_text": copy},
                        "modes": {field: "override" if override and field == "quote_text" else "inherit" for field in FIELDS},
                        "variables": {}, "legacy_fields": ["quote_text"] if override else [], "version": -legacy["_version"]}
        if not row and scenario in LEGACY_BRANCHES:
            rules = self.service.group_rules
            if rules.routes.get(route_key(route)) == route:
                branch = LEGACY_BRANCHES[scenario]
                legacy = rules.effective_reply_text(route, branch)
                settings = self.store.get(rules.settings_kind, route_key(route)) or {}
                legacy_mention = (settings.get("settings", {}).get("purchase_reply_mention")
                                  if scenario in PURCHASE_BRANCHES else None)
                overrides = {"mention_enabled": legacy_mention} if type(legacy_mention) is bool else {}
                if legacy["mode"] == "override":
                    overrides["quote_text"] = legacy["text"]
                values = {**global_settings["values"], **overrides}
                if legacy["saved_text"] is not None:
                    values["quote_text"] = legacy["saved_text"]
                return {"route": dict(route), "values": values, "variables": {},
                        "modes": {field: "override" if field in overrides else "inherit" for field in FIELDS},
                        "legacy_fields": list(overrides), "version": -legacy["group_version"]}
        return {"route": dict(route), "values": dict(row["values"] if row else global_settings["values"]),
                "modes": dict(row["modes"] if row else {field: "inherit" for field in FIELDS}),
                "variables": row.get("variables", {}) if row else {},
                "version": row["_version"] if row else 0}

    @staticmethod
    def _resolve(global_settings, group=None, *, scenario=SCENARIO, context_reader=None):
        values = global_settings["values"]
        sources = {field: "global_default" for field in FIELDS}
        if group is not None:
            sources = {field: "group_override" if group["modes"][field] == "override" else "global_default"
                       for field in FIELDS}
            values = {field: group["values"][field] if sources[field] == "group_override" else values[field]
                      for field in FIELDS}
        if global_settings.get("legacy"):
            sources = {field: "legacy_global" if source == "global_default" else source for field, source in sources.items()}
        if group:
            for field in group.get("legacy_fields", []):
                sources[field] = "legacy_group"
        variables = _effective_variables(global_settings, group)
        compatibility = LEGACY_RESULT_FIELDS if scenario in PURCHASE_BRANCHES else ()
        rendered, errors, pending, used = render_segments(scenario, _values(values), variables, context_reader,
            compatibility_fields=compatibility, empty_compatibility_fields=("other_result",) if compatibility else (),
            operator_text_rejected=has_unverified_inventory_claim if compatibility else None)
        return {"scenario": scenario, **rendered, "valid": not errors, "pending": pending, "variables": used,
                "reason": "" if not errors else ":".join(errors[0][key] for key in ("field", "reason", "variable")
                                                       if key in errors[0]), "errors": errors,
                "config_versions": {"global": global_settings["version"], "group": group["version"] if group else 0},
                "sources": sources}

    def plan(self, route, scenario=SCENARIO, *, event=None, purchase_event=NO_PURCHASE_SOURCE, roster_version=None,
             verified_result=None, draft=None):
        self._scenario(scenario)
        with self.store.transaction():
            self._authorize(route)
            global_settings = self._global(scenario)
            context_reader = None if event is None and purchase_event is NO_PURCHASE_SOURCE else lambda fields: self._context(
                scenario, route, event, fields, purchase_event=None if purchase_event is NO_PURCHASE_SOURCE else purchase_event,
                roster_version=roster_version, verified_result=verified_result)
            return self._resolve(global_settings, draft or self._group(route, global_settings, scenario),
                                 scenario=scenario, context_reader=context_reader)

    def _context(self, scenario, route, event, fields, *, purchase_event=None, roster_version=None, verified_result=None):
        if scenario in POSTING_CORRECTION_SCENARIOS:
            return self.service.posting.reply_context(route, event, fields, roster_version=roster_version,
                                                      scenario=scenario)
        rules = self.service.group_rules
        if not event or not rules._accepted(event):
            return {}
        if scenario == ARRIVAL_SCENARIO:
            seller_fields = fields - {"商户名称"}
            values = self.service.posting.reply_context(route, event, seller_fields)
            if ("商户名称" in fields and purchase_event and rules._accepted(purchase_event)
                    and all(purchase_event.get(field) == route[field] for field in ROUTE_FIELDS)):
                values.update(self.service.posting.reply_context(route, purchase_event, {"商户名称"}))
            return values
        values = self.service.posting.reply_context(route, event, fields)
        if "原消息内容" in fields:
            values["原消息内容"] = {"value": event["content"].get("text"), "source": "quoted_source_event"}
        if verified_result is not None:
            values["group_result"] = {"value": verified_result, "source": "verified_inventory_result"}
        return values

    def _snapshot(self, scenario):
        global_settings = self._global(scenario)
        routes = []
        for route in self.routes.values():
            self._authorize(route)
            group = self._group(route, global_settings, scenario)
            routes.append({**group, "effective": self._resolve(global_settings, group, scenario=scenario),
                           "effective_variables": _effective_variables(global_settings, group)})
        return {"scenario": scenario, "text_limit": MAX_TEXT_LENGTH, "system_fields": system_fields(scenario),
                "global": {**global_settings, "modes": {}, "effective": self._resolve(global_settings, scenario=scenario),
                           "effective_variables": _effective_variables(global_settings, None)}, "routes": routes}

    def snapshot(self, scenario=SCENARIO):
        with self.store.transaction():
            scenarios = {name: self._snapshot(name) for name in SCENARIO_LABELS}
            return {**scenarios[scenario], "scenarios": scenarios}

    def _draft(self, payload):
        if not isinstance(payload, dict) or set(payload) - {"variables"} != SAVE_FIELDS:
            raise ValueError("群回复配置需要完整的场景、范围、配置及版本")
        scenario = payload["scenario"]
        self._scenario(scenario)
        route, values, modes = payload["route"], _values(payload["values"]), payload["modes"]
        if route is not None:
            self._authorize(route)
        if (not isinstance(modes, dict) or (route is None and modes != {})
                or route is not None and (set(modes) != set(FIELDS)
                    or any(mode not in ("inherit", "override") for mode in modes.values()))):
            raise ValueError("请逐项选择沿用全局或本群单独设置")
        global_settings = self._global(scenario)
        current = self._group(route, global_settings, scenario) if route is not None else global_settings
        if (type(payload["expected_version"]) is not int or payload["expected_version"] != current["version"]
                or type(payload["expected_global_version"]) is not int
                or payload["expected_global_version"] != global_settings["version"]):
            raise TradeConflict("群回复配置或通用文案已更新，本次草稿未保存，请载入最新配置")
        variables = _variables(payload.get("variables", current["variables"]), group=route is not None)
        if scenario in PURCHASE_BRANCHES and variables.keys() & set(LEGACY_RESULT_FIELDS):
            raise ValueError("文字变量名称与兼容库存结果字段冲突")
        candidate = {"values": values, "version": current["version"], "modes": dict(modes), "variables": variables}
        if not _changed(current, candidate):
            candidate.update({field: current[field] for field in ("legacy", "legacy_fields") if field in current})
        if route is not None:
            candidate["route"] = dict(route)
            effective = self._resolve(global_settings, candidate, scenario=scenario)
        else:
            effective = self._resolve(candidate, scenario=scenario)
            for group_route in self.routes.values():
                if not effective["valid"]:
                    break
                group = self._group(group_route, candidate, scenario)
                resolved = self._resolve(candidate, group, scenario=scenario)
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
            before, candidate, effective = self._draft(draft)
            route = draft["route"]
            scenario = draft["scenario"]
            if route is None or not isinstance(event_id, str) or not event_id or len(event_id) > 128:
                raise ValueError("原消息预览需要选择一个群并填写有效事件 ID")
            if scenario == ARRIVAL_SCENARIO:
                consumer = self.service.group_arrival_push
                transition = self.store.get("wecom_group_arrival_transition", event_id)
                if not transition or transition["route"] != route or not (sources := consumer.sources(transition)):
                    raise ValueError("在所选群内未找到可核验的到货转变")
                seller_event, purchase_event = sources
                if effective["valid"]:
                    effective = self.plan(route, scenario, event=seller_event, purchase_event=purchase_event, draft=candidate)
                return {**effective, "preview_target": {"message_id": seller_event["message_id"],
                    "sender_id": seller_event["sender_id"]}, "preview_mention_target": {
                    "message_id": purchase_event["message_id"], "sender_id": purchase_event["sender_id"]}}
            correction = scenario in POSTING_CORRECTION_SCENARIOS
            seller = scenario == NEW_SELLER_SCENARIO
            if seller:
                record = self.service.group_product_posts.get(event_id)
                applicable = record is not None
            else:
                record = self.store.get("posting_record" if correction else self.service.group_rules.decision_kind, event_id)
                applicable = record and (scenario in ({record["reason"]} | {hit["reason"] for hit in record.get("violations", ())})
                                         if correction else record["state"] in {"matched", "empty"} if scenario == FOLLOWUP_SCENARIO
                                         else record["state"] == PURCHASE_BRANCHES[scenario])
            source = self.store.event_record(event_id)
            event = source["payload"] if source and source["result"].get("accepted") is True else None
            if (not applicable or not event or (seller and record["sender_id"] != event["sender_id"])
                    or any(event.get(field) != route[field] for field in ROUTE_FIELDS)
                    or not self.service.wecom_source_current(event)):
                raise ValueError("在所选群内未找到符合场景的可预览原消息")
            if effective["valid"]:
                if scenario in PURCHASE_BRANCHES:
                    effective = self.service.group_rules._purchase_preview(record, record["state"],
                        draft=candidate if _changed(before, candidate) else None)
                    if not effective:
                        raise ValueError("首查原消息或查货结果已不可核实")
                    effective = effective["reply_plan"]
                else:
                    effective = self._resolve(self._global(scenario), candidate, scenario=scenario,
                        context_reader=lambda fields: self._context(scenario, route, event, fields))
            return {**effective, "preview_target": {"message_id": event["message_id"], "sender_id": event["sender_id"]}}

    def save(self, payload, actor):
        with self.store.transaction():
            before, candidate, effective = self._draft(payload)
            scenario = payload["scenario"]
            if not effective["valid"]:
                error = effective["errors"][0]
                if error["reason"] == UnverifiedInventoryClaim.reason:
                    raise UnverifiedInventoryClaim(scenario, error["field"])
                group = error.get("route", {}).get("group_id", "当前范围")
                detail = ERROR_LABELS[error["reason"]]
                if "variable" in error:
                    detail += f"：{error['variable']}"
                raise ValueError(f"{scenario if scenario != SCENARIO else 'S03'} {group} {error['field']}：{detail}")
            route = payload["route"]
            if _changed(before, candidate):
                key = self._key(route, scenario)
                saved = self.store.put(self.kind, key, {"scenario": scenario, "route": route,
                    "values": candidate["values"], "modes": candidate["modes"],
                    "variables": candidate["variables"], "operator": actor},
                    expected_version=max(0, before["version"]))
                self.store.audit("reply-configuration:" + uuid4().hex, "wecom_reply_configuration_changed",
                    route["group_id"] if route is not None else "", key, "authenticated_operator",
                    {"operator": actor, "before": before, "after": saved})
            return self.snapshot(scenario)
