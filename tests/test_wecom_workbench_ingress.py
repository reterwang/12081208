"""Offline acceptance from the WeCom SCRM source to this workbench."""
import hashlib
import importlib.util
import io
import json
import os
import socket
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

import pytest

from middle_platform.server import create_app as create_backend
from middle_platform.store import TradeStore
from middle_platform.workbench import create_app
from middle_platform.workbench_simulation import LimitedRecognizer
from tests.test_trade_business import Recognizer
from tests.test_workbench_bridge import BridgeHarness


ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://127.0.0.1:19873"
BINDING = "fixture-binding"
ACCOUNT = "fixture-wecom-account"
BUYER = "fixture-buyer"
CLIENT = 73
GROUP = "R:fixture-trade-group"
TEXT = "求购 15 Pro 256G 1台"


def _scrm_modules(source):
    prefix = str(source).casefold() + os.sep
    return {name: module for name, module in tuple(sys.modules.items())
            if str(getattr(module, "__file__", "")).casefold().startswith(prefix)}


def callback(message_id, timestamp, *, conversation=GROUP, sender=BUYER, text=TEXT):
    return {"type": 11041, "client": CLIENT, "data": {
        "conversation_id": conversation, "sender": sender, "receiver": ACCOUNT,
        "server_id": message_id, "send_time": timestamp, "content_type": 2, "content": text,
    }}


def post_callback(scrm, payload, *, path="/wecom", headers=None, address="127.0.0.1"):
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler = scrm.CallbackHandler.__new__(scrm.CallbackHandler)
    handler.path = path
    handler.command = "POST"
    handler.client_address = (address, 0)
    handler.headers = {"Content-Length": str(len(encoded)), "Content-Type": "application/json", **(headers or {})}
    handler.rfile = io.BytesIO(encoded)
    handler.wfile = io.BytesIO()
    handler.send_response = Mock()
    handler.send_header = Mock()
    handler.end_headers = Mock()
    handler.do_POST()
    handler.send_response.assert_called_once()
    return handler.send_response.call_args.args[0], handler.wfile.getvalue()


class _LocalResponse(io.BytesIO):
    def __init__(self, response):
        super().__init__(response.data)
        self.status = response.status_code

    def getcode(self):
        return self.status


class WeComWorkbenchCase:
    def __init__(self, directory, source, patch, forbidden):
        self.forbidden = forbidden
        self.trade = BridgeHarness(directory)
        self.trade.service.settings = replace(self.trade.service.settings, send_enabled=False)
        self.trade.service.recognizer = LimitedRecognizer(self.trade.store)
        patch.setattr(self.trade.messenger, "send", forbidden)
        patch.setattr(self.trade.backend, "execute", forbidden)
        self.start = int(self.trade.clock()) - 10
        self.receipts = []
        self.upstream_reads = []

        state_dir = directory / "scrm-instance"
        state_dir.mkdir()
        client_state = state_dir / "runtime-client.json"
        client_state.write_text(json.dumps({"binding_id": BINDING, "weling_user_id": ACCOUNT,
                                           "client_id": str(CLIENT), "online": True}), encoding="utf-8")
        environment = {
            "SCRM_BASE_DIR": state_dir, "SCRM_DB_PATH": state_dir / "customer_service.db",
            "SCRM_ENV_FILE": state_dir / "test.env", "SCRM_BINDING_ID": BINDING,
            "SCRM_WELING_USER_ID": ACCOUNT, "SCRM_CLIENT_STATE_FILE": client_state,
            "MIDDLE_PLATFORM_API_KEY": self.trade.credentials["api"].read_text(encoding="utf-8"),
        }
        config = {
            "messaging_channel": "wecom", "binding_id": BINDING, "client_id": str(CLIENT),
            "auto_reply_enabled": False, "ai_reply_enabled": False, "auth_enabled": False,
            "proactive_contacts_enabled": False, "proactive_groups_enabled": False,
            "high_intent_pipeline_enabled": False, "feishu_handoff_enabled": False, "cloud_sync_enabled": False,
            "MIDDLE_PLATFORM_ENABLED": False, "MIDDLE_PLATFORM_EXECUTOR_ENABLED": False,
            "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED": True, "MIDDLE_PLATFORM_WECOM_GROUP": GROUP,
            "MIDDLE_PLATFORM_WECOM_SENDER": BUYER, "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": TEXT,
            "MIDDLE_PLATFORM_WECOM_START_AT": self.start, "MIDDLE_PLATFORM_SCOPE": self.trade.settings.scope,
            "MIDDLE_PLATFORM_URL": ORIGIN,
        }
        (state_dir / "customer_service_config.json").write_text(json.dumps(config), encoding="utf-8")
        (state_dir / "test.env").touch()
        for name in tuple(os.environ):
            if name.upper().startswith(("SCRM_", "MIDDLE_PLATFORM_", "WECOM_")) or name.upper() == "DB_PATH":
                patch.delenv(name)
        for name, value in environment.items():
            patch.setenv(name, str(value))
        patch.syspath_prepend(str(source))
        patch.setattr(sys, "dont_write_bytecode", True)
        spec = importlib.util.spec_from_file_location("q13_fixture_wecom_scrm", source / "wecom_customer_service_demo.py")
        self.scrm = importlib.util.module_from_spec(spec)
        patch.setitem(sys.modules, spec.name, self.scrm)
        spec.loader.exec_module(self.scrm)
        assert Path(sys.modules["scrm_middle_platform"].__file__).parent == source
        assert self.scrm.BASE_DIR == state_dir and self.scrm.DB_PATH == environment["SCRM_DB_PATH"]
        assert self.scrm.CONFIG["MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED"] is True
        patch.setattr(self.scrm, "now_ts", self.trade.clock)
        for operation in ("send_text", "send_reply_message", "generate_reply", "enqueue_event"):
            patch.setattr(self.scrm, operation, forbidden)
        self.legacy = Mock(wraps=self.scrm.should_enqueue)
        self.legacy_needs = Mock(wraps=self.scrm.upsert_merchant_need_from_event)
        patch.setattr(self.scrm, "should_enqueue", self.legacy)
        patch.setattr(self.scrm, "upsert_merchant_need_from_event", self.legacy_needs)
        self.scrm.ensure_database()

    def open_upstream(self, request, timeout=None):
        if not isinstance(request, urllib.request.Request) or not request.full_url.startswith(ORIGIN + "/"):
            return self.forbidden()
        path = request.full_url[len(ORIGIN):]
        method = request.get_method()
        if (method, path) == ("POST", "/api/events"):
            response = self.trade.application.test_client().open(
                path, method=method, data=request.data, headers=dict(request.header_items()))
            assert response.status_code == 202, response.get_json()
            self.receipts.append(response.get_json())
        else:
            if (method, path) not in {("POST", "/api/session"), ("GET", "/api/workbench/bridge/state")} and not (
                method == "GET" and path.startswith("/api/workbench/bridge/matters/demand/")):
                return self.forbidden()
            response = self.trade.client.open(path, method=method, data=request.data,
                                              headers=dict(request.header_items()))
            self.upstream_reads.append((method, path, response.status_code))
        return _LocalResponse(response)

    def workbench_app(self, directory, *, remote_url=ORIGIN):
        return create_app(str(directory), mode="connected", remote_url=remote_url,
                          remote_username=self.trade.settings.operator_id,
                          remote_password_file=str(self.trade.credentials["operator"]),
                          users={"operator": {"password": "isolated-q13-operator-fixture", "role": "operator"}})

    def submit(self, payload):
        return post_callback(self.scrm, payload)

    def deliver_once(self):
        return self.scrm.middle_platform_bridge().deliver_once()

    def rows(self, table):
        assert table in {"messages", "middle_platform_source_outbox", "middle_platform_outbound"}
        with closing(self.scrm.db_connect()) as connection:
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table}")]


