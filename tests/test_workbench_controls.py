"""Scope isolation when paused work remains durable and queues are full."""
import copy

import pytest

from middle_platform.workbench_runtime import WorkbenchRuntime


ADMIN = {"id": "admin", "role": "admin"}
OPERATOR = {"id": "operator", "role": "operator"}
BUY = "求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台"


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    def external_call(*arguments, **keywords):
        raise AssertionError("scope regression attempted an external call")

    monkeypatch.setattr("urllib.request.urlopen", external_call)
    monkeypatch.setattr("urllib.request.build_opener", external_call)
    return WorkbenchRuntime(tmp_path / "workbench", initial_scenario="empty")


def send(runtime, text=BUY, *, group="G01", sender="M01"):
    return runtime.message({"text": text, "sender_id": sender, "group_id": group,
                            "account_id": "A01" if group == "G01" else "A02"})


@pytest.mark.parametrize("scope_type,scope_id", [("group", "G01"), ("account", "A01")])
def test_paused_scope_inbound_does_not_block_same_merchants_other_group(runtime, scope_type, scope_id):
    runtime.catalog({"products": []})
    original_receipt = send(runtime)
    runtime.advance(31)
    original = runtime.store.list("demand")[0]
    runtime.control({"scope_type": scope_type, "scope_id": scope_id, "paused": True,
                     "reason": "暂停一个范围并继续收集该范围消息"}, ADMIN)
    inbound = send(runtime, "修改求购 2800以内 4台")
    current = send(runtime, group="G02")
    runtime.advance(31)

    demands = runtime.store.list("demand")
    assert len(demands) == 2
    by_group = {demand["group_id"]: demand for demand in demands}
    assert set(by_group) == {"G01", "G02"}
    assert by_group["G01"]["id"] == original["id"]
    assert by_group["G01"]["source_batch_ids"] == original["source_batch_ids"] == [original_receipt["batch_id"]]
    assert by_group["G01"]["filters"] == original["filters"]
    assert by_group["G02"]["id"] != original["id"]
    assert by_group["G02"]["merchant_id"] == by_group["G01"]["merchant_id"] == "M01"
    assert by_group["G02"]["conversation_id"] == "G02"
    assert by_group["G02"]["source_batch_ids"] == [current["batch_id"]]
    assert by_group["G02"]["filters"] == original["filters"]
    assert by_group["G02"]["quantity"] == 5
    paused_batch = runtime.store.get("batch", inbound["batch_id"])
    assert paused_batch["state"] == "waiting"
    assert paused_batch["events"][0]["content"]["text"] == "修改求购 2800以内 4台"
    assert by_group["G01"]["quantity"] == 5
    assert by_group["G01"]["filters"]["price_max"] == 3000
    replies = [entry["payload"] for entry in runtime.sandbox.snapshot()["inbox"]]
    assert len([payload for payload in replies if payload["group_id"] == "G01"]) == 1
    assert any(payload["conversation_id"] == "G02" for payload in replies)

    runtime.catalog({"products": [{"id": "scope-product", "stock_id": "scope-stock", "seller_id": "M04",
                     "group_id": "G02", "model": "iPhone 15 Pro", "capacity": "256G", "condition": "靓机",
                     "color": "黑色", "price": 2900, "quantity": 3, "status": "available", "version": 1}]})
    runtime.advance(1801)
    followups = [entry["payload"] for entry in runtime.sandbox.snapshot()["inbox"] if entry["payload"].get("followup")]
    assert followups
    assert all(payload["group_id"] == "G02" for payload in followups)
    assert runtime.store.get("batch", inbound["batch_id"])["state"] == "waiting"


