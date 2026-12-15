"""Finite model aliases and a deliberately narrow affirmative-condition guard."""
import copy
import urllib.request

import pytest

from middle_platform.business import TradeService
from middle_platform.contracts import exact_match, normalize_filters, normalize_model, validate_filters, validate_snapshot
from middle_platform.recognition import ControlledRecognizer, validate_intents
from tests.test_middle_platform_api import ModelEndpoint, call
from tests.test_trade_inbound_references import Harness
from tests.test_trade_sandbox_state import product


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("source fidelity regressions must stay offline")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)


def request(harness, text, filters, *, quantity=5, **fields):
    intent = {"intent": "buy", "filters": filters, **fields}
    if quantity is not None:
        intent["quantity"] = quantity
    harness.message(text, [intent], sender="M01")
    harness.flush()
    return intent


def test_intent_source_fields_keeps_only_batch_message_ids():
    batch = {"events": [{"event_id": "e1"}, {"event_id": "e2"}]}
    intent = {"intent": "buy", "source_message_ids": ["e2", "e2", "missing", 42]}
    assert TradeService._intent_source_fields(intent, batch) == {"source_message_ids": ["e2"]}
    assert TradeService._intent_source_fields({"intent": "buy"}, batch) == {}
    assert TradeService._intent_source_fields({"intent": "buy", "source_message_ids": None}, batch) == {}


def source_batch(text, *, intents=None, extra_events=None, media=None):
    return {"events": [{"content": {"text": text, "media": media or []}}, *(extra_events or [])],
            "recognition": {"intents": [{"intent": "buy"}] if intents is None else intents}}


@pytest.mark.parametrize("canonical,alias", [("15 Pro", "iPhone 15 Pro"), ("16 Pro", "iPhone 16 Pro"),
                                              ("15 Pro", " IPHONE\t15\u3000PRO "), ("16 Pro", "16pro")])
def test_known_full_model_aliases_match_both_directions_without_mutating_input(canonical, alias):
    original = {"model": alias, "condition": "靓机", "price_max": 3000}
    assert normalize_filters(original) == {**original, "model": canonical}
    assert original["model"] == alias
    for actual, expected in ((canonical, alias), (alias, canonical)):
        assert exact_match({**product(), "model": actual}, {"model": expected, "condition": "靓机"})


@pytest.mark.parametrize("unknown", ["15", "iPhone 15", "15 Pro Max", "iPhone 15 Pro Max", "小米15Pro",
                                     "Honor 15 Pro", "Redmi 15 Pro", "iPhone 16 Pro Max", " Apple 15 Pro "])
def test_model_aliases_never_strip_unknown_brands_or_other_model_suffixes(unknown):
    assert normalize_model(unknown) == unknown
    assert normalize_filters({"model": unknown}) == {"model": unknown}
    assert not exact_match({**product(), "model": unknown}, {"model": "15 Pro"})
    assert not exact_match({**product(), "model": "15 Pro"}, {"model": unknown})


def test_distinct_known_generations_and_raw_condition_grades_remain_strict():
    assert not exact_match(product(), {"model": "16 Pro"})
    assert not exact_match(product(), {"condition": "pristine"})
    assert normalize_filters({"condition": "pristine"}) == {"condition": "pristine"}


def test_normalization_keeps_contract_and_business_validation_limits_independent():
    supported = {"model": "unknown" + "x" * 114}
    assert len(supported["model"]) == 121
    assert TradeService._filters(supported) == supported
    with pytest.raises(ValueError):
        validate_filters(supported)
    with pytest.raises(ValueError):
        TradeService._filters({"model": "x" * 201})
    with pytest.raises(ValueError):
        validate_filters({"model": " " * 115 + "15 Pro"})


def test_sandbox_queries_and_snapshot_share_aliases_without_changing_current_permissions(tmp_path):
    goods = [{**product(), "model": "15 Pro"}, product("P02", stock="S02", seller="M04", group="G02"),
             {**product("P03", stock="S03"), "model": "15 Pro Max"},
             {**product("P04", stock="S04"), "condition": "小花"},
             {**product("P05", stock="S05"), "status": "sold", "quantity": 0}]
    harness = Harness(tmp_path, products=goods)
    filters = {"model": "iPhone 15 Pro", "condition": "靓机", "price_max": 3000}
    snapshot = harness.state.backend.query_goods("M01", filters)
    assert [item["id"] for item in snapshot["products"]] == ["P01", "P02"]
    assert [item["id"] for item in validate_snapshot(snapshot, {**filters, "model": "15 Pro"})["products"]] == ["P01", "P02"]
    assert [item["id"] for item in harness.state.backend.query_goods("M02", filters)["products"]] == ["P01"]
    harness.state.mutate({"permissions": {"M03": []}})
    assert harness.state.backend.query_goods("M02", filters)["products"] == []
    assert [item["id"] for item in harness.state.backend.query_goods("M01", filters)["products"]] == ["P02"]


