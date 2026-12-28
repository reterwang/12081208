"""Offline acceptance from a synthetic on-sale export to the outgoing group action."""

import json
import sqlite3
from contextlib import closing
from threading import Barrier, Event
from unittest.mock import Mock

import pytest

from middle_platform.alliance_onsale import AllianceOnsalePool
from middle_platform.alliance_recall import (LIVE_CHECK_MAX_AGE_SECONDS, REPLY_KIND, TRACE_KIND,
                                             VERIFY_REPLY_TEXT, AllianceDemandRecall)
from middle_platform.alliance_shortlink import AllianceShortlinkClient
from middle_platform.alliance_weiling import _receipt
from middle_platform.contracts import IntegrationUnavailable, filter_branches, validate_filters
from middle_platform.doris_supply import (EXTERNAL_VIEW, GROUP_TABLE, INTERNAL_INDEX, MEMBER_TABLE,
                                          OWN_UID_TABLE, STATE_TABLE, DorisSupplyBackend)
from middle_platform.wecom_group_outbound import WeComExecChannel
from tests.test_alliance_recall import QILIN_GROUP_NAME, ROUTE, Harness, completion
from tests.test_group_posting_compliance import forbid_network


class SyntheticDoris:
    def __init__(self, database):
        self.database = database
        database.row_factory = sqlite3.Row
        fields = ("commodity_id TEXT, seller_uid TEXT, commodity_title TEXT, commodity_text TEXT, "
                  "commodity_price INT, state INT, create_time TEXT")
        database.executescript(f"""
            CREATE TABLE {EXTERNAL_VIEW} ({fields}, commodity_state INT);
            CREATE TABLE {INTERNAL_INDEX} ({fields}, terminal_source INT);
            CREATE TABLE {STATE_TABLE} (commodity_id TEXT, is_latest_by_commodity INT, commodity_state INT);
            CREATE TABLE {OWN_UID_TABLE} (uid TEXT);
            CREATE TABLE {GROUP_TABLE} (group_id TEXT, group_name TEXT, state INT, corp_id TEXT, chat_id TEXT);
            CREATE TABLE {MEMBER_TABLE} (uid TEXT, group_id TEXT, active_group_id TEXT, state INT, active_flag INT,
                                         joined_time TEXT, left_time TEXT, join_type INT);
            INSERT INTO {OWN_UID_TABLE} VALUES ('88');
            INSERT INTO {MEMBER_TABLE} VALUES ('77','eligible','eligible',1,1,'2026-01-01',NULL,1),
                                              ('88','eligible','eligible',1,1,'2026-01-01',NULL,1),
                                              ('99','other','other',1,1,'2026-01-01',NULL,1);
        """)
        database.execute(f"INSERT INTO {GROUP_TABLE} VALUES ('eligible',?,1,'corp','chat-1'), "
                         "('other','其他贸易群',1,'corp','chat-2')",
                         (QILIN_GROUP_NAME,))

    def query(self, sql, params=()):
        return [dict(record) for record in self.database.execute(sql.replace("%s", "?"), params)]

    def external(self, identifier, title, price=280000, seller="77", text="", created="2026-01-01 12:00:00"):
        self.database.execute(f"INSERT INTO {EXTERNAL_VIEW} VALUES (?,?,?,?,?,1,?,1)",
                              (identifier, seller, title, text, price, created))

    def internal(self, identifier, title, price=290000):
        self.database.execute(f"INSERT INTO {INTERNAL_INDEX} VALUES (?,'88',?,'',?,1,'2026-01-01 12:00:00',2)",
                              (identifier, title, price))
        self.database.execute(f"INSERT INTO {STATE_TABLE} VALUES (?,0,0), (?,1,1)", (identifier, identifier))


class RecallFlow(Harness):
    def __init__(self, tmp_path, doris):
        self.answers = []
        super().__init__(tmp_path, recommendation=self.answers)
        self.doris = doris
        self.pool = self.recall.pool = AllianceOnsalePool(tmp_path / "pool.sqlite3", doris, self.clock)
        shortlink = AllianceShortlinkClient({"base_url": "https://offline.invalid", "cookie": "fixture",
                                             "timeout_seconds": 3})
        self.post = shortlink._post = Mock(side_effect=[{"collectionId": "812"}, {"link": self.link}])
        self.service.backend = DorisSupplyBackend(doris, None, self.clock, shortlink=shortlink)
        self.actions = self.recall.outbound.channel.calls

    def check(self, text="我要苹果17 256G", filters=None, selected=(0,)):
        assert self.pool.refresh()["available"]
        event = self.source_event(text=text)
        demand = self.demand(event["event_id"], filters=filters or {"brand": "苹果", "model": "17", "capacity": "256G"})
        if isinstance(selected, Exception):
            self.recall.endpoint.request = Mock(side_effect=selected)
        else:
            self.answers.append(completion(json.dumps({"selected": selected})))
        return self.recall.check(demand, ROUTE)

    def assert_collection(self, record, identifiers):
        assert self.recall.send_due() == 1
        assert self.recall.send_due() == 0
        calls = self.post.call_args_list
        assert len(calls) >= 2 and [call.args[0] for call in calls].count("/collection/save") == 1
        path, payload = calls[0].args
        assert path == "/collection/save" and payload["groupId"] == "eligible"
        assert payload["selection"]["itemIds"] == identifiers
        assert all(call.args == ("/collection/link", {"collectionId": "812"}) for call in calls[1:])
        assert self.recall.record(record["demand_id"])["collection"]["item_ids"] == identifiers
        action, = self.actions
        assert action["quote"]["event_id"] == record["source_event_id"] and action["mention_member_ids"] == []
        assert action["text"] == record["text"] + self.link and f"找到 {len(identifiers)} 台" in action["text"]


@pytest.fixture
def flow(tmp_path):
    with closing(sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)) as database:
        yield RecallFlow(tmp_path, SyntheticDoris(database))


