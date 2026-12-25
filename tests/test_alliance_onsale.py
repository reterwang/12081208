"""Offline unit coverage for the alliance on-sale pool export and recall matching."""

import json
import sqlite3
from contextlib import closing
from functools import partial

import pytest

from middle_platform.alliance_onsale import (AllianceOnsalePool, catalog_routes, extract_commodity,
                                             MODEL_BATCH_SIZE, MODEL_EXTRACT_PROMPT)
from middle_platform.alliance_specs import structured_specs
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.doris_supply import (EXTERNAL_VIEW, GROUP_TABLE, INTERNAL_INDEX, MEMBER_TABLE, STATE_TABLE,
                                          DorisSupplyBackend, listing_digest)
from tests.test_alliance_recall import QILIN_GROUP_NAME
from tests.test_alliance_recall_flow import SyntheticDoris
from tests.test_trade_business import Clock


GROUP_ID = "fixture-main-group"
TEST_GROUP_ID = "fixture-test-group"


def test_catalog_routes_honors_explicit_group_mapping_without_name_fallback():
    groups = {
        "g-qilin": {"group_id": "g-qilin", "group_name": QILIN_GROUP_NAME, "group_binding": "b1"},
        "g-kunpeng": {"group_id": "g-kunpeng", "group_name": "侠客联盟鲲鹏贸易群", "group_binding": "b2"},
        "g-jinli": {"group_id": "g-jinli", "group_name": "侠客联盟锦鲤贸易群", "group_binding": "b3"},
    }
    directory = {"available": True, "routes": [
        {"route": {"group_id": "R:test"}, "name": "222测试群", "active": True, "catalog_group_id": "g-qilin"},
        {"route": {"group_id": "R:override"}, "name": "侠客联盟鲲鹏贸易群", "active": True,
         "catalog_group_id": "g-qilin"},
        {"route": {"group_id": "R:missing"}, "name": QILIN_GROUP_NAME, "active": True,
         "catalog_group_id": "g-removed"},
        {"route": {"group_id": "R:kunpeng"}, "name": "侠客联盟鲲鹏贸易群", "active": True},
        {"route": {"group_id": "R:jinli"}, "name": "侠客联盟锦鲤贸易群", "active": True},
        {"route": {"group_id": "R:off"}, "name": "未启用", "active": False, "catalog_group_id": "g-qilin"},
    ]}
    resolved = {entry["route"]["group_id"]: (entry["trade_group"] or {}).get("group_id")
                for entry in catalog_routes(directory, groups)}
    assert resolved == {"R:test": "g-qilin", "R:override": "g-qilin", "R:missing": None,
                        "R:kunpeng": None, "R:jinli": "g-jinli"}


def row(commodity_id="2001", seller_uid="77", price=280000, title="iPhone 15 Pro 256G 黑色 靓机", text="",
        created="2026-12-12 00:00:00"):
    return {"commodity_id": commodity_id, "seller_uid": seller_uid, "commodity_title": title,
            "commodity_text": text, "commodity_price": price, "commodity_state": 1, "create_time": created}


class QueuedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.queries = []

    def query(self, sql, params=()):
        self.queries.append((sql, params))
        if f"FROM {GROUP_TABLE} " in sql:
            return [{"group_id": GROUP_ID, "group_name": QILIN_GROUP_NAME, "corp_id": "corp", "chat_id": "chat-1"},
                    {"group_id": "other", "group_name": "其他群", "corp_id": "corp", "chat_id": "chat-2"},
                    {"group_id": TEST_GROUP_ID, "group_name": "111测试",
                     "corp_id": "corp", "chat_id": "chat-3"}]
        if not self.responses:
            raise AssertionError("unexpected extra Doris query")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class Catalog:
    def __init__(self, models):
        self.models = dict(models)

    def lookup(self, query, brand="", limit=8):
        hits = [(text, models) for text, models in self.models.items() if text in query]
        if hits:
            text, models = max(hits, key=lambda item: len(item[0]))
            return {"match_type": "exact", "candidates": models}
        return {"match_type": "none", "candidates": []}


def endpoint(answers):
    calls = []

    def request(method, path, body):
        calls.append(body)
        if not answers:
            raise AssertionError("unexpected extra model call")
        return answers.pop(0)

    transport = type("Transport", (), {"request": staticmethod(request)})()
    return transport, calls


def completion(content):
    return {"choices": [{"message": {"content": content}}]}


def pool(tmp_path, client, *, catalog=None, model_endpoint=None, model="", **overrides):
    source = AllianceOnsalePool(tmp_path / "alliance-onsale.sqlite3", client, Clock(),
                               catalog=catalog, endpoint=model_endpoint, model=model, **overrides)
    group_id = "eligible" if isinstance(client, SyntheticDoris) else GROUP_ID
    source.matches = partial(source.matches, group_id=group_id)
    source.revalidate = partial(source.revalidate, group_id=group_id)
    source.list_rows = partial(source.list_rows, group_id=group_id)
    return source


def test_extract_commodity_deterministic_fields():
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    result = extract_commodity("iPhone 15 Pro 256G 黑色 靓机", "¥2800 换电芯", catalog)
    assert result == {"brand": "Apple", "model": "iPhone 15 Pro", "capacity": "256G",
                      "color": "黑色", "condition": "靓机", "price": 2800.0}


