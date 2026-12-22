"""Deployment-approved WeCom routes and administrator-selected group activation."""
from __future__ import annotations

import hashlib
import json
import math
from contextlib import contextmanager
from pathlib import Path
from threading import local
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
SALE_ACTIVATION = "sale_announcement_activation"
SAVE_FIELDS = {"expected_version", "route_revision", "selections"}
SWITCHES = {"intake": True, "outbound": False, "sale_announcement": False, "demand_reply": False}
_CATALOG_NOT_FETCHED = object()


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
    def __init__(self, store, clock, mode="", reader=None, *, native=False, native_binding=None):
        if mode not in ("", *MANAGED_MODES):
            raise ValueError("unsupported WeCom group mode")
        if native_binding is not None and (not native or not isinstance(native_binding, dict)
                or set(native_binding) != set(ROUTE_FIELDS[:-1]) or native_binding["scope"] != store.scope
                or not all(_valid_id(value) for value in native_binding.values())):
            raise ValueError("invalid native WeCom operating binding")
        self.store = store
        self.clock = clock
        self.mode = mode
        self.reader = reader
        self.native = native
        self.native_binding = dict(native_binding) if native_binding else None
        self._catalog_local = local()
        self.refresh_reader = None
        if self.managed:
            entries = self._catalog()
            with self.store.transaction():
                self._current(entries)

    @property
    def managed(self):
        return self.mode in MANAGED_MODES

    def _catalog(self, *, fresh=False):
        if not self.managed or self.reader is None:
            return None
        scoped = getattr(getattr(self, "_catalog_local", None), "entries", _CATALOG_NOT_FETCHED)
        if scoped is not _CATALOG_NOT_FETCHED and (not fresh or getattr(self._catalog_local, "fresh", False)):
            return scoped
        try:
            candidates = self.refresh_reader() if fresh and self.refresh_reader else self.reader()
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
            binding = getattr(self, "native_binding", None)
            if binding and (not candidate.get("identity_revision") or any(route[field] != binding[field] for field in binding)):
                return None
            group_ids.add(route["group_id"])
            entries[route_key(route)] = {**candidate, "route": dict(route)}
        return dict(sorted(entries.items()))

    @contextmanager
    def catalog_context(self, *, fresh=False):
        """Read the trusted catalog before a business transaction starts."""
        previous = getattr(self._catalog_local, "entries", _CATALOG_NOT_FETCHED)
        previous_fresh = getattr(self._catalog_local, "fresh", False)
        if previous is not _CATALOG_NOT_FETCHED and (not fresh or previous_fresh):
            yield previous
            return
        entries = self._catalog(fresh=fresh)
        self._catalog_local.entries = entries
        self._catalog_local.fresh = fresh or self.refresh_reader is None
        try:
            yield entries
        finally:
            self._catalog_local.fresh = previous_fresh
            self._catalog_local.entries = previous

    def _revision(self, entries):
        return _digest([self.mode, entries])

    @staticmethod
    def _version(saved):
        return saved["_version"] if saved else 0

    def _legacy_switches(self, saved):
        activation = self.store.get(SALE_ACTIVATION, "current") or {}
        routes = activation.get("routes", {})
        toggles, sales, replies = {}, {}, {}
        for key in saved["selections"]:
            prior = saved.get("toggles", {}).get(key, {})
            outbound = prior.get("outbound") is True
            epoch = saved["epochs"].get(key)
            sale = routes.get(key, activation)
            route = sale.get("route")
            enabled = bool(outbound and prior.get("sale_announcement", True) and epoch
                           and _route_valid(route, self.store.scope) and route_key(route) == key
                           and sale.get("epoch_id") == epoch["id"] and sale.get("activation_id")
                           and type(sale.get("activated_at")) in (int, float))
            switches = {"intake": prior.get("intake", True), "outbound": outbound, "sale_announcement": enabled,
                        "demand_reply": prior.get("demand_reply", outbound)}
            toggles[key] = switches
            if enabled and switches["intake"]:
                sales[key] = {field: sale[field] for field in ("activation_id", "activated_at")}
            if epoch and switches["intake"] and switches["demand_reply"]:
                replies[key] = max(epoch["started_at"], saved["updated_at"])
        return {**saved, "toggles": toggles, "sale_activations": sales, "demand_reply_enabled_at": replies}

    def _write(self, saved, selections, entries, *, actor=None, toggles=None, catalogs=None, reviewed=False):
        migrating = bool(saved and "sale_activations" not in saved)
        if migrating:
            saved = self._legacy_switches(saved)
        previous = saved["selections"] if saved else {}
        old_epochs = dict(saved["epochs"]) if saved else {}
        old_toggles = saved.get("toggles", {}) if saved else {}
        known = dict(saved.get("known", {})) if saved else {}
        known.update({key: {field: entry[field] for field in ("route", "name")}
                      for key, entry in entries.items() if key in selections})
        known = {key: row for key, row in known.items() if key in selections}
        revoked = set((saved or {}).get("revoked", ())) & selections.keys()
        for key in selections:
            prior = old_epochs.get(key)
            if (self.native_binding and prior and key in entries and key not in revoked
                    and "binding_revision" not in prior and "identity_revision" not in prior
                    and saved.get("known", {}).get(key, {}).get("route") == entries[key]["route"]):
                old_epochs[key] = {**prior, "binding_revision": entries[key]["binding_revision"],
                                   "identity_revision": entries[key]["identity_revision"]}
            if key not in entries or key in old_epochs and any(old_epochs[key].get(field) != entries[key].get(field)
                    for field in ("binding_revision", "identity_revision")):
                revoked.add(key)
        if reviewed:
            revoked.difference_update(entries)
        toggles = {key: dict(value) for key, value in (toggles if toggles is not None else old_toggles).items()
                   if key in selections}
        old_catalogs = (saved or {}).get("catalogs", {})
        catalogs = {key: value for key, value in (catalogs if catalogs is not None else old_catalogs).items()
                    if key in selections}
        old_sales = (saved or {}).get("sale_activations", {})
        old_replies = (saved or {}).get("demand_reply_enabled_at", {})
        epochs, sales, replies = {}, {}, {}
        for key, category in selections.items():
            if category not in MANAGED_MODES or key not in entries or key in revoked:
                continue
            proof = entries[key].get("binding_revision")
            old = old_epochs.get(key)
            identity = entries[key].get("identity_revision")
            switches = toggles[key]
            resumed = switches["intake"] and not old_toggles.get(key, SWITCHES)["intake"]
            if (old and not resumed and previous[key] == category and old.get("binding_revision") == proof
                    and old.get("identity_revision") == identity):
                epochs[key] = old
            elif reviewed or (not self.native and previous.get(key) == category):
                epochs[key] = {"id": uuid4().hex, "started_at": self.clock(),
                               **({"binding_revision": proof} if proof is not None else {}),
                               **({"identity_revision": identity} if identity is not None else {})}
            if key not in epochs or not switches["intake"]:
                continue
            same_epoch = epochs[key] == old
            if switches["sale_announcement"]:
                sales[key] = old_sales[key] if same_epoch and key in old_sales else {
                    "activation_id": uuid4().hex, "activated_at": self.clock()}
            if switches["demand_reply"]:
                replies[key] = old_replies[key] if same_epoch and key in old_replies else self.clock()
        if (not migrating and previous == selections and (saved or {}).get("epochs", {}) == epochs and old_toggles == toggles
                and old_catalogs == catalogs
                and sales == old_sales and replies == old_replies
                and known == (saved or {}).get("known", {})
                and revoked == set((saved or {}).get("revoked", ()))):
            return saved
        state = {"selections": selections, "epochs": epochs, "toggles": toggles, "known": known,
                 "revoked": sorted(revoked), "sale_activations": sales,
                 "demand_reply_enabled_at": replies}
        if catalogs:
            state["catalogs"] = catalogs
        saved = self.store.put(WHITELIST_KIND, "current", state, expected_version=self._version(saved))
        version = self._version(saved)
        self.store.audit(f"wecom-group-whitelist:{version}", "wecom_group_whitelist_changed", "", WHITELIST_KIND,
                         "trusted_route_catalog" if actor is None else "authenticated_operator",
                         {"mode": self.mode, "version": version, "active_count": len(epochs),
                          **({"operator": actor} if actor is not None else {})})
        return saved

    def _current(self, entries=_CATALOG_NOT_FETCHED):
        """Reconcile the latest trusted catalog and retire epochs across activation changes."""
        if entries is _CATALOG_NOT_FETCHED:
            entries = self._catalog()
        if not self.managed:
            return entries, None
        saved = self.store.get(WHITELIST_KIND, "current")
        if saved and entries is not None:
            saved = self._write(saved, saved["selections"], entries)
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
        catalogs = saved.get("catalogs", {}) if saved else {}
        return {"available": True, "mode": self.mode, "version": version, **extra,
                "route_revision": self._revision(entries), "routes": [
                    {**entry, "category": selections.get(key, "off"), "active": key in epochs,
                     **toggles.get(key, SWITCHES),
                     **({"catalog_group_id": catalogs[key]} if key in catalogs else {}),
                     **({"status": "confirmation_required"} if key in selections and key not in epochs else {})}
                    for key, entry in entries.items()]}

    def snapshot(self):
        entries = self._catalog()
        with self.store.transaction():
            return self._view(*self._current(entries))

    def routes(self):
        entries = self._catalog()
        with self.store.transaction():
            entries, _saved = self._current(entries)
            return {key: entry["route"] for key, entry in (entries or {}).items()}

    def _authorized(self, route, *, fresh=False):
        if not self.managed or not _route_valid(route, self.store.scope):
            return None, None
        entries = self._catalog(fresh=fresh)
        with self.store.transaction():
            entries, saved = self._current(entries)
            key = route_key(route)
            if not entries or not saved or key not in saved["epochs"] or entries.get(key, {}).get("route") != route:
                return None, None
            return saved, key

    def epoch(self, route, *, intake=False):
        saved, key = self._authorized(route)
        if saved and (not intake or saved["toggles"][key]["intake"]):
            return saved["epochs"][key]
        return None

    def permit(self, route, *, sending=False, purpose=None):
        if not self.managed:
            return True
        saved, key = self._authorized(route, fresh=sending)
        if not saved:
            return False
        toggles = saved["toggles"][key]
        if not sending:
            return toggles["intake"]
        if purpose in ("sale_announcement", "demand_reply"):
            return toggles["intake"] and toggles[purpose]
        return toggles["outbound"]

    def demand_reply_enabled_at(self, route):
        saved, key = self._authorized(route)
        return saved["demand_reply_enabled_at"].get(key) if saved else None

    def demand_reply_current(self, route, occurred_at):
        if not self.managed:
            return True
        enabled_at = self.demand_reply_enabled_at(route)
        return (enabled_at is not None and type(occurred_at) in (int, float)
                and math.isfinite(occurred_at) and occurred_at > enabled_at)

    def sale_state(self):
        entries = self._catalog()
        with self.store.transaction():
            entries, saved = self._current(entries)
            version = self._version(saved)
            if not entries or not saved:
                return version, {}
            return version, {key: {**entry, **saved["toggles"][key], **saved["sale_activations"].get(key, {})}
                             for key, entry in entries.items() if key in saved["epochs"]}

    def activate_sale(self, route, enabled, expected_version, actor):
        if type(enabled) is not bool:
            raise ValueError("启停请求无效")
        entries = self._catalog(fresh=True)
        with self.store.transaction():
            entries, saved = self._current(entries)
            key = route_key(route) if _route_valid(route, self.store.scope) else None
            if not entries or not saved or key not in saved["epochs"] or entries.get(key, {}).get("route") != route:
                rejected = PermissionError("当前群接入状态已变更")
            elif type(expected_version) is not int or expected_version != self._version(saved):
                rejected = TradeConflict("成交播报配置已变更，请重新读取")
            else:
                toggles = dict(saved["toggles"])
                if toggles[key]["sale_announcement"] != enabled:
                    toggles[key] = {**toggles[key], "sale_announcement": enabled}
                    self._write(saved, saved["selections"], entries, actor=actor, toggles=toggles)
                    self.store.audit("sale-activation:" + uuid4().hex, "sale_announcement_activation_changed",
                                     route["group_id"], key, "authenticated_operator", {"operator": actor, "route": route,
                                     "enabled": enabled, "expected_version": expected_version})
                return
        raise rejected

    def toggles(self, route):
        """Per-group intake/outbound switches; outbound defaults to off."""
        if not self.managed or not _route_valid(route, self.store.scope):
            return dict(SWITCHES)
        entries = self._catalog()
        with self.store.transaction():
            entries, saved = self._current(entries)
            key = route_key(route)
            if not entries or not saved or key not in entries:
                return dict(SWITCHES)
            return dict(saved["toggles"].get(key, SWITCHES))

    def category(self, route):
        """Current selection category (off/test/production) for one route."""
        if not self.managed or not _route_valid(route, self.store.scope):
            return "off"
        entries = self._catalog()
        with self.store.transaction():
            entries, saved = self._current(entries)
            key = route_key(route)
            if not entries or not saved:
                return "off"
            return saved["selections"].get(key, "off")

    def _review(self, payload, entries, saved, available_catalogs):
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
        toggles = dict((saved or {}).get("toggles", {}))
        catalogs = dict((saved or {}).get("catalogs", {}))
        for row in rows:
            if (not isinstance(row, dict) or not {"route", "category"} <= row.keys()
                    or row.keys() - {"route", "category", "catalog_group_id"} - SWITCHES.keys()):
                raise ValueError("invalid WeCom group whitelist selection")
            if not _route_valid(row["route"], self.store.scope) or row["category"] not in CATEGORIES:
                raise ValueError("invalid WeCom group whitelist selection")
            if any(field in row and type(row[field]) is not bool for field in SWITCHES):
                raise ValueError("invalid WeCom group whitelist switches")
            key = route_key(row["route"])
            if entries.get(key, {}).get("route") != row["route"]:
                raise PermissionError("WeCom group route is not approved by the deployment")
            if key in selections:
                raise ValueError("duplicate WeCom group whitelist selection")
            selections[key] = row["category"]
            prior = toggles.get(key, SWITCHES)
            toggles[key] = {field: row.get(field, prior[field]) for field in SWITCHES}
            if "catalog_group_id" in row:
                catalog_group_id = row["catalog_group_id"]
                if catalog_group_id != "" and not _valid_id(catalog_group_id):
                    raise ValueError("invalid WeCom group catalog mapping")
                if not catalog_group_id:
                    catalogs.pop(key, None)
                elif row["category"] != "off" and catalog_group_id != catalogs.get(key):
                    if catalog_group_id not in available_catalogs:
                        raise TradeConflict("所选货盘已不可用，请刷新后重新选择")
                    catalogs[key] = catalog_group_id
        if selections.keys() != entries.keys():
            raise ValueError("review and select a category for every trusted WeCom group route")
        selections = {key: category for key, category in {**(saved or {}).get("selections", {}), **selections}.items()
                      if category != "off"}
        return selections, toggles, catalogs

    def save(self, payload, actor, *, available_catalogs=()):
        entries = self._catalog(fresh=True)
        with self.store.transaction():
            entries, saved = self._current(entries)
            try:
                selections, toggles, catalogs = self._review(payload, entries, saved, available_catalogs)
            except (IntegrationUnavailable, PermissionError, TradeConflict, ValueError) as error:
                rejected = error
            else:
                return self._view(entries, self._write(saved, selections, entries, actor=actor, toggles=toggles,
                                                       catalogs=catalogs, reviewed=True))
        raise rejected
