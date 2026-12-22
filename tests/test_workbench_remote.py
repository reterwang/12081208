"""Loopback-only transport acceptance for the connected workbench runtime."""
import copy
import json
import socket
import threading
import urllib.error
import urllib.request
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

import middle_platform.workbench_remote as workbench_remote
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.store import TradeConflict
from middle_platform.workbench_remote import BRIDGE_PREFIX, WorkbenchRemoteRuntime


ADMIN = {"id": "local-admin", "name": "本地管理员", "role": "admin"}
OPERATOR = {"id": "local-operator", "name": "本地运营", "role": "operator"}
PASSWORD = "file-only-test-password"
BUYER_TOKEN = "private-buyer-test-token"


class Platform:
    def __init__(self):
        self.requests = []
        self.responses = defaultdict(deque)
        self.logins = 0

    def respond(self, method, path, status, body=None, headers=None):
        self.responses[(method, path)].append((status, body, headers or {}))


@pytest.fixture(autouse=True)
def loopback_only(monkeypatch):
    original = socket.create_connection

    def connect(address, *arguments, **keywords):
        assert address[0] in {"127.0.0.1", "::1", "localhost"}, "test attempted non-loopback networking"
        return original(address, *arguments, **keywords)

    monkeypatch.setattr(socket, "create_connection", connect)


@pytest.fixture
def platform():
    state = Platform()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *arguments):
            pass

        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request()

        def do_PUT(self):
            self.handle_request()

        def handle_request(self):
            size = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(size) if size else b""
            payload = json.loads(raw) if raw else None
            state.requests.append({"method": self.command, "path": self.path, "payload": payload,
                                   "headers": dict(self.headers)})
            planned = state.responses[(self.command, self.path)]
            if planned:
                status, body, headers = planned.popleft()
            elif self.path == "/api/session" and self.command == "POST":
                state.logins += 1
                assert payload == {"username": "upstream-operator", "password": PASSWORD}
                status = 200
                body = {"authenticated": True, "operator": "upstream-operator", "csrf": "csrf-" + str(state.logins)}
                headers = {"Set-Cookie": "bridge_session=session-" + str(state.logins) + "; HttpOnly; Path=/"}
            elif self.path == BRIDGE_PREFIX + "/state":
                status, headers = 200, {}
                body = {"mode": "simulation", "synthetic": True, "operator": "upstream-operator", "demands": [],
                        "connection": {"mode": "upstream", "components": {"runtime": "ready"}}}
            else:
                status, body, headers = 200, {"accepted": True}, {}
            encoded = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(encoded)
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()
    state.url = "http://127.0.0.1:" + str(server.server_port)
    yield state
    server.shutdown()
    server.server_close()
    worker.join(timeout=2)


@pytest.fixture
def runtime(platform, tmp_path):
    password_file = tmp_path / "upstream-password.txt"
    password_file.write_text(PASSWORD + "\n", encoding="utf-8")
    return WorkbenchRemoteRuntime(tmp_path / "unused-data", base_url=platform.url, username="upstream-operator",
                                  password_file=password_file, timeout=2)


def bridge_requests(platform, path=None):
    return [record for record in platform.requests
            if record["path"].startswith(BRIDGE_PREFIX) and (path is None or record["path"] == BRIDGE_PREFIX + path)]


def test_snapshot_keeps_upstream_truth_and_exposes_only_safe_connection_metadata(runtime, platform, tmp_path):
    result = runtime.snapshot(OPERATOR)
    assert runtime.mode == "connected"
    assert result["operator"] == OPERATOR
    assert result["mode"] == "simulation"
    assert result["synthetic"] is True
    assert result["connection"] == {"mode": "connected", "base_url": platform.url, "components": {"runtime": "ready"}}
    assert PASSWORD not in json.dumps(result)
    assert "upstream-operator" not in json.dumps(result)
    assert not (tmp_path / "unused-data").exists()
    assert [record["path"] for record in platform.requests] == ["/api/session", BRIDGE_PREFIX + "/state"]