def test_refresh_stores_rows_and_meta(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    source = pool(tmp_path, QueuedClient([[row()], [], []]), catalog=catalog)
    status = source.refresh()
    assert status["available"] is True and status["complete"] is True and status["total_rows"] == 1
    result = source.matches({"brand": "Apple", "model": "iPhone 15 Pro", "capacity": "256G",
                             "price_min": 2500, "price_max": 3000})
    assert result["complete"] is True
    assert [candidate["id"] for candidate in result["candidates"]] == ["2001"]
    assert result["candidates"][0]["price"] == 2800.0


def test_refresh_queries_filter_to_on_sale_publish_state(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row()], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    assert "state=1" in client.queries[0][0]
    internal = client.queries[1][0]
    assert "c.state=1" in internal and "c.terminal_source=2" in internal
    assert "JOIN hero_own_uid owner ON owner.uid=c.seller_uid" in internal
    assert "s.is_latest_by_commodity=1" in internal and "s.commodity_state=1" in internal
    assert "COALESCE" not in internal
    assert "corp_id, chat_id" in client.queries[2][0]
    assert "m.state=1" in client.queries[3][0]


def test_refresh_stores_seller_group_and_source_fields(tmp_path):
    catalog = Catalog({})
    membership = [
        {"uid": "77", "group_id": GROUP_ID,
         "active_group_id": GROUP_ID, "active_flag": 1,
         "join_type": 1, "joined_time": "2026-12-11 22:22:35", "left_time": None,
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
        {"uid": "88", "group_id": GROUP_ID,
         "active_group_id": None, "active_flag": 0, "join_type": 1,
         "joined_time": "2026-12-10 14:07:26", "left_time": "2026-12-11 22:18:51",
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
    ]
    client = QueuedClient([[row("2001", seller_uid="77")],
                           [row("2002", seller_uid="88", title="iPhone 15 Pro 256G 银色", created="2026-12-11 10:00:00")],
                           membership])
    source = pool(tmp_path, client, catalog=catalog)
    status = source.refresh()
    assert status["available"] is True and status["total_rows"] == 2
    result = source.matches({"model": "iPhone 15 Pro", "capacity": "256G"})
    candidates = {candidate["id"]: candidate for candidate in result["candidates"]}
    assert candidates["2001"]["source"] == "external_view"
    assert candidates["2001"]["seller_group_name"] == "侠客联盟麒麟贸易群"
    assert candidates["2001"]["seller_active_flag"] == 1
    assert candidates["2001"]["seller_join_type"] == 1
    assert candidates["2001"]["seller_joined_time"] == "2026-12-11 22:22:35"
    assert candidates["2001"]["seller_left_time"] == ""
    assert candidates["2002"]["source"] == "internal_index"
    assert candidates["2002"]["seller_active_flag"] == 0
    assert candidates["2002"]["seller_left_time"] == "2026-12-11 22:18:51"


def test_refresh_uses_model_extraction_for_unnamed_rows(tmp_path):
    catalog = Catalog({})
    transport, calls = endpoint([completion(json.dumps({"items": [
        {"index": 0, "model": "iPhone 15 Pro", "capacity": "256G", "color": "黑色", "condition": "靓机"}]},
        ensure_ascii=False))])
    source = pool(tmp_path, QueuedClient([[row()], [], []]), catalog=catalog,
                  model_endpoint=transport, model="deepseek-v4-flash")
    status = source.refresh()
    assert status["model_extracted"] == 1
    assert len(calls) == 1 and MODEL_EXTRACT_PROMPT in calls[0]["messages"][0]["content"]
    result = source.matches({"model": "iPhone 15 Pro", "capacity": "256G"})
    assert [candidate["id"] for candidate in result["candidates"]] == ["2001"]


def test_model_extraction_rejects_invented_models(tmp_path):
    catalog = Catalog({})
    transport, _ = endpoint([completion(json.dumps({"items": [
        {"index": 0, "model": "iPhone 17 Air", "capacity": "512G"}]}, ensure_ascii=False))])
    source = pool(tmp_path, QueuedClient([[row()], [], []]), catalog=catalog,
                  model_endpoint=transport, model="deepseek-v4-flash")
    status = source.refresh()
    assert status["model_extracted"] == 0
    assert source.matches({"model": "iPhone 17 Air"})["candidates"] == []
    assert [candidate["id"] for candidate in source.matches({"model": "iPhone 15 Pro"})["candidates"]] == ["2001"]


def test_model_extraction_budget_is_bounded(tmp_path):
    catalog = Catalog({})
    def batch(count):
        return json.dumps({"items": [{"index": index, "model": "iPhone 15 Pro"}
                                     for index in range(count)]}, ensure_ascii=False)

    chunks = (40 + MODEL_BATCH_SIZE - 1) // MODEL_BATCH_SIZE
    transport, calls = endpoint([completion(batch(MODEL_BATCH_SIZE)) for _ in range(chunks)])
    rows = [row(commodity_id=str(index)) for index in range(60)]
    source = pool(tmp_path, QueuedClient([rows, [], []]), catalog=catalog,
                  model_endpoint=transport, model="deepseek-v4-flash", model_budget=40)
    status = source.refresh()
    assert status["model_extracted"] == 40
    assert len(calls) == chunks


def test_refresh_reuses_model_extraction_for_unchanged_rows(tmp_path):
    catalog = Catalog({})
    transport, calls = endpoint([completion(json.dumps({"items": [
        {"index": 0, "model": "iPhone 15 Pro", "capacity": "256G"}]}, ensure_ascii=False))])
    client = QueuedClient([[row()], [], [], [row()], [], []])
    source = pool(tmp_path, client, catalog=catalog,
                  model_endpoint=transport, model="deepseek-v4-flash")
    first = source.refresh()
    second = source.refresh()
    assert first["model_extracted"] == 1
    assert second["model_extracted"] == 1
    assert len(calls) == 1


def test_refresh_failure_keeps_previous_rows(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row()], [], [], IntegrationUnavailable("doris down"), []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    status = source.refresh()
    assert status["available"] is False and "doris down" in status["last_error"]
    assert not status["pending_refresh"]
    with pytest.raises(IntegrationUnavailable):
        source.matches({"model": "iPhone 15 Pro"})


def test_uncapped_export_reads_both_sources_beyond_the_old_mirror_limit(tmp_path):
    rows = [row(commodity_id=str(index)) for index in range(20001)]
    client = QueuedClient([rows, [row(commodity_id="internal")]])
    source = pool(tmp_path, client, max_rows=None)
    exported, complete = source._fetch()
    assert complete and len(exported) == 20002 and exported[-1]["id"] == "internal"
    assert all("LIMIT" not in query and not params for query, params in client.queries)


def test_truncated_export_marks_pool_incomplete(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    rows = [row(commodity_id=str(index)) for index in range(1001)]
    source = pool(tmp_path, QueuedClient([rows, [], []]), catalog=catalog, max_rows=1000)
    status = source.refresh()
    assert status["complete"] is False
    result = source.matches({"model": "iPhone 15 Pro"})
    assert result["complete"] is False


def test_refresh_prunes_stale_rows(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001"), row("2002")], [], [], [row("2002")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro"})
    assert [candidate["id"] for candidate in result["candidates"]] == ["2002"]


def test_matches_expands_model_options(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}],
                       "iPhone 15 Pro Max": [{"brand": "Apple", "model": "iPhone 15 Pro Max"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G 黑色"),
                            row("2002", title="iPhone 15 Pro Max 256G 银色")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    result = source.matches({"capacity": "256G", "model_options": [
        {"brand": "Apple", "model": "iPhone 15 Pro"},
        {"brand": "Apple", "model": "iPhone 15 Pro Max"}]})
    assert {candidate["id"] for candidate in result["candidates"]} == {"2001", "2002"}


def test_matches_enforces_battery_range_strictly(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G", text="电池88 屏好"),
                            row("2002", title="iPhone 15 Pro 256G", text="电88 屏好"),
                            row("2003", title="iPhone 15 Pro 256G", text="电池99 屏好"),
                            row("2004", title="iPhone 15 Pro 256G", text="屏幕完美")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro", "capacity": "256G",
                             "battery_min": 88, "battery_max": 89})
    assert {candidate["id"] for candidate in result["candidates"]} == {"2001", "2002"}
    assert all(candidate["matched_fields"].get("battery") is True for candidate in result["candidates"])


def test_matches_scores_condition_options_without_hard_filter(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G", text="电池90 小花靓"),
                            row("2002", title="iPhone 15 Pro 256G", text="电池90 小花"),
                            row("2003", title="iPhone 15 Pro 256G", text="电池90 靓机")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro", "capacity": "256G",
                             "options": {"condition": ["小花靓", "靓机"]}})
    assert {candidate["id"] for candidate in result["candidates"]} == {"2001", "2002", "2003"}
    conditioned = {candidate["id"] for candidate in result["candidates"]
                   if candidate["matched_fields"].get("condition") is True}
    assert conditioned == {"2001", "2003"}


def test_matches_enforces_color_hard_filter(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G 黑色"),
                            row("2002", title="iPhone 15 Pro 256G 白色"),
                            row("2003", title="iPhone 15 Pro 256G 银色")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro", "capacity": "256G", "color": "黑色"})
    assert [candidate["id"] for candidate in result["candidates"]] == ["2001"]
    assert result["candidates"][0]["matched_fields"].get("color") is True
    unmentioned = source.matches({"model": "iPhone 15 Pro", "capacity": "256G"})
    assert {candidate["id"] for candidate in unmentioned["candidates"]} == {"2001", "2002", "2003"}
    assert not any(candidate["matched_fields"].get("color") is True
                   for candidate in unmentioned["candidates"])


def test_matches_enforces_color_options_hard_filter(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G 黑色"),
                            row("2002", title="iPhone 15 Pro 256G 白色"),
                            row("2003", title="iPhone 15 Pro 256G 银色")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro", "options": {"color": ["黑色", "银色"]}})
    assert {candidate["id"] for candidate in result["candidates"]} == {"2001", "2003"}


def test_matches_model_exact_does_not_leak_variants(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}],
                       "iPhone 15 Pro Max": [{"brand": "Apple", "model": "iPhone 15 Pro Max"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G 黑色"),
                            row("2002", title="iPhone 15 Pro Max 256G 银色"),
                            row("2003", title="苹果 15 ProMax 256G 蓝色"),
                            row("2004", title="苹果 15 Pro256G 白色")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    assert {candidate["id"] for candidate in
            source.matches({"model": "iPhone 15 Pro"})["candidates"]} == {"2001", "2004"}
    assert {candidate["id"] for candidate in
            source.matches({"model": "iPhone 15 Pro Max"})["candidates"]} == {"2002", "2003"}
    assert {candidate["id"] for candidate in
            source.matches({"model": "15 Pro"})["candidates"]} == {"2001", "2004"}


def test_matches_enforces_capacity_options(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G"),
                            row("2002", title="iPhone 15 Pro 512G")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro", "options": {"capacity": ["128G", "256G"]}})
    assert [candidate["id"] for candidate in result["candidates"]] == ["2001"]
    assert result["candidates"][0]["matched_fields"].get("capacity") is True


def test_matches_active_only_excludes_inactive_and_ungrouped_sellers(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    membership = [
        {"uid": "77", "group_id": GROUP_ID,
         "active_group_id": GROUP_ID, "active_flag": 1,
         "join_type": 1, "joined_time": "2026-12-11 22:22:35", "left_time": None,
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
        {"uid": "88", "group_id": GROUP_ID,
         "active_group_id": None, "active_flag": 0, "join_type": 1,
         "joined_time": "2026-12-10 14:07:26", "left_time": "2026-12-11 22:18:51",
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
    ]
    client = QueuedClient([[row("2001", seller_uid="77"),
                            row("2002", seller_uid="88", created="2026-12-11 10:00:00"),
                            row("2003", seller_uid="99")], [], membership])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    default = [candidate["id"] for candidate in source.matches({"model": "iPhone 15 Pro"})["candidates"]]
    assert default == ["2001", "2002", "2003"]
    active = [candidate["id"] for candidate in
              source.matches({"model": "iPhone 15 Pro"}, active_only=True)["candidates"]]
    assert active == ["2001"]


def test_matches_requires_refresh_before_query(tmp_path):
    source = pool(tmp_path, QueuedClient([]), catalog=Catalog({}))
    with pytest.raises(IntegrationUnavailable):
        source.matches({"model": "iPhone 15 Pro"})


def test_list_rows_pages_decoded_mirror(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001", seller_uid="77", price=280000),
                            row("2002", seller_uid="88", price=98000, title="iPhone 12 128G 白色 靓机")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    assert source.refresh()["available"] is True
    first = source.list_rows(limit=1, offset=0)
    assert first["total_rows"] == 2 and first["truncated"] is True
    assert [entry["id"] for entry in first["rows"]] == ["2002"]
    second = source.list_rows(limit=1, offset=1)
    assert second["truncated"] is False
    entry = second["rows"][0]
    assert entry["id"] == "2001"
    assert entry["price_fen"] == 280000 and entry["price"] == 2800.0
    assert entry["extracted"]["model"] == "iPhone 15 Pro"
    assert entry["source"] == "external_view"


def test_list_rows_reports_unrefreshed_pool(tmp_path):
    source = pool(tmp_path, QueuedClient([]), catalog=Catalog({}))
    page = source.list_rows(limit=1000, offset=0)
    assert page["available"] is False and page["total_rows"] == 0 and page["rows"] == []


def test_list_rows_rejects_invalid_paging(tmp_path):
    source = pool(tmp_path, QueuedClient([]), catalog=Catalog({}))
    with pytest.raises(ValueError):
        source.list_rows(limit=0)
    with pytest.raises(ValueError):
        source.list_rows(offset=-1)


def test_list_rows_filters_group_and_active_sellers(tmp_path):
    catalog = Catalog({})
    membership = [
        {"uid": "77", "group_id": GROUP_ID,
         "active_group_id": GROUP_ID, "active_flag": 1,
         "join_type": 1, "joined_time": "2026-12-11 22:22:35", "left_time": None,
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
        {"uid": "88", "group_id": GROUP_ID,
         "active_group_id": None, "active_flag": 0, "join_type": 1,
         "joined_time": "2026-12-10 14:07:26", "left_time": "2026-12-11 22:18:51",
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
        {"uid": "99", "group_id": TEST_GROUP_ID,
         "active_group_id": TEST_GROUP_ID, "active_flag": 1,
         "join_type": 1, "joined_time": "2026-12-11 22:22:35", "left_time": None,
         "group_name": "111测试", "group_state": 1},
    ]
    client = QueuedClient([[row("2001", seller_uid="77"),
                            row("2002", seller_uid="88", created="2026-12-11 10:00:00"),
                            row("2003", seller_uid="99")], [], membership])
    source = pool(tmp_path, client, catalog=catalog)
    assert source.refresh()["total_rows"] == 3
    all_rows = source.list_rows()
    assert [entry["id"] for entry in all_rows["rows"]] == ["2001", "2002", "2003"]
    filtered = source.list_rows(group_names=("侠客联盟麒麟贸易群",), active_only=True)
    assert filtered["total_rows"] == 1
    assert [entry["id"] for entry in filtered["rows"]] == ["2001"]
    assert filtered["rows"][0]["seller_group_name"] == "侠客联盟麒麟贸易群"
    assert filtered["rows"][0]["seller_active_flag"] == 1
    inactive = source.list_rows(group_names=("侠客联盟麒麟贸易群",))
    assert {entry["id"] for entry in inactive["rows"]} == {"2001", "2002"}


def member(uid="77", **changes):
    group_id = GROUP_ID if changes.get("group_name", QILIN_GROUP_NAME) == QILIN_GROUP_NAME else "other"
    if changes.get("group_state", 1) != 1:
        group_id = "not-in-active-directory"
    return {"uid": uid, "group_id": group_id, "active_group_id": group_id, "active_flag": 1,
            "joined_time": "2025-01-01",
            "group_name": QILIN_GROUP_NAME, "group_state": 1, "left_time": None, **changes}


def test_numeric_model_never_matches_another_brand_variant_family_or_price(tmp_path):
    listings = [row(str(index), title=title) for index, title in enumerate((
        "iPhone 17 256GB 白色", "苹果17 Pro", "小米17", "iPhone 14 报价1700", "苹果 iPad 17",
        "苹果17 Pro Max", "小米17 Pro", "17", "苹果 17pm", "iPhone 14 电池17", "17Pro", "国行17 128G",
    ))]
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]))
    source.refresh()
    for filters, expected in [({"brand": "苹果", "model": "17"}, {"0"}),
                              ({"model": "iPhone 17 Pro"}, {"1", "10"}),
                              ({"brand": "Apple", "model": "17pm"}, {"5", "8"}),
                              ({"brand": "小米", "model": "17"}, {"2"})]:
        result = source.matches(filters, active_only=True)
        assert {entry["id"] for entry in result["candidates"]} == expected
    with pytest.raises(IntegrationUnavailable):
        source.matches({"model": "17"}, active_only=True)


def test_evidence_scopes_missing_and_conflicts_to_relevant_models(tmp_path):
    client = QueuedClient([[row("other", title="小米17"), row("different", title="iPhone 14"),
                            row("wrong", title="iPhone 17 512G")], [], [member()],
                           [row("missing", title="iPhone 17 256G"),
                            row("conflict", title="iPhone 17 256G 黑色", text="白色"),
                            row("accessory", title="iPhone 17 128G 白色", text="可扩256G 赠黑色壳")], [], [member()]])
    source = pool(tmp_path, client)
    filters = {"brand": "苹果", "model": "iPhone 17", "capacity": "256G", "color": "黑色"}
    source.refresh()
    first = source.matches(filters, active_only=True)
    assert first["complete"] and not first["candidates"]
    source.refresh()
    second = source.matches(filters, active_only=True)
    assert not second["complete"] and not second["candidates"]
    assert second["stats"]["missing_evidence"] == 2


def test_multi_model_options_apply_all_common_fields_and_rank_condition_only(tmp_path):
    titles = ["iPhone 17 1TB 白色钛金属 小花", "苹果 17Pro 512GB 黑色钛金属 靓机",
              "苹果 17PM 512G 白色 靓机", "苹果17 1TB 银色", "苹果17 128G 白色"]
    source = pool(tmp_path, QueuedClient([[row(str(index), title=title) for index, title in enumerate(titles)],
                                         [], [member()]]))
    source.refresh()
    filters = {"model_options": [{"brand": "Apple", "model": "17"}, {"brand": "苹果", "model": "17Pro"}],
               "options": {"capacity": ["1024G", "512G"], "color": ["白色", "黑色"]}, "condition": "靓机"}
    result = source.matches(filters, active_only=True)
    assert [entry["id"] for entry in result["candidates"]] == ["1", "0"]
    first, second = result["candidates"]
    assert first["specs"]["color"] == "黑色" and first["matched_fields"]["condition"] is True
    assert second["specs"]["capacity"] == "1024G" and second["specs"]["color"] == "白色"
    assert source.revalidate(filters, ["0", "1"], observed_at=result["observed_at"])
    assert not source.revalidate(filters, ["0", "2"], observed_at=result["observed_at"])


@pytest.mark.parametrize("brand,family,variant,other", [
    ("苹果", "iPad mini", "iPad mini6", "iPad Air 6"),
    ("苹果", "iPad Air", "iPad Air 5", "iPad mini5"),
    ("苹果", "iPad Pro", "iPad Pro 11", "iPad 11"),
    ("华为", "MatePad Pro", "MatePad Pro 11", "MatePad Air 11"),
    ("荣耀", "MagicPad", "MagicPad 2", "MatePad 2"),
])
def test_tablet_family_limits_versions_and_rechecks_filters(tmp_path, brand, family, variant, other):
    listings = [row("101", title=f"{variant} 128G Wi-Fi 2024款"),
                row("102", title=f"{other} 128G Wi-Fi 2024款"),
                row("103", title=f"{variant} 256G Wi-Fi 2024款"),
                row("104", title=f"{variant} 128G 插卡版 2024款"),
                row("105", title=f"{variant} 128G Wi-Fi 2023款")]
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]))
    source.refresh()
    filters = {"brand": brand, "category": "tablet", "model": family, "capacity": "128G",
               "year": "2024", "network": "wifi"}
    result = source.matches(filters, group_id=GROUP_ID, active_only=True)
    assert [item["id"] for item in result["candidates"]] == ["101"]
    scope = {"group_id": GROUP_ID, "observed_at": result["observed_at"]}
    assert source.revalidate(filters, ["101"], **scope)
    assert not source.revalidate(filters, ["102"], **scope)
    assert not source.revalidate({**filters, "model_id": "42"}, ["101"], **scope)


def test_multi_model_limit_is_per_model_in_one_snapshot(tmp_path, monkeypatch):
    rows = [row(str(index), title="苹果 13 256G", price=100000 + index) for index in range(25)]
    rows.extend([row("mid", title="iPhone 14 256G", price=200000),
                 row("high", title="iPhone 15 256G", price=300000),
                 row("wrong", title="iPhone 15 Pro 256G", price=80000)])
    source = pool(tmp_path, QueuedClient([rows, [], [member()], [row("new", title="苹果 14 256G")], [], [member()]]))
    version = source.refresh()["observed_at"]
    filters = {"model_options": [{"brand": "苹果", "model": f"iPhone {model}"} for model in (13, 14, 15)],
               "capacity": "256G"}
    assert [item["id"] for item in source.matches(filters, active_only=True, limit=1)["candidates"]] == [
        "0", "mid", "high"]
    snapshot = source._snapshot

    def refresh_after_snapshot(connection, **kwargs):
        meta = snapshot(connection, **kwargs)
        assert source.refresh()["observed_at"] > version
        return meta

    with monkeypatch.context() as patch:
        patch.setattr(source, "_snapshot", refresh_after_snapshot)
        result = source.matches(filters, active_only=True)
    assert result["observed_at"] == version
    assert result["stats"]["model_complete"] == [True, True, True]
    assert [(item["id"], item["model_index"]) for item in result["candidates"]] == [
        *((str(index), 0) for index in range(20)), ("mid", 1), ("high", 2)]
    assert not source.revalidate(filters, ["mid", "high"], observed_at=version, model_indices=[1, 2])


def test_multi_model_pairs_specs_and_rechecks_each_selection(tmp_path):
    rows = [row("apple", title="苹果13 128G 黑色 电90 小花", price=180000),
            row("xiaomi", title="小米14 256G 白色 电92 靓机", price=220000),
            row("wrong-apple", title="苹果13 256G 白色 电91", price=150000),
            row("wrong-xiaomi", title="小米14 128G 黑色 电96", price=180000),
            row("wrong-color", title="小米14 256G 黑色 电95", price=180000),
            row("expensive", title="苹果13 128G 黑色 电90", price=200001),
            row("low-battery", title="小米14 256G 白色 电89", price=210000)]
    source = pool(tmp_path, QueuedClient([rows, [], [member()]]))
    version = source.refresh()["observed_at"]
    filters = {"model_options": [
        {"brand": "苹果", "model": "13", "capacity": "128G", "color": "黑色", "price_max": 2000, "condition": "靓机"},
        {"brand": "小米", "model": "小米 14", "capacity": "256G", "color": "白色", "price_max": 2300, "condition": "靓机"}],
        "battery_min": 90}
    result = source.matches(filters, active_only=True)
    assert result["complete"]
    assert [(item["id"], item["model_index"]) for item in result["candidates"]] == [("xiaomi", 1), ("apple", 0)]
    selected = ["apple", "xiaomi"]
    assert source.revalidate(filters, selected, observed_at=version)
    assert source.revalidate(filters, selected, observed_at=version, model_indices=[0, 1])
    for invalid in ([1, 0], [0], [0, 2], [0, -1], [False, True], [0, 1, 1], "01"):
        assert not source.revalidate(filters, selected, observed_at=version, model_indices=invalid)
    for listing in rows[2:]:
        assert not source.revalidate(filters, [listing["commodity_id"]], observed_at=version)


def test_multi_model_missing_evidence_is_scoped_and_counted_once(tmp_path):
    filters = {"model_options": [{"brand": "苹果", "model": "13"}, {"brand": "苹果", "model": "14"}],
               "capacity": "256G"}
    source = pool(tmp_path, QueuedClient([[row("unknown-size", title="苹果13")], [], [member()],
                                         [row("unknown-model", title="苹果 手机 256G")], [], [member()]]))
    source.refresh()
    first = source.matches(filters, active_only=True)
    assert not first["complete"] and not first["candidates"]
    assert first["stats"] == {"missing_evidence": 1, "model_complete": [False, True]}
    source.refresh()
    second = source.matches(filters, active_only=True)
    assert second["stats"] == {"missing_evidence": 1, "model_complete": [False, False]}


def test_multi_model_aliases_cannot_duplicate_a_quota(tmp_path):
    source = pool(tmp_path, QueuedClient([[row("apple", title="苹果13 256G")], [], [member()]]))
    version = source.refresh()["observed_at"]
    filters = {"model_options": [{"brand": "苹果", "model": "13"}, {"brand": "Apple", "model": "iPhone 13"}]}
    with pytest.raises(IntegrationUnavailable):
        source.matches(filters, active_only=True)
    with pytest.raises(IntegrationUnavailable):
        source.revalidate(filters, ["apple"], observed_at=version)


def test_additional_purchase_requirements_need_explicit_consistent_evidence(tmp_path):
    source = pool(tmp_path, QueuedClient([[
        row("exact", title="iPhone 17 8+256G 黑色 国行 原机 卡贴 电池健康度91% 保修30天"),
        row("missing", title="iPhone 17 256G 黑色"),
        row("conflict", title="苹果17 8+256G 国行 原装 卡贴 电91 保修30天", text="电80 换屏"),
    ], [], [member()]]))
    source.refresh()
    filters = {"model": "iPhone 17", "capacity": "256GB", "memory": "8G", "original": True,
               "location": "国行", "purchase_channel": "卡贴", "battery_min": 90, "battery_max": 91,
               "warranty_days_min": 30, "price_max": 2800}
    result = source.matches(filters, active_only=True)
    assert [entry["id"] for entry in result["candidates"]] == ["exact"]
    assert result["candidates"][0]["specs"]["original"] is True
    assert result["candidates"][0]["specs"]["battery_health"] == 91
    assert not result["complete"]
    for field, value in {"memory": "12G", "original": False, "location": "美版", "purchase_channel": "官网",
                         "battery_min": 91.1, "warranty_days_min": 31, "price_max": 2799.999}.items():
        changed = {**filters, field: value, "battery_max": 100}
        assert not source.matches(changed, active_only=True)["candidates"]


def test_revalidate_requires_active_group_exact_ids_and_same_snapshot(tmp_path):
    members = [member(), member("78", group_name="其他群"), member("79", group_state=0),
               member("80", left_time="2026-01-01"), member("81", active_flag=0)]
    rows = [row(entry["uid"], seller_uid=entry["uid"]) for entry in members]
    source = pool(tmp_path, QueuedClient([rows, [], members, rows, [], members,
                                         rows, [], IntegrationUnavailable("membership failed")]))
    version = source.refresh()["observed_at"]
    filters = {"model": "iPhone 15 Pro"}
    assert [entry["id"] for entry in source.matches(filters, active_only=True)["candidates"]] == ["77"]
    for invalid in (["78"], ["79"], ["80"], ["81"], ["77", "77"], [], ["77", "88"]):
        assert not source.revalidate(filters, invalid, observed_at=version)
    with sqlite3.connect(source.db_path) as connection:
        connection.execute("UPDATE items SET onsale_state = 0 WHERE commodity_id = ?", ("77",))
    assert not source.revalidate(filters, ["77"], observed_at=version)
    fresh = source.refresh()["observed_at"]
    assert fresh > version and not source.revalidate(filters, ["77"], observed_at=version)
    assert source.revalidate(filters, ["77"], observed_at=fresh)
    failed = source.refresh()
    assert not failed["available"] and not failed["complete"]
    with pytest.raises(IntegrationUnavailable):
        source.revalidate(filters, ["77"], observed_at=fresh)


def test_partial_export_excludes_old_rows_even_with_frozen_clock(tmp_path):
    source = pool(tmp_path, QueuedClient([[row("old")], [], [member()],
                                         [row(str(index)) for index in range(1001)], [], [member()]]), max_rows=1000)
    source.refresh()
    status = source.refresh()
    assert not status["complete"]
    filters = {"model": "iPhone 15 Pro"}
    assert not source.revalidate(filters, ["old"], observed_at=status["observed_at"])
    assert "old" not in {entry["id"] for entry in source.matches(filters, limit=1100)["candidates"]}
    assert source.list_rows()["total_rows"] == 1000


def test_migrate_old_pool_backfills_specs_without_remote_refresh(tmp_path):
    source = pool(tmp_path, QueuedClient([]))
    with sqlite3.connect(source.db_path) as connection:
        connection.execute("CREATE TABLE items (commodity_id TEXT PRIMARY KEY, seller_uid TEXT, price_fen INTEGER, "
                           "title TEXT, raw_text TEXT, extracted TEXT, extraction_source TEXT, refreshed_at REAL)")
        connection.execute("INSERT INTO items VALUES ('old', '77', 10000, 'iPhone 17 256G 白色', '', '{}', 'model', 42)")
        connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO meta VALUES ('observed_at','42'), ('available','1'), ('complete','1')")
    filters = {"brand": "苹果", "model": "17", "color": "白", "capacity": "256GB"}
    assert source.matches(filters)["candidates"][0]["id"] == "old"
    status = source.status()
    assert status["pending_refresh"] and not status["available"] and not status["complete"]
    with pytest.raises(IntegrationUnavailable):
        source.matches(filters, active_only=True)
    with sqlite3.connect(source.db_path) as connection:
        assert {row[1] for row in connection.execute("PRAGMA index_list(items)")} >= {"items_model", "items_publication_group"}
        connection.execute("UPDATE items SET title = 'iPhone 14 红色', raw_text = '17', extracted = '{}'")
    assert source.matches(filters)["candidates"][0]["id"] == "old"


def test_uninitialized_mirror_distinguishes_pending_from_failed_export(tmp_path):
    source = pool(tmp_path, QueuedClient([IntegrationUnavailable("Doris down"), [], []]))
    assert source.status()["pending_refresh"] and not source.status()["available"]
    failed = source.refresh()
    assert not failed["available"] and not failed["pending_refresh"] and failed["last_error"]
    ready = source.refresh()
    assert ready["available"] and ready["complete"] and not ready["pending_refresh"]


@pytest.mark.parametrize("invalid", [None, [], {"eligible": None}, {"eligible": {"group_id": "wrong"}}])
def test_corrupt_trade_group_index_never_resolves_a_route(sql_export, invalid):
    client, source = sql_export
    client.external("101", "苹果17 256G")
    source.refresh()
    assert "eligible" in source.trade_groups()
    with sqlite3.connect(source.db_path) as connection:
        connection.execute("UPDATE meta SET value=? WHERE key='trade_groups'", (json.dumps(invalid),))
    assert source.trade_groups() == {}


@pytest.mark.parametrize("bad_stamp", ["invalid", "inf", "99999999999"])
def test_invalid_mirror_generation_cannot_trap_future_exports(tmp_path, bad_stamp):
    source = pool(tmp_path, QueuedClient([[row()], [], [member()], [row()], [], [member()]]))
    source.refresh()
    with sqlite3.connect(source.db_path) as connection:
        connection.execute("UPDATE meta SET value=? WHERE key IN ('observed_at','refreshed_at')", (bad_stamp,))
    assert source.status()["pending_refresh"] and not source.status()["available"]
    with pytest.raises(IntegrationUnavailable):
        source.matches({"model": "iPhone 15 Pro"}, active_only=True)
    assert source.refresh()["available"]


@pytest.mark.parametrize("previous", ["legacy", "wrong-version", "expired"])
def test_restart_keeps_old_rows_for_workbench_only_until_fresh_export(tmp_path, previous):
    listing = row("old", title="iPhone 17-Pro Max 256G")
    client = QueuedClient([[listing], [], [member()], [listing], [], [member()]])
    initial = pool(tmp_path, client, refresh_seconds=120)
    stamp = initial.refresh()["observed_at"]
    with sqlite3.connect(initial.db_path) as connection:
        if previous == "legacy":
            connection.execute("ALTER TABLE items DROP COLUMN onsale_state")
            connection.execute("DELETE FROM meta WHERE key='schema_version'")
        elif previous == "wrong-version":
            connection.execute("UPDATE meta SET value='outdated' WHERE key='schema_version'")
            connection.execute("UPDATE items SET spec_model='iPhone 17'")
    source = pool(tmp_path, client, refresh_seconds=120)
    if previous == "expired":
        assert source.status()["available"] and not source.status()["pending_refresh"]
        source.clock.advance(241)
    status = source.status()
    assert not status["available"] and status["pending_refresh"] and not status["complete"]
    page = source.list_rows(active_only=True, group_names=(QILIN_GROUP_NAME,))
    assert not page["available"] and [entry["id"] for entry in page["rows"]] == ["old"]
    filters = {"model": "iPhone 17", "capacity": "256G"}
    with pytest.raises(IntegrationUnavailable):
        source.matches(filters, active_only=True)
    with pytest.raises(IntegrationUnavailable):
        source.revalidate(filters, ["old"], observed_at=stamp)
    refreshed = source.refresh()
    assert refreshed["available"] and not refreshed["pending_refresh"] and refreshed["observed_at"] > stamp
    assert not source.matches(filters, active_only=True)["candidates"]
    assert source.revalidate({"model": "iPhone 17 Pro Max"}, ["old"], observed_at=refreshed["observed_at"])


def test_unknown_membership_is_distinct_from_known_ineligible_and_other_models(tmp_path):
    rows = [row("absent", seller_uid="1"), row("unknown", seller_uid="2"),
            row("inactive", seller_uid="3"), row("elsewhere", seller_uid="4")]
    membership = [member("2", group_state=None), member("3", active_flag=0), member("4", group_name="其他群")]
    source = pool(tmp_path, QueuedClient([rows, [], membership]))
    source.refresh()
    missing = source.matches({"model": "iPhone 15 Pro"}, active_only=True)
    assert not missing["candidates"] and not missing["complete"]
    assert missing["stats"]["missing_evidence"] == 2
    different = source.matches({"model": "iPhone 17"}, active_only=True)
    assert different["complete"] and not different["candidates"]


def test_unknown_state_skips_item_without_claiming_no_goods(tmp_path):
    source = pool(tmp_path, QueuedClient([[], [{**row(), "commodity_state": None}], [member()]]))
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro"}, active_only=True)
    assert not result["complete"] and not result["candidates"]


def test_unresolved_catalog_and_conflicting_or_unrelated_attributes_never_pass(tmp_path):
    catalog = Catalog({"iPhone 17": [{"brand": "Apple", "model": "iPhone 17", "model_id": version}
                                      for version in ("one", "two")]})
    listings = [row("ambiguous", title="iPhone 17 256G"), row("xiaomi", title="小米17 256G"),
                row("variants", title="苹果17 128/256G"), row("negated", title="苹果17 非国行 不是原机")]
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]), catalog=catalog)
    source.refresh()
    for filters in ({"model": "iPhone 17", "capacity": "256GB"}, {"model": "小米17", "color": "米色"},
                    {"model": "iPhone 17", "location": "国行"}, {"model": "iPhone 17", "original": True}):
        assert not source.matches(filters, active_only=True)["candidates"]


def test_extracted_numeric_identity_accepts_title_token_and_bare_storage_but_never_price(tmp_path):
    catalog = Catalog({"17": [{"brand": "Apple", "model": "17"}]})
    listings = [row("model", title="17"), row("short", title="17 256 黑"),
                row("price", title="价格 1700"), row("note", title="已更新", text="17"),
                row("brand", title="小米17 256 黑"), row("version", title="iPhone 17 Pro 256 黑")]
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]), catalog=catalog)
    source.refresh()
    filters = {"brand": "Apple", "model": "17"}
    assert {item["id"] for item in source.matches(filters, active_only=True)["candidates"]} == {"model", "short"}
    result = source.matches({**filters, "capacity": "256", "color": "黑色"}, active_only=True)
    assert [item["id"] for item in result["candidates"]] == ["short"]
    assert result["candidates"][0]["specs"]["capacity"] == "256G"
    for other_model in ("小米17", "iPhone 17 Pro"):
        assert not source.matches({"model": other_model}, active_only=True)["candidates"]


