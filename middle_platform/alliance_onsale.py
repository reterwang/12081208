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
from pathlib import Path

from .contracts import IntegrationUnavailable, filter_branches, validate_filters
from .doris_supply import EXTERNAL_VIEW, GROUP_TABLE, INTERNAL_INDEX, MEMBER_TABLE, STATE_TABLE


SOURCE = "alliance_onsale"
DATASET_ID = "alliance-onsale-v1"
DEFAULT_REFRESH_SECONDS = 300
MAX_POOL_ROWS = 20000
MODEL_BATCH_SIZE = 2
SOURCE_EXTERNAL = "external_view"
SOURCE_INTERNAL = "internal_index"
ITEM_EXTRA_COLUMNS = (
    ("source", "TEXT NOT NULL DEFAULT ''"),
    ("seller_group_id", "TEXT NOT NULL DEFAULT ''"),
    ("seller_group_name", "TEXT NOT NULL DEFAULT ''"),
    ("seller_group_state", "INTEGER"),
    ("seller_active_flag", "INTEGER"),
    ("seller_join_type", "INTEGER"),
    ("seller_joined_time", "TEXT NOT NULL DEFAULT ''"),
    ("seller_left_time", "TEXT NOT NULL DEFAULT ''"),
)
BATTERY_PATTERN = re.compile(r"(?:电池|电)\s*(\d{1,3})")

PRICE_RE = re.compile(r"[¥￥]\s*(\d+(?:\.\d+)?)")
CAPACITY_RE = re.compile(r"\b(\d+)\s*[gG](?![0-9a-zA-Z])")

COLOR_TOKENS = ("深空黑", "深空灰", "曜石黑", "星光色", "钛金属", "原色", "黑色", "白色", "银色",
                "金色", "灰色", "蓝色", "紫色", "红色", "绿色", "粉色", "青色", "米色", "橙色")
CONDITION_TOKENS = ("全新未拆", "未拆封", "充新", "99新", "95新", "9成新", "8成新", "靓机",
                    "小花靓", "小靓", "靓", "小花", "大花", "全原", "原机", "换电芯", "换电池")

MODEL_EXTRACT_PROMPT = """你是二手手机在架商品的结构化抽取器。输入给出若干商品条目（title 与 text），只从原文抽取，绝不猜测或补造。
- index 必须与输入条目索引一致；model 保留原文机型写法（如“iPhone 15 Pro 256G”的 model 为“iPhone 15 Pro”），不要改写或补版本；
- capacity 从 128/256/512/1T 等容量词抽取为标准写法（如 256G）；原文没有容量就省略；
- brand 只在原文机型可确定品牌时输出；color 与 condition 只在原文出现对应词时输出；
- 原文没有的字段一律省略，不得填“未知”或编造；每个条目最多输出一条。
输出必须是严格 JSON：{"items":[{"index":0,"brand":"Apple","model":"iPhone 15 Pro","capacity":"256G","color":"黑色","condition":"靓机"}]}"""


def _normalized(value):
    return re.sub(r"[\s\-_/（）()【】\[\],，。:：+]", "", str(value or "")).casefold()


def _compact(value):
    return re.sub(r"\s+", "", str(value or "")).casefold()


def _model_token_present(model_key, text):
    """Exact model presence with a trailing ASCII letter boundary.

    ``iPhone 18 Pro`` must not match ``iPhone 18 Pro Max`` or ``iPhone 18
    ProMax``. Digits and non-ASCII characters may follow the token so that
    glued capacity suffixes (``iPhone 18 Pro 256G``) and Chinese descriptors
    (``iPhone 18 Pro 原色``) still count as the same model.
    """
    start = text.find(model_key)
    while start != -1:
        end = start + len(model_key)
        if end >= len(text) or not (text[end].isascii() and text[end].isalpha()):
            return True
        start = text.find(model_key, start + 1)
    return False


