"""Isolated connected patrol controls and persistent message acceptance."""
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
from threading import Event, Thread, current_thread, local
import urllib.request
from urllib.parse import urlsplit

import pytest
from werkzeug.serving import make_server

from middle_platform.config import Settings
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.server import create_app as create_backend
from middle_platform.workbench import create_app as create_workbench
from tests.test_trade_business import Backend, Clock, Messenger, Recognizer
from tests.test_wecom_workbench_ingress import (
    ACCOUNT, BINDING, GROUP, ORIGIN, _LocalResponse, callback, wecom_workbench,
)


MEMBERS_PATH = "/api/workbench/wecom-patrol-members"
CONTROLS_PATH = "/api/workbench/wecom-patrol-controls"
WHITELIST_PATH = "/api/workbench/wecom-group-whitelist"
ROUTE = {"scope": "connected-patrol-20", "account_id": "synthetic-receiver",
         "binding_id": "synthetic-binding", "group_id": "R:synthetic-patrol"}
OTHER_ROUTE = {**ROUTE, "account_id": "other-receiver", "binding_id": "other-binding", "group_id": "R:other-patrol"}
SELLER, STAFF = "synthetic-seller", "synthetic-staff"
TEXT = "出售 iPhone 15 Pro 256G 报价2800元"
USERS = {role: {"password": "patrol-" + role, "role": role} for role in ("admin", "operator", "reply_admin")}
REAL_CONNECT, REAL_RESOLVE = socket.socket.connect, socket.getaddrinfo
REAL_CREATE_CONNECTION, REAL_OPEN = socket.create_connection, urllib.request.OpenerDirector.open
REAL_SOCKETPAIR = socket.socketpair


def login(client, role="admin"):
    response = client.post("/api/session", json={"username": role, "password": USERS[role]["password"]})
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json["csrf"]}


def confirmation(snapshot, employees=(STAFF,)):
    return {"route": snapshot["route"], "roster_revision": snapshot["roster_revision"],
            "expected_version": snapshot["version"], "employee_ids": list(employees)}


