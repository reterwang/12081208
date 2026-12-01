"""Offline checks for the isolated Q13 workbench launcher."""
import hashlib
import importlib.util
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from middle_platform.contracts import IntegrationUnavailable
from middle_platform.phone_catalog import DEFAULT_CATALOG_PATH
from middle_platform.recognition import CatalogPurchaseTradeRecognizer
from middle_platform.workbench_remote import WorkbenchRemoteRuntime, _RemoteStatus


LAUNCHER = Path(__file__).resolve().parents[1] / ".scratch/trade-group-automation/wecom_acceptance_workbench.py"
SPEC = importlib.util.spec_from_file_location("q13_acceptance_launcher", LAUNCHER)
launcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launcher)

START = 1_793_610_000
ACCOUNT = "fixture-receiver"
BINDING = "fixture-binding"
GROUP = "R:fixture-group"
INVENTORY_FILE = LAUNCHER.parent / "fixtures/on-shelf-inventory.json"
MODEL_URL = "https://model.example.invalid/v1"
MATE_QUERY = "华为 Mate X6 典藏版"
BUY = f"朋友们，手里有 {MATE_QUERY} 16+512 吗？收 1 台。"
REVIEW = f"想收 1 台 {MATE_QUERY} 16+512，电池得 95% 以上。"
CHAT = "大家今天盘点，不收货。"
MATE_FILTERS = {"brand": "华为", "model": MATE_QUERY, "memory": "16G", "capacity": "512G"}


@pytest.fixture
def local_acceptance(tmp_path, monkeypatch):
    def deny_network(*arguments, **keywords):
        pytest.fail("offline acceptance must never connect to a live service")

    monkeypatch.setattr(socket, "getaddrinfo", deny_network)
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    for key in (*launcher.IDENTITY_KEYS, launcher.START_KEY, launcher.PURCHASE_MODEL_KEY, *launcher.CREDENTIAL_KEYS.values()):
        monkeypatch.delenv(key, raising=False)
    params = dict(zip(launcher.IDENTITY_KEYS[:3], (BINDING, ACCOUNT, GROUP)))
    params[launcher.START_KEY] = START
    credentials = {role: f"{role}-" * 20 for role in launcher.CREDENTIAL_KEYS}
    for role, key in launcher.CREDENTIAL_KEYS.items():
        path = tmp_path / f"{role}.key"
        path.write_text(credentials[role], encoding="utf-8")
        params[key] = path.name
    params_path = tmp_path / "acceptance.json"
    params_path.write_text(json.dumps(params), encoding="utf-8")
    options = SimpleNamespace(**{
        **launcher.USER_CONFIG, "scope": "q13-persistent-fixture", "continuous": True,
        "data_dir": str(tmp_path / "continuous"), "params_file": str(params_path),
    })
    return options, credentials


def envelope(scope, message_id, sender, timestamp, text):
    identity = json.dumps((BINDING, ACCOUNT, GROUP, message_id), separators=(",", ":"))
    return {"scope": scope, "type": "wechat.message", "direction": "in", "group_id": GROUP,
            "conversation_id": GROUP, "binding_id": BINDING, "account_id": ACCOUNT, "sender_id": sender,
            "message_id": message_id, "event_id": "scrm:wecom:" + hashlib.sha256(identity.encode()).hexdigest(),
            "occurred_at": timestamp, "content": {"text": text, "media": []}}


