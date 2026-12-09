"""Exercise patrol filters and receipt labels through the workbench UI offline."""
from pathlib import Path
import json
from subprocess import run as run_command
from tempfile import TemporaryFile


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
posting.group_id = '';
posting.runtime = {group_id: group, publication_reminders_effective: false, last_finished_at: later,
  blocked_by: ['test_group_remediation_transport_unavailable', 'native_mention_and_quote_provider_missing',
    'generic_patrol_sender_missing']};
const actions = [
  {action_key: 'blocked', state: 'blocked', outcome: {synthetic: true, definitely_not_sent: true,
    reason: 'native_capability_unverified'}},
  {action_key: 'submitted', state: 'submitted', outcome: {synthetic: true, receiver_visible: false}},
  {action_key: 'unknown', state: 'unknown', outcome: {synthetic: true, receiver_visible: false}},
].map(action => ({...action, group_id: group, kind: 'posting_reminder'}));

const element = {dataset: {}, innerHTML: ''};
const drawer = {innerHTML: '', replaceChildren() {}, querySelector: () => ({focus() {}})};
const nodes = {'#application': {setAttribute() {}}, '#drawer-root': drawer,
  '#modal': {addEventListener() {}, open: false}, '#page-content': element};
const handlers = {};
globalThis.document = {body: {style: {}}, querySelector: selector => nodes[selector], querySelectorAll: () => [],
  addEventListener(type, handler) { handlers[type] = handler; }};