class PatrolCase:
    def __init__(self, directory, stack, *, route=ROUTE, other_route=OTHER_ROUTE, clock=None, credentials=None, ports=None):
        self.route = route
        self.clock = clock or Clock()
        self.entered, self.release = Event(), Event()
        self.block_classifier = False
        self.members_available = True
        self.product_status = "verified_product_link"
        self.members = {SELLER: "seller-tenure", STAFF: "staff-tenure"}
        self.routes = [{"route": route, "name": "合成巡检群" + str(index)}
                       for index, route in enumerate((route, other_route), 1)]
        self.credentials = credentials or {}
        if not credentials:
            for role in ("api", "internal", "operator"):
                path = directory / (role + ".key")
                path.write_text("synthetic-patrol-credential-" + role * 32, encoding="utf-8")
                self.credentials[role] = str(path)
        self.settings = Settings(scope=route["scope"], data_dir=str(directory / "backend"),
            runtime_mode="full", runtime_source="synthetic", runtime_version="patrol-20",
            wecom_group_mode="production", background_enabled=False, batch_seconds=1,
            send_enabled=False, reply_planning_enabled=False, posting_compliance_enabled=True,
            posting_reminders_enabled=True, **{role + "_key_file": path for role, path in self.credentials.items()})
        self.messenger, self.backend, self.recognizer = Messenger(), Backend(), Recognizer()
        self.adapters = {"clock": self.clock, "backend": self.backend, "messenger": self.messenger,
            "recognizer": self.recognizer, "group_route_reader": lambda: self.routes,
            "posting_roster_reader": self.read_members, "posting_classifier": self.classify,
            "posting_product_reader": self.read_product}
        self.application = create_backend(self.settings, trade_adapters=self.adapters)
        self.service = self.application.extensions["trade_service"]
        self.store = self.service.store
        self.server = make_server("127.0.0.1", 0, self.application, threaded=True)
        if ports is not None:
            ports.add(self.server.server_port)
        self.worker = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.worker.start()
        stack.callback(self.stop)
        self.frontend = create_workbench(directory / "frontend", mode="connected", users=USERS,
            remote_url=f"http://127.0.0.1:{self.server.server_port}", remote_username=self.settings.operator_id,
            remote_password_file=self.credentials["operator"], remote_timeout=3)
        self.client = self.frontend.test_client()
        self.csrf = login(self.client)
        self.select("production")
        self.confirm()
        self.serial = 0

    def stop(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=3)
        assert not self.worker.is_alive()

    def read_members(self, route):
        if not self.members_available:
            raise RuntimeError("synthetic roster unavailable")
        return {"route": dict(route), "members": [{"member_id": sender, "membership_id": tenure,
            "nickname": "合成成员", "current": True, "verified": True} for sender, tenure in self.members.items()]}

    def read_product(self, route, event_id, links):
        return {"route": route, "event_id": event_id, "links": links, "status": self.product_status}

    def classify(self, text):
        if self.block_classifier:
            self.entered.set()
            assert self.release.wait(5), "test did not release the synthetic classifier"
        return {"category": "publication", "evidence": "出售"}

    def select(self, category):
        current = self.client.get(WHITELIST_PATH).json
        result = self.client.put(WHITELIST_PATH, headers=self.csrf, json={"expected_version": current["version"],
            "route_revision": current["route_revision"], "selections": [{"route": row["route"], "category": category}
                for row in current["routes"]]})
        assert result.status_code == 200, result.text
        self.clock.advance(1)
        return result.json

    def snapshot_roster(self, route=None):
        route = route or self.route
        result = self.client.get(MEMBERS_PATH, query_string={"group_id": route["group_id"]})
        assert result.status_code == 200, result.text
        return result.json

    def confirm(self, employees=(STAFF,), route=None):
        current = self.snapshot_roster(route)
        result = self.client.put(MEMBERS_PATH, headers=self.csrf, json=confirmation(current, employees))
        assert result.status_code == 200, result.text
        self.clock.advance(1)
        return result.json

    def controls(self, route=None):
        route = route or self.route
        result = self.client.get(CONTROLS_PATH)
        assert result.status_code == 200, result.text
        return next(row for row in result.json["routes"] if row["route"] == route)

    def control_payload(self, enabled, *, route=None, target="patrol"):
        route = route or self.route
        current = self.controls(route)
        return {"route": route, "expected_version": current["version"],
                "route_epoch": current["route_epoch"]["id"], "target": target, "enabled": enabled}

    def enable(self, route=None):
        result = self.client.put(CONTROLS_PATH, headers=self.csrf, json=self.control_payload(True, route=route))
        assert result.status_code == 200, result.text
        self.clock.advance(1)
        return result.json

    def event(self, text=TEXT, route=None):
        route = route or self.route
        self.serial += 1
        self.clock.advance(1)
        message = "patrol-message-" + str(self.serial)
        return {**route, "event_id": wecom_event_id(route["binding_id"], route["account_id"], route["group_id"], message),
            "message_id": message, "conversation_id": route["group_id"], "sender_id": SELLER, "type": "wechat.message",
            "direction": "in", "occurred_at": int(self.clock()),
            "content": {"text": text, "media": [], "wecom_posting": {"quote_status": "none"}}}

    def token(self, role):
        return {"Authorization": "Bearer " + Path(self.credentials[role]).read_text(encoding="utf-8")}

    def ingest(self, event):
        result = self.application.test_client().post("/api/events", headers=self.token("api"), json=event)
        assert result.status_code == 202, result.text
        return result.json

    def run(self):
        result = self.application.test_client().post("/internal/run", headers=self.token("internal"), json={"events": []})
        assert result.status_code == 200, result.text
        return result.json


