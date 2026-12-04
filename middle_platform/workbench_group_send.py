"""Manual group messages and durable, scoped notice submission."""
from __future__ import annotations

import http.client
import json
import re
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from .contracts import IntegrationUnavailable
from .store import TradeConflict, TradeStore


ADDRESS = ("scope", "account_id", "binding_id", "group_id")
ENTITY = "manual_wecom_group_send"
REQUEST_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
UNAVAILABLE = {"available": False, "targets": [], "records": []}
NOTICE_PATH = "/v1/channel/wecom-manual-group-notice"
NOTICE_CHANNEL = "wecom_manual_notice"
NOTICE_PRECHECK_ERRORS = frozenset({
    "local_inbox_read_only", "manual_notice_disabled", "manual_notice_unauthorized", "manual_notice_key_unavailable",
    "manual_notice_operator_not_allowed", "manual_notice_route_not_allowed", "manual_notice_route_mismatch",
    "manual_notice_expired", "manual_notice_transport_disabled", "manual_notice_lease_expired",
    "manual_notice_managed_route_unverified", "manual_notice_binding_unverified", "manual_notice_client_offline",
    "manual_notice_identity_changed", "manual_notice_receipt_contract_unverified", "manual_notice_requires_machine_loopback",
})


def identifier(value):
    return (isinstance(value, str) and 0 < len(value) <= 512
            and all(character.isprintable() and not character.isspace() for character in value))


def authorize_operator(operator):
    if operator.get("role") not in {"admin", "operator"} or not identifier(operator.get("id")):
        raise PermissionError("manual group sends require an operations account")
    return operator["id"]


@dataclass(frozen=True)
class RosterMember:
    merchant_id: str
    member_id: str
    nickname: str
    verified: bool = True
    current: bool = True
    mentionable: bool = True


@dataclass(frozen=True)
class GroupRoute:
    scope: str
    account_id: str
    binding_id: str
    group_id: str
    name: str
    operators: frozenset[str]
    members: tuple[RosterMember, ...]
    enabled: bool = True

    @property
    def address(self):
        return {field: getattr(self, field) for field in ADDRESS}

    def member(self, merchant_id):
        matches = [member for member in self.members if member.current is True and member.merchant_id == merchant_id]
        if len(matches) != 1:
            return None
        member = matches[0]
        if not (member.verified is True and member.mentionable is True and identifier(member.member_id)):
            return None
        if sum(item.current is True and item.member_id == member.member_id for item in self.members) != 1:
            return None
        return member


class OfflineGroupChannel:
    """An SCRM substitute; no network, real credentials, or generic messenger fallback."""

    def __init__(self, routes):
        self.routes = list(routes)
        self.calls = []

    def submit(self, action):
        self.calls.append(action)
        return {**{field: action[field] for field in (*ADDRESS, "request_id", "kind")},
                "status": "accepted", "submission_id": "offline:" + action["request_id"]}


