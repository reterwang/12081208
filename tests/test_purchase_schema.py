"""Enforce the advertised purchase Schema without inventing omitted parameters."""
import copy

import pytest
from jsonschema import Draft202012Validator

from middle_platform.purchase import PURCHASE_RESULT_SCHEMA, PurchaseValidationError, validate_purchase
from middle_platform.recognition import PURCHASE_TOOLS


def result(**fields):
    return {"intents": [{"intent": "buy", "brand_source": "unresolved", **fields}]}


def test_finish_advertises_the_same_complete_schema_used_by_the_backend():
    Draft202012Validator.check_schema(PURCHASE_RESULT_SCHEMA)
    finish = next(tool["function"] for tool in PURCHASE_TOOLS if tool["function"]["name"] == "finish")
    assert finish["parameters"] == PURCHASE_RESULT_SCHEMA


@pytest.mark.parametrize("fields,path", [
    ({"brand_source": "explicit"}, "/intents/0/filters"),
    ({"brand_source": "catalog"}, "/intents/0/filters"),
    ({"brand_source": "explicit", "filters": {"capacity": "256G"}}, "/intents/0/filters/brand"),
    ({"brand_source": "catalog", "filters": {}}, "/intents/0/filters/brand"),
    ({"brand_source": "explicit", "catalog_model_id": "17-pro"}, "/intents/0/filters"),
    ({"brand_source": "explicit", "catalog_model_id": "17-pro", "filters": {"brand": "苹果"}},
     "/intents/0/filters/model"),
    ({"model_confirmation": {"source_text": "iPhone17 Pr", "kind": "typo", "reason": "Pr对应Pro"}},
     "/intents/0/catalog_model_id"),
    ({"brand_source": "explicit", "catalog_model_id": "17-pro", "filters": {"brand": "苹果", "model": "iPhone 17 Pro"},
      "model_confirmation": {"source_text": "iPhone17 Pr", "kind": "typo", "reason": "Pr对应Pro"}},
     "/intents/0/model_name"),
])
def test_conditional_required_fields_report_the_missing_field_path(fields, path):
    with pytest.raises(PurchaseValidationError) as failure:
        validate_purchase(result(**fields))
    assert any(error["path"] == path and error["rule"] in {"required", "dependentRequired"}
               for error in failure.value.errors)


@pytest.mark.parametrize("fields", [
    {},
    {"model_name": "13 Pro"},
    {"brand_source": "explicit", "filters": {"brand": "苹果"}},
    {"brand_source": "explicit", "model_name": "iPhone99Pro", "version": "Pro",
     "filters": {"brand": "苹果", "capacity": "256G"}},
])
def test_partial_known_parameters_pass_without_fabricated_budget_or_quantity(fields):
    supplied = result(**fields)
    frozen = copy.deepcopy(supplied)
    assert validate_purchase(supplied) == frozen
    assert "quantity" not in supplied["intents"][0]
    assert "price_max" not in supplied["intents"][0].get("filters", {})
    assert "catalog_model_id" not in supplied["intents"][0]


@pytest.mark.parametrize("field,value,rule", [
    ("quantity", True, "type"),
    ("quantity", 1.0, "type"),
    ("quantity", float("nan"), "type"),
    ("quantity", 0, "minimum"),
    ("version", "   ", "pattern"),
    ("version", None, "type"),
    ("unexpected", "extra", "additionalProperties"),
])
def test_schema_preserves_strict_types_nonblank_text_and_field_allowlist(field, value, rule):
    with pytest.raises(PurchaseValidationError) as failure:
        validate_purchase(result(**{field: value}))
    assert any(error["rule"] == rule for error in failure.value.errors)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), True])
def test_nonfinite_prices_and_boolean_numbers_are_rejected_at_the_price_path(value):
    with pytest.raises(PurchaseValidationError) as failure:
        validate_purchase(result(filters={"price_max": value}))
    assert failure.value.errors[0]["path"] == "/intents/0/filters/price_max"
    assert failure.value.errors[0]["rule"] == "type"


def test_schema_errors_are_bounded_and_do_not_include_the_full_schema():
    supplied = result(**{field: None for field in (
        "model_name", "catalog_model_id", "memory", "version", "quantity", "reason",
        "filters", "options", "requirements", "preferences", "model_candidates",
    )})
    with pytest.raises(PurchaseValidationError) as failure:
        validate_purchase(supplied)
    assert 1 <= len(failure.value.errors) <= 8
    assert len(str(failure.value)) <= 400
    assert "additionalProperties" not in str(failure.value)
