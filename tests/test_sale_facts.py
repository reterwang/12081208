"""Resolve sale facts using offline Doris responses."""
from datetime import datetime
from unittest.mock import Mock

import pytest

from middle_platform.sale_facts import BEIJING, DorisSaleReader
from tests.test_doris_supply import QueuedClient


LINK = "#小程序://侠客汇/AbC9"
POST = {"event_id": "post", "short_link": LINK, "sender_id": "sender", "merchant_id": "merchant", "group_id": "R:test"}
SINGLE = {"wx_link": LINK, "object_type": "COMMODITY", "object_id": 123}
PHONE = {"commodity_id": 123, "seller_uid": 701, "commodity_title": "iPhone 15 Pro 256G"}
ORDER = {"commodity_id": 123, "order_id": 91, "state": 1, "order_status": 20, "seller_uid": 701,
         "order_pay_time": datetime(2026, 12, 15, 10, 8)}


def reader(*responses):
    bridge = Mock()
    bridge.resolve.return_value = {"doris_uid": "701", "sender_id": "sender"}
    return DorisSaleReader(QueuedClient(responses), bridge)


def test_links_are_case_sensitive_and_queries_batched_per_commodity():
    alias = LINK.lower()
    links = [SINGLE, {**SINGLE, "wx_link": alias}]
    paid = int(ORDER["order_pay_time"].replace(tzinfo=BEIJING).timestamp())
    orders = [ORDER, {**ORDER, "order_id": 92, "order_pay_time": paid * 1000},
              {**ORDER, "order_id": 93, "order_pay_time": "2026-12-15 10:08:00"},
              {**ORDER, "order_id": 94, "order_pay_time": "未知"}]
    lookup = reader(links, [PHONE], [], orders)
    result = lookup([POST, {**POST, "event_id": "alias", "short_link": alias}, {**POST, "event_id": "repost"}])
    assert result["post"] == result["alias"] == result["repost"]
    assert result["post"]["commodity_state"] == 1
    assert result["post"]["seller_uid"] == "701" and result["post"]["commodity_id"] == "123"
    assert [row["order_pay_time"] for row in result["post"]["orders"]] == [paid, paid, paid, None]
    assert [args for _, args in lookup.client.queries] == [(LINK, alias), ("123",), ("123",), ("123",)]
    assert all("%s" in sql and LINK not in sql for sql, _ in lookup.client.queries)
    lookup.bridge.resolve.assert_called_once_with("sender", "R:test")


def test_same_description_does_not_join_other_orders_and_status_is_per_order():
    second = {**POST, "short_link": LINK + "b", "event_id": "second"}
    orders = [{**ORDER, "commodity_id": 124, "order_id": 92, "order_status": 190},
              {**ORDER, "commodity_id": 124, "order_id": 93, "order_status": 30},
              {**ORDER, "commodity_id": 124, "order_id": 94, "seller_uid": 702},
              {**ORDER, "commodity_id": 124, "order_id": 95, "state": 0, "order_status": 10, "order_pay_time": None},
              {**ORDER, "commodity_id": 125, "order_id": 96}]
    lookup = reader([SINGLE, {**SINGLE, "wx_link": second["short_link"], "object_id": 124}],
                    [PHONE, {**PHONE, "commodity_id": 124}], [], orders + [orders[1]])
    result = lookup([POST, second])
    assert not result["post"]["orders"]
    rows = result["second"]["orders"]
    assert [(row["order_id"], row["order_status"]) for row in rows] == [("92", 190), ("93", 30), ("94", 20), ("95", 10)]
    assert rows[2]["seller_uid"] == "702" and rows[3]["state"] == 0 and rows[3]["order_pay_time"] is None
    assert lookup.client.queries[-1][1] == ("123", "124")


