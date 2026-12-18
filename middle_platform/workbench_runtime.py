"""Persistent, network-free application services for the local workbench."""
from __future__ import annotations

import copy
import json
import math
import re
import threading
import time
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

from .business import BEIJING, TERMINAL, TradeService, stable_id
from .config import Settings
from .contracts import IntegrationUnavailable
from .posting_compliance import ISSUE_REASON
from .sandbox_runtime import SandboxClock
from .sandbox_state import GROUPS, MERCHANTS, SandboxBackend, SandboxState
from .store import TradeConflict, TradeStore
from .wecom_inventory_reply import (DEFAULT_REPLY_TEMPLATES, InventoryFinding, group_inventory_finding,
    read_reply_templates, render_wecom_inventory_reply, resolve_purchase_quote, resolve_reply_text, validate_reply_templates)
from .wecom_reply_configuration import require_reply_configuration_actor
from .workbench_simulation import DEFAULT_PRODUCTS, DIRECTORY, SCENARIOS, LimitedRecognizer


DEFAULT_POLICIES = {
    "automation_enabled": True,
    "batch_seconds": 30,
    "aggregate_seconds": 1800,
    "followup_daily_limit": 2,
    "followup_start_hour": 9,
    "followup_end_hour": 21,
    "unanswered_limit": 2,
}
MATTER_KINDS = frozenset({"demand", "publication", "issue", "batch", "action"})


def require_object(value, allowed=None):
    if not isinstance(value, dict) or allowed is not None and set(value) - set(allowed):
        raise ValueError("请求字段不符合当前操作要求")
    return value


def require_reason(payload):
    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
        raise ValueError("请填写不超过 2000 字的处理原因")
    return reason.strip()


def require_operator(operator, *, admin=False):
    if (not isinstance(operator, dict) or not isinstance(operator.get("id"), str) or not operator["id"]
            or operator.get("role") not in {"admin", "operator"} or admin and operator["role"] != "admin"):
        raise PermissionError("当前角色无权进行此操作")
    return operator["id"]


def _offline_patrol_roster(route):
    return {"route": route, "members": [
        {"member_id": member_id, "membership_id": "join:" + member_id, "nickname": nickname,
         "current": True, "verified": True}
        for member_id, nickname in (("offline-patrol-member-one", "演练成员甲"), ("offline-patrol-member-two", "演练成员乙"))
    ]}


class WorkbenchBackend(SandboxBackend):
    @staticmethod
    def sale_snapshot(state, payload):
        identifiers = set(payload.get("product_ids", []))
        stocks = {product.get("stock_id") for product in state["products"] if product["id"] in identifiers}
        fields = ("id", "stock_id", "seller_id", "group_id", "quantity", "status", "version",
                  "model", "capacity", "condition", "color", "price")
        products = [{field: product.get(field) for field in fields} for product in state["products"]
                    if product["id"] in identifiers or product.get("stock_id") in stocks]
        return {"products": sorted(products, key=lambda product: product["id"]),
                "quantity_reliable": state["quantity_reliable"],
                "seller_permitted": payload.get("group_id") in state["permissions"].get(payload.get("merchant_id"), [])}

    def execute(self, operation, payload, idempotency_key):
        state = self.state.snapshot()
        prior = next((item for item in state["operations"] if item["action_key"] == idempotency_key), None)
        if prior and (prior["applied"] or prior["response"]["state"] == "unknown"):
            return super().execute(operation, payload, idempotency_key)
        if operation == "mark_sold" and payload.get("inventory_snapshot") != self.sale_snapshot(state, payload):
            return {"state": "blocked", "reason": "货盘或权限已变化，原售出范围须人工重新核对",
                    "definitely_not_executed": True, "synthetic": True, "receiver_visible": False,
                    "scope": self.state.scope, "action_key": idempotency_key}
        return super().execute(operation, payload, idempotency_key)

    def product_link(self, product_ids, viewer_id):
        super().product_link(product_ids, viewer_id)
        return "/goods/" + ",".join(quote(identifier, safe="") for identifier in product_ids) + "?viewer_id=" + viewer_id

    def result_link(self, result_id, filters, buyer_id):
        super().result_link(result_id, filters, buyer_id)
        return "/results/" + quote(result_id, safe="") + "?viewer_id=" + buyer_id

    def resolve_product_reference(self, reference, viewer_id, *, seller_id="", group_id=""):
        if not isinstance(reference, str) or len(reference) > 4000:
            raise ValueError("商品引用无效")
        parsed = urlsplit(reference)
        if (parsed.scheme, parsed.netloc) not in {("http", "example.local"), ("", "")} or parsed.query or parsed.fragment:
            raise ValueError("演练只解析 example.local 的商品引用")
        if not re.fullmatch(r"/goods/[A-Za-z0-9_,.-]+", parsed.path):
            raise ValueError("商品引用格式无效")
        identifiers = parsed.path.removeprefix("/goods/").split(",")
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("商品引用重复")
        from .inbound import sandbox_product_reference

        canonical = sandbox_product_reference(self.state.scope, identifiers)
        result = super().resolve_product_reference(canonical, viewer_id, seller_id=seller_id, group_id=group_id)
        return {**result, "reference": reference}


class WorkbenchStore(TradeStore):
    def __init__(self, *arguments, runtime, **keywords):
        self.runtime = runtime
        super().__init__(*arguments, **keywords)

    def due(self, kinds=None, *, limit=100):
        eligible = (action for action in self.actions(("queued",)) if action["due_at"] <= self.clock()
                    and (kinds is None or action["kind"] in kinds) and self.runtime.action_allowed(action))
        return sorted(eligible, key=lambda action: (action["due_at"], action["action_key"]))[:limit]

    def queue(self, key, kind, subject, payload, due_at=None, group_id="", merchant_id=""):
        if kind == "backend" and payload.get("operation") == "mark_sold" and "inventory_snapshot" not in payload:
            prior = self.action(key)
            if prior is None:
                payload = {**payload, "inventory_snapshot": WorkbenchBackend.sale_snapshot(self.runtime.sandbox.snapshot(), payload)}
            elif "inventory_snapshot" in prior["payload"]:
                payload = {**payload, "inventory_snapshot": prior["payload"]["inventory_snapshot"]}
        return super().queue(key, kind, subject, payload, due_at, group_id, merchant_id)

    def claim(self, key, lease_seconds=120):
        action = self.action(key)
        if action and not self.runtime.action_allowed(action):
            return None
        return super().claim(key, lease_seconds)


