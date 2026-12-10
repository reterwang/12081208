"""离线验收：工作台群邀请同步（自动拉人数据底座）配置、权限与调度结果。"""
from __future__ import annotations

import json
import tempfile
import threading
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
        self.assertTrue(snapshot["cookie_set"])
        self.assertEqual(snapshot["values"]["weibang_cookie"], "")
        self.assertTrue(snapshot["cookie_masked"])
        self.assertEqual(len(snapshot["history"]), 1)
        self.assertNotIn("cookie=abc", json.dumps(snapshot["history"], ensure_ascii=False))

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

    def test_operator_still_gated_from_admin_actions(self):
        headers = self.login("operator")
        response = self.client.put("/api/workbench/group-invite-sync/settings", json={
            "enabled": False, "expected_version": 1, "reason": "越权"}, headers=headers)
        self.assertEqual(response.status_code, 403)
        response = self.client.post("/api/workbench/group-invite-sync/run", json={}, headers=headers)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.stub.calls, [])


class _ConnectedRuntimeStub:
    mode = "connected"

    def __init__(self):
        self.lock = threading.RLock()
        self.calls = []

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


if __name__ == "__main__":
    unittest.main()
