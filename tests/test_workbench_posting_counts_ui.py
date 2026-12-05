"""Exercise patrol filters and receipt labels through the workbench UI offline."""
from pathlib import Path
from subprocess import run as run_command


def test_workbench_filters_patrol_counts_and_distinguishes_reminder_receipts():
    script = r"""
import assert from 'node:assert/strict';

const group = 'R:group-01';
const otherGroup = 'R:group-02';
const sender = 'stable-sender-01';
const otherSender = 'stable-sender-02';
const prior = Date.parse('2026-11-13T15:59:00Z') / 1000;
const later = Date.parse('2026-11-13T16:01:00Z') / 1000;
const finding = (excerpt, fields = {}) => ({event_id: excerpt, group_id: group, sender_id: sender,
  occurred_at: later, state: 'violation', reason: 'publication_link_missing', excerpt, ...fields});
const aggregate = (group_id, sender_id, date, count = 1) => ({group_id, sender_id, date, count});
const posting = {enabled: true, reminders_enabled: true, group_id: group, records: [
  finding('阻断样本', {action_key: 'blocked'}), finding('提交样本', {action_key: 'submitted'}),
  finding('不明样本', {action_key: 'unknown'}), finding('异群样本', {group_id: otherGroup}),
  finding('同名成员样本', {sender_id: otherSender}), finding('午夜前样本', {occurred_at: prior}),
  finding('待核样本', {state: 'review', reason: 'publication_link_unverified'}),
], violation_counts: [aggregate(group, sender, '2026-11-14', 3), aggregate(otherGroup, sender, '2026-11-14'),
  aggregate(group, otherSender, '2026-11-14'), aggregate(group, sender, '2026-11-13')]};
const actions = [
  {action_key: 'blocked', state: 'blocked', outcome: {synthetic: true, definitely_not_sent: true,
    reason: 'native_capability_unverified'}},
  {action_key: 'submitted', state: 'submitted', outcome: {synthetic: true, receiver_visible: false}},
  {action_key: 'unknown', state: 'unknown', outcome: {synthetic: true, receiver_visible: false}},
].map(action => ({...action, group_id: group, kind: 'posting_reminder'}));

const element = {dataset: {}, innerHTML: ''};
const nodes = {'#application': {setAttribute() {}}, '#drawer-root': {replaceChildren() {}},
  '#modal': {addEventListener() {}, open: false}, '#page-content': element};
const handlers = {};
globalThis.document = {body: {style: {}}, querySelector: selector => nodes[selector], querySelectorAll: () => [],
  addEventListener(type, handler) { handlers[type] = handler; }};
globalThis.window = {scrollY: 0, scrollTo() {}, addEventListener() {}, matchMedia: () => ({matches: false})};
globalThis.location = {hash: '#records'};
const journal = [];
globalThis.fetch = async (path, options) => {
  assert.ok(path === '/api/session' || path === '/api/workbench/state');
  assert.equal(options.method, undefined);
  journal.push(path);
  const payload = path === '/api/session' ? {authenticated: true, mode: 'connected', role: 'operator'} : {
    synthetic: false, now: later, actions, posting_compliance: posting, directory: {accounts: [],
      groups: [{id: group, name: '授权群甲'}, {id: otherGroup, name: '授权群乙'}],
      merchants: [{id: sender, name: '同名商户'}, {id: otherSender, name: '同名商户'}]},
  };
  return {ok: true, json: async () => payload};
};
const originalSetInterval = globalThis.setInterval;
globalThis.setInterval = () => {};
await import('./middle_platform/web/workbench/app.js');
globalThis.setInterval = originalSetInterval;

const launch = {dataset: {action: 'record-tab', tab: 'posting-compliance'}, matches: () => false,
  closest: selector => selector === '[data-action]' ? launch : null};
await handlers.click({type: 'click', target: launch, preventDefault() {}});
const apply = (field, value) => handlers.change({type: 'change', target: {tagName: 'SELECT', value,
  dataset: {action: 'filter', field}}});
const section = label => element.innerHTML.split(`aria-label="${label}"`)[1].split('</section>')[0];
const counts = () => section('确认违规次数');
const details = () => section('最近群规判定');
const row = excerpt => details().match(/<tr>.*?<\/tr>/gs).find(value => value.includes(excerpt));

assert.match(element.innerHTML, /id="filter-posting-group"/);
assert.match(element.innerHTML, /id="filter-posting-sender".*?<option value="stable-sender-01"/s);
assert.match(element.innerHTML, /<option value="stable-sender-02"/);
assert.match(element.innerHTML, /日期（北京时间）/);
assert.match(counts(), />6 次</);
await apply('posting-group', group);
assert.match(counts(), />5 次</);
assert.doesNotMatch(details(), /异群样本/);
await apply('posting-sender', sender);
assert.match(counts(), />4 次</);
assert.doesNotMatch(details(), /同名成员样本/);
await apply('posting-date', '2026-11-14');
assert.match(counts(), />3 次</);
assert.match(counts(), /授权群甲.*stable-sender-01.*2026-11-14/s);
assert.doesNotMatch(counts(), /2026-11-13|stable-sender-02|授权群乙/);
assert.doesNotMatch(details(), /午夜前样本/);
assert.match(row('阻断样本'), /确认未发.*原生引用加 @/s);
assert.match(row('提交样本'), /合成提交已记录.*不代表真实群里可见/s);
assert.match(row('不明样本'), /发送结果待核实.*不自动重发/s);
assert.match(row('待核样本'), /待核实/);
assert.doesNotMatch(details(), /接收方可见已核实/);
assert.deepEqual(journal, ['/api/session', '/api/workbench/state']);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_managed_patrol_records_show_route_controls_and_select_zero_record_groups():
    script = r"""