def test_session_cookie_and_csrf_stay_inside_runtime(runtime, platform):
    runtime.snapshot(OPERATOR)
    runtime.control({"paused": True, "reason": "测试"}, ADMIN)
    record = bridge_requests(platform, "/controls")[0]
    assert record["headers"]["Cookie"] == "bridge_session=session-1"
    assert record["headers"]["X-Csrf-Token"] == "csrf-1"
    assert record["headers"]["Content-Type"] == "application/json"
    assert "Authorization" not in record["headers"]
    assert PASSWORD not in json.dumps(bridge_requests(platform))
    assert platform.logins == 1


def test_wecom_reply_template_version_and_local_actor_cross_the_authenticated_bridge(runtime, platform):
    path = "/settings/wecom-reply-templates"
    route = BRIDGE_PREFIX + path
    templates = {"matched": "查到：{group_result}{other_result}。", "empty": "查数：{group_result}{other_result}。"}
    current = {**templates, "_version": 8}
    platform.respond("GET", route, 200, current)
    platform.respond("PUT", route, 409, {"error": PASSWORD})
    assert runtime.wecom_reply_templates() == current
    read = bridge_requests(platform, path)[0]
    assert read["method"] == "GET" and read["payload"] is None
    assert read["headers"]["Cookie"] == "bridge_session=session-1"
    assert "X-Csrf-Token" not in read["headers"]

    changed = {**templates, "matched": "已核对：{group_result}{other_result}。"}
    payload = {**changed, "expected_version": 7}
    before = copy.deepcopy(payload)
    forged = {**payload, "_operator": {"id": "forged", "role": "operator"}}
    forged_before = copy.deepcopy(forged)
    with pytest.raises(ValueError, match="local session"):
        runtime.save_wecom_reply_templates(forged, ADMIN)
    assert len(bridge_requests(platform, path)) == 1 and forged == forged_before
    with pytest.raises(TradeConflict) as caught:
        runtime.save_wecom_reply_templates(payload, ADMIN)
    assert PASSWORD not in str(caught.value)
    assert len(bridge_requests(platform, path)) == 2

    saved = {**changed, "_version": 9}
    platform.respond("PUT", route, 200, saved)
    assert runtime.save_wecom_reply_templates({**payload, "expected_version": current["_version"]}, ADMIN) == saved
    writes = bridge_requests(platform, path)[1:]
    assert [write["method"] for write in writes] == ["PUT", "PUT"]
    assert [write["payload"] for write in writes] == [
        {**changed, "expected_version": version, "_operator": {"id": ADMIN["id"], "role": "admin"}} for version in (7, 8)]
    assert all(write["headers"]["X-Csrf-Token"] == "csrf-1" for write in writes)
    assert all(write["headers"]["Cookie"] == "bridge_session=session-1" for write in writes)
    assert payload == before and platform.logins == 1


@pytest.mark.parametrize("method,arguments,path,payload", [
    ("detail", ("demand", "D01"), "/matters/demand/D01", None),
    ("decide", ("demand", "D01", {"decision": "continue"}, OPERATOR), "/matters/demand/D01/decisions",
     {"decision": "continue", "_operator": {"id": OPERATOR["id"], "role": "operator"}}),
    ("inspect_action", ("action01", {"reason": "核对"}, OPERATOR), "/matters/action/action01/inspect",
     {"reason": "核对", "_operator": {"id": OPERATOR["id"], "role": "operator"}}),
    ("control", ({"paused": True}, ADMIN), "/controls", {"paused": True, "_operator": {"id": ADMIN["id"], "role": "admin"}}),
    ("preview_policy", ({"values": {"batch_seconds": 40}},), "/policies/preview", {"values": {"batch_seconds": 40}}),
    ("save_policy", ({"values": {}}, ADMIN), "/policies", {"values": {}, "_operator": {"id": ADMIN["id"], "role": "admin"}}),
    ("directory_update", ("group", "G01", {"name": "群"}, ADMIN), "/directory/group/G01",
     {"name": "群", "_operator": {"id": ADMIN["id"], "role": "admin"}}),
    ("reset", ("empty", OPERATOR), "/simulation/scenes",
     {"scenario_id": "empty", "_operator": {"id": OPERATOR["id"], "role": "operator"}}),
    ("message", ({"text": "测试"},), "/simulation/messages", {"text": "测试"}),
    ("advance", (31,), "/simulation/advance", {"seconds": 31}),
    ("run", (), "/simulation/run", {}),
    ("catalog", ({"faults": {}},), "/simulation/catalog", {"faults": {}}),
    ("export", (), "/export", None),
    ("buyer_result", ("R01", "M01"), "/buyer/results/R01?viewer_id=M01", None),
    ("buyer_goods", ("P01", "M02"), "/buyer/goods/P01?viewer_id=M02", None),
])
def test_every_runtime_method_uses_the_bridge(runtime, platform, method, arguments, path, payload):
    before = copy.deepcopy(arguments)
    assert getattr(runtime, method)(*arguments) == {"accepted": True}
    record = bridge_requests(platform, path)[0]
    assert record["method"] == ("GET" if payload is None else "POST")
    assert record["payload"] == payload
    assert record["headers"]["Cookie"] == "bridge_session=session-1"
    if payload is not None:
        assert record["headers"]["X-Csrf-Token"] == "csrf-1"
    assert arguments == before
    assert platform.requests[0]["path"] == "/api/session"
    assert platform.requests[1]["path"] == BRIDGE_PREFIX + "/state"


