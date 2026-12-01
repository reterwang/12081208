"""Offline component checks for the isolated runtime; these are not real-model E2E runs."""
import base64
import io
import json
import time
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, urlsplit

import pytest
from PIL import Image

from middle_platform.config import Settings
from middle_platform.server import create_app


MODEL_GATEWAY = "https://model.example.invalid/v1"


class FakeHub:
    def __init__(self):
        self.wakeups = []
        self.inspections = []

    def why(self, identifier):
        self.inspections.append(identifier)
        return [{"run_id": identifier, "kind": "offline_fake_hub"}]

    def run(self, rule, *, reason="", subject=""):
        result = {"run_id": len(self.wakeups) + 1, "rule": rule, "reason": reason, "subject": subject}
        self.wakeups.append(result)
        return result

    def state(self):
        return {"runs": []}


class FakeModelTransport:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    @staticmethod
    def response(function="finish", arguments=None, **choice_fields):
        arguments = arguments if arguments is not None else {"intents": [{"intent": "buy", "quantity": 5,
                     "filters": {"model": "iPhone 15 Pro", "condition": "靓机", "price_max": 3000}}]}
        return {"model": "PROVIDER_MODEL_ECHO_NOT_FOR_TRACE", "usage": {"prompt_tokens": 80, "completion_tokens": 20,
                "total_tokens": 100, "private_field": "PROVIDER_PRIVATE_USAGE_NOT_FOR_TRACE"},
                "choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant",
                    "content": "RAW_MODEL_BODY_NOT_FOR_TRACE", "reasoning_content": "PRIVATE_REASONING_NOT_FOR_TRACE",
                    "tool_calls": [{"id": "offline-tool-01", "type": "function", "function": {
                        "name": function, "arguments": json.dumps(arguments, ensure_ascii=False)}}]}, **choice_fields}]}

    def __call__(self, method, path, body, token):
        assert method == "POST" and path == "/chat/completions"
        self.calls.append({"model": body["model"], "body": body})
        return self.responses.pop(0) if self.responses else self.response()


@pytest.fixture(autouse=True)
def prohibit_network(monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("sandbox runtime component tests must not use the network")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)


@pytest.fixture
def runtime_app(tmp_path):
    credentials = {"api": "synthetic-source-" + "S" * 40, "internal": "synthetic-internal-" + "I" * 40,
                   "operator": "synthetic-operator-" + "O" * 40, "model": "MODEL_KEY_NOT_FOR_TRACE_" + "M" * 40}
    paths = {}
    for name, secret in credentials.items():
        path = tmp_path / (name + ".key")
        path.write_text(secret, encoding="utf-8")
        paths[name] = str(path)
    settings = Settings(scope="e2e-local", data_dir=str(tmp_path / "runtime"), sandbox_enabled=True,
                        background_enabled=False, api_key_file=paths["api"], internal_key_file=paths["internal"],
                        operator_key_file=paths["operator"], model_key_file=paths["model"],
                        model_url=MODEL_GATEWAY, sandbox_model_allowed_url=MODEL_GATEWAY, model_name="deepseek-v4-flash",
                        vision_model_name="deepseek-v4-flash-vision-exp", sandbox_model_max_requests=6)
    hub = FakeHub()
    application = create_app(settings, autoloop=hub)
    client = application.test_client()
    login = client.post("/api/session", json={"username": settings.operator_id, "password": credentials["operator"]})
    assert login.status_code == 200
    return {"application": application, "client": client, "runtime": application.extensions["sandbox"], "settings": settings,
            "credentials": credentials, "csrf": {"X-CSRF-Token": login.json["csrf"]}, "hub": hub}


def attach_model(runtime, transport=None):
    transport = transport or FakeModelTransport()
    runtime.active["service"].recognizer.inner.controlled.endpoint.endpoint.transport = transport
    return transport


def input_message(context, **changes):
    payload = {"event_id": "offline-input-01", "sender": "M01", "conversation": "G01", "text": "求购15 Pro靓机，3000元内，5台", **changes}
    return context["client"].post("/api/sandbox/messages", headers=context["csrf"], json=payload)


