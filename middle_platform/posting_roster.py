"""Confirm authorized WeCom group member roles for posting patrol only."""
from __future__ import annotations

import hashlib

from .contracts import IntegrationUnavailable
from .store import TradeConflict, encode
from .wecom_group_whitelist import WHITELIST_KIND, route_key


ROSTER_KIND = "posting_roster"
MAX_MEMBERS = 1000
PROOF_FIELDS = {"member_id", "membership_id", "nickname", "current", "verified"}
CONFIRM_FIELDS = {"route", "roster_revision", "expected_version", "employee_ids"}


def unavailable_roster(route=None, confirmed=None):
    return {"available": False, "route": route, "members": [], "roster_revision": None,
            "version": confirmed["_version"] if confirmed else 0,
            "confirmed_at": confirmed["confirmed_at"] if confirmed else None}


def _valid_id(value):
    return (isinstance(value, str) and 0 < len(value) <= 512
            and all(character.isprintable() and not character.isspace() for character in value))


def _digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


class PostingRoster:
    def __init__(self, trade, reader=None):
        self.trade = trade
        self.store = trade.store
        self.reader = reader

    @property
    def configured(self):
        return self.reader is not None

    def _route(self, group_id=None):
        whitelist = self.trade.group_whitelist
        if whitelist.managed:
            routes = [row["route"] for row in self.routes() if row["route"]["group_id"] == group_id]
            return routes[0] if len(routes) == 1 else None
        settings = self.trade.settings
        route = {"scope": settings.scope, "account_id": settings.posting_account_id,
                 "binding_id": settings.posting_binding_id, "group_id": settings.posting_group_id}
        group = route["group_id"]
        if (route["scope"] != self.store.scope or not all(_valid_id(value) for value in route.values())
                or not group.startswith("R:") or len(group) <= 2 or group_id not in (None, group)):
            return None
        return route

    def local_epoch(self, route):
        if route is None or not self.trade.group_whitelist.managed:
            return None
        saved = self.store.get(WHITELIST_KIND, "current")
        return saved["epochs"].get(route_key(route)) if saved else None

    def routes(self):
        whitelist = self.trade.group_whitelist
        entries = whitelist._catalog()
        saved = self.store.get(WHITELIST_KIND, "current")
        return [entry for key, entry in (entries or {}).items() if saved and key in saved["epochs"]]

    def _saved(self, route):
        return self.store.get(ROSTER_KIND, _digest(route)) if route is not None else None

    def version(self, group_id=None):
        saved = self._saved(self._route(group_id))
        return saved["_version"] if saved else 0

    def _read(self, route):
        if route is None or not self.configured:
            return None
        try:
            proof = self.reader(dict(route))
        except Exception:
            return None
        if not isinstance(proof, dict) or set(proof) != {"route", "members"} or proof["route"] != route:
            return None
        members = proof["members"]
        if not isinstance(members, list) or len(members) > MAX_MEMBERS:
            return None
        current = {}
        for member in members:
            if (not isinstance(member, dict) or set(member) != PROOF_FIELDS or member["current"] is not True
                    or member["verified"] is not True or not _valid_id(member["member_id"])
                    or not _valid_id(member["membership_id"]) or member["member_id"] in current
                    or not isinstance(member["nickname"], str)):
                return None
            nickname = "".join(character for character in member["nickname"][:200] if character.isprintable())
            current[member["member_id"]] = {"membership_id": member["membership_id"], "nickname": nickname}
        return current

    @staticmethod
    def _memberships(current):
        return {member_id: member["membership_id"] for member_id, member in current.items()}

    def _revision(self, route, memberships):
        whitelist = self.trade.group_whitelist
        if not whitelist.managed:
            return _digest([route, memberships])
        epoch = self.local_epoch(route)
        return _digest([route, memberships, epoch["id"]]) if epoch else None

    def _view(self, route, current, confirmed):
        view = unavailable_roster(route, confirmed)
        if current is None:
            return view
        valid_confirmation = confirmed and (not self.trade.group_whitelist.managed
            or confirmed.get("route_epoch") == self.local_epoch(route))
        if confirmed and not valid_confirmation:
            view["confirmed_at"] = None
        reviewed = confirmed["memberships"] if valid_confirmation else {}
        employees = set(confirmed["employee_ids"]) if valid_confirmation else set()
        for member_id, member in sorted(current.items()):
            same_membership = reviewed.get(member_id) == member["membership_id"]
            view["members"].append({"member_id": member_id, "nickname": member["nickname"],
                                    "confirmed": same_membership, "employee": same_membership and member_id in employees})
        revision = self._revision(route, self._memberships(current))
        return {**view, "available": True, "roster_revision": revision} if revision else unavailable_roster()

    def snapshot(self, group_id=None):
        whitelist = self.trade.group_whitelist
        if not whitelist.managed:
            route = self._route(group_id)
            return self._view(route, self._read(route), self._saved(route))
        routes = self.routes()
        route = next((row["route"] for row in routes if row["route"]["group_id"] == group_id), None)
        return {**self._view(route, self._read(route), self._saved(route)), "routes": routes}

    def confirm(self, payload, actor_id):
        if not isinstance(payload, dict) or set(payload) != CONFIRM_FIELDS:
            raise ValueError("invalid patrol roster confirmation fields")
        requested = payload["route"]
        if not isinstance(requested, dict):
            raise ValueError("invalid patrol roster route")
        route = self._route(requested.get("group_id")) if self.trade.group_whitelist.managed else self._route()
        if route is None or not self.configured:
            raise IntegrationUnavailable("patrol roster is not configured")
        if payload["route"] != route:
            raise PermissionError("patrol roster route is not authorized")
        employee_ids, expected_version = payload["employee_ids"], payload["expected_version"]
        if (not isinstance(employee_ids, list) or len(employee_ids) > MAX_MEMBERS
                or not all(_valid_id(member_id) for member_id in employee_ids)
                or len(employee_ids) != len(set(employee_ids)) or type(expected_version) is not int
                or expected_version < 0 or not _valid_id(payload["roster_revision"])):
            raise ValueError("invalid patrol roster confirmation")
        current = self._read(route)
        if current is None:
            raise IntegrationUnavailable("current patrol roster is unavailable")
        memberships = self._memberships(current)
        if not set(employee_ids) <= memberships.keys():
            raise ValueError("an employee is outside the reviewed patrol roster")
        employee_ids = sorted(employee_ids)
        identifier = _digest(route)
        epoch = self.local_epoch(route)
        if self._route(route["group_id"]) != route:
            raise PermissionError("patrol roster route is no longer authorized")
        revision = self._revision(route, memberships)
        with self.store.transaction():
            if self.trade.group_whitelist.managed and (epoch is None or self.local_epoch(route) != epoch):
                raise PermissionError("patrol roster route is no longer authorized")
            if payload["roster_revision"] != revision:
                raise TradeConflict("patrol roster changed after review")
            saved = self._saved(route)
            if expected_version != (saved["_version"] if saved else 0):
                raise TradeConflict("patrol roster changed after confirmation")
            if (not saved or saved["memberships"] != memberships or saved["employee_ids"] != employee_ids
                    or self.trade.group_whitelist.managed and saved.get("route_epoch") != epoch):
                saved = self.store.put(ROSTER_KIND, identifier, {"route": route, "memberships": memberships,
                    "employee_ids": employee_ids, "confirmed_at": int(self.trade.clock()),
                    **({"route_epoch": epoch} if self.trade.group_whitelist.managed else {})}, expected_version=expected_version)
                version = saved["_version"]
                self.store.audit(f"posting-roster:{identifier}:{version}", "posting_roster_confirmed", route["group_id"],
                                 identifier, "authenticated_operator", {"operator": actor_id, "version": version,
                                     "member_count": len(memberships), "employee_count": len(employee_ids)})
        return self._view(route, current, saved)

    def role(self, sender_id, *, version, occurred_at, group_id=None):
        """Classify the reviewed membership only after its confirmation second."""
        route = self._route(group_id)
        if (route is None or not _valid_id(sender_id) or sender_id == route["account_id"]
                or type(version) is not int or version <= 0 or type(occurred_at) is not int):
            return "review"
        saved = self._saved(route)
        if (not saved or version != saved["_version"] or occurred_at <= saved["confirmed_at"]
                or self.trade.group_whitelist.managed and saved.get("route_epoch") != self.local_epoch(route)
                or sender_id not in saved["memberships"]):
            return "review"
        proof = self._read(route)
        member = proof.get(sender_id) if proof is not None else None
        if (not member or member["membership_id"] != saved["memberships"][sender_id]
                or self._route(group_id) != route or version != self.version(group_id)):
            return "review"
        return "employee" if sender_id in saved["employee_ids"] else "merchant"

    def identity(self, event, version):
        route = {field: event[field] for field in ("scope", "account_id", "binding_id", "group_id")}
        saved = self._saved(route)
        current = self._read(route) if self._route(route["group_id"]) == route else None
        member = current.get(event["sender_id"]) if current is not None else None
        identity = {"route": route, "roster_version": saved["_version"] if saved else 0,
                    "route_epoch": self.local_epoch(route), "membership_id": member["membership_id"] if member else None,
                    "role": "review"}
        if (saved and version == saved["_version"] and event["occurred_at"] > saved["confirmed_at"]
                and member and saved["memberships"].get(event["sender_id"]) == member["membership_id"]
                and (not self.trade.group_whitelist.managed or saved.get("route_epoch") == identity["route_epoch"])):
            identity["role"] = "employee" if event["sender_id"] in saved["employee_ids"] else "merchant"
        return identity

    def identity_current(self, identity):
        saved = self._saved(identity["route"])
        return ((saved["_version"] if saved else 0) == identity["roster_version"]
                and (not self.trade.group_whitelist.managed
                     or self.local_epoch(identity["route"]) == identity["route_epoch"]))
