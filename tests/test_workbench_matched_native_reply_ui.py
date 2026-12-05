"""Normal rule pages expose matched native targets and preserve one-shot receipts."""

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread

import pytest
from werkzeug.serving import make_server

from tests.test_wecom_workbench_ingress import wecom_workbench
from tests.test_workbench_connectivity_matched_native_reply import MatchedCase, MatchedHarness, native_http
from tests.test_workbench_connectivity_seller_intake import PASSWORD


def test_normal_matched_rule_page_shows_frozen_targets_versions_and_individual_outcomes():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'synthetic', account_id: 'receiver', binding_id: 'binding', group_id: 'R:matched'};
const settings = {purchase_wait_minutes: 1, followup_hours: 12, new_seller_gap_days: 3, new_seller_last_day: 14,
 work_start: '00:00', work_end: '24:00', matched_text: '本次实际匹配正文', empty_text: 'empty', new_seller_text: 'seller'};
const replyText = {branch: 'matched', mode: 'override', source: 'group_override', text: settings.matched_text,
 saved_text: settings.matched_text, group_version: 7, global_version: null};
const target = {merchant_id: 'business-buyer', member_id: 'native-buyer', membership_id: 'membership-current',
 target_epoch: 'group-epoch-current', target_revision: 'a'.repeat(64), target_proof: {
 identity_source: {id: 'approved-business-source', domain: 'synthetic', dataset_id: 'identity-dataset', version: 'identity-v5'},
 roster_source: {id: 'complete-roster-source', domain: 'synthetic', dataset_id: 'roster-dataset', version: 'roster-v3'},
 mentions_source: {id: 'mention-permission-source', domain: 'synthetic', dataset_id: 'permission-dataset', version: 'permission-v4'},
 roster_digest: 'b'.repeat(64), mentions_digest: 'c'.repeat(64)}};
const decision = {kind: 'matched', purchase_event_id: 'purchase-event', condition_version: 2, settings_version: 7,
 reply_text_version: {group: 7, global: null}, target};
const action = {id: 'action-latest', status: 'submitted', reason: 'native_quote_delivery_unverified',
 purchase_event_id: 'purchase-event', buyer_id: 'native-buyer', merchant_id: 'business-buyer', product_id: 'product-latest',
 target_event_id: 'seller-event-latest', operation: 'native_mention_and_quote', mention_member_ids: ['native-buyer'],
 quoted_message_id: 'seller-message-latest', purpose: 'first_lookup_matched', transport: 'scrm_wecom_native',
 contract: {source: 'synthetic-combined-provider', domain: 'synthetic', version: 'combined-v2'},
 quote: {event_id: 'seller-event-latest', message_id: 'seller-message-latest', sender_id: 'native-seller',
 text: '完整卖家 <script>原帖</script> https://synthetic.invalid/item-latest'},
 text: settings.matched_text, reply_text: replyText, decision, receipt_id: 'finite-submitted-receipt', receiver_visible: false};
const failed = {...action, id: 'action-second', product_id: 'product-second', status: 'failed',
 reason: 'native_quote_provider_rejected', receipt_id: 'finite-failed-receipt'};
const uncertain = {...action, id: 'action-third', product_id: 'product-third', status: 'unknown',
 reason: 'native_quote_provider_outcome_unknown', receipt_id: undefined};
const unfinished = {id: 'frozen-unfinished-action', status: 'not_sent', reason: 'plan_not_completed',
 purchase_event_id: 'purchase-incomplete', buyer_id: 'native-buyer', merchant_id: 'business-buyer',
 product_id: 'frozen-unfinished-product', target_event_id: 'frozen-original-event',
 quote: {event_id: 'frozen-original-event', message_id: 'frozen-original-message', sender_id: 'another-seller',
 text: '未完成项也保留完整原帖 https://synthetic.invalid/frozen'}, text: settings.matched_text, reply_text: replyText};