def test_one_buyer_three_routes_keep_selection_collection_and_quote_in_publication_group(flow):
    flow.doris.database.executescript(f"""
        UPDATE {GROUP_TABLE} SET group_name='联盟乙贸易群' WHERE group_id='other';
        INSERT INTO {GROUP_TABLE} VALUES ('third','联盟丙贸易群',1,'corp','chat-3');
        INSERT INTO {MEMBER_TABLE} VALUES ('100','third','third',1,1,'2026-01-01',NULL,1);
    """)
    flow.recall.max_candidates = 1
    groups = [("eligible", QILIN_GROUP_NAME, "77"), ("other", "联盟乙贸易群", "99"),
              ("third", "联盟丙贸易群", "100")]
    routes = flow.service.group_whitelist.snapshot.return_value["routes"] = []
    for index, (identifier, name, seller) in enumerate(groups):
        routes.append({"route": {**ROUTE, "group_id": f"R:chat-{index}"}, "name": name, "active": True})
        flow.doris.external(str(101 + index), "苹果17 256G", price=200000 + index * 10000, seller=seller)
    assert flow.pool.refresh()["available"]
    for index, (identifier, name, seller) in enumerate(groups):
        route = routes[index]["route"]
        event = flow.source_event(text="求苹果17 256G", route=route)
        demand = flow.demand(event["event_id"], filters={"model": "iPhone 17"}, demand_id=f"demand-{index}",
                             extra={"group_id": route["group_id"]})
        flow.answers.append(completion('{"selected":[0]}'))
        record = flow.recall.check(demand, route)
        assert record["trade_group"]["group_id"] == identifier
        assert [item["id"] for item in record["candidates"]] == [str(101 + index)]
        flow.post.side_effect = [{"collectionId": str(800 + index)}, {"link": f"#小程序://侠客汇/L{index}"}]
        assert flow.recall.send_due() == 1
        path, payload = flow.post.call_args_list[-2].args
        assert path == "/collection/save" and payload["groupId"] == identifier
        assert payload["selection"]["itemIds"] == [str(101 + index)]
        action = flow.actions[-1]
        assert action["route"] == route and action["quote"]["event_id"] == event["event_id"]
        assert action["text"].endswith(f"/L{index}")
    assert len(flow.actions) == 3 and not flow.recall.send_due()


@pytest.mark.parametrize("conflict", ["unknown", "duplicate_chat_name", "duplicate_trade_name", "duplicate_id",
                                      "duplicate_binding", "unbound"])
def test_unverified_route_never_borrows_first_groups_inventory(flow, conflict):
    routes = flow.service.group_whitelist.snapshot.return_value["routes"]
    if conflict == "unknown":
        routes[0]["name"] = "麒麟"
    elif conflict == "duplicate_chat_name":
        routes.append({**routes[0], "route": {**ROUTE, "group_id": "R:duplicate"}})
    elif conflict == "duplicate_trade_name":
        flow.doris.database.execute(f"UPDATE {GROUP_TABLE} SET group_name=?", (QILIN_GROUP_NAME,))
    elif conflict == "duplicate_id":
        flow.doris.database.execute(f"INSERT INTO {GROUP_TABLE} VALUES ('eligible','另一个群',1,'corp',NULL)")
    elif conflict == "duplicate_binding":
        flow.doris.database.execute(f"UPDATE {GROUP_TABLE} SET chat_id='chat-1'")
    else:
        flow.doris.database.execute(f"UPDATE {GROUP_TABLE} SET chat_id=NULL WHERE group_id='eligible'")
    flow.doris.external("101", "苹果17 256G")
    record = flow.check()
    assert record["state"] == "unavailable" and not record["trade_group"]
    assert "无法核实本群货盘" in record["text"]
    assert not record["candidates"] and not flow.model_calls
    flow.recall.send_due()
    flow.post.assert_not_called()


def test_mapped_catalog_scopes_products_and_collection_but_quotes_original_chat(flow):
    flow.service.group_whitelist.snapshot.return_value["routes"][0].update(name="222测试群", catalog_group_id="other")
    flow.doris.external("101", "苹果17 256G", seller="77", price=100000)
    flow.doris.external("102", "苹果17 256G", seller="99")
    record = flow.check()
    assert [item["id"] for item in record["candidates"]] == ["102"]
    assert flow.recall.send_due() == 1
    path, payload = flow.post.call_args_list[0].args
    assert path == "/collection/save" and payload["groupId"] == "other"
    assert payload["selection"]["itemIds"] == ["102"]
    action, = flow.actions
    assert action["route"] == ROUTE and action["quote"]["event_id"] == record["source_event_id"]
    assert action["text"].endswith(flow.link)


@pytest.mark.parametrize("change", [{"name": "其他贸易群"}, {"catalog_group_id": "other"}])
def test_route_remapped_before_dispatch_cannot_send_previous_recommendation(flow, change):
    flow.doris.external("101", "苹果17 256G")
    assert flow.check()["state"] == "matched"
    flow.service.group_whitelist.snapshot.return_value["routes"][0].update(change)
    flow.recall.send_due()
    assert not flow.actions
    flow.post.assert_not_called()


def test_per_model_filters_preserve_common_and_specific_requirements():
    first = {"brand": "苹果", "model": "iPhone 13", "capacity": "128GB", "color": "黑色"}
    second = {"brand": "小米", "model": "小米 14", "options": {"capacity": ["256G", "512G"]}}
    shared = {"battery_min": 85, "options": {"condition": ["小花", "靓机"]}}
    filters = {**shared, "model_options": [first, second]}
    assert filter_branches(filters) == [
        {**shared, **first, "capacity": "128G"},
        {**shared, **second, "options": {**shared["options"], **second["options"]}},
    ]
    for extra in ({"capacity": "128G"}, {"color": "白色"}, {"options": {"color": ["红色"]}}):
        with pytest.raises(ValueError):
            validate_filters({**filters, **extra})
    for changes in ({"battery_max": 80}, {"model_options": [first, second]}, {"unsupported": True},
                    {"brand": "Apple", "model": "iPhone 13", "capacity": "256G"}):
        with pytest.raises(ValueError):
            validate_filters({**filters, "model_options": [first, {**second, **changes}]})


def apple_models():
    return {"capacity": "256G", "model_options": [{"brand": "苹果", "model": f"iPhone {generation}"}
                                                 for generation in (13, 14, 15)]}


