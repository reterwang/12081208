"""Offline acceptance from a synthetic on-sale export to the outgoing group action."""

import json
import sqlite3
from contextlib import closing
from threading import Event
from unittest.mock import Mock

import pytest

from middle_platform.alliance_onsale import AllianceOnsalePool
from middle_platform.alliance_recall import REPLY_KIND, VERIFY_REPLY_TEXT, AllianceDemandRecall
from middle_platform.alliance_shortlink import AllianceShortlinkClient
from middle_platform.alliance_specs import QILIN_GROUP_NAME
from middle_platform.alliance_weiling import _receipt
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.doris_supply import (EXTERNAL_VIEW, GROUP_TABLE, INTERNAL_INDEX, MEMBER_TABLE,
                                          OWN_UID_TABLE, STATE_TABLE, DorisSupplyBackend)
from middle_platform.wecom_group_outbound import WeComExecChannel
from tests.test_alliance_recall import ROUTE, Harness, completion
from tests.test_group_posting_compliance import forbid_network


class SyntheticDoris:
    def __init__(self, database):
        self.database = database
        database.row_factory = sqlite3.Row
        fields = ("commodity_id TEXT, seller_uid TEXT, commodity_title TEXT, commodity_text TEXT, "
                  "commodity_price INT, state INT")
        database.executescript(f"""
            CREATE TABLE {EXTERNAL_VIEW} ({fields}, commodity_state INT);
            CREATE TABLE {INTERNAL_INDEX} ({fields}, terminal_source INT);
            CREATE TABLE {STATE_TABLE} (commodity_id TEXT, is_latest_by_commodity INT, commodity_state INT);
            CREATE TABLE {OWN_UID_TABLE} (uid TEXT);
            CREATE TABLE {GROUP_TABLE} (group_id TEXT, group_name TEXT, state INT);
            CREATE TABLE {MEMBER_TABLE} (uid TEXT, group_id TEXT, active_group_id TEXT, state INT, active_flag INT,
                                         joined_time TEXT, left_time TEXT, join_type INT);
            INSERT INTO {OWN_UID_TABLE} VALUES ('88');
            INSERT INTO {MEMBER_TABLE} VALUES ('77','eligible','eligible',1,1,'2026-01-01',NULL,1),
                                              ('88','eligible','eligible',1,1,'2026-01-01',NULL,1),
                                              ('99','other','other',1,1,'2026-01-01',NULL,1);
        """)
        database.execute(f"INSERT INTO {GROUP_TABLE} VALUES ('eligible',?,1), ('other','其他贸易群',1)",
                         (QILIN_GROUP_NAME,))

    def query(self, sql, params=()):
        return [dict(record) for record in self.database.execute(sql.replace("%s", "?"), params)]

    def external(self, identifier, title, price=280000, seller="77", text=""):
        self.database.execute(f"INSERT INTO {EXTERNAL_VIEW} VALUES (?,?,?,?,?,1,1)",
                              (identifier, seller, title, text, price))

    def internal(self, identifier, title, price=290000):
        self.database.execute(f"INSERT INTO {INTERNAL_INDEX} VALUES (?,'88',?,'',?,1,2)", (identifier, title, price))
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
        assert action["quote"]["event_id"] == record["source_event_id"] and action["mention_member_ids"] == ["buyer"]
        assert action["text"] == record["text"] + self.link and f"找到 {len(identifiers)} 台" in action["text"]