def test_reconciliation_status_is_separate_from_order_status():
    paid = {**ORDER, "middle_ground_order_status": 190}
    other = {**ORDER, "order_id": 92, "order_status": 190, "middle_ground_order_status": 20}
    lookup = reader([SINGLE], [PHONE], [], [paid, other])
    rows = lookup([POST])["post"]["orders"]
    assert [(row["order_status"], row["middle_ground_order_status"]) for row in rows] == [(20, 190), (190, 20)]
    lookup = reader([SINGLE], [PHONE], [], [paid, {**paid, "middle_ground_order_status": 20}])
    row, = lookup([POST])["post"]["orders"]
    assert row["order_status"] == 20 and row["middle_ground_order_status"] is None


def test_partial_query_failure_preserves_the_gap_and_allows_next_poll():
    lookup = reader([SINGLE], [PHONE], RuntimeError("fixture failure"), [SINGLE], [PHONE], [], [ORDER])
    failed = lookup([POST])["post"]
    assert "商品状态查询异常" in failed["reason"] and failed["orders"] == []
    recovered = lookup([POST])["post"]
    assert not recovered["reason"] and recovered["orders"][0]["order_id"] == "91"


def test_multiple_latest_rows_or_one_order_with_conflicting_commodity_ids_fail_closed():
    state = {"commodity_id": 123, "commodity_state": 2, "is_latest_by_commodity": 1}
    lookup = reader([SINGLE], [PHONE], [state, {**state, "commodity_state": 1}], [ORDER])
    assert "状态" in lookup([POST])["post"]["reason"]
    second = {**POST, "short_link": LINK + "c", "event_id": "second"}
    lookup = reader([SINGLE, {**SINGLE, "wx_link": second["short_link"], "object_id": 124}],
                    [PHONE, {**PHONE, "commodity_id": 124}], [], [ORDER, {**ORDER, "commodity_id": 124}])
    for fact in lookup([POST, second]).values():
        assert "冲突" in fact["reason"] and fact["orders"] == []


@pytest.mark.parametrize("link", ["", "AbC9", "#小程序://其他平台/AbC9", LINK + "?id=123", LINK + "\n"])
def test_require_a_complete_short_link_before_any_lookup(link):
    lookup = reader()
    assert "完整" in lookup([{**POST, "short_link": link}])["post"]["reason"]
    assert not lookup.client.queries and not lookup.bridge.resolve.called


@pytest.mark.parametrize("responses,reason", [
    ([[{**SINGLE, "wx_link": LINK.lower()}]], "未查到完全匹配"),
    ([[{**SINGLE, "object_type": "COLLECTION"}]], "有效单品"),
    ([[SINGLE, {**SINGLE, "object_id": 124}]], "指向冲突"),
    ([[SINGLE], []], "商品索引缺失"),
    ([[SINGLE], [PHONE, {**PHONE, "seller_uid": 702}]], "商品索引冲突"),
    ([[SINGLE], [{**PHONE, "seller_uid": 702}]], "卖家"),
    ([[SINGLE], [PHONE], [{"commodity_id": 123, "is_latest_by_commodity": 0, "commodity_state": 2}], [ORDER]], "状态"),
    ([[SINGLE], [PHONE], [], OSError("offline")], "订单查询异常"),
    ([[SINGLE], [PHONE], [], [ORDER, {**ORDER, "order_status": 190}]], "订单标识"),
])
def test_incomplete_or_conflicting_evidence_cannot_release_an_order(responses, reason):
    fact = reader(*responses)([POST])["post"]
    assert reason in fact["reason"] and fact["orders"] == []


def test_identity_resolution_stops_wrong_sender_and_missing_merchant_before_lookup():
    lookup = reader()
    lookup.bridge.resolve.return_value = {"sender_id": "other", "doris_uid": 701}
    result = lookup([POST, {**POST, "event_id": "other", "merchant_id": ""}])
    assert "桥接" in result["post"]["reason"] and "身份" in result["other"]["reason"]
    assert lookup.client.queries == []


def test_sold_without_order_is_only_auxiliary_state():
    states = [{"commodity_id": 123, "is_latest_by_commodity": 1, "commodity_state": 2}]
    fact = reader([SINGLE], [PHONE], states, [])([POST])["post"]
    assert fact["commodity_state"] == 2 and not fact["orders"]
