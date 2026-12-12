"""Offline scoped rule acceptance through the existing trade runner and bridge."""

from datetime import datetime, timezone
from pathlib import Path
import socket
from subprocess import run as run_command
import urllib.request
from uuid import uuid4

import pytest

from middle_platform.business import TradeService
from middle_platform.wecom_group_rules import WeComGroupRules
from middle_platform.workbench_group_send import GroupRoute, GroupSendService, OfflineGroupChannel
from tests import test_group_posting_compliance as posting
from tests.test_workbench_end_to_end import connected
from tests.test_workbench_group_product_posts import offer


PATH = posting.BRIDGE + "/wecom-group-rules"


@pytest.fixture(autouse=True)
def offline(monkeypatch, request):
    if "connected" in request.fixturenames:
        return

    def forbidden(*args, **kwargs):
        pytest.fail("rule tests must not connect to a real service")

    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)


@pytest.fixture
def case(tmp_path, monkeypatch):
    harness = posting.PostingHarness(tmp_path)
    harness.route = {"scope": harness.settings.scope, "account_id": posting.ACCOUNT,
                     "binding_id": posting.BINDING, "group_id": posting.GROUP}
    harness.other = {**harness.route, "group_id": "R:separate-offline-group"}
    harness.covered = True
    harness.availability = "sellable"
    harness.spec = {"model": "15 Pro", "capacity": "256G", "quantity": 3}
    harness.reply_matches = set()

    def post_evidence(key):
        return {"key": key, "source": "offline-reader", "observed_at": int(harness.clock()),
                "product_id": "fixture-product", "availability": harness.availability, "original_status": "active",
                "orders_complete": True, "claims_complete": True, "orders": []}

    def catalog(route, posts):
        return {"route": route, "source": "offline-specs", "observed_at": int(harness.clock()),
                "complete": harness.covered,
                "products": {post["event_id"]: {"product_id": "fixture-product", **harness.spec} for post in posts}}

    def replies(event, purchase):
        if event["event_id"] in harness.reply_matches:
            return {"event_id": event["event_id"], "target_event_id": purchase["event_id"],
                    "source": "offline-reply-verifier", "product": {**harness.spec, "status": "available"}}
        return None

    def service(*args, **kwargs):
        harness.service = TradeService(*args, **kwargs, group_product_reader=post_evidence,
            group_rule_routes=[harness.route, harness.other], group_rule_catalog=catalog, group_rule_reply=replies)
        return harness.service

    monkeypatch.setattr(posting, "TradeService", service)
    harness.start(reminders=False)
    return harness


def write(case, suffix, payload, *, headers=None):
    return case.client.put(PATH + suffix, headers=case.csrf if headers is None else headers, json=payload)


def settings(case):
    result = case.client.get(PATH)
    assert result.status_code == 200, result.text
    return result.json["routes"]


def enable(case, route=None, rule="purchase_lookup", enabled=True):
    result = write(case, "/activation", {"route": route or case.route, "rule": rule, "enabled": enabled})
    assert result.status_code == 200, result.text
    case.clock.advance(1)
    return result.json


def purchase(case, text="求购测试手机", *, quantity=1, **overrides):
    event = case.event(text, **overrides)
    case.recognizer.plans[text] = [{"intent": "buy", "filters": {"model": "15 Pro", "capacity": "256G"}, "quantity": quantity}]
    case.ingest(event)
    return event


def run(case, seconds=0):
    case.clock.advance(seconds)
    response = case.client.post("/internal/run", json={}, headers=case.auth("internal"))
    assert response.status_code == 200, response.text
    return response.json


def records(case):
    return {row["event_id"]: row for item in settings(case) for row in item["records"]}


