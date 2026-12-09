"""First purchase replies through the existing offline runner and review API."""

from datetime import datetime, timezone
from pathlib import Path
from subprocess import run as run_command

import pytest

from middle_platform.wecom_group_outbound import OfflineWeComChannel
from tests import test_group_posting_compliance as posting
from tests.test_workbench_group_product_posts import LINK, offer
from tests.test_workbench_reply_configuration import BRIDGE_PATH as CONFIGURATION_PATH
from tests.test_workbench_wecom_group_rules import case, enable, offline, purchase, records, run, settings, write


@pytest.fixture
def replies(case, monkeypatch):
    case.roster = [{"merchant_id": "buyer", "member_id": "buyer", "current": True, "verified": True,
                   "mentionable": True}]
    case.capabilities = ["native_mention_and_quote", "native_quote"]
    case.channel_route = case.route
    case.channel = OfflineWeComChannel(
        lambda route: {"route": case.channel_route, "operations": case.capabilities},
        lambda route: {"route": case.channel_route, "members": case.roster},
    )
    factory = posting.TradeService
    monkeypatch.setattr(posting, "TradeService", lambda *args, **kwargs: factory(
        *args, **kwargs, group_rule_outbound=case.channel))
    case.start(reminders=False)
    return case


def review(case, buy):
    return records(case)[buy["event_id"]]["first_reply"]


def adjudicate(case, buy):
    case.clock.advance(300)
    case.service.group_rules.run()
    assert records(case)[buy["event_id"]]["state"] in ("matched", "empty")


def originals_for(case, product_ids):
    products = {}
    read = case.service.group_product_posts.evidence.reader
    catalog = case.service.group_rules.catalog
    case.service.group_product_posts.evidence.reader = lambda key: {**read(key), "product_id": products[key["event_id"]]}

    def specifications(route, posts):
        result = catalog(route, posts)
        for event_id, product in result["products"].items():
            product["product_id"] = products[event_id]
        return result

    case.service.group_rules.catalog = specifications
    originals = []
    for index, product in enumerate(product_ids):
        original = offer(case, text=f"  出售 15 Pro 256G #{index}\n合成原文 {LINK}  ")
        products[original["event_id"]] = product
        originals.append(original)
        case.ingest(original)
        run(case, 31)
    return originals


def test_product_evidence_keeps_originals_but_quotes_only_the_purchase(replies):
    case = replies
    originals = originals_for(case, ("older-fourth", "third", "second", "latest", "latest"))
    enable(case)
    buy = purchase(case)
    run(case, 299)
    assert not case.channel.calls
    run(case, 1)
    record = records(case)[buy["event_id"]]
    assert record["state"] == "matched"
    assert {match["event_id"]: match["text"] for match in record["matches"]} == {
        original["event_id"]: original["content"]["text"] for original in originals}
    assert len({match["product_id"] for match in record["matches"]}) == 4
    action, = case.channel.calls
    assert action["route"] == case.route and action["operation"] == "native_quote"
    assert action["quote"]["event_id"] == buy["event_id"] and action["quote"]["message_id"] == buy["message_id"]
    assert action["quote"]["text"] == buy["content"]["text"] and LINK not in action["text"]
    assert action["text"] == settings(case)[0]["settings"]["matched_text"]
    assert [item["status"] for item in review(case, buy)["actions"]] == ["submitted"]
    assert not case.messenger.sends


def test_empty_is_one_quote_without_ack_even_after_restart(replies):
    case = replies
    values = {**settings(case)[0]["settings"], "empty_text": "仅离线：没有符合条件的本群商品"}
    assert write(case, "/settings", {"route": case.route, "settings": values}).status_code == 200
    enable(case)
    buy = purchase(case)
    run(case, 300)
    action, = case.channel.calls
    assert action["operation"] == "native_quote" and action["mention_member_ids"] == []
    assert action["text"] == values["empty_text"] and action["quote"]["event_id"] == buy["event_id"]
    assert action["quote"]["message_id"] == buy["message_id"]
    assert review(case, buy)["actions"][0]["status"] == "submitted"
    case.start(reminders=False)
    case.ingest(buy)
    run(case, 600)
    assert case.channel.calls == [action] and not case.messenger.sends


