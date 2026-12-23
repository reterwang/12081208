import copy
import json

import pytest

from middle_platform.contracts import IntegrationUnavailable, exact_match, validate_filters, validate_snapshot
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogPurchaseTradeRecognizer, _preserves_purchase_conditions


COLLECTOR = "华为 Mate X6 典藏版"
COLLECTOR_TEXT = "有没有华为 Mate X6 典藏版？16+512，想收一台"


def tool_call(name, arguments):
    return {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{
        "id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)},
    }]}}]}


class ScriptedModel:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def request(self, method, path, body):
        assert (method, path) == ("POST", "/chat/completions")
        self.requests.append(copy.deepcopy(body))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def catalog():
    records = [("collector", "华为", COLLECTOR), ("base", "华为", "华为 Mate X6"),
               ("vivo-100s-pro", "vivo", "vivo X100s Pro"), ("vivo-200-lite", "vivo", "vivo X200 Lite"),
               ("apple-13", "苹果", "iPhone 13 Pro"), ("xiaomi-13", "小米", "小米 13 Pro")]
    return PhoneCatalog({"records": [{"brand_id": brand, "brand": brand, "series_id": "series", "series": "series",
                                      "model_id": model_id, "model": model, "attributes": {}}
                                     for model_id, brand, model in records]}, "catalog-digest")


def recognize(catalog, endpoint, messages, context=None):
    return CatalogPurchaseTradeRecognizer(endpoint, "offline-model", catalog, max_calls=3, max_tokens=512).recognize(
        messages, context or {})


def purchase_intent(**fields):
    return {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "collector", "version": "典藏版",
            "model_name": COLLECTOR, "memory": "16GB", "quantity": 1,
            "filters": {"brand": "华为", "model": COLLECTOR, "capacity": "512 GB"}, **fields}


def test_catalog_purchase_keeps_full_evidence_and_submits_only_bounded_text(catalog):
    intent = purchase_intent(preferences={"price": "lower"})
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": COLLECTOR}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"text": COLLECTOR_TEXT, "message_id": "local-message", "sender_id": "local-sender"}],
                       {"group_id": "local-group", "merchant_id": "local-merchant", "account_id": "local-account"})
    diagnostics = result["purchase_intake"].pop("diagnostics")
    assert diagnostics[0]["tools"] == [{"name": "lookup_phone_models", "match_type": "exact", "total": 1, "truncated": False}]
    assert result == {
        "intents": [{"intent": "buy", "filters": {"brand": "华为", "model": COLLECTOR, "memory": "16G", "capacity": "512G"},
                     "quantity": 1}],
        "purchase_intake": {"status": "recognized", "intent": intent, "model": "offline-model", "catalog_sha256": "catalog-digest",
                            "lookups": [{"query": COLLECTOR, "match_type": "exact", "total": 1, "truncated": False}]},
    }
    for request in endpoint.requests:
        assert json.loads(request["messages"][1]["content"]) == {"messages": [{"text": COLLECTOR_TEXT}], "context": {}}
        assert "local-" not in json.dumps(request)
        assert {tool["function"]["name"] for tool in request["tools"]} == {"lookup_phone_models", "finish"}


@pytest.mark.parametrize("query,brand,model,model_id,match_type", [
    ("苹果17", "苹果", "iPhone 17", "apple-17", "alias"),
    (COLLECTOR, "华为", COLLECTOR, "collector", "exact"),
])
def test_direct_assistant_request_can_finish_from_unique_catalog_evidence(catalog, query, brand, model, model_id, match_type):
    catalog = PhoneCatalog({"records": [*catalog.records, {"brand_id": "apple", "brand": "苹果", "series_id": "series",
        "series": "series", "model_id": "apple-17", "model": "iPhone 17", "attributes": {}}]}, "catalog-digest")
    source = f"@侠客联盟-AI小助手 我要{query} 256G"
    filters = {"brand": brand, "model": model, "capacity": "256G"}
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": model_id, "filters": filters}
    endpoint = ScriptedModel(tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"text": source, "message_id": "private-message", "sender_id": "private-sender"}],
                       {"account_id": "private-account", "merchant_id": "private-merchant"})
    assert result["intents"] == [{"intent": "buy", "filters": filters}]
    assert result["purchase_intake"]["lookups"] == [{"query": query, "match_type": match_type, "total": 1, "truncated": False}]
    request, = endpoint.requests
    assert "private-" not in json.dumps(request)
    assert json.loads(request["messages"][1]["content"]) == {"messages": [{"text": source}], "context": {}}
    call, evidence = request["messages"][2:]
    assert evidence["tool_call_id"] == call["tool_calls"][0]["id"]
    assert json.loads(evidence["content"])["result"] == catalog.lookup(query)


