"""Fallback reply mapping for unstructured or non-purchase @assistant messages."""

from unittest.mock import Mock

import pytest

from middle_platform.business import TradeService
from middle_platform.store import TradeStore
from tests.test_trade_business import Clock


@pytest.mark.parametrize("reason,expected", [
    ("model_unresolved", ("nomatch", "iPad 11")),
    ("model_option_unresolved", ("clarify", "")),
    ("version_not_in_model", ("clarify", "")),
    ("unsupported_conditions", ("clarify", "")),
    ("purchase_intent_unresolved", ("clarify", "")),
    ("invalid_text_batch", ("", "")),
    ("input_too_large", ("", "")),
    ("recognition_unavailable", ("", "")),
])
def test_purchase_fallback_maps_needs_review_reasons(reason, expected):
    intake = {"status": "needs_review", "reason": reason,
              "intent": {"model_name": "iPad 11", "filters": {}}}
    assert TradeService._purchase_fallback(intake) == expected


def test_purchase_fallback_model_unresolved_without_name_clarifies():
    intake = {"status": "needs_review", "reason": "model_unresolved",
              "intent": {"model_name": "", "filters": {}}}
    assert TradeService._purchase_fallback(intake) == ("clarify", "")


def test_purchase_fallback_model_unresolved_invalid_model_clarifies():
    intake = {"status": "needs_review", "reason": "model_unresolved",
              "intent": {"model_name": "  ", "filters": {}}}
    assert TradeService._purchase_fallback(intake) == ("clarify", "")


def test_fallback_demand_reserves_mode_flags(tmp_path):
    clock = Clock()
    store = TradeStore(str(tmp_path / "trade.sqlite3"), "fallback-scope", clock=clock)
    service = Mock(store=store, clock=clock)
    batch = {"id": "batch-1", "merchant_id": "merchant-1", "group_id": "R:g1",
             "conversation_id": "R:g1", "events": [{"event_id": "event-1"}]}
    clarify = TradeService._fallback_demand(service, batch, "event-1", mode="clarify")
    assert clarify["clarify_requested"] is True and clarify["filters"] == {}
    assert clarify["source_message_ids"] == ["event-1"] and clarify["last_batch_id"] == "batch-1"
    nomatch = TradeService._fallback_demand(service, dict(batch, id="batch-2"), "event-1", mode="nomatch",
                                            model_name="iPad 11")
    assert nomatch["filters"] == {"model": "iPad 11"}
    assert "clarify_requested" not in nomatch and "guide_reply" not in nomatch
    guide = TradeService._fallback_demand(service, dict(batch, id="batch-3"), "event-1", mode="guide")
    assert guide["guide_reply"] is True and guide["filters"] == {}


def test_assistant_source_uses_latest_mention_on_the_exact_route():
    whitelist = Mock()
    whitelist.managed = True
    route = {"group_id": "R:g1", "account_id": "receiver", "binding_id": "binding", "scope": "example"}
    whitelist.routes.return_value = {"route-1": route}
    service = object.__new__(TradeService)
    service.group_whitelist = whitelist
    event = {**route, "sender_id": "buyer", "direction": "in", "content": {"text": "在吗 @侠客联盟-AI小助手"}}
    batch = {"sender_id": "buyer", "group_id": "R:g1", "events": [
        {**event, "event_id": "first"},
        {**event, "event_id": "second", "content": {"mentions": [{"user_id": "receiver"}]}},
        {**event, "event_id": "other", "binding_id": "wrong"},
        {**event, "event_id": "last", "content": {"text": "没有 @", "mentions": []}},
    ]}
    assert service._assistant_source(batch) == "second"
    del batch["events"][1]
    assert service._assistant_source(batch) == "first"
    batch["events"] = [batch["events"][-1]]
    assert service._assistant_source(batch) is None
    assert service._assistant_source({**batch, "events": [{**event, "group_id": "R:other"}]}) is None
