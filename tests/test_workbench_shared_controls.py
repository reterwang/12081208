"""Shared trade execution hooks, exercised without a bridge or network service."""
import copy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.sandbox_runtime import SandboxRuntime
from middle_platform.store import TradeConflict, TradeStore
from middle_platform.workbench_runtime import WorkbenchRuntime, WorkbenchTradeService
from tests.test_trade_business import Backend, Clock, Messenger, Recognizer, product


class ControlDouble:
    synthetic = False

    def __init__(self):
        self.blocked = set()
        self.global_pause = False
        self.selected_group = None
        self.dispatches = []
        self.reservations = []
        self.bindings = []
        self.reassess = False

    def bind(self, service):
        self.service = service
        self.bindings.append(service)
        service.workbench_control = self
        service.runtime = self
        service.store.action_guard = self.action_allowed

    def group_allowed(self, group):
        return not self.global_pause and group not in self.blocked

    def demand_group(self, demand):
        group = demand.get("group_id", "") if self.selected_group is None else self.selected_group
        return group if self.group_allowed(group) else ""

    def action_allowed(self, action):
        return self.group_allowed(action.get("group_id", ""))

    def pending_input(self, service, merchant_id):
        return WorkbenchTradeService._pending_input(service, merchant_id)

    def followups(self, service):
        return WorkbenchTradeService._followups(service)

    def next_window(self, service):
        return WorkbenchTradeService._next_window(service)

    def before_dispatch(self, service):
        self.dispatches.append(service)
        if self.reassess:
            WorkbenchTradeService._reassess_messages(service)

    def reserve_sale(self, key, payload, products, snapshot):
        assert self.service.store.action(key) is None
        self.reservations.append(copy.deepcopy((key, payload, products, snapshot)))

    def policy(self):
        return {"version": 1}


@pytest.fixture(autouse=True)
def prohibit_external_calls(monkeypatch):
    def forbidden(*arguments, **keywords):
        raise AssertionError("shared-control acceptance must not contact services or read secrets")

    monkeypatch.setattr("urllib.request.urlopen", forbidden)
    monkeypatch.setattr("urllib.request.build_opener", forbidden)
    monkeypatch.setattr("middle_platform.contracts.read_secret", forbidden)


@pytest.fixture
def trade(tmp_path):
    clock = Clock()
    settings = Settings(scope="shared-controls", data_dir=str(tmp_path), send_enabled=True)
    store = TradeStore(tmp_path / "trade.sqlite3", settings.scope, clock=clock)
    backend, messenger, recognizer = Backend(), Messenger(), Recognizer()
    service = TradeService(store, backend, messenger, recognizer, settings, clock=clock)
    context = SimpleNamespace(clock=clock, store=store, backend=backend, messenger=messenger, recognizer=recognizer,
                              service=service, manager=ControlDouble(), serial=0)

    def ingest(text, intents=None, *, group="g1", conversation=None, sender="buyer", event_type="wechat.message"):
        context.serial += 1
        if intents is not None:
            recognizer.plans[text] = intents if isinstance(intents, list) else [intents]
        return service.ingest({"event_id": "shared-" + str(context.serial), "scope": store.scope, "type": event_type,
                               "conversation_id": group if conversation is None else conversation, "group_id": group,
                               "sender_id": sender, "occurred_at": clock(), "direction": "in",
                               "content": {"text": text, "media": []}})

    def buy(*, group="g1", conversation=None):
        ingest("明确求购", {"intent": "buy", "filters": {"model": "iPhone 14"}, "quantity": 5},
               group=group, conversation=conversation)
        clock.advance(31)
        service.run({"_rule": "trade-events", "_run_id": "shared-buy", "events": []})
        return store.list("demand")[0]

    context.ingest = ingest
    context.buy = buy
    return context


def test_unbound_default_service_and_store_keep_original_execution(trade):
    assert trade.service.workbench_control is None
    assert trade.store.action_guard is None
    demand = trade.buy()
    assert demand["state"] == "active"
    assert len(trade.messenger.sends) == 1
    assert trade.store.actions(("confirmed",))