@pytest.fixture
def apple_catalog(catalog):
    return PhoneCatalog({"records": [*catalog.records, {"brand_id": "苹果", "brand": "苹果", "series_id": "15",
        "series": "15", "model_id": "129388", "model": "iPhone 15 Pro", "attributes": {}}]}, "catalog-digest")


def test_explicit_source_color_is_restored_when_model_omits_it(apple_catalog):
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "129388",
              "model_name": "苹果 15 pro", "preferences": {"condition": "newer"},
              "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"}}
    source = "@侠客联盟-AI小助手 求购苹果 15 pro 256g 白色的 成色新点的"
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "苹果 15 pro"}),
                             tool_call("finish", {"intents": [intent]}))

    result = recognize(apple_catalog, endpoint, [{"text": source}], {"account_id": "purchase-account"})

    assert result["purchase_intake"]["status"] == "recognized"
    assert result["intents"] == [{"intent": "buy", "filters": {
        "brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "白色"}}]
    assert result["purchase_intake"]["intent"] == intent
    assert result["purchase_intake"]["restored_fields"] == ["color"]
    assert len(endpoint.requests) == 2


def test_model_condition_conflict_is_retried_with_the_exact_source_constraint(apple_catalog):
    base = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "129388",
            "model_name": "苹果 15 pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"}}
    wrong = {**base, "filters": {**base["filters"], "color": "黑色"}}
    correct = {**base, "filters": {**base["filters"], "color": "白色"}}
    source = "@侠客联盟-AI小助手 求购苹果 15 pro 256g 白色的 成色新点的"
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "苹果 15 pro"}),
                             tool_call("finish", {"intents": [wrong]}),
                             tool_call("finish", {"intents": [correct]}))

    result = recognize(apple_catalog, endpoint, [{"text": source}], {"account_id": "purchase-account"})

    assert result["purchase_intake"]["status"] == "recognized"
    assert result["intents"][0]["filters"]["color"] == "白色"
    assert result["purchase_intake"]["rejected_intent"] == wrong
    assert result["purchase_intake"]["intent"] == correct
    assert len(endpoint.requests) == 3
    retry = endpoint.requests[-1]
    assert [tool["function"]["name"] for tool in retry["tools"]] == ["finish"]
    error, = json.loads(retry["messages"][-1]["content"])["validation_errors"]
    assert error["path"] == "/intents/0/filters/color" and error["rule"] == "source_conflict"
    assert "白色" in error["message"]


def test_explicit_budget_and_battery_are_restored_when_model_omits_them(apple_catalog):
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "129388",
              "model_name": "苹果 15 pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro",
                                                               "capacity": "256G"}}
    source = "@侠客联盟-AI小助手 求购苹果 15 pro 256g 89电 4000以内"
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "苹果 15 pro"}),
                             tool_call("finish", {"intents": [intent]}))

    result = recognize(apple_catalog, endpoint, [{"text": source}])

    assert result["purchase_intake"]["status"] == "recognized"
    assert result["intents"][0]["filters"] == {
        "brand": "苹果", "model": "15 Pro", "capacity": "256G", "battery_min": 89, "price_max": 4000.0}


@pytest.mark.parametrize("retry", ["repeat", "unavailable", "empty", "wrong_identity", "extra_condition", "lookup", "invalid"])
def test_repeated_condition_conflict_keeps_the_exact_field_as_obstacle(apple_catalog, retry):
    wrong = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "129388",
             "model_name": "苹果 15 pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro",
                                                              "capacity": "256G", "color": "黑色"}}
    source = "@侠客联盟-AI小助手 求购苹果 15 pro 256g 白色"
    corrected = {**wrong, "filters": {**wrong["filters"], "color": "白色"}}
    response = {"repeat": tool_call("finish", {"intents": [wrong]}), "unavailable": IntegrationUnavailable("offline"),
                "empty": tool_call("finish", {"intents": []}), "invalid": tool_call("finish", {"intents": [None]}),
                "lookup": tool_call("lookup_phone_models", {"query": "苹果 15 pro"}),
                "wrong_identity": tool_call("finish", {"intents": [{**corrected, "catalog_model_id": "apple-13"}]}),
                "extra_condition": tool_call("finish", {"intents": [{**corrected, "requirements": {"original": True}}]})}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "苹果 15 pro"}),
                             tool_call("finish", {"intents": [wrong]}), response[retry])

    result = CatalogPurchaseTradeRecognizer(endpoint, "offline", apple_catalog, max_calls=4, max_tokens=512).recognize(
        [{"text": source}], {"purchase_dialog": {}})

    assert not result["intents"] and result["purchase_intake"]["status"] == "needs_review"
    assert len(endpoint.requests) == 3 and result["purchase_intake"]["intent"] == wrong
    assert result["purchase_intake"]["turn"]["obstacle"] == "color"
    assert result["purchase_intake"]["turn"]["known"] == {
        "brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "白色"}


def test_excluded_color_keeps_capacity_and_budget_for_field_level_clarification(apple_catalog):
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "129388",
              "model_name": "苹果 15 pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro",
                                                               "capacity": "256G", "price_max": 4000}}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "苹果 15 pro"}),
                             tool_call("finish", {"intents": [intent]}))

    result = recognize(apple_catalog, endpoint, [{"text": "@侠客联盟-AI小助手 求购苹果 15 pro 不要白色 256G 4000以内"}])

    assert result["purchase_intake"]["status"] == "needs_review"
    assert result["purchase_intake"]["turn"] == {"action": "new", "known": {
        "brand": "苹果", "model": "15 Pro", "capacity": "256G", "price_max": 4000.0}, "obstacle": "color"}


