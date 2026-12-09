"""Offline acceptance of optional author mentions and separate submission evidence."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy

import pytest

from tests.test_scrm_local_test_quote import local_quote, send_local
from tests.test_scrm_quote_echo_sequence import echo_event as native_echo_event, persist_echo as persist_native_echo
from tests.test_wecom_test_purchase_quote import quote
from tests.test_wecom_workbench_ingress import BUYER, CLIENT, GROUP, post_callback, wecom_workbench
from tests.test_wecom_test_purchase_quote import TOKEN


OPERATION = "native_quote_then_mention"


@pytest.mark.parametrize("branch", ["matched", "empty"])
@pytest.mark.parametrize("quote_enabled,mention_enabled", [(True, True), (True, False), (False, True), (False, False)])
def test_csv_first_lookup_uses_shared_configuration_through_scrm(quote, branch, quote_enabled, mention_enabled):
    path = "/api/workbench/bridge/wecom-reply-configuration"
    client = quote.trade.client
    scenario = "purchase_first_" + branch
    configuration = client.get(path).json["scenarios"][scenario]
    group, = configuration["routes"]
    draft = {"scenario": scenario, "route": quote.route,
             "expected_version": group["version"], "expected_global_version": configuration["global"]["version"],
             "modes": {field: "override" for field in group["values"]}, "variables": {"提示": {"mode": "override", "value": "{字面} @other"}},
             "values": {"quote_enabled": quote_enabled, "mention_enabled": mention_enabled,
                        "quote_text": "引用 {提示}", "mention_text": "艾特 {提示}"}}
    response = client.put(path, json=draft, headers=quote.trade.csrf)
    assert response.status_code == 200, response.json
    assert client.put(path, json=draft, headers=quote.trade.csrf).status_code == 409
    quote.write_inventory(available=branch == "matched")
    quote.offer()
    event_id = quote.buy(sender_name="not the target")
    quote.run(300)
    row = quote.review(event_id)
    assert row["state"] == branch
    result = row["test_quote_reply"]
    assert result["reply_plan"]["config_versions"]["group"] == response.json["routes"][0]["version"]
    assert result["status"] == ("submitted" if quote_enabled or mention_enabled else "not_sent")
    assert result["receiver_visible"] is False and result["recipient_read"] is False
    assert [command["type"] for command in quote.commands] == ([11035] if quote_enabled or mention_enabled else []) + [
        code for code, enabled in ((11068, quote_enabled), (11069, mention_enabled)) if enabled]
    for command in quote.commands[1:]:
        if command["type"] == 11068:
            assert command["data"]["message_id"] == row["message_id"]
            assert command["data"]["text"].endswith("引用 {字面} @other")
        else:
            assert command["data"]["at_list"] == [BUYER]
            assert command["data"]["content"].endswith("艾特 {字面} @other")
    for name, enabled in (("quote", quote_enabled), ("mention", mention_enabled)):
        assert result["steps"][name]["state"] == ("submitted" if enabled else "not_sent")
        if not enabled:
            assert result["steps"][name]["reason"] == "configured_disabled"
    if quote.requests:
        body, = quote.requests
        assert json.loads(quote.send_again(body)[1])["state"] == "submitted"
    quote.case.forbidden.assert_not_called()


def test_configured_unknown_quote_never_continues_after_hot_save(quote):
    path = "/api/workbench/bridge/wecom-reply-configuration"
    client, headers = quote.trade.client, quote.trade.csrf
    scenario = "purchase_first_empty"
    config = client.get(path).json["scenarios"][scenario]
    draft = {"scenario": scenario, "route": None, "modes": {},
             "expected_version": config["global"]["version"], "expected_global_version": config["global"]["version"],
             "values": {"quote_enabled": True, "mention_enabled": True, "quote_text": "旧引用", "mention_text": "旧艾特"}}
    first = client.put(path, json=draft, headers=headers)
    assert first.status_code == 200, first.json
    quote.write_inventory(available=False)
    old = quote.buy()
    quote.quote_response = {"type": 11068, "data": {"status": "unverified"}}
    quote.run(300)
    before = quote.review(old)["test_quote_reply"]
    assert before["steps"]["quote"]["state"] == "unknown" and before["steps"]["mention"]["state"] == "not_sent"
    assert [command["type"] for command in quote.commands] == [11035, 11068]
    draft["expected_version"] = draft["expected_global_version"] = first.json["global"]["version"]
    draft["values"].update(quote_enabled=False, mention_text="新艾特")
    second = client.put(path, json=draft, headers=headers)
    assert second.status_code == 200, second.json
    fresh = quote.buy(message="820202")
    quote.run(300)
    assert [command["type"] for command in quote.commands] == [11035, 11068, 11035, 11069]
    assert quote.commands[-1]["data"]["content"].endswith("新艾特")
    after = quote.review(old)["test_quote_reply"]
    assert after["reply_plan"] == before["reply_plan"] and after["steps"] == before["steps"]
    assert len(quote.requests) == 2
    assert quote.review(fresh)["test_quote_reply"]["steps"]["quote"]["reason"] == "configured_disabled"
    assert quote.inspections


def attempt(quote):
    quote.write_inventory(available=False)
    event_id = quote.buy(sender_name="Synthetic buyer", source="wecom_receive", event_type=2000, is_self=False)
    quote.quote_response = {"type": 11068, "data": {"status": "opaque-native-response"}}
    quote.run(300)
    body, = quote.requests
    row, = quote.case.rows("middle_platform_outbound")
    assert row["state"] == "unknown"
    return {**{field: body[field] for field in ("scope", "binding_id", "account_id", "conversation_id")},
            "source_event_id": event_id, "action_key": row["action_key"], "quoted_message_id": body["message_id"]}


def echo_event(quote, *, wrapped=True):
    return native_echo_event(quote, quote.requests[0], wrapped=wrapped)


def persist_echo(quote, event):
    quote.patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    persist_native_echo(quote, event)


def inspect(quote, body):
    status, response = post_callback(quote.scrm, body, path=quote.scrm.WECOM_TEST_QUOTE_INSPECT_PATH,
                                     headers={"Authorization": "Bearer " + TOKEN})
    return status, json.loads(response)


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
        diagnostic = evidence["steps"][step]["response_diagnostic"]
        assert diagnostic["sha256"] == hashlib.sha256(json.dumps(
            response, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        assert "response" not in evidence["steps"][step] and "submission_response" not in evidence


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
    assert row["state"] == "partial"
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


@pytest.mark.parametrize("legacy_operation,bare_receipt", [("native_quote", False), ("native_quote", True), (OPERATION, False)])
def test_missing_flag_reuses_the_legacy_hash_and_persisted_steps_without_adding_mentions(quote, legacy_operation, bare_receipt):
    quote.set_rules(purchase_reply_mention=legacy_operation == OPERATION)
    quote.write_inventory(available=False)
    event_id = quote.buy()
    quote.run(300)
    original_body, = quote.requests
    body = {field: value for field, value in original_body.items() if field != "mention_author"}
    canonical = json.dumps({field: value for field, value in body.items() if field != "expires_at"}, sort_keys=True)
    with closing(quote.scrm.db_connect()) as connection, connection:
        connection.execute("UPDATE middle_platform_outbound SET request_hash=?",
                           (hashlib.sha256(canonical.encode()).hexdigest(),))
        if bare_receipt:
            row = connection.execute("SELECT evidence_json FROM middle_platform_outbound").fetchone()
            evidence = {field: value for field, value in json.loads(row[0]).items()
                        if field not in ("operation", "steps", "mention_member_ids")}
            connection.execute("UPDATE middle_platform_outbound SET evidence_json=?", (json.dumps(evidence),))
    prior = quote.case.rows("middle_platform_outbound")
    status, response = quote.send_again(body)
    receipt = json.loads(response)
    assert status == 200 and receipt["state"] == "submitted"
    if bare_receipt:
        assert "operation" not in receipt and "steps" not in receipt and "mention_member_ids" not in receipt
    else:
        assert receipt["operation"] == legacy_operation
        assert set(receipt["steps"]) == ({"quote", "mention"} if legacy_operation == OPERATION else {"quote"})
    assert quote.case.rows("middle_platform_outbound") == prior
    assert [command["type"] for command in quote.commands] == (
        [11035, 11068, 11069] if legacy_operation == OPERATION else [11035, 11068])
    assert quote.review(event_id)["test_quote_reply"]["operation"] == legacy_operation


def test_single_quote_echo_inspection_is_read_only_and_never_adds_a_mention(quote):
    body = attempt(quote)
    prior = quote.case.rows("middle_platform_outbound")
    quote.clock.advance(1)
    persist_echo(quote, echo_event(quote))
    quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "device_lease_authorized", quote.case.forbidden)
    quote.patch.setattr(quote.scrm, "wecom_test_quote_command", quote.case.forbidden)
    status, receipt = inspect(quote, body)
    assert status == 200 and receipt["state"] == receipt["proof_level"] == "local_echo_confirmed"
    assert receipt["submission"]["state"] == "unknown" and receipt["receiver_visible"] is False
    assert receipt["recipient_read"] is False and set(receipt["steps"]) == {"quote"}
    quote.run(15)
    result = quote.review(body["source_event_id"])["test_quote_reply"]
    assert result["status"] == "local_echo_confirmed" and result["submission"] == receipt["submission"]
    assert quote.case.rows("middle_platform_outbound") == prior
    assert [command["type"] for command in quote.commands] == [11035, 11068]
    quote.case.forbidden.assert_not_called()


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