def run_ready(context, *, run_id="101"):
    runtime = context["runtime"]
    runtime.clock.advance(31)
    return context["client"].post("/internal/run", headers={"Authorization": "Bearer " + context["credentials"]["internal"]},
                                  json={"_rule": "trade-events", "_run_id": run_id, "events": []})


def source_event(context, **changes):
    return {"event_id": "source-input-01", "scope": context["runtime"].store.scope, "type": "wechat.message",
            "sender_id": "M01", "conversation_id": "G01", "group_id": "G01", "direction": "in",
            "content": {"text": "求购15 Pro靓机，3000元以内", "media": []}, **changes}


def test_disabled_mode_registers_no_sandbox_routes(runtime_app):
    settings = replace(runtime_app["settings"], sandbox_enabled=False, scope="offline-normal", data_dir=str(Path(runtime_app["settings"].data_dir) / "normal"))
    application = create_app(settings)
    client = application.test_client()
    assert "sandbox" not in application.extensions
    for path in ("/sandbox", "/sandbox-assets/sandbox.js", "/sandbox-assets/sandbox-links.js", "/sandbox-assets/sandbox-goods.js",
                 "/api/sandbox/state", "/api/sandbox/evidence", "/api/sandbox/product-links",
                 "/sandbox/goods/e2e-missing/P-A", "/api/sandbox/goods/e2e-missing/P-A"):
        assert client.get(path).status_code == 404
    assert client.post("/api/sandbox/reset", json={}).status_code == 404
    assert "outbox_stop" not in application.extensions and "notification_stop" not in application.extensions


def test_operator_session_csrf_and_internal_role_are_separate(runtime_app):
    application, client = runtime_app["application"], runtime_app["client"]
    anonymous = application.test_client()
    assert anonymous.get("/api/sandbox/state").status_code == 401
    assert anonymous.post("/api/sandbox/reset", json={}).status_code == 401
    assert client.get("/api/sandbox/state").status_code == 200
    assert client.post("/api/sandbox/clock", json={"advance": 1}).status_code == 403
    assert client.post("/api/sandbox/clock", headers={"X-CSRF-Token": "wrong"}, json={"advance": 1}).status_code == 403
    assert client.post("/api/sandbox/clock", headers=runtime_app["csrf"], json={"advance": 1}).status_code == 200
    assert client.post("/internal/run", headers={"Authorization": "Bearer " + runtime_app["credentials"]["api"]}, json={}).status_code == 401
    assert client.post("/internal/run", headers=runtime_app["csrf"], json={}).status_code == 401


def link_goods(runtime):
    products = [{"id": "P-A", "stock_id": "ST-A", "seller_id": "M03", "group_id": "G01", "model": "15 Pro",
                 "condition": "靓机", "price": 2800, "quantity": 2, "status": "available", "version": 1},
                {"id": "P-B", "stock_id": "ST-B", "seller_id": "M04", "group_id": "G02", "model": "16 Pro",
                 "condition": "靓机", "price": 2900, "quantity": 3, "status": "available", "version": 1}]
    runtime.active["state"].mutate({"products": products})
    return products


def test_product_links_and_pages_are_authenticated_read_only_and_same_run(runtime_app):
    runtime, client = runtime_app["runtime"], runtime_app["client"]
    products = link_goods(runtime)
    state_before = runtime.active["state"].snapshot()
    trace_before = runtime.evidence.rows(runtime.run_id)
    response = client.get("/api/sandbox/product-links?product_ids=P-A,P-B&viewer=M01")
    assert response.status_code == 200
    assert response.json["reference"] == f"http://127.0.0.1:19460/sandbox/goods/{runtime.store.scope}/P-A,P-B"
    assert response.json["products"] == products and response.json["product_ids"] == ["P-A", "P-B"]
    assert response.json["permission_checked"] is True and response.json["synthetic"] is True
    assert runtime.active["service"].settings.publication_links_required is True
    path = urlsplit(response.json["reference"]).path
    api_path = "/api" + path
    anonymous = runtime_app["application"].test_client()
    for route in (path, api_path, "/api/sandbox/product-links?product_ids=P-A"):
        assert anonymous.get(route).status_code == 401
    page = client.get(path)
    assert page.status_code == 200 and page.mimetype == "text/html"
    assert b"sandbox-goods.js" in page.data and b"ST-A" not in page.data
    assert client.get(api_path).json["products"] == products
    assert client.post(api_path).status_code == 405
    assert runtime.active["state"].snapshot() == state_before
    assert runtime.evidence.rows(runtime.run_id) == trace_before
    assert runtime.evidence.count() == 0 and runtime.store.list("batch") == []


