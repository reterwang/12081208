import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from tests.test_scrm_local_test_quote import MACHINE_HEADERS, local_quote, quote_body, send_local
from tests.test_wecom_test_purchase_quote import OTHER, TOKEN, quote
from tests.test_wecom_workbench_ingress import ACCOUNT, CLIENT, GROUP, callback, post_callback, wecom_workbench


def attempt(quote, *, submitted=False):
    quote.write_inventory(available=False)
    event_id = quote.buy(sender_name="Synthetic buyer", source="wecom_receive", event_type=2000, is_self=False)
    if not submitted:
        quote.quote_response = {"type": 11068, "data": {"status": "opaque-native-response"}}
    quote.run(300)
    body = next(request for request in quote.requests if "text" in request)
    row, = quote.case.rows("middle_platform_outbound")
    assert row["state"] == ("submitted" if submitted else "unknown")
    return {**{field: body[field] for field in ("scope", "binding_id", "account_id", "conversation_id")},
            "source_event_id": event_id, "action_key": row["action_key"], "quoted_message_id": body["message_id"]}


def inspect(quote, body, *, token=TOKEN, address="127.0.0.1"):
    status, data = post_callback(quote.scrm, body, path=quote.scrm.WECOM_TEST_QUOTE_INSPECT_PATH,
                                 headers={"Authorization": "Bearer " + token}, address=address)
    return status, json.loads(data)


def echo_event(quote, *, message="920001", wrapped=False):
    row, = quote.case.rows("middle_platform_outbound")
    text = row["text"]
    event = callback(message, int(quote.clock()), sender=ACCOUNT, text=text)
    data = event["data"]
    data.update(direction="out", receiver=GROUP, source="wecom_receive", event_type=2000, is_self=True)
    data["quote"] = {"display_text": text, "fields": [{"number": 2, "utf8": "885533"}], "status": "wire_decoded"}
    if wrapped:
        original = next(item for item in quote.case.rows("messages") if item["message_id"] == "820001")
        source = json.loads(original["raw_json"])["data"]
        display = '"' + source["sender_name"] + '：\n' + source["content"] + '"\n------\n' + text
        data["quote"]["display_text"] = display
        data.update(content="[引用消息] " + display, summary="[引用消息] " + display,
                    real_content="", text="", segments=[], content_status="partial", extra_content_status="wire_decoded")
    return event


def persist_echo(quote, event):
    quote.patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    assert quote.case.submit(event) == (200, b"ok")


def update(quote, statement, parameters=()):
    with closing(quote.scrm.db_connect()) as connection, connection:
        connection.execute(statement, parameters)


def unconfirmed(quote, body):
    status, receipt = inspect(quote, body)
    assert status == 200 and receipt["state"] == "unknown" and receipt["proof_level"] == "none"
    assert receipt["reason"] == "wecom_test_quote_submission_unknown"
    assert receipt["submission"] == {"state": "unknown", "reason": receipt["reason"], "proof_level": "none"}
    assert "local_echo" not in receipt
    assert receipt["receiver_visible"] is False and receipt["recipient_read"] is False
    return receipt


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("submitted", [False, True])
def test_exact_native_echo_preserves_submission_and_does_not_prove_delivery(quote, wrapped, submitted):
    body = attempt(quote, submitted=submitted)
    prior, = quote.case.rows("middle_platform_outbound")
    assert json.loads(prior["evidence_json"])["submission_response"] == quote.quote_response
    quote.clock.advance(1)
    event = echo_event(quote, wrapped=wrapped)
    persist_echo(quote, event)
    status, receipt = inspect(quote, body)
    assert status == 200 and receipt["state"] == receipt["proof_level"] == "local_echo_confirmed"
    assert receipt["reason"] == "wecom_test_quote_local_echo_not_delivery"
    assert receipt["submission"] == {"state": prior["state"], "reason": prior["error_code"], "proof_level": prior["proof_level"]}
    assert all(receipt[field] == body[field] for field in body)
    assert receipt["local_echo"] == {"status": "confirmed", "message_id": event["data"]["server_id"],
                                    "observed_at": int(quote.clock()), "client_id": CLIENT,
                                    "text_sha256": hashlib.sha256(prior["text"].encode("utf-8")).hexdigest()}
    assert receipt["receiver_visible"] is False and receipt["recipient_read"] is False
    assert quote.case.rows("middle_platform_outbound") == [prior]
    assert [command["type"] for command in quote.commands] == [11035, 11068]