def test_multiple_wrong_numeric_fields_retry_once_then_preserve_source_values(apple_catalog):
    wrong = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "129388",
             "model_name": "苹果 15 pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro",
                 "capacity": "256G", "color": "白色", "price_max": 4500}, "requirements": {"battery_min": 95}}
    response = tool_call("finish", {"intents": [wrong]})
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "苹果 15 pro"}), response, response)

    result = recognize(apple_catalog, endpoint, [{"text": "@侠客联盟-AI小助手 求购苹果 15 pro 256G 白色 89电 4000以内"}],
                       {"purchase_dialog": {}})

    assert result["purchase_intake"]["status"] == "needs_review"
    assert result["purchase_intake"]["turn"]["obstacle"] == "battery_min", json.dumps(result["purchase_intake"], ensure_ascii=False)
    assert result["purchase_intake"]["turn"]["known"] == {
        "brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "白色",
        "battery_min": 89.0, "price_max": 4000.0}
    assert len(endpoint.requests) == 3
    correction = json.loads(endpoint.requests[-1]["messages"][-1]["content"])["validation_errors"]
    assert {error["path"] for error in correction} == {
        "/intents/0/requirements/battery_min", "/intents/0/filters/price_max"}


def test_conflict_correction_can_restore_another_explicitly_omitted_field(apple_catalog):
    wrong = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "129388",
             "model_name": "苹果 15 pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro",
                 "capacity": "256G"}, "requirements": {"battery_min": 95}}
    corrected = {**wrong, "filters": {**wrong["filters"], "color": "白色"},
                 "requirements": {"battery_min": 89}}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "苹果 15 pro"}),
                             tool_call("finish", {"intents": [wrong]}),
                             tool_call("finish", {"intents": [corrected]}))

    result = recognize(apple_catalog, endpoint,
                       [{"text": "@侠客联盟-AI小助手 求购苹果 15 pro 256G 白色 89电"}])

    assert result["purchase_intake"]["status"] == "recognized"
    assert result["intents"][0]["filters"] == {
        "brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "白色", "battery_min": 89.0}


@pytest.mark.parametrize("spec", ["256G 黑色", "256黑色", "256 GB，黑色"])
def test_branded_purchase_with_color_and_storage_can_finish_in_one_call(catalog, spec):
    filters = {"brand": "苹果", "model": "iPhone 13 Pro", "capacity": "256G", "color": "黑色"}
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-13", "filters": filters}
    endpoint = ScriptedModel(tool_call("finish", {"intents": [intent]}))
    source = f"@侠客联盟-AI小助手 我要一台苹果13 Pro {spec}"
    result = recognize(catalog, endpoint, [{"text": source}])
    assert result["intents"] == [{"intent": "buy", "filters": filters}]
    assert len(endpoint.requests) == 1
    assert result["purchase_intake"]["lookups"][0]["query"] == "苹果13 Pro"


@pytest.mark.parametrize("body", ["出售华为 Mate X6", "不要华为 Mate X6", "我要华为 Mate X6 或苹果13 Pro", "求购13 Pro",
                                  "求购苹果13 14", "我要华为 Mate X", "我要华为 Mate X6 Max", "我要小米13 Pro 还是苹果13 Pro？"])
def test_direct_assistant_request_skips_precheck_for_unresolved_or_non_purchase(catalog, body):
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}))
    result = recognize(catalog, endpoint, [{"text": "@侠客联盟-AI小助手 " + body}])
    assert not result["purchase_intake"]["lookups"]
    assert len(endpoint.requests[0]["messages"]) == 2


