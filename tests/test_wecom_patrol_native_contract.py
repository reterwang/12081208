"""Offline native patrol reminders target only the author of the quoted message."""

from types import SimpleNamespace

import pytest

from middle_platform.posting_compliance import wecom_event_id
from middle_platform.store import TradeStore
from middle_platform.wecom_group_outbound import (
    NATIVE_MENTION_AND_QUOTE, NATIVE_QUOTE, OfflineWeComChannel, WeComGroupOutbound,
)


def member(**values):
    return {"member_id": "sender-01", "current": True, "verified": True, "mentionable": True, **values}


@pytest.fixture
def contract(tmp_path):
    route = {"scope": "patrol-fixture", "account_id": "receiver", "binding_id": "binding", "group_id": "R:patrol"}
    quote = {"event_id": wecom_event_id("binding", "receiver", "R:patrol", "message-01"), "message_id": "message-01",
             "sender_id": "sender-01", "text": "  合成商品原帖\n未填写容量  "}
    capabilities = {"route": dict(route), "operations": [NATIVE_MENTION_AND_QUOTE]}
    roster = {"route": dict(route), "members": [member()]}
    channel = OfflineWeComChannel(lambda requested: capabilities, lambda requested: roster)
    store = TradeStore(tmp_path / "patrol.sqlite3", route["scope"])
    return SimpleNamespace(route=route, quote=quote, capabilities=capabilities, roster=roster, channel=channel,
                           outbound=WeComGroupOutbound(store, store.clock, channel))


def prepare(contract, **overrides):
    return contract.outbound.native_action(**{
        "key": "patrol-reminder", "route": contract.route, "quote": contract.quote,
        "text": "老板，这条商品帖不满足要求，请重新发送。", "sender": "sender-01", "mention": True, **overrides,
    })


def test_member_only_submits_one_original_quote_mention_and_body(contract):
    identity = {"route": contract.route}
    result = contract.outbound.attempt("patrol-reminder", identity, lambda: prepare(contract, member_only=True))
    replay = contract.outbound.attempt("patrol-reminder", identity, lambda: pytest.fail("must not prepare twice"))
    assert result == replay and result["status"] == "submitted"
    assert contract.channel.calls == [{"action_key": "patrol-reminder", "route": contract.route,
        "operation": NATIVE_MENTION_AND_QUOTE, "mention_member_ids": ["sender-01"],
        "quote": contract.quote, "text": "老板，这条商品帖不满足要求，请重新发送。"}]


@pytest.mark.parametrize("members", [[], [member(), member()], [member(current=False)],
    [member(mentionable=False)], [member(verified=False)], [member(member_id="another-member")], [None]])
def test_member_only_requires_one_current_verified_mentionable_author(contract, members):
    contract.roster["members"] = members
    assert prepare(contract, member_only=True) == (None, "current_member_unverified")
    assert not contract.channel.calls


def test_member_only_requires_roster_and_capability_from_the_exact_route(contract):
    contract.roster["route"]["binding_id"] = "other-binding"
    assert prepare(contract, member_only=True) == (None, "current_member_unverified")
    contract.roster["route"] = dict(contract.route)
    contract.capabilities["route"]["account_id"] = "other-account"
    assert prepare(contract, member_only=True) == (None, "native_capability_unverified")
    contract.capabilities.update(route=contract.route, operations=[NATIVE_QUOTE])
    assert prepare(contract, member_only=True) == (None, "native_capability_unverified")


@pytest.mark.parametrize("overrides", [
    {"mention": False}, {"mention": 1}, {"merchant": "merchant-01"}, {"sender": "another-member"},
    {"quote": None}, {"route": None}, {"key": None}, {"member_only": 1},
])
def test_member_only_rejects_malformed_or_different_author_action(contract, overrides):
    assert prepare(contract, **{"member_only": True, **overrides}) == (None, "native_action_unverified")


def test_member_only_rejects_quote_from_another_route(contract):
    contract.quote["event_id"] = wecom_event_id("other-binding", "receiver", "R:patrol", "message-01")
    assert prepare(contract, member_only=True) == (None, "native_action_unverified")


def test_default_mode_still_requires_merchant_mapping_and_can_target_a_different_sender(contract):
    assert prepare(contract) == (None, "current_member_unverified")
    contract.roster["members"] = [member(member_id="buyer-01", merchant_id="merchant-01")]
    assert prepare(contract, merchant="different-merchant", sender="buyer-01") == (None, "current_member_unverified")
    assert prepare(contract, merchant="merchant-01") == (None, "current_member_unverified")
    action, reason = prepare(contract, merchant="merchant-01", sender="buyer-01")
    assert reason is None and action["mention_member_ids"] == ["buyer-01"]
    assert action["quote"]["sender_id"] == "sender-01"


@pytest.mark.parametrize("changes, ignored", [(None, None), ({}, None), ({}, "wecom_group_not_active"),
    ({"sender_id": "someone-else"}, None), ({"message_id": "other-message"}, None), ({"binding_id": "other-binding"}, None),
    ({"conversation_id": "R:other"}, None), ({"direction": "out"}, None), ({"content": {"text": "different original"}}, None)])
def test_managed_native_submission_requires_a_matching_durable_quote(contract, changes, ignored):
    outbound = contract.outbound
    outbound.source_current = lambda event, *, sending: sending
    source = {**contract.route, **contract.quote, "type": "wechat.message", "direction": "in",
        "conversation_id": contract.route["group_id"], "content": {"text": contract.quote["text"]}}
    event_id = source["event_id"]
    if changes is not None:
        outbound.store.finish_event(event_id, {**source, **changes}, {"accepted": True, "ignored": ignored})

    result = outbound.attempt("patrol-reminder", {"route": contract.route, "source_event_id": event_id},
        lambda: prepare(contract, member_only=True))
    if changes == {} and ignored is None:
        assert result["status"] == "submitted" and len(contract.channel.calls) == 1
    else:
        assert (result["status"], result["reason"]) == ("not_sent", "native_source_not_authorized")
        assert contract.channel.calls == []


def test_fresh_native_quote_cannot_submit_for_a_revoked_purchase_source(contract):
    outbound = contract.outbound
    quote = {**contract.route, **contract.quote, "type": "wechat.message", "direction": "in",
        "conversation_id": contract.route["group_id"], "content": {"text": contract.quote["text"]}}
    purchase = {**quote, "event_id": wecom_event_id("binding", "receiver", "R:patrol", "purchase-message"),
        "message_id": "purchase-message", "sender_id": "buyer-01", "content": {"text": "合成求购"}}
    current = {quote["event_id"], purchase["event_id"]}
    outbound.source_current = lambda event, *, sending: event["event_id"] in current and sending
    for event in (quote, purchase):
        outbound.store.finish_event(event["event_id"], event, {"accepted": True})
    contract.roster["members"] = [member(member_id="buyer-01", merchant_id="merchant-01")]
    identity = {"route": contract.route, "purchase_event_id": purchase["event_id"], "target_event_id": quote["event_id"]}

    def revoke_during_preparation():
        action, reason = prepare(contract, merchant="merchant-01", sender="buyer-01")
        assert action and reason is None
        current.remove(purchase["event_id"])
        return action, reason

    result = outbound.attempt("patrol-reminder", identity, revoke_during_preparation)
    assert (result["status"], result["reason"]) == ("not_sent", "native_source_not_authorized")
    current.add(purchase["event_id"])
    assert outbound.attempt("patrol-reminder", identity, lambda: pytest.fail("cannot retry")) == result
    assert contract.channel.calls == []
