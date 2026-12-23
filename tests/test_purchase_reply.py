"""Offline acceptance tests for safe purchase-reply rendering."""

import json

import pytest

from middle_platform.purchase_guidance import alternative, short_answer
from tests.test_alliance_recall import Harness, Pool, ROUTE, candidate, completion


def response(selected, **fields):
    return completion(json.dumps({"selected": selected, **fields}, ensure_ascii=False))


@pytest.mark.parametrize("field,label", [("color", "颜色"), ("capacity", "容量"), ("battery_min", "电池下限"),
                                         ("price_max", "预算上限")])
def test_confirmed_condition_clarification_reasks_only_the_conflicting_field(field, label):
    assert short_answer({"field": field}) == f"再 @小助手 补一下{label}就行。"


def check(harness, filters, *, text="求购 iPhone 15 Pro 256G 白色 3000元以内"):
    event = harness.source_event(text=text)
    return harness.recall.check(harness.demand(event["event_id"], filters=filters), ROUTE)


@pytest.mark.parametrize("reply", [
    "帮你挑了{count}台{conditions}，点合集看看：",
    "{conditions}，给你挑了{count}台，点合集看看：",
])
def test_model_reply_template_is_rendered_from_backend_facts(tmp_path, reply):
    item = {**candidate(), "specs": {"color": "白色", "capacity": "256G"}}
    harness = Harness(tmp_path, candidates=[item], recommendation=[response([0], reply=reply)])

    record = check(harness, {"model": "iPhone 15 Pro", "capacity": "256G", "color": "白色",
                            "price_max": 3000})

    assert record["state"] == "matched"
    assert "1 台" in record["text"] and "15 Pro" in record["text"]
    assert "白色" in record["text"] and "3000" in record["text"]
    assert "2800" not in record["text"]
    assert "2001" not in record["text"]


@pytest.mark.parametrize("fields", [
    {"text": "点此购买 https://evil.test"},
    {"reason": "保证全新，成色完美，只要 1 元"},
    {"reply": "保证全新，成色完美，只要 1 元 https://evil.test"},
    {"reply": "已确认现货，保证最低价，随时联系"},
])
def test_unapproved_or_unsafe_model_content_never_reaches_reply(tmp_path, fields):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[response([0], **fields)])
    record = check(harness, {"model": "iPhone 15 Pro", "capacity": "256G"})

    assert record["state"] == "matched"
    assert "evil.test" not in record["text"]
    assert "保证" not in record["text"]
    assert "1 元" not in record["text"]


def test_selected_tablet_versions_are_reported_without_model_id(tmp_path):
    tablets = [
        {**candidate("tablet-1", "iPad Pro 11-inch", 5000),
         "specs": {"year": "2022", "screen_size": "11", "network": "wifi", "model_id": "sku-1"}},
        {**candidate("tablet-2", "iPad Pro 11-inch", 5200),
         "specs": {"year": "2024", "screen_size": "11", "network": "wifi", "model_id": "sku-2"}},
    ]
    harness = Harness(tmp_path, candidates=tablets,
                      recommendation=[response([0, 1], reply="帮你挑了{count}台{conditions}，点合集看看：")])
    record = check(harness, {"category": "tablet", "model": "iPad Pro", "screen_size": "11"},
                   text="求购 iPad Pro 11英寸，年份不限")

    assert record["state"] == "matched"
    assert "2022" in record["text"] and "2024" in record["text"]
    assert "sku-1" not in record["text"] and "sku-2" not in record["text"]


class SnapshotPool(Pool):
    def __init__(self, *, same_snapshot=True, complete=True):
        self.observed_at = 100.0
        self.complete = complete
        self.same_snapshot = same_snapshot
        self.calls = []

    def status(self):
        return {"available": True, "complete": self.complete, "pending_refresh": False,
                "observed_at": self.observed_at}

    def matches(self, filters, *, limit=20, active_only=False, group_id=None):
        assert group_id == "eligible"
        self.calls.append(dict(filters))
        is_alternative_query = "color" not in filters
        complete = self.complete if is_alternative_query else True
        return {"available": True,
                "observed_at": self.observed_at if not is_alternative_query or self.same_snapshot else 101.0,
                "complete": complete,
                "candidates": ([{**candidate("black-1", "iPhone 15 Pro 黑色", 2800),
                                 "specs": {"color": "黑色", "capacity": "256G"}}]
                               if is_alternative_query else [])}

    def revalidate(self, filters, item_ids, *, observed_at, group_id):
        return True


