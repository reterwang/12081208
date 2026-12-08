"""Configuration API and connected forwarding acceptance with in-memory transports."""
from copy import deepcopy

import pytest

from middle_platform.workbench_api import create_app
from middle_platform.workbench_remote import WorkbenchRemoteRuntime, _RemoteStatus
from middle_platform.wecom_reply_configuration import reply_configuration_shell
from tests.test_wecom_reply_configuration import edit
from tests.test_workbench_wecom_group_rules import case, offline


PATH = "/api/workbench/wecom-reply-configuration"
BRIDGE_PATH = "/api/workbench/bridge/wecom-reply-configuration"
USERS = {role: {"password": "isolated-" + role, "role": role} for role in ("admin", "operator", "reply_admin")}


def login(client, role):
    response = client.post("/api/session", json={"username": role, "password": USERS[role]["password"]})
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json["csrf"]}


@pytest.fixture(params=["local", "forwarded"])
def application(case, tmp_path, monkeypatch, request):
    manager = case.client.application.extensions["workbench_bridge"]
    runtime = manager
    if request.param == "forwarded":
        runtime = WorkbenchRemoteRuntime(base_url="http://127.0.0.1:1", username="offline",
                                        password_file=str(tmp_path / "never-read.key"))
        runtime._csrf = case.csrf["X-CSRF-Token"]

        def request_in_memory(method, path, payload=None, **options):
            assert path != "/api/workbench/bridge/state", "reply configuration must not read business state"
            response = case.client.open(path, method=method, json=payload, headers=options.get("headers"))
            if response.status_code >= 400:
                raise _RemoteStatus(response.status_code)
            return response.json

        monkeypatch.setattr(runtime, "_exchange", request_in_memory)
    return create_app(tmp_path / "configuration-ui", users=USERS, mode="connected", runtime=runtime)


@pytest.mark.parametrize("role", ["admin", "reply_admin"])
def test_authorized_editor_saves_and_reads_through_the_real_runtime_roles(application, case, role):
    client = application.test_client()
    headers = login(client, role)
    before = deepcopy(case.store.actions())
    assert client.get(PATH).status_code == 200
    payload = edit(case.service.reply_configuration, case.route, values={"mention_text": "请按群规第1条补链接。"},
                   modes={"mention_text": "override"})
    assert client.put(PATH, json=payload).status_code == 403
    response = client.put(PATH, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    current = next(item for item in response.json["routes"] if item["route"] == case.route)
    assert current["effective"]["mention_text"] == payload["values"]["mention_text"]
    assert current["effective"]["sources"]["mention_text"] == "group_override"
    assert case.store.actions() == before and not case.messenger.sends
    audit, = [item for item in case.store.evidence() if item["name"] == "wecom_reply_configuration_changed"]
    assert audit["data"]["operator"].endswith(role)


def test_operator_can_read_and_preview_but_cannot_save(application, case):
    client = application.test_client()
    assert client.get(PATH).status_code == 401
    headers = login(client, "operator")
    assert client.get(PATH).status_code == 200
    payload = edit(case.service.reply_configuration, values={"quote_text": "未保存的第1条引用正文\nhttps://example.test"})
    before = deepcopy(case.store.actions()), deepcopy(case.store.evidence())
    preview = client.post(PATH + "/preview", headers=headers, json=payload)
    assert preview.status_code == 200, preview.text
    assert preview.json["quote_text"] == payload["values"]["quote_text"] and preview.json["valid"]
    assert client.put(PATH, headers=headers, json=payload).status_code == 403
    assert case.service.reply_configuration.snapshot()["global"]["version"] == 0
    assert (case.store.actions(), case.store.evidence()) == before


def test_configuration_rejects_conflicts_forged_actors_and_cross_origin(application, case):
    client = application.test_client()
    headers = login(client, "reply_admin")
    payload = edit(case.service.reply_configuration)
    assert client.put(PATH, headers=headers, json={**payload, "_operator": {"id": "admin", "role": "admin"}}).status_code == 400
    assert client.put(PATH, headers={**headers, "Origin": "https://other.invalid"}, json=payload).status_code == 403
    assert client.put(PATH, headers=headers, json={**payload, "values": {**payload["values"], "quote_text": "新通用文案"}}).status_code == 200
    assert client.put(PATH, headers=headers, json=payload).status_code == 409
    assert client.post(PATH + "/preview", headers=headers, json=payload).status_code == 409
    assert client.get(PATH).json["global"]["values"]["quote_text"] == "新通用文案"


def test_reply_editor_uses_an_empty_configuration_shell_and_cannot_change_business(application, case, monkeypatch):
    client = application.test_client()
    headers = login(client, "reply_admin")
    runtime = application.extensions["workbench_runtime"]
    monkeypatch.setattr(runtime, "snapshot", lambda *args: pytest.fail("reply editor must not read business state"))
    state = client.get("/api/workbench/state")
    assert state.status_code == 200, state.text
    assert state.json["operator"]["role"] == "reply_admin" and state.json["reply_configuration_only"]
    assert state.json["synthetic"] is None
    assert state.json["demands"] == state.json["actions"] == state.json["issues"] == []
    assert client.get("/api/workbench/connection").status_code == 200
    assert client.post("/api/workbench/controls", headers=headers,
                       json={"scope_type": "global", "scope_id": "all", "paused": True, "reason": "forged"}).status_code == 403
    assert client.put("/api/workbench/wecom-group-rules/activation", headers=headers,
                      json={"route": case.route, "rule": "purchase_lookup", "enabled": True}).status_code == 403
    assert client.put("/api/workbench/wecom-patrol-members", headers=headers, json={}).status_code == 403
    assert client.get("/api/workbench/wecom-group-rules").status_code == 403
    draft = edit(case.service.reply_configuration, case.route)
    assert client.post(PATH + "/preview", headers=headers, json={**draft, "preview_event_id": "historical"}).status_code == 403


def test_preview_event_id_cannot_replace_exact_route_or_appear_in_a_save(application, case):
    client = application.test_client()
    headers = login(client, "admin")
    draft = {**edit(case.service.reply_configuration, case.route), "preview_event_id": "unavailable-event"}
    assert client.post(PATH + "/preview", headers=headers, json=draft).status_code == 400
    wrong_route = {**draft, "route": {**case.route, "binding_id": "not-authorized"}}
    assert client.post(PATH + "/preview", headers=headers, json=wrong_route).status_code == 403
    assert client.put(PATH, headers=headers, json=draft).status_code == 400


@pytest.mark.parametrize("mode,expected", [("simulation", True), ("connected", None)])
def test_reply_configuration_shell_preserves_unknown_connected_environment(mode, expected):
    shell = reply_configuration_shell({"id": "copy", "role": "reply_admin"}, mode)
    assert shell["synthetic"] is expected


def test_connected_bridge_respects_forwarded_copy_role_without_granting_other_roles(case):
    payload = edit(case.service.reply_configuration)
    forwarded = {**payload, "_operator": {"id": "copy", "role": "reply_admin"}}
    assert case.client.put(BRIDGE_PATH, headers=case.csrf, json=forwarded).status_code == 200
    assert case.client.put(BRIDGE_PATH, headers=case.csrf,
                           json={**payload, "_operator": {"id": "operator", "role": "operator"}}).status_code == 403
    assert case.client.put("/api/workbench/bridge/wecom-group-rules/activation", headers=case.csrf,
        json={"route": case.route, "rule": "purchase_lookup", "enabled": True,
              "_operator": {"id": "copy", "role": "reply_admin"}}).status_code == 403
