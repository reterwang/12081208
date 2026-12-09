import hashlib
import io
import json
import sqlite3
import sys
from contextlib import closing
from copy import deepcopy
from unittest.mock import Mock

import pytest

from tests.test_wecom_test_purchase_quote import OTHER, TOKEN, quote
from tests.test_wecom_workbench_ingress import ACCOUNT, BUYER, CLIENT, GROUP, callback, wecom_workbench


@pytest.fixture
def echo_quote(quote):
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setattr(module, "ECHO_WAIT_SECONDS", 0)
    event_id = quote.buy(sender_name="Synthetic buyer", source="wecom_receive", event_type=2000, is_self=False)
    quote.clock.advance(1)
    quote.patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    body = {"scope": quote.settings.scope, "binding_id": quote.route["binding_id"], "account_id": ACCOUNT,
            "conversation_id": GROUP, "source_event_id": event_id, "message_id": "820001", "sender_id": BUYER,
            "text": module.NOTICE + "本次未找到符合条件的商品。", "expires_at": int(quote.clock()) + 60}
    quote.quote_response = {"type": 11068, "client": CLIENT, "data": {"status": "opaque-native-response"}}
    return quote, body


def send(quote, body):
    return quote.scrm.wecom_test_quote_executor()._send(body, "Bearer " + TOKEN)


def evidence(quote):
    row, = quote.case.rows("middle_platform_outbound")
    return json.loads(row["evidence_json"])


def test_followup_purpose_defaults_closed_and_cannot_reuse_the_legacy_key(echo_quote):
    quote, original = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    request = {**original, "purpose": module.FOLLOWUP_PURPOSE, "followup_action_id": "d" * 64, "claim": "c" * 32,
               "quote_enabled": True, "mention_enabled": False, "mention_text": "合成备用正文"}
    executor = quote.scrm.wecom_test_quote_executor()
    with pytest.raises(module.ChannelExecutionError, match="wecom_test_followup_disabled"):
        executor.send(request, "Bearer " + TOKEN)
    quote.patch.setenv(module.FOLLOWUP_ENABLED, "true")
    executor.step_guard = None
    with pytest.raises(module.ChannelExecutionError, match="wecom_test_followup_disabled"):
        executor.send(request, "Bearer " + TOKEN)
    assert not quote.commands and not quote.case.rows("middle_platform_outbound")


def test_first_request_metadata_does_not_change_the_legacy_hash_or_renew_expiry(echo_quote):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.FOLLOWUP_ENABLED, "true")
    executor = quote.scrm.wecom_test_quote_executor()
    original = executor.send(body, "Bearer " + TOKEN)
    legacy_hash = hashlib.sha256(json.dumps({field: value for field, value in body.items() if field != "expires_at"},
                                           sort_keys=True).encode()).hexdigest()
    assert original["request_hash"] == legacy_hash and original["expires_at"] == body["expires_at"]
    assert original["sender_id"] == body["sender_id"]
    duplicate = executor.send({**body, "expires_at": body["expires_at"] + 1}, "Bearer " + TOKEN)
    assert duplicate == original
    assert [command["type"] for command in quote.commands] == [11035, 11068]


def echo_event(quote, body, *, message="920001", wrapped=True):
    event = callback(message, int(quote.clock()), sender=ACCOUNT, text=body["text"])
    data = event["data"]
    data.update(direction="out", receiver=GROUP, source="wecom_receive", event_type=2000, is_self=True)
    display = body["text"]
    if wrapped:
        original = next(row for row in quote.case.rows("messages") if row["message_id"] == body["message_id"])
        source = json.loads(original["raw_json"])["data"]
        display = '"' + source["sender_name"] + '：\n' + source["content"] + '"\n------\n' + body["text"]
        data.update(content="[引用消息] " + display, summary="[引用消息] " + display,
                    real_content="", text="", segments=[], content_status="partial", extra_content_status="wire_decoded")
    data["quote"] = {"display_text": display, "fields": [{"number": 2, "utf8": "885533"}], "status": "wire_decoded"}
    return event


def persist_echo(quote, event):
    assert quote.case.submit(event) == (200, b"ok")


def followup_request(module, body, identifier, *, claim="c"):
    return {**body, "purpose": module.FOLLOWUP_PURPOSE, "followup_action_id": identifier * 64,
            "claim": claim * 32, "quote_enabled": True, "mention_enabled": False, "mention_text": "unused"}


def inspect_followup(module, executor, body):
    query = {field: body[field] for field in module.WeComTestFollowupExecutor.inspect_fields
             if field not in {"action_key", "quoted_message_id", "request_hash"}}
    query.update(action_key=module.FOLLOWUP_PREFIX + body["followup_action_id"], quoted_message_id=body["message_id"],
                 request_hash=module._request_hash(body))
    return executor.inspect(query, "Bearer " + TOKEN)


@pytest.mark.parametrize("same_text,elapsed", [(False, 2), (True, 2), (True, 0)])
def test_followup_sequential_quotes_keep_independent_native_owners(echo_quote, same_text, elapsed):
    quote, original = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.FOLLOWUP_ENABLED, "true")
    quote.quote_response = {"type": 11068, "code": 200, "client": CLIENT}
    executor = quote.scrm.wecom_test_quote_executor()
    executor.step_guard = lambda *args: True
    first = followup_request(module, original, "a")
    authorization = "Bearer " + TOKEN
    initial = executor.send(first, authorization)
    assert initial["steps"]["quote"]["state"] == "submitted"
    persist_echo(quote, echo_event(quote, first))
    assert inspect_followup(module, executor, first)["local_echo"]["message_id"] == "920001"
    quote.clock.advance(elapsed)
    second = followup_request(module, {**original, "text": original["text"] if same_text else original["text"] + "!",
                                       "expires_at": int(quote.clock()) + 60}, "b", claim="e")
    later = executor.send(second, authorization)
    assert later["steps"]["quote"]["state"] == "submitted", later
    persist_echo(quote, echo_event(quote, second, message="920002"))
    restarted = quote.scrm.wecom_test_quote_executor()
    restarted.step_guard = executor.step_guard
    before = quote.case.rows("middle_platform_outbound")
    for request, expected, receipt in ((first, "920001", initial), (second, "920002", later)):
        assert inspect_followup(module, restarted, request)["local_echo"]["message_id"] == expected
        assert restarted.send(request, authorization) == receipt
    assert quote.case.rows("middle_platform_outbound") == before
    assert [command["type"] for command in quote.commands] == [11035, 11068, 11035, 11068]