def test_launcher_receives_multiple_senders_with_no_deadline_and_no_worker(local_acceptance, monkeypatch):
    options, credentials = local_acceptance
    data_dir = launcher.validate_options(options)
    private = launcher.load_private(options.params_file, continuous=True)
    launcher.prepare_directory(options, data_dir, private)
    assert not data_dir.exists()
    backend, frontend = launcher.build_apps(options, data_dir, private)
    api = backend.test_client()
    source = {"Authorization": "Bearer " + credentials["api"]}
    worker = {"Authorization": "Bearer " + credentials["internal"]}
    samples = [envelope(options.scope, "111", "buyer-one", START + 1, " 想收台 15 Pro 256G \n"),
               envelope(options.scope, "112", "buyer-two", START + 86401, "谢谢，今天先不收")]
    assert api.post("/api/events", json=samples[0], headers=worker).status_code == 401
    for sample in samples:
        response = api.post("/api/events", json=sample, headers=source)
        assert response.status_code == 202 and response.json["status"] == "accepted"
    assert api.post("/api/events", json=samples[0], headers=source).json["status"] == "duplicate"
    assert api.post("/api/events", json={**samples[0], "content": {"text": "改了原文", "media": []}},
                    headers=source).status_code == 409

    bad_values = [{"occurred_at": START}, {"sender_id": ACCOUNT}, {"sender_id": ""},
                  {"group_id": "R:another"}, {"conversation_id": "S:direct"}, {"direction": "out"},
                  {"binding_id": "another"}, {"account_id": "another"}, {"scope": "q13-another"}]
    for changes in bad_values:
        event = {**envelope(options.scope, "333", "buyer-three", START + 1, "普通消息"), **changes}
        assert api.post("/api/events", json=event, headers=source).status_code == 403
    for text in ("", "　\n", "a" * 65_537):
        event = envelope(options.scope, "333", "buyer-three", START + 1, text)
        assert api.post("/api/events", json=event, headers=source).status_code == 400
    assert api.post("/internal/run", json={}, headers=worker).status_code == 404
    assert api.post("/internal/recognize/purchase", json={}, headers=worker).status_code == 404
    service = backend.extensions["trade_service"]
    settled_at = max(batch["quiet_at"] for batch in service.store.list("batch")) + 1
    monkeypatch.setattr(service, "clock", lambda: settled_at)
    monkeypatch.setattr(service.store, "clock", lambda: settled_at)
    service.process_purchases(limit=5)
    assert frontend.test_client().post("/api/runs", json={}).status_code == 403
    assert api.get("/api/workbench/bridge/state").status_code == 401
    assert api.post("/api/session", json={"username": options.operator_id,
                                         "password": credentials["operator"]}).status_code == 200
    state = api.get("/api/workbench/bridge/state").json
    assert [item["text"] for item in state["messages"]] == [sample["content"]["text"] for sample in samples]
    assert [item["sender_id"] for item in state["messages"]] == [sample["sender_id"] for sample in samples]
    assert all(batch["state"] == "waiting" for batch in state["batches"])
    assert all("purchase_intake" not in batch for batch in state["batches"])
    assert not state["demands"] and not state["notification_delivery"]
    assert not state["readiness"]["sending_enabled"] and not state["readiness"]["background_enabled"]


def test_launcher_resumes_only_same_continuous_scope(local_acceptance):
    options, credentials = local_acceptance
    data_dir = launcher.validate_options(options)
    private = launcher.load_private(options.params_file, continuous=True)
    backend, _ = launcher.build_apps(options, data_dir, private)
    source = {"Authorization": "Bearer " + credentials["api"]}
    sample = envelope(options.scope, "111", "buyer-one", START + 1, "有人有 15 Pro 吗？")
    assert backend.test_client().post("/api/events", json=sample, headers=source).status_code == 202
    with pytest.raises(ValueError, match="为空"):
        launcher.validate_options(options)

    options.resume = True
    launcher.prepare_directory(options, launcher.validate_options(options), private)
    wrong_scope = SimpleNamespace(**{**vars(options), "scope": "q13-unrelated"})
    with pytest.raises(ValueError, match="相同作用域"):
        launcher.prepare_directory(wrong_scope, data_dir, private)
    with pytest.raises(ValueError, match="相同作用域"):
        launcher.prepare_directory(options, data_dir, (*private[:3], START + 1))
    resumed, _ = launcher.build_apps(options, data_dir, private)
    api = resumed.test_client()
    assert api.post("/api/events", json=sample, headers=source).json["status"] == "duplicate"
    assert api.post("/api/events", json=envelope(options.scope, "112", "buyer-two", START + 86401,
                                                 "测试期间的一条普通文本"), headers=source).json["status"] == "accepted"


def test_continuous_launch_rejects_single_sample_coordinates(local_acceptance, monkeypatch):
    options, _ = local_acceptance
    monkeypatch.setenv("Q13_WECOM_SENDER_ID", "fixture-sender")
    with pytest.raises(ValueError, match="不设置发送人"):
        launcher.load_private(options.params_file, continuous=True)
    monkeypatch.delenv("Q13_WECOM_SENDER_ID")
    monkeypatch.setenv(launcher.START_KEY, "0")
    with pytest.raises(ValueError, match="启用起点"):
        launcher.load_private(options.params_file, continuous=True)


