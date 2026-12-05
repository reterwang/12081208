"""The normal manual message page binds a stable merchant to its preview."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from werkzeug.serving import make_server

from tests.test_workbench_connectivity_manual_targeted import TEXT, targeted
from tests.test_workbench_group_send import USERS
from tests.test_wecom_workbench_ingress import wecom_workbench


def test_connected_page_uses_targeted_operation_and_server_preview_revision():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const source = {id: 'trusted-source', domain: 'synthetic', dataset_id: 'independent-dataset', version: 'permission-v1', observed_at: 100};
const target = {scope: 'synthetic', account_id: 'account', binding_id: 'binding', group_id: 'R:fixture', name: '已核群',
 operations: ['targeted_group_message'], members: [{merchant_id: 'stable-merchant', nickname: '<同名>', target_revision: 'a'.repeat(64),
 evidence: {membership_id: 'membership-v1', roster_source: source, mentions_source: source, identity_source: source}}]};
let records = [];
let targets = [target];
const calls = [];
const ctx = {ui: {}, state: {mode: 'connected'}, session: {operator: 'admin', role: 'admin'}, render() {}, toast() {},
 escape: value => String(value).replaceAll('<', '&lt;'), formatTime: String, icon: () => '', badge: String,
 api: async (path, options) => { calls.push(options);
  if (options) { const record = {...options.body, status: 'submitted', operator: 'admin', member_id: 'native-original',
   membership_id: 'membership-v1', receipt: {channel: 'wecom_manual_targeted', reason: 'manual_targeted_delivery_unverified',
   raw_result: {message_id: 'synthetic-target-receipt'}}}; records = [record]; return record; }
  return {channel: 'wecom_manual_notice', available: Boolean(targets.length), targets, records, operations: {
   group_notice: {available: false, configured: false, reason: 'manual_notice_disabled'},
   targeted_group_message: {available: Boolean(targets.length), configured: true, reason: targets.length ? null : 'manual_targeted_reader_missing'}}};
 }};
const action = (name, extra = {}) => handleAdminAction(name, {dataset: {}, ...extra}, ctx);
const input = (name, value) => action('admin-input', {name, value, dataset: {draft: 'group-send'}});
const render = () => renderAdminPage('accounts', ctx);
await action('admin-group-send-read');
await input('target', JSON.stringify(['synthetic', 'account', 'binding', 'R:fixture']));
await input('merchant_id', 'stable-merchant');
await input('text', '当前定向正文');
for (const value of ['原生 @ 一名商户', 'stable-merchant', '&lt;同名>', 'membership-v1', 'trusted-source',
 'permission-v1', '合成来源', '人工公告未启用', '目标依据版本']) assert.ok(render().includes(value), value);
assert.ok(!render().includes('只支持普通群公告'));
await action('admin-group-send-submit', {closest: () => ({reportValidity: () => true})});
assert.deepEqual({...calls[1].body, request_id: 'checked'}, {scope: 'synthetic', account_id: 'account', binding_id: 'binding',
 group_id: 'R:fixture', kind: 'targeted_group_message', merchant_id: 'stable-merchant', target_revision: 'a'.repeat(64),
 text: '当前定向正文', request_id: 'checked'});
await action('admin-group-send-read');
assert.equal(calls.filter(Boolean).length, 1);
assert.ok(render().includes('synthetic-target-receipt'));
assert.ok(render().includes('native-original'));
assert.ok(render().includes('已提交 · 未核实送达'));
targets = [];
await action('admin-group-send-read');
assert.ok(render().includes('未装配独立的当前成员与原生 @ 权限来源'));
assert.ok(render().includes('>提交单商户原生 @</button>'));
assert.ok(!render().includes('>提交群公告</button>'));
await action('admin-group-send-submit', {closest: () => ({reportValidity: () => true})});
assert.equal(calls.filter(Boolean).length, 1);
"""
    result = subprocess.run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                            cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_targeted_preflight_refusal_can_refresh_but_transport_uncertainty_stays_locked():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