import assert from 'node:assert/strict';

const zero = 'R:zero-record';
const active = 'R:active';
const at = Date.parse('2026-11-13T16:01:00Z') / 1000;
const setting = (enabled, blocked_by = []) => ({enabled, saved_enabled: enabled, effective: enabled && !blocked_by.length,
  activation_id: enabled ? 'patrol-activation' : null, started_at: enabled ? at : null, operator: enabled ? 'admin' : null, blocked_by});
const route = (group_id, version, enabled) => ({route: {scope: 'scope', account_id: 'account', binding_id: 'binding', group_id},
  name: group_id === zero ? '<零记录授权群>' : '生效授权群', route_epoch: {id: 'epoch', started_at: at - 100}, version,
  patrol: setting(enabled), reminders: setting(false, ['patrol_native_correction_21_missing'])});
const posting = {managed: true, enabled: true, reminders_enabled: true, group_id: '',
  routes: [route(zero, 0, false), route(active, 7, true)],
  records: [{event_id: 'event', group_id: active, sender_id: 'stable-sender', occurred_at: at,
    state: 'violation', reason: 'publication_link_missing', excerpt: '另一群的记录'}],
  violation_counts: [{group_id: active, sender_id: 'stable-sender', date: '2026-11-14', count: 1}]};
const element = {dataset: {}, innerHTML: ''};
const nodes = {'#application': {setAttribute() {}}, '#drawer-root': {replaceChildren() {}},
  '#modal': {addEventListener() {}, open: false}, '#page-content': element};
const handlers = {};
globalThis.document = {body: {style: {}}, querySelector: selector => nodes[selector], querySelectorAll: () => [],
  addEventListener(type, handler) { handlers[type] = handler; }};
globalThis.window = {scrollY: 0, scrollTo() {}, addEventListener() {}, matchMedia: () => ({matches: false})};
globalThis.location = {hash: '#records'};
const calls = [];
globalThis.fetch = async (path, options) => {
  assert.ok(path === '/api/session' || path === '/api/workbench/state');
  assert.equal(options.method, undefined);
  calls.push(path);
  return {ok: true, json: async () => path === '/api/session' ? {authenticated: true, mode: 'connected', role: 'operator'} : {
    synthetic: false, now: at, posting_compliance: posting, directory: {accounts: [], groups: [], merchants: []}}};
};
const originalSetInterval = globalThis.setInterval;
globalThis.setInterval = () => {};
await import('./middle_platform/web/workbench/app.js');
globalThis.setInterval = originalSetInterval;
const launch = {dataset: {action: 'record-tab', tab: 'posting-compliance'}, matches: () => false,
  closest: selector => selector === '[data-action]' ? launch : null};
await handlers.click({type: 'click', target: launch, preventDefault() {}});
const section = label => element.innerHTML.split(`aria-label="${label}"`)[1].split('</section>')[0];

assert.match(element.innerHTML, /逐群巡检.*2 个授权群/s);
assert.doesNotMatch(element.innerHTML, /未配置群/);
assert.match(element.innerHTML, /<option value="R:zero-record"\s*>&lt;零记录授权群&gt;/);
assert.doesNotMatch(element.innerHTML, /<零记录授权群>/);
assert.match(section('逐群巡检状态'), /已保存关闭.*当前不生效/s);
assert.match(section('逐群巡检状态'), /已保存开启.*当前生效/s);
assert.match(section('逐群巡检状态'), /版本 7/);
assert.match(section('逐群巡检状态'), /account.*binding.*scope/s);
assert.match(section('逐群巡检状态'), /启用起点/);
assert.match(section('逐群巡检状态'), /原生整改提醒能力尚未就绪（21）/);
await handlers.change({type: 'change', target: {tagName: 'SELECT', value: zero,
  dataset: {action: 'filter', field: 'posting-group'}}});
assert.match(section('确认违规次数'), />0 次</);
assert.doesNotMatch(section('最近群规判定'), /另一群的记录/);
assert.match(section('逐群巡检状态'), /零记录授权群/);
assert.doesNotMatch(section('逐群巡检状态'), /生效授权群/);
assert.deepEqual(calls, ['/api/session', '/api/workbench/state']);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