@pytest.mark.parametrize("recovered_source", ["purchase", "offer"])
def test_recovered_source_still_matches_but_never_sends_a_native_quote(replies, recovered_source):
    case = replies
    original = offer(case)
    if recovered_source == "offer":
        original["delivery_mode"] = "recovery"
    case.ingest(original)
    run(case, 31)
    enable(case)
    buy = purchase(case, **({"delivery_mode": "recovery"} if recovered_source == "purchase" else {}))
    run(case, 300)
    record = records(case)[buy["event_id"]]
    assert record["state"] == "matched"
    assert [entry["event_id"] for entry in record["matches"]] == [original["event_id"]]
    result, = review(case, buy)["actions"]
    assert (result["status"], result["reason"]) == ("not_sent", "wecom_recovery_no_send")
    assert not case.channel.calls and not case.messenger.sends


@pytest.mark.parametrize("blocked", ["capability", "route", "duplicate_member", "late_reply", "remaining", "activation",
                                    "stale_empty", "stale_product", "paused", "global"])
def test_keeps_unsafe_results_out_of_channel(replies, blocked):
    case = replies
    if blocked == "stale_product":
        case.ingest(offer(case))
        run(case, 31)
    enable(case)
    buy = purchase(case, quantity=2)
    run(case, 31)
    adjudicate(case, buy)
    if blocked == "capability":
        case.capabilities = ["native_mention_and_quote"]
    elif blocked == "route":
        case.channel_route = case.other
    elif blocked == "duplicate_member":
        case.roster.append({**case.roster[0], "member_id": "duplicate"})
    elif blocked == "late_reply":
        event = case.event("有符合条件的合成商品", sender="seller", quote_status="linked", quoted=buy)
        case.reply_matches.add(event["event_id"])
        accepted = case.ingest(event)
        assert case.store.get("batch", accepted["batch_id"])["state"] == "waiting"
    elif blocked == "remaining":
        row = records(case)[buy["event_id"]]
        demand = case.store.get("demand", row["demand_id"])
        case.store.put("demand", demand["id"], {**demand, "state": "partial", "completed_quantity": 1})
    elif blocked == "activation":
        clock = case.clock.now
        enable(case, enabled=False)
        enable(case)
        case.clock.now = clock
    elif blocked == "stale_empty":
        case.ingest(offer(case))
    elif blocked == "stale_product":
        case.availability = "off_shelf"
    elif blocked == "paused":
        bridge = case.client.application.extensions["workbench_bridge"]
        bridge.management.put("control", "fixture-pause", {"scope_type": "global", "scope_id": "all", "paused": True})
    else:
        case.start(reminders=False, send_enabled=False)
    run(case, 31 if blocked == "stale_empty" else 0)
    assert not case.channel.calls and not case.messenger.sends
    assert review(case, buy)["status"] == "not_sent"


def test_rechecks_late_accepted_reply_after_first_qualification(replies):
    case = replies
    originals_for(case, ("older", "newer"))
    enable(case)
    buy = purchase(case)

    capability = case.channel.capabilities

    def incoming(route):
        event = case.event("有符合条件的合成货", sender="seller", quote_status="linked", quoted=buy)
        case.reply_matches.add(event["event_id"])
        accepted = case.service.ingest(event)
        assert case.store.get("batch", accepted["batch_id"])["state"] == "waiting"
        return capability(route)

    case.channel.capabilities = incoming
    run(case, 300)
    assert not case.channel.calls
    row = records(case)[buy["event_id"]]
    assert row["state"] == "skipped" and row["reason"] == "verified_native_reply"
    action, = row["first_reply"]["actions"]
    assert (action["status"], action["reason"]) == ("not_sent", "verified_native_reply")


@pytest.mark.parametrize("branch", ["matched", "empty"])
@pytest.mark.parametrize("quote,mention", [(True, True), (True, False), (False, True), (False, False)])
def test_first_lookup_uses_independent_segments_and_stable_buyer(replies, branch, quote, mention):
    case = replies
    case.capabilities.append("native_mention")
    if branch == "matched":
        case.ingest(offer(case))
        run(case, 31)
    scenario = "purchase_first_" + branch
    config = case.service.reply_configuration
    entry = config.snapshot(scenario)["global"]
    saved = config.save({"scenario": scenario, "route": None, "expected_version": entry["version"],
        "expected_global_version": entry["version"], "modes": {}, "variables": {"片段": "@other {字面}"},
        "values": {"quote_enabled": quote, "mention_enabled": mention, "quote_text": "引用 {片段}",
                   "mention_text": "艾特 {原消息内容}"}}, "synthetic-admin")
    assert saved["global"]["effective"]["sources"]["quote_text"] == "global_default"
    enable(case)
    buy = purchase(case)
    run(case, 300)
    row = records(case)[buy["event_id"]]
    assert row["state"] == branch
    result = row["first_reply"]
    assert [action["operation"] for action in case.channel.calls] == [name for name, enabled in (
        ("native_quote", quote), ("native_mention", mention)) if enabled]
    for action in case.channel.calls:
        assert action["quote"]["message_id"] == buy["message_id"]
        if action["operation"] == "native_quote":
            assert action["text"] == "引用 @other {字面}" and not action["mention_member_ids"]
        else:
            assert action["text"] == "艾特 " + buy["content"]["text"] and action["mention_member_ids"] == [buy["sender_id"]]
    for name, enabled in (("quote", quote), ("mention", mention)):
        assert result["steps"][name]["state"] == ("submitted" if enabled else "not_sent")
        if not enabled:
            assert result["steps"][name]["reason"] == "configured_disabled"