@pytest.fixture
def wecom_workbench(tmp_path, monkeypatch):
    configured = os.environ.get("Q13_WECOM_SCRM_SOURCE_DIR")
    source = (Path(configured) if configured else ROOT / "integrations" / "scrm106").resolve()
    if not (source / "wecom_customer_service_demo.py").is_file():
        pytest.fail("WeCom source missing; use integrations/scrm106 or set Q13_WECOM_SCRM_SOURCE_DIR to a source checkout")
    previous = _scrm_modules(source)
    for name in previous:
        sys.modules.pop(name)
    try:
        with monkeypatch.context() as patch:
            forbidden = Mock(side_effect=AssertionError("isolated WeCom acceptance forbids network or business execution"))
            for name in ("connect", "connect_ex"):
                patch.setattr(socket.socket, name, forbidden)
            patch.setattr(socket, "create_connection", forbidden)
            patch.setattr(socket, "getaddrinfo", forbidden)
            case = None

            def open_only_fixture(_opener, request, timeout=None):
                if case is None:
                    return forbidden()
                return case.open_upstream(request, timeout)

            patch.setattr(urllib.request.OpenerDirector, "open", open_only_fixture)
            case = WeComWorkbenchCase(tmp_path, source, patch, forbidden)
            try:
                yield case, patch
            finally:
                forbidden.assert_not_called()
    finally:
        for name in _scrm_modules(source):
            sys.modules.pop(name, None)
        sys.modules.update(previous)


def test_wecom_callback_reaches_same_workbench_as_one_purchase(wecom_workbench, tmp_path):
    case, patch = wecom_workbench
    exercise_ingress(case, patch, tmp_path)


