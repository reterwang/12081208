"""Offline recognition of merchant shorthand and bounded group model calls."""

import json
import logging
from types import SimpleNamespace

import pytest

from middle_platform import recognition
from middle_platform.contracts import IntegrationUnavailable, JsonEndpoint
from middle_platform.phone_catalog import PhoneCatalog, purchase_catalog_lookup
from middle_platform.purchase import validate_catalog_evidence
from middle_platform.recognition import CatalogPurchaseTradeRecognizer, ControlledRecognizer
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call


@pytest.fixture
def phones():
    models = [("base", "三星", "三星 Galaxy Z Fold8"), ("ultra", "三星", "三星 Galaxy Z Fold8 Ultra"),
              ("iphone", "苹果", "iPhone 16 Pro"), ("galaxy", "三星", "三星 Galaxy S24"),
              ("galaxy-plus", "三星", "三星 Galaxy S24 Plus")]
    return PhoneCatalog({"records": [{"brand_id": brand, "brand": brand, "series_id": brand, "series": brand,
                                      "model_id": identifier, "model": model, "attributes": {}}
                                     for identifier, brand, model in models]}, "offline")


def group_result(phones, endpoint, question, *, limit=12):
    agent = CatalogPurchaseTradeRecognizer(endpoint, "offline", phones, max_calls=limit, max_tokens=512)
    return agent.recognize([{"text": "@侠客联盟-AI小助手 " + question}], {})


def lookup(query):
    return tool_call("lookup_phone_models", {"query": query})


def finish(intent):
    return tool_call("finish", {"intents": [intent]})


def apple_result(phones, detail, *, requirements=None, **filters):
    intent = {"intent": "buy", "brand_source": "catalog", "catalog_model_id": "iphone", "model_name": "16pro",
              "filters": {"brand": "苹果", "model": "iPhone 16 Pro", **filters}}
    if requirements:
        intent["requirements"] = requirements
    return group_result(phones, ScriptedModel(lookup("16pro"), finish(intent), finish(intent)), "找一台16pro " + detail)


@pytest.fixture
def trade_phones():
    rows = [("华为", "华为 Mate X6"), ("华为", "华为 Mate X6 典藏版"), ("荣耀", "荣耀 X6"),
            ("华为", "华为 Mate 80"), ("华为", "华为 Mate 80 RS 非凡大师"),
            ("华为", "华为 Mate XT 2 非凡大师"), ("华为", "华为 Ascend XT2"),
            ("苹果", "iPhone 17 Pro Max"), ("小米", "小米 17 Pro Max"), ("vivo", "vivo X500")]
    rows.extend((brand, prefix + str(generation)) for brand, prefix in (("苹果", "iPhone "), ("小米", "小米 "))
                for generation in (12, 13, 14))
    return PhoneCatalog({"records": [{"brand_id": brand, "brand": brand, "series_id": brand, "series": brand,
                                      "model_id": name, "model": name, "attributes": {}}
                                     for brand, name in rows]}, "offline")


@pytest.mark.parametrize("query,phrase,model,brand,details", [
    ("华为X6", "找4000出头的华为X6", "华为 Mate X6", "华为", {"price_min": 4000.01, "price_max": 4200}),
    ("X6", "找华为 X6 512G", "华为 Mate X6", "华为", {"capacity": "512G"}),
    ("X6", "找Huawei X6 512G", "华为 Mate X6", "华为", {"capacity": "512G"}),
    ("华为X6典藏版", "找华为X6典藏版 512G", "华为 Mate X6 典藏版", "华为", {"capacity": "512G"}),
    ("Mate80非凡大师", "帮找Mate80非凡大师白色 电95以上", "华为 Mate 80 RS 非凡大师", "华为", {"color": "白色"}),
    ("MateXT2", "求购MateXT2 512G", "华为 Mate XT 2 非凡大师", "华为", {"capacity": "512G"}),
    ("17proamx", "17proamx", "iPhone 17 Pro Max", "苹果", {}),
])
def test_catalog_backed_group_shorthands(trade_phones, query, phrase, model, brand, details):
    intent = {"intent": "buy", "brand_source": "explicit" if brand in phrase else "catalog",
              "model_name": query, "catalog_model_id": model, "filters": {"brand": brand, "model": model, **details},
              "model_confirmation": {"source_text": query, "kind": "model_choice", "reason": "目录已核实"}}
    if "电95" in phrase:
        intent["requirements"] = {"battery_min": 95}
    endpoint = ScriptedModel(lookup(query), finish(intent))
    result = group_result(trade_phones, endpoint, phrase, limit=2)
    assert result["intents"] == [{"intent": "buy", "filters": {**intent["filters"], **intent.get("requirements", {})}}]
    assert result["purchase_intake"]["model_inferred"]
    evidence = result["purchase_intake"]["lookups"][0]
    assert (evidence["query"], evidence["match_type"], evidence["total"]) == (query, "alias", 1)


