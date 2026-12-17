"""离线验收：工作台群邀请同步（自动拉人数据底座）配置、权限与调度结果。"""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from middle_platform.store import TradeConflict
from middle_platform.workbench_runtime import WorkbenchRuntime


ADMIN = {"id": "admin", "name": "管理员", "role": "admin"}
OPERATOR = {"id": "operator", "name": "运营", "role": "operator"}
ACCOUNT = {"name": "本机汪威", "base_url": "http://127.0.0.1:8060/api/client/ExecCommand",
           "client_id": 2, "binding_user_id": "1688856455833132", "enabled": True}


class GroupInviteSyncWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        for target in ("urllib.request.urlopen", "urllib.request.build_opener"):
            blocker = patch(target, side_effect=AssertionError("offline acceptance attempted a network call"))
            blocker.start()
            self.addCleanup(blocker.stop)
        self.runtime = WorkbenchRuntime(Path(self.temporary.name) / "workbench",
                                        initial_scenario="empty")
        self.addCleanup(self.runtime.close)

    def save(self, **overrides):
        payload = {"enabled": False, "interval_minutes": 30, "weibang_cookie": "cookie=abc",
                   "accounts": [ACCOUNT], "expected_version": 1, "reason": "离线验收"}
        payload.update(overrides)
        return self.runtime.save_group_invite_sync_config(payload, ADMIN)

    def test_snapshot_defaults_disabled(self):
        snapshot = self.runtime.group_invite_sync_snapshot(OPERATOR)
        self.assertEqual(snapshot["version"], 1)
        self.assertIs(snapshot["values"]["enabled"], False)
        self.assertEqual(snapshot["values"]["weibang_cookie"], "")
        self.assertFalse(snapshot["cookie_set"])
        self.assertIsNone(snapshot["next_run_at"])
        self.assertFalse(snapshot["running"])

    def test_save_roundtrip_masks_cookie(self):
        snapshot = self.save()
        self.assertEqual(snapshot["version"], 2)
        self.assertIs(snapshot["values"]["enabled"], False)
        self.assertEqual(snapshot["values"]["accounts"][0]["name"], "本机汪威")
        self.assertEqual(snapshot["values"]["accounts"][0]["weiling_timeout_seconds"], 5)
        self.assertTrue(snapshot["cookie_set"])
        self.assertEqual(snapshot["values"]["weibang_cookie"], "")
        self.assertTrue(snapshot["cookie_masked"])
        self.assertEqual(len(snapshot["history"]), 1)
        self.assertNotIn("cookie=abc", json.dumps(snapshot["history"], ensure_ascii=False))

    def test_tag_contacts_requires_same_preview_and_never_enables_invites(self):
        from integrations.group_invite_sync import tag_contacts

        self.save()
        payload = {"action": "preview", "tags": ["合成标签"], "accounts": {ACCOUNT["binding_user_id"]: ""},
                   "target": "https://demo.feishu.cn/base/BB?table=tblAA", "expected_version": 2}
        with self.assertRaises(ValueError):
            self.runtime.run_tag_sync(payload, ADMIN)
        self.runtime.synthetic = False
        with self.assertRaises(PermissionError):
            self.runtime.run_tag_sync(payload, OPERATOR)
        with self.assertRaises(TradeConflict):
            self.runtime.run_tag_sync({**payload, "action": "write"}, ADMIN)
        with patch.object(tag_contacts, "execute", return_value=({"rows": 3}, "revision")) as execute:
            job = self.runtime.run_tag_sync(payload, ADMIN)
            self.runtime._tag_sync_thread.join(timeout=3)
            preview = self.runtime.group_invite_sync_snapshot(ADMIN)["tag_sync"]
            self.assertTrue(preview["ok"])
            self.assertFalse(preview["running"])
            self.assertIsNone(self.runtime.group_invite_sync_snapshot(OPERATOR)["tag_sync"])
            self.assertIsNone(execute.call_args.args[2])
            self.assertNotIn("cookie=abc", json.dumps(preview))
            write = {**payload, "action": "write", "preview_id": job["id"]}
            with self.assertRaises(TradeConflict):
                self.runtime.run_tag_sync({**write, "tags": ["另一标签"]}, ADMIN)
            with self.assertRaises(TradeConflict):
                self.runtime.run_tag_sync(write, {**ADMIN, "id": "second"})
            with self.assertRaises(TradeConflict):
                self.runtime.run_tag_sync({**write, "expected_version": 1}, ADMIN)
            self.runtime.run_tag_sync(write, ADMIN)
            self.runtime._tag_sync_thread.join(timeout=3)
            self.assertEqual(execute.call_args.args[2], "revision")
            with self.assertRaises(TradeConflict):
                self.runtime.run_tag_sync(write, ADMIN)
        self.assertFalse(self.runtime.group_invite_sync_snapshot(ADMIN)["values"]["enabled"])
        self.assertFalse(self.runtime.group_invite_snapshot(ADMIN)["values"]["enabled"])

    def test_tag_contacts_passes_configured_doris_reader(self):
        from integrations.group_invite_sync import tag_contacts

        self.save()
        self.runtime.synthetic = False
        reader = lambda: {"logins": [], "applications": []}
        self.runtime.tag_signup_reader = reader
        payload = {"action": "preview", "tags": ["合成标签"], "accounts": {ACCOUNT["binding_user_id"]: ""},
                   "target": "https://demo.feishu.cn/base/BB?table=tblAA", "expected_version": 2}
        with patch.object(tag_contacts, "execute", return_value=({"rows": 0}, None)) as execute:
            self.runtime.run_tag_sync(payload, ADMIN)
            self.runtime._tag_sync_thread.join(timeout=3)
        self.assertIs(execute.call_args.kwargs["signup_reader"], reader)

    def test_tag_advisor_ids_persist_only_after_success_and_are_scoped_by_table(self):
        from integrations.group_invite_sync import tag_contacts

        self.save()
        self.runtime.synthetic = False
        binding = ACCOUNT["binding_user_id"]
        payload = {"action": "preview", "tags": ["合成标签"], "accounts": {binding: "旧名称"},
                   "target": "https://demo.feishu.cn/base/BB?table=tblAA", "expected_version": 2}
        seen = []

        def execute(values, request, revision, *, advisor_links):
            seen.append(dict(advisor_links))
            advisor_links["wb-7"] = binding
            if revision and len(seen) == 2:
                raise tag_contacts.SyncError("飞书回读失败")
            return {"rows": 1}, None if revision else "reviewed"

        with patch.object(tag_contacts, "execute", side_effect=execute):
            for _ in range(2):
                preview = self.runtime.run_tag_sync(payload, ADMIN)
                self.runtime._tag_sync_thread.join(timeout=3)
                self.assertIsNone(self.runtime.management.get("tag_advisors", "tblAA"))
                self.runtime.run_tag_sync({**payload, "action": "write", "preview_id": preview["id"]}, ADMIN)
                self.runtime._tag_sync_thread.join(timeout=3)
            self.assertEqual(self.runtime.management.get("tag_advisors", "tblAA")["links"], {"wb-7": binding})
            for table_id in ("tblAA", "tblBB"):
                self.runtime.run_tag_sync({**payload, "target": f"https://demo.feishu.cn/base/BB?table={table_id}"}, ADMIN)
                self.runtime._tag_sync_thread.join(timeout=3)
            self.assertEqual(seen, [{}, {}, {}, {}, {"wb-7": binding}, {}])

    def start_signup_schedule(self):
        self.save()
        self.runtime.synthetic = False
        payload = {"action": "preview", "tags": ["合成标签"], "accounts": {ACCOUNT["binding_user_id"]: ""},
                   "target": "https://demo.feishu.cn/base/BB?table=tblAA", "expected_version": 2, "schedule_version": 0}
        with self.assertRaises(ValueError):
            self.runtime.run_tag_sync({**payload, "interval_minutes": 4}, ADMIN)
        preview = self.runtime.run_tag_sync(payload, ADMIN)
        self.runtime._tag_sync_thread.join(timeout=3)
        enable = {**payload, "action": "enable", "preview_id": preview["id"]}
        with self.assertRaises(TradeConflict):
            self.runtime.run_tag_sync({**enable, "interval_minutes": 60}, ADMIN)
        self.runtime.run_tag_sync(enable, ADMIN)
        self.runtime._tag_sync_thread.join(timeout=3)
        return self.runtime.group_invite_sync_snapshot(ADMIN)["tag_schedule"]

    def test_signup_schedule_retries_and_remains_independent_of_invites(self):
        from integrations.group_invite_sync import tag_contacts

        with patch.object(tag_contacts, "execute", side_effect=[({"rows": 2}, "reviewed"), ({"rows": 2}, None),
                                                              tag_contacts.SyncError("微伴暂不可用"), ({"rows": 3}, None)]) as execute:
            schedule = self.start_signup_schedule()
            self.assertIsNone(self.runtime.group_invite_sync_snapshot(OPERATOR)["tag_schedule"])
            self.assertEqual(execute.call_args.args[2], "reviewed")
            self.assertTrue(schedule["enabled"])
            self.assertEqual(schedule["version"], 1)
            self.assertEqual(schedule["next_run_at"], schedule["last_success_at"] + 1800)
            self.assertTrue(self.runtime._tag_timer.is_alive())
            self.runtime._run_due_tag_sync(0)
            self.assertEqual(execute.call_count, 2)
            schedule["next_run_at"] = time.time() - 1
            self.runtime.management.put("tag_contacts", "schedule", schedule)
            self.runtime._run_due_tag_sync(1)
            self.runtime._tag_sync_thread.join(timeout=3)
            failed = self.runtime._tag_schedule_config()
            self.assertEqual(execute.call_args.kwargs, {"scheduled": True, "advisor_links": {}})
            self.assertEqual(failed["last_run"]["error"], "微伴暂不可用")
            self.assertEqual(failed["last_success_at"], schedule["last_success_at"])
            self.assertEqual(failed["next_run_at"], failed["last_run"]["finished_at"] + 1800)
            self.runtime.run_tag_sync({"action": "run", "expected_version": 2, "schedule_version": 1}, ADMIN)
            self.runtime._tag_sync_thread.join(timeout=3)
            self.assertEqual(self.runtime._tag_schedule_config()["last_run"]["stats"], {"rows": 3})
            with self.assertRaises(TradeConflict):
                self.runtime.run_tag_sync({"action": "pause", "schedule_version": 0}, ADMIN)
            self.runtime.run_tag_sync({"action": "pause", "schedule_version": 1}, ADMIN)
            self.runtime._run_due_tag_sync(1)
            self.assertEqual(execute.call_count, 4)
            self.assertFalse(self.runtime._tag_schedule_config()["enabled"])
            self.assertIsNone(self.runtime._tag_schedule_config()["next_run_at"])
            self.assertFalse(self.runtime.group_invite_sync_snapshot(ADMIN)["values"]["enabled"])
            self.assertFalse(self.runtime.group_invite_snapshot(ADMIN)["values"]["enabled"])

    def test_signup_schedule_first_write_failure_never_arms_timer(self):
        from integrations.group_invite_sync import tag_contacts

        with patch.object(tag_contacts, "execute", side_effect=[({}, "reviewed"), tag_contacts.SyncError("飞书回读失败")]):
            schedule = self.start_signup_schedule()
        self.assertFalse(schedule["enabled"])
        self.assertIsNone(schedule["next_run_at"])
        self.assertIsNone(getattr(self.runtime, "_tag_timer", None))
        self.assertEqual(self.runtime.group_invite_sync_snapshot(ADMIN)["tag_sync"]["error"], "飞书回读失败")

    def test_signup_pause_during_running_job_does_not_restart_timer(self):
        from integrations.group_invite_sync import tag_contacts

        unblock = threading.Event()
        with patch.object(tag_contacts, "execute", return_value=({}, "reviewed")) as execute:
            self.start_signup_schedule()
            execute.side_effect = lambda *args, **kwargs: ({"rows": 1}, None) if unblock.wait(3) else None
            run = {"action": "run", "schedule_version": 1, "expected_version": 2}
            self.runtime.run_tag_sync(run, ADMIN)
            try:
                with self.assertRaises(TradeConflict):
                    self.runtime.run_tag_sync(run, ADMIN)
                self.runtime.run_tag_sync({"action": "pause", "schedule_version": 1}, ADMIN)
            finally:
                unblock.set()
            self.runtime._tag_sync_thread.join(timeout=3)
            paused = self.runtime._tag_schedule_config()
            self.assertFalse(paused["enabled"])
            self.assertIsNone(paused["next_run_at"])
            self.assertEqual(paused["last_run"]["stats"], {"rows": 1})

    def test_save_empty_cookie_keeps_previous(self):
        self.save()
        snapshot = self.runtime.save_group_invite_sync_config(
            {"enabled": False, "interval_minutes": 30, "weibang_cookie": "",
             "accounts": [ACCOUNT], "expected_version": 2, "reason": "保持 Cookie"},
            ADMIN)
        self.assertTrue(snapshot["cookie_set"])

    def test_save_conflict_requires_current_version(self):
        self.save()
        with self.assertRaises(TradeConflict):
            self.runtime.save_group_invite_sync_config(
                {"enabled": False, "interval_minutes": 30, "weibang_cookie": "",
                 "accounts": [ACCOUNT], "expected_version": 1, "reason": "旧版本"},
                ADMIN)

    def test_save_rejects_invalid_interval(self):
        with self.assertRaises(ValueError):
            self.save(interval_minutes=2)
        with self.assertRaises(ValueError):
            self.save(interval_minutes="30")

    def test_save_rejects_invalid_account(self):
        with self.assertRaises(ValueError):
            self.save(accounts=[{**ACCOUNT, "base_url": "http://127.0.0.1:8060/other"}])
        with self.assertRaises(ValueError):
            self.save(accounts=[{**ACCOUNT, "client_id": 0}])

    def test_operator_cannot_save(self):
        with self.assertRaises(PermissionError):
            self.runtime.save_group_invite_sync_config(
                {"enabled": False, "interval_minutes": 30, "weibang_cookie": "",
                 "accounts": [ACCOUNT], "expected_version": 1, "reason": "越权"},
                OPERATOR)

    def test_run_now_requires_enabled_and_cookie(self):
        with self.assertRaises(ValueError):
            self.runtime.run_group_invite_sync_now({}, ADMIN)
        self.save(enabled=True, weibang_cookie="")
        with self.assertRaises(ValueError):
            self.runtime.run_group_invite_sync_now({}, ADMIN)
        self.runtime.save_group_invite_sync_config(
            {"enabled": True, "interval_minutes": 30, "weibang_cookie": "cookie=def",
             "accounts": [ACCOUNT], "expected_version": 2, "reason": "补 Cookie"},
            ADMIN)
        accepted = self.runtime.run_group_invite_sync_now({}, ADMIN)
        self.assertTrue(accepted["accepted"])

    def test_manual_run_records_failure_offline(self):
        with patch.object(self.runtime, "_group_invite_sync_next_run_at", return_value=None):
            self.save(enabled=True)
            self.runtime._run_group_invite_sync("离线验收")
            snapshot = self.runtime.group_invite_sync_snapshot(ADMIN)
        self.assertIsNotNone(snapshot["last_run"])
        self.assertFalse(snapshot["last_run"]["ok"])
        self.assertTrue(snapshot["last_run"]["error"])
        self.assertEqual(snapshot["last_run"]["trigger"], "离线验收")

    def test_next_run_at_follows_interval(self):
        self.save(enabled=True)
        snapshot = self.runtime.group_invite_sync_snapshot(ADMIN)
        self.assertIsNotNone(snapshot["next_run_at"])

    def test_test_account_returns_offline_failure(self):
        result = self.runtime.test_group_invite_sync_account(ACCOUNT, OPERATOR)
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"])

    def test_invite_snapshot_defaults_disabled(self):
        snapshot = self.runtime.group_invite_snapshot(OPERATOR)
        self.assertEqual(snapshot["version"], 1)
        self.assertEqual(snapshot["values"],
                         {"enabled": False, "interval_minutes": 60,
                          "run_limit": 20, "daily_limit": 100})
        self.assertEqual(snapshot["daily"]["attempts"], 0)
        self.assertEqual(snapshot["daily"]["remaining"], 100)
        self.assertFalse(snapshot["running"])
        self.assertIsNone(snapshot["next_run_at"])

    def test_invite_save_roundtrip_conflict_and_permissions(self):
        snapshot = self.runtime.save_group_invite_config(
            {"enabled": True, "interval_minutes": 90, "run_limit": 15, "daily_limit": 200,
             "expected_version": 1, "reason": "离线验收"}, ADMIN)
        self.assertEqual(snapshot["version"], 2)
        self.assertTrue(snapshot["values"]["enabled"])
        self.assertEqual(snapshot["values"]["interval_minutes"], 90)
        self.assertEqual(snapshot["values"]["run_limit"], 15)
        self.assertEqual(snapshot["values"]["daily_limit"], 200)
        self.assertEqual(len(snapshot["history"]), 1)
        self.assertIsNotNone(snapshot["next_run_at"])
        self.assertAlmostEqual(snapshot["next_run_at"], time.time() + 90 * 60, delta=10)
        with self.assertRaises(TradeConflict):
            self.runtime.save_group_invite_config(
                {"enabled": False, "interval_minutes": 90, "run_limit": 15, "daily_limit": 200,
                 "expected_version": 1, "reason": "旧版本"}, ADMIN)
        with self.assertRaises(PermissionError):
            self.runtime.save_group_invite_config(
                {"enabled": False, "interval_minutes": 90, "run_limit": 15, "daily_limit": 200,
                 "expected_version": 2, "reason": "越权"}, OPERATOR)

    def test_invite_save_rejects_invalid_limits(self):
        with self.assertRaises(ValueError):
            self.runtime.save_group_invite_config(
                {"enabled": False, "interval_minutes": 4, "run_limit": 20, "daily_limit": 100,
                 "expected_version": 1, "reason": "无效间隔"}, ADMIN)
        with self.assertRaises(ValueError):
            self.runtime.save_group_invite_config(
                {"enabled": False, "interval_minutes": 1441, "run_limit": 20, "daily_limit": 100,
                 "expected_version": 1, "reason": "无效间隔"}, ADMIN)
        with self.assertRaises(ValueError):
            self.runtime.save_group_invite_config(
                {"enabled": False, "run_limit": 0, "daily_limit": 100,
                 "expected_version": 1, "reason": "无效单次"}, ADMIN)
        with self.assertRaises(ValueError):
            self.runtime.save_group_invite_config(
                {"enabled": False, "run_limit": 20, "daily_limit": 1001,
                 "expected_version": 1, "reason": "无效每日"}, ADMIN)

    def test_invite_real_run_requires_enabled_and_accounts(self):
        with self.assertRaises(ValueError):
            self.runtime.run_group_invite_now({}, ADMIN)
        self.runtime.save_group_invite_config(
            {"enabled": True, "interval_minutes": 30, "run_limit": 20, "daily_limit": 100,
             "expected_version": 1, "reason": "开启"}, ADMIN)
        with self.assertRaises(ValueError):
            self.runtime.run_group_invite_now({}, ADMIN)

    def test_invite_run_records_daily_counter_and_passes_remaining(self):
        from middle_platform import group_invite_sync

        with patch.object(group_invite_sync, "execute_invite",
                          return_value=({"invite_calls": 3, "updated": 3}, [])) as execute:
            self.runtime._run_group_invite("离线验收")
            self.assertEqual(execute.call_args.kwargs["max_daily_remaining"], 100)
        snapshot = self.runtime.group_invite_snapshot(ADMIN)
        self.assertTrue(snapshot["last_run"]["ok"])
        self.assertEqual(snapshot["last_run"]["stats"]["invite_calls"], 3)
        self.assertEqual(snapshot["daily"]["attempts"], 3)
        self.assertEqual(snapshot["daily"]["remaining"], 97)
        self.assertIsNone(snapshot["next_run_at"])
        with patch.object(group_invite_sync, "execute_invite",
                          return_value=({"invite_calls": 0, "updated": 0}, [])) as execute:
            self.runtime._run_group_invite("离线验收")
            self.assertEqual(execute.call_args.kwargs["max_daily_remaining"], 97)

    def test_invite_dry_run_does_not_count_daily(self):
        from middle_platform import group_invite_sync

        with patch.object(group_invite_sync, "execute_invite",
                          return_value=({"invite_calls": 5, "updated": 0}, [])) as execute:
            self.runtime._run_group_invite("离线验收", dry_run=True)
            self.assertEqual(execute.call_args.kwargs["dry_run"], True)
        snapshot = self.runtime.group_invite_snapshot(ADMIN)
        self.assertTrue(snapshot["last_run"]["dry_run"])
        self.assertEqual(snapshot["daily"]["attempts"], 0)

    def test_invite_scheduled_trigger_records_and_advances_next_run(self):
        from middle_platform import group_invite_sync

        self.runtime.save_group_invite_config(
            {"enabled": True, "interval_minutes": 60, "run_limit": 20, "daily_limit": 100,
             "expected_version": 1, "reason": "开启定时"}, ADMIN)
        with patch.object(group_invite_sync, "execute_invite",
                          return_value=({"invite_calls": 1, "updated": 1}, [])):
            self.runtime._run_group_invite("定时触发")
        snapshot = self.runtime.group_invite_snapshot(ADMIN)
        self.assertEqual(snapshot["last_run"]["trigger"], "定时触发")
        expected = float(snapshot["last_run"]["finished_at"]) + 60 * 60
        self.assertAlmostEqual(snapshot["next_run_at"], expected, delta=10)


class GroupInviteSyncApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        for target in ("urllib.request.urlopen", "urllib.request.build_opener"):
            blocker = patch(target, side_effect=AssertionError("offline acceptance attempted a network call"))
            blocker.start()
            self.addCleanup(blocker.stop)
        from middle_platform import workbench_api

        accounts = {"admin": {"password": "demo-admin", "role": "admin"},
                    "operator": {"password": "demo-operator", "role": "operator"}}
        application = workbench_api.create_app(Path(self.temporary.name) / "workbench",
                                               users=accounts, initial_scenario="empty")
        application.config["TESTING"] = True
        self.runtime = application.extensions["workbench_runtime"]
        self.addCleanup(self.runtime.close)
        self.client = application.test_client()
        self.accounts = accounts

    def login(self, username="admin"):
        response = self.client.post("/api/session", json={
            "username": username, "password": self.accounts[username]["password"]})
        self.assertEqual(response.status_code, 200)
        return {"X-CSRF-Token": response.json["csrf"]}

    def test_snapshot_requires_login(self):
        self.assertEqual(self.client.get("/api/workbench/group-invite-sync").status_code, 401)

    def test_snapshot_readable_by_operator(self):
        headers = self.login("operator")
        response = self.client.get("/api/workbench/group-invite-sync", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["version"], 1)
        self.assertIs(response.json["values"]["enabled"], False)

    def test_operator_cannot_save(self):
        headers = self.login("operator")
        response = self.client.put("/api/workbench/group-invite-sync/settings", json={
            "enabled": False, "interval_minutes": 30, "weibang_cookie": "",
            "accounts": [], "expected_version": 1, "reason": "越权"}, headers=headers)
        self.assertEqual(response.status_code, 403)

    def test_save_validates_payload(self):
        headers = self.login()
        response = self.client.put("/api/workbench/group-invite-sync/settings", json={
            "enabled": False, "interval_minutes": 1, "weibang_cookie": "",
            "accounts": [], "expected_version": 1, "reason": "非法间隔"}, headers=headers)
        self.assertEqual(response.status_code, 400)

    def test_save_and_read_roundtrip(self):
        headers = self.login()
        response = self.client.put("/api/workbench/group-invite-sync/settings", json={
            "enabled": False, "interval_minutes": 30, "weibang_cookie": "cookie=xyz",
            "accounts": [ACCOUNT], "expected_version": 1, "reason": "离线验收"}, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["version"], 2)
        self.assertTrue(response.json["cookie_set"])
        self.assertEqual(response.json["values"]["weibang_cookie"], "")

    def test_run_requires_enabled_configuration(self):
        headers = self.login()
        response = self.client.post("/api/workbench/group-invite-sync/run", json={}, headers=headers)
        self.assertEqual(response.status_code, 400)

    def test_test_account_endpoint_returns_offline_result(self):
        headers = self.login("operator")
        response = self.client.post("/api/workbench/group-invite-sync/test-account", json=ACCOUNT,
                                    headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json["ok"])

    def test_invite_snapshot_readable_by_operator(self):
        headers = self.login("operator")
        response = self.client.get("/api/workbench/group-invite", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["version"], 1)
        self.assertIs(response.json["values"]["enabled"], False)

    def test_invite_operator_cannot_save(self):
        headers = self.login("operator")
        response = self.client.put("/api/workbench/group-invite/settings", json={
            "enabled": False, "run_limit": 20, "daily_limit": 100,
            "expected_version": 1, "reason": "越权"}, headers=headers)
        self.assertEqual(response.status_code, 403)

    def test_invite_save_validates_payload(self):
        headers = self.login()
        response = self.client.put("/api/workbench/group-invite/settings", json={
            "enabled": False, "run_limit": 0, "daily_limit": 100,
            "expected_version": 1, "reason": "非法单次"}, headers=headers)
        self.assertEqual(response.status_code, 400)

    def test_invite_save_and_read_roundtrip(self):
        headers = self.login()
        response = self.client.put("/api/workbench/group-invite/settings", json={
            "enabled": True, "run_limit": 15, "daily_limit": 200,
            "expected_version": 1, "reason": "离线验收"}, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["version"], 2)
        self.assertTrue(response.json["values"]["enabled"])
        self.assertEqual(response.json["values"]["run_limit"], 15)
        self.assertEqual(response.json["daily"]["remaining"], 200)

    def test_invite_run_requires_enabled_configuration(self):
        headers = self.login()
        response = self.client.post("/api/workbench/group-invite/run", json={}, headers=headers)
        self.assertEqual(response.status_code, 400)


