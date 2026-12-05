"""Offline acceptance of the local workbench against its business contract."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from middle_platform.business import TradeService
from middle_platform.sandbox_runtime import SandboxClock
from middle_platform.sandbox_state import SandboxState
from middle_platform.store import TradeConflict, TradeStore
from middle_platform.workbench_runtime import WorkbenchRuntime


ADMIN = {"id": "admin", "name": "管理员", "role": "admin"}
OPERATOR = {"id": "operator", "name": "运营", "role": "operator"}
BUY = "求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台"


def product(identifier="P-A", *, group="G01", seller="M03", quantity=3, **changes):
    return {"id": identifier, "stock_id": "stock-" + identifier, "seller_id": seller,
            "group_id": group, "quantity": quantity, "model": "iPhone 15 Pro", "capacity": "256G",
            "color": "黑色", "condition": "靓机", "price": 2900, "status": "available", "version": 1,
            **changes}


class WorkbenchRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        for target in ("urllib.request.urlopen", "urllib.request.build_opener"):
            blocker = patch(target, side_effect=AssertionError("offline acceptance attempted a network call"))
            blocker.start()
            self.addCleanup(blocker.stop)
        self.directory = Path(self.temporary.name) / "workbench"
        self.runtime = WorkbenchRuntime(self.directory, initial_scenario="empty")

    def state(self):
        return self.runtime.snapshot(ADMIN)

    def demand(self):
        demands = self.state()["demands"]
        self.assertEqual(1, len(demands))
        return demands[0]

    def send(self, text=BUY, *, sender="M01", group="G01", account="A01"):
        return self.runtime.message({"text": text, "sender_id": sender, "group_id": group, "account_id": account})

    def buy(self, text=BUY, *, sender="M01", group="G01", account="A01"):
        self.send(text, sender=sender, group=group, account=account)
        self.runtime.advance(31)
        return self.demand()

    def decide(self, kind, entity, decision, **changes):
        identifier = entity["action_key"] if kind == "action" else entity["id"]
        return self.runtime.decide(kind, identifier, {"decision": decision, "expected_version": entity["_version"],
                                  "reason": "离线验收：运营核实后继续", **changes}, OPERATOR)

    def control(self, scope_type, scope_id, paused):
        return self.runtime.control({"scope_type": scope_type, "scope_id": scope_id, "paused": paused,
                                     "reason": "离线验收：范围控制"}, ADMIN)

    def policies(self, **values):
        current = self.state()["policies"]
        return self.runtime.save_policy({"expected_version": current["version"], "values": values,
                                         "reason": "离线验收：调整运行规则"}, ADMIN)

    def message_actions(self):
        return [action for action in self.state()["actions"] if action["kind"] == "message"]

    def test_empty_runtime_exposes_contract_and_uses_frozen_isolated_adapters(self):
        state = self.state()
        self.assertEqual("simulation", state["mode"])
        self.assertEqual(ADMIN, state["operator"])
        self.assertIsInstance(self.runtime.service, TradeService)
        self.assertIsInstance(self.runtime.store, TradeStore)
        self.assertIsInstance(self.runtime.sandbox, SandboxState)
        self.assertIsInstance(self.runtime.clock, SandboxClock)
        self.assertEqual(self.runtime.clock(), self.runtime.clock())
        self.assertTrue(self.runtime.clock.anchor["frozen"])
        self.assertEqual(state["scope"], self.runtime.store.scope)
        self.assertEqual(state["scope"], self.runtime.sandbox.scope)
        self.assertEqual(1, state["policies"]["version"])
        self.assertEqual(30, state["policies"]["values"]["batch_seconds"])
        self.assertEqual({"A01", "A02"}, {item["id"] for item in state["directory"]["accounts"]})
        self.assertEqual({"G01", "G02"}, {item["id"] for item in state["directory"]["groups"]})
        self.assertEqual({"M01", "M02", "M03", "M04", "M05"},
                         {item["id"] for item in state["directory"]["merchants"]})
        self.assertEqual({"overview", "matching", "changes", "review", "control", "empty"},
                         {item["id"] for item in state["scenarios"]})
        for name in ("demands", "publications", "issues", "actions", "batches", "results", "messages", "products",
                     "evidence", "notifications", "controls", "daily_metrics"):
            self.assertIsInstance(state[name], list)
        self.assertFalse(state["demands"])
        self.assertFalse(state["messages"])
        json.dumps(state, ensure_ascii=False, allow_nan=False)

    def test_ingest_obeys_batch_window_and_matching_is_strict_and_source_linked(self):
        self.runtime.catalog({"products": [product(), product("P-WRONG", condition="95新"),
                                          product("P-HIGH", price=3100), product("P-WHITE", color="白色")]})
        self.send()
        self.assertFalse(self.state()["demands"])
        self.runtime.advance(29)
        self.assertFalse(self.state()["demands"])
        self.runtime.advance(2)
        demand = self.demand()
        self.assertEqual("M01", demand["merchant_id"])
        self.assertEqual(5, demand["quantity"])
        self.assertEqual("靓机", demand["filters"]["condition"])
        self.assertEqual(3000, demand["filters"]["price_max"])
        result = self.runtime.buyer_result(demand["result_id"], "M01")
        self.assertEqual(["P-A"], [item["id"] for item in result["products"]])
        self.assertEqual(3, result["quantity"])
        detail = self.runtime.detail("demand", demand["id"])
        sources = [event for batch in detail["source_batches"] for event in batch["events"]]
        self.assertIn(BUY, [event["content"]["text"] for event in sources])
        self.assertTrue(all(item["synthetic"] for item in self.state()["messages"]))
        self.assertTrue(all(not receipt["receiver_visible"] for receipt in self.runtime.sandbox.snapshot()["receipts"].values()))

    def test_demand_before_goods_gains_matches_from_catalog_event(self):
        self.runtime.catalog({"products": []})
        demand = self.buy()
        self.assertFalse(self.runtime.buyer_result(demand["result_id"], "M01")["products"])
        self.runtime.catalog({"products": [product()]})
        current = self.demand()
        self.assertEqual(demand["id"], current["id"])
        self.assertEqual(3, self.runtime.buyer_result(current["result_id"], "M01")["quantity"])
        self.assertTrue(current["current_matches"])
        self.assertTrue(any(batch["type"] == "catalog.changed" for batch in self.state()["batches"]))

    def test_unknown_text_is_preserved_in_review_without_inventing_business(self):
        text = "如果隔壁群有靠谱货再聊，先别帮我找，我只是打个招呼。"
        self.send(text)
        self.runtime.advance(31)
        state = self.state()
        self.assertFalse(state["demands"])
        self.assertFalse(state["publications"])
        self.assertTrue(state["issues"])
        issue = state["issues"][0]
        detail = self.runtime.detail("issue", issue["id"])
        sources = [event["content"]["text"] for batch in detail["source_batches"] for event in batch["events"]]
        self.assertIn(text, sources)
        self.assertIn(text, [item["text"] for item in state["messages"] if item["direction"] == "in"])
        self.assertFalse(self.message_actions())

    def test_operator_can_correct_reviewed_batch_and_automatically_continue(self):
        self.send("这是一条需人工判断的非模板业务消息")
        self.runtime.advance(31)
        issue = self.state()["issues"][0]
        batch = self.runtime.store.get("batch", issue["subject_id"])
        recognition = {"intents": [{"intent": "buy", "filters": {"model": "iPhone 15 Pro", "condition": "靓机"},
                                    "quantity": 5}]}
        self.decide("issue", issue, "correct", subject_expected_version=batch["_version"], recognition=recognition)
        self.assertEqual(5, self.demand()["quantity"])
        self.assertEqual("resolved", self.runtime.store.get("issue", issue["id"])["state"])
        corrected = self.runtime.store.get("batch", batch["id"])
        self.assertEqual("operator", corrected["corrected_by"])
        self.assertEqual(recognition, corrected["recognition"])
        self.assertIn("original_recognition", corrected)

    def test_decisions_require_reason_and_exact_integer_version_without_mutation(self):
        demand = self.buy()
        payload = {"decision": "pause", "expected_version": demand["_version"], "reason": "已确认暂停"}
        invalid = ({"reason": ""}, {"reason": "   "}, {"reason": None}, {"expected_version": True},
                   {"expected_version": str(demand["_version"])}, {"expected_version": float(demand["_version"])})
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.runtime.decide("demand", demand["id"], {**payload, **changes}, OPERATOR)
            self.assertEqual(demand, self.demand())
        self.runtime.decide("demand", demand["id"], payload, OPERATOR)
        with self.assertRaises(TradeConflict):
            self.runtime.decide("demand", demand["id"], payload, OPERATOR)

    def test_correction_versions_old_result_and_keeps_original_evidence(self):
        self.runtime.catalog({"products": [product()]})
        demand = self.buy()
        original_result = demand["result_id"]
        self.decide("demand", demand, "correct", filters={"model": "iPhone 16 Pro", "condition": "靓机"}, quantity=7)
        current = self.demand()
        self.assertEqual(2, current["condition_version"])
        self.assertEqual(7, current["quantity"])
        self.assertEqual("16 Pro", current["filters"]["model"])
        old = self.runtime.buyer_result(original_result, "M01")
        self.assertTrue(old["changed"])
        self.assertEqual(2, old["latest_condition_version"])
        self.assertTrue(old["latest_link"])
        detail = self.runtime.detail("demand", demand["id"])
        self.assertIn(BUY, [event["content"]["text"] for batch in detail["source_batches"] for event in batch["events"]])
        audits = [entry for entry in self.state()["evidence"] if entry["name"] == "human_decision"]
        self.assertTrue(any(entry["data"]["operator"] == "operator" and entry["data"]["decision"]["reason"] for entry in audits))

    def test_split_merge_preserves_quantity_sources_and_checks_every_source_version(self):
        demand = self.buy()
        with self.assertRaises(ValueError):
            self.decide("demand", demand, "split", parts=[{"quantity": 1}, {"quantity": 3}])
        self.assertEqual([demand], self.state()["demands"])
        self.decide("demand", demand, "split", parts=[{"filters": {"color": "黑色"}, "quantity": 2},
                                                     {"filters": {"color": "白色"}, "quantity": 3}])
        parent = self.runtime.store.get("demand", demand["id"])
        self.assertEqual("split", parent["state"])
        children = [self.runtime.store.get("demand", identifier) for identifier in parent["split_children"]]
        self.assertEqual(5, sum(child["quantity"] for child in children))
        for child in children:
            self.assertEqual(demand["quota"], child["quota"])
            detail = self.runtime.detail("demand", child["id"])
            self.assertIn(BUY, [event["content"]["text"] for batch in detail["source_batches"] for event in batch["events"]])
        primary, other = children
        merge = {"demand_ids": [other["id"]], "filters": demand["filters"], "quantity": 5}
        for versions in ({}, {other["id"]: other["_version"] - 1}, {other["id"]: True}):
            with self.subTest(versions=versions), self.assertRaises((TradeConflict, ValueError)):
                self.decide("demand", primary, "merge", expected_versions=versions, **merge)
        without_quantity = {key: value for key, value in merge.items() if key != "quantity"}
        for changes in ({}, {"quantity": 6}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.decide("demand", primary, "merge", expected_versions={other["id"]: other["_version"]},
                            **without_quantity, **changes)
            self.assertEqual(children, [self.runtime.store.get("demand", child["id"]) for child in children])
        self.decide("demand", primary, "merge", expected_versions={other["id"]: other["_version"]}, **merge)
        merged = next(item for item in self.state()["demands"] if item.get("merged_from"))
        self.assertEqual(5, merged["quantity"])
        self.assertEqual({primary["id"], other["id"]}, set(merged["merged_from"]))
        self.assertTrue(all(self.runtime.store.get("demand", child["id"])["state"] == "merged" for child in children))
        self.assertTrue(self.runtime.detail("demand", merged["id"])["source_batches"])

    def test_scope_pauses_collect_inbound_and_resume_due_batches(self):
        for scope_type, scope_id in (("global", "all"), ("group", "G01"), ("account", "A01")):
            with self.subTest(scope_type=scope_type):
                self.runtime = WorkbenchRuntime(Path(self.temporary.name) / scope_type, initial_scenario="empty")
                self.control(scope_type, scope_id, True)
                self.send()
                self.runtime.advance(31)
                state = self.state()
                self.assertFalse(state["demands"])
                self.assertIn(BUY, [message["text"] for message in state["messages"]])
                self.assertEqual("waiting", state["batches"][0]["state"])
                self.assertFalse(self.runtime.sandbox.snapshot()["inbox"])
                self.control(scope_type, scope_id, False)
                self.assertEqual(5, self.demand()["quantity"])

    def test_overlapping_scopes_resume_only_when_every_constraint_is_clear(self):
        for scope_type, scope_id in (("global", "all"), ("group", "G01"), ("account", "A01")):
            self.control(scope_type, scope_id, True)
        self.send()
        self.runtime.advance(31)
        self.control("group", "G01", False)
        self.assertFalse(self.state()["demands"])
        self.control("account", "A01", False)
        self.assertFalse(self.state()["demands"])
        self.control("global", "all", False)
        self.assertEqual(5, self.demand()["quantity"])

    def test_matter_pause_preserves_matches_until_resume_uses_latest_catalog(self):
        self.runtime.catalog({"products": []})
        demand = self.buy()
        self.decide("demand", demand, "pause")
        paused = self.demand()
        inbox_count = len(self.runtime.sandbox.snapshot()["inbox"])
        self.runtime.catalog({"products": [product()]})
        self.runtime.advance(1801)
        self.assertTrue(self.demand()["human_paused"])
        self.assertEqual(paused["current_matches"], self.demand()["current_matches"])
        self.assertEqual(inbox_count, len(self.runtime.sandbox.snapshot()["inbox"]))
        self.decide("demand", self.demand(), "resume")
        self.assertFalse(self.demand()["human_paused"])
        self.assertTrue(self.demand()["current_matches"])

    def test_group_pause_does_not_block_shared_demand_in_another_authorized_group(self):
        self.runtime.catalog({"products": []})
        original = self.buy()
        self.control("group", "G01", True)
        second = self.send(group="G02", account="A02")
        self.runtime.advance(31)
        demands = self.state()["demands"]
        self.assertEqual(2, len(demands))
        by_group = {item["group_id"]: item for item in demands}
        self.assertEqual({"G01", "G02"}, set(by_group))
        current, other = by_group["G01"], by_group["G02"]
        self.assertEqual(original["id"], current["id"])
        self.assertEqual(original["source_batch_ids"], current["source_batch_ids"])
        self.assertEqual(original["filters"], current["filters"])
        self.assertEqual(original["condition_version"], current["condition_version"])
        self.assertEqual(5, current["quantity"])
        self.assertNotEqual(original["id"], other["id"])
        self.assertEqual("M01", other["merchant_id"])
        self.assertEqual("G02", other["conversation_id"])
        self.assertEqual([second["batch_id"]], other["source_batch_ids"])
        self.assertEqual(original["filters"], other["filters"])
        self.assertEqual(5, other["quantity"])
        sent = self.runtime.sandbox.snapshot()["inbox"]
        self.assertTrue(any(item["payload"]["conversation_id"] == "G02" for item in sent))
        paused_count = len([item for item in sent if item["payload"]["conversation_id"] == "G01"])
        self.runtime.catalog({"products": [product("P-G02", group="G02", seller="M04")]})
        self.runtime.advance(1801)
        matches = self.runtime.store.get("demand", other["id"])["current_matches"]
        self.assertEqual({"stock-P-G02"}, set(matches))
        self.assertEqual(3, matches["stock-P-G02"]["quantity"])
        self.assertEqual(original["current_matches"], self.runtime.store.get("demand", original["id"])["current_matches"])
        after = self.runtime.sandbox.snapshot()["inbox"]
        self.assertEqual(paused_count, len([item for item in after if item["payload"]["conversation_id"] == "G01"]))
        followups = [item for item in after[len(sent):] if item["payload"]["followup"]]
        self.assertTrue(followups)
        self.assertTrue(all(entry["demand_id"] == other["id"] for item in followups for entry in item["payload"]["entries"]))

    def test_policy_preview_is_read_only_and_save_retimes_unprocessed_batches(self):
        self.send()
        before = self.state()["policies"]
        preview = self.runtime.preview_policy({"expected_version": 1, "values": {"batch_seconds": 5}})
        self.assertEqual(before, self.state()["policies"])
        self.assertIn({"key": "batch_seconds", "before": 30, "after": 5}, preview["changes"])
        self.assertGreaterEqual(preview["affected_tasks"], 1)
        self.policies(batch_seconds=5)
        self.assertEqual(2, self.state()["policies"]["version"])
        self.runtime.advance(6)
        self.assertEqual(5, self.demand()["quantity"])
        self.assertTrue(self.state()["policies"]["history"])
        with self.assertRaises(TradeConflict):
            self.runtime.save_policy({"expected_version": 1, "values": {"batch_seconds": 10}, "reason": "旧页提交"}, ADMIN)
        self.assertEqual(5, self.state()["policies"]["values"]["batch_seconds"])

    def test_automation_off_keeps_inbound_until_policy_is_enabled(self):
        self.policies(automation_enabled=False)
        self.send()
        self.runtime.advance(31)
        self.assertFalse(self.state()["demands"])
        self.assertTrue(self.state()["messages"])
        self.policies(automation_enabled=True)
        self.assertEqual(5, self.demand()["quantity"])

    def test_policy_change_preserves_consumed_allowance_and_confirmed_history(self):
        self.policies(aggregate_seconds=1, followup_start_hour=0, followup_end_hour=24, unanswered_limit=5)
        self.runtime.catalog({"products": []})
        self.buy()
        self.runtime.catalog({"products": [product()]})
        self.runtime.advance(2)
        before = self.demand()
        self.assertEqual(1, sum(before["quota"].values()))
        confirmed = {action["action_key"] for action in self.message_actions() if action["state"] == "confirmed"}
        self.assertTrue(confirmed)
        sends = len(self.runtime.sandbox.snapshot()["inbox"])
        self.policies(followup_daily_limit=1)
        self.assertEqual(before["quota"], self.demand()["quota"])
        self.runtime.catalog({"products": {"upsert": [{"id": "P-A", "quantity": 2}]}})
        self.runtime.advance(2)
        self.assertEqual(1, sum(self.demand()["quota"].values()))
        self.assertEqual(sends, len(self.runtime.sandbox.snapshot()["inbox"]))
        self.assertTrue(all(self.runtime.store.action(identifier)["state"] == "confirmed" for identifier in confirmed))

    def test_unknown_receipt_cannot_be_retried_cancelled_or_falsified_by_inspection(self):
        self.runtime.catalog({"products": [], "faults": {"send": {"next": "unknown"}}})
        self.buy()
        action = next(item for item in self.message_actions() if item["state"] == "unknown")
        self.assertEqual(1, len(self.runtime.sandbox.snapshot()["inbox"]))
        for decision in ("retry", "cancel", "resume"):
            with self.subTest(decision=decision), self.assertRaises((TradeConflict, ValueError)):
                self.decide("action", action, decision, definitely_not_sent=True)
        self.runtime.catalog({"faults": {"inspect": "not_executed"}})
        self.runtime.inspect_action(action["action_key"], {"expected_version": action["_version"], "reason": "核对合成账本"}, OPERATOR)
        unknown = self.runtime.store.action(action["action_key"])
        self.assertEqual("unknown", unknown["state"])
        self.assertFalse(unknown["outcome"].get("definitely_not_sent", False))
        with self.assertRaises((TradeConflict, ValueError)):
            self.decide("action", unknown, "retry")
        self.runtime.catalog({"faults": {}})
        unknown = self.runtime.store.action(action["action_key"])
        self.runtime.inspect_action(action["action_key"], {"expected_version": unknown["_version"], "reason": "再次核对账本"}, OPERATOR)
        confirmed = self.runtime.store.action(action["action_key"])
        self.assertEqual("confirmed", confirmed["state"])
        with self.assertRaises((TradeConflict, ValueError)):
            self.decide("action", confirmed, "cancel")
        self.runtime.run()
        self.assertEqual(1, len(self.runtime.sandbox.snapshot()["inbox"]))

    def test_proven_nonexecution_allows_one_reviewed_retry_without_duplicate_effect(self):
        self.runtime.catalog({"products": [], "faults": {"send": {"next": "unknown", "apply": False}}})
        self.buy()
        action = next(item for item in self.message_actions() if item["state"] == "unknown")
        self.assertFalse(self.runtime.sandbox.snapshot()["inbox"])
        self.runtime.inspect_action(action["action_key"], {"expected_version": action["_version"], "reason": "核实确未执行"}, OPERATOR)
        inspected = self.runtime.store.action(action["action_key"])
        self.assertTrue(inspected["outcome"].get("definitely_not_sent", False))
        self.decide("action", inspected, "retry")
        self.runtime.run()
        self.assertEqual("confirmed", self.runtime.store.action(action["action_key"])["state"])
        self.assertEqual(1, len(self.runtime.sandbox.snapshot()["inbox"]))

    def test_buyer_reads_current_quantity_status_and_permissions_on_every_open(self):
        self.runtime.catalog({"products": [product(), product("P-G02", group="G02", seller="M04")]})
        demand = self.buy()
        result_id = demand["result_id"]
        limited = self.runtime.buyer_result(result_id, "M02")
        self.assertEqual(["P-A"], [item["id"] for item in limited["products"]])
        with self.assertRaises(PermissionError):
            self.runtime.buyer_goods("P-G02", "M02")
        with self.assertRaises(PermissionError):
            self.runtime.buyer_result(result_id, "unknown")
        self.runtime.catalog({"products": {"upsert": [{"id": "P-A", "quantity": 1}]}})
        self.assertEqual(1, self.runtime.buyer_goods("P-A", "M01")["product"]["quantity"])
        self.assertEqual(4, self.runtime.buyer_result(result_id, "M01")["quantity"])
        self.runtime.catalog({"products": {"upsert": [{"id": "P-A", "quantity": 0, "status": "sold"},
                                                     {"id": "P-G02", "status": "unlisted"}]}})
        self.assertFalse(self.runtime.buyer_result(result_id, "M01")["products"])
        self.assertEqual("sold", self.runtime.buyer_goods("P-A", "M01")["product"]["status"])
        self.assertEqual("unlisted", self.runtime.buyer_goods("P-G02", "M01")["product"]["status"])
        self.runtime.catalog({"permissions": {"M01": []}})
        with self.assertRaises(PermissionError):
            self.runtime.buyer_goods("P-A", "M01")

    def test_supplier_reference_partial_and_all_sales_refresh_the_live_catalog(self):
        self.runtime.catalog({"products": [product()]})
        reference = "http://example.local/goods/P-A"
        self.send("出货 iPhone 15 Pro 256G 黑色 靓机 报价2900元 3台 " + reference, sender="M03")
        self.runtime.advance(31)
        publications = self.state()["publications"]
        self.assertEqual(1, len(publications))
        self.assertEqual(["P-A"], publications[0]["product_ids"])
        self.buy()
        self.send("售出 1台", sender="M03")
        self.runtime.advance(31)
        self.assertEqual("partially_sold", self.state()["publications"][0]["state"])
        self.assertEqual(2, self.runtime.buyer_goods("P-A", "M01")["product"]["quantity"])
        self.send("全部售完", sender="M03")
        self.runtime.advance(31)
        self.assertEqual("sold", self.runtime.buyer_goods("P-A", "M01")["product"]["status"])
        self.assertFalse(self.runtime.buyer_result(self.demand()["result_id"], "M01")["products"])

    def test_buyer_updates_change_conditions_progress_and_end_result(self):
        demand = self.buy()
        self.send("修改求购 2800以内 4台")
        self.runtime.advance(31)
        current = self.demand()
        self.assertEqual(2800, current["filters"]["price_max"])
        self.assertEqual(4, current["quantity"])
        self.assertTrue(self.runtime.buyer_result(demand["result_id"], "M01")["changed"])
        self.send("部分完成 2台")
        self.runtime.advance(31)
        self.assertEqual(2, self.demand()["completed_quantity"])
        self.send("取消求购")
        self.runtime.advance(31)
        self.assertEqual("cancelled", self.demand()["state"])
        self.assertTrue(self.runtime.buyer_result(self.demand()["result_id"], "M01")["ended"])

    def test_reset_preserves_history_policy_controls_and_restart_keeps_active_run(self):
        demand = self.buy()
        self.policies(followup_daily_limit=3)
        self.runtime.directory_update("account", "A01", {"name": "演练接入账号"}, ADMIN)
        before = self.state()
        exported = self.runtime.export()
        self.assertIn(BUY, json.dumps(exported, ensure_ascii=False))
        self.control("group", "G01", True)
        scope_control = self.state()["controls"]
        old_store = self.runtime.store
        files = [path for path in self.directory.rglob("*.sqlite3") if path.is_file()]
        self.runtime.reset("empty", ADMIN)
        reset = self.state()
        self.assertNotEqual(before["run_id"], reset["run_id"])
        self.assertNotEqual(before["scope"], reset["scope"])
        self.assertFalse(reset["demands"])
        self.assertEqual(before["policies"], reset["policies"])
        self.assertEqual(scope_control, reset["controls"])
        self.assertTrue(any(account["id"] == "A01" and account["name"] == "演练接入账号"
                            for account in reset["directory"]["accounts"]))
        self.assertTrue(files)
        self.assertTrue(all(path.exists() for path in files))
        self.assertEqual(demand["quantity"], old_store.get("demand", demand["id"])["quantity"])
        self.send()
        self.runtime.advance(31)
        self.assertFalse(self.state()["demands"])
        restarted = WorkbenchRuntime(self.directory, initial_scenario="overview")
        self.assertEqual(reset["run_id"], restarted.snapshot(ADMIN)["run_id"])
        self.runtime = restarted
        self.control("group", "G01", False)
        self.assertEqual(5, self.demand()["quantity"])
        self.assertEqual(reset["policies"], self.state()["policies"])

    def test_invalid_simulation_parameters_are_rejected_without_partial_writes(self):
        before = self.state()
        for changes in ({"sender_id": "M06"}, {"group_id": "G03"}, {"account_id": "A02"},
                        {"state": "confirmed"}, {"receipt": {"state": "confirmed"}}):
            payload = {"text": BUY, "sender_id": "M01", "group_id": "G01", "account_id": "A01", **changes}
            with self.subTest(changes=changes), self.assertRaises((ValueError, PermissionError)):
                self.runtime.message(payload)
        for seconds in (-1, True, float("inf"), 32 * 86400):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                self.runtime.advance(seconds)
        with self.assertRaises(ValueError):
            self.runtime.catalog({"products": [], "permissions": {"M01": ["G03"]}})
        self.assertEqual(before["messages"], self.state()["messages"])
        self.assertEqual(before["products"], self.state()["products"])
        self.assertEqual(before["now"], self.state()["now"])

    def test_operator_can_rehearse_and_handle_matters_but_cannot_change_management(self):
        demand = self.buy()
        before = self.state()
        with self.assertRaises(PermissionError):
            self.runtime.control({"scope_type": "global", "scope_id": "all", "paused": True, "reason": "越权尝试"}, OPERATOR)
        with self.assertRaises(PermissionError):
            self.runtime.save_policy({"expected_version": 1, "values": {"batch_seconds": 1}, "reason": "越权尝试"}, OPERATOR)
        with self.assertRaises(PermissionError):
            self.runtime.directory_update("group", "G01", {"name": "越权改名"}, OPERATOR)
        self.assertEqual(before["controls"], self.state()["controls"])
        self.assertEqual(before["policies"], self.state()["policies"])
        self.assertEqual(before["directory"], self.state()["directory"])
        self.decide("demand", demand, "pause")
        self.assertTrue(self.demand()["human_paused"])
        self.runtime.reset("empty", OPERATOR)
        self.assertNotEqual(before["run_id"], self.state()["run_id"])
        self.assertFalse(self.state()["demands"])

    def test_old_result_latest_link_preserves_current_viewer_after_correction(self):
        demand = self.buy()
        original_result = demand["result_id"]
        self.decide("demand", demand, "correct", filters={"model": "iPhone 16 Pro", "condition": "靓机"})
        current = self.demand()
        response = self.runtime.buyer_result(original_result, "M02")
        self.assertTrue(response["changed"])
        self.assertEqual("M02", response["viewer_id"])
        latest = urlsplit(response["latest_link"])
        self.assertEqual({"viewer_id": ["M02"]}, parse_qs(latest.query))
        self.assertEqual("/results/" + current["result_id"], latest.path)
        refreshed = self.runtime.buyer_result(latest.path.removeprefix("/results/"), "M02")
        self.assertEqual("M02", refreshed["viewer_id"])
        self.assertFalse(refreshed["changed"])

    def test_explicit_merge_quantity_requires_known_remaining_sources_and_keeps_all_provenance(self):
        self.runtime.catalog({"products": []})
        first = self.buy()
        second_text = "求购 iPhone 15 Pro 256G 白色 靓机 3000以内 5台"
        self.send(second_text)
        self.runtime.advance(31)
        second = next(item for item in self.state()["demands"] if item["id"] != first["id"])
        partial_text = "部分完成 #" + first["id"] + " 2台"
        self.send(partial_text)
        self.runtime.advance(31)
        self.send("求购 iPhone 16 Pro 256G 靓机 4500以内")
        self.runtime.advance(31)
        first = self.runtime.store.get("demand", first["id"])
        second = self.runtime.store.get("demand", second["id"])
        uncounted = next(item for item in self.state()["demands"] if item["quantity"] is None)
        self.assertEqual(2, first["completed_quantity"])
        filters = {key: value for key, value in first["filters"].items() if key != "color"}
        before = self.state()["demands"]
        invalid = ((second["id"], second["_version"], 9), (uncounted["id"], uncounted["_version"], 5),
                   ("missing-source", 1, 5))
        for identifier, version, quantity in invalid:
            with self.subTest(source=identifier, quantity=quantity), self.assertRaises(ValueError):
                self.decide("demand", first, "merge", demand_ids=[identifier], expected_versions={identifier: version},
                            filters=filters, quantity=quantity)
            self.assertEqual(before, self.state()["demands"])
        merged = self.decide("demand", first, "merge", demand_ids=[second["id"]],
                             expected_versions={second["id"]: second["_version"]}, filters=filters, quantity=5)
        self.assertEqual(5, merged["quantity"])
        self.assertEqual(0, merged["completed_quantity"])
        self.assertEqual({first["id"], second["id"]}, set(merged["merged_from"]))
        self.assertEqual(set(first["source_batch_ids"]) | set(second["source_batch_ids"]), set(merged["source_batch_ids"]))
        detail = self.runtime.detail("demand", merged["id"])
        sources = {event["content"]["text"] for batch in detail["source_batches"] for event in batch["events"]}
        self.assertTrue({BUY, second_text, partial_text}.issubset(sources))
        self.assertEqual("active", self.runtime.store.get("demand", uncounted["id"])["state"])
        self.assertTrue(all(self.runtime.store.get("demand", source["id"])["state"] == "merged" for source in (first, second)))

    def test_all_scenes_reset_into_recorded_steps_and_empty_retains_management(self):
        self.policies(followup_daily_limit=3)
        self.runtime.directory_update("account", "A01", {"name": "场景验收接入账号"}, ADMIN)
        self.control("group", "G01", False)
        management = self.state()
        scenarios = {scenario["id"]: scenario for scenario in management["scenarios"]}
        run_ids = {management["run_id"]}
        for scenario_id in ("overview", "matching", "changes", "review", "control", "empty"):
            with self.subTest(scenario=scenario_id):
                self.runtime.reset(scenario_id, OPERATOR)
                state = self.state()
                self.assertNotIn(state["run_id"], run_ids)
                run_ids.add(state["run_id"])
                self.assertEqual(management["policies"], state["policies"])
                self.assertEqual(management["controls"], state["controls"])
                self.assertEqual(management["directory"], state["directory"])
                inbound = [message for message in state["messages"] if message["direction"] == "in"]
                steps = scenarios[scenario_id]["steps"]
                self.assertEqual(len(steps), len(inbound))
                self.assertCountEqual([(step["text"], step["sender_id"], step["group_id"], step["account_id"]) for step in steps],
                                      [(message["text"], message["sender_id"], message["group_id"], message["account_id"]) for message in inbound])
                evidence_events = {entry["data"].get("event_id") for entry in state["evidence"]
                                   if entry["name"] == "message_received"}
                self.assertTrue({message["id"] for message in inbound}.issubset(evidence_events))
                if scenario_id == "changes":
                    self.assertEqual(1, len(state["demands"]))
                    self.assertEqual("completed", state["demands"][0]["state"])
                    self.assertEqual(2, state["demands"][0]["completed_quantity"])
                    self.assertTrue(state["publications"])
                    self.assertTrue(all(item["state"] == "sold" for item in state["publications"]))
                    goods = self.runtime.buyer_goods("P01", "M01")["product"]
                    self.assertEqual("sold", goods["status"])
                    self.assertEqual(0, goods["quantity"])
                    self.assertTrue(self.runtime.buyer_result(state["demands"][0]["result_id"], "M01")["ended"])
                if scenario_id == "empty":
                    self.assertFalse(state["messages"])
                    self.assertFalse(state["demands"])
                    self.assertFalse(state["publications"])


if __name__ == "__main__":
    unittest.main()
