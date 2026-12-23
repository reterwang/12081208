"""Offline tool-loop coverage for conditional purchase preferences."""

import json

import pytest

from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.purchase_guidance import clarification, direct_foldable_ambiguity
from middle_platform.recognition import CatalogPurchaseTradeRecognizer, _purchase_preference_parts, _stated_limits
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call


@pytest.fixture
def catalog():
    return PhoneCatalog({"records": [{"brand_id": "apple", "brand": "苹果", "series_id": "16",
        "series": "16", "model_id": "pm", "model": "iPhone 16 Pro Max", "attributes": {}}]}, "offline")


def recognize(catalog, suffix, *, changes=None, requirements=None, needs_review=False, basic=None):
    source = (basic or "求16pm512 89电 5500靓机") + "，" + suffix
    intent = {"intent": "buy", "brand_source": "catalog", "model_name": "16pm", "catalog_model_id": "pm",
        "version": "Pro Max", "filters": {"brand": "苹果", "model": "iPhone 16 Pro Max", "capacity": "512G",
        "price_max": 5500, "condition": "靓机", **(changes or {})},
        "requirements": requirements if requirements is not None else {"battery_min": 89},
        "needs_review": needs_review, "reason": suffix}
    intent["filters"] = {key: value for key, value in intent["filters"].items() if value is not None}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "16pm"}),
        tool_call("finish", {"intents": [intent]}),
        tool_call("finish", {"intents": [intent]}))
    agent = CatalogPurchaseTradeRecognizer(endpoint, "offline", catalog, max_calls=3, max_tokens=512)
    result = agent.recognize([{"text": "@侠客联盟-AI小助手 " + source}], {})
    return result, endpoint, source


@pytest.mark.parametrize("suffix", ["如白色和高电或100电能加", "如果白色和满电可以加价",
    "要是高电能加", "若是100电愿意加价", "有白色的话可加", "如电池高一点加点钱也行"])
def test_preferences_preserve_basic_conditions_and_original_input(catalog, suffix):
    result, endpoint, source = recognize(catalog, suffix)
    assert result["purchase_intake"]["status"] == "recognized"
    assert result["intents"][0]["filters"] == {"brand": "苹果", "model": "iPhone 16 Pro Max",
        "capacity": "512G", "condition": "靓机", "price_max": 5500, "battery_min": 89}
    assert result["purchase_intake"]["preference_original"] == suffix
    payload = json.loads(endpoint.requests[0]["messages"][1]["content"])
    assert payload["messages"][0]["text"].endswith(source)
    assert payload["purchase_guidance"] == {"basic_request": "求16pm512 89电 5500靓机", "preference_original": suffix}
    assert "不推算或提高预算" in endpoint.requests[0]["messages"][0]["content"]


@pytest.mark.parametrize("changes,requirements", [({"price_max": 5700}, None), ({"capacity": "256G"}, None),
    ({"color": "白色"}, None), ({"condition": "小花"}, None), ({}, {"battery_min": 100})])
def test_preferences_never_mask_changed_hard_conditions(catalog, changes, requirements):
    result, _, _ = recognize(catalog, "如白色和高电或100电能加", changes=changes, requirements=requirements)
    assert not result["intents"] and result["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("changes,requirements", [({"capacity": None}, None), ({"condition": None}, None), ({}, {})])
def test_restore_basic_request_without_enforcing_premium_preferences(catalog, changes, requirements):
    result, _, _ = recognize(catalog, "如白色和高电或100电能加", changes=changes, requirements=requirements)
    assert result["intents"][0]["filters"] == {"brand": "苹果", "model": "iPhone 16 Pro Max",
        "capacity": "512G", "condition": "靓机", "price_max": 5500, "battery_min": 89}


def test_omitted_bare_budget_is_completed_without_increase(catalog):
    result, _, _ = recognize(catalog, "如白色能加", changes={"price_max": None})
    assert result["purchase_intake"]["status"] == "recognized"
    assert result["intents"][0]["filters"]["price_max"] == 5500


def test_existing_review_is_never_cleared(catalog):
    result, _, _ = recognize(catalog, "如白色能加", needs_review=True)
    assert result["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("suffix", ["如高电必须换电池能加", "如白色能加200", "如白色能加但不要国行"])
def test_uncertain_conditional_premium_stays_under_review(catalog, suffix):
    result, _, _ = recognize(catalog, suffix)
    assert result["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("suffix", ["如白色必须100电能加", "如白色能加200", "如白色能加但不要国行",
    "如白色能加，预算改6000", "白色100电", "如白色或弹窗电池能加", "如果白色", "如白色能加不要有锁"])
def test_uncertain_suffix_is_not_removed(suffix):
    source = "求16pm512 89电 5500靓机，" + suffix
    assert _purchase_preference_parts(source) == (source, "")


@pytest.mark.parametrize("basic", ["求16pm512 89电 总价5500靓机", "求16pm512 89电 5500靓机 不要国行"])
def test_other_unsupported_conditions_still_require_review(catalog, basic):
    result, _, _ = recognize(catalog, "如白色能加", basic=basic)
    assert result["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("source", ["89电 5500", "电池89 5500", "89电 裸价5500"])
def test_battery_and_bare_price_remain_independent(source):
    assert _stated_limits(source) == {"battery_min": {89}, "price_max": {5500}}


def test_unbranded_numeric_model_is_not_forced_into_brand_clarification():
    assert direct_foldable_ambiguity("找13 256G小花") is None
    assert direct_foldable_ambiguity("找十三、二五六七小花") is None


def test_numeric_thirteen_defaults_to_apple_when_catalog_has_apple_candidate():
    intake = {"intent": {"model_name": "13", "model_candidates": [
        {"brand": "苹果", "model": "iPhone 13"}, {"brand": "小米", "model": "小米 13"}]}}
    assert clarification(intake, "找13 256G小花", None) == {}


def test_chinese_numeric_model_keeps_brand_clarification():
    intake = {"intent": {"model_name": "十三", "model_candidates": [
        {"brand": "苹果", "model": "iPhone 13"}, {"brand": "小米", "model": "小米 13"}]}}
    result = clarification(intake, "找十三 256G小花", None)
    assert result["field"] == "brand" and result["choices"] == ["苹果", "小米"]


def test_huawei_foldable_fallback_lists_base_catalog_models_not_series():
    records = [{"brand_id": "华为", "brand": "华为", "series_id": "Mate X", "series": "华为·Mate X系列",
                "model_id": model, "model": "华为 " + model, "attributes": {}}
               for model in ("Mate X5", "Mate X5 典藏版", "Mate X6", "Mate X6 鸿蒙NEXT先锋版",
                             "Mate XT 2 非凡大师")]
    phones = PhoneCatalog({"records": records}, "offline")

    intake = direct_foldable_ambiguity("给我找华为折叠屏靓机")
    guidance = clarification({"intent": intake}, "给我找华为折叠屏靓机", phones)

    assert guidance["choices"] == ["Mate X6", "Mate X5", "Mate XT 2"]
