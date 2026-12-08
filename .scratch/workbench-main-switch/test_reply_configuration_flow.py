"""Offline S03 configuration flows through the local adapter and substitute receipts."""

from copy import deepcopy
from pathlib import Path

import pytest

from local_posting_remediation import COMMANDS, KEY_PREFIX, OPERATION, PATH, PURPOSE
from middle_platform.posting_compliance import PUBLICATION_REMINDER_TEXT
from middle_platform.wecom_reply_configuration import DEFAULT_VALUES, FIELDS, SCENARIO, WeComReplyConfiguration
from middle_platform.workbench_bridge import PREFIX
from test_local_patrol import LINKLESS, PatrolHarness
from test_main_backend import deployment


CONFIGURATION_PATH = PREFIX + "/wecom-reply-configuration"
QUOTE_TEXT = "这条商品帖缺少商品链接，请补全后重新发布。"
MENTION_TEXT = "老板，请按本群发布要求补上链接。"


class ConfigurablePatrolHarness(PatrolHarness):
    def read_members(self, route):
        proof = super().read_members(route)
        for member in proof["members"]:
            if member["member_id"] == "sender-original":
                member["nickname"] = "合成商户甲"
        return proof

    def submit_correction(self, method, path, body):
        assert (method, path) == ("POST", PATH)
        assert body["purpose"] == PURPOSE
        assert body["reason"] in {SCENARIO, "publication_unrelated_promotion"}
        quote_enabled = body.get("quote_enabled", True)
        mention_enabled = body.get("mention_enabled", True)
        assert type(quote_enabled) is bool and type(mention_enabled) is bool
        assert quote_enabled or mention_enabled
        if body["reason"] == SCENARIO:
            assert all(field in body for field in ("quote_enabled", "mention_enabled", "mention_text"))
        self.corrections.append(deepcopy(body))
        if self.correction_problem == "timeout":
            raise TimeoutError("synthetic lost configurable correction response")
        if self.correction_problem == "invalid_receipt":
            return {"state": "submitted"}
        steps = {name: {"command": command, "state": "not_sent", "proof_level": "none",
                        "reason": "not_attempted" if enabled else "configured_disabled"}
                 for name, command, enabled in (("quote", COMMANDS["quote"], quote_enabled),
                                                ("mention", COMMANDS["mention"], mention_enabled))}
        for name, enabled in (("quote", quote_enabled), ("mention", mention_enabled)):
            if not enabled:
                continue
            text = body["text"] if name == "quote" else body.get("mention_text", DEFAULT_VALUES["mention_text"])
            assert isinstance(text, str)
            if self.correction_problem == name + "_unknown":
                steps[name].update(state="unknown", reason="synthetic_" + name + "_unknown")
                if name == "quote" and mention_enabled:
                    steps["mention"]["reason"] = "quote_not_submitted"
                break
            steps[name].update(state="submitted", proof_level="submission", reason="")
        active = [steps[name] for name, enabled in (("quote", quote_enabled), ("mention", mention_enabled)) if enabled]
        complete = all(step["state"] == "submitted" for step in active)
        partial = not complete and any(step["state"] == "submitted" for step in active)
        return {**{field: body[field] for field in (
                    "scope", "binding_id", "account_id", "conversation_id", "source_event_id")},
                "action_key": KEY_PREFIX + body["source_event_id"].removeprefix("scrm:wecom:"),
                "purpose": PURPOSE, "operation": OPERATION, "quoted_message_id": body["message_id"],
                "mention_member_ids": [body["sender_id"]] if mention_enabled else [],
                "receiver_visible": False, "state": "submitted" if complete else "partial" if partial else "unknown",
                "proof_level": "submission" if complete or partial else "none", "steps": steps}


def login(case):
    credentials = case.deployment["settings"]
    response = case.client.post("/api/session", json={"username": credentials.operator_id,
        "password": Path(credentials.operator_key_file).read_text(encoding="utf-8")})
    assert response.status_code == 200, response.json
    return {"X-CSRF-Token": response.json["csrf"]}


@pytest.fixture
def configuration_flow(deployment, monkeypatch):
    case = ConfigurablePatrolHarness(deployment, monkeypatch)
    case.configuration_headers = login(case)
    yield case
    case.ordinary_send.assert_not_called()
    assert not case.requests


