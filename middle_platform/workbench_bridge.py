"""Workbench contract over the original service, adapters and durable work queues."""
from __future__ import annotations

import copy
import ipaddress
import math
import re
import uuid
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, urlsplit

from flask import jsonify, request, session

from .autoloop_client import AutoloopError
from .business import stable_id
from .contracts import IntegrationUnavailable, query_goods_snapshot, validate_snapshot
from .inbound import sandbox_product_reference
from .posting_compliance import ISSUE_REASON, REMINDER_KIND
from .sandbox_state import MERCHANTS
from .scoped_inventory import ScopedInventoryBackend
from .store import TradeConflict, TradeStore, encode
from .workbench_group_send import ConnectedGroupSends, ENTITY as GROUP_SEND_ENTITY, UNAVAILABLE
from .workbench_runtime import DEFAULT_POLICIES, WorkbenchBackend, WorkbenchRuntime, WorkbenchTradeService, require_object, require_operator, require_reason
from .workbench_simulation import DEFAULT_PRODUCTS, DIRECTORY, SCENARIOS


PREFIX = "/api/workbench/bridge"
SALE_FIELDS = ("id", "stock_id", "seller_id", "group_id", "quantity", "status", "version",
               "model", "capacity", "condition", "color", "price")


class MiddlePlatformWorkbench(WorkbenchRuntime):
    mode = "connected"

    def __init__(self, source, settings, lock, *, autoloop=None, dispatcher=None, notifications=None, manual_target_reader=None):
        self.source = source
        self.settings = settings
        self.lock = lock
        self.synthetic = settings.sandbox_enabled
        self.autoloop = autoloop
        self.dispatcher = dispatcher
        self.notifications = notifications
        self.manual_target_reader = manual_target_reader
        self.group_sends = None
        self.runtime_readiness = None
        directory = Path(settings.data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self.management = TradeStore(directory / "workbench-management.sqlite3", settings.scope + ":workbench")
        if settings.manual_group_notice_enabled or settings.manual_group_targeted_enabled or self.management.list(GROUP_SEND_ENTITY):
            self.group_sends = self.manual_notices()
        current = self.management.get("policy", "current")
        if current is None or settings.runtime_mode == "legacy" and not current["history"]:
            values = {key: getattr(self.service.settings, key) for key in DEFAULT_POLICIES if key != "automation_enabled"}
            defaults = {"automation_enabled": True, **values}
            if current is None or current["values"] != defaults:
                self.management.put("policy", "current", {"version": 1, "values": defaults, "history": []})
        if self.synthetic:
            source.workbench_manager = self
        self.bind(self.service)

    def manual_notices(self):
        return ConnectedGroupSends(self.management, self.settings.scope, lambda: self.settings,
            lambda: self.service.group_whitelist, backend=lambda: self.service.backend,
            target_reader=self.manual_target_reader, clock=lambda: self.clock())

    def recheck_group_product_post(self, identifier, payload, operator):
        require_operator(operator)
        with self.lock:
            return self.service.recheck_group_product_post(identifier, payload, operator)

    @property
    def service(self):
        return self.source.active["service"] if self.synthetic else self.source

    @property
    def store(self):
        return self.service.store

    @property
    def clock(self):
        return self.service.clock

    @property
    def sandbox(self):
        return self.source.active["state"] if self.synthetic else None

    @property
    def run_id(self):
        return self.source.run_id if self.synthetic else self.store.scope

    def bind(self, service):
        service.runtime = self
        service.workbench_control = self
        service.store.action_guard = self.action_allowed
        for outbound in (service.group_replies.outbound, service.posting.outbound):
            outbound.submission_guard = service._runtime_native_allowed
        values = {key: value for key, value in self.policy()["values"].items() if key != "automation_enabled"}
        service.settings = replace(service.settings, **values)

    def _audit(self, name, operator, data, *, subject="", group="", management=False):
        store = self.management if management else self.store
        store.audit("workbench:" + uuid.uuid4().hex, name, group, subject, "authenticated_operator",
                    {"operator": operator, "synthetic": self.synthetic, "run_id": self.run_id, **data})

    def _directory(self):
        if self.synthetic:
            value = copy.deepcopy(DIRECTORY)
            permissions = self.sandbox.snapshot()["permissions"]
            for group in value["groups"]:
                group["member_ids"] = [merchant for merchant, groups in permissions.items() if group["id"] in groups]
                group["account_ids"] = [group["account_id"]]
            for merchant in value["merchants"]:
                merchant["groups"] = permissions.get(merchant["id"], [])
        else:
            accounts, groups, merchants = {}, {}, {}
            for batch in self.store.list("batch"):
                for event in batch["events"]:
                    group, account = event.get("group_id", ""), event.get("account_id", "")
                    if account:
                        accounts.setdefault(account, {"id": account, "name": account, "group_ids": []})
                        if group and group not in accounts[account]["group_ids"]:
                            accounts[account]["group_ids"].append(group)
                    if group:
                        entry = groups.setdefault(group, {"id": group, "name": group, "member_ids": [], "account_ids": []})
                        if account and account not in entry["account_ids"]:
                            entry["account_ids"].append(account)
                merchant = batch.get("merchant_id")
                if merchant:
                    entry = merchants.setdefault(merchant, {"id": merchant, "name": merchant, "groups": []})
                    group = batch.get("group_id", "")
                    if group and group not in entry["groups"]:
                        entry["groups"].append(group)
                    if group in groups and merchant not in groups[group]["member_ids"]:
                        groups[group]["member_ids"].append(merchant)
            for group in groups.values():
                group["account_id"] = group["account_ids"][0] if len(group["account_ids"]) == 1 else ""
            value = {"accounts": list(accounts.values()), "groups": list(groups.values()), "merchants": list(merchants.values())}
        for collection, kind in (("accounts", "account"), ("groups", "group"), ("merchants", "merchant")):
            for item in value[collection]:
                name = self.management.get("directory_name", kind + ":" + item["id"])
                item.update(synthetic=self.synthetic)
                if name:
                    item["name"] = name["name"]
        for account in value["accounts"]:
            account["group_ids"] = [group["id"] for group in value["groups"] if account["id"] in group.get("account_ids", [])]
            account["status"] = "simulation" if self.synthetic else "observed"
        return value

    def _accounts(self, group):
        if self.synthetic:
            return {item["account_id"] for item in DIRECTORY["groups"] if item["id"] == group}
        return {event["account_id"] for batch in self.store.list("batch") for event in batch["events"]
                if event.get("group_id") == group and event.get("account_id")}

    def _account(self, group):
        accounts = self._accounts(group)
        return next(iter(accounts)) if len(accounts) == 1 else ""

    def demand_group(self, demand):
        identifiers = list(reversed(demand.get("source_batch_ids", [])))
        sources = [(batch.get("group_id", ""), batch.get("sender_id", ""), self._batch_account(batch)) for identifier in identifiers
                   if (batch := self.store.get("batch", identifier)) and self.service.group_work_current(batch)]
        if self.service.group_whitelist.managed and not self.service._entity_group_current(demand):
            return ""
        if not sources and demand.get("group_id"):
            sources = [(demand["group_id"], demand.get("sender_id", ""), None)]
        for group, sender, account in dict.fromkeys(sources):
            if self.service.group_whitelist.managed and group != demand["group_id"]:
                continue
            if not group or not self.group_allowed(group, account):
                continue
            if not sender:
                continue
            try:
                member = self.service.backend.resolve_member(sender, group)
            except (IntegrationUnavailable, PermissionError, TimeoutError, ConnectionError):
                continue
            if member.get("approved") is True and member.get("merchant_id") == demand["merchant_id"]:
                return group
        return ""

    def action_allowed(self, action):
        if action["kind"] == "notification" and self.service.runtime_send_after is not None:
            return self.service._runtime_notification_allowed(action)
        if action["kind"] == "orchestrator":
            return True
        if action["kind"] == "refresh":
            demand = self.store.get("demand", action["subject"])
            return bool(demand and not demand.get("human_paused") and
                        (self.demand_group(demand) or not demand.get("group_id") and self.group_allowed("")))
        if action["kind"] == "batch_work":
            batch = self.store.get("batch", action["payload"]["batch_id"])
            return bool(batch and not batch.get("human_paused") and
                        self.group_allowed(batch.get("group_id", ""), self._batch_account(batch)))
        if action["kind"] not in {"message", "backend", REMINDER_KIND}:
            return True
        if not self._action_scope_allowed(action):
            return False
        if self.action_before_control_start(action):
            return False
        if action["payload"].get("followup") and self.service._next_window() > self.clock():
            return False
        for entry in action["payload"].get("entries", []):
            demand = self.store.get("demand", entry["demand_id"])
            if demand and demand.get("group_id") and not self.demand_group(demand):
                return False
        return True

    def pending_input(self, service, merchant):
        return WorkbenchTradeService._pending_input(service, merchant)

    def next_window(self, service):
        return WorkbenchTradeService._next_window(service)

    def followups(self, service):
        return WorkbenchTradeService._followups(service)

    def _sale_snapshot(self, products, snapshot, payload):
        return {"products": sorted(({field: product.get(field) for field in SALE_FIELDS} for product in products), key=lambda item: item["id"]),
                "quantity_reliable": snapshot["quantity_reliable"], "permission_checked": snapshot["permission_checked"],
                **({"sandbox_inventory": WorkbenchBackend.sale_snapshot(self.sandbox.snapshot(), payload)} if self.synthetic else {})}

    def reserve_sale(self, key, payload, products, snapshot):
        if self.store.get("inventory_reservation", key) is None:
            self.store.put("inventory_reservation", key, {"payload_fingerprint": stable_id(payload),
                "snapshot": self._sale_snapshot(products, snapshot, payload), "synthetic": self.synthetic})

    def before_dispatch(self, service):
        WorkbenchTradeService._reassess_messages(service)
        for action in self.store.due(("backend",), limit=len(self.store.actions(("queued",)))):
            payload = action["payload"]
            if payload.get("operation") != "mark_sold" or not service.group_action_current(action):
                continue
            reservation = self.store.get("inventory_reservation", action["action_key"])
            publication = self.store.get("publication", payload.get("publication_id", ""))
            valid = False
            if reservation and publication and reservation["payload_fingerprint"] == stable_id(payload):
                try:
                    snapshot = service._sold_preflight(action)
                    products = snapshot["products"]
                    valid = encode(self._sale_snapshot(products, snapshot, payload)) == encode(reservation["snapshot"])
                except (IntegrationUnavailable, PermissionError, ValueError, TypeError, KeyError, OSError):
                    valid = False
            if not valid:
                outcome = {"state": "blocked", "reason": "货盘或权限已变化，原售出范围须重新核对", "definitely_not_executed": True,
                           "same_key_retry_allowed": False, "proof_basis": "local_preflight",
                           "synthetic": self.synthetic, "receiver_visible": False}
                self.store.settle(action["action_key"], "blocked", outcome)
                self.store.audit("sold-preflight:" + stable_id(action["action_key"], action["attempts"], action["_version"]),
                    "sold_preflight", action["group_id"], action["action_key"], "inventory_authority", outcome)
                service._issue("action", action["action_key"], "inventory_changed", outcome["reason"], action)

    def run(self):
        key = "workbench-maintenance:" + uuid.uuid4().hex
        action = self.store.queue(key, "orchestrator", "trade:decisions", {"id": key, "type": "trade.decision", "subject": "trade:decisions",
            "summary": "工作台更新后由原 Worker 重新评估", "detail": "{}"})
        return {"accepted": True, "action_key": action["action_key"], "state": action["state"], "run_id": self.run_id, "synthetic": self.synthetic}

    def control(self, payload, operator):
        with self.lock:
            identifier = require_operator(operator, admin=True)
            require_object(payload, {"scope_type", "scope_id", "paused", "reason", "expected_version"})
            require_reason(payload)
            directory = self._directory()
            valid = {"global": {"all"}, "group": {item["id"] for item in directory["groups"]}, "account": {item["id"] for item in directory["accounts"]}}
            kind, target = payload.get("scope_type"), payload.get("scope_id")
            if not isinstance(kind, str) or kind not in valid or not isinstance(target, str) or target not in valid[kind] or type(payload.get("paused")) is not bool:
                raise ValueError("暂停范围或状态无效")
            result, changed = self._write_control(payload, identifier)
            if changed:
                self.run()
            return {**result, "synthetic": self.synthetic, "blocked_by": self._control_blockers(kind, target)}

    def _policy_values(self, payload):
        require_object(payload, {"values", "expected_version", "reason"})
        current = self.policy()
        if type(payload.get("expected_version")) is not int or payload["expected_version"] != current["version"]:
            raise TradeConflict("策略版本已变化，请刷新后重新预览")
        values = {**current["values"], **require_object(payload.get("values"), DEFAULT_POLICIES)}
        for key, value in values.items():
            if key == "automation_enabled":
                valid = type(value) is bool
            elif key in {"batch_seconds", "aggregate_seconds"}:
                valid = type(value) in {int, float} and math.isfinite(value)
            else:
                valid = type(value) is int
            if not valid:
                raise ValueError("策略值格式无效")
        replace(self.service.settings, **{key: value for key, value in values.items() if key != "automation_enabled"})
        if values["followup_daily_limit"] > 100 or values["unanswered_limit"] > 100:
            raise ValueError("触达额度超出允许范围")
        return current, values

    def directory_update(self, kind, target, payload, operator):
        with self.lock:
            actor = require_operator(operator, admin=True)
            require_object(payload, {"name"})
            collection = {"account": "accounts", "group": "groups", "merchant": "merchants"}.get(kind)
            if collection is None:
                raise ValueError("档案类型无效")
            entry = next((item for item in self._directory()[collection] if item["id"] == target), None)
            if entry is None:
                raise KeyError(target)
            name = payload.get("name")
            if not isinstance(name, str) or not name.strip() or len(name) > 100:
                raise ValueError("名称无效")
            self.management.put("directory_name", kind + ":" + target, {"name": name.strip()})
            result = {**entry, "name": name.strip()}
            self._audit("directory_changed", actor, {"before": entry, "after": result}, subject=target, management=True)
            return result

    def detail(self, kind, identifier):
        result = super().detail(kind, identifier)
        return {**result, "synthetic": self.synthetic}

    def _require_sandbox(self):
        if not self.synthetic:
            raise ValueError("此中台运行禁止合成数据操作")

    def message(self, payload):
        self._require_sandbox()
        require_object(payload, {"text", "sender_id", "group_id", "account_id", "media"})
        text, sender, group = payload.get("text", ""), payload.get("sender_id"), payload.get("group_id")
        if (not isinstance(text, str) or len(text) > 4000 or not text.strip() and not payload.get("media")
                or sender not in MERCHANTS or group not in {"G01", "G02", "DM/" + str(sender)}):
            raise ValueError("模拟消息或会话无效")
        if group in {"G01", "G02"}:
            if payload.get("account_id") != self._account(group):
                raise ValueError("接入账号与群不匹配")
            if group not in self.sandbox.snapshot()["permissions"].get(sender, []):
                raise PermissionError("商户未获准进入此群")
        with self.lock:
            return {**self.source.message({"text": text, "sender": sender, "conversation": group, "media": payload.get("media", [])}),
                    "synthetic": True, "run_id": self.run_id}

    def advance(self, seconds):
        self._require_sandbox()
        with self.lock, self.source.lock:
            if self.store.actions(("executing",)):
                raise TradeConflict("请等待当前动作完成后推进时间")
            before = self.clock()
            after = self.clock.advance(seconds)
            self.source.record("clock_advanced", {"before": before, "after": after, "source": "workbench"})
            queued = self.run()
            return {**queued, "now": after, "business_time": after}

    def catalog(self, payload):
        self._require_sandbox()
        require_object(payload, {"products", "permissions", "private_channels", "quantity_reliable", "faults"})
        if not payload:
            raise ValueError("请指定货盘或故障变化")
        with self.lock:
            result = self.source.catalog(payload)
            return {**result, "synthetic": True, "run_id": self.run_id, "catalog_version": self.sandbox.snapshot()["catalog_version"]}

    def reset(self, scenario_id, operator):
        self._require_sandbox()
        actor = require_operator(operator)
        scenario = next((item for item in SCENARIOS if item["id"] == scenario_id), None)
        if scenario is None:
            raise ValueError("演练场景不存在")
        with self.lock:
            previous = self.run_id
            self.source.reset("workbench-" + uuid.uuid4().hex[:24], {"products": copy.deepcopy(DEFAULT_PRODUCTS)})
            for step in scenario["steps"]:
                text = re.sub(r"http://example\.local/goods/([A-Za-z0-9_,.-]+)",
                              lambda match: sandbox_product_reference(self.store.scope, match[1].split(",")), step["text"])
                self.message({**step, "text": text})
                self.source.clock.advance(self.service.settings.batch_seconds + 1)
            self.management.put("run", self.run_id, {"run_id": self.run_id, "scenario_id": scenario_id, "previous_run_id": previous,
                "synthetic": True, "operator": actor, "inputs_queued": len(scenario["steps"])})
            self._audit("simulation_created", actor, {"scenario_id": scenario_id, "previous_run_id": previous}, management=True)
            return {"run_id": self.run_id, "previous_run_id": previous, "synthetic": True, "inputs_queued": len(scenario["steps"])}

    def wakeup(self):
        self._require_sandbox()
        if self.autoloop is None:
            raise IntegrationUnavailable("原 Autoloop 尚未配置")
        try:
            forwarded = self.dispatcher.flush() if self.dispatcher else None
            result = self.autoloop.run("trade-maintenance", subject="sandbox:" + self.run_id, reason="workbench_wakeup")
        except AutoloopError:
            raise IntegrationUnavailable("原 Autoloop 请求结果待核实") from None
        self.source.record("manual_test_wakeup", {"result": result, "source": "workbench"})
        return {"accepted": True, "orchestrator": result, "forwarded": forwarded, "synthetic": True, "run_id": self.run_id}

    def _viewer(self, viewer):
        if not isinstance(viewer, dict):
            viewer = {"viewer_id": viewer, "credential": ""}
        credential, selected = viewer.get("credential", ""), viewer.get("viewer_id")
        if self.synthetic and not credential:
            if selected not in MERCHANTS:
                raise PermissionError("演练商户身份无效")
            credential = "viewer:" + selected
        if not credential:
            raise PermissionError("须提供买家认证凭据")
        authenticated = self.service.backend.authenticate_viewer(credential)
        if (not isinstance(authenticated, str) or not authenticated or authenticated != authenticated.strip()
                or len(authenticated) > 200 or any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in authenticated)
                or selected is not None and selected != authenticated):
            raise PermissionError("买家身份与凭据不匹配")
        return authenticated, credential

    def _product(self, product, viewer, source):
        link = self.service.backend.product_link([product["id"]], viewer)
        try:
            if (not isinstance(link, str) or not link or len(link) > 8192
                    or any(ord(character) < 33 or ord(character) == 127 for character in link)):
                raise ValueError("invalid product link")
            parsed = urlsplit(link)
            local = parsed.hostname == "localhost"
            if not local:
                try:
                    local = ipaddress.ip_address(parsed.hostname).is_loopback
                except ValueError:
                    local = False
            if (not parsed.netloc or parsed.username is not None or parsed.password is not None
                    or parsed.scheme != "https" and not (parsed.scheme == "http" and local and source["domain"] == "synthetic")):
                raise ValueError("unverified product link")
            parsed.port
        except (ValueError, TypeError):
            raise IntegrationUnavailable("platform product link could not be verified") from None
        return {**product, "synthetic": self.synthetic, "account_id": self._account(product.get("group_id", "")),
                "goods_url": link}

    def buyer_result(self, identifier, viewer):
        with self.lock:
            authenticated, credential = self._viewer(viewer)
            result = self.service.results(identifier, credential, expected_viewer_id=authenticated)
            return {**result, "synthetic": self.synthetic, "viewer_id": authenticated,
                    "products": [self._product(product, authenticated, result["query_receipt"]["source"])
                                 for product in result["products"]]}

    def buyer_goods(self, identifier, viewer):
        with self.lock:
            authenticated, _credential = self._viewer(viewer)
            snapshot = query_goods_snapshot(self.service.backend, authenticated, {}, queried_at=self.clock())
            product = next((item for item in snapshot["products"] if item["id"] == identifier), None)
            if product is None:
                raise KeyError(identifier)
            return {"product": self._product(product, authenticated, snapshot["query_receipt"]["source"]),
                    "synthetic": self.synthetic, "viewer_id": authenticated, "query_receipt": snapshot["query_receipt"],
                    "permission_checked": True, "quantity_reliable": snapshot["quantity_reliable"], "queried_at": self.clock()}

    def orchestrator(self):
        if self.autoloop is None:
            return {"configured": False, "connected": False}
        try:
            return {"configured": True, "connected": True, "state": self.autoloop.state()}
        except AutoloopError:
            return {"configured": True, "connected": False, "reason": "原 Autoloop 暂不可达"}

    def snapshot(self, operator):
        with self.lock, self.source.lock if self.synthetic else nullcontext():
            require_operator(operator)
            state = self.service.state()
            for collection, kind in (("demands", "demand"), ("publications", "publication"), ("issues", "issue"),
                                     ("batches", "batch"), ("actions", "action")):
                state[collection] = [{**item, "synthetic": self.synthetic, **self.matter_controls(kind, item)}
                    for item in state[collection]]
            messages = [{"id": event["event_id"], "text": event.get("content", {}).get("text", ""), "media": event.get("content", {}).get("media", []),
                         "sender_id": event.get("sender_id", ""), "group_id": event.get("group_id", ""), "conversation_id": event.get("conversation_id", ""),
                         "account_id": event.get("account_id") or self._account(event.get("group_id", "")), "direction": event.get("direction", "in"),
                         "at": event.get("occurred_at", batch["created_at"]), "batch_id": batch["id"], "synthetic": self.synthetic}
                        for batch in self.store.list("batch") for event in batch["events"] if event["type"] == "wechat.message"]
            catalog = self.sandbox.snapshot() if self.synthetic else {}
            for entry in catalog.get("inbox", []):
                payload = entry["payload"]
                messages.append({"id": entry["action_key"], "text": payload["text"], "sender_id": "automation", "group_id": payload.get("group_id", ""),
                    "account_id": self._account(payload.get("group_id", "")), "conversation_id": payload["conversation_id"], "direction": "out", "at": entry["at"],
                    "synthetic": True, "receipt": entry["receipt"], "receiver_visible": False})
            if not self.synthetic:
                for action in self.store.actions():
                    if action["kind"] != "message" or action["state"] not in {"submitted", "unknown", "confirmed"}:
                        continue
                    messages.append({"id": action["action_key"], "text": action["payload"].get("text", ""), "sender_id": "automation", "direction": "out",
                        "group_id": action["group_id"], "account_id": self._account(action["group_id"]), "conversation_id": action["payload"].get("conversation_id", ""),
                        "at": action["updated_at"], "state": action["state"], "receipt": action["outcome"], "synthetic": False,
                        "receiver_visible": action["outcome"].get("receiver_visible") is True})
            evidence = [*self.store.evidence(), *self.management.evidence()]
            readiness = {**self.service.settings.readiness(), "mode": self.mode, "synthetic": self.synthetic,
                "recognizer": "original_middle_platform", "local_synthetic_execution": False,
                "platform_mode": "synthetic" if self.synthetic else "configured_adapter" if self.settings.platform_url else "unconfigured",
                "messenger_mode": "synthetic" if self.synthetic else "configured_adapter" if self.settings.messenger_url else "unconfigured",
                "worker_path": "original_internal_run", "background_enabled": self.settings.background_enabled}
            if state.get("wecom_acceptance") == "purchase_preview":
                readiness.update(recognizer="phone_catalog_purchase_preview", worker_path="wecom_purchase_preview")
            if isinstance(self.service.backend, ScopedInventoryBackend):
                readiness.update(recognizer="phone_catalog_purchase", worker_path="local_trade_runner",
                                 inventory_data_source="sample", inventory_dataset_id=self.service.backend.dataset_id)
            if self.synthetic:
                readiness.update(model_requests=self.source.evidence.count(), model_request_budget=self.source.evidence.maximum,
                                 text_model=self.service.settings.model_name, vision_model=self.service.settings.vision_model_name,
                                 receiver_visible=False, real_platform_calls=0, real_wechat_calls=0, real_feishu_calls=0)
            if self.runtime_readiness is not None:
                readiness["runtime"] = self.runtime_readiness.snapshot(self)
            directory = self._directory()
            for account in directory["accounts"]:
                account["blocked_by"] = self._blocked("", account["id"])
            for group in directory["groups"]:
                blockers = self._blocked(group["id"])
                account_blockers = {identifier: self._blocked(group["id"], identifier) for identifier in group["account_ids"]}
                group.update(blocked_by=blockers, effective_paused=bool(blockers or account_blockers and all(account_blockers.values())),
                             account_blockers=account_blockers)
            notifications = [{"id": "issue:" + item["id"], "title": item.get("text", item.get("reason", "需要人工处理")), "kind": "issue",
                "subject_id": item["id"], "at": item["updated_at"], "state": item["state"], "synthetic": self.synthetic} for item in state["issues"]]
            notifications.extend({"id": item["event_key"], "title": item["name"], "kind": item["name"], "subject_id": item["subject"],
                "at": item["created_at"], "state": "recorded", "synthetic": self.synthetic} for item in evidence if item["name"] in
                {"policy_changed", "scope_control_changed", "directory_changed", "human_decision"})
            return {**state, "mode": self.mode, "synthetic": self.synthetic, "run_id": self.run_id, "now": self.clock(), "operator": operator,
                "directory": directory, "results": self.store.list("result"), "permissions": catalog.get("permissions", {}), "messages": sorted(messages, key=lambda item: (item["at"], item["id"])),
                "products": [self._product(item) for item in catalog.get("products", [])], "evidence": evidence, "notifications": sorted(notifications, key=lambda item: item["at"], reverse=True),
                "notification_delivery": [item for item in self.store.actions() if item["kind"] == "notification"], "policies": self.policy(), "controls": self.management.list("control"),
                "scenarios": copy.deepcopy(SCENARIOS) if self.synthetic else [], "runs": self.management.list("run"), "readiness": readiness,
                "orchestrator": self.orchestrator(), "connection": {"mode": self.mode, "component": "trade-middle-platform", "shared_store": True,
                    "scope": self.store.scope, "sandbox": self.synthetic},
                **({"clock_frozen": bool(self.source.clock.anchor.get("frozen")),
                    "trace": [{key: row[key] for key in ("trace_id", "kind", "run_id", "batch_id", "hub_run_id", "business_time", "real_time", "model") if key in row}
                              for row in self.source.evidence.rows(self.run_id)]} if self.synthetic else {})}

    def export(self):
        return {"format": "gewei-workbench-evidence-v1", "synthetic": self.synthetic,
                "state": self.snapshot({"id": self.settings.operator_id, "role": "admin"}),
                "catalog": self.sandbox.snapshot() if self.synthetic else None, "runs": self.management.list("run")}


