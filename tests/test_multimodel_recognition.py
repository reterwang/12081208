import pytest

from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogTradeRecognizer
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call


def option(name, *, brand="苹果", capacity=None, color=None, **fields):
    generation = name.removeprefix(brand).strip()
    model = f"{'iPhone' if brand == '苹果' else brand} {generation}"
    filters = {"brand": brand, "model": model}
    if capacity:
        filters["capacity"] = capacity
    if color:
        filters["color"] = color
    return {"brand_source": "explicit", "model_name": name, "catalog_model_id": model,
            "filters": filters, **fields}


def recognize(text, choices, **shared):
    catalog = PhoneCatalog({"records": [
        {"brand_id": brand, "brand": brand, "series_id": brand, "series": brand,
         "model": model, "model_id": model, "attributes": {}}
        for brand, prefix in [("苹果", "iPhone"), ("小米", "小米")]
        for model in [f"{prefix} 13", f"{prefix} 14", f"{prefix} 15"]]}, "offline")
    raw = {"intent": "buy", **shared}
    if len(choices) == 1:
        raw.update(choices[0])
    else:
        raw["model_options"] = choices
    lookups = [tool_call("lookup_phone_models", {"query": item["model_name"], "brand": item["filters"]["brand"]})
               for item in choices]
    endpoint = ScriptedModel(*lookups, tool_call("finish", {"intents": [raw]}))
    recognizer = CatalogTradeRecognizer(endpoint, "offline", catalog, max_calls=len(lookups) + 1, max_tokens=4096)
    result = recognizer.recognize([{"text": "@侠客联盟-AI小助手 " + text}], {})
    assert result["purchase_intake"].get("intent") == raw
    return result


@pytest.mark.parametrize("suffix", ["内存256的机器？", "内存 256 的手机", "内存256G的机器", "容量２５６的机器",
                                   "都要256", "都是256", "都要256的机器", "内存256的机子", "内存是256的机器"])
def test_three_generations_share_unitless_storage(suffix):
    choices = [option(name) for name in ("苹果 13", "14", "15")]
    request = "给我找苹果 13、14、15，" + suffix
    result = recognize(request, choices, filters={"capacity": "256G"})
    assert result["intents"] == [{"intent": "buy", "filters": {
        "model_options": [choice["filters"] for choice in choices], "capacity": "256G"}}]
    assert recognize(request, choices)["purchase_intake"]["reason"] == "unsupported_conditions"


