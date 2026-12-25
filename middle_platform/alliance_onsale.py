"""Local mirror of the alliance mini-program on-sale pool exported from Doris.

The mini-program on-sale inventory is exported from the Doris alliance
catalog into a local SQLite cache. Structured SKU fields are extracted
locally: deterministic parsing first (catalog lookups plus price, capacity,
color and condition tokens), then bounded model extraction for rows the
catalog cannot name. Demand recall matches structured purchase conditions
against this mirror, so no live mini-program or cookie-authenticated API is
required at query time.

Credentials never enter Git or the source snapshot; the runtime passes the
Doris client and the model endpoint from instance-level deployment config.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing, contextmanager
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

from .alliance_sku import load_listing_specs
from .alliance_specs import (SPEC_TYPES, model_identity, normalized_choice,
                             numeric_model_in_title, other_product, phone_series_models, structured_specs, without_gifts)
from .contracts import IntegrationUnavailable, SPEC_FILTER_FIELDS, filter_branches
from .doris_supply import (EXTERNAL_VIEW, INTERNAL_INDEX, OWN_UID_TABLE, STATE_TABLE,
                           clean_listing_text as _clean_text, listing_digest, listing_membership, trade_groups)
from .pricing_text import matched_candidate, storage_pair
from .tablet_specs import ACCESSORIES, TABLET_MARKER, in_tablet_series, tablet_scope, tablet_series


SOURCE = "alliance_onsale"
DATASET_ID = "alliance-onsale-v1"
SCHEMA_VERSION = "4"
DEFAULT_REFRESH_SECONDS = 300
MAX_POOL_ROWS = 20000
MAX_LISTING_CHARS = 8192
SUMMARY_CHARS = 240
MODEL_BATCH_SIZE = 2
SOURCE_EXTERNAL = "external_view"
SOURCE_INTERNAL = "internal_index"
ITEM_EXTRA_COLUMNS = (
    ("source", "TEXT NOT NULL DEFAULT ''"),
    ("seller_group_id", "TEXT NOT NULL DEFAULT ''"),
    ("seller_group_name", "TEXT NOT NULL DEFAULT ''"),
    ("seller_group_binding", "TEXT NOT NULL DEFAULT ''"),
    ("commodity_created_at", "TEXT NOT NULL DEFAULT ''"),
    ("seller_group_state", "INTEGER"),
    ("seller_active_flag", "INTEGER"),
    ("seller_join_type", "INTEGER"),
    ("seller_joined_time", "TEXT NOT NULL DEFAULT ''"),
    ("seller_left_time", "TEXT NOT NULL DEFAULT ''"),
    ("onsale_state", "INTEGER"),
    ("other_product", "INTEGER NOT NULL DEFAULT 0"),
    *((f"spec_{name}", kind) for name, kind in SPEC_TYPES.items()),
)
SPEC_COLUMNS = tuple(f"spec_{name}" for name in SPEC_TYPES)
ITEM_COLUMNS = ("commodity_id", "seller_uid", "price_fen", "title", "raw_text", "extracted",
                "extraction_source", *(column for column, _kind in ITEM_EXTRA_COLUMNS), "refreshed_at")
ITEM_FIELDS = ",".join(ITEM_COLUMNS)
ITEM_VALUES = ",".join("?" for _ in ITEM_COLUMNS)
UPSERT_ITEM = (f"INSERT INTO items ({ITEM_FIELDS}) VALUES ({ITEM_VALUES}) "
               "ON CONFLICT(commodity_id) DO UPDATE SET "
               + ",".join(f"{name}=excluded.{name}" for name in ITEM_COLUMNS[1:]))
LEGACY_STATE = -1
VISIBLE_ITEM = f"onsale_state IN (1, {LEGACY_STATE})"
ACTIVE_SELLER = ("NULLIF(price_fen, 0) > 0 AND NULLIF(seller_group_id, '') = ? "
                 "AND seller_group_state = 1 AND seller_active_flag = 1 AND seller_left_time = '' "
                 "AND NULLIF(seller_group_binding, '') <> '' AND NULLIF(commodity_created_at, '') <> '' "
                 "AND NULLIF(TRIM(seller_uid), '') <> ''")
ACTIVE_ITEM = f"NULLIF(onsale_state, {LEGACY_STATE}) = 1 AND {ACTIVE_SELLER}"

PRICE_RE = re.compile(r"[¥￥]\s*(\d+(?:\.\d+)?)")
CAPACITY_RE = re.compile(r"(?<!\d)(32|64|128|256|512|1024|2048|4096)\s*gb?(?![0-9a-z])", re.I)

COLOR_TOKENS = ("深空黑", "深空灰", "曜石黑", "星光色", "沙漠色", "深蓝色", "宇宙橙", "原色", "黑色", "白色", "银色",
                "金色", "灰色", "蓝色", "紫色", "红色", "绿色", "粉色", "青色", "米色", "橙色")
CONDITION_TOKENS = ("全新未拆", "未拆封", "充新", "99新", "95新", "9成新", "8成新", "靓机",
                    "小花靓", "小靓", "靓", "小花", "大花", "全原", "原机", "换电芯", "换电池")

MODEL_EXTRACT_PROMPT = """你是二手手机和平板在架商品的结构化抽取器。输入给出若干商品条目（title 与 text），只从原文抽取，绝不猜测或补造。
- index 必须与输入条目索引一致；model 保留原文机型写法（如“iPhone 15 Pro 256G”的 model 为“iPhone 15 Pro”），不要改写或补版本；
- capacity 从 128/256/512/1T 等容量词抽取为标准写法（如 256G）；原文没有容量就省略；
- brand 只在原文机型可确定品牌时输出；color 与 condition 只在原文出现对应词时输出；
- 原文没有的字段一律省略，不得填“未知”或编造；每个条目最多输出一条。
输出必须是严格 JSON：{"items":[{"index":0,"brand":"Apple","model":"iPhone 15 Pro","capacity":"256G","color":"黑色","condition":"靓机"}]}"""


def active_items_by_id(connection, identifiers, observed_at, group_id):
    """Read all selected listings within the caller's snapshot, in bounded SQL batches."""
    rows = {}
    for offset in range(0, len(identifiers), 500):
        chunk = identifiers[offset:offset + 500]
        placeholders = ",".join("?" for _ in chunk)
        result = connection.execute(
            f"SELECT * FROM items WHERE refreshed_at=? AND ({ACTIVE_ITEM}) AND commodity_id IN ({placeholders})",
            (observed_at, group_id, *chunk))
        rows.update((row["commodity_id"], row) for row in result)
    return rows