def test_operator_payload_overrides_spoofed_identity_without_mutation(runtime, platform):
    payload = {"reason": "测试", "_operator": {"id": "forged", "role": "admin"}}
    original = copy.deepcopy(payload)
    runtime.decide("demand", "D01", payload, OPERATOR)
    assert bridge_requests(platform)[-1]["payload"]["_operator"] == {"id": OPERATOR["id"], "role": "operator"}
    assert payload == original


@pytest.mark.parametrize("method", ["message", "catalog", "preview_policy"])
def test_methods_without_operator_do_not_forward_forged_operator(runtime, platform, method):
    with pytest.raises(ValueError, match="local session"):
        getattr(runtime, method)({"_operator": {"id": "forged", "role": "admin"}})
    assert platform.requests == []


def test_path_segments_are_escaped_and_viewer_token_never_enters_url(runtime, platform):
    runtime.detail("de/mand", "需求/#?%")
    assert bridge_requests(platform)[-1]["path"] == BRIDGE_PREFIX + "/matters/de%2Fmand/%E9%9C%80%E6%B1%82%2F%23%3F%25"
    runtime.buyer_result("result/1", {"viewer_id": "M/01 ?", "credential": BUYER_TOKEN})
    record = bridge_requests(platform)[-1]
    assert record["path"].startswith(BRIDGE_PREFIX + "/buyer/results/result%2F1?")
    assert parse_qs(urlsplit(record["path"]).query) == {"viewer_id": ["M/01 ?"]}
    assert record["headers"]["Authorization"] == "Bearer " + BUYER_TOKEN
    assert BUYER_TOKEN not in record["path"]
    assert BUYER_TOKEN not in json.dumps(record["payload"])


def test_buyer_without_viewer_id_sends_only_bearer_and_still_logs_in(runtime, platform):
    runtime.buyer_goods("P01", {"viewer_id": None, "credential": BUYER_TOKEN})
    record = bridge_requests(platform)[-1]
    assert record["path"] == BRIDGE_PREFIX + "/buyer/goods/P01"
    assert record["headers"]["Authorization"] == "Bearer " + BUYER_TOKEN
    assert record["headers"]["Cookie"] == "bridge_session=session-1"
    assert platform.logins == 1


def test_explicit_401_reauthenticates_once_with_new_cookie_and_csrf(runtime, platform):
    platform.respond("POST", BRIDGE_PREFIX + "/controls", 401, {"error": PASSWORD})
    assert runtime.control({"paused": True}, ADMIN) == {"accepted": True}
    attempts = bridge_requests(platform, "/controls")
    assert len(attempts) == 2
    assert attempts[0]["headers"]["Cookie"] == "bridge_session=session-1"
    assert attempts[0]["headers"]["X-Csrf-Token"] == "csrf-1"
    assert attempts[1]["headers"]["Cookie"] == "bridge_session=session-2"
    assert attempts[1]["headers"]["X-Csrf-Token"] == "csrf-2"
    assert platform.logins == 2