def test_wecom_original_image_is_handed_off_once_with_its_original_source(wecom_workbench, tmp_path):
    from PIL import Image

    case, patch = wecom_workbench
    for key, value in {"MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
                       "MIDDLE_PLATFORM_WECOM_SENDER": "", "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": ""}.items():
        patch.setitem(case.scrm.CONFIG, key, value)
    image_root = tmp_path / "scoped-images"
    image_root.mkdir()
    patch.setenv("MIDDLE_PLATFORM_WECOM_MEDIA_DIR", str(image_root))
    image_buffer = io.BytesIO()
    Image.new("RGB", (3, 2), "blue").save(image_buffer, format="PNG")
    original = image_buffer.getvalue()
    digest = hashlib.sha256(original).hexdigest()
    original_text = "  图片附言\n保留原文  "
    sample = {"type": 11042, "client": CLIENT, "data": {
        "conversation_id": GROUP, "sender": BUYER, "receiver": ACCOUNT,
        "server_id": "940001", "send_time": int(case.trade.clock()), "content_type": 14,
        "content": original_text, "cdn_type": 1,
        "cdn": {"url": "https://images.example.invalid/original", "size": len(original)},
    }}
    observed_pending = []

    def download(command_type, payload, **options):
        assert command_type == 11171 and payload["download_type"] == 1
        assert options["client_id"] == CLIENT
        assert options.get("bound_only") is True
        observed_pending.extend(case.rows("middle_platform_source_outbox"))
        assert case.deliver_once() is False
        return original, "image/png"

    patch.setattr(case.scrm, "weiling_exec_command_bytes", download)
    assert case.submit(sample) == (200, b"ok")
    deadline = time.monotonic() + 10
    while "940001" in case.scrm.MEDIA_PERSIST_IN_FLIGHT and time.monotonic() < deadline:
        time.sleep(0.01)
    rows = case.rows("middle_platform_source_outbox")
    assert len(rows) == 1
    assert len(observed_pending) == 1 and observed_pending[0]["status"] == "media_pending"
    assert rows[0]["status"] == "pending", rows[0]
    envelope = json.loads(rows[0]["payload_json"])
    assert envelope["message_id"] == "940001" and envelope["occurred_at"] == sample["data"]["send_time"]
    assert envelope["content"] == {"text": original_text, "media": [
        {"type": "image", "reference": "sha256:" + digest, "mime_type": "image/png"}]}
    assert (image_root / case.trade.settings.scope / (digest + ".png")).read_bytes() == original
    messages = case.rows("messages")
    assert len(messages) == 1 and messages[0]["content"] == original_text
    assert json.loads(messages[0]["raw_json"]) == sample
    assert case.deliver_once() is True
    assert case.receipts[-1]["event_id"] == rows[0]["event_id"]
    assert case.submit(sample) == (200, b"ok")
    assert case.deliver_once() is False
    assert len(case.rows("messages")) == len(case.receipts) == 1
    case.legacy.assert_not_called()
    case.legacy_needs.assert_not_called()


def test_wecom_missing_media_root_keeps_local_original_without_submitting_text(wecom_workbench):
    from PIL import Image

    case, patch = wecom_workbench
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_INGRESS_MODE", "continuous")
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_SENDER", "")
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT", "")
    image_buffer = io.BytesIO()
    Image.new("RGB", (2, 2), "green").save(image_buffer, format="PNG")
    original = image_buffer.getvalue()
    sample = {"type": 11042, "client": CLIENT, "data": {
        "conversation_id": GROUP, "sender": BUYER, "receiver": ACCOUNT,
        "server_id": "940002", "send_time": int(case.trade.clock()), "content_type": 14,
        "content": "求购15 Pro 256G", "cdn_type": 1,
        "cdn": {"url": "https://images.example.invalid/original", "size": len(original)},
    }}
    patch.setattr(case.scrm, "weiling_exec_command_bytes", lambda *arguments, **options: (original, "image/png"))
    assert case.submit(sample) == (200, b"ok")
    deadline = time.monotonic() + 10
    while "940002" in case.scrm.MEDIA_PERSIST_IN_FLIGHT and time.monotonic() < deadline:
        time.sleep(0.01)
    latest = case.scrm.middle_platform_bridge().status()["media_handoff"]["latest"]
    assert (latest["status"], latest["error"]) == ("unsupported", "wecom_media_root_missing")
    assert case.deliver_once() is False and not case.receipts
    assert case.scrm.read_message_media_file("940002")["content"] == original
    assert case.submit(sample) == (200, b"ok")
    assert len(case.rows("middle_platform_source_outbox")) == 1
    assert case.deliver_once() is False