@pytest.mark.parametrize("invalid_source", ["missing_posting", "missing_native_id", "unresolved_quote"])
def test_enabled_route_does_not_fall_back_without_native_source(case, invalid_source):
    case.start(reminders=False, reply_planning_enabled=True, send_enabled=False)
    enable(case)
    event = case.event("证据不足的求购", quote_status=None if invalid_source == "missing_posting" else
                       "unknown" if invalid_source == "unresolved_quote" else "none")
    if invalid_source == "missing_native_id":
        event.pop("message_id")
    case.recognizer.plans["证据不足的求购"] = [{"intent": "buy", "filters": {"model": "15 Pro"}, "quantity": 1}]
    case.ingest(event)
    run(case, 31)
    assert not case.backend.queries
    assert not any(action["kind"] == "message" for action in case.store.actions())
    row = records(case)[event["event_id"]]
    assert row["state"] == "unknown" and row["reason"] == "purchase_source_unverified"
    assert case.store.get("demand", row["demand_id"])["state"] == "active"
    assert not case.service.group_rules.before_send(event["event_id"])["allowed"]

    valid = purchase(case, "原生来源完整", sender="another")
    run(case, 31)
    assert records(case)[valid["event_id"]]["state"] == "waiting"
    run(case, 269)
    assert records(case)[valid["event_id"]]["state"] == "empty"
    assert not case.backend.queries and not any(action["kind"] == "message" for action in case.store.actions())

    outside = purchase(case, "非授权路由的旧求购", binding="other-binding", sender="outsider")
    run(case, 31)
    assert outside["event_id"] not in records(case)
    assert case.backend.queries and any(action["kind"] == "message" for action in case.store.actions())
    assert not case.messenger.sends


def test_pre_activation_unverified_source_is_not_replayed_or_sent(case):
    case.start(reminders=False, reply_planning_enabled=True, send_enabled=False)
    event = purchase(case, quote_status=None)
    case.clock.advance(1)
    enable(case)
    run(case, 31)
    assert event["event_id"] not in records(case)
    assert case.ingest(event)["duplicate"]
    run(case, 300)
    assert event["event_id"] not in records(case)
    assert not case.backend.queries and not any(action["kind"] == "message" for action in case.store.actions())


def partial(case, demand_id, completed):
    text = f"已办理 {completed} 件合成商品"
    case.recognizer.plans[text] = [{"intent": "partial", "demand_id": demand_id, "quantity": completed}]
    case.ingest(case.event(text))
    run(case, 31)


def test_lookup_uses_remaining_quantity_after_partial_during_wait(case):
    case.spec["quantity"] = 1
    case.ingest(offer(case))
    run(case, 31)
    enable(case)
    buy = purchase(case, quantity=3)
    run(case, 31)
    identifier = records(case)[buy["event_id"]]["demand_id"]
    partial(case, identifier, 2)
    assert case.store.get("demand", identifier)["completed_quantity"] == 2
    run(case, 238)
    row = records(case)[buy["event_id"]]
    assert row["state"] == "matched" and row["quantity"] == 1
    assert case.service.group_rules.before_send(buy["event_id"])["allowed"]
    partial(case, identifier, 1)
    assert case.store.get("demand", identifier)["state"] == "completed"
    assert not case.service.group_rules.before_send(buy["event_id"])["allowed"]


def test_before_send_rejects_stale_remaining_but_uses_current_amount_for_native_reply(case):
    case.ingest(offer(case))
    run(case, 31)
    enable(case)
    buy = purchase(case, quantity=3)
    run(case, 300)
    row = records(case)[buy["event_id"]]
    assert row["state"] == "matched" and row["quantity"] == 3
    partial(case, row["demand_id"], 2)
    verdict = case.service.group_rules.before_send(buy["event_id"])
    assert not verdict["allowed"] and verdict["reason"] == "purchase_conditions_changed"
    case.spec["quantity"] = 1
    reply = case.event("有一台符合条件", sender="seller", quote_status="linked", quoted=buy)
    case.reply_matches.add(reply["event_id"])
    case.ingest(reply)
    verdict = case.service.group_rules.before_send(buy["event_id"])
    assert not verdict["allowed"] and verdict["state"] == "skipped" and verdict["record"]["reply_quantity"] == 1


