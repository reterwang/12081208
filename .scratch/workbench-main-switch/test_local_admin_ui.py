"""Offline coverage of the explicitly enabled local administrator page entry."""

import importlib.util
import json
import socket
import threading
import urllib.request
from pathlib import Path

import pytest

from middle_platform import workbench


SPEC = importlib.util.spec_from_file_location("local_admin_ui", Path(__file__).with_name("local_admin_ui.py"))
ui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ui)
ORIGIN = "http://127.0.0.1:19483"


class ConnectedRuntime:
    mode = "connected"

    def __init__(self):
        self.lock = threading.RLock()
        self.controls = []

    def snapshot(self, operator):
        return {"operator": operator, "connection": {"connected": True}, "readiness": {}}

    def control(self, payload, operator):
        self.controls.append((payload, operator))
        return {"accepted": True, "operator": operator}


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("local UI regression must not access a service or start a thread")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)
    monkeypatch.setattr(threading.Thread, "start", forbidden)
    directory = tmp_path / "frontend"
    directory.mkdir()
    files = {}
    for name in ("admin", "operator", "remote", "remember"):
        filename = tmp_path / (name + ".key")
        filename.write_text(name * 40, encoding="utf-8")
        files[name] = str(filename)
    config = {"source_directory": str(Path(workbench.__file__).resolve().parent.parent), "ui_port": 19483,
        "backend_port": 19484, "frontend": {"data_dir": str(directory), "admin_username": "configured-admin",
            "operator_username": "configured-operator", "remote_username": "original-upstream-operator",
            "admin_password_file": files["admin"], "operator_password_file": files["operator"],
            "remote_password_file": files["remote"], "remember_login_key_file": files["remember"],
            "local_admin_auto_login_enabled": True}}
    filename = tmp_path / "deployment.json"
    filename.write_text(json.dumps(config), encoding="utf-8")
    runtime = ConnectedRuntime()
    return {"file": str(filename), "config": config, "directory": directory, "runtime": runtime}


def application_for(deployment):
    application = ui.create_app(deployment["file"], runtime=deployment["runtime"])
    application.config["TESTING"] = True
    return application


def test_first_local_page_creates_the_configured_main_admin_session(deployment):
    client = application_for(deployment).test_client()
    assert not client.get("/api/session", base_url=ORIGIN).json["authenticated"]
    assert client.get("/", base_url=ORIGIN).status_code == 200
    identity = client.get("/api/session", base_url=ORIGIN).json
    assert identity["authenticated"] and identity["operator"] == "configured-admin" and identity["role"] == "admin"
    assert identity["remember_login_enabled"] and len(identity["csrf"]) >= 32
    assert client.get("/ui", base_url=ORIGIN).status_code == 200
    assert client.get("/api/session", base_url=ORIGIN).json["csrf"] == identity["csrf"]
    with client.session_transaction(base_url=ORIGIN) as current:
        assert current.permanent


def test_api_requests_never_create_an_administrator_session(deployment):
    client = application_for(deployment).test_client()
    assert client.get("/api/workbench/state", base_url=ORIGIN).status_code == 401
    assert client.post("/api/workbench/controls", json={}, base_url=ORIGIN).status_code == 401
    assert not client.get("/api/session", base_url=ORIGIN).json["authenticated"]
    assert deployment["runtime"].controls == []


def test_main_csrf_and_admin_authorization_are_preserved(deployment):
    client = application_for(deployment).test_client()
    client.get("/", base_url=ORIGIN)
    identity = client.get("/api/session", base_url=ORIGIN).json
    endpoint = "/api/workbench/controls"
    assert client.post(endpoint, json={}, base_url=ORIGIN).status_code == 403
    assert client.post(endpoint, json={}, headers={"X-CSRF-Token": "wrong"}, base_url=ORIGIN).status_code == 403
    headers = {"X-CSRF-Token": identity["csrf"], "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
    response = client.post(endpoint, json={"paused": True}, headers=headers, base_url=ORIGIN)
    assert response.status_code == 200 and response.json["operator"]["role"] == "admin"
    assert len(deployment["runtime"].controls) == 1
    for hostile in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"},
                    {"Referer": "https://evil.example/"}):
        assert client.post(endpoint, json={}, headers={**headers, **hostile}, base_url=ORIGIN).status_code == 403
    assert len(deployment["runtime"].controls) == 1


