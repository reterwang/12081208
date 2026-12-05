"""Offline native patrol reminders target only the author of the quoted message."""

from types import SimpleNamespace
from dataclasses import replace
from copy import deepcopy
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest

from middle_platform.config import Settings
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.server import create_app
from middle_platform.store import TradeStore
from middle_platform.wecom_group_channel import ScrmWeComGroupChannel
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


CORRECTION_PURPOSE = "posting_publication_correction"
CORRECTION_TEXT = "老板，这条商品帖不满足我们的要求，请重新发送。"
CORRECTION_CONTRACT = {"source": "synthetic-correction-provider", "domain": "synthetic", "version": "correction-v1"}


@contextmanager
def correction_machine(route):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_arguments):
            return

        def respond(self, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            query = {field: values[0] for field, values in parse_qs(urlsplit(self.path).query).items()}
            assert query == {**route, "purpose": CORRECTION_PURPOSE, "operation": NATIVE_MENTION_AND_QUOTE}
            self.respond({"route": route, "operations": [NATIVE_MENTION_AND_QUOTE], "purposes": [CORRECTION_PURPOSE],
                "transport": "scrm_wecom_native", "contract": CORRECTION_CONTRACT, "receiver_visible": False})

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request)
            key = request["action"]["action_key"]
            self.respond({"request": request, "id": key, "action_key": key, "status": "submitted",
                "receipt_id": "synthetic-correction:" + key, "transport": "scrm_wecom_native",
                "contract": CORRECTION_CONTRACT, "receiver_visible": False, "reason": "native_quote_delivery_unverified"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(server.server_port), requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def correction_contract(contract, tmp_path):
    def proof(identity):
        return {"id": identity, "domain": "synthetic", "version": "v1", "dataset_id": identity + "-fixture",
                "observed_at": contract.outbound.clock() - 1}

    evidence = {"route": deepcopy(contract.route), "roster": {"source": proof("correction-roster"),
        "current": True, "complete": True, "members": [{"member_id": "sender-01", "membership_id": "membership-01",
            "nickname": "合成作者", "current": True, "verified": True}]}, "mentions": {
        "source": proof("correction-mentions"), "current": True, "permission_checked": True,
        "members": [{"member_id": "sender-01", "membership_id": "membership-01", "mentionable": True}]}}
    reads = []

    def reader(route):
        assert route == contract.route
        reads.append(route)
        return deepcopy(evidence)

    class NoMerchantBackend:
        def resolve_member(self, *_arguments):
            pytest.fail("correction must not read business merchant mappings")

    key_file = tmp_path / "correction-native.key"
    key_file.write_text("synthetic-independent-native-correction-token", encoding="ascii")
    with correction_machine(contract.route) as (origin, requests):
        switches = ({"wecom_correction_native_enabled": True}
                    if "wecom_correction_native_enabled" in Settings.__dataclass_fields__ else {})
        settings = Settings(scope=contract.route["scope"], background_enabled=False, wecom_group_native_enabled=True,
            wecom_group_native_url=origin, wecom_group_native_key_file=str(key_file), **switches)
        channel = ScrmWeComGroupChannel(settings, target_reader=reader, backend=NoMerchantBackend(), clock=contract.outbound.clock)
        outbound = WeComGroupOutbound(contract.outbound.store, contract.outbound.clock, channel)
        decision = {"kind": CORRECTION_PURPOSE, "source_event_id": contract.quote["event_id"],
            "violation_reason": "publication_link_missing", "record_version": 1, "authorization": {
                "route_epoch": "route-epoch", "patrol_activation_id": "patrol-activation",
                "reminder_activation_id": "reminder-activation", "roster_version": 1,
                "membership_id": "membership-01", "process_activation": "process-activation"}}
        yield SimpleNamespace(**vars(contract), named_outbound=outbound, named_channel=channel, decision=decision,
                              evidence=evidence, reads=reads, requests=requests, epoch={"id": "route-epoch", "started_at": 1})


def prepare_correction(contract, **overrides):
    return contract.named_outbound.native_action(**{"key": "b" * 64, "route": contract.route, "quote": contract.quote,
        "text": CORRECTION_TEXT, "sender": contract.quote["sender_id"], "mention": True, "member_only": True,
        "purpose": CORRECTION_PURPOSE, "decision": contract.decision, "target_epoch": contract.epoch, **overrides})


def test_named_correction_targets_original_author_without_merchant_mapping(correction_contract):
    contract = correction_contract
    action, reason = prepare_correction(contract)
    assert reason is None and action is not None
    assert action["operation"] == NATIVE_MENTION_AND_QUOTE and action["mention_member_ids"] == ["sender-01"]
    target = action["decision"]["target"]
    assert set(target) == {"member_id", "membership_id", "target_epoch", "target_revision", "target_proof"}
    assert target["member_id"] == "sender-01" and target["membership_id"] == "membership-01"
    assert target["target_epoch"] == "route-epoch" and len(target["target_revision"]) == 64
    assert set(target["target_proof"]) == {"roster_source", "mentions_source", "roster_digest", "mentions_digest"}
    assert len(contract.reads) == 2 and contract.requests == []
    receipt = contract.named_channel.submit(action)
    assert receipt["status"] == "submitted" and receipt["receiver_visible"] is False
    request, = contract.requests
    assert request["action"]["quote"] == contract.quote and request["action"]["text"] == CORRECTION_TEXT


def accepted_correction_source(contract, *, result=None, **changes):
    source = {**contract.route, **contract.quote, "type": "wechat.message", "direction": "in",
              "conversation_id": contract.route["group_id"], "content": {"text": contract.quote["text"]}, **changes}
    contract.named_outbound.store.finish_event(contract.quote["event_id"], source, {"accepted": True} if result is None else result)
    return source


def test_named_correction_requires_local_guard_even_with_a_current_trade_source(correction_contract):
    contract = correction_contract
    accepted_correction_source(contract)
    action, reason = prepare_correction(contract)
    assert action is not None and reason is None
    contract.named_outbound.source_current = lambda _event, *, sending: sending
    identity = {"route": contract.route, "source_event_id": contract.quote["event_id"],
                "action": action, "purpose": CORRECTION_PURPOSE}
    result = contract.named_outbound.attempt(action["action_key"], identity, lambda: (action, None))
    assert (result["status"], result["reason"]) == ("not_sent", "native_source_not_authorized")
    assert contract.requests == []


def test_standard_full_factory_shares_the_named_channel_with_posting(correction_contract, tmp_path):
    credentials = {}
    for role in ("api", "internal", "operator"):
        path = tmp_path / (role + ".key")
        path.write_text("synthetic-distinct-correction-" + role + "-token", encoding="ascii")
        credentials[role + "_key_file"] = str(path)
    settings = replace(correction_contract.named_channel.settings, data_dir=str(tmp_path / "standard"),
                       runtime_mode="full", wecom_group_mode="production", **credentials)
    application = create_app(settings, native_target_reader=correction_contract.named_channel.target_reader)
    service = application.extensions["trade_service"]
    assert type(service.posting.outbound.channel) is ScrmWeComGroupChannel
    assert service.posting.outbound.channel is service.group_replies.outbound.channel
    assert service.posting.outbound.channel.backend is service.backend
    assert service.posting.outbound.channel.target_reader is correction_contract.named_channel.target_reader


@pytest.mark.parametrize("change", ["unknown_reason", "unhashable_reason", "wrong_source", "zero_record_version",
    "boolean_record_version", "extra_decision", "extra_authorization", "missing_authorization", "boolean_roster_version",
    "empty_activation", "wrong_epoch", "wrong_membership", "wrong_text", "merchant", "not_member_only"])
def test_correction_rejects_changed_or_malformed_authorization(correction_contract, change):
    contract = correction_contract
    decision, overrides = deepcopy(contract.decision), {}
    if change in {"unknown_reason", "unhashable_reason"}:
        decision["violation_reason"] = [] if change == "unhashable_reason" else "publication_uncertain"
    elif change == "wrong_source":
        decision["source_event_id"] = "other-event"
    elif change in {"zero_record_version", "boolean_record_version"}:
        decision["record_version"] = 0 if change == "zero_record_version" else True
    elif change == "extra_decision":
        decision["target"] = {}
    elif change == "extra_authorization":
        decision["authorization"]["merchant_id"] = "not-a-merchant"
    elif change == "missing_authorization":
        del decision["authorization"]["process_activation"]
    elif change == "boolean_roster_version":
        decision["authorization"]["roster_version"] = True
    elif change == "empty_activation":
        decision["authorization"]["reminder_activation_id"] = ""
    elif change == "wrong_epoch":
        decision["authorization"]["route_epoch"] = "different-epoch"
    elif change == "wrong_membership":
        decision["authorization"]["membership_id"] = "different-membership"
    elif change == "wrong_text":
        overrides["text"] = "老板，这条商品帖不满足要求，请重新发送。"
    elif change == "merchant":
        overrides["merchant"] = "not-a-merchant"
    elif change == "not_member_only":
        overrides["member_only"] = False
    action, reason = prepare_correction(contract, decision=decision, **overrides)
    assert action is None and reason is not None
    assert contract.requests == []


def test_named_correction_uses_only_local_source_guard_and_cannot_submit_twice(correction_contract):
    contract = correction_contract
    source = accepted_correction_source(contract)
    action, reason = prepare_correction(contract)
    assert action is not None and reason is None

    def source_current(_event, *, sending):
        pytest.fail("correction must not read the transaction-wrapped trade source")

    def sources_local(event):
        assert event == source
        return True

    contract.named_outbound.source_current = source_current
    identity = {"route": contract.route, "source_event_id": source["event_id"], "action": action, "purpose": CORRECTION_PURPOSE}
    result = contract.named_outbound.attempt(action["action_key"], identity, lambda: (action, None), sources_local=sources_local)
    assert (result["status"], result["reason"]) == ("submitted", "native_quote_delivery_unverified")
    replay = contract.named_outbound.attempt(action["action_key"], identity,
        lambda: pytest.fail("reserved correction must not prepare again"), sources_local=lambda _: False)
    assert replay == result and len(contract.requests) == 1


@pytest.mark.parametrize("problem", ["missing", "not_accepted", "ignored", "recovery", "different_author", "different_body",
    "different_route", "false_guard", "truthy_guard"])
def test_correction_requires_durable_original_and_strict_local_authorization(correction_contract, problem):
    contract = correction_contract
    source_changes, result = {}, {"accepted": True}
    if problem == "not_accepted":
        result["accepted"] = False
    elif problem == "ignored":
        result["ignored"] = "wecom_group_not_active"
    elif problem == "recovery":
        source_changes["delivery_mode"] = "recovery"
    elif problem == "different_author":
        source_changes["sender_id"] = "someone-else"
    elif problem == "different_body":
        source_changes["content"] = {"text": contract.quote["text"].strip()}
    elif problem == "different_route":
        source_changes["account_id"] = "another-account"
    if problem != "missing":
        accepted_correction_source(contract, result=result, **source_changes)
    action, reason = prepare_correction(contract)
    assert action is not None and reason is None
    identity = {"route": contract.route, "source_event_id": contract.quote["event_id"], "action": action, "purpose": CORRECTION_PURPOSE}
    guard_result = False if problem == "false_guard" else 1 if problem == "truthy_guard" else True
    result = contract.named_outbound.attempt(action["action_key"], identity, lambda: (action, None),
                                            sources_local=lambda _: guard_result)
    assert result["status"] == "not_sent"
    assert result["reason"] == ("wecom_recovery_no_send" if problem == "recovery" else "native_source_not_authorized")
    assert contract.requests == []
    assert contract.named_outbound.attempt(action["action_key"], identity,
        lambda: pytest.fail("not-sent reservation cannot retry"), sources_local=lambda _: True) == result


@pytest.mark.parametrize("change", ["missing_author", "duplicate_author", "not_mentionable", "rejoined", "incomplete", "stale"])
def test_correction_requires_the_author_current_unique_mentionable_membership(correction_contract, change):
    contract = correction_contract
    evidence = contract.evidence
    if change == "missing_author":
        evidence["roster"]["members"] = []
        evidence["mentions"]["members"] = []
    elif change == "duplicate_author":
        evidence["roster"]["members"].append(deepcopy(evidence["roster"]["members"][0]))
    elif change == "not_mentionable":
        evidence["mentions"]["members"][0]["mentionable"] = False
    elif change == "rejoined":
        evidence["roster"]["members"][0]["membership_id"] = "new-membership"
        evidence["mentions"]["members"][0]["membership_id"] = "new-membership"
    elif change == "incomplete":
        evidence["roster"]["complete"] = False
    elif change == "stale":
        evidence["mentions"]["current"] = False
    assert prepare_correction(contract) == (None, "native_correction_target_unverified")
    assert contract.requests == []


def test_correction_rejects_changed_technical_proof_between_reads(correction_contract):
    contract = correction_contract
    current = deepcopy(contract.evidence)
    current["mentions"]["source"]["version"] = "v2"
    results = iter((contract.evidence, current))
    contract.named_channel.target_reader = lambda _route: deepcopy(next(results))
    assert prepare_correction(contract) == (None, "native_correction_target_changed")
    assert contract.requests == []


def test_correction_native_flag_is_independent_and_requires_the_named_transport(correction_contract):
    contract = correction_contract
    assert Settings().wecom_correction_native_enabled is False
    with pytest.raises(ValueError, match="native group transport"):
        Settings(wecom_correction_native_enabled=True)
    with pytest.raises(ValueError, match="correction native switch"):
        replace(contract.named_channel.settings, wecom_correction_native_enabled=1)
    configured = Settings.from_env({"TRADE_WECOM_GROUP_NATIVE_ENABLED": "true",
        "TRADE_WECOM_GROUP_NATIVE_URL": contract.named_channel.settings.wecom_group_native_url,
        "TRADE_WECOM_GROUP_NATIVE_KEY_FILE": contract.named_channel.settings.wecom_group_native_key_file,
        "TRADE_WECOM_CORRECTION_NATIVE_ENABLED": "true"})
    assert configured.wecom_correction_native_enabled is True and configured.send_enabled is False
    action, reason = prepare_correction(contract)
    assert action is not None and reason is None
    contract.named_channel.settings = replace(contract.named_channel.settings, wecom_correction_native_enabled=False,
        wecom_matched_native_enabled=True, wecom_arrival_native_enabled=True, wecom_new_seller_native_enabled=True)
    assert prepare_correction(contract) == (None, "native_quote_purpose_not_supported")
    assert contract.named_channel.submit(action) is None and contract.requests == []