def test_defaults_permissions_save_and_activation_are_separate(case):
    routes = settings(case)
    initial = routes[0]["settings"]
    assert initial["purchase_wait_minutes"] == 5 and initial["followup_hours"] == 12
    assert (initial["new_seller_gap_days"], initial["new_seller_last_day"]) == (3, 14)
    assert {initial[key] for key in ("matched_text", "empty_text", "new_seller_text")} and routes[0]["activation"] == {}
    payload = {"route": case.route, "settings": {**initial, "purchase_wait_minutes": 1}}
    assert write(case, "/settings", payload, headers={}).status_code == 403
    assert write(case, "/settings", {**payload, "_operator": {"id": "staff", "role": "operator"}}).status_code == 403
    assert write(case, "/settings", {**payload, "enabled": True}).status_code == 400
    assert write(case, "/settings", {**payload, "settings": {**initial, "work_start": "25:00"}}).status_code == 400
    for field in case.route:
        assert write(case, "/settings", {**payload, "route": {**case.route, field: "forged"}}).status_code == 403
    before = purchase(case)
    assert write(case, "/settings", payload).status_code == 200
    assert settings(case)[0]["activation"] == {}
    enable(case)
    after = purchase(case, "第二条求购", sender="other")
    assert run(case, 31)["later"]
    assert records(case)[after["event_id"]]["state"] == "waiting"
    run(case, 29)
    assert records(case)[after["event_id"]]["state"] == "empty"
    assert before["event_id"] not in records(case)
    assert settings(case)[1]["activation"] == {}
    assert not case.backend.queries and not case.messenger.sends


@pytest.mark.parametrize("value", [True, False])
def test_mention_setting_persists_without_activating_or_sending(case, value):
    initial = settings(case)[0]["settings"]
    assert initial["purchase_reply_mention"] is False
    payload = {"route": case.route, "settings": {**initial, "purchase_reply_mention": value}}
    assert write(case, "/settings", payload).status_code == 200
    current = settings(case)[0]
    assert current["settings"]["purchase_reply_mention"] is value
    assert current["activation"] == {} and current["records"] == []
    assert not case.messenger.sends


@pytest.mark.parametrize("value", ["true", "false", 1, 0, None, []])
def test_mention_setting_rejects_nonboolean_values(case, value):
    initial = settings(case)[0]["settings"]
    assert write(case, "/settings", {"route": case.route,
        "settings": {**initial, "purchase_reply_mention": value}}).status_code == 400
    assert settings(case)[0]["settings"] == initial


def test_legacy_saved_settings_default_to_no_mention_without_read_side_writes(case):
    initial = settings(case)[0]["settings"]
    legacy = {field: value for field, value in initial.items() if field != "purchase_reply_mention"}
    rules = case.service.group_rules
    key = rules._authorize(case.route)
    saved = case.store.put(rules.settings_kind, key, {"settings": legacy, "operator": "legacy-admin"})
    assert settings(case)[0]["settings"]["purchase_reply_mention"] is False
    assert case.store.get(rules.settings_kind, key) == saved
    assert write(case, "/settings", {"route": case.route, "settings": legacy}).status_code == 200
    assert settings(case)[0]["settings"]["purchase_reply_mention"] is False


