"""Offline forwarding and access boundaries for the connected workbench."""
import socket
import sys
import threading
import types
import urllib.request
from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from itsdangerous import TimestampSigner

from middle_platform import workbench, workbench_api, workbench_runtime
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.store import TradeConflict


USERS = {"admin": {"password": "local-admin", "role": "admin"},
         "operator": {"password": "local-operator", "role": "operator"}}
ADMIN = {"id": "admin", "name": "admin", "role": "admin"}
OPERATOR = {"id": "operator", "name": "operator", "role": "operator"}
OPERATIONS = {"detail", "decide", "inspect_action", "control", "preview_policy", "save_policy", "directory_update",
              "reset", "message", "advance", "run", "catalog", "export", "buyer_result", "buyer_goods",
              "wecom_reply_templates", "save_wecom_reply_templates", "alliance_onsale"}
REMEMBER_COOKIE = "trade_workbench_remember"
SESSION_COOKIE = "trade_workbench_session"
SESSION_PATH = "/api/session"
REMEMBER_ROUTE = SESSION_PATH + "/remembered"
SAME_ORIGIN = {"Origin": "http://localhost"}
REMEMBER_SECONDS = 30 * 24 * 60 * 60


class ConnectedRuntimeDouble:
    mode = "connected"

    def __init__(self):
        self.calls = []
        self.fail = False
        self._mutex = threading.RLock()
        self.lock_depth = 0

    @property
    def lock(self):
        @contextmanager
        def locked():
            with self._mutex:
                self.lock_depth += 1
                try:
                    yield
                finally:
                    self.lock_depth -= 1
        return locked()

    def record(self, operation, *arguments):
        assert self.lock_depth > 0
        self.calls.append((operation, arguments))
        if self.fail:
            raise IntegrationUnavailable("private upstream error including credentials")
        return {"operation": operation, "mode": self.mode}

    def snapshot(self, operator):
        return {**self.record("snapshot", operator), "operator": operator,
                "connection": {"url": "http://127.0.0.1:19460", "state": "connected", "upstream": {"scope": "existing-run"}},
                "readiness": {"mode": "connected", "external_calls": True}, "demands": [{"id": "existing-demand"}]}

    def __getattr__(self, name):
        if name not in OPERATIONS:
            raise AttributeError(name)

        def operation(*arguments):
            return self.record(name, *arguments)
        return operation


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject_network(*arguments, **keywords):
        raise AssertionError("connected API tests must not make network calls")

    monkeypatch.setattr(urllib.request, "urlopen", reject_network)
    monkeypatch.setattr(urllib.request, "build_opener", reject_network)
    monkeypatch.setattr(socket, "create_connection", reject_network)


@pytest.fixture
def connected(tmp_path):
    runtime = ConnectedRuntimeDouble()
    application = workbench_api.create_app(tmp_path / "unused", users=USERS, mode="connected", runtime=runtime)
    application.config["TESTING"] = True
    return application.test_client(), runtime, application


def login(client, username="admin"):
    response = client.post("/api/session", json={"username": username, "password": USERS[username]["password"]})
    assert response.status_code == 200
    assert response.json["mode"] == "connected"
    return {"X-CSRF-Token": response.json["csrf"]}


@pytest.fixture
def remember_workbench(tmp_path):
    key_file = tmp_path / "remember.key"
    key_file.write_bytes(b"\x00\xff" * 16)

    def create(users=USERS):
        runtime = ConnectedRuntimeDouble()
        application = workbench_api.create_app(tmp_path / "unused", users=users, mode="connected", runtime=runtime,
                                                remember_login_key_file=key_file)
        application.config["TESTING"] = True
        return application.test_client(), runtime

    return create


def opt_in(client, username="operator"):
    response = client.post(SESSION_PATH, json={"username": username, "password": USERS[username]["password"],
                                              "remember_browser": True}, headers=SAME_ORIGIN)
    assert response.status_code == 200
    cookie = client.get_cookie(REMEMBER_COOKIE, path=REMEMBER_ROUTE)
    assert cookie is not None
    return response, cookie


def test_remembered_login_is_disabled_without_a_configured_key(connected):
    client, runtime, _application = connected
    assert not client.get(SESSION_PATH).json.get("remember_login_enabled")
    assert client.get(REMEMBER_ROUTE).status_code == 404
    assert client.post(REMEMBER_ROUTE, json={}, headers=SAME_ORIGIN).status_code == 404
    login(client)
    assert client.get_cookie(SESSION_COOKIE) is not None
    assert client.get_cookie(REMEMBER_COOKIE, path=REMEMBER_ROUTE) is None
    assert runtime.calls == []