def test_aliases_do_not_override_brands_versions_or_incomplete_evidence(trade_phones):
    for text, query in [("找X6", "X6"), ("找荣耀X6", "X6"), ("找XT2", "XT2"), ("找小米17proamx", "17proamx"),
                        ("找小米的17proamx", "17proamx"), ("找17proamx 小米的", "17proamx"),
                        ("华为X60", "华为X6"), ("找MateXT20", "MateXT2"), ("找华为X6 典藏版", "华为X6")]:
        evidence = purchase_catalog_lookup(trade_phones.lookup, {"query": query}, [text])
        assert not evidence.get("brand_policy")
    missing = PhoneCatalog({"records": trade_phones.records[1:]}, "no-standard")
    assert not purchase_catalog_lookup(missing.lookup, {"query": "华为X6"}, ["找华为X6"])["candidates"]
    with pytest.raises(ValueError):
        purchase_catalog_lookup(trade_phones.lookup, {"query": "华为X6", "brand": "荣耀"}, ["找华为X6"])
    wrong = {"intent": "buy", "brand_source": "explicit", "model_name": "华为X6", "catalog_model_id": "华为 Mate X6",
             "filters": {"brand": "华为", "model": "华为 Mate X6"}}
    rejected = group_result(trade_phones, ScriptedModel(lookup("华为X6"), finish(wrong)), "找华为X6典藏版", limit=2)
    assert not rejected["intents"]


@pytest.mark.parametrize("storage", ["12+512G", "12＋512G", "12➕512G", "12➕️512G", "12➕512"])
def test_memory_and_original_must_be_preserved_together(trade_phones, storage):
    phrase = f"华为MateX6 {storage} 颜色不要求 只求纯原4500以下"
    base = {"brand": "华为", "model": "华为 Mate X6", "capacity": "512G", "price_max": 4500}
    intent = {"intent": "buy", "brand_source": "explicit", "model_name": "华为MateX6", "catalog_model_id": base["model"],
              "memory": "12G", "unrestricted": ["color"], "requirements": {"original": True}, "filters": base}
    for change in ({}, {"memory": "16G"}, {"requirements": {}}, {"filters": {**base, "price_max": 4800}}):
        proposal = finish({**intent, **change})
        result = group_result(trade_phones, ScriptedModel(lookup("华为MateX6"), proposal, proposal), phrase)
        if "memory" in change or "filters" in change:
            assert not result["intents"]
        else:
            assert result["intents"][0]["filters"] == {**base, "memory": "12G", "original": True}


@pytest.mark.parametrize("detail", ["纯原屏", "纯原色", "纯原装电池", "不要纯原", "非纯原", "不纯原", "屏幕纯原",
                                    "纯原 换屏", "纯原 全套"])
def test_unverified_original_must_not_pass_as_a_verified_handset(phones, detail):
    assert not apple_result(phones, detail, requirements={"original": True})["intents"]


def test_repeat_plus_only_separates_memory_from_storage(trade_phones):
    base = {"brand": "vivo", "model": "vivo X500", "capacity": "512G"}
    intent = {"intent": "buy", "brand_source": "explicit", "model_name": "vivoX500", "catalog_model_id": "vivo X500",
              "filters": base, "memory": "12G"}
    for detail in ("12++512", "12＋＋512G", "12++512元", "12++3500", "12++512毫安"):
        result = group_result(trade_phones, ScriptedModel(lookup("vivoX500"), finish(intent)), "找vivoX500." + detail)
        if detail in ("12++512", "12＋＋512G"):
            assert result["intents"][0]["filters"] == {**base, "memory": "12G"}
        else:
            assert not result["intents"]


