"""Offline acceptance of scoped patrol findings, inventory decisions and native reminders."""
from datetime import datetime, timezone

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.store import TradeStore
from middle_platform.wecom_group_outbound import OfflineWeComChannel
from tests.test_group_posting_compliance import forbid_network
from tests.test_trade_business import Backend, Clock, Messenger, Recognizer


ROUTE = {"scope": "patrol-test", "account_id": "receiver", "binding_id": "binding", "group_id": "R:patrol"}
SELLER, BUYER, STAFF, NEWCOMER = "seller", "buyer", "staff", "newcomer"
GROUP = ROUTE["group_id"]
LINK = "https://share.example/product"
LINKLESS = "  出售 iPhone 15 Pro 256G\n合成报价 2800 元  "
CORRECTION = "老板，这条商品帖不满足我们的要求，请重新发送。"


class PatrolBackend(Backend):
    def __init__(self):
        super().__init__()
        self.approved = set()

    def resolve_member(self, wechat_id, group_id):
        if group_id != GROUP or wechat_id not in self.approved:
            return {"approved": False}
        return {"approved": True, "member_role": "merchant", "merchant_id": "business-" + wechat_id}


class PatrolHarness:
    def __init__(self, directory):
        self.path = directory / "trade.sqlite3"
        self.clock = Clock()
        self.settings = Settings(scope=ROUTE["scope"], data_dir=str(directory), batch_seconds=1,
            background_enabled=False, send_enabled=False, reply_planning_enabled=False,
            posting_compliance_enabled=True, posting_reminders_enabled=True,
            posting_group_id=GROUP, posting_account_id=ROUTE["account_id"], posting_binding_id=ROUTE["binding_id"])
        self.backend = PatrolBackend()
        self.messenger = Messenger()
        self.recognizer = Recognizer()
        self.members = {sender: sender + "-joined" for sender in (SELLER, BUYER, STAFF)}
        self.product_proofs = {}
        self.serial = 0
        self.channel = OfflineWeComChannel(self.capabilities, self.native_roster)
        self.restart()

    def restart(self):
        self.store = TradeStore(self.path, ROUTE["scope"], clock=self.clock)
        self.trade = TradeService(self.store, self.backend, self.messenger, self.recognizer, self.settings,
            clock=self.clock, posting_classifier=self.classify, posting_roster_reader=self.roster,
            posting_product_reader=self.product, posting_outbound=self.channel)

    def roster(self, route):
        return {"route": dict(ROUTE), "members": [{"member_id": sender, "membership_id": membership,
            "nickname": "同名", "current": True, "verified": True} for sender, membership in self.members.items()]}

    def capabilities(self, route):
        return {"route": dict(ROUTE), "operations": ["native_mention_and_quote", "native_quote"]}

    def native_roster(self, route):
        proof = self.roster(route)
        return {**proof, "members": [{**member, "mentionable": True} for member in proof["members"]]}

    def confirm(self, *employees):
        roster = self.trade.posting.roster
        snapshot = roster.snapshot()
        confirmed = roster.confirm({"route": snapshot["route"], "roster_revision": snapshot["roster_revision"],
            "expected_version": snapshot["version"], "employee_ids": list(employees)}, "operator-admin")
        self.clock.advance(1)
        return confirmed["version"]

    @staticmethod
    def classify(text):
        if "领优惠券" in text:
            return {"category": "publication_promotion", "evidence": "领优惠券"}
        for token, category in (("出售", "publication"), ("求购", "purchase")):
            if token in text:
                return {"category": category, "evidence": token}
        return {"category": "uncertain"}

    def product(self, route, event_id, links):
        status = self.product_proofs.get(event_id, "unknown")
        return {"route": dict(ROUTE), "event_id": event_id, "links": links, "status": status}

    def event(self, text=LINKLESS, *, sender=SELLER, quote=None, **overrides):
        self.serial += 1
        message = f"message-{self.serial}"
        route = {**ROUTE, **overrides}
        return {**route, "event_id": wecom_event_id(route["binding_id"], route["account_id"], route["group_id"], message),
            "message_id": message, "conversation_id": route["group_id"], "sender_id": sender, "type": "wechat.message",
            "direction": "in", "occurred_at": int(self.clock()),
            "content": {"text": text, "media": [], "wecom_posting": quote or {"quote_status": "none"}}}

    def offer(self, *, status, recognized=True, promotion=False):
        text = f"{LINKLESS} {LINK}" + (" 私加微信领优惠券" if promotion else "")
        event = self.event(text)
        self.product_proofs[event["event_id"]] = status
        if recognized:
            self.recognizer.plans[text] = [{"intent": "sell", "filters": {"model": "iPhone 15 Pro"},
                "source_message_ids": [event["event_id"]], "source_links": [LINK]}]
        return event

    def run(self):
        self.clock.advance(self.settings.batch_seconds + 1)
        self.trade.run({})

    def records(self):
        return {record["event_id"]: record for record in self.trade.state()["posting_compliance"]["records"]}


