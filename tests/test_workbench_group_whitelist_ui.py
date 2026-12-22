from pathlib import Path
from subprocess import run as run_command


def run_whitelist_script(scenario):
    setup = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const path = '/api/workbench/wecom-group-whitelist';
const testRoute = {scope: 'scope', account_id: 'account-test', binding_id: 'binding-test', group_id: 'R:test-group'};
const productionRoute = {...testRoute, account_id: 'account-production', binding_id: 'binding-production', group_id: 'R:production-group'};
const offRoute = {...testRoute, group_id: 'R:other-approved'};
const unapproved = {...testRoute, group_id: 'R:unapproved-observation'};
const routeKey = ({scope, account_id, binding_id, group_id}) => JSON.stringify([scope, account_id, binding_id, group_id]);
const adminSession = {role: 'admin', mode: 'connected', authenticated: true};
let snapshot = {available: true, mode: 'test', version: 3, route_revision: 'trusted-routes-v1', routes: [
  {route: testRoute, name: '<测试名单>', category: 'test', active: true, intake: true, outbound: false},
  {route: productionRoute, name: '<正式名单>', category: 'off', active: false, intake: true, outbound: false},
  {route: offRoute, name: '另一候选群', category: 'off', active: false, intake: true, outbound: false},
]};
const calls = [];
let modal;
let readOverride;
let saveOverride;
const ctx = {session: adminSession, ui: {}, state: {directory: {groups: [{id: unapproved.group_id, name: unapproved.group_id}]}},
  icon: () => '', badge: String, formatTime: String, escape: (value) => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
  render() {}, openModal(value) { modal = value; }, closeModal() { modal = null; },
  async api(url, options) {
    assert.equal(url, path);
    calls.push(options);
    if (!options) return readOverride ? readOverride() : snapshot;
    assert.equal(options.method, 'PUT');
    if (saveOverride) return saveOverride(options.body);
    const next = new Map(options.body.selections.map(({route, ...switches}) => [routeKey(route), switches]));
    snapshot = {...snapshot, version: snapshot.version + 1, routes: snapshot.routes.map((entry) => {
      const draft = next.get(routeKey(entry.route));
      return {...entry, ...draft, active: draft.category === snapshot.mode};
    })};
    return snapshot;
  }};
const render = () => renderAdminPage('accounts', ctx);
const panel = () => render().split('class="card admin-policy-card admin-group-whitelist"')[1]?.split('</section>')[0] || '';
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
const read = () => action('admin-group-whitelist-read');
const confirm = () => action('admin-group-whitelist-confirm');
const select = (route, value) => action('admin-input', {dataset: {draft: 'group-whitelist', routeKey: routeKey(route)}, value});
const toggle = (route, name, checked) => action('admin-input', {type: 'checkbox', name, checked, dataset: {draft: 'group-whitelist', routeKey: routeKey(route)}});
"""
    result = run_command(["node", "--input-type=module", "-"], input=setup + scenario, encoding="utf-8",
                         capture_output=True, cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_group_whitelist_uses_explicit_scoped_revisioned_confirmation():
    run_whitelist_script(r"""
assert.match(render(), /企微群白名单.*巡查员工名单/s);
assert.match(panel(), /尚未读取群白名单/);
assert.equal(calls.length, 0);
await read();
assert.equal(calls.length, 1);
assert.match(panel(), /当前运行模式：测试模式（只读）/);
assert.match(panel(), /&lt;测试名单&gt;.*绑定 binding-test.*在白名单内/s);
assert.match(panel(), /&lt;正式名单&gt;.*绑定 binding-production.*不参与/s);
assert.doesNotMatch(panel(), /R:unapproved-observation/);
assert.match(panel(), /新群默认只收件/);
assert.match(panel(), /重新开启不补发历史消息/);
assert.match(panel(), /name="sale_announcement".*name="demand_reply"/s);
assert.match(panel(), /<details><summary>其他外发 · 关<\/summary>.*name="outbound"/s);
assert.equal((panel().match(/<select /g) || []).length, 3);
await select(unapproved, 'production');
await select(testRoute, 'unverified-category');
await confirm();
assert.equal(modal, undefined);

