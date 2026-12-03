"""Durable local acceptance and bounded workbench handoff for personal callbacks."""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Callable

from scrm_personal_events import parse_personal_event
from scrm_personal_send_events import parse_personal_text_send_pair


USER_CONFIG = {
    "max_attempts": 5,
    "retry_base_seconds": 1.0,
    "retry_max_seconds": 60.0,
    "lease_seconds": 60.0,
    "poll_seconds": 0.25,
    "sqlite_timeout_seconds": 1.0,
}

logger = logging.getLogger(__name__)


def _identity(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    text = str(value)
    return text if 0 < len(text) <= 256 and not any(char.isspace() or ord(char) < 32 for char in text) else ""


def personal_event_key(payload: object) -> str:
    """Hash a stable account/message identity, retaining ambiguous raw formats."""
    canonical = payload
    if isinstance(payload, dict):
        data = payload.get("data", payload)
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                data = {}
        data = data if isinstance(data, dict) else {}
        accounts = [_identity(container[key]) for container in (payload, data)
                    for key in ("robot_id", "account_wxid") if key in container]
        account = accounts[0] if accounts and accounts[0] and len(set(accounts)) == 1 else ""
        client = _identity(payload.get("client"))
        valid_route = bool(account and _identity(payload.get("robot_id")) == account
                           and client and client.isascii() and client.isdigit() and int(client) > 0)
        normalized = parse_personal_event(payload, account_wxid=account)["event"] if valid_route else None
        if normalized:
            event_data = normalized["data"]
            canonical = {"account": account, "event": int(payload.get("event_type", payload.get("even_type"))),
                         "message": event_data["server_id"], "direction": event_data["direction"],
                         "conversation": event_data["conversation_id"], "sender": event_data["sender"],
                         "receiver": event_data["receiver"]}
        elif valid_route:
            canonical = {key: value for key, value in payload.items()
                         if key not in {"client", "_personal_original_client"}}
    encoded = json.dumps(canonical, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "personal:" + hashlib.sha256(encoded).hexdigest()


class PersonalCallbackInbox:
    """Commit callbacks before acknowledgement; finish only on a durable receipt."""

    def __init__(self, path: str | Path, *, max_attempts: int = USER_CONFIG["max_attempts"],
                 retry_base_seconds: float = USER_CONFIG["retry_base_seconds"],
                 lease_seconds: float = USER_CONFIG["lease_seconds"], clock: Callable[[], float] = time.time):
        if max_attempts < 1 or retry_base_seconds < 0 or lease_seconds <= 0:
            raise ValueError("inbox retry and lease settings are invalid")
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_attempts = int(max_attempts)
        self.retry_base_seconds = float(retry_base_seconds)
        self.lease_seconds = float(lease_seconds)
        self.clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self._thread_lock = threading.Lock()
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS personal_callback_inbox (
                    inbox_id TEXT PRIMARY KEY,
                    event_key TEXT NOT NULL UNIQUE,
                    payload_json TEXT NOT NULL,
                    raw_payload BLOB NOT NULL,
                    content_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at REAL NOT NULL,
                    lease_until REAL,
                    lease_token TEXT,
                    handoff_receipt TEXT,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS personal_inbox_ready
                    ON personal_callback_inbox(status, next_attempt_at);
            """)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=float(USER_CONFIG["sqlite_timeout_seconds"]))
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA synchronous=FULL")
        return connection

    def accept(self, payload: object) -> dict:
        """Persist one decoded callback and return its stable acceptance identity."""
        raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        return self._accept(payload, raw, "application/json")

    def accept_raw(self, raw: bytes, content_type: str = "application/json") -> dict:
        """Retain even malformed JSON, without accepting it as a parsed event."""
        try:
            payload = json.loads(raw.decode("utf-8-sig"))
            if isinstance(payload, str):
                payload = json.loads(payload)
            return self._accept(payload, raw, content_type)
        except (UnicodeError, ValueError, RecursionError):
            raw_hash = hashlib.sha256(raw).hexdigest()
            payload = {"_personal_inbox_unparsed_raw_sha256": raw_hash}
            return self._accept(payload, raw, content_type, status="pending_schema", event_key="personal-raw:" + raw_hash)

    def _accept(self, payload: object, raw: bytes, content_type: str, *, status: str = "queued",
                event_key: str | None = None) -> dict:
        event_key = event_key or personal_event_key(payload)
        payload_json = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
        now = self.clock()
        if not isinstance(payload, dict):
            status = "pending_schema"
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT inbox_id,status FROM personal_callback_inbox WHERE event_key=?", (event_key,),
            ).fetchone()
            if existing:
                connection.execute(
                    "UPDATE personal_callback_inbox SET payload_json=?,updated_at=? WHERE inbox_id=?",
                    (payload_json, now, existing["inbox_id"]),
                )
                result = dict(existing)
                result.update(event_key=event_key, duplicate=True)
            else:
                inbox_id = uuid.uuid4().hex
                connection.execute(
                    "INSERT INTO personal_callback_inbox(inbox_id,event_key,payload_json,raw_payload,content_type,"
                    "status,next_attempt_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (inbox_id, event_key, payload_json, raw, str(content_type), status, now, now, now),
                )
                result = {"inbox_id": inbox_id, "event_key": event_key, "duplicate": False, "status": status}
        return result

    @staticmethod
    def _record(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        record = dict(row)
        record["payload"] = json.loads(record.pop("payload_json"))
        return record

    def get(self, inbox_id: str) -> dict | None:
        """Read one local record, including its original bytes and latest payload."""
        with closing(self._connect()) as connection:
            return self._record(connection.execute(
                "SELECT * FROM personal_callback_inbox WHERE inbox_id=?", (inbox_id,),
            ).fetchone())

    def list_events(self, *, status: str | None = None, limit: int = 100) -> list[dict]:
        """Inspect retained events without discarding pending or failed payloads."""
        query = "SELECT * FROM personal_callback_inbox"
        parameters = []
        if status is not None:
            query += " WHERE status=?"
            parameters.append(status)
        query += " ORDER BY created_at,inbox_id LIMIT ?"
        parameters.append(min(max(int(limit), 1), 10000))
        with closing(self._connect()) as connection:
            return [self._record(row) for row in connection.execute(query, parameters)]

    def requeue(self, inbox_id: str) -> bool:
        """Explicitly resume a retained schema/failed event after operator repair."""
        with closing(self._connect()) as connection, connection:
            changed = connection.execute(
                "UPDATE personal_callback_inbox SET status='queued',attempts=0,next_attempt_at=?,"
                "last_error='',updated_at=? WHERE inbox_id=? AND status IN ('failed','pending_schema')",
                (self.clock(), self.clock(), inbox_id),
            ).rowcount
        if changed:
            self.wake()
        return bool(changed)

    def _claim(self) -> dict | None:
        now = self.clock()
        lease_token = uuid.uuid4().hex
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE personal_callback_inbox SET status=CASE WHEN attempts>=? THEN 'failed' ELSE 'retry' END,"
                "next_attempt_at=?,lease_until=NULL,lease_token=NULL,last_error='worker lease expired',updated_at=? "
                "WHERE status='processing' AND lease_until<=?", (self.max_attempts, now, now, now),
            )
            row = connection.execute(
                "SELECT * FROM personal_callback_inbox WHERE status IN ('queued','retry') AND next_attempt_at<=? "
                "ORDER BY created_at,inbox_id LIMIT 1", (now,),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "UPDATE personal_callback_inbox SET status='processing',attempts=attempts+1,lease_until=?,"
                "lease_token=?,updated_at=? WHERE inbox_id=?",
                (now + self.lease_seconds, lease_token, now, row["inbox_id"]),
            )
            record = self._record(row)
            record.update(lease_token=lease_token, attempts=row["attempts"] + 1)
            return record

    def run_once(self, handler: Callable[[dict], dict]) -> bool:
        """Attempt one handoff; a nonempty handoff_receipt is the completion proof."""
        record = self._claim()
        if record is None:
            return False
        status, receipt, error = "retry", None, "workbench did not return a handoff receipt"
        resolved_handoffs = []
        try:
            result = handler(record["payload"])
            if isinstance(result, dict):
                receipt = result.get("handoff_receipt")
                if result.get("status") == "pending_schema":
                    status, receipt, error = "pending_schema", None, "callback schema requires confirmation"
                elif isinstance(receipt, str) and receipt.strip():
                    status, error = "delivered", ""
                    resolved_handoffs = result.get("resolved_handoffs", [])
                else:
                    receipt = None
        except Exception as exc:
            error = "handoff failed: " + type(exc).__name__
        now = self.clock()
        if status == "retry" and record["attempts"] >= self.max_attempts:
            status = "failed"
        delay = min(self.retry_base_seconds * 2 ** min(record["attempts"] - 1, 16),
                    float(USER_CONFIG["retry_max_seconds"]))
        with closing(self._connect()) as connection, connection:
            updated = connection.execute(
                "UPDATE personal_callback_inbox SET status=?,handoff_receipt=?,last_error=?,next_attempt_at=?,"
                "lease_until=NULL,lease_token=NULL,updated_at=? WHERE inbox_id=? AND lease_token=?",
                (status, receipt, error, now + delay, now, record["inbox_id"], record["lease_token"]),
            )
            if (updated.rowcount == 1 and status == "delivered" and isinstance(resolved_handoffs, list)
                    and isinstance(record["payload"], dict)):
                for resolved in resolved_handoffs[:1]:
                    if not isinstance(resolved, dict):
                        continue
                    resolved_key = resolved.get("event_key")
                    resolved_receipt = resolved.get("handoff_receipt")
                    if (not isinstance(resolved_key, str) or not isinstance(resolved_receipt, str)
                            or not 0 < len(resolved_receipt) <= 256):
                        continue
                    counterpart = connection.execute(
                        "SELECT payload_json FROM personal_callback_inbox WHERE event_key=? AND status='pending_schema'",
                        (resolved_key,),
                    ).fetchone()
                    if counterpart is None:
                        continue
                    paired = parse_personal_text_send_pair(
                        record["payload"], json.loads(counterpart[0]),
                        account_wxid=_identity(record["payload"].get("robot_id")),
                    )
                    if paired.get("event") is not None:
                        connection.execute(
                            "UPDATE personal_callback_inbox SET status='delivered',handoff_receipt=?,last_error='',"
                            "updated_at=? WHERE event_key=? AND status='pending_schema'",
                            (resolved_receipt, now, resolved_key),
                        )
        return True

    process_one = run_once

    def start(self, handler: Callable[[dict], dict]) -> None:
        """Start one background consumer; queued and expired work survive restart."""
        with self._thread_lock:
            if self._thread is not None and self._thread.is_alive():
                if self._stop.is_set():
                    raise RuntimeError("previous personal callback inbox worker is still stopping")
                return
            self._stop.clear()
            self._wake.set()

            def consume():
                while not self._stop.is_set():
                    try:
                        if self.run_once(handler):
                            continue
                    except Exception as exc:
                        logger.error("Personal callback inbox worker failed: %s", type(exc).__name__)
                    self._wake.wait(float(USER_CONFIG["poll_seconds"]))
                    self._wake.clear()

            self._thread = threading.Thread(target=consume, name="personal-callback-inbox", daemon=True)
            self._thread.start()

    def wake(self) -> None:
        """Notify a consumer without doing routing or network work in the caller."""
        self._wake.set()

    def stop(self, *, timeout: float = 2.0) -> None:
        """Stop intake processing, retaining any unfinished lease for safe recovery."""
        with self._thread_lock:
            self._stop.set()
            self._wake.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
