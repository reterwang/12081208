import json
from unittest.mock import Mock

import pytest

from middle_platform import pricing_text
from middle_platform.config import Settings
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogPurchaseTradeRecognizer
from middle_platform.tablet_specs import tablet_scope
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call


def api_candidate(name="iPhone 18 Pro", *, category=101, brand="10530", model="90001", capacity="256G",
                  fineness="靓机", tablet=False):
    return {"cateId": category, "brandId": brand, "modelId": model, "name": name,
            "capacityId": "678742", "capacityName": capacity, "finenessId": "99", "finenessName": fineness}


class Response:
    status = 200

    def __init__(self, value):
        self.value = value

    def read(self, limit):
        assert limit > 0
        return json.dumps(self.value, ensure_ascii=False).encode()


def test_parse_pricing_text_uses_fixed_https_path_bounded_and_ignores_fineness(monkeypatch):
    calls = []

    class Connection:
        def __init__(self, host, timeout):
            calls.append((host, timeout))

        def request(self, method, path, *, body, headers):
            calls.append((method, path, json.loads(body), headers))

        def getresponse(self):
            return Response({"respCode": 0, "respData": [api_candidate()]})

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(pricing_text, "HTTPSConnection", Connection)
    monkeypatch.setattr(pricing_text, "read_secret", lambda _path: "unit-test-key")
    rows = pricing_text.PricingText("unused").parse("求购苹果 iPhone 18 Pro 256G")
    assert calls[0] == ("openapi.zhuanzhuan.com", 1.5)
    assert calls[1][0:2] == ("POST", "/api/hero_ai/parsePricingText")
    assert calls[1][2] == {"text": "求购苹果 iPhone 18 Pro 256G", "token": "unit-test-key"}
    assert rows[0]["model"] == "iPhone 18 Pro" and rows[0]["capacity"] == "256G"
    assert "fineness" not in json.dumps(rows)


@pytest.mark.parametrize("payload", [
    {"respCode": 0, "respData": [api_candidate(), api_candidate(model="90002")]},
    {"respCode": 0, "respData": [api_candidate(name="小米 18 Pro")]},
    {"respCode": 1, "respData": []},
])
def test_parse_pricing_text_fails_closed_on_ambiguous_conflicting_or_error(payload, monkeypatch):
    class Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def request(self, *_args, **_kwargs):
            pass

        def getresponse(self):
            return Response(payload)

        def close(self):
            pass

    monkeypatch.setattr(pricing_text, "HTTPSConnection", Connection)
    monkeypatch.setattr(pricing_text, "read_secret", lambda _path: "key")
    result = pricing_text.PricingText("unused").parse("苹果 18 Pro 256G")
    if payload["respCode"] != 0 or payload["respData"] and payload["respData"][0]["name"].startswith("小米"):
        assert result is None
    else:
        assert len(result) == len(payload["respData"])
        assert pricing_text.matched_candidate("苹果 18 Pro 256G", result)[1] is None


def test_unlisted_phone_uses_api_evidence_but_ignores_grade_and_explicit_capacity_wins(monkeypatch):
    catalog = PhoneCatalog({"records": [{"brand_id": "x", "brand": "Apple", "series_id": "x", "series": "iPhone",
                                       "model_id": "old", "model": "iPhone 15 Pro", "attributes": {}}]}, "offline")
    endpoint = ScriptedModel(tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit",
        "catalog_model_id": "90001", "filters": {"brand": "苹果", "model": "iPhone 18 Pro", "capacity": "512G"}}]}))
    provider = Mock()
    provider.parse.return_value = [pricing_text._candidate(api_candidate(capacity="256G"))]
    result = CatalogPurchaseTradeRecognizer(endpoint, "offline", catalog, max_calls=3, max_tokens=512,
        pricing=provider).recognize([{"text": "@侠客联盟-AI小助手 找苹果 iPhone 18 Pro 512G 小花"}], {})
    assert result["intents"] == [{"intent": "buy", "filters": {"brand": "苹果", "model": "iPhone 18 Pro",
                                                                   "capacity": "512G", "model_id": "90001"}}]
    assert "fineness" not in json.dumps(result)


