"""Source-bound WeCom product candidates, independent of inventory and delivery."""

import re
from itertools import batched

from .group_product_evidence import GroupProductEvidence
from .inbound import extract_source_links, select_source_references, source_message_evidence
from .posting_compliance import valid_id, wecom_event_id
from .wecom_group_arrivals import WeComGroupArrivals


def product_slots(text):
    """Split one product message by its ``#小程序://`` anchors; one link is one slot."""
    if not isinstance(text, str):
        raise ValueError("source message text must be a string")
    links = extract_source_links(text)
    if not links:
        return [{"index": 1, "text": text, "link": ""}]
    slots = []
    position = 0
    for index, link in enumerate(links, start=1):
        match = re.search(re.escape(link), text[position:])
        if match is None:
            raise ValueError("source link is missing from the original text")
        end = position + match.end() if index < len(links) else len(text)
        segment = text[position:end]
        if len(links) > 1:
            segment = segment.strip()
        if not segment.strip():
            raise ValueError("product slot is empty or cannot be attributed")
        slots.append({"index": index, "text": segment, "link": link})
        if index < len(links):
            position += match.end()
    return slots


def slot_identity(event_id, slots, slot):
    return event_id if len(slots) == 1 else f"{event_id}:slot-{slot['index']}"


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
            if route and self._managed_enabled(route) and whitelist.permit(route):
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

    def _managed_enabled(self, route):
        return (self.test_route is not None or self.evidence.reader is not None
                or self.trade.settings.posting_compliance_enabled
                or self.trade.sale_configuration.effective(route)["enabled"])

    def batch_coordinates(self, batch):
        if not self.trade.group_whitelist.managed:
            return self._coordinates()
        if not batch.get("wecom_epoch") or not self.trade.group_work_current(batch):
            return None
        event = batch["events"][0]
        return self._coordinates({field: event.get(field) for field in ("scope", "group_id", "account_id", "binding_id")})

    def current(self, original):
        if not self.trade.group_whitelist.managed:
            return True
        if self.trade.group_whitelist.native and (type(original.get("occurred_at")) not in (int, float)
                                                 or original["occurred_at"] <= self.trade.native_started_at):
            return False
        source = self.store.event_record(original.get("source_event_id", original["event_id"]))
        return bool(source and self.trade.wecom_source_current(source["payload"])
                    and (not self.trade.group_whitelist.native or self.trade._wecom_approved(source["payload"])))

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
        return self.original_posting(event)

    @staticmethod
    def original_posting(event):
        content = event["content"]
        posting = content.get("wecom_posting", {"quote_status": "none"})
        if (content.get("media") or not isinstance(posting, dict) or posting.get("quote_status") != "none"
                or "quoted_message_id" in posting or "reply_text" in posting):
            return None
        return posting

    def _withhold_repeat(self, original, posting):
        target = posting.get("confirmed_duplicate_of_message_id")
        if not valid_id(target) or target == original["message_id"]:
            return False
        target_id = wecom_event_id(original["binding_id"], original["account_id"], original["group_id"], target)
        prior = self.get(target_id)
        if prior is None:
            prior = min((item for item in self.store.list(self.kind)
                         if item.get("source_event_id", item["event_id"]) == target_id),
                        key=lambda item: item["occurred_at"], default=None)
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

    @staticmethod
    def _merge_mappings(mappings, text):
        text_links = extract_source_links(text)
        if len(mappings) == 1:
            links, _message_ids, products = mappings[0]
            if links != text_links or not isinstance(products, list):
                raise ValueError("product link mapping does not match the original text")
            if products and len(products) != len(links):
                raise ValueError("product count does not match the original links")
            return list(links), list(products)
        link_products = {}
        for links, _message_ids, products in mappings:
            if not isinstance(products, list) or products and len(products) != len(links):
                raise ValueError("product count does not match the original links")
            for index, link in enumerate(links):
                if link not in text_links or link in link_products:
                    raise ValueError("product link mapping does not match the original text")
                link_products[link] = products[index] if products else None
        if set(link_products) != set(text_links):
            raise ValueError("product link mapping does not match the original text")
        ordered = [link_products[link] for link in text_links]
        if any(item is None for item in ordered):
            if not all(item is None for item in ordered):
                raise ValueError("product count does not match the original links")
            ordered = []
        return list(text_links), ordered

    def collect(self, batch, member, *, defer_arrivals=False):
        coordinates = self.batch_coordinates(batch)
        merchant = member["merchant_id"]
        if (not coordinates or batch["group_id"] != coordinates["group_id"] or batch.get("corrected_by")
                or member.get("member_role") != "merchant" or member.get("membership_state") == "left"
                or not valid_id(merchant)):
            return
        events = {event["event_id"]: event for event in batch["events"]}
        sources = source_message_evidence([{"message_id": event_id, "text": event["content"].get("text", "")}
                                           for event_id, event in events.items()])
        sells = [intent for intent in batch["recognition"]["intents"]
                 if isinstance(intent, dict) and intent.get("intent") == "sell"]
        mapped = {}
        for intent in sells:
            try:
                links, message_ids = select_source_references(intent, sources,
                    allow_fallback=len(sells) == len(events) == 1, allow_no_link=True)
            except ValueError:
                continue
            for event_id in message_ids:
                mapped.setdefault(event_id, []).append((links, message_ids, intent.get("product_ids", [])))

        verified = []
        admitted = []
        for event_id, event in events.items():
            mappings = mapped.get(event_id, [])
            if self.trade.message_supplies.enabled:
                mappings = [mapping for index, mapping in enumerate(mappings) if mapping not in mappings[:index]]
            if not mappings or any(len(message_ids) != 1 for _, message_ids, _ in mappings):
                continue
            text = event["content"].get("text", "")
            try:
                links, products = self._merge_mappings(mappings, text)
            except ValueError as error:
                self.trade._issue("batch", batch["id"], "product_slot_parse_review",
                                  f"商品段与原文链接映射无法核对：{error}", batch)
                continue
            posting = self._original(event, batch["id"], coordinates)
            if posting is None:
                continue
            decision = self.trade.posting.check_for_intake(event)
            if decision is None or (decision.get("state"), decision.get("category")) == ("allowed", "publication"):
                try:
                    slots = product_slots(text)
                except ValueError:
                    self.trade._issue("batch", batch["id"], "product_slot_parse_review",
                                      "商品段切分无法核对，请人工确认原帖", batch)
                    continue
                if len(products) not in (0, len(slots)):
                    self.trade._issue("batch", batch["id"], "product_slot_parse_review",
                                      "商品段与识别出的商品数量不一致，请人工确认原帖", batch)
                    continue
                verified.append((event, posting, slots, products))

        with self.trade._catalog_transaction(native_event=verified[0][0] if verified else None):
            for event, posting, slots, products in sorted(verified, key=lambda item: item[0]["occurred_at"]):
                event_id = event["event_id"]
                for slot in slots:
                    identity = slot_identity(event_id, slots, slot)
                    if self.get(identity) is not None:
                        continue
                    original = {key: event[key] for key in ("message_id", "sender_id", "occurred_at", *coordinates)}
                    original.update(event_id=identity, source_event_id=event_id, slot_index=slot["index"],
                                    slot_count=len(slots), merchant_id=merchant, text=slot["text"],
                                    short_link=slot["link"], state="candidate",
                                    product_ids=[products[slot["index"] - 1]] if products else [])
                    activation = batch.get("sale_activations", {}).get(event_id)
                    if activation:
                        self.trade.sale_announcements.capture(original, event, activation)
                    if not self._withhold_repeat(original, posting):
                        admitted.extend(self._admit(original))
            if not defer_arrivals and admitted and (rules := getattr(self.trade, "group_rules", None)) and rules.routes:
                WeComGroupArrivals(self.trade).observe_batch(admitted)
        return admitted

    def get(self, event_id):
        if self.trade.group_whitelist.managed and not self.test_route:
            return self.store.get(self.kind, event_id)
        coordinates = self._coordinates()
        original = self.store.get(self.kind, event_id) if coordinates else None
        if original and all(original.get(key) == value for key, value in coordinates.items()):
            return original
        return None

    def seller_sources_verified(self, batch):
        # Seller recognition cites whole events. A multi-link event is stored
        # only under its individual slot IDs, and every slot must be present.
        events = {event["event_id"]: event for event in batch["events"]}
        required = {source for intent in batch["recognition"]["intents"] if intent.get("intent") == "sell"
                    for source in intent.get("source_message_ids", [])}
        for source in required:
            event = events.get(source)
            if not event:
                return False
            for identity in self._slot_identities(event):
                post = self.get(identity)
                if (not post or post.get("source_event_id", post["event_id"]) != source
                        or post["merchant_id"] != batch["merchant_id"] or post["sender_id"] != event["sender_id"]
                        or post["message_id"] != event.get("message_id")):
                    return False
        return True

    def has_unprocessed_originals(self):
        coordinates = self._coordinates()
        return bool(coordinates and any(
            self._original(event, batch["id"], coordinates) is not None
            and any(self.get(identity) is None for identity in self._slot_identities(event))
            for batch in self.store.list("batch") if batch["group_id"] == coordinates["group_id"]
            and batch["state"] in ("waiting", "processing", "blocked") and self.trade.group_work_current(batch)
            for event in batch["events"]))

    def _slot_identities(self, event):
        try:
            slots = product_slots(event["content"].get("text", ""))
        except ValueError:
            return [event["event_id"]]
        return [slot_identity(event["event_id"], slots, slot) for slot in slots]

    def maintain(self):
        """Refresh candidate supply-check annotations without any outbound."""
        checker = getattr(self.trade.backend, "supply_check", None)
        if checker is None or not self.trade.group_whitelist.managed:
            return
        for post in self.store.list(self.kind):
            if (post.get("state") != "candidate" or post.get("next_check_at", 0) > self.trade.clock()
                    or not self.current(post)):
                continue
            try:
                result = checker(post)
            except Exception as error:
                result = {"status": "checking", "source": "supply_check",
                          "checked_at": self.trade.clock(), "reason": type(error).__name__,
                          "doris_uid": None, "products": []}
            with self.trade._catalog_transaction(native_event={**post, "scope": self.store.scope}):
                current = self.store.get(self.kind, post["event_id"])
                if not current or current["_version"] != post["_version"] or not self.current(current):
                    continue
                retry = result.get("status") in {"waiting_listing", "checking"}
                retry_delay = 300 if result.get("status") == "no_bridge" else 60
                self.store.put(self.kind, post["event_id"], {
                    **post, "supply_check": result,
                    "next_check_at": self.trade.clock() + retry_delay if retry or result.get("status") == "no_bridge" else 0,
                }, expected_version=post.get("_version", 0))

    def recheck(self, event_id, *, reader=None):
        return self.evidence.recheck(event_id, reader=reader)

    def _native_list(self):
        with self.trade.group_whitelist.catalog_context():
            coordinates = self._coordinates() if self.test_route else None
            groups = {}
            for post in self.store.list(self.kind):
                if self.test_route and (not coordinates or any(post.get(key) != value for key, value in coordinates.items())):
                    continue
                route = post["account_id"], post["binding_id"], post["group_id"]
                groups.setdefault(route, []).append(post)
            rows = []
            for posts in groups.values():
                latest = max(post["occurred_at"] for post in posts)
                route = {key: posts[0][key] for key in ("account_id", "binding_id", "group_id")}
                route["scope"] = self.store.scope
                occurred = latest if latest > self.trade.native_started_at else None
                with self.trade.posting.roster.membership_context(route, occurred):
                    for chunk in batched(posts, 64):
                        with self.store.transaction():
                            rows.extend({**post, **self.evidence.view(post, include_current=True)} for post in chunk)
        return sorted(rows, key=lambda post: (post["occurred_at"], post["event_id"]), reverse=True)

    def list(self):
        if self.trade.group_whitelist.native:
            return self._native_list()
        if self.trade.group_whitelist.managed:
            with self.trade._catalog_transaction():
                coordinates = self._coordinates() if self.test_route else None
                return sorted(({**post, **self.evidence.view(post, include_current=True)}
                               for post in self.store.list(self.kind)
                               if not self.test_route or coordinates and all(post.get(field) == value
                                                                           for field, value in coordinates.items())),
                              key=lambda post: (post["occurred_at"], post["event_id"]), reverse=True)
        coordinates = self._coordinates()
        if coordinates is None:
            return []
        with self.trade._catalog_transaction():
            return sorted(({**post, **self.evidence.view(post)} for post in self.store.list(self.kind)
                           if all(post.get(key) == value for key, value in coordinates.items())),
                          key=lambda post: (post["occurred_at"], post["event_id"]), reverse=True)
