"""Offline native S09 acceptance through the authenticated workbench and trade runner."""

import json
from dataclasses import replace
from datetime import datetime, timedelta
from subprocess import run as run_command

import pytest

from middle_platform.wecom_group_outbound import OfflineWeComChannel
from middle_platform.wecom_group_rules import BEIJING
from middle_platform.wecom_purchase_followup import CATEGORY, CHANGE_KIND, PREFIX, SOURCE_KIND, complete_submission, is_followup
from tests import test_group_posting_compliance as posting
from tests.test_workbench_group_product_posts import offer
from tests.test_workbench_wecom_group_rules import case, enable, offline, purchase, records, run


@pytest.fixture
def followup(case, monkeypatch):
    case.channel = OfflineWeComChannel(lambda route: {"route": route, "operations": ["native_quote", "native_mention"]},
        lambda route: {"route": route, "members": [{"member_id": "buyer", "merchant_id": "buyer",
            "current": True, "verified": True, "mentionable": True}]})
    factory = posting.TradeService
    monkeypatch.setattr(posting, "TradeService", lambda *args, **kwargs: factory(*args, **kwargs,
        group_rule_outbound=case.channel, purchase_followup_enabled=True))
    case.start(reminders=False, aggregate_seconds=5)
    case.spec["price"] = 2900
    case.ingest(offer(case))
    run(case, 31)
    enable(case, rule=CATEGORY)
    enable(case)
    return case


def configure(case, *, quote=True, mention=True, quote_text="跟进 {原消息内容}", mention_text="提示 {短句}"):
    path = posting.BRIDGE + "/wecom-reply-configuration"
    snapshot = case.client.get(path).json["scenarios"][CATEGORY]
    response = case.client.put(path, headers=case.csrf, json={"scenario": CATEGORY, "route": None, "modes": {},
        "expected_version": snapshot["global"]["version"], "expected_global_version": snapshot["global"]["version"],
        "values": {"quote_enabled": quote, "mention_enabled": mention, "quote_text": quote_text,
                   "mention_text": mention_text}, "variables": {"短句": "查货 {保留} @纯文字"}})
    assert response.status_code == 200, response.json


def initial(case):
    original = purchase(case)
    run(case, 300)
    row = records(case)[original["event_id"]]
    assert row["state"] == "matched" and row["first_reply"]["status"] == "submitted"
    baseline, = case.store.list(SOURCE_KIND)
    assert baseline["event_id"] == original["event_id"] and baseline["stock"]["price"] == 2900
    return original, row


def actions(case):
    return [action for action in case.store.actions() if is_followup(action)]


@pytest.mark.parametrize("quote,mention", [(True, True), (True, False), (False, True), (False, False)])
def test_native_original_target_price_drop_and_shared_quota(followup, quote, mention):
    original, row = initial(followup)
    configure(followup, quote=quote, mention=mention)
    followup.spec["price"] = 2810
    run(followup)
    configure(followup, quote=True, mention=True, mention_text="后存模板")
    run(followup, 5)
    demand = followup.store.get("demand", row["demand_id"])
    if not (quote or mention):
        assert not actions(followup) and demand["quota"] == {}
        assert followup.store.list(CHANGE_KIND)[0]["reason"] == "configured_disabled"
        assert followup.store.list(SOURCE_KIND)[0]["stock"]["price"] == 2900
        return
    action, = actions(followup)
    assert action["action_key"].startswith(PREFIX) and len(action["action_key"].removeprefix(PREFIX)) == 64
    assert action["state"] == "submitted", action
    assert followup.store.get("applied", action["action_key"])
    assert not demand["pending_notification"] and list(demand["quota"].values()) == [1]
    assert demand["notified_tokens"] == action["payload"]["entries"][0]["tokens"]
    assert followup.store.list(SOURCE_KIND)[0]["stock"]["price"] == 2810
    calls = followup.channel.calls[1:]
    assert len(calls) == quote + mention
    assert all(call["quote"]["event_id"] == original["event_id"] for call in calls)
    if mention:
        assert calls[-1]["mention_member_ids"] == [original["sender_id"]]
        assert calls[-1]["text"] == "提示 查货 {保留} @纯文字"
    assert not followup.messenger.sends
    run(followup, 30)
    assert actions(followup) == [action]


@pytest.mark.parametrize("change", ["higher_price", "version_only", "restored", "reentry", "incomplete", "late_reply", "paused", "activation"])
def test_nonqualifying_observations_do_not_send(followup, change):
    original, row = initial(followup)
    configure(followup)
    if change == "higher_price":
        followup.spec["price"] += 100
    elif change == "version_only":
        followup.spec["version"] = 42
    elif change == "restored":
        followup.spec["quantity"] -= 1
        run(followup, 10)
        followup.spec["quantity"] += 1
    elif change == "reentry":
        followup.availability = "off_shelf"
        run(followup, 10)
        followup.availability = "sellable"
        followup.spec["quantity"] += 5
    elif change == "incomplete":
        followup.covered = False
        followup.spec["quantity"] += 2
    elif change == "late_reply":
        event = followup.event("已核实可售货源", sender="seller", quote_status="linked", quoted=original)
        followup.reply_matches.add(event["event_id"])
        followup.ingest(event)
        followup.spec["price"] -= 200
    elif change == "paused":
        demand = followup.store.get("demand", row["demand_id"])
        followup.store.put("demand", demand["id"], {**demand, "human_paused": True})
        followup.spec["price"] -= 200
        run(followup, 5)
        demand = followup.store.get("demand", row["demand_id"])
        followup.store.put("demand", demand["id"], {**demand, "human_paused": False})
    else:
        followup.spec["price"] -= 200
        run(followup)
        enable(followup, rule=CATEGORY, enabled=False)
        enable(followup, rule=CATEGORY)
    run(followup, 10)
    assert len(followup.channel.calls) == 1 and not actions(followup)
    assert followup.store.get("demand", row["demand_id"])["quota"] == {}