@pytest.mark.parametrize("permissions", [{"M01": []}, {"M03": []}])
def test_goods_page_and_api_recheck_current_permissions_without_partial_goods(runtime_app, permissions):
    runtime, client = runtime_app["runtime"], runtime_app["client"]
    link_goods(runtime)
    reference = client.get("/api/sandbox/product-links?product_ids=P-A,P-B&viewer=M01").json["reference"]
    path = urlsplit(reference).path
    assert client.get(path).status_code == 200
    runtime.active["state"].mutate({"permissions": permissions})
    for route in (path, "/api" + path, "/api/sandbox/product-links?product_ids=P-A,P-B&viewer=M01"):
        response = client.get(route)
        assert response.status_code == 403
        assert set(response.json) == {"error"} and "products" not in response.json
        assert "ST-A" not in response.text and "ST-B" not in response.text


def test_goods_viewer_and_inventory_are_current_and_old_run_is_denied(runtime_app):
    runtime, client = runtime_app["runtime"], runtime_app["client"]
    products = link_goods(runtime)
    path = urlsplit(client.get("/api/sandbox/product-links?product_ids=P-A&viewer=M03").json["reference"]).path
    assert client.get(path + "?viewer=M03").status_code == 200
    assert client.get("/api" + path + "?viewer=M05").status_code == 403
    assert client.get("/api" + path + "?viewer=unknown").status_code == 403
    runtime.active["state"].mutate({"products": {"upsert": [{"id": "P-A", "price": 2700, "quantity": 1}]}})
    current = client.get("/api" + path + "?viewer=M03")
    assert current.json["products"][0]["price"] == 2700 and current.json["products"][0]["quantity"] == 1
    runtime.active["state"].mutate({"products": {"upsert": [{"id": "P-A", "status": "sold"}]}})
    assert client.get(path).status_code == 400 and client.get("/api" + path).status_code == 400
    runtime.reset("goods-next-run", {"products": products})
    assert client.get(path).status_code == 403 and client.get("/api" + path).status_code == 403


@pytest.mark.parametrize("identifiers", ["P-A,P-A", "P-A,", "P-A%2FP-B", "P-A%5CP-B", "P-A%3FP-B", "P-A%23P-B", "P-A%252F", "missing"])
def test_malformed_or_unavailable_goods_paths_do_not_expose_catalog(runtime_app, identifiers):
    runtime, client = runtime_app["runtime"], runtime_app["client"]
    link_goods(runtime)
    path = f"/sandbox/goods/{runtime.store.scope}/{identifiers}"
    for route in (path, "/api" + path):
        response = client.get(route)
        assert response.status_code == 400
        assert set(response.json) == {"error"} and "ST-A" not in response.text


def test_goods_html_never_embeds_raw_product_or_identifier_content(runtime_app):
    runtime, client = runtime_app["runtime"], runtime_app["client"]
    products = link_goods(runtime)
    products[0]["id"] = '<img@onerror="unsafe">'
    runtime.active["state"].mutate({"products": products})
    response = client.get("/api/sandbox/product-links", query_string={"product_ids": products[0]["id"], "viewer": "M03"})
    assert response.status_code == 200
    assert quote(products[0]["id"], safe="") in response.json["reference"]
    page = client.get(urlsplit(response.json["reference"]).path + "?viewer=M03")
    assert page.status_code == 200 and "<img" not in page.text
    assert "unsafe" not in page.text and "<script>" not in page.text
    assert "script-src 'self'" in page.headers["Content-Security-Policy"]