class FinalSourcePatrolCase(PatrolCase):
    def __init__(self, directory, stack, *, block_catalog=False, retire_route=False):
        self.block_catalog, self.retire_route = block_catalog, retire_route
        self.catalog_armed = self.await_final_roster = False
        self.await_final_catalog = False
        self.final_catalog_epoch = None
        self.catalog_entered, self.catalog_release = Event(), Event()
        self.final_roster_reads = 0
        super().__init__(directory, stack)
        stack.callback(self.catalog_release.set)

    @property
    def routes(self):
        if self.await_final_catalog:
            self.await_final_catalog = False
            self.final_catalog_epoch = self.service.posting.roster.local_epoch(self.route)
        if self.catalog_armed and current_thread().name == "patrol-final-source":
            self.catalog_armed = False
            self.catalog_entered.set()
            assert self.catalog_release.wait(5), "test did not release the final trusted catalog read"
        return self.configured_routes

    @routes.setter
    def routes(self, entries):
        self.configured_routes = entries

    def classify(self, text):
        result = super().classify(text)
        self.await_final_roster = True
        return result

    def read_members(self, route):
        result = super().read_members(route)
        if self.await_final_roster:
            self.await_final_roster = False
            self.final_roster_reads += 1
            if self.retire_route:
                self.configured_routes[:] = [entry for entry in self.configured_routes if entry["route"] != self.route]
            self.catalog_armed = self.block_catalog
            self.await_final_catalog = True
        return result


@pytest.fixture
def patrol_case(tmp_path):
    with ExitStack() as stack:
        yield PatrolCase(tmp_path, stack)


@pytest.mark.parametrize("mutation_kind", ["disable", "reconfirm", "whitelist_off"])
def test_connected_revocation_completes_before_classifier_and_prevents_late_finding(patrol_case, mutation_kind):
    case = patrol_case
    case.enable()
    roster = case.snapshot_roster()
    disable = case.control_payload(False)
    whitelist = case.client.get(WHITELIST_PATH).json
    case.block_classifier = True
    event = case.event()
    case.ingest(event)
    case.clock.advance(2)
    result, errors = [], []

    def run():
        try:
            case.run()
        except BaseException as error:
            errors.append(error)

    worker = Thread(target=run, daemon=True)
    worker.start()
    assert case.entered.wait(2), "normal service run did not enter the classifier"
    runtime = case.frontend.extensions["workbench_runtime"]
    state_entered = Event()
    exchange = runtime._exchange

    def observe_exchange(method, path, *arguments, **keywords):
        if path.endswith("/state"):
            state_entered.set()
        return exchange(method, path, *arguments, **keywords)

    runtime._exchange = observe_exchange

    def read_state():
        client = case.frontend.test_client()
        login(client)
        client.get("/api/workbench/state")

    state_thread = Thread(target=read_state, daemon=True)
    state_thread.start()
    assert state_entered.wait(1), "normal connected state request did not reach the blocked source"

    def reconfirm():
        client = case.frontend.test_client()
        csrf = login(client)
        if mutation_kind == "disable":
            case.members_available = False
            result.append(client.put(CONTROLS_PATH, headers=csrf, json=disable))
            result.append(client.get(CONTROLS_PATH))
        elif mutation_kind == "reconfirm":
            result.append(client.put(MEMBERS_PATH, headers=csrf, json=confirmation(roster)))
            result.append(client.get(MEMBERS_PATH, query_string={"group_id": ROUTE["group_id"]}))
        else:
            result.append(client.put(WHITELIST_PATH, headers=csrf, json={"expected_version": whitelist["version"],
                "route_revision": whitelist["route_revision"], "selections": [
                    {"route": row["route"], "category": "off" if row["route"] == ROUTE else "production"}
                    for row in whitelist["routes"]]}))
            result.append(client.get(WHITELIST_PATH))

    mutation = Thread(target=reconfirm, daemon=True)
    mutation.start()
    mutation.join(timeout=0.8)
    completed_before_classifier = not mutation.is_alive()
    case.release.set()
    worker.join(timeout=4)
    mutation.join(timeout=4)
    state_thread.join(timeout=4)
    runtime._exchange = exchange
    assert not worker.is_alive() and not mutation.is_alive() and not state_thread.is_alive()
    assert errors == []
    assert completed_before_classifier, "connected patrol revocation waited for the whole classifier run or state request"
    assert result[0].status_code == 200, result[0].text
    assert result[1].status_code == 200, result[1].text
    if mutation_kind == "disable":
        assert result[0].json["version"] == disable["expected_version"] + 1
        saved = next(row for row in result[1].json["routes"] if row["route"] == ROUTE)
        assert not saved["patrol"]["enabled"] and saved["version"] == result[0].json["version"]
    else:
        previous = roster if mutation_kind == "reconfirm" else whitelist
        assert result[0].json["version"] == previous["version"] + 1
        assert result[1].json["version"] == result[0].json["version"]
        if mutation_kind == "reconfirm":
            assert result[0].json["members"] == roster["members"]
            assert result[0].json["confirmed_at"] > roster["confirmed_at"]
    assert case.store.list("posting_record") == case.store.list("issue") == []
    assert not [action for action in case.store.actions() if action["kind"] == "posting_reminder"]


