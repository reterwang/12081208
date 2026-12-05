"""Service credentials must not become operator authority or leak across scopes."""
import io
import json
import urllib.request
from dataclasses import replace

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable, JsonEndpoint, MissingTradeBackend, validate_snapshot
from middle_platform.inbound import SCRM_HANDOFF_PROBE
from middle_platform.recognition import CloudCustomerService, ControlledRecognizer, TradeRecognizer, validate_intents
from middle_platform.server import create_app
from middle_platform.store import TradeStore
from tests.test_group_posting_compliance import forbid_network
from tests.test_trade_sandbox_runtime import FakeHub, runtime_app


@pytest.fixture
def workspace(tmp_path):
    credentials = {}
    for name in ("api", "internal", "operator"):
        path = tmp_path / (name + ".key")
        path.write_text(name * 40, encoding="utf-8")
        credentials[name] = path
    settings = Settings(data_dir=str(tmp_path), scope="test-scope", background_enabled=False,
                        api_key_file=str(credentials["api"]), internal_key_file=str(credentials["internal"]),
                        operator_key_file=str(credentials["operator"]))
    store = TradeStore(tmp_path / "trade.db", settings.scope)
    service = TradeService(store, MissingTradeBackend(), None, None, settings)
    application = create_app(settings, service=service)
    application.config.update(TESTING=True)
    return application.test_client(), service, credentials


@pytest.fixture
def business_sources(workspace, tmp_path):
    client, service, credentials = workspace
    for name in ("catalog", "membership"):
        path = tmp_path / (name + ".key")
        path.write_text("synthetic-" + name * 8, encoding="utf-8")
        credentials[name] = path
    settings = replace(client.application.extensions["settings"], catalog_key_file=str(credentials["catalog"]),
                       membership_key_file=str(credentials["membership"]))
    application = create_app(settings, service=service)
    application.config.update(TESTING=True)
    return application.test_client(), service, credentials


def token(credentials, name):
    return {"Authorization": "Bearer " + credentials[name].read_text()}


def login(client, credentials):
    response = client.post("/api/session", json={"username": "pilot-operator", "password": credentials["operator"].read_text()})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json["csrf"]}


def event():
    return {"event_id": "source-1", "scope": "test-scope", "type": "wechat.message", "conversation_id": "room-1",
            "group_id": "room-1", "sender_id": "member-1", "occurred_at": 1800000000, "direction": "in",
            "content": {"text": "求购15 Pro靓机3000以内", "media": []}}


def test_events_are_durable_before_ack_and_duplicate_conflicts_are_visible(workspace):
    client, service, credentials = workspace
    response = client.post("/api/events", json=event(), headers=token(credentials, "api"))
    assert response.status_code == 202
    assert response.json["scope"] == "test-scope" and response.json["status"] == "accepted"
    assert service.store.event("source-1") is not None
    assert client.post("/api/events", json=event(), headers=token(credentials, "api")).json["status"] == "duplicate"
    changed = event()
    changed["content"]["text"] = "改收16 Pro"
    assert client.post("/api/events", json=changed, headers=token(credentials, "api")).status_code == 409
    changed["event_id"] = "another"
    changed["scope"] = "other-scope"
    assert client.post("/api/events", json=changed, headers=token(credentials, "api")).status_code == 403
    assert len(service.store.list("batch")) == 1


def test_source_cannot_read_business_state_or_execute_rounds(workspace):
    client, _, credentials = workspace
    assert client.get("/api/state", headers=token(credentials, "api")).status_code == 401
    assert client.post("/internal/run", json={}, headers=token(credentials, "api")).status_code == 401
    assert client.post("/api/events", json=event(), headers=token(credentials, "internal")).status_code == 401
    assert client.post("/api/events", json=event()).status_code == 401
    assert client.get("/api/results/example").status_code == 401


