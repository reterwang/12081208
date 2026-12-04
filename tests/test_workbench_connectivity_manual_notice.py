import os
import json
import socket
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit

import pytest
from werkzeug.serving import make_server

from middle_platform.server import create_app as create_backend
from middle_platform.wecom_group_whitelist import WeComGroupWhitelist
from middle_platform.workbench_api import create_app
from middle_platform.workbench_group_send import ENTITY, NoticeUnavailable
from tests.test_scrm_manual_group_send import TEXT, notice
from tests.test_workbench_group_send import PATH, USERS, login, request_for
from tests.test_workbench_wecom_group_whitelist import submission
from tests.test_wecom_workbench_ingress import CLIENT, GROUP, wecom_workbench


REAL_CONNECT = socket.socket.connect
REAL_CREATE_CONNECTION = socket.create_connection
REAL_RESOLVE = socket.getaddrinfo
REAL_URL_OPEN = urllib.request.OpenerDirector.open


def serve(stack, server):
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive()

    stack.callback(stop)
    return f"http://127.0.0.1:{server.server_port}"


class ConnectedNoticeHarness:
    def __init__(self, notice, directory, stack):
        self.fixture = notice
        self.upstream = notice.case.trade
        self.endpoints = []
        original = notice.scrm.CallbackHandler
        captured = self.endpoints

        class CapturingHandler(original):
            def manual_notice_request(self, parsed):
                captured.append((self.command, parsed.path))
                return super().manual_notice_request(parsed)

        scrm_origin = serve(stack, ThreadingHTTPServer(("127.0.0.1", 0), CapturingHandler))
        self.settings = replace(self.upstream.settings, send_enabled=False, wecom_group_mode="production",
                                followup_start_hour=20, followup_end_hour=21,
                                manual_group_notice_enabled=True, manual_group_notice_url=scrm_origin,
                                manual_group_notice_key_file=str(notice.key_file))
        self.upstream.service.settings = self.settings
        catalog = [{"route": notice.target, "name": "合成公告授权群"}]
        self.whitelist = WeComGroupWhitelist(self.upstream.store, self.upstream.clock, mode="production", reader=lambda: catalog)
        self.upstream.service.group_whitelist = self.whitelist
        self.category("production")
        self.backend = create_backend(self.settings, service=self.upstream.service)
        self.manager = self.backend.extensions["workbench_bridge"]
        ports = {urlsplit(scrm_origin).port}
        patch = notice.patch

        def local_connect(connection, address):
            assert address[0] == "127.0.0.1" and address[1] in ports
            return REAL_CONNECT(connection, address)

        def local_resolve(host, port, *args, **kwargs):
            assert host == "127.0.0.1" and (int(port) == 0 or int(port) in ports)
            return REAL_RESOLVE(host, port, *args, **kwargs)

        def local_open(opener, request, *args, **kwargs):
            address = urlsplit(request.full_url)
            assert address.hostname == "127.0.0.1" and address.port in ports
            return REAL_URL_OPEN(opener, request, *args, **kwargs)

        patch.setattr(socket.socket, "connect", local_connect)
        patch.setattr(socket, "create_connection", REAL_CREATE_CONNECTION)
        patch.setattr(socket, "getaddrinfo", local_resolve)
        patch.setattr(urllib.request.OpenerDirector, "open", local_open)
        backend_origin = serve(stack, make_server("127.0.0.1", 0, self.backend, threaded=True))
        ports.add(urlsplit(backend_origin).port)
        self.app = create_app(directory / "notice-workbench", mode="connected", remote_url=backend_origin,
                              remote_username=self.settings.operator_id, remote_password_file=self.upstream.credentials["operator"],
                              remote_timeout=5, users=USERS)
        self.web_origin = serve(stack, make_server("127.0.0.1", 0, self.app, threaded=True))
        ports.add(urlsplit(self.web_origin).port)
        self.client = self.app.test_client()
        self.headers = login(self.client, "admin")

    def category(self, category):
        return self.whitelist.save(submission(self.whitelist.snapshot(), {GROUP: category}), "fixture-admin")

    def send(self, action):
        return self.client.post(PATH, headers=self.headers, json=action)

    def restart_middle_notice_service(self):
        self.manager.group_sends = self.manager.manual_notices()


@pytest.fixture
def link(tmp_path, notice):
    with ExitStack() as stack:
        yield ConnectedNoticeHarness(notice, tmp_path, stack)


def test_connected_reports_manual_configuration_without_enabling_automation(link):
    link.manager.settings = replace(link.settings, manual_group_notice_url="")
    result = link.client.get(PATH)
    assert result.status_code == 200
    assert result.json["channel"] == "wecom_manual_notice"
    assert result.json["reason"] == "manual_notice_configuration_incomplete"
    assert result.json["available"] is False


