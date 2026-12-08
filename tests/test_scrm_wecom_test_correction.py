import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.test_wecom_test_purchase_quote import QuoteHarness, SELLER
from tests.test_wecom_workbench_ingress import CLIENT, GROUP, callback, wecom_workbench


CORRECTION_TEXT = "老板，这条商品帖不满足我们的要求，请重新发送。"
CORRECTION_SWITCH = "MIDDLE_PLATFORM_WECOM_TEST_CORRECTION_ENABLED"


@pytest.fixture
def correction(tmp_path, wecom_workbench):
    case, patch = wecom_workbench
    transport = QuoteHarness(case, patch, tmp_path)
    patch.setenv(CORRECTION_SWITCH, "true")
    event_id = transport.publish(callback("870001", int(transport.clock()), sender=SELLER,
                                          text="出售 15 Pro 256G，1280元，自提。"))
    body = {"scope": transport.route["scope"], "binding_id": transport.route["binding_id"],
            "account_id": transport.route["account_id"], "conversation_id": GROUP,
            "source_event_id": event_id, "message_id": "870001", "sender_id": SELLER,
            "text": CORRECTION_TEXT, "expires_at": int(transport.clock()) + 60,
            "purpose": "posting_publication_correction", "reason": "publication_link_missing"}
    return transport, body


def submit(transport, body):
    status, response = transport.send_again(body)
    return status, json.loads(response)


def test_posting_correction_quotes_the_original_then_mentions_only_its_author(correction):
    transport, body = correction
    status, receipt = submit(transport, body)
    assert status == 200
    assert receipt["purpose"] == "posting_publication_correction"
    assert receipt["action_key"] == "wecom-posting-correction:" + body["source_event_id"].removeprefix("scrm:wecom:")
    assert receipt["operation"] == "native_quote_then_mention"
    assert receipt["state"] == "submitted" and receipt["proof_level"] == "submission"
    assert receipt["quoted_message_id"] == "870001" and receipt["mention_member_ids"] == [SELLER]
    assert receipt["receiver_visible"] is False
    assert transport.commands == [
        {"type": 11035, "client": CLIENT, "data": {}, "getData": True},
        {"type": 11068, "client": CLIENT,
         "data": {"conversation_id": GROUP, "message_id": "870001", "text": CORRECTION_TEXT}},
        {"type": 11069, "client": CLIENT,
         "data": {"conversation_id": GROUP, "content": "请查看上面的回复。", "at_list": [SELLER]}},
    ]


@pytest.mark.parametrize("enabled", [None, "false", "TRUE", "1"])
def test_posting_correction_requires_its_own_explicit_switch(correction, enabled):
    transport, body = correction
    if enabled is None:
        transport.patch.delenv(CORRECTION_SWITCH)
    else:
        transport.patch.setenv(CORRECTION_SWITCH, enabled)
    status, receipt = submit(transport, body)
    assert status == 403 and receipt == {"error": "wecom_test_correction_disabled"}
    assert not transport.commands


@pytest.mark.parametrize("field,value", [
    ("purpose", "purchase_lookup"),
    ("purpose", None),
    ("reason", None),
    ("reason", "non_trade"),
    ("reason", "publication_missing_details"),
    ("text", "请重新发布。"),
    ("text", "【样本库存｜仅供演练，不代表真实可售库存，不可下单】" + CORRECTION_TEXT),
])
def test_posting_correction_rejects_other_purposes_reasons_or_text(correction, field, value):
    transport, body = correction
    body = dict(body)
    if value is None:
        body.pop(field)
    else:
        body[field] = value
    status, receipt = submit(transport, body)
    assert status == 400 and receipt == {"error": "invalid_wecom_test_quote_body"}
    assert not transport.commands


def test_posting_correction_accepts_the_other_confirmed_publication_reason(correction):
    transport, body = correction
    status, receipt = submit(transport, {**body, "reason": "publication_unrelated_promotion"})
    assert status == 200 and receipt["state"] == "submitted"
    assert [command["type"] for command in transport.commands] == [11035, 11068, 11069]


@pytest.mark.parametrize("field,value", [
    ("scope", "another-scope"),
    ("binding_id", "another-binding"),
    ("account_id", "another-account"),
    ("conversation_id", "R:another-group"),
    ("message_id", "870002"),
    ("sender_id", "another-author"),
    ("source_event_id", "scrm:wecom:" + "a" * 64),
])
def test_posting_correction_preserves_exact_route_and_original_message_checks(correction, field, value):
    transport, body = correction
    status, _ = submit(transport, {**body, field: value})
    assert status == 403
    assert not transport.commands


