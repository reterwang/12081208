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
AUTOMATIC_FOLLOWUP_PATH = "/v1/channel/wecom-automatic-group-followup"
AUTOMATIC_FOLLOWUP_KIND = "automatic_group_followup"
AUTOMATIC_FOLLOWUP_ENTITY = "automatic_wecom_group_followup"
AUTOMATIC_SOURCE_PREFIX = b"automatic_group_followup/source-v1\x00"
AUTOMATIC_SOURCE_BYTES = 1024 * 1024
AUTOMATIC_SOURCE_DEPTH = 32
AUTOMATIC_WIRE_BYTES = 32768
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


def automatic_source_digest(payload):
    if not isinstance(payload, dict) or "delivery_mode" in payload:
        raise NoticeUnavailable("automatic_followup_source_unverified")
    pending = [(payload, 0)]
    while pending:
        value, depth = pending.pop()
        if isinstance(value, (dict, list)):
            if depth > AUTOMATIC_SOURCE_DEPTH:
                raise NoticeUnavailable("automatic_followup_source_limit")
            pending.extend((item, depth + 1) for item in (value.values() if isinstance(value, dict) else value))
    try:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise NoticeUnavailable("automatic_followup_source_unverified") from None
    if len(encoded) > AUTOMATIC_SOURCE_BYTES:
        raise NoticeUnavailable("automatic_followup_source_limit")
    content = payload.get("content")
    if not isinstance(content, dict) or not isinstance(content.get("text"), str) or content.get("media") != []:
        raise NoticeUnavailable("automatic_followup_image_source_unverified")
    return hashlib.sha256(AUTOMATIC_SOURCE_PREFIX + encoded).hexdigest()


def freeze_followup_sources(service, entries):
    try:
        if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
            raise NoticeUnavailable("automatic_followup_entries_limit")
        frozen, demands = [], set()
        for entry in entries:
            demand_id, version = entry["demand_id"], entry["condition_version"]
            demand = service.store.get("demand", demand_id)
            if (not identifier(demand_id) or demand_id in demands or type(version) is not int or version < 1
                    or not demand or demand["condition_version"] != version or demand.get("group_rule_source")
                    or demand.get("group_rule_routes")):
                raise NoticeUnavailable("automatic_followup_demand_changed")
            demands.add(demand_id)
            batch = service._source_batch(demand)
            events = batch.get("events") if batch else None
            if not isinstance(events, list) or not 1 <= len(events) <= 100:
                raise NoticeUnavailable("automatic_followup_sources_limit")
            sources, seen = [], set()
            for event in events:
                event_id = event.get("event_id")
                record = service.store.event_record(event_id) if identifier(event_id) else None
                if (event_id in seen or not record or record["payload"] != event
                        or record["result"].get("accepted") is not True
                        or not service.wecom_source_current(event, sending=True, expected_epoch=batch.get("wecom_epoch"))
                        or event.get("type") != "wechat.message" or event.get("direction") != "in"
                        or event.get("group_id") != demand.get("group_id")
                        or event.get("conversation_id") != demand.get("group_id")):
                    raise NoticeUnavailable("automatic_followup_source_unverified")
                seen.add(event_id)
                sources.append({"event_id": event_id, "sha256": automatic_source_digest(record["payload"])})
            frozen.append({"demand_id": demand_id, "condition_version": version, "sources": sources})
        return {"entries": frozen}
    except (NoticeUnavailable, KeyError, TypeError, ValueError) as problem:
        reason = str(problem) if isinstance(problem, NoticeUnavailable) else "automatic_followup_source_unverified"
        return {"entries": [], "error": reason}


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