def test_non_phone_inventory_is_excluded_from_missing_phone_evidence(tmp_path):
    listings = [row("tablet", title="Apple iPad Pro 17"), row("case", title="iPhone 17 手机壳"),
                row("other", title="华为畅享 70"), row("untitled", title="", text="苹果 iPad 17")]
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]))
    source.refresh()
    result = source.matches({"model": "iPhone 17", "color": "黑色"}, active_only=True)
    assert result["complete"] and not result["candidates"]


def test_verified_fields_survive_short_titles_but_never_override_conflicts():
    fields = {"brand": "Apple", "model": "iPhone 17", "color": "黑色钛金属", "capacity": "256"}
    for title in ("17", "17 256 黑", "国行17", "现货"):
        specs = structured_specs(title, "", fields)
        assert (specs["brand"], specs["model"], specs["color"], specs["capacity"]) == ("苹果", "iPhone 17", "黑色", "256G")
    for title in ("苹果14", "小米17", "17 Pro", "14 256 黑", "iPhone 17 Pro Max"):
        assert structured_specs(title, "", fields)["model"] is None
    conflict = structured_specs("17 512 白", "", fields)
    assert conflict["color"] is None and conflict["capacity"] is None
    assert structured_specs("国行17", "", {"brand": "小米", "model": "17"})["brand"] == "小米"