def test_second_401_stops_without_third_login_or_write(runtime, platform):
    for attempt in range(2):
        platform.respond("POST", BRIDGE_PREFIX + "/controls", 401, {"error": PASSWORD})
    with pytest.raises(PermissionError, match="session authentication failed") as caught:
        runtime.control({"paused": True}, ADMIN)
    assert PASSWORD not in str(caught.value)
    assert platform.logins == 2
    assert len(bridge_requests(platform, "/controls")) == 2


@pytest.mark.parametrize("status,exception", [(400, ValueError), (422, ValueError), (403, PermissionError),
                                             (409, TradeConflict), (429, IntegrationUnavailable),
                                             (500, IntegrationUnavailable), (502, IntegrationUnavailable),
                                             (503, IntegrationUnavailable)])
def test_failed_write_never_resends_or_leaks_upstream_body(runtime, platform, status, exception):
    platform.respond("POST", BRIDGE_PREFIX + "/controls", status, {"error": PASSWORD + BUYER_TOKEN})
    with pytest.raises(exception) as caught:
        runtime.control({"paused": True}, ADMIN)
    assert PASSWORD not in str(caught.value)
    assert BUYER_TOKEN not in str(caught.value)
    assert platform.logins == 1
    assert len(bridge_requests(platform, "/controls")) == 1


@pytest.mark.parametrize("failure", [TimeoutError(PASSWORD), urllib.error.URLError(BUYER_TOKEN),
                                    ConnectionResetError(PASSWORD)])
def test_uncertain_write_network_failure_is_not_retried(runtime, platform, failure):
    runtime.snapshot(OPERATOR)
    runtime._opener.open = Mock(side_effect=failure)
    with pytest.raises(IntegrationUnavailable, match="inspect external state") as caught:
        runtime.control({"paused": True}, ADMIN)
    assert runtime._opener.open.call_count == 1
    assert PASSWORD not in str(caught.value)
    assert BUYER_TOKEN not in str(caught.value)
    assert platform.logins == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirects_are_never_followed_and_locations_do_not_leak(runtime, platform, status):
    platform.respond("POST", BRIDGE_PREFIX + "/controls", status, b"",
                     {"Location": "https://forbidden.invalid/" + PASSWORD})
    with pytest.raises(IntegrationUnavailable, match="redirects are not permitted") as caught:
        runtime.control({"paused": True}, ADMIN)
    assert PASSWORD not in str(caught.value)
    assert len(bridge_requests(platform, "/controls")) == 1
    assert platform.logins == 1


@pytest.mark.parametrize("body", [b"not JSON", b"[1,2]", b"null", b"{\"value\":NaN}", b"\xff", b"{\"ok\":false}"])
def test_invalid_write_response_is_not_retried(runtime, platform, body):
    platform.respond("POST", BRIDGE_PREFIX + "/controls", 200, body)
    with pytest.raises(IntegrationUnavailable):
        runtime.control({"paused": True}, ADMIN)
    assert len(bridge_requests(platform, "/controls")) == 1
    assert platform.logins == 1


def test_whitelist_probes_once_without_requesting_a_business_snapshot(runtime, platform):
    runtime.wecom_group_whitelist(OPERATOR)
    runtime.wecom_group_whitelist(OPERATOR)
    probes = bridge_requests(platform, "/state")
    assert len(probes) == 1 and probes[0]["headers"]["X-Workbench-Probe"] == "1"
    assert probes[0]["headers"]["Cookie"] == "bridge_session=session-1"
    assert runtime.snapshot(OPERATOR)["demands"] == []
    assert "X-Workbench-Probe" not in bridge_requests(platform, "/state")[-1]["headers"]


