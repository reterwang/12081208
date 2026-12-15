"""Offline unit coverage for the alliance on-sale pool export and recall matching."""

import json

import pytest

from middle_platform.alliance_onsale import (AllianceOnsalePool, extract_commodity,
                                             MODEL_BATCH_SIZE, MODEL_EXTRACT_PROMPT)
from middle_platform.contracts import IntegrationUnavailable
from tests.test_trade_business import Clock


def row(commodity_id="2001", seller_uid="77", price=280000, title="iPhone 15 Pro 256G 黑色 靓机", text=""):
    return {"commodity_id": commodity_id, "seller_uid": seller_uid, "commodity_title": title,
            "commodity_text": text, "commodity_price": price, "commodity_state": 1}


class QueuedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.queries = []

    def query(self, sql, params=()):
        self.queries.append((sql, params))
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
    return AllianceOnsalePool(tmp_path / "alliance-onsale.sqlite3", client, Clock(),
                              catalog=catalog, endpoint=model_endpoint, model=model, **overrides)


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
    assert "c.state=1" in client.queries[1][0]


def test_refresh_stores_seller_group_and_source_fields(tmp_path):
    catalog = Catalog({})
    membership = [
        {"uid": "77", "group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce",
         "active_group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce", "active_flag": 1,
         "join_type": 1, "joined_time": "2026-12-11 22:22:35", "left_time": None,
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
        {"uid": "88", "group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce",
         "active_group_id": None, "active_flag": 0, "join_type": 1,
         "joined_time": "2026-12-10 14:07:26", "left_time": "2026-12-11 22:18:51",
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
    ]
    client = QueuedClient([[row("2001", seller_uid="77")],
                           [row("2002", seller_uid="88", title="iPhone 15 Pro 256G 银色")],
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
    with pytest.raises(IntegrationUnavailable):
        source.matches({"model": "iPhone 15 Pro"})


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
        {"uid": "77", "group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce",
         "active_group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce", "active_flag": 1,
         "join_type": 1, "joined_time": "2026-12-11 22:22:35", "left_time": None,
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
        {"uid": "88", "group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce",
         "active_group_id": None, "active_flag": 0, "join_type": 1,
         "joined_time": "2026-12-10 14:07:26", "left_time": "2026-12-11 22:18:51",
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
    ]
    client = QueuedClient([[row("2001", seller_uid="77"),
                            row("2002", seller_uid="88"),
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
        {"uid": "77", "group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce",
         "active_group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce", "active_flag": 1,
         "join_type": 1, "joined_time": "2026-12-11 22:22:35", "left_time": None,
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
        {"uid": "88", "group_id": "c8bc7821-ea2f-463f-a3ad-f5749fb85fce",
         "active_group_id": None, "active_flag": 0, "join_type": 1,
         "joined_time": "2026-12-10 14:07:26", "left_time": "2026-12-11 22:18:51",
         "group_name": "侠客联盟麒麟贸易群", "group_state": 1},
        {"uid": "99", "group_id": "2d97c938-83a5-4848-b7fe-16f93c79d4c7",
         "active_group_id": "2d97c938-83a5-4848-b7fe-16f93c79d4c7", "active_flag": 1,
         "join_type": 1, "joined_time": "2026-12-11 22:22:35", "left_time": None,
         "group_name": "111测试", "group_state": 1},
    ]
    client = QueuedClient([[row("2001", seller_uid="77"),
                            row("2002", seller_uid="88"),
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