@pytest.mark.parametrize("stored_model,incoming_model", [("15 Pro", "iPhone 15 Pro"), ("iPhone 15 Pro", "15 Pro")])
def test_alias_repetition_reuses_legacy_demand_without_changing_condition_version(tmp_path, stored_model, incoming_model):
    harness = Harness(tmp_path, products=[])
    filters = {"model": "15 Pro", "condition": "靓机", "price_max": 3000}
    request(harness, "最初求购", filters)
    original = harness.store.list("demand")[0]
    original = harness.store.put("demand", original["id"], {**original, "filters": {**filters, "model": stored_model}})
    request(harness, "仍求原项", {**filters, "model": incoming_model})
    assert len(harness.store.list("demand")) == 1
    repeated = harness.store.get("demand", original["id"])
    assert repeated["condition_version"] == original["condition_version"]
    assert repeated["filters"] == original["filters"]
    request(harness, "原项确认", {"model": incoming_model}, demand_id=original["id"])
    assert harness.store.get("demand", original["id"])["condition_version"] == original["condition_version"]
    assert harness.store.list("issue") == []


def test_original_recognition_is_kept_while_new_business_filters_are_canonical(tmp_path):
    harness = Harness(tmp_path, products=[])
    original = request(harness, "求购 iPhone 15 Pro 靓机，最高3000元，要5台。",
                       {"model": "iPhone 15 Pro", "condition": "靓机", "price_max": 3000})
    demand = harness.store.list("demand")[0]
    batch = harness.store.get("batch", demand["source_batch_ids"][0])
    assert batch["recognition"]["intents"] == [original]
    assert original["filters"]["model"] == "iPhone 15 Pro"
    assert demand["filters"]["model"] == "15 Pro"
    endpoint = ModelEndpoint([[call("finish", {"intents": [original]})]])
    recognized = ControlledRecognizer(endpoint, "offline-model").recognize([], {})
    assert recognized == {"intents": [original]}
    assert validate_intents(recognized) == {"intents": [original]}


def test_alias_target_without_id_selects_only_correct_existing_model(tmp_path):
    harness = Harness(tmp_path, products=[])
    request(harness, "第一项", {"model": "15 Pro"})
    first = harness.store.list("demand")[0]
    request(harness, "第二项", {"model": "16 Pro"})
    second = next(item for item in harness.store.list("demand") if item["id"] != first["id"])
    harness.store.put("demand", first["id"], {**first, "filters": {"model": "iPhone 15 Pro"}})
    harness.message("15Pro收到2台", [{"intent": "complete", "target_filters": {"model": "15 Pro"}, "quantity": 2}], sender="M01")
    harness.flush()
    assert harness.store.get("demand", first["id"])["completed_quantity"] == 2
    assert harness.store.get("demand", second["id"]) == second
    assert harness.store.list("issue") == []


def test_alias_target_keeps_multiple_matching_items_ambiguous(tmp_path):
    harness = Harness(tmp_path, products=[])
    request(harness, "第一项", {"model": "15 Pro"}, quantity=2)
    request(harness, "第二项", {"model": "iPhone 15 Pro"}, quantity=3)
    before = harness.store.list("demand")
    harness.message("15Pro不要了", [{"intent": "cancel", "target_filters": {"model": "iPhone 15 Pro"}}], sender="M01")
    harness.flush()
    assert harness.store.list("demand") == before
    assert [item["reason"] for item in harness.store.list("issue")] == ["intent_0"]


@pytest.mark.parametrize("other_model,merges", [("iPhone 15 Pro", True), ("16 Pro", False)])
def test_operator_merge_compares_legacy_aliases_but_preserves_distinct_models(tmp_path, other_model, merges):
    harness = Harness(tmp_path, products=[])
    request(harness, "第一项", {"model": "15 Pro"}, quantity=2)
    first = harness.store.list("demand")[0]
    request(harness, "第二项", {"model": "15 Pro"}, quantity=3)
    second = next(item for item in harness.store.list("demand") if item["id"] != first["id"])
    second = harness.store.put("demand", second["id"], {**second, "filters": {"model": other_model}})
    decision = {"decision": "merge", "expected_version": first["_version"], "demand_ids": [second["id"]],
                "expected_versions": {second["id"]: second["_version"]}, "reason": "人工确认同项合并"}
    if merges:
        merged = harness.service.decide("demand", first["id"], decision, "operator")
        assert merged["filters"] == {"model": "15 Pro"} and merged["quantity"] == 5
        assert all(harness.store.get("demand", identifier)["state"] == "merged" for identifier in (first["id"], second["id"]))
    else:
        with pytest.raises(ValueError, match="conflicting demand conditions"):
            harness.service.decide("demand", first["id"], decision, "operator")
        assert all(item["state"] == "active" for item in harness.store.list("demand"))


