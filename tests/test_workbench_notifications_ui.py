"""Read notification delivery through the normal workbench UI."""
import json
import os
from pathlib import Path
import socket
import subprocess
from subprocess import run as run_command
import threading

import pytest
from werkzeug.serving import make_server

from tests.test_wecom_workbench_ingress import wecom_workbench
from tests.test_workbench_connectivity_notifications import USERS, notification_case, notification_callback_case


def ui_script(snapshot, checks, *, initial_hash="#records", setup=""):
    harness = r"""
import assert from 'node:assert/strict';
const initial = __SNAPSHOT__;
const page = {innerHTML: '', dataset: {}};
const drawer = {innerHTML: '', replaceChildren() {this.innerHTML = '';}, querySelector() {return {focus() {}};}};
const modal = {innerHTML: '', open: false, addEventListener() {}, querySelectorAll() {return [];},
  showModal() {this.open = true;}, close() {this.open = false;}};
const toast = {innerHTML: '', replaceChildren() {this.innerHTML = '';}};
const nodes = {'#application': {setAttribute() {}}, '#drawer-root': drawer, '#modal': modal,
  '#page-content': page, '#toast-root': toast};
const handlers = {};
const windowHandlers = {};
globalThis.document = {body: {style: {}}, querySelector: selector => nodes[selector], querySelectorAll: () => [],
  addEventListener(type, handler) {handlers[type] = handler;}};
globalThis.window = {scrollY: 0, scrollTo() {}, matchMedia: () => ({matches: false}),
  addEventListener(type, handler) {windowHandlers[type] = handler;}};
globalThis.location = {hash: __HASH__};
globalThis.history = {replaceState(_state, _title, hash) {location.hash = hash;}};
const journal = [];
let nextState = initial;
let responder = null;
let sessionPayload = {authenticated: true, mode: 'connected', role: 'operator', id: 'operator-01'};
globalThis.fetch = async (path, options) => {
  journal.push([path, options.method || 'GET']);
  if (responder) {
    const response = await responder(path, options);
    if (response) return response;
  }
  const payload = path === '/api/session' ? sessionPayload
    : path === '/api/workbench/state' ? nextState : null;
  assert.notEqual(payload, null, path);
  return {ok: true, json: async () => payload};
};
globalThis.setInterval = () => {};
const tick = () => new Promise(resolve => setImmediate(resolve));
const click = async (action, data = {}) => {
  const target = {dataset: {action, ...data}, matches: () => false,
    closest: selector => selector === '[data-action]' ? target : null};
  await handlers.click({type: 'click', target, preventDefault() {}});
};
__SETUP__
await import('./middle_platform/web/workbench/app.js');
await tick();
__CHECKS__
"""
    script = harness.replace("__SNAPSHOT__", json.dumps(snapshot, ensure_ascii=False)).replace(
        "__HASH__", json.dumps(initial_hash)).replace("__CHECKS__", checks).replace("__SETUP__", setup)
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=20)
    assert result.returncode == 0, result.stderr


def snapshot(**changes):
    return {"synthetic": True, "now": 1796428800, "issues": [], "actions": [], "notifications": [],
            "notification_delivery": [], "directory": {"accounts": [], "groups": [], "merchants": []}, **changes}


def delivery(key, state="submitted", *, version=3, outcome=None, attempts=1):
    return {"action_key": key, "kind": "notification", "subject": "issue-01", "state": state,
            "payload": {"issue_id": "issue-01", "issue_version": version}, "attempts": attempts,
            "updated_at": 1796428800, "due_at": 1796428800,
            "outcome": outcome if outcome is not None else {"state": state, "reason": "feishu_api_accepted", "message_id": "om_fixture",
                                   "api_accepted": True, "receiver_visible": False, "read": False}}


