"""Offline arrival transitions and manual follow-up acceptance."""

from datetime import datetime, timezone
from pathlib import Path
from subprocess import run as run_command

import pytest

from middle_platform.wecom_group_arrivals import WeComGroupArrivals
from tests.test_workbench_end_to_end import connected
from tests.test_workbench_group_product_posts import offer
from tests.test_workbench_wecom_group_rules import case, enable, offline, partial, purchase, records, run, settings, write


PATH = "/api/workbench/wecom-group-arrivals"
BRIDGE = "/api/workbench/bridge/wecom-group-arrivals"


def setup_purchase(case, *, followup=True, expected="empty"):
    case.clock.now = datetime(2026, 11, 13, 15, 45, tzinfo=timezone.utc).timestamp()
    enable(case)
    if followup:
        enable(case, rule="purchase_followup")
    buy = purchase(case, quantity=2)
    run(case, 300)
    row = records(case)[buy["event_id"]]
    assert row["state"] == expected
    return buy, row


def admit(case, text="跨日新货 https://short.example/phone", *, advance=0, **envelope):
    case.clock.advance(advance)
    original = offer(case, text, **envelope)
    assert case.ingest(original)["status"] == "accepted"
    run(case, 31)
    return original


def suggestions(case):
    response = case.client.get(BRIDGE)
    assert response.status_code == 200, response.text
    return response.json["suggestions"]


def follow(case, item, payload=None, headers=None):
    return case.client.post(BRIDGE + "/" + item["id"] + "/followed", json={} if payload is None else payload,
                            headers=case.csrf if headers is None else headers)


def test_cross_midnight_suggests_immediately_even_outside_work_hours(case):
    buy, empty = setup_purchase(case)
    demand = case.service.store.get("demand", empty["demand_id"])
    assert not suggestions(case)
    original = admit(case, advance=900)
    item, = suggestions(case)
    assert item["route"] == case.route
    assert item["purchase"]["event_id"] == buy["event_id"] and item["empty"]["state"] == "empty"
    assert item["match"]["event_id"] == original["event_id"] and item["match"]["product_id"] == "fixture-product"
    assert item["match"]["occurred_at"] == original["occurred_at"]
    assert item["expires_at"] == buy["occurred_at"] + 12 * 3600
    assert item["state"] == "pending" and case.clock() < item["expires_at"]
    assert not case.service.group_rules.before_send(buy["event_id"])["allowed"]
    assert follow(case, item, headers={}).status_code == 403
    assert follow(case, item, {"group_id": case.other["group_id"]}).status_code == 400
    assert follow(case, item).status_code == 200
    followed, = suggestions(case)
    assert followed["state"] == "followed" and followed["followed_by"] == case.settings.operator_id
    assert followed["followed_at"] == case.clock()
    case.clock.advance(12 * 3600)
    case.start(reminders=False)
    expected = {**followed, "eligibility": {"state": "expired", "reasons": ["suggestion_expired"]}}
    assert follow(case, item).json == expected
    assert suggestions(case) == [expected]
    assert case.service.store.get("demand", empty["demand_id"]) == demand
    assert not case.messenger.sends and not case.backend.executions


@pytest.mark.parametrize("seconds_apart", [1, 0], ids=["ordered", "same-second"])
def test_same_batch_arrivals_require_a_provable_first_post(case, seconds_apart):
    buy, empty = setup_purchase(case)
    case.clock.advance(900)
    originals = []
    product_ids = {}
    for label, elapsed in (("earlier", 0), ("later", seconds_apart)):
        link = f"https://short.example/{label}"
        text = f"合规到货 {link}"
        original = offer(case, text, quote_status=None, occurred_at=int(case.clock()) + elapsed)
        case.recognizer.plans[text][0]["source_links"] = [link]
        originals.append(original)
        product_ids[original["event_id"]] = f"product-{label}"
    rules, evidence = case.service.group_rules, case.service.group_product_posts.evidence
    prior_catalog, prior_reader = rules.catalog, evidence.reader

    def catalog(route, posts):
        snapshot = prior_catalog(route, posts)
        for event_id, specs in snapshot["products"].items():
            specs["product_id"] = product_ids[event_id]
        return snapshot

    rules.catalog = catalog
    evidence.reader = lambda key: {**prior_reader(key), "product_id": product_ids[key["event_id"]]}
    receipts = [case.ingest(original) for original in reversed(originals)]
    assert receipts[0]["batch_id"] == receipts[1]["batch_id"]
    run(case, 31)
    assert {post["event_id"] for post in case.service.group_product_posts.list()} == set(product_ids)
    transitions = case.service.store.list(WeComGroupArrivals.transition_kind)
    if seconds_apart:
        transition, = transitions
        item, = suggestions(case)
        assert item["id"] == transition["id"]
        assert item["purchase"]["event_id"] == buy["event_id"]
        assert item["empty"]["decided_at"] == empty["decided_at"]
        assert item["match"]["event_id"] == originals[0]["event_id"]
        assert item["match"]["occurred_at"] == originals[0]["occurred_at"]
        assert item["match"]["product_id"] == "product-earlier"
    else:
        assert transitions == suggestions(case) == []
    before = suggestions(case)
    case.start(reminders=False)
    assert all(case.ingest(original)["status"] == "duplicate" for original in originals)
    run(case, 31)
    assert suggestions(case) == before
    assert not case.messenger.sends and not case.backend.executions


