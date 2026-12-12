"""Offline unit coverage for the alliance on-sale pool export and recall matching."""

import json

import pytest

from middle_platform.alliance_onsale import (AllianceOnsalePool, extract_commodity,
                                             FAILED_RETRY_COOLDOWN_SECONDS, MODEL_BATCH_SIZE,
                                             MODEL_EXTRACT_PROMPT)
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
        for text, models in self.models.items():
            if text in query:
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


def pool(tmp_path, client, *, catalog=None, model_endpoint=None, model="", clock=None, **overrides):
    return AllianceOnsalePool(tmp_path / "alliance-onsale.sqlite3", client, clock or Clock(),
                              catalog=catalog, endpoint=model_endpoint, model=model, **overrides)


def test_extract_commodity_deterministic_fields():
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    result = extract_commodity("iPhone 15 Pro 256G 黑色 靓机", "¥2800 换电芯", catalog)
    assert result == {"brand": "Apple", "model": "iPhone 15 Pro", "capacity": "256G",
                      "color": "黑色", "condition": "靓机", "price": 2800.0}


def test_capacity_prefers_storage_over_ram():
    assert extract_commodity("手机 12G+256G 黑色", "", None)["capacity"] == "256G"
    assert extract_commodity("华为Mate60Pro 12+512G", "", None)["capacity"] == "512G"
    assert extract_commodity("iPhone14 1T 星光色", "", None)["capacity"] == "1T"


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
                           [row("2002", seller_uid="88", title="iPhone 15 Pro Max 256G")],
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


def test_price_uses_doris_price_fen_without_currency_symbol(tmp_path):
    catalog = Catalog({})
    source = pool(tmp_path, QueuedClient([[row("2001", price=336700, title="苹果手机16 9成新 3367")],
                                          [], []]), catalog=catalog)
    source.refresh()
    with source._connect() as connection:
        stored_row = connection.execute("SELECT extracted FROM items WHERE commodity_id='2001'").fetchone()
    assert json.loads(stored_row["extracted"])["price"] == 3367.0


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


def test_changed_text_triggers_reextraction(tmp_path):
    catalog = Catalog({})
    transport, calls = endpoint([
        completion(json.dumps({"items": [{"index": 0, "model": "iPhone 15 Pro",
                                          "capacity": "256G"}]}, ensure_ascii=False)),
        completion(json.dumps({"items": [{"index": 0, "model": "iPhone 15 Pro Max",
                                          "capacity": "512G"}]}, ensure_ascii=False)),
    ])
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G")], [], [],
                           [row("2001", title="iPhone 15 Pro Max 512G")], [], []])
    source = pool(tmp_path, client, catalog=catalog,
                  model_endpoint=transport, model="deepseek-v4-flash")
    source.refresh()
    source.refresh()
    assert len(calls) == 2
    with source._connect() as connection:
        extracted = json.loads(connection.execute(
            "SELECT extracted FROM items WHERE commodity_id='2001'").fetchone()["extracted"])
    assert extracted["model"] == "iPhone 15 Pro Max"
    assert extracted["capacity"] == "512G"


def test_failed_row_retries_after_cooldown(tmp_path):
    catalog = Catalog({})
    clock = Clock()
    answers = [completion(json.dumps({"items": [{"index": 0, "model": "iPhone 15 Pro"}]},
                                      ensure_ascii=False))]
    state = {"calls": 0}

    def request(method, path, body):
        state["calls"] += 1
        if state["calls"] == 1:
            raise IntegrationUnavailable("model down")
        return answers.pop(0)

    transport = type("Transport", (), {"request": staticmethod(request)})()
    client = QueuedClient([[row()], [], [], [row()], [], [], [row()], [], []])
    source = pool(tmp_path, client, catalog=catalog, model_endpoint=transport,
                  model="deepseek-v4-flash", clock=clock)
    source.refresh()
    with source._connect() as connection:
        first = connection.execute(
            "SELECT parse_status, model_attempts, parse_error FROM items WHERE commodity_id='2001'").fetchone()
    assert first["parse_status"] == "failed" and first["model_attempts"] == 1 and first["parse_error"]
    source.refresh()
    with source._connect() as connection:
        second = connection.execute(
            "SELECT parse_status, model_attempts FROM items WHERE commodity_id='2001'").fetchone()
    assert second["parse_status"] == "failed" and second["model_attempts"] == 1
    clock.advance(FAILED_RETRY_COOLDOWN_SECONDS + 1)
    source.refresh()
    with source._connect() as connection:
        third = connection.execute(
            "SELECT parse_status, model_attempts, extracted FROM items WHERE commodity_id='2001'").fetchone()
    assert third["parse_status"] == "parsed"
    assert json.loads(third["extracted"])["model"] == "iPhone 15 Pro"


def test_pending_rows_continue_beyond_budget(tmp_path):
    catalog = Catalog({})
    transport, calls = endpoint([
        completion(json.dumps({"items": [{"index": 0, "model": "iPhone 15 Pro"},
                                         {"index": 1, "model": "iPhone 15 Pro Max"}]},
                              ensure_ascii=False)),
        completion(json.dumps({"items": [{"index": 0, "model": "iPhone 14"}]},
                              ensure_ascii=False)),
    ])
    rows = [row("1", title="iPhone 15 Pro 256G"),
            row("2", title="iPhone 15 Pro Max 256G"),
            row("3", title="iPhone 14 128G")]
    client = QueuedClient([rows, [], [], rows, [], []])
    source = pool(tmp_path, client, catalog=catalog, model_endpoint=transport,
                  model="deepseek-v4-flash", model_budget=2)
    first = source.refresh()
    assert first["model_extracted"] == 2
    assert first["parse_pending_count"] == 1
    second = source.refresh()
    assert second["model_extracted"] == 3
    assert second["parse_pending_count"] == 0
    assert len(calls) == 2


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


def test_matches_enforces_condition_options(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G", text="电池90 小花靓"),
                            row("2002", title="iPhone 15 Pro 256G", text="电池90 小花"),
                            row("2003", title="iPhone 15 Pro 256G", text="电池90 靓机")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro", "capacity": "256G",
                             "options": {"condition": ["小花靓", "靓机"]}})
    assert {candidate["id"] for candidate in result["candidates"]} == {"2001", "2003"}
    assert all(candidate["matched_fields"].get("condition") is True for candidate in result["candidates"])


def test_matches_enforces_capacity_options(tmp_path):
    catalog = Catalog({"iPhone 15 Pro": [{"brand": "Apple", "model": "iPhone 15 Pro"}]})
    client = QueuedClient([[row("2001", title="iPhone 15 Pro 256G"),
                            row("2002", title="iPhone 15 Pro 512G")], [], []])
    source = pool(tmp_path, client, catalog=catalog)
    source.refresh()
    result = source.matches({"model": "iPhone 15 Pro", "options": {"capacity": ["128G", "256G"]}})
    assert [candidate["id"] for candidate in result["candidates"]] == ["2001"]
    assert result["candidates"][0]["matched_fields"].get("capacity") is True


def test_matches_requires_refresh_before_query(tmp_path):
    source = pool(tmp_path, QueuedClient([]), catalog=Catalog({}))
    with pytest.raises(IntegrationUnavailable):
        source.matches({"model": "iPhone 15 Pro"})
