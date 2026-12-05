"""Manual group messages and durable, scoped notice submission."""
from __future__ import annotations

import http.client
import hashlib
import json
import math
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
TARGETED_PATH = "/v1/channel/wecom-manual-group-targeted"
TARGETED_CHANNEL = "wecom_manual_targeted"
TARGET_SOURCE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
TARGET_REVISION = re.compile(r"[0-9a-f]{64}")
TARGETED_ACTION_FIELDS = (*ADDRESS, "operator", "role", "request_id", "kind", "text", "expires_at", "merchant_id",
                          "target_revision", "member_id", "membership_id", "target_epoch", "target_proof")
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


def target_source(value, now, *, identity=False):
    if not isinstance(value, dict):
        raise ValueError("missing source")
    fields = {"id", "domain", "version", "observed_at"}
    if value.get("domain") == "synthetic":
        fields.add("dataset_id")
    if identity:
        fields.add("current")
    if (set(value) != fields or value.get("domain") not in {"provider", "synthetic"}
            or any(not isinstance(value.get(field), str) or not TARGET_SOURCE_ID.fullmatch(value[field])
                   for field in fields - {"domain", "observed_at", "current"})
            or identity and value.get("current") is not True):
        raise ValueError("unverified source")
    observed = value["observed_at"]
    if type(observed) not in (int, float) or not math.isfinite(observed) or not 0 < observed <= now:
        raise ValueError("unverified source observation")
    return dict(value)


def stable_target_source(value):
    return {field: value[field] for field in ("id", "domain", "version", "dataset_id") if field in value}


def target_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def target_technical_evidence(value, route, now):
    if not isinstance(value, dict) or set(value) != {"route", "roster", "mentions"} or value["route"] != route:
        raise ValueError("unverified target route")
    roster, mentions = value["roster"], value["mentions"]
    if (not isinstance(roster, dict) or set(roster) != {"source", "current", "complete", "members"}
            or roster["current"] is not True or roster["complete"] is not True
            or not isinstance(mentions, dict) or set(mentions) != {"source", "current", "permission_checked", "members"}
            or mentions["current"] is not True or mentions["permission_checked"] is not True):
        raise ValueError("incomplete target evidence")
    roster_source = target_source(roster["source"], now)
    mention_source = target_source(mentions["source"], now)
    members, permissions = {}, {}
    for items in (roster["members"], mentions["members"]):
        if not isinstance(items, list) or len(items) > 1000:
            raise ValueError("invalid target members")
    for member in roster["members"]:
        if (not isinstance(member, dict) or set(member) != {"member_id", "membership_id", "nickname", "current", "verified"}
                or not identifier(member["member_id"]) or not identifier(member["membership_id"])
                or member["member_id"] in members or member["current"] is not True or member["verified"] is not True
                or not isinstance(member["nickname"], str) or len(member["nickname"]) > 200
                or any(not character.isprintable() for character in member["nickname"])):
            raise ValueError("unverified target membership")
        members[member["member_id"]] = dict(member)
    for permission in mentions["members"]:
        if (not isinstance(permission, dict) or set(permission) != {"member_id", "membership_id", "mentionable"}
                or not identifier(permission["member_id"]) or permission["member_id"] in permissions
                or permission["member_id"] not in members
                or members[permission["member_id"]]["membership_id"] != permission["membership_id"]
                or type(permission["mentionable"]) is not bool):
            raise ValueError("unverified mention permission")
        permissions[permission["member_id"]] = dict(permission)
    stable = {"roster_source": stable_target_source(roster_source), "mentions_source": stable_target_source(mention_source),
        "roster_digest": target_digest(sorted((member["member_id"], member["membership_id"]) for member in members.values())),
        "mentions_digest": target_digest(sorted((member["member_id"], member["membership_id"], member["mentionable"])
                                               for member in permissions.values()))}
    return {"members": members, "permissions": permissions, "roster_source": roster_source,
            "mentions_source": mention_source, "stable": stable}


