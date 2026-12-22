"""Offline acceptance of the workbench bridge against the original middle platform."""
import copy
import socket
import time
import urllib.request
from unittest.mock import Mock

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.server import create_app
from middle_platform.store import TradeStore
from middle_platform.wecom_group_whitelist import WeComGroupWhitelist
from tests.test_trade_business import Backend, Clock, Messenger, Recognizer, product
from tests.test_trade_sandbox_runtime import attach_model, input_message, run_ready, runtime_app
from tests.test_trade_sandbox_state import product as sandbox_product


PREFIX = "/api/workbench/bridge"


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("workbench bridge acceptance must remain offline")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)


class FakeHub:
    def __init__(self):
        self.emitted = []
        self.wakeups = []

    def emit(self, event):
        self.emitted.append(copy.deepcopy(event))
        return {"id": event["id"], "status": "accepted"}

    def state(self):
        return {"runs": []}

    def why(self, identifier):
        return [{"run_id": identifier, "kind": "offline_fake_hub"}]

    def run(self, rule, *, reason="", subject=""):
        result = {"run_id": len(self.wakeups) + 1, "rule": rule, "reason": reason, "subject": subject}
        self.wakeups.append(result)
        return result


class FakeNotifications:
    def __init__(self):
        self.limits = []

    def flush(self, limit=50):
        self.limits.append(limit)
        return {"checked": 0, "sent": 0}


class BridgeHarness:
    def __init__(self, directory):
        self.credentials = {}
        for name in ("api", "internal", "operator"):
            path = directory / (name + ".key")
            path.write_text("bridge-" + name * 40, encoding="utf-8")
            self.credentials[name] = path
        self.settings = Settings(scope="bridge-real-scope", data_dir=str(directory / "original"),
            send_enabled=True, background_enabled=False, api_key_file=str(self.credentials["api"]),
            internal_key_file=str(self.credentials["internal"]), operator_key_file=str(self.credentials["operator"]))
        self.clock = Clock()
        self.store = TradeStore(directory / "original-trade.sqlite3", self.settings.scope, clock=self.clock)
        self.backend = Backend()
        self.backend.products = [product()]
        self.messenger = Messenger()
        self.recognizer = Recognizer()
        self.recognizer.plans["bridge-buy"] = [{"intent": "buy", "filters": {"model": "iPhone 14"}, "quantity": 5}]
        self.service = TradeService(self.store, self.backend, self.messenger, self.recognizer, self.settings, clock=self.clock)
        self.hub = FakeHub()
        self.notifications = FakeNotifications()
        self.application = create_app(self.settings, service=self.service, autoloop=self.hub, notifications=self.notifications)
        self.application.config.update(TESTING=True)
        self.client = self.application.test_client()
        self.csrf = {}
        self.serial = 0

    def token(self, name):
        return {"Authorization": "Bearer " + self.credentials[name].read_text(encoding="utf-8")}

    def login(self):
        response = self.client.post("/api/session", json={"username": self.settings.operator_id,
            "password": self.credentials["operator"].read_text(encoding="utf-8")})
        assert response.status_code == 200
        self.csrf = {"X-CSRF-Token": response.json["csrf"]}
        return self.csrf

    def post(self, path, payload):
        return self.client.post(PREFIX + path, json=payload, headers=self.csrf)

    def state(self):
        response = self.client.get(PREFIX + "/state")
        assert response.status_code == 200, response.text
        return response.json

    def ingest(self, *, group="g1", sender="buyer", text="bridge-buy"):
        self.serial += 1
        event = {"event_id": "bridge-event-" + str(self.serial), "scope": self.settings.scope,
            "type": "wechat.message", "conversation_id": group, "group_id": group, "sender_id": sender,
            "account_id": "original-account", "occurred_at": self.clock(), "direction": "in",
            "content": {"text": text, "media": []}}
        response = self.client.post("/api/events", json=event, headers=self.token("api"))
        assert response.status_code == 202, response.text
        return response.json

    def worker(self):
        response = self.client.post("/internal/run", json={"_rule": "trade-events", "_run_id": "101", "events": []},
                                    headers=self.token("internal"))
        assert response.status_code == 200, response.text
        return response.json

    def buy(self):
        self.ingest()
        self.clock.advance(self.service.settings.batch_seconds + 1)
        self.worker()
        demands = self.store.list("demand")
        assert len(demands) == 1
        return demands[0]


@pytest.fixture
def bridge(tmp_path):
    return BridgeHarness(tmp_path)


