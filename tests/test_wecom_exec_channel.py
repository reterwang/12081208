"""Weiling ExecCommand loopback channel contract tests."""

import pytest
from unittest.mock import Mock

from middle_platform.store import TradeStore
from middle_platform.alliance_recall import AllianceDemandRecall, REPLY_KIND
from middle_platform.alliance_weiling import alliance_outbound
from tests.test_alliance_recall import Harness, ROUTE as DEMAND_ROUTE, candidate, completion, RECOMMENDED
from middle_platform.wecom_group_outbound import (
    NATIVE_MENTION, NATIVE_MENTION_AND_QUOTE, NATIVE_QUOTE,
    WeComExecChannel, WeComGroupOutbound,
)


ROUTE = {"scope": "exec-test", "account_id": "robot-account", "binding_id": "robot-binding",
         "group_id": "R:exec-group"}


def action(key="reply-1", operation=NATIVE_MENTION_AND_QUOTE, mention_ids=("buyer-1",),
           text="推荐：iPhone 15 Pro 256G ¥2800"):
    return {"action_key": key, "route": dict(ROUTE), "operation": operation,
            "mention_member_ids": list(mention_ids),
            "quote": {"event_id": "quote-event", "message_id": "message-1",
                      "sender_id": "buyer-1", "text": "求购 iPhone 15 Pro 256G 一台"},
            "text": text}


def make_channel(transport, *, client=7, roster=None, merchants=None, client_for=None,
                 mention_text="请查看上面的回复。"):
    calls = []

    def recording_transport(client_id, command_type, data):
        calls.append((client_id, command_type, data))
        if transport is None:
            return {"code": 200}
        return transport(client_id, command_type, data)

    proof = roster if roster is not None else {"route": dict(ROUTE), "members": [
        {"member_id": "buyer-1", "current": True, "verified": True},
        {"member_id": "buyer-2", "current": True, "verified": True},
        {"member_id": "left", "current": False, "verified": True},
        {"member_id": "unverified", "current": True, "verified": False},
    ]}
    mapping = merchants if merchants is not None else {"buyer-1": "merchant-1", "buyer-2": "merchant-2"}
    channel = WeComExecChannel(
        transport=recording_transport,
        client_for=client_for if client_for is not None else lambda route: client,
        roster_reader=lambda route: proof,
        merchant_for=lambda route, member_id: mapping.get(member_id, ""),
        mention_text=mention_text)
    return channel, calls


def test_capabilities_advertises_native_operations():
    channel, _ = make_channel(None)
    proof = channel.capabilities(ROUTE)
    assert proof["route"] == ROUTE
    assert set(proof["operations"]) == {NATIVE_QUOTE, NATIVE_MENTION_AND_QUOTE, NATIVE_MENTION}


def test_roster_maps_verified_current_members_to_merchants():
    channel, _ = make_channel(None)
    proof = channel.roster(ROUTE)
    assert proof["route"] == ROUTE
    assert proof["members"] == [
        {"member_id": "buyer-1", "merchant_id": "merchant-1", "current": True, "verified": True,
         "mentionable": True},
        {"member_id": "buyer-2", "merchant_id": "merchant-2", "current": True, "verified": True,
         "mentionable": True},
    ]


def test_roster_skips_members_without_approved_merchant_mapping():
    channel, _ = make_channel(None, merchants={"buyer-1": "merchant-1"})
    proof = channel.roster(ROUTE)
    assert [member["member_id"] for member in proof["members"]] == ["buyer-1"]


def test_submit_mention_and_quote_sends_quote_then_mention():
    channel, calls = make_channel(None)
    receipt = channel.submit(action())
    assert receipt["status"] == "submitted" and receipt["receipt_id"] == "wecom:reply-1"
    assert calls == [
        (7, 11068, {"conversation_id": ROUTE["group_id"], "message_id": "message-1",
                    "text": "推荐：iPhone 15 Pro 256G ¥2800"}),
        (7, 11069, {"conversation_id": ROUTE["group_id"], "content": "请查看上面的回复。",
                    "at_list": ["buyer-1"]}),
    ]


def test_submit_quote_only_sends_one_quote_command():
    channel, calls = make_channel(None)
    receipt = channel.submit(action(operation=NATIVE_QUOTE, mention_ids=()))
    assert receipt["status"] == "submitted"
    assert calls == [(7, 11068, {"conversation_id": ROUTE["group_id"], "message_id": "message-1",
                                 "text": "推荐：iPhone 15 Pro 256G ¥2800"})]


def test_submit_mention_only_sends_text_with_at_list():
    channel, calls = make_channel(None)
    receipt = channel.submit(action(operation=NATIVE_MENTION, text="请核对商品。"))
    assert receipt["status"] == "submitted"
    assert calls == [(7, 11069, {"conversation_id": ROUTE["group_id"], "content": "请核对商品。",
                                 "at_list": ["buyer-1"]})]


def test_submit_transport_failure_preserves_unknown_submission():
    def failing(client_id, command_type, data):
        raise RuntimeError("vendor unavailable")

    channel, _ = make_channel(failing)
    receipt = channel.submit(action())
    assert receipt["status"] == "unknown" and receipt["steps"] == {"quote": "unknown"}
    assert receipt["action"] == action()


def test_uncertain_mention_keeps_submitted_quote():
    channel, calls = make_channel(lambda client, command, data: {"code": 200 if command == 11068 else 403})
    receipt = channel.submit(action())
    assert receipt["status"] == "partial"
    assert receipt["steps"] == {"quote": "submitted", "mention": "unknown"}
    assert len(calls) == 2