def test_a_full_paused_queue_does_not_starve_other_groups(runtime):
    runtime.control({"scope_type": "group", "scope_id": "G01", "paused": True,
                     "reason": "保留暂停群的一百条待执行动作"}, ADMIN)
    for number in range(100):
        runtime.store.queue("blocked-" + str(number).zfill(3), "message", "blocked-subject",
                            {"conversation_id": "G01", "group_id": "G01", "merchant_id": "M02",
                             "text": "暂停范围的排队消息", "entries": [], "followup": False, "batch_id": ""},
                            group_id="G01", merchant_id="M02")
    runtime.store.queue("z-allowed", "message", "allowed-subject",
                        {"conversation_id": "G02", "group_id": "G02", "merchant_id": "M05",
                         "text": "其他范围仍可执行", "entries": [], "followup": False, "batch_id": ""},
                        group_id="G02", merchant_id="M05")

    assert [action["action_key"] for action in runtime.store.due(("message",), limit=1)] == ["z-allowed"]
    runtime.run()
    assert runtime.store.action("z-allowed")["state"] == "confirmed"
    assert len(runtime.store.actions(("queued",))) == 100
    inbox = runtime.sandbox.snapshot()["inbox"]
    assert len(inbox) == 1
    assert inbox[0]["payload"]["group_id"] == "G02"


def test_manually_pausing_one_batch_does_not_pause_the_merchant_in_other_groups(runtime):
    original_receipt = send(runtime)
    runtime.advance(31)
    original = runtime.store.list("demand")[0]
    message = send(runtime, "这一批可能需要改一下，先核对原文")
    runtime.advance(31)
    blocked = runtime.store.get("batch", message["batch_id"])
    assert blocked["state"] == "blocked"
    runtime.decide("batch", blocked["id"], {"decision": "pause", "expected_version": blocked["_version"],
                   "reason": "只暂停该条待核实批次"}, OPERATOR)

    current = send(runtime, group="G02")
    runtime.advance(31)
    demands = runtime.store.list("demand")
    assert len(demands) == 2
    by_group = {demand["group_id"]: demand for demand in demands}
    assert set(by_group) == {"G01", "G02"}
    assert by_group["G01"]["id"] == original["id"]
    assert by_group["G01"]["source_batch_ids"] == original["source_batch_ids"] == [original_receipt["batch_id"]]
    assert by_group["G01"]["filters"] == original["filters"]
    assert by_group["G01"]["quantity"] == original["quantity"] == 5
    assert by_group["G02"]["id"] != original["id"]
    assert by_group["G02"]["merchant_id"] == by_group["G01"]["merchant_id"] == "M01"
    assert by_group["G02"]["conversation_id"] == "G02"
    assert by_group["G02"]["source_batch_ids"] == [current["batch_id"]]
    assert by_group["G02"]["filters"] == original["filters"]
    assert by_group["G02"]["quantity"] == 5
    assert all(not demand["human_paused"] for demand in demands)
    assert runtime.store.get("batch", blocked["id"])["human_paused"] is True
    assert any(entry["payload"]["conversation_id"] == "G02" for entry in runtime.sandbox.snapshot()["inbox"])


def matching_product(quantity=3):
    return {"id": "scope-product", "stock_id": "scope-stock", "seller_id": "M03", "group_id": "G01",
            "model": "iPhone 15 Pro", "capacity": "256G", "condition": "靓机", "color": "黑色",
            "price": 2900, "quantity": quantity, "status": "available", "version": 1}


def set_group_pause(runtime, paused):
    return runtime.control({"scope_type": "group", "scope_id": "G01", "paused": paused,
                            "reason": "验证范围恢复使用当前货盘"}, ADMIN)


def queued_followup(runtime, monkeypatch):
    runtime.catalog({"products": []})
    send(runtime)
    runtime.advance(31)
    runtime.catalog({"products": [matching_product()]})
    with monkeypatch.context() as local_patch:
        local_patch.setattr(runtime.service, "_dispatch", lambda: None)
        runtime.advance(1801)
    return next(action for action in runtime.store.actions(("queued",)) if action["payload"].get("followup"))