def test_generated_specs_need_evidence_even_when_identity_is_correct(tmp_path):
    transport, _calls = endpoint([completion(json.dumps({"items": [
        {"index": 0, "brand": "Apple", "model": "17", "capacity": "256G", "color": "黑色"},
        {"index": 1, "brand": "Apple", "model": "17", "capacity": "256", "color": "黑色"}]}))])
    client = QueuedClient([[row("unknown", title="17"), row("short", title="17 256 黑")], [], [member()]])
    source = pool(tmp_path, client, model_endpoint=transport, model="test")
    source.refresh()
    result = source.matches({"model": "iPhone 17", "capacity": "256GB", "color": "黑"}, active_only=True)
    assert [entry["id"] for entry in result["candidates"]] == ["short"]
    assert not result["complete"]


def test_iqoo_is_a_vivo_family_and_pro_plus_is_not_pro(tmp_path):
    titles = ("iQOO 13 Pro+ 512G", "vivo iQOO 13 Pro 512G", "vivo 13 Pro+ 512G", "iQOO 13 512G")
    source = pool(tmp_path, QueuedClient([[row(str(index), title=title) for index, title in enumerate(titles)],
                                         [], [member()]]))
    source.refresh()
    for brand, model, expected in (("vivo", "iQOO 13 Pro+", "0"), ("iQOO", "13 Pro+", "0"),
                                   ("vivo", "vivo iQOO 13 Pro", "1"), ("vivo", "13 Pro+", "2"),
                                   ("iQOO", "13", "3")):
        result = source.matches({"brand": brand, "model": model}, active_only=True)
        assert [item["id"] for item in result["candidates"]] == [expected]


