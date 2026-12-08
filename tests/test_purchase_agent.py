"""Exercise the existing Agent's catalog tool boundary without a model service."""
import copy
import json

import pytest

from middle_platform import server
from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable, MissingTradeBackend
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.purchase import validate_purchase
from middle_platform.recognition import ControlledRecognizer, PURCHASE_TOOLS, TradeRecognizer
from middle_platform.store import TradeStore


def response(name, arguments, identifier="step"):
    return {"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [{
        "id": identifier, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)},
    }]}}]}


class ScriptedModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def request(self, method, path, body):
        assert (method, path) == ("POST", "/chat/completions")
        self.requests.append(copy.deepcopy(body))
        return self.responses.pop(0)


@pytest.fixture
def catalog():
    records = [
        {"brand_id": "1", "brand": "苹果", "model_id": "apple-13", "model": "iPhone 13 Pro"},
        {"brand_id": "2", "brand": "小米", "model_id": "mi-13", "model": "小米 13 Pro"},
        {"brand_id": "3", "brand": "vivo", "model_id": "vivo-100", "model": "vivo X100 Pro"},
    ]
    return PhoneCatalog({"records": [{**record, "series_id": "s", "series": "系列", "attributes": {"容量": ["16G+512G"]}}
                                     for record in records]}, "catalog-digest")


def purchase(model="vivo X100 Pro", brand="vivo", identifier="vivo-100", **extra):
    return {"intents": [{"intent": "buy", "brand_source": "catalog", "catalog_model_id": identifier,
                         "filters": {"brand": brand, "model": model}, **extra}]}


def agent(model, catalog, max_calls=6):
    controlled = ControlledRecognizer(model, "offline-scripted-model", mode="purchase", max_calls=max_calls)
    return TradeRecognizer(controlled, None, None, None, catalog=catalog)


def test_actual_agent_calls_catalog_only_after_model_requests_lookup(catalog, monkeypatch):
    calls = []
    original_lookup = catalog.lookup
    monkeypatch.setattr(catalog, "lookup", lambda **arguments: calls.append(arguments) or original_lookup(**arguments))
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "X100 Pro"}),
        response("finish", purchase(memory="16G", filters={"brand": "vivo", "model": "vivo X100 Pro", "capacity": "512G"})),
    ])
    recognizer = agent(endpoint, catalog)
    assert calls == []
    result = recognizer.recognize([{"text": "X100 Pro 16+512谁有"}], {"merchant_id": "merchant", "expected": "GOLD"})
    assert calls == [{"query": "X100 Pro"}]
    assert result["intents"][0]["filters"]["brand"] == "vivo"
    assert result["intents"][0]["memory"] == "16G"
    assert all(body["tools"] == PURCHASE_TOOLS for body in endpoint.requests)
    assert "GOLD" not in json.dumps(endpoint.requests)
    tool_result = json.loads(endpoint.requests[1]["messages"][-1]["content"])["result"]
    assert tool_result["candidates"][0]["model_id"] == "vivo-100"


def test_finish_before_lookup_and_unknown_ids_are_rejected(catalog):
    endpoint = ScriptedModel([
        response("finish", purchase()),
        response("lookup_phone_models", {"query": "X100 Pro"}),
        response("finish", purchase(identifier="invented-id")),
        response("finish", purchase()),
    ])
    recognizer = agent(endpoint, catalog)
    result = recognizer.recognize([{"text": "X100 Pro谁有"}], {"merchant_id": "merchant"})
    assert len(endpoint.requests) == 4
    assert "error" in json.loads(endpoint.requests[1]["messages"][-1]["content"])
    assert "error" in json.loads(endpoint.requests[3]["messages"][-1]["content"])
    assert result["intents"][0]["catalog_model_id"] == "vivo-100"


def test_missing_brand_returns_schema_path_then_finishes_without_another_lookup(catalog, monkeypatch):
    lookups = []
    original_lookup = catalog.lookup
    monkeypatch.setattr(catalog, "lookup", lambda **arguments: lookups.append(arguments) or original_lookup(**arguments))
    invalid = purchase(filters={"model": "vivo X100 Pro"}, brand_source="explicit")
    corrected = purchase(brand_source="explicit")
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "vivo X100 Pro"}),
        response("finish", invalid), response("finish", corrected),
    ])
    result = agent(endpoint, catalog).recognize([{"text": "vivo X100 Pro谁有"}], {"merchant_id": "merchant"})
    feedback = json.loads(endpoint.requests[2]["messages"][-1]["content"])
    assert feedback["validation_errors"] == [{"path": "/intents/0/filters/brand", "rule": "required",
                                               "message": "required field is missing"}]
    assert "/intents/0/filters/brand" in feedback["validation_error"]
    assert lookups == [{"query": "vivo X100 Pro"}]
    assert result == corrected
    assert len(endpoint.requests) == 3
    assert "quantity" not in result["intents"][0]