def test_purchase_preview_requires_continuous_and_a_protected_model_file(local_acceptance):
    options, _ = local_acceptance
    options.recognize_purchases = True
    with pytest.raises(ValueError, match=launcher.PURCHASE_MODEL_KEY):
        launcher.load_private(options.params_file, continuous=True, recognize_purchases=True)
    options.continuous = False
    with pytest.raises(ValueError, match="--continuous"):
        launcher.validate_options(options)


def test_purchase_preview_requires_explicit_model_and_catalog(local_acceptance):
    options, _ = local_acceptance
    options.recognize_purchases = True
    options.purchase_model_name = "fixture-model"
    with pytest.raises(ValueError, match="HTTPS"):
        launcher.validate_options(options)
    options.purchase_model_url = MODEL_URL
    with pytest.raises(ValueError, match="机型目录"):
        launcher.validate_options(options)
    options.phone_catalog_file = str(DEFAULT_CATALOG_PATH)
    assert not launcher.validate_options(options).exists()


def purchase_tool_reply(name, arguments):
    return {"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
        {"id": f"fixture-{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
    ]}}]}


def purchase_options(options, *, inventory=False):
    options.recognize_purchases = True
    options.purchase_model_name = "fixture-model"
    options.purchase_model_url = MODEL_URL
    options.phone_catalog_file = str(DEFAULT_CATALOG_PATH)
    if inventory:
        options.inventory_file = str(INVENTORY_FILE)
    params_path = Path(options.params_file)
    params = json.loads(params_path.read_text(encoding="utf-8"))
    model_file = params_path.with_name("model.key")
    model_file.write_text("synthetic-model-token-" * 5, encoding="utf-8")
    params[launcher.PURCHASE_MODEL_KEY] = model_file.name
    params_path.write_text(json.dumps(params), encoding="utf-8")
    directory = launcher.validate_options(options)
    private = launcher.load_private(options.params_file, continuous=True, recognize_purchases=True)
    return directory, private


def fixture_clock(service, monkeypatch, now=None):
    if now is None:
        now = {"timestamp": START + 1}
    monkeypatch.setattr(service, "clock", lambda: now["timestamp"])
    monkeypatch.setattr(service.store, "clock", lambda: now["timestamp"])
    return now


def mock_catalog_model(monkeypatch):
    calls = []

    def request(endpoint, method, path, body):
        assert (method, path) == ("POST", "/chat/completions")
        assert endpoint.url == MODEL_URL
        transcript = body["messages"]
        model_input = json.loads(transcript[1]["content"])
        (message,) = model_input["messages"]
        text = message["text"]
        assert message == {"text": text} and model_input["context"] == {}
        assert {tool["function"]["name"] for tool in body["tools"]} == {"lookup_phone_models", "finish"}
        calls.append(text)
        if text == CHAT:
            return purchase_tool_reply("finish", {"intents": []})
        assert text in {BUY, REVIEW}
        if transcript[-1]["role"] == "user":
            return purchase_tool_reply("lookup_phone_models", {"query": MATE_QUERY})
        result = json.loads(transcript[-1]["content"])["result"]
        (model,) = result["candidates"]
        assert model["model"] == MATE_QUERY
        intent = {"intent": "buy", "brand_source": "catalog", "catalog_model_id": model["model_id"],
                  "memory": "16G", "quantity": 1,
                  "filters": {"brand": model["brand"], "model": model["model"], "capacity": "512G"}}
        if text == REVIEW:
            intent["requirements"] = {"battery_min": 95}
        return purchase_tool_reply("finish", {"intents": [intent]})

    monkeypatch.setattr(launcher.JsonEndpoint, "request", request)
    return calls


def connect_fixture(backend, monkeypatch):
    upstream = backend.test_client()

    def exchange(runtime, method, path, payload=None, *, headers=None):
        assert runtime.base_url.startswith("http://127.0.0.1:")
        response = upstream.open(path, method=method, json=payload, headers=headers)
        if response.status_code >= 400:
            raise _RemoteStatus(response.status_code)
        return response.json

    monkeypatch.setattr(WorkbenchRemoteRuntime, "_exchange", exchange)


