import hashlib
import json
import socket
import urllib.request

import pytest

from middle_platform import workbench_api
from middle_platform.contracts import IntegrationUnavailable
from tests.test_workbench_bridge import BridgeHarness, PREFIX


USERS = {"admin": {"password": "offline-admin", "role": "admin"},
         "operator": {"password": "offline-operator", "role": "operator"}}
SETTINGS_PATH = "/api/settings/wecom-reply-templates"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("WeCom reply tests must stay offline")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)


def login(client, username="admin"):
    result = client.post("/api/session", json={"username": username, "password": USERS[username]["password"]})
    assert result.status_code == 200
    return {"X-CSRF-Token": result.json["csrf"]}


def setup_workbench(directory):
    return workbench_api.create_app(directory, users=USERS, initial_scenario="empty").test_client()


def enter_purchase(client, headers, conditions):
    response = client.post("/api/simulation/messages", json={"text": "求购 " + conditions, "sender_id": "M01",
                            "group_id": "G01", "account_id": "A01"}, headers=headers)
    assert response.status_code == 200
    return response.json


def run_purchase(client, headers, conditions):
    source = enter_purchase(client, headers, conditions)
    assert client.post("/api/simulation/advance", json={"seconds": 31}, headers=headers).status_code == 200
    state = client.get("/api/state").json
    assert len(state["demands"]) == 1
    return source, "/api/matters/demand/" + state["demands"][0]["id"]


def test_templates_are_admin_versioned_and_persist_without_running_trade_work(tmp_path):
    client = setup_workbench(tmp_path)
    assert client.get(SETTINGS_PATH).status_code == 401
    operator = login(client, "operator")
    defaults = client.get(SETTINGS_PATH).json
    payload = {"matched": "已为你核对：{group_result}{other_result}。", "empty": defaults["empty"],
               "expected_version": defaults["_version"]}
    assert client.put(SETTINGS_PATH, json=payload, headers=operator).status_code == 403
    admin = login(client)
    assert client.put(SETTINGS_PATH, json=payload).status_code == 403
    saved = client.put(SETTINGS_PATH, json=payload, headers=admin)
    assert saved.status_code == 200
    assert saved.json["_version"] == defaults["_version"] + 1
    assert client.put(SETTINGS_PATH, json=payload, headers=admin).status_code == 409
    assert client.get("/api/state").json["actions"] == []
    reopened = setup_workbench(tmp_path)
    login(reopened, "operator")
    assert reopened.get(SETTINGS_PATH).json == saved.json


@pytest.mark.parametrize(("budget", "scenario", "expected"), [
    (3000, "matched", "已核实 6 台"), (2700, "empty", "未找到符合条件的库存样本"),
])
def test_sample_lookup_uses_the_saved_template_and_the_original_message(tmp_path, monkeypatch, budget, scenario, expected):
    client = setup_workbench(tmp_path)
    admin = login(client)
    config = client.get(SETTINGS_PATH).json
    assert client.put(SETTINGS_PATH, json={"matched": "查货结果：{group_result}{other_result}。",
        "empty": "本次查数：{group_result}{other_result}。", "expected_version": config["_version"]},
        headers=admin).status_code == 200
    source, route = run_purchase(client, admin, f"iPhone 15 Pro 256G 黑色 靓机 {budget}以内 1台")
    runtime = client.application.extensions["workbench_runtime"]
    before = runtime.store.actions(), runtime.sandbox.snapshot()["inbox"]

    def forbidden_query(*args, **kwargs):
        pytest.fail("reading the quote preview must not query inventory")

    monkeypatch.setattr(runtime.service.backend, "query_goods", forbidden_query)
    preview = client.get(route).json["wecom_reply_preview"]
    assert preview["template"] == scenario and preview["template_version"] == config["_version"] + 1
    assert preview["text"].startswith("【样本库存｜仅供演练，不代表真实可售库存，不可下单】")
    assert ("查货结果" if scenario == "matched" else "本次查数") in preview["text"]
    assert expected in preview["text"] and "http" not in preview["text"]
    assert preview["quote"] == {"message_id": source["event_id"], "event_id": source["event_id"],
                                 "sender_id": "M01", "conversation_id": "G01"}
    assert preview["sendable"] is False
    assert (runtime.store.actions(), runtime.sandbox.snapshot()["inbox"]) == before


def test_following_messages_do_not_replace_the_original_quote_or_disclose_other_group(tmp_path):
    client = setup_workbench(tmp_path)
    admin = login(client)
    conditions = "iPhone 15 Pro 256G 黑色 95新 2900以内 1台"
    original, route = run_purchase(client, admin, conditions)
    repeated, _ = run_purchase(client, admin, conditions)
    preview = client.get(route).json["wecom_reply_preview"]
    assert original["event_id"] != repeated["event_id"]
    assert preview["quote"]["message_id"] == original["event_id"]
    assert preview["template"] == "empty"
    assert "其他可查" not in preview["text"] and "4 台" not in preview["text"]