@pytest.mark.parametrize("after_quote", [False, True])
def test_native_unknown_or_partial_keeps_last_quota_and_baseline(followup, after_quote):
    _, row = initial(followup)
    followup.service.settings = replace(followup.service.settings, unanswered_limit=1)
    configure(followup)

    def respond(action):
        if after_quote and action["operation"] == "native_quote":
            return {"action": action, "status": "submitted", "receipt_id": "offline:quote"}
        return None

    followup.channel.respond = respond
    followup.spec["quantity"] += 2
    run(followup)
    run(followup, 5)
    action, = actions(followup)
    assert action["state"] == "unknown" and action["outcome"]["state"] == ("partial" if after_quote else "unknown")
    demand = followup.store.get("demand", row["demand_id"])
    assert demand["pending_notification"] == action["action_key"] and demand["state"] == "paused"
    assert demand["unanswered"] == 1 and not demand["notified_tokens"]
    assert followup.store.list(SOURCE_KIND)[0]["stock"]["quantity"] == 3
    run(followup, 120)
    assert actions(followup) == [action]


def test_native_unattributed_outbound_prevents_send_and_never_occupies_quota(followup):
    _, row = initial(followup)
    configure(followup)
    followup.spec["quantity"] += 1
    run(followup)
    followup.clock.advance(1)
    outward = followup.event("合成的人工发送", sender=followup.route["account_id"], direction="out")
    followup.ingest(outward)
    run(followup, 5)
    assert not actions(followup)
    assert not followup.store.get("demand", row["demand_id"])["quota"]
    assert followup.store.get("outbound_observation", outward["event_id"])["state"] == "operator_review"


def test_native_silent_change_keeps_frozen_plan_until_next_intersection(followup):
    original, _ = initial(followup)
    configure(followup)
    now = followup.clock()
    local = datetime.fromtimestamp(now, BEIJING)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    close = (midnight + timedelta(hours=22)).timestamp()
    followup.clock.advance(close - now)
    followup.spec["quantity"] += 1
    run(followup)
    assert not actions(followup)
    configure(followup, quote=False, mention=False)
    next_open = (midnight + timedelta(days=1, hours=9)).timestamp()
    run(followup, next_open - followup.clock())
    action, = actions(followup)
    assert action["state"] == "submitted" and action["payload"]["source_event_id"] == original["event_id"]


def test_native_missing_context_is_sealed_even_after_the_template_is_repaired(followup):
    _, row = initial(followup)
    configure(followup, mention_text="{商户名称}")
    followup.spec["price"] -= 100
    run(followup)
    sealed, = followup.store.list(CHANGE_KIND)
    assert sealed["status"] == "sealed" and sealed["reason"] == "mention_text:variable_missing:商户名称"
    configure(followup)
    run(followup, 5)
    assert not actions(followup) and not followup.store.get("demand", row["demand_id"])["quota"]
    followup.spec["price"] -= 1
    run(followup)
    run(followup, 5)
    assert actions(followup)[0]["state"] == "submitted"


def test_complete_submission_rejects_bare_or_inconsistent_receipts():
    aggregate = {"state": "submitted", "proof_level": "submission", "reason": ""}
    quote = {**aggregate, "command": 11068}
    disabled = {"command": 11069, "state": "not_sent", "proof_level": "none", "reason": "configured_disabled"}
    receipt = {**aggregate, "submission": aggregate, "steps": {"quote": quote, "mention": disabled}}
    enabled = {"quote": True, "mention": False}
    assert complete_submission(receipt, enabled)
    assert not complete_submission(aggregate, enabled)
    assert not complete_submission(receipt, {"quote": False, "mention": False})
    assert not complete_submission({**receipt, "steps": {"quote": quote, "mention": {**disabled, "reason": "wrong"}}}, enabled)


def test_workbench_can_render_native_followup_details(followup):
    original, _ = initial(followup)
    configure(followup)
    followup.spec["quantity"] += 2
    run(followup)
    run(followup, 5)
    record, = records(followup)[original["event_id"]]["purchase_followups"]
    assert record["receiver_visible"] is False
    script = """
import assert from 'node:assert/strict';
import {renderPurchaseFollowup} from './middle_platform/web/workbench/admin.js';
const record = JSON.parse(process.argv[1]);
const html = renderPurchaseFollowup({escape: (value) => String(value ?? '')}, record);
assert.ok(html.includes('已提交（未验证送达）'));
assert.ok(html.includes(record.reply_plan.quote_target.message_id));
assert.ok(html.includes(record.reply_plan.mention_target));
"""
    run_command(["node", "--input-type=module", "--eval", script, json.dumps(record)], check=True, timeout=15)