class WorkbenchTradeService(TradeService):
    def __init__(self, *arguments, runtime, **keywords):
        self.runtime = runtime
        super().__init__(*arguments, **keywords)

    def _pending_input(self, merchant_id):
        for batch in self.store.list("batch"):
            if (batch["type"] != "wechat.message" or batch["state"] not in {"waiting", "processing", "blocked"}
                    or batch.get("human_dismissed") or batch.get("manual_hold_event") or batch.get("human_paused")
                    or not self.group_work_current(batch)
                    or not self.runtime.group_allowed(batch["group_id"])):
                continue
            try:
                member = self.backend.resolve_member(batch["sender_id"], batch["group_id"])
            except IntegrationUnavailable:
                continue
            if member.get("approved") is True and member.get("merchant_id") == merchant_id:
                return True
        return False

    def _refresh(self, demand, **keywords):
        if self.runtime.demand_group(demand):
            return super()._refresh(demand, **keywords)

    def _link_publication(self, publication):
        if self.runtime.group_allowed(publication.get("group_id", "")):
            return super()._link_publication(publication)

    def _link_reference_publication(self, publication):
        if self.runtime.group_allowed(publication.get("group_id", "")):
            return super()._link_reference_publication(publication)

    def _next_window(self):
        timestamp = self.clock()
        now = datetime.fromtimestamp(timestamp, BEIJING)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        start = midnight + timedelta(hours=self.settings.followup_start_hour)
        end = midnight + timedelta(hours=self.settings.followup_end_hour)
        if timestamp < start.timestamp():
            return start.timestamp()
        return (start + timedelta(days=1)).timestamp() if timestamp >= end.timestamp() else timestamp

    def _followups(self):
        if self._next_window() > self.clock():
            return []
        day = datetime.fromtimestamp(self.clock(), BEIJING).date().isoformat()
        grouped = {}
        queued = []
        with self.store.transaction():
            for demand in self.store.list("demand"):
                if not self._entity_group_current(demand, sending=True):
                    continue
                group = self.runtime.demand_group(demand)
                if not group and (demand.get("group_id") or not self.runtime.group_allowed("")):
                    continue
                if (demand["state"] != "active" or demand.get("human_paused") or demand.get("pending_notification")
                        or self._has_unresolved_message(demand["id"]) or self._pending_input(demand["merchant_id"])):
                    continue
                pending = demand.get("pending_since")
                if pending is None or pending + self.settings.aggregate_seconds > self.clock():
                    continue
                if self._refresh(demand, initial=False, reply_group_id=group) is not True:
                    continue
                demand = self.store.get("demand", demand["id"])
                if (demand["state"] != "active" or demand.get("human_paused")
                        or demand.get("quota", {}).get(day, 0) >= self.settings.followup_daily_limit
                        or demand["unanswered"] >= self.settings.unanswered_limit):
                    continue
                result = self.store.get("result", demand.get("result_id", ""))
                tokens = [item["token"] for item in demand["current_matches"].values() if item["token"] not in demand["notified_tokens"]]
                if not result or not tokens:
                    continue
                private = ""
                if self.group_whitelist.managed and self._group_related(demand):
                    if group != demand["group_id"]:
                        continue
                else:
                    try:
                        private = self.backend.can_private_message(demand["merchant_id"])
                    except IntegrationUnavailable:
                        pass
                channel = private if isinstance(private, str) and private else group or demand["conversation_id"]
                grouped.setdefault((demand["merchant_id"], channel, group), []).append((demand, result, tokens))
            for (merchant, channel, group), items in grouped.items():
                key = "followup:" + stable_id(merchant, channel, group, self.runtime.policy()["version"],
                    day, [(demand["id"], tokens, self._summary(demand, result, reply_group_id=group if channel == group else ""))
                          for demand, result, tokens in items])
                prior = self.store.action(key)
                while prior and prior["state"] == "cancelled" and prior["outcome"].get("reason") == "queued_message_reassessment":
                    key = "followup:" + stable_id(key, "queued_message_reassessment")
                    prior = self.store.action(key)
                if prior:
                    continue
                action = self._queue_followup(key, items, day, channel, group_id=group)
                if action is not None:
                    queued.append(action)
        return queued

    def _reassess_messages(self):
        reassessed = []
        for action in self.store.due(("message",), limit=len(self.store.actions(("queued",)))):
            payload = action["payload"]
            entries = payload.get("entries", [])
            if (not entries or not self.group_action_current(action) or self._pending_input(action["merchant_id"])
                    or (self.store.get("action_hold", action["action_key"]) or {}).get("state") == "active"):
                continue
            demands = [self.store.get("demand", entry["demand_id"]) for entry in entries]
            if any(not demand or demand["state"] in TERMINAL or demand.get("human_paused")
                   or demand["condition_version"] != entry["condition_version"] for demand, entry in zip(demands, entries)):
                continue
            texts, current_entries = [], []
            for demand, entry in zip(demands, entries):
                if self._refresh(demand, initial=False, reply_group_id=action["group_id"]) is not True:
                    break
                demand = self.store.get("demand", demand["id"])
                result = self.store.get("result", demand.get("result_id", ""))
                if demand.get("human_paused") or not result:
                    break
                tokens = [item["token"] for item in demand["current_matches"].values()
                          if not payload.get("followup") or item["token"] not in demand["notified_tokens"]]
                current_entries.append({**entry, "tokens": tokens,
                    **({"quota_day": datetime.fromtimestamp(self.clock(), BEIJING).date().isoformat()} if payload.get("followup") else {})})
                text = self._summary(demand, result, reply_group_id=action["group_id"] if payload["conversation_id"] == action["group_id"] else "")
                if payload.get("followup") and demand["unanswered"] >= self.settings.unanswered_limit:
                    text += " 如仍需继续找，请回复；主动跟进已暂停。"
                texts.append(text)
            if len(current_entries) != len(entries):
                outcome = {"state": "blocked", "reason": "发送前无法核验当前货盘或权限，需重新核对", "definitely_not_sent": True,
                           "synthetic": self.runtime.synthetic, "receiver_visible": False}
                with self.store.transaction():
                    if self.store.settle(action["action_key"], "blocked", outcome):
                        self._release_quota(action)
                        self._issue("action", action["action_key"], "message_reassessment_unavailable", outcome["reason"], action)
                continue
            revised = {**payload, "text": "\n".join(texts), "entries": current_entries}
            if revised == payload:
                continue
            key = action["action_key"]
            with self.store.transaction():
                if not self.store.settle(key, "cancelled", {"reason": "queued_message_reassessment", "synthetic": self.runtime.synthetic}):
                    continue
                if payload.get("followup"):
                    self._release_quota(action)
                    reassessed.append(action)
                else:
                    revised["supersedes"] = key
                    replacement = "reply-reassessed:" + stable_id(key, revised)
                    self.store.queue(replacement, "message", action["subject"], revised,
                                     group_id=action["group_id"], merchant_id=action["merchant_id"])
                    self.store.audit("reassessed:" + key, "queued_message_reassessed", action["group_id"], key,
                                     "current_synthetic_snapshot" if self.runtime.synthetic else "platform_snapshot",
                                     {"replacement_action_keys": [replacement], "synthetic": self.runtime.synthetic})
        if reassessed:
            replacements = self._followups()
            for action in reassessed:
                identifiers = {entry["demand_id"] for entry in action["payload"]["entries"]}
                keys = [replacement["action_key"] for replacement in replacements
                        if any(entry["demand_id"] in identifiers for entry in replacement["payload"]["entries"])]
                self.store.audit("reassessed:" + action["action_key"], "queued_message_reassessed", action["group_id"],
                                 action["action_key"], "current_synthetic_snapshot" if self.runtime.synthetic else "platform_snapshot",
                                 {"replacement_action_keys": keys, "synthetic": self.runtime.synthetic})

    def _dispatch(self):
        self._reassess_messages()
        super()._dispatch()

    def _merge_demands(self, entity, body, operator):
        sources = [self.store.get("demand", identifier) for identifier in dict.fromkeys([entity["id"], *body.get("demand_ids", [])])]
        quantity = body.get("quantity")
        if quantity is not None:
            self._quantity(quantity)
            remaining = sum(source["quantity"] - source["completed_quantity"] for source in sources if source and source.get("quantity") is not None)
            if any(source is None or source.get("quantity") is None for source in sources) or quantity > remaining:
                raise ValueError("合并数量必须有原事项的剩余数量依据")
        merged = super()._merge_demands(entity, body, operator)
        source_ids = list(dict.fromkeys(identifier for source in sources for identifier in source.get("source_batch_ids", [])))
        return self.store.put("demand", merged["id"], {**merged, "source_batch_ids": source_ids,
                              **({"quantity": quantity} if quantity is not None else {})})