@pytest.mark.parametrize("source_text,query,category,record", [
    ("求购 vivo X200 256G", "vivo X200", "phone",
     {"brand_id": "vivo", "brand": "vivo", "series_id": "x", "series": "X系列",
      "model_id": "vivo-x200", "model": "vivo X200", "attributes": {}}),
    ("找小米平板6 256G", "小米平板6", "tablet",
     {"category": "tablet", "category_id": "119", "brand_id": "mi", "brand": "小米",
      "series_id": "pad", "series": "平板系列", "model_id": "mi-pad6",
      "model": "小米 平板6 11.0英寸", "attributes": {}}),
])
def test_empty_pricing_result_falls_back_to_matching_local_catalog(source_text, query, category, record):
    provider = Mock()
    provider.parse.return_value = []
    calls = []

    def local_lookup(**arguments):
        calls.append(arguments)
        return {"query": arguments["query"], "match_type": "alias", "total": 1,
                "truncated": False, "candidates": [record]}

    result = pricing_text.RequestEvidence(source_text, provider, None, local_lookup).lookup(query)

    assert result["provider"] == "local_catalog"
    assert result["candidates"] == [record]
    expected_query = source_text if category == "tablet" else query
    assert calls == [{"query": expected_query, "brand": "", "limit": 8, "category": category}]


def test_real_local_tablet_catalog_does_not_promote_a_pro_variant():
    catalog = PhoneCatalog({"records": [
        {"category": "tablet", "category_id": "119", "brand_id": "mi", "brand": "小米",
         "series_id": "pad", "series": "平板", "model_id": "1", "model": "小米 平板6 11.0英寸",
         "attributes": {}},
        {"category": "tablet", "category_id": "119", "brand_id": "mi", "brand": "小米",
         "series_id": "pad", "series": "平板", "model_id": "2", "model": "小米 平板6 Pro 11.0英寸",
         "attributes": {}},
    ]}, "offline")
    provider = Mock()
    provider.parse.return_value = []

    result = pricing_text.RequestEvidence("找小米平板6", provider, None, catalog.lookup).lookup("小米平板6")

    assert result["total"] == 1
    assert result["candidates"][0]["model"] == "小米 平板6 11.0英寸"


def test_nonempty_ambiguous_api_result_is_not_replaced_by_local_catalog():
    provider = Mock()
    provider.parse.return_value = [
        pricing_text._candidate(api_candidate("iPad Pro 11 (2022)", category=119, brand="10530", model="1")),
        pricing_text._candidate(api_candidate("iPad Pro 11 (2024)", category=119, brand="10530", model="2")),
    ]
    local_lookup = Mock()

    result = pricing_text.RequestEvidence("找 iPad Pro 11寸", provider, None, local_lookup).lookup("iPad Pro")

    assert result["provider"] == "internal_api"
    assert result["match_type"] == "ambiguous"
    assert result["total"] == 2
    local_lookup.assert_not_called()


def test_same_api_text_is_cached_across_tool_limits():
    provider = Mock()
    provider.parse.return_value = [pricing_text._candidate(api_candidate())]
    evidence = pricing_text.RequestEvidence("找苹果 iPhone 18 Pro", provider, None, None)

    first = evidence.lookup("苹果 iPhone 18 Pro", limit=1)
    second = evidence.lookup("苹果 iPhone 18 Pro", limit=20)

    assert provider.parse.call_count == 1
    assert first["total"] == second["total"] == 1


def test_empty_pricing_result_does_not_promote_generic_android_tablet_to_catalog_candidate():
    provider = Mock()
    provider.parse.return_value = []
    local_lookup = Mock()
    local_lookup.return_value = {"query": "安卓平板", "match_type": "partial", "total": 20,
                                 "truncated": True, "candidates": [{"model_id": "wrong"}]}

    result = pricing_text.RequestEvidence("找安卓平板 700 到 4000", provider, None, local_lookup).lookup()

    assert result["provider"] == "tablet_text"
    assert result["candidates"] == []
    local_lookup.assert_not_called()


def test_local_catalog_evidence_can_validate_a_model_id_after_api_empty():
    catalog = PhoneCatalog({"records": [{"brand_id": "vivo", "brand": "vivo", "series_id": "x",
        "series": "X系列", "model_id": "90001", "model": "vivo X200", "attributes": {}}]}, "offline")
    endpoint = ScriptedModel(
        tool_call("lookup_phone_models", {"query": "vivo X200"}),
        tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit",
            "catalog_model_id": "90001", "filters": {"brand": "vivo", "model": "vivo X200",
                                                                  "capacity": "256G"}}]}),
    )
    provider = Mock()
    provider.parse.return_value = []

    result = CatalogPurchaseTradeRecognizer(endpoint, "offline", catalog, max_calls=3, max_tokens=512,
        pricing=provider).recognize([{"text": "@侠客联盟-AI小助手 找 vivo X200 256G"}], {})

    assert result["intents"][0]["filters"]["model"] == "vivo X200"
    assert result["intents"][0]["filters"]["model_id"] == "90001"
    assert any(lookup["provider"] == "local_catalog" and lookup["total"] == 1
               for lookup in result["purchase_intake"]["lookups"])


