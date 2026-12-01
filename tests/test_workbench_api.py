"""HTTP boundaries for the standalone, local simulation workbench."""
import math
import socket
import threading
import urllib.request
from contextlib import contextmanager

import pytest

from middle_platform import workbench_api
from middle_platform.store import TradeConflict


class RuntimeDouble:
    def __init__(self, data_dir, *, initial_scenario):
        self.data_dir = data_dir
        self.initial_scenario = initial_scenario
        self._mutex = threading.RLock()
        self.lock_depth = 0
        self.calls = []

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

    def record(self, name, *arguments):
        assert self.lock_depth > 0
        self.calls.append((name, arguments))
        return {"operation": name, "synthetic": True}

    def snapshot(self, operator):
        return {**self.record("snapshot", operator), "operator": operator, "mode": "simulation"}

    def detail(self, kind, identifier):
        self.record("detail", kind, identifier)
        return None if identifier == "missing" else {"id": identifier, "kind": kind, "_version": 3}

    def decide(self, kind, identifier, payload, operator):
        if payload.get("expected_version") != 3:
            raise TradeConflict("private conflict details")
        return self.record("decide", kind, identifier, payload, operator)

    def inspect_action(self, identifier, payload, operator):
        return self.record("inspect_action", identifier, payload, operator)

    def control(self, payload, operator):
        return self.record("control", payload, operator)

    def preview_policy(self, payload):
        if payload.get("expected_version") != 1:
            raise TradeConflict("private policy details")
        return self.record("preview_policy", payload)

    def save_policy(self, payload, operator):
        return self.record("save_policy", payload, operator)

    def directory_update(self, kind, identifier, payload, operator):
        return self.record("directory_update", kind, identifier, payload, operator)

    def reset(self, scenario_id, operator):
        if scenario_id not in {"overview", "matching", "changes", "review", "control", "empty"}:
            raise ValueError("unknown scenario")
        return self.record("reset", scenario_id, operator)

    def message(self, payload):
        if not isinstance(payload.get("text"), str):
            raise ValueError("message requires text")
        return self.record("message", payload)

    def advance(self, seconds):
        if type(seconds) not in {int, float} or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("invalid clock advance")
        return self.record("advance", seconds)

    def run(self):
        return self.record("run")

    def catalog(self, payload):
        return self.record("catalog", payload)

    def export(self):
        return {**self.record("export"), "mode": "simulation", "receipts": []}

    def buyer_result(self, identifier, viewer):
        self.record("buyer_result", identifier, viewer)
        if identifier == "missing":
            raise KeyError("private missing result")
        if viewer != "M01":
            raise PermissionError("restricted product: private catalog details")
        return {"products": [{"id": "P01", "description": "private catalog details"}], "synthetic": True}

    def buyer_goods(self, identifier, viewer):
        self.record("buyer_goods", identifier, viewer)
        if identifier == "missing":
            raise KeyError("private missing product")
        if viewer != "M01":
            raise PermissionError("restricted product: private catalog details")
        return {"product": {"id": identifier, "description": "private catalog details"}, "synthetic": True}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    from middle_platform import workbench_runtime

    monkeypatch.setattr(workbench_runtime, "WorkbenchRuntime", RuntimeDouble)
    assets = tmp_path / "assets"
    assets.mkdir()
    for name, content in {"index.html": "<main>本地演练</main>", "goods.html": "<main>模拟商品</main>",
                          "app.js": "'use strict';", "style.css": "body { color: teal; }"}.items():
        (assets / name).write_text(content, encoding="utf-8")
    (tmp_path / "outside.txt").write_text("outside asset root", encoding="utf-8")
    monkeypatch.setattr(workbench_api, "WEB_DIRECTORY", assets)
    accounts = {"admin": {"password": "demo-admin", "role": "admin"},
                "operator": {"password": "demo-operator", "role": "operator"},
                "运营甲": {"password": "本地演练口令", "role": "operator"}}
    application = workbench_api.create_app(tmp_path / "data", users=accounts, initial_scenario="empty")
    application.config["TESTING"] = True
    return {"app": application, "client": application.test_client(),
            "runtime": application.extensions["workbench_runtime"], "users": accounts}