def test_guard_filters_before_due_limit_without_starving_allowed_work(trade):
    for number in range(100):
        trade.store.queue("a-blocked-" + str(number).zfill(3), "message", "matter", {}, group_id="g1")
    trade.store.queue("z-allowed", "message", "matter", {}, group_id="g2")
    trade.store.action_guard = lambda action: action["group_id"] == "g2"
    assert [action["action_key"] for action in trade.store.due(("message",), limit=1)] == ["z-allowed"]
    assert len(trade.store.actions(("queued",))) == 101


def test_claim_rechecks_guard_inside_transaction_after_due_selection(trade):
    trade.store.queue("guarded", "message", "matter", {}, group_id="g1")
    assert [action["action_key"] for action in trade.store.due()] == ["guarded"]
    checks = []

    def deny(action):
        checks.append((action["action_key"], trade.store._local.connection is not None))
        return False

    trade.store.action_guard = deny
    assert trade.store.claim("guarded") is None
    assert checks == [("guarded", True)]
    assert trade.store.action("guarded")["attempts"] == 0
    assert trade.store.action("guarded")["state"] == "queued"


def test_guarded_expired_execution_still_becomes_unknown_and_can_be_reconciled(trade):
    trade.store.queue("leased", "message", "matter", {}, group_id="g1")
    assert trade.store.claim("leased", lease_seconds=1)["attempts"] == 1
    trade.store.action_guard = lambda action: False
    trade.clock.advance(2)
    assert trade.store.claim("leased") is None
    assert trade.store.action("leased")["state"] == "unknown"
    assert trade.store.settle("leased", "confirmed", {"state": "confirmed", "receiver_visible": False})
    assert trade.store.action("leased")["state"] == "confirmed"


def test_original_trade_events_run_collects_paused_input_then_resumes_same_batch(trade):
    trade.manager.bind(trade.service)
    trade.manager.blocked.add("g1")
    received = trade.ingest("明确求购", {"intent": "buy", "filters": {"model": "iPhone 14"}, "quantity": 5})
    trade.clock.advance(31)
    trade.service.run({"_rule": "trade-events", "_run_id": "original-internal-path", "events": []})
    batch = trade.store.get("batch", received["batch_id"])
    assert batch["state"] == "waiting"
    assert batch["events"][0]["content"]["text"] == "明确求购"
    assert not trade.store.list("demand")
    assert not trade.recognizer.calls
    assert not trade.messenger.sends
    trade.manager.blocked.clear()
    trade.service.run({"_rule": "trade-events", "_run_id": "original-internal-resume", "events": []})
    assert trade.store.get("batch", batch["id"])["state"] == "processed"
    assert len(trade.store.list("demand")) == 1
    assert len(trade.messenger.sends) == 1


def test_refresh_uses_selected_authorized_group_and_skips_fully_blocked_demand(trade):
    demand = trade.buy()
    trade.manager.bind(trade.service)
    trade.manager.blocked.add("g1")
    before = trade.store.get("demand", demand["id"])
    queries = len(trade.backend.queries)
    trade.service._refresh(before, initial=False)
    assert len(trade.backend.queries) == queries
    assert trade.store.get("demand", demand["id"]) == before
    trade.manager.selected_group = "g2"
    trade.service._refresh(before, initial=False)
    refreshed = trade.store.get("demand", demand["id"])
    result = trade.store.get("result", refreshed["result_id"])
    assert result["preferred_group_id"] == "g2"
    assert len(trade.backend.queries) == queries + 1


def test_private_demand_refresh_is_allowed_without_fabricated_group_and_obeys_global_pause(trade):
    trade.manager.bind(trade.service)
    demand = trade.buy(group="", conversation="private:buyer")
    result = trade.store.get("result", demand["result_id"])
    assert result["preferred_group_id"] == ""
    assert trade.messenger.sends[0][0]["conversation_id"] == "private:buyer"
    queries = len(trade.backend.queries)
    trade.manager.global_pause = True
    trade.service._refresh(demand, initial=False)
    assert len(trade.backend.queries) == queries