@pytest.mark.parametrize("names", [("苹果13", "14"), ("苹果13", "15"), ("14", "15"), ("苹果13",)])
def test_explicit_series_must_not_lose_a_generation(names):
    choices = [option(name) for name in names]
    if len(choices) == 1:
        choices[0]["filters"]["capacity"] = "256G"
    result = recognize("给我找苹果 13、14、15，256G", choices, filters={"capacity": "256G"})
    assert result["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("separator", ["或者", "，或者", "或是", "以及", "，还有", "还有一台", "与"])
def test_alternatives_must_not_lose_the_middle_generation(separator):
    text = "给我找" + separator.join(["苹果13", "14", "15"])
    choices = [option("苹果13"), option("14"), option("15")]
    assert recognize(text, choices)["purchase_intake"]["status"] == "recognized"
    assert recognize(text, choices[::2])["purchase_intake"]["reason"] == "unsupported_conditions"


@pytest.mark.parametrize("suffix,shared", [
    ("均预算256", {"filters": {"price_max": 256}}),
    ("预算都是256", {"filters": {"price_max": 256}}),
    ("价格都为256", {"filters": {"price_max": 256}}),
    ("都要256元以内", {"filters": {"price_max": 256}}),
    ("求14台", {"quantity": 14}),
    ("都是12+256", {"memory": "12G", "filters": {"capacity": "256G"}}),
])
def test_numbers_in_budget_quantity_and_ram_are_not_extra_generations_or_storage(suffix, shared):
    choices = [option("苹果13"), option("15")]
    request = "求购苹果13或者15，" + suffix
    result = recognize(request, choices, **shared)
    assert result["purchase_intake"]["status"] == "recognized"
    if "price_max" in shared.get("filters", {}):
        for wrong in ({}, {"capacity": "256G"}):
            assert recognize(request, choices, filters=wrong)["purchase_intake"]["status"] == "needs_review"
    if "price_max" in shared.get("filters", {}):
        result = recognize("求购苹果13或者15，" + suffix, choices, filters={"capacity": "256G"})
        assert result["purchase_intake"]["reason"] == "unsupported_conditions"


def test_cross_brand_sku_filters_keep_their_own_scope_and_inherit_shared_conditions():
    choices = [option("苹果13", capacity="128G", color="黑色"),
               option("小米14", brand="小米", capacity="256G", color="白色", memory="12GB")]
    result = recognize("求购苹果 13 128G 黑色 或 小米14 12+256G 白色，均要国行，电池至少85", choices,
                       requirements={"location": "国行", "battery_min": 85})
    assert result["intents"] == [{"intent": "buy", "filters": {"model_options": [
        choices[0]["filters"], {**choices[1]["filters"], "memory": "12G"}], "location": "国行", "battery_min": 85}}]


def test_three_local_capacities_do_not_form_a_cartesian_product():
    choices = [option("苹果13", capacity="128G"), option("苹果14", capacity="256G"),
               option("小米15", brand="小米", capacity="512G")]
    result = recognize("找苹果13 128G、苹果14 256G、小米15 512G", choices)
    assert result["intents"][0]["filters"] == {"model_options": [choice["filters"] for choice in choices]}


def test_bare_budgets_belong_to_each_named_brand_and_cannot_be_swapped():
    choices = [option("苹果13"), option("小米14", brand="小米")]
    sentence = "找苹果13 2000 或 小米14 3000"
    choices[0]["filters"]["price_max"] = 2000
    choices[1]["filters"]["price_max"] = 3000
    result = recognize(sentence, choices)
    assert result["intents"][0]["filters"]["model_options"] == [item["filters"] for item in choices]
    choices[0]["filters"]["price_max"] = 3000
    choices[1]["filters"]["price_max"] = 2000
    assert recognize(sentence, choices)["purchase_intake"]["reason"] == "unsupported_conditions"


def test_shared_target_price_must_not_disappear_from_any_branch():
    choices = [option("苹果13"), option("小米14", brand="小米")]
    budget = {"price_min": 3800, "price_max": 4200, "price_prefer": 4000}
    sentence = "找苹果13、小米14，都要4000左右"
    result = recognize(sentence, choices, filters=budget)
    assert result["intents"][0]["filters"] == {"model_options": [item["filters"] for item in choices], **budget}
    choices[1]["filters"].update(budget)
    assert recognize(sentence, choices)["purchase_intake"]["reason"] == "unsupported_conditions"


def test_different_requirements_and_alternatives_per_handset():
    choices = [option("苹果13", capacity="128G", requirements={"original": True, "battery_min": 85}),
               option("小米14", brand="小米", options={"capacity": ["256G", "512G"]})]
    choices[1]["filters"].update(price_max=2500, condition="小花")
    result = recognize("求购苹果13 128G 原机 电池85%以上，或者小米14 256/512G 小花 2500元以内", choices)
    assert result["intents"][0]["filters"]["model_options"] == [
        {**choices[0]["filters"], "original": True, "battery_min": 85},
        {**choices[1]["filters"], "options": {"capacity": ["256G", "512G"]}}]


@pytest.mark.parametrize("first,second,shared", [
    ({"capacity": "256G", "color": "黑色"}, {"capacity": "128G", "color": "白色"}, {}),
    ({"capacity": "128G", "color": "白色"}, {"capacity": "256G", "color": "黑色"}, {}),
    ({"capacity": "128G", "color": "黑色"}, {"color": "白色"}, {}),
    ({"color": "黑色"}, {"color": "白色"}, {"options": {"capacity": ["128G", "256G"]}}),
    ({}, {}, {"options": {"capacity": ["128G", "256G"], "color": ["白色", "黑色"]}}),
])
def test_omitted_swapped_or_flattened_conditions_require_review(first, second, shared):
    choices = [option("苹果13", **first), option("小米14", brand="小米", **second)]
    result = recognize("求购苹果13 128G 黑色 或 小米14 256G 白色", choices, **shared)
    assert not result["intents"] and result["purchase_intake"]["reason"] == "unsupported_conditions"


def test_shared_storage_must_not_be_applied_only_to_the_last_model():
    choices = [option("苹果13"), option("14"), option("15", capacity="256G")]
    result = recognize("求购苹果13、14、15，内存256的机器？", choices)
    assert result["purchase_intake"]["status"] == "needs_review"


def test_missing_explicit_brand_is_not_a_valid_subset():
    result = recognize("求购苹果13、小米14、苹果15，256G", [option("苹果13"), option("苹果15")],
                       filters={"capacity": "256G"})
    assert result["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("text,second_brand", [("苹果13、小米14、苹果15", "苹果"), ("苹果13、14、小米15", "小米")])
def test_ambiguous_generation_cannot_borrow_another_models_brand(text, second_brand):
    last = "苹果" if text.endswith("苹果15") else "小米"
    choices = [option("苹果13"), option("14", brand=second_brand), option(last + "15", brand=last)]
    result = recognize("求购" + text + "，256G", choices, filters={"capacity": "256G"})
    assert result["purchase_intake"]["status"] == "needs_review"


def test_shared_color_is_required_even_with_individual_storage():
    choices = [option("苹果13", capacity="128G"), option("小米14", brand="小米", capacity="256G")]
    text = "给我找苹果13 128G、小米14 256G，都要白色"
    assert recognize(text, choices, filters={"color": "白色"})["purchase_intake"]["status"] == "recognized"
    choices[1]["filters"]["color"] = "白色"
    assert recognize(text, choices)["purchase_intake"]["status"] == "needs_review"


@pytest.mark.parametrize("prefix,suffix,index,shared", [
    ("两款都要黑色：", "", 0, {"filters": {"color": "黑色"}}),
    ("", "，均要黑色", 1, {"filters": {"color": "黑色"}}),
    ("均要国行，", "", 0, {"requirements": {"location": "国行"}}),
    ("", "，统一预算2500", 1, {"filters": {"price_max": 2500}}),
    ("", "，价格都为2000", 1, {"filters": {"price_max": 2000}}),
    ("", "，预算都是256", 1, {"filters": {"price_max": 256}}),
    ("", "，电池都要至少85", 1, {"requirements": {"battery_min": 85}}),
])
def test_explicit_shared_constraints_must_cover_every_model(prefix, suffix, index, shared):
    text = prefix + "苹果13 128G 或小米14 256G" + suffix
    choices = [option("苹果13", capacity="128G"), option("小米14", brand="小米", capacity="256G")]
    assert recognize(text, choices, **shared)["purchase_intake"]["status"] == "recognized"
    for key, values in shared.items():
        choices[index].setdefault(key, {}).update(values)
    assert recognize(text, choices)["purchase_intake"]["reason"] == "unsupported_conditions"


def test_repeated_shared_constraints_become_common_filters_without_mutating_evidence():
    choices = [option("苹果13", capacity="128G", color="黑色"),
               option("小米14", brand="小米", capacity="256G", color="黑色")]
    result = recognize("两款都要黑色：苹果13 128G 或小米14 256G", choices)
    assert result["intents"][0]["filters"] == {"color": "黑色", "model_options": [
        {"brand": "苹果", "model": "iPhone 13", "capacity": "128G"},
        {"brand": "小米", "model": "小米 14", "capacity": "256G"}]}
    assert result["purchase_intake"]["intent"]["model_options"][0]["filters"]["color"] == "黑色"


def test_a_constraint_on_the_first_model_cannot_restrict_other_models():
    text = "给我找苹果13 128G 或小米14"
    choices = [option("苹果13"), option("小米14", brand="小米")]
    assert recognize(text, choices, filters={"capacity": "128G"})["purchase_intake"]["status"] == "needs_review"
    choices[0]["filters"]["capacity"] = "128G"
    assert recognize(text, choices)["purchase_intake"]["status"] == "recognized"


def test_ram_with_spaces_is_not_an_extra_generation():
    choices = [option("苹果13", capacity="128G", memory="12G"),
               option("小米14", brand="小米", capacity="256G", memory="16G")]
    result = recognize("给我找苹果13 12 + 128G、小米14 16 + 256G", choices)
    assert result["purchase_intake"]["status"] == "recognized"