@pytest.fixture
def patrol(tmp_path):
    return PatrolHarness(tmp_path)


@pytest.mark.parametrize("receipt", ["submitted", "unknown"])
def test_linkless_post_triggers_one_exact_in_group_native_reminder_without_business_identity(patrol, receipt):
    def timeout(action):
        raise TimeoutError("synthetic submission result unknown")

    if receipt == "unknown":
        patrol.channel.respond = timeout
    patrol.confirm(STAFF)
    event = patrol.event()
    accepted = patrol.trade.ingest(event)
    assert accepted["accepted"] is True
    assert patrol.trade.ingest(event)["duplicate"] is True
    for coordinates in ({"group_id": "R:other"}, {"binding_id": "other-binding"}, {"account_id": "other-receiver"}):
        assert patrol.trade.ingest(patrol.event(**coordinates))["batch_id"] != accepted["batch_id"]
    patrol.run()
    patrol.restart()
    assert patrol.trade.ingest(event)["duplicate"] is True
    patrol.run()

    state = patrol.trade.state()
    record, = state["posting_compliance"]["records"]
    assert (record["event_id"], record["state"], record["reason"], record["merchant_id"]) == (
        event["event_id"], "violation", "publication_link_missing", "")
    assert patrol.channel.calls == [{"action_key": record["action_key"], "route": ROUTE,
        "operation": "native_mention_and_quote", "mention_member_ids": [SELLER], "text": CORRECTION,
        "quote": {"event_id": event["event_id"], "message_id": event["message_id"], "sender_id": SELLER, "text": LINKLESS}}]
    action, = [item for item in state["actions"] if item["kind"] == "posting_reminder"]
    assert (action["state"], action["attempts"], action["outcome"]["receiver_visible"]) == (receipt, 1, False)
    assert state["group_product_posts"] == state["publications"] == state["demands"] == patrol.messenger.sends == []
    assert not [item for item in state["actions"] if item["kind"] == "message"]
    batch = patrol.store.get("batch", accepted["batch_id"])
    assert batch["state"] == "processed" and batch["events"] == [event]
    assert "merchant_id" not in batch and "recognition" not in batch and not patrol.recognizer.calls
    assert [issue["reason"] for issue in state["issues"]
            if issue["subject_id"] == accepted["batch_id"]] == ["group_posting_violation"]


@pytest.mark.parametrize("status,promotion,approved,recognized,verdict,reasons,enters", [
    ("verified_product_link", False, True, True, "allowed", "publication", True),
    ("verified_product_link", False, False, True, "allowed", "publication", False),
    ("verified_product_link", False, True, False, "allowed", "publication", False),
    ("unknown", False, True, True, "review", "publication_link_unverified", False),
    ("no_product_link", False, True, True, "violation", "publication_link_missing", False),
    ("verified_product_link", True, True, True, "violation", "publication_unrelated_promotion", False),
])
def test_product_tray_requires_both_passed_patrol_and_trusted_seller_intent(patrol, status, promotion, approved,
                                                                         recognized, verdict, reasons, enters):
    patrol.confirm(STAFF)
    if approved:
        patrol.backend.approved.add(SELLER)
    event = patrol.offer(status=status, recognized=recognized, promotion=promotion)
    assert patrol.trade.ingest(event)["accepted"] is True
    patrol.run()

    row = patrol.records()[event["event_id"]]
    assert (row["state"], row["reason"]) == (verdict, reasons)
    posts = patrol.trade.state()["group_product_posts"]
    assert [(post["event_id"], post["merchant_id"], post["short_link"]) for post in posts] == (
        [(event["event_id"], "business-" + SELLER, LINK)] if enters else [])
    assert len(patrol.channel.calls) == (1 if verdict == "violation" else 0)
    assert not patrol.messenger.sends and not patrol.backend.executions


