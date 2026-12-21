"""Rehearse the managed whitelist transition without constructing a live service."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
import sqlite3
import time
from uuid import uuid4

from middle_platform.store import TradeStore
from middle_platform.wecom_group_whitelist import WHITELIST_KIND, WeComGroupWhitelist, route_key
from state_backup import readonly


@dataclass(frozen=True)
class Authorization:
    version: int
    body: dict

    @classmethod
    def read(cls, database, scope):
        with readonly(database) as connection:
            row = connection.execute("SELECT version, body FROM trade_entities WHERE scope=? AND kind=? AND id='current'",
                                     (scope, WHITELIST_KIND)).fetchone()
        if not row:
            raise ValueError("existing whitelist is missing")
        return cls(row[0], json.loads(row[1]))

    def rehearse(self, binding, catalog, *, already_native):
        memory = f"file:release-{uuid4().hex}?mode=memory&cache=shared"

        def connect():
            return sqlite3.connect(memory, uri=True)

        with closing(connect()):
            store = TradeStore(connect, binding["scope"])
            with store.transaction() as connection:
                connection.execute("INSERT INTO trade_entities VALUES(?,?,?,?,?,?,?)",
                                   (store.scope, WHITELIST_KIND, "current", json.dumps(self.body), self.version, 0, 0))
            whitelist = WeComGroupWhitelist(store, time.time, "production", lambda: catalog,
                                            native=True, native_binding=binding)
            view = whitelist.snapshot()
            if not view["available"]:
                raise ValueError("native group directory unavailable")
            epochs = self.body["epochs"]
            active = {route_key(row["route"]): row for row in view["routes"] if row["active"]}
            if active.keys() != epochs.keys():
                raise ValueError("release would change existing group authorizations")
            expected = dict(epochs)
            if not already_native:
                for key, row in active.items():
                    if {"binding_revision", "identity_revision"} & epochs[key].keys():
                        raise ValueError("static authorization already contains native proofs")
                    expected[key] = {**epochs[key], "binding_revision": row["binding_revision"],
                                     "identity_revision": row["identity_revision"]}
            target = Authorization(self.version + int(expected != epochs), {**self.body, "epochs": expected})
            saved = store.get(WHITELIST_KIND, "current")
            if saved["_version"] != target.version or any(saved[key] != value for key, value in target.body.items()):
                raise ValueError("release would change a switch, authorization time or saved group")
            for row in view["routes"]:
                if route_key(row["route"]) not in self.body["selections"] and row["category"] != "off":
                    raise ValueError("an unselected group would become eligible")
            return target, list(active.values())

    def restore(self, database, scope, migrated):
        """Undo only our proof additions, never a subsequent operator decision or message."""
        current = Authorization.read(database, scope)
        if current == self:
            return
        if current != migrated or migrated.version != self.version + 1:
            raise ValueError("whitelist changed independently; automatic rollback refused")
        prior = self.body["epochs"]
        stripped = {key: {field: value for field, value in epoch.items()
                          if field not in ("binding_revision", "identity_revision")}
                    for key, epoch in migrated.body["epochs"].items()}
        if stripped != prior or {**migrated.body, "epochs": stripped} != self.body:
            raise ValueError("rollback is not a proof-only transition")
        store = TradeStore(lambda: sqlite3.connect(database.resolve(strict=True).as_uri() + "?mode=rw", uri=True), scope)
        with store.transaction():
            restored = store.put(WHITELIST_KIND, "current", self.body, expected_version=migrated.version)
            store.audit(f"wecom-group-whitelist:{restored['_version']}", "wecom_group_whitelist_changed", "",
                        WHITELIST_KIND, "managed_release_rollback", {"version": restored["_version"],
                        "restored_from": self.version, "active_count": len(prior)})
