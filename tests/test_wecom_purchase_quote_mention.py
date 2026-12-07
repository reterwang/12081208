"""Offline acceptance of optional author mentions and separate submission evidence."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from tests.test_scrm_local_test_quote import local_quote, send_local
from tests.test_scrm_quote_reconciliation import attempt, echo_event, inspect, persist_echo
from tests.test_wecom_test_purchase_quote import quote
from tests.test_wecom_workbench_ingress import BUYER, CLIENT, GROUP, wecom_workbench


OPERATION = "native_quote_then_mention"


@pytest.mark.parametrize("available", [True, False])
@pytest.mark.parametrize("fixture", ["quote", "local_quote"])
def test_optional_author_mention_uses_verified_buyer_and_is_never_replayed(request, fixture, available):
    pilot = request.getfixturevalue(fixture)
    pilot.set_rules(purchase_reply_mention=True)
    pilot.write_inventory(available=available)
    pilot.offer()
    event_id = pilot.buy(sender_name="A display nickname, not a mention target")
    pilot.run(300)
    row = pilot.review(event_id)
    assert row["state"] == ("matched" if available else "empty")
    assert row["reply_preview"]["operation"] == OPERATION
    assert row["reply_preview"]["mention_member_ids"] == [BUYER]
    result = row["test_quote_reply"]
    assert result["status"] == result["submission"]["state"] == "submitted"
    assert result["operation"] == OPERATION and result["mention_member_ids"] == [BUYER]
    assert {step["state"] for step in result["steps"].values()} == {"submitted"}
    assert result["receiver_visible"] is result["recipient_read"] is False
    assert [command["type"] for command in pilot.commands] == [11035, 11068, 11069]
    assert pilot.commands[-1] == {"type": 11069, "client": CLIENT,
        "data": {"conversation_id": GROUP, "content": "请查看上面的回复。", "at_list": [BUYER]}}
    body, = pilot.requests
    assert body["mention_author"] is True
    def replay(payload):
        return send_local(pilot, payload)[:2] if fixture == "local_quote" else pilot.send_again(payload)

    with ThreadPoolExecutor(max_workers=3) as executor:
        repeats = list(executor.map(replay, [body] * 3))
    assert all(status == 200 and json.loads(data)["state"] == "submitted" for status, data in repeats)
    pilot.start()
    pilot.run(60)
    assert len(pilot.commands) == 3 and len(pilot.requests) == 1
    pilot.case.forbidden.assert_not_called()


@pytest.mark.parametrize("step", ["quote", "mention"])
@pytest.mark.parametrize("failure", ["timeout", "opaque", "wrong_type", "wrong_client", "nested_error", "bool_code"])
def test_step_uncertainty_is_saved_independently_and_never_retried(quote, step, failure):
    quote.set_rules(purchase_reply_mention=True)
    quote.write_inventory(available=False)
    event_id = quote.buy()
    command_id = 11068 if step == "quote" else 11069
    if failure == "timeout":
        def timeout(command):
            if command["type"] == command_id:
                raise TimeoutError("synthetic lost response")

        quote.on_response = timeout
    else:
        response = {"type": command_id, "code": 200, "client": CLIENT}
        if failure == "opaque":
            response = {"success": True}
        elif failure == "wrong_type":
            response["type"] = 11029
        elif failure == "wrong_client":
            response["client"] = CLIENT + 1
        elif failure == "bool_code":
            response["code"] = True
        else:
            response["data"] = {"success": False}
        setattr(quote, step + "_response", response)
    quote.run(300)
    result = quote.review(event_id)["test_quote_reply"]
    assert result["status"] == ("unknown" if step == "quote" else "partial")
    assert result["steps"][step]["state"] == "unknown"
    if step == "quote":
        assert result["steps"]["mention"]["state"] == "not_sent"
    else:
        assert result["steps"]["quote"]["state"] == "submitted"
    body, = quote.requests
    assert json.loads(quote.send_again(body)[1])["state"] == result["status"]
    quote.start()
    quote.run(60)
    assert [command["type"] for command in quote.commands] == ([11035, 11068] if step == "quote" else [11035, 11068, 11069])
    assert len(quote.requests) == 1
    evidence = json.loads(quote.case.rows("middle_platform_outbound")[0]["evidence_json"])
    assert evidence["steps"][step]["state"] == "unknown"
    if failure != "timeout":
        assert evidence["steps"][step]["response"] == response


def test_interruption_between_steps_preserves_progress_without_late_mention(quote):
    quote.set_rules(purchase_reply_mention=True)
    quote.write_inventory(available=False)
    event_id = quote.buy()
    original = quote.scrm.wecom_test_quote_command

    def interrupted(client, command, data, **options):
        if command == 11069:
            raise SystemExit("synthetic process interruption before the mention request")
        return original(client, command, data, **options)

    quote.patch.setattr(quote.scrm, "wecom_test_quote_command", interrupted)
    with pytest.raises(SystemExit):
        quote.run(300)
    row, = quote.case.rows("middle_platform_outbound")
    evidence = json.loads(row["evidence_json"])
    assert row["state"] == "sending"
    assert evidence["steps"]["quote"]["state"] == "submitted"
    assert evidence["steps"]["mention"]["state"] == "unknown"
    quote.patch.setattr(quote.scrm, "wecom_test_quote_command", original)
    body, = quote.requests
    assert json.loads(quote.send_again(body)[1])["state"] == "partial"
    quote.start()
    quote.run(60)
    result = quote.review(event_id)["test_quote_reply"]
    assert result["status"] == "partial" and result["steps"]["mention"]["state"] == "unknown"
    assert [command["type"] for command in quote.commands] == [11035, 11068]
    assert len(quote.requests) == 1


@pytest.mark.parametrize("change", ["lease", "client", "expired", "disabled"])
def test_mention_rechecks_current_channel_guards_after_quote_submission(quote, change):
    quote.set_rules(purchase_reply_mention=True)
    quote.write_inventory(available=False)
    event_id = quote.buy()

    def revoke(command):
        if command["type"] != 11068:
            return
        if change == "lease":
            quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
        elif change == "client":
            quote.update_client(client_id=CLIENT + 1)
        elif change == "disabled":
            quote.patch.setenv("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED", "false")
        else:
            quote.clock.advance(61)

    quote.on_response = revoke
    quote.run(300)
    result = quote.review(event_id)["test_quote_reply"]
    assert result["status"] == "partial"
    assert result["steps"]["quote"]["state"] == "submitted"
    assert result["steps"]["mention"]["state"] == "blocked"
    assert [command["type"] for command in quote.commands] == [11035, 11068]


def test_quote_echo_does_not_trigger_or_prove_a_missing_mention(quote):
    quote.set_rules(purchase_reply_mention=True)
    body = attempt(quote)
    original = quote.case.rows("middle_platform_outbound")
    quote.clock.advance(1)
    persist_echo(quote, echo_event(quote, wrapped=True))
    status, receipt = inspect(quote, body)
    assert status == 200 and receipt["state"] == "partial"
    assert receipt["proof_level"] == "local_echo_confirmed"
    assert receipt["submission"]["state"] == receipt["steps"]["quote"]["state"] == "unknown"
    assert receipt["steps"]["mention"]["state"] == "not_sent"
    quote.run(15)
    result = quote.review(body["source_event_id"])["test_quote_reply"]
    assert result["status"] == "partial" and result["local_echo"]["status"] == "confirmed"
    assert result["submission"] == receipt["submission"]
    quote.start()
    quote.run(86400)
    assert [command["type"] for command in quote.commands] == [11035, 11068]
    assert quote.case.rows("middle_platform_outbound") == original


def test_quote_echo_preserves_an_uncertain_mention_and_original_submission(quote):
    quote.set_rules(purchase_reply_mention=True)
    quote.write_inventory(available=False)
    event_id = quote.buy(sender_name="Synthetic buyer")
    quote.mention_response = {"type": 11069, "data": {"status": "opaque"}}
    quote.run(300)
    previous = quote.review(event_id)["test_quote_reply"]
    quote.clock.advance(1)
    persist_echo(quote, echo_event(quote, wrapped=True))
    quote.run(15)
    result = quote.review(event_id)["test_quote_reply"]
    assert result["status"] == "partial" and result["local_echo"]["status"] == "confirmed"
    assert result["steps"] == previous["steps"] and result["submission"] == previous["submission"]
    assert result["steps"]["mention"]["state"] == "unknown"
    quote.run(30)
    assert len(quote.inspections) == 2 and len(quote.commands) == 3


def test_quote_echo_does_not_stop_readback_of_a_later_mention_receipt(quote):
    quote.set_rules(purchase_reply_mention=True)
    quote.write_inventory(available=False)
    event_id = quote.buy(sender_name="Synthetic buyer")
    quote.mention_response = {"success": True}
    quote.run(300)
    quote.clock.advance(1)
    persist_echo(quote, echo_event(quote, wrapped=True))
    quote.run(15)
    previous = quote.review(event_id)["test_quote_reply"]
    assert previous["status"] == "partial" and previous["local_echo"]["status"] == "confirmed"
    original = quote.service.test_purchase_quotes.endpoint.request

    def later_receipt(method, path, body):
        receipt = original(method, path, body)
        receipt["steps"]["mention"].update(state="submitted", reason="", proof_level="submission")
        receipt.update(state="submitted", reason="", proof_level="submission",
                       submission={"state": "submitted", "reason": "", "proof_level": "submission"})
        return receipt

    quote.patch.setattr(quote.service.test_purchase_quotes.endpoint, "request", later_receipt)
    quote.run(15)
    result = quote.review(event_id)["test_quote_reply"]
    assert result["status"] == "submitted" and result["steps"]["mention"]["state"] == "submitted"
    assert result["local_echo"] == previous["local_echo"]
    quote.run(30)
    assert len(quote.inspections) == 2 and len(quote.commands) == 3 and len(quote.requests) == 1


def test_changing_setting_after_decision_or_submission_does_not_add_a_late_mention(quote):
    quote.write_inventory(available=False)
    event_id = quote.buy()
    quote.run(300)
    quote.set_rules(purchase_reply_mention=True)
    quote.run(15)
    assert quote.review(event_id)["test_quote_reply"]["operation"] == "native_quote"
    assert len(quote.commands) == 2
    assert quote.send_again({**quote.requests[0], "mention_author": True})[0] == 409
    quote.clock.advance(1)
    next_id = quote.buy(message="820010")
    quote.service.test_purchase_quotes.run = lambda: None
    quote.run(300)
    quote.set_rules(purchase_reply_mention=False)
    quote.service.test_purchase_quotes._attempt(quote.decision(next_id))
    result = quote.review(next_id)["test_quote_reply"]
    assert result["status"] == "not_sent" and result["reason"] == "test_quote_preview_changed"
    assert {step["state"] for step in result["steps"].values()} == {"not_sent"}
    assert len(quote.commands) == 2


@pytest.mark.parametrize("bad_flag", [1, "true", "false", None, [], {}])
def test_channel_requires_a_real_boolean_before_creating_or_sending(quote, bad_flag):
    quote.write_inventory(available=False)
    event_id = quote.buy()
    quote.service.test_purchase_quotes.run = lambda: None
    quote.run(300)
    body, reason = quote.service.test_purchase_quotes._prepare(quote.decision(event_id))
    assert reason is None
    assert quote.send_again({**body, "mention_author": bad_flag})[0] == 400
    assert not quote.commands and not quote.case.rows("middle_platform_outbound")


@pytest.mark.parametrize("problem", ["operation", "member", "command", "quote_proof", "submission", "top_state", "legacy"])
def test_workbench_rejects_mismatched_or_incomplete_combined_receipts(quote, problem):
    quote.set_rules(purchase_reply_mention=True)
    quote.write_inventory(available=False)
    event_id = quote.buy()
    endpoint = quote.service.test_purchase_quotes.endpoint
    original = endpoint.request

    def corrupt(method, path, body):
        receipt = deepcopy(original(method, path, body))
        if problem == "operation":
            receipt["operation"] = "other"
        elif problem == "member":
            receipt["mention_member_ids"] = ["wrong-author"]
        elif problem == "command":
            receipt["steps"]["mention"]["command"] = 11029
        elif problem == "quote_proof":
            receipt["steps"]["quote"]["proof_level"] = "none"
        elif problem == "submission":
            receipt["submission"]["state"] = "unknown"
        elif problem == "top_state":
            receipt["state"] = "local_echo_confirmed"
        else:
            for field in ("operation", "mention_member_ids", "steps"):
                receipt.pop(field)
        return receipt

    quote.patch.setattr(endpoint, "request", corrupt)
    quote.run(300)
    assert quote.review(event_id)["test_quote_reply"]["status"] == "unknown"
    quote.run(15)
    assert quote.review(event_id)["test_quote_reply"]["status"] == "unknown"
    assert len(quote.commands) == 3 and len(quote.requests) == 1