def test_multiple_generations_seed_complete_directory_evidence_before_the_first_turn(trade_phones):
    choices = [{"brand_source": "explicit", "model_name": name, "catalog_model_id": model,
                "filters": {"brand": "苹果", "model": model}} for name, model in
               [("苹果13", "iPhone 13"), ("14", "iPhone 14"), ("12", "iPhone 12")]]
    phrase = "帮我找苹果13 14 12 128G大花"
    shared = {"capacity": "128G", "condition": "大花"}
    intent = {"intent": "buy", "model_options": choices, "filters": shared}
    endpoint = ScriptedModel(finish(intent))
    result = group_result(trade_phones, endpoint, phrase, limit=1)
    assert result["intents"] == [{"intent": "buy", "filters": {
        "model_options": [choice["filters"] for choice in choices], **shared}}]
    messages = endpoint.requests[0]["messages"]
    assert [message["tool_call_id"] for message in messages[3:]] == [call["id"] for call in messages[2]["tool_calls"]]
    assert [json.loads(message["content"])["result"]["query"] for message in messages[3:]] == ["苹果13", "14", "12"]
    for change in ({"model_options": choices[::2]}, {"filters": {}}, {"filters": {"capacity": "256G"}}):
        assert not group_result(trade_phones, ScriptedModel(finish({**intent, **change})), phrase, limit=1)["intents"]


@pytest.mark.parametrize("phrase", ["找苹果13 14", "找苹果13 13 128G", "找苹果13 15 128G", "找苹果13 14台 128G",
                                    "找苹果13 12➕256G", "找苹果13 小米14 256G", "找13 14 128G", "卖苹果13 14 128G"])
def test_generation_precheck_never_seeds_a_partial_set(trade_phones, phrase):
    result = group_result(trade_phones, ScriptedModel(tool_call("finish", {"intents": []})), phrase)
    assert not result["purchase_intake"]["lookups"]


@pytest.mark.parametrize("detail", ["小花以上", "大花机", "靓机", "花机"])
def test_grade_after_bare_capacity_is_not_part_of_the_number(phones, detail):
    result = apple_result(phones, "256" + detail, capacity="256G", condition=detail)
    assert result["intents"][0]["filters"]["capacity"] == "256G"
    restored = apple_result(phones, "256" + detail, condition=detail)
    assert restored["intents"] == result["intents"]


@pytest.mark.parametrize("detail,expected", [
    ("4000", {"price_max": 4000}), ("4k以内", {"price_max": 4000}), ("4千", {"price_max": 4000}),
    ("预算四千", {"price_max": 4000}), ("3.5k", {"price_max": 3500}),
    ("3500-4000", {"price_min": 3500, "price_max": 4000}),
    ("3.5k-4k", {"price_min": 3500, "price_max": 4000}),
    ("3.5-4k", {"price_min": 3500, "price_max": 4000}),
    ("4k-4500", {"price_min": 4000, "price_max": 4500}),
    ("3500-4千", {"price_min": 3500, "price_max": 4000}),
    ("4000左右", {"price_min": 3800, "price_max": 4200, "price_prefer": 4000}),
    ("4000出头", {"price_min": 4000.01, "price_max": 4200}),
])
def test_single_model_shorthand_is_checked_and_completed_from_source(phones, detail, expected):
    for prices in (expected, {}):
        result = apple_result(phones, detail, **prices)
        assert result["intents"] == [{"intent": "buy", "filters": {"brand": "苹果", "model": "16 Pro", **expected}}]


@pytest.mark.parametrize("detail,specs,requirements", [
    ("256 4000", {"capacity": "256G"}, {}), ("256白 4000", {"capacity": "256G", "color": "白色"}, {}),
    ("电池90以上 4000", {}, {"battery_min": 90}), ("电池90+ 4000", {}, {"battery_min": 90}),
    ("256G 4000", {"capacity": "256G"}, {}), ("4000 电池90以上", {}, {"battery_min": 90}),
])
def test_independent_price_storage_color_and_battery(phones, detail, specs, requirements):
    result = apple_result(phones, detail, requirements=requirements, **specs)
    assert result["intents"][0]["filters"] == {"brand": "苹果", "model": "16 Pro", "price_max": 4000,
                                              **specs, **requirements}
    wrong = apple_result(phones, detail, price_max=4200, requirements=requirements, **specs)
    assert wrong["purchase_intake"]["reason"] == "unsupported_conditions"


