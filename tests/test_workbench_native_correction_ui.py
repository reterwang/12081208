"""Exercise the fixed correction preview and finite receipt in normal workbench views."""

from pathlib import Path
from subprocess import run as run_command


def run_node(script):
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_independent_correction_preview_and_runtime_dependencies_are_read_only():
    run_node(r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'scope', account_id: 'account', binding_id: 'binding', group_id: 'R:group'};
const setting = enabled => ({enabled, saved_enabled: enabled, effective: enabled, blocked_by: [],
 activation_id: enabled ? 'activation' : null, started_at: enabled ? 123 : null, operator: enabled ? 'admin' : null});
const row = {route, name: '授权群', version: 3, route_epoch: {id: 'epoch', started_at: 100},
 patrol: setting(true), reminders: setting(false)};
const calls = [];
let modal;
const ctx = {ui: {}, session: {role: 'admin', authenticated: true, mode: 'connected'},
 state: {synthetic: false, readiness: {runtime: {mode: 'full', modules: {patrol: {switch_on: true,
  reminders: {switch_on: false, groups: [], missing: ['posting_publication_correction_contract'], dependencies: {
   posting_correction_target_reader: {adapter_loaded: true},
   posting_publication_correction_contract: {deployment_configured: true, adapter_loaded: true, contract_verified: false}}}}},
  native_channel: {deployment_configured: true, adapter_loaded: true, purposes: ['posting_publication_correction'],
   observed_capabilities: [{route, purposes: ['posting_publication_correction'],
    contract: {domain: 'synthetic', source: 'correction-fixture', version: 'v1'}}]}}}},
 icon: () => '', badge: String, formatTime: String, render() {},
 escape: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
 openModal(value) {modal = value;}, closeModal() {modal = null;},
 async api(path, options) {calls.push({path, options});
  assert.equal(path, '/api/workbench/wecom-patrol-controls');
  if (!options) return {managed: true, routes: [row], reminder_text: '老板，这条商品帖不满足我们的要求，请重新发送。'};
  assert.equal(options.method, 'PUT');
  Object.assign(row, {version: 4, reminders: setting(true)});
  return row;
 }};
await handleAdminAction('admin-patrol-controls-read', {dataset: {}}, ctx);
await handleAdminAction('admin-input', {dataset: {draft: 'patrol-controls-group'},
 value: JSON.stringify(['scope', 'account_id', 'binding_id', 'group_id'].map(key => route[key]))}, ctx);
const panel = () => renderAdminPage('accounts', ctx).split('class="card admin-policy-card admin-patrol-controls"')[1].split('</section>')[0];
assert.match(panel(), /老板，这条商品帖不满足我们的要求，请重新发送。/);
assert.match(panel(), /当前核实 1 个授权群/);
assert.match(panel(), /同一条消息中引用商品帖并原生 @ 作者/);
assert.match(panel(), /保存或启用不会发送，也不补发旧帖/);
assert.doesNotMatch(panel(), /<textarea|contenteditable/);
assert.equal(calls.length, 1);
await handleAdminAction('admin-patrol-controls-toggle', {dataset: {target: 'reminders'}}, ctx);
assert.match(modal.body, /仅对后续符合条件/);
await modal.onSubmit();
assert.equal(calls.length, 2);
assert.deepEqual(calls[1].options.body, {route, expected_version: 3, route_epoch: 'epoch', target: 'reminders', enabled: true});
assert.equal(row.patrol.enabled, true);
const before = JSON.stringify(ctx.state);
const runtime = renderAdminPage('settings', ctx);
assert.match(runtime, /商品帖原生整改提醒/);
assert.match(runtime, /整改当前原作者与可 @ 技术来源/);
assert.match(runtime, /整改独立组合及受理合同/);
assert.match(runtime, /商品帖整改（同条原生 @ 与引用）/);
assert.match(runtime, /合成合同.*correction-fixture/s);
assert.match(runtime, /正式通道与收件端效果尚未独立验收/);
assert.equal(JSON.stringify(ctx.state), before);
assert.equal(calls.length, 2);
""")


def test_correction_receipt_shows_actual_source_route_keys_and_original_without_claiming_delivery():
    run_node(r"""
