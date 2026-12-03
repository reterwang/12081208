from pathlib import Path
from subprocess import run as run_command


def test_patrol_roster_admin_ui_confirmation_and_stale_guards():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const path = '/api/workbench/wecom-patrol-members';
const route = {scope: 'scope', account_id: 'account', binding_id: 'binding', group_id: 'R:approved'};
const members = [
  {member_id: 'employee-id', nickname: '<同名>', confirmed: false, employee: false},
  {member_id: 'merchant-id', nickname: '<同名>', confirmed: false, employee: false},
];
let snapshot = {available: true, route, members, roster_revision: 'revision', version: 0, confirmed_at: null};
const calls = [];
let modal;
let delay;
const adminSession = {role: 'admin', operator: 'admin', authenticated: true};
const ctx = {ui: {}, state: {}, session: adminSession, icon: () => '', badge: String, formatTime: String,
  escape: (value) => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
  render() {}, openModal(value) { modal = value; }, closeModal() { modal = null; },
  api: async (url, options) => {
    assert.equal(url, path);
    calls.push(options);
    if (delay) return delay;
    if (!options) return snapshot;
    assert.equal(options.method, 'PUT');
    snapshot = {...snapshot, version: snapshot.version + 1, confirmed_at: 123,
      members: snapshot.members.map((member) => ({...member, confirmed: true, employee: options.body.employee_ids.includes(member.member_id)}))};
    return snapshot;
  }};
const render = () => renderAdminPage('accounts', ctx);
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
const read = () => action('admin-patrol-members-read');
const confirm = () => action('admin-patrol-members-confirm');
const select = (checked) => action('admin-input', {dataset: {draft: 'patrol-member'}, type: 'checkbox', value: 'employee-id', checked});

assert.match(render(), /巡查员工名单.*?<nav/s);
assert.equal(calls.length, 0);
await read();
assert.match(render(), /R:approved/);
assert.match(render(), /&lt;同名&gt;/);
assert.doesNotMatch(render(), /<同名>/);
assert.match(render(), /2 人待确认/);
await action('admin-input', {dataset: {draft: 'patrol-member-query'}, value: 'employee-id'});
assert.match(render(), /data-patrol-member-search="&lt;同名&gt; merchant-id" hidden/);
await select(true);
assert.match(render(), /已勾选 1 人为员工 · 尚未保存/);
await confirm();
assert.match(modal.body, /本次确认 1 名员工/);
await modal.onSubmit();
assert.deepEqual(calls[1].body, {route, roster_revision: 'revision', expected_version: 0, employee_ids: ['employee-id']});
assert.match(render(), /已确认员工/);

await select(false);
await confirm();
assert.match(modal.body, /本次明确确认没有员工/);
assert.match(modal.footer, /确认无员工/);
let release;
delay = new Promise((resolve, reject) => { release = reject; });
const openConfirmation = modal;
const pending = openConfirmation.onSubmit();
await assert.rejects(openConfirmation.onSubmit(), /已变化/);
assert.deepEqual(calls[2].body, {route, roster_revision: 'revision', expected_version: 1, employee_ids: []});
release(Object.assign(new Error('conflict'), {status: 409}));
await pending;
delay = null;
assert.match(render(), /本次未保存，请刷新/);
assert.match(render(), /已勾选 0 人为员工 · 尚未保存/);
await confirm();
assert.equal(modal, null);
await read();
assert.match(modal.body, /会丢弃当前尚未保存的勾选/);
await modal.onSubmit();
assert.match(render(), /已勾选 1 人为员工/);

await select(false);
await confirm();
const previousSessionConfirmation = modal;
ctx.session = {...adminSession};
assert.match(render(), /尚未读取当前群成员/);
await assert.rejects(previousSessionConfirmation.onSubmit(), /会话已变化/);

ctx.session = {role: 'operator', operator: 'operator', authenticated: true};
await read();
assert.match(render(), /value="employee-id"[^>]+ checked disabled/);
assert.doesNotMatch(render(), /data-action="admin-patrol-members-confirm"/);

ctx.session = adminSession;
globalThis.window = {matchMedia: () => ({matches: true})};
await read();
assert.doesNotMatch(render(), /data-action="admin-patrol-members-confirm"/);
delete globalThis.window;

