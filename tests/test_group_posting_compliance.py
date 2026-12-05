"""Offline acceptance of trade group posting checks and in-group reminders."""
import hashlib
import io
import json
import socket
import urllib.request
from dataclasses import replace
from unittest.mock import Mock

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import JsonEndpoint, Messenger as ChannelMessenger
from middle_platform.server import create_app
from middle_platform.store import TradeStore
from tests.test_trade_business import Backend, Clock, Messenger, Recognizer
from tests.test_wecom_workbench_ingress import (ACCOUNT as SCRM_ACCOUNT, BINDING as SCRM_BINDING, CLIENT as SCRM_CLIENT,
                                               GROUP as SCRM_GROUP, ORIGIN as SCRM_ORIGIN, callback, wecom_workbench)


BRIDGE = "/api/workbench/bridge"
GROUP = "R:posting-fixture-group"
BINDING = "posting-fixture-binding"
ACCOUNT = "posting-fixture-account"
PURCHASE = "求购 15 Pro 256G 一台"
PUBLICATION = "出售 15 Pro 256G 两台，单价 2800"
NON_TRADE = "进广告群领优惠券"


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("trade group posting acceptance must remain offline")

    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)


class PostingBackend(Backend):
    def resolve_member(self, wechat_id, group_id):
        if wechat_id == "employee":
            return {"approved": True, "member_role": "employee", "merchant_id": wechat_id}
        if wechat_id == "role-unknown":
            return {"approved": True, "merchant_id": wechat_id}
        if wechat_id == "unapproved":
            return {"approved": False, "member_role": "merchant", "merchant_id": wechat_id}
        if wechat_id == "missing-merchant-id":
            return {"approved": True, "member_role": "merchant"}
        if wechat_id == "member-change":
            return {"approved": True, "member_role": "merchant", "merchant_id": wechat_id,
                    "membership_verified": True, "membership_state": "joined"}
        if wechat_id == "buyer-alias":
            return {"approved": True, "member_role": "merchant", "merchant_id": "buyer"}
        return {"approved": True, "member_role": "merchant", "merchant_id": wechat_id}