def test_same_day_transition_reusable_after_midnight_only_with_explicit_07_entry(case):
    buy, _ = setup_purchase(case)
    original = admit(case, advance=60)
    assert suggestions(case) == []
    (transition,) = case.service.store.list("wecom_group_arrival_transition")
    assert transition["match"]["event_id"] == original["event_id"]
    assert case.ingest(original)["status"] == "duplicate"
    case.start(reminders=False)
    case.clock.advance(900)
    assert suggestions(case) == []
    arrivals = WeComGroupArrivals(case.service)
    item = arrivals.suggest(transition["id"])
    assert item["purchase"]["event_id"] == buy["event_id"]
    assert arrivals.suggest(transition["id"]) == item
    assert suggestions(case) == [item]


def test_adjusted_deadline_and_pending_expiration_at_exact_second(case):
    values = settings(case)[0]["settings"]
    assert write(case, "/settings", {"route": case.route, "settings": {**values, "followup_hours": 1}}).status_code == 200
    buy, _ = setup_purchase(case)
    admit(case, advance=900)
    item, = suggestions(case)
    assert item["expires_at"] == buy["occurred_at"] + 3600
    case.clock.now = item["expires_at"]
    assert suggestions(case)[0]["state"] == "expired"
    assert follow(case, item).status_code == 409


@pytest.mark.parametrize("reject", ["unknown", "disabled", "foreign", "stale_quantity", "old_time", "skipped",
                                     "stale_source", "paused", "completed", "expired"])
def test_ineligible_or_stale_empty_does_not_create_transition(case, reject):
    case.covered = reject != "unknown"
    buy, empty = setup_purchase(case, followup=reject != "disabled", expected="unknown" if reject == "unknown" else "empty")
    if reject == "stale_quantity":
        partial(case, empty["demand_id"], 1)
    if reject == "skipped":
        reply = case.event("可售回复", quote_status="linked", quoted=buy, sender="seller")
        case.reply_matches.add(reply["event_id"])
        case.ingest(reply)
    if reject in {"stale_source", "paused", "completed"}:
        demand = case.service.store.get("demand", empty["demand_id"])
        field, value = {"stale_source": ("group_rule_source", "newer-source"), "paused": ("human_paused", True),
                        "completed": ("state", "filled")}[reject]
        case.service.store.put("demand", demand["id"], {**demand, field: value})
    if reject == "expired":
        case.clock.now = buy["occurred_at"] + 12 * 3600
    envelope = {"group": case.other["group_id"]} if reject == "foreign" else {}
    if reject == "old_time":
        envelope["occurred_at"] = buy["occurred_at"] - 3
    admit(case, advance=900, **envelope)
    assert not suggestions(case)
    assert not case.service.store.list("wecom_group_arrival_transition")
    assert not case.messenger.sends


