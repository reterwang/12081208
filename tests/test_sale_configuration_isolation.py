"""Run existing offline trade workflows on both sides of the sale switch (T24)."""

import pytest

from tests.test_sale_configuration import activate
from tests.test_workbench_group_product_evidence import claim, recheck, view
from tests.test_workbench_wecom_group_arrival_push import configure as configure_arrival
from tests.test_workbench_wecom_group_arrivals import admit
from tests.test_workbench_wecom_group_replies import replies
from tests.test_workbench_wecom_group_rules import case, enable, offline, purchase, records, run
from tests.test_workbench_wecom_new_seller import at, post, reviewed, seller


pytestmark = pytest.mark.parametrize("enabled", [False, True], ids=["disabled", "enabled"])


def configure(case, enabled):
    assert activate(case, case.route, 0).status_code == 200
    if not enabled:
        assert activate(case, case.route, 1, enabled=False).status_code == 200
    assert case.service.sale_configuration.effective(case.route)["enabled"] is enabled
    case.clock.advance(1)

    def no_orders(posts):
        return {item["event_id"]: {"commodity_id": "fixture-product", "commodity_title": "iPhone 15 Pro 256G",
                "seller_uid": "fixture-seller", "commodity_state": 1, "orders": []} for item in posts}

    case.service.sale_announcements.reader = no_orders


def check_no_payment(case, original, enabled):
    snapshot = case.service.sale_announcements.snapshot(case.route)
    expected = [original["event_id"]] if enabled else []
    assert [row["event_id"] for row in snapshot["posts"]] == expected
    assert all(row["verified"] for row in snapshot["posts"])
    assert not snapshot["records"] and not snapshot["actions"] and not case.messenger.sends


def test_supply_recheck_and_claim_remain_independent_of_payment(replies, enabled):
    configure(replies, enabled)
    replies.original = admit(replies)
    recommendation, sale = recheck(replies)
    assert recommendation["state"] == "recommendable" and sale["state"] == "no_evidence"
    quoted = claim(replies)
    replies.ingest(quoted)
    run(replies, 31)
    recommendation, sale = view(replies)
    assert recommendation["state"] == "excluded" and sale["state"] == "confirmed"
    evidence, = sale["evidence"]
    assert evidence["kind"] == "claim" and evidence["event_id"] == quoted["event_id"]
    assert not replies.channel.calls
    check_no_payment(replies, replies.original, enabled)


def test_purchase_reply_and_arrival_preserve_their_own_quote_targets(replies, enabled):
    configure(replies, enabled)
    enable(replies)
    enable(replies, rule="purchase_followup")
    configure_arrival(replies, quote=True, mention=False)
    replies.roster.append({"merchant_id": "seller", "member_id": "seller", "current": True, "verified": True})
    buy = purchase(replies)
    run(replies, 300)
    empty = records(replies)[buy["event_id"]]
    assert empty["state"] == "empty" and empty["first_reply"]["actions"][0]["status"] == "submitted"
    original = admit(replies, advance=10)
    arrival = records(replies)[buy["event_id"]]["arrival_push"]
    assert arrival["trigger"]["event_id"] == original["event_id"]
    assert arrival["actions"][0]["status"] == "submitted"
    assert [(call["operation"], call["quote"]["event_id"]) for call in replies.channel.calls] == [
        ("native_quote", buy["event_id"]), ("native_quote", original["event_id"])]
    check_no_payment(replies, original, enabled)


def test_new_seller_exposure_keeps_original_qualification(seller, enabled):
    configure(seller, enabled)
    seller.clock.now = at(4)
    original = post(seller)
    result = reviewed(seller, original)
    assert result["day"] == 4 and result["status"] == "submitted"
    assert result["first_post"]["message_id"] == seller.history[0]["message_id"]
    action, = seller.channel.calls
    assert action["operation"] == "native_quote" and action["quote"]["event_id"] == original["event_id"]
    check_no_payment(seller, original, enabled)
