"""Normal arrival pages retain frozen sources, targets, and one-shot receipts."""

import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread

import pytest
from werkzeug.serving import make_server

from tests.test_scrm_wecom_group_native import native_http
from tests.test_wecom_workbench_ingress import wecom_workbench
from tests.test_workbench_connectivity_same_day_arrivals import ARRIVAL_CONTRACT, ArrivalCase, ArrivalHarness
from tests.test_workbench_connectivity_seller_intake import PASSWORD


def test_normal_arrival_rule_page_shows_original_empty_trigger_and_each_native_outcome():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'synthetic', account_id: 'receiver', binding_id: 'binding', group_id: 'R:arrival'};
const settings = {purchase_wait_minutes: 1, followup_hours: 12, new_seller_gap_days: 3, new_seller_last_day: 14,
 work_start: '09:00', work_end: '18:00', matched_text: '当前设置正文', empty_text: 'empty', new_seller_text: 'seller'};
const replyText = {branch: 'matched', mode: 'inherit', source: 'global_default', text: '冻结全局到货正文',
 group_version: 7, global_version: 4};
const target = {merchant_id: 'business-buyer', member_id: 'native-buyer', membership_id: 'membership-current',
 target_epoch: 'arrival-epoch-current', target_revision: 'a'.repeat(64), target_proof: {
 identity_source: {id: 'approved-arrival-identity', domain: 'synthetic', dataset_id: 'identity-data', version: 'identity-v5'},
 roster_source: {id: 'complete-roster-source', domain: 'synthetic', dataset_id: 'roster-data', version: 'roster-v3'},
 mentions_source: {id: 'mention-permission-source', domain: 'synthetic', dataset_id: 'mentions-data', version: 'permission-v4'},
 roster_digest: 'b'.repeat(64), mentions_digest: 'c'.repeat(64)}};
const action = {id: 'arrival-action-first', status: 'submitted', reason: 'native_quote_delivery_unverified',
 purchase_event_id: 'purchase-event', buyer_id: 'native-buyer', merchant_id: 'business-buyer', product_id: 'arrival-product',
 target_event_id: 'selected-seller-event', operation: 'native_mention_and_quote', mention_member_ids: ['native-buyer'],
 quoted_message_id: 'selected-seller-message', purpose: 'same_day_arrival', transport: 'scrm_wecom_native',
 contract: {source: 'synthetic-arrival-provider', domain: 'synthetic', version: 'arrival-v2'},
 quote: {event_id: 'selected-seller-event', message_id: 'selected-seller-message', sender_id: 'native-seller',
 text: '冻结商品完整 <script>原帖</script> https://synthetic.invalid/selected'},
 text: '本次实际到货正文', reply_text: replyText,
 decision: {kind: 'same_day_arrival', purchase_event_id: 'purchase-event', arrival_event_id: 'arrival-trigger-event',
 condition_version: 3, reply_text_version: {group: 7, global: 4}, target},
 receipt_id: 'finite-arrival-submitted', receiver_visible: false};
const failed = {...action, id: 'arrival-action-second', product_id: 'arrival-second', status: 'failed',
 receipt_id: 'finite-arrival-failed', reason: 'native_quote_provider_rejected'};
const uncertain = {...action, id: 'arrival-action-third', product_id: 'arrival-third', status: 'unknown',
 receipt_id: undefined, reason: 'native_quote_provider_outcome_unknown'};
const incomplete = {...action, id: 'arrival-action-unfinished', product_id: 'arrival-unfinished', status: 'not_sent',
 receipt_id: undefined, reason: 'plan_not_completed'};
const push = {status: 'mixed', reason: 'see_action_results', at: 200, transition_reason: 'confirmed_group_posts',
 purchase: {event_id: 'purchase-event', message_id: 'native-purchase-message', sender_id: 'native-buyer',
 text: '买家完整 <script>求购</script> 原文'},
 merchant_id: 'business-buyer', empty: {state: 'empty', reason: 'complete_group_post_check', decided_at: 100,
 demand_id: 'original-empty-demand', version: 2, condition_version: 3, quantity: 1},
 trigger: {event_id: 'arrival-trigger-event', message_id: 'arrival-trigger-message', product_id: 'trigger-product',
 merchant_id: 'trigger-merchant', text: '触发到货完整原帖 https://synthetic.invalid/trigger',
 short_link: 'https://synthetic.invalid/trigger'}, actions: [action, failed, uncertain, incomplete]};
