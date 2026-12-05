"""Connected, persistent originals and one-shot native product-post correction."""

import copy
from contextlib import ExitStack
from dataclasses import replace
from http.server import ThreadingHTTPServer
from http.cookiejar import CookieJar
import json as jsonlib
import os
import socket
from threading import Event, Thread, current_thread, local
from types import SimpleNamespace
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import pytest
from werkzeug.serving import make_server

from middle_platform.server import create_app as create_backend
from middle_platform.posting_compliance import wecom_event_id
from tests import test_workbench_connectivity_patrol as patrol
from tests.test_scrm_wecom_group_native import CONTRACT, PREFIX, NativeHarness
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, CLIENT, GROUP, ORIGIN, _LocalResponse, callback, wecom_workbench


CORRECTION_PURPOSE = "posting_publication_correction"
CORRECTION_TEXT = "老板，这条商品帖不满足我们的要求，请重新发送。"
CORRECTION_CONTRACT = {**CONTRACT, "source": "synthetic-correction-provider", "version": "correction-v1"}


class LocalHttpClient:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(CookieJar()))

    def request(self, method, url, *, headers=None, json=None, timeout=3):
        payload = jsonlib.dumps(json, ensure_ascii=False).encode("utf-8") if json is not None else None
        request = urllib.request.Request(url, data=payload, method=method,
            headers={**({"Content-Type": "application/json"} if json is not None else {}), **(headers or {})})
        try:
            response = self.opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read().decode("utf-8")
            return SimpleNamespace(status_code=response.status, text=raw, json=lambda: jsonlib.loads(raw))

    def post(self, url, **options):
        return self.request("POST", url, **options)

    def put(self, url, **options):
        return self.request("PUT", url, **options)

    def get(self, url, **options):
        return self.request("GET", url, **options)


class CorrectionHarness(NativeHarness):
    def __init__(self, source, patch, directory):
        super().__init__(source, patch, directory)
        patch.setenv(PREFIX + "CORRECTION_ENABLED", "true")
        patch.setattr(self.scrm, "WECOM_NATIVE_CORRECTION_SENDER", self.send_provider, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_CORRECTION_VERIFIER", self.verify_provider, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_CORRECTION_CONTRACT", CORRECTION_CONTRACT, raising=False)
        self.technical_hook = None
        self.middle_hook = None
        self.probe_hook = None
        self.technical_version = "v1"
        self.members = {patrol.SELLER: "seller-tenure", patrol.STAFF: "staff-tenure"}
        patch.setattr(self.scrm, "WECOM_NATIVE_CORRECTION_TARGET_READER", self.technical, raising=False)

    def probe(self, endpoint, client, *, timeout):
        if self.probe_hook:
            self.probe_hook()
        return super().probe(endpoint, client, timeout=timeout)

    def middle_technical(self, route):
        if self.middle_hook:
            self.middle_hook()
        return self.technical(route)

    def technical(self, route):
        if self.technical_hook:
            self.technical_hook()
        def source(identity):
            return {"id": identity, "domain": "synthetic", "version": self.technical_version,
                    "dataset_id": identity + "-dataset", "observed_at": self.source.trade.clock()}
        members = [{"member_id": member, "membership_id": tenure, "nickname": "合成成员",
                    "current": True, "verified": True} for member, tenure in self.members.items()]
        return {"route": copy.deepcopy(route), "roster": {"source": source("correction-roster"),
            "current": True, "complete": True, "members": members}, "mentions": {
            "source": source("correction-mentions"), "current": True, "permission_checked": True,
            "members": [{"member_id": member["member_id"], "membership_id": member["membership_id"],
                         "mentionable": True} for member in members]}}

    def send_provider(self, session, request):
        self.calls.append(copy.deepcopy(request))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return {"request": copy.deepcopy(request), "client_id": session[0], "contract": CORRECTION_CONTRACT,
                "status": self.outcome, "receipt_id": "synthetic-correction:" + request["action"]["action_key"]}

    def verify_provider(self, raw, session, request):
        if (isinstance(raw, dict) and raw.get("request") == request and raw.get("client_id") == session[0]
                and raw.get("contract") == CORRECTION_CONTRACT):
            return raw


