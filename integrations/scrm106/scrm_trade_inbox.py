from __future__ import annotations

import json
import os
import re
from contextlib import closing
from dataclasses import dataclass


PAGE_SIZE = 50
MESSAGE_SCOPE = "conversation_id=? AND account_id=? AND conversation_type='group'"
MESSAGE_COLUMNS = "id,message_id,sender_id,sender_name,content,message_type,direction,received_at,raw_json"


class TradeInboxError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.status = status


@dataclass(frozen=True)
class TradeInboxRoute:
    scope: str
    binding: str
    account: str
    group: str
    start_at: int

    @property
    def coordinates(self):
        return self.scope, self.binding, self.account, self.group


def trade_inbox_enabled(config):
    override = os.environ.get("SCRM_TRADE_INBOX_ENABLED")
    enabled = config.get("trade_inbox_enabled") is True if override is None else override == "1"
    return config.get("messaging_channel") == "wecom" and enabled


def trade_inbox_callback_allowed(event, route, client_id):
    data = event.get("data")
    if (route is None or event.get("channel") == "personal" or event.get("type") not in {11041, 11042}
            or not isinstance(data, dict) or data.get("conversation_id") != route.group
            or str(event.get("client")) != str(client_id) or not client_id):
        return False
    message_id = data.get("server_id") or data.get("local_id")
    sender, receiver = str(data.get("sender") or ""), str(data.get("receiver") or "")
    if (type(message_id) not in (str, int) or not 0 < len(str(message_id).strip()) <= 512
            or not sender or data.get("direction") == "out" and sender != route.account):
        return False
    return sender == route.account or receiver == route.account


