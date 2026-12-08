"""Exercise scoped product corrections with synthetic two-step transport receipts."""

from copy import deepcopy
from dataclasses import replace

import pytest

from test_local_reply_backend import ReplyHarness
from test_main_backend import deployment
from local_posting_remediation import COMMANDS, KEY_PREFIX, OPERATION, PATH, PURPOSE


LINKLESS = "出售 iPhone 15 Pro，256G，黑色，靓机，1台，报价2900元。"


class PatrolHarness(ReplyHarness):
    def __init__(self, deployment, patch):
        self.corrections = []
        self.correction_problem = None
        deployment["config"]["local_patrol"] = {
            "enabled": True, "reminders_enabled": True, "route": deepcopy(deployment["route"])}
        super().__init__(deployment, patch)
        self.confirm_roster()

    def read_members(self, route):
        proof = super().read_members(route)
        proof["members"] = [{**member, "nickname": member["member_id"]} for member in proof["members"]]
        return proof

    def start(self):
        super().start()
        self.service.posting.classifier = self.classify
        self.patch.setattr(self.service.posting.test_remediation.endpoint, "request", self.submit_correction)

    def submit_correction(self, method, path, body):
        assert (method, path) == ("POST", PATH)
        assert body["purpose"] == PURPOSE and body["reason"] in {
            "publication_link_missing", "publication_unrelated_promotion"}
        assert body["text"] == "老板，这条商品帖不满足我们的要求，请重新发送。"
        self.corrections.append(deepcopy(body))
        if self.correction_problem == "timeout":
            raise TimeoutError("synthetic lost correction response")
        receipt = {**{field: body[field] for field in (
            "scope", "binding_id", "account_id", "conversation_id", "source_event_id")},
            "action_key": KEY_PREFIX + body["source_event_id"].removeprefix("scrm:wecom:"),
            "purpose": PURPOSE, "operation": OPERATION, "quoted_message_id": body["message_id"],
            "mention_member_ids": [body["sender_id"]], "receiver_visible": False,
            "state": "submitted", "proof_level": "submission", "reason": "",
            "steps": {name: {"command": command, "state": "submitted", "proof_level": "submission", "reason": ""}
                      for name, command in COMMANDS.items()}}
        if self.correction_problem in ("mention_blocked", "mention_unknown"):
            receipt["state"] = "partial"
            receipt["steps"]["mention"].update(state="blocked" if self.correction_problem == "mention_blocked" else "unknown",
                                                proof_level="none", reason="synthetic_mention_incomplete")
        elif self.correction_problem == "quote_blocked":
            receipt.update(state="blocked", proof_level="none")
            receipt["steps"]["quote"].update(state="blocked", proof_level="none", reason="synthetic_quote_rejected")
            receipt["steps"]["mention"].update(state="not_sent", proof_level="none", reason="synthetic_quote_rejected")
        elif self.correction_problem:
            field = self.correction_problem
            if field == "steps":
                receipt["steps"]["quote"]["command"] = 11069
            elif field == "mention_member_ids":
                receipt[field] = ["different-person"]
            else:
                receipt[field] = "different-contract-value"
        return receipt

    @staticmethod
    def classify(text):
        for token, category in (("出售", "publication"), ("求购", "purchase"),
                                ("进返利群", "independent_advertisement"), ("大家晚上吃什么", "normal_communication")):
            if token in text:
                return {"category": category, "evidence": token}
        return {"category": "uncertain"}

    def confirm_roster(self):
        roster = self.service.posting.roster
        snapshot = roster.snapshot(self.route["group_id"])
        roster.confirm({"route": self.route, "expected_version": snapshot["version"],
            "roster_revision": snapshot["roster_revision"],
            "employee_ids": [self.route["account_id"], "employee-sender"]}, "synthetic-admin")
        self.clock.advance(1)

    def violation(self, message="linkless-product", **fields):
        event = self.event(message, text=LINKLESS, **fields)
        self.recognizer.plans[LINKLESS] = {"intents": [],
            "seller_intake": {"status": "needs_review", "reasons": ["product_link_missing"]}}
        return event, self.ingest(event)


@pytest.fixture
def patrol(deployment, monkeypatch):
    case = PatrolHarness(deployment, monkeypatch)
    yield case
    case.ordinary_send.assert_not_called()