import assert from 'node:assert/strict';
const fixed = '老板，这条商品帖不满足我们的要求，请重新发送。';
const route = {scope: 'correction-scope', account_id: 'correction-account', binding_id: 'correction-binding', group_id: 'R:correction'};
const quote = {event_id: 'original-event', message_id: 'original-message', sender_id: '<original-author>', text: '<原帖>出售手机'};
const action = {kind: 'posting_reminder', action_key: 'posting-reminder:original-event', state: 'submitted', group_id: route.group_id,
 updated_at: 100, payload: {conversation_id: route.group_id, text: fixed}, outcome: {purpose: 'posting_publication_correction',
 native_action_key: 'a'.repeat(64), operation: 'native_mention_and_quote', mention_member_ids: [quote.sender_id],
 text: fixed, quote, route, receipt_id: 'finite-receipt', contract: {domain: 'synthetic', source: '<provider>', version: 'v1'}, synthetic: true}};
const content = {dataset: {}, innerHTML: ''};
const drawer = {innerHTML: '', replaceChildren() {}, querySelector: () => ({focus() {}})};
const nodes = {'#application': {setAttribute() {}}, '#drawer-root': drawer,
 '#modal': {addEventListener() {}, open: false}, '#page-content': content};
const handlers = {};
globalThis.document = {body: {style: {}}, querySelector: selector => nodes[selector], querySelectorAll: () => [],
 addEventListener(type, handler) {handlers[type] = handler;}};
globalThis.window = {scrollY: 0, scrollTo() {}, addEventListener() {}, matchMedia: () => ({matches: false})};
globalThis.location = {hash: '#records'};
const calls = [];
globalThis.fetch = async (path, options) => {
 assert.equal(options.method, undefined);
 calls.push(path);
 const payload = path === '/api/session' ? {authenticated: true, mode: 'connected', role: 'operator'} :
  path === '/api/workbench/state' ? {synthetic: false, actions: [action], directory: {accounts: [], groups: [], merchants: []}} : action;
 return {ok: true, json: async () => payload};
};
const interval = globalThis.setInterval;
globalThis.setInterval = () => {};
await import('./middle_platform/web/workbench/app.js');
globalThis.setInterval = interval;
const launch = {dataset: {action: 'matter', kind: 'action', id: action.action_key}, matches: () => false,
 closest: selector => selector === '[data-action]' ? launch : null};
const open = () => handlers.click({type: 'click', target: launch, preventDefault() {}});
await open();
const receipt = () => drawer.innerHTML.split('aria-label="商品帖原生整改回执"')[1].split('</section>')[0];
assert.match(drawer.innerHTML, /合成提交已记录/);
for (const value of [fixed, '已提交正文', '同条原生 @ 与引用', 'posting-reminder:original-event', 'a'.repeat(64),
 'original-event', 'original-message', '&lt;original-author&gt;', '&lt;原帖&gt;出售手机', '&lt;provider&gt;',
 ...Object.values(route), 'finite-receipt', '合成合同', '不自动重发']) assert.ok(receipt().includes(value), value);
assert.doesNotMatch(receipt(), /<original-author>|<原帖>|<provider>/);
assert.doesNotMatch(drawer.innerHTML, /接收方可见已核实/);
action.outcome.synthetic = false;
action.outcome.contract.domain = 'provider_verified';
await open();
assert.match(drawer.innerHTML, /已提交、送达未核实/);
assert.match(receipt(), /提供方合同/);
assert.doesNotMatch(receipt(), /合成合同/);
action.state = 'unknown';
await open();
assert.match(drawer.innerHTML, /发送结果待核实/);
assert.match(receipt(), /固定整改正文/);
assert.doesNotMatch(receipt(), /已提交正文/);
assert.equal(calls.length, 5);
""")