@pytest.mark.parametrize("path", ["/state", "/export"])
def test_snapshot_reads_have_a_separate_hard_limit(runtime, platform, monkeypatch, path):
    assert workbench_remote.MAX_SNAPSHOT_BYTES >= 70_000_000 > workbench_remote.MAX_RESPONSE_BYTES
    monkeypatch.setattr(workbench_remote, "MAX_RESPONSE_BYTES", 512)
    monkeypatch.setattr(workbench_remote, "MAX_SNAPSHOT_BYTES", 1024)
    for size in (1024, 1025):
        platform.respond("GET", BRIDGE_PREFIX + path, 200, b'{"records":[]}'.ljust(size))
    read = runtime.export if path == "/export" else lambda: runtime.snapshot(OPERATOR)
    assert read()["records"] == []
    with pytest.raises(IntegrationUnavailable, match="allowed size"):
        read()


def test_response_read_is_bounded_and_not_retried(runtime, platform, monkeypatch):
    monkeypatch.setattr(workbench_remote, "MAX_RESPONSE_BYTES", 512)
    platform.respond("POST", BRIDGE_PREFIX + "/controls", 200, b" " * 513)
    with pytest.raises(IntegrationUnavailable, match="allowed size"):
        runtime.control({"paused": True}, ADMIN)
    assert len(bridge_requests(platform, "/controls")) == 1


def test_absent_bridge_fails_before_write_without_local_fallback(runtime, platform):
    platform.respond("GET", BRIDGE_PREFIX + "/state", 404, {"error": PASSWORD})
    with pytest.raises(IntegrationUnavailable, match="workbench bridge is unavailable"):
        runtime.control({"paused": True}, ADMIN)
    assert bridge_requests(platform, "/controls") == []
    assert runtime._bridge_ready is False
    assert not hasattr(runtime, "sandbox")


def test_absent_bridge_is_not_reported_as_an_absent_object(runtime, platform):
    platform.respond("GET", BRIDGE_PREFIX + "/state", 404, b"legacy application")
    with pytest.raises(IntegrationUnavailable, match="workbench bridge is unavailable"):
        runtime.detail("demand", "D01")
    assert bridge_requests(platform, "/matters/demand/D01") == []


def test_verified_bridge_missing_object_maps_to_key_error(runtime, platform):
    platform.respond("GET", BRIDGE_PREFIX + "/matters/demand/D01", 404, {"error": PASSWORD})
    with pytest.raises(KeyError) as caught:
        runtime.detail("demand", "D01")
    assert PASSWORD not in str(caught.value)
    assert len(bridge_requests(platform, "/state")) == 1


@pytest.mark.parametrize("status", [401, 403, 404, 500])
def test_login_failure_never_probes_bridge_or_retries_login(runtime, platform, status):
    platform.respond("POST", "/api/session", status, {"error": PASSWORD})
    with pytest.raises((PermissionError, IntegrationUnavailable)) as caught:
        runtime.snapshot(OPERATOR)
    assert len(platform.requests) == 1
    assert bridge_requests(platform) == []
    assert PASSWORD not in str(caught.value)


@pytest.mark.parametrize("body", [{"authenticated": False, "csrf": "csrf"}, {"authenticated": True},
                                  {"authenticated": True, "csrf": "bad\r\ncsrf"}])
def test_invalid_login_response_is_not_used(runtime, platform, body):
    platform.respond("POST", "/api/session", 200, body)
    with pytest.raises(IntegrationUnavailable, match="authenticated session"):
        runtime.snapshot(OPERATOR)
    assert bridge_requests(platform) == []


def test_invalid_upstream_connection_status_fails_clearly(runtime, platform):
    platform.respond("GET", BRIDGE_PREFIX + "/state", 200, {"connection": "invalid"})
    with pytest.raises(IntegrationUnavailable, match="invalid connection status"):
        runtime.snapshot(OPERATOR)


def test_missing_password_file_fails_without_network(runtime, platform):
    runtime.password_file = runtime.password_file.with_name("does-not-exist.secret")
    with pytest.raises(IntegrationUnavailable, match="password file is unavailable") as caught:
        runtime.snapshot(OPERATOR)
    assert "does-not-exist" not in str(caught.value)
    assert platform.requests == []