@pytest.mark.parametrize(("base_url", "headers", "remote"), (
    ("http://evil.example:19483", {}, "127.0.0.1"),
    ("http://127.0.0.1:19484", {}, "127.0.0.1"),
    ("http://localhost.evil.example:19483", {}, "127.0.0.1"),
    (ORIGIN, {}, "10.1.2.3"),
    (ORIGIN, {"Origin": "https://evil.example"}, "127.0.0.1"),
    (ORIGIN, {"Referer": "https://evil.example/"}, "127.0.0.1"),
    (ORIGIN, {"Sec-Fetch-Site": "cross-site"}, "127.0.0.1"),
    (ORIGIN, {"Sec-Fetch-Site": "same-site"}, "127.0.0.1"),
))
def test_external_or_cross_site_page_cannot_create_a_session(deployment, base_url, headers, remote):
    client = application_for(deployment).test_client()
    response = client.get("/", base_url=base_url, headers=headers, environ_overrides={"REMOTE_ADDR": remote})
    assert response.status_code == 403
    assert "Set-Cookie" not in response.headers
    assert not client.get("/api/session", base_url=ORIGIN).json["authenticated"]


def test_explicit_operator_login_is_not_replaced_on_page_refresh(deployment):
    client = application_for(deployment).test_client()
    response = client.post("/api/session", base_url=ORIGIN,
        json={"username": "configured-operator", "password": "operator" * 40})
    assert response.status_code == 200
    assert client.get("/", base_url=ORIGIN).status_code == 200
    assert client.get("/api/session", base_url=ORIGIN).json["role"] == "operator"
    assert client.post("/api/workbench/controls", json={}, base_url=ORIGIN,
        headers={"X-CSRF-Token": response.json["csrf"]}).status_code == 403


def test_auto_login_is_disabled_without_an_explicit_true(deployment):
    del deployment["config"]["frontend"]["local_admin_auto_login_enabled"]
    Path(deployment["file"]).write_text(json.dumps(deployment["config"]), encoding="utf-8")
    client = application_for(deployment).test_client()
    assert client.get("/", base_url=ORIGIN).status_code == 200
    assert not client.get("/api/session", base_url=ORIGIN).json["authenticated"]


def test_check_does_not_read_credentials_construct_an_app_or_create_database(deployment, monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("configuration check must not read credentials or construct the application")

    monkeypatch.setattr(ui.workbench, "configured_users", forbidden)
    monkeypatch.setattr(ui.workbench, "create_app", forbidden)
    ui.main(["--config", deployment["file"], "--check"])
    assert list(deployment["directory"].iterdir()) == []


def test_rebuilt_ui_remains_passwordless_on_the_next_local_page(deployment):
    first = application_for(deployment).test_client()
    first.get("/", base_url=ORIGIN)
    second = application_for(deployment).test_client()
    assert not second.get("/api/session", base_url=ORIGIN).json["authenticated"]
    assert second.get("/", base_url=ORIGIN).status_code == 200
    assert second.get("/api/session", base_url=ORIGIN).json["role"] == "admin"


@pytest.mark.parametrize("sample_enabled", [False, True])
def test_admin_asset_labels_only_change_with_explicit_local_sample_flag(deployment, sample_enabled):
    if sample_enabled:
        deployment["config"]["local_reply"] = {"enabled": True}
        Path(deployment["file"]).write_text(json.dumps(deployment["config"]), encoding="utf-8")
    source_file = Path(workbench.__file__).resolve().parent / "web" / "workbench" / "admin.js"
    original_bytes = source_file.read_bytes()
    original = source_file.read_text(encoding="utf-8")
    response = application_for(deployment).test_client().get("/workbench-assets/admin.js", base_url=ORIGIN)
    assert response.status_code == 200
    if sample_enabled:
        expected = original.replace("CSV 演练", "样本货盘演练").replace(
            'entry?.inventory_source === "group-test-csv"',
            '["group-test-csv", "sample-miniapp-json"].includes(entry?.inventory_source)').replace(
            "本群 CSV 样本库存", "本机模拟小程序样本库存").replace(
            "测试群与正式群收件、外发能力一致，区别只在用途。外发默认关闭，逐群开启后仍须遵守独立的规则和发送开关。保存不启用规则、不回放历史、不发送消息。",
            "测试模式已启用本机样本求购原生引用回复；其他外发保持关闭。保存分组不启用规则、不回放历史、不发送消息。")
        assert response.get_data(as_text=True) == expected
        assert "样本货盘演练" in expected and "sample-miniapp-json" in expected
        assert "本机模拟小程序样本库存" in expected
        assert "测试模式已启用本机样本求购原生引用回复；其他外发保持关闭。" in expected
        assert "测试群与正式群收件、外发能力一致，区别只在用途。" not in expected
        assert "CSV 演练" not in expected and "本群 CSV 样本库存" not in expected
        assert response.headers["Cache-Control"] == "no-store" and "ETag" not in response.headers
    else:
        assert response.data == original_bytes
    assert source_file.read_bytes() == original_bytes
