"""Offline unit coverage for demand-side alliance recall and recommendation."""

import json
import threading
import time
from unittest.mock import Mock

import pytest

from middle_platform.alliance_recall import (CHECK_KIND, CLARIFY_REPLY_TEXT, GUIDE_REPLY_TEXT, REPLY_KIND,
                                             AllianceDemandRecall)
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.store import TradeStore
from middle_platform.wecom_group_outbound import OfflineWeComChannel, WeComExecChannel, WeComGroupOutbound
from middle_platform.wecom_group_rules import route_key
from tests.test_trade_business import Clock


ROUTE = {"scope": "alliance-recall-test", "account_id": "account-1", "binding_id": "binding-1",
         "group_id": "R:alliance-group"}


class Pool:
    def __init__(self, candidates=None, observed_at=100.0, complete=True, fail=False):
        self.candidates = candidates if candidates is not None else []
        self.observed_at = observed_at
        self.complete = complete
        self.fail = fail

    def status(self):
        return {"enabled": True, "available": True, "complete": self.complete,
                "total_rows": 1, "model_extracted": 0, "observed_at": self.observed_at, "last_error": ""}

    def matches(self, filters, *, limit=20, active_only=False):
        self.last_active_only = active_only
        if self.fail:
            raise IntegrationUnavailable("pool unavailable")
        return {"source": "alliance_onsale", "dataset_id": "alliance-onsale-v1", "available": True,
                "complete": self.complete, "observed_at": self.observed_at, "total_rows": 1,
                "candidates": self.candidates[:limit]}


def candidate(commodity_id="2001", title="iPhone 15 Pro 256G 黑色 靓机", price=2800.0):
    return {"id": commodity_id, "seller_uid": "77", "price": price, "title": title, "matched_fields": {}}


def endpoint(answers):
    calls = []

    def request(method, path, body):
        calls.append(body)
        if not answers:
            raise AssertionError("unexpected extra recommendation call")
        return answers.pop(0)

    transport = type("Transport", (), {"request": staticmethod(request)})()
    return transport, calls


def completion(content):
    return {"choices": [{"message": {"content": content}}]}


