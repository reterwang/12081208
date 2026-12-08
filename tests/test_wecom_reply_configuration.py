"""Offline configuration acceptance without business or channel execution."""
from copy import deepcopy

import pytest

from middle_platform.store import TradeConflict
from middle_platform.wecom_group_whitelist import WeComGroupWhitelist
from middle_platform.wecom_reply_configuration import (ADVERTISEMENT_SCENARIO, DEFAULT_VALUES, FIELDS, SCENARIO,
                                                        WeComReplyConfiguration)
from tests.test_group_posting_compliance import ACCOUNT, BINDING, GROUP, PostingHarness
from tests.test_workbench_wecom_group_rules import case, offline


@pytest.fixture
def configuration(case):
    return WeComReplyConfiguration(case.service)


def edit(configuration, route=None, *, values=None, modes=None, scenario=SCENARIO):
    snapshot = configuration.snapshot(scenario)
    current = next(item for item in snapshot["routes"] if item["route"] == route) if route else snapshot["global"]
    return {"scenario": scenario, "route": route, "values": {**current["values"], **(values or {})},
            "modes": {**current["modes"], **(modes or {})}, "expected_version": current["version"],
            "expected_global_version": snapshot["global"]["version"]}


def test_existing_reminder_defaults_are_read_without_migration_writes(configuration, case):
    actions, evidence = case.store.actions(), case.store.evidence()
    plan = configuration.plan(case.route)
    assert {field: plan[field] for field in FIELDS} == DEFAULT_VALUES
    assert plan["valid"] and plan["sources"] == {field: "global_default" for field in FIELDS}
    assert plan["config_versions"] == {"global": 0, "group": 0}
    assert case.store.list(configuration.kind) == []
    assert (case.store.actions(), case.store.evidence()) == (actions, evidence)
    assert not case.service.settings.posting_reminders_enabled


def test_advertisement_inheritance_and_versions_are_independent(configuration, case):
    scenario = ADVERTISEMENT_SCENARIO
    original = configuration.snapshot()
    advertisement = original["scenarios"][scenario]
    assert "违规类型" in advertisement["system_fields"]
    assert not advertisement["global"]["values"]["quote_enabled"] and not advertisement["global"]["values"]["mention_enabled"]
    assert "无关广告" in advertisement["global"]["values"]["quote_text"]
    assert not case.store.list(configuration.kind)
    stale = edit(configuration, case.route, scenario=scenario)
    global_draft = edit(configuration, scenario=scenario, values={"quote_enabled": True, "quote_text": "请勿引流 {规则}"})
    configuration.save({**global_draft, "variables": {"规则": "通用{普通文字}"}}, "editor")
    with pytest.raises(TradeConflict):
        configuration.save(stale, "editor")
    group_draft = edit(configuration, case.route, scenario=scenario, values={"mention_enabled": True, "mention_text": "本群提醒 {规则}"},
                       modes={"mention_enabled": "override", "mention_text": "override"})
    group_draft["variables"] = {"规则": {"mode": "override", "value": "本群@普通文字"}}
    preview = configuration.preview(group_draft)
    configuration.save(group_draft, "editor")
    plan = configuration.plan(case.route, scenario)
    assert plan == {**preview, "config_versions": {"global": 1, "group": 1}}
    assert plan["quote_text"] == "请勿引流 本群@普通文字" and plan["mention_text"] == "本群提醒 本群@普通文字"
    assert plan["sources"]["quote_enabled"] == "global_default" and plan["sources"]["mention_enabled"] == "group_override"
    other = configuration.plan(case.other, scenario)
    assert other["quote_text"] == "请勿引流 通用{普通文字}" and not other["mention_enabled"]
    with pytest.raises(TradeConflict):
        configuration.save(group_draft, "editor")
    restored = configuration.save(edit(configuration, case.route, scenario=scenario,
                                        modes={"mention_enabled": "inherit", "mention_text": "inherit"}), "editor")
    assert next(row for row in restored["routes"] if row["route"] == case.route)["values"]["mention_text"] == "本群提醒 {规则}"
    assert not configuration.plan(case.route, scenario)["mention_enabled"]
    assert {key: value for key, value in configuration.snapshot()["scenarios"].items() if key != scenario} == {
        key: value for key, value in original["scenarios"].items() if key != scenario}


