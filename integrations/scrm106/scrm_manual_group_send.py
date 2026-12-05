"""Independent machine endpoint for one approved WeCom plain-text route."""

import hmac
import hashlib
import json
import math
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
TARGETED_PATH = "/v1/channel/wecom-manual-group-targeted"
TARGETED_PREFIX = "MIDDLE_PLATFORM_MANUAL_GROUP_TARGETED_"
TARGETED_SEND_FIELDS = SEND_FIELDS | {"merchant_id", "member_id", "membership_id", "target_revision", "target_epoch", "target_proof"}
SOURCE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
REVISION = re.compile(r"[0-9a-f]{64}")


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
    prefix = PREFIX
    reason_prefix = "manual_notice"
    kind = "group_notice"
    send_fields = SEND_FIELDS
    table = "manual_group_notices"

    def __init__(self, connect, read_only, identity, probe, command, lock, *, verifier=None, clock=time.time, environ=None):
        self.connect, self.identity, self.probe, self.command = connect, identity, probe, command
        self.read_only = read_only
        self.lock, self.verifier, self.clock = lock, verifier, clock
        self.environ = os.environ if environ is None else environ

    def authorize(self, authorization):
        if self.environ.get(self.prefix + "ENABLED") != "true":
            raise ChannelExecutionError(self.reason_prefix + "_disabled", 403)
        try:
            path = Path(self.environ.get(self.prefix + "KEY_FILE", ""))
            if not path.is_absolute():
                raise ValueError
            with path.open("rb") as stream:
                raw = stream.read(513)
            key = raw.decode("ascii").strip()
            if len(raw) > 512 or not re.fullmatch(r"[!-~]{32,256}", key):
                raise ValueError
            if key in (self.environ.get(name, "").strip() for name in ("MIDDLE_PLATFORM_API_KEY", "MIDDLE_PLATFORM_EXECUTOR_KEY")):
                raise ValueError
            for variable in ("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE", "MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_KEY_FILE",
                             PREFIX + "KEY_FILE", TARGETED_PREFIX + "KEY_FILE"):
                configured = self.environ.get(variable, "")
                if not configured or variable == self.prefix + "KEY_FILE":
                    continue
                other = Path(configured)
                if other.resolve() == path.resolve():
                    raise ValueError
                if other.is_absolute() and other.is_file():
                    with other.open("rb") as stream:
                        if stream.read(513).strip() == key.encode("ascii"):
                            raise ValueError
        except (OSError, ValueError):
            raise ChannelExecutionError(self.reason_prefix + "_key_unavailable", 401) from None
        if not isinstance(authorization, str) or not authorization.isascii() or not hmac.compare_digest(authorization, "Bearer " + key):
            raise ChannelExecutionError(self.reason_prefix + "_unauthorized", 401)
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
            if fields == self.send_fields:
                text = body["text"]
                if (body["kind"] != self.kind or type(body["expires_at"]) is not int or not isinstance(text, str)
                        or not 0 < len(text) <= 2000 or text != text.strip()
                        or any(not char.isprintable() and char not in "\r\n\t" for char in text)):
                    raise ValueError
        except ValueError:
            raise ChannelExecutionError(self.reason_prefix + "_invalid_fields", 400) from None

    def _current(self, body, authorization):
        self.authorize(authorization)
        if body["operator"] not in self.environ.get(self.prefix + "OPERATORS", "").split(","):
            raise ChannelExecutionError(self.reason_prefix + "_operator_not_allowed", 403)
        if body["group_id"] != self.environ.get(self.prefix + "GROUP"):
            raise ChannelExecutionError(self.reason_prefix + "_route_not_allowed", 403)
        if "expires_at" in body and not self.clock() < body["expires_at"] <= self.clock() + MAX_LIFETIME:
            raise ChannelExecutionError(self.reason_prefix + "_expired", 403)
        route, session = self.identity()
        if tuple(body[field] for field in ADDRESS) != route:
            raise ChannelExecutionError(self.reason_prefix + "_route_mismatch", 403)
        if self.verifier is None:
            raise ChannelExecutionError(self.reason_prefix + "_receipt_contract_unverified", 503)
        return session

    def _check(self, body, authorization):
        session = self._current(body, authorization)
        if not self.probe(session, body["account_id"]):
            raise ChannelExecutionError(self.reason_prefix + "_client_offline", 403)
        if self._current(body, authorization) != session:
            raise ChannelExecutionError(self.reason_prefix + "_identity_changed", 403)
        return session

    def _initialize(self, connection):
        connection.execute(f"""CREATE TABLE IF NOT EXISTS {self.table}
            (request_id TEXT PRIMARY KEY, action_json TEXT NOT NULL, receipt_json TEXT NOT NULL)""")

    def _read(self, connection, request_id):
        row = connection.execute(f"SELECT action_json,receipt_json FROM {self.table} WHERE request_id=?",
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
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (self.table,)).fetchone():
                raise ChannelExecutionError(self.reason_prefix + "_not_found", 404)
            previous, result = self._read(connection, body["request_id"])
        if previous is None or any(previous[field] != body[field] for field in body):
            raise ChannelExecutionError(self.reason_prefix + "_not_found", 404)
        return result

    def send(self, body, authorization):
        secret = self.authorize(authorization)
        self._validate(body, self.send_fields)
        request_id = body["request_id"]
        action = {field: body[field] for field in self.send_fields - {"expires_at"}}
        with self.lock:
            with closing(self.connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                self._initialize(connection)
                previous, result = self._read(connection, request_id)
                if previous is not None:
                    if previous != action:
                        raise ChannelExecutionError(self.reason_prefix + "_request_conflict", 409)
                    return result
                session = self._check(body, authorization)
                receipt = {**action, "expires_at": body["expires_at"], "status": "unknown", "receiver_visible": False,
                           "reason": self.reason_prefix + "_submission_uncertain", "reserved_at": self.clock(),
                           "result_at": None, "raw_result": None}
                connection.execute(f"INSERT INTO {self.table} VALUES (?,?,?)",
                                   (request_id, json.dumps(action), json.dumps(receipt)))
            try:
                if self._check(body, authorization) != session:
                    raise ChannelExecutionError(self.reason_prefix + "_identity_changed", 403)
            except ChannelExecutionError as error:
                receipt.update(status="not_submitted", reason=error.code)
            else:
                try:
                    raw = self._execute(session, body)
                    receipt["raw_result"] = public_result(raw, secret)
                    verdict = self.verifier(raw, session, action)
                    if verdict == "submitted":
                        receipt.update(status=verdict, reason=self.reason_prefix + "_delivery_unverified")
                    elif verdict == "failed":
                        receipt.update(status=verdict, reason=self.reason_prefix + "_channel_rejected")
                    else:
                        receipt["reason"] = self.reason_prefix + "_unverified_channel_result"
                except Exception:
                    receipt["reason"] = self.reason_prefix + "_channel_outcome_unknown"
            receipt["result_at"] = self.clock()
            with closing(self.connect()) as connection, connection:
                connection.execute(f"UPDATE {self.table} SET receipt_json=? WHERE request_id=?",
                                   (json.dumps(receipt), request_id))
            return receipt

    def _execute(self, session, body):
        return self.command(session, body["group_id"], body["text"])


def _stable_source(source):
    if not isinstance(source, dict):
        raise ValueError("missing target source")
    fields = {"id", "domain", "version"} | ({"dataset_id"} if source.get("domain") == "synthetic" else set())
    if (set(source) != fields or source.get("domain") not in {"provider", "synthetic"}
            or any(not isinstance(source[field], str) or not SOURCE_ID.fullmatch(source[field]) for field in fields - {"domain"})):
        raise ValueError("unverified target source")
    return dict(source)


def _observed_source(source, now):
    if not isinstance(source, dict) or "observed_at" not in source:
        raise ValueError("missing source observation")
    observed = source["observed_at"]
    if type(observed) not in (int, float) or not math.isfinite(observed) or not 0 < observed <= now:
        raise ValueError("invalid source observation")
    return _stable_source({field: value for field, value in source.items() if field != "observed_at"})


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _technical_target(value, route, now):
    if not isinstance(value, dict) or set(value) != {"route", "roster", "mentions"} or value["route"] != route:
        raise ValueError("invalid target route")
    roster, mentions = value["roster"], value["mentions"]
    if (not isinstance(roster, dict) or set(roster) != {"source", "current", "complete", "members"}
            or roster["current"] is not True or roster["complete"] is not True
            or not isinstance(mentions, dict) or set(mentions) != {"source", "current", "permission_checked", "members"}
            or mentions["current"] is not True or mentions["permission_checked"] is not True):
        raise ValueError("incomplete target evidence")
    roster_source, mention_source = _observed_source(roster["source"], now), _observed_source(mentions["source"], now)
    members, permissions = {}, {}
    for items in (roster["members"], mentions["members"]):
        if not isinstance(items, list) or len(items) > 1000:
            raise ValueError("invalid target members")
    for member in roster["members"]:
        if (not isinstance(member, dict) or set(member) != {"member_id", "membership_id", "nickname", "current", "verified"}
                or member["member_id"] in members or member["current"] is not True or member["verified"] is not True
                or not isinstance(member["nickname"], str) or len(member["nickname"]) > 200
                or any(not character.isprintable() for character in member["nickname"])):
            raise ValueError("unverified target membership")
        _identifier(member["member_id"], "member_id")
        _identifier(member["membership_id"], "membership_id")
        members[member["member_id"]] = dict(member)
    for permission in mentions["members"]:
        if (not isinstance(permission, dict) or set(permission) != {"member_id", "membership_id", "mentionable"}
                or permission["member_id"] in permissions or permission["member_id"] not in members
                or members[permission["member_id"]]["membership_id"] != permission["membership_id"]
                or type(permission["mentionable"]) is not bool):
            raise ValueError("unverified mention permission")
        permissions[permission["member_id"]] = dict(permission)
    return members, permissions, {"roster_source": roster_source, "mentions_source": mention_source,
        "roster_digest": _digest(sorted((member["member_id"], member["membership_id"]) for member in members.values())),
        "mentions_digest": _digest(sorted((member["member_id"], member["membership_id"], member["mentionable"])
                                          for member in permissions.values()))}


class ManualGroupTargeted(ManualGroupNotice):
    prefix = TARGETED_PREFIX
    reason_prefix = "manual_targeted"
    kind = "targeted_group_message"
    send_fields = TARGETED_SEND_FIELDS
    table = "manual_group_targeted"

    def __init__(self, *args, target_reader=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.target_reader = target_reader

    def _validate(self, body, fields):
        super()._validate(body, fields)
        if fields != self.send_fields:
            return
        try:
            for field in ("merchant_id", "member_id", "membership_id", "target_epoch"):
                _identifier(body[field], field)
            if not isinstance(body["target_revision"], str) or not REVISION.fullmatch(body["target_revision"]):
                raise ValueError
            proof = body["target_proof"]
            if not isinstance(proof, dict) or set(proof) != {"roster_source", "mentions_source", "identity_source", "roster_digest", "mentions_digest"}:
                raise ValueError
            for field in ("roster_source", "mentions_source", "identity_source"):
                _stable_source(proof[field])
            for field in ("roster_digest", "mentions_digest"):
                if not isinstance(proof[field], str) or not REVISION.fullmatch(proof[field]):
                    raise ValueError
        except (ValueError, TypeError):
            raise ChannelExecutionError("manual_targeted_invalid_fields", 400) from None

    def _technical(self, body):
        if self.target_reader is None:
            raise ChannelExecutionError("manual_targeted_reader_missing", 503)
        route = {field: body[field] for field in ADDRESS}
        try:
            return _technical_target(self.target_reader(route), route, self.clock())
        except (OSError, ValueError, TypeError, KeyError):
            raise ChannelExecutionError("manual_targeted_target_unverified", 403) from None

    def _check(self, body, authorization):
        session = super()._check(body, authorization)
        members, permissions, stable = self._technical(body)
        if self._current(body, authorization) != session:
            raise ChannelExecutionError("manual_targeted_identity_changed", 403)
        current_members, current_permissions, current = self._technical(body)
        if current != stable:
            raise ChannelExecutionError("manual_targeted_target_changed", 403)
        if "member_id" in body:
            member_id = body["member_id"]
            if (member_id not in current_members or current_members[member_id]["membership_id"] != body["membership_id"]
                    or current_permissions.get(member_id, {}).get("mentionable") is not True
                    or any(body["target_proof"][field] != value for field, value in current.items())):
                raise ChannelExecutionError("manual_targeted_target_changed", 403)
        if self._current(body, authorization) != session:
            raise ChannelExecutionError("manual_targeted_identity_changed", 403)
        return session

    def _execute(self, session, body):
        return self.command(session, body["group_id"], body["text"], body["member_id"])
