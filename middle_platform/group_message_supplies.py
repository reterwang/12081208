"""Persist structured merchant posts as local, source-bound supply reports."""

from copy import deepcopy
import hashlib
import math

from .contracts import IntegrationUnavailable, match_conditions
from .inbound import extract_source_links, native_reply_text_matches
from .posting_compliance import CLAIM_TEXT
from .store import encode
from .wecom_group_rules import SOURCE_FIELDS, _coordinates


SOURCE = "group_message"
NOTICE = "【群内商家自报货源｜请核对原帖与实时可售情况】"


class GroupMessageSupplies:
    def __init__(self, trade):
        self.trade, self.store = trade, trade.store

    @property
    def enabled(self):
        return getattr(self.trade.recognizer, "direct_seller_supply", False) is True

    def handles(self, batch):
        return self.enabled and bool(batch.get("recognition", {}).get("seller_intake"))

    def accepts(self, batch, member):
        if (not self.handles(batch) or member.get("approved") is not True
                or member.get("member_role") != "merchant" or member.get("membership_state") == "left"
                or batch.get("corrected_by") or not self.trade.group_work_current(batch)):
            return False
        for event in batch["events"]:
            source = self.trade.group_rules._accepted(event)
            posting = event["content"].get("wecom_posting")
            if (not source or source["result"].get("batch_id") != batch["id"]
                    or event["sender_id"] != batch["sender_id"] or event["group_id"] != batch["group_id"]
                    or event["content"].get("media") or not isinstance(posting, dict)
                    or posting.get("quote_status") != "none"
                    or "quoted_message_id" in posting or "reply_text" in posting):
                return False
        for intent in batch["recognition"]["intents"]:
            if intent.get("intent") != "sell":
                continue
            original = self.trade.group_product_posts.get(intent["source_message_ids"][0])
            if (not original or original["merchant_id"] != member["merchant_id"]
                    or intent["source_links"] != [original["short_link"]]
                    or not self.trade.group_product_posts.current(original)):
                return False
        return True

    def publish(self, intent, batch, key):
        event_id, = intent["source_message_ids"]
        event = next((item for item in batch["events"] if item["event_id"] == event_id), None)
        if event is None or intent["source_links"] != extract_source_links(event["content"]["text"]):
            raise ValueError("货源必须绑定本批原消息与原文链接")
        member = self.trade._resolve(batch["sender_id"], batch["group_id"], event=event)
        if member["merchant_id"] != batch["merchant_id"] or not self.accepts(batch, member):
            raise IntegrationUnavailable("商品帖的原消息或商家身份尚未核实")
        index = int(key.rsplit(":", 1)[1])
        slot = sum(item.get("intent") == "sell" and item.get("source_message_ids") == [event_id]
                   for item in batch["recognition"]["intents"][:index])
        identifier = hashlib.sha256(encode([SOURCE, event_id, slot]).encode("utf-8")).hexdigest()[:40]
        if self.store.get("publication", identifier):
            self._reconcile_claims(event_id)
            return
        publication = self.store.put("publication", identifier, {
            **{field: event[field] for field in SOURCE_FIELDS}, "merchant_id": member["merchant_id"],
            "conversation_id": event["conversation_id"], "batch_id": batch["id"], "state": "reported",
            "inventory_check": {"status": "pending", "reason": "not_checked"},
            "source": SOURCE, "data_source": SOURCE, "filters": self.trade._filters(intent.get("filters", {})),
            "quantity": self.trade._quantity(intent.get("quantity")), "quoted_price": intent.get("quoted_price"),
            "attributes": deepcopy(intent.get("attributes", {})),
            "attribute_evidence": deepcopy(intent.get("attribute_evidence", {})),
            "condition_notes": list(intent.get("condition_notes", [])), "catalog_model_id": intent["catalog_model_id"],
            "model_name": intent.get("model_name"), "source_links": list(intent["source_links"]),
            "source_message_ids": [event_id], "source_batch_ids": [batch["id"]],
            "text": event["content"]["text"], "product_ids": [], "requested_product_ids": [],
        }, expected_version=0)
        self.store.audit("supply:" + identifier, "supply_published", event["group_id"], publication["id"], SOURCE,
                         {"event_id": event_id, "message_id": event["message_id"], "item_index": slot})
        self._reconcile_claims(event_id)

    def _current_claim(self, original):
        evidence = self.trade.group_product_posts.evidence
        sale = evidence._states(original)[1]
        claim = next((fact for fact in sale["evidence"]
                      if fact.get("kind") == "claim" and fact.get("source") == "wecom_native_quote"), None)
        if claim is None:
            return None
        source = self.store.event_record(claim["event_id"])
        batch = self.store.get("batch", source["result"].get("batch_id", "")) if source else None
        if not batch or not self.trade.group_work_current(batch):
            return None
        event = source["payload"]
        posts = self.trade.group_product_posts
        coordinates = posts.batch_coordinates(batch)
        posting = event.get("content", {}).get("wecom_posting", {})
        reply = posting.get("reply_text") if isinstance(posting, dict) else None
        if (coordinates is None or not posts._accepted(event, batch["id"], coordinates)
                or not self.trade.wecom_source_current(event)
                or _coordinates(event) != _coordinates(original)
                or any(claim.get(field) != event.get(field)
                       for field in ("event_id", "message_id", "sender_id", "occurred_at"))
                or not isinstance(posting, dict) or posting.get("quote_status") != "linked"
                or posting.get("quoted_message_id") != original["message_id"]
                or posting.get("quoted_event_id", original["event_id"]) != original["event_id"]
                or any(posting.get("quoted_" + field, original[field]) != original[field]
                       for field in ("scope", "group_id", "account_id", "binding_id", "sender_id"))
                or event["content"].get("media") or not isinstance(reply, str) or reply.strip() != claim["reply"]
                or claim["reply"] not in CLAIM_TEXT
                or not native_reply_text_matches(event["content"].get("text", ""), claim["reply"], original["text"])
                or self.trade.group_rules._member(event, claim["buyer_id"]) != claim["buyer_id"]):
            return None
        return claim

    def _reconcile_claims(self, event_id=None):
        posts = self.trade.group_product_posts
        with self.trade._catalog_transaction():
            supplies = [item for item in self.store.list("publication") if item.get("source") == SOURCE]
            targets = {item.get("event_id") for item in supplies if item["state"] == "reported"
                       and (event_id is None or item.get("event_id") == event_id)}
            for target in targets:
                original = posts.get(target) if target else None
                if original is None or not posts.current(original):
                    continue
                original = {**original, "scope": self.store.scope}
                linked = [item for item in supplies if item.get("event_id") == target
                          and _coordinates(item) == _coordinates(original)]
                if len(linked) != 1:
                    continue
                supply = linked[0]
                source = self.store.event_record(target)
                batch = self.store.get("batch", source["result"].get("batch_id", "")) if source else None
                if not batch or not self.trade.group_work_current(batch):
                    continue
                event = source["payload"]
                coordinates = posts.batch_coordinates(batch)
                sells = [intent for intent in batch.get("recognition", {}).get("intents", [])
                         if intent.get("intent") == "sell" and target in intent.get("source_message_ids", [])]
                if (coordinates is None or not posts._accepted(event, batch["id"], coordinates)
                        or not self.trade.wecom_source_current(event)
                        or any(original.get(field) != event.get(field) for field in SOURCE_FIELDS)
                        or any(supply.get(field) != original.get(field) for field in (*SOURCE_FIELDS, "merchant_id"))
                        or batch.get("merchant_id") != original["merchant_id"]
                        or supply.get("conversation_id") != event["conversation_id"]
                        or supply.get("source_message_ids") != [target] or supply.get("batch_id") != batch["id"]
                        or supply.get("text") != original["text"] or original["text"] != event["content"].get("text", "")
                        or supply.get("source_links") != [original["short_link"]]
                        or extract_source_links(original["text"]) != [original["short_link"]]
                        or len(sells) != 1 or sells[0].get("source_message_ids") != [target]
                        or self.trade.group_rules._member(event, original["merchant_id"]) != original["merchant_id"]):
                    continue
                claim = self._current_claim(original)
                if claim is None:
                    continue
                self.store.put("publication", supply["id"], {**supply, "state": "completed",
                    "end_reason": "native_quote_claim", "ended_at": claim["occurred_at"], "end_claim": dict(claim)},
                    expected_version=supply["_version"])
                self.store.audit("supply-claimed:" + supply["id"], "supply_completed", supply["group_id"],
                    supply["id"], "wecom_native_quote", {"source_event_id": target,
                    "claim_event_id": claim["event_id"], "claim_message_id": claim["message_id"],
                    "buyer_id": claim["buyer_id"], "occurred_at": claim["occurred_at"],
                    "reason": "native_quote_claim"})

    def correct(self, supply, body, operator):
        if not isinstance(body.get("reason"), str) or not body["reason"].strip() or len(body["reason"]) > 1000:
            raise ValueError("核实或纠正货源须填写明确依据")
        original = self.store.event_record(supply["event_id"])
        if (not self.trade._entity_group_current(supply) or not original
                or not self.trade.group_rules._accepted(original["payload"])
                or self.trade.group_rules._member(original["payload"], supply["merchant_id"]) != supply["merchant_id"]):
            raise IntegrationUnavailable("货源原消息或当前商家身份未核实")
        filters = self.trade._filters(body.get("filters", supply["filters"]))
        if (set(filters) - {"brand", "model", "memory", "capacity", "condition", "color"}
                or not filters.get("brand") or not filters.get("model")):
            raise ValueError("货源需明确单一品牌机型和实物规格")
        price = body.get("quoted_price", supply["quoted_price"])
        if price is not None and (type(price) not in {int, float} or not math.isfinite(price) or price < 0):
            raise ValueError("invalid corrected supply price")
        quantity = self.trade._quantity(body.get("quantity", supply["quantity"]))
        inventory = supply.get("inventory_check", {"status": "pending", "reason": "not_checked"})
        if filters != supply["filters"] or quantity != supply["quantity"]:
            inventory = {"status": "pending", "reason": "supply_changed"}
        if "inventory_status" in body:
            status = body["inventory_status"]
            if not isinstance(status, str) or status not in {"available", "out_of_stock", "off_shelf", "pending"}:
                raise ValueError("invalid supply inventory status")
            count = body.get("inventory_quantity")
            if (status == "available" and (type(count) is not int or not 1 <= count <= 1000000)
                    or status in {"out_of_stock", "off_shelf"} and (type(count) is not int or count != 0)
                    or status == "pending" and count is not None):
                raise ValueError("可售库存须明确正整数数量；缺货或下架数量为零")
            inventory = {"status": status, "quantity": count, "source": "operator",
                         "operator": operator, "checked_at": self.trade.clock(), "reason": body["reason"]}
        return self.store.put("publication", supply["id"], {**supply, "filters": filters,
            "quantity": quantity, "quoted_price": price, "inventory_check": inventory,
            "human_paused": False, "corrected_by": operator}, expected_version=supply["_version"])

    def _claim_pending(self, supply):
        for batch in self.store.list("batch"):
            for event in batch.get("events", []):
                quote = event.get("content", {}).get("wecom_posting", {})
                if (not isinstance(quote, dict) or quote.get("quote_status") != "linked"
                        or quote.get("quoted_message_id") != supply["message_id"]
                        or _coordinates(event) != _coordinates(supply)
                        or event["sender_id"] == supply["sender_id"]
                        or event["occurred_at"] < supply["occurred_at"]
                        or not isinstance(quote.get("reply_text"), str)
                        or quote["reply_text"].strip() not in CLAIM_TEXT):
                    continue
                if (self.trade.group_rules._accepted(event) and self.trade.group_rules._member(event)
                        and all(quote.get("quoted_" + field, supply[field]) == supply[field]
                                for field in ("group_id", "account_id", "binding_id", "sender_id"))
                        and native_reply_text_matches(event["content"].get("text", ""), quote["reply_text"], supply["text"])):
                    return True
        return False

    def lookup(self, row, filters, quantity, *, links=None, pending_batch_eligible=None):
        route = _coordinates(row)
        self.trade.group_rules._authorize(route)
        uncertain, matches = False, []
        for supply in sorted(self.store.list("publication"), key=lambda item: (item.get("occurred_at", 0), item["id"]), reverse=True):
            if (supply.get("source") != SOURCE or _coordinates(supply) != route or supply.get("human_paused")
                    or supply["state"] != "reported" or not self.trade._entity_group_current(supply)
                    or links is not None and not set(supply["source_links"]) & set(links)):
                continue
            verdict = match_conditions({**supply["filters"], **supply["attributes"], "price": supply["quoted_price"]}, filters)
            if verdict is False:
                continue
            inventory = supply.get("inventory_check", {})
            if inventory.get("status") in {"out_of_stock", "off_shelf"}:
                continue
            original = self.store.event_record(supply["event_id"])
            if (not original or not self.trade.group_rules._accepted(original["payload"])
                    or self.trade.group_rules._member(original["payload"], supply["merchant_id"]) != supply["merchant_id"]
                    or self._claim_pending(supply) or verdict is None
                    or inventory.get("status") != "available" or type(inventory.get("quantity")) is not int
                    or inventory["quantity"] <= 0):
                uncertain = True
                continue
            if quantity is not None and inventory["quantity"] < quantity:
                continue
            matches.append({**{field: supply[field] for field in SOURCE_FIELDS}, "merchant_id": supply["merchant_id"],
                "text": supply["text"], "short_link": next(iter(supply["source_links"]), ""),
                "product_id": supply["id"], "supply_id": supply["id"], "reason": "structured_merchant_report",
                "specification_source": SOURCE, "specification_observed_at": int(self.trade.clock()),
                "quantity": inventory["quantity"], "quoted_price": supply["quoted_price"],
                "coverage": {"source": inventory["source"], "observed_at": inventory["checked_at"],
                             "data_domain": "merchant_report"}})
        pending = any(batch["id"] != row.get("batch_id") and batch.get("group_id") == row["group_id"]
            and (pending_batch_eligible is None or pending_batch_eligible(batch))
            and batch["state"] in {"waiting", "processing", "blocked"} and self.trade.group_work_current(batch)
            and batch["events"] and _coordinates(batch["events"][0]) == route
            and batch["events"][0]["event_id"] != row["event_id"]
            and (batch["state"] != "blocked" or batch.get("recognition", {}).get("seller_intake", {}).get("status")
                 in {"needs_review", "unavailable"}) for batch in self.store.list("batch"))
        if uncertain or pending:
            return "unknown", "group_message_supply_needs_review", []
        return ("matched", "structured_group_message_supplies", matches[:3]) if matches else (
            "empty", "checked_group_message_supplies", [])