def test_connected_wrapper_enables_remembered_login_only_with_a_presupplied_key(tmp_path):
    key_file = tmp_path / "remember-login.key"
    application = workbench.create_app(tmp_path, users=USERS, mode="connected", runtime=ConnectedRuntimeDouble())
    assert application.test_client().get(REMEMBER_ROUTE).status_code == 404
    assert not key_file.exists()

    key_file.write_bytes(b"\x00\xff" * 16)
    configured = workbench.create_app(tmp_path, users=USERS, mode="connected", runtime=ConnectedRuntimeDouble())
    client = configured.test_client()
    assert client.get(SESSION_PATH).json["remember_login_enabled"] is True
    assert client.get(REMEMBER_ROUTE).json == {"remembered_browser": False}


def test_remember_cookie_requires_successful_explicit_opt_in(remember_workbench):
    client, _runtime = remember_workbench()
    assert client.get(SESSION_PATH).json["remember_login_enabled"] is True
    assert client.get(REMEMBER_ROUTE).json == {"remembered_browser": False}
    payload = {"username": "operator", "password": USERS["operator"]["password"]}
    assert client.post(SESSION_PATH, json={**payload, "remember_browser": "true"}).status_code == 400
    assert client.post(SESSION_PATH, json={**payload, "password": "wrong", "remember_browser": True}).status_code == 401
    assert client.post(SESSION_PATH, json={**payload, "remember_browser": False}).status_code == 200
    assert client.get_cookie(REMEMBER_COOKIE, path=REMEMBER_ROUTE) is None
    response, cookie = opt_in(client)
    assert cookie.http_only and cookie.secure and cookie.origin_only and cookie.same_site == "Strict"
    assert cookie.max_age == REMEMBER_SECONDS
    assert cookie.value not in response.text
    assert payload["password"] not in response.text
    assert not client.get(SESSION_PATH).headers.getlist("Set-Cookie")
    assert client.get(REMEMBER_ROUTE).json == {"remembered_browser": True}


def test_remembered_login_restores_operator_after_restart_with_a_fresh_csrf(remember_workbench):
    client, runtime = remember_workbench()
    original, cookie = opt_in(client)
    session_cookie = client.get_cookie(SESSION_COOKIE)
    restarted, restarted_runtime = remember_workbench()
    restarted.set_cookie(SESSION_COOKIE, session_cookie.value)
    restarted.set_cookie(REMEMBER_COOKIE, cookie.value, path=REMEMBER_ROUTE)

    identity = restarted.get(SESSION_PATH).json
    assert identity["authenticated"] is False and "remembered_browser" not in identity
    assert restarted.get(REMEMBER_ROUTE).json == {"remembered_browser": True}
    assert restarted.get("/api/state").status_code == 401
    restored = restarted.post(REMEMBER_ROUTE, json={}, headers=SAME_ORIGIN)
    assert restored.status_code == 200
    assert restored.json["operator"] == "operator" and restored.json["role"] == "operator"
    assert restored.json["csrf"] and restored.json["csrf"] != original.json["csrf"]
    assert restarted.post("/api/workbench/policies/preview", json={},
                          headers={"X-CSRF-Token": restored.json["csrf"]}).status_code == 403
    assert runtime.calls == restarted_runtime.calls == []


@pytest.mark.parametrize("headers", [{}, {"Origin": "https://outside.invalid"},
                                     {**SAME_ORIGIN, "Sec-Fetch-Site": "same-site"}])
def test_remembered_login_requires_same_origin_post(remember_workbench, headers):
    client, _runtime = remember_workbench()
    _identity, cookie = opt_in(client)
    client.delete_cookie(SESSION_COOKIE)
    assert client.post(REMEMBER_ROUTE, json={}, headers=headers).status_code == 403
    assert client.get(SESSION_PATH).json["authenticated"] is False
    assert client.get_cookie(REMEMBER_COOKIE, path=REMEMBER_ROUTE) == cookie