@pytest.mark.parametrize("problem", ["unknown", "no_callback", "two_candidates", "cross_purpose"])
def test_followup_indistinguishable_outbound_does_not_gain_an_owner_or_retry(echo_quote, problem):
    quote, original = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.FOLLOWUP_ENABLED, "true")
    if problem != "unknown":
        quote.quote_response = {"type": 11068, "code": 200, "client": CLIENT}
    executor = quote.scrm.wecom_test_quote_executor()
    executor.step_guard = lambda *args: True
    authorization = "Bearer " + TOKEN
    first = followup_request(module, original, "a")
    receipt = executor.send(first, authorization)
    if problem != "no_callback":
        persist_echo(quote, echo_event(quote, first))
    if problem == "two_candidates":
        persist_echo(quote, echo_event(quote, first, message="920002"))
    if problem == "cross_purpose":
        assert inspect_followup(module, executor, first)["local_echo"]["message_id"] == "920001"
        assert executor.send(original, authorization)["state"] == "submitted"
        persist_echo(quote, echo_event(quote, original, message="920002"))
    inspected = inspect_followup(module, executor, first)
    assert "local_echo" not in inspected
    assert inspected["steps"]["quote"]["state"] == ("unknown" if problem == "unknown" else "submitted")
    before = sum(command["type"] == 11068 for command in quote.commands)
    second = followup_request(module, original, "b", claim="e")
    if problem == "no_callback":
        blocked = executor.send(second, authorization)
        assert blocked["steps"]["quote"]["state"] == "blocked"
        assert blocked["steps"]["quote"]["reason"] == "wecom_test_followup_outbound_unattributed"
    else:
        with pytest.raises(module.ChannelExecutionError, match="wecom_test_followup_outbound_unattributed"):
            executor.send(second, authorization)
    restarted = quote.scrm.wecom_test_quote_executor()
    restarted.step_guard = executor.step_guard
    assert restarted.send(first, authorization) == receipt
    if problem == "no_callback":
        assert restarted.send(second, authorization) == blocked
        assert "local_echo" not in inspect_followup(module, restarted, second)
    else:
        with pytest.raises(module.ChannelExecutionError, match="wecom_test_followup_outbound_unattributed"):
            restarted.send(second, authorization)
    assert sum(command["type"] == 11068 for command in quote.commands) == before


@pytest.mark.parametrize("interrupted", [False, True])
def test_followup_in_flight_quote_blocks_same_source_until_synchronous_result(echo_quote, interrupted):
    quote, original = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.FOLLOWUP_ENABLED, "true")
    quote.quote_response = {"type": 11068, "code": 200, "client": CLIENT}
    executor = quote.scrm.wecom_test_quote_executor()
    executor.step_guard = lambda *args: True
    authorization = "Bearer " + TOKEN
    first = followup_request(module, original, "a")
    competing = followup_request(module, original, "b", claim="e")

    def while_in_flight(command):
        if command["type"] != 11068:
            return
        persist_echo(quote, echo_event(quote, first))
        assert "local_echo" not in inspect_followup(module, executor, first)
        with pytest.raises(module.ChannelExecutionError, match="wecom_test_followup_outbound_unattributed"):
            executor.send(competing, authorization)
        if interrupted:
            raise KeyboardInterrupt

    quote.on_response = while_in_flight
    if interrupted:
        with pytest.raises(KeyboardInterrupt):
            executor.send(first, authorization)
    else:
        assert executor.send(first, authorization)["state"] == "submitted"
    restarted = quote.scrm.wecom_test_quote_executor()
    restarted.step_guard = executor.step_guard
    inspected = inspect_followup(module, restarted, first)
    assert restarted.send(first, authorization)["state"] == ("unknown" if interrupted else "submitted")
    if interrupted:
        assert "local_echo" not in inspected
        with pytest.raises(module.ChannelExecutionError, match="wecom_test_followup_outbound_unattributed"):
            restarted.send(competing, authorization)
    else:
        assert inspected["local_echo"]["message_id"] == "920001"
    assert [command["type"] for command in quote.commands] == [11035, 11068]


def update(quote, statement, parameters=()):
    with closing(quote.scrm.db_connect()) as connection, connection:
        connection.execute(statement, parameters)


