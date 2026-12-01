"""Guard durable event replay, server-side credentials and real Autoloop rounds."""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from middle_platform.autoloop_client import AutoloopClient, AutoloopError, OutboxDispatcher
from middle_platform.store import TradeStore
from middle_platform.worker import execute, main, render_result


@contextlib.contextmanager
def fake_service():
    state = {"requests": [], "events": set(), "drop_next": False, "status": 200, "invalid_admission": False,
             "health_statuses": [], "health_status": 200,
             "result": {"outcome": "done", "summary": "Processed", "ask": []}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *arguments):
            return

        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond()

        def respond(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length)) if length else None
            state["requests"].append({"method": self.command, "path": self.path, "body": body,
                                      "authorization": self.headers.get("Authorization")})
            if self.path == "/v1/events":
                duplicate = body["id"] in state["events"]
                state["events"].add(body["id"])
                result = {} if state["invalid_admission"] else {"event": 1, "duplicate": duplicate, "routed": ["trade-events"]}
            elif self.path == "/internal/run":
                result = state["result"]
            elif self.path.startswith("/v1/state"):
                result = {"seq": 1, "runs": []}
            elif self.path.endswith("/why"):
                result = [{"seq": 1, "type": "finished"}]
            elif self.path == "/healthz":
                result = {"status": "ok", "component": "trade-middle-platform"}
            else:
                result = {"ok": True}
            if state["drop_next"]:
                state["drop_next"] = False
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            raw = json.dumps(result).encode("utf-8")
            health_status = state["health_statuses"].pop(0) if state["health_statuses"] else state["health_status"]
            self.send_response(health_status if self.path == "/healthz" else state["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(server.server_port), state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="trade-bridge-")
        self.directory = Path(self.temporary.name)
        self.source = self.directory / "source.key"
        self.owner = self.directory / "owner.key"
        self.source.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        self.owner.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        self.clock_value = 1000.0
        self.store = TradeStore(self.directory / "trade.db", "test-pilot", clock=lambda: self.clock_value)

    def tearDown(self):
        self.temporary.cleanup()

    def client(self, url):
        return AutoloopClient(url, self.source, self.owner, timeout_seconds=2)

    def queue(self, key="event-1"):
        event = {"id": key, "type": "trade.inbound", "subject": "batch-1", "summary": "Inbound", "data": {"batch_id": "batch-1"}}
        self.store.queue(key, "orchestrator", "batch-1", event)
        return event

    def test_unknown_http_result_replays_same_event_without_touching_business_send(self):
        self.queue()
        self.store.queue("business-send", "message", "buyer", {"text": "Do not send"})
        sending = self.store.claim("business-send", lease_seconds=1)
        self.clock_value += 2
        with fake_service() as (url, state):
            state["drop_next"] = True
            dispatcher = OutboxDispatcher(self.store, self.client(url), retry_seconds=5)
            self.assertEqual(dispatcher.flush()["retried"], 1)
            self.assertEqual(self.store.action("event-1")["state"], "queued")
            self.assertEqual(dispatcher.flush()["skipped"], 1)
            self.clock_value += 6
            self.assertEqual(dispatcher.flush()["submitted"], 1)
            self.assertEqual(len(state["requests"]), 2)
            self.assertEqual(state["requests"][0]["body"], state["requests"][1]["body"])
            self.assertEqual(len(state["events"]), 1)
            self.assertEqual(self.store.action("event-1")["state"], "submitted")
        self.assertEqual(self.store.action("business-send")["state"], "executing")
        self.assertEqual(self.store.action("business-send")["lease_token"], sending["lease_token"])

    def test_expired_orchestrator_lease_is_recovered_with_stable_identity(self):
        self.queue()
        self.store.claim("event-1", lease_seconds=1)
        self.clock_value += 2
        with fake_service() as (url, state):
            self.assertEqual(OutboxDispatcher(self.store, self.client(url)).flush()["submitted"], 1)
            self.assertEqual(state["requests"][0]["body"]["id"], "event-1")

    def test_authorization_failure_blocks_outbox_and_never_records_key(self):
        self.queue()
        with fake_service() as (url, state):
            state["status"] = 403
            self.assertEqual(OutboxDispatcher(self.store, self.client(url)).flush()["failed"], 1)
        action = self.store.action("event-1")
        self.assertEqual(action["state"], "blocked")
        self.assertNotIn(self.source.read_text(), json.dumps(action))

    def test_http_success_without_admission_receipt_remains_retryable(self):
        self.queue()
        with fake_service() as (url, state):
            state["invalid_admission"] = True
            self.assertEqual(OutboxDispatcher(self.store, self.client(url)).flush()["retried"], 1)
        self.assertEqual(self.store.action("event-1")["state"], "queued")

    def test_owner_operations_keep_distinct_credentials_on_server(self):
        with fake_service() as (url, state):
            client = self.client(url)
            client.emit(self.queue())
            client.state(before=4)
            client.why(3)
            client.answer(2, choice=0)
            client.resolve(2, "Resolved")
            client.pause("trade-events", reason="Review")
            client.resume("trade-events")
            client.run("trade-maintenance")
            client.replay("trade-events", "2026-11-13T00:00:00+08:00")
            client.stop(3)
            self.assertEqual(state["requests"][0]["authorization"], "Bearer " + self.source.read_text())
            self.assertTrue(all(item["authorization"] == "Bearer " + self.owner.read_text() for item in state["requests"][1:]))
            self.assertEqual(state["requests"][3]["body"], {"choice": 0})
            self.assertEqual(json.loads(state["requests"][0]["body"]["detail"]), {"batch_id": "batch-1"})

    def test_invalid_event_is_retained_as_blocked_without_network_request(self):
        self.store.queue("bad-event", "orchestrator", "batch-1", {"id": "stable", "type": "trade.inbound", "data": "x" * 4001})
        with fake_service() as (url, state):
            self.assertEqual(OutboxDispatcher(self.store, self.client(url)).flush()["failed"], 1)
            self.assertEqual(state["requests"], [])
        self.assertEqual(self.store.action("bad-event")["state"], "blocked")

    def test_worker_forwards_full_context_with_trusted_round_metadata(self):
        context = {"events": [{"id": 7, "detail": "untrusted text"}], "answers": [{"text": "approved"}],
                   "timers": [], "open": [], "decided": [], "_run_id": "attacker", "_rule": "attacker"}
        with fake_service() as (url, state):
            result = execute(context, run_id="12", rule="trade-events", trade_url=url, internal_key_file=self.source)
            self.assertEqual(result["outcome"], "done")
            self.assertEqual(state["requests"][0]["body"], {**context, "_run_id": "12", "_rule": "trade-events"})
            self.assertEqual(state["requests"][0]["authorization"], "Bearer " + self.source.read_text())
        receipt = render_result({"outcome": "nothing", "summary": "No due work", "ask": [], "usage": {"input": 0}})
        self.assertTrue(receipt.startswith("NOTHING: "))
        self.assertEqual(json.loads(receipt.split("```agent-autoloop\n")[1].split("\n```")[0]), {"ask": []})

    def test_worker_transport_failure_outputs_retryable_receipt_without_credentials(self):
        import io

        context = self.directory / "context.json"
        context.write_text('{"events":[]}', encoding="utf-8")
        with fake_service() as (url, state):
            state["status"] = 503
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["--context-file", str(context), "--run-id", "5", "--trade-url", url,
                                       "--internal-key-file", str(self.source)]), 0)
        self.assertTrue(output.getvalue().startswith("FAILED: "))
        self.assertNotIn(self.source.read_text(), output.getvalue())

    def test_startup_waits_for_real_health_before_one_business_request(self):
        import io

        context = self.directory / "context.json"
        context.write_text('{"events":[]}', encoding="utf-8")
        with fake_service() as (url, state):
            state["health_statuses"] = [503, 503, 200]
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                main(["--context-file", str(context), "--run-id", "5", "--trade-url", url,
                      "--internal-key-file", str(self.source), "--ready-poll-seconds", "0.01"])
            self.assertFalse(output.getvalue().startswith("FAILED: "))
            self.assertEqual(sum(item["path"] == "/healthz" for item in state["requests"]), 3)
            self.assertEqual(sum(item["path"] == "/internal/run" for item in state["requests"]), 1)
            self.assertTrue(all(item["authorization"] is None for item in state["requests"] if item["path"] == "/healthz"))

    def test_startup_readiness_deadline_never_submits_business_work(self):
        import io

        context = self.directory / "context.json"
        context.write_text('{"events":[]}', encoding="utf-8")
        with fake_service() as (url, state):
            state["health_status"] = 503
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                main(["--context-file", str(context), "--run-id", "5", "--trade-url", url,
                      "--internal-key-file", str(self.source), "--ready-timeout-seconds", "0.03",
                      "--ready-poll-seconds", "0.01"])
            self.assertTrue(output.getvalue().startswith("FAILED: "))
            self.assertTrue(state["requests"])
            self.assertTrue(all(item["path"] == "/healthz" for item in state["requests"]))