class GroupSendService:
    def __init__(self, store, scope, channel):
        if type(channel) is not OfflineGroupChannel:
            raise ValueError("only the offline SCRM substitute is supported")
        self.store = store
        self.scope = scope
        self.channel = channel

    def _routes(self, actor):
        scoped = [route for route in self.channel.routes if route.scope == self.scope]
        return [route for route in scoped if route.enabled is True and actor in route.operators
                and all(identifier(value) for value in route.address.values())
                and route.group_id.startswith("R:") and len(route.group_id) > 2
                and sum(other.address == route.address for other in scoped) == 1]

    def snapshot(self, operator, *, route_allowed=None):
        actor = authorize_operator(operator)
        targets = []
        for route in self._routes(actor):
            if route_allowed is not None and not route_allowed(route.address):
                continue
            merchant_ids = dict.fromkeys(member.merchant_id for member in route.members)
            members = [{"merchant_id": merchant_id, "nickname": member.nickname}
                       for merchant_id in merchant_ids
                       if identifier(merchant_id) and (member := route.member(merchant_id))]
            targets.append({**route.address, "name": route.name, "members": members})
        records = [row for row in self.store.list(ENTITY) if row["operator"] == actor]
        return {"available": True, "targets": targets, "records": list(reversed(records[-50:]))}

    def submit(self, payload, operator, *, route_allowed=None):
        actor = authorize_operator(operator)
        command = self._command(payload)
        request_id = command["request_id"]
        address = {field: command[field] for field in ADDRESS}
        if route_allowed is not None and not route_allowed(address):
            raise PermissionError("group send route is not authorized")
        with self.store.transaction():
            existing = self.store.get(ENTITY, request_id)
            if existing is not None:
                if existing["operator"] != actor:
                    raise PermissionError("group send belongs to another operator")
                if any(existing.get(field) != command.get(field) for field in (*ADDRESS, "kind", "merchant_id", "text")):
                    raise TradeConflict("group send request already names a different action")
                return existing
            route = next((route for route in self._routes(actor) if route.address == address), None)
            if route is None:
                raise PermissionError("group send route is not authorized")
            member = route.member(command["merchant_id"]) if "merchant_id" in command else None
            if "merchant_id" in command and member is None:
                raise PermissionError("merchant is not uniquely verified and mentionable in this group")
            action = {**address, **{field: command[field] for field in ("request_id", "kind", "text")},
                      "mention_member_ids": [member.member_id] if member else []}
            record = self.store.put(ENTITY, request_id, {**command, "operator": actor, "group_name": route.name,
                "status": "pending_review", "receiver_visible": False,
                "receipt": {"channel": "offline_scrm", "status": "unknown"}}, expected_version=0)
            if route_allowed is not None and not route_allowed(address):
                raise PermissionError("group send route is not authorized")
        receipt = self._receipt(action)
        status = {"accepted": "submitted", "rejected": "failed"}.get(receipt["status"], "pending_review")
        return self.store.put(ENTITY, request_id, {**record, "status": status, "receipt": receipt},
                              expected_version=record["_version"])

    def _receipt(self, action):
        unknown = {"channel": "offline_scrm", "status": "unknown"}
        try:
            result = self.channel.submit(action)
        except (IntegrationUnavailable, OSError):
            return unknown
        if (not isinstance(result, dict) or any(result.get(field) != action[field]
                                                for field in (*ADDRESS, "request_id", "kind"))
                or result.get("status") not in ("accepted", "rejected") or not identifier(result.get("submission_id"))):
            return unknown
        return {"channel": "offline_scrm", "status": result["status"], "submission_id": result["submission_id"]}

    @staticmethod
    def _command(payload):
        kind = payload.get("kind")
        fields = {*ADDRESS, "request_id", "kind", "text"}
        if kind == "targeted_group_message":
            fields.add("merchant_id")
        elif kind != "group_notice":
            raise ValueError("unsupported manual group send kind")
        if set(payload) != fields or any(not identifier(payload[field]) for field in fields - {"kind", "text"}):
            raise ValueError("invalid manual group send target or request fields")
        text = payload["text"]
        if (not REQUEST_ID.fullmatch(payload["request_id"]) or not isinstance(text, str)
                or not 0 < len(text.strip()) <= 2000 or len(text) > 2000
                or any(not char.isprintable() and char not in "\r\n\t" for char in text)):
            raise ValueError("invalid manual group send request or text")
        return {**payload, "text": text.strip()}