const record = {event_id: 'purchase-event', message_id: 'purchase-message', merchant_id: 'business-buyer', state: 'empty',
 occurred_at: 50, reason: 'complete_group_post_check', matches: [], arrival_push: push};
const providerAction = {...action, id: 'provider-arrival-action', product_id: 'provider-product',
 contract: {source: 'named-arrival-provider', domain: 'provider', version: 'provider-v9'}};
const providerRecord = {...record, event_id: 'provider-purchase', message_id: 'provider-message',
 arrival_push: {...push, status: 'submitted', actions: [providerAction]}};
const waitingRecord = {...record, event_id: 'waiting-purchase', message_id: 'waiting-message',
 arrival_push: {...push, status: 'waiting', reason: 'silent_until_open_or_midnight', due_at: 1000, actions: []}};
const snapshot = {rules: ['purchase_lookup', 'purchase_followup'], routes: [{route, settings, settings_version: 7,
 global_reply_version: 4, reply_text: {matched: replyText}, activation: {purchase_followup: {enabled: true, activated_at: 40}},
 records: [record, providerRecord, waitingRecord], new_seller_records: []}]};
const calls = [];
const ctx = {ui: {}, state: {mode: 'connected'}, session: {role: 'admin'}, icon: () => '', badge: String, formatTime: String,
 escape: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
 render() {}, toast() {}, api: async (path, options) => {calls.push({path, options}); return structuredClone(snapshot);}};
const original = JSON.stringify(snapshot);
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const page = renderAdminPage('policies', ctx);
for (const expected of ['原求购 native-purchase-message', '买家完整 &lt;script&gt;求购&lt;/script&gt; 原文',
 '原无匹配：100', '原事实 v2 · 条件 v3 · 剩余 1', 'original-empty-demand',
 'arrival-trigger-event', 'arrival-trigger-message', 'trigger-product', 'trigger-merchant',
 '触发到货完整原帖 https://synthetic.invalid/trigger', '同条原生 @ 与引用',
 '求购 purchase-event · 买家 native-buyer', '商户 business-buyer · 原生成员 native-buyer · 入群代次 membership-current',
 'arrival-epoch-current', 'approved-arrival-identity', 'identity-v5', '名册 roster-v3', '权限 permission-v4',
 '用途 same_day_arrival', '合成同条原生 @ 与引用边界', 'synthetic-arrival-provider', 'arrival-v2',
 'SCRM 同条原生 @ 与引用边界 · 提供方合同', 'named-arrival-provider', 'provider-v9',
 'selected-seller-event', 'selected-seller-message', '作者 native-seller',
 '冻结商品完整 &lt;script&gt;原帖&lt;/script&gt; https://synthetic.invalid/selected', '本次实际到货正文',
 '全局默认 v4 · 分群 v7', '见各动作结果', '已提交 · 未核实送达', '提交失败', '待核实',
 'finite-arrival-submitted', 'finite-arrival-failed', '提供方调用中断，保留原动作待核实',
 'arrival-unfinished', '已冻结原目标，动作尚未完成；不补发或换帖', '静默待开工', '1000']) {
 assert.ok(page.includes(expected), `missing: ${expected}`);
}
assert.ok(!page.includes('<script>原帖</script>'));
assert.ok(!page.includes('<script>求购</script>'));
assert.ok(!page.includes('离线合成回执'));
assert.ok(!page.includes('用途 first_lookup_matched'));
assert.ok(!page.includes('data-action="admin-arrival-retry"'));
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
assert.equal(renderAdminPage('policies', ctx), page);
assert.equal(JSON.stringify(snapshot), original);
assert.deepEqual(calls.map(call => call.path), ['/api/workbench/wecom-group-rules', '/api/workbench/wecom-group-rules']);
assert.ok(calls.every(call => call.options === undefined));
"""
    result = subprocess.run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
        cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_normal_settings_page_keeps_arrival_contract_and_target_dependencies_independent():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage} from './middle_platform/web/workbench/admin.js';
const scenarios = [
 {name: 'none', purposes: [], expected: ['用途与提供方合同待核对。'], absent: ['已配置同日到货']},
 {name: 'matched-only', purposes: ['first_lookup_matched'], expected: ['已配置首查有匹配'], absent: ['已配置同日到货']},
 {name: 'arrival-only', purposes: ['same_day_arrival'], expected: ['已配置同日到货（同条原生 @ 与引用）独立用途。'],
  absent: ['已配置首查', '首查有匹配还需']},
 {name: 'matched-and-arrival', purposes: ['first_lookup_matched', 'same_day_arrival'],
  expected: ['首查有匹配（同条原生 @ 与引用）与同日到货（同条原生 @ 与引用）两个独立用途。'], absent: []},
 {name: 'all-four', purposes: ['first_lookup_empty', 'first_lookup_matched', 'new_seller', 'same_day_arrival'],
  expected: ['四个独立用途。', '首查无匹配', '首查有匹配', '新卖家', '同日到货（同条原生 @ 与引用）'], absent: []}
];
for (const scenario of scenarios) {
 const observed = scenario.purposes.map(purpose => ({route: {group_id: `R:observed-${purpose}`}, purposes: [purpose],
  contract: {domain: 'synthetic', source: `synthetic-${purpose}-provider`, version: 'observed-v3'}}));
 const automatic = {switch_on: true, groups: ['R:arrival'], dependencies: {
  same_day_arrival_contract: {deployment_configured: false, adapter_loaded: false},
  arrival_target_reader: {deployment_configured: true, adapter_loaded: false}},
  missing: ['same_day_arrival_contract', 'arrival_target_reader']};
 const ctx = {ui: {}, session: {role: 'admin'}, state: {mode: 'connected', readiness: {runtime: {mode: 'full',
  source: 'synthetic', modules: {arrivals: {switch_on: true, functions: {same_day_push: automatic}}},
  native_channel: {deployment_configured: true, adapter_loaded: true, purposes: scenario.purposes,
   observed_capabilities: observed}}}}, icon: () => '', badge: String, formatTime: String,
  escape: value => String(value).replaceAll('<', '&lt;'), api: () => {throw new Error('settings rendering must stay read-only');}};
 const before = JSON.stringify(ctx.state);
 const page = renderAdminPage('settings', ctx);
 for (const expected of [...scenario.expected, '同日到货组合的独立提供方合同',
  '同日到货当前完整成员及买家映射来源', '正式通道与收件端效果尚未独立验收。']) {
  assert.ok(page.includes(expected), `${scenario.name} missing: ${expected}`);
 }
 for (const absent of [...scenario.absent, 'same_day_arrival_contract', 'arrival_target_reader']) {
  assert.ok(!page.includes(absent), `${scenario.name} unexpected: ${absent}`);
 }
 if (scenario.purposes.includes('same_day_arrival')) {
  assert.ok(page.includes('同日到货还需独立用途许可、组合合同和当前买家成员证据。'));
  assert.ok(page.includes('R:observed-same_day_arrival · 同日到货（同条原生 @ 与引用）'));
  assert.ok(page.includes('synthetic-same_day_arrival-provider'));
 }
 assert.equal(JSON.stringify(ctx.state), before);
}
"""
    result = subprocess.run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
        cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def same_day_browser_worktree():
    selector = os.environ["ORCA_BROWSER_WORKTREE"]
    coordinator = Path(__file__).resolve().parents[2] / "workbench-connectivity-sol"
    if not selector.startswith("path:") or Path(selector[5:]).resolve() != coordinator.resolve():
        raise ValueError("same-day browser must use the approved coordinator worktree")
    return selector