def test_continuous_purchase_preview_reuses_catalog_and_has_no_business_side_effects(local_acceptance, monkeypatch):
    options, credentials = local_acceptance
    data_dir, private = purchase_options(options)
    model_file = Path(private[1]["model"])
    catalog_hash = hashlib.sha256(DEFAULT_CATALOG_PATH.read_bytes()).hexdigest()
    buyer = "17pm 256谁有，想收一台"
    seller = "出一台17pm 256，要的找我"
    chat = "我昨天看了17pm 256的发布会"
    unavailable = "想收台 15 Pro 256G"
    model_calls = []

    def request(endpoint, method, path, body):
        assert (method, path) == ("POST", "/chat/completions")
        assert endpoint.url == MODEL_URL
        assert Path(endpoint.key_file) == model_file
        assert body["model"] == options.purchase_model_name
        assert {tool["function"]["name"] for tool in body["tools"]} == {"lookup_phone_models", "finish"}
        transcript = body["messages"]
        model_input = json.loads(transcript[1]["content"])
        (text_message,) = model_input["messages"]
        text = text_message["text"]
        assert text_message == {"text": text} and model_input["context"] == {}
        serialized = json.dumps(body)
        for local_identity in (ACCOUNT, BINDING, GROUP, options.scope, "buyer-fixture", "seller-fixture",
                               "chat-fixture", "unavailable-fixture", "merchant_id", "group_id", "message_id"):
            assert local_identity not in serialized
        model_calls.append(text)
        if text == unavailable:
            raise IntegrationUnavailable("fixture model outage details")
        if text in {seller, chat}:
            return purchase_tool_reply("finish", {"intents": []})
        assert text == buyer
        if transcript[-1]["role"] == "user":
            return purchase_tool_reply("lookup_phone_models", {"query": "17pm"})
        assert transcript[-1]["role"] == "tool"
        lookup = json.loads(transcript[-1]["content"])["result"]
        assert (lookup["query"], lookup["catalog_sha256"]) == ("17pm", catalog_hash)
        (candidate,) = lookup["candidates"]
        return purchase_tool_reply("finish", {"intents": [{
            "intent": "buy", "brand_source": "catalog", "catalog_model_id": candidate["model_id"], "quantity": 1,
            "filters": {"brand": candidate["brand"], "model": candidate["model"], "capacity": "256G"},
        }]})

    monkeypatch.setattr(launcher.JsonEndpoint, "request", request)
    backend, _ = launcher.build_apps(options, data_dir, private)
    service = backend.extensions["trade_service"]
    now = {"timestamp": START + 1}

    def clock():
        return now["timestamp"]

    monkeypatch.setattr(service, "clock", clock)
    monkeypatch.setattr(service.store, "clock", clock)
    api = backend.test_client()
    source = {"Authorization": "Bearer " + credentials["api"]}
    worker = {"Authorization": "Bearer " + credentials["internal"]}
    samples = [envelope(options.scope, f"sample-{index}", sender, now["timestamp"], text)
               for index, (sender, text) in enumerate((("buyer-fixture", buyer), ("seller-fixture", seller),
                                                       ("chat-fixture", chat), ("unavailable-fixture", unavailable)), 1)]
    for sample in samples:
        assert api.post("/api/events", json=sample, headers=source).status_code == 202
    assert api.post("/api/events", json=samples[0], headers=source).json["status"] == "duplicate"
    assert api.post("/internal/run", json={}, headers=worker).status_code == 404
    assert api.post("/internal/recognize/purchase", json={}, headers=worker).status_code == 404
    now["timestamp"] += 29
    service.process_purchases(limit=5)
    assert not model_calls
    now["timestamp"] += 1
    service.process_purchases(limit=5)
    service.process_purchases(limit=5)
    assert sorted(model_calls) == sorted([buyer, buyer, seller, chat, unavailable])
    assert api.post("/api/events", json=samples[0], headers=source).json["status"] == "duplicate"

    assert api.post("/api/session", json={"username": options.operator_id, "password": credentials["operator"]}).status_code == 200
    state = api.get("/api/workbench/bridge/state").json
    assert state["wecom_acceptance"] == "purchase_preview"
    assert {message["sender_id"]: message["text"] for message in state["messages"]} == {
        sample["sender_id"]: sample["content"]["text"] for sample in samples
    }
    intake = {batch["sender_id"]: batch["purchase_intake"] for batch in state["batches"]}
    purchase = intake["buyer-fixture"]
    assert (purchase["status"], purchase["model"], purchase["catalog_sha256"]) == ("draft", options.purchase_model_name, catalog_hash)
    assert purchase["intent"]["filters"] == {"brand": "苹果", "model": "iPhone 17 Pro Max", "capacity": "256G"}
    assert purchase["intent"]["quantity"] == 1
    assert {intake[sender]["status"] for sender in ("seller-fixture", "chat-fixture")} == {"no_draft"}
    assert all("intent" not in intake[sender] for sender in ("seller-fixture", "chat-fixture", "unavailable-fixture"))
    assert intake["unavailable-fixture"]["status"] == "unavailable"
    assert "fixture model outage details" not in json.dumps(state)
    assert not state["demands"] and not state["publications"] and not state["notification_delivery"]
    assert not {action["kind"] for action in service.store.actions()} & {"message", "notification", "backend"}