def test_three_models_rank_in_parallel_with_one_45_item_collection(flow):
    expected = []
    for generation in (13, 14, 15):
        for index in range(24):
            flow.doris.external(f"{generation}{index:02d}", f"苹果{generation} 256G", price=generation * 10000 + index,
                                text=f"苹果{generation} 框有轻微使用痕迹")
        expected.extend(f"{generation}{index:02d}" for index in reversed(range(15)))
    flow.doris.external("998", "苹果14 128G", price=1000)
    flow.doris.external("999", "苹果15 Pro 256G", price=1000)
    ready = Barrier(3)
    request = "给我找苹果 13、14、15，内存256的机器，成色好一点"

    def rank(method, path, body):
        data = json.loads(body["messages"][-1]["content"])
        assert body["model"] == "deepseek-flash" and body["thinking"] == {"type": "disabled"}
        assert data["request_text"] == "@侠客联盟-AI小助手 " + request
        assert data["filters"]["capacity"] == "256G" and "model_options" not in data["filters"]
        assert len(data["candidates"]) == 20
        assert {candidate["specs"]["model"] for candidate in data["candidates"]} == {data["filters"]["model"]}
        assert all(candidate["description"].split()[0] == candidate["title"].split()[0] for candidate in data["candidates"])
        ready.wait(timeout=8)
        return completion(json.dumps({"selected": list(reversed(range(15)))}))

    flow.recall.endpoint.request = Mock(side_effect=rank)
    record = flow.check(request, apple_models())
    assert len(record["candidates"]) == 60
    assert [item["id"] for item in record["recommendation"]["selected"]] == expected
    assert record["text"].count("15 台") == 3 and "找到 45 台" in record["text"]
    assert flow.recall.check(flow.store.get("demand", record["demand_id"]), ROUTE) == record
    assert flow.recall.endpoint.request.call_count == 3
    flow.assert_collection(record, expected)


def test_ranker_gets_condition_evidence_without_repeating_title_or_persisting_descriptions(flow, caplog):
    caplog.set_level("INFO", logger="middle_platform.alliance_recall.recommendation")
    detail = "机况说明" * 65 + "屏幕外碎，边框变形"
    title = "苹果17 256G 靓机"
    flow.doris.external("101", title, price=180000, text=detail)
    flow.doris.external("102", title, price=190000, text=title)
    flow.doris.external("103", title, price=200000, text="")
    flow.doris.external("104", "苹果17 Pro 256G", text="不要混入其他机型")
    record = flow.check("找苹果17 256G，成色好一点，零售用", selected=[1])
    request, = flow.model_calls
    system, user = request["messages"]
    data = json.loads(user["content"])
    assert "成色好一点，零售用" in data["request_text"] and "condition" not in data["filters"]
    assert "成色仅影响排序" in system["content"] and "无需凑满" in system["content"]
    damaged, duplicate, empty = data["candidates"]
    assert damaged["description"] == detail and damaged["price"] == 1800
    assert duplicate["title"] == title and "description" not in duplicate and "description" not in empty
    assert "不要混入其他机型" not in user["content"]
    for private in ("屏幕外碎", "零售用"):
        assert private not in caplog.text and private not in json.dumps(record, ensure_ascii=False)
    flow.assert_collection(record, ["102"])


@pytest.mark.parametrize("budget,allowed,echo", [
    ({"price_max": 4000}, ["101", "102", "103"], "4000元以内"),
    ({"price_min": 4000.01, "price_max": 4200}, ["104", "105"], "4000.01～4200元"),
    ({"price_min": 3800, "price_max": 4200, "price_prefer": 4000}, ["103", "104", "102", "105"],
     "4000元左右（3800～4200元）"),
])
def test_only_verified_unit_price_range_reaches_model_and_collection(flow, budget, allowed, echo):
    for index, price in enumerate([379999, 380000, 400000, 400001, 420000, 420001]):
        flow.doris.external(str(index + 101), "苹果16 Pro 256G", price=price)
    record = flow.check(filters={"brand": "苹果", "model": "16 Pro", "capacity": "256G", **budget},
                        selected=list(range(len(allowed))))
    assert [candidate["id"] for candidate in record["candidates"]] == allowed
    prompt = json.loads(flow.model_calls[0]["messages"][1]["content"])
    assert [item["price"] for item in prompt["candidates"]] == [item["price"] for item in record["candidates"]]
    assert echo in record["text"]
    flow.assert_collection(record, allowed)


def test_target_price_sorts_before_sql_limit_even_when_model_is_down(flow):
    for index in range(25):
        flow.doris.external(str(index + 101), "苹果17 256G", price=380000 + index)
    flow.doris.external("801", "苹果17 256G", price=400000)
    flow.doris.external("802", "苹果17 256G", price=400001)
    filters = {"brand": "苹果", "model": "17", "price_min": 3800, "price_max": 4200, "price_prefer": 4000}
    record = flow.check(filters=filters, selected=IntegrationUnavailable("offline"))
    assert len(record["candidates"]) == 20
    flow.assert_collection(record, ["801", "802"] + [str(125 - index) for index in range(13)])


def test_per_model_fallback_does_not_exclude_more_expensive_models(flow):
    for index in range(25):
        flow.doris.external(str(100 + index), "苹果13 256G", price=100000 + index)
    flow.doris.external("200", "苹果14 256G")
    flow.doris.internal("300", "苹果15 256G")
    record = flow.check(filters=apple_models(), selected=IntegrationUnavailable("offline"))
    assert "找到 17 台" in record["text"] and record["text"].count("：1 台") == 2
    flow.assert_collection(record, [str(100 + index) for index in range(15)] + ["200", "300"])


def test_cross_brand_conditions_and_actual_counts_do_not_mix_or_claim_unverified_stock(flow):
    filters = {"model_options": [
        {"brand": "苹果", "model": "iPhone 13", "capacity": "128G", "color": "黑色"},
        {"brand": "小米", "model": "小米 14", "capacity": "256G", "color": "白色"},
        {"brand": "苹果", "model": "iPhone 15", "capacity": "512G"},
        {"brand": "苹果", "model": "iPhone 16", "capacity": "256G"},
    ]}
    for index, title in enumerate(("苹果13 256G 白色", "小米14 128G 黑色", "小米14 256G 白色", "苹果13 128G 黑色",
                                   "苹果15 128G", "苹果16")):
        flow.doris.external(str(200 + index), title)
    flow.recall.endpoint.request = Mock(return_value=completion('{"selected":[0]}'))
    record = flow.check(filters=filters)
    assert flow.recall.endpoint.request.call_count == 2
    text = record["text"]
    assert "13 128G 黑色：1 台" in text and "小米 14 256G 白色：1 台" in text
    assert "小米 小米" not in text and "15 512G：暂时无货" in text and "16 256G：待核实" in text
    flow.assert_collection(record, ["203", "202"])


def test_per_model_decline_is_distinct_from_no_stock_and_malformed_ranking(flow):
    flow.doris.external("401", "苹果13 256G")
    flow.doris.external("402", "苹果14 256G")

    def rank(method, path, body):
        model = json.loads(body["messages"][-1]["content"])["filters"]["model"]
        return completion('{"selected":[]}' if model == "iPhone 13" else '{"selected":[1]}')

    flow.recall.endpoint.request = rank
    record = flow.check(filters=apple_models())
    assert "13 256G：暂无合适推荐" in record["text"] and "15 256G：暂时无货" in record["text"]
    assert "14 256G：1 台" in record["text"]
    flow.assert_collection(record, ["402"])