class Harness:
    def __init__(self, tmp_path, *, sending=True, send_enabled=True, work=("00:00", "24:00"),
                 candidates=None, observed_at=100.0, complete=True, pool_fail=False,
                 recommendation=None, model="deepseek-v4-flash", link="#小程序://侠客汇/TEST",
                 live=False):
        self.clock = Clock()
        self.store = TradeStore(str(tmp_path / "trade.sqlite3"), ROUTE["scope"], clock=self.clock)
        self.gate = {"sending": sending}
        whitelist = Mock()
        whitelist.managed = True
        whitelist.routes.return_value = {route_key(ROUTE): dict(ROUTE)}
        whitelist.permit.side_effect = lambda route, sending=False: self.gate["sending"] if sending else True
        settings = Mock()
        settings.send_enabled = send_enabled
        group_rules = Mock()
        group_rules._settings.return_value = {"work_start": work[0], "work_end": work[1]}
        channel = OfflineWeComChannel(
            lambda route: {"route": dict(ROUTE), "operations": ["native_mention_and_quote", "native_quote"]},
            lambda route: {"route": dict(ROUTE), "members": [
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
                     at_assistant=True, extra_content=None):
        event_id = wecom_event_id(ROUTE["binding_id"], ROUTE["account_id"], ROUTE["group_id"], message_id)
        content = {"text": ("@侠客联盟-AI小助手 " + text) if at_assistant else text}
        if extra_content:
            content.update(extra_content)
        event = {**ROUTE, "event_id": event_id, "message_id": message_id, "sender_id": sender,
                 "occurred_at": self.clock.now + 1000, "type": "wechat.message", "direction": "in",
                 "conversation_id": ROUTE["group_id"], "content": content}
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
        body = {"group_id": ROUTE["group_id"], "events": [event], "state": "waiting"}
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
    assert len(harness.model_calls) == 0


def test_check_guide_reply_when_not_a_purchase(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    event = harness.source_event()
    demand = harness.demand(event["event_id"], filters={}, extra={"guide_reply": True})
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "guide"
    assert record["text"] == GUIDE_REPLY_TEXT
    assert record["candidates"] == [] and record["recommendation"] is None
    assert len(harness.model_calls) == 0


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


def test_check_preserves_cached_collection_on_pool_refresh(tmp_path):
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
    assert refreshed["collection"] == collection


def test_model_failure_falls_back_to_top_candidates(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[{"choices": []}])
    record = harness.recall.check(harness.demand(), ROUTE)
    assert record["state"] == "matched"
    assert record["recommendation"]["selected"][0]["id"] == "2001"
    assert record["text"] == "已按 15 Pro 256G，为您找到 1 台，点合集看全部："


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
    assert action["operation"] == "native_mention_and_quote"
    assert action["text"] == harness.recall.record("demand-1")["text"] + harness.link
    assert harness.service.backend.product_link.call_count == 1
    assert harness.recall.send_due() == 0


def test_send_due_passes_recommendation_order_into_collection(tmp_path):
    recommended = json.dumps({"selected": [1, 0], "text": "两款推荐", "reason": "按贴合度排序"},
                             ensure_ascii=False)
    harness = Harness(tmp_path, candidates=[candidate("2001"), candidate("2002")],
                      recommendation=[completion(recommended)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 1
    harness.service.backend.product_link.assert_called_once_with(["2002", "2001"], "buyer")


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
                      {**record, "collection": {"item_ids": ["2001"], "link": "#小程序://侠客汇/CACHED"}},
                      expected_version=record["_version"])
    assert harness.recall.send_due() == 1
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert action["text"].endswith("#小程序://侠客汇/CACHED")
    assert harness.service.backend.product_link.call_count == 0


def test_send_due_blocked_without_group_outbound_toggle_then_retries(tmp_path):
    harness = Harness(tmp_path, sending=False, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    harness.recall.check(demand, ROUTE)
    assert harness.recall.send_due() == 0
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "blocked" and plan["reason"] == "group_outbound_disabled"
    harness.gate["sending"] = True
    assert harness.recall.send_due() == 1
    assert harness.store.get(REPLY_KIND, "demand-1")["status"] == "submitted"


def test_send_due_blocked_when_send_disabled(tmp_path):
    harness = Harness(tmp_path, send_enabled=False, candidates=[candidate()], recommendation=[{"choices": []}])
    event = harness.source_event()
    harness.recall.check(harness.demand(event["event_id"]), ROUTE)
    assert harness.recall.send_due() == 0
    plan = harness.store.get(REPLY_KIND, "demand-1")
    assert plan["status"] == "blocked" and plan["reason"] == "automatic_send_disabled"


def test_send_due_silent_outside_work_window(tmp_path):
    harness = Harness(tmp_path, work=("09:00", "10:00"), candidates=[candidate()], recommendation=[{"choices": []}])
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
    demand = harness.demand(filters={"brand": "apple", "model": "15pro", "memory": "256g", "color": "白色"})
    record = harness.recall.check(demand, ROUTE)
    assert record["text"] == "已按 苹果 15 Pro 256G 白色，为您找到 1 台，点合集看全部："


def test_reply_count_matches_selected_products(tmp_path):
    recommended = json.dumps({"selected": [1, 0], "text": "两款推荐", "reason": "按贴合度排序"},
                              ensure_ascii=False)
    harness = Harness(tmp_path, candidates=[candidate("2001"), candidate("2002")],
                      recommendation=[completion(recommended)])
    record = harness.recall.check(harness.demand(), ROUTE)
    assert record["text"] == "已按 15 Pro 256G，为您找到 2 台，点合集看全部："


def test_reply_uses_original_first_line_when_conditions_absent(tmp_path):
    harness = Harness(tmp_path, candidates=[candidate()], recommendation=[completion(RECOMMENDED)])
    event = harness.source_event(text="收一台 iPhone 15 Pro 256G 白色\n第二行", at_assistant=False)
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
                      recommendation=[completion(recommended)])
    record = harness.recall.check(harness.demand(), ROUTE)
    assert record["recommendation"]["reason"] == "model recommendation unavailable"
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
    assert action["text"] == "已按 15 Pro 256G，暂时没找到符合的"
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


def test_send_due_skips_partial_without_candidates(tmp_path):
    harness = Harness(tmp_path, candidates=[], complete=False)
    event = harness.source_event()
    demand = harness.demand(event["event_id"])
    record = harness.recall.check(demand, ROUTE)
    assert record["state"] == "partial"
    assert harness.recall.send_due() == 0


def test_send_due_dispatches_all_due_records_without_five_cap(tmp_path):
    harness = Harness(tmp_path, candidates=[])
    for index in range(7):
        event = harness.source_event(message_id=f"msg-{index}")
        harness.demand(event["event_id"], demand_id=f"demand-{index}")
    assert harness.recall.refresh_active() == 7
    assert harness.recall.send_due() == 7
    assert len(harness.recall.outbound.channel.calls) == 7


def test_refresh_active_checks_concurrently(tmp_path):
    class SlowPool:
        def __init__(self):
            self.active = 0
            self.peak = 0
            self.lock = threading.Lock()

        def status(self):
            return {"enabled": True, "available": True, "complete": True,
                    "total_rows": 0, "model_extracted": 0, "observed_at": 100.0, "last_error": ""}

        def matches(self, filters, *, limit=20, active_only=False):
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
    harness.recall.outbound = outbound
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
    assert len(harness.model_calls) == 2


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
                                           "events": [first, second], "state": "waiting"})
    demand = harness.demand(source="", demand_id="demand-multi", extra={
        "last_batch_id": "batch-1", "source_batch_ids": ["batch-1"]})
    record = harness.recall.check(demand, ROUTE)
    assert record["source_event_id"] == second["event_id"]
    assert record["assistant_mentioned"] is True
    assert harness.recall.send_due() == 1
    action = harness.service.group_replies.outbound.channel.calls[-1]
    assert "iPhone 17 Pro" in action["quote"]["text"]
    assert "我想要一顿毒打" not in action["quote"]["text"]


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
