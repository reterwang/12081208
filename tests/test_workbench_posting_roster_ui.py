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


def test_managed_patrol_controls_use_full_routes_and_allow_shutdown_without_roster():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const path = '/api/workbench/wecom-patrol-controls';
const first = {scope: 'scope', account_id: 'account', binding_id: 'binding', group_id: 'R:shared'};
const second = {...first, binding_id: 'another-binding'};
const key = route => JSON.stringify(['scope', 'account_id', 'binding_id', 'group_id'].map(field => route[field]));
const reminderText = '老板，这条商品帖不满足我们的要求，请重新发送。';
const setting = (enabled, blocked_by = []) => ({enabled, saved_enabled: enabled, effective: enabled && !blocked_by.length,
  activation_id: enabled ? 'activation' : null, started_at: enabled ? 123 : null, operator: enabled ? 'admin' : null, blocked_by});
const view = (route, version, enabled, blockers = []) => ({route, name: '<授权群>', route_epoch: {id: `epoch-${route.binding_id}`, started_at: 100},
  version, patrol: setting(enabled, blockers), reminders: setting(false, ['patrol_native_correction_21_missing'])});
let snapshot = {managed: true, routes: [view(first, 3, true, ['patrol_roster_unavailable']), view(second, 0, false)], reminder_text: reminderText};
const calls = [];
let modal;
const adminSession = {role: 'admin', operator: 'admin', authenticated: true, mode: 'connected'};
const ctx = {ui: {}, state: {synthetic: false}, session: adminSession, icon: () => '', badge: String, formatTime: String,
  escape: value => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
  render() {}, openModal(value) { modal = value; }, closeModal() { modal = null; },
  async api(url, options) {
    assert.equal(url, path, 'controls must not depend on a roster read');
    calls.push({url, options});
    if (!options) return snapshot;
    const body = options.body;
    assert.equal(options.method, 'PUT');
    const current = snapshot.routes.find(entry => key(entry.route) === key(body.route));
    const result = {...current, version: current.version + 1, [body.target]: setting(body.enabled, current[body.target].blocked_by)};
    if (body.target === 'patrol' && !body.enabled) result.reminders = setting(false, ['patrol_native_correction_21_missing']);
    snapshot = {...snapshot, routes: snapshot.routes.map(entry => entry === current ? result : entry)};
    return result;
  }};
const render = () => renderAdminPage('accounts', ctx);
const panel = () => render().split('class="card admin-policy-card admin-patrol-controls"')[1].split('</section>')[0];
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
const read = () => action('admin-patrol-controls-read');
const choose = route => action('admin-input', {dataset: {draft: 'patrol-controls-group'}, value: key(route)});
const toggle = target => action('admin-patrol-controls-toggle', {dataset: {target}});

assert.match(render(), /逐群巡检与整改提醒/);
assert.equal(calls.length, 0);
await read();
assert.match(panel(), /&lt;授权群&gt;/);
assert.match(panel(), /another-binding/);
assert.doesNotMatch(panel(), /data-action="admin-patrol-controls-toggle"/);
await choose(first);
assert.match(panel(), /已保存开启.*当前不生效/s);
assert.match(panel(), /当前群成员名单不可用/);
assert.match(panel(), /版本 3/);
assert.match(panel(), /123/);
assert.match(panel(), /原生整改提醒能力尚未就绪（21）/);
assert.match(panel(), /老板，这条商品帖不满足我们的要求，请重新发送。/);
assert.doesNotMatch(panel(), /<textarea|contenteditable/);
const shutdown = panel().match(/<button[^>]+data-action="admin-patrol-controls-toggle"[^>]+data-target="patrol"[^>]*>/)[0];
assert.doesNotMatch(shutdown, / disabled/);
await toggle('reminders');
assert.equal(modal, undefined);
assert.equal(calls.length, 1);
await toggle('patrol');
assert.match(modal.body, /关闭巡检将同时关闭整改提醒/);
await modal.onSubmit();
assert.deepEqual(calls.at(-1), {url: path, options: {method: 'PUT', body: {route: first, expected_version: 3,
  route_epoch: 'epoch-binding', target: 'patrol', enabled: false}}});
assert.match(panel(), /版本 4/);
assert.match(panel(), /已保存关闭/);
await toggle('patrol');
assert.equal(modal, null);
assert.equal(calls.length, 2, 'unavailable roster blocks enabling only');

await choose(second);
await toggle('patrol');
assert.match(modal.body, /another-binding/);
await modal.onSubmit();
assert.deepEqual(calls.at(-1).options.body, {route: second, expected_version: 0,
  route_epoch: 'epoch-another-binding', target: 'patrol', enabled: true});
assert.match(panel(), /已保存开启.*当前生效/s);
assert.equal(snapshot.routes[0].patrol.saved_enabled, false);

