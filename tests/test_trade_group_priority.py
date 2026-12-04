"""Offline group-priority matching with live sandbox permissions and inventory."""
import copy
import json
import socket
import urllib.request

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable, validate_snapshot
from middle_platform.recognition import ControlledRecognizer, TradeRecognizer, validate_intents
from middle_platform.sandbox_state import SandboxState
from middle_platform.store import TradeStore
from tests.test_middle_platform_api import ModelEndpoint, call
from tests.test_trade_business import Clock, Recognizer
from tests.test_trade_sandbox_state import product


FILTERS = {"model": "15 Pro", "condition": "靓机", "price_max": 3000}


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("group priority regressions must stay offline")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)


class Harness:
    def __init__(self, directory):
        self.clock = Clock()
        self.settings = Settings(scope="e2e-group-priority", send_enabled=True, background_enabled=False)
        self.store = TradeStore(directory / "trade.sqlite3", self.settings.scope, clock=self.clock)
        self.state = SandboxState(directory / "synthetic", self.settings.scope, self.clock)
        self.state.configure({})
        self.recognizer = Recognizer()
        self.service = TradeService(self.store, self.state.backend, self.state.messenger, self.recognizer,
                                    self.settings, clock=self.clock)
        self.serial = 0

    def message(self, text, *, group="G01", filters=None):
        intent = {"intent": "buy", "filters": dict(FILTERS if filters is None else filters)}
        validate_intents({"intents": [intent]})
        self.recognizer.plans[text] = [intent]
        self.serial += 1
        receipt = self.service.ingest({"event_id": "group-priority-" + str(self.serial), "scope": self.settings.scope,
            "type": "wechat.message", "sender_id": "M01", "group_id": group,
            "conversation_id": group or "DM/M01", "direction": "in", "occurred_at": self.clock(),
            "content": {"text": text, "media": []}})
        self.clock.advance(self.settings.batch_seconds)
        self.service.run({"events": []})
        return receipt

    def demand(self, *, group=None):
        demands = [demand for demand in self.store.list("demand") if group is None or demand["group_id"] == group]
        assert len(demands) == 1
        return demands[0]

    def replies(self):
        return [entry["payload"] for entry in self.state.snapshot()["inbox"]]

    def catalog(self):
        self.serial += 1
        self.service.ingest({"event_id": "catalog-priority-" + str(self.serial), "scope": self.settings.scope,
            "type": "catalog.changed", "sender_id": "M03", "group_id": "G01", "conversation_id": "G01",
            "direction": "in", "occurred_at": self.clock(), "content": {"text": "", "media": []}})
        self.service.run({"events": []})


@pytest.fixture
def harness(tmp_path):
    return Harness(tmp_path)


def mixed_goods():
    return [product("FOREIGN", seller="M04", group="G02", stock="FOREIGN-STOCK", quantity=3),
            product("LOCAL", stock="LOCAL-STOCK", quantity=2)]


def test_group_sort_is_stable_and_prefers_local_stock_mirror_without_mutating_source():
    products = [product("FOREIGN-1", group="G02", stock="FOREIGN-1", quantity=4),
                product("FOREIGN-MIRROR", group="G02", stock="SHARED", quantity=3),
                product("LOCAL-1", stock="LOCAL-1", quantity=2),
                product("LOCAL-MIRROR", stock="SHARED", quantity=3),
                product("FOREIGN-2", group="G02", stock="FOREIGN-2", quantity=1),
                product("LOCAL-2", stock="LOCAL-2", quantity=5)]
    source = {"permission_checked": True, "quantity_reliable": True, "products": products}
    original = copy.deepcopy(source)
    snapshot = validate_snapshot(source, FILTERS, preferred_group_id="G01")
    assert [item["id"] for item in snapshot["products"]] == [
        "LOCAL-1", "LOCAL-MIRROR", "LOCAL-2", "FOREIGN-1", "FOREIGN-2"]
    assert snapshot["preferred_group_id"] == "G01"
    assert snapshot["group_match_count"] == 3
    assert snapshot["group_match_quantity"] == 10
    assert snapshot["quantity"] == 15 and snapshot["quantity_reliable"] is True
    assert source == original
    unprioritized = validate_snapshot(source, FILTERS)
    assert [item["id"] for item in unprioritized["products"]] == [
        "FOREIGN-1", "FOREIGN-MIRROR", "LOCAL-1", "FOREIGN-2", "LOCAL-2"]
    assert unprioritized["preferred_group_id"] == ""
    assert unprioritized["group_match_count"] == 0
    assert unprioritized["group_match_quantity"] == 0