def test_remembered_login_uses_only_cookie_and_cannot_cross_loopback_ports(remember_workbench):
    client, _runtime = remember_workbench()
    assert client.post(REMEMBER_ROUTE, json={}, headers=SAME_ORIGIN).status_code == 401
    _identity, _cookie = opt_in(client)
    client.delete_cookie(SESSION_COOKIE)
    assert client.post(REMEMBER_ROUTE, json={"username": "operator"}, headers=SAME_ORIGIN).status_code == 400
    alternate_origin = "http://localhost:19484"
    assert client.post(REMEMBER_ROUTE, json={}, base_url=alternate_origin,
                       headers={"Origin": alternate_origin}).status_code == 401
    assert client.get(SESSION_PATH).json["authenticated"] is False


@pytest.mark.parametrize("invalidated_by", ["expiry", "tampering", "password", "role", "removed account"])
def test_remembered_login_rejects_invalidated_cookies(remember_workbench, monkeypatch, invalidated_by):
    started_at = 1_700_000_000
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda _signer: started_at)
    client, _runtime = remember_workbench()
    _identity, cookie = opt_in(client)
    token = cookie.value
    users = USERS
    if invalidated_by == "expiry":
        monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda _signer: started_at + REMEMBER_SECONDS + 1)
    elif invalidated_by == "tampering":
        first_character = "B" if token.startswith("A") else "A"
        token = first_character + token[1:]
    elif invalidated_by == "removed account":
        users = {"admin": USERS["admin"]}
    else:
        users = {**USERS, "operator": {**USERS["operator"], invalidated_by:
                                        "replacement-password" if invalidated_by == "password" else "admin"}}
    restarted, _runtime = remember_workbench(users)
    restarted.set_cookie(REMEMBER_COOKIE, token, path=REMEMBER_ROUTE)
    assert restarted.get(REMEMBER_ROUTE).json == {"remembered_browser": False}
    assert restarted.post(REMEMBER_ROUTE, json={}, headers=SAME_ORIGIN).status_code == 401
    assert restarted.get(SESSION_PATH).json["authenticated"] is False


@pytest.mark.parametrize("forget_via", ["logout", "account switch"])
def test_remembered_login_is_forgotten_on_logout_or_unremembered_account_switch(remember_workbench, forget_via):
    client, _runtime = remember_workbench()
    original, _cookie = opt_in(client)
    if forget_via == "logout":
        assert client.delete(SESSION_PATH, headers=SAME_ORIGIN).status_code == 403
        assert client.get(REMEMBER_ROUTE).json == {"remembered_browser": True}
        response = client.delete(SESSION_PATH, headers={**SAME_ORIGIN, "X-CSRF-Token": original.json["csrf"]})
        assert response.status_code == 200 and response.json["authenticated"] is False
    else:
        login(client, "admin")
        assert client.get(SESSION_PATH).json["operator"] == "admin"
    assert client.get_cookie(REMEMBER_COOKIE, path=REMEMBER_ROUTE) is None
    assert client.get(REMEMBER_ROUTE).json == {"remembered_browser": False}
    assert client.post(REMEMBER_ROUTE, json={}, headers=SAME_ORIGIN).status_code == 401


def test_injected_runtime_keeps_mode_in_health_session_and_connection_without_local_state(connected):
    client, runtime, application = connected
    assert application.extensions["workbench_runtime"] is runtime
    assert client.get("/healthz").json == {"status": "ok", "component": "local-simulation-workbench", "mode": "connected"}
    assert client.get("/api/session").json["mode"] == "connected"
    assert client.get("/api/workbench/state").status_code == 401
    assert client.get("/api/workbench/connection").status_code == 401
    headers = login(client, "operator")
    state = client.get("/api/workbench/state")
    assert state.json["demands"] == [{"id": "existing-demand"}]
    assert state.json["operator"] == OPERATOR
    connection = client.get("/api/workbench/connection")
    assert connection.json == {"mode": "connected", "connection": state.json["connection"], "readiness": state.json["readiness"]}
    assert "demands" not in connection.json
    assert runtime.calls == [("snapshot", (OPERATOR,)), ("snapshot", (OPERATOR,))]
    assert client.post("/api/workbench/connection", json={"remote_url": "http://other"}, headers=headers).status_code == 405
    assert client.delete("/api/session", headers=headers).json["mode"] == "connected"