@pytest.mark.parametrize("problem", ["expired", "disconnected", "changed_profile", "quote_disabled", "wrong_key"])
def test_posting_correction_preserves_session_profile_expiry_and_machine_key_gates(correction, problem):
    transport, body = correction
    if problem == "expired":
        transport.clock.advance(61)
    elif problem == "disconnected":
        transport.scrm.WECOM_QUOTE_SESSION.live_since = None
    elif problem == "changed_profile":
        transport.profile_account = "another-account"
    elif problem == "quote_disabled":
        transport.patch.setenv("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED", "false")
    if problem == "wrong_key":
        status, _ = transport.send_again(body, token="wrong-machine-key")
        assert status == 401
    else:
        status, receipt = submit(transport, body)
        if problem == "changed_profile":
            assert status == 200 and receipt["state"] == "blocked"
        else:
            assert status == 403
    assert not any(command["type"] in (11068, 11069) for command in transport.commands)


@pytest.mark.parametrize("problem", ["timeout", "rejected", "wrong_command"])
def test_posting_correction_never_mentions_or_retries_an_uncertain_quote(correction, problem):
    transport, body = correction
    if problem == "timeout":
        def timeout(command):
            if command["type"] == 11068:
                raise TimeoutError("synthetic quote timeout")

        transport.on_response = timeout
    else:
        transport.quote_response = {"type": 11068 if problem == "rejected" else 11029, "code": 500 if problem == "rejected" else 200}
    status, receipt = submit(transport, body)
    assert status == 200 and receipt["state"] == "unknown"
    assert receipt["steps"]["quote"]["state"] == "unknown"
    assert receipt["steps"]["mention"]["state"] == "not_sent"
    transport.on_response = lambda command: None
    transport.clock.advance(61)
    repeated_status, repeated = submit(transport, body)
    assert repeated_status == 200 and repeated == receipt
    assert [command["type"] for command in transport.commands] == [11035, 11068]


@pytest.mark.parametrize("problem", ["timeout", "rejected", "wrong_command"])
def test_posting_correction_preserves_partial_result_without_replaying_either_step(correction, problem):
    transport, body = correction
    if problem == "timeout":
        def timeout(command):
            if command["type"] == 11069:
                raise TimeoutError("synthetic mention timeout")

        transport.on_response = timeout
    else:
        transport.mention_response = {"type": 11069 if problem == "rejected" else 11068, "code": 500 if problem == "rejected" else 200}
    status, receipt = submit(transport, body)
    assert status == 200 and receipt["state"] == "partial"
    assert receipt["steps"]["quote"]["state"] == "submitted"
    assert receipt["steps"]["mention"]["state"] == "unknown"
    transport.on_response = lambda command: None
    transport.clock.advance(61)
    repeated_status, repeated = submit(transport, body)
    assert repeated_status == 200 and repeated == receipt
    assert [command["type"] for command in transport.commands] == [11035, 11068, 11069]


def test_posting_correction_rechecks_its_switch_before_the_separate_mention(correction):
    transport, body = correction

    def disable_after_quote(command):
        if command["type"] == 11068:
            transport.patch.setenv(CORRECTION_SWITCH, "false")

    transport.on_response = disable_after_quote
    status, receipt = submit(transport, body)
    assert status == 200 and receipt["state"] == "partial"
    assert receipt["steps"]["quote"]["state"] == "submitted"
    assert receipt["steps"]["mention"]["state"] == "blocked"
    assert receipt["steps"]["mention"]["reason"] == "wecom_test_correction_disabled"
    assert [command["type"] for command in transport.commands] == [11035, 11068]


def test_posting_correction_duplicates_during_either_step_do_not_send_again(correction):
    transport, body = correction
    observed = []

    def duplicate(command):
        if command["type"] == 11035:
            return
        with ThreadPoolExecutor(max_workers=2) as workers:
            receipts = list(workers.map(lambda _: submit(transport, body), range(2)))
        expected_state = "unknown" if command["type"] == 11068 else "partial"
        assert all(status == 200 and receipt["state"] == expected_state for status, receipt in receipts)
        observed.append(command["type"])

    transport.on_response = duplicate
    status, receipt = submit(transport, body)
    assert status == 200 and receipt["state"] == "submitted"
    assert observed == [11068, 11069]
    assert [command["type"] for command in transport.commands] == [11035, 11068, 11069]


def test_posting_correction_and_purchase_replies_use_separate_durable_keys(correction):
    transport, body = correction
    purchase = {field: value for field, value in body.items() if field not in ("purpose", "reason")}
    purchase["text"] = "【样本库存｜仅供演练，不代表真实可售库存，不可下单】暂未查到匹配商品。"
    correction_status, corrected = submit(transport, body)
    purchase_status, purchased = submit(transport, purchase)
    assert correction_status == purchase_status == 200
    assert corrected["state"] == purchased["state"] == "submitted"
    assert corrected["action_key"].startswith("wecom-posting-correction:")
    assert purchased["action_key"].startswith("wecom-purchase-quote:")
    assert "purpose" not in purchased
    assert submit(transport, body) == (200, corrected)
    assert submit(transport, purchase) == (200, purchased)
    assert [command["type"] for command in transport.commands] == [11035, 11068, 11069, 11035, 11068, 11069]