def test_real_ingress_registers_one_violation_and_deduplicates_exact_two_step_correction(patrol):
    event, accepted = patrol.violation()
    assert patrol.ingest(event)["duplicate"] is True
    patrol.run(30)
    patrol.run(1)
    state = patrol.service.posting.state()
    record, = state["records"]
    assert (record["event_id"], record["state"], record["reason"]) == (
        event["event_id"], "violation", "publication_link_missing")
    assert state["enabled"] is True and state["reminders_enabled"] is True
    assert state["runtime"]["publication_reminders_effective"] is True
    assert state["runtime"]["generic_reminders_effective"] is False
    assert state["runtime"]["scope"] == "publication_violations_only"
    assert state["runtime"]["blocked_by"] == ["generic_sender_missing"]
    assert state["runtime"]["group_id"] == patrol.route["group_id"]
    assert state["runtime"]["last_started_at"] == state["runtime"]["last_finished_at"] == patrol.clock()
    assert state["runtime"]["last_error"] == ""
    assert len(state["violation_counts"]) == 1 and state["violation_counts"][0]["count"] == 1
    action = patrol.store.action("posting-check:" + event["event_id"])
    assert action["payload"]["reminders_at_intake"] is False
    assert action["payload"]["publication_reminders_at_intake"] is True
    assert action["state"] == "confirmed" and action["attempts"] == 1
    batch = patrol.store.get("batch", accepted["batch_id"])
    assert batch["state"] == "processed" and batch["events"] == [event]
    assert "recognition" not in batch and not patrol.recognizer.requests
    assert [issue["reason"] for issue in patrol.store.list("issue")] == ["group_posting_violation"]
    assert not patrol.store.list("publication") and not patrol.store.list("group_product_post")
    assert not patrol.store.list("demand") and not patrol.requests
    reminder, = [action for action in patrol.store.actions() if action["kind"] == "posting_reminder"]
    assert reminder["state"] == "submitted" and reminder["attempts"] == 1
    assert reminder["outcome"]["operation"] == OPERATION
    assert reminder["outcome"]["remediation_status"] == "submitted"
    assert reminder["outcome"]["receiver_visible"] is False
    body, = patrol.corrections
    assert body["source_event_id"] == event["event_id"] and body["sender_id"] == event["sender_id"]
    assert body["expires_at"] == int(patrol.clock()) - 1 + 45
    assert patrol.client.get("/healthz").json["local_patrol"] == state["runtime"]
    patrol.assert_history_unchanged()


def test_reposted_violation_counts_once_per_original_message_without_normal_seller_review(patrol):
    first, _ = patrol.violation("first-invalid-post")
    patrol.run(30)
    second, _ = patrol.violation("second-invalid-post")
    assert patrol.ingest(first)["duplicate"] is True
    assert patrol.ingest(second)["duplicate"] is True
    patrol.run(30)
    patrol.run(1)
    state = patrol.service.posting.state()
    assert {record["event_id"] for record in state["records"]} == {first["event_id"], second["event_id"]}
    assert state["violation_counts"][0]["count"] == 2
    assert [issue["reason"] for issue in patrol.store.list("issue")] == ["group_posting_violation"] * 2
    assert not patrol.recognizer.requests and not patrol.requests
    assert len(patrol.corrections) == 2


def test_all_violation_batch_with_existing_recognition_keeps_evidence_without_normal_seller_issue(patrol):
    event, accepted = patrol.violation()
    recognition = {"intents": [{"intent": "sell", "source_message_ids": [event["event_id"]]}],
        "seller_intake": {"status": "needs_review", "reasons": ["product_link_missing"]}}
    batch = patrol.store.get("batch", accepted["batch_id"])
    patrol.store.put("batch", batch["id"], {**batch, "recognition": recognition, "corrected_by": "synthetic-admin"})
    patrol.run(30)
    current = patrol.store.get("batch", accepted["batch_id"])
    assert current["state"] == "processed" and current["recognition"] == recognition
    assert current["corrected_by"] == "synthetic-admin" and current["events"] == [event]
    assert [issue["reason"] for issue in patrol.store.list("issue")] == ["group_posting_violation"]
    assert not patrol.store.list("publication") and not patrol.recognizer.requests and not patrol.requests


@pytest.mark.parametrize("case", ["disabled", "review"])
def test_unconfirmed_violation_keeps_the_original_seller_review_flow(patrol, case):
    if case == "disabled":
        patrol.service.settings = replace(patrol.service.settings, posting_compliance_enabled=False,
                                          posting_reminders_enabled=False)
    else:
        patrol.service.posting.classifier = lambda text: {"category": "uncertain"}
    event, accepted = patrol.violation()
    patrol.run(30)
    assert patrol.store.get("batch", accepted["batch_id"])["state"] == "blocked"
    assert [issue["reason"] for issue in patrol.store.list("issue")] == ["seller_conditions_need_review"]
    assert [message["message_id"] for message in patrol.recognizer.requests[0][0]] == [event["event_id"]]