def simulation_group_sends(data_dir, operators):
    scope = "workbench-offline-group-send"
    route = GroupRoute(scope, "offline-receiver", "offline-binding", "R:offline-workbench", "合成授权群",
                       frozenset(operators), (RosterMember("M01", "offline-member-1", "合成商户"),
                                              RosterMember("M02", "offline-member-2", "合成商户")))
    directory = Path(data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    store = TradeStore(directory / "workbench-group-sends.sqlite3", scope)
    return GroupSendService(store, scope, OfflineGroupChannel([route]))


class NoticeUnavailable(IntegrationUnavailable):
    pass


class ScrmNoticeChannel:
    def __init__(self, settings):
        self.settings = settings

    def configuration(self):
        settings = self.settings()
        if not settings.manual_group_notice_enabled:
            raise NoticeUnavailable("manual_notice_disabled")
        origin = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/?", settings.manual_group_notice_url)
        key_file = Path(settings.manual_group_notice_key_file)
        if (not origin or not 1 <= int(origin[1]) <= 65535 or not key_file.is_absolute() or settings.sandbox_enabled):
            raise NoticeUnavailable("manual_notice_configuration_incomplete")
        try:
            with key_file.open("rb") as stream:
                body = stream.read(513)
            token = body.decode("ascii").strip()
            if len(body) > 512 or not re.fullmatch(r"[!-~]{32,256}", token):
                raise ValueError
            for configured in (settings.api_key_file, settings.internal_key_file, settings.operator_key_file,
                               settings.messenger_key_file, settings.customer_service_key_file, settings.wecom_test_quote_key_file):
                if not configured:
                    continue
                other = Path(configured)
                if key_file.resolve() == other.resolve():
                    raise ValueError
                if other.is_file():
                    with other.open("rb") as stream:
                        if stream.read(513).strip() == token.encode("ascii"):
                            raise ValueError
        except (OSError, ValueError):
            raise NoticeUnavailable("manual_notice_key_unavailable") from None
        return int(origin[1]), token, settings.request_timeout_seconds

    def request(self, target, *, submit=False):
        port, token, timeout = self.configuration()
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        try:
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)) as connection:
                if submit:
                    connection.request("POST", NOTICE_PATH, json.dumps(target).encode(),
                                       {**headers, "Content-Type": "application/json"})
                else:
                    connection.request("GET", NOTICE_PATH + "?" + urlencode(target), headers=headers)
                with connection.getresponse() as response:
                    raw = response.read(131073)
                    if len(raw) > 131072:
                        raise ValueError
                    result = json.loads(raw)
                    status = response.status
            if not isinstance(result, dict) or token in json.dumps(result, allow_nan=False):
                raise ValueError
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            raise NoticeUnavailable("manual_notice_adapter_outcome_unknown" if submit else "manual_notice_adapter_unavailable") from None
        return status, result

    def availability(self, target):
        status, result = self.request(target)
        if status == 200 and result == {**target, "available": True}:
            return None
        reason = result.get("error")
        return reason if isinstance(reason, str) and reason in NOTICE_PRECHECK_ERRORS else "manual_notice_adapter_unavailable"


