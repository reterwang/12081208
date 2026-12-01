"""Loopback HTTP acceptance connecting the new workbench to one original service."""
import json
import socket
import threading
import urllib.request
from urllib.parse import urlsplit

import pytest
from werkzeug.serving import make_server

from middle_platform.workbench import create_app
from middle_platform.workbench_remote import WorkbenchRemoteRuntime
from tests.test_workbench_bridge import BridgeHarness


@pytest.fixture
def connected(tmp_path, monkeypatch):
    original = BridgeHarness(tmp_path)
    server = make_server("127.0.0.1", 0, original.application, threaded=True)
    address = "http://127.0.0.1:" + str(server.server_port)
    real_connect = socket.socket.connect
    real_resolve = socket.getaddrinfo

    def connect_only_to_fixture(connection, target):
        assert isinstance(target, tuple) and target[0] == "127.0.0.1" and target[1] == server.server_port
        return real_connect(connection, target)

    def resolve_only_fixture(host, port, *arguments, **keywords):
        assert host == "127.0.0.1" and int(port) == server.server_port
        return real_resolve(host, port, *arguments, **keywords)

    monkeypatch.setattr(socket.socket, "connect", connect_only_to_fixture)
    monkeypatch.setattr(socket, "getaddrinfo", resolve_only_fixture)
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    worker.start()
    closed = False

    def stop():
        nonlocal closed
        if not closed:
            server.shutdown()
            server.server_close()
            worker.join(timeout=3)
            assert not worker.is_alive()
            closed = True

    try:
        application = create_app(tmp_path / "new-workbench", mode="connected", remote_url=address,
            remote_username=original.settings.operator_id, remote_password_file=original.credentials["operator"],
            remote_timeout=2, users={"admin": {"password": "demo-admin", "role": "admin"},
                                     "operator": {"password": "demo-operator", "role": "operator"}})
        application.config.update(TESTING=True)
        client = application.test_client()
        response = client.post("/api/session", json={"username": "admin", "password": "demo-admin"})
        assert response.status_code == 200
        csrf = {"X-CSRF-Token": response.json["csrf"]}
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def source_post(path, payload, role):
            parsed = urlsplit(address + path)
            assert parsed.hostname == "127.0.0.1" and parsed.port == server.server_port
            request = urllib.request.Request(address + path, method="POST",
                data=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                headers={**original.token(role), "Content-Type": "application/json"})
            with opener.open(request, timeout=3) as upstream:
                return json.loads(upstream.read())

        yield {"original": original, "application": application, "client": client, "csrf": csrf,
               "post": source_post, "stop": stop, "directory": tmp_path / "new-workbench"}
    finally:
        stop()


def ingest(context, identifier, *, group="g1", sender="buyer"):
    original = context["original"]
    return context["post"]("/api/events", {"event_id": identifier, "scope": original.settings.scope,
        "type": "wechat.message", "group_id": group, "conversation_id": group, "sender_id": sender,
        "account_id": "original-account", "occurred_at": original.clock(), "direction": "in",
        "content": {"text": "bridge-buy", "media": []}}, "api")


def original_worker(context):
    return context["post"]("/internal/run", {"_rule": "trade-events", "_run_id": "501", "events": []}, "internal")


def state(context):
    response = context["client"].get("/api/workbench/state")
    assert response.status_code == 200, response.text
    return response.json


def test_connected_workbench_reads_original_data_and_controls_its_worker_and_policy(connected):
    context = connected
    original, client = context["original"], context["client"]
    initial = state(context)
    runtime = context["application"].extensions["workbench_runtime"]
    assert isinstance(runtime, WorkbenchRemoteRuntime)
    assert initial["connection"]["mode"] == "connected"
    assert initial["scope"] == original.settings.scope
    assert initial["demands"] == []

    receipt = ingest(context, "connected-source-one")
    original.clock.advance(31)
    assert original_worker(context)["outcome"] == "done"
    observed = state(context)
    assert observed["demands"][0]["id"] == original.store.list("demand")[0]["id"]
    assert observed["batches"][0]["id"] == receipt["batch_id"]
    assert observed["synthetic"] is False
    assert len(original.recognizer.calls) == 1

    control = {"scope_type": "global", "scope_id": "all", "paused": True, "reason": "由新工作台暂停原中台"}
    paused = client.post("/api/workbench/controls", json=control, headers=context["csrf"])
    assert paused.status_code == 200, paused.text
    second = ingest(context, "connected-source-two", group="g2", sender="other")
    original.clock.advance(31)
    original_worker(context)
    assert original.store.get("batch", second["batch_id"])["state"] == "waiting"
    assert len(original.recognizer.calls) == 1
    resumed = client.post("/api/workbench/controls", json={**control, "paused": False}, headers=context["csrf"])
    assert resumed.status_code == 200, resumed.text
    assert len(original.recognizer.calls) == 1
    original_worker(context)
    assert original.store.get("batch", second["batch_id"])["state"] == "processed"
    assert len(original.recognizer.calls) == 2

    policy = state(context)["policies"]
    updated = client.post("/api/workbench/policies", headers=context["csrf"], json={"expected_version": policy["version"],
        "values": {"batch_seconds": 0}, "reason": "新工作台策略实际作用原识别批次"})
    assert updated.status_code == 200, updated.text
    assert original.service.settings.batch_seconds == 0
    assert len(original.recognizer.calls) == 2
    third = ingest(context, "connected-source-three")
    original_worker(context)
    assert original.store.get("batch", third["batch_id"])["state"] == "processed"
    assert len(original.recognizer.calls) == 3
    final = state(context)
    assert final["policies"]["values"]["batch_seconds"] == 0
    assert len(final["demands"]) == len(original.store.list("demand"))
    assert all(path.read_text(encoding="utf-8") not in str(final) for path in original.credentials.values())
    assert not (context["directory"] / "runs").exists()


def test_connected_workbench_keeps_local_operator_permissions_before_remote_admin_access(connected):
    context = connected
    client = context["application"].test_client()
    login = client.post("/api/session", json={"username": "operator", "password": "demo-operator"})
    assert login.status_code == 200
    csrf = {"X-CSRF-Token": login.json["csrf"]}
    assert client.get("/api/workbench/state").status_code == 200
    response = client.post("/api/workbench/controls", headers=csrf, json={"scope_type": "global", "scope_id": "all",
        "paused": True, "reason": "不能借远端管理会话扩大本地权限", "_operator": {"id": "admin", "role": "admin"}})
    assert response.status_code == 403
    assert context["original"].application.extensions["workbench_bridge"].management.list("control") == []


def test_connected_workbench_reports_upstream_failure_without_falling_back_to_simulation(connected):
    context = connected
    assert state(context)["scope"] == context["original"].settings.scope
    context["stop"]()
    response = context["client"].get("/api/workbench/state")
    assert response.status_code == 503
    assert "demands" not in response.json
    assert isinstance(context["application"].extensions["workbench_runtime"], WorkbenchRemoteRuntime)
    assert not (context["directory"] / "runs").exists()
    assert context["original"].store.list("demand") == []