def test_empty_ledger_notice_through_connected_http_with_auto_disabled_and_quiet(link):
    store = link.manager.store
    assert not store.list("demand") and not store.list("publication") and not store.actions()
    policy = link.manager.policy()
    link.manager.save_policy({"values": {"automation_enabled": False}, "expected_version": policy["version"],
                              "reason": "synthetic notice with automation off"}, {"id": "fixture", "role": "admin"})
    assert not link.manager.policy()["values"]["automation_enabled"]
    assert not link.manager.service.settings.send_enabled
    actions_before = store.actions()
    local_hour = datetime.fromtimestamp(link.manager.clock(), tz=timezone(timedelta(hours=8))).hour
    assert not link.manager.service.settings.followup_start_hour <= local_hour < link.manager.service.settings.followup_end_hour
    assert link.app.test_client().get(PATH).status_code == 401
    reply_client = link.app.test_client()
    assert reply_client.get(PATH, headers=login(reply_client, "reply_admin")).status_code == 403
    snapshot = link.client.get(PATH).json
    assert snapshot["available"] and snapshot["records"] == [] and len(snapshot["targets"]) == 1
    target = snapshot["targets"][0]
    action = request_for(target, text=TEXT)
    assert link.client.post(PATH, json=action).status_code == 403
    assert link.send({**action, "kind": "targeted_group_message", "merchant_id": "m1"}).status_code == 400
    for field in ("quote_id", "member_id", "private_recipient", "_operator"):
        assert link.send({**action, field: "extra"}).status_code == 400
    with ThreadPoolExecutor(max_workers=2) as pool:
        def submit(_index):
            browser = link.app.test_client()
            return browser.post(PATH, headers=login(browser, "admin"), json=action)
        first, second = pool.map(submit, range(2))
    assert first.status_code == second.status_code == 200, (first.json, second.json)
    assert first.json == second.json and first.json["status"] == "submitted"
    assert not first.json["receiver_visible"] and first.json["receipt"]["raw_result"]["message_id"] == "fixture-vendor-id"
    assert link.fixture.calls == [(11029, {"conversation_id": GROUP, "content": TEXT}, {"client_id": CLIENT, "bound_only": True})]
    assert store.actions() == actions_before and not store.list("demand")
    for field in (*link.fixture.target, "text"):
        assert link.send({**action, field: "different"}).status_code == 409
    other = link.app.test_client()
    other_headers = login(other, "operator")
    assert other.post(PATH, headers=other_headers, json=action).status_code == 403
    assert other.get(PATH).json["records"] == []
    link.restart_middle_notice_service()
    assert link.send(action).json == first.json
    assert link.client.get(PATH).json["records"] == [first.json]
    assert len(link.fixture.calls) == sum(method == "POST" for method, _path in link.endpoints) == 1


@pytest.mark.parametrize("category", ["test", "off"])
@pytest.mark.parametrize("phase", ["before_reserve", "after_reserve"])
def test_revoked_catalog_never_reaches_scrm_post(link, category, phase):
    action = request_for(link.client.get(PATH).json["targets"][0])
    if phase == "before_reserve":
        link.category(category)
        assert link.send(action).status_code == 403
        assert not link.manager.management.list(ENTITY)
    else:
        channel = link.manager.group_sends.channel
        upstream = channel.availability

        def revoke(target):
            assert link.manager.management.get(ENTITY, action["request_id"])["status"] == "pending_review"
            link.category(category)
            return upstream(target)

        link.fixture.patch.setattr(channel, "availability", revoke)
        assert link.send(action).json["status"] == "not_submitted"
    assert all(method != "POST" for method, _path in link.endpoints) and not link.fixture.calls


