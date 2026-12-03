import hashlib
import hmac
import json
import shutil
import sqlite3
import unittest
from pathlib import Path

from instance_registry import InstanceRegistry
from scrm_binding_router import BindingRouter, RoutingError
from test_scrm_test_support import temporary_directory


class MockTransport:
    def __init__(self):
        self.calls = []

    def send(self, context, payload):
        self.calls.append((context.binding_id, context.client_id, dict(payload)))
        return {"accepted": True, "binding_id": context.binding_id}


class FailingTransport(MockTransport):
    def __init__(self, failing_binding):
        super().__init__()
        self.failing_binding = failing_binding

    def send(self, context, payload):
        if context.binding_id == self.failing_binding:
            raise RuntimeError("transport unavailable")
        return super().send(context, payload)


class BindingRouterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = temporary_directory("scrm-binding-router-")
        self.root = Path(self.temp_dir.name)
        self.db = sqlite3.connect(":memory:")
        self.registry = InstanceRegistry(lambda: self.db, allowed_root=self.root)
        self.registry.register_tenant("tenant-a", "A")
        self.registry.register_tenant("tenant-b", "B")
        self.admin_a = self.registry.register_principal("tenant-a", "tenant_admin")
        self.admin_b = self.registry.register_principal("tenant-b", "tenant_admin")
        self.binding_a = self.binding("tenant-a", 19001, "subject-a", "client-a", "secret-a")
        self.binding_b = self.binding("tenant-b", 19002, "subject-b", "client-b", "secret-b")
        self.transport = MockTransport()
        self.router = BindingRouter(self.registry, self.transport, lambda binding: f"secret-{binding['tenant_id'][-1]}")

    def tearDown(self):
        self.db.close()
        self.temp_dir.cleanup()

    def binding(self, tenant, port, subject, client_id, key):
        (self.root / tenant).mkdir()
        scrm = self.registry.register_scrm(tenant, base_dir=self.root / tenant, db_path=self.root / tenant / "scrm.db", listen_port=port)
        weling = self.registry.register_weling(subject, endpoint="mock://transport", credential_ref=f"ref-{tenant}")
        # The control-plane probe is deliberately synthetic for this local fixture.
        self.registry.identity_probe = type("Probe", (), {"verify": lambda _self, _weling, _key: True})()
        validation = self.registry.validate(instance_id=scrm["instance_id"], weling_id=weling["weling_id"], tenant_id=tenant, validation_key=key)
        return self.registry.bind(tenant_id=tenant, instance_id=scrm["instance_id"], weling_id=weling["weling_id"], account_id=f"account-{tenant}", client_id=client_id, validation=validation)

    def signature(self, binding, payload):
        message = binding["binding_id"] + "." + json.dumps(payload, sort_keys=True, separators=(",", ":"))
        secret = f"secret-{binding['tenant_id'][-1]}".encode()
        return hmac.new(secret, message.encode(), hashlib.sha256).hexdigest()

    def test_login_context_and_all_send_kinds_are_binding_scoped(self):
        context = self.router.login_context(self.admin_a["principal_id"], self.binding_a["binding_id"])
        for kind in ("manual", "ai", "proactive", "scheduled", "retry"):
            task = self.router.queue_send(context, kind, {"conversation_id": "same-conversation", "uid": "same-user", "text": kind}, f"{kind}-1")
            self.assertEqual("pending", task["state"])
            self.router.dispatch(task["task_id"])
        self.assertEqual(5, len(self.transport.calls))
        self.assertTrue(all(call[0] == self.binding_a["binding_id"] and call[1] == "client-a" for call in self.transport.calls))

    def test_same_conversation_id_isolated_and_deduplicated_per_binding(self):
        a = self.router.login_context(self.admin_a["principal_id"], self.binding_a["binding_id"])
        b = self.router.login_context(self.admin_b["principal_id"], self.binding_b["binding_id"])
        payload = {"conversation_id": "same", "uid": "same", "text": "hello"}
        task_a = self.router.queue_send(a, "ai", payload, "message-1")
        self.assertTrue(self.router.queue_send(a, "ai", payload, "message-1")["idempotent"])
        task_b = self.router.queue_send(b, "ai", payload, "message-1")
        self.router.dispatch(task_a["task_id"])
        self.router.dispatch(task_b["task_id"])
        self.assertEqual([self.binding_a["binding_id"], self.binding_b["binding_id"]], [call[0] for call in self.transport.calls])

    def test_callback_rejects_missing_wrong_or_bad_signature_before_queueing(self):
        payload = {"binding_id": self.binding_a["binding_id"], "conversation_id": "same", "uid": "same", "message_id": "event-1", "text": "hi"}
        with self.assertRaisesRegex(RoutingError, "CALLBACK_SIGNATURE_INVALID"):
            self.router.accept_callback(self.binding_a["binding_id"], payload, "bad")
        wrong = {**payload, "binding_id": self.binding_b["binding_id"]}
        with self.assertRaisesRegex(RoutingError, "BINDING_CONTEXT_REQUIRED"):
            self.router.accept_callback(self.binding_a["binding_id"], wrong, self.signature(self.binding_a, wrong))
        task = self.router.accept_callback(self.binding_a["binding_id"], payload, self.signature(self.binding_a, payload))
        self.assertEqual(self.binding_a["binding_id"], task["binding_id"])

    def test_paused_or_cross_tenant_or_missing_context_is_blocked_without_transport_side_effect(self):
        with self.assertRaisesRegex(RoutingError, "BINDING_CONTEXT_REQUIRED"):
            self.router.queue_send(None, "manual", {"text": "no"}, "missing")
        with self.assertRaisesRegex(RoutingError, "FORBIDDEN"):
            self.router.login_context(self.admin_b["principal_id"], self.binding_a["binding_id"])
        context = self.router.login_context(self.admin_a["principal_id"], self.binding_a["binding_id"])
        self.registry.pause(self.binding_a["binding_id"], self.admin_a["principal_id"])
        with self.assertRaisesRegex(RoutingError, "BINDING_PAUSED"):
            self.router.queue_send(context, "manual", {"text": "no"}, "paused")
        self.assertEqual([], self.transport.calls)
        self.assertTrue(any(event["operation"] == "routing.blocked" for event in self.router.audit(self.binding_a["binding_id"])))

    def test_transport_failure_is_binding_scoped_failed_state_and_error_audit(self):
        self.router.transport = FailingTransport(self.binding_a["binding_id"])
        context_a = self.router.login_context(self.admin_a["principal_id"], self.binding_a["binding_id"])
        context_b = self.router.login_context(self.admin_b["principal_id"], self.binding_b["binding_id"])
        task_a = self.router.queue_send(context_a, "retry", {"text": "A"}, "failure-1")
        task_b = self.router.queue_send(context_b, "retry", {"text": "B"}, "success-1")

        with self.assertRaisesRegex(RoutingError, "TRANSPORT_ERROR"):
            self.router.dispatch(task_a["task_id"])
        failed = self.registry._get("instance_tasks", "task_id", task_a["task_id"])
        self.assertEqual("failed", failed["state"])
        errors = [event for event in self.router.audit(self.binding_a["binding_id"])
                  if event["operation"] == "routing.dispatch" and event["result"] == "error"]
        self.assertEqual(1, len(errors))
        self.assertIn("transport unavailable", errors[0]["reason"])

        self.router.dispatch(task_b["task_id"])
        self.assertEqual("sent", self.registry._get("instance_tasks", "task_id", task_b["task_id"])["state"])
        self.assertEqual([self.binding_b["binding_id"]], [call[0] for call in self.router.transport.calls])


if __name__ == "__main__":
    unittest.main()