def test_huawei_special_editions_and_original_memory_recall(tmp_path):
    titles = ["华为 Mate 80 RS 非凡大师", "华为 Mate 80", "华为 Mate XT 2 非凡大师", "华为 Ascend XT2",
              "华为X6 12➕512G 纯原", "华为 Mate X6 12+512G 纯原屏", "华为 Mate X6 12+512G 非纯原",
              "华为 Mate X6 12+512G 纯原 换屏", "华为 Mate X6 16+512G 纯原", "华为 Mate X6 12+512G 纯原配件"]
    catalog = Catalog({name: [{"brand": "华为", "model": name}] for name in titles[:4]})
    source = pool(tmp_path, QueuedClient([[row(str(index), title=title) for index, title in enumerate(titles)],
                                         [], [member()]]), catalog=catalog)
    source.refresh()
    for index, title in enumerate(titles[:4]):
        result = source.matches({"model": title, "brand": "华为"}, active_only=True)
        assert [item["id"] for item in result["candidates"]] == [str(index)]
    filters = {"brand": "华为", "model": "华为 Mate X6", "original": True, "capacity": "512G", "memory": "12G"}
    result = source.matches(filters, active_only=True)
    assert [item["id"] for item in result["candidates"]] == ["4"]
    assert source.revalidate(filters, ["4"], observed_at=result["observed_at"])


