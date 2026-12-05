"""Keep accepted phone identities and explicit conditions faithful across lookup."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from middle_platform import contracts
from middle_platform import phone_catalog
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.purchase import PurchaseValidationError, validate_catalog_evidence, validate_purchase
from middle_platform.scoped_inventory import ScopedInventoryBackend


def test_structured_conditions_are_preserved_and_unknown_attributes_are_not_empty():
    conditions = {
        "model_options": [{"brand": "苹果", "model": "15pro"}, {"brand": "华为", "model": "Mate X6"}],
        "options": {"capacity": ["256GB", "512 G"], "color": ["红色", "蓝色"]},
        "original": True, "battery_min": 90, "battery_max": 100,
        "warranty_days_min": 30, "location": "深圳", "purchase_channel": "国行",
        "unrestricted": ["condition"],
    }
    frozen = copy.deepcopy(conditions)
    normalized = contracts.validate_filters(conditions)
    assert conditions == frozen
    assert normalized["model_options"][0] == {"brand": "苹果", "model": "15 Pro"}
    assert normalized["options"]["capacity"] == ["256G", "512G"]
    product = {"brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "红色",
               "original": True, "battery_health": 95, "warranty_days": 90,
               "location": "深圳", "purchase_channel": "国行", "status": "available", "quantity": 2}
    assert contracts.match_conditions(product, conditions) is True
    assert contracts.match_conditions({**product, "battery_health": None}, conditions) is None
    assert contracts.match_conditions({**product, "original": False}, conditions) is False
    assert contracts.match_conditions({**product, "battery_health": 89}, conditions) is False


def _option(brand, model, model_id):
    return {"brand_source": "explicit", "model_name": model, "catalog_model_id": model_id,
            "filters": {"brand": brand, "model": model}}


def test_model_options_are_one_buy_with_distinct_catalog_identities_and_shared_conditions():
    value = {"intents": [{"intent": "buy", "model_options": [
        _option("苹果", "iPhone 15 Pro", "apple-15"),
        _option("华为", "华为 Mate X6", "huawei-x6"),
    ], "options": {"capacity": ["256G", "512G"]}, "quantity": 2}]}
    assert validate_purchase(value) == value
    duplicate = {"intents": [{"intent": "buy", "model_options": [
        _option("苹果", "iPhone 15 Pro", "apple-15"),
        _option("苹果", "iPhone 15 Pro", "apple-15"),
    ]}]}
    with pytest.raises(ValueError, match="different models"):
        validate_purchase(duplicate)


def test_model_option_identity_requires_its_own_catalog_evidence():
    catalog = PhoneCatalog({"records": [
        {"brand_id": "a", "brand": "苹果", "series_id": "s", "series": "iPhone",
         "model_id": "apple-15", "model": "iPhone 15 Pro", "attributes": {}},
        {"brand_id": "h", "brand": "华为", "series_id": "s", "series": "Mate",
         "model_id": "huawei-x6", "model": "华为 Mate X6", "attributes": {}},
    ]}, "catalog-test")
    value = {"intents": [{"intent": "buy", "model_options": [
        _option("苹果", "iPhone 15 Pro", "apple-15"),
        _option("华为", "华为 Mate X6", "huawei-x6"),
    ]}]}
    lookups = [catalog.lookup("iPhone 15 Pro"), catalog.lookup("华为 Mate X6")]
    assert validate_catalog_evidence(value, lookups, "iPhone 15 Pro 或 华为 Mate X6") == value
    missing = {"intents": [{"intent": "buy", "model_options": [
        _option("苹果", "iPhone 15 Pro", "apple-15"),
        _option("华为", "华为 Mate X6", "invented"),
    ]}]}
    with pytest.raises(ValueError, match="candidate returned"):
        validate_catalog_evidence(missing, lookups, "iPhone 15 Pro 或 华为 Mate X6")


def test_model_option_schema_reports_nested_identity_fields():
    invalid = {"intents": [{"intent": "buy", "model_options": [
        {"brand_source": "explicit", "model_name": "iPhone 15 Pro", "filters": {"model": "iPhone 15 Pro"}},
        _option("华为", "华为 Mate X6", "huawei-x6"),
    ]}]}
    with pytest.raises(PurchaseValidationError) as failure:
        validate_purchase(invalid)
    assert any(error["path"].endswith("/model_options/0/filters/brand") for error in failure.value.errors)


def test_unrestricted_conflicts_and_raw_exclusions_cannot_invent_matching_evidence():
    for conditions in ({"unrestricted": ["color"], "color": "红色"},
                       {"unrestricted": ["capacity"], "options": {"capacity": ["256G"]}}):
        with pytest.raises(ValueError, match="unrestricted"):
            contracts.validate_filters(conditions)
    product = {"model": "15 Pro", "excluded": []}
    assert contracts.match_conditions(product, {"model": "15 Pro", "excluded": ["扩容机"]}) is None
    assert contracts.match_conditions(product, {"model": "16 Pro", "excluded": ["扩容机"]}) is False


class InventoryAnswers:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.queries = []

    def query_goods(self, viewer_id, filters, **scope):
        self.queries.append((viewer_id, copy.deepcopy(filters), scope))
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)


def _stock(**changes):
    return {"id": "listing-1", "stock_id": "stable-1", "brand": "苹果", "model": "15 Pro",
            "status": "available", "quantity": 2, "version": 1, "seller_id": "seller-1",
            "group_id": "group-1", "price": 2500, **changes}


def _snapshot(*products, **changes):
    return {"products": list(products), "permission_checked": True, "quantity_reliable": True,
            "complete": True, "source": "offline-catalog", "data_source": "synthetic",
            "dataset_id": "inventory-test", **changes}


def test_all_accepted_model_queries_retain_shared_conditions_and_dedup_stable_stock():
    conditions = {"model_options": [{"brand": "苹果", "model": "15pro"},
                                     {"brand": "苹果", "model": "15 Pro"}], "price_max": 3000}
    with pytest.raises(ValueError, match="distinct"):
        contracts.validate_filters(conditions)
    conditions["model_options"][1] = {"brand": "华为", "model": "Mate X6"}
    answers = InventoryAnswers([_snapshot(_stock(), _stock(id="mirror")),
                               _snapshot(_stock(id="listing-2", stock_id="stable-2", brand="华为", model="Mate X6", quantity=1))])
    snapshot = contracts.query_goods_options(answers, "buyer-1", conditions, group_id="group-1")
    assert len(snapshot["products"]) == 2 and snapshot["quantity"] == 3
    assert snapshot["model_queries"] == [
        {"filters": {"brand": "苹果", "model": "15 Pro", "price_max": 3000}, "status": "checked"},
        {"filters": {"brand": "华为", "model": "Mate X6", "price_max": 3000}, "status": "checked"},
    ]
    assert [query[1]["price_max"] for query in answers.queries] == [3000, 3000]


@pytest.mark.parametrize("change", [
    {"complete": False}, {"permission_checked": False}, {"source": "other"},
    {"source": "", "data_source": ""}, {"dataset_id": "other"},
    {"products": [_stock(brand="华为", model="Mate X6", group_id="another-group", battery_health=95)]},
    {"products": [_stock(brand="华为", model="Mate X6", battery_health=None)]},
])
def test_one_unknown_model_branch_invalidates_the_complete_query(change):
    conditions = {"model_options": [{"brand": "苹果", "model": "15 Pro"},
                                     {"brand": "华为", "model": "Mate X6"}], "battery_min": 90}
    answers = InventoryAnswers([_snapshot(_stock(battery_health=95)),
                               _snapshot(_stock(brand="华为", model="Mate X6", battery_health=95), **change)])
    with pytest.raises(contracts.IntegrationUnavailable):
        contracts.query_goods_options(answers, "buyer-1", conditions, group_id="group-1")


def test_single_structured_branch_requires_complete_same_source_evidence():
    answers = InventoryAnswers([_snapshot(complete=False)])
    with pytest.raises(contracts.IntegrationUnavailable):
        contracts.query_goods_options(answers, "buyer-1", {"model": "15 Pro", "original": True})


def test_stable_stock_conflicting_facts_are_unknown_instead_of_double_counted():
    answers = InventoryAnswers([_snapshot(_stock()),
                               _snapshot(_stock(brand="华为", model="Mate X6", quantity=7))])
    conditions = {"model_options": [{"brand": "苹果", "model": "15 Pro"},
                                     {"brand": "华为", "model": "Mate X6"}]}
    with pytest.raises(contracts.IntegrationUnavailable, match="identity"):
        contracts.query_goods_options(answers, "buyer-1", conditions)


def _brand_catalog():
    return PhoneCatalog({"records": [
        {"brand_id": brand, "brand": brand, "series_id": "s", "series": "s",
         "model_id": identifier, "model": model, "attributes": {}}
        for identifier, brand, model in [
            ("apple-13-pro", "苹果", "iPhone 13 Pro"), ("mi-13-pro", "小米", "小米 13 Pro"),
            ("apple-13", "苹果", "iPhone 13"), ("mi-13", "小米", "小米 13"),
            ("vivo-x100-pro", "vivo", "vivo X100 Pro"), ("redmi-note13", "红米", "红米 Note 13"),
        ]
    ]}, "brand-policy-catalog")


@pytest.mark.parametrize("query,source,brand,identifier", [
    ("13Pro", "求两台13Pro", "苹果", "apple-13-pro"),
    ("国行13", "国行13谁有", "苹果", "apple-13"),
    ("13Pro", "小米13Pro求一台", "小米", "mi-13-pro"),
    ("X100 Pro", "X100 Pro求一台", "vivo", "vivo-x100-pro"),
    ("Note 13", "Note 13谁有", "红米", "redmi-note13"),
])
def test_trade_brand_rule_is_bounded_and_explicit_brands_take_priority(query, source, brand, identifier):
    catalog = _brand_catalog()
    result = phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": query}, [source])
    candidate, = result["candidates"]
    assert (candidate["brand"], candidate["model_id"]) == (brand, identifier)
    assert result["query"] == query
    if query in {"13Pro", "国行13"} and brand == "苹果":
        assert result["brand_policy"] in {"unbranded_pro_apple", "mainland_generation_apple"}


def test_trade_brand_rule_does_not_promote_bare_digits_or_unknown_generation_to_apple():
    catalog = _brand_catalog()
    bare = phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": "13"}, ["13谁有"])
    assert {item["brand"] for item in bare["candidates"]} == {"苹果", "小米"}
    assert "brand_policy" not in bare
    missing = phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": "99Pro"}, ["99Pro谁有"])
    assert missing["candidates"] == []
    with pytest.raises(ValueError, match="brand"):
        phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": "X100 Pro", "brand": "苹果"}, ["X100 Pro谁有"])
    with pytest.raises(ValueError, match="original"):
        phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": "iPhone13Pro"}, ["13Pro谁有"])


def test_shorter_model_cannot_borrow_the_other_options_version_or_occurrence():
    catalog = PhoneCatalog({"records": [
        {"brand_id": "a", "brand": "苹果", "series_id": "s", "series": "s",
         "model_id": identifier, "model": model, "attributes": {}}
        for identifier, model in [("15-pro", "iPhone 15 Pro"), ("15-max", "iPhone 15 Pro Max")]
    ]}, "options-versions")
    shorter = _option("苹果", "iPhone 15 Pro", "15-pro")
    longer = _option("苹果", "iPhone 15 Pro Max", "15-max")
    value = {"intents": [{"intent": "buy", "model_options": [shorter, longer], "quantity": 2}]}
    lookups = [catalog.lookup("iPhone 15 Pro"), catalog.lookup("iPhone 15 Pro Max")]
    assert validate_catalog_evidence(value, lookups, "求iPhone 15 Pro 或 iPhone 15 Pro Max共2台") == value
    with pytest.raises(ValueError, match="original model text"):
        validate_catalog_evidence(value, lookups, "只求iPhone 15 Pro Max共2台")


def test_model_options_do_not_borrow_candidate_evidence_from_another_fragment():
    catalog = _brand_catalog()
    value = {"intents": [{"intent": "buy", "model_options": [
        {**_option("苹果", "13Pro", "apple-13-pro"), "filters": {"brand": "苹果", "model": "iPhone 13 Pro"}},
        _option("vivo", "X100 Pro", "vivo-x100-pro"),
    ]}]}
    value["intents"][0]["model_options"][0]["brand_source"] = "catalog"
    value["intents"][0]["model_options"][1]["brand_source"] = "catalog"
    unrelated = catalog.lookup("X100 Pro")
    unrelated["candidates"].append({"model_id": "apple-13-pro", "brand": "苹果", "model": "iPhone 13 Pro"})
    unrelated["total"] = 2
    with pytest.raises(ValueError):
        validate_catalog_evidence(value, [unrelated], "13Pro或X100 Pro")


@pytest.mark.parametrize("bad", [
    {"brand_source": "explicit"}, {"filters": {"brand": "苹果"}}, {"version": "Pro"},
    {"model_options": [_option("苹果", "iPhone 15 Pro", "15-pro")]},
])
def test_accepted_models_cannot_also_select_scalar_identity_or_single_choice(bad):
    value = {"intents": [{"intent": "buy", "model_options": [
        _option("苹果", "iPhone 15 Pro", "15-pro"), _option("华为", "华为 Mate X6", "huawei-x6"),
    ], **bad}]}
    with pytest.raises(ValueError):
        validate_purchase(value)


def test_purchase_cannot_invert_a_structured_battery_range():
    with pytest.raises(ValueError, match="battery"):
        validate_purchase({"intents": [{"intent": "buy", "brand_source": "unresolved",
                                       "requirements": {"battery_min": 95, "battery_max": 90}}]})


def _manifest(**attributes):
    product = _stock(brand="苹果", model="15 Pro", capacity="256G", color="红色", condition="靓机", **attributes)
    product.pop("group_id")
    return {"schema_version": 1, "dataset_id": "condition-fixture", "products": [product]}


def test_scoped_inventory_applies_complete_structured_facts_and_preserves_unknown():
    backend = ScopedInventoryBackend(_manifest(original=True, battery_health=95, warranty_days=90,
                                              location="深圳", purchase_channel="国行"),
                                     scope="q13-options-test", group_id="R:group-1")
    viewer = backend.resolve_member("buyer", "R:group-1")["merchant_id"]
    filters = {"model_options": [{"brand": "苹果", "model": "15pro"}, {"brand": "华为", "model": "Mate X6"}],
               "options": {"capacity": ["256G", "512G"]}, "original": True, "battery_min": 90,
               "warranty_days_min": 30, "location": "深圳", "purchase_channel": "国行"}
    result = contracts.query_goods_options(backend, viewer, filters, group_id="R:group-1")
    assert result["quantity"] == 2 and len(result["products"]) == 1
    assert result["complete"] is True and result["data_source"] == "sample"
    assert backend.query_goods(viewer, {**filters, "battery_min": 99})["products"] == []
    missing = ScopedInventoryBackend(_manifest(), scope="q13-options-missing", group_id="R:group-1")
    member = missing.resolve_member("buyer", "R:group-1")["merchant_id"]
    with pytest.raises(contracts.IntegrationUnavailable, match="condition"):
        missing.query_goods(member, {"model": "15 Pro", "original": True})
    assert missing.query_goods(member, {"model": "Mate X6", "original": True})["products"] == []


def test_fingerprinted_inventory_supports_structured_facts_without_changing_source_or_scope(tmp_path):
    specification = importlib.util.spec_from_file_location(
        "options_sample_inventory", Path(__file__).resolve().parents[1] / ".scratch/workbench-main-switch/sample_inventory.py")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    route = {"scope": "q13-options-local", "group_id": "R:group-1", "account_id": "receiver", "binding_id": "binding"}
    roles = {"schema_version": 1, "data_source": "sample", "dataset_id": "test-roles", "route": route,
             "members": {"receiver": "employee", "buyer": "merchant"}}

    def members(requested):
        return {"route": requested, "members": [{"member_id": "buyer", "membership_id": "join-1",
                                                   "verified": True, "current": True}]}

    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(_manifest(original=True, battery_health=95)), encoding="utf-8")
    backend = module.LocalSampleInventoryBackend(path, hashlib.sha256(path.read_bytes()).hexdigest(), route, roles, members)
    viewer = backend.resolve_member("buyer", route["group_id"])["merchant_id"]
    result = contracts.query_goods_options(backend, viewer, {"model": "15 Pro", "original": True, "battery_min": 90},
                                          group_id=route["group_id"])
    assert result["quantity"] == 2 and result["source"] == module.SOURCE
    assert result["products"][0]["original"] is True
    with pytest.raises(contracts.IntegrationUnavailable):
        backend.query_goods(viewer, {"model": "15 Pro", "warranty_days_min": 30})
    with pytest.raises(PermissionError):
        backend.query_goods(viewer, {}, group_id="R:another-group")


@pytest.mark.parametrize("changes", [
    {"status": "unknown"}, {"status": None}, {"quantity": None}, {"quantity": True},
    {"stock_id": ""}, {"stock_id": " "}, {"source": "foreign-source"},
])
def test_structured_inventory_cannot_treat_unverified_availability_as_empty(changes):
    backend = InventoryAnswers([_snapshot(_stock(original=True, **changes))])
    with pytest.raises(contracts.IntegrationUnavailable):
        contracts.query_goods_options(backend, "buyer-1", {"model": "15 Pro", "original": True})


def test_unavailable_stock_needs_no_extra_attributes_and_snapshot_source_filters_are_not_mutated():
    filters = {"model": "15 Pro", "options": {"color": ["红色", "蓝色"]}, "original": True}
    original_filters = copy.deepcopy(filters)
    no_stock = contracts.validate_snapshot(_snapshot(_stock(quantity=0)), filters)
    assert no_stock["products"] == [] and no_stock["quantity"] == 0
    answers = InventoryAnswers([_snapshot(_stock(color="红色", original=True))])
    snapshot = contracts.query_goods_options(answers, "buyer-1", filters)
    snapshot["model_queries"][0]["filters"]["options"]["color"].append("黑色")
    assert filters == original_filters


@pytest.mark.parametrize("filters", [
    {"options": {"color": [True]}}, {"unrestricted": [["color"]]},
    {"original": 1}, {"battery_min": True}, {"battery_max": 101}, {"warranty_days_min": 1.0},
    {"excluded": [" " * 10]}, {"model_options": [{"brand": "苹果", "model": "15 Pro", "capacity": "256G"},
                                                {"brand": "华为", "model": "Mate X6"}]},
])
def test_structured_condition_validation_is_bounded_and_typed(filters):
    with pytest.raises(ValueError):
        contracts.validate_filters(filters)


@pytest.mark.parametrize("query,source", [
    ("13", "国行128G求购13台"), ("13", "国行屏幕电池要求，收13台"),
    ("13Pro", "X13Pro谁有"), ("13Pro", "Note13Pro谁有"),
])
def test_trade_apple_rule_cannot_treat_capacity_quantity_or_other_model_suffix_as_identity(query, source):
    catalog = _brand_catalog()
    result = phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": query}, [source])
    assert "brand_policy" not in result
    assert len({item["brand"] for item in result["candidates"]}) != 1


def test_catalog_options_cannot_invent_an_option_by_slicing_a_different_generation():
    catalog = PhoneCatalog({"records": [
        {"brand_id": "a", "brand": "苹果", "series_id": "s", "series": "s",
         "model_id": identifier, "model": model, "attributes": {}}
        for identifier, model in [("3-pro", "iPhone 3 Pro"), ("13-pro", "iPhone 13 Pro")]
    ]}, "generation-boundary")
    value = {"intents": [{"intent": "buy", "model_options": [
        {"brand_source": "catalog", "model_name": "3Pro", "catalog_model_id": "3-pro",
         "filters": {"brand": "苹果", "model": "iPhone 3 Pro"}},
        {"brand_source": "catalog", "model_name": "13Pro", "catalog_model_id": "13-pro",
         "filters": {"brand": "苹果", "model": "iPhone 13 Pro"}},
    ]}]}
    with pytest.raises(ValueError, match="original model text"):
        validate_catalog_evidence(value, [catalog.lookup("3Pro"), catalog.lookup("13Pro")], "求13Pro一台")


def test_trade_brand_rule_uses_this_model_fragment_instead_of_the_other_options_brand():
    catalog = _brand_catalog()
    first = phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": "13Pro"}, ["13Pro或小米13Pro，共两台"])
    assert first["brand_policy"] == "unbranded_pro_apple"
    assert [item["model_id"] for item in first["candidates"]] == ["apple-13-pro"]
    second = phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": "小米13Pro"}, ["13Pro或小米13Pro，共两台"])
    assert [item["model_id"] for item in second["candidates"]] == ["mi-13-pro"]
    explicit = phone_catalog.trade_catalog_lookup(catalog.lookup, {"query": "13Pro"}, ["小米13Pro，或者苹果13"])
    assert [item["model_id"] for item in explicit["candidates"]] == ["mi-13-pro"]


def test_inconsistent_stable_stock_availability_in_one_branch_remains_unknown():
    backend = InventoryAnswers([_snapshot(_stock(original=True), _stock(id="mirror", original=True, status="sold"))])
    with pytest.raises(contracts.IntegrationUnavailable, match="identity|unknown"):
        contracts.query_goods_options(backend, "buyer-1", {"model": "15 Pro", "original": True})


def test_invalid_structured_fields_are_rejected_even_when_unrestricted_precedes_them():
    with pytest.raises(ValueError):
        contracts.validate_filters({"unrestricted": ["color"], "options": None})


def test_each_model_options_catalog_evidence_has_one_catalog_version():
    catalog = _brand_catalog()
    value = {"intents": [{"intent": "buy", "model_options": [
        _option("苹果", "iPhone 13 Pro", "apple-13-pro"),
        _option("小米", "小米 13 Pro", "mi-13-pro"),
    ]}]}
    first, second = catalog.lookup("iPhone 13 Pro"), catalog.lookup("小米 13 Pro")
    second["catalog_sha256"] = "another-catalog"
    with pytest.raises(ValueError, match="catalog"):
        validate_catalog_evidence(value, [first, second], "iPhone 13 Pro或小米 13 Pro")


def test_raw_exclusion_cannot_be_satisfied_by_an_empty_prefiltered_snapshot():
    backend = InventoryAnswers([_snapshot()])
    with pytest.raises(contracts.IntegrationUnavailable):
        contracts.query_goods_options(backend, "buyer-1", {"model": "15 Pro", "excluded": ["扩容机"]})