def test_connected_disable_finishes_while_final_trusted_catalog_read_is_blocked(tmp_path):
    with ExitStack() as stack:
        case = FinalSourcePatrolCase(tmp_path, stack, block_catalog=True)
        case.enable()
        disable = case.control_payload(False)
        client = case.frontend.test_client()
        csrf = login(client)
        case.ingest(case.event())
        case.clock.advance(2)
        errors, responses = [], []

        def run():
            try:
                case.run()
            except BaseException as error:
                errors.append(error)

        def revoke():
            try:
                responses.append(client.put(CONTROLS_PATH, headers=csrf, json=disable))
                responses.append(client.get(CONTROLS_PATH))
            except BaseException as error:
                errors.append(error)

        runner = Thread(target=run, name="patrol-final-source", daemon=True)
        runner.start()
        assert case.catalog_entered.wait(2), "normal run did not reach the final trusted catalog read"
        assert case.final_roster_reads == 1
        mutation = Thread(target=revoke, daemon=True)
        mutation.start()
        mutation.join(timeout=0.8)
        completed_before_release = not mutation.is_alive()
        case.catalog_release.set()
        runner.join(timeout=4)
        mutation.join(timeout=4)
        assert not runner.is_alive() and not mutation.is_alive()
        assert errors == []
        assert completed_before_release, "public disable or GET waited for the final external catalog read"
        assert responses[0].status_code == 200, responses[0].text
        assert responses[0].json["version"] == disable["expected_version"] + 1
        assert responses[1].status_code == 200, responses[1].text
        saved = next(row for row in responses[1].json["routes"] if row["route"] == case.route)
        assert not saved["patrol"]["enabled"] and saved["version"] == responses[0].json["version"]
        assert case.store.list("posting_record") == case.store.list("issue") == []
        assert not [action for action in case.store.actions() if action["kind"] == "posting_reminder"]


@pytest.mark.parametrize("retire_route", [False, True], ids=["route_current", "route_retired"])
def test_final_roster_read_rechecks_trusted_route_before_committing_finding(tmp_path, retire_route):
    with ExitStack() as stack:
        case = FinalSourcePatrolCase(tmp_path, stack, retire_route=retire_route)
        case.enable()
        epoch = case.service.posting.roster.local_epoch(case.route)
        case.ingest(case.event())
        case.clock.advance(2)
        case.run()
        assert case.final_roster_reads == 1
        assert case.final_catalog_epoch == epoch
        readback = case.client.get(CONTROLS_PATH)
        assert readback.status_code == 200, readback.text
        assert any(row["route"] == case.route for row in readback.json["routes"]) is not retire_route
        records, issues = case.store.list("posting_record"), case.store.list("issue")
        if retire_route:
            assert records == issues == []
        else:
            record, = records
            issue, = issues
            assert record["state"] == "violation" and record["issue_id"] == issue["id"]
        assert not [action for action in case.store.actions() if action["kind"] == "posting_reminder"]


