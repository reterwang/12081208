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

import math
import re
from datetime import datetime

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

    def _collection_group(self, commodity_ids):
        """Map commodity ids to their sellers' single active alliance group."""
        placeholders = ",".join("%s" for _ in commodity_ids)
        external = self.client.query(
            f"SELECT commodity_id, seller_uid, state FROM {EXTERNAL_VIEW} "
            f"WHERE commodity_id IN ({placeholders})", tuple(commodity_ids))
        sellers = {}
        states = {}
        for row in external:
            sellers.setdefault(str(row["commodity_id"]), str(row["seller_uid"]))
            states.setdefault(str(row["commodity_id"]), row.get("state"))
        missing = [identifier for identifier in commodity_ids if identifier not in sellers]
        if missing:
            missing_placeholders = ",".join("%s" for _ in missing)
            internal = self.client.query(
                f"SELECT c.commodity_id AS commodity_id, c.seller_uid AS seller_uid, c.state AS state "
                f"FROM {INTERNAL_INDEX} c WHERE c.terminal_source=2 "
                f"AND c.commodity_id IN ({missing_placeholders})", tuple(missing))
            for row in internal:
                sellers.setdefault(str(row["commodity_id"]), str(row["seller_uid"]))
                states.setdefault(str(row["commodity_id"]), row.get("state"))
        missing = [identifier for identifier in commodity_ids if identifier not in sellers]
        if missing:
            raise IntegrationUnavailable("商品不存在或已不在在架目录，无法生成商品集")
        offshelf = [identifier for identifier in commodity_ids
                    if states.get(identifier) is not None and states.get(identifier) not in (1, "1")]
        if offshelf:
            raise IntegrationUnavailable("商品已下架或未上架，无法生成商品集")
        uids = sorted(set(sellers.values()))
        uid_placeholders = ",".join("%s" for _ in uids)
        members = self.client.query(
            f"SELECT m.uid, g.group_id AS group_id, g.group_name AS group_name "
            f"FROM {MEMBER_TABLE} m "
            f"LEFT JOIN {GROUP_TABLE} g ON g.group_id = COALESCE(m.active_group_id, m.group_id) "
            f"WHERE m.uid IN ({uid_placeholders}) AND m.active_flag=1 AND m.state=1 AND g.state=1 "
            f"ORDER BY m.joined_time DESC", tuple(uids))
        groups = {}
        for row in members:
            groups.setdefault(str(row["uid"]), {"group_id": str(row["group_id"]),
                                                "group_name": str(row.get("group_name") or "")})
        ungrouped = [uid for uid in uids if uid not in groups]
        if ungrouped:
            raise IntegrationUnavailable("卖家当前不在任何有效联盟群，无法生成商品集")
        if len({(group["group_id"], group["group_name"]) for group in groups.values()}) != 1:
            raise IntegrationUnavailable("商品分属多个联盟群，无法合并为一个商品集")
        return groups[uids[0]]

    def product_link(self, product_ids, viewer_id):
        if self.shortlink is None:
            raise IntegrationUnavailable("Doris 货源核对不生成自动外发入口，链接需人工或正式接口提供")
        if not isinstance(product_ids, list) or not product_ids or len(set(product_ids)) != len(product_ids):
            raise ValueError("product links require unique product identities")
        identifiers = [str(identifier) for identifier in product_ids]
        group = self._collection_group(identifiers)
        timestamp = datetime.fromtimestamp(self.clock()).strftime("%m-%d %H:%M")
        name = f"{group['group_name'] or '联盟'}-商品集-{timestamp}"
        created = self.shortlink.collection_create(group["group_id"], identifiers, name=name)
        return self.shortlink.collection_link(created["collection_id"])

    def repair_pairings(self, group_id, *, limit=None):
        try:
            self.bridge.refresh_members()
        except IntegrationUnavailable:
            pass
        return self.bridge.repair(group_id, limit=limit)