def test_tablet_family_recall_and_dispatch_share_scope_and_original_group(flow):
    flow.doris.external("701", "iPad mini6 64G", price=135000)
    flow.doris.external("702", "iPad mini 7 256G", price=200000)
    flow.doris.external("703", "iPad Air 6 64G", price=110000)
    flow.doris.external("704", "iPad mini 7 64G", price=110000, seller="99")
    flow.doris.external("705", "iPhone 13 mini 64G", price=110000)
    flow.doris.external("706", "iPad mini 5 64G", price=230000)
    filters = {"brand": "苹果", "category": "tablet", "model": "iPad mini", "price_max": 2100}
    record = flow.check("找一下 ipad mini 的机器，2100以内", filters, selected=(1, 0))
    assert record["state"] == "matched" and record["filters"] == filters
    assert [item["id"] for item in record["candidates"]] == ["701", "702"]
    assert "mini6" in record["text"] and "mini7" in record["text"]
    assert len(flow.model_calls) == 1
    flow.assert_collection(record, ["702", "701"])


@pytest.mark.parametrize("title,state,detail", [
    ("苹果13 512G", "empty", "暂时无货"),
    ("苹果13", "partial", "待核实"),
    ("苹果13 256G", "declined", "暂无合适推荐"),
])
def test_multi_model_no_selection_replies_once_without_a_collection(flow, title, state, detail):
    flow.doris.external("501", title)
    reply = {"empty": "本群这一批还没找到符合条件的。", "partial": "部分信息不全，暂时无法确认是否符合。",
             "declined": "这批没挑到合适的推荐。"}[state]
    if state == "declined":
        flow.answers.append(completion('{"selected":[]}'))
    flow.answers.append(completion(json.dumps({"reply": reply})))
    record = flow.check(filters=apple_models(), selected=[])
    assert record["state"] == state and len(flow.model_calls) == 1 + int(state == "declined")
    assert record["feedback"]["source"] == "model" and record["text"].endswith(reply)
    assert flow.recall.send_due() == 1 and flow.recall.send_due() == 0
    action, = flow.actions
    assert f"苹果 13 256G：{detail}" in action["text"]
    assert "苹果 14 256G：暂时无货" in action["text"] and "苹果 15 256G：暂时无货" in action["text"]
    assert "#小程序" not in action["text"]
    flow.post.assert_not_called()


def test_multi_model_without_mention_skips_ranking_and_reply(flow):
    flow.doris.external("601", "苹果13 256G")
    flow.doris.external("602", "苹果14 256G")
    assert flow.pool.refresh()["available"]
    event = flow.source_event(text="求购苹果13、14、15，都是256G", at_assistant=False)
    demand = flow.demand(event["event_id"], filters=apple_models())
    record = flow.recall.check(demand, ROUTE)
    assert len(record["candidates"]) == 2 and not record["recommendation"] and not flow.model_calls
    assert not record["text"] and flow.recall.send_due() == 0 and not flow.actions
    flow.post.assert_not_called()


def test_multi_model_dispatch_requires_verified_per_model_counts(flow):
    flow.doris.external("701", "苹果13 256G")
    record = flow.check(filters=apple_models())
    models = record["recommendation"].pop("models")
    with pytest.raises(IntegrationUnavailable):
        flow.recall._selected_items(record)
    record["recommendation"]["models"] = list(reversed(models))
    with pytest.raises(IntegrationUnavailable):
        flow.recall._selected_items(record)


def test_multi_model_dispatch_rejects_overflow_even_when_below_combined_cap(flow):
    for index in range(16):
        flow.doris.external(str(100 + index), "苹果13 256G")
    flow.doris.external("200", "苹果14 256G")
    record = flow.check(filters=apple_models(), selected=IntegrationUnavailable("offline"))
    record["recommendation"]["selected"] = record["candidates"][:16]
    with pytest.raises(IntegrationUnavailable):
        flow.recall._selected_items(record)


def test_apple_17_only_exposes_matching_phones_and_creates_one_ordered_collection(flow):
    for index, title in enumerate(("苹果14 256G 价格1700", "iPhone 13 256G iOS 17", "苹果 系统17 256G",
                                   "小米17 256G", "苹果17 Pro 256G", "苹果17PM 256G", "iPhone 17 Air 256G",
                                   "苹果17e 256G", "苹果17 512G", "苹果17 手机壳 256G", "iPad 17 256G")):
        flow.doris.external(str(index), title, price=170000)
    flow.doris.external("101", "苹果17 256G", seller="99")
    flow.doris.external("102", "iPhone 17 256GB 白色")
    flow.doris.internal("103", "苹果17 256G 蓝色")
    flow.doris.external("104", "苹果17 256G 黑色", price=300000)
    record = flow.check(selected=[1, 0])
    assert [item["id"] for item in record["candidates"]] == ["102", "103", "104"]
    request, = flow.model_calls
    candidates = json.loads(request["messages"][-1]["content"])["candidates"]
    assert [item["title"] for item in candidates] == ["iPhone 17 256GB 白色", "苹果17 256G 蓝色", "苹果17 256G 黑色"]
    assert all(not {"seller_uid", "id", "listing_digest"}.intersection(item) for item in candidates)
    flow.assert_collection(record, ["103", "102"])


def test_apple_numeric_price_system_version_and_quantity_are_not_phone_models(flow):
    for index, title in enumerate(("苹果 17.3系统 256G", "苹果17系统 256G", "苹果17元 256G", "苹果 17台 256G")):
        flow.doris.external(str(index), title, price=170000)
    flow.doris.internal("105", "苹果17 256G")
    record = flow.check()
    flow.assert_collection(record, ["105"])
    assert [item["id"] for item in record["candidates"]] == ["105"]