def test_continuous_sample_inventory_uses_normal_workbench_and_reviews_conditions(local_acceptance, monkeypatch):
    options, credentials = local_acceptance
    directory, private = purchase_options(options, inventory=True)
    launcher.prepare_directory(options, directory, private)
    assert not directory.exists()
    model_calls = mock_catalog_model(monkeypatch)
    backend, frontend = launcher.build_apps(options, directory, private)
    service = backend.extensions["trade_service"]
    assert isinstance(service.recognizer, CatalogPurchaseTradeRecognizer)
    assert not service.settings.reply_planning_enabled and not service.settings.send_enabled
    send = Mock(side_effect=AssertionError("must not send"))
    monkeypatch.setattr(service.messenger, "send", send)
    now = fixture_clock(service, monkeypatch)
    api = backend.test_client()
    source = {"Authorization": "Bearer " + credentials["api"]}
    worker = {"Authorization": "Bearer " + credentials["internal"]}
    samples = [envelope(options.scope, f"inventory-{index}", sender, now["timestamp"], text)
               for index, (sender, text) in enumerate((("scoped-buyer", BUY), ("scoped-review", REVIEW), ("scoped-chat", CHAT)))]
    assert api.post("/api/events", json=samples[0], headers=worker).status_code == 401
    for changes in ({"occurred_at": START}, {"group_id": "R:different"}, {"conversation_id": "S:direct"},
                    {"account_id": "other"}, {"binding_id": "other"}, {"sender_id": ACCOUNT}, {"scope": "q13-elsewhere"}):
        assert api.post("/api/events", json={**samples[0], **changes}, headers=source).status_code == 403
    assert api.post("/internal/run", json={}, headers=worker).status_code == 404
    for event in samples:
        accepted = api.post("/api/events", json=event, headers=source)
        assert accepted.status_code == 202 and accepted.json["status"] == "accepted"
        assert accepted.json["quiet_at"] == now["timestamp"] + 30
    assert api.post("/api/events", json=samples[0], headers=source).json["status"] == "duplicate"
    unsolicited = {**samples[0], "sender_id": "conflicting-sender"}
    assert api.post("/api/events", json=unsolicited, headers=source).status_code == 409
    assert len(service.inventory._buyers) == 3

    now["timestamp"] += 29
    assert service.run({})["outcome"] == "nothing" and model_calls == []
    now["timestamp"] += 1
    assert service.run({})["outcome"] == "done"
    assert sorted(model_calls) == sorted([BUY, BUY, REVIEW, REVIEW, CHAT])
    assert api.post("/api/events", json=samples[0], headers=source).json["status"] == "duplicate"
    assert service.run({})["outcome"] == "nothing"
    connect_fixture(backend, monkeypatch)
    workbench = frontend.test_client()
    assert workbench.get("/api/workbench/state").status_code == 401
    login = workbench.post("/api/session", json={"username": options.operator_id, "password": credentials["ui"]})
    assert login.status_code == 200
    csrf = {"X-CSRF-Token": login.json["csrf"]}

    initial = workbench.get("/api/workbench/state").json
    assert "wecom_acceptance" not in initial and not initial["synthetic"]
    assert initial["scope"] == options.scope and initial["mode"] == "connected"
    assert not initial["readiness"]["reply_planning_enabled"]
    assert {message["text"] for message in initial["messages"]} == {BUY, REVIEW, CHAT}
    assert all(message["direction"] == "in" for message in initial["messages"])
    demand, = initial["demands"]
    issue, = initial["issues"]
    assert demand["filters"] == MATE_FILTERS and demand["quantity"] == 1
    assert demand["data_source"] == "sample" and demand["dataset_id"] == "q13-on-shelf-v1"
    assert (demand["match_count"], demand["match_quantity"], demand["group_match_quantity"]) == (1, 2, 2)
    detail = workbench.get(f"/api/matters/demand/{demand['id']}").json
    assert detail["source_batches"][0]["events"][0] == samples[0]
    assert detail["match_check"]["products"][0]["quantity"] == 2
    assert detail["match_check"]["permission_checked"] is True
    assert issue["reason"] == "purchase_conditions_need_review"
    review_batch = next(batch for batch in initial["batches"] if batch["id"] == issue["subject_id"])
    assert review_batch["state"] == "blocked"
    path = f"/api/matters/issue/{issue['id']}/decisions"
    correction = {"decision": "correct", "expected_version": issue["_version"], "subject_expected_version": review_batch["_version"],
                  "reason": "已线下确认只保留机型和规格条件", "recognition": {"intents": [
                      {"intent": "buy", "filters": MATE_FILTERS, "quantity": 1},
                  ]}}
    assert frontend.test_client().post(path, json=correction).status_code == 401
    assert workbench.post(path, json=correction).status_code == 403
    bridge_path = f"/api/workbench/bridge/matters/issue/{issue['id']}/decisions"
    assert api.post(bridge_path, json=correction, headers=source).status_code == 401
    assert workbench.post(path, json={**correction, "expected_version": 0}, headers=csrf).status_code == 409
    assert workbench.post(path, json=correction, headers=csrf).json["state"] == "resolved"
    assert workbench.post("/api/workbench/controls", json={}, headers=csrf).status_code == 403
    assert service.run({})["outcome"] == "done"
    final = workbench.get("/api/workbench/state").json
    assert len(final["demands"]) == 2
    assert all((item["match_count"], item["match_quantity"]) == (1, 2) for item in final["demands"])
    assert len(set(item["merchant_id"] for item in final["demands"])) == 2
    assert not final["results"] and not final["publications"] and not final["notification_delivery"]
    assert not {action["kind"] for action in final["actions"]} & {"message", "notification", "backend"}
    assert frontend.test_client().get("/api/buyer/results/invalid").status_code in {403, 404}
    send.assert_not_called()