def configuration_snapshot(case):
    response = case.client.get(CONFIGURATION_PATH)
    assert response.status_code == 200, response.json
    return response.json


def configuration_payload(case, *, group=False, values=None, modes=None):
    snapshot = configuration_snapshot(case)
    route = case.route if group else None
    current = next(item for item in snapshot["routes"] if item["route"] == route) if group else snapshot["global"]
    return {"scenario": SCENARIO, "route": route, "values": {**current["values"], **(values or {})},
            "modes": {**current["modes"], **(modes or {})}, "expected_version": current["version"],
            "expected_global_version": snapshot["global"]["version"]}


def save_configuration(case, *, group=False, values=None, modes=None, variables=None):
    payload = configuration_payload(case, group=group, values=values, modes=modes)
    if variables is not None:
        payload["variables"] = variables
    response = case.client.put(CONFIGURATION_PATH, headers=case.configuration_headers, json=payload)
    assert response.status_code == 200, response.json
    return response.json


def test_api_preview_and_new_ingress_freeze_verified_values_and_native_targets(configuration_flow):
    case = configuration_flow
    variables = {"发布要求": "请补{群名称} @另一个人"}
    values = {"quote_text": "{群名称}｜{违规类型}｜{原消息内容}", "mention_text": "{商户名称}，{发布要求}"}
    save_configuration(case, values=values, variables=variables)
    no_event = case.client.post(CONFIGURATION_PATH + "/preview", headers=case.configuration_headers,
                                json=configuration_payload(case, group=True))
    assert no_event.status_code == 200 and no_event.json["valid"]
    assert {item["variable"] for item in no_event.json["pending"]} == {"群名称", "违规类型", "原消息内容", "商户名称"}
    original = LINKLESS + " {型号备注}"
    old = case.event("template-previous", text=original, sender_name="不可采用的回调名")
    assert case.ingest(old)["accepted"]
    case.correction_problem = "quote_unknown"
    case.run(30)
    _, old_record, old_action = correction_readback(case, old)
    assert old_action["state"] == "unknown" and old_action["outcome"]["steps"]["mention"]["state"] == "not_sent"
    group_name, = [row["name"] for row in case.service.group_whitelist.snapshot()["routes"] if row["route"] == case.route]
    old_copy = (f"{group_name}｜商品帖缺少合规链接｜{original}", "合成商户甲，请补{群名称} @另一个人")
    assert (case.corrections[0]["text"], case.corrections[0]["mention_text"]) == old_copy
    assert old_record["reply_plan"]["variables"]["商户名称"] == {"value": "合成商户甲", "source": "verified_member_profile"}
    assert old_record["reply_plan"]["variables"]["原消息内容"]["value"] == original

    payload = {**configuration_payload(case, group=True), "preview_event_id": old["event_id"]}
    preview = case.client.post(CONFIGURATION_PATH + "/preview", headers=case.configuration_headers, json=payload)
    assert preview.status_code == 200 and preview.json["valid"] and not preview.json["pending"]
    assert (preview.json["quote_text"], preview.json["mention_text"]) == old_copy
    assert preview.json["preview_target"] == {"message_id": old["message_id"], "sender_id": old["sender_id"]}

    save_configuration(case, variables={"发布要求": "后续请核对链接"})
    case.correction_problem = None
    current = case.event("template-current", text=original)
    assert case.ingest(current)["accepted"]
    assert case.ingest(old)["duplicate"] is True
    case.run(30)
    snapshot, current_record, current_action = correction_readback(case, current)
    assert [(body["message_id"], body["sender_id"], body["text"], body["mention_text"]) for body in case.corrections] == [
        (old["message_id"], old["sender_id"], *old_copy),
        (current["message_id"], current["sender_id"], old_copy[0], "合成商户甲，后续请核对链接")]
    assert current_record["reply_plan"]["config_versions"]["global"] > old_record["reply_plan"]["config_versions"]["global"]
    assert current_action["outcome"]["mention_member_ids"] == [current["sender_id"]]
    detail = case.client.get(PREFIX + "/matters/action/" + current_action["action_key"])
    assert detail.status_code == 200 and detail.json["payload"]["reply_plan"] == current_record["reply_plan"]
    assert detail.json["outcome"]["steps"] == current_action["outcome"]["steps"]
    assert correction_readback(case, old)[2] == old_action
    assert snapshot["posting_compliance"]["violation_counts"][0]["count"] == 2


