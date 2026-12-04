import copy
import json

import pytest

from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import ControlledRecognizer, TradeRecognizer
from middle_platform.store import TradeStore


MODEL_15 = "iPhone 15 Pro"
MODEL_16 = "iPhone 16 Pro"
LINK_15 = "https://goods.invalid/15"
LINK_16 = "https://goods.invalid/16"
ITEM_15 = "iPhone 15 Pro 256G 蓝色 靓机 报价3000 数量2台 电池90 全原"
ITEM_16 = "iPhone 16 Pro 512G 黑色 小花 报价4000 数量3台 电池80 换屏"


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
        return next(self.responses)


@pytest.fixture
def catalog():
    return PhoneCatalog({"records": [
        {"brand_id": "apple", "brand": "苹果", "series_id": "iphone", "series": "iPhone",
         "model_id": identifier, "model": model, "attributes": {}}
        for identifier, model in (("apple-15-pro", MODEL_15), ("apple-16-pro", MODEL_16))
    ]}, "seller-catalog-digest")


def seller_intent(**changes):
    return {"intent": "sell", "brand_source": "explicit", "model_name": MODEL_15,
            "catalog_model_id": "apple-15-pro", "version": "Pro",
            "filters": {"brand": "苹果", "model": MODEL_15, "capacity": "256G", "color": "蓝色", "condition": "靓机"},
            "quantity": 2, "quoted_price": 3000, "source_message_ids": ["source-15"], "source_links": [LINK_15],
            "item_text": ITEM_15, "price_evidence": "报价3000", "quantity_evidence": "数量2台",
            "condition_notes": ["电池90", "全原"], "attributes": {"battery_health": 90, "original": True},
            "attribute_evidence": {"battery_health": "电池90", "original": "全原"}, **changes}


def second_seller_intent(**changes):
    return seller_intent(model_name=MODEL_16, catalog_model_id="apple-16-pro",
        filters={"brand": "苹果", "model": MODEL_16, "capacity": "512G", "color": "黑色", "condition": "小花"},
        quantity=3, quoted_price=4000, source_message_ids=["source-16"], source_links=[LINK_16],
        item_text=ITEM_16, price_evidence="报价4000", quantity_evidence="数量3台",
        condition_notes=["电池80", "换屏"], attributes={"battery_health": 80, "original": False},
        attribute_evidence={"battery_health": "电池80", "original": "换屏"}, **changes)


def recognize(tmp_path, catalog, intents, *, messages=None, queries=(MODEL_15,), require_catalog=True):
    endpoint = ScriptedModel(*(tool_call("lookup_phone_models", {"query": query}) for query in queries),
                             tool_call("finish", {"intents": intents}))
    controlled = ControlledRecognizer(endpoint, "offline-seller", max_calls=5, max_tokens=2048)
    store = TradeStore(tmp_path / "trade.db", "seller-test")
    recognizer = TradeRecognizer(controlled, object(), store, object(), catalog=catalog,
                                 require_catalog=require_catalog)
    return recognizer.recognize(messages or [{"message_id": "source-15", "text": ITEM_15 + " " + LINK_15}],
                                {"merchant_id": "seller", "group_id": "group"}), endpoint