class PostingHarness:
    def __init__(self, directory):
        self.credentials = {name: ("offline-posting-" + name) * 4 for name in ("api", "internal", "operator")}
        key_files = {}
        for name, token in self.credentials.items():
            path = directory / (name + ".key")
            path.write_text(token, encoding="utf-8")
            key_files[name + "_key_file"] = str(path)
        self.settings = Settings(scope="posting-test", data_dir=str(directory), background_enabled=False,
                                 send_enabled=True, reply_planning_enabled=False, batch_seconds=30, **key_files)
        self.clock = Clock()
        self.store = TradeStore(directory / "trade.sqlite3", self.settings.scope, clock=self.clock)
        self.backend = PostingBackend()
        self.messenger = Messenger()
        self.messenger.outcome = {"state": "submitted", "scope": self.settings.scope, "binding_id": BINDING,
                                  "account_id": ACCOUNT, "conversation_id": GROUP, "message_id": "synthetic-reminder"}
        self.recognizer = Recognizer()
        self.recognizer.plans[PURCHASE] = [{"intent": "buy", "filters": {"model": "iPhone 15 Pro"}, "quantity": 1}]
        self.classified = []
        self.classifications = {PURCHASE: ("purchase", "求购"), PUBLICATION: ("publication", "出售"),
                                NON_TRADE: ("non_trade", "领优惠券")}
        self.serial = 0

    def classify(self, text):
        self.classified.append(text)
        result = self.classifications.get(text, ("uncertain", ""))
        if isinstance(result, Exception):
            raise result
        category, evidence = result
        return {"category": category, "evidence": evidence}

    def start(self, *, enabled=True, reminders=True, **overrides):
        posting = {"posting_compliance_enabled": enabled, "posting_reminders_enabled": reminders}
        if enabled:
            posting.update(posting_group_id=GROUP, posting_binding_id=BINDING, posting_account_id=ACCOUNT)
        settings = replace(self.settings, **{**posting, **overrides})
        self.started_at = int(self.clock())
        service = TradeService(self.store, self.backend, self.messenger, self.recognizer, settings,
                               clock=self.clock, posting_classifier=self.classify)
        application = create_app(settings, service=service)
        application.config.update(TESTING=True)
        self.client = application.test_client()
        response = self.client.post("/api/session", json={"username": settings.operator_id,
                                                           "password": self.credentials["operator"]})
        assert response.status_code == 200, response.text
        self.csrf = {"X-CSRF-Token": response.json["csrf"]}
        self.clock.advance(1)

    def event(self, text=NON_TRADE, *, sender="buyer", group=GROUP, binding=BINDING, account=ACCOUNT,
              quote_status="none", quoted=None, occurred_at=None, **envelope):
        self.serial += 1
        identifier = str(self.serial)
        identity = json.dumps([binding, account, group, identifier], ensure_ascii=False, separators=(",", ":"))
        content = {"text": text, "media": []}
        if quote_status is not None:
            content["wecom_posting"] = {"quote_status": quote_status}
            if quote_status != "none":
                content["wecom_posting"]["reply_text"] = text
            if quoted:
                content["wecom_posting"]["quoted_message_id"] = quoted["message_id"]
        return {"scope": self.settings.scope, "event_id": "scrm:wecom:" + hashlib.sha256(identity.encode()).hexdigest(),
                "message_id": identifier, "type": "wechat.message", "direction": "in", "sender_id": sender,
                "binding_id": binding, "account_id": account, "group_id": group, "conversation_id": group,
                "occurred_at": int(self.clock()) if occurred_at is None else occurred_at, "content": content,
                **envelope}

    def auth(self, name):
        return {"Authorization": "Bearer " + self.credentials[name]}

    def ingest(self, event):
        response = self.client.post("/api/events", json=event, headers=self.auth("api"))
        assert response.status_code == 202, response.text
        return response.json

    def run(self):
        self.clock.advance(self.settings.batch_seconds + 1)
        response = self.client.post("/internal/run", json={}, headers=self.auth("internal"))
        assert response.status_code == 200, response.text

    def pause(self, paused, scope_type="global", scope_id="all"):
        response = self.client.post(BRIDGE + "/controls", headers=self.csrf, json={"scope_type": scope_type,
            "scope_id": scope_id, "paused": paused, "reason": "核对群规范围"})
        assert response.status_code == 200, response.text

    def state(self):
        response = self.client.get(BRIDGE + "/state")
        assert response.status_code == 200, response.text
        return response.json

    def matter(self, kind, identifier):
        response = self.client.get(BRIDGE + f"/matters/{kind}/{identifier}")
        assert response.status_code == 200, response.text
        return response.json


@pytest.fixture
def posting(tmp_path):
    return PostingHarness(tmp_path)


def reminder_actions(state):
    return [action for action in state["actions"] if action["kind"] == "posting_reminder"]


@pytest.mark.parametrize("override", [{"posting_group_id": "R:"}, {"posting_group_id": 73},
                                      {"posting_account_id": None}, {"posting_binding_id": True}])
def test_posting_configuration_rejects_incomplete_or_nonstring_wecom_coordinates(posting, override):
    with pytest.raises(ValueError, match="exact WeCom group, account and binding"):
        posting.start(**override)


