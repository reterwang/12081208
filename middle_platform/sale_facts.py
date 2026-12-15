"""Look up payment evidence for source-bound product slots without changing inventory."""

import re
from collections import defaultdict
from datetime import datetime

from .doris_supply import INTERNAL_INDEX, STATE_TABLE
from .wecom_group_rules import BEIJING


SINGLE_LINK = re.compile(r"#小程序://侠客汇/[a-zA-Z0-9_-]+")
BATCH_SIZE = 500


def _identifier(value):
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and value.strip() == value and value != "0" and value.isprintable():
        return value
    return ""


def _integer(value):
    if type(value) is int or isinstance(value, str) and re.fullmatch(r"[0-9]{1,16}", value):
        return int(value)
    return None


def _paid_at(value):
    # Doris DATETIME has no UTC offset and represents Beijing wall time.
    seconds = _integer(value)
    if seconds is not None:
        if 10**12 <= seconds < 10**13:
            seconds //= 1000
        return seconds if 0 < seconds < 10**10 else None
    if isinstance(value, str) and re.match(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d", value):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime) and value.year >= 1970:
        if value.tzinfo is None:
            value = value.replace(tzinfo=BEIJING)
        return int(value.timestamp())
    return None


def _order(row):
    return {"order_id": _identifier(row.get("order_id")), "seller_uid": _identifier(row.get("seller_uid")),
            "state": _integer(row.get("state")), "order_status": _integer(row.get("order_status")),
            "middle_ground_order_status": _integer(row.get("middle_ground_order_status")),
            "order_pay_time": _paid_at(row.get("order_pay_time"))}


class DorisSaleReader:
    """Resolve each full link, then query each distinct commodity once per pass."""

    def __init__(self, client, bridge):
        self.client = client
        self.bridge = bridge

    def _read(self, fields, table, key, values):
        values = list(dict.fromkeys(values))
        grouped = defaultdict(list)
        for offset in range(0, len(values), BATCH_SIZE):
            batch = tuple(values[offset:offset + BATCH_SIZE])
            placeholders = ','.join(['%s'] * len(batch))
            sql = f"SELECT {key}, {fields} FROM {table} WHERE {key} IN ({placeholders})"
            # Compare string identities again locally, independent of SQL collation.
            selected = set(batch)
            rows = self.client.query(sql, batch)
            if not isinstance(rows, (list, tuple)):
                raise ValueError("incomplete Doris response")
            for row in rows:
                identity = _identifier(row[key])
                if not identity:
                    raise ValueError("missing query key")
                if identity in selected:
                    grouped[identity].append(row)
        return grouped

    def _seller(self, sender, group):
        try:
            paired = self.bridge.resolve(sender, group)
            if not paired or paired.get("sender_id", sender) != sender:
                return ""
            return _identifier(paired.get("doris_uid"))
        except Exception:
            return ""

    def __call__(self, posts):
        results = {}
        sellers = {}
        by_link = defaultdict(list)
        for post in posts:
            fact = {"commodity_id": "", "seller_uid": "", "commodity_title": "", "commodity_state": None,
                    "orders": [], "reason": ""}
            results[post["event_id"]] = fact
            link = post.get("short_link")
            if not isinstance(link, str) or not SINGLE_LINK.fullmatch(link):
                fact["reason"] = "缺少完整侠客汇单品短链"
                continue
            identity = (post.get("sender_id"), post.get("group_id"))
            if not all(_identifier(key) for key in (*identity, post.get("merchant_id"))):
                fact["reason"] = "发帖商户身份缺失"
                continue
            if identity not in sellers:
                sellers[identity] = self._seller(*identity)
            if not sellers[identity]:
                fact["reason"] = "发帖商户桥接未核实"
                continue
            fact["seller_uid"] = sellers[identity]
            by_link[link].append(fact)
        stage = "短链"
        try:
            links = self._read("object_type, object_id", "hero_user_wx_short_link", "wx_link", by_link)
            by_id = defaultdict(list)
            for link, facts in by_link.items():
                entries = {(row.get("object_type"), _identifier(row.get("object_id"))) for row in links[link]}
                if len(entries) != 1:
                    for fact in facts:
                        fact["reason"] = "短链指向冲突" if entries else "未查到完全匹配的短链"
                    continue
                kind, identifier = entries.pop()
                if kind != "COMMODITY" or not identifier:
                    for fact in facts:
                        fact["reason"] = "短链未指向有效单品"
                    continue
                by_id[identifier].extend(facts)
            stage = "商品索引"
            products = self._read("seller_uid, commodity_title", INTERNAL_INDEX, "commodity_id", by_id)
            verified = defaultdict(list)
            for identifier, facts in by_id.items():
                entries = {(_identifier(row.get("seller_uid")), row.get("commodity_title"))
                           for row in products[identifier]}
                for fact in facts:
                    if len(entries) != 1:
                        fact["reason"] = "商品索引冲突" if entries else "商品索引缺失"
                        continue
                    seller, title = next(iter(entries))
                    if seller != fact["seller_uid"]:
                        fact["reason"] = "商品卖家与发帖商户不符"
                        continue
                    fact.update(commodity_id=identifier, commodity_title=title or "")
                    verified[identifier].append(fact)
            stage = "商品状态"
            states = self._read("commodity_state, is_latest_by_commodity", STATE_TABLE, "commodity_id", verified)
            for identifier, facts in verified.items():
                rows = states[identifier]
                latest = {_integer(row.get("commodity_state")) for row in rows
                          if _integer(row.get("is_latest_by_commodity")) == 1}
                state = 1 if not rows else None
                if len(latest) == 1:
                    state = latest.pop()
                for fact in facts:
                    fact["commodity_state"] = state
                    if state is None:
                        fact["reason"] = "最新商品状态缺失或冲突"
            stage = "订单"
            orders = self._read("order_id, seller_uid, state, order_status, order_pay_time, middle_ground_order_status",
                                "hero_commodity_order", "commodity_id", verified)
            seen = {}
            conflicts = set()
            for identifier, rows in orders.items():
                for row in rows:
                    order = _order(row)
                    key = order["order_id"]
                    owner, previous = seen.setdefault(key, (identifier, order))
                    if not key or owner != identifier or any(previous[field] != order[field] for field in
                                                             ("seller_uid", "state", "order_status", "order_pay_time")):
                        conflicts.update((owner, identifier))
                    elif previous["middle_ground_order_status"] != order["middle_ground_order_status"]:
                        # Conflicting reconciliation data cannot override payment evidence.
                        previous["middle_ground_order_status"] = None
            for identifier in conflicts:
                for fact in verified[identifier]:
                    fact["reason"] = "订单标识缺失或记录冲突"
            for identifier, order in seen.values():
                for fact in verified[identifier]:
                    if not fact["reason"]:
                        fact["orders"].append(order)
        except Exception:
            for fact in results.values():
                if not fact["reason"]:
                    fact.update(reason=f"{stage}查询异常，待重新核实", orders=[])
        return results
