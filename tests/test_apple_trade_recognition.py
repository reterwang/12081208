import pytest

from middle_platform.contracts import IntegrationUnavailable, exact_match, match_conditions, validate_filters, validate_snapshot
from middle_platform.phone_catalog import PhoneCatalog, trade_catalog_lookup
from middle_platform.purchase import validate_catalog_evidence
from middle_platform.recognition import CatalogPurchaseTradeRecognizer, CatalogTradeRecognizer
from middle_platform.wecom_group_rules import WeComGroupRules
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call


@pytest.fixture
def catalog():
    identities = [("苹果", f"iPhone {generation}{suffix}", f"apple-{generation}-{suffix}")
                  for generation in range(11, 19) for suffix in ("", " Pro", " Pro Max", " Plus")]
    identities += [("小米", "小米 13", "xiaomi-13"), ("小米", "小米 17 Pro Max", "xiaomi-17"),
                   ("魅族", "魅族 15 Plus", "meizu-15"), ("OPPO", "OPPO Reno12", "oppo-12"),
                   ("苹果", "iPhone Air", "apple-air")]
    return PhoneCatalog({"records": [{"brand_id": brand, "brand": brand, "series_id": model,
        "series": "苹果·iPhone 17系列" if model == "iPhone Air" else model,
        "model": model, "model_id": identity, "attributes": {}} for brand, model, identity in identities]}, "offline-apple")


@pytest.mark.parametrize("query,text,expected,policy", [
    ("13", "国行13 256换电芯🔋94白色 小花1350", "iPhone 13", "mainland_generation_apple"),
    ("国行11", "国行11-128 紫色 电池86 💰750", "iPhone 11", "mainland_generation_apple"),
    ("13pm", "13pm，256g，弹屏电，蓝色黑色，1250x2", "iPhone 13 Pro Max", "apple_shorthand"),
    ("15plus", "15plus，卡贴，128g，粉色，1650", "iPhone 15 Plus", "apple_shorthand"),
    ("17air", "国行17air-256 蓝 激活一个月 💰4550", "iPhone Air", "apple_shorthand"),
    ("17ProMax", "17ProMax 256G国行银色 7599", "iPhone 17 Pro Max", "unbranded_pro_apple"),
    ("14p", "找台14p 256白色", "iPhone 14 Pro", "apple_shorthand"),
])
def test_apple_trade_policy_preserves_catalog_and_source(catalog, query, text, expected, policy):
    result = trade_catalog_lookup(catalog.lookup, {"query": query}, [text])
    assert result["query"] == query
    assert result["brand_policy"] == policy
    assert result["total"] == 1
    assert result["candidates"][0]["model"] == expected


@pytest.mark.parametrize("query,text,brand", [
    ("13", "国行小米13 256G", "小米"), ("17ProMax", "国行小米17ProMax 256", "小米"),
    ("Opporeno12", "国行Opporeno12 16+512 950", "OPPO"),
])
def test_explicit_brand_wins_over_mainland_and_shorthand(catalog, query, text, brand):
    result = trade_catalog_lookup(catalog.lookup, {"query": query}, [text])
    assert "brand_policy" not in result
    assert {candidate["brand"] for candidate in result["candidates"]} == {brand}


@pytest.mark.parametrize("query,text", [("13", "求13 256"), ("100Pro", "国行vivo X100Pro"),
                                        ("12", "国行OPPO Reno12 16+512"), ("Pro", "国行Pro")])
def test_apple_policy_does_not_capture_other_series_or_bare_numbers(catalog, query, text):
    assert "brand_policy" not in trade_catalog_lookup(catalog.lookup, {"query": query}, [text])


def model_option(catalog, model_name):
    selected = trade_catalog_lookup(catalog.lookup, {"query": model_name}, [model_name])["candidates"][0]
    return {"model_name": model_name, "brand_source": "catalog", "catalog_model_id": selected["model_id"],
            "filters": {"brand": selected["brand"], "model": selected["model"]}}


@pytest.mark.parametrize("source", ["准单求台14 Pro14 Pro Max 256白色", "准单求台14pro 14promax 256白色",
                                   "求50台14pro/14promax 256白色"])
def test_pro_and_pro_max_are_valid_independent_options(catalog, source):
    names = ["14 Pro", "14 Pro Max"] if "14 Pro" in source else ["14pro", "14promax"]
    intent = {"intent": "buy", "model_options": [model_option(catalog, name) for name in names]}
    lookups = [trade_catalog_lookup(catalog.lookup, {"query": name}, [source]) for name in names]
    assert validate_catalog_evidence({"intents": [intent]}, lookups, source)


@pytest.mark.parametrize("query,source", [("16pm", "准单求台16pro 16pm 256 白色"),
    ("14promax", "求50台14pro 14promax 256白色/金色"),
    ("14ProMax", "准单求台14Pro14ProMax256白色")])
def test_second_model_can_explicitly_use_authorized_default_apple(catalog, query, source):
    result = trade_catalog_lookup(catalog.lookup, {"query": query, "brand": "苹果"}, [source])
    assert result["brand_policy"] in {"unbranded_pro_apple", "apple_shorthand"}
    assert result["total"] == 1 and result["candidates"][0]["brand"] == "苹果"


def test_single_pro_cannot_hide_a_max_suffix(catalog):
    intent = {"intent": "buy", **model_option(catalog, "14pro")}
    lookup = trade_catalog_lookup(catalog.lookup, {"query": "14pro"}, ["求购14promax"])
    with pytest.raises(ValueError, match="版本限定"):
        validate_catalog_evidence({"intents": [intent]}, [lookup], "求购14promax")