@pytest.mark.parametrize("actual_model,described_model", [("15 Pro", "iPhone 15 Pro"), ("iPhone 15 Pro", "15 Pro")])
def test_seller_original_link_description_accepts_only_known_model_alias(tmp_path, actual_model, described_model):
    harness = Harness(tmp_path, products=[{**product(), "model": actual_model}])
    harness.publish(intent={"intent": "sell", "filters": {"model": described_model, "condition": "靓机"}, "quoted_price": 2900})
    assert harness.publication()["state"] == "linked"
    assert harness.publication()["filters"]["model"] == "15 Pro"
    harness.assert_no_execution()


@pytest.mark.parametrize("text,filters,quantity", [
    ("求购15Pro靓机", {"model": "iPhone 15 Pro"}, None),
    ("求购 iPhone 15 Pro 靓机，最高3000元，要5台。", {"model": "iPhone 15 Pro", "price_max": 3000}, 5),
    (" \t求购16 PRO靓机,最高 3000.50 元,要 5 台. \t", {"model": "iPhone 16 Pro", "price_max": 3000.5}, 5),
])
@pytest.mark.parametrize("recognized_condition", [None, "小花", "pristine"])
def test_explicit_positive_condition_omission_or_change_creates_issue_without_demand_or_recommendation(tmp_path, text, filters, quantity, recognized_condition):
    harness = Harness(tmp_path, products=[product(), {**product("P02", stock="S02"), "condition": "小花"}])
    filters = dict(filters)
    if recognized_condition is not None:
        filters["condition"] = recognized_condition
    request(harness, text, filters, quantity=quantity)
    assert harness.store.list("demand") == []
    assert [item["reason"] for item in harness.store.list("issue")] == ["intent_0"]
    assert "明确成色" in harness.store.list("issue")[0]["summary"]
    assert harness.state.snapshot()["queries"] == []
    assert harness.store.list("result") == []
    harness.assert_no_execution()
    assert harness.store.list("batch")[0]["recognition"]["intents"][0]["filters"] == filters


def test_faithful_condition_keeps_unstated_quantity_unknown_and_excludes_worn_goods(tmp_path):
    harness = Harness(tmp_path, products=[{**product(), "model": "15 Pro"},
                                         {**product("P02", stock="S02"), "condition": "小花"}])
    request(harness, "求购15Pro靓机，最高3000元。", {"model": "iPhone 15 Pro", "condition": "靓机", "price_max": 3000}, quantity=None)
    demand = harness.store.list("demand")[0]
    assert demand["quantity"] is None and demand["filters"]["condition"] == "靓机"
    assert harness.store.list("issue") == []
    assert harness.state.snapshot()["queries"][-1]["product_ids"] == ["P01"]
    assert len(harness.state.snapshot()["inbox"]) == 1


@pytest.mark.parametrize("text", ["求购15Pro不是靓机", "求购15Pro，无需靓机", "求购15Pro成色不限",
                                  "“求购15Pro靓机”", "他说求购15Pro靓机", "求购15Pro靓机或小花",
                                  "求购15Pro靓机，16Pro小花", "求购15Pro靓机，最高3000元；但成色不限",
                                  "求购15ProMax靓机", "求购15Pro靓机？", "求购15Pro靓机?",
                                  "求购15Pro靓机\n不，成色不限", "求购15Pro靓机\n", "不是不求购15Pro靓机"])
def test_narrow_guard_abstains_on_negation_quotation_multiple_items_and_complex_text(text):
    filters = {"model": "15 Pro"}
    TradeService._validate_buy_source_condition(filters, source_batch(text))
    assert filters == {"model": "15 Pro"}


@pytest.mark.parametrize("changes", [
    {"extra_events": [{"content": {"text": "成色不限", "media": []}}]},
    {"intents": [{"intent": "buy"}, {"intent": "clarify"}]},
    {"intents": [{"intent": "buy"}, {"intent": "buy"}]},
    {"media": [{"type": "image", "source": "synthetic"}]},
])
def test_narrow_guard_does_not_interpret_multiple_messages_intents_or_image_batches(changes):
    batch = source_batch("求购15Pro靓机", **copy.deepcopy(changes))
    original = copy.deepcopy(batch)
    TradeService._validate_buy_source_condition({"model": "15 Pro"}, batch)
    assert batch == original