def test_posting_compliance_is_disabled_by_default_and_never_replays_backlog(posting):
    defaults = Settings.from_env({})
    assert defaults.posting_compliance_enabled is False
    assert defaults.posting_reminders_enabled is False
    posting.start(enabled=False, reminders=False)
    original = posting.event()
    posting.ingest(original)
    state = posting.state()
    assert state["posting_compliance"]["enabled"] is False
    assert state["posting_compliance"]["reminders_enabled"] is False
    assert state["posting_compliance"]["records"] == reminder_actions(state) == posting.messenger.sends == []

    posting.clock.advance(2)
    posting.start()
    assert posting.ingest(original)["status"] == "duplicate"
    old_callback = posting.event(occurred_at=posting.started_at)
    posting.ingest(old_callback)
    posting.run()
    state = posting.state()
    assert state["posting_compliance"]["records"] == reminder_actions(state) == posting.classified == posting.messenger.sends == []

    fresh = posting.event()
    posting.ingest(fresh)
    posting.run()
    state = posting.state()
    record, = state["posting_compliance"]["records"]
    assert (record["event_id"], record["state"]) == (fresh["event_id"], "violation")
    assert len(reminder_actions(state)) == len(posting.messenger.sends) == 1


def test_posting_violation_is_visible_in_observe_only_mode(posting):
    posting.start(reminders=False)
    event = posting.event()
    posting.ingest(event)
    posting.run()
    state = posting.state()
    record, = state["posting_compliance"]["records"]
    assert (record["event_id"], record["state"], record["reason"]) == (event["event_id"], "violation", "non_trade_message")
    assert record["issue_id"] and state["posting_compliance"]["reminders_enabled"] is False
    assert reminder_actions(state) == posting.messenger.sends == []


def test_posting_reminders_can_submit_with_general_execution_disabled(posting):
    posting.start(send_enabled=False, reply_planning_enabled=True)
    violation = posting.event()
    posting.ingest(violation)
    posting.ingest(posting.event(PURCHASE, sender="another-buyer"))
    posting.ingest(posting.event(sender="member-change", type="membership.changed"))
    posting.run()
    state = posting.state()
    assert state["readiness"]["sending_enabled"] is False
    assert state["posting_compliance"]["reminders_enabled"] is True
    general = [action for action in state["actions"] if action["kind"] in {"message", "backend"}]
    assert {action["kind"] for action in general} == {"message", "backend"}
    assert all((action["state"], action["attempts"]) == ("blocked", 0) for action in general)
    action, = reminder_actions(state)
    (payload, key), = posting.messenger.sends
    assert (action["state"], action["action_key"], payload["source_event_id"]) == ("submitted", key, violation["event_id"])
    assert posting.backend.executions == []


def test_recovered_post_is_judged_but_never_enqueues_a_group_reminder(posting):
    posting.start()
    event = posting.event(delivery_mode="recovery")
    posting.ingest(event)
    posting.run()
    state = posting.state()
    verdict, = state["posting_compliance"]["records"]
    assert verdict["event_id"] == event["event_id"] and verdict["state"] == "violation"
    assert not reminder_actions(state) and not posting.messenger.sends


def test_posting_rules_keep_purchase_intake_and_check_quote_evidence(posting):
    posting.start()
    publication = posting.event(PUBLICATION, sender="seller")
    purchase = posting.event(PURCHASE)
    posting.ingest(publication)
    posting.ingest(purchase)
    posting.run()
    claim_cases = [
        (posting.event(" １ ", quote_status="linked", quoted=publication), "allowed", "quoted_publication"),
        (posting.event("一", quote_status="linked", quoted=publication), "allowed", "quoted_publication"),
        (posting.event("1", quote_status="linked", quoted=purchase, sender="seller"), "violation", "invalid_quote_target"),
        (posting.event("1", quote_status="linked", quoted=publication, sender="seller"), "violation", "invalid_quote_target"),
        (posting.event("1", quote_status="none"), "violation", "uncited_claim"),
        (posting.event("1", quote_status=None), "review", "quote_unavailable"),
        (posting.event("1", quote_status="unavailable"), "review", "quote_unavailable"),
        (posting.event("1", quote_status="linked", quoted={"message_id": "not-ingested"}), "review", "quote_target_unavailable"),
    ]
    for event, _state, _reason in claim_cases:
        posting.ingest(event)
    for _round in range(3):
        posting.run()
    state = posting.state()
    records = {record["event_id"]: record for record in state["posting_compliance"]["records"]}
    expected = [(purchase, "allowed", "purchase"), (publication, "allowed", "publication"), *claim_cases]
    assert set(records) == {event["event_id"] for event, _state, _reason in expected}
    assert [(records[event["event_id"]]["state"], records[event["event_id"]]["reason"])
            for event, _state, _reason in expected] == [(status, reason) for _event, status, reason in expected]
    assert len(reminder_actions(state)) == len(posting.messenger.sends) == 3
    demand, = state["demands"]
    assert demand["quantity"] == 1 and demand["group_id"] == GROUP
    assert all(not records[event["event_id"]].get("action_key") for event, status, _reason in expected if status != "violation")


