from pathlib import Path
from subprocess import run


def test_tag_contacts_preview_then_confirm_only_selected_accounts():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const calls = [];
const ctx = {ui: {}, state: {synthetic: false}, session: {role: 'admin', mode: 'connected', operator: 'admin'},
  escape: String, icon: () => '', formatTime: String, badge: String, render() {}, toast() {},
  api: async (path, options) => {
    if (!options) return {version: 3, cookie_set: true, values: {enabled: false, accounts: [
      {name: '账号一', enabled: true, binding_user_id: '101'}, {name: '账号二', enabled: true, binding_user_id: '102'}]}};
    assert.equal(path, '/api/workbench/group-invite-sync/tag-contacts');
    calls.push(structuredClone(options.body));
    return {action: options.body.action, version: 3, running: false, ok: true, id: 'job-id',
            stats: {tags: {'标签一': 1, '标签二': 1}, rows: 1, matched: 1, conflict: 0, unmatched: 0, new_advisor_links: 1,
                    signup_matched: 1, signup_reported: 1, signup_not_reported: 0, signup_conflict: 0,
                    signup_unmatched: 0, signup_needs_review: 0, created: 1, updated: 0, unchanged: 0}};
  }};
const render = () => renderAdminPage('policies', ctx);
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
const form = {closest: () => ({reportValidity: () => true})};
const input = (name, value, extra = {}) => action('admin-input', {name, value, dataset: {draft: 'tag-contacts'}, closest: () => null, ...extra});
assert.match(render(), /微伴标签名单/);
await action('admin-tag-contacts-read');
assert.match(render(), /账号一/);
await input('tags', '标签一\n标签二');
await input('target', 'https://demo.feishu.cn/base/Demo?table=tblDemo');
await input('choose', '101', {type: 'checkbox', checked: true});
assert.doesNotMatch(render(), /staff_101|微伴跟进员工（选填）/);
assert.match(render(), /工作台账号名只用于展示/);
await action('admin-tag-contacts-preview', form);
assert.equal(calls[0].expected_version, 3);
assert.deepEqual(calls[0].tags, ['标签一','标签二']);
assert.deepEqual(calls[0].accounts, {'101': ''});
assert.match(render(), /预览完成，尚未写入/);
assert.match(render(), /拟新增顾问 ID 关联 1 个/);
assert.match(render(), /端内 UID 关联 1 · 疑似已报名 1/);
await input('tags', '标签一');
await action('admin-tag-contacts-write', form);
assert.equal(calls.length, 1);
await action('admin-tag-contacts-preview', form);
await action('admin-tag-contacts-write', form);
assert.equal(calls[2].preview_id, 'job-id');
assert.equal(calls[2].action, 'write');
assert.match(render(), /已写入并核对/);
const request = {tags: ['报名来源甲', '报名来源乙', '报名来源丙'], accounts: {'101':'顾问甲','102':'顾问乙'},
                 target: 'https://demo.feishu.cn/base/Demo?table=tblDemo'};
const schedule = {version:0, interval_minutes:30, request, enabled:false};
ctx.api = async (path, options) => {
  if (!options) return {version:4, cookie_set:true, values:{accounts:[]}, tag_schedule:structuredClone(schedule)};
  const body = options.body;
  calls.push(structuredClone(body));
  if (body.action === 'pause') {
    schedule.enabled = false;
    schedule.version++;
    return {paused:true};
  }
  if (body.action === 'enable') {
    schedule.enabled = true;
    schedule.version++;
  }
  return {action:body.action, id:'preview-id', running:false, version:4, ok:true, request,
    stats:{tags:{'报名来源甲':1}, rows:1, created:1, updated:0, unchanged:0, matched:0, conflict:0,
           unmatched:1, signup_matched:0, signup_reported:0, signup_not_reported:0, signup_conflict:1,
           signup_unmatched:0, signup_needs_review:0, unavailable_accounts:['101','102']}};
};
await action('admin-tag-contacts-read');
assert.match(render(), /报名来源甲\n报名来源乙\n报名来源丙/);
assert.match(render(), /可先同步微伴报名名单/);
assert.doesNotMatch(render(), /data-action="admin-tag-contacts-preview" disabled/);
await action('admin-tag-contacts-preview', form);
assert.deepEqual(calls[3].accounts, {'101':'', '102':''});
assert.doesNotMatch(render(), /顾问甲|顾问乙/);
assert.equal(calls[3].interval_minutes, 30);
assert.match(render(), /好友列表暂不可用/);
assert.match(render(), /重名未自动关联端内 UID/);
assert.doesNotMatch(render(), /data-action="admin-tag-contacts-enable" disabled/);
await action('admin-tag-contacts-enable', form);
assert.equal(calls[4].schedule_version, 0);
assert.equal(calls[4].preview_id, 'preview-id');
await action('admin-tag-contacts-read');
assert.match(render(), /每 30 分钟自动更新/);
assert.match(render(), /暂停定时同步/);
assert.doesNotMatch(render(), /admin-tag-contacts-enable/);
await action('admin-tag-contacts-run');
assert.equal(calls[5].schedule_version, 1);
assert.equal(calls[5].action, 'run');
await action('admin-tag-contacts-pause');
assert.equal(calls[6].schedule_version, 1);
assert.match(render(), /定时同步未开启/);
ctx.session.role = 'operator';
assert.doesNotMatch(render(), /admin-tag-contacts-write/);
ctx.session.role = 'admin';
ctx.state.synthetic = true;
assert.doesNotMatch(render(), /admin-tag-contacts-write/);
"""
    result = run(["node", "--input-type=module", "-"], cwd=Path(__file__).resolve().parents[1], input=script,
                 capture_output=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr
