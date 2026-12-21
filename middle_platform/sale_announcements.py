"""Trade-group sale announcements, with order-level reservations and native receipts."""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime
from itertools import chain
from pathlib import Path

from .group_product_posts import GroupProductPosts
from .inbound import extract_source_links, is_wecom_recovery
from .sale_copy import compose_sale, sale_sku
from .sale_facts import LINK_NOT_FOUND, SINGLE_LINK
from .wecom_group_outbound import WeComGroupOutbound, outbound_key
from .wecom_group_rules import BEIJING, _coordinates, _minutes, route_key


POST = "sale_announcement_post"
ORDER = "sale_announcement_order"
ACTION = "sale_announcement_action"
PAID = {20, 30, 40, 41, 50, 60, 90, 91}
CLOSED = {190, 191, 200, 210}
REJECTED_LINKS = {"短链未指向有效单品", "短链指向冲突", "商品卖家与发帖商户不符"}


def _try_claim(file):
    # The handle is scoped to one database and route. Closing it (including on
    # process exit) releases the claim, regardless of the business clock.
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        return False
    return True


def _day(at):
    return datetime.fromtimestamp(at, BEIJING).date()


def _within_hours(window, at):
    local = datetime.fromtimestamp(at, BEIJING)
    return _minutes(window["work_start"]) <= local.hour * 60 + local.minute < _minutes(window["work_end"], end=True)


def has_sale_link(event):
    return (GroupProductPosts.original_posting(event) is not None
            and any(SINGLE_LINK.fullmatch(link) for link in extract_source_links(event["content"].get("text", ""))))