def test_precheck_never_combines_messages_or_selects_among_duplicate_catalog_rows(catalog):
    duplicate = PhoneCatalog({"records": [*catalog.records, {**catalog.records[0], "model_id": "duplicate"}]}, "digest")
    request = {"text": "@侠客联盟-AI小助手 求购" + COLLECTOR}
    for source, messages in ((catalog, [request, {"text": "256G"}]), (duplicate, [request])):
        endpoint = ScriptedModel(tool_call("finish", {"intents": []}))
        result = recognize(source, endpoint, messages)
        assert result["purchase_intake"]["lookups"] == []
        assert len(endpoint.requests[0]["messages"]) == 2


def test_precheck_still_validates_model_identity_and_allows_correction(catalog):
    correct = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "collector",
               "filters": {"brand": "华为", "model": COLLECTOR}}
    wrong = {**correct, "catalog_model_id": "unseen"}
    endpoint = ScriptedModel(tool_call("finish", {"intents": [wrong]}), tool_call("finish", {"intents": [correct]}))
    result = recognize(catalog, endpoint, [{"text": "@侠客联盟-AI小助手 求购" + COLLECTOR}])
    assert result["purchase_intake"]["status"] == "recognized"
    assert len(endpoint.requests) == 2
    assert "catalog identity" in json.loads(endpoint.requests[1]["messages"][-1]["content"])["validation_error"]


def _group_buy(catalog, messages, filters, **fields):
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "collector",
              "filters": {"brand": "华为", "model": COLLECTOR, **filters}, **fields}
    finish = tool_call("finish", {"intents": [intent]})
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": COLLECTOR}), finish, finish)
    result = recognize(catalog, endpoint, messages, {"account_id": "private-account"})
    assert "private-account" not in json.dumps(endpoint.requests)
    assert result["purchase_intake"]["intent"] == intent
    return result


@pytest.mark.parametrize("source,filters,fields", [
    ("512GB", {"capacity": "256G"}, {}), ("1T", {}, {"unrestricted": ["capacity"]}),
    ("白色", {"color": "银色"}, {}), ("黑色", {}, {"options": {"color": ["黑色", "白色"]}}),
    ("12GB+256GB", {"capacity": "256G"}, {"memory": "8G"}), ("容量：256", {"capacity": "128G"}, {}),
    ("不要黑色", {"color": "黑色"}, {}), ("256G不要", {}, {}),
    ("颜色不限", {"color": "黑色"}, {}), ("容量不限", {}, {"options": {"capacity": ["128G", "256G"]}}),
    ("黑白都行", {"color": "白色"}, {}), ("不要小花", {}, {}),
])
def test_direct_buy_never_loses_or_rewrites_explicit_conditions(catalog, source, filters, fields):
    result = _group_buy(catalog, [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR} {source}"}], filters, **fields)
    assert result["intents"] == []
    assert result["purchase_intake"]["status"] == "needs_review"
    assert result["purchase_intake"]["reason"] == "unsupported_conditions"


@pytest.mark.parametrize("source,filters,fields,expected", [
    ("256G", {}, {}, {"capacity": "256G"}), ("256", {}, {}, {"capacity": "256G"}),
    ("黑色", {}, {}, {"color": "黑色"}), ("只要黑", {}, {}, {"color": "黑色"}),
    ("12+256", {"capacity": "256G"}, {}, {"memory": "12G", "capacity": "256G"}),
    ("12+256", {}, {"memory": "12G"}, {"memory": "12G", "capacity": "256G"}),
    ("256白色", {"color": "白色"}, {}, {"capacity": "256G", "color": "白色"}),
    ("运存8", {}, {}, {"memory": "8G"}), ("小花靓", {}, {}, {"condition": "小花靓"}),
    ("价位3000-3500", {"price_max": 3500}, {}, {"price_min": 3000, "price_max": 3500}),
])
def test_direct_buy_restores_only_missing_unambiguous_constraints(catalog, source, filters, fields, expected):
    result = _group_buy(catalog, [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR} {source}"}], filters, **fields)
    assert result["intents"] == [{"intent": "buy", "filters": {"brand": "华为", "model": COLLECTOR, **expected}}]


def test_unsupported_conditions_on_existing_dialog_keep_a_continuable_turn(catalog):
    source = "@侠客联盟AI助手 求购华为 Mate X6 256G 黑色"
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "base",
              "filters": {"brand": "华为", "model": "华为 Mate X6", "capacity": "512G", "color": "白色"}}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "华为 Mate X6"}),
                             tool_call("finish", {"intents": [intent]}),
                             tool_call("finish", {"intents": [intent]}))
    dialog = {"filters": {"brand": "华为", "model": "华为 Mate X6", "capacity": "256G"},
              "history": [], "questions": [], "pending": {}, "unresolved": False}
    result = recognize(catalog, endpoint, [{"text": source}], {"purchase_dialog": dialog})
    assert result["purchase_intake"]["reason"] == "unsupported_conditions"
    assert result["purchase_intake"]["turn"] == {"action": "new", "known": {
        "brand": "华为", "model": "华为 Mate X6", "capacity": "256G", "color": "黑色"}, "obstacle": "capacity"}


