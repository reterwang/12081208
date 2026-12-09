"""Offline acceptance for 07 through the runner and scoped workbench readback."""

from datetime import datetime, timezone
from pathlib import Path
from subprocess import run as run_command

import pytest

from tests.test_workbench_wecom_group_arrivals import admit, suggestions
from tests.test_workbench_group_product_posts import offer
from tests.test_workbench_wecom_group_replies import replies
from tests.test_workbench_wecom_group_rules import case, enable, offline, partial, purchase, records, run, settings, write


def configure(case, quote=True, mention=True, **copy):
    config = case.service.reply_configuration
    scenario = "purchase_arrival"
    previous = config.snapshot(scenario)["global"]
    return config.save({"scenario": scenario, "route": None, "expected_version": previous["version"],
        "expected_global_version": previous["version"], "modes": {},
        "values": {**previous["values"], "quote_enabled": quote, "mention_enabled": mention, **copy}},
        {"role": "admin", "id": "fixture"})


def setup(case, hour=2, minute=0, buyers=("buyer",), *, quote=True, mention=False):
    case.clock.now = datetime(2026, 11, 13, hour, minute, tzinfo=timezone.utc).timestamp()
    enable(case)
    enable(case, rule="purchase_followup")
    configure(case, quote, mention)
    case.capabilities.append("native_mention")
    case.roster[:] = [{"merchant_id": buyer, "member_id": buyer, "current": True,
                       "verified": True, "mentionable": True} for buyer in (*buyers, "seller")]
    purchases = [purchase(case, f"求购合成手机 {buyer}", sender=buyer, quantity=2) for buyer in buyers]
    run(case, 300)
    assert all(records(case)[buy["event_id"]]["state"] == "empty" for buy in purchases)
    case.channel.calls.clear()
    return purchases


def review(case, buy):
    return records(case)[buy["event_id"]]["arrival_push"]


@pytest.mark.parametrize("quote,mention,missing", [(True, True, None), (True, False, None), (False, True, None),
    (False, False, None), (False, True, "seller"), (False, True, "buyer"), (True, False, "seller"), (True, False, "buyer")])
def test_arrival_segments_require_both_current_roster_identities(replies, quote, mention, missing):
    case = replies
    buy, = setup(case, quote=quote, mention=mention)
    if missing:
        case.roster[:] = [member for member in case.roster if member["member_id"] != missing]
    post = admit(case, advance=10)
    result = review(case, buy)
    expected = [] if missing else [operation for operation, enabled in (("native_quote", quote), ("native_mention", mention)) if enabled]
    assert [action["operation"] for action in case.channel.calls] == expected
    for action in case.channel.calls:
        assert action["quote"]["message_id"] == post["message_id"] and action["quote"]["sender_id"] == post["sender_id"]
        assert action["mention_member_ids"] == ([buy["sender_id"]] if action["operation"] == "native_mention" else [])
    assert result["status"] == ("submitted" if expected else "not_sent")
    for name, enabled in (("quote", quote), ("mention", mention)):
        assert result["steps"][name]["state"] == ("submitted" if enabled and not missing else "not_sent")
        if not enabled:
            assert result["steps"][name]["reason"] == "configured_disabled"


def test_explicit_failed_quote_stops_native_mention(replies):
    buy, = setup(replies, mention=True)
    replies.channel.respond = lambda action: {"action": action, "status": "failed", "receipt_id": "offline:failed"}
    admit(replies, advance=10)
    assert [action["operation"] for action in replies.channel.calls] == ["native_quote"]
    assert review(replies, buy)["steps"]["mention"]["state"] == "not_sent"


def test_same_day_arrival_targets_each_buyer_once(replies):
    case = replies
    purchases = setup(case, buyers=("buyer", "buyer-two"), mention=True)
    post = admit(case, "  合规新货\nhttps://short.example/phone  ", advance=10)
    assert {tuple(action["mention_member_ids"]) for action in case.channel.calls} == {(), ("buyer",), ("buyer-two",)}
    assert [action["operation"] for action in case.channel.calls] == ["native_quote", "native_mention"] * 2
    for action in case.channel.calls:
        assert action["route"] == case.route and action["quote"]["sender_id"] == "seller"
        assert action["quote"]["message_id"] == post["message_id"]
        assert action["quote"]["text"] == post["content"]["text"]
        assert "https://" not in action["text"]
    parents = []
    for buy in purchases:
        result = review(case, buy)
        assert result["trigger"]["event_id"] == post["event_id"] and result["empty"]["state"] == "empty"
        assert result["actions"][0]["status"] == "submitted"
        key = result["actions"][0]["action_key"]
        parents.append(key)
        assert result["reply_plan"]["mention_target"] == buy["sender_id"]
        assert {action["action_key"] for action in case.channel.calls if action["action_key"].startswith(key)} == {
            key + ":quote", key + ":mention"}
    assert len(set(parents)) == 2
    case.start(reminders=False)
    assert case.ingest(post)["status"] == "duplicate"
    run(case, 31)
    assert len(case.channel.calls) == 4 and not suggestions(case) and not case.messenger.sends