class SaleAnnouncements:
    def __init__(self, trade, sale_reader=None):
        self.trade = trade
        self.store = trade.store
        self.clock = trade.clock
        self.reader = sale_reader
        self.outbound = WeComGroupOutbound(self.store, self.clock, source_current=trade.wecom_source_current,
                                           transaction_context=trade._catalog_transaction)

    def capture(self, original, event, activation):
        # Called in the existing product-post transaction, before candidate deduplication.
        route = _coordinates(event)
        settings = self.trade.sale_configuration.effective(route)
        if (not settings["enabled"] or settings["activation_id"] != activation
                or original["occurred_at"] < settings["activated_at"]
                or is_wecom_recovery(event) or event["content"].get("wecom_posting", {}).get(
                    "confirmed_duplicate_of_message_id") or self.store.get(POST, original["event_id"])):
            return
        self.store.put(POST, original["event_id"], {
            **original, "route": route, "activation_id": settings["activation_id"],
            "source_text": event["content"]["text"], "commodity_id": "", "commodity_title": "",
            "seller_uid": "", "reason": "待查单品短链",
        }, expected_version=0)

    def _rows(self, kind, route):
        return [row for row in self.store.list(kind) if row["route"] == route]

    def _actions(self, route):
        actions = self._rows(ACTION, route)
        for action in actions:
            # Older quotes only recorded one seller. A shared post can cover multiple sellers.
            action.setdefault("seller_counts", {action["seller_uid"]: action["seller_count"]})
            # The native journal is authoritative, including after a crash during handoff.
            receipt = self.store.get(WeComGroupOutbound.kind, action["action_id"])
            if not receipt:
                continue
            action.update(status=receipt["status"], reason=receipt["reason"], receipt_id=receipt.get("receipt_id"),
                          attempted_at=receipt.get("attempted_at"), delivery="unverified")
            # A native quote may have been durably acknowledged just before a
            # crash prevented the final aggregate receipt from being written.
            if receipt["status"] == "unknown" and receipt.get("steps") == {"quote": "submitted"}:
                action.update(status="submitted", reason="weiling_submitted")
            if receipt.get("steps") == {"quote": "not_sent"}:
                action.update(status="not_sent", reason="企微引用提交前复核未通过")
            if action["status"] == "submitted":
                action["submitted_at"] = receipt["updated_at"]
                same_day = _day(action["created_at"]) == _day(action["submitted_at"])
                action["seller_counts"] = {uid: count + 1 if same_day else 1
                                           for uid, count in action["seller_counts"].items()}
                action["seller_count"] = action["seller_counts"][action["seller_uid"]]
        return actions

    def snapshot(self, route):
        with self.trade._catalog_transaction():
            actions = {action["action_id"]: action for action in self._actions(route)}
            records = self._rows(ORDER, route)
            activation = self.trade.sale_configuration.effective(route).get("activation_id")
            for record in records:
                if record["status"] == "pending" and record["activation_id"] != activation:
                    record.update(status="skipped", reason="该批次成交播报已停用")
                action = actions.get(record["action_id"])
                if action:
                    record.update(status=action["status"], reason=action["reason"])
            return {"posts": self._rows(POST, route), "records": records, "actions": list(actions.values())}

    def run(self):
        routes = self.trade.sale_configuration.active_routes()
        if not routes:
            return
        with self.store.transaction() as connection:
            database = Path(connection.execute("PRAGMA database_list").fetchone()["file"])
        for route in routes:
            name = outbound_key(database.name, route)[:24]
            # Never wait behind a slow channel or hold the trade database across I/O.
            with (database.parent / f".sale-{name}.lock").open("a+b") as claim:
                if not _try_claim(claim):
                    continue
                settings = self.trade.sale_configuration.effective(route)
                if not settings["enabled"]:
                    continue
                posts = [post for post in self._rows(POST, route) if post["activation_id"] == settings["activation_id"]]
                tracking = settings["tracking_hours"] * 3600
                active = [post for post in posts if post.get("finished_at", 0) < post["occurred_at"] + tracking]
                if active:
                    self._poll(route, settings, posts, active)

    def _read(self, posts):
        if self.reader is None:
            return {post["event_id"]: {"reason": "成交查询未接入"} for post in posts}
        try:
            facts = self.reader(posts)
            if isinstance(facts, dict):
                return facts
        except Exception:
            pass
        return {post["event_id"]: {"reason": "成交查询异常，待重新核实"} for post in posts}

    @staticmethod
    def _gap(post, fact):
        if not isinstance(fact, dict):
            return "单品查询覆盖不完整"
        if fact.get("reason"):
            return fact["reason"]
        if not all(isinstance(fact.get(field), str) and fact[field].strip() for field in ("commodity_id", "seller_uid")):
            return "待核实商品及平台卖家"
        if (type(fact.get("commodity_state")) is not int or not isinstance(fact.get("orders"), list)
                or any(not isinstance(order, dict) or not isinstance(order.get("order_id"), str)
                       or not order["order_id"].strip() for order in fact["orders"])):
            return "商品或订单信息不完整"
        if any(post.get(field) and fact[field] != post[field] for field in ("commodity_id", "seller_uid")):
            return "短链商品或卖家映射已变化"
        return ""

    def _unprocessed_posts(self, route, settings, posts):
        # Recognition can finish while the order lookup is in flight. Read the
        # newly captured slots and batches together so a repost cannot fall
        # between the two snapshots and cause a quote against an older message.
        seen = {post["source_event_id"] for post in posts}
        pending = defaultdict(list)
        activation = settings["activation_id"]
        with self.trade._catalog_transaction():
            for post in self._rows(POST, route):
                if (post["activation_id"] == activation and post["source_event_id"] not in seen
                        and SINGLE_LINK.fullmatch(post["short_link"] or "")):
                    pending[post["short_link"]].append((post["sender_id"], post["occurred_at"], post["source_event_id"]))
            for batch in self.store.list("batch"):
                if batch["state"] not in {"waiting", "processing"} or batch.get("corrected_by"):
                    continue
                for event in batch["events"]:
                    event_id = event["event_id"]
                    if (event_id in seen or batch.get("sale_activations", {}).get(event_id) != activation
                            or event["occurred_at"] < settings["activated_at"]):
                        continue
                    posting = self.trade.group_product_posts._original(event, batch["id"], route)
                    if posting is None or posting.get("confirmed_duplicate_of_message_id"):
                        continue
                    for link in extract_source_links(event["content"].get("text", "")):
                        if SINGLE_LINK.fullmatch(link):
                            pending[link].append((event["sender_id"], event["occurred_at"], event_id))
        return pending

    @staticmethod
    def _index_sources(pending, products):
        unresolved = defaultdict(list)
        for link, sources in pending.items():
            product = products.get(link)
            if product == "":  # Explicitly rejected by the link lookup.
                continue
            for sender, at, source in sources:
                # Unsynced or newly arrived links may refer to any member's product.
                if link not in products:
                    key = None
                elif product:
                    key = ("product", product)
                else:  # Repeated miss or a reader without a link lookup.
                    key = sender
                unresolved[key].append((at, source))
        return unresolved

    @staticmethod
    def _waiting_for_source(unprocessed, post, first, paid, tracking):
        sources = chain(unprocessed.get(None, ()), unprocessed.get(post["sender_id"], ()),
                        unprocessed.get(("product", post["commodity_id"]), ()))
        return any(
            0 < paid - at <= tracking
            and source not in (first["source_event_id"], post["source_event_id"])
            and (at <= first["occurred_at"] or at >= post["occurred_at"])
            for at, source in sources
        )

    def _unresolved_sources(self, route, settings, posts, active, facts, previous):
        pending = self._unprocessed_posts(route, settings, posts)
        products = {post["short_link"]: post["commodity_id"] for post in posts if post["commodity_id"]}
        unknown = pending.keys() - products.keys()
        for post in active:
            link = post["short_link"]
            if post["commodity_id"] or not SINGLE_LINK.fullmatch(link or ""):
                continue
            unknown.discard(link)  # Already queried in this pass.
            if post["reason"] in REJECTED_LINKS:
                products.setdefault(link, "")
                continue
            fact = facts.get(post["event_id"])
            if isinstance(fact, dict) and fact.get("commodity_id"):
                products.setdefault(link, fact["commodity_id"])
            elif post["reason"] == LINK_NOT_FOUND and previous[post["event_id"]]["reason"] == LINK_NOT_FOUND:
                # After two successful lookups with no match, keep tracking this
                # member's link without holding up every other member's sales.
                products.setdefault(link, None)
            pending[link].append((post["sender_id"], post["occurred_at"], post["source_event_id"]))
        # Other members may share the same product using different short links.
        # Look up just the targets, outside the reservation transaction.
        resolve = getattr(self.reader, "link_targets", None)
        if unknown and resolve:
            try:
                targets = resolve(unknown)
            except Exception:
                targets = {}
            products.update({link: target for link, (target, reason) in targets.items()
                             if target or reason in REJECTED_LINKS})
        else:
            products.update(dict.fromkeys(unknown))
        return self._index_sources(pending, products), products

    def _poll(self, route, settings, posts, active):
        checked = self.clock()
        facts = self._read(active)
        orders = {}
        previous = {post["event_id"]: post.copy() for post in active}
        for post in active:
            fact = facts.get(post["event_id"])
            gap = self._gap(post, fact)
            post.update(reason=gap, verified=not gap)
            if gap:
                continue
            post.update(commodity_id=fact["commodity_id"], commodity_title=fact.get("commodity_title") or "",
                        seller_uid=fact["seller_uid"], commodity_state=fact["commodity_state"])
            if not fact["orders"]:
                post["reason"] = "待核实已售商品的支付订单" if fact["commodity_state"] in (2, 3) else "暂无支付订单"
            for order in fact["orders"]:
                orders[order["order_id"]] = ((post["commodity_id"], post["seller_uid"]), order)

        # Keep every previously proven link in the timeline. Only the chosen
        # quote target must have a current, successful lookup.
        by_product = defaultdict(list)
        for post in sorted(posts, key=lambda p: (p["occurred_at"], p["created_at"], p["source_event_id"], -p["slot_index"])):
            if post["commodity_id"] and post["seller_uid"]:
                by_product[post["commodity_id"], post["seller_uid"]].append(post)
        records = []
        unprocessed = None
        products = {}
        confirmed, pending = set(), set()
        previous_orders = {row["order_id"]: row for row in self._rows(ORDER, route)}
        for order_id, (product, order) in orders.items():
            prior = previous_orders.get(order_id)
            if prior and (prior["status"] != "pending" or prior["activation_id"] != settings["activation_id"]):
                if prior["confirmed"]:
                    confirmed.add(product)
                continue
            status = order.get("order_status")
            if unprocessed is None and type(status) is int and status in PAID:
                unprocessed, products = self._unresolved_sources(route, settings, posts, active, facts, previous)
            record = self._evaluate(route, settings, by_product[product], order, prior, unprocessed or {})
            if record["status"] == "pending" and not record["eligible"]:
                pending.add(product)
            elif record["confirmed"]:
                confirmed.add(product)
            records.append({**record, "id": outbound_key(ORDER, route, order_id)})
        # A missing query result does not erase the initial discovery or keep a
        # pending order open forever. Only fresh evidence can make it eligible.
        for order_id, prior in previous_orders.items():
            if (order_id not in orders and prior["status"] == "pending"
                    and prior["activation_id"] == settings["activation_id"]):
                records.append(prior.copy())
                pending.add((prior["commodity_id"], prior["seller_uid"]))
        # A successful query can still lag the payment. Poll unresolved products
        # until even the last possible on-time payment would be stale.
        settled = confirmed - pending
        for post in active:
            deadline = post["occurred_at"] + settings["tracking_hours"] * 3600
            resolved = post["verified"] and (post["commodity_id"], post["seller_uid"]) in settled
            if checked >= deadline and (resolved or checked >= deadline + settings["freshness_minutes"] * 60):
                post["finished_at"] = checked
        for record in records:
            if record["status"] != "pending" or record["eligible"]:
                continue
            if record["discovered_at"] is not None and checked - record["paid_at"] > settings["freshness_minutes"] * 60:
                record.update(status="skipped", reason="订单待核实期间已过播报有效期")
            elif all(post.get("finished_at") for post in by_product[record["commodity_id"], record["seller_uid"]]):
                record.update(status="skipped", reason="成交跟踪期已结束，订单未能核实")
        slots = {post["event_id"]: post for post in posts}
        selected, action = self._plan(route, settings, records, slots)
        with self.trade._catalog_transaction():
            # A pre-payment message may arrive out of order while composing or
            # rechecking the payment. Check again atomically with reservation.
            if action and action["status"] == "unknown":
                late = self._index_sources(self._unprocessed_posts(route, settings, posts), products)
                tracking = settings["tracking_hours"] * 3600
                for row in selected:
                    post = slots[row["event_id"]]
                    first = by_product[row["commodity_id"], row["seller_uid"]][0]
                    if self._waiting_for_source(late, post, first, row["paid_at"], tracking):
                        self._defer(selected, slots, "支付前的商品帖延迟到达，待重新核实")
                        action = None
                        break
            for post in active:
                if post != previous[post["event_id"]]:
                    self.store.put(POST, post["event_id"], post)
            if action:
                if self.trade.sale_configuration.effective(route) != settings:
                    action.update(status="not_sent", reason="成交播报已停用、群绑定或配置已变化")
                action = self.store.put(ACTION, action["action_id"], action, expected_version=0)
                for record in selected:
                    record.update(action_id=action["action_id"], status=action["status"], reason=action["reason"])
            for record in records:
                prior = previous_orders.get(record["order_id"])
                if prior is None or any(prior.get(field) != value for field, value in record.items()):
                    self.store.put(ORDER, record["id"], record)
        if action and action["status"] == "unknown":
            self._dispatch(route, settings, action, selected, slots[selected[0]["event_id"]])

    def _plan(self, route, settings, records, slots):
        if not any(record["eligible"] for record in records):
            return [], None
        with self.store.transaction():
            submitted = [a for a in self._actions(route) if a["status"] == "submitted"]
        selection_day = _day(self.clock())
        selected = self._select(records, submitted, settings)
        if not selected:
            return [], None
        number = len(submitted) + 1
        action = self._compose(route, settings, selected, slots, number)
        if _day(self.clock()) != selection_day:
            # Recheck daily quotas and seller counts if composition crossed midnight.
            for record in records:
                if record["eligible"]:
                    record.update(rate_limited=False, status="pending", reason="")
            selection_day = _day(self.clock())
            selected = self._select(records, submitted, settings)
            if not selected:
                return [], None
            action = self._compose(route, settings, selected, slots, number)

        check = self._check_payment(selected, slots)
        if _day(self.clock()) != selection_day:
            action.update(status="not_sent", reason="复核时已跨日，原文案和额度需重新核实")
        elif check == "changed":
            action.update(status="not_sent", reason="提交前单品或支付订单复核未通过")
        elif check == "incomplete":
            reason = self._gate(route, settings, slots[selected[0]["event_id"]], selected)
            if reason:
                action.update(status="not_sent", reason=reason)
            else:
                # A read outage before reservation has no delivery ambiguity.
                # Keep even a last-minute payment pollable while still fresh.
                self._defer(selected, slots, "提交前支付复核数据不完整，待重新核实")
                return [], None
        return selected, action

    @staticmethod
    def _defer(selected, slots, reason):
        for record in selected:
            record.update(eligible=False, reason=reason)
            slots[record["event_id"]].pop("finished_at", None)

    def _evaluate(self, route, settings, history, order, prior, unprocessed):
        now = self.clock()
        paid = order.get("order_pay_time")
        if type(paid) is not int or paid <= 0:
            paid = None
        before = [post for post in history if paid and post["occurred_at"] < paid]
        post = (before or history)[-1]
        record = {field: post[field] for field in ("event_id", "source_event_id", "message_id", "merchant_id",
                                                       "commodity_id", "seller_uid", "route", "activation_id")}
        record.update(order_id=order["order_id"], paid_at=paid, order_status=order.get("order_status"),
                      middle_ground_order_status=order.get("middle_ground_order_status"),
                      discovered_at=None, elapsed_seconds=None, confirmed=False, eligible=False,
                      rate_limited=False, status="pending", reason="", action_id="")
        status = order.get("order_status")
        if order.get("seller_uid") != post["seller_uid"]:
            record["reason"] = "订单卖家与商品卖家不符"
        elif type(order.get("state")) is not int or order["state"] != 1:
            record["reason"] = "订单记录有效性待核实"
        elif type(status) is not int:
            record["reason"] = "订单状态待核实"
        elif status in CLOSED:
            record.update(status="skipped", reason="订单已取消或关闭")
        elif status == 10:
            record["reason"] = "订单待支付"
        elif status not in PAID:
            record["reason"] = "订单状态待核实"
        elif paid is None or paid > now:
            record["reason"] = "支付时间待核实"
        else:
            tracking = settings["tracking_hours"] * 3600
            waiting = self._waiting_for_source(unprocessed, post, history[0], paid, tracking)
            tracked = bool(before) and paid <= post["occurred_at"] + tracking
            if not tracked and not waiting:
                reason = "支付已超出成交跟踪期" if before else "支付未发生在有效发帖之后"
                record.update(status="skipped", reason=reason)
                return record
            # A pending repost may itself extend the tracking window. Preserve
            # discovery across cycles without counting a sale until it qualifies.
            discovered = prior.get("discovered_at") if prior and prior["paid_at"] == paid else None
            record.update(confirmed=tracked, discovered_at=discovered or now,
                          elapsed_seconds=paid - history[0]["occurred_at"] if tracked and not waiting else None)
            reason = self._gate(route, settings, post, [record])
            if reason:
                record.update(status="skipped", reason=reason)
            elif waiting:
                record["reason"] = "支付前的商品原帖或短链仍待核实"
            elif not post.get("verified"):
                record["reason"] = "支付前末次原帖待重新核实"
            elif post["slot_count"] > 1 and not sale_sku(post, self.trade):
                record.update(status="skipped", reason="多品帖缺少可核实的商品规格")
            else:
                record["eligible"] = True
        return record

    def _gate(self, route, settings, post, records):
        if self.trade.sale_configuration.effective(route) != settings:
            return "成交播报场景已停用或配置已变化"
        if not self.trade.settings.send_enabled:
            return "系统自动发送未开启"
        if not self.trade.group_whitelist.permit(route, sending=True, purpose="sale_announcement"):
            return "本群成交播报未获授权"
        control = self.trade.workbench_control
        if control is not None and not control.group_allowed(route["group_id"]):
            return "当前群已暂停"
        source = self.store.event_record(post["source_event_id"])
        if not source or source["result"].get("accepted") is not True or source["result"].get("ignored"):
            return "原帖入站凭据缺失"
        event = source["payload"]
        if (_coordinates(event) != route or event.get("event_id") != post["source_event_id"]
                or event.get("conversation_id") != route["group_id"]
                or event.get("content", {}).get("text") != post["source_text"]
                or any(event.get(field) != post[field] for field in ("sender_id", "message_id", "occurred_at"))
                or not self.trade.wecom_source_current(event, sending=True)):
            return "原帖或群绑定已失效"
        try:
            member = self.trade._resolve(post["sender_id"], route["group_id"], event=event)
        except Exception:
            return "发帖商户身份待核实"
        if (member["merchant_id"] != post["merchant_id"] or member.get("member_role") != "merchant"
                or member.get("membership_state") == "left"):
            return "发帖商户身份已变化"
        window = self.trade.group_rules._settings(route_key(route))
        now = self.clock()
        if not all(_within_hours(window, record["paid_at"]) for record in records):
            return "支付时处于非工作时段"
        if not _within_hours(window, now):
            return "播报时处于非工作时段"
        if ((window["work_start"], window["work_end"]) != ("00:00", "24:00")
                and any(_day(record["paid_at"]) != _day(now) for record in records)):
            return "付款后已结束工作时段，次日不补发"
        if any(now - record["paid_at"] > settings["freshness_minutes"] * 60 for record in records):
            return "已过播报有效期"
        return ""

    def _select(self, records, submitted, settings):
        now = self.clock()
        start = datetime.fromtimestamp(now, BEIJING).replace(minute=0, second=0, microsecond=0)
        today = [a for a in submitted if a["submitted_at"] >= start.replace(hour=0).timestamp()]
        group_reason = ""
        if len(today) >= settings["daily_limit"]:
            group_reason = "已达到群每日上限"
        elif sum(a["submitted_at"] >= start.timestamp() for a in today) >= settings["hourly_limit"]:
            group_reason = "已达到群每小时上限"
        elif any(now - a["submitted_at"] < settings["group_interval_minutes"] * 60 for a in submitted):
            group_reason = "未到群播报间隔"
        candidates = []
        for record in records:
            if not record["eligible"]:
                continue
            seller = record["seller_uid"]
            record["seller_count"] = sum(seller in a["seller_counts"] for a in today)
            if group_reason or any(seller in a["seller_counts"] and now - a["submitted_at"] <
                                   settings["seller_interval_minutes"] * 60 for a in submitted):
                record.update(rate_limited=True, status="rate_limited", reason=group_reason or "未到同卖家播报间隔")
            else:
                candidates.append(record)
        if not candidates:
            return []
        winner = min(candidates, key=lambda r: (r["seller_count"], r["elapsed_seconds"], r["paid_at"], r["order_id"]))
        selected = []
        for record in candidates:
            if record["source_event_id"] == winner["source_event_id"]:
                selected.append(record)
            else:
                record.update(rate_limited=True, status="rate_limited", reason="同轮按卖家当日播报次数和成交耗时择优")
        return selected

    def _compose(self, route, settings, selected, slots, number):
        products = {}
        for record in sorted(selected, key=lambda r: (slots[r["event_id"]]["slot_index"], r["paid_at"])):
            post = slots[record["event_id"]]
            products.setdefault(post["commodity_id"], {**post, "elapsed_seconds": record["elapsed_seconds"]})
        copy = compose_sale(self.trade, route, settings, list(products.values()), number)
        first = selected[0]
        orders = sorted(record["order_id"] for record in selected)
        return {"action_id": outbound_key(ACTION, route, orders), "route": route,
                "merchant_id": first["merchant_id"], "seller_uid": first["seller_uid"],
                "message_id": first["message_id"], "source_event_id": first["source_event_id"],
                "order_ids": orders, "commodity_ids": list(products), "number": number,
                "text": copy["text"], "types": copy["types"], "ai": copy.get("ai", False),
                "seller_count": first["seller_count"], "seller_counts": {r["seller_uid"]: r["seller_count"] for r in selected},
                "status": "unknown", "submitted_at": None,
                "attempted_at": None, "receipt_id": None, "reason": "引用已预占，提交结果待核实", "delivery": "unverified"}

    def _check_payment(self, selected, slots):
        targets = {row["event_id"]: slots[row["event_id"]] for row in selected}
        facts = self._read(list(targets.values()))
        for record in selected:
            post = slots[record["event_id"]]
            fact = facts.get(post["event_id"])
            if self._gap(post, fact) or (fact.get("commodity_title") or "") != post["commodity_title"]:
                return "incomplete"
            matches = [order for order in fact["orders"] if order["order_id"] == record["order_id"]]
            if len(matches) != 1:
                return "incomplete"
            order = matches[0]
            if (type(order.get("state")) is not int or order["state"] != 1
                    or type(order.get("order_status")) is not int or order["order_status"] not in PAID
                    or order.get("order_pay_time") != record["paid_at"] or order.get("seller_uid") != record["seller_uid"]):
                return "changed"
        return "verified"

    def _dispatch(self, route, settings, action, selected, post):
        key = action["action_id"]
        identity = {field: action[field] for field in ("route", "source_event_id", "order_ids", "commodity_ids")}

        def blocked():
            if _day(action["created_at"]) != _day(self.clock()):
                return "复核时已跨日，原文案和额度需重新核实"
            return self._gate(route, settings, post, selected)

        def prepare():
            if reason := blocked():
                return None, reason
            quote = {**post, "event_id": post["source_event_id"], "text": post["source_text"]}
            return self.outbound.native_action(key=key, route=route, quote=quote, text=action["text"],
                                               merchant=post["merchant_id"], sender=post["sender_id"])

        def verify():
            if reason := blocked():
                raise ValueError(reason)

        self.outbound.attempt(key, identity, prepare, verify=verify)