def test_standard_trade_recognizer_preserves_each_seller_field_and_original_evidence(tmp_path, catalog):
    intent = seller_intent()
    result, endpoint = recognize(tmp_path, catalog, [intent])
    assert result["seller_intake"]["status"] == "recognized"
    assert result["seller_intake"]["model"] == "offline-seller"
    assert result["seller_intake"]["catalog_sha256"] == "seller-catalog-digest"
    assert result["seller_intake"]["intents"] == [intent]
    assert result["seller_intake"]["items"][0] == {
        "intent_index": 0, "source_message_ids": ["source-15"], "source_links": [LINK_15],
        "source_text": ITEM_15 + " " + LINK_15, "status": "recognized", "reasons": [],
        "raw_intent": intent, "effective_intent": result["intents"][0],
    }
    assert result["intents"][0]["quoted_price"] == 3000
    assert result["intents"][0]["quantity"] == 2
    assert result["intents"][0]["attributes"] == {"battery_health": 90, "original": True}
    assert result["intents"][0]["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "蓝色", "condition": "靓机"}
    finish = next(tool["function"] for tool in endpoint.requests[0]["tools"] if tool["function"]["name"] == "finish")
    assert {"item_text", "price_evidence", "attribute_evidence"} <= finish["parameters"]["properties"]["intents"]["items"]["properties"].keys()


@pytest.mark.parametrize("changes,reason", [
    ({"quoted_price": 4000}, "price_evidence_unverified"),
    ({"price_evidence": "电池90"}, "price_evidence_unverified"),
    ({"quantity": 3}, "quantity_evidence_unverified"),
    ({"quantity_evidence": "电池90"}, "quantity_evidence_unverified"),
    ({"attributes": {"battery_health": 80, "original": True}}, "attribute_evidence_unverified"),
])
def test_legal_numeric_fields_cannot_borrow_a_different_value_or_semantic(tmp_path, catalog, changes, reason):
    intent = seller_intent(**changes)
    customer_service = {"intent": "customer_service"}
    result, endpoint = recognize(tmp_path, catalog, [intent, customer_service])
    assert result["intents"] == [customer_service]
    assert result["seller_intake"]["status"] == "needs_review"
    assert reason in result["seller_intake"]["items"][0]["reasons"]
    assert result["seller_intake"]["items"][0]["raw_intent"] == intent
    assert len(endpoint.requests) == 2


@pytest.mark.parametrize("price_text", ["总价3000元", "打包价3000元", "总计3000元", "合计3000元",
                                       "共计3000元", "整批报价3000元", "总报价3000元", "3000元打包",
                                       "3000元打包 单价1500元", "共3000元"])
@pytest.mark.parametrize("bare_evidence", [False, True])
def test_total_seller_amount_is_not_a_unit_price_even_with_a_bare_amount_fragment(
        tmp_path, catalog, price_text, bare_evidence):
    item_text = ITEM_15.replace("报价3000", price_text)
    intent = seller_intent(item_text=item_text, price_evidence="3000元" if bare_evidence else price_text)
    clarification = {"intent": "clarify", "text": "请确认单价"}
    result, _ = recognize(tmp_path, catalog, [intent, clarification],
        messages=[{"message_id": "source-15", "text": item_text + " " + LINK_15}])
    assert result["intents"] == [clarification]
    item, = result["seller_intake"]["items"]
    assert item["status"] == "needs_review" and "price_evidence_unverified" in item["reasons"]
    assert item["raw_intent"] == intent and "effective_intent" not in item


@pytest.mark.parametrize("price_text,evidence,price", [("单价3000元", "单价3000元", 3000), ("每台3000元", "每台3000元", 3000),
    ("单价3000元，总价6000元", "单价3000元", 3000), ("总计6000元，单价3000元", "单价3000元", 3000),
    ("单价1500元 总价3000元", "单价1500元", 1500), ("3000元打包 单价1500元", "单价1500元", 1500)])
def test_explicit_seller_unit_price_stays_independent_from_a_separate_total(tmp_path, catalog, price_text, evidence, price):
    item_text = ITEM_15.replace("报价3000", price_text)
    intent = seller_intent(item_text=item_text, price_evidence=evidence, quoted_price=price)
    result, _ = recognize(tmp_path, catalog, [intent],
        messages=[{"message_id": "source-15", "text": item_text + " " + LINK_15}])
    assert result["seller_intake"]["status"] == "recognized"
    assert result["intents"][0]["quoted_price"] == price
    assert result["seller_intake"]["items"][0]["raw_intent"] == intent


def test_two_original_posts_keep_independent_model_price_quantity_and_links(tmp_path, catalog):
    first, second = seller_intent(), second_seller_intent()
    messages = [{"message_id": "source-15", "text": ITEM_15 + " " + LINK_15},
                {"message_id": "source-16", "text": ITEM_16 + " " + LINK_16}]
    result, _ = recognize(tmp_path, catalog, [first, second], messages=messages, queries=(MODEL_15, MODEL_16))
    assert result["seller_intake"]["status"] == "recognized"
    assert [(item["quoted_price"], item["quantity"], item["source_links"], item["model_name"])
            for item in result["intents"]] == [(3000, 2, [LINK_15], MODEL_15), (4000, 3, [LINK_16], MODEL_16)]


def test_one_original_post_can_preserve_two_disjoint_item_extractions(tmp_path, catalog):
    first = seller_intent()
    second = second_seller_intent()
    second.update(source_message_ids=["source-15"], source_links=[LINK_15])
    text = ITEM_15 + "；" + ITEM_16 + " " + LINK_15
    result, _ = recognize(tmp_path, catalog, [first, second], messages=[{"message_id": "source-15", "text": text}],
                          queries=(MODEL_15, MODEL_16))
    assert result["seller_intake"]["status"] == "recognized"
    assert len(result["intents"]) == 2
    assert [item["raw_intent"]["item_text"] for item in result["seller_intake"]["items"]] == [ITEM_15, ITEM_16]
    assert [item["source_text"] for item in result["seller_intake"]["items"]] == [text, text]


@pytest.mark.parametrize("changes", [
    {"source_message_ids": ["source-16"]},
    {"source_links": [LINK_16]},
    {"quoted_price": 4000, "price_evidence": "报价4000"},
    {"quantity": 3, "quantity_evidence": "数量3台"},
    {"attributes": {"battery_health": 80, "original": False},
     "attribute_evidence": {"battery_health": "电池80", "original": "换屏"}},
    {"catalog_model_id": "apple-16-pro", "filters": {"brand": "苹果", "model": MODEL_16, "capacity": "512G"}},
])
def test_two_posts_cannot_exchange_sources_prices_quantities_attributes_or_models(tmp_path, catalog, changes):
    first = seller_intent(**changes)
    second = second_seller_intent()
    messages = [{"message_id": "source-15", "text": ITEM_15 + " " + LINK_15},
                {"message_id": "source-16", "text": ITEM_16 + " " + LINK_16}]
    result, _ = recognize(tmp_path, catalog, [first, second], messages=messages, queries=(MODEL_15, MODEL_16))
    assert result["seller_intake"]["status"] == "needs_review"
    assert result["seller_intake"]["items"][0]["status"] == "needs_review"
    assert result["seller_intake"]["items"][1]["status"] == "recognized"
    assert len(result["intents"]) == 1
    assert result["intents"][0]["source_message_ids"] == ["source-16"]


@pytest.mark.parametrize("changes,reason", [
    ({"item_text": ITEM_15 + "；" + ITEM_16, "quoted_price": 4000, "price_evidence": "报价4000"}, "item_evidence_unverified"),
    ({"item_text": ITEM_15 + "；" + ITEM_16, "filters": {"brand": "苹果", "model": MODEL_15, "capacity": "512G"}}, "item_evidence_unverified"),
    ({"filters": {"brand": "苹果", "model": MODEL_15, "capacity": "512G"}}, "item_evidence_unverified"),
    ({"version": "Pro Max"}, "model_unresolved"),
])
def test_same_post_item_boundaries_prevent_borrowing_price_version_or_specification(tmp_path, catalog, changes, reason):
    first = seller_intent(**changes)
    second = second_seller_intent()
    second.update(source_message_ids=["source-15"], source_links=[LINK_15])
    text = ITEM_15 + "；" + ITEM_16 + " " + LINK_15
    result, _ = recognize(tmp_path, catalog, [first, second], messages=[{"message_id": "source-15", "text": text}],
                          queries=(MODEL_15, MODEL_16))
    assert result["seller_intake"]["items"][0]["status"] == "needs_review"
    assert reason in result["seller_intake"]["items"][0]["reasons"]
    assert len(result["intents"]) == 1


@pytest.mark.parametrize("source,replacements,reason", [
    (ITEM_15.replace("全原", "换屏"), {"condition_notes": ["电池90", "换屏"],
        "attribute_evidence": {"battery_health": "电池90", "original": "换屏"}}, "attribute_evidence_unverified"),
    (ITEM_15.replace("全原", "未换屏"), {"attributes": {"battery_health": 90, "original": False},
        "condition_notes": ["电池90", "未换屏"],
        "attribute_evidence": {"battery_health": "电池90", "original": "换屏"}}, "attribute_evidence_unverified"),
    (ITEM_15.replace("全原", "不是国行"), {"attributes": {"location": "国行"},
        "condition_notes": ["不是国行"], "attribute_evidence": {"location": "不是国行"}}, "attribute_evidence_unverified"),
    (ITEM_15.replace("全原", "国行"), {"attributes": {"purchase_channel": "国行"},
        "condition_notes": ["国行"], "attribute_evidence": {"purchase_channel": "国行"}}, "attribute_evidence_unverified"),
    (ITEM_15.replace("电池90", "电池90以下"), {}, "attribute_evidence_unverified"),
    (ITEM_15.replace("报价3000", "报价3000/5"), {}, "price_evidence_unverified"),
    (ITEM_15.replace("报价3000", "报价3000万"), {}, "price_evidence_unverified"),
    (ITEM_15.replace("数量2台", "最多数量2台"), {}, "quantity_evidence_unverified"),
    (ITEM_15.replace("数量2台", "数量两三台"), {"quantity": 3, "quantity_evidence": "数量两三台"}, "quantity_evidence_unverified"),
])
def test_negated_qualified_or_conflicting_evidence_cannot_become_a_reported_fact(tmp_path, catalog, source, replacements, reason):
    intent = seller_intent(item_text=source, **replacements)
    result, _ = recognize(tmp_path, catalog, [intent], messages=[{"message_id": "source-15", "text": source + " " + LINK_15}])
    assert result["intents"] == []
    assert reason in result["seller_intake"]["items"][0]["reasons"]


def test_identical_items_from_one_message_are_preserved_for_review_without_counting_them_twice(tmp_path, catalog):
    intent = seller_intent()
    result, _ = recognize(tmp_path, catalog, [intent, copy.deepcopy(intent)])
    assert result["intents"] == []
    assert len(result["seller_intake"]["items"]) == 2
    assert all("item_evidence_unverified" in item["reasons"] for item in result["seller_intake"]["items"])


@pytest.mark.parametrize("changes,reason", [
    ({"source_links": []}, "product_link_missing"),
    ({"source_message_ids": ["unknown"]}, "source_unverified"),
    ({"source_message_ids": ["source-15", "source-16"]}, "seller_schema_invalid"),
    ({"quoted_price": "3000"}, "seller_schema_invalid"),
    ({"quantity": True}, "seller_schema_invalid"),
    ({"quantity": 2.0}, "seller_schema_invalid"),
    ({"attributes": {"battery_health": 101}}, "seller_schema_invalid"),
    ({"model_options": []}, "seller_schema_invalid"),
    ({"model_name": MODEL_16}, "item_evidence_unverified"),
    ({"catalog_model_id": "not-in-catalog"}, "model_unresolved"),
])
def test_invalid_or_incomplete_seller_is_retained_per_item_without_losing_other_intents(tmp_path, catalog, changes, reason):
    intent = seller_intent(**changes)
    general = [{"intent": "revise", "demand_id": "existing", "filters": {"price_max": 3200}},
               {"intent": "cancel", "demand_id": "other"}, {"intent": "complete", "demand_id": "done", "quantity": 1},
               {"intent": "sold", "publication_id": "source-publication", "quantity": 1},
               {"intent": "customer_service"}, {"intent": "clarify", "text": "请确认具体事项"}, {"intent": "chat"}]
    result, _ = recognize(tmp_path, catalog, [intent, *general])
    assert result["intents"] == general
    assert result["seller_intake"]["intents"] == [intent]
    assert reason in result["seller_intake"]["items"][0]["reasons"]
    assert "effective_intent" not in result["seller_intake"]["items"][0]
    if intent["source_message_ids"] == ["source-15"]:
        assert result["seller_intake"]["items"][0]["source_text"] == ITEM_15 + " " + LINK_15


def test_catalog_failure_blocks_only_seller_and_retains_its_loading_status(tmp_path):
    customer_service = {"intent": "customer_service"}
    result, _ = recognize(tmp_path, None, [seller_intent(), customer_service], queries=())
    assert result["intents"] == [customer_service]
    assert result["seller_intake"]["status"] == "needs_review"
    assert result["seller_intake"]["catalog_status"] == {"state": "not_configured"}
    assert "catalog_unavailable" in result["seller_intake"]["reasons"]


def test_old_generic_offline_sell_contract_is_preserved_without_a_required_catalog(tmp_path):
    intent = {"intent": "sell", "filters": {"model": MODEL_15}, "quantity": 2, "quoted_price": 3000}
    result, _ = recognize(tmp_path, None, [intent], require_catalog=False, queries=())
    assert result == {"intents": [intent]}


def test_successful_seller_and_catalog_buy_coexist_in_the_same_generic_response(tmp_path, catalog):
    purchase = {"intent": "buy", "brand_source": "explicit", "model_name": MODEL_16, "catalog_model_id": "apple-16-pro",
                "version": "Pro", "filters": {"brand": "苹果", "model": MODEL_16, "capacity": "512G"}}
    messages = [{"message_id": "source-15", "text": ITEM_15 + " " + LINK_15},
                {"message_id": "buyer", "text": "求购iPhone 16 Pro 512G"}]
    result, _ = recognize(tmp_path, catalog, [seller_intent(), purchase], messages=messages, queries=(MODEL_15, MODEL_16))
    assert [intent["intent"] for intent in result["intents"]] == ["sell", "buy"]
    assert result["seller_intake"]["status"] == "recognized"
    assert result["purchase_intake"]["status"] == "recognized"


def test_explicit_ram_warranty_location_and_channel_are_preserved_when_their_semantics_match(tmp_path, catalog):
    text = ITEM_15.replace("256G", "16+512").replace("数量2台", "数量两台") + " 国行 卡贴 保修30天"
    intent = seller_intent(item_text=text, memory="16GB", filters={"brand": "苹果", "model": MODEL_15, "capacity": "512 GB"},
        quantity_evidence="数量两台", attributes={"battery_health": 90, "original": True, "location": "国行",
                                                "purchase_channel": "卡贴", "warranty_days": 30},
        attribute_evidence={"battery_health": "电池90", "original": "全原", "location": "国行",
                            "purchase_channel": "卡贴", "warranty_days": "保修30天"})
    result, _ = recognize(tmp_path, catalog, [intent], messages=[{"message_id": "source-15", "text": text + " " + LINK_15}])
    assert result["seller_intake"]["status"] == "recognized"
    assert result["intents"][0]["filters"] == {"brand": "苹果", "model": "15 Pro", "memory": "16G", "capacity": "512G"}
    assert result["intents"][0]["attributes"]["warranty_days"] == 30


def test_ambiguous_extraction_retains_original_reason_without_accepting_a_partial_guess(tmp_path, catalog):
    intent = seller_intent(needs_review=True, reason="两台报价对应不明")
    result, _ = recognize(tmp_path, catalog, [intent, {"intent": "customer_service"}])
    assert result["intents"] == [{"intent": "customer_service"}]
    assert result["seller_intake"]["items"][0]["reasons"] == ["recognition_ambiguous"]
    assert result["seller_intake"]["items"][0]["raw_intent"]["reason"] == "两台报价对应不明"


def test_malformed_source_metadata_is_preserved_in_raw_extraction_and_safe_to_render(tmp_path, catalog):
    intent = seller_intent(source_message_ids="source-15", source_links={"bad": LINK_15})
    result, _ = recognize(tmp_path, catalog, [intent])
    item = result["seller_intake"]["items"][0]
    assert item["source_message_ids"] == []
    assert item["source_links"] == []
    assert item["raw_intent"] == intent
    assert item["reasons"] == ["seller_schema_invalid"]


@pytest.mark.parametrize("invalid_number,label", [
    (float("nan"), "NaN"), (float("inf"), "Infinity"), (float("-inf"), "-Infinity"),
])
@pytest.mark.parametrize("field", ["quoted_price", "attributes", "extra_evidence"])
def test_invalid_seller_numbers_remain_explicit_and_serializable_without_losing_clarification(
        tmp_path, catalog, invalid_number, label, field):
    marker = {"invalid_number": label}
    changes = {field: invalid_number if field == "quoted_price" else {"battery_health": invalid_number}
               if field == "attributes" else {"nested": [{"value": invalid_number}]}}
    safe_changes = {field: marker if field == "quoted_price" else {"battery_health": marker}
                    if field == "attributes" else {"nested": [{"value": marker}]}}
    intent, safe_intent = seller_intent(**changes), seller_intent(**safe_changes)
    clarification = {"intent": "clarify", "text": "请确认具体商品"}
    result, _ = recognize(tmp_path, catalog, [intent, clarification])
    assert result["intents"] == [clarification]
    assert result["seller_intake"]["status"] == "needs_review"
    assert result["seller_intake"]["intents"] == [safe_intent]
    item = result["seller_intake"]["items"][0]
    assert item["raw_intent"] == safe_intent
    assert item["reasons"] == ["seller_schema_invalid"]
    assert "effective_intent" not in item
    assert json.loads(json.dumps(result, allow_nan=False)) == result


@pytest.mark.parametrize("invalid_number,label", [
    (float("nan"), "NaN"), (float("inf"), "Infinity"), (float("-inf"), "-Infinity"),
])
def test_mixed_buy_and_invalid_seller_keep_every_original_copy_serializable(
        tmp_path, catalog, invalid_number, label):
    purchase = {"intent": "buy", "brand_source": "explicit", "model_name": MODEL_16, "catalog_model_id": "apple-16-pro",
                "version": "Pro", "filters": {"brand": "苹果", "model": MODEL_16, "capacity": "512G"}}
    intent = seller_intent(quoted_price=invalid_number)
    safe_intent = seller_intent(quoted_price={"invalid_number": label})
    clarification = {"intent": "clarify", "text": "请确认具体商品"}
    messages = [{"message_id": "source-15", "text": ITEM_15 + " " + LINK_15},
                {"message_id": "buyer", "text": "求购iPhone 16 Pro 512G"}]
    result, _ = recognize(tmp_path, catalog, [purchase, intent, clarification], messages=messages, queries=(MODEL_15, MODEL_16))
    assert [item["intent"] for item in result["intents"]] == ["buy", "clarify"]
    assert result["intents"][1] == clarification
    assert result["purchase_intake"]["status"] == "recognized"
    assert result["purchase_intake"]["intents"] == [purchase]
    assert result["purchase_intake"]["original_intents"] == [purchase, safe_intent, clarification]
    assert result["seller_intake"]["items"][0]["raw_intent"] == safe_intent
    assert result["seller_intake"]["intents"] == [safe_intent]
    assert result["seller_intake"]["items"][0]["reasons"] == ["seller_schema_invalid"]
    assert "effective_intent" not in result["seller_intake"]["items"][0]
    assert json.loads(json.dumps(result, allow_nan=False)) == result