@pytest.mark.parametrize("source,color", [("只要黑的", "黑色"), ("要黑的", "黑色"), ("白的", "白色"),
                                          ("黑的就行", "黑色"), ("黑的就可以", "黑色")])
def test_direct_buy_requires_spoken_handset_color(catalog, source, color):
    messages = [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR} 256G {source}"}]
    assert _group_buy(catalog, messages, {"capacity": "256G"})["intents"][0]["filters"]["color"] == color
    result = _group_buy(catalog, messages, {"capacity": "256G", "color": color})
    assert result["intents"][0]["filters"]["color"] == color


@pytest.mark.parametrize("source", ["屏幕有黑点", "黑的充电线", "送白的手机壳", "充电线要黑的就行"])
def test_direct_buy_does_not_take_defects_or_accessories_as_handset_color(source):
    assert _preserves_purchase_conditions("求购苹果17 " + source, {"brand": "苹果", "model": "iPhone 17"})


@pytest.mark.parametrize("source", ["黑色256G 或 白色512G", "256G黑色/512G白色", "白色 512GB、黑色 256GB",
                                    "256G的黑色或者512G的白色", "256G要黑色，512G要白色", "黑色要256G、白色要512G"])
def test_direct_buy_rejects_flattened_color_capacity_pairs(catalog, source):
    messages = [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR} {source}"}]
    result = _group_buy(catalog, messages, {}, options={"capacity": ["256G", "512G"], "color": ["黑色", "白色"]})
    assert not result["intents"] and result["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("source,filters,fields", [
    ("１２＋２５６ 黑色", {"capacity": "256 GB", "color": "黑"}, {"memory": "12G"}),
    ("1TB 白色", {"capacity": "1024G", "color": "白色"}, {}),
    ("128/256G 黑色或白色", {}, {"options": {"capacity": ["256GB", "128G"], "color": ["白色", "黑色"]}}),
    ("128/256 黑或白色", {}, {"options": {"capacity": ["128", "256"], "color": ["白色", "黑色"]}}),
    ("256GB/512 黑/白都行", {}, {"options": {"capacity": ["256", "512GB"], "color": ["白", "黑"]}}),
    ("黑白均可，256/512 均可", {}, {"options": {"capacity": ["256G", "512G"], "color": ["黑色", "白色"]}}),
    ("256G或512G都行，要黑色或白色", {}, {"options": {"capacity": ["256G", "512G"], "color": ["黑色", "白色"]}}),
    ("256G要黑色充电线，512G要白色充电线", {}, {"options": {"capacity": ["256G", "512G"]}}),
    ("32GB+512GB", {"capacity": "512G"}, {"memory": "32GB"}),
    ("256白色", {"capacity": "256G", "color": "白色"}, {}),
    ("颜色不限，容量不限", {}, {"unrestricted": ["capacity", "color"]}),
    ("颜色不限容量256", {"capacity": "256G"}, {}), ("容量不限颜色白色", {"color": "白色"}, {}),
    ("容量不限，最好512G，颜色不挑，优先黑色", {}, {}),
    ("只要黑", {"color": "黑色"}, {}), ("运存8", {}, {"memory": "8G"}),
    ("黑白都行", {}, {"options": {"color": ["白色", "黑色"]}}),
])
def test_direct_buy_preserves_equivalent_options_and_unrestricted_fields(catalog, source, filters, fields):
    result = _group_buy(catalog, [{"text": f"求购{COLLECTOR} {source} @侠客联盟-AI小助手"}], filters, **fields)
    assert result["purchase_intake"]["status"] == "recognized"


@pytest.mark.parametrize("text,model", [("苹果17 256", "iPhone 17"), ("苹果17 256白色", "iPhone 17"),
                                       ("256白色 苹果17", "iPhone 17"), ("苹果17 国行 256白色", "iPhone 17"),
                                       ("苹果17 Pro 256", "iPhone 17 Pro"), ("17pm 256", "iPhone 17 Pro Max"),
                                       ("苹果17 要256的", "iPhone 17"), ("苹果17 256的", "iPhone 17"),
                                       ("苹果17 黑色 256", "iPhone 17"), ("苹果17 国行 256", "iPhone 17"),
                                       ("苹果17 容量256", "iPhone 17")])