@pytest.mark.parametrize("reference_required", [False, True])
def test_both_publication_link_paths_skip_disallowed_group_before_backend_lookup(trade, reference_required):
    trade.manager.bind(trade.service)
    trade.manager.blocked.add("g1")
    publication = {"id": "publication", "group_id": "g1", "reference_required": reference_required}
    if reference_required:
        trade.service._link_reference_publication(publication)
    trade.service._link_publication(publication)
    assert not trade.backend.queries
    assert not trade.messenger.sends
    assert not trade.store.list("issue")


def test_pending_input_handles_identity_unavailability_without_stopping_other_work(trade, monkeypatch):
    trade.manager.bind(trade.service)
    trade.ingest("未识别输入")
    monkeypatch.setattr(trade.backend, "resolve_member", Mock(side_effect=IntegrationUnavailable("identity unavailable")))
    assert trade.service._pending_input("buyer") is False


@pytest.mark.parametrize("group,conversation", [("g1", "g1"), ("", "private:buyer")])
def test_shared_followups_support_24_hour_policy_and_fall_back_when_private_lookup_is_unavailable(trade, monkeypatch, group, conversation):
    trade.manager.bind(trade.service)
    trade.service.settings = replace(trade.service.settings, aggregate_seconds=1, followup_end_hour=24)
    trade.buy(group=group, conversation=conversation)
    trade.backend.products = [product()]
    trade.ingest("货盘更新", event_type="catalog.changed")
    trade.service.run({"events": []})
    monkeypatch.setattr(trade.backend, "can_private_message", Mock(side_effect=IntegrationUnavailable("private unavailable")))
    trade.clock.advance(2)
    trade.service.run({"events": []})
    followups = [payload for payload, key in trade.messenger.sends if payload["followup"]]
    assert len(followups) == 1
    assert followups[0]["conversation_id"] == conversation
    assert followups[0]["group_id"] == group
    assert trade.service._next_window() == trade.clock()


def test_before_dispatch_reassesses_current_content_without_claiming_synthetic_production_evidence(trade):
    demand = trade.buy()
    trade.manager.bind(trade.service)
    trade.manager.reassess = True
    trade.service._message("stale-reply", demand, "g1", "旧待发送内容", entries=[{"demand_id": demand["id"], "tokens": [],
                                                                            "condition_version": demand["condition_version"]}])
    trade.service._dispatch()
    assert trade.manager.dispatches == [trade.service]
    superseded = trade.store.action("stale-reply")
    assert superseded["state"] == "cancelled"
    assert superseded["outcome"]["synthetic"] is False
    evidence = next(entry for entry in trade.store.evidence() if entry["name"] == "queued_message_reassessed")
    assert evidence["source"] == "platform_snapshot"
    assert evidence["data"]["synthetic"] is False
    assert len(trade.messenger.sends) == 2
    assert "旧待发送内容" not in trade.messenger.sends[-1][0]["text"]


@pytest.mark.parametrize("failure", [IntegrationUnavailable("inventory unavailable"), PermissionError("permission denied"), TimeoutError("query timed out")])
def test_queued_summary_is_blocked_without_send_when_current_inventory_cannot_be_verified(trade, monkeypatch, failure):
    demand = trade.buy()
    trade.manager.bind(trade.service)
    trade.manager.reassess = True
    trade.service._message("unverified-reply", demand, "g1", "旧货盘摘要", entries=[{
        "demand_id": demand["id"], "tokens": [], "condition_version": demand["condition_version"]}])
    monkeypatch.setattr(trade.backend, "query_goods", Mock(side_effect=failure))
    trade.service._dispatch()
    action = trade.store.action("unverified-reply")
    assert action["state"] == "blocked"
    assert action["attempts"] == 0
    assert action["outcome"]["definitely_not_sent"] is True
    assert action["outcome"]["synthetic"] is False
    assert len(trade.messenger.sends) == 1
    assert any(issue["kind"] == "action" and issue["subject_id"] == action["action_key"]
               and issue["reason"] == "message_reassessment_unavailable" for issue in trade.store.list("issue"))


