"""Independent machine endpoint for one approved WeCom plain-text route."""

import hmac
import json
import os
import re
import time
from contextlib import closing
from pathlib import Path

from scrm_middle_platform import ChannelExecutionError, _identifier


PATH = "/v1/channel/wecom-manual-group-notice"
PREFIX = "MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_"
ADDRESS = ("scope", "account_id", "binding_id", "group_id")
REQUEST_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
TARGET_FIELDS = {*ADDRESS, "operator", "role"}
SEND_FIELDS = TARGET_FIELDS | {"text", "kind", "request_id", "expires_at"}
MAX_LIFETIME = 60


def public_result(value, secret, *, depth=0):
    if depth >= 5:
        return "[truncated]"
    if isinstance(value, dict):
        return {str(field)[:100].replace(secret, "[redacted]"): (
            "[redacted]" if re.search(r"key|token|secret|authorization|cookie|password|credential", str(field), re.I)
            else public_result(item, secret, depth=depth + 1)) for field, item in list(value.items())[:40]}
    if isinstance(value, list):
        return [public_result(item, secret, depth=depth + 1) for item in value[:20]]
    if isinstance(value, str):
        return "[opaque response omitted]" if depth == 0 else value.replace(secret, "[redacted]")[:500]
    return value if type(value) in (int, bool) or value is None else "[unsupported value]"