def test_resume_does_not_rebuild_queued_initial_reply_from_current_catalog(runtime):
    runtime.catalog({"products": []})
    send(runtime)
    runtime.advance(10)
    pending = send(runtime, "另一群这条消息仍待核实", group="G02")
    runtime.advance(21)
    original = next(action for action in runtime.store.actions(("queued",)) if action["kind"] == "message")
    original_payload = copy.deepcopy(original["payload"])
    assert "暂未找到" in original_payload["text"]
    set_group_pause(runtime, True)
    batch = runtime.store.get("batch", pending["batch_id"])
    runtime.decide("batch", batch["id"], {"decision": "pause", "expected_version": batch["_version"],
                   "reason": "独立保留此条待核实批次"}, OPERATOR)
    runtime.catalog({"products": [matching_product()]})
    assert runtime.sandbox.snapshot()["inbox"] == []

    set_group_pause(runtime, False)
    old_action = runtime.store.action(original["action_key"])
    assert old_action["payload"] == original_payload
    assert old_action["state"] == "cancelled"
    assert old_action["outcome"]["reason"] == "control_start_no_send"
    assert runtime.sandbox.snapshot()["inbox"] == []
    assert [action["action_key"] for action in runtime.store.actions() if action["kind"] == "message"] == [original["action_key"]]


def test_resume_releases_queued_followup_allowance_without_rebuilding(runtime, monkeypatch):
    original = queued_followup(runtime, monkeypatch)
    original_payload = copy.deepcopy(original["payload"])
    before = runtime.store.list("demand")[0]
    assert "3 台" in original_payload["text"]
    assert sum(before["quota"].values()) == 1
    assert before["unanswered"] == 1
    set_group_pause(runtime, True)
    runtime.catalog({"products": {"upsert": [{"id": "scope-product", "quantity": 2}]}})
    initial_send_count = len(runtime.sandbox.snapshot()["inbox"])

    set_group_pause(runtime, False)
    old_action = runtime.store.action(original["action_key"])
    assert old_action["state"] == "cancelled"
    assert old_action["payload"] == original_payload
    inbox = runtime.sandbox.snapshot()["inbox"]
    assert len(inbox) == initial_send_count
    assert [action["action_key"] for action in runtime.store.actions()
            if action["payload"].get("followup")] == [original["action_key"]]
    current = runtime.store.list("demand")[0]
    assert sum(current["quota"].values()) == 0
    assert current["unanswered"] == 0
    assert current["pending_notification"] == ""


def test_resume_cancels_queued_followup_when_all_matching_inventory_disappeared(runtime, monkeypatch):
    original = queued_followup(runtime, monkeypatch)
    original_payload = copy.deepcopy(original["payload"])
    set_group_pause(runtime, True)
    runtime.catalog({"products": []})
    send_count = len(runtime.sandbox.snapshot()["inbox"])

    set_group_pause(runtime, False)
    runtime.run()
    cancelled = runtime.store.action(original["action_key"])
    assert cancelled["state"] == "cancelled"
    assert cancelled["payload"] == original_payload
    assert len(runtime.sandbox.snapshot()["inbox"]) == send_count
    current = runtime.store.list("demand")[0]
    assert current["pending_notification"] == ""
    assert sum(current["quota"].values()) == 0
    assert current["unanswered"] == 0
    assert [action["action_key"] for action in runtime.store.actions()
            if action["payload"].get("followup")] == [original["action_key"]]


@pytest.mark.parametrize("submitted_state", ["unknown", "submitted"])
def test_resume_does_not_replace_or_re_reserve_submitted_or_uncertain_followups(runtime, monkeypatch, submitted_state):
    original = queued_followup(runtime, monkeypatch)
    original_payload = copy.deepcopy(original["payload"])
    runtime.store.settle(original["action_key"], submitted_state,
                         {"state": submitted_state, "synthetic": True, "reason": "回执尚未核对"})
    runtime.catalog({"faults": {"inspect": "unknown"}})
    set_group_pause(runtime, True)
    runtime.catalog({"products": {"upsert": [{"id": "scope-product", "quantity": 2}]}})
    send_count = len(runtime.sandbox.snapshot()["inbox"])

    set_group_pause(runtime, False)
    runtime.run()
    unchanged = runtime.store.action(original["action_key"])
    assert unchanged["state"] == submitted_state
    assert unchanged["payload"] == original_payload
    followups = [action for action in runtime.store.actions() if action["payload"].get("followup")]
    assert [action["action_key"] for action in followups] == [original["action_key"]]
    assert len(runtime.sandbox.snapshot()["inbox"]) == send_count
    current = runtime.store.list("demand")[0]
    assert sum(current["quota"].values()) == 1
    assert current["unanswered"] == 1
    assert current["pending_notification"] == original["action_key"]


