"""Offline acceptance for manual WeCom group submissions and their readback."""
from dataclasses import replace
from pathlib import Path
from shutil import which
from subprocess import run
from uuid import uuid4

import pytest

from middle_platform.workbench_api import create_app
from tests.test_workbench_end_to_end import connected


PATH = "/api/workbench/group-sends"
USERS = {role: {"password": "test-" + role, "role": role}
         for role in ("admin", "operator", "reply_admin")}


def login(client, role):
    result = client.post("/api/session", json={"username": role, "password": USERS[role]["password"]})
    assert result.status_code == 200
    return {"X-CSRF-Token": result.json["csrf"]}


def request_for(target, **changes):
    address = {field: target[field] for field in ("scope", "account_id", "binding_id", "group_id")}
    return {**address, "request_id": str(uuid4()), "kind": "group_notice", "text": "明天上午营业", **changes}


def test_simulation_group_notice_does_not_require_a_business_item(tmp_path):
    client = create_app(tmp_path, users=USERS, initial_scenario="empty").test_client()
    assert client.get(PATH).status_code == 401
    headers = login(client, "operator")
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.json["records"] == []
    action = request_for(response.json["targets"][0])
    assert client.post(PATH, json=action).status_code == 403
    result = client.post(PATH, headers=headers, json=action)
    assert result.status_code == 200, result.text
    assert result.json["status"] == "submitted"
    assert result.json["receipt"]["channel"] == "offline_scrm"
    assert result.json["operator"] == "operator"
    assert "merchant_id" not in result.json
    assert client.get(PATH).json["records"] == [result.json]
    assert client.post(PATH, headers=headers, json=action).json == result.json
    assert client.post(PATH, headers=headers, json={**action, "text": "不同内容"}).status_code == 409

    restarted = create_app(tmp_path, users=USERS, initial_scenario="empty").test_client()
    assert restarted.post(PATH, headers=login(restarted, "operator"), json=action).json == result.json
    admin_headers = login(restarted, "admin")
    assert restarted.get(PATH).json["records"] == []
    assert restarted.post(PATH, headers=admin_headers, json=action).status_code == 403


@pytest.fixture
def offline_bridge(connected):
    from middle_platform.workbench_group_send import GroupRoute, GroupSendService, OfflineGroupChannel, RosterMember

    original = connected["original"]
    manager = original.application.extensions["workbench_bridge"]
    route = GroupRoute(original.settings.scope, "rx-one", "binding-one", "R:offline-group", "合成授权群",
                       frozenset({original.settings.operator_id + "/admin"}), (
                           RosterMember("registered-one", "native-1", "同名"),
                           RosterMember("registered-two", "native-2", "同名"),
                           RosterMember("ambiguous", "native-3", "重影"),
                           RosterMember("ambiguous", "native-4", "重影"),
                           RosterMember("unverified", "native-5", "未核实", verified=False),
                           RosterMember("unmentionable", "native-6", "不可提及", mentionable=False),
                           RosterMember("former-member", "native-7", "已离群", current=False),
                       ))
    channel = OfflineGroupChannel([route])
    manager.group_sends = GroupSendService(manager.management, original.settings.scope, channel)
    return connected, channel, route


def test_connected_uses_current_registered_id_and_native_mention(offline_bridge):
    context, channel, route = offline_bridge
    client, headers = context["client"], context["csrf"]
    targets = client.get(PATH).json["targets"]
    assert [member["merchant_id"] for member in targets[0]["members"]] == ["registered-one", "registered-two"]
    assert "native-" not in str(targets)
    target = targets[0]
    action = request_for(target, kind="targeted_group_message", merchant_id="registered-two")
    channel.routes = [replace(route, members=tuple(member for member in route.members
                                                   if member.merchant_id != "registered-two"))]
    assert client.post(PATH, headers=headers, json=action).status_code == 403
    assert channel.calls == []
    channel.routes = [route]
    result = client.post(PATH, headers=headers, json=action)
    assert result.status_code == 200, result.text
    assert result.json["merchant_id"] == "registered-two"
    assert channel.calls[0]["mention_member_ids"] == ["native-2"]
    assert channel.calls[0]["text"] == action["text"]
    assert channel.calls[0]["group_id"] == route.group_id
    assert client.get(PATH).json["records"] == [result.json]
    assert client.post(PATH, headers=headers, json=action).json == result.json
    assert len(channel.calls) == 1