@pytest.mark.parametrize("missing_index", [None, 1])
def test_wecom_images_keep_order_and_duplicate_references_without_partial_handoff(wecom_workbench, tmp_path, missing_index):
    from PIL import Image

    case, patch = wecom_workbench
    for key, value in {"MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
                       "MIDDLE_PLATFORM_WECOM_SENDER": "", "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": ""}.items():
        patch.setitem(case.scrm.CONFIG, key, value)
    image_root = tmp_path / "scoped-images"
    image_root.mkdir()
    patch.setenv("MIDDLE_PLATFORM_WECOM_MEDIA_DIR", str(image_root))
    originals = []
    descriptors = []
    for image_format, color in (("PNG", "red"), ("JPEG", "blue"), ("PNG", "red")):
        image_buffer = io.BytesIO()
        Image.new("RGB", (3, 2), color).save(image_buffer, format=image_format)
        original = image_buffer.getvalue()
        originals.append((original, "image/png" if image_format == "PNG" else "image/jpeg"))
        descriptors.append({"type": "image", "reference": "sha256:" + hashlib.sha256(original).hexdigest(),
                            "mime_type": originals[-1][1]})
    sample = {"type": 11042, "client": CLIENT, "data": {
        "conversation_id": GROUP, "sender": BUYER, "receiver": ACCOUNT,
        "server_id": "940003", "send_time": int(case.trade.clock()), "content_type": 14, "content": "",
        "image_list": [{"cdn_type": 1, "cdn": {"url": f"https://images.example.invalid/{index}", "size": len(original)}}
                       for index, (original, mime_type) in enumerate(originals)],
    }}
    downloaded_indexes = []

    def download(command_type, payload, **options):
        image_index = int(payload["url"].rsplit("/", 1)[1])
        assert command_type == 11171 and payload["download_type"] == 1
        assert not list(image_root.glob("*/*"))
        assert case.deliver_once() is False
        downloaded_indexes.append(image_index)
        if image_index == missing_index:
            raise OSError("fixture original unavailable")
        return originals[image_index]

    patch.setattr(case.scrm, "weiling_exec_command_bytes", download)
    assert case.submit(sample) == (200, b"ok")
    deadline = time.monotonic() + 10
    while "940003" in case.scrm.MEDIA_PERSIST_IN_FLIGHT and time.monotonic() < deadline:
        time.sleep(0.01)
    latest = case.scrm.middle_platform_bridge().status()["media_handoff"]["latest"]
    envelope = json.loads(case.rows("middle_platform_source_outbox")[0]["payload_json"])
    if missing_index is None:
        assert downloaded_indexes == [0, 1, 2]
        assert latest["status"] == "pending", latest
        assert envelope["content"]["media"] == descriptors
        assert [image["index"] for image in latest["evidence"]["images"]] == [0, 1, 2]
        assert [image["reference"] for image in latest["evidence"]["images"]] == [image["reference"] for image in descriptors]
        assert case.deliver_once() is True
    else:
        assert downloaded_indexes == [0, 1]
        assert latest["status"] == "unsupported", latest
        assert latest["evidence"]["state"] == "failed"
        assert envelope["content"]["media"] == []
        assert case.deliver_once() is False
    assert case.submit(sample) == (200, b"ok")
    assert case.deliver_once() is False
    assert len(case.rows("middle_platform_source_outbox")) == 1


def test_wecom_continuous_group_text_reaches_the_same_workbench(wecom_workbench, tmp_path):
    case, patch = wecom_workbench
    script = ROOT / ".scratch" / "trade-group-automation" / "wecom_acceptance_workbench.py"
    spec = importlib.util.spec_from_file_location("q13_fixture_acceptance_workbench", script)
    launcher = importlib.util.module_from_spec(spec)
    patch.setitem(sys.modules, spec.name, launcher)
    spec.loader.exec_module(launcher)
    clock = case.trade.clock
    settings = replace(case.trade.settings, data_dir=str(tmp_path / "continuous-backend"), batch_seconds=30,
                       send_enabled=False, feishu_enabled=False, background_enabled=False, sandbox_enabled=False)
    store = TradeStore(tmp_path / "continuous-trade.sqlite3", settings.scope, clock=clock)
    service = launcher.AcceptanceTrade(store, settings, (BINDING, ACCOUNT, GROUP, None, None),
                                       start_at=case.start, clock=clock)
    patch.setattr(service.messenger, "send", case.forbidden)
    assert service.recognizer is None
    case.trade.application = create_backend(settings, service=service)
    case.trade.application.config.update(TESTING=True)
    case.trade.client = case.trade.application.test_client()
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_INGRESS_MODE", "continuous")
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_SENDER", "")
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT", "")

    originals = []
    for message_id, elapsed, sender, text in (
        ("910001", 0, BUYER, "  有人这两天收 15 Pro 吗？\n有的话麻烦回一下。  "),
        ("910002", 3601, "fixture-another-member", "这周盘点，周五再发货。"),
    ):
        clock.advance(elapsed)
        now = int(clock())
        sample = callback(message_id, now, sender=sender, text=text)
        originals.append(sample)
        assert case.submit(sample) == (200, b"ok")
        assert case.deliver_once() is True
        coordinates = json.dumps([BINDING, ACCOUNT, GROUP, message_id], separators=(",", ":"))
        event_id = "scrm:wecom:" + hashlib.sha256(coordinates.encode()).hexdigest()
        receipt = case.receipts[-1]
        assert (receipt["status"], receipt["scope"], receipt["event_id"], receipt["quiet_at"]) == (
            "accepted", settings.scope, event_id, now + 30)
    assert len(case.receipts) == 2
    case.legacy.assert_not_called()
    case.legacy_needs.assert_not_called()

    controls = [callback("910003", case.start - 1), callback("910004", case.start),
                callback("910005", int(clock()), conversation="R:fixture-other-group"),
                callback("910006", int(clock()), conversation="S:fixture-account_fixture-buyer"),
                callback("910007", int(clock()), sender=ACCOUNT)]
    for control in [*controls, originals[0], callback("910003", int(clock()))]:
        assert case.submit(control)[0] == 200
    assert case.deliver_once() is False
    assert len(case.receipts) == 2
    rows = {entry["message_id"]: entry for entry in case.rows("middle_platform_source_outbox")}
    assert set(rows) == {sample["data"]["server_id"] for sample in originals}
    raw = {entry["server_id"]: json.loads(entry["raw_json"]) for entry in case.rows("messages")}
    for sample, receipt in zip(originals, case.receipts, strict=True):
        message_id = sample["data"]["server_id"]
        assert raw[message_id] == sample
        row = rows[message_id]
        assert (row["event_id"], row["status"], row["receipt_status"], row["attempts"]) == (
            receipt["event_id"], "accepted", "accepted", 1)
    assert not case.rows("middle_platform_outbound")

    frontend = case.workbench_app(tmp_path / "continuous-workbench").test_client()
    login = frontend.post("/api/session", json={"username": "operator", "password": "isolated-q13-operator-fixture"})
    assert login.status_code == 200
    response = frontend.get("/api/state")
    assert response.status_code == 200, response.get_json()
    state = response.get_json()
    assert (state["connection"]["mode"], state["connection"]["scope"]) == ("connected", settings.scope)
    for flag in ("sending_enabled", "feishu_enabled", "background_enabled"):
        assert state["readiness"][flag] is False
    assert not state["demands"] and not state["publications"] and not state["notification_delivery"]
    assert len(state["batches"]) == 2
    assert {batch["id"]: (batch["quiet_at"], batch["state"]) for batch in state["batches"]} == {
        receipt["batch_id"]: (receipt["quiet_at"], "waiting") for receipt in case.receipts}
    assert [(item["id"], item["batch_id"], item["text"], item["sender_id"], item["at"],
             item["group_id"], item["account_id"], item["direction"]) for item in state["messages"]] == [
        (receipt["event_id"], receipt["batch_id"], sample["data"]["content"], sample["data"]["sender"],
         sample["data"]["send_time"], GROUP, ACCOUNT, "in")
        for sample, receipt in zip(originals, case.receipts, strict=True)]