def test_iphone_17_recommendation_outage_never_promotes_cheaper_numeric_false_positives(flow):
    for identifier, title, detail in (
        ("111", "苹果 iPhone 13 mini 256G", "屏幕码370170"),
        ("112", "苹果 iPhone 14 256G", "报价1700"),
        ("113", "苹果 iPad mini7 256G", "系统17.3"),
        ("114", "iPhone 14 256G", "充电178次"),
        ("115", "小米17 256G", ""),
        ("116", "苹果17 Pro 256G", ""),
    ):
        flow.doris.external(identifier, title, price=170000, text=detail)
    flow.doris.external("117", "苹果17 256G")
    flow.doris.internal("118", "iPhone 17 256GB")
    record = flow.check(filters={"brand": "苹果", "model": "iPhone 17", "capacity": "256G"},
                        selected=IntegrationUnavailable("offline"))
    assert record["recommendation"]["status"] == "unavailable"
    assert [item["id"] for item in record["candidates"]] == ["117", "118"]
    flow.assert_collection(record, ["117", "118"])


@pytest.mark.parametrize("response, status", [
    ([0], "recommended"), ([0, 0], "invalid_response"), ([1], "invalid_response"),
    (IntegrationUnavailable("offline"), "unavailable"),
])
def test_15_pro_color_and_capacity_remain_mandatory_even_on_model_failure(flow, response, status):
    for index, title in enumerate(("iPhone 15 Pro 512G 黑色", "苹果15 Pro 256G 白色", "iPhone 15 Pro 256G",
                                   "苹果15 Pro 黑色", "苹果15 Pro 256G 黑色 白色", "iPhone 15 Pro Max 256G 黑色")):
        flow.doris.external(str(index), title)
    flow.doris.internal("201", "iPhone 15 Pro 256G 黑色")
    if status == "invalid_response":
        flow.answers.append(completion(json.dumps({"selected": response})))
    record = flow.check("求购苹果15 Pro 256G 黑色", {"brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "黑色"},
                        selected=response)
    assert [item["id"] for item in record["candidates"]] == ["201"]
    assert record["recommendation"]["status"] == status
    flow.assert_collection(record, ["201"])


@pytest.mark.parametrize("title, state, reply", [("苹果17 256G", "declined", "没有合适的推荐"),
                                                 ("苹果17 512G", "empty", "暂时没找到符合的"),
                                                 ("苹果17", "partial", "暂时无法核实有没有完全符合的")])
def test_declined_no_stock_and_missing_evidence_are_distinct_without_links(flow, title, state, reply):
    flow.doris.external("301", title)
    if state == "empty":
        flow.recall.live_transport = True
    record = flow.check(selected=[])
    assert record["state"] == state
    ranking = [call for call in flow.model_calls if "purchase_intake" not in call["messages"][1]["content"]]
    assert len(ranking) == int(state == "declined")
    if state == "empty":
        assert "512G" in record["text"] and record["feedback"]["field"] == "capacity"
    assert flow.recall.send_due() == 1 and flow.recall.send_due() == 0
    action, = flow.actions
    assert reply in action["text"] and "#小程序" not in action["text"]
    flow.post.assert_not_called()


def test_partial_price_suggestion_keeps_only_verified_evidence_without_link(flow):
    flow.doris.external("301", "苹果16 Pro 256G 白色", price=288800, text="前后彩斑，无法连接电脑")
    flow.doris.external("302", "苹果16 Pro 256G 白色", price=435000)
    flow.doris.external("303", "苹果16 Pro 256G", price=180000)
    flow.doris.external("304", "苹果16 Pro 256G 黑色", price=230000)
    flow.doris.external("305", "苹果16 Pro 256G 白色", price=210000, seller="99")
    flow.recall.live_transport = True
    filters = {"model": "16 Pro", "brand": "苹果", "capacity": "256G", "color": "白色", "price_max": 2000}
    flow.answers.append(completion('{"reply":"预算能到4350元吗？"}'))
    record = flow.check("找苹果16 Pro 256G 白色 2000以内", filters)
    assert record["state"] == "partial" and record["stats"]["missing_evidence"]
    assert record["feedback"]["field"] == "price_max" and record["filters"] == filters
    assert not record["candidates"] and not record["recommendation"]
    assert flow.recall.send_due() == 1 and flow.recall.send_due() == 0
    action, = flow.actions
    assert "4350元" in action["text"] and "暂时无法核实" in action["text"]
    assert "重新 @小助手" in action["text"] and "无货" not in action["text"]
    flow.post.assert_not_called()


def test_declined_grade_suggestion_never_adds_a_pick(flow):
    flow.doris.external("301", "苹果17 256G 小花")
    flow.recall.live_transport = True
    flow.answers.extend([completion('{"selected":[]}'), completion('{"reply":"小花的能考虑吗？"}')])
    record = flow.check("找苹果17 256G 靓机", {"model": "17", "brand": "苹果", "capacity": "256G", "condition": "靓机"})
    assert record["state"] == "declined" and not record["recommendation"]["selected"]
    assert record["feedback"]["field"] == "condition" and "小花" in record["text"]
    assert flow.recall.send_due() == 1
    flow.post.assert_not_called()


@pytest.mark.parametrize("change,remaining", [
    (f"UPDATE {STATE_TABLE} SET commodity_state=0 WHERE is_latest_by_commodity=1", "401"),
    (f"DELETE FROM {STATE_TABLE} WHERE is_latest_by_commodity=1", "401"),
    (f"UPDATE {INTERNAL_INDEX} SET commodity_price=commodity_price+1", "401"),
    (f"UPDATE {INTERNAL_INDEX} SET commodity_title='小米17 128G'", "401"),
    (f"UPDATE {INTERNAL_INDEX} SET commodity_text='实际容量128G'", "401"),
    (f"UPDATE {EXTERNAL_VIEW} SET commodity_title='苹果17 Pro 256G'", "402"),
    (f"UPDATE {EXTERNAL_VIEW} SET commodity_text='实际容量512G'", "402"),
    (f"UPDATE {EXTERNAL_VIEW} SET seller_uid='88'", "402"),
    (f"UPDATE {MEMBER_TABLE} SET active_flag=0 WHERE uid='88'", "401"),
    (f"UPDATE {MEMBER_TABLE} SET left_time='2026-01-02' WHERE uid='88'", "401"),
    (f"INSERT INTO {MEMBER_TABLE} VALUES ('88','eligible',NULL,1,0,'2026-01-03','2026-01-04',1)", "401"),
    (f"INSERT INTO {MEMBER_TABLE} VALUES ('88','eligible',NULL,1,0,'2026-01-01','2026-01-04',1)", "401"),
    (f"UPDATE {EXTERNAL_VIEW} SET create_time='2026-01-01 12:05:00'", "402"),
    (f"DELETE FROM {EXTERNAL_VIEW}", "402"),
    (f"INSERT INTO {EXTERNAL_VIEW} SELECT commodity_id,seller_uid,commodity_title,commodity_text,commodity_price,1,create_time,1 "
     f"FROM {INTERNAL_INDEX}", "401"),
])
def test_live_failure_removes_only_the_changed_listing(flow, change, remaining):
    flow.doris.external("401", "苹果17 256G")
    flow.doris.internal("402", "iPhone 17 256GB")
    record = flow.check(selected=[0, 1])
    flow.doris.database.execute(change)
    assert flow.recall.send_due() == 1 and not flow.recall.send_due()
    refreshed = flow.recall.record(record["demand_id"])
    assert [item["id"] for item in refreshed["recommendation"]["selected"]] == [remaining]
    assert refreshed["collection"]["item_ids"] == [remaining]
    assert flow.post.call_args_list[0].args[1]["selection"]["itemIds"] == [remaining]
    action, = flow.actions
    assert action["text"] == refreshed["text"] + flow.link
    assert "1 台" in action["text"] and ("¥2800" if remaining == "401" else "¥2900") in action["text"]
    assert "～" not in action["text"]
    trace, = flow.store.list(TRACE_KIND)
    assert trace["stats"]["selected"] == 1 and set(trace["rejected_listings"]) == {"401", "402"} - {remaining}


def test_live_membership_change_removes_only_the_listing_with_changed_group(flow):
    flow.doris.external("451", "苹果17 256G")
    flow.doris.internal("452", "iPhone 17 256GB")
    record = flow.check(selected=[0, 1])
    flow.doris.database.execute(f"UPDATE {MEMBER_TABLE} SET group_id='other', active_group_id='other' WHERE uid='77'")
    assert flow.recall.send_due() == 1 and not flow.recall.send_due()
    refreshed = flow.recall.record(record["demand_id"])
    assert [item["id"] for item in refreshed["recommendation"]["selected"]] == ["452"]
    assert refreshed["collection"]["item_ids"] == ["452"]
    assert flow.actions[0]["text"] == refreshed["text"] + flow.link


@pytest.mark.parametrize("change", [
    f"UPDATE {GROUP_TABLE} SET group_name='其他贸易群' WHERE group_id='eligible'",
    f"UPDATE {GROUP_TABLE} SET chat_id='changed' WHERE group_id='eligible'",
    f"UPDATE {MEMBER_TABLE} SET active_flag=0",
])
def test_no_verified_listing_stops_without_link_or_retries(flow, change):
    flow.doris.external("401", "苹果17 256G")
    flow.doris.internal("402", "iPhone 17 256GB")
    record = flow.check(selected=[0, 1])
    assert [item["id"] for item in record["recommendation"]["selected"]] == ["401", "402"]
    flow.doris.database.execute(change)
    flow.recall.send_due()
    reply = flow.store.get(REPLY_KIND, record["demand_id"])
    assert reply["status"] == "blocked" and reply["reason"] == "product_link_unavailable"
    assert not reply["retryable"]
    flow.clock.advance(180)
    assert not flow.recall.send_due()
    assert not flow.actions
    flow.post.assert_not_called()


@pytest.mark.parametrize("delisted", [False, True])
def test_collection_count_mismatch_requires_identifiable_failed_listing(flow, delisted):
    flow.doris.external("418", "苹果17 256G")
    flow.doris.external("419", "苹果17 256G")
    record = flow.check(selected=[0, 1])

    def save_or_issue(path, body):
        if path == "/collection/link":
            assert body == {"collectionId": "813"}
            return {"link": flow.link}
        if len(body["selection"]["itemIds"]) == 2:
            if delisted:
                flow.doris.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_state=0 WHERE commodity_id='418'")
            return {"collectionId": "812", "selectedItemCount": 1}
        return {"collectionId": "813", "selectedItemCount": 1}

    flow.post.side_effect = save_or_issue
    assert flow.recall.send_due() == 1 and not flow.recall.send_due()
    current = flow.recall.record(record["demand_id"])
    if delisted:
        assert flow.post.call_count == 3 and len(flow.actions) == 1
        assert current["collection"]["item_ids"] == ["419"] and current["collection"]["collection_id"] == "813"
    else:
        assert flow.post.call_count == 1 and not flow.actions and not current.get("collection")


def test_changed_selection_never_reuses_a_cached_link_or_key(flow):
    for identifier in ["420", "421", "422"]:
        flow.doris.external(identifier, "苹果17 256G")
    record = flow.check(selected=[2, 1, 0])
    channel = flow.recall.outbound.channel
    roster = channel.roster
    channel.roster = lambda route: {"route": route, "members": []}
    assert flow.recall.send_due() == 1 and not flow.actions
    channel.roster = roster
    flow.clock.advance(30)
    flow.doris.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_price=1 WHERE commodity_id='421'")
    flow.post.side_effect = [{"collectionId": "813"}, {"link": "#小程序://侠客汇/NEW"}]
    assert flow.recall.send_due() == 1 and not flow.recall.send_due()
    first, second = [call.args[1] for call in flow.post.call_args_list if call.args[0] == "/collection/save"]
    assert first["requestKey"] != second["requestKey"]
    assert second["selection"]["itemIds"] == ["422", "420"]
    assert flow.recall.record(record["demand_id"])["collection"]["collection_id"] == "813"
    action, = flow.actions
    assert action["text"].endswith("/NEW") and "2 台" in action["text"]


def test_late_change_after_link_creation_rebuilds_before_single_quote(flow):
    flow.doris.external("430", "苹果17 256G")
    flow.doris.internal("431", "苹果17 256G")
    record = flow.check(selected=[0, 1])
    flow.post.side_effect = [{"collectionId": "812"}, {"link": flow.link},
                             {"collectionId": "813"}, {"link": "#小程序://侠客汇/NEW"}]
    transport = Mock(return_value={"code": 200})

    def check_client(route):
        if flow.post.call_count == 2:
            flow.clock.advance(LIVE_CHECK_MAX_AGE_SECONDS)
            flow.doris.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_price=1")
        return 7

    flow.recall.outbound.channel = WeComExecChannel(
        transport=transport, client_for=check_client, receipt_check=_receipt,
        roster_reader=lambda route: {"route": route, "members": [
            {"member_id": "buyer", "current": True, "verified": True}]},
        merchant_for=lambda route, member: "buyer")
    flow.recall = AllianceDemandRecall(flow.service, flow.pool, outbound=flow.recall.outbound)
    assert flow.recall.send_due() == 1 and not flow.recall.send_due()
    assert flow.recall.record(record["demand_id"])["collection"]["item_ids"] == ["431"]
    transport.assert_called_once()
    sent = transport.call_args.args[2]["text"]
    assert sent.endswith("/NEW") and "1 台" in sent and "¥2900" in sent and "¥2800" not in sent
    assert flow.store.get(REPLY_KIND, record["demand_id"])["attempts"] == 2


@pytest.mark.parametrize("changes", [2, 3])
def test_repeated_changes_at_dispatch_stop_at_three_reservations(flow, changes):
    for identifier in ["441", "442", "443", "444"]:
        flow.doris.external(identifier, "苹果17 256G")
    record = flow.check(selected=[0, 1, 2, 3])
    flow.post.side_effect = [{"collectionId": "811"}, {"link": flow.link},
                             {"collectionId": "812"}, {"link": flow.link},
                             {"collectionId": "813"}, {"link": "#小程序://侠客汇/LAST"}]
    transport = Mock(return_value={"code": 200})

    def check_client(route):
        attempt = flow.post.call_count // 2
        if attempt <= changes:
            flow.clock.advance(LIVE_CHECK_MAX_AGE_SECONDS)
            flow.doris.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_state=0 WHERE commodity_id=?",
                                        (str(440 + attempt),))
        return 7

    flow.recall.outbound.channel = WeComExecChannel(
        transport=transport, client_for=check_client, receipt_check=_receipt,
        roster_reader=lambda route: {"route": route, "members": [
            {"member_id": "buyer", "current": True, "verified": True}]},
        merchant_for=lambda route, member: "buyer")
    flow.recall = AllianceDemandRecall(flow.service, flow.pool, outbound=flow.recall.outbound)
    assert flow.recall.send_due() == 1
    reply = flow.store.get(REPLY_KIND, record["demand_id"])
    assert reply["attempts"] == 3 and flow.post.call_count == 6
    if changes == 2:
        transport.assert_called_once()
        assert transport.call_args.args[2]["text"].endswith("/LAST")
        assert flow.recall.record(record["demand_id"])["collection"]["item_ids"] == ["443", "444"]
    else:
        transport.assert_not_called()
        assert reply["retry_exhausted"] and not reply["retryable"]
    flow.clock.advance(300)
    assert not flow.recall.send_due() and len(flow.store.list(TRACE_KIND)) == 3