def _model_keys(value):
    """Compact model tokens including a brand-prefix-stripped fallback.

    Seller titles often drop the brand prefix (``苹果 15 ProMax`` for
    ``iPhone 15 Pro Max``), so the bare suffix is tried as well. The
    trailing-letter boundary in :func:`_model_token_present` still keeps
    ``Pro`` apart from ``Pro Max``.
    """
    key = _compact(value)
    keys = {key}
    stripped = key
    while stripped.startswith(("apple", "iphone")):
        stripped = stripped[5:] if stripped.startswith("apple") else stripped[6:]
    if stripped != key:
        keys.add(stripped)
    return keys


def _clean_text(value, limit=240):
    text = str(value or "")
    return text if len(text) <= limit else text[:limit]


def _first_token(haystack, tokens):
    normalized = _normalized(haystack)
    for token in sorted(tokens, key=len, reverse=True):
        if _normalized(token) in normalized:
            return token
    return None


def extract_commodity(title, text, catalog=None):
    """Deterministic extraction; the model fills only rows this cannot name."""
    haystack = " ".join(filter(None, (_clean_text(title), _clean_text(text))))
    result = {"brand": None, "model": None, "capacity": None, "color": None, "condition": None, "price": None}
    price = PRICE_RE.search(haystack)
    if price:
        result["price"] = float(price.group(1))
    capacity = CAPACITY_RE.search(haystack)
    if capacity:
        result["capacity"] = str(int(capacity.group(1))) + "G"
    if catalog is not None:
        try:
            lookup = catalog.lookup(_clean_text(title) or _clean_text(text), limit=8)
        except Exception:
            lookup = {}
        if isinstance(lookup, dict) and lookup.get("match_type") in {"exact", "alias"}:
            candidates = [candidate for candidate in lookup.get("candidates", [])
                          if isinstance(candidate, dict) and candidate.get("model")]
            if candidates:
                result["model"] = candidates[0]["model"]
                result["brand"] = candidates[0].get("brand") or None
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
    source = " ".join(filter(None, (rows[index]["title"], rows[index]["text"])))
    if _compact(model) not in _compact(source):
        return False
    for field in ("brand", "capacity", "color", "condition"):
        value = item.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 40):
            return False
    return True