def test_password_is_reread_only_from_file_on_reauthentication(runtime, platform):
    runtime.snapshot(OPERATOR)
    runtime.password_file.write_text("", encoding="utf-8")
    platform.respond("POST", BRIDGE_PREFIX + "/controls", 401, {})
    with pytest.raises(IntegrationUnavailable, match="password file is empty"):
        runtime.control({"paused": True}, ADMIN)
    assert platform.logins == 1
    assert len(bridge_requests(platform, "/controls")) == 1


@pytest.mark.parametrize("url", ["http://example.com", "http://192.168.1.2", "https://user:secret@example.com",
                                 "https://@example.com", "https://example.com/service", "https://example.com?key=secret",
                                 "https://example.com?", "https://example.com#secret", "https://example.com#",
                                 "https://example.com:bad", "http://127.0.0.1:0", "file:///secret", "",
                                 "https://example.com\\@127.0.0.1", "\nhttps://example.com", "https://exam\tple.com"])
def test_unsafe_base_urls_are_rejected_without_exposing_input(url, tmp_path):
    with pytest.raises(ValueError) as caught:
        WorkbenchRemoteRuntime(base_url=url, username="operator", password_file=tmp_path / "password")
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("url", ["http://localhost:19460/", "http://127.0.0.2:19460", "http://[::1]:19460",
                                 "http://[::ffff:127.0.0.1]:19460", "https://example.com:443/", "https://127.0.0.1"])
def test_safe_root_urls_are_accepted_without_connecting(url, tmp_path):
    runtime = WorkbenchRemoteRuntime(base_url=url, username="operator", password_file=tmp_path / "password")
    assert runtime.base_url == url.rstrip("/")


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), True, "20", 301])
def test_timeout_must_be_finite_and_bounded(timeout, tmp_path):
    with pytest.raises(ValueError, match="timeout"):
        WorkbenchRemoteRuntime(base_url="http://127.0.0.1", username="operator", password_file=tmp_path / "password",
                               timeout=timeout)


def test_environment_proxies_are_disabled(monkeypatch, tmp_path):
    monkeypatch.setenv("HTTP_PROXY", "http://untrusted.invalid:1234")
    monkeypatch.setenv("HTTPS_PROXY", "http://untrusted.invalid:1234")
    build_opener = urllib.request.build_opener
    recorded = []

    def capture(*handlers):
        recorded.extend(handlers)
        return build_opener(*handlers)

    monkeypatch.setattr(urllib.request, "build_opener", capture)
    WorkbenchRemoteRuntime(base_url="http://127.0.0.1", username="operator", password_file=tmp_path / "password")
    assert any(isinstance(handler, urllib.request.ProxyHandler) and handler.proxies == {} for handler in recorded)


def test_runtime_instances_do_not_share_upstream_cookies(runtime, platform, tmp_path):
    runtime.snapshot(OPERATOR)
    second = WorkbenchRemoteRuntime(base_url=platform.url, username="upstream-operator", password_file=runtime.password_file)
    second.snapshot(ADMIN)
    assert "Cookie" not in platform.requests[2]["headers"]
    assert bridge_requests(platform, "/state")[0]["headers"]["Cookie"] == "bridge_session=session-1"
    assert bridge_requests(platform, "/state")[1]["headers"]["Cookie"] == "bridge_session=session-2"


@pytest.mark.parametrize("operator", [None, "operator", {}, {"id": "forged", "role": "superuser"}])
def test_operator_identity_is_required_before_any_remote_call(runtime, platform, operator):
    with pytest.raises(PermissionError):
        runtime.snapshot(operator)
    assert platform.requests == []


@pytest.mark.parametrize("credential", ["bad\r\nAuthorization: value", "with space", 123, 0, False, None, "令牌"])
def test_invalid_buyer_credentials_are_rejected_before_network(runtime, platform, credential):
    with pytest.raises(PermissionError):
        runtime.buyer_goods("P01", {"credential": credential})
    assert platform.requests == []


def test_non_finite_request_is_not_sent_as_a_write(runtime, platform):
    with pytest.raises(ValueError, match="valid JSON values"):
        runtime.advance(float("nan"))
    assert bridge_requests(platform, "/simulation/advance") == []
