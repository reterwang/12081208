"""Source-bound WeCom product candidates, independent of inventory and delivery."""

import hashlib

from .group_product_evidence import GroupProductEvidence
from .inbound import extract_source_links, select_source_references, source_message_evidence
from .posting_compliance import valid_id, wecom_event_id
from .recognition import verified_image_source
from .store import encode
from .wecom_group_arrivals import WeComGroupArrivals


class GroupProductPosts:
    kind = "group_product_post"
    pending_repeat_kind = "group_product_pending_repeats"

    def __init__(self, trade, reader=None, *, test_route=None):
        self.trade = trade
        self.store = trade.store
        self.test_route = test_route
        self.evidence = GroupProductEvidence(self, reader)

    def _coordinates(self, route=None):
        whitelist = self.trade.group_whitelist
        if self.test_route:
            if (route is not None and route != self.test_route) or not whitelist.permit(self.test_route):
                return None
            return {field: self.test_route[field] for field in ("group_id", "account_id", "binding_id")}
        if whitelist.managed:
            if route and self._managed_enabled() and whitelist.permit(route):
                return {field: route[field] for field in ("group_id", "account_id", "binding_id")}
            return None
        settings = self.trade.settings
        group, account, binding = settings.posting_group_id, settings.posting_account_id, settings.posting_binding_id
        if (not settings.sandbox_enabled and all(valid_id(value) for value in (group, account, binding))
                and group.startswith("R:") and len(group) > 2):
            return {"group_id": group, "account_id": account, "binding_id": binding}
        return None

    def handles(self, batch):
        coordinates = self.batch_coordinates(batch)
        return coordinates is not None and batch["group_id"] == coordinates["group_id"]

    def _managed_enabled(self):
        return self.test_route is not None or self.evidence.reader is not None or self.trade.settings.posting_compliance_enabled

    def batch_coordinates(self, batch):
        if not self.trade.group_whitelist.managed:
            return self._coordinates()
        if not self._managed_enabled() or not batch.get("wecom_epoch") or not self.trade.group_work_current(batch):
            return None
        event = batch["events"][0]
        return self._coordinates({field: event.get(field) for field in ("scope", "group_id", "account_id", "binding_id")})

    def current(self, original):
        if not self.trade.group_whitelist.managed:
            return True
        source = self.store.event_record(original["event_id"])
        return bool(source and self.trade.wecom_source_current(source["payload"]))

    def _accepted(self, event, batch_id, coordinates):
        if (event.get("scope") != self.store.scope or any(event.get(key) != value for key, value in coordinates.items())
                or event.get("type") != "wechat.message" or event.get("direction") != "in"
                or event.get("conversation_id") != coordinates["group_id"]
                or not valid_id(event.get("sender_id")) or event["sender_id"] == coordinates["account_id"]
                or type(event.get("occurred_at")) is not int or not 0 < event["occurred_at"] <= self.trade.clock() + 5
                or not valid_id(event.get("message_id"))
                or event["event_id"] != wecom_event_id(event["binding_id"], event["account_id"],
                                                       event["group_id"], event["message_id"])):
            return False
        source = self.store.event_record(event["event_id"])
        return bool(source and source["result"].get("accepted") is True
                    and source["result"].get("batch_id") == batch_id and source["payload"] == event)

    def _original(self, event, batch_id, coordinates):
        if not self._accepted(event, batch_id, coordinates):
            return None
        content = event["content"]
        posting = content.get("wecom_posting", {"quote_status": "none"})
        if (content.get("media") and not verified_image_source(self.store.get("batch", batch_id) or {}, event)
                or not isinstance(posting, dict) or posting.get("quote_status") != "none"
                or "quoted_message_id" in posting or "reply_text" in posting):
            return None
        return posting

    def _withhold_repeat(self, original, posting):
        target = posting.get("confirmed_duplicate_of_message_id")
        if not valid_id(target) or target == original["message_id"]:
            return False
        target_id = wecom_event_id(original["binding_id"], original["account_id"], original["group_id"], target)
        prior = self.get(target_id)
        if prior is not None:
            return self._same_earlier_seller(prior, original)
        pending = (self.store.get(self.pending_repeat_kind, target_id) or {}).get("candidates", {})
        if original["event_id"] not in pending:
            self.store.put(self.pending_repeat_kind, target_id, {"candidates": {**pending, original["event_id"]: original}})
        return True

    @staticmethod
    def _same_earlier_seller(prior, candidate):
        return prior["merchant_id"] == candidate["merchant_id"] and prior["occurred_at"] <= candidate["occurred_at"]

    def _admit(self, original):
        ready = [original]
        admitted_posts = []
        while ready:
            candidate = ready.pop()
            event_id = candidate["event_id"]
            if self.get(event_id) is not None or not self.current(candidate):
                continue
            admitted = self.store.put(self.kind, event_id, candidate)
            self.evidence.update(admitted)
            self.trade.new_seller.capture(admitted)
            admitted_posts.append(admitted)
            pending = self.store.get(self.pending_repeat_kind, event_id)
            if pending and pending["candidates"]:
                ready.extend(item for item in pending["candidates"].values() if not self._same_earlier_seller(admitted, item))
                self.store.put(self.pending_repeat_kind, event_id, {"candidates": {}})
        return admitted_posts

    def collect(self, batch, member):
        coordinates = self.batch_coordinates(batch)
        merchant = member["merchant_id"]
        intake = batch["recognition"].get("seller_intake") or {}
        items = intake.get("items", [])
        if (not coordinates or batch["group_id"] != coordinates["group_id"] or batch.get("corrected_by")
                or member.get("member_role") != "merchant" or member.get("membership_state") == "left"
                or not valid_id(merchant)):
            return [{"reason": "seller_original_unverified"}] if items and self.handles(batch) else []
        events = {event["event_id"]: event for event in batch["events"]}
        sources = source_message_evidence([{"message_id": event_id, "text": event["content"].get("text", "")}
                                           for event_id, event in events.items()])
        sells = [intent for intent in batch["recognition"]["intents"]
                 if isinstance(intent, dict) and intent.get("intent") == "sell"]
        mapped = {}
        for intent in sells:
            try:
                links, message_ids = select_source_references(intent, sources, allow_fallback=len(sells) == len(events) == 1)
            except ValueError:
                continue
            for event_id in message_ids:
                mapped.setdefault(event_id, []).append((links, message_ids, intent.get("product_ids", [])))

        verified = []
        admitted = []
        failures = []
        patrol_reviews = set()
        for event_id, event in events.items():
            mappings = mapped.get(event_id, [])
            seller_items = [item for item in items if item.get("source_message_ids") == [event_id]]
            existing = self.get(event_id)
            if existing is not None:
                failures.extend({"reason": reason, "source_message_ids": [event_id]}
                                for reason in existing.get("seller_reasons", []))
                continue
            text = event["content"].get("text", "")
            if seller_items:
                links = extract_source_links(text)
                if len(links) != 1 or any(item.get("source_links") != links for item in seller_items):
                    failures.append({"reason": "seller_original_unverified", "source_message_ids": [event_id]})
                    continue
            else:
                if len(mappings) != 1:
                    continue
                links, message_ids, products = mappings[0]
                if (len(message_ids) != 1 or len(links) != 1 or extract_source_links(text) != links
                        or not isinstance(products, list) or len(products) > 1):
                    continue
            posting = self._original(event, batch["id"], coordinates)
            if posting is None:
                if seller_items:
                    failures.append({"reason": "seller_original_unverified", "source_message_ids": [event_id]})
                continue
            decision = self.trade.posting.check_for_intake(event)
            if decision is None or (decision.get("state"), decision.get("category")) == ("allowed", "publication"):
                verified.append((event, posting, text, links[0], seller_items))
            elif seller_items and event["content"].get("media") and (decision.get("state"), decision.get("reason")) == ("review", "unsupported_content"):
                verified.append((event, posting, text, links[0], seller_items))
                patrol_reviews.add(event_id)
            elif seller_items:
                failures.append({"reason": "seller_original_unverified", "source_message_ids": [event_id]})

        with self.store.transaction():
            for event, posting, text, link, seller_items in sorted(verified, key=lambda item: item[0]["occurred_at"]):
                event_id = event["event_id"]
                if self.get(event_id) is not None:
                    continue
                original = {key: event[key] for key in ("event_id", "message_id", "sender_id", "occurred_at", *coordinates)}
                original.update(merchant_id=merchant, text=text, short_link=link, state="candidate")
                if seller_items:
                    reasons = list(dict.fromkeys(reason for item in seller_items for reason in item.get("reasons", [])))
                    if event_id in patrol_reviews:
                        reasons.append("posting_compliance_needs_review")
                    if len(seller_items) > 1:
                        reasons.append("multiple_products_need_review")
                    original.update(batch_id=batch["id"], seller_items=seller_items,
                                    seller_status="needs_review" if reasons else "recognized", seller_reasons=reasons,
                                    seller_catalog={key: intake[key] for key in ("model", "catalog_sha256", "catalog_status") if key in intake})
                    failures.extend({"reason": reason, "source_message_ids": [event_id]} for reason in reasons)
                if not self._withhold_repeat(original, posting):
                    admitted.extend(self._admit(original))
            if admitted and (rules := getattr(self.trade, "group_rules", None)) and rules.routes:
                WeComGroupArrivals(self.trade).observe_batch(admitted)
        return failures

    def get(self, event_id):
        if self.trade.group_whitelist.managed and not self.test_route:
            return self.store.get(self.kind, event_id)
        coordinates = self._coordinates()
        original = self.store.get(self.kind, event_id) if coordinates else None
        if original and all(original.get(key) == value for key, value in coordinates.items()):
            return original
        return None

    def has_unprocessed_originals(self):
        coordinates = self._coordinates()
        return bool(coordinates and any(
            self._original(event, batch["id"], coordinates) is not None
            and len(extract_source_links(event["content"].get("text", ""))) == 1
            for batch in self.store.list("batch") if batch["group_id"] == coordinates["group_id"]
            and batch["state"] in ("waiting", "processing", "blocked") and self.trade.group_work_current(batch)
            for event in batch["events"]))

    def recheck(self, event_id, *, reader=None):
        self.evidence.recheck(event_id, reader=reader)
        return self._view(self.get(event_id))

    def revision(self, original):
        route = {"scope": self.store.scope, **{field: original[field]
                 for field in ("group_id", "account_id", "binding_id")}}
        versions = [(self.store.get(kind, original["event_id"]) or {}).get("_version", 0)
                    for kind in (self.evidence.read_kind, self.evidence.claim_kind,
                                 self.evidence.recommendation_kind, self.evidence.sale_kind)]
        return hashlib.sha256(encode([original["_version"], versions,
            self.trade.group_whitelist.epoch(route)]).encode("utf-8")).hexdigest()

    def public(self, original):
        return {**original, **self._view(original), "wecom_group_current": self.current(original)}

    def _view(self, original):
        view = self.evidence.view(original)
        read = self.store.get(self.evidence.read_kind, original["event_id"]) or {}
        snapshot = read.get("snapshot") or {}
        view.update(recheck_revision=self.revision(original), evidence_check={
            "read_at": read.get("read_at"), "source": snapshot.get("source"),
            "observed_at": snapshot.get("observed_at"), "error": read.get("error", "not_checked")})
        if original.get("seller_status") == "needs_review":
            state = "excluded" if view["recommendation"]["state"] == "excluded" else "unknown"
            view["recommendation"] = {**view["recommendation"], "state": state, "product_id": None,
                                      "reasons": list(dict.fromkeys([*original.get("seller_reasons", []),
                                                                    *view["recommendation"].get("reasons", [])]))}
        return view

    def list(self):
        if self.trade.group_whitelist.managed:
            with self.store.transaction():
                coordinates = self._coordinates() if self.test_route else None
                return sorted((self.public(post)
                               for post in self.store.list(self.kind)
                               if not self.test_route or coordinates and all(post.get(field) == value
                                                                           for field, value in coordinates.items())),
                              key=lambda post: (post["occurred_at"], post["event_id"]), reverse=True)
        coordinates = self._coordinates()
        if coordinates is None:
            return []
        with self.store.transaction():
            return sorted(({**post, **self._view(post)} for post in self.store.list(self.kind)
                           if all(post.get(key) == value for key, value in coordinates.items())),
                          key=lambda post: (post["occurred_at"], post["event_id"]), reverse=True)