def test_missing_then_late_echo_is_visible_without_resubmitting(quote):
    body = attempt(quote)
    unconfirmed(quote, body)
    quote.clock.advance(2)
    persist_echo(quote, echo_event(quote))
    assert inspect(quote, body)[1]["state"] == "local_echo_confirmed"
    assert len(quote.commands) == 2


@pytest.mark.parametrize("submitted", [False, True])
def test_native_callback_and_http_inspection_reconcile_the_workbench_without_another_send(quote, submitted):
    body = attempt(quote, submitted=submitted)
    previous = quote.review(body["source_event_id"])["test_quote_reply"]
    assert previous["status"] == ("submitted" if submitted else "unknown")
    original = quote.case.rows("middle_platform_outbound")
    quote.clock.advance(1)
    event = echo_event(quote, message="920101", wrapped=True)
    persist_echo(quote, event)
    status, receipt = inspect(quote, body)
    assert status == 200 and receipt["state"] == "local_echo_confirmed"
    quote.run(15)
    assert quote.inspections == [body]
    snapshot = quote.review(body["source_event_id"])["test_quote_reply"]
    assert snapshot["status"] == "local_echo_confirmed"
    assert snapshot["submission"] == previous["submission"] == receipt["submission"]
    assert snapshot["local_echo"] == receipt["local_echo"]
    assert snapshot["receiver_visible"] is False and snapshot["recipient_read"] is False
    quote.start()
    quote.run(86400)
    assert quote.review(body["source_event_id"])["test_quote_reply"]["status"] == "local_echo_confirmed"
    assert len(quote.commands) == 2 and len(quote.requests) == 1 and quote.inspections == [body]
    assert quote.case.rows("middle_platform_outbound") == original


@pytest.mark.parametrize("field,value", [
    ("scope", "wrong-scope"), ("binding_id", "wrong-binding"), ("account_id", "wrong-account"),
    ("conversation_id", OTHER), ("quoted_message_id", "wrong-target"),
])
def test_inspect_rejects_changed_route_or_identity_without_writing(quote, field, value):
    body = attempt(quote)
    prior = quote.case.rows("middle_platform_outbound")
    assert inspect(quote, {**body, field: value})[0] == 403
    assert quote.case.rows("middle_platform_outbound") == prior and len(quote.commands) == 2


@pytest.mark.parametrize("change", ["extra", "missing", "wrong_key", "bad_source"])
def test_inspect_body_is_exact_and_does_not_accept_send_parameters(quote, change):
    body = attempt(quote)
    if change == "extra":
        body["expires_at"] = int(quote.clock()) + 60
    elif change == "missing":
        del body["quoted_message_id"]
    elif change == "wrong_key":
        body["action_key"] = "wecom-purchase-quote:wrong"
    else:
        body["source_event_id"] = "unverified-source"
    assert inspect(quote, body)[0] == 400
    assert len(quote.commands) == 2


def test_missing_action_is_not_created_by_inspection(quote):
    body = attempt(quote)
    update(quote, "DELETE FROM middle_platform_outbound")
    assert inspect(quote, body)[0] == 404
    assert not quote.case.rows("middle_platform_outbound") and len(quote.commands) == 2