def test_invalid_json_returns_syntax_error_then_reuses_received_catalog(catalog):
    malformed = response("finish", purchase())
    malformed["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = '{"intents": ['
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "X100 Pro"}), malformed, response("finish", purchase()),
    ])
    result = agent(endpoint, catalog).recognize([{"text": "X100 Pro谁有"}], {"merchant_id": "merchant"})
    feedback = json.loads(endpoint.requests[2]["messages"][-1]["content"])
    assert feedback["validation_errors"][0]["rule"] == "json_syntax"
    assert result == purchase()
    assert sum(call["function"]["name"] == "lookup_phone_models"
               for message in endpoint.requests[-1]["messages"] if message["role"] == "assistant"
               for call in message["tool_calls"]) == 1


def test_schema_failure_still_uses_the_existing_model_call_budget(catalog):
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "X100 Pro"}),
        response("finish", purchase(filters={"model": "vivo X100 Pro"})),
    ])
    with pytest.raises(IntegrationUnavailable, match="budget"):
        agent(endpoint, catalog, max_calls=2).recognize([{"text": "X100 Pro谁有"}], {"merchant_id": "merchant"})
    assert len(endpoint.requests) == 2


@pytest.mark.parametrize("name,arguments", [
    ("query_goods", {"filters": {}}),
    ("list_demands", {}),
    ("lookup_phone_models", {"query": "iPhone 13 Pro"}),
    ("lookup_phone_models", {"query": "13 Pro", "brand": "小米"}),
])
def test_model_cannot_query_inventory_or_invent_a_brand_to_narrow_catalog(catalog, name, arguments):
    final = {"intents": [{"intent": "buy", "brand_source": "unresolved", "model_name": "13 Pro"}]}
    endpoint = ScriptedModel([
        response(name, arguments),
        response("lookup_phone_models", {"query": "13 Pro"}),
        response("finish", final),
    ])
    result = agent(endpoint, catalog).recognize([{"text": "13 Pro谁有"}], {"merchant_id": "merchant"})
    assert "error" in json.loads(endpoint.requests[1]["messages"][-1]["content"])
    assert "brand" not in result["intents"][0].get("filters", {})


def test_cross_brand_candidates_cannot_be_forced_to_one_brand(catalog):
    unresolved = {"intents": [{"intent": "buy", "brand_source": "unresolved", "model_name": "13 Pro"}]}
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "13 Pro"}),
        response("finish", purchase(model="iPhone 13 Pro", brand="苹果", identifier="apple-13")),
        response("finish", unresolved),
    ])
    result = agent(endpoint, catalog).recognize([{"text": "求购13 Pro 256，苹果小米品牌还没选"}], {"merchant_id": "merchant"})
    assert "error" in json.loads(endpoint.requests[2]["messages"][-1]["content"])
    assert result == unresolved


def test_partial_lookup_is_not_proof_of_a_unique_model(catalog):
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "X100"}),
        response("finish", purchase()),
    ])
    with pytest.raises(IntegrationUnavailable, match="budget"):
        agent(endpoint, catalog, max_calls=2).recognize([{"text": "X100谁有"}], {"merchant_id": "merchant"})


def test_omitting_catalog_id_does_not_allow_a_guessed_standard_model(catalog):
    guessed = {"intents": [{"intent": "buy", "brand_source": "unresolved", "model_name": "13 Pro",
                            "filters": {"model": "iPhone 13 Pro"}}]}
    unresolved = {"intents": [{"intent": "buy", "brand_source": "unresolved", "model_name": "13 Pro",
                               "filters": {"model": "13 Pro"}}]}
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "13 Pro"}), response("finish", guessed), response("finish", unresolved),
    ])
    result = agent(endpoint, catalog).recognize([{"text": "13 Pro谁有"}], {"merchant_id": "merchant"})
    assert "error" in json.loads(endpoint.requests[2]["messages"][-1]["content"])
    assert result == unresolved


def test_model_must_receive_lookup_result_before_finishing(catalog):
    combined = response("lookup_phone_models", {"query": "X100 Pro"}, "lookup")
    combined["choices"][0]["message"]["tool_calls"].extend(
        response("finish", purchase(), "finish")["choices"][0]["message"]["tool_calls"])
    endpoint = ScriptedModel([combined, response("finish", purchase(), "after-result")])
    result = agent(endpoint, catalog).recognize([{"text": "X100 Pro谁有"}], {"merchant_id": "merchant"})
    assert len(endpoint.requests) == 2
    assert "error" in json.loads(endpoint.requests[1]["messages"][-1]["content"])
    assert result["intents"][0]["catalog_model_id"] == "vivo-100"