def normalize_target_mapping(raw, route, member_id, backend_source, now):
    expected = {"scope": route["scope"], "group_id": route["group_id"], "wechat_id": member_id}
    if (not isinstance(raw, dict) or type(raw.get("approved")) is not bool
            or any(raw.get(field) != value for field, value in expected.items())
            or "sender_id" in raw and raw["sender_id"] != member_id):
        raise ValueError("unknown merchant mapping")
    declared = raw.get("data_source")
    domains = {"platform": "provider", "simulation": "synthetic"}
    if (declared is not None and not isinstance(declared, str)
            or backend_source and declared and domains.get(declared, declared) != domains.get(backend_source, backend_source)
            or raw.get("synthetic") is True and declared not in (None, "synthetic", "simulation")):
        raise ValueError("conflicting merchant source")
    source = target_source(raw.get("identity_source"), now, identity=True)
    for domain in (backend_source, declared):
        if domain and source["domain"] != domains.get(domain, domain):
            raise ValueError("conflicting merchant source")
    merchant = raw.get("merchant_id")
    if not identifier(merchant):
        if raw["approved"] is not False or merchant != "" or raw.get("identity_status") != "unmapped":
            raise ValueError("unknown merchant mapping")
    return {"member_id": member_id, "merchant_id": merchant, "approved": raw["approved"], "source": source}


class ScrmNoticeChannel:
    setting_prefix = "manual_group_notice"
    reason_prefix = "manual_notice"
    path = NOTICE_PATH
    precheck_errors = NOTICE_PRECHECK_ERRORS

    def __init__(self, settings):
        self.settings = settings

    def configuration(self):
        settings = self.settings()
        if not getattr(settings, self.setting_prefix + "_enabled"):
            raise NoticeUnavailable(self.reason_prefix + "_disabled")
        origin = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/?", getattr(settings, self.setting_prefix + "_url"))
        key_file = Path(getattr(settings, self.setting_prefix + "_key_file"))
        if (not origin or not 1 <= int(origin[1]) <= 65535 or not key_file.is_absolute() or settings.sandbox_enabled):
            raise NoticeUnavailable(self.reason_prefix + "_configuration_incomplete")
        try:
            with key_file.open("rb") as stream:
                body = stream.read(513)
            token = body.decode("ascii").strip()
            if len(body) > 512 or not re.fullmatch(r"[!-~]{32,256}", token):
                raise ValueError
            for field in settings.__dataclass_fields__:
                if not field.endswith("_key_file") or field == self.setting_prefix + "_key_file":
                    continue
                configured = getattr(settings, field)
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
            raise NoticeUnavailable(self.reason_prefix + "_key_unavailable") from None
        return int(origin[1]), token, settings.request_timeout_seconds

    def request(self, target, *, submit=False):
        port, token, timeout = self.configuration()
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        try:
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)) as connection:
                if submit:
                    connection.request("POST", self.path, json.dumps(target).encode(),
                                       {**headers, "Content-Type": "application/json"})
                else:
                    connection.request("GET", self.path + "?" + urlencode(target), headers=headers)
                with connection.getresponse() as response:
                    raw = response.read(131073)
                    if len(raw) > 131072:
                        raise ValueError
                    result = json.loads(raw)
                    status = response.status
            if not isinstance(result, dict) or token in json.dumps(result, allow_nan=False):
                raise ValueError
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            raise NoticeUnavailable(self.reason_prefix + ("_adapter_outcome_unknown" if submit else "_adapter_unavailable")) from None
        return status, result

    def availability(self, target):
        status, result = self.request(target)
        if status == 200 and result == {**target, "available": True}:
            return None
        reason = result.get("error")
        return reason if isinstance(reason, str) and reason in self.precheck_errors else self.reason_prefix + "_adapter_unavailable"


class ScrmTargetedChannel(ScrmNoticeChannel):
    setting_prefix = "manual_group_targeted"
    reason_prefix = "manual_targeted"
    path = TARGETED_PATH
    precheck_errors = frozenset(reason.replace("manual_notice_", "manual_targeted_") for reason in NOTICE_PRECHECK_ERRORS) | {
        "manual_targeted_reader_missing", "manual_targeted_target_unverified", "manual_targeted_target_changed"}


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