def test_requested_patrol_reminders_preserve_the_exact_sample_purchase_quote(patrol):
    event, _ = patrol.buy()
    patrol.run(60)
    assert patrol.service.test_purchase_quotes.configured
    assert patrol.decision(event)["state"] == "matched"
    assert patrol.receipt(event)["status"] == "submitted" and len(patrol.requests) == 1
    assert patrol.service.posting.state()["records"][0]["state"] == "allowed"
    assert not patrol.service.settings.send_enabled and patrol.service.settings.wecom_group_mode == "test"
    patrol.service.local_test_patrol["route"] = {**patrol.route, "group_id": "R:other"}
    assert not patrol.service.test_purchase_quotes.configured
    patrol.assert_history_unchanged()


def test_restart_does_not_touch_prior_queued_or_expired_executing_patrol_work(patrol):
    old_event, _ = patrol.violation("old-queued")
    executing_event, _ = patrol.violation("old-executing", sender="second-merchant")
    executing_key = "posting-check:" + executing_event["event_id"]
    assert patrol.store.claim(executing_key)
    reminder_event, _ = patrol.violation("old-reminder", sender="second-merchant")
    patrol.service.posting.check_for_intake(reminder_event)
    reminder = patrol.store.action("posting-reminder:" + reminder_event["event_id"])
    assert reminder["state"] == "queued"
    assert patrol.store.claim(reminder["action_key"])
    old_actions = {action["action_key"]: deepcopy(action) for action in patrol.store.actions()
                   if action["kind"] in ("posting_check", "posting_reminder")}
    old_records = deepcopy(patrol.service.posting.state()["records"])
    patrol.clock.advance(150)
    patrol.start()
    patrol.clock.advance(1)
    fresh_event, _ = patrol.violation("new-after-restart")
    assert patrol.ingest(old_event)["duplicate"] is True
    patrol.run(30)
    for key, original in old_actions.items():
        assert patrol.store.action(key) == original
    assert {record["event_id"] for record in patrol.service.posting.state()["records"]} == {
        fresh_event["event_id"], *[record["event_id"] for record in old_records]}
    assert [body["source_event_id"] for body in patrol.corrections] == [fresh_event["event_id"]]
    assert not patrol.requests and not patrol.service.posting.outbound.channel
    patrol.assert_history_unchanged()


def test_pause_holds_check_without_classification_then_resume_processes_once(patrol):
    calls = []

    def classify(text):
        calls.append(text)
        return PatrolHarness.classify(text)

    patrol.service.posting.classifier = classify
    patrol.pause(True)
    event, _ = patrol.violation()
    patrol.run(30)
    assert not calls and not patrol.service.posting.state()["records"]
    assert patrol.store.action("posting-check:" + event["event_id"])["attempts"] == 0
    patrol.pause(False)
    patrol.run(1)
    patrol.run(1)
    assert calls == [LINKLESS]
    assert patrol.service.posting.state()["violation_counts"][0]["count"] == 1
    assert not patrol.requests


def test_employee_and_recovery_do_not_create_local_patrol_verdicts(patrol):
    patrol.violation("staff-product", sender="employee-sender")
    patrol.violation("recovered-product", delivery_mode="recovery")
    patrol.run(30)
    assert patrol.service.posting.state()["records"] == []
    assert patrol.service.posting.state()["violation_counts"] == []
    assert not patrol.recognizer.requests and not patrol.requests and not patrol.corrections


@pytest.mark.parametrize("problem,status,proof", [
    ("mention_blocked", "partial", "submission"), ("mention_unknown", "partial", "submission"),
    ("timeout", "unknown", "none"), ("quote_blocked", "not_sent", "none"),
])
def test_incomplete_or_rejected_correction_is_never_retried_after_poll_or_restart(patrol, problem, status, proof):
    patrol.correction_problem = problem
    event, _ = patrol.violation()
    patrol.run(30)
    action_key = "posting-reminder:" + event["event_id"]
    original = patrol.store.action(action_key)
    assert original["state"] == ("blocked" if status == "not_sent" else "unknown")
    assert original["outcome"]["remediation_status"] == status and original["outcome"]["proof_level"] == proof
    assert original["outcome"]["definitely_not_sent"] is (status == "not_sent")
    if status == "partial":
        assert original["outcome"]["steps"]["quote"]["state"] == "submitted"
    patrol.run(1)
    patrol.start()
    patrol.run(1)
    assert patrol.store.action(action_key) == original and len(patrol.corrections) == 1


@pytest.mark.parametrize("field", ["purpose", "source_event_id", "action_key", "quoted_message_id", "operation",
                                  "mention_member_ids", "steps"])