def test_morning_silence_wakes_once_at_open(replies):
    case = replies
    buy, = setup(case, 0, 30)
    post = admit(case, advance=10)
    result = review(case, buy)
    assert result["status"] == "waiting" and not case.channel.calls
    due = datetime(2026, 11, 13, 1, tzinfo=timezone.utc).timestamp()
    assert result["due_at"] == due
    assert any(datetime.fromisoformat(item["at"]).timestamp() == due for item in run(case)["later"])
    configure(case, True, True, quote_text="热保存不改历史")
    case.start(reminders=False)
    case.clock.now = due
    run(case)
    run(case)
    assert len(case.channel.calls) == 1 and case.channel.calls[0]["quote"]["event_id"] == post["event_id"]
    assert case.channel.calls[0]["text"] == result["reply_plan"]["quote_text"]
    assert review(case, buy)["reply_plan"] == result["reply_plan"]


def test_recovered_arrival_cannot_switch_to_a_fresh_post(replies):
    case = replies
    buy, = setup(case, 0, 30)
    recovered = admit(case, advance=10, delivery_mode="recovery")
    assert review(case, buy)["status"] == "waiting"
    fresh = admit(case, "更新一条在架 https://short.example/phone", advance=10)
    assert not case.channel.calls
    case.clock.now = datetime(2026, 11, 13, 1, tzinfo=timezone.utc).timestamp()
    run(case)
    result = review(case, buy)
    assert result["trigger"]["event_id"] == recovered["event_id"]
    assert result["reply_plan"]["quote_target"]["message_id"] == recovered["message_id"] != fresh["message_id"]
    assert all((item["status"], item["reason"]) == ("not_sent", "wecom_recovery_no_send") for item in result["actions"])
    assert not case.channel.calls


@pytest.mark.parametrize("late_discovery", [False, True])
def test_same_day_stock_released_after_midnight_only_suggests(replies, late_discovery):
    case = replies
    buy, = setup(case, 15, 45)
    post = admit(case, advance=595 if late_discovery else 10)
    if not late_discovery:
        assert review(case, buy)["status"] == "waiting"
        case.clock.now = datetime(2026, 11, 13, 16, tzinfo=timezone.utc).timestamp()
        run(case)
    assert not case.channel.calls
    assert review(case, buy)["status"] == "suggested"
    item, = suggestions(case)
    assert item["match"]["event_id"] == post["event_id"]


@pytest.mark.parametrize("ordered", [True, False])
def test_batch_proves_first_arrival_and_quotes_only_that_post(replies, ordered):
    case = replies
    buy, = setup(case)
    evidence, rules = case.service.group_product_posts.evidence, case.service.group_rules
    reader, catalog = evidence.reader, rules.catalog
    posts, products = [], {}
    case.clock.advance(10)
    for index, product in enumerate(("first", "second", "third", "newest", "newest")):
        link = f"https://short.example/{index}"
        text = f"  合成新货 {link}  "
        original = offer(case, text, quote_status=None, occurred_at=int(case.clock()) + (index if ordered else 0))
        case.recognizer.plans[text][0]["source_links"] = [link]
        posts.append(original)
        products[original["event_id"]] = product
    evidence.reader = lambda key: {**reader(key), "product_id": products[key["event_id"]]}

    def specs(route, originals):
        result = catalog(route, originals)
        for identifier, details in result["products"].items():
            details["product_id"] = products[identifier]
        return result

    rules.catalog = specs
    assert len({case.ingest(post)["batch_id"] for post in reversed(posts)}) == 1
    run(case, 31)
    if not ordered:
        assert "arrival_push" not in records(case)[buy["event_id"]] and not case.channel.calls
        return
    result = review(case, buy)
    assert result["trigger"]["event_id"] == posts[0]["event_id"]
    expected = posts[:1]
    assert [act["quote"]["event_id"] for act in case.channel.calls] == [post["event_id"] for post in expected]
    assert [act["quote"]["text"] for act in case.channel.calls] == [post["content"]["text"] for post in expected]