def test_counts_use_beijing_message_day_and_count_resends_even_when_reminders_fail(patrol):
    patrol.clock.now = datetime(2026, 11, 13, 15, 50, tzinfo=timezone.utc).timestamp()
    patrol.confirm(STAFF)
    patrol.channel.respond = lambda action: {"action": action, "status": "failed", "receipt_id": "offline-denied"}
    first, resend, uncertain = patrol.event(), patrol.event(), patrol.event("也许过两天看看")
    for event in (first, resend, uncertain):
        patrol.trade.ingest(event)
    assert patrol.trade.ingest(first)["duplicate"] is True
    patrol.run()
    patrol.clock.advance(60 * 15)
    for event in (patrol.event(), patrol.event(sender=BUYER)):
        patrol.trade.ingest(event)
    patrol.run()

    state = patrol.trade.state()
    counts = state["posting_compliance"]["violation_counts"]
    assert {(row["group_id"], row["sender_id"], row["date"]): row["count"] for row in counts} == {
        (GROUP, SELLER, "2026-11-13"): 2, (GROUP, SELLER, "2026-11-14"): 1, (GROUP, BUYER, "2026-11-14"): 1,
    }
    assert patrol.records()[uncertain["event_id"]]["state"] == "review"
    actions = [action for action in state["actions"] if action["kind"] == "posting_reminder"]
    assert len(actions) == len(patrol.channel.calls) == 4
    assert all((action["state"], action["outcome"]["receiver_visible"]) == ("failed", False) for action in actions)

    record = patrol.records()[first["event_id"]]
    issue = patrol.store.get("issue", record["issue_id"])
    batch = patrol.store.get("batch", record["batch_id"])
    resolved = patrol.trade.decide("issue", issue["id"], {"decision": "mark_false_positive", "reason": "人工核对原帖",
        "expected_version": issue["_version"], "subject_expected_version": batch["_version"]}, "operator-admin")
    assert resolved["state"] == "resolved"
    counts = patrol.trade.state()["posting_compliance"]["violation_counts"]
    assert {(row["group_id"], row["sender_id"], row["date"]): row["count"] for row in counts} == {
        (GROUP, SELLER, "2026-11-13"): 1, (GROUP, SELLER, "2026-11-14"): 1, (GROUP, BUYER, "2026-11-14"): 1,
    }
    assert patrol.records()[first["event_id"]]["resolution"] == "mark_false_positive"
    assert not patrol.backend.executions


def test_existing_employee_and_unreviewed_new_member_do_not_trigger_reminders(patrol):
    patrol.confirm(STAFF)
    patrol.backend.approved.add(STAFF)
    purchase_text = "求购 iPhone 14 256G"
    purchase = patrol.event(purchase_text, sender=STAFF)
    patrol.recognizer.plans[purchase_text] = [{"intent": "buy", "filters": {"model": "iPhone 14"}, "quantity": 1}]
    patrol.members[NEWCOMER] = "new-arrival"
    employee, newcomer = patrol.event(sender=STAFF), patrol.event(sender=NEWCOMER)
    patrol.trade.ingest(employee)
    patrol.trade.ingest(newcomer)
    patrol.trade.ingest(purchase)
    patrol.run()
    rows = patrol.records()
    assert set(rows) == {newcomer["event_id"]}
    assert (rows[newcomer["event_id"]]["state"], rows[newcomer["event_id"]]["reason"]) == ("review", "patrol_identity_unverified")
    demand, = patrol.trade.state()["demands"]
    assert demand["merchant_id"] == "business-" + STAFF
    assert not patrol.channel.calls and not patrol.trade.state()["posting_compliance"]["violation_counts"]


def test_staff_update_invalidates_pinned_intake_and_already_queued_reminder(patrol):
    version = patrol.confirm(STAFF)
    already_checked, waiting = patrol.event(), patrol.event()
    patrol.trade.ingest(already_checked)
    patrol.trade.ingest(waiting)
    record = patrol.trade.posting.check_for_intake(already_checked)
    assert (record["state"], record["roster_version"]) == ("violation", version)
    assert patrol.store.action(record["action_key"])["state"] == "queued"
    assert patrol.confirm(STAFF, SELLER) == version + 1
    fresh_staff = patrol.event()
    patrol.trade.ingest(fresh_staff)
    patrol.run()

    rows = patrol.records()
    assert rows[waiting["event_id"]]["state"] == "review"
    assert rows[waiting["event_id"]]["roster_version"] == version
    assert fresh_staff["event_id"] not in rows
    action = patrol.store.action(record["action_key"])
    assert (action["state"], action["attempts"]) == ("cancelled", 0)
    assert not patrol.channel.calls and not patrol.messenger.sends