@pytest.mark.parametrize("method,route,payload,operation,arguments", [
    ("get", "/api/state", None, "snapshot", (ADMIN,)),
    ("get", "/api/matters/demand/D-real", None, "detail", ("demand", "D-real")),
    ("post", "/api/matters/demand/D-real/decisions", {"decision": "pause", "expected_version": 3, "reason": "核对"}, "decide",
     ("demand", "D-real", {"decision": "pause", "expected_version": 3, "reason": "核对"}, ADMIN)),
    ("post", "/api/matters/action/action-real/inspect", {"expected_version": 4, "reason": "核对"}, "inspect_action",
     ("action-real", {"expected_version": 4, "reason": "核对"}, ADMIN)),
    ("post", "/api/workbench/controls", {"scope_type": "group", "scope_id": "group-real", "paused": True, "reason": "核对"}, "control",
     ({"scope_type": "group", "scope_id": "group-real", "paused": True, "reason": "核对"}, ADMIN)),
    ("post", "/api/workbench/policies/preview", {"expected_version": 2, "values": {"batch_seconds": 20}}, "preview_policy",
     ({"expected_version": 2, "values": {"batch_seconds": 20}},)),
    ("post", "/api/workbench/policies", {"expected_version": 2, "values": {"batch_seconds": 20}, "reason": "调整"}, "save_policy",
     ({"expected_version": 2, "values": {"batch_seconds": 20}, "reason": "调整"}, ADMIN)),
    ("post", "/api/workbench/directory/group/group-real", {"name": "现有贸易群"}, "directory_update",
     ("group", "group-real", {"name": "现有贸易群"}, ADMIN)),
    ("post", "/api/simulation/scenes", {"scenario_id": "matching"}, "reset", ("matching", ADMIN)),
    ("post", "/api/simulation/messages", {"text": "业务原文", "sender_id": "merchant-real", "group_id": "group-real", "account_id": "account-real"}, "message",
     ({"text": "业务原文", "sender_id": "merchant-real", "group_id": "group-real", "account_id": "account-real"},)),
    ("post", "/api/simulation/advance", {"seconds": 1800}, "advance", (1800,)),
    ("post", "/api/simulation/run", {}, "run", ()),
    ("post", "/api/simulation/catalog", {"products": {"upsert": [{"id": "product-real", "quantity": 2}]}}, "catalog",
     ({"products": {"upsert": [{"id": "product-real", "quantity": 2}]}},)),
    ("get", "/api/simulation/export", None, "export", ()),
])
def test_connected_routes_forward_existing_payloads_and_authenticated_operator(connected, method, route, payload, operation, arguments):
    client, runtime, _application = connected
    headers = login(client)
    response = getattr(client, method)(route, json=payload, headers=headers)
    assert response.status_code == 200
    assert response.json["operation"] == operation
    assert runtime.calls == [(operation, arguments)]
    if operation == "export":
        assert response.headers["Content-Disposition"] == 'attachment; filename="gewei-workbench-evidence.json"'


def test_connected_alliance_onsale_forwards_paging_with_operator(connected):
    client, runtime, _application = connected
    headers = login(client)
    response = client.get("/api/workbench/alliance-onsale?limit=500&offset=100", headers=headers)
    assert response.status_code == 200
    assert response.json["operation"] == "alliance_onsale"
    assert runtime.calls == [("alliance_onsale", (ADMIN, 500, 100, None))]
    response = client.get("/api/workbench/alliance-onsale?group_id=R%3Asecond", headers=headers)
    assert response.status_code == 200 and runtime.calls[-1] == ("alliance_onsale", (ADMIN, 1000, 0, "R:second"))


def test_connected_alliance_onsale_rejects_invalid_paging(connected):
    client, runtime, _application = connected
    headers = login(client)
    assert client.get("/api/workbench/alliance-onsale?group_id=x", headers=headers).status_code == 400
    assert client.get("/api/workbench/alliance-onsale?group_id=R:a&group_id=R:b", headers=headers).status_code == 400
    assert client.get("/api/workbench/alliance-onsale?limit=abc", headers=headers).status_code == 400
    assert client.get("/api/workbench/alliance-onsale?limit=0", headers=headers).status_code == 400
    assert client.get("/api/workbench/alliance-onsale?offset=-1", headers=headers).status_code == 400
    assert runtime.calls == []


@pytest.mark.parametrize("route", ["/api/workbench/controls", "/api/workbench/policies/preview", "/api/workbench/policies",
                                   "/api/workbench/directory/account/account-real"])
def test_connected_management_keeps_local_admin_authorization(connected, route):
    client, runtime, _application = connected
    headers = login(client, "operator")
    assert client.post(route, json={"role": "admin"}, headers=headers).status_code == 403
    assert runtime.calls == []