let finishRead;
delay = new Promise((resolve) => { finishRead = resolve; });
const beforeRead = calls.length;
const reading = read();
await read();
assert.equal(calls.length, beforeRead + 1);
ctx.session = {...adminSession};
assert.match(render(), /尚未读取当前群成员/);
finishRead(snapshot);
await reading;
delay = null;
assert.match(render(), /尚未读取当前群成员/);
snapshot = {...snapshot, available: false, members: [], roster_revision: null};
await read();
assert.match(render(), /当前企微群成员名单不可用/);
assert.doesNotMatch(render(), /已核实当前群没有成员/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_managed_roster_requires_an_explicit_authorized_group_read():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const path = '/api/workbench/wecom-patrol-members';
const first = {scope: 'scope', account_id: 'account', binding_id: 'binding', group_id: 'R:test/group+one&'};
const other = {...first, binding_id: 'binding-two', group_id: 'R:other-active'};
const unapproved = {...first, group_id: 'R:other-observed'};
let choices = [{route: first, name: '<测试群一>'}, {route: other, name: '测试群二'}];
const adminSession = {role: 'admin', mode: 'connected', authenticated: true};
const calls = [];
let modal;
let respond;
const snapshot = (route, memberName, revision) => ({available: true, route, routes: choices, members: [
  {member_id: 'shared-member', nickname: memberName, confirmed: false, employee: false},
], roster_revision: revision, version: 0, confirmed_at: null});
const initial = () => ({available: false, route: null, routes: choices, members: [], roster_revision: null, version: 0, confirmed_at: null});
const ctx = {session: adminSession, ui: {}, state: {directory: {groups: [{id: unapproved.group_id, name: unapproved.group_id}]}},
  icon: () => '', badge: String, formatTime: String, escape: (value) => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
  render() {}, openModal(value) { modal = value; }, closeModal() { modal = null; },
  async api(url, options) {
    calls.push({url, options});
    if (respond) return respond(url, options);
    const parsed = new URL(url, 'https://workbench.invalid');
    const groupId = parsed.searchParams.get('group_id');
    assert.equal(parsed.pathname, path);
    if (options?.method === 'PUT') {
      assert.equal(groupId, null);
      const saved = snapshot(other, '乙群成员', 'revision-two');
      return {...saved, version: 1, confirmed_at: 123, members: saved.members.map((entry) => ({...entry, confirmed: true, employee: true}))};
    }
    if (!groupId) return initial();
    if (groupId === first.group_id) return snapshot(first, '甲群成员', 'revision-one');
    assert.equal(groupId, other.group_id);
    return snapshot(other, '乙群成员', 'revision-two');
  }};
const panel = () => renderAdminPage('accounts', ctx).split('class="card admin-policy-card admin-patrol-card"')[1].split('</section>')[0];
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
const read = () => action('admin-patrol-members-read');
const readGroups = () => action('admin-patrol-members-groups');
const confirm = () => action('admin-patrol-members-confirm');
const choose = (route) => action('admin-input', {dataset: {draft: 'patrol-group'}, value: route.group_id});
const markEmployee = () => action('admin-input', {dataset: {draft: 'patrol-member'}, type: 'checkbox', value: 'shared-member', checked: true});

assert.match(panel(), /尚未读取当前群成员/);
assert.equal(calls.length, 0);
await read();
assert.deepEqual(calls[0], {url: path, options: undefined});
assert.match(panel(), /请选择当前模式下的群/);
assert.match(panel(), /&lt;测试群一&gt;.*R:test\/group\+one&amp;/s);
assert.doesNotMatch(panel(), /R:other-observed|admin-patrol-members-confirm|群成员名单不可用/);
await choose(unapproved);
await read();
assert.equal(calls.length, 1);
await choose(first);
assert.match(panel(), /尚未读取所选群成员/);
assert.equal(calls.length, 1);
let resolveRead;
respond = () => new Promise((resolve) => { resolveRead = resolve; });
const reading = read();
await choose(other);
await read();
assert.equal(calls.length, 2);
assert.equal(calls[1].url, `${path}?group_id=R%3Atest%2Fgroup%2Bone%26`);
resolveRead(snapshot(first, '甲群成员', 'revision-one'));
await reading;
respond = undefined;
assert.match(panel(), /甲群成员/);
assert.doesNotMatch(panel(), /乙群成员/);

await markEmployee();
await confirm();
const firstConfirmation = modal;
await choose(other);
assert.match(modal.body, /切换会丢弃当前尚未保存的员工勾选/);
assert.match(panel(), /甲群成员/);
await modal.onSubmit();
assert.doesNotMatch(panel(), /甲群成员|乙群成员|admin-patrol-members-confirm/);
await assert.rejects(firstConfirmation.onSubmit(), /已变化/);
assert.equal(calls.length, 2);
await read();
assert.match(panel(), /乙群成员/);
assert.doesNotMatch(panel(), /甲群成员|已勾选 1 人/);
await markEmployee();
await confirm();
assert.match(modal.body, /R:other-active.*绑定 binding-two/s);
await modal.onSubmit();
assert.deepEqual(calls.at(-1), {url: path, options: {method: 'PUT', body: {route: other, roster_revision: 'revision-two', expected_version: 0, employee_ids: ['shared-member']}}});
assert.match(panel(), /已确认员工/);

await readGroups();
assert.deepEqual(calls.at(-1), {url: path, options: undefined});
assert.match(panel(), /尚未读取所选群成员/);
assert.doesNotMatch(panel(), /乙群成员/);
respond = () => snapshot(first, '错误路由成员', 'wrong-revision');
await read();
assert.match(panel(), /未能读取当前企微群成员名单/);
assert.doesNotMatch(panel(), /错误路由成员|admin-patrol-members-confirm/);
choices = [{route: first, name: '<测试群一>'}];
respond = () => snapshot(other, '已退出授权范围', 'revision-two');
await read();
assert.match(panel(), /所选群已不在当前巡查范围/);
assert.doesNotMatch(panel(), /R:other-active|已退出授权范围/);
respond = undefined;

ctx.session = {role: 'operator', mode: 'connected', authenticated: true};
await read();
await choose(first);
await read();
assert.match(panel(), /甲群成员/);
assert.match(panel(), /仅电脑端管理员可以确认名单/);
assert.doesNotMatch(panel(), /admin-patrol-members-confirm/);
choices = [];
await readGroups();
assert.match(panel(), /当前模式没有可巡查的白名单群/);
assert.doesNotMatch(panel(), /<select |甲群成员/);
const beforeEmptyRead = calls.length;
await read();
assert.equal(calls.length, beforeEmptyRead);

choices = [{route: first, name: '测试群一'}, {route: {...first, binding_id: 'ambiguous'}, name: '冲突群'}];
await readGroups();
assert.match(panel(), /未能读取当前企微群成员名单/);
assert.doesNotMatch(panel(), /<select |冲突群/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