def test_tag_contacts_bridge_forwards_admin_and_stays_separate_from_group_invites(bridge, monkeypatch):
    from integrations.group_invite_sync import tag_contacts

    bridge.login()
    manager = bridge.application.extensions["workbench_bridge"]
    admin = {"role": "admin", "id": "local"}
    account = {"name": "合成企微", "client_id": 3, "enabled": True, "binding_user_id": "123",
               "base_url": "http://127.0.0.1:8060/api/client/ExecCommand"}
    response = bridge.client.put(PREFIX + "/group-invite-sync/settings", headers=bridge.csrf, json={
        "enabled": False, "_operator": admin, "expected_version": 1, "reason": "离线核对",
        "weibang_cookie": "offline", "accounts": [account]})
    assert response.status_code == 200
    monkeypatch.setattr(tag_contacts, "execute", lambda *args, advisor_links: ({"rows": 2}, "preview"))
    payload = {"tags": ["测试"], "accounts": {"123": ""}, "action": "preview", "expected_version": 2,
               "target": "https://demo.feishu.cn/base/BB?table=tblAA", "_operator": admin}
    path = "/group-invite-sync/tag-contacts"
    assert bridge.post(path, {**payload, "_operator": {**admin, "role": "operator"}}).status_code == 403
    response = bridge.post(path, payload)
    assert response.status_code == 200, response.text
    manager._tag_sync_thread.join(timeout=3)
    snapshot = bridge.client.get(PREFIX + "/group-invite-sync?operator_role=admin&operator_id=local").json
    assert snapshot["tag_sync"]["stats"] == {"rows": 2}
    assert snapshot["tag_sync"]["id"] == response.json["id"]
    assert not snapshot["last_run"] and not snapshot["next_run_at"]
    manager.close()


def test_signup_timer_restores_after_connected_backend_restart(tmp_path, monkeypatch):
    from integrations.group_invite_sync import tag_contacts

    manager = BridgeHarness(tmp_path).application.extensions["workbench_bridge"]
    schedule = manager._tag_schedule_config()
    schedule.update(enabled=True, version=1, operator="local", next_run_at=time.time() + 1800)
    manager.management.put("tag_contacts", "schedule", schedule)
    table_id = tag_contacts.table_coordinates(schedule["request"]["target"])[2]
    links = {"wb-7": next(iter(schedule["request"]["accounts"]))}
    manager.management.put("tag_advisors", table_id, {"links": links})
    manager.close()
    calls = []

    def execute(values, request, *, scheduled, advisor_links):
        calls.append((scheduled, advisor_links))
        return {"rows": 1}, None

    monkeypatch.setattr(tag_contacts, "execute", execute)
    restored = BridgeHarness(tmp_path).application.extensions["workbench_bridge"]
    try:
        assert restored._tag_timer.is_alive()
        assert restored._tag_timer.args == (1,)
        assert 0 < restored._tag_timer.interval <= 1800
        assert restored._tag_schedule_config()["next_run_at"] == schedule["next_run_at"]
        schedule["next_run_at"] = time.time() - 1
        restored.management.put("tag_contacts", "schedule", schedule)
        restored._run_due_tag_sync(1)
        restored._tag_sync_thread.join(timeout=3)
        assert calls == [(True, links)]
    finally:
        restored.close()
    restored._tag_timer.join(timeout=3)
    assert not restored._tag_timer.is_alive()


def test_bridge_probe_requires_operator_and_never_builds_snapshot(bridge, monkeypatch):
    headers = {"X-Workbench-Probe": "1"}
    assert bridge.client.get(PREFIX + "/state", headers=headers).status_code == 401
    bridge.login()
    manager = bridge.application.extensions["workbench_bridge"]
    monkeypatch.setattr(manager, "snapshot", lambda operator: pytest.fail("probe loaded business data"))
    response = bridge.client.get(PREFIX + "/state", headers=headers)
    assert response.status_code == 200 and response.json == {"ok": True}
    assert response.cache_control.no_store


def test_snapshot_reuses_records_for_messages_directory_and_delivery(bridge, monkeypatch):
    bridge.login()
    bridge.buy()
    manager = bridge.application.extensions["workbench_bridge"]
    manager.management.put("directory_name", "group:g1", {"name": "运营群"})
    notification = bridge.store.queue("notify:one", "notification", "one", {"text": "提醒"})
    batches = Mock(wraps=bridge.store.list)
    actions = Mock(wraps=bridge.store.actions)
    monkeypatch.setattr(bridge.store, "list", batches)
    monkeypatch.setattr(bridge.store, "actions", actions)
    snapshot = bridge.state()
    assert sum(call.args == ("batch",) for call in batches.call_args_list) == 1
    actions.assert_called_once_with()
    assert snapshot["directory"]["groups"][0]["name"] == "运营群"
    assert {row["direction"] for row in snapshot["messages"]} == {"in", "out"}
    assert notification in snapshot["notification_delivery"]


def test_bridge_reuses_source_data_and_worker_without_creating_a_simulation(bridge):
    bridge.login()
    receipt = bridge.ingest()
    initial = bridge.state()
    assert bridge.application.extensions["trade_service"] is bridge.service
    assert bridge.application.extensions["workbench_bridge"].store is bridge.store
    assert initial["scope"] == bridge.settings.scope
    assert initial["synthetic"] is False
    assert [item["id"] for item in initial["batches"]] == [receipt["batch_id"]]
    assert initial["demands"] == []
    assert {item["id"] for item in initial["directory"]["groups"]} == {"g1"}
    assert {item["id"] for item in initial["directory"]["accounts"]} == {"original-account"}

    bridge.clock.advance(31)
    bridge.worker()
    final = bridge.state()
    original = bridge.client.get("/api/state")
    assert original.status_code == 200
    assert [item["id"] for item in final["demands"]] == [item["id"] for item in original.json["demands"]]
    assert len(bridge.recognizer.calls) == 1
    assert len(bridge.messenger.sends) == 1
    identifier = final["demands"][0]["id"]
    detail = bridge.client.get(PREFIX + "/matters/demand/" + identifier)
    assert detail.status_code == 200
    assert detail.json["source_batches"][0]["events"][0]["event_id"] == "bridge-event-1"


