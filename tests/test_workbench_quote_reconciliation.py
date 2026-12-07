import hashlib
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from middle_platform.wecom_test_purchase_quote import INSPECT_PATH
from tests.test_wecom_test_purchase_quote import quote
from tests.test_wecom_workbench_ingress import wecom_workbench


def pending_reply(quote):
    quote.write_inventory(available=False)
    event_id = quote.buy()
    quote.quote_response = {"success": True}
    quote.run(300)
    assert quote.review(event_id)["test_quote_reply"]["status"] == "unknown"
    return event_id


def echo_receipt(quote):
    request, = quote.requests
    return {**{field: request[field] for field in (
                "scope", "binding_id", "account_id", "conversation_id", "source_event_id")},
            "action_key": "wecom-purchase-quote:" + request["source_event_id"].removeprefix("scrm:wecom:"),
            "quoted_message_id": request["message_id"], "state": "local_echo_confirmed",
            "proof_level": "local_echo_confirmed", "reason": "wecom_test_quote_local_echo_not_delivery",
            "receiver_visible": False, "recipient_read": False,
            "submission": {"state": "unknown", "reason": "wecom_test_quote_submission_unknown", "proof_level": "none"},
            "local_echo": {"status": "confirmed", "message_id": "840001", "observed_at": quote.clock(),
                           "text_sha256": hashlib.sha256(request["text"].encode("utf-8")).hexdigest()}}


def inspect_with(quote, receipt):
    calls = []

    def inspect(method, path, body):
        assert (method, path) == ("POST", INSPECT_PATH)
        calls.append(deepcopy(body))
        return deepcopy(receipt)

    quote.patch.setattr(quote.service.test_purchase_quotes.endpoint, "request", inspect)
    return calls


def test_workbench_reconciles_old_unknown_after_restart_without_resending(quote):
    event_id = pending_reply(quote)
    response = echo_receipt(quote)
    quote.start()
    calls = inspect_with(quote, response)
    quote.run(600)
    reply = quote.review(event_id)["test_quote_reply"]
    assert reply["status"] == "local_echo_confirmed"
    assert reply["reason"] == "native_quote_local_echo_not_delivered"
    assert reply["submission"] == response["submission"]
    assert reply["local_echo"] == response["local_echo"]
    assert reply["receiver_visible"] is reply["recipient_read"] is False
    assert calls == [{field: response[field] for field in (
        "scope", "binding_id", "account_id", "conversation_id", "source_event_id", "action_key", "quoted_message_id")}]
    quote.run(30)
    assert len(calls) == len(quote.requests) == 1
    assert [command["type"] for command in quote.commands] == [11035, 11068]


def test_concurrent_workbench_readback_preserves_one_action_and_never_resends(quote):
    event_id = pending_reply(quote)
    response = echo_receipt(quote)
    calls = inspect_with(quote, response)
    quote.clock.advance(15)
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda _index: quote.service.test_purchase_quotes.reconcile(), range(8)))
    reply = quote.review(event_id)["test_quote_reply"]
    assert calls and reply["status"] == "local_echo_confirmed"
    assert reply["submission"] == response["submission"] and reply["local_echo"] == response["local_echo"]
    assert len(quote.case.rows("middle_platform_outbound")) == len(quote.requests) == 1
    assert len(quote.commands) == 2


@pytest.mark.parametrize("field,value", [
    ("scope", "wrong-scope"), ("binding_id", "wrong-binding"), ("account_id", "wrong-account"),
    ("conversation_id", "R:wrong-group"), ("source_event_id", "wrong-source"),
    ("action_key", "wrong-action"), ("quoted_message_id", "wrong-original"),
    ("receiver_visible", True), ("recipient_read", True), ("proof_level", "submission"),
    ("submission", {"state": "confirmed", "reason": "invented", "proof_level": "delivery"}),
    ("submission", {"state": "blocked", "reason": "not_sent", "proof_level": "none"}),
    ("local_echo", {"status": "confirmed", "message_id": "840001", "observed_at": True}),
])
def test_workbench_rejects_mismatched_or_overstated_receipts(quote, field, value):
    event_id = pending_reply(quote)
    response = echo_receipt(quote)
    response[field] = value
    inspect_with(quote, response)
    quote.run(15)
    reply = quote.review(event_id)["test_quote_reply"]
    assert reply["status"] == "unknown" and "local_echo" not in reply
    assert len(quote.requests) == 1 and len(quote.commands) == 2


@pytest.mark.parametrize("field,value", [
    ("message_id", "820001"), ("message_id", "0"), ("message_id", "not-native"),
    ("message_id", str(2**64)), ("observed_at", float("nan")),
    ("message_id", "9" * 5000), ("observed_at", 9999999999),
    ("observed_at", float("inf")), ("observed_at", 0), ("text_sha256", "wrong-body"),
])
def test_workbench_requires_a_distinct_native_message_and_exact_body(quote, field, value):
    event_id = pending_reply(quote)
    response = echo_receipt(quote)
    response["local_echo"][field] = value
    inspect_with(quote, response)
    quote.run(15)
    assert quote.review(event_id)["test_quote_reply"]["status"] == "unknown"
    assert len(quote.commands) == 2


def test_unavailable_old_inspect_endpoint_keeps_unknown_without_retrying_send(quote):
    event_id = pending_reply(quote)
    calls = []

    def unavailable(method, path, body):
        assert path == INSPECT_PATH
        calls.append(body)
        raise OSError("older quote service has no receipt inspection endpoint")

    quote.patch.setattr(quote.service.test_purchase_quotes.endpoint, "request", unavailable)
    quote.run(15)
    quote.run()
    assert len(calls) == 1
    quote.run(15)
    assert len(calls) == 2
    assert quote.review(event_id)["test_quote_reply"]["status"] == "unknown"
    assert len(quote.requests) == 1 and len(quote.commands) == 2
