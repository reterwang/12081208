"""Versioned reply preferences over the authenticated workbench settings routes."""

import pytest

from middle_platform.wecom_group_arrivals import WeComGroupArrivals
from middle_platform.wecom_group_outbound import outbound_key
from middle_platform.wecom_group_rules import SETTINGS, route_key
from middle_platform.wecom_inventory_reply import DEFAULT_REPLY_TEMPLATES, render_reply_text
from middle_platform.workbench_bridge import PREFIX
from tests.test_workbench_wecom_group_arrival_push import setup
from tests.test_workbench_wecom_group_arrivals import admit, suggestions
from tests.test_workbench_wecom_group_replies import adjudicate, replies
from tests.test_workbench_wecom_group_rules import case, enable, offline, purchase, records, run, settings, write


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


def edit_global(case, **changes):
    payload = case.client.get(GLOBAL_PATH).json
    saved = case.client.put(GLOBAL_PATH, headers=case.csrf, json={
        **{branch: payload[branch] for branch in DEFAULT_REPLY_TEMPLATES},
        **changes, "expected_version": payload["_version"]})
    assert saved.status_code == 200, saved.text


@pytest.mark.parametrize("cross_day", [False, True], ids=["same_day", "cross_day"])
@pytest.mark.parametrize("edit", ["none", "seller_override", "followup_hours", "seller_global"])
def test_new_arrival_keeps_empty_facts_after_unrelated_reply_version_changes(replies, cross_day, edit):
    case = replies
    mode = "inherit" if edit == "seller_global" else "override"
    assert write(case, "/settings", group_edit(settings(case)[0], mode)).status_code == 200
    buy, = setup(case, hour=12, minute=30, mention=True)
    before = records(case)[buy["event_id"]]
    first_action, = before["first_reply"]["actions"]
    assert first_action["status"] == "submitted" and first_action["quoted_message_id"] == buy["message_id"]
    initial = settings(case)[0]
    if edit == "seller_override":
        assert write(case, "/settings", group_edit(initial, mode, new_seller_text="新的卖家文案。")).status_code == 200
    elif edit == "followup_hours":
        assert write(case, "/settings", group_edit(initial, mode, followup_hours=13)).status_code == 200
    elif edit == "seller_global":
        edit_global(case, new_seller="新的全局卖家文案。")
    assert settings(case)[0]["reply_text"]["empty"]["text"] == initial["reply_text"]["empty"]["text"]
    assert not case.channel.calls

    post = admit(case, advance=4 * 3600 if cross_day else 10)
    transition, = case.store.list(WeComGroupArrivals.transition_kind)
    assert transition["route"] == case.route and transition["match"]["event_id"] == post["event_id"]
    assert transition["purchase"]["event_id"] == buy["event_id"] and transition["empty"]["state"] == "empty"
    current = records(case)[buy["event_id"]]
    assert current["first_reply"] == before["first_reply"]
    if cross_day:
        item, = suggestions(case)
        assert item["route"] == case.route and item["match"]["message_id"] == post["message_id"]
        assert item["purchase"]["event_id"] == buy["event_id"] and item["state"] == "pending"
        assert not case.channel.calls
    else:
        quote, mention = case.channel.calls
        key = outbound_key(case.service.group_arrival_push.kind, route_key(case.route), post["event_id"],
                           before["merchant_id"], "fixture-product")
        assert quote["operation"] == "native_quote" and mention["operation"] == "native_mention"
        assert quote["route"] == mention["route"] == case.route
        assert quote["quote"]["message_id"] == post["message_id"]
        assert quote["quote"]["sender_id"] == post["sender_id"] and not quote["mention_member_ids"]
        assert mention["mention_member_ids"] == [buy["sender_id"]]
        ledger = case.service.group_arrival_push.outbound.kind
        arrival = current["arrival_push"]
        parent, = arrival["actions"]
        assert parent["action_key"] == case.store.get(ledger, key)["id"] == key
        assert arrival["status"] == "submitted"
        for name, action in (("quote", quote), ("mention", mention)):
            child_key = key + ":" + name
            child = case.store.get(ledger, child_key)
            assert action["action_key"] == child["id"] == child_key
            assert child["status"] == arrival["steps"][name]["state"] == "submitted"
    assert case.ingest(post)["status"] == "duplicate"
    run(case, 31)
    assert case.store.list(WeComGroupArrivals.transition_kind) == [transition]
    assert len(case.channel.calls) == (0 if cross_day else 2) and not case.messenger.sends


@pytest.mark.parametrize("mode", ["override", "inherit"])
@pytest.mark.parametrize("result", ["not_sent", "unknown"])
def test_first_reply_configuration_change_never_replaces_reserved_action(replies, mode, result):
    case = replies
    assert write(case, "/settings", group_edit(settings(case)[0], mode)).status_code == 200
    enable(case)
    buy = purchase(case)
    run(case, 31)
    adjudicate(case, buy)
    assert not case.channel.calls

    def change_effective_copy():
        if mode == "inherit":
            edit_global(case, empty="新全局文案：{group_result}{other_result}。")
        else:
            assert write(case, "/settings", group_edit(settings(case)[0], mode, empty_text="新的无匹配正文。")).status_code == 200

    if result == "not_sent":
        change_effective_copy()
    else:
        def no_receipt(action):
            raise TimeoutError("isolated receipt uncertainty")

        case.channel.respond = no_receipt
    case.service.group_replies.run()
    key = outbound_key(case.service.group_replies.kind, route_key(case.route), buy["event_id"], None, buy["event_id"])
    first = records(case)[buy["event_id"]]["first_reply"]
    entry, = first["actions"]
    assert entry["id"] == key and entry["status"] == result
    assert entry["reason"] == ("first_reply_text_changed" if result == "not_sent" else "offline_receipt_unverified")
    if result == "unknown":
        change_effective_copy()
    case.start(reminders=False)
    run(case, 31)
    assert records(case)[buy["event_id"]]["first_reply"] == first
    assert len(case.channel.calls) == (0 if result == "not_sent" else 1)