def test_each_field_inherits_independently_and_retains_its_saved_override(configuration, case):
    group_values = {"quote_enabled": False, "mention_enabled": True,
                    "quote_text": "本群备用：请按第1条重新发布\nhttps://example.test/rules", "mention_text": "本群艾特正文"}
    modes = {field: "override" for field in FIELDS}
    configuration.save(edit(configuration, case.route, values=group_values, modes=modes), "editor")
    configuration.save(edit(configuration, values={"quote_text": "通用引用正文", "mention_text": "通用艾特正文"}), "editor")
    first, other = configuration.plan(case.route), configuration.plan(case.other)
    assert {field: first[field] for field in FIELDS} == group_values
    assert other["quote_text"] == "通用引用正文" and other["mention_text"] == "通用艾特正文"
    configuration.save(edit(configuration, case.route, modes={"quote_text": "inherit", "quote_enabled": "inherit"}), "editor")
    inherited = configuration.plan(case.route)
    assert inherited["quote_enabled"] and inherited["quote_text"] == "通用引用正文"
    assert inherited["mention_text"] == "本群艾特正文"
    saved = configuration.snapshot()["routes"][0]
    assert saved["values"] == group_values
    assert saved["effective"]["sources"]["quote_text"] == "global_default"
    configuration.save(edit(configuration, case.route, modes={"quote_text": "override", "quote_enabled": "override"}), "editor")
    assert {field: configuration.plan(case.route)[field] for field in FIELDS} == group_values


def test_group_and_global_versions_conflict_without_writing_or_scheduling(configuration, case):
    stale_group = edit(configuration, case.route)
    stale_global = edit(configuration)
    configuration.save(edit(configuration, values={"mention_text": "新的通用艾特文字"}), "first-editor")
    actions = deepcopy(case.store.actions())
    for payload in (stale_group, stale_global):
        with pytest.raises(TradeConflict):
            configuration.save(payload, "stale-editor")
    fresh = edit(configuration, case.route, values={"mention_text": "本群专用"}, modes={"mention_text": "override"})
    configuration.save(fresh, "second-editor")
    with pytest.raises(TradeConflict):
        configuration.save(fresh, "stale-editor")
    assert case.store.actions() == actions and not case.messenger.sends
    audits = [item for item in case.store.evidence() if item["name"] == "wecom_reply_configuration_changed"]
    assert len(audits) == 2 and {item["data"]["operator"] for item in audits} == {"first-editor", "second-editor"}


@pytest.mark.parametrize("quote_enabled,mention_enabled", [(True, True), (True, False), (False, True), (False, False)])
def test_unsaved_preview_and_saved_plan_share_the_resolver(configuration, case, quote_enabled, mention_enabled):
    payload = edit(configuration, case.route,
                   values={"quote_enabled": quote_enabled, "mention_enabled": mention_enabled,
                           "quote_text": "请按群规第1条补商品链接\nhttps://example.test", "mention_text": "老板，请重新发布。"},
                   modes={field: "override" for field in FIELDS})
    before = case.store.list(configuration.kind), case.store.actions(), case.store.evidence()
    preview = configuration.preview(payload)
    assert preview["valid"] and (preview["quote_enabled"], preview["mention_enabled"]) == (quote_enabled, mention_enabled)
    assert (case.store.list(configuration.kind), case.store.actions(), case.store.evidence()) == before
    configuration.save(payload, "editor")
    plan = configuration.plan(case.route)
    assert {key: value for key, value in plan.items() if key != "config_versions"} == {
        key: value for key, value in preview.items() if key != "config_versions"}
    assert plan["config_versions"] == {"global": 0, "group": 1}