class GroupInviteSyncRemoteProxyTests(unittest.TestCase):
    """connected 模式远程代理：前端四个路由直通后端桥接的接线。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        from middle_platform.workbench_remote import WorkbenchRemoteRuntime

        self.runtime = WorkbenchRemoteRuntime(Path(self.temporary.name) / "remote",
                                              base_url="http://127.0.0.1:19484",
                                              username="pilot-operator",
                                              password_file=str(Path(self.temporary.name) / "operator.key"))
        self.calls = []

        def record(method, path, payload=None, *, headers=None, object_path=False):
            self.calls.append((method, path, payload))
            return {"ok": True, "method": method, "path": path}

        patcher = patch.object(self.runtime, "_request", side_effect=record)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_snapshot_proxies_get_with_operator_query(self):
        result = self.runtime.group_invite_sync_snapshot(OPERATOR)
        self.assertTrue(result["ok"])
        method, path, payload = self.calls[0]
        self.assertEqual(method, "GET")
        self.assertIn("/group-invite-sync?", path)
        self.assertIn("operator_role=operator", path)

    def test_save_proxies_admin_payload(self):
        payload = {"enabled": False, "expected_version": 1, "reason": "验收"}
        self.runtime.save_group_invite_sync_config(payload, ADMIN)
        method, path, sent = self.calls[0]
        self.assertEqual((method, path), ("PUT", "/group-invite-sync/settings"))
        self.assertEqual(sent["_operator"]["role"], "admin")

    def test_operator_cannot_save_or_run(self):
        with self.assertRaises(PermissionError):
            self.runtime.save_group_invite_sync_config({}, OPERATOR)
        with self.assertRaises(PermissionError):
            self.runtime.run_group_invite_sync_now({}, OPERATOR)

    def test_test_account_proxies_operator(self):
        self.runtime.test_group_invite_sync_account(ACCOUNT, OPERATOR)
        method, path, sent = self.calls[0]
        self.assertEqual((method, path), ("POST", "/group-invite-sync/test-account"))
        self.assertEqual(sent["_operator"]["role"], "operator")

    def test_run_proxies_admin(self):
        self.runtime.run_group_invite_sync_now({}, ADMIN)
        method, path, sent = self.calls[0]
        self.assertEqual((method, path), ("POST", "/group-invite-sync/run"))
        self.assertEqual(sent["_operator"]["role"], "admin")

    def test_tag_sync_proxies_only_admin(self):
        with self.assertRaises(PermissionError):
            self.runtime.run_tag_sync({}, OPERATOR)
        self.runtime.run_tag_sync({"action": "preview"}, ADMIN)
        method, path, sent = self.calls[0]
        self.assertEqual((method, path), ("POST", "/group-invite-sync/tag-contacts"))
        self.assertEqual(sent["_operator"]["role"], "admin")
        self.assertEqual(sent["action"], "preview")

    def test_invite_snapshot_proxies_get_with_operator_query(self):
        result = self.runtime.group_invite_snapshot(OPERATOR)
        self.assertTrue(result["ok"])
        method, path, payload = self.calls[0]
        self.assertEqual(method, "GET")
        self.assertIn("/group-invite?", path)
        self.assertIn("operator_role=operator", path)

    def test_invite_save_proxies_admin_payload(self):
        payload = {"enabled": True, "expected_version": 1, "reason": "验收"}
        self.runtime.save_group_invite_config(payload, ADMIN)
        method, path, sent = self.calls[0]
        self.assertEqual((method, path), ("PUT", "/group-invite/settings"))
        self.assertEqual(sent["_operator"]["role"], "admin")

    def test_invite_operator_cannot_save_or_run(self):
        with self.assertRaises(PermissionError):
            self.runtime.save_group_invite_config({}, OPERATOR)
        with self.assertRaises(PermissionError):
            self.runtime.run_group_invite_now({}, OPERATOR)

    def test_invite_run_proxies_admin(self):
        self.runtime.run_group_invite_now({}, ADMIN)
        method, path, sent = self.calls[0]
        self.assertEqual((method, path), ("POST", "/group-invite/run"))
        self.assertEqual(sent["_operator"]["role"], "admin")


class GroupInviteSyncConnectedApiTests(unittest.TestCase):
    """connected 模式下前端路由不再 501，而是转发到连接的远程运行时。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        for target in ("urllib.request.urlopen", "urllib.request.build_opener"):
            blocker = patch(target, side_effect=AssertionError("offline acceptance attempted a network call"))
            blocker.start()
            self.addCleanup(blocker.stop)
        from middle_platform import workbench_api

        self.stub = _ConnectedRuntimeStub()
        accounts = {"admin": {"password": "demo-admin", "role": "admin"},
                    "operator": {"password": "demo-operator", "role": "operator"}}
        application = workbench_api.create_app(Path(self.temporary.name) / "workbench",
                                               users=accounts, initial_scenario="empty",
                                               mode="connected", runtime=self.stub)
        application.config["TESTING"] = True
        self.client = application.test_client()
        self.accounts = accounts

    def login(self, username="admin"):
        response = self.client.post("/api/session", json={
            "username": username, "password": self.accounts[username]["password"]})
        self.assertEqual(response.status_code, 200)
        return {"X-CSRF-Token": response.json["csrf"]}

    def test_snapshot_reaches_connected_runtime(self):
        headers = self.login("operator")
        response = self.client.get("/api/workbench/group-invite-sync", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["version"], 1)
        self.assertEqual(self.stub.calls[0][0], "snapshot")

    def test_admin_save_and_run_reach_connected_runtime(self):
        headers = self.login()
        response = self.client.put("/api/workbench/group-invite-sync/settings", json={
            "enabled": False, "interval_minutes": 30, "weibang_cookie": "",
            "accounts": [], "expected_version": 1, "reason": "验收"}, headers=headers)
        self.assertEqual(response.status_code, 200)
        response = self.client.post("/api/workbench/group-invite-sync/run", json={}, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([name for name, _operator in self.stub.calls], ["save", "run"])

    def test_tag_contacts_validates_operator_csrf_and_identity(self):
        path = "/api/workbench/group-invite-sync/tag-contacts"
        self.assertEqual(self.client.post(path, json={}, headers=self.login("operator")).status_code, 403)
        headers = self.login()
        self.assertEqual(self.client.post(path, json={}).status_code, 403)
        self.assertEqual(self.client.post(path, json={"_operator": ADMIN}, headers=headers).status_code, 400)
        response = self.client.post(path, json={"action": "preview"}, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.stub.calls, [("preview", {"id": "admin", "name": "admin", "role": "admin"})])

    def test_operator_still_gated_from_admin_actions(self):
        headers = self.login("operator")
        response = self.client.put("/api/workbench/group-invite-sync/settings", json={
            "enabled": False, "expected_version": 1, "reason": "越权"}, headers=headers)
        self.assertEqual(response.status_code, 403)
        response = self.client.post("/api/workbench/group-invite-sync/run", json={}, headers=headers)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.stub.calls, [])

    def test_invite_routes_reach_connected_runtime(self):
        headers = self.login("operator")
        response = self.client.get("/api/workbench/group-invite", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["version"], 1)
        self.assertEqual(self.stub.calls[0][0], "invite_snapshot")
        self.assertEqual(self.client.put("/api/workbench/group-invite/settings", json={
            "enabled": False, "expected_version": 1, "reason": "越权"}, headers=headers).status_code, 403)

    def test_invite_admin_save_and_run_reach_connected_runtime(self):
        headers = self.login()
        response = self.client.put("/api/workbench/group-invite/settings", json={
            "enabled": True, "run_limit": 20, "daily_limit": 100,
            "expected_version": 1, "reason": "验收"}, headers=headers)
        self.assertEqual(response.status_code, 200)
        response = self.client.post("/api/workbench/group-invite/run", json={}, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([name for name, _operator in self.stub.calls],
                         ["invite_save", "invite_run"])


class _ConnectedRuntimeStub:
    mode = "connected"

    def __init__(self):
        self.lock = threading.RLock()
        self.calls = []

    def run_tag_sync(self, payload, operator):
        self.calls.append((payload["action"], operator))
        return {"running": True}

    def group_invite_sync_snapshot(self, operator):
        self.calls.append(("snapshot", operator))
        return {"version": 1, "values": {}, "cookie_set": False, "cookie_masked": "",
                "history": [], "last_run": None, "running": False, "next_run_at": None}

    def save_group_invite_sync_config(self, payload, operator):
        self.calls.append(("save", operator))
        return {"version": 2}

    def test_group_invite_sync_account(self, payload, operator):
        self.calls.append(("test", operator))
        return {"ok": True}

    def run_group_invite_sync_now(self, payload, operator):
        self.calls.append(("run", operator))
        return {"accepted": True}

    def group_invite_snapshot(self, operator):
        self.calls.append(("invite_snapshot", operator))
        return {"version": 1, "values": {"enabled": False, "run_limit": 20, "daily_limit": 100},
                "history": [], "last_run": None, "running": False,
                "daily": {"date": "2026-12-10", "attempts": 0, "limit": 100, "remaining": 100}}

    def save_group_invite_config(self, payload, operator):
        self.calls.append(("invite_save", operator))
        return {"version": 2}

    def run_group_invite_now(self, payload, operator):
        self.calls.append(("invite_run", operator))
        return {"accepted": True, "running": True, "dry_run": False}


if __name__ == "__main__":
    unittest.main()