def assert_uncontinued(quote, receipt):
    assert receipt["state"] == "unknown" and receipt["proof_level"] == "none"
    assert receipt["steps"]["quote"]["state"] == "unknown"
    assert receipt["steps"]["mention"]["state"] == "not_sent"
    assert [command["type"] for command in quote.commands] == [11035, 11068]
    assert "local_echo" not in evidence(quote)["steps"]["quote"]


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("response", ["opaque", "timeout"])
def test_exact_current_native_echo_continues_with_one_author_mention(echo_quote, wrapped, response):
    quote, body = echo_quote

    def reply(command):
        if command["type"] != 11068:
            return
        persist_echo(quote, echo_event(quote, body, wrapped=wrapped))
        if response == "timeout":
            raise TimeoutError("private-vendor-response-token")

    quote.on_response = reply
    receipt = send(quote, body)
    assert receipt["state"] == "submitted" and receipt["proof_level"] == "submission"
    assert receipt["receiver_visible"] is False
    assert [command["type"] for command in quote.commands] == [11035, 11068, 11069]
    assert quote.commands[-1]["data"] == {"conversation_id": GROUP,
        "content": "请查看上面的回复。", "at_list": [BUYER]}
    step = evidence(quote)["steps"]["quote"]
    assert step["state"] == "submitted" and step["proof_level"] == "submission"
    assert step["confirmation"] == "local_outbound_echo"
    assert step["local_echo"] == {"status": "confirmed", "message_id": "920001", "observed_at": int(quote.clock()),
                                 "client_id": CLIENT, "text_sha256": hashlib.sha256(body["text"].encode()).hexdigest()}
    assert all(set(result) == {"command", "state", "proof_level", "reason"}
               for result in receipt["steps"].values())
    assert "private-vendor-response-token" not in json.dumps(evidence(quote))


@pytest.mark.parametrize("reason,text", [
    ("publication_link_missing", "出售 15 Pro 256G 原装 1台"),
    ("publication_unrelated_promotion", "广告推广：买咖啡找我"),
])
def test_posting_correction_uses_the_same_scoped_quote_echo_then_author_mention(quote, reason, text):
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.CORRECTION_ENABLED, "true")
    quote.patch.setattr(module, "ECHO_WAIT_SECONDS", 0)
    event = callback("830001", int(quote.clock()), sender=BUYER, text=text)
    event["data"].update(clientMsgId="885533", sender_name="Synthetic buyer", source="wecom_receive", is_self=False)
    source = quote.publish(event)
    quote.clock.advance(1)
    quote.patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    body = {"scope": quote.settings.scope, "binding_id": quote.route["binding_id"], "account_id": ACCOUNT,
            "conversation_id": GROUP, "source_event_id": source, "message_id": "830001", "sender_id": BUYER,
            "text": module.CORRECTION_TEXT, "expires_at": int(quote.clock()) + 60,
            "purpose": module.CORRECTION_PURPOSE, "reason": reason}
    quote.quote_response = {"type": 11068, "client": CLIENT, "data": {"status": "opaque-native-response"}}

    def reply(command):
        if command["type"] == 11068:
            persist_echo(quote, echo_event(quote, body))

    quote.on_response = reply
    receipt = quote.scrm.wecom_test_quote_executor().send(body, "Bearer " + TOKEN)
    assert receipt["state"] == "submitted" and receipt["purpose"] == module.CORRECTION_PURPOSE
    assert receipt["action_key"].startswith("wecom-posting-correction:")
    assert evidence(quote)["steps"]["quote"]["confirmation"] == "local_outbound_echo"
    assert quote.commands[-1]["data"]["at_list"] == [BUYER]
    assert [command["type"] for command in quote.commands] == [11035, 11068, 11069]


@pytest.mark.parametrize("mention_enabled", [False, True])
@pytest.mark.parametrize("exact", [False, True])
@pytest.mark.parametrize("reason", ["publication_link_missing", "independent_advertisement"])
def test_configured_correction_echo_requires_the_current_custom_quote_text(quote, mention_enabled, exact, reason):
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.CORRECTION_ENABLED, "true")
    event = callback("830002", int(quote.clock()), sender=BUYER, text="出售 15 Pro 256G 原装 1台")
    event["data"].update(clientMsgId="885533", sender_name="Synthetic buyer", source="wecom_receive", is_self=False)
    source = quote.publish(event)
    quote.clock.advance(1)
    quote.patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    body = {"scope": quote.settings.scope, "binding_id": quote.route["binding_id"], "account_id": ACCOUNT,
            "conversation_id": GROUP, "source_event_id": source, "message_id": "830002", "sender_id": BUYER,
            "text": "本群要求：请补上商品链接，再发帖。", "mention_text": "老板，请补全这条商品帖的链接。",
            "quote_enabled": True, "mention_enabled": mention_enabled, "expires_at": int(quote.clock()) + 60,
            "purpose": module.CORRECTION_PURPOSE, "reason": reason}
    quote.quote_response = {"type": 11068, "client": CLIENT, "data": {"status": "opaque-native-response"}}

    def reply(command):
        if command["type"] == 11068:
            displayed = body if exact else {**body, "text": module.CORRECTION_TEXT}
            persist_echo(quote, echo_event(quote, displayed))

    quote.on_response = reply
    receipt = quote.scrm.wecom_test_quote_executor().send(body, "Bearer " + TOKEN)
    assert receipt["state"] == ("submitted" if exact else "unknown")
    assert receipt["steps"]["quote"]["state"] == ("submitted" if exact else "unknown")
    expected = [11035, 11068] + ([11069] if exact and mention_enabled else [])
    assert [command["type"] for command in quote.commands] == expected
    if exact and mention_enabled:
        assert quote.commands[-1]["data"]["content"] == body["mention_text"]
    assert receipt["receiver_visible"] is False
    if reason == "independent_advertisement":
        assert receipt.get("quote_local_echo_confirmed", False) is exact
        assert evidence(quote)["mention_text"] == body["mention_text"]


def test_synchronous_submission_never_invokes_echo_confirmation(echo_quote):
    quote, body = echo_quote
    quote.quote_response = {"type": 11068, "code": 200, "client": CLIENT}
    confirm = Mock(side_effect=AssertionError("synchronous confirmation must not inspect local echoes"))
    quote.patch.setattr(sys.modules["scrm_wecom_test_quote"].WeComTestQuoteExecutor, "_confirm_quote", confirm)
    receipt = send(quote, body)
    assert receipt["state"] == "submitted"
    assert [command["type"] for command in quote.commands] == [11035, 11068, 11069]
    assert "local_echo" not in evidence(quote)["steps"]["quote"]
    confirm.assert_not_called()


