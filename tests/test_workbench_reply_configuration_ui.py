from pathlib import Path
from subprocess import run as run_command


def test_configuration_scope_preview_permissions_and_conflict_drafts():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const path = '/api/workbench/wecom-reply-configuration';
const fields = ['quote_enabled', 'mention_enabled', 'quote_text', 'mention_text'];
const first = {scope: 'scope', account_id: 'account', binding_id: 'binding', group_id: 'R:group'};
const second = {...first, account_id: 'other-account'};
const values = {quote_enabled: true, mention_enabled: true, quote_text: '全局引用正文', mention_text: '全局艾特正文'};
const modes = Object.fromEntries(fields.map(field => [field, 'inherit']));
const plan = (groupValues = values, groupModes = modes) => ({scenario: 'publication_link_missing',
  ...Object.fromEntries(fields.map(field => [field, groupModes[field] === 'override' ? groupValues[field] : values[field]])),
  sources: Object.fromEntries(fields.map(field => [field, groupModes[field] === 'override' ? 'group_override' : 'global_default'])),
  config_versions: {global: 1, group: 2}, valid: true, reason: '', errors: []});
let snapshot = {scenario: 'publication_link_missing', text_limit: 2000,
  global: {values, modes: {}, version: 1, effective: plan()},
  routes: [{route: first, values: {...values, quote_text: '本群备用引用'}, modes, version: 2, effective: plan()},
           {route: second, values, modes, version: 0, effective: plan()}]};
const calls = [];
let rejectSave = false;
let invalidPreview = false;
let modal;
let delay;
const session = {role: 'reply_admin', operator: 'copy', authenticated: true, mode: 'connected', can_edit_wecom_reply_templates: true};
const ctx = {session, ui: {}, state: {reply_configuration_only: true}, icon: () => '', badge: String, formatTime: String,
  escape: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
  render() {}, toast() {}, openModal(value) { modal = value; }, closeModal() { modal = null; },
  async api(url, options) {
    assert.equal(url.replace('/preview', ''), path);
    calls.push({url, options});
    if (delay) return delay;
    if (!options) return snapshot;
    if (options.method === 'POST') return invalidPreview ? {...plan(options.body.values, options.body.modes), valid: false,
      reason: 'quote_text:enabled_text_empty', errors: [{field: 'quote_text', reason: 'enabled_text_empty'}]}
      : plan(options.body.values, options.body.modes);
    assert.equal(options.method, 'PUT');
    if (rejectSave) throw Object.assign(new Error('配置已有更新'), {status: 409});
    const body = options.body;
    snapshot = {...snapshot, routes: snapshot.routes.map(entry => JSON.stringify(entry.route) === JSON.stringify(body.route)
      ? {...entry, values: body.values, modes: body.modes, version: entry.version + 1, effective: plan(body.values, body.modes)} : entry)};
    return snapshot;
  }};
const render = () => renderAdminPage('policies', ctx);
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
const input = (name, value, type = 'text') => action('admin-input', {name, type, value, checked: value,
  dataset: {draft: 'reply-configuration'}});

assert.match(render(), /群回复配置/);
assert.doesNotMatch(render(), /贸易群业务策略/);
assert.doesNotMatch(render(), /data-action="admin-wecom-rules-read"/);
await action('admin-reply-configuration-read');
let page = render();
assert.match(page, /通用配置/);
assert.match(page, /商品帖缺合规链接/);
assert.match(page, /全局引用正文/);
const options = [...page.matchAll(/<option value="([^"]+)"[^>]*>R:group · ([^<]+)<\/option>/g)];
assert.equal(options.length, 2);
assert.notEqual(options[0][1], options[1][1]);
const firstKey = options[0][1].replaceAll('&quot;', '"').replaceAll('&amp;', '&');
await input('reply_configuration_route', firstKey);
assert.match(render(), /本群备用引用/);
await input('mode_quote_text', 'override');
await input('quote_text', '<本群第1条>\nhttps://example.test');
await input('mode_quote_enabled', 'override');
await input('quote_enabled', false, 'checkbox');
await action('admin-reply-configuration-preview');
const preview = calls.at(-1);
assert.equal(preview.url, path + '/preview');
assert.deepEqual(preview.options.body.route, first);
assert.equal(preview.options.body.expected_version, 2);
assert.equal(preview.options.body.expected_global_version, 1);
assert.equal(preview.options.body.values.quote_text, '<本群第1条>\nhttps://example.test');
assert.equal(preview.options.body.values.quote_enabled, false);
assert.match(render(), /草稿预览/);
assert.match(render(), /&lt;本群第1条&gt;/);
assert.doesNotMatch(render(), /<本群第1条>/);
assert.equal(calls.filter(call => call.options?.method === 'PUT').length, 0);

invalidPreview = true;
await action('admin-reply-configuration-save');
assert.match(render(), /引用正文：开启后正文不能为空/);
assert.equal(calls.filter(call => call.options?.method === 'PUT').length, 0);
invalidPreview = false;

rejectSave = true;
await action('admin-reply-configuration-save');
assert.match(render(), /草稿已保留/);
assert.match(render(), /&lt;本群第1条&gt;/);
assert.equal(calls.at(-1).options.method, 'PUT');
await action('admin-reply-configuration-read');
assert.match(modal.body, /尚未保存/);
assert.match(render(), /&lt;本群第1条&gt;/);
await modal.onSubmit();
assert.doesNotMatch(render(), /&lt;本群第1条&gt;/);
rejectSave = false;

await input('reply_configuration_route', '');
await input('quote_text', '全局未保存草稿');
await input('reply_configuration_route', firstKey);
await input('mode_mention_text', 'override');
await input('mention_text', '本群已保存');
snapshot = {...snapshot, global: {...snapshot.global, version: 3, values: {...values, quote_text: '并发更新的通用正文'}}};
await action('admin-reply-configuration-save');
assert.match(render(), /本群已保存/);
await input('reply_configuration_route', '');
assert.match(render(), /全局未保存草稿/);
await action('admin-reply-configuration-preview');
assert.equal(calls.at(-1).options.body.expected_version, 1);
assert.equal(calls.at(-1).options.body.expected_global_version, 1);

ctx.session = {role: 'operator', operator: 'operator', authenticated: true};
await action('admin-reply-configuration-read');
assert.doesNotMatch(render(), /data-action="admin-reply-configuration-save"/);
const beforeWrite = calls.length;
await input('quote_text', '不允许修改');
await action('admin-reply-configuration-save');
assert.equal(calls.length, beforeWrite);
await action('admin-reply-configuration-preview');
assert.equal(calls.at(-1).options.method, 'POST');

ctx.session = session;
await action('admin-reply-configuration-read');
globalThis.window = {matchMedia: () => ({matches: true})};
assert.doesNotMatch(render(), /data-action="admin-reply-configuration-save"/);
delete globalThis.window;

let finish;
delay = new Promise(resolve => {finish = resolve;});
const pending = action('admin-reply-configuration-read');
ctx.session = {...session, operator: 'another-copy'};
render();
finish(snapshot);
await pending;
delay = null;
assert.doesNotMatch(render(), /本群备用引用/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