class AllianceOnsalePool:
    """Export, extract and query the on-sale pool with bounded external calls."""

    def __init__(self, db_path, client, clock, *, catalog=None, endpoint=None, model="",
                 refresh_seconds=DEFAULT_REFRESH_SECONDS, max_rows=MAX_POOL_ROWS, model_budget=250):
        if type(refresh_seconds) is not int or not 120 <= refresh_seconds <= 86400:
            raise ValueError("alliance pool refresh interval must be between 120 and 86400 seconds")
        if type(max_rows) is not int or not 1000 <= max_rows <= 50000:
            raise ValueError("alliance pool size must be between 1000 and 50000 rows")
        if type(model_budget) is not int or not 0 <= model_budget <= 2000:
            raise ValueError("alliance model extraction budget must be between 0 and 2000 rows")
        self.db_path = Path(db_path)
        self.client = client
        self.clock = clock
        self.catalog = catalog
        self.endpoint = endpoint
        self.model = model
        self.refresh_seconds = refresh_seconds
        self.max_rows = max_rows
        self.model_budget = model_budget

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.db_path), timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS items (commodity_id TEXT PRIMARY KEY, seller_uid TEXT NOT NULL, "
            "price_fen INTEGER NOT NULL, title TEXT NOT NULL, raw_text TEXT NOT NULL, extracted TEXT NOT NULL, "
            "extraction_source TEXT NOT NULL, refreshed_at REAL NOT NULL)")
        existing = {row["name"] for row in connection.execute("PRAGMA table_info(items)").fetchall()}
        for name, declaration in ITEM_EXTRA_COLUMNS:
            if name not in existing:
                connection.execute(f"ALTER TABLE items ADD COLUMN {name} {declaration}")
        connection.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        return connection

    def _meta(self):
        try:
            with self._connect() as connection:
                rows = connection.execute("SELECT key, value FROM meta").fetchall()
        except sqlite3.Error:
            return None
        meta = {row["key"]: row["value"] for row in rows}
        observed = meta.get("observed_at")
        return {"observed_at": float(observed) if observed is not None else None,
                "complete": meta.get("complete") == "1",
                "available": meta.get("available", "1") == "1", "total_rows": int(meta.get("total_rows", 0)),
                "model_extracted": int(meta.get("model_extracted", 0)),
                "last_error": meta.get("last_error", ""),
                "refreshed_at": float(meta["refreshed_at"]) if meta.get("refreshed_at") else None}

    def status(self):
        meta = self._meta()
        if meta is None:
            return {"enabled": True, "available": False, "complete": False, "total_rows": 0,
                    "model_extracted": 0, "observed_at": None, "last_error": "尚未完成首次导出"}
        if meta["observed_at"] is None:
            return {"enabled": True, "available": False, "complete": False, "total_rows": 0,
                    "model_extracted": 0, "observed_at": None, "last_error": meta["last_error"]}
        return {"enabled": True, **meta, "last_error": meta["last_error"]}

    def list_rows(self, *, limit=1000, offset=0, group_names=(), active_only=False):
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
        clauses, parameters = [], []
        if normalized_groups:
            placeholders = ",".join("?" for _ in normalized_groups)
            clauses.append(f"seller_group_name IN ({placeholders})")
            parameters.extend(normalized_groups)
        if active_only:
            clauses.append("seller_active_flag = 1")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as connection:
            total = int(connection.execute("SELECT COUNT(*) FROM items" + where, parameters).fetchone()[0])
            records = connection.execute(
                "SELECT commodity_id, seller_uid, price_fen, title, raw_text, extracted, extraction_source, "
                "source, seller_group_id, seller_group_name, seller_group_state, seller_active_flag, "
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
                         "title": record["title"], "raw_text": record["raw_text"], "extracted": extracted,
                         "extraction_source": record["extraction_source"], "source": record["source"],
                         "refreshed_at": record["refreshed_at"],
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
        limit = self.max_rows + 1
        external = self.client.query(
            f"SELECT commodity_id, seller_uid, commodity_title, commodity_text, commodity_price, commodity_state "
            f"FROM {EXTERNAL_VIEW} WHERE commodity_state=1 AND state=1 ORDER BY commodity_id LIMIT %s", (limit,))
        internal = self.client.query(
            f"SELECT c.commodity_id AS commodity_id, c.seller_uid AS seller_uid, "
            f"c.commodity_title AS commodity_title, c.commodity_text AS commodity_text, "
            f"c.commodity_price AS commodity_price, COALESCE(s.commodity_state, 1) AS commodity_state "
            f"FROM {INTERNAL_INDEX} c "
            f"LEFT JOIN {STATE_TABLE} s ON s.commodity_id=c.commodity_id AND s.is_latest_by_commodity=1 "
            f"WHERE c.terminal_source=2 AND COALESCE(s.commodity_state, 1)=1 AND c.state=1 "
            f"ORDER BY c.commodity_id LIMIT %s", (limit,))
        complete = len(external) <= self.max_rows and len(internal) <= self.max_rows
        rows, seen = [], set()
        for batch, source in ((external, SOURCE_EXTERNAL), (internal, SOURCE_INTERNAL)):
            for row in batch:
                try:
                    identifier = str(row["commodity_id"])
                    price = int(row["commodity_price"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not identifier or identifier in seen or price < 0:
                    continue
                seen.add(identifier)
                rows.append({"id": identifier, "seller_uid": str(row.get("seller_uid") or ""),
                             "price_fen": price, "title": _clean_text(row.get("commodity_title")),
                             "text": _clean_text(row.get("commodity_text")),
                             "state": row.get("commodity_state"), "source": source})
        return rows, complete

    def _seller_membership(self, rows):
        """Latest member-period row per seller joined with the trade-group table."""
        uids = sorted({row["seller_uid"] for row in rows if row.get("seller_uid")})
        if not uids:
            return {}
        membership = {}
        for offset in range(0, len(uids), 500):
            chunk = uids[offset:offset + 500]
            placeholders = ",".join("%s" for _ in chunk)
            result = self.client.query(
                "SELECT m.uid, m.group_id, m.active_group_id, m.active_flag, m.join_type, "
                "m.joined_time, m.left_time, g.group_name, g.state AS group_state "
                f"FROM {MEMBER_TABLE} m "
                f"LEFT JOIN {GROUP_TABLE} g ON g.group_id = COALESCE(m.active_group_id, m.group_id) "
                f"WHERE m.uid IN ({placeholders})", tuple(chunk))
            grouped = {}
            for entry in result:
                grouped.setdefault(str(entry["uid"]), []).append(entry)
            for uid, entries in grouped.items():
                membership[uid] = max(entries, key=lambda entry: str(entry.get("joined_time") or ""))
        return membership

    def _extract_with_model(self, backlog):
        extracted = {}
        calls = 0
        if not (self.endpoint and self.model and backlog):
            return extracted, calls
        for offset in range(0, len(backlog), MODEL_BATCH_SIZE):
            chunk = backlog[offset:offset + MODEL_BATCH_SIZE]
            calls += 1
            payload = {"items": [{"index": index, "title": row["title"], "text": row["text"]}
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
                    if not _model_item_valid(item, chunk):
                        continue
                    source = chunk[item["index"]]
                    extracted[source["id"]] = {"brand": item.get("brand"), "model": item["model"],
                                               "capacity": item.get("capacity"), "color": item.get("color"),
                                               "condition": item.get("condition"), "price": source.get("price")}
            except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                continue
        return extracted, calls

    def refresh(self):
        """Re-export Doris rows into the local cache; degrade rather than erase."""
        try:
            rows, complete = self._fetch()
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError) as error:
            with self._connect() as connection:
                connection.execute("INSERT INTO meta(key, value) VALUES('available', '0') "
                                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
                connection.execute("INSERT INTO meta(key, value) VALUES('last_error', ?) "
                                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                   (_clean_text(str(error), 200),))
                connection.commit()
            return self.status()
        extracted_rows = []
        stored = {}
        with self._connect() as connection:
            for stored_row in connection.execute(
                    "SELECT commodity_id, title, raw_text, extracted, extraction_source FROM items"):
                stored[stored_row["commodity_id"]] = dict(stored_row)
        backlog = []
        for row in rows:
            previous_row = stored.get(row["id"])
            if (previous_row and previous_row["title"] == row["title"]
                    and previous_row["raw_text"] == row["text"]
                    and previous_row["extraction_source"] == "model"):
                try:
                    previous_record = json.loads(previous_row["extracted"])
                except (TypeError, ValueError, json.JSONDecodeError):
                    previous_record = {}
                if previous_record.get("model"):
                    extracted_rows.append((row, previous_record, "model"))
                    continue
            base = extract_commodity(row["title"], row["text"], self.catalog)
            record = {"brand": base["brand"], "model": base["model"], "capacity": base["capacity"],
                      "color": base["color"], "condition": base["condition"], "price": base["price"]}
            source = "deterministic"
            if not record["model"]:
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
                    final_rows.append((row, {**record, **model_extracted[row["id"]]}, "model"))
                else:
                    final_rows.append((row, record, source))
            extracted_rows = final_rows
        try:
            membership = self._seller_membership(rows)
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError):
            membership = {}
        now = float(self.clock())
        with self._connect() as connection:
            if complete:
                placeholders = ",".join("?" for _ in rows)
                connection.execute(f"DELETE FROM items WHERE commodity_id NOT IN ({placeholders})",
                                   [row["id"] for row in rows])
            for row, record, source in extracted_rows:
                member = membership.get(row["seller_uid"]) or {}
                joined = member.get("joined_time")
                left = member.get("left_time")
                connection.execute(
                    "INSERT INTO items(commodity_id, seller_uid, price_fen, title, raw_text, extracted, "
                    "extraction_source, source, seller_group_id, seller_group_name, seller_group_state, "
                    "seller_active_flag, seller_join_type, seller_joined_time, seller_left_time, refreshed_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(commodity_id) DO UPDATE SET seller_uid=excluded.seller_uid, "
                    "price_fen=excluded.price_fen, title=excluded.title, raw_text=excluded.raw_text, "
                    "extracted=excluded.extracted, extraction_source=excluded.extraction_source, "
                    "source=excluded.source, seller_group_id=excluded.seller_group_id, "
                    "seller_group_name=excluded.seller_group_name, seller_group_state=excluded.seller_group_state, "
                    "seller_active_flag=excluded.seller_active_flag, seller_join_type=excluded.seller_join_type, "
                    "seller_joined_time=excluded.seller_joined_time, seller_left_time=excluded.seller_left_time, "
                    "refreshed_at=excluded.refreshed_at",
                    (row["id"], row["seller_uid"], row["price_fen"], row["title"], row["text"],
                     json.dumps(record, ensure_ascii=False), source, row["source"],
                     str(member.get("group_id") or ""), str(member.get("group_name") or ""),
                     member.get("group_state"), member.get("active_flag"), member.get("join_type"),
                     str(joined) if joined is not None else "", str(left) if left is not None else "", now))
            count = sum(1 for _, _, extraction_source in extracted_rows if extraction_source == "model")
            for key, value in (("observed_at", str(now)), ("complete", "1" if complete else "0"),
                               ("available", "1"), ("total_rows", str(len(rows))),
                               ("model_extracted", str(count)), ("refreshed_at", str(now)),
                               ("last_error", "")):
                connection.execute("INSERT INTO meta(key, value) VALUES(?,?) "
                                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            connection.commit()
        return self.status()

    def _branch_rows(self, connection, branch, *, active_only=False):
        minimum = int(math.floor(float(branch.get("price_min", 0)) * 100))
        maximum = branch.get("price_max")
        maximum = int(math.ceil(float(maximum) * 100)) if maximum is not None else 10 ** 12
        clauses = "price_fen >= ? AND price_fen <= ?"
        if active_only:
            clauses += " AND seller_active_flag = 1 AND seller_group_state = 1"
        return connection.execute(
            "SELECT commodity_id, seller_uid, price_fen, title, raw_text, extracted, source, "
            "seller_group_id, seller_group_name, seller_group_state, seller_active_flag, "
            "seller_join_type, seller_joined_time, seller_left_time FROM items "
            f"WHERE {clauses} ORDER BY price_fen ASC",
            (minimum, maximum)).fetchall()

    @staticmethod
    def _score(row, branch):
        try:
            extracted = json.loads(row["extracted"])
        except (TypeError, ValueError, json.JSONDecodeError):
            extracted = {}
        text = _normalized(row["title"]) + _normalized(row["raw_text"])
        model = branch.get("model")
        if model:
            model_keys = _model_keys(model)
            if not any(_model_token_present(key, _compact(extracted.get("model") or ""))
                       or _model_token_present(key, _compact(text))
                       for key in model_keys):
                return 0, {}
        capacity = branch.get("capacity")
        if capacity and (_normalized(capacity) not in text
                         and _normalized(capacity) != _normalized(extracted.get("capacity") or "")):
            return 0, {}
        score, matched = 1, {}
        if model:
            score += 5
            matched["model"] = True
        if capacity:
            score += 3
            matched["capacity"] = True
        options = branch.get("options") if isinstance(branch.get("options"), dict) else {}
        for field in ("capacity", "color", "condition"):
            choices = options.get(field)
            if not choices:
                continue
            hit = any(_normalized(str(choice)) in text
                      or _normalized(str(choice)) == _normalized(extracted.get(field) or "")
                      for choice in choices)
            if not hit:
                if field == "condition":
                    continue
                return 0, {}
            score += 3 if field == "capacity" else 2
            matched[field] = True
        brand = branch.get("brand")
        if brand and (_normalized(brand) in text
                      or _normalized(brand) == _normalized(extracted.get("brand") or "")):
            score += 1
            matched["brand"] = True
        for field in ("color", "condition"):
            if options.get(field):
                continue
            token = branch.get(field)
            if not token:
                continue
            hit = (_normalized(token) in text
                   or _normalized(token) == _normalized(extracted.get(field) or ""))
            if field == "color":
                if not hit:
                    return 0, {}
            elif not hit:
                continue
            score += 2
            matched[field] = True
        battery_min = branch.get("battery_min")
        battery_max = branch.get("battery_max")
        if battery_min is not None or battery_max is not None:
            battery = None
            for found in BATTERY_PATTERN.finditer(str(row["title"]) + " " + str(row["raw_text"])):
                value = int(found.group(1))
                if 0 <= value <= 100:
                    battery = value
                    break
            if (battery is None or battery_min is not None and battery < battery_min
                    or battery_max is not None and battery > battery_max):
                return 0, {}
            score += 2
            matched["battery"] = True
        return score, matched

    def matches(self, filters, *, limit=20, active_only=False):
        """Match purchase conditions against the mirror; never claim no-goods on partial data.

        With ``active_only`` the mirror is restricted to merchants currently active in a
        valid alliance group, which is the on-sale source exposed to group purchases.
        """
        if type(active_only) is not bool:
            raise ValueError("alliance recall active-only filter must be a boolean")
        try:
            branches = filter_branches(validate_filters(filters))
        except (ValueError, TypeError):
            raise IntegrationUnavailable("alliance recall requires valid structured purchase conditions")
        meta = self._meta()
        if meta is None or meta.get("observed_at") is None:
            raise IntegrationUnavailable("alliance on-sale pool has not been refreshed")
        if not meta["available"]:
            raise IntegrationUnavailable("alliance on-sale pool export is stale after a failed refresh")
        seen = {}
        with self._connect() as connection:
            for branch in branches:
                for row in self._branch_rows(connection, branch, active_only=active_only):
                    score, matched = self._score(row, branch)
                    if not matched:
                        continue
                    identifier = row["commodity_id"]
                    candidate = {"id": identifier, "seller_uid": row["seller_uid"],
                                 "price": row["price_fen"] / 100.0, "title": row["title"],
                                 "source": row["source"],
                                 "seller_group_id": row["seller_group_id"],
                                 "seller_group_name": row["seller_group_name"],
                                 "seller_group_state": row["seller_group_state"],
                                 "seller_active_flag": row["seller_active_flag"],
                                 "seller_join_type": row["seller_join_type"],
                                 "seller_joined_time": row["seller_joined_time"],
                                 "seller_left_time": row["seller_left_time"],
                                 "matched_fields": matched}
                    if identifier not in seen or score > seen[identifier]["score"]:
                        candidate["score"] = score
                        seen[identifier] = candidate
        candidates = sorted(seen.values(), key=lambda item: (-item["score"], item["price"], item["id"]))[:limit]
        for candidate in candidates:
            candidate.pop("score", None)
        return {"source": SOURCE, "dataset_id": DATASET_ID, "available": meta["available"],
                "complete": meta["complete"], "observed_at": meta["observed_at"],
                "total_rows": meta["total_rows"], "candidates": candidates}