@pytest.mark.parametrize("mode", ["none", "exact", "wrong", "late", "expires_between_steps"])
def test_s08_exact_echo_absolute_expiry_and_read_only_inspect(echo_quote, mode):
    quote, previous = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.NEW_SELLER_ENABLED, "true")
    executor = quote.scrm.wecom_test_quote_executor()
    authorization = "Bearer " + TOKEN
    body = {**previous, "text": "新商品 {按原样} @普通文字", "purpose": module.NEW_SELLER_PURPOSE,
            "quote_enabled": True, "mention_enabled": True, "mention_text": "卖家提示 {纯文字}"}
    if mode in ("late", "expires_between_steps"):
        body["expires_at"] = int(quote.clock()) + 1

    def respond(command):
        if command["type"] != 11068 or mode == "none":
            return
        if mode == "late":
            quote.clock.advance(1)
        persist_echo(quote, echo_event(quote, body if mode != "wrong" else {**body, "text": "其他正文"}))
        if mode == "expires_between_steps":
            quote.clock.advance(1)

    quote.on_response = respond
    receipt = executor.send(body, authorization)
    assert receipt["purpose"] == module.NEW_SELLER_PURPOSE
    assert receipt["action_key"].startswith(module.NEW_SELLER_PREFIX)
    assert receipt["expires_at"] == body["expires_at"]
    assert receipt["receiver_visible"] is receipt["recipient_read"] is False
    assert evidence(quote)["mention_text"] == body["mention_text"]
    assert receipt["new_seller_quote_local_echo_confirmed"] is (mode in ("exact", "expires_between_steps"))
    assert receipt["state"] == {"exact": "submitted", "expires_between_steps": "partial"}.get(mode, "unknown")
    commands = [command["type"] for command in quote.commands]
    assert commands == [11035, 11068] + ([11069] if mode == "exact" else [])
    if mode == "exact":
        assert quote.commands[-1]["data"] == {"conversation_id": GROUP, "content": body["mention_text"], "at_list": [BUYER]}
    assert executor.send({**body, "expires_at": int(quote.clock()) + 60}, authorization) == receipt
    with pytest.raises(module.ChannelExecutionError) as error:
        executor.send({**body, "mention_text": "改过的正文"}, authorization)
    assert error.value.code == "wecom_test_quote_identity_conflict"
    inspect = {field: body[field] for field in (*module.ROUTE_FIELDS, "source_event_id", "purpose")}
    inspect.update(action_key=receipt["action_key"], quoted_message_id=body["message_id"])
    executor.lease_authorized = lambda: False
    with pytest.raises(module.ChannelExecutionError):
        executor.inspect({field: value for field, value in inspect.items() if field != "purpose"}, authorization)
    before = deepcopy(quote.case.rows("middle_platform_outbound"))
    read = executor.inspect(inspect, authorization)
    assert read["expires_at"] == body["expires_at"] and read["receiver_visible"] is False
    assert quote.case.rows("middle_platform_outbound") == before
    assert [command["type"] for command in quote.commands] == commands


def test_s08_machine_authorization_and_exact_payload_are_independent(echo_quote):
    quote, previous = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.CORRECTION_ENABLED, "true")
    executor = quote.scrm.wecom_test_quote_executor()
    authorization = "Bearer " + TOKEN
    body = {**previous, "text": "", "purpose": module.NEW_SELLER_PURPOSE, "quote_enabled": False,
            "mention_enabled": True, "mention_text": "仅艾特 @显示名 {普通文字}"}
    with pytest.raises(module.ChannelExecutionError) as error:
        executor.send(body, authorization)
    assert error.value.code == "wecom_test_new_seller_disabled"
    quote.patch.setenv(module.NEW_SELLER_ENABLED, "true")
    for invalid in ({**body, "reason": "publication_link_missing"}, {**body, "mention_author": True},
                    {**body, "quote_enabled": 0}, {**body, "mention_text": " "}, {**body, "mention_text": "中" * 2001},
                    {**body, "purpose": "unknown-purpose"}, {**body, "conversation_id": OTHER},
                    {**body, "sender_id": ACCOUNT}):
        with pytest.raises(module.ChannelExecutionError):
            executor.send(invalid, authorization)
    with pytest.raises(module.ChannelExecutionError):
        executor.send(body, "Bearer " + "invalid-key")
    assert not quote.commands
    receipt = executor.send(body, authorization)
    assert [command["type"] for command in quote.commands] == [11035, 11069]
    assert receipt["steps"]["quote"]["reason"] == "configured_disabled"
    assert receipt["steps"]["mention"]["state"] == "submitted"


def publish_arrival_source(quote, message, sender):
    with quote.patch.context() as patch:
        patch.delenv("SCRM_TRADE_INBOX_ENABLED")
        return quote.publish(callback(message, int(quote.clock()), sender=sender, text="合成商品消息 15 Pro"))


def arrival_request(quote, previous, module, *, message="830001", buyer="synthetic-arrival-buyer", key="a" * 64):
    purchase_id = publish_arrival_source(quote, message, buyer)
    return {**previous, "purpose": module.ARRIVAL_PURPOSE, "purchase_source_event_id": purchase_id,
            "purchase_message_id": message, "purchase_sender_id": buyer, "arrival_action_key": key,
            "quote_enabled": True, "mention_enabled": True, "mention_text": "查看到货 {原样} @普通文本"}


