"""Finite first-lookup evidence on the existing normal rule and runtime pages."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from subprocess import run
from threading import Thread

import pytest
from werkzeug.serving import make_server

from tests.test_scrm_wecom_group_native import NativeHarness, native_http
from tests.test_wecom_workbench_ingress import GROUP, wecom_workbench
from tests.test_workbench_connectivity_first_lookup import NativeFirstLookupCase
from tests.test_workbench_connectivity_seller_intake import PASSWORD


def test_normal_rules_show_consumed_wait_original_copy_version_and_contract_domain():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'synthetic', account_id: 'receiver', binding_id: 'binding', group_id: 'R:sample'};
const settings = {purchase_wait_minutes: 2, followup_hours: 12, new_seller_gap_days: 3, new_seller_last_day: 14,
 work_start: '00:00', work_end: '24:00', matched_text: 'matched', empty_text: 'empty', new_seller_text: 'seller'};
const copy = {branch: 'empty', mode: 'inherit', source: 'global_default', group_version: 7, global_version: 3, text: '有效文案'};
const quote = {event_id: 'native-event', message_id: 'original-message', sender_id: 'buyer', text: '求购 <script>原文</script>'};
const record = {event_id: quote.event_id, message_id: quote.message_id, state: 'empty', reason: 'complete_group_post_check',
 occurred_at: 100, decided_at: 220, lookup_wait: {minutes: 2, settings_version: 7, source_occurred_at: 100, due_at: 220},
 first_reply: {status: 'submitted', reason: 'native_quote_delivery_unverified', at: 220, actions: [{id: 'action-key',
 status: 'submitted', quote, text: '本次实际正文', reply_text: copy, receipt_id: 'synthetic-receipt',
 transport: 'scrm_wecom_native', contract: {source: 'synthetic-native-provider', domain: 'synthetic', version: 'fixture-v1'},
 purpose: 'first_lookup_empty', operation: 'native_quote', mention_member_ids: [], receiver_visible: false}]}};
const ctx = {ui: {}, state: {}, session: {role: 'admin'}, icon: () => '', badge: String, formatTime: String,
 escape: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
 render() {}, toast() {}, api: async () => ({rules: ['purchase_lookup'], routes: [{route, settings, activation: {}, records: [record]}]})};
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const page = renderAdminPage('policies', ctx);
for (const value of ['实际等待 2 分钟', '参数 v7', '到期 220', '原消息 100', '已提交 · 未核实送达',
 '合成原生引用边界', 'synthetic-native-provider', 'fixture-v1', 'original-message', 'native-event', 'buyer',
 '本次实际正文', '全局默认 v3', 'synthetic-receipt', '求购 &lt;script&gt;原文&lt;/script&gt;']) {
 assert.ok(page.includes(value), `missing: ${value}`);
}
assert.ok(!page.includes('<script>原文</script>'));
assert.ok(!page.includes('已提交（离线回执）'));
"""
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def exercise_first_lookup_browser(case, directory):
    case.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
    server = make_server("127.0.0.1", 0, case.frontend_app, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    artifacts = Path(os.environ.get("ORCA_FIRST_LOOKUP_EVIDENCE_DIR", directory / "browser-evidence"))
    artifacts.mkdir(parents=True, exist_ok=True)
    page, journal, receipt = None, [], {}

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

    def verify(values, *, event_id=None, absent=()):
        select = "document.querySelector('main')" if event_id is None else (
            "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
            + json.dumps(event_id) + "))")
        expression = "(() => { const element = " + select + "; if (!element) throw new Error('missing row'); const text = element.innerText;"
        expression += "for (const value of " + json.dumps(values, ensure_ascii=False) + ") if (!text.includes(value)) throw new Error('missing: ' + value);"
        expression += "for (const value of " + json.dumps(absent, ensure_ascii=False) + ") if (text.includes(value)) throw new Error('unexpected: ' + value); })()"
        browser("eval", "--expression", expression)

    def refresh(text):
        browser("click", "--element", '[data-action="admin-wecom-rules-read"]')
        browser("wait", "--text", text)

    def screenshot(name, *, row_text):
        browser("eval", "--expression", "[...document.querySelectorAll('tr')].find(row => row.innerText.includes("
                + json.dumps(row_text) + ")).scrollIntoView({block: 'center', behavior: 'instant'})")
        result = browser("screenshot")
        path = result.get("path") if isinstance(result, dict) else None
        if path and Path(path).is_file():
            shutil.copyfile(path, artifacts / name)

    try:
        page = browser("tab", "create", "--worktree", os.environ["ORCA_BROWSER_WORKTREE"],
                       "--url", origin + "/#policies")["browserPageId"]
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        browser("wait", "--selector", '[data-action="admin-wecom-rules-read"]')
        browser("click", "--element", '[data-action="admin-wecom-rules-read"]')
        browser("wait", "--selector", '.admin-wecom-rule-form [name="purchase_wait_minutes"]')
        for field, value in {"purchase_wait_minutes": "2", "work_start": "00:00", "work_end": "24:00"}.items():
            browser("fill", "--element", f'.admin-wecom-rule-form [name="{field}"]', "--value", value)
        browser("click", "--element", '[data-action="admin-wecom-rules-save"]')
        browser("wait", "--text", "群参数 v1")
        assert case.rules()["activation"] == {} and case.native.calls == []
        browser("click", "--element", '[data-action="admin-wecom-rules-activate"][data-rule="purchase_lookup"]')
        browser("wait", "--selector", '[data-action="admin-wecom-rules-activate"][data-rule="purchase_lookup"][data-enabled="false"]')
        case.clock.advance(1)
        waiting, raw = case.purchase(text="求购 iPhone 15 Pro 256G 2台，原生首查一")
        refresh(waiting["message_id"])
        verify(["等待中", "实际等待 2 分钟", "参数 v1", "原消息", "到期"], event_id=waiting["event_id"])
        screenshot("first-lookup-waiting.png", row_text=waiting["event_id"])
        case.clock.now = waiting["lookup_wait"]["due_at"] - 2
        assert case.source.deliver_once() is False
        reply_body = "我有符合条件的两台手机"
        reply_id, _ = case.submit_native("引用：" + raw["data"]["content"] + "\n" + reply_body,
            sender="fixture-seller", reply_conversation_id=GROUP,
            quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": reply_body})
        case.deliver()
        reply_batch = case.source.receipts[-1]["batch_id"]
        case.clock.now = waiting["lookup_wait"]["due_at"]
        case.case.worker()
        refresh("有效引用回复，跳过")
        verify(["有效引用回复，跳过", reply_body], event_id=waiting["event_id"])
        assert case.record(waiting)["reply"]["event_id"] == reply_id and case.native.calls == []
        assert case.detail("batch", reply_batch)["state"] == "waiting"
        case.recognize([], queries=())
        assert case.detail("batch", reply_batch)["state"] == "processed"
        assert case.source.deliver_once() is False
        empty, raw_empty = case.purchase(text="求购 iPhone 15 Pro 256G 2台，原生首查二")
        case.clock.now = empty["lookup_wait"]["due_at"]
        case.case.worker()
        refresh("合成原生引用边界")
        verify(["已核实无匹配", "已提交 · 未核实送达", "合成原生引用边界", "synthetic-native-provider", "fixture-v1"],
               event_id=empty["event_id"])
        browser("eval", "--expression", "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
                + json.dumps(empty["event_id"]) + ")).querySelector('details > summary').click()")
        verify([raw_empty["data"]["content"], "本次实际正文", "全局默认 v0", "fixture-buyer", "synthetic-native-receipt"],
               event_id=empty["event_id"])
        screenshot("first-lookup-empty-receipt.png", row_text=empty["event_id"])
        sent = case.record(empty)["first_reply"]
        assert len(case.native.calls) == 1
        case.catalog_complete = False
        assert case.source.deliver_once() is False
        unknown, _ = case.purchase(text="求购 iPhone 15 Pro 256G 2台，原生首查三")
        case.clock.now = unknown["lookup_wait"]["due_at"]
        case.case.worker()
        refresh(unknown["message_id"])
        verify(["未知 / 待核实", "group_post_coverage_incomplete"], event_id=unknown["event_id"],
               absent=["已提交", "本次实际正文", "可按同一条件稍后再查"])
        case.start()
        browser("reload")
        browser("wait", "--selector", '[data-action="admin-wecom-rules-read"]')
        refresh(empty["message_id"])
        verify(["合成原生引用边界", "fixture-v1", "已提交 · 未核实送达"], event_id=empty["event_id"])
        browser("eval", "--expression", "location.hash = 'settings'")
        browser("wait", "--selector", ".admin-settings-layout")
        verify(["无匹配原生引用", "有匹配原生 @ 加引用", "当前仅授权首查已核实无匹配", "提供方合同", "同条 @ 与引用适配器"])
        screenshot("first-lookup-runtime.png", row_text="无匹配原生引用")
        assert case.record(empty)["first_reply"] == sent and len(case.native.calls) == 1
        assert case.source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
        receipt.update(browser_page_id=page, origin=origin, waiting=waiting["event_id"], suppressed_reply=reply_id,
            empty=empty["event_id"], unknown=unknown["event_id"], native_calls=1, ordinary_sends=0,
            provider_domain="synthetic", receiver_visible=False, settings_version=1)
    finally:
        try:
            if page:
                browser("tab", "close", "--page", page)
                receipt["closed"] = True
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            (artifacts / "first-lookup-browser-log.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")
            (artifacts / "first-lookup-browser-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_FIRST_LOOKUP_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
def test_actual_connected_first_lookup_browser(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = None

        def reply_reader(event, purchase):
            return {"event_id": event["event_id"], "target_event_id": purchase["event_id"],
                "source": "synthetic-native-reply", "product": {**case.specification, "status": "available"}}

        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin, reply_reader=reply_reader)
        exercise_first_lookup_browser(case, tmp_path)
