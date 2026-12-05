import copy
import json

import pytest

from middle_platform.contracts import IntegrationUnavailable, exact_match, validate_filters, validate_snapshot
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogPurchaseTradeRecognizer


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


@pytest.mark.parametrize("source,query,intent,reason", [
    (COLLECTOR_TEXT, "Mate X6", purchase_intent(catalog_model_id="base", filters={"brand": "华为", "model": "华为 Mate X6"}),
     "version_not_in_model"),
    ("vivo X200 Lite，要一台", "vivo X200 Lite", {"intent": "buy", "brand_source": "explicit", "version": "e",
                                              "catalog_model_id": "vivo-200-lite", "filters": {"brand": "vivo", "model": "vivo X200 Lite"}},
     "version_not_in_model"),
    ("13 Pro 256谁有", "13 Pro", {"intent": "buy", "brand_source": "unresolved", "model_name": "13 Pro",
                               "filters": {"capacity": "256G"}, "model_candidates": [
                                   {"model_id": "apple-13", "model": "iPhone 13 Pro", "brand": "苹果"},
                                   {"model_id": "xiaomi-13", "model": "小米 13 Pro", "brand": "小米"},
                               ]}, "model_unresolved"),
])
def test_unsupported_or_ambiguous_purchase_retains_evidence_without_creating_a_buy(catalog, source, query, intent, reason):
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": query}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"text": source}])
    assert result["intents"] == []
    assert result["purchase_intake"]["status"] == "needs_review"
    assert result["purchase_intake"]["reason"] == reason
    assert result["purchase_intake"]["intent"] == intent


@pytest.mark.parametrize("source,fields,expected", [
    ("华为 Mate X6 典藏版，红色蓝色都行，要一台", {"options": {"color": ["红色", "蓝色"]}},
     {"options": {"color": ["红色", "蓝色"]}}),
    ("华为 Mate X6 典藏版，有原机没", {"requirements": {"original": True}}, {"original": True}),
])
def test_structured_purchase_conditions_remain_effective_and_original_evidence_is_preserved(catalog, source, fields, expected):
    intent = purchase_intent(**fields)
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": COLLECTOR}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"text": source}])
    assert result["purchase_intake"]["status"] == "recognized"
    assert result["purchase_intake"]["intent"] == intent
    assert result["intents"][0]["filters"] == {"brand": "华为", "model": COLLECTOR, "memory": "16G", "capacity": "512G", **expected}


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
    with pytest.raises(IntegrationUnavailable, match="^catalog purchase recognition is unavailable$") as failure:
        recognize(catalog, endpoint, [{"text": COLLECTOR_TEXT}])
    assert failure.value.__suppress_context__ is True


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