def test_trade_inbox_probe_verifies_source_identity_and_scope_without_admitting_an_event(wecom_workbench):
    case, patch = wecom_workbench
    client = case.trade.client
    probe = {"type": "scrm.handoff.probe", "scope": case.trade.settings.scope}
    patch.setattr(case.trade.service, "ingest", case.forbidden)
    assert client.post("/api/events", json=probe).status_code == 401
    assert client.post("/api/events", json=probe, headers=case.trade.token("internal")).status_code == 401
    source = case.trade.token("api")
    assert client.post("/api/events", json={**probe, "scope": "other"}, headers=source).status_code == 403
    assert client.post("/api/events", json={**probe, "text": "fixture"}, headers=source).status_code == 400
    response = client.post("/api/events", json=probe, headers=source)
    assert response.status_code == 200 and response.json == {**probe, "status": "ready"}
    assert not case.trade.store.list("batch") and not case.trade.store.actions()


def test_trade_inbox_persists_outage_and_retries_with_readback_without_automatic_reply(wecom_workbench, tmp_path):
    case, _patch = wecom_workbench
    clock = case.trade.clock
    case.scrm.CONFIG.update(MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous", MIDDLE_PLATFORM_WECOM_SENDER="",
                            MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="")
    service = case.trade.service
    service.settings = replace(service.settings, send_enabled=True, reply_planning_enabled=True)
    service.recognizer = Recognizer()
    service.recognizer.plans[TEXT] = [{"intent": "buy", "filters": {"model": "15 Pro", "capacity": "256G"}, "quantity": 1}]
    notice = "这批先帮我确认一下"
    service.recognizer.plans[notice] = [{"intent": "clarify", "text": "具体是哪一款？"}]
    network = {"available": True, "drop_receipt": False}
    calls = []

    def transport(request, timeout=None):
        assert request.full_url == ORIGIN + "/api/events" and request.get_method() == "POST"
        payload = json.loads(request.data)
        calls.append(payload)
        if not network["available"]:
            raise ConnectionRefusedError("isolated outage")
        if payload["type"] == "scrm.handoff.probe":
            response = case.trade.client.post("/api/events", json=payload, headers=dict(request.header_items()))
            assert response.status_code == 200
            return _LocalResponse(response)
        response = case.open_upstream(request, timeout)
        if network["drop_receipt"]:
            network["drop_receipt"] = False
            raise TimeoutError("isolated lost acceptance receipt")
        return response

    def worker():
        return case.scrm.MiddlePlatformBridge(case.scrm.db_connect, lambda: case.scrm.CONFIG, clock=clock,
                                               transport=transport, trade_inbox_active=lambda: True)

    bridge = worker()
    assert bridge.trade_inbox_status() == {"state": "unknown", "queued": 0, "attention": 0} and not calls
    assert bridge.deliver_once() is False
    assert bridge.trade_inbox_status() == {"state": "online", "queued": 0, "attention": 0}
    network["available"] = False
    clock.advance(11)
    assert bridge.deliver_once() is False
    assert bridge.trade_inbox_status() == {"state": "offline", "queued": 0, "attention": 0}
    clock.advance(1)
    first = callback("930001", int(clock()))
    second = callback("930002", int(clock()) + 1, text=notice)
    for sample in (first, second, first):
        assert case.submit(sample) == (200, b"ok")
    assert {row["server_id"]: json.loads(row["raw_json"]) for row in case.rows("messages")} == {
        sample["data"]["server_id"]: sample for sample in (first, second)}
    original = {row["event_id"]: json.loads(row["payload_json"]) for row in case.rows("middle_platform_source_outbox")}
    for _attempt in range(6):
        clock.advance(11)
        assert bridge.deliver_once() is False
        assert bridge.trade_inbox_status() == {"state": "offline", "queued": 2, "attention": 0}
    assert all(row["attempts"] == 0 for row in case.rows("middle_platform_source_outbox"))
    assert not case.receipts and len(calls) == 8 and all(payload["type"] == "scrm.handoff.probe" for payload in calls)

    network.update(available=True, drop_receipt=True)
    clock.advance(11)
    assert bridge.deliver_once() is True
    assert bridge.trade_inbox_status() == {"state": "offline", "queued": 2, "attention": 0}
    assert len(case.receipts) == 1 and case.receipts[0]["status"] == "accepted"
    clock.advance(11)
    bridge = worker()
    assert bridge.trade_inbox_status() == {"state": "unknown", "queued": 2, "attention": 0}
    assert bridge.deliver_once() is True and bridge.deliver_once() is True and bridge.deliver_once() is False
    assert bridge.trade_inbox_status() == {"state": "online", "queued": 0, "attention": 0}
    for row in case.rows("middle_platform_source_outbox"):
        event_id = row["event_id"]
        accepted = service.store.event_record(event_id)
        assert json.loads(row["payload_json"]) == accepted["payload"] == {**original[event_id], "delivery_mode": "recovery"}
        assert row["status"] == "accepted"
    assert [receipt["status"] for receipt in case.receipts] == ["accepted", "duplicate", "accepted"]
    recovered_batches = {receipt["batch_id"] for receipt in case.receipts}
    source = case.trade.token("api")
    replay = next(iter(original.values()))
    assert case.trade.client.post("/api/events", json=replay, headers=source).json["status"] == "duplicate"
    assert service.store.event_record(replay["event_id"])["payload"]["delivery_mode"] == "recovery"
    edited = {**replay, "occurred_at": replay["occurred_at"] + 1}
    assert case.trade.client.post("/api/events", json=edited, headers=source).status_code == 409

    clock.advance(1)
    delayed = callback("930004", second["data"]["send_time"] + 1, text=notice)
    assert case.submit(delayed) == (200, b"ok")
    assert bridge.deliver_once() is True
    delayed_receipt = case.receipts[-1]
    delayed_event = service.store.event_record(delayed_receipt["event_id"])["payload"]
    assert delayed_event["delivery_mode"] == "recovery"
    original[delayed_event["event_id"]] = delayed_event
    recovered_batches.add(delayed_receipt["batch_id"])

    clock.advance(1)
    assert case.submit(callback("930003", int(clock()), text="恢复后的新消息")) == (200, b"ok")
    assert bridge.deliver_once() is True
    fresh_receipt = case.receipts[-1]
    assert fresh_receipt["batch_id"] not in recovered_batches
    fresh_event = service.store.event_record(fresh_receipt["event_id"])["payload"]
    assert "delivery_mode" not in fresh_event
    original[fresh_event["event_id"]] = fresh_event
    clock.advance(service.settings.batch_seconds + 1)
    assert case.trade.worker()["outcome"] == "done"
    assert all(batch["state"] == "processed" for batch in service.store.list("batch"))
    assert all(action["state"] == "cancelled" and action["outcome"]["reason"] == "wecom_recovery_no_send"
               for action in service.store.actions() if action["kind"] == "message")
    assert any(action["kind"] == "message" for action in service.store.actions())
    assert not case.rows("middle_platform_outbound")

    frontend = case.workbench_app(tmp_path / "recovery-workbench").test_client()
    assert frontend.post("/api/session", json={"username": "operator", "password": "isolated-q13-operator-fixture"}).status_code == 200
    state = frontend.get("/api/state").json
    assert state["readiness"]["sending_enabled"] is True
    assert {item["id"]: (item["text"], item["at"]) for item in state["messages"]} == {
        event_id: (event["content"]["text"], event["occurred_at"]) for event_id, event in original.items()}
    demand, = state["demands"]
    assert demand["filters"] == {"model": "15 Pro", "capacity": "256G"} and demand["quantity"] == 1
    clock.advance(31)
    assert bridge.trade_inbox_status()["state"] == "unknown"