def test_connected_same_roster_reconfirmation_updates_version_time_and_audit(patrol_case):
    case = patrol_case
    original = case.snapshot_roster()
    original_audits = [entry for entry in case.store.evidence() if entry["name"] == "posting_roster_confirmed"]
    case.clock.advance(2)
    payload = confirmation(original)
    result = case.client.put(MEMBERS_PATH, headers=case.csrf, json=payload)
    assert result.status_code == 200, result.text
    renewed = result.json
    assert renewed["roster_revision"] == original["roster_revision"]
    assert renewed["members"] == original["members"]
    assert renewed["version"] == original["version"] + 1
    assert renewed["confirmed_at"] == int(case.clock()) > original["confirmed_at"]
    assert case.snapshot_roster() == {**renewed, "routes": original["routes"]}
    audits = [entry for entry in case.store.evidence() if entry["name"] == "posting_roster_confirmed"]
    assert len(audits) == len(original_audits) + 1
    assert audits[-1]["data"]["version"] == renewed["version"]
    assert audits[-1]["data"]["operator"] == case.settings.operator_id + "/admin"
    assert case.client.put(MEMBERS_PATH, headers=case.csrf, json=payload).status_code == 409
    assert case.snapshot_roster() == {**renewed, "routes": original["routes"]}
    assert [entry for entry in case.store.evidence() if entry["name"] == "posting_roster_confirmed"] == audits


def test_default_off_confirmation_restart_and_explicit_group_activation_are_independent(patrol_case):
    case = patrol_case
    first, second = case.controls(), case.controls(OTHER_ROUTE)
    assert first["version"] == second["version"] == 0
    assert not first["patrol"]["enabled"] and not first["reminders"]["enabled"]
    assert first["patrol"]["blocked_by"] == []
    case.ingest(case.event())
    assert not [action for action in case.store.actions() if action["kind"] == "posting_check"]
    activated = case.enable()
    assert activated["patrol"]["effective"] is True and activated["reminders"]["effective"] is False
    noop = case.client.put(CONTROLS_PATH, headers=case.csrf, json=case.control_payload(True))
    assert noop.status_code == 200 and noop.json == case.controls()
    assert noop.json["version"] == activated["version"]
    assert noop.json["patrol"]["activation_id"] == activated["patrol"]["activation_id"]
    assert not case.controls(OTHER_ROUTE)["patrol"]["enabled"]
    event, other = case.event(), case.event(route=OTHER_ROUTE)
    case.ingest(event)
    case.ingest(other)
    case.clock.advance(2)
    case.run()
    record, = case.store.list("posting_record")
    assert record["event_id"] == event["event_id"] and record["state"] == "violation"
    assert record["merchant_id"] == "" and record["roster_version"] == 1
    assert record["patrol_gate"]["route"] == ROUTE
    assert case.store.action("posting-check:" + other["event_id"]) is None
    assert case.messenger.sends == []


def test_controls_require_both_roles_csrf_cas_and_current_epoch_and_reminders_name_21(patrol_case):
    case = patrol_case
    payload = case.control_payload(True)
    unauthenticated = case.frontend.test_client()
    assert unauthenticated.get(CONTROLS_PATH).status_code == 401
    assert case.client.put(CONTROLS_PATH, json=payload).status_code == 403
    for role in ("operator", "reply_admin"):
        client = case.frontend.test_client()
        headers = login(client, role)
        assert client.get(CONTROLS_PATH).status_code == (200 if role == "operator" else 403)
        assert client.put(CONTROLS_PATH, json=payload, headers=headers).status_code == 403
    assert case.client.put(CONTROLS_PATH, headers=case.csrf,
        json={**payload, "_operator": {"id": "forged", "role": "admin"}}).status_code == 400
    assert case.client.put(CONTROLS_PATH, headers=case.csrf,
        json={**payload, "expected_version": True}).status_code == 400
    assert case.client.put(CONTROLS_PATH, headers=case.csrf,
        json={**payload, "route_epoch": "stale-epoch"}).status_code == 409
    activated = case.enable()
    assert case.client.put(CONTROLS_PATH, headers=case.csrf, json=payload).status_code == 409
    before = case.controls()
    reminder = case.client.put(CONTROLS_PATH, headers=case.csrf,
        json=case.control_payload(True, target="reminders"))
    assert reminder.status_code == 503 and reminder.json["reason"] == "patrol_native_correction_21_missing"
    assert case.controls() == before and before["version"] == activated["version"]
    assert before["reminders"]["blocked_by"] == ["patrol_native_correction_21_missing"]
    assert case.client.get(CONTROLS_PATH).json["reminder_text"] == "老板，这条商品帖不满足我们的要求，请重新发送。"