@pytest.mark.parametrize("field,copy,variables,variable", [
    ("quote_text", "保证有货，现有99台，可直接下单", {}, None),
    ("mention_text", "{承诺}", {"承诺": "保证有货，现有99台，可直接下单"}, "承诺"),
    ("quote_text", "现有９９台", {}, None),
    ("quote_text", "请访问 https://example.test", {}, None),
    ("mention_text", "可{短句}", {"短句": "直接下单"}, None),
    ("quote_text", "可{other_result}直接下单", {}, None),
])
def test_first_lookup_rejects_operator_stock_claims_after_inheritance(replies, field, copy, variables, variable):
    case = replies
    case.capabilities.append("native_mention")
    scenario = "purchase_first_empty"
    initial = case.client.get(CONFIGURATION_PATH).json["scenarios"][scenario]
    group = next(item for item in initial["routes"] if item["route"] == case.route)
    enabled = field.replace("_text", "_enabled")
    other = "mention_text" if field == "quote_text" else "quote_text"
    global_draft = {"scenario": scenario, "route": None, "modes": {}, "expected_version": initial["global"]["version"],
        "expected_global_version": initial["global"]["version"], "variables": {**variables, "提示": "@普通文本 {原样}"},
        "values": {"quote_enabled": True, "mention_enabled": True, field: copy, other: "{提示} {原消息内容}"}}
    error = {"field": field, "reason": "unverified_inventory_claim"}
    if variable:
        error["variable"] = variable
    preview = case.client.post(CONFIGURATION_PATH + "/preview", headers=case.csrf, json=global_draft)
    assert preview.status_code == 200 and preview.json["scenario"] == scenario
    assert not preview.json["valid"] and preview.json["errors"] == [error]
    rejected = case.client.put(CONFIGURATION_PATH, headers=case.csrf, json=global_draft)
    assert rejected.status_code == 400 and scenario in rejected.text and field in rejected.text

    disabled = {**global_draft, "values": {**global_draft["values"], enabled: False}}
    saved = case.client.put(CONFIGURATION_PATH, headers=case.csrf, json=disabled)
    assert saved.status_code == 200, saved.json
    group_draft = {"scenario": scenario, "route": case.route, "expected_version": group["version"],
        "expected_global_version": saved.json["global"]["version"], "values": {**group["values"], enabled: True},
        "modes": {key: "override" if key == enabled else "inherit" for key in group["values"]}}
    preview = case.client.post(CONFIGURATION_PATH + "/preview", headers=case.csrf, json=group_draft)
    assert preview.status_code == 200 and preview.json["errors"] == [error]
    assert preview.json["sources"][field] == "global_default"
    assert case.client.put(CONFIGURATION_PATH, headers=case.csrf, json=group_draft).status_code == 400

    enable(case)
    safe = purchase(case, "求购合成手机 2台 " + LINK)
    run(case, 300)
    assert records(case)[safe["event_id"]]["state"] == "empty"
    action, = case.channel.calls
    assert action["text"] == "@普通文本 {原样} " + safe["content"]["text"]
    assert action["mention_member_ids"] == ([safe["sender_id"]] if other == "mention_text" else [])

    config = case.service.reply_configuration
    group_key = config._key(case.route, scenario)
    case.store.put(config.kind, group_key, {key: group_draft[key] for key in ("scenario", "route", "values", "modes")})
    blocked = purchase(case, "求购另一台合成手机")
    run(case, 300)
    row = records(case)[blocked["event_id"]]
    assert row["state"] == "empty" and row["demand_id"]
    assert row["first_reply"]["status"] == "not_sent"
    assert row["first_reply"]["reply_plan"]["errors"] == [error]
    assert case.channel.calls == [action] and not case.messenger.sends