def login(workspace, username="admin"):
    response = workspace["client"].post("/api/session", json={"username": username,
                                           "password": workspace["users"][username]["password"]})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json["csrf"]}


def test_session_requires_local_login_and_reports_server_role(workspace):
    client = workspace["client"]
    assert client.get("/api/session").json == {"authenticated": False, "operator": None, "role": None,
                                              "csrf": None, "mode": "simulation"}
    assert client.get("/api/workbench/state", headers={"Authorization": "Bearer demo-admin"}).status_code == 401
    assert client.post("/api/session", json={"username": "admin", "password": "wrong"}).status_code == 401
    login(workspace, "operator")
    identity = client.get("/api/session").json
    assert identity["authenticated"] and identity["operator"] == "operator" and identity["role"] == "operator"
    assert identity["mode"] == "simulation" and identity["csrf"]
    assert "password" not in identity


def test_unicode_local_credentials_are_supported(workspace):
    login(workspace, "运营甲")
    assert workspace["client"].get("/api/session").json["operator"] == "运营甲"


def test_csrf_protects_decisions_admin_changes_and_logout(workspace):
    client = workspace["client"]
    headers = login(workspace)
    payload = {"decision": "pause", "expected_version": 3, "reason": "核对事项"}
    route = "/api/matters/demand/D01/decisions"
    assert client.post(route, json=payload).status_code == 403
    assert client.post(route, json=payload, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert client.post(route, json=payload, headers=headers).status_code == 200
    assert client.post("/api/workbench/controls", json={}).status_code == 403
    assert client.delete("/api/session").status_code == 403
    assert client.delete("/api/session", headers=headers).json["authenticated"] is False
    assert client.get("/api/state").status_code == 401
    assert not any(name == "control" for name, arguments in workspace["runtime"].calls)


@pytest.mark.parametrize("route,payload", [
    ("/api/workbench/controls", {"scope_type": "global", "scope_id": "all", "paused": True, "reason": "核对"}),
    ("/api/workbench/policies/preview", {"values": {"batch_seconds": 20}, "expected_version": 1}),
    ("/api/workbench/policies", {"values": {"batch_seconds": 20}, "expected_version": 1, "reason": "调整"}),
    ("/api/workbench/directory/account/A01", {"name": "新名称"}),
])
def test_operator_cannot_call_administrator_write_routes(workspace, route, payload):
    headers = login(workspace, "operator")
    response = workspace["client"].post(route, json=payload, headers=headers)
    assert response.status_code == 403
    assert workspace["runtime"].calls == []


def test_operator_decisions_receive_authenticated_operator_and_version_conflicts_remain_409(workspace):
    client = workspace["client"]
    headers = login(workspace, "operator")
    route = "/api/matters/demand/D01/decisions"
    response = client.post(route, json={"decision": "correct", "expected_version": 2}, headers=headers)
    assert response.status_code == 409 and "private" not in response.text
    assert workspace["runtime"].calls == []
    assert client.post(route, json={"decision": "pause", "expected_version": 3, "reason": "需要确认"}, headers=headers).status_code == 200
    name, arguments = workspace["runtime"].calls[-1]
    assert name == "decide" and arguments[0:2] == ("demand", "D01")
    assert arguments[-1] == {"id": "operator", "name": "operator", "role": "operator"}


@pytest.mark.parametrize("headers", [
    {"Origin": "https://untrusted.example"}, {"Origin": "null"},
    {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
    {"Referer": "http://untrusted.example/page"},
])
def test_cross_origin_writes_are_rejected_before_login_or_runtime(workspace, headers):
    client = workspace["client"]
    payload = {"username": "admin", "password": "demo-admin"}
    assert client.post("/api/session", json=payload, headers=headers).status_code == 403
    csrf = login(workspace)
    assert client.post("/api/simulation/run", json={}, headers={**csrf, **headers}).status_code == 403
    assert workspace["runtime"].calls == []


def test_same_origin_login_and_mutation_are_accepted(workspace):
    client = workspace["client"]
    response = client.post("/api/session", json={"username": "admin", "password": "demo-admin"},
                           headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"})
    assert response.status_code == 200
    assert client.post("/api/simulation/run", json={}, headers={"X-CSRF-Token": response.json["csrf"],
                       "Origin": "http://localhost", "Referer": "http://localhost/ui"}).status_code == 200


@pytest.mark.parametrize("remote,host", [("10.0.0.2", "localhost"), ("127.0.0.1", "untrusted.example"),
                                         ("127.0.0.1", "localhost.untrusted.example"), ("::2", "localhost")])
def test_remote_clients_and_nonlocal_hosts_cannot_access_even_public_routes(workspace, remote, host):
    for path in ("/healthz", "/api/session", "/api/buyer/goods/P01?viewer_id=M01"):
        response = workspace["client"].get(path, environ_overrides={"REMOTE_ADDR": remote}, headers={"Host": host})
        assert response.status_code == 403
    assert workspace["runtime"].calls == []


@pytest.mark.parametrize("remote,host", [("127.0.0.1", "127.0.0.1:19680"), ("::1", "[::1]:19680")])
def test_ipv4_and_ipv6_loopback_are_supported(workspace, remote, host):
    response = workspace["client"].get("/healthz", environ_overrides={"REMOTE_ADDR": remote}, headers={"Host": host})
    assert response.status_code == 200 and response.json["mode"] == "simulation"


@pytest.mark.parametrize("payload", [None, [], "invalid", {"username": [], "password": "demo-admin"},
                                     {"username": "admin", "password": "demo-admin", "role": "admin"}])
def test_login_rejects_invalid_json_shapes_and_client_role_fields(workspace, payload):
    response = workspace["client"].post("/api/session", json=payload)
    assert response.status_code == 400 and set(response.json) == {"error"}


def test_login_attempt_limit_preserves_unauthenticated_state(workspace):
    client = workspace["client"]
    for attempt in range(10):
        assert client.post("/api/session", json={"username": "admin", "password": "wrong"}).status_code == 401
    assert client.post("/api/session", json={"username": "admin", "password": "demo-admin"}).status_code == 429
    assert client.get("/api/session").json["authenticated"] is False


@pytest.mark.parametrize("payload", [[], "invalid", None, {"seconds": float("nan")}, {"seconds": True},
                                     {"seconds": -1}, {"seconds": 10, "force": True}])
def test_mutations_reject_invalid_json_and_clock_values(workspace, payload):
    headers = login(workspace)
    response = workspace["client"].post("/api/simulation/advance", json=payload, headers=headers)
    assert response.status_code == 400 and set(response.json) == {"error"}
    assert workspace["runtime"].calls == []


def test_json_body_limit_and_http_errors_use_safe_json(workspace):
    client = workspace["client"]
    headers = login(workspace)
    response = client.post("/api/simulation/messages", json={"text": "x" * (1024 * 1024)}, headers=headers)
    assert response.status_code == 413 and set(response.json) == {"error"}
    assert workspace["runtime"].calls == []
    assert client.get("/no-such-route").status_code == 404
    assert set(client.get("/no-such-route").json) == {"error"}
    assert client.put("/api/session", json={}).status_code == 405


def test_state_alias_detail_and_unknown_kinds(workspace):
    client = workspace["client"]
    login(workspace)
    assert client.get("/api/state").json == client.get("/api/workbench/state").json
    assert workspace["runtime"].initial_scenario == "empty"
    assert client.get("/api/matters/demand/D01").json["_version"] == 3
    assert client.get("/api/matters/demand/missing").status_code == 404
    assert client.get("/api/matters/unsupported/D01").status_code == 400


def test_admin_routes_and_simulation_endpoints_use_the_local_runtime_lock(workspace):
    client = workspace["client"]
    headers = login(workspace)
    calls = [
        ("/api/workbench/controls", {"scope_type": "group", "scope_id": "G01", "paused": True, "reason": "核对"}, "control"),
        ("/api/workbench/policies/preview", {"values": {"batch_seconds": 20}, "expected_version": 1}, "preview_policy"),
        ("/api/workbench/policies", {"values": {"batch_seconds": 20}, "expected_version": 1, "reason": "调整"}, "save_policy"),
        ("/api/workbench/directory/account/A01", {"name": "接入账号"}, "directory_update"),
        ("/api/simulation/scenes", {"scenario_id": "matching"}, "reset"),
        ("/api/simulation/messages", {"text": "求购15 Pro靓机", "sender_id": "M01", "group_id": "G01", "account_id": "A01"}, "message"),
        ("/api/simulation/advance", {"seconds": 1800}, "advance"),
        ("/api/simulation/run", {}, "run"),
        ("/api/simulation/catalog", {"products": []}, "catalog"),
        ("/api/matters/action/act-01/inspect", {"expected_version": 3, "reason": "核对回执"}, "inspect_action"),
    ]
    for route, payload, operation in calls:
        response = client.post(route, json=payload, headers=headers)
        assert response.status_code == 200 and response.json["operation"] == operation
    assert [name for name, arguments in workspace["runtime"].calls] == [operation for route, payload, operation in calls]
    assert client.post("/api/workbench/policies/preview", json={"expected_version": 0}, headers=headers).status_code == 409
    assert client.post("/api/workbench/directory/unknown/A01", json={}, headers=headers).status_code == 400
    assert client.post("/api/simulation/scenes", json={}, headers=headers).status_code == 400
    assert client.post("/api/simulation/run", json={"force": True}, headers=headers).status_code == 400


def test_export_download_keeps_synthetic_evidence_and_requires_login(workspace):
    client = workspace["client"]
    assert client.get("/api/simulation/export").status_code == 401
    login(workspace, "operator")
    response = client.get("/api/simulation/export")
    assert response.status_code == 200 and response.json["synthetic"] is True
    assert response.headers["Content-Disposition"] == 'attachment; filename="gewei-workbench-evidence.json"'
    assert response.mimetype == "application/json"


@pytest.mark.parametrize("kind", ["goods", "results"])
def test_buyer_queries_recheck_viewer_permissions_without_login_or_catalog_leak(workspace, kind):
    client = workspace["client"]
    route = "/api/buyer/" + kind + "/P01"
    assert client.get(route + "?viewer_id=M01").status_code == 200
    denied = client.get(route + "?viewer_id=M02")
    assert denied.status_code == 403 and set(denied.json) == {"error"}
    assert "private catalog" not in denied.text
    assert client.get(route + "?viewer_id=unknown").status_code == 403
    assert client.get(route + "?viewer_id=M01&viewer_id=M02").status_code == 400
    assert client.get("/api/buyer/" + kind + "/missing?viewer_id=M01").status_code == 404
    assert client.get("/api/session").json["authenticated"] is False


def test_static_assets_and_buyer_shells_are_local_and_do_not_escape_asset_directory(workspace):
    client = workspace["client"]
    for path in ("/", "/ui", "/results/example", "/goods/P01", "/workbench-assets/app.js", "/workbench-assets/style.css"):
        response = client.get(path)
        assert response.status_code == 200
        assert all(account["password"] not in response.text for account in workspace["users"].values())
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "connect-src 'self'" in response.headers["Content-Security-Policy"]
    for path in ("/workbench-assets/../outside.txt", "/workbench-assets/%2e%2e/outside.txt", "/workbench-assets/missing.js"):
        response = client.get(path)
        assert response.status_code == 404 and "outside asset root" not in response.text


def test_unexpected_runtime_errors_return_no_internal_details(workspace, monkeypatch):
    def fail():
        raise RuntimeError("private runtime data")

    monkeypatch.setattr(workspace["runtime"], "run", fail)
    response = workspace["client"].post("/api/simulation/run", json={}, headers=login(workspace))
    assert response.status_code == 500 and set(response.json) == {"error"}
    assert "private runtime" not in response.text


@pytest.fixture
def local_workspace(tmp_path, monkeypatch):
    def reject_network(*arguments, **keywords):
        raise AssertionError("local workbench attempted a network request")

    monkeypatch.setattr(socket.socket, "connect", reject_network)
    monkeypatch.setattr(socket, "create_connection", reject_network)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", reject_network)
    accounts = {"admin": {"password": "demo-admin", "role": "admin"},
                "operator": {"password": "demo-operator", "role": "operator"}}
    application = workbench_api.create_app(tmp_path / "data", users=accounts, initial_scenario="empty")
    application.config["TESTING"] = True
    return {"app": application, "client": application.test_client(), "users": accounts,
            "directory": tmp_path / "data", "runtime": application.extensions["workbench_runtime"]}


def test_http_message_to_live_buyer_result_and_reviewed_correction_use_no_network(local_workspace):
    client = local_workspace["client"]
    headers = login(local_workspace, "operator")
    payload = {"text": "求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台", "sender_id": "M01", "group_id": "G01", "account_id": "A01"}
    assert client.post("/api/simulation/messages", json={**payload, "account_id": "A02"}, headers=headers).status_code == 400
    assert client.post("/api/simulation/messages", json={**payload, "state": "confirmed"}, headers=headers).status_code == 400
    assert client.post("/api/simulation/messages", json=payload, headers=headers).json["accepted"] is True
    before = client.get("/api/workbench/state").json
    assert before["demands"] == [] and len(before["messages"]) == 1
    assert client.post("/api/simulation/advance", json={"seconds": 31}, headers=headers).status_code == 200
    state = client.get("/api/workbench/state").json
    demand = state["demands"][0]
    result_id = demand["result_id"]
    result = client.get("/api/buyer/results/" + result_id + "?viewer_id=M01")
    assert result.status_code == 200 and result.json["synthetic"] is True
    assert [product["id"] for product in result.json["products"]] == ["P01"]
    assert result.json["quantity"] == 6 and result.json["quantity_reliable"] is True
    assert client.get("/api/buyer/results/" + result_id + "?viewer_id=M05").status_code == 403
    assert client.get("/api/buyer/goods/P01?viewer_id=M01").json["product"]["quantity"] == 6
    assert client.get("/api/buyer/goods/P01?viewer_id=M05").status_code == 403
    correction = {"decision": "correct", "expected_version": demand["_version"],
                  "filters": {**demand["filters"], "price_max": 2800}, "reason": "买家确认预算变化"}
    route = "/api/matters/demand/" + demand["id"] + "/decisions"
    corrected = client.post(route, json=correction, headers=headers)
    assert corrected.status_code == 200 and corrected.json["condition_version"] == demand["condition_version"] + 1
    assert client.post(route, json=correction, headers=headers).status_code == 409
    old = client.get("/api/buyer/results/" + result_id + "?viewer_id=M01").json
    assert old["changed"] is True and old["latest_link"].startswith("/results/")
    current = client.get("/api/buyer/results/" + corrected.json["result_id"] + "?viewer_id=M01").json
    assert current["products"] == [] and current["quantity"] == 0
    assert state["readiness"]["external_calls"] is False
    assert all(message["receipt"]["receiver_visible"] is False for message in state["messages"] if message["direction"] == "out")


def test_http_reset_and_restart_preserve_management_without_erasing_old_runs(local_workspace):
    client = local_workspace["client"]
    headers = login(local_workspace)
    old_run = client.get("/api/workbench/state").json["run_id"]
    assert client.post("/api/workbench/controls", json={"scope_type": "group", "scope_id": "G01", "paused": True,
                       "reason": "暂停华南群核对"}, headers=headers).status_code == 200
    payload = {"text": "求购 iPhone 15 Pro 256G 靓机 3000以内 5台", "sender_id": "M01", "group_id": "G01", "account_id": "A01"}
    assert client.post("/api/simulation/messages", json=payload, headers=headers).status_code == 200
    assert client.post("/api/simulation/advance", json={"seconds": 31}, headers=headers).status_code == 200
    assert client.get("/api/workbench/state").json["demands"] == []
    patch = {"values": {"batch_seconds": 10}, "expected_version": 1}
    preview = client.post("/api/workbench/policies/preview", json=patch, headers=headers)
    assert preview.status_code == 200 and preview.json["affected_tasks"] >= 1
    saved = client.post("/api/workbench/policies", json={**patch, "reason": "缩短本地演练合批"}, headers=headers)
    assert saved.status_code == 200 and saved.json["version"] == 2
    assert client.post("/api/workbench/policies", json={**patch, "reason": "旧版本不可覆盖"}, headers=headers).status_code == 409
    assert client.post("/api/workbench/directory/account/A01", json={"name": "已核对接入账号"}, headers=headers).status_code == 200
    operator_headers = login(local_workspace, "operator")
    reset = client.post("/api/simulation/scenes", json={"scenario_id": "empty"}, headers=operator_headers)
    assert reset.status_code == 200 and reset.json["run_id"] != old_run
    assert (local_workspace["directory"] / "runs" / old_run / "trade.sqlite3").is_file()
    reopened = workbench_api.create_app(local_workspace["directory"], users=local_workspace["users"], initial_scenario="overview")
    reopened_workspace = {**local_workspace, "client": reopened.test_client()}
    login(reopened_workspace, "operator")
    state = reopened_workspace["client"].get("/api/workbench/state").json
    assert state["run_id"] == reset.json["run_id"] and state["demands"] == []
    assert state["policies"]["version"] == 2 and state["policies"]["values"]["batch_seconds"] == 10
    assert any(control["scope_id"] == "G01" and control["paused"] for control in state["controls"])
    assert next(account for account in state["directory"]["accounts"] if account["id"] == "A01")["name"] == "已核对接入账号"


def test_http_unknown_action_requires_inspection_before_retry(local_workspace):
    client = local_workspace["client"]
    headers = login(local_workspace, "operator")
    assert client.post("/api/simulation/catalog", json={"faults": {"send": {"next": "unknown", "apply": False},
                       "inspect": "unknown"}}, headers=headers).status_code == 200
    assert client.post("/api/simulation/messages", json={"text": "求购 iPhone 15 Pro 靓机 3000以内 5台", "sender_id": "M01",
                       "group_id": "G01", "account_id": "A01"}, headers=headers).status_code == 200
    assert client.post("/api/simulation/advance", json={"seconds": 31}, headers=headers).status_code == 200
    state = client.get("/api/workbench/state").json
    action = next(item for item in state["actions"] if item["kind"] == "message")
    assert action["state"] == "unknown"
    route = "/api/matters/action/" + action["action_key"]
    retry = {"decision": "retry", "expected_version": action["_version"], "reason": "尝试续办"}
    assert client.post(route + "/decisions", json=retry, headers=headers).status_code == 409
    inspected = client.post(route + "/inspect", json={"expected_version": action["_version"], "reason": "先核对合成账本"}, headers=headers)
    assert inspected.status_code == 200 and inspected.json["state"] == "unknown"
    assert client.post("/api/simulation/catalog", json={"faults": {}}, headers=headers).status_code == 200
    inspected = client.post(route + "/inspect", json={"expected_version": inspected.json["_version"], "reason": "核对恢复后的账本"}, headers=headers)
    assert inspected.status_code == 200 and inspected.json["state"] == "blocked"
    assert inspected.json["outcome"]["definitely_not_sent"] is True
    retried = client.post(route + "/decisions", json={**retry, "expected_version": inspected.json["_version"]}, headers=headers)
    assert retried.status_code == 200 and retried.json["state"] == "confirmed"
    exported = client.get("/api/simulation/export").json
    assert len(exported["catalog"]["inbox"]) == 1
    assert exported["catalog"]["inbox"][0]["receipt"]["synthetic"] is True
    assert exported["catalog"]["inbox"][0]["receipt"]["receiver_visible"] is False