class WorkbenchRuntime:
    synthetic = True

    def __init__(self, data_dir, *, initial_scenario="overview"):
        self.lock = threading.RLock()
        self._sync_running = False
        self._invite_running = False
        self._sync_wake = threading.Event()
        self._sync_stop = threading.Event()
        self._invite_wake = threading.Event()
        self._invite_stop = threading.Event()
        self.directory = Path(data_dir).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.management = TradeStore(self.directory / "management.sqlite3", "workbench-management")
        with self.management.transaction():
            if self.management.get("policy", "current") is None:
                self.management.put("policy", "current", {"version": 1, "values": DEFAULT_POLICIES, "history": []})
            if self.management.get("directory", "current") is None:
                self.management.put("directory", "current", copy.deepcopy(DIRECTORY))
        current = self.management.get("current", "run")
        if current:
            self._load(current["run_id"])
        else:
            self.reset(initial_scenario, {"id": "system", "role": "admin"})
        self._sync_thread = threading.Thread(target=self._group_invite_sync_loop,
                                             name="group-invite-sync", daemon=True)
        self._sync_thread.start()
        self._invite_thread = threading.Thread(target=self._group_invite_loop,
                                               name="group-invite-schedule", daemon=True)
        self._invite_thread.start()

    def policy(self):
        return self.management.get("policy", "current")

    def wecom_group_arrivals(self, operator):
        from .wecom_group_arrivals import WeComGroupArrivals
        require_operator(operator)
        with self.lock:
            return {"suggestions": WeComGroupArrivals(self.service).list()}

    def follow_wecom_group_arrival(self, identifier, payload, operator):
        from .wecom_group_arrivals import WeComGroupArrivals
        actor = require_operator(operator)
        require_object(payload, set())
        with self.lock:
            return WeComGroupArrivals(self.service).follow(identifier, actor)

    def sale_announcements(self, operator):
        require_operator(operator)
        return self.service.sale_configuration.snapshot()

    def preview_sale_announcements(self, payload, operator):
        require_operator(operator)
        return self.service.sale_configuration.preview(payload)

    def sale_announcement_records(self, payload, operator):
        require_operator(operator)
        return self.service.sale_configuration.records(payload)

    def save_sale_announcements(self, payload, operator):
        return self.service.sale_configuration.save(payload, require_operator(operator, admin=True))

    def activate_sale_announcements(self, payload, operator):
        return self.service.sale_configuration.activate(payload, require_operator(operator, admin=True))

    def wecom_group_rules(self, operator):
        require_operator(operator)
        return self.service.group_rules.snapshot()

    def save_wecom_group_rules(self, payload, operator):
        return self.service.group_rules.save(payload, require_operator(operator, admin=True))

    def activate_wecom_group_rule(self, payload, operator):
        return self.service.group_rules.activate(payload, require_operator(operator, admin=True))

    # ---------- 群邀请同步（自动拉人数据底座） ----------

    def _group_invite_sync_config(self):
        from .group_invite_sync import DEFAULT_VALUES

        stored = self.management.get("group_invite_sync", "config")
        if stored is None:
            stored = {"version": 1, "values": copy.deepcopy(DEFAULT_VALUES), "history": []}
            with self.management.transaction():
                self.management.put("group_invite_sync", "config", stored)
        return stored

    def _group_invite_sync_next_run_at(self):
        """启用状态下下一次应执行的 Unix 秒；未启用或异常返回 None。"""
        try:
            with self.lock:
                stored = self._group_invite_sync_config()
                if stored.get("values", {}).get("enabled") is not True:
                    return None
                last = self.management.get("group_invite_sync", "last_run")
                interval = max(5, int(stored["values"].get("interval_minutes") or 30)) * 60
                base = float(last["finished_at"]) if last and last.get("finished_at") else 0.0
                return base + interval
        except Exception:
            return None

    def _group_invite_sync_loop(self):
        while not self._sync_stop.is_set():
            next_at = self._group_invite_sync_next_run_at()
            if self._sync_wake.wait(0):
                self._sync_wake.clear()
                if next_at is not None:
                    try:
                        self._run_group_invite_sync("手动触发")
                    except Exception:
                        pass
                    continue
            if next_at is None:
                wait = 30.0
            else:
                wait = min(30.0, max(0.0, next_at - time.time()))
            fired = self._sync_wake.wait(wait)
            if self._sync_stop.is_set():
                break
            if fired:
                self._sync_wake.clear()
                if next_at is not None:
                    try:
                        self._run_group_invite_sync("手动触发")
                    except Exception:
                        pass
            elif next_at is not None and wait == 0.0:
                try:
                    self._run_group_invite_sync("定时触发")
                except Exception:
                    pass

    def close(self):
        """停止后台同步线程；测试与进程退出时释放数据文件。"""
        self._sync_stop.set()
        with self.lock:
            tag_timer = getattr(self, "_tag_timer", None)
            if tag_timer:
                tag_timer.cancel()
        self._sync_wake.set()
        thread = getattr(self, "_sync_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
        self._invite_stop.set()
        self._invite_wake.set()
        invite_thread = getattr(self, "_invite_thread", None)
        if invite_thread is not None and invite_thread.is_alive():
            invite_thread.join(timeout=5)
        tag_thread = getattr(self, "_tag_sync_thread", None)
        if tag_thread is not None and tag_thread.is_alive():
            tag_thread.join(timeout=5)

    def _run_group_invite_sync(self, trigger):
        with self.lock:
            if self._sync_running:
                return
            self._sync_running = True
        try:
            with self.lock:
                values = self._group_invite_sync_config()["values"]
            from .group_invite_sync import execute_sync

            started = time.time()
            lines: list[str] = []
            try:
                stats, run_lines = execute_sync(values)
                lines.extend(run_lines)
                result = {"ok": True, "trigger": trigger, "started_at": started,
                          "finished_at": time.time(), "stats": stats,
                          "lines": lines[-50:], "error": ""}
            except Exception as exc:
                result = {"ok": False, "trigger": trigger, "started_at": started,
                          "finished_at": time.time(), "stats": None,
                          "lines": lines[-50:], "error": f"{type(exc).__name__}: {exc}"}
            with self.lock, self.management.transaction():
                self.management.put("group_invite_sync", "last_run", result)
        finally:
            with self.lock:
                self._sync_running = False

    def group_invite_sync_snapshot(self, operator):
        actor = require_operator(operator)
        from .group_invite_sync import cookie_masked

        with self.lock:
            stored = self._group_invite_sync_config()
            last = self.management.get("group_invite_sync", "last_run")
            values = dict(stored["values"])
            cookie = values.get("weibang_cookie") or ""
            values["weibang_cookie"] = ""
            tag_sync = getattr(self, "_tag_sync", None)
            tag_schedule = None
            if operator["role"] == "admin" and not self.synthetic:
                tag_schedule = self._tag_schedule_config()
                tag_schedule["running"] = bool(tag_sync and tag_sync["running"])
            if not tag_schedule or not tag_sync or tag_sync["actor"] != actor:
                tag_sync = None
            return {"version": stored["version"], "values": values,
                    "tag_sync": copy.deepcopy(tag_sync), "tag_schedule": tag_schedule,
                    "cookie_set": bool(cookie), "cookie_masked": cookie_masked(cookie),
                    "history": stored.get("history") or [], "last_run": last,
                    "running": self._sync_running,
                    "next_run_at": self._group_invite_sync_next_run_at()}

    def save_group_invite_sync_config(self, payload, operator):
        from .group_invite_sync import CONFIG_FIELDS, cookie_masked, validate_values

        actor = require_operator(operator, admin=True)
        require_object(payload)
        if not set(payload) <= {*CONFIG_FIELDS, "expected_version", "reason"}:
            raise ValueError("群邀请同步配置字段无效")
        reason = require_reason(payload)
        expected = payload.get("expected_version")
        if type(expected) is not int or expected < 1:
            raise ValueError("缺少配置版本")
        with self.lock, self.management.transaction():
            stored = self._group_invite_sync_config()
            if expected != stored["version"]:
                raise TradeConflict("群邀请同步配置已更新，请刷新后重试")
            values = validate_values({key: value for key, value in payload.items() if key in CONFIG_FIELDS},
                                     keep_cookie=stored["values"].get("weibang_cookie") or "")
            binding_ids = [item["binding_user_id"] for item in values["accounts"] if item["binding_user_id"]]
            if len(binding_ids) != len(set(binding_ids)):
                raise ValueError("WeLing 账号绑定 user_id 重复，请核对账号列表")
            before = dict(stored["values"])
            before["weibang_cookie"] = cookie_masked(before.get("weibang_cookie") or "")
            after = dict(values)
            after["weibang_cookie"] = cookie_masked(after.get("weibang_cookie") or "")
            history = [*(stored.get("history") or []), {
                "version": stored["version"] + 1, "before": before, "after": after,
                "reason": reason, "operator": actor, "at": time.time()}]
            self.management.put("group_invite_sync", "config",
                                {"version": stored["version"] + 1, "values": values, "history": history},
                                expected_version=stored["_version"])
            self._audit("group_invite_sync_config_changed", actor,
                        {"version": stored["version"] + 1}, management=True)
        self._sync_wake.set()
        return self.group_invite_sync_snapshot(operator)

    def test_group_invite_sync_account(self, payload, operator):
        require_operator(operator)
        from .group_invite_sync import test_account

        if not isinstance(payload, dict) or "_operator" in payload:
            raise ValueError("测试参数无效")
        return test_account(payload)

    def run_group_invite_sync_now(self, payload, operator):
        require_operator(operator, admin=True)
        if not isinstance(payload, dict) or payload:
            raise ValueError("立即执行不接受额外参数")
        with self.lock:
            stored = self._group_invite_sync_config()
            if stored["values"].get("enabled") is not True:
                raise ValueError("请先开启同步并保存配置")
            if not stored["values"].get("weibang_cookie"):
                raise ValueError("请先填写微伴 Cookie")
            self._sync_wake.set()
            return {"accepted": True, "running": self._sync_running}

    def _tag_schedule_config(self):
        from .group_invite_sync import default_tag_schedule

        return self.management.get("tag_contacts", "schedule") or default_tag_schedule()

    def _arm_tag_schedule(self, schedule):
        previous = getattr(self, "_tag_timer", None)
        if previous:
            previous.cancel()
        if self.synthetic or self._sync_stop.is_set() or not schedule["enabled"]:
            return
        delay = max(0.0, schedule["next_run_at"] - time.time())
        self._tag_timer = threading.Timer(delay, self._run_due_tag_sync, args=(schedule["version"],))
        self._tag_timer.daemon = True
        self._tag_timer.name = "weiban-signup-schedule"
        self._tag_timer.start()

    def _run_due_tag_sync(self, version):
        with self.lock:
            if self.synthetic or self._sync_stop.is_set():
                return
            schedule = self._tag_schedule_config()
            if not schedule["enabled"] or schedule["version"] != version or getattr(self, "_tag_sync", {}).get("running"):
                return
            if time.time() < schedule["next_run_at"]:
                self._arm_tag_schedule(schedule)
                return
            self._start_tag_sync("scheduled", schedule["operator"], self._group_invite_sync_config(),
                                 schedule["request"], schedule["interval_minutes"])

    def run_tag_sync(self, payload, operator):
        from .group_invite_sync import tag_sync_request

        actor = require_operator(operator, admin=True)
        require_object(payload, {"action", "expected_version", "target", "tags", "accounts", "preview_id",
                                 "interval_minutes", "schedule_version"})
        if self.synthetic:
            raise ValueError("请在已连接业务后端的工作台中使用名单同步")
        action = payload.get("action")
        if action not in ("preview", "write", "enable", "pause", "run"):
            raise ValueError("请选择有效的报名名单操作")
        with self.lock:
            schedule = self._tag_schedule_config()
            if action in ("enable", "pause", "run") and (
                    type(payload.get("schedule_version")) is not int or payload["schedule_version"] != schedule["version"]):
                raise TradeConflict("报名定时设置已变化，请刷新后重试")
            if action == "pause":
                if not schedule["enabled"]:
                    raise TradeConflict("报名名单定时同步尚未启用")
                schedule.update(enabled=False, next_run_at=None, version=schedule["version"] + 1)
                with self.management.transaction():
                    self.management.put("tag_contacts", "schedule", schedule)
                    self._audit("tag_schedule_paused", actor, {"version": schedule["version"]}, management=True)
                self._arm_tag_schedule(schedule)
                return {"paused": True}
            stored = self._group_invite_sync_config()
            if type(payload.get("expected_version")) is not int or payload["expected_version"] != stored["version"]:
                raise TradeConflict("账号配置已变化，请重新读取并预览")
            last = getattr(self, "_tag_sync", None)
            if last and last["running"]:
                raise TradeConflict("名单同步正在执行，请稍后刷新")
            if action == "run":
                if not schedule["enabled"]:
                    raise TradeConflict("报名名单定时同步尚未启用")
                return self._start_tag_sync(action, actor, stored, schedule["request"], schedule["interval_minutes"])
            if schedule["enabled"]:
                raise TradeConflict("请先暂停定时同步，再调整报名名单")
            interval = payload.get("interval_minutes", 30)
            if type(interval) is not int or not 5 <= interval <= 1440:
                raise ValueError("报名同步间隔须为 5-1440 分钟的整数")
            request = tag_sync_request(payload, stored["values"])
            revision = None
            if action in ("write", "enable"):
                if (not last or last["action"] != "preview" or not last.get("revision")
                        or last["id"] != payload.get("preview_id") or last["actor"] != actor
                        or last["version"] != stored["version"] or last["request"] != request
                        or last["interval_minutes"] != interval):
                    raise TradeConflict("请先用当前标签、账号和目标表重新预览")
                revision = last["revision"]
            return self._start_tag_sync(action, actor, stored, request, interval, revision)

    def _start_tag_sync(self, action, actor, stored, request, interval, revision=None):
        job = {"id": uuid.uuid4().hex, "action": action, "actor": actor, "version": stored["version"],
               "request": request, "interval_minutes": interval, "running": True, "started_at": time.time()}
        with self.management.transaction():
            self._audit("tag_sync_started", actor, {"id": job["id"], "action": action,
                        "tag_count": len(request["tags"]), "account_count": len(request["accounts"])}, management=True)
        self._tag_sync = job
        self._tag_sync_thread = threading.Thread(target=self._execute_tag_sync,
                                                 args=(job, stored["values"], revision),
                                                 name="weiban-tag-sync", daemon=True)
        self._tag_sync_thread.start()
        return copy.deepcopy(job)

    def _execute_tag_sync(self, job, values, revision):
        from integrations.group_invite_sync import tag_contacts

        try:
            target = job["request"]["target"]
            table_id = tag_contacts.table_coordinates(target)[2] if target else None
            saved = self.management.get("tag_advisors", table_id) if table_id else None
            previous = saved["links"] if saved else {}
            links = dict(previous)
            options = {"advisor_links": links}
            signup_reader = getattr(self, "tag_signup_reader", None)
            if signup_reader is not None:
                options["signup_reader"] = signup_reader
            if job["action"] in ("scheduled", "run"):
                stats, preview = tag_contacts.execute(values, job["request"], scheduled=True, **options)
            else:
                stats, preview = tag_contacts.execute(values, job["request"], revision, **options)
            if job["action"] != "preview" and links != previous:
                self.management.put("tag_advisors", table_id, {"links": links},
                                    expected_version=saved["_version"] if saved else 0)
            result = {"stats": stats, "revision": preview, "ok": True}
        except TradeConflict:
            result = {"ok": False, "error": "顾问 ID 关联已变化，飞书可能已写入，请重新预览核对"}
        except tag_contacts.SyncError as exc:
            result = {"ok": False, "error": str(exc)}
        except Exception:
            result = {"ok": False, "error": "名单同步未完成，请核对接入配置并重新预览"}
        with self.lock:
            finished = time.time()
            self._tag_sync = {**job, **result, "running": False, "finished_at": finished}
            schedule = None
            with self.management.transaction():
                if job["action"] in ("scheduled", "run") or (job["action"] == "enable" and result["ok"]):
                    schedule = self._tag_schedule_config()
                    if job["action"] == "enable":
                        schedule.update(enabled=True, version=schedule["version"] + 1, request=job["request"],
                                        operator=job["actor"], interval_minutes=job["interval_minutes"])
                    schedule["last_run"] = {**result, "action": job["action"], "finished_at": finished}
                    if result["ok"]:
                        schedule["last_success_at"] = finished
                    if schedule["enabled"]:
                        schedule["next_run_at"] = finished + schedule["interval_minutes"] * 60
                    self.management.put("tag_contacts", "schedule", schedule)
                self._audit("tag_sync_finished", job["actor"], {"id": job["id"], "ok": result["ok"],
                            "rows": result.get("stats", {}).get("rows")}, management=True)
            if schedule:
                self._arm_tag_schedule(schedule)

    # ---------- 自动拉人（独立开关 + 定时触发） ----------

    def _group_invite_config(self):
        from .group_invite_sync import INVITE_DEFAULT_VALUES

        stored = self.management.get("group_invite", "config")
        if stored is None:
            stored = {"version": 1, "values": copy.deepcopy(INVITE_DEFAULT_VALUES), "history": []}
            with self.management.transaction():
                stored = self.management.put("group_invite", "config", stored)
        return stored

    def _group_invite_day_state(self):
        """今日（北京时间）拉人计数与剩余名额快照。"""
        today = datetime.now(BEIJING).strftime("%Y-%m-%d")
        day = self.management.get("group_invite", "day")
        if day is None or day.get("date") != today:
            day = {"date": today, "attempts": 0}
        daily_limit = int(self._group_invite_config()["values"].get("daily_limit") or 100)
        attempts = int(day.get("attempts") or 0)
        return {"date": today, "attempts": attempts, "limit": daily_limit,
                "remaining": max(0, daily_limit - attempts)}

    def _group_invite_next_run_at(self):
        """启用状态下下一次应执行的 Unix 秒；未启用或异常返回 None。"""
        try:
            with self.lock:
                stored = self._group_invite_config()
                if stored.get("values", {}).get("enabled") is not True:
                    return None
                last = self.management.get("group_invite", "last_run")
                interval = max(5, int(stored["values"].get("interval_minutes") or 60)) * 60
                base = float(last["finished_at"]) if last and last.get("finished_at") else time.time()
                return base + interval
        except Exception:
            return None

    def _group_invite_loop(self):
        """自动拉人定时线程：与数据同步的调度相互独立。"""
        while not self._invite_stop.is_set():
            next_at = self._group_invite_next_run_at()
            if next_at is None:
                wait = 30.0
            else:
                wait = min(30.0, max(0.0, next_at - time.time()))
            fired = self._invite_wake.wait(wait)
            if self._invite_stop.is_set():
                break
            if fired:
                self._invite_wake.clear()
                continue
            if next_at is not None and wait == 0.0:
                try:
                    self._run_group_invite("定时触发")
                except Exception:
                    pass

    def group_invite_snapshot(self, operator):
        require_operator(operator)
        with self.lock:
            stored = self._group_invite_config()
            last = self.management.get("group_invite", "last_run")
            return {"version": stored["version"], "values": dict(stored["values"]),
                    "history": stored.get("history") or [], "last_run": last,
                    "running": self._invite_running, "daily": self._group_invite_day_state(),
                    "next_run_at": self._group_invite_next_run_at()}

    def save_group_invite_config(self, payload, operator):
        from .group_invite_sync import INVITE_CONFIG_FIELDS, validate_invite_values

        actor = require_operator(operator, admin=True)
        require_object(payload)
        if not set(payload) <= {*INVITE_CONFIG_FIELDS, "expected_version", "reason"}:
            raise ValueError("自动拉人配置字段无效")
        reason = require_reason(payload)
        expected = payload.get("expected_version")
        if type(expected) is not int or expected < 1:
            raise ValueError("缺少配置版本")
        with self.lock, self.management.transaction():
            stored = self._group_invite_config()
            if expected != stored["version"]:
                raise TradeConflict("自动拉人配置已更新，请刷新后重试")
            values = validate_invite_values(
                {key: value for key, value in payload.items() if key in INVITE_CONFIG_FIELDS})
            history = [*(stored.get("history") or []), {
                "version": stored["version"] + 1, "before": dict(stored["values"]),
                "after": dict(values), "reason": reason, "operator": actor, "at": time.time()}]
            self.management.put("group_invite", "config",
                                {"version": stored["version"] + 1, "values": values,
                                 "history": history},
                                expected_version=stored["_version"])
            self._audit("group_invite_config_changed", actor,
                        {"version": stored["version"] + 1}, management=True)
        return self.group_invite_snapshot(operator)

    def run_group_invite_now(self, payload, operator):
        require_operator(operator, admin=True)
        if not isinstance(payload, dict) or not set(payload) <= {"dry_run"}:
            raise ValueError("立即拉人不接受额外参数")
        if "dry_run" in payload and type(payload["dry_run"]) is not bool:
            raise ValueError("dry_run 须为布尔值")
        dry_run = payload.get("dry_run") is True
        with self.lock:
            invite = self._group_invite_config()
            if not dry_run and invite["values"].get("enabled") is not True:
                raise ValueError("请先开启自动拉人并保存配置")
            sync_values = self._group_invite_sync_config()["values"]
            if not dry_run and not sync_values.get("accounts"):
                raise ValueError("请先在群邀请同步中配置并保存 WeLing 账号组")
            if self._invite_running:
                raise ValueError("拉人任务正在执行中，请稍后查看结果")
            threading.Thread(target=self._run_group_invite,
                             args=("手动触发", dry_run),
                             name="group-invite-run", daemon=True).start()
            return {"accepted": True, "running": True, "dry_run": dry_run}

    def _run_group_invite(self, trigger, dry_run=False):
        with self.lock:
            if self._invite_running:
                return
            self._invite_running = True
        try:
            with self.lock:
                invite_values = self._group_invite_config()["values"]
                sync_values = self._group_invite_sync_config()["values"]
                day = self._group_invite_day_state()
                remaining = day["remaining"] if not dry_run else int(invite_values.get("run_limit") or 20)
            from .group_invite_sync import execute_invite

            started = time.time()
            lines: list[str] = []
            try:
                stats, run_lines = execute_invite(
                    invite_values, sync_values, dry_run=dry_run,
                    max_daily_remaining=remaining)
                lines.extend(run_lines)
                attempts = int(stats.get("invite_calls") or 0) if not dry_run else 0
                result = {"ok": True, "trigger": trigger, "dry_run": dry_run,
                          "started_at": started, "finished_at": time.time(),
                          "stats": stats, "lines": lines[-50:], "error": ""}
            except Exception as exc:
                attempts = 0
                result = {"ok": False, "trigger": trigger, "dry_run": dry_run,
                          "started_at": started, "finished_at": time.time(),
                          "stats": None, "lines": lines[-50:],
                          "error": f"{type(exc).__name__}: {exc}"}
            with self.lock, self.management.transaction():
                if attempts and not dry_run:
                    today = datetime.now(BEIJING).strftime("%Y-%m-%d")
                    day = self.management.get("group_invite", "day")
                    if day is None or day.get("date") != today:
                        day = {"date": today, "attempts": 0}
                    self.management.put(
                        "group_invite", "day",
                        {"date": today, "attempts": int(day.get("attempts") or 0) + attempts},
                        expected_version=day.get("_version") if day else None)
                self.management.put("group_invite", "last_run", result)
        finally:
            with self.lock:
                self._invite_running = False

    def wecom_group_whitelist(self, operator):
        require_operator(operator)
        return self.service.wecom_group_status(self.service.group_whitelist.snapshot())

    def save_wecom_group_whitelist(self, payload, operator):
        return self.service.wecom_group_status(self.service.group_whitelist.save(payload, require_operator(operator, admin=True)))

    def wecom_global_employees(self, operator):
        require_operator(operator)
        return self.service.posting.roster.global_snapshot()

    def save_wecom_global_employees(self, payload, operator):
        return self.service.posting.roster.save_global(payload, require_operator(operator, admin=True))

    def posting_roster(self, operator, group_id=None):
        require_operator(operator)
        roster = self.service.posting.roster
        return roster.snapshot() if group_id is None else roster.snapshot(group_id)

    def confirm_posting_roster(self, payload, operator):
        return self.service.posting.roster.confirm(payload, require_operator(operator, admin=True))

    def wecom_reply_templates(self):
        return read_reply_templates(self.management)

    def save_wecom_reply_templates(self, payload, operator):
        actor = require_reply_configuration_actor(operator, editing=True)
        fields = (*DEFAULT_REPLY_TEMPLATES, "expected_version")
        require_object(payload, fields)
        with self.lock, self.store.transaction(), self.management.transaction():
            before = self.wecom_reply_templates()
            expected_version = payload.get("expected_version")
            if type(expected_version) is not int or expected_version != before["_version"]:
                raise TradeConflict("企微回复文案已更新，请刷新")
            templates = validate_reply_templates({"matched": payload.get("matched"), "empty": payload.get("empty"),
                                                  "new_seller": payload.get("new_seller", before["new_seller"])})
            if all(before[field] == value for field, value in templates.items()):
                return before
            saved = self.management.put("wecom_reply_templates", "current", templates, expected_version=expected_version)
            after = {**templates, "_version": saved["_version"]}
            self._audit("wecom_reply_templates_changed", actor, {"before": before, "after": after}, management=True)
            return after

    def wecom_reply_configuration(self, operator):
        require_reply_configuration_actor(operator)
        return self.service.reply_configuration.snapshot()

    def preview_wecom_reply_configuration(self, payload, operator):
        require_reply_configuration_actor(operator)
        return self.service.reply_configuration.preview(payload, allow_event=operator["role"] != "reply_admin")

    def save_wecom_reply_configuration(self, payload, operator):
        actor = require_reply_configuration_actor(operator, editing=True)
        return self.service.reply_configuration.save(payload, actor)

    def _sample_finding(self, demand):
        unknown = InventoryFinding("unknown")
        check = self.store.get("match_check", demand["id"])
        group = demand.get("group_id")
        if (not check or check.get("status") != "checked" or check.get("permission_checked") is not True
                or type(check.get("condition_version")) is not int or check["condition_version"] != demand["condition_version"]
                or not group or check.get("preferred_group_id") != group):
            return unknown
        checked_at = check.get("checked_at")
        if type(checked_at) not in (int, float) or not math.isfinite(checked_at) or not 0 <= checked_at <= self.clock():
            return unknown
        if self.synthetic:
            state = self.sandbox.snapshot()
            if (check.get("data_source") != "simulation" or check.get("dataset_id") != self.store.scope
                    or check.get("catalog_version") != state["catalog_version"]
                    or group not in state["permissions"].get(demand["buyer_id"], [])):
                return unknown
        else:
            backend = self.service.backend
            dataset = check.get("dataset_id")
            if (check.get("data_source") != "sample" or not isinstance(dataset, str) or not dataset
                    or dataset != getattr(backend, "dataset_id", None) or self.store.scope != getattr(backend, "scope", None)
                    or group != getattr(backend, "group_id", None) or check.get("count") != check.get("group_count")):
                return unknown
        return group_inventory_finding(check)

    def _wecom_reply_preview(self, demand):
        if source := demand.get("group_rule_source"):
            rules = self.service.group_rules
            row = self.store.get(rules.decision_kind, source)
            if not row or row.get("demand_id") != demand["id"]:
                return {}
            preview = row.get("reply_preview")
            if preview:
                receipt = self.service.test_purchase_quotes.snapshot(row)
            else:
                receipt = self.service.group_replies.snapshot(row)
                plan = row.get("first_reply_gate", {}).get("reply_plan")
                if not plan:
                    return {}
                preview = {"reply_plan": plan, "quote": plan.get("quote_target"), "sendable": False}
            return {"wecom_reply_preview": {**preview, "status": "preview", "receipt": receipt,
                    "data_domain": "sample" if rules.test_inventory else "formal",
                    "template": row["state"], "reason": "group_rule_recorded_preview"}}
        if not self.synthetic and getattr(self.service.backend, "data_source", None) != "sample":
            return {}
        quote_target = resolve_purchase_quote(self.store, demand, synthetic=self.synthetic)
        finding = self._sample_finding(demand)
        settings = self.wecom_reply_templates()
        effective = resolve_reply_text(finding.state, settings)
        reason = ("quote_source_unverified" if quote_target is None else
                  "inventory_unverified" if finding.state == "unknown" else "native_quote_unverified")
        return {"wecom_reply_preview": {"status": "preview" if reason == "native_quote_unverified" else "blocked",
                "reason": reason, "text": render_wecom_inventory_reply(data_domain="sample", current_group=finding, effective=effective),
                "template": finding.state if finding.state != "unknown" else None, "template_version": settings["_version"],
                "reply_text": effective, "data_domain": "sample", "quote": quote_target, "sendable": False}}

    def _settings(self, directory, scope):
        values = {key: value for key, value in self.policy()["values"].items() if key != "automation_enabled"}
        return Settings(scope=scope, data_dir=str(directory), send_enabled=True, publication_links_required=True,
                        background_enabled=False, posting_group_id="R:offline-patrol",
                        posting_account_id="offline-patrol-account", posting_binding_id="offline-patrol-binding", **values)

    def _load(self, run_id):
        if not isinstance(run_id, str) or re.fullmatch(r"run-[a-f0-9]{24}", run_id) is None:
            raise ValueError("演练标识无效")
        directory = self.directory / "runs" / run_id
        directory.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        initial = datetime(2026, 11, 18, 10, tzinfo=BEIJING).timestamp()
        self.clock = SandboxClock(directory / "clock.json", initial=initial)
        self.clock.freeze(True)
        self.sandbox = SandboxState(directory, run_id, self.clock)
        if not self.sandbox.snapshot()["configured"]:
            self.sandbox.configure({"products": copy.deepcopy(DEFAULT_PRODUCTS)})
        self.store = WorkbenchStore(directory / "trade.sqlite3", run_id, clock=self.clock, runtime=self)
        backend = WorkbenchBackend(self.sandbox)
        self.service = WorkbenchTradeService(self.store, backend, self.sandbox.messenger, LimitedRecognizer(self.store),
                    self._settings(directory, run_id), clock=self.clock, runtime=self, posting_roster_reader=_offline_patrol_roster)

    def _audit(self, name, operator, data, *, subject="", group="", management=False):
        store = self.management if management else self.store
        store.audit("workbench:" + uuid.uuid4().hex, name, group, subject, "local_operator",
                    {"operator": operator, "synthetic": self.synthetic, "run_id": self.run_id, **data})

    def _directory(self):
        stored = self.management.get("directory", "current")
        value = {key: copy.deepcopy(stored[key]) for key in ("accounts", "groups", "merchants")}
        permissions = self.sandbox.snapshot()["permissions"]
        for group in value["groups"]:
            group["member_ids"] = [merchant for merchant in MERCHANTS if group["id"] in permissions[merchant]]
            group["blocked_by"] = self._blocked(group["id"])
            group["effective_paused"] = bool(group["blocked_by"])
        for account in value["accounts"]:
            account["group_ids"] = [group["id"] for group in value["groups"] if group["account_id"] == account["id"]]
            account["synthetic"] = True
            account["status"] = "simulation"
        for merchant in value["merchants"]:
            merchant["groups"] = permissions[merchant["id"]]
        return value

    def _account(self, group):
        directory = self.management.get("directory", "current")
        return next((item["account_id"] for item in directory["groups"] if item["id"] == group), "")

    def _blocked(self, group):
        blockers = []
        if not self.policy()["values"]["automation_enabled"]:
            blockers.append({"scope_type": "policy", "scope_id": "automation_enabled", "reason": "自动化策略已关闭"})
        account = self._account(group)
        for control in self.management.list("control"):
            if control["paused"] and (control["scope_type"] == "global"
                    or control["scope_type"] == "group" and control["scope_id"] == group
                    or control["scope_type"] == "account" and control["scope_id"] == account):
                blockers.append(control)
        return blockers

    def group_allowed(self, group):
        return not self._blocked(group)

    def demand_group(self, demand):
        permissions = self.sandbox.snapshot()["permissions"].get(demand.get("merchant_id"), [])
        identifiers = list(reversed(demand.get("source_batch_ids", [])))
        batches = [self.store.get("batch", identifier) for identifier in identifiers]
        groups = list(dict.fromkeys([batch["group_id"] for batch in batches if batch] + [demand.get("group_id", "")]))
        return next((group for group in groups if group in permissions and self.group_allowed(group)), "")

    def action_allowed(self, action):
        if action["kind"] == "refresh":
            demand = self.store.get("demand", action["subject"])
            return bool(demand and not demand.get("human_paused") and self.demand_group(demand))
        if action["kind"] == "batch_work":
            batch = self.store.get("batch", action["payload"]["batch_id"])
            return bool(batch and not batch.get("human_paused") and self.group_allowed(batch.get("group_id", "")))
        if action["kind"] not in {"message", "backend"}:
            return True
        if not self.group_allowed(action.get("group_id", "")):
            return False
        if action["payload"].get("followup"):
            if self.service._next_window() > self.clock():
                return False
            for entry in action["payload"].get("entries", []):
                demand = self.store.get("demand", entry["demand_id"])
                if not demand or not self.demand_group(demand):
                    return False
        return True

    def run(self):
        with self.lock:
            result = self.service.run({})
            for action in self.store.actions(("queued",)):
                if action["kind"] != "orchestrator":
                    continue
                batch_id = json.loads(action["payload"].get("detail", "{}")).get("batch_id")
                batch = self.store.get("batch", batch_id) if batch_id else None
                if batch and batch["state"] == "processed":
                    self.store.settle(action["action_key"], "confirmed", {"synthetic": True, "local_execution": True})
            return {**result, "run_id": self.run_id, "now": self.clock(), "synthetic": True}

    def message(self, payload):
        with self.lock:
            require_object(payload, {"text", "sender_id", "group_id", "account_id"})
            text, sender, group, account = (payload.get(key) for key in ("text", "sender_id", "group_id", "account_id"))
            if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                raise ValueError("请填写不超过 4000 字的模拟消息")
            if group not in GROUPS or account != self._account(group) or sender not in MERCHANTS:
                raise ValueError("接入账号、群与商户不匹配")
            if group not in self.sandbox.snapshot()["permissions"][sender]:
                raise PermissionError("当前商户没有此群的演练权限")
            identifier = "message-" + uuid.uuid4().hex
            event = {"event_id": identifier, "message_id": identifier, "scope": self.run_id, "type": "wechat.message",
                     "conversation_id": group, "sender_id": sender, "group_id": group, "account_id": account,
                     "occurred_at": self.clock(), "direction": "in", "synthetic": True,
                     "content": {"text": text, "media": []}}
            result = self.service.ingest(event)
            self.run()
            return {**result, "run_id": self.run_id, "synthetic": True}

    def advance(self, seconds):
        with self.lock:
            self.clock.advance(seconds)
            return self.run()

    def catalog(self, payload):
        with self.lock:
            require_object(payload, {"products", "permissions", "private_channels", "quantity_reliable", "faults"})
            if not payload:
                raise ValueError("请指定货盘或故障变化")
            changed = self.sandbox.mutate(payload)
            if set(payload) - {"faults"}:
                self.service.ingest({"event_id": "catalog-" + uuid.uuid4().hex, "scope": self.run_id,
                    "type": "catalog.changed", "occurred_at": self.clock(), "group_id": "", "synthetic": True})
                self.run()
            return {"catalog_version": changed["catalog_version"], "synthetic": True, "run_id": self.run_id}

    def reset(self, scenario_id, operator):
        with self.lock:
            identifier = require_operator(operator)
            scenario = next((item for item in SCENARIOS if item["id"] == scenario_id), None)
            if scenario is None:
                raise ValueError("演练场景不存在")
            previous = getattr(self, "run_id", None)
            run_id = "run-" + uuid.uuid4().hex[:24]
            self._load(run_id)
            for step in scenario["steps"]:
                self.message(step)
                self.advance(self.service.settings.batch_seconds + 1)
            self.management.put("run", run_id, {"run_id": run_id, "scenario_id": scenario_id, "synthetic": True,
                                                "operator": identifier, "previous_run_id": previous})
            self.management.put("current", "run", {"run_id": run_id})
            self._audit("simulation_created", identifier, {"scenario_id": scenario_id, "previous_run_id": previous}, management=True)
            return {"run_id": run_id, "previous_run_id": previous, "synthetic": True}

    def control(self, payload, operator):
        with self.lock:
            identifier = require_operator(operator, admin=True)
            require_object(payload, {"scope_type", "scope_id", "paused", "reason"})
            reason = require_reason(payload)
            kind, target = payload.get("scope_type"), payload.get("scope_id")
            valid = {"global": {"all"}, "group": set(GROUPS), "account": {"A01", "A02"}}
            if kind not in valid or not isinstance(target, str) or target not in valid[kind] or type(payload.get("paused")) is not bool:
                raise ValueError("暂停范围或状态无效")
            key = kind + ":" + target
            with self.management.transaction():
                before = self.management.get("control", key)
                result = self.management.put("control", key, {"scope_type": kind, "scope_id": target,
                    "paused": payload["paused"], "reason": reason, "operator": identifier, "at": self.clock()})
                self._audit("scope_control_changed", identifier, {"before": before, "after": result}, subject=key, management=True)
            if not payload["paused"]:
                for demand in self.store.list("demand"):
                    if demand["state"] not in TERMINAL:
                        self.service._refresh(demand, initial=False)
                self.run()
            return {**result, "blocked_by": self._blocked(target if kind == "group" else "G01" if target == "A01" else "G02" if target == "A02" else "")}

    def _policy_values(self, payload):
        require_object(payload, {"values", "expected_version", "reason"})
        current = self.policy()
        if type(payload.get("expected_version")) is not int or payload["expected_version"] != current["version"]:
            raise TradeConflict("策略版本已变化，请刷新后重新预览")
        patch = require_object(payload.get("values"), DEFAULT_POLICIES)
        values = {**current["values"], **patch}
        for key, value in values.items():
            if key == "automation_enabled":
                if type(value) is not bool:
                    raise ValueError("自动化开关必须为布尔值")
            elif type(value) is not int:
                raise ValueError("策略数值必须为整数")
        replace(self.service.settings, **{key: value for key, value in values.items() if key != "automation_enabled"})
        if values["followup_daily_limit"] > 100 or values["unanswered_limit"] > 100:
            raise ValueError("演练触达额度超出允许范围")
        return current, values

    def preview_policy(self, payload):
        with self.lock:
            current, values = self._policy_values(payload)
            changes = [{"key": key, "before": current["values"][key], "after": value}
                       for key, value in values.items() if current["values"][key] != value]
            affected = [action for action in self.store.actions(("queued",)) if action["kind"] in {"batch_work", "message", "backend", "refresh"}]
            return {"version": current["version"], "values": values, "changes": changes,
                    "affected_tasks": len(affected) if changes else 0, "affected_action_keys": [action["action_key"] for action in affected] if changes else []}

    def save_policy(self, payload, operator):
        with self.lock:
            identifier = require_operator(operator, admin=True)
            reason = require_reason(require_object(payload))
            current, values = self._policy_values(payload)
            preview = self.preview_policy(payload)
            if not preview["changes"]:
                return current
            history = [*current["history"], {"version": current["version"] + 1, "before": current["values"],
                       "after": values, "changes": preview["changes"], "reason": reason, "operator": identifier, "at": self.clock()}]
            with self.management.transaction():
                result = self.management.put("policy", "current", {"version": current["version"] + 1, "values": values, "history": history},
                                             expected_version=current["_version"])
                self._audit("policy_changed", identifier, history[-1], management=True)
            self.service.settings = replace(self.service.settings, **{key: value for key, value in values.items() if key != "automation_enabled"})
            with self.store.transaction():
                for batch in self.store.list("batch"):
                    if batch["state"] != "waiting" or batch["type"] != "wechat.message":
                        continue
                    quiet = max(event.get("occurred_at", batch["created_at"]) for event in batch["events"]) + values["batch_seconds"]
                    self.store.put("batch", batch["id"], {**batch, "quiet_at": quiet})
                    for action in self.store.actions(("queued",)):
                        if action["payload"].get("batch_id") == batch["id"] or action["action_key"] == "batch:" + batch["id"]:
                            self.store.reschedule(action["action_key"], quiet)
                for action in self.store.actions(("queued",)):
                    if action["payload"].get("followup"):
                        self.store.settle(action["action_key"], "cancelled", {"reason": "policy_reassessment", "synthetic": self.synthetic})
                        self.service._release_quota(action)
            self.run()
            return result

    def directory_update(self, kind, target, payload, operator):
        with self.lock:
            identifier = require_operator(operator, admin=True)
            require_object(payload, {"name"})
            name = payload.get("name")
            if kind not in {"account", "group", "merchant"} or not isinstance(name, str) or not name.strip() or len(name) > 100:
                raise ValueError("档案类型或名称无效")
            with self.management.transaction():
                directory = self.management.get("directory", "current")
                collection = {"account": "accounts", "group": "groups", "merchant": "merchants"}[kind]
                entity = next((item for item in directory[collection] if item["id"] == target), None)
                if entity is None:
                    raise KeyError(target)
                before = dict(entity)
                entity["name"] = name.strip()
                self.management.put("directory", "current", directory, expected_version=directory["_version"])
                self._audit("directory_changed", identifier, {"before": before, "after": entity}, subject=target, management=True)
            return entity

    def _entity(self, kind, identifier):
        if kind not in MATTER_KINDS:
            raise ValueError("事项类型无效")
        entity = self.store.action(identifier) if kind == "action" else self.store.get(kind, identifier)
        if entity is None:
            raise KeyError(identifier)
        return entity

    def decide(self, kind, identifier, payload, operator):
        with self.lock:
            actor = require_operator(operator)
            require_reason(require_object(payload))
            entity = self._entity(kind, identifier)
            if type(payload.get("expected_version")) is not int or payload["expected_version"] != entity["_version"]:
                raise TradeConflict("事项已变化，请刷新后重新决定")
            if kind == "issue" and entity.get("reason") == ISSUE_REASON:
                return self.service.decide(kind, identifier, payload, actor)
            if kind == "issue":
                target = self._entity(entity["kind"], entity["subject_id"])
                target_kind = entity["kind"]
                decision = payload.get("subject_decision", payload.get("decision"))
                if type(payload.get("subject_expected_version")) is not int:
                    raise TradeConflict("请同时核对关联事项版本")
            else:
                target, target_kind, decision = entity, kind, payload.get("decision")
            if target_kind == "action":
                if target["state"] in {"executing", "unknown", "submitted", "confirmed"}:
                    raise TradeConflict("动作已提交或结果未明，请先核对，不能取消或强制重试")
                if decision == "retry" and target["outcome"].get("definitely_not_sent") is not True and target["outcome"].get("definitely_not_executed") is not True:
                    raise TradeConflict("必须有未执行的核对证据才能重试")
            expected = payload.get("expected_versions", {})
            if not isinstance(expected, dict) or any(type(version) is not int for version in expected.values()):
                raise ValueError("合并来源版本必须为整数")
            parts = payload.get("parts", [])
            if not isinstance(parts, list) or any(not isinstance(part, dict) for part in parts):
                raise ValueError("拆分子事项格式无效")
            result = self.service.decide(kind, identifier, payload, actor)
            self.run()
            return self._entity("demand" if decision == "merge" else kind, result.get("id", identifier))

    def inspect_action(self, identifier, payload, operator):
        with self.lock:
            actor = require_operator(operator)
            require_object(payload, {"expected_version", "reason"})
            reason = require_reason(payload)
            action = self._entity("action", identifier)
            if type(payload.get("expected_version")) is not int or payload["expected_version"] != action["_version"]:
                raise TradeConflict("动作版本已变化，请刷新")
            if action["kind"] not in {"message", "backend"} or action["state"] not in {"submitted", "unknown", "blocked"}:
                raise ValueError("此动作当前无需核对")
            adapter = self.service.messenger if action["kind"] == "message" else self.service.backend
            outcome = adapter.inspect(action)
            if outcome.get("state") == "confirmed":
                self.store.settle(identifier, "confirmed", outcome)
                self.service._apply_action(self.store.action(identifier))
            elif outcome.get("definitely_not_sent") is True or outcome.get("definitely_not_executed") is True:
                self.store.settle(identifier, "blocked", outcome)
            self._audit("action_inspected", actor, {"reason": reason, "outcome": outcome}, subject=identifier, group=action["group_id"])
            return self.store.action(identifier)

    def detail(self, kind, identifier):
        with self.lock:
            entity = self._entity(kind, identifier)
            value = self.service.detail(kind, identifier)
            targets = [(kind, entity)]
            if kind == "issue":
                targets.append((entity["kind"], self._entity(entity["kind"], entity["subject_id"])))
            seen, batch_ids, subjects = set(), set(), {identifier}
            while targets:
                target_kind, target = targets.pop()
                identity = (target_kind, target.get("id", target.get("action_key")))
                if identity in seen:
                    continue
                seen.add(identity)
                subjects.add(identity[1])
                batch_ids.update(target.get("source_batch_ids", []))
                batch_ids.update(candidate for candidate in (target.get("batch_id"), target.get("last_batch_id"), target.get("payload", {}).get("batch_id")) if candidate)
                if target_kind == "batch":
                    batch_ids.add(target["id"])
                for source in [*target.get("merged_from", []), target.get("parent_demand_id")]:
                    if source and self.store.get("demand", source):
                        targets.append(("demand", self.store.get("demand", source)))
                if target_kind == "action":
                    for entry in target["payload"].get("entries", []):
                        demand = self.store.get("demand", entry["demand_id"])
                        if demand:
                            targets.append(("demand", demand))
            blockers = self._blocked(entity.get("group_id", ""))
            reply = self._wecom_reply_preview(entity) if kind == "demand" else {}
            return {**value, **reply, "synthetic": True, "account_id": self._account(entity.get("group_id", "")), "blocked_by": blockers,
                    "effective_paused": bool(entity.get("human_paused") or (not self.demand_group(entity) if kind == "demand" else blockers)),
                    "source_batches": self.service.source_batch_details(batch_ids),
                    "evidence": [item for item in self.store.evidence() if item["subject"] in subjects or item["subject"] in batch_ids]}

    def buyer_result(self, identifier, viewer):
        with self.lock:
            if viewer not in MERCHANTS:
                raise PermissionError("演练商户身份无效")
            result = self.store.get("result", identifier)
            if result is None:
                raise KeyError(identifier)
            permissions = self.sandbox.snapshot()["permissions"][viewer]
            demand = self.store.get("demand", result["demand_id"])
            groups = {demand.get("group_id")} if demand else set()
            if demand:
                groups.update(batch["group_id"] for source in demand.get("source_batch_ids", []) if (batch := self.store.get("batch", source)))
            if not groups.intersection(permissions):
                raise PermissionError("当前商户无权查看此求购范围")
            data = self.service.results(identifier, "viewer:" + viewer)
            latest_link = urlsplit(data["latest_link"]).path + "?viewer_id=" + viewer if data.get("latest_link") else None
            return {**data, "latest_link": latest_link, "synthetic": True, "viewer_id": viewer,
                    "products": [self._product(product) for product in data["products"]]}

    def _product(self, product):
        directory = self._directory()
        return {**product, "synthetic": True, "goods_url": "/goods/" + quote(product["id"], safe=""),
                "seller_name": next((item["name"] for item in directory["merchants"] if item["id"] == product["seller_id"]), product["seller_id"]),
                "group_name": next((item["name"] for item in directory["groups"] if item["id"] == product["group_id"]), product["group_id"]),
                "account_id": self._account(product.get("group_id", ""))}

    def buyer_goods(self, identifier, viewer):
        with self.lock:
            snapshot = self.sandbox.snapshot()
            if viewer not in MERCHANTS:
                raise PermissionError("演练商户身份无效")
            product = next((item for item in snapshot["products"] if item["id"] == identifier), None)
            if product is None:
                raise KeyError(identifier)
            if not self.service.backend._visible(snapshot, viewer, product):
                raise PermissionError("当前商户无权查看此商品")
            return {"product": self._product(product), "synthetic": True, "viewer_id": viewer, "queried_at": self.clock(),
                    "permission_checked": True, "quantity_reliable": snapshot["quantity_reliable"]}

    def snapshot(self, operator):
        with self.lock:
            require_operator(operator)
            state = self.service.state()
            for collection in ("demands", "publications", "issues", "batches", "actions"):
                state[collection] = [{**item, "synthetic": True, "account_id": self._account(item.get("group_id", "")),
                    "blocked_by": self._blocked(item.get("group_id", "")),
                    "effective_paused": bool(item.get("human_paused") or (not self.demand_group(item) if collection == "demands" else self._blocked(item.get("group_id", ""))))}
                    for item in state[collection]]
            messages = []
            for batch in self.store.list("batch"):
                for event in batch["events"]:
                    if event["type"] == "wechat.message":
                        messages.append({"id": event["event_id"], "text": event["content"]["text"], "sender_id": event["sender_id"],
                            "group_id": event["group_id"], "account_id": event["account_id"], "direction": "in", "at": event["occurred_at"],
                            "batch_id": batch["id"], "synthetic": True})
            catalog = self.sandbox.snapshot()
            for entry in catalog["inbox"]:
                payload = entry["payload"]
                messages.append({"id": entry["action_key"], "text": payload["text"], "sender_id": "automation",
                    "group_id": payload.get("group_id", ""), "account_id": self._account(payload.get("group_id", "")),
                    "conversation_id": payload["conversation_id"], "direction": "out", "at": entry["at"], "synthetic": True,
                    "receipt": entry["receipt"], "receiver_visible": False})
            evidence = [*self.store.evidence(), *self.management.evidence()]
            notifications = [{"id": "issue:" + item["id"], "title": item.get("text", item.get("reason", "需要人工处理")),
                "kind": "issue", "subject_id": item["id"], "at": item["updated_at"], "state": item["state"], "synthetic": True}
                for item in state["issues"]]
            notifications.extend({"id": item["event_key"], "title": {"policy_changed": "自动化策略已更新", "scope_control_changed": "运行范围已更新", "directory_changed": "本地档案已更新", "human_decision": "人工决定已记录"}.get(item["name"], "运行状态已更新"),
                "kind": item["name"], "subject_id": item["subject"], "at": item["created_at"], "state": "recorded", "synthetic": True}
                for item in evidence if item["name"] in {"policy_changed", "scope_control_changed", "directory_changed", "human_decision"})
            return {**state, "mode": "simulation", "synthetic": True, "run_id": self.run_id, "now": self.clock(),
                "operator": operator, "directory": self._directory(), "results": self.store.list("result"),
                "permissions": catalog["permissions"],
                "messages": sorted(messages, key=lambda item: (item["at"], item["id"])), "products": [self._product(item) for item in catalog["products"]],
                "evidence": evidence, "notifications": sorted(notifications, key=lambda item: item["at"], reverse=True),
                "policies": self.policy(), "controls": self.management.list("control"), "scenarios": copy.deepcopy(SCENARIOS),
                "readiness": {"mode": "simulation", "synthetic": True, "recognizer": "finite_local_rules", "external_calls": False,
                    "platform_configured": False, "messenger_configured": False, "feishu_enabled": False,
                    "sending_enabled": False, "local_synthetic_execution": True, "receiver_visible": False},
                "runs": self.management.list("run")}

    def export(self):
        with self.lock:
            return {"format": "gewei-workbench-evidence-v1", "synthetic": True,
                    "state": self.snapshot({"id": "export", "name": "演练导出", "role": "admin"}),
                    "catalog": self.sandbox.snapshot(), "runs": self.management.list("run")}