def test_bridge_keeps_operator_source_and_internal_authority_separate(bridge):
    assert bridge.client.get(PREFIX + "/state").status_code == 401
    assert bridge.client.get(PREFIX + "/state", headers=bridge.token("api")).status_code == 401
    assert bridge.client.post(PREFIX + "/controls", json={"_operator": {"id": "admin", "role": "admin"}},
                              headers=bridge.token("internal")).status_code == 401
    bridge.login()
    payload = {"scope_type": "global", "scope_id": "all", "paused": True, "reason": "核对执行范围"}
    assert bridge.client.post(PREFIX + "/controls", json=payload).status_code == 403
    assert bridge.client.post(PREFIX + "/controls", json=payload, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert bridge.post("/controls", payload).status_code == 200
    state = bridge.state()
    serialized = str(state)
    assert all(path.read_text(encoding="utf-8") not in serialized for path in bridge.credentials.values())


def test_bridge_global_control_blocks_and_resumes_the_original_worker(bridge):
    bridge.login()
    receipt = bridge.ingest()
    bridge.clock.advance(31)
    response = bridge.post("/controls", {"scope_type": "global", "scope_id": "all", "paused": True,
                                        "reason": "先暂停后由原始 worker 处理"})
    assert response.status_code == 200, response.text
    bridge.worker()
    assert bridge.store.get("batch", receipt["batch_id"])["state"] == "waiting"
    assert bridge.recognizer.calls == []
    assert bridge.messenger.sends == []

    response = bridge.post("/controls", {"scope_type": "global", "scope_id": "all", "paused": False,
                                        "reason": "恢复后重新评估"})
    assert response.status_code == 200, response.text
    assert bridge.recognizer.calls == []
    bridge.worker()
    assert bridge.store.get("batch", receipt["batch_id"])["state"] == "processed"
    assert len(bridge.store.list("demand")) == 1


def test_bridge_group_control_does_not_block_another_original_group(bridge):
    bridge.login()
    blocked = bridge.ingest()
    allowed = bridge.ingest(group="g2", sender="other")
    response = bridge.post("/controls", {"scope_type": "group", "scope_id": "g1", "paused": True,
                                        "reason": "暂停真实观测到的一个群"})
    assert response.status_code == 200, response.text
    bridge.clock.advance(31)
    bridge.worker()
    assert bridge.store.get("batch", blocked["batch_id"])["state"] == "waiting"
    assert bridge.store.get("batch", allowed["batch_id"])["state"] == "processed"
    assert [item["merchant_id"] for item in bridge.store.list("demand")] == ["other"]


def test_bridge_policy_preview_and_save_change_the_original_batch_window(bridge):
    bridge.login()
    receipt = bridge.ingest()
    current = bridge.state()["policies"]
    assert current["values"]["batch_seconds"] == bridge.service.settings.batch_seconds
    payload = {"expected_version": current["version"], "values": {"batch_seconds": 0}, "reason": "缩短原中台等待时间"}
    preview = bridge.post("/policies/preview", payload)
    assert preview.status_code == 200, preview.text
    assert bridge.service.settings.batch_seconds == 30
    assert bridge.recognizer.calls == []
    saved = bridge.post("/policies", payload)
    assert saved.status_code == 200, saved.text
    assert bridge.service.settings.batch_seconds == 0
    assert bridge.recognizer.calls == []
    bridge.worker()
    assert bridge.store.get("batch", receipt["batch_id"])["state"] == "processed"
    assert len(bridge.recognizer.calls) == 1
    assert bridge.post("/policies", payload).status_code == 409


def test_bridge_wecom_templates_save_to_management_only_without_running_pending_trade_work(bridge):
    route = PREFIX + "/settings/wecom-reply-templates"
    assert bridge.client.get(route).status_code == 401
    assert bridge.client.get(route, headers=bridge.token("api")).status_code == 401
    headers = bridge.login()
    defaults = bridge.client.get(route)
    assert defaults.status_code == 200
    assert set(defaults.json) == {"matched", "empty", "new_seller", "_version"}
    templates = {"matched": "查到：{group_result}{other_result}。", "empty": "查数：{group_result}{other_result}。"}
    payload = {**templates, "expected_version": defaults.json["_version"],
               "_operator": {"id": "local-admin", "role": "admin"}}
    assert bridge.client.put(route, json=payload).status_code == 403
    operator = {**payload, "_operator": {"id": "local-operator", "role": "operator"}}
    assert bridge.client.put(route, json=operator, headers=headers).status_code == 403
    assert bridge.client.get(route).json == defaults.json

    receipt = bridge.ingest()
    bridge.clock.advance(31)
    pending = bridge.store.actions()
    assert any(action["state"] == "queued" for action in pending)
    saved = bridge.client.put(route, json=payload, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json == {**templates, "new_seller": defaults.json["new_seller"], "_version": defaults.json["_version"] + 1}
    assert bridge.client.put(route, json=payload, headers=headers).status_code == 409
    assert bridge.client.get(route).json == saved.json

    management = bridge.application.extensions["workbench_bridge"].management
    changes = [item["data"] for item in management.evidence() if item["name"] == "wecom_reply_templates_changed"]
    assert len(changes) == 1
    assert changes[0]["operator"] == bridge.settings.operator_id + "/local-admin"
    assert changes[0]["before"] == defaults.json and changes[0]["after"] == saved.json
    assert bridge.store.get("batch", receipt["batch_id"])["state"] == "waiting"
    assert bridge.store.actions() == pending
    assert bridge.backend.queries == bridge.recognizer.calls == bridge.messenger.sends == []
    assert bridge.notifications.limits == bridge.hub.wakeups == []


def test_bridge_decision_updates_original_object_and_only_enqueues_followup(bridge):
    bridge.login()
    receipt = bridge.ingest()
    batch = bridge.store.get("batch", receipt["batch_id"])
    path = "/matters/batch/" + batch["id"] + "/decisions"
    payload = {"decision": "pause", "expected_version": batch["_version"], "reason": "核实原始消息再执行",
               "_operator": {"id": "local-operator", "role": "operator"}}
    response = bridge.post(path, payload)
    assert response.status_code == 200, response.text
    assert bridge.store.get("batch", batch["id"])["human_paused"] is True
    assert bridge.recognizer.calls == []
    assert bridge.messenger.sends == []
    assert any(item["kind"] == "orchestrator" and item["state"] == "queued" for item in bridge.store.actions())
    assert bridge.notifications.limits and all(limit == 0 for limit in bridge.notifications.limits)
    assert bridge.post(path, payload).status_code == 409


def test_bridge_inspects_unknown_actions_without_resending_and_requires_proof_before_retry(bridge):
    bridge.login()
    key = "bridge-unknown-message"
    bridge.store.queue(key, "message", "notice", {"conversation_id": "g1", "group_id": "g1", "merchant_id": "buyer",
                        "text": "待核对消息", "entries": [], "followup": False}, group_id="g1", merchant_id="buyer")
    bridge.store.settle(key, "unknown", {"state": "unknown"})
    action = bridge.store.action(key)
    path = "/matters/action/" + key
    retry = {"decision": "retry", "expected_version": action["_version"], "reason": "不能绕过未知状态"}
    assert bridge.post(path + "/decisions", retry).status_code == 409
    inspected = bridge.post(path + "/inspect", {"expected_version": action["_version"], "reason": "向原消息适配器核对"})
    assert inspected.status_code == 200, inspected.text
    assert bridge.store.action(key)["state"] == "unknown"
    assert bridge.messenger.sends == []

    bridge.messenger.inspection = {"state": "blocked", "definitely_not_sent": True, "reason": "原适配器证明未发送"}
    action = bridge.store.action(key)
    inspected = bridge.post(path + "/inspect", {"expected_version": action["_version"], "reason": "重新取得明确证据"})
    assert inspected.status_code == 200, inspected.text
    blocked = bridge.store.action(key)
    assert blocked["state"] == "blocked"
    retried = bridge.post(path + "/decisions", {"decision": "retry", "expected_version": blocked["_version"],
                                               "reason": "依据未发送证明排队重试"})
    assert retried.status_code == 200, retried.text
    assert bridge.store.action(key)["state"] == "queued"
    assert bridge.messenger.sends == []


@pytest.mark.parametrize("path,payload", [
    ("messages", {"text": "求购", "sender_id": "M01", "group_id": "G01", "account_id": "A01"}),
    ("catalog", {"products": []}),
    ("advance", {"seconds": 31}),
    ("run", {}),
    ("scenes", {"scenario_id": "empty"}),
])
def test_non_sandbox_bridge_rejects_all_simulation_writes(bridge, path, payload):
    bridge.login()
    before = bridge.service.state()
    products = copy.deepcopy(bridge.backend.products)
    response = bridge.post("/simulation/" + path, payload)
    assert response.status_code == 400, response.text
    assert bridge.service.state() == before
    assert bridge.backend.products == products
    assert bridge.hub.wakeups == []


def test_real_buyer_authentication_cannot_be_replaced_with_a_synthetic_viewer(bridge):
    bridge.login()
    demand = bridge.buy()
    path = PREFIX + "/buyer/results/" + demand["result_id"]
    for suffix in ("?viewer_id=buyer", "?viewer=buyer", "?viewer_id=M01"):
        assert bridge.client.get(path + suffix).status_code in {401, 403}
    assert bridge.client.get(path, headers={"Authorization": "Bearer forged-viewer"}).status_code in {401, 403}
    response = bridge.client.get(path, headers={"Authorization": "Bearer buyer"})
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json["products"]] == ["p1"]
    assert bridge.client.get(PREFIX + "/buyer/goods/p1?viewer_id=buyer").status_code in {401, 403}


def test_bridge_state_does_not_fake_confirm_the_real_autoloop_outbox(bridge):
    bridge.login()
    bridge.ingest()
    bridge.state()
    pending = [item for item in bridge.store.actions() if item["kind"] == "orchestrator"]
    assert pending and all(item["state"] == "queued" for item in pending)
    assert bridge.hub.emitted == []
    bridge.clock.advance(31)
    result = bridge.application.extensions["dispatcher"].flush()
    assert result["submitted"] == len(pending)
    assert len(bridge.hub.emitted) == len(pending)
    assert all(bridge.store.action(item["action_key"])["state"] == "submitted" for item in pending)
    assert bridge.recognizer.calls == []


def test_bridge_tracks_the_existing_sandbox_and_old_route_resets(runtime_app):
    context = runtime_app
    client, runtime = context["client"], context["runtime"]
    attach_model(runtime)
    assert input_message(context).status_code == 202
    assert run_ready(context).status_code == 200
    original = client.get(PREFIX + "/state")
    assert original.status_code == 200, original.text
    assert original.json["scope"] == runtime.store.scope
    assert len(original.json["demands"]) == 1
    assert original.json["synthetic"] is True
    previous_scope = runtime.store.scope

    response = client.post("/api/sandbox/reset", headers=context["csrf"], json={"run_id": "bridge-existing-reset", "fixture": {}})
    assert response.status_code == 200
    latest = client.get(PREFIX + "/state")
    assert latest.status_code == 200, latest.text
    assert latest.json["scope"] == runtime.store.scope != previous_scope
    assert latest.json["demands"] == []
    assert latest.json["batches"] == []
    assert context["application"].extensions["workbench_bridge"].store.scope == runtime.store.scope


def test_sandbox_bridge_run_uses_original_hub_instead_of_direct_business_execution(runtime_app, monkeypatch):
    context = runtime_app
    emitted = []

    def emit(event):
        emitted.append(copy.deepcopy(event))
        return {"id": event["id"], "status": "accepted"}

    monkeypatch.setattr(context["hub"], "emit", emit, raising=False)
    transport = attach_model(context["runtime"])
    assert input_message(context).status_code == 202
    context["runtime"].clock.advance(31)
    response = context["client"].post(PREFIX + "/simulation/run", headers=context["csrf"], json={})
    assert response.status_code == 200, response.text
    assert context["hub"].wakeups
    assert emitted
    assert all(action["state"] == "submitted" for action in context["runtime"].store.actions() if action["kind"] == "orchestrator")
    assert transport.calls == []
    assert context["runtime"].store.list("demand") == []


def test_original_sandbox_reset_preserves_worker_controls_without_a_workbench_refresh(runtime_app):
    context = runtime_app
    client, runtime = context["client"], context["runtime"]
    current = client.get(PREFIX + "/state")
    assert current.status_code == 200, current.text
    saved = client.post(PREFIX + "/policies", headers=context["csrf"], json={
        "expected_version": current.json["policies"]["version"], "values": {"batch_seconds": 0},
        "reason": "原sandbox切换运行后保留同一管理策略"})
    assert saved.status_code == 200, saved.text
    control = {"scope_type": "global", "scope_id": "all", "paused": True, "reason": "跨运行保留暂停"}
    assert client.post(PREFIX + "/controls", headers=context["csrf"], json=control).status_code == 200

    reset = client.post("/api/sandbox/reset", headers=context["csrf"], json={"run_id": "bridge-paused-reset", "fixture": {}})
    assert reset.status_code == 200
    transport = attach_model(runtime)
    assert input_message(context).status_code == 202
    runtime.clock.advance(31)
    assert run_ready(context).status_code == 200
    assert runtime.active["service"].settings.batch_seconds == 0
    assert runtime.store.list("demand") == []
    assert transport.calls == []
    assert all(batch["state"] == "waiting" for batch in runtime.store.list("batch"))

    resumed = client.post(PREFIX + "/controls", headers=context["csrf"], json={**control, "paused": False})
    assert resumed.status_code == 200, resumed.text
    assert run_ready(context, run_id="102").status_code == 200
    assert len(runtime.store.list("demand")) == 1
    assert transport.calls


def reserve_sale(bridge):
    publication = bridge.store.put("publication", "bridge-linked-publication", {
        "merchant_id": "seller", "group_id": "g1", "state": "linked", "filters": {"model": "iPhone 14"},
        "product_ids": ["p1"], "sold_quantity": 0})
    bridge.service._sold({"publication_id": publication["id"], "all_sold": True},
        {"merchant_id": "seller", "events": [{"event_id": "bridge-sale-source"}]}, "bridge-sale-reservation")
    action = next(item for item in bridge.store.actions() if item["kind"] == "backend")
    assert bridge.store.get("inventory_reservation", action["action_key"])
    assert bridge.backend.executions == []
    return action


@pytest.mark.parametrize("failure", [IntegrationUnavailable, PermissionError, ValueError, TimeoutError, ConnectionError])
def test_sale_preflight_unavailable_never_executes_the_old_reserved_sale(bridge, monkeypatch, failure):
    action = reserve_sale(bridge)
    inventory = copy.deepcopy(bridge.backend.products)

    def unavailable(*arguments, **keywords):
        raise failure("authoritative inventory cannot currently be verified")

    monkeypatch.setattr(bridge.backend, "query_goods", unavailable)
    bridge.service._dispatch()
    assert bridge.backend.executions == []
    assert bridge.backend.products == inventory
    assert bridge.store.action(action["action_key"])["state"] in {"queued", "blocked"}


def test_changed_inventory_blocks_queued_all_sold_without_clearing_new_stock(bridge):
    action = reserve_sale(bridge)
    bridge.backend.products[0].update(quantity=9, version=2)
    inventory = copy.deepcopy(bridge.backend.products)
    bridge.service._dispatch()
    assert bridge.backend.executions == []
    assert bridge.backend.products == inventory
    blocked = bridge.store.action(action["action_key"])
    assert blocked["state"] == "blocked"
    assert blocked["outcome"]["definitely_not_executed"] is True
    assert any(item["subject_id"] == action["action_key"] for item in bridge.store.list("issue"))


@pytest.mark.parametrize("state", ["unknown", "submitted"])
def test_changed_inventory_never_replays_a_sale_that_is_already_submitted_or_unknown(bridge, state):
    action = reserve_sale(bridge)
    bridge.store.settle(action["action_key"], state, {"state": state})
    bridge.backend.products[0].update(quantity=9, version=2)
    inventory = copy.deepcopy(bridge.backend.products)
    bridge.service._dispatch()
    assert bridge.backend.executions == []
    assert bridge.backend.products == inventory
    assert bridge.store.action(action["action_key"])["state"] == state


def test_real_wechat_identity_mapping_remains_usable_by_the_original_worker(bridge, monkeypatch):
    resolutions = []

    def resolve_member(wechat_id, group_id):
        resolutions.append((wechat_id, group_id))
        if wechat_id != "wx-buyer" or group_id != "g1":
            return {"approved": False}
        return {"approved": True, "merchant_id": "buyer"}

    monkeypatch.setattr(bridge.backend, "resolve_member", resolve_member)
    bridge.login()
    bridge.ingest(sender="wx-buyer")
    bridge.clock.advance(31)
    bridge.worker()
    demand = bridge.store.list("demand")[0]
    assert demand["merchant_id"] == "buyer"
    assert demand["result_id"]
    assert demand["match_quantity"] == 3
    assert len(bridge.messenger.sends) == 1
    assert ("wx-buyer", "g1") in resolutions
    assert ("buyer", "g1") not in resolutions
    observed = bridge.state()
    assert observed["demands"][0]["id"] == demand["id"]
    assert observed["demands"][0]["effective_paused"] is False


def test_sandbox_sale_reservation_includes_stock_aliases_outside_the_publication_group(runtime_app):
    context = runtime_app
    runtime = context["runtime"]
    state, service = runtime.active["state"], runtime.active["service"]
    primary = sandbox_product("P-SALE", stock="SHARED-STOCK")
    mirror = sandbox_product("P-MIRROR", group="G02", stock="SHARED-STOCK")
    state.mutate({"products": [primary, mirror]})
    publication = runtime.store.put("publication", "sandbox-linked-sale", {
        "merchant_id": "M03", "group_id": "G01", "state": "linked", "filters": {"model": "iPhone 15 Pro"},
        "product_ids": ["P-SALE"], "sold_quantity": 0})
    service._sold({"publication_id": publication["id"], "all_sold": True},
        {"merchant_id": "M03", "events": [{"event_id": "sandbox-sale-source"}]}, "sandbox-alias-sale")
    action = next(item for item in runtime.store.actions() if item["kind"] == "backend")
    state.mutate({"products": {"upsert": [{"id": "P-MIRROR", "quantity": 9, "version": 2}]}})
    inventory = copy.deepcopy(state.snapshot()["products"])

    service._dispatch()
    assert state.snapshot()["products"] == inventory
    assert state.snapshot()["operations"] == []
    blocked = runtime.store.action(action["action_key"])
    assert blocked["state"] == "blocked"
    assert blocked["attempts"] == 0
    assert blocked["outcome"]["definitely_not_executed"] is True


def test_bridge_state_compacts_existing_large_model_trace_without_erasing_original_evidence(runtime_app):
    context = runtime_app
    runtime = context["runtime"]
    raw_prompt = "ORIGINAL_MODEL_PROMPT_" + "x" * (2 * 1024 * 1024)
    runtime.record("model_request", {"batch_id": "historic-batch", "model": "offline-model", "prompt": raw_prompt})
    original = runtime.evidence.rows(runtime.run_id)
    assert any(row.get("prompt") == raw_prompt for row in original)

    response = context["client"].get(PREFIX + "/state")
    assert response.status_code == 200, response.text[:1000]
    assert len(response.data) < 2 * 1024 * 1024
    assert "ORIGINAL_MODEL_PROMPT_" not in response.text
    compact = next(row for row in response.json["trace"] if row.get("batch_id") == "historic-batch")
    assert compact["kind"] == "model_request"
    assert compact["model"] == "offline-model"
    assert runtime.evidence.rows(runtime.run_id) == original


def test_sale_preflight_checks_every_queued_action_when_the_first_hundred_become_blocked(bridge, monkeypatch):
    first = reserve_sale(bridge)
    for number in range(1, 101):
        bridge.service._sold({"publication_id": first["payload"]["publication_id"], "all_sold": True},
            {"merchant_id": "seller", "events": [{"event_id": "sale-overflow-source-" + str(number)}]},
            "sale-overflow-reservation-" + str(number))
    actions = [action for action in bridge.store.actions() if action["kind"] == "backend"]
    assert len(actions) == 101
    assert all(action["state"] == "queued" for action in actions)
    inventory = copy.deepcopy(bridge.backend.products)
    checked = []

    def unavailable(*arguments, **keywords):
        checked.append((arguments, keywords))
        raise IntegrationUnavailable("all authoritative sale snapshots are temporarily unavailable")

    monkeypatch.setattr(bridge.backend, "query_goods", unavailable)
    bridge.service._dispatch()
    assert len(checked) == 101
    assert bridge.backend.executions == []
    assert bridge.backend.products == inventory
    for reserved in actions:
        current = bridge.store.action(reserved["action_key"])
        assert current["state"] == "blocked"
        assert current["attempts"] == 0
        assert current["outcome"]["definitely_not_executed"] is True


@pytest.mark.parametrize("state,decision,held", [
    (state, "cancel", False) for state in ("unknown", "submitted", "executing", "confirmed")
] + [
    (state, "resume" if state in {"unknown", "confirmed"} else "continue", True)
    for state in ("unknown", "submitted", "executing", "confirmed")
] + [
    (state, "retry", False) for state in ("unknown", "submitted", "executing", "confirmed")
])
def test_original_decision_api_cannot_bypass_managed_uncertain_action_guards(bridge, state, decision, held):
    bridge.login()
    key = "managed-original-action"
    bridge.store.queue(key, "message", "notice", {"conversation_id": "g1", "group_id": "g1", "merchant_id": "buyer",
                        "text": "必须沿用同一动作状态保护", "entries": [], "followup": False}, group_id="g1", merchant_id="buyer")
    proof = {"definitely_not_sent": True, "reason": "即使残留旧证明也不能改写当前已提交状态"} if decision == "retry" else {}
    if state == "executing":
        bridge.store.settle(key, "queued", proof)
        assert bridge.store.claim(key)
    else:
        bridge.store.settle(key, state, proof)
    if held:
        bridge.store.put("action_hold", key, {"state": "active", "reason": "既有事项人工暂停"})
    original = bridge.store.action(key)
    original_hold = bridge.store.get("action_hold", key)
    assert original["state"] == state

    response = bridge.client.post("/api/matters/action/" + key + "/decisions", headers=bridge.csrf,
        json={"decision": decision, "expected_version": original["_version"], "reason": "原API必须遵守共享的动作门禁"})
    assert response.status_code == 409, response.text
    assert bridge.store.action(key) == original
    assert bridge.store.get("action_hold", key) == original_hold
    assert bridge.messenger.sends == []


def test_alliance_onsale_unconfigured_reports_disabled(bridge):
    bridge.login()
    response = bridge.client.get(PREFIX + "/alliance-onsale")
    assert response.status_code == 200, response.text
    payload = response.json
    assert payload["enabled"] is False and payload["available"] is False
    assert payload["total_rows"] == 0 and payload["rows"] == [] and payload["truncated"] is False


def test_alliance_onsale_lists_decoded_pool_rows(bridge):
    class FakePool:
        calls = []

        def trade_groups(self):
            return {"catalog-a": {"group_id": "catalog-a", "group_name": "侠客联盟麒麟贸易群"}}

        def list_rows(self, *, limit=1000, offset=0, group_id=None, group_names=(), active_only=False):
            self.calls.append((limit, offset, group_id, tuple(group_names), active_only))
            return {"source": "alliance_onsale", "dataset_id": "alliance-onsale-v1", "available": True,
                    "complete": True, "observed_at": 1000.0, "refreshed_at": 1000.0, "total_rows": 1,
                    "rows": [{"id": "2001", "seller_uid": "77", "price_fen": 280000, "price": 2800.0,
                              "title": "iPhone 15 Pro 256G 黑色 靓机", "raw_text": "",
                              "extracted": {"brand": "Apple", "model": "iPhone 15 Pro", "capacity": "256G",
                                            "color": "黑色", "condition": "靓机"},
                              "extraction_source": "model", "source": "external_view", "refreshed_at": 1000.0,
                              "seller_group_id": "catalog-a", "seller_group_name": "侠客联盟麒麟贸易群",
                              "seller_group_state": 1, "seller_active_flag": 1, "seller_join_type": 1,
                              "seller_joined_time": "", "seller_left_time": ""}],
                    "limit": limit, "offset": offset, "truncated": False, "last_error": ""}

    class FakeRecall:
        pool = FakePool()

    bridge.service.alliance_recall = FakeRecall()
    route = {"scope": bridge.service.store.scope, "account_id": "fixture", "binding_id": "binding", "group_id": "R:a"}
    entries = [{"route": route, "name": "侠客联盟麒麟贸易群"},
               {"route": {**route, "group_id": "R:b"}, "name": "测试群"},
               {"route": {**route, "group_id": "R:c"}, "name": "未授权"}]
    whitelist = WeComGroupWhitelist(bridge.service.store, bridge.service.clock, "production", lambda: entries)
    bridge.service.group_whitelist = whitelist
    initial = whitelist.snapshot()
    whitelist.save({"expected_version": initial["version"], "route_revision": initial["route_revision"],
                    "selections": [{"route": entry["route"], "category": "off" if entry == entries[2] else "production"}
                                   for entry in entries]}, "test")
    bridge.login()
    path = PREFIX + "/alliance-onsale"
    configured = bridge.client.get(PREFIX + "/wecom-group-whitelist").json["routes"]
    assert {row["route"]["group_id"]: row["trade_group_id"] for row in configured if "trade_group_id" in row} == {
        "R:a": "catalog-a", "R:b": None}
    chooser = bridge.client.get(path).json
    assert not chooser["rows"] and {entry["group_id"] for entry in chooser["groups"]} == {"R:a", "R:b"}
    assert not bridge.client.get(path + "?group_id=R:b").json["available"]
    assert bridge.client.get(path + "?group_id=R:c").status_code == 403
    assert not FakePool.calls
    response = bridge.client.get(path + "?group_id=R:a")
    assert response.status_code == 200, response.text
    payload = response.json
    assert payload["enabled"] is True and payload["available"] is True
    assert payload["total_rows"] == 1
    assert payload["rows"][0]["price"] == 2800.0
    assert payload["rows"][0]["extracted"]["model"] == "iPhone 15 Pro"
    assert payload["rows"][0]["seller_group_name"] == "侠客联盟麒麟贸易群"
    assert FakePool.calls == [(1000, 0, "catalog-a", ("侠客联盟麒麟贸易群",), True)]


def test_alliance_onsale_uses_explicit_test_group_catalog_mapping(bridge):
    bridge.service.alliance_recall = Mock()
    pool = bridge.service.alliance_recall.pool
    pool.trade_groups.return_value = {
        "catalog-qilin": {"group_id": "catalog-qilin", "group_name": "侠客联盟麒麟贸易群", "group_binding": "b1"},
        "catalog-kunpeng": {"group_id": "catalog-kunpeng", "group_name": "侠客联盟鲲鹏贸易群", "group_binding": "b2"},
    }
    pool.list_rows.return_value = {"available": True, "rows": [{"seller_group_name": "侠客联盟麒麟贸易群"}]}
    route = {"scope": bridge.service.store.scope, "account_id": "fixture", "binding_id": "binding",
             "group_id": "R:test"}
    entries = [
        {"route": route, "name": "222测试群", "binding_revision": "v1"},
        {"route": {**route, "group_id": "R:kunpeng"}, "name": "侠客联盟鲲鹏贸易群", "binding_revision": "v1"},
    ]
    bridge.service.group_whitelist = WeComGroupWhitelist(bridge.store, bridge.clock, "production", lambda: entries,
                                                         native=True)
    bridge.login()
    path = PREFIX + "/wecom-group-whitelist"
    initial = bridge.client.get(path).json
    assert all(row["catalog_group_id"] == "" for row in initial["routes"])
    payload = {
        "expected_version": initial["version"], "route_revision": initial["route_revision"],
        "selections": [
            {"route": route, "category": "test", "catalog_group_id": "unknown"},
            {"route": entries[1]["route"], "category": "production"},
        ]}
    assert bridge.client.put(path, headers=bridge.csrf, json=payload).status_code == 409
    payload["selections"][0]["catalog_group_id"] = "catalog-qilin"
    saved = bridge.client.put(path, headers=bridge.csrf, json=payload)
    assert saved.status_code == 200, saved.text
    configured = bridge.client.get(path).json
    assert saved.json == configured
    rows = {row["route"]["group_id"]: row for row in configured["routes"]}
    assert rows["R:test"]["catalog_group_id"] == "catalog-qilin"
    assert rows["R:test"]["trade_group_id"] == "catalog-qilin"
    assert rows["R:kunpeng"]["catalog_group_id"] == ""
    assert rows["R:kunpeng"]["trade_group_id"] == "catalog-kunpeng"
    assert {catalog["id"]: catalog["name"] for catalog in configured["catalogs"]} == {
        "catalog-qilin": "侠客联盟麒麟贸易群", "catalog-kunpeng": "侠客联盟鲲鹏贸易群"}

    response = bridge.client.get(PREFIX + "/alliance-onsale?group_id=R:test")
    assert response.status_code == 200, response.text
    payload = response.json
    assert payload["rows"][0]["seller_group_name"] == "侠客联盟麒麟贸易群"
    selected = next(group for group in payload["groups"] if group["group_id"] == "R:test")
    assert selected["name"] == "222测试群" and selected["trade_group_name"] == "侠客联盟麒麟贸易群"
    pool.list_rows.assert_called_once_with(limit=1000, offset=0, group_id="catalog-qilin",
                                           group_names=("侠客联盟麒麟贸易群",), active_only=True)


def test_alliance_onsale_rejects_invalid_query_arguments(bridge):
    bridge.login()
    assert bridge.client.get(PREFIX + "/alliance-onsale?group_id=x").status_code == 400
    assert bridge.client.get(PREFIX + "/alliance-onsale?limit=abc").status_code == 400
    assert bridge.client.get(PREFIX + "/alliance-onsale?limit=0").status_code == 400
    assert bridge.client.get(PREFIX + "/alliance-onsale?offset=-1").status_code == 400
