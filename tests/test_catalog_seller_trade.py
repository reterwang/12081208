"""Seller posts retain catalog and source evidence without creating purchase intents."""

from copy import deepcopy

import pytest

from middle_platform.contracts import IntegrationUnavailable
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogTradeRecognizer
from middle_platform.seller import validate_seller_evidence
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call


SAMPLES = [
    ("18promax 256g 红色 刚刚激活 未使用  9666", "18promax", "18-pm", "iPhone 18 Pro Max", "256G", "红色", 9666,
     ["刚刚激活", "未使用"]),
    ("国行13 256换电芯 🔋94白色 小花差点零售够卖1350💰", "13", "13", "iPhone 13", "256G", "白色", 1350,
     ["国行", "换电芯", "🔋94", "小花差点零售"]),
    ("防漏17promax512橙色🔋91屏亮框一点伤没有前头有两个老小的彩点了，可以忽略7400.",
     "17promax", "17-pm", "iPhone 17 Pro Max", "512G", "橙色", 7400,
     ["🔋91", "屏亮框一点伤没有", "前头有两个老小的彩点了"]),
]


@pytest.fixture
def catalog():
    return PhoneCatalog({"records": [{"brand_id": "apple", "brand": "苹果", "series_id": "iphone", "series": "iPhone",
        "model_id": sample[2], "model": sample[3], "attributes": {}} for sample in SAMPLES]}, "synthetic-seller-catalog")


def seller(sample, event_id="original"):
    text, query, model_id, model, capacity, color, price, notes = sample
    return {"intent": "sell", "brand_source": "catalog", "model_name": query, "catalog_model_id": model_id,
        "filters": {"brand": "苹果", "model": model, "capacity": capacity, "color": color},
        "quoted_price": price, "condition_notes": notes, "source_message_ids": [event_id], "source_links": []}


def recognize(catalog, endpoint, messages, *, max_calls=6):
    return CatalogTradeRecognizer(endpoint, "offline-seller-model", catalog,
                                  max_calls=max_calls, max_tokens=4096).recognize(messages, {"merchant_id": "private-merchant"})


@pytest.mark.parametrize("sample", SAMPLES)
def test_original_seller_examples_keep_specs_prices_damage_but_require_links_for_admission(catalog, sample):
    intent = seller(sample)
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
        tool_call("lookup_phone_models", {"query": sample[1]}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"message_id": "original", "text": sample[0]}])
    assert result["intents"] == []
    evidence = result["seller_intake"]
    assert evidence["intents"] == [intent]
    assert evidence["status"] == "needs_review" and evidence["reasons"] == ["product_link_missing"]
    assert evidence["lookups"][0]["query"] == sample[1]
    assert "private-merchant" not in str(endpoint.requests)


@pytest.mark.parametrize("sample", SAMPLES)
def test_linked_seller_examples_are_eligible_without_inventory_queries(catalog, sample):
    link = "https://short.example/phone"
    intent = {**seller(sample), "source_links": [link]}
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
        tool_call("lookup_phone_models", {"query": sample[1]}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"message_id": "original", "text": sample[0] + " " + link}])
    assert result["intents"] == [intent]
    assert result["seller_intake"]["status"] == "recognized"


def test_same_batch_keeps_three_originals_and_separate_prices(catalog):
    messages = [{"message_id": "post-" + str(index), "text": sample[0]} for index, sample in enumerate(SAMPLES)]
    intents = [seller(sample, message["message_id"]) for sample, message in zip(SAMPLES, messages)]
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
        *(tool_call("lookup_phone_models", {"query": sample[1]}) for sample in SAMPLES),
        tool_call("finish", {"intents": intents}))
    result = recognize(catalog, endpoint, messages)
    assert result["seller_intake"]["intents"] == intents
    assert [item["quoted_price"] for item in intents] == [9666, 1350, 7400]


def test_multi_link_message_falls_back_to_verbatim_link_intent_when_seller_model_has_no_intents(catalog):
    first = "#小程序://侠客汇/abc123"
    second = "#小程序://侠客汇/def456"
    text = f"iPhone 16 128G 3600 {first}\n\niPhone 17 Pro Max 512G 7800 {second}"
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}), tool_call("finish", {"intents": []}))
    result = recognize(catalog, endpoint, [{"message_id": "original", "text": text}])
    lifted, = result["intents"]
    assert lifted["intent"] == "sell"
    assert lifted["source_message_ids"] == ["original"]
    assert lifted["source_links"] == [first, second]
    assert result["seller_intake"]["status"] == "recognized"