def test_scope_binding_account_membership_permissions_and_csrf_are_rechecked(offline_bridge):
    context, channel, route = offline_bridge
    client, headers = context["client"], context["csrf"]
    target = client.get(PATH).json["targets"][0]
    for field in ("scope", "binding_id", "account_id", "group_id"):
        assert client.post(PATH, headers=headers, json=request_for(target, **{field: "other"})).status_code == 403
    for merchant in ("absent", "ambiguous", "unverified", "unmentionable", "former-member", "同名"):
        payload = request_for(target, kind="targeted_group_message", merchant_id=merchant)
        assert client.post(PATH, headers=headers, json=payload).status_code == 403
    assert client.post(PATH, headers=headers, json=request_for(target, merchant_id="registered-one")).status_code == 400
    for field in ("mention_member_ids", "_operator", "quote_id", "private_recipient"):
        assert client.post(PATH, headers=headers, json=request_for(target, **{field: "injected"})).status_code == 400
    assert client.post(PATH, json=request_for(target)).status_code == 403
    other = context["application"].test_client()
    other_headers = other.post("/api/session", json={"username": "operator", "password": "demo-operator"}).json["csrf"]
    assert other.get(PATH).json["targets"] == []
    assert other.post(PATH, headers={"X-CSRF-Token": other_headers}, json=request_for(target)).status_code == 403
    for routes in ([replace(route, enabled=False)], [replace(route, account_id="rebound")],
                   [replace(route, binding_id="new-binding")], [route, route]):
        channel.routes = routes
        assert client.post(PATH, headers=headers, json=request_for(target)).status_code == 403
    assert channel.calls == []


def test_reply_only_actor_and_unconfigured_connected_channel_cannot_send(connected, tmp_path):
    response = connected["client"].get(PATH)
    assert response.status_code == 200 and response.json == {"available": False, "targets": [], "records": []}
    assert connected["client"].post(PATH, headers=connected["csrf"], json={}).status_code == 503
    client = create_app(tmp_path / "local", users=USERS, initial_scenario="empty").test_client()
    headers = login(client, "reply_admin")
    assert client.get(PATH).status_code == 403
    assert client.post(PATH, headers=headers, json={}).status_code == 403


@pytest.mark.parametrize("outcome, status", [("rejected", "failed"), ("unknown", "pending_review"),
                                             ("wrong_group", "pending_review"), ("timeout", "pending_review")])
def test_receipt_states_are_persisted_and_not_retried(offline_bridge, monkeypatch, outcome, status):
    context, channel, _route = offline_bridge
    client, headers = context["client"], context["csrf"]
    action = request_for(client.get(PATH).json["targets"][0])
    submit = channel.submit
    manager = context["original"].application.extensions["workbench_bridge"]

    def response(message):
        records = manager.group_sends.snapshot({"id": context["original"].settings.operator_id + "/admin",
                                                "role": "admin"})["records"]
        assert records[0]["status"] == "pending_review"
        receipt = submit(message)
        if outcome == "timeout":
            raise TimeoutError("channel details must not escape")
        if outcome == "wrong_group":
            return {**receipt, "group_id": "R:unknown"}
        return {**receipt, "status": outcome}

    monkeypatch.setattr(channel, "submit", response)
    result = client.post(PATH, headers=headers, json=action)
    assert result.status_code == 200, result.text
    assert result.json["status"] == status
    assert result.json["receiver_visible"] is False
    assert channel.calls[0]["mention_member_ids"] == []
    assert client.post(PATH, headers=headers, json=action).json == result.json
    assert client.get(PATH).json["records"] == [result.json]
    assert len(channel.calls) == 1


