"""Exercise the real policies renderer and action handlers against offline workbench responses."""

from pathlib import Path
from subprocess import run


def test_sale_announcement_policy_page_smoke():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'offline', account_id: 'receiver', binding_id: 'binding', group_id: 'R:fixture'};
const values = {tracking_hours: 24, freshness_minutes: 30, group_interval_minutes: 5, seller_interval_minutes: 30,
  hourly_limit: 6, daily_limit: 30, fast_minutes: 10};
const group = {route, name: '测试贸易群', enabled: false, version: 2, values: {...values}, work_start: '09:00',
  work_end: '21:00', outbound: false, modes: Object.fromEntries(Object.keys(values).map(name => [name,'inherit']))};
const other = {...group, route: {...route, group_id: 'R:second'}, name: '另一贸易群', enabled: true};
const snapshot = {global: {route: null, version: 4, values, modes: {}}, routes: [group, other], activation_version: 1};
const records = {
  posts: [{event_id: 'one', message_id: 'original-1', source_text: '整条商品原帖', occurred_at: 99,
    commodity_id: 'item-1', commodity_title: '15 Pro 256G', short_link: 'link-1', merchant_id: 'store-1', seller_uid: 'uid-1'},
    {event_id: 'two', message_id: 'original-2', text: '其他原帖', occurred_at: 88, reason: '未关联单品短链'},
    {event_id: 'three', message_id: 'original-3', text: '首次发帖', occurred_at: 90, reason: '', commodity_id: 'item-1',
      merchant_id: 'store-1', seller_uid: 'uid-1', commodity_title: '15 Pro 256G', short_link: 'link-3'},
    {event_id: 'four', message_id: 'original-4', text: '回执待核', occurred_at: 102, commodity_id: 'item-2',
      merchant_id: 'store-2', seller_uid: 'uid-2', commodity_title: '15 Pro 256G', short_link: 'link-4'}],
  records: [{event_id: 'one', order_id: 'paid-1', action_id: 'act-1', paid_at: 100, discovered_at: 101,
    elapsed_seconds: 10, status: 'submitted', order_status: 20, middle_ground_order_status: 0},
    {event_id: 'one', order_id: 'paid-2', status: 'rate_limited', reason: '卖家间隔'},
    {event_id: 'four', order_id: 'paid-3', action_id: 'act-2', status: 'unknown', order_status: 30, middle_ground_order_status: 9}],
  actions: [{action_id: 'act-1', types: ['fast', 'purchase'], text: '恭喜老板！想收同款可发求购。', message_id: 'original-1',
    order_ids: ['paid-1'], attempted_at: 102, submitted_at: 103, status: 'submitted', reason: 'offline_receipt_verified', seller_count: 1,
    delivery: 'unverified', receipt_id: 'channel-1'},
    {action_id: 'act-2', types: ['normal'], text: '恭喜老板！', message_id: 'original-4', order_ids: ['paid-3'],
      attempted_at: 106, submitted_at: null, status: 'unknown', reason: 'weiling_unknown', delivery: 'unverified'}],
  metrics: {post_count: 4, slot_count: 4, product_count: 2, confirmed_count: 3, eligible_count: 3, limited_count: 1,
    submitted_count: 1, daily: [{date: '2026-12-15', buyers: 2, purchases: 4, working_buyers: 1, working_purchases: 3,
      first_buyers: 1, sellers: 3, buyer_share: 0.25, after_30m: 2, sale_rate: null}]},
};
const calls = [];
const ctx = {ui: {}, state: {}, session: {role: 'admin', operator: 'admin'}, escape: String, icon: () => '',
  formatTime: String, badge: String, render() {}, toast() {}, api: async (path, options) => {
    calls.push([path, options]);
    if (path.endsWith('/preview')) return {number: 3, types: ['fast'], text: '秒出', quote: '单品原帖', ai: false,
      multi: {text: 'iPhone 15 Pro 256G 秒出', types: ['fast'], quote: '多品原帖', ai: false}};
    if (path.endsWith('/records')) return records;
    if (path.endsWith('/activation')) {
      group.enabled = options.body.enabled;
      snapshot.activation_version += 1;
    } else if (options?.method === 'PUT') {
      group.values = options.body.values;
      group.modes = options.body.modes;
      group.version += 1;
    }
    return snapshot;
  }};