def test_bell_shows_latest_notifications_and_versioned_delivery_receipt():
    notices = [{"id": f"notice-{index}", "kind": "policy_changed", "subject_id": "issue-01", "title": f"通知样本{index}",
                "at": 1796428800 - index} for index in range(32)]
    ui_script(snapshot(notifications=notices, issues=[{"id": "issue-01", "state": "open", "_version": 3}],
                       notification_delivery=[delivery("current"), delivery("historical", version=2)]), r"""
await click('notifications');
assert.equal(modal.open, true);
assert.match(modal.innerHTML, /通知样本0</);
assert.doesNotMatch(modal.innerHTML, /通知样本31</);
assert.match(modal.innerHTML, /飞书 API 已受理/);
assert.match(modal.innerHTML, /issue-01/);
assert.match(modal.innerHTML, /通知对应待办版本 v3/);
assert.match(modal.innerHTML, /通知对应待办版本 v2/);
assert.match(modal.innerHTML, /历史版本/);
assert.match(modal.innerHTML, /om_fixture/);
assert.match(modal.innerHTML, /未核实收件人可见或已读/);
assert.match(modal.innerHTML, /data-action="notification-issue"/);
assert.doesNotMatch(modal.innerHTML, /data-action="retry-action"|data-action="inspect-action"/);
await click('notifications-more');
assert.match(modal.innerHTML, /通知样本31</);
assert.ok(journal.every(([, method]) => method === 'GET'));
""")


@pytest.mark.parametrize(("enabled", "loaded", "runner", "expected"), [
    (False, True, {"status": "heartbeat", "thread_alive": True}, "部署开关已关闭"),
    (True, False, {"status": "heartbeat", "thread_alive": True}, "目的地与凭据未就绪"),
    (True, True, {"status": "stopped", "thread_alive": False}, "通知后台已停止"),
    (True, True, {"status": "error", "thread_alive": True, "last_error": "TimeoutError"}, "通知后台执行异常"),
    (True, True, {"status": "stale", "thread_alive": True}, "通知后台心跳过期"),
])
def test_bell_explains_deployment_dependencies_and_observed_worker(enabled, loaded, runner, expected):
    readiness = {"feishu_enabled": enabled, "feishu_configured": loaded, "background_enabled": True,
                 "runtime": {"modules": {"notifications": {"switch_on": enabled,
                     "missing": [] if loaded else ["notification_destination"],
                     "dependencies": {"notification_destination": {"adapter_loaded": loaded}}}},
                     "runners": {"notifications": runner}}}
    ui_script(snapshot(readiness=readiness, notification_delivery=[delivery("waiting", "queued", attempts=0, outcome={})]),
              "await click('notifications');\n"
              f"assert.ok(modal.innerHTML.includes({json.dumps(expected, ensure_ascii=False)}));\n" + r"""
assert.match(modal.innerHTML, /部署管理员/);
assert.match(modal.innerHTML, /尝试 0 次/);
assert.doesNotMatch(modal.innerHTML, /data-action="retry-action"|<input|<textarea/);
""")


def test_bell_distinguishes_safe_retry_unknown_rejection_and_cancelled_receipts():
    states = [delivery("executing", "executing", outcome={"state": "executing"}),
              delivery("rejected", "blocked", outcome={"state": "blocked", "reason": "feishu_send_rejected",
                  "definitely_not_sent": True, "http_status": 403, "api_code": 230013}),
              delivery("unknown", "unknown", outcome={"state": "unknown", "reason": "notification_lease_expired"}),
              delivery("cancelled", "cancelled", outcome={"state": "cancelled", "reason": "notification_issue_stale"}),
              delivery("failed", "failed", attempts=3, outcome={"state": "failed", "reason": "feishu_retry_limit"}),
              delivery("retry", "queued", outcome={"state": "queued", "reason": "feishu_auth_rejected",
                  "definitely_not_sent": True, "retryable": True, "retry_at": 1796428805})]
    ui_script(snapshot(notification_delivery=states), r"""
await click('notifications');
assert.match(modal.innerHTML, /投递中 · 等待回执/);
assert.match(modal.innerHTML, /明确未提交消息/);
assert.match(modal.innerHTML, /投递结果待核实/);
assert.match(modal.innerHTML, /执行占位到期/);
assert.match(modal.innerHTML, /已取消/);
assert.match(modal.innerHTML, /达到有限自动重试上限/);
assert.match(modal.innerHTML, /下次受控重试/);
assert.doesNotMatch(modal.innerHTML, /data-action="retry-action"|data-action="inspect-action"/);
""")


ISSUE_READER = r"""
responder = async path => {
  const payload = path === '/api/matters/issue/issue-01'
    ? {id: 'issue-01', kind: 'batch', subject_id: 'batch-01', state: 'resolved', _version: 4, reason: 'recognition_invalid'}
    : path === '/api/matters/batch/batch-01'
      ? {id: 'batch-01', state: 'blocked', filters: {}, updated_at: 1796428800, source_batches: [], evidence: []} : null;
  return payload ? {ok: true, json: async () => payload} : null;
};
"""


