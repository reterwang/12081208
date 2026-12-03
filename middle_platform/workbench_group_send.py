"""Manual group messages, with an explicitly offline WeCom channel."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .contracts import IntegrationUnavailable
from .store import TradeConflict, TradeStore


ADDRESS = ("scope", "account_id", "binding_id", "group_id")
ENTITY = "manual_wecom_group_send"
REQUEST_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
UNAVAILABLE = {"available": False, "targets": [], "records": []}


def identifier(value):
    return (isinstance(value, str) and 0 < len(value) <= 512
            and all(character.isprintable() and not character.isspace() for character in value))


def authorize_operator(operator):
    if operator.get("role") not in {"admin", "operator"}:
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