await select(productionRoute, 'production');
assert.match(panel(), /1 个路由的分组尚未保存/);
assert.match(panel(), /&lt;正式名单&gt;[^]*?不参与[^]*?value="production" selected/);
await confirm();
assert.equal(calls.length, 1);
assert.match(modal.body, /变更涉及正式群.*绑定 binding-production/s);
assert.match(modal.footer, /确认保存正式群变更/);
assert.doesNotMatch(modal.body, /binding-test|unapproved-observation/);
const oldConfirmation = modal;
await select(productionRoute, 'test');
await assert.rejects(oldConfirmation.onSubmit(), /分组或会话已变化/);
assert.equal(calls.length, 1);

await select(productionRoute, 'production');
await confirm();
await modal.onSubmit();
assert.deepEqual(calls[1].body, {expected_version: 3, route_revision: 'trusted-routes-v1', selections: [
  {route: testRoute, category: 'test', intake: true, outbound: false, sale_announcement: false, demand_reply: false},
  {route: productionRoute, category: 'production', intake: true, outbound: false, sale_announcement: false, demand_reply: false},
  {route: offRoute, category: 'off', intake: true, outbound: false, sale_announcement: false, demand_reply: false},
]});
assert.match(panel(), /已核实群分组保存结果/);
assert.match(panel(), /当前运行模式：测试模式（只读）/);
assert.match(panel(), /&lt;正式名单&gt;[^]*?<td>正式群<\/td><td>不参与<\/td>/);

await toggle(productionRoute, 'sale_announcement', true);
await confirm();
assert.match(modal.body, /开启成交播报或求购自动回复/);
ctx.closeModal();
await toggle(productionRoute, 'sale_announcement', false);
await toggle(productionRoute, 'outbound', true);
await confirm();
assert.match(modal.body, /允许其他外发/);
assert.doesNotMatch(modal.body, /开启成交播报或求购自动回复/);
ctx.closeModal();
await toggle(productionRoute, 'outbound', false);

await select(testRoute, 'off');
await read();
assert.match(modal.body, /丢弃尚未保存/);
ctx.closeModal();
assert.equal(calls.length, 2);
await confirm();
let failWrite;
saveOverride = () => new Promise((resolve, reject) => { failWrite = reject; });
const writingConfirmation = modal;
const writing = writingConfirmation.onSubmit();
await assert.rejects(writingConfirmation.onSubmit(), /白名单、分组或会话已变化/);
await read();
assert.equal(calls.length, 3);
failWrite(Object.assign(new Error('conflict'), {status: 409}));
await writing;
saveOverride = undefined;
assert.match(panel(), /本次未保存。请刷新/);
assert.match(panel(), /上次核实模式/);
await confirm();
assert.equal(modal, null);

snapshot = {...snapshot, mode: 'production', version: 8, route_revision: 'trusted-routes-v2',
  routes: snapshot.routes.map((entry) => ({...entry, active: entry.category === 'production'}))};
await read();
assert.match(panel(), /当前运行模式：正式模式（只读）/);
assert.match(panel(), /&lt;正式名单&gt;[^]*?<td>正式群<\/td><td>在白名单内<\/td>/);
await select(testRoute, 'off');
await confirm();
saveOverride = () => ({...snapshot, version: 9, routes: snapshot.routes.map((entry) => entry.route === testRoute
  ? {...entry, category: 'off', route: {...entry.route, binding_id: 'unverified-substitute'}} : entry)});
await modal.onSubmit();
assert.match(panel(), /未能核实保存结果/);
assert.doesNotMatch(panel(), /unverified-substitute/);
saveOverride = undefined;
await read();

await select(testRoute, 'off');
await confirm();
const priorSessionConfirmation = modal;
ctx.session = {role: 'operator', mode: 'connected', authenticated: true};
await assert.rejects(priorSessionConfirmation.onSubmit(), /会话已变化/);
ctx.closeModal();
await read();
assert.match(panel(), /正式模式（只读）/);
assert.doesNotMatch(panel(), /<select |admin-group-whitelist-confirm/);
await select(productionRoute, 'test');
await confirm();
assert.equal(modal, null);

ctx.session = adminSession;
globalThis.window = {matchMedia: () => ({matches: true})};
await read();
assert.match(panel(), /仅电脑端管理员可以修改/);
assert.doesNotMatch(panel(), /<select |admin-group-whitelist-confirm/);
delete globalThis.window;

