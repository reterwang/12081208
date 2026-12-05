"""Offline acceptance cases for the trade engine and durable state."""
import copy
import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable, validate_filters
from middle_platform.store import TradeConflict, TradeStore


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 13, 2, tzinfo=timezone.utc).timestamp()

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Recognizer:
    def __init__(self):
        self.calls = []
        self.plans = {}
        self.answer_result = None

    def recognize(self, messages, context):
        self.calls.append((copy.deepcopy(messages), copy.deepcopy(context)))
        intents = []
        for message in messages:
            intents.extend(self.plans.get(message["text"], []))
        return {"intents": copy.deepcopy(intents)}

    def answer(self, messages, context):
        if self.answer_result is None:
            raise IntegrationUnavailable("cloud customer service is not configured")
        return copy.deepcopy(self.answer_result)


class Backend:
    def __init__(self):
        self.products = []
        self.queries = []
        self.executions = []
        self.permissions = {"buyer": {"g1", "g2"}, "other": {"g2"}, "seller": {"g1", "g2"}}
        self.permission_checked = True
        self.quantity_reliable = True
        self.private = "private:buyer"
        self.membership = None

    def resolve_member(self, wechat_id, group_id):
        if wechat_id == "unknown":
            return {"approved": False}
        return {"approved": True, "merchant_id": wechat_id,
                **({"membership_verified": True, "membership_state": self.membership} if self.membership else {})}

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        self.queries.append((viewer_id, dict(filters), seller_id, group_id))
        products = [copy.deepcopy(item) for item in self.products if item["group_id"] in self.permissions.get(viewer_id, set())
                    and (not seller_id or item["seller_id"] == seller_id) and (not group_id or item["group_id"] == group_id)]
        version = hashlib.sha256(json.dumps(self.products, sort_keys=True).encode("utf-8")).hexdigest()
        return {"permission_checked": self.permission_checked, "quantity_reliable": self.quantity_reliable, "products": products,
                "complete": True, "synthetic": True, "data_source": "synthetic", "source": "offline-business-inventory",
                "dataset_id": "business-test-inventory", "query_evidence": {
                    "query": {"viewer_id": viewer_id, "filters": validate_filters(filters), "seller_id": seller_id, "group_id": group_id},
                    "source": {"id": "offline-business-inventory", "domain": "synthetic", "dataset_id": "business-test-inventory",
                               "version": "sha256:" + version, "observed_at": None},
                    "coverage": {"complete": True, "basis": "full_enumeration"},
                }}

    def product_link(self, product_ids, viewer_id):
        return "https://example.invalid/goods/" + ",".join(product_ids)

    def result_link(self, result_id, filters, buyer_id):
        return "https://example.invalid/results/" + result_id

    def can_private_message(self, merchant_id):
        return self.private

    def authenticate_viewer(self, credential):
        if credential not in self.permissions:
            raise PermissionError("unauthenticated")
        return credential

    def execute(self, operation, payload, idempotency_key):
        self.executions.append((operation, copy.deepcopy(payload), idempotency_key))
        if operation == "mark_sold":
            for product in self.products:
                if product["id"] in payload["product_ids"]:
                    if payload["all_sold"]:
                        product["status"] = "sold"
                    else:
                        product["quantity"] -= payload["sale_quantity"]
                        if product["quantity"] == 0:
                            product["status"] = "sold"
                    product["version"] += 1
        return {"state": "confirmed"}

    def inspect(self, action):
        return {"state": "unknown"}


class Messenger:
    def __init__(self):
        self.sends = []
        self.outcome = {"state": "confirmed", "receiver_visible": False}
        self.inspection = {"state": "unknown"}

    def send(self, payload, idempotency_key):
        self.sends.append((copy.deepcopy(payload), idempotency_key))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        outcome = copy.deepcopy(self.outcome)
        if outcome.get("scope"):
            outcome["action_key"] = idempotency_key
        return outcome

    def inspect(self, action):
        return copy.deepcopy(self.inspection)


class VerifiedMembershipBackend(Backend):
    def __init__(self, scope, clock, route):
        super().__init__()
        self.scope, self.clock, self.route = scope, clock, route

    def resolve_member(self, wechat_id, group_id):
        member = super().resolve_member(wechat_id, group_id)
        if self.membership and member.get("approved") is True:
            member["membership_evidence"] = {
                "target": {"scope": self.scope, "account_id": self.route.get("account_id", ""),
                    "binding_id": self.route.get("binding_id", ""), "group_id": group_id,
                    "sender_id": wechat_id, "merchant_id": member["merchant_id"]},
                "state": self.membership, "current": True, "permission_checked": True, "sync_allowed": True,
                "source": {"id": "synthetic-member-compatibility", "domain": "synthetic", "dataset_id": self.scope,
                           "version": "fixture-membership-v1", "observed_at": self.clock()},
                "source_change": {"id": "fixture-verified-membership", "revision": 1}}
        return member

    def execute(self, operation, payload, idempotency_key):
        result = super().execute(operation, payload, idempotency_key)
        if operation != "sync_membership":
            return result
        evidence = payload["membership_evidence"]
        return {"state": "confirmed", "action_key": idempotency_key, "operation": operation,
            "target": evidence["target"], "source_change": evidence["source_change"], "source": evidence["source"],
            "membership_state": payload["membership_state"], "remove_group_display_only": True,
            "attempt": sum(execution[2] == idempotency_key for execution in self.executions),
            "receipt_id": "synthetic-member-confirmation", "permission_checked": True, "effect_verified": True}


def product(identifier="p1", *, model="iPhone 14", group="g1", stock=None, quantity=3, price=2000, seller="seller"):
    return {"id": identifier, "stock_id": stock or identifier, "model": model, "capacity": "256G", "condition": "95新",
            "color": "黑色", "group_id": group, "seller_id": seller, "quantity": quantity, "price": price,
            "status": "available", "version": 1}


class TradeBusinessTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.settings = Settings(scope="isolated", send_enabled=True)
        self.path = Path(self.directory.name) / "trade.sqlite3"
        self.store = TradeStore(self.path, self.settings.scope, clock=self.clock)
        self.backend = Backend()
        self.messenger = Messenger()
        self.recognizer = Recognizer()
        self.service = TradeService(self.store, self.backend, self.messenger, self.recognizer, self.settings, clock=self.clock)
        self.serial = 0

    def tearDown(self):
        self.directory.cleanup()

    def event(self, text="求购", *, sender="buyer", conversation="g1", group="g1", event_type="wechat.message", **changes):
        self.serial += 1
        return {"event_id": f"event-{self.serial}", "scope": "isolated", "type": event_type,
                "conversation_id": conversation, "group_id": group, "sender_id": sender,
                "occurred_at": self.clock(), "direction": "in", "content": {"text": text, "media": []}, **changes}

    def message(self, text, intent, **event_args):
        self.recognizer.plans[text] = intent if isinstance(intent, list) else [intent]
        event = self.event(text, **event_args)
        receipt = self.service.ingest(event)
        self.clock.advance(self.settings.batch_seconds)
        result = self.service.run({"events": []})
        return receipt, result

    def buy(self, *, model="iPhone 14", quantity=5, text="求购", **extra):
        self.message(text, {"intent": "buy", "filters": {"model": model}, "quantity": quantity, **extra})
        return self.store.list("demand")[-1]

    def catalog(self):
        self.service.ingest(self.event("变更", event_type="catalog.changed"))
        self.service.run({"events": []})

    def test_durable_event_replay_and_conflicting_identity(self):
        event = self.event()
        first = self.service.ingest(event)
        duplicate = self.service.ingest(event)
        self.assertEqual(first["batch_id"], duplicate["batch_id"])
        self.assertTrue(duplicate["duplicate"])
        with self.assertRaises(TradeConflict):
            self.service.ingest({**event, "content": {"text": "变造", "media": []}})
        self.assertEqual(1, len(self.store.list("batch")))

    def test_scope_and_outbound_messages_cannot_create_work(self):
        with self.assertRaises(PermissionError):
            self.service.ingest(self.event(scope="other"))
        result = self.service.ingest(self.event(direction="out"))
        self.assertEqual("outbound", result["ignored"])
        self.assertFalse(self.store.list("batch"))

    def test_quiet_window_groups_text_and_image_and_does_not_poll_model(self):
        self.recognizer.plans["求购"] = [{"intent": "buy", "filters": {"model": "iPhone 14"}}]
        first = self.service.ingest(self.event())
        self.clock.advance(20)
        image = self.event("", content={"text": "", "media": [{"message_id": "img1", "type": "image", "reference": "synthetic-media"}]})
        second = self.service.ingest(image)
        self.assertEqual(first["batch_id"], second["batch_id"])
        result = self.service.run({"events": [{"detail": json.dumps({"batch_id": first["batch_id"]})}]})
        self.assertEqual("nothing", result["outcome"])
        self.assertIn("+00:00", result["later"][0]["at"])
        self.assertFalse(self.recognizer.calls)
        self.clock.advance(30)
        self.service.run({})
        self.service.run({})
        self.assertEqual(1, len(self.recognizer.calls))
        self.assertEqual(2, len(self.recognizer.calls[0][0]))

    def test_bridge_submission_does_not_consume_business_work_lease(self):
        self.recognizer.plans["求购"] = [{"intent": "buy", "filters": {"model": "iPhone 14"}}]
        receipt = self.service.ingest(self.event())
        self.store.settle("batch:" + receipt["batch_id"], "confirmed", {"submitted_to_orchestrator": True})
        self.clock.advance(30)
        self.service.run({})
        self.assertEqual(1, len(self.store.list("demand")))

    def test_multiple_demands_cross_chat_revision_and_partial_completion(self):
        first = self.buy()
        second = self.buy(model="iPhone 15", text="另一项")
        self.message("补充", {"intent": "revise", "demand_id": first["id"], "filters": {"color": "黑色"}}, conversation="private:buyer", group="")
        changed = self.store.get("demand", first["id"])
        self.assertEqual(2, changed["condition_version"])
        self.assertEqual({"model": "iPhone 14", "color": "黑色"}, changed["filters"])
        self.message("已收两台", {"intent": "complete", "demand_id": first["id"], "completed_quantity": 2})
        changed = self.store.get("demand", first["id"])
        self.assertEqual(2, changed["completed_quantity"])
        self.assertEqual("active", changed["state"])
        self.assertEqual("active", self.store.get("demand", second["id"])["state"])
        self.message("收齐", {"intent": "complete", "demand_id": first["id"]})
        self.assertEqual("completed", self.store.get("demand", first["id"])["state"])

    def test_ambiguous_or_other_merchants_cancellation_leaves_demands_active(self):
        first = self.buy()
        self.buy(model="iPhone 15", text="另找")
        self.message("不需要了", {"intent": "cancel"})
        self.message("恶意取消", {"intent": "cancel", "demand_id": first["id"]}, sender="other")
        self.assertTrue(all(item["state"] == "active" for item in self.store.list("demand")))
        self.assertEqual(2, len([item for item in self.store.list("issue") if item["reason"].startswith("intent_")]))

    def test_ordinary_chat_and_unapproved_identity_do_not_send(self):
        self.message("早上好", {"intent": "chat"})
        self.message("买买买", {"intent": "buy", "filters": {"model": "iPhone 14"}}, sender="unknown")
        self.assertFalse(self.messenger.sends)
        self.assertFalse(self.store.list("demand"))
        self.assertTrue(self.store.list("issue"))

    def test_matching_strict_conditions_all_authorized_groups_and_stock_dedup(self):
        self.backend.products = [product(), product("mirror", group="g2", stock="p1"), product("p2", model="iPhone 15"),
                                 product("p3", group="forbidden"), product("p4", group="g2", price=9999)]
        self.message("精准找", {"intent": "buy", "filters": {"model": "iPhone 14", "price_max": 3000}})
        demand = self.store.list("demand")[0]
        result = self.service.results(demand["result_id"], "buyer")
        self.assertEqual(1, len(result["products"]))
        self.assertEqual(3, result["quantity"])
        text = self.messenger.sends[0][0]["text"]
        self.assertEqual(1, text.count("https://"))
        self.assertIn("3 台", text)
        self.assertTrue(all(query[3] == "" for query in self.backend.queries))

    def test_result_link_reauthenticates_forwarded_viewer_without_buyer_identity(self):
        self.backend.products = [product(), product("p2", group="g2")]
        demand = self.buy()
        result = self.service.results(demand["result_id"], "other")
        self.assertEqual(["p2"], [item["id"] for item in result["products"]])
        self.assertNotIn("buyer_id", result)
        self.assertNotIn("demand_id", result)
        self.backend.products[1]["status"] = "sold"
        self.assertFalse(self.service.results(demand["result_id"], "other")["products"])
        with self.assertRaises(PermissionError):
            self.service.results(demand["result_id"], "anonymous")

    def test_old_result_retains_conditions_and_requeries_live_inventory(self):
        self.backend.products = [product(), product("p2", model="iPhone 15")]
        demand = self.buy()
        old_id = demand["result_id"]
        self.message("改找15", {"intent": "revise", "demand_id": demand["id"], "filters": {"model": "iPhone 15"}})
        self.assertNotEqual(old_id, self.store.get("demand", demand["id"])["result_id"])
        self.assertEqual("iPhone 14", self.service.results(old_id, "buyer")["filters"]["model"])

    def test_unreliable_inventory_omits_numerical_claim(self):
        self.backend.products = [product()]
        self.backend.quantity_reliable = False
        self.buy()
        self.assertNotIn("3 台", self.messenger.sends[0][0]["text"])
        self.assertIn("有符合条件", self.messenger.sends[0][0]["text"])

    def test_missing_permission_proof_creates_visible_pending_item(self):
        self.backend.products = [product()]
        self.backend.permission_checked = False
        self.buy()
        self.assertFalse(self.messenger.sends)
        self.assertTrue(any(item["reason"] == "matching_unavailable" for item in self.store.list("issue")))

    def test_followup_aggregation_limits_pause_and_explicit_resume(self):
        self.backend.products = [product()]
        demand = self.buy()
        self.backend.products.append(product("p2"))
        self.catalog()
        self.assertEqual(1, len(self.messenger.sends))
        self.clock.advance(1799)
        self.service.run({})
        self.assertEqual(1, len(self.messenger.sends))
        self.clock.advance(1)
        self.service.run({})
        self.assertEqual(2, len(self.messenger.sends))
        self.assertEqual("private:buyer", self.messenger.sends[-1][0]["conversation_id"])
        self.backend.products[0]["price"] = 1900
        self.backend.products[0]["version"] += 1
        self.catalog()
        self.clock.advance(1800)
        self.service.run({})
        state = self.store.get("demand", demand["id"])
        self.assertEqual("paused", state["state"])
        self.assertEqual(2, sum(state["quota"].values()))
        self.backend.products.append(product("p3"))
        self.catalog()
        self.clock.advance(1800)
        self.service.run({})
        self.assertEqual(3, len(self.messenger.sends))
        self.message("还要继续找", {"intent": "buy", "demand_id": demand["id"], "filters": {"model": "iPhone 14"}})
        state = self.store.get("demand", demand["id"])
        self.assertEqual("active", state["state"])
        self.assertEqual(0, state["unanswered"])
        self.assertEqual(2, sum(state["quota"].values()))

    def test_multiple_demands_same_channel_merge_but_account_independently(self):
        self.buy()
        self.buy(model="iPhone 15", text="需求2")
        self.backend.products = [product(), product("p2", model="iPhone 15")]
        self.catalog()
        self.clock.advance(1800)
        self.service.run({})
        followups = [item for item in self.messenger.sends if item[0]["followup"]]
        self.assertEqual(1, len(followups))
        self.assertEqual(2, len(followups[0][0]["entries"]))
        self.assertEqual([1, 1], [sum(item["quota"].values()) for item in self.store.list("demand")])

    def test_outside_beijing_window_defers_followup(self):
        self.buy()
        self.clock.now = datetime(2026, 11, 13, 14, tzinfo=timezone.utc).timestamp()
        self.backend.products = [product()]
        self.catalog()
        self.clock.advance(1800)
        result = self.service.run({})
        self.assertEqual(1, len(self.messenger.sends))
        self.assertTrue(result.get("later"))

    def test_unknown_submission_never_resends_and_restart_preserves_state(self):
        self.messenger.outcome = TimeoutError("synthetic timeout")
        self.buy()
        restarted = TradeService(TradeStore(self.path, "isolated", clock=self.clock), self.backend, self.messenger,
                                 self.recognizer, self.settings, clock=self.clock)
        restarted.run({})
        self.assertEqual(1, len(self.messenger.sends))
        unknown = [item for item in self.store.actions() if item["kind"] == "message"][0]
        with self.assertRaises(TradeConflict):
            restarted.decide("action", unknown["action_key"], {"expected_version": unknown["_version"], "decision": "retry"}, "operator")
        self.messenger.inspection = {"state": "confirmed", "receiver_visible": False}
        restarted.run({})
        self.assertEqual("confirmed", self.store.action(unknown["action_key"])["state"])
        self.assertEqual(1, len(self.messenger.sends))

    def test_action_review_version_rejects_stale_decision_in_same_clock_tick(self):
        action = self.store.queue("one", "message", "subject", {})
        self.store.settle("one", "blocked", {"definitely_not_sent": True})
        with self.assertRaises(TradeConflict):
            self.service.decide("action", "one", {"expected_version": action["_version"], "decision": "retry"}, "operator")

    def test_manual_correction_preserves_old_versions_and_item_pause(self):
        demand = self.buy()
        other = self.buy(model="iPhone 15", text="第二项")
        demand = self.store.get("demand", demand["id"])
        paused = self.service.decide("demand", demand["id"], {"decision": "pause", "expected_version": demand["_version"]}, "operator")
        self.message("补充黑色", {"intent": "revise", "demand_id": demand["id"], "filters": {"color": "黑色"}})
        paused = self.store.get("demand", demand["id"])
        self.assertNotIn("color", paused["filters"])
        self.assertIn("collected_update", paused)
        self.assertFalse(self.store.get("demand", other["id"]).get("human_paused"))
        corrected = self.service.decide("demand", demand["id"], {"decision": "correct", "expected_version": paused["_version"],
            "filters": {"model": "iPhone 14", "color": "黑色"}, "reason": "核对本人补充原文"}, "operator")
        self.assertEqual(2, corrected["condition_version"])
        with self.assertRaises(TradeConflict):
            self.service.decide("demand", demand["id"], {"decision": "resume", "expected_version": paused["_version"]}, "operator")

    def test_seller_waits_for_listing_and_price_correction_then_links(self):
        self.message("发货iPhone14", {"intent": "sell", "filters": {"model": "iPhone 14"}, "quoted_price": 1800}, sender="seller")
        publication = self.store.list("publication")[0]
        self.assertEqual("waiting_listing", publication["state"])
        self.backend.products = [product()]
        self.clock.advance(60)
        self.service.run({})
        self.assertEqual("price_conflict", self.store.get("publication", publication["id"])["state"])
        self.backend.products[0]["price"] = 1800
        self.clock.advance(60)
        self.service.run({})
        publication = self.store.get("publication", publication["id"])
        self.assertEqual("linked", publication["state"])
        self.assertEqual(["p1"], publication["product_ids"])
        self.assertFalse(self.backend.executions)

    def test_seller_partial_sale_is_sourced_and_cannot_touch_others(self):
        from tests.test_workbench_connectivity_sold_reconciliation import SoldBackend

        self.backend = SoldBackend(self.clock, scope=self.settings.scope)
        self.backend.execute_state = "confirmed"
        self.service = TradeService(self.store, self.backend, self.messenger, self.recognizer, self.settings, clock=self.clock)
        self.backend.products = [product()]
        self.message("上新", {"intent": "sell", "filters": {"model": "iPhone 14"}}, sender="seller")
        self.message("出了一台", {"intent": "sold", "product_ids": ["p1"], "sale_quantity": 1}, sender="seller")
        self.assertEqual(2, self.backend.products[0]["quantity"])
        self.assertEqual("partially_sold", self.store.list("publication")[0]["state"])
        self.message("冒领售出", {"intent": "sold", "product_ids": ["p1"], "all_sold": True}, sender="other")
        self.assertEqual(1, len(self.backend.executions))
        evidence = [item for item in self.store.evidence() if item["name"] == "seller_report_sale"]
        self.assertEqual("seller_report", evidence[0]["source"])
        self.assertFalse(evidence[0]["data"]["platform_order"])

    def test_membership_requires_verified_platform_state_and_never_marks_sold(self):
        self.backend = VerifiedMembershipBackend(self.settings.scope, self.clock, {})
        self.service.backend = self.backend
        self.service.ingest(self.event("退群", sender="seller", event_type="membership.changed"))
        self.service.run({})
        self.assertFalse(self.backend.executions)
        self.backend.membership = "left"
        self.service.ingest(self.event("退群", sender="seller", event_type="membership.changed"))
        self.service.run({})
        operation, payload, _ = self.backend.executions[0]
        self.assertEqual("sync_membership", operation)
        self.assertTrue(payload["remove_group_display_only"])
        self.assertEqual("g1", payload["group_id"])

    def test_store_scope_optimistic_concurrency_and_expired_key_isolation(self):
        original = self.store.put("demand", "test", {"state": "active"})
        self.store.put("demand", "test", {"state": "paused"}, expected_version=original["_version"])
        with self.assertRaises(TradeConflict):
            self.store.put("demand", "test", {}, expected_version=original["_version"])
        alternate = TradeStore(self.path, "another-scope", clock=self.clock)
        self.assertIsNone(alternate.get("demand", "test"))
        for identifier in ("a", "b"):
            self.store.queue(identifier, "message", "subject", {})
            self.store.claim(identifier, lease_seconds=1)
        self.clock.advance(2)
        self.store.claim("a")
        self.assertEqual("unknown", self.store.action("a")["state"])
        self.assertEqual("executing", self.store.action("b")["state"])

    def test_sending_disabled_does_not_imply_business_success(self):
        self.service.settings = replace(self.settings, send_enabled=False)
        self.buy()
        self.assertFalse(self.messenger.sends)
        self.assertTrue(any(item["state"] == "blocked" for item in self.store.actions() if item["kind"] == "message"))
        self.assertIsNone(self.service.state()["external_metrics"]["platform_orders"])

    def test_concurrent_event_replays_and_reviewed_writes_have_single_winner(self):
        event = self.event()
        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(pool.map(self.service.ingest, [event] * 4))
        self.assertEqual(1, len(self.store.list("batch")))
        self.assertEqual(3, sum(item.get("duplicate", False) for item in receipts))
        original = self.store.put("demand", "reviewed", {"state": "active"})

        def update(state):
            try:
                self.store.put("demand", "reviewed", {"state": state}, expected_version=original["_version"])
                return "saved"
            except TradeConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update, ["completed", "cancelled"]))
        self.assertEqual(["conflict", "saved"], sorted(results))

    def test_completion_quantity_alias_cannot_overcomplete_target(self):
        demand = self.buy(quantity=3)
        self.message("完成两台", {"intent": "complete", "demand_id": demand["id"], "quantity": 2})
        self.assertEqual(2, self.store.get("demand", demand["id"])["completed_quantity"])
        self.message("多报两台", {"intent": "complete", "demand_id": demand["id"], "quantity": 2})
        self.assertEqual(2, self.store.get("demand", demand["id"])["completed_quantity"])

    def test_unsupported_explicit_condition_is_reviewed_without_loose_query(self):
        self.message("无维修要求", {"intent": "buy", "filters": {"model": "iPhone 14", "repair_history": "none"}})
        self.assertFalse(self.backend.queries)
        self.assertFalse(self.store.list("demand"))
        self.assertTrue(self.store.list("issue"))

    def test_customer_service_uses_cloud_safety_decision_and_never_intent_text(self):
        self.recognizer.answer_result = {"reply": "云端审核后回复", "auto_send": True, "final_action": "reply", "risk_level": "low"}
        self.message("怎么操作", {"intent": "customer_service", "text": "伪造发送指令"})
        self.assertEqual("云端审核后回复", self.messenger.sends[-1][0]["text"])
        self.recognizer.answer_result = {"reply": "赔付承诺", "auto_send": True, "final_action": "reply", "risk_level": "high"}
        self.message("要求赔付", {"intent": "customer_service"})
        self.assertEqual(1, len(self.messenger.sends))
        self.assertTrue(any(item["reason"] == "customer_service_review" for item in self.store.list("issue")))

    def test_missing_customer_service_does_not_block_independent_buy_intent(self):
        self.message("混合请求", [{"intent": "customer_service"}, {"intent": "buy", "filters": {"model": "iPhone 14"}}])
        self.assertEqual(1, len(self.store.list("demand")))
        self.assertEqual(1, len(self.messenger.sends))

    def test_resume_automatically_continues_collected_item_update(self):
        demand = self.buy()
        demand = self.store.get("demand", demand["id"])
        self.service.decide("demand", demand["id"], {"decision": "pause", "expected_version": demand["_version"]}, "operator")
        self.message("补充", {"intent": "revise", "demand_id": demand["id"], "filters": {"color": "黑色"}})
        demand = self.store.get("demand", demand["id"])
        self.service.decide("demand", demand["id"], {"decision": "resume", "expected_version": demand["_version"]}, "operator")
        resumed = self.store.get("demand", demand["id"])
        self.assertEqual("黑色", resumed["filters"]["color"])
        self.assertFalse(resumed.get("human_paused"))

    def test_unverified_external_write_failure_does_not_become_safe_retry(self):
        self.messenger.outcome = IntegrationUnavailable("request failed after submission")
        self.buy()
        action = [item for item in self.store.actions() if item["kind"] == "message"][0]
        self.assertEqual("unknown", action["state"])
        with self.assertRaises(TradeConflict):
            self.service.decide("action", action["action_key"], {"decision": "retry", "expected_version": action["_version"]}, "operator")

    def test_reentered_or_materially_changed_stock_can_trigger_again(self):
        self.backend.products = [product()]
        demand = self.buy()
        self.backend.products[0]["price"] -= 100
        self.catalog()
        self.clock.advance(1800)
        self.service.run({})
        self.assertEqual(1, len([item for item in self.messenger.sends if item[0]["followup"]]))
        self.backend.products[0]["status"] = "sold"
        self.catalog()
        self.backend.products[0]["status"] = "available"
        self.catalog()
        self.clock.advance(1800)
        self.service.run({})
        self.assertEqual(2, len([item for item in self.messenger.sends if item[0]["followup"]]))
        self.assertEqual("paused", self.store.get("demand", demand["id"])["state"])

    def test_blocked_followup_releases_reservation_once_without_fake_usage(self):
        self.buy()
        self.service.settings = replace(self.settings, send_enabled=False)
        self.backend.products = [product()]
        self.catalog()
        self.clock.advance(1800)
        self.service.run({})
        self.service.run({})
        demand = self.store.list("demand")[0]
        self.assertEqual(0, sum(demand["quota"].values()))
        self.assertEqual(0, demand["unanswered"])
        self.assertEqual("", demand["pending_notification"])

    def test_automatic_inspection_releases_followup_allowance_only_after_nonexecution(self):
        self.buy()
        for proof_field, sent_state in (("definitely_not_sent", "unknown"), ("definitely_not_executed", "submitted")):
            with self.subTest(proof_field=proof_field):
                self.messenger.outcome = {"state": sent_state}
                self.messenger.inspection = {"state": "unknown"}
                self.backend.products = [product(proof_field)]
                self.catalog()
                self.clock.advance(self.settings.aggregate_seconds)
                self.service.run({})
                action = next(item for item in self.store.actions((sent_state,)) if item["payload"].get("followup"))
                held = self.store.list("demand")[0]
                self.assertEqual(1, sum(held["quota"].values()))
                self.assertEqual(1, held["unanswered"])
                self.assertEqual(action["action_key"], held["pending_notification"])
                sends = len(self.messenger.sends)
                for uncertain_state in ("unknown", "submitted"):
                    self.messenger.inspection = {"state": uncertain_state, proof_field: True}
                    self.service.run({})
                    self.assertEqual(sent_state, self.store.action(action["action_key"])["state"])
                    current = self.store.list("demand")[0]
                    self.assertEqual(held["quota"], current["quota"])
                    self.assertEqual(held["unanswered"], current["unanswered"])
                    self.assertEqual(held["pending_notification"], current["pending_notification"])

                self.messenger.inspection = {"state": "blocked", proof_field: True}
                self.service.run({})
                self.assertEqual("blocked", self.store.action(action["action_key"])["state"])
                released = self.store.list("demand")[0]
                self.assertEqual(0, sum(released["quota"].values()))
                self.assertEqual(0, released["unanswered"])
                self.assertEqual("", released["pending_notification"])
                self.service.run({})
                self.assertEqual(released["quota"], self.store.list("demand")[0]["quota"])
                self.assertEqual(0, self.store.list("demand")[0]["unanswered"])
                self.assertEqual(sends, len(self.messenger.sends))

    def test_old_waiting_evidence_cannot_overwrite_manual_correction(self):
        demand = self.buy()
        self.recognizer.plans["旧补充"] = [{"intent": "revise", "demand_id": demand["id"], "filters": {"color": "白色"}}]
        self.service.ingest(self.event("旧补充"))
        demand = self.store.get("demand", demand["id"])
        self.service.decide("demand", demand["id"], {"decision": "correct", "expected_version": demand["_version"],
            "filters": {"model": "iPhone 14", "color": "黑色"}, "reason": "人工确认黑色"}, "operator")
        self.clock.advance(30)
        self.service.run({})
        self.assertEqual("黑色", self.store.get("demand", demand["id"])["filters"]["color"])
        self.assertTrue(any(item["reason"] == "stale_before_manual_correction" for item in self.store.list("issue")))

    def test_manual_decision_is_returned_when_followup_dependency_is_unavailable(self):
        demand = self.buy()
        self.backend.permission_checked = False
        demand = self.store.get("demand", demand["id"])
        result = self.service.decide("demand", demand["id"], {"decision": "correct", "expected_version": demand["_version"],
            "filters": {"model": "iPhone 15"}, "reason": "核对原文机型"}, "operator")
        self.assertEqual("iPhone 15", result["filters"]["model"])
        persisted = self.store.get("demand", demand["id"])
        self.assertEqual("iPhone 15", persisted["filters"]["model"])
        self.assertTrue(persisted["human_paused"])
        detail = self.service.detail("demand", demand["id"])
        self.assertEqual("unavailable", detail["match_check"]["status"])
        self.assertEqual(2, detail["match_check"]["condition_version"])
        self.assertNotIn("products", detail["match_check"])
        self.assertIsNone(detail["match_count"])
        self.assertTrue(any(item["name"] == "human_decision" for item in self.store.evidence()))

    def test_inventory_check_is_recorded_even_when_result_link_is_unavailable(self):
        self.backend.products = [product()]

        def unavailable_link(*args):
            raise IntegrationUnavailable("no buyer entry")

        self.backend.result_link = unavailable_link
        demand = self.buy()
        detail = self.service.detail("demand", demand["id"])
        check = detail["match_check"]
        self.assertEqual(("checked", True, "simulation", 1, 3),
                         (check["status"], check["permission_checked"], check["data_source"], check["count"], check["quantity"]))
        self.assertEqual(["p1"], [item["id"] for item in check["products"]])
        self.assertFalse(detail["result_id"])
        self.assertFalse(self.store.list("result"))
        self.assertFalse(self.messenger.sends)
        self.assertTrue(any(item["reason"] == "result_link_unavailable" for item in self.store.list("issue")))
        self.store.put("demand", demand["id"], {**demand, "condition_version": 2})
        self.assertNotIn("match_check", self.service.detail("demand", demand["id"]))

    def test_maintenance_only_requeues_raw_batches_without_model_calls(self):
        receipt = self.service.ingest(self.event())
        self.clock.advance(30)
        self.service.run({"_rule": "trade-maintenance"})
        self.assertFalse(self.recognizer.calls)
        self.assertEqual(1, len([item for item in self.store.actions() if item["kind"] == "orchestrator"]))
        self.store.settle("batch:" + receipt["batch_id"], "confirmed", {})
        self.service.run({"_rule": "trade-maintenance"})
        self.service.run({"_rule": "trade-maintenance"})
        self.assertEqual(2, len([item for item in self.store.actions() if item["kind"] == "orchestrator"]))
        self.assertFalse(self.recognizer.calls)
        self.service.run({"_rule": "trade-events"})
        self.assertEqual(1, len(self.recognizer.calls))

    def test_clarification_is_sent_to_original_chat_and_unsafe_question_is_reviewed(self):
        self.message("刚才那批", {"intent": "clarify", "text": "请确认具体是哪一批商品？"})
        self.assertEqual("g1", self.messenger.sends[-1][0]["conversation_id"])
        self.assertEqual(1, len(self.store.list("clarification")))
        self.message("绑定问题", {"intent": "clarify", "text": "请提供身份证绑定证明归属？"})
        self.assertEqual(1, len(self.messenger.sends))
        self.assertTrue(self.store.list("issue"))

    def test_old_result_displays_condition_change_and_latest_link(self):
        demand = self.buy()
        old_id = demand["result_id"]
        self.message("改15", {"intent": "revise", "demand_id": demand["id"], "filters": {"model": "iPhone 15"}})
        old = self.service.results(old_id, "buyer")
        self.assertTrue(old["changed"])
        self.assertEqual(2, old["latest_condition_version"])
        self.assertTrue(old["latest_link"].startswith("https://"))

    def test_multiple_publications_in_same_batch_send_one_combined_link(self):
        self.backend.products = [product(), product("p2", model="iPhone 15")]
        self.message("两批上新", [{"intent": "sell", "filters": {"model": "iPhone 14"}},
                                     {"intent": "sell", "filters": {"model": "iPhone 15"}}], sender="seller")
        self.assertEqual(2, len(self.store.list("publication")))
        self.assertEqual(1, len(self.messenger.sends))
        self.assertEqual(1, self.messenger.sends[0][0]["text"].count("https://"))
        self.assertIn("p1,p2", self.messenger.sends[0][0]["text"])

    def test_split_and_merge_preserve_remaining_quantity_and_quota(self):
        demand = self.buy(quantity=5)
        self.message("已收两台", {"intent": "complete", "demand_id": demand["id"], "quantity": 2})
        demand = self.store.get("demand", demand["id"])
        demand = self.store.put("demand", demand["id"], {**demand, "quota": {"2026-11-13": 1}, "unanswered": 1})
        parent = self.service.decide("demand", demand["id"], {"decision": "split", "expected_version": demand["_version"], "reason": "按颜色分别跟进",
            "parts": [{"filters": {"color": "黑色"}, "quantity": 1}, {"filters": {"color": "白色"}, "quantity": 2}]}, "operator")
        self.assertEqual("split", parent["state"])
        children = [self.store.get("demand", identifier) for identifier in parent["split_children"]]
        self.assertEqual(3, sum(child["quantity"] for child in children))
        self.assertTrue(all(child["quota"]["2026-11-13"] == 1 for child in children))
        self.service.run({"_rule": "trade-maintenance"})
        children = [self.store.get("demand", identifier) for identifier in parent["split_children"]]
        merged = self.service.decide("demand", children[0]["id"], {"decision": "merge", "expected_version": children[0]["_version"],
            "demand_ids": [children[1]["id"]], "expected_versions": {children[1]["id"]: children[1]["_version"]},
            "filters": {"model": "iPhone 14"}, "quantity": 3, "reason": "业务确认颜色不限，合并跟进"}, "operator")
        self.assertEqual("active", merged["state"])
        self.assertEqual(3, merged["quantity"])
        self.assertEqual(1, merged["quota"]["2026-11-13"])
        self.assertTrue(all(self.store.get("demand", child["id"])["state"] == "merged" for child in children))

    def test_unknown_quantity_split_cannot_invent_count_and_structural_reason_required(self):
        demand = self.buy(quantity=None)
        demand = self.store.get("demand", demand["id"])
        with self.assertRaises(ValueError):
            self.service.decide("demand", demand["id"], {"decision": "split", "expected_version": demand["_version"],
                "parts": [{"quantity": 1}, {"quantity": 2}], "reason": "不能猜数量"}, "operator")
        with self.assertRaises(ValueError):
            self.service.decide("demand", demand["id"], {"decision": "split", "expected_version": demand["_version"],
                "parts": [{"filters": {"color": "黑色"}}, {"filters": {"color": "白色"}}]}, "operator")

    def test_issue_resume_checks_both_versions_and_continues_subject(self):
        self.backend.permission_checked = False
        demand = self.buy()
        issue = next(item for item in self.store.list("issue") if item["kind"] == "demand")
        self.backend.permission_checked = True
        with self.assertRaises(TradeConflict):
            self.service.decide("issue", issue["id"], {"decision": "resume", "expected_version": issue["_version"]}, "operator")
        subject = self.store.get("demand", demand["id"])
        self.service.decide("issue", issue["id"], {"decision": "resume", "expected_version": issue["_version"],
            "subject_expected_version": subject["_version"]}, "operator")
        self.assertEqual("resolved", self.store.get("issue", issue["id"])["state"])
        self.assertFalse(self.store.get("demand", demand["id"])["human_paused"])

    def test_publication_reassociation_refuses_unknown_side_effect_and_uses_new_link_version(self):
        self.backend.products = [product(), product("p2")]
        self.message("指定发布", {"intent": "sell", "filters": {"model": "iPhone 14"}, "product_ids": ["p1"]}, sender="seller")
        publication = self.store.list("publication")[0]
        changed = self.service.decide("publication", publication["id"], {"decision": "associate", "expected_version": publication["_version"],
            "product_ids": ["p2"], "reason": "业务确认第二件"}, "operator")
        self.service.run({})
        self.assertEqual(["p2"], self.store.get("publication", publication["id"])["product_ids"])
        self.assertEqual(2, len(self.messenger.sends))
        self.messenger.outcome = {"state": "unknown"}
        changed = self.store.get("publication", changed["id"])
        self.service.decide("publication", changed["id"], {"decision": "associate", "expected_version": changed["_version"],
            "product_ids": ["p1"], "reason": "调整关联"}, "operator")
        self.service.run({})
        changed = self.store.get("publication", changed["id"])
        with self.assertRaises(TradeConflict):
            self.service.decide("publication", changed["id"], {"decision": "associate", "expected_version": changed["_version"],
                "product_ids": ["p2"], "reason": "结果未知禁止另发"}, "operator")

    def test_pending_cancel_batch_blocks_queued_old_reply_until_understood(self):
        self.service.settings = replace(self.settings, send_enabled=False)
        demand = self.buy()
        action = next(item for item in self.store.actions() if item["kind"] == "message")
        self.recognizer.plans["取消刚才"] = [{"intent": "cancel", "demand_id": demand["id"]}]
        self.service.ingest(self.event("取消刚才", conversation="private:buyer", group=""))
        self.service.settings = self.settings
        self.service.decide("action", action["action_key"], {"decision": "retry", "expected_version": action["_version"]}, "operator")
        self.service.run({"_rule": "trade-maintenance"})
        self.assertFalse(self.messenger.sends)
        self.clock.advance(30)
        self.service.run({"_rule": "trade-events"})
        self.assertFalse(self.messenger.sends)
        self.assertEqual("cancelled", self.store.action(action["action_key"])["state"])

    def test_unknown_first_reply_prevents_duplicate_automatic_followup(self):
        self.backend.products = [product()]
        self.messenger.outcome = {"state": "unknown"}
        self.buy()
        self.backend.products.append(product("p2"))
        self.catalog()
        self.clock.advance(1800)
        self.service.run({})
        self.assertEqual(1, len(self.messenger.sends))
        self.assertEqual(0, sum(self.store.list("demand")[0]["quota"].values()))

    def test_reviewed_batch_association_cancels_old_queued_reply_and_preserves_proposal(self):
        self.service.settings = replace(self.settings, send_enabled=False)
        self.message("有歧义", {"intent": "clarify", "text": "请确认是哪批商品？"})
        batch = self.store.list("batch")[0]
        self.service.decide("batch", batch["id"], {"decision": "associate", "expected_version": batch["_version"],
            "recognition": {"intents": [{"intent": "buy", "filters": {"model": "iPhone 14"}}]}, "reason": "业务确认是求购"}, "operator")
        self.service.settings = self.settings
        self.service.run({"_rule": "trade-events"})
        updated = self.store.get("batch", batch["id"])
        self.assertEqual("clarify", updated["original_recognition"]["intents"][0]["intent"])
        self.assertEqual(1, len(self.store.list("demand")))
        self.assertEqual(1, len(self.messenger.sends))
        self.assertNotIn("请确认", self.messenger.sends[0][0]["text"])

    def test_matching_local_echo_advances_technical_send_without_recipient_delivery_claim(self):
        demand = self.buy()
        self.backend.products = [product()]
        self.catalog()
        self.messenger.outcome = {"scope": "isolated", "state": "submitted", "proof_level": "submission", "message_id": "personal:account:123",
            "account_id": "account", "binding_id": "binding", "conversation_id": "private:buyer", "receiver_visible": False, "recipient_read": False}
        self.clock.advance(1800)
        self.service.run({})
        action = next(item for item in self.store.actions() if item["kind"] == "message" and item["payload"]["followup"])
        self.messenger.inspection = {**self.messenger.outcome, "action_key": action["action_key"], "proof_level": "local_echo_confirmed", "local_echo_confirmed": True,
            "evidence": {"source": "local_outbound_echo", "message_id": "personal:account:123", "conversation_id": "private:buyer"}}
        self.service.run({})
        result = self.store.action(action["action_key"])
        current = self.store.get("demand", demand["id"])
        self.assertEqual("submitted", result["state"])
        self.assertFalse(result["outcome"]["receiver_visible"])
        self.assertFalse(result["outcome"]["recipient_read"])
        self.assertEqual("", current["pending_notification"])
        self.assertEqual(1, len(current["notified_tokens"]))
        self.assertFalse(self.service._has_unresolved_message(demand["id"]))

    def test_wrong_account_local_echo_cannot_advance_technical_send(self):
        self.messenger.outcome = {"scope": "isolated", "action_key": "placeholder", "state": "submitted", "message_id": "personal:account:1",
            "account_id": "account", "binding_id": "binding", "conversation_id": "g1", "proof_level": "submission"}
        demand = self.buy()
        action = next(item for item in self.store.actions() if item["kind"] == "message")
        self.messenger.inspection = {**self.messenger.outcome, "action_key": action["action_key"], "account_id": "attacker", "proof_level": "local_echo_confirmed",
            "local_echo_confirmed": True, "evidence": {"source": "local_outbound_echo", "message_id": "personal:account:1", "conversation_id": "g1"}}
        self.service.run({})
        self.assertEqual("submission", self.store.action(action["action_key"])["outcome"]["proof_level"])
        self.assertTrue(self.service._has_unresolved_message(demand["id"]))

    def test_manual_outbound_holds_only_preexisting_same_conversation_batch(self):
        self.recognizer.plans["旧求购"] = [{"intent": "buy", "filters": {"model": "iPhone 14"}}]
        receipt = self.service.ingest(self.event("旧求购"))
        other = self.service.ingest(self.event("普通聊天", sender="other", conversation="g2", group="g2"))
        self.service.ingest(self.event("人工已处理", direction="out", sender="account", message_id="999", account_id="account", binding_id="binding"))
        self.clock.advance(30)
        self.service.run({})
        held = self.store.get("batch", receipt["batch_id"])
        self.assertTrue(held["human_paused"])
        self.assertNotEqual("processed", held["state"])
        self.assertEqual("processed", self.store.get("batch", other["batch_id"])["state"])
        self.assertFalse(self.store.list("demand"))
        self.assertTrue(any(item["reason"] == "operator_outbound_review" for item in self.store.list("issue")))

    def test_machine_outbound_race_is_deferred_until_exact_submission_coordinates_exist(self):
        self.service.settings = replace(self.settings, send_enabled=False)
        demand = self.buy()
        action = next(item for item in self.store.actions() if item["kind"] == "message")
        self.store.settle(action["action_key"], "queued", {})
        claimed = self.store.claim(action["action_key"])
        observed = self.event("机器原文", direction="out", sender="account", message_id="123", account_id="account", binding_id="binding")
        self.service.ingest(observed)
        self.service._reconcile_outbounds()
        self.assertEqual("pending", self.store.get("outbound_observation", observed["event_id"])["state"])
        submission = {"scope": "isolated", "action_key": action["action_key"], "state": "submitted", "message_id": "personal:account:123",
            "account_id": "account", "binding_id": "binding", "conversation_id": "g1", "proof_level": "submission"}
        self.store.settle(action["action_key"], "submitted", submission, token=claimed["lease_token"])
        self.store.put("message_submission", action["action_key"], submission)
        self.service._reconcile_outbounds()
        self.assertEqual("machine_echo", self.store.get("outbound_observation", observed["event_id"])["state"])
        self.assertFalse(self.store.get("demand", demand["id"])["human_paused"])

    def test_authenticated_detail_contains_original_source_events(self):
        demand = self.buy()
        detail = self.service.detail("demand", demand["id"])
        self.assertEqual("求购", detail["source_batches"][0]["events"][0]["content"]["text"])

    def test_stock_decrease_and_vendor_version_only_change_do_not_notify_again(self):
        self.backend.products = [product()]
        demand = self.buy()
        before = self.store.get("demand", demand["id"])["notified_tokens"]
        self.backend.products[0]["quantity"] -= 1
        self.backend.products[0]["version"] += 1
        self.catalog()
        self.clock.advance(1800)
        self.service.run({})
        current = self.store.get("demand", demand["id"])
        self.assertEqual(before, current["notified_tokens"])
        self.assertEqual(2, current["match_quantity"])
        self.assertEqual(1, len(self.messenger.sends))

    def test_new_message_after_manual_outbound_starts_a_separate_unheld_batch(self):
        self.recognizer.plans["旧求购"] = [{"intent": "buy", "filters": {"model": "iPhone 14"}}]
        self.recognizer.plans["新求购"] = [{"intent": "buy", "filters": {"model": "iPhone 15"}}]
        old = self.service.ingest(self.event("旧求购"))
        self.service.ingest(self.event("人工答复", direction="out", sender="account"))
        new = self.service.ingest(self.event("新求购"))
        self.assertNotEqual(old["batch_id"], new["batch_id"])
        self.clock.advance(30)
        self.service.run({})
        self.assertTrue(self.store.get("batch", old["batch_id"])["human_paused"])
        self.assertEqual("processed", self.store.get("batch", new["batch_id"])["state"])
        self.assertEqual("iPhone 15", self.store.list("demand")[0]["filters"]["model"])


if __name__ == "__main__":
    unittest.main()