@pytest.mark.parametrize("same_snapshot,complete,should_suggest", [(True, True, True), (False, True, False),
                                                                       (True, False, False)])
def test_color_alternative_requires_complete_same_snapshot_evidence(tmp_path, same_snapshot, complete,
                                                                    should_suggest):
    harness = Harness(tmp_path, candidates=[], complete=True)
    pool = SnapshotPool(same_snapshot=same_snapshot, complete=complete)
    harness.pool = pool
    harness.recall.pool = pool
    record = check(harness, {"model": "iPhone 15 Pro", "capacity": "256G", "color": "白色",
                            "price_max": 3000})

    assert record["state"] == "empty"
    assert ("黑色" in record["text"]) is should_suggest
    if should_suggest:
        assert "@小助手" in record["text"]
        assert "15 Pro" in record["text"] and "3000" in record["text"]
        assert "black-1" not in record["text"] and "#小程序" not in record["text"]
    assert "#小程序" not in record["text"]


def test_alternative_reply_does_not_attach_alternative_inventory_or_link(tmp_path):
    harness = Harness(tmp_path, candidates=[], complete=True)
    pool = SnapshotPool()
    harness.pool = pool
    harness.recall.pool = pool
    record = check(harness, {"model": "iPhone 15 Pro", "capacity": "256G", "color": "白色",
                            "price_max": 3000})

    assert "黑色" in record["text"]
    assert harness.service.backend.product_link.call_count == 0
    assert record["candidates"] == [] and record["recommendation"] is None
    assert "#小程序" not in record["text"]


def test_condition_alternative_chooses_nearest_grade():
    candidates = [
        {"id": "rough", "title": "iPhone 15 Pro 大花", "specs": {"condition": "大花"}},
        {"id": "flower", "title": "iPhone 15 Pro 小花", "specs": {"condition": "小花"}},
        {"id": "light-flower", "title": "iPhone 15 Pro 小花靓", "specs": {"condition": "小花靓"}},
    ]

    suggestion = alternative("condition", "靓机", candidates, {})

    assert suggestion["value"] == "小花靓"


def test_empty_exact_grade_searches_nearest_alternative_without_recommending_it(tmp_path):
    harness = Harness(tmp_path, candidates=[], complete=True, recommendation=[completion('{"index":1}')])
    candidates = [
        {**candidate("rough", "iPhone 15 Pro 大花", 2800), "specs": {"condition": "大花"}},
        {**candidate("light-flower", "iPhone 15 Pro 小花靓", 2900), "specs": {"condition": "小花靓"}},
    ]

    def matches(filters, **_options):
        changed = {**filters, "model": "iPhone 15 Pro"}
        is_grade_alternative = "condition" not in filters
        return {"available": True, "complete": True, "observed_at": harness.pool.observed_at,
                "candidates": candidates if is_grade_alternative else []}

    harness.pool.matches = matches
    event = harness.source_event(text="求购 iPhone 15 Pro 靓机")
    filters = {"model": "iPhone 15 Pro", "condition": "靓机"}
    record = harness.recall.check(harness.demand(event["event_id"], filters=filters), ROUTE)

    adjustment = harness.model_calls[0]
    options = json.loads(adjustment["messages"][1]["content"])["verified_options"]
    assert [option["value"] for option in options] == ["大花", "小花靓"]
    assert all("response_format" not in call for call in harness.model_calls)
    assert record["state"] == "empty" and record["filters"] == filters
    assert "大花" not in record["text"] and "小花靓" in record["text"]
    assert record["candidates"] == [] and record["recommendation"] is None
    assert harness.service.backend.product_link.call_count == 0