def inspect_arrival(module, body, receipt):
    payload = {field: body[field] for field in (*module.ROUTE_FIELDS, *module.ARRIVAL_FIELDS,
                                               "source_event_id", "sender_id", "purpose")}
    return payload | {"action_key": receipt["action_key"], "quoted_message_id": body["message_id"]}


@pytest.mark.parametrize("competition", [None, "legacy", "arrival"])
def test_arrival_echo_checks_indistinguishable_started_references_across_all_purposes(echo_quote, competition):
    quote, previous = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    quote.patch.setenv(module.ARRIVAL_ENABLED, "true")
    executor = quote.scrm.wecom_test_quote_executor()
    authorization = "Bearer " + TOKEN
    body = arrival_request(quote, previous, module)
    if competition:
        other = previous if competition == "legacy" else arrival_request(
            quote, previous, module, message="830002", buyer="synthetic-other-buyer", key="b" * 64)
        assert executor.send(other, authorization)["state"] == "unknown"
        quote.commands.clear()

    def respond(command):
        if command["type"] == 11068:
            persist_echo(quote, echo_event(quote, body))

    quote.on_response = respond
    receipt = executor.send(body, authorization)
    assert receipt["action_key"] == module.ARRIVAL_PREFIX + body["arrival_action_key"]
    assert receipt["quoted_message_id"] == previous["message_id"] and receipt["sender_id"] == previous["sender_id"]
    assert receipt["mention_member_ids"] == [body["purchase_sender_id"]]
    assert receipt["arrival_quote_local_echo_confirmed"] is (competition is None)
    assert receipt["state"] == ("unknown" if competition else "submitted")
    commands = [11035, 11068] + ([] if competition else [11069])
    assert [command["type"] for command in quote.commands] == commands
    if not competition:
        assert quote.commands[-1]["data"]["at_list"] == [body["purchase_sender_id"]]
    assert executor.send({**body, "expires_at": body["expires_at"] + 1}, authorization) == receipt
    with pytest.raises(module.ChannelExecutionError) as conflict:
        executor.send({**body, "purchase_sender_id": "unrelated-buyer"}, authorization)
    assert conflict.value.code == "wecom_test_quote_identity_conflict"
    inspect = inspect_arrival(module, body, receipt)
    executor.lease_authorized = lambda: False
    before = deepcopy(quote.case.rows("middle_platform_outbound"))
    result = executor.inspect(inspect, authorization)
    assert result["state"] == receipt["state"] and result["expires_at"] == body["expires_at"]
    assert ("local_echo" in result) is (competition is None)
    for invalid in ({**inspect, "purpose": "unknown"}, {**inspect, "purchase_sender_id": previous["sender_id"]},
                    {**inspect, "sender_id": body["purchase_sender_id"]}, {**inspect, "arrival_action_key": "c" * 64}):
        with pytest.raises(module.ChannelExecutionError):
            executor.inspect(invalid, authorization)
    assert [command["type"] for command in quote.commands] == commands
    assert quote.case.rows("middle_platform_outbound") == before


@pytest.mark.parametrize("problem", [None, "buyer_raw", "seller_raw", "wrong_buyer", "before_start", "recovery"])
def test_arrival_mention_only_requires_two_live_unmodified_accepted_sources(echo_quote, problem):
    quote, previous = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    body = {**arrival_request(quote, previous, module), "quote_enabled": False, "text": ""}
    authorization = "Bearer " + TOKEN
    executor = quote.scrm.wecom_test_quote_executor()
    with pytest.raises(module.ChannelExecutionError) as disabled:
        executor.send(body, authorization)
    assert disabled.value.code == "wecom_test_arrival_disabled"
    quote.patch.setenv(module.ARRIVAL_ENABLED, "true")
    if problem in ("buyer_raw", "seller_raw"):
        update(quote, "UPDATE messages SET raw_json=json_set(raw_json,'$.data.content','changed') WHERE message_id=?",
               (body["purchase_message_id"] if problem == "buyer_raw" else body["message_id"],))
    elif problem == "wrong_buyer":
        body["purchase_sender_id"] = previous["sender_id"]
    elif problem == "before_start":
        cutoff = quote.clock()
        quote.clock.advance(1)
        body.update(message_id="830003", sender_id="fresh-seller",
                    source_event_id=publish_arrival_source(quote, "830003", "fresh-seller"))
        executor.cutoff = lambda: cutoff
    elif problem == "recovery":
        update(quote, "UPDATE middle_platform_source_outbox SET payload_json=json_set(payload_json,'$.delivery_mode','recovery') WHERE event_id=?",
               (body["purchase_source_event_id"],))
    if problem:
        with pytest.raises(module.ChannelExecutionError):
            executor.send(body, authorization)
        assert not quote.commands and not quote.case.rows("middle_platform_outbound")
    else:
        receipt = executor.send(body, authorization)
        assert [command["type"] for command in quote.commands] == [11035, 11069]
        assert quote.commands[-1]["data"]["at_list"] == [body["purchase_sender_id"]]
        assert receipt["steps"]["quote"]["reason"] == "configured_disabled"
        assert receipt["steps"]["mention"]["state"] == "submitted"