def test_revoked_group_permissions_do_not_block_same_merchants_authorized_group(runtime):
    runtime.catalog({"products": []})
    original_receipt = send(runtime)
    runtime.advance(31)
    original, = runtime.store.list("demand")
    pending = send(runtime, "这批情况待核实")
    runtime.catalog({"permissions": {"M01": ["G02"]}})
    runtime.advance(31)
    old_batch = runtime.store.get("batch", pending["batch_id"])
    assert old_batch["state"] == "blocked"

    current = send(runtime, group="G02")
    runtime.advance(31)
    assert runtime.store.get("batch", current["batch_id"])["state"] == "processed"
    assert runtime.store.get("batch", pending["batch_id"])["state"] == "blocked"
    demands = runtime.store.list("demand")
    assert len(demands) == 2
    by_group = {demand["group_id"]: demand for demand in demands}
    assert set(by_group) == {"G01", "G02"}
    assert by_group["G01"]["id"] == original["id"]
    assert by_group["G01"]["source_batch_ids"] == original["source_batch_ids"] == [original_receipt["batch_id"]]
    assert by_group["G01"]["filters"] == original["filters"]
    assert by_group["G01"]["quantity"] == original["quantity"] == 5
    assert by_group["G02"]["id"] != original["id"]
    assert by_group["G02"]["merchant_id"] == by_group["G01"]["merchant_id"] == "M01"
    assert by_group["G02"]["conversation_id"] == "G02"
    assert by_group["G02"]["source_batch_ids"] == [current["batch_id"]]
    assert by_group["G02"]["filters"] == original["filters"]
    assert by_group["G02"]["quantity"] == 5
    assert runtime.service._pending_input("M01") is False
    assert any(entry["payload"]["conversation_id"] == "G02" for entry in runtime.sandbox.snapshot()["inbox"])


def test_resume_blocks_old_all_sold_action_when_inventory_grew_during_pause(runtime):
    runtime.catalog({"products": [matching_product(quantity=6)], "permissions": {"M03": ["G01", "G02"]}})
    send(runtime, "出货 iPhone 15 Pro 256G 黑色 靓机 报价2900元 6台 http://example.local/goods/scope-product", sender="M03")
    runtime.advance(31)
    assert runtime.store.list("publication")[0]["state"] == "linked"
    send(runtime, "全部售完", sender="M03")
    runtime.advance(10)
    pending = send(runtime, "另一群的货源还需要核实", group="G02", sender="M03")
    runtime.advance(21)
    original = next(action for action in runtime.store.actions(("queued",)) if action["kind"] == "backend")
    original_payload = copy.deepcopy(original["payload"])
    set_group_pause(runtime, True)
    batch = runtime.store.get("batch", pending["batch_id"])
    runtime.decide("batch", batch["id"], {"decision": "pause", "expected_version": batch["_version"],
                   "reason": "保留另一群单条待核实批次"}, OPERATOR)
    runtime.catalog({"products": {"upsert": [{"id": "scope-product", "quantity": 10}]}})
    assert runtime.sandbox.snapshot()["products"][0]["quantity"] == 10

    set_group_pause(runtime, False)
    stale = runtime.store.action(original["action_key"])
    assert stale["state"] == "cancelled"
    assert stale["outcome"]["reason"] == "control_start_no_send"
    assert stale["payload"] == original_payload
    runtime.run()
    current = runtime.sandbox.snapshot()
    assert current["products"][0]["quantity"] == 10
    assert current["products"][0]["status"] == "available"
    assert not any(entry["kind"] == "execute" and entry["operation"] == "mark_sold" and entry["applied"]
                   for entry in current["operations"])