@pytest.mark.skipif(not which("node"), reason="admin UI test requires Node.js")
def test_admin_page_builds_native_target_command_and_reads_back_uncertain_result():
    script = """
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const target = {scope: 'test', account_id: 'receiver', binding_id: 'binding', group_id: 'R:sample',
  name: '<fixture>', members: [{merchant_id: 'id-1', nickname: 'same'}, {merchant_id: 'id-2', nickname: 'same'}]};
const requests = [];
let records = [];
const ctx = {ui: {}, state: {}, session: {operator: 'operator', role: 'operator'},
  escape: value => value.replaceAll('<', '&lt;'), formatTime: value => value, icon: () => '', badge: label => label,
  render() {}, toast() {}, api: async (path, options) => {
    assert.equal(path, '/api/workbench/group-sends');
    requests.push(options);
    if (!options) return {available: true, targets: [target], records};
    throw new Error('transport stopped before readback');
  }};
const render = () => renderAdminPage('accounts', ctx);
const action = (name, options = {}) => handleAdminAction(name, {dataset: {}, ...options}, ctx);
const input = (name, value) => action('admin-input', {name, value, dataset: {draft: 'group-send'}});
const submit = () => action('admin-group-send-submit', {closest: () => ({reportValidity: () => true})});
assert.match(render(), /人工群消息/);
assert.doesNotMatch(render(), /name="merchant_id"/);
await action('admin-group-send-read');
await input('target', JSON.stringify(['test', 'receiver', 'binding', 'R:sample']));
assert.match(render(), /&lt;fixture>/);
assert.doesNotMatch(render(), /name="merchant_id"/);
await input('kind', 'targeted_group_message');
assert.match(render(), /id-1 · same/);
assert.match(render(), /id-2 · same/);
await input('merchant_id', 'id-2');
await input('text', 'notice body');
await submit();
assert.match(render(), /待核实/);
const command = requests[1].body;
assert.deepEqual({...command, request_id: 'checked'}, {scope: 'test', account_id: 'receiver', binding_id: 'binding',
  group_id: 'R:sample', request_id: 'checked', kind: 'targeted_group_message', merchant_id: 'id-2', text: 'notice body'});
await submit();
assert.equal(requests.length, 2);
records = [{...command, status: 'submitted', operator: 'operator', receiver_visible: false,
  receipt: {channel: 'offline_scrm', status: 'accepted', submission_id: 'offline:123'}}];
await action('admin-group-send-read');
assert.equal(requests[2], undefined);
assert.match(render(), /已提交/);
assert.match(render(), /offline:123/);
ctx.session = {operator: 'copy', role: 'reply_admin'};
assert.doesNotMatch(render(), /人工群消息/);
"""
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not which("node"), reason="admin UI test requires Node.js")
def test_admin_page_filters_only_the_selected_verified_roster_by_name():
    script = """
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';

const scope = {scope: 'test', account_id: 'receiver', binding_id: 'binding'};
const first = {...scope, group_id: 'R:first', name: '本群', members: [
  {merchant_id: 'id-1', nickname: '名录甲'}, {merchant_id: 'id-2', nickname: '名录乙'},
  {merchant_id: 'id-3', nickname: '回退名称'}]};
const second = {...scope, binding_id: 'other-binding', group_id: 'R:first', name: '另一授权路由',
  members: [{merchant_id: 'other-id', nickname: '另一名录'}]};
const requests = [];
let renders = 0;
const ctx = {ui: {}, state: {directory: {merchants: [
  {id: 'id-1', name: '同名商户'}, {id: 'id-2', name: '同名商户'}, {id: 'other-id', name: '同名商户'},
  {id: 'directory-only', name: '同名商户', groups: ['R:first']}, {id: 'unauthorized', name: '同名商户', groups: ['R:unauthorized']}
]}}, session: {operator: 'staff', role: 'operator'}, escape: String, icon: () => '', badge: String, formatTime: String,
  render() { renders++; }, toast() {}, api: async (path, options) => {
    assert.equal(path, '/api/workbench/group-sends');
    requests.push(options);
    return options ? {...options.body, status: 'submitted'} : {available: true, targets: [first, second], records: []};
  }};
const render = () => renderAdminPage('accounts', ctx);
const action = (name, element = {}, event) => handleAdminAction(name, {dataset: {}, ...element}, {...ctx, event});
const input = (name, value, extra, event) => action('admin-input', {name, value, dataset: {draft: 'group-send'}, ...extra}, event);
const submit = () => action('admin-group-send-submit', {closest: () => ({reportValidity: () => true})});
const key = item => JSON.stringify([item.scope, item.account_id, item.binding_id, item.group_id]);
const section = () => render().split('aria-labelledby="admin-group-send-title"')[1];
const options = () => section().match(/<select name="merchant_id"[^>]*>(.*?)<\\/select>/s)?.[1] ?? '';
const query = () => section().match(/<input name="merchant_query"[^>]*>/)?.[0];
await action('admin-group-send-read');
await input('target', key(first));
assert.equal(query(), undefined);
await input('kind', 'targeted_group_message');
assert.match(query(), /value=""/);
assert.match(options(), /回退名称/);
assert.ok(section().indexOf('name="merchant_query"') < section().indexOf('<form'));
const merchantSelect = {innerHTML: '', value: ''};
const feedback = {textContent: ''};
const search = (value, isComposing = false) => input('merchant_query', value, {closest: () => ({querySelector: selector =>
  selector === 'select[name="merchant_id"]' ? merchantSelect : feedback})}, {type: 'input', isComposing});
const priorRenders = renders;
await search('同', true);
assert.equal(renders, priorRenders);
await search(' 同名商户 ');
assert.equal(renders, priorRenders);
assert.match(merchantSelect.innerHTML, /id-1 · 同名商户/);
assert.match(options(), /id-2 · 同名商户/);
assert.doesNotMatch(options(), /id-3|other-id|directory-only|unauthorized|value="id-[12]" selected/);
await input('text', '合成通知');
await submit();
assert.equal(requests.length, 1);
await input('merchant_id', 'id-2');
await search('名录甲');
assert.match(options(), /id-1 · 同名商户/);
assert.doesNotMatch(options(), /id-2|value="id-1" selected/);
await submit();
assert.equal(requests.length, 1);
await search('不存在');
assert.match(feedback.textContent, /没有匹配/);
assert.match(section(), /没有匹配/);
await input('target', key(second));
assert.match(query(), /value=""/);
assert.match(options(), /other-id · 同名商户/);
assert.doesNotMatch(options(), /id-1|id-2|value="other-id" selected/);
await search('另一名录');
await input('kind', 'group_notice');
assert.equal(query(), undefined);
assert.equal(options(), '');
await input('kind', 'targeted_group_message');
assert.match(query(), /value=""/);
await input('target', key(first));
await search('同名商户');
await input('merchant_id', 'id-2');
await submit();
const targeted = requests[1].body;
assert.deepEqual({...targeted, request_id: 'checked'}, {...scope, group_id: first.group_id,
  request_id: 'checked', kind: 'targeted_group_message', merchant_id: 'id-2', text: '合成通知'});
await action('admin-group-send-new');
await input('target', key(first));
await input('text', '群通知');
assert.equal(query(), undefined);
await submit();
const notice = requests[2].body;
assert.deepEqual({...notice, request_id: 'checked'}, {...scope, group_id: first.group_id,
  request_id: 'checked', kind: 'group_notice', text: '群通知'});
"""
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