def test_unavailable_native_mention_does_not_fall_back_to_text_or_clarification(patrol):
    patrol.confirm(STAFF)
    patrol.backend.approved.add(SELLER)
    patrol.channel.capabilities = lambda route: {"route": dict(ROUTE), "operations": ["native_quote"]}
    patrol.recognizer.plans[LINKLESS] = [{"intent": "clarify", "text": "请补充具体机型"}]
    event = patrol.event()
    patrol.trade.ingest(event)
    patrol.run()

    row = patrol.records()[event["event_id"]]
    action = patrol.store.action(row["action_key"])
    assert row["reason"] == "publication_link_missing"
    assert (action["state"], action["outcome"]["reason"]) == ("blocked", "native_capability_unverified")
    assert action["outcome"]["definitely_not_sent"] is True
    assert not patrol.channel.calls and not patrol.messenger.sends
    assert not [item for item in patrol.trade.state()["actions"] if item["kind"] == "message"]


def test_purchase_and_verified_quoted_claim_are_not_patrol_violations(patrol):
    patrol.confirm(STAFF)
    patrol.backend.approved.update((BUYER, SELLER))
    patrol.backend.permissions["business-" + BUYER] = {GROUP}
    purchase_text = "求购 iPhone 15 Pro 256G"
    patrol.recognizer.plans[purchase_text] = [{"intent": "buy", "filters": {"model": "iPhone 15 Pro"}, "quantity": 1}]
    original = patrol.offer(status="verified_product_link")
    purchase = patrol.event(purchase_text, sender=BUYER)
    for event in (original, purchase):
        patrol.trade.ingest(event)
    patrol.run()
    claim = patrol.event("1", sender=BUYER, quote={"quote_status": "linked", "reply_text": "1",
        "quoted_message_id": original["message_id"]})
    unverified = patrol.event("1", sender=BUYER, quote={"quote_status": "unavailable"})
    for event in (claim, unverified):
        patrol.trade.ingest(event)
    patrol.run()

    rows = patrol.records()
    assert (rows[purchase["event_id"]]["state"], rows[purchase["event_id"]]["reason"]) == ("allowed", "purchase")
    claimed = rows[claim["event_id"]]
    assert (claimed["state"], claimed["reason"], claimed["quoted_event_id"]) == (
        "allowed", "quoted_publication", original["event_id"])
    assert (rows[unverified["event_id"]]["state"], rows[unverified["event_id"]]["reason"]) == ("review", "quote_unavailable")
    demand, = patrol.trade.state()["demands"]
    assert demand["merchant_id"] == "business-" + BUYER
    assert not patrol.channel.calls and not patrol.messenger.sends and not patrol.backend.executions


def test_mixed_batch_only_sends_patrol_correction_and_keeps_the_independent_purchase(patrol):
    patrol.confirm(STAFF)
    patrol.backend.approved.add(SELLER)
    patrol.backend.permissions["business-" + SELLER] = {GROUP}
    purchase_text = "求购 iPhone 14 256G"
    publication, purchase = patrol.event(), patrol.event(purchase_text)
    patrol.recognizer.plans[LINKLESS] = [
        {"intent": "clarify", "text": "请补充具体机型", "source_message_ids": [publication["event_id"]]},
        {"intent": "customer_service"},
    ]
    patrol.recognizer.answer_result = {"auto_send": True, "final_action": "reply", "risk_level": "low", "reply": "已收到咨询"}
    patrol.recognizer.plans[purchase_text] = [{"intent": "buy", "filters": {"model": "iPhone 14", "capacity": "256G"},
        "quantity": 1, "source_message_ids": [purchase["event_id"]]}]
    accepted = patrol.trade.ingest(publication)
    assert accepted["batch_id"] == patrol.trade.ingest(purchase)["batch_id"]
    patrol.run()

    rows = patrol.records()
    assert rows[publication["event_id"]]["reason"] == "publication_link_missing"
    assert rows[purchase["event_id"]]["reason"] == "purchase"
    state = patrol.trade.state()
    demand, = state["demands"]
    assert (demand["merchant_id"], demand["filters"]["model"], demand["quantity"]) == ("business-" + SELLER, "iPhone 14", 1)
    native, = patrol.channel.calls
    assert native["quote"]["event_id"] == publication["event_id"] and native["mention_member_ids"] == [SELLER]
    assert not [action for action in state["actions"] if action["kind"] == "message"]
    assert not patrol.messenger.sends
    assert [[message["message_id"] for message in messages] for messages, _ in patrol.recognizer.calls] == [[purchase["event_id"]]]
    assert patrol.store.get("batch", accepted["batch_id"])["events"] == [publication, purchase]
    assert [issue["reason"] for issue in state["issues"]] == ["group_posting_violation"]