def test_unitless_capacity_is_required_in_spec_position(text, model):
    filters = {"brand": "苹果", "model": model}
    for color in ("白色", "黑色"):
        if color in text:
            filters["color"] = color
    assert not _preserves_purchase_conditions("求购" + text, filters)
    assert _preserves_purchase_conditions("求购" + text, {**filters, "capacity": "256GB"})


@pytest.mark.parametrize("detail", ["预算256元", "预算 256", "256 元", "256台", "256 台", "数量 256", "电池 64%",
                                    "价位 256", "要256台", "国行 256 台", "定金 256", "充电 64W", "电池 4096 毫安",
                                    "国行 256元", "国行 256 版", "国行 4096mAh", "国行 64 瓦", "充电次数 256",
                                    "电池容量256", "系统 17.3", "版本 256", "256版", "17.256"])
def test_non_storage_numbers_do_not_create_a_capacity_requirement(detail):
    filters = {"brand": "苹果", "model": "iPhone 17"}
    assert _preserves_purchase_conditions("求购苹果17 " + detail, filters)
    assert not _preserves_purchase_conditions("求购苹果17 " + detail, {**filters, "capacity": "256G"})


def test_direct_buy_uses_only_the_assistant_message_and_respects_structured_mentions(catalog):
    request = {"text": f"求购{COLLECTOR} 白色", "mentions": [{"user_id": "private-account"}]}
    unrelated = {"text": "之前那台是12+256，黑色"}
    assert _group_buy(catalog, [unrelated, request], {})["intents"][0]["filters"] == {
        "brand": "华为", "model": COLLECTOR, "color": "白色"}
    result = _group_buy(catalog, [unrelated, request], {"color": "白色"})
    assert result["intents"][0]["filters"] == {"brand": "华为", "model": COLLECTOR, "color": "白色"}
    for message in ({"text": request["text"]}, {"text": "@侠客联盟-AI小助手 " + request["text"], "mentions": ["other"]}):
        assert _group_buy(catalog, [message], {})["purchase_intake"]["status"] == "recognized"


@pytest.mark.parametrize("extra", ["256G", "256", "容量256", "只要黑色", "12+256", "不要白色"])
def test_direct_buy_cannot_drop_standalone_followup_conditions(catalog, extra):
    messages = [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR}"}, {"text": extra}]
    result = _group_buy(catalog, messages, {})
    assert not result["intents"] and result["purchase_intake"]["reason"] == "unsupported_conditions"


def test_direct_buy_only_exposes_its_own_request_and_followups_to_purchase_model(catalog):
    messages = [{"text": "之前那台是12+512，白色"}, {"text": f"求购{COLLECTOR}", "mentions": ["private-account"]},
                {"text": "只要黑色"}, {"text": "256G"}, {"text": "求购苹果13 Pro", "mentions": ["other"]}, {"text": "512G"}]
    for index, message in enumerate(messages):
        message["message_id"] = f"private-{index}"
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "collector",
              "filters": {"brand": "华为", "model": COLLECTOR, "capacity": "256G", "color": "黑色"}}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": COLLECTOR}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, messages, {"account_id": "private-account"})
    assert result["intents"][0]["filters"] == intent["filters"]
    assert result["purchase_intake"]["request_message_ids"] == ["private-1", "private-2", "private-3"]
    assert json.loads(endpoint.requests[0]["messages"][1]["content"])["messages"] == [
        {"text": message["text"]} for message in messages[1:4]]


@pytest.mark.parametrize("filters,fields", [({"color": "白色"}, {}), ({"capacity": "512G"}, {}),
                                           ({}, {"memory": "12G"}), ({}, {"options": {"color": ["红色", "黑色"]}})])
def test_direct_buy_cannot_invent_unmentioned_constraints(catalog, filters, fields):
    result = _group_buy(catalog, [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR}"}], filters, **fields)
    assert not result["intents"] and result["purchase_intake"]["reason"] == "unsupported_conditions"


def test_previous_purchase_does_not_turn_direct_chat_into_clarification(catalog):
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}))
    result = recognize(catalog, endpoint, [{"text": "求购苹果17"}, {"text": "@侠客联盟-AI小助手 你好"}])
    assert result["purchase_intake"]["status"] == "no_draft"


@pytest.mark.parametrize("detail,field,value", [("电池健康度要90%以上", "battery_min", 90),
                                              ("价格不能超过5000", "price_max", 5000)])