class CorrectionCase(patrol.PatrolCase):
    def __init__(self, source, patch, directory, stack, native, origin, ports):
        self.source, self.patch, self.native = source, patch, native
        self.catalog_hook = None
        route = native.route
        other = {**route, "account_id": "other-account", "binding_id": "other-binding", "group_id": "R:zero-record"}
        def construct(settings, *, trade_adapters):
            changes = {"wecom_group_native_enabled": True, "wecom_group_native_url": origin,
                       "wecom_group_native_key_file": str(native.key_file), "wecom_correction_native_enabled": True}
            return create_backend(replace(settings, **changes), trade_adapters=trade_adapters,
                                  native_target_reader=native.middle_technical)
        with patch.context() as construction:
            construction.setattr(patrol, "create_backend", construct)
            super().__init__(directory, stack, route=route, other_route=other, clock=source.trade.clock,
                credentials={role: str(path) for role, path in source.trade.credentials.items()}, ports=ports)
        frontend_server = make_server("127.0.0.1", 0, self.frontend, threaded=True)
        frontend_thread = Thread(target=frontend_server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        frontend_thread.start()
        ports.add(frontend_server.server_port)
        self.origin = f"http://127.0.0.1:{frontend_server.server_port}"
        self.stack, self.directory = stack, directory
        def stop_frontend():
            frontend_server.shutdown()
            frontend_server.server_close()
            frontend_thread.join(timeout=3)
            assert not frontend_thread.is_alive()
        stack.callback(stop_frontend)

    @property
    def routes(self):
        if self.catalog_hook:
            self.catalog_hook()
        return self.configured_routes

    @routes.setter
    def routes(self, entries):
        self.configured_routes = entries

    def http_client(self):
        client = LocalHttpClient()
        response = client.post(self.origin + "/api/session", json={"username": "admin",
            "password": patrol.USERS["admin"]["password"]}, timeout=3)
        assert response.status_code == 200, response.text
        return client, {"X-CSRF-Token": response.json()["csrf"]}

    def submit(self, text=patrol.TEXT, *, sender=patrol.SELLER):
        self.clock.advance(1)
        self.serial += 1
        message = str(872000 + self.serial)
        raw = callback(message, int(self.clock()), sender=sender, text=text)
        raw["data"].update(reply_conversation_id=GROUP, clientMsgId=int(message) + 100000)
        assert self.source.submit(raw) == self.source.submit(raw) == (200, b"ok")
        assert self.source.deliver_once() is True
        assert self.source.deliver_once() is False
        return wecom_event_id(BINDING, ACCOUNT, GROUP, message), raw

    def enable_reminders(self):
        response = self.client.put(patrol.CONTROLS_PATH, headers=self.csrf,
                                   json=self.control_payload(True, target="reminders"))
        assert response.status_code == 200, response.text
        self.clock.advance(1)
        assert response.json["reminders"]["effective"] is True
        return response.json

    def violation_state(self):
        state = self.client.get("/api/workbench/state").json
        return state, state["posting_compliance"]["records"]

    def assert_count(self, expected):
        state, records = self.violation_state()
        assert sum(row["count"] for row in state["posting_compliance"]["violation_counts"]) == expected
        return records


@pytest.fixture
def correction_case(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = CorrectionHarness(source, patch, tmp_path)
    ports, cases, local_socketpair = set(), [], local()
    def connect(connection, address):
        assert address[0] == "127.0.0.1" and (address[1] in ports or getattr(local_socketpair, "creating", False))
        return patrol.REAL_CONNECT(connection, address)
    def socketpair(*arguments, **keywords):
        local_socketpair.creating = True
        try:
            return patrol.REAL_SOCKETPAIR(*arguments, **keywords)
        finally:
            local_socketpair.creating = False
    def resolve(host, port, *arguments, **keywords):
        assert host == "127.0.0.1" and (int(port) == 0 or int(port) in ports)
        return patrol.REAL_RESOLVE(host, port, *arguments, **keywords)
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
        return patrol.REAL_OPEN(opener, request, *arguments, **keywords)
    patch.setattr(socket.socket, "connect", connect)
    patch.setattr(socket, "getaddrinfo", resolve)
    patch.setattr(socket, "create_connection", patrol.REAL_CREATE_CONNECTION)
    patch.setattr(socket, "socketpair", socketpair)
    patch.setattr(urllib.request.OpenerDirector, "open", open_local)
    patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    with ExitStack() as stack:
        native_server = ThreadingHTTPServer(("127.0.0.1", 0), native.scrm.CallbackHandler)
        native_thread = Thread(target=native_server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        native_thread.start()
        def stop_native():
            native_server.shutdown()
            native_server.server_close()
            native_thread.join(timeout=3)
            assert not native_thread.is_alive()
        stack.callback(stop_native)
        ports.add(native_server.server_port)
        origin = f"http://127.0.0.1:{native_server.server_port}"
        case = CorrectionCase(source, patch, tmp_path, stack, native, origin, ports)
        cases.append(case)
        assert source.deliver_once() is False
        yield case


def browser_enable_correction(case):
    from tests.workbench_browser import headless_browser

    page, context = case.stack.enter_context(headless_browser())
    context.tracing.start(screenshots=True, snapshots=True)
    case.stack.callback(context.tracing.stop, path=str(case.directory / "correction-browser-trace.zip"))
    context.route("**/*", lambda intercepted: intercepted.continue_()
        if intercepted.request.url.startswith(case.origin + "/") else intercepted.abort())
    case.members[patrol.SELLER] = case.native.members[patrol.SELLER] = "browser-confirmed-author"
    page.goto(case.origin + "/#accounts")
    page.locator('input[name="username"]').fill("admin")
    page.locator('input[name="password"]').fill(patrol.USERS["admin"]["password"])
    page.locator('form button[type="submit"]').click()
    page.locator('[data-action="admin-patrol-members-read"]').click()
    page.locator('select[data-draft="patrol-group"]').select_option(case.route["group_id"])
    page.locator('[data-action="admin-patrol-members-read"]').click()
    assert page.locator(f'input[data-draft="patrol-member"][value="{patrol.STAFF}"]').is_checked()
    page.locator('[data-action="admin-patrol-members-confirm"]').click()
    page.locator('[data-modal-submit]').click()
    page.locator('.admin-patrol-card').get_by_text("已确认巡查员工名单（1 名员工），未发送消息。", exact=True).wait_for()
    case.clock.advance(1)
    page.locator('[data-action="admin-patrol-controls-read"]').click()
    selected = jsonlib.dumps([case.route[field] for field in ("scope", "account_id", "binding_id", "group_id")],
                            ensure_ascii=False, separators=(",", ":"))
    page.locator('select[data-draft="patrol-controls-group"]').select_option(selected)
    panel = page.locator('.admin-patrol-controls')
    assert CORRECTION_TEXT in panel.inner_text()
    assert panel.locator('textarea, [contenteditable="true"]').count() == 0
    for target in ("patrol", "reminders"):
        panel.locator(f'[data-action="admin-patrol-controls-toggle"][data-target="{target}"]').click()
        page.locator('[data-modal-submit]').click()
        panel.locator(f'[data-action="admin-patrol-controls-toggle"][data-target="{target}"]', has_text="关闭").wait_for()
        case.clock.advance(1)
        if target == "patrol":
            assert case.controls()["reminders"]["enabled"] is False
    assert case.native.calls == []
    return page


def browser_check_correction(case, page, record):
    page.goto(case.origin + "/#records")
    with page.expect_response(lambda response: response.url.endswith("/api/workbench/state")):
        page.locator('[data-action="refresh"]').click()
    page.locator('[data-action="record-tab"][data-tab="posting-compliance"]').click()
    assert "1 次" in page.locator('[aria-label="确认违规次数"]').inner_text()
    assert patrol.SELLER in page.locator('[aria-label="最近群规判定"]').inner_text()
    page.locator(f'[data-action="matter"][data-kind="issue"][data-id="{record["issue_id"]}"]').click()
    receipt = page.locator('[aria-label="商品帖原生整改回执"]')
    receipt.wait_for()
    body = receipt.inner_text()
    action = case.store.action(record["action_key"])
    for value in (CORRECTION_TEXT, patrol.TEXT, patrol.SELLER, "同条原生 @ 与引用", "合成合同",
                  CORRECTION_CONTRACT["source"], record["event_id"], record["action_key"],
                  action["outcome"]["native_action_key"], *case.route.values()):
        assert value in body
    assert "已提交正文" in body and "不代表收件端可见" in body
    assert "合成提交已记录" in page.locator('#drawer-root').inner_text()
    page.screenshot(path=str(case.directory / "correction-browser-final.png"), full_page=True)
    (case.directory / "correction-browser-final.html").write_text(page.content(), encoding="utf-8")


def test_standard_connected_correction_uses_one_native_author_quote_without_business_identity(correction_case):
    case = correction_case
    page = browser_enable_correction(case) if os.environ.get("CONNECTIVITY_CORRECTION_BROWSER") == "1" else None
    if page is None:
        case.enable()
        case.enable_reminders()
    assert case.client.get(patrol.CONTROLS_PATH).json["reminder_text"] == CORRECTION_TEXT
    event_id, original = case.submit()
    case.clock.advance(2)
    case.run()
    state = case.client.get("/api/workbench/state").json
    record, = state["posting_compliance"]["records"]
    assert record["event_id"] == event_id and record["state"] == "violation" and record["merchant_id"] == ""
    assert state["posting_compliance"]["violation_counts"][0]["count"] == 1
    request, = case.native.calls
    assert request["purpose"] == CORRECTION_PURPOSE
    assert request["action"]["operation"] == "native_mention_and_quote"
    assert request["action"]["mention_member_ids"] == [patrol.SELLER]
    assert request["action"]["text"] == CORRECTION_TEXT
    assert request["action"]["quote"] == {"event_id": event_id, "message_id": original["data"]["server_id"],
        "sender_id": patrol.SELLER, "text": original["data"]["content"]}
    assert request["decision"]["target"]["member_id"] == patrol.SELLER
    assert "merchant_id" not in request["decision"]["target"]
    assert case.native.inspect(request)[1]["status"] == "submitted"
    assert case.messenger.sends == [] and case.backend.executions == []
    assert case.service.settings.send_enabled is False
    assert case.source.rows("middle_platform_outbound") == []
    if page is not None:
        browser_check_correction(case, page, record)


def test_correction_readiness_distinguishes_enabled_synthetic_path_from_formal_contract(correction_case):
    case = correction_case
    case.enable()
    case.enable_reminders()
    runtime = case.client.get("/api/workbench/state").json["readiness"]["runtime"]
    assert CORRECTION_PURPOSE in runtime["native_channel"]["purposes"]
    reminders = runtime["modules"]["patrol"]["reminders"]
    assert reminders["switch_on"] is True and reminders["groups"] == [GROUP]
    assert reminders["dependencies"]["posting_correction_target_reader"]["adapter_loaded"] is True
    contract = reminders["dependencies"]["posting_publication_correction_contract"]
    assert contract["deployment_configured"] is True and contract["adapter_loaded"] is True
    assert contract["contract_verified"] is False
    assert reminders["missing"] == ["posting_publication_correction_contract"]
    assert case.native.calls == []


def test_readiness_cannot_promote_the_latest_synthetic_correction_capability_to_formal(correction_case):
    case = correction_case
    case.enable()
    case.enable_reminders()
    formal = {**CORRECTION_CONTRACT, "domain": "provider_verified"}
    case.patch.setattr(case.native.scrm, "WECOM_NATIVE_CORRECTION_CONTRACT", formal)
    reads = []

    def change_contract():
        reads.append(True)
        if len(reads) == 2:
            case.patch.setattr(case.native.scrm, "WECOM_NATIVE_CORRECTION_CONTRACT", CORRECTION_CONTRACT)

    case.native.technical_hook = change_contract
    state = case.client.get("/api/workbench/state")
    assert state.status_code == 200 and len(reads) == 2
    channel = case.service.posting.outbound.channel
    current = [proof for proof in channel.observed_capabilities.values() if proof["purposes"] == [CORRECTION_PURPOSE]]
    assert len(current) == 1 and current[0]["contract"]["domain"] == "synthetic"
    runtime = state.json["readiness"]["runtime"]
    reminder = runtime["modules"]["patrol"]["reminders"]
    assert reminder["dependencies"]["posting_publication_correction_contract"]["contract_verified"] is False
    assert "posting_publication_correction_contract" in reminder["missing"]
    assert [proof for proof in runtime["native_channel"]["observed_capabilities"]
            if proof["purposes"] == [CORRECTION_PURPOSE]] == current
    case.native.technical_hook = None
    case.patch.setattr(case.native.scrm, "WECOM_NATIVE_CORRECTION_CONTRACT", formal)
    restored = case.client.get("/api/workbench/state").json["readiness"]["runtime"]
    restored_reminder = restored["modules"]["patrol"]["reminders"]
    assert restored_reminder["dependencies"]["posting_publication_correction_contract"]["contract_verified"] is True
    assert "posting_publication_correction_contract" not in restored_reminder["missing"]
    assert [proof["contract"] for proof in restored["native_channel"]["observed_capabilities"]
            if proof["purposes"] == [CORRECTION_PURPOSE]] == [formal]
    assert case.native.calls == []


@pytest.mark.parametrize("enable_after_intake", [False, True])
def test_independent_reminder_switch_never_backfills_old_findings(correction_case, enable_after_intake):
    case = correction_case
    case.enable()
    event_id, _ = case.submit()
    if enable_after_intake:
        case.enable_reminders()
    case.clock.advance(2)
    case.run()
    record, = case.assert_count(1)
    assert record["event_id"] == event_id and not record.get("reminders_at_intake")
    assert "action_key" not in record and case.native.calls == []
    if not enable_after_intake:
        case.enable_reminders()
    case.run()
    assert case.assert_count(1) == [record] and case.native.calls == []


@pytest.mark.parametrize("change", ["employee", "new_unconfirmed", "unknown_link"])
def test_uncertain_or_employee_source_never_creates_deterministic_correction(correction_case, change):
    case = correction_case
    case.enable()
    case.enable_reminders()
    sender, text = patrol.SELLER, patrol.TEXT
    if change == "employee":
        sender = patrol.STAFF
    elif change == "new_unconfirmed":
        sender = "new-unconfirmed"
        case.members[sender] = case.native.members[sender] = "new-tenure"
    else:
        text += " https://synthetic.invalid/product/unknown"
        case.product_status = "unknown"
    case.submit(text, sender=sender)
    case.clock.advance(2)
    case.run()
    records = case.assert_count(0)
    assert all(record["state"] == "review" for record in records)
    assert case.native.calls == [] and not [action for action in case.store.actions() if action["kind"] == "posting_reminder"]


@pytest.mark.parametrize("surface", ["capability", "technical", "final_directory"])
@pytest.mark.parametrize("mutation_kind", ["patrol_off", "reminders_off", "false_positive"])
def test_connected_revocation_finishes_during_native_external_precheck_and_prevents_submission(
        correction_case, surface, mutation_kind):
    case = correction_case
    case.enable()
    case.enable_reminders()
    disable_target = "patrol" if mutation_kind == "patrol_off" else "reminders"
    disable = case.control_payload(False, target=disable_target)
    client, csrf = case.http_client()
    case.submit()
    case.clock.advance(2)
    entered, release = Event(), Event()
    case.stack.callback(release.set)
    catalog_reads = []
    def block():
        if not entered.is_set():
            entered.set()
            assert release.wait(5), "test did not release native external precheck"
    if surface == "capability":
        case.native.probe_hook = block
    elif surface == "technical":
        case.native.middle_hook = block
    else:
        def catalog():
            if current_thread().name == "correction-run":
                catalog_reads.append(True)
                if len(catalog_reads) == 2:
                    block()
        def arm_catalog():
            case.catalog_hook = catalog
        case.native.middle_hook = arm_catalog
    errors, results = [], []
    def run():
        try:
            case.run()
        except BaseException as error:
            errors.append(error)
    worker = Thread(target=run, name="correction-run", daemon=True)
    worker.start()
    assert entered.wait(3), "normal native run did not reach chosen external precheck"
    record, = case.store.list("posting_record")
    issue = case.store.get("issue", record["issue_id"])
    batch = case.store.get("batch", record["batch_id"])
    issue_path = case.origin + f"/api/matters/issue/{issue['id']}/decisions"
    decision = {"decision": "mark_false_positive", "reason": "公开核对原帖后标记误报",
        "expected_version": issue["_version"], "subject_expected_version": batch["_version"]}
    runtime = case.frontend.extensions["workbench_runtime"]
    state_entered = Event()
    exchange = runtime._exchange
    def observe_exchange(method, path, *arguments, **keywords):
        if path.endswith("/state"):
            state_entered.set()
        return exchange(method, path, *arguments, **keywords)
    runtime._exchange = observe_exchange
    def read_state():
        state_client, _ = case.http_client()
        state_client.get(case.origin + "/api/workbench/state", timeout=4)
    state_thread = Thread(target=read_state, daemon=True)
    state_thread.start()
    assert state_entered.wait(1)
    def revoke():
        if mutation_kind == "false_positive":
            results.append(client.post(issue_path, headers=csrf, json=decision, timeout=3))
            results.append(client.post(issue_path, headers=csrf, json=decision, timeout=3))
        else:
            results.append(client.put(case.origin + patrol.CONTROLS_PATH, headers=csrf, json=disable, timeout=3))
            results.append(client.get(case.origin + patrol.CONTROLS_PATH, timeout=3))
    mutation = Thread(target=revoke, daemon=True)
    mutation.start()
    mutation.join(timeout=1.0)
    completed_before_release = not mutation.is_alive()
    try:
        assert completed_before_release, "public revocation waited for external precheck or the concurrent state request"
        assert results[0].status_code == 200, results[0].text
        saved = results[0].json()
        if mutation_kind == "false_positive":
            assert saved["state"] == "resolved" and saved["resolution"] == "mark_false_positive"
            assert saved["reason"] == issue["reason"] and saved["_version"] == issue["_version"] + 1
            assert isinstance(saved["resolved_by"], str) and saved["resolved_by"].endswith("/admin")
            assert results[1].status_code == 409, results[1].text
        else:
            assert saved["version"] == disable["expected_version"] + 1
            readback = next(row for row in results[1].json()["routes"] if row["route"] == case.route)
            assert readback["version"] == saved["version"] and not readback[disable_target]["enabled"]
        assert case.native.calls == []
    finally:
        release.set()
        worker.join(timeout=4)
        mutation.join(timeout=4)
        state_thread.join(timeout=4)
        runtime._exchange = exchange
    assert not worker.is_alive() and not mutation.is_alive() and not state_thread.is_alive()
    assert errors == [] and case.native.calls == []
    current, = case.assert_count(0 if mutation_kind == "false_positive" else 1)
    assert current["reason"] == record["reason"]
    if mutation_kind == "false_positive":
        assert current["resolution"] == "mark_false_positive" and current["_version"] == record["_version"] + 1
    if surface == "final_directory":
        assert len(catalog_reads) >= 2


@pytest.mark.parametrize("change", ["leave", "rejoin", "roster_confirmation", "route_off", "client"])
def test_current_author_route_roster_or_client_change_during_precheck_prevents_submission(correction_case, change):
    case = correction_case
    case.enable()
    case.enable_reminders()
    roster = case.snapshot_roster()
    whitelist = case.client.get(patrol.WHITELIST_PATH).json
    client, csrf = case.http_client()
    case.submit()
    case.clock.advance(2)
    entered, release = Event(), Event()
    case.stack.callback(release.set)
    def block():
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
    case.native.middle_hook = block
    errors = []
    def run():
        try:
            case.run()
        except BaseException as error:
            errors.append(error)
    worker = Thread(target=run, daemon=True)
    worker.start()
    assert entered.wait(3)
    try:
        if change == "leave":
            case.members.pop(patrol.SELLER)
            case.native.members.pop(patrol.SELLER)
        elif change == "rejoin":
            case.members[patrol.SELLER] = case.native.members[patrol.SELLER] = "rejoined-author"
        elif change == "roster_confirmation":
            response = client.put(case.origin + patrol.MEMBERS_PATH, headers=csrf,
                                  json=patrol.confirmation(roster), timeout=3)
            assert response.status_code == 200, response.text
            readback = client.get(case.origin + patrol.MEMBERS_PATH + "?group_id=" + GROUP, timeout=3)
            assert readback.json()["version"] == response.json()["version"] == roster["version"] + 1
        elif change == "route_off":
            response = client.put(case.origin + patrol.WHITELIST_PATH, headers=csrf, json={
                "expected_version": whitelist["version"], "route_revision": whitelist["route_revision"],
                "selections": [{"route": row["route"], "category": "off" if row["route"] == case.route else "production"}
                               for row in whitelist["routes"]]}, timeout=3)
            assert response.status_code == 200, response.text
            assert client.get(case.origin + patrol.WHITELIST_PATH, timeout=3).json()["version"] == response.json()["version"]
        else:
            case.native.set_state(client_id=CLIENT + 1)
        assert case.native.calls == []
    finally:
        release.set()
        worker.join(timeout=4)
    assert not worker.is_alive() and errors == [] and case.native.calls == []
    case.assert_count(1)


@pytest.mark.parametrize("missing", ["flag", "provider", "contract", "technical"])
def test_missing_independent_native_dependency_preserves_count_and_never_falls_back(correction_case, missing):
    case = correction_case
    case.enable()
    case.enable_reminders()
    if missing == "flag":
        case.patch.setenv(PREFIX + "CORRECTION_ENABLED", "false")
    else:
        slot = {"provider": "SENDER", "contract": "CONTRACT", "technical": "TARGET_READER"}[missing]
        case.patch.setattr(case.native.scrm, "WECOM_NATIVE_CORRECTION_" + slot, None)
    case.submit()
    case.clock.advance(2)
    case.run()
    record, = case.assert_count(1)
    assert case.store.action(record["action_key"])["state"] == "blocked"
    assert case.native.calls == [] and case.messenger.sends == []
    assert case.source.rows("middle_platform_outbound") == []


def test_reminders_reopened_after_revocation_require_fresh_native_capability(correction_case):
    case = correction_case
    case.enable()
    case.enable_reminders()
    closed = case.client.put(patrol.CONTROLS_PATH, headers=case.csrf,
                            json=case.control_payload(False, target="reminders"))
    assert closed.status_code == 200
    case.patch.setattr(case.native.scrm, "WECOM_NATIVE_CORRECTION_CONTRACT", None)
    reopen = case.client.put(patrol.CONTROLS_PATH, headers=case.csrf,
                            json=case.control_payload(True, target="reminders"))
    assert reopen.status_code == 503
    current = case.controls()
    assert current["version"] == closed.json["version"] and not current["reminders"]["enabled"]
    assert case.native.calls == []


def test_reminder_disable_and_reenable_invalidates_original_intake_activation(correction_case):
    case = correction_case
    case.enable()
    original = case.enable_reminders()
    event_id, _ = case.submit()
    response = case.client.put(patrol.CONTROLS_PATH, headers=case.csrf,
                              json=case.control_payload(False, target="reminders"))
    assert response.status_code == 200
    current = case.enable_reminders()
    assert current["reminders"]["activation_id"] != original["reminders"]["activation_id"]
    case.clock.advance(2)
    case.run()
    record, = case.assert_count(1)
    assert record["event_id"] == event_id and record["reminder_gate"]["activation_id"] == original["reminders"]["activation_id"]
    assert case.store.action(record["action_key"])["state"] == "cancelled"
    assert case.native.calls == []


@pytest.mark.parametrize("status", ["unknown", "submitted", "failed", "not_sent"])
def test_old_inner_business_key_reservation_cannot_be_bypassed_by_new_native_hash(correction_case, status):
    case = correction_case
    case.enable()
    case.enable_reminders()
    event_id, _ = case.submit()
    event = case.store.event_record(event_id)["payload"]
    record = case.service.posting.check_for_intake(event)
    key = record["action_key"]
    case.store.put(case.service.posting.outbound.kind, key, {"status": status, "reason": "historical_reservation"})
    case.clock.advance(2)
    case.run()
    action = case.store.action(key)
    assert action["outcome"]["native_action_key"] == key
    assert action["state"] == {"not_sent": "blocked"}.get(status, status)
    assert len(case.store.list(case.service.posting.outbound.kind)) == 1
    assert case.native.calls == []
    case.assert_count(1)


@pytest.mark.parametrize("outcome", ["submitted", "failed", "timeout"])
def test_duplicate_concurrent_run_and_restart_only_inspect_original_receipt(correction_case, outcome):
    case = correction_case
    case.enable()
    case.enable_reminders()
    case.native.outcome = TimeoutError() if outcome == "timeout" else outcome
    event_id, raw = case.submit()
    case.clock.advance(2)
    errors = []
    def run():
        try:
            case.run()
        except BaseException as error:
            errors.append(error)
    workers = [Thread(target=run, daemon=True) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=4)
        assert not worker.is_alive()
    assert errors == [] and len(case.native.calls) == 1
    assert case.source.submit(raw) == (200, b"ok") and case.source.deliver_once() is False
    case.run()
    key = case.store.action("posting-reminder:" + event_id)["outcome"]["native_action_key"]
    before = case.store.get(case.service.posting.outbound.kind, key)
    case.service.posting.outbound.reconcile(key)
    restarted = create_backend(case.service.settings, trade_adapters=case.adapters,
        native_target_reader=case.native.middle_technical).extensions["trade_service"]
    assert restarted.posting.activation != case.service.posting.activation
    restarted.run({})
    assert len(case.native.calls) == 1
    assert case.store.get(case.service.posting.outbound.kind, key)["status"] == before["status"]
    assert before["status"] == ("unknown" if outcome == "timeout" else outcome)
    case.assert_count(1)