def test_active_items_require_price_current_state_and_no_departure(tmp_path):
    rows = [row("zero", price=0), row("migrated"), row("left", seller_uid="78")]
    source = pool(tmp_path, QueuedClient([rows, [], [member(), member("78", left_time="2026-01-01")]]))
    stamp = source.refresh()["observed_at"]
    with sqlite3.connect(source.db_path) as connection:
        connection.execute("UPDATE items SET onsale_state=NULL WHERE commodity_id='migrated'")
    filters = {"model": "iPhone 15 Pro"}
    result = source.matches(filters, active_only=True)
    assert not result["candidates"] and not result["complete"]
    assert not source.list_rows(active_only=True)["rows"]
    for listing in rows:
        assert not source.revalidate(filters, [listing["commodity_id"]], observed_at=stamp)


def test_claimed_generation_cannot_be_a_price_system_decimal_or_count():
    for title in ("苹果 17.3系统", "苹果17 系统", "苹果17元", "苹果 17 台", "17 个", "17.2", "17 %", "17 件"):
        for fields in ({}, {"brand": "Apple", "model": "17"}, {"brand": "苹果", "model": "iPhone 17"}):
            assert structured_specs(title + " 256G", "", fields)["model"] is None
    for title in ("苹果17 256G", "苹果17台版", "苹果17 1台", "iPhone17 价格 1700元", "苹果17 99%"):
        assert structured_specs(title, "", {})["model"] == "iPhone 17"


def test_numeric_model_extraction_rejects_trade_text_and_price_before_storage(tmp_path):
    transport, _calls = endpoint([completion(json.dumps({"items": [
        {"index": index, "brand": "Apple", "model": "17"} for index in range(2)]}))])
    client = QueuedClient([[row("price", title="1700元"), row("note", title="已更新", text="17")], [], [member()]])
    source = pool(tmp_path, client, model_endpoint=transport, model="test")
    assert source.refresh()["model_extracted"] == 0
    assert not source.matches({"model": "iPhone 17"}, active_only=True)["candidates"]


@pytest.fixture
def sql_export(tmp_path):
    with closing(sqlite3.connect(":memory:")) as database:
        client = SyntheticDoris(database)
        yield client, pool(tmp_path, client)