const render = () => renderAdminPage('policies', ctx);
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
const input = (name, value) => action('admin-input', {name, value, dataset: {draft: 'sale'}});
const form = {closest: () => ({reportValidity: () => true})};
const selectGroup = () => input('sale_scope', JSON.stringify(Object.values(route)));
assert.match(render(), /读取成交播报/);
await action('admin-sale-read');
assert.equal(calls.at(-1)[0], '/api/workbench/sale-announcements');
assert.match(render(), /通用配置/);
assert.doesNotMatch(render(), /admin-sale-activate/);
await selectGroup();
assert.match(render(), /可同时启用多个群/);
assert.doesNotMatch(render(), /群外发关闭|请先停用/);
assert.match(render(), /09:00–21:00/);
assert.match(render(), /通用配置 v4 · 本群配置 v2/);
assert.match(render(), /本群覆盖/);
assert.match(render(), /name="fast_minutes" type="number" value="10" required disabled min="1" max="10"/);
const saleForm = () => render().split('<form class="admin-sale-form">')[1].split('</form>')[0];
assert.match(saleForm(), /“秒出”时间上限（1–10 分钟）/);
assert.doesNotMatch(saleForm(), /引导求购|引导补货|AI|提示词|prompt|_enabled|_every|每 N 条/);
await input('source_fast_minutes', 'override');
await input('fast_minutes', '8');
await action('admin-sale-preview', form);
const [path, options] = calls.at(-1);
assert.equal(path, '/api/workbench/sale-announcements/preview');
assert.equal(options.method, 'POST');
assert.deepEqual(options.body.values, {...values, fast_minutes: 8});
assert.equal(options.body.expected_version, 2);
assert.equal(options.body.expected_global_version, 4);
assert.match(saleForm(), /单品原帖<\/blockquote><p>秒出<\/p>/);
assert.match(saleForm(), /多品原帖<\/blockquote><p>iPhone 15 Pro 256G 秒出<\/p>/);
assert.doesNotMatch(saleForm(), /AI|引导求购|引导补货|恭喜老板/);
await action('admin-sale-save', form);
assert.equal(calls.at(-1)[1].method, 'PUT');
assert.equal(group.enabled, false);
assert.equal(group.modes.fast_minutes, 'override');
await input('source_fast_minutes', 'inherit');
assert.match(render(), /name="fast_minutes" type="number" value="10" required disabled/);
await action('admin-sale-save', form);
assert.equal(group.modes.fast_minutes, 'inherit');
await action('admin-sale-activate', {dataset: {enabled: 'true'}});
assert.deepEqual(calls.at(-1)[1].body, {route, enabled: true, expected_version: 1});
assert.match(render(), /停用成交播报/);
await action('admin-sale-records');
assert.equal(calls.at(-1)[0], '/api/workbench/sale-announcements/records');
assert.deepEqual(calls.at(-1)[1].body, {route});
const page = render();
records.actions[0].seller_counts = {'uid-1': 3, 'uid-2': 1};
assert.match(render(), /卖家当日播报 3 条/);
for (const text of ['每日主动求购', '2026-12-15 周二', '25.0%', '整条商品原帖', 'item-1', 'link-1', 'paid-1',
  '已提交', '回执 channel-1', '收件人可见待核实', '快速成交、引导求购', '恭喜老板', '卖家间隔', '限频跳过',
  '未关联单品短链', '已核实商户发言数', '已核实关联的商品去重', '本群已收录历史', '离线通道回执已核实',
  '状态码 20 · 对账码 0', '状态码 30 · 对账码 9', '发帖商户 store-1 · 卖家 UID uid-1', '企微回执待核实']) {
  assert.ok(page.includes(text), text);
}
assert.match(page, /尝试 [^<]*08:01:42<br>提交 [^<]*08:01:43/);
assert.match(page, /尝试 [^<]*08:01:46<br>提交 —/);
const repost = page.split('</tr>').find(row => row.includes('original-3'));
assert.match(repost, /同一商品的订单见原帖 original-1/);
assert.doesNotMatch(repost, /待核实|original-4|paid-1|original-1、original-1/);
records.posts[2].seller_uid = 'different-seller';
assert.doesNotMatch(render(), /同一商品的订单见原帖/);
records.posts[2].seller_uid = 'uid-1';
records.posts[2].reason = '查询覆盖不完整';
assert.match(render(), /查询覆盖不完整/);
assert.doesNotMatch(render(), /同一商品的订单见原帖/);
assert.doesNotMatch(page, /暂无订单|offline_receipt_verified/);
ctx.session = {role: 'operator', operator: 'operator'};
assert.doesNotMatch(render(), /整条商品原帖/);
await action('admin-sale-read');
await selectGroup();
assert.match(render(), /预览草稿/);
assert.doesNotMatch(render(), /admin-sale-save|admin-sale-activate/);
const before = calls.length;
await action('admin-sale-save', form);
await action('admin-sale-activate', {dataset: {enabled: 'false'}});
assert.equal(calls.length, before);
ctx.session = {role: 'reply_admin', operator: 'copy-only'};
assert.doesNotMatch(render(), /admin-sale-read/);
"""
    result = run(["node", "--input-type=module", "-"], cwd=Path(__file__).resolve().parents[1], input=script,
                 capture_output=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr
