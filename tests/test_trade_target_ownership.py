"""Offline regressions for known canonical merchant references in original messages."""
import copy
import tempfile
import unittest
from pathlib import Path

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.store import TradeStore
from tests.test_trade_business import Backend, Clock, Messenger, Recognizer


class TargetOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.settings = Settings(scope="isolated", send_enabled=True)
        self.path = Path(self.directory.name) / "trade.sqlite3"
        self.store = TradeStore(self.path, self.settings.scope, clock=self.clock)
        self.backend, self.messenger, self.recognizer = Backend(), Messenger(), Recognizer()
        self.service = TradeService(self.store, self.backend, self.messenger, self.recognizer,
                                    self.settings, clock=self.clock)
        self.serial = 0

    def tearDown(self):
        self.directory.cleanup()

    def queue(self, text, intents, *, sender="M02"):
        self.serial += 1
        self.recognizer.plans[text] = copy.deepcopy(intents if isinstance(intents, list) else [intents])
        return self.service.ingest({"event_id": "ownership-" + str(self.serial), "scope": self.settings.scope,
            "type": "wechat.message", "sender_id": sender, "group_id": "g1", "conversation_id": "g1",
            "direction": "in", "occurred_at": self.clock(), "content": {"text": text, "media": []}})

    def message(self, text, intents, **coordinates):
        receipt = self.queue(text, intents, **coordinates)
        self.clock.advance(self.settings.batch_seconds)
        self.service.run({"events": []})
        return receipt

    def demand(self, *, sender="M02", model="15 Pro"):
        self.message("求购" + model + str(self.serial),
                     {"intent": "buy", "filters": {"model": model}, "quantity": 5}, sender=sender)
        return next(item for item in self.store.list("demand")
                    if item["merchant_id"] == sender and item["filters"]["model"] == model)

    def publication(self, merchant, *, store=None):
        target = store or self.store
        return target.put("publication", "known-" + merchant,
                          {"merchant_id": merchant, "group_id": "g1", "state": "linked", "product_ids": []})

    def assert_rejected(self, demand, text, intent):
        before, sends, queries = self.store.get("demand", demand["id"]), len(self.messenger.sends), len(self.backend.queries)
        receipt = self.message(text, intent)
        self.assertEqual(before, self.store.get("demand", demand["id"]))
        self.assertEqual(sends, len(self.messenger.sends))
        self.assertEqual(queries, len(self.backend.queries))
        issues = [issue for issue in self.store.list("issue") if issue["subject_id"] == receipt["batch_id"]]
        self.assertEqual(["intent_0"], [issue["reason"] for issue in issues])
        self.assertIn("another known merchant", issues[0]["summary"])
        return receipt

    def test_foreign_owner_in_source_cannot_be_rewritten_to_actors_valid_demand_id(self):
        foreign, own = self.demand(sender="M01"), self.demand()
        self.assert_rejected(own, "把M01刚才15 Pro那项取消", {"intent": "cancel", "demand_id": own["id"]})
        self.assertEqual(foreign, self.store.get("demand", foreign["id"]))
        self.assertTrue(all(item["merchant_id"] == "M02" for item in self.recognizer.calls[-1][1]["demands"]))

    def test_foreign_owner_in_source_blocks_implicit_unique_target(self):
        own = self.demand()
        self.publication("M01")
        self.assert_rejected(own, "把M01的15 Pro那项取消", {"intent": "cancel", "target_filters": {"model": "15 Pro"}})

    def test_foreign_owner_blocks_explicit_id_continuation_and_revision(self):
        own = self.demand()
        self.publication("M01")
        for extra in ({}, {"filters": {"price_max": 2800}}, {"quantity": 7}):
            with self.subTest(extra=extra):
                self.assert_rejected(own, "M01那项继续" + str(self.serial),
                                     {"intent": "buy", "demand_id": own["id"], **extra})

    def test_foreign_owner_blocks_same_filter_continuation_without_id(self):
        own = self.demand()
        self.publication("M01")
        self.assert_rejected(own, "M01那项继续15 Pro五台",
                             {"intent": "buy", "filters": own["filters"], "quantity": own["quantity"]})

    def test_foreign_owner_blocks_completion_without_recording_quantity(self):
        own = self.demand()
        self.publication("M01")
        self.assert_rejected(own, "M01那项这次收到两台", {"intent": "complete", "demand_id": own["id"], "quantity": 2})

    def test_publication_owner_is_known_only_within_current_scope(self):
        own = self.demand()
        foreign_store = TradeStore(self.path, "other-scope", clock=self.clock)
        self.publication("M01", store=foreign_store)
        receipt = self.message("M01那项继续", {"intent": "buy", "demand_id": own["id"]})
        self.assertEqual(receipt["batch_id"], self.store.get("demand", own["id"])["last_batch_id"])
        self.assertFalse(self.store.list("issue"))
        self.publication("M01")
        self.assert_rejected(own, "现在M01那项继续", {"intent": "buy", "demand_id": own["id"]})

    def test_foreign_scope_demand_does_not_expand_known_owner_set(self):
        own = self.demand()
        foreign_store = TradeStore(self.path, "other-scope", clock=self.clock)
        foreign_store.put("demand", "foreign", {**own, "merchant_id": "M01"})
        self.message("M01那项继续", {"intent": "buy", "demand_id": own["id"]})
        self.assertEqual(1, len(self.store.list("demand")))
        self.assertFalse(self.store.list("issue"))

    def test_explicit_self_id_does_not_block_owned_update(self):
        own = self.demand()
        self.publication("M01")
        self.message("把M02自己的15 Pro那项取消", {"intent": "cancel", "demand_id": own["id"]})
        self.assertEqual("cancelled", self.store.get("demand", own["id"])["state"])
        self.assertFalse(self.store.list("issue"))

    def test_ascii_identifier_boundaries_do_not_match_longer_or_prefixed_id(self):
        own = self.demand()
        self.publication("M01")
        for text in ("把M010那项继续", "把XM01那项继续", "把M01-extra那项继续", "把M01_1那项继续"):
            with self.subTest(text=text):
                self.message(text, {"intent": "buy", "demand_id": own["id"]})
                self.assertFalse(self.store.list("issue"))
        self.assert_rejected(own, "把M01那项继续", {"intent": "buy", "demand_id": own["id"]})

    def test_longer_known_id_does_not_match_shorter_source_reference(self):
        own = self.demand()
        self.publication("M010")
        self.message("把M01那项继续", {"intent": "buy", "demand_id": own["id"]})
        self.assertFalse(self.store.list("issue"))
        self.assert_rejected(own, "把M010那项继续", {"intent": "buy", "demand_id": own["id"]})

    def test_hyphenated_id_between_chinese_characters_is_matched(self):
        own = self.demand()
        self.publication("buyer-a")
        self.assert_rejected(own, "把buyer-a那项取消", {"intent": "cancel", "demand_id": own["id"]})

    def test_canonical_id_regex_punctuation_is_literal(self):
        own = self.demand()
        self.publication("buyer.a")
        self.message("把buyerXa那项继续", {"intent": "buy", "demand_id": own["id"]})
        self.assertFalse(self.store.list("issue"))
        self.assert_rejected(own, "把buyer.a那项取消", {"intent": "cancel", "demand_id": own["id"]})

    def test_one_foreign_reference_in_merged_batch_blocks_its_owned_item_update(self):
        own = self.demand()
        self.publication("M01")
        before, sends = self.store.get("demand", own["id"]), len(self.messenger.sends)
        first = self.queue("刚才M01说了他的需求", {"intent": "chat"})
        self.clock.advance(0.3)
        second = self.queue("那项取消", {"intent": "cancel", "demand_id": own["id"]})
        self.assertEqual(first["batch_id"], second["batch_id"])
        self.clock.advance(self.settings.batch_seconds)
        self.service.run({"events": []})
        self.assertEqual(before, self.store.get("demand", own["id"]))
        self.assertEqual(sends, len(self.messenger.sends))
        self.assertEqual(["intent_1"], [item["reason"] for item in self.store.list("issue")])

    def test_rejected_update_does_not_block_independent_new_request_in_same_batch(self):
        own = self.demand()
        self.publication("M01")
        self.message("取消M01那项，另外我收16 Pro五台", [
            {"intent": "cancel", "demand_id": own["id"]},
            {"intent": "buy", "filters": {"model": "16 Pro"}, "quantity": 5}])
        self.assertEqual(own, self.store.get("demand", own["id"]))
        self.assertEqual({"15 Pro", "16 Pro"}, {item["filters"]["model"] for item in self.store.list("demand")})
        self.assertEqual(["intent_0"], [item["reason"] for item in self.store.list("issue")])

    def test_model_reason_and_target_filters_do_not_supply_source_owner_evidence(self):
        own = self.demand()
        self.publication("M01")
        self.message("继续我的求购", {"intent": "buy", "demand_id": own["id"],
                                     "target_filters": {"model": "M01"}, "reason": "M01的事项"})
        self.assertFalse(self.store.list("issue"))
        self.assertEqual("active", self.store.get("demand", own["id"])["state"])

    def test_unknown_display_names_are_not_claimed_as_resolved_owner_references(self):
        own = self.demand()
        self.publication("张老板")
        self.message("把张老板那项继续", {"intent": "buy", "demand_id": own["id"]})
        self.assertFalse(self.store.list("issue"))


if __name__ == "__main__":
    unittest.main()