@pytest.mark.parametrize("bound", [False, True])
def test_followup_inventory_failure_does_not_allocate_quota_or_queue_stale_summary(trade, monkeypatch, bound):
    if bound:
        trade.manager.bind(trade.service)
    trade.service.settings = replace(trade.service.settings, aggregate_seconds=1)
    demand = trade.buy()
    trade.backend.products = [product()]
    assert trade.service._refresh(demand, initial=False) is True
    trade.clock.advance(2)
    before = trade.store.get("demand", demand["id"])
    monkeypatch.setattr(trade.backend, "query_goods", Mock(side_effect=IntegrationUnavailable("current permissions unavailable")))
    trade.service._followups()
    after = trade.store.get("demand", demand["id"])
    assert after["quota"] == before["quota"] == {}
    assert after["unanswered"] == before["unanswered"] == 0
    assert not after.get("pending_notification")
    assert not trade.store.list("quota_reservation")
    assert not [action for action in trade.store.actions() if action["payload"].get("followup")]
    assert len(trade.messenger.sends) == 1


def test_revalidation_covers_later_queued_summaries_after_the_first_hundred_are_blocked(trade, monkeypatch):
    original = trade.buy()
    trade.manager.bind(trade.service)
    trade.manager.reassess = True
    for number in range(101):
        demand = trade.store.put("demand", "bulk-demand-" + str(number), {**original, "id": "bulk-demand-" + str(number)})
        trade.service._message("bulk-reply-" + str(number).zfill(3), demand, "g1", "旧货盘摘要", entries=[{
            "demand_id": demand["id"], "tokens": [], "condition_version": demand["condition_version"]}])
    monkeypatch.setattr(trade.backend, "query_goods", Mock(side_effect=IntegrationUnavailable("inventory unavailable")))
    trade.service._dispatch()
    summaries = [action for action in trade.store.actions() if action["action_key"].startswith("bulk-reply-")]
    assert len(summaries) == 101
    assert all(action["state"] == "blocked" and action["attempts"] == 0 for action in summaries)
    assert all(action["outcome"]["definitely_not_sent"] is True for action in summaries)
    assert len(trade.messenger.sends) == 1


def test_queued_followup_revalidation_failure_releases_existing_quota_without_sending(trade, monkeypatch):
    trade.manager.bind(trade.service)
    trade.manager.reassess = True
    trade.service.settings = replace(trade.service.settings, aggregate_seconds=1)
    demand = trade.buy()
    trade.backend.products = [product()]
    assert trade.service._refresh(demand, initial=False) is True
    trade.clock.advance(2)
    queued = trade.service._followups()
    assert len(queued) == 1
    before = trade.store.get("demand", demand["id"])
    assert sum(before["quota"].values()) == 1
    assert before["unanswered"] == 1
    assert before["pending_notification"] == queued[0]["action_key"]
    monkeypatch.setattr(trade.backend, "query_goods", Mock(side_effect=IntegrationUnavailable("inventory unavailable")))
    trade.service._dispatch()
    after = trade.store.get("demand", demand["id"])
    assert trade.store.action(queued[0]["action_key"])["state"] == "blocked"
    assert trade.store.action(queued[0]["action_key"])["outcome"]["definitely_not_sent"] is True
    assert sum(after["quota"].values()) == 0
    assert after["unanswered"] == 0
    assert after["pending_notification"] == ""
    assert trade.store.list("quota_reservation")[0]["state"] == "released"
    assert len(trade.messenger.sends) == 1