readOverride = () => ({available: false, mode: null, version: 0, route_revision: null, routes: []});
await read();
assert.match(panel(), /不会从本地档案或入站记录补充群/);
assert.doesNotMatch(panel(), /R:test-group|R:production-group|R:unapproved-observation|<select /);
readOverride = () => ({...snapshot, routes: [snapshot.routes[0], {...snapshot.routes[1], route: {...productionRoute, group_id: testRoute.group_id}}]});
await read();
assert.match(panel(), /未能核实当前群白名单/);
assert.doesNotMatch(panel(), /<select /);

readOverride = () => ({...snapshot, native: true, mode: 'test', routes: [
  {route: testRoute, name: '样本群', category: 'test', active: false, status: 'handoff_unverified', business_identity: 'sample', member_count: 11, intake: true, outbound: false},
  {route: productionRoute, name: '独立后端群', category: 'production', active: true, status: 'active', business_identity: 'requires_member_approval', trade_group_id: 'business-id-2', member_count: 24, intake: true, outbound: false},
  {route: offRoute, name: '无后端群', category: 'test', active: false, status: 'handoff_unverified', business_identity: 'pending', member_count: 5, intake: true, outbound: false},
]});
await read();
assert.match(panel(), /企微群接入/);
assert.match(panel(), /已选 3 个群/);
assert.doesNotMatch(panel(), /<table /);
assert.match(panel(), /样本群.*R:test-group.*已授权，最近未核实交接.*仅原群样本身份，非真实商户后端/s);
assert.match(panel(), /独立后端群.*已接管.*业务身份须逐人核准/s);
assert.match(panel(), /企微群 ID：R:production-group.*贸易群 ID：business-id-2/s);
assert.match(panel(), /无后端群.*已授权，最近未核实交接.*商户身份后端未就绪/s);
assert.match(panel(), /class="admin-group-picker" hidden/);
const pick = (route, checked) => action('admin-input', {type: 'checkbox', checked, dataset: {draft: 'group-whitelist', routeKey: routeKey(route)}});
await action('admin-group-whitelist-picker');
assert.doesNotMatch(panel(), /class="admin-group-picker" hidden/);
assert.match(panel(), /无后端群.*R:other-approved.*人数：5/s);
await pick(offRoute, false);
assert.match(panel(), /1 个路由的分组尚未保存/);
await toggle(testRoute, 'demand_reply', true);
await toggle(productionRoute, 'sale_announcement', true);
await confirm();
assert.match(modal.body, /无后端群/);
assert.match(modal.body, /成交关 · 求购开/);
assert.match(modal.body, /成交开 · 求购关/);
await modal.onSubmit();
assert.deepEqual(calls.at(-1).body.selections, [
  {route: testRoute, category: 'test', intake: true, outbound: false, sale_announcement: false, demand_reply: true},
  {route: productionRoute, category: 'production', intake: true, outbound: false, sale_announcement: true, demand_reply: false},
  {route: offRoute, category: 'off', intake: true, outbound: false, sale_announcement: false, demand_reply: false},
]);
assert.match(panel(), /已选 2 个群/);

ctx.session = {...adminSession, mode: 'simulation'};
const beforeSimulation = calls.length;
assert.match(panel(), /本地演练不能配置正式接入范围/);
assert.doesNotMatch(panel(), /admin-group-whitelist-read|<select /);
await read();
await confirm();
assert.equal(calls.length, beforeSimulation);

ctx.session = adminSession;
const groups = [{group_id: 'R:first', trade_group_id: 'gid-1', name: '首群'},
  {group_id: 'R:next', trade_group_id: 'gid-2', name: '二群'}, {group_id: 'R:test', trade_group_id: null, name: '测试群'}];
let mismatch = false;
ctx.api = async url => {
  const selected = new URL(url, 'https://offline.invalid').searchParams.get('group_id');
  const rows = selected === 'R:next' ? [{id: 'product-2', seller_uid: 'seller', seller_group_id: mismatch ? 'gid-1' : 'gid-2',
    seller_group_name: '二群', price_fen: 100, title: '本群商品'}] : [];
  return {enabled: true, available: true, group_id: selected, groups, rows, total_rows: rows.length};
};
await action('admin-catalog-open');
assert.match(modal.body, /请选择要查看的群/);
assert.match(modal.body, /data-group-id="R:next"/);
assert.match(modal.body, /测试群 · 待核实/);
await action('admin-catalog-open', {dataset: {groupId: 'R:next'}});
assert.match(modal.subtitle, /二群 · gid-2/);
assert.match(modal.body, /本群商品/);
mismatch = true;
await action('admin-catalog-open', {dataset: {groupId: 'R:next'}});
assert.match(modal.body, /货盘与所选群不一致/);
assert.doesNotMatch(modal.body, /本群商品/);
""")


def test_group_whitelist_catalog_selector_saves_and_clears():
    run_whitelist_script(r"""