def test_missing_option_lookup_cannot_borrow_the_other_model_evidence(catalog):
    options = [model_option(catalog, "14pro"), model_option(catalog, "14promax")]
    with pytest.raises(ValueError):
        validate_catalog_evidence({"intents": [{"intent": "buy", "model_options": options}]},
            [catalog.lookup("14promax", brand="苹果")], "准单求台14pro 14promax")


def test_a_single_pro_max_cannot_be_expanded_into_an_unmentioned_pro_option(catalog):
    options = [model_option(catalog, "14pro"), model_option(catalog, "14promax")]
    with pytest.raises(ValueError, match="original model text"):
        validate_catalog_evidence({"intents": [{"intent": "buy", "model_options": options}]},
            [catalog.lookup("14pro", brand="苹果"), catalog.lookup("14promax", brand="苹果")], "准单求台14promax")


def test_adjacent_either_models_keep_all_shared_conditions_and_quantity(catalog):
    words = ["14pro", "14promax"]
    raw = {"intent": "buy", "model_options": [model_option(catalog, word) for word in words], "quantity": 50,
           "filters": {"capacity": "256G"}, "options": {"color": ["白色", "金色"], "condition": ["靓", "小靓"]},
           "requirements": {"battery_min": 70, "original": True}, "reason": "价好说"}
    endpoint = ScriptedModel(*(tool_call("lookup_phone_models", {"query": word}) for word in words),
        tool_call("finish", {"intents": [raw]}))
    result = CatalogPurchaseTradeRecognizer(endpoint, "offline", catalog, max_calls=4, max_tokens=4096).recognize(
        [{"text": "求50台14pro 14promax 256白色/金色 电池70以上 靓/小靓 原机 价好说"}], {})
    assert result["purchase_intake"]["status"] == "recognized"
    buy, = result["intents"]
    assert buy["quantity"] == 50
    assert buy["filters"] == {"capacity": "256G", "model_options": [option["filters"] for option in raw["model_options"]],
                             "options": raw["options"], "battery_min": 70, "original": True}
    assert result["purchase_intake"]["intent"] == raw


def test_a_clear_purchase_cannot_silently_finish_as_chat(catalog):
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}))
    result = CatalogTradeRecognizer(endpoint, "offline", catalog, max_calls=3, max_tokens=4096).recognize(
        [{"message_id": "source", "text": "准单求台14pro 14promax 256白色"}], {})
    assert result["purchase_intake"]["status"] == "needs_review"
    assert result["purchase_intake"]["reason"] == "purchase_intent_unresolved"
    assert len(endpoint.requests) == 1


def product(**changes):
    return {"id": "stock", "brand": "苹果", "model": "iPhone 14 Pro Max", "capacity": "256G", "color": "白色",
            "condition": "小靓", "battery_health": 86, "original": True, "status": "available", "quantity": 1, **changes}


def conditions():
    return {"model_options": [{"brand": "苹果", "model": "iPhone 14 Pro"}, {"brand": "苹果", "model": "iPhone 14 Pro Max"}],
            "options": {"capacity": ["128G", "256G"], "color": ["白色", "金色"], "condition": ["靓", "小靓"]},
            "battery_min": 70, "original": True}


@pytest.mark.parametrize("changes", [{}, {"model": "iPhone 14 Pro"}, {"capacity": "128g", "color": "金色", "condition": "靓"}])
def test_all_accepted_models_and_specifications_obey_common_conditions(changes):
    assert exact_match(product(**changes), conditions())
    assert WeComGroupRules._match(product(**changes), conditions(), 1) is True


@pytest.mark.parametrize("changes", [{"battery_health": 69}, {"original": False}, {"color": "紫色"},
    {"condition": "小花"}, {"capacity": "512G"}, {"model": "iPhone 14"}])
def test_explicit_mismatches_are_not_recommended(changes):
    assert match_conditions(product(**changes), conditions()) is False
    assert not exact_match(product(**changes), conditions())


@pytest.mark.parametrize("field,invalid", [("battery_health", None), ("battery_health", "86"), ("battery_health", True),
    ("battery_health", float("nan")), ("original", None), ("original", "true"), ("color", None)])
def test_missing_or_unverified_evidence_is_unknown_not_empty(field, invalid):
    candidate = product(**{field: invalid})
    assert match_conditions(candidate, conditions()) is None
    assert WeComGroupRules._match(candidate, conditions(), 1) is None
    with pytest.raises(IntegrationUnavailable, match="无法|缺少|核实"):
        validate_snapshot({"permission_checked": True, "complete": True, "products": [candidate]}, conditions())
    assert match_conditions({**candidate, "model": "iPhone 11"}, conditions()) is False


@pytest.mark.parametrize("invalid", [{"battery_min": 101}, {"battery_min": True}, {"battery_min": 90, "battery_max": 70},
    {"original": "原机"}, {"options": {"color": []}}, {"color": "白色", "options": {"color": ["金色"]}}])
def test_invalid_hard_conditions_are_rejected(invalid):
    with pytest.raises(ValueError):
        validate_filters(invalid)


def test_full_known_mismatch_and_empty_authorized_snapshot_remain_distinct():
    assert validate_snapshot({"permission_checked": True, "complete": True, "products": [product(battery_health=60)]}, conditions())["products"] == []
    assert validate_snapshot({"permission_checked": True, "complete": True, "products": []}, conditions())["products"] == []
    assert validate_filters({"options": {"capacity": ["1Tb", "1024G"]}})["options"]["capacity"] == ["1024G"]


@pytest.mark.parametrize("products", [[], [product()]])
def test_partial_inventory_with_conditions_cannot_be_declared_complete(products):
    with pytest.raises(IntegrationUnavailable, match="覆盖"):
        validate_snapshot({"permission_checked": True, "complete": False, "products": products}, conditions())