@pytest.mark.parametrize("state", ["unknown", "submitted"])
def test_current_inventory_failure_only_blocks_queued_summary_while_uncertain_send_still_reconciles(trade, monkeypatch, state):
    demand = trade.buy()
    trade.manager.bind(trade.service)
    trade.manager.reassess = True
    entries = [{"demand_id": demand["id"], "tokens": [], "condition_version": demand["condition_version"]}]
    trade.service._message("in-flight", demand, "g1", "已提交待核对", entries=entries)
    trade.store.settle("in-flight", state, {"state": state})
    trade.service._message("still-queued", demand, "g1", "尚未提交", entries=entries)
    trade.messenger.inspection = {"state": "confirmed", "receiver_visible": False}
    inspection = Mock(wraps=trade.messenger.inspect)
    monkeypatch.setattr(trade.messenger, "inspect", inspection)
    query = Mock(side_effect=IntegrationUnavailable("inventory unavailable"))
    monkeypatch.setattr(trade.backend, "query_goods", query)
    trade.service._dispatch()
    assert trade.store.action("in-flight")["state"] == "confirmed"
    assert trade.store.action("still-queued")["state"] == "blocked"
    assert [call.args[0]["action_key"] for call in inspection.call_args_list] == ["in-flight"]
    assert query.call_count == 1
    assert len(trade.messenger.sends) == 1


def test_global_pause_blocks_new_effects_but_unknown_actions_still_accept_inspection(trade):
    trade.manager.bind(trade.service)
    payload = {"conversation_id": "g1", "group_id": "g1", "merchant_id": "buyer", "text": "待核对", "entries": [], "followup": False}
    trade.store.queue("unknown-message", "message", "matter", payload, group_id="g1", merchant_id="buyer")
    trade.store.settle("unknown-message", "unknown", {"state": "unknown"})
    trade.store.queue("queued-message", "message", "matter", {**payload, "text": "仍暂停"}, group_id="g1", merchant_id="buyer")
    trade.messenger.inspection = {"state": "confirmed", "receiver_visible": False}
    trade.manager.global_pause = True
    trade.service._dispatch()
    assert trade.store.action("unknown-message")["state"] == "confirmed"
    assert trade.store.action("queued-message")["state"] == "queued"
    assert trade.store.action("queued-message")["attempts"] == 0
    assert not trade.messenger.sends


@pytest.mark.parametrize("state", ["executing", "unknown", "submitted", "confirmed"])
@pytest.mark.parametrize("decision", ["cancel", "resume", "continue", "retry"])
def test_original_action_decision_path_cannot_change_shared_inflight_or_confirmed_execution(trade, state, decision):
    trade.manager.bind(trade.service)
    payload = {"conversation_id": "g1", "group_id": "g1", "merchant_id": "buyer", "text": "待核对",
               "entries": [], "followup": False}
    trade.store.queue("shared-uncertain", "message", "matter", payload, group_id="g1", merchant_id="buyer")
    trade.store.claim("shared-uncertain")
    if state != "executing":
        trade.store.settle("shared-uncertain", state, {"state": state, "definitely_not_sent": True})
    trade.store.put("action_hold", "shared-uncertain", {"state": "active"})
    before = trade.store.action("shared-uncertain")
    hold = trade.store.get("action_hold", "shared-uncertain")
    evidence = trade.store.evidence()
    with pytest.raises(TradeConflict):
        trade.service.decide("action", "shared-uncertain", {"decision": decision, "expected_version": before["_version"]}, "operator")
    assert trade.store.action("shared-uncertain") == before
    assert trade.store.get("action_hold", "shared-uncertain") == hold
    assert trade.store.evidence() == evidence
    assert not trade.messenger.sends
    assert not trade.backend.executions


