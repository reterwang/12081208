"""Service credentials must not become operator authority or leak across scopes."""
import json
import sqlite3
from dataclasses import replace

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable, JsonEndpoint, MissingTradeBackend, validate_snapshot
from middle_platform.recognition import CloudCustomerService, ControlledRecognizer, TradeRecognizer, validate_intents
from middle_platform.server import create_app
from middle_platform.store import TradeStore
from middle_platform.wecom_purchase_followup import VERIFY_PATH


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


def test_purchase_followup_guard_is_closed_without_a_bound_adapter(workspace):
    client, service, credentials = workspace
    before = service.store.evidence()
    for headers in ({}, token(credentials, "api"), token(credentials, "internal"), login(client, credentials)):
        response = client.post(VERIFY_PATH, headers=headers, json={})
        assert response.status_code == 403
        assert response.json == {"allowed": False, "reason": "purchase_followup_unavailable"}
    assert service.store.evidence() == before


def test_purchase_followup_snapshot_never_accepts_a_write_or_inherited_transaction(workspace):
    _, service, _ = workspace
    store = service.store
    with store.purchase_followup_snapshot():
        assert store.get("demand", "guard-probe") is None
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            store.put("demand", "guard-probe", {"state": "active"})
    with store.transaction():
        with pytest.raises(RuntimeError, match="cannot inherit"):
            with store.purchase_followup_snapshot():
                pytest.fail("entered the guard inside a writable context")
    assert store.get("demand", "guard-probe") is None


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
    })
    assert configured.media_max_images == 2 and configured.model_max_tokens == 4096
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


def test_notification_queuing_failure_does_not_replace_durable_business_receipt(workspace, caplog):
    client, service, credentials = workspace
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
    assert client.post("/api/events", json=synthetic, headers=token(credentials, "api")).status_code == 202
    response = client.post("/internal/run", json={}, headers=token(credentials, "internal"))
    assert response.status_code == 200 and response.json["outcome"] == "done"
    assert service.store.list("batch")[0]["state"] == "processed"
    assert calls == [0]
    assert "persisted issues retained" in caplog.text
    assert "synthetic notification failure" not in caplog.text