def test_preview_adoption_preserves_history_and_resumes_exact_sample_dataset(local_acceptance, monkeypatch):
    options, credentials = local_acceptance
    directory, private = purchase_options(options)
    calls = mock_catalog_model(monkeypatch)
    preview, _ = launcher.build_apps(options, directory, private)
    service = preview.extensions["trade_service"]
    now = fixture_clock(service, monkeypatch)
    source = {"Authorization": "Bearer " + credentials["api"]}
    api = preview.test_client()
    processed = envelope(options.scope, "old-preview", "old-sender", START + 1, BUY)
    failed = envelope(options.scope, "failed-preview", "failed-sender", START + 1, BUY)
    for event in (processed, failed):
        assert api.post("/api/events", json=event, headers=source).status_code == 202

    def recognize(batch):
        if batch["sender_id"] == failed["sender_id"]:
            return service._purchase_result("unavailable", reason="fixture_failure")
        return real_recognize(batch)

    real_recognize = service._recognize_purchase_batch
    monkeypatch.setattr(service, "_recognize_purchase_batch", recognize)
    now["timestamp"] += 30
    assert service.process_purchases(limit=5) == 2
    old_batches = {batch["id"]: batch for batch in service.store.list("batch")}
    assert {batch["purchase_intake"]["status"] for batch in old_batches.values()} == {"draft", "unavailable"}
    assert calls == [BUY, BUY]
    pending = envelope(options.scope, "pending-accepted", "pending-sender", now["timestamp"], BUY)
    pending_receipt = api.post("/api/events", json=pending, headers=source).json
    assert pending_receipt["status"] == "accepted"
    marker = directory / launcher.MARKER
    adoption = directory / launcher.ADOPTION_MARKER
    previous_fingerprint = marker.read_bytes()
    settings = {**vars(options), "resume": True, "inventory_file": str(INVENTORY_FILE)}
    resume = SimpleNamespace(**settings)
    upgrade = SimpleNamespace(**{**settings, "upgrade_preview": True})
    foreign = SimpleNamespace(**{**vars(upgrade), "scope": "q13-wrong-scope"})
    with pytest.raises(ValueError, match="相同作用域"):
        launcher.prepare_directory(resume, directory, private)
    with pytest.raises(ValueError, match="相同作用域"):
        launcher.prepare_directory(foreign, directory, private)
    now["timestamp"] += 30
    key = "process:" + pending_receipt["batch_id"]
    claimed = service.store.claim(key)
    assert claimed["state"] == "executing"
    with pytest.raises(ValueError, match="原预览仍有批次执行中"):
        launcher.prepare_directory(upgrade, directory, private)
    assert not adoption.exists() and marker.read_bytes() == previous_fingerprint
    service.store.settle(key, "queued", {}, token=claimed["lease_token"])

    launcher.prepare_directory(upgrade, directory, private)
    assert not adoption.exists()
    adopted, _ = launcher.build_apps(upgrade, directory, private)
    current = adopted.extensions["trade_service"]
    assert adoption.is_file() and marker.read_bytes() == previous_fingerprint
    assert len(current.inventory._buyers) == 3
    fixture_clock(current, monkeypatch, now)
    assert current.run({})["outcome"] == "done"
    assert calls == [BUY, BUY, BUY, BUY]
    assert {key: current.store.get("batch", key) for key in old_batches} == old_batches
    demand, = current.store.list("demand")
    assert demand["last_batch_id"] == pending_receipt["batch_id"] and demand["match_quantity"] == 2
    replay = adopted.test_client().post("/api/events", json=processed, headers=source)
    assert replay.json["status"] == "duplicate"
    for batch in old_batches.values():
        with pytest.raises(PermissionError, match="历史预览仅作证据"):
            current.decide("batch", batch["id"], {"decision": "resume", "expected_version": batch["_version"]}, "operator")
    normal, _ = launcher.build_apps(resume, directory, private)
    restored = normal.extensions["trade_service"]
    assert restored.inventory.query_goods(demand["merchant_id"], MATE_FILTERS)["products"][0]["quantity"] == 2
    for incompatible in (upgrade, SimpleNamespace(**{**vars(options), "resume": True})):
        with pytest.raises(ValueError, match="相同作用域"):
            launcher.prepare_directory(incompatible, directory, private)

    altered = directory.parent / "altered-inventory.json"
    manifest = json.loads(INVENTORY_FILE.read_text(encoding="utf-8"))
    manifest["products"][0]["quantity"] += 1
    altered.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    different_data = SimpleNamespace(**{**settings, "inventory_file": str(altered)})
    with pytest.raises(ValueError, match="相同作用域"):
        launcher.prepare_directory(different_data, directory, private)
    assert not {action["kind"] for action in restored.store.actions()} & {"message", "notification", "backend"}


def test_inventory_resume_refuses_mismatched_source_receipt(local_acceptance):
    options, credentials = local_acceptance
    directory, private = purchase_options(options, inventory=True)
    backend, _ = launcher.build_apps(options, directory, private)
    sample = envelope(options.scope, "tampering-fixture", "verified-sender", START + 1, BUY)
    source = {"Authorization": "Bearer " + credentials["api"]}
    accepted = backend.test_client().post("/api/events", json=sample, headers=source).json
    store = backend.extensions["trade_service"].store
    batch = store.get("batch", accepted["batch_id"])
    batch["events"][0]["sender_id"] = "different-sender"
    store.put("batch", batch["id"], batch)
    options.resume = True
    with pytest.raises(ValueError, match="原始事件不一致"):
        launcher.build_apps(options, directory, private)