@unittest.skipUnless(os.environ.get("AUTOLOOP_TEST_REPO") and shutil.which("node"), "set AUTOLOOP_TEST_REPO for real queue integration")
class NativeAutoloopTests(unittest.TestCase):
    def test_pinned_hub_dispatches_real_event_and_maintenance_rounds(self):
        workspace = Path(__file__).resolve().parents[1]
        upstream = Path(os.environ["AUTOLOOP_TEST_REPO"])
        with tempfile.TemporaryDirectory(prefix="trade-real-hub-") as temporary, fake_service() as (url, service):
            directory = Path(temporary)
            home = directory / "hub"
            private = directory / "keys"
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]
            environment = {**os.environ, "AGENT_AUTOLOOP_HOME": str(home), "TRADE_INTERNAL_URL": url,
                           "TRADE_INTERNAL_KEY_FILE": str(private / "internal.key"), "AGENT_AUTOLOOP_COMMIT": "c9ec4a187cab49627947e7e33db265ec143db3b8"}
            bootstrap = subprocess.run(["node", str(workspace / "deploy/bootstrap.mjs"), "--autoloop-dir", str(upstream),
                                        "--home", str(home), "--secrets-dir", str(private), "--worker-script", str(workspace / "middle_platform/worker.py"),
                                        "--worker-python", sys.executable, "--listen", f"127.0.0.1:{port}"],
                                       env=environment, capture_output=True, text=True, timeout=30)
            self.assertEqual(bootstrap.returncode, 0, bootstrap.stdout + bootstrap.stderr)
            rules = json.loads((home / "rules.json").read_text())
            self.assertEqual(rules["rules"][1]["when"], {"cron": "* * * * *"})
            client = AutoloopClient(f"http://127.0.0.1:{port}", private / "source.key", private / "owner.key", timeout_seconds=2)
            log = directory / "hub.log"
            with log.open("w", encoding="utf-8") as output:
                process = subprocess.Popen(["node", str(upstream / "bin/agent-autoloop.ts"), "up"], env=environment,
                                           stdout=output, stderr=output,
                                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                                           start_new_session=os.name != "nt")
                try:
                    deadline = time.monotonic() + 25
                    while True:
                        try:
                            client.state()
                            break
                        except AutoloopError:
                            if time.monotonic() >= deadline:
                                self.fail("hub did not start: " + log.read_text(encoding="utf-8"))
                            time.sleep(0.1)
                    event = {"id": "native-event-1", "type": "trade.inbound", "subject": "batch-1", "summary": "Test", "data": {"batch_id": "batch-1"}}
                    client.emit(event)
                    client.emit(event)
                    client.run("trade-maintenance")
                    while True:
                        snapshot = client.state()
                        completed = [item for item in snapshot["runs"] if item.get("state") == "done"]
                        if len(completed) >= 2:
                            break
                        if time.monotonic() >= deadline:
                            self.fail("rounds did not finish: " + log.read_text(encoding="utf-8"))
                        time.sleep(0.15)
                    calls = [item["body"] for item in service["requests"] if item["path"] == "/internal/run"]
                    self.assertEqual(sum(item["_rule"] == "trade-events" for item in calls), 1)
                    self.assertTrue(any(item["_rule"] == "trade-maintenance" for item in calls))
                    self.assertTrue(all(str(item["_run_id"]).isdigit() for item in calls))
                    self.assertTrue(client.why(completed[0]["id"]))
                finally:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10)
                    else:
                        import signal
                        os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