for (const status of [403, 503]) {
 const target = {scope: 'synthetic', account_id: 'account', binding_id: 'binding', group_id: 'R:fixture', name: '授权群',
  operations: ['targeted_group_message'], members: [{merchant_id: 'stable', nickname: 'merchant', target_revision: 'a'.repeat(64)}]};
 let posts = 0;
 const ctx = {ui: {}, state: {mode: 'connected'}, session: {operator: 'admin', role: 'admin'}, render() {}, toast() {},
  escape: String, formatTime: String, icon: () => '', badge: String,
  api: async (path, options) => {
   if (options) { posts++; if (posts === 1) throw Object.assign(new Error('refused'), {status});
    return {...options.body, status: 'submitted', receipt: {channel: 'wecom_manual_targeted'}}; }
   return {channel: 'wecom_manual_notice', available: true, targets: [target], records: [], operations: {
    group_notice: {available: false}, targeted_group_message: {available: true}}};
  }};
 const action = (name, extra = {}) => handleAdminAction(name, {dataset: {}, ...extra}, ctx);
 const input = (name, value) => action('admin-input', {name, value, dataset: {draft: 'group-send'}});
 await action('admin-group-send-read');
 await input('target', JSON.stringify(['synthetic', 'account', 'binding', 'R:fixture']));
 await input('merchant_id', 'stable'); await input('text', '当前正文');
 const submit = () => action('admin-group-send-submit', {closest: () => ({reportValidity: () => true})});
 await submit(); await action('admin-group-send-read'); await submit();
 assert.equal(posts, status === 403 ? 2 : 1);
 assert.ok(renderAdminPage('accounts', ctx).includes(status === 403 ? '已提交 · 未核实送达' : '不要重复提交同一动作'));
}
"""
    result = subprocess.run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                            cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def exercise_targeted_browser(case, directory):
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    selector = os.environ["ORCA_BROWSER_WORKTREE"]
    artifacts = Path(os.environ.get("ORCA_TARGETED_EVIDENCE_DIR", directory / "targeted-browser-evidence"))
    artifacts.mkdir(parents=True, exist_ok=True)
    page, journal, receipt = None, [], {}
    server, thread, origin = None, None, None

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=45,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = json.loads(result.stdout)
        journal.append({"command": arguments[0], "result": reply.get("result"), "error": reply.get("error")})
        assert result.returncode == 0 and reply["ok"], (arguments[0], result.stdout, result.stderr)
        return reply["result"]

    def verify(values):
        browser("eval", "--expression", "(() => {const section=document.querySelector('.admin-group-send');"
            + "const text=section.innerText+'\\n'+(section.querySelector('textarea')?.value||'');"
            + "for(const value of " + json.dumps(values, ensure_ascii=False)
            + ") if(!text.includes(value)) throw new Error('missing: '+value);})()")

    def screenshot(name, selector=".admin-group-send"):
        browser("eval", "--expression", "document.querySelector(" + json.dumps(selector)
                + ").scrollIntoView({block:'start',behavior:'instant'})")
        result = browser("screenshot")
        path = result.get("path") if isinstance(result, dict) else None
        assert path and Path(path).is_file(), result
        shutil.copyfile(path, artifacts / name)

    def login():
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=USERS["admin"]["password"])
        browser("click", "--element", '#login-form button[type="submit"]')
        browser("wait", "--selector", '[data-action="admin-group-send-read"]')

    def refresh():
        browser("click", "--element", '[data-action="admin-group-send-read"]')
        browser("wait", "--text", "群公告")

    try:
        case.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
        server = make_server("127.0.0.1", 0, case.frontend_app, threaded=True)
        assert server.server_port not in {19483, 19484, 18082, 18079}
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        page = browser("tab", "create", "--worktree", selector, "--url", origin + "/#accounts")["browserPageId"]
        browser("snapshot", "--interactive")
        login()
        refresh()
        browser("wait", "--text", "合成定向授权群")
        target = json.dumps([case.route[field] for field in ("scope", "account_id", "binding_id", "group_id")], separators=(",", ":"))
        browser("select", "--element", '.admin-group-send [name="target"]', "--value", target)
        browser("select", "--element", '.admin-group-send [name="merchant_id"]', "--value", "registered-two")
        browser("fill", "--element", '.admin-group-send [name="text"]', "--value", TEXT)
        verify(["原生 @ 一名商户", "registered-one", "registered-two", "membership-two", "业务身份", "current-roster",
                "mention-permissions", "business-mapping-v1", "合成来源", "目标依据版本", TEXT])
        assert case.native.calls == []
        screenshot("targeted-preview.png")
        browser("click", "--element", '[data-action="admin-group-send-submit"]')
        browser("wait", "--text", "已提交 · 未核实送达")
        browser("eval", "--expression", "document.querySelector('.admin-group-send details summary').scrollIntoView({block:'center',behavior:'instant'})")
        browser("click", "--element", ".admin-group-send details summary")
        verify(["native-two", "membership-two", "fixture-single-mention-receipt", TEXT])
        assert len(case.native.calls) == 1
        screenshot("targeted-original-receipt.png", ".admin-group-send table")
        browser("reload")
        browser("wait", "--selector", '[data-action="admin-group-send-read"]')
        refresh()
        browser("wait", "--text", "已提交 · 未核实送达")
        assert len(case.native.calls) == 1
        browser("click", "--element", '[data-action="admin-group-send-new"]')
        browser("select", "--element", '.admin-group-send [name="target"]', "--value", target)
        browser("select", "--element", '.admin-group-send [name="merchant_id"]', "--value", "registered-two")
        browser("fill", "--element", '.admin-group-send [name="text"]', "--value", TEXT)
        case.native.vendor_result = {"code": 0, "success": True}
        browser("click", "--element", '[data-action="admin-group-send-submit"]')
        browser("wait", "--text", "待核实")
        assert len(case.native.calls) == 2
        case.start(reader=False)
        case.patch.setattr(case.scrm, "MANUAL_TARGETED_READER", None)
        server.app = case.frontend_app
        browser("reload")
        login()
        refresh()
        browser("wait", "--text", "待核实")
        verify(["native-two", "membership-two", "已提交 · 未核实送达", "待核实", TEXT])
        screenshot("targeted-restarted-unknown.png", ".admin-group-send table")
        records = case.snapshot()["records"]
        assert sorted(record["status"] for record in records) == ["pending_review", "submitted"]
        assert all(record["member_id"] == "native-two" and record["receiver_visible"] is False for record in records)
        assert len(case.native.calls) == sum(method == "POST" for method, _path in case.endpoints) == 2
        receipt.update(origin=origin, page_id=page, native_calls=2, success_calls=1, ambiguous_calls=1,
            ordinary_sends=0, native_member="native-two", membership_id="membership-two", source_domain="synthetic",
            receiver_visible=False, reader_removed_restart=True, statuses=sorted(record["status"] for record in records))
    finally:
        primary_error = sys.exc_info()[1]
        cleanup_errors = []
        try:
            if page:
                browser("tab", "close", "--page", page)
                receipt["closed"] = True
        except BaseException as error:
            cleanup_errors.append(error)
        try:
            if server is not None and thread is not None and thread.is_alive():
                server.shutdown()
        except BaseException as error:
            cleanup_errors.append(error)
        try:
            if server is not None:
                server.server_close()
        except BaseException as error:
            cleanup_errors.append(error)
        try:
            if thread is not None and thread.ident is not None:
                thread.join(timeout=5)
                if thread.is_alive():
                    raise RuntimeError("targeted browser server did not stop")
        except BaseException as error:
            cleanup_errors.append(error)
        for name, value in {"log": journal, "receipt": receipt, "cleanup": {"closed": receipt.get("closed", False),
                "page_id": page, "origin": origin, "server_thread_alive": thread.is_alive() if thread is not None else False,
                "cleanup_errors": [type(error).__name__ for error in cleanup_errors]}}.items():
            try:
                (artifacts / ("targeted-browser-" + name + ".json")).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
            except BaseException as error:
                cleanup_errors.append(error)
        if cleanup_errors:
            raise BaseExceptionGroup("targeted browser cleanup failed", ([primary_error] if primary_error is not None else []) + cleanup_errors) from None


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_TARGETED_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
def test_actual_connected_targeted_message_browser(targeted, tmp_path):
    exercise_targeted_browser(targeted, tmp_path)


@pytest.mark.parametrize("failure", ["missing-worktree", "blocked-artifacts"])
def test_targeted_browser_preflight_starts_no_resources(monkeypatch, tmp_path, failure):
    server_factory, thread_factory = Mock(), Mock()
    monkeypatch.setattr(sys.modules[__name__], "make_server", server_factory)
    monkeypatch.setattr(sys.modules[__name__], "Thread", thread_factory)
    if failure == "missing-worktree":
        monkeypatch.delenv("ORCA_BROWSER_WORKTREE", raising=False)
        expected = KeyError
    else:
        monkeypatch.setenv("ORCA_BROWSER_WORKTREE", "path:synthetic-cleanup-test")
        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        monkeypatch.setenv("ORCA_TARGETED_EVIDENCE_DIR", str(blocker))
        expected = FileExistsError
    with pytest.raises(expected):
        exercise_targeted_browser(SimpleNamespace(patch=monkeypatch, frontend_app=object()), tmp_path)
    server_factory.assert_not_called()
    thread_factory.assert_not_called()


def test_targeted_browser_thread_start_failure_closes_the_created_socket(monkeypatch, tmp_path):
    monkeypatch.setenv("ORCA_BROWSER_WORKTREE", "path:synthetic-cleanup-test")
    monkeypatch.setenv("ORCA_TARGETED_EVIDENCE_DIR", str(tmp_path / "artifacts"))
    server, thread = Mock(server_port=19866), Mock(ident=None)
    thread.is_alive.return_value = False
    thread.start.side_effect = RuntimeError("synthetic thread start failure")
    monkeypatch.setattr(sys.modules[__name__], "make_server", Mock(return_value=server))
    monkeypatch.setattr(sys.modules[__name__], "Thread", Mock(return_value=thread))
    with pytest.raises(RuntimeError, match="synthetic thread start failure"):
        exercise_targeted_browser(SimpleNamespace(patch=monkeypatch, frontend_app=object()), tmp_path)
    server.server_close.assert_called_once_with()
    server.shutdown.assert_not_called()
    thread.join.assert_not_called()


def test_targeted_browser_close_failure_still_stops_service_and_keeps_the_primary_error(monkeypatch, tmp_path):
    monkeypatch.setenv("ORCA_BROWSER_WORKTREE", "path:synthetic-cleanup-test")
    artifacts = tmp_path / "artifacts"
    monkeypatch.setenv("ORCA_TARGETED_EVIDENCE_DIR", str(artifacts))
    server, thread = Mock(server_port=19866), Mock(ident=1)
    thread.is_alive.return_value = True
    server.shutdown.side_effect = lambda: setattr(thread.is_alive, "return_value", False)
    monkeypatch.setattr(sys.modules[__name__], "make_server", Mock(return_value=server))
    monkeypatch.setattr(sys.modules[__name__], "Thread", Mock(return_value=thread))
    commands = []

    def cli(command, **_options):
        commands.append(command[1:3])
        if command[1:3] == ["tab", "create"]:
            result = {"browserPageId": "targeted-page"}
        elif command[1:3] == ["tab", "close"]:
            return subprocess.CompletedProcess(command, 1, json.dumps({"ok": False, "error": "synthetic close failure"}), "")
        else:
            raise RuntimeError("synthetic browser body failure")
        return subprocess.CompletedProcess(command, 0, json.dumps({"ok": True, "result": result}), "")

    monkeypatch.setattr(subprocess, "run", cli)
    with pytest.raises(BaseExceptionGroup) as caught:
        exercise_targeted_browser(SimpleNamespace(patch=monkeypatch, frontend_app=object()), tmp_path)
    assert commands[-1] == ["tab", "close"]
    server.shutdown.assert_called_once_with()
    server.server_close.assert_called_once_with()
    thread.join.assert_called_once_with(timeout=5)
    assert any(isinstance(error, RuntimeError) and str(error) == "synthetic browser body failure" for error in caught.value.exceptions)
    assert any(isinstance(error, AssertionError) and "synthetic close failure" in str(error) for error in caught.value.exceptions)
    cleanup = json.loads((artifacts / "targeted-browser-cleanup.json").read_text(encoding="utf-8"))
    assert cleanup["server_thread_alive"] is False and cleanup["closed"] is False