@pytest.mark.parametrize("original_sender,state,reason,classified", [
    ("employee", "review", "quote_target_unavailable", False),
    ("role-unknown", "review", "quote_target_unavailable", False),
    ("buyer-alias", "violation", "invalid_quote_target", False),
    ("seller", "allowed", "quoted_publication", True),
])
def test_quoted_unchecked_original_requires_a_distinct_verified_merchant(posting, original_sender, state, reason, classified):
    posting.start(enabled=False, reminders=False)
    original = posting.event(PUBLICATION, sender=original_sender)
    posting.ingest(original)
    posting.start()
    reply = posting.event("1", quote_status="linked", quoted=original)
    posting.ingest(reply)
    posting.run()
    current = posting.state()
    record, = current["posting_compliance"]["records"]
    assert (record["event_id"], record["state"], record["reason"]) == (reply["event_id"], state, reason)
    assert posting.classified == ([PUBLICATION] if classified else [])
    assert len(reminder_actions(current)) == len(posting.messenger.sends) == int(state == "violation")


def test_unknown_semantics_and_unverified_evidence_do_not_trigger_a_reminder(posting):
    posting.start()
    ambiguous = posting.event("等有空看一下")
    fabricated = posting.event("给我发一下")
    posting.classifications["给我发一下"] = ("non_trade", "原文没有的证据")
    posting.ingest(ambiguous)
    posting.ingest(fabricated)
    posting.run()
    state = posting.state()
    assert {record["event_id"]: (record["state"], record["reason"]) for record in state["posting_compliance"]["records"]} == {
        event["event_id"]: ("review", "classification_uncertain") for event in (ambiguous, fabricated)}
    assert reminder_actions(state) == posting.messenger.sends == []


def test_legacy_event_with_no_quote_metadata_cannot_trigger_a_group_reminder(posting):
    posting.start()
    event = posting.event(quote_status=None)
    posting.ingest(event)
    posting.run()
    state = posting.state()
    record, = state["posting_compliance"]["records"]
    assert (record["event_id"], record["state"], record["reason"]) == (event["event_id"], "review", "quote_unavailable")
    assert reminder_actions(state) == posting.messenger.sends == []


def test_posting_classifier_failure_does_not_block_a_purchase(posting):
    posting.start()
    posting.classifications[PURCHASE] = TimeoutError("synthetic classifier timeout")
    event = posting.event(PURCHASE)
    posting.ingest(event)
    posting.run()
    state = posting.state()
    record, = state["posting_compliance"]["records"]
    demand, = state["demands"]
    assert (record["event_id"], record["state"]) == (event["event_id"], "review")
    assert demand["quantity"] == 1 and demand["group_id"] == GROUP
    assert reminder_actions(state) == posting.messenger.sends == []


