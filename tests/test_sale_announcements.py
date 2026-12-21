"""End-to-end offline sale announcements through ordinary WeCom ingestion and cycles."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event

import pytest

from middle_platform import sale_announcements
from middle_platform.recognition import CatalogTradeRecognizer
from middle_platform.wecom_group_outbound import OfflineWeComChannel, WeComExecChannel, WeComGroupOutbound
from middle_platform.wecom_group_rules import BEIJING, route_key
from tests.test_catalog_purchase_trade import ScriptedModel, catalog, tool_call
from tests.test_doris_supply import QueuedClient, backend as supply_backend, commodity
from tests.test_group_posting_compliance import PostingHarness, forbid_network
from tests.test_sale_facts import ORDER, PHONE, SINGLE, reader
from tests.test_workbench_wecom_group_rules import run


PATH = "/api/workbench/bridge/sale-announcements"
LINK = "#小程序://侠客汇/"


class Sales(PostingHarness):
    def __init__(self, directory):
        super().__init__(directory)
        self.sellers = {"seller", "seller-b", "seller-c"}
        self.native = OfflineWeComChannel(lambda route: {"route": route, "operations": ["native_quote"]},
                                        lambda route: {"route": route, "members": [
                                            {"member_id": s, "merchant_id": s, "verified": True, "current": True}
                                            for s in self.sellers]})
        self.facts = {}
        self.sale_routes = [self.route]
        self.restart()
        self.whitelist()
        self.activate(True)

    def restart(self):
        self.start(enabled=False, reminders=False, wecom_group_mode="production",
                   group_route_reader=lambda: [{"route": route, "name": route["group_id"]} for route in self.sale_routes])
        self.engine = self.service.sale_announcements
        self.engine.reader = self.read
        self.engine.outbound = WeComGroupOutbound(self.store, self.clock, self.native, self.service.wecom_source_current)

    def whitelist(self, sale_announcement=False, *, intake=True):
        whitelist = self.service.group_whitelist
        snapshot = whitelist.snapshot()
        whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
                        "selections": [{"route": route, "category": "production", "intake": intake,
                                        "outbound": False, "sale_announcement": sale_announcement}
                                       for route in self.sale_routes]}, "admin")

    def activate(self, enabled):
        config = self.client.get(PATH).json
        response = self.client.put(PATH + "/activation", headers=self.csrf, json={
            "route": self.route, "enabled": enabled, "expected_version": config["activation_version"]})
        assert response.status_code == 200, response.text
        self.clock.advance(1)

    def configure(self, **changes):
        entry = self.client.get(PATH).json["global"]
        response = self.client.put(PATH, headers=self.csrf, json={
            "route": None, "expected_version": entry["version"], "expected_global_version": entry["version"],
            "modes": {}, "values": {**entry["values"], **changes}})
        assert response.status_code == 200, response.text

    def read(self, posts):
        return {p["event_id"]: self.facts[p["short_link"]] for p in posts if p["short_link"] in self.facts}

    def use_exec_channel(self, transport, client_for=lambda route: 1):
        channel = WeComExecChannel(transport=transport, client_for=client_for, roster_reader=self.native.roster,
                                   merchant_for=lambda route, sender: sender)
        self.engine.outbound = WeComGroupOutbound(self.store, self.clock, channel, self.service.wecom_source_current)

    def post(self, *codes, sender="seller", duplicate=None, titles=None, **envelope):
        links = [LINK + code for code in codes]
        lines = []
        for code, link in zip(codes, links):
            title = (titles or {}).get(code, "iPhone 15 Pro 256G")
            self.facts.setdefault(link, {"commodity_id": code, "seller_uid": "uid-" + sender,
                "commodity_title": title, "commodity_state": 1, "orders": [], "reason": ""})
            lines.append(f"出 {title} 价格 3200 {link}")
        text = "\n".join(lines)
        event = self.event(text, sender=sender, **envelope)
        if duplicate:
            event["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = duplicate["message_id"]
        self.recognizer.plans[text] = [{"intent": "sell", "filters": {"model": "iPhone 15 Pro"},
                                        "source_message_ids": [event["event_id"]], "source_links": links}]
        self.ingest(event)
        return event

    def pay(self, code, at=None, **overrides):
        fact = self.facts[LINK + code]
        order = {"order_id": "order-" + code, "seller_uid": fact["seller_uid"], "state": 1, "order_status": 20,
                 "order_pay_time": int(self.clock()) if at is None else at, **overrides}
        fact["orders"].append(order)
        return order

    def data(self):
        return self.engine.snapshot(self.route)

    def records(self):
        return {record["order_id"]: record for record in self.data()["records"]}


@pytest.fixture
def sales(tmp_path):
    return Sales(tmp_path)


def on_next_copy(monkeypatch, effect):
    compose = sale_announcements.compose_sale

    def compose_once(*args):
        monkeypatch.setattr(sale_announcements, "compose_sale", compose)
        result = compose(*args)
        effect()
        return result

    monkeypatch.setattr(sale_announcements, "compose_sale", compose_once)


@pytest.mark.parametrize("title, elapsed, text, kind", [
    ("iPhone 15 Pro 256G", 480, "秒出", "fast"),
    ("", 600, "秒出", "fast"),
    ("iPhone 15 Pro 256G", 601, "已售", "normal"),
])
def test_regular_cycle_preserves_case_original_and_payment_time(sales, title, elapsed, text, kind):
    event = sales.post("AaBbcC", titles={"AaBbcC": title})
    sales.ingest(event)
    sales.run()
    assert len(sales.data()["posts"]) == 1
    assert sales.data()["posts"][0]["short_link"] == LINK + "AaBbcC"
    assert sales.store.list("batch")[0]["member_role"] == "merchant"
    assert not sales.native.calls
    paid = event["occurred_at"] + elapsed
    sales.pay("AaBbcC", paid)
    run(sales, paid + 60 - sales.clock())
    call, = sales.native.calls
    assert call["operation"] == "native_quote" and not call["mention_member_ids"] and call["route"] == sales.route
    assert call["quote"] == {**{k: event[k] for k in ("sender_id", "message_id", "event_id")},
                             "text": event["content"]["text"]}
    assert call["text"] == text
    record, = sales.data()["records"]
    assert record["elapsed_seconds"] == elapsed and record["discovered_at"] == sales.clock()
    assert record["confirmed"] and record["eligible"] and record["status"] == "submitted"
    action, = sales.data()["actions"]
    assert action["action_id"] == record["action_id"] and action["receipt_id"]
    assert action["status"] == "submitted" and action["delivery"] == "unverified"
    view = sales.client.post(PATH + "/records", headers=sales.csrf, json={"route": sales.route}).json
    assert view["actions"] == [action] and action["text"] == text
    assert action["types"] == [kind] and action["ai"] is False
    assert view["records"] == [record] and view["posts"][0]["source_text"] == event["content"]["text"]
    assert view["metrics"]["submitted_count"] == view["metrics"]["confirmed_count"] == 1
    assert not sales.channel.calls


@pytest.mark.parametrize("with_post_reader", [False, True], ids=["sale-only", "with-post-reader"])
def test_same_order_quotes_each_posting_group_once_with_independent_timing_and_limits(sales, with_post_reader):
    if with_post_reader:
        sales.service.group_product_posts.evidence.reader = lambda key: None
    second = {**sales.route, "group_id": "R:second"}
    third = {**sales.route, "group_id": "R:third"}
    original = sales.service.sale_configuration.effective(sales.route)
    first = sales.post("shared")
    sales.run()
    sales.sale_routes.extend([second, third])
    sales.whitelist(True)
    assert sales.service.sale_configuration.effective(sales.route) == original
    sales.configure(daily_limit=1)
    sales.clock.advance(601)
    other = sales.post("shared", group=second["group_id"])
    sales.run()
    latest = sales.post("shared")
    sales.run()
    paid = sales.pay("shared")["order_pay_time"]
    sales.engine.run()
    sales.restart()
    sales.engine.run()
    assert len(sales.native.calls) == 2
    calls = {call["route"]["group_id"]: call for call in sales.native.calls}
    assert calls[sales.route["group_id"]]["quote"]["event_id"] == latest["event_id"]
    assert calls[second["group_id"]]["quote"]["event_id"] == other["event_id"]
    keys = set()
    for route, start, text in ((sales.route, first, "已售"), (second, other, "秒出")):
        data = sales.service.sale_configuration.records({"route": route})
        record, = data["records"]
        action, = data["actions"]
        assert record["order_id"] == "order-shared" and record["status"] == "submitted"
        assert record["elapsed_seconds"] == paid - start["occurred_at"]
        assert action["number"] == action["seller_count"] == data["metrics"]["submitted_count"] == 1
        assert action["text"] == text and action["route"] == route
        keys.add(action["action_id"])
    assert len(keys) == 2
    assert sales.engine.snapshot(third) == {"posts": [], "records": [], "actions": []}


@pytest.mark.parametrize("switch", ["intake", "sale_announcement"])
def test_whitelist_reactivation_never_resumes_old_sale_tracking(sales, switch):
    sales.post("before")
    sales.run()
    previous = sales.service.sale_configuration.effective(sales.route)
    sales.whitelist(switch == "intake", intake=switch != "intake")
    assert not sales.service.sale_configuration.effective(sales.route)["enabled"]
    sales.pay("before")
    sales.post("during")
    sales.clock.advance(2)
    sales.whitelist(True)
    sales.restart()
    current = sales.service.sale_configuration.effective(sales.route)
    assert current["activation_id"] != previous["activation_id"] and current["activated_at"] > previous["activated_at"]
    sales.pay("during")
    fresh = sales.post("after")
    sales.run()
    sales.pay("after")
    sales.engine.run()
    assert list(sales.records()) == ["order-after"]
    call, = sales.native.calls
    assert call["quote"]["event_id"] == fresh["event_id"]


def test_only_a_verified_order_on_the_exact_product_can_trigger(sales):
    first = sales.post("skuA")
    sales.run()
    second = sales.post("skua")
    sales.run()
    sales.facts[LINK + "skuA"]["commodity_state"] = 2
    sales.facts[LINK + "unused"] = {**sales.facts[LINK + "skuA"], "commodity_id": "unused", "orders": []}
    sales.pay("unused")
    order = sales.pay("skua", order_status=10, middle_ground_order_status=20)
    sales.ingest(sales.event("1", quote_status="resolved", quoted=first))
    sales.run()
    assert not sales.native.calls
    assert set(sales.records()) == {"order-skua"}
    assert sales.records()["order-skua"]["status"] == "pending"
    assert sales.records()["order-skua"]["middle_ground_order_status"] == 20
    sales.facts[LINK + "skuA"]["commodity_state"] = 5
    order.update(order_status=20, middle_ground_order_status=10)
    run(sales)
    assert sales.records()["order-skua"]["middle_ground_order_status"] == 10
    assert [call["quote"]["message_id"] for call in sales.native.calls] == [second["message_id"]]


def test_query_gaps_remain_visible_and_can_recover(sales):
    sales.post("single")
    sales.engine.reader = lambda posts: 1 / 0
    sales.run()
    assert "查询异常" in sales.data()["posts"][0]["reason"]
    sales.pay("single")
    sales.engine.reader = lambda posts: {}
    run(sales)
    assert "覆盖不完整" in sales.data()["posts"][0]["reason"]
    sales.engine.reader = sales.read
    for reason in ("短链未指向有效单品", "短链指向冲突", "商品卖家与发帖商户不符"):
        sales.facts[LINK + "single"]["reason"] = reason
        run(sales)
        assert sales.data()["posts"][0]["reason"] == reason
        assert not sales.native.calls
    sales.facts[LINK + "single"]["reason"] = ""
    run(sales)
    assert len(sales.native.calls) == 1


@pytest.mark.parametrize("expires", [False, True])
def test_preflight_outage_before_reservation_can_recover_only_while_fresh(sales, expires):
    first = sales.post("last-minute")
    sales.run()
    deadline = first["occurred_at"] + 86400
    sales.pay("last-minute", at=deadline - 1)
    sales.clock.advance(deadline + 5 - sales.clock())
    discovered = sales.clock()

    def outage_after_lookup(posts):
        sales.engine.reader = lambda slots: {}
        return sales.read(posts)

    sales.engine.reader = outage_after_lookup
    sales.engine.run()
    row, = sales.data()["records"]
    assert row["status"] == "pending" and "复核" in row["reason"]
    assert row["discovered_at"] == discovered and not sales.native.calls and not sales.data()["actions"]
    sales.restart()
    run(sales, 1800 if expires else 5)
    run(sales, 1)
    row, = sales.data()["records"]
    assert row["discovered_at"] == discovered
    if expires:
        assert row["status"] == "skipped" and "有效期" in row["reason"]
        assert not sales.data()["actions"] and not sales.native.calls
    else:
        assert row["status"] == "submitted" and len(sales.native.calls) == 1
        action, = sales.data()["actions"]
        assert action["number"] == 1


def test_each_order_requires_matching_seller_valid_record_and_paid_timestamp(sales):
    post = sales.post("item")
    sales.run()
    for status in (10, 110, 111, 120, 220, 230, 240, 888, 190, 191, 200, 210):
        sales.pay("item", order_id=str(status), order_status=status)
    sales.pay("item", order_id="other", seller_uid="other")
    sales.pay("item", order_id="invalid", state=0)
    sales.pay("item", order_id="before", at=post["occurred_at"] - 1)
    sales.pay("item", order_id="missing", order_pay_time=None)
    sales.pay("item", order_id="future", at=int(sales.clock()) + 1)
    for status in (20, 30, 40, 41, 50, 60, 90, 91):
        sales.pay("item", post["occurred_at"] + 30, order_id=str(status), order_status=status)
    run(sales)
    records = sales.records()
    assert all(records[key]["status"] == "skipped" for key in ("190", "191", "200", "210", "before"))
    assert all(records[key]["status"] == "pending" for key in (
        "other", "invalid", "missing", "future", "10", "110", "111", "120", "220", "230", "240", "888"))
    action, = sales.data()["actions"]
    assert action["order_ids"] == ["20", "30", "40", "41", "50", "60", "90", "91"]
    assert action["commodity_ids"] == ["item"] and action["text"] == "秒出"
    assert sum(r["confirmed"] for r in records.values()) == 8


def test_first_post_starts_clock_latest_before_payment_is_quoted(sales):
    first = sales.post("first")
    sales.run()
    for code, after in (("second", 90), ("third", 120), ("late", 126)):
        sales.clock.advance(first["occurred_at"] + after * 60 - sales.clock())
        sales.facts[LINK + code] = sales.facts[LINK + "first"]
        event = sales.post(code)
        if code == "third":
            target = event
        sales.run()
    sales.pay("first", first["occurred_at"] + 125 * 60)
    run(sales, 29)
    record, = sales.data()["records"]
    assert record["elapsed_seconds"] == 125 * 60
    assert record["message_id"] == target["message_id"]
    assert sales.native.calls[0]["quote"]["text"] == target["content"]["text"]
    assert sales.native.calls[0]["text"] == "已售"
    assert len(sales.data()["posts"]) == 4


@pytest.mark.parametrize("shared_code, delayed", [("AbC9", False), ("other-link", False), ("other-link", True)])
def test_link_shared_by_another_member_before_payment_is_quoted_once(sales, shared_code, delayed):
    first = sales.post("AbC9")
    sales.engine.reader = reader([SINGLE], [PHONE], [], [])
    sales.run()
    latest = sales.post(shared_code, sender="seller-b")
    paid = latest["occurred_at"] + 5
    alias = {**SINGLE, "wx_link": LINK + shared_code}
    order = {**ORDER, "order_pay_time": paid}
    # The newer post is waiting for recognition when the first order query completes.
    alias_lookup = []
    if shared_code != "AbC9":
        alias_lookup.append([] if delayed else [alias])
    # The platform may still be missing the link when the repost is archived.
    before_sync = [[SINGLE], [PHONE], [], [order]] if delayed else []
    sales.engine.reader = reader([SINGLE], [PHONE], [], [order], *alias_lookup, *before_sync,
                                 [SINGLE, alias], [PHONE], [], [order], [alias], [PHONE], [], [order],
                                 [SINGLE, alias], [PHONE], [], [order])
    run(sales, 10)
    discovery = sales.clock()
    assert sales.records()["91"]["status"] == "pending" and not sales.data()["actions"] and not sales.native.calls
    run(sales, 21)
    if delayed:
        assert sales.records()["91"]["status"] == "pending" and not sales.data()["actions"] and not sales.native.calls
        run(sales, 1)
    run(sales, 1)
    call, = sales.native.calls
    assert call["quote"]["message_id"] == latest["message_id"]
    assert call["quote"]["sender_id"] == "seller-b"
    assert call["quote"]["text"] == latest["content"]["text"]
    record, = sales.data()["records"]
    assert record["seller_uid"] == "701" and record["status"] == "submitted"
    assert record["discovered_at"] == discovery
    assert record["elapsed_seconds"] == paid - first["occurred_at"]
    assert not sales.engine.reader.client.responses


def test_unrelated_pending_links_do_not_hold_up_a_verified_sale(sales):
    original = sales.post("AbC9")
    sales.engine.reader = reader([SINGLE], [PHONE], [], [])
    sales.run()
    sales.post("another", "collection", "ambiguous")
    order = {**ORDER, "order_pay_time": int(sales.clock()) + 5}
    other = {**SINGLE, "wx_link": LINK + "another", "object_id": 124}
    collection = {**SINGLE, "wx_link": LINK + "collection", "object_type": "COLLECTION"}
    conflict = {**SINGLE, "wx_link": LINK + "ambiguous"}
    sales.engine.reader = reader([SINGLE], [PHONE], [], [order],
                                 [other, collection, conflict, {**conflict, "object_id": 125}],
                                 [SINGLE], [PHONE], [], [order])
    run(sales, 10)
    call, = sales.native.calls
    assert call["quote"]["message_id"] == original["message_id"]
    assert not sales.engine.reader.client.responses


def test_repeatedly_missing_short_link_does_not_block_other_members_after_intake(sales):
    original = sales.post("AbC9")
    sales.engine.reader = reader([SINGLE], [PHONE], [], [])
    sales.run()
    unknown = sales.post("unknown", sender="seller-b")
    order = {**ORDER, "order_pay_time": unknown["occurred_at"] + 5}
    lookup = [[SINGLE], [PHONE], [], [order]]
    sales.engine.reader = reader(*lookup)
    sales.run()
    assert sales.records()["91"]["status"] == "pending" and not sales.native.calls
    sales.restart()
    sales.engine.reader = reader(*lookup, *lookup)
    run(sales, 1)
    call, = sales.native.calls
    assert call["quote"]["message_id"] == original["message_id"]
    missing, = [post for post in sales.data()["posts"] if post["message_id"] == unknown["message_id"]]
    assert missing["reason"] == "未查到完全匹配的短链" and not missing["verified"]


def test_link_to_another_product_with_a_missing_index_only_delays_that_product(sales):
    original = sales.post("AbC9")
    sales.post("unindexed", sender="seller-b")
    other = {**SINGLE, "wx_link": LINK + "unindexed", "object_id": 124}
    order = {**ORDER, "order_pay_time": original["occurred_at"] + 5}
    sales.engine.reader = reader([SINGLE, other], [PHONE], [], [order], [SINGLE], [PHONE], [], [order])
    sales.run()
    call, = sales.native.calls
    assert call["quote"]["message_id"] == original["message_id"]
    missing, = [post for post in sales.data()["posts"] if post["short_link"] == other["wx_link"]]
    assert not missing["verified"] and missing["reason"] == "商品索引缺失"


@pytest.mark.parametrize("minutes, expected", [
    (5, "iPhone 15 Pro 256G 秒出"), (4, "iPhone 15 Pro 256G 已售"),
])
def test_repost_uses_quoted_slot_count_but_times_from_the_first_post(sales, minutes, expected):
    sales.configure(fast_minutes=minutes)
    first = sales.post("first")
    sales.run()
    sales.clock.advance(first["occurred_at"] + 180 - sales.clock())
    sales.facts[LINK + "new"] = sales.facts[LINK + "first"]
    target = sales.post("other", "new")
    sales.run()
    paid = first["occurred_at"] + 300
    sales.pay("new", paid)
    run(sales, paid - sales.clock())
    call, = sales.native.calls
    assert call["quote"]["message_id"] == target["message_id"] and call["text"] == expected
    assert sales.records()["order-new"]["elapsed_seconds"] == 300


@pytest.mark.parametrize("missing", ["first", "new"])
def test_temporary_missing_link_keeps_first_time_and_never_quotes_older_post(sales, missing):
    first = sales.post("first")
    sales.run()
    sales.clock.advance(first["occurred_at"] + 7200 - sales.clock())
    sales.facts[LINK + "new"] = sales.facts[LINK + "first"]
    target = sales.post("new")
    sales.run()
    sales.pay("first", target["occurred_at"] + 300)
    fact = sales.facts.pop(LINK + missing)
    run(sales, target["occurred_at"] + 310 - sales.clock())
    discovery = sales.clock()
    if missing == "new":
        pending = sales.records()["order-first"]
        assert pending["status"] == "pending" and not pending["eligible"]
        assert not sales.native.calls and not sales.data()["actions"]
        sales.facts[LINK + missing] = fact
        run(sales, 10)
    record = sales.records()["order-first"]
    assert record["status"] == "submitted" and record["discovered_at"] == discovery
    assert record["elapsed_seconds"] == 7500 and record["message_id"] == target["message_id"]
    call, = sales.native.calls
    assert call["quote"]["message_id"] == target["message_id"]


@pytest.mark.parametrize("missing", ["first", "new"])
def test_never_resolved_link_waits_for_correct_first_and_last_post(sales, missing):
    first = sales.post("first")
    fact = sales.facts[LINK + "first"]
    if missing == "first":
        sales.facts[LINK + "first"] = {"reason": "未查到完全匹配的短链"}
    sales.run()
    sales.clock.advance(first["occurred_at"] + 7200 - sales.clock())
    target = sales.post("new")
    if missing == "new":
        del sales.facts[LINK + "new"]
    else:
        sales.facts[LINK + "new"] = fact
    sales.run()
    sales.pay("first" if missing == "new" else "new", target["occurred_at"] + 300)
    run(sales, target["occurred_at"] + 310 - sales.clock())
    discovery = sales.clock()
    record, = sales.data()["records"]
    assert record["status"] == "pending" and not record["eligible"]
    assert record["elapsed_seconds"] is None and record["discovered_at"] == discovery
    assert not sales.native.calls and not sales.data()["actions"]
    sales.restart()
    run(sales, 10)
    assert not sales.native.calls
    sales.facts[LINK + missing] = fact
    run(sales, 10)
    record, = sales.data()["records"]
    assert record["status"] == "submitted" and record["discovered_at"] == discovery
    assert record["elapsed_seconds"] == 7500 and record["message_id"] == target["message_id"]
    call, = sales.native.calls
    assert call["quote"]["message_id"] == target["message_id"]


@pytest.mark.parametrize("query_fails", [False, True])
def test_unresolved_repost_expires_even_if_the_order_query_fails(sales, query_fails):
    sales.configure(freshness_minutes=1)
    sales.post("first")
    sales.run()
    sales.post("new")
    del sales.facts[LINK + "new"]
    sales.run()
    sales.pay("first")
    run(sales, 1)
    discovery = sales.clock()
    pending = sales.records()["order-first"]
    assert pending["status"] == "pending" and "待核实" in pending["reason"]
    if query_fails:
        sales.engine.reader = lambda posts: {}
    run(sales, 59)
    assert sales.records()["order-first"] == pending
    run(sales, 1)
    stopped = sales.records()["order-first"]
    assert stopped["status"] == "skipped" and "有效期" in stopped["reason"]
    assert stopped["discovered_at"] == discovery and stopped["elapsed_seconds"] is None
    sales.restart()
    sales.facts[LINK + "new"] = sales.facts[LINK + "first"]
    run(sales, 1)
    assert sales.records()["order-first"] == stopped
    assert not sales.native.calls and not sales.data()["actions"]


def test_unresolved_post_outside_tracking_does_not_block_a_new_sale(sales):
    sales.configure(tracking_hours=1)
    first = sales.post("first")
    del sales.facts[LINK + "first"]
    sales.run()
    sales.clock.advance(first["occurred_at"] + 3601 - sales.clock())
    target = sales.post("new")
    sales.run()
    sales.pay("new")
    run(sales, 1)
    call, = sales.native.calls
    assert call["quote"]["message_id"] == target["message_id"]


def test_same_seller_unrelated_link_gaps_do_not_block_verified_sale(sales):
    sales.post("collection", "conflict", "mismatch", "different")
    for code, reason in (("collection", "短链未指向有效单品"), ("conflict", "短链指向冲突"),
                         ("mismatch", "商品卖家与发帖商户不符")):
        sales.facts[LINK + code] = {"reason": reason}
    sales.facts[LINK + "different"]["reason"] = "最新商品状态缺失或冲突"
    sales.run()
    target = sales.post("valid", "unmapped")
    del sales.facts[LINK + "unmapped"]
    sales.run()
    sales.pay("valid")
    run(sales, 1)
    call, = sales.native.calls
    assert call["quote"]["message_id"] == target["message_id"]
    assert sales.records()["order-valid"]["status"] == "submitted"


@pytest.mark.parametrize("repost_after", [7200, 86400 - 2])
def test_repost_still_in_quiet_batch_defers_only_its_order_and_preserves_discovery(sales, repost_after):
    morning = datetime.fromtimestamp(sales.clock(), BEIJING).replace(hour=9, minute=0, second=0)
    sales.clock.advance(morning.timestamp() + 86400 - sales.clock())
    first = sales.post("first")
    sales.run()
    sales.clock.advance(first["occurred_at"] + repost_after - sales.clock())
    sales.facts[LINK + "new"] = sales.facts[LINK + "first"]
    target = sales.post("new")
    sales.pay("first", target["occurred_at"] + 5)
    run(sales, 10)
    discovery = sales.clock()
    pending = sales.records()["order-first"]
    assert pending["status"] == "pending" and pending["discovered_at"] == discovery
    assert not pending["eligible"] and not sales.data()["actions"] and not sales.native.calls
    sales.restart()
    run(sales, 20)
    record = sales.records()["order-first"]
    assert record["status"] == "submitted" and record["discovered_at"] == discovery
    assert record["elapsed_seconds"] == repost_after + 5 and record["message_id"] == target["message_id"]
    call, = sales.native.calls
    assert call["quote"]["text"] == target["content"]["text"]


def test_repost_recognized_during_order_lookup_defers_the_older_quote(sales):
    sales.post("first")
    sales.run()
    sales.facts[LINK + "new"] = sales.facts[LINK + "first"]
    target = sales.post("new")
    sales.clock.advance(5)
    sales.pay("first")
    entered, resume = Event(), Event()

    def reading(posts):
        entered.set()
        assert resume.wait(10)
        return sales.read(posts)

    sales.engine.reader = reading
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker = executor.submit(sales.engine.run)
        try:
            assert entered.wait(5)
            sales.run()
        finally:
            resume.set()
        worker.result(timeout=5)
    assert not sales.native.calls and sales.records()["order-first"]["status"] == "pending"
    sales.engine.reader = sales.read
    run(sales)
    call, = sales.native.calls
    assert call["quote"]["message_id"] == target["message_id"]


@pytest.mark.parametrize("after_payment", [False, True])
def test_delayed_repost_arriving_during_copy_is_checked_before_reservation(sales, after_payment, monkeypatch):
    first = sales.post("first")
    sales.run()
    sales.facts[LINK + "new"] = sales.facts[LINK + "first"]
    paid = sales.pay("first")["order_pay_time"]
    sales.clock.advance(10)
    discovered = sales.clock()
    delayed = []

    def receive_repost():
        delayed.append(sales.post("new", occurred_at=paid + (5 if after_payment else -5)))

    on_next_copy(monkeypatch, receive_repost)
    sales.engine.run()
    if not after_payment:
        assert not sales.native.calls and not sales.data()["actions"]
        assert sales.records()["order-first"]["status"] == "pending"
    else:
        assert len(sales.native.calls) == 1
    sales.run()
    call, = sales.native.calls
    target = first if after_payment else delayed[0]
    assert call["quote"]["message_id"] == target["message_id"]
    assert sales.records()["order-first"]["discovered_at"] == discovered


def test_quiet_batch_does_not_delay_an_unrelated_sale(sales):
    first = sales.post("old")
    sales.post("second", sender="seller-b")
    sales.run()
    sales.post("other", sender="seller-b")
    sales.ingest(sales.event("刚才发的还有货", sender="seller"))
    sales.post("copy", duplicate=first)
    sales.clock.advance(5)
    sales.pay("old")
    sales.pay("second")
    sales.clock.advance(1)
    sales.post("late")
    run(sales, 4)
    assert sales.records()["order-second"]["status"] == "pending"
    assert sales.records()["order-old"]["status"] == "submitted"
    call, = sales.native.calls
    assert call["quote"]["message_id"] == first["message_id"]


def test_duplicate_does_not_extend_tracking_but_new_repost_does(sales):
    first = sales.post("first")
    sales.run()
    sales.clock.advance(24 * 3600 - 120)
    sales.post("first", duplicate=first)
    sales.run()
    sales.pay("first", at=first["occurred_at"] + 86401, order_id="too-late")
    run(sales, 90)
    assert len(sales.data()["posts"]) == 1
    assert sales.records()["too-late"]["status"] == "skipped"
    assert not sales.native.calls
    target = sales.post("first")
    sales.run()
    sales.pay("first", order_id="reposted")
    run(sales)
    assert sales.records()["reposted"]["elapsed_seconds"] == sales.clock() - first["occurred_at"]
    assert sales.native.calls[0]["quote"]["message_id"] == target["message_id"]


def test_poll_once_after_tracking_expires_uses_actual_payment_time(sales):
    post = sales.post("sku")
    sales.run()
    paid = post["occurred_at"] + 86400
    sales.pay("sku", paid - 10, order_id="inside")
    sales.pay("sku", paid + 10, order_id="outside")
    run(sales, paid + 10 - sales.clock())
    assert sales.records()["inside"]["status"] == "submitted"
    assert "跟踪期" in sales.records()["outside"]["reason"]
    sales.engine.reader = lambda _: pytest.fail("expired posts must leave the polling set")
    run(sales, 31)


@pytest.mark.parametrize("initial", ["pending", "sold", "listed"])
def test_unsynced_payment_can_be_confirmed_after_last_tracking_poll(sales, initial):
    post = sales.post("sku")
    sales.run()
    deadline = post["occurred_at"] + 86400
    fact = sales.facts[LINK + "sku"]
    if initial == "pending":
        sales.pay("sku", order_status=10, order_pay_time=None)
    elif initial == "sold":
        fact["commodity_state"] = 2
    run(sales, deadline + 1 - sales.clock())
    assert not sales.native.calls
    fact["orders"].clear()
    sales.pay("sku", deadline - 10)
    run(sales, 9)
    record = sales.records()["order-sku"]
    assert record["status"] == "submitted" and record["discovered_at"] == deadline + 10
    assert record["elapsed_seconds"] == 86390
    call, = sales.native.calls
    assert call["quote"]["message_id"] == post["message_id"]


def test_unsynced_order_polling_ends_after_freshness_window(sales):
    sales.configure(freshness_minutes=1)
    post = sales.post("sku")
    sales.run()
    deadline = post["occurred_at"] + 86400
    sales.pay("sku", order_status=10, order_pay_time=None)
    run(sales, deadline + 1 - sales.clock())
    run(sales, 59)
    closed = sales.records()["order-sku"]
    assert closed["status"] == "skipped" and "跟踪期" in closed["reason"]
    sales.engine.reader = lambda _: pytest.fail("expired evidence window must leave the polling set")
    run(sales, 1)
    assert not sales.native.calls


def test_merge_one_original_distinct_units_and_later_only_new_payments(sales):
    post = sales.post("one", "two", "three", "four", "five", titles={
        "two": "iPhone 15 Pro 512G", "three": "iPhone 14 Pro 256G", "five": "iPhone 13 Pro 128G"})
    sales.run()
    for code, seconds in (("three", 601), ("two", 600), ("one", 480)):
        sales.pay(code, post["occurred_at"] + seconds)
    for code in ("four", "five"):
        sales.pay(code, order_status=10)
    run(sales, post["occurred_at"] + 601 - sales.clock())
    first, = sales.data()["actions"]
    assert len(first["order_ids"]) == 3 and first["types"] == ["fast"]
    assert first["text"] == ("iPhone 15 Pro 256G 秒出\n"
                             "iPhone 15 Pro 512G 秒出\n"
                             "iPhone 14 Pro 256G 已售")
    assert sales.native.calls[0]["text"] == first["text"]
    assert sales.native.calls[0]["quote"]["text"] == post["content"]["text"]
    sales.clock.advance(310)
    sales.facts[LINK + "four"]["orders"][0].update(order_status=20, order_pay_time=int(sales.clock()))
    run(sales)
    fourth = sales.records()["order-four"]
    assert fourth["rate_limited"] and "卖家" in fourth["reason"]
    sales.clock.advance(40 * 60)
    sales.facts[LINK + "five"]["orders"][0].update(order_status=20, order_pay_time=int(sales.clock()))
    run(sales)
    assert len(sales.native.calls) == 2
    assert sales.native.calls[1]["quote"] == sales.native.calls[0]["quote"]
    assert sales.native.calls[1]["text"] == "iPhone 13 Pro 128G 已售"
    assert sales.data()["actions"][1]["order_ids"] == ["order-five"]
    assert sales.records()["order-four"]["status"] == "rate_limited"


def test_same_product_with_two_links_only_counts_one_unit(sales):
    sales.post("one", "same", "different")
    sales.facts[LINK + "same"] = sales.facts[LINK + "one"]
    sales.run()
    sales.pay("one")
    sales.pay("different")
    run(sales)
    action, = sales.data()["actions"]
    assert len(action["order_ids"]) == len(action["commodity_ids"]) == 2
    assert len(action["text"].splitlines()) == 2


def test_shared_post_counts_each_platform_seller_once_and_preserves_intervals(sales):
    post = sales.post("one", "two", "three", sender="seller-c")
    sales.post("later", sender="seller-b")
    for code, seller in (("one", "101"), ("two", "202"), ("three", "202"), ("later", "202")):
        sales.facts[LINK + code]["seller_uid"] = seller
    sales.run()
    for code in ("one", "two", "three"):
        sales.pay(code)
    run(sales)
    action, = sales.data()["actions"]
    assert action["seller_counts"] == {"101": 1, "202": 1}
    assert action["message_id"] == post["message_id"] and len(action["order_ids"]) == 3
    sales.restart()
    sales.clock.advance(310)
    sales.pay("later")
    run(sales)
    next_order = sales.records()["order-later"]
    assert next_order["seller_count"] == 1 and next_order["reason"] == "未到同卖家播报间隔"
    assert len(sales.native.calls) == 1


def test_missing_spec_is_confirmed_but_skipped_before_group_selection(sales):
    own = sales.post("missing", "known", titles={"missing": ""})
    sales.run()
    sales.pay("missing")
    run(sales)
    skipped, = sales.data()["records"]
    assert skipped["confirmed"] and not skipped["eligible"] and not skipped["rate_limited"]
    assert skipped["status"] == "skipped" and skipped["reason"] == "多品帖缺少可核实的商品规格"
    assert not skipped["action_id"] and not sales.data()["actions"] and not sales.native.calls
    sales.restart()
    sales.pay("known", own["occurred_at"] + 60)
    run(sales, own["occurred_at"] + 60 - sales.clock())
    action, = sales.data()["actions"]
    assert action["order_ids"] == ["order-known"] and action["number"] == action["seller_count"] == 1
    assert action["text"] == "iPhone 15 Pro 256G 秒出"
    assert sales.records()["order-missing"] == skipped


def test_missing_spec_cannot_win_a_slot_or_block_known_specs_in_the_same_post(sales):
    first = sales.post("unknown", "known", titles={"unknown": ""})
    sales.run()
    sales.post("faster", "other", sender="seller-b", titles={"faster": ""})
    sales.run()
    for code in ("unknown", "known", "faster"):
        sales.pay(code, first["occurred_at"] + 480)
    run(sales, first["occurred_at"] + 480 - sales.clock())
    call, = sales.native.calls
    assert call["quote"]["message_id"] == first["message_id"]
    assert call["text"] == "iPhone 15 Pro 256G 秒出"
    action, = sales.data()["actions"]
    assert action["order_ids"] == ["order-known"] and action["commodity_ids"] == ["known"]
    for order_id in ("order-unknown", "order-faster"):
        skipped = sales.records()[order_id]
        assert skipped["confirmed"] and skipped["status"] == "skipped" and not skipped["rate_limited"]
        assert skipped["reason"] == "多品帖缺少可核实的商品规格"


def test_unchanged_pending_orders_are_not_rewritten_and_failed_final_lookup_can_recover(sales):
    post = sales.post("next")
    order = sales.pay("next", order_status=10, order_pay_time=None)
    sales.run()
    pending = sales.data()
    run(sales, 1)
    assert sales.data() == pending
    deadline = post["occurred_at"] + 86400
    order.update(order_status=20, order_pay_time=deadline - 1)
    sales.engine.reader = lambda posts: 1 / 0
    run(sales, deadline - sales.clock() + 5)
    assert "查询异常" in sales.data()["posts"][0]["reason"]
    assert not sales.native.calls
    sales.engine.reader = sales.read
    run(sales, 5)
    assert sales.records()["order-next"]["status"] == "submitted"
    assert len(sales.native.calls) == 1


def test_historical_delivery_and_messages_from_outside_enabled_scope_are_ignored(sales):
    sales.post("recovered", delivery_mode="recovery")
    sales.post("wrong", binding="another-binding")
    sales.post("outside", group="R:another-group")
    sales.run()
    sales.activate(False)
    sales.post("old")
    sales.activate(True)
    sales.run()
    for code in ("recovered", "wrong", "outside", "old"):
        sales.pay(code)
    run(sales)
    assert sales.data() == {"posts": [], "records": [], "actions": []}
    assert not sales.native.calls


def test_reactivation_retires_pending_orders_and_does_not_replay_them_on_repost(sales):
    first = sales.post("old")
    order = sales.pay("old", order_status=10, order_pay_time=None)
    sales.run()
    assert sales.records()["order-old"]["status"] == "pending"
    sales.activate(False)
    stopped = sales.records()["order-old"]
    assert stopped["status"] == "skipped" and "停用" in stopped["reason"]
    assert stopped["message_id"] == first["message_id"] and not stopped["eligible"]
    order.update(order_status=20, order_pay_time=int(sales.clock()))
    sales.activate(True)
    sales.restart()
    run(sales, 1)
    assert sales.records()["order-old"] == stopped and not sales.native.calls
    sales.facts[LINK + "new"] = sales.facts[LINK + "old"]
    target = sales.post("new")
    sales.run()
    assert sales.records()["order-old"] == stopped and not sales.native.calls
    sales.pay("new")
    run(sales, 1)
    assert sales.records()["order-old"] == stopped
    assert sales.records()["order-new"]["status"] == "submitted"
    call, = sales.native.calls
    assert call["quote"]["message_id"] == target["message_id"]
    action, = sales.data()["actions"]
    assert action["order_ids"] == ["order-new"]


def test_activation_during_quiet_batch_requires_the_exact_intake_activation(sales):
    sales.post("previous")
    sales.activate(False)
    sales.post("disabled", sender="seller-b")
    sales.activate(True)
    current = sales.post("current", sender="seller-c", occurred_at=int(sales.clock()) - 1)
    sales.run()
    for code in ("previous", "disabled", "current"):
        sales.pay(code)
    run(sales)
    assert list(sales.records()) == ["order-current"]
    assert sales.native.calls[0]["quote"]["message_id"] == current["message_id"]


@pytest.mark.parametrize("change", ["deactivate", "remove_group", "whitelist", "pause", "merchant", "refund", "expiry"])
def test_final_check_uses_current_gates_and_prevents_replay(sales, change, monkeypatch):
    sales.post("post")
    sales.run()
    order = sales.pay("post")
    previous = sales.backend.resolve_member
    control = sales.service.workbench_control

    def change_before_preflight():
        if change == "deactivate":
            sales.activate(False)
        elif change == "remove_group":
            whitelist = sales.service.group_whitelist
            draft = whitelist.snapshot()
            whitelist.save({"expected_version": draft["version"], "route_revision": draft["route_revision"],
                            "selections": [{"route": sales.route, "category": "off"}]}, "admin")
        elif change == "whitelist":
            sales.whitelist(False)
        elif change == "pause":
            from types import SimpleNamespace
            sales.service.workbench_control = SimpleNamespace(group_allowed=lambda group: False)
        elif change == "merchant":
            sales.backend.resolve_member = lambda sender, group: {**previous(sender, group), "merchant_id": "changed"}
        elif change == "refund":
            order["order_status"] = 110
        elif change == "expiry":
            sales.clock.advance(70)

    if change == "expiry":
        sales.configure(freshness_minutes=1)
    on_next_copy(monkeypatch, change_before_preflight)
    sales.engine.run()
    blocked, = sales.data()["actions"]
    assert blocked["status"] == "not_sent" and blocked["reason"] and blocked["seller_count"] == 0
    assert sales.records()["order-post"]["reason"] == blocked["reason"]
    assert not sales.native.calls
    sales.service.workbench_control = control
    sales.backend.resolve_member = previous
    order["order_status"] = 20
    sales.whitelist(True)
    if change in {"deactivate", "remove_group"}:
        sales.activate(True)
        sales.post("post")
        sales.run()
    run(sales, 1)
    assert not sales.native.calls and sales.data()["actions"] == [blocked]


def test_out_of_hours_and_stale_sales_are_audited_but_not_replayed(sales):
    sales.post("night", "late", "stale")
    sales.run()
    closing = int(datetime.fromtimestamp(sales.clock(), BEIJING).replace(hour=21, minute=0, second=0).timestamp())
    sales.pay("stale", closing - 3600)
    run(sales, closing - 60 - sales.clock())
    sales.pay("late", closing - 60)
    run(sales, 120)
    sales.pay("night", closing + 3600)
    run(sales, 3600)
    records = sales.records()
    assert "有效期" in records["order-stale"]["reason"]
    assert "播报时" in records["order-late"]["reason"]
    assert "支付时" in records["order-night"]["reason"]
    assert all(r["confirmed"] and not r["eligible"] for r in records.values())
    run(sales, 12 * 3600)
    assert not sales.native.calls


def test_hourly_quota_final_slot_prefers_least_exposed_then_shortest_and_advances_copy_once(sales):
    sales.configure(hourly_limit=3)
    sales.post("first", "again", "rapid")
    sales.post("second", "another", sender="seller-b")
    sales.post("blocked", "last", sender="seller-c")
    sales.run()
    sales.pay("first")
    run(sales)
    sales.clock.advance(299)
    sales.pay("blocked")
    run(sales)
    assert "群播报间隔" in sales.records()["order-blocked"]["reason"]
    sales.clock.advance(1)
    sales.pay("second")
    run(sales)
    sales.clock.advance(31 * 60)
    sales.pay("again")
    sales.pay("another")
    sales.pay("last")
    run(sales)
    assert sales.records()["order-last"]["status"] == "submitted"
    assert all(sales.records()[key]["rate_limited"] for key in ("order-again", "order-another"))
    third = sales.data()["actions"][2]
    assert third["types"] == ["normal"] and third["number"] == 3
    sales.clock.advance(300)
    sales.pay("rapid")
    run(sales)
    assert "小时" in sales.records()["order-rapid"]["reason"]
    assert len(sales.native.calls) == 3


def test_merchant_fairness_then_fastest_with_same_daily_count(sales):
    sales.post("old")
    sales.run()
    sales.pay("old")
    run(sales)
    sales.clock.advance(12 * 60)
    sales.post("slow", sender="seller-c")
    sales.clock.advance(12 * 60)
    sales.post("fast", sender="seller-b")
    sales.clock.advance(5 * 60)
    sales.post("fastest")
    sales.run()
    sales.clock.advance(3 * 60 - 31)
    for code in ("fastest", "fast", "slow"):
        sales.pay(code)
    run(sales)
    assert sales.data()["actions"][1]["order_ids"] == ["order-fast"]
    records = sales.records()
    assert [records["order-" + code]["elapsed_seconds"] for code in ("fastest", "fast", "slow")] == [180, 480, 1200]
    assert records["order-fastest"]["seller_count"] == 1 and records["order-slow"]["seller_count"] == 0
    run(sales, 3600)
    assert len(sales.native.calls) == 2


def test_day_boundary_and_restart_reset_quotas_but_not_copy_sequence_or_order_identity(sales):
    sales.configure(daily_limit=2)
    sales.post("first", "second", "over", "night")
    sales.run()
    order = sales.pay("first")
    run(sales)
    order["order_status"] = 30
    sales.restart()
    sales.clock.advance(1800)
    sales.pay("second")
    run(sales)
    order["order_status"] = 110
    sales.clock.advance(1800)
    sales.pay("over")
    run(sales)
    assert "每日" in sales.records()["order-over"]["reason"]
    sales.clock.advance(11 * 3600)
    sales.pay("night")
    run(sales)
    assert "工作时段" in sales.records()["order-night"]["reason"]
    sales.clock.advance(12 * 3600)
    sales.restart()
    tomorrow = sales.post("tomorrow")
    sales.run()
    sales.pay("tomorrow", tomorrow["occurred_at"] + 30)
    run(sales)
    actions = sales.data()["actions"]
    assert [a["seller_count"] for a in actions] == [1, 2, 1]
    assert [a["number"] for a in actions] == [1, 2, 3]
    assert actions[-1]["text"] == "秒出" and len(sales.native.calls) == 3
    assert sales.records()["order-first"]["status"] == "submitted"


def test_only_submitted_receipts_consume_slots_and_advance_the_copy_sequence(sales):
    sales.configure(group_interval_minutes=1, seller_interval_minutes=1, hourly_limit=3, daily_limit=3)
    sales.post("one", "two", "three", "nochannel", "failed", "unknown", "next")
    sales.run()
    sales.pay("one")
    sales.pay("two")
    run(sales)
    sales.clock.advance(60)
    sales.pay("three")
    run(sales)
    sales.clock.advance(60)
    sales.engine.outbound = WeComGroupOutbound(sales.store, sales.clock)
    sales.pay("nochannel")
    run(sales)
    sales.restart()
    sales.native.respond = lambda action: {"action": action, "status": "failed", "receipt_id": "offline:failure"}
    sales.pay("failed")
    run(sales)
    sales.clock.advance(1)
    sales.native.respond = lambda action: None
    sales.pay("unknown")
    run(sales)
    sales.restart()
    sales.native.respond = None
    sales.pay("next")
    run(sales)
    actions = sales.data()["actions"]
    assert [a["status"] for a in actions] == ["submitted", "submitted", "not_sent", "failed", "unknown", "submitted"]
    assert [a["number"] for a in actions] == [1, 2, 3, 3, 3, 3]
    assert [a["seller_count"] for a in actions] == [1, 2, 2, 2, 2, 3]
    assert actions[-1]["types"] == ["fast"]
    assert all(a["submitted_at"] is None for a in actions[2:5])
    run(sales, 3600)
    assert len(sales.native.calls) == 5 and sales.data()["actions"] == actions


def test_concurrent_cycles_keep_one_reservation_without_blocking_readback_during_submission(sales):
    event = sales.post("one", "two", titles={"two": "iPhone 16 Pro 512G"})
    sales.post("competing", sender="seller-b")
    sales.run()
    sales.pay("one", event["occurred_at"] + 15)
    sales.pay("two", event["occurred_at"] + 30)
    calls = []
    entered, resume = Event(), Event()

    def transport(client, command, data):
        calls.append((client, command, data))
        entered.set()
        if not resume.wait(10):
            raise TimeoutError
        return {"code": 200}

    sales.use_exec_channel(transport)
    first = sales.engine
    sales.restart()
    with ThreadPoolExecutor(max_workers=2) as executor:
        sending = executor.submit(first.run)
        try:
            assert entered.wait(5)
            # The old lease expired after 300s even when the first native call
            # was still in flight. Another seller must not take the same slot.
            sales.clock.advance(310)
            sales.pay("competing")
            executor.submit(sales.engine.run).result(timeout=2)
            snapshot = executor.submit(sales.data).result(timeout=2)
            reserved, = snapshot["actions"]
            assert reserved["status"] == "unknown" and not reserved["submitted_at"]
            assert {r["action_id"] for r in snapshot["records"]} == {reserved["action_id"]}
        finally:
            resume.set()
        sending.result(timeout=5)
    submitted_at = sales.clock()
    sales.restart()
    run(sales)
    action, = sales.data()["actions"]
    assert action["submitted_at"] == submitted_at == action["attempted_at"] + 310
    assert "群播报间隔" in sales.records()["order-competing"]["reason"]
    assert action["status"] == "submitted" and action["delivery"] == "unverified"
    assert action["text"] == ("iPhone 15 Pro 256G 秒出\n"
                              "iPhone 16 Pro 512G 秒出")
    assert calls == [(1, 11068, {"conversation_id": event["group_id"], "message_id": event["message_id"],
                                "text": action["text"]})]
    assert not sales.native.calls


def test_interrupted_submission_survives_restart_and_a_changed_merge_set(sales):
    sales.post("one", "two", "three")
    sales.run()
    sales.pay("one")
    sales.pay("two")
    calls = []

    def disconnect(client, command, data):
        calls.append(command)
        raise SystemExit

    sales.use_exec_channel(disconnect)
    with pytest.raises(SystemExit):
        sales.engine.run()
    sales.restart()
    sales.pay("three")
    run(sales)
    first, second = sales.data()["actions"]
    assert first["order_ids"] == ["order-one", "order-two"] and first["status"] == "unknown"
    assert first["reason"] and first["attempted_at"] and first["submitted_at"] is None
    assert second["order_ids"] == ["order-three"] and second["status"] == "submitted" and second["number"] == 1
    assert calls == [11068] and len(sales.native.calls) == 1
    seconds = sales.records()["order-three"]["elapsed_seconds"]
    assert 0 < seconds <= 600
    assert sales.native.calls[0]["text"] == "iPhone 15 Pro 256G 秒出"


def test_previous_work_window_is_never_replayed_after_a_polling_gap(sales):
    sales.configure(freshness_minutes=24 * 60)
    sales.post("closing")
    sales.run()
    closing = int(datetime.fromtimestamp(sales.clock(), BEIJING).replace(hour=21, minute=0, second=0).timestamp())
    sales.pay("closing", at=closing - 60)
    run(sales, closing + 12 * 3600 - sales.clock())
    record, = sales.data()["records"]
    assert record["confirmed"] and not record["eligible"] and "次日不补发" in record["reason"]
    assert not sales.native.calls


def test_midnight_during_composition_rechecks_daily_seller_count(sales, monkeypatch):
    rules = sales.service.group_rules
    sales.store.put(rules.settings_kind, route_key(sales.route), {
        "settings": {"work_start": "00:00", "work_end": "24:00"}})
    sales.post("first", "late")
    sales.run()
    sales.pay("first")
    run(sales)
    assert sales.data()["actions"][0]["seller_count"] == 1
    before_midnight = datetime.fromtimestamp(sales.clock(), BEIJING).replace(hour=23, minute=59, second=59)
    sales.clock.advance(before_midnight.timestamp() - sales.clock())
    sales.pay("late")

    on_next_copy(monkeypatch, lambda: sales.clock.advance(2))
    run(sales)
    action = sales.data()["actions"][1]
    assert action["seller_count"] == 1 and action["number"] == 2
    assert action["types"] == ["normal"] and sales.native.calls[1]["text"] == "iPhone 15 Pro 256G 已售"


def test_last_native_check_can_stop_a_quote_when_control_changes(sales):
    sales.post("single")
    sales.run()
    sales.pay("single")
    calls = []

    def client_for(route):
        sales.whitelist(False)
        return 1

    sales.use_exec_channel(lambda *args: calls.append(args), client_for)
    run(sales)
    action, = sales.data()["actions"]
    assert action["status"] == "not_sent" and action["reason"]
    assert not calls and action["submitted_at"] is None


@pytest.mark.parametrize("enabled", [False, True])
def test_catalog_multi_link_seller_intake_preserves_doris_supply_annotations(sales, catalog, enabled):
    if not enabled:
        sales.activate(False)
    # The multi-group Doris runner uses the catalog fallback and disables direct publications.
    endpoint = ScriptedModel(tool_call("finish", {"intents": []}), tool_call("finish", {"intents": []}))
    recognizer = CatalogTradeRecognizer(endpoint, "offline-seller", catalog, max_calls=3, max_tokens=512)
    recognizer.direct_seller_supply = False
    sales.service.recognizer = recognizer
    client = QueuedClient([[], [commodity()], [], []])
    sales.backend.supply_check = supply_backend(client, whitelist=sales.service.group_whitelist).supply_check
    sales.service.group_product_posts.evidence.reader = lambda key: None
    links = [LINK + "First", LINK + "Next"]
    message = sales.event("\n".join("出售 iPhone 15 Pro 256G ¥2800 " + link for link in links), sender="seller")
    sales.ingest(message)
    sales.run()
    batch, = sales.store.list("batch")
    seller = batch["recognition"]["seller_intake"]
    assert seller["intents"][0]["source_message_ids"] == [message["event_id"]]
    assert seller["intents"][0]["source_links"] == links
    assert batch["state"] == "processed", seller
    assert seller["status"] == "recognized" and not seller["reasons"]
    posts = sorted(sales.service.group_product_posts.list(), key=lambda item: item["slot_index"])
    assert [item["short_link"] for item in posts] == links
    assert [item["supply_check"]["status"] for item in posts] == ["linked", "waiting_listing"]
    assert len(sales.data()["posts"]) == (2 if enabled else 0)
    assert not sales.native.calls and not sales.store.list("publication")


def test_incomplete_multi_link_mapping_still_requires_manual_review(sales):
    message = sales.post("first", "last")
    intent = sales.recognizer.plans[message["content"]["text"]][0]
    intent["source_links"] = [LINK + "first"]
    sales.recognizer.recognize = lambda messages, context: {
        "intents": [intent], "seller_intake": {"intents": [intent], "status": "recognized", "reasons": []}}
    sales.clock.advance(5)
    sales.pay("first")
    sales.run()
    batch, = sales.store.list("batch")
    assert batch["state"] == "blocked"
    assert batch["recognition"]["seller_intake"]["reasons"] == ["source_unverified"]
    assert not sales.service.group_product_posts.list() and not sales.data()["posts"] and not sales.native.calls