def test_default_wait_same_seller_sources_and_pending_batch_quote(case):
    enable(case)
    one = purchase(case, "第一条求购")
    case.clock.advance(1)
    two = purchase(case, "第二条求购")
    run(case, 31)
    bad = case.event("有货", sender="seller", quote_status="linked", quoted=two, binding="other-binding")
    case.reply_matches.add(bad["event_id"])
    case.ingest(bad)
    run(case, 267)
    assert records(case)[one["event_id"]]["state"] == "waiting"
    reply = case.event("有符合条件的货", sender="seller", quote_status="linked", quoted=one)
    case.reply_matches.add(reply["event_id"])
    accepted = case.ingest(reply)
    run(case, 1)
    snapshot = records(case)
    assert snapshot[one["event_id"]]["state"] == "skipped"
    assert snapshot[one["event_id"]]["reply"]["event_id"] == reply["event_id"]
    assert case.store.get("batch", accepted["batch_id"])["state"] == "waiting"
    run(case, 31)
    assert records(case)[two["event_id"]]["state"] == "empty"
    assert not case.messenger.sends


@pytest.mark.parametrize(("availability", "complete", "spec", "verdict"), [
    ("sellable", True, {"model": "15 Pro", "capacity": "256G", "quantity": 3}, "matched"),
    ("off_shelf", True, {}, "empty"),
    ("sellable", True, {"model": "15 Pro", "capacity": "512G", "quantity": 3}, "empty"),
    ("sellable", True, {"model": "15 Pro"}, "unknown"),
    ("sellable", False, {}, "unknown"),
])
def test_uses_only_scoped_rechecked_originals_and_reloads_late_replies(case, availability, complete, spec, verdict):
    case.availability, case.covered, case.spec = availability, complete, spec
    original = offer(case)
    case.ingest(original)
    run(case, 31)
    enable(case)
    buy = purchase(case)
    run(case, 300)
    record = records(case)[buy["event_id"]]
    assert record["state"] == verdict
    if verdict == "matched":
        candidate, = record["matches"]
        assert candidate["event_id"] == original["event_id"] and candidate["occurred_at"] < buy["occurred_at"]
        assert candidate["short_link"] and candidate["text"] and candidate["product_id"] == "fixture-product"
        reply = case.event("有货", sender="seller", quote_status="linked", quoted=buy)
        case.reply_matches.add(reply["event_id"])
        case.ingest(reply)
        result = case.service.group_rules.before_send(buy["event_id"])
        assert result["state"] == "skipped" and not result["allowed"]
        assert records(case)[buy["event_id"]]["reply"]["event_id"] == reply["event_id"]
    restart_before = records(case)
    case.start(reminders=False)
    assert case.ingest(buy)["duplicate"]
    run(case, 1)
    assert records(case) == restart_before
    assert not case.backend.queries and not case.messenger.sends


def test_work_hours_only_gate_automatic_send_and_allow_manual_notice(case):
    case.clock.now = datetime(2026, 11, 13, 0, 30, tzinfo=timezone.utc).timestamp()
    enable(case)
    buy = purchase(case)
    run(case, 300)
    assert records(case)[buy["event_id"]]["state"] == "empty"
    assert not case.service.group_rules.before_send(buy["event_id"])["allowed"]
    bridge = case.client.application.extensions["workbench_bridge"]
    route = GroupRoute(**case.route, name="Synthetic rules group", operators=frozenset({case.settings.operator_id}), members=())
    channel = OfflineGroupChannel([route])
    bridge.group_sends = GroupSendService(bridge.management, case.settings.scope, channel)
    result = case.client.post(posting.BRIDGE + "/group-sends", headers=case.csrf, json={**case.route,
        "request_id": str(uuid4()), "kind": "group_notice", "text": "synthetic manual notice"})
    assert result.status_code == 200 and result.json["status"] == "submitted"
    assert len(channel.calls) == 1 and not case.messenger.sends
    case.clock.now = datetime(2026, 11, 13, 1, tzinfo=timezone.utc).timestamp()
    assert case.service.group_rules.before_send(buy["event_id"])["allowed"]
    case.clock.now = datetime(2026, 11, 13, 13, tzinfo=timezone.utc).timestamp()
    assert not case.service.group_rules.before_send(buy["event_id"])["allowed"]
    assert records(case)[buy["event_id"]]["state"] == "empty"