def test_correction_rejects_mismatched_contract_receipt_without_retry(patrol, field):
    patrol.correction_problem = field
    event, _ = patrol.violation()
    patrol.run(30)
    action = patrol.store.action("posting-reminder:" + event["event_id"])
    assert action["state"] == "unknown" and action["outcome"]["remediation_status"] == "unknown"
    patrol.run(1)
    assert len(patrol.corrections) == 1


@pytest.mark.parametrize("change", ["pause", "employee", "revoke", "route", "reminders", "key", "expired"])
def test_queued_correction_rechecks_current_gates_before_any_transport(patrol, change):
    event, _ = patrol.violation()
    patrol.service.posting.check_for_intake(event)
    action_key = "posting-reminder:" + event["event_id"]
    assert patrol.store.action(action_key)["state"] == "queued"
    if change == "pause":
        patrol.pause(True)
    elif change == "employee":
        roster = patrol.service.posting.roster
        snapshot = roster.snapshot(patrol.route["group_id"])
        roster.confirm({"route": patrol.route, "expected_version": snapshot["version"],
            "roster_revision": snapshot["roster_revision"],
            "employee_ids": [event["sender_id"], patrol.route["account_id"]]}, "synthetic-admin")
    elif change == "revoke":
        whitelist = patrol.service.group_whitelist
        snapshot = whitelist.snapshot()
        whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
            "selections": [{"route": patrol.route, "category": "off"}]}, "synthetic-admin")
    elif change == "route":
        patrol.service.local_test_patrol["route"] = {**patrol.route, "group_id": "R:other"}
    elif change == "reminders":
        patrol.service.settings = replace(patrol.service.settings, posting_reminders_enabled=False)
    elif change == "key":
        from pathlib import Path

        Path(patrol.deployment["config"]["local_reply"]["quote_key_file"]).write_text("rotated-key", encoding="ascii")
    else:
        patrol.clock.advance(patrol.service.settings.batch_seconds + 91)
    patrol.run(1)
    assert not patrol.corrections


def test_normal_communication_is_recorded_without_reminder_or_count(patrol):
    event = patrol.event("generic-chat", text="大家晚上吃什么")
    patrol.recognizer.plans[event["content"]["text"]] = {"intents": []}
    accepted = patrol.ingest(event)
    patrol.run(30)
    record, = patrol.service.posting.state()["records"]
    assert (record["state"], record["reason"]) == ("allowed", "normal_communication") and "action_key" not in record
    assert not patrol.service.posting.state()["violation_counts"]
    assert patrol.store.get("batch", accepted["batch_id"])["state"] == "processed"
    assert not patrol.corrections and not patrol.requests


@pytest.mark.parametrize("case", ["late_intake", "disabled_at_intake"])
def test_intake_without_current_correction_permission_never_backfills_a_reminder(patrol, case):
    if case == "late_intake":
        patrol.clock.advance(40)
        event, _ = patrol.violation(occurred_at=patrol.clock() - 31)
    else:
        patrol.service.settings = replace(patrol.service.settings, posting_reminders_enabled=False)
        event, _ = patrol.violation()
        patrol.service.settings = replace(patrol.service.settings, posting_reminders_enabled=True)
    action = patrol.store.action("posting-check:" + event["event_id"])
    assert action["payload"]["publication_reminders_at_intake"] is False
    patrol.run(30)
    record, = patrol.service.posting.state()["records"]
    assert record["state"] == "violation" and "action_key" not in record
    assert not patrol.corrections


def test_unrelated_promotion_uses_the_same_explicit_correction_purpose(patrol):
    text = LINKLESS + " 微信扫码领优惠券 https://mock-goods.example.test/product/TEST-IP15P-256-BK"
    patrol.service.posting.classifier = lambda original: {"category": "publication_promotion", "evidence": "领优惠券"}
    event = patrol.event("product-promotion", text=text)
    patrol.ingest(event)
    patrol.run(30)
    body, = patrol.corrections
    assert body["reason"] == "publication_unrelated_promotion" and body["purpose"] == PURPOSE
    assert not patrol.recognizer.requests and not patrol.requests


def test_reading_state_and_health_never_runs_classifier_and_reports_runner_error(patrol, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("readback called a model or transport")

    patrol.service.posting.classifier = forbidden
    assert patrol.client.get("/healthz").status_code == 200
    assert patrol.service.posting.state()["runtime"]["last_started_at"] is None
    monkeypatch.setattr(patrol.service.group_rules, "run", lambda: (_ for _ in ()).throw(RuntimeError("synthetic")))
    with pytest.raises(RuntimeError):
        patrol.run()
    runtime = patrol.service.posting.state()["runtime"]
    assert runtime["last_error"] == "RuntimeError"
    assert runtime["last_finished_at"] == patrol.clock()
