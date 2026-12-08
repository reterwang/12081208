from copy import deepcopy

import pytest

from middle_platform.contracts import IntegrationUnavailable, exact_match, validate_filters
from middle_platform.phone_catalog import PhoneCatalog, trade_catalog_lookup
from middle_platform.purchase import validate_catalog_evidence, validate_purchase
from middle_platform.recognition import CatalogPurchaseTradeRecognizer, CatalogTradeRecognizer
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call


@pytest.fixture
def catalog():
    records = [(brand, generation, suffix) for brand in ("苹果", "小米")
               for generation in (17, 18) for suffix in ("Pro", "Pro Max")]
    return PhoneCatalog({"records": [{"brand_id": brand, "brand": brand, "series_id": brand, "series": brand,
        "model_id": f"{brand}-{generation}-{suffix}",
        "model": f"{'iPhone' if brand == '苹果' else brand} {generation} {suffix}", "attributes": {}}
        for brand, generation, suffix in records]}, "offline-options-catalog")


def option(generation, *, brand="苹果", suffix="Pro", explicit=False):
    return {"brand_source": "explicit" if explicit else "catalog", "model_name": f"{generation}{suffix}",
        "catalog_model_id": f"{brand}-{generation}-{suffix}", "version": suffix,
        "filters": {"brand": brand, "model": f"{'iPhone' if brand == '苹果' else brand} {generation} {suffix}"}}


def recognize(catalog, endpoint, text):
    return CatalogPurchaseTradeRecognizer(endpoint, "offline", catalog, max_calls=6, max_tokens=4096).recognize(
        [{"text": text}], {})


@pytest.mark.parametrize("query,suffix", [("17pro", "Pro"), ("18Pro", "Pro"), ("17promax", "Pro Max"),
                                           ("18 Pro Max", "Pro Max")])
def test_unbranded_pro_uses_apple_even_when_xiaomi_has_an_identical_alias(catalog, query, suffix):
    generation = int(query[:2])
    intent = {"intent": "buy", **option(generation, suffix=suffix), "model_name": query}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": query}),
        tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, "求购 " + query + " 谁有")
    assert result["purchase_intake"]["status"] == "recognized"
    assert result["intents"][0]["filters"]["brand"] == "苹果"
    lookup = result["purchase_intake"]["lookups"][0]
    assert lookup["total"] == 1 and lookup["brand_policy"] == "unbranded_pro_apple"


@pytest.mark.parametrize("brand", ["苹果", "小米"])
def test_explicit_brand_wins_over_the_pro_default(catalog, brand):
    intent = {"intent": "buy", **option(18, brand=brand, explicit=True)}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "18Pro"}),
        tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, "求购" + brand + "18Pro 256G")
    assert result["intents"][0]["filters"]["brand"] == brand


def test_the_model_can_use_the_authorized_apple_filter_without_inventing_an_explicit_brand(catalog):
    intent = {"intent": "buy", **option(18)}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "18Pro", "brand": "苹果"}),
        tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, "求购18Pro")
    assert result["purchase_intake"]["intent"]["brand_source"] == "catalog"
    assert result["intents"][0]["filters"]["brand"] == "苹果"


@pytest.mark.parametrize("query,text", [("Pro", "求购Pro"), ("Pro Max", "求购Pro Max"),
    ("100 Pro", "求购X100 Pro"), ("17", "求购17"),
    ("18 Pro", "求购小米18 Pro"), ("Note18 Pro", "求购Note18 Pro")])
def test_apple_default_is_limited_to_unbranded_number_followed_by_pro(catalog, query, text):
    result = trade_catalog_lookup(catalog.lookup, {"query": query}, [text])
    assert "brand_policy" not in result


def test_missing_apple_generation_does_not_fall_back_to_another_brand(catalog):
    result = trade_catalog_lookup(catalog.lookup, {"query": "99Pro"}, ["求购99Pro"])
    assert result["brand_policy"] == "unbranded_pro_apple"
    assert result["candidates"] == []


def test_explicit_brand_on_another_option_does_not_override_an_unbranded_option(catalog):
    text = "求购17Pro或者小米18Pro都行"
    apple = trade_catalog_lookup(catalog.lookup, {"query": "17Pro"}, [text])
    xiaomi = trade_catalog_lookup(catalog.lookup, {"query": "18Pro"}, [text])
    assert apple["brand_policy"] == "unbranded_pro_apple"
    assert apple["candidates"][0]["brand"] == "苹果"
    assert xiaomi["candidates"][0]["brand"] == "小米"