@pytest.mark.parametrize("field,value", [("quote_enabled", 1), ("mention_enabled", "true"),
    ("quote_text", None), ("quote_text", "x" * 2001), ("mention_text", "a\x00b")])
def test_invalid_value_shapes_are_rejected_without_mutations(configuration, case, field, value):
    payload = edit(configuration, values={field: value})
    before = case.store.list(configuration.kind), case.store.evidence()
    with pytest.raises(ValueError):
        configuration.save(payload, "editor")
    assert (case.store.list(configuration.kind), case.store.evidence()) == before


@pytest.mark.parametrize("text,error", [(" ", {"reason": "enabled_text_empty"}),
    ("请{未定义}补链接", {"reason": "unknown_variable", "variable": "未定义"}),
    ("请{a.b}补链接", {"reason": "invalid_placeholder", "variable": "{a.b}"})])
def test_enabled_invalid_text_is_identified_but_closed_backup_is_kept(configuration, text, error):
    payload = edit(configuration, values={"quote_text": text})
    preview = configuration.preview(payload)
    assert not preview["valid"] and preview["errors"] == [{"field": "quote_text", **error}]
    with pytest.raises(ValueError, match="quote_text"):
        configuration.save(payload, "editor")
    payload["values"]["quote_enabled"] = False
    assert configuration.save(payload, "editor")["global"]["values"]["quote_text"] == text


def test_variables_follow_per_group_inheritance_and_restore_backup(configuration, case):
    configuration.save({**edit(configuration, values={"quote_text": "请按{发布要求}修正"}),
                        "variables": {"发布要求": "全局规则"}}, "editor")
    override = {"发布要求": {"mode": "override", "value": "本群{群名称}@普通文字"}}
    configuration.save({**edit(configuration, case.route), "variables": override}, "editor")
    configuration.save({**edit(configuration), "variables": {"发布要求": "新全局规则"}}, "editor")
    plan = configuration.plan(case.route)
    assert plan["quote_text"] == "请按本群{群名称}@普通文字修正"
    assert plan["variables"]["发布要求"]["source"] == "group_override"
    assert configuration.plan(case.other)["quote_text"] == "请按新全局规则修正"
    inherited = {"发布要求": {**override["发布要求"], "mode": "inherit"}}
    snapshot = configuration.save({**edit(configuration, case.route), "variables": inherited}, "editor")
    selected = next(row for row in snapshot["routes"] if row["route"] == case.route)
    assert selected["variables"] == inherited
    assert selected["effective_variables"]["发布要求"] == {"value": "新全局规则", "source": "global_default"}
    configuration.save({**edit(configuration, case.route), "variables": override}, "editor")
    assert configuration.plan(case.route)["quote_text"] == plan["quote_text"]


def test_save_leaves_system_pending_but_rejects_enabled_known_missing_values(configuration):
    payload = {**edit(configuration, values={"quote_text": "{群名称}：{规则}", "mention_text": "{空值}", "mention_enabled": False}),
               "variables": {"规则": "请补链接", "空值": " "}}
    preview = configuration.preview(payload)
    assert preview["valid"] and preview["quote_text"] == "{群名称}：请补链接"
    assert preview["pending"] == [{"field": "quote_text", "variable": "群名称", "reason": "system_field_pending_event"}]
    configuration.save(payload, "editor")
    with pytest.raises(ValueError, match="S03.*mention_text.*空值"):
        configuration.save(edit(configuration, values={"mention_enabled": True}), "editor")


@pytest.mark.parametrize("name", ["群名称", "违规类型", "9开始", "空 格", "x.y", "x" * 33])
def test_invalid_custom_variable_names_are_rejected(configuration, name):
    with pytest.raises(ValueError, match="名称无效"):
        configuration.save({**edit(configuration), "variables": {name: "文字"}}, "editor")