@pytest.mark.parametrize("problem", [
    "account", "binding", "scope", "group", "client", "type", "personal", "history", "replay", "recovery",
    "direction", "sender", "receiver", "target", "no_target", "ambiguous_target", "body", "content", "partial_only",
])
def test_unverified_native_echo_never_changes_original_unknown(quote, problem):
    body = attempt(quote)
    quote.clock.advance(1)
    event = echo_event(quote)
    data = event["data"]
    if problem in {"account", "binding", "scope"}:
        data[{"account": "account_id", "binding": "binding_id", "scope": "scope"}[problem]] = "wrong-identity"
    elif problem == "group":
        data["conversation_id"] = OTHER
    elif problem == "client":
        event["client"] = CLIENT + 1
    elif problem == "type":
        event["type"] = 11042
    elif problem == "personal":
        event["channel"] = "personal"
    elif problem in {"history", "replay"}:
        data["history" if problem == "history" else "is_replay"] = True
    elif problem == "recovery":
        data["delivery_mode"] = "recovery"
    elif problem == "direction":
        data["direction"] = "in"
    elif problem == "sender":
        data["sender"] = "other-sender"
    elif problem == "receiver":
        data["receiver"] = "other-receiver"
    elif problem == "target":
        data["quote"]["fields"][0]["utf8"] = "885534"
    elif problem == "no_target":
        data["quote"]["fields"] = []
    elif problem == "ambiguous_target":
        data["quote"]["fields"].append({"number": 2, "utf8": "885533"})
    elif problem == "body":
        data["quote"]["display_text"] += "additional text"
        data["content"] = data["quote"]["display_text"]
    elif problem == "content":
        data["content"] += "additional text"
    else:
        data.pop("quote")
        data["content_status"] = "partial"
    persist_echo(quote, event)
    unconfirmed(quote, body)
    assert len(quote.commands) == 2


@pytest.mark.parametrize("origin", ["source", "echo"])
@pytest.mark.parametrize("field,value", [
    ("is_self", True), ("is_self", False), ("is_self", "false"), ("is_self", "true"), ("is_self", 0), ("is_self", 1),
    ("source", "personal"), ("source", "wecom_receive"), ("event_type", 2000),
    ("event_type", 11042), ("event_type", "11041"), ("event_type", 11041),
])
def test_native_identity_metadata_and_vendor_event_type_are_distinct(quote, origin, field, value):
    body = attempt(quote)
    if origin == "source":
        original = next(item for item in quote.case.rows("messages") if item["message_id"] == "820001")
        raw = json.loads(original["raw_json"])
        raw["data"][field] = value
        update(quote, "UPDATE messages SET raw_json=? WHERE message_id=?", (json.dumps(raw), "820001"))
    quote.clock.advance(1)
    event = echo_event(quote)
    if origin == "echo":
        event["data"][field] = value
    persist_echo(quote, event)
    agrees = (value is (origin == "echo") if field == "is_self"
              else value == "wecom_receive" if field == "source" else True)
    if agrees:
        assert inspect(quote, body)[1]["state"] == "local_echo_confirmed"
    else:
        unconfirmed(quote, body)


@pytest.mark.parametrize("message", ["not-a-native-id", "0", "-1", "1.0", str(2**64), "１２３"])
def test_only_positive_decimal_uint64_native_echo_ids_can_be_confirmed(quote, message):
    body = attempt(quote)
    quote.clock.advance(1)
    persist_echo(quote, echo_event(quote, message=message))
    unconfirmed(quote, body)


def test_legacy_native_callbacks_without_optional_transport_metadata_remain_inspectable(quote):
    body = attempt(quote)
    original = next(item for item in quote.case.rows("messages") if item["message_id"] == "820001")
    raw = json.loads(original["raw_json"])
    quote.clock.advance(1)
    event = echo_event(quote)
    for data in (raw["data"], event["data"]):
        for field in ("source", "event_type", "is_self"):
            data.pop(field)
    update(quote, "UPDATE messages SET raw_json=? WHERE message_id=?", (json.dumps(raw), "820001"))
    persist_echo(quote, event)
    assert inspect(quote, body)[1]["state"] == "local_echo_confirmed"