def workbench_snapshot(case):
    response = case.client.get(PREFIX + "/state")
    assert response.status_code == 200, response.json
    return response.json


def correction_readback(case, event):
    snapshot = workbench_snapshot(case)
    record = next(record for record in snapshot["posting_compliance"]["records"] if record["event_id"] == event["event_id"])
    action = next(action for action in snapshot["actions"] if action["action_key"] == record["action_key"])
    if record["reason"] == SCENARIO:
        stage = case.store.action("posting-check:" + event["event_id"])
        assert record["reply_plan"] == stage["payload"]["reply_plan"] == action["payload"]["reply_plan"]
        assert action["outcome"]["reply_plan"] == record["reply_plan"]
    return snapshot, record, action


def sent_value(body, field):
    return body["text" if field == "quote_text" else field]


@pytest.mark.parametrize("quote_enabled,mention_enabled", [(True, True), (True, False), (False, True), (False, False)])
def test_configuration_to_actual_adapter_and_workbench_obeys_each_message_combination(
        configuration_flow, quote_enabled, mention_enabled):
    case = configuration_flow
    previous_actions = deepcopy(case.store.actions())
    saved = save_configuration(case, values={"quote_enabled": quote_enabled, "mention_enabled": mention_enabled,
                                             "quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT})
    assert case.store.actions() == previous_actions and not case.corrections
    event, accepted = case.violation("configurable-four-combinations")
    assert case.ingest(event)["duplicate"] is True
    case.run(30)
    case.run(1)
    snapshot, record, action = correction_readback(case, event)
    plan = record["reply_plan"]
    assert {field: plan[field] for field in FIELDS} == saved["global"]["values"]
    assert plan["sources"] == dict.fromkeys(FIELDS, "global_default")
    assert plan["config_versions"] == {"global": saved["global"]["version"], "group": 0}
    assert record["state"] == "violation" and record["reason"] == SCENARIO
    assert case.store.get("batch", accepted["batch_id"])["state"] == "processed"
    assert [item["reason"] for item in snapshot["issues"]] == ["group_posting_violation"]
    assert snapshot["posting_compliance"]["violation_counts"][0]["count"] == 1
    assert not snapshot["publications"] and not case.store.list("group_product_post")
    assert not snapshot["demands"] and not case.recognizer.requests
    assert action["attempts"] == 1 and action["outcome"]["receiver_visible"] is False
    if quote_enabled or mention_enabled:
        body, = case.corrections
        assert body["text"] == QUOTE_TEXT and body["mention_text"] == MENTION_TEXT
        assert (body["quote_enabled"], body["mention_enabled"]) == (quote_enabled, mention_enabled)
        assert (body["message_id"], body["sender_id"]) == (event["message_id"], event["sender_id"])
        assert action["state"] == action["outcome"]["remediation_status"] == "submitted"
        assert action["outcome"]["operation"] == OPERATION
        assert action["outcome"]["mention_member_ids"] == ([event["sender_id"]] if mention_enabled else [])
    else:
        assert not case.corrections
        assert action["state"] == "blocked" and action["outcome"]["reason"] == "configured_disabled"
        assert action["outcome"]["remediation_status"] == "not_sent"
    for name, enabled in (("quote", quote_enabled), ("mention", mention_enabled)):
        step = action["outcome"]["steps"][name]
        assert step["state"] == ("submitted" if enabled else "not_sent")
        if not enabled:
            assert step["reason"] == "configured_disabled"
    case.assert_history_unchanged()


@pytest.mark.parametrize("field,local_value", [("quote_enabled", False), ("mention_enabled", False),
    ("quote_text", "本群引用正文独立配置"), ("mention_text", "本群艾特正文独立配置")])
def test_each_item_scope_and_saved_override_reaches_the_next_actual_request(configuration_flow, field, local_value):
    case = configuration_flow
    global_values = {"quote_enabled": True, "mention_enabled": True, "quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT}
    save_configuration(case, values=global_values)
    saved = save_configuration(case, group=True, values={field: local_value}, modes={field: "override"})
    group = next(item for item in saved["routes"] if item["route"] == case.route)
    assert group["effective"]["sources"] == {
        name: "group_override" if name == field else "global_default" for name in FIELDS}
    event, _ = case.violation("one-field-override")
    case.run(30)
    assert sent_value(case.corrections[-1], field) == local_value
    _, record, _ = correction_readback(case, event)
    assert record["reply_plan"][field] == local_value
    global_values.update(quote_text="更新后的全局引用", mention_text="更新后的全局艾特")
    save_configuration(case, values=global_values)
    inherited = save_configuration(case, group=True, modes={field: "inherit"})
    group = next(item for item in inherited["routes"] if item["route"] == case.route)
    assert group["values"][field] == local_value and group["effective"][field] == global_values[field]
    assert len(case.corrections) == 1
    case.violation("one-field-inherited")
    case.run(30)
    assert sent_value(case.corrections[-1], field) == global_values[field]
    save_configuration(case, group=True, modes={field: "override"})
    case.violation("one-field-override-restored")
    case.run(30)
    assert sent_value(case.corrections[-1], field) == local_value
    assert len(case.corrections) == 3


@pytest.mark.parametrize("freeze_point", ["intake", "queued_reminder"])
def test_saved_updates_do_not_rewrite_staged_or_queued_reply_plans(configuration_flow, freeze_point):
    case = configuration_flow
    save_configuration(case, values={"quote_text": "{重发要求}", "mention_text": "{提醒要求}"},
                       variables={"重发要求": QUOTE_TEXT, "提醒要求": MENTION_TEXT})
    old_event, _ = case.violation("snapshot-before-copy-change")
    if freeze_point == "queued_reminder":
        case.service.posting.check_for_intake(old_event)
    stage = deepcopy(case.store.action("posting-check:" + old_event["event_id"]))
    updated = {"quote_text": "新引用正文只用于新触发", "mention_text": "新艾特正文只用于新触发"}
    save_configuration(case, variables={"重发要求": updated["quote_text"], "提醒要求": updated["mention_text"]})
    assert case.store.action(stage["action_key"]) == stage and not case.corrections
    case.run(30)
    _, record, _ = correction_readback(case, old_event)
    assert record["reply_plan"] == stage["payload"]["reply_plan"]
    assert (case.corrections[0]["text"], case.corrections[0]["mention_text"]) == (QUOTE_TEXT, MENTION_TEXT)
    new_event, _ = case.violation("snapshot-after-copy-change")
    case.run(30)
    _, new_record, _ = correction_readback(case, new_event)
    assert (case.corrections[1]["text"], case.corrections[1]["mention_text"]) == (
        updated["quote_text"], updated["mention_text"])
    assert new_record["reply_plan"]["config_versions"]["global"] > record["reply_plan"]["config_versions"]["global"]


def test_enabling_after_a_disabled_intake_never_backfills_its_old_segments(configuration_flow):
    case = configuration_flow
    save_configuration(case, values={"quote_enabled": False, "mention_enabled": False,
                                     "quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT})
    old_event, _ = case.violation("closed-at-intake")
    save_configuration(case, values={"quote_enabled": True, "mention_enabled": True})
    case.run(30)
    _, old_record, old_action = correction_readback(case, old_event)
    persisted_action = deepcopy(case.store.action(old_action["action_key"]))
    assert not old_record["reply_plan"]["quote_enabled"] and not old_record["reply_plan"]["mention_enabled"]
    assert old_action["outcome"]["reason"] == "configured_disabled" and not case.corrections
    new_event, _ = case.violation("open-at-next-intake")
    case.run(30)
    assert [body["source_event_id"] for body in case.corrections] == [new_event["event_id"]]
    assert case.ingest(old_event)["duplicate"] is True
    case.run(1)
    case.start()
    case.run(1)
    assert case.store.action(old_action["action_key"]) == persisted_action
    assert [body["source_event_id"] for body in case.corrections] == [new_event["event_id"]]
    assert case.service.posting.state()["violation_counts"][0]["count"] == 2


@pytest.mark.parametrize("missing_field", ["quote_text", "mention_text"])
def test_runtime_missing_enabled_text_blocks_the_whole_reply_but_keeps_the_violation(configuration_flow, missing_field):
    case = configuration_flow
    save_configuration(case, values={"quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT})
    configuration = case.service.reply_configuration
    key = WeComReplyConfiguration._key(None)
    current = case.store.get(configuration.kind, key)
    case.store.put(configuration.kind, key, {**current, "values": {**current["values"], missing_field: ""}},
                   expected_version=current["_version"])
    event, _ = case.violation("runtime-configuration-missing-text")
    case.run(30)
    snapshot, record, action = correction_readback(case, event)
    assert not case.corrections and record["state"] == "violation"
    assert record["reply_plan"]["valid"] is False
    assert record["reply_plan"]["reason"] == missing_field + ":enabled_text_empty"
    assert action["state"] == "blocked" and action["outcome"]["reason"] == "reply_configuration_invalid"
    assert all(step["state"] == "not_sent" for step in action["outcome"]["steps"].values())
    assert snapshot["posting_compliance"]["violation_counts"][0]["count"] == 1
    assert [issue["reason"] for issue in snapshot["issues"]] == ["group_posting_violation"]
    assert not snapshot["publications"] and not snapshot["demands"]


@pytest.mark.parametrize("scope,corruption", [("global", "boolean_type"), ("global", "values"),
                                             ("group", "values"), ("group", "modes")])
def test_configuration_parse_failure_keeps_the_violation_without_sending_legacy_defaults(
        configuration_flow, scope, corruption):
    case = configuration_flow
    save_configuration(case, values={"quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT})
    save_configuration(case, group=True, values={"quote_text": "本群引用正文"}, modes={"quote_text": "override"})
    configuration = case.service.reply_configuration
    key = WeComReplyConfiguration._key(None if scope == "global" else case.route)
    current = case.store.get(configuration.kind, key)
    corrupted = deepcopy(current)
    if corruption == "boolean_type":
        corrupted["values"]["quote_enabled"] = "yes"
    else:
        del corrupted[corruption]
    case.store.put(configuration.kind, key, corrupted, expected_version=current["_version"])
    with pytest.raises(ValueError if corruption == "boolean_type" else KeyError):
        configuration.plan(case.route)
    event, accepted = case.violation("malformed-config-" + scope + "-" + corruption)
    case.run(30)
    snapshot, record, action = correction_readback(case, event)
    assert not case.corrections and record["state"] == "violation" and record["reason"] == SCENARIO
    plan = record["reply_plan"]
    assert plan["valid"] is False and plan["reason"] == "reply_configuration_unavailable"
    assert not plan["quote_enabled"] and not plan["mention_enabled"]
    assert plan["quote_text"] == plan["mention_text"] == ""
    assert action["state"] == "blocked" and action["outcome"]["reason"] == "reply_configuration_invalid"
    assert action["outcome"]["definitely_not_sent"] is True and action["attempts"] == 1
    assert all(step["state"] == "not_sent" for step in action["outcome"]["steps"].values())
    assert case.store.get("batch", accepted["batch_id"])["state"] == "processed"
    assert snapshot["posting_compliance"]["violation_counts"][0]["count"] == 1
    assert [issue["reason"] for issue in snapshot["issues"]] == ["group_posting_violation"]
    assert not snapshot["publications"] and not snapshot["demands"]
    persisted_action = deepcopy(case.store.action(action["action_key"]))
    assert case.ingest(event)["duplicate"] is True
    case.run(1)
    assert case.store.action(action["action_key"]) == persisted_action and not case.corrections


@pytest.mark.parametrize("disabled_segment", ["quote", "mention"])
def test_a_closed_segment_with_empty_backup_does_not_block_the_other_segment(configuration_flow, disabled_segment):
    case = configuration_flow
    values = {"quote_enabled": True, "mention_enabled": True, "quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT,
              disabled_segment + "_enabled": False, disabled_segment + "_text": ""}
    save_configuration(case, values=values)
    event, _ = case.violation("closed-empty-segment")
    case.run(30)
    _, record, action = correction_readback(case, event)
    assert record["reply_plan"]["valid"] is True
    assert action["state"] == "submitted" and len(case.corrections) == 1
    disabled = action["outcome"]["steps"][disabled_segment]
    assert (disabled["state"], disabled["reason"]) == ("not_sent", "configured_disabled")
    other = "mention" if disabled_segment == "quote" else "quote"
    assert action["outcome"]["steps"][other]["state"] == "submitted"


@pytest.mark.parametrize("disabled_segment", ["quote", "mention"])
@pytest.mark.parametrize("problem", ["timeout", "invalid_receipt"])
def test_closed_segment_keeps_its_known_result_when_the_enabled_segment_receipt_is_unknown(
        configuration_flow, disabled_segment, problem):
    case = configuration_flow
    save_configuration(case, values={"quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT,
                                     disabled_segment + "_enabled": False})
    case.correction_problem = problem
    event, _ = case.violation("closed-segment-" + problem)
    case.run(30)
    _, record, action = correction_readback(case, event)
    assert record["state"] == "violation" and len(case.corrections) == 1
    assert action["state"] == action["outcome"]["remediation_status"] == "unknown"
    disabled = action["outcome"]["steps"][disabled_segment]
    assert (disabled["state"], disabled["reason"]) == ("not_sent", "configured_disabled")
    other = "mention" if disabled_segment == "quote" else "quote"
    assert action["outcome"]["steps"][other]["state"] == "unknown"
    assert action["outcome"]["mention_member_ids"] == ([event["sender_id"]] if other == "mention" else [])
    persisted_action = deepcopy(case.store.action(action["action_key"]))
    assert case.ingest(event)["duplicate"] is True
    case.run(1)
    case.start()
    case.run(1)
    assert case.store.action(action["action_key"]) == persisted_action
    assert len(case.corrections) == 1 and case.service.posting.state()["violation_counts"][0]["count"] == 1


def test_duplicate_callbacks_and_repeated_polling_count_each_new_original_once(configuration_flow):
    case = configuration_flow
    save_configuration(case, values={"quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT})
    events = [case.violation("separate-original-" + str(index))[0] for index in range(3)]
    case.run(30)
    for event in events:
        assert case.ingest(event)["duplicate"] is True
    case.run(1)
    case.run(1)
    snapshot = workbench_snapshot(case)
    assert len(snapshot["posting_compliance"]["records"]) == len(events)
    assert snapshot["posting_compliance"]["violation_counts"][0]["count"] == len(events)
    assert {body["source_event_id"] for body in case.corrections} == {event["event_id"] for event in events}
    assert len(case.corrections) == len(events)
    assert not snapshot["publications"] and not snapshot["demands"]
    for event in events:
        _, _, action = correction_readback(case, event)
        assert action["attempts"] == 1 and action["state"] == "submitted"


@pytest.mark.parametrize("problem,status", [("timeout", "unknown"), ("quote_unknown", "unknown"),
                                           ("mention_unknown", "partial")])
def test_unknown_or_partial_actions_do_not_resend_after_copy_changes_or_restart(configuration_flow, problem, status):
    case = configuration_flow
    save_configuration(case, values={"quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT})
    case.correction_problem = problem
    event, _ = case.violation("unknown-configurable-reminder")
    case.run(30)
    _, record, action = correction_readback(case, event)
    assert action["state"] == "unknown" and action["outcome"]["remediation_status"] == status
    assert record["reply_plan"]["quote_text"] == QUOTE_TEXT
    persisted_action = deepcopy(case.store.action(action["action_key"]))
    save_configuration(case, values={"quote_text": "后续引用的新文案", "mention_text": "后续艾特的新文案"})
    assert case.ingest(event)["duplicate"] is True
    case.run(1)
    case.start()
    case.run(1)
    assert case.store.action(action["action_key"]) == persisted_action
    assert len(case.corrections) == 1
    assert case.service.posting.state()["violation_counts"][0]["count"] == 1
    case.assert_history_unchanged()


def test_s03_configuration_does_not_disable_or_rewrite_s04_product_promotion(configuration_flow):
    case = configuration_flow
    save_configuration(case, values={"quote_enabled": False, "mention_enabled": False,
                                     "quote_text": QUOTE_TEXT, "mention_text": MENTION_TEXT})
    case.service.posting.classifier = lambda text: {"category": "publication_promotion", "evidence": "领优惠券"}
    event = case.event("independent-product-promotion", text=LINKLESS + " 扫码领优惠券 https://example.test/promotion")
    case.ingest(event)
    case.run(30)
    _, record, action = correction_readback(case, event)
    body, = case.corrections
    assert record["reason"] == "publication_unrelated_promotion" and "reply_plan" not in record
    assert "reply_plan" not in action["payload"]
    assert body["text"] == PUBLICATION_REMINDER_TEXT and "quote_enabled" not in body and "mention_enabled" not in body
    assert "mention_text" not in body
    assert action["state"] == "submitted" and action["outcome"]["mention_member_ids"] == [event["sender_id"]]
    assert all(step["state"] == "submitted" for step in action["outcome"]["steps"].values())