const record = {event_id: 'purchase-event', message_id: 'purchase-message', merchant_id: 'business-buyer', state: 'matched',
 reason: 'confirmed_group_posts', occurred_at: 100, matches: [],
 first_reply: {status: 'mixed', reason: 'see_action_results', at: 200, actions: [action, failed, uncertain]}};
const unfinishedRecord = {...record, event_id: 'purchase-incomplete', message_id: 'incomplete-message',
 first_reply: {status: 'not_sent', reason: 'plan_not_completed', at: 201, actions: [unfinished]}};
const snapshot = {rules: ['purchase_lookup'], routes: [{route, settings, settings_version: 7,
 global_reply_version: 4, reply_text: {matched: replyText}, activation: {purchase_lookup: {enabled: true, activated_at: 50}},
 records: [record, unfinishedRecord], new_seller_records: []}]};
const calls = [];
const ctx = {ui: {}, state: {mode: 'connected'}, session: {role: 'admin'}, icon: () => '', badge: String, formatTime: String,
 escape: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
 render() {}, toast() {}, api: async (path, options) => {calls.push({path, options}); return structuredClone(snapshot);}};
const original = JSON.stringify(snapshot);
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const page = renderAdminPage('policies', ctx);
for (const expected of ['同条原生 @ 与引用', '求购 purchase-event · 买家 native-buyer',
 '商户 business-buyer · 原生成员 native-buyer · 入群代次 membership-current', 'group-epoch-current',
 'a'.repeat(64), 'approved-business-source', 'identity-v5', '名册 roster-v3', '权限 permission-v4',
 '用途 first_lookup_matched', 'synthetic-combined-provider', 'combined-v2', 'seller-event-latest',
 '作者 native-seller', '完整卖家 &lt;script&gt;原帖&lt;/script&gt; https://synthetic.invalid/item-latest',
 '本次实际匹配正文', '分群覆盖 v7', '见各动作结果', '已提交 · 未核实送达', '提交失败', '待核实',
 'finite-submitted-receipt', 'finite-failed-receipt', '提供方调用中断，保留原动作待核实', 'frozen-unfinished-product',
 'frozen-original-message', '未完成项也保留完整原帖', '已冻结原目标，动作尚未完成；不补发或换帖']) {
 assert.ok(page.includes(expected), `missing: ${expected}`);
}
assert.ok(!page.includes('<script>原帖</script>'));
assert.ok(!page.includes('data-action="admin-first-reply-retry"'));
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
assert.equal(renderAdminPage('policies', ctx), page);
assert.equal(JSON.stringify(snapshot), original);
assert.deepEqual(calls.map(call => call.path), ['/api/workbench/wecom-group-rules', '/api/workbench/wecom-group-rules']);
assert.ok(calls.every(call => call.options === undefined));
"""
    result = subprocess.run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
        cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_normal_settings_page_labels_only_configured_native_purposes_and_each_observation():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage} from './middle_platform/web/workbench/admin.js';
const cases = [
 {name: 'none', purposes: [], expected: ['用途与提供方合同待核对。'], absent: ['已配置首查', '当前仅授权']},
 {name: 'empty-and-matched', purposes: ['first_lookup_empty', 'first_lookup_matched'],
  expected: ['首查无匹配', '首查有匹配', '同条原生 @ 与引用'], absent: ['不包含原生 @', '新卖家']},
 {name: 'matched-only', purposes: ['first_lookup_matched'],
  expected: ['首查有匹配', '同条原生 @ 与引用'], absent: ['不包含原生 @', '首查无匹配', '新卖家']},
 {name: 'seller-and-matched', purposes: ['new_seller', 'first_lookup_matched'],
  expected: ['新卖家', '首查有匹配', '双端许可', '完整历史证据'], absent: ['首查无匹配', '不包含原生 @']},
 {name: 'legacy-empty-and-seller', purposes: ['first_lookup_empty', 'new_seller'],
  expected: ['首查无匹配与新卖家两个独立用途', '双端许可', '完整历史证据'], absent: ['首查有匹配']},
 {name: 'all-three', purposes: ['first_lookup_empty', 'new_seller', 'first_lookup_matched'],
  expected: ['首查无匹配', '首查有匹配', '同条原生 @ 与引用', '新卖家', '双端许可', '完整历史证据'],
  absent: ['首查无匹配与新卖家两个独立用途', '不包含原生 @']}
];
const observations = {
 first_lookup_empty: {group: 'R:observed-empty', label: '首查无匹配', source: 'synthetic-empty-contract'},
 first_lookup_matched: {group: 'R:observed-matched', label: '首查有匹配', source: 'synthetic-matched-contract'},
 new_seller: {group: 'R:observed-seller', label: '新卖家', source: 'synthetic-seller-contract'}
};
for (const scenario of cases) {
 const observed = scenario.purposes.map(purpose => ({route: {group_id: observations[purpose].group}, purposes: [purpose],
  contract: {domain: 'synthetic', source: observations[purpose].source, version: 'observed-v3'}}));
 const ctx = {ui: {}, session: {role: 'admin'}, state: {mode: 'connected', readiness: {runtime: {mode: 'full',
  source: 'synthetic', native_channel: {deployment_configured: true, adapter_loaded: true,
  purposes: scenario.purposes, observed_capabilities: observed}}}},
  icon: () => '', badge: String, formatTime: String, escape: value => String(value).replaceAll('<', '&lt;'),
  api: () => {throw new Error('settings rendering must stay read-only');}};
 const page = renderAdminPage('settings', ctx);
 for (const expected of [...scenario.expected, '正式通道与收件端效果尚未独立验收。']) {
  assert.ok(page.includes(expected), `${scenario.name} missing: ${expected}`);
 }
 for (const absent of scenario.absent) assert.ok(!page.includes(absent), `${scenario.name} unexpected: ${absent}`);
 for (const purpose of scenario.purposes) {
  const expected = observations[purpose];
  assert.ok(page.includes(`${expected.group} · ${expected.label}`), `${scenario.name} mislabeled observed ${purpose}`);
  assert.ok(page.includes(expected.source), `${scenario.name} missing observed source ${purpose}`);
 }
}
"""
    result = subprocess.run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
        cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def matched_browser_worktree():
    selector = os.environ["ORCA_BROWSER_WORKTREE"]
    coordinator = Path(__file__).resolve().parents[2] / "workbench-connectivity-sol"
    if not selector.startswith("path:") or Path(selector[5:]).resolve() != coordinator.resolve():
        raise ValueError("matched browser must use the approved coordinator worktree")
    return selector