@pytest.mark.parametrize("problem", [
    "name", "source_text", "append", "separator", "prefix", "summary", "status", "target", "real_content", "segments",
])
def test_wrapped_echo_requires_the_entire_known_native_shape(quote, problem):
    body = attempt(quote)
    quote.clock.advance(1)
    event = echo_event(quote, wrapped=True)
    data = event["data"]
    if problem in {"name", "source_text", "append", "separator"}:
        display = data["quote"]["display_text"]
        if problem == "name":
            display = display.replace("Synthetic buyer", "Unrelated buyer", 1)
        elif problem == "source_text":
            display = display.replace("求购", "出售", 1)
        elif problem == "append":
            display += "\nmore text"
        else:
            display = display.replace('"\n------\n', '"\n------\n------\n', 1)
        data["quote"]["display_text"] = display
        data["content"] = data["summary"] = "[引用消息] " + display
    elif problem == "prefix":
        data["content"] = data["summary"] = data["content"].removeprefix("[引用消息] ")
    elif problem == "summary":
        data["summary"] += "changed"
    elif problem == "status":
        data["quote"]["status"] = "unverified"
    elif problem == "target":
        data["quote"]["fields"][0]["utf8"] = "885534"
    elif problem == "real_content":
        data["real_content"] = "unexpected text"
    else:
        data["segments"] = [{"text": "unverified"}]
    persist_echo(quote, event)
    unconfirmed(quote, body)


@pytest.mark.parametrize("problem", ["source_pending", "source_missing", "source_raw_target", "duplicate_source_reference", "duplicate_echo"])
def test_source_acceptance_and_unique_native_evidence_are_required(quote, problem):
    body = attempt(quote)
    if problem == "source_pending":
        update(quote, "UPDATE middle_platform_source_outbox SET status='pending'")
    elif problem == "source_missing":
        update(quote, "DELETE FROM middle_platform_source_outbox")
    elif problem == "source_raw_target":
        original = next(item for item in quote.case.rows("messages") if item["message_id"] == "820001")
        raw = json.loads(original["raw_json"])
        raw["data"]["clientMsgId"] = "885534"
        update(quote, "UPDATE messages SET raw_json=? WHERE message_id=?", (json.dumps(raw), "820001"))
    elif problem == "duplicate_source_reference":
        quote.buy(message="820009")
    quote.clock.advance(1)
    persist_echo(quote, echo_event(quote))
    if problem == "duplicate_echo":
        persist_echo(quote, echo_event(quote, message="920002"))
    unconfirmed(quote, body)


@pytest.mark.parametrize("problem", ["too_old", "too_late", "delayed_receipt", "before_submission", "future_receipt"])
def test_echo_timing_is_bound_to_the_original_submission_not_inspection_time(quote, problem):
    body = attempt(quote)
    quote.clock.advance(1)
    event = echo_event(quote)
    if problem == "too_old":
        event["data"]["send_time"] -= 2
    elif problem == "too_late":
        quote.clock.advance(61)
        event["data"]["send_time"] = int(quote.clock())
    elif problem == "delayed_receipt":
        quote.clock.advance(31)
    persist_echo(quote, event)
    if problem in {"before_submission", "future_receipt"}:
        timestamp = int(quote.clock()) + (-2 if problem == "before_submission" else 1)
        update(quote, "UPDATE messages SET received_at=? WHERE message_id=?", (timestamp, "920001"))
    unconfirmed(quote, body)