@pytest.mark.parametrize("deduced_snapshot", [None, {"synthetic": True, "permission_checked": True, "catalog_version": 2}])
def test_failed_or_incomplete_refresh_invalidates_an_earlier_matching_preview(tmp_path, monkeypatch, deduced_snapshot):
    client = setup_workbench(tmp_path)
    admin = login(client)
    conditions = "iPhone 15 Pro 256G 黑色 靓机 3000以内 1台"
    _, route = run_purchase(client, admin, conditions)
    assert client.get(route).json["wecom_reply_preview"]["template"] == "matched"
    runtime = client.application.extensions["workbench_runtime"]

    def query(*args, **kwargs):
        if deduced_snapshot is None:
            raise IntegrationUnavailable("offline query failed")
        return deduced_snapshot

    monkeypatch.setattr(runtime.service.backend, "query_goods", query)
    run_purchase(client, admin, conditions)
    preview = client.get(route).json["wecom_reply_preview"]
    assert preview["reason"] == "inventory_unverified" and preview["template"] is None
    assert "暂未能核实" in preview["text"] and "未找到" not in preview["text"]


def test_revoked_simulation_permission_hides_previous_sample_stock(tmp_path):
    client = setup_workbench(tmp_path)
    admin = login(client)
    _, route = run_purchase(client, admin, "iPhone 15 Pro 256G 黑色 靓机 3000以内 1台")
    assert client.get(route).json["wecom_reply_preview"]["template"] == "matched"
    response = client.post("/api/simulation/catalog", json={"permissions": {"M01": ["G02"]}}, headers=admin)
    assert response.status_code == 200
    preview = client.get(route).json["wecom_reply_preview"]
    assert preview["reason"] == "inventory_unverified" and preview["sendable"] is False
    assert "已核实 6 台" not in preview["text"]


def test_connected_preview_keeps_the_vendor_message_id_and_rejects_stale_or_ambiguous_evidence(tmp_path, monkeypatch):
    bridge = BridgeHarness(tmp_path)
    bridge.login()
    bridge.backend.data_source, bridge.backend.dataset_id = "sample", "synthetic-catalog"
    bridge.backend.scope, bridge.backend.group_id = bridge.store.scope, "g1"
    query_goods = bridge.backend.query_goods

    def sample_goods(*args, **kwargs):
        result = query_goods(*args, **kwargs)
        result.pop("synthetic", None)
        return {**result, "data_source": "sample", "dataset_id": bridge.backend.dataset_id,
                "query_evidence": {**result["query_evidence"], "source": {**result["query_evidence"]["source"],
                    "domain": "sample", "dataset_id": bridge.backend.dataset_id}}}

    def forbidden_link(*args, **kwargs):
        pytest.fail("sample inventory preview must never create a buyer result link")

    monkeypatch.setattr(bridge.backend, "query_goods", sample_goods)
    monkeypatch.setattr(bridge.backend, "result_link", forbidden_link)
    event = {"scope": bridge.store.scope, "type": "wechat.message", "direction": "in", "sender_id": "buyer",
             "group_id": "g1", "conversation_id": "g1", "account_id": "wecom-account", "binding_id": "wecom-binding",
             "message_id": "90000100443808", "occurred_at": int(bridge.clock()),
             "content": {"text": "bridge-buy", "media": []}}
    identity = json.dumps([event[key] for key in ("binding_id", "account_id", "conversation_id", "message_id")],
                          separators=(",", ":"))
    event["event_id"] = "scrm:wecom:" + hashlib.sha256(identity.encode()).hexdigest()
    receipt = bridge.client.post("/api/events", json=event, headers=bridge.token("api")).json
    bridge.clock.advance(31)
    bridge.worker()
    demand = bridge.store.list("demand")[0]
    check = bridge.store.get("match_check", demand["id"])
    assert check["status"] == "checked" and check["dataset_id"] == bridge.backend.dataset_id
    assert len(bridge.backend.queries) == 1
    route = PREFIX + "/matters/demand/" + demand["id"]
    actions, sends = bridge.store.actions(), list(bridge.messenger.sends)
    assert sends == [] and all(action["kind"] != "message" for action in actions)
    preview = bridge.client.get(route).json["wecom_reply_preview"]
    assert preview["quote"]["message_id"] == event["message_id"] != preview["quote"]["event_id"]
    assert preview["reason"] == "native_quote_unverified" and preview["sendable"] is False
    assert f"已核实 {bridge.backend.products[0]['quantity']} 台" in preview["text"]
    bridge.store.put("match_check", demand["id"], {**check, "condition_version": 0})
    unverified = bridge.client.get(route).json["wecom_reply_preview"]
    assert unverified["status"] == "blocked" and unverified["template"] is None
    assert "暂未能核实" in unverified["text"] and "未找到" not in unverified["text"]
    bridge.store.put("match_check", demand["id"], check)
    batch = bridge.store.get("batch", receipt["batch_id"])
    bridge.store.put("batch", batch["id"], {**batch, "events": [event, {**event, "message_id": "different"}]})
    ambiguous = bridge.client.get(route).json["wecom_reply_preview"]
    assert ambiguous["quote"] is None and ambiguous["reason"] == "quote_source_unverified"
    bridge.store.put("batch", batch["id"], {**batch, "events": [{**event, "sender_id": "different"}]})
    assert bridge.client.get(route).json["wecom_reply_preview"]["quote"] is None
    assert (bridge.store.actions(), bridge.messenger.sends) == (actions, sends)
    assert len(bridge.backend.queries) == 1