def test_each_listing_belongs_to_its_unique_creation_period_not_all_current_memberships(sql_export):
    client, source = sql_export
    client.database.executescript(f"""
        UPDATE {MEMBER_TABLE} SET left_time='2026-01-02', active_flag=0, active_group_id=NULL WHERE uid='77';
        INSERT INTO {MEMBER_TABLE} VALUES ('77','other','other',1,1,'2026-01-02',NULL,1),
                                          ('77','eligible','eligible',1,1,'2026-01-03',NULL,1);
    """)
    for identifier, created in [("before", "2025-12-31"), ("first", "2026-01-01"), ("second", "2026-01-02"),
                                ("ambiguous", "2026-01-03"), ("missing", None), ("invalid", "not a date")]:
        client.external(identifier, "苹果17 256G", created=created)
    stamp = source.refresh()["observed_at"]
    filters = {"model": "iPhone 17"}
    for group_id, expected, other in [("eligible", "first", "second"), ("other", "second", "first")]:
        result = source.matches(filters, active_only=True, group_id=group_id, limit=1)
        assert [item["id"] for item in result["candidates"]] == [expected]
        assert not result["complete"] and result["stats"]["missing_evidence"] == 4
        assert source.revalidate(filters, [expected], observed_at=stamp, group_id=group_id)
        assert not source.revalidate(filters, [other], observed_at=stamp, group_id=group_id)
        assert [item["id"] for item in source.list_rows(group_id=group_id, active_only=True)["rows"]] == [expected]
        backend = DorisSupplyBackend(client, None, source.clock)
        assert backend.verify_product_link([expected], expected_items=result["candidates"])["group_id"] == group_id
    with pytest.raises(IntegrationUnavailable):
        source.matches(filters, active_only=True, group_id=None)


@pytest.mark.parametrize("created", ["2026-01-01T00:00:00+08:00", "2025-12-31T16:00:00Z", "1767196800", "1767196800000"])
def test_publication_uses_beijing_start_boundary_and_rejects_invalid_history(sql_export, created):
    client, source = sql_export
    client.external("101", "苹果17 256G", created=created)
    source.refresh()
    assert [item["id"] for item in source.list_rows(active_only=True)["rows"]] == ["101"]
    client.database.executescript(f"""
        UPDATE {MEMBER_TABLE} SET state=0, left_time='2026-01-02', active_flag=0 WHERE uid='77';
        INSERT INTO {MEMBER_TABLE} VALUES ('77','eligible','eligible',1,1,'2026-01-03',NULL,1);
    """)
    source.refresh()
    result = source.matches({"model": "iPhone 17"}, active_only=True)
    assert not result["candidates"] and not result["complete"]


def test_export_retains_only_relevant_unknowns_without_display_or_recommendation(sql_export):
    client, source = sql_export
    for identifier in ("internal-no-latest", "internal-null-sale", "internal-null-publish", "internal-off"):
        client.internal(identifier, "苹果17 256G")
    for identifier in ("external-null-sale", "external-null-publish", "external-off"):
        client.external(identifier, "苹果17 256G")
    client.database.executescript(f"""
        DELETE FROM {STATE_TABLE} WHERE commodity_id='internal-no-latest' AND is_latest_by_commodity=1;
        UPDATE {STATE_TABLE} SET commodity_state=NULL WHERE commodity_id='internal-null-sale';
        UPDATE {INTERNAL_INDEX} SET state=NULL WHERE commodity_id='internal-null-publish';
        UPDATE {EXTERNAL_VIEW} SET commodity_state=NULL WHERE commodity_id='external-null-sale';
        UPDATE {EXTERNAL_VIEW} SET state=NULL WHERE commodity_id='external-null-publish';
        UPDATE {STATE_TABLE} SET commodity_state=0 WHERE commodity_id='internal-off';
        UPDATE {EXTERNAL_VIEW} SET state=0 WHERE commodity_id='external-off';
    """)
    observed_at = source.refresh()["observed_at"]
    filters = {"model": "iPhone 17", "capacity": "256G"}
    for active_only in (False, True):
        assert not source.list_rows(active_only=active_only)["rows"]
        result = source.matches(filters, active_only=active_only)
        assert not result["candidates"] and not result["complete"]
        assert result["stats"]["missing_evidence"] == 5
        assert source.matches({"model": "iPhone 14"}, active_only=active_only)["complete"]
        assert source.matches({**filters, "capacity": "512G"}, active_only=active_only)["complete"]
    assert not source.revalidate(filters, ["internal-no-latest"], observed_at=observed_at)
    with sqlite3.connect(source.db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 5


@pytest.mark.parametrize("secondary_state", [None, 0, 1])
def test_duplicate_ids_are_unknown_instead_of_becoming_unverifiable_collections(sql_export, secondary_state):
    client, source = sql_export
    for identifier in ("external", "internal"):
        client.external(identifier, "苹果17 256G")
        client.internal(identifier, "苹果17 256GB 白色")
    client.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_state=? WHERE commodity_id='internal'", (secondary_state,))
    client.database.execute(f"UPDATE {INTERNAL_INDEX} SET state=? WHERE commodity_id='external'", (secondary_state,))
    stamp = source.refresh()["observed_at"]
    result = source.matches({"model": "iPhone 17"}, active_only=True)
    assert not result["complete"] and not result["candidates"] and result["stats"]["missing_evidence"] == 2
    assert source.matches({"model": "iPhone 14"}, active_only=True)["complete"]
    for identifier in ("internal", "external"):
        assert not source.revalidate({"model": "iPhone 17"}, [identifier], observed_at=stamp)
        with pytest.raises(IntegrationUnavailable):
            DorisSupplyBackend(client, None, source.clock).verify_product_link([identifier])


def test_conflicting_ids_retain_only_the_affected_model_evidence(sql_export):
    client, source = sql_export
    client.external("shared", "小米17 256G")
    client.internal("shared", "苹果17 256G")
    source.refresh()
    for model in ("小米17", "iPhone 17"):
        result = source.matches({"model": model}, active_only=True)
        assert not result["candidates"] and not result["complete"]
    assert source.matches({"model": "iPhone 14"}, active_only=True)["complete"]
    assert source.list_rows()["total_rows"] == 0


@pytest.mark.parametrize("active", [0, 1])
def test_newer_other_group_cannot_hide_current_qilin_period(sql_export, active):
    client, source = sql_export
    client.external("101", "苹果17 256G")
    client.database.execute(f"INSERT INTO {MEMBER_TABLE} VALUES ('77','other','other',1,?,'2026-01-02',?,1)",
                            (active, None if active else "2026-01-03"))
    stamp = source.refresh()["observed_at"]
    filters = {"model": "iPhone 17"}
    item, = source.matches(filters, active_only=True)["candidates"]
    assert item["seller_group_id"] == "eligible" and source.revalidate(filters, ["101"], observed_at=stamp)
    assert DorisSupplyBackend(client, None, source.clock).verify_product_link(["101"], expected_items=[item])["group_id"] == "eligible"
    client.database.execute(f"INSERT INTO {MEMBER_TABLE} VALUES ('77','eligible',NULL,1,0,'2026-01-04','2026-01-05',1)")
    with pytest.raises(IntegrationUnavailable):
        DorisSupplyBackend(client, None, source.clock).verify_product_link(["101"], expected_items=[item])
    source.refresh()
    result = source.matches(filters, active_only=True)
    assert not result["candidates"] and result["complete"]


@pytest.mark.parametrize("group,joined,state", [("eligible", "2026-01-01", 0), ("eligible", None, 0),
                                                 ("eligible", "2026-01-02", None), ("another", "2026-01-02", 1)])
def test_uncertain_group_period_cannot_authorize_recommendation(sql_export, group, joined, state):
    client, source = sql_export
    client.external("101", "苹果17 256G")
    client.database.execute(f"INSERT INTO {GROUP_TABLE} VALUES ('another',?,1,'corp','chat-3')", (QILIN_GROUP_NAME,))
    client.database.execute(f"INSERT INTO {MEMBER_TABLE} VALUES ('77',?,?,?,1,?,NULL,1)", (group, group, state, joined))
    source.refresh()
    result = source.matches({"model": "iPhone 17"}, active_only=True)
    assert not result["candidates"] and not result["complete"]


def test_full_listing_evidence_is_local_and_only_summaries_leave_mirror(tmp_path):
    title = "苹果17 256G 黑色 " + "靓机" * 130
    text = "说明" * 130
    listings = [row("good", title=title, text=text), row("conflict", title=title, text=text + " 苹果17 Pro 白色 128G")]
    transport, calls = endpoint([completion('{"items":[]}')])
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]), model_endpoint=transport, model="offline")
    stamp = source.refresh()["observed_at"]
    filters = {"model": "iPhone 17", "color": "黑色", "capacity": "256G"}
    item, = source.matches(filters, active_only=True)["candidates"]
    assert item["id"] == "good" and item["title"] == title[:240]
    assert item["listing_digest"] == listing_digest(title, text) != listing_digest(title[:240], text[:240])
    assert not source.revalidate(filters, ["conflict"], observed_at=stamp)
    for entry in json.loads(calls[0]["messages"][-1]["content"])["items"]:
        assert entry["title"] == title[:240] and entry["text"] == text[:240]
    for entry in source.list_rows(active_only=True)["rows"]:
        assert entry["title"] == title[:240] and entry["raw_text"] == text[:240]
    with sqlite3.connect(source.db_path) as connection:
        assert connection.execute("SELECT title,raw_text FROM items WHERE commodity_id='good'").fetchone() == (title, text)