@pytest.mark.parametrize("event_type", ["catalog.changed", "membership.changed"])
def test_message_source_cannot_publish_business_changes_with_self_reported_authority(workspace, event_type):
    client, _service, credentials = workspace
    forged = {**event(), "type": event_type, "source": "trusted-platform", "synthetic": True,
              "runtime_source": "synthetic"}
    response = client.post("/api/events", json=forged, headers=token(credentials, "api"))
    assert response.status_code == 403
    login(client, credentials)
    assert client.get("/api/state").json["batches"] == []
    accepted = client.post("/api/events", json=event(), headers=token(credentials, "api"))
    assert accepted.status_code == 202 and accepted.json["status"] == "accepted"
    repeated = client.post("/api/events", json=event(), headers=token(credentials, "api"))
    assert repeated.status_code == 202 and repeated.json["status"] == "duplicate"
    assert len(client.get("/api/state").json["batches"]) == 1


@pytest.mark.parametrize("source,event_type", [("catalog", "catalog.changed"), ("membership", "membership.changed")])
def test_trusted_business_sources_preserve_receipts_deduplication_and_identity_conflicts(business_sources, source, event_type):
    client, _service, credentials = business_sources
    payload = {**event(), "type": event_type}
    accepted = client.post("/api/events", json=payload, headers=token(credentials, source))
    assert accepted.status_code == 202 and accepted.json["status"] == "accepted"
    repeated = client.post("/api/events", json=payload, headers=token(credentials, source))
    assert repeated.status_code == 202 and repeated.json["status"] == "duplicate"
    conflict = client.post("/api/events", json={**payload, "occurred_at": 1800000001}, headers=token(credentials, source))
    assert conflict.status_code == 409
    denied = client.post("/api/events", json={**payload, "event_id": "wrong-scope", "scope": "other-scope"},
                         headers=token(credentials, source))
    assert denied.status_code == 403
    login(client, credentials)
    state = client.get("/api/state").json
    assert len(state["batches"]) == 1 and state["batches"][0]["type"] == event_type
    assert not any(action["kind"] in {"backend", "send"} for action in state["actions"])


@pytest.mark.parametrize("source", ["catalog", "membership"])
@pytest.mark.parametrize("invalid", ["empty", "short", "long", "whitespace", "unicode"])
def test_business_source_credentials_reject_invalid_private_values(business_sources, source, invalid):
    client, service, credentials = business_sources
    values = {"empty": "", "short": "S" * 31, "long": "L" * 257, "whitespace": "S" * 32 + " invalid",
              "unicode": "S" * 32 + "私有"}
    credentials[source].write_text(values[invalid], encoding="utf-8")
    with pytest.raises(ValueError) as failure:
        create_app(client.application.extensions["settings"], service=service)
    assert all(not value or value not in str(failure.value) for value in values.values())


@pytest.mark.parametrize("source", ["catalog", "membership"])
@pytest.mark.parametrize("other_role", ["api_key_file", "internal_key_file", "operator_key_file", "other_source",
    "wecom_test_quote_key_file", "manual_group_notice_key_file", "platform_key_file", "messenger_key_file",
    "customer_service_key_file", "model_key_file", "autoloop_source_key_file", "autoloop_owner_key_file", "feishu_secret_file"])
def test_business_source_credentials_are_distinct_from_existing_roles(business_sources, source, other_role):
    client, service, credentials = business_sources
    if other_role == "other_source":
        other_role = "membership_key_file" if source == "catalog" else "catalog_key_file"
    settings = replace(client.application.extensions["settings"], **{other_role: str(credentials[source])})
    with pytest.raises(ValueError) as failure:
        create_app(settings, service=service)
    assert credentials[source].read_text() not in str(failure.value)