snapshot = {...snapshot, native: true, catalogs: [
  {id: 'g-qilin', name: '侠客联盟麒麟贸易群'}, {id: 'g-kunpeng', name: '侠客联盟鲲鹏贸易群'},
], routes: [{...snapshot.routes[0], name: '222测试群', demand_reply: true}, snapshot.routes[2]]};
const choose = (route, value) => action('admin-input', {name: 'catalog_group_id', value,
  dataset: {draft: 'group-whitelist', routeKey: routeKey(route)}});
await read();
await action('admin-group-whitelist-picker');
assert.match(panel(), /推荐货盘.*name="catalog_group_id".*value="" selected>自动匹配（按群名）/s);
assert.equal((panel().match(/name="catalog_group_id"/g) || []).length, 1);
await choose(offRoute, 'g-kunpeng');
await choose(unapproved, 'g-qilin');
await choose(testRoute, 'not-in-mirror');
await confirm();
assert.equal(modal, undefined);

await choose(testRoute, 'g-qilin');
assert.match(panel(), /货盘：侠客联盟麒麟贸易群/);
assert.match(panel(), /1 个路由的分组尚未保存/);
await confirm();
assert.match(modal.body, /222测试群.*货盘：自动匹配.*货盘：侠客联盟麒麟贸易群/s);
const stale = modal;
await choose(testRoute, 'g-kunpeng');
await assert.rejects(stale.onSubmit(), /分组或会话已变化/);
await choose(testRoute, 'g-qilin');
await confirm();
await modal.onSubmit();
assert.deepEqual(calls.at(-1).body.selections[0], {route: testRoute, category: 'test', intake: true, outbound: false,
  sale_announcement: false, demand_reply: true, catalog_group_id: 'g-qilin'});
assert.equal(calls.at(-1).body.selections[1].catalog_group_id, '');
await read();
assert.match(panel(), /value="g-qilin" selected>侠客联盟麒麟贸易群/);
assert.match(panel(), /未修改分组/);

snapshot = {...snapshot, catalogs: []};
await read();
assert.match(panel(), /value="g-qilin" selected>货盘不可用（g-qilin）/);
await choose(testRoute, '');
await confirm();
await modal.onSubmit();
assert.equal(calls.at(-1).body.selections[0].catalog_group_id, '');
assert.match(panel(), /已核实群分组保存结果/);
snapshot = {...snapshot, catalogs: [{id: 'g-kunpeng', name: '侠客联盟鲲鹏贸易群'}]};
ctx.session = {...adminSession, role: 'operator'};
await read();
assert.match(panel(), /name="catalog_group_id"[^>]* disabled>.*value="" selected>自动匹配/s);
await choose(testRoute, 'g-kunpeng');
await confirm();
assert.equal(modal, null);
""")


def test_alliance_catalog_checks_the_mapped_name_and_id_instead_of_the_chat_name():
    run_whitelist_script(r"""
const group = {group_id: testRoute.group_id, name: '222测试群', trade_group_id: 'g-qilin', trade_group_name: '麒麟贸易群'};
const item = {id: '100', seller_group_id: 'g-qilin', seller_group_name: '麒麟贸易群', title: '测试商品', price_fen: 100};
ctx.api = async () => ({enabled: true, available: true, group_id: group.group_id, groups: [group], rows: [item], total_rows: 1});
const view = () => action('admin-catalog-open', {dataset: {groupId: group.group_id}});
await view();
assert.match(modal.subtitle, /222测试群 · 货盘：麒麟贸易群 · g-qilin/);
assert.match(modal.body, /测试商品/);
item.seller_group_name = '222测试群';
await view();
assert.match(modal.body, /货盘与所选群不一致/);
assert.doesNotMatch(modal.body, /测试商品/);
""")