def test_sale_reservation_uses_final_action_key_and_validated_snapshot_before_queue(trade, monkeypatch):
    original_query = trade.backend.query_goods
    original_execute = trade.backend.execute

    def query_with_sale_permission(viewer_id, filters, *, seller_id="", group_id=""):
        snapshot = original_query(viewer_id, filters, seller_id=seller_id, group_id=group_id)
        versions = {item["id"]: item["version"] for item in snapshot["products"]}
        snapshot["sale_permission"] = {
            "scope": trade.store.scope, "viewer_id": viewer_id, "merchant_id": seller_id,
            "seller_id": seller_id, "group_id": group_id, "operation": "mark_sold",
            "allowed": True, "current": True, "product_ids": list(versions),
            "expected_versions": versions, "source": copy.deepcopy(snapshot["query_evidence"]["source"]),
        }
        return snapshot

    def execute_with_sale_receipt(operation, payload, action_key):
        assert operation == payload["operation"] == "mark_sold"
        original_execute(operation, payload, action_key)
        source = payload["sale_evidence"]["inventory"]["query_receipt"]["source"]
        return {
            "state": "confirmed", "operation": operation, "action_key": action_key,
            "scope": payload["scope"], "merchant_id": payload["merchant_id"], "group_id": payload["group_id"],
            "product_ids": copy.deepcopy(payload["product_ids"]), "sale_quantity": payload["sale_quantity"],
            "all_sold": payload["all_sold"], "expected_versions": copy.deepcopy(payload["expected_versions"]),
            "source": {**source, "observed_at": trade.clock()}, "permission_checked": True,
            "effect_verified": True, "receipt_id": "synthetic-shared-sale-effect",
            "attempt": sum(item[2] == action_key for item in trade.backend.executions),
        }

    monkeypatch.setattr(trade.backend, "query_goods", query_with_sale_permission)
    monkeypatch.setattr(trade.backend, "execute", execute_with_sale_receipt)
    trade.manager.bind(trade.service)
    trade.backend.products = [product()]
    trade.ingest("发布", {"intent": "sell", "filters": {"model": "iPhone 14"}}, sender="seller")
    trade.clock.advance(31)
    trade.service.run({"events": []})
    trade.ingest("售出一台", {"intent": "sold", "product_ids": ["p1"], "quantity": 1}, sender="seller")
    trade.clock.advance(31)
    trade.service.run({"events": []})
    assert len(trade.manager.reservations) == 1
    key, payload, products, snapshot = trade.manager.reservations[0]
    action = trade.store.action(key)
    assert key.startswith("sale:")
    assert action["kind"] == "backend"
    assert action["state"] == "confirmed"
    assert action["attempts"] == 1
    assert action["outcome"]["association_verified"] is True
    assert action["payload"] == payload
    assert payload["sale_quantity"] == 1
    assert payload["operation"] == "mark_sold"
    assert payload["expected_versions"] == {"p1": 1}
    assert snapshot["sale_permission"]["expected_versions"] == {"p1": 1}
    assert "inventory_snapshot" not in payload
    assert [item["id"] for item in products] == ["p1"]
    assert snapshot["quantity_reliable"] is True
    assert products[0]["quantity"] == 3
    assert trade.backend.products[0]["quantity"] == 2
    assert len(trade.backend.executions) == 1


def test_invalid_sale_does_not_reserve_or_queue_an_unproven_inventory_write(trade):
    trade.manager.bind(trade.service)
    trade.backend.products = [product()]
    trade.ingest("发布", {"intent": "sell", "filters": {"model": "iPhone 14"}}, sender="seller")
    trade.clock.advance(31)
    trade.service.run({"events": []})
    trade.ingest("超量售出", {"intent": "sold", "product_ids": ["p1"], "quantity": 4}, sender="seller")
    trade.clock.advance(31)
    trade.service.run({"events": []})
    assert not trade.manager.reservations
    assert not [action for action in trade.store.actions() if action["kind"] == "backend"]
    assert trade.backend.products[0]["quantity"] == 3
    assert trade.store.list("issue")


def test_legacy_sandbox_reset_rebinds_the_same_manager_to_each_new_active_service(tmp_path):
    model_gateway = "https://model.example.invalid/v1"
    runtime = SandboxRuntime(Settings(scope="e2e-shared", data_dir=str(tmp_path), sandbox_enabled=True,
                                      background_enabled=False, model_url=model_gateway, model_name="offline",
                                      sandbox_model_allowed_url=model_gateway))
    manager = ControlDouble()
    manager.bind(runtime.active["service"])
    previous = runtime.active["service"]
    runtime.workbench_manager = manager
    runtime.reset("shared-second", {})
    second = runtime.active["service"]
    assert second is not previous
    assert second.workbench_control is manager
    assert second.store.action_guard == manager.action_allowed
    runtime.reset("shared-third", {})
    third = runtime.active["service"]
    assert third is not second
    assert manager.bindings == [previous, second, third]
    assert third.workbench_control is manager
    assert WorkbenchRuntime.synthetic is True
