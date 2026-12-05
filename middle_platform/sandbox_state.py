"""Persistent synthetic trade adapters that never contact an external platform."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from .contracts import IntegrationUnavailable, exact_match, match_conditions, validate_filters, validate_snapshot
from .inbound import parse_sandbox_product_reference, sandbox_product_reference
from .store import TradeConflict, encode


MERCHANTS = tuple(f"M{number:02d}" for number in range(1, 6))
GROUPS = ("G01", "G02")
DEFAULT_PERMISSIONS = {"M01": ["G01", "G02"], "M02": ["G01"], "M03": ["G01"],
                       "M04": ["G02"], "M05": ["G02"]}
FAULT_ALIASES = {"pending": "unknown", "not_sent": "not_executed"}


def _merchant(value):
    if value not in MERCHANTS:
        raise PermissionError("unknown synthetic merchant")
    return value


def _identifier(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError("invalid " + name)
    return value


class SandboxState:
    """Store one scope atomically; configure once, then mutate controlled fixtures.

    Products may be replaced with a list or ``{"replace": [...]}``, or patched
    with ``{"upsert": [...]}``. Permissions and private channels merge by merchant;
    faults replace the whole fault map. A fault string persists, while
    ``{"next": "unknown"}`` is consumed once. Unknown send/execute faults apply
    the synthetic effect unless ``apply`` is false. Inspection reveals durable
    evidence; it never asserts nonexecution for an effect that already exists.
    """

    def __init__(self, directory: Path, scope: str, clock: Callable):
        self.directory = Path(directory)
        self.scope = _identifier(scope, "sandbox scope")
        self.clock = clock
        self._lock = threading.RLock()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "sandbox.sqlite3"
        with self._lock, closing(sqlite3.connect(self.path, timeout=30)) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS sandbox (singleton INTEGER PRIMARY KEY CHECK(singleton=1), scope TEXT NOT NULL, payload TEXT NOT NULL)")
            connection.execute("INSERT OR IGNORE INTO sandbox VALUES (1, ?, ?)", (scope, encode(self._initial())))
            stored_scope = connection.execute("SELECT scope FROM sandbox WHERE singleton=1").fetchone()[0]
            if stored_scope != scope:
                raise PermissionError("sandbox directory belongs to another scope")
        self.backend = SandboxBackend(self)
        self.messenger = SandboxMessenger(self)

    def _initial(self):
        return {"scope": self.scope, "synthetic": True, "configured": False, "products": [],
                "permissions": copy.deepcopy(DEFAULT_PERMISSIONS),
                "private_channels": {merchant: "DM/" + merchant for merchant in MERCHANTS},
                "identity": {alias: merchant for merchant in MERCHANTS for alias in (merchant, "wx-" + merchant)},
                "quantity_reliable": True, "inbox": [], "operations": [], "receipts": {}, "queries": [], "attempts": [],
                "faults": {}, "catalog_version": 1}

    @contextmanager
    def _transaction(self):
        with self._lock, closing(sqlite3.connect(self.path, timeout=30)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            stored_scope, payload = connection.execute("SELECT scope, payload FROM sandbox WHERE singleton=1").fetchone()
            if stored_scope != self.scope:
                raise PermissionError("sandbox scope changed")
            state = json.loads(payload)
            state.setdefault("attempts", [])
            yield state
            connection.execute("UPDATE sandbox SET payload=? WHERE singleton=1", (encode(state),))

    def snapshot(self) -> dict:
        with self._transaction() as state:
            return copy.deepcopy(state)

    def configure(self, fixture: dict) -> dict:
        with self._transaction() as state:
            if state["configured"]:
                raise TradeConflict("sandbox fixture is already configured")
            self._change(state, fixture)
            state["configured"] = True
            return copy.deepcopy(state)

    def mutate(self, changes: dict) -> dict:
        with self._transaction() as state:
            if not state["configured"]:
                raise TradeConflict("configure the sandbox fixture before mutation")
            self._change(state, changes)
            return copy.deepcopy(state)

    def _change(self, state, changes):
        allowed = {"products", "permissions", "private_channels", "quantity_reliable", "faults"}
        if not isinstance(changes, dict) or set(changes) - allowed:
            raise ValueError("unsupported sandbox fixture fields")
        before = encode({key: state[key] for key in allowed - {"faults"}})
        if "products" in changes:
            value = changes["products"]
            if isinstance(value, list):
                state["products"] = self._products(value)
            elif isinstance(value, dict) and len(value) == 1 and "replace" in value:
                state["products"] = self._products(value["replace"])
            elif isinstance(value, dict) and len(value) == 1 and "upsert" in value:
                if not isinstance(value["upsert"], list):
                    raise ValueError("product upsert must be a list")
                products = {product["id"]: product for product in state["products"]}
                for patch in value["upsert"]:
                    if not isinstance(patch, dict):
                        raise ValueError("invalid product patch")
                    identifier = _identifier(patch.get("id"), "product identity")
                    prior = products.get(identifier, {})
                    merged = {**prior, **patch}
                    if prior and "version" not in patch and encode(merged) != encode(prior):
                        merged["version"] = prior["version"] + 1
                    products[identifier] = merged
                state["products"] = self._products(list(products.values()))
            else:
                raise ValueError("products require a replacement list or one replace/upsert operation")
        if "permissions" in changes:
            if not isinstance(changes["permissions"], dict):
                raise ValueError("permissions must map merchants to groups")
            for merchant, groups in changes["permissions"].items():
                _merchant(merchant)
                if not isinstance(groups, list) or any(group not in GROUPS for group in groups):
                    raise ValueError("unknown synthetic group permission")
                state["permissions"][merchant] = list(dict.fromkeys(groups))
        if "private_channels" in changes:
            if not isinstance(changes["private_channels"], dict):
                raise ValueError("private channels must be a merchant map")
            for merchant, channel in changes["private_channels"].items():
                _merchant(merchant)
                if channel not in {"", "DM/" + merchant}:
                    raise ValueError("private channel must belong to its synthetic merchant")
                state["private_channels"][merchant] = channel
        if "quantity_reliable" in changes:
            if type(changes["quantity_reliable"]) is not bool:
                raise ValueError("quantity reliability must be boolean")
            state["quantity_reliable"] = changes["quantity_reliable"]
        if "faults" in changes:
            state["faults"] = self._validate_faults(changes["faults"])
        if before != encode({key: state[key] for key in allowed - {"faults"}}):
            state["catalog_version"] += 1

    @staticmethod
    def _products(products):
        if not isinstance(products, list):
            raise ValueError("products must be a list")
        result = []
        identifiers = set()
        for source in products:
            if not isinstance(source, dict):
                raise ValueError("invalid synthetic product")
            product = copy.deepcopy(source)
            identifier = _identifier(product.get("id"), "product identity")
            if identifier in identifiers:
                raise ValueError("duplicate synthetic product identity")
            identifiers.add(identifier)
            _merchant(product.get("seller_id"))
            if product.get("group_id") not in GROUPS:
                raise ValueError("product requires one synthetic group")
            product.setdefault("status", "available")
            product.setdefault("version", 1)
            if product["status"] not in {"available", "sold", "unlisted"}:
                raise ValueError("invalid product status")
            if type(product["version"]) is not int or product["version"] < 1:
                raise ValueError("invalid product version")
            if "quantity" in product and (type(product["quantity"]) is not int or product["quantity"] < 0):
                raise ValueError("invalid product quantity")
            if "price" in product and (type(product["price"]) not in {int, float} or not math.isfinite(product["price"]) or product["price"] < 0):
                raise ValueError("invalid product price")
            if "stock_id" in product:
                _identifier(product["stock_id"], "stock identity")
            encode(product)
            result.append(product)
        return result

    @staticmethod
    def _validate_faults(faults):
        if not isinstance(faults, dict) or set(faults) - {"send", "execute", "inspect", "model"}:
            raise ValueError("invalid sandbox fault channels")
        for name, fault in faults.items():
            mode = fault.get("next") if isinstance(fault, dict) else fault
            if isinstance(fault, dict) and (set(fault) - {"next", "apply"} or "next" not in fault):
                raise ValueError("fault objects require next and optional apply")
            if not isinstance(mode, str) or not mode or len(mode) > 80:
                raise ValueError("invalid sandbox fault mode")
            if name != "model" and FAULT_ALIASES.get(mode, mode) not in {"confirmed", "unknown", "not_executed"}:
                raise ValueError("unsupported adapter fault mode")
            if isinstance(fault, dict) and "apply" in fault and (name not in {"send", "execute"} or type(fault["apply"]) is not bool):
                raise ValueError("apply is a boolean for send/execute faults")
        return copy.deepcopy(faults)

    @staticmethod
    def _consume_fault(state, name, default):
        fault = state["faults"].get(name, default)
        if isinstance(fault, dict):
            del state["faults"][name]
            return FAULT_ALIASES.get(fault["next"], fault["next"]), fault.get("apply", True)
        return FAULT_ALIASES.get(fault, fault), True

    def consume_fault(self, name: str, default: str = "") -> str:
        if name not in {"send", "execute", "inspect", "model"}:
            raise ValueError("unknown sandbox fault channel")
        with self._transaction() as state:
            mode, applied = self._consume_fault(state, name, default)
            return mode

    def take_fault(self, name: str, default: str = "") -> str:
        return self.consume_fault(name, default)

    def _receipt(self, action_key, kind, payload, *, executed):
        identity = hashlib.sha256(encode([self.scope, action_key]).encode("utf-8")).hexdigest()[:24]
        receipt = {"scope": self.scope, "action_key": action_key, "synthetic": True,
                   "receiver_visible": False, "recipient_read": False,
                   "state": "confirmed" if executed else "blocked"}
        if executed:
            receipt.update(message_id="sandbox:" + identity, account_id="sandbox-account", binding_id="sandbox-binding",
                           conversation_id=payload.get("conversation_id", ""))
        else:
            receipt["definitely_not_sent" if kind == "send" else "definitely_not_executed"] = True
            receipt["reason"] = "synthetic executor verified no side effect"
        return receipt

    def _perform(self, kind, operation, payload, action_key, validate, apply):
        _identifier(action_key, "action identity")
        if not isinstance(payload, dict):
            raise ValueError("action payload must be an object")
        fingerprint = encode([kind, operation, payload])
        with self._transaction() as state:
            state["attempts"].append({"action_key": action_key, "kind": kind, "at": float(self.clock())})
            prior = next((entry for entry in state["operations"] if entry["action_key"] == action_key), None)
            if prior:
                if prior["fingerprint"] != fingerprint:
                    raise TradeConflict("action identity was reused with different content")
                if prior["applied"] or prior["response"]["state"] == "unknown":
                    return copy.deepcopy(prior["response"])
            validate(state, payload)
            mode, should_apply = self._consume_fault(state, kind, "confirmed")
            executed = mode != "not_executed" and (mode != "unknown" or should_apply)
            if executed:
                apply(state, payload)
            canonical = self._receipt(action_key, kind, payload, executed=executed)
            response = ({"scope": self.scope, "action_key": action_key, "synthetic": True, "receiver_visible": False,
                         "state": "unknown", "reason": "synthetic execution receipt was lost; inspect before retry"}
                        if mode == "unknown" else canonical)
            entry = {"action_key": action_key, "kind": kind, "operation": operation, "payload": copy.deepcopy(payload),
                     "fingerprint": fingerprint, "applied": executed, "response": response, "at": float(self.clock()),
                     "attempts": [*(prior.get("attempts", []) if prior else []), copy.deepcopy(response)]}
            if prior:
                state["operations"][state["operations"].index(prior)] = entry
            else:
                state["operations"].append(entry)
            state["receipts"][action_key] = canonical
            if kind == "send" and executed:
                state["inbox"].append({"action_key": action_key, "payload": copy.deepcopy(payload),
                                       "receipt": copy.deepcopy(canonical), "at": float(self.clock()), "synthetic": True})
            return copy.deepcopy(response)

    def _inspect(self, kind, action):
        if not isinstance(action, dict):
            raise ValueError("inspection requires an action")
        action_key = _identifier(action.get("action_key"), "action identity")
        with self._transaction() as state:
            entry = next((entry for entry in state["operations"] if entry["action_key"] == action_key), None)
            if entry and entry["kind"] != kind:
                raise TradeConflict("inspection channel does not match the action")
            mode, applied = self._consume_fault(state, "inspect", "confirmed")
            if mode == "unknown" or mode == "not_executed" and entry and entry["applied"]:
                return {"state": "unknown", "scope": self.scope, "action_key": action_key, "synthetic": True,
                        "receiver_visible": False, "reason": "synthetic inspection has no conclusive receipt"}
            if entry:
                receipt = copy.deepcopy(state["receipts"][action_key])
                entry["response"] = receipt
                return receipt
            return self._receipt(action_key, kind, {}, executed=False)


class SandboxBackend:
    """Implement TradeBackend using current synthetic identity and inventory."""

    def __init__(self, state: SandboxState):
        self.state = state

    def resolve_member(self, wechat_id: str, group_id: str) -> dict:
        state = self.state.snapshot()
        merchant = state["identity"].get(wechat_id)
        approved = merchant is not None and (group_id == "" or group_id in state["permissions"][merchant])
        return {"approved": approved, "merchant_id": merchant or "", "synthetic": True,
                "membership_verified": merchant is not None and group_id in GROUPS,
                "membership_state": "joined" if approved and group_id else "left"}

    @staticmethod
    def _visible(state, viewer_id, product):
        group = product["group_id"]
        return group in state["permissions"][viewer_id] and group in state["permissions"][product["seller_id"]]

    def query_goods(self, viewer_id: str, filters: dict, *, seller_id: str = "", group_id: str = "") -> dict:
        _merchant(viewer_id)
        filters = validate_filters(filters)
        if seller_id:
            _merchant(seller_id)
        if group_id and group_id not in GROUPS:
            raise PermissionError("unknown synthetic group")
        with self.state._transaction() as state:
            visible = [product for product in state["products"] if self._visible(state, viewer_id, product)
                       and (not seller_id or product["seller_id"] == seller_id)
                       and (not group_id or product["group_id"] == group_id)]
            if any(product["status"] == "available" and product["quantity"] > 0
                   and match_conditions(product, filters) is None for product in visible):
                raise IntegrationUnavailable("synthetic inventory is missing a requested condition")
            products = [copy.deepcopy(product) for product in visible if exact_match(product, filters)]
            state["queries"].append({"viewer_id": viewer_id, "filters": copy.deepcopy(filters), "seller_id": seller_id,
                                     "group_id": group_id, "product_ids": [product["id"] for product in products],
                                     "catalog_version": state["catalog_version"], "at": float(self.state.clock()),
                                     "permission_checked": True, "synthetic": True})
            source = {"id": "sandbox-state", "domain": "synthetic", "dataset_id": self.state.scope,
                      "version": "catalog:" + str(state["catalog_version"]), "observed_at": None}
            grants = {product["id"]: product["version"] for product in products
                      if product["seller_id"] == seller_id and product["group_id"] == group_id}
            return {"products": products, "permission_checked": True, "quantity_reliable": state["quantity_reliable"],
                    "sale_permission": {"operation": "mark_sold", "scope": self.state.scope,
                        "viewer_id": viewer_id, "merchant_id": seller_id, "seller_id": seller_id, "group_id": group_id,
                        "allowed": viewer_id == seller_id and group_id in state["permissions"].get(seller_id, []),
                        "current": True, "product_ids": list(grants), "expected_versions": grants, "source": source},
                    "catalog_version": state["catalog_version"], "synthetic": True, "complete": True,
                    "data_source": "synthetic", "source": "sandbox-state", "dataset_id": self.state.scope,
                    "query_evidence": {
                        "query": {"viewer_id": viewer_id, "filters": copy.deepcopy(filters), "seller_id": seller_id, "group_id": group_id},
                        "source": source,
                        "coverage": {"complete": True, "basis": "full_enumeration"},
                    }}

    def product_link(self, product_ids: list[str], viewer_id: str) -> str:
        _merchant(viewer_id)
        if not isinstance(product_ids, list) or not product_ids or len(set(product_ids)) != len(product_ids):
            raise ValueError("product links require unique product identities")
        state = self.state.snapshot()
        available = {product["id"] for product in state["products"]
                     if self._visible(state, viewer_id, product) and exact_match(product, {})}
        if not set(product_ids).issubset(available):
            raise PermissionError("product link references unavailable or unauthorized goods")
        return sandbox_product_reference(self.state.scope, product_ids)

    def resolve_product_reference(self, reference: str, viewer_id: str, *, seller_id: str = "", group_id: str = "") -> dict:
        _merchant(viewer_id)
        if seller_id:
            _merchant(seller_id)
        if group_id and group_id not in GROUPS:
            raise PermissionError("unknown synthetic group")
        product_ids = parse_sandbox_product_reference(reference, self.state.scope)
        state = self.state.snapshot()
        products_by_id = {product["id"]: product for product in state["products"]}
        if any(identifier not in products_by_id for identifier in product_ids):
            raise ValueError("product reference is unavailable")
        products = [products_by_id[identifier] for identifier in product_ids]
        if any(not self._visible(state, viewer_id, product)
               or seller_id and product["seller_id"] != seller_id
               or group_id and product["group_id"] != group_id for product in products):
            raise PermissionError("product reference is outside the current seller or group permissions")
        if any(not exact_match(product, {}) for product in products):
            raise ValueError("product reference is not currently available for sale")
        snapshot = validate_snapshot({"products": products, "permission_checked": True,
                                      "quantity_reliable": state["quantity_reliable"]}, {})
        return {"reference": reference, "product_ids": product_ids, "products": copy.deepcopy(products),
                "permission_checked": True, "quantity_reliable": snapshot["quantity_reliable"], "synthetic": True,
                "catalog_version": state["catalog_version"], "complete": True, "data_source": "synthetic",
                "source": "sandbox-state", "dataset_id": self.state.scope, "query_evidence": {
                    "query": {"viewer_id": viewer_id, "filters": {}, "seller_id": seller_id, "group_id": group_id},
                    "reference": reference, "product_ids": list(product_ids),
                    "source": {"id": "sandbox-state", "domain": "synthetic", "dataset_id": self.state.scope,
                               "version": "catalog:" + str(state["catalog_version"]), "observed_at": None},
                    "coverage": {"complete": True, "basis": "reference_collection"},
                }}

    def result_link(self, result_id: str, filters: dict, buyer_id: str) -> str:
        _identifier(result_id, "result identity")
        _merchant(buyer_id)
        validate_filters(filters)
        return "https://sandbox.invalid/results/" + quote(result_id, safe="")

    def can_private_message(self, merchant_id: str) -> str:
        _merchant(merchant_id)
        return self.state.snapshot()["private_channels"][merchant_id]

    def authenticate_viewer(self, credential: str) -> str:
        if not isinstance(credential, str) or credential not in {"viewer:" + merchant for merchant in MERCHANTS}:
            raise PermissionError("synthetic viewer authentication required")
        return credential.removeprefix("viewer:")

    def execute(self, operation: str, payload: dict, idempotency_key: str) -> dict:
        if operation not in {"mark_sold", "sync_membership"}:
            raise ValueError("unsupported synthetic platform operation")
        result = self.state._perform("execute", operation, payload, idempotency_key,
                                   lambda state, body: self._validate_execute(state, operation, body),
                                   lambda state, body: self._apply_execute(state, operation, body))
        return self._sold_receipt(result, payload, idempotency_key) if operation == "mark_sold" and payload.get("sale_evidence") else result

    def _sold_receipt(self, result, payload, key):
        state = self.state.snapshot()
        entry = next((item for item in state["operations"] if item["action_key"] == key), None)
        if not entry or entry.get("fingerprint") != encode(["execute", "mark_sold", payload]):
            return {"state": "unknown", "operation": "mark_sold", "action_key": key}
        source = payload["sale_evidence"]["inventory"]["query_receipt"]["source"]
        executed = entry["applied"] is True
        permitted = payload["group_id"] in state["permissions"].get(payload["merchant_id"], [])
        return {"state": result["state"], "operation": "mark_sold", "scope": self.state.scope,
            "action_key": key, "merchant_id": payload["merchant_id"], "group_id": payload["group_id"],
            "product_ids": list(payload["product_ids"]), "sale_quantity": payload["sale_quantity"],
            "all_sold": payload["all_sold"], "expected_versions": copy.deepcopy(payload["expected_versions"]),
            "permission_checked": permitted, "effect_verified": result["state"] == "confirmed" and executed,
            "attempt": len(entry["attempts"]), "receipt_id": "sandbox-sale:" + hashlib.sha256(encode([key, len(entry["attempts"]), result["state"]]).encode()).hexdigest()[:24],
            "source": {**source, "observed_at": self.state.clock()}, "synthetic": True, "receiver_visible": False,
            **({"definitely_not_executed": True, "same_key_retry_allowed": True}
               if not executed and result.get("definitely_not_executed") is True else {})}

    @staticmethod
    def _validate_execute(state, operation, payload):
        merchant = _merchant(payload.get("merchant_id"))
        group = payload.get("group_id")
        if payload.get("operation", operation) != operation or group not in GROUPS:
            raise ValueError("operation or group does not match the execution payload")
        if operation == "sync_membership":
            if payload.get("membership_state") not in {"joined", "left"} or payload.get("remove_group_display_only") is not True:
                raise ValueError("membership writes may only change group display permissions")
            return
        if group not in state["permissions"][merchant]:
            raise PermissionError("seller has no current group permission")
        identifiers = payload.get("product_ids")
        if not isinstance(identifiers, list) or not identifiers or len(set(identifiers)) != len(identifiers):
            raise ValueError("sale requires unique product identities")
        products = [product for product in state["products"] if product["id"] in identifiers]
        if len(products) != len(identifiers) or any(product["seller_id"] != merchant or product["group_id"] != group
                                                  or not exact_match(product, {}) for product in products):
            raise PermissionError("sale references unavailable inventory or another seller")
        if "expected_versions" in payload and payload["expected_versions"] != {product["id"]: product["version"] for product in products}:
            raise ValueError("sale inventory version changed before the atomic synthetic write")
        if not state["quantity_reliable"] or any(not product.get("stock_id") or type(product.get("quantity")) is not int for product in products):
            raise ValueError("sale requires reliable stock quantities and identities")
        stock = {product["stock_id"]: product for product in products}
        for product in state["products"]:
            if product.get("stock_id") in stock and any(product.get(field) != stock[product["stock_id"]].get(field)
                                                       for field in ("seller_id", "quantity", "status", "version", "price")):
                raise ValueError("conflicting copies of one inventory identity")
        quantity = payload.get("sale_quantity")
        all_sold = payload.get("all_sold")
        if type(all_sold) is not bool or quantity is not None and (type(quantity) is not int or quantity <= 0):
            raise ValueError("sale quantity and completion scope must be explicit")
        available = sum(product["quantity"] for product in stock.values())
        if all_sold:
            if quantity is not None and quantity != available:
                raise ValueError("all-sold quantity disagrees with current stock")
        elif len(products) != 1 or quantity is None or quantity > available:
            raise ValueError("partial sale requires one product and a valid quantity")

    @staticmethod
    def _apply_execute(state, operation, payload):
        if operation == "sync_membership":
            groups = state["permissions"][payload["merchant_id"]]
            if payload["membership_state"] == "left":
                state["permissions"][payload["merchant_id"]] = [group for group in groups if group != payload["group_id"]]
            elif payload["group_id"] not in groups:
                groups.append(payload["group_id"])
        else:
            stock_ids = {product["stock_id"] for product in state["products"] if product["id"] in payload["product_ids"]}
            for product in state["products"]:
                if product.get("stock_id") in stock_ids:
                    product["quantity"] = 0 if payload["all_sold"] else product["quantity"] - payload["sale_quantity"]
                    product["status"] = "sold" if product["quantity"] == 0 else "available"
                    product["version"] += 1
        state["catalog_version"] += 1

    def inspect(self, action: dict) -> dict:
        payload = action.get("payload") or {}
        if payload.get("operation") == "mark_sold" and payload.get("sale_evidence"):
            entry = next((item for item in self.state.snapshot()["operations"] if item["action_key"] == action["action_key"]), None)
            if not entry or entry.get("fingerprint") != encode(["execute", "mark_sold", payload]):
                return {"state": "unknown", "operation": "mark_sold", "action_key": action["action_key"]}
            result = self.state._inspect("execute", action)
            return self._sold_receipt(result, payload, action["action_key"])
        return self.state._inspect("execute", action)


class SandboxMessenger:
    """Place confirmed synthetic executions in a durable, visibly synthetic inbox."""

    def __init__(self, state: SandboxState):
        self.state = state

    @staticmethod
    def _validate_send(state, payload):
        merchant = _merchant(payload.get("merchant_id"))
        conversation = payload.get("conversation_id")
        if not isinstance(payload.get("text"), str) or not payload["text"].strip():
            raise ValueError("synthetic message requires text")
        if conversation in GROUPS:
            if conversation not in state["permissions"][merchant] or payload.get("group_id", conversation) != conversation:
                raise PermissionError("merchant is not permitted in the target group")
        elif not conversation or conversation != state["private_channels"][merchant]:
            raise PermissionError("synthetic private channel is not available for this merchant")

    def send(self, payload: dict, idempotency_key: str) -> dict:
        return self.state._perform("send", "message", payload, idempotency_key,
                                   self._validate_send, lambda state, body: None)

    def inspect(self, action: dict) -> dict:
        return self.state._inspect("send", action)