@pytest.mark.parametrize("category", ["test", "off"])
def test_route_revocation_and_notice_submission_have_a_single_order(link, category):
    target = link.client.get(PATH).json["targets"][0]
    action = request_for(target)
    whitelist_path = "/api/workbench/wecom-group-whitelist"
    selections = submission(link.client.get(whitelist_path).json, {GROUP: category})
    channel = link.manager.group_sends.channel
    original = channel.request
    handoff, resume, revoking, revoked = Event(), Event(), Event(), Event()

    def delayed(payload, *, submit=False):
        if submit:
            handoff.set()
            assert resume.wait(10)
        return original(payload, submit=submit)

    def revoke():
        revoking.set()
        result = link.whitelist.save(selections, "fixture-admin")
        revoked.set()
        return result

    link.fixture.patch.setattr(channel, "request", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(link.send, action)
        assert handoff.wait(10)
        revocation = pool.submit(revoke)
        try:
            assert revoking.wait(10)
            assert not revoked.wait(0.5), "revocation returned before an authorized in-flight notice was handed off"
            assert not link.fixture.calls
        finally:
            resume.set()
        assert sending.result(10).json["status"] == "submitted"
        assert revocation.result(10)["mode"] == "production"
    assert not link.whitelist.permit(link.fixture.target, sending=True)
    assert link.client.get(PATH).json["targets"] == []
    assert link.send(request_for(target)).status_code == 403
    assert link.send(action).json["status"] == "submitted"
    assert len(link.fixture.calls) == sum(method == "POST" for method, _path in link.endpoints) == 1


@pytest.mark.parametrize("phase", ["before_post", "after_post", "middle_writeback"])
def test_interruptions_are_reconciled_by_read_only_get_without_new_submission(link, phase):
    action = request_for(link.client.get(PATH).json["targets"][0])
    group_sends = link.manager.group_sends
    channel = group_sends.channel
    upstream = channel.request
    operation_count = int(phase != "before_post")

    def interrupted(payload, *, submit=False):
        if not submit:
            return upstream(payload)
        if phase == "after_post":
            upstream(payload, submit=True)
        raise NoticeUnavailable("manual_notice_adapter_outcome_unknown")

    if phase == "middle_writeback":
        def no_writeback(*_args):
            raise KeyboardInterrupt
        link.fixture.patch.setattr(group_sends, "_finish", no_writeback)
        with pytest.raises(KeyboardInterrupt):
            group_sends.submit(action, {"id": link.fixture.actor, "role": "admin"})
    else:
        link.fixture.patch.setattr(channel, "request", interrupted)
        assert link.send(action).json["status"] == "pending_review"
    link.restart_middle_notice_service()
    assert link.send(action).json["status"] == "pending_review"
    result = link.client.get(PATH).json["records"][0]
    assert result["status"] == ("submitted" if operation_count else "pending_review")
    assert len(link.fixture.calls) == sum(method == "POST" for method, _path in link.endpoints) == operation_count


@pytest.mark.skipif(os.environ.get("SCRM_ORCA_BROWSER_TEST") != "1", reason="requires the local Orca browser")
def test_orca_connected_notice_normal_entry_and_durable_receipt(link):
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    worktree = os.environ.get("ORCA_BROWSER_WORKTREE", "path:" + str(Path(__file__).resolve().parents[1]))
    page = None

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--worktree", worktree, "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, text=True, encoding="utf-8", capture_output=True,
                                env=environment, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        assert result.returncode == 0, (arguments[0], result.stdout, result.stderr)
        response = json.loads(result.stdout)
        assert response["ok"], response
        return response["result"]

    def wait(text):
        browser("wait", "--text", text)

    def click(selector):
        browser("click", "--element", selector)

    try:
        page = browser("tab", "create", "--url", "about:blank")["browserPageId"]
        browser("goto", "--url", link.web_origin + "/ui")
        browser("wait", "--selector", "input[name=password]")
        browser("fill", "--element", "input[name=username]", "--value", "admin")
        browser("fill", "--element", "input[name=password]", "--value-stdin", stdin=USERS["admin"]["password"])
        browser("keypress", "--key", "Enter")
        wait("账号与群")
        click('[data-action="navigate"][data-page="accounts"]')
        wait("人工群消息")
        click('[data-action="admin-group-send-read"]')
        wait("合成公告授权群")
        select = '.admin-group-send select[name="target"]'
        text = '.admin-group-send textarea[name="text"]'
        submit = '[data-action="admin-group-send-submit"]'
        value = json.dumps(list(link.fixture.target.values()), separators=(",", ":"))
        browser("select", "--element", select, "--value", value)
        browser("fill", "--element", text, "--value", TEXT)
        click(submit)
        wait("已提交 · 未核实送达")
        click(".admin-group-send details summary")
        wait("fixture-vendor-id")
        assert link.fixture.calls == [(11029, {"conversation_id": GROUP, "content": TEXT}, {"client_id": CLIENT, "bound_only": True})]
        browser("eval", "--expression", f"document.querySelector('{submit}').click()")
        browser("reload")
        wait("人工群消息")
        click('[data-action="admin-group-send-read"]')
        wait("已提交 · 未核实送达")
        click('[data-action="admin-group-send-new"]')
        browser("select", "--element", select, "--value", value)
        browser("fill", "--element", text, "--value", "synthetic title with unknown outcome")
        link.fixture.vendor_result = {"code": 200, "success": True}
        click(submit)
        wait("通道原始结果无法确认提交状态")
        link.fixture.patch.setitem(link.fixture.scrm.CONFIG, "send_mode", "dry_run")
        click('[data-action="admin-group-send-read"]')
        wait("SCRM 人工外发被禁用")
        assert len(link.fixture.calls) == sum(method == "POST" for method, _path in link.endpoints) == 2
    finally:
        if page:
            browser("tab", "close", "--page", page)