class ConnectedGroupSends(ConnectedGroupNotices):
    def __init__(self, store, scope, settings, whitelist, *, backend, target_reader=None, clock=time.time):
        super().__init__(store, scope, settings, whitelist, clock=clock)
        self.backend, self.target_reader = backend, target_reader
        self.targeted_channel = ScrmTargetedChannel(settings)

    def _technical(self, address):
        if self.target_reader is None:
            raise NoticeUnavailable("manual_targeted_reader_missing")
        try:
            return target_technical_evidence(self.target_reader(dict(address)), address, self.clock())
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError):
            raise NoticeUnavailable("manual_targeted_target_unverified") from None

    def _mappings(self, backend, address, members):
        mappings = []
        try:
            for member_id in members:
                raw = backend.resolve_member(member_id, address["group_id"])
                mappings.append(normalize_target_mapping(raw, address, member_id, getattr(backend, "data_source", None), self.clock()))
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError, AttributeError):
            raise NoticeUnavailable("manual_targeted_mapping_unverified") from None
        known = [mapping["merchant_id"] for mapping in mappings if mapping["merchant_id"]]
        if len(known) != len(set(known)):
            raise NoticeUnavailable("manual_targeted_mapping_ambiguous")
        return mappings

    def _targets(self, address, epoch):
        technical = self._technical(address)
        backend = self.backend()
        mappings = self._mappings(backend, address, technical["members"])
        stable_mappings = sorted(({**mapping, "source": stable_target_source(mapping["source"])} for mapping in mappings),
                                 key=lambda mapping: mapping["member_id"])
        current = self._technical(address)
        if current["stable"] != technical["stable"]:
            raise NoticeUnavailable("manual_targeted_target_changed")
        mappings = self._mappings(backend, address, current["members"])
        current_mappings = sorted(({**mapping, "source": stable_target_source(mapping["source"])} for mapping in mappings),
                                  key=lambda mapping: mapping["member_id"])
        if current_mappings != stable_mappings or self._epoch(address) != epoch:
            raise NoticeUnavailable("manual_targeted_target_changed")
        targets = []
        for mapping in mappings:
            member_id = mapping["member_id"]
            member = technical["members"][member_id]
            if not mapping["approved"] or current["permissions"].get(member_id, {}).get("mentionable") is not True:
                continue
            proof = {**current["stable"], "identity_source": stable_target_source(mapping["source"])}
            revision = target_digest({"route": address, "epoch": epoch, "technical": current["stable"],
                "mappings": stable_mappings,
                "merchant_id": mapping["merchant_id"], "member_id": member_id, "membership_id": member["membership_id"]})
            targets.append({"merchant_id": mapping["merchant_id"], "nickname": member["nickname"], "target_revision": revision,
                "member_id": member_id, "membership_id": member["membership_id"], "target_epoch": epoch["id"], "target_proof": proof,
                "evidence": {"membership_id": member["membership_id"], "identity_source": mapping["source"],
                    "roster_source": current["roster_source"], "mentions_source": current["mentions_source"]}})
        return targets

    @staticmethod
    def _targeted_accepted(result, action):
        replacement = ConnectedGroupNotices._accepted_record(result, action)
        if replacement:
            replacement["receipt"]["channel"] = TARGETED_CHANNEL
        return replacement

    def _readback(self, record):
        if record.get("kind") != "targeted_group_message" or record.get("receipt", {}).get("channel") != TARGETED_CHANNEL:
            return super()._readback(record)
        if record["status"] != "pending_review":
            return record
        action = {field: record[field] for field in TARGETED_ACTION_FIELDS}
        status, result = self.targeted_channel.request({field: action[field] for field in (*ADDRESS, "operator", "role", "request_id")})
        replacement = self._targeted_accepted(result, action) if status == 200 else None
        return self._finish(record, replacement) if replacement else record

    def snapshot(self, operator, *, route_allowed=None):
        authorize_operator(operator)
        notice = super().snapshot(operator, route_allowed=route_allowed)
        targets = {tuple(target[field] for field in ADDRESS): {**target, "operations": ["group_notice"]}
                   for target in notice["targets"]}
        configured, available, reason = False, False, "manual_targeted_no_production_route"
        try:
            self.targeted_channel.configuration()
            configured = True
            for entry in self.whitelist().snapshot()["routes"]:
                address = entry["route"]
                epoch = self._epoch(address)
                if not epoch:
                    continue
                try:
                    problem = self.targeted_channel.availability(self._wire(address, operator))
                    if problem:
                        raise NoticeUnavailable(problem)
                    members = self._targets(address, epoch)
                    if not members:
                        raise NoticeUnavailable("manual_targeted_no_verified_merchant")
                    key = tuple(address[field] for field in ADDRESS)
                    target = targets.setdefault(key, {**address, "name": entry.get("name") or address["group_id"], "operations": []})
                    target["operations"].append("targeted_group_message")
                    target["members"] = [{field: member[field] for field in ("merchant_id", "nickname", "target_revision", "evidence")}
                                         for member in members]
                    available = True
                except NoticeUnavailable as error:
                    reason = str(error)
        except NoticeUnavailable as error:
            reason = str(error)
        records = []
        for record in notice["records"]:
            try:
                record = self._readback(record)
            except NoticeUnavailable:
                pass
            records.append(record)
        targeted = {"available": available, "configured": configured, "reason": None if available else reason}
        return {**notice, "available": notice["available"] or available, "configured": notice["configured"] or configured,
            "reason": None if notice["available"] or available else reason if configured else notice["reason"],
            "targets": list(targets.values()), "records": records,
            "operations": {"group_notice": {field: notice[field] for field in ("available", "configured", "reason")},
                           "targeted_group_message": targeted}}

    def submit(self, payload, operator, *, route_allowed=None):
        if payload.get("kind") != "targeted_group_message":
            return super().submit(payload, operator, route_allowed=route_allowed)
        actor = authorize_operator(operator)
        revision = payload.get("target_revision")
        if not isinstance(revision, str) or not TARGET_REVISION.fullmatch(revision):
            raise ValueError("manual targeted preview is required")
        command = {**GroupSendService._command({field: value for field, value in payload.items() if field != "target_revision"}),
                   "target_revision": revision}
        address = {field: command[field] for field in ADDRESS}
        target = self._wire(address, operator)
        whitelist = self.whitelist()
        with whitelist.store.transaction():
            with self.store.transaction():
                existing = self.store.get(ENTITY, command["request_id"])
                if existing:
                    if existing["operator"] != actor:
                        raise PermissionError("group send belongs to another operator")
                    if any(existing.get(field) != value for field, value in {**target, **command}.items()):
                        raise TradeConflict("group send request already names a different action")
                    return existing
            epoch = self._epoch(address)
            if not epoch:
                raise PermissionError("manual_targeted_route_not_allowed")
            try:
                self.targeted_channel.configuration()
                members = self._targets(address, epoch)
            except NoticeUnavailable as error:
                raise PermissionError(str(error)) from None
            member = next((member for member in members if member["merchant_id"] == command["merchant_id"]), None)
            if member is None or member["target_revision"] != revision:
                raise PermissionError("manual_targeted_target_changed")
            action = {**target, **command, **{field: member[field] for field in ("member_id", "membership_id", "target_epoch", "target_proof")},
                      "expires_at": int(self.clock()) + 60}
            with self.store.transaction():
                record = self.store.put(ENTITY, command["request_id"], {**action, "receiver_visible": False, "status": "pending_review",
                    "receipt": {"channel": TARGETED_CHANNEL, "status": "unknown", "reason": "manual_targeted_submission_uncertain"}},
                    expected_version=0)
        failure = adapter_error = None
        status, result = None, None
        with whitelist.store.transaction():
            try:
                failure = self.targeted_channel.availability(target)
                if not failure:
                    members = self._targets(address, epoch)
                    current = next((member for member in members if member["merchant_id"] == command["merchant_id"]), None)
                    if current is None or any(current[field] != action[field] for field in (
                            "target_revision", "member_id", "membership_id", "target_epoch", "target_proof")):
                        failure = "manual_targeted_target_changed"
                if self._epoch(address) != epoch:
                    failure = "manual_targeted_route_not_allowed"
            except NoticeUnavailable as error:
                failure = str(error)
            if not failure:
                try:
                    status, result = self.targeted_channel.request(action, submit=True)
                except NoticeUnavailable as error:
                    adapter_error = str(error)
        if failure:
            return self._finish(record, {"status": "not_submitted", "receipt": {"channel": TARGETED_CHANNEL,
                                        "status": "not_submitted", "reason": failure}})
        if adapter_error:
            return self._finish(record, {"receipt": {**record["receipt"], "reason": adapter_error}})
        replacement = self._targeted_accepted(result, action) if status == 200 else None
        reason = result.get("error")
        if status in (401, 403, 503) and isinstance(reason, str) and reason in self.targeted_channel.precheck_errors:
            replacement = {"status": "not_submitted", "receipt": {"channel": TARGETED_CHANNEL, "status": "not_submitted", "reason": reason}}
        return self._finish(record, replacement or {"receipt": {**record["receipt"], "reason": "manual_targeted_unverified_adapter_result"}})