def test_wecom_posting_evidence_distinguishes_group_echo_from_quote(wecom_workbench):
    case, _patch = wecom_workbench
    case.scrm.CONFIG.update(MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous", MIDDLE_PLATFORM_WECOM_SENDER="",
                            MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="", MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED=True)
    clock = case.trade.clock
    offer = "出售 iPhone 15 Pro 256G 1 台 https://short.example/test-phone"

    def receive(message_id, text, **metadata):
        clock.advance(1)
        sample = callback(message_id, int(clock()), text=text)
        sample["data"].update(metadata)
        assert case.submit(sample) == (200, b"ok")
        assert case.deliver_once() is True
        receipt = case.receipts[-1]
        event = case.trade.store.event_record(receipt["event_id"])["payload"]
        assert (event["message_id"], event["group_id"], event["content"]["text"]) == (message_id, GROUP, text)
        return event["content"]["wecom_posting"]

    assert receive("920001", offer, reply_conversation_id=GROUP, clientMsgId=921001) == {"quote_status": "none"}
    assert receive("920002", offer) == {"quote_status": "none"}

    quote = {"fields": [{"number": 2, "utf8": "921001"}], "display_text": "1"}
    assert receive("920003", "1", reply_conversation_id=GROUP, quote=quote) == {
        "quote_status": "linked", "quoted_message_id": "920001", "reply_text": "1",
    }
    for index, (text, metadata) in enumerate((
        (offer, {"reply_conversation_id": GROUP, "quote": None}),
        (offer, {"reply_conversation_id": GROUP, "quote": {}}),
        (offer, {"reply_conversation_id": "R:fixture-other-group"}),
        (offer, {"reply_conversation_id": "R:fixture-other-group", "quote": quote}),
        (offer, {"reply_conversation_id": ""}),
        (offer, {"reply_conversation_id": None}),
        (offer, {"reply_conversation_id": 0}),
        (" 1 ", {"reply_conversation_id": GROUP}),
        ("１", {"reply_conversation_id": GROUP}),
        ("一", {"reply_conversation_id": GROUP}),
    ), start=920004):
        assert receive(str(index), text, **metadata)["quote_status"] == "unavailable"