def test_roster_reconfirmation_for_new_epoch_and_membership_changes_only_pending_member(patrol_case):
    case = patrol_case
    first = case.snapshot_roster()
    case.members["new-member"] = "new-member-tenure"
    pending = case.snapshot_roster()
    assert {row["member_id"] for row in pending["members"] if row["confirmed"]} == {SELLER, STAFF}
    case.members[SELLER] = "seller-rejoined"
    rejoined = case.snapshot_roster()
    assert {row["member_id"] for row in rejoined["members"] if row["confirmed"]} == {STAFF}
    case.select("off")
    case.select("production")
    renewed = case.snapshot_roster()
    assert renewed["version"] == first["version"] and renewed["roster_revision"] != first["roster_revision"]
    assert all(not row["confirmed"] for row in renewed["members"])
    assert case.service.posting.roster.role(STAFF, version=first["version"], occurred_at=int(case.clock()) + 1,
        group_id=ROUTE["group_id"]) == "review"
    same_employees = case.confirm()
    assert same_employees["version"] == first["version"] + 1
    assert all(row["confirmed"] for row in same_employees["members"])
    case.select("off")
    case.select("production")
    same_set = case.confirm()
    assert same_set["version"] == same_employees["version"] + 1


def test_disabling_survives_missing_sources_and_old_queued_work_cannot_revive(patrol_case):
    case = patrol_case
    activated = case.enable()
    event = case.event()
    case.ingest(event)
    payload = case.control_payload(False)
    case.members_available = False
    case.routes = None
    response = case.client.put(CONTROLS_PATH, headers=case.csrf, json=payload)
    assert response.status_code == 200, response.text
    assert response.json["version"] == activated["version"] + 1
    assert not response.json["patrol"]["saved_enabled"] and not response.json["reminders"]["saved_enabled"]
    case.routes = [{"route": route, "name": "合成群"} for route in (ROUTE, OTHER_ROUTE)]
    case.members_available = True
    reenabled = case.enable()
    assert reenabled["patrol"]["activation_id"] != activated["patrol"]["activation_id"]
    assert not reenabled["reminders"]["enabled"]
    case.clock.advance(2)
    case.run()
    assert case.store.list("posting_record") == []
    assert case.store.action("posting-check:" + event["event_id"])["state"] == "cancelled"
    fresh = case.event()
    case.ingest(fresh)
    restarted = create_backend(case.settings, trade_adapters=case.adapters).extensions["trade_service"]
    assert restarted.posting.activation != case.service.posting.activation
    saved = next(row for row in restarted.posting.controls()["routes"] if row["route"] == ROUTE)
    assert saved["patrol"]["enabled"] is True
    case.clock.advance(2)
    restarted.run({})
    assert case.store.list("posting_record") == []
    assert case.store.action("posting-check:" + fresh["event_id"])["state"] == "cancelled"


def browser_confirm_and_enable(case, origin, page):
    page.goto(origin + "/#accounts")
    page.locator('input[name="username"]').fill("admin")
    page.locator('input[name="password"]').fill(USERS["admin"]["password"])
    page.locator('form button[type="submit"]').click()
    page.locator('[data-action="admin-patrol-members-read"]').click()
    page.locator('select[data-draft="patrol-group"]').select_option(case.route["group_id"])
    page.locator('[data-action="admin-patrol-members-read"]').click()
    page.locator('[data-action="admin-patrol-members-confirm"]').click()
    page.locator('[data-modal-submit]').click()
    page.locator('[data-action="admin-patrol-controls-read"]').click()
    selected = json.dumps([case.route[field] for field in ("scope", "account_id", "binding_id", "group_id")],
                          ensure_ascii=False, separators=(",", ":"))
    page.locator('select[data-draft="patrol-controls-group"]').select_option(selected)
    page.locator('[data-action="admin-patrol-controls-toggle"][data-target="patrol"]').click()
    page.locator('[data-modal-submit]').click()
    page.locator('[data-action="admin-patrol-controls-toggle"][data-target="patrol"]', has_text="关闭").wait_for()
    assert page.locator('[data-action="admin-patrol-controls-toggle"][data-target="reminders"]').is_disabled()
    assert "21" in page.locator('.admin-patrol-controls').inner_text()
    assert case.controls()["patrol"]["enabled"]