def test_notification_opens_current_issue_and_labels_its_historical_delivery_version():
    ui_script(snapshot(notification_delivery=[delivery("historical", version=2)]), r"""
await click('notifications');
await click('notification-issue', {id: 'issue-01', version: '2'});
assert.equal(modal.open, false);
assert.match(drawer.innerHTML, /通知对应待办版本 v2/);
assert.match(drawer.innerHTML, /当前待办 v4/);
assert.match(drawer.innerHTML, /已处理/);
assert.match(drawer.innerHTML, /历史版本/);
assert.ok(journal.some(([path]) => path === '/api/matters/issue/issue-01'));
assert.ok(journal.some(([path]) => path === '/api/matters/batch/batch-01'));
assert.ok(journal.every(([, method]) => method === 'GET'));
""", setup=ISSUE_READER)


@pytest.mark.parametrize("authenticated", [True, False])
def test_feishu_issue_deep_link_opens_after_normal_authentication(authenticated):
    setup = ISSUE_READER + ("sessionPayload.authenticated = false;" if not authenticated else "")
    checks = r"""
if (!sessionPayload.authenticated) {
  sessionPayload = {...sessionPayload, authenticated: true};
  const errorBox = {hidden: true};
  const form = {dataset: {form: 'login'}, isConnected: true,
    elements: {username: {value: 'operator'}, password: {value: 'synthetic-password'}},
    querySelectorAll: () => [], querySelector: () => errorBox};
  await handlers.submit({target: form, preventDefault() {}});
}
await tick();
assert.match(drawer.innerHTML, /当前待办 v4/);
assert.match(drawer.innerHTML, /已处理/);
assert.ok(journal.some(([path]) => path === '/api/matters/issue/issue-01'));
"""
    ui_script(snapshot(), checks, initial_hash="#issue=issue-01", setup=setup)