def test_wrong_quote_policy_reactivation_and_current_conditions(case):
    enable(case)
    buy = purchase(case)
    for text, source in [("收到", {"quote_status": "linked", "quoted": buy}),
                         ("有货", {"quote_status": "none"}),
                         ("有货", {"quote_status": "linked", "quoted": {"message_id": "unrelated"}}),
                         ("有货", {"quote_status": "linked", "quoted": buy, "account": "wrong-account"})]:
        reply = case.event(text, sender="seller", **source)
        case.reply_matches.add(reply["event_id"])
        case.ingest(reply)
    run(case, 300)
    row = records(case)[buy["event_id"]]
    assert row["state"] == "empty" and not row.get("reply")
    demand = case.store.get("demand", row["demand_id"])
    case.store.put("demand", demand["id"], {**demand, "condition_version": 2, "filters": {"model": "16 Pro"}})
    assert case.service.group_rules.before_send(buy["event_id"])["reason"] == "purchase_conditions_changed"
    enable(case, enabled=False)
    enable(case)
    assert case.service.group_rules.before_send(buy["event_id"])["reason"] == "activation_changed"
    assert case.ingest(buy)["duplicate"]
    run(case, 1)
    assert records(case)[buy["event_id"]] == row


def test_explicit_latest_purchase_supersedes_old_source_without_replay(case):
    enable(case)
    first = purchase(case)
    run(case, 300)
    original = records(case)[first["event_id"]]
    event = case.event("更新明确求购")
    case.recognizer.plans["更新明确求购"] = [{"intent": "buy", "demand_id": original["demand_id"],
        "filters": {"model": "16 Pro", "capacity": "256G"}, "quantity": 1}]
    case.ingest(event)
    run(case, 31)
    assert case.service.group_rules.before_send(first["event_id"])["reason"] == "purchase_source_no_longer_effective"
    assert records(case)[event["event_id"]]["state"] == "waiting"
    delayed = case.event("迟到的旧来源", occurred_at=event["occurred_at"] - 1)
    case.recognizer.plans["迟到的旧来源"] = [{"intent": "buy", "demand_id": original["demand_id"],
        "filters": {"model": "15 Pro"}, "quantity": 1}]
    case.ingest(delayed)
    run(case, 269)
    assert delayed["event_id"] not in records(case)
    assert records(case)[event["event_id"]]["filters"]["model"] == "16 Pro"


def test_unreadable_stock_and_noncovered_other_route_are_unknown(case):
    def unavailable(*args):
        raise TimeoutError("offline fixture")

    case.service.group_rules.catalog = unavailable
    enable(case)
    enable(case, case.other)
    buy = purchase(case)
    other = purchase(case, "异群独立求购", group=case.other["group_id"])
    run(case, 300)
    snapshot = records(case)
    assert snapshot[buy["event_id"]]["reason"] == "group_post_read_failed"
    assert snapshot[other["event_id"]]["reason"] == "group_post_coverage_unavailable"
    assert {row["state"] for row in snapshot.values()} == {"unknown"}


def test_recommends_distinct_originals_and_linked_offer_can_skip(case):
    first = offer(case)
    case.ingest(first)
    run(case, 31)
    second = offer(case)
    case.ingest(second)
    run(case, 31)
    offroute = offer(case, group="R:unapproved-other")
    case.ingest(offroute)
    run(case, 31)
    enable(case)
    buy = purchase(case)
    run(case, 300)
    found = records(case)[buy["event_id"]]["matches"]
    assert [item["event_id"] for item in found] == [second["event_id"], first["event_id"]]
    assert len({item["product_id"] for item in found}) == 1
    linked = case.event("这件有货 " + found[0]["short_link"], sender="seller", quote_status="linked", quoted=buy)
    case.ingest(linked)
    result = case.service.group_rules.before_send(buy["event_id"])
    assert result["state"] == "skipped" and result["record"]["reply"]["source"] == "verified_group_product_link"


