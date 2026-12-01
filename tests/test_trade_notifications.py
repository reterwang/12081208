"""Offline notification receipts, immutable reservations and safe retries."""
import json
import secrets
import tempfile
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from middle_platform.notifications import FEISHU_API, FeishuIssueNotifier, IssueNotificationDispatcher
from middle_platform.store import TradeStore


class FakeFeishu:
    def __init__(self):
        self.calls = []
        self.token = "fake_tenant_token_do_not_persist"
        self.auth = (200, {"code": 0, "tenant_access_token": self.token, "expire": 7200})
        self.messages = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers),
                           "body": json.loads(body), "timeout": timeout})
        result = self.auth if url.endswith("/internal") else self.messages.pop(0) if self.messages else (200, {"code": 0, "data": {"message_id": "om_fake_message"}})
        if isinstance(result, Exception):
            raise result
        status, response = result
        return status, response if isinstance(response, bytes) else json.dumps(response).encode("utf-8")

    @property
    def sent(self):
        return [call for call in self.calls if "/im/v1/messages?" in call["url"]]


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="trade-notifications-")
        self.directory = Path(self.temporary.name)
        self.secret = secrets.token_urlsafe(32)
        self.secret_file = self.directory / "feishu.key"
        self.secret_file.write_text(self.secret, encoding="utf-8")
        self.timestamp = 1000.0
        self.store = TradeStore(self.directory / "trade.db", "scope-a", clock=lambda: self.timestamp)
        self.transport = FakeFeishu()

    def tearDown(self):
        self.temporary.cleanup()

    def notifier(self, **overrides):
        settings = {"app_id": "cli_fake", "secret_file": self.secret_file, "chat_id": "oc_trusted",
                    "workbench_url": "http://127.0.0.1:19360/ui", "enabled": True, "transport": self.transport}
        return FeishuIssueNotifier(**{**settings, **overrides})

    def issue(self, identifier="issue-1", **overrides):
        return self.store.put("issue", identifier, {"state": "open", "reason": "integration_unavailable",
                                                   "group_id": "business-group", "summary": "private raw message",
                                                   **overrides})

    def actions(self):
        return [action for action in self.store.actions() if action["kind"] == "notification"]

    def assert_no_secrets(self):
        persisted = json.dumps({"actions": self.store.actions(), "evidence": self.store.evidence()})
        self.assertNotIn(self.secret, persisted)
        self.assertNotIn(self.transport.token, persisted)

    def test_repeated_flush_and_replayed_event_reserve_one_version_and_api_acceptance_is_not_visibility(self):
        issue = self.issue()
        self.store.finish_event("event-1", {"id": "event-1"}, {"issue_id": issue["id"]})
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier())
        self.assertEqual(dispatcher.flush()["submitted"], 1)
        self.store.finish_event("event-1", {"id": "event-1"}, {"issue_id": issue["id"]})
        self.assertEqual(dispatcher.flush()["queued"], 0)
        self.assertEqual(IssueNotificationDispatcher(self.store, self.notifier()).flush()["submitted"], 0)
        self.assertEqual(len(self.actions()), 1)
        self.assertEqual(len(self.transport.sent), 1)
        action = self.actions()[0]
        self.assertEqual(action["payload"]["scope"], "scope-a")
        self.assertEqual(action["payload"]["issue_version"], issue["_version"])
        self.assertEqual(action["state"], "submitted")
        self.assertTrue(action["outcome"]["api_accepted"])
        self.assertFalse(action["outcome"]["receiver_visible"])
        self.assertFalse(action["outcome"]["read"])
        self.assertEqual(self.store.get("issue", issue["id"])["_version"], issue["_version"])
        self.assert_no_secrets()

    def test_missing_or_disabled_configuration_keeps_one_unclaimed_queue_entry(self):
        self.issue()
        for overrides in ({"enabled": False}, {"chat_id": ""}, {"secret_file": ""}, {"app_id": ""},
                          {"secret_file": self.directory / "absent.key"}, {"workbench_url": "javascript:alert(1)"}):
            with self.subTest(overrides=overrides):
                dispatcher = IssueNotificationDispatcher(self.store, self.notifier(**overrides))
                dispatcher.flush()
                dispatcher.flush()
                action = self.actions()[0]
                self.assertEqual(action["state"], "queued")
                self.assertEqual(action["attempts"], 0)
                self.assertEqual(len(self.actions()), 1)
        self.assertEqual(self.transport.calls, [])

    def test_fixed_recipient_safe_metadata_and_stable_bounded_uuid(self):
        issue = self.issue(reason=self.secret, summary=self.transport.token, chat_id="oc_model_selected")
        notifier = self.notifier()
        first = notifier.send("stable-action", issue)
        second = notifier.send("stable-action", issue)
        self.assertEqual(first["state"], "submitted")
        self.assertEqual(second["state"], "submitted")
        self.assertEqual(self.transport.calls[0]["url"], FEISHU_API + "/auth/v3/tenant_access_token/internal")
        self.assertEqual(self.transport.calls[0]["body"], {"app_id": "cli_fake", "app_secret": self.secret})
        self.assertEqual(len(self.transport.calls), 3)
        first_body, second_body = [call["body"] for call in self.transport.sent]
        self.assertEqual(first_body["receive_id"], "oc_trusted")
        self.assertEqual(first_body["uuid"], second_body["uuid"])
        self.assertLessEqual(len(first_body["uuid"]), 50)
        self.assertNotEqual(first_body["uuid"], "stable-action")
        content = first_body["content"]
        self.assertIn("other_review", content)
        self.assertIn("#issue=issue-1", content)
        self.assertNotIn(self.secret, content)
        self.assertNotIn(self.transport.token, content)
        self.assertNotIn("oc_model_selected", content)
        self.assertNotIn("<at", content)

    def test_timeout_or_incomplete_message_response_is_unknown_and_never_blindly_retried(self):
        responses = [TimeoutError(self.transport.token), (200, {"code": 0, "data": {}}), (200, b"not JSON"),
                     (200, {"code": "0", "data": {"message_id": "om_invalid"}}),
                     (200, {"code": 0, "data": {"message_id": "om_" + self.transport.token}}),
                     (503, {"code": 0, "data": {"message_id": "om_uncertain"}}),
                     (429, b"rate limited without a rejection receipt")]
        for index, response in enumerate(responses):
            with self.subTest(index=index):
                self.issue("uncertain-" + str(index))
                self.transport.messages = [response]
                dispatcher = IssueNotificationDispatcher(self.store, self.notifier())
                self.assertEqual(dispatcher.flush()["unknown"], 1)
                sent_count = len(self.transport.sent)
                self.timestamp += 1000
                dispatcher.flush()
                self.assertEqual(len(self.transport.sent), sent_count)
                self.assertEqual(self.actions()[-1]["state"], "unknown")
        self.assert_no_secrets()

    def test_explicit_rate_rejection_uses_same_uuid_and_stops_after_three_attempts(self):
        self.issue()
        self.transport.messages = [(429, {"code": 99991400, "msg": self.transport.token})] * 3
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier())
        self.assertEqual(dispatcher.flush()["retried"], 1)
        first = self.actions()[0]
        self.assertTrue(first["outcome"]["definitely_not_sent"])
        self.assertEqual(first["due_at"], self.timestamp + 5)
        dispatcher.flush()
        self.assertEqual(len(self.transport.sent), 1)
        self.timestamp += 5
        self.assertEqual(dispatcher.flush()["retried"], 1)
        self.assertEqual(self.actions()[0]["due_at"], self.timestamp + 10)
        self.timestamp += 10
        self.assertEqual(dispatcher.flush()["failed"], 1)
        self.assertEqual(self.actions()[0]["attempts"], 3)
        self.assertEqual(self.actions()[0]["state"], "failed")
        self.timestamp += 1000
        dispatcher.flush()
        self.assertEqual(len(self.transport.sent), 3)
        self.assertEqual(len({call["body"]["uuid"] for call in self.transport.sent}), 1)
        self.assert_no_secrets()

    def test_auth_failure_occurs_before_message_and_can_retry_safely(self):
        self.issue()
        self.transport.auth = TimeoutError(self.secret)
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier())
        self.assertEqual(dispatcher.flush()["retried"], 1)
        self.assertEqual(self.transport.sent, [])
        self.assertTrue(self.actions()[0]["outcome"]["definitely_not_sent"])
        self.transport.auth = (200, {"code": 0, "tenant_access_token": self.transport.token, "expire": 7200})
        self.timestamp += 5
        self.assertEqual(dispatcher.flush()["submitted"], 1)
        self.assert_no_secrets()

    def test_permission_rejection_is_blocked_without_remote_error_payload(self):
        self.issue()
        self.transport.messages = [(403, {"code": 230013, "msg": self.secret + self.transport.token})]
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier())
        self.assertEqual(dispatcher.flush()["blocked"], 1)
        self.assertEqual(self.actions()[0]["state"], "blocked")
        dispatcher.flush()
        self.assertEqual(len(self.transport.sent), 1)
        self.assert_no_secrets()

    def test_resolved_or_replaced_version_cancels_only_its_pending_notification(self):
        issue = self.issue()
        self.store.queue("wechat-work", "message", "buyer", {"text": "untouched"})
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier(enabled=False))
        dispatcher.flush()
        self.store.put("issue", issue["id"], {**issue, "state": "resolved"})
        dispatcher.notifier = self.notifier()
        self.assertEqual(dispatcher.flush()["cancelled"], 1)
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(self.store.action("wechat-work")["state"], "queued")
        reopened = self.issue()
        self.assertEqual(dispatcher.flush()["submitted"], 1)
        self.assertEqual(len(self.actions()), 2)
        submitted = next(action for action in self.actions() if action["state"] == "submitted")
        self.assertEqual(submitted["payload"]["issue_version"], reopened["_version"])

    def test_expired_notification_lease_becomes_unknown_without_touching_other_kinds(self):
        self.issue()
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier(enabled=False))
        dispatcher.flush()
        key = self.actions()[0]["action_key"]
        self.store.claim(key, lease_seconds=1)
        self.store.queue("wechat-work", "message", "buyer", {"text": "untouched"})
        other = self.store.claim("wechat-work", lease_seconds=1)
        self.timestamp += 2
        dispatcher.notifier = self.notifier()
        self.assertEqual(dispatcher.flush()["unknown"], 1)
        dispatcher.flush()
        self.assertEqual(self.actions()[0]["state"], "unknown")
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(self.store.action("wechat-work")["state"], "executing")
        self.assertEqual(self.store.action("wechat-work")["lease_token"], other["lease_token"])

    def test_changed_open_version_cancels_previous_queue_and_notifies_current_version(self):
        self.issue()
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier(enabled=False))
        dispatcher.flush()
        previous_key = self.actions()[0]["action_key"]
        latest = self.issue(reason="matching_unavailable")
        dispatcher.notifier = self.notifier()
        result = dispatcher.flush()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(result["submitted"], 1)
        self.assertEqual(self.store.action(previous_key)["state"], "cancelled")
        submitted = next(action for action in self.actions() if action["state"] == "submitted")
        self.assertEqual(submitted["payload"]["issue_version"], latest["_version"])
        self.assertIn("matching_unavailable", self.transport.sent[0]["body"]["content"])

    def test_resolved_after_claim_is_cancelled_before_sending(self):
        issue = self.issue()
        original_claim = self.store.claim

        def resolve_after_claim(key, lease_seconds):
            claimed = original_claim(key, lease_seconds)
            self.store.put("issue", issue["id"], {**issue, "state": "resolved"})
            return claimed

        with patch.object(self.store, "claim", side_effect=resolve_after_claim):
            result = IssueNotificationDispatcher(self.store, self.notifier()).flush()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(self.actions()[0]["state"], "cancelled")
        self.assertEqual(self.transport.calls, [])

    def test_two_dispatchers_claim_one_send_and_scope_does_not_cross(self):
        self.issue()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: IssueNotificationDispatcher(self.store, self.notifier()).flush(), range(2)))
        self.assertEqual(sum(result["submitted"] for result in results), 1)
        self.assertEqual(len(self.transport.sent), 1)
        other = TradeStore(self.directory / "trade.db", "scope-b", clock=lambda: self.timestamp)
        self.assertEqual(IssueNotificationDispatcher(other, self.notifier()).flush()["queued"], 0)
        self.assertEqual(other.actions(), [])

    def test_future_queue_head_does_not_consume_limit_for_a_due_notification(self):
        self.issue("future-issue")
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier())
        self.assertEqual(dispatcher.flush(limit=0)["queued"], 1)
        future = self.actions()[0]
        self.store.reschedule(future["action_key"], self.timestamp + 600)
        self.timestamp += 1
        self.issue("due-issue")
        result = dispatcher.flush(limit=1)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["submitted"], 1)
        self.assertEqual(self.store.action(future["action_key"])["state"], "queued")
        self.assertEqual(self.store.action(future["action_key"])["attempts"], 0)
        submitted = next(action for action in self.actions() if action["state"] == "submitted")
        self.assertEqual(submitted["subject"], "due-issue")
        self.assertEqual(len(self.transport.sent), 1)

    def test_live_execution_head_does_not_consume_limit_for_a_due_notification(self):
        self.issue("executing-issue")
        dispatcher = IssueNotificationDispatcher(self.store, self.notifier())
        dispatcher.flush(limit=0)
        executing = self.store.claim(self.actions()[0]["action_key"], lease_seconds=60)
        self.timestamp += 1
        self.issue("due-issue")
        result = dispatcher.flush(limit=1)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["submitted"], 1)
        self.assertEqual(result["unknown"], 0)
        current = self.store.action(executing["action_key"])
        self.assertEqual(current["state"], "executing")
        self.assertEqual(current["lease_token"], executing["lease_token"])
        submitted = next(action for action in self.actions() if action["state"] == "submitted")
        self.assertEqual(submitted["subject"], "due-issue")
        self.assertEqual(len(self.transport.sent), 1)

    def test_default_opener_has_no_proxy_or_redirect_and_never_uses_configured_url_as_api(self):
        with patch.object(urllib.request, "build_opener", wraps=urllib.request.build_opener) as build:
            notifier = self.notifier(transport=None)
        handlers = build.call_args.args
        self.assertIsInstance(handlers[0], urllib.request.ProxyHandler)
        self.assertEqual(handlers[0].proxies, {})
        self.assertIsNone(handlers[1].redirect_request(None, None, 302, "redirect", {}, "https://untrusted.invalid"))
        self.assertTrue(notifier.configured)
        self.assertTrue(notifier.ready)


if __name__ == "__main__":
    unittest.main()
