"""Offline acceptance for source-bound new seller reminders."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from subprocess import run as run_command
from threading import Event

import pytest

from middle_platform.wecom_group_rules import BEIJING
from tests import test_group_posting_compliance as posting
from tests.test_workbench_group_product_posts import LINK, offer
from tests.test_workbench_wecom_group_replies import replies
from tests.test_workbench_wecom_group_rules import PATH, case, enable, offline, run, settings, write


def at(day, hour=10, minute=0, second=0):
    return int(datetime(2026, 11, day, hour, minute, second, tzinfo=BEIJING).timestamp())


@pytest.fixture
def seller(replies, monkeypatch):
    case = replies
    case.clock.now = at(1)
    case.history = []
    case.orders = {}
    case.stock = {}
    case.coverage = {}
    case.change_proof = lambda proof: proof
    case.joined = at(1) - 60
    case.roster[:] = [{"merchant_id": "seller", "member_id": "seller", "current": True, "verified": True}]

    def proof(key):
        raw = case.change_proof({"key": key, "source": "synthetic-membership", "joined_at": case.joined,
            "complete_from": case.joined, "complete_through": int(case.clock()),
            "first_event_id": case.history[0]["event_id"], "event_ids": [event["event_id"] for event in case.history]})
        if not isinstance(raw, dict):
            return raw
        source = {"id": raw["source"], "domain": "synthetic", "dataset_id": "synthetic-offline-new-seller",
                  "revision": str(len(case.history)), "observed_at": int(case.clock())}
        coverage = {**source, "complete": True, "complete_from": raw["complete_from"], "complete_through": raw["complete_through"]}
        return {"key": raw["key"], "joined_at": raw["joined_at"], "current": True,
            "membership_epoch": "synthetic-membership:" + str(case.joined), "membership": source,
            "originals": {**coverage, "first_event_id": raw["first_event_id"], "event_ids": raw["event_ids"]},
            "claims": coverage, "orders": coverage}

    factory = posting.TradeService

    def service(*args, **kwargs):
        trade = factory(*args, **kwargs, new_seller_reader=proof)
        evidence = trade.group_product_posts.evidence
        reader = evidence.reader
        evidence.reader = lambda key: {**reader(key), "product_id": key["event_id"],
            "availability": case.stock.get(key["event_id"], "sellable"),
            "orders": [{**order, "product_id": key["event_id"]} for order in case.orders.get(key["event_id"], ())],
            **case.coverage.get(key["event_id"], {})}
        return trade

    monkeypatch.setattr(posting, "TradeService", service)
    case.start(reminders=False)
    enable(case, rule="new_seller")
    post(case)
    return case


def post(case, *, process=True, **overrides):
    event = offer(case, text=f"  synthetic original {case.serial + 1}\n{LINK}  ", **overrides)
    case.history.append(event)
    case.ingest(event)
    if process:
        run(case, 31)
    return event


def reviewed(case, event):
    return next(row for entry in settings(case) if entry["route"] == case.route for row in entry["new_seller_records"]
                if row["trigger"]["event_id"] == event["event_id"])


@pytest.mark.parametrize("day,send", [(3, False), (4, True), (14, True), (15, False)])
def test_beijing_window_and_exact_native_action(seller, day, send):
    first, = seller.history
    assert reviewed(seller, first)["day"] == 1 and not seller.channel.calls
    config = {**settings(seller)[0]["settings"], "new_seller_text": "synthetic first sale invitation"}
    assert write(seller, "/settings", {"route": seller.route, "settings": config}).status_code == 200
    seller.clock.now = at(day, hour=9)
    run(seller)
    assert not seller.channel.calls
    event = post(seller)
    row = reviewed(seller, event)
    assert row["day"] == day and row["first_post"]["message_id"] == first["message_id"]
    assert row["status"] == ("submitted" if send else "not_sent")
    if send:
        action, = seller.channel.calls
        assert action["operation"] == "native_quote" and action["mention_member_ids"] == []
        assert action["route"] == seller.route and action["text"] == config["new_seller_text"]
        assert action["quote"] == {**{field: event[field] for field in ("event_id", "message_id", "sender_id")},
                                   "text": event["content"]["text"]}
        assert row["receipt"]["receipt_id"].startswith("offline:")
    assert not seller.messenger.sends


def test_recovered_seller_post_is_reviewable_without_triggering_the_reminder(seller):
    seller.clock.now = at(4)
    event = post(seller, delivery_mode="recovery")
    row = reviewed(seller, event)
    assert row["day"] == 4 and row["trigger"]["event_id"] == event["event_id"]
    assert (row["status"], row["reason"]) == ("not_sent", "wecom_recovery_no_send")
    assert not seller.channel.calls and not seller.messenger.sends


def test_pending_quote_at_submit_persists_claim_and_blocks_reminder(seller, monkeypatch):
    first, = seller.history
    seller.clock.now = at(4)
    event = post(seller, process=False)
    worker = seller.service.new_seller
    attempt = worker.outbound.attempt

    def late(key, identity, prepare):
        reply = seller.event("1", sender="buyer", quote_status="linked", quoted=first)
        accepted = seller.ingest(reply)
        assert seller.store.get("batch", accepted["batch_id"])["state"] == "waiting"
        return attempt(key, identity, prepare)

    monkeypatch.setattr(worker.outbound, "attempt", late)
    run(seller, 31)
    row = reviewed(seller, event)
    assert row["reason"] == "transaction_claimed" and not seller.channel.calls
    assert seller.service.group_product_posts.evidence.view(seller.service.group_product_posts.get(first["event_id"]))[
        "first_sale"]["state"] == "claimed"


@pytest.mark.parametrize("gap", ["membership_source_unavailable", "join_time_unverified", "first_original_unverified",
    "original_history_uncovered", "original_set_unverified", "membership_identity_unverified",
    "claims_uncovered", "shipment_history_uncovered"])
def test_missing_or_conflicting_proof_on_any_post_is_not_no_sale(seller, gap):
    first, = seller.history
    seller.clock.now = at(4)
    changes = {"join_time_unverified": {"joined_at": None}, "first_original_unverified": {"first_event_id": None},
               "original_history_uncovered": {"complete_through": at(3)},
               "original_set_unverified": {"event_ids": [first["event_id"]]}}
    if gap == "membership_source_unavailable":
        seller.change_proof = lambda proof: None
    elif gap == "membership_identity_unverified":
        seller.change_proof = lambda proof: {**proof, "key": {**proof["key"], "route": seller.other}}
    elif gap in changes:
        seller.change_proof = lambda proof: {**proof, **changes[gap]}
    else:
        flag = "claims_complete" if gap == "claims_uncovered" else "orders_complete"
        seller.coverage[first["event_id"]] = {flag: False}
    event = post(seller)
    assert gap in reviewed(seller, event)["gaps"] and not seller.channel.calls


@pytest.mark.parametrize("positive", ["claim", "shipment"])
def test_independent_prior_sale_persists_after_restart_or_refund(seller, positive):
    first, = seller.history
    seller.clock.now = at(2)
    if positive == "claim":
        seller.ingest(seller.event("１", sender="buyer", quote_status="linked", quoted=first))
        run(seller, 31)
    else:
        order = {"order_id": "synthetic-order", "status": "shipped", "occurred_at": at(2)}
        seller.orders[first["event_id"]] = [order]
        seller.service.group_product_posts.recheck(first["event_id"])
        seller.orders[first["event_id"]] = [{**order, "status": "refunded"}]
    seller.start(reminders=False)
    seller.clock.now = at(4)
    event = post(seller)
    row = reviewed(seller, event)
    assert row["reason"] == ("transaction_claimed" if positive == "claim" else "first_sale_confirmed")
    assert row["first_sale"]["evidence"]["kind"] == positive
    assert not seller.channel.calls


@pytest.mark.parametrize("stock", ["off_shelf", "pending_shipment"])
def test_ineligible_target_does_not_consume_quota(seller, stock):
    first, = seller.history
    seller.clock.now = at(4)
    event = post(seller, process=False)
    if stock == "off_shelf":
        seller.stock[event["event_id"]] = stock
    else:
        seller.orders[event["event_id"]] = [{"order_id": "synthetic-order", "status": stock, "occurred_at": at(4)}]
    seller.ingest(seller.event("1", sender="buyer", quote_status=None))
    seller.ingest(seller.event("1", sender="buyer", quote_status="linked", quoted=first, group=seller.other["group_id"]))
    run(seller, 31)
    row = reviewed(seller, event)
    assert row["reason"] == "first_sale_unverified" and "claims_uncovered" in row["gaps"]
    assert not seller.channel.calls
    assert seller.ingest(event)["status"] == "duplicate"
    next_post = post(seller)
    following = reviewed(seller, next_post)
    assert following["reason"] == "first_sale_unverified" and following["status"] == "not_sent"
    assert "claims_uncovered" in following["gaps"] and not seller.channel.calls


@pytest.mark.parametrize("stock", ["off_shelf", "pending_shipment"])
def test_verified_non_quote_preserves_quota_for_next_eligible_post(seller, stock):
    seller.clock.now = at(4)
    event = post(seller, process=False)
    if stock == "off_shelf":
        seller.stock[event["event_id"]] = stock
    else:
        seller.orders[event["event_id"]] = [{"order_id": "synthetic-order", "status": stock, "occurred_at": at(4)}]
    seller.ingest(seller.event("1", sender="buyer", quote_status="none"))
    run(seller, 31)
    assert reviewed(seller, event)["reason"] == "trigger_not_recommendable" and not seller.channel.calls
    next_post = post(seller)
    assert reviewed(seller, next_post)["status"] == "submitted" and len(seller.channel.calls) == 1


def test_quiet_original_not_replayed_after_open_or_restart(seller):
    seller.clock.now = at(4, 8, 59, 45)
    event = post(seller, process=False)
    seller.start(reminders=False)
    run(seller, 31)
    assert reviewed(seller, event)["reason"] == "silent_at_trigger" and not seller.channel.calls
    assert seller.ingest(event)["status"] == "duplicate"
    run(seller)
    assert not seller.channel.calls
    assert reviewed(seller, post(seller))["status"] == "submitted"


def test_custom_window_and_pre_activation_or_pre_join_originals(seller):
    config = {**settings(seller)[0]["settings"], "new_seller_gap_days": 4, "new_seller_last_day": 5}
    assert write(seller, "/settings", {"route": seller.route, "settings": config}).status_code == 200
    seller.clock.now = at(4)
    old = offer(seller, text=f"synthetic old {LINK}", occurred_at=at(1) - 120)
    seller.ingest(old)
    event = post(seller)
    assert reviewed(seller, event)["reason"] == "outside_new_seller_days"
    assert all(row["trigger"]["event_id"] != old["event_id"] for row in settings(seller)[0]["new_seller_records"])
    seller.change_proof = lambda proof: {**proof, "joined_at": at(4, 9, 1)}
    event = post(seller, occurred_at=at(4, 9))
    assert "trigger_before_join" in reviewed(seller, event)["gaps"]
    seller.change_proof = lambda proof: proof
    seller.clock.now = at(5)
    assert reviewed(seller, post(seller))["status"] == "submitted"


@pytest.mark.parametrize("change,reason", [("stock", "trigger_not_recommendable"), ("silence", "silent_at_decision_or_attempt"),
    ("pause", "automatic_paused_or_disabled"), ("activation", "activation_changed"), ("roster", "current_member_unverified")])
def test_last_submit_gate_refuses_changed_state(seller, monkeypatch, change, reason):
    seller.clock.now = at(4)
    event = post(seller, process=False)
    outbound = seller.service.new_seller.outbound
    attempt = outbound.attempt

    def alter(key, identity, prepare):
        if change == "stock":
            seller.clock.advance(1)
            seller.stock[event["event_id"]] = "off_shelf"
        elif change == "silence":
            seller.clock.now = at(4, 21)
        elif change == "activation":
            enable(seller, rule="new_seller", enabled=False)
            enable(seller, rule="new_seller")
        elif change == "roster":
            seller.roster.clear()
        else:
            seller.pause(True, "group", seller.route["group_id"])
        return attempt(key, identity, prepare)

    monkeypatch.setattr(outbound, "attempt", alter)
    run(seller, 31)
    assert reviewed(seller, event)["reason"] == reason and not seller.channel.calls


@pytest.mark.parametrize("interrupted", [False, True])
def test_unknown_receipt_consumes_quota_across_restart(seller, interrupted):
    seller.clock.now = at(4)
    event = post(seller, process=False)

    def respond(action):
        if interrupted:
            raise KeyboardInterrupt
        return {"status": "submitted", "receipt_id": "unverified"}

    seller.channel.respond = respond
    if interrupted:
        seller.clock.advance(31)
        with pytest.raises(KeyboardInterrupt):
            seller.service.run({})
    else:
        run(seller, 31)
    seller.start(reminders=False)
    assert seller.ingest(event)["status"] == "duplicate"
    next_post = post(seller)
    assert reviewed(seller, event)["status"] == "unknown"
    assert reviewed(seller, next_post)["reason"] == "seller_attempt_already_reserved"
    assert len(seller.channel.calls) == 1


def test_two_runner_calls_and_two_posts_reserve_seller_once(seller, monkeypatch):
    seller.clock.now = at(4)
    originals = [post(seller, process=False), post(seller, process=False)]
    worker = seller.service.new_seller
    attempt, process = worker.outbound.attempt, worker.run
    entered, resume = Event(), Event()

    def pause(key, identity, prepare):
        entered.set()
        assert resume.wait(10)
        return attempt(key, identity, prepare)

    monkeypatch.setattr(worker, "run", lambda: None)
    monkeypatch.setattr(worker.outbound, "attempt", pause)
    run(seller, 31)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(process)
        try:
            assert entered.wait(10)
            pool.submit(process).result(timeout=10)
        finally:
            resume.set()
        first.result(timeout=10)
    assert len(seller.channel.calls) == 1
    assert {reviewed(seller, event)["status"] for event in originals} == {"submitted", "not_sent"}


def test_authorized_review_is_scoped_and_does_not_return_original_body(seller):
    seller.clock.now = at(4)
    event = post(seller)
    routes = settings(seller)
    assert not next(item for item in routes if item["route"] == seller.other)["new_seller_records"]
    assert event["content"]["text"] not in str(reviewed(seller, event))
    assert seller.client.application.test_client().get(PATH).status_code in (401, 403)


def test_same_seller_in_separate_group_has_independent_history_and_quota(seller):
    seller.clock.now = at(4)
    first_group = post(seller)
    assert reviewed(seller, first_group)["status"] == "submitted"
    seller.clock.now = at(5)
    seller.joined = at(5) - 60
    seller.history.clear()
    seller.start(reminders=False, posting_group_id=seller.other["group_id"])
    seller.channel_route = seller.other
    enable(seller, route=seller.other, rule="new_seller")
    post(seller, group=seller.other["group_id"])
    seller.clock.now = at(8)
    second_group = post(seller, group=seller.other["group_id"])
    assert [action["quote"]["event_id"] for action in seller.channel.calls] == [first_group["event_id"], second_group["event_id"]]
    assert [action["route"] for action in seller.channel.calls] == [seller.route, seller.other]


def test_new_seller_review_page_smoke():
    script = r"""
import assert from 'node:assert/strict';
import {renderAdminPage, handleAdminAction} from './middle_platform/web/workbench/admin.js';
const route = {scope: 'offline', account_id: 'receiver', binding_id: 'binding', group_id: 'R:sample'};
const review = {merchant_id: 'merchant', trigger: {message_id: 'native-trigger'}, first_post: {message_id: 'native-first'},
  status: 'submitted', day: 4, window: {first_day: 4, last_day: 14}, gaps: [], receipt: {receipt_id: 'offline:sample'}};
const ctx = {ui: {}, state: {}, session: {role: 'operator'}, escape: String, icon: () => '', badge: String,
  formatTime: String, render() {}, toast() {}, api: async () => ({rules: ['new_seller'],
    routes: [{route, settings: {}, records: [], new_seller_records: [review]}]})};
await handleAdminAction('admin-wecom-rules-read', {dataset: {}}, ctx);
const html = renderAdminPage('policies', ctx);
for (const token of ['native-trigger', 'native-first', 'merchant', 'offline:sample', '4–14']) assert.ok(html.includes(token));
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
