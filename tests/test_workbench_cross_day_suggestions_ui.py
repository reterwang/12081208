"""Public rendered suggestions and existing rule/readiness controls."""

from pathlib import Path
from subprocess import run


def javascript(script):
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_suggestions_show_trigger_latest_verification_deadline_and_follow_history():
    javascript(r"""
import assert from 'node:assert/strict';
import {renderGroupArrivals, loadGroupArrivals, followGroupArrival} from './middle_platform/web/workbench/group-arrivals.js';
const endpoint = '/api/workbench/wecom-group-arrivals';
const record = {id: 'suggestion', state: 'pending', route: {group_id: 'R:sample'},
  purchase: {text: '<buy>', occurred_at: 1}, empty: {decided_at: 2},
  match: {text: '<original>', occurred_at: 3, message_id: 'native-original', product_id: 'phone'}, expires_at: 7201,
  current_purchase: {demand_id: 'demand', state: 'active', condition_version: 1, filters: {capacity: '256G'}, quantity: 2},
  deadline: {followup_hours: 2, settings_version: 4, purchase_occurred_at: 1, configured_expires_at: 7201, created_expires_at: 7201},
  eligibility: {state: 'pending', reasons: []},
  current_candidate: {event_id: 'server-original', text: '<original>', short_link: 'https://goods.invalid/phone',
    recommendation: {state: 'recommendable', product_id: 'phone', reasons: [],
      coverage: {source: 'synthetic-reader', observed_at: 10, claims_complete: true, orders_complete: true}},
    first_sale: {state: 'no_evidence'}, evidence_check: {source: 'synthetic-reader', observed_at: 10, read_at: 11, error: null},
    recheck_revision: 'revision'}};
const calls = [];
const ctx = {ui: {}, session: {role: 'operator'}, escape: value => String(value).replaceAll('<', '&lt;'),
  formatTime: String, badge: String, render() {}, api: async (path, options) => {
    calls.push([path, options]);
    if (options) Object.assign(record, {state: 'followed', followed_by: 'staff', followed_at: 12});
    return {suggestions: [record]};
  }};
await loadGroupArrivals(ctx);
let html = renderGroupArrivals(ctx);
for (const text of ['触发时命中原帖', '最近一次核实', 'synthetic-reader', '源观测时间', '我方读取时间',
    '订单历史覆盖：完整', '认领覆盖：完整', '2 小时', 'v4', '当前剩余量', '查看本群原帖并显式复核']) assert.ok(html.includes(text), text);
assert.match(html, /&lt;buy>/);
assert.match(html, /&lt;original>/);
assert.match(html, /href="#business\/group-product-posts"/);
assert.match(html, /data-action="group-arrivals-follow"/);
await loadGroupArrivals(ctx);
assert.deepEqual(calls, [[endpoint, undefined], [endpoint, undefined]]);
record.state = 'needs_review';
record.eligibility = {state: 'needs_review', reasons: ['reader_unavailable', 'orders_uncovered']};
record.current_candidate.recommendation = {state: 'unknown', reasons: ['reader_unavailable', 'orders_uncovered'], coverage: {}};
record.current_candidate.evidence_check = {read_at: 13, observed_at: 10, source: 'synthetic-reader', error: 'reader_unavailable'};
html = renderGroupArrivals(ctx);
assert.match(html, /证据来源不可用/);
assert.match(html, /待核实/);
assert.doesNotMatch(html, /data-action="group-arrivals-follow"/);
record.state = 'pending';
await followGroupArrival(ctx, 'suggestion');
assert.deepEqual(calls.slice(-2), [[`${endpoint}/suggestion/followed`, {method: 'POST', body: {}}], [endpoint, undefined]]);
record.eligibility = {state: 'expired', reasons: ['suggestion_expired']};
html = renderGroupArrivals(ctx);
assert.match(html, /staff/);
assert.match(html, /已人工跟进/);
assert.match(html, /已过期/);
assert.doesNotMatch(html, /data-action="group-arrivals-follow"/);
""")


def test_existing_rule_settings_and_arrival_runtime_explain_the_manual_boundary():
    javascript(r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'synthetic', account_id: 'account', binding_id: 'binding', group_id: 'R:sample'};
const settings = {purchase_wait_minutes: 5, followup_hours: 12, new_seller_gap_days: 3, new_seller_last_day: 14,
  work_start: '09:00', work_end: '21:00', matched_text: 'matched', empty_text: 'empty', new_seller_text: 'seller'};
const manual = {switch_on: true, groups: ['R:sample'], missing: [], dependencies: {
  product_evidence: {deployment_configured: false, adapter_loaded: true}}};
const automatic = {switch_on: false, groups: ['R:sample'], missing: ['native_mention_quote_channel'], dependencies: {
  native_mention_quote_channel: {deployment_configured: false, adapter_loaded: false}}};
const ctx = {ui: {}, session: {role: 'admin'}, state: {mode: 'connected', readiness: {runtime: {
  mode: 'full', modules: {arrivals: {switch_on: false, functions: {manual_suggestions: manual, same_day_push: automatic}}}}}},
  escape: String, icon: () => '', badge: String, formatTime: String, render() {}, toast() {},
  api: async () => ({rules: ['purchase_followup'], routes: [{route, settings, activation: {}, records: []}]})};
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const policy = renderAdminPage('policies', ctx);
assert.match(policy, /最新有效求购原消息/);
assert.match(policy, /默认 12 小时/);
assert.match(policy, /延长不会延寿/);
assert.doesNotMatch(policy, /同日到货推送与跨日跟进建议（离线）/);
const runtime = renderAdminPage('settings', ctx);
assert.match(runtime, /跨日人工建议/);
assert.match(runtime, /同日自动到货/);
assert.match(runtime, /不依赖发送开关、原生通道或自动工作窗口/);
assert.match(runtime, /沿用到货模块观测/);
assert.match(runtime, /同条 @ 与引用适配器/);
""")