globalThis.window = {scrollY: 0, scrollTo() {}, addEventListener() {}, matchMedia: () => ({matches: false})};
globalThis.location = {hash: '#records'};
const journal = [];
globalThis.fetch = async (path, options) => {
  assert.ok(path === '/api/session' || path === '/api/workbench/state' || path === '/api/matters/action/unknown');
  assert.equal(options.method, undefined);
  journal.push(path);
  const payload = path === '/api/matters/action/unknown' ? actions.find(action => action.action_key === 'unknown') :
    path === '/api/session' ? {authenticated: true, mode: 'connected', role: 'operator'} : {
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
assert.match(element.innerHTML, /巡检已启用，提醒受阻/);
assert.match(element.innerHTML, /最近一次巡检执行/);
assert.match(element.innerHTML, /商品帖的引用及单独 @/);
assert.match(element.innerHTML, /其他群规的通用提醒发送通道尚未接通/);
assert.doesNotMatch(element.innerHTML, /未配置群|test_group_remediation_transport_unavailable/);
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
posting.runtime = {...posting.runtime, publication_reminders_effective: true,
  blocked_by: ['generic_sender_missing']};
actions.find(action => action.action_key === 'unknown').outcome = {purpose: 'posting_publication_correction',
  remediation_status: 'partial', steps: {quote: {state: 'submitted'}, mention: {state: 'unknown'}}};
await apply('posting-date', '2026-11-14');
assert.match(element.innerHTML, /巡检及商品帖整改已启用/);
assert.match(element.innerHTML, /先引用原帖，确认提交后再单独 @ 原作者/);
assert.match(row('不明样本'), /整改部分完成.*不自动重发.*引用：已提交；单独 @：结果待核/s);
assert.match(row('待核样本'), /待核实/);
assert.doesNotMatch(details(), /接收方可见已核实/);
assert.deepEqual(journal, ['/api/session', '/api/workbench/state']);
const correction = actions.find(action => action.action_key === 'unknown');
correction.payload = {conversation_id: group, text: '备用引用正文<script>bad()</script>'};
const plan = {scenario: 'publication_link_missing', quote_enabled: true, mention_enabled: true,
  quote_text: correction.payload.text, mention_text: '本次实际艾特正文<商户>',
  variables: {'发布要求': {value: '@另一个人 {普通文字}', source: 'group_override'}},
  config_versions: {global: 3, group: 2}, sources: {quote_text: 'global_default', mention_text: 'group_override'}};
Object.assign(correction.outcome, {quoted_message_id: '840001', mention_member_ids: [sender], reply_plan: plan});
const open = {dataset: {action: 'matter', kind: 'action', id: 'unknown'}, matches: () => false,
  closest: selector => selector === '[data-action]' ? open : null};
await handlers.click({type: 'click', target: open, preventDefault() {}});
const receipt = () => drawer.innerHTML.split('<h2>通知发送详情</h2>')[1].split('</section>')[0];
assert.match(receipt(), /引用目标（原消息 ID）.*840001.*艾特对象（成员 ID）.*stable-sender-01/s);
assert.match(receipt(), /引用正文.*备用引用正文&lt;script&gt;bad\(\)&lt;\/script&gt;.*艾特正文.*本次实际艾特正文&lt;商户&gt;/s);
assert.match(receipt(), /全局 v3 \/ 本群 v2.*@ 正文来源：本群/s);
assert.match(receipt(), /冻结变量来源：发布要求：本群设置/);
plan.quote_enabled = false;
correction.outcome.steps.quote = {state: 'not_sent', reason: 'configured_disabled'};
await handlers.click({type: 'click', target: open, preventDefault() {}});
assert.match(receipt(), /引用：配置关闭.*引用目标（原消息 ID）.*配置关闭.*引用备用正文（配置关闭）/s);
assert.match(receipt(), /艾特正文.*本次实际艾特正文&lt;商户&gt;/s);
assert.doesNotMatch(receipt(), /拟发文案|<script>|<商户>/);
correction.state = 'blocked';
Object.assign(correction.outcome, {reason: 'reply_configuration_invalid', remediation_status: 'not_sent'});
Object.assign(plan, {valid: false, mention_text: '{商户名称}',
  errors: [{field: 'mention_text', reason: 'variable_missing', variable: '商户名称'}]});
await handlers.click({type: 'click', target: open, preventDefault() {}});
assert.match(receipt(), /本次整组未发送：艾特正文：变量缺值 商户名称。后台登记仍保留/);
assert.match(receipt(), /艾特模板（未生成最终正文）.*\{商户名称\}/s);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def assert_merged_posting_ui(snapshot, detail, *, unknown_quote, advertisement=False):
    script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const {snapshot, detail, unknownQuote, advertisement} = JSON.parse(readFileSync(0, 'utf8'));
const page = {dataset: {}, innerHTML: ''};
const drawer = {innerHTML: '', replaceChildren() {}, querySelector: () => ({focus() {}})};
const nodes = {'#application': {setAttribute() {}, querySelector() { throw new Error(this.innerHTML); }}, '#drawer-root': drawer,
  '#modal': {addEventListener() {}, open: false}, '#page-content': page};
const handlers = {};
globalThis.document = {body: {style: {}}, querySelector: selector => nodes[selector], querySelectorAll: () => [],
  addEventListener(type, handler) { handlers[type] = handler; }};
globalThis.window = {scrollY: 0, scrollTo() {}, addEventListener() {}, matchMedia: () => ({matches: false})};
globalThis.location = {hash: '#records'};
const calls = [];
const detailPath = `/api/matters/action/${encodeURIComponent(detail.action_key)}`;
globalThis.fetch = async (path, options) => {
  assert.equal(options.method, undefined);
  calls.push(path);
  const responses = {'/api/session': {authenticated: true, mode: 'connected', role: 'operator'},
    '/api/workbench/state': snapshot, [detailPath]: detail};
  assert.ok(Object.hasOwn(responses, path), path);
  return {ok: true, json: async () => responses[path]};
};
globalThis.setInterval = () => {};
await import('./middle_platform/web/workbench/app.js');
const click = async dataset => {
  const target = {dataset, matches: () => false, closest: selector => selector === '[data-action]' ? target : null};
  await handlers.click({type: 'click', target, preventDefault() {}});
};
await click({action: 'record-tab', tab: 'posting-compliance'});
assert.match(page.innerHTML, />1 次</);
assert.match(page.innerHTML, advertisement ? /独立广告或引流.*进返利群领优惠券/s : /未附合规的小程序商品链接；商品帖夹带无关引流.*领优惠券/s);
assert.match(page.innerHTML, /查看提醒回执/);
await click({action: 'matter', kind: 'action', id: detail.action_key});
if (advertisement) {
  const plan = detail.payload.reply_plan;
  assert.match(drawer.innerHTML, /全局 v\d+ \/ 本群 v\d+/);
  assert.match(drawer.innerHTML, plan.quote_enabled ? /引用目标（原消息 ID）.*870100.*引用 独立广告或引流/s : /引用：配置关闭/);
  assert.match(drawer.innerHTML, plan.mention_enabled ? /艾特对象（成员 ID）.*sender-original.*艾特 @纯文字 \{保留\}/s : /单独 @：配置关闭/);
  if (unknownQuote) assert.match(drawer.innerHTML, /引用：结果待核；单独 @：未发送/);
} else {
  assert.match(drawer.innerHTML, /合并顺序：未附合规的小程序商品链接.*全局 v1.*→ 商品帖夹带无关引流.*全局 v1/s);
  assert.match(drawer.innerHTML, /引用目标（原消息 ID）.*870099.*艾特对象（成员 ID）.*sender-original/s);
  assert.match(drawer.innerHTML, /链接 商品帖缺少合规链接\n引流 商品帖夹带无关引流/);
  assert.match(drawer.innerHTML, /补链 @纯文字 \{保留\}\n引流 @纯文字 \{保留\}/);
  assert.match(drawer.innerHTML, unknownQuote ? /引用：结果待核；单独 @：未发送/ : /引用：已提交；单独 @：已提交/);
}
assert.doesNotMatch(drawer.innerHTML, /接收方可见已核实|下次生效|仅后续生效/);
assert.deepEqual(calls, ['/api/session', '/api/workbench/state', detailPath]);
"""
    with TemporaryFile() as source, TemporaryFile() as diagnostics:
        source.write(json.dumps({"snapshot": snapshot, "detail": detail, "unknownQuote": unknown_quote,
                                 "advertisement": advertisement}).encode("utf-8"))
        source.seek(0)
        result = run_command(["node", "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[1],
                             stdin=source, stderr=diagnostics, timeout=15)
        diagnostics.seek(0)
        assert result.returncode == 0, diagnostics.read().decode("utf-8")