def browser_false_positive(case, origin, page, issue_id):
    page.goto(origin + "/#records")
    with page.expect_response(lambda response: response.url.endswith("/api/workbench/state")):
        page.locator('[data-action="refresh"]').click()
    page.locator('[data-action="record-tab"][data-tab="posting-compliance"]').click()
    assert page.locator('#filter-posting-group option', has_text="合成巡检群2").count() == 1
    page.locator(f'[data-action="matter"][data-id="{issue_id}"]').click()
    page.locator('[data-action="posting-decision"][data-decision="mark_false_positive"]').click()
    page.locator('#modal textarea[name="reason"]').fill("合成页面核对原文后撤销误报")
    page.locator('[data-modal-submit]').click()
    page.locator('#drawer-root').get_by_text("已标记误报，保留原始判定。", exact=True).wait_for()


def test_persistent_scrm_callback_outbox_counts_and_normal_connected_false_positive(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    source.trade.clock.now = datetime(2026, 11, 13, 15, 58, tzinfo=timezone.utc).timestamp()
    route = {"scope": source.trade.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    other = {**route, "account_id": "other-account", "binding_id": "other-binding", "group_id": "R:zero-record"}
    ports, cases, local_socketpair = set(), [], local()

    def connect(connection, address):
        assert address[0] == "127.0.0.1" and (address[1] in ports or getattr(local_socketpair, "creating", False))
        return REAL_CONNECT(connection, address)

    def socketpair(*arguments, **keywords):
        local_socketpair.creating = True
        try:
            return REAL_SOCKETPAIR(*arguments, **keywords)
        finally:
            local_socketpair.creating = False

    def resolve(host, port, *arguments, **keywords):
        assert host == "127.0.0.1" and (int(port) == 0 or int(port) in ports)
        return REAL_RESOLVE(host, port, *arguments, **keywords)

    def open_local(opener, request, *arguments, **keywords):
        parsed = urlsplit(request.full_url)
        if request.full_url.startswith(ORIGIN + "/"):
            assert cases and parsed.path == "/api/events"
            response = cases[0].application.test_client().open(parsed.path, method=request.get_method(),
                data=request.data, headers=dict(request.header_items()))
            assert response.status_code in {200, 202}, response.text
            if response.status_code == 202:
                source.receipts.append(response.json)
            return _LocalResponse(response)
        assert parsed.hostname == "127.0.0.1" and parsed.port in ports
        return REAL_OPEN(opener, request, *arguments, **keywords)

    patch.setattr(socket.socket, "connect", connect)
    patch.setattr(socket, "getaddrinfo", resolve)
    patch.setattr(socket, "create_connection", REAL_CREATE_CONNECTION)
    patch.setattr(socket, "socketpair", socketpair)
    patch.setattr(urllib.request.OpenerDirector, "open", open_local)
    patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    source.scrm.CONFIG.update(MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous", MIDDLE_PLATFORM_WECOM_SENDER="",
        MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="", MIDDLE_PLATFORM_WECOM_START_AT=int(source.trade.clock()) - 10,
        MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED=True)
    with ExitStack() as stack:
        case = PatrolCase(tmp_path, stack, route=route, other_route=other, clock=source.trade.clock,
            credentials={role: str(path) for role, path in source.trade.credentials.items()}, ports=ports)
        cases.append(case)
        browser = os.environ.get("CONNECTIVITY_PATROL_BROWSER") == "1"
        page = None
        origin = ""
        if browser:
            from tests.workbench_browser import headless_browser
            frontend_server = make_server("127.0.0.1", 0, case.frontend, threaded=True)
            frontend_thread = Thread(target=frontend_server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            frontend_thread.start()
            ports.add(frontend_server.server_port)

            def stop_frontend():
                frontend_server.shutdown()
                frontend_server.server_close()
                frontend_thread.join(timeout=3)
                assert not frontend_thread.is_alive()

            stack.callback(stop_frontend)
            origin = f"http://127.0.0.1:{frontend_server.server_port}"
            page, context = stack.enter_context(headless_browser())
            context.tracing.start(screenshots=True, snapshots=True)
            stack.callback(context.tracing.stop, path=str(tmp_path / "patrol-browser-trace.zip"))
            context.route("**/*", lambda intercepted: intercepted.continue_() if intercepted.request.url.startswith(origin + "/")
                          else intercepted.abort())
            case.members[SELLER] = "seller-rejoined-before-page-confirmation"
            browser_confirm_and_enable(case, origin, page)
        else:
            case.enable()
        assert source.deliver_once() is False

        def submit(message, text=TEXT):
            case.clock.advance(1)
            raw = callback(message, int(case.clock()), sender=SELLER, text=text)
            assert source.submit(raw) == source.submit(raw) == (200, b"ok")
            assert source.deliver_once() is True
            assert source.deliver_once() is False
            return wecom_event_id(BINDING, ACCOUNT, GROUP, message), raw

        first, original = submit("patrol-source-1")
        second, _second_raw = submit("patrol-source-2")
        uncertain, _ = submit("patrol-source-uncertain", "可能改天再说")
        case.clock.advance(2)
        case.run()
        case.run()
        assert source.submit(original) == (200, b"ok") and source.deliver_once() is False
        case.clock.advance(4 * 60)
        next_day, _ = submit("patrol-next-day")
        case.clock.advance(2)
        case.run()
        state = case.client.get("/api/workbench/state").json
        assert state["connection"]["mode"] == "connected" and state["synthetic"] is False
        assert state["readiness"]["runtime"]["modules"]["patrol"]["groups"] == [GROUP]
        records = {record["event_id"]: record for record in state["posting_compliance"]["records"]}
        assert set(records) == {first, second, uncertain, next_day}
        assert records[uncertain]["state"] == "review"
        assert state["posting_compliance"]["violation_counts"] == [
            {"group_id": GROUP, "sender_id": SELLER, "date": "2026-11-13", "count": 2},
            {"group_id": GROUP, "sender_id": SELLER, "date": "2026-11-14", "count": 1}]
        issue_id = records[first]["issue_id"]
        if page is not None:
            browser_false_positive(case, origin, page, issue_id)
        else:
            issue = case.store.get("issue", issue_id)
            batch = case.store.get("batch", records[first]["batch_id"])
            response = case.client.post(f"/api/matters/issue/{issue_id}/decisions", headers=case.csrf, json={
                "decision": "mark_false_positive", "reason": "合成公开页面契约误报核对",
                "expected_version": issue["_version"], "subject_expected_version": batch["_version"]})
            assert response.status_code == 200, response.text
        after = case.client.get("/api/workbench/state").json["posting_compliance"]
        saved = next(record for record in after["records"] if record["event_id"] == first)
        assert saved["resolution"] == "mark_false_positive" and saved["resolved_by"].endswith("/admin")
        assert saved["_version"] == records[first]["_version"] + 1 and saved["reason"] == "publication_link_missing"
        assert [row["count"] for row in after["violation_counts"]] == [1, 1]
        assert len(source.rows("messages")) == len(source.rows("middle_platform_source_outbox")) == 4
        assert all(row["status"] == "accepted" for row in source.rows("middle_platform_source_outbox"))
        assert case.messenger.sends == [] and case.backend.executions == []
        assert not [action for action in case.store.actions() if action["kind"] == "posting_reminder"]
        if page is not None:
            page.screenshot(path=str(tmp_path / "patrol-browser-final.png"), full_page=True)
            (tmp_path / "patrol-browser-final.html").write_text(page.content(), encoding="utf-8")
