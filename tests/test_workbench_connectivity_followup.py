"""Ordinary followups use an independently authorized durable text channel."""

from contextlib import ExitStack
import copy
from dataclasses import replace
from http.server import ThreadingHTTPServer
import json
import socket
from threading import Thread
import urllib.request
from urllib.parse import urlsplit

import pytest

from middle_platform.config import Settings
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.server import create_app as create_backend
from middle_platform.workbench import create_app as create_workbench
from middle_platform.workbench_group_send import AUTOMATIC_FOLLOWUP_ENTITY
from tests.test_scrm_automatic_group_followup import followup
from tests.test_trade_business import Backend, Messenger, Recognizer, product
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, BUYER, GROUP, ORIGIN, TEXT, _LocalResponse, wecom_workbench
from tests.test_workbench_connected_api import USERS, login
from tests.test_workbench_wecom_group_whitelist import submission
from werkzeug.serving import make_server


REAL_CONNECT = socket.socket.connect
REAL_CREATE_CONNECTION = socket.create_connection
REAL_RESOLVE = socket.getaddrinfo
REAL_OPEN = urllib.request.OpenerDirector.open


def serve(stack, server):
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()

    def stop():
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)
        assert not worker.is_alive()

    stack.callback(stop)
    return f"http://127.0.0.1:{server.server_port}"


