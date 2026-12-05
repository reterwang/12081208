"""Trade orchestration over trusted platform contracts and a durable outbox."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any

from .contracts import (FILTER_KEYS, STRUCTURED_CONDITION_KEYS, IntegrationUnavailable, exact_match, membership_receipt, membership_snapshot,
                        normalize_filters, query_goods_snapshot, query_unavailable, resolve_product_reference_snapshot,
                        sale_permission_snapshot, sale_versions, sold_receipt, validate_filters, validate_snapshot)
from .group_product_csv import GroupTestInventory
from .inbound import is_wecom_recovery, select_source_references, source_message_evidence
from .group_product_posts import GroupProductPosts
from .posting_compliance import GroupPostingCompliance, ISSUE_REASON, REMINDER_KIND, valid_id, wecom_event_id
from .posting_publication import PostingPublication
from .posting_roster import PostingRoster
from .store import TradeConflict, TradeStore, encode
from .wecom_group_arrival_push import WeComGroupArrivalPush
from .wecom_group_outbound import WeComGroupOutbound
from .wecom_group_replies import WeComGroupReplies
from .wecom_group_rules import WeComGroupRules, _coordinates
from .wecom_group_whitelist import WeComGroupWhitelist, wecom_group_route_file_reader
from .wecom_new_seller import WeComNewSeller
from .wecom_test_purchase_quote import WeComTestPurchaseQuotes


BEIJING = timezone(timedelta(hours=8))
TERMINAL = frozenset({"completed", "cancelled", "split", "merged"})
SIMPLE_BUY_CONDITION = re.compile(
    r"求购[ \t]*(?:iPhone[ \t]*)?(?:15|16)[ \t]*Pro[ \t]*(?P<condition>靓机)"
    r"(?:[ \t]*[，,][ \t]*最高[ \t]*[0-9]+(?:\.[0-9]+)?[ \t]*元)?"
    r"(?:[ \t]*[，,][ \t]*要[ \t]*[1-9][0-9]*[ \t]*台)?[ \t]*[。.]?",
    re.IGNORECASE,
)


def stable_id(*parts: Any) -> str:
    """Generate a bounded identity without exposing sender identifiers."""
    return hashlib.sha256(encode(parts).encode("utf-8")).hexdigest()[:40]


class TradeService:
    """Recognize batches once, preserve decisions and verify side effects."""

    def __init__(self, store: TradeStore, backend, messenger, recognizer, settings, clock=time.time, *,
                 posting_classifier=None, group_product_reader=None, group_rule_routes=(), group_rule_catalog=None,
                 group_rule_reply=None, group_rule_outbound=None, new_seller_reader=None, posting_roster_reader=None,
                 posting_product_reader=None, posting_outbound=None, group_route_reader=None):
        if store.scope != settings.scope:
            raise ValueError("store and deployment scopes must match")
        self.store = store
        self.backend = backend
        self.messenger = messenger
        self.recognizer = recognizer
        self.settings = settings
        self.clock = clock
        self.workbench_control = None
        self.runtime_readiness = None
        self.runtime_send_after = None
        if group_route_reader is None and settings.wecom_group_routes_file:
            group_route_reader = wecom_group_route_file_reader(settings.wecom_group_routes_file)
        self.group_whitelist = WeComGroupWhitelist(store, clock, mode=settings.wecom_group_mode, reader=group_route_reader)
        test_inventory = None
        if settings.group_test_inventory_file:
            if any((group_product_reader, group_rule_routes, group_rule_catalog, group_rule_reply,
                    group_rule_outbound, new_seller_reader)):
                raise ValueError("CSV test inventory cannot be combined with another group rule integration")
            route = {"scope": settings.scope, "group_id": settings.posting_group_id,
                     "account_id": settings.posting_account_id, "binding_id": settings.posting_binding_id}
            group_rule_routes = (route,)
            test_inventory = GroupTestInventory(settings.group_test_inventory_file, route, self.clock)
        self.posting = GroupPostingCompliance(self, posting_classifier, PostingRoster(self, posting_roster_reader),
                                              PostingPublication(posting_product_reader),
                                              WeComGroupOutbound(store, clock, posting_outbound,
                                                                 self.wecom_source_current if self.group_whitelist.managed else None))
        self.group_product_posts = GroupProductPosts(self, group_product_reader,
                                                     test_route=test_inventory.route if test_inventory else None)
        self.group_rules = WeComGroupRules(self, group_rule_routes, group_rule_catalog, group_rule_reply,
                                          test_inventory=test_inventory)
        self.group_replies = WeComGroupReplies(self, group_rule_outbound)
        self.test_purchase_quotes = WeComTestPurchaseQuotes(self)
        self.group_arrival_push = WeComGroupArrivalPush(self)
        self.new_seller = WeComNewSeller(self, new_seller_reader)

    @staticmethod
    def _group_related(row):
        conversation = row.get("conversation_id")
        return bool(row.get("group_id") or isinstance(conversation, str) and conversation.startswith("R:"))

    def _input_epoch(self, event):
        if event.get("type") == "wechat.message" and event.get("conversation_id") != event.get("group_id"):
            return None
        occurred = event.get("occurred_at")
        if type(occurred) not in (int, float) or not 0 < occurred <= self.clock() + 5:
            return None
        epoch = self.group_whitelist.epoch(_coordinates(event))
        return epoch["id"] if epoch and occurred > epoch["started_at"] else None

    def wecom_source_current(self, event, *, sending=False, expected_epoch=None):
        if sending and is_wecom_recovery(event):
            return False
        if not self.group_whitelist.managed:
            return True
        if sending and self.group_whitelist.mode != "production":
            return False
        with self.store.transaction():
            epoch = self._input_epoch(event)
            if epoch is None or expected_epoch is not None and epoch != expected_epoch:
                return False
            source = self.store.event_record(event["event_id"])
            return bool(source and source["payload"] == event and source["result"].get("wecom_epoch") == epoch)

    @staticmethod
    def _wecom_recovery_batch(batch):
        return bool(batch and any(is_wecom_recovery(event) for event in batch.get("events", ())))

    def group_work_current(self, batch, *, sending=False):
        if sending and self._wecom_recovery_batch(batch):
            return False
        if not self.group_whitelist.managed or not self._group_related(batch):
            return True
        source = next(iter(batch["events"]), None)
        return bool(source and batch.get("wecom_epoch") and source.get("group_id") == batch.get("group_id")
                    and self.wecom_source_current(source, sending=sending, expected_epoch=batch["wecom_epoch"]))

    def _source_batch(self, entity):
        if not entity:
            return None
        if "events" in entity:
            return entity
        return self.store.get("batch", entity.get("batch_id", entity.get("last_batch_id", "")))

    def _entity_group_current(self, entity, *, sending=False):
        if not self._group_related(entity) or not (sending or self.group_whitelist.managed):
            return True
        batch = self._source_batch(entity)
        if sending and self._wecom_recovery_batch(batch):
            return False
        if not self.group_whitelist.managed:
            return True
        return bool(batch and batch["group_id"] == entity.get("group_id") and self.group_work_current(batch, sending=sending))

    def _same_group_work(self, first, second):
        if first.get("group_id") and second.get("group_id") and first["group_id"] != second["group_id"]:
            return False
        if not self.group_whitelist.managed or not (self._group_related(first) or self._group_related(second)):
            return True
        return bool(first.get("wecom_epoch") and first["wecom_epoch"] == second.get("wecom_epoch"))

    def recheck_group_product_post(self, identifier, payload, operator):
        if (not isinstance(operator, dict) or not valid_id(operator.get("id"))
                or operator.get("role") not in {"admin", "operator"}):
            raise PermissionError("当前角色无权复核群货盘")
        if (not isinstance(payload, dict) or set(payload) != {"expected_revision"}
                or not isinstance(payload["expected_revision"], str)):
            raise ValueError("复核仅接受当前原帖的证据版本")
        posts = self.group_product_posts
        with self.store.transaction():
            original = posts.get(identifier)
            if original is None:
                raise KeyError(identifier)
            if payload["expected_revision"] != posts.revision(original) or not posts.current(original):
                raise TradeConflict("原帖、证据或群白名单已变化，请刷新后重新复核")
        posts.recheck(identifier)
        with self.store.transaction():
            original = posts.get(identifier)
            if original is None:
                raise KeyError(identifier)
            return posts.public(original)

    def _recovered_action_source(self, action, batch):
        return self._wecom_recovery_batch(batch) or any(
            self._wecom_recovery_batch(self._source_batch(self.store.get("demand", entry["demand_id"])))
            for entry in action["payload"].get("entries", ()))

    def _runtime_fresh_event(self, event_id, route=None, *, after=None):
        after = self.runtime_send_after if after is None else after
        if after is None:
            return False
        source = self.store.event_record(event_id)
        if not source or source["result"].get("accepted") is not True or source["result"].get("ignored"):
            return False
        event = source["payload"]
        occurred = event.get("occurred_at")
        return (not is_wecom_recovery(event) and source["created_at"] > after
                and event.get("direction", "in") == "in" and type(occurred) in (int, float)
                and after < occurred <= self.clock() + 5
                and (route is None or _coordinates(event) == route and event.get("type") == "wechat.message"))

    def _runtime_fresh_batch(self, batch):
        return bool(batch and batch.get("events") and all(
            self._runtime_fresh_event(event["event_id"]) for event in batch["events"]))

    @property
    def _execution_control(self):
        runtime = getattr(self, "runtime", None)
        return runtime if hasattr(runtime, "execution_after") else None

    def _runtime_native_allowed(self, identity):
        route = identity["route"]
        control = self._execution_control
        after = self.runtime_send_after if self.runtime_send_after is not None else float("-inf")
        if control is not None and not control.group_allowed(route["group_id"], route["account_id"]):
            return False
        sources = {field for field in ("purchase_event_id", "arrival_event_id", "source_event_id", "trigger") if field in identity}
        if sources == {"purchase_event_id", "arrival_event_id"}:
            trigger = identity["arrival_event_id"]
        elif sources == {"purchase_event_id"}:
            trigger = identity["purchase_event_id"]
        elif sources == {"source_event_id"}:
            trigger = identity["source_event_id"]
        elif sources == {"trigger"}:
            trigger = identity["trigger"]["event_id"]
        else:
            return False
        if control is not None:
            purchase = identity.get("purchase_event_id", "")
            decision = self.store.get(self.group_rules.decision_kind, purchase)
            demand = self.store.get("demand", decision["demand_id"]) if decision and decision.get("demand_id") else None
            receipts = (self.store.event_record(identifier) or {} for identifier in dict.fromkeys((trigger, purchase)) if identifier)
            batches = [self.store.get("batch", receipt.get("result", {}).get("batch_id", "")) for receipt in receipts]
            subjects = [subject for subject in (demand, *batches) if subject]
            if any(subject.get("human_paused") for subject in subjects):
                return False
            after = max(after, control.execution_after(route["group_id"], route["account_id"], subjects))
        return after == float("-inf") or self._runtime_fresh_event(trigger, route, after=after)

    def _runtime_notification_allowed(self, action):
        if action["created_at"] <= self.runtime_send_after:
            return False
        issue = self.store.get("issue", action["subject"])
        if not issue or issue["created_at"] <= self.runtime_send_after:
            return False
        evidence = issue.get("evidence_ids", [])
        if evidence:
            return all(self._runtime_fresh_event(event_id) for event_id in evidence)
        subject = self.store.get(issue["kind"], issue["subject_id"])
        if issue["kind"] == "action":
            action_source = self.store.action(issue["subject_id"])
            subject = self.store.get("batch", action_source["payload"].get("batch_id", "")) if action_source else None
        return bool(subject and self._runtime_fresh_batch(self._source_batch(subject)))

    def group_action_current(self, action, *, sending=True):
        payload = action["payload"]
        batch = self.store.get("batch", payload.get("batch_id", ""))
        if sending and self._recovered_action_source(action, batch):
            return False
        if sending and self.runtime_send_after is not None and (
                action["created_at"] <= self.runtime_send_after or not self._runtime_fresh_batch(batch)
                or any(not self._runtime_fresh_batch(self._source_batch(self.store.get("demand", entry["demand_id"])))
                       for entry in payload.get("entries", ()))):
            return False
        if not self.group_whitelist.managed:
            return True
        if not any(self._group_related(row) for row in (action, payload, batch or {})):
            return True
        if (not batch or not batch.get("group_id") or not self.group_work_current(batch, sending=sending)
                or batch["group_id"] != action["group_id"] or batch["group_id"] != payload.get("group_id")):
            return False
        route = _coordinates(batch["events"][0])
        if action["kind"] == "message" and (payload["conversation_id"] != route["group_id"]
                                            or _coordinates(payload) != route):
            return False
        for entry in payload.get("entries", []):
            source = self._source_batch(self.store.get("demand", entry["demand_id"]))
            if not source or not self._same_group_work(batch, source):
                return False
        return True

    def ingest(self, event: dict) -> dict:
        """Persist a scoped event and one stable orchestrator work item."""
        self._validate_event(event)
        original = {field: value for field, value in event.items() if field != "delivery_mode"}
        recovered = is_wecom_recovery(event)
        with self.store.transaction():
            prior = self.store.event_record(event["event_id"])
            if prior:
                previously_saved = {field: value for field, value in prior["payload"].items() if field != "delivery_mode"}
                expected = ({"ignored_digest": stable_id(original)} if prior["result"].get("ignored") == "wecom_group_not_active"
                            and "ignored_digest" in previously_saved else original)
                if encode(previously_saved) != encode(expected):
                    raise TradeConflict("event identity was reused with different content")
                return {**prior["result"], "duplicate": True}
            group_work = self.group_whitelist.managed and event["type"] != "catalog.changed" and self._group_related(event)
            epoch = self._input_epoch(event) if group_work else None
            if group_work and epoch is None:
                result = {"accepted": True, "ignored": "wecom_group_not_active", "event_id": event["event_id"]}
                self.store.finish_event(event["event_id"], {"ignored_digest": stable_id(original)}, result)
                return result
            group_grant = {"wecom_epoch": epoch} if epoch else {}
            if event.get("direction", "in") == "out":
                self.store.put("outbound_observation", event["event_id"], {"event": event, "state": "pending", "observed_at": self.clock(), **group_grant})
                for batch in self.store.list("batch"):
                    if (batch["conversation_id"] == event.get("conversation_id") and batch["state"] == "waiting"
                            and (not self.group_whitelist.managed or batch.get("wecom_epoch") == epoch)):
                        self.store.put("batch", batch["id"], {**batch, "closed_by_outbound": event["event_id"]})
                self.store.audit("outbound:" + event["event_id"], "outbound_observed", event.get("group_id", ""), event["event_id"],
                                 "channel_outbound", {"conversation_id": event.get("conversation_id", ""), "message_id": event.get("message_id", "")})
                result = {"accepted": True, "ignored": "outbound", "event_id": event["event_id"], **group_grant}
                self.store.finish_event(event["event_id"], event, result)
                return result
            subject = "trade:" + stable_id(self.store.scope, event.get("conversation_id", ""), event.get("sender_id", ""))
            isolated = self.group_rules.isolate_purchase_source(event)
            occurred = event.get("occurred_at")
            fresh = (self.runtime_send_after is not None and not recovered and type(occurred) in (int, float)
                     and self.runtime_send_after < occurred <= self.clock() + 5)
            control_after = (self._execution_control.execution_after(event.get("group_id", ""), event.get("account_id"))
                             if self._execution_control is not None else float("-inf"))
            control_fresh = (not recovered and self.clock() > control_after and type(occurred) in (int, float)
                             and control_after < occurred <= self.clock() + 5)
            pending = [item for item in self.store.list("batch") if item["subject"] == subject
                       and item["state"] == "waiting" and item["type"] == event["type"]
                       and self._wecom_recovery_batch(item) == recovered
                       and item.get("wecom_epoch") == epoch
                       and all(item["events"][0].get(field, "") == event.get(field, "")
                               for field in ("group_id", "account_id", "binding_id"))
                       and not item.get("closed_by_outbound") and not item.get("group_rule_isolated")
                       and (self.runtime_send_after is None or self._runtime_fresh_batch(item) == fresh)
                       and (control_after == float("-inf") or all(
                            self._runtime_fresh_event(previous["event_id"], after=control_after)
                            for previous in item["events"]) == control_fresh)
                       and item["quiet_at"] >= self.clock()]
            batch = pending[-1] if pending and not isolated and event["type"] == "wechat.message" else None
            if batch is None:
                identifier = stable_id(self.store.scope, event["event_id"])
                batch = {"id": identifier, "subject": subject, "type": event["type"], "state": "waiting",
                         "events": [], "conversation_id": event.get("conversation_id", ""),
                         "group_id": event.get("group_id", ""), "sender_id": event.get("sender_id", ""), **group_grant}
                if isolated:
                    batch["group_rule_isolated"] = True
            batch["events"].append(event)
            if gate := self.new_seller.intake_gate(event):
                batch.setdefault("new_seller_intake", {})[event["event_id"]] = gate
            batch["quiet_at"] = float(self.clock()) + (self.settings.batch_seconds if event["type"] == "wechat.message" else 0)
            batch = self.store.put("batch", batch["id"], batch)
            key = "batch:" + batch["id"]
            payload = {"id": key, "type": "trade.work", "subject": subject, "summary": "处理贸易事项",
                       "detail": encode({"batch_id": batch["id"]})}
            self.store.queue(key, "orchestrator", subject, payload, batch["quiet_at"], batch["group_id"])
            self.store.reschedule(key, batch["quiet_at"])
            work_key = "process:" + batch["id"]
            self.store.queue(work_key, "batch_work", subject, {"batch_id": batch["id"]}, batch["quiet_at"], batch["group_id"])
            self.store.reschedule(work_key, batch["quiet_at"])
            result = {"accepted": True, "event_id": event["event_id"], "batch_id": batch["id"], "quiet_at": batch["quiet_at"], **group_grant}
            self.store.finish_event(event["event_id"], event, result)
            self.store.audit("event:" + event["event_id"], "message_received" if event["type"] == "wechat.message" else event["type"],
                             batch["group_id"], batch["id"], "channel", {"event_id": event["event_id"]})
            self.posting.stage(event, batch["id"])
            self.group_rules.observe(event)
            return result

    def run(self, context: dict) -> dict:
        """Consume ready batches and due work using the Autoloop Result schema."""
        later = []
        maintenance = context.get("_rule") == "trade-maintenance"
        stage = self.runtime_readiness.stage if self.runtime_readiness else lambda _name, operation: operation()
        completed = (stage("batches", lambda: self._run_batches(context, later, maintenance)) or {}).get("completed", 0)
        stage("maintenance", self._maintain_publications)
        stage("refresh", self._refresh_due)
        stage("followups", self._followups)
        stage("coalesce", self._coalesce_seller_links)
        stage("dispatch", self._dispatch)
        if stage("patrol", lambda: self.posting.run(maintenance=maintenance)):
            later.append(self._later("posting-compliance", self.clock() + 1, "继续核查授权贸易群发言"))
        group_rule_due = stage("first_lookup", self.group_rules.run)
        stage("first_reply", self.group_replies.run)
        if self.runtime_readiness is None:
            self.test_purchase_quotes.run()
        arrival_due = stage("arrivals", self.group_arrival_push.run)
        stage("new_seller", self.new_seller.run)
        if arrival_due:
            later.insert(0, self._later("wecom-group-arrival-push", min(arrival_due), "复核企微同日到货"))
        if group_rule_due:
            later.insert(0, self._later("wecom-group-purchase-rules", min(group_rule_due), "等待企微求购查货判定"))
        for demand in self.store.list("demand"):
            if (demand.get("pending_since") is not None and demand["state"] == "active" and not demand.get("pending_notification")
                    and self._entity_group_current(demand, sending=True)):
                at = max(demand["pending_since"] + self.settings.aggregate_seconds, self._next_window())
                if at > self.clock():
                    later.append(self._later("demand:" + demand["id"], at, "聚合新增匹配并遵守需求触达时段"))
        result = {"outcome": "done" if completed else "nothing", "summary": f"已处理 {completed} 个贸易批次；业务与送达状态见工作台"}
        if later:
            result["later"] = list({item["key"]: item for item in later}.values())[:10]
        return result

    def _run_batches(self, context, later, maintenance):
        requested = set()
        for event in context.get("events", []):
            try:
                detail = json.loads(event.get("detail", "{}"))
            except (ValueError, TypeError):
                continue
            if isinstance(detail, dict) and isinstance(detail.get("batch_id"), str):
                requested.add(detail["batch_id"])
        for action in self.store.actions(("executing",)):
            if action["kind"] in {"batch_work", "refresh", "message", "backend"}:
                self.store.recover_expired(action["action_key"])
        if self.runtime_readiness:
            self.runtime_readiness.stage("reconciliation", self._reconcile_outbounds)
        else:
            self._reconcile_outbounds()
        completed = 0
        for batch in self.store.list("batch"):
            if batch["state"] not in {"waiting", "processing"}:
                continue
            if not self.group_work_current(batch):
                self._cancel_group_batch(batch)
                continue
            if batch.get("human_paused"):
                continue
            if maintenance and batch["type"] == "wechat.message":
                self._wake_batch(batch)
                continue
            if batch["quiet_at"] > self.clock():
                if not requested or batch["id"] in requested:
                    later.append(self._later("batch:" + batch["id"], batch["quiet_at"], "等待本商户图文批次静默结束"))
                continue
            key = self._work_key(batch)
            action = self.store.action(key)
            if action and action["state"] == "unknown":
                self.store.settle(key, "queued", {"internal_resume": True})
            claimed = self.store.claim(key)
            if claimed:
                try:
                    self._process_batch(batch)
                except IntegrationUnavailable as exc:
                    self._issue("batch", batch["id"], "integration_unavailable", str(exc), batch)
                    batch = self.store.get("batch", batch["id"])
                    self.store.put("batch", batch["id"], {**batch, "state": "blocked"})
                    self.store.settle(key, "blocked", {"reason": str(exc)}, token=claimed["lease_token"])
                except (ValueError, TypeError, KeyError) as exc:
                    self._issue("batch", batch["id"], "recognition_invalid", type(exc).__name__, batch)
                    batch = self.store.get("batch", batch["id"])
                    self.store.put("batch", batch["id"], {**batch, "state": "blocked"})
                    self.store.settle(key, "blocked", {"reason": "invalid structured recognition"}, token=claimed["lease_token"])
                else:
                    self.store.settle(key, "confirmed", {"processed": True}, token=claimed["lease_token"])
                completed += 1
        return {"completed": completed}

    def _validate_event(self, event: dict) -> None:
        if not isinstance(event, dict) or event.get("scope") != self.store.scope:
            raise PermissionError("event scope does not match deployment")
        if event.get("type") not in {"wechat.message", "catalog.changed", "membership.changed"}:
            raise ValueError("unsupported event type")
        if not isinstance(event.get("event_id"), str) or not 1 <= len(event["event_id"]) <= 200:
            raise ValueError("invalid event identity")
        if event.get("direction", "in") not in {"in", "out"}:
            raise ValueError("invalid event direction")
        if "delivery_mode" in event:
            group, binding, account, message, sender = (event.get(field) for field in
                ("group_id", "binding_id", "account_id", "message_id", "sender_id"))
            if (not is_wecom_recovery(event) or event["type"] != "wechat.message" or event.get("direction") != "in"
                    or not all(valid_id(value) for value in (group, binding, account, message, sender))
                    or not group.startswith("R:") or event.get("conversation_id") != group or sender == account
                    or event["event_id"] != wecom_event_id(binding, account, group, message)
                    or type(event.get("occurred_at")) is not int or not 0 < event["occurred_at"] <= 9_999_999_999):
                raise ValueError("invalid recovered WeCom inbound event")
        if event["type"] == "wechat.message":
            for key in ("conversation_id", "sender_id"):
                if not isinstance(event.get(key), str) or not event[key]:
                    raise ValueError("message requires conversation and sender")
            content = event.get("content")
            if not isinstance(content, dict) or not isinstance(content.get("text", ""), str) or len(content.get("text", "")) > 100000:
                raise ValueError("invalid message content")
            if not isinstance(content.get("media", []), list):
                raise ValueError("invalid message media")
        encode(event)

    def _wake_batch(self, batch: dict) -> None:
        for action in self.store.actions(("queued", "executing", "submitted", "unknown")):
            if action["kind"] != "orchestrator":
                continue
            detail = json.loads(action["payload"].get("detail", "{}"))
            if detail.get("batch_id") == batch["id"]:
                return
        key = "batch-resume:" + stable_id(batch["id"], batch.get("recognition_revision", 0), batch["quiet_at"])
        self.store.queue(key, "orchestrator", batch["subject"], {"id": key, "type": "trade.work", "subject": batch["subject"],
            "summary": "恢复待处理贸易批次", "detail": encode({"batch_id": batch["id"]})}, max(self.clock(), batch["quiet_at"]), batch["group_id"])

    def _refresh_due(self) -> None:
        for action in self.store.actions(("unknown",)):
            if action["kind"] == "refresh":
                self.store.settle(action["action_key"], "queued", {"internal_resume": True})
        for action in self.store.due(("refresh",)):
            claimed = self.store.claim(action["action_key"])
            if not claimed:
                continue
            demand = self.store.get("demand", action["subject"])
            if demand:
                self._refresh(demand, initial=False)
            self.store.settle(action["action_key"], "confirmed", {"refreshed": demand is not None}, token=claimed["lease_token"])

    def _resolve(self, sender: str, group: str) -> dict:
        try:
            member = self.backend.resolve_member(sender, group)
        except (IntegrationUnavailable, OSError, ValueError, TypeError):
            raise IntegrationUnavailable("approved merchant identity mapping is unavailable") from None
        if (not isinstance(member, dict) or not isinstance(member.get("merchant_id"), str)
                or not member["merchant_id"] or not member["merchant_id"].isprintable()
                or any(character.isspace() for character in member["merchant_id"]) or member.get("approved") is not True):
            raise IntegrationUnavailable("approved merchant identity mapping is unavailable")
        expected = {"sender_id": sender, "wechat_id": sender, "group_id": group, "scope": self.store.scope}
        if any(field in member and member[field] != value for field, value in expected.items()):
            raise IntegrationUnavailable("merchant mapping conflicts with the trusted message context")
        declared = member.get("data_source")
        configured = getattr(self.backend, "data_source", None)
        if declared is not None and not isinstance(declared, str):
            raise IntegrationUnavailable("merchant mapping source is inconsistent")
        domains = {"platform": "provider", "simulation": "synthetic"}
        if (configured and declared and domains.get(declared, declared) != domains.get(configured, configured)
                or member.get("synthetic") is True and declared not in (None, "synthetic", "simulation")):
            raise IntegrationUnavailable("merchant mapping source is inconsistent")
        mapping = {"basis": "adapter_approved_mapping", "sender_id": sender, "merchant_id": member["merchant_id"],
                   "group_id": group, "scope": self.store.scope}
        if declared in {"sample", "synthetic", "simulation", "platform", "provider"}:
            mapping["data_source"] = declared
        return {**member, "identity_mapping": mapping}

    def _cancel_group_batch(self, batch):
        with self.store.transaction():
            self.store.put("batch", batch["id"], {**batch, "state": "cancelled", "reason": "wecom_group_not_active"})
            self.store.settle(self._work_key(batch), "cancelled", {"reason": "wecom_group_not_active"})

    def _process_batch(self, batch: dict) -> None:
        if not self.group_work_current(batch):
            self._cancel_group_batch(batch)
            return
        if batch["type"] == "catalog.changed":
            for demand in self.store.list("demand"):
                if demand["state"] not in TERMINAL and not demand.get("human_paused"):
                    self._refresh(demand, initial=False)
            for publication in self.store.list("publication"):
                if publication.get("reference_required") and publication["state"] in {"price_conflict", "reference_unavailable"}:
                    self._link_publication(publication)
            self.store.put("batch", batch["id"], {**batch, "state": "processed"})
            return
        if batch["type"] == "membership.changed":
            try:
                member = self._resolve(batch["sender_id"], batch["group_id"])
            except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
                raise IntegrationUnavailable("authoritative membership identity is unavailable") from None
            event = batch["events"][0]
            target = {"scope": self.store.scope, "account_id": event.get("account_id", ""),
                      "binding_id": event.get("binding_id", ""), "group_id": batch["group_id"],
                      "sender_id": batch["sender_id"], "merchant_id": member["merchant_id"]}
            evidence = membership_snapshot(member, target, observed_after=event.get("occurred_at"), now=self.clock())
            if "source_change" in event and event["source_change"] != evidence["source_change"]:
                raise IntegrationUnavailable("membership change hint conflicts with the authoritative source")
            payload = {"operation": "sync_membership", **target, "membership_state": evidence["state"],
                       "remove_group_display_only": True, "source": "verified_membership", "batch_id": batch["id"],
                       "membership_evidence": evidence}
            with self.store.transaction():
                if not self.group_work_current(batch):
                    self._cancel_group_batch(batch)
                    return
                slot = stable_id({field: target[field] for field in ("scope", "account_id", "binding_id", "group_id", "sender_id")})
                previous = self.store.get("membership_sync", slot)
                same_change = previous and self._same_membership_change(previous["evidence"], evidence)
                if previous:
                    prior = previous["evidence"]
                    if (prior["target"] != evidence["target"]
                            or any(prior["source"].get(field) != evidence["source"].get(field)
                                   for field in ("id", "domain", "dataset_id"))
                            or evidence["source"]["observed_at"] < prior["source"]["observed_at"]
                            or evidence["source_change"]["revision"] < prior["source_change"]["revision"]
                            or evidence["source_change"]["revision"] == prior["source_change"]["revision"] and not same_change):
                        raise IntegrationUnavailable("membership source ordering or stable target is unverified")
                action_key = previous["action_key"] if same_change else "membership:" + batch["id"]
                if not same_change:
                    self.store.queue(action_key, "backend", batch["id"], payload,
                                     group_id=batch["group_id"], merchant_id=member["merchant_id"])
                self.store.put("membership_sync", slot, {"evidence": evidence, "action_key": action_key})
                self.store.put("batch", batch["id"], {**batch, "state": "processed", "membership_evidence": evidence,
                    "identity_mapping": member["identity_mapping"], "membership_action_key": action_key})
                self.store.audit("membership-source:" + stable_id(batch["id"], evidence), "membership_source_verified",
                                 batch["group_id"], batch["id"], evidence["source"]["id"], evidence)
            return
        member = self._resolve(batch["sender_id"], batch["group_id"])
        merchant = member["merchant_id"]
        claims = self.group_product_posts.evidence.observe_claims(batch, member)
        batch = self.store.put("batch", batch["id"], {**batch, "state": "processing", "merchant_id": merchant,
                                                   "identity_mapping": member["identity_mapping"]})
        if len(claims) == len(batch["events"]) and claims:
            self.store.put("batch", batch["id"], {**batch, "state": "processed"})
            return
        if "recognition" not in batch:
            context = {"merchant_id": merchant, "group_id": batch["group_id"], "conversation_id": batch["conversation_id"], "sender_id": batch["sender_id"],
                       "publication_links_required": self.settings.publication_links_required or self.group_product_posts.handles(batch),
                       "demands": [item for item in self.store.list("demand") if item["merchant_id"] == merchant],
                       "publications": [item for item in self.store.list("publication") if item["merchant_id"] == merchant],
                       "clarifications": [item for item in self.store.list("clarification") if item["merchant_id"] == merchant and item["state"] == "waiting"]}
            messages = [{"message_id": item["event_id"], **item["content"]} for item in batch["events"] if item["event_id"] not in claims]
            recognition = self.recognizer.recognize(messages, context)
            if not isinstance(recognition, dict) or not isinstance(recognition.get("intents"), list):
                raise ValueError("recognition must contain intents")
            with self.store.transaction():
                if not self.group_work_current(batch):
                    self._cancel_group_batch(batch)
                    return
                batch = self.store.put("batch", batch["id"], {**batch, "recognition": recognition})
        intake = batch["recognition"].get("purchase_intake") or {}
        seller = batch["recognition"].get("seller_intake") or {}
        if intake.get("status") == "needs_review":
            with self.store.transaction():
                self._issue("batch", batch["id"], "purchase_conditions_need_review", "求购条件未能完整用于查货，请核对原文和识别依据", batch)
        collection_failures = self.group_product_posts.collect(batch, member)
        if seller:
            if collection_failures:
                seller = {**seller, "status": "needs_review", "collection_failures": collection_failures,
                          "reasons": list(dict.fromkeys([*seller.get("reasons", []),
                                                         *(item["reason"] for item in collection_failures)]))}
            with self.store.transaction():
                batch = self.store.put("batch", batch["id"], {**batch, "seller_intake": seller})
                if seller.get("status") == "needs_review":
                    self._issue("batch", batch["id"], "seller_conditions_need_review", "卖货提取或原帖关联待核，请逐件核对原文、报价、数量和来源", batch)
                self.store.audit("seller-intake:" + batch["id"] + ":" + str(batch.get("recognition_revision", 0)),
                                 "seller_intake_recorded", batch["group_id"], batch["id"], "seller_report",
                                 {"status": seller.get("status"), "catalog_sha256": seller.get("catalog_sha256"),
                                  "items": seller.get("items", []), "reasons": seller.get("reasons", []),
                                  "collection_failures": seller.get("collection_failures", [])})
        reply_intents = ("clarify", "customer_service")
        patrol_violation = any(isinstance(intent, dict) and intent.get("intent") in reply_intents
                               for intent in batch["recognition"]["intents"]) and any(
            (self.posting.check_for_intake(event) or {}).get("state") == "violation" for event in batch["events"])
        for index, intent in enumerate(batch["recognition"]["intents"]):
            key = f"intent:{batch['id']}:{batch.get('recognition_revision', 0)}:{index}"
            with self.store.transaction():
                if not self.group_work_current(batch):
                    self._cancel_group_batch(batch)
                    return
                if self.store.event(key):
                    continue
                if patrol_violation and isinstance(intent, dict) and intent.get("intent") in reply_intents:
                    self.store.finish_event(key, intent, {"posting_review": True})
                    continue
                try:
                    self._intent(intent, batch, key)
                except (ValueError, TypeError, KeyError, IntegrationUnavailable) as exc:
                    self._issue("batch", batch["id"], "intent_" + str(index), str(exc), batch)
                    self.store.finish_event(key, intent, {"review_required": True})
                else:
                    self.store.finish_event(key, intent, {"processed": True})
        self.store.put("batch", batch["id"], {**self.store.get("batch", batch["id"]),
            "state": "blocked" if any(item.get("status") == "needs_review" for item in (intake, seller)) else "processed"})

    @staticmethod
    def _same_membership_change(first, second):
        return (all(first[field] == second[field] for field in ("target", "state", "source_change"))
                and all(first["source"].get(field) == second["source"].get(field)
                        for field in ("id", "domain", "dataset_id")))

    def _membership_preflight(self, action, *, sending=True):
        payload = action["payload"]
        previous = payload["membership_evidence"]
        target = previous["target"]
        member = self._resolve(target["sender_id"], target["group_id"])
        evidence = membership_snapshot(member, target, observed_after=previous["source"]["observed_at"], now=self.clock())
        slot = stable_id({field: target[field] for field in ("scope", "account_id", "binding_id", "group_id", "sender_id")})
        latest = (self.store.get("membership_sync", slot) or {}).get("evidence")
        if (not latest or not self._same_membership_change(previous, latest)
                or evidence["source"]["observed_at"] < latest["source"]["observed_at"]
                or not self._same_membership_change(previous, evidence) or not self.group_action_current(action, sending=sending)):
            raise IntegrationUnavailable("membership changed after the original decision")
        return evidence

    def _settle_membership_receipt(self, action, raw, phase, *, token=None, authority_current=True):
        outcome = membership_receipt(raw, action, phase=phase, now=self.clock())
        if not authority_current:
            outcome = {"state": "unknown", "reason": "membership_authority_changed", "phase": phase,
                       "association_verified": False, "receipt": outcome["receipt"]}
        judgment = {field: outcome[field] for field in ("state", "reason", "association_verified")}
        with self.store.transaction():
            self.store.audit("membership-receipt:" + stable_id(action["action_key"], action["_version"], phase, outcome),
                "membership_receipt", action["group_id"], action["action_key"], "membership_adapter",
                {"phase": phase, "attempt": action["attempts"], "receipt": outcome["receipt"], "judgment": judgment})
            current = self.store.action(action["action_key"])
            if current["_version"] == action["_version"]:
                self.store.settle(action["action_key"], outcome["state"], outcome, token=token)
                current = self.store.action(action["action_key"])
                if current["state"] == "confirmed":
                    self._apply_action(current)
        return current

    def inspect_membership_action(self, action):
        raw, authority_current = None, False
        try:
            self._membership_preflight(action, sending=False)
            raw = self.backend.inspect(action)
            self._membership_preflight(action, sending=False)
            authority_current = True
        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
            pass
        return self._settle_membership_receipt(action, raw, "inspect", authority_current=authority_current)

    def _intent(self, intent: dict, batch: dict, key: str) -> None:
        if not isinstance(intent, dict):
            raise ValueError("intent must be structured")
        name = intent.get("intent")
        if name == "chat":
            return
        if name == "customer_service":
            messages = [{"message_id": item["event_id"], **item["content"]} for item in batch["events"]]
            context = {"merchant_id": batch["merchant_id"], "group_id": batch["group_id"],
                       "conversation_id": batch["conversation_id"], "sender_id": batch["sender_id"]}
            answer = self.recognizer.answer(messages, context)
            if (not isinstance(answer, dict) or answer.get("auto_send") is not True
                    or answer.get("final_action") not in {"reply", "clarify"} or answer.get("risk_level") != "low"
                    or answer.get("needs_handoff") is True or answer.get("needs_human_operator") is True):
                self._issue("batch", batch["id"], "customer_service_review", "客服答复须人工确认或继续补充证据", batch)
                return
            reply = answer.get("reply")
            if not isinstance(reply, str) or not reply.strip() or len(reply) > 4000:
                raise ValueError("customer service returned no bounded response")
            self._message("customer-service:" + stable_id(key), batch, batch["conversation_id"], reply)
            self.store.audit("customer-service:" + stable_id(key), "customer_service_answer", batch["group_id"], batch["id"],
                             "cloud_customer_service", {"trace_id": answer.get("trace_id", ""), "final_action": answer["final_action"]})
            return
        if name == "clarify":
            question = intent.get("text", "")
            forbidden = ("http", "转账", "赔偿", "身份证", "验证码", "绑定", "证明归属", "加好友", "付款")
            safe = (isinstance(question, str) and 1 <= len(question) <= 1000
                    and any(word in question for word in ("哪", "多少", "确认", "是否", "什么", "具体", "补充", "容量", "机型"))
                    and not any(word in question.lower() for word in forbidden)
                    and intent.get("risk_level", "low") == "low" and intent.get("needs_handoff") is not True)
            if safe:
                clarification = self.store.put("clarification", stable_id(key), {"merchant_id": batch["merchant_id"],
                    "group_id": batch["group_id"], "batch_id": batch["id"], "question": question, "state": "waiting"})
                self._message("clarify:" + clarification["id"], batch, batch["conversation_id"], question, category="clarification")
                self.store.audit("clarification:" + clarification["id"], "clarification_asked", batch["group_id"], batch["id"], "recognized_question")
                return
            self._issue("batch", batch["id"], name, intent.get("reason", "需要核实具体事项"), batch)
            return
        if name == "sell" and self.group_product_posts.handles(batch):
            return
        filters = self._filters(intent.get("filters", {}))
        if name == "buy":
            self._validate_buy_source_condition(filters, batch)
            self._buy(intent, filters, batch, key)
        elif name in {"revise", "update", "cancel", "complete", "partial"}:
            self._change_demand(intent, filters, batch, key)
        elif name == "sell":
            quantity = self._quantity(intent.get("quantity"))
            quoted_price = intent.get("quoted_price")
            if quoted_price is not None and (isinstance(quoted_price, bool) or not isinstance(quoted_price, (int, float))
                                             or not math.isfinite(quoted_price) or quoted_price < 0):
                raise ValueError("invalid quoted price")
            if self.settings.publication_links_required:
                self._publish_reference(intent, filters, batch, key)
                return
            publication = self.store.put("publication", stable_id(key), {"merchant_id": batch["merchant_id"],
                "group_id": batch["group_id"], "conversation_id": batch["conversation_id"], "batch_id": batch["id"],
                "state": "waiting_listing", "filters": filters, "quantity": quantity, "quoted_price": quoted_price,
                "requested_product_ids": self._product_ids(intent.get("product_ids", [])), "product_ids": [], "source": "seller_report"})
            self.store.audit(key, "supply_published", batch["group_id"], publication["id"], "seller_report")
            self._link_publication(publication)
        elif name == "sold":
            self._sold(intent, batch, key)
        else:
            self._issue("batch", batch["id"], "unsupported_intent", str(name), batch)

    @staticmethod
    def _filters(filters: Any) -> dict:
        if not isinstance(filters, dict) or set(filters) - FILTER_KEYS:
            raise ValueError("unsupported explicit filters")
        if (STRUCTURED_CONDITION_KEYS | {"unrestricted"}) & filters.keys():
            return validate_filters(filters)
        for key, value in filters.items():
            if key in {"price_min", "price_max"}:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                    raise ValueError("invalid price condition")
            elif not isinstance(value, str) or not value.strip() or len(value) > 200:
                raise ValueError("invalid explicit condition")
        if filters.get("price_min", 0) > filters.get("price_max", math.inf):
            raise ValueError("price range is reversed")
        return normalize_filters(filters)

    @classmethod
    def _merge_filters(cls, previous: dict, changes: dict) -> dict:
        merged = {**previous, **changes}
        options = dict(previous.get("options", {}))
        unrestricted = set(previous.get("unrestricted", []))
        if "model_options" in changes:
            merged.pop("brand", None)
            merged.pop("model", None)
        elif {"brand", "model"} & changes.keys():
            merged.pop("model_options", None)
        for field in ("capacity", "color", "condition"):
            if field in changes:
                options.pop(field, None)
                unrestricted.discard(field)
            elif field in changes.get("options", {}):
                merged.pop(field, None)
                options[field] = changes["options"][field]
                unrestricted.discard(field)
            elif field in changes.get("unrestricted", []):
                merged.pop(field, None)
                options.pop(field, None)
                unrestricted.add(field)
        if options:
            merged["options"] = options
        else:
            merged.pop("options", None)
        if unrestricted:
            merged["unrestricted"] = sorted(unrestricted)
        else:
            merged.pop("unrestricted", None)
        return cls._filters(merged)

    @staticmethod
    def _validate_buy_source_condition(filters: dict, batch: dict) -> None:
        """Only cover one text-only affirmative 求购15/16 Pro靓机[,最高N元][,要N台] sentence."""
        events = batch.get("events", [])
        intents = batch.get("recognition", {}).get("intents", [])
        if len(events) != 1 or len(intents) != 1 or intents[0].get("intent") != "buy":
            return
        content = events[0].get("content", {})
        text = content.get("text")
        if content.get("media") or not isinstance(text, str):
            return
        source = SIMPLE_BUY_CONDITION.fullmatch(text.strip(" \t"))
        if source and filters.get("condition") != source["condition"]:
            raise ValueError("明确成色未被忠实提取，需核实原始求购条件")

    @staticmethod
    def _quantity(value: Any) -> int | None:
        if value is not None and (type(value) is not int or not 1 <= value <= 1000000):
            raise ValueError("quantity must be a positive integer")
        return value

    @staticmethod
    def _product_ids(value: Any) -> list[str]:
        if not isinstance(value, list) or any(not isinstance(item, str) or not item or len(item) > 200 for item in value):
            raise ValueError("invalid product references")
        return list(dict.fromkeys(value))

    def _buy(self, intent: dict, filters: dict, batch: dict, key: str) -> None:
        if any(batch["id"] in item.get("manual_protected_batches", []) and item["merchant_id"] == batch["merchant_id"]
               and item.get("group_id", "") == batch.get("group_id", "") for item in self.store.list("demand")):
            self._issue("batch", batch["id"], "stale_before_manual_correction", "人工纠正前的旧批次仅保留证据，须复核后续办", batch)
            return
        source = self.group_rules.purchase_source(intent, batch)
        owned = self.group_rules.purchase_takeover(intent, batch)
        rule_fields = self.group_rules.purchase_fields(source, owned)
        demand = None
        if intent.get("demand_id"):
            demand = self._target_demand(intent, batch)
            if source and not self.group_rules.is_newer_purchase_source(source, demand):
                self._issue("batch", batch["id"], "stale_wecom_purchase_source", "旧求购来源不替换当前有效求购", batch)
                return
            if batch["id"] in demand.get("manual_protected_batches", []):
                self._issue("batch", batch["id"], "stale_before_manual_correction", "人工纠正前的旧批次仅保留证据，须复核后续办", batch)
                return
            if demand["state"] in TERMINAL:
                raise ValueError("ended demand requires a new explicit request")
            quantity = self._quantity(intent.get("quantity"))
            known_filters = normalize_filters(demand["filters"])
            if (any(known_filters.get(field) != value for field, value in filters.items())
                    or quantity is not None and quantity != demand.get("quantity")):
                self._change_demand({**intent, "intent": "revise"}, filters, batch, key,
                                    rule_source=source, rule_owned=owned)
                return
        else:
            if not filters:
                self._issue("batch", batch["id"], "buy_conditions_missing", "需要明确求购条件", batch)
                return
            quantity = self._quantity(intent.get("quantity"))
            matches = [item for item in self.store.list("demand") if not rule_fields
                       and not (item.get("group_rule_source") or item.get("group_rule_routes"))
                       and self._same_group_work(batch, self._source_batch(item) or item)
                       and item.get("group_id", "") == batch.get("group_id", "")
                       and item["merchant_id"] == batch["merchant_id"]
                       and item["state"] not in TERMINAL and normalize_filters(item["filters"]) == filters and item.get("quantity") == quantity]
            if len(matches) == 1:
                demand = matches[0]
            elif len(matches) > 1:
                self._issue("batch", batch["id"], "demand_ambiguous", "存在多个相同条件需求，须明确对应事项", batch)
                return
        if demand is not None:
            self._verify_demand_actor(batch)
        if demand is None:
            demand = self.store.put("demand", stable_id(key), {"merchant_id": batch["merchant_id"], "buyer_id": batch["merchant_id"],
                "group_id": batch["group_id"], "conversation_id": batch["conversation_id"], "filters": filters,
                "condition_version": 1, "quantity": quantity, "completed_quantity": 0, "state": "active", "unanswered": 0,
                "quota": {}, "current_matches": {}, "notified_tokens": [], "pending_since": None, "pending_notification": "",
                "human_paused": False, "source": "buyer_request"})
            self.store.audit(key, "demand_created", batch["group_id"], demand["id"], "buyer_request")
        demand = self.store.put("demand", demand["id"], {**demand, "state": "active" if not demand.get("human_paused") else demand["state"],
                                 "unanswered": 0, "last_buyer_at": self.clock(), "last_batch_id": batch["id"],
                                 **rule_fields,
                                 "source_batch_ids": list(dict.fromkeys([*demand.get("source_batch_ids", []), batch["id"]]))})
        if source:
            self.group_rules.register(source, demand)
        elif owned:
            self.group_rules.record_unverified_purchase(owned, demand)
        if not demand.get("human_paused"):
            self._refresh(demand, initial=True, request_key=key, conversation=batch["conversation_id"], reply_group_id=batch["group_id"])

    def _verify_demand_actor(self, batch: dict) -> None:
        identifier_characters = r"A-Za-z0-9_.:@/-"
        merchants = {item.get("merchant_id") for kind in ("demand", "publication") for item in self.store.list(kind)
                     if isinstance(item.get("merchant_id"), str) and item["merchant_id"] != batch["merchant_id"]
                     and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:@/-]*", item["merchant_id"])}
        for event in batch.get("events", []):
            text = event.get("content", {}).get("text", "")
            if any(re.search(r"(?<![" + identifier_characters + r"])" + re.escape(merchant)
                             + r"(?![" + identifier_characters + r"])", text) for merchant in merchants):
                raise ValueError("original message references another known merchant; confirm the demand owner before updating")

    def _target_demand(self, intent: dict, batch: dict) -> dict:
        self._verify_demand_actor(batch)
        candidates = [item for item in self.store.list("demand") if item["merchant_id"] == batch["merchant_id"]]
        identifier = intent.get("demand_id")
        if identifier:
            candidates = [item for item in candidates if item["id"] == identifier]
        else:
            candidates = [item for item in candidates if item["state"] not in TERMINAL]
            if not batch.get("group_id"):
                candidates = [item for item in candidates if not item.get("group_id")]
            target = intent.get("target_filters", intent.get("filters", {}) if intent.get("intent") in {"cancel", "complete", "partial"} else {})
            if target:
                target = self._filters(target)
                candidates = [item for item in candidates if all(normalize_filters(item["filters"]).get(key) == value for key, value in target.items())]
        candidates = [item for item in candidates if self._same_group_work(batch, self._source_batch(item) or item)
                      and self.group_rules.permits_demand_update(item, batch)]
        if len(candidates) != 1:
            raise ValueError("demand reference is missing, ambiguous or belongs to another merchant")
        return candidates[0]

    def _change_demand(self, intent: dict, filters: dict, batch: dict, key: str, *, rule_source=None, rule_owned=()) -> None:
        demand = self._target_demand(intent, batch)
        if batch["id"] in demand.get("manual_protected_batches", []):
            self._issue("batch", batch["id"], "stale_before_manual_correction", "人工纠正前的旧批次仅保留证据，须复核后续办", batch)
            return
        if demand["state"] in TERMINAL:
            raise ValueError("ended demand requires a new explicit request")
        name = intent["intent"]
        changes = {"last_buyer_at": self.clock(), "unanswered": 0, "last_batch_id": batch["id"],
                   "source_batch_ids": list(dict.fromkeys([*demand.get("source_batch_ids", []), batch["id"]]))}
        if name == "cancel":
            changes["state"] = "cancelled"
        elif name in {"complete", "partial"}:
            completed = self._quantity(intent.get("completed_quantity", intent.get("quantity")))
            if completed is None:
                if name == "partial":
                    raise ValueError("partial completion requires an explicit quantity")
                changes["state"] = "completed"
            else:
                total = demand["completed_quantity"] + completed
                if demand["quantity"] is None or total > demand["quantity"]:
                    raise ValueError("completion cannot exceed the stated target")
                changes.update(completed_quantity=total, state="completed" if total == demand["quantity"] else "active")
                self.store.audit(key + ":feedback", "buyer_partial_feedback", demand["group_id"], demand["id"], "buyer_feedback", {"quantity": completed})
        else:
            if not filters and intent.get("quantity") is None:
                raise ValueError("revision has no explicit changes")
            merged = self._merge_filters(demand["filters"], filters)
            changes.update(filters=merged, condition_version=demand["condition_version"] + 1,
                           state="active", current_matches={}, notified_tokens=[], pending_since=None)
            if intent.get("quantity") is not None:
                quantity = self._quantity(intent["quantity"])
                if quantity < demand["completed_quantity"]:
                    raise ValueError("new target is below already completed quantity")
                changes["quantity"] = quantity
        if demand.get("human_paused"):
            changes["state"] = demand["state"]
            changes["collected_update"] = {"intent": intent, "batch_id": batch["id"]}
            self.store.put("demand", demand["id"], {**demand, "collected_update": changes["collected_update"]})
            return
        changes.update(self.group_rules.purchase_fields(rule_source, rule_owned))
        demand = self.store.put("demand", demand["id"], {**demand, **changes})
        if rule_source is not None:
            self.group_rules.register(rule_source, demand)
        elif rule_owned:
            self.group_rules.record_unverified_purchase(rule_owned, demand)
        self.store.audit(key, "demand_" + demand["state"], demand["group_id"], demand["id"], "buyer_request")
        if demand["state"] not in TERMINAL:
            self._refresh(demand, initial=True, request_key=key, conversation=batch["conversation_id"], reply_group_id=batch["group_id"])

    def _snapshot(self, demand: dict, *, preferred_group_id: str | None = None) -> dict:
        group_id = demand["group_id"] if preferred_group_id is None else preferred_group_id
        sample = getattr(self.backend, "data_source", None) == "sample"
        dataset = getattr(self.backend, "dataset_id", None) if sample else None
        if sample and (not group_id or group_id != getattr(self.backend, "group_id", None)
                       or self.store.scope != getattr(self.backend, "scope", None)
                       or not isinstance(dataset, str) or not dataset):
            raise PermissionError("sample inventory is outside the authorized scope or group")
        snapshot = query_goods_snapshot(self.backend, demand["buyer_id"], demand["filters"], queried_at=self.clock())
        source = snapshot["query_receipt"]["source"]
        if sample != (source["domain"] == "sample") or sample and source.get("dataset_id") != dataset:
            raise IntegrationUnavailable("sample inventory provenance could not be verified")
        if source["domain"] in {"sample", "synthetic"}:
            products = snapshot.get("products")
            if not isinstance(products, list) or any(
                not isinstance(product, dict) or not product.get("id") or not product.get("group_id")
                or sample and product["group_id"] != group_id for product in products
            ):
                raise IntegrationUnavailable("sample inventory did not return a complete scoped product list")
        tracking = snapshot
        prioritized = validate_snapshot(snapshot, demand["filters"], preferred_group_id=group_id) if group_id else tracking
        return {**prioritized, "tracking_products": tracking["products"]}

    def _refresh(self, demand: dict, *, initial: bool, request_key: str = "", conversation: str = "", reply_group_id: str | None = None) -> bool | None:
        with self.store.transaction():
            current = self.store.get("demand", demand["id"])
            if current is None or current["state"] in TERMINAL or current.get("human_paused"):
                return
            if (not self._entity_group_current(current)
                    or self.group_whitelist.managed and self._group_related(current)
                    and reply_group_id not in (None, current["group_id"])):
                return
            if current.get("group_rule_source") or current.get("group_rule_routes"):
                return
            try:
                if self.workbench_control is not None:
                    group = self.workbench_control.demand_group(current)
                    if not group and (current.get("group_id") or not self.workbench_control.group_allowed("")):
                        return
                    if reply_group_id is None:
                        reply_group_id = group or ""
                return self._refresh_locked(current, initial=initial, request_key=request_key, conversation=conversation, reply_group_id=reply_group_id)
            except (IntegrationUnavailable, PermissionError, TimeoutError, ConnectionError, ValueError, TypeError) as exc:
                checked_at = self.clock()
                receipt = getattr(exc, "query_receipt", None) or query_unavailable({
                    "viewer_id": current["buyer_id"], "filters": current["filters"], "group_id": "", "seller_id": "",
                    "queried_at": checked_at}, "permission_denied" if isinstance(exc, PermissionError) else "invalid_snapshot").query_receipt
                self.store.put("match_check", current["id"], {"status": "unavailable",
                    "condition_version": current["condition_version"], "checked_at": checked_at,
                    "preferred_group_id": current["group_id"] if reply_group_id is None else reply_group_id,
                    "query_receipt": receipt})
                self.store.put("demand", current["id"], {**current, "match_status": "unavailable",
                    "match_condition_version": current["condition_version"], "match_count": None,
                    "match_quantity": None, "group_match_count": None, "group_match_quantity": None,
                    "quantity_reliable": False})
                self.store.audit("query:" + stable_id(current["id"], current["condition_version"], receipt),
                    "matching_unavailable", current["group_id"], current["id"], "query_evidence",
                    {"condition_version": current["condition_version"], "query_receipt": receipt})
                self._issue("demand", current["id"], "matching_unavailable", "库存查询未完成：" + receipt["reason_code"], current)

    def _refresh_locked(self, demand: dict, *, initial: bool, request_key: str = "", conversation: str = "", reply_group_id: str | None = None) -> bool | None:
        preferred_group_id = demand["group_id"] if reply_group_id is None else reply_group_id
        snapshot = self._snapshot(demand, preferred_group_id=preferred_group_id)
        source = snapshot["query_receipt"]["source"]
        sample = source["domain"] == "sample"
        origin = {"data_source": {"sample": "sample", "synthetic": "simulation", "provider": "platform"}[source["domain"]],
                  "dataset_id": source.get("dataset_id")}
        provenance = {**origin, **({"catalog_version": snapshot.get("catalog_version")} if source["domain"] == "synthetic" else {})}
        checked_at = self.clock()
        self.store.put("match_check", demand["id"], {**provenance, "status": "checked", "permission_checked": True,
            "condition_version": demand["condition_version"], "checked_at": checked_at,
            "count": len(snapshot["products"]), "quantity": snapshot["quantity"], "quantity_reliable": snapshot["quantity_reliable"],
            "preferred_group_id": preferred_group_id, "group_count": snapshot["group_match_count"],
            "group_quantity": snapshot["group_match_quantity"],
            "query_receipt": snapshot["query_receipt"],
            "model_queries": snapshot.get("model_queries", []),
            "products": [{key: row[key] for key in ("id", "stock_id", "model", "brand", "memory", "capacity", "color",
                "condition", "price", "quantity", "seller_id", "group_id", "data_source", "dataset_id", "original",
                "battery_health", "warranty_days", "location", "purchase_channel") if key in row} for row in snapshot["products"][:100]]})
        current = {}
        for product in snapshot["tracking_products"]:
            stock = str(product.get("stock_id") or product["id"])
            stock_fields = {key: product.get(key) for key in ("price", "model", "capacity", "condition", "color")}
            stock_fields.update({key: product[key] for key in ("brand", "memory") if key in product})
            fingerprint = stable_id(stock, stock_fields)
            prior = demand.get("current_matches", {}).get(stock)
            quantity = product.get("quantity")
            no_increase = prior and (type(quantity) is not int or type(prior.get("quantity")) is not int or quantity <= prior["quantity"])
            current[stock] = {**prior, "quantity": quantity} if prior and prior["fingerprint"] == fingerprint and no_increase else {
                "fingerprint": fingerprint, "quantity": quantity, "token": stable_id(demand["id"], stock, fingerprint, self.clock(), demand["_version"])}
        plan_reply = self.settings.reply_planning_enabled and not sample
        pending_since = None
        if plan_reply and any(item["token"] not in demand.get("notified_tokens", []) for item in current.values()):
            pending_since = demand.get("pending_since")
            if pending_since is None:
                pending_since = checked_at
        result_id = stable_id(demand["id"], demand["condition_version"], preferred_group_id)
        result = self.store.get("result", result_id) if plan_reply else None
        demand = self.store.put("demand", demand["id"], {**demand, **origin, "current_matches": current, "pending_since": pending_since,
                                 "result_id": result_id if result else "", "last_snapshot_at": checked_at,
                                 "match_status": "checked", "match_condition_version": demand["condition_version"], "match_quantity": snapshot["quantity"],
                                 "match_count": len(snapshot["products"]), "quantity_reliable": snapshot["quantity_reliable"],
                                 "group_match_count": snapshot["group_match_count"], "group_match_quantity": snapshot["group_match_quantity"]})
        self.store.audit("match:" + stable_id(demand["id"], demand["condition_version"], snapshot["query_receipt"], current), "matching_checked", demand["group_id"],
                         demand["id"], "platform_snapshot", {**origin, "condition_version": demand["condition_version"],
                             "quantity": snapshot["quantity"], "quantity_reliable": snapshot["quantity_reliable"],
                             "query_receipt": snapshot["query_receipt"], "model_queries": snapshot.get("model_queries", [])})
        if not plan_reply:
            return True
        if result is None:
            try:
                link = self.backend.result_link(result_id, demand["filters"], demand["buyer_id"])
                if not isinstance(link, str) or not link.strip():
                    raise IntegrationUnavailable("platform result link is unavailable")
            except (IntegrationUnavailable, PermissionError, TimeoutError, ConnectionError, ValueError, TypeError) as exc:
                self._issue("demand", demand["id"], "result_link_unavailable", str(exc), demand)
                return
            result = self.store.put("result", result_id, {**origin, "demand_id": demand["id"], "buyer_id": demand["buyer_id"],
                "filters": demand["filters"], "condition_version": demand["condition_version"], "link": link,
                "preferred_group_id": preferred_group_id})
            demand = self.store.put("demand", demand["id"], {**demand, "result_id": result_id})
        if initial:
            text = self._summary(demand, result, reply_group_id=preferred_group_id)
            self._message("reply:" + stable_id(request_key), demand, conversation or demand["conversation_id"], text,
                          entries=[{"demand_id": demand["id"], "tokens": list(item["token"] for item in current.values()),
                                    "condition_version": demand["condition_version"]}], group_id=reply_group_id)
        return True

    @staticmethod
    def _summary(demand: dict, result: dict, *, reply_group_id: str = "") -> str:
        labels = {"brand": "品牌", "model": "机型", "memory": "运行内存", "capacity": "容量", "condition": "成色", "color": "颜色", "price_min": "最低价", "price_max": "最高价",
                  "battery_min": "电池下限", "battery_max": "电池上限", "warranty_days_min": "保修天数下限", "location": "地区", "purchase_channel": "购买渠道"}
        parts = []
        for key, value in demand["filters"].items():
            if key == "model_options":
                parts.append("可接受机型" + " / ".join(f"{option['brand']} {option['model']}" for option in value) + "（共享总量）")
            elif key == "options":
                parts.extend(labels[field] + "任选" + " / ".join(choices) for field, choices in value.items())
            elif key == "unrestricted":
                parts.extend(labels[field] + "不限" for field in value)
            elif key == "original":
                parts.append("原机" + ("是" if value else "否"))
            elif key == "excluded":
                parts.append("排除" + " / ".join(value))
            else:
                parts.append(f"{labels[key]}{value}")
        conditions = "、".join(parts)
        if demand.get("quantity") is not None:
            remaining = max(0, demand["quantity"] - demand.get("completed_quantity", 0))
            conditions += f"、还需{remaining}台"
        quantity = demand.get("match_quantity")
        status = f"符合条件的在售商品有 {quantity} 台" if demand.get("quantity_reliable") and quantity else (
            "暂未找到符合条件的在售货源，会继续跟踪" if demand.get("match_count") == 0 else "有符合条件的在售货源")
        if reply_group_id and reply_group_id == result.get("preferred_group_id"):
            group_count = demand.get("group_match_count", 0)
            group_quantity = demand.get("group_match_quantity")
            if group_count:
                status = f"本群符合条件的在售商品有 {group_quantity} 台" if demand.get("quantity_reliable") else "本群有符合条件的在售货源"
                if demand["match_count"] > group_count:
                    status += (f"，其他可查看货源另有 {quantity - group_quantity} 台可供参考" if demand.get("quantity_reliable")
                               else "，其他可查看货源也有符合条件的在售商品可供参考")
            elif demand.get("match_count"):
                status = "本群暂未找到符合条件的在售货源" + (
                    f"，其他可查看货源有 {quantity} 台可供参考" if demand.get("quantity_reliable")
                    else "，其他可查看货源有符合条件的在售商品可供参考")
            else:
                status = "本群暂未找到符合条件的在售货源，会继续跟踪"
        return f"{conditions}：{status}。查看实时结果：{result['link']}"

    def results(self, result_id: str, viewer_credential: str, *, expected_viewer_id=None) -> dict:
        """Reauthenticate and query live authorized inventory on every opening."""
        result = self.store.get("result", result_id)
        if result is None:
            raise KeyError("result page does not exist")
        viewer = self.backend.authenticate_viewer(viewer_credential)
        if (not isinstance(viewer, str) or not viewer or viewer != viewer.strip() or len(viewer) > 200
                or any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in viewer)):
            raise PermissionError("viewer authentication is required")
        if expected_viewer_id is not None and viewer != expected_viewer_id:
            raise PermissionError("authenticated buyer changed within one access")
        snapshot = query_goods_snapshot(self.backend, viewer, result["filters"], queried_at=self.clock(),
                                        preferred_group_id=result.get("preferred_group_id", ""))
        self.store.audit("click:" + stable_id(result_id, snapshot["query_receipt"]), "result_opened", "",
                         result["demand_id"], "platform_authenticated", {"result_id": result_id,
                             "condition_version": result["condition_version"], "query_receipt": snapshot["query_receipt"]})
        demand = self.store.get("demand", result["demand_id"])
        latest_demand = self.store.get("demand", demand["merged_into"]) if demand and demand.get("merged_into") else demand
        latest = self.store.get("result", latest_demand.get("result_id", "")) if latest_demand else None
        changed = latest_demand is None or latest_demand["id"] != result["demand_id"] or latest_demand["condition_version"] != result["condition_version"]
        return {"result_id": result_id, "result_link": result["link"],
                "condition_version": result["condition_version"], "filters": result["filters"],
                "ended": demand is None or demand["state"] in TERMINAL,
                "changed": changed, "latest_condition_version": latest_demand["condition_version"] if latest_demand else None,
                "latest_link": latest["link"] if latest else None,
                "products": snapshot["products"], "quantity": snapshot["quantity"], "quantity_reliable": snapshot["quantity_reliable"],
                "preferred_group_id": snapshot["preferred_group_id"], "group_match_count": snapshot["group_match_count"],
                "group_match_quantity": snapshot["group_match_quantity"], "queried_at": self.clock(),
                "permission_checked": True, "query_receipt": snapshot["query_receipt"]}

    def _publish_reference(self, intent: dict, filters: dict, batch: dict, key: str) -> None:
        sources = source_message_evidence([{"message_id": event["event_id"], **event["content"]} for event in batch["events"]])
        publication = {"id": stable_id(key), "merchant_id": batch["merchant_id"], "group_id": batch["group_id"],
            "conversation_id": batch["conversation_id"], "batch_id": batch["id"], "source_batch_ids": [batch["id"]],
            "state": "waiting_reference", "filters": filters, "quantity": self._quantity(intent.get("quantity")),
            "quoted_price": intent.get("quoted_price"), "requested_product_ids": self._product_ids(intent.get("product_ids", [])),
            "product_ids": [], "source": "seller_report", "sources": sources, "source_links": intent.get("source_links", []),
            "source_message_ids": intent.get("source_message_ids", []), "reference_required": True}
        siblings = [item for item in batch.get("recognition", {}).get("intents", []) if item.get("intent") == "sell"]
        try:
            links, message_ids = select_source_references(intent, sources, allow_fallback=len(siblings) == 1)
            publication.update(source_links=links, source_message_ids=message_ids)
            if len(siblings) > 1:
                for sibling in siblings:
                    if sibling is intent or not set(links).intersection(sibling.get("source_links", [])):
                        continue
                    selected = publication["requested_product_ids"]
                    other = self._product_ids(sibling.get("product_ids", []))
                    if not selected or not other or set(selected).intersection(other):
                        raise ValueError("shared collection links require distinct explicit product mappings")
        except (ValueError, TypeError) as exc:
            reason = "reference_missing" if not any(source["source_links"] for source in sources) else "reference_ambiguous"
            self._reference_problem(publication, reason, str(exc))
            return
        self._link_reference_publication(publication)
        linked = self.store.get("publication", publication["id"])
        if linked:
            self.store.audit(key, "supply_published", batch["group_id"], linked["id"], "seller_report")

    def _reference_problem(self, publication: dict, reason: str, text: str) -> dict:
        publication = self.store.put("publication", publication["id"], {**publication, "state": reason,
                                     "next_check_at": self.clock() + 60})
        self._issue("publication", publication["id"], reason, text, publication)
        if reason in {"price_conflict", "reference_unavailable"}:
            publication = self.store.put("publication", publication["id"], {**self.store.get("publication", publication["id"]),
                                         "human_paused": False})
        return publication

    def _audit_publication_query(self, publication: dict, receipts: dict, source: str) -> None:
        proof = {"association_version": publication.get("association_version", 1), **receipts}
        unknown = any(proof.get(field, {}).get("outcome") == "unknown" for field in ("query_receipt", "reference_query"))
        self.store.audit("supply-query:" + stable_id(publication["id"], proof),
                         "supply_query_unavailable" if unknown else "supply_query_checked",
                         publication["group_id"], publication["id"], source, proof)

    def _resolve_reference_products(self, publication: dict) -> tuple[list[dict], bool, list[dict]]:
        products_by_id = {}
        reliable = True
        receipts = []
        for reference in publication["source_links"]:
            resolved = resolve_product_reference_snapshot(self.backend, reference, publication["merchant_id"],
                seller_id=publication["merchant_id"], group_id=publication["group_id"], resolved_at=self.clock())
            identifiers, products = resolved["product_ids"], resolved["products"]
            if receipts and resolved["reference_receipt"]["source"] != receipts[0]["source"]:
                raise IntegrationUnavailable("product references have conflicting sources or versions")
            for product in products:
                prior = products_by_id.get(product["id"])
                if prior and encode(prior) != encode(product):
                    raise IntegrationUnavailable("product resolver returned inconsistent catalog versions")
                products_by_id[product["id"]] = product
            reliable = reliable and resolved.get("quantity_reliable") is True
            receipts.append(resolved["reference_receipt"])
        requested = publication["requested_product_ids"]
        if requested and not set(requested).issubset(products_by_id):
            raise ValueError("selected product identities are not contained in the original references")
        identifiers = requested or list(products_by_id)
        if not identifiers:
            raise ValueError("publication requires an authoritative product scope")
        return [products_by_id[identifier] for identifier in identifiers], reliable, receipts

    def _link_reference_publication(self, publication: dict) -> None:
        if not self._entity_group_current(publication):
            return
        if self.workbench_control is not None and not self.workbench_control.group_allowed(publication.get("group_id", "")):
            return
        if publication.get("human_paused"):
            return
        try:
            goods, reliable, receipts = self._resolve_reference_products(publication)
        except (PermissionError, ValueError, TypeError, IntegrationUnavailable) as error:
            reason, message = (("reference_denied", "原商品引用的卖家、群或当前权限未通过核验") if isinstance(error, PermissionError)
                else ("reference_invalid", "原商品引用无效、不在售或商品范围无法核实") if isinstance(error, (ValueError, TypeError))
                else ("reference_unavailable", "商品引用解析暂不可用，保留原消息待核实"))
            self._audit_publication_query(publication, {"reference_query": {
                "outcome": "unknown", "reason_code": reason, "references": publication["source_links"],
                "viewer_id": publication["merchant_id"], "seller_id": publication["merchant_id"],
                "group_id": publication["group_id"], "resolved_at": self.clock()}}, "platform_reference")
            self._reference_problem(publication, reason, message)
            return
        publication = {**publication, "reference_receipts": receipts}
        self._audit_publication_query(publication, {"reference_receipts": receipts}, "platform_reference")
        if len(goods) > 1 and not publication["requested_product_ids"]:
            self._reference_problem(publication, "reference_ambiguous", "合集含多件商品，须逐项明确选中的商品范围")
            return
        product_ids = [product["id"] for product in goods]
        existing = next((item for item in self.store.list("publication") if item["id"] != publication["id"]
                         and item.get("reference_required") and item["merchant_id"] == publication["merchant_id"]
                         and item["group_id"] == publication["group_id"] and item["state"] in {"linked", "partially_sold"}
                         and set(item["product_ids"]) == set(product_ids)), None)
        current = existing or publication
        older_source = existing and publication.get("created_at", self.clock()) < existing["created_at"]
        ordered = (publication, current) if older_source else (current, publication)
        sources_by_id = {source["message_id"]: source for item in ordered for source in item.get("sources", [])}
        provenance = {"sources": list(sources_by_id.values()),
            "source_links": list(dict.fromkeys(link for item in ordered for link in item.get("source_links", []))),
            "source_message_ids": list(dict.fromkeys(identifier for item in ordered for identifier in item.get("source_message_ids", []))),
            "source_batch_ids": list(dict.fromkeys(identifier for item in ordered for identifier in item.get("source_batch_ids", [])))}
        if existing and existing.get("human_paused"):
            collected = {field: publication[field] for field in
                         ("filters", "quantity", "quoted_price", "requested_product_ids")}
            changes = provenance if older_source else {**provenance, "collected_publication": collected}
            self.store.put("publication", existing["id"], {**existing, **changes})
            self.store.audit("reference-collected:" + stable_id(existing["id"], publication["source_message_ids"]),
                             "publication_source_collected", existing["group_id"], existing["id"], "seller_report",
                             {"source_message_ids": publication["source_message_ids"]})
            return
        if any(not exact_match(product, publication["filters"]) for product in goods):
            self._reference_problem(publication, "description_conflict", "消息中的明确条件与原链接商品不一致，须确认逐项关联")
            return
        if publication["quoted_price"] is not None and any(product.get("price") != publication["quoted_price"] for product in goods):
            self._reference_problem(publication, "price_conflict", "群内明确报价与原链接当前商品价格不一致，请自行更正后继续核验")
            return
        if publication["quantity"] is not None and (not reliable or publication["quantity"] > sum(product.get("quantity", 0) for product in goods)):
            self._reference_problem(publication, "inventory_conflict", "消息中的明确数量无法由原链接当前库存支持")
            return
        authoritative = current if older_source else publication
        linked = self.store.put("publication", current["id"], {**current,
            "state": "partially_sold" if current["state"] == "partially_sold" else "linked", "human_paused": False,
            "filters": authoritative["filters"], "quantity": authoritative["quantity"], "quoted_price": authoritative["quoted_price"],
            "product_ids": product_ids, "requested_product_ids": authoritative["requested_product_ids"],
            **provenance, "reference_receipts": receipts, "quantity_reliable": reliable,
            "link": authoritative["source_links"][0], "last_reference_check_at": self.clock()})
        if existing and self.store.get("publication", publication["id"]):
            self.store.put("publication", publication["id"], {**publication, "state": "superseded", "superseded_by": existing["id"]})
        for issue in self.store.list("issue"):
            if issue["kind"] == "publication" and issue["subject_id"] == publication["id"] and issue["state"] == "open":
                self.store.put("issue", issue["id"], {**issue, "state": "resolved", "resolution": "original_reference_verified"})
        self.store.audit("reference-linked:" + stable_id(linked["id"], publication.get("association_version", 1), receipts), "supply_linked",
                         linked["group_id"], linked["id"], "platform_reference",
                         {"association_version": publication.get("association_version", 1),
                          "source_message_ids": publication["source_message_ids"], "reference_receipts": receipts})

    def _link_publication(self, publication: dict) -> None:
        if publication.get("seller_report_anchor"):
            return
        if not self._entity_group_current(publication):
            return
        if self.workbench_control is not None and not self.workbench_control.group_allowed(publication.get("group_id", "")):
            return
        if publication.get("reference_required"):
            self._link_reference_publication(publication)
            return
        if publication.get("human_paused"):
            return
        try:
            snapshot = query_goods_snapshot(self.backend, publication["merchant_id"], publication["filters"],
                                           seller_id=publication["merchant_id"], group_id=publication["group_id"], queried_at=self.clock())
            publication = {**publication, "query_receipt": snapshot["query_receipt"]}
            self._audit_publication_query(publication, {"query_receipt": snapshot["query_receipt"]}, "platform_snapshot")
            goods = [item for item in snapshot["products"] if item.get("seller_id") == publication["merchant_id"]]
            requested = publication["requested_product_ids"]
            if requested:
                goods = [item for item in goods if item["id"] in requested]
                if {item["id"] for item in goods} != set(requested):
                    raise ValueError("product reference is unavailable or belongs to another seller")
            if not goods:
                self.store.put("publication", publication["id"], {**publication, "state": "waiting_listing", "next_check_at": self.clock() + 60})
                self._message("listing:" + publication["id"], publication, publication["conversation_id"], "未找到对应在架商品，请自行在小程序上架；上架后会继续核对并补充入口。")
                return
            if not requested and len(goods) != 1:
                self.store.put("publication", publication["id"], {**publication, "state": "needs_clarification"})
                self._issue("publication", publication["id"], "product_ambiguous", "多个在架商品可能对应此次发布，须确认具体范围", publication)
                return
            if publication["quoted_price"] is not None and any(item.get("price") != publication["quoted_price"] for item in goods):
                self.store.put("publication", publication["id"], {**publication, "state": "price_conflict", "next_check_at": self.clock() + 60})
                self._message("price:" + publication["id"], publication, publication["conversation_id"], "此次群报价与对应后台商品价格不一致，请自行更正；核对一致后会继续补充入口。")
                return
            product_ids = [item["id"] for item in goods]
            link = self.backend.product_link(product_ids, publication["merchant_id"])
            if not isinstance(link, str) or not link.strip():
                raise IntegrationUnavailable("platform product link is unavailable")
            publication = self.store.put("publication", publication["id"], {**publication, "state": "linked", "product_ids": product_ids, "link": link})
            self._message("product:" + publication["id"] + ":" + str(publication.get("association_version", 1)), publication,
                          publication["conversation_id"], "对应在架货源已核对，查看详情：" + link, category="seller_link")
            self.store.audit("linked:" + stable_id(publication["id"], publication.get("association_version", 1), snapshot["query_receipt"]),
                             "supply_linked", publication["group_id"], publication["id"], "platform_snapshot",
                             {"association_version": publication.get("association_version", 1), "query_receipt": snapshot["query_receipt"]})
        except IntegrationUnavailable as exc:
            if exc.query_receipt:
                self.store.put("publication", publication["id"], {**publication, "query_receipt": exc.query_receipt})
                self._audit_publication_query(publication, {"query_receipt": exc.query_receipt}, "platform_snapshot")
            self._issue("publication", publication["id"], "linking_unavailable", str(exc), publication)

    def _maintain_publications(self) -> None:
        for publication in self.store.list("publication"):
            if publication["state"] in {"waiting_listing", "price_conflict", "waiting_reference", "reference_unavailable"} and publication.get("next_check_at", 0) <= self.clock():
                try:
                    self._link_publication(publication)
                except ValueError:
                    self._issue("publication", publication["id"], "product_reference_invalid", "商品归属或范围需核对", publication)

    def _sold(self, intent: dict, batch: dict, key: str) -> None:
        product_ids = self._product_ids(intent.get("product_ids", []))
        publications = [item for item in self.store.list("publication") if item["merchant_id"] == batch["merchant_id"]
                        and item["state"] in {"linked", "partially_sold"}
                        and self._same_group_work(batch, self._source_batch(item) or item)]
        if intent.get("publication_id"):
            publications = [item for item in publications if item["id"] == intent["publication_id"]]
        elif product_ids:
            publications = [item for item in publications if set(product_ids).issubset(item["product_ids"])]
        original = None
        if intent.get("publication_id") and len(publications) != 1:
            raise ValueError("explicit sale publication is unavailable or does not belong to seller")
        if self.group_product_posts.handles(batch):
            sources = source_message_evidence([{"message_id": event["event_id"], "text": event["content"].get("text", "")}
                                               for event in batch["events"]])
            links, _ = select_source_references(intent, sources, allow_fallback=len(sources) == 1)
            if len(links) != 1:
                raise ValueError("sale requires one literal original product link")
            route = _coordinates(batch["events"][0])
            originals = [post for post in self.group_product_posts.list()
                         if post["short_link"] == links[0] and post["merchant_id"] == batch["merchant_id"]
                         and post["sender_id"] == batch["sender_id"] and self.group_product_posts.current(post)
                         and {"scope": self.store.scope, **{field: post[field] for field in ("account_id", "binding_id", "group_id")}} == route
                         and self._same_group_work(batch, self._source_batch(post) or post)]
            if len(originals) != 1:
                raise ValueError("sale original is ambiguous or does not belong to the current seller and group")
            original = originals[0]
            checked = self.group_product_posts.recheck(original["event_id"])
            recommendation = checked["recommendation"]
            if recommendation["state"] != "recommendable" or not valid_id(recommendation.get("product_id")):
                raise IntegrationUnavailable("sale original has no unique currently eligible product association")
            verified_ids = [recommendation["product_id"]]
            if product_ids and product_ids != verified_ids:
                raise ValueError("sale products conflict with the original product association")
            product_ids = verified_ids
            identifier = stable_id("seller-report-anchor", self.store.scope, original["event_id"])
            if intent.get("publication_id") and publications[0]["id"] != identifier:
                raise ValueError("explicit sale publication conflicts with the original product association")
            publication = self.store.get("publication", identifier) or {
                "id": identifier, "merchant_id": batch["merchant_id"], "group_id": batch["group_id"],
                "conversation_id": batch["conversation_id"], "batch_id": original["batch_id"],
                "wecom_epoch": batch["wecom_epoch"], "state": "linked", "filters": {}, "quantity": None,
                "quoted_price": None, "requested_product_ids": verified_ids, "product_ids": verified_ids,
                "source": "seller_report", "seller_report_anchor": True, "platform_order": False,
                "source_message_ids": [original["event_id"]], "source_native_message_ids": [original["message_id"]],
                "source_links": [original["short_link"]], "link": original["short_link"], "original_route": route,
                "association_version": original["_version"]}
        else:
            if len(publications) != 1:
                raise ValueError("sale scope is ambiguous or does not belong to seller")
            publication = publications[0]
        if product_ids and not set(product_ids).issubset(publication["product_ids"]):
            raise ValueError("sale products do not belong to the selected publication")
        if publication.get("human_paused"):
            self.store.put("publication", publication["id"], {**publication, "collected_sale": intent})
            return
        product_ids = product_ids or publication["product_ids"]
        quantity = self._quantity(intent.get("sale_quantity", intent.get("quantity")))
        all_sold = intent.get("all_sold") is True
        if not all_sold and (quantity is None or len(product_ids) != 1):
            raise ValueError("partial sale requires one product and explicit quantity")
        snapshot = query_goods_snapshot(self.backend, batch["merchant_id"], publication["filters"], seller_id=batch["merchant_id"],
                                        group_id=publication["group_id"], queried_at=self.clock())
        products = [item for item in snapshot["products"] if item["id"] in product_ids and item.get("seller_id") == batch["merchant_id"]]
        if ({item["id"] for item in products} != set(product_ids)
                or any(item.get("group_id") != publication["group_id"] for item in products)
                or not snapshot["quantity_reliable"] or any(item["quantity"] <= 0 for item in products)):
            raise ValueError("sale references unavailable inventory")
        versions = sale_versions(products)
        if quantity is not None and (not snapshot["quantity_reliable"] or quantity > sum(item["quantity"] for item in products)):
            raise ValueError("sale quantity is not supported by authoritative stock")
        if all_sold and quantity is not None and quantity != sum(item["quantity"] for item in products):
            raise ValueError("all sold and stated quantity disagree")
        permission = sale_permission_snapshot(snapshot, products,
            {"scope": self.store.scope, "viewer_id": batch["merchant_id"], "merchant_id": batch["merchant_id"],
             "seller_id": batch["merchant_id"], "group_id": publication["group_id"]}, route=publication.get("original_route"))
        inventory = self._sold_inventory(products, snapshot)
        evidence = {"original_event_id": original["event_id"] if original else None,
                    "original_message_id": original["message_id"] if original else None,
                    "original_batch_id": publication.get("batch_id", ""), "short_link": publication.get("link"),
                    "original_route": publication.get("original_route"),
                    "association_revision": self.group_product_posts.revision(original) if original else publication.get("association_version", 1),
                    "inventory": inventory, "sale_permission": permission}
        if publication.get("seller_report_anchor") and self.store.get("publication", publication["id"]) is None:
            publication = self.store.put("publication", publication["id"], publication)
        payload = {"operation": "mark_sold", "publication_id": publication["id"], "product_ids": product_ids,
                   "merchant_id": batch["merchant_id"], "group_id": publication["group_id"], "sale_quantity": quantity,
                   "all_sold": all_sold, "source": "seller_report", "scope": self.store.scope,
                   "sale_evidence": evidence, "expected_versions": versions,
                   "event_ids": [event["event_id"] for event in batch["events"]]}
        if self.group_whitelist.managed or self._wecom_recovery_batch(batch):
            payload["batch_id"] = batch["id"]
        action_key = "sale:" + stable_id(key)
        if self.workbench_control is not None:
            self.workbench_control.reserve_sale(action_key, payload, products, snapshot)
        self.store.queue(action_key, "backend", publication["id"], payload,
                         group_id=publication["group_id"], merchant_id=batch["merchant_id"])

    @staticmethod
    def _sold_inventory(products, snapshot):
        fields = ("id", "stock_id", "seller_id", "group_id", "quantity", "status", "version",
                  "model", "capacity", "condition", "color", "price")
        return {"products": sorted(({field: product.get(field) for field in fields} for product in products),
                                   key=lambda product: product["id"]),
                "quantity_reliable": snapshot["quantity_reliable"], "permission_checked": snapshot["permission_checked"],
                "query_receipt": snapshot["query_receipt"]}

    def _sold_authority_current(self, action, *, sending=False):
        payload = action["payload"]
        publication = self.store.get("publication", payload["publication_id"])
        if (not publication or publication["merchant_id"] != payload["merchant_id"]
                or publication["group_id"] != payload["group_id"]
                or not set(payload["product_ids"]).issubset(publication["product_ids"])
                or not self.group_action_current(action, sending=sending)):
            raise IntegrationUnavailable("sale source or current group permission is unavailable")
        if publication.get("seller_report_anchor"):
            evidence = payload["sale_evidence"]
            original = self.group_product_posts.get(evidence["original_event_id"])
            batch = self.store.get("batch", payload.get("batch_id", ""))
            if (not original or not batch or not self.group_product_posts.current(original)
                    or not self._same_group_work(batch, self._source_batch(original) or original)
                    or original["merchant_id"] != payload["merchant_id"] or original["sender_id"] != batch["sender_id"]
                    or original["message_id"] != evidence["original_message_id"]
                    or original["batch_id"] != evidence["original_batch_id"]
                    or original["short_link"] != evidence["short_link"]
                    or _coordinates(batch["events"][0]) != evidence["original_route"]):
                raise IntegrationUnavailable("sale original no longer matches the saved source")
            member = self._resolve(batch["sender_id"], batch["group_id"])
            if member.get("merchant_id") != payload["merchant_id"] or member.get("member_role") != "merchant":
                raise IntegrationUnavailable("current seller identity is unverified")
        return publication

    def _sold_preflight(self, action):
        publication = self._sold_authority_current(action, sending=True)
        payload = action["payload"]
        if publication.get("seller_report_anchor"):
            checked = self.group_product_posts.recheck(payload["sale_evidence"]["original_event_id"])
            if (checked["recommendation"]["state"] != "recommendable"
                    or [checked["recommendation"].get("product_id")] != payload["product_ids"]):
                raise IntegrationUnavailable("sale original association changed before execution")
        snapshot = query_goods_snapshot(self.backend, payload["merchant_id"], publication["filters"],
            seller_id=payload["merchant_id"], group_id=payload["group_id"], queried_at=self.clock())
        products = [product for product in snapshot["products"] if product["id"] in payload["product_ids"]]
        permission = sale_permission_snapshot(snapshot, products,
            {"scope": self.store.scope, "viewer_id": payload["merchant_id"], "merchant_id": payload["merchant_id"],
             "seller_id": payload["merchant_id"], "group_id": payload["group_id"]}, route=publication.get("original_route"))
        current = self._sold_inventory(products, snapshot)
        previous = payload["sale_evidence"]["inventory"]
        if (sale_versions(products) != payload["expected_versions"]
                or any(current[field] != previous[field] for field in ("products", "quantity_reliable", "permission_checked"))
                or any(current["query_receipt"]["source"].get(field) != previous["query_receipt"]["source"].get(field)
                       for field in ("id", "domain", "dataset_id"))):
            raise IntegrationUnavailable("sale inventory, quantity, version or permission changed before execution")
        if permission["expected_versions"] != payload["sale_evidence"]["sale_permission"]["expected_versions"]:
            raise IntegrationUnavailable("sale write authorization changed before execution")
        return current

    def _settle_sold_receipt(self, action, raw, phase, *, token=None, authority_current=True):
        outcome = sold_receipt(raw, action, phase=phase, now=self.clock())
        if not authority_current:
            outcome.update(state="unknown", reason="sold_authority_changed", association_verified=False)
        if action["state"] == "submitted" and outcome["state"] == "unknown":
            outcome["state"] = "submitted"
        with self.store.transaction():
            self.store.audit("sold-receipt:" + stable_id(action["action_key"], action["_version"], phase, outcome),
                "sold_receipt", action["group_id"], action["action_key"], "platform_write",
                {"phase": phase, "attempt": action["attempts"], "receipt": outcome["receipt"],
                 "judgment": {field: outcome[field] for field in ("state", "reason", "association_verified")}})
            current = self.store.action(action["action_key"])
            if current["_version"] == action["_version"]:
                self.store.settle(action["action_key"], outcome["state"], outcome, token=token)
                current = self.store.action(action["action_key"])
                if current["state"] == "confirmed":
                    self._apply_action(current)
        return current

    def inspect_sold_action(self, action):
        raw, authority_current = None, False
        try:
            self._sold_authority_current(action)
            raw = self.backend.inspect(action)
            self._sold_authority_current(action)
            authority_current = True
        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
            pass
        return self._settle_sold_receipt(action, raw, "inspect", authority_current=authority_current)

    def _message(self, key: str, entity: dict, conversation: str, text: str, *, entries: list | None = None, followup: bool = False,
                 category: str = "", group_id: str | None = None) -> dict | None:
        if not self.settings.reply_planning_enabled:
            return None
        group_id = entity.get("group_id", "") if group_id is None else group_id
        payload = {"conversation_id": conversation, "group_id": group_id, "merchant_id": entity["merchant_id"],
                   "text": text, "entries": entries or [], "followup": followup, "category": category,
                   "batch_id": entity.get("batch_id", entity.get("last_batch_id", ""))}
        if self._wecom_recovery_batch(entity):
            payload["batch_id"] = entity["id"]
        if self.group_whitelist.managed and (self._group_related(entity) or self._group_related(payload)):
            batch = self._source_batch(entity)
            if not batch or batch["group_id"] != group_id or conversation != group_id or not self.group_work_current(batch):
                return None
            payload.update(_coordinates(batch["events"][0]), batch_id=batch["id"])
            if followup is True:
                from .workbench_group_send import freeze_followup_sources

                payload["automatic_group_followup"] = freeze_followup_sources(self, payload["entries"])
        return self.store.queue(key, "message", entity["id"], payload, group_id=group_id, merchant_id=entity["merchant_id"])

    def _coalesce_seller_links(self) -> None:
        groups = {}
        for action in self.store.due(("message",)):
            payload = action["payload"]
            if payload.get("category") == "seller_link" and self.group_action_current(action):
                key = (payload["batch_id"], payload["conversation_id"], payload["merchant_id"])
                groups.setdefault(key, []).append(action)
        for (batch_id, conversation, merchant), actions in groups.items():
            if len(actions) < 2:
                continue
            publications = [self.store.get("publication", item["subject"]) for item in actions]
            products = list(dict.fromkeys(identifier for item in publications for identifier in item["product_ids"]))
            try:
                link = self.backend.product_link(products, merchant)
                if not isinstance(link, str) or not link.strip():
                    raise IntegrationUnavailable("combined product link is unavailable")
            except IntegrationUnavailable as exc:
                self._issue("batch", batch_id, "combined_link_unavailable", str(exc), publications[0])
                for action in actions:
                    self.store.settle(action["action_key"], "blocked", {"reason": "combined product link unavailable", "definitely_not_sent": True})
                continue
            with self.store.transaction():
                self._message("seller-batch:" + stable_id(batch_id, conversation, products), publications[0], conversation,
                              "本次发布的对应在架货源已核对，统一查看：" + link, category="seller_batch_link")
                for action in actions:
                    self.store.settle(action["action_key"], "cancelled", {"reason": "merged into one batch reply"})

    def _next_window(self) -> float:
        if self.workbench_control is not None:
            return self.workbench_control.next_window(self)
        timestamp = self.clock()
        now = datetime.fromtimestamp(timestamp, BEIJING)
        start = now.replace(hour=self.settings.followup_start_hour, minute=0, second=0, microsecond=0)
        start_timestamp = start.timestamp()
        end_timestamp = now.replace(hour=self.settings.followup_end_hour, minute=0, second=0, microsecond=0).timestamp()
        if timestamp < start_timestamp:
            return start_timestamp
        if timestamp >= end_timestamp:
            return (start + timedelta(days=1)).timestamp()
        return timestamp

    def _followups(self) -> None:
        if not self.settings.reply_planning_enabled:
            return
        if self.workbench_control is not None:
            return self.workbench_control.followups(self)
        if self._next_window() > self.clock():
            return
        grouped = {}
        day = datetime.fromtimestamp(self.clock(), BEIJING).date().isoformat()
        with self.store.transaction():
            for demand in self.store.list("demand"):
                if (demand["state"] != "active" or demand.get("human_paused") or demand.get("pending_notification")
                        or not self._entity_group_current(demand, sending=True)
                        or self._has_unresolved_message(demand["id"]) or self._pending_input(demand["merchant_id"])):
                    continue
                pending = demand.get("pending_since")
                if pending is None or pending + self.settings.aggregate_seconds > self.clock():
                    continue
                if self._refresh(demand, initial=False) is not True:
                    continue
                demand = self.store.get("demand", demand["id"])
                if demand["state"] != "active" or demand.get("human_paused"):
                    continue
                if demand.get("quota", {}).get(day, 0) >= self.settings.followup_daily_limit or demand["unanswered"] >= self.settings.unanswered_limit:
                    continue
                result = self.store.get("result", demand.get("result_id", ""))
                if result is None:
                    continue
                tokens = [item["token"] for item in demand["current_matches"].values() if item["token"] not in demand["notified_tokens"]]
                if not tokens:
                    continue
                private = ""
                if not (self.group_whitelist.managed and self._group_related(demand)):
                    try:
                        private = self.backend.can_private_message(demand["merchant_id"])
                    except IntegrationUnavailable:
                        pass
                channel = private if isinstance(private, str) and private else demand["conversation_id"]
                grouped.setdefault((demand["merchant_id"], channel), []).append((demand, result, tokens))
            for (merchant, channel), items in grouped.items():
                key = "followup:" + stable_id(merchant, channel, [(item[0]["id"], item[2]) for item in items])
                if self.store.action(key):
                    continue
                self._queue_followup(key, items, day, channel)

    def _queue_followup(self, key, items, day, channel, group_id=None):
        entries, texts, updates = [], [], []
        for demand, result, tokens in items:
            quota = dict(demand["quota"])
            quota[day] = quota.get(day, 0) + 1
            unanswered = demand["unanswered"] + 1
            paused = unanswered >= self.settings.unanswered_limit
            updates.append({**demand, "quota": quota, "unanswered": unanswered, "pending_notification": key,
                            "state": "paused" if paused else "active", "pause_reason": "no_response" if paused else ""})
            entries.append({"demand_id": demand["id"], "tokens": tokens, "condition_version": demand["condition_version"], "quota_day": day})
            reply_group = (demand["group_id"] if channel == demand["conversation_id"] else "") if group_id is None else (
                group_id if channel == group_id else "")
            texts.append(self._summary(demand, result, reply_group_id=reply_group)
                         + (" 如仍需继续找，请回复；主动跟进已暂停。" if paused else ""))
        action = self._message(key, items[0][0], channel, "\n".join(texts), entries=entries, followup=True, group_id=group_id)
        if action is not None:
            for demand in updates:
                self.store.put("demand", demand["id"], demand)
                self.store.put("quota_reservation", stable_id(key, demand["id"]), {"day": day, "state": "held", "demand_id": demand["id"]})
        return action

    def _dispatch(self) -> None:
        if self.group_whitelist.managed:
            for action in self.store.actions(("queued",)):
                if action["kind"] in {"message", "backend"} and not self.group_action_current(action):
                    self._cancel_group_action(action)
        control = self._execution_control
        if control is not None:
            for action in self.store.actions(("queued",)):
                if action["kind"] in {"message", "backend", REMINDER_KIND} and control.action_before_control_start(action):
                    self._cancel_group_action(action, "control_start_no_send")
        if self.workbench_control is not None:
            self.workbench_control.before_dispatch(self)
        for action in self.store.actions(("confirmed", "submitted")):
            if action["kind"] in {"message", "backend"} and (action["state"] == "confirmed" or self._technical_message(action, action["outcome"])):
                self._apply_action(action)
        for action in self.store.actions(("unknown", "submitted")):
            if action["kind"] not in {"message", "backend"}:
                continue
            if action["kind"] == "backend" and action["payload"].get("operation") == "sync_membership":
                self.inspect_membership_action(action)
                continue
            if action["kind"] == "backend" and action["payload"].get("operation") == "mark_sold":
                self.inspect_sold_action(action)
                continue
            dependency = self.messenger if action["kind"] == "message" else self.backend
            try:
                outcome = dependency.inspect(action)
            except (IntegrationUnavailable, TimeoutError, ConnectionError):
                continue
            state = outcome.get("state") if isinstance(outcome, dict) else None
            if state == "confirmed":
                self.store.settle(action["action_key"], "confirmed", outcome)
                self._apply_action(self.store.action(action["action_key"]))
            elif action["kind"] == "message" and self._technical_message(action, outcome):
                self.store.settle(action["action_key"], "submitted", outcome)
                self._apply_action(self.store.action(action["action_key"]))
                self.store.audit("technical-send:" + action["action_key"], "message_technical_sent", action["group_id"], action["subject"],
                                 "local_outbound_echo", {"receiver_visible": False, "recipient_read": False, "message_id": outcome["message_id"]})
            elif (isinstance(outcome, dict) and state not in {"unknown", "submitted", "executing"}
                    and (outcome.get("definitely_not_sent") is True or outcome.get("definitely_not_executed") is True)):
                with self.store.transaction():
                    if self.store.settle(action["action_key"], "blocked", outcome):
                        self._release_quota(action)
                        self._issue("action", action["action_key"], "retry_requires_decision", "已核实未执行，可由业务决定续办", action)
        for action in self.store.due(("message", "backend")):
            key = action["action_key"]
            payload = action["payload"]
            if not self.group_action_current(action):
                self._cancel_group_action(action)
                continue
            if (self.store.get("action_hold", key) or {}).get("state") == "active":
                continue
            subject = self.store.get("publication", action["subject"]) or self.store.get("batch", action["subject"])
            if subject and subject.get("human_paused"):
                continue
            if self._pending_input(action["merchant_id"]):
                continue
            stale = any((self.store.get("demand", item["demand_id"]) or {}).get("condition_version") != item["condition_version"]
                        or (self.store.get("demand", item["demand_id"]) or {}).get("state") in TERMINAL
                        or (self.store.get("demand", item["demand_id"]) or {}).get("human_paused")
                        or (self.store.get("demand", item["demand_id"]) or {}).get("group_rule_routes")
                        for item in payload.get("entries", []))
            if stale:
                self.store.settle(key, "cancelled", {"reason": "demand changed before dispatch"})
                self._release_quota(action)
                continue
            if not self.settings.send_enabled:
                self.store.settle(key, "blocked", {"reason": "external execution disabled", "definitely_not_sent": True})
                self._release_quota(action)
                continue
            claimed = self.store.claim(key)
            if not claimed:
                continue
            try:
                with control.lock if control is not None else nullcontext():
                    if not self.group_action_current(claimed):
                        self._cancel_group_action(claimed)
                        continue
                    if control is not None:
                        live = self.store.action(key)
                        if live["state"] != "executing" or live["lease_token"] != claimed["lease_token"]:
                            continue
                        if control.action_before_control_start(live):
                            self._cancel_group_action(live, "control_start_no_send")
                            continue
                        if not control.action_allowed(live):
                            self.store.settle(key, "blocked", {"reason": "control_changed_before_send"}, token=claimed["lease_token"])
                            self._release_quota(live)
                            continue
                    if payload.get("operation") == "sync_membership":
                        try:
                            evidence = self._membership_preflight(claimed)
                        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
                            outcome = {"state": "blocked", "reason": "membership_changed_before_execution"}
                            self.store.settle(key, "blocked", outcome, token=claimed["lease_token"])
                            self.store.audit("membership-preflight:" + stable_id(key, claimed["attempts"]),
                                "membership_preflight", action["group_id"], key, "membership_authority", outcome)
                            self._issue("action", key, "membership_changed_before_execution", "会员当前状态或同步权限已变化，原动作未提交", action)
                            continue
                        self.store.audit("membership-preflight:" + stable_id(key, claimed["attempts"]),
                            "membership_preflight", action["group_id"], key, evidence["source"]["id"], {"state": "verified", "evidence": evidence})
                    if payload.get("operation") == "mark_sold":
                        try:
                            evidence = self._sold_preflight(claimed)
                        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
                            outcome = {"state": "blocked", "reason": "sold_changed_before_execution",
                                       "definitely_not_executed": True, "same_key_retry_allowed": False,
                                       "proof_basis": "local_preflight"}
                            self.store.settle(key, "blocked", outcome, token=claimed["lease_token"])
                            self.store.audit("sold-preflight:" + stable_id(key, claimed["attempts"]),
                                "sold_preflight", action["group_id"], key, "inventory_authority", outcome)
                            self._issue("action", key, "sold_changed_before_execution", "报售当前原帖、库存、版本或权限已变化，原动作未提交", action)
                            continue
                        self.store.audit("sold-preflight:" + stable_id(key, claimed["attempts"]),
                            "sold_preflight", action["group_id"], key, evidence["query_receipt"]["source"]["id"],
                            {"state": "verified", "evidence": evidence})
                    outcome = self.messenger.send(payload, key) if action["kind"] == "message" else self.backend.execute(payload["operation"], payload, key)
                if (payload.get("operation") not in {"sync_membership", "mark_sold"} and (not isinstance(outcome, dict)
                        or outcome.get("state") not in {"submitted", "confirmed", "unknown", "blocked", "failed"})):
                    outcome = {"state": "unknown", "reason": "adapter returned no verifiable execution state"}
            except (IntegrationUnavailable, PermissionError, ValueError, TypeError, KeyError) as exc:
                outcome = {"state": "unknown", "reason": str(exc)}
            except (TimeoutError, ConnectionError):
                outcome = {"state": "unknown", "reason": "transport outcome requires reconciliation"}
            if payload.get("operation") == "sync_membership":
                outcome = self._settle_membership_receipt(claimed, outcome, "execute", token=claimed["lease_token"])["outcome"]
            elif payload.get("operation") == "mark_sold":
                outcome = self._settle_sold_receipt(claimed, outcome, "execute", token=claimed["lease_token"])["outcome"]
            else:
                self.store.settle(key, outcome["state"], outcome, token=claimed["lease_token"])
            if action["kind"] == "message" and outcome["state"] in {"submitted", "confirmed", "unknown"} and outcome.get("message_id"):
                if self.store.get("message_submission", key) is None:
                    self.store.put("message_submission", key, {field: outcome.get(field) for field in
                        ("scope", "action_key", "message_id", "account_id", "binding_id", "conversation_id")})
            if outcome["state"] == "confirmed":
                self._apply_action(self.store.action(key))
            elif outcome["state"] in {"unknown", "blocked", "failed"}:
                self._issue("action", key, "execution_" + outcome["state"], outcome.get("reason", "执行结果需核对"), action)
                if outcome.get("definitely_not_sent") is True:
                    self._release_quota(action)
            self.store.audit("execution:" + key, "action_" + outcome["state"], action["group_id"], key,
                             "transport" if action["kind"] == "message" else "platform_write", {"kind": action["kind"], "receiver_visible": outcome.get("receiver_visible") is True})

    def _cancel_group_action(self, action, reason=None):
        key = action["action_key"]
        with self.store.transaction():
            current = self.store.action(key)
            if not current or current["state"] != action["state"]:
                return
            batch = self.store.get("batch", action["payload"].get("batch_id", ""))
            reason = reason or ("wecom_recovery_no_send" if self._recovered_action_source(action, batch) else "wecom_group_not_active")
            if self.store.settle(key, "cancelled", {"reason": reason}, token=action.get("lease_token") or None):
                self._release_quota(action)

    def _technical_message(self, action: dict, outcome: dict) -> bool:
        if (action["kind"] != "message" or not isinstance(outcome, dict) or outcome.get("state") != "submitted"
                or outcome.get("proof_level") != "local_echo_confirmed" or outcome.get("local_echo_confirmed") is not True):
            return False
        submission = self.store.get("message_submission", action["action_key"])
        if submission is None or any(not isinstance(submission.get(field), str) or not submission[field] for field in
                                     ("message_id", "account_id", "binding_id", "conversation_id")):
            return False
        expected = {"scope": self.store.scope, "action_key": action["action_key"], "conversation_id": action["payload"]["conversation_id"],
                    **{field: submission[field] for field in ("message_id", "account_id", "binding_id")}}
        if self.group_whitelist.managed and self._group_related(action) and any(
                action["payload"].get(field) != expected[field] for field in ("account_id", "binding_id")):
            return False
        if any(submission.get(field) != value or outcome.get(field) != value for field, value in expected.items()):
            return False
        evidence = outcome.get("evidence")
        return (isinstance(evidence, dict) and evidence.get("source") == "local_outbound_echo"
                and evidence.get("message_id") == expected["message_id"] and evidence.get("conversation_id") == expected["conversation_id"])

    def _reconcile_outbounds(self) -> None:
        for observation in self.store.list("outbound_observation"):
            if observation["state"] != "pending":
                continue
            event = observation["event"]
            if self.group_whitelist.managed and self._group_related(event) and not self.wecom_source_current(event):
                self.store.put("outbound_observation", observation["id"], {**observation, "state": "group_not_active"})
                continue
            conversation = event.get("conversation_id", "")
            timestamp = event.get("occurred_at")
            cutoff = float(timestamp) if type(timestamp) in {int, float} and math.isfinite(timestamp) else observation["observed_at"]
            source = {**event, "wecom_epoch": observation.get("wecom_epoch")}
            candidates = [item for item in self.store.actions() if item["kind"] == "message"
                          and item["payload"].get("conversation_id") == conversation
                          and self._same_group_work(source, self._source_batch(item["payload"]) or item)]
            known_machine = any(self._outbound_matches(event, item) for item in candidates)
            if known_machine:
                self.store.put("outbound_observation", observation["id"], {**observation, "state": "machine_echo"})
                continue
            if any(item["state"] in {"executing", "unknown", "submitted"} and not (item["outcome"].get("message_id")) for item in candidates):
                continue
            old_batches = [item for item in self.store.list("batch") if item["conversation_id"] == conversation
                           and self._same_group_work(source, item)
                           and item["created_at"] <= observation["observed_at"]
                           and all(type(source.get("occurred_at")) not in {int, float} or source["occurred_at"] <= cutoff for source in item["events"])
                           and (item.get("closed_by_outbound") == observation["id"] or item["created_at"] < observation["observed_at"])]
            old_ids = {item["id"] for item in old_batches}
            with self.store.transaction():
                for batch in old_batches:
                    if batch["state"] in {"waiting", "processing", "blocked"}:
                        self.store.put("batch", batch["id"], {**batch, "human_paused": True, "manual_hold_event": observation["id"]})
                        self._issue("batch", batch["id"], "operator_outbound_review", "同会话出现未归属机器的出站消息，须核对原事项是否已人工处理", batch)
                for kind in ("demand", "publication"):
                    for entity in self.store.list(kind):
                        source_ids = set(entity.get("source_batch_ids", [])) | {entity.get("batch_id"), entity.get("last_batch_id")}
                        if not source_ids.intersection(old_ids) or entity["state"] in TERMINAL or entity.get("created_at", 0) > observation["observed_at"]:
                            continue
                        outstanding = entity.get("pending_since") is not None or bool(entity.get("pending_notification")) or any(action["state"] in {"queued", "blocked"} and (action["subject"] == entity["id"]
                            or any(entry.get("demand_id") == entity["id"] for entry in action["payload"].get("entries", []))) for action in candidates)
                        if outstanding:
                            self.store.put(kind, entity["id"], {**entity, "human_paused": True, "manual_hold_event": observation["id"]})
                            self._issue(kind, entity["id"], "operator_outbound_review", "人工出站可能已处理此项旧任务，等待业务核对", entity)
                for action in candidates:
                    if action["state"] != "queued" or action["created_at"] > min(observation["observed_at"], cutoff):
                        continue
                    self.store.put("action_hold", action["action_key"], {"state": "active", "event_id": observation["id"]})
                    self._issue("action", action["action_key"], "operator_outbound_review", "旧排队消息因同会话人工出站暂缓，须核对后继续", action)
                self.store.put("outbound_observation", observation["id"], {**observation, "state": "operator_review", "affected_batch_ids": sorted(old_ids)})

    def _outbound_matches(self, event: dict, action: dict) -> bool:
        receipt = self.store.get("message_submission", action["action_key"]) or action["outcome"]
        if not receipt.get("message_id") or not event.get("message_id"):
            return False
        if receipt.get("scope") != self.store.scope or receipt.get("action_key") != action["action_key"]:
            return False
        if any(not event.get(field) or receipt.get(field) != event.get(field) for field in ("account_id", "binding_id", "conversation_id")):
            return False
        identifier = event["message_id"]
        canonical = f"personal:{event['account_id']}:{identifier}" if identifier.isascii() and identifier.isdecimal() else identifier
        return receipt["message_id"] == canonical

    def _pending_input(self, merchant_id: str) -> bool:
        if self.workbench_control is not None:
            return self.workbench_control.pending_input(self, merchant_id)
        for batch in self.store.list("batch"):
            if batch["type"] != "wechat.message" or batch["state"] not in {"waiting", "processing", "blocked"}:
                continue
            if batch.get("human_dismissed") or batch.get("manual_hold_event") or not self.group_work_current(batch):
                continue
            if batch.get("merchant_id") == merchant_id:
                return True
            try:
                member = self._resolve(batch["sender_id"], batch["group_id"])
            except IntegrationUnavailable:
                continue
            if member["merchant_id"] == merchant_id:
                return True
        return False

    def _release_quota(self, action: dict) -> None:
        with self.store.transaction():
            for entry in action["payload"].get("entries", []):
                demand = self.store.get("demand", entry["demand_id"])
                if not demand or demand.get("pending_notification") != action["action_key"]:
                    continue
                quota = dict(demand["quota"])
                reservation_id = stable_id(action["action_key"], demand["id"])
                reservation = self.store.get("quota_reservation", reservation_id)
                if reservation and reservation["state"] == "held":
                    quota[reservation["day"]] = max(0, quota.get(reservation["day"], 0) - 1)
                    self.store.put("quota_reservation", reservation_id, {**reservation, "state": "released"})
                state = "active" if demand["state"] == "paused" and demand.get("pause_reason") == "no_response" else demand["state"]
                self.store.put("demand", demand["id"], {**demand, "quota": quota, "unanswered": max(0, demand["unanswered"] - 1),
                                 "pending_notification": "", "state": state})

    def _apply_action(self, action: dict) -> None:
        with self.store.transaction():
            key = action["action_key"]
            if self.store.get("applied", key):
                return
            payload = action["payload"]
            if action["kind"] == "message":
                for entry in payload.get("entries", []):
                    demand = self.store.get("demand", entry["demand_id"])
                    if demand and demand["condition_version"] == entry["condition_version"]:
                        notified = list(set(demand["notified_tokens"]) | set(entry["tokens"]))
                        remaining = [item for item in demand["current_matches"].values() if item["token"] not in notified]
                        self.store.put("demand", demand["id"], {**demand, "notified_tokens": notified,
                            "pending_notification": "" if demand.get("pending_notification") == key else demand.get("pending_notification", ""),
                            "pending_since": (demand.get("pending_since") or self.clock()) if remaining else None})
            elif payload["operation"] == "mark_sold":
                publication = self.store.get("publication", payload["publication_id"])
                complete_scope = payload["all_sold"] and set(payload["product_ids"]) == set(publication["product_ids"])
                self.store.put("publication", publication["id"], {**publication, "state": "sold" if complete_scope else "partially_sold"})
                self.store.audit("sale-confirmed:" + key, "seller_report_sale", publication["group_id"], publication["id"], "seller_report",
                                 {"quantity": payload["sale_quantity"], "all_sold": payload["all_sold"], "platform_order": False})
                for demand in self.store.list("demand"):
                    if demand["state"] not in TERMINAL:
                        self.store.queue("refresh-sale:" + stable_id(key, demand["id"]), "refresh", demand["id"],
                                         {"demand_id": demand["id"]}, group_id=demand["group_id"], merchant_id=demand["merchant_id"])
            self.store.put("applied", key, {"state": action["state"], "proof_level": action["outcome"].get("proof_level", "adapter_confirmation"),
                           "receiver_visible": action["outcome"].get("receiver_visible") is True, "at": self.clock()})

    def _issue(self, kind: str, identifier: str, reason: str, text: str, context: dict) -> dict:
        issue_id = stable_id(kind, identifier, reason)
        issue = self.store.get("issue", issue_id)
        if issue and issue["state"] == "open":
            return issue
        issue = self.store.put("issue", issue_id, {"kind": kind, "subject_id": identifier, "reason": reason, "summary": str(text)[:1000],
            "group_id": context.get("group_id", ""), "merchant_id": context.get("merchant_id", ""), "state": "open", "pause_scope": "item",
            "evidence_ids": [event["event_id"] for event in context.get("events", [])]})
        if kind in {"demand", "publication"}:
            entity = self.store.get(kind, identifier)
            if entity and not entity.get("human_paused"):
                self.store.put(kind, identifier, {**entity, "human_paused": True, "pause_reason": "decision_required"})
        self.store.audit("issue:" + issue_id, "human_decision_required", issue["group_id"], identifier, "workflow", {"issue_id": issue_id, "reason": reason})
        return issue

    def decide(self, kind: str, identifier: str, body: dict, operator: str) -> dict:
        """Apply a versioned operator decision to exactly one reviewed object."""
        if not isinstance(operator, str) or not operator.strip() or not isinstance(body, dict):
            raise PermissionError("authenticated operator decision is required")
        with self.store.transaction():
            entity = self.store.action(identifier) if kind == "action" else self.store.get(kind, identifier)
            if entity is None:
                raise KeyError("decision target does not exist")
            version = entity.get("_version", entity.get("updated_at"))
            if body.get("expected_version") != version:
                raise TradeConflict("decision target changed after review")
            decision = body.get("decision", body.get("action"))
            automatic_pause = kind == "demand" and entity.get("state") == "paused" and entity.get("pause_reason") == "no_response"
            if kind == "publication" and entity.get("seller_report_anchor"):
                raise TradeConflict("seller report associations are read-only; review the original sale action")
            if (self._execution_control is not None and kind in {"demand", "batch", "publication"}
                    and decision == "resume" and not entity.get("human_paused") and not automatic_pause and "automation_after" in entity):
                return entity
            if kind == "issue" and entity.get("reason") == ISSUE_REASON:
                return self.posting.decide(entity, body, operator)
            if kind == "action" and entity["kind"] in {"posting_check", REMINDER_KIND}:
                raise ValueError("posting actions do not support manual execution")
            if (decision in {"split", "merge", "associate"} or kind == "demand" and decision in {"correct", "revise", "cancel", "complete"}
                    or kind == "batch" and (decision == "correct" or "recognition" in body)) and (
                    not isinstance(body.get("reason"), str) or not body["reason"].strip() or len(body["reason"]) > 2000):
                raise ValueError("reviewed corrections require an audit reason")
            if kind == "action":
                if decision in {"retry", "resume", "continue"}:
                    if not self.group_action_current(entity):
                        raise TradeConflict("WeCom group is not active for this action")
                    if (self._execution_control is not None and entity["kind"] in {"message", "backend"}
                            and self._execution_control.action_before_control_start(entity)):
                        raise TradeConflict("action predates the current automation start")
                if self.workbench_control is not None and entity["state"] in {"executing", "unknown", "submitted", "confirmed"}:
                    raise TradeConflict("executing or submitted actions require reconciliation and cannot be changed by an operator")
                if decision in {"resume", "continue"} and (self.store.get("action_hold", identifier) or {}).get("state") == "active":
                    hold = self.store.get("action_hold", identifier)
                    self.store.put("action_hold", identifier, {**hold, "state": "resolved", "operator": operator})
                    self.store.settle(identifier, "queued", {"operator": operator, "manual_hold_resolved": True})
                elif decision == "retry":
                    proof = entity["outcome"]
                    if entity["kind"] == "backend" and entity["payload"].get("operation") == "sync_membership":
                        if (entity["state"] != "blocked" or proof.get("definitely_not_executed") is not True
                                or proof.get("same_key_retry_allowed") is not True or proof.get("association_verified") is not True
                                or proof.get("proof_basis") != "same_action_inspection"
                                or (proof.get("receipt") or {}).get("attempt") != entity["attempts"]):
                            raise TradeConflict("membership retry requires same-action nonexecution and same-key permission")
                        if not isinstance(body.get("reason"), str) or not body["reason"].strip() or len(body["reason"]) > 2000:
                            raise ValueError("membership retry requires a review reason")
                        try:
                            self._membership_preflight(entity)
                        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
                            raise TradeConflict("current membership or synchronization permission changed") from None
                    if entity["kind"] == "backend" and entity["payload"].get("operation") == "mark_sold":
                        if (entity["state"] != "blocked" or proof.get("phase") != "inspect"
                                or proof.get("definitely_not_executed") is not True
                                or proof.get("same_key_retry_allowed") is not True or proof.get("association_verified") is not True
                                or proof.get("proof_basis") != "same_action_inspection"
                                or (proof.get("receipt") or {}).get("attempt") != entity["attempts"]):
                            raise TradeConflict("sale retry requires same-action nonexecution and same-key permission")
                        if not isinstance(body.get("reason"), str) or not body["reason"].strip() or len(body["reason"]) > 2000:
                            raise ValueError("sale retry requires a review reason")
                        try:
                            self._sold_preflight(entity)
                        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
                            raise TradeConflict("current sale source, inventory, version or permission changed") from None
                    if not (proof.get("definitely_not_sent") is True or proof.get("definitely_not_executed") is True):
                        raise TradeConflict("uncertain action must be inspected before retry")
                    self._reserve_retry(entity)
                    self.store.settle(identifier, "queued", {"operator": operator, "prior_proof": proof})
                elif decision == "cancel":
                    self.store.settle(identifier, "cancelled", {"operator": operator})
                    self._release_quota(entity)
                else:
                    raise ValueError("unsupported action decision")
                result = self.store.action(identifier)
            elif kind == "demand" and decision == "split":
                result = self._split_demand(entity, body, operator)
            elif kind == "demand" and decision == "merge":
                result = self._merge_demands(entity, body, operator)
            elif kind == "publication" and decision in {"associate", "correct"}:
                self._prepare_reassociation(kind, entity)
                product_ids = self._product_ids(body.get("product_ids", []))
                if not product_ids:
                    raise ValueError("association requires an explicit product scope")
                filters = self._filters(body.get("filters", entity["filters"]))
                changes = {"filters": filters, "requested_product_ids": product_ids, "product_ids": [],
                           "association_version": entity.get("association_version", 1) + 1,
                           "human_paused": False, "next_check_at": self.clock()}
                if self._execution_control is not None and entity.get("human_paused"):
                    changes.update(automation_after=max(self.clock(), entity.get("automation_after", 0)),
                                   pause_reason="", human_pause_detail="")
                if entity.get("reference_required"):
                    links, message_ids = select_source_references(body, entity["sources"], allow_fallback=False)
                    price = body.get("quoted_price", entity["quoted_price"])
                    if price is not None and (type(price) not in {int, float} or not math.isfinite(price) or price < 0):
                        raise ValueError("invalid corrected publication price")
                    changes.update(source_links=links, source_message_ids=message_ids, quoted_price=price,
                                   quantity=self._quantity(body.get("quantity", entity["quantity"])), state="waiting_reference")
                    _goods, reliable, receipts = self._resolve_reference_products({**entity, **changes})
                    changes.update(reference_receipts=receipts, quantity_reliable=reliable)
                else:
                    snapshot = query_goods_snapshot(self.backend, entity["merchant_id"], filters, seller_id=entity["merchant_id"],
                                                    group_id=entity["group_id"], queried_at=self.clock())
                    allowed = {item["id"] for item in snapshot["products"] if item.get("seller_id") == entity["merchant_id"]}
                    if not set(product_ids).issubset(allowed):
                        raise ValueError("product association is not supported by authoritative seller inventory")
                    changes["query_receipt"] = snapshot["query_receipt"]
                    changes["state"] = "waiting_listing"
                result = self.store.put(kind, identifier, {**entity, **changes}, expected_version=version)
                self._audit_publication_query(result,
                    {"reference_receipts": result["reference_receipts"]} if entity.get("reference_required")
                    else {"query_receipt": result["query_receipt"]},
                    "platform_reference" if entity.get("reference_required") else "platform_snapshot")
            elif kind == "issue" and decision in {"resume", "continue", "correct", "cancel", "complete", "retry", "associate"}:
                target_kind = entity["kind"]
                target_id = entity["subject_id"]
                target = self.store.action(target_id) if target_kind == "action" else self.store.get(target_kind, target_id)
                if target is None or body.get("subject_expected_version") != target.get("_version"):
                    raise TradeConflict("linked subject version must be reviewed with the issue")
                held_action = target_kind == "action" and (self.store.get("action_hold", target_id) or {}).get("state") == "active"
                target_decision = body.get("subject_decision", ("resume" if held_action else "retry") if target_kind == "action" else decision)
                self.decide(target_kind, target_id, {**body, "decision": target_decision, "expected_version": target["_version"]}, operator)
                result = self.store.put("issue", identifier, {**entity, "state": "resolved", "decision": target_decision}, expected_version=version)
            elif kind in {"demand", "publication", "batch", "issue"}:
                changes = {}
                if decision == "pause":
                    changes.update(human_paused=True, pause_reason="human_decision", human_pause_detail=body.get("reason", ""))
                elif decision in {"dismiss", "ignore"} and kind == "batch":
                    self._prepare_reassociation(kind, entity)
                    changes.update(state="processed", human_dismissed=True)
                elif decision in {"resume", "continue"} or kind == "batch" and decision in {"correct", "associate"}:
                    changes.update(human_paused=False)
                    if kind == "demand":
                        changes.update(state="active", unanswered=0, pause_reason="")
                    elif kind == "batch":
                        self._prepare_reassociation(kind, entity, resume_pending=decision in {"resume", "continue"}
                            and "recognition" not in body and entity["state"] in {"waiting", "processing", "blocked"})
                        revision = entity.get("recognition_revision", 0) + 1
                        changes.update(state="waiting", quiet_at=self.clock(), recognition_revision=revision)
                        if "recognition" in body:
                            recognition = body["recognition"]
                            if not isinstance(recognition, dict) or not isinstance(recognition.get("intents"), list) or len(recognition["intents"]) > 20:
                                raise ValueError("corrected recognition must contain bounded structured intents")
                            changes.update(recognition=recognition,
                                           original_recognition=entity.get("original_recognition", entity.get("recognition")), corrected_by=operator)
                        self.store.queue("process:" + identifier + ":" + str(revision), "batch_work", entity["subject"],
                                         {"batch_id": identifier, "recognition_revision": revision}, self.clock(), entity["group_id"])
                    elif kind == "publication":
                        changes.update(state="waiting_listing", next_check_at=self.clock())
                        if entity.get("reference_required"):
                            changes["state"] = entity["state"] if entity["state"] in {"linked", "partially_sold"} else "waiting_reference"
                            if entity.get("collected_publication"):
                                changes.update(entity["collected_publication"], collected_publication=None)
                    elif kind == "issue":
                        changes.update(state="resolved", decision=body.get("resolution", "continued"))
                elif decision in {"cancel", "complete"} and kind == "demand":
                    changes.update(state="cancelled" if decision == "cancel" else "completed")
                    changes.update(self._manual_demand_protection(entity))
                elif decision in {"revise", "correct"} and kind == "demand":
                    filters = self._filters(body.get("filters", entity["filters"]))
                    quantity = self._quantity(body.get("quantity", entity.get("quantity")))
                    if quantity is not None and quantity < entity["completed_quantity"]:
                        raise ValueError("corrected target is below completed quantity")
                    changes.update(filters=filters, quantity=quantity, condition_version=entity["condition_version"] + 1,
                                   state="active", human_paused=False, current_matches={}, notified_tokens=[], pending_since=None, unanswered=0)
                    changes.update(self._manual_demand_protection(entity))
                    if entity.get("collected_update"):
                        changes.update(resolved_collected_update=entity["collected_update"], collected_update=None)
                else:
                    raise ValueError("unsupported decision")
                if (self._execution_control is not None and (entity.get("human_paused") or automatic_pause)
                        and changes.get("human_paused") is False):
                    changes.update(automation_after=max(self.clock(), entity.get("automation_after", 0)),
                                   pause_reason="", human_pause_detail="")
                result = self.store.put(kind, identifier, {**entity, **changes}, expected_version=version)
            else:
                raise ValueError("unsupported decision target")
            decision_key = "decision:" + stable_id(kind, identifier, version, body, operator)
            if kind == "demand" and decision in {"resume", "continue"} and result.get("collected_update"):
                collected = result["collected_update"]
                batch = self.store.get("batch", collected["batch_id"])
                self._change_demand(collected["intent"], self._filters(collected["intent"].get("filters", {})), batch, decision_key + ":continuation")
                result = self.store.get("demand", identifier)
                result.pop("collected_update", None)
                result = self.store.put("demand", identifier, result)
            if kind == "publication" and decision in {"resume", "continue"} and result.get("collected_sale"):
                original = result["collected_sale"]
                batch = self.store.get("batch", result["batch_id"])
                self._sold({**original, "publication_id": identifier}, batch, decision_key + ":continuation")
                result.pop("collected_sale", None)
                result = self.store.put("publication", identifier, result)
            self.store.audit(decision_key, "human_decision", result.get("group_id", ""),
                             identifier, "operator", {"operator": operator, "decision": body, "target_kind": kind})
        if kind == "demand" and result["state"] == "active" and not result.get("human_paused"):
            self._refresh(result, initial=False)
        if kind == "publication" and decision in {"resume", "continue"} and result.get("reference_required"):
            self._link_reference_publication(result)
            result = self.store.get("publication", identifier)
        return result

    def _reserve_retry(self, action: dict) -> None:
        if not action["payload"].get("followup"):
            return
        if not self.settings.send_enabled:
            raise TradeConflict("external execution must be enabled before retry")
        if self._next_window() > self.clock():
            raise TradeConflict("followup retry must respect the active notification window")
        day = datetime.fromtimestamp(self.clock(), BEIJING).date().isoformat()
        for entry in action["payload"].get("entries", []):
            demand = self.store.get("demand", entry["demand_id"])
            reservation_id = stable_id(action["action_key"], demand["id"])
            reservation = self.store.get("quota_reservation", reservation_id)
            if reservation and reservation["state"] == "held":
                continue
            if demand["state"] in TERMINAL or demand.get("human_paused") or demand["condition_version"] != entry["condition_version"]:
                raise TradeConflict("followup no longer addresses an active reviewed demand")
            quota = dict(demand["quota"])
            if quota.get(day, 0) >= self.settings.followup_daily_limit or demand["unanswered"] >= self.settings.unanswered_limit:
                raise TradeConflict("followup retry would exceed the demand allowance")
            quota[day] = quota.get(day, 0) + 1
            unanswered = demand["unanswered"] + 1
            self.store.put("demand", demand["id"], {**demand, "quota": quota, "unanswered": unanswered,
                           "pending_notification": action["action_key"], "state": "paused" if unanswered >= self.settings.unanswered_limit else "active"})
            self.store.put("quota_reservation", reservation_id, {"day": day, "state": "held", "demand_id": demand["id"]})

    def _manual_demand_protection(self, *sources: dict) -> dict:
        pending = [item["id"] for item in self.store.list("batch") if item["state"] in {"waiting", "processing", "blocked"}]
        return {"manual_corrected_at": self.clock(), "manual_protected_batches": list(dict.fromkeys(
            [*(batch_id for source in sources for batch_id in source.get("manual_protected_batches", [])), *pending]))}

    def _prepare_reassociation(self, kind: str, entity: dict, *, resume_pending: bool = False) -> None:
        subjects = {entity["id"]}
        if kind == "batch":
            matters = [item for name in ("demand", "publication") for item in self.store.list(name)
                       if entity["id"] in {*item.get("source_batch_ids", []), item.get("batch_id"), item.get("last_batch_id")}]
            decisions = [item["data"].get("decision", {}) for item in self.store.evidence()
                         if item["name"] == "human_decision" and item["subject"] == entity["id"]]
            if matters or entity.get("corrected_by") or any(
                    not resume_pending or item.get("decision", item.get("action")) not in {"pause", "resume", "continue"}
                    for item in decisions):
                raise TradeConflict("registered matters and reviewed decisions must be corrected on their current object")
        actions = [item for item in self.store.actions() if item["kind"] in {"message", "backend"}
                   and (item["subject"] in subjects or item["payload"].get("batch_id") == entity["id"])]
        if any(item["state"] in {"executing", "submitted", "unknown"}
               and (kind == "batch" or not self._technical_message(item, item["outcome"])) for item in actions):
            raise TradeConflict("submitted or uncertain side effects cannot be replayed through reassociation")
        if any(item["state"] == "confirmed" and (kind == "batch" or item["kind"] == "backend") for item in actions):
            raise TradeConflict("confirmed side effects cannot be replayed through reassociation")
        for action in actions:
            if action["state"] in {"queued", "blocked", "failed"}:
                self.store.settle(action["action_key"], "cancelled", {"reason": "superseded by reviewed association"})
                self._release_quota(action)

    def _split_demand(self, entity: dict, body: dict, operator: str) -> dict:
        if entity["state"] in TERMINAL or entity.get("pending_notification") or self._has_unresolved_message(entity["id"]):
            raise TradeConflict("split requires an open demand without an unresolved notification")
        parts = body.get("parts")
        if not isinstance(parts, list) or not 2 <= len(parts) <= 10:
            raise ValueError("split requires two to ten explicit parts")
        if entity["quantity"] is None and any(part.get("quantity") is not None for part in parts):
            raise ValueError("split cannot invent a target quantity")
        prepared = []
        for index, part in enumerate(parts):
            if not isinstance(part, dict):
                raise ValueError("split part must be structured")
            filters = self._merge_filters(entity["filters"], self._filters(part.get("filters", {})))
            quantity = self._quantity(part.get("quantity"))
            if not filters:
                raise ValueError("split part requires conditions")
            prepared.append((index, filters, quantity))
        remaining = entity["quantity"] - entity["completed_quantity"] if entity["quantity"] is not None else None
        if remaining is not None and (any(item[2] is None for item in prepared) or sum(item[2] for item in prepared) != remaining):
            raise ValueError("split quantities must equal the remaining target")
        children = []
        for index, filters, quantity in prepared:
            identifier = stable_id("split", entity["id"], entity["_version"], index)
            child = {**entity, "filters": filters, "quantity": quantity, "completed_quantity": 0, "condition_version": entity["condition_version"] + 1,
                     "state": "active", "human_paused": False, "current_matches": {}, "notified_tokens": [], "pending_since": None,
                     "pending_notification": "", "result_id": "", "parent_demand_id": entity["id"], "corrected_by": operator,
                     **self._manual_demand_protection(entity)}
            for field in ("collected_update", "merged_into", "split_children"):
                child.pop(field, None)
            self.store.put("demand", identifier, child)
            self.store.queue("refresh:" + identifier, "refresh", identifier, {"demand_id": identifier}, group_id=child["group_id"], merchant_id=child["merchant_id"])
            children.append(identifier)
        return self.store.put("demand", entity["id"], {**entity, "state": "split", "split_children": children,
                              "condition_version": entity["condition_version"] + 1}, expected_version=entity["_version"])

    def _merge_demands(self, entity: dict, body: dict, operator: str) -> dict:
        identifiers = self._product_ids(body.get("demand_ids", []))
        identifiers = list(dict.fromkeys([entity["id"], *identifiers]))
        if not 2 <= len(identifiers) <= 10:
            raise ValueError("merge requires two to ten explicit demands")
        expected = body.get("expected_versions", {})
        sources = []
        for identifier in identifiers:
            source = self.store.get("demand", identifier)
            if (source is None or source["merchant_id"] != entity["merchant_id"] or source["state"] in TERMINAL
                    or source.get("group_id", "") != entity.get("group_id", "")
                    or source.get("conversation_id", "") != entity.get("conversation_id", "")
                    or not self._same_group_work(self._source_batch(entity) or entity, self._source_batch(source) or source)
                    or source.get("pending_notification") or self._has_unresolved_message(identifier)):
                raise TradeConflict("merge sources must belong to the same merchant and group and have no unresolved notification")
            if identifier != entity["id"] and expected.get(identifier) != source["_version"]:
                raise TradeConflict("every merge source version must be reviewed")
            sources.append(source)
        if "filters" not in body and any(normalize_filters(source["filters"]) != normalize_filters(entity["filters"]) for source in sources):
            raise ValueError("conflicting demand conditions require an explicit merged condition decision")
        filters = self._filters(body.get("filters", entity["filters"]))
        if not filters:
            raise ValueError("merged demand requires explicit conditions")
        quantities = [source["quantity"] for source in sources]
        if any(value is None for value in quantities) and any(value is not None for value in quantities):
            raise ValueError("mixed counted and uncounted demands require clarification before merge")
        remaining = None if all(value is None for value in quantities) else sum(source["quantity"] - source["completed_quantity"] for source in sources)
        quantity = self._quantity(body.get("quantity"))
        if remaining is None and quantity is not None or remaining is not None and (quantity is None or quantity > remaining):
            raise ValueError("merged quantity requires an explicit reviewed target within the source remaining quantity")
        quota = {}
        for source in sources:
            for day, count in source["quota"].items():
                quota[day] = max(quota.get(day, 0), count)
        identifier = stable_id("merge", [(source["id"], source["_version"]) for source in sources])
        merged = {**entity, "filters": filters, "quantity": quantity, "completed_quantity": 0,
                  "condition_version": max(source["condition_version"] for source in sources) + 1, "state": "active", "human_paused": False,
                  "quota": quota, "unanswered": max(source["unanswered"] for source in sources), "current_matches": {}, "notified_tokens": [],
                  "pending_since": None, "pending_notification": "", "result_id": "", "merged_from": identifiers, "corrected_by": operator,
                  "source_batch_ids": list(dict.fromkeys(batch_id for source in sources for batch_id in
                      [*source.get("source_batch_ids", []), source.get("batch_id"), source.get("last_batch_id")] if batch_id)),
                  "merge_source_versions": {source["id"]: source["_version"] for source in sources},
                  "merge_source_remaining": {source["id"]: None if source["quantity"] is None else source["quantity"] - source["completed_quantity"] for source in sources},
                  **self._manual_demand_protection(*sources)}
        for field in ("collected_update", "split_children", "merged_into"):
            merged.pop(field, None)
        self.store.put("demand", identifier, merged)
        for source in sources:
            self.store.put("demand", source["id"], {**source, "state": "merged", "merged_into": identifier,
                "condition_version": source["condition_version"] + 1}, expected_version=source["_version"])
        self.store.queue("refresh:" + identifier, "refresh", identifier, {"demand_id": identifier}, group_id=merged["group_id"], merchant_id=merged["merchant_id"])
        return self.store.get("demand", identifier)

    def _has_unresolved_message(self, demand_id: str) -> bool:
        return any(any(entry["demand_id"] == demand_id for entry in action["payload"].get("entries", []))
                   for action in self.store.actions(("executing", "submitted", "unknown")) if action["kind"] == "message"
                   and not self._technical_message(action, action["outcome"]))

    def source_batch_details(self, batch_ids) -> list[dict]:
        sources = []
        for batch_id in sorted(batch_ids):
            batch = self.store.get("batch", batch_id)
            if batch is None:
                continue
            recognition = batch.get("original_recognition") or batch.get("recognition") or {}
            intake = recognition.get("purchase_intake") or batch.get("purchase_intake")
            seller = batch.get("seller_intake") or recognition.get("seller_intake")
            sources.append({"batch_id": batch["id"], "events": batch["events"],
                            "original_recognition": recognition,
                            "effective_recognition": batch.get("recognition", {}),
                            **({"identity_mapping": batch["identity_mapping"]} if batch.get("identity_mapping") else {}),
                            **({"purchase_intake": intake} if intake else {}),
                            **({"seller_intake": seller} if seller else {})})
        return sources

    def detail(self, kind: str, identifier: str) -> dict | None:
        """Return one reviewable object with its source-linked evidence."""
        entity = self.store.action(identifier) if kind == "action" else self.store.get(kind, identifier)
        if entity is None:
            return None
        source = entity
        if kind == "issue":
            source = self.store.action(entity["subject_id"]) if entity["kind"] == "action" else self.store.get(entity["kind"], entity["subject_id"])
            source = source or entity
        batch_ids = set(source.get("source_batch_ids", []))
        if kind == "batch" or kind == "issue" and entity["kind"] == "batch":
            batch_ids.add(source["id"])
        for candidate in (source.get("batch_id"), source.get("last_batch_id"), source.get("payload", {}).get("batch_id")):
            if candidate:
                batch_ids.add(candidate)
        match_check = self.store.get("match_check", identifier) if kind == "demand" else None
        if match_check and match_check["condition_version"] != entity.get("condition_version"):
            match_check = None
        return {**entity, **({"match_check": match_check} if match_check else {}),
                "evidence": [item for item in self.store.evidence() if item["subject"] == identifier],
                "source_batches": self.source_batch_details(batch_ids)}

    def state(self) -> dict:
        """Report observed workflow state without fabricating business outcomes."""
        evidence = self.store.evidence()
        daily = {}
        for entry in evidence:
            day = datetime.fromtimestamp(entry["created_at"], BEIJING).date().isoformat()
            item = daily.setdefault((entry["group_id"], day), {"group_id": entry["group_id"], "date": day, "counts": {}, "sources": {}})
            item["counts"][entry["name"]] = item["counts"].get(entry["name"], 0) + 1
            item["sources"].setdefault(entry["source"], []).append(entry["event_key"])
        return {"scope": self.store.scope, "demands": self.store.list("demand"), "publications": self.store.list("publication"),
                "group_product_posts": self.group_product_posts.list(),
                "batches": self.store.list("batch"), "issues": self.store.list("issue"), "actions": self.store.actions(),
                "posting_compliance": self.posting.state(),
                "daily_metrics": list(daily.values()), "external_metrics": {"platform_orders": None, "registrations": None,
                "daily_active_users": None, "shares": None}, "deferred_modules": ["admission_rules", "approved_daily_content",
                "quality_and_fulfillment_rules", "incentive_and_finance_rules"]}

    @staticmethod
    def _work_key(batch: dict) -> str:
        revision = batch.get("recognition_revision", 0)
        return "process:" + batch["id"] + (":" + str(revision) if revision else "")

    @staticmethod
    def _later(key: str, at: float, about: str) -> dict:
        return {"key": key[:100], "at": datetime.fromtimestamp(at, timezone.utc).isoformat(), "about": about}