@pytest.mark.parametrize("conflict", [{"quantity": 4}, {"version": 2}, {"seller_id": "M04"}, {"price": 2800}])
def test_group_priority_keeps_all_stock_conflict_checks_and_suppresses_quantities(conflict):
    foreign = {**product("FOREIGN-MIRROR", group="G02", stock="SHARED"), **conflict}
    local = product("LOCAL-MIRROR", stock="SHARED")
    snapshot = validate_snapshot({"permission_checked": True, "quantity_reliable": True,
                                  "products": [foreign, local]}, FILTERS, preferred_group_id="G01")
    assert [item["id"] for item in snapshot["products"]] == ["LOCAL-MIRROR"]
    assert snapshot["group_match_count"] == 1
    assert snapshot["quantity_reliable"] is False
    assert snapshot["quantity"] is None and snapshot["group_match_quantity"] is None


def test_group_priority_cannot_replace_current_permission_proof():
    with pytest.raises(IntegrationUnavailable):
        validate_snapshot({"permission_checked": False, "quantity_reliable": True, "products": [product()]},
                          FILTERS, preferred_group_id="G01")


def test_group_reply_prioritizes_local_quantity_and_retains_other_authorized_inventory(harness):
    harness.state.mutate({"products": mixed_goods()})
    harness.message("求购15 Pro靓机，最高3000元。")
    demand = harness.demand()
    reply = harness.replies()[0]
    result = harness.service.results(demand["result_id"], "viewer:M01")
    assert "本群符合条件的在售商品有 2 台" in reply["text"]
    assert "其他可查看货源另有 3 台可供参考" in reply["text"]
    assert [item["id"] for item in result["products"]] == ["LOCAL", "FOREIGN"]
    assert demand["match_count"] == 2 and demand["match_quantity"] == 5
    assert demand["group_match_count"] == 1 and demand["group_match_quantity"] == 2
    assert result["preferred_group_id"] == "G01"
    assert result["group_match_count"] == 1 and result["group_match_quantity"] == 2
    assert reply["text"].count("https://") == 1
    assert harness.store.get("result", demand["result_id"])["link"] in reply["text"]
    assert all(query["group_id"] == "" for query in harness.state.snapshot()["queries"])
    assert harness.store.list("issue") == []


