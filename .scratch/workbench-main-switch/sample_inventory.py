"""Read a fingerprinted local sample inventory without inventing native group posts."""

from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
from threading import RLock
from types import SimpleNamespace

from middle_platform.business import stable_id
from middle_platform.contracts import IntegrationUnavailable, MissingTradeBackend, exact_match, validate_filters, validate_snapshot
from middle_platform.group_product_csv import PREVIEW_NOTICE
from middle_platform.inbound import native_reply_text_matches
from middle_platform.posting_compliance import valid_id
from middle_platform.scoped_inventory import MANIFEST_LIMIT, ScopedInventoryBackend
from middle_platform.wecom_group_rules import EVIDENCE_ERRORS, WeComGroupRules, _coordinates, route_key
from middle_platform.wecom_group_whitelist import ROUTE_FIELDS


USER_CONFIG = {
    "inventory_file": "",
    "expected_sha256": "",
    "route_file": "",
    "roles_file": "",
    "members_file": "",
    "sender_id": "",
    "filters": {},
    "query": False,
    "max_members": 1000,
    "max_preview_products": 3,
}
SOURCE = "sample-miniapp-json"
SPEC_FIELDS = {"brand", "model", "memory", "capacity", "color", "condition", "price", "quantity", "status"}


class LocalSampleInventoryBackend(ScopedInventoryBackend):
    def __init__(self, filename, expected_sha256, route, roles, current_members_reader, *, other_groups=None):
        if (not isinstance(route, dict) or set(route) != set(ROUTE_FIELDS)
                or not all(valid_id(value) for value in route.values())
                or not route["group_id"].startswith("R:") or len(route["group_id"]) <= 2):
            raise ValueError("one complete native WeCom sample route is required")
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
            raise ValueError("a fixed lowercase sample inventory SHA256 is required")
        if (not isinstance(roles, dict) or type(roles.get("schema_version")) is not int
                or roles["schema_version"] != 1 or roles.get("data_source") != "sample"
                or roles.get("route") != route or not valid_id(roles.get("dataset_id"))
                or not isinstance(roles.get("members"), dict) or not roles["members"]
                or roles["members"].get(route["account_id"]) != "employee"
                or any(not valid_id(sender) or role not in ("employee", "merchant")
                       for sender, role in roles["members"].items())):
            raise ValueError("sample roles must match the original authorized route")
        if not callable(current_members_reader):
            raise ValueError("a current native members reader is required")
        self.filename = Path(filename).resolve(strict=True)
        self.expected_sha256, self.route = expected_sha256, deepcopy(route)
        self.roles_dataset_id = roles["dataset_id"]
        self.current_members_reader = current_members_reader
        self.other_groups = other_groups
        self._membership_lock = RLock()
        self._merchant_senders = {
            "q13-test-merchant-" + stable_id(route, roles["dataset_id"], sender): sender
            for sender, role in roles["members"].items() if role == "merchant"
        }
        self._sender_merchants = {sender: merchant for merchant, sender in self._merchant_senders.items()}
        super().__init__(self._manifest(), scope=route["scope"], group_id=route["group_id"])
        current = self._members() or {}
        self._startup_memberships = {sender: current[sender] for sender in self._sender_merchants if sender in current}
        self._revoked = set()

    def _manifest(self):
        try:
            with self.filename.open("rb") as source:
                raw = source.read(MANIFEST_LIMIT + 1)
            if len(raw) > MANIFEST_LIMIT or hashlib.sha256(raw).hexdigest() != self.expected_sha256:
                raise ValueError("sample inventory fingerprint changed")
            return json.loads(raw)
        except (OSError, ValueError) as error:
            raise IntegrationUnavailable("the fixed sample inventory is unavailable or changed") from error

    def _members(self):
        try:
            proof = self.current_members_reader(deepcopy(self.route))
            if (not isinstance(proof, dict) or set(proof) not in ({"route", "members"}, {"route", "members", "binding_revision"},
                    {"route", "members", "binding_revision", "identity_revision"})
                    or proof["route"] != self.route or not isinstance(proof["members"], list)
                    or len(proof["members"]) > USER_CONFIG["max_members"]):
                return None
            current = {}
            for member in proof["members"]:
                if (not isinstance(member, dict) or member.get("current") is not True
                        or member.get("verified") is not True or not valid_id(member.get("member_id"))
                        or not valid_id(member.get("membership_id")) or member["member_id"] in current):
                    return None
                current[member["member_id"]] = member["membership_id"]
            return current
        except Exception:
            return None

    def _require_current_merchant(self, merchant_id):
        with self._membership_lock:
            sender = self._merchant_senders.get(merchant_id)
            if sender is None or sender not in self._startup_memberships or sender in self._revoked:
                raise PermissionError("sample inventory requires an original verified merchant membership")
            current = self._members()
            if current is None:
                raise IntegrationUnavailable("current native membership could not be verified")
            self._revoked.update(sender for sender, membership in self._startup_memberships.items()
                                 if current.get(sender) != membership)
            if sender in self._revoked:
                raise PermissionError("the startup merchant membership is no longer current")

    def business_identity_capability(self, route):
        if route == self.route:
            return "sample"
        if (route["group_id"] != self.group_id
                and all(route[field] == self.route[field] for field in ("scope", "account_id", "binding_id"))
                and self.other_groups is not None and not isinstance(self.other_groups, MissingTradeBackend)):
            return "requires_member_approval"
        return "pending"

    def resolve_member(self, wechat_id, group_id):
        if self.other_groups is not None and group_id and group_id != self.group_id:
            return self.other_groups.resolve_member(wechat_id, group_id)
        denied = {"approved": False, "merchant_id": "", "data_source": "sample",
                  "dataset_id": self.roles_dataset_id}
        if group_id != self.group_id or not valid_id(wechat_id):
            return denied
        merchant = self._sender_merchants.get(wechat_id)
        if merchant is None:
            return denied
        try:
            self._require_current_merchant(merchant)
        except (PermissionError, IntegrationUnavailable):
            return denied
        return {**denied, "approved": True, "merchant_id": merchant, "member_role": "merchant",
                "membership_verified": True, "membership_state": "joined"}

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        if self.other_groups is not None and group_id and group_id != self.group_id:
            return self.other_groups.query_goods(viewer_id, filters, seller_id=seller_id, group_id=group_id)
        if group_id not in ("", self.group_id) or seller_id != "":
            raise PermissionError("sample inventory accepts only its exact group and no seller selection")
        self._require_current_merchant(viewer_id)
        filters = validate_filters(filters)
        current = ScopedInventoryBackend(self._manifest(), scope=self.scope, group_id=self.group_id)
        for product in current._products:
            if product["status"] != "available" or product["quantity"] <= 0:
                continue
            known_filters = {name: value for name, value in filters.items()
                             if ("price" if name.startswith("price_") else name) in product}
            if len(known_filters) != len(filters) and exact_match(product, known_filters):
                raise IntegrationUnavailable("sample inventory does not cover every explicit condition")
        products = [{**product, "source": SOURCE} for product in current._products
                    if product["status"] == "available" and product["quantity"] > 0 and exact_match(product, filters)]
        return {"products": products, "permission_checked": True, "quantity_reliable": True,
                "complete": True, "source": SOURCE, **self._provenance()}

    def summary(self):
        try:
            self._manifest()
            available = True
        except IntegrationUnavailable:
            available = False
        return {"inventory_source": SOURCE, "data_source": "sample", "dataset_id": self.dataset_id,
                "product_count": len(self._products), "inventory_available": available}