@pytest.mark.parametrize("source,event_type,status", [
    ("api", "catalog.changed", 403), ("api", "membership.changed", 403),
    ("catalog", "membership.changed", 403), ("membership", "catalog.changed", 403),
    ("catalog", "wechat.message", 403), ("membership", "wechat.message", 403),
    ("catalog", SCRM_HANDOFF_PROBE, 403), ("membership", SCRM_HANDOFF_PROBE, 403),
    ("internal", "catalog.changed", 401), ("internal", "membership.changed", 401),
    ("operator", "catalog.changed", 401), ("operator", "membership.changed", 401),
])
def test_business_event_sources_cannot_cross_event_or_operator_roles(business_sources, source, event_type, status):
    client, _service, credentials = business_sources
    forged = {**event(), "type": event_type, "source": event_type, "synthetic": True, "runtime_source": "synthetic"}
    response = client.post("/api/events", json=forged, headers=token(credentials, source))
    assert response.status_code == status
    assert all(path.read_text() not in response.text for path in credentials.values())
    login(client, credentials)
    state = client.get("/api/state").json
    assert state["batches"] == [] and state["actions"] == []


@pytest.mark.parametrize("event_type", ["catalog.changed", "membership.changed"])
def test_missing_business_source_configuration_cannot_be_replaced_with_a_page_session(workspace, event_type):
    client, _service, credentials = workspace
    payload = {**event(), "type": event_type}
    assert client.post("/api/events", json=payload).status_code == 401
    assert client.post("/api/events", json=payload, headers={"Authorization": "Bearer unconfigured-machine-credential"}).status_code == 401
    csrf = login(client, credentials)
    assert client.post("/api/events", json=payload, headers=csrf).status_code == 401
    assert client.get("/api/state").json["batches"] == []


@pytest.mark.parametrize("source,event_type", [("catalog", "catalog.changed"), ("membership", "membership.changed")])
def test_each_business_source_can_be_configured_independently(business_sources, source, event_type):
    client, service, credentials = business_sources
    other_source = "membership" if source == "catalog" else "catalog"
    settings = replace(client.application.extensions["settings"], **{other_source + "_key_file": ""})
    isolated = create_app(settings, service=service).test_client()
    assert isolated.post("/api/events", json={**event(), "type": event_type}, headers=token(credentials, other_source)).status_code == 401
    accepted = isolated.post("/api/events", json={**event(), "type": event_type}, headers=token(credentials, source))
    assert accepted.status_code == 202 and accepted.json["status"] == "accepted"


@pytest.mark.parametrize("source", ["catalog", "membership"])
def test_business_source_identity_does_not_grant_execution_or_page_access(business_sources, source):
    client, _service, credentials = business_sources
    headers = token(credentials, source)
    assert client.get("/api/state", headers=headers).status_code == 401
    assert client.post("/internal/run", json={}, headers=headers).status_code == 401
    probe = {"type": SCRM_HANDOFF_PROBE, "scope": "test-scope"}
    assert client.post("/api/events", json=probe, headers=headers).status_code == 403
    login(client, credentials)
    state = client.get("/api/state").json
    assert state["batches"] == [] and state["actions"] == []


def test_message_source_handoff_probe_remains_scoped_and_has_no_business_effects(business_sources):
    client, _service, credentials = business_sources
    probe = {"type": SCRM_HANDOFF_PROBE, "scope": "test-scope"}
    ready = client.post("/api/events", json=probe, headers=token(credentials, "api"))
    assert ready.status_code == 200 and ready.json == {**probe, "status": "ready"}
    assert client.post("/api/events", json={**probe, "scope": "other-scope"}, headers=token(credentials, "api")).status_code == 403
    assert client.post("/api/events", json={**probe, "synthetic": True}, headers=token(credentials, "api")).status_code == 400
    login(client, credentials)
    state = client.get("/api/state").json
    assert state["batches"] == [] and state["actions"] == []


@pytest.mark.parametrize("event_type,source", [("catalog.changed", "catalog"), ("membership.changed", "membership")])
def test_full_runtime_synthetic_label_cannot_enable_sandbox_source_permissions(business_sources, event_type, source):
    client, _service, credentials = business_sources
    settings = replace(client.application.extensions["settings"], runtime_mode="full", runtime_source="synthetic")
    isolated = create_app(settings).test_client()
    payload = {**event(), "type": event_type, "synthetic": True, "runtime_source": "synthetic"}
    assert isolated.post("/api/events", json=payload, headers=token(credentials, "api")).status_code == 403
    accepted = isolated.post("/api/events", json=payload, headers=token(credentials, source))
    assert accepted.status_code == 202 and accepted.json["status"] == "accepted"