def test_connected_workbench_forwards_rules_and_enforces_local_role(connected):
    service = connected["original"].service
    route = {"scope": service.store.scope, "account_id": "receiver", "binding_id": "binding", "group_id": "R:offline"}
    service.group_rules = WeComGroupRules(service, [route])
    client = connected["client"]
    path = "/api/workbench/wecom-group-rules"
    entry, = client.get(path).json["routes"]
    values = {**entry["settings"], "followup_hours": 16}
    assert client.put(path + "/settings", headers=connected["csrf"], json={"route": route, "settings": values}).status_code == 200
    payload = {"route": route, "rule": "purchase_lookup", "enabled": True}
    assert client.put(path + "/activation", headers=connected["csrf"], json=payload).status_code == 200
    entry, = client.get(path).json["routes"]
    assert entry["settings"] == values
    assert entry["activation"]["purchase_lookup"]["operator"] == service.settings.operator_id + "/admin"
    operator = connected["application"].test_client()
    login = operator.post("/api/session", json={"username": "operator", "password": "demo-operator"})
    assert operator.get(path).status_code == 200
    assert operator.put(path + "/activation", headers={"X-CSRF-Token": login.json["csrf"]}, json=payload).status_code == 403


def test_alliance_work_windows_leave_sample_rules_and_other_groups_isolated(case, monkeypatch):
    from types import SimpleNamespace
    from middle_platform.wecom_group_whitelist import route_key

    production = {**case.other, "group_id": "R:production"}
    entries = [{"route": route, "active": True} for route in (case.route, case.other, production)]
    whitelist = SimpleNamespace(managed=True, snapshot=lambda: {"routes": entries},
                                routes=lambda: {route_key(entry["route"]): entry["route"] for entry in entries})
    monkeypatch.setattr(case.service, "group_whitelist", whitelist)
    monkeypatch.setattr(case.service, "alliance_recall", SimpleNamespace(status=lambda: {}), raising=False)
    rules = WeComGroupRules(case.service, test_inventory=SimpleNamespace(route=case.route))
    monkeypatch.setattr(case.service, "group_rules", rules)
    assert {entry["route"]["group_id"] for entry in settings(case) if entry.get("window_only")} == {
        case.other["group_id"], production["group_id"]}
    window = {"work_start": "09:00", "work_end": "23:00"}
    payload = {"route": case.other, "work_window": window, "expected_version": 0}
    assert write(case, "/settings", payload).json["settings"] == window
    assert rules._settings(route_key(case.other))["work_end"] == "23:00"
    assert rules._settings(route_key(production))["work_end"] == rules._settings(route_key(case.route))["work_end"] == "21:00"
    assert write(case, "/settings", payload).status_code == 409
    assert write(case, "/activation", {"route": case.other, "rule": "purchase_lookup", "enabled": True}).status_code == 403
    entries[1]["active"] = False
    assert write(case, "/settings", {**payload, "expected_version": 1}).status_code == 403


def test_admin_rules_page_smoke():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'synthetic', account_id: 'receiver', binding_id: 'binding', group_id: 'R:sample'};
const settings = {purchase_wait_minutes: 5, followup_hours: 12, new_seller_gap_days: 3, new_seller_last_day: 14,
  work_start: '09:00', work_end: '21:00', purchase_reply_mention: false, matched_text: 'matched', empty_text: 'empty', new_seller_text: 'seller'};
const calls = [];
let quoteReply;
let currentSettings = {...settings};
let settingsVersion = 2;
const replyModes = {matched: 'inherit', empty: 'override', new_seller: 'inherit'};
const replyText = () => Object.fromEntries(Object.entries(replyModes).map(([branch, mode]) => [branch, {
  mode, source: mode === 'inherit' ? 'global_default' : 'group_override', text: currentSettings[branch + '_text'],
  saved_text: currentSettings[branch + '_text'], global_version: 3, group_version: settingsVersion}]));