class ConnectedGroupNotices:
    def __init__(self, store, scope, settings, whitelist, *, clock=time.time):
        self.store, self.scope, self.whitelist, self.clock = store, scope, whitelist, clock
        self.channel = ScrmNoticeChannel(settings)

    def _epoch(self, address):
        whitelist = self.whitelist()
        if address["scope"] != self.scope or not whitelist.managed or whitelist.mode != "production":
            return None
        return whitelist.epoch(address)

    @staticmethod
    def _wire(address, operator):
        return {**address, "operator": operator["id"], "role": operator["role"]}

    @staticmethod
    def _accepted_record(result, action):
        reserved, completed = result.get("reserved_at"), result.get("result_at")
        if (any(result.get(field) != value for field, value in action.items())
                or result.get("receiver_visible") is not False or result.get("status") not in (
                    "submitted", "failed", "unknown", "not_submitted")
                or not all(type(value) in (float, int) and 0 < value < 1e12 for value in (reserved, completed))
                or not isinstance(result.get("reason"), str) or "raw_result" not in result):
            return None
        return {"status": "pending_review" if result["status"] == "unknown" else result["status"],
                "receipt": {"channel": NOTICE_CHANNEL, "status": result["status"], "reason": result.get("reason"),
                            "raw_result": result.get("raw_result"), "reserved_at": result.get("reserved_at"),
                            "result_at": result.get("result_at")}}

    def _readback(self, record):
        if record["status"] != "pending_review" or record["receipt"]["channel"] != NOTICE_CHANNEL:
            return record
        action = {field: record[field] for field in (*ADDRESS, "operator", "role", "request_id", "text", "kind", "expires_at")}
        status, result = self.channel.request({field: value for field, value in action.items()
                                                if field not in {"text", "kind", "expires_at"}})
        replacement = self._accepted_record(result, action) if status == 200 else None
        if replacement is None:
            return record
        return self._finish(record, replacement)

    def _finish(self, record, replacement):
        if all(record.get(field) == value for field, value in replacement.items()):
            return record
        identifier = record["request_id"]
        try:
            return self.store.put(ENTITY, identifier, {**record, **replacement}, expected_version=record["_version"])
        except TradeConflict:
            return self.store.get(ENTITY, identifier)

    def snapshot(self, operator, *, route_allowed=None):
        actor = authorize_operator(operator)
        records = [record for record in self.store.list(ENTITY) if record["operator"] == actor]
        targets, reason = [], "manual_notice_no_production_route"
        configured = False
        can_inspect = False
        try:
            self.channel.configuration()
            configured = can_inspect = True
            whitelist = self.whitelist().snapshot()
            for item in whitelist["routes"]:
                address = item["route"]
                if not self._epoch(address):
                    continue
                problem = self.channel.availability(self._wire(address, operator))
                if problem is None and self._epoch(address):
                    targets.append({**address, "name": item.get("name") or address["group_id"], "members": []})
                elif problem:
                    reason = problem
        except NoticeUnavailable as problem:
            reason = str(problem)
            can_inspect = False
        rows = []
        for record in reversed(records[-50:]):
            if can_inspect:
                try:
                    record = self._readback(record)
                except NoticeUnavailable:
                    can_inspect = False
            rows.append(record)
        return {"available": bool(targets), "configured": configured, "reason": None if targets else reason,
                "channel": NOTICE_CHANNEL, "targets": targets, "records": rows}

    def submit(self, payload, operator, *, route_allowed=None):
        actor = authorize_operator(operator)
        command = GroupSendService._command(payload)
        if command["kind"] != "group_notice":
            raise ValueError("connected WeCom only supports plain group notices")
        request_id = command["request_id"]
        address = {field: command[field] for field in ADDRESS}
        target = self._wire(address, operator)
        action = {**target, **command}
        whitelist = self.whitelist()
        with whitelist.store.transaction(), self.store.transaction():
            existing = self.store.get(ENTITY, request_id)
            if existing is not None:
                if existing["operator"] != actor:
                    raise PermissionError("group send belongs to another operator")
                if any(existing.get(field) != value for field, value in action.items()):
                    raise TradeConflict("group send request already names a different action")
                return existing
            self.channel.configuration()
            epoch = self._epoch(address)
            if not epoch:
                raise PermissionError("manual_notice_route_not_allowed")
            expires = int(self.clock()) + 60
            record = self.store.put(ENTITY, request_id, {**action, "expires_at": expires, "receiver_visible": False, "status": "pending_review",
                "receipt": {"channel": NOTICE_CHANNEL, "status": "unknown", "reason": "manual_notice_submission_uncertain"}},
                expected_version=0)
        failure = None
        adapter_error = None
        status = None
        result = None
        with whitelist.store.transaction():
            try:
                if self._epoch(address) != epoch:
                    failure = "manual_notice_route_not_allowed"
                else:
                    failure = self.channel.availability(target)
                if self._epoch(address) != epoch:
                    failure = "manual_notice_route_not_allowed"
            except NoticeUnavailable as error:
                failure = str(error)
            if not failure:
                try:
                    status, result = self.channel.request({**action, "expires_at": expires}, submit=True)
                except NoticeUnavailable as error:
                    adapter_error = str(error)
        if failure:
            return self._finish(record, {"status": "not_submitted", "receipt": {"channel": NOTICE_CHANNEL,
                                         "status": "not_submitted", "reason": failure}})
        if adapter_error:
            return self._finish(record, {"receipt": {**record["receipt"], "reason": adapter_error}})
        replacement = self._accepted_record(result, {**action, "expires_at": expires}) if status == 200 else None
        reason = result.get("error")
        if status in (401, 403) and isinstance(reason, str) and reason in NOTICE_PRECHECK_ERRORS:
            replacement = {"status": "not_submitted", "receipt": {"channel": NOTICE_CHANNEL,
                           "status": "not_submitted", "reason": reason}}
        return self._finish(record, replacement or {"receipt": {**record["receipt"],
                            "reason": "manual_notice_unverified_adapter_result"}})
