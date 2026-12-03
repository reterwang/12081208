import io
import json
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import wecom_customer_service_demo as app


GROUP = "R:trade-fixture"
ACCOUNT = "bound-wecom-account"
BINDING = "fixture-binding"
CLIENT = 73
START = 1_700_000_000


def forbidden(*args, **kwargs):
    pytest.fail("an isolated trade inbox must not run legacy automation or call a live service")


@pytest.fixture
def inbox(monkeypatch, tmp_path):
    config = {**app.DEFAULT_CONFIG, "messaging_channel": "wecom", "binding_id": BINDING,
              "client_id": CLIENT, "group_whitelist": [GROUP], "private_conversation_archive_all_on_start": True,
              "auto_reply_enabled": True, "proactive_contacts_enabled": True, "high_intent_pipeline_enabled": True,
              "quality_analysis_enabled": True, "cloud_sync_enabled": True, "feishu_handoff_enabled": True,
              "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED": True, "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
              "MIDDLE_PLATFORM_WECOM_GROUP": GROUP, "MIDDLE_PLATFORM_WECOM_START_AT": START,
              "MIDDLE_PLATFORM_SCOPE": "fixture-scope", "MIDDLE_PLATFORM_URL": "http://example.invalid"}
    runtime_state = tmp_path / "runtime-client.json"
    runtime_state.write_text(json.dumps({"binding_id": BINDING, "weling_user_id": ACCOUNT,
                                         "client_id": CLIENT, "online": True}), encoding="utf-8")
    monkeypatch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    monkeypatch.setenv("SCRM_BINDING_ID", BINDING)
    monkeypatch.setenv("SCRM_WELING_USER_ID", ACCOUNT)
    monkeypatch.setenv("SCRM_CLIENT_STATE_FILE", str(runtime_state))
    monkeypatch.setattr(app, "CONFIG", config)
    monkeypatch.setattr(app, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(app, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(app, "now_ts", lambda: START + 10)
    monkeypatch.setattr(app, "STATE", {})
    monkeypatch.setattr(app, "PENDING", {})
    monkeypatch.setattr(app, "MEDIA_PERSIST_IN_FLIGHT", set())
    monkeypatch.setattr(app, "MESSAGE_IMAGE_RECOGNITION_JOBS", {})
    monkeypatch.setattr(app, "CLOUD_SYNC_WORKER", SimpleNamespace(loop=Mock()))
    monkeypatch.setattr(app, "AUTH_CONTROLLER", SimpleNamespace(renewal_loop=Mock(), device_lease_authorized=lambda: True))
    for name in ("weiling_exec_command", "weiling_exec_command_bytes", "probe_client", "send_text", "generate_reply"):
        monkeypatch.setattr(app, name, forbidden)
    app.ensure_database()
    return runtime_state


def add_conversation(connection, group, account=ACCOUNT, kind="group"):
    connection.execute(
        "INSERT INTO conversations (conversation_id, account_id, conversation_type, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?)", (group, account, kind, START, START),
    )


def rows(table):
    with closing(app.db_connect()) as connection:
        return [dict(row) for row in connection.execute(f"SELECT * FROM {table}")]


def seed_old_tasks():
    with closing(app.db_connect()) as connection, connection:
        add_conversation(connection, GROUP)
        add_conversation(connection, "PS:fixture-old", kind="private")
        connection.executemany(
            "INSERT INTO reply_records (conversation_id, status, task_json, error, created_at) VALUES (?,?,?,?,?)",
            [(GROUP, "queued", None, "", START), (GROUP, "processing", "{}", "", START),
             (GROUP, "pending_review", None, "", START), ("PS:fixture-old", "scheduled", None, "", START)],
        )
        connection.execute(
            "INSERT INTO feishu_group_notifications (idempotency_key,conversation_id,chat_id,status,created_at) "
            "VALUES ('old-notice',?,'fixture-chat','pending',?)", (GROUP, START),
        )


def post(payload, *, path="/wecom", address="127.0.0.1"):
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler = app.CallbackHandler.__new__(app.CallbackHandler)
    handler.path = path
    handler.command = "POST"
    handler.client_address = (address, 0)
    handler.headers = {"Content-Length": str(len(encoded)), "Content-Type": "application/json"}
    handler.rfile = io.BytesIO(encoded)
    handler.wfile = io.BytesIO()
    handler.send_response = Mock()
    handler.send_header = Mock()
    handler.end_headers = Mock()
    handler.do_POST()
    handler.send_response.assert_called_once()
    return handler.send_response.call_args.args[0], handler.wfile.getvalue()


def callback(identifier, *, event_type=11041, content_type=2, **fields):
    return {"type": event_type, "client": CLIENT, "data": {
        "conversation_id": GROUP, "sender": "fixture-merchant", "sender_name": "示例商家",
        "receiver": ACCOUNT, "server_id": identifier, "send_time": START + 5, "content_type": content_type,
        "content": "报价 3150 元\n验机后确认", **fields,
    }}


@pytest.mark.parametrize("channel, mode, managed", [("wecom", "1", True), ("wecom", None, False), ("personal", "1", False)])
def test_restart_leaves_archived_jobs_only_in_managed_mode(inbox, monkeypatch, channel, mode, managed):
    seed_old_tasks()
    app.CONFIG["messaging_channel"] = channel
    if mode is None:
        monkeypatch.delenv("SCRM_TRADE_INBOX_ENABLED")
    archived_replies = rows("reply_records")
    archived_notices = rows("feishu_group_notifications")
    archived_conversations = rows("conversations")
    worker_targets = []

    def thread(*, target, **options):
        worker_targets.append(target)
        return SimpleNamespace(start=Mock())

    old_startups = ["close_existing_superseded_private_conversations", "close_system_notice_only_conversations",
                    "close_expired_private_conversations", "archive_all_private_conversations_on_start",
                    "save_config", "quality_weekly_check"]
    for name in old_startups:
        monkeypatch.setattr(app, name, Mock(return_value=None))
    monkeypatch.setattr(app.threading, "Thread", thread)
    app.ensure_database()
    app.start_runtime_background_workers()
    preserved_workers = {app.middle_platform_recovery_loop, app.AUTH_CONTROLLER.renewal_loop}
    if managed:
        assert set(worker_targets) == preserved_workers
        assert rows("reply_records") == archived_replies
        assert rows("feishu_group_notifications") == archived_notices
        assert rows("conversations") == archived_conversations
        for name in old_startups:
            getattr(app, name).assert_not_called()
    else:
        assert set(worker_targets) == preserved_workers | {
            app.refresh_group_names_background, app.worker_loop, app.personal_callback_recovery_loop,
            app.quality_background_daemon, app.high_intent_scheduler_loop, app.high_intent_operations_scheduler_loop,
            app.pick_record_scheduler_loop, app.CLOUD_SYNC_WORKER.loop, app.handoff_notification_loop,
        }
        assert [row["status"] for row in rows("reply_records")] == ["skipped", "queued", "pending_review", "unknown"]
        for name in old_startups:
            getattr(app, name).assert_called_once()


def test_managed_callback_preserves_text_image_and_archive_without_legacy(inbox, monkeypatch):
    seed_old_tasks()
    archived = rows("reply_records")
    for name in ("should_enqueue", "enqueue_event", "reconcile_proactive_failure_notice", "upsert_merchant_need_from_event",
                 "update_consultation_entry_from_event", "should_recognize_customer_image_event",
                 "close_superseded_private_conversations", "is_self_message_event"):
        monkeypatch.setattr(app, name, forbidden)
    persist = Mock(return_value=True)
    monkeypatch.setattr(app, "schedule_message_image_persist", persist)

    assert post(callback("source-text")) == (200, b"ok")
    assert post(callback("image-1", event_type=11042, content_type=14, cdn={"file_id": "fake-media"})) == (200, b"ok")
    assert post(callback("image-1", event_type=11042, content_type=14)) == (200, b"ok")
    assert post(callback("local-time-fallback", send_time=None)) == (200, b"ok")
    assert post(callback("outbound-echo", sender=ACCOUNT, receiver=GROUP)) == (200, b"ok")

    assert rows("reply_records") == archived
    messages = {row["message_id"]: row for row in rows("messages")}
    assert set(messages) == {"source-text", "image-1", "local-time-fallback", "outbound-echo"}
    assert messages["source-text"]["content"] == "报价 3150 元\n验机后确认"
    assert messages["local-time-fallback"]["send_time"] is None
    assert messages["outbound-echo"]["direction"] == "out"
    assert all(row["account_id"] == ACCOUNT and row["client_id"] == CLIENT for row in messages.values())
    image = messages["image-1"]
    assert image["message_type"] == "image" and image["image_recognition_status"] is None
    assert json.loads(image["raw_json"])["data"]["send_time"] == START + 5
    assert json.loads(image["raw_json"])["data"]["cdn"] == {"file_id": "fake-media"}
    persist.assert_called_once_with("image-1")
    outbox = rows("middle_platform_source_outbox")
    assert [(row["message_id"], row["status"]) for row in outbox] == [("source-text", "pending")]


def test_managed_callback_rejects_outside_scope_and_legacy_send_routes(inbox):
    wrong_client = callback("wrong-client", event_type=11042, content_type=14)
    wrong_client["client"] = CLIENT + 1
    for event in (wrong_client, callback("private", conversation_id="S:fixture-private"),
                  callback("other-group", conversation_id="R:fixture-other"),
                  callback("wrong-account", event_type=11042, content_type=14, receiver="other-account")):
        assert post(event) == (200, b"ok")
    assert post(callback("nonlocal"), address="192.0.2.1")[0] == 403
    assert rows("messages") == []
    assert rows("reply_records") == []
    for path in ("/api/proactive-messages/send", "/api/high-intent/lifecycle-dispatches", "/api/quality/runs",
                 "/api/reply-records/1/approve", "/api/conversations/R:trade-fixture/manual-reply"):
        assert post({}, path=path)[0] == 404


def test_managed_image_retry_stays_in_scope_and_does_not_use_vision(inbox, monkeypatch):
    with closing(app.db_connect()) as connection, connection:
        add_conversation(connection, GROUP)
        add_conversation(connection, "R:fixture-other")
        connection.executemany(
            "INSERT INTO messages (message_id,conversation_id,account_id,conversation_type,message_type,direction,"
            "received_at,created_at,raw_json) VALUES (?,?,?,'group','image','in',?,?,'{}')",
            [("scope-image", GROUP, ACCOUNT, START, START), ("wrong-account", GROUP, "other-account", START, START),
             ("wrong-group", "R:fixture-other", ACCOUNT, START, START)],
        )
    persist = Mock(return_value={"ok": True})
    monkeypatch.setattr(app, "persist_message_image", persist)
    monkeypatch.setattr(app, "should_recognize_persisted_message", forbidden)
    monkeypatch.setattr(app.threading, "Thread", lambda *, target, args, **options: SimpleNamespace(start=lambda: target(*args)))
    assert app.schedule_pending_image_persists() == 1
    persist.assert_called_once_with("scope-image")
    assert not app.MESSAGE_IMAGE_RECOGNITION_JOBS
    assert not app.MEDIA_PERSIST_IN_FLIGHT
    inbox.write_text(json.dumps({"binding_id": BINDING, "weling_user_id": ACCOUNT,
                                 "client_id": CLIENT, "online": False}), encoding="utf-8")
    assert app.schedule_pending_image_persists() == 0
    persist.assert_called_once()
