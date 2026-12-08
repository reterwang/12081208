"""Confirm authorized WeCom group member roles for posting patrol only."""
from __future__ import annotations

import hashlib

from .contracts import IntegrationUnavailable
from .store import TradeConflict, encode


ROSTER_KIND = "posting_roster"
GLOBAL_KIND = "wecom_global_employees"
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
            routes = [row["route"] for row in whitelist.snapshot()["routes"]
                      if row["active"] and row["route"]["group_id"] == group_id]
            return routes[0] if len(routes) == 1 else None
        settings = self.trade.settings
        route = {"scope": settings.scope, "account_id": settings.posting_account_id,
                 "binding_id": settings.posting_binding_id, "group_id": settings.posting_group_id}
        group = route["group_id"]
        if (route["scope"] != self.store.scope or not all(_valid_id(value) for value in route.values())
                or not group.startswith("R:") or len(group) <= 2 or group_id not in (None, group)):
            return None
        return route

    def _saved(self, route):
        return self.store.get(ROSTER_KIND, _digest(route)) if route is not None else None

    def version(self, group_id=None):
        if self.trade.group_whitelist.native:
            return 0
        saved = self._saved(self._route(group_id))
        return saved["_version"] if saved else 0

    def _read(self, route):
        if route is None or not self.configured:
            return None
        try:
            proof = self.reader(dict(route))
        except Exception:
            return None
        return self._proof(route, proof)

    def _proof(self, route, proof, binding_revision=None):
        fields = {"route", "members"} | ({"binding_revision"} if binding_revision is not None else set())
        if (not isinstance(proof, dict) or set(proof) != fields or proof["route"] != route
                or binding_revision is not None and proof["binding_revision"] != binding_revision):
            return None
        members = proof["members"]
        if not isinstance(members, list) or len(members) > MAX_MEMBERS:
            return None
        current = {}
        for member in members:
            if (not isinstance(member, dict) or set(member) != PROOF_FIELDS | ({"joined_at"} if binding_revision is not None else set())
                    or binding_revision is not None and (type(member["joined_at"]) is not int or member["joined_at"] <= 0)
                    or member["current"] is not True
                    or member["verified"] is not True or not _valid_id(member["member_id"])
                    or not _valid_id(member["membership_id"]) or member["member_id"] in current
                    or not isinstance(member["nickname"], str)):
                return None
            nickname = "".join(character for character in member["nickname"][:200] if character.isprintable())
            current[member["member_id"]] = {"membership_id": member["membership_id"], "nickname": nickname,
                                            **({"joined_at": member["joined_at"]} if binding_revision is not None else {})}
        return current

    @staticmethod
    def _domain(route, proof):
        return _digest(["wecom", route["scope"], route["account_id"], route["binding_id"], proof])

    def _native_members(self, route, revision):
        try:
            return self._proof(route, self.reader(dict(route)), revision)
        except Exception:
            return None

    def _native_domains(self, snapshot):
        domains = {}
        for row in snapshot["routes"]:
            if not row["active"]:
                continue
            route, proof = row["route"], row["binding_revision"]
            key = self._domain(route, proof)
            domains.setdefault(key, []).append((route, self._native_members(route, proof)))
        return domains

    def _legacy_votes(self, native_groups):
        votes = {}
        for route, current in native_groups:
            legacy = self._saved(route)
            if legacy is None:
                continue
            for member, membership in legacy["memberships"].items():
                if current is None:
                    votes.setdefault(member, set()).add("unverified")
                elif current.get(member, {}).get("membership_id") == membership:
                    votes.setdefault(member, set()).add("employee" if member in legacy["employee_ids"] else "non_employee")
        return votes

    def _legacy_groups(self, route, proof, checked_groups):
        checked = {row["group_id"]: current for row, current in checked_groups}
        return [(row["route"], checked[row["route"]["group_id"]] if row["route"]["group_id"] in checked else
                 self._native_members(row["route"], proof)) for row in self.store.list(ROSTER_KIND)
                if all(row["route"][field] == route[field] for field in ("scope", "account_id", "binding_id"))]

    def _global_view(self, key, groups, catalog):
        saved = self.store.get(GLOBAL_KIND, key)
        known = set((saved or {}).get("employee_ids", []))
        reviewed = set((saved or {}).get("reviewed_ids", []))
        route = groups[0][0]
        binding_revision = next(row["binding_revision"] for row in catalog["routes"] if row["route"] == route)
        legacy_groups = self._legacy_groups(route, binding_revision, groups)
        votes = self._legacy_votes(legacy_groups)
        members = {}
        for route, current in groups:
            for identity, proof in (current or {}).items():
                if identity == route["account_id"]:
                    continue
                row = members.setdefault(identity, {"member_id": identity, "nickname": proof["nickname"], "groups": []})
                row["groups"].append(route["group_id"])
        for identity in known:
            members.setdefault(identity, {"member_id": identity, "nickname": "", "groups": []})
        available = all(current is not None for _, current in groups)
        version = saved["_version"] if saved else 0
        revision = _digest([catalog["route_revision"], catalog["version"],
                            [(route, self._memberships(current)) for route, current in groups],
                            {identity: sorted(roles) for identity, roles in votes.items()}]) if available else None
        for identity, row in members.items():
            legacy = votes.get(identity, set()) if identity not in reviewed else set()
            row["employee"] = identity in known or legacy == {"employee"}
            row["status"] = ("legacy_conflict" if {"employee", "non_employee"} <= legacy else
                             "review" if not row["groups"] or "unverified" in legacy else
                             "employee" if row["employee"] else "non_employee")
        return {"domain_id": key, "scope": route["scope"], "account_id": route["account_id"],
                "binding_id": route["binding_id"], "available": available, "version": version,
                "roster_revision": revision, "members": [members[identity] for identity in sorted(members)]}

    def global_snapshot(self):
        whitelist = self.trade.group_whitelist
        if not whitelist.native:
            return {"configured": False, "available": False, "domains": []}
        catalog = whitelist.snapshot()
        return {"configured": True, "available": catalog["available"], "domains": [
            self._global_view(key, groups, catalog) for key, groups in self._native_domains(catalog).items()]}

    def save_global(self, payload, actor):
        if (not isinstance(payload, dict)
                or payload.keys() != {"domain_id", "roster_revision", "expected_version", "employee_ids"}
                or not _valid_id(payload["domain_id"]) or not _valid_id(payload["roster_revision"])
                or type(payload["expected_version"]) is not int or payload["expected_version"] < 0
                or not isinstance(payload["employee_ids"], list) or len(payload["employee_ids"]) > MAX_MEMBERS
                or not all(_valid_id(identity) for identity in payload["employee_ids"])
                or len(set(payload["employee_ids"])) != len(payload["employee_ids"])):
            raise ValueError("invalid global employee selection")
        with self.store.transaction():
            snapshot = self.global_snapshot()
            if not snapshot["available"]:
                raise IntegrationUnavailable("native group catalog is unavailable")
            key = payload["domain_id"]
            domain = next((row for row in snapshot["domains"] if row["domain_id"] == key), None)
            if domain is None:
                raise PermissionError("native identity domain is not authorized")
            if not domain["available"]:
                raise IntegrationUnavailable("current native member directories are unavailable")
            if (payload["expected_version"] != domain["version"]
                    or payload["roster_revision"] != domain["roster_revision"]):
                raise TradeConflict("global employee directory changed after review")
            employees = sorted(payload["employee_ids"])
            candidates = {row["member_id"] for row in domain["members"] if row["groups"] or row["employee"]}
            if not set(employees) <= candidates:
                raise PermissionError("employee is outside of the reviewed identity domain")
            if any(row["status"] == "review" and row["groups"] for row in domain["members"]):
                raise IntegrationUnavailable("legacy member roles cannot be verified against the current roster")
            saved = self.store.get(GLOBAL_KIND, key)
            reviewed = sorted(candidates | set((saved or {}).get("reviewed_ids", [])))
            if not saved or saved["employee_ids"] != employees or saved["reviewed_ids"] != reviewed:
                saved = self.store.put(GLOBAL_KIND, key, {"employee_ids": employees, "reviewed_ids": reviewed,
                    "confirmed_at": self.trade.clock()}, expected_version=domain["version"])
                self.store.audit(f"global-employees:{key}:{saved['_version']}", "wecom_global_employees_changed", "",
                                 key, "authenticated_operator", {"operator": actor, "employee_count": len(employees)})
            return self.global_snapshot()

    def effective_role(self, route, sender, occurred_at):
        whitelist = self.trade.group_whitelist
        if not whitelist.native or not _valid_id(sender):
            return "review"
        epoch = whitelist.epoch(route)
        if not epoch or type(occurred_at) not in (int, float) or occurred_at <= epoch["started_at"]:
            return "review"
        if sender == route["account_id"]:
            return "employee"
        revision = epoch["binding_revision"]
        current = self._native_members(route, revision)
        member = (current or {}).get(sender)
        if not member or member["joined_at"] >= occurred_at or whitelist.epoch(route) != epoch:
            return "review"
        key = self._domain(route, revision)
        saved = self.store.get(GLOBAL_KIND, key)
        if saved and sender in saved["reviewed_ids"]:
            return ("employee" if sender in saved["employee_ids"] else
                    "review" if occurred_at <= saved["confirmed_at"] else "non_employee")
        legacy_groups = self._legacy_groups(route, revision, [(route, current)])
        votes = self._legacy_votes(legacy_groups).get(sender, set())
        return "employee" if votes == {"employee"} else "non_employee" if votes in (set(), {"non_employee"}) else "review"

    @staticmethod
    def _memberships(current):
        return {member_id: member["membership_id"] for member_id, member in current.items()}

    def _revision(self, route, memberships):
        whitelist = self.trade.group_whitelist
        if not whitelist.managed:
            return _digest([route, memberships])
        epoch = whitelist.epoch(route)
        return _digest([route, memberships, epoch["id"]]) if epoch else None

    def _view(self, route, current, confirmed):
        view = unavailable_roster(route, confirmed)
        if current is None:
            return view
        reviewed = confirmed["memberships"] if confirmed else {}
        employees = set(confirmed["employee_ids"]) if confirmed else set()
        for member_id, member in sorted(current.items()):
            same_membership = reviewed.get(member_id) == member["membership_id"]
            view["members"].append({"member_id": member_id, "nickname": member["nickname"],
                                    "confirmed": same_membership, "employee": same_membership and member_id in employees})
        revision = self._revision(route, self._memberships(current))
        return {**view, "available": True, "roster_revision": revision} if revision else unavailable_roster()

    def snapshot(self, group_id=None):
        whitelist = self.trade.group_whitelist
        if whitelist.native:
            return {**unavailable_roster(), "global_employees": True}
        if not whitelist.managed:
            route = self._route(group_id)
            return self._view(route, self._read(route), self._saved(route))
        routes = [{"route": row["route"], "name": row["name"]} for row in whitelist.snapshot()["routes"] if row["active"]]
        route = next((row["route"] for row in routes if row["route"]["group_id"] == group_id), None)
        return {**self._view(route, self._read(route), self._saved(route)), "routes": routes}

    def confirm(self, payload, actor_id):
        if self.trade.group_whitelist.native:
            raise PermissionError("native identities are managed in the global employee list")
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
        with self.store.transaction():
            if self._route(route["group_id"]) != route:
                raise PermissionError("patrol roster route is no longer authorized")
            if payload["roster_revision"] != self._revision(route, memberships):
                raise TradeConflict("patrol roster changed after review")
            saved = self._saved(route)
            if expected_version != (saved["_version"] if saved else 0):
                raise TradeConflict("patrol roster changed after confirmation")
            if not saved or saved["memberships"] != memberships or saved["employee_ids"] != employee_ids:
                saved = self.store.put(ROSTER_KIND, identifier, {"route": route, "memberships": memberships,
                    "employee_ids": employee_ids, "confirmed_at": int(self.trade.clock())}, expected_version=expected_version)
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
                or sender_id not in saved["memberships"]):
            return "review"
        proof = self._read(route)
        member = proof.get(sender_id) if proof is not None else None
        if (not member or member["membership_id"] != saved["memberships"][sender_id]
                or self._route(group_id) != route or version != self.version(group_id)):
            return "review"
        return "employee" if sender_id in saved["employee_ids"] else "merchant"
