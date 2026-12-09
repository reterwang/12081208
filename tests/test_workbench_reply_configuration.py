"""Configuration API and connected forwarding acceptance with in-memory transports."""
from copy import deepcopy
from io import BytesIO
from urllib.error import HTTPError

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


@pytest.mark.parametrize("scenario", ["purchase_first_matched", "purchase_first_empty", "new_seller_exposure", "purchase_arrival"])
def test_purchase_copy_sources_restore_backup_and_check_both_versions(application, case, scenario):
    admin = application.test_client()
    headers = login(admin, "reply_admin")
    operator = application.test_client()
    operator_headers = login(operator, "operator")
    initial = admin.get(PATH).json["scenarios"][scenario]
    group = next(item for item in initial["routes"] if item["route"] == case.route)
    global_draft = {"route": None, "scenario": scenario, "modes": {}, "expected_version": initial["global"]["version"],
        "expected_global_version": initial["global"]["version"], "variables": {"片段": "全局值"},
        "values": {"quote_enabled": True, "mention_enabled": False, "quote_text": "{片段}", "mention_text": "备用艾特"}}
    assert operator.put(PATH, headers=operator_headers, json=global_draft).status_code == 403
    assert admin.put(PATH, json=global_draft).status_code == 403
    saved = admin.put(PATH, headers=headers, json=global_draft)
    assert saved.status_code == 200, saved.json
    group = next(item for item in saved.json["routes"] if item["route"] == case.route)
    modes = {field: "inherit" for field in group["values"]}
    draft = {"route": case.route, "scenario": scenario, "modes": modes, "expected_version": group["version"],
        "expected_global_version": initial["global"]["version"], "values": {**group["values"], "quote_text": "本群备用 {片段}"},
        "variables": {"片段": {"mode": "inherit", "value": "本群备用值"}}}
    assert admin.put(PATH, headers=headers, json=draft).status_code == 409
    draft["expected_global_version"] = saved.json["global"]["version"]
    first = admin.put(PATH, headers=headers, json=draft)
    assert first.status_code == 200, first.json
    read = next(item for item in first.json["routes"] if item["route"] == case.route)
    assert read["effective"]["quote_text"] == "全局值" and read["effective"]["sources"]["quote_text"] == "global_default"
    assert read["values"]["quote_text"] == "本群备用 {片段}"
    assert admin.put(PATH, headers=headers, json=draft).status_code == 409
    draft.update(expected_version=read["version"], modes={**modes, "quote_text": "override"},
                 variables={"片段": {**read["variables"]["片段"], "mode": "override"}})
    restored = admin.put(PATH, headers=headers, json=draft)
    assert restored.status_code == 200, restored.json
    effective = next(item["effective"] for item in restored.json["routes"] if item["route"] == case.route)
    assert effective["quote_text"] == "本群备用 本群备用值" and effective["sources"]["quote_text"] == "group_override"
    assert effective["variables"]["片段"]["source"] == "group_override"


def test_connected_save_returns_only_the_structured_purchase_validation_error(case, tmp_path, monkeypatch):
    runtime = WorkbenchRemoteRuntime(base_url="http://127.0.0.1:1", username="offline",
                                    password_file=str(tmp_path / "never-read.key"))
    runtime._csrf = case.csrf["X-CSRF-Token"]

    def reject_in_memory(request, *, timeout):
        assert request.get_method() == "PUT" and request.selector == BRIDGE_PATH
        upstream = case.client.put(BRIDGE_PATH, headers=case.csrf, data=request.data, content_type="application/json")
        assert upstream.status_code == 400
        raise HTTPError(request.full_url, 400, "Bad Request", upstream.headers, BytesIO(upstream.data))

    monkeypatch.setattr(runtime._opener, "open", reject_in_memory)
    application = create_app(tmp_path / "connected-stock-claim", users=USERS, mode="connected", runtime=runtime)
    client = application.test_client()
    headers = login(client, "reply_admin")
    scenario = "purchase_first_empty"
    version = case.service.reply_configuration.snapshot(scenario)["global"]["version"]
    draft = {"scenario": scenario, "route": None, "modes": {}, "expected_version": version,
             "expected_global_version": version, "values": {"quote_enabled": True, "mention_enabled": False,
             "quote_text": "保证有货，现有99台，可直接下单", "mention_text": ""}}
    response = client.put(PATH, headers=headers, json=draft)
    assert response.status_code == 400
    assert response.json == {"scenario": scenario, "field": "quote_text", "reason": "unverified_inventory_claim",
                             "error": scenario + " quote_text：首查正文不能添加未经核实的数字、链接或可售承诺"}
    assert case.service.reply_configuration.snapshot(scenario)["global"]["version"] == version


@pytest.mark.parametrize("role", ["admin", "reply_admin"])
@pytest.mark.parametrize("scenario", ["publication_link_missing", "independent_advertisement", "new_seller_exposure", "purchase_arrival"])
def test_authorized_editor_saves_and_reads_through_the_real_runtime_roles(application, case, role, scenario):
    client = application.test_client()
    headers = login(client, role)
    before = deepcopy(case.store.actions())
    assert client.get(PATH).status_code == 200
    payload = edit(case.service.reply_configuration, case.route, values={"mention_text": "请按群规第1条补链接。"},
                   modes={"mention_text": "override"}, scenario=scenario)
    assert client.put(PATH, json=payload).status_code == 403
    response = client.put(PATH, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    current = next(item for item in response.json["routes"] if item["route"] == case.route)
    assert current["effective"]["mention_text"] == payload["values"]["mention_text"]
    assert current["effective"]["sources"]["mention_text"] == "group_override"
    assert case.store.actions() == before and not case.messenger.sends
    audit, = [item for item in case.store.evidence() if item["name"] == "wecom_reply_configuration_changed"]
    assert audit["data"]["operator"].endswith(role)


@pytest.mark.parametrize("scenario", ["publication_link_missing", "independent_advertisement"])
def test_operator_can_read_and_preview_but_cannot_save(application, case, scenario):
    client = application.test_client()
    assert client.get(PATH).status_code == 401
    headers = login(client, "operator")
    assert client.get(PATH).status_code == 200
    payload = edit(case.service.reply_configuration, values={"quote_text": "未保存的第1条引用正文\nhttps://example.test"}, scenario=scenario)
    before = deepcopy(case.store.actions()), deepcopy(case.store.evidence())
    preview = client.post(PATH + "/preview", headers=headers, json=payload)
    assert preview.status_code == 200, preview.text
    assert preview.json["quote_text"] == payload["values"]["quote_text"] and preview.json["valid"]
    assert client.put(PATH, headers=headers, json=payload).status_code == 403
    assert case.service.reply_configuration.snapshot(scenario)["global"]["version"] == 0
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
    draft = edit(case.service.reply_configuration, case.route, scenario="purchase_arrival")
    assert "arrival_push_records" not in state.json
    assert client.post(PATH + "/preview", headers=headers, json={**draft, "preview_event_id": "0" * 64}).status_code == 403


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