def test_connected_wecom_templates_allow_operator_read_but_require_admin_and_csrf_to_write(connected, monkeypatch):
    client, runtime, _application = connected
    route = "/api/settings/wecom-reply-templates"
    payload = {"matched": "查到：{group_result}{other_result}。", "empty": "查数：{group_result}{other_result}。",
               "expected_version": 3}
    assert client.get(route).status_code == 401
    assert client.put(route, json=payload).status_code == 401
    operator_headers = login(client, "operator")
    assert client.get(route).json["operation"] == "wecom_reply_templates"
    assert client.put(route, json={**payload, "_operator": ADMIN}, headers=operator_headers).status_code == 403
    admin_headers = login(client)
    assert client.put(route, json=payload).status_code == 403
    assert client.put(route, json=payload, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    saved = client.put(route, json=payload, headers=admin_headers)
    assert saved.status_code == 200
    assert saved.json["operation"] == "save_wecom_reply_templates"
    assert runtime.calls == [("wecom_reply_templates", ()), ("save_wecom_reply_templates", (payload, ADMIN))]

    conflict = Mock(side_effect=TradeConflict("private upstream conflict"))
    monkeypatch.setattr(runtime, "save_wecom_reply_templates", conflict)
    response = client.put(route, json=payload, headers=admin_headers)
    assert response.status_code == 409 and "private upstream" not in response.text
    conflict.assert_called_once_with(payload, ADMIN)


def test_connected_writes_keep_login_csrf_origin_and_loopback_guards(connected):
    client, runtime, _application = connected
    route = "/api/matters/demand/D-real/decisions"
    payload = {"decision": "pause", "expected_version": 3, "reason": "核对"}
    assert client.post(route, json=payload).status_code == 401
    headers = login(client)
    assert client.post(route, json=payload).status_code == 403
    assert client.post(route, json=payload, headers={**headers, "Origin": "https://outside.invalid"}).status_code == 403
    assert client.post(route, json=payload, headers=headers, environ_overrides={"REMOTE_ADDR": "10.0.0.8"}).status_code == 403
    assert client.get("/api/workbench/connection", base_url="http://outside.invalid").status_code == 403
    assert runtime.calls == []


@pytest.mark.parametrize("kind,operation", [("results", "buyer_result"), ("goods", "buyer_goods")])
def test_connected_buyer_credentials_come_from_headers_and_real_viewer_ids_reach_upstream(connected, kind, operation):
    client, runtime, _application = connected
    route = "/api/buyer/" + kind + "/real-identifier"
    response = client.get(route + "?viewer_id=merchant-real", headers={"Authorization": "Bearer buyer-secret"})
    assert response.status_code == 200
    assert runtime.calls == [(operation, ("real-identifier", {"credential": "buyer-secret", "viewer_id": "merchant-real"}))]
    assert "buyer-secret" not in response.text
    assert "credential" not in response.text
    assert "Authorization" not in response.headers
    assert client.get("/api/session").json["authenticated"] is False
    runtime.calls.clear()
    assert client.get(route).status_code == 200
    assert runtime.calls == [(operation, ("real-identifier", {"credential": "", "viewer_id": None}))]


@pytest.mark.parametrize("query", ["?viewer_id=first&viewer_id=second", "?viewer_id=", "?viewer_id=%0Areal", "?viewer_id=%20real",
                                   "?credential=buyer-secret", "?token=buyer-secret", "?access_token=buyer-secret", "?Authorization=Bearer%20buyer-secret"])
def test_connected_buyer_rejects_ambiguous_viewers_and_any_url_credential(connected, query):
    client, runtime, _application = connected
    response = client.get("/api/buyer/results/result-real" + query)
    assert response.status_code == 400
    assert "buyer-secret" not in response.text
    assert runtime.calls == []


@pytest.mark.parametrize("authorization", ["Basic buyer-secret", "Bearer", "Bearer ", "Bearer first second"])
def test_connected_buyer_rejects_malformed_authorization_without_echo(connected, authorization):
    client, runtime, _application = connected
    response = client.get("/api/buyer/goods/product-real", headers={"Authorization": authorization})
    assert response.status_code == 403
    assert "buyer-secret" not in response.text
    assert runtime.calls == []


@pytest.mark.parametrize("method,route,payload", [("get", "/api/workbench/state", None), ("get", "/api/workbench/connection", None),
                                                ("get", "/api/buyer/goods/product-real", None), ("post", "/api/simulation/run", {})])
def test_remote_unavailability_returns_503_without_simulation_fallback(connected, monkeypatch, method, route, payload):
    client, runtime, _application = connected
    fallback = Mock(side_effect=AssertionError("must not construct simulation fallback"))
    monkeypatch.setattr(workbench_runtime, "WorkbenchRuntime", fallback)
    headers = login(client)
    runtime.fail = True
    response = getattr(client, method)(route, json=payload, headers=headers)
    assert response.status_code == 503
    assert set(response.json) == {"error"}
    assert "private upstream" not in response.text
    assert fallback.call_count == 0


def test_connected_factory_constructs_only_remote_runtime_with_configured_connection(tmp_path, monkeypatch):
    runtime = ConnectedRuntimeDouble()
    remote_factory = Mock(return_value=runtime)
    remote_module = types.ModuleType("middle_platform.workbench_remote")
    remote_module.WorkbenchRemoteRuntime = remote_factory
    monkeypatch.setitem(sys.modules, "middle_platform.workbench_remote", remote_module)
    local_factory = Mock(side_effect=AssertionError("connected mode must not initialize local simulation"))
    monkeypatch.setattr(workbench_runtime, "WorkbenchRuntime", local_factory)
    directory = tmp_path / "unused"
    application = workbench_api.create_app(directory, users=USERS, mode="connected", remote_url="http://127.0.0.1:19999",
                                            remote_username="existing-operator", remote_password_file="unread-password.key", remote_timeout=7)
    remote_factory.assert_called_once_with(directory, base_url="http://127.0.0.1:19999", username="existing-operator",
                                           password_file="unread-password.key", timeout=7)
    assert application.extensions["workbench_runtime"] is runtime
    assert local_factory.call_count == 0
    assert not directory.exists()
    with pytest.raises(ValueError):
        workbench_api.create_app(directory, users=USERS, mode="invalid", runtime=runtime)


@pytest.fixture
def workbench_password_files(monkeypatch, tmp_path):
    for role in ("admin", "operator"):
        path = tmp_path / (role + ".key")
        path.write_text("test-" + role, encoding="utf-8")
        monkeypatch.setenv(f"WORKBENCH_{role.upper()}_PASSWORD_FILE", str(path))


def test_python_factory_preserves_simulation_default_while_cli_default_is_connected(monkeypatch, workbench_password_files):
    factory = Mock(return_value=object())
    monkeypatch.setattr(workbench_api, "create_app", factory)
    workbench.create_app()
    assert factory.call_args.kwargs["mode"] == "simulation"
    assert workbench.USER_CONFIG["mode"] == "connected"
    application = Mock()
    entry_factory = Mock(return_value=application)
    monkeypatch.setattr(workbench, "create_app", entry_factory)
    monkeypatch.setattr(sys, "argv", ["workbench"])
    workbench.main()
    arguments = entry_factory.call_args.kwargs
    assert arguments["mode"] == "connected"
    assert arguments["remote_url"] == "http://127.0.0.1:19460"
    assert arguments["remote_username"] == "e2e-operator"
    assert arguments["remote_password_file"] == ""
    assert arguments["remote_timeout"] == 60
    application.run.assert_called_once_with(host="127.0.0.1", port=19480, debug=False, use_reloader=False)


def test_cli_connection_flags_override_editable_defaults_and_simulation_is_explicit(monkeypatch, workbench_password_files):
    application = Mock()
    factory = Mock(return_value=application)
    monkeypatch.setattr(workbench, "create_app", factory)
    monkeypatch.setattr(sys, "argv", ["workbench", "--mode", "simulation", "--remote-url", "http://127.0.0.1:19999",
                                      "--remote-username", "configured-operator", "--remote-password-file", "unread.key", "--remote-timeout", "5.5"])
    workbench.main()
    arguments = factory.call_args.kwargs
    assert arguments["mode"] == "simulation"
    assert arguments["remote_url"] == "http://127.0.0.1:19999"
    assert arguments["remote_username"] == "configured-operator"
    assert arguments["remote_password_file"] == "unread.key"
    assert arguments["remote_timeout"] == 5.5


def test_cli_refuses_missing_credentials_without_starting_the_application(monkeypatch, tmp_path):
    factory = Mock()
    monkeypatch.setattr(workbench, "create_app", factory)
    monkeypatch.setattr(sys, "argv", ["workbench", "--mode", "simulation", "--admin-password-file", str(tmp_path / "missing")])
    with pytest.raises(SystemExit) as error:
        workbench.main()
    assert error.value.code == 2
    factory.assert_not_called()