def test_direct_buy_requires_exact_spoken_limit_with_capacity(catalog, detail, field, value):
    messages = [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR} 256G {detail}"}]
    assert _group_buy(catalog, messages, {"capacity": "256G"})["intents"][0]["filters"][field] == value
    for proposed, status in ((value - 1, "needs_review"), (value, "recognized")):
        filters = {"capacity": "256G"}
        extra = {}
        if field == "price_max":
            filters[field] = proposed
        else:
            extra["requirements"] = {field: proposed}
        assert _group_buy(catalog, messages, filters, **extra)["purchase_intake"]["status"] == status


@pytest.mark.parametrize("detail,filters,requirements", [
    ("预算不超过3500元", {"price_max": 3500}, {}), ("3000元以内", {"price_max": 3000}, {}),
    ("价位3000-3500", {"price_min": 3000, "price_max": 3500}, {}),
    ("电池90%以上", {}, {"battery_min": 90}), ("电池至少85", {}, {"battery_min": 85}),
    ("保修至少30天", {}, {"warranty_days_min": 30}), ("国行", {}, {"location": "国行"}),
    ("只要全原", {}, {"original": True}), ("卡贴", {}, {"purchase_channel": "卡贴"}),
])
def test_direct_buy_requires_stated_limits_even_after_a_followup(catalog, detail, filters, requirements):
    messages = [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR}"}, {"text": detail}]
    assert _group_buy(catalog, messages, {})["purchase_intake"]["status"] == "needs_review"
    extra = {"requirements": requirements} if requirements else {}
    assert _group_buy(catalog, messages, filters, **extra)["purchase_intake"]["status"] == "recognized"


@pytest.mark.parametrize("detail,filters,requirements", [
    ("最高3500元", {"price_max": 4000}, {}), ("预算不限", {"price_max": 3000}, {}),
    ("价位3000-3500", {"price_max": 3600}, {}),
    ("电池90+", {}, {"battery_min": 80}), ("电池不限", {}, {"battery_min": 80}),
    ("只要国行", {}, {"location": "美版"}), ("不要美版", {}, {"location": "美版"}),
    ("只要原机", {}, {"original": False}), ("成色小花", {}, {"original": True}),
])
def test_direct_buy_rejects_invented_or_changed_limits(catalog, detail, filters, requirements):
    extra = {"requirements": requirements} if requirements else {}
    messages = [{"text": f"@侠客联盟-AI小助手 求购{COLLECTOR} {detail}"}]
    assert _group_buy(catalog, messages, filters, **extra)["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("text,expected", [
    ("苹果17电池90+", {"battery_min": 90}), ("苹果17预算3500", {"price_max": 3500}),
    ("求购苹果17 价位3000-3500", {"price_min": 3000, "price_max": 3500}),
    ("苹果17 90电以上", {"battery_min": 90}), ("苹果17 预算3000-3500元", {"price_min": 3000, "price_max": 3500}),
    ("苹果17 电池85%-95%", {"battery_min": 85, "battery_max": 95}),
    ("苹果17 256G 电池健康度要90%以上，价格不能超过5000，充电要90W", {"battery_min": 90, "price_max": 5000}),
    ("苹果17电池90以上，3500以内，保修30天", {"battery_min": 90, "price_max": 3500, "warranty_days_min": 30}),
])
def test_qualified_numeric_requirements_cannot_be_lost_or_reversed(text, expected):
    from middle_platform.recognition import _preserves_purchase_limits

    assert _preserves_purchase_limits(text, expected)
    assert not _preserves_purchase_limits(text, {})


@pytest.mark.parametrize("detail", ["充电 64W", "电池 4096 毫安", "电池4096mAh", "充电要90W",
                                    "充电宝要5000毫安", "电池要5000mAh", "数量不能超过5000台"])
def test_power_and_battery_capacity_are_not_battery_health(detail):
    from middle_platform.recognition import _preserves_purchase_limits

    assert _preserves_purchase_limits("求购苹果17 " + detail, {})


@pytest.mark.parametrize("body,expected", [("求购华为 Mate X6", "purchase_intent_unresolved"), ("你好，在吗？", None)])
def test_empty_group_decision_distinguishes_purchase_from_chat(catalog, body, expected):
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}))
    result = recognize(catalog, endpoint, [{"text": "@侠客联盟-AI小助手：" + body}])
    assert result["intents"] == []
    assert result["purchase_intake"]["status"] == ("needs_review" if expected else "no_draft")
    assert result["purchase_intake"].get("reason") == expected


