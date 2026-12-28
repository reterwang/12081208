"""Doris-backed on-sale supply checks for source-bound product candidates.

Authoritative data sources (verified against the live ``chx_doris_db_global``
catalog on 2026-12-11):

- external merchants: ``dw_hero_alliance_fixed_price_info_detail_rt_view``
  (``terminal_source=2`` rows excluding ``hero_own_uid`` sellers, latest
  ``commodity_state`` with ``1`` = on sale);
- internal sellers: ``hero_commodity_index`` (``terminal_source=2``) joined
  with ``raw_mysql_dbzz_hero_hero_commodity_state_record_latest_full_rm``
  (``is_latest_by_commodity=1``, default ``COALESCE(commodity_state, 1)``);
- merchant identity: ``raw_mysql_dbzz_hero_hero_message_alliance_member_period_full_rt``
  consumed through the nickname bridge in ``middle_platform.supply_bridge``.

Credentials and the AES key live in the instance-level deployment config and
never enter Git or the source snapshot.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import Counter, defaultdict
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import pymysql

from .contracts import IntegrationUnavailable, validate_filters
from .wecom_group_whitelist import ROUTE_FIELDS


EXTERNAL_VIEW = "dw_hero_alliance_fixed_price_info_detail_rt_view"
INTERNAL_INDEX = "hero_commodity_index"
STATE_TABLE = "raw_mysql_dbzz_hero_hero_commodity_state_record_latest_full_rm"
OWN_UID_TABLE = "hero_own_uid"
MEMBER_TABLE = "raw_mysql_dbzz_hero_hero_message_alliance_member_period_full_rt"
GROUP_TABLE = "raw_mysql_dbzz_hero_hero_message_alliance_trade_group_full_rt"
SOURCE = "doris_alliance"
DATASET_ID = "doris-alliance-v1"

PRICE_RE = re.compile(r"[¥￥]\s*(\d+(?:\.\d+)?)")
CAPACITY_RE = re.compile(r"\b(\d+)\s*[gG](?![0-9a-zA-Z])")


class ListingSelectionChanged(IntegrationUnavailable):
    """Only item-local failures, never incomplete queries or a failed authorization."""

    def __init__(self, rejected):
        self.rejected = rejected
        super().__init__(next(iter(rejected.values())))


def _timed(timings, metric, operation, *args, **kwargs):
    started = time.monotonic()
    try:
        return operation(*args, **kwargs)
    finally:
        if timings is not None:
            timings[metric] = timings.get(metric, 0) + round((time.monotonic() - started) * 1000)


def clean_listing_text(value, limit=None):
    return str(value or "")[:limit]


def listing_digest(title, text):
    content = json.dumps([clean_listing_text(title), clean_listing_text(text)],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def trade_groups(client):
    """Index bound trade groups by business ID, retaining ambiguous IDs as unusable evidence."""
    rows = client.query(f"SELECT group_id, group_name, corp_id, chat_id FROM {GROUP_TABLE} WHERE state=1")
    bound = [row for row in rows if all(isinstance(row.get(field), str) and row[field].strip()
                                       for field in ("group_id", "group_name", "corp_id", "chat_id"))]
    ids = Counter(row.get("group_id") for row in rows)
    names = Counter(row.get("group_name") for row in rows)
    bindings = Counter((row["corp_id"], row["chat_id"]) for row in bound)
    groups = {}
    for row in bound:
        identifier, name = row["group_id"], row["group_name"]
        binding = row["corp_id"], row["chat_id"]
        groups[identifier] = ({"group_id": identifier, "group_name": name,
                               "group_binding": listing_digest(*binding)}
                              if ids[identifier] == names[name] == bindings[binding] == 1 else None)
    return groups


def _business_time(value):
    text = str(value or "").strip()
    try:
        if re.fullmatch(r"\d{10}|\d{13}", text):
            return int(text) / (1000 if len(text) == 13 else 1)
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone(timedelta(hours=8)))
        return moment.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _publication_group(created, history, groups):
    if created is None:
        return {}
    hits = set()
    periods = defaultdict(list)
    for entry in history:
        identifier = entry.get("group_id")
        if identifier not in groups:
            continue
        joined = _business_time(entry.get("joined_time"))
        left = _business_time(entry.get("left_time")) if entry.get("left_time") is not None else math.inf
        if joined is None or left is None or left <= joined:
            return {}
        if joined <= created < left:
            if entry.get("period_state", 1) != 1 or entry.get("active_group_id") not in (None, "", identifier):
                return {}
            hits.add(identifier)
        periods[identifier].append((joined, entry))
    if len(hits) != 1:
        return {}
    identifier = hits.pop()
    current = periods[identifier]
    latest = max(joined for joined, entry in current)
    members = [entry for joined, entry in current if joined == latest]
    if (not groups[identifier] or len(members) != 1
            or members[0].get("active_group_id") not in (None, "", identifier)):
        return {}
    return {**members[0], **groups[identifier], "group_state": 1}


def listing_membership(client, listings, groups):
    """Resolve each listing at creation time, then check the latest period in that group only."""
    uids = sorted({row["seller_uid"] for row in listings if row["seller_uid"]})
    history = defaultdict(list)
    for offset in range(0, len(uids), 500):
        chunk = uids[offset:offset + 500]
        placeholders = ",".join("%s" for _ in chunk)
        result = client.query(
            "SELECT m.uid, m.group_id, m.active_group_id, m.state AS period_state, "
            "CASE WHEN m.state=1 AND m.left_time IS NULL THEN m.active_flag "
            "WHEN m.state IS NULL THEN NULL ELSE 0 END AS active_flag, "
            "m.join_type, m.joined_time, m.left_time "
            f"FROM {MEMBER_TABLE} m "
            f"WHERE m.uid IN ({placeholders})", tuple(chunk))
        for entry in result:
            history[str(entry["uid"])].append(entry)
    return {row["id"]: _publication_group(_business_time(row.get("create_time")), history[row["seller_uid"]], groups)
            for row in listings}


def _normalized(value):
    return re.sub(r"[\s\-_/（）()【】\[\],，。:：]", "", str(value or "")).casefold()


def parse_product_conditions(text, catalog=None):
    """Parse model names, price and capacity out of one product segment."""
    conditions = {"models": [], "price": None, "capacity": None}
    price = PRICE_RE.search(text or "")
    if price:
        conditions["price"] = float(price.group(1))
    capacity = CAPACITY_RE.search(text or "")
    if capacity:
        conditions["capacity"] = str(int(capacity.group(1))) + "G"
    if catalog is not None:
        result = catalog.lookup(text or "", limit=8)
        candidates = result.get("candidates", [])
        if result.get("match_type") in {"exact", "alias"}:
            conditions["models"] = [candidate["model"] for candidate in candidates]
    return conditions


def commodity_matches(row, conditions):
    """Presence check used for candidate annotation, never a no-goods verdict."""
    haystack = _normalized(row.get("commodity_title", "")) + _normalized(row.get("commodity_text", ""))
    if conditions["models"] and not any(_normalized(model) in haystack for model in conditions["models"]):
        return False
    if conditions["capacity"] and _normalized(conditions["capacity"]) not in haystack:
        return False
    if conditions["price"] is not None:
        try:
            if int(round(float(conditions["price"]) * 100)) != int(row["commodity_price"]):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
    return True


class DorisClient:
    """Bounded read-only Doris transport; the connection factory is injectable for tests."""

    CONFIG_FIELDS = {"host", "port", "user", "password", "database"}

    def __init__(self, config, *, connect=None):
        if not isinstance(config, dict) or config.keys() != self.CONFIG_FIELDS:
            raise ValueError("Doris config must contain host, port, user, password and database")
        if (not isinstance(config["host"], str) or not config["host"]
                or type(config["port"]) is not int or not 1 <= config["port"] <= 65535
                or not isinstance(config["user"], str) or not config["user"]
                or not isinstance(config["password"], str)
                or not isinstance(config["database"], str) or not config["database"]):
            raise ValueError("invalid Doris connection settings")
        self.config = config
        self.connect = connect or pymysql.connect

    @contextmanager
    def session(self):
        try:
            with self.connect(**self.config, charset="utf8mb4", autocommit=True,
                              connect_timeout=10, read_timeout=30) as connection:
                yield _DorisSession(connection)
        except (OSError, pymysql.MySQLError, TypeError, ValueError) as error:
            raise IntegrationUnavailable("Doris supply query failed") from error

    def query(self, sql, params=()):
        with self.session() as session:
            return session.query(sql, params)


class _DorisSession:
    def __init__(self, connection):
        self.connection = connection

    def query(self, sql, params=()):
        with self.connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()
        if not isinstance(rows, (list, tuple)):
            raise IntegrationUnavailable("Doris supply query returned an invalid result")
        return list(rows)


class DorisSupplyBackend:
    """query_goods + per-candidate supply checks over the Doris alliance catalog."""

    def __init__(self, client, bridge, clock, *, catalog=None, whitelist=None, poll_seconds=60,
                 shortlink=None):
        self.client = client
        self.bridge = bridge
        self.clock = clock
        self.catalog = catalog
        self.whitelist = whitelist
        self.shortlink = shortlink
        self.poll_seconds = poll_seconds
        if type(poll_seconds) is not int or not 10 <= poll_seconds <= 3600:
            raise ValueError("supply recheck interval must be between 10 and 3600 seconds")

    def _is_internal(self, uid):
        rows = self.client.query(f"SELECT uid FROM {OWN_UID_TABLE} WHERE uid=%s LIMIT 1", (int(uid),))
        return bool(rows)

    def _on_sale_rows(self, uid):
        uid = int(uid)
        if self._is_internal(uid):
            sql = (
                f"SELECT c.commodity_id AS commodity_id, c.commodity_title AS commodity_title, "
                f"c.commodity_text AS commodity_text, c.commodity_price AS commodity_price, "
                f"COALESCE(s.commodity_state, 1) AS commodity_state "
                f"FROM {INTERNAL_INDEX} c "
                f"LEFT JOIN {STATE_TABLE} s ON s.commodity_id=c.commodity_id AND s.is_latest_by_commodity=1 "
                f"WHERE c.terminal_source=2 AND c.seller_uid=%s AND COALESCE(s.commodity_state, 1)=1"
            )
        else:
            sql = (
                f"SELECT commodity_id, commodity_title, commodity_text, commodity_price, commodity_state "
                f"FROM {EXTERNAL_VIEW} WHERE seller_uid=%s AND commodity_state=1"
            )
        rows = self.client.query(sql, (uid,))
        return [{"id": str(row["commodity_id"]), "commodity_id": str(row["commodity_id"]),
                 "commodity_title": row.get("commodity_title") or "",
                 "commodity_text": row.get("commodity_text") or "",
                 "commodity_price": row.get("commodity_price"),
                 "commodity_state": row.get("commodity_state")} for row in rows]

    def member_rows(self):
        return self.client.query(
            f"SELECT uid, joined_wx_nickname FROM {MEMBER_TABLE} WHERE joined_wx_nickname IS NOT NULL")

    def _route(self, post):
        scope = post.get("scope") or getattr(getattr(self.whitelist, "store", None), "scope", "")
        return {field: post.get(field) if field != "scope" else scope for field in ROUTE_FIELDS}

    def _category(self, route):
        if self.whitelist is None:
            return "production"
        return self.whitelist.category(route)

    def supply_check(self, post):
        """Annotate one candidate row; never triggers outbound or writes claims."""
        route = self._route(post)
        result = {"source": SOURCE, "dataset_id": DATASET_ID, "checked_at": self.clock(),
                  "doris_uid": None, "products": [], "reason": ""}
        if self._category(route) == "test":
            return {**result, "status": "no_bridge", "reason": "测试群不维护桥接映射"}
        paired = self.bridge.resolve(post["sender_id"], route["group_id"])
        if paired is None:
            return {**result, "status": "no_bridge", "reason": "发送者尚未桥接到 Doris 商户 UID"}
        uid = paired["doris_uid"]
        result["doris_uid"] = uid
        conditions = parse_product_conditions(post.get("text", ""), self.catalog)
        if conditions["price"] is None or not conditions["models"]:
            return {**result, "status": "needs_review", "reason": "原帖型号或价格未能解析，请人工核对"}
        rows = self._on_sale_rows(uid)
        if not rows:
            return {**result, "status": "waiting_listing", "reason": "该商户当前没有在架商品，等待上架后自动重查"}
        matches = [row for row in rows if commodity_matches(row, conditions)]
        if not matches:
            return {**result, "status": "waiting_listing", "reason": "未找到与帖子条件相符的在架商品，继续轮询"}
        products = [{"id": row["id"], "price": row["commodity_price"] / 100.0,
                     "title": row["commodity_title"], "commodity_state": row["commodity_state"]}
                    for row in matches]
        if len(matches) > 1:
            return {**result, "status": "needs_clarification", "reason": "多个在架商品可能对应此帖，请人工确认范围",
                    "products": products}
        return {**result, "status": "linked", "reason": "存在与帖子条件相符的在架商品", "products": products}

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        filters = validate_filters(filters)
        if not seller_id:
            raise IntegrationUnavailable("Doris 货源核对须先桥接明确的商户 UID")
        paired = self.bridge.resolve(seller_id, group_id)
        if paired is None:
            raise IntegrationUnavailable("商户尚未桥接到 Doris 商户 UID")
        rows = self._on_sale_rows(paired["doris_uid"])
        products = []
        for row in rows:
            product = {"id": row["id"], "seller_id": paired["doris_uid"], "status": "available",
                       "price": row["commodity_price"] / 100.0, "quantity": None,
                       "title": row["commodity_title"], "group_id": group_id}
            haystack = _normalized(row["commodity_title"]) + _normalized(row["commodity_text"])
            for field in ("model", "brand"):
                if field in filters and _normalized(filters[field]) in haystack:
                    product[field] = filters[field]
            capacity = filters.get("capacity")
            if capacity and _normalized(capacity) in haystack:
                product["capacity"] = capacity
            products.append(product)
        return {"permission_checked": True, "complete": False, "quantity_reliable": False,
                "source": SOURCE, "dataset_id": DATASET_ID, "synthetic": False,
                "products": products, "catalog_version": str(self.clock())}

    @staticmethod
    def _check_selection(row, expected):
        if str(row["seller_uid"]) != str(expected.get("seller_uid")):
            raise IntegrationUnavailable("商品卖家已变更，无法生成商品集")
        try:
            current_fen = Decimal(str(row.get("commodity_price")))
            expected_yuan = Decimal(str(expected.get("price")))
        except InvalidOperation as error:
            raise IntegrationUnavailable("商品价格无法核实，无法生成商品集") from error
        if (not current_fen.is_finite() or not expected_yuan.is_finite() or current_fen <= 0
                or current_fen != current_fen.to_integral_value() or current_fen / 100 != expected_yuan):
            raise IntegrationUnavailable("商品价格已变更或无效，无法生成商品集")
        if "listing_digest" in expected and (
                "commodity_title" not in row or "commodity_text" not in row
                or listing_digest(row["commodity_title"], row["commodity_text"]) != expected["listing_digest"]):
            raise IntegrationUnavailable("商品信息已变更或无法核实，无法生成商品集")

    def _collection_group(self, product_ids, expected_items=None, *, alliance=False, timings=None):
        """Require one current listing per item and a single active group for all sellers."""
        if (not isinstance(product_ids, list) or not product_ids
                or any(type(item) not in (int, str) or not str(item).strip() for item in product_ids)):
            raise ValueError("product links require unique product identities")
        identifiers = [str(item) for item in product_ids]
        requested = set(identifiers)
        if len(requested) != len(identifiers):
            raise ValueError("product links require unique product identities")
        expected = {}
        if expected_items is not None:
            if (not isinstance(expected_items, list) or not all(isinstance(item, dict) for item in expected_items)
                    or [str(item.get("id")) for item in expected_items] != identifiers):
                raise IntegrationUnavailable("商品与推荐清单不一致，无法生成商品集")
            expected = dict(zip(identifiers, expected_items))
        verify_content = any("listing_digest" in item for item in expected.values())
        if verify_content and not all("listing_digest" in item for item in expected.values()):
            raise IntegrationUnavailable("商品清单信息不完整，无法生成商品集")
        external_fields = ", commodity_title, commodity_text" if verify_content else ""
        internal_fields = ", c.commodity_title, c.commodity_text" if verify_content else ""
        if alliance:
            external_fields += ", create_time"
            internal_fields += ", c.create_time"
        session = self.client.session() if alliance and isinstance(self.client, DorisClient) else nullcontext(self.client)
        started = time.monotonic()
        with session as client:
            if timings is not None:
                timings["connection_ms"] = timings.get("connection_ms", 0) + round((time.monotonic() - started) * 1000)
            return self._check_group(client, identifiers, expected, external_fields, internal_fields, alliance, timings)

    def _check_group(self, client, identifiers, expected, external_fields, internal_fields, alliance, timings):
        requested = set(identifiers)
        rows = []
        for offset in range(0, len(identifiers), 400):
            chunk = identifiers[offset:offset + 400]
            placeholders = ",".join("%s" for _ in chunk)
            rows.extend(_timed(timings, "product_sql_ms", client.query,
                f"SELECT commodity_id, seller_uid, state, commodity_state, commodity_price{external_fields} "
                f"FROM {EXTERNAL_VIEW} "
                f"WHERE commodity_id IN ({placeholders}) UNION ALL "
                f"SELECT c.commodity_id, c.seller_uid, c.state, s.commodity_state, c.commodity_price{internal_fields} "
                f"FROM {INTERNAL_INDEX} c JOIN {OWN_UID_TABLE} owner ON owner.uid=c.seller_uid "
                f"LEFT JOIN {STATE_TABLE} s ON s.commodity_id=c.commodity_id AND s.is_latest_by_commodity=1 "
                f"WHERE c.terminal_source=2 AND c.commodity_id IN ({placeholders})", tuple(chunk) * 2))
        by_id = defaultdict(list)
        for row in rows:
            identifier = str(row.get("commodity_id") or "")
            if identifier not in requested:
                raise IntegrationUnavailable("商品或卖家身份无法唯一核实，无法生成商品集")
            by_id[identifier].append(row)
        sellers, listings, rejected = {}, [], {}
        for identifier in identifiers:
            matches = by_id[identifier]
            if len(matches) != 1:
                rejected[identifier] = "商品不存在或已不在在架目录，无法生成商品集" if not matches else "商品或卖家身份无法唯一核实，无法生成商品集"
                continue
            row = matches[0]
            seller = str(row.get("seller_uid") or "").strip()
            if not seller:
                rejected[identifier] = "商品或卖家身份无法唯一核实，无法生成商品集"
                continue
            if str(row.get("state")) != "1" or str(row.get("commodity_state")) != "1":
                rejected[identifier] = "商品已下架或在架状态无法核实，无法生成商品集"
                continue
            if expected:
                try:
                    self._check_selection(row, expected[identifier])
                except IntegrationUnavailable as error:
                    rejected[identifier] = str(error)
                    continue
            if alliance:
                created = str(row.get("create_time") or "")
                if not created or created != expected.get(identifier, {}).get("commodity_created_at"):
                    rejected[identifier] = "商品发布时间已变化或无法核实，无法生成商品集"
                    continue
                listings.append({"id": identifier, "seller_uid": seller, "create_time": created})
            sellers[identifier] = seller
        if rejected and (not alliance or not sellers):
            raise ListingSelectionChanged(rejected)
        uids = sorted(set(sellers.values()))
        if alliance:
            directory = _timed(timings, "member_sql_ms", trade_groups, client)
            live = _timed(timings, "member_sql_ms", listing_membership, client, listings, directory)
            for identifier, seller in sellers.items():
                entry = live.get(identifier, {})
                if (str(entry.get("uid")) != seller or entry.get("active_flag") != 1 or entry.get("left_time") is not None
                        or any(entry.get(field) != expected[identifier].get("seller_" + field)
                               for field in ("group_id", "group_name", "group_binding"))):
                    rejected[identifier] = "商品发布群或卖家当前资格无法核实，无法生成商品集"
            if rejected:
                raise ListingSelectionChanged(rejected)
            members = live.values()
        else:
            uid_placeholders = ",".join("%s" for _ in uids)
            members = client.query(
                f"SELECT m.uid, g.group_id AS group_id, g.group_name AS group_name "
                f"FROM {MEMBER_TABLE} m "
                f"LEFT JOIN {GROUP_TABLE} g ON g.group_id = COALESCE(m.active_group_id, m.group_id) "
                f"WHERE m.uid IN ({uid_placeholders}) AND m.active_flag=1 AND m.state=1 AND g.state=1 "
                "AND m.left_time IS NULL", tuple(uids))
        if {str(row.get("uid")) for row in members} != set(uids):
            raise IntegrationUnavailable("卖家当前不在任何有效联盟群，无法生成商品集")
        groups = {(str(row.get("active_group_id") or row.get("group_id") or ""), str(row.get("group_name") or ""))
                  for row in members}
        if len(groups) != 1:
            raise IntegrationUnavailable("商品分属多个联盟群，无法合并为一个商品集")
        group_id, group_name = groups.pop()
        if not group_id.strip():
            raise IntegrationUnavailable("卖家所属联盟群已变更或无法核实，无法生成商品集")
        return {"group_id": group_id, "group_name": group_name}

    def verify_product_link(self, product_ids, *, expected_items=None, timings=None):
        """Check the live alliance selection without creating a collection or issuing a link."""
        return self._collection_group(product_ids, expected_items, alliance=True, timings=timings)

    def product_link(self, product_ids, viewer_id, *, expected_items=None, collection_id=None,
                     on_created=None, request_key=None, timings=None):
        if self.shortlink is None:
            raise IntegrationUnavailable("Doris 货源核对不生成自动外发入口，链接需人工或正式接口提供")
        if expected_items is None:
            group = self._collection_group(product_ids)
        else:
            group = self._collection_group(product_ids, expected_items, alliance=True, timings=timings)
        if collection_id is None:
            identifiers = [str(identifier) for identifier in product_ids]
            timestamp = datetime.fromtimestamp(self.clock()).strftime("%m-%d %H:%M")
            name = f"{group['group_name'] or '联盟'}-商品集-{timestamp}"
            options = {"request_key": request_key} if request_key is not None else {}
            created = _timed(timings, "collection_create_ms", self.shortlink.collection_create,
                             group["group_id"], identifiers, name=name, **options)
            count = created.get("selected_item_count")
            if count is not None and str(count) != str(len(identifiers)):
                if expected_items is not None and len(identifiers) > 1:
                    self.verify_product_link(identifiers, expected_items=expected_items, timings=timings)
                raise IntegrationUnavailable("商品集数量与推荐清单不一致")
            collection_id = created["collection_id"]
            if on_created is not None:
                on_created(collection_id)
        return _timed(timings, "shortlink_ms", self.shortlink.collection_link, collection_id)

    def repair_pairings(self, group_id, *, limit=None):
        try:
            self.bridge.refresh_members()
        except IntegrationUnavailable:
            pass
        return self.bridge.repair(group_id, limit=limit)
