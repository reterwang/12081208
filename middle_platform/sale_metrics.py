"""Read-only, route-scoped sale and participation metrics for the workbench."""

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime

from .inbound import is_wecom_recovery
from .sale_copy import purchase_posts
from .wecom_group_rules import BEIJING, _minutes, route_key


def _merchant_messages(trade, route):
    for batch in trade.store.list("batch"):
        merchant = batch.get("merchant_id")
        if (batch.get("group_id") != route["group_id"] or batch.get("state") != "processed"
                or not merchant or batch.get("member_role") == "employee"):
            continue
        for event in batch.get("events", []):
            if (event.get("sender_id") != batch.get("sender_id") or is_wecom_recovery(event)
                    or not trade.group_product_posts._accepted(event, batch["id"], route)):
                continue
            posting = event.get("content", {}).get("wecom_posting") or {}
            if posting.get("confirmed_duplicate_of_message_id"):
                continue
            check = trade.store.action("posting-check:" + event["event_id"]) or {}
            if (check.get("outcome") or {}).get("patrol_exemption") != "employee":
                yield event, merchant


def _day(seconds):
    return datetime.fromtimestamp(seconds, BEIJING).date()


def _participation(trade, route, data, submitted):
    settings = trade.group_rules._settings(route_key(route))
    start = _minutes(settings["work_start"])
    end = _minutes(settings["work_end"], end=True)
    times = sorted(action["submitted_at"] for action in submitted.values() if action.get("submitted_at"))
    purchases, messages = defaultdict(dict), defaultdict(dict)
    sellers, products, sold = defaultdict(set), defaultdict(set), defaultdict(set)
    for event, demand in purchase_posts(trade, route):
        at = event["occurred_at"]
        purchases[_day(at)][event["event_id"]] = (demand["merchant_id"], at)
    for event, merchant in _merchant_messages(trade, route):
        messages[_day(event["occurred_at"])][event["event_id"]] = merchant
    # Pre-activation seller activity is in the existing, scope-partitioned product archive.
    for post in trade.store.list("group_product_post"):
        if all(post.get(key) == route[key] for key in ("group_id", "binding_id", "account_id")):
            sellers[_day(post["occurred_at"])].add(post["merchant_id"])
    last_payment = defaultdict(int)
    for row in data["records"]:
        if row.get("confirmed") and row.get("commodity_id") and row.get("paid_at"):
            product = row["commodity_id"]
            last_payment[product] = max(last_payment[product], row["paid_at"])
    for post in data["posts"]:
        day = _day(post["occurred_at"])
        sellers[day].add(post["merchant_id"])
        if product := post.get("commodity_id"):
            products[day].add(product)
            if last_payment[product] > post["occurred_at"]:
                sold[day].add(product)
    daily = []
    previous_buyers = set()
    for day in sorted(purchases.keys() | messages.keys() | sellers.keys()):
        buyers, working = set(), set()
        after, working_count = 0, 0
        for merchant, at in purchases[day].values():
            buyers.add(merchant)
            local = datetime.fromtimestamp(at, BEIJING)
            if start <= local.hour * 60 + local.minute < end:
                working.add(merchant)
                working_count += 1
            # Only the latest earlier submission matters, even when windows overlap.
            index = bisect_left(times, at)
            if index and at - times[index - 1] <= 1800:
                after += 1
        speakers = messages[day].values()
        buyer_messages = sum(merchant in buyers for merchant in speakers)
        daily.append({
            "date": day.isoformat(), "buyers": len(buyers), "purchases": len(purchases[day]),
            "working_buyers": len(working), "working_purchases": working_count,
            "sellers": len(sellers[day]), "first_buyers": len(buyers - previous_buyers),
            "buyer_share": buyer_messages / len(speakers) if speakers else None, "after_30m": after,
            "sale_rate": len(sold[day]) / len(products[day]) if products[day] else None,
        })
        previous_buyers.update(buyers)
    return daily[::-1]


def sale_metrics(trade, route, data):
    posts = data["posts"]
    submitted = {row["action_id"]: row for row in data["actions"] if row["status"] == "submitted"}

    def order_count(flag):
        return len({row["order_id"] for row in data["records"] if row.get(flag) and row.get("order_id")})

    return {
        "post_count": len({row["message_id"] for row in posts}),
        "slot_count": len({row["event_id"] for row in posts}),
        "product_count": len({row["commodity_id"] for row in posts if row.get("commodity_id")}),
        "confirmed_count": order_count("confirmed"), "eligible_count": order_count("eligible"),
        "limited_count": order_count("rate_limited"), "submitted_count": len(submitted),
        "daily": _participation(trade, route, data, submitted),
    }
