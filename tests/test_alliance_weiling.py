"""Offline alliance Weiling submission and one-shot receipt checks."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest

from middle_platform.alliance_weiling import alliance_outbound
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.store import TradeStore
from middle_platform.wecom_group_outbound import NATIVE_MENTION_AND_QUOTE


ROUTE = {"scope": "fixture", "account_id": "robot", "binding_id": "binding", "group_id": "R:fixture"}
ENDPOINT = "http://127.0.0.1:8060/api/client/ExecCommand"


def make_outbound(tmp_path, directory, *, whitelist=None):
    service = Mock()
    service.store = TradeStore(str(tmp_path / "fixture.sqlite3"), ROUTE["scope"])
    service.clock = service.store.clock
    service.settings.send_enabled = True
    service.group_whitelist.managed = True
    service.group_whitelist.permit.return_value = True
    if whitelist is not None:
        service.group_whitelist = whitelist
    service.wecom_source_current = None
    directory.read_registry.return_value = {"client_id": "7", "state": "active", "endpoint": ENDPOINT,
                                             "binding_id": ROUTE["binding_id"], "weling_user_id": ROUTE["account_id"]}
    return alliance_outbound(service, {"registry_db": "fixture.db", "endpoint": ENDPOINT}, directory=directory)


def attempt_twice(tmp_path, quote, mention=None, *, verify=None, client_error=False, alliance=True):
    directory = Mock()
    outbound = make_outbound(tmp_path, directory)
    if client_error:
        directory.read_registry.side_effect = [TimeoutError(), directory.read_registry.return_value,
                                               directory.read_registry.return_value]
    sent = []

    def post(endpoint, payload, timeout):
        if payload["type"] == 11035:
            return {"code": 200, "type": 11035, "client": 7, "data": {"user_id": ROUTE["account_id"]}}
        sent.append(payload["type"])
        response = quote if payload["type"] == 11068 else mention
        if isinstance(response, Exception):
            raise response
        return response

    directory.post_command.side_effect = post
    if not alliance:
        outbound.channel.receipt_check = None
    action = {"action_key": "fixture-key", "route": ROUTE, "operation": NATIVE_MENTION_AND_QUOTE,
              "quote": {"event_id": "source", "message_id": "message-id"},
              "mention_member_ids": ["buyer"], "text": "private-content"}
    for attempt in range(2):
        outbound.attempt(action["action_key"], {"route": ROUTE}, lambda: (action, None), verify=verify, retry_not_sent=True)
    saved = outbound.store.get(outbound.kind, action["action_key"])
    assert "private-content" not in str(saved)
    return saved, sent


@pytest.mark.parametrize("change", ["binding", "directory", "toggle"])
def test_roster_reads_directory_once_but_checks_binding_twice_and_authorizes_again_at_send(tmp_path, change):
    from middle_platform.wecom_group_whitelist import WeComGroupWhitelist

    directory = Mock()
    store = TradeStore(str(tmp_path / "groups.sqlite3"), ROUTE["scope"])
    catalog = [{"route": ROUTE, "name": "synthetic"}]
    whitelist = WeComGroupWhitelist(store, store.clock, "production", reader=lambda: catalog)
    initial = whitelist.snapshot()
    whitelist.save({"expected_version": initial["version"], "route_revision": initial["route_revision"],
                    "selections": [{"route": ROUTE, "category": "production", "demand_reply": True}]}, "admin")
    whitelist.refresh_reader = Mock(return_value=catalog)
    outbound = make_outbound(tmp_path, directory, whitelist=whitelist)
    directory.post_command.return_value = {"code": 200, "data": {"user_id": ROUTE["account_id"]}}
    directory.WeComMembers.return_value._members.return_value = []
    if change == "toggle":
        def pause(route):
            before = whitelist.snapshot()
            whitelist.save({"expected_version": before["version"], "route_revision": before["route_revision"],
                            "selections": [{"route": route, "category": "production", "demand_reply": False}]}, "admin")
            return []

        directory.WeComMembers.return_value._members.side_effect = pause
        with pytest.raises(IntegrationUnavailable, match="disabled"):
            outbound.channel.roster(ROUTE)
        return
    outbound.channel.roster(ROUTE)
    assert whitelist.refresh_reader.call_count == 1
    assert directory.read_registry.call_count == 2 and directory.post_command.call_count == 2
    if change == "binding":
        directory.read_registry.return_value["state"] = "inactive"
    else:
        whitelist.refresh_reader.return_value = []
    result = outbound.channel.submit({"action_key": "key", "operation": "native_quote", "route": ROUTE,
                                      "quote": {"message_id": "1"}, "text": "offline"})
    assert result["status"] == "not_sent" and whitelist.refresh_reader.call_count == 2
    assert directory.post_command.call_count == 2


def test_interleaved_mentions_direct_each_buyer_to_their_own_quoted_message(tmp_path):
    directory = Mock()
    outbound = make_outbound(tmp_path, directory)
    both_quoted = Barrier(2)
    commands = []

    def post(endpoint, payload, timeout):
        if payload["type"] == 11035:
            return {"code": 200, "data": {"user_id": ROUTE["account_id"]}}
        commands.append(payload["data"])
        if payload["type"] == 11068:
            both_quoted.wait(timeout=5)
        return {"code": 200}

    directory.post_command.side_effect = post

    def submit(buyer):
        action = {"action_key": buyer, "route": ROUTE, "operation": NATIVE_MENTION_AND_QUOTE,
                  "quote": {"message_id": "msg-" + buyer}, "mention_member_ids": [buyer], "text": "link-" + buyer}
        return outbound.channel.submit(action)["status"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert list(executor.map(submit, ("first", "second"))) == ["submitted", "submitted"]
    assert {(data["message_id"], data["text"]) for data in commands[:2]} == {
        ("msg-first", "link-first"), ("msg-second", "link-second")}
    assert {data["at_list"][0] for data in commands[2:]} == {"first", "second"}
    assert all(data["content"] == "请查看引用您消息的那条回复。" for data in commands[2:])


@pytest.mark.parametrize("failure", ["client", "verify"])
def test_only_unsent_alliance_quote_preflight_can_retry(tmp_path, failure):
    verify = Mock(side_effect=[TimeoutError(), None, None]) if failure == "verify" else None
    saved, sent = attempt_twice(tmp_path, {"code": 200}, {"code": 200}, verify=verify, client_error=failure == "client")
    assert saved["status"] == "submitted" and saved["retries"] == 1
    assert sent == [11068, 11069]


def test_alliance_mention_preflight_failure_never_replays_submitted_quote(tmp_path):
    saved, sent = attempt_twice(tmp_path, {"code": 200}, verify=Mock(side_effect=[None, TimeoutError()]))
    assert saved["status"] == "partial" and saved["steps"] == {"quote": "submitted", "mention": "not_sent"}
    assert sent == [11068]


def test_non_alliance_preflight_failure_still_fails_without_retry(tmp_path):
    saved, sent = attempt_twice(tmp_path, {"code": 200}, client_error=True, alliance=False)
    assert saved["status"] == "failed" and saved["steps"] == {"quote": "not_sent"}
    assert not sent and "retries" not in saved


@pytest.mark.parametrize(("response", "status", "reason"), [
    ({"code": 200, "client": 8}, "unknown", "client_mismatch"),
    ({"code": 200, "type": 11069}, "unknown", "type_mismatch"),
    ({"code": 200, "account_id": "other"}, "unknown", "account_id_mismatch"),
    ({"code": 200, "data": {"conversation_id": "R:other"}}, "unknown", "conversation_id_mismatch"),
    ({"code": 200, "data": {"success": False}}, "failed", "rejected"),
    ({"code": 200, "data": {"error_code": 1}}, "failed", "error_code"),
    ({"code": 200, "error": "private-content"}, "unknown", "error_reported"),
    ({"code": 200, "data": "private-content"}, "unknown", "data_string"),
    ({"code": 200, "data": []}, "unknown", "data_invalid"),
    ({"code": 500}, "unknown", "code_unverified"),
    ({}, "unknown", "code_missing"),
    (TimeoutError("private-content"), "unknown", "transport_timeout"),
    (ValueError("private-content"), "unknown", "response_invalid"),
    (OSError("private-content"), "unknown", "transport_error"),
])
def test_alliance_quote_failure_or_uncertainty_is_durable_and_never_retried(tmp_path, response, status, reason):
    saved, sent = attempt_twice(tmp_path, response)
    assert saved["status"] == status and saved["steps"] == {"quote": status}
    assert saved["reason"] == "weiling_quote_" + reason
    assert sent == [11068]


def test_alliance_partial_quote_never_replays_mention(tmp_path):
    saved, sent = attempt_twice(tmp_path, {"code": 200}, {"code": 200, "data": {"success": False}})
    assert saved["status"] == "partial" and saved["steps"] == {"quote": "submitted", "mention": "failed"}
    assert saved["reason"] == "weiling_mention_rejected"
    assert sent == [11068, 11069]


def test_alliance_compatible_matching_echo_and_simple_ack_are_submitted_once(tmp_path):
    quote = {"code": "200", "type": "11068", "client": "7",
             "data": {"code": 0, "conversation_id": ROUTE["group_id"], "success": True}}
    saved, sent = attempt_twice(tmp_path, quote, {"code": 200})
    assert saved["status"] == "submitted" and saved["steps"] == {"quote": "submitted", "mention": "submitted"}
    assert sent == [11068, 11069]
