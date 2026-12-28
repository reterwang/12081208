"""Offline unit coverage for demand-side alliance recall and recommendation."""

import json
import logging
import re
import threading
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from middle_platform.alliance_recall import (CHECK_KIND, CLARIFY_REPLY_TEXT, GUIDE_REPLY_TEXT, LINK_REPLY_TEXT,
                                             REPLY_KIND, TRACE_KIND, AllianceDemandRecall)
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.store import TradeStore
from middle_platform.wecom_group_outbound import OfflineWeComChannel, WeComExecChannel, WeComGroupOutbound
from middle_platform.wecom_group_rules import route_key
from tests.test_trade_business import Clock


ROUTE = {"scope": "alliance-recall-test", "account_id": "account-1", "binding_id": "binding-1",
         "group_id": "R:alliance-group"}
QILIN_GROUP_NAME = "侠客联盟麒麟贸易群"
GROUP = {"group_id": "eligible", "group_name": QILIN_GROUP_NAME, "group_binding": "example"}


class Pool:
    def __init__(self, candidates=None, observed_at=100.0, complete=True, fail=False):
        self.candidates = candidates if candidates is not None else []
        self.observed_at = observed_at
        self.complete = complete
        self.fail = fail

    def status(self):
        return {"enabled": True, "available": not self.fail, "complete": self.complete,
                "total_rows": 1, "model_extracted": 0, "observed_at": self.observed_at, "last_error": ""}

    def trade_groups(self):
        return {"eligible": GROUP}

    def matches(self, filters, *, limit=20, active_only=False, group_id=None):
        assert group_id == GROUP["group_id"]
        self.last_active_only = active_only
        if self.fail:
            raise IntegrationUnavailable("pool unavailable")
        return {"source": "alliance_onsale", "dataset_id": "alliance-onsale-v1", "available": True,
                "complete": self.complete, "observed_at": self.observed_at, "total_rows": 1,
                "candidates": self.candidates[:limit]}

    def revalidate(self, filters, item_ids, *, observed_at, group_id):
        assert group_id == GROUP["group_id"]
        return (not self.fail and self.observed_at == observed_at
                and set(item_ids) <= {item["id"] for item in self.candidates})


def candidate(commodity_id="2001", title="iPhone 15 Pro 256G 黑色 靓机", price=2800.0):
    return {"id": commodity_id, "seller_uid": "77", "price": price, "title": title, "matched_fields": {},
            **{"seller_" + field: value for field, value in GROUP.items()}}


def endpoint(answers):
    calls = []

    def request(method, path, body):
        calls.append(body)
        if not answers:
            if any("purchase_intake" in message.get("content", "") for message in body.get("messages", [])):
                return {"choices": []}
            raise AssertionError("unexpected extra recommendation call")
        return answers.pop(0)

    transport = type("Transport", (), {"request": staticmethod(request)})()
    return transport, calls


def completion(content):
    return {"choices": [{"message": {"content": content}}]}


class Harness:
    def __init__(self, tmp_path, *, sending=True, send_enabled=True, work=("00:00", "24:00"),
                 candidates=None, observed_at=100.0, complete=True, pool_fail=False,
                 recommendation=None, model="deepseek-flash", link="#小程序://侠客汇/TEST",
                 live=False):
        self.clock = Clock()
        self.store = TradeStore(str(tmp_path / "trade.sqlite3"), ROUTE["scope"], clock=self.clock)
        self.gate = {"sending": sending}
        whitelist = Mock()
        whitelist.managed = True
        whitelist.routes.return_value = {route_key(ROUTE): dict(ROUTE)}
        whitelist.snapshot.return_value = {"available": True, "routes": [
            {"route": dict(ROUTE), "active": True, "name": QILIN_GROUP_NAME}]}
        whitelist.epoch.return_value = {"id": "epoch"}
        whitelist.demand_reply_current.return_value = True
        whitelist.permit.side_effect = lambda route, sending=False, **options: self.gate["sending"] if sending else True
        settings = Mock()
        settings.send_enabled = send_enabled
        group_rules = Mock()
        group_rules._settings.return_value = {"work_start": work[0], "work_end": work[1]}
        channel = OfflineWeComChannel(
            lambda route: {"route": dict(route), "operations": ["native_mention_and_quote", "native_quote"]},
            lambda route: {"route": dict(route), "members": [
                {"merchant_id": "buyer", "member_id": "buyer", "current": True, "verified": True,
                 "mentionable": True}]})
        outbound = WeComGroupOutbound(self.store, self.clock, channel=channel,
                                      source_current=lambda event, sending=False: True)
        group_replies = Mock()
        group_replies.outbound = outbound
        service = Mock()
        service.store = self.store
        service.clock = self.clock
        service.group_whitelist = whitelist
        service.settings = settings
        service.workbench_control = None
        service.group_rules = group_rules
        service.group_replies = group_replies
        service.backend = Mock()
        service.backend.product_link.return_value = link
        self.service = service
        self.link = link
        self.pool = Pool(candidates=candidates, observed_at=observed_at, complete=complete, fail=pool_fail)
        transport, self.model_calls = endpoint(recommendation if recommendation is not None else [])
        self.recall = AllianceDemandRecall(service, self.pool, endpoint=transport, model=model,
                                           outbound=outbound if live else None)

    def source_event(self, sender="buyer", message_id="msg-1", text="求购 iPhone 15 Pro 256G 一台",
                     at_assistant=True, extra_content=None, route=ROUTE):
        event_id = wecom_event_id(route["binding_id"], route["account_id"], route["group_id"], message_id)
        content = {"text": ("@侠客联盟-AI小助手 " + text) if at_assistant else text}
        if extra_content:
            content.update(extra_content)
        event = {**route, "event_id": event_id, "message_id": message_id, "sender_id": sender,
                 "occurred_at": self.clock.now + 1000, "type": "wechat.message", "direction": "in",
                 "conversation_id": route["group_id"], "content": content}
        self.store.finish_event(event_id, event, {"accepted": True})
        return event

    def demand(self, event_id="", filters=None, state="active", paused=False, cv=1, demand_id="demand-1",
               source="default", extra=None):
        body = {"merchant_id": "buyer", "buyer_id": "buyer", "group_id": ROUTE["group_id"], "state": state,
                "human_paused": paused, "condition_version": cv, "quantity": 1, "completed_quantity": 0,
                "filters": filters or {"model": "iPhone 15 Pro", "capacity": "256G"}}
        if source == "default":
            body["group_rule_source"] = event_id or "source-event"
        elif source:
            body["group_rule_source"] = source
        if extra:
            body.update(extra)
        self.store.put("demand", demand_id, body)
        return {**body, "id": demand_id}

    def batch(self, event, batch_id="batch-1", merchant_id=""):
        body = {"group_id": ROUTE["group_id"], "events": [event], "state": "processed"}
        if merchant_id:
            body["merchant_id"] = merchant_id
        self.store.put("batch", batch_id, body)
        return {**body, "id": batch_id}


RECOMMENDED = json.dumps({"selected": [0], "text": "本群联盟货盘有符合 iPhone 15 Pro 256G 的商品："
                          "· iPhone 15 Pro 256G ¥2800，可进一步核对。", "reason": "机型容量一致"}, ensure_ascii=False)