def test_empty_pricing_result_replays_a_tablet_request_without_inventing_specs():
    catalog = PhoneCatalog({"records": [{"category": "tablet", "category_id": "119", "brand_id": "mi",
        "brand": "小米", "series_id": "pad", "series": "平板", "model_id": "123456",
        "model": "小米 平板6 11.0英寸", "attributes": {}}]}, "offline")
    endpoint = ScriptedModel(tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit",
        "catalog_model_id": "123456", "filters": {"brand": "小米", "model": "小米 Pad 6",
        "category": "tablet", "capacity": "256G"}}]}))
    provider = Mock()
    provider.parse.return_value = []

    result = CatalogPurchaseTradeRecognizer(endpoint, "offline", catalog, max_calls=3, max_tokens=512,
        pricing=provider).recognize([{"text": "@侠客联盟-AI小助手 找小米平板6 256G"}], {})

    filters = result["intents"][0]["filters"]
    assert result["purchase_intake"]["status"] == "recognized"
    assert filters == {"brand": "小米", "model": "小米 Pad 6", "category": "tablet",
                       "capacity": "256G", "model_id": "123456"}
    assert "year" not in filters and "screen_size" not in filters and "network" not in filters


def test_brandless_api_phone_requires_source_brand_or_explicit_matching_identity():
    candidate = pricing_text._candidate(api_candidate())
    assert pricing_text.matched_candidate("找 18 Pro 256G", [candidate]) == (None, None)
    assert pricing_text.matched_candidate("找苹果 18 Pro 256G", [candidate])[1]["brand"] == "苹果"


def test_non_purchase_tablet_content_cannot_seed_api_or_tool_lookup(monkeypatch):
    catalog = PhoneCatalog({"records": [{"brand_id": "x", "brand": "Apple", "series_id": "x", "series": "iPhone",
                                       "model_id": "old", "model": "iPhone 15 Pro", "attributes": {}}]}, "offline")
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}))
    provider = Mock()
    result = CatalogPurchaseTradeRecognizer(endpoint, "offline", catalog, max_calls=3, max_tokens=512,
        pricing=provider).recognize([{"text": "@侠客联盟-AI小助手 我有 iPad Pro 11寸 要出"}], {})
    assert result["purchase_intake"]["status"] == "no_draft"
    provider.parse.assert_not_called()
    assert len(endpoint.requests) == 1 and len(endpoint.requests[0]["messages"]) == 2


@pytest.mark.parametrize("source_text,expected", [
    ("求购 iPad Pro 2022款 11寸 256G Wi-Fi", {"year": "2022", "screen_size": "11", "network": "wifi"}),
    ("找小米 Pad 7S Pro 12.5英寸 12+256G", {"model": "小米 Pad 7S Pro", "screen_size": "12.5"}),
    ("找安卓平板1000以内", {"platform": "android"}),
])
def test_tablet_text_fallback_scope(source_text, expected):
    scope = tablet_scope(source_text)
    assert scope is not None and scope["category"] == "tablet"
    assert all(scope[key] == value for key, value in expected.items())


@pytest.mark.parametrize("source_text,absent", [
    ("求购 iPad Pro 最高2024", {"year", "screen_size"}),
    ("求购 iPad Pro 12.5k", {"year", "screen_size"}),
])
def test_tablet_price_text_is_not_reinterpreted_as_model_specs(source_text, absent):
    scope = tablet_scope(source_text)
    assert scope is not None
    assert not absent & scope.keys()


def test_tablet_api_candidate_requires_matching_name_and_scope():
    candidate = pricing_text._candidate(api_candidate("iPad Pro 11 (2022)", category=119, brand="10530", model="90002"))
    assert candidate and candidate["category"] == "tablet"
    query = "找 iPad Pro 11寸 2022款 256G"
    assert pricing_text.matched_candidate(query, [candidate], tablet=tablet_scope(query))[1] == candidate
    assert pricing_text.matched_candidate("找 iPad Pro 2024款 11寸 256G", [candidate],
                                          tablet=tablet_scope("找 iPad Pro 2024款 11寸 256G")) == (None, None)


def test_settings_keep_remote_sku_and_parsing_off_by_default():
    settings = Settings.from_env({"TRADE_SCOPE": "offline-test"})
    assert not settings.alliance_sku_enabled and settings.alliance_pricing_budget == 0
    assert not settings.readiness()["purchase_internal_parsing_configured"]
    assert settings.readiness()["alliance_pricing_budget"] == 0
    with pytest.raises(ValueError, match="absolute"):
        Settings(purchase_internal_parse_key_file="relative-key")