def ensure_trade_inbox_schema(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS trade_inbox_reads (
        scope TEXT NOT NULL, binding_id TEXT NOT NULL, account_id TEXT NOT NULL,
        conversation_id TEXT NOT NULL, through_id INTEGER NOT NULL,
        PRIMARY KEY (scope,binding_id,account_id,conversation_id)
    )""")


def trade_inbox_sequence(value):
    if type(value) is str and re.fullmatch(r"[1-9][0-9]{0,18}", value):
        value = int(value)
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise TradeInboxError("invalid_message_cursor")
    return value


def wecom_message_data(raw):
    try:
        event = json.loads(raw)
        if event.get("channel") != "personal" and event.get("type") in {11041, 11042}:
            data = event.get("data")
            return data if isinstance(data, dict) else {}
    except (AttributeError, TypeError, ValueError, RecursionError):
        pass
    return {}


def wecom_message_time(data):
    timestamp = data.get("send_time")
    if type(timestamp) is str and re.fullmatch(r"[1-9][0-9]{0,12}", timestamp):
        timestamp = int(timestamp)
    if type(timestamp) is int and 0 < timestamp <= 9999999999999:
        return timestamp // 1000 if timestamp > 9999999999 else timestamp
    return None


def message_text(row, data):
    if row["message_type"] == "image":
        return "[图片]"
    if data.get("content_type") in (0, 2, "0", "2") and isinstance(data.get("content"), str):
        return data["content"]
    return row["content"] or ""


def message_timestamp(row, data):
    source = wecom_message_time(data)
    return (source, "sent") if source is not None else (row["received_at"], "received")


def _quote_reference(data, group):
    quote = data.get("quote")
    if quote in (None, "", {}, []):
        return None
    if not isinstance(quote, dict) or any(
        container.get("reply_conversation_id") not in (None, "", group) for container in (data, quote)
    ):
        return ""
    fields = quote.get("fields")
    if not isinstance(fields, list) or not 0 < len(fields) <= 64:
        return ""
    references = [field.get("utf8") for field in fields if isinstance(field, dict) and field.get("number") == 2]
    if (len(references) != 1 or not isinstance(references[0], str)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", references[0]) or int(references[0]) > 2**64 - 1):
        return ""
    return references[0]


class TradeInbox:
    def __init__(self, connect, route, *, local_read_only=False):
        self.connect = connect
        self.route = route
        self.local_read_only = local_read_only

    def group(self, group):
        if self.route is None or self.route.group != group:
            raise TradeInboxError("group_unavailable", 404)
        return group, self.route.account

    def _watermark(self, connection):
        if self.local_read_only:
            return 0
        row = connection.execute("SELECT through_id FROM trade_inbox_reads WHERE scope=? AND binding_id=? "
                                 "AND account_id=? AND conversation_id=?", self.route.coordinates).fetchone()
        return row[0] if row else 0

    def _unread(self, connection, coordinates):
        return connection.execute(
            f"SELECT MIN(id),COUNT(*) FROM messages WHERE {MESSAGE_SCOPE} AND direction='in' AND id>? AND received_at>=?",
            (*coordinates, self._watermark(connection), self.route.start_at),
        ).fetchone()

    def groups(self):
        if self.route is None:
            return []
        coordinates = self.group(self.route.group)
        with closing(self.connect()) as connection:
            name = connection.execute(
                "SELECT display_name FROM conversations WHERE conversation_id=? AND account_id=? AND conversation_type='group'",
                coordinates,
            ).fetchone()
            last = connection.execute(f"SELECT {MESSAGE_COLUMNS} FROM messages WHERE {MESSAGE_SCOPE} ORDER BY id DESC LIMIT 1",
                                      coordinates).fetchone()
            _, unread = self._unread(connection, coordinates)
        data = wecom_message_data(last["raw_json"]) if last else {}
        timestamp, source = message_timestamp(last, data) if last else (None, None)
        return [{"id": self.route.group, "name": (name[0] if name else "") or self.route.group, "detail": "",
                 "preview": message_text(last, data) if last else "", "unread": unread,
                 "timestamp": timestamp, "time_source": source, "latest_seq": last["id"] if last else None}]

    def _quote(self, connection, row, data):
        reference = _quote_reference(data, self.route.group)
        if reference is None:
            return None
        missing = {"seq": None, "text": "", "sender": ""}
        if not reference:
            return missing
        candidates = connection.execute(
            f"SELECT {MESSAGE_COLUMNS} FROM messages WHERE {MESSAGE_SCOPE} AND id<? "
            "AND CAST(json_extract(CASE WHEN json_valid(raw_json) THEN raw_json ELSE '{}' END, '$.data.clientMsgId') AS TEXT)=? LIMIT 2",
            (self.route.group, self.route.account, row["id"], reference),
        ).fetchall()
        if len(candidates) != 1:
            return missing
        original = candidates[0]
        original_data = wecom_message_data(original["raw_json"])
        if (original_data.get("conversation_id") != self.route.group
                or str(original_data.get("sender")) != str(original["sender_id"])
                or self.route.account not in (str(original_data.get("receiver")), str(original_data.get("sender")))):
            return missing
        return {"seq": original["id"], "text": message_text(original, original_data)[:140],
                "sender": original["sender_name"] or original["sender_id"] or ""}

    def _project(self, connection, row):
        data = wecom_message_data(row["raw_json"])
        timestamp, source = message_timestamp(row, data)
        return {"seq": row["id"], "id": row["message_id"], "sender": row["sender_name"] or row["sender_id"] or "",
                "text": message_text(row, data), "direction": "out" if row["direction"] == "out" else "in",
                "timestamp": timestamp, "time_source": source, "image": row["message_type"] == "image",
                "quote": self._quote(connection, row, data)}

    def messages(self, group, *, before=None, after=None, around=None):
        coordinates = self.group(group)
        if sum(cursor is not None for cursor in (before, after, around)) > 1:
            raise TradeInboxError("invalid_message_cursor")
        select = f"SELECT {MESSAGE_COLUMNS} FROM messages WHERE {MESSAGE_SCOPE}"
        with closing(self.connect()) as connection:
            first_unread, _ = self._unread(connection, coordinates)
            if before is None and after is None and around is None:
                around = first_unread
            if around is not None:
                cursor = trade_inbox_sequence(around)
                if not self._row(connection, coordinates, cursor):
                    raise TradeInboxError("message_unavailable", 404)
                older = connection.execute(select + " AND id<? ORDER BY id DESC LIMIT ?",
                                           (*coordinates, cursor, PAGE_SIZE // 4)).fetchall()
                newer = connection.execute(select + " AND id>=? ORDER BY id LIMIT ?",
                                           (*coordinates, cursor, PAGE_SIZE - len(older))).fetchall()
                rows = list(reversed(older)) + newer
            elif after is not None:
                rows = connection.execute(select + " AND id>? ORDER BY id LIMIT ?",
                                          (*coordinates, trade_inbox_sequence(after), PAGE_SIZE)).fetchall()
            else:
                tail = " AND id<?" if before is not None else ""
                arguments = (*coordinates, trade_inbox_sequence(before)) if before is not None else coordinates
                rows = list(reversed(connection.execute(select + tail + " ORDER BY id DESC LIMIT ?",
                                                        (*arguments, PAGE_SIZE)).fetchall()))
            metadata = {}
            for name, bound, row in (("has_older", "<", rows[:1]), ("has_newer", ">", rows[-1:])):
                metadata[name] = bool(row and connection.execute(
                    f"SELECT 1 FROM messages WHERE {MESSAGE_SCOPE} AND id{bound}? LIMIT 1", (*coordinates, row[0]["id"]),
                ).fetchone())
            return {"messages": [self._project(connection, row) for row in rows], "first_unread": first_unread, **metadata}

    @staticmethod
    def _row(connection, coordinates, sequence):
        return connection.execute(f"SELECT id,message_id,message_type FROM messages WHERE {MESSAGE_SCOPE} AND id=?",
                                  (*coordinates, trade_inbox_sequence(sequence))).fetchone()

    def mark_read(self, group, through):
        coordinates = self.group(group)
        with closing(self.connect()) as connection, connection:
            row = self._row(connection, coordinates, through)
            if not row:
                raise TradeInboxError("message_unavailable", 404)
            connection.execute("""INSERT INTO trade_inbox_reads VALUES (?,?,?,?,?)
                ON CONFLICT(scope,binding_id,account_id,conversation_id)
                DO UPDATE SET through_id=MAX(through_id,excluded.through_id)""", (*self.route.coordinates, row["id"]))

    def image_id(self, group, sequence):
        coordinates = self.group(group)
        with closing(self.connect()) as connection:
            row = self._row(connection, coordinates, sequence)
        if not row or row["message_type"] != "image" or not row["message_id"]:
            raise TradeInboxError("media_unavailable", 404)
        return row["message_id"]