ctx.session = {role: 'operator', authenticated: true, mode: 'connected'};
await read();
await choose(second);
assert.match(panel(), /仅电脑端管理员可以修改/);
assert.doesNotMatch(panel(), /data-action="admin-patrol-controls-toggle"/);
const operatorCalls = calls.length;
await toggle('patrol');
assert.equal(calls.length, operatorCalls);
ctx.session = adminSession;
globalThis.window = {matchMedia: () => ({matches: true})};
await read();
await choose(second);
assert.doesNotMatch(panel(), /data-action="admin-patrol-controls-toggle"/);
delete globalThis.window;
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_managed_patrol_controls_reject_stale_sessions_routes_and_conflicts():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const route = {scope: 'scope', account_id: 'account', binding_id: 'binding', group_id: 'R:approved'};
const other = {...route, group_id: 'R:other'};
const key = value => JSON.stringify(['scope', 'account_id', 'binding_id', 'group_id'].map(field => value[field]));
const setting = {enabled: false, saved_enabled: false, effective: false, activation_id: null, started_at: null, operator: null, blocked_by: []};
const entry = value => ({route: value, name: value.group_id, route_epoch: {id: 'epoch', started_at: 100}, version: 0,
  patrol: {...setting}, reminders: {...setting, blocked_by: ['patrol_native_correction_21_missing']}});
const snapshot = {managed: true, routes: [entry(route), entry(other)], reminder_text: '老板，这条商品帖不满足我们的要求，请重新发送。'};
let modal;
let respond = async () => snapshot;
const calls = [];
const session = {role: 'admin', authenticated: true, mode: 'connected'};
const ctx = {ui: {}, state: {synthetic: false}, session, icon: () => '', badge: String, formatTime: String,
  escape: value => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
  render() {}, openModal(value) { modal = value; }, closeModal() { modal = null; },
  async api(url, options) { calls.push({url, options}); return respond(url, options); }};
const render = () => renderAdminPage('accounts', ctx);
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
const read = () => action('admin-patrol-controls-read');
const choose = value => action('admin-input', {dataset: {draft: 'patrol-controls-group'}, value: key(value)});
const toggle = () => action('admin-patrol-controls-toggle', {dataset: {target: 'patrol'}});

await read();
await choose(route);
await toggle();
const previousRoute = modal;
await choose(other);
await assert.rejects(previousRoute.onSubmit(), /已变化/);
assert.equal(calls.length, 1);
await toggle();
const previousSession = modal;
ctx.session = {...session};
render();
await assert.rejects(previousSession.onSubmit(), /已变化/);

let finishRead;
respond = () => new Promise(resolve => { finishRead = resolve; });
const reading = read();
await read();
assert.equal(calls.length, 2);
ctx.session = {...session};
render();
finishRead(snapshot);
await reading;
assert.match(render(), /尚未读取逐群巡检设置/);

respond = async () => snapshot;
await read();
await choose(route);
await toggle();
let rejectSave;
respond = () => new Promise((resolve, reject) => { rejectSave = reject; });
const confirmation = modal;
const saving = confirmation.onSubmit();
await assert.rejects(confirmation.onSubmit(), /已变化/);
rejectSave(Object.assign(new Error('conflict'), {status: 409}));
await saving;
assert.match(render(), /版本或群授权已变化/);
assert.match(render(), /本次未保存/);
const afterConflict = calls.length;
await toggle();
assert.equal(calls.length, afterConflict);
assert.match(render(), /上次核实/);

respond = async () => snapshot;
await read();
await toggle();
respond = async () => { throw Object.assign(new Error('unavailable'), {status: 503}); };
await modal.onSubmit();
assert.match(render(), /启用条件尚未满足/);
assert.match(render(), /已保存关闭/);
assert.equal(snapshot.routes[0].patrol.saved_enabled, false);

respond = async () => ({...snapshot, routes: [entry(route), entry(route)]});
await read();
assert.match(render(), /未能核实逐群巡检设置/);
assert.match(render(), /上次未生效/);
assert.doesNotMatch(render(), /当前生效/);
const beforeInvalid = calls.length;
await choose({...route, binding_id: 'forged'});
await toggle();
assert.equal(calls.length, beforeInvalid);

respond = async () => ({...snapshot, routes: [entry(other)]});
await read();
assert.equal(ctx.ui.admin.patrolControls.routeKey, '');
await toggle();
assert.equal(calls.length, beforeInvalid + 1);
ctx.session = {role: 'admin', authenticated: false, mode: 'connected'};
assert.doesNotMatch(render(), /admin-patrol-controls-read/);
await read();
assert.equal(calls.length, beforeInvalid + 1);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_patrol_roster_can_reconfirm_an_empty_list_after_its_epoch_expires():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const route = {scope: 'scope', account_id: 'account', binding_id: 'binding', group_id: 'R:approved'};
let snapshot = {available: true, route, roster_revision: 'new-epoch-revision', version: 3, confirmed_at: null, members: []};
const calls = [];
let modal;
const ctx = {ui: {}, state: {}, session: {role: 'admin', authenticated: true}, icon: () => '', badge: String, formatTime: String,
  escape: String, render() {}, openModal(value) { modal = value; }, closeModal() { modal = null; },
  async api(url, options) {
    assert.equal(url, '/api/workbench/wecom-patrol-members');
    calls.push(options);
    if (!options) return snapshot;
    snapshot = {...snapshot, version: 4, confirmed_at: 123};
    return snapshot;
  }};
await handleAdminAction('admin-patrol-members-read', {dataset: {}}, ctx);
const panel = renderAdminPage('accounts', ctx);
assert.match(panel, /名单尚未确认/);
await handleAdminAction('admin-patrol-members-confirm', {dataset: {}}, ctx);
assert.match(modal.body, /本次明确确认没有员工/);
await modal.onSubmit();
assert.deepEqual(calls[1].body, {route, roster_revision: 'new-epoch-revision', expected_version: 3, employee_ids: []});
assert.match(renderAdminPage('accounts', ctx), /已确认巡查员工名单（0 名员工）/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