class ManualGroupNotice:
    def __init__(self, connect, read_only, identity, probe, command, lock, *, verifier=None, clock=time.time, environ=None):
        self.connect, self.identity, self.probe, self.command = connect, identity, probe, command
        self.read_only = read_only
        self.lock, self.verifier, self.clock = lock, verifier, clock
        self.environ = os.environ if environ is None else environ

    def authorize(self, authorization):
        if self.environ.get(PREFIX + "ENABLED") != "true":
            raise ChannelExecutionError("manual_notice_disabled", 403)
        try:
            path = Path(self.environ.get(PREFIX + "KEY_FILE", ""))
            if not path.is_absolute():
                raise ValueError
            with path.open("rb") as stream:
                raw = stream.read(513)
            key = raw.decode("ascii").strip()
            if len(raw) > 512 or not re.fullmatch(r"[!-~]{32,256}", key):
                raise ValueError
            if key in (self.environ.get(name, "").strip() for name in ("MIDDLE_PLATFORM_API_KEY", "MIDDLE_PLATFORM_EXECUTOR_KEY")):
                raise ValueError
            quote_key = self.environ.get("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE", "")
            if quote_key:
                other = Path(quote_key)
                if other.resolve() == path.resolve():
                    raise ValueError
                if other.is_absolute() and other.is_file():
                    with other.open("rb") as stream:
                        if stream.read(513).strip() == key.encode("ascii"):
                            raise ValueError
        except (OSError, ValueError):
            raise ChannelExecutionError("manual_notice_key_unavailable", 401) from None
        if not isinstance(authorization, str) or not authorization.isascii() or not hmac.compare_digest(authorization, "Bearer " + key):
            raise ChannelExecutionError("manual_notice_unauthorized", 401)
        return key

    def _validate(self, body, fields):
        try:
            if not isinstance(body, dict) or body.keys() != fields:
                raise ValueError
            for field in (*ADDRESS, "operator"):
                _identifier(body[field], field)
            if not body["group_id"].startswith("R:") or len(body["group_id"]) <= 2 or body["role"] not in ("admin", "operator"):
                raise ValueError
            if "request_id" in fields and (not isinstance(body["request_id"], str) or not REQUEST_ID.fullmatch(body["request_id"])):
                raise ValueError
            if fields == SEND_FIELDS:
                text = body["text"]
                if (body["kind"] != "group_notice" or type(body["expires_at"]) is not int or not isinstance(text, str)
                        or not 0 < len(text) <= 2000 or text != text.strip()
                        or any(not char.isprintable() and char not in "\r\n\t" for char in text)):
                    raise ValueError
        except ValueError:
            raise ChannelExecutionError("manual_notice_invalid_fields", 400) from None

    def _current(self, body, authorization):
        self.authorize(authorization)
        if body["operator"] not in self.environ.get(PREFIX + "OPERATORS", "").split(","):
            raise ChannelExecutionError("manual_notice_operator_not_allowed", 403)
        if body["group_id"] != self.environ.get(PREFIX + "GROUP"):
            raise ChannelExecutionError("manual_notice_route_not_allowed", 403)
        if "expires_at" in body and not self.clock() < body["expires_at"] <= self.clock() + MAX_LIFETIME:
            raise ChannelExecutionError("manual_notice_expired", 403)
        route, session = self.identity()
        if tuple(body[field] for field in ADDRESS) != route:
            raise ChannelExecutionError("manual_notice_route_mismatch", 403)
        if self.verifier is None:
            raise ChannelExecutionError("manual_notice_receipt_contract_unverified", 503)
        return session

    def _check(self, body, authorization):
        session = self._current(body, authorization)
        if not self.probe(session, body["account_id"]):
            raise ChannelExecutionError("manual_notice_client_offline", 403)
        if self._current(body, authorization) != session:
            raise ChannelExecutionError("manual_notice_identity_changed", 403)
        return session

    @staticmethod
    def _initialize(connection):
        connection.execute("""CREATE TABLE IF NOT EXISTS manual_group_notices
            (request_id TEXT PRIMARY KEY, action_json TEXT NOT NULL, receipt_json TEXT NOT NULL)""")

    @staticmethod
    def _read(connection, request_id):
        row = connection.execute("SELECT action_json,receipt_json FROM manual_group_notices WHERE request_id=?",
                                 (request_id,)).fetchone()
        return (json.loads(row[0]), json.loads(row[1])) if row else (None, None)

    def get(self, body, authorization):
        self.authorize(authorization)
        if "request_id" not in body:
            self._validate(body, TARGET_FIELDS)
            with self.lock:
                self._check(body, authorization)
            return {"available": True, **body}
        self._validate(body, TARGET_FIELDS | {"request_id"})
        with closing(self.read_only()) as connection:
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_group_notices'").fetchone():
                raise ChannelExecutionError("manual_notice_not_found", 404)
            previous, result = self._read(connection, body["request_id"])
        if previous is None or any(previous[field] != body[field] for field in body):
            raise ChannelExecutionError("manual_notice_not_found", 404)
        return result

    def send(self, body, authorization):
        secret = self.authorize(authorization)
        self._validate(body, SEND_FIELDS)
        request_id = body["request_id"]
        action = {field: body[field] for field in SEND_FIELDS - {"expires_at"}}
        with self.lock:
            with closing(self.connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                self._initialize(connection)
                previous, result = self._read(connection, request_id)
                if previous is not None:
                    if previous != action:
                        raise ChannelExecutionError("manual_notice_request_conflict", 409)
                    return result
                session = self._check(body, authorization)
                receipt = {**action, "expires_at": body["expires_at"], "status": "unknown", "receiver_visible": False,
                           "reason": "manual_notice_submission_uncertain", "reserved_at": self.clock(),
                           "result_at": None, "raw_result": None}
                connection.execute("INSERT INTO manual_group_notices VALUES (?,?,?)",
                                   (request_id, json.dumps(action), json.dumps(receipt)))
            try:
                if self._check(body, authorization) != session:
                    raise ChannelExecutionError("manual_notice_identity_changed", 403)
            except ChannelExecutionError as error:
                receipt.update(status="not_submitted", reason=error.code)
            else:
                try:
                    raw = self.command(session, body["group_id"], body["text"])
                    receipt["raw_result"] = public_result(raw, secret)
                    verdict = self.verifier(raw, session, action)
                    if verdict == "submitted":
                        receipt.update(status=verdict, reason="manual_notice_delivery_unverified")
                    elif verdict == "failed":
                        receipt.update(status=verdict, reason="manual_notice_channel_rejected")
                    else:
                        receipt["reason"] = "manual_notice_unverified_channel_result"
                except Exception:
                    receipt["reason"] = "manual_notice_channel_outcome_unknown"
            receipt["result_at"] = self.clock()
            with closing(self.connect()) as connection, connection:
                connection.execute("UPDATE manual_group_notices SET receipt_json=? WHERE request_id=?",
                                   (json.dumps(receipt), request_id))
            return receipt
