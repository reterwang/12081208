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
    def __init__(self, store, clock, mode="", reader=None):
        if mode not in ("", *MANAGED_MODES):
            raise ValueError("unsupported WeCom group mode")
        self.store = store
        self.clock = clock
        self.mode = mode
        self.reader = reader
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
            if not isinstance(candidate, dict) or candidate.keys() != {"route", "name"}:
                return None
            route, name = candidate["route"], candidate["name"]
            if (not _route_valid(route, self.store.scope) or route["group_id"] in group_ids
                    or not isinstance(name, str) or len(name) > 200 or not name.strip() or not name.isprintable()):
                return None
            group_ids.add(route["group_id"])
            entries[route_key(route)] = {"route": dict(route), "name": name}
        return dict(sorted(entries.items()))

    def _revision(self, entries):
        return _digest([self.mode, entries])

    @staticmethod
    def _version(saved):
        return saved["_version"] if saved else 0

    def _write(self, saved, selections, *, actor=None):
        previous = saved["selections"] if saved else {}
        old_epochs = saved["epochs"] if saved else {}
        epochs = {}
        for key, category in selections.items():
            if category == self.mode:
                epochs[key] = (old_epochs[key] if key in old_epochs and previous[key] == category
                               else {"id": uuid4().hex, "started_at": self.clock()})
        if previous == selections and old_epochs == epochs:
            return saved
        saved = self.store.put(WHITELIST_KIND, "current", {"selections": selections, "epochs": epochs},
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
            selections = {key: category for key, category in saved["selections"].items() if key in (entries or {})}
            saved = self._write(saved, selections)
        return entries, saved

    def _view(self, entries, saved):
        version = self._version(saved)
        if entries is None:
            return unavailable_whitelist(self.mode, version)
        selections = saved["selections"] if saved else {}
        epochs = saved["epochs"] if saved else {}
        return {"available": True, "mode": self.mode, "version": version,
                "route_revision": self._revision(entries), "routes": [
                    {**entry, "category": selections.get(key, "off"), "active": key in epochs}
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
        return self.epoch(route) is not None and (not sending or self.mode == "production")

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
            if (not isinstance(row, dict) or row.keys() != {"route", "category"}
                    or not _route_valid(row["route"], self.store.scope) or row["category"] not in CATEGORIES):
                raise ValueError("invalid WeCom group whitelist selection")
            key = route_key(row["route"])
            if entries.get(key, {}).get("route") != row["route"]:
                raise PermissionError("WeCom group route is not approved by the deployment")
            if key in selections:
                raise ValueError("duplicate WeCom group whitelist selection")
            selections[key] = row["category"]
        if selections.keys() != entries.keys():
            raise ValueError("review and select a category for every trusted WeCom group route")
        return {key: category for key, category in selections.items() if category != "off"}

    def save(self, payload, actor):
        with self.store.transaction():
            entries, saved = self._current()
            try:
                selections = self._review(payload, entries, saved)
            except (IntegrationUnavailable, PermissionError, ValueError) as error:
                rejected = error
            else:
                return self._view(entries, self._write(saved, selections, actor=actor))
        raise rejected