def _normalized(value):
    return re.sub(r"[\s\-_/（）()【】\[\],，。:：+]", "", str(value or "")).casefold()


def _verified_sample(title, description):
    text = _normalized(f"{title} {description}")
    sample = r"(?:样机|展示机)"
    if not re.search(sample, text) or re.search(rf"(?:非|不[是属]?|无|没有|排除|类似|堪比|拒绝).{{0,4}}{sample}|{sample}(?:壳|屏|配件|模式|系统)", text):
        return None
    return 1


def _compact(value):
    return re.sub(r"\s+", "", str(value or "")).casefold()


def _first_token(haystack, tokens):
    normalized = _normalized(haystack)
    for token in sorted(tokens, key=len, reverse=True):
        if _normalized(token) in normalized:
            return token
    return None


def extract_commodity(title, text, catalog=None):
    """Deterministic extraction; the model fills only rows this cannot name."""
    title, text = without_gifts(_clean_text(title)), without_gifts(_clean_text(text))
    haystack = " ".join(filter(None, (title, text)))
    result = {"brand": None, "model": None, "capacity": None, "color": None, "condition": None, "price": None}
    price = PRICE_RE.search(haystack)
    if price:
        result["price"] = float(price.group(1))
    capacity = CAPACITY_RE.search(haystack)
    if capacity:
        result["capacity"] = str(int(capacity.group(1))) + "G"
    if catalog is not None and not TABLET_MARKER.search(haystack):
        try:
            lookup = catalog.lookup(title or text, limit=8)
        except Exception:
            lookup = {}
        if isinstance(lookup, dict) and lookup.get("match_type") in {"exact", "alias"}:
            candidates = [candidate for candidate in lookup.get("candidates", [])
                          if isinstance(candidate, dict) and candidate.get("model")]
            if len(candidates) == 1 and lookup.get("total", 1) == 1 and not lookup.get("truncated"):
                result["model"] = candidates[0]["model"]
                result["brand"] = candidates[0].get("brand") or None
            elif candidates:
                result["ambiguous_model"] = True
    result["color"] = _first_token(title, COLOR_TOKENS) or _first_token(text, COLOR_TOKENS)
    result["condition"] = _first_token(title, CONDITION_TOKENS) or _first_token(text, CONDITION_TOKENS)
    return result


def _model_item_valid(item, rows):
    if not isinstance(item, dict):
        return False
    index = item.get("index")
    if type(index) is not int or not 0 <= index < len(rows):
        return False
    model = item.get("model")
    if not isinstance(model, str) or not model.strip() or len(model) > 60 or not model.isprintable():
        return False
    if _compact(model).isdecimal():
        if not numeric_model_in_title(rows[index]["title"], _compact(model)):
            return False
    elif _compact(model) not in _compact(rows[index]["title"]) and _compact(model) not in _compact(rows[index]["text"]):
        return False
    for field in ("brand", "capacity", "color", "condition"):
        value = item.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 40):
            return False
    return True


def _timestamp(value):
    try:
        stamp = float(value)
    except (TypeError, ValueError):
        return None
    return stamp if math.isfinite(stamp) else None


def catalog_routes(directory, trade_groups):
    """Map trusted chat routes to business IDs; neither a name nor an ID grants access."""
    if not directory.get("available"):
        return []
    names = Counter(entry["name"] for entry in directory["routes"])
    by_name = {group["group_name"]: group for group in trade_groups.values()}
    routes = []
    for entry in directory["routes"]:
        if not entry["active"]:
            continue
        selected = entry.get("catalog_group_id")
        if selected:
            group = trade_groups.get(selected)
        else:
            group = by_name.get(entry["name"]) if names[entry["name"]] == 1 else None
        routes.append({"route": entry["route"], "name": entry["name"], "trade_group": group})
    return routes