@pytest.mark.parametrize("brand_filter", ["苹果", "iPhone", "Apple"])
def test_iphone_brand_alias_can_be_explicit_with_verified_catalog_identity(catalog, brand_filter):
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "iPhone13Pro", "brand": brand_filter}),
        response("finish", purchase(model="iPhone 13 Pro", brand="苹果", identifier="apple-13", brand_source="explicit")),
    ])
    text = "Apple iPhone13Pro谁有" if brand_filter == "Apple" else "iPhone13Pro谁有"
    result = agent(endpoint, catalog).recognize([{"text": text}], {"merchant_id": "merchant"})
    assert result["intents"][0]["brand_source"] == "explicit"


def test_agent_can_resolve_iqoo_to_vivo_only_after_its_own_lookup():
    record = {"brand_id": "vivo", "brand": "vivo", "series_id": "iqoo", "series": "vivo·iQOO",
              "model_id": "iqoo-11", "model": "vivo iQOO 11 Pro", "attributes": {}}
    catalog = PhoneCatalog({"records": [record]}, "sha256")
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "iQOO 11 Pro", "brand": "iQOO"}),
        response("finish", purchase(model="vivo iQOO 11 Pro", identifier="iqoo-11")),
    ])
    result = agent(endpoint, catalog).recognize([{"text": "iQOO 11 Pro找一台"}], {"merchant_id": "merchant"})
    assert result["intents"][0]["filters"]["brand"] == "vivo"
    assert result["intents"][0]["brand_source"] == "catalog"
    assert len(endpoint.requests) == 2


@pytest.mark.parametrize("intent", [
    {"intent": "clarify", "text": "请补充预算"},
    {"intent": "buy", "brand_source": "unresolved", "quantity": 0},
    {"intent": "buy", "brand_source": "unresolved", "filters": {"price_max": float("nan")}},
    {"intent": "buy", "brand_source": "unresolved", "filters": {"condition": "靓机"}, "unrestricted": ["condition"]},
    {"intent": "buy", "brand_source": "unresolved", "filters": {"color": "红色"}, "options": {"color": ["红色", "蓝色"]}},
])
def test_purchase_contract_rejects_clarification_and_contradictions(intent):
    with pytest.raises(ValueError):
        validate_purchase({"intents": [intent]})


def test_read_only_internal_endpoint_reuses_agent_without_business_operations(tmp_path, catalog, monkeypatch):
    credentials = {}
    for name in ("api", "internal", "operator"):
        credentials[name] = tmp_path / (name + ".key")
        credentials[name].write_text(name * 40, encoding="utf-8")
    settings = Settings(data_dir=str(tmp_path), scope="test-purchase", background_enabled=False,
                        api_key_file=str(credentials["api"]), internal_key_file=str(credentials["internal"]),
                        operator_key_file=str(credentials["operator"]), model_name="offline-model")
    endpoint = ScriptedModel([
        response("lookup_phone_models", {"query": "X100 Pro"}), response("finish", purchase()),
    ])
    monkeypatch.setattr(server, "JsonEndpoint", lambda *arguments, **keywords: endpoint)
    store = TradeStore(tmp_path / "trade.sqlite3", settings.scope)
    service = TradeService(store, MissingTradeBackend(), None, None, settings)
    application = server.create_app(settings, service=service)
    application.config["TESTING"] = True
    client = application.test_client()
    payload = {"merchant_id": "merchant", "text": "X100 Pro谁有"}
    route = "/internal/recognize/purchase"
    headers = {"Authorization": "Bearer " + credentials["internal"].read_text()}
    assert client.post(route, json=payload).status_code == 401
    assert client.post(route, json=payload, headers={"Authorization": "Bearer " + credentials["api"].read_text()}).status_code == 401
    assert client.post(route, json=payload, headers=headers).status_code == 503
    assert endpoint.requests == []
    application.extensions["phone_catalog"] = catalog
    result = client.post(route, json=payload, headers=headers)
    assert result.status_code == 200
    assert result.json["catalog_calls"] == 1
    assert result.json["result"]["intents"][0]["filters"]["brand"] == "vivo"
    assert result.json["business_writes"] == result.json["messages_sent"] == result.json["inventory_queries_executed"] == 0
    assert all(store.list(kind) == [] for kind in ("demand", "publication", "batch", "issue", "action"))
