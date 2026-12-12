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
EXTRACT_VERSION = 2
FAILED_RETRY_COOLDOWN_SECONDS = 3600
FAILED_RETRY_LIMIT = 20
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
    ("parse_status", "TEXT NOT NULL DEFAULT 'pending'"),
    ("last_attempt", "REAL"),
    ("parse_error", "TEXT NOT NULL DEFAULT ''"),
    ("model_attempts", "INTEGER NOT NULL DEFAULT 0"),
)
BATTERY_PATTERN = re.compile(r"(?:电池|电)\s*(\d{1,3})")

PRICE_RE = re.compile(r"[¥￥]\s*(\d+(?:\.\d+)?)")
STORAGE_CAPACITIES = ("1T", "2T", "1024", "512", "256", "128", "64")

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


def _clean_text(value, limit=240):
    text = str(value or "")
    return text if len(text) <= limit else text[:limit]


def _first_token(haystack, tokens):
    normalized = _normalized(haystack)
    for token in sorted(tokens, key=len, reverse=True):
        if _normalized(token) in normalized:
            return token
    return None


def _storage_capacity(text):
    """Storage capacity from colloquial text; RAM like 12G+256G must not win."""
    matches = re.findall(r"\b(\d+)\s*([gGtT])(?![0-9a-zA-Z])", text or "")
    candidates = [str(int(number)) + unit.upper() for number, unit in matches]
    for known in STORAGE_CAPACITIES:
        if known in candidates:
            return known
    return max(candidates, key=lambda value: int(re.match(r"\d+", value).group())) if candidates else None


