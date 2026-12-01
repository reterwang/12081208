"""Frozen-clock notification windows with durable synthetic executors."""
import json
import math
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

from middle_platform.business import BEIJING, TradeService
from middle_platform.config import Settings
from middle_platform.sandbox_runtime import SandboxClock
from middle_platform.sandbox_state import SandboxState
from middle_platform.store import TradeConflict, TradeStore
from tests.test_trade_business import Recognizer
from tests.test_trade_sandbox_state import product


INITIAL_TIMESTAMP = 1794794400.4886749
FAILURE_TIMESTAMP = 1794796260.5886748
SECOND_FAILURE_TIMESTAMP = 1794799830.8901515


class FollowupClockTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.fixture_serial = 0
        self.open_fixture()

    def open_fixture(self, initial=INITIAL_TIMESTAMP):
        self.fixture_serial += 1
        directory = Path(self.directory.name) / str(self.fixture_serial)
        directory.mkdir()
        clock_path = directory / "clock.json"
        clock_path.write_text(json.dumps({"business": initial, "real": time.time(), "frozen": True}), encoding="utf-8")
        self.clock = SandboxClock(clock_path)
        self.settings = Settings(scope="e2e-followup-clock-" + str(self.fixture_serial), send_enabled=True)
        self.store = TradeStore(directory / "trade.sqlite3", self.settings.scope, clock=self.clock)
        self.state = SandboxState(directory / "synthetic", self.settings.scope, self.clock)
        self.state.configure({})
        self.recognizer = Recognizer()
        self.service = TradeService(self.store, self.state.backend, self.state.messenger, self.recognizer,
                                    self.settings, clock=self.clock)
        self.event_serial = 0

    def advance_to(self, timestamp):
        self.assertGreaterEqual(timestamp, self.clock())
        self.assertEqual(timestamp, self.clock.advance(timestamp - self.clock()))

    def event(self, text="", event_type="wechat.message"):
        self.event_serial += 1
        return {"event_id": "followup-clock-" + str(self.event_serial), "scope": self.settings.scope, "type": event_type,
                "sender_id": "M01", "group_id": "G01", "conversation_id": "G01", "direction": "in",
                "occurred_at": self.clock(), "content": {"text": text, "media": []}}

    def prepare_two_demands(self):
        for model in ("iPhone 15 Pro", "iPhone 16 Pro"):
            text = "求购" + model
            self.recognizer.plans[text] = [{"intent": "buy", "filters": {"model": model, "condition": "靓机", "price_max": 3000},
                                            "quantity": 5}]
            self.service.ingest(self.event(text))
            self.clock.advance(self.settings.batch_seconds)
            self.service.run({"events": []})
        self.state.mutate({"products": [product(), {**product("P02", stock="S02"), "model": "iPhone 16 Pro"}]})
        self.service.ingest(self.event(event_type="catalog.changed"))
        self.service.run({"events": []})
        demands = self.store.list("demand")
        self.assertEqual(2, len(demands))
        self.assertTrue(all(demand["pending_since"] == self.clock() for demand in demands))
        self.assertEqual(2, len(self.state.snapshot()["inbox"]))
        self.assertFalse(self.store.list("issue"))
        return demands

    def followups(self):
        return [item for item in self.state.snapshot()["inbox"] if item["payload"]["followup"]]

    def assert_one_aggregated_followup(self, demands, attempts=1):
        followups = self.followups()
        self.assertEqual(1, len(followups))
        sent = followups[0]
        self.assertTrue(sent["synthetic"])
        self.assertEqual("DM/M01", sent["payload"]["conversation_id"])
        self.assertEqual({demand["id"] for demand in demands}, {entry["demand_id"] for entry in sent["payload"]["entries"]})
        self.assertEqual(2, len(sent["payload"]["entries"]))
        action = self.store.action(sent["action_key"])
        self.assertEqual("confirmed", action["state"])
        self.assertEqual(attempts, action["attempts"])
        self.assertEqual(attempts, len([item for item in self.state.snapshot()["attempts"] if item["action_key"] == sent["action_key"]]))
        for original in demands:
            current = self.store.get("demand", original["id"])
            self.assertEqual(1, sum(current["quota"].values()))
            self.assertEqual(1, current["unanswered"])
            self.assertEqual("", current["pending_notification"])
            self.assertIsNone(current["pending_since"])
            self.assertEqual(1, len(current["notified_tokens"]))

    def test_next_window_keeps_original_float_and_exact_opening_closing_boundaries(self):
        opening = datetime(2026, 11, 16, 9, tzinfo=BEIJING).timestamp()
        closing = datetime(2026, 11, 16, 21, tzinfo=BEIJING).timestamp()
        next_opening = datetime(2026, 11, 17, 9, tzinfo=BEIJING).timestamp()
        opening_before, opening_after = math.nextafter(opening, -math.inf), math.nextafter(opening, math.inf)
        closing_before, closing_after = math.nextafter(closing, -math.inf), math.nextafter(closing, math.inf)
        self.open_fixture(opening_before)
        cases = ((opening_before, opening), (opening, opening), (opening_after, opening_after),
                 (FAILURE_TIMESTAMP, FAILURE_TIMESTAMP), (SECOND_FAILURE_TIMESTAMP, SECOND_FAILURE_TIMESTAMP),
                 (closing_before, closing_before),
                 (closing, next_opening), (closing_after, next_opening))
        for timestamp, expected in cases:
            with self.subTest(timestamp=timestamp):
                self.advance_to(timestamp)
                self.assertEqual(expected.hex(), self.service._next_window().hex())

    def test_frozen_submicrosecond_timestamp_sends_two_due_demands_once(self):
        demands = self.prepare_two_demands()
        self.assertEqual(1794794460.4886749, self.clock())
        self.advance_to(self.clock() + self.settings.aggregate_seconds - 0.1)
        self.service.run({"events": []})
        self.assertFalse(self.followups())
        self.assertTrue(all(not demand["quota"] for demand in self.store.list("demand")))
        self.advance_to(FAILURE_TIMESTAMP)
        self.assertEqual("0x1.abe9ab925acd9p+30", self.clock().hex())
        self.service.run({"events": []})
        self.assert_one_aggregated_followup(demands)
        self.service.run({"events": []})
        self.assert_one_aggregated_followup(demands)
        self.assertFalse(self.store.list("issue"))

    def test_automatic_followups_respect_both_window_boundaries(self):
        for hour in (9, 21):
            boundary = datetime(2026, 11, 16, hour, tzinfo=BEIJING).timestamp()
            for timestamp in (math.nextafter(boundary, -math.inf), boundary, math.nextafter(boundary, math.inf)):
                with self.subTest(hour=hour, timestamp=timestamp):
                    self.open_fixture(boundary - self.settings.aggregate_seconds - 120)
                    demands = self.prepare_two_demands()
                    self.advance_to(timestamp)
                    self.service.run({"events": []})
                    if hour == 9 and timestamp >= boundary or hour == 21 and timestamp < boundary:
                        self.assert_one_aggregated_followup(demands)
                    else:
                        self.assertFalse(self.followups())
                        self.assertTrue(all(not demand["quota"] for demand in self.store.list("demand")))
                    self.assertFalse(self.store.list("issue"))

    def test_controlled_retry_obeys_window_and_reserves_each_demand_once(self):
        morning = datetime(2026, 11, 17, 9, tzinfo=BEIJING).timestamp()
        evening = datetime(2026, 11, 16, 21, tzinfo=BEIJING).timestamp()
        cases = ((FAILURE_TIMESTAMP, True), (SECOND_FAILURE_TIMESTAMP, True),
                 (math.nextafter(morning, -math.inf), False), (morning, True),
                 (math.nextafter(morning, math.inf), True), (math.nextafter(evening, -math.inf), True),
                 (evening, False), (math.nextafter(evening, math.inf), False))
        for timestamp, allowed in cases:
            with self.subTest(timestamp=timestamp, allowed=allowed):
                self.open_fixture(INITIAL_TIMESTAMP - 1)
                demands = self.prepare_two_demands()
                self.state.mutate({"faults": {"send": {"next": "not_executed"}}})
                self.advance_to(float(int(FAILURE_TIMESTAMP)))
                self.service.run({"events": []})
                action = next(item for item in self.store.actions() if item["kind"] == "message" and item["payload"]["followup"])
                self.assertEqual("blocked", action["state"])
                self.assertTrue(action["outcome"]["definitely_not_sent"])
                self.assertFalse(self.followups())
                self.assertTrue(all(sum(demand["quota"].values()) == 0 and demand["unanswered"] == 0
                                    for demand in self.store.list("demand")))
                self.advance_to(timestamp)
                body = {"decision": "retry", "expected_version": action["_version"]}
                if allowed:
                    retried = self.service.decide("action", action["action_key"], body, "operator")
                    self.assertEqual("queued", retried["state"])
                    self.assertTrue(all(sum(demand["quota"].values()) == 1 and demand["unanswered"] == 1
                                        for demand in self.store.list("demand")))
                    self.service.run({"events": []})
                    self.service.run({"events": []})
                    self.assert_one_aggregated_followup(demands, attempts=2)
                else:
                    before = self.store.list("demand")
                    with self.assertRaisesRegex(TradeConflict, "active notification window"):
                        self.service.decide("action", action["action_key"], body, "operator")
                    self.assertEqual(action, self.store.action(action["action_key"]))
                    self.assertEqual(before, self.store.list("demand"))
                    self.assertEqual(1, len([item for item in self.state.snapshot()["attempts"]
                                             if item["action_key"] == action["action_key"]]))
                    self.assertFalse(self.followups())


if __name__ == "__main__":
    unittest.main()