def test_excessive_listing_is_skipped_without_claiming_complete_export(tmp_path):
    source = pool(tmp_path, QueuedClient([[row("large", text="无" * 100000), row("ok")], [], [member()]]))
    status = source.refresh()
    assert status["available"] and not status["complete"]
    assert [item["id"] for item in source.list_rows()["rows"]] == ["ok"]


def test_denied_storage_and_gift_cases_do_not_supply_unrelated_specs(sql_export):
    client, source = sql_export
    for index, title in enumerate(("苹果17 非256G", "苹果17 不是256G", "苹果17 可扩容256G", "苹果17 128G 可扩至256GB")):
        client.external(str(index), title)
        assert structured_specs(title, "", {"capacity": "256"})["capacity"] != "256G"
    client.external("case", "苹果17 256G 手机壳")
    client.external("gift", "苹果17 256G 赠手机壳")
    client.external("gift2", "苹果17 256G 白色")
    client.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_text='赠送一个黑色手机壳' WHERE commodity_id='gift2'")
    source.refresh()
    filters = {"model": "iPhone 17", "capacity": "256G"}
    result = source.matches(filters, active_only=True)
    assert [item["id"] for item in result["candidates"]] == ["gift", "gift2"]
    assert not source.matches({**filters, "color": "黑色"}, active_only=True)["candidates"]
    assert source.matches({**filters, "color": "白色"}, active_only=True)["candidates"][0]["id"] == "gift2"
    assert source.matches({**filters, "capacity": "128G"}, active_only=True)["candidates"][0]["id"] == "3"


def test_legacy_or_generated_gift_attributes_do_not_replace_evidence():
    for verified in (False, True):
        for gift in ("送个手机壳", "赠送一个全新黑色手机壳", "赠黑色保护壳"):
            fields = {"model": "iPhone 17", "capacity": "256GB"}
            if "黑色" in gift:
                fields["color"] = "黑色"
            specs = structured_specs("苹果17 128G 白色", "可扩容256G " + gift, fields, verified=verified)
            assert (specs["model"], specs["capacity"], specs["color"]) == ("iPhone 17", "128G", "白色")


def assert_active_matches_and_revalidation(source, listings, filters, expected):
    result = source.matches(filters, active_only=True)
    matched = {candidate["id"] for candidate in result["candidates"]}
    revalidated = {item["commodity_id"] for item in listings
                   if source.revalidate(filters, [item["commodity_id"]], observed_at=result["observed_at"])}
    assert (matched, revalidated) == (expected, expected)


@pytest.mark.parametrize("wrong_base", [False, True])
def test_version_separators_never_downgrade_to_base(tmp_path, wrong_base):
    listings = [row("base", title="苹果17 256G"), row("dash", title="iPhone 17-Pro Max 256G"),
                row("brackets", title="苹果17【ProMax】256G"), row("split", title="苹果17-Pro-Max 256G"),
                row("pro", title="苹果17（Pro）256G")]
    catalog = Catalog({"17": [{"brand": "Apple", "model": "iPhone 17"}]}) if wrong_base else None
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]), catalog=catalog)
    source.refresh()
    for model, expected in (("17", {"base"}), ("17 Pro", {"pro"}), ("17 Pro Max", {"dash", "brackets", "split"})):
        filters = {"brand": "苹果", "model": model, "capacity": "256G"}
        assert_active_matches_and_revalidation(source, listings, filters, set() if wrong_base and model != "17" else expected)


def test_only_handset_colors_count_for_active_matches_and_revalidation(tmp_path):
    listings = [row("spot", title="苹果17 256G 屏幕有黑色斑点"), row("cable", title="苹果17 256G 带黑色充电线"),
                row("white", title="苹果17 256G 白色 带黑色充电线"), row("black", title="苹果17 256G 黑色 附带白色充电线"),
                row("same", title="苹果17 256G 黑色", text="带黑色充电线"),
                row("white2", title="苹果17 256G 白色", text="屏幕有黑色斑点")]
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]))
    source.refresh()
    for color, expected in (("黑色", {"black", "same"}), ("白色", {"white", "white2"})):
        filters = {"model": "iPhone 17", "capacity": "256G", "color": color}
        assert_active_matches_and_revalidation(source, listings, filters, expected)


@pytest.mark.parametrize("verified", [False, True])
def test_unrelated_extracted_color_cannot_replace_or_conflict_with_handset_color(verified):
    fields = {"brand": "Apple", "model": "iPhone 17", "color": "黑色钛金属"}
    for detail in ("屏幕有黑色斑点", "带黑色充电线", "送黑色数据线"):
        assert structured_specs("苹果17 256G", detail, fields, verified=verified)["color"] is None
        assert structured_specs("苹果17 256G 白色", detail, fields, verified=verified)["color"] == "白色"


@pytest.mark.parametrize("use_model", [False, True])
def test_only_explicit_handset_original_passes_recall_and_revalidation(tmp_path, use_model):
    title = "iPhone 17 256G"
    listings = [row("gift", title=title + " 送原装耳机"), row("cable", title=title, text="送原装数据线"),
                row("parts", title=title, text="配件全原装，电池原装"), row("unclear", title=title, text="是否原装？"),
                row("original", title=title + " 整机原装 屏幕无划痕", text="送原装耳机"), row("all", title=title, text="全原 电池90%"),
                row("repaired", title=title, text="换屏，带原装数据线"), row("conflict", title=title, text="原机 换屏")]
    model = {"brand": "Apple", "model": "iPhone 17"}
    batch = {"items": [{**model, "index": index, "condition": "原装", "original": True} for index in range(MODEL_BATCH_SIZE)]}
    transport, calls = endpoint([completion(json.dumps(batch)) for _ in listings[::MODEL_BATCH_SIZE]])
    catalog = None if use_model else Catalog({title: [model]})
    source = pool(tmp_path, QueuedClient([listings, [], [member()]]), catalog=catalog,
                  model_endpoint=transport, model="offline")
    assert source.refresh()["model_extracted"] == (len(listings) if use_model else 0)
    assert bool(calls) is use_model
    for original, expected in [(True, {"original", "all"}), (False, {"repaired"})]:
        assert_active_matches_and_revalidation(source, listings, {**model, "original": original}, expected)


@pytest.mark.parametrize("detail", ["附赠一套全原装充电头", "原装的白色数据线", "耳机是原装的", "原机屏幕", "原装电池90%",
                                     "原装20W充电器", "原装全套配件", "原装 数据线", "非原装配件", "原装？", "是否为原装",
                                     "原装与否不确定", "不保证原装", "原机型", "纯原色", "纯原装屏", "屏幕纯原", "不要纯原"])
def test_ambiguous_or_accessory_evidence_is_not_a_handset_claim(detail):
    for verified in (True, False):
        assert structured_specs("苹果17 256G", detail, {"original": True}, verified=verified)["original"] is None