def test_only_approved_merchant_messages_from_the_exact_binding_account_and_group_are_inspected(posting):
    posting.start()
    excluded = [
        posting.event(sender="employee"), posting.event(sender="role-unknown"), posting.event(sender="unapproved"),
        posting.event(sender="missing-merchant-id"), posting.event(sender=ACCOUNT),
        posting.event(group="R:outside"), posting.event(binding="wrong-binding"), posting.event(account="wrong-account"),
        posting.event(conversation_id="S:private"), posting.event(direction="out"),
        posting.event(event_id="personal:message-1"),
    ]
    for event in excluded:
        posting.ingest(event)
    posting.run()
    state = posting.state()
    assert state["posting_compliance"]["records"] == reminder_actions(state) == posting.classified == posting.messenger.sends == []


@pytest.mark.parametrize("scope_type,scope_id", [("global", "all"), ("group", GROUP), ("account", ACCOUNT)])
def test_resume_allows_only_fresh_posting_reminders_in_the_same_activation(posting, scope_type, scope_id):
    posting.start()
    posting.ingest(posting.event(PUBLICATION, sender="employee"))
    posting.pause(True, scope_type, scope_id)
    event = posting.event()
    posting.ingest(event)
    posting.run()
    assert posting.state()["posting_compliance"]["records"] == posting.classified == posting.messenger.sends == []

    posting.pause(False, scope_type, scope_id)
    posting.run()
    record, = posting.state()["posting_compliance"]["records"]
    assert record["event_id"] == event["event_id"]
    assert posting.messenger.sends == []

    posting.clock.advance(1)
    fresh_event = posting.event()
    assert fresh_event["event_id"] != event["event_id"]
    assert posting.ingest(fresh_event)["status"] == "accepted"
    posting.run()
    (payload, action_key), = posting.messenger.sends
    assert payload["source_event_id"] == fresh_event["event_id"]
    assert (payload["group_id"], payload["conversation_id"]) == (GROUP, GROUP)

    assert posting.ingest(fresh_event)["status"] == "duplicate"
    posting.run()
    assert posting.messenger.sends == [(payload, action_key)]


def test_posting_work_paused_in_a_prior_activation_never_replays_after_restart(posting):
    posting.start()
    posting.pause(True)
    paused_event = posting.event()
    posting.ingest(paused_event)
    posting.run()
    assert posting.classified == posting.messenger.sends == []

    posting.start()
    posting.pause(False)
    assert posting.ingest(paused_event)["status"] == "duplicate"
    posting.run()
    assert posting.state()["posting_compliance"]["records"] == posting.classified == posting.messenger.sends == []

    fresh_event = posting.event()
    posting.ingest(fresh_event)
    posting.run()
    record, = posting.state()["posting_compliance"]["records"]
    assert record["event_id"] == fresh_event["event_id"] and len(posting.messenger.sends) == 1


@pytest.mark.parametrize("receipt_state", ["submitted", "timeout", "wrong-binding"])
def test_posting_reminder_targets_only_the_source_group_and_is_not_retried(posting, receipt_state):
    posting.start()
    if receipt_state == "timeout":
        posting.messenger.outcome = TimeoutError("synthetic uncertain submission")
    elif receipt_state == "wrong-binding":
        posting.messenger.outcome["binding_id"] = "unrelated-binding"
    event = posting.event()
    assert posting.ingest(event)["status"] == "accepted"
    assert posting.ingest(event)["status"] == "duplicate"
    posting.run()
    assert posting.ingest(event)["status"] == "duplicate"
    posting.run()
    posting.clock.advance(600)
    posting.start()
    assert posting.ingest(event)["status"] == "duplicate"
    posting.run()
    state = posting.state()
    record, = state["posting_compliance"]["records"]
    action, = reminder_actions(state)
    (payload, key), = posting.messenger.sends
    assert record["action_key"] == action["action_key"] == key
    assert (payload["group_id"], payload["conversation_id"]) == (GROUP, GROUP)
    assert (payload["message_class"], payload["source_event_id"]) == ("group_posting_reminder", event["event_id"])
    assert (action["state"], action["attempts"]) == ("submitted" if receipt_state == "submitted" else "unknown", 1)
    assert action["outcome"].get("receiver_visible") is not True
    assert posting.classified == [NON_TRADE]


