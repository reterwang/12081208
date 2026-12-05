"""Read-only sample inventory behind the ordinary trade backend contract."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from threading import Lock

from .business import stable_id
from .contracts import (IntegrationUnavailable, MissingTradeBackend, PRODUCT_CONDITION_FIELDS,
                        exact_match, match_conditions, validate_filters)


MANIFEST_LIMIT = 1024 * 1024
PRODUCT_LIMIT = 200
SAMPLE_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
SCOPE_KEY = re.compile(r"q13-[A-Za-z0-9][A-Za-z0-9_.-]{0,84}")
DESCRIPTION_FIELDS = {"brand", "model", "capacity", "color", "condition"}
REQUIRED_FIELDS = DESCRIPTION_FIELDS | {"id", "stock_id", "seller_id", "price", "quantity", "status", "version"}


def _callback_id(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and all(
        character.isprintable() and not character.isspace() for character in value
    )


def _sample_key(value):
    return isinstance(value, str) and SAMPLE_KEY.fullmatch(value) is not None


def _product(record):
    if not isinstance(record, dict) or not REQUIRED_FIELDS <= record.keys() <= REQUIRED_FIELDS | {"memory"} | PRODUCT_CONDITION_FIELDS:
        raise ValueError("invalid sample inventory product fields")
    if any(not _sample_key(record[field]) for field in ("id", "stock_id", "seller_id")):
        raise ValueError("invalid sample inventory product identity")
    for field in DESCRIPTION_FIELDS | ({"memory"} if "memory" in record else set()):
        text = record[field]
        if not isinstance(text, str) or not 0 < len(text) <= 120 or text != text.strip() or not text.isprintable():
            raise ValueError("invalid sample inventory product description")
    if not isinstance(record["status"], str) or record["status"] not in {"available", "sold", "unlisted"}:
        raise ValueError("invalid sample inventory product status")
    if type(record["price"]) not in {float, int} or not 0 <= record["price"] <= 1_000_000_000:
        raise ValueError("invalid sample inventory price")
    for field, minimum in (("quantity", 0), ("version", 1)):
        if type(record[field]) is not int or not minimum <= record[field] <= 2_147_483_647:
            raise ValueError("invalid sample inventory quantity or version")
    if "original" in record and type(record["original"]) is not bool:
        raise ValueError("invalid sample original evidence")
    if "battery_health" in record and (type(record["battery_health"]) not in {int, float} or
                                       not math.isfinite(record["battery_health"]) or not 0 <= record["battery_health"] <= 100):
        raise ValueError("invalid sample battery evidence")
    if "warranty_days" in record and (type(record["warranty_days"]) is not int or record["warranty_days"] < 0):
        raise ValueError("invalid sample warranty evidence")
    for field in ("location", "purchase_channel"):
        if field in record and (not isinstance(record[field], str) or not record[field].strip()
                                or len(record[field]) > 120 or not record[field].isprintable()):
            raise ValueError("invalid sample location or channel evidence")
    return record


class ScopedInventoryBackend(MissingTradeBackend):
    """Never resolves production identities or grants access to a public buyer."""

    data_source = "sample"

    @classmethod
    def from_file(cls, filename, *, scope, group_id):
        with Path(filename).open("rb") as source:
            raw = source.read(MANIFEST_LIMIT + 1)
        if len(raw) > MANIFEST_LIMIT:
            raise ValueError("sample inventory manifest exceeds size limit")
        return cls(json.loads(raw), scope=scope, group_id=group_id)

    def __init__(self, manifest, *, scope, group_id):
        if not isinstance(scope, str) or not SCOPE_KEY.fullmatch(scope) or not _callback_id(group_id):
            raise ValueError("sample inventory requires a Q13 scope and exact group")
        if (not isinstance(manifest, dict) or set(manifest) != {"schema_version", "dataset_id", "products"}
                or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
                or not _sample_key(manifest["dataset_id"])):
            raise ValueError("invalid sample inventory manifest")
        records = manifest["products"]
        if not isinstance(records, list) or not 1 <= len(records) <= PRODUCT_LIMIT:
            raise ValueError("invalid sample inventory product count")
        self.scope, self.group_id, self.dataset_id = scope, group_id, manifest["dataset_id"]
        identities, products = set(), []
        for record in records:
            record = _product(record)
            if record["id"] in identities:
                raise ValueError("duplicate sample inventory product identity")
            identities.add(record["id"])
            products.append({**record, **self._provenance(), "group_id": self.group_id,
                             "id": self._scoped_id("product", record["id"]),
                             "stock_id": self._scoped_id("stock", record["stock_id"]),
                             "seller_id": self._scoped_id("seller", record["seller_id"])})
        self._products = tuple(products)
        manifest_bytes = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self._manifest_version = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
        self._sellers = frozenset(product["seller_id"] for product in products)
        self._buyers = set()
        self._lock = Lock()

    def _provenance(self):
        return {"data_source": self.data_source, "dataset_id": self.dataset_id}

    def _scoped_id(self, role, identifier):
        return "sample-" + role + "-" + stable_id(self.scope, self.group_id, self.dataset_id, role, identifier)

    def resolve_member(self, wechat_id, group_id):
        if group_id != self.group_id or not _callback_id(wechat_id):
            return {"approved": False, "merchant_id": "", **self._provenance()}
        merchant_id = self._scoped_id("buyer", wechat_id)
        with self._lock:
            self._buyers.add(merchant_id)
        return {"approved": True, "merchant_id": merchant_id, **self._provenance()}

    def _require_buyer(self, buyer_id):
        with self._lock:
            if not isinstance(buyer_id, str) or buyer_id not in self._buyers:
                raise PermissionError("sample inventory requires a member of the authorized WeCom group")

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        self._require_buyer(viewer_id)
        if group_id not in ("", self.group_id):
            raise PermissionError("sample inventory does not include this group")
        if seller_id != "" and (not isinstance(seller_id, str) or seller_id not in self._sellers):
            raise PermissionError("sample inventory does not include this seller")
        filters = validate_filters(filters)
        if any((not seller_id or product["seller_id"] == seller_id) and product["status"] == "available"
               and product["quantity"] > 0 and match_conditions(product, filters) is None for product in self._products):
            raise IntegrationUnavailable("sample inventory is missing a requested condition")
        products = [dict(product) for product in self._products
                    if (not seller_id or product["seller_id"] == seller_id) and exact_match(product, filters)]
        return {"products": products, "permission_checked": True, "quantity_reliable": True,
                "complete": True, **self._provenance(), "query_evidence": {
                    "query": {"viewer_id": viewer_id, "filters": filters, "group_id": group_id, "seller_id": seller_id},
                    "source": {"id": "scoped-inventory", "domain": "sample", "dataset_id": self.dataset_id,
                               "version": self._manifest_version, "observed_at": None},
                    "coverage": {"complete": True, "basis": "full_enumeration"},
                }}