const ctx = {ui: {}, state: {}, session: {role: 'admin', operator: 'admin'}, escape: String, icon: () => '', badge: String,
  formatTime: String, render() {}, toast() {}, api: async (path, options) => {
    calls.push([path, options]);
    if (path.endsWith('/settings')) {
      currentSettings = {...options.body.settings};
      settingsVersion += 1;
      return {route, settings: currentSettings, settings_version: settingsVersion, global_reply_version: 3, reply_text: replyText()};
    }
    if (path.endsWith('/activation')) return {route, activation: {purchase_lookup: {enabled: true, activated_at: 123}}};
    return {rules: ['purchase_lookup'], routes: [{route, settings: currentSettings, settings_version: settingsVersion,
      global_reply_version: 3, reply_text: replyText(), activation: {}, inventory_source: 'group-test-csv',
      records: [{event_id: 'native-event', message_id: 'message', state: 'unknown', reason: 'coverage'},
        {event_id: 'purchase-event', message_id: 'original-purchase', state: 'matched', reason: 'confirmed_group_posts',
          test_quote_reply: quoteReply,
          reply_preview: {quote: {message_id: 'original-purchase', text: '求购 iPhone 15 Pro'}, text: '【样本库存】本群有匹配'}}]}]};
  }};
const render = () => renderAdminPage('policies', ctx);
const action = (name, element = {}) => handleAdminAction(name, {dataset: {}, ...element}, ctx);
assert.match(render(), /企微授权群规则/);
await action('admin-wecom-rules-read');
assert.match(render(), /未知 \/ 待核实/);
assert.match(render(), /native-event/);
assert.match(render(), /CSV 演练 · 未发送/);
assert.match(render(), /引用求购原消息 original-purchase/);
assert.match(render(), /求购 iPhone 15 Pro/);
assert.match(render(), /本群有匹配/);
assert.match(render(), /引用回复时是否 @ 求购人/);
assert.match(render(), /选是：先引用回复/);
assert.match(render(), /继承全局默认/);
assert.match(render(), /群参数 v2/);
quoteReply = {status: 'local_echo_confirmed', reason: 'native_quote_local_echo_not_delivered', updated_at: 130,
  submission: {state: 'unknown', proof_level: 'none'}, local_echo: {status: 'confirmed', message_id: '840001', observed_at: 129}};
await action('admin-wecom-rules-read');
assert.match(render(), /发送账号已回传 · 收件未核实/);
assert.match(render(), /原接口回执：结果待核实/);
assert.match(render(), /发送账号原生回传消息：840001/);
assert.match(render(), /对方是否收到、是否已读：尚未核实/);
quoteReply = {status: 'partial', operation: 'native_quote_then_mention', updated_at: 130,
  submission: {state: 'partial', proof_level: 'submission'},
  steps: {quote: {state: 'submitted', reason: ''}, mention: {state: 'unknown', reason: 'native_mention_submission_unknown'}}};
await action('admin-wecom-rules-read');
assert.match(render(), /部分完成 · 查看分步结果/);
assert.match(render(), /引用回复：已提交 · 未验证送达/);
assert.match(render(), /@ 求购人：结果待核实 · 不重试/);
await action('admin-input', {dataset: {draft: 'wecom-rules'}, name: 'purchase_wait_minutes', value: '7'});
await action('admin-input', {dataset: {draft: 'wecom-rules'}, name: 'purchase_reply_mention', value: 'true'});
await action('admin-wecom-rules-save', {closest: () => ({reportValidity: () => true})});
assert.deepEqual(calls.at(-1)[1].body, {route, settings: {...settings, purchase_wait_minutes: 7, purchase_reply_mention: true},
  reply_modes: replyModes, expected_version: 2, expected_global_version: 3});