class FollowupCase:
    def __init__(self, machine, directory, stack):
        self.machine, self.source, self.patch = machine, machine.case, machine.patch
        self.clock = self.source.trade.clock
        self.legacy = Messenger()
        self.backend = Backend()
        self.backend.permissions = {BUYER: {GROUP}}
        self.recognizer = Recognizer()
        self.recognizer.plans[TEXT] = [{"intent": "buy", "filters": {"model": "15 Pro"}, "quantity": 1}]
        self.catalog_key = directory / "catalog.key"
        self.catalog_key.write_text("independent-synthetic-catalog-source-" * 2, encoding="ascii")
        original = machine.scrm.CallbackHandler
        self.requests = []
        self.response_filter = lambda value: value
        case = self
        requests = self.requests

        class Handler(original):
            def automatic_followup_request(self, parsed):
                requests.append((self.command, parsed.path))
                return super().automatic_followup_request(parsed)

            def write_json(self, value, *arguments, **keywords):
                if self.path.startswith("/v1/channel/wecom-automatic-group-followup"):
                    value = case.response_filter(copy.deepcopy(value))
                return super().write_json(value, *arguments, **keywords)

        scrm_origin = serve(stack, ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        self.settings = replace(self.source.trade.settings, runtime_mode="full", runtime_source="synthetic",
            runtime_version="followup-16", data_dir=str(directory / "standard-full"), background_enabled=False,
            send_enabled=True, automatic_group_followup_enabled=True, automatic_group_followup_url=scrm_origin,
            automatic_group_followup_key_file=str(machine.key_file), wecom_group_mode="production",
            catalog_key_file=str(self.catalog_key))
        self.routes = [{"route": machine.target, "name": "合成普通跟进群"}]
        self.adapters = {"backend": self.backend, "messenger": self.legacy, "recognizer": self.recognizer,
            "clock": self.clock, "group_route_reader": lambda: self.routes}
        self.application = create_backend(self.settings, trade_adapters=self.adapters)
        self.service = self.application.extensions["trade_service"]
        self.source.trade.application = self.application
        self.source.trade.client = self.application.test_client()
        self.source.trade.service, self.source.trade.store = self.service, self.service.store
        self.source.trade.settings = self.settings
        self.ports = {urlsplit(scrm_origin).port}

        def local_connect(connection, address):
            assert address[0] == "127.0.0.1" and address[1] in self.ports
            return REAL_CONNECT(connection, address)

        def local_resolve(host, port, *arguments, **keywords):
            assert host == "127.0.0.1" and (int(port) == 0 or int(port) in self.ports)
            return REAL_RESOLVE(host, port, *arguments, **keywords)

        def local_open(opener, request, *arguments, **keywords):
            if request.full_url.startswith(ORIGIN + "/"):
                response = self.application.test_client().open(request.full_url[len(ORIGIN):], method=request.get_method(),
                    data=request.data, headers=dict(request.header_items()))
                assert response.status_code in {200, 202}, response.text
                if response.status_code == 202:
                    self.source.receipts.append(response.json)
                return _LocalResponse(response)
            address = urlsplit(request.full_url)
            assert address.hostname == "127.0.0.1" and address.port in self.ports
            return REAL_OPEN(opener, request, *arguments, **keywords)

        self.patch.setattr(socket.socket, "connect", local_connect)
        self.patch.setattr(socket, "create_connection", REAL_CREATE_CONNECTION)
        self.patch.setattr(socket, "getaddrinfo", local_resolve)
        self.patch.setattr(urllib.request.OpenerDirector, "open", local_open)
        self.backend_server = make_server("127.0.0.1", 0, self.application, threaded=True)
        backend_origin = serve(stack, self.backend_server)
        self.ports.add(urlsplit(backend_origin).port)
        self.frontend = create_workbench(directory / "connected", mode="connected", users=USERS,
            remote_url=backend_origin, remote_username=self.settings.operator_id,
            remote_password_file=self.settings.operator_key_file)
        self.web_origin = serve(stack, make_server("127.0.0.1", 0, self.frontend, threaded=True))
        self.ports.add(urlsplit(self.web_origin).port)
        self.client = self.frontend.test_client()
        self.csrf = login(self.client, "admin")
        response = self.client.get("/api/workbench/wecom-group-whitelist")
        assert response.status_code == 200, response.text
        current = response.json
        saved = self.client.put("/api/workbench/wecom-group-whitelist", headers=self.csrf,
            json=submission(current, {GROUP: "production"}))
        assert saved.status_code == 200, saved.text
        self.policy(aggregate_seconds=60, followup_daily_limit=4, unanswered_limit=1,
                    followup_start_hour=9, followup_end_hour=21)
        self.serial = 0

    def policy(self, **values):
        current = self.client.get("/api/state").json["policies"]
        result = self.client.post("/api/workbench/policies", headers=self.csrf,
            json={"expected_version": current["version"], "values": values, "reason": "合成普通跟进策略"})
        assert result.status_code == 200, result.text
        return result.json

    def callback(self, text=TEXT):
        self.serial += 1
        self.clock.advance(1)
        descriptor = self.machine.source("followup-" + str(self.serial), text=text)
        self.clock.advance(self.service.settings.batch_seconds + 1)
        self.run()
        return descriptor

    def run(self):
        response = self.application.test_client().post("/internal/run", json={"events": []},
            headers={"Authorization": "Bearer " + self.source.trade.credentials["internal"].read_text(encoding="utf-8")})
        assert response.status_code == 200, response.text
        return response.json

    def catalog(self, products):
        self.backend.products = products
        self.serial += 1
        self.clock.advance(1)
        response = self.application.test_client().post("/api/events", json={"scope": self.settings.scope,
            "event_id": "catalog-" + str(self.serial), "type": "catalog.changed", "group_id": "",
            "sender_id": "synthetic-catalog", "occurred_at": self.clock(), "content": {}},
            headers={"Authorization": "Bearer " + self.catalog_key.read_text(encoding="ascii")})
        assert response.status_code == 202, response.text
        self.run()

    def state(self):
        response = self.client.get("/api/state")
        assert response.status_code == 200, response.text
        return response.json

    def due(self):
        self.callback()
        self.catalog([product(model="15 Pro", group=GROUP)])
        self.clock.advance(60)
        self.run()
        action, = [row for row in self.state()["actions"] if row["payload"].get("followup")]
        return action

    def restart(self):
        self.application = create_backend(self.settings, trade_adapters=self.adapters)
        self.service = self.application.extensions["trade_service"]
        self.source.trade.application = self.application
        self.source.trade.service, self.source.trade.store = self.service, self.service.store
        self.source.trade.client = self.application.test_client()
        self.backend_server.app = self.application


@pytest.fixture
def connected_followup(followup, tmp_path):
    with ExitStack() as stack:
        yield FollowupCase(followup, tmp_path, stack)


def test_automatic_followup_requires_its_own_configuration_and_boolean_switch(tmp_path):
    settings = Settings.from_env({"TRADE_AUTOMATIC_GROUP_FOLLOWUP_ENABLED": "true",
        "TRADE_AUTOMATIC_GROUP_FOLLOWUP_URL": "http://127.0.0.1:19216",
        "TRADE_AUTOMATIC_GROUP_FOLLOWUP_KEY_FILE": str(tmp_path / "automatic.key")})
    assert settings.automatic_group_followup_enabled is True
    assert settings.readiness()["automatic_group_followup_configured"] is True
    assert Settings().automatic_group_followup_enabled is False
    with pytest.raises(ValueError, match="boolean"):
        Settings.from_env({"TRADE_AUTOMATIC_GROUP_FOLLOWUP_ENABLED": "maybe"})
    with pytest.raises(ValueError, match="automatic"):
        replace(settings, automatic_group_followup_url="https://example.invalid")


def test_normal_scrm_full_followup_pauses_and_direct_resume_preserves_original_receipt(connected_followup):
    case = connected_followup
    descriptor = case.callback()
    state = case.state()
    assert len(state["demands"]) == 1
    assert case.machine.calls == []
    assert len(case.legacy.sends) == 1, json.dumps(state["actions"], ensure_ascii=False)
    case.catalog([product(model="15 Pro", group=GROUP)])
    case.clock.advance(59)
    case.run()
    assert case.machine.calls == []
    case.clock.advance(1)
    case.run()
    assert len(case.machine.calls) == 1, json.dumps(case.state(), ensure_ascii=False)
    demand, = case.state()["demands"]
    assert demand["state"] == "paused" and demand["pause_reason"] == "no_response"
    assert demand["unanswered"] == 1 and sum(demand["quota"].values()) == 1
    actions = [item for item in case.state()["actions"] if item["payload"].get("followup")]
    action, = actions
    assert action["state"] == "submitted" and action["outcome"]["receiver_visible"] is False
    assert action["payload"]["automatic_group_followup"]["entries"] == [
        {"demand_id": demand["id"], "condition_version": demand["condition_version"], "sources": [descriptor]}]
    assert case.machine.calls[0][0] == 11029 and case.machine.calls[0][1]["conversation_id"] == GROUP
    assert action["action_key"].startswith("followup:") and "operator" not in action["outcome"]
    before = len(case.requests)
    case.state()
    case.state()
    assert len(case.requests) == before
    case.clock.advance(1)
    resumed = case.client.post(f"/api/matters/demand/{demand['id']}/decisions", headers=case.csrf,
        json={"decision": "resume", "expected_version": demand["_version"], "reason": "合成正常恢复"})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json["state"] == "active" and resumed.json["unanswered"] == 0
    assert resumed.json["pause_reason"] == "" and resumed.json["automation_after"] == case.clock()
    case.run()
    assert len(case.machine.calls) == 1
    retained = next(item for item in case.state()["actions"] if item["action_key"] == action["action_key"])
    assert retained["state"] == "submitted" and retained["action_key"] == action["action_key"]


@pytest.mark.parametrize("decision", ["unknown", "submitted"])
def test_original_followup_key_is_only_inspected_after_uncertainty_and_standard_restart(connected_followup, decision):
    case = connected_followup
    case.machine.vendor_result["decision"] = decision
    original = case.due()
    assert original["state"] == decision and original["outcome"]["receiver_visible"] is False
    assert len(case.machine.calls) == 1
    posts = sum(method == "POST" for method, _path in case.requests)
    case.clock.advance(1)
    case.restart()
    case.run()
    retained = next(row for row in case.state()["actions"] if row["action_key"] == original["action_key"])
    assert retained["state"] == decision and retained["attempts"] == 1
    assert retained["payload"] == original["payload"]
    assert sum(method == "POST" for method, _path in case.requests) == posts == 1
    assert len(case.machine.calls) == 1
    demand, = case.state()["demands"]
    assert demand["unanswered"] == 1 and sum(demand["quota"].values()) == 1


@pytest.mark.parametrize("reason", ["disabled", "receipt_contract_unverified"])
def test_missing_independent_followup_permission_releases_once_without_generic_fallback(connected_followup, reason):
    case = connected_followup
    if reason == "disabled":
        case.service.settings = replace(case.service.settings, automatic_group_followup_enabled=False)
    else:
        case.patch.setattr(case.machine.scrm, "AUTOMATIC_GROUP_FOLLOWUP_RECEIPT_VERIFIER", None)
    action = case.due()
    assert action["state"] == "blocked"
    assert action["outcome"]["reason"] == "automatic_followup_" + reason
    assert action["outcome"]["definitely_not_sent"] is True
    assert case.machine.calls == [] and len(case.legacy.sends) == 1
    demand, = case.state()["demands"]
    assert demand["unanswered"] == 0 and sum(demand["quota"].values()) == 0
    case.run()
    assert case.machine.calls == []
    retained = next(row for row in case.state()["actions"] if row["action_key"] == action["action_key"])
    assert retained["action_key"] == action["action_key"]


def test_followup_receipt_requires_exact_types_and_retains_allowance_on_mismatched_association(connected_followup):
    case = connected_followup

    def corrupt(value):
        if value.get("entries"):
            value["entries"][0]["condition_version"] = True
        return value

    case.response_filter = corrupt
    action = case.due()
    assert action["state"] == "unknown" and action["outcome"]["receiver_visible"] is False
    assert len(case.machine.calls) == 1
    case.run()
    assert len(case.machine.calls) == 1
    demand, = case.state()["demands"]
    assert demand["unanswered"] == 1 and sum(demand["quota"].values()) == 1


@pytest.mark.parametrize("mode", ["default_off", "invalid_key"])
def test_standard_followup_readiness_reports_independent_switch_and_configuration_absence(connected_followup, mode):
    case = connected_followup
    if mode == "default_off":
        case.settings = replace(case.settings, automatic_group_followup_enabled=False)
    else:
        invalid = case.catalog_key.parent / "invalid.key"
        invalid.write_text("short-synthetic-key", encoding="ascii")
        case.settings = replace(case.settings, automatic_group_followup_key_file=str(invalid))
    case.restart()
    runtime = case.state()["readiness"]["runtime"]
    channel = runtime["automatic_group_followup"]
    module = runtime["modules"]["followups"]
    assert channel["adapter_loaded"] is True and channel["configured"] is False
    assert channel["contract_verified"] is False and channel["live"] == "not_verified"
    assert module["switch_on"] is (mode == "invalid_key")
    assert "automatic_followup_channel" in module["missing"]
    assert module["dependencies"]["automatic_followup_channel"]["adapter_loaded"] is True
    assert case.requests == [] and case.machine.calls == []


@pytest.mark.parametrize("phase", ["capability", "final_route"])
@pytest.mark.parametrize("change", ["pause", "whitelist"])
@pytest.mark.parametrize("same_route", [False, True])
def test_final_route_read_cannot_send_after_public_group_control_changes(connected_followup, phase, change, same_route):
    case = connected_followup
    other_group = "R:independent-followup-group"
    case.routes.append({"route": {**case.machine.target, "group_id": other_group}, "name": "独立合成群"})
    current = case.client.get("/api/workbench/wecom-group-whitelist").json
    saved = case.client.put("/api/workbench/wecom-group-whitelist", headers=case.csrf,
        json=submission(current, {GROUP: "production", other_group: "production"}))
    assert saved.status_code == 200, saved.text
    case.clock.advance(1)
    response = case.application.test_client().post("/api/events", json={**case.machine.target,
        "group_id": other_group, "conversation_id": other_group,
        "event_id": wecom_event_id(BINDING, ACCOUNT, other_group, "independent-control-group-input"),
        "message_id": "independent-control-group-input", "type": "wechat.message", "direction": "in",
        "sender_id": "independent-other-group-member", "occurred_at": case.clock(),
        "content": {"text": "独立群普通交流", "media": []}},
        headers={"Authorization": "Bearer " + case.source.trade.credentials["api"].read_text(encoding="utf-8")})
    assert response.status_code == 202 and response.json["accepted"] is True
    backend_client = case.application.test_client()
    logged_in = backend_client.post("/api/session", json={"username": case.settings.operator_id,
        "password": case.source.trade.credentials["operator"].read_text(encoding="utf-8")})
    assert logged_in.status_code == 200
    csrf = {"X-CSRF-Token": logged_in.json["csrf"]}
    decisions = []

    def change_group():
        group = GROUP if same_route else other_group
        if change == "pause":
            response = backend_client.post("/api/workbench/bridge/controls", headers=csrf,
                json={"scope_type": "group", "scope_id": group, "paused": True, "reason": "外部读取期间公开暂停指定群"})
        else:
            response = backend_client.put("/api/workbench/bridge/wecom-group-whitelist", headers=csrf,
                json=submission(saved.json, {group: "off"}))
        assert response.status_code == 200, response.text
        decisions.append(response.json)

    if phase == "capability":
        original = case.service.messenger.channel.availability

        def read_capability(target):
            reason = original(target)
            assert reason is None
            change_group()
            return reason

        case.patch.setattr(case.service.messenger.channel, "availability", read_capability)
    else:
        original = case.service.group_whitelist.reader
        reads = []

        def read_routes():
            rows = original()
            if case.service.store.list(AUTOMATIC_FOLLOWUP_ENTITY):
                reads.append(len(reads) + 1)
                if len(reads) == 2:
                    change_group()
            return rows

        case.patch.setattr(case.service.group_whitelist, "reader", read_routes)
    action = case.due()
    assert len(decisions) == 1
    assert any(method == "GET" for method, _path in case.requests)
    if same_route:
        assert case.machine.calls == [] and not any(method == "POST" for method, _path in case.requests)
        assert action["state"] == "blocked" and action["outcome"]["definitely_not_sent"] is True
        demand, = case.state()["demands"]
        assert demand["unanswered"] == 0 and sum(demand["quota"].values()) == 0
    else:
        assert len(case.machine.calls) == 1 and action["state"] == "submitted"


def test_aggregated_followup_keeps_every_entry_and_every_event_in_its_actual_source_batch(connected_followup):
    case = connected_followup
    descriptors = []
    second_text = "求购16 Pro 256G 1台"
    case.recognizer.plans[second_text] = [{"intent": "buy", "filters": {"model": "16 Pro"}, "quantity": 1}]
    for index, text in enumerate((TEXT, second_text)):
        case.clock.advance(1)
        descriptors.append(case.machine.source("aggregate-source-" + str(index), text=text))
    case.clock.advance(case.service.settings.batch_seconds + 1)
    case.run()
    demands = case.state()["demands"]
    assert len(demands) == 2
    case.catalog([product(model="15 Pro", group=GROUP), product("p2", model="16 Pro", group=GROUP)])
    case.clock.advance(60)
    case.run()
    action, = [row for row in case.state()["actions"] if row["payload"].get("followup")]
    assert action["state"] == "submitted" and len(case.machine.calls) == 1
    entries = action["payload"]["automatic_group_followup"]["entries"]
    assert {entry["demand_id"] for entry in entries} == {row["id"] for row in demands}
    assert len(entries) == 2 and all(entry["sources"] == descriptors for entry in entries)
    assert all(type(entry["condition_version"]) is int and entry["condition_version"] == 1 for entry in entries)


@pytest.mark.parametrize("withdraw_stock", [False, True])
def test_catalog_accepted_during_last_channel_capability_prevents_stale_followup(connected_followup, withdraw_stock):
    case = connected_followup
    observed = []

    def change_inventory(value):
        if value.get("available") is True and withdraw_stock:
            case.backend.products = []
            response = case.application.test_client().post("/api/events", json={"scope": case.settings.scope,
                "event_id": "catalog-during-final-capability", "type": "catalog.changed", "group_id": "",
                "sender_id": "synthetic-catalog", "occurred_at": case.clock(), "content": {}},
                headers={"Authorization": "Bearer " + case.catalog_key.read_text(encoding="ascii")})
            assert response.status_code == 202 and response.json["accepted"] is True
            observed.append(response.json)
        return value

    case.response_filter = change_inventory
    action = case.due()
    if withdraw_stock:
        assert len(observed) == 1
        assert case.machine.calls == [] and not any(method == "POST" for method, _path in case.requests)
        assert action["state"] == "blocked" and action["outcome"]["definitely_not_sent"] is True
        demand, = case.state()["demands"]
        assert demand["unanswered"] == 0 and sum(demand["quota"].values()) == 0
    else:
        assert len(case.machine.calls) == 1 and action["state"] == "submitted"


@pytest.mark.parametrize("phase", ["capability", "final_route"])
@pytest.mark.parametrize("kind", ["condition", "claim"])
@pytest.mark.parametrize("same_route", [False, True])
def test_new_related_input_stops_followup_without_blocking_other_groups(connected_followup, phase, kind, same_route):
    case = connected_followup
    other_group = "R:independent-followup-group"
    case.routes.append({"route": {**case.machine.target, "group_id": other_group}, "name": "独立合成群"})
    current = case.client.get("/api/workbench/wecom-group-whitelist").json
    saved = case.client.put("/api/workbench/wecom-group-whitelist", headers=case.csrf,
        json=submission(current, {GROUP: "production", other_group: "production"}))
    assert saved.status_code == 200, saved.text
    observed = []

    def accept_input():
        group = GROUP if same_route else other_group
        message = "accepted-during-" + phase + "-" + kind
        content = {"text": "需求改为两台" if kind == "condition" else "拿了", "media": []}
        if kind == "claim":
            content["wecom_posting"] = {"quote_status": "linked", "reply_text": "拿了",
                "quoted_message_id": "synthetic-stock-original"}
        response = case.application.test_client().post("/api/events", json={**case.machine.target,
            "group_id": group, "conversation_id": group, "event_id": wecom_event_id(BINDING, ACCOUNT, group, message),
            "message_id": message, "type": "wechat.message", "direction": "in", "sender_id": BUYER,
            "occurred_at": case.clock(), "content": content},
            headers={"Authorization": "Bearer " + case.source.trade.credentials["api"].read_text(encoding="utf-8")})
        assert response.status_code == 202 and response.json["accepted"] is True and "ignored" not in response.json
        observed.append(response.json)

    if phase == "capability":
        def receive_capability(value):
            if value.get("available") is True:
                accept_input()
            return value

        case.response_filter = receive_capability
    else:
        original = case.service.group_whitelist.reader
        reads = []

        def read_routes():
            rows = original()
            if case.service.store.list(AUTOMATIC_FOLLOWUP_ENTITY):
                reads.append(len(reads) + 1)
                if len(reads) == 2:
                    accept_input()
            return rows

        case.patch.setattr(case.service.group_whitelist, "reader", read_routes)
    action = case.due()
    assert len(observed) == 1
    if same_route:
        assert case.machine.calls == [] and not any(method == "POST" for method, _path in case.requests)
        assert action["state"] == "blocked" and action["outcome"]["definitely_not_sent"] is True
        demand, = case.state()["demands"]
        assert demand["unanswered"] == 0 and sum(demand["quota"].values()) == 0
    else:
        assert len(case.machine.calls) == 1 and action["state"] == "submitted"