@pytest.mark.parametrize("source", ["catalog", "membership"])
def test_configured_business_source_key_files_must_be_readable(business_sources, tmp_path, source):
    client, service, _credentials = business_sources
    settings = replace(client.application.extensions["settings"], **{source + "_key_file": str(tmp_path / "missing.key")})
    with pytest.raises(ValueError, match="configured secret file is unavailable"):
        create_app(settings, service=service)


@pytest.mark.parametrize("credential", ["unrecognized-machine-credential", "合成未知机器凭据"])
def test_unknown_business_source_credential_is_denied(business_sources, credential):
    client, _service, credentials = business_sources
    response = client.post("/api/events", json={**event(), "type": "catalog.changed"},
                           headers={"Authorization": "Bearer " + credential})
    assert response.status_code == 401
    assert all(path.read_text() not in response.text for path in credentials.values())


def test_server_enabled_sandbox_retains_legacy_catalog_proxy_and_membership_receipts(runtime_app, monkeypatch):
    settings = replace(runtime_app["settings"], sandbox_source_url="http://127.0.0.1:8000")
    application = create_app(settings, autoloop=FakeHub())
    client = application.test_client()
    receipts = []

    def loopback(_opener, outgoing, timeout=None):
        assert outgoing.full_url == "http://127.0.0.1:8000/api/events" and outgoing.get_method() == "POST"
        assert outgoing.get_header("Authorization") == "Bearer " + runtime_app["credentials"]["api"]
        assert json.loads(outgoing.data)["type"] == "catalog.changed"
        response = application.test_client().post("/api/events", data=outgoing.data, headers=dict(outgoing.header_items()))
        assert response.status_code == 202
        receipts.append(response.json["status"])
        return io.BytesIO(response.data)

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", loopback)
    session = client.post("/api/session", json={"username": settings.operator_id, "password": runtime_app["credentials"]["operator"]})
    assert session.status_code == 200
    csrf = {"X-CSRF-Token": session.json["csrf"]}
    assert client.post("/api/sandbox/clock", json={"freeze": True}, headers=csrf).status_code == 200
    for _attempt in range(2):
        response = client.post("/api/sandbox/catalog", json={"event_id": "legacy-catalog", "products": []}, headers=csrf)
        assert response.status_code == 202
    assert receipts == ["accepted", "duplicate"]
    state = client.get("/api/sandbox/state").json
    membership = {"type": "membership.changed", "event_id": "legacy-membership", "scope": state["scope"],
                  "sender_id": "M01", "group_id": "G01", "occurred_at": state["business_time"]}
    headers = {"Authorization": "Bearer " + runtime_app["credentials"]["api"]}
    accepted = client.post("/api/events", json=membership, headers=headers)
    repeated = client.post("/api/events", json=membership, headers=headers)
    assert accepted.status_code == repeated.status_code == 202
    assert accepted.json["status"] == "accepted" and repeated.json["status"] == "duplicate"
    state = client.get("/api/sandbox/state").json
    assert sorted(batch["type"] for batch in state["business"]["batches"]) == ["catalog.changed", "membership.changed"]
    assert not any(action["kind"] in {"backend", "message"} for action in state["business"]["actions"])
    assert state["model_requests"] == 0