@pytest.mark.parametrize("legacy", [False, True])
def test_inspection_after_restart_is_idempotent_concurrent_and_cannot_send(quote, legacy):
    body = attempt(quote)
    quote.clock.advance(1)
    event = echo_event(quote, wrapped=True)
    persist_echo(quote, event)
    persist_echo(quote, event)
    if legacy:
        row, = quote.case.rows("middle_platform_outbound")
        evidence = json.loads(row["evidence_json"])
        evidence = {field: evidence[field] for field in ("source_event_id", "quoted_message_id")}
        update(quote, "UPDATE middle_platform_outbound SET evidence_json=?", (json.dumps(evidence),))
    prior = quote.case.rows("middle_platform_outbound")
    quote.clock.advance(86400)
    quote.start()
    quote.scrm.WECOM_QUOTE_SESSION.live_since = None
    quote.update_client(online=False, client_id=CLIENT + 1, updated_at=int(quote.clock()) + 100)
    quote.patch.setitem(quote.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_START_AT", int(quote.clock()) + 100)
    quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "device_lease_authorized", quote.case.forbidden)
    quote.patch.setattr(quote.scrm, "wecom_test_quote_command", quote.case.forbidden)
    with ThreadPoolExecutor(max_workers=4) as executor:
        receipts = list(executor.map(lambda _index: inspect(quote, body), range(8)))
    assert all(result == receipts[0] for result in receipts)
    assert receipts[0][0] == 200 and receipts[0][1]["state"] == "local_echo_confirmed"
    assert quote.case.rows("middle_platform_outbound") == prior and len(quote.commands) == 2


def test_inspection_during_submission_does_not_overwrite_the_synchronous_result(quote):
    quote.write_inventory(available=False)
    event_id = quote.buy(sender_name="Synthetic buyer")
    replies = []

    def while_sending(command):
        if command["type"] != 11068:
            return
        request = next(item for item in quote.requests if "text" in item)
        row, = quote.case.rows("middle_platform_outbound")
        body = {**{field: request[field] for field in ("scope", "binding_id", "account_id", "conversation_id")},
                "source_event_id": event_id, "quoted_message_id": request["message_id"], "action_key": row["action_key"]}
        persist_echo(quote, echo_event(quote))
        replies.append(inspect(quote, body))

    quote.on_response = while_sending
    quote.run(300)
    assert replies[0][0] == 200 and replies[0][1]["state"] == "local_echo_confirmed"
    assert replies[0][1]["submission"]["state"] == "unknown"
    row, = quote.case.rows("middle_platform_outbound")
    assert row["state"] == "submitted" and row["proof_level"] == "submission" and row["error_code"] == ""
    assert json.loads(row["evidence_json"])["submission_response"] == quote.quote_response


def test_inspection_keeps_local_machine_authorization_and_independent_key(quote):
    body = attempt(quote)
    assert inspect(quote, body, token="wrong-key")[0] == 401
    assert inspect(quote, body, address="192.0.2.1")[0] == 403
    quote.patch.setenv("MIDDLE_PLATFORM_EXECUTOR_KEY", TOKEN)
    assert inspect(quote, body)[0] == 401
    assert len(quote.commands) == 2


def test_local_read_only_mode_exposes_only_the_exact_machine_inspection_path(local_quote, quote_body):
    quote = local_quote
    sent = json.loads(send_local(quote, quote_body)[1])
    body = {field: sent[field] for field in ("scope", "binding_id", "account_id", "conversation_id", "source_event_id",
                                           "action_key", "quoted_message_id")}
    path = quote.scrm.WECOM_TEST_QUOTE_INSPECT_PATH
    status, response, _ = send_local(quote, body, path=path)
    assert status == 200 and json.loads(response)["submission"] == sent["submission"]
    for headers, peer, target in (
        (MACHINE_HEADERS, "192.0.2.1", path), (MACHINE_HEADERS, "::1", path),
        (MACHINE_HEADERS, "127.0.0.1", path + "?other=1"),
        ((*MACHINE_HEADERS, ("Origin", "http://cross-site.invalid")), "127.0.0.1", path),
        ((*MACHINE_HEADERS, MACHINE_HEADERS[1]), "127.0.0.1", path),
    ):
        assert send_local(quote, body, headers=headers, peer=peer, path=target)[0] == 403
    assert len(quote.commands) == 2