def test_reference_tool_and_source_arguments_are_retained_in_safe_trace(runtime_app):
    runtime = runtime_app["runtime"]
    link_goods(runtime)
    reference = runtime.active["state"].backend.product_link(["P-A"], "M03")
    arguments = {"reference": reference, "source_links": [reference], "source_message_ids": ["seller-input-01"],
                 "private_key": "UNLISTED_SECRET_NOT_FOR_TRACE"}
    attach_model(runtime, FakeModelTransport([FakeModelTransport.response("resolve_product_reference", arguments)]))
    endpoint = runtime.active["service"].recognizer.inner.controlled.endpoint
    endpoint.request("POST", "/chat/completions", {"model": "deepseek-v4-flash", "messages": [
        {"role": "tool", "tool_call_id": "offline-reference-01", "content": json.dumps({"result": {
            "reference": reference, "products": [{"id": "P-A"}], "permission_checked": True,
            "quantity_reliable": True, "source_links": [reference], "source_message_ids": ["seller-input-01"]}})}]})
    trace = runtime.evidence.rows(runtime.run_id)
    tool = next(row for row in trace if row["kind"] == "tool")
    result = next(row for row in trace if row["kind"] == "tool_result")
    assert tool["name"] == "resolve_product_reference"
    for field in ("reference", "source_links", "source_message_ids"):
        assert tool["arguments"][field] == arguments[field] and result["summary"][field] == arguments[field]
    assert "UNLISTED_SECRET_NOT_FOR_TRACE" not in json.dumps(trace)


def test_reset_isolates_scope_database_and_preserves_old_evidence(runtime_app):
    runtime = runtime_app["runtime"]
    old_run, old_scope, old_directory = runtime.run_id, runtime.store.scope, runtime.active["directory"]
    assert input_message(runtime_app).status_code == 202
    old_batch_ids = [batch["id"] for batch in runtime.store.list("batch")]
    response = runtime_app["client"].post("/api/sandbox/reset", headers=runtime_app["csrf"], json={"run_id": "offline-second", "fixture": {}})
    assert response.status_code == 200
    assert runtime.run_id == "offline-second" and runtime.store.scope != old_scope
    assert runtime.active["directory"] != old_directory and runtime.active["directory"].is_relative_to(runtime.directory)
    assert runtime.store.list("batch") == []
    assert old_directory.joinpath("trade.sqlite3").is_file()
    assert old_batch_ids and any(row["kind"] == "input" for row in runtime.evidence.rows(old_run))
    assert runtime_app["client"].post("/api/sandbox/reset", headers=runtime_app["csrf"], json={"run_id": old_run}).status_code == 409


@pytest.mark.parametrize("identifier", ["../escape", "nested/run", "nested\\run", ".", "..", "trailing.", "CON", "nul.txt", "COM1"])
def test_reset_rejects_unsafe_directory_names_without_changing_active_run(runtime_app, identifier):
    runtime = runtime_app["runtime"]
    before = runtime.run_id
    response = runtime_app["client"].post("/api/sandbox/reset", headers=runtime_app["csrf"], json={"run_id": identifier})
    assert response.status_code == 400
    assert runtime.run_id == before


def test_failed_fixture_reset_keeps_current_metadata_and_active_store(runtime_app):
    runtime = runtime_app["runtime"]
    before_run, before_scope = runtime.run_id, runtime.store.scope
    metadata = (runtime.directory / "current.json").read_text(encoding="utf-8")
    response = runtime_app["client"].post("/api/sandbox/reset", headers=runtime_app["csrf"],
                                          json={"run_id": "invalid-fixture", "fixture": {"permissions": {"M01": ["G03"]}}})
    assert response.status_code == 400
    assert runtime.run_id == before_run and runtime.store.scope == before_scope
    assert (runtime.directory / "current.json").read_text(encoding="utf-8") == metadata


def test_business_clock_is_shared_and_persistent_across_runtime_restart(runtime_app):
    runtime = runtime_app["runtime"]
    assert runtime.active["service"].clock is runtime.clock
    assert runtime.active["service"].store.clock is runtime.clock
    assert runtime.active["state"].clock is runtime.clock
    before = runtime.clock()
    response = runtime_app["client"].post("/api/sandbox/clock", headers=runtime_app["csrf"], json={"advance": 1800})
    assert response.status_code == 200 and response.json["business_time"] >= before + 1800
    assert input_message(runtime_app).status_code == 202
    batch = runtime.store.list("batch")[0]
    assert batch["created_at"] >= before + 1800 and batch["quiet_at"] >= before + 1830
    reopened_app = create_app(runtime_app["settings"], autoloop=FakeHub())
    reopened = reopened_app.extensions["sandbox"]
    assert reopened.run_id == runtime.run_id and reopened.store.scope == runtime.store.scope
    assert reopened.clock() >= response.json["business_time"]
    assert reopened.clock() - runtime.clock() < 2
    assert reopened.store.list("batch")[0]["id"] == batch["id"]