def test_operator_decision_requires_session_csrf_and_current_version(workspace):
    client, service, credentials = workspace
    batch = service.store.put("batch", "batch-review", {"state": "blocked", "subject": "trade:review", "events": [],
                                                       "group_id": "room-1", "conversation_id": "room-1", "sender_id": "member-1"})
    service.store.put("issue", "review-1", {"state": "open", "kind": "batch", "subject_id": batch["id"], "summary": "核对身份"})
    route = "/api/matters/issue/review-1/decisions"
    assert client.post(route, json={"decision": "resume", "expected_version": 1}, headers=token(credentials, "api")).status_code == 401
    headers = login(client, credentials)
    assert client.post(route, json={"decision": "resume", "expected_version": 1}).status_code == 403
    assert client.post(route, json={"decision": "resume", "expected_version": 0}, headers=headers).status_code == 409
    assert client.post(route, json={"decision": "resume", "expected_version": 1}, headers=headers).status_code == 409
    result = client.post(route, json={"decision": "resume", "expected_version": 1,
                                     "subject_expected_version": batch["_version"], "reason": "已核实"}, headers=headers)
    assert result.status_code == 200 and result.json["state"] == "resolved"
    audits = service.store.evidence()
    assert any(record["data"].get("operator") == "pilot-operator" for record in audits)
    assert client.delete("/api/session", headers=headers).status_code == 200
    assert client.get("/api/state").status_code == 401


def test_workbench_has_no_credentials_and_reports_missing_integrations(workspace):
    client, _, credentials = workspace
    page = client.get("/ui")
    assert page.status_code == 200 and "贸易自动化工作台" in page.text
    assert page.headers["X-Frame-Options"] == "DENY"
    for path in ("/ui", "/assets/app.js", "/healthz"):
        response = client.get(path)
        assert all(value.read_text() not in response.text for value in credentials.values())
    login(client, credentials)
    state = client.get("/api/state")
    assert state.status_code == 200
    assert state.json["readiness"]["sending_enabled"] is False
    assert state.json["readiness"]["platform_configured"] is False
    assert state.json["external_metrics"]["platform_orders"] is None


def test_login_limits_and_wrong_origin_do_not_open_a_session(workspace):
    client, _, credentials = workspace
    good = {"username": "pilot-operator", "password": credentials["operator"].read_text()}
    assert client.post("/api/session", json=good, headers={"Origin": "https://untrusted.example"}).status_code == 403
    for _attempt in range(10):
        assert client.post("/api/session", json={"username": "pilot-operator", "password": "bad"}).status_code == 401
    assert client.post("/api/session", json=good).status_code == 429
    assert client.get("/api/session").json["authenticated"] is False


class ModelEndpoint:
    def __init__(self, calls):
        self.calls = iter(calls)
        self.requests = []

    def request(self, method, path, body):
        self.requests.append(json.loads(json.dumps(body)))
        return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": next(self.calls)}}]}