def exercise_same_day_arrival_browser(case, directory, *, product_count, reply_mode, waits, mixed_receipts):
    selector = same_day_browser_worktree()
    if product_count not in (1, 2, 3) or reply_mode not in ("inherit", "override"):
        raise ValueError("same-day browser accepts one to three products and a normal reply mode")
    if not Path(case.settings.data_dir).resolve().is_relative_to(Path(directory).resolve()):
        raise ValueError("same-day browser requires its isolated test data directory")
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    label = f"{'waiting' if waits else 'open'}-{product_count}-{'partial' if mixed_receipts else 'submitted'}-{reply_mode}"
    artifacts = Path(os.environ.get("ORCA_SAME_DAY_EVIDENCE_DIR", Path(directory) / "browser-evidence")) / label
    artifacts.mkdir(parents=True, exist_ok=False)
    page, journal, receipt = None, [], {}
    server, thread, origin = None, None, None
    body = "到货后请核对这件本群商品的原帖和当前条件。"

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

    def verify(values, purchase):
        expression = "(() => { const row = [...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
        expression += json.dumps(purchase["event_id"]) + ")); if (!row) throw new Error('missing purchase row');"
        expression += "const text = row.innerText; for (const value of " + json.dumps(values, ensure_ascii=False)
        expression += ") if (!text.includes(value)) throw new Error('missing: ' + value); })()"
        browser("eval", "--expression", expression)

    def refresh(purchase):
        browser("click", "--element", '[data-action="admin-wecom-rules-read"]')
        browser("wait", "--text", purchase["message_id"])
        browser("eval", "--expression", "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
            + json.dumps(purchase["event_id"]) + ")).querySelectorAll('details').forEach(details => { details.open = true; })")

    def capture(name, purchase):
        browser("eval", "--expression", "[...document.querySelectorAll('.admin-wecom-rule-card tr')].find(row => row.innerText.includes("
            + json.dumps(purchase["event_id"]) + ")).scrollIntoView({block: 'center', behavior: 'instant'})")
        result = browser("screenshot")
        source_path = result.get("path") if isinstance(result, dict) else None
        assert source_path and Path(source_path).is_file(), result
        shutil.copyfile(source_path, artifacts / name)

    def reads():
        return copy.deepcopy((case.native.calls, case.middle_reads, case.mapping_reads, case.scrm_reads,
            case.reads, case.catalog_reads))

    try:
        if waits:
            case.clock.now = datetime(2026, 11, 14, 0, 20, tzinfo=timezone.utc).timestamp()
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
        fields = {"purchase_wait_minutes": "1", "followup_hours": "12",
            "work_start": "09:00" if waits else "00:00", "work_end": "21:00" if waits else "24:00"}
        for field, value in fields.items():
            browser("fill", "--element", f'.admin-wecom-rule-form [name="{field}"]', "--value", value)
        browser("select", "--element", '.admin-wecom-rule-form [name="reply_mode_matched"]', "--value", reply_mode)
        if reply_mode == "override":
            browser("fill", "--element", '.admin-wecom-rule-form [name="matched_text"]', "--value", body)
        browser("click", "--element", '[data-action="admin-wecom-rules-save"]')
        browser("wait", "--text", "群参数 v1")
        configured = case.rules()
        effective = configured["reply_text"]["matched"]
        assert configured["settings"]["purchase_wait_minutes"] == 1
        assert effective["mode"] == reply_mode
        assert effective["source"] == ("group_override" if reply_mode == "override" else "global_default")
        if reply_mode == "override":
            assert effective["text"] == body
        assert configured["activation"] == {} and case.native.calls == []
        for rule in ("purchase_lookup", "purchase_followup"):
            browser("click", "--element", f'[data-action="admin-wecom-rules-activate"][data-rule="{rule}"]')
            browser("wait", "--selector", f'[data-action="admin-wecom-rules-activate"][data-rule="{rule}"][data-enabled="false"]')
            case.clock.advance(1)
        purchase, raw = case.purchase()
        assert purchase["state"] == "waiting" and case.native.arrival_calls == []
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        empty = case.record(purchase)
        assert empty["state"] == "empty" and empty["reason"] == "complete_group_post_check", empty
        assert case.native.arrival_calls == []
        empty_calls = len(case.native.calls)
        assert empty_calls == (0 if waits else 1)
        refresh(purchase)
        verify(["已核实无匹配", "complete_group_post_check", purchase["message_id"]], purchase)
        capture("arrival-complete-empty.png", purchase)
        if mixed_receipts:
            case.native.outcomes = ["submitted", "failed", TimeoutError("synthetic arrival provider uncertainty")]
        products = [f"browser-arrival-{index}" for index in range(1, product_count + 1)]
        originals = case.offers(products)
        if waits:
            waiting = case.arrival_reply(purchase)
            assert waiting["status"] == "waiting" and case.native.arrival_calls == [], waiting
            assert waiting["due_at"] > case.clock()
            before_waiting_read = reads()
            refresh(purchase)
            verify(["静默待开工", "silent_until_open_or_midnight", "原求购 " + purchase["message_id"],
                raw["data"]["content"], "买家 " + purchase["sender_id"], "原无匹配：", originals[0][0]["message_id"],
                originals[0][1]["data"]["content"]], purchase)
            capture("arrival-silent-waiting.png", purchase)
            assert reads() == before_waiting_read and case.arrival_reply(purchase) == waiting
            receipt["waiting_due_at"] = waiting["due_at"]
            case.clock.now = waiting["due_at"]
            case.case.worker()
        current = case.record(purchase)
        push = current["arrival_push"]
        actions = push["actions"]
        expected_statuses = ["submitted", "failed", "unknown"] if mixed_receipts else ["submitted"] * product_count
        assert current["state"] == "empty" and len(actions) == product_count
        assert [action["status"] for action in actions] == expected_statuses
        assert len(case.native.arrival_calls) == product_count
        assert len(case.native.calls) - product_count == empty_calls
        for action, request, product_id, (original, original_raw) in zip(actions, case.native.arrival_calls,
                reversed(products), reversed(originals)):
            assert action["product_id"] == product_id
            assert request["purpose"] == request["decision"]["kind"] == "same_day_arrival"
            assert request["decision"]["purchase_event_id"] == purchase["event_id"]
            assert request["decision"]["arrival_event_id"] == originals[0][0]["event_id"]
            assert request["action"]["operation"] == "native_mention_and_quote"
            assert request["action"]["mention_member_ids"] == [purchase["sender_id"]]
            assert request["action"]["quote"]["event_id"] == original["event_id"]
            assert request["action"]["quote"]["text"] == original_raw["data"]["content"]
            assert action["quote"] == request["action"]["quote"] and action["contract"] == ARRIVAL_CONTRACT
            assert action["text"] == request["action"]["text"] and action["reply_text"] == effective
            assert action["receiver_visible"] is False
        before_read = reads()
        refresh(purchase)
        source_label = "分群覆盖 v1" if reply_mode == "override" else f"全局默认 v{effective['global_version']} · 分群 v1"
        expected_text = ["原求购 " + purchase["message_id"], raw["data"]["content"], "原无匹配：", "原事实 v",
            "触发原帖 " + originals[0][0]["message_id"],
            "同条原生 @ 与引用", "用途 same_day_arrival", ARRIVAL_CONTRACT["source"], ARRIVAL_CONTRACT["version"],
            f"求购 {purchase['event_id']} · 买家 {purchase['sender_id']}",
            f"商户 {purchase['merchant_id']} · 原生成员 {purchase['sender_id']} · 入群代次 membership:{purchase['sender_id']}",
            "名册 v1", "权限 v1", "business-identity v1", source_label, actions[0]["text"], "已提交 · 未核实送达"]
        for product_id, (original, original_raw) in zip(products, originals):
            expected_text.extend([product_id, original_raw["data"]["content"], original["message_id"], "作者 fixture-seller"])
        if mixed_receipts:
            expected_text.extend(["见各动作结果", "提交失败", "待核实"])
        verify(expected_text, purchase)
        capture("arrival-current-targets-and-receipts.png", purchase)
        refresh(purchase)
        assert reads() == before_read
        prior_push = copy.deepcopy(push)
        case.start()
        case.case.worker()
        browser("reload")
        browser("wait", "--selector", '[data-action="admin-wecom-rules-read"]')
        refresh(purchase)
        verify(expected_text, purchase)
        assert case.arrival_reply(purchase) == prior_push and len(case.native.arrival_calls) == product_count
        assert reads() == before_read
        assert case.source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
        capture("arrival-original-receipts-after-restart.png", purchase)
        receipt.update(browser_page_id=page, origin=origin, purchase_event_id=purchase["event_id"],
            purchase_message_id=raw["data"]["server_id"], trigger_event_id=originals[0][0]["event_id"],
            products=product_count, statuses=expected_statuses, native_arrival_calls=product_count,
            native_empty_calls=empty_calls, ordinary_sends=0, settings_version=1, reply_source=effective["source"],
            reply_text_version={"group": effective["group_version"], "global": effective["global_version"]},
            provider_domain="synthetic", receiver_visible=False, waiting_rechecked=waits,
            restart_get_only=True, read_only_refresh=True)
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
                    raise RuntimeError("same-day browser server did not stop")
        except BaseException as error:
            cleanup_errors.append(error)
        for name, value in {"log": journal, "receipt": receipt, "cleanup": {
            "closed": receipt.get("closed", False), "page_id": page, "origin": origin,
            "server_thread_alive": thread.is_alive() if thread is not None else False,
            "cleanup_errors": [type(error).__name__ for error in cleanup_errors]}}.items():
            try:
                (artifacts / f"arrival-browser-{name}.json").write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
            except BaseException as error:
                cleanup_errors.append(error)
        if cleanup_errors:
            raise BaseExceptionGroup("same-day browser cleanup failed",
                ([primary_error] if primary_error is not None else []) + cleanup_errors) from None


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_SAME_DAY_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
@pytest.mark.parametrize("product_count,reply_mode,waits,mixed_receipts", [
    (1, "inherit", True, False), (3, "override", False, True)],
    ids=["one-wait-inherit", "three-open-partial-override"])
def test_actual_connected_same_day_arrival_browser(wecom_workbench, tmp_path, product_count, reply_mode, waits, mixed_receipts):
    same_day_browser_worktree()
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        exercise_same_day_arrival_browser(case, tmp_path, product_count=product_count, reply_mode=reply_mode,
            waits=waits, mixed_receipts=mixed_receipts)