def test_global_change_checks_groups_that_enable_a_globally_closed_segment(configuration, case):
    configuration.save(edit(configuration, values={"quote_enabled": False}), "editor")
    configuration.save(edit(configuration, case.route, modes={"quote_enabled": "override"}), "editor")
    current = edit(configuration, case.route, values={"quote_enabled": True}, modes={"quote_enabled": "override"})
    configuration.save(current, "editor")
    payload = edit(configuration, values={"quote_text": ""})
    assert not configuration.preview(payload)["valid"]
    with pytest.raises(ValueError, match=case.route["group_id"]):
        configuration.save(payload, "editor")
    assert configuration.plan(case.route)["valid"]


@pytest.mark.parametrize("field", [*FIELDS, "scope", "account_id", "binding_id", "group_id", "extra"])
def test_route_or_field_identity_cannot_be_forged(configuration, case, field):
    if field in FIELDS:
        payload = edit(configuration)
        del payload["values"][field]
        with pytest.raises(ValueError):
            configuration.save(payload, "editor")
    else:
        route = {**case.route, field: "forged"}
        with pytest.raises(PermissionError):
            configuration.plan(route)
    assert case.store.list(configuration.kind) == []


def test_configuration_is_scope_bound_and_persists_without_replaying_actions(configuration, case):
    configuration.save(edit(configuration, values={"quote_text": "已保存的通用正文"}), "editor")
    before = case.store.actions()
    reopened = WeComReplyConfiguration(case.service)
    assert reopened.plan(case.route)["quote_text"] == "已保存的通用正文"
    promotion = reopened.plan(case.route, "publication_unrelated_promotion")
    assert promotion["quote_text"] == DEFAULT_VALUES["quote_text"]
    assert promotion["config_versions"] == {"global": 0, "group": 0}
    assert case.store.actions() == before
    with pytest.raises(ValueError):
        reopened.plan(case.route, "unknown_publication_reason")


def test_explicit_legacy_posting_route_keeps_defaults_configuration_and_inheritance_checks(tmp_path):
    legacy = PostingHarness(tmp_path)
    legacy.start(reminders=False)
    service = legacy.client.application.extensions["trade_service"]
    configuration = service.reply_configuration
    route = {"scope": legacy.store.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    assert not service.group_rules.routes
    assert configuration.snapshot()["routes"][0]["route"] == route
    assert {field: configuration.plan(route)[field] for field in FIELDS} == DEFAULT_VALUES
    configuration.save(edit(configuration, values={"quote_enabled": False}), "editor")
    configuration.save(edit(configuration, route, values={"quote_enabled": True},
                            modes={"quote_enabled": "override"}), "editor")
    with pytest.raises(ValueError, match=GROUP):
        configuration.save(edit(configuration, values={"quote_text": ""}), "editor")
    assert configuration.plan(route)["valid"] and not legacy.messenger.sends
    for field in ("scope", "account_id", "binding_id", "group_id"):
        with pytest.raises(PermissionError):
            configuration.plan({**route, field: "other"})


def test_managed_whitelist_never_inherits_the_legacy_posting_authorization(tmp_path):
    legacy = PostingHarness(tmp_path)
    legacy.start(reminders=False)
    route = {"scope": legacy.store.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    service = legacy.client.application.extensions["trade_service"]
    service.group_whitelist = WeComGroupWhitelist(legacy.store, legacy.clock, "test", lambda: [])
    configuration = service.reply_configuration
    assert configuration.snapshot()["routes"] == []
    with pytest.raises(PermissionError):
        configuration.plan(route)


@pytest.mark.parametrize("overrides", [{"posting_group_id": ""}, {"posting_group_id": "R:"},
    {"posting_account_id": "bad account"}, {"posting_binding_id": ""}])
def test_incomplete_or_invalid_posting_settings_do_not_grant_configuration_routes(tmp_path, overrides):
    legacy = PostingHarness(tmp_path)
    legacy.start(enabled=False, reminders=False, **{"posting_group_id": GROUP, "posting_account_id": ACCOUNT,
                 "posting_binding_id": BINDING, **overrides})
    service = legacy.client.application.extensions["trade_service"]
    assert service.reply_configuration.snapshot()["routes"] == []
