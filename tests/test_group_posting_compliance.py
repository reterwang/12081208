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
from middle_platform.wecom_group_outbound import OfflineWeComChannel
from middle_platform.wecom_reply_configuration import ADVERTISEMENT_SCENARIO
from tests.test_trade_business import Backend, Clock, Messenger, Recognizer
from tests.test_wecom_workbench_ingress import (ACCOUNT as SCRM_ACCOUNT, BINDING as SCRM_BINDING, CLIENT as SCRM_CLIENT,
                                               GROUP as SCRM_GROUP, ORIGIN as SCRM_ORIGIN, callback, wecom_workbench)


BRIDGE = "/api/workbench/bridge"
GROUP = "R:posting-fixture-group"
BINDING = "posting-fixture-binding"
ACCOUNT = "posting-fixture-account"
PURCHASE = "求购 15 Pro 256G 一台"
PUBLICATION = "出售 15 Pro 256G 两台，单价 2800"
ADVERTISEMENT = "进广告群领优惠券"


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
                                ADVERTISEMENT: (ADVERTISEMENT_SCENARIO, "领优惠券")}
        self.route = {"scope": self.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
        self.channel = OfflineWeComChannel(lambda route: {"route": self.route,
            "operations": ["native_quote", "native_mention"]}, self.native_roster)
        self.serial = 0

    def roster(self, route):
        return {"route": self.route, "members": [{"member_id": sender, "membership_id": sender + "-membership",
            "nickname": "合成商户", "current": True, "verified": True}
            for sender in ("buyer", "another-buyer", "employee")]}

    def native_roster(self, route):
        roster = self.roster(route)
        return {**roster, "members": [{**member, "mentionable": True} for member in roster["members"]]}

    def classify(self, text):
        self.classified.append(text)
        result = self.classifications.get(text, ("uncertain", ""))
        if isinstance(result, Exception):
            raise result
        category, evidence = result
        return {"category": category, "evidence": evidence}

    def start(self, *, enabled=True, reminders=True, native_advertisement=False, group_route_reader=None, **overrides):
        posting = {"posting_compliance_enabled": enabled, "posting_reminders_enabled": reminders}
        if enabled:
            posting.update(posting_group_id=GROUP, posting_binding_id=BINDING, posting_account_id=ACCOUNT)
        settings = replace(self.settings, **{**posting, **overrides})
        self.started_at = int(self.clock())
        service = TradeService(self.store, self.backend, self.messenger, self.recognizer, settings,
                               clock=self.clock, posting_classifier=self.classify, posting_outbound=self.channel,
                               posting_roster_reader=self.roster if native_advertisement else None,
                               group_route_reader=group_route_reader)
        self.service = service
        if native_advertisement:
            roster = service.posting.roster
            snapshot = roster.snapshot()
            if snapshot["version"] == 0:
                roster.confirm({"route": self.route, "roster_revision": snapshot["roster_revision"],
                                "expected_version": 0, "employee_ids": ["employee"]}, "offline-operator")
            config = service.reply_configuration
            defaults = config.snapshot(ADVERTISEMENT_SCENARIO)["global"]
            if defaults["version"] == 0:
                config.save({"scenario": ADVERTISEMENT_SCENARIO, "route": None, "modes": {}, "expected_version": 0,
                             "expected_global_version": 0, "values": {**defaults["values"], "quote_enabled": True}},
                            "offline-operator")
        application = create_app(settings, service=service)
        application.config.update(TESTING=True)
        self.client = application.test_client()
        response = self.client.post("/api/session", json={"username": settings.operator_id,
                                                           "password": self.credentials["operator"]})
        assert response.status_code == 200, response.text
        self.csrf = {"X-CSRF-Token": response.json["csrf"]}
        self.clock.advance(1)

    def event(self, text=ADVERTISEMENT, *, sender="buyer", group=GROUP, binding=BINDING, account=ACCOUNT,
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
    posting.start(native_advertisement=True)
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
    assert len(reminder_actions(state)) == len(posting.channel.calls) == 1
    assert not posting.messenger.sends


def test_posting_violation_is_visible_in_observe_only_mode(posting):
    posting.start(reminders=False)
    event = posting.event()
    posting.ingest(event)
    posting.run()
    state = posting.state()
    record, = state["posting_compliance"]["records"]
    assert (record["event_id"], record["state"], record["reason"]) == (event["event_id"], "violation", ADVERTISEMENT_SCENARIO)
    assert record["issue_id"] and state["posting_compliance"]["reminders_enabled"] is False
    assert reminder_actions(state) == posting.messenger.sends == []


def test_posting_reminders_can_submit_with_general_execution_disabled(posting):
    posting.start(send_enabled=False, reply_planning_enabled=True, native_advertisement=True)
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
    native, = posting.channel.calls
    assert (action["state"], action["action_key"] + ":quote", violation["event_id"]) == (
        "submitted", native["action_key"], native["quote"]["event_id"])
    assert posting.backend.executions == posting.messenger.sends == []


def test_recovered_post_is_judged_but_never_enqueues_a_group_reminder(posting):
    posting.start(native_advertisement=True)
    event = posting.event(delivery_mode="recovery")
    posting.ingest(event)
    posting.run()
    state = posting.state()
    verdict, = state["posting_compliance"]["records"]
    assert verdict["event_id"] == event["event_id"] and verdict["state"] == "violation"
    assert not reminder_actions(state) and not posting.messenger.sends and not posting.channel.calls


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


@pytest.mark.parametrize("category,evidence", [("non_trade", "原文没有的证据"), (ADVERTISEMENT_SCENARIO, "原文没有的证据"),
                                              (ADVERTISEMENT_SCENARIO, ""), (ADVERTISEMENT_SCENARIO, "长" * 257)])
def test_unknown_semantics_and_unverified_evidence_do_not_trigger_a_reminder(posting, category, evidence):
    posting.start()
    ambiguous = posting.event("等有空看一下")
    original = "给我发一下" + "长" * 257
    fabricated = posting.event(original)
    posting.classifications[original] = (category, evidence)
    posting.ingest(ambiguous)
    posting.ingest(fabricated)
    posting.run()
    state = posting.state()
    assert {record["event_id"]: (record["state"], record["reason"]) for record in state["posting_compliance"]["records"]} == {
        event["event_id"]: ("review", "classification_uncertain") for event in (ambiguous, fabricated)}
    assert reminder_actions(state) == posting.messenger.sends == []


NORMAL_SAMPLES = ("再便宜二十能成交吗", "这单下午一起交货", "上次买的手机充不了电，能售后吗", "大家晚上吃什么")
LEGACY_SAMPLE = "旧分类暂无法分流"
SAFE_REPLY_INTENTS = [{"intent": "clarify", "text": "能确认是什么机型吗？", "risk_level": "low"},
                      {"intent": "customer_service"}]
SAFE_ANSWER = {"auto_send": True, "final_action": "reply", "risk_level": "low", "reply": "合成客服答复"}


@pytest.mark.parametrize("trusted_roster", [False, True])
def test_first_run_and_review_keep_normal_and_legacy_patrol_intents_manual(posting, trusted_roster):
    posting.start(native_advertisement=trusted_roster, send_enabled=True, reply_planning_enabled=True)
    posting.recognizer.answer = Mock(return_value=SAFE_ANSWER)
    samples = (*NORMAL_SAMPLES, LEGACY_SAMPLE)
    for text in samples:
        posting.classifications[text] = ("non_trade" if text == LEGACY_SAMPLE else "normal_communication", text)
        posting.recognizer.plans[text] = SAFE_REPLY_INTENTS
        event = posting.event(text)
        accepted = posting.ingest(event)
        assert posting.ingest(event)["duplicate"]
        assert not posting.store.get("posting_record", event["event_id"])
        posting.run()
        batch_id = accepted["batch_id"]
        record = posting.store.get("posting_record", event["event_id"])
        expected = ("review", "legacy_non_trade_unresolved", "non_trade") if text == LEGACY_SAMPLE else (
            "allowed", "normal_communication", "normal_communication")
        assert (record["state"], record["reason"], record["category"]) == expected
        assert record["excerpt"] == text and "action_key" not in record
        assert posting.store.event("intent:" + batch_id + ":0:0") == {"review_required": True}
        assert posting.store.event("intent:" + batch_id + ":0:1") == {"review_required": True}
    batch = posting.store.get("batch", batch_id)
    issue, = [issue for issue in posting.store.list("issue") if issue["subject_id"] == batch_id and issue["reason"] == "clarify"]
    decisions = BRIDGE + f"/matters/issue/{issue['id']}/decisions"
    payload = {"decision": "continue", "expected_version": issue["_version"], "subject_expected_version": batch["_version"],
               "recognition": {"intents": SAFE_REPLY_INTENTS}, "reason": "合成证据人工核对"}
    assert posting.client.post(decisions, json={**payload, "subject_expected_version": 0}, headers=posting.csrf).status_code == 409
    assert posting.client.post(decisions, json=payload, headers=posting.csrf).status_code == 200
    posting.start(native_advertisement=trusted_roster, send_enabled=True, reply_planning_enabled=True)
    assert posting.ingest(event)["duplicate"]
    posting.run()
    assert posting.store.get("batch", batch_id)["corrected_by"]
    assert posting.store.get("posting_record", event["event_id"]) == record
    assert posting.store.event("intent:" + batch_id + ":1:0") == {"review_required": True}
    assert posting.store.event("intent:" + batch_id + ":1:1") == {"review_required": True}
    assert posting.classified == list(samples)
    assert {issue["reason"] for issue in posting.store.list("issue")} == {"clarify", "customer_service_review"}
    assert len(posting.store.list("issue")) == 2 * len(samples)
    assert {issue["reason"] for issue in posting.state()["issues"]} == {"clarify", "customer_service_review"}
    assert not posting.store.list("clarification") and not posting.messenger.sends and not posting.channel.calls
    assert not reminder_actions(posting.state()) and not posting.state()["posting_compliance"]["violation_counts"]
    assert not {"clarification_asked", "customer_service_answer"} & {row["name"] for row in posting.store.evidence()}
    posting.recognizer.answer.assert_not_called()


@pytest.mark.parametrize("trusted_roster", [False, True])
def test_normal_patrol_message_does_not_swallow_an_independent_purchase(posting, trusted_roster):
    posting.start(native_advertisement=trusted_roster, send_enabled=True, reply_planning_enabled=True)
    text = NORMAL_SAMPLES[0]
    posting.classifications[text] = ("normal_communication", text)
    posting.recognizer.plans[text] = SAFE_REPLY_INTENTS
    posting.recognizer.answer = Mock(return_value=SAFE_ANSWER)
    first = posting.ingest(posting.event(text))
    second = posting.ingest(posting.event(PURCHASE))
    assert first["batch_id"] == second["batch_id"]
    posting.run()
    demand, = posting.state()["demands"]
    assert demand["quantity"] == 1
    assert posting.store.event("intent:" + first["batch_id"] + ":0:2") == {"processed": True}
    assert not posting.store.list("clarification")
    assert not any(payload["text"] in {SAFE_REPLY_INTENTS[0]["text"], SAFE_ANSWER["reply"]} for payload, _ in posting.messenger.sends)
    posting.recognizer.answer.assert_not_called()


def test_unrostered_advertisement_never_enters_seller_intake_or_submits_an_enabled_correction(posting):
    posting.start(send_enabled=True, reply_planning_enabled=True)
    configuration = posting.service.reply_configuration
    defaults = configuration.snapshot(ADVERTISEMENT_SCENARIO)["global"]
    configuration.save({"scenario": ADVERTISEMENT_SCENARIO, "route": None, "modes": {}, "expected_version": 0,
        "expected_global_version": 0, "values": {**defaults["values"], "quote_enabled": True, "mention_enabled": True}}, "offline-operator")
    link = "https://example.test/product"
    text = ADVERTISEMENT + " " + link
    posting.classifications[text] = (ADVERTISEMENT_SCENARIO, "领优惠券")
    event = posting.event(text)
    posting.recognizer.plans[text] = [{"intent": "sell", "source_links": [link], "source_message_ids": [event["event_id"]],
                                       "filters": {"model": "iPhone 15 Pro"}, "quantity": 1}]
    accepted = posting.ingest(event)
    posting.ingest(posting.event(PURCHASE))
    posting.run()
    record = posting.store.get("posting_record", event["event_id"])
    assert record["reason"] == ADVERTISEMENT_SCENARIO and record["reply_plan"]["quote_enabled"] and record["reply_plan"]["mention_enabled"]
    assert not posting.store.list("publication") and not posting.store.list("group_product_post")
    messages, _ = posting.recognizer.calls[0]
    assert [message["text"] for message in messages] == [PURCHASE]
    assert posting.store.get("batch", accepted["batch_id"])["state"] == "processed"
    assert posting.store.action(record["action_key"])["outcome"]["reason"] == "patrol_roster_unverified"
    assert not posting.channel.calls and not any(payload.get("message_class") == "group_posting_reminder" for payload, _ in posting.messenger.sends)
    assert posting.state()["posting_compliance"]["violation_counts"][0]["count"] == 1


@pytest.mark.parametrize("patrol_enabled", [False, True])
def test_non_patrol_or_unaffected_legacy_category_keeps_ordinary_customer_service(posting, patrol_enabled):
    posting.start(enabled=patrol_enabled, reminders=patrol_enabled, send_enabled=True, reply_planning_enabled=True)
    posting.recognizer.answer = Mock(return_value=SAFE_ANSWER)
    text = "消息不明确"
    posting.recognizer.plans[text] = [{"intent": "customer_service"}]
    event = posting.event(text)
    posting.ingest(event)
    posting.run()
    posting.recognizer.answer.assert_called_once()
    assert [payload["text"] for payload, _ in posting.messenger.sends] == [SAFE_ANSWER["reply"]]
    assert posting.service.posting.check_for_intake(event) is None


@pytest.mark.parametrize("state", ["executing", "unknown", "missing"])
def test_unrostered_intake_does_not_restart_incomplete_checks(posting, state):
    posting.start()
    text = NORMAL_SAMPLES[0]
    posting.classifications[text] = ("normal_communication", text)
    event = posting.event(text, occurred_at=posting.started_at if state == "missing" else None)
    posting.ingest(event)
    key = "posting-check:" + event["event_id"]
    if state == "executing":
        assert posting.store.claim(key)
    if state == "unknown":
        posting.store.settle(key, "unknown", {})
    assert posting.service.posting.check_for_intake(event) is None
    assert posting.service.posting.check_for_intake(event) is None
    action = posting.store.action(key)
    assert (action["state"] if action else "missing") == state
    assert posting.classified == [] and not posting.store.list("posting_record")


@pytest.mark.parametrize("state", ["cancelled", "blocked"])
def test_roster_check_without_source_verdict_keeps_intake_unblocked(posting, state):
    posting.start(native_advertisement=True)
    text = PUBLICATION
    posting.classifications[text] = ("publication", "出售")
    event = posting.event(text)
    posting.ingest(event)
    key = "posting-check:" + event["event_id"]
    posting.store.settle(key, state, {"reason": "posting_activation_changed"})
    assert posting.service.posting.check_for_intake(event) is None
    assert not posting.store.list("posting_record")


@pytest.mark.parametrize("state", ["queued", "executing"])
def test_roster_check_still_pending_keeps_intake_unblocked_without_classification(posting, state):
    posting.start(native_advertisement=True)
    text = PUBLICATION
    posting.classifications[text] = ("publication", "出售")
    event = posting.event(text)
    posting.ingest(event)
    key = "posting-check:" + event["event_id"]
    if state == "queued":
        posting.store.action_guard = lambda action: action["kind"] != "posting_check"
    else:
        assert posting.store.claim(key)
    assert posting.service.posting.check_for_intake(event) is None
    assert posting.service.posting.check_for_intake(event) is None
    action = posting.store.action(key)
    assert action["state"] == state
    assert posting.classified == [] and not posting.store.list("posting_record")


def test_historical_non_trade_record_and_unknown_reminder_stay_unchanged(posting):
    posting.start()
    event = posting.event(LEGACY_SAMPLE)
    accepted = posting.ingest(event)
    check = "posting-check:" + event["event_id"]
    key = "posting-reminder:" + event["event_id"]
    historical = {field: event[field] for field in ("event_id", "group_id", "binding_id", "account_id", "sender_id", "occurred_at")}
    historical.update(batch_id=accepted["batch_id"], state="violation", reason="non_trade_message", category="non_trade",
                      action_key=key, activation=posting.service.posting.activation)
    historical = posting.store.put("posting_record", event["event_id"], historical)
    posting.store.settle(check, "confirmed", {"checked": True})
    posting.store.queue(key, "posting_reminder", event["event_id"], {"source_event_id": event["event_id"]}, group_id=GROUP)
    posting.store.settle(key, "unknown", {"reason": "legacy_unknown"})
    prior = posting.store.action(key)
    posting.start()
    assert posting.ingest(event)["duplicate"]
    posting.run()
    assert posting.store.get("posting_record", event["event_id"]) == historical
    assert posting.store.action(key) == prior and not posting.classified
    assert posting.state()["posting_compliance"]["violation_counts"][0]["count"] == 1
    assert not posting.messenger.sends and not posting.channel.calls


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
def test_pause_blocks_posting_reminders_until_resumed_in_the_same_activation(posting, scope_type, scope_id):
    posting.start(native_advertisement=True)
    posting.ingest(posting.event(PUBLICATION, sender="employee"))
    posting.pause(True, scope_type, scope_id)
    event = posting.event()
    posting.ingest(event)
    posting.run()
    assert posting.state()["posting_compliance"]["records"] == posting.classified == posting.messenger.sends == posting.channel.calls == []

    posting.pause(False, scope_type, scope_id)
    posting.run()
    record, = posting.state()["posting_compliance"]["records"]
    assert record["event_id"] == event["event_id"] and len(posting.channel.calls) == 1 and not posting.messenger.sends


def test_posting_work_paused_in_a_prior_activation_never_replays_after_restart(posting):
    posting.start(native_advertisement=True)
    posting.pause(True)
    paused_event = posting.event()
    posting.ingest(paused_event)
    posting.run()
    assert posting.classified == posting.messenger.sends == posting.channel.calls == []

    posting.start(native_advertisement=True)
    posting.pause(False)
    assert posting.ingest(paused_event)["status"] == "duplicate"
    posting.run()
    assert posting.state()["posting_compliance"]["records"] == posting.classified == posting.messenger.sends == posting.channel.calls == []

    fresh_event = posting.event()
    posting.ingest(fresh_event)
    posting.run()
    record, = posting.state()["posting_compliance"]["records"]
    assert record["event_id"] == fresh_event["event_id"] and len(posting.channel.calls) == 1 and not posting.messenger.sends


@pytest.mark.parametrize("receipt_state", ["submitted", "timeout", "wrong-binding"])
def test_posting_reminder_targets_only_the_source_group_and_is_not_retried(posting, receipt_state):
    posting.start(native_advertisement=True)
    if receipt_state == "timeout":
        def timeout(action):
            raise TimeoutError("synthetic uncertain submission")
        posting.channel.respond = timeout
    elif receipt_state == "wrong-binding":
        posting.channel.respond = lambda action: {"status": "submitted", "receipt_id": "synthetic",
            "action": {**action, "route": {**action["route"], "binding_id": "unrelated-binding"}}}
    event = posting.event()
    assert posting.ingest(event)["status"] == "accepted"
    assert posting.ingest(event)["status"] == "duplicate"
    posting.run()
    assert posting.ingest(event)["status"] == "duplicate"
    posting.run()
    posting.clock.advance(600)
    posting.start(native_advertisement=True)
    assert posting.ingest(event)["status"] == "duplicate"
    posting.run()
    state = posting.state()
    record, = state["posting_compliance"]["records"]
    action, = reminder_actions(state)
    native, = posting.channel.calls
    assert record["action_key"] == action["action_key"] and native["action_key"] == action["action_key"] + ":quote"
    assert native["route"] == posting.route
    assert action["payload"]["message_class"] == "group_posting_reminder" and native["quote"]["event_id"] == event["event_id"]
    assert (action["state"], action["attempts"]) == ("submitted" if receipt_state == "submitted" else "unknown", 1)
    assert action["outcome"].get("receiver_visible") is not True
    assert posting.classified == [ADVERTISEMENT] and not posting.messenger.sends


@pytest.mark.parametrize("decision", ["record_penalty", "mark_false_positive", "resolve_violation"])
def test_operator_decision_records_an_audit_without_mutating_source_or_executing_penalty(posting, decision):
    posting.start(native_advertisement=True)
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
    assert reminder_actions(current) == reminder_actions(state) and len(posting.channel.calls) == 1 and not posting.messenger.sends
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
    classifier = {PUBLICATION: {"category": "publication", "evidence": "出售"}}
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
    violation = callback("970004", int(clock()), sender="fixture-seller", text=f"引用：{PUBLICATION}\n1")
    violation["data"]["quote"] = {"display_text": "1", "fields": [{"number": 2, "utf8": "771"}]}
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
        ("violation", "invalid_quote_target")]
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