@pytest.mark.parametrize("decision", ["record_penalty", "mark_false_positive", "resolve_violation"])
def test_operator_decision_records_an_audit_without_mutating_source_or_executing_penalty(posting, decision):
    posting.start()
    event = posting.event()
    receipt = posting.ingest(event)
    posting.run()
    state = posting.state()
    record, = state["posting_compliance"]["records"]
    issue = posting.matter("issue", record["issue_id"])
    batch = posting.matter("batch", receipt["batch_id"])
    assert issue["kind"] == "batch" and issue["reason"] == "group_posting_violation"
    assert issue["subject_id"] == batch["id"] == record["batch_id"]
    assert issue["source_batches"] == [{"batch_id": batch["id"], "events": [event]}]
    assert state["notification_delivery"] == []

    route = BRIDGE + f"/matters/issue/{issue['id']}/decisions"
    reason = "人工核对原始发言后记录"
    payload = {"decision": decision, "expected_version": issue["_version"],
               "subject_expected_version": batch["_version"], "reason": reason}
    assert posting.client.post(route, json=payload).status_code == 403
    assert posting.client.post(route, json={**payload, "reason": " "}, headers=posting.csrf).status_code == 400
    for stale in ("expected_version", "subject_expected_version"):
        assert posting.client.post(route, json={**payload, stale: 0}, headers=posting.csrf).status_code == 409
    response = posting.client.post(route, json=payload, headers=posting.csrf)
    assert response.status_code == 200, response.text
    assert response.json["state"] == "resolved"
    assert posting.client.post(route, json=payload, headers=posting.csrf).status_code == 409
    posting.run()

    current = posting.state()
    updated, = current["posting_compliance"]["records"]
    assert (updated["state"], updated["resolution"], updated["resolution_reason"]) == ("violation", decision, reason)
    assert updated["resolved_by"] == posting.settings.operator_id
    assert posting.matter("batch", receipt["batch_id"]) == batch
    assert reminder_actions(current) == reminder_actions(state) and len(posting.messenger.sends) == 1
    assert current["notification_delivery"] == posting.backend.executions == []