def exercise_matched_reply_browser(case, directory, *, product_count, mixed_receipts=False):
    selector = matched_browser_worktree()
    if product_count not in (1, 2, 3):
        raise ValueError("matched browser accepts one to three isolated products")
    if not Path(case.settings.data_dir).resolve().is_relative_to(Path(directory).resolve()):
        raise ValueError("matched browser requires its isolated test data directory")
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    label = "mixed-three" if mixed_receipts else f"submitted-{product_count}"
    artifacts = Path(os.environ.get("ORCA_MATCHED_REPLY_EVIDENCE_DIR", Path(directory) / "browser-evidence")) / label
    artifacts.mkdir(parents=True, exist_ok=True)
    page, journal, receipt = None, [], {}
    server, thread, origin = None, None, None
    body = "请核对这件本群商品的原帖及当前条件。"

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=45,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = json.loads(result.stdout)
        journal.append({"command": arguments[0], "ok": reply.get("ok"), "error": reply.get("error")})
        assert result.returncode == 0 and reply.get("ok") is True, (arguments[0], result.stdout, result.stderr)
        return reply["result"]

    def verify(values, *, purchase_id=None):
        selected = "document.querySelector('main')" if purchase_id is None else (
            "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
            + json.dumps(purchase_id) + "))")
        expression = "(() => { const row = " + selected + "; if (!row) throw new Error('missing purchase row');"
        expression += "const text = row.innerText; for (const value of " + json.dumps(values, ensure_ascii=False)
        expression += ") if (!text.includes(value)) throw new Error('missing: ' + value); })()"
        browser("eval", "--expression", expression)

    def refresh(purchase):
        browser("click", "--element", '[data-action="admin-wecom-rules-read"]')
        browser("wait", "--text", purchase["message_id"])
        browser("wait", "--text", "同条原生 @ 与引用")
        browser("eval", "--expression", "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
            + json.dumps(purchase["event_id"]) + ")).querySelectorAll('details').forEach(details => { details.open = true; })")

    def capture(name, purchase):
        browser("eval", "--expression", "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
            + json.dumps(purchase["event_id"]) + ")).scrollIntoView({block: 'center', behavior: 'instant'})")
        result = browser("screenshot")
        source_path = result.get("path") if isinstance(result, dict) else None
        assert source_path and Path(source_path).is_file(), result
        shutil.copyfile(source_path, artifacts / name)

    try:
        case.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
        server = make_server("127.0.0.1", 0, case.frontend_app, threaded=True)
        assert server.server_port not in {19483, 19484, 18082, 18079}
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        page = browser("tab", "create", "--worktree", selector, "--url", origin + "/#policies")["browserPageId"]
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        browser("wait", "--selector", '[data-action="admin-wecom-rules-read"]')
        browser("click", "--element", '[data-action="admin-wecom-rules-read"]')
        browser("wait", "--selector", '.admin-wecom-rule-form [name="purchase_wait_minutes"]')
        for field, value in {"purchase_wait_minutes": "1", "work_start": "00:00", "work_end": "24:00"}.items():
            browser("fill", "--element", f'.admin-wecom-rule-form [name="{field}"]', "--value", value)
        browser("select", "--element", '.admin-wecom-rule-form [name="reply_mode_matched"]', "--value", "override")
        browser("fill", "--element", '.admin-wecom-rule-form [name="matched_text"]', "--value", body)
        browser("click", "--element", '[data-action="admin-wecom-rules-save"]')
        browser("wait", "--text", "群参数 v1")
        configured = case.rules()
        assert configured["settings"]["purchase_wait_minutes"] == 1
        assert configured["reply_text"]["matched"]["text"] == body
        assert configured["activation"] == {} and case.native.calls == []
        browser("click", "--element", '[data-action="admin-wecom-rules-activate"][data-rule="purchase_lookup"]')
        browser("wait", "--selector", '[data-action="admin-wecom-rules-activate"][data-rule="purchase_lookup"][data-enabled="false"]')
        case.clock.advance(1)
        originals = []
        for index in range(1, product_count + 1):
            product_id = f"browser-product-{index}"
            original, original_raw = case.offer(product_id)
            originals.append((product_id, original, original_raw))
        purchase, raw = case.purchase()
        assert purchase["state"] == "waiting" and case.native.calls == []
        if mixed_receipts:
            def provider(session, request):
                case.native.outcome = ("submitted", "failed", TimeoutError("synthetic matched provider uncertainty"))[len(case.native.calls)]
                return case.native.send_provider(session, request)

            case.patch.setattr(case.native.scrm, "WECOM_NATIVE_MATCHED_SENDER", provider)
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        current = case.record(purchase)
        actions = current["first_reply"]["actions"]
        assert current["state"] == "matched" and len(actions) == product_count
        expected_statuses = ["submitted", "failed", "unknown"] if mixed_receipts else ["submitted"] * product_count
        assert [action["status"] for action in actions] == expected_statuses
        assert len(case.native.calls) == product_count
        for action, request, (product_id, original, original_raw) in zip(actions, case.native.calls, reversed(originals)):
            assert action["product_id"] == product_id
            assert request["action"]["operation"] == "native_mention_and_quote"
            assert request["action"]["mention_member_ids"] == [purchase["sender_id"]]
            assert request["action"]["quote"]["text"] == original_raw["data"]["content"]
            assert request["action"]["quote"]["event_id"] == original["event_id"]
            assert request["action"]["text"] == body and request["purpose"] == "first_lookup_matched"
            assert action["receiver_visible"] is False
        before_read = copy.deepcopy((case.native.calls, case.middle_reads, case.mapping_reads, case.scrm_reads,
                                     case.reads, case.catalog_reads))
        refresh(purchase)
        expected_text = ["同条原生 @ 与引用", "用途 first_lookup_matched", "synthetic-matched-provider", "matched-v1",
            f"求购 {purchase['event_id']} · 买家 {purchase['sender_id']}",
            f"商户 {purchase['merchant_id']} · 原生成员 {purchase['sender_id']} · 入群代次 membership:{purchase['sender_id']}",
            "名册 v1", "权限 v1", "business-identity v1", "分群覆盖 v1", body, "已提交 · 未核实送达"]
        for product_id, original, original_raw in originals:
            expected_text.extend([product_id, original_raw["data"]["content"], original["message_id"], "作者 fixture-seller"])
        if mixed_receipts:
            expected_text.extend(["见各动作结果", "提交失败", "待核实"])
        verify(expected_text, purchase_id=purchase["event_id"])
        capture("matched-current-targets-and-receipts.png", purchase)
        refresh(purchase)
        assert (case.native.calls, case.middle_reads, case.mapping_reads, case.scrm_reads,
                case.reads, case.catalog_reads) == before_read
        prior_reply = copy.deepcopy(current["first_reply"])
        case.start()
        case.case.worker()
        browser("reload")
        browser("wait", "--selector", '[data-action="admin-wecom-rules-read"]')
        refresh(purchase)
        verify(expected_text, purchase_id=purchase["event_id"])
        assert case.record(purchase)["first_reply"] == prior_reply and len(case.native.calls) == product_count
        assert case.source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
        capture("matched-original-receipts-after-restart.png", purchase)
        receipt.update(browser_page_id=page, origin=origin, purchase_event_id=purchase["event_id"],
            purchase_message_id=raw["data"]["server_id"], products=product_count, statuses=expected_statuses,
            native_calls=product_count, ordinary_sends=0, settings_version=1, reply_source="group_override",
            provider_domain="synthetic", receiver_visible=False, restart_get_only=True, read_only_refresh=True)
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
                    raise RuntimeError("matched browser server did not stop")
        except BaseException as error:
            cleanup_errors.append(error)
        for name, value in {"log": journal, "receipt": receipt, "cleanup": {
            "closed": receipt.get("closed", False), "page_id": page, "origin": origin,
            "server_thread_alive": thread.is_alive() if thread is not None else False,
            "cleanup_errors": [type(error).__name__ for error in cleanup_errors]}}.items():
            try:
                (artifacts / f"matched-browser-{name}.json").write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
            except BaseException as error:
                cleanup_errors.append(error)
        if cleanup_errors:
            raise BaseExceptionGroup("matched browser cleanup failed",
                ([primary_error] if primary_error is not None else []) + cleanup_errors) from None


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_MATCHED_REPLY_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
@pytest.mark.parametrize("product_count,mixed_receipts", [(1, False), (2, False), (3, False), (3, True)],
    ids=["one-submitted", "two-submitted", "three-submitted", "three-partial"])
def test_actual_connected_matched_reply_browser(wecom_workbench, tmp_path, product_count, mixed_receipts):
    matched_browser_worktree()
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        exercise_matched_reply_browser(case, tmp_path, product_count=product_count, mixed_receipts=mixed_receipts)