def test_current_group_and_private_replies_keep_independent_result_priority_and_original_origin(harness):
    harness.state.mutate({"products": mixed_goods()})
    identifiers = []
    sources = {}
    for text, group in (("G01求购", "G01"), ("G02同条件继续", "G02"), ("私聊继续", "")):
        sources[group] = harness.message(text, group=group)["batch_id"]
        identifiers.append(harness.demand(group=group)["result_id"])
    demand = harness.demand(group="G01")
    assert len(harness.store.list("demand")) == 3
    assert len(set(identifiers)) == 3
    assert demand["condition_version"] == 1
    assert demand["group_id"] == demand["conversation_id"] == "G01"
    assert demand["source_batch_ids"] == [sources["G01"]]
    assert len(harness.replies()) == 3
    expected_orders = (["LOCAL", "FOREIGN"], ["FOREIGN", "LOCAL"], ["FOREIGN", "LOCAL"])
    for identifier, group, expected, reply in zip(identifiers, ("G01", "G02", ""), expected_orders, harness.replies()):
        demand = harness.demand(group=group)
        assert demand["condition_version"] == 1 and demand["source"] == "buyer_request"
        assert demand["group_id"] == group and demand["conversation_id"] == (group or "DM/M01")
        assert demand["source_batch_ids"] == [sources[group]] and demand["last_batch_id"] == sources[group]
        assert demand["filters"] == FILTERS and demand["match_count"] == 2 and demand["match_quantity"] == 5
        stored = harness.store.get("result", identifier)
        result = harness.service.results(identifier, "viewer:M01")
        assert stored["demand_id"] == demand["id"] and stored["filters"] == FILTERS
        assert stored["preferred_group_id"] == result["preferred_group_id"] == group
        assert [item["id"] for item in result["products"]] == expected
        assert result["quantity"] == 5
        assert stored["link"] in reply["text"]
        assert reply["group_id"] == group and reply["conversation_id"] == (group or "DM/M01")
        assert [entry["demand_id"] for entry in reply["entries"]] == [demand["id"]]
        assert result["changed"] is False
    assert "本群符合条件的在售商品有 2 台" in harness.replies()[0]["text"]
    assert "本群符合条件的在售商品有 3 台" in harness.replies()[1]["text"]
    assert "本群" not in harness.replies()[2]["text"]
    assert "符合条件的在售商品有 5 台" in harness.replies()[2]["text"]
    assert demand["group_match_count"] == 0 and demand["group_match_quantity"] == 0
    assert all(query["group_id"] == "" for query in harness.state.snapshot()["queries"])
    assert harness.store.list("issue") == []


def test_local_absence_retains_exact_conditions_and_reports_other_visible_goods(harness):
    goods = [{**product("WRONG-MODEL", stock="WRONG-MODEL"), "model": "iPhone 16 Pro"},
             {**product("WRONG-CONDITION", stock="WRONG-CONDITION"), "condition": "小花"},
             product("OVER-BUDGET", stock="OVER-BUDGET", price=4000),
             product("NO-STOCK", stock="NO-STOCK", quantity=0),
             {**product("SOLD", stock="SOLD", quantity=0), "status": "sold"},
             product("FOREIGN", seller="M04", group="G02", stock="FOREIGN-STOCK", quantity=3),
             product("FOREIGN-OVER-BUDGET", seller="M04", group="G02", stock="FOREIGN-BAD", price=3500)]
    harness.state.mutate({"products": goods})
    harness.message("收15 Pro靓机，最高3000元")
    demand = harness.demand()
    result = harness.service.results(demand["result_id"], "viewer:M01")
    assert demand["filters"] == FILTERS
    assert [item["id"] for item in result["products"]] == ["FOREIGN"]
    assert result["group_match_count"] == result["group_match_quantity"] == 0
    assert "本群暂未找到符合条件的在售货源，其他可查看货源有 3 台可供参考" in harness.replies()[0]["text"]
    assert all(query["filters"] == FILTERS and query["group_id"] == "" for query in harness.state.snapshot()["queries"])


@pytest.mark.parametrize("has_local", [True, False])
def test_unreliable_inventory_never_reports_group_or_other_quantities(harness, has_local):
    goods = mixed_goods() if has_local else mixed_goods()[:1]
    harness.state.mutate({"products": goods, "quantity_reliable": False})
    harness.message("按明确条件求购")
    demand = harness.demand()
    text = harness.replies()[0]["text"]
    result = harness.service.results(demand["result_id"], "viewer:M01")
    assert "台" not in text and "其他可查看货源" in text
    assert ("本群有符合条件的在售货源" if has_local else "本群暂未找到符合条件的在售货源") in text
    assert demand["match_quantity"] is None and demand["group_match_quantity"] is None
    assert result["quantity"] is None and result["group_match_quantity"] is None
    assert result["quantity_reliable"] is False