@pytest.mark.parametrize("source,query,intent,reason", [
    ("华为 Mate X6 典藏版，不要换屏机", COLLECTOR,
     purchase_intent(requirements={"excluded": ["换屏机"]}), "unsupported_conditions"),
    (COLLECTOR_TEXT, "Mate X6", purchase_intent(catalog_model_id="base", filters={"brand": "华为", "model": "华为 Mate X6"}),
     "version_not_in_model"),
    ("vivo X200 Lite，要一台", "vivo X200 Lite", {"intent": "buy", "brand_source": "explicit", "version": "e",
                                              "catalog_model_id": "vivo-200-lite", "filters": {"brand": "vivo", "model": "vivo X200 Lite"}},
     "version_not_in_model"),
    ("13 Pro 256谁有", "13 Pro", {"intent": "buy", "brand_source": "unresolved", "model_name": "13 Pro",
                               "filters": {"capacity": "256G"}, "model_candidates": [
                                   {"model_id": "apple-13", "model": "iPhone 13 Pro", "brand": "苹果"},
                               ]}, "model_unresolved"),
])
def test_unsupported_or_ambiguous_purchase_retains_evidence_without_creating_a_buy(catalog, source, query, intent, reason):
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": query}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"text": source}])
    assert result["intents"] == []
    assert result["purchase_intake"]["status"] == "needs_review"
    assert result["purchase_intake"]["reason"] == reason
    assert result["purchase_intake"]["intent"] == intent


def test_attached_compound_version_can_be_represented_by_the_model(catalog):
    model = "vivo X100s Pro"
    intent = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "vivo-100s-pro",
              "version": "s Pro", "filters": {"brand": "vivo", "model": model}}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": model}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"text": f"{model} 谁家有现货？"}])
    assert result["purchase_intake"]["status"] == "recognized"
    assert result["intents"] == [{"intent": "buy", "filters": {"brand": "vivo", "model": model}}]


def test_an_ordinary_message_has_no_intent_and_no_catalog_calls(catalog):
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}))
    result = recognize(catalog, endpoint, [{"text": "这个手机发布会昨晚开了"}])
    diagnostics = result["purchase_intake"].pop("diagnostics")
    assert len(diagnostics) == 1
    assert {key: diagnostics[0][key] for key in ("model", "call_index", "finish_reason", "tools")} == {
        "model": "offline-model", "call_index": 1, "finish_reason": "tool_calls", "tools": [{"name": "finish"}]}
    assert isinstance(diagnostics[0]["elapsed_ms"], int)
    assert result == {"intents": [], "purchase_intake": {
        "status": "no_draft", "model": "offline-model", "catalog_sha256": "catalog-digest", "lookups": [],
    }}


@pytest.mark.parametrize("messages,reason", [
    ([{"text": "想收"}] * 21, "input_too_large"),
    ([{"text": "文" * 10_001}], "input_too_large"),
    ([{"text": "求购", "media": ["local-image"]}], "invalid_text_batch"),
])
def test_invalid_or_oversized_batch_does_not_call_model(catalog, messages, reason):
    endpoint = ScriptedModel()
    result = recognize(catalog, endpoint, messages)
    assert result["intents"] == []
    assert result["purchase_intake"]["status"] == "needs_review"
    assert result["purchase_intake"]["reason"] == reason
    assert endpoint.requests == []


def test_model_failure_does_not_leak_details(catalog):
    endpoint = ScriptedModel(IntegrationUnavailable("private upstream failure detail"))
    result = recognize(catalog, endpoint, [{"text": COLLECTOR_TEXT}])
    assert result["intents"] == []
    assert result["purchase_intake"]["status"] == "needs_review"
    assert result["purchase_intake"]["reason"] == "recognition_unavailable"
    assert "private upstream" not in json.dumps(result)


def test_brand_and_ram_are_hard_filters_with_exact_gb_aliases():
    filters = {"brand": "HUAWEI", "model": COLLECTOR, "memory": "16 GB", "capacity": "512Gb"}
    assert validate_filters(filters) == {"brand": "华为", "model": COLLECTOR, "memory": "16G", "capacity": "512G"}
    product = {"id": "listing", "stock_id": "stock", "brand": "华为", "model": COLLECTOR,
               "memory": "16G", "capacity": "512 GB", "status": "available", "quantity": 2}
    assert exact_match(product, filters)
    for changes in ({"brand": "荣耀"}, {"brand": ""}, {"memory": "12G"}, {"memory": None},
                    {"memory": "16G+512G"}, {"capacity": "0.5TB"}):
        assert not exact_match({**product, **changes}, filters)
    result = validate_snapshot({"permission_checked": True, "quantity_reliable": True,
                                "products": [product, {**product, "id": "wrong-ram", "stock_id": "other", "memory": "12G"}]}, filters)
    assert result["products"] == [product]
    assert result["quantity"] == 2