@pytest.mark.parametrize("age", [0, 300, 301, None])
def test_first_send_requires_live_publication_and_membership_and_times_each_step(flow, age):
    flow.doris.external("411", "苹果17 256G")
    flow.check()
    if age is None:
        with flow.pool._connect() as connection:
            connection.execute("DELETE FROM meta WHERE key='membership_observed_at'")
    else:
        flow.clock.advance(age)
    flow.doris.query = Mock(wraps=flow.doris.query)
    transport = Mock(return_value={"code": 200})
    flow.recall.outbound.channel = WeComExecChannel(
        transport=transport, client_for=lambda route: 7, receipt_check=_receipt,
        roster_reader=lambda route: {"route": route, "members": [
            {"member_id": "buyer", "current": True, "verified": True}]},
        merchant_for=lambda route, member: "buyer")
    flow.recall = AllianceDemandRecall(flow.service, flow.pool, outbound=flow.recall.outbound)
    assert flow.recall.send_due() == 1
    assert transport.call_count == 1
    queries = [call.args[0] for call in flow.doris.query.call_args_list]
    assert len(queries) == 3 and "UNION ALL" in queries[0]
    assert GROUP_TABLE in queries[1] and MEMBER_TABLE in queries[2]
    timings = flow.store.list(TRACE_KIND)[0]["timings"]
    assert {"product_sql_ms", "member_sql_ms", "collection_create_ms", "shortlink_ms", "quote_ms",
            "dispatch_check_ms"} <= timings.keys()
    assert "final_check_ms" not in timings