def test_single_link_unresolved_seller_intent_is_lifted_for_business_admission(catalog):
    link = "#小程序://侠客汇/VvQHvhDQSkTnGfo"
    text = f"赣州 iPad11 国行128G 银色 {link}"
    intent = {"intent": "sell", "brand_source": "unresolved", "model_name": "iPad11",
              "filters": {"capacity": "128G", "color": "银色"}, "condition_notes": ["国行"],
              "source_message_ids": ["original"], "source_links": [link]}
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
        tool_call("lookup_phone_models", {"query": "iPad11"}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"message_id": "original", "text": text}])
    lifted, = result["intents"]
    assert lifted["intent"] == "sell"
    assert lifted["source_links"] == [link] and lifted["source_message_ids"] == ["original"]
    assert result["seller_intake"]["status"] == "needs_review"
    assert "model_unresolved" in result["seller_intake"]["reasons"]
    assert result["seller_intake"]["intents"] == [intent]


@pytest.mark.parametrize("corrupt", ["foreign_source", "foreign_link", "invented_condition", "cross_message_model", "nonfinite_price"])
def test_invalid_seller_evidence_never_reaches_business(catalog, corrupt):
    sample = SAMPLES[0]
    intent = seller(sample)
    lookups = [catalog.lookup(sample[1])]
    if corrupt == "foreign_source":
        intent["source_message_ids"] = ["another-event"]
    elif corrupt == "foreign_link":
        intent["source_links"] = ["https://foreign.example/product"]
    elif corrupt == "invented_condition":
        intent["condition_notes"] = ["无修"]
    elif corrupt == "cross_message_model":
        intent["catalog_model_id"] = SAMPLES[2][2]
        intent["filters"]["model"] = SAMPLES[2][3]
        lookups.append(catalog.lookup(SAMPLES[2][1]))
    else:
        intent["quoted_price"] = float("nan")
    with pytest.raises(ValueError):
        validate_seller_evidence({"intents": [intent]}, lookups, [{"message_id": "original", "text": sample[0]}])


def test_seller_model_unavailability_is_explicit_without_backend_or_send_calls(catalog):
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}), IntegrationUnavailable("secret endpoint details"))
    result = recognize(catalog, endpoint, [{"message_id": "original", "text": SAMPLES[0][0]}])
    assert result["seller_intake"]["status"] == "unavailable"
    assert result["seller_intake"]["reasons"] == ["model_unavailable"]
    assert "secret" not in str(result)


def test_ordinary_chat_is_distinguished_from_ambiguous_seller(catalog):
    for review in (False, True):
        endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
            tool_call("finish", {"intents": [], "needs_review": review}))
        result = recognize(catalog, endpoint, [{"message_id": "original", "text": "今天这个价再看看"}])
        assert result["seller_intake"]["status"] == ("needs_review" if review else "not_seller")


def test_seller_cannot_use_inventory_tools_and_malformed_output_can_be_corrected(catalog):
    intent = seller(SAMPLES[0])
    invalid = deepcopy(intent)
    invalid["condition_notes"] = ["无修"]
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
        tool_call("query_goods", {"filters": {}}), tool_call("lookup_phone_models", {"query": SAMPLES[0][1]}),
        tool_call("finish", {"intents": [invalid]}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, [{"message_id": "original", "text": SAMPLES[0][0]}])
    assert result["seller_intake"]["intents"] == [intent]
    assert "error" in endpoint.requests[2]["messages"][-1]["content"]


def test_seller_attributes_require_each_original_evidence_fragment(catalog):
    sample = SAMPLES[1]
    intent = seller(sample)
    intent.update(attributes={"battery_health": 94, "location": "国行"},
                  attribute_evidence={"battery_health": "🔋94", "location": "国行"})
    validate_seller_evidence({"intents": [intent]}, [catalog.lookup(sample[1])],
                             [{"message_id": "original", "text": sample[0]}])
    for changes in ({"attribute_evidence": {"battery_health": "电池100", "location": "国行"}},
                    {"attribute_evidence": {"location": "国行"}},
                    {"attributes": {"battery_health": 101, "location": "国行"}}):
        with pytest.raises(ValueError):
            validate_seller_evidence({"intents": [{**intent, **changes}]}, [catalog.lookup(sample[1])],
                                     [{"message_id": "original", "text": sample[0]}])