class AllianceOnsalePool:
    """Export, extract and query the on-sale pool with bounded external calls."""

    def __init__(self, db_path, client, clock, *, catalog=None, endpoint=None, model="",
                 refresh_seconds=DEFAULT_REFRESH_SECONDS, max_rows=MAX_POOL_ROWS, model_budget=250,
                 pricing=None, sku_enabled=False, pricing_budget=0):
        if type(refresh_seconds) is not int or not 120 <= refresh_seconds <= 86400:
            raise ValueError("alliance pool refresh interval must be between 120 and 86400 seconds")
        if max_rows is not None and (type(max_rows) is not int or not 1000 <= max_rows <= 50000):
            raise ValueError("alliance pool size must be between 1000 and 50000 rows or None")
        if type(model_budget) is not int or not 0 <= model_budget <= 2000:
            raise ValueError("alliance model extraction budget must be between 0 and 2000 rows")
        if type(pricing_budget) is not int or not 0 <= pricing_budget <= 100 or type(sku_enabled) is not bool:
            raise ValueError("invalid alliance specification options")
        self.pricing, self.sku_enabled, self.pricing_budget = pricing, sku_enabled, pricing_budget
        self.db_path = Path(db_path)
        self.client = client
        self.clock = clock
        self.catalog = catalog
        self.endpoint = endpoint
        self.model = model
        self.refresh_seconds = refresh_seconds
        self.max_rows = max_rows
        self.model_budget = model_budget
        self._schema_ready = False

    @contextmanager
    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(str(self.db_path), timeout=30)) as connection:
            connection.row_factory = sqlite3.Row
            connection.create_function("verified_sample", 2, _verified_sample, deterministic=True)
            connection.create_function("in_tablet_series", 2, in_tablet_series, deterministic=True)
            if not self._schema_ready:
                with connection:
                    connection.execute("PRAGMA journal_mode=WAL")
                    connection.execute("BEGIN IMMEDIATE")
                    self._migrate(connection)
                self._schema_ready = True
            with connection:
                yield connection

    @staticmethod
    def _migrate(connection):
        connection.execute(
            "CREATE TABLE IF NOT EXISTS items (commodity_id TEXT PRIMARY KEY, seller_uid TEXT NOT NULL, "
            "price_fen INTEGER NOT NULL, title TEXT NOT NULL, raw_text TEXT NOT NULL, extracted TEXT NOT NULL, "
            "extraction_source TEXT NOT NULL, refreshed_at REAL NOT NULL)")
        existing = {row["name"] for row in connection.execute("PRAGMA table_info(items)").fetchall()}
        for name, declaration in ITEM_EXTRA_COLUMNS:
            if name not in existing:
                connection.execute(f"ALTER TABLE items ADD COLUMN {name} {declaration}")
        if "onsale_state" not in existing:
            connection.execute("UPDATE items SET onsale_state=?", (LEGACY_STATE,))
        connection.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS pricing_cache (commodity_id TEXT PRIMARY KEY, "
                           "seller_uid TEXT NOT NULL, digest TEXT NOT NULL, evidence TEXT NOT NULL, checked REAL NOT NULL)")
        connection.execute(f"CREATE TABLE IF NOT EXISTS conflicts AS SELECT {ITEM_FIELDS} FROM items WHERE 0")
        conflict_columns = {row["name"] for row in connection.execute("PRAGMA table_info(conflicts)")}
        for name, declaration in ITEM_EXTRA_COLUMNS:
            if name not in conflict_columns:
                connection.execute(f"ALTER TABLE conflicts ADD COLUMN {name} {declaration}")
        if any(name not in existing for name, _kind in ITEM_EXTRA_COLUMNS):
            connection.execute("DELETE FROM meta WHERE key='schema_version'")
        if not existing.issuperset(SPEC_COLUMNS) or "other_product" not in existing:
            assignments = ",".join(f"{column}=?" for column in SPEC_COLUMNS)
            for row in connection.execute("SELECT commodity_id,title,raw_text,extracted,extraction_source FROM items"):
                if len(row["title"]) + len(row["raw_text"]) > MAX_LISTING_CHARS:
                    continue
                try:
                    extracted = json.loads(row["extracted"])
                except (TypeError, ValueError):
                    extracted = {}
                specs = structured_specs(row["title"], row["raw_text"], extracted if isinstance(extracted, dict) else {},
                                         verified=row["extraction_source"] == "deterministic")
                connection.execute(f"UPDATE items SET other_product=?, {assignments} WHERE commodity_id=?",
                                   [other_product(row["title"], row["raw_text"]),
                                    *(specs[name] for name in SPEC_TYPES),
                                    row["commodity_id"]])
        connection.execute("CREATE INDEX IF NOT EXISTS items_model ON items "
                           "(spec_brand, spec_model, refreshed_at, spec_capacity, spec_color, price_fen)")
        connection.execute("CREATE INDEX IF NOT EXISTS items_publication_group ON items "
                           "(seller_group_id, refreshed_at, seller_active_flag, seller_group_state, price_fen)")

    def _meta(self):
        try:
            with self._connect() as connection:
                return self._read_meta(connection)
        except (sqlite3.Error, OSError, TypeError, ValueError):
            return None

    def _read_meta(self, connection):
        meta = dict(connection.execute("SELECT key, value FROM meta"))
        observed = _timestamp(meta.get("observed_at"))
        refreshed = _timestamp(meta.get("refreshed_at"))
        failed = bool(meta.get("last_error")) or meta.get("available") == "0"
        current = (meta.get("schema_version") == SCHEMA_VERSION and meta.get("available") == "1"
                   and observed is not None and refreshed == observed
                   and -1 <= self.clock() - observed <= max(2 * self.refresh_seconds, 60))
        available = current and not failed
        return {"observed_at": observed, "refreshed_at": refreshed, "schema_version": meta.get("schema_version"),
                "membership_observed_at": _timestamp(meta.get("membership_observed_at")),
                "complete": available and meta.get("complete") == "1", "available": available,
                "pending_refresh": not current and not failed, "total_rows": int(meta.get("total_rows", 0)),
                "model_extracted": int(meta.get("model_extracted", 0)),
                "last_error": meta.get("last_error", "")}

    def status(self):
        meta = self._meta()
        if meta is None:
            return {"enabled": True, "available": False, "pending_refresh": False, "complete": False, "total_rows": 0,
                    "model_extracted": 0, "observed_at": None, "last_error": "无法读取货盘镜像"}
        return {"enabled": True, **meta}

    def trade_groups(self):
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                if self._read_meta(connection)["schema_version"] != SCHEMA_VERSION:
                    return {}
                row = connection.execute("SELECT value FROM meta WHERE key='trade_groups'").fetchone()
                groups = json.loads(row[0]) if row else {}
                fields = ("group_id", "group_name", "group_binding")
                if not isinstance(groups, dict) or any(
                        not isinstance(group, dict) or group.get("group_id") != identifier
                        or not all(isinstance(group.get(field), str) and group[field].strip() for field in fields)
                        for identifier, group in groups.items()):
                    return {}
                if any(len({group[field] for group in groups.values()}) != len(groups) for field in fields):
                    return {}
                return groups
        except (sqlite3.Error, OSError, ValueError, TypeError):
            return {}

    def list_rows(self, *, limit=1000, offset=0, group_names=(), group_id=None, active_only=False):
        """Read-only paged listing of the mirrored on-sale pool for the operator UI."""
        if type(limit) is not int or not 1 <= limit <= 2000:
            raise ValueError("alliance catalog page size must be between 1 and 2000 rows")
        if type(offset) is not int or offset < 0:
            raise ValueError("alliance catalog offset must be a non-negative integer")
        normalized_groups = [str(name).strip() for name in group_names if str(name).strip()]
        if any(len(name) > 200 or not name.isprintable() for name in normalized_groups):
            raise ValueError("alliance catalog group names are invalid")
        meta = self._meta()
        if meta is None or meta.get("observed_at") is None:
            return {"source": SOURCE, "dataset_id": DATASET_ID, "available": False, "complete": False,
                    "observed_at": None, "refreshed_at": None, "total_rows": 0, "rows": [],
                    "limit": limit, "offset": offset, "truncated": False,
                    "last_error": meta.get("last_error", "尚未完成首次导出") if meta else "尚未完成首次导出"}
        clauses, parameters = ["refreshed_at = ?", VISIBLE_ITEM], [meta["observed_at"]]
        if normalized_groups:
            placeholders = ",".join("?" for _ in normalized_groups)
            clauses.append(f"seller_group_name IN ({placeholders})")
            parameters.extend(normalized_groups)
        if active_only:
            if not group_id:
                raise IntegrationUnavailable("请先核实发布群")
            clauses.append(ACTIVE_SELLER)
            parameters.append(group_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as connection:
            total = int(connection.execute("SELECT COUNT(*) FROM items" + where, parameters).fetchone()[0])
            records = connection.execute(
                "SELECT commodity_id, seller_uid, price_fen, title, raw_text, extracted, extraction_source, "
                "source, seller_group_id, seller_group_name, commodity_created_at, seller_group_state, seller_active_flag, "
                "seller_join_type, seller_joined_time, seller_left_time, refreshed_at FROM items "
                + where + " ORDER BY price_fen ASC, commodity_id ASC LIMIT ? OFFSET ?",
                parameters + [limit, offset]).fetchall()
        rows = []
        for record in records:
            try:
                extracted = json.loads(record["extracted"])
            except (TypeError, ValueError, json.JSONDecodeError):
                extracted = {}
            if not isinstance(extracted, dict):
                extracted = {}
            rows.append({"id": record["commodity_id"], "seller_uid": record["seller_uid"],
                         "price_fen": record["price_fen"], "price": record["price_fen"] / 100.0,
                         "title": _clean_text(record["title"], SUMMARY_CHARS),
                         "raw_text": _clean_text(record["raw_text"], SUMMARY_CHARS), "extracted": extracted,
                         "extraction_source": record["extraction_source"], "source": record["source"],
                         "refreshed_at": record["refreshed_at"],
                         "commodity_created_at": record["commodity_created_at"],
                         "seller_group_id": record["seller_group_id"],
                         "seller_group_name": record["seller_group_name"],
                         "seller_group_state": record["seller_group_state"],
                         "seller_active_flag": record["seller_active_flag"],
                         "seller_join_type": record["seller_join_type"],
                         "seller_joined_time": record["seller_joined_time"],
                         "seller_left_time": record["seller_left_time"]})
        return {"source": SOURCE, "dataset_id": DATASET_ID, "available": meta["available"],
                "complete": meta["complete"], "observed_at": meta["observed_at"],
                "refreshed_at": meta["refreshed_at"], "total_rows": total, "rows": rows,
                "limit": limit, "offset": offset, "truncated": offset + limit < total,
                "last_error": meta["last_error"]}

    def _fetch(self):
        suffix, parameters = ("", ()) if self.max_rows is None else (" LIMIT %s", (self.max_rows + 1,))
        external = self.client.query(
            f"SELECT e.commodity_id, e.seller_uid, e.commodity_title, e.commodity_text, e.commodity_price, e.create_time, "
            f"CASE WHEN e.state=1 THEN e.commodity_state END AS commodity_state, other.commodity_id AS duplicate_id "
            f"FROM {EXTERNAL_VIEW} e LEFT JOIN (SELECT c.commodity_id FROM {INTERNAL_INDEX} c "
            f"JOIN {OWN_UID_TABLE} owner ON owner.uid=c.seller_uid WHERE c.terminal_source=2) other "
            f"ON other.commodity_id=e.commodity_id WHERE (e.commodity_state=1 OR e.commodity_state IS NULL) "
            f"AND (e.state=1 OR e.state IS NULL) ORDER BY commodity_state DESC, e.commodity_id{suffix}", parameters)
        internal = self.client.query(
            f"SELECT c.commodity_id AS commodity_id, c.seller_uid AS seller_uid, "
            f"c.commodity_title AS commodity_title, c.commodity_text AS commodity_text, c.create_time, "
            f"c.commodity_price AS commodity_price, CASE WHEN c.state=1 THEN s.commodity_state END AS commodity_state, "
            f"other.commodity_id AS duplicate_id "
            f"FROM {INTERNAL_INDEX} c JOIN {OWN_UID_TABLE} owner ON owner.uid=c.seller_uid "
            f"LEFT JOIN {STATE_TABLE} s ON s.commodity_id=c.commodity_id AND s.is_latest_by_commodity=1 "
            f"LEFT JOIN {EXTERNAL_VIEW} other ON other.commodity_id=c.commodity_id "
            f"WHERE c.terminal_source=2 AND (s.commodity_state=1 OR s.commodity_state IS NULL) "
            f"AND (c.state=1 OR c.state IS NULL) ORDER BY commodity_state DESC, c.commodity_id{suffix}", parameters)
        complete = self.max_rows is None or (len(external) <= self.max_rows and len(internal) <= self.max_rows)
        rows = []
        seen = set()
        duplicates = set()
        for batch, source in ((external, SOURCE_EXTERNAL), (internal, SOURCE_INTERNAL)):
            for row in batch if self.max_rows is None else batch[:self.max_rows]:
                identifier = str(row.get("commodity_id") or "")
                if identifier in seen or row.get("duplicate_id") is not None:
                    duplicates.add(identifier)
                seen.add(identifier)
                try:
                    price = int(row["commodity_price"])
                except (KeyError, TypeError, ValueError, OverflowError):
                    complete = False
                    continue
                title = _clean_text(row.get("commodity_title"))
                text = _clean_text(row.get("commodity_text"))
                if not identifier or not 0 <= price < 2**63 or len(title) + len(text) > MAX_LISTING_CHARS:
                    complete = False
                    continue
                state = row.get("commodity_state")
                if state is not None and str(state) != "1":
                    continue
                rows.append({"id": identifier, "seller_uid": str(row.get("seller_uid") or ""),
                             "price_fen": price, "title": title, "text": text, "state": state, "source": source,
                             "create_time": str(row.get("create_time") or "")})
        for row in rows:
            if row["id"] in duplicates:
                row.update(state=None, conflict=True)
        return rows, complete

    def _extract_with_model(self, backlog):
        extracted = {}
        calls = 0
        if not (self.endpoint and self.model and backlog):
            return extracted, calls
        for offset in range(0, len(backlog), MODEL_BATCH_SIZE):
            chunk = backlog[offset:offset + MODEL_BATCH_SIZE]
            calls += 1
            payload = {"items": [{"index": index, "title": _clean_text(row["title"], SUMMARY_CHARS),
                                  "text": _clean_text(row["text"], SUMMARY_CHARS)}
                                 for index, row in enumerate(chunk)]}
            try:
                result = self.endpoint.request("POST", "/chat/completions", {
                    "model": self.model,
                    "messages": [{"role": "system", "content": MODEL_EXTRACT_PROMPT},
                                 {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                    "stream": False, "max_tokens": 2048,
                })
                content = (result.get("choices") or [{}])[0].get("message", {}).get("content")
                if not isinstance(content, str):
                    continue
                match = re.search(r"\{.*\}", content, re.DOTALL)
                parsed = json.loads(match.group(0)) if match else None
                if not isinstance(parsed, dict) or not isinstance(parsed.get("items"), list):
                    continue
                for item in parsed["items"]:
                    if not _model_item_valid(item, payload["items"]):
                        continue
                    source = chunk[item["index"]]
                    extracted[source["id"]] = {"brand": item.get("brand"), "model": item["model"],
                                               "capacity": item.get("capacity"), "color": item.get("color"),
                                               "condition": item.get("condition"), "price": source.get("price")}
            except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                continue
        return extracted, calls

    def _listing_evidence(self, rows, membership):
        if not self.sku_enabled and not (self.pricing and self.pricing_budget):
            return {}
        eligible = []
        for row in rows:
            member = membership.get(row["id"]) or {}
            if (row["state"] == 1 and row["price_fen"] > 0 and not row.get("conflict")
                    and member.get("group_id") and member.get("group_state") == 1
                    and member.get("active_flag") == 1 and not member.get("left_time")):
                eligible.append(row)
        fields = load_listing_specs(self.client, eligible) if self.sku_enabled else {}
        for item in fields.values():
            item.update(storage_pair(item.pop("capacity", None)))
        if not self.pricing or not self.pricing_budget:
            return fields
        now = float(self.clock())
        with self._connect() as connection:
            cache = {item["commodity_id"]: item for item in connection.execute("SELECT * FROM pricing_cache")}
        writes = []
        deadline = time.monotonic() + 15
        remaining = self.pricing_budget
        for row in eligible:
            identifier = row["id"]
            existing = fields.get(identifier, {})
            if existing.get("category") == "other" or all(existing.get(key) for key in ("brand", "model", "capacity")):
                continue
            title = without_gifts(row["title"] or row["text"]).strip()
            if not title or ACCESSORIES.search(title) or re.search(r"watch|airpods|手机套", title, re.I):
                continue
            digest = listing_digest(row["title"], row["text"])
            cached = cache.get(identifier)
            if cached and cached["digest"] == digest and cached["seller_uid"] == row["seller_uid"]:
                try:
                    candidate = json.loads(cached["evidence"])
                except (TypeError, ValueError):
                    candidate = None
            elif remaining and time.monotonic() < deadline:
                remaining -= 1
                candidates = self.pricing.parse(title)
                if not candidates and row["text"]:
                    candidates = self.pricing.parse(_clean_text(row["text"], SUMMARY_CHARS))
                if candidates is None:
                    remaining = 0
                    continue
                _, candidate = matched_candidate(title, candidates, tablet=tablet_scope(title))
                writes.append((identifier, row["seller_uid"], digest, json.dumps(candidate, ensure_ascii=False), now))
            else:
                continue
            if not candidate or any(existing[key] != candidate[key] for key in existing.keys() & candidate.keys()):
                continue
            fields[identifier] = {**candidate, **existing}
        with self._connect() as connection:
            connection.executemany("INSERT OR REPLACE INTO pricing_cache VALUES (?,?,?,?,?)", writes)
            connection.execute("DELETE FROM pricing_cache WHERE checked < ?", (now - 30 * 86400,))
        return fields

    def refresh(self):
        """Re-export Doris rows into the local cache; degrade rather than erase."""
        try:
            rows, complete = self._fetch()
            membership_observed_at = float(self.clock())
            groups = trade_groups(self.client)
            membership = listing_membership(self.client, rows, groups)
            listing_specs = self._listing_evidence(rows, membership)
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError) as error:
            with self._connect() as connection:
                connection.execute("INSERT INTO meta(key, value) VALUES('available', '0') "
                                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
                connection.execute("INSERT INTO meta(key, value) VALUES('complete', '0') "
                                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
                connection.execute("INSERT INTO meta(key, value) VALUES('last_error', ?) "
                                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                   (_clean_text(str(error), 200) or "货盘导出失败",))
                connection.commit()
            return self.status()
        extracted_rows = []
        stored = {}
        with self._connect() as connection:
            for stored_row in connection.execute(
                    "SELECT commodity_id, seller_uid, title, raw_text, extracted, extraction_source FROM items"):
                stored[stored_row["commodity_id"]] = dict(stored_row)
        backlog = []
        for row in rows:
            previous_row = stored.get(row["id"])
            standard = listing_specs.get(row["id"], {})
            if (previous_row and previous_row["seller_uid"] == row["seller_uid"] and previous_row["title"] == row["title"]
                    and previous_row["raw_text"] == row["text"]
                    and previous_row["extraction_source"] == "model"):
                try:
                    previous_record = json.loads(previous_row["extracted"])
                except (TypeError, ValueError, json.JSONDecodeError):
                    previous_record = {}
                if (isinstance(previous_record, dict) and previous_record.get("model")
                        and previous_record.get("standard", {}) == standard):
                    extracted_rows.append((row, previous_record, "model"))
                    continue
            record = extract_commodity(row["title"], row["text"], self.catalog)
            source = "deterministic"
            tablet = tablet_scope(row["title"] or row["text"])
            if tablet == {}:
                record["standard"] = {**record.get("standard", {}), "category": "other"}
                source = "upstream"
            if tablet and not record["model"]:
                record.update({key: tablet[key] for key in ("brand", "model") if key in tablet})
            if not record["model"]:
                if row["state"] is not None:
                    backlog.append(row)
                source = "deterministic_partial"
            extracted_rows.append((row, record, source))
        model_extracted, calls = {}, 0
        if backlog:
            model_extracted, calls = self._extract_with_model(backlog[:self.model_budget])
        if calls:
            final_rows = []
            for row, record, source in extracted_rows:
                if row["id"] in model_extracted:
                    fields = {key: value for key, value in model_extracted[row["id"]].items() if value is not None}
                    final_rows.append((row, {**record, **fields}, "model"))
                else:
                    final_rows.append((row, record, source))
            extracted_rows = final_rows
        prepared, conflicts = [], []
        for row, record, source in extracted_rows:
            member = membership.get(row["id"]) or {}
            category = other_product(row["title"], row["text"])
            specs = structured_specs(row["title"], row["text"], record, verified=source in ("deterministic", "upstream", "internal_api"))
            destination = conflicts if row.get("conflict") else prepared
            destination.append((row["id"], row["seller_uid"], row["price_fen"], row["title"], row["text"],
                             json.dumps(record, ensure_ascii=False), source, row["source"],
                             member.get("group_id", ""), member.get("group_name", ""),
                             member.get("group_binding", ""), row["create_time"],
                             member.get("group_state"), member.get("active_flag"),
                             member.get("join_type"), str(member.get("joined_time") or ""), str(member.get("left_time") or ""),
                             row["state"], category,
                             *(specs[name] for name in SPEC_TYPES)))
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = self._read_meta(connection)["observed_at"]
            now = float(self.clock())
            if previous is not None and now <= previous <= now + 1:
                now = math.nextafter(previous, math.inf)
            connection.executemany(UPSERT_ITEM, ((*values, now) for values in prepared))
            connection.execute("DELETE FROM conflicts")
            connection.executemany(f"INSERT INTO conflicts ({ITEM_FIELDS}) VALUES ({ITEM_VALUES})",
                                   ((*values, now) for values in conflicts))
            if complete:
                connection.execute("DELETE FROM items WHERE refreshed_at <> ?", (now,))
            count = sum(1 for row, _, source in extracted_rows if source == "model" and row["state"] is not None)
            visible = sum(row["state"] is not None for row in rows)
            for key, value in (("schema_version", SCHEMA_VERSION), ("observed_at", str(now)),
                               ("trade_groups", json.dumps({key: group for key, group in groups.items() if group})),
                               ("membership_observed_at", str(membership_observed_at)),
                               ("complete", "1" if complete else "0"),
                               ("available", "1"), ("total_rows", str(visible)),
                               ("model_extracted", str(count)), ("refreshed_at", str(now)),
                               ("last_error", "")):
                connection.execute("INSERT INTO meta(key, value) VALUES(?,?) "
                                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            connection.commit()
        return self.status()

    def _predicates(self, filters, browse=None):
        try:
            branches = filter_branches(filters)
        except (ValueError, TypeError):
            raise IntegrationUnavailable("alliance recall requires valid structured purchase conditions")
        identities = set()
        predicates = []
        for branch in branches:
            identity = None
            category = branch.get("category", "phone")
            if "model" in branch and category == "phone":
                identity = model_identity(branch.get("brand", ""), branch["model"])
                if not identity or identity in identities:
                    raise IntegrationUnavailable("alliance recall requires distinct unambiguous models and brands")
                identities.add(identity)
            predicates.append(self._branch_predicate(branch, identity, category, browse))
        return predicates

    def _branch_predicate(self, branch, identity, category, browse=None):
        """SQLite's NULL result means at least one requirement lacks evidence and none contradict it."""
        filters = dict(branch)
        clauses, parameters, matched = [], [], {}
        target = filters.pop("price_prefer", None)
        filters.pop("category", None)
        model_id = filters.pop("model_id", None)
        family = tablet_series(filters.get("brand"), filters.get("model")) if category == "tablet" else None
        if (browse or {}).get("tablet_series"):
            family = browse["tablet_series"]
            if category != "tablet" or not filters.get("brand") or filters.get("model") != family or model_id:
                raise IntegrationUnavailable("unverified tablet series")
        if family and not model_id:
            clauses.append("in_tablet_series(spec_model, ?)")
            parameters.append(filters.pop("model"))
            matched["series"] = True
        elif identity:
            clauses.append("spec_brand = ? AND spec_model = ?")
            parameters.extend(identity)
            matched["model"] = True
            filters.pop("model")
            if filters.pop("brand", None):
                matched["brand"] = True
        elif category == "phone" and "brand" in filters:
            clauses.append("length(trim(spec_model)) > 0")
        if browse:
            if browse.get("phone_series"):
                models = phone_series_models(self.catalog, branch.get("brand"), browse["phone_series"])
                if category != "phone" or identity or not models:
                    raise IntegrationUnavailable("unverified phone series")
                clauses.append(f"spec_model IN ({','.join('?' for _ in models)})")
                parameters.extend(models)
                matched["series"] = True
            series = browse.get("series")
            if series:
                patterns = {"foldable": ("matex%", "purax%", "pocket%", "novaflip%"),
                            "mate": ("mate%",), "pura": ("pura%",), "nova": ("nova%",)}
                if series not in patterns or branch.get("brand") != "华为" or category != "phone":
                    raise IntegrationUnavailable("unsupported phone series")
                clauses.append("(" + " OR ".join("replace(lower(spec_model),' ','') LIKE ?" for _ in patterns[series]) + ")")
                parameters.extend(patterns[series])
            if browse.get("sample"):
                clauses.append("verified_sample(title, raw_text)")
        choices = dict(filters.pop("options", {}))
        for key, value in filters.items():
            if key not in SPEC_FILTER_FIELDS:
                choices[key] = [value]
                continue
            field = SPEC_FILTER_FIELDS[key]
            minimum = key.endswith("_min")
            if field == "price":
                rounding = ROUND_CEILING if minimum else ROUND_FLOOR
                value = int((Decimal(str(value)) * 100).to_integral_value(rounding=rounding))
                column = "price_fen"
            else:
                column = "spec_" + field
            clauses.append(f"{column} {'>=' if minimum else '<='} ?")
            parameters.append(value)
            matched["battery" if field == "battery_health" else field] = True
        condition = choices.pop("condition", [])
        for field, values in choices.items():
            if field not in SPEC_TYPES:
                raise IntegrationUnavailable("unsupported alliance purchase field")
            clauses.append(f"spec_{field} IN ({','.join('?' for _ in values)})")
            parameters.extend(normalized_choice(field, value) for value in values)
            matched[field] = True
        if model_id:
            clauses.append("(spec_model_id IS NULL OR spec_model_id = ?)")
            parameters.append(model_id)
        if not clauses and category != "tablet":
            raise IntegrationUnavailable("alliance recall needs structured purchase conditions")
        clauses.append("spec_category = ?")
        parameters.append(category)
        return " AND ".join(clauses), parameters, condition, matched, target

    def _snapshot(self, connection, *, active_only=True):
        connection.execute("BEGIN")
        meta = self._read_meta(connection)
        if meta["observed_at"] is None or (active_only and meta["pending_refresh"]):
            raise IntegrationUnavailable("alliance on-sale pool has not been refreshed")
        if not meta["available"] and not meta["pending_refresh"]:
            raise IntegrationUnavailable("alliance on-sale pool export is stale after a failed refresh")
        return meta

    @staticmethod
    def _candidate(row, matched):
        specs = {name: row["spec_" + name] for name in SPEC_TYPES if row["spec_" + name] is not None}
        if "original" in specs:
            specs["original"] = bool(specs["original"])
        specs["price"] = row["price_fen"] / 100.0
        fields = dict(matched)
        if row["preferred"]:
            fields["condition"] = True
        return {"id": row["commodity_id"], "price": specs["price"], "title": _clean_text(row["title"], SUMMARY_CHARS),
                "commodity_created_at": row["commodity_created_at"],
                "listing_digest": listing_digest(row["title"], row["raw_text"]),
                "source": row["source"], "specs": specs, "matched_fields": fields,
                **{name: row[name] for name in row.keys() if name.startswith("seller_")}}

    def matches(self, filters, *, limit=20, active_only=False, group_id=None, browse=None):
        """Take up to limit listings per distinct model from the same published snapshot."""
        if type(active_only) is not bool or type(limit) is not int or limit <= 0:
            raise ValueError("invalid alliance recall query options")
        predicates = self._predicates(filters, browse)
        if active_only and not group_id:
            raise IntegrationUnavailable("无法核实求购所在贸易群")
        eligibility = ACTIVE_ITEM if active_only else VISIBLE_ITEM
        scope = "refreshed_at = ?"
        records = {}
        missing = set()
        missing_fields = []
        model_complete = []
        try:
            with self._connect() as connection:
                meta = self._snapshot(connection, active_only=active_only)
                base = [meta["observed_at"]]
                if active_only:
                    base.append(group_id)
                for index, (predicate, values, conditions, matched, target) in enumerate(predicates):
                    preference = "0"
                    if conditions:
                        choices = ",".join("?" for _ in conditions)
                        preference = f"CASE WHEN spec_condition IN ({choices}) THEN 1 ELSE 0 END"
                    distance = "ABS(price_fen - ?)" if target is not None else "0"
                    targets = [int(Decimal(str(target)) * 100)] if target is not None else []
                    where = f"WHERE {scope} AND ({eligibility} AND ({predicate}))"
                    parameters = [*base, *values]
                    diversity = ""
                    by_model = not filters.get("model") or matched.get("series")
                    if len(predicates) == 1 and (by_model or not filters.get("capacity")):
                        partition = "spec_model" if by_model else "spec_capacity"
                        diversity = (f"row_number() OVER (PARTITION BY {partition} ORDER BY price_fen,commodity_id), "
                                     if not target else "")
                    rows = connection.execute(
                        f"SELECT *, {preference} AS preferred, {distance} AS price_distance FROM items {where} "
                        f"ORDER BY price_distance, preferred DESC, {diversity}price_fen, commodity_id LIMIT ?",
                        [*conditions, *targets, *parameters, limit])
                    for row in rows:
                        records[row["commodity_id"]] = (row, matched, index)
                    unknown = {row[0] for table in ("items", "conflicts") for row in connection.execute(
                        f"SELECT commodity_id FROM {table} {where} IS NULL", parameters)}
                    if unknown and not records and len(predicates) == 1:
                        spec_keys = {"battery": "battery_health", "series": "model"}
                        fields = sorted({spec_keys.get(field, field) for field in matched} & SPEC_TYPES.keys())
                        if fields:
                            columns = ", ".join(f"MAX(spec_{field} IS NULL)" for field in fields)
                            absent = connection.execute(
                                f"SELECT {columns} FROM items WHERE {scope} AND ({eligibility}) AND ({predicate}) IS NULL",
                                parameters).fetchone()
                            missing_fields = [field for field, unknown_field in zip(fields, absent) if unknown_field]
                    model_complete.append(meta["complete"] and not unknown)
                    missing.update(unknown)
        except (sqlite3.Error, ValueError, OverflowError) as error:
            raise IntegrationUnavailable("alliance on-sale mirror is unavailable") from error
        stats = {"missing_evidence": len(missing)}
        if missing_fields:
            stats["missing_fields"] = missing_fields
        ordered = records.values()
        if len(predicates) > 1:
            stats["model_complete"] = model_complete
            ordered = sorted(ordered, key=lambda entry: (entry[0]["price_distance"], -entry[0]["preferred"], entry[0]["price_fen"],
                                                        entry[0]["commodity_id"]))
        candidates = []
        for row, matched, index in ordered:
            item = self._candidate(row, matched)
            if len(predicates) > 1:
                item["model_index"] = index
            candidates.append(item)
        result = {"source": SOURCE, "dataset_id": DATASET_ID, "available": meta["available"],
                  "complete": meta["complete"] and not missing, "observed_at": meta["observed_at"],
                  "total_rows": meta["total_rows"], "stats": stats, "candidates": candidates}
        if active_only:
            result["listing_texts"] = {identifier: (row["title"], row["raw_text"])
                                       for identifier, (row, _, _) in records.items()}
        return result

    def revalidate(self, filters, item_ids, *, observed_at, group_id, model_indices=None, browse=None):
        """Verify selected items against the same mirror generation and their assigned models."""
        if (not group_id or not isinstance(item_ids, (list, tuple)) or not item_ids
                or not all(isinstance(value, str) and value for value in item_ids)
                or len(set(item_ids)) != len(item_ids) or type(observed_at) not in (int, float)):
            return False
        predicates = self._predicates(filters, browse)
        if model_indices is not None and (
                not isinstance(model_indices, (list, tuple)) or len(model_indices) != len(item_ids)
                or any(type(index) is not int or not 0 <= index < len(predicates) for index in model_indices)):
            return False
        try:
            with self._connect() as connection:
                if self._snapshot(connection)["observed_at"] != observed_at:
                    return False
                verified = set()
                for index, (predicate, values, _conditions, _matched, _target) in enumerate(predicates):
                    identifiers = item_ids if model_indices is None else [
                        item for item, model_index in zip(item_ids, model_indices) if model_index == index]
                    if not identifiers:
                        continue
                    placeholders = ",".join("?" for _ in identifiers)
                    rows = connection.execute(
                        f"SELECT commodity_id FROM items WHERE commodity_id IN ({placeholders}) "
                        f"AND refreshed_at = ? AND {ACTIVE_ITEM} AND ({predicate})",
                        [*identifiers, observed_at, group_id, *values])
                    verified.update(row[0] for row in rows)
                return len(verified) == len(item_ids)
        except (sqlite3.Error, ValueError, OverflowError) as error:
            raise IntegrationUnavailable("alliance on-sale mirror is unavailable") from error