def test_shared_explicit_brand_applies_to_the_following_unprefixed_option(catalog):
    for query in ("17Pro", "18Pro"):
        result = trade_catalog_lookup(catalog.lookup, {"query": query}, ["求购小米17Pro或18Pro"])
        assert "brand_policy" not in result
        assert {candidate["brand"] for candidate in result["candidates"]} == {"小米"}


def test_seller_uses_the_same_apple_policy_and_preserves_missing_link_review(catalog):
    intent = {"intent": "sell", **option(18, suffix="Pro Max"), "model_name": "18promax",
        "quoted_price": 9666, "source_message_ids": ["original"], "source_links": []}
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
        tool_call("lookup_phone_models", {"query": "18promax"}), tool_call("finish", {"intents": [intent]}))
    result = CatalogTradeRecognizer(endpoint, "offline", catalog, max_calls=6, max_tokens=4096).recognize(
        [{"message_id": "original", "text": "18promax 256G 红色 刚激活 9666"}], {})
    assert result["seller_intake"]["status"] == "needs_review"
    assert result["seller_intake"]["reasons"] == ["product_link_missing"]
    assert result["seller_intake"]["intents"][0]["filters"]["brand"] == "苹果"


def test_explicit_xiaomi_seller_never_uses_the_apple_default(catalog):
    intent = {"intent": "sell", **option(18, brand="小米", suffix="Pro Max", explicit=True),
        "model_name": "18Pro Max", "quoted_price": 5000, "source_message_ids": ["original"], "source_links": []}
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
        tool_call("lookup_phone_models", {"query": "18Pro Max"}), tool_call("finish", {"intents": [intent]}))
    result = CatalogTradeRecognizer(endpoint, "offline", catalog, max_calls=6, max_tokens=4096).recognize(
        [{"message_id": "original", "text": "小米18Pro Max 256G 报价5000"}], {})
    assert result["seller_intake"]["intents"][0]["filters"]["brand"] == "小米"
    assert result["seller_intake"]["status"] == "needs_review"
    assert result["seller_intake"]["reasons"] == ["product_link_missing"]


def test_either_model_is_one_purchase_with_common_filters_and_quantity(catalog):
    intent = {"intent": "buy", "model_options": [option(17), option(18)],
        "filters": {"capacity": "256G", "price_max": 6000}, "quantity": 1}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "17Pro"}),
        tool_call("lookup_phone_models", {"query": "18Pro"}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, "求购17Pro或者18Pro都行，256G，6000以内，要一台")
    assert result["purchase_intake"]["status"] == "recognized"
    buy, = result["intents"]
    assert buy["quantity"] == 1
    assert buy["filters"] == {"capacity": "256G", "price_max": 6000,
        "model_options": [item["filters"] for item in intent["model_options"]]}
    assert result["purchase_intake"]["intent"] == intent


def test_an_unresolved_option_holds_the_whole_purchase_in_review(catalog):
    intent = {"intent": "buy", "model_options": [option(17),
        {"brand_source": "unresolved", "model_name": "18Pro"}], "quantity": 1}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "17Pro"}),
        tool_call("lookup_phone_models", {"query": "18Pro"}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, "想收17Pro或18Pro，一台就行")
    assert result["intents"] == []
    assert result["purchase_intake"]["reason"] == "model_option_unresolved"
    assert result["purchase_intake"]["intent"] == intent


def test_different_conditions_per_option_are_visible_instead_of_silently_combined(catalog):
    intent = {"intent": "buy", "model_options": [option(17), option(18)], "quantity": 1,
        "needs_review": True, "reason": "17Pro要256G或18Pro要512G，容量不能误作两个型号的共同任选条件"}
    endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "17Pro"}),
        tool_call("lookup_phone_models", {"query": "18Pro"}), tool_call("finish", {"intents": [intent]}))
    result = recognize(catalog, endpoint, "求购17Pro要256G或18Pro要512G，一台就行")
    assert result["intents"] == []
    assert result["purchase_intake"]["reason"] == "unsupported_conditions"
    assert result["purchase_intake"]["intent"]["reason"] == intent["reason"]


def test_options_cannot_invent_a_model_without_its_own_lookup(catalog):
    intent = {"intent": "buy", "model_options": [option(17), option(18)]}
    with pytest.raises(ValueError):
        validate_catalog_evidence({"intents": [intent]}, [catalog.lookup("iPhone 17 Pro")],
                                  "求购17Pro或18Pro都可以")


def test_options_reject_duplicates_and_conflicting_scalar_identity():
    intent = {"intent": "buy", "model_options": [option(17), option(18)]}
    assert validate_purchase({"intents": [intent]})
    for changed in ({"model_options": [option(17), option(17)]}, {"filters": {"model": "iPhone 17 Pro"}}):
        with pytest.raises(ValueError):
            validate_purchase({"intents": [{**deepcopy(intent), **changed}]})