def test_forwarded_result_reauthenticates_viewers_and_removes_revoked_or_sold_goods(harness):
    harness.state.mutate({"products": mixed_goods()})
    harness.message("G02求购", group="G02")
    identifier = harness.demand()["result_id"]
    forwarded = harness.service.results(identifier, "viewer:M02")
    assert [item["id"] for item in forwarded["products"]] == ["LOCAL"]
    assert forwarded["preferred_group_id"] == "G02" and forwarded["group_match_count"] == 0
    assert forwarded["group_match_quantity"] == 0
    assert "buyer_id" not in forwarded and "demand_id" not in forwarded
    with pytest.raises(PermissionError):
        harness.service.results(identifier, "M01")
    harness.state.mutate({"permissions": {"M01": ["G01"]}})
    revoked = harness.service.results(identifier, "viewer:M01")
    assert [item["id"] for item in revoked["products"]] == ["LOCAL"]
    assert revoked["group_match_count"] == 0
    harness.state.mutate({"products": {"upsert": [{"id": "LOCAL", "status": "sold", "quantity": 0}]}})
    sold = harness.service.results(identifier, "viewer:M01")
    assert sold["products"] == [] and sold["quantity"] == 0
    assert sold["group_match_count"] == sold["group_match_quantity"] == 0
    assert harness.store.get("result", identifier)["preferred_group_id"] == "G02"


@pytest.mark.parametrize("private_available", [True, False])
def test_followup_keeps_origin_priority_and_uses_group_language_only_in_group(harness, private_available):
    harness.state.mutate({"products": mixed_goods()})
    original_source = harness.message("G01求购")["batch_id"]
    private_source = harness.message("私聊继续", group="")["batch_id"]
    private_demand = harness.demand(group="")
    private_result = private_demand["result_id"]
    pause_reason = "仅观察原G01事项的跟进，私聊新事项独立暂停"
    paused = harness.service.decide("demand", private_demand["id"], {
        "decision": "pause", "expected_version": private_demand["_version"], "reason": pause_reason}, "operator")
    assert paused["human_paused"] is True and paused["human_pause_detail"] == pause_reason
    harness.state.mutate({"products": {"upsert": [product("NEW-LOCAL", stock="NEW-STOCK", quantity=1)]},
                          "private_channels": {"M01": "DM/M01" if private_available else ""}})
    harness.catalog()
    harness.clock.advance(harness.settings.aggregate_seconds)
    harness.service.run({"events": []})
    followups = [reply for reply in harness.replies() if reply["followup"]]
    assert len(followups) == 1
    reply = followups[0]
    demand = harness.demand(group="G01")
    private_demand = harness.demand(group="")
    assert len(harness.store.list("demand")) == 2 and len(harness.replies()) == 3
    assert demand["id"] != private_demand["id"]
    assert demand["source_batch_ids"] == [original_source] and demand["last_batch_id"] == original_source
    assert private_demand["source_batch_ids"] == [private_source] and private_demand["last_batch_id"] == private_source
    assert private_demand["human_paused"] is True and private_demand["conversation_id"] == "DM/M01"
    assert sum(private_demand["quota"].values()) == 0 and private_demand["unanswered"] == 0
    assert [entry["demand_id"] for entry in reply["entries"]] == [demand["id"]]
    result = harness.service.results(demand["result_id"], "viewer:M01")
    assert harness.store.get("result", private_result)["preferred_group_id"] == ""
    assert result["preferred_group_id"] == "G01"
    assert [item["id"] for item in result["products"]] == ["LOCAL", "NEW-LOCAL", "FOREIGN"]
    assert demand["group_id"] == demand["conversation_id"] == "G01"
    assert demand["match_quantity"] == 6 and demand["group_match_quantity"] == 3
    assert sum(demand["quota"].values()) == 1 and demand["unanswered"] == 1
    assert all(query["group_id"] == "" for query in harness.state.snapshot()["queries"])
    if private_available:
        assert reply["conversation_id"] == "DM/M01"
        assert "本群" not in reply["text"] and "符合条件的在售商品有 6 台" in reply["text"]
    else:
        assert reply["conversation_id"] == reply["group_id"] == "G01"
        assert "本群符合条件的在售商品有 3 台" in reply["text"]
    assert harness.store.list("issue") == []