@pytest.mark.parametrize("change", ["conditions", "price", "orders"])
def test_old_stock_change_does_not_trigger_or_explain_a_new_arrival(case, change):
    case.spec["price"] = 3200
    if change == "orders":
        case.availability = "unavailable"
    original = admit(case, "旧货 https://short.example/phone")
    case.clock.advance(10)
    enable(case)
    enable(case, rule="purchase_followup")
    buy = purchase(case, quantity=2)
    case.recognizer.plans[buy["content"]["text"]][0]["filters"]["price_max"] = 3000
    run(case, 300)
    row = records(case)[buy["event_id"]]
    assert row["state"] == "empty"
    case.spec["price"] = 2800
    case.availability = "sellable"
    if change == "conditions":
        demand = case.service.store.get("demand", row["demand_id"])
        case.service.store.put("demand", demand["id"], {**demand, "condition_version": demand["condition_version"] + 1})
    assert case.ingest(original)["status"] == "duplicate"
    run(case, 24 * 3600 if change == "conditions" else 3600)
    assert not suggestions(case)
    alternative_link = "https://short.example/alternative"
    second = offer(case, f"新货 {alternative_link}")
    case.recognizer.plans[second["content"]["text"]][0]["source_links"] = [alternative_link]
    case.ingest(second)
    run(case, 31)
    assert not case.service.store.list(WeComGroupArrivals.transition_kind)


def test_matched_purchase_and_new_posts_after_first_transition_do_not_retrigger(case):
    buy, _ = setup_purchase(case)
    original = admit(case, advance=900)
    _, = suggestions(case)
    alternative_link = "https://short.example/another"
    second = offer(case, f"补货 {alternative_link}")
    case.recognizer.plans[second["content"]["text"]][0]["source_links"] = [alternative_link]
    case.ingest(second)
    another_purchase = purchase(case, "另一个已匹配求购")
    run(case, 300)
    assert records(case)[another_purchase["event_id"]]["state"] == "matched"
    admit(case, "又一货源 https://short.example/phone", advance=60)
    item, = suggestions(case)
    assert item["purchase"]["event_id"] == buy["event_id"] and item["match"]["event_id"] == original["event_id"]
    assert len(case.service.store.list(WeComGroupArrivals.transition_kind)) == 1


def test_follow_requires_current_evidence_and_authorized_saved_route(case):
    _, empty = setup_purchase(case)
    admit(case, advance=900)
    item, = suggestions(case)
    case.availability = "off_shelf"
    assert follow(case, item).status_code == 409
    current, = suggestions(case)
    assert current["state"] == "needs_review"
    assert "conflicting_observation" in current["eligibility"]["reasons"]
    demand = case.service.store.get("demand", empty["demand_id"])
    case.service.store.put("demand", demand["id"], {**demand, "state": "completed"})
    assert suggestions(case)[0]["state"] == "inactive"
    case.service.group_rules.routes.clear()
    assert suggestions(case) == []
    assert follow(case, item).status_code == 404


def test_connected_workbench_sessions_and_csrf(connected):
    client = connected["client"]
    assert client.get(PATH).json == {"suggestions": []}
    assert client.post(PATH + "/missing/followed", json={}).status_code == 403
    assert client.post(PATH + "/missing/followed", json={"_operator": "fake"}, headers=connected["csrf"]).status_code == 400
    assert client.post(PATH + "/missing/followed", json={}, headers=connected["csrf"]).status_code == 404
    assert connected["application"].test_client().get(PATH).status_code == 401


def test_arrival_page_smoke():
    script = r"""
import assert from 'node:assert/strict';
import {renderGroupArrivals, loadGroupArrivals, followGroupArrival} from './middle_platform/web/workbench/group-arrivals.js';
const record = {id: 'transition', state: 'pending', route: {group_id: 'R:synthetic'}, purchase: {text: '<buy>', occurred_at: 1},
    empty: {decided_at: 2}, match: {text: '<post>', occurred_at: 3, message_id: 'post-id', product_id: 'product'}, expires_at: 12};
const endpoint = '/api/workbench/wecom-group-arrivals';
const calls = [];
const ctx = {ui: {}, session: {role: 'operator'}, escape: value => String(value).replaceAll('<', '&lt;'),
    formatTime: String, badge: String, render() {}, api: async (path, options) => {
      calls.push([path, options]);
      if (options) Object.assign(record, {state: 'followed', followed_by: 'staff', followed_at: 4});
      return {suggestions: [record]};
    }};
await loadGroupArrivals(ctx);
let html = renderGroupArrivals(ctx);
assert.match(html, /&lt;buy>/);
assert.match(html, /&lt;post>/);
assert.match(html, /data-action="group-arrivals-follow"/);
await followGroupArrival(ctx, 'transition');
assert.deepEqual(calls, [[endpoint, undefined], [`${endpoint}/transition/followed`, {method: 'POST', body: {}}], [endpoint, undefined]]);
html = renderGroupArrivals(ctx);
assert.match(html, /staff/);
assert.doesNotMatch(html, /data-action="group-arrivals-follow"/);
"""
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