def test_freeze_and_resume_clock_survive_restart_without_real_wait(runtime_app, monkeypatch):
    runtime = runtime_app["runtime"]
    response = runtime_app["client"].post("/api/sandbox/clock", headers=runtime_app["csrf"], json={"freeze": True})
    assert response.status_code == 200
    frozen = runtime.clock()
    actual = time.time()
    monkeypatch.setattr("middle_platform.sandbox_runtime.time.time", lambda: actual + 120)
    assert runtime.clock() == frozen and runtime.snapshot()["clock_frozen"]
    reopened = create_app(runtime_app["settings"], autoloop=FakeHub()).extensions["sandbox"]
    assert reopened.clock() == frozen and reopened.snapshot()["clock_frozen"]
    response = runtime_app["client"].post("/api/sandbox/clock", headers=runtime_app["csrf"], json={"freeze": False})
    assert response.status_code == 200 and not runtime.snapshot()["clock_frozen"]
    monkeypatch.setattr("middle_platform.sandbox_runtime.time.time", lambda: actual + 180)
    assert runtime.clock() >= frozen + 60


def test_source_scope_requires_current_run_and_internal_execution_remains_authorized(runtime_app):
    transport = attach_model(runtime_app["runtime"])
    authorization = {"Authorization": "Bearer " + runtime_app["credentials"]["api"]}
    client = runtime_app["client"]
    assert client.post("/api/events", headers=authorization, json=source_event(runtime_app, scope="outside")).status_code == 403
    assert client.post("/api/events", json=source_event(runtime_app)).status_code == 401
    assert runtime_app["runtime"].store.list("batch") == [] and transport.calls == []
    assert client.post("/api/events", headers=authorization, json=source_event(runtime_app)).status_code == 202
    result = run_ready(runtime_app)
    assert result.status_code == 200
    assert len(transport.calls) == 1
    assert runtime_app["runtime"].store.list("batch")[0]["state"] == "processed"
    assert runtime_app["hub"].inspections == [101]


@pytest.mark.parametrize("changes", [{"conversation_id": "DM/M02", "group_id": ""},
                                      {"conversation_id": "G02", "group_id": "G01"},
                                      {"conversation_id": "G03", "group_id": "G03"}])
def test_source_input_cannot_bypass_synthetic_conversation_ownership(runtime_app, changes):
    transport = attach_model(runtime_app["runtime"])
    response = runtime_app["client"].post("/api/events", headers={"Authorization": "Bearer " + runtime_app["credentials"]["api"]},
                                         json=source_event(runtime_app, **changes))
    assert response.status_code == 403
    assert runtime_app["runtime"].store.list("batch") == [] and transport.calls == []


def test_private_input_accepts_matching_alias_and_rejects_other_owner(runtime_app):
    assert input_message(runtime_app, sender="M01", conversation="DM/M02").status_code == 403
    assert input_message(runtime_app, sender="wx-M01", conversation="DM/M01").status_code == 202
    batch = runtime_app["runtime"].store.list("batch")[0]
    assert batch["sender_id"] == "wx-M01" and batch["group_id"] == "" and batch["conversation_id"] == "DM/M01"


@pytest.mark.parametrize("sender", [{"merchant": "M01"}, ["M01"]])
def test_malformed_source_sender_is_rejected_without_an_internal_error(runtime_app, sender):
    response = runtime_app["client"].post("/api/events", headers={"Authorization": "Bearer " + runtime_app["credentials"]["api"]},
                                         json=source_event(runtime_app, sender_id=sender))
    assert response.status_code == 400
    assert runtime_app["runtime"].store.list("batch") == []