@pytest.mark.parametrize("change", ["client", "lease", "purchase_pending", "seller_pending", "expiry"])
def test_arrival_rechecks_both_sources_and_session_after_quote_submission(echo_quote, change):
    quote, previous = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    body = arrival_request(quote, previous, module)
    quote.patch.setenv(module.ARRIVAL_ENABLED, "true")
    executor = quote.scrm.wecom_test_quote_executor()
    authorization = "Bearer " + TOKEN
    quote.quote_response = {"type": 11068, "code": 200, "client": CLIENT}

    def respond(command):
        if command["type"] != 11068:
            return
        if change == "lease":
            quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
        elif change == "client":
            quote.update_client(client_id=CLIENT + 1)
        elif change == "expiry":
            quote.clock.advance(60)
        else:
            field = "source_event_id" if change == "seller_pending" else "purchase_source_event_id"
            update(quote, "UPDATE middle_platform_source_outbox SET status='pending' WHERE event_id=?", (body[field],))

    quote.on_response = respond
    receipt = executor.send(body, authorization)
    assert receipt["state"] == "partial"
    assert receipt["steps"]["quote"]["state"] == "submitted"
    assert receipt["steps"]["mention"]["state"] == "blocked"
    inspect = executor.inspect(inspect_arrival(module, body, receipt), authorization)
    assert inspect["steps"] == receipt["steps"] and inspect["expires_at"] == body["expires_at"]
    assert [command["type"] for command in quote.commands] == [11035, 11068]


@pytest.mark.parametrize("problem", [
    "group", "sender", "receiver", "client", "target", "missing_target", "ambiguous_target", "body",
    "content", "history", "replay", "recovery", "event_type", "personal", "direction", "is_self",
    "source", "scope", "binding", "account", "partial_only", "message_id",
])
def test_unverified_echo_cannot_promote_unknown_or_send_a_mention(echo_quote, problem):
    quote, body = echo_quote

    def reply(command):
        if command["type"] != 11068:
            return
        event = echo_event(quote, body, wrapped=False)
        data = event["data"]
        if problem == "group":
            data["conversation_id"] = OTHER
        elif problem == "sender":
            data["sender"] = "unrelated-sender"
        elif problem == "receiver":
            data["receiver"] = "unrelated-receiver"
        elif problem == "client":
            event["client"] = CLIENT + 1
        elif problem == "target":
            data["quote"]["fields"][0]["utf8"] = "885534"
        elif problem == "missing_target":
            data["quote"]["fields"] = []
        elif problem == "ambiguous_target":
            data["quote"]["fields"].append({"number": 2, "utf8": "885533"})
        elif problem == "body":
            data["quote"]["display_text"] += "changed"
            data["content"] = data["quote"]["display_text"]
        elif problem == "content":
            data["content"] += "changed"
        elif problem in {"history", "replay"}:
            data["history" if problem == "history" else "is_replay"] = True
        elif problem == "recovery":
            data["delivery_mode"] = "recovery"
        elif problem == "event_type":
            event["type"] = 11042
        elif problem == "personal":
            event["channel"] = "personal"
        elif problem == "direction":
            data["direction"] = "in"
        elif problem == "is_self":
            data["is_self"] = False
        elif problem == "source":
            data["source"] = "personal"
        elif problem in {"scope", "binding", "account"}:
            data[{"scope": "scope", "binding": "binding_id", "account": "account_id"}[problem]] = "wrong-identity"
        elif problem == "partial_only":
            data.pop("quote")
            data["content_status"] = "partial"
        else:
            data["server_id"] = str(2**64)
        persist_echo(quote, event)

    quote.on_response = reply
    assert_uncontinued(quote, send(quote, body))


@pytest.mark.parametrize("problem", ["name", "source_text", "append", "separator", "summary", "real_content", "segments"])
def test_native_wire_wrapper_requires_exact_original_author_and_text(echo_quote, problem):
    quote, body = echo_quote

    def reply(command):
        if command["type"] != 11068:
            return
        event = echo_event(quote, body)
        data = event["data"]
        if problem in {"name", "source_text", "append", "separator"}:
            display = data["quote"]["display_text"]
            if problem == "name":
                display = display.replace("Synthetic buyer", "Unrelated buyer", 1)
            elif problem == "source_text":
                display = display.replace("求购", "出售", 1)
            elif problem == "append":
                display += "\nadditional text"
            else:
                display = display.replace('"\n------\n', '"\n------\n------\n', 1)
            data["quote"]["display_text"] = display
            data["content"] = data["summary"] = "[引用消息] " + display
        elif problem == "summary":
            data["summary"] += "changed"
        elif problem == "real_content":
            data["real_content"] = "unverified text"
        else:
            data["segments"] = [{"text": "unverified"}]
        persist_echo(quote, event)

    quote.on_response = reply
    assert_uncontinued(quote, send(quote, body))


def test_echo_already_in_messages_at_attempt_start_cannot_continue(echo_quote):
    quote, body = echo_quote
    persist_echo(quote, echo_event(quote, body))
    assert_uncontinued(quote, send(quote, body))


def test_multiple_current_echoes_do_not_select_one_arbitrarily(echo_quote):
    quote, body = echo_quote

    def reply(command):
        if command["type"] == 11068:
            persist_echo(quote, echo_event(quote, body))
            persist_echo(quote, echo_event(quote, body, message="920002"))

    quote.on_response = reply
    assert_uncontinued(quote, send(quote, body))


@pytest.mark.parametrize("problem", ["too_old", "future_receipt", "receipt_delay", "source_target", "source_ambiguity"])
def test_echo_timing_and_unique_reference_stay_bound_to_the_current_source(echo_quote, problem):
    quote, body = echo_quote
    if problem == "source_target":
        original = next(row for row in quote.case.rows("messages") if row["message_id"] == body["message_id"])
        raw = json.loads(original["raw_json"])
        raw["data"]["clientMsgId"] = "885534"
        update(quote, "UPDATE messages SET raw_json=? WHERE message_id=?", (json.dumps(raw), body["message_id"]))
    elif problem == "source_ambiguity":
        quote.patch.setenv("SCRM_TRADE_INBOX_ENABLED", "0")
        quote.buy(message="820009", sender_name="Synthetic buyer")
        quote.patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")

    def reply(command):
        if command["type"] != 11068:
            return
        event = echo_event(quote, body)
        if problem in {"too_old", "receipt_delay"}:
            event["data"]["send_time"] -= 2 if problem == "too_old" else 31
        persist_echo(quote, event)
        if problem == "future_receipt":
            update(quote, "UPDATE messages SET received_at=? WHERE message_id=?", (int(quote.clock()) + 1, "920001"))

    quote.on_response = reply
    assert_uncontinued(quote, send(quote, body))