def register_workbench_bridge(application, service, settings, require, body, run_lock, queue_notifications, *, manual_target_reader=None):
    manager = MiddlePlatformWorkbench(service, settings, run_lock, autoloop=application.extensions.get("autoloop"),
        dispatcher=application.extensions.get("dispatcher"), notifications=application.extensions.get("notifications"),
        manual_target_reader=manual_target_reader)
    application.extensions["workbench_bridge"] = manager

    def patrol_lock():
        return nullcontext() if not manager.synthetic and manager.service.group_whitelist.managed else run_lock

    def actor(payload=None):
        forwarded = (payload or {}).pop("_operator", None)
        if forwarded is None:
            return {"id": session["operator"], "role": "admin"}
        require_operator(forwarded)
        if len(forwarded["id"]) > 200 or any(ord(character) < 32 for character in forwarded["id"]):
            raise ValueError("操作员标识无效")
        return {"id": session["operator"] + "/" + forwarded["id"], "role": forwarded["role"]}

    def mutate(function, *arguments):
        payload = body()
        operator = actor(payload)
        with run_lock:
            result = function(*arguments, payload, operator)
            queue_notifications()
        return jsonify(result)

    @application.get(PREFIX + "/state")
    @require("operator")
    def bridge_state():
        return jsonify(manager.snapshot(actor()))

    @application.get(PREFIX + "/matters/<kind>/<identifier>")
    @require("operator")
    def bridge_detail(kind, identifier):
        return jsonify(manager.detail(kind, identifier))

    @application.post(PREFIX + "/matters/<kind>/<identifier>/decisions")
    @require("operator")
    def bridge_decide(kind, identifier):
        payload = body()
        operator = actor(payload)
        if (not manager.synthetic and service.group_whitelist.managed and kind == "issue"
                and payload.get("decision") == "mark_false_positive"):
            operator_id = require_operator(operator)
            require_reason(require_object(payload))
            with service.store.transaction():
                issue = service.store.get("issue", identifier)
                if issue is not None and issue.get("reason") == ISSUE_REASON:
                    return jsonify(service.decide(kind, identifier, payload, operator_id))
        with run_lock:
            result = manager.decide(kind, identifier, payload, operator)
            if kind != "issue" or result.get("reason") != ISSUE_REASON:
                queue_notifications()
        return jsonify(result)

    @application.post(PREFIX + "/matters/action/<identifier>/inspect")
    @require("operator")
    def bridge_inspect(identifier):
        return mutate(manager.inspect_action, identifier)

    @application.post(PREFIX + "/controls")
    @require("operator")
    def bridge_control():
        return mutate(manager.control)

    @application.post(PREFIX + "/policies/preview")
    @require("operator")
    def bridge_preview():
        return jsonify(manager.preview_policy(body()))

    @application.post(PREFIX + "/policies")
    @require("operator")
    def bridge_policy():
        return mutate(manager.save_policy)

    @application.get(PREFIX + "/settings/wecom-reply-templates")
    @require("operator")
    def bridge_wecom_reply_templates():
        with run_lock:
            return jsonify(manager.wecom_reply_templates())

    @application.put(PREFIX + "/settings/wecom-reply-templates")
    @require("operator")
    def bridge_save_wecom_reply_templates():
        payload = body()
        operator = actor(payload)
        with run_lock:
            return jsonify(manager.save_wecom_reply_templates(payload, operator))

    @application.post(PREFIX + "/directory/<kind>/<identifier>")
    @require("operator")
    def bridge_directory(kind, identifier):
        return mutate(manager.directory_update, kind, identifier)

    @application.get(PREFIX + "/wecom-group-arrivals")
    @require("operator")
    def bridge_wecom_group_arrivals():
        return jsonify(manager.wecom_group_arrivals(actor()))

    @application.post(PREFIX + "/group-product-posts/<identifier>/recheck")
    @require("operator")
    def bridge_recheck_group_product_post(identifier):
        payload = body()
        operator = actor(payload)
        with run_lock:
            return jsonify(manager.recheck_group_product_post(identifier, payload, operator))

    @application.post(PREFIX + "/wecom-group-arrivals/<identifier>/followed")
    @require("operator")
    def bridge_follow_wecom_group_arrival(identifier):
        payload = body()
        operator = actor(payload)
        return jsonify(manager.follow_wecom_group_arrival(identifier, payload, operator))

    @application.get(PREFIX + "/wecom-group-rules")
    @require("operator")
    def bridge_wecom_group_rules():
        with run_lock:
            return jsonify(manager.wecom_group_rules(actor()))

    @application.put(PREFIX + "/wecom-group-rules/settings")
    @require("operator")
    def bridge_save_wecom_group_rules():
        payload = body()
        operator = actor(payload)
        with run_lock:
            return jsonify(manager.save_wecom_group_rules(payload, operator))

    @application.put(PREFIX + "/wecom-group-rules/activation")
    @require("operator")
    def bridge_activate_wecom_group_rule():
        payload = body()
        operator = actor(payload)
        with run_lock:
            return jsonify(manager.activate_wecom_group_rule(payload, operator))

    @application.get(PREFIX + "/wecom-group-whitelist")
    @require("operator")
    def bridge_wecom_group_whitelist():
        forwarded = None
        if request.args:
            fields = ("operator_id", "operator_role")
            if set(request.args) != set(fields) or any(len(request.args.getlist(field)) != 1 for field in fields):
                raise ValueError("one workbench operator identity is required")
            forwarded = {"_operator": {"id": request.args["operator_id"], "role": request.args["operator_role"]}}
        with patrol_lock():
            return jsonify(manager.wecom_group_whitelist(actor(forwarded)))

    @application.put(PREFIX + "/wecom-group-whitelist")
    @require("operator")
    def bridge_save_wecom_group_whitelist():
        payload = body()
        operator = actor(payload)
        with patrol_lock():
            return jsonify(manager.save_wecom_group_whitelist(payload, operator))

    @application.get(PREFIX + "/wecom-patrol-members")
    @require("operator")
    def bridge_posting_roster():
        with patrol_lock():
            if request.args:
                group_ids = request.args.getlist("group_id")
                if set(request.args) != {"group_id"} or len(group_ids) != 1 or not group_ids[0]:
                    raise ValueError("one WeCom group_id selector is required")
                return jsonify(manager.posting_roster(actor(), group_ids[0]))
            return jsonify(manager.posting_roster(actor()))

    @application.put(PREFIX + "/wecom-patrol-members")
    @require("operator")
    def bridge_confirm_posting_roster():
        payload = body()
        operator = actor(payload)
        with patrol_lock():
            return jsonify(manager.confirm_posting_roster(payload, operator))

    @application.get(PREFIX + "/wecom-patrol-controls")
    @require("operator")
    def bridge_posting_controls():
        with patrol_lock():
            return jsonify(manager.posting_controls(actor()))

    @application.put(PREFIX + "/wecom-patrol-controls")
    @require("operator")
    def bridge_save_posting_control():
        payload = body()
        operator = actor(payload)
        with patrol_lock():
            try:
                return jsonify(manager.save_posting_control(payload, operator))
            except IntegrationUnavailable as error:
                if str(error).startswith("patrol_native_correction_21_missing:"):
                    return jsonify(error="原生整改提醒21尚未交付，已保存开关保持不变", reason="patrol_native_correction_21_missing"), 503
                raise

    @application.get(PREFIX + "/group-sends")
    @require("operator")
    def bridge_group_sends():
        forwarded = {"_operator": {"id": request.args.get("operator_id"), "role": request.args.get("operator_role")}}
        operator = actor(forwarded if request.args else None)
        with run_lock:
            if manager.group_sends is None:
                return jsonify(UNAVAILABLE)
            return jsonify(manager.group_sends.snapshot(operator,
                route_allowed=lambda route: manager.service.group_whitelist.permit(route, sending=True)))

    @application.post(PREFIX + "/group-sends")
    @require("operator")
    def bridge_submit_group_send():
        payload = body()
        operator = actor(payload)
        with run_lock:
            if manager.group_sends is None:
                raise IntegrationUnavailable("manual WeCom group submission is not configured")
            return jsonify(manager.group_sends.submit(payload, operator,
                route_allowed=lambda route: manager.service.group_whitelist.permit(route, sending=True)))

    @application.post(PREFIX + "/simulation/scenes")
    @require("operator")
    def bridge_scene():
        payload = body()
        operator = actor(payload)
        require_object(payload, {"scenario_id"})
        return jsonify(manager.reset(payload.get("scenario_id"), operator))

    @application.post(PREFIX + "/simulation/messages")
    @require("operator")
    def bridge_message():
        return jsonify(manager.message(body())), 202

    @application.post(PREFIX + "/simulation/catalog")
    @require("operator")
    def bridge_catalog():
        return jsonify(manager.catalog(body()))

    @application.post(PREFIX + "/simulation/advance")
    @require("operator")
    def bridge_advance():
        payload = require_object(body(), {"seconds"})
        return jsonify(manager.advance(payload.get("seconds")))

    @application.post(PREFIX + "/simulation/run")
    @require("operator")
    def bridge_run():
        require_object(body(), set())
        return jsonify(manager.wakeup())

    @application.get(PREFIX + "/export")
    @require("operator")
    def bridge_export():
        return jsonify(manager.export())

    def viewer():
        if set(request.args) - {"viewer_id"} or any(len(request.args.getlist(key)) != 1 for key in request.args):
            raise PermissionError("买家查询参数无效")
        authorization = request.headers.get("Authorization", "")
        if authorization and (not authorization.startswith("Bearer ") or len(authorization.split()) != 2):
            raise PermissionError("买家认证无效")
        return {"viewer_id": request.args.get("viewer_id"), "credential": authorization[7:] if authorization else ""}

    @application.get(PREFIX + "/buyer/results/<identifier>")
    @require("operator")
    def bridge_buyer_result(identifier):
        return jsonify(manager.buyer_result(identifier, viewer()))

    @application.get(PREFIX + "/buyer/goods/<identifier>")
    @require("operator")
    def bridge_buyer_goods(identifier):
        return jsonify(manager.buyer_goods(identifier, viewer()))