def test_long_extraction_does_not_renew_member_age(flow):
    flow.doris.external("412", "苹果17 256G")
    flow.doris.external("413", "无法确定机型")

    def slow_extract(rows):
        flow.clock.advance(301)
        return {}, 0

    flow.pool._extract_with_model = slow_extract
    flow.check()
    flow.doris.database.execute(f"UPDATE {MEMBER_TABLE} SET active_flag=0 WHERE uid='77'")
    assert flow.recall.send_due() == 1 and not flow.actions
    flow.post.assert_not_called()


def test_failed_link_retry_requires_live_membership_even_with_recent_mirror(flow):
    flow.doris.external("414", "苹果17 256G")
    flow.check()
    flow.post.side_effect = [{"collectionId": "812"}, IntegrationUnavailable("offline"), {"link": flow.link}]
    assert flow.recall.send_due() == 1 and not flow.actions
    flow.doris.database.execute(f"UPDATE {MEMBER_TABLE} SET active_flag=0 WHERE uid='77'")
    flow.clock.advance(3)
    assert flow.recall.send_due() == 1 and not flow.actions
    assert flow.post.call_count == 2


def test_link_retry_continues_saved_collection_without_creating_or_sending_twice(flow):
    flow.doris.external("501", "苹果17 256G")
    record = flow.check()
    flow.post.side_effect = [{"collectionId": "812", "selectedItemCount": 1}, IntegrationUnavailable("offline"),
                             {"link": flow.link}]
    assert flow.recall.send_due() == 1 and not flow.actions
    assert flow.recall.record(record["demand_id"])["collection"]["collection_id"] == "812"
    flow.clock.advance(30)
    flow.assert_collection(record, ["501"])
    assert flow.post.call_count == 3


def test_retry_after_mirror_refresh_retains_collection_for_same_request_and_items(flow):
    flow.doris.external("502", "苹果17 256G")
    record = flow.check()
    flow.post.side_effect = [{"collectionId": "812"}, IntegrationUnavailable("offline"), {"link": flow.link}]
    assert flow.recall.send_due() == 1 and not flow.actions
    flow.clock.advance(10)
    assert flow.pool.refresh()["observed_at"] != record["pool_observed_at"]
    flow.answers.append(completion('{"selected":[0]}'))
    refreshed = flow.recall.check(flow.store.get("demand", record["demand_id"]), ROUTE)
    assert refreshed["collection"]["collection_id"] == "812"
    flow.assert_collection(refreshed, ["502"])


