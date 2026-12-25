"""Trade orchestration over trusted platform contracts and a durable outbox."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any

from . import purchase_turns
from .alliance_onsale import catalog_routes
from .alliance_recall import _mentioned_assistant, has_mention, purchase_request_text
from .contracts import (IntegrationUnavailable, MissingTradeBackend, exact_match, normalize_filters, query_goods_options,
                        validate_filters, validate_snapshot)
from .group_product_csv import GroupTestInventory
from .inbound import is_wecom_recovery, select_source_references, source_message_evidence
from .group_product_posts import GroupProductPosts
from .group_message_supplies import GroupMessageSupplies, SOURCE as MESSAGE_SUPPLY_SOURCE
from .posting_compliance import (GroupPostingCompliance, INTAKE_REPLY_REVIEW, ISSUE_REASON, REMINDER_KIND,
                                 posting_verdict, valid_id, wecom_event_id)
from .purchase_agent import queue_agent_result
from .posting_publication import PostingPublication
from .posting_roster import PostingRoster
from .recognition import CatalogPurchaseTradeRecognizer, complete_purchase_message
from .sale_announcements import SaleAnnouncements, has_sale_link
from .sale_configuration import SaleConfiguration
from .store import TradeConflict, TradeStore, encode
from .seller import SELLER_REASONS
from .wecom_group_arrival_push import WeComGroupArrivalPush
from .wecom_group_arrivals import WeComGroupArrivals
from .wecom_group_outbound import WeComGroupOutbound
from .wecom_group_replies import WeComGroupReplies
from .wecom_group_rules import WeComGroupRules, _coordinates, route_key
from .wecom_group_whitelist import WeComGroupWhitelist, wecom_group_route_file_reader
from .wecom_new_seller import WeComNewSeller
from .wecom_reply_configuration import WeComReplyConfiguration
from .wecom_test_purchase_quote import WeComTestPurchaseQuotes


BEIJING = timezone(timedelta(hours=8))
TERMINAL = frozenset({"completed", "cancelled", "split", "merged"})
SIMPLE_BUY_CONDITION = re.compile(
    r"求购[ \t]*(?:iPhone[ \t]*)?(?:15|16)[ \t]*Pro[ \t]*(?P<condition>靓机)"
    r"(?:[ \t]*[，,][ \t]*最高[ \t]*[0-9]+(?:\.[0-9]+)?[ \t]*元)?"
    r"(?:[ \t]*[，,][ \t]*要[ \t]*[1-9][0-9]*[ \t]*台)?[ \t]*[。.]?",
    re.IGNORECASE,
)
NATIVE_MAX_INTAKE_DELAY = 30
ALLIANCE_MENTION_SECONDS = 5
ALLIANCE_COMPLETE_PURCHASE_SECONDS = 1


def stable_id(*parts: Any) -> str:
    """Generate a bounded identity without exposing sender identifiers."""
    return hashlib.sha256(encode(parts).encode("utf-8")).hexdigest()[:40]


class TradeService:
    """Recognize batches once, preserve decisions and verify side effects."""

    def __init__(self, store: TradeStore, backend, messenger, recognizer, settings, clock=time.time, *,
                 posting_classifier=None, group_product_reader=None, group_rule_routes=(), group_rule_catalog=None,
                 group_rule_reply=None, group_rule_outbound=None, new_seller_reader=None, posting_roster_reader=None,
                 posting_product_reader=None, posting_outbound=None, group_route_reader=None, native_groups=False,
                 sale_reader=None, native_binding=None):
        if store.scope != settings.scope:
            raise ValueError("store and deployment scopes must match")
        self.store = store
        self.backend = backend
        self.messenger = messenger
        self.recognizer = recognizer
        self.settings = settings
        self.clock = clock
        self.workbench_control = None
        self.native_started_at = self.clock() if native_groups else None
        self.native_handoff = {}
        if group_route_reader is None and settings.wecom_group_routes_file:
            group_route_reader = wecom_group_route_file_reader(settings.wecom_group_routes_file)
        self.group_whitelist = WeComGroupWhitelist(store, clock, mode=settings.wecom_group_mode, reader=group_route_reader,
                                                   native=native_groups, native_binding=native_binding)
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
                                                                 self.wecom_source_current if self.group_whitelist.managed else None,
                                                                 self._catalog_transaction))
        self.group_product_posts = GroupProductPosts(self, group_product_reader,
                                                     test_route=test_inventory.route if test_inventory else None)
        self.group_rules = WeComGroupRules(self, group_rule_routes, group_rule_catalog, group_rule_reply,
                                          test_inventory=test_inventory)
        self.reply_configuration = WeComReplyConfiguration(self)
        self.group_replies = WeComGroupReplies(self, group_rule_outbound)
        self.test_purchase_quotes = WeComTestPurchaseQuotes(self)
        self.group_arrival_push = WeComGroupArrivalPush(self)
        self.new_seller = WeComNewSeller(self, new_seller_reader)
        self.sale_configuration = SaleConfiguration(self)
        self.sale_announcements = SaleAnnouncements(self, sale_reader)
        self.message_supplies = GroupMessageSupplies(self)
        self.alliance_recall = None

    @staticmethod
    def _group_related(row):
        conversation = row.get("conversation_id")
        return bool(row.get("group_id") or isinstance(conversation, str) and conversation.startswith("R:"))

    @contextmanager
    def _catalog_transaction(self, *, native_event=None, fresh=False):
        catalog_context = getattr(self.group_whitelist, "catalog_context", None)
        if catalog_context is None:
            with self.store.transaction():
                yield
            return
        with catalog_context(fresh=True) if fresh else catalog_context():
            membership = nullcontext()
            if (native_event and self.group_whitelist.native and native_event.get("group_id")
                    and native_event.get("sender_id") and not is_wecom_recovery(native_event)):
                membership = self.posting.roster.membership_context(_coordinates(native_event), native_event.get("occurred_at"))
            with membership, self.store.transaction():
                yield

    def _input_epoch(self, event):
        if event.get("type") == "wechat.message" and event.get("conversation_id") != event.get("group_id"):
            return None
        occurred = event.get("occurred_at")
        if type(occurred) not in (int, float) or not 0 < occurred <= self.clock() + 5:
            return None
        epoch = self.group_whitelist.epoch(_coordinates(event), intake=True)
        if self.group_whitelist.native and (not epoch or occurred <= self.native_started_at
                or event.get("wecom_onboarding_epoch") != epoch["id"] or is_wecom_recovery(event)):
            return None
        return epoch["id"] if epoch and occurred > epoch["started_at"] else None

    def wecom_onboarding_probe(self, probe):
        if not self.group_whitelist.native:
            raise IntegrationUnavailable("native group onboarding is not configured")
        route = _coordinates(probe)
        sender, occurred = probe.get("sender_id"), probe.get("occurred_at")
        if (set(probe) != set(route) | {"type", "sender_id", "occurred_at"} or not valid_id(sender)
                or not all(valid_id(value) for value in route.values()) or route["scope"] != self.store.scope
                or not route["group_id"].startswith("R:") or type(occurred) is not int
                or not 0 < occurred <= self.clock() + 5):
            raise ValueError("invalid native onboarding verification")
        eligible = occurred > self.native_started_at and self.clock() - occurred <= NATIVE_MAX_INTAKE_DELAY
        with self._catalog_transaction(native_event=probe if eligible else None, fresh=True):
            if self.group_whitelist._catalog() is None:
                return {**probe, "status": "directory_unavailable", "epoch": None}
            epoch = self.group_whitelist.epoch(route, intake=True)
            if not epoch:
                return {**probe, "status": "not_active", "epoch": None}
            if (occurred <= max(self.native_started_at, epoch["started_at"])
                    or self.clock() - occurred > NATIVE_MAX_INTAKE_DELAY):
                return {**probe, "status": "outside_activation", "epoch": None}
            role = self.posting.roster.effective_role(route, sender, occurred)
            if role == "review":
                self.native_handoff.pop(route["group_id"], None)
            return {**probe, "status": role, "epoch": epoch["id"]}

    def wecom_trade_groups(self):
        if self.alliance_recall is not None and self.alliance_recall.pool is not None:
            return self.alliance_recall.pool.trade_groups()
        return None

    def wecom_group_status(self, snapshot, *, trade_groups=None):
        if not snapshot.get("available"):
            return snapshot
        if trade_groups is None:
            trade_groups = self.wecom_trade_groups()
        if trade_groups is not None:
            snapshot["catalogs"] = sorted(
                ({"id": group["group_id"], "name": group["group_name"]} for group in trade_groups.values()),
                key=lambda group: (group["name"], group["id"]))
            mapped = {entry["route"]["group_id"]: (entry["trade_group"] or {}).get("group_id")
                      for entry in catalog_routes(snapshot, trade_groups)}
            for row in snapshot["routes"]:
                row.setdefault("catalog_group_id", "")
                if row["active"]:
                    row["trade_group_id"] = mapped.get(row["route"]["group_id"])
        if not snapshot.get("native"):
            return snapshot
        route_capability = getattr(type(self.backend), "business_identity_capability", None)
        default_capability = "pending" if isinstance(self.backend, MissingTradeBackend) else "requires_member_approval"
        for row in snapshot["routes"]:
            if not row["active"]:
                continue
            epoch = self.group_whitelist.epoch(row["route"], intake=True)
            evidence = self.native_handoff.get(row["route"]["group_id"]) if epoch else None
            row["active"] = bool(evidence and evidence[0] == epoch["id"] and 0 <= self.clock() - evidence[1] <= 120
                and self.posting.roster.effective_role(row["route"], evidence[2], evidence[3]) == "non_employee")
            row["status"] = "intake_disabled" if not row["intake"] else "active" if row["active"] else "handoff_unverified"
            row["business_identity"] = route_capability(self.backend, row["route"]) if callable(route_capability) else default_capability
        return snapshot

    def wecom_source_current(self, event, *, sending=False, expected_epoch=None):
        if sending and is_wecom_recovery(event):
            return False
        if not self.group_whitelist.managed:
            return True
        if sending and self.group_whitelist.mode != "production":
            return False
        with self._catalog_transaction(native_event=event if sending else None, fresh=sending):
            epoch = self._input_epoch(event)
            if epoch is None or expected_epoch is not None and epoch != expected_epoch:
                return False
            source = self.store.event_record(event["event_id"])
            return bool(source and source["payload"] == event and source["result"].get("wecom_epoch") == epoch
                        and (not self.group_whitelist.native or not source["result"].get("ignored"))
                        and (not sending or not self.group_whitelist.native or self._wecom_approved(event)))

    def _wecom_approved(self, event):
        try:
            self._resolve(event["sender_id"], event["group_id"], event=event)
            return True
        except IntegrationUnavailable:
            return False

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
        if not self.group_whitelist.managed or not (self._group_related(first) or self._group_related(second)):
            return True
        return bool(first.get("wecom_epoch") and first["wecom_epoch"] == second.get("wecom_epoch"))

    def _recovered_action_source(self, action, batch):
        return self._wecom_recovery_batch(batch) or any(
            self._wecom_recovery_batch(self._source_batch(self.store.get("demand", entry["demand_id"])))
            for entry in action["payload"].get("entries", ()))

    def group_demand_reply_current(self, route, event_id):
        if not self.group_whitelist.managed:
            return True
        source = self.store.event_record(event_id) if event_id else None
        event = source["payload"] if source else {}
        return bool(event.get("direction") == "in" and _coordinates(event) == route
                    and _mentioned_assistant(route, event.get("content"))
                    and self.group_whitelist.demand_reply_current(route, event.get("occurred_at"))
                    and self.wecom_source_current(event, sending=True))

    def group_action_current(self, action, *, sending=True):
        payload = action["payload"]
        batch = self.store.get("batch", payload.get("batch_id", ""))
        if sending and self._recovered_action_source(action, batch):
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
        if sending and action["kind"] in {"message", "backend"}:
            if action["kind"] == "message" and payload.get("entries") and not payload.get("followup"):
                if not self.group_demand_reply_current(route, self._assistant_source(batch)):
                    return False
            elif not self.group_whitelist.permit(route, sending=True):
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
        with self._catalog_transaction(native_event=event, fresh=True):
            prior = self.store.event_record(event["event_id"])
            if prior:
                previously_saved = {field: value for field, value in prior["payload"].items() if field != "delivery_mode"}
                expected = ({"ignored_digest": stable_id(original)} if prior["result"].get("ignored") == "wecom_group_not_active"
                            and "ignored_digest" in previously_saved else original)
                if encode(previously_saved) != encode(expected):
                    raise TradeConflict("event identity was reused with different content")
                return {**prior["result"], "duplicate": True}
            group_work = self.group_whitelist.managed and event["type"] != "catalog.changed" and self._group_related(event)
            if group_work and self.group_whitelist.native and self.group_whitelist._catalog() is None:
                raise IntegrationUnavailable("native group directory temporarily unavailable")
            epoch = self._input_epoch(event) if group_work else None
            if epoch and self.group_whitelist.native and self.clock() - event["occurred_at"] > NATIVE_MAX_INTAKE_DELAY:
                epoch = None
            if group_work and epoch is None:
                result = {"accepted": True, "ignored": "wecom_group_not_active", "event_id": event["event_id"]}
                self.store.finish_event(event["event_id"], {"ignored_digest": stable_id(original)}, result)
                return result
            group_grant = {"wecom_epoch": epoch} if epoch else {}
            if epoch and self.group_whitelist.native:
                role = self.posting.roster.effective_role(_coordinates(event), event.get("sender_id"), event["occurred_at"])
                if role != "non_employee":
                    if role == "review":
                        self.native_handoff.pop(event["group_id"], None)
                    result = {"accepted": True, "ignored": "wecom_identity_" + role,
                              "event_id": event["event_id"], **group_grant}
                    self.store.finish_event(event["event_id"], event, result)
                    self.store.audit("event:" + event["event_id"], "wecom_identity_" + role, event["group_id"],
                                     event["event_id"], "current_native_roster")
                    if role == "review":
                        self._issue("event", event["event_id"], "wecom_native_membership_pending",
                                    "Native membership or the legacy member role could not be verified.", event)
                    return result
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
            alliance_input = self.alliance_recall is not None and epoch and not recovered and event["type"] == "wechat.message"
            mentioned = alliance_input and _mentioned_assistant(_coordinates(event), event["content"])
            activation = None
            if event["type"] == "wechat.message" and event.get("group_id") and not recovered:
                activation = self.sale_configuration.effective(_coordinates(event)).get("activation_id")
            candidates = self.store.waiting_batches(subject) if alliance_input else self.store.list("batch")
            pending = [item for item in candidates if item["subject"] == subject
                       and item["state"] == "waiting" and item["type"] == event["type"]
                       and self._wecom_recovery_batch(item) == recovered
                       and item.get("wecom_epoch") == epoch
                       and all(item["events"][0].get(field, "") == event.get(field, "")
                               for field in ("group_id", "account_id", "binding_id"))
                       and not item.get("closed_by_outbound") and not item.get("closed_by_mention")
                       and not item.get("group_rule_isolated")
                       and item["quiet_at"] >= self.clock()]
            batch = pending[-1] if pending and event["type"] == "wechat.message" else None
            if alliance_input and batch:
                tracked = batch.get("sale_activations", {})
                prior_sale = mentioned and any(item["event_id"] in tracked and has_sale_link(item) for item in batch["events"])
                end_request = batch.get("assistant_mentioned") and (
                    has_mention(event["content"]) or activation and has_sale_link(event))
                if prior_sale or end_request:
                    self.store.put("batch", batch["id"], {**batch, "closed_by_mention": event["event_id"]})
                    batch = None
            if isolated:
                batch = None
            if batch is None:
                identifier = stable_id(self.store.scope, event["event_id"])
                batch = {"id": identifier, "subject": subject, "type": event["type"], "state": "waiting",
                         "events": [], "conversation_id": event.get("conversation_id", ""),
                         "group_id": event.get("group_id", ""), "sender_id": event.get("sender_id", ""), **group_grant}
                if isolated:
                    batch["group_rule_isolated"] = True
            batch["events"].append(event)
            if activation:
                batch.setdefault("sale_activations", {})[event["event_id"]] = activation
            if gate := self.new_seller.intake_gate(event):
                batch.setdefault("new_seller_intake", {})[event["event_id"]] = gate
            received_at = float(self.clock())
            quiet_seconds = self.settings.batch_seconds if event["type"] == "wechat.message" else 0
            if alliance_input:
                batch["last_ingested_at"] = received_at
                if mentioned:
                    batch["assistant_mentioned"] = True
                    if isinstance(self.recognizer, CatalogPurchaseTradeRecognizer):
                        batch["purchase_stream"] = stable_id(_coordinates(event), epoch, event["sender_id"])
                if batch.get("assistant_mentioned"):
                    fast = mentioned and len(batch["events"]) == 1 and complete_purchase_message(event["content"])
                    quiet_seconds = min(quiet_seconds, ALLIANCE_COMPLETE_PURCHASE_SECONDS if fast else ALLIANCE_MENTION_SECONDS)
            batch["quiet_at"] = received_at + quiet_seconds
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
            if gate:
                self.new_seller.freeze_gate(event, gate)
                batch["new_seller_intake"][event["event_id"]] = gate
                self.store.put("batch", batch["id"], batch, expected_version=batch["_version"])
            if epoch and self.group_whitelist.native:
                self.native_handoff[event["group_id"]] = (epoch, self.clock(), event["sender_id"], event["occurred_at"])
            self.store.audit("event:" + event["event_id"], "message_received" if event["type"] == "wechat.message" else event["type"],
                             batch["group_id"], batch["id"], "channel", {"event_id": event["event_id"]})
            self.posting.stage(event, batch["id"])
            self.group_rules.observe(event)
            return result

    def run(self, context: dict) -> dict:
        """Consume ready batches and due work using the Autoloop Result schema."""
        requested = set()
        maintenance = context.get("_rule") == "trade-maintenance"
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
        self._reconcile_outbounds()
        completed = 0
        later = []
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
        self._maintain_publications()
        self._refresh_due()
        self._followups()
        self._coalesce_seller_links()
        self._dispatch()
        if self.posting.run(maintenance=maintenance):
            later.append(self._later("posting-compliance", self.clock() + 1, "继续核查授权贸易群发言"))
        group_rule_due = self.group_rules.run()
        self.group_replies.run()
        self.test_purchase_quotes.run()
        arrival_due = self.group_arrival_push.run()
        self.new_seller.run()
        self.sale_announcements.run()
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
            payload = action["payload"]
            current = bool(demand and (payload.get("condition_version") is None
                                       or demand["condition_version"] == payload["condition_version"])
                           and (not payload.get("initial") or demand.get("last_batch_id") == payload.get("batch_id")))
            if current:
                self._refresh(demand, initial=payload.get("initial") is True,
                              request_key=payload.get("request_key", ""), conversation=payload.get("conversation", ""),
                              reply_group_id=payload.get("reply_group_id"))
            self.store.settle(action["action_key"], "confirmed", {"refreshed": current}, token=claimed["lease_token"])

    def _resolve(self, sender: str, group: str, *, event=None) -> dict:
        if self.group_whitelist.native and (group or self._group_related(event or {})):
            if (not event or event.get("sender_id") != sender or event.get("group_id") != group
                    or self.posting.roster.effective_role(_coordinates(event), sender, event["occurred_at"]) != "non_employee"):
                raise IntegrationUnavailable("current native merchant identity is pending review")
        member = self.backend.resolve_member(sender, group)
        if (not isinstance(member, dict) or not isinstance(member.get("merchant_id"), str)
                or not member["merchant_id"].strip() or member.get("approved") is not True):
            raise IntegrationUnavailable("approved merchant identity mapping is unavailable")
        return member

    def _same_batch_version(self, batch):
        current = self.store.get("batch", batch["id"])
        return bool(current and current["_version"] == batch["_version"] and not current.get("human_paused")
                    and current["state"] in {"waiting", "processing"})

    def _cancel_group_batch(self, batch):
        with self.store.transaction():
            if not self._same_batch_version(batch):
                return
            self.store.put("batch", batch["id"], {**batch, "state": "cancelled", "reason": "wecom_group_not_active"})
            self.store.settle(self._work_key(batch), "cancelled", {"reason": "wecom_group_not_active"})

    def _hold_native_identity(self, batch):
        with self.store.transaction():
            if not self._same_batch_version(batch):
                return
            self.store.put("batch", batch["id"], {**batch, "state": "blocked", "reason": "wecom_business_identity_pending"})
            self._issue("batch", batch["id"], "wecom_business_identity_pending",
                        "Current group membership and independent merchant approval are required.", batch)

    def _batch_native_identity_current(self, batch, merchant):
        if not self.group_whitelist.native or not self._group_related(batch):
            return True
        try:
            return all(self._resolve(event["sender_id"], event["group_id"], event=event)["merchant_id"] == merchant
                       for event in batch["events"])
        except IntegrationUnavailable:
            return False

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
            member = self._resolve(batch["sender_id"], batch["group_id"])
            if member.get("membership_verified") is not True or member.get("membership_state") not in {"joined", "left"}:
                raise IntegrationUnavailable("verified actual membership state is unavailable")
            payload = {"operation": "sync_membership", "merchant_id": member["merchant_id"], "group_id": batch["group_id"],
                       "membership_state": member["membership_state"], "remove_group_display_only": True,
                       "source": "verified_membership", "batch_id": batch["id"]}
            self.store.queue("membership:" + batch["id"], "backend", batch["id"], payload,
                             group_id=batch["group_id"], merchant_id=member["merchant_id"])
            self.store.put("batch", batch["id"], {**batch, "state": "processed"})
            return
        patrol_verdicts = {event["event_id"]: posting_verdict(self.posting.check_for_intake(event) or {})
                           for event in batch["events"]} if self.settings.posting_compliance_enabled else {}
        patrol_violations = {event_id for event_id, verdict in patrol_verdicts.items() if verdict[0] == "violation"}
        if patrol_violations and all(event["event_id"] in patrol_violations for event in batch["events"]):
            with self._catalog_transaction():
                if self._same_batch_version(batch):
                    self.store.put("batch", batch["id"], {**batch, "state": "processed"})
            return
        try:
            member = self._resolve(batch["sender_id"], batch["group_id"], event=batch["events"][0])
        except IntegrationUnavailable:
            if not self.group_whitelist.native or not self._group_related(batch):
                raise
            self._hold_native_identity(batch)
            return
        merchant = member["merchant_id"]
        if not self._batch_native_identity_current(batch, merchant):
            self._hold_native_identity(batch)
            return
        claims = self.group_product_posts.evidence.observe_claims(batch, member)
        with self._catalog_transaction():
            if not self._same_batch_version(batch):
                return
            batch = self.store.put("batch", batch["id"], {**batch, "state": "processing", "merchant_id": merchant,
                                                          "member_role": member.get("member_role")})
            if claims and all(event["event_id"] in claims or event["event_id"] in patrol_violations for event in batch["events"]):
                self.store.put("batch", batch["id"], {**batch, "state": "processed"})
                return
        if "recognition" not in batch:
            context = {"merchant_id": merchant, "group_id": batch["group_id"], "conversation_id": batch["conversation_id"], "sender_id": batch["sender_id"],
                       "publication_links_required": self.settings.publication_links_required or self.group_product_posts.handles(batch)}
            if self.alliance_recall is None or not isinstance(self.recognizer, CatalogPurchaseTradeRecognizer):
                context.update(demands=[item for item in self.store.list("demand") if item["merchant_id"] == merchant],
                               publications=[item for item in self.store.list("publication") if item["merchant_id"] == merchant],
                               clarifications=[item for item in self.store.list("clarification") if item["merchant_id"] == merchant and item["state"] == "waiting"])
            else:
                context["account_id"] = batch["events"][0].get("account_id")
            messages = [{"message_id": item["event_id"], **item["content"]} for item in batch["events"]
                        if item["event_id"] not in claims and item["event_id"] not in patrol_violations]
            if (getattr(self, "purchase_agent", None) and self.alliance_recall and batch.get("assistant_mentioned")
                    and self._run_purchase_agent(batch, messages)):
                return
            if self.alliance_recall is not None:
                batch["recognition_started_at"] = self.clock()
                if batch.get("purchase_stream") and (self._assistant_source(batch) in {item["message_id"] for item in messages}):
                    with self._catalog_transaction():
                        guard, previous = self._purchase_context(batch)
                        if guard:
                            batch["purchase_guard"] = guard
                            context["purchase_dialog"] = previous
            recognition = self.recognizer.recognize(messages, context)
            if self.alliance_recall is not None:
                batch["recognition_finished_at"] = self.clock()
            if not isinstance(recognition, dict) or not isinstance(recognition.get("intents"), list):
                raise ValueError("recognition must contain intents")
            with self._catalog_transaction(native_event=batch["events"][0]):
                if not self._same_batch_version(batch):
                    return
                if not self.group_work_current(batch):
                    self._cancel_group_batch(batch)
                    return
                if not self._batch_native_identity_current(batch, merchant):
                    self._hold_native_identity(batch)
                    return
                batch = self.store.put("batch", batch["id"], {**batch, "recognition": recognition})
        intake = batch["recognition"].get("purchase_intake") or {}
        if intake.get("status") == "needs_review":
            fallback_mode, fallback_model = self._purchase_fallback(intake, alliance=self.alliance_recall is not None)
            source = self._assistant_source(batch) if fallback_mode else None
            with self._catalog_transaction(native_event=batch["events"][0]):
                if not self._same_batch_version(batch):
                    return
                if source and (not batch.get("purchase_guard") or self._turn_current(batch)):
                    self._fallback_demand(batch, source, mode=fallback_mode, model_name=fallback_model)
                self._issue("batch", batch["id"], "purchase_conditions_need_review", "求购条件未能完整用于查货，请核对原文和识别依据", batch)
                self.store.put("batch", batch["id"], {**batch, "state": "blocked"})
            return
        actionable_intents = {"buy", "sell", "revise", "update", "cancel", "complete", "partial", "sold",
                              "clarify", "customer_service"}
        if ((not intake.get("status") or intake.get("status") == "no_draft")
                and not any(isinstance(item, dict) and item.get("intent") in actionable_intents
                            for item in batch["recognition"].get("intents", []))
                and (source := self._assistant_source(batch))):
            with self._catalog_transaction():
                if not self._same_batch_version(batch):
                    return
                if not batch.get("purchase_guard") or self._turn_current(batch):
                    self._fallback_demand(batch, source, mode="guide")
        direct_seller = self.message_supplies.handles(batch)
        defer_arrivals = direct_seller and self.group_arrival_push.local is not None
        admitted = (self.group_product_posts.collect(batch, member, defer_arrivals=True) if defer_arrivals
                    else self.group_product_posts.collect(batch, member))
        seller = batch["recognition"].get("seller_intake") or {}
        if seller and seller.get("status") != "not_seller":
            reasons = list(seller.get("reasons", []))
            if (direct_seller and not self.message_supplies.accepts(batch, member)
                    or not direct_seller and not self.group_product_posts.seller_sources_verified(batch)):
                reasons.append("source_unverified")
            if reasons or seller.get("status") in {"needs_review", "unavailable"}:
                reasons = list(dict.fromkeys(reasons or ["recognition_ambiguous"]))
                with self._catalog_transaction():
                    if not self._same_batch_version(batch):
                        return
                    seller = {**seller, "status": "needs_review", "reasons": reasons}
                    batch = self.store.put("batch", batch["id"], {**batch,
                        "recognition": {**batch["recognition"], "seller_intake": seller}, "state": "blocked"})
                    self._issue("batch", batch["id"], "seller_conditions_need_review",
                                " ".join(SELLER_REASONS.get(reason, "请核对卖货原文。") for reason in reasons), batch)
                return
        reply_intents = ("clarify", "customer_service")
        if any(isinstance(intent, dict) and intent.get("intent") in reply_intents
               for intent in batch["recognition"]["intents"]):
            for event in batch["events"]:
                event_id = event["event_id"]
                if not any(patrol_verdicts.get(event_id, ())):
                    patrol_verdicts[event_id] = posting_verdict(self.posting.check_for_intake(event) or {})
        patrol_violation = any(verdict[0] == "violation" for verdict in patrol_verdicts.values())
        patrol_reply_review = any(verdict in INTAKE_REPLY_REVIEW for verdict in patrol_verdicts.values())
        for index, intent in enumerate(batch["recognition"]["intents"]):
            key = f"intent:{batch['id']}:{batch.get('recognition_revision', 0)}:{index}"
            refresh = None
            with self._catalog_transaction(native_event=batch["events"][0]):
                if not self._same_batch_version(batch):
                    return
                if not self.group_work_current(batch):
                    self._cancel_group_batch(batch)
                    return
                if not self._batch_native_identity_current(batch, merchant):
                    self._hold_native_identity(batch)
                    return
                if self.store.event(key):
                    continue
                if isinstance(intent, dict) and intent.get("intent") in reply_intents:
                    if patrol_reply_review:
                        reason = "clarify" if intent["intent"] == "clarify" else "customer_service_review"
                        self._issue("batch", batch["id"], reason, "巡检已记录本批交流，普通回复须人工确认", batch)
                        self.store.finish_event(key, intent, {"review_required": True})
                        continue
                    if patrol_violation:
                        self.store.finish_event(key, intent, {"posting_review": True})
                        continue
                try:
                    refresh = self._intent(intent, batch, key)
                except (ValueError, TypeError, KeyError, IntegrationUnavailable) as exc:
                    self._issue("batch", batch["id"], "intent_" + str(index), str(exc), batch)
                    self.store.finish_event(key, intent, {"review_required": True})
                else:
                    self.store.finish_event(key, intent, {"processed": True})
            if refresh:
                self._refresh(**refresh)
        if defer_arrivals:
            with self._catalog_transaction():
                current = self.store.get("batch", batch["id"])
                revision = batch.get("recognition_revision", 0)
                if (current["state"] != "processing" or current.get("recognition_revision", 0) != revision
                        or current.get("human_paused") or current.get("wecom_epoch") != batch.get("wecom_epoch")):
                    return
                if not self.group_work_current(current):
                    self._cancel_group_batch(current)
                    return
                sells = [(index, intent) for index, intent in enumerate(batch["recognition"]["intents"])
                         if isinstance(intent, dict) and intent.get("intent") == "sell"]
                self.store.put("batch", current["id"], {**current, "state": "processed"})
                if admitted and sells and all(
                        (receipt := self.store.event_record(f"intent:{batch['id']}:{revision}:{index}"))
                        and receipt["payload"] == intent and receipt["result"] == {"processed": True}
                        for index, intent in sells):
                    WeComGroupArrivals(self).observe_batch(admitted)
        else:
            with self._catalog_transaction():
                if not self._same_batch_version(batch):
                    return
                self.store.put("batch", batch["id"], {**batch, "state": "processed"})
        if batch.get("prior_recognition"):
            for issue in self.store.list("issue"):
                if (issue.get("kind") == "batch" and issue.get("subject_id") == batch["id"] and issue.get("state") == "open"
                        and issue.get("reason") == "purchase_conditions_need_review"):
                    self.store.put("issue", issue["id"], {**issue, "state": "resolved", "decision": "recognition_rechecked"})

    def _intent(self, intent: dict, batch: dict, key: str) -> dict | None:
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
        if name == "sell" and self.message_supplies.handles(batch):
            self.message_supplies.publish(intent, batch, key)
            return
        if name == "sell" and self.group_product_posts.handles(batch):
            return
        filters = self._filters(intent.get("filters", {}))
        if batch.get("purchase_guard") and name in {"buy", "cancel"}:
            if not self._turn_current(batch):
                return
            guard = batch["purchase_guard"]
            decision = batch["recognition"]["purchase_intake"].get("turn", {})
            if intent.get("demand_id"):
                raise ValueError("only the workbench may bind a purchase turn")
            intent = {**intent, "source_message_ids": [guard["source"]]}
            if decision.get("action", "new") != "new":
                if not guard.get("demand_id"):
                    raise ValueError("missing current purchase")
                intent["demand_id"] = guard["demand_id"]
            elif name == "cancel":
                raise ValueError("missing cancellation target")
        if name == "buy":
            self._validate_buy_source_condition(filters, batch)
            return self._buy(intent, filters, batch, key)
        elif name in {"revise", "update", "cancel", "complete", "partial"}:
            return self._change_demand(intent, filters, batch, key)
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
        return validate_filters(filters, text_limit=200)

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

    @staticmethod
    def _intent_source_fields(intent: dict, batch: dict) -> dict:
        """Keep recognition-bound message ids when they exist in this batch."""
        event_ids = {event.get("event_id") for event in batch.get("events", ()) if isinstance(event, dict)}
        identifiers = [item for item in (intent.get("source_message_ids") or ())
                       if isinstance(item, str) and item in event_ids]
        if not identifiers:
            return {}
        return {"source_message_ids": list(dict.fromkeys(identifiers))}

    def _run_purchase_agent(self, batch, messages):
        batch["recognition_started_at"] = self.clock()
        with self._catalog_transaction():
            guard, _previous = self._purchase_context(batch, agent=True)
        if not guard or guard["source"] not in {item["message_id"] for item in messages}:
            return False
        route = _coordinates(batch["events"][0])
        merchant = batch["merchant_id"]
        batch["purchase_guard"] = guard
        if not self._same_batch_version(batch) or not self._turn_current(batch, agent=True):
            return True
        events = [{"message_id": event["event_id"], "content": event["content"], "occurred_at": event["occurred_at"]}
                  for event in batch["events"] if event["event_id"] in {item["message_id"] for item in messages}]
        result = self.purchase_agent.respond(events, {"route": route, "merchant_id": merchant,
            "batch_id": batch["id"], "dialog_id": guard["id"]}, source_event_id=guard["source"])
        if result["action"] == "ignore":
            batch.pop("purchase_guard")
            return False
        with self._catalog_transaction(native_event=batch["events"][0], fresh=True):
            if (not self._same_batch_version(batch) or not self.group_work_current(batch)
                    or not self._turn_current(batch, agent=True)):
                return True
            summary = {key: result[key] for key in ("action", "reply", "selected", "requirements", "reason", "elapsed_ms")}
            summary["similarity"] = result.get("similarity", [])
            batch = self.store.put("batch", batch["id"], {**batch, "recognition_finished_at": self.clock(),
                "recognition": {"intents": [], "purchase_agent": summary}, "state": "processed"})
            demand = queue_agent_result(self.alliance_recall, result, batch, route, guard["source"], merchant)
        if demand and self.settings.send_enabled:
            record = self.alliance_recall.record(demand["id"])
            if record and record.get("text"):
                self.alliance_recall._send_record(record, demand)
        return True

    def _assistant_source(self, batch: dict) -> str | None:
        events = batch.get("events") or []
        if not events or not self.group_whitelist.managed or self._wecom_recovery_batch(batch):
            return None
        route = _coordinates(events[0])
        if route["group_id"] != batch["group_id"] or route not in self.group_whitelist.routes().values():
            return None
        for event in reversed(events):
            if (event.get("direction") == "in" and event.get("sender_id") == batch["sender_id"]
                    and _coordinates(event) == route and _mentioned_assistant(route, event.get("content"))):
                return event["event_id"]
        return None

    def _purchase_context(self, batch, *, agent=False):
        source = self._assistant_source(batch)
        event = next((item for item in batch["events"] if item["event_id"] == source), None)
        if not event or not self.group_work_current(batch):
            return None, {}
        route = _coordinates(event)
        content = event["content"]
        if (not all(route.values()) or not self.group_whitelist.demand_reply_current(route, event["occurred_at"])
                or not self.wecom_source_current(event, expected_epoch=batch["wecom_epoch"])
                or (content.get("wecom_posting") or {}).get("quote_status", "none") != "none"
                or "------" in content.get("text", "") or has_sale_link(event)):
            return None, {}
        identifier = stable_id(self.store.scope, route, batch["wecom_epoch"], batch["sender_id"], batch["merchant_id"],
                               self.group_whitelist.demand_reply_enabled_at(route))
        dialog = self.store.get(purchase_turns.DIALOG, identifier) or {}
        with self.store.transaction() as connection:
            ordinal = connection.execute("SELECT rowid FROM trade_events WHERE scope=? AND event_key=?",
                                         (self.store.scope, source)).fetchone()[0]
        guard = {"id": identifier, "source": source, "order": [event["occurred_at"], ordinal],
                 "reply_key": purchase_turns.reply_key(route, source), "version": dialog.get("_version", 0)}
        demand = self.store.get("demand", dialog["demand_id"]) if dialog.get("demand_id") else None
        if not demand or demand["state"] in TERMINAL:
            return guard, {}
        turn = demand.get("purchase_turn", {})
        if (turn.get("dialog_id") != identifier or turn.get("source") != dialog["source"]
                or demand.get("merchant_id") != batch["merchant_id"] or demand.get("group_id") != batch["group_id"]
                or not self._same_group_work(batch, self._source_batch(demand) or {})
                or not self.group_rules.permits_demand_update(demand, batch)):
            return None, {}
        if guard["order"] <= dialog["order"]:
            return guard, {}
        guard["recognition_started_at"] = batch["recognition_started_at"]
        previous = {} if agent else purchase_turns.resume(self.store, dialog, demand, guard)
        guard.update(demand_id=demand["id"], condition_version=demand["condition_version"],
                     snapshot=demand["_version"] if agent else stable_id(previous), paused=bool(demand.get("human_paused")))
        return guard, {} if guard["paused"] else previous

    def _turn_current(self, batch, *, agent=False):
        guard, _previous = self._purchase_context(batch, agent=agent)
        if guard and guard == batch["purchase_guard"]:
            dialog = self.store.get(purchase_turns.DIALOG, guard["id"]) or {}
            if (not guard.get("paused") and guard["order"] > dialog.get("order", [])
                    and self._batch_native_identity_current(batch, batch["merchant_id"])):
                return True
        self._issue("batch", batch["id"], "stale_purchase_turn", "求购会话或来源已变化，本次仅保留识别证据", batch)
        return False

    def _remember_turn(self, batch, demand, prior=None):
        guard = batch.get("purchase_guard")
        if not guard:
            return
        intake = batch["recognition"]["purchase_intake"]
        decision = intake.get("turn", {})
        previous = {}
        if prior:
            dialog = self.store.get(purchase_turns.DIALOG, guard["id"])
            previous = purchase_turns.resume(self.store, dialog, prior, guard)
        text = "\n".join(purchase_request_text(item["content"]) for item in batch["events"]
                         if item["event_id"] in intake.get("request_message_ids", [guard["source"]]))
        purchase_turns.advance(self.store, guard, demand, previous, decision, text)

    @staticmethod
    def _purchase_fallback(intake: dict, *, alliance=False) -> tuple[str, str]:
        """Map an unresolved purchase intake to a bounded fallback reply mode.

        ``nomatch`` claims no matching goods with the unresolved model name;
        ``clarify`` asks for clearer conditions; an empty mode keeps silence
        (system-side failures such as oversized or unreadable input).
        """
        reason = intake.get("reason")
        if alliance and reason == "recognition_unavailable":
            return "system_unavailable", ""
        if alliance and reason in {"model_unresolved", "invalid_text_batch", "input_too_large"}:
            return "clarify", ""
        intent = intake.get("intent") if isinstance(intake.get("intent"), dict) else {}
        if reason == "model_unresolved":
            filters = intent.get("filters") if isinstance(intent.get("filters"), dict) else {}
            model = str(intent.get("model_name") or filters.get("model") or "").strip()
            if model and len(model) <= 120:
                try:
                    validate_filters({"model": model})
                except (ValueError, TypeError):
                    return "clarify", ""
                return "nomatch", model
            return "clarify", ""
        if reason in {"model_option_unresolved", "version_not_in_model", "recognition_unclear",
                      "unsupported_conditions", "purchase_intent_unresolved"}:
            return "clarify", ""
        return "", ""

    def _fallback_demand(self, batch: dict, source_event_id: str, *, mode: str, model_name: str = "") -> dict:
        """Reserve a demand-shaped fallback reply that the alliance recall can send."""
        key = "fallback:" + batch["id"]
        intake = batch.get("recognition", {}).get("purchase_intake") or {}
        guard = batch.get("purchase_guard")
        decision = intake.get("turn")
        if guard and decision and decision["action"] != "new":
            intent = {"intent": "revise", "demand_id": guard["demand_id"], "source_message_ids": [source_event_id]}
            current = self.store.get("demand", guard["demand_id"])
            self._change_demand(intent, decision.get("known", current["filters"]), batch, key)
            return self.store.get("demand", guard["demand_id"])
        filters = {"model": model_name} if mode == "nomatch" else {}
        if guard and decision:
            filters = decision.get("known", {})
        flag = {"clarify": "clarify_requested", "guide": "guide_reply", "system_unavailable": "system_unavailable"}.get(mode)
        flags = {flag: True} if flag else {}
        demand = self.store.put("demand", stable_id(key), {
            "merchant_id": batch["merchant_id"], "buyer_id": batch["merchant_id"],
            "group_id": batch["group_id"], "conversation_id": batch["conversation_id"],
            "filters": filters, "condition_version": 1, "quantity": 1,
            "completed_quantity": 0, "state": "active", "unanswered": 0,
            "quota": {}, "current_matches": {}, "notified_tokens": [],
            "pending_since": None, "pending_notification": "", "human_paused": False,
            "source": "buyer_request", "source_message_ids": [source_event_id],
            "source_batch_ids": [batch["id"]], "last_batch_id": batch["id"],
            "last_buyer_at": self.clock(), **flags})
        self.store.audit(key, "demand_created", batch["group_id"], demand["id"], "fallback_reply")
        if guard and decision:
            self._remember_turn(batch, demand)
        return demand

    def _buy(self, intent: dict, filters: dict, batch: dict, key: str) -> dict | None:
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
            if (batch.get("purchase_guard") or any(known_filters.get(field) != value for field, value in filters.items())
                    or quantity is not None and quantity != demand.get("quantity")):
                return self._change_demand({**intent, "intent": "revise"}, filters, batch, key,
                                           rule_source=source, rule_owned=owned)
        else:
            if not filters:
                self._issue("batch", batch["id"], "buy_conditions_missing", "需要明确求购条件", batch)
                return
            quantity = self._quantity(intent.get("quantity"))
            alliance = self.alliance_recall is not None and batch.get("wecom_epoch")
            independent = alliance and batch.get("assistant_mentioned")
            matches = []
            for item in self.store.list("demand"):
                paused = alliance and item.get("human_paused")
                if not paused and (independent or rule_fields or item.get("group_rule_source") or item.get("group_rule_routes")):
                    continue
                if (item["merchant_id"] != batch["merchant_id"] or item["state"] in TERMINAL
                        or item.get("quantity") != quantity or normalize_filters(item["filters"]) != filters):
                    continue
                previous = self._source_batch(item) or item
                if not self._same_group_work(batch, previous):
                    continue
                if paused:
                    self._issue("batch", batch["id"], "demand_paused", "相同条件求购已人工暂停，须复核后续办", batch)
                    return
                if not alliance or not previous.get("assistant_mentioned"):
                    matches.append(item)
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
                                 **self._intent_source_fields(intent, batch),
                                 "source_batch_ids": list(dict.fromkeys([*demand.get("source_batch_ids", []), batch["id"]]))})
        if source:
            self.group_rules.register(source, demand)
        elif owned:
            self.group_rules.record_unverified_purchase(owned, demand)
        self._remember_turn(batch, demand)
        if not demand.get("human_paused"):
            return {"demand": demand, "initial": True, "request_key": key,
                    "conversation": batch["conversation_id"], "reply_group_id": batch["group_id"]}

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
        identifier = intent.get("demand_id")
        if identifier:
            item = self.store.get("demand", identifier) if isinstance(identifier, str) else None
            candidates = [item] if item and item["merchant_id"] == batch["merchant_id"] else []
        else:
            candidates = [item for item in self.store.list("demand") if item["merchant_id"] == batch["merchant_id"]
                          and item["state"] not in TERMINAL]
            target = intent.get("target_filters", intent.get("filters", {}) if intent.get("intent") in {"cancel", "complete", "partial"} else {})
            if target:
                target = self._filters(target)
                candidates = [item for item in candidates if all(normalize_filters(item["filters"]).get(key) == value for key, value in target.items())]
        candidates = [item for item in candidates if self._same_group_work(batch, self._source_batch(item) or item)
                      and self.group_rules.permits_demand_update(item, batch)]
        if len(candidates) != 1:
            raise ValueError("demand reference is missing, ambiguous or belongs to another merchant")
        return candidates[0]

    def _change_demand(self, intent: dict, filters: dict, batch: dict, key: str, *, rule_source=None, rule_owned=()) -> dict | None:
        demand = self._target_demand(intent, batch)
        if batch["id"] in demand.get("manual_protected_batches", []):
            self._issue("batch", batch["id"], "stale_before_manual_correction", "人工纠正前的旧批次仅保留证据，须复核后续办", batch)
            return
        if demand["state"] in TERMINAL:
            raise ValueError("ended demand requires a new explicit request")
        name = intent["intent"]
        changes = {"last_buyer_at": self.clock(), "unanswered": 0, "last_batch_id": batch["id"],
                   "source_batch_ids": list(dict.fromkeys([*demand.get("source_batch_ids", []), batch["id"]]))}
        changes.update(self._intent_source_fields(intent, batch))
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
            if not filters and intent.get("quantity") is None and not batch.get("purchase_guard"):
                raise ValueError("revision has no explicit changes")
            prior_filters = dict(demand["filters"])
            if "model_options" in filters:
                prior_filters.pop("brand", None)
                prior_filters.pop("model", None)
            elif "model" in filters:
                prior_filters.pop("model_options", None)
            if batch.get("purchase_guard"):
                merged = self._filters(filters)
                changes.update(clarify_requested=batch["recognition"]["purchase_intake"]["status"] == "needs_review",
                               guide_reply=False, system_unavailable=False, group_rule_source=None)
            else:
                merged = self._filters({**prior_filters, **filters})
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
        prior = demand
        demand = self.store.put("demand", demand["id"], {**demand, **changes})
        if rule_source is not None:
            self.group_rules.register(rule_source, demand)
        elif rule_owned:
            self.group_rules.record_unverified_purchase(rule_owned, demand)
        self.store.audit(key, "demand_" + demand["state"], demand["group_id"], demand["id"], "buyer_request")
        self._remember_turn(batch, demand, prior)
        if demand["state"] == "active" and not demand.get("human_paused") and not demand.get("clarify_requested"):
            return {"demand": demand, "initial": True, "request_key": key,
                    "conversation": batch["conversation_id"], "reply_group_id": batch["group_id"]}

    def _snapshot(self, demand: dict, *, preferred_group_id: str | None = None) -> dict:
        group_id = demand["group_id"] if preferred_group_id is None else preferred_group_id
        backend = self.backend
        if self.group_whitelist.native and group_id and getattr(backend, "data_source", None) == "sample" and group_id != backend.group_id:
            backend = getattr(backend, "other_groups", None)
            if backend is None or getattr(backend, "data_source", None) == "sample":
                raise IntegrationUnavailable("independent group inventory is unavailable")
        sample = getattr(backend, "data_source", None) == "sample"
        dataset = getattr(backend, "dataset_id", None) if sample else None
        if sample and (not group_id or group_id != getattr(backend, "group_id", None)
                       or self.store.scope != getattr(backend, "scope", None)
                       or not isinstance(dataset, str) or not dataset):
            raise PermissionError("sample inventory is outside the authorized scope or group")
        snapshot = query_goods_options(backend, demand["buyer_id"], demand["filters"],
            **({"group_id": group_id} if self.group_whitelist.native and group_id else {}))
        data_source = snapshot.get("data_source") if isinstance(snapshot, dict) else None
        if sample != (data_source == "sample") or sample and snapshot.get("dataset_id") != dataset:
            raise IntegrationUnavailable("sample inventory provenance could not be verified")
        if sample or isinstance(snapshot, dict) and snapshot.get("synthetic") is True:
            products = snapshot.get("products")
            if not isinstance(products, list) or any(
                not isinstance(product, dict) or not product.get("id") or not product.get("group_id")
                or sample and product["group_id"] != group_id for product in products
            ):
                raise IntegrationUnavailable("sample inventory did not return a complete scoped product list")
        tracking = validate_snapshot(snapshot, demand["filters"])
        prioritized = validate_snapshot(snapshot, demand["filters"], preferred_group_id=group_id) if group_id else tracking
        return {**prioritized, "tracking_products": tracking["products"]}

    def _refresh(self, demand: dict, *, initial: bool, request_key: str = "", conversation: str = "", reply_group_id: str | None = None) -> bool | None:
        with self._catalog_transaction():
            current = self.store.get("demand", demand["id"])
            if current is None or current["state"] in TERMINAL or current.get("human_paused"):
                return
            if (not self._entity_group_current(current)
                    or self.group_whitelist.managed and self._group_related(current)
                    and reply_group_id not in (None, current["group_id"])):
                return
            if current.get("agent_managed") or current.get("group_rule_source") or current.get("group_rule_routes"):
                return
            if self.workbench_control is not None:
                group = self.workbench_control.demand_group(current)
                if not group and (current.get("group_id") or not self.workbench_control.group_allowed("")):
                    return
                if reply_group_id is None:
                    reply_group_id = group or ""
        try:
            return self._refresh_locked(current, initial=initial, request_key=request_key,
                                        conversation=conversation, reply_group_id=reply_group_id)
        except (IntegrationUnavailable, PermissionError, TimeoutError, ConnectionError, ValueError, TypeError) as exc:
            with self._catalog_transaction():
                latest = self.store.get("demand", current["id"])
                if (latest is None or latest["_version"] != current["_version"] or latest["state"] in TERMINAL
                        or latest.get("human_paused") or not self._entity_group_current(latest)):
                    return
                self.store.put("match_check", latest["id"], {"status": "unavailable",
                    "condition_version": latest["condition_version"], "checked_at": self.clock(), "reason": str(exc)[:400]})
                latest = self.store.put("demand", latest["id"], {**latest, "match_status": "unavailable",
                    "match_condition_version": latest["condition_version"], "match_count": None,
                    "match_quantity": None, "group_match_count": None, "group_match_quantity": None,
                    "quantity_reliable": False})
                self._issue("demand", latest["id"], "matching_unavailable", str(exc), latest)

    def _refresh_locked(self, demand: dict, *, initial: bool, request_key: str = "", conversation: str = "", reply_group_id: str | None = None) -> bool | None:
        preferred_group_id = demand["group_id"] if reply_group_id is None else reply_group_id
        snapshot = self._snapshot(demand, preferred_group_id=preferred_group_id)
        sample = snapshot.get("data_source") == "sample"
        if sample:
            origin = {"data_source": "sample", "dataset_id": snapshot["dataset_id"]}
            provenance = origin
        elif snapshot.get("synthetic") is True:
            origin = {"data_source": "simulation", "dataset_id": self.store.scope}
            provenance = {**origin, "catalog_version": snapshot.get("catalog_version")}
        else:
            origin = {"data_source": "platform", "dataset_id": None}
            provenance = origin
        checked_at = self.clock()
        current = {}
        for product in snapshot["tracking_products"]:
            stock = str(product.get("stock_id") or product["id"])
            stock_fields = {key: product.get(key) for key in ("price", "model", "capacity", "condition", "color")}
            stock_fields.update({key: product[key] for key in ("brand", "memory", "battery_health", "original", "location", "purchase_channel", "warranty_days") if key in product})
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
        link = None
        link_error = None
        if result is None and plan_reply:
            try:
                link = self.backend.result_link(result_id, demand["filters"], demand["buyer_id"])
                if not isinstance(link, str) or not link.strip():
                    raise IntegrationUnavailable("platform result link is unavailable")
            except (IntegrationUnavailable, PermissionError, TimeoutError, ConnectionError, ValueError, TypeError) as exc:
                link_error = exc
        with self._catalog_transaction():
            latest = self.store.get("demand", demand["id"])
            if (latest is None or latest["_version"] != demand["_version"] or latest["state"] in TERMINAL
                    or latest.get("human_paused") or not self._entity_group_current(latest)):
                return
            if (self.group_whitelist.managed and self._group_related(latest)
                    and reply_group_id not in (None, latest["group_id"])):
                return
            if (latest.get("group_rule_source") or latest.get("group_rule_routes")):
                return
            self.store.put("match_check", latest["id"], {**provenance, "status": "checked", "permission_checked": True,
                "condition_version": latest["condition_version"], "checked_at": checked_at,
                **({"model_queries": snapshot["model_queries"]} if "model_queries" in snapshot else {}),
                "count": len(snapshot["products"]), "quantity": snapshot["quantity"], "quantity_reliable": snapshot["quantity_reliable"],
                "preferred_group_id": preferred_group_id, "group_count": snapshot["group_match_count"],
                "group_quantity": snapshot["group_match_quantity"],
                "products": [{key: row[key] for key in ("id", "stock_id", "model", "brand", "memory", "capacity", "color",
                    "condition", "price", "quantity", "seller_id", "group_id", "data_source", "dataset_id",
                    "battery_health", "original", "location", "purchase_channel", "warranty_days") if key in row}
                    for row in snapshot["products"][:100]]})
            latest = self.store.put("demand", latest["id"], {**latest, **origin, "current_matches": current,
                "pending_since": pending_since, "result_id": result_id if result else "", "last_snapshot_at": checked_at,
                "match_status": "checked", "match_condition_version": latest["condition_version"],
                "match_quantity": snapshot["quantity"], "match_count": len(snapshot["products"]),
                "quantity_reliable": snapshot["quantity_reliable"], "group_match_count": snapshot["group_match_count"],
                "group_match_quantity": snapshot["group_match_quantity"]})
            self.store.audit("match:" + stable_id(latest["id"], checked_at, current), "matching_checked", latest["group_id"],
                             latest["id"], "platform_snapshot", {**origin, "condition_version": latest["condition_version"],
                                 "quantity": snapshot["quantity"], "quantity_reliable": snapshot["quantity_reliable"]})
            if not plan_reply:
                return True
            if result is None:
                if link_error is not None:
                    self._issue("demand", latest["id"], "result_link_unavailable", str(link_error), latest)
                    return
                result = self.store.put("result", result_id, {**origin, "demand_id": latest["id"], "buyer_id": latest["buyer_id"],
                    "filters": latest["filters"], "condition_version": latest["condition_version"], "link": link,
                    "preferred_group_id": preferred_group_id})
                latest = self.store.put("demand", latest["id"], {**latest, "result_id": result_id})
            if initial:
                text = self._summary(latest, result, reply_group_id=preferred_group_id)
                self._message("reply:" + stable_id(request_key), latest, conversation or latest["conversation_id"], text,
                              entries=[{"demand_id": latest["id"], "tokens": list(item["token"] for item in current.values()),
                                        "condition_version": latest["condition_version"]}], group_id=reply_group_id)
        return True

    @staticmethod
    def _summary(demand: dict, result: dict, *, reply_group_id: str = "") -> str:
        labels = {"category": "品类", "platform": "系统", "year": "年份", "screen_size": "屏幕英寸", "network": "网络版本",
                  "brand": "品牌", "model": "机型", "memory": "运行内存", "capacity": "容量", "condition": "成色", "color": "颜色", "price_min": "最低价", "price_max": "最高价",
                  "price_prefer": "目标价", "battery_min": "电池至少", "battery_max": "电池至多", "original": "原机要求", "location": "地区", "purchase_channel": "渠道", "warranty_days_min": "保修至少天数"}
        conditions = "、".join("机型任选" + " / ".join(option["model"] for option in value) if key == "model_options"
                              else "、".join(f"{labels[field]}任选{' / '.join(choices)}" for field, choices in value.items()) if key == "options"
                              else f"{labels[key]}{value}" for key, value in demand["filters"].items() if key != "model_id")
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

    def results(self, result_id: str, viewer_credential: str) -> dict:
        """Reauthenticate and query live authorized inventory on every opening."""
        result = self.store.get("result", result_id)
        if result is None:
            raise KeyError("result page does not exist")
        viewer = self.backend.authenticate_viewer(viewer_credential)
        if not isinstance(viewer, str) or not viewer:
            raise PermissionError("viewer authentication is required")
        snapshot = validate_snapshot(query_goods_options(self.backend, viewer, result["filters"]), result["filters"],
                                     preferred_group_id=result.get("preferred_group_id", ""))
        self.store.audit("click:" + stable_id(result_id, self.clock(), len(self.store.evidence())), "result_opened", "",
                         result["demand_id"], "platform_authenticated", {"result_id": result_id, "condition_version": result["condition_version"]})
        demand = self.store.get("demand", result["demand_id"])
        latest_demand = self.store.get("demand", demand["merged_into"]) if demand and demand.get("merged_into") else demand
        latest = self.store.get("result", latest_demand.get("result_id", "")) if latest_demand else None
        changed = latest_demand is None or latest_demand["id"] != result["demand_id"] or latest_demand["condition_version"] != result["condition_version"]
        return {"result_id": result_id, "condition_version": result["condition_version"], "filters": result["filters"],
                "ended": demand is None or demand["state"] in TERMINAL,
                "changed": changed, "latest_condition_version": latest_demand["condition_version"] if latest_demand else None,
                "latest_link": latest["link"] if latest else None,
                "products": snapshot["products"], "quantity": snapshot["quantity"], "quantity_reliable": snapshot["quantity_reliable"],
                "preferred_group_id": snapshot["preferred_group_id"], "group_match_count": snapshot["group_match_count"],
                "group_match_quantity": snapshot["group_match_quantity"], "queried_at": self.clock()}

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

    def _resolve_reference_products(self, publication: dict) -> tuple[list[dict], bool, list[dict]]:
        products_by_id = {}
        reliable = True
        receipts = []
        for reference in publication["source_links"]:
            resolved = self.backend.resolve_product_reference(reference, publication["merchant_id"],
                                      seller_id=publication["merchant_id"], group_id=publication["group_id"])
            if not isinstance(resolved, dict) or resolved.get("permission_checked") is not True or resolved.get("reference") != reference:
                raise IntegrationUnavailable("product resolver did not verify the original reference and current permissions")
            identifiers = resolved.get("product_ids")
            products = resolved.get("products")
            if (not isinstance(identifiers, list) or not identifiers or len(identifiers) > 100
                    or any(not isinstance(identifier, str) or not identifier for identifier in identifiers)
                    or len(set(identifiers)) != len(identifiers) or not isinstance(products, list)
                    or len(products) != len(identifiers) or any(not isinstance(product, dict) for product in products)
                    or {product.get("id") for product in products} != set(identifiers)):
                raise IntegrationUnavailable("product resolver returned an incomplete reference scope")
            if any(product.get("seller_id") != publication["merchant_id"] or product.get("group_id") != publication["group_id"]
                   for product in products):
                raise PermissionError("product reference belongs to another seller or group")
            if any(not exact_match(product, {}) for product in products):
                raise ValueError("product reference is no longer available for sale")
            for product in products:
                prior = products_by_id.get(product["id"])
                if prior and encode(prior) != encode(product):
                    raise IntegrationUnavailable("product resolver returned inconsistent catalog versions")
                products_by_id[product["id"]] = product
            reliable = reliable and resolved.get("quantity_reliable") is True
            receipts.append({"reference": reference, "product_ids": identifiers,
                             "catalog_version": resolved.get("catalog_version"), "synthetic": resolved.get("synthetic") is True,
                             "permission_checked": True, "resolved_at": self.clock()})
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
        except PermissionError:
            self._reference_problem(publication, "reference_denied", "原商品引用的卖家、群或当前权限未通过核验")
            return
        except (ValueError, TypeError):
            self._reference_problem(publication, "reference_invalid", "原商品引用无效、不在售或商品范围无法核实")
            return
        except IntegrationUnavailable:
            self._reference_problem(publication, "reference_unavailable", "商品引用解析暂不可用，保留原消息待核实")
            return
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
        self.store.audit("reference-linked:" + stable_id(linked["id"], publication["source_message_ids"]), "supply_linked",
                         linked["group_id"], linked["id"], "platform_reference", {"source_message_ids": publication["source_message_ids"]})

    def _link_publication(self, publication: dict) -> None:
        if publication.get("source") == MESSAGE_SUPPLY_SOURCE:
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
            snapshot = validate_snapshot(self.backend.query_goods(publication["merchant_id"], publication["filters"],
                                         seller_id=publication["merchant_id"], group_id=publication["group_id"]), publication["filters"])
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
            self.store.audit("linked:" + publication["id"], "supply_linked", publication["group_id"], publication["id"], "platform_snapshot")
        except IntegrationUnavailable as exc:
            self._issue("publication", publication["id"], "linking_unavailable", str(exc), publication)

    def _maintain_publications(self) -> None:
        self.message_supplies._reconcile_claims()
        self.group_product_posts.maintain()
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
        if len(publications) != 1:
            raise ValueError("sale scope is ambiguous or does not belong to seller")
        publication = publications[0]
        if publication.get("human_paused"):
            self.store.put("publication", publication["id"], {**publication, "collected_sale": intent})
            return
        product_ids = product_ids or publication["product_ids"]
        quantity = self._quantity(intent.get("sale_quantity", intent.get("quantity")))
        all_sold = intent.get("all_sold") is True
        if not all_sold and (quantity is None or len(product_ids) != 1):
            raise ValueError("partial sale requires one product and explicit quantity")
        snapshot = validate_snapshot(self.backend.query_goods(batch["merchant_id"], publication["filters"], seller_id=batch["merchant_id"],
                                     group_id=publication["group_id"]), publication["filters"])
        products = [item for item in snapshot["products"] if item["id"] in product_ids and item.get("seller_id") == batch["merchant_id"]]
        if {item["id"] for item in products} != set(product_ids):
            raise ValueError("sale references unavailable inventory")
        if quantity is not None and (not snapshot["quantity_reliable"] or quantity > sum(item["quantity"] for item in products)):
            raise ValueError("sale quantity is not supported by authoritative stock")
        if all_sold and quantity is not None and quantity != sum(item["quantity"] for item in products):
            raise ValueError("all sold and stated quantity disagree")
        payload = {"operation": "mark_sold", "publication_id": publication["id"], "product_ids": product_ids,
                   "merchant_id": batch["merchant_id"], "group_id": publication["group_id"], "sale_quantity": quantity,
                   "all_sold": all_sold, "source": "seller_report", "event_ids": [event["event_id"] for event in batch["events"]]}
        if self.group_whitelist.managed or self._wecom_recovery_batch(batch):
            payload["batch_id"] = batch["id"]
        action_key = "sale:" + stable_id(key)
        if self.workbench_control is not None:
            self.workbench_control.reserve_sale(action_key, payload, products, snapshot)
        self.store.queue(action_key, "backend", publication["id"], payload,
                         group_id=publication["group_id"], merchant_id=batch["merchant_id"])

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
            with self._catalog_transaction():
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
            with self._catalog_transaction():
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
        if self.workbench_control is not None:
            self.workbench_control.before_dispatch(self)
        for action in self.store.actions(("confirmed", "submitted")):
            if action["kind"] in {"message", "backend"} and (action["state"] == "confirmed" or self._technical_message(action, action["outcome"])):
                self._apply_action(action)
        for action in self.store.actions(("unknown", "submitted")):
            if action["kind"] not in {"message", "backend"}:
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
            elif isinstance(outcome, dict) and (outcome.get("definitely_not_sent") is True or outcome.get("definitely_not_executed") is True):
                self.store.settle(action["action_key"], "blocked", outcome)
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
                if not self.group_action_current(claimed):
                    self._cancel_group_action(claimed)
                    continue
                outcome = self.messenger.send(payload, key) if action["kind"] == "message" else self.backend.execute(payload["operation"], payload, key)
                if not isinstance(outcome, dict) or outcome.get("state") not in {"submitted", "confirmed", "unknown", "blocked", "failed"}:
                    outcome = {"state": "unknown", "reason": "adapter returned no verifiable execution state"}
            except (IntegrationUnavailable, PermissionError, ValueError) as exc:
                outcome = {"state": "unknown", "reason": str(exc)}
            except (TimeoutError, ConnectionError):
                outcome = {"state": "unknown", "reason": "transport outcome requires reconciliation"}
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

    def _cancel_group_action(self, action):
        key = action["action_key"]
        with self.store.transaction():
            current = self.store.action(key)
            if not current or current["state"] != action["state"]:
                return
            batch = self.store.get("batch", action["payload"].get("batch_id", ""))
            reason = "wecom_recovery_no_send" if self._recovered_action_source(action, batch) else "wecom_group_not_active"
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
                member = self._resolve(batch["sender_id"], batch["group_id"], event=batch["events"][0])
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
        with self._catalog_transaction():
            entity = self.store.action(identifier) if kind == "action" else self.store.get(kind, identifier)
            if entity is None:
                raise KeyError("decision target does not exist")
            version = entity.get("_version", entity.get("updated_at"))
            if body.get("expected_version") != version:
                raise TradeConflict("decision target changed after review")
            decision = body.get("decision", body.get("action"))
            if kind == "issue" and entity.get("reason") == ISSUE_REASON:
                return self.posting.decide(entity, body, operator)
            if kind == "action" and entity["kind"] in {"posting_check", REMINDER_KIND}:
                raise ValueError("posting actions do not support manual execution")
            if decision in {"split", "merge", "associate", "reidentify"} and (not isinstance(body.get("reason"), str) or not body["reason"].strip()):
                raise ValueError("structural corrections require an audit reason")
            if kind == "action":
                if decision in {"retry", "resume", "continue"} and not self.group_action_current(entity):
                    raise TradeConflict("WeCom group is not active for this action")
                if self.workbench_control is not None and entity["state"] in {"executing", "unknown", "submitted", "confirmed"}:
                    raise TradeConflict("executing or submitted actions require reconciliation and cannot be changed by an operator")
                if decision in {"resume", "continue"} and (self.store.get("action_hold", identifier) or {}).get("state") == "active":
                    hold = self.store.get("action_hold", identifier)
                    self.store.put("action_hold", identifier, {**hold, "state": "resolved", "operator": operator})
                    self.store.settle(identifier, "queued", {"operator": operator, "manual_hold_resolved": True})
                elif decision == "retry":
                    proof = entity["outcome"]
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
            elif kind == "publication" and entity.get("source") == MESSAGE_SUPPLY_SOURCE and decision == "correct":
                self._prepare_reassociation(kind, entity)
                result = self.message_supplies.correct(entity, body, operator)
            elif kind == "publication" and decision in {"associate", "correct"}:
                self._prepare_reassociation(kind, entity)
                product_ids = self._product_ids(body.get("product_ids", []))
                if not product_ids:
                    raise ValueError("association requires an explicit product scope")
                filters = self._filters(body.get("filters", entity["filters"]))
                changes = {"filters": filters, "requested_product_ids": product_ids, "product_ids": [],
                           "association_version": entity.get("association_version", 1) + 1,
                           "human_paused": False, "next_check_at": self.clock()}
                if entity.get("reference_required"):
                    links, message_ids = select_source_references(body, entity["sources"], allow_fallback=False)
                    price = body.get("quoted_price", entity["quoted_price"])
                    if price is not None and (type(price) not in {int, float} or not math.isfinite(price) or price < 0):
                        raise ValueError("invalid corrected publication price")
                    changes.update(source_links=links, source_message_ids=message_ids, quoted_price=price,
                                   quantity=self._quantity(body.get("quantity", entity["quantity"])), state="waiting_reference")
                    self._resolve_reference_products({**entity, **changes})
                else:
                    snapshot = validate_snapshot(self.backend.query_goods(entity["merchant_id"], filters, seller_id=entity["merchant_id"],
                                                 group_id=entity["group_id"]), filters)
                    allowed = {item["id"] for item in snapshot["products"] if item.get("seller_id") == entity["merchant_id"]}
                    if not set(product_ids).issubset(allowed):
                        raise ValueError("product association is not supported by authoritative seller inventory")
                    changes["state"] = "waiting_listing"
                result = self.store.put(kind, identifier, {**entity, **changes}, expected_version=version)
            elif kind == "issue" and decision in {"resume", "continue", "correct", "cancel", "complete", "retry", "associate", "reidentify"}:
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
                    changes.update(human_paused=True, pause_reason="human_decision")
                elif decision in {"dismiss", "ignore"} and kind == "batch":
                    self._prepare_reassociation(kind, entity)
                    changes.update(state="processed", human_dismissed=True)
                elif decision == "reidentify" and kind == "batch":
                    if (entity.get("state") != "blocked" or entity.get("corrected_by")
                            or entity.get("recognition", {}).get("intents")
                            or any(identifier in item.get("source_batch_ids", []) for item in self.store.list("demand"))):
                        raise TradeConflict("仅可重新识别未产生业务事项且未经人工纠正的待核批次")
                    self._prepare_reassociation(kind, entity)
                    revision = entity.get("recognition_revision", 0) + 1
                    changes.update(state="waiting", quiet_at=self.clock(), recognition_revision=revision, human_paused=False,
                                   prior_recognition=entity.get("recognition"))
                    entity = {key: value for key, value in entity.items() if key != "recognition"}
                    self.store.queue("process:" + identifier + ":" + str(revision), "batch_work", entity["subject"],
                                     {"batch_id": identifier, "recognition_revision": revision}, self.clock(), entity["group_id"])
                elif decision in {"resume", "continue"} or kind == "batch" and decision in {"correct", "associate"}:
                    changes.update(human_paused=False)
                    if kind == "demand":
                        changes.update(state="active", unanswered=0)
                    elif kind == "batch":
                        if "recognition" in body:
                            self._prepare_reassociation(kind, entity)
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
                        if entity.get("source") == MESSAGE_SUPPLY_SOURCE:
                            changes.update(state="reported")
                        if entity.get("reference_required"):
                            changes["state"] = entity["state"] if entity["state"] in {"linked", "partially_sold"} else "waiting_reference"
                            if entity.get("collected_publication"):
                                changes.update(entity["collected_publication"], collected_publication=None)
                    elif kind == "issue":
                        changes.update(state="resolved", decision=body.get("resolution", "continued"))
                elif decision in {"cancel", "complete"} and kind == "demand":
                    changes.update(state="cancelled" if decision == "cancel" else "completed")
                elif decision in {"revise", "correct"} and kind == "demand":
                    filters = self._filters(body.get("filters", entity["filters"]))
                    quantity = self._quantity(body.get("quantity", entity.get("quantity")))
                    if quantity is not None and quantity < entity["completed_quantity"]:
                        raise ValueError("corrected target is below completed quantity")
                    changes.update(filters=filters, quantity=quantity, condition_version=entity["condition_version"] + 1,
                                   state="active", human_paused=False, current_matches={}, notified_tokens=[], pending_since=None, unanswered=0)
                    changes.update(manual_corrected_at=self.clock(), manual_protected_batches=[item["id"] for item in self.store.list("batch")
                        if item["state"] in {"waiting", "processing", "blocked"}])
                    if entity.get("collected_update"):
                        changes.update(resolved_collected_update=entity["collected_update"], collected_update=None)
                else:
                    raise ValueError("unsupported decision")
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
            result = self.store.get("demand", result["id"])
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

    def _prepare_reassociation(self, kind: str, entity: dict) -> None:
        subjects = {entity["id"]}
        if kind == "batch":
            subjects.update(item["id"] for item in self.store.list("publication") if item.get("batch_id") == entity["id"])
        actions = [item for item in self.store.actions() if item["kind"] in {"message", "backend"}
                   and (item["subject"] in subjects or item["payload"].get("batch_id") == entity["id"])]
        if any(item["state"] in {"executing", "submitted", "unknown"} and not self._technical_message(item, item["outcome"]) for item in actions):
            raise TradeConflict("submitted or uncertain side effects must be reconciled before reassociation")
        if any(item["kind"] == "backend" and item["state"] == "confirmed" for item in actions):
            raise TradeConflict("confirmed inventory writes cannot be replayed through reassociation")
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
            filters = self._filters({**entity["filters"], **self._filters(part.get("filters", {}))})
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
                     "pending_notification": "", "result_id": "", "parent_demand_id": entity["id"], "corrected_by": operator}
            for field in ("collected_update", "manual_protected_batches", "merged_into", "split_children"):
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
                    or source.get("pending_notification") or self._has_unresolved_message(identifier)):
                raise TradeConflict("merge sources must belong to the same merchant and have no unresolved notification")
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
        quantity = None if all(value is None for value in quantities) else sum(source["quantity"] - source["completed_quantity"] for source in sources)
        if quantity == 0:
            raise ValueError("merge has no remaining target")
        quota = {}
        for source in sources:
            for day, count in source["quota"].items():
                quota[day] = max(quota.get(day, 0), count)
        identifier = stable_id("merge", [(source["id"], source["_version"]) for source in sources])
        merged = {**entity, "filters": filters, "quantity": quantity, "completed_quantity": 0,
                  "condition_version": max(source["condition_version"] for source in sources) + 1, "state": "active", "human_paused": False,
                  "quota": quota, "unanswered": max(source["unanswered"] for source in sources), "current_matches": {}, "notified_tokens": [],
                  "pending_since": None, "pending_notification": "", "result_id": "", "merged_from": identifiers, "corrected_by": operator}
        for field in ("collected_update", "manual_protected_batches", "split_children", "merged_into"):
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
            sources.append({"batch_id": batch["id"], "events": batch["events"],
                            **({"purchase_intake": intake} if intake else {}),
                            **({"seller_intake": recognition["seller_intake"]} if recognition.get("seller_intake") else {})})
        return sources

    def detail(self, kind: str, identifier: str) -> dict | None:
        """Return one reviewable object with its source-linked evidence."""
        entity = self.store.action(identifier) if kind == "action" else self.store.get(kind, identifier)
        if entity is None:
            return None
        if kind == "action":
            entity = self.posting.action_view(entity)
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
        with self._catalog_transaction():
            seller_records = [{"route": route, "records": records} for route in self.group_rules.routes.values()
                              if (records := self.new_seller.snapshot(route))]
            routes = self.group_rules.routes
            arrival_records = {}
            for decision in reversed(self.store.list(self.group_rules.decision_kind)) if routes else ():
                route = _coordinates(decision)
                key = route_key(route)
                if routes.get(key) == route and len(arrival_records.get(key, ())) < 50:
                    if result := self.group_arrival_push.snapshot(decision):
                        arrival_records.setdefault(key, []).append(result)
            arrivals = [record for records in arrival_records.values() for record in records]
        return {"scope": self.store.scope, "demands": self.store.list("demand"), "publications": self.store.list("publication"),
                "group_product_posts": self.group_product_posts.list(),
                **({"new_seller_records": seller_records} if seller_records else {}),
                **({"arrival_push_records": arrivals} if arrivals else {}),
                "batches": self.store.list("batch"), "issues": self.store.list("issue"),
                "actions": [self.posting.action_view(action) for action in self.store.actions()],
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
