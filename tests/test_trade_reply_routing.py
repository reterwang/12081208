"""Offline reply routing and uncertain executor outcomes with real sandbox adapters."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.recognition import validate_intents
from middle_platform.sandbox_state import SandboxState
from middle_platform.store import TradeConflict, TradeStore
from tests.test_trade_business import Clock, Recognizer
from tests.test_trade_sandbox_state import product


class ReplyRoutingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.settings = Settings(scope="e2e-reply-routing", send_enabled=True)
        self.store = TradeStore(Path(self.directory.name) / "trade.sqlite3", self.settings.scope, clock=self.clock)
        self.state = SandboxState(Path(self.directory.name) / "synthetic", self.settings.scope, self.clock)
        self.state.configure({})
        self.recognizer = Recognizer()
        self.service = TradeService(self.store, self.state.backend, self.state.messenger, self.recognizer,
                                    self.settings, clock=self.clock)
        self.serial = 0

    def tearDown(self):
        self.directory.cleanup()

    def event(self, text="", *, group="G01", conversation="G01", event_type="wechat.message"):
        self.serial += 1
        return {"event_id": "reply-routing-" + str(self.serial), "scope": self.settings.scope, "type": event_type,
                "sender_id": "M01", "group_id": group, "conversation_id": conversation, "direction": "in",
                "occurred_at": self.clock(), "content": {"text": text, "media": []}}

    def message(self, text, intent, **coordinates):
        validate_intents({"intents": [intent]})
        self.recognizer.plans[text] = [intent]
        receipt = self.service.ingest(self.event(text, **coordinates))
        self.clock.advance(self.settings.batch_seconds)
        self.service.run({"events": []})
        return receipt

    def retry(self, key):
        action = self.store.action(key)
        return self.service.decide("action", key, {"decision": "retry", "expected_version": action["_version"]}, "operator")

    def assert_unknown_action(self, key):
        action = self.store.action(key)
        self.assertEqual("unknown", action["state"])
        self.assertEqual(0, action["lease_until"])
        self.assertEqual("", action["lease_token"])
        self.assertNotIn("definitely_not_sent", action["outcome"])
        self.assertNotIn("definitely_not_executed", action["outcome"])
        self.assertTrue(any(issue["kind"] == "action" and issue["subject_id"] == key
                            and issue["reason"] == "execution_unknown" for issue in self.store.list("issue")))
        self.assertIsNone(self.store.get("applied", key))
        with self.assertRaises(TradeConflict):
            self.retry(key)

    def test_current_batch_routes_cross_group_and_private_replies_without_changing_origin(self):
        original = {"intent": "buy", "filters": {"model": "iPhone 15 Pro", "condition": "靓机", "price_max": 3000}, "quantity": 5}
        first = self.message("G01求购", original)
        demand = self.store.list("demand")[0]
        second = self.message("G02继续同项", original, group="G02", conversation="G02")
        third = self.message("私聊改最高价2900", {"intent": "revise", "demand_id": demand["id"], "filters": {"price_max": 2900}},
                             group="", conversation="DM/M01")
        demands = self.store.list("demand")
        self.assertEqual(2, len(demands))
        by_group = {item["group_id"]: item for item in demands}
        self.assertEqual({"G01", "G02"}, set(by_group))
        current, other = by_group["G01"], by_group["G02"]
        self.assertEqual(demand["id"], current["id"])
        self.assertNotEqual(current["id"], other["id"])
        self.assertEqual([first["batch_id"], third["batch_id"]], current["source_batch_ids"])
        self.assertEqual(2, current["condition_version"])
        self.assertEqual(2900, current["filters"]["price_max"])
        self.assertEqual(5, current["quantity"])
        self.assertEqual("G01", current["group_id"])
        self.assertEqual("G01", current["conversation_id"])
        self.assertEqual([second["batch_id"]], other["source_batch_ids"])
        self.assertEqual(1, other["condition_version"])
        self.assertEqual(3000, other["filters"]["price_max"])
        self.assertEqual(5, other["quantity"])
        self.assertEqual("G02", other["conversation_id"])
        self.assertEqual(3, len(self.state.snapshot()["inbox"]))
        for index, (conversation, group) in enumerate((("G01", "G01"), ("G02", "G02"), ("DM/M01", ""))):
            inbox = self.state.snapshot()["inbox"][index]
            action = self.store.action(inbox["action_key"])
            self.assertEqual(conversation, inbox["payload"]["conversation_id"])
            self.assertEqual(group, inbox["payload"]["group_id"])
            self.assertEqual(group, action["group_id"])
            self.assertEqual("confirmed", action["state"])
            self.assertEqual(1 if index < 2 else 2, inbox["payload"]["entries"][0]["condition_version"])
            self.assertEqual((current, other, current)[index]["id"], inbox["payload"]["entries"][0]["demand_id"])
        self.assertFalse(self.store.list("issue"))
        self.assertFalse(self.store.actions(("executing", "unknown")))
        self.state.mutate({"products": [product(price=2800)], "private_channels": {"M01": ""}})
        self.service.ingest(self.event(event_type="catalog.changed"))
        self.service.run({"events": []})
        self.clock.advance(self.settings.aggregate_seconds)
        self.service.run({"events": []})
        proactive = [item for item in self.state.snapshot()["inbox"] if item["payload"]["followup"]]
        self.assertEqual(2, len(proactive))
        self.assertEqual({"G01", "G02"}, {item["payload"]["group_id"] for item in proactive})
        for item in proactive:
            payload = item["payload"]
            self.assertEqual(payload["group_id"], payload["conversation_id"])
            self.assertEqual([by_group[payload["group_id"]]["id"]],
                             [entry["demand_id"] for entry in payload["entries"]])
        for item in demands:
            matches = self.store.get("demand", item["id"])["current_matches"]
            self.assertEqual({"S01"}, set(matches))
            self.assertEqual(3, matches["S01"]["quantity"])

    def test_group_revision_routes_to_current_batch_and_preserves_original_group(self):
        first = self.message("G01初始", {"intent": "buy", "filters": {"model": "iPhone 15 Pro"}, "quantity": 5})
        demand = self.store.list("demand")[0]
        replies = self.state.snapshot()["inbox"]
        rejected = self.message("G02改为七台", {"intent": "buy", "demand_id": demand["id"], "quantity": 7},
                                group="G02", conversation="G02")
        current = self.store.get("demand", demand["id"])
        self.assertEqual(5, current["quantity"])
        self.assertEqual(1, current["condition_version"])
        self.assertEqual(demand["filters"], current["filters"])
        self.assertEqual([first["batch_id"]], current["source_batch_ids"])
        self.assertEqual("G01", current["group_id"])
        self.assertEqual("G01", current["conversation_id"])
        batch = self.store.get("batch", rejected["batch_id"])
        self.assertEqual("processed", batch["state"])
        intent_key = f"intent:{batch['id']}:{batch.get('recognition_revision', 0)}:0"
        self.assertEqual({"review_required": True}, self.store.event(intent_key))
        self.assertEqual(replies, self.state.snapshot()["inbox"])
        issues = self.store.list("issue")
        self.assertTrue(any(issue["kind"] == "batch" and issue["subject_id"] == rejected["batch_id"]
                            and issue["reason"] == "intent_0" for issue in issues))
        second = self.message("G02初始", {"intent": "buy", "filters": demand["filters"], "quantity": 5},
                              group="G02", conversation="G02")
        demands = self.store.list("demand")
        self.assertEqual(2, len(demands))
        other = next(item for item in demands if item["group_id"] == "G02")
        self.assertNotEqual(demand["id"], other["id"])
        third = self.message("G02本群改为七台", {"intent": "buy", "demand_id": other["id"], "quantity": 7},
                             group="G02", conversation="G02")
        updated = self.store.get("demand", other["id"])
        self.assertEqual(7, updated["quantity"])
        self.assertEqual(2, updated["condition_version"])
        self.assertEqual(demand["filters"], updated["filters"])
        self.assertEqual([second["batch_id"], third["batch_id"]], updated["source_batch_ids"])
        self.assertEqual("G02", updated["group_id"])
        self.assertEqual("G02", updated["conversation_id"])
        for index, reply in enumerate(self.state.snapshot()["inbox"][len(replies):]):
            self.assertEqual("G02", reply["payload"]["conversation_id"])
            self.assertEqual("G02", reply["payload"]["group_id"])
            self.assertEqual(other["id"], reply["payload"]["entries"][0]["demand_id"])
            self.assertEqual(index + 1, reply["payload"]["entries"][0]["condition_version"])
            self.assertEqual("confirmed", self.store.action(reply["action_key"])["state"])
        self.assertEqual(len(replies) + 2, len(self.state.snapshot()["inbox"]))
        self.assertEqual(issues, self.store.list("issue"))
        unchanged = self.store.get("demand", demand["id"])
        for field in ("quantity", "condition_version", "filters", "source_batch_ids", "group_id", "conversation_id"):
            self.assertEqual(current[field], unchanged[field])

    def test_permission_error_requires_inspection_then_manual_retry_without_automatic_resend(self):
        key = "forbidden-send"
        send = Mock(wraps=self.state.messenger.send)
        self.state.messenger.send = send
        self.state.mutate({"faults": {"inspect": "unknown"}})
        self.store.queue(key, "message", "synthetic-subject", {"merchant_id": "M02", "conversation_id": "G02",
                         "group_id": "G02", "text": "确定权限后回复", "entries": []}, group_id="G02", merchant_id="M02")
        self.service.run({"events": []})
        self.assert_unknown_action(key)
        self.service.run({"events": []})
        self.assertEqual(1, send.call_count)
        self.assertEqual("unknown", self.store.action(key)["state"])
        self.assertFalse(self.state.snapshot()["inbox"])
        self.state.mutate({"faults": {"inspect": "not_executed"}, "permissions": {"M02": ["G01", "G02"]}})
        self.service.run({"events": []})
        self.assertEqual("blocked", self.store.action(key)["state"])
        self.assertTrue(self.store.action(key)["outcome"]["definitely_not_sent"])
        self.assertEqual(1, send.call_count)
        self.retry(key)
        self.service.run({"events": []})
        self.assertEqual("confirmed", self.store.action(key)["state"])
        self.assertEqual(2, send.call_count)
        self.assertEqual(1, len(self.state.snapshot()["inbox"]))

    def test_backend_value_error_settles_unknown_until_inspected_and_manually_retried(self):
        self.state.mutate({"products": [product(seller="M01")], "faults": {"inspect": "unknown"}})
        self.message("本人上新", {"intent": "sell", "product_ids": ["P01"]})
        original_execute = self.state.backend.execute

        def unknown_after_attempt(operation, payload, action_key):
            original_execute(operation, payload, action_key)
            raise ValueError("synthetic interruption after a persisted nonexecution attempt")

        self.state.mutate({"faults": {"execute": {"next": "unknown", "apply": False}, "inspect": "unknown"}})
        execute = Mock(side_effect=unknown_after_attempt)
        self.state.backend.execute = execute
        self.message("本人售出一台", {"intent": "sold", "product_ids": ["P01"], "quantity": 1})
        action = next(item for item in self.store.actions() if item["kind"] == "backend")
        key = action["action_key"]
        self.assert_unknown_action(key)
        self.service.run({"events": []})
        self.assertEqual(1, execute.call_count)
        self.assertEqual(3, self.state.snapshot()["products"][0]["quantity"])
        self.state.mutate({"faults": {"inspect": "not_executed"}})
        self.service.run({"events": []})
        self.assertEqual("blocked", self.store.action(key)["state"])
        self.assertTrue(self.store.action(key)["outcome"]["definitely_not_executed"])
        self.assertEqual(1, execute.call_count)
        self.service.decide("action", key, {"decision": "retry", "expected_version": self.store.action(key)["_version"],
                            "reason": "同动作核实未执行后原键续办"}, "operator")
        execute.side_effect = original_execute
        self.service.run({"events": []})
        self.assertEqual(2, execute.call_count)
        self.assertEqual("confirmed", self.store.action(key)["state"])
        self.assertEqual(2, self.state.snapshot()["products"][0]["quantity"])
        self.assertEqual("partially_sold", self.store.get("publication", action["payload"]["publication_id"])["state"])

        self.state.mutate({"quantity_reliable": False})
        self.message("库存不可靠时另报售", {"intent": "sold", "product_ids": ["P01"], "quantity": 1})
        self.assertEqual(2, execute.call_count)
        self.assertEqual(2, self.state.snapshot()["products"][0]["quantity"])

    def test_value_error_after_send_effect_remains_uncertain_and_reconciles_once(self):
        key = "effect-before-value-error"
        original_send = self.state.messenger.send

        def applied_then_error(payload, action_key):
            original_send(payload, action_key)
            raise ValueError("synthetic failure after the executor committed its effect")

        send = Mock(side_effect=applied_then_error)
        self.state.messenger.send = send
        self.state.mutate({"faults": {"inspect": "unknown"}})
        self.store.queue(key, "message", "synthetic-subject", {"merchant_id": "M01", "conversation_id": "G01",
                         "group_id": "G01", "text": "合成消息已执行", "entries": []}, group_id="G01", merchant_id="M01")
        self.service.run({"events": []})
        self.assert_unknown_action(key)
        self.assertEqual(1, len(self.state.snapshot()["inbox"]))
        self.service.run({"events": []})
        self.assertEqual(1, send.call_count)
        self.assertEqual("unknown", self.store.action(key)["state"])
        self.state.mutate({"faults": {"inspect": "not_executed"}})
        self.service.run({"events": []})
        self.assert_unknown_action(key)
        self.assertEqual(1, send.call_count)
        self.state.mutate({"faults": {}})
        self.service.run({"events": []})
        self.service.run({"events": []})
        self.assertEqual("confirmed", self.store.action(key)["state"])
        self.assertIsNotNone(self.store.get("applied", key))
        self.assertEqual(1, send.call_count)
        self.assertEqual(1, len(self.state.snapshot()["inbox"]))


if __name__ == "__main__":
    unittest.main()