def test_echo_arriving_during_the_bounded_wait_continues_without_requoting(echo_quote):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    elapsed = {"now": 100.0}
    quote.patch.setattr(module, "ECHO_WAIT_SECONDS", 0.05)
    quote.patch.setattr(module, "ECHO_POLL_SECONDS", 0.001)
    quote.patch.setattr(module.time, "monotonic", lambda: elapsed["now"])

    def during_wait(seconds):
        elapsed["now"] += seconds
        if not any(row["message_id"] == "920001" for row in quote.case.rows("messages")):
            persist_echo(quote, echo_event(quote, body))

    sleep = Mock(side_effect=during_wait)
    quote.patch.setattr(module.time, "sleep", sleep)
    receipt = send(quote, body)
    assert receipt["state"] == "submitted" and sleep.call_count >= 1
    assert 100.0 < elapsed["now"] < 100.0 + module.ECHO_WAIT_SECONDS
    assert evidence(quote)["steps"]["quote"]["confirmation"] == "local_outbound_echo"
    assert [command["type"] for command in quote.commands] == [11035, 11068, 11069]


@pytest.mark.parametrize("change", ["lease", "client"])
def test_authorization_change_during_echo_wait_prevents_the_mention(echo_quote, change):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    elapsed = {"now": 100.0}
    quote.patch.setattr(module, "ECHO_WAIT_SECONDS", 0.05)
    quote.patch.setattr(module, "ECHO_POLL_SECONDS", 0.001)
    quote.patch.setattr(module.time, "monotonic", lambda: elapsed["now"])

    def during_wait(seconds):
        elapsed["now"] += seconds
        if not any(row["message_id"] == "920001" for row in quote.case.rows("messages")):
            persist_echo(quote, echo_event(quote, body))
            if change == "lease":
                quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
            else:
                quote.update_client(client_id=CLIENT + 1)

    sleep = Mock(side_effect=during_wait)
    quote.patch.setattr(module.time, "sleep", sleep)
    receipt = send(quote, body)
    assert sleep.call_count >= 1 and receipt["state"] == "partial"
    assert 100.0 < elapsed["now"] < 100.0 + module.ECHO_WAIT_SECONDS
    assert receipt["steps"]["quote"]["state"] == "submitted"
    assert receipt["steps"]["mention"]["state"] == "blocked"
    assert evidence(quote)["steps"]["quote"]["confirmation"] == "local_outbound_echo"
    assert [command["type"] for command in quote.commands] == [11035, 11068]


def test_missing_echo_exits_at_the_configured_deadline_without_real_sleep(echo_quote):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    elapsed = {"now": 100.0}
    quote.patch.setattr(module, "ECHO_WAIT_SECONDS", 3)
    quote.patch.setattr(module, "ECHO_POLL_SECONDS", 0.5)
    quote.patch.setattr(module.time, "monotonic", lambda: elapsed["now"])

    def advance(seconds):
        elapsed["now"] += seconds

    sleep = Mock(side_effect=advance)
    quote.patch.setattr(module.time, "sleep", sleep)
    assert_uncontinued(quote, send(quote, body))
    assert elapsed["now"] == pytest.approx(103.0)
    assert 1 <= sleep.call_count <= 7
    assert sum(call.args[0] for call in sleep.call_args_list) == pytest.approx(3.0)


def test_echo_first_observed_after_the_deadline_cannot_continue(echo_quote):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    elapsed = {"now": 100.0}
    quote.patch.setattr(module, "ECHO_WAIT_SECONDS", 3)
    quote.patch.setattr(module, "ECHO_POLL_SECONDS", 0.1)
    quote.patch.setattr(module.time, "monotonic", lambda: elapsed["now"])

    def late_echo(seconds):
        elapsed["now"] += seconds + 3
        persist_echo(quote, echo_event(quote, body))

    sleep = Mock(side_effect=late_echo)
    quote.patch.setattr(module.time, "sleep", sleep)
    assert_uncontinued(quote, send(quote, body))
    assert sleep.call_count == 1 and any(row["message_id"] == "920001" for row in quote.case.rows("messages"))


def test_attempt_token_change_during_wait_preserves_the_new_owner_without_mention(echo_quote):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    elapsed = {"now": 100.0}
    quote.patch.setattr(module, "ECHO_WAIT_SECONDS", 3)
    quote.patch.setattr(module, "ECHO_POLL_SECONDS", 0.1)
    quote.patch.setattr(module.time, "monotonic", lambda: elapsed["now"])

    def replace_attempt(seconds):
        elapsed["now"] += seconds
        update(quote, "UPDATE middle_platform_outbound SET attempt_token=?", ("replacement-attempt-token",))
        persist_echo(quote, echo_event(quote, body))

    sleep = Mock(side_effect=replace_attempt)
    quote.patch.setattr(module.time, "sleep", sleep)
    with pytest.raises(module.ChannelExecutionError) as error:
        send(quote, body)
    assert error.value.code == "wecom_test_quote_attempt_lost"
    row, = quote.case.rows("middle_platform_outbound")
    assert row["attempt_token"] == "replacement-attempt-token" and row["state"] == "unknown"
    assert "local_echo" not in evidence(quote)["steps"]["quote"]
    assert [command["type"] for command in quote.commands] == [11035, 11068]


