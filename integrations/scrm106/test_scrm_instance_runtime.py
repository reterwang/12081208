"""Regression tests for the managed SCRM stop path.

The manager must never report "stopped" while the bound process is still
running, and it must refuse to kill a process whose executable does not
match the one recorded when the instance was started.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from instance_registry import ErrorCode, RegistryError
from scrm_instance_runtime import InstanceRuntime


class FakeRegistry:
    def __init__(self, base_dir):
        self.row = {"instance_id": "i1", "base_dir": str(base_dir),
                    "db_path": str(base_dir / "instance.registry.db"),
                    "listen_host": "127.0.0.1", "listen_port": 18082}
        self.allowed_root = base_dir
        self.status = "running"
        self.updates = []

    def get_scrm(self, instance_id):
        return dict(self.row) if instance_id == self.row["instance_id"] else None

    def connect(self):
        return FakeConnection(self)


class FakeConnection:
    def __init__(self, registry):
        self.registry = registry

    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        return False

    def execute(self, statement, arguments):
        self.registry.updates.append((statement, arguments))
        if "status='stopped'" in statement:
            self.registry.status = "stopped"


class FakeProcess:
    def __init__(self, pid):
        self.pid = pid

    def poll(self):
        return None


class StopTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base_dir = Path(self.temporary.name)
        self.registry = FakeRegistry(self.base_dir)
        self.runtime = InstanceRuntime(self.registry)
        self.saved = self.base_dir / "instance-manifest.json"
        self.pid_path = self.base_dir / "state" / "scrm.pid"

    def test_refuses_stop_when_running_executable_does_not_match_saved_manifest(self):
        self.saved.write_text(json.dumps({"process_executable": "C:/expected/python.exe"}),
                              encoding="utf-8")
        process = FakeProcess(4242)
        self.runtime._processes["i1"] = process
        with patch.object(self.runtime, "_terminate_process_tree", return_value=False) as terminate:
            with self.assertRaises(RegistryError) as raised:
                self.runtime.stop("i1")
        self.assertEqual(raised.exception.code, ErrorCode.INVALID_STATE)
        terminate.assert_called_once_with(4242, "C:/expected/python.exe")
        self.assertEqual(self.registry.status, "running")
        self.assertIn("i1", self.runtime._processes)
        self.assertFalse(self.registry.updates)

    def test_stop_uses_saved_executable_and_marks_instance_stopped(self):
        self.saved.write_text(json.dumps({"process_executable": "C:/expected/python.exe"}),
                              encoding="utf-8")
        process = FakeProcess(4242)
        self.runtime._processes["i1"] = process
        self.pid_path.parent.mkdir(parents=True)
        self.pid_path.write_text("4242", encoding="ascii")
        with patch.object(self.runtime, "_terminate_process_tree", return_value=True) as terminate:
            health = self.runtime.stop("i1")
        terminate.assert_called_once_with(4242, "C:/expected/python.exe")
        self.assertEqual(self.registry.status, "stopped")
        self.assertNotIn("i1", self.runtime._processes)
        self.assertFalse(self.pid_path.exists())
        self.assertFalse(health["healthy"])

    def test_stop_from_pid_file_keeps_saved_executable_guard(self):
        self.saved.write_text(json.dumps({"process_executable": "C:/expected/python.exe"}),
                              encoding="utf-8")
        self.pid_path.parent.mkdir(parents=True)
        self.pid_path.write_text("777", encoding="ascii")
        with patch.object(self.runtime, "_pid_alive", return_value=True), \
                patch.object(self.runtime, "_terminate_process_tree", return_value=True) as terminate:
            health = self.runtime.stop("i1")
        terminate.assert_called_once_with(777, "C:/expected/python.exe")
        self.assertEqual(self.registry.status, "stopped")
        self.assertFalse(health["healthy"])

    def test_stop_from_pid_file_without_saved_guard_sends_signal(self):
        self.pid_path.parent.mkdir(parents=True)
        self.pid_path.write_text("777", encoding="ascii")
        with patch.object(self.runtime, "_pid_alive", return_value=True), \
                patch.object(self.runtime, "_wait_for_exit", return_value=True) as wait, \
                patch("scrm_instance_runtime.os.kill") as kill:
            health = self.runtime.stop("i1")
        kill.assert_called_once()
        wait.assert_called_once_with(777)
        self.assertEqual(self.registry.status, "stopped")
        self.assertFalse(health["healthy"])

    def test_stop_keeps_manifest_written_at_start_time(self):
        self.saved.write_text(json.dumps({"process_executable": "C:/expected/python.exe"}),
                              encoding="utf-8")
        with patch.object(self.runtime, "_pid_alive", return_value=False):
            self.runtime.stop("i1")
        self.assertEqual(json.loads(self.saved.read_text(encoding="utf-8")),
                         {"process_executable": "C:/expected/python.exe"})


if __name__ == "__main__":
    unittest.main()