@pytest.mark.parametrize("channel", ["operator", "source", "proxy"])
@pytest.mark.parametrize("media", [
    None,
    {"type": "image"},
    ["data:image/png;base64,MEDIA_PAYLOAD_NOT_FOR_TRACE"],
    [{"type": "image", "mime_type": "image/png", "reference": "data:image/png;base64,MEDIA_PAYLOAD_NOT_FOR_TRACE"}],
    [{"type": "image", "mime_type": "image/png", "reference": "C:/private/MEDIA_PAYLOAD_NOT_FOR_TRACE.png"}],
    [{"type": "image", "mime_type": "image/png", "reference": "https://media.invalid/MEDIA_PAYLOAD_NOT_FOR_TRACE"}],
    [{"type": "image", "mime_type": "image/png", "reference": "sha256:" + "a" * 64,
      "api_key": "MEDIA_SECRET_NOT_FOR_TRACE"}],
    [{"type": "image", "mime_type": {"private": "MEDIA_SECRET_NOT_FOR_TRACE"}, "reference": "sha256:" + "a" * 64}],
    [{"type": "image", "mime_type": "image/gif", "reference": "sha256:" + "a" * 64}],
    [{"type": "file", "mime_type": "image/png", "reference": "sha256:" + "a" * 64}],
    [{"type": "image", "mime_type": "image/png"}],
])
def test_invalid_media_is_rejected_before_proxy_storage_or_trace(runtime_app, channel, media):
    class SyntheticProxy:
        def __init__(self):
            self.calls = []

        def request(self, method, path, body):
            self.calls.append((method, path, body))
            return {"accepted": True}

    runtime = runtime_app["runtime"]
    proxy = SyntheticProxy()
    if channel == "proxy":
        runtime.source_endpoint = proxy
    if channel == "source":
        response = runtime_app["client"].post("/api/events",
            headers={"Authorization": "Bearer " + runtime_app["credentials"]["api"]},
            json=source_event(runtime_app, content={"text": "求购15 Pro", "media": media}))
        event_id = "source-input-01"
    else:
        response = input_message(runtime_app, media=media)
        event_id = "offline-input-01"
    assert response.status_code == 400
    assert proxy.calls == [] and runtime.evidence.count() == 0
    assert runtime.store.event_record(event_id) is None and runtime.store.list("batch") == []
    snapshot = runtime.snapshot()
    assert not any(row["kind"] in {"input", "source_input"} for row in snapshot["trace"])
    assert "MEDIA_PAYLOAD_NOT_FOR_TRACE" not in json.dumps(snapshot)
    assert "MEDIA_SECRET_NOT_FOR_TRACE" not in json.dumps(snapshot)


def test_trace_records_allowlisted_tools_usage_and_ids_without_raw_model_or_image(runtime_app):
    runtime = runtime_app["runtime"]
    first = FakeModelTransport.response("query_goods", {"filters": {"model": "iPhone 15 Pro"}})
    transport = attach_model(runtime, FakeModelTransport([first, FakeModelTransport.response()]))
    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "green").save(image_buffer, format="PNG")
    raw = image_buffer.getvalue()
    descriptor = runtime.media(uploaded=io.BytesIO(raw))
    assert input_message(runtime_app, media=[descriptor]).status_code == 202
    assert run_ready(runtime_app).status_code == 200
    trace = runtime.snapshot()["trace"]
    serialized = json.dumps(trace)
    assert len(transport.calls) == 2 and runtime.evidence.count() == 2
    assert all(call["model"] == "deepseek-v4-flash-vision-exp" for call in transport.calls)
    assert {row["kind"] for row in trace} >= {"input", "tool", "tool_result", "model_request", "recognition", "hub_run"}
    requests = [row for row in trace if row["kind"] == "model_request"]
    assert all(row["usage"] == {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100} for row in requests)
    assert all(row["batch_id"] and row["hub_run_id"] == "101" for row in requests)
    assert all(row["tool_call_id"] == "offline-tool-01" for row in trace if row["kind"] in {"tool", "tool_result"})
    for excluded in (*runtime_app["credentials"].values(), "RAW_MODEL_BODY_NOT_FOR_TRACE", "PRIVATE_REASONING_NOT_FOR_TRACE",
                     "PROVIDER_PRIVATE_USAGE_NOT_FOR_TRACE", "PROVIDER_MODEL_ECHO_NOT_FOR_TRACE", "data:image/png;base64,",
                     base64.b64encode(raw).decode("ascii")):
        assert excluded not in serialized