def test_partial_buy_conditions_register_without_forced_budget_condition_or_quantity_questions(harness):
    harness.state.mutate({"products": mixed_goods()})
    harness.message("求购15 Pro", filters={"model": "15 Pro"})
    demand = harness.demand()
    reply = harness.replies()[0]
    assert demand["filters"] == {"model": "15 Pro"}
    assert demand["quantity"] is None and demand["state"] == "active"
    assert "本群符合条件的在售商品有 2 台" in reply["text"]
    assert "最高价" not in reply["text"] and "成色" not in reply["text"] and "还需" not in reply["text"]
    assert "请" not in reply["text"] and "？" not in reply["text"] and "?" not in reply["text"]
    assert harness.store.list("clarification") == harness.store.list("issue") == []


@pytest.mark.parametrize("group,expected", [("G01", ["LOCAL", "FOREIGN"]), ("", ["FOREIGN", "LOCAL"])])
def test_recognizer_read_tool_prioritizes_current_group_without_restricting_permissions(harness, group, expected):
    harness.state.mutate({"products": mixed_goods()})
    finish = {"intents": [{"intent": "buy", "filters": {"model": "15 Pro"}}]}
    endpoint = ModelEndpoint([[call("query_goods", {"filters": {"model": "15 Pro"}})], [call("finish", finish)]])
    recognizer = TradeRecognizer(ControlledRecognizer(endpoint, "offline-model"), harness.state.backend, harness.store, None)
    recognized = recognizer.recognize([{"message_id": "read-tool", "text": "求购15 Pro", "media": []}],
                                     {"merchant_id": "M01", "sender_id": "M01", "group_id": group,
                                      "conversation_id": group or "DM/M01"})
    assert recognized == finish
    tool_output = json.loads(endpoint.requests[1]["messages"][-1]["content"])["result"]
    assert [item["id"] for item in tool_output["products"]] == expected
    assert tool_output["preferred_group_id"] == group
    assert tool_output["group_match_count"] == (1 if group else 0)
    assert len(harness.state.snapshot()["queries"]) == 1
    assert harness.state.snapshot()["queries"][0]["group_id"] == ""
    assert harness.store.list("demand") == [] and harness.state.snapshot()["inbox"] == []


@pytest.mark.parametrize("foreign_change", [{"price": 2800}, {"quantity": 2}], ids=["price-2900-to-2800", "quantity-3-to-2"])
def test_switching_reply_group_cannot_create_followup_for_unchanged_conflicting_stock_mirrors(harness, foreign_change):
    goods = [product("LOCAL-MIRROR", stock="SHARED", price=2900, quantity=3),
             {**product("FOREIGN-MIRROR", group="G02", stock="SHARED", price=2900, quantity=3), **foreign_change}]
    harness.state.mutate({"products": goods, "permissions": {"M03": ["G01", "G02"]}})
    harness.message("G01原始求购")
    original_tracking = copy.deepcopy(harness.demand()["current_matches"]["SHARED"])
    tracking_by_group = {"G01": original_tracking}
    for text, group in (("G02同项继续", "G02"), ("私聊同项继续", "")):
        harness.message(text, group=group)
        tracking_by_group[group] = copy.deepcopy(harness.demand(group=group)["current_matches"]["SHARED"])
        harness.catalog()
        harness.clock.advance(harness.settings.aggregate_seconds)
        harness.service.run({"events": []})
        assert len(harness.store.list("demand")) == len(tracking_by_group)
        assert [reply for reply in harness.replies() if reply["followup"]] == []
        for demand_group, initial_tracking in tracking_by_group.items():
            demand = harness.demand(group=demand_group)
            assert demand["group_id"] == demand_group and demand["conversation_id"] == (demand_group or "DM/M01")
            assert len(demand["source_batch_ids"]) == 1 and demand["condition_version"] == 1
            assert sum(demand["quota"].values()) == 0 and demand["unanswered"] == 0
            current_tracking = demand["current_matches"]["SHARED"]
            assert current_tracking["fingerprint"] == initial_tracking["fingerprint"]
            assert current_tracking["token"] == initial_tracking["token"]
        assert harness.state.snapshot()["products"] == goods