def call(name, arguments, identifier="tool-1"):
    return {"id": identifier, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def test_model_can_query_bound_tools_but_writes_require_validated_intents():
    endpoint = ModelEndpoint([[call("query_goods", {"filters": {"model": "15 Pro", "price_max": 3000}})],
                              [call("finish", {"intents": [{"intent": "buy", "filters": {"model": "15 Pro", "price_max": 3000}}]})]])
    queried = []
    recognizer = ControlledRecognizer(endpoint, "offline-model")
    result = recognizer.recognize([{"text": "求购15 Pro"}], {}, {"query_goods": lambda filters: queried.append(filters) or {"products": []}})
    assert result["intents"][0]["intent"] == "buy" and queried == [{"model": "15 Pro", "price_max": 3000}]
    assert len(endpoint.requests) == 2
    assert endpoint.requests[1]["messages"][-1]["role"] == "tool"


def test_model_cannot_call_a_mutation_or_override_tool_viewer():
    endpoint = ModelEndpoint([[call("mark_sold", {"product_ids": ["p1"]}), call("query_goods", {"filters": {}, "viewer_id": "other"}, "tool-2")],
                              [call("finish", {"intents": [{"intent": "clarify", "text": "请说明对应商品"}]})]])
    touched = []
    result = ControlledRecognizer(endpoint, "offline-model").recognize([], {}, {"mark_sold": lambda **_args: touched.append(True), "query_goods": lambda _filters: touched.append(True)})
    assert not touched and result["intents"][0]["intent"] == "clarify"


def test_model_budget_and_invalid_explicit_filters_fail_closed():
    endpoint = ModelEndpoint([[call("list_demands", {})]] * 2)
    with pytest.raises(IntegrationUnavailable, match="budget"):
        ControlledRecognizer(endpoint, "offline-model", max_calls=2).recognize([], {})
    for filters in ({"price_max": float("nan")}, {"price_max": True}, {"unknown_constraint": "x"}):
        with pytest.raises(ValueError):
            validate_intents({"intents": [{"intent": "buy", "filters": filters}]})


def test_permissions_and_unreliable_counts_are_not_invented():
    with pytest.raises(IntegrationUnavailable):
        validate_snapshot({"products": []}, {})
    product = {"id": "p1", "stock_id": "s1", "status": "available", "quantity": 1, "model": "15 Pro", "price": 2999, "version": 1}
    result = validate_snapshot({"permission_checked": True, "quantity_reliable": True,
                                "products": [product, dict(product), {**product, "id": "p2", "stock_id": "s2", "price": 3001}]},
                               {"model": "15 Pro", "price_max": 3000})
    assert result["quantity"] == 1 and len(result["products"]) == 1
    result = validate_snapshot({"permission_checked": True, "quantity_reliable": True,
                                "products": [product, {**product, "quantity": 2}]}, {})
    assert result["quantity"] is None


def test_semantic_transport_requires_explicit_credential_file(tmp_path):
    with pytest.raises(ValueError):
        JsonEndpoint("https://user:pass@example.test", "")
    endpoint = JsonEndpoint("https://example.test", "", transport=lambda *_arguments: {})
    with pytest.raises(IntegrationUnavailable):
        endpoint.request("POST", "/v1/trade/query-goods", {})


def test_model_seller_price_and_existing_matter_targets_reach_business_validation():
    value = {"intents": [{"intent": "sell", "publication_id": "listing-1", "quoted_price": 2999,
                          "filters": {"model": "15 Pro"}},
                         {"intent": "revise", "target_filters": {"model": "15 Pro"}, "filters": {"price_max": 3200}}]}
    assert validate_intents(value) == value
    for invalid in (True, -1, float("nan")):
        with pytest.raises(ValueError):
            validate_intents({"intents": [{"intent": "sell", "quoted_price": invalid}]})


def test_cloud_customer_service_uses_existing_chat_request_field_names_for_whole_batch():
    class CloudEndpoint:
        def request(self, method, path, body):
            assert method == "POST" and path == "/api/chat"
            assert body["conversation"]["conversation_id"] == "room-1"
            assert body["sender"]["sender_id"] == "member-1"
            assert body["current_message"]["content"] == "小程序怎么登录\n验证码没收到"
            assert body["current_message"]["message_ids"] == ["m1", "m2"]
            assert body["current_message"]["event_id"].startswith("trade-")
            return {"auto_send": False, "final_action": "transfer"}
    plugin = CloudCustomerService(CloudEndpoint())
    answer = plugin.answer([{"message_id": "m1", "text": "小程序怎么登录"}, {"message_id": "m2", "text": "验证码没收到"}],
                           scope="pilot", conversation_id="room-1", sender_id="member-1")
    assert answer["auto_send"] is False


def test_component_configuration_is_explicit_bounded_and_default_off():
    defaults = Settings.from_env({})
    assert defaults.feishu_enabled is False
    assert defaults.catalog_key_file == defaults.membership_key_file == ""
    assert defaults.readiness()["recognizer_configured"] is False
    assert defaults.readiness()["image_input_configured"] is False
    assert defaults.readiness()["feishu_configured"] is False
    configured = Settings.from_env({
        "TRADE_MODEL_URL": "https://model.example.test/openai/v1", "TRADE_MODEL_NAME": "text-model",
        "TRADE_MODEL_KEY_FILE": "/private/model.key", "TRADE_VISION_MODEL_NAME": "vision-model",
        "TRADE_MEDIA_DIR": "/data/media", "TRADE_MEDIA_MAX_IMAGES": "2", "TRADE_MEDIA_MAX_BYTES": "1024",
        "TRADE_MEDIA_MAX_PIXELS": "10000", "TRADE_MODEL_MAX_TOKENS": "4096",
        "TRADE_FEISHU_ENABLED": "true", "TRADE_FEISHU_APP_ID": "cli_synthetic",
        "TRADE_FEISHU_SECRET_FILE": "/private/feishu.key", "TRADE_FEISHU_CHAT_ID": "oc_synthetic",
        "TRADE_WORKBENCH_URL": "https://workbench.example.test/ui",
        "TRADE_CATALOG_KEY_FILE": "/private/catalog.key", "TRADE_MEMBERSHIP_KEY_FILE": "/private/membership.key",
    })
    assert configured.media_max_images == 2 and configured.model_max_tokens == 4096
    assert configured.catalog_key_file == "/private/catalog.key" and configured.membership_key_file == "/private/membership.key"
    readiness = configured.readiness()
    assert readiness["text_model"] == "text-model" and readiness["vision_model"] == "vision-model"
    assert readiness["image_input_configured"] is True and readiness["feishu_configured"] is True
    assert readiness["platform_configured"] is False and readiness["sending_enabled"] is False
    assert "private" not in json.dumps(readiness)


@pytest.mark.parametrize("variable,value", [
    ("TRADE_FEISHU_ENABLED", "yes"), ("TRADE_MODEL_MAX_TOKENS", "127"),
    ("TRADE_MODEL_MAX_TOKENS", "16385"), ("TRADE_MEDIA_MAX_IMAGES", "0"),
    ("TRADE_MEDIA_MAX_IMAGES", "9"), ("TRADE_MEDIA_MAX_BYTES", "10485761"),
    ("TRADE_MEDIA_MAX_PIXELS", "40000001"),
])
def test_component_configuration_rejects_invalid_budgets(variable, value):
    with pytest.raises(ValueError):
        Settings.from_env({variable: value})


def test_unconfigured_components_preserve_identity_gate_and_queue_only(workspace):
    client, _, credentials = workspace
    settings = replace(client.application.extensions["settings"], batch_seconds=0)
    application = create_app(settings)
    application.config.update(TESTING=True)
    client = application.test_client()
    service = application.extensions["trade_service"]
    assert client.post("/api/events", json=event(), headers=token(credentials, "api")).status_code == 202
    result = client.post("/internal/run", json={}, headers=token(credentials, "internal"))
    assert result.status_code == 200 and result.json["outcome"] == "done"
    assert service.store.list("batch")[0]["state"] == "blocked"
    assert service.store.list("demand") == []
    actions = [action for action in service.store.actions() if action["kind"] == "notification"]
    assert len(actions) == 1 and actions[0]["state"] == "queued" and actions[0]["attempts"] == 0
    assert application.extensions["notifications"].notifier.ready is False
    assert client.post("/internal/run", json={}, headers=token(credentials, "internal")).status_code == 200
    assert len([action for action in service.store.actions() if action["kind"] == "notification"]) == 1


def test_notification_queuing_failure_does_not_replace_durable_business_receipt(business_sources, caplog):
    client, service, credentials = business_sources
    calls = []

    class UnavailableNotifications:
        def flush(self, limit=50):
            calls.append(limit)
            raise RuntimeError("synthetic notification failure")

    application = create_app(client.application.extensions["settings"], service=service,
                             notifications=UnavailableNotifications())
    application.config.update(TESTING=True)
    client = application.test_client()
    synthetic = {**event(), "type": "catalog.changed"}
    assert client.post("/api/events", json=synthetic, headers=token(credentials, "catalog")).status_code == 202
    response = client.post("/internal/run", json={}, headers=token(credentials, "internal"))
    assert response.status_code == 200 and response.json["outcome"] == "done"
    assert service.store.list("batch")[0]["state"] == "processed"
    assert calls == [0]
    assert "persisted issues retained" in caplog.text
    assert "synthetic notification failure" not in caplog.text
