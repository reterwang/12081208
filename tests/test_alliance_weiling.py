"""Offline alliance Weiling submission and one-shot receipt checks."""

from unittest.mock import Mock

import pytest

from middle_platform.alliance_weiling import alliance_outbound
from middle_platform.store import TradeStore
from middle_platform.wecom_group_outbound import NATIVE_MENTION_AND_QUOTE


ROUTE = {"scope": "fixture", "account_id": "robot", "binding_id": "binding", "group_id": "R:fixture"}
ENDPOINT = "http://127.0.0.1:8060/api/client/ExecCommand"


def attempt_twice(tmp_path, quote, mention=None, *, verify=None, client_error=False, alliance=True):
    service = Mock()
    service.store = TradeStore(str(tmp_path / "fixture.sqlite3"), ROUTE["scope"])
    service.clock = service.store.clock
    service.settings.send_enabled = True
    service.group_whitelist.managed = True
    service.group_whitelist.permit.return_value = True
    service.wecom_source_current = None
    directory = Mock()
    directory.read_registry.return_value = {"client_id": "7", "state": "active", "endpoint": ENDPOINT,
                                             "binding_id": ROUTE["binding_id"], "weling_user_id": ROUTE["account_id"]}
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
    outbound = alliance_outbound(service, {"registry_db": "fixture.db", "endpoint": ENDPOINT}, directory=directory)
    if not alliance:
        outbound.channel.receipt_check = None
    action = {"action_key": "fixture-key", "route": ROUTE, "operation": NATIVE_MENTION_AND_QUOTE,
              "quote": {"event_id": "source", "message_id": "message-id"},
              "mention_member_ids": ["buyer"], "text": "private-content"}
    for attempt in range(2):
        outbound.attempt(action["action_key"], {"route": ROUTE}, lambda: (action, None), verify=verify, retry_not_sent=True)
    saved = service.store.get(outbound.kind, action["action_key"])
    assert "private-content" not in str(saved)
    return saved, sent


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
