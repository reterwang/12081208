"""Participation is counted from accepted inbound sources, independently of sends."""

from middle_platform.sale_metrics import sale_metrics
from tests.test_group_posting_compliance import PostingHarness, PURCHASE, forbid_network


def test_daily_buyers_follow_beijing_source_time_and_deduplicate_real_people(tmp_path):
    group = PostingHarness(tmp_path)
    group.start(reminders=False)
    first = int(group.clock())
    for sender in ("buyer", "buyer", "buyer-alias", "another-buyer", "employee"):
        event = group.event(PURCHASE, sender=sender)
        group.ingest(event)
        group.ingest(event)
        group.run()
    group.ingest(group.event("1", sender="claimant", quote_status="linked", quoted=event))
    group.run()
    group.clock.advance(14 * 3600)
    group.ingest(group.event(PURCHASE, sender="buyer"))
    group.run()
    data = {"posts": [], "records": [], "actions": [
        {"action_id": "a", "status": "submitted", "submitted_at": first - 1800},
        {"action_id": "b", "status": "submitted", "submitted_at": first + 31},
        {"action_id": "c", "status": "unknown", "submitted_at": first - 10},
    ]}
    today, yesterday = sale_metrics(group.service, group.route, data)["daily"]
    assert yesterday == {
        "date": "2026-11-13", "buyers": 2, "purchases": 4, "working_buyers": 2,
        "working_purchases": 4, "sellers": 0, "first_buyers": 2, "buyer_share": 4 / 5,
        "after_30m": 3, "sale_rate": None,
    }
    assert today["date"] == "2026-11-14" and today["buyers"] == today["purchases"] == 1
    assert today["first_buyers"] == today["after_30m"] == today["working_buyers"] == 0
    assert not sale_metrics(group.service, {**group.route, "group_id": "R:other"}, data)["daily"]


def test_each_funnel_stage_uses_its_own_identity(tmp_path):
    group = PostingHarness(tmp_path)
    group.start(reminders=False)
    post = {"message_id": "one", "merchant_id": "seller", "occurred_at": group.clock()}
    paid = {"confirmed": True, "eligible": True, "commodity_id": "phone", "paid_at": group.clock() + 1}
    action = {"action_id": "quote", "submitted_at": group.clock(), "status": "submitted"}
    data = {
        "posts": [{**post, "event_id": str(i), "commodity_id": product} for i, product in
                  enumerate(["phone", "phone", "other", ""])],
        "records": [{**paid, "order_id": "a"}, {**paid, "order_id": "a"},
                    {**paid, "order_id": "b", "rate_limited": True}, {"order_id": "pending"}],
        "actions": [action, action, {"action_id": "unverified", "status": "unknown"}],
    }
    metrics = sale_metrics(group.service, group.route, data)
    day, = metrics.pop("daily")
    assert metrics == {"post_count": 1, "slot_count": 4, "product_count": 2, "confirmed_count": 2,
                       "eligible_count": 2, "limited_count": 1, "submitted_count": 1}
    assert day["sale_rate"] == .5 and day["sellers"] == 1 and day["buyer_share"] is None


def test_repost_after_payment_does_not_count_as_another_days_sale(tmp_path):
    group = PostingHarness(tmp_path)
    group.start(reminders=False)
    first = group.clock()
    data = {
        "posts": [{"merchant_id": "seller", "commodity_id": "phone", "event_id": str(i),
                   "message_id": str(i), "occurred_at": first + i * 86400} for i in range(2)],
        "records": [{"confirmed": True, "commodity_id": "phone", "order_id": "paid", "paid_at": first + 1}],
        "actions": [],
    }
    today, yesterday = sale_metrics(group.service, group.route, data)["daily"]
    assert yesterday["sale_rate"] == 1 and today["sale_rate"] == 0