@pytest.fixture
def flow(tmp_path):
    with closing(sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)) as database:
        yield RecallFlow(tmp_path, SyntheticDoris(database))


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
    record = flow.check("求购苹果15 Pro 256G 黑色", {"brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "黑色"},
                        selected=response)
    assert [item["id"] for item in record["candidates"]] == ["201"]
    assert record["recommendation"]["status"] == status
    flow.assert_collection(record, ["201"])


@pytest.mark.parametrize("title, state, reply", [("苹果17 256G", "declined", "没有合适的推荐"),
                                                 ("苹果17 512G", "empty", "暂时没找到符合的"),
                                                 ("苹果17", "partial", VERIFY_REPLY_TEXT)])
def test_declined_no_stock_and_missing_evidence_are_distinct_without_links(flow, title, state, reply):
    flow.doris.external("301", title)
    record = flow.check(selected=[])
    assert record["state"] == state and bool(flow.model_calls) == (state == "declined")
    assert flow.recall.send_due() == 1 and flow.recall.send_due() == 0
    action, = flow.actions
    assert reply in action["text"] and "#小程序" not in action["text"]
    flow.post.assert_not_called()


@pytest.mark.parametrize("change", [
    f"UPDATE {STATE_TABLE} SET commodity_state=0 WHERE is_latest_by_commodity=1",
    f"DELETE FROM {STATE_TABLE} WHERE is_latest_by_commodity=1",
    f"UPDATE {INTERNAL_INDEX} SET commodity_price=commodity_price+1",
    f"UPDATE {INTERNAL_INDEX} SET commodity_title='小米17 128G'",
    f"UPDATE {INTERNAL_INDEX} SET commodity_text='实际容量128G'",
    f"UPDATE {EXTERNAL_VIEW} SET commodity_title='苹果17 Pro 256G'",
    f"UPDATE {EXTERNAL_VIEW} SET commodity_text='实际容量512G'",
    f"UPDATE {EXTERNAL_VIEW} SET seller_uid='88'",
    f"UPDATE {MEMBER_TABLE} SET active_flag=0 WHERE uid='88'",
    f"UPDATE {MEMBER_TABLE} SET left_time='2026-01-02' WHERE uid='88'",
    f"INSERT INTO {MEMBER_TABLE} VALUES ('88','eligible',NULL,1,0,'2026-01-03','2026-01-04',1)",
    f"INSERT INTO {MEMBER_TABLE} VALUES ('88','eligible',NULL,1,0,'2026-01-01','2026-01-04',1)",
    f"UPDATE {GROUP_TABLE} SET group_name='其他贸易群' WHERE group_id='eligible'",
    f"INSERT INTO {EXTERNAL_VIEW} SELECT commodity_id,seller_uid,commodity_title,commodity_text,commodity_price,1,1 "
    f"FROM {INTERNAL_INDEX}",
])
def test_live_change_to_any_selected_listing_blocks_whole_collection(flow, change):
    flow.doris.external("401", "苹果17 256G")
    flow.doris.internal("402", "iPhone 17 256GB")
    record = flow.check(selected=[0, 1])
    assert [item["id"] for item in record["recommendation"]["selected"]] == ["401", "402"]
    flow.doris.database.execute(change)
    flow.recall.send_due()
    reply = flow.store.get(REPLY_KIND, record["demand_id"])
    assert reply["status"] == "blocked" and reply["reason"] == "product_link_unavailable"
    assert not flow.actions
    flow.post.assert_not_called()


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

    verify = flow.service.backend.verify_product_link

    def check_items(*args, **kwargs):
        if flow.post.call_count == 2:
            if change == "delisted":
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
        return verify(*args, **kwargs)

    flow.service.backend.verify_product_link = check_items
    flow.recall.outbound.channel = WeComExecChannel(
        transport=transport, client_for=lambda route: 7, receipt_check=_receipt,
        roster_reader=lambda route: {"route": route, "members": [
            {"member_id": "buyer", "current": True, "verified": True}]},
        merchant_for=lambda route, member: "buyer")
    flow.recall = AllianceDemandRecall(flow.service, flow.pool, outbound=flow.recall.outbound)
    assert flow.recall.send_due() == 1
    assert flow.recall.record(record["demand_id"])["collection"]["link"] == flow.link
    reply = flow.store.get(REPLY_KIND, record["demand_id"])
    assert reply["status"] == "blocked" and reply["steps"] == {"quote": "not_sent"}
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
            assert [command for command, data in commands] == [11068, 11069]
            assert commands[0][1]["message_id"] == "msg-fast" and commands[0][1]["text"].endswith(flow.link + "9802")
        finally:
            release.set()
    assert not recall._pending and recall.schedule_due() == 0
    assert recall.endpoint.request.call_count == 2 and flow.post.call_count == 4
    assert [command for command, data in commands] == [11068, 11069, 11068, 11069]
    for index, buyer in enumerate(("fast", "slow")):
        model, item = orders[buyer]
        record = recall.record(buyer)
        quote, mention = commands[2 * index][1], commands[2 * index + 1][1]
        assert record["collection"]["item_ids"] == [item] and record["filters"]["model"] == model
        assert quote["message_id"] == "msg-" + buyer and mention["at_list"] == [buyer]
        assert model in quote["text"] and quote["text"] == record["text"] + flow.link + "9" + item
        assert flow.store.get(REPLY_KIND, buyer)["steps"] == {"quote": "submitted", "mention": "submitted"}
