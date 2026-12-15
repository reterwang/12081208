"""Deployment-approved WeCom routes and administrator-selected group activation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .contracts import IntegrationUnavailable
from .store import TradeConflict, encode


ROUTE_FIELDS = ("scope", "account_id", "binding_id", "group_id")
MANAGED_MODES = ("test", "production")
CATEGORIES = ("off", *MANAGED_MODES)
ROUTE_FIELD_SET = frozenset(ROUTE_FIELDS)
MAX_ROUTES = 256
MAX_CATALOG_BYTES = 512 * 1024
WHITELIST_KIND = "wecom_group_whitelist"
SAVE_FIELDS = {"expected_version", "route_revision", "selections"}


def _digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


def route_key(route):
    return _digest([route[field] for field in ROUTE_FIELDS])


def _valid_id(value, limit=512):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and all(character.isprintable() and not character.isspace() for character in value))


def _route_valid(route, scope):
    return (isinstance(route, dict) and route.keys() == ROUTE_FIELD_SET and route["scope"] == scope
            and all(_valid_id(route[field], 100 if field == "scope" else 512) for field in ROUTE_FIELDS)
            and route["group_id"].startswith("R:") and len(route["group_id"]) > 2)


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate WeCom group catalog field")
    return result


def wecom_group_route_file_reader(filename):
    if not filename:
        return None
    path = Path(filename)

    def read():
        if not path.is_file():
            raise IntegrationUnavailable("trusted WeCom group catalog is unavailable")
        with path.open("rb") as file:
            contents = file.read(MAX_CATALOG_BYTES + 1)
        if len(contents) > MAX_CATALOG_BYTES:
            raise IntegrationUnavailable("trusted WeCom group catalog exceeds the size limit")
        return json.loads(contents.decode("utf-8-sig"), object_pairs_hook=_unique_object)

    return read


def unavailable_whitelist(mode="", version=0):
    return {"available": False, "mode": mode, "version": version, "route_revision": None, "routes": []}


class WeComGroupWhitelist:
    def __init__(self, store, clock, mode="", reader=None, *, native=False):
        if mode not in ("", *MANAGED_MODES):
            raise ValueError("unsupported WeCom group mode")
        self.store = store
        self.clock = clock
        self.mode = mode
        self.reader = reader
        self.native = native
        if self.managed:
            with self.store.transaction():
                self._current()

    @property
    def managed(self):
        return self.mode in MANAGED_MODES

    def _catalog(self):
        if not self.managed or self.reader is None:
            return None
        try:
            candidates = self.reader()
        except Exception:
            return None
        if not isinstance(candidates, list) or len(candidates) > MAX_ROUTES:
            return None
        entries = {}
        group_ids = set()
        for candidate in candidates:
            if (not isinstance(candidate, dict) or not {"route", "name"} <= candidate.keys()
                    or candidate.keys() - {"route", "name", "member_count", "binding_revision", "identity_revision"}):
                return None
            route, name = candidate["route"], candidate["name"]
            count, proof = candidate.get("member_count"), candidate.get("binding_revision")
            identity = candidate.get("identity_revision", proof)
            if (not _route_valid(route, self.store.scope) or route["group_id"] in group_ids
                    or not isinstance(name, str) or len(name) > 200 or not name.strip() or not name.isprintable()
                    or count is not None and (type(count) is not int or count < 0)
                    or (proof is not None or getattr(self, "native", False)) and not _valid_id(proof, 128)
                    or identity is not None and not _valid_id(identity, 128)):
                return None
            group_ids.add(route["group_id"])
            entries[route_key(route)] = {**candidate, "route": dict(route)}
        return dict(sorted(entries.items()))

    def _revision(self, entries):
        return _digest([self.mode, entries])

    @staticmethod
    def _version(saved):
        return saved["_version"] if saved else 0

    def _write(self, saved, selections, entries, *, actor=None, toggles=None):
        previous = saved["selections"] if saved else {}
        old_epochs = saved["epochs"] if saved else {}
        old_toggles = saved.get("toggles", {}) if saved else {}
        known = dict(saved.get("known", {})) if saved else {}
        known.update({key: {field: entry[field] for field in ("route", "name")}
                      for key, entry in entries.items() if key in selections})
        known = {key: row for key, row in known.items() if key in selections}
        revoked = set((saved or {}).get("revoked", ())) & selections.keys()
        for key in selections:
            if key not in entries or key in old_epochs and any(old_epochs[key].get(field) != entries[key].get(field)
                    for field in ("binding_revision", "identity_revision")):
                revoked.add(key)
        if actor is not None:
            revoked.difference_update(entries)
        toggles = {key: dict(value) for key, value in (toggles if toggles is not None else old_toggles).items()
                   if key in selections}
        toggles = {key: {"intake": value.get("intake", True), "outbound": value.get("outbound", False)}
                   for key, value in toggles.items()}
        epochs = {}
        for key, category in selections.items():
            if category not in MANAGED_MODES or key not in entries:
                continue
            proof = entries[key].get("binding_revision")
            old = old_epochs.get(key)
            identity = entries[key].get("identity_revision")
            if old and previous[key] == category and old.get("binding_revision") == proof and old.get("identity_revision") == identity:
                epochs[key] = old
            elif actor is not None or (not self.native and key not in revoked and previous.get(key) == category):
                epochs[key] = {"id": uuid4().hex, "started_at": self.clock(),
                               **({"binding_revision": proof} if proof is not None else {}),
                               **({"identity_revision": identity} if identity is not None else {})}
        if (previous == selections and old_epochs == epochs and old_toggles == toggles
                and known == (saved or {}).get("known", {})
                and revoked == set((saved or {}).get("revoked", ()))):
            return saved
        saved = self.store.put(WHITELIST_KIND, "current", {"selections": selections, "epochs": epochs,
                                                          "toggles": toggles, "known": known, "revoked": sorted(revoked)},
                               expected_version=self._version(saved))
        version = self._version(saved)
        self.store.audit(f"wecom-group-whitelist:{version}", "wecom_group_whitelist_changed", "", WHITELIST_KIND,
                         "trusted_route_catalog" if actor is None else "authenticated_operator",
                         {"mode": self.mode, "version": version, "active_count": len(epochs),
                          **({"operator": actor} if actor is not None else {})})
        return saved

    def _current(self):
        """Reconcile the latest trusted catalog and retire epochs across activation changes."""
        entries = self._catalog()
        if not self.managed:
            return entries, None
        saved = self.store.get(WHITELIST_KIND, "current")
        if saved:
            saved = self._write(saved, saved["selections"], entries or {})
        return entries, saved

    def _view(self, entries, saved):
        version = self._version(saved)
        selections = saved["selections"] if saved else {}
        pending = [{**row, "category": selections[key], "active": False, "status": "directory_unverified"}
                   for key, row in (saved or {}).get("known", {}).items() if key not in (entries or {})]
        extra = {**({"native": True} if self.native else {}), **({"pending_routes": pending} if pending else {})}
        if entries is None:
            return {**unavailable_whitelist(self.mode, version), **extra}
        epochs = saved["epochs"] if saved else {}
        toggles = saved.get("toggles", {}) if saved else {}
        return {"available": True, "mode": self.mode, "version": version, **extra,
                "route_revision": self._revision(entries), "routes": [
                    {**entry, "category": selections.get(key, "off"), "active": key in epochs,
                     "intake": toggles.get(key, {}).get("intake", True),
                     "outbound": toggles.get(key, {}).get("outbound", False),
                     **({"status": "confirmation_required"} if selections.get(key) == self.mode and key not in epochs else {})}
                    for key, entry in entries.items()]}

    def snapshot(self):
        with self.store.transaction():
            return self._view(*self._current())

    def routes(self):
        with self.store.transaction():
            entries, _saved = self._current()
            return {key: entry["route"] for key, entry in (entries or {}).items()}

    def epoch(self, route):
        if not self.managed or not _route_valid(route, self.store.scope):
            return None
        with self.store.transaction():
            entries, saved = self._current()
            key = route_key(route)
            if entries and saved and entries.get(key, {}).get("route") == route:
                return saved["epochs"].get(key)
            return None

    def permit(self, route, *, sending=False):
        if not self.managed:
            return True
        if not _route_valid(route, self.store.scope):
            return False
        with self.store.transaction():
            entries, saved = self._current()
            key = route_key(route)
            if not saved or not entries or entries.get(key, {}).get("route") != route or not saved["epochs"].get(key):
                return False
            toggles = saved.get("toggles", {}).get(key, {})
            return toggles.get("outbound", False) if sending else toggles.get("intake", True)

    def toggles(self, route):
        """Per-group intake/outbound switches; outbound defaults to off."""
        defaults = {"intake": True, "outbound": False}
        if not self.managed or not _route_valid(route, self.store.scope):
            return dict(defaults)
        with self.store.transaction():
            entries, saved = self._current()
            key = route_key(route)
            if not entries or not saved:
                return dict(defaults)
            return {**defaults, **saved.get("toggles", {}).get(key, {})}

    def category(self, route):
        """Current selection category (off/test/production) for one route."""
        if not self.managed or not _route_valid(route, self.store.scope):
            return "off"
        with self.store.transaction():
            entries, saved = self._current()
            key = route_key(route)
            if not entries or not saved:
                return "off"
            return saved["selections"].get(key, "off")

    def _review(self, payload, entries, saved):
        if not isinstance(payload, dict) or payload.keys() != SAVE_FIELDS:
            raise ValueError("invalid WeCom group whitelist fields")
        expected_version, revision, rows = payload["expected_version"], payload["route_revision"], payload["selections"]
        if (type(expected_version) is not int or expected_version < 0 or not _valid_id(revision, 64)
                or not isinstance(rows, list) or len(rows) > MAX_ROUTES):
            raise ValueError("invalid WeCom group whitelist selection")
        if entries is None:
            raise IntegrationUnavailable("trusted WeCom group catalog is unavailable")
        if expected_version != self._version(saved) or revision != self._revision(entries):
            raise TradeConflict("WeCom group whitelist or trusted routes changed after review")
        selections = {}
        for row in rows:
            if (not isinstance(row, dict) or not {"route", "category"} <= row.keys()
                    or row.keys() - {"route", "category", "intake", "outbound"}):
                raise ValueError("invalid WeCom group whitelist selection")
            if not _route_valid(row["route"], self.store.scope) or row["category"] not in CATEGORIES:
                raise ValueError("invalid WeCom group whitelist selection")
            if "intake" in row and type(row["intake"]) is not bool or "outbound" in row and type(row["outbound"]) is not bool:
                raise ValueError("invalid WeCom group whitelist switches")
            key = route_key(row["route"])
            if entries.get(key, {}).get("route") != row["route"]:
                raise PermissionError("WeCom group route is not approved by the deployment")
            if key in selections:
                raise ValueError("duplicate WeCom group whitelist selection")
            selections[key] = row["category"]
        if selections.keys() != entries.keys():
            raise ValueError("review and select a category for every trusted WeCom group route")
        selections = {key: category for key, category in {**(saved or {}).get("selections", {}), **selections}.items()
                      if category != "off"}
        toggles = {**((saved or {}).get("toggles", {})), **{
            key: {"intake": row.get("intake", True), "outbound": row.get("outbound", False)}
            for row in rows if row["category"] != "off" for key in (route_key(row["route"]),)}}
        return selections, toggles

    def save(self, payload, actor):
        with self.store.transaction():
            entries, saved = self._current()
            try:
                selections, toggles = self._review(payload, entries, saved)
            except (IntegrationUnavailable, PermissionError, TradeConflict, ValueError) as error:
                rejected = error
            else:
                return self._view(entries, self._write(saved, selections, entries, actor=actor, toggles=toggles))
        raise rejected
