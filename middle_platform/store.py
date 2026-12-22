"""Durable, scope-bound trade state, evidence and side-effect reservations."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from typing import Any, Callable, Iterator


def encode(value: Any) -> str:
    """Produce stable JSON for persisted events and idempotency comparisons."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class TradeConflict(ValueError):
    """A reviewed version or immutable event/action identity no longer matches."""


class TradeStore:
    """Keep business state atomic without contacting external dependencies."""

    def __init__(self, connect: Callable | str | Path, scope: str, *, clock: Callable = time.time):
        if not isinstance(scope, str) or not scope.strip():
            raise ValueError("trade scope is required")
        self.scope = scope
        self.clock = clock
        self.action_guard = None
        self.connect = connect if callable(connect) else lambda: sqlite3.connect(str(connect), timeout=30)
        self._local = threading.local()
        initial = self.connect()
        try:
            initial.execute("PRAGMA busy_timeout=30000")
            initial.execute("PRAGMA journal_mode=WAL")
        finally:
            initial.close()
        with self.transaction() as connection:
            for statement in (
                "CREATE TABLE IF NOT EXISTS trade_entities (scope TEXT NOT NULL,kind TEXT NOT NULL,"
                "id TEXT NOT NULL,body TEXT NOT NULL,version INTEGER NOT NULL,created_at REAL NOT NULL,"
                "updated_at REAL NOT NULL,PRIMARY KEY(scope,kind,id))",
                "CREATE TABLE IF NOT EXISTS trade_events (scope TEXT NOT NULL,event_key TEXT NOT NULL,"
                "payload TEXT NOT NULL,result TEXT NOT NULL,created_at REAL NOT NULL,PRIMARY KEY(scope,event_key))",
                "CREATE TABLE IF NOT EXISTS trade_actions (scope TEXT NOT NULL,action_key TEXT NOT NULL,"
                "kind TEXT NOT NULL,subject TEXT NOT NULL,group_id TEXT NOT NULL,merchant_id TEXT NOT NULL,"
                "payload TEXT NOT NULL,state TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,due_at REAL NOT NULL,"
                "lease_until REAL NOT NULL DEFAULT 0,lease_token TEXT NOT NULL DEFAULT '',outcome TEXT NOT NULL "
                "DEFAULT '{}',created_at REAL NOT NULL,updated_at REAL NOT NULL,PRIMARY KEY(scope,action_key))",
                "CREATE INDEX IF NOT EXISTS trade_action_due ON trade_actions(scope,state,due_at)",
                "CREATE TABLE IF NOT EXISTS trade_evidence (scope TEXT NOT NULL,event_key TEXT NOT NULL,"
                "name TEXT NOT NULL,group_id TEXT NOT NULL,subject TEXT NOT NULL,source TEXT NOT NULL,"
                "data TEXT NOT NULL,created_at REAL NOT NULL,PRIMARY KEY(scope,event_key))",
            ):
                connection.execute(statement)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(trade_actions)")}
            if "version" not in columns:
                connection.execute("ALTER TABLE trade_actions ADD COLUMN version INTEGER NOT NULL DEFAULT 1")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialize mutations across processes and support nested store calls."""
        active = getattr(self._local, "connection", None)
        if active is not None:
            yield active
            return
        connection = self.connect()
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        self._local.connection = connection
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            self._local.connection = None
            connection.close()

    def get(self, kind: str, identifier: str) -> dict | None:
        """Load an entity in this deployment scope."""
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM trade_entities WHERE scope=? AND kind=? AND id=?",
                                     (self.scope, kind, identifier)).fetchone()
        return {**json.loads(row["body"]), "id": row["id"], "_version": row["version"],
                "created_at": row["created_at"], "updated_at": row["updated_at"]} if row else None

    def put(self, kind: str, identifier: str, body: dict, *, expected_version: int | None = None) -> dict:
        """Write an entity with optional optimistic concurrency control."""
        if not isinstance(kind, str) or not kind or not isinstance(identifier, str) or not identifier or not isinstance(body, dict):
            raise ValueError("invalid trade entity")
        content = {key: value for key, value in body.items() if key not in {"id", "_version", "created_at", "updated_at"}}
        with self.transaction() as connection:
            existing = self.get(kind, identifier)
            version = existing["_version"] if existing else 0
            if expected_version is not None and (type(expected_version) is not int or version != expected_version):
                raise TradeConflict("trade entity changed after review")
            timestamp = float(self.clock())
            connection.execute("INSERT INTO trade_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(scope,kind,id) "
                               "DO UPDATE SET body=excluded.body,version=excluded.version,updated_at=excluded.updated_at",
                               (self.scope, kind, identifier, encode(content), version + 1,
                                existing["created_at"] if existing else timestamp, timestamp))
            return self.get(kind, identifier)

    def list(self, kind: str) -> list[dict]:
        """List one entity kind in stable creation order."""
        with self.transaction() as connection:
            rows = connection.execute("SELECT * FROM trade_entities WHERE scope=? AND kind=? ORDER BY created_at,id",
                                      (self.scope, kind)).fetchall()
        return [{**json.loads(row["body"]), "id": row["id"], "_version": row["version"],
                 "created_at": row["created_at"], "updated_at": row["updated_at"]} for row in rows]

    def event(self, event_key: str) -> dict | None:
        """Return a previously committed processing receipt."""
        record = self.event_record(event_key)
        return record["result"] if record else None

    def event_record(self, event_key: str) -> dict | None:
        """Load both the original input and receipt to detect identity reuse."""
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM trade_events WHERE scope=? AND event_key=?",
                                     (self.scope, event_key)).fetchone()
        return {**dict(row), "payload": json.loads(row["payload"]), "result": json.loads(row["result"])} if row else None

    def finish_event(self, event_key: str, payload: dict, result: dict) -> None:
        """Commit an immutable event identity; equivalent replays are harmless."""
        with self.transaction() as connection:
            prior = self.event_record(event_key)
            if prior:
                if encode(prior["payload"]) != encode(payload) or encode(prior["result"]) != encode(result):
                    raise TradeConflict("event identity was reused with different content")
                return
            connection.execute("INSERT INTO trade_events VALUES(?,?,?,?,?)",
                               (self.scope, event_key, encode(payload), encode(result), float(self.clock())))

    def audit(self, event_key: str, name: str, group_id: str, subject: str = "", source: str = "", data: dict | None = None) -> None:
        """Append evidence without equating requests, writes and delivery."""
        with self.transaction() as connection:
            connection.execute("INSERT OR IGNORE INTO trade_evidence VALUES(?,?,?,?,?,?,?,?)",
                               (self.scope, event_key, name, group_id, subject, source, encode(data or {}), float(self.clock())))

    def evidence(self) -> list[dict]:
        """Return source-labelled evidence for operational review."""
        with self.transaction() as connection:
            rows = connection.execute("SELECT * FROM trade_evidence WHERE scope=? ORDER BY created_at,event_key",
                                      (self.scope,)).fetchall()
        return [{**dict(row), "data": json.loads(row["data"])} for row in rows]

    def queue(self, key: str, kind: str, subject: str, payload: dict, due_at: float | None = None,
              group_id: str = "", merchant_id: str = "") -> dict:
        """Reserve an immutable operation before any external side effect."""
        if not key or not kind or not isinstance(payload, dict):
            raise ValueError("invalid action")
        with self.transaction() as connection:
            current = self.action(key)
            if current:
                expected = (kind, subject, group_id, merchant_id, encode(payload))
                actual = (current["kind"], current["subject"], current["group_id"], current["merchant_id"], encode(current["payload"]))
                if actual != expected:
                    raise TradeConflict("action identity was reused with different content")
                return current
            timestamp = float(self.clock())
            connection.execute("INSERT INTO trade_actions (scope,action_key,kind,subject,group_id,merchant_id,payload,"
                               "state,due_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'queued',?,?,?)",
                               (self.scope, key, kind, subject, group_id, merchant_id, encode(payload),
                                timestamp if due_at is None else due_at, timestamp, timestamp))
            return self.action(key)

    def action(self, key: str) -> dict | None:
        """Load an action and its execution/reconciliation state."""
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM trade_actions WHERE scope=? AND action_key=?", (self.scope, key)).fetchone()
        return self._action(row) if row else None

    @staticmethod
    def _action(row: sqlite3.Row) -> dict:
        result = dict(row)
        result["payload"] = json.loads(result["payload"])
        result["outcome"] = json.loads(result["outcome"])
        result["_version"] = result["version"]
        return result

    def actions(self, states: tuple | None = None) -> list[dict]:
        """List reserved operations, optionally selecting execution states."""
        with self.transaction() as connection:
            rows = connection.execute("SELECT * FROM trade_actions WHERE scope=? ORDER BY created_at,action_key",
                                      (self.scope,)).fetchall()
        return [self._action(row) for row in rows if states is None or row["state"] in states]

    def waiting_batches(self, subject: str) -> list[dict]:
        """Find open merge windows without loading processed message history."""
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT batch.id, batch.body FROM trade_actions AS action JOIN trade_entities AS batch "
                "ON batch.scope=action.scope AND batch.kind='batch' AND batch.id=json_extract(action.payload,'$.batch_id') "
                "WHERE action.scope=? AND action.state='queued' AND action.due_at>=? "
                "AND action.kind='batch_work' AND action.subject=? AND json_extract(batch.body,'$.state')='waiting' "
                "ORDER BY batch.created_at,batch.rowid", (self.scope, self.clock(), subject)).fetchall()
        return [{**json.loads(row["body"]), "id": row["id"]} for row in rows]

    def pending_batch_work(self, *, started_after=None) -> list[tuple[str, str, bool]]:
        """List due internal batches by priority. Claim still checks the current action guard."""
        active = getattr(self._local, "connection", None)
        with nullcontext(active) if active is not None else closing(self.connect()) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "WITH pending AS (SELECT action.action_key, action.state, action.due_at, batch.id, "
                "COALESCE(json_extract(batch.body, '$.assistant_mentioned'), 0) AS priority, "
                "row_number() OVER (PARTITION BY coalesce(json_extract(batch.body,'$.purchase_stream'), batch.id) "
                "ORDER BY batch.rowid) AS position "
                "FROM trade_actions AS action JOIN trade_entities AS batch ON batch.scope=action.scope "
                "AND batch.kind='batch' AND batch.id=json_extract(action.payload, '$.batch_id') "
                "WHERE action.scope=? AND action.state IN ('queued','executing') AND action.kind='batch_work' "
                "AND (? IS NULL OR batch.created_at>?) "
                "AND NOT coalesce(json_extract(batch.body, '$.human_paused'),0) "
                "AND json_extract(batch.body, '$.state') IN ('waiting','processing') "
                ") SELECT * FROM pending WHERE position=1 AND state='queued' AND due_at<=? "
                "ORDER BY priority DESC, due_at, action_key", (self.scope, started_after, started_after, self.clock())).fetchall()
        return [(row["action_key"], row["id"], bool(row["priority"])) for row in rows]

    def recover_batch_work(self, *, startup=False, running=()) -> None:
        """Resume orphaned internal leases only, leaving all channel actions untouched."""
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT action_key FROM trade_actions WHERE scope=? AND kind='batch_work' "
                "AND state IN ('executing','unknown') AND (? OR state='unknown' OR lease_until<=?)",
                (self.scope, startup, self.clock())).fetchall()
            for row in rows:
                if row["action_key"] not in running:
                    self.settle(row["action_key"], "queued", {"restart_resume" if startup else "internal_resume": True})

    def due(self, kinds: tuple | None = None, *, limit: int = 100) -> list[dict]:
        """Select bounded due work without claiming it."""
        return sorted((item for item in self.actions(("queued",)) if item["due_at"] <= self.clock()
                       and (kinds is None or item["kind"] in kinds)
                       and (self.action_guard is None or self.action_guard(item))), key=lambda item: (item["due_at"], item["action_key"]))[:limit]

    def reschedule(self, key: str, due_at: float) -> bool:
        """Move queued internal work without altering its identity or payload."""
        with self.transaction() as connection:
            changed = connection.execute("UPDATE trade_actions SET due_at=?,updated_at=?,version=version+1 WHERE scope=? AND action_key=? "
                                         "AND state='queued'", (due_at, self.clock(), self.scope, key))
            return bool(changed.rowcount)

    def recover_expired(self, key: str | None = None) -> int:
        """Mark expired external work unknown so it must be inspected first."""
        with self.transaction() as connection:
            timestamp = float(self.clock())
            query = "UPDATE trade_actions SET state='unknown',lease_token='',updated_at=?,version=version+1 " \
                    "WHERE scope=? AND state='executing' AND lease_until<=?"
            arguments = (timestamp, self.scope, timestamp)
            if key is not None:
                query += " AND action_key=?"
                arguments += (key,)
            changed = connection.execute(query, arguments)
            return changed.rowcount

    def claim(self, key: str, lease_seconds: int = 120) -> dict | None:
        """Acquire an action once; expired work is never blindly retried."""
        with self.transaction() as connection:
            self.recover_expired(key)
            action = self.action(key)
            if action is None or self.action_guard is not None and not self.action_guard(action):
                return None
            timestamp = float(self.clock())
            token = uuid.uuid4().hex
            changed = connection.execute("UPDATE trade_actions SET state='executing',attempts=attempts+1,version=version+1,lease_token=?,"
                                         "lease_until=?,updated_at=? WHERE scope=? AND action_key=? AND state='queued' AND due_at<=?",
                                         (token, timestamp + lease_seconds, timestamp, self.scope, key, timestamp))
            return self.action(key) if changed.rowcount else None

    def settle(self, key: str, state: str, outcome: dict, *, token: str | None = None) -> bool:
        """Finish the lease or reconcile an uncertain operation."""
        if state not in {"queued", "submitted", "unknown", "confirmed", "failed", "cancelled", "blocked"}:
            raise ValueError("invalid trade action state")
        with self.transaction() as connection:
            current = self.action(key)
            if not current or (token is not None and (current["lease_token"] != token or current["state"] != "executing")):
                return False
            if current["state"] in {"confirmed", "cancelled"}:
                return False
            connection.execute("UPDATE trade_actions SET state=?,outcome=?,lease_until=0,lease_token='',updated_at=?,version=version+1 "
                               "WHERE scope=? AND action_key=?", (state, encode(outcome), self.clock(), self.scope, key))
            return True