@pytest.mark.parametrize("call_id", [None, {"private": "TOOL_ID_NOT_FOR_TRACE"},
                                      "call/TOOL_ID_NOT_FOR_TRACE", "call-" + "TOOL_ID_NOT_FOR_TRACE" * 20,
                                      "data:image/png;base64,TOOL_ID_NOT_FOR_TRACE"])
def test_unsafe_provider_tool_ids_are_fixed_markers_in_tool_and_result_traces(runtime_app, call_id):
    runtime = runtime_app["runtime"]
    first = FakeModelTransport.response("query_goods", {"filters": {"model": "iPhone 15 Pro"}})
    first["choices"][0]["message"]["tool_calls"][0]["id"] = call_id
    attach_model(runtime, FakeModelTransport([first, FakeModelTransport.response()]))
    assert input_message(runtime_app).status_code == 202
    assert run_ready(runtime_app).status_code == 200
    trace = runtime.snapshot()["trace"]
    assert "TOOL_ID_NOT_FOR_TRACE" not in json.dumps(trace)
    identifiers = [row["tool_call_id"] for row in trace if row["kind"] in {"tool", "tool_result"}]
    assert "invalid" in identifiers and set(identifiers) <= {"invalid", "offline-tool-01"}
    if isinstance(call_id, str):
        assert any(row["kind"] == "tool_result" and row["tool_call_id"] == "invalid" for row in trace)


@pytest.mark.parametrize("finish_reason", ["PROVIDER_SECRET_UNEXPECTED_FINISH", {"private": "PROVIDER_SECRET_UNEXPECTED_FINISH"}])
def test_unexpected_model_metadata_is_replaced_by_fixed_markers(runtime_app, finish_reason):
    runtime = runtime_app["runtime"]
    attach_model(runtime, FakeModelTransport([FakeModelTransport.response(finish_reason=finish_reason)]))
    assert input_message(runtime_app).status_code == 202
    assert run_ready(runtime_app).status_code == 200
    assert "PROVIDER_SECRET_UNEXPECTED_FINISH" not in json.dumps(runtime.snapshot()["trace"])
    requests = [row for row in runtime.snapshot()["trace"] if row["kind"] == "model_request"]
    assert requests[0]["finish_reason"] == "invalid"


@pytest.mark.parametrize("response", [{"choices": [None]}, {"choices": [{"message": "malformed"}]},
                                      {"choices": [{"message": {"tool_calls": [None]}}]},
                                      {"usage": "malformed", "choices": []}])
def test_malformed_model_envelopes_block_batch_without_internal_error(runtime_app, response):
    runtime = runtime_app["runtime"]
    attach_model(runtime, FakeModelTransport([response]))
    assert input_message(runtime_app).status_code == 202
    assert run_ready(runtime_app).status_code == 200
    assert runtime.store.list("batch")[0]["state"] == "blocked"
    assert runtime.store.list("demand") == []


def test_model_budget_is_global_across_reset_and_restart(runtime_app):
    settings = replace(runtime_app["settings"], sandbox_model_max_requests=1)
    application = create_app(settings, autoloop=FakeHub())
    runtime = application.extensions["sandbox"]
    context = {**runtime_app, "application": application, "client": application.test_client(), "runtime": runtime}
    login = context["client"].post("/api/session", json={"username": settings.operator_id, "password": context["credentials"]["operator"]})
    context["csrf"] = {"X-CSRF-Token": login.json["csrf"]}
    first = attach_model(runtime)
    assert input_message(context).status_code == 202 and run_ready(context).status_code == 200
    assert runtime.evidence.count() == 1 and len(first.calls) == 1
    runtime.reset("budget-second", {})
    second = attach_model(runtime)
    assert input_message(context).status_code == 202 and run_ready(context).status_code == 200
    assert runtime.evidence.count() == 1 and second.calls == []
    assert runtime.store.list("batch")[0]["state"] == "blocked" and runtime.store.list("demand") == []
    reopened = create_app(settings, autoloop=FakeHub()).extensions["sandbox"]
    assert reopened.evidence.count() == 1
    assert reopened.snapshot()["model_requests"] == reopened.snapshot()["model_request_budget"] == 1


