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
from datetime import datetime
from decimal import Decimal, InvalidOperation

import pymysql

from .alliance_specs import QILIN_GROUP_NAME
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


def _seller_period(entries):
    periods = {}
    for entry in entries:
        group_id = entry.get("active_group_id") or entry.get("group_id")
        periods.setdefault(group_id, []).append(entry)
    latest = []
    for history in periods.values():
        current = max(history, key=lambda entry: str(entry.get("joined_time") or ""))
        if len(history) > 1 and (not all(entry.get("joined_time") for entry in history)
                                 or sum(entry["joined_time"] == current["joined_time"] for entry in history) > 1):
            if any(entry.get("group_name") == QILIN_GROUP_NAME for entry in history):
                return {}
            continue
        latest.append(current)
    possible = [entry for entry in latest if entry.get("group_name") == QILIN_GROUP_NAME
                and entry.get("left_time") is None and entry.get("active_flag") != 0 and entry.get("group_state") != 0]
    if possible:
        return possible[0] if len(possible) == 1 else {}
    return max(latest, key=lambda entry: str(entry.get("joined_time") or ""), default={})


def seller_membership(client, uids):
    """Resolve the latest period per group before filtering out departures, for both export and dispatch."""
    membership = {}
    for offset in range(0, len(uids), 500):
        chunk = uids[offset:offset + 500]
        placeholders = ",".join("%s" for _ in chunk)
        result = client.query(
            "SELECT m.uid, m.group_id, m.active_group_id, "
            "CASE WHEN m.state=1 AND m.left_time IS NULL THEN m.active_flag "
            "WHEN m.state IS NULL THEN NULL ELSE 0 END AS active_flag, "
            "m.join_type, m.joined_time, m.left_time, g.group_name, g.state AS group_state "
            f"FROM {MEMBER_TABLE} m "
            f"LEFT JOIN {GROUP_TABLE} g ON g.group_id = COALESCE(m.active_group_id, m.group_id) "
            f"WHERE m.uid IN ({placeholders})", tuple(chunk))
        grouped = {}
        for entry in result:
            grouped.setdefault(str(entry["uid"]), []).append(entry)
        for uid, entries in grouped.items():
            membership[uid] = _seller_period(entries)
    return membership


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

    def query(self, sql, params=()):
        try:
            with self.connect(**self.config, charset="utf8mb4", autocommit=True,
                              connect_timeout=10, read_timeout=30) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(sql, params)
                    rows = cursor.fetchall()
        except (OSError, pymysql.MySQLError, TypeError, ValueError) as error:
            raise IntegrationUnavailable("Doris supply query failed") from error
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

    def _collection_group(self, product_ids, expected_items=None, *, alliance=False, member_snapshot=None,
                          timings=None):
        """Require one current listing per item and a single active group for all sellers."""
        if (not isinstance(product_ids, list) or not product_ids
                or any(type(item) not in (int, str) or not str(item).strip() for item in product_ids)):
            raise ValueError("product links require unique product identities")
        identifiers = [str(item) for item in product_ids]
        if len(set(identifiers)) != len(identifiers):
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
        placeholders = ",".join("%s" for _ in identifiers)
        rows = _timed(timings, "product_sql_ms", self.client.query,
            f"SELECT commodity_id, seller_uid, state, commodity_state, commodity_price{external_fields} "
            f"FROM {EXTERNAL_VIEW} "
            f"WHERE commodity_id IN ({placeholders}) UNION ALL "
            f"SELECT c.commodity_id, c.seller_uid, c.state, s.commodity_state, c.commodity_price{internal_fields} "
            f"FROM {INTERNAL_INDEX} c JOIN {OWN_UID_TABLE} owner ON owner.uid=c.seller_uid "
            f"LEFT JOIN {STATE_TABLE} s ON s.commodity_id=c.commodity_id AND s.is_latest_by_commodity=1 "
            f"WHERE c.terminal_source=2 AND c.commodity_id IN ({placeholders})", tuple(identifiers) * 2)
        sellers = {}
        for row in rows:
            identifier = str(row.get("commodity_id") or "")
            seller = str(row.get("seller_uid") or "").strip()
            if identifier not in identifiers or identifier in sellers or not seller:
                raise IntegrationUnavailable("商品或卖家身份无法唯一核实，无法生成商品集")
            if str(row.get("state")) != "1" or str(row.get("commodity_state")) != "1":
                raise IntegrationUnavailable("商品已下架或在架状态无法核实，无法生成商品集")
            if expected:
                self._check_selection(row, expected[identifier])
            sellers[identifier] = seller
        if len(sellers) != len(identifiers):
            raise IntegrationUnavailable("商品不存在或已不在在架目录，无法生成商品集")
        uids = sorted(set(sellers.values()))
        if alliance:
            members = member_snapshot(sellers) if member_snapshot and expected else None
            if timings is not None:
                timings["member_snapshot_hit"] = int(members is not None)
                timings.setdefault("member_sql_ms", 0)
            if members is None:
                live = _timed(timings, "member_sql_ms", seller_membership, self.client, uids)
                members = [entry for entry in live.values()
                           if entry.get("group_name") == QILIN_GROUP_NAME and entry.get("active_flag") == 1
                           and entry.get("group_state") == 1 and entry.get("left_time") is None]
        else:
            uid_placeholders = ",".join("%s" for _ in uids)
            members = self.client.query(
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
        if (not group_id.strip() or alliance and group_name != QILIN_GROUP_NAME
                or any("seller_group_id" in item and str(item["seller_group_id"]) != group_id
                       for item in expected.values())):
            raise IntegrationUnavailable("卖家所属联盟群已变更或无法核实，无法生成商品集")
        return {"group_id": group_id, "group_name": group_name}

    def verify_product_link(self, product_ids, *, expected_items=None, timings=None):
        """Check the live alliance selection without creating a collection or issuing a link."""
        return self._collection_group(product_ids, expected_items, alliance=True, timings=timings)

    def product_link(self, product_ids, viewer_id, *, expected_items=None, collection_id=None,
                     on_created=None, request_key=None, member_snapshot=None, timings=None):
        if self.shortlink is None:
            raise IntegrationUnavailable("Doris 货源核对不生成自动外发入口，链接需人工或正式接口提供")
        if expected_items is None:
            group = self._collection_group(product_ids)
        else:
            group = self._collection_group(product_ids, expected_items, alliance=True, timings=timings,
                                           member_snapshot=member_snapshot if collection_id is None else None)
        if collection_id is None:
            identifiers = [str(identifier) for identifier in product_ids]
            timestamp = datetime.fromtimestamp(self.clock()).strftime("%m-%d %H:%M")
            name = f"{group['group_name'] or '联盟'}-商品集-{timestamp}"
            options = {"request_key": request_key} if request_key is not None else {}
            created = _timed(timings, "collection_create_ms", self.shortlink.collection_create,
                             group["group_id"], identifiers, name=name, **options)
            count = created.get("selected_item_count")
            if count is not None and str(count) != str(len(identifiers)):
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
