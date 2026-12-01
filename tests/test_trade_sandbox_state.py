"""Identity, authorization, idempotency and recovery of synthetic executors."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import validate_snapshot
from middle_platform.inbound import sandbox_product_reference
from middle_platform.sandbox_state import SandboxState
from middle_platform.store import TradeConflict, TradeStore


def product(identifier="P01", *, seller="M03", group="G01", quantity=3, stock="S01", price=2900):
    return {"id": identifier, "stock_id": stock, "seller_id": seller, "group_id": group, "quantity": quantity,
            "model": "iPhone 15 Pro", "condition": "靓机", "capacity": "256G", "color": "黑色", "price": price,
            "status": "available", "version": 1}


class SandboxStateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.clock = lambda: 1794794400.0
        self.state = SandboxState(Path(self.directory.name), "sandbox-case-01", self.clock)
        self.state.configure({"products": [product(), product("P02", seller="M04", group="G02", stock="S02")]})
        self.backend = self.state.backend
        self.messenger = self.state.messenger
        self.message = {"merchant_id": "M01", "conversation_id": "G01", "group_id": "G01", "text": "有符合条件的货源",
                        "entries": [], "followup": False, "category": "result"}
        self.sale = {"operation": "mark_sold", "merchant_id": "M03", "group_id": "G01", "publication_id": "pub01",
                     "product_ids": ["P01"], "all_sold": False, "sale_quantity": 1}

    def reopen(self):
        return SandboxState(Path(self.directory.name), self.state.scope, self.clock)

    def test_strict_member_and_viewer_mapping_and_private_channel(self):
        for sender in ("M01", "wx-M01"):
            self.assertEqual("M01", self.backend.resolve_member(sender, "G01")["merchant_id"])
            self.assertTrue(self.backend.resolve_member(sender, "G01")["approved"])
        self.assertFalse(self.backend.resolve_member("unknown_sender", "G01")["approved"])
        self.assertFalse(self.backend.resolve_member("wx-M02", "G02")["approved"])
        self.assertFalse(self.backend.resolve_member("M01", "unknown-group")["approved"])
        self.assertTrue(self.backend.resolve_member("wx-M02", "")["approved"])
        self.assertEqual("M01", self.backend.authenticate_viewer("viewer:M01"))
        for credential in ("M01", "viewer:M06", "viewer:wx-M01", ""):
            with self.assertRaises(PermissionError):
                self.backend.authenticate_viewer(credential)
        self.assertEqual("DM/M01", self.backend.can_private_message("M01"))
        self.state.mutate({"private_channels": {"M01": ""}})
        self.assertEqual("", self.backend.can_private_message("M01"))

    def test_current_permissions_seller_group_and_exact_filters(self):
        filters = {"model": "iPhone 15 Pro", "condition": "靓机", "price_max": 3000}
        first = self.backend.query_goods("M01", filters)
        self.assertTrue(first["permission_checked"])
        self.assertEqual(["P01", "P02"], [item["id"] for item in first["products"]])
        self.assertEqual(["P01"], [item["id"] for item in self.backend.query_goods("M02", filters)["products"]])
        self.assertFalse(self.backend.query_goods("M01", {"condition": "普通成色"})["products"])
        self.assertEqual(["P02"], [item["id"] for item in self.backend.query_goods("M01", filters, seller_id="M04", group_id="G02")["products"]])
        self.state.mutate({"permissions": {"M01": ["G02"]}})
        self.assertEqual(["P02"], [item["id"] for item in self.backend.query_goods("M01", filters)["products"]])
        self.state.mutate({"permissions": {"M04": []}})
        self.assertFalse(self.backend.query_goods("M01", filters)["products"])
        self.assertEqual(6, len(self.state.snapshot()["queries"]))
        with self.assertRaises(PermissionError):
            self.backend.query_goods("unknown_sender", {})

    def test_links_require_visible_goods_and_remain_test_identifiers(self):
        self.assertEqual(sandbox_product_reference(self.state.scope, ["P01", "P02"]), self.backend.product_link(["P01", "P02"], "M01"))
        self.assertEqual("https://sandbox.invalid/results/result01", self.backend.result_link("result01", {}, "M01"))
        with self.assertRaises(PermissionError):
            self.backend.product_link(["P02"], "M02")
        self.state.mutate({"products": {"upsert": [{"id": "P01", "status": "sold", "quantity": 0}]}})
        with self.assertRaises(PermissionError):
            self.backend.product_link(["P01"], "M01")

    def test_send_is_durable_idempotent_and_conflicting_payload_is_rejected(self):
        first = self.messenger.send(self.message, "message01")
        self.assertEqual(first, self.messenger.send(dict(self.message), "message01"))
        reopened = self.reopen()
        self.assertEqual(first, reopened.messenger.send(self.message, "message01"))
        self.assertEqual("confirmed", first["state"])
        self.assertEqual(self.state.scope, first["scope"])
        self.assertEqual("message01", first["action_key"])
        self.assertFalse(first["receiver_visible"])
        self.assertTrue(first["synthetic"])
        self.assertTrue(first["message_id"])
        self.assertEqual(1, len(reopened.snapshot()["inbox"]))
        self.assertEqual(self.message, reopened.snapshot()["inbox"][0]["payload"])
        self.assertEqual(["message01"] * 3, [attempt["action_key"] for attempt in reopened.snapshot()["attempts"]])
        self.assertTrue(all(attempt["kind"] == "send" for attempt in reopened.snapshot()["attempts"]))
        with self.assertRaises(TradeConflict):
            self.messenger.send({**self.message, "text": "different"}, "message01")
        with self.assertRaises(PermissionError):
            self.messenger.send({**self.message, "merchant_id": "M05"}, "message02")
        with self.assertRaises(PermissionError):
            self.messenger.send({**self.message, "conversation_id": "DM/M02"}, "message03")

    def test_unknown_send_is_not_retried_and_inspection_recovers_after_restart(self):
        self.state.mutate({"faults": {"send": {"next": "unknown"}}})
        unknown = self.messenger.send(self.message, "lost01")
        self.assertEqual("unknown", unknown["state"])
        self.assertEqual(unknown, self.messenger.send(self.message, "lost01"))
        self.assertEqual(1, len(self.state.snapshot()["inbox"]))
        self.assertEqual(2, len(self.reopen().snapshot()["attempts"]))
        reopened = self.reopen()
        receipt = reopened.messenger.inspect({"action_key": "lost01"})
        self.assertEqual("confirmed", receipt["state"])
        self.assertEqual(receipt, reopened.messenger.send(self.message, "lost01"))
        self.assertEqual(1, len(reopened.snapshot()["inbox"]))

    def test_unknown_nonexecution_requires_inspection_before_same_key_can_continue(self):
        self.state.mutate({"faults": {"send": {"next": "unknown", "apply": False}, "inspect": {"next": "pending"}}})
        self.assertEqual("unknown", self.messenger.send(self.message, "lost02")["state"])
        self.assertEqual("unknown", self.messenger.send(self.message, "lost02")["state"])
        self.assertFalse(self.state.snapshot()["inbox"])
        self.assertEqual("unknown", self.messenger.inspect({"action_key": "lost02"})["state"])
        proof = self.messenger.inspect({"action_key": "lost02"})
        self.assertTrue(proof["definitely_not_sent"])
        self.assertEqual("confirmed", self.messenger.send(self.message, "lost02")["state"])
        self.assertEqual(1, len(self.state.snapshot()["inbox"]))

    def test_inspection_cannot_falsify_nonexecution_when_inbox_effect_exists(self):
        self.state.mutate({"faults": {"send": {"next": "unknown"}, "inspect": "not_sent"}})
        self.messenger.send(self.message, "lost03")
        inspection = self.messenger.inspect({"action_key": "lost03"})
        self.assertEqual("unknown", inspection["state"])
        self.assertNotIn("definitely_not_sent", inspection)
        self.state.mutate({"faults": {}})
        self.assertEqual("confirmed", self.messenger.inspect({"action_key": "lost03"})["state"])

    def test_sale_partial_all_sold_and_replay_never_subtracts_twice(self):
        first = self.backend.execute("mark_sold", self.sale, "sale01")
        self.assertEqual("confirmed", first["state"])
        self.assertEqual(2, self.state.snapshot()["products"][0]["quantity"])
        self.assertEqual("available", self.state.snapshot()["products"][0]["status"])
        self.assertEqual(first, self.reopen().backend.execute("mark_sold", self.sale, "sale01"))
        self.assertEqual(2, self.state.snapshot()["products"][0]["quantity"])
        all_sold = {**self.sale, "all_sold": True, "sale_quantity": 2}
        self.backend.execute("mark_sold", all_sold, "sale02")
        self.assertEqual(0, self.state.snapshot()["products"][0]["quantity"])
        self.assertEqual("sold", self.state.snapshot()["products"][0]["status"])
        with self.assertRaises(TradeConflict):
            self.backend.execute("mark_sold", all_sold, "sale01")

    def test_sale_revalidates_ownership_stock_and_current_permissions(self):
        for changes in ({"merchant_id": "M02"}, {"product_ids": ["P02"]}, {"sale_quantity": 4},
                        {"all_sold": True, "sale_quantity": 2}, {"sale_quantity": True}, {"all_sold": False, "sale_quantity": None}):
            with self.subTest(changes=changes), self.assertRaises((ValueError, PermissionError)):
                self.backend.execute("mark_sold", {**self.sale, **changes}, "invalid-sale")
        self.assertFalse(self.state.snapshot()["operations"])
        self.state.mutate({"permissions": {"M03": []}})
        with self.assertRaises(PermissionError):
            self.backend.execute("mark_sold", self.sale, "invalid-sale")
        self.assertEqual(3, self.state.snapshot()["products"][0]["quantity"])

    def test_unknown_backend_and_never_executed_modes_have_honest_receipts(self):
        self.state.mutate({"faults": {"execute": {"next": "unknown"}}})
        first = self.backend.execute("mark_sold", self.sale, "lost-sale")
        self.assertEqual("unknown", first["state"])
        self.assertEqual(first, self.backend.execute("mark_sold", self.sale, "lost-sale"))
        self.assertEqual(2, self.state.snapshot()["products"][0]["quantity"])
        self.assertEqual("confirmed", self.reopen().backend.inspect({"action_key": "lost-sale"})["state"])
        self.state.mutate({"faults": {"execute": {"next": "not_executed"}}})
        blocked = self.backend.execute("mark_sold", self.sale, "not-executed")
        self.assertTrue(blocked["definitely_not_executed"])
        self.assertEqual(2, self.state.snapshot()["products"][0]["quantity"])
        self.assertEqual("confirmed", self.backend.execute("mark_sold", self.sale, "not-executed")["state"])
        self.assertEqual(1, self.state.snapshot()["products"][0]["quantity"])

    def test_shared_stock_is_deduplicated_and_write_updates_all_display_copies(self):
        self.state.mutate({"permissions": {"M03": ["G01", "G02"]},
                           "products": {"upsert": [product("P03", group="G02")]}})
        snapshot = validate_snapshot(self.backend.query_goods("M01", {}), {})
        self.assertEqual(6, snapshot["quantity"])
        self.assertEqual(2, len(snapshot["products"]))
        self.backend.execute("mark_sold", self.sale, "shared-stock")
        products = {item["id"]: item for item in self.state.snapshot()["products"]}
        self.assertEqual(2, products["P01"]["quantity"])
        self.assertEqual(2, products["P03"]["quantity"])
        self.state.mutate({"quantity_reliable": False})
        self.assertIsNone(validate_snapshot(self.backend.query_goods("M01", {}), {})["quantity"])
        with self.assertRaises(ValueError):
            self.backend.execute("mark_sold", self.sale, "unreliable-stock")

    def test_configuration_and_mutation_are_atomic_and_scope_bound(self):
        with self.assertRaises(TradeConflict):
            self.reopen().configure({})
        with self.assertRaises(PermissionError):
            SandboxState(Path(self.directory.name), "different-scope", self.clock)
        before = self.state.snapshot()
        with self.assertRaises(ValueError):
            self.state.mutate({"products": [], "permissions": {"M01": ["G03"]}})
        self.assertEqual(before, self.state.snapshot())
        self.state.mutate({"products": {"upsert": [{"id": "P01", "price": 2800}]}})
        after = self.state.snapshot()
        self.assertGreater(after["catalog_version"], before["catalog_version"])
        self.assertEqual(2, after["products"][0]["version"])
        self.assertTrue(after["synthetic"])

    def test_model_fault_consumption_and_adapter_aliases_survive_restart(self):
        self.state.mutate({"faults": {"model": {"next": "timeout"}, "send": "not_sent"}})
        self.assertEqual("timeout", self.reopen().consume_fault("model"))
        self.assertEqual("", self.state.take_fault("model"))
        for identifier in ("not-sent01", "not-sent02"):
            self.assertTrue(self.messenger.send(self.message, identifier)["definitely_not_sent"])
        self.assertFalse(self.state.snapshot()["inbox"])

    def test_membership_sync_changes_display_without_selling_stock(self):
        payload = {"operation": "sync_membership", "merchant_id": "M03", "group_id": "G01",
                   "membership_state": "left", "remove_group_display_only": True}
        self.backend.execute("sync_membership", payload, "membership01")
        self.assertFalse(self.backend.query_goods("M01", {}, seller_id="M03")["products"])
        self.assertEqual("available", self.state.snapshot()["products"][0]["status"])
        self.assertEqual(3, self.state.snapshot()["products"][0]["quantity"])
        self.assertFalse(self.backend.resolve_member("M03", "G01")["approved"])
        self.backend.execute("sync_membership", {**payload, "membership_state": "joined"}, "membership02")
        self.assertTrue(self.backend.resolve_member("M03", "G01")["approved"])

    def test_concurrent_duplicate_calls_from_multiple_instances_apply_once(self):
        reopened = self.reopen()
        with ThreadPoolExecutor(max_workers=5) as executor:
            receipts = list(executor.map(lambda index: (self.state if index % 2 else reopened).messenger.send(self.message, "race01"), range(10)))
        self.assertTrue(all(receipt == receipts[0] for receipt in receipts))
        self.assertEqual(1, len(self.state.snapshot()["inbox"]))
        self.assertEqual(1, len(self.state.snapshot()["operations"]))

    def test_trade_service_applies_confirmed_synthetic_sales_and_messages(self):
        class Recognizer:
            def recognize(self, messages, context):
                if messages[0]["text"] == "发布":
                    return {"intents": [{"intent": "sell", "filters": {"model": "iPhone 15 Pro"}, "quoted_price": 2900,
                                         "product_ids": ["P01"]}]}
                return {"intents": [{"intent": "sold", "product_ids": ["P01"], "quantity": 1, "all_sold": False}]}

        settings = Settings(scope=self.state.scope, send_enabled=True, batch_seconds=0)
        store = TradeStore(Path(self.directory.name) / "trade.sqlite3", settings.scope, clock=self.clock)
        service = TradeService(store, self.backend, self.messenger, Recognizer(), settings, clock=self.clock)
        for identifier, text in (("publish", "发布"), ("sold", "售出一台")):
            service.ingest({"event_id": identifier, "scope": settings.scope, "type": "wechat.message",
                            "conversation_id": "G01", "group_id": "G01", "sender_id": "wx-M03",
                            "direction": "in", "content": {"text": text, "media": []}})
            service.run({})
        self.assertEqual("partially_sold", store.list("publication")[0]["state"])
        self.assertEqual(2, self.state.snapshot()["products"][0]["quantity"])
        self.assertEqual(1, len(self.state.snapshot()["inbox"]))
        self.assertTrue(all(action["state"] == "confirmed" for action in store.actions() if action["kind"] in {"message", "backend"}))
        self.assertTrue(all(not receipt["receiver_visible"] for receipt in self.state.snapshot()["receipts"].values()))


if __name__ == "__main__":
    unittest.main()