def exercise_ingress(case, patch, directory):
    now = int(case.trade.clock())
    sample = callback("900001", str(now))
    assert case.submit(sample)[0] == 200
    case.legacy.assert_not_called()
    case.legacy_needs.assert_not_called()
    source, = case.rows("middle_platform_source_outbox")
    raw, = case.rows("messages")
    assert json.loads(raw["raw_json"]) == sample
    assert source["status"] == "pending" and source["attempts"] == 0
    assert not case.receipts and not case.trade.store.list("demand")
    envelope = json.loads(source["payload_json"])
    assert (envelope["type"], envelope["direction"], envelope["group_id"], envelope["conversation_id"]) == (
        "wechat.message", "in", GROUP, GROUP)
    assert (envelope["binding_id"], envelope["account_id"], envelope["sender_id"], envelope["occurred_at"]) == (
        BINDING, ACCOUNT, BUYER, now)
    assert envelope["content"] == {"text": TEXT, "media": []}

    assert case.deliver_once() is True
    receipt, = case.receipts
    assert (receipt["status"], receipt["event_id"], receipt["scope"]) == (
        "accepted", envelope["event_id"], case.trade.settings.scope)
    delivered, = case.rows("middle_platform_source_outbox")
    assert (delivered["status"], delivered["receipt_status"], delivered["attempts"]) == ("accepted", "accepted", 1)
    assert not case.trade.store.list("demand")
    case.trade.clock.advance(case.trade.service.settings.batch_seconds + 1)
    assert case.trade.worker()["outcome"] == "done"

    assert case.submit(sample)[0] == 200
    assert case.deliver_once() is False
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED", False)
    assert case.submit(sample)[0] == 200
    case.legacy.assert_not_called()
    assert case.scrm.recent_messages_for_context(GROUP) == []
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED", True)
    second = callback("900009", now)
    assert case.submit(second) == (200, b"ok")
    assert len(case.rows("messages")) == 2
    assert [item["content"] for item in case.scrm.recent_messages_for_context(GROUP)] == [TEXT]

    controls = [callback("900002", now, conversation="R:fixture-other-group"),
                callback("900003", case.start - 1), callback("900004", case.start),
                callback("900005", now, conversation="S:fixture-account_fixture-buyer"),
                callback("900006", now, sender="fixture-other-buyer"),
                callback("900007", now, text="求购 14 Pro 128G 2台"),
                callback("900008", now, text=TEXT + " "),
                callback("900010", now, sender=ACCOUNT)]
    for control in controls:
        assert case.submit(control)[0] == 200
    assert [call.args[0] for call in case.legacy.call_args_list] == [second, *controls]
    assert [call.args[0] for call in case.legacy_needs.call_args_list] == [second, *controls]
    assert len(case.rows("messages")) == len(controls) + 2
    assert case.rows("middle_platform_source_outbox") == [delivered]
    assert case.deliver_once() is False and len(case.receipts) == 1
    assert case.trade.worker()["outcome"] == "nothing"
    assert not case.rows("middle_platform_outbound")

    frontend = case.workbench_app(directory / "workbench").test_client()
    assert frontend.get("/api/state").status_code == 401
    assert b"/workbench-assets/app.js" in frontend.get("/ui").data
    assert frontend.get("/workbench-assets/app.js").status_code == 200
    login = frontend.post("/api/session", json={"username": "operator", "password": "isolated-q13-operator-fixture"})
    assert login.status_code == 200 and login.json["mode"] == "connected"
    response = frontend.get("/api/state")
    assert response.status_code == 200, response.get_json()
    state = response.get_json()
    assert state["connection"]["mode"] == "connected"
    assert state["readiness"]["sending_enabled"] is False
    computed, = state["demands"]
    message, = state["messages"]
    batch, = state["batches"]
    assert (message["text"], message["id"], message["group_id"], message["account_id"]) == (
        TEXT, envelope["event_id"], GROUP, ACCOUNT)
    assert batch["id"] == message["batch_id"] == receipt["batch_id"]
    assert computed["group_id"] == GROUP
    response = frontend.get("/api/matters/demand/" + computed["id"])
    assert response.status_code == 200, response.get_json()
    detail = response.get_json()
    assert detail["filters"] == {"model": "15 Pro", "capacity": "256G"}
    assert detail["quantity"] == 1
    recognition = case.trade.store.get("batch", batch["id"])["recognition"]
    assert detail["source_batches"] == [{"batch_id": batch["id"], "events": [envelope],
                                        "original_recognition": recognition, "effective_recognition": recognition,
                                        "identity_mapping": {"basis": "adapter_approved_mapping", "group_id": GROUP,
                                            "merchant_id": BUYER, "scope": case.trade.settings.scope, "sender_id": BUYER}}]
    return detail


