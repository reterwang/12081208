"""Connected notification acceptance through the standard full business entry."""

from contextlib import contextmanager
from dataclasses import replace
import io
import json
from pathlib import Path
import socket
import threading
import time
import urllib.parse
import urllib.request

import pytest

from middle_platform.config import Settings
from middle_platform.server import create_app
from middle_platform.workbench import create_app as create_workbench
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, GROUP, TEXT, callback, wecom_workbench


SCOPE = "e2e-connected-notifications"
SOURCE_ORIGIN = "http://127.0.0.1:19822"
FEISHU_ORIGIN = "https://open.feishu.cn"
USERS = {"admin": {"password": "synthetic-notifications-admin", "role": "admin"},
         "operator": {"password": "synthetic-notifications-operator", "role": "operator"}}


class NotificationClock:
    def __init__(self):
        self.timestamp = time.time()
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.timestamp

    def advance(self, seconds):
        with self.lock:
            self.timestamp += seconds
            return self.timestamp


class NotificationResponse(io.BytesIO):
    def __init__(self, status, payload):
        super().__init__(payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8"))
        self.status = status

    def getcode(self):
        return self.status


class NotificationTransport:
    def __init__(self):
        self.case = None
        self.calls = []
        self.lock = threading.Lock()
        self.auth = (200, {"code": 0, "tenant_access_token": "synthetic-notification-token", "expire": 7200})
        self.message = (200, {"code": 0, "data": {"message_id": "om_synthetic_notification"}})

    def open(self, request, timeout=None):
        parsed = urllib.parse.urlsplit(request.full_url)
        payload = json.loads(request.data) if request.data else None
        with self.lock:
            self.calls.append({"url": request.full_url, "method": request.get_method(), "payload": payload})
        if request.full_url.startswith(SOURCE_ORIGIN + "/"):
            with self.case.source_lock:
                response = self.case.source_client.open(
                    parsed.path + ("?" + parsed.query if parsed.query else ""), method=request.get_method(),
                    data=request.data, headers=dict(request.header_items()))
                if parsed.path == "/api/events" and response.status_code == 202:
                    self.case.receipts.append(response.json)
            return NotificationResponse(response.status_code, response.data)
        if parsed.netloc == "platform.notifications.invalid":
            assert request.get_method() == "POST"
            assert parsed.path == "/v1/trade/resolve-member"
            return NotificationResponse(200, {"merchant_id": "synthetic-merchant", "approved": True})
        if parsed.netloc == "model.notifications.invalid":
            assert request.get_method() == "POST"
            assert parsed.path == "/chat/completions"
            return NotificationResponse(200, {"choices": []})
        assert request.full_url.startswith(FEISHU_ORIGIN + "/open-apis/"), request.full_url
        assert request.get_method() == "POST"
        if parsed.path == "/open-apis/auth/v3/tenant_access_token/internal":
            result = self.auth
        else:
            assert parsed.path == "/open-apis/im/v1/messages" and parsed.query == "receive_id_type=chat_id"
            result = self.message
        if isinstance(result, BaseException):
            raise result
        return NotificationResponse(*result)

    def matching(self, path):
        with self.lock:
            return [entry for entry in self.calls if urllib.parse.urlsplit(entry["url"]).path == path]

    @property
    def sent(self):
        return self.matching("/open-apis/im/v1/messages")

    @property
    def tokens(self):
        return self.matching("/open-apis/auth/v3/tenant_access_token/internal")


class NotificationCase:
    def __init__(self, directory, patch, **overrides):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.clock = NotificationClock()
        self.source_lock = threading.RLock()
        self.transport = NotificationTransport()
        self.transport.case = self
        self.applications = []
        self.receipts = []
        self.callback_originals = []
        self.serial = 0
        credentials = {}
        for name in ("source", "internal", "operator", "platform", "model", "feishu"):
            filename = self.directory / (name + ".key")
            filename.write_text("synthetic-notifications-" + name + "-credential-0123456789", encoding="utf-8")
            credentials[name] = str(filename)
        self.settings = Settings(
            scope=SCOPE, data_dir=str(self.directory / "trade"),
            api_key_file=credentials["source"], internal_key_file=credentials["internal"],
            operator_key_file=credentials["operator"], platform_key_file=credentials["platform"],
            model_key_file=credentials["model"], feishu_secret_file=credentials["feishu"],
            platform_url="https://platform.notifications.invalid", model_url="https://model.notifications.invalid",
            model_name="synthetic-notifications-model", operator_id="synthetic-notifications-source-operator",
            feishu_app_id="cli_synthetic_notifications", feishu_chat_id="oc_synthetic_notifications",
            workbench_url="http://127.0.0.1:19823/ui", feishu_enabled=True,
            background_enabled=True, runtime_mode="full", runtime_source="synthetic", runtime_version="notifications-22",
            runtime_poll_seconds=0.04, batch_seconds=0, send_enabled=False, reply_planning_enabled=False)
        self.settings = replace(self.settings, **overrides)

        def reject_network(*arguments, **keywords):
            raise AssertionError("notification acceptance must not contact a real network")

        def transport_open(opener, request, timeout=None):
            return self.transport.open(request, timeout)

        patch.setattr(socket.socket, "connect", reject_network)
        patch.setattr(socket, "create_connection", reject_network)
        patch.setattr(urllib.request.OpenerDirector, "open", transport_open)
        self.start()
        self.workbench = create_workbench(
            self.directory / "connected", users=USERS, mode="connected", remote_url=SOURCE_ORIGIN,
            remote_username=self.settings.operator_id, remote_password_file=self.settings.operator_key_file,
            remote_timeout=2)
        self.workbench.config.update(TESTING=True)
        self.client = self.new_client()

    def start(self):
        self.application = create_app(self.settings, trade_adapters={"clock": self.clock})
        self.applications.append(self.application)
        self.application.config.update(TESTING=True)
        self.source_client = self.application.test_client()
        self.application.extensions["trade_service"].store.clock = self.clock
        self.application.extensions["notifications"].clock = self.clock

    def new_client(self, username="admin"):
        client = self.workbench.test_client()
        response = client.post("/api/session", json={"username": username, "password": USERS[username]["password"]})
        assert response.status_code == 200, response.text
        return client

    def state(self, client=None):
        response = (client or self.client).get("/api/workbench/state")
        assert response.status_code == 200, response.text
        return response.json

    def wait_for(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        observed = None
        while time.monotonic() < deadline:
            observed = self.state()
            if predicate(observed):
                return observed
            time.sleep(0.04)
        pytest.fail("notification behavior was not observed: " + json.dumps(observed, ensure_ascii=False))

    def ingest(self, identifier=None):
        self.serial += 1
        event = {"scope": self.settings.scope, "event_id": identifier or "notification-source-" + str(self.serial),
                 "type": "wechat.message", "direction": "in", "account_id": "synthetic-account",
                 "group_id": "synthetic-group", "conversation_id": "synthetic-group",
                 "sender_id": "synthetic-sender", "occurred_at": self.clock.advance(1),
                 "content": {"text": "请核对这条合成商户消息", "media": []}}
        return self.submit(event), event

    def submit(self, event):
        response = self.application.test_client().post(
            "/api/events", json=event,
            headers={"Authorization": "Bearer " + Path(self.settings.api_key_file).read_text(encoding="utf-8")})
        assert response.status_code == 202, response.text
        return response.json

    def ingest_callback(self, identifier=None, *, text=TEXT):
        self.serial += 1
        original = callback(identifier or "notification-callback-" + str(self.serial),
                            int(self.clock.advance(1)), text=text)
        assert self.source.submit(original) == (200, b"ok")
        self.callback_originals.append(original)
        pending, = [row for row in self.source.rows("middle_platform_source_outbox")
                    if row["message_id"] == original["data"]["server_id"]]
        assert pending["status"] == "pending" and pending["attempts"] == 0
        event = json.loads(pending["payload_json"])
        assert self.source.deliver_once() is True
        receipt, = [entry for entry in self.receipts if entry["event_id"] == event["event_id"]]
        assert receipt["status"] == "accepted" and receipt["batch_id"]
        return receipt, event

    def stop(self, application):
        for stop_key, thread_key in (("notification_stop", "notifications_thread"),
                                     ("business_poll_stop", "business_poll_thread")):
            if stop_key in application.extensions:
                application.extensions[stop_key].set()
                application.extensions[thread_key].join(timeout=4)
                assert not application.extensions[thread_key].is_alive()

    def restart(self, **overrides):
        self.close()
        self.clock.advance(1)
        self.settings = replace(self.settings, **overrides)
        self.start()

    def close(self):
        for application in reversed(self.applications):
            self.stop(application)


@contextmanager
def notification_case(directory, **overrides):
    with pytest.MonkeyPatch.context() as patch:
        case = NotificationCase(directory, patch, **overrides)
        try:
            yield case
        finally:
            case.close()


@contextmanager
def notification_callback_case(directory, source_fixture, **overrides):
    source, patch = source_fixture
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    route = {"scope": overrides.get("scope", SCOPE), "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    routes_file = directory / "trusted-routes.json"
    routes_file.write_text(json.dumps([{"route": route, "name": "Synthetic notification source group"}]), encoding="utf-8")
    settings = {"wecom_group_mode": "production", "wecom_group_routes_file": str(routes_file), **overrides}
    with notification_case(directory, **settings) as case:
        case.source = source
        patch.setattr(source.scrm, "now_ts", case.clock)
        patch.setenv("MIDDLE_PLATFORM_API_KEY", Path(case.settings.api_key_file).read_text(encoding="utf-8"))
        patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
        for name, value in {
            "MIDDLE_PLATFORM_SCOPE": case.settings.scope, "MIDDLE_PLATFORM_URL": SOURCE_ORIGIN,
            "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous", "MIDDLE_PLATFORM_WECOM_SENDER": "",
            "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "", "MIDDLE_PLATFORM_WECOM_START_AT": int(case.clock()) - 10,
        }.items():
            patch.setitem(source.scrm.CONFIG, name, value)
        whitelist_path = "/api/workbench/wecom-group-whitelist"
        current = case.client.get(whitelist_path).json
        csrf = case.client.get("/api/session").json["csrf"]
        saved = case.client.put(whitelist_path, headers={"X-CSRF-Token": csrf}, json={
            "expected_version": current["version"], "route_revision": current["route_revision"],
            "selections": [{"route": route, "category": "production"}]})
        assert saved.status_code == 200, saved.text
        assert source.scrm.middle_platform_bridge().trade_inbox_active() is True
        assert source.deliver_once() is False
        yield case


@pytest.fixture
def notifications(tmp_path):
    with notification_case(tmp_path) as case:
        yield case


def test_persistent_callback_reaches_standard_full_notification_and_connected_evidence(wecom_workbench, tmp_path):
    with notification_callback_case(tmp_path / "notifications", wecom_workbench) as case:
        receipt, event = case.ingest_callback()
        observed = case.wait_for(lambda state: any(action["state"] == "submitted" for action in state["notification_delivery"]))
        issue, = observed["issues"]
        action, = observed["notification_delivery"]
        raw, = case.source.rows("messages")
        outbox, = case.source.rows("middle_platform_source_outbox")
        assert json.loads(raw["raw_json"]) == case.callback_originals[0]
        assert json.loads(outbox["payload_json"]) == event
        assert (outbox["status"], outbox["receipt_status"], outbox["attempts"]) == ("accepted", "accepted", 1)
        assert (outbox["event_id"], outbox["message_id"]) == (event["event_id"], raw["server_id"])
        assert event["content"]["text"] == TEXT and "delivery_mode" not in event
        assert issue["state"] == "open" and issue["reason"] == "integration_unavailable"
        assert issue["subject_id"] == receipt["batch_id"] and issue["evidence_ids"] == [event["event_id"]]
        assert action["payload"]["issue_id"] == issue["id"]
        assert action["payload"]["issue_version"] == issue["_version"]
        assert action["attempts"] == 1 and action["outcome"]["api_accepted"] is True
        assert action["outcome"]["receiver_visible"] is False and action["outcome"]["read"] is False
        detail = case.client.get("/api/matters/issue/" + issue["id"])
        assert detail.status_code == 200 and detail.json["_version"] == issue["_version"]
        assert detail.json["source_batches"][0]["events"] == [event]
        assert observed["connection"]["mode"] == "connected"
        assert observed["readiness"]["runtime"]["mode"] == "full"
        assert observed["readiness"]["runtime"]["source"] == "synthetic"
        assert len(case.transport.sent) == 1 and len(case.transport.tokens) == 1
        assert "#issue=" + issue["id"] in case.transport.sent[0]["payload"]["content"]
        assert case.source.rows("middle_platform_outbound") == []
        case.source.legacy.assert_not_called()
        case.source.legacy_needs.assert_not_called()


def test_standard_full_background_submits_the_issue_and_connected_reads_safe_receipt(notifications):
    case = notifications
    receipt, event = case.ingest()
    observed = case.wait_for(lambda state: any(action["state"] == "submitted" for action in state["notification_delivery"]))
    issue, = observed["issues"]
    action, = observed["notification_delivery"]
    assert issue["state"] == "open" and issue["reason"] == "integration_unavailable"
    assert issue["subject_id"] == receipt["batch_id"] and issue["evidence_ids"] == [event["event_id"]]
    assert action["payload"] == {"scope": case.settings.scope, "issue_id": issue["id"],
                                 "issue_version": issue["_version"], "reason": "integration_unavailable", "state": "open"}
    assert action["subject"] == issue["id"] and action["attempts"] == 1
    assert action["outcome"]["reason"] == "feishu_api_accepted"
    assert action["outcome"]["message_id"] == "om_synthetic_notification"
    assert action["outcome"]["api_accepted"] is True
    assert action["outcome"]["receiver_visible"] is False and action["outcome"]["read"] is False
    notice, = [entry for entry in observed["notifications"] if entry["kind"] == "issue"]
    assert notice["subject_id"] == issue["id"] and notice["state"] == "open"
    detail = case.client.get("/api/matters/issue/" + issue["id"])
    assert detail.status_code == 200 and detail.json["_version"] == action["payload"]["issue_version"]
    assert detail.json["source_batches"][0]["events"][0]["event_id"] == event["event_id"]
    runtime = observed["readiness"]["runtime"]
    assert runtime["mode"] == "full" and runtime["source"] == "synthetic"
    assert runtime["modules"]["notifications"]["switch_on"] is True
    assert runtime["modules"]["notifications"]["missing"] == []
    assert runtime["runners"]["notifications"]["last_finished_at"]
    assert runtime["runners"]["business_poll"]["last_finished_at"]
    assert len(case.transport.sent) == 1 and len(case.transport.tokens) == 1
    sent = case.transport.sent[0]["payload"]
    assert sent["receive_id"] == "oc_synthetic_notifications" and sent["msg_type"] == "interactive"
    assert "#issue=" + issue["id"] in sent["content"]
    assert event["content"]["text"] not in sent["content"]
    persisted = json.dumps(observed)
    assert "synthetic-notification-token" not in persisted
    assert Path(case.settings.feishu_secret_file).read_text(encoding="utf-8") not in persisted


@pytest.mark.parametrize("overrides,switch_on,missing", [
    ({"feishu_enabled": False}, False, []),
    ({"feishu_chat_id": ""}, True, ["notification_destination"]),
])
def test_disabled_or_missing_destination_keeps_site_issue_and_never_attempts_delivery(tmp_path, overrides, switch_on, missing):
    with notification_case(tmp_path, **overrides) as case:
        case.ingest()
        checkpoint = time.time()
        observed = case.wait_for(lambda state: state["notification_delivery"] and
            state["readiness"]["runtime"]["runners"]["notifications"].get("last_finished_at", 0) >= checkpoint)
        issue, = observed["issues"]
        action, = observed["notification_delivery"]
        assert issue["state"] == "open"
        assert action["state"] == "queued" and action["attempts"] == 0 and action["outcome"] == {}
        assert action["payload"]["issue_id"] == issue["id"]
        assert action["payload"]["issue_version"] == issue["_version"]
        assert any(item["subject_id"] == issue["id"] and item["state"] == "open" for item in observed["notifications"])
        module = observed["readiness"]["runtime"]["modules"]["notifications"]
        assert module["switch_on"] is switch_on and module["missing"] == missing
        assert case.transport.sent == [] and case.transport.tokens == []


def test_token_failure_has_only_three_automatic_attempts_with_recorded_backoff(notifications):
    case = notifications
    case.transport.auth = TimeoutError("synthetic-notification-token")
    case.ingest()
    first = case.wait_for(lambda state: any(action["attempts"] == 1 for action in state["notification_delivery"]))
    action, = first["notification_delivery"]
    assert action["state"] == "queued" and action["outcome"]["retryable"] is True
    assert action["outcome"]["definitely_not_sent"] is True
    assert action["outcome"]["reason"] == "feishu_transport_unconfirmed"
    assert action["due_at"] == action["outcome"]["retry_at"] == case.clock() + 5
    assert len(case.transport.tokens) == 1 and case.transport.sent == []
    checkpoint = time.time()
    case.clock.advance(4)
    before_due = case.wait_for(lambda state:
        state["readiness"]["runtime"]["runners"]["notifications"].get("last_finished_at", 0) >= checkpoint)
    assert before_due["notification_delivery"][0]["attempts"] == 1
    case.clock.advance(1)
    second = case.wait_for(lambda state: state["notification_delivery"][0]["attempts"] == 2)
    action = second["notification_delivery"][0]
    assert action["state"] == "queued" and action["due_at"] == case.clock() + 10
    case.clock.advance(10)
    exhausted = case.wait_for(lambda state: state["notification_delivery"][0]["state"] == "failed")
    action = exhausted["notification_delivery"][0]
    assert action["attempts"] == 3 and action["outcome"]["reason"] == "feishu_retry_limit"
    assert action["outcome"]["retryable"] is False and action["outcome"]["definitely_not_sent"] is True
    checkpoint = time.time()
    case.clock.advance(100)
    final = case.wait_for(lambda state:
        state["readiness"]["runtime"]["runners"]["notifications"].get("last_finished_at", 0) >= checkpoint)
    assert final["notification_delivery"][0]["attempts"] == 3
    assert len(case.transport.tokens) == 3 and case.transport.sent == []
    assert final["issues"][0]["state"] == "open"


@pytest.mark.parametrize("response,expected,reason,definitely_not_sent", [
    ((403, {"code": 230013, "msg": "synthetic-notification-token"}),
     "blocked", "feishu_send_rejected", True),
    (TimeoutError("synthetic-notification-token"), "unknown", "feishu_transport_unconfirmed", False),
    ((200, {"code": 0, "data": {"message_id": "om_synthetic_notification"}}),
     "submitted", "feishu_api_accepted", False),
])
def test_message_outcome_survives_restart_without_automatic_resubmission(
        notifications, response, expected, reason, definitely_not_sent):
    case = notifications
    case.transport.message = response
    receipt, event = case.ingest()
    observed = case.wait_for(lambda state: any(action["state"] == expected for action in state["notification_delivery"]))
    action, = observed["notification_delivery"]
    assert action["attempts"] == 1
    assert action["outcome"]["reason"] == reason
    assert action["outcome"]["definitely_not_sent"] is definitely_not_sent
    assert action["outcome"]["retryable"] is False
    assert action["outcome"]["api_accepted"] is (expected == "submitted")
    assert action["outcome"]["receiver_visible"] is False and action["outcome"]["read"] is False
    if expected == "blocked":
        assert action["outcome"]["http_status"] == 403 and action["outcome"]["api_code"] == 230013
    assert "synthetic-notification-token" not in json.dumps(observed)
    case.restart()
    case.clock.advance(1000)
    replay = case.submit(event)
    assert replay["status"] == "duplicate" and replay["batch_id"] == receipt["batch_id"]
    checkpoint = time.time()
    reopened = case.wait_for(lambda state:
        state["readiness"]["runtime"]["runners"]["notifications"].get("last_finished_at", 0) >= checkpoint)
    persisted, = reopened["notification_delivery"]
    assert persisted["action_key"] == action["action_key"] and persisted["state"] == expected
    assert persisted["attempts"] == 1 and persisted["payload"] == action["payload"]
    assert len(case.transport.sent) == 1 and len(case.transport.tokens) == 1
    assert reopened["issues"][0]["state"] == "open"


def test_two_standard_background_runtimes_and_duplicate_ingress_submit_only_once(notifications):
    case = notifications
    case.start()
    receipt, event = case.ingest()
    assert case.submit(event)["status"] == "duplicate"
    observed = case.wait_for(lambda state: any(action["state"] == "submitted" for action in state["notification_delivery"]))
    checkpoint = time.time()
    settled = case.wait_for(lambda state:
        state["readiness"]["runtime"]["runners"]["notifications"].get("last_finished_at", 0) >= checkpoint)
    issue, = settled["issues"]
    action, = settled["notification_delivery"]
    assert issue["subject_id"] == receipt["batch_id"]
    assert action["action_key"] == observed["notification_delivery"][0]["action_key"]
    assert action["attempts"] == 1 and action["state"] == "submitted"
    assert len(case.transport.sent) == 1 and len(case.transport.tokens) == 1


def test_restarting_with_notifications_enabled_cancels_the_old_unattempted_queue(tmp_path):
    with notification_case(tmp_path, feishu_enabled=False) as case:
        case.ingest()
        queued = case.wait_for(lambda state: bool(state["notification_delivery"]))
        old, = queued["notification_delivery"]
        assert old["state"] == "queued" and old["attempts"] == 0
        case.restart(feishu_enabled=True)
        observed = case.wait_for(lambda state: state["notification_delivery"][0]["state"] == "cancelled")
        cancelled, = observed["notification_delivery"]
        assert cancelled["action_key"] == old["action_key"] and cancelled["attempts"] == 0
        assert cancelled["outcome"]["reason"] == "runtime_trigger_not_current"
        assert cancelled["outcome"]["definitely_not_sent"] is True
        assert observed["issues"][0]["state"] == "open"
        assert any(item["subject_id"] == old["subject"] for item in observed["notifications"])
        assert case.transport.sent == [] and case.transport.tokens == []


def test_reopened_issue_keeps_each_delivery_bound_to_its_original_issue_version(notifications):
    case = notifications
    case.ingest()
    initial = case.wait_for(lambda state: any(action["state"] == "submitted" for action in state["notification_delivery"]))
    issue, = initial["issues"]
    previous, = initial["notification_delivery"]
    subject = case.client.get("/api/matters/batch/" + issue["subject_id"])
    assert subject.status_code == 200
    session = case.client.get("/api/session").json
    reviewed = case.client.post(
        "/api/matters/issue/" + issue["id"] + "/decisions",
        headers={"X-CSRF-Token": session["csrf"]},
        json={"decision": "continue", "subject_decision": "continue", "expected_version": issue["_version"],
              "subject_expected_version": subject.json["_version"], "reason": "重新核对合成消息的识别依据"})
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json["state"] == "resolved"
    observed = case.wait_for(lambda state: len(state["notification_delivery"]) == 2 and all(
        action["state"] == "submitted" for action in state["notification_delivery"]))
    current, = observed["issues"]
    versions = {action["payload"]["issue_version"]: action for action in observed["notification_delivery"]}
    assert current["id"] == issue["id"] and current["state"] == "open" and current["_version"] > issue["_version"]
    assert set(versions) == {issue["_version"], current["_version"]}
    assert versions[issue["_version"]]["action_key"] == previous["action_key"]
    assert versions[current["_version"]]["action_key"] != previous["action_key"]
    assert all(action["payload"]["issue_id"] == issue["id"] for action in versions.values())
    assert len(case.transport.sent) == 2
    assert len({entry["payload"]["uuid"] for entry in case.transport.sent}) == 2