@pytest.mark.parametrize("state", ["unknown", "skipped", "historical", "unverified"])
def test_never_plans_ineligible_results(replies, state):
    case = replies
    enable(case)
    if state == "unknown":
        case.covered = False
    buy = purchase(case, **({"quote_status": None} if state == "unverified" else {}))
    run(case, 31)
    if state == "skipped":
        event = case.event("有符合条件的合成商品", sender="seller", quote_status="linked", quoted=buy)
        case.reply_matches.add(event["event_id"])
        case.ingest(event)
    if state == "historical":
        adjudicate(case, buy)
        kind = case.service.group_rules.decision_kind
        row = case.store.get(kind, buy["event_id"])
        del row["first_reply_gate"]
        case.store.put(kind, row["event_id"], row)
    run(case, 300)
    row = records(case)[buy["event_id"]]
    assert row["state"] == {"unverified": "unknown", "historical": "empty"}.get(state, state)
    assert "first_reply" not in row and not case.channel.calls and not case.messenger.sends


@pytest.mark.parametrize("at_decision", [True, False])
def test_silence_is_terminal_at_decision_or_attempt(replies, at_decision):
    case = replies
    if at_decision:
        case.clock.now = datetime(2026, 11, 13, 0, 30, tzinfo=timezone.utc).timestamp()
    enable(case)
    buy = purchase(case)
    run(case, 31)
    adjudicate(case, buy)
    if not at_decision:
        case.clock.now = datetime(2026, 11, 13, 13, tzinfo=timezone.utc).timestamp()
    run(case)
    assert review(case, buy)["reason"] == ("silent_at_decision" if at_decision else "silent_at_attempt")
    case.start(reminders=False)
    case.clock.now = datetime(2026, 11, 14, 2, tzinfo=timezone.utc).timestamp()
    run(case)
    assert not case.channel.calls and review(case, buy)["status"] == "not_sent"


@pytest.mark.parametrize("outcome", ["failed", "unknown", "mismatched"])
def test_receipt_uncertainty_is_not_retried_or_treated_as_delivered(replies, outcome):
    case = replies

    def respond(action):
        if outcome == "unknown":
            raise TimeoutError("unverified details")
        return {"action": action if outcome == "failed" else {**action, "route": case.other},
                "status": "failed" if outcome == "failed" else "submitted", "receipt_id": "offline-result",
                "untrusted_detail": "never expose this"}

    case.channel.respond = respond
    enable(case)
    buy = purchase(case)
    run(case, 300)
    case.start(reminders=False)
    run(case, 301)
    assert len(case.channel.calls) == 1
    entry, = review(case, buy)["actions"]
    assert entry["status"] == ("failed" if outcome == "failed" else "unknown")
    assert "unverified details" not in str(entry) and "never expose this" not in str(entry)


def test_interrupted_attempt_stays_reserved_after_restart(replies):
    case = replies
    enable(case)
    buy = purchase(case)
    run(case, 31)
    adjudicate(case, buy)

    def interrupted(action):
        raise KeyboardInterrupt

    case.channel.respond = interrupted
    with pytest.raises(KeyboardInterrupt):
        case.service.group_replies.run()
    case.start(reminders=False)
    run(case)
    assert len(case.channel.calls) == 1
    assert review(case, buy)["actions"][0]["status"] == "unknown"


def test_admin_first_reply_review_smoke():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'offline', account_id: 'receiver', binding_id: 'binding', group_id: 'R:sample'};
const settings = {purchase_wait_minutes: 5, followup_hours: 12, new_seller_gap_days: 3, new_seller_last_day: 14,
  work_start: '09:00', work_end: '21:00', matched_text: 'matched', empty_text: 'empty', new_seller_text: 'seller'};
const ctx = {ui: {}, state: {}, session: {role: 'operator', operator: 'staff'}, escape: String, icon: () => '', badge: String,
  formatTime: String, render() {}, toast() {}, api: async () => ({rules: ['purchase_lookup'], routes: [{route, settings,
    activation: {}, records: [{state: 'empty', first_reply: {status: 'not_sent', reason: 'silent_at_decision', actions: []}},
      {state: 'matched', first_reply: {status: 'mixed', actions: [{status: 'submitted', receipt_id: 'offline-receipt'},
        {status: 'unknown', reason: 'offline_receipt_unverified'}]}}]}]})};
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const page = renderAdminPage('policies', ctx);
assert.match(page, /静默未发/);
assert.match(page, /已提交（离线回执）/);
assert.match(page, /offline-receipt/);
assert.match(page, /待核实/);
assert.doesNotMatch(page, /data-action="admin-wecom-rules-save"/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