class ScrmAutomaticFollowupChannel(ScrmNoticeChannel):
    setting_prefix = "automatic_group_followup"
    reason_prefix = "automatic_followup"
    path = AUTOMATIC_FOLLOWUP_PATH
    precheck_errors = frozenset({"local_inbox_read_only"} | {"automatic_followup_" + suffix for suffix in (
        "disabled", "unauthorized", "key_unavailable", "route_not_allowed", "route_mismatch", "transport_disabled",
        "lease_expired", "managed_route_unverified", "binding_unverified", "client_offline", "identity_changed",
        "receipt_contract_unverified", "requires_machine_loopback", "source_unverified", "image_source_unverified",
        "source_limit", "source_handoff_pending", "invalid_fields", "invalid_request", "entries_limit", "sources_limit",
        "wire_limit", "key_conflict")})


class AutomaticGroupFollowupMessenger:
    def __init__(self, fallback, service):
        self.fallback, self.service, self.store = fallback, service, service.store
        self.channel = ScrmAutomaticFollowupChannel(lambda: self.service.settings)

    def handles(self, payload):
        return (self.service.group_whitelist.managed and payload.get("followup") is True
                and all(identifier(payload.get(field)) for field in ADDRESS)
                and payload.get("conversation_id") == payload.get("group_id"))

    def _wire(self, payload, key):
        frozen = payload.get("automatic_group_followup")
        if not isinstance(frozen, dict) or frozen.get("error"):
            raise NoticeUnavailable((frozen or {}).get("error", "automatic_followup_source_unverified"))
        entries = frozen.get("entries")
        if (not isinstance(entries, list) or not 1 <= len(entries) <= 100
                or [entry.get("demand_id") for entry in entries] != [entry.get("demand_id") for entry in payload.get("entries", [])]
                or [entry.get("condition_version") for entry in entries] != [entry.get("condition_version") for entry in payload.get("entries", [])]
                or not identifier(key) or not identifier(payload.get("merchant_id"))
                or payload.get("scope") != self.service.settings.scope):
            raise NoticeUnavailable("automatic_followup_source_unverified")
        text = payload.get("text")
        if (not isinstance(text, str) or not 0 < len(text) <= 2000 or text != text.strip()
                or any(not char.isprintable() and char not in "\r\n\t" for char in text)):
            raise NoticeUnavailable("automatic_followup_text_limit")
        wire = {**{field: payload[field] for field in ADDRESS}, "kind": AUTOMATIC_FOLLOWUP_KIND,
                "action_key": key, "merchant_id": payload["merchant_id"], "text": text, "entries": entries}
        try:
            encoded = json.dumps(wire, allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise NoticeUnavailable("automatic_followup_source_unverified") from None
        if len(encoded) > AUTOMATIC_WIRE_BYTES:
            raise NoticeUnavailable("automatic_followup_wire_limit")
        return wire

    def _current(self, wire, payload):
        before = self._local_state(wire)
        if before["pending"]:
            raise NoticeUnavailable("automatic_followup_source_handoff_pending")
        if any(batch and batch.get("human_paused") for batch in before["batches"]):
            raise NoticeUnavailable("automatic_followup_control_changed")
        action = self.store.action(wire["action_key"])
        control = self.service._execution_control
        if (not self.service.settings.send_enabled or not action or action["payload"] != payload
                or not self.service.group_action_current(action)
                or control is not None and (not control.action_allowed(action) or control.action_before_control_start(action))):
            raise NoticeUnavailable("automatic_followup_control_changed")
        if self.service._next_window() > self.service.clock():
            raise NoticeUnavailable("automatic_followup_window_closed")
        for entry in wire["entries"]:
            demand = self.store.get("demand", entry["demand_id"])
            if (not demand or demand["condition_version"] != entry["condition_version"] or demand.get("human_paused")
                    or demand["state"] in {"completed", "cancelled", "split", "merged"}
                    or demand.get("pending_notification") != wire["action_key"]
                    or demand.get("merchant_id") != wire["merchant_id"]):
                raise NoticeUnavailable("automatic_followup_demand_changed")
        if freeze_followup_sources(self.service, payload["entries"]) != payload["automatic_group_followup"]:
            raise NoticeUnavailable("automatic_followup_source_changed")
        if before != self._local_state(wire):
            raise NoticeUnavailable("automatic_followup_control_changed")
        return before

    def _local_state(self, wire):
        from .wecom_group_whitelist import WHITELIST_KIND, route_key
        control = self.service._execution_control
        with self.store.transaction():
            whitelist = self.store.get(WHITELIST_KIND, "current") or {}
            route = route_key({field: wire[field] for field in ADDRESS})
            demands = [self.store.get("demand", entry["demand_id"]) for entry in wire["entries"]]
            batches = [self.service._source_batch(demand) for demand in demands]
            related = [batch for batch in self.store.list("batch") if any(
                all(event.get(field) == wire[field] for field in ADDRESS)
                or batch["type"] == "catalog.changed" and not all(identifier(event.get(field)) for field in ADDRESS)
                for event in batch.get("events", []))]
            posts = self.service.group_product_posts
            originals = [post for post in self.store.list(posts.kind)
                         if all(post.get(field) == wire[field] for field in ADDRESS if field != "scope")]
            event_ids = {event["event_id"] for batch in related for event in batch.get("events", [])}
            event_ids.update(post["event_id"] for post in originals)
            evidence = {kind: [row for row in self.store.list(kind) if row["id"] in event_ids]
                        for kind in (posts.pending_repeat_kind, posts.evidence.read_kind, posts.evidence.claim_kind,
                                     posts.evidence.recommendation_kind, posts.evidence.sale_kind)}
            return {"action": self.store.action(wire["action_key"]), "demands": demands, "batches": batches,
                    "related_batches": related, "pending": [batch["id"] for batch in related
                        if batch["state"] in {"waiting", "processing", "blocked"}],
                    "originals": originals, "evidence": evidence,
                    "sources": [self.store.event_record(source["event_id"]) for entry in wire["entries"] for source in entry["sources"]],
                    "whitelist": {"selection": whitelist.get("selections", {}).get(route),
                                  "epoch": whitelist.get("epochs", {}).get(route)},
                    "hold": self.store.get("action_hold", wire["action_key"]),
                    "controls": control._scope_controls(wire["group_id"], wire["account_id"]) if control is not None else [],
                    "policy": control.management.get("policy", "current") if control is not None else None,
                    "settings": self.service.settings}

    @staticmethod
    def _blocked(reason):
        return {"state": "blocked", "reason": reason, "definitely_not_sent": True, "receiver_visible": False,
                "purpose": AUTOMATIC_FOLLOWUP_KIND, "proof_basis": "automatic_followup_preflight"}

    def _accepted(self, result, wire):
        if (not isinstance(result, dict) or any(json.dumps(result.get(field), sort_keys=True, allow_nan=False)
                != json.dumps(value, sort_keys=True, allow_nan=False) for field, value in wire.items())
                or result.get("status") not in {"submitted", "unknown", "failed", "not_submitted"}
                or result.get("receiver_visible") is not False or not isinstance(result.get("reason"), str)
                or not re.fullmatch(r"(?:automatic_followup_[a-z_]{1,100}|local_inbox_read_only)", result["reason"])
                or type(result.get("reserved_at")) not in (int, float) or not 0 < result["reserved_at"] < 1e12
                or result.get("result_at") is not None and (type(result["result_at"]) not in (int, float)
                    or not result["reserved_at"] <= result["result_at"] < 1e12)):
            return None
        raw = result.get("raw_result")
        public = {field: value for field, value in (raw.items() if isinstance(raw, dict) else ())
                  if field in {"type", "client", "conversation_id", "decision", "message_id", "receipt_id", "code", "success"}
                  and (type(value) in (int, bool) or isinstance(value, str) and len(value) <= 256)}
        status = result["status"]
        outcome = {"state": "blocked" if status in {"failed", "not_submitted"} else status,
                   "reason": result["reason"], "receiver_visible": False, "purpose": AUTOMATIC_FOLLOWUP_KIND,
                   "action_key": wire["action_key"], "association_verified": True,
                   "receipt": {"channel": "wecom_automatic_followup", "status": status, "reason": result["reason"],
                               "reserved_at": result["reserved_at"], "result_at": result.get("result_at"), "raw_result": public}}
        if status in {"failed", "not_submitted"}:
            outcome["definitely_not_sent"] = True
        return outcome

    def _finish(self, record, outcome):
        if record["outcome"] != outcome:
            self.store.put(AUTOMATIC_FOLLOWUP_ENTITY, record["id"], {**record, "outcome": outcome}, expected_version=record["_version"])
        return outcome

    def _inspect(self, record):
        if record["outcome"]["state"] == "blocked":
            return record["outcome"]
        wire = record["wire"]
        try:
            status, result = self.channel.request({field: wire[field] for field in (*ADDRESS, "kind", "action_key")})
        except NoticeUnavailable:
            return record["outcome"]
        outcome = self._accepted(result, wire) if status == 200 else None
        return self._finish(record, outcome) if outcome else record["outcome"]

    def send(self, payload, idempotency_key):
        if not self.handles(payload):
            return self.fallback.send(payload, idempotency_key)
        try:
            wire = self._wire(payload, idempotency_key)
        except NoticeUnavailable as problem:
            return self._blocked(str(problem))
        record = self.store.get(AUTOMATIC_FOLLOWUP_ENTITY, idempotency_key)
        if record:
            if record["wire"] != wire:
                return {"state": "unknown", "reason": "automatic_followup_action_conflict", "receiver_visible": False}
            return self._inspect(record)
        try:
            self.channel.configuration()
            current = self._current(wire, payload)
            reason = self.channel.availability({field: wire[field] for field in (*ADDRESS, "kind")})
            if reason:
                return self._blocked(reason)
            if self._current(wire, payload) != current:
                raise NoticeUnavailable("automatic_followup_control_changed")
        except NoticeUnavailable as problem:
            return self._blocked(str(problem))
        with self.store.transaction():
            if self._local_state(wire) != current:
                return self._blocked("automatic_followup_control_changed")
            outcome = {"state": "unknown", "reason": "automatic_followup_submission_uncertain", "receiver_visible": False,
                       "purpose": AUTOMATIC_FOLLOWUP_KIND, "action_key": idempotency_key}
            record = self.store.put(AUTOMATIC_FOLLOWUP_ENTITY, idempotency_key, {"wire": wire, "outcome": outcome}, expected_version=0)
        try:
            if self._current(wire, payload) != current:
                raise NoticeUnavailable("automatic_followup_control_changed")
        except NoticeUnavailable as problem:
            return self._finish(record, self._blocked(str(problem)))
        try:
            with self.store.transaction():
                if self._local_state(wire) != current:
                    return self._finish(record, self._blocked("automatic_followup_control_changed"))
                status, result = self.channel.request(wire, submit=True)
        except NoticeUnavailable:
            return outcome
        accepted = self._accepted(result, wire) if status == 200 else None
        if status in {400, 401, 403, 413, 503} and result.get("error") in self.channel.precheck_errors:
            accepted = self._blocked(result["error"])
        return self._finish(record, accepted or outcome)

    def inspect(self, action):
        if not self.handles(action["payload"]):
            return self.fallback.inspect(action)
        record = self.store.get(AUTOMATIC_FOLLOWUP_ENTITY, action["action_key"])
        if record is None:
            return {"state": "unknown", "reason": "automatic_followup_reservation_unverified", "receiver_visible": False}
        try:
            if self._wire(action["payload"], action["action_key"]) != record["wire"]:
                return {"state": "unknown", "reason": "automatic_followup_action_conflict", "receiver_visible": False}
        except NoticeUnavailable:
            return {"state": "unknown", "reason": "automatic_followup_action_conflict", "receiver_visible": False}
        return self._inspect(record)

    def readiness(self):
        try:
            self.channel.configuration()
        except NoticeUnavailable as problem:
            return {"configured": False, "adapter_loaded": True, "reason": str(problem), "live": "not_verified",
                    "contract_verified": False}
        return {"configured": True, "adapter_loaded": True, "reason": "automatic_followup_receipt_contract_unverified",
                "live": "not_verified", "contract_verified": False}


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