@pytest.mark.parametrize("response", [{}, {"code": 403}, {"code": 200, "data": {"success": False}},
                                      {"code": 200, "data": {"error": "blocked"}},
                                      {"code": 200, "data": {"error_code": 1}},
                                      {"code": 200, "data": []}])
def test_unverified_quote_never_triggers_mention(response):
    channel, calls = make_channel(lambda *args: response)
    assert channel.submit(action())["status"] == "unknown"
    assert len(calls) == 1


@pytest.mark.parametrize("response", [{"code": 200}, {"code": "200"},
                                      {"code": 200, "client": 1}, {"code": 200, "type": 11069},
                                      {"code": 200, "data": {"code": 0}},
                                      {"code": 200, "data": {"code": "200"}}])
def test_submit_accepts_loopback_receipt_without_type_client_echo(response):
    channel, _ = make_channel(lambda *args: response)
    receipt = channel.submit(action())
    assert receipt["status"] == "submitted"
    assert receipt["steps"] == {"quote": "submitted", "mention": "submitted"}


@pytest.mark.parametrize("response", [{"code": 403, "type": 11035, "client": 7}, {"code": 200, "client": 99},
                                      {"code": 200, "type": 11068},
                                      {"code": 200, "type": 11035, "client": 7, "data": {"success": False}}])
def test_identity_submission_still_requires_type_and_client_echo(response):
    assert WeComExecChannel._identity_submitted(response, 7, 11035) is False


def test_identity_submission_accepts_echoing_profile():
    response = {"code": 200, "type": 11035, "client": 7, "data": {"user_id": "robot-account"}}
    assert WeComExecChannel._identity_submitted(response, 7, 11035) is True


def test_submit_client_resolution_failure_returns_failed_receipt():
    def no_client(route):
        raise RuntimeError("client unavailable")

    channel, calls = make_channel(None, client_for=no_client)
    receipt = channel.submit(action())
    assert receipt["status"] == "failed"
    assert calls == []


def test_group_outbound_accepts_exec_channel_and_records_submission(tmp_path):
    store = TradeStore(str(tmp_path / "trade.sqlite3"), ROUTE["scope"])
    channel, calls = make_channel(None)
    outbound = WeComGroupOutbound(store, store.clock, channel)
    key = "reply-1"
    result = outbound.attempt(key, {"route": dict(ROUTE)}, lambda: (action(key), None))
    assert result["status"] == "submitted"
    assert calls and calls[0][1] == 11068
    saved = store.get(outbound.kind, key)
    assert saved["receipt_id"] == "wecom:" + key and saved["status"] == "submitted"


def test_group_outbound_still_rejects_unknown_channel_types(tmp_path):
    store = TradeStore(str(tmp_path / "trade.sqlite3"), ROUTE["scope"])
    with pytest.raises(ValueError):
        WeComGroupOutbound(store, store.clock, object())


@pytest.mark.parametrize("scenario", ["enabled", "closed", "switched_account", "prior_to_start", "pause_after_quote"])
def test_alliance_reply_uses_only_current_group_and_client(tmp_path, scenario):
    harness = Harness(tmp_path, candidates=[candidate()], sending=scenario != "closed")
    service = harness.service
    service.backend.resolve_member.return_value = {"approved": True, "merchant_id": "buyer"}
    service.wecom_source_current.return_value = True
    directory = Mock()
    url = "http://127.0.0.1:8060/api/client/ExecCommand"
    directory.read_registry.return_value = {"client_id": "7", "state": "active", "endpoint": url,
        "binding_id": DEMAND_ROUTE["binding_id"], "weling_user_id": DEMAND_ROUTE["account_id"]}
    directory.WeComMembers.return_value._members.return_value = [
        {"member_id": "buyer", "current": True, "verified": True}]
    commands = []

    def post(endpoint, payload, timeout):
        assert endpoint == url and payload["client"] == 7
        if payload["type"] == 11035:
            return {"code": 200, "data": {"user_id": "other" if scenario == "switched_account" else DEMAND_ROUTE["account_id"]}}
        commands.append(payload)
        if scenario == "pause_after_quote":
            harness.gate["sending"] = False
        return {"code": 200}

    directory.post_command.side_effect = post
    outbound = alliance_outbound(service, {"registry_db": "fixture.db", "endpoint": url}, directory=directory)
    model = Mock()
    model.request.return_value = completion(RECOMMENDED)
    recall = AllianceDemandRecall(service, harness.pool, outbound=outbound, endpoint=model, model="fixture")
    event = harness.source_event()
    if scenario == "prior_to_start":
        recall.live_since = event["occurred_at"] + 1
    else:
        recall.live_since = event["occurred_at"] - 1
    record = recall.check(harness.demand(event["event_id"]), DEMAND_ROUTE)
    recall.send_due()
    recall.send_due()
    if scenario in ("enabled", "pause_after_quote"):
        assert [command["type"] for command in commands] == ([11068, 11069] if scenario == "enabled" else [11068])
        assert commands[0]["data"] == {"conversation_id": DEMAND_ROUTE["group_id"], "message_id": event["message_id"],
                                       "text": record["text"] + harness.link}
        reply = harness.store.get(REPLY_KIND, "demand-1")
        assert reply["status"] == ("submitted" if scenario == "enabled" else "partial")
    else:
        assert commands == []


@pytest.mark.parametrize("mention_text", ["", "  ", "x" * 201, 42])
def test_exec_channel_validates_mention_text(mention_text):
    with pytest.raises(ValueError):
        WeComExecChannel(transport=lambda *args: {}, client_for=lambda route: 7,
                         roster_reader=lambda route: {"route": dict(ROUTE), "members": []},
                         merchant_for=lambda route, member_id: "", mention_text=mention_text)