def extract_commodity(title, text, catalog=None):
    """Deterministic extraction; the model fills only rows this cannot name."""
    haystack = " ".join(filter(None, (_clean_text(title), _clean_text(text))))
    result = {"brand": None, "model": None, "capacity": None, "color": None, "condition": None, "price": None}
    price = PRICE_RE.search(haystack)
    if price:
        result["price"] = float(price.group(1))
    result["capacity"] = _storage_capacity(haystack)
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
                "parse_failed_count": int(meta.get("parse_failed_count", 0)),
                "parse_pending_count": int(meta.get("parse_pending_count", 0)),
                "extract_version": int(meta.get("extract_version", 1)),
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

    def _fetch(self):
        limit = self.max_rows + 1
        external = self.client.query(
            f"SELECT commodity_id, seller_uid, commodity_title, commodity_text, commodity_price, commodity_state "
            f"FROM {EXTERNAL_VIEW} WHERE commodity_state=1 ORDER BY commodity_id LIMIT %s", (limit,))
        internal = self.client.query(
            f"SELECT c.commodity_id AS commodity_id, c.seller_uid AS seller_uid, "
            f"c.commodity_title AS commodity_title, c.commodity_text AS commodity_text, "
            f"c.commodity_price AS commodity_price, COALESCE(s.commodity_state, 1) AS commodity_state "
            f"FROM {INTERNAL_INDEX} c "
            f"LEFT JOIN {STATE_TABLE} s ON s.commodity_id=c.commodity_id AND s.is_latest_by_commodity=1 "
            f"WHERE c.terminal_source=2 AND COALESCE(s.commodity_state, 1)=1 ORDER BY c.commodity_id LIMIT %s", (limit,))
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
        """Model extraction over candidate items; returns success, failure and call counts."""
        extracted, failures, calls = {}, {}, 0
        if not (self.endpoint and self.model and backlog):
            return extracted, failures, calls
        for offset in range(0, len(backlog), MODEL_BATCH_SIZE):
            chunk = backlog[offset:offset + MODEL_BATCH_SIZE]
            calls += 1
            payload = {"items": [{"index": index, "title": item["row"]["title"],
                                  "text": item["row"]["text"]}
                                 for index, item in enumerate(chunk)]}
            try:
                result = self.endpoint.request("POST", "/chat/completions", {
                    "model": self.model,
                    "messages": [{"role": "system", "content": MODEL_EXTRACT_PROMPT},
                                 {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                    "stream": False, "max_tokens": 2048,
                })
                content = (result.get("choices") or [{}])[0].get("message", {}).get("content")
                if not isinstance(content, str):
                    raise IntegrationUnavailable("model response has no content")
                match = re.search(r"\{.*\}", content, re.DOTALL)
                parsed = json.loads(match.group(0)) if match else None
                if not isinstance(parsed, dict) or not isinstance(parsed.get("items"), list):
                    raise IntegrationUnavailable("model response is not parseable")
                source_rows = [item["row"] for item in chunk]
                answered = set()
                for entry in parsed["items"]:
                    if not isinstance(entry, dict) or type(entry.get("index")) is not int:
                        continue
                    index = entry["index"]
                    if not 0 <= index < len(chunk) or not _model_item_valid(entry, source_rows):
                        continue
                    target = source_rows[index]
                    answered.add(index)
                    extracted[target["id"]] = {field: entry.get(field)
                                               for field in ("brand", "model", "capacity", "color", "condition")
                                               if entry.get(field)}
                for index, item in enumerate(chunk):
                    if index not in answered and item["row"]["id"] not in failures:
                        failures[item["row"]["id"]] = "model did not return a valid row"
            except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
                reason = _clean_text(str(error), 120)
                for item in chunk:
                    failures.setdefault(item["row"]["id"], reason)
        return extracted, failures, calls

    def refresh(self):
        """Re-export Doris rows into the local cache; degrade rather than erase.

        Incremental extraction: unchanged parsed rows reuse their stored record.
        Only new rows, changed rows, never-attempted rows and cooled-down failed
        rows reach the model, in that priority order and within the budget.
        """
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
        now = float(self.clock())
        stored = {}
        meta = {}
        with self._connect() as connection:
            for stored_row in connection.execute(
                    "SELECT commodity_id, title, raw_text, extracted, extraction_source, parse_status, "
                    "last_attempt, parse_error, model_attempts FROM items"):
                stored[stored_row["commodity_id"]] = dict(stored_row)
            meta = {row["key"]: row["value"] for row in connection.execute("SELECT key, value FROM meta")}
        force_reparse = meta.get("extract_version") != str(EXTRACT_VERSION)
        processed = []
        candidates = []
        for row in rows:
            previous_row = stored.get(row["id"])
            unchanged = (previous_row is not None and previous_row["title"] == row["title"]
                         and previous_row["raw_text"] == row["text"])
            if unchanged and not force_reparse and previous_row["parse_status"] == "parsed":
                try:
                    reused = json.loads(previous_row["extracted"])
                except (TypeError, ValueError, json.JSONDecodeError):
                    reused = {}
                if reused.get("model"):
                    processed.append({"row": row, "record": reused,
                                      "source": previous_row["extraction_source"], "status": "parsed",
                                      "last_attempt": previous_row.get("last_attempt"),
                                      "attempts": int(previous_row.get("model_attempts") or 0),
                                      "error": previous_row.get("parse_error") or ""})
                    continue
            base = extract_commodity(row["title"], row["text"], self.catalog)
            record = {"brand": base["brand"], "model": base["model"], "capacity": base["capacity"],
                      "color": base["color"], "condition": base["condition"],
                      "price": round(row["price_fen"] / 100.0, 2) if row["price_fen"] > 0 else base["price"]}
            item = {"row": row, "record": record,
                    "source": "deterministic" if record["model"] else "deterministic_partial",
                    "status": "parsed" if record["model"] else "pending",
                    "last_attempt": None, "attempts": 0, "error": ""}
            if record["model"]:
                processed.append(item)
                continue
            if unchanged:
                item["attempts"] = int(previous_row.get("model_attempts") or 0)
                if previous_row["parse_status"] == "failed":
                    item["status"] = "failed"
                    item["last_attempt"] = previous_row.get("last_attempt")
                    item["error"] = previous_row.get("parse_error") or ""
                    item["cooled"] = (float(previous_row.get("last_attempt") or 0)
                                      + FAILED_RETRY_COOLDOWN_SECONDS <= now)
                    item["priority"] = 2
                else:
                    item["status"] = previous_row["parse_status"] or "pending"
                    item["priority"] = 1
            else:
                item["priority"] = 0
            candidates.append(item)
        candidates.sort(key=lambda item: (item["priority"], item["row"]["id"]))
        attempt = []
        retried_failed = 0
        for item in candidates:
            if item["priority"] == 2 and (not item.get("cooled") or retried_failed >= FAILED_RETRY_LIMIT):
                continue
            if item["priority"] == 2:
                retried_failed += 1
            attempt.append(item)
        attempt = attempt[:self.model_budget]
        model_extracted, failures = {}, {}
        if attempt:
            model_extracted, failures, _ = self._extract_with_model(attempt)
        for item in attempt:
            if item["row"]["id"] in model_extracted:
                for field in ("brand", "model", "capacity", "color", "condition"):
                    if not item["record"].get(field):
                        item["record"][field] = model_extracted[item["row"]["id"]].get(field)
                item["source"] = "model"
                item["status"] = "parsed"
                item["error"] = ""
            elif item["row"]["id"] in failures:
                item["status"] = "failed"
                item["error"] = failures[item["row"]["id"]]
                item["last_attempt"] = now
                item["attempts"] += 1
            else:
                item["status"] = "pending"
                item["error"] = ""
        processed.extend(candidates)
        try:
            membership = self._seller_membership(rows)
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError):
            membership = {}
        with self._connect() as connection:
            if complete:
                placeholders = ",".join("?" for _ in rows)
                connection.execute(f"DELETE FROM items WHERE commodity_id NOT IN ({placeholders})",
                                   [row["id"] for row in rows])
            for item in processed:
                row, record = item["row"], item["record"]
                member = membership.get(row["seller_uid"]) or {}
                joined = member.get("joined_time")
                left = member.get("left_time")
                connection.execute(
                    "INSERT INTO items(commodity_id, seller_uid, price_fen, title, raw_text, extracted, "
                    "extraction_source, source, seller_group_id, seller_group_name, seller_group_state, "
                    "seller_active_flag, seller_join_type, seller_joined_time, seller_left_time, "
                    "parse_status, last_attempt, parse_error, model_attempts, refreshed_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(commodity_id) DO UPDATE SET seller_uid=excluded.seller_uid, "
                    "price_fen=excluded.price_fen, title=excluded.title, raw_text=excluded.raw_text, "
                    "extracted=excluded.extracted, extraction_source=excluded.extraction_source, "
                    "source=excluded.source, seller_group_id=excluded.seller_group_id, "
                    "seller_group_name=excluded.seller_group_name, seller_group_state=excluded.seller_group_state, "
                    "seller_active_flag=excluded.seller_active_flag, seller_join_type=excluded.seller_join_type, "
                    "seller_joined_time=excluded.seller_joined_time, seller_left_time=excluded.seller_left_time, "
                    "parse_status=excluded.parse_status, last_attempt=excluded.last_attempt, "
                    "parse_error=excluded.parse_error, model_attempts=excluded.model_attempts, "
                    "refreshed_at=excluded.refreshed_at",
                    (row["id"], row["seller_uid"], row["price_fen"], row["title"], row["text"],
                     json.dumps(record, ensure_ascii=False), item["source"], row["source"],
                     str(member.get("group_id") or ""), str(member.get("group_name") or ""),
                     member.get("group_state"), member.get("active_flag"), member.get("join_type"),
                     str(joined) if joined is not None else "", str(left) if left is not None else "",
                     item["status"], item["last_attempt"], item["error"], item["attempts"], now))
            model_count = sum(1 for item in processed if item["source"] == "model")
            failed_count = sum(1 for item in processed if item["status"] == "failed")
            pending_count = sum(1 for item in processed if item["status"] == "pending")
            for key, value in (("observed_at", str(now)), ("complete", "1" if complete else "0"),
                               ("available", "1"), ("total_rows", str(len(rows))),
                               ("model_extracted", str(model_count)), ("refreshed_at", str(now)),
                               ("last_error", ""), ("extract_version", str(EXTRACT_VERSION)),
                               ("parse_failed_count", str(failed_count)),
                               ("parse_pending_count", str(pending_count))):
                connection.execute("INSERT INTO meta(key, value) VALUES(?,?) "
                                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            connection.commit()
        return self.status()

    def _branch_rows(self, connection, branch):
        minimum = int(math.floor(float(branch.get("price_min", 0)) * 100))
        maximum = branch.get("price_max")
        maximum = int(math.ceil(float(maximum) * 100)) if maximum is not None else 10 ** 12
        return connection.execute(
            "SELECT commodity_id, seller_uid, price_fen, title, raw_text, extracted, source, "
            "seller_group_id, seller_group_name, seller_group_state, seller_active_flag, "
            "seller_join_type, seller_joined_time, seller_left_time FROM items "
            "WHERE price_fen >= ? AND price_fen <= ? ORDER BY price_fen ASC",
            (minimum, maximum)).fetchall()

    @staticmethod
    def _score(row, branch):
        try:
            extracted = json.loads(row["extracted"])
        except (TypeError, ValueError, json.JSONDecodeError):
            extracted = {}
        text = _normalized(row["title"]) + _normalized(row["raw_text"])
        model = branch.get("model")
        if model and _compact(model) not in _compact(extracted.get("model") or "") + _compact(text):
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
            if token and (_normalized(token) in text
                          or _normalized(token) == _normalized(extracted.get(field) or "")):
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

    def matches(self, filters, *, limit=20):
        """Match purchase conditions against the mirror; never claim no-goods on partial data."""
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
                for row in self._branch_rows(connection, branch):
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
