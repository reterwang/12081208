"""Offline evidence projected through the authenticated workbench state."""

import pytest

from middle_platform.business import TradeService
from tests import test_group_posting_compliance as posting
from tests.test_group_posting_compliance import forbid_network
from tests.test_workbench_group_product_posts import offer, posts, start


@pytest.fixture
def case(tmp_path, monkeypatch):
    harness = posting.PostingHarness(tmp_path)
    harness.snapshot = {}
    harness.requests = []

    def read(key):
        harness.requests.append(key)
        return {"key": key, "source": "offline-evidence-reader", "observed_at": int(harness.clock()),
                "product_id": "phone-a", "availability": "sellable", "original_status": "active",
                "orders_complete": True, "claims_complete": True, "orders": [], **harness.snapshot}

    def service(*args, **kwargs):
        harness.service = TradeService(*args, **kwargs, group_product_reader=read)
        return harness.service

    monkeypatch.setattr(posting, "TradeService", service)
    start(harness)
    harness.original = offer(harness)
    harness.ingest(harness.original)
    harness.run()
    return harness


def view(case):
    original, = posts(case)
    return original["recommendation"], original["first_sale"]


def recheck(case):
    case.service.group_product_posts.recheck(case.original["event_id"])
    return view(case)


def order(case, status):
    return {"order_id": "order-a", "product_id": "phone-a", "status": status, "occurred_at": int(case.clock())}


def claim(case, text="1", **overrides):
    case.clock.advance(1)
    return case.event(text, **{"quote_status": "linked", "quoted": case.original, **overrides})


def test_no_implicit_recheck_and_complete_scoped_evidence_allows_recommendation(case):
    original, = posts(case)
    assert not case.requests
    assert (original["recommendation"]["state"], original["first_sale"]["state"]) == ("unknown", "unknown")
    recommended, sale = recheck(case)
    assert recommended["state"] == "recommendable"
    assert sale["state"] == "no_evidence"
    key, = case.requests
    assert key == {**{field: case.original[field] for field in (
        "scope", "event_id", "message_id", "group_id", "binding_id", "account_id")},
        "merchant_id": original["merchant_id"], "short_link": original["short_link"]}
    assert recheck(case) == (recommended, sale)
    start(case)
    assert view(case) == (recommended, sale)
    assert not case.backend.queries and not case.messenger.sends


@pytest.mark.parametrize("missing,reason", [("orders_complete", "orders_uncovered"),
                                          ("claims_complete", "claims_uncovered")])
def test_partial_coverage_is_neither_sellable_nor_no_sale(case, missing, reason):
    case.snapshot[missing] = False
    recommendation, sale = recheck(case)
    assert recommendation["state"] == sale["state"] == "unknown"
    assert reason in recommendation["reasons"] and reason in sale["reasons"]
    case.clock.advance(1)
    case.snapshot["orders"] = [order(case, "shipped")]
    recommendation, sale = recheck(case)
    assert recommendation["state"] == "excluded"
    assert sale["state"] == "confirmed"
    assert sale["evidence"][0]["kind"] == "shipment"
    assert reason in sale["reasons"]


@pytest.mark.parametrize("snapshot,reason", [({"availability": "off_shelf"}, "off_shelf"),
                                            ({"availability": "unavailable"}, "unavailable"),
                                            ({"original_status": "withdrawn"}, "withdrawn")])
def test_exclusion_is_not_sale(case, snapshot, reason):
    case.snapshot.update(snapshot)
    recommendation, sale = recheck(case)
    assert recommendation["state"] == "excluded"
    assert reason in recommendation["reasons"]
    assert sale["state"] == "no_evidence" and not sale["evidence"]


def test_pending_then_shipped_then_refunded_never_reopens(case):
    case.snapshot["orders"] = [order(case, "pending_shipment")]
    recommendation, sale = recheck(case)
    assert recommendation["state"] == "excluded" and "pending_shipment" in recommendation["reasons"]
    assert sale["state"] == "no_evidence"
    case.clock.advance(1)
    case.snapshot["orders"] = [order(case, "cancelled")]
    assert recheck(case)[0]["state"] == "excluded"
    case.clock.advance(1)
    shipment = order(case, "shipped")
    case.snapshot["orders"] = [shipment]
    assert recheck(case)[1]["first"]["occurred_at"] == shipment["occurred_at"]
    case.clock.advance(1)
    case.snapshot["orders"] = [order(case, "refunded")]
    recommendation, sale = recheck(case)
    assert recommendation["state"] == "excluded" and sale["state"] == "confirmed"
    assert sale["first"]["occurred_at"] == shipment["occurred_at"]


@pytest.mark.parametrize("text", ["1", "１", "一"])
def test_verified_exact_quote_is_independent_claim_evidence(case, text):
    case.recognizer.plans[text] = [{"intent": "sold", "all_sold": True}]
    event = claim(case, text)
    case.ingest(event)
    assert case.ingest(event)["status"] == "duplicate"
    case.run()
    assert all(message["text"] != text for messages, _ in case.recognizer.calls for message in messages)
    recommendation, sale = view(case)
    assert recommendation["state"] == "excluded" and sale["state"] == "claimed"
    evidence, = sale["evidence"]
    assert (evidence["kind"], evidence["event_id"], evidence["occurred_at"]) == ("claim", event["event_id"], event["occurred_at"])
    revoked = claim(case, "撤销认领")
    case.ingest(revoked)
    case.run()
    start(case)
    assert view(case) == (recommendation, sale)
    assert not case.backend.executions and not case.messenger.sends