def test_check_matches_and_stores_recommendation(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "matched" and len(record["candidates"]) == 1
    assert record["recommendation"]["selected"][0]["id"] == "2001"
    assert record["text"] == "已按 15 Pro 256G，为您找到 1 台，点合集看全部："
    again = harness.recall.check(demand, ROUTE)
    assert again["checked_at"] == record["checked_at"] and len(harness.model_calls) == 1


@pytest.mark.parametrize("state,reply", [
    ("empty", "本群这批暂时没找到符合要求的，晚点可以再查。"),
    ("partial", "有些商品资料还不全，目前还不能确认是否符合你的要求。"),
    ("declined", "这批看下来暂时没挑到适合推荐的，先不勉强推给你。"),
])
def test_live_no_match_and_incomplete_match_use_dynamic_status_reply(tmp_path, state, reply):
    candidates = [candidate(title="iPad mini 256G")] if state == "declined" else []
    answers = [completion('{"selected":[]}')] if candidates else []
    answers.append(completion(json.dumps({"reply": reply}, ensure_ascii=False)))
    harness = Harness(tmp_path, candidates=candidates, complete=state != "partial", recommendation=answers, live=True)
    event = harness.source_event(text="找一下 iPad mini 系列")
    record = harness.recall.check(
        harness.demand(event["event_id"], filters={"brand": "苹果", "category": "tablet", "model": "iPad mini"}), ROUTE)

    assert record["state"] == state
    assert len(harness.model_calls) == 1 + int(state == "declined")
    assert harness.model_calls[-1]["response_format"]["json_schema"]["strict"] is True
    payload = json.loads(harness.model_calls[-1]["messages"][1]["content"])
    assert payload["purchase_status"] == state
    assert payload["conditions"] == "苹果 iPad mini"
    assert record["text"] == "苹果 iPad mini，" + reply
    assert record["feedback"]["source"] == "model"
    assert harness.recall.send_due() == 1
    assert harness.recall.outbound.channel.calls[-1]["text"] == record["text"]
    assert not harness.service.backend.product_link.called


@pytest.mark.parametrize("state,bad", [
    ("empty", "本群没找到符合的，隔壁有华为的现货。"),
    ("empty", "暂时没找到符合的，预算加到3800行吗？"),
    ("empty", "本群没找到符合的，换个颜色试试。"),
    ("empty", "信息不全，还没核实。"),
    ("partial", "商品信息不太全，本群没找到符合的。"),
    ("partial", "信息还不全，已经没货了。"),
    ("partial", "商品信息不全，麻烦再 @小助手 说下预算。"),
    ("partial", "机况还不能确认，点这里 https://offline.invalid"),
    ("declined", "这批没找到货，没有适合推荐的。"),
    ("declined", "没有合适的推荐，试试黑色的。"),
])
def test_result_only_rejects_incorrect_stock_and_unverified_changes(tmp_path, state, bad):
    candidates = [candidate()] if state == "declined" else []
    answers = [completion('{"selected":[]}')] if candidates else []
    answers.extend([completion(json.dumps({"reply": bad}))] * 2)
    harness = Harness(tmp_path, candidates=candidates, complete=state != "partial", recommendation=answers)
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    assert record["state"] == state and record["feedback"]["source"] == "contextual_fallback"
    assert len(record["feedback"]["attempts"]) == 2
    assert bad not in record["text"] and "15 Pro" in record["text"]
    assert not re.search(r"[?？@]|货了|没货|无货|://|3800|黑色", record["text"])


def test_check_uses_explicit_catalog_mapping_for_named_test_group(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    harness.service.group_whitelist.snapshot.return_value = {
        "available": True, "routes": [
            {"route": dict(ROUTE), "active": True, "name": "222测试群", "catalog_group_id": "eligible"}]}
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "matched"
    assert record["trade_group"]["group_id"] == "eligible"
    assert [item["id"] for item in record["candidates"]] == ["2001"]
    harness.service.group_whitelist.snapshot.return_value["routes"][0]["catalog_group_id"] = ""
    cleared = harness.recall.check(demand, ROUTE)
    assert cleared["state"] == "unavailable" and not cleared["candidates"] and not cleared["trade_group"]


@pytest.mark.parametrize("model,limit", [("deepseek-flash", 4096), ("other-model", 1024)])
def test_recommendation_options_are_specific_to_deepseek_flash(tmp_path, caplog, model, limit):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)], model=model)
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    request, = harness.model_calls
    diagnostic, = recommendation_logs(caplog)
    assert request["model"] == record["recommendation"]["model"] == model
    assert harness.recall.status()["recommendation_model"] == model
    assert request["max_tokens"] == diagnostic["max_tokens"] == limit
    response_format = request["response_format"]
    assert response_format["type"] == diagnostic["response_format"] == "json_schema"
    contract = response_format["json_schema"]
    assert contract["strict"] is True and contract["name"] == "alliance_recommendation"
    schema = contract["schema"]
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"]) == {"selected", "reason", "reply"}
    assert schema["properties"]["selected"] == {"type": "array", "items": {"type": "integer", "enum": [0]}, "maxItems": 1}
    if model == "deepseek-flash":
        assert request["thinking"] == {"type": "disabled"}
        assert diagnostic["thinking"] == "disabled"
    else:
        assert "thinking" not in request and diagnostic["thinking"] is None


