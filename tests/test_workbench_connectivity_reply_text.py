"""Versioned reply preferences over the authenticated workbench settings routes."""

import pytest

from middle_platform.wecom_group_rules import SETTINGS, route_key
from middle_platform.wecom_inventory_reply import DEFAULT_REPLY_TEMPLATES, render_reply_text
from middle_platform.workbench_bridge import PREFIX
from tests.test_workbench_wecom_group_rules import case, settings, write


GLOBAL_PATH = PREFIX + "/settings/wecom-reply-templates"


def group_edit(entry, mode="inherit", **texts):
    return {"route": entry["route"], "settings": {**entry["settings"], **texts},
            "expected_version": entry["settings_version"], "expected_global_version": entry["global_reply_version"],
            "reply_modes": dict.fromkeys(DEFAULT_REPLY_TEMPLATES, mode)}


def test_old_rows_keep_versions_and_copy_even_when_equal_to_old_defaults(case):
    rules = case.service.group_rules
    management = case.service.workbench_control.management
    old_global = {"matched": "旧全局：{group_result}{other_result}。", "empty": "旧全局无匹配：{group_result}{other_result}。"}
    for _attempt in range(2):
        management.put("wecom_reply_templates", "current", old_global)
    old_group = {**SETTINGS, "matched_text": "  保留原字符串。\n"}
    case.store.put(rules.settings_kind, route_key(case.route), {"settings": old_group})
    case.start(reminders=False)

    global_saved = case.client.get(GLOBAL_PATH).json
    assert global_saved == {**old_global, "new_seller": DEFAULT_REPLY_TEMPLATES["new_seller"], "_version": 2}
    assert set(management.get("wecom_reply_templates", "current")) - {"id", "_version", "created_at", "updated_at"} == set(old_global)
    first, second = settings(case)
    assert first["settings_version"] == 1 and first["settings"] == old_group
    assert second["settings_version"] == 0 and second["route"] == case.other
    for branch, copy in first["reply_text"].items():
        assert copy["source"] == "group_override" and copy["text"] == old_group[branch + "_text"]
    for branch, copy in second["reply_text"].items():
        assert copy["source"] == "global_default" and copy["text"] == global_saved[branch] and copy["global_version"] == 2
    assert case.service.group_rules.effective_reply_text(case.route, "unknown") is None
    assert render_reply_text(None, verified_group_result="未知") is None
    assert render_reply_text(first["reply_text"]["matched"]) is None


def test_three_branches_inherit_or_override_with_conflicts_and_isolated_routes(case):
    first, second = settings(case)
    global_before = case.client.get(GLOBAL_PATH).json
    global_payload = {**DEFAULT_REPLY_TEMPLATES, "expected_version": global_before["_version"],
                      "matched": "全局：{group_result}{other_result}。", "new_seller": "全局卖家，请核对原帖。"}
    global_saved = case.client.put(GLOBAL_PATH, json=global_payload, headers=case.csrf)
    assert global_saved.status_code == 200
    assert case.client.put(GLOBAL_PATH, json=global_payload, headers=case.csrf).status_code == 409
    assert write(case, "/settings", group_edit(first)).status_code == 409
    payload = group_edit(first, "override", matched_text="分群有匹配。", empty_text="分群无匹配。",
                         new_seller_text="分群卖家，请核对原帖。")
    saved = write(case, "/settings", payload)
    assert saved.status_code == 200, saved.text
    assert write(case, "/settings", {**payload, "settings": {**payload["settings"],
        "new_seller_text": "陈旧草稿。"}}).status_code == 409
    assert write(case, "/settings", {"route": first["route"], "settings": first["settings"]}).status_code == 409
    current, unaffected = settings(case)
    assert current["settings_version"] == 1 and current["settings"] == payload["settings"]
    assert current["activation"] == unaffected["activation"] == {}
    assert unaffected["route"] == second["route"] and unaffected["settings_version"] == 0
    renderer = case.service.group_rules.effective_reply_text
    assert render_reply_text(renderer(first["route"], "new_seller")) == "分群卖家，请核对原帖。"
    assert render_reply_text(renderer(second["route"], "new_seller")) == "全局卖家，请核对原帖。"
    inherits = write(case, "/settings", group_edit(current))
    assert inherits.status_code == 200
    case.start(reminders=False)
    reopened, unaffected = settings(case)
    assert reopened["settings_version"] == 2 and reopened["settings"] == payload["settings"]
    for branch, copy in reopened["reply_text"].items():
        assert copy["mode"] == "inherit" and copy["text"] == unaffected["reply_text"][branch]["text"] == global_saved.json[branch]
        assert copy["saved_text"] == payload["settings"][branch + "_text"] and copy["global_version"] == global_saved.json["_version"]
    assert not case.store.actions() and not case.messenger.sends


@pytest.mark.parametrize("invalid", [" ", "文" * 501, "嵌入\x00字符", "{group_result}", "https://example.invalid", "保证有货", "现有 99 台"])
def test_group_rejects_blank_long_unsafe_or_placeholder_copy(case, invalid):
    first = settings(case)[0]
    assert write(case, "/settings", group_edit(first, "override", matched_text=invalid)).status_code == 400
    assert settings(case)[0] == first and not case.messenger.sends