@pytest.mark.parametrize("detail", ["128", "256", "512", "1024", "12+256", "电池4000毫安", "4000mAh", "求100台",
                                    "华为Mate 70", "vivo X100", "vivo X 100", "机型2024款", "2024年", "充电120W",
                                    "版本 300", "循环 300 次", "4K屏幕", "4K视频", "4K录制", "找13-15", "求3-4台"])
def test_non_price_numbers_cannot_become_budgets(detail):
    assert recognition._stated_limits(detail) == {}


@pytest.mark.parametrize("detail", ["两台一共8000", "两台打包价8千", "2台合计8000元", "总预算八千", "2台 8000元打包"])
def test_total_is_never_divided_or_treated_as_a_unit_price(phones, detail):
    for proposed in ({}, {"price_max": 4000}, {"price_max": 8000}):
        assert apple_result(phones, detail, **proposed)["purchase_intake"]["reason"] == "unsupported_conditions"


@pytest.mark.parametrize("detail", ["256-4000", "256G-4k", "128到4000元"])
def test_capacity_and_bare_budget_range_is_ambiguous_and_requires_review(detail):
    assert recognition._stated_limits(detail) is None


def test_explicit_price_label_distinguishes_a_price_range_from_storage(phones):
    result = apple_result(phones, "预算256-4000元", price_min=256, price_max=4000)
    assert result["intents"][0]["filters"] == {"brand": "苹果", "model": "16 Pro", "price_min": 256, "price_max": 4000}


@pytest.mark.parametrize("query,identifier", [
    ("Fold8", "base"), ("fold 8", "base"), ("Fold8U", "ultra"), ("三星Fold8U", "ultra"),
    ("Fold 8 U", "ultra"), ("flod8u", "ultra"), ("三星 Galaxy Z Fold8 Ultra", "ultra"),
])
def test_fold_shorthand_keeps_version_and_unitless_storage(phones, query, identifier):
    phone = next(record for record in phones.records if record["model_id"] == identifier)
    intent = {"intent": "buy", "brand_source": "explicit" if "三星" in query else "catalog",
              "model_name": query, "catalog_model_id": identifier,
              "filters": {"brand": "三星", "model": phone["model"], "capacity": "256G"}}
    if query.endswith("U"):
        intent["version"] = "U"
    result = group_result(phones, ScriptedModel(lookup(query), finish(intent)), "找一台" + query + " 256 4000")
    assert result["intents"] == [{"intent": "buy", "filters": {**intent["filters"], "price_max": 4000}}]
    assert bool(result["purchase_intake"].get("model_inferred")) == (query != phone["model"])


def test_alias_requires_complete_real_catalog_and_consistent_brand(phones):
    missing = PhoneCatalog({"records": phones.records[:1]}, "base-only")
    assert not purchase_catalog_lookup(missing.lookup, {"query": "Fold8U"}, ["求Fold8U"])["candidates"]
    truncated = lambda **options: {**phones.lookup(**options), "truncated": True}
    assert not purchase_catalog_lookup(truncated, {"query": "Fold8U"}, ["求Fold8U"])["candidates"]
    for text in ("求小米 Fold8", "求小米 Mix Fold8", "找荣耀fold8"):
        with pytest.raises(ValueError):
            purchase_catalog_lookup(phones.lookup, {"query": "Fold8"}, [text])
    assert phones.lookup("Fold8")["total"] == 2


def test_partial_lookup_cannot_drop_fold_ultra_suffix(phones):
    standard = finish({"intent": "buy", "brand_source": "catalog", "model_name": "Fold8",
                       "catalog_model_id": "base", "filters": {"brand": "三星", "model": "三星 Galaxy Z Fold8"}})
    result = group_result(phones, ScriptedModel(lookup("Fold8"), standard, standard), "求一台 Fold8U")
    assert not result["intents"]
    assert result["purchase_intake"]["diagnostics"][-1]["tools"][0]["validation_rules"] == ["version_evidence"]