@pytest.mark.parametrize("change", [
    f"UPDATE {MEMBER_TABLE} SET active_flag=0 WHERE uid='77'",
    f"UPDATE {EXTERNAL_VIEW} SET commodity_text='实际容量512G'",
])
def test_cached_link_cannot_bypass_live_recheck_after_preflight_recovers(flow, change):
    flow.doris.external("601", "苹果17 256G")
    record = flow.check()
    channel = flow.recall.outbound.channel
    roster = channel.roster
    channel.roster = lambda route: {"route": route, "members": []}
    assert flow.recall.send_due() == 1 and not flow.actions
    assert flow.recall.record(record["demand_id"])["collection"]["link"] == flow.link
    channel.roster = roster
    flow.doris.database.execute(change)
    flow.clock.advance(30)
    assert flow.recall.send_due() == 1 and not flow.actions
    assert flow.store.get(REPLY_KIND, record["demand_id"])["reason"] == "product_link_unavailable"
    assert flow.post.call_count == 2


@pytest.mark.parametrize("change", ["delisted", "paused", "superseded", "disabled"])
def test_change_after_link_before_first_quote_stops_both_commands(flow, change):
    flow.doris.external("602", "苹果17 256G")
    record = flow.check()
    transport = Mock(return_value={"code": 200})

    def check_client(route):
        assert flow.post.call_count == 2
        if change == "delisted":
            flow.clock.advance(LIVE_CHECK_MAX_AGE_SECONDS)
            flow.doris.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_state=0")
        elif change == "disabled":
            flow.gate["sending"] = False
        else:
            demand = flow.store.get("demand", record["demand_id"])
            if change == "superseded":
                demand["group_rule_source"] = flow.source_event(message_id="new")["event_id"]
            else:
                demand["human_paused"] = True
            flow.store.put("demand", record["demand_id"], demand)
        return 7

    flow.recall.outbound.channel = WeComExecChannel(
        transport=transport, client_for=check_client, receipt_check=_receipt,
        roster_reader=lambda route: {"route": route, "members": [
            {"member_id": "buyer", "current": True, "verified": True}]},
        merchant_for=lambda route, member: "buyer")
    flow.recall = AllianceDemandRecall(flow.service, flow.pool, outbound=flow.recall.outbound)
    assert flow.recall.send_due() == 1
    assert flow.recall.record(record["demand_id"])["collection"]["link"] == flow.link
    reply = flow.store.get(REPLY_KIND, record["demand_id"])
    assert reply["status"] == "blocked" and reply["steps"] == {"quote": "not_sent"}
    assert ("final_check_ms" in flow.store.list(TRACE_KIND)[0]["timings"]) == (change == "delisted")
    transport.assert_not_called()


def test_unknown_channel_receipt_never_resubmits_or_recreates_collection(flow):
    flow.doris.external("701", "苹果17 256G")
    flow.recall.outbound.channel.respond = lambda action: None
    record = flow.check()
    flow.assert_collection(record, ["701"])
    assert flow.store.get(REPLY_KIND, record["demand_id"])["status"] == "unknown"
    flow.clock.advance(120)
    assert flow.recall.send_due() == 0 and len(flow.actions) == 1 and flow.post.call_count == 2


@pytest.mark.parametrize("blocked_stage", ["recommend", "collection"])
def test_scheduled_orders_keep_their_own_collection_quote_and_mention(flow, blocked_stage):
    orders = {"slow": ("17", "801"), "fast": ("15 Pro", "802")}
    blocked, release, fast_done = Event(), Event(), Event()
    commands = []
    for buyer, (model, item) in orders.items():
        flow.doris.external(item, f"苹果{model} 256G")
        event = flow.source_event(sender=buyer, message_id="msg-" + buyer, text=f"求购苹果{model} 256G")
        flow.batch(event, batch_id=buyer, merchant_id=buyer)
        flow.demand(event["event_id"], demand_id=buyer, filters={"brand": "苹果", "model": model, "capacity": "256G"},
                    extra={"merchant_id": buyer, "buyer_id": buyer, "last_batch_id": buyer})
    assert flow.pool.refresh()["available"]

    def pause(stage):
        if stage == blocked_stage:
            blocked.set()
            assert release.wait(15)

    def recommend(method, path, body):
        if json.loads(body["messages"][-1]["content"])["filters"]["model"] == "17":
            pause("recommend")
        return completion('{"selected":[0]}')

    def post(path, payload):
        if path == "/collection/save":
            item, = payload["selection"]["itemIds"]
            if item == "801":
                pause("collection")
            return {"collectionId": "9" + item}
        assert path == "/collection/link"
        return {"link": flow.link + payload["collectionId"]}

    def transport(client, command, data):
        commands.append((command, data))
        return {"code": 200, "client": client, "type": command}

    flow.post.side_effect = post
    flow.recall.endpoint.request = Mock(side_effect=recommend)
    flow.recall.outbound.channel = WeComExecChannel(
        transport=transport, client_for=lambda route: 7, receipt_check=_receipt,
        roster_reader=lambda route: {"route": route, "members": [
            {"member_id": buyer, "current": True, "verified": True} for buyer in orders]},
        merchant_for=lambda route, member: member)
    recall = AllianceDemandRecall(flow.service, flow.pool, endpoint=flow.recall.endpoint,
                                  model=flow.recall.model, outbound=flow.recall.outbound)
    send = recall._send_record

    def send_and_signal(record, demand):
        result = send(record, demand)
        if demand["id"] == "fast":
            fast_done.set()
        return result

    recall._send_record = send_and_signal
    with recall._send_executor, recall._check_executor:
        try:
            assert recall.schedule_due(batch_id="slow") == 1
            assert blocked.wait(5)
            assert recall.schedule_due(batch_id="fast") == 1
            assert recall.schedule_due() == 0
            assert fast_done.wait(5)
            assert flow.store.get(REPLY_KIND, "fast")["status"] == "submitted"
            assert flow.store.get(REPLY_KIND, "slow") is None
            assert [command for command, data in commands] == [11068]
            assert commands[0][1]["message_id"] == "msg-fast" and commands[0][1]["text"].endswith(flow.link + "9802")
        finally:
            release.set()
    assert not recall._pending and recall.schedule_due() == 0
    assert recall.endpoint.request.call_count == 2 and flow.post.call_count == 4
    assert [command for command, data in commands] == [11068, 11068]
    for index, buyer in enumerate(("fast", "slow")):
        model, item = orders[buyer]
        record = recall.record(buyer)
        quote = commands[index][1]
        assert record["collection"]["item_ids"] == [item] and record["filters"]["model"] == model
        assert quote["message_id"] == "msg-" + buyer
        assert model in quote["text"] and quote["text"] == record["text"] + flow.link + "9" + item
        assert flow.store.get(REPLY_KIND, buyer)["steps"] == {"quote": "submitted"}