class LocalSampleRules(WeComGroupRules):
    def __init__(self, trade, backend, *, max_preview_products=USER_CONFIG["max_preview_products"]):
        if (not isinstance(backend, LocalSampleInventoryBackend) or backend.scope != trade.store.scope
                or type(max_preview_products) is not int or not 1 <= max_preview_products <= 3):
            raise ValueError("local sample rules require one matching backend and one to three preview products")
        self.backend, self.max_preview_products = backend, max_preview_products
        self.started_at = trade.clock()
        super().__init__(trade, (deepcopy(backend.route),), test_inventory=SimpleNamespace(route=deepcopy(backend.route)))
        for name in ("settings_kind", "activation_kind", "decision_kind", "replies_kind"):
            setattr(self, name, getattr(self, name) + "_local_sample")

    @staticmethod
    def _match(specs, filters, quantity):
        if (not isinstance(specs, dict) or type(specs.get("quantity")) is not int
                or specs["quantity"] < 0 or quantity is not None and (type(quantity) is not int or quantity <= 0)):
            return None
        try:
            filters = validate_filters(filters)
        except (ValueError, TypeError):
            return None
        for name in filters:
            field = "price" if name.startswith("price_") else name
            value = specs.get(field)
            if (field == "price" and (type(value) not in (int, float) or not math.isfinite(value) or value < 0)
                    or field != "price" and (not isinstance(value, str) or not value.strip())):
                return None
        if specs.get("status") not in ("available", "sold", "unlisted"):
            return None
        return specs["quantity"] >= (quantity or 1) and exact_match(specs, filters)

    def _lookup(self, row, filters, quantity, *, links=None):
        route = _coordinates(row)
        if links is not None:
            return "unknown", "sample_inventory_has_no_native_links", []
        if quantity is not None and (type(quantity) is not int or quantity <= 0):
            return "unknown", "sample_inventory_quantity_unverified", []
        if route != self.backend.route:
            return "unknown", "sample_inventory_route_unverified", []
        try:
            self._authorize(route)
            filters = validate_filters(filters)
            snapshot = self.backend.query_goods(row["merchant_id"], filters, group_id=route["group_id"])
        except EVIDENCE_ERRORS:
            return "unknown", "sample_inventory_read_failed", []
        if (not isinstance(snapshot, dict) or snapshot.get("source") != SOURCE
                or snapshot.get("data_source") != "sample" or snapshot.get("dataset_id") != self.backend.dataset_id
                or snapshot.get("permission_checked") is not True or snapshot.get("quantity_reliable") is not True
                or not isinstance(snapshot.get("products"), list)):
            return "unknown", "sample_inventory_read_unverified", []
        if any(not isinstance(product, dict) or self._match(product, filters, 1) is None
               for product in snapshot["products"]):
            return "unknown", "sample_inventory_product_unverified", []
        try:
            snapshot = validate_snapshot(snapshot, filters, preferred_group_id=route["group_id"])
        except EVIDENCE_ERRORS:
            return "unknown", "sample_inventory_read_unverified", []
        if snapshot["quantity_reliable"] is not True:
            return "unknown", "sample_inventory_quantity_unverified", []
        uncertain, matches, seen = snapshot.get("complete") is not True, [], set()
        for product in snapshot["products"]:
            if (not isinstance(product, dict) or not valid_id(product.get("id"))
                    or not product["id"].startswith("sample-product-") or product["id"] in seen
                    or product.get("group_id") != route["group_id"] or product.get("source") != SOURCE
                    or product.get("data_source") != "sample" or product.get("dataset_id") != self.backend.dataset_id):
                uncertain = True
                continue
            seen.add(product["id"])
            matched = self._match(product, filters, quantity)
            if matched is None:
                uncertain = True
            elif matched:
                matches.append({"event_id": "sample-inventory:" + stable_id(route, self.backend.dataset_id, product["id"]),
                    "source": SOURCE, "product_id": product["id"], "id": product["id"],
                    "specs": {field: product[field] for field in SPEC_FIELDS if field in product},
                    "data_source": "sample", "dataset_id": self.backend.dataset_id})
        if matches:
            return "matched", "exact_sample_inventory_conditions", matches[:self.max_preview_products]
        return ("unknown", "sample_inventory_coverage_incomplete", []) if uncertain else (
            "empty", "complete_sample_inventory_check", [])

    def _reply(self, row, filters, quantity):
        indexed = self.store.get(self.replies_kind, row["event_id"]) or {}
        original = self.store.event_record(row["event_id"])
        source = original["payload"] if original else None
        if not source or not self._accepted(source):
            return None
        events = []
        for identifier in indexed.get("events", []):
            stored = self.store.event_record(identifier)
            event = stored["payload"] if stored else None
            if (not event or _coordinates(event) != _coordinates(row) or not self._accepted(event)
                    or event["sender_id"] in (row["sender_id"], row["account_id"])
                    or not row["occurred_at"] <= event["occurred_at"] <= self.trade.clock()):
                continue
            events.append(event)
        for event in sorted(events, key=lambda candidate: (candidate["occurred_at"], candidate["event_id"])):
            content = event["content"]
            quote = content.get("wecom_posting")
            if (content.get("media") or not isinstance(quote, dict) or quote.get("quote_status") != "linked"
                    or quote.get("quoted_message_id") != row["message_id"]
                    or quote.get("quoted_event_id", row["event_id"]) != row["event_id"]
                    or quote.get("quoted_sender_id", row["sender_id"]) != row["sender_id"]
                    or any(quote.get("quoted_" + field, row[field]) != row[field] for field in ROUTE_FIELDS)):
                continue
            text = quote.get("reply_text")
            if (not isinstance(text, str) or not 0 < len(text.strip()) <= 4096
                    or not native_reply_text_matches(content.get("text"), text, source["content"].get("text"))):
                continue
            merchant = self._member(event)
            if not merchant or merchant == row["merchant_id"]:
                continue
            return {"event_id": event["event_id"], "message_id": event["message_id"],
                    "target_event_id": row["event_id"], "quoted_message_id": row["message_id"],
                    "source": "local_sample_native_reply_seen", "text": text.strip(),
                    "availability_verified": False, "reason": "native_quote_seen_stock_unverified"}
        return None

    def _test_reply_preview(self, row, state, *, draft=None):
        if state not in ("matched", "empty"):
            return None
        demand, filters, reason = self._current(row)
        if reason:
            return None
        current, _, matches = self._lookup(row, filters, self._remaining(demand))
        if current != state:
            return None
        verified = "本群找到符合条件的样本商品" if state == "matched" else "样本货盘中暂无符合条件的商品"
        def compose(text, source):
            if source not in ("legacy_global", "legacy_group"):
                return text
            lines = ["", "模拟小程序查询", text]
            if source == "legacy_group" and verified not in text:
                lines.append(verified + "。")
            for index, match in enumerate(matches, 1):
                specs = match["specs"]
                details = [label + " " + str(specs[field]) for field, label in (
                    ("model", "型号"), ("memory", "内存"), ("capacity", "容量"), ("condition", "成色")) if field in specs]
                details.extend(("价格 " + format(specs["price"], ".2f").rstrip("0").rstrip(".") + " 元",
                                "库存 " + str(specs["quantity"]) + " 台"))
                lines.append(str(index) + ". " + "｜".join(details))
            return "\n".join(lines)

        preview = self._purchase_reply(row, state, source=SOURCE, notice=PREVIEW_NOTICE, draft=draft,
                                       verified_result=verified, compose=compose)
        if preview is None:
            return None
        return {**preview, "data_source": "sample", "dataset_id": self.backend.dataset_id,
                "product_ids": [match["product_id"] for match in matches]}

    def _snapshot(self):
        snapshot = super()._snapshot()
        for route in snapshot["routes"]:
            route.update(self.backend.summary())
        return snapshot

    def run(self):
        if not self.routes:
            return []
        pending = []
        for candidate in self.store.list(self.decision_kind):
            if (candidate["state"] != "waiting" or candidate.get("occurred_at", 0) <= self.started_at
                    or candidate.get("created_at", 0) <= self.started_at):
                continue
            with self.store.transaction():
                row = self.store.get(self.decision_kind, candidate["event_id"])
                if row["state"] != "waiting":
                    continue
                demand, filters, reason = self._current(row)
                if reason:
                    self._finish(row, "unknown", reason)
                    continue
                due = row["occurred_at"] + self._settings(route_key(row))["purchase_wait_minutes"] * 60
                if due > self.trade.clock():
                    pending.append(due)
                    continue
                facts = {"filters": filters, "quantity": self._remaining(demand),
                         "condition_version": demand["condition_version"], "due_at": due}
                reply = self._reply(row, filters, facts["quantity"])
                if reply:
                    self._finish(row, "skipped", "native_quote_seen_stock_unverified", reply=reply, **facts)
                else:
                    state, reason, matches = self._lookup(row, filters, facts["quantity"])
                    if self.test_inventory and state in ("matched", "empty"):
                        if preview := self._test_reply_preview(row, state):
                            facts["reply_preview"] = preview
                            if self.trade.test_purchase_quotes.configured:
                                facts["test_quote_gate"] = self.trade.test_purchase_quotes.decision_gate(row, due)
                        else:
                            state, reason, matches = "unknown", "purchase_source_unverified", []
                    self._finish(row, state, reason, matches=matches, **facts)
        return pending


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("inventory_file", "expected_sha256", "route_file", "roles_file", "members_file", "sender_id"):
        parser.add_argument("--" + name.replace("_", "-"), default=USER_CONFIG[name])
    parser.add_argument("--filters-json", default=json.dumps(USER_CONFIG["filters"]))
    parser.add_argument("--query", action="store_true", default=USER_CONFIG["query"])
    arguments = parser.parse_args(argv)
    try:
        route = json.loads(Path(arguments.route_file).read_text(encoding="utf-8-sig"))
        roles = json.loads(Path(arguments.roles_file).read_text(encoding="utf-8-sig"))

        def reader(_route):
            return json.loads(Path(arguments.members_file).read_text(encoding="utf-8-sig"))

        backend = LocalSampleInventoryBackend(arguments.inventory_file, arguments.expected_sha256, route, roles, reader)
        summary = backend.summary()
        if arguments.query:
            member = backend.resolve_member(arguments.sender_id, route["group_id"])
            result = backend.query_goods(member["merchant_id"], json.loads(arguments.filters_json), group_id=route["group_id"])
            summary["matching_products"] = len(result["products"])
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, PermissionError, IntegrationUnavailable) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