def test_inferred_choice_is_checked_against_same_series_and_version(phones):
    candidates = [item for item in phones.records if item["model_id"].startswith("galaxy")]
    details = [{key: item[key] for key in ("model_id", "model", "brand")} for item in candidates]
    choice = {"intent": "buy", "brand_source": "catalog", "catalog_model_id": "galaxy", "model_name": "S24",
              "model_candidates": details, "filters": {"brand": "三星", "model": "三星 Galaxy S24"},
              "model_confirmation": {"source_text": "S24", "kind": "model_choice", "reason": "按标准版查"}}
    result = group_result(phones, ScriptedModel(lookup("S24"), finish(choice)), "找S24 4000")
    assert result["intents"][0]["filters"]["model"] == "三星 Galaxy S24"
    assert result["purchase_intake"]["model_inferred"]
    for text in ("Y24", "S25", "S24 Plus", "S24 Ultra", "小米S24"):
        raw = {**choice, "model_name": text, "model_confirmation": {**choice["model_confirmation"], "source_text": text}}
        evidence = {"query": text, "match_type": "partial", "truncated": False, "total": 2, "candidates": candidates}
        with pytest.raises(ValueError):
            validate_catalog_evidence({"intents": [raw]}, [evidence], "找一台" + text)


def test_repeat_lookup_stops_early_with_redacted_rounds(phones, caplog):
    initial = lookup("fold 8")
    initial["choices"][0]["message"]["content"] = "private-model-text"
    initial["usage"] = {"completion_tokens": 12, "total_tokens": 123, "hidden": "private-usage"}
    endpoint = ScriptedModel(initial, lookup("fold8"))
    with caplog.at_level(logging.INFO, logger=recognition.PURCHASE_LOGGER.name):
        result = group_result(phones, endpoint, "找fold 8 private-user")
    intake = result["purchase_intake"]
    assert not result["intents"] and intake["reason"] == "recognition_unclear"
    first, last = intake["diagnostics"]
    assert first["usage"] == {"completion_tokens": 12, "total_tokens": 123}
    assert first["finish_reason"] == "tool_calls" and first["content_length"] == len("private-model-text")
    assert first["tools"][0]["total"] == 1 and first["elapsed_ms"] >= 0
    assert last["stop_reason"] == "duplicate_catalog_lookup" and last["call_index"] == 2
    assert "private-" not in json.dumps(intake["diagnostics"]) + caplog.text
    assert "duplicate_catalog_lookup" in caplog.text


def test_repeated_validation_failures_stop_but_new_evidence_gives_another_chance(phones):
    invalid = finish({"intent": "buy", "brand_source": "catalog", "catalog_model_id": "base",
                      "filters": {"brand": "三星", "model": "三星 Galaxy Z Fold8"}})
    skipped = group_result(phones, ScriptedModel(lookup("fold"), invalid, invalid), "找Fold8")
    intake = skipped["purchase_intake"]
    assert intake["reason"] == "recognition_unclear" and intake["stop_reason"] == "finish_validation_failed"
    assert intake["diagnostics"][-1]["tools"][0]["validation_rules"] == ["model_confirmation"]
    fixed = group_result(phones, ScriptedModel(lookup("fold"), invalid, lookup("fold8"), invalid), "找Fold8")
    assert fixed["intents"][0]["filters"]["model"] == "三星 Galaxy Z Fold8"


def test_duplicate_in_parallel_round_does_not_hide_new_model(phones):
    parallel = lookup("fold8")
    parallel["choices"][0]["message"]["tool_calls"].extend(lookup("S24")["choices"][0]["message"]["tool_calls"])
    endpoint = ScriptedModel(lookup("fold8"), parallel, tool_call("finish", {"intents": []}))
    result = group_result(phones, endpoint, "Fold8 或 S24")
    assert result["purchase_intake"]["status"] == "no_draft" and len(endpoint.requests) == 3


@pytest.mark.parametrize("phrase,calls", [("找16pro 12+256", 4), ("找苹果13、14、15", 6), ("找苹果13或小米14", 6)])
def test_group_tool_budget_respects_shorter_configuration(phones, phrase, calls):
    queries = ["a", "b", "c", "d", "e", "f"]
    for limit in (2, 12):
        endpoint = ScriptedModel(*(lookup(query) for query in queries))
        result = group_result(phones, endpoint, phrase + " abcdef", limit=limit)
        assert len(endpoint.requests) == min(calls, limit)
        assert result["purchase_intake"]["stop_reason"] == "call_budget_exhausted"


