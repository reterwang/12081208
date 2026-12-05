"""Normal rule pages expose seller history, current quote and finite receipts."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import Thread

import pytest
from werkzeug.serving import make_server

from tests.test_scrm_wecom_group_native import NativeHarness, native_http
from tests.test_wecom_workbench_ingress import wecom_workbench
from tests.test_workbench_connectivity_new_seller_reminder import NewSellerCase
from tests.test_workbench_connectivity_seller_intake import PASSWORD


def test_normal_rule_page_shows_separate_history_sources_and_actual_body():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'synthetic', account_id: 'receiver', binding_id: 'binding', group_id: 'R:sample'};
const settings = {purchase_wait_minutes: 2, followup_hours: 12, new_seller_gap_days: 3, new_seller_last_day: 10,
 work_start: '00:00', work_end: '24:00', matched_text: 'matched', empty_text: 'empty', new_seller_text: 'seller'};
const source = {domain: 'synthetic', revision: 'independent-v7', observed_at: 220, complete: true,
 complete_from: 50, complete_through: 220};
const record = {merchant_id: 'seller', first_post: {event_id: 'native-first', message_id: 'first-message', occurred_at: 100},
 trigger: {event_id: 'native-trigger', message_id: 'trigger-message', occurred_at: 220}, status: 'submitted',
 reason: 'native_quote_delivery_unverified', day: 4, window: {first_day: 4, last_day: 10}, settings_version: 7,
 membership: {joined_at: 50, membership_epoch: 'membership-generation', source: {...source, id: 'membership-source'}},
 coverage: {originals: {...source, id: 'original-history-source'}, claims: {...source, id: 'claim-history-source'},
 orders: {...source, id: 'order-history-source'}}, gaps: [],
 quote: {event_id: 'native-trigger', message_id: 'trigger-message', sender_id: 'native-seller', text: '商品 <script>原文</script>'},
 reply_text: {source: 'group_override', group_version: 7, global_version: null}, text: '本次实际新卖家正文',
 purpose: 'new_seller', contract: {source: 'synthetic-native-provider', domain: 'synthetic', version: 'fixture-v1'},
 receipt: {status: 'submitted', receipt_id: 'synthetic-new-seller-receipt', receiver_visible: false}};
const ctx = {ui: {}, state: {}, session: {role: 'admin'}, icon: () => '', badge: String, formatTime: String,
 escape: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
 render() {}, toast() {}, api: async () => ({rules: ['new_seller'], routes: [{route, settings,
 activation: {}, records: [], new_seller_records: [record]}]})};
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const page = renderAdminPage('policies', ctx);
for (const value of ['membership-generation', '入群', 'original-history-source', 'claim-history-source',
 'order-history-source', '源观测 1970/1/1 08:03:40', 'independent-v7', '完整区间 1970/1/1 08:00:50–1970/1/1 08:03:40', 'first-message', 'trigger-message',
 '4–10', '分群覆盖 v7', '本次实际新卖家正文', 'synthetic-new-seller-receipt', '已提交 · 未核实送达',
 '合成原生引用边界', 'synthetic-native-provider', 'fixture-v1', '商品 &lt;script&gt;原文&lt;/script&gt;']) {
 assert.ok(page.includes(value), `missing: ${value}`);
}
assert.ok(!page.includes('<script>原文</script>'));
assert.ok(!page.includes('新卖家首台未成交提醒（离线）'));
"""
    result = subprocess.run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                            cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def exercise_new_seller_browser(case, directory):
    case.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
    server = make_server("127.0.0.1", 0, case.frontend_app, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    artifacts = Path(os.environ.get("ORCA_NEW_SELLER_EVIDENCE_DIR", directory / "browser-evidence"))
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

    def verify(values, *, row_text=None, absent=()):
        select = "document.querySelector('main')" if row_text is None else (
            "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
            + json.dumps(row_text) + "))")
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
        assert path and Path(path).is_file(), result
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
        browser("wait", "--selector", '.admin-wecom-rule-form [name="new_seller_gap_days"]')
        for field, value in {"new_seller_gap_days": "3", "new_seller_last_day": "10",
                             "work_start": "00:00", "work_end": "24:00"}.items():
            browser("fill", "--element", f'.admin-wecom-rule-form [name="{field}"]', "--value", value)
        browser("select", "--element", '.admin-wecom-rule-form [name="reply_mode_new_seller"]', "--value", "override")
        browser("fill", "--element", '.admin-wecom-rule-form [name="new_seller_text"]', "--value", "请关注这位新卖家的当前商品。")
        browser("click", "--element", '[data-action="admin-wecom-rules-save"]')
        browser("wait", "--text", "群参数 v1")
        assert case.rules()["activation"] == {} and case.native.calls == []
        browser("click", "--element", '[data-action="admin-wecom-rules-activate"][data-rule="new_seller"]')
        browser("wait", "--selector", '[data-action="admin-wecom-rules-activate"][data-rule="new_seller"][data-enabled="false"]')
        case.clock.advance(1)
        first_id, first_raw = case.publish()
        refresh(first_raw["data"]["server_id"])
        verify(["first_post", "1 / 4–10", "入群", "synthetic-membership-1"], row_text=first_raw["data"]["server_id"])
        assert case.record(first_id)["status"] == "not_sent" and case.native.calls == []
        screenshot("new-seller-first-post.png", row_text=first_raw["data"]["server_id"])
        case.day(4)
        trigger_id, trigger_raw = case.publish()
        sent = case.record(trigger_id)
        refresh("合成原生引用边界")
        verify(["4 / 4–10", "已提交 · 未核实送达", "synthetic-membership-1", "synthetic-original-history",
            "synthetic-claim-history", "synthetic-shipment-history", "源观测", "完整区间", "fixture-v1"],
            row_text=trigger_raw["data"]["server_id"])
        browser("eval", "--expression", "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
                + json.dumps(trigger_raw["data"]["server_id"]) + ")).querySelector('details > summary').click()")
        verify([trigger_raw["data"]["content"], "本次实际正文", "分群覆盖 v1", "请关注这位新卖家的当前商品。",
                "synthetic-native-receipt"], row_text=trigger_raw["data"]["server_id"])
        screenshot("new-seller-current-quote-receipt.png", row_text=trigger_raw["data"]["server_id"])
        request, = case.native.calls
        assert request["decision"]["first_event_id"] == first_id
        assert request["action"]["quote"]["event_id"] == trigger_id and request["action"]["mention_member_ids"] == []
        case.start()
        case.case.worker()
        browser("reload")
        browser("wait", "--selector", '[data-action="admin-wecom-rules-read"]')
        refresh(trigger_raw["data"]["server_id"])
        verify(["合成原生引用边界", "已提交 · 未核实送达", "synthetic-original-history"],
               row_text=trigger_raw["data"]["server_id"])
        assert case.record(trigger_id) == sent and len(case.native.calls) == 1
        browser("eval", "--expression", "location.hash = 'settings'")
        browser("wait", "--selector", ".admin-settings-layout")
        verify(["首查无匹配与新卖家两个独立用途", "新卖家独立用途的提供方合同", "正式入群与三类历史来源",
                "正式通道与收件端效果尚未独立验收"])
        screenshot("new-seller-runtime-gaps.png", row_text="正式入群与三类历史来源")
        assert case.source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
        receipt.update(browser_page_id=page, origin=origin, first=first_id, trigger=trigger_id, native_calls=1,
            ordinary_sends=0, provider_domain="synthetic", receiver_visible=False, settings_version=1,
            window={"first_day": 4, "last_day": 10}, reply_source="group_override", restart_persisted=True)
    finally:
        try:
            if page:
                browser("tab", "close", "--page", page)
                receipt["closed"] = True
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            (artifacts / "new-seller-browser-log.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")
            (artifacts / "new-seller-browser-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_NEW_SELLER_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
def test_actual_connected_new_seller_browser(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NewSellerCase(source, patch, tmp_path, native, origin)
        exercise_new_seller_browser(case, tmp_path)
