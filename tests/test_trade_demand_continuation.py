"""Offline regressions for explicit buyer continuation of an existing demand."""
import copy
import tempfile
import unittest
from pathlib import Path

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.recognition import validate_intents
from middle_platform.store import TradeStore
from tests.test_trade_business import Backend, Clock, Messenger, Recognizer


class DemandContinuationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.settings = Settings(scope="isolated", send_enabled=True)
        self.store = TradeStore(Path(self.directory.name) / "trade.sqlite3", self.settings.scope, clock=self.clock)
        self.backend, self.messenger, self.recognizer = Backend(), Messenger(), Recognizer()
        self.service = TradeService(self.store, self.backend, self.messenger, self.recognizer, self.settings, clock=self.clock)
        self.serial = 0

    def tearDown(self):
        self.directory.cleanup()

    def queue(self, text, intent, *, sender="buyer", group="g1", conversation="g1"):
        self.serial += 1
        validate_intents({"intents": [intent]})
        self.recognizer.plans[text] = [copy.deepcopy(intent)]
        return self.service.ingest({"event_id": "continuation-" + str(self.serial), "scope": self.settings.scope,
            "type": "wechat.message", "sender_id": sender, "group_id": group, "conversation_id": conversation,
            "direction": "in", "occurred_at": self.clock(), "content": {"text": text, "media": []}})

    def message(self, text, intent, **coordinates):
        receipt = self.queue(text, intent, **coordinates)
        self.clock.advance(self.settings.batch_seconds)
        self.service.run({"events": []})
        return receipt

    def demand(self, *, quantity=5, model="iPhone 15", text="求购"):
        intent = {"intent": "buy", "filters": {"model": model, "condition": "靓机", "price_max": 3000}}
        if quantity is not None:
            intent["quantity"] = quantity
        self.message(text, intent)
        return next(item for item in self.store.list("demand") if item["filters"]["model"] == model)

    def test_id_only_continuation_inherits_authoritative_conditions_and_remaining_target(self):
        demand = self.demand()
        self.message("收了两台", {"intent": "complete", "demand_id": demand["id"], "quantity": 2})
        demand = self.store.get("demand", demand["id"])
        demand = self.store.put("demand", demand["id"], {**demand, "state": "paused", "unanswered": 2,
                                "quota": {"2026-11-13": 1}})
        sends = len(self.messenger.sends)
        receipt = self.message("原项继续", {"intent": "buy", "demand_id": demand["id"],
                                          "target_filters": demand["filters"]}, group="", conversation="private:buyer")
        continued = self.store.get("demand", demand["id"])
        self.assertEqual(1, len(self.store.list("demand")))
        for field in ("filters", "quantity", "completed_quantity", "condition_version", "quota"):
            self.assertEqual(demand[field], continued[field])
        self.assertNotEqual(demand["result_id"], continued["result_id"])
        original_result = self.service.results(demand["result_id"], "buyer")
        private_result = self.service.results(continued["result_id"], "buyer")
        self.assertEqual("g1", original_result["preferred_group_id"])
        self.assertEqual("", private_result["preferred_group_id"])
        self.assertEqual(original_result["filters"], private_result["filters"])
        self.assertEqual("active", continued["state"])
        self.assertEqual(0, continued["unanswered"])
        self.assertEqual(self.clock(), continued["last_buyer_at"])
        self.assertEqual(receipt["batch_id"], continued["last_batch_id"])
        self.assertEqual([*demand["source_batch_ids"], receipt["batch_id"]], continued["source_batch_ids"])
        self.assertEqual(sends + 1, len(self.messenger.sends))
        self.assertEqual("private:buyer", self.messenger.sends[-1][0]["conversation_id"])
        self.assertIn("还需3台", self.messenger.sends[-1][0]["text"])
        self.assertFalse(self.store.list("issue"))
        duplicate = self.store.get("batch", receipt["batch_id"])["events"][0]
        self.assertTrue(self.service.ingest(duplicate)["duplicate"])
        self.service.run({"events": []})
        self.assertEqual(sends + 1, len(self.messenger.sends))

    def test_uncounted_demand_continuation_does_not_invent_quantity(self):
        demand = self.demand(quantity=None)
        self.message("继续找", {"intent": "buy", "demand_id": demand["id"]})
        continued = self.store.get("demand", demand["id"])
        self.assertIsNone(continued["quantity"])
        self.assertEqual(demand["condition_version"], continued["condition_version"])
        self.assertFalse(self.store.list("issue"))

    def test_quantity_only_change_uses_revision_and_preserves_completed_and_quota(self):
        demand = self.demand()
        self.message("已经收两台", {"intent": "complete", "demand_id": demand["id"], "quantity": 2})
        demand = self.store.get("demand", demand["id"])
        demand = self.store.put("demand", demand["id"], {**demand, "quota": {"2026-11-13": 1}})
        self.message("总共改成七台", {"intent": "buy", "demand_id": demand["id"], "quantity": 7})
        revised = self.store.get("demand", demand["id"])
        self.assertEqual(7, revised["quantity"])
        self.assertEqual(2, revised["completed_quantity"])
        self.assertEqual(demand["filters"], revised["filters"])
        self.assertEqual(demand["quota"], revised["quota"])
        self.assertEqual(demand["condition_version"] + 1, revised["condition_version"])
        self.assertIn("还需5台", self.messenger.sends[-1][0]["text"])
        self.assertFalse(self.store.list("issue"))

    def test_partial_filter_change_preserves_other_conditions_and_quantity(self):
        demand = self.demand()
        self.message("最高价改2900", {"intent": "buy", "demand_id": demand["id"], "filters": {"price_max": 2900}})
        revised = self.store.get("demand", demand["id"])
        self.assertEqual({**demand["filters"], "price_max": 2900}, revised["filters"])
        self.assertEqual(demand["quantity"], revised["quantity"])
        self.assertEqual(demand["condition_version"] + 1, revised["condition_version"])
        self.assertFalse(self.store.list("issue"))

    def test_unchanged_partial_fields_are_confirmation_without_condition_version_change(self):
        demand = self.demand()
        self.message("还是原来的五台", {"intent": "buy", "demand_id": demand["id"],
                                      "filters": {"model": demand["filters"]["model"]}, "quantity": demand["quantity"]})
        confirmed = self.store.get("demand", demand["id"])
        self.assertEqual(demand["condition_version"], confirmed["condition_version"])
        self.assertEqual(demand["filters"], confirmed["filters"])
        self.assertFalse(self.store.list("issue"))

    def test_quantity_revision_cannot_go_below_completed_amount(self):
        demand = self.demand()
        self.message("已收两台", {"intent": "complete", "demand_id": demand["id"], "quantity": 2})
        before = self.store.get("demand", demand["id"])
        sends = len(self.messenger.sends)
        self.message("总共一台", {"intent": "buy", "demand_id": demand["id"], "quantity": 1})
        self.assertEqual(before, self.store.get("demand", demand["id"]))
        self.assertEqual(sends, len(self.messenger.sends))
        self.assertEqual(["intent_0"], [item["reason"] for item in self.store.list("issue")])

    def test_terminal_states_cannot_be_revived_by_explicit_continuation(self):
        for state in ("completed", "cancelled", "split", "merged"):
            with self.subTest(state=state):
                demand = self.demand(model="iPhone " + state, text="求购" + state)
                ended = self.store.put("demand", demand["id"], {**demand, "state": state})
                for fields in ({}, {"filters": demand["filters"], "quantity": demand["quantity"]}):
                    with self.subTest(fields=fields):
                        sends = len(self.messenger.sends)
                        receipt = self.message("继续" + state + str(bool(fields)), {"intent": "buy", "demand_id": demand["id"], **fields})
                        self.assertEqual(ended, self.store.get("demand", demand["id"]))
                        self.assertEqual(sends, len(self.messenger.sends))
                        self.assertTrue(any(item["reason"] == "intent_0" and item["subject_id"] == receipt["batch_id"]
                                            for item in self.store.list("issue")))

    def test_invalid_or_other_merchant_reference_cannot_inherit_or_create_demand(self):
        demand = self.demand()
        for identifier, sender in ((demand["id"], "other"), ("missing-demand", "buyer")):
            with self.subTest(identifier=identifier, sender=sender):
                before = self.store.get("demand", demand["id"])
                sends = len(self.messenger.sends)
                self.message("继续" + identifier + sender, {"intent": "buy", "demand_id": identifier}, sender=sender)
                self.assertEqual(before, self.store.get("demand", demand["id"]))
                self.assertEqual(1, len(self.store.list("demand")))
                self.assertEqual(sends, len(self.messenger.sends))
        self.assertEqual(["intent_0", "intent_0"], [item["reason"] for item in self.store.list("issue")])

    def test_target_filters_without_id_cannot_inherit_missing_conditions(self):
        demand = self.demand()
        before, sends = self.store.get("demand", demand["id"]), len(self.messenger.sends)
        self.message("还是这一项", {"intent": "buy", "target_filters": demand["filters"]})
        self.assertEqual(before, self.store.get("demand", demand["id"]))
        self.assertEqual(sends, len(self.messenger.sends))
        self.assertEqual(["buy_conditions_missing"], [item["reason"] for item in self.store.list("issue")])

    def test_human_pause_collects_continuation_without_refresh_or_send(self):
        demand = self.demand()
        paused = self.service.decide("demand", demand["id"], {"decision": "pause", "expected_version": demand["_version"]}, "operator")
        queries, sends = len(self.backend.queries), len(self.messenger.sends)
        receipt = self.message("人工暂停时继续", {"intent": "buy", "demand_id": demand["id"]})
        continued = self.store.get("demand", demand["id"])
        self.assertTrue(continued["human_paused"])
        for field in ("state", "filters", "quantity", "completed_quantity", "condition_version", "quota"):
            self.assertEqual(paused[field], continued[field])
        self.assertEqual(receipt["batch_id"], continued["last_batch_id"])
        self.assertIn(receipt["batch_id"], continued["source_batch_ids"])
        self.assertEqual(self.clock(), continued["last_buyer_at"])
        self.assertEqual(queries, len(self.backend.queries))
        self.assertEqual(sends, len(self.messenger.sends))
        self.assertFalse(self.store.list("issue"))

    def test_quantity_change_during_human_pause_is_collected_until_reviewed_resume(self):
        demand = self.demand()
        paused = self.service.decide("demand", demand["id"], {"decision": "pause", "expected_version": demand["_version"]}, "operator")
        queries, sends = len(self.backend.queries), len(self.messenger.sends)
        self.message("暂停时目标改七台", {"intent": "buy", "demand_id": demand["id"], "quantity": 7})
        collected = self.store.get("demand", demand["id"])
        self.assertTrue(collected["human_paused"])
        self.assertEqual(paused["quantity"], collected["quantity"])
        self.assertEqual(paused["condition_version"], collected["condition_version"])
        self.assertEqual(7, collected["collected_update"]["intent"]["quantity"])
        self.assertEqual("revise", collected["collected_update"]["intent"]["intent"])
        self.assertEqual(queries, len(self.backend.queries))
        self.assertEqual(sends, len(self.messenger.sends))
        self.service.decide("demand", demand["id"], {"decision": "resume", "expected_version": collected["_version"]}, "operator")
        resumed = self.store.get("demand", demand["id"])
        self.assertFalse(resumed["human_paused"])
        self.assertEqual(7, resumed["quantity"])
        self.assertEqual(paused["condition_version"] + 1, resumed["condition_version"])
        self.assertFalse(self.store.list("issue"))

    def test_old_buy_evidence_cannot_refresh_or_overwrite_manual_correction(self):
        for change in ({}, {"quantity": 7}, {"filters": {"price_max": 2900}}):
            with self.subTest(change=change):
                model = "iPhone guarded " + str(self.serial)
                demand = self.demand(model=model, text="新增" + model)
                receipt = self.queue("人工前旧消息" + model, {"intent": "buy", "demand_id": demand["id"], **change})
                corrected = self.service.decide("demand", demand["id"], {"decision": "correct",
                    "expected_version": demand["_version"], "filters": {**demand["filters"], "price_max": 2800}, "reason": "人工确认当前预算"}, "operator")
                self.assertIn(receipt["batch_id"], corrected["manual_protected_batches"])
                before = self.store.get("demand", demand["id"])
                queries, sends = len(self.backend.queries), len(self.messenger.sends)
                self.clock.advance(self.settings.batch_seconds)
                self.service.run({"events": []})
                self.assertEqual(before, self.store.get("demand", demand["id"]))
                self.assertEqual(queries, len(self.backend.queries))
                self.assertEqual(sends, len(self.messenger.sends))
                self.assertTrue(any(item["reason"] == "stale_before_manual_correction"
                                    and item["subject_id"] == receipt["batch_id"] for item in self.store.list("issue")))


if __name__ == "__main__":
    unittest.main()