def test_missing_issue_deep_link_has_a_readable_result():
    ui_script(snapshot(), r"""
await tick();
assert.equal(modal.open, true);
assert.match(modal.innerHTML, /通知事项暂不可用/);
assert.match(modal.innerHTML, /不存在或已不在当前可见范围/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#issue=missing-issue", setup=r"""
responder = async path => path.startsWith('/api/matters/')
  ? {ok: false, status: 404, json: async () => ({error: 'not found'})} : null;
""")


def test_closing_a_deep_link_renders_the_pending_page():
    ui_script(snapshot(), r"""
await tick();
assert.match(drawer.innerHTML, /当前待办 v4/);
await click('close-drawer');
assert.equal(location.hash, '#pending');
assert.equal(drawer.innerHTML, '');
assert.equal(page.dataset.page, 'pending');
""", initial_hash="#issue=issue-01", setup=ISSUE_READER)


def test_a_late_notification_issue_error_cannot_interrupt_new_navigation():
    ui_script(snapshot(), r"""
await click('notifications');
let release;
responder = async path => path === '/api/matters/issue/issue-01'
  ? new Promise(resolve => {release = resolve;}) : null;
const pending = click('notification-issue', {id: 'issue-01', version: '2'});
await tick();
location.hash = '#records';
windowHandlers.hashchange();
release({ok: false, status: 404, json: async () => ({error: 'not found'})});
await pending;
assert.equal(modal.open, false);
assert.equal(drawer.innerHTML, '');
""")


def test_cancelled_issue_refresh_keeps_the_existing_posting_decision_flow_safe():
    ui_script(snapshot(posting_compliance={"records": []}), r"""
await click('matter', {kind: 'issue', id: 'issue-01'});
await click('posting-decision', {decision: 'resolve_violation'});
let release;
responder = async (path, options) => {
  if (options.method === 'POST') return {ok: false, status: 409, json: async () => ({error: 'version changed'})};
  if (path === '/api/matters/issue/issue-01') return new Promise(resolve => {release = resolve;});
  return null;
};
globalThis.FormData = class { *[Symbol.iterator]() {yield ['reason', '合成人工核对原因'];} };
const errorBox = {hidden: true, isConnected: true};
const form = {dataset: {}, querySelector: selector => selector === '.form-error' ? errorBox : null,
  closest: selector => selector === '#modal' ? modal : null};
const pending = handlers.submit({target: form, preventDefault() {}});
await tick();
assert.equal(typeof release, 'function');
location.hash = '#records';
windowHandlers.hashchange();
release({ok: true, json: async () => ({id: 'issue-01', kind: 'batch', subject_id: 'batch-01', state: 'open', _version: 2})});
await pending;
assert.equal(errorBox.hidden, true, errorBox.textContent);
assert.equal(modal.open, false);
assert.equal(drawer.innerHTML, '');
""", setup=ISSUE_READER.replace("state: 'resolved', _version: 4, reason: 'recognition_invalid'",
                                 "state: 'open', _version: 2, reason: 'group_posting_violation'"))


def test_notification_refresh_is_read_only_and_retains_a_labelled_snapshot_during_disconnect():
    ui_script(snapshot(notifications=[{"id": "before", "title": "初始通知", "at": 1796428800}]), r"""
await click('notifications');
nextState = {...initial, notifications: [{id: 'updated', title: '刷新后的通知', at: 1796428801}]};
await click('notifications-refresh');
assert.match(modal.innerHTML, /刷新后的通知/);
assert.match(modal.innerHTML, /快照读取时间/);
responder = async path => path === '/api/workbench/state'
  ? {ok: false, status: 503, json: async () => ({error: 'synthetic upstream disconnected'})} : null;
await click('notifications-refresh');
assert.equal(modal.open, true);
assert.match(modal.innerHTML, /刷新后的通知/);
assert.match(modal.innerHTML, /连接异常 · 上次成功快照/);
assert.match(modal.innerHTML, /当前后台状态待恢复连接后核对/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""")


def test_late_notification_refresh_cannot_reopen_a_modal_after_an_identity_change():
    ui_script(snapshot(notifications=[{"id": "first", "title": "原身份通知", "at": 1796428800}]), r"""
await click('notifications');
let release;
responder = async (path, options) => {
  if (path === '/api/workbench/state') return new Promise(resolve => {release = resolve;});
  if (path === '/api/session' && options.method === 'DELETE') return {ok: true, json: async () => ({authenticated: false, mode: 'connected'})};
  return null;
};
const pending = click('notifications-refresh');
await tick();
assert.equal(typeof release, 'function');
await click('logout');
assert.equal(modal.open, false);
responder = null;
sessionPayload = {...sessionPayload, id: 'operator-02', authenticated: true};
nextState = {...initial, notifications: [{id: 'new-user', title: '新身份通知', at: 1796428802}]};
const errorBox = {hidden: true};
const form = {dataset: {form: 'login'}, isConnected: true,
  elements: {username: {value: 'operator-02'}, password: {value: 'synthetic-password'}},
  querySelectorAll: () => [], querySelector: () => errorBox};
await handlers.submit({target: form, preventDefault() {}});
release({ok: true, json: async () => ({...initial, notifications: [{id: 'late', title: '迟到的原身份通知', at: 1796428805}]})});
await pending;
assert.equal(modal.open, false);
await click('notifications');
assert.match(modal.innerHTML, /新身份通知/);
assert.doesNotMatch(modal.innerHTML, /迟到的原身份通知/);
""")


def test_late_notification_issue_cannot_open_a_drawer_after_logout():
    ui_script(snapshot(), r"""
await click('notifications');
let release;
responder = async (path, options) => {
  if (path.startsWith('/api/matters/')) return new Promise(resolve => {release = resolve;});
  if (path === '/api/session' && options.method === 'DELETE') return {ok: true, json: async () => ({authenticated: false, mode: 'connected'})};
  return null;
};
const pending = click('notification-issue', {id: 'issue-01', version: '2'});
await tick();
assert.equal(typeof release, 'function');
await click('logout');
release({ok: true, json: async () => ({id: 'issue-01', kind: 'batch', subject_id: 'batch-01', state: 'open', _version: 2})});
await pending;
assert.equal(modal.open, false);
assert.equal(drawer.innerHTML, '');
assert.ok(!journal.some(([path]) => path === '/api/matters/batch/batch-01'));
""")


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_NOTIFICATIONS_BROWSER") != "1",
                    reason="requires the local Orca browser")
@pytest.mark.parametrize("scenario,expected_state,visible", [
    ("accepted", "submitted", "飞书 API 已受理"),
    ("rejected", "blocked", "明确未提交消息"),
    ("unknown", "unknown", "投递结果待核实"),
    ("disabled", "queued", "部署开关已关闭"),
])
def test_orca_normal_bell_reads_versioned_receipts_and_opens_the_original_issue(
        tmp_path, request, scenario, expected_state, visible):
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    worktree = os.environ.get("ORCA_BROWSER_WORKTREE", "path:" + str(Path(__file__).resolve().parents[1]))
    page = None

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--worktree", worktree, "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, text=True, encoding="utf-8", capture_output=True,
                                env=environment, timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        assert result.returncode == 0, (arguments[0], result.stdout, result.stderr)
        response = json.loads(result.stdout)
        assert response["ok"], response
        return response["result"]

    context = notification_callback_case(tmp_path / "notifications", request.getfixturevalue("wecom_workbench")) \
        if scenario == "accepted" else notification_case(tmp_path / "notifications", feishu_enabled=scenario != "disabled")
    with context as case:
        if scenario == "rejected":
            case.transport.message = (403, {"code": 230013, "msg": "synthetic permission rejection"})
        if scenario == "unknown":
            case.transport.message = TimeoutError("synthetic message timeout")
        receipt, event = case.ingest_callback() if scenario == "accepted" else case.ingest()
        observed = case.wait_for(lambda state: state["notification_delivery"] and
                                state["notification_delivery"][0]["state"] == expected_state)
        issue, = observed["issues"]
        action, = observed["notification_delivery"]
        delivery_count = len(case.transport.sent)
        def local_bind_address(host, port, family, socket_type, protocol, flags=0):
            assert (host, port, family, socket_type, protocol, flags) == (
                "127.0.0.1", 0, socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, 0)
            return [(family, socket_type, protocol, "", (host, port))]

        with pytest.MonkeyPatch.context() as bind_patch:
            bind_patch.setattr(socket, "getaddrinfo", local_bind_address)
            server = make_server("127.0.0.1", 0, case.workbench, threaded=True)
        assert server.server_port not in {18079, 18082, 19483, 19484}
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        origin = "http://127.0.0.1:" + str(server.server_port)
        try:
            page = browser("tab", "create", "--url", "about:blank")["browserPageId"]
            browser("goto", "--url", origin + "/ui")
            browser("wait", "--selector", "input[name=password]")
            browser("fill", "--element", "input[name=username]", "--value", "admin")
            browser("fill", "--element", "input[name=password]", "--value-stdin", stdin=USERS["admin"]["password"])
            browser("keypress", "--key", "Enter")
            browser("wait", "--text", "账号与群")
            browser("click", "--element", '.topbar [data-action="notifications"]')
            browser("wait", "--text", visible)
            browser("wait", "--text", "通知对应待办版本 v" + str(issue["_version"]))
            row = '[data-notification-action="' + action["action_key"] + '"]'
            browser("click", "--element", row + " details summary")
            receipt_text = {"accepted": "om_synthetic_notification", "rejected": "230013",
                            "unknown": "feishu_transport_unconfirmed", "disabled": "尝试 0 次"}[scenario]
            browser("wait", "--text", receipt_text)
            browser("click", "--element", '[data-action="notifications-refresh"]')
            browser("wait", "--text", visible)
            browser("click", "--element", row + ' [data-action="notification-issue"]')
            browser("wait", "--text", "当前待办 v" + str(issue["_version"]))
            browser("wait", "--text", issue["id"])
            browser("wait", "--text", event["content"]["text"])
            browser("wait", "--text", event["event_id"])
            browser("click", "--element", '.drawer [data-action="trace"]')
            browser("wait", "--text", receipt["batch_id"])
            if scenario == "accepted":
                browser("goto", "--url", origin + "/ui#issue=" + issue["id"])
                browser("wait", "--text", "当前待办 v" + str(issue["_version"]))
                browser("wait", "--text", event["event_id"])
                browser("click", "--element", '.drawer [data-action="close-drawer"]')
                browser("wait", "--url", "#pending")
            assert len(case.transport.sent) == delivery_count == (0 if scenario == "disabled" else 1)
            persisted = case.state()
            assert len(persisted["notification_delivery"]) == 1
            assert persisted["notification_delivery"][0]["state"] == expected_state
        finally:
            try:
                if page:
                    browser("tab", "close", "--page", page)
            finally:
                server.shutdown()
                server_thread.join(timeout=4)
                server.server_close()
                assert not server_thread.is_alive()