def test_locked_echo_database_keeps_unknown_without_attempting_the_mention(echo_quote):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    original = module.WeComTestQuoteExecutor._confirm_quote
    locked_path = quote.key.parent / "locked-echo.sqlite3"

    def locked(executor, *arguments, **keywords):
        connect = executor.connect
        with closing(sqlite3.connect(locked_path)) as connection:
            with closing(connect()) as source:
                source.backup(connection)
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("BEGIN EXCLUSIVE")
            executor.connect = lambda: sqlite3.connect(locked_path)
            try:
                return original(executor, *arguments, **keywords)
            finally:
                executor.connect = connect
                connection.rollback()

    quote.patch.setattr(module.WeComTestQuoteExecutor, "_confirm_quote", locked)
    assert_uncontinued(quote, send(quote, body))
    step = evidence(quote)["steps"]["quote"]
    assert step["confirmation_diagnostic"]["exception_type"] == "OperationalError"


def test_blocked_quote_never_attempts_echo_confirmation(echo_quote):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    confirm = Mock(side_effect=AssertionError("blocked quotes must not inspect local echoes"))
    quote.patch.setattr(module.WeComTestQuoteExecutor, "_confirm_quote", confirm)

    def blocked(command):
        if command["type"] == 11068:
            raise module.ChannelExecutionError("fixture-quote-blocked", 403)

    quote.on_response = blocked
    receipt = send(quote, body)
    assert receipt["state"] == "blocked" and receipt["steps"]["quote"]["reason"] == "fixture-quote-blocked"
    assert [command["type"] for command in quote.commands] == [11035, 11068]
    confirm.assert_not_called()


def test_late_echo_duplicate_and_restarted_executor_never_resume_an_unknown_attempt(echo_quote):
    quote, body = echo_quote
    receipt = send(quote, body)
    assert_uncontinued(quote, receipt)
    quote.clock.advance(1)
    persist_echo(quote, echo_event(quote, body))
    prior = deepcopy(quote.case.rows("middle_platform_outbound"))
    confirm = Mock(side_effect=AssertionError("previous attempts must not be confirmed or continued"))
    quote.patch.setattr(sys.modules["scrm_wecom_test_quote"].WeComTestQuoteExecutor, "_confirm_quote", confirm)
    assert send(quote, body) == receipt
    quote.start()
    assert send(quote, body) == receipt
    assert quote.case.rows("middle_platform_outbound") == prior
    assert [command["type"] for command in quote.commands] == [11035, 11068]
    confirm.assert_not_called()


def test_vendor_response_diagnostics_are_limited_and_exclude_arbitrary_payloads(echo_quote):
    quote, body = echo_quote
    secret = "private-machine-key-and-vendor-raw-body"
    quote.quote_response = {"type": 11068, "client": CLIENT, "code": 500, "error": secret,
                            "error_code": secret, "msg": secret, "token": secret,
                            "data": {"code": 501, "error": secret, "error_code": secret,
                                     "success": False, "raw_body": secret, "nested": {"secret": secret}}}
    assert_uncontinued(quote, send(quote, body))
    diagnostic = evidence(quote)["steps"]["quote"]["response_diagnostic"]
    assert diagnostic["response_kind"] == diagnostic["data_kind"] == "object"
    assert (diagnostic["type"], diagnostic["client"], diagnostic["code"], diagnostic["data_code"]) == (11068, CLIENT, 500, 501)
    assert all(diagnostic[field] is True for field in ("error", "error_code", "data_error", "data_error_code"))
    assert len(diagnostic["sha256"]) == 64 and int(diagnostic["sha256"], 16) >= 0
    assert secret not in json.dumps(evidence(quote)) and len(json.dumps(diagnostic)) < 1200
    assert "response_diagnostic" not in send(quote, body)["steps"]["quote"]


@pytest.mark.parametrize("response,kind", [
    ([], "array"), ("opaque-secret", "string"), (17, "number"), (True, "boolean"), (None, "null"),
])
def test_nonobject_sync_responses_keep_only_safe_type_and_digest(echo_quote, response, kind):
    quote, body = echo_quote
    quote.quote_response = response
    assert_uncontinued(quote, send(quote, body))
    diagnostic = evidence(quote)["steps"]["quote"]["response_diagnostic"]
    assert diagnostic["response_kind"] == kind
    assert len(diagnostic["sha256"]) == 64
    assert "opaque-secret" not in json.dumps(evidence(quote))


def test_vendor_transport_exception_saves_only_its_type_and_safe_http_diagnostics(echo_quote):
    quote, body = echo_quote
    module = sys.modules["scrm_wecom_test_quote"]
    raw = b"private-vendor-key-must-not-be-persisted"

    class RejectedResponse(io.BytesIO):
        status = 503

    def connection(host, port, *, timeout):
        vendor = quote.vendor_connection(host, port, timeout=timeout)
        original = vendor.request.side_effect

        def request(method, path, payload, headers):
            original(method, path, payload, headers)
            if json.loads(payload)["type"] == 11068:
                vendor.getresponse.return_value = RejectedResponse(raw)

        vendor.request.side_effect = request
        return vendor

    quote.patch.setattr(module, "HTTPConnection", connection)
    assert_uncontinued(quote, send(quote, body))
    diagnostic = evidence(quote)["steps"]["quote"]["response_diagnostic"]
    assert diagnostic["exception_type"] and diagnostic["http_status"] == 503
    assert diagnostic["response_bytes"] == len(raw) and diagnostic["sha256"] == hashlib.sha256(raw).hexdigest()
    assert raw.decode() not in json.dumps(evidence(quote))