assert.match(render(), /群参数 v3/);
await action('admin-wecom-rules-activate', {dataset: {rule: 'purchase_lookup', enabled: 'true'}});
assert.deepEqual(calls.at(-1)[1].body, {route, rule: 'purchase_lookup', enabled: true});
assert.match(render(), /已启用/);
await action('admin-input', {dataset: {draft: 'wecom-rules'}, name: 'purchase_reply_mention', value: 'false'});
await action('admin-wecom-rules-save', {closest: () => ({reportValidity: () => true})});
assert.equal(calls.at(-1)[1].body.settings.purchase_reply_mention, false);
assert.equal(calls.at(-1)[1].body.expected_version, 3);
ctx.session = {role: 'operator', operator: 'staff'};
await action('admin-wecom-rules-read');
assert.doesNotMatch(render(), /data-action="admin-wecom-rules-save"/);
assert.match(render(), /name="purchase_reply_mention"[^>]*disabled/);
ctx.session = {role: 'admin', operator: 'admin'};
const windowEntry = {route: {...route, group_id: 'R:other'}, name: '独立测试群', window_only: true,
  settings: {work_start: '09:00', work_end: '21:00'}, settings_version: 0};
ctx.api = async (path, options) => {
  if (!options) return {rules: ['purchase_lookup'], routes: [windowEntry]};
  calls.push([path, options]);
  return {...windowEntry, settings: options.body.work_window, settings_version: 1};
};
await action('admin-wecom-rules-read');
assert.match(render(), /独立测试群/);
assert.doesNotMatch(render(), /name="purchase_wait_minutes"|data-action="admin-wecom-rules-activate"/);
await action('admin-input', {dataset: {draft: 'wecom-rules'}, name: 'work_end', value: '23:00'});
await action('admin-wecom-rules-save', {closest: () => ({reportValidity: () => true})});
assert.deepEqual(calls.at(-1)[1].body, {route: windowEntry.route, expected_version: 0, work_window: {work_start: '09:00', work_end: '23:00'}});
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_admin_rules_page_shows_both_native_steps_and_partial_completion():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'synthetic', account_id: 'receiver', binding_id: 'binding', group_id: 'R:sample'};
const settings = {purchase_wait_minutes: 5, followup_hours: 12, new_seller_gap_days: 3, new_seller_last_day: 14,
  work_start: '09:00', work_end: '21:00', matched_text: 'matched', empty_text: 'empty', new_seller_text: 'seller'};
const reply = {status: 'partial', reason: 'native_quote_submitted_mention_unknown', steps: {
  quote: {state: 'submitted', reason: ''}, mention: {state: 'unknown', reason: '<unsafe>&'}}};
const ctx = {ui: {}, state: {}, session: {role: 'admin', operator: 'admin'},
  escape: text => text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
  icon: () => '', badge: String, formatTime: String, render() {}, toast() {}, api: async () => ({routes: [{
    route, settings, activation: {}, records: [{event_id: 'purchase', message_id: 'original', state: 'empty',
      reply_preview: {operation: 'native_quote_then_mention', source: 'group_message',
        quote: {message_id: 'original', sender_id: 'original-author', text: '求购'}, text: '无匹配'}, test_quote_reply: reply}]}]})};
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const render = () => renderAdminPage('policies', ctx);
assert.match(render(), /群内商家自报货源 · 部分完成 · 查看分步结果/);
assert.match(render(), /引用回复：已提交 · 未验证送达/);
assert.match(render(), /@ 求购人：结果待核实 · 不重试/);
assert.match(render(), /引用后单独 @ 原求购人 original-author/);
assert.match(render(), /引用求购原消息 original/);
assert.match(render(), /&lt;unsafe&gt;&amp;/);
assert.doesNotMatch(render(), /<unsafe>/);
reply.status = 'submitted';
reply.steps.mention = {state: 'submitted', reason: ''};
assert.match(render(), /@ 求购人：已提交 · 未验证送达/);
assert.match(render(), /引用与 @ 已提交 · 未验证送达/);
assert.doesNotMatch(render(), /部分完成 · 查看分步结果/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