def test_exact_matching_uses_or_models_and_and_common_conditions():
    filters = {"model_options": [option(17)["filters"], option(18)["filters"]], "capacity": "256G"}
    assert validate_filters(filters) == filters
    for generation in (17, 18):
        product = {**option(generation)["filters"], "capacity": "256G", "status": "available", "quantity": 1}
        assert exact_match(product, filters)
        assert not exact_match({**product, "brand": "小米"}, filters)
        assert not exact_match({**product, "capacity": "512G"}, filters)


def test_partial_inventory_query_never_reports_a_complete_union():
    from middle_platform.contracts import query_goods_options

    class Backend:
        def __init__(self):
            self.queries = []

        def query_goods(self, viewer, filters):
            self.queries.append(deepcopy(filters))
            if filters["model"] == "iPhone 18 Pro":
                raise IntegrationUnavailable("offline branch failure")
            return {"permission_checked": True, "complete": True, "quantity_reliable": True,
                "products": [{"id": "one", "stock_id": "one", **filters, "status": "available", "quantity": 1}]}

    backend = Backend()
    filters = {"model_options": [option(17)["filters"], option(18)["filters"]]}
    with pytest.raises(IntegrationUnavailable, match="机型.*未完成"):
        query_goods_options(backend, "viewer", filters)
    assert backend.queries == filters["model_options"]


def test_union_filters_each_branch_and_deduplicates_stock_without_duplicating_quantity(catalog):
    from middle_platform.contracts import query_goods_options, validate_snapshot

    class Backend:
        def query_goods(self, viewer, filters):
            return {"permission_checked": True, "complete": True, "quantity_reliable": True,
                "products": [{"id": str(generation), "stock_id": str(generation), **option(generation)["filters"],
                    "status": "available", "quantity": 1} for generation in (17, 18)] * 2}

    filters = {"model_options": [option(17)["filters"], option(18)["filters"]]}
    snapshot = validate_snapshot(query_goods_options(Backend(), "viewer", filters), filters)
    assert len(snapshot["products"]) == 2 and snapshot["quantity"] == 2
    assert snapshot["model_queries"] == [{"filters": branch, "status": "checked"} for branch in filters["model_options"]]


@pytest.fixture
def business(monkeypatch):
    from tests import test_trade_business

    case = test_trade_business.TradeBusinessTests("runTest")
    case.setUp()
    original = case.backend.query_goods

    def query(*arguments, **scope):
        return {**original(*arguments, **scope), "complete": True}

    monkeypatch.setattr(case.backend, "query_goods", query)
    case.backend.products = [{**test_trade_business.product(str(generation), model=option(generation)["filters"]["model"],
        quantity=1), "brand": "苹果"} for generation in (17, 18)]
    yield case
    case.tearDown()


def test_normal_trade_matching_and_live_results_query_both_options_as_one_demand(business):
    filters = {"model_options": [option(17)["filters"], option(18)["filters"]], "capacity": "256G"}
    business.message("两个机型任选", {"intent": "buy", "filters": filters, "quantity": 1})
    demand, = business.store.list("demand")
    assert demand["quantity"] == 1 and demand["match_count"] == 2 and demand["match_quantity"] == 2
    assert len(business.messenger.sends) == 1
    assert business.backend.queries[0][1]["model"] == "iPhone 17 Pro"
    assert business.backend.queries[1][1]["model"] == "iPhone 18 Pro"
    detail = business.service.detail("demand", demand["id"])
    assert len(detail["match_check"]["model_queries"]) == 2
    business.backend.queries.clear()
    results = business.service.results(demand["result_id"], "buyer")
    assert len(results["products"]) == 2
    assert {query[1]["model"] for query in business.backend.queries} == {"iPhone 17 Pro", "iPhone 18 Pro"}


def test_normal_trade_query_failure_is_visible_and_does_not_send_partial_results(business, monkeypatch):
    original = business.backend.query_goods

    def query(viewer, filters, **scope):
        if filters["model"] == "iPhone 18 Pro":
            raise IntegrationUnavailable("synthetic query failure")
        return original(viewer, filters, **scope)

    monkeypatch.setattr(business.backend, "query_goods", query)
    filters = {"model_options": [option(17)["filters"], option(18)["filters"]]}
    business.message("两个型号任选", {"intent": "buy", "filters": filters, "quantity": 1})
    demand, = business.store.list("demand")
    assert demand["match_status"] == "unavailable" and demand["match_count"] is None
    assert not business.messenger.sends
    assert any(issue["reason"] == "matching_unavailable" for issue in business.store.list("issue"))