def test_check_empty_when_pool_complete_and_no_candidates(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    demand = harness.demand()
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "empty"
    assert record["recommendation"] is None
    assert record["text"] == "已按 15 Pro 256G，暂时没找到符合的"


def test_check_partial_when_pool_coverage_incomplete(tmp_path):
    harness = Harness(tmp_path, candidates=[], complete=False)
    record = harness.recall.check(harness.demand(), ROUTE)
    assert record["state"] == "partial"


def test_check_unavailable_when_pool_fails(tmp_path):
    harness = Harness(tmp_path, pool_fail=True)
    record = harness.recall.check(harness.demand(), ROUTE)
    assert record["state"] == "unavailable"


def test_check_clarify_reply_when_conditions_unstructured(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    event = harness.source_event()
    demand = harness.demand(event["event_id"], filters={"model": "iPhone 15 Pro"},
                            extra={"clarify_requested": True})
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "clarify"
    assert record["text"] == CLARIFY_REPLY_TEXT
    assert record["candidates"] == [] and record["recommendation"] is None
    assert len(harness.model_calls) == 1


def test_dynamic_clarify_reply_uses_current_request(tmp_path):
    reply = "这条里品牌还不明确，麻烦重新 @小助手 把品牌、机型和预算完整说清。"
    harness = Harness(tmp_path, candidates=[], recommendation=[completion(json.dumps({"reply": reply}, ensure_ascii=False))])
    event = harness.source_event(text="找Mate XT2 512G")
    demand = harness.demand(event["event_id"], filters={}, extra={"clarify_requested": True})
    record = harness.recall.check(demand, ROUTE)
    assert record["text"] == reply
    assert "苹果16" not in record["text"] and "iPad Pro" not in record["text"]
    assert "找Mate XT2 512G" in harness.model_calls[0]["messages"][1]["content"]


def test_check_guide_reply_when_not_a_purchase(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    event = harness.source_event()
    demand = harness.demand(event["event_id"], filters={}, extra={"guide_reply": True})
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "guide"
    assert record["text"] == GUIDE_REPLY_TEXT
    assert record["candidates"] == [] and record["recommendation"] is None
    assert len(harness.model_calls) == 1


@pytest.mark.parametrize("flag,question", [
    ("guide_reply", "折叠小花亮丽"), ("clarify_requested", "找XT2 512白色普通版 全套"),
    ("clarify_requested", "找13 128 白色 靓机 1450以内"),
    ("clarify_requested", "找Mate80非凡大师白色 电95以上全套"),
    ("clarify_requested", "找14pm 2500-2600-2700 金色白色2900+"),
    ("guide_reply", "[引用] 找XT2 ------ 谢谢"), ("guide_reply", "出售 XT2 手机"),
    ("clarify_requested", "找Mate XT2"), ("system_unavailable", "找13 白色"),
])
def test_mention_hints_only_explain_the_current_request(tmp_path, flag, question):
    harness = Harness(tmp_path, candidates=[])
    event = harness.source_event(text=question)
    demand = harness.demand(event["event_id"], extra={flag: True})
    record = harness.recall.check(demand, ROUTE)
    assert "苹果16" not in record["text"] and "iPad Pro" not in record["text"]
    assert not record["candidates"]
    assert len(harness.model_calls) == (0 if flag == "system_unavailable" or "引用" in question else 1)


def test_send_due_sends_clarify_reply_without_collection(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    event = harness.source_event()
    demand = harness.demand(event["event_id"], filters={}, extra={"clarify_requested": True})
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "submitted"
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert action["text"] == CLARIFY_REPLY_TEXT
    assert harness.service.backend.product_link.call_count == 0


def test_send_due_sends_guide_reply_without_collection(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    event = harness.source_event()
    demand = harness.demand(event["event_id"], filters={}, extra={"guide_reply": True})
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "submitted"
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert action["text"] == GUIDE_REPLY_TEXT
    assert harness.service.backend.product_link.call_count == 0


def test_check_requests_active_in_group_sellers_only(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "matched"
    assert harness.pool.last_active_only is True


def test_check_invalidates_cached_collection_on_pool_refresh(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()],
                      recommendation=[completion(RECOMMENDED), completion(RECOMMENDED)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    collection = {"item_ids": ["2001"], "link": "#小程序://侠客汇/TEST"}
    harness.store.put(CHECK_KIND, demand["id"], {**record, "collection": collection},
                      expected_version=record["_version"])
    harness.pool.observed_at = 200.0
    refreshed = harness.recall.check(demand, ROUTE)
    assert refreshed["pool_observed_at"] == 200.0
    assert "collection" not in refreshed


def test_model_failure_falls_back_to_top_candidates(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[{"choices": []}] * 2)
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    assert record["state"] == "matched"
    assert record["recommendation"]["selected"][0]["id"] == "2001"
    assert record["text"] == "已按 15 Pro 256G，为您找到 1 台，点合集看全部："


def recommendation_logs(caplog):
    return [json.loads(entry.getMessage().removeprefix("alliance_recommendation "))
            for entry in caplog.records if entry.getMessage().startswith("alliance_recommendation ")]


def dynamic_reply_logs(caplog):
    return [json.loads(entry.getMessage().removeprefix("alliance_dynamic_reply "))
            for entry in caplog.records if entry.getMessage().startswith("alliance_dynamic_reply ")]


def test_dynamic_clarify_repairs_natural_reply_without_keyword_fallback(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    reply = "老板，13我先按苹果iPhone 13理解；如果是其他品牌，重发时补充品牌就好。请重新 @小助手 发完整求购。"
    harness = Harness(tmp_path, candidates=[], recommendation=[completion(json.dumps({"reply": reply}, ensure_ascii=False))])
    event = harness.source_event(text="找13 256G小花")
    intake = {"intent": {"model_name": "13", "model_candidates": [
        {"brand": "苹果", "model": "iPhone 13"}, {"brand": "小米", "model": "小米 13"}]}}
    harness.store.put("batch", "batch-clarify", {"events": [event], "state": "processed",
                                                "recognition": {"purchase_intake": intake}})
    demand = harness.demand(event["event_id"], filters={}, extra={"clarify_requested": True,
                                                                  "last_batch_id": "batch-clarify"})
    record = harness.recall.check(demand, ROUTE)
    request, = harness.model_calls
    diagnostic, = dynamic_reply_logs(caplog)
    assert request["max_tokens"] == 4096 and request["thinking"] == {"type": "disabled"}
    assert request["model"] == "deepseek-flash"
    assert "苹果" in request["messages"][1]["content"] and "小米" not in request["messages"][1]["content"]
    assert record["text"].startswith("老板，13我先按苹果iPhone 13理解")
    assert "重新" in record["text"] and "@小助手" in record["text"] and "完整" in record["text"]
    assert diagnostic["source"] == "model" and diagnostic["failure_branch"] is None
    assert diagnostic["request_ref"] == record["request_token"][:16]
    assert record["text"].count("@小助手") == 1
    assert harness.recall.send_due() == 1
    assert harness.recall.outbound.channel.calls[-1]["text"] == record["text"]
    trace, = harness.store.list(TRACE_KIND)
    assert trace["feedback"] == diagnostic == record["feedback"]
    assert trace["reply_text"] == record["text"]


def test_dynamic_reply_logs_parse_failure_then_repairs_once(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    reply = "华为折叠屏有好几款，您想找哪一款？麻烦重新 @小助手 把完整需求发我。"
    answers = [completion("不是JSON"), completion(json.dumps({"reply": reply}, ensure_ascii=False))]
    harness = Harness(tmp_path, candidates=[], recommendation=answers)
    event = harness.source_event(text="找华为折叠屏靓机")
    demand = harness.demand(event["event_id"], filters={}, extra={"clarify_requested": True})
    record = harness.recall.check(demand, ROUTE)
    diagnostic, = dynamic_reply_logs(caplog)
    assert len(harness.model_calls) == 2
    assert all(call["max_tokens"] == 4096 and call["thinking"] == {"type": "disabled"}
               for call in harness.model_calls)
    assert record["text"] == reply
    assert [attempt["failure_branch"] for attempt in diagnostic["attempts"]] == ["invalid_json", None]
    assert diagnostic["source"] == "model" and diagnostic["failure_branch"] is None
    assert "华为折叠屏靓机" not in caplog.text


def test_foldable_question_uses_real_choices_from_current_catalog(tmp_path):
    harness = Harness(tmp_path, recommendation=[completion('{"reply":"请补充机型"}'), completion("not JSON")])
    harness.pool.catalog = Mock(records=[
        {"brand": "华为", "series": "华为·Mate X系列", "model": "华为 Mate X6"},
        {"brand": "华为", "series": "华为·Mate X系列", "model": "华为 Mate X5"},
        {"brand": "华为", "series": "华为·Mate X系列", "model": "华为 Mate Xs"},
        {"brand": "华为", "series": "Mate 60", "model": "华为 Mate 60"},
        {"brand": "三星", "series": "Z Fold8", "model": "三星 Galaxy Z Fold8"}])
    event = harness.source_event(text="给我找华为折叠屏靓机")
    intake = {"intent": {"model_name": "华为折叠屏", "filters": {"brand": "华为", "condition": "靓机"}}}
    harness.store.put("batch", "fold", {"events": [event], "state": "blocked", "recognition": {"purchase_intake": intake}})
    demand = harness.demand(event["event_id"], extra={"clarify_requested": True, "last_batch_id": "fold"})
    record = harness.recall.check(demand, ROUTE)
    prompt = json.loads(harness.model_calls[0]["messages"][1]["content"])
    assert prompt["verified_guidance"]["choices"] == ["Mate X6", "Mate X5", "Mate Xs"]
    assert record["feedback"]["attempts"][0]["failure_branch"] == "missing_choices"
    assert record["feedback"]["source"] == "contextual_fallback"
    assert harness.recall.send_due() == 1
    action, = harness.recall.outbound.channel.calls
    assert "Mate X6、Mate X5、Mate Xs" in action["text"] and "重新 @小助手" in action["text"]
    assert not harness.service.backend.product_link.called


def test_dynamic_guide_preserves_natural_reminder_and_repairs_omission(tmp_path):
    natural = "有平板想找？再 @小助手，把品牌型号和要求一起发我就行。"
    harness = Harness(tmp_path, recommendation=[completion(json.dumps({"reply": natural})),
                                                completion('{"reply":"可以帮你找二手平板，想要哪个品牌？"}')])
    for index, expected in enumerate((natural, "可以帮你找二手平板，想要哪个品牌？请重新 @小助手 发完整求购。")):
        event = harness.source_event(message_id=str(index), text="你能找平板吗")
        demand = harness.demand(event["event_id"], demand_id=str(index), extra={"guide_reply": True})
        record = harness.recall.check(demand, ROUTE)
        assert record["text"] == expected
        assert harness.recall.send_due() == 1
        assert harness.recall.outbound.channel.calls[-1]["text"] == expected


@pytest.mark.parametrize("kind,reply,evidence,expected", [
    ("partial", "其实已经没货了，请重新 @小助手 发完整求购。", {"state": "partial"}, "unverified_stock_status"),
    ("declined", "这个型号没货，请重新 @小助手 发完整求购。", {"state": "declined"}, "unverified_stock_status"),
    ("empty", "把上限从5500调成6800元行吗？请重新 @小助手 发完整求购。",
     {"state": "empty", "field": "price_max", "value": "5800元"}, "unverified_number"),
    ("guide", "帮您找iPad 17代平板，请重新 @小助手 发完整求购。", {"state": "guide"}, "unverified_number"),
    ("clarify", "iPhone 13还是小米13？请重新 @小助手 发完整求购。",
     {"field": "brand", "choices": ["苹果 iPhone 13", "小米 13"]}, "missing_choices"),
    ("empty", "能提高预算吗？请重新 @小助手 发完整求购。",
     {"field": "locked"}, "conflicts_with_hard_condition"),
])
def test_model_reply_validation_rejects_unverified_inventory_and_numbers(kind, reply, evidence, expected):
    from middle_platform.purchase_guidance import validate_reply

    assert validate_reply(reply, evidence, kind, "") == (None, expected)


@pytest.mark.parametrize("reason", ["snapshot", "strict", "no_evidence", "unsafe", "wrong_price"])
def test_unverified_alternatives_never_become_matches(tmp_path, reason):
    bad = "https://invalid.test 5800元" if reason == "unsafe" else "加到6800元行吗？"
    harness = Harness(tmp_path, recommendation=[completion(json.dumps({"reply": bad}))] * 2, live=True)
    filters = {"model": "iPhone 15 Pro", "capacity": "256G", "price_max": 5500}
    original = harness.pool.matches

    def matches(query, **options):
        result = original(query, **options)
        if "price_max" not in query:
            assert query == {"model": "15 Pro", "capacity": "256G"} and options["active_only"]
            assert reason != "strict"
            if reason == "snapshot":
                result["observed_at"] += 1
            if reason != "no_evidence":
                result["candidates"] = [candidate(price=5800)]
        return result

    harness.pool.matches = matches
    event = harness.source_event(text="求15pro256G 5500以内" + ("，一分不加" if reason == "strict" else ""))
    record = harness.recall.check(harness.demand(event["event_id"], filters=filters), ROUTE)
    assert record["state"] == "empty" and record["filters"] == filters
    assert harness.recall.send_due() == 1
    action, = harness.recall.outbound.channel.calls
    assert "6800" not in action["text"] and "https" not in action["text"]
    assert ("5800" in action["text"]) == (reason in ("unsafe", "wrong_price"))
    if reason == "strict":
        assert record["feedback"]["field"] == "locked"
        assert not re.search(r"提高|加价|接受|考虑|预算|容量", action["text"])
    if reason in ("unsafe", "wrong_price"):
        assert record["feedback"]["attempts"][-1]["failure_branch"] in ("unsafe_or_invalid_reply", "unverified_number")
    assert not harness.service.backend.product_link.called


def test_failed_numeric_clarification_falls_back_without_leaking_or_brand_hedging(tmp_path, caplog):
    harness = Harness(tmp_path, candidates=[], recommendation=[completion("not JSON"), {"choices": []}])
    event = harness.source_event(text="找13 256G小花 PRIVATE")
    intake = {"intent": {"model_name": "13", "model_candidates": [
        {"brand": "苹果", "model": "iPhone 13"}, {"brand": "小米", "model": "小米 13"}]}}
    harness.store.put("batch", "batch-contextual-fallback", {"events": [event], "state": "processed",
                                                               "recognition": {"purchase_intake": intake}})
    demand = harness.demand(event["event_id"], filters={}, extra={"clarify_requested": True,
                                                                  "last_batch_id": "batch-contextual-fallback"})
    record = harness.recall.check(demand, ROUTE)
    diagnostic, = dynamic_reply_logs(caplog)
    assert "苹果、小米" not in record["text"]
    assert "小米" not in record["text"]
    assert "重新 @小助手" in record["text"] and "完整需求" in record["text"]
    assert "PRIVATE" not in record["text"] and "PRIVATE" not in caplog.text
    assert diagnostic["source"] == "fixed_fallback"
    assert diagnostic["failure_branch"] == "invalid_choices"
    assert len(diagnostic["attempts"]) == 2


@pytest.mark.parametrize(("field", "value", "expected"), [
    ("price_max", 5800.0, "5800元"),
    ("battery_min", 86.0, "86%"),
])
def test_empty_purchase_suggests_only_verified_budget_or_battery_values(tmp_path, caplog, field, value, expected):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    reply = f"同款{expected}的，您考虑吗？请重新 @小助手 发完整求购。"
    harness = Harness(tmp_path, candidates=[], recommendation=[completion(json.dumps({"reply": reply}, ensure_ascii=False))],
                      live=True)
    item = candidate("nearby", "iPhone 15 Pro 256G 黑色", value if field == "price_max" else 4900)
    item["specs"] = {"price": item["price"], "battery_health": 86, "color": "黑色", "capacity": "256G"}
    item["matched_fields"] = {"model": True}
    original_matches = harness.pool.matches

    def matches(filters, **options):
        if field not in filters:
            return {**original_matches(filters, **options), "candidates": [item]}
        return original_matches(filters, **options)

    harness.pool.matches = matches
    filters = {"model": "iPhone 15 Pro", "capacity": "256G", field: 5500 if field == "price_max" else 89}
    event = harness.source_event(text="求购 iPhone 15 Pro 256G，条件严格" if field == "price_max"
                                 else "求购 iPhone 15 Pro 256G，电池89以上")
    demand = harness.demand(event["event_id"], filters=filters)
    record = harness.recall.check(demand, ROUTE)
    request, = harness.model_calls
    payload = json.loads(request["messages"][1]["content"])
    diagnostic, = dynamic_reply_logs(caplog)
    assert record["state"] == "empty" and not record["candidates"]
    assert field in record["filters"]
    assert payload["verified_guidance"]["value"] == expected
    assert record["text"].endswith(reply)
    assert diagnostic["source"] == "model"


def test_live_empty_reply_sent_matches_logged_dynamic_text(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    reply = "预算若能到5800元，货盘有同款可供核对。您愿意考虑吗？请重新 @小助手 发完整需求。"
    harness = Harness(tmp_path, candidates=[], recommendation=[completion(json.dumps({"reply": reply}, ensure_ascii=False))],
                      live=True)
    item = candidate("nearby", "iPhone 15 Pro 256G", 5800)
    item["specs"] = {"price": 5800, "color": "黑色", "capacity": "256G"}
    harness.pool.matches = lambda filters, **_kwargs: {
        "source": "alliance_onsale", "dataset_id": "alliance-onsale-v1", "available": True,
        "complete": True, "observed_at": harness.pool.observed_at,
        "total_rows": int("price_max" not in filters), "stats": {},
        "candidates": [item] if "price_max" not in filters else [],
    }
    event = harness.source_event()
    demand = harness.demand(event["event_id"], filters={"model": "iPhone 15 Pro", "capacity": "256G",
                                                        "price_max": 5500})
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "empty" and record["text"].endswith(reply)
    assert harness.recall.send_due() == 1
    sent = harness.service.group_replies.outbound.channel.calls[-1]["text"]
    assert sent == record["text"]
    diagnostic, = dynamic_reply_logs(caplog)
    assert diagnostic["source"] == "model" and diagnostic["request_ref"] == record["request_token"][:16]


def test_recommendation_logs_truncation_once_without_content(tmp_path, caplog):
    response = completion("")
    response["choices"][0].update(finish_reason="length", message={"content": "", "reasoning_content": "PRIVATE"})
    response["usage"] = {"prompt_tokens": 1234, "completion_tokens": 1024, "total_tokens": 2258,
                         "completion_tokens_details": {"reasoning_tokens": 1024, "extra": "PRIVATE"},
                         "unknown": "PRIVATE"}
    harness = Harness(tmp_path, candidates=[candidate(title="PRIVATE")], recommendation=[response, response])
    demand = harness.demand(harness.source_event(text="PRIVATE")["event_id"])
    record = harness.recall.check(demand, ROUTE)
    assert record["recommendation"]["status"] == "invalid_response"
    assert record["recommendation"]["selected"][0]["id"] == "2001"
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    diagnostic, = recommendation_logs(caplog)
    assert diagnostic["request_ref"] == record["request_token"][:16]
    assert diagnostic["finish_reason"] == "length" and diagnostic["failure_branch"] == "finish_reason"
    assert len(harness.model_calls) == len(diagnostic["attempts"]) == 2
    assert diagnostic["content_type"] == "string" and diagnostic["content_length"] == 0
    assert diagnostic["usage"] == {"prompt_tokens": 1234, "completion_tokens": 1024, "total_tokens": 2258,
                                   "reasoning_tokens": 1024}
    assert diagnostic["max_tokens"] == harness.model_calls[0]["max_tokens"]
    assert all(token not in caplog.text for token in ("PRIVATE", ROUTE["group_id"], record["request_token"]))


@pytest.mark.parametrize("response,branch", [
    ({"error": {"message": "PRIVATE"}}, "provider_error"),
    ({"choices": []}, "invalid_choices"),
    ({"choices": [{}]}, "invalid_message"),
    ({"choices": [{"message": {}}]}, "missing_content"),
    (completion(None), "invalid_content_type"),
    (completion(" "), "empty_content"),
    (completion("PRIVATE {"), "invalid_json"),
    (completion('{"selected": PRIVATE}'), "invalid_json"),
    (completion('[{"selected":[0]}]'), "invalid_json"),
    (completion('{}'), "missing_selected"),
    (completion('{"selected":"PRIVATE"}'), "invalid_selected_type"),
    (completion('{"selected":[true]}'), "invalid_index_type"),
    (completion('{"selected":[1]}'), "index_out_of_range"),
    (completion('{"selected":[0,0]}'), "duplicate_index"),
    (completion(json.dumps({"selected": list(range(16))})), "too_many_selected"),
    (completion('{"selected":[0],"reason":null}'), "invalid_reason_type"),
    (completion('{"selected":[0],"reply":null}'), "invalid_reply"),
    (completion(json.dumps({"selected": [0], "reason": "PRIVATE" * 30})), "reason_too_long"),
    (completion('{"selected":[0],"text":null}'), "invalid_text_type"),
    (completion(json.dumps({"selected": [0], "text": "PRIVATE" * 50})), "text_too_long"),
    (completion(json.dumps({"selected": [0], "text": "PRIVATE\0"})), "unprintable_text"),
])
def test_recommendation_reports_specific_validation_branch(tmp_path, caplog, response, branch):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[response, response])
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    diagnostic, = recommendation_logs(caplog)
    assert diagnostic["failure_branch"] == branch
    assert len(harness.model_calls) == len(diagnostic["attempts"]) == 2
    assert all(attempt["failure_branch"] == branch for attempt in diagnostic["attempts"])
    assert diagnostic["status"] == "invalid_response"
    if branch == "provider_error":
        assert record["state"] == "unavailable" and not record["recommendation"]
    else:
        assert record["recommendation"]["status"] == "invalid_response" and diagnostic["rule_fallback"]
    assert "PRIVATE" not in caplog.text


@pytest.mark.parametrize("bad,stage,branch", [
    ('{"selected": [}', "json", "invalid_json"),
    ('{"selected": [2]}', "validation", "index_out_of_range"),
    ('{"selected": [0,0]}', "validation", "duplicate_index"),
    ('{"selected": [true]}', "validation", "invalid_index_type"),
    ('{"reason":"PRIVATE"}', "validation", "missing_selected"),
])
def test_recommendation_retries_once_and_recovers(tmp_path, caplog, bad, stage, branch):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    harness = Harness(tmp_path, candidates=[candidate(), candidate("2002")], recommendation=[
        completion(bad), completion(json.dumps({"selected": [1], "reason": "ok", "reply": ""}))])
    demand = harness.demand(harness.source_event()["event_id"])
    record = harness.recall.check(demand, ROUTE)
    diagnostic, = recommendation_logs(caplog)
    first, retry = harness.model_calls
    assert first["response_format"] == retry["response_format"]
    assert first["messages"][1] == retry["messages"][1]
    assert branch in retry["messages"][0]["content"] and "PRIVATE" not in str(retry) + caplog.text
    assert record["state"] == "matched" and record["recommendation"]["status"] == "recommended"
    assert [item["id"] for item in record["recommendation"]["selected"]] == ["2002"]
    assert [attempt["failure_branch"] for attempt in diagnostic["attempts"]] == [branch, None]
    assert [attempt["failure_stage"] for attempt in diagnostic["attempts"]] == [stage, None]


def test_retry_transport_failure_does_not_reuse_first_attempt_fields(tmp_path, caplog):
    harness = Harness(tmp_path, candidates=[candidate()])
    harness.recall.endpoint.request = Mock(side_effect=[completion('{"selected": [2]}'), OSError("PRIVATE")])
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    assert record["state"] == "matched" and record["recommendation"]["rule_fallback"]
    diagnostic, = recommendation_logs(caplog)
    assert [attempt["failure_stage"] for attempt in diagnostic["attempts"]] == ["validation", "transport"]
    assert diagnostic["attempts"][0]["selected_count"] == 1 and "selected_count" not in diagnostic
    assert diagnostic["content_type"] == "missing" and "PRIVATE" not in caplog.text


@pytest.mark.parametrize("response", [
    {"choices": [{"message": {"refusal": "PRIVATE", "content": '{"selected":[0]}'}}]},
    {"choices": [{"finish_reason": "content_filter", "message": {"content": ""}}]},
])
def test_recommendation_refusal_never_retries_or_falls_back(tmp_path, caplog, response):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[response])
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    assert record["state"] == "unavailable" and record["recommendation"] is None
    diagnostic, = recommendation_logs(caplog)
    assert len(diagnostic["attempts"]) == 1 and not diagnostic["rule_fallback"]
    assert "PRIVATE" not in caplog.text


def test_recommendation_does_not_retry_after_slow_first_attempt(tmp_path, monkeypatch):
    monkeypatch.setattr("middle_platform.alliance_recall.RECOMMENDATION_RETRY_WINDOW_SECONDS", 0)
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion("not JSON")])
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    assert len(harness.model_calls) == 1 and record["recommendation"]["rule_fallback"]


@pytest.mark.parametrize("filters,text", [
    ({"condition": "靓机"}, "还是256的"),
    ({"options": {"condition": ["小靓", "靓机"]}}, "还是256的"),
    ({}, "找苹果13，外观要好，零售用"),
])
def test_recommendation_never_falls_back_for_grade_requirements(tmp_path, filters, text):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion("not JSON")] * 2)
    event = harness.source_event(text=text)
    demand = harness.demand(event["event_id"], filters={"model": "iPhone 13", **filters})
    record = harness.recall.check(demand, ROUTE)
    assert len(harness.model_calls) == 2
    assert record["state"] == "unavailable" and record["recommendation"] is None
    assert record["text"] == "这次没能核实商品的推荐依据，先不推货。"


@pytest.mark.parametrize("selected,status", [([0], "recommended"), ([], "declined")])
def test_valid_recommendation_diagnostics_exclude_output_and_unknown_usage(tmp_path, caplog, selected, status):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    content = json.dumps({"selected": selected, "reason": "PRIVATE中文"}, ensure_ascii=False)
    response = completion(content)
    response["choices"][0]["finish_reason"] = "stop"
    response["usage"] = {"prompt_tokens": True, "completion_tokens": -1, "total_tokens": "PRIVATE",
                         "completion_tokens_details": "PRIVATE"}
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[response])
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    diagnostic, = recommendation_logs(caplog)
    assert diagnostic["status"] == record["recommendation"]["status"] == status
    assert diagnostic["failure_branch"] is None and diagnostic["finish_reason"] == "stop"
    assert diagnostic["content_type"] == "string" and diagnostic["content_length"] == len(content)
    assert diagnostic["usage"] == {} and "PRIVATE" not in caplog.text


def test_recommendation_does_not_log_unknown_finish_reason_or_transport_errors(tmp_path, caplog):
    response = completion([{"text": "PRIVATE"}])
    response["choices"][0]["finish_reason"] = "PRIVATE\nstop"
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[response])
    demand = harness.demand(harness.source_event()["event_id"])
    harness.recall.check(demand, ROUTE)
    harness.recall.endpoint.request = Mock(side_effect=OSError("PRIVATE"))
    harness.recall.check(demand, ROUTE, force=True)
    invalid, unavailable = recommendation_logs(caplog)
    assert invalid["finish_reason"] == "other" and invalid["content_type"] == "array"
    assert unavailable["status"] == "unavailable" and unavailable["failure_branch"] == "request_failed"
    assert unavailable["content_type"] == "missing" and unavailable["usage"] == {}
    assert "PRIVATE" not in caplog.text


@pytest.mark.parametrize("selected,status", [([], "declined"), ([1], "recommended")])
def test_diagnostics_preserve_existing_wrapped_json_selection(tmp_path, caplog, selected, status):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    content = [json.dumps({"selected": selected})]
    harness = Harness(tmp_path, candidates=[candidate(), candidate("2002")], recommendation=[completion(content)])
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    assert record["recommendation"]["status"] == status
    assert [item["id"] for item in record["recommendation"]["selected"]] == (["2002"] if selected else [])
    diagnostic, = recommendation_logs(caplog)
    assert diagnostic["content_type"] == "array" and diagnostic["content_length"] == 1


def test_concurrent_recommendation_logs_correlate_with_saved_requests(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="middle_platform.alliance_recall.recommendation")
    harness = Harness(tmp_path, candidates=[candidate()])
    barrier = threading.Barrier(2)

    def request(method, path, body):
        capacity = json.loads(body["messages"][1]["content"])["filters"]["capacity"]
        if "上次未通过校验" not in body["messages"][0]["content"]:
            barrier.wait(timeout=5)
        if capacity == "256G":
            return {"choices": [{"finish_reason": "length", "message": {"content": ""}}]}
        return completion(RECOMMENDED)

    harness.recall.endpoint.request = request
    demands = [harness.demand(harness.source_event(message_id=capacity)["event_id"], demand_id=capacity,
                              filters={"model": "iPhone 15 Pro", "capacity": capacity})
               for capacity in ("256G", "512G")]
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(harness.recall.check, demand, ROUTE) for demand in demands]
        records = [future.result(timeout=10) for future in futures]
    diagnostics = recommendation_logs(caplog)
    assert len(diagnostics) == 2
    assert {item["request_ref"]: item["status"] for item in diagnostics} == {
        records[0]["request_token"][:16]: "invalid_response", records[1]["request_token"][:16]: "recommended"}


def test_refresh_active_skips_paused_and_unrouted_demands(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    harness.demand(demand_id="active")
    harness.demand(demand_id="paused", paused=True)
    checked = harness.recall.refresh_active()
    assert checked == 1
    assert harness.recall.record("active")["state"] == "matched"
    assert harness.recall.record("paused") is None


def test_send_due_submits_once_per_condition_version(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    sent = harness.recall.send_due()
    assert sent == 1
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "submitted"
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert action["operation"] == "native_quote"
    assert action["mention_member_ids"] == []
    assert action["text"] == harness.recall.record("demand-1")["text"] + harness.link
    assert harness.service.backend.product_link.call_count == 1
    assert harness.recall.send_due() == 0


def test_dispatch_verification_uses_one_scoped_group_catalog(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    entries = []

    @contextmanager
    def catalog_context(*, fresh=False):
        entries.append(fresh)
        yield

    harness.service.group_whitelist.catalog_context = catalog_context
    harness.recall._verify_dispatch(record)
    assert entries == [True]


def test_send_due_passes_recommendation_order_into_collection(tmp_path):
    recommended = json.dumps({"selected": [1, 0], "text": "两款推荐", "reason": "按贴合度排序"},
                             ensure_ascii=False)
    harness = Harness(tmp_path, candidates=[candidate("2001"), candidate("2002")],
                      recommendation=[completion(recommended)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    call = harness.service.backend.product_link.call_args
    assert call.args == (["2002", "2001"], "buyer")
    assert [item["id"] for item in call.kwargs["expected_items"]] == ["2002", "2001"]


def test_send_due_blocked_when_collection_link_unavailable(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    harness.service.backend.product_link.side_effect = IntegrationUnavailable("分享参数不合法")
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "blocked" and plan["reason"].startswith("product_link_unavailable")


def test_send_due_reuses_cached_collection_link(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    harness.store.put(CHECK_KIND, "demand-1",
                      {**record, "collection": {"item_ids": ["2001"], "trade_group": record["trade_group"],
                                                "link": "#小程序://侠客汇/CACHED"}},
                      expected_version=record["_version"])
    assert harness.recall.send_due() == 1
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert action["text"].endswith("#小程序://侠客汇/CACHED")
    assert harness.service.backend.product_link.call_count == 0
    assert harness.service.backend.verify_product_link.call_count == 1


@pytest.mark.parametrize("scope", [None, {**GROUP, "group_id": "unrelated"}, {**GROUP, "epoch_id": "old"}])
def test_collection_with_missing_or_wrong_group_cannot_be_reused(tmp_path, scope):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    demand = harness.demand(harness.source_event()["event_id"])
    record = harness.recall.check(demand, ROUTE)
    cached = {"item_ids": ["2001"], "collection_id": "old", "link": "#小程序://侠客汇/OLD", "trade_group": scope}
    harness.store.put(CHECK_KIND, demand["id"], {**record, "collection": cached})
    assert harness.recall.send_due() == 1
    assert harness.service.backend.product_link.call_args.kwargs["collection_id"] is None
    assert harness.recall.outbound.channel.calls[0]["text"].endswith(harness.link)


def test_send_due_blocked_without_group_demand_toggle_never_replays_on_reactivation(tmp_path):
    harness = Harness(tmp_path, sending=False, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 0
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "blocked" and plan["reason"] == "group_demand_reply_disabled"
    harness.gate["sending"] = True
    harness.service.group_whitelist.demand_reply_current.return_value = False
    harness.clock.advance(30)
    assert harness.recall.send_due() == 0
    assert not harness.recall.outbound.channel.calls
    harness.service.backend.product_link.assert_not_called()


def test_send_due_blocked_when_send_disabled(tmp_path):
    harness = Harness(tmp_path, send_enabled=False, candidates=[candidate()], recommendation=[{"choices": []}] * 2)
    event = harness.source_event()
    harness.recall.check(harness.demand(event["event_id"]), ROUTE)
    assert harness.recall.send_due() == 0
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "blocked" and plan["reason"] == "automatic_send_disabled"


def test_send_due_silent_outside_work_window(tmp_path):
    harness = Harness(tmp_path, work=("09:00", "10:00"), candidates=[candidate()], recommendation=[{"choices": []}] * 2)
    event = harness.source_event()
    harness.recall.check(harness.demand(event["event_id"]), ROUTE)
    assert harness.recall.send_due() == 0
    assert harness.store.get(REPLY_KIND, "demand-1")["reason"] == "silent_outside_work_window"


def test_check_resolves_demand_source_from_batch_when_rule_source_missing(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event()
    harness.batch(event)
    demand = harness.demand(source="", demand_id="demand-batch",
                            extra={"last_batch_id": "batch-1", "source_batch_ids": ["batch-1"]})
    record = harness.recall.check(demand, ROUTE)
    assert record["source_event_id"] == event["event_id"]
    assert harness.recall.send_due() == 1
    plan = harness.store.get(REPLY_KIND, "demand-batch")
    assert plan["status"] == "submitted"


def test_check_source_uses_mapped_merchant_batch_without_sender_suffix(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(sender="1688857769606590")
    harness.batch(event, merchant_id="q13-test-merchant-41f007")
    demand = harness.demand(source="", demand_id="demand-mapped", extra={
        "last_batch_id": "batch-1", "source_batch_ids": ["batch-1"],
        "merchant_id": "q13-test-merchant-41f007"})
    record = harness.recall.check(demand, ROUTE)
    assert record["source_event_id"] == event["event_id"]


def test_check_source_matches_sender_for_native_merchant(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(sender="7881303510004411")
    harness.batch(event, merchant_id="native-merchant:R:alliance-group:7881303510004411")
    demand = harness.demand(source="", demand_id="demand-native", extra={
        "last_batch_id": "batch-1", "source_batch_ids": ["batch-1"],
        "merchant_id": "native-merchant:R:alliance-group:7881303510004411"})
    record = harness.recall.check(demand, ROUTE)
    assert record["source_event_id"] == event["event_id"]


def test_check_source_skips_batch_from_other_merchant(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(sender="buyer")
    harness.batch(event, merchant_id="other-merchant")
    demand = harness.demand(source="", demand_id="demand-other", extra={
        "last_batch_id": "batch-1", "source_batch_ids": ["batch-1"], "merchant_id": "buyer"})
    record = harness.recall.check(demand, ROUTE)
    assert record["source_event_id"] == ""


def test_send_due_records_blocked_reason_without_demand_source(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    demand = harness.demand(source="", demand_id="demand-source-missing")
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 0
    plan = harness.store.get(REPLY_KIND, "demand-source-missing")
    assert plan["status"] == "blocked" and plan["reason"] == "demand_source_unavailable"


def test_record_missing_until_checked(tmp_path):
    harness = Harness(tmp_path)
    assert harness.recall.record("demand-1") is None


def test_reply_echoes_normalized_brand_model_memory_color(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    demand = harness.demand(harness.source_event()["event_id"], filters={"brand": "apple", "model": "15pro", "memory": "256g", "color": "白色"})
    record = harness.recall.check(demand, ROUTE)
    assert record["text"] == "已按 苹果 15 Pro 256G 白色，为您找到 1 台，点合集看全部："


@pytest.mark.parametrize("found", [True, False])
def test_inferred_model_echoes_canonical_name_and_remention_instructions_once(tmp_path, found):
    harness = Harness(tmp_path, candidates=[candidate()] if found else [], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(text="找Flod8U 256 4000")
    batch = harness.batch(event)
    harness.store.put("batch", batch["id"], {**batch, "recognition": {"purchase_intake": {"model_inferred": True}}})
    filters = {"brand": "三星", "model": "三星 Galaxy Z Fold8 Ultra", "capacity": "256G", "price_max": 4000}
    demand = harness.demand(event["event_id"], filters=filters, extra={"last_batch_id": batch["id"]})
    record = harness.recall.check(demand, ROUTE)
    assert record["text"].startswith("已按 三星 Galaxy Z Fold8 Ultra 256G 4000元以内，")
    assert record["text"].count("重新 @小助手") == 1
    assert harness.recall.send_due() == 1 and harness.recall.send_due() == 0
    action, = harness.recall.outbound.channel.calls
    if found:
        assert action["text"].endswith("点合集看全部：" + harness.link)
    else:
        assert "暂时没找到符合的" in action["text"] and harness.link not in action["text"]


def test_reply_count_matches_selected_products(tmp_path):
    recommended = json.dumps({"selected": [1, 0], "text": "两款推荐", "reason": "按贴合度排序"},
                              ensure_ascii=False)
    harness = Harness(tmp_path, candidates=[candidate("2001"), candidate("2002")],
                      recommendation=[completion(recommended)])
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    assert record["text"] == "已按 15 Pro 256G，为您找到 2 台，点合集看全部："


def test_reply_uses_original_first_line_when_conditions_absent(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(text="收一台 iPhone 15 Pro 256G 白色\n第二行", at_assistant=False,
                                 extra_content={"mentions": [ROUTE["account_id"]]})
    demand = harness.demand(event["event_id"], filters={"condition": "充新"})
    record = harness.recall.check(demand, ROUTE)
    assert record["text"] == "已按 收一台 iPhone 15 Pro 256G 白色，为您找到 1 台，点合集看全部："


def test_max_picks_defaults_to_fifteen(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    assert harness.recall.max_picks == 15
    assert AllianceDemandRecall(harness.service, harness.pool, max_picks=15).max_picks == 15
    with pytest.raises(ValueError):
        AllianceDemandRecall(harness.service, harness.pool, max_picks=16)


def test_oversized_model_selection_falls_back_to_fifteen(tmp_path):
    recommended = json.dumps({"selected": list(range(16)), "text": "x", "reason": "y"}, ensure_ascii=False)
    harness = Harness(tmp_path, candidates=[candidate(str(3000 + index)) for index in range(16)],
                      recommendation=[completion(recommended)] * 2)
    record = harness.recall.check(harness.demand(harness.source_event()["event_id"]), ROUTE)
    assert record["recommendation"]["status"] == "invalid_response"
    assert len(record["recommendation"]["selected"]) == 15
    assert record["text"] == "已按 15 Pro 256G，为您找到 15 台，点合集看全部："


def test_send_due_sends_no_match_reply(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "empty" and record["assistant_mentioned"] is True
    assert harness.recall.send_due() == 1
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "submitted"
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert action["text"] == "15 Pro 256G，本群这批暂时没找到符合的，晚点可以再查。"
    assert record["feedback"]["source"] == "contextual_fallback"
    assert harness.service.backend.product_link.call_count == 0
    assert harness.recall.send_due() == 0


def test_send_due_blocked_without_assistant_mention(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(at_assistant=False)
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 0
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "blocked" and plan["reason"] == "assistant_not_mentioned"


def test_at_everyone_does_not_trigger_reply(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(text="@所有人 求购 iPhone 15 Pro 256G 一台", at_assistant=False)
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 0
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "blocked" and plan["reason"] == "assistant_not_mentioned"


def test_assistant_mention_detected_from_structured_mentions(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(at_assistant=False,
                                 extra_content={"mentions": [{"user_id": ROUTE["account_id"],
                                                              "nickname": "侠客联盟-AI小助手"}]})
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    assert record["assistant_mentioned"] is True
    assert harness.recall.send_due() == 1


@pytest.mark.parametrize(("reply_text", "expected_mention"), [
    ("我私信您解答", False),
    ("@侠客联盟-AI小助手\u2005请查求购", True),
])
def test_quoted_assistant_mention_only_triggers_from_reply_body(tmp_path, reply_text, expected_mention):
    harness = Harness(tmp_path, candidates=[])
    quoted_message = ('[引用消息] "大拿：\n@侠客联盟-AI小助手\u2005您好，'
                      '我这边别人不能支付是什么情况"\n------\n')
    event = harness.source_event(at_assistant=False,
                                 text=quoted_message + reply_text,
                                 extra_content={"mentions": []})
    demand = harness.demand(event["event_id"], filters={}, extra={"guide_reply": True})

    record = harness.recall.check(demand, ROUTE)

    assert record["assistant_mentioned"] is expected_mention
    assert harness.recall.send_due() == int(expected_mention)
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == ("submitted" if expected_mention else "blocked")


def test_send_due_distinguishes_partial_from_no_stock(tmp_path):
    harness = Harness(tmp_path, candidates=[], complete=False)
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "partial"
    assert harness.recall.send_due() == 1
    assert "暂时无法核实" in harness.recall.outbound.channel.calls[0]["text"]
    assert not harness.service.backend.product_link.called


def test_send_due_dispatches_all_due_records_without_five_cap(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    for index in range(7):
        event = harness.source_event(message_id=f"msg-{index}")
        harness.demand(event["event_id"], demand_id=f"demand-{index}")
    assert harness.recall.refresh_active() == 7
    assert harness.recall.send_due() == 7
    assert len(harness.recall.outbound.channel.calls) == 7


def test_refresh_active_checks_concurrently(tmp_path):
    class SlowPool(Pool):
        def __init__(self):
            self.active = 0
            self.peak = 0
            self.lock = threading.Lock()

        def status(self):
            return {"enabled": True, "available": True, "complete": True,
                    "total_rows": 0, "model_extracted": 0, "observed_at": 100.0, "last_error": ""}

        def matches(self, filters, *, limit=20, active_only=False, group_id=None):
            with self.lock:
                self.active += 1
                self.peak = max(self.peak, self.active)
            time.sleep(0.2)
            with self.lock:
                self.active -= 1
            return {"source": "alliance_onsale", "dataset_id": "alliance-onsale-v1", "available": True,
                    "complete": True, "observed_at": 100.0, "total_rows": 0, "candidates": []}

    harness = Harness(tmp_path, candidates=[])
    slow = SlowPool()
    harness.recall.pool = slow
    for index in range(4):
        harness.demand(demand_id=f"demand-{index}")
    assert harness.recall.refresh_active() == 4
    assert slow.peak >= 2


def test_send_limit_does_not_count_already_answered_sources(tmp_path):
    harness = Harness(tmp_path)
    for index in range(2):
        event = harness.source_event(message_id=f"request-{index}")
        demand = harness.demand(event["event_id"], demand_id=f"demand-{index}")
        harness.recall.check(demand, ROUTE)
    assert [harness.recall.send_due(limit=1) for _ in range(3)] == [1, 1, 0]
    assert {action["quote"]["message_id"] for action in harness.recall.outbound.channel.calls} == {"request-0", "request-1"}


def test_implicit_live_channel_is_not_used_for_alliance_replies(tmp_path):
    harness = Harness(tmp_path)
    channel = WeComExecChannel(transport=Mock(), client_for=Mock(), roster_reader=Mock(), merchant_for=Mock())
    harness.service.group_replies.outbound.channel = channel
    demand = harness.demand(harness.source_event()["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 0
    assert harness.store.get(REPLY_KIND, demand["id"])["reason"] == "alliance_transport_disabled"
    channel.transport.assert_not_called()


def test_send_due_dispatches_concurrently(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    state = {"active": 0, "peak": 0, "lock": threading.Lock()}

    def transport(client, command, data):
        with state["lock"]:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.2)
        with state["lock"]:
            state["active"] -= 1
        return {"code": "200", "type": command, "client": client, "data": {}}

    channel = WeComExecChannel(
        transport=transport,
        client_for=lambda route: 7,
        roster_reader=lambda route: {"route": dict(route), "members": [
            {"merchant_id": "buyer", "member_id": "buyer", "current": True,
             "verified": True, "mentionable": True}]},
        merchant_for=lambda route, member: "buyer")
    outbound = WeComGroupOutbound(harness.store, harness.clock, channel=channel,
                                  source_current=lambda event, sending=False: True)
    harness.service.group_replies.outbound = outbound
    harness.recall = AllianceDemandRecall(harness.service, harness.pool, outbound=outbound)
    for index in range(4):
        event = harness.source_event(message_id=f"msg-{index}")
        harness.demand(event["event_id"], demand_id=f"demand-{index}")
    assert harness.recall.refresh_active() == 4
    assert harness.recall.send_due() == 4
    assert state["peak"] >= 2


def test_check_recomputes_when_source_event_changes(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()],
                      recommendation=[completion(RECOMMENDED), completion(RECOMMENDED)])
    first = harness.source_event(message_id="msg-1", at_assistant=False)
    demand = harness.demand(first["event_id"], demand_id="demand-1")
    record = harness.recall.check(demand, ROUTE)
    assert record["source_event_id"] == first["event_id"]
    assert record["assistant_mentioned"] is False
    second = harness.source_event(message_id="msg-2", at_assistant=True)
    updated = harness.demand(second["event_id"], demand_id="demand-1")
    refreshed = harness.recall.check(updated, ROUTE)
    assert refreshed["source_event_id"] == second["event_id"]
    assert refreshed["assistant_mentioned"] is True
    assert refreshed["_version"] == record["_version"] + 1
    assert len(harness.model_calls) == 1


def test_send_due_retries_after_shortlink_recovers(tmp_path):
    harness = Harness(tmp_path, live=True, candidates=[candidate()],
                      recommendation=[completion(RECOMMENDED)])
    harness.service.backend.product_link.side_effect = [
        IntegrationUnavailable("短链接口登录态已过期（302 跳转 SSO），请重新扫码更新 Cookie"), harness.link]
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "blocked" and "短链接口登录态已过期" in plan["reason"]
    entries = harness.store.list(WeComGroupOutbound.kind)
    assert len(entries) == 1 and entries[0]["status"] == "not_sent"
    assert harness.recall.send_due() == 0
    harness.clock.advance(3)
    assert harness.recall.send_due() == 1
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "submitted"
    entries = harness.store.list(WeComGroupOutbound.kind)
    assert len(entries) == 1 and entries[0]["status"] == "submitted"
    assert entries[0].get("retries") == 1
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert action["text"].endswith(harness.link)
    assert harness.service.backend.product_link.call_count == 2


def test_check_prefers_assistant_mentioning_message_in_multi_event_batch(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    first = harness.source_event(message_id="msg-1", at_assistant=False, text="我想要一顿毒打")
    second = harness.source_event(message_id="msg-2", at_assistant=True, text="我要一台 iPhone 17 Pro 256G")
    harness.store.put("batch", "batch-1", {"group_id": ROUTE["group_id"],
                                           "events": [first, second], "state": "processed"})
    demand = harness.demand(source="", demand_id="demand-multi", extra={
        "last_batch_id": "batch-1", "source_batch_ids": ["batch-1"]})
    record = harness.recall.check(demand, ROUTE)
    assert record["source_event_id"] == second["event_id"]
    assert record["assistant_mentioned"] is True
    request, = harness.model_calls
    assert json.loads(request["messages"][1]["content"])["request_text"] == second["content"]["text"]
    assert harness.recall.send_due() == 1
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert "iPhone 17 Pro" in action["quote"]["text"]
    assert "我想要一顿毒打" not in action["quote"]["text"]


def test_ranking_only_includes_recognized_followups_of_the_same_buyer(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    original = harness.source_event(text="求购 iPhone 15 Pro 256G")
    detail = harness.source_event(message_id="supplement", text="成色好一点", at_assistant=False)
    unrelated = harness.source_event(message_id="chat", text="闲聊内容", at_assistant=False)
    stranger = harness.source_event(sender="other", message_id="different", text="另一位的要求", at_assistant=False)
    intake = {"status": "recognized", "request_message_ids": [event["event_id"] for event in (original, detail, stranger)]}
    harness.store.put("batch", "batch-1", {"events": [original, detail, unrelated, stranger], "state": "processed",
                                          "recognition": {"purchase_intake": intake}})
    harness.recall.check(harness.demand(original["event_id"], extra={"last_batch_id": "batch-1"}), ROUTE)
    request, = harness.model_calls
    assert json.loads(request["messages"][1]["content"])["request_text"] == original["content"]["text"] + "\n成色好一点"


def test_check_prefers_stored_intent_source_message_ids(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    first = harness.source_event(message_id="msg-1", at_assistant=True, text="我要一台 iPhone 15 Pro 256G")
    second = harness.source_event(message_id="msg-2", at_assistant=False, text="补充：颜色不限")
    harness.store.put("batch", "batch-1", {"group_id": ROUTE["group_id"],
                                           "events": [first, second], "state": "waiting"})
    demand = harness.demand(source="", demand_id="demand-pinned", extra={
        "last_batch_id": "batch-1", "source_batch_ids": ["batch-1"],
        "source_message_ids": [second["event_id"]]})
    record = harness.recall.check(demand, ROUTE)
    assert record["source_event_id"] == second["event_id"]
    assert record["assistant_mentioned"] is False


def test_model_declines_without_fabricating_picks_or_stock_out(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion('{"selected":[]}')])
    demand = harness.demand(harness.source_event()["event_id"])
    check = harness.recall.check(demand, ROUTE)
    assert check["recommendation"]["status"] == "declined"
    assert check["recommendation"]["selected"] == [] and check["state"] != "empty"
    assert harness.recall.send_due() == 1
    assert "推荐" in harness.recall.outbound.channel.calls[0]["text"]
    harness.service.backend.product_link.assert_not_called()


def test_missing_pinned_source_cannot_redirect_to_another_mention(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()])
    previous = harness.source_event(message_id="previous")
    current = harness.source_event(message_id="current")
    harness.batch(current)
    demand = harness.demand(source="", extra={"last_batch_id": "batch-1", "source_message_ids": [previous["event_id"]]})
    assert not harness.recall.check(demand, ROUTE)["source_event_id"]
    assert not due(harness) and harness.recall.send_due() == 0
    assert not harness.model_calls and not harness.recall.outbound.channel.calls


def test_non_mention_refresh_does_not_use_ai_or_send(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()])
    event = harness.source_event(at_assistant=False)
    record = harness.recall.check(harness.demand(event["event_id"]), ROUTE)
    assert record["candidates"] and not record["recommendation"] and not harness.model_calls
    assert harness.recall.send_due() == 0
    assert not harness.recall.outbound.channel.calls


@pytest.mark.parametrize("change", ["rule", "filters", "stock", "generation", "failed_refresh", "seller"])
def test_preflight_rechecks_even_cached_collection(tmp_path, change):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    demand = harness.demand(harness.source_event()["event_id"])
    record = harness.recall.check(demand, ROUTE)
    if change == "rule":
        record.pop("rule_version")
    elif change == "filters":
        harness.demand(demand["group_rule_source"], filters={"model": "iPhone 17"})
    elif change == "stock":
        harness.pool.candidates.clear()
    elif change == "generation":
        harness.pool.observed_at += 1
    elif change == "failed_refresh":
        harness.pool.fail = True
    else:
        harness.service.backend.verify_product_link.side_effect = IntegrationUnavailable("seller left")
    harness.store.put(CHECK_KIND, demand["id"], {**record, "collection": {"item_ids": ["2001"], "link": harness.link,
                                                                          "trade_group": record["trade_group"]}})
    harness.recall.send_due()
    assert not harness.recall.outbound.channel.calls
    harness.service.backend.product_link.assert_not_called()


def test_shortlink_retry_resumes_existing_collection_and_keeps_audit(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    demand = harness.demand(harness.source_event()["event_id"])
    harness.recall.check(demand, ROUTE)
    requests = []

    def link(items, viewer, **kwargs):
        requests.append(kwargs["request_key"])
        if len(requests) == 1:
            kwargs["on_created"]("812")
            raise IntegrationUnavailable("link timeout")
        assert kwargs["collection_id"] == "812"
        return harness.link

    harness.service.backend.product_link.side_effect = link
    assert harness.recall.send_due() == 1
    assert not harness.recall.outbound.channel.calls
    assert harness.recall.send_due() == 0
    harness.clock.advance(3)
    assert harness.recall.send_due() == 1
    assert len(requests) == 2 and requests[0] == requests[1]
    assert len(harness.recall.outbound.channel.calls) == 1
    harness.pool.observed_at += 1
    harness.pool.candidates.clear()
    harness.recall.check(demand, ROUTE)
    traces = harness.store.list("wecom_group_alliance_trace")
    assert len(traces) == 2
    assert traces[-1]["collection"]["item_ids"] == ["2001"]
    assert traces[-1]["filters"] == demand["filters"]
    assert {"recommend_ms", "match_ms", "link_ms", "outbound_ms"} <= traces[-1]["timings"].keys()


def test_immediate_pipeline_does_not_wait_for_slower_check_or_duplicate(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()])
    slow_started, release, sent = threading.Event(), threading.Event(), threading.Event()

    def request(method, path, body):
        payload = json.loads(body["messages"][1]["content"])
        if payload["filters"]["color"] == "白色":
            slow_started.set()
            assert release.wait(8)
        return completion(RECOMMENDED)

    def submit(action):
        if action["quote"]["message_id"] == "fast":
            sent.set()
        return {"action": action, "status": "submitted", "receipt_id": "offline-ok"}

    harness.recall.endpoint.request = request
    harness.recall.outbound.channel.respond = submit
    for name, color in [("slow", "白色"), ("fast", "黑色")]:
        event = harness.source_event(message_id=name)
        harness.batch(event, batch_id=name)
        harness.demand(event["event_id"], filters={"model": "15 Pro", "color": color}, demand_id=name,
                       extra={"last_batch_id": name})
    try:
        harness.recall.schedule_due(batch_id="slow")
        assert slow_started.wait(3)
        harness.recall.schedule_due(batch_id="fast")
        harness.recall.schedule_due()
        assert sent.wait(3)
        assert not release.is_set()
    finally:
        release.set()
        harness.recall._check_executor.shutdown(wait=True)
        harness.recall._send_executor.shutdown(wait=True)
    assert len(harness.recall.outbound.channel.calls) == 2
    assert harness.service.backend.product_link.call_count == 2


def due(harness, batch_id=None):
    return [key for key, _route in harness.recall._due_demands(batch_id, {ROUTE["group_id"]: ROUTE})]


def test_pending_snapshot_does_not_consume_request_before_new_stock_arrives(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    demand = harness.demand(harness.source_event()["event_id"])
    current = harness.pool.status
    harness.pool.status = lambda: {**current(), "pending_refresh": True, "available": False}
    waiting = harness.recall.check(demand, ROUTE)
    assert waiting["state"] == "pending_refresh" and not waiting["text"]
    assert not due(harness) and not harness.model_calls and harness.recall.send_due() == 0
    harness.clock.advance(2)
    harness.pool.status = current
    harness.pool.observed_at += 1
    assert due(harness) == [demand["id"]]
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "matched" and harness.recall.send_due() == 1
    assert not due(harness) and len(harness.recall.outbound.channel.calls) == 1


def test_snapshot_wait_is_bounded_and_does_not_claim_no_goods(tmp_path):
    harness = Harness(tmp_path)
    harness.pool.status = lambda: {"pending_refresh": True, "available": False, "observed_at": None}
    demand = harness.demand(harness.source_event()["event_id"])
    harness.recall.check(demand, ROUTE)
    assert not due(harness) and harness.recall.send_due() == 0
    harness.clock.advance(30)
    assert due(harness) == [demand["id"]]
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "unavailable" and "暂时不可用" in record["text"]
    assert harness.recall.send_due() == 1 and not due(harness)
    assert len(harness.recall.outbound.channel.calls) == 1


@pytest.mark.parametrize("flag", ["clarify_requested", "guide_reply", "system_unavailable"])
def test_snapshot_wait_never_blocks_non_stock_feedback(tmp_path, flag):
    harness = Harness(tmp_path)
    harness.pool.status = lambda: {"pending_refresh": True, "available": False, "observed_at": None}
    demand = harness.demand(harness.source_event()["event_id"], extra={flag: True, "filters": {}})
    assert due(harness) == [demand["id"]]
    assert harness.recall.check(demand, ROUTE)["text"]
    assert harness.recall.send_due() == 1 and not due(harness)


def test_recovered_snapshot_prevents_sending_outdated_failure_notice(tmp_path):
    harness = Harness(tmp_path, pool_fail=True)
    demand = harness.demand(harness.source_event()["event_id"])
    assert harness.recall.check(demand, ROUTE)["state"] == "unavailable"
    harness.pool.fail = False
    harness.pool.observed_at += 1
    harness.recall.send_due()
    assert not harness.recall.outbound.channel.calls


@pytest.mark.parametrize("state", ["waiting", "processing", "cancelled", "blocked", "missing", "paused"])
def test_pending_or_cancelled_batch_cannot_dispatch_even_with_an_existing_check(tmp_path, state):
    harness = Harness(tmp_path)
    event = harness.source_event()
    demand = harness.demand(event["event_id"], extra={"last_batch_id": "batch-1"})
    harness.recall.check(demand, ROUTE)
    if state != "missing":
        harness.store.put("batch", "batch-1", {"state": "processed" if state == "paused" else state,
                                                "human_paused": state == "paused", "events": [event]})
    assert not due(harness) and not due(harness, "batch-1")
    harness.recall.send_due()
    assert not harness.recall.outbound.channel.calls


@pytest.mark.parametrize("mode", ["clarify_requested", "guide_reply", "system_unavailable"])
def test_blocked_batch_allows_only_its_bounded_feedback(tmp_path, mode):
    harness = Harness(tmp_path, live=True)
    event = harness.source_event()
    harness.store.put("batch", "batch-1", {"state": "blocked", "events": [event]})
    demand = harness.demand(source="", extra={"last_batch_id": "batch-1", mode: True, "filters": {}})
    assert due(harness, "batch-1") == [demand["id"]]
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    assert not due(harness)
    assert len(harness.model_calls) == (0 if mode == "system_unavailable" else 1)
    harness.service.backend.product_link.assert_not_called()
    assert len(harness.recall.outbound.channel.calls) == 1


def test_due_skips_historical_recovery_and_duplicate_event_after_new_condition_or_demand(tmp_path):
    harness = Harness(tmp_path, live=True)
    old = harness.source_event(message_id="before-restart")
    harness.clock.advance(1001)
    harness.recall.live_since = harness.clock()
    harness.batch(old, batch_id="new-ingest")
    harness.demand(old["event_id"], demand_id="old", extra={"last_batch_id": "new-ingest"})
    recovered = {**harness.source_event(message_id="template"), "delivery_mode": "recovery", "event_id": "replay"}
    harness.store.finish_event("replay", recovered, {"accepted": True})
    harness.demand("replay", demand_id="recovered")
    fresh = harness.source_event(message_id="fresh")
    demand = harness.demand(fresh["event_id"])
    assert due(harness) == [demand["id"]]
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    harness.demand(fresh["event_id"], cv=2)
    harness.demand(fresh["event_id"], demand_id="duplicate")
    assert not due(harness)
    next_event = harness.source_event(message_id="next")
    updated = harness.demand(next_event["event_id"], cv=2)
    assert due(harness) == [updated["id"]]
    harness.recall.check(updated, ROUTE)
    assert harness.recall.send_due() == 1
    assert [action["quote"]["message_id"] for action in harness.recall.outbound.channel.calls] == ["fresh", "next"]


def test_preflight_retry_budget_survives_restart_and_is_scoped_to_one_event(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)] * 2)
    demand = harness.demand(harness.source_event()["event_id"])
    record = harness.recall.check(demand, ROUTE)
    harness.recall._verify_dispatch = Mock(side_effect=IntegrationUnavailable("offline"))
    for attempt in range(1, 4):
        assert due(harness) == [demand["id"]]
        assert harness.recall.send_due() == 1 and not harness.recall.send_due()
        reply = harness.store.get(REPLY_KIND, demand["id"])
        assert reply["attempts"] == attempt and reply["retryable"] == (attempt < 3)
        assert reply["retry_exhausted"] == (attempt == 3)
        harness.clock.advance(30)
    assert not due(harness) and not harness.recall.send_due() and not harness.recall._send_record(record, demand)
    assert len(harness.store.list(TRACE_KIND)) == 3
    harness.recall = AllianceDemandRecall(harness.service, harness.pool, endpoint=harness.recall.endpoint, model="offline")
    assert not due(harness) and not harness.recall.send_due()
    fresh = harness.demand(harness.source_event(message_id="next")["event_id"], cv=2)
    harness.recall.check(fresh, ROUTE)
    assert due(harness) == [fresh["id"]] and harness.recall.send_due() == 1
    assert harness.store.get(REPLY_KIND, demand["id"])["attempts"] == 1
    assert len(harness.recall.outbound.channel.calls) == 1


@pytest.mark.parametrize("retries,steps", [(6500, {}), (-1, {}), (None, {}), (0, None), (0, {"quote": "unknown"}),
                                           (0, {"quote": "submitted"}), (0, {"quote": "submitted", "mention": "not_sent"})])
def test_legacy_attempts_and_ambiguous_partial_receipts_do_not_reopen(tmp_path, retries, steps):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    source_id = harness.source_event()["event_id"]
    demand = harness.demand(source_id)
    record = harness.recall.check(demand, ROUTE)
    key = harness.recall._action_key(ROUTE, source_id)
    harness.store.put(WeComGroupOutbound.kind, key, {"status": "not_sent", "retries": retries, "steps": steps})
    assert not due(harness) and not harness.recall.send_due()
    assert not harness.recall._start(record, demand)
    assert not harness.store.list(TRACE_KIND) and not harness.recall.outbound.channel.calls


def test_due_retries_only_before_transport_and_sends_one_link_failure_notice(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    harness.service.backend.product_link.side_effect = IntegrationUnavailable("timeout")
    demand = harness.demand(harness.source_event()["event_id"])
    for wait in (3, 10):
        assert due(harness) == [demand["id"]]
        harness.recall.check(demand, ROUTE)
        harness.recall.send_due()
        assert not harness.recall.outbound.channel.calls
        harness.clock.advance(wait - 1)
        assert not due(harness)
        harness.clock.advance(1)
    assert due(harness) == [demand["id"]]
    harness.recall.send_due()
    harness.clock.advance(3600)
    assert not due(harness)
    action, = harness.recall.outbound.channel.calls
    assert action["text"] == LINK_REPLY_TEXT
    assert len(harness.model_calls) == 1
    assert [trace["status"] for trace in harness.store.list(TRACE_KIND)] == ["blocked", "blocked", "submitted"]
    assert harness.service.backend.product_link.call_count == 3
    harness.recall = AllianceDemandRecall(harness.service, harness.pool, endpoint=harness.recall.endpoint, model="offline")
    assert not due(harness) and not harness.recall.send_due()