def test_unverified_claims_do_not_bind(case):
    for overrides in ({"quote_status": None}, {"quoted": {"message_id": "incorrect"}},
                      {"group": "R:other", "group_name": "same display name"},
                      {"account": "other"}, {"binding": "other"}, {"sender": "seller"},
                      {"sender": "role-unknown"}, {"sender": "unapproved"}):
        case.ingest(claim(case, **overrides))
    forged = claim(case)
    forged["content"]["wecom_posting"]["quoted_group_id"] = "R:other"
    case.ingest(forged)
    different_author = claim(case)
    different_author["content"]["wecom_posting"]["quoted_sender_id"] = "not-the-seller"
    case.ingest(different_author)
    case.ingest(claim(case, "1 请留给我"))
    case.run()
    assert view(case)[1]["state"] == "unknown"
    recommendation, sale = recheck(case)
    assert recommendation["state"] == sale["state"] == "unknown"
    assert "accepted_claim_pending" in sale["reasons"]


def test_bad_association_and_old_status_cannot_supply_a_new_post(case):
    _, original_sale = recheck(case)
    current_time = int(case.clock())
    first_key = case.requests[-1]
    case.clock.advance(1)
    case.snapshot.update(key={**first_key, "group_id": "R:other"}, orders=[order(case, "shipped")])
    recommendation, sale = recheck(case)
    assert recommendation["state"] == sale["state"] == "unknown"
    assert "association_unverified" in sale["reasons"]
    case.snapshot.clear()
    case.snapshot["observed_at"] = current_time - 1
    recommendation, sale = recheck(case)
    assert recommendation["state"] == sale["state"] == "unknown"
    assert "stale_observation" in sale["reasons"]
    start(case, posting_binding_id="other-binding")
    assert posts(case) == []
    with pytest.raises(KeyError):
        case.service.group_product_posts.recheck(case.original["event_id"])
    assert original_sale["state"] == "no_evidence"


def test_reader_rejects_foreign_order_and_cannot_recheck_a_confirmed_repeat(case):
    repeat = offer(case, "重复：" + case.original["content"]["text"])
    repeat["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = case.original["message_id"]
    case.ingest(repeat)
    case.run()
    with pytest.raises(KeyError):
        case.service.group_product_posts.recheck(repeat["event_id"])
    assert not case.requests
    case.snapshot["orders"] = [{**order(case, "shipped"), "product_id": "other-phone"}]
    recommendation, sale = recheck(case)
    assert recommendation["state"] == sale["state"] == "unknown"
    assert "orders_unverified" in sale["reasons"]


def test_two_originals_with_same_link_have_independent_evidence(case):
    first = case.original
    second = offer(case, "不同原帖：" + first["content"]["text"])
    case.ingest(second)
    case.run()
    case.snapshot["orders"] = [order(case, "shipped")]
    case.service.group_product_posts.recheck(first["event_id"])
    rows = {item["event_id"]: item for item in posts(case)}
    assert rows[first["event_id"]]["first_sale"]["state"] == "confirmed"
    assert rows[second["event_id"]]["first_sale"]["state"] == "unknown"
    assert not case.backend.queries and not case.messenger.sends


def test_verified_claim_before_original_is_applied_only_when_that_post_is_collected(case):
    earlier = int(case.clock())
    original = offer(case, "较晚收到的原帖：" + case.original["content"]["text"], occurred_at=earlier + 2)
    inverted = claim(case, quoted=original, occurred_at=earlier + 1)
    case.ingest(inverted)
    case.clock.advance(1)
    wrong_author = claim(case, quoted=original)
    wrong_author["content"]["wecom_posting"]["quoted_sender_id"] = "other-seller"
    case.ingest(wrong_author)
    evidence = claim(case, quoted=original)
    case.ingest(evidence)
    assert case.ingest(evidence)["status"] == "duplicate"
    case.run()
    assert view(case)[1]["state"] == "unknown"
    with pytest.raises(KeyError):
        case.service.group_product_posts.recheck(original["event_id"])

    start(case)
    case.ingest(original)
    case.run()
    case.service.group_product_posts.recheck(original["event_id"])
    rows = {item["event_id"]: item for item in posts(case)}
    post = rows[original["event_id"]]
    assert post["recommendation"]["state"] == "excluded"
    assert post["first_sale"]["state"] == "claimed"
    assert post["first_sale"]["first"]["event_id"] == evidence["event_id"]
    assert post["first_sale"]["first"]["occurred_at"] == evidence["occurred_at"]
    assert post["first_sale"]["coverage"]["claims_complete"] is True
    assert rows[case.original["event_id"]]["first_sale"]["state"] == "unknown"
    start(case)
    assert case.ingest(evidence)["status"] == "duplicate"
    assert case.ingest(original)["status"] == "duplicate"
    assert next(item for item in posts(case) if item["event_id"] == original["event_id"]) == post
    assert not case.backend.executions and not case.messenger.sends


def test_early_claims_never_attach_to_non_post_or_replace_its_target(case):
    non_post = case.event("普通消息", sender="seller")
    case.ingest(claim(case, quoted=non_post))
    case.run()
    replacement = offer(case, "独立原帖：" + case.original["content"]["text"])
    case.ingest(non_post)
    case.ingest(replacement)
    case.run()
    case.service.group_product_posts.recheck(replacement["event_id"])
    rows = {item["event_id"]: item for item in posts(case)}
    assert set(rows) == {case.original["event_id"], replacement["event_id"]}
    assert rows[replacement["event_id"]]["first_sale"]["state"] == "no_evidence"
