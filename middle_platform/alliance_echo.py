"""Reconcile native purchase quotes against read-only local SCRM observations."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .alliance_recall import TRACE_KIND
from .posting_compliance import wecom_event_id
from .wecom_group_outbound import WeComGroupOutbound


def quote_echo(connection, route, source_id, message_id, text, started_at):
    group, account, binding = route["group_id"], route["account_id"], route["binding_id"]
    if not text or source_id != wecom_event_id(binding, account, group, message_id):
        return None
    source = connection.execute(
        "SELECT messages.client_id, messages.raw_json, messages.send_time FROM messages "
        "JOIN middle_platform_source_outbox source ON source.message_id=messages.message_id "
        "AND source.conversation_id=messages.conversation_id AND source.account_id=messages.account_id "
        "WHERE messages.message_id=? AND messages.conversation_id=? AND messages.account_id=? "
        "AND messages.direction='in' AND messages.event_type=11041 AND source.scope=? AND source.binding_id=? "
        "AND source.event_id=? AND source.status='accepted'", (message_id, group, account, route["scope"], binding, source_id),
    ).fetchone()
    if not source:
        return None
    client, raw, occurred = source
    original = json.loads(raw)["data"]
    reference = str(original.get("clientMsgId", ""))
    if (not reference.isdecimal() or str(original.get("server_id")) != message_id
            or original.get("conversation_id") != group or str(original.get("receiver")) != account):
        return None
    candidates = connection.execute(
        "SELECT message_id,send_time,received_at,raw_json FROM messages WHERE conversation_id=? AND account_id=? "
        "AND sender_id=? AND client_id=? AND direction='out' AND event_type=11041 AND send_time BETWEEN ? AND ? "
        "LIMIT 101", (group, account, account, client, int(started_at), int(started_at) + 90),
    ).fetchall()
    if len(candidates) > 100:
        return None
    matched = []
    for identifier, sent, received, raw_echo in candidates:
        event = json.loads(raw_echo)
        data = event["data"]
        quote = data.get("quote")
        if (event.get("type") != 11041 or str(event.get("client")) != str(client)
                or data.get("is_self") is not True or data.get("is_revoked") is not False
                or data.get("conversation_id") != group or data.get("reply_conversation_id") != group
                or str(data.get("server_id")) != identifier or str(data.get("sender")) != account
                or not isinstance(quote, dict) or quote.get("status") != "wire_decoded"):
            continue
        references = [field.get("utf8") for field in quote.get("fields", [])
                      if isinstance(field, dict) and field.get("number") == 2]
        display = quote.get("display_text")
        if (references != [reference] or not isinstance(display, str)
                or display.partition("\n------\n")[2] != text or not data.get("content", "").endswith(display)):
            continue
        matched.append({"proof": "local_echo_confirmed", "message_id": identifier, "sent_at": sent,
                        "received_at": received, "source_to_echo_ms": (sent - occurred) * 1000})
    return matched[0] if len(matched) == 1 else None


class PurchaseEchoMonitor:
    def __init__(self, store, database, binding, started_at):
        self.store, self.binding, self.started_at = store, binding, started_at
        self.uri = Path(database).as_uri() + "?mode=ro"
        self.checked_at = 0

    def reconcile(self, now):
        if now - self.checked_at < 5:
            return
        self.checked_at = now
        with closing(self.store.connect()) as work:
            rows = work.execute(
                "SELECT id,body,version FROM trade_entities WHERE scope=? AND kind=? AND created_at>=? "
                "AND json_extract(body,'$.status')='unknown' AND json_type(body,'$.local_echo') IS NULL "
                "ORDER BY created_at DESC LIMIT 32", (self.store.scope, TRACE_KIND, max(self.started_at, now - 180)),
            ).fetchall()
        if not rows:
            return
        with closing(sqlite3.connect(self.uri, uri=True, timeout=1)) as scrm:
            scrm.execute("PRAGMA query_only=ON")
            for key, body, version in rows:
                trace = json.loads(body)
                route = trace["route"]
                if any(route.get(field) != value for field, value in self.binding.items()):
                    continue
                attempt = self.store.get(WeComGroupOutbound.kind, trace["action_key"])
                if (not attempt or attempt.get("route") != route or attempt.get("operation") != "native_quote"
                        or attempt.get("status") != "unknown" or attempt.get("steps") != {"quote": "unknown"}
                        or attempt.get("purchase_event_id") != trace["source_event_id"]):
                    continue
                echo = quote_echo(scrm, route, trace["source_event_id"], attempt["quoted_message_id"],
                                  trace.get("reply_text"), attempt["attempted_at"])
                if echo:
                    self.store.put(TRACE_KIND, key, {**trace, "local_echo": echo}, expected_version=version)