@pytest.mark.parametrize("phrase,deadline", [("求购16pro", 15), ("找苹果13、14、15", 25)])
def test_group_deadline_shrinks_transport_timeout(phones, phrase, deadline, monkeypatch):
    now = [0]
    monkeypatch.setattr(recognition, "time", SimpleNamespace(monotonic=lambda: now[0]))
    endpoint = JsonEndpoint("https://offline.invalid", "", timeout=120)
    calls = []

    def request(method, path, body, *, timeout):
        calls.append(timeout)
        now[0] += 2 if len(calls) == 1 else deadline
        return lookup("找" if phrase.startswith("找") else "16pro")

    monkeypatch.setattr(endpoint, "request", request)
    intake = group_result(phones, endpoint, phrase)["purchase_intake"]
    assert calls == [deadline, deadline - 2]
    assert intake["stop_reason"] == "time_limit" and intake["reason"] == "recognition_unavailable"
    assert intake["diagnostics"][0]["elapsed_ms"] == 2000


def test_group_deadline_keeps_legacy_three_argument_transport_overrides(phones, monkeypatch):
    endpoint = JsonEndpoint("https://offline.invalid", "", timeout=120)
    calls = []

    def request(method, path, body):
        calls.append((method, path, body["model"]))
        return lookup("16pro")

    monkeypatch.setattr(endpoint, "request", request)
    intake = group_result(phones, endpoint, "求购16pro", limit=1)["purchase_intake"]
    assert calls == [("POST", "/chat/completions", "offline")]
    assert intake["stop_reason"] == "call_budget_exhausted" and intake["reason"] == "recognition_unclear"


@pytest.mark.parametrize("response,reason", [(IntegrationUnavailable("private-error"), "provider_unavailable"),
                                             ({"choices": []}, "invalid_response")])
def test_provider_failure_is_not_an_unclear_order(phones, response, reason):
    intake = group_result(phones, ScriptedModel(response), "求购16pro")["purchase_intake"]
    assert intake["reason"] == "recognition_unavailable" and "private-" not in json.dumps(intake)
    assert intake["diagnostics"][-1]["stop_reason"] == intake["stop_reason"] == reason


@pytest.mark.parametrize("limit", [2, 4])
def test_broken_tool_json_is_a_model_failure_even_after_lookup(phones, limit):
    broken = finish({})
    arguments = '{"private-output":'
    broken["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = arguments
    endpoint = ScriptedModel(lookup("16pro"), broken, broken)
    result = group_result(phones, endpoint, "找16pro 4000", limit=limit)
    intake = result["purchase_intake"]
    assert not result["intents"] and len(endpoint.requests) == min(3, limit)
    assert intake["reason"] == "recognition_unavailable" and intake["stop_reason"] == "invalid_tool_json"
    last = intake["diagnostics"][-1]["tools"][0]
    assert last["validation_rules"] == ["json_syntax"] and last["arguments_length"] == len(arguments)
    assert "private-output" not in json.dumps(intake)


def test_truncated_model_response_still_records_redacted_output_length(phones):
    result = {"choices": [{"finish_reason": "length", "message": {"content": "private-output"}}]}
    intake = group_result(phones, ScriptedModel(result), "找16pro 4000")["purchase_intake"]
    assert intake["reason"] == "recognition_unavailable"
    last = intake["diagnostics"][-1]
    assert last["finish_reason"] == "length" and last["content_length"] == len("private-output")
    assert last["content_type"] == "str" and "private-output" not in json.dumps(intake)


def test_seller_does_not_receive_the_group_repetition_limit(phones):
    endpoint = ScriptedModel(*[lookup("Fold8") for _ in range(5)], tool_call("finish", {"intents": []}))
    seller = ControlledRecognizer(endpoint, "offline", mode="seller", max_calls=6)
    result = seller.recognize([{"text": "出售Fold8", "message_id": "msg"}], {}, {"lookup_phone_models": phones.lookup})
    assert result == {"intents": []} and len(endpoint.requests) == 6