@pytest.mark.parametrize("change", ["stock", "quantity", "reply", "route", "identity", "capability", "activation", "expiry", "source", "paused"])
def test_waiting_is_canceled_if_other_qualification_fails(replies, change):
    case = replies
    buy, = setup(case, 0, 30)
    admit(case, advance=10)
    row = records(case)[buy["event_id"]]
    awaiting = row["arrival_push"]
    assert awaiting["status"] == "waiting"
    case.clock.now = awaiting["due_at"]
    if change == "stock":
        case.availability = "off_shelf"
    elif change == "quantity":
        partial(case, row["demand_id"], 1)
    elif change == "reply":
        event = case.event("有符合条件的合成货", sender="seller", quote_status="linked", quoted=buy)
        case.reply_matches.add(event["event_id"])
        receipt = case.ingest(event)
        assert case.store.get("batch", receipt["batch_id"])["state"] == "waiting"
    elif change == "route":
        case.channel_route = case.other
    elif change == "identity":
        case.roster.append({**case.roster[0], "member_id": "duplicate"})
    elif change == "capability":
        case.capabilities = ["native_mention_and_quote"]
    elif change == "activation":
        enable(case, rule="purchase_followup", enabled=False)
        enable(case, rule="purchase_followup")
    elif change == "expiry":
        case.clock.now = buy["occurred_at"] + 12 * 3600
    elif change == "paused":
        bridge = case.client.application.extensions["workbench_bridge"]
        bridge.management.put("control", "fixture-pause", {"scope_type": "global", "scope_id": "all", "paused": True})
    else:
        demand = case.store.get("demand", row["demand_id"])
        case.store.put("demand", demand["id"], {**demand, "group_rule_source": "other-source"})
    run(case)
    assert not case.channel.calls and not suggestions(case)
    assert review(case, buy)["status"] == "not_sent"


def test_invalid_channel_does_not_enter_silent_wait(replies):
    case = replies
    buy, = setup(case, 0, 30)
    case.capabilities = []
    admit(case, advance=10)
    assert review(case, buy)["reason"] == "native_capability_unverified"
    case.capabilities = ["native_mention_and_quote"]
    run(case, 3600)
    assert not case.channel.calls and review(case, buy)["status"] == "not_sent"


@pytest.mark.parametrize("interrupted", [False, True])
def test_indeterminate_arrival_attempt_survives_restart(replies, interrupted):
    case = replies
    buy, = setup(case, mention=True)
    case.clock.advance(10)
    post = offer(case)
    case.ingest(post)

    def respond(action):
        if interrupted:
            raise KeyboardInterrupt
        return {"status": "submitted", "action": {**action, "route": case.other}, "receipt_id": "bad-receipt"}

    case.channel.respond = respond
    if interrupted:
        case.clock.advance(31)
        with pytest.raises(KeyboardInterrupt):
            case.service.run({})
    else:
        run(case, 31)
    case.start(reminders=False)
    case.ingest(post)
    run(case, 31)
    assert len(case.channel.calls) == 1
    action, = review(case, buy)["actions"]
    assert action["status"] == "unknown" and "receipt_id" not in action
    assert action["steps"]["mention"]["state"] == "not_sent"


def test_old_transition_is_not_backfilled_after_upgrade(replies, monkeypatch):
    case = replies
    buy, = setup(case)
    with monkeypatch.context() as legacy:
        legacy.setattr(case.service.group_arrival_push, "capture", lambda transition, activation, expires: transition)
        admit(case, advance=10)
    transition, = case.store.list("wecom_group_arrival_transition")
    assert "arrival_push_gate" not in transition
    case.start(reminders=False)
    run(case)
    assert "arrival_push" not in records(case)[buy["event_id"]] and not case.channel.calls


def test_next_day_original_only_generates_06_suggestion(replies):
    case = replies
    buy, = setup(case, 15, 45)
    post = admit(case, advance=900)
    item, = suggestions(case)
    assert item["match"]["event_id"] == post["event_id"]
    assert "arrival_push" not in records(case)[buy["event_id"]] and not case.channel.calls


def test_no_arrival_attempt_at_quiet_expiry_before_open(replies):
    case = replies
    config = {**settings(case)[0]["settings"], "followup_hours": 1}
    assert write(case, "/settings", {"route": case.route, "settings": config}).status_code == 200
    buy, = setup(case, 23, 45)
    admit(case, advance=10)
    deadline = buy["occurred_at"] + 3600
    assert review(case, buy)["due_at"] == deadline
    case.clock.now = deadline
    run(case)
    assert review(case, buy)["reason"] == "followup_expired" and not case.channel.calls and not suggestions(case)


def test_arrival_review_page_smoke():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'offline', account_id: 'receiver', binding_id: 'binding', group_id: 'R:sample'};
const arrival_push = {status: 'waiting', due_at: 1000, trigger: {message_id: 'native-trigger'}, empty: {decided_at: 999}, actions: []};
const ctx = {ui: {}, state: {}, session: {role: 'operator'}, escape: String, icon: () => '', badge: String, formatTime: String,
  render() {}, toast() {}, api: async () => ({rules: [], routes: [{route, settings: {}, records: [{state: 'empty', arrival_push}]}]})};
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const html = renderAdminPage('policies', ctx);
assert.match(html, /静默待开工/);
assert.match(html, /native-trigger/);
assert.match(html, /1000/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
