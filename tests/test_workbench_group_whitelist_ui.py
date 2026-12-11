from pathlib import Path
from subprocess import run as run_command


def test_group_whitelist_uses_explicit_scoped_revisioned_confirmation():
    script = r"""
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
    const next = new Map(options.body.selections.map(({route, category, intake, outbound}) =>
      [routeKey(route), {category, intake, outbound}]));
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

assert.match(render(), /企微群白名单.*巡查员工名单/s);
assert.match(panel(), /尚未读取群白名单/);
assert.equal(calls.length, 0);
await read();
assert.equal(calls.length, 1);
assert.match(panel(), /当前运行模式：测试模式（只读）/);
assert.match(panel(), /&lt;测试名单&gt;.*绑定 binding-test.*在白名单内/s);
assert.match(panel(), /&lt;正式名单&gt;.*绑定 binding-production.*不参与/s);
assert.doesNotMatch(panel(), /R:unapproved-observation/);
assert.match(panel(), /外发默认关闭/);
assert.match(panel(), /不启用规则、不回放历史、不发送消息/);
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
  {route: testRoute, category: 'test', intake: true, outbound: false},
  {route: productionRoute, category: 'production', intake: true, outbound: false},
  {route: offRoute, category: 'off', intake: true, outbound: false},
]});
assert.match(panel(), /已核实群分组保存结果/);
assert.match(panel(), /当前运行模式：测试模式（只读）/);
assert.match(panel(), /&lt;正式名单&gt;[^]*?<td>正式群<\/td><td>不参与<\/td>/);

await toggle(productionRoute, 'outbound', true);
await confirm();
assert.match(modal.body, /开启群外发开关/);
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
  {route: productionRoute, name: '独立后端群', category: 'test', active: true, status: 'active', business_identity: 'requires_member_approval', member_count: 24, intake: true, outbound: false},
  {route: offRoute, name: '无后端群', category: 'test', active: false, status: 'handoff_unverified', business_identity: 'pending', member_count: 5, intake: true, outbound: false},
]});
await read();
assert.match(panel(), /企微群接入/);
assert.match(panel(), /已选 3 个群/);
assert.doesNotMatch(panel(), /<table /);
assert.match(panel(), /样本群.*R:test-group.*交接待核.*仅原群样本身份，非真实商户后端/s);
assert.match(panel(), /独立后端群.*已接管.*业务身份须逐人核准/s);
assert.match(panel(), /无后端群.*交接待核.*商户身份后端未就绪/s);
assert.match(panel(), /class="admin-group-picker" hidden/);
const pick = (route, checked) => action('admin-input', {type: 'checkbox', checked, dataset: {draft: 'group-whitelist', routeKey: routeKey(route)}});
await action('admin-group-whitelist-picker');
assert.doesNotMatch(panel(), /class="admin-group-picker" hidden/);
assert.match(panel(), /无后端群.*R:other-approved.*人数：5/s);
await pick(offRoute, false);
assert.match(panel(), /1 个路由的分组尚未保存/);
await confirm();
assert.match(modal.body, /无后端群/);
await modal.onSubmit();
assert.deepEqual(calls.at(-1).body.selections, [
  {route: testRoute, category: 'test', intake: true, outbound: false},
  {route: productionRoute, category: 'test', intake: true, outbound: false},
  {route: offRoute, category: 'off', intake: true, outbound: false},
]);
assert.match(panel(), /已选 2 个群/);

ctx.session = {...adminSession, mode: 'simulation'};
const beforeSimulation = calls.length;
assert.match(panel(), /本地演练不能配置正式接入范围/);
assert.doesNotMatch(panel(), /admin-group-whitelist-read|<select /);
await read();
await confirm();
assert.equal(calls.length, beforeSimulation);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