def test_wecom_callback_to_workbench_to_scoped_scrm_executor(wecom_workbench, tmp_path):
    case, patch = wecom_workbench
    case.scrm.CONFIG.update({"MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous", "MIDDLE_PLATFORM_WECOM_SENDER": "",
        "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "", "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED": True,
        "MIDDLE_PLATFORM_WECOM_POSTING_REMINDERS_ENABLED": True, "MIDDLE_PLATFORM_EXECUTOR_ENABLED": True})
    executor_key = "offline-synthetic-wecom-executor-fixture"
    key_file = tmp_path / "scoped-executor.key"
    key_file.write_text(executor_key, encoding="utf-8")
    patch.setenv("MIDDLE_PLATFORM_EXECUTOR_KEY", executor_key)
    vendor = Mock(return_value={"code": 200})
    patch.setattr(case.scrm, "weiling_exec_command", vendor)
    channel = []

    def local_transport(method, path, body, token):
        if (method, path) != ("POST", "/v1/channel/send"):
            return case.forbidden()
        encoded = json.dumps(body, ensure_ascii=False).encode()
        handler = case.scrm.CallbackHandler.__new__(case.scrm.CallbackHandler)
        handler.path = path
        handler.headers = {"Authorization": "Bearer " + token, "Content-Length": str(len(encoded))}
        handler.rfile = io.BytesIO(encoded)
        handler.write_json = Mock()
        handler.do_POST()
        handler.write_json.assert_called_once()
        call = handler.write_json.call_args
        channel.append((body, call.kwargs.get("status", 200), call.args[0]))
        return call.args[0]

    settings = replace(case.trade.settings, posting_compliance_enabled=True, posting_reminders_enabled=True,
                       posting_group_id=SCRM_GROUP, posting_binding_id=SCRM_BINDING, posting_account_id=SCRM_ACCOUNT,
                       send_enabled=False, reply_planning_enabled=False)
    endpoint = JsonEndpoint(SCRM_ORIGIN, str(key_file), transport=local_transport)
    messenger = ChannelMessenger(endpoint, settings.scope, enabled=False, posting_reminders_enabled=True)
    classifier = {PUBLICATION: {"category": "publication", "evidence": "出售"},
                  NON_TRADE: {"category": "non_trade", "evidence": "领优惠券"}}
    clock = case.trade.clock
    service = TradeService(case.trade.store, PostingBackend(), messenger, Recognizer(), settings, clock=clock,
                           posting_classifier=lambda text: classifier.get(text, {"category": "uncertain"}))
    case.trade.application = create_app(settings, service=service)
    case.trade.application.config.update(TESTING=True)
    case.trade.client = case.trade.application.test_client()
    clock.advance(1)

    original = callback("970001", int(clock()), sender="fixture-seller", text=PUBLICATION)
    original["data"]["clientMsgId"] = "771"
    assert case.submit(original) == (200, b"ok") and case.deliver_once()
    clock.advance(1)
    quote = callback("970002", int(clock()), text=f"引用：{PUBLICATION}\n1")
    quote["data"]["quote"] = {"display_text": "1", "fields": [{"number": 2, "utf8": "771"}]}
    bare = callback("970003", int(clock()), text="1")
    violation = callback("970004", int(clock()), text=NON_TRADE)
    for sample in (quote, bare, violation):
        assert case.submit(sample) == (200, b"ok") and case.deliver_once()
    for _round in range(2):
        clock.advance(settings.batch_seconds + 1)
        case.trade.worker()
    assert case.submit(violation) == (200, b"ok") and not case.deliver_once()
    case.trade.worker()
    case.legacy.assert_not_called()
    case.legacy_needs.assert_not_called()

    frontend = case.workbench_app(tmp_path / "connected-workbench").test_client()
    login = frontend.post("/api/session", json={"username": "operator", "password": "isolated-q13-operator-fixture"})
    assert login.status_code == 200, login.text
    response = frontend.get("/api/state")
    assert response.status_code == 200, response.text
    state = response.json
    assert state["connection"]["mode"] == "connected"
    assert state["readiness"]["sending_enabled"] is False
    records = {item["event_id"]: item for item in state["posting_compliance"]["records"]}
    assert [(records[item["event_id"]]["state"], records[item["event_id"]]["reason"]) for item in case.receipts] == [
        ("allowed", "publication"), ("allowed", "quoted_publication"), ("review", "quote_unavailable"),
        ("violation", "non_trade_message")]
    assert records[case.receipts[1]["event_id"]]["quoted_event_id"] == case.receipts[0]["event_id"]
    action, = reminder_actions(state)
    (body, status, channel_receipt), = channel
    assert status == 200, channel_receipt
    assert body["payload"]["source_event_id"] == case.receipts[-1]["event_id"]
    assert body["idempotency_key"] == action["action_key"] == channel_receipt["action_key"]
    assert action["state"] == channel_receipt["state"] == "submitted"
    assert action["outcome"]["receiver_visible"] is channel_receipt["receiver_visible"] is False
    vendor.assert_called_once_with(11029, {"conversation_id": SCRM_GROUP, "content": body["payload"]["text"]},
                                   client_id=SCRM_CLIENT, bound_only=True)
    outbound, = case.rows("middle_platform_outbound")
    assert (outbound["action_key"], outbound["conversation_id"], outbound["state"]) == (
        action["action_key"], SCRM_GROUP, "submitted")
    assert state["notification_delivery"] == []