@pytest.mark.parametrize("control,expected_status,expected_error", [
    ("receiver", 403, "middle_platform_wecom_account_mismatch"),
    ("client", 403, "middle_platform_wecom_account_mismatch"),
    ("missing_runtime_file", 503, "middle_platform_wecom_handoff_failed"),
])
def test_wecom_mismatched_or_unverified_binding_is_not_accepted(wecom_workbench, tmp_path,
                                                               control, expected_status, expected_error):
    case, patch = wecom_workbench
    sample = callback("900001", int(case.trade.clock()))
    if control == "receiver":
        sample["data"]["receiver"] = "fixture-other-account"
    elif control == "client":
        sample["client"] = CLIENT + 1
    else:
        patch.setenv("SCRM_CLIENT_STATE_FILE", str(tmp_path / "missing-runtime-client.json"))
    status, body = case.submit(sample)
    assert status == expected_status and json.loads(body) == {"error": expected_error}
    case.legacy.assert_not_called()
    case.legacy_needs.assert_not_called()
    assert not case.rows("messages") and not case.rows("middle_platform_source_outbox") and not case.receipts


def test_wecom_legacy_history_cannot_be_backfilled_by_replay(wecom_workbench):
    case, patch = wecom_workbench
    original = callback("900001", case.start - 1)
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED", False)
    assert case.submit(original)[0] == 200
    raw, = case.rows("messages")
    assert json.loads(raw["raw_json"]) == original
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED", True)
    assert case.submit(original)[0] == 200
    assert case.submit(callback("900001", int(case.trade.clock())))[0] == 200
    assert case.rows("messages") == [raw]
    assert not case.rows("middle_platform_source_outbox")
    assert case.deliver_once() is False and not case.receipts
    assert not case.trade.store.list("demand")


def test_wecom_concurrent_new_ids_cannot_exceed_one_sample(wecom_workbench):
    case, patch = wecom_workbench
    timestamp = int(case.trade.clock())
    samples = [callback("900001", timestamp), callback("900002", timestamp)]
    ready = Barrier(len(samples), timeout=10)

    def submit_together(sample):
        ready.wait()
        return case.submit(sample)

    with ThreadPoolExecutor(max_workers=len(samples)) as pool:
        responses = list(pool.map(submit_together, samples))
    assert responses == [(200, b"ok"), (200, b"ok")]
    row, = case.rows("middle_platform_source_outbox")
    assert {record["server_id"]: json.loads(record["raw_json"]) for record in case.rows("messages")} == {
        sample["data"]["server_id"]: sample for sample in samples}
    winner, = [sample for sample in samples if sample["data"]["server_id"] == row["message_id"]]
    loser, = [sample for sample in samples if sample is not winner]
    case.legacy.assert_called_once_with(loser)
    case.legacy_needs.assert_called_once_with(loser)
    assert case.submit(winner) == (200, b"ok")
    case.legacy.assert_called_once_with(loser)
    case.legacy_needs.assert_called_once_with(loser)
    assert not case.receipts
    assert case.deliver_once() is True and case.deliver_once() is False
    case.trade.clock.advance(case.trade.service.settings.batch_seconds + 1)
    assert case.trade.worker()["outcome"] == "done"

    fresh_time = int(case.trade.clock())
    patch.setitem(case.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_START_AT", fresh_time - 1)
    newer = callback("900003", fresh_time)
    assert case.submit(newer) == (200, b"ok")
    assert case.submit(winner) == (200, b"ok")
    assert len(case.rows("messages")) == 3 and len(case.rows("middle_platform_source_outbox")) == 1
    assert case.deliver_once() is False and len(case.receipts) == 1
    assert len(case.trade.store.list("demand")) == 1
    assert [call.args[0] for call in case.legacy.call_args_list] == [loser, newer]
    assert [call.args[0] for call in case.legacy_needs.call_args_list] == [loser, newer]


def test_wecom_selected_source_write_failure_rolls_back_without_legacy(wecom_workbench):
    case, _patch = wecom_workbench
    with closing(case.scrm.db_connect()) as connection, connection:
        connection.execute("CREATE TRIGGER isolated_write_failure BEFORE INSERT ON middle_platform_source_outbox "
                           "BEGIN SELECT RAISE(ABORT, 'isolated_sql_failure_detail'); END")
    status, body = case.submit(callback("900001", int(case.trade.clock())))
    assert status == 503
    assert b"isolated_sql_failure_detail" not in body and TEXT.encode() not in body
    case.legacy.assert_not_called()
    case.legacy_needs.assert_not_called()
    assert not case.rows("messages") and not case.rows("middle_platform_source_outbox")
    assert not case.receipts and not case.trade.store.list("demand")