@pytest.mark.parametrize("recipe", ["broken", "hash_mismatch", "cross_scope", "wrong_mime", "over_bytes", "over_pixels", "multiframe"])
def test_media_gate_rejects_bad_evidence_before_any_model_request(runtime_app, recipe):
    runtime = runtime_app["runtime"]
    transport = attach_model(runtime)
    descriptor = runtime.media(recipe)
    assert input_message(runtime_app, media=[descriptor]).status_code == 202
    assert run_ready(runtime_app).status_code == 200
    assert runtime.store.list("batch")[0]["state"] == "blocked"
    assert transport.calls == [] and runtime.evidence.count() == 0
    assert not any(row["kind"] == "model_request" for row in runtime.snapshot()["trace"])


def test_image_batch_limit_prevents_model_calls(runtime_app):
    runtime = runtime_app["runtime"]
    transport = attach_model(runtime)
    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(image_buffer, format="PNG")
    descriptor = runtime.media(uploaded=io.BytesIO(image_buffer.getvalue()))
    assert input_message(runtime_app, media=[descriptor] * 5).status_code == 202
    assert run_ready(runtime_app).status_code == 200
    assert transport.calls == [] and runtime.evidence.count() == 0
    assert runtime.store.list("batch")[0]["state"] == "blocked"


def test_broken_upload_is_a_client_error_and_never_calls_model(runtime_app):
    transport = attach_model(runtime_app["runtime"])
    response = runtime_app["client"].post("/api/sandbox/media-upload", headers=runtime_app["csrf"],
                                         data={"file": (io.BytesIO(b"synthetic broken image"), "broken.png")},
                                         content_type="multipart/form-data")
    assert response.status_code == 400
    assert transport.calls == [] and runtime_app["runtime"].evidence.count() == 0


@pytest.mark.parametrize("status", [400, 403, 409])
def test_source_proxy_preserves_authorization_and_identity_conflict_status(runtime_app, monkeypatch, status):
    class RefusingOpener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, status, "synthetic rejection", {}, io.BytesIO(b'{"error":"rejected"}'))

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: RefusingOpener())
    settings = replace(runtime_app["settings"], sandbox_source_url="http://127.0.0.1:8000")
    application = create_app(settings, autoloop=FakeHub())
    runtime = application.extensions["sandbox"]
    client = application.test_client()
    login = client.post("/api/session", json={"username": settings.operator_id, "password": runtime_app["credentials"]["operator"]})
    context = {**runtime_app, "runtime": runtime, "client": client, "csrf": {"X-CSRF-Token": login.json["csrf"]}}
    response = input_message(context)
    assert response.status_code == status
    assert runtime.store.list("batch") == []


def test_manual_wakeup_is_labeled_and_does_not_claim_a_natural_timer(runtime_app):
    response = runtime_app["client"].post("/api/sandbox/wakeup", headers=runtime_app["csrf"], json={})
    assert response.status_code == 200
    assert runtime_app["hub"].wakeups[0]["reason"] == "manual_test_wakeup"
    trace = runtime_app["runtime"].snapshot()["trace"]
    assert any(row["kind"] == "manual_test_wakeup" for row in trace)
    assert not any(row["kind"] == "hub_run" for row in trace)


def test_sandbox_configuration_rejects_real_platform_exits(runtime_app):
    for changes in ({"scope": "pilot"}, {"platform_url": "https://platform.invalid"}, {"messenger_url": "https://messenger.invalid"},
                    {"customer_service_url": "https://customer.invalid"}, {"feishu_enabled": True}):
        with pytest.raises(ValueError):
            replace(runtime_app["settings"], **changes)


@pytest.mark.parametrize("endpoint,allowed", [(MODEL_GATEWAY, ""), (MODEL_GATEWAY, "https://other.example.invalid/v1"),
                                             ("http://127.0.0.1:8123", "http://127.0.0.1:8123")])
def test_sandbox_model_destination_must_be_explicit_and_exact(runtime_app, tmp_path, endpoint, allowed):
    directory = tmp_path / "rejected-runtime"
    settings = replace(runtime_app["settings"], data_dir=str(directory), model_url=endpoint, sandbox_model_allowed_url=allowed)
    with pytest.raises(ValueError, match="explicitly allowed HTTPS"):
        create_app(settings)
    assert not directory.exists()
