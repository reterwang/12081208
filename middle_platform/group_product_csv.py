"""Read-only, single-route inventory substitute for a local WeCom test."""

import csv
import io
import math
from pathlib import Path
from urllib.parse import urlsplit

from .contracts import PRODUCT_CONDITION_FIELDS, validate_filters
from .inbound import extract_source_links
from .posting_compliance import valid_id


SOURCE = "group-test-csv"
PREVIEW_NOTICE = "【样本库存｜仅供演练，不代表真实可售库存，不可下单】"
REQUIRED_FIELDS = {"short_link", "merchant_id", "product_id", "model", "quantity", "status"}
SPEC_FIELDS = {"brand", "model", "memory", "capacity", "condition", "color", "location", "purchase_channel"}
STATUSES = {"available": "sellable", "off_shelf": "off_shelf", "out_of_stock": "unavailable",
            "pending_shipment": "unavailable", "shipped": "unavailable"}
MAX_BYTES = 1024 * 1024


class GroupTestInventory:
    def __init__(self, filename, route, clock):
        self.path, self.route, self.clock = Path(filename), dict(route), clock

    def _rows(self):
        if not self.path.is_file():
            raise ValueError("CSV test inventory is unavailable")
        with self.path.open("rb") as file:
            contents = file.read(MAX_BYTES + 1)
        if len(contents) > MAX_BYTES:
            raise ValueError("CSV test inventory exceeds the size limit")
        reader = csv.DictReader(io.StringIO(contents.decode("utf-8-sig"), newline=""), strict=True)
        columns = reader.fieldnames or []
        if (len(columns) != len(set(columns)) or not REQUIRED_FIELDS <= set(columns)
                or set(columns) - REQUIRED_FIELDS - SPEC_FIELDS - PRODUCT_CONDITION_FIELDS - {"price"}):
            raise ValueError("invalid CSV test inventory columns")
        rows, products = {}, set()
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("incomplete CSV test inventory row")
            link, seller, product = (row[field] for field in ("short_link", "merchant_id", "product_id"))
            parsed = urlsplit(link)
            if (not valid_id(seller) or not valid_id(product) or product in products or link in rows
                    or len(link) > 2048 or extract_source_links(link) != [link]
                    or parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None):
                raise ValueError("invalid or ambiguous CSV test product identity")
            status = row["status"]
            count = row["quantity"]
            if (status not in STATUSES or not count.isascii() or not count.isdecimal() or len(count) > 7
                    or int(count) > 1000000 or (int(count) > 0) != (status == "available")):
                raise ValueError("invalid CSV test availability or quantity")
            specs = {name: row[name].strip() for name in SPEC_FIELDS if row.get(name, "").strip()}
            if not specs.get("model") or any(not value.isprintable() for value in specs.values()):
                raise ValueError("invalid CSV test product specifications")
            specs = validate_filters(specs)
            if row.get("battery_health", "").strip():
                battery = float(row["battery_health"])
                if not math.isfinite(battery) or not 0 <= battery <= 100:
                    raise ValueError("invalid CSV battery evidence")
                specs["battery_health"] = battery
            if row.get("original", "").strip():
                original = row["original"].strip().casefold()
                if original not in {"true", "false", "1", "0"}:
                    raise ValueError("invalid CSV original evidence")
                specs["original"] = original in {"true", "1"}
            if row.get("warranty_days", "").strip():
                warranty = row["warranty_days"].strip()
                if not warranty.isascii() or not warranty.isdecimal() or len(warranty) > 7:
                    raise ValueError("invalid CSV warranty evidence")
                specs["warranty_days"] = int(warranty)
            if row.get("price", "").strip():
                price = float(row["price"])
                if not math.isfinite(price) or price < 0:
                    raise ValueError("invalid CSV test product price")
                specs["price"] = price
            rows[link] = {"merchant_id": seller, "availability": STATUSES[status],
                          "specs": {**specs, "product_id": product, "quantity": int(count)}}
            products.add(product)
        return rows

    def snapshot(self, route, posts, claim_gaps):
        if route != self.route:
            raise PermissionError("CSV test inventory belongs to another WeCom route")
        try:
            rows = self._rows()
        except csv.Error as exc:
            raise ValueError("malformed CSV test inventory") from exc
        observed_at = int(self.clock())

        def bound_product(key):
            row = rows.get(key["short_link"])
            return row if row and row["merchant_id"] == key["merchant_id"] else None

        def read(key):
            if any(key.get(field) != value for field, value in route.items()):
                return None
            product = bound_product(key)
            if not product:
                return None
            return {"key": key, "source": SOURCE, "observed_at": observed_at, "product_id": product["specs"]["product_id"],
                    "availability": product["availability"], "original_status": "active", "orders": [],
                    "orders_complete": True, "claims_complete": key["event_id"] not in claim_gaps}

        return {"route": route, "source": SOURCE, "observed_at": observed_at, "complete": True,
                "products": {post["event_id"]: product["specs"] for post in posts if (product := bound_product(post))}}, read
