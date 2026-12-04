"""Evidence contract for the group tray and its 04/08 consumers.

Read `group_product_posts` via the existing scoped workbench state. Each row's
`event_id` addresses one immutable original; the authorization key is deployment
scope + account + binding + group, not the group name or link. `recommendation`
and `first_sale` are separate projections with source time, coverage and reasons.
Only `recommendable` (as of the stated observation) is a positive eligibility
result; only `confirmed` proves a sale and `no_evidence` requires full coverage.

Call `GroupProductPosts.recheck(event_id)` explicitly before consuming current
eligibility. It uses only the injected read-only reader, never the platform
inventory. The reader must echo the full key (including the original link,
native message ID and seller), attest one associated product, and supply its
source and integer observation time. `orders_complete` covers shipment history
and pending shipments for that association; `claims_complete` attests complete
verified same-scope claim coverage from the original through that observation.
Absent coverage is false. Orders supply `order_id`, `product_id`, `status` and
`occurred_at`. The existing authenticated WeCom intake independently supplies
positive quote evidence. Reads, rechecks and intake never mutate an order, send
a message or create a new original. No live reader is installed by default.
"""

from .contracts import IntegrationUnavailable
from .inbound import native_reply_text_matches
from .posting_compliance import CLAIM_TEXT, valid_id, wecom_event_id


class GroupProductEvidence:
    read_kind = "group_product_evidence_read"
    claim_kind = "group_product_claims"
    recommendation_kind = "group_product_recommendation"
    sale_kind = "group_product_first_sale"

    def __init__(self, posts, reader):
        self.posts = posts
        self.store = posts.store
        self.reader = reader
        self.test_inventory = bool(posts.trade.settings.group_test_inventory_file)
        if self.test_inventory:
            self.read_kind += "_test"
            self.recommendation_kind += "_test"
            self.sale_kind += "_test"

    def observe_claims(self, batch, member):
        handled = set()
        if not self.posts.handles(batch):
            return handled
        eligible = (member.get("approved") is True and member.get("member_role") in ("merchant", "buyer")
                    and member.get("membership_state") != "left" and valid_id(member.get("merchant_id")))
        coordinates = self.posts.batch_coordinates(batch)
        if coordinates is None:
            return handled
        with self.store.transaction():
            for event in batch["events"]:
                posting = event["content"].get("wecom_posting")
                if not isinstance(posting, dict) or posting.get("quote_status") != "linked" or event["content"].get("media"):
                    continue
                reply, target_message = posting.get("reply_text"), posting.get("quoted_message_id")
                if (not isinstance(reply, str) or len(reply) > 4096 or reply.strip() not in CLAIM_TEXT
                        or not self.posts._accepted(event, batch["id"], coordinates)):
                    continue
                handled.add(event["event_id"])
                if not eligible or not valid_id(target_message):
                    continue
                if any(posting.get("quoted_" + key, value) != value for key, value in coordinates.items()):
                    continue
                target_id = wecom_event_id(event["binding_id"], event["account_id"], event["group_id"], target_message)
                if target_id == event["event_id"] or posting.get("quoted_event_id", target_id) != target_id:
                    continue
                if self.test_inventory:
                    source = self.store.event_record(target_id)
                    original_text = source["payload"].get("content", {}).get("text", "") if source else ""
                    if not native_reply_text_matches(event["content"].get("text", ""), reply, original_text):
                        handled.discard(event["event_id"])
                        continue
                claim = {"kind": "claim", "source": "wecom_native_quote", "event_id": event["event_id"],
                         "message_id": event["message_id"], "occurred_at": event["occurred_at"],
                         "buyer_id": member["merchant_id"], "sender_id": event["sender_id"], "reply": reply.strip()}
                if "quoted_sender_id" in posting:
                    if not valid_id(posting["quoted_sender_id"]):
                        continue
                    claim["quoted_sender_id"] = posting["quoted_sender_id"]
                original = self.posts.get(target_id)
                if original and not self.posts.current(original):
                    continue
                row = self.store.get(self.claim_kind, target_id) or {}
                pending = row.get("pending", {})
                by_buyer = row.get("by_buyer", {})
                if original is None:
                    if claim["event_id"] in pending:
                        continue
                    pending[claim["event_id"]] = claim
                else:
                    if not self._claim_matches(original, claim):
                        continue
                    buyer_id = claim["buyer_id"]
                    previous = by_buyer.get(buyer_id)
                    if previous and self._claim_order(previous) <= self._claim_order(claim):
                        continue
                    by_buyer[buyer_id] = claim
                self.store.put(self.claim_kind, target_id, {"by_buyer": by_buyer, "pending": pending})
                if original:
                    self.update(original)
        return handled

    def test_claim_gaps(self, originals):
        return self.claim_gaps(originals, self.posts._coordinates())

    def claim_gaps(self, originals, coordinates):
        """Check local accepted claims before their normal recognition batch is due."""
        if not originals or not coordinates:
            return set()
        targets = {post["message_id"]: post for post in originals}
        gaps = set()
        for batch in self.store.list("batch"):
            if batch["group_id"] != coordinates["group_id"] or not self.posts.trade.group_work_current(batch):
                continue
            for event in batch["events"]:
                content = event.get("content", {})
                quote = content.get("wecom_posting")
                reply_text = quote.get("reply_text") if isinstance(quote, dict) else None
                if (content.get("text", "").strip() not in CLAIM_TEXT
                        and (not isinstance(reply_text, str) or reply_text.strip() not in CLAIM_TEXT)):
                    continue
                if (content.get("media")
                        or not self.posts._accepted(event, batch["id"], coordinates)):
                    continue
                status = quote.get("quote_status") if isinstance(quote, dict) else None
                if status == "none" and "quoted_message_id" not in quote and "reply_text" not in quote:
                    continue
                if status != "linked" or not valid_id(quote.get("quoted_message_id")):
                    gaps.update(post["event_id"] for post in originals if post["occurred_at"] <= event["occurred_at"]
                                and post["sender_id"] != event["sender_id"])
                    continue
                target = targets.get(quote["quoted_message_id"])
                if (not target or target["occurred_at"] > event["occurred_at"] or target["sender_id"] == event["sender_id"]
                        or quote.get("quoted_event_id", target["event_id"]) != target["event_id"]
                        or quote.get("quoted_sender_id", target["sender_id"]) != target["sender_id"]
                        or any(quote.get("quoted_" + field, value) != value for field, value in coordinates.items())):
                    continue
                if not native_reply_text_matches(content.get("text", ""), reply_text, target["text"]):
                    gaps.add(target["event_id"])
                    continue
                try:
                    member = self.posts.trade._resolve(event["sender_id"], event["group_id"])
                except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
                    gaps.add(target["event_id"])
                else:
                    handled = self.observe_claims({**batch, "events": [event]}, member)
                    if not handled or not member.get("member_role"):
                        gaps.add(target["event_id"])
        return gaps

    @staticmethod
    def _claim_matches(original, claim):
        return (claim["buyer_id"] != original["merchant_id"] and claim["sender_id"] != original["sender_id"]
                and claim.get("quoted_sender_id", original["sender_id"]) == original["sender_id"]
                and original["occurred_at"] <= claim["occurred_at"])

    @staticmethod
    def _claim_order(claim):
        return claim["occurred_at"], claim["event_id"]

    def key(self, original):
        return {"scope": self.store.scope, **{field: original[field] for field in (
            "group_id", "account_id", "binding_id", "event_id", "message_id", "merchant_id", "short_link")}}

    def _snapshot(self, raw, key, original):
        if (not isinstance(raw, dict) or raw.get("key") != key or not valid_id(raw.get("source"))
                or not valid_id(raw.get("product_id"))):
            return None, "association_unverified"
        observed = raw.get("observed_at")
        if type(observed) is not int or not original["occurred_at"] <= observed <= self.posts.trade.clock() + 5:
            return None, "observation_time_unverified"
        orders = raw.get("orders", [])
        if not isinstance(orders, list):
            return None, "orders_unverified"
        normalized = {}
        for order in orders:
            if (not isinstance(order, dict) or not valid_id(order.get("order_id")) or order.get("order_id") in normalized
                    or order.get("product_id") != raw["product_id"]
                    or order.get("status") not in ("pending_shipment", "shipped", "cancelled", "refunded")
                    or type(order.get("occurred_at")) is not int
                    or not original["occurred_at"] <= order["occurred_at"] <= observed):
                return None, "orders_unverified"
            normalized[order["order_id"]] = {field: order[field] for field in ("order_id", "status", "occurred_at")}
        availability = raw.get("availability")
        original_status = raw.get("original_status")
        return {"source": raw["source"], "observed_at": observed, "product_id": raw["product_id"],
                "orders": [normalized[order_id] for order_id in sorted(normalized)],
                "availability": availability if availability in ("sellable", "off_shelf", "unavailable") else None,
                "original_status": original_status if original_status in ("active", "withdrawn") else None,
                "orders_complete": raw.get("orders_complete") is True and "orders" in raw,
                "claims_complete": raw.get("claims_complete") is True}, None

    def recheck(self, event_id, *, reader=None):
        original = self.posts.get(event_id)
        if original is None:
            raise KeyError(event_id)
        if not self.posts.current(original):
            return self.view(original)
        coordinates = {field: original[field] for field in ("group_id", "account_id", "binding_id")}
        route = {"scope": self.store.scope, **coordinates}
        epoch = self.posts.trade.group_whitelist.epoch(route)
        claim_gap = event_id in self.claim_gaps([original], coordinates)
        key = self.key(original)
        snapshot, error = None, "reader_unavailable"
        reader = self.reader if reader is None else reader
        if reader is not None:
            try:
                raw = reader(dict(key))
            except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError, KeyError):
                pass
            else:
                snapshot, error = self._snapshot(raw, key, original)
        with self.store.transaction():
            current = self.posts.get(event_id)
            if current is None:
                raise KeyError(event_id)
            if (current["_version"] != original["_version"] or self.key(current) != key
                    or not self.posts.current(current) or self.posts.trade.group_whitelist.epoch(route) != epoch):
                row = self.store.get(self.read_kind, event_id) or {}
                self.store.put(self.read_kind, event_id, {**row, "read_at": self.posts.trade.clock(),
                    "error": "wecom_group_not_active" if not self.posts.current(current) else "association_unverified"})
                self.update(current)
                return self.view(current)
            claim_gap = event_id in self.claim_gaps([current], coordinates) or claim_gap
            row = self.store.get(self.read_kind, event_id) or {}
            prior = row.get("snapshot") or {}
            blocks = row.get("blocks", {})
            shipment = row.get("shipment")
            if snapshot is not None and prior:
                if snapshot["product_id"] != prior["product_id"]:
                    snapshot, error = None, "association_unverified"
                elif snapshot["observed_at"] < prior["observed_at"]:
                    snapshot, error = None, "stale_observation"
                elif snapshot["observed_at"] == prior["observed_at"] and snapshot != prior:
                    snapshot, error = None, "conflicting_observation"
            if snapshot is not None:
                provenance = {field: snapshot[field] for field in ("source", "product_id", "observed_at")}
                if snapshot["original_status"] == "withdrawn":
                    blocks.setdefault("withdrawn", {"kind": "withdrawn", **provenance})
                for order in snapshot["orders"]:
                    fact = {**provenance, "order_id": order["order_id"], "occurred_at": order["occurred_at"]}
                    if order["status"] == "pending_shipment":
                        blocks.setdefault("pending_shipment", {"kind": "pending_shipment", **fact})
                    if order["status"] == "shipped" and (shipment is None or (order["occurred_at"], order["order_id"])
                            < (shipment["occurred_at"], shipment["order_id"])):
                        shipment = {"kind": "shipment", **fact}
            self.store.put(self.read_kind, event_id, {"snapshot": snapshot or prior, "error": error,
                "blocks": blocks, "shipment": shipment, "read_at": self.posts.trade.clock(), "local_claim_gap": claim_gap})
            self.update(original)
            return self.view(original)

    def _put(self, kind, event_id, body):
        previous = self.store.get(kind, event_id)
        if previous is None or any(previous.get(key) != value for key, value in body.items()):
            self.store.put(kind, event_id, body)

    def _states(self, original):
        event_id = original["event_id"]
        row = self.store.get(self.read_kind, event_id) or {}
        snapshot = {} if row.get("error") else row.get("snapshot", {})
        orders = snapshot.get("orders", [])
        shipment = row.get("shipment")
        has_refund_gap = any(order["status"] == "refunded" and (not shipment or order["order_id"] != shipment["order_id"])
                             for order in orders)
        orders_complete = snapshot.get("orders_complete", False) and not has_refund_gap
        claims_complete = snapshot.get("claims_complete", False) and not row.get("local_claim_gap")
        coverage = {"orders_complete": orders_complete, "claims_complete": claims_complete,
                    "source": snapshot.get("source"), "observed_at": snapshot.get("observed_at")}
        if self.test_inventory:
            coverage["data_domain"] = "sample"
        gaps = []
        if not snapshot:
            gaps.append(row.get("error") or "not_checked")
        if not orders_complete:
            gaps.append("shipment_history_uncovered" if has_refund_gap else "orders_uncovered")
        if not claims_complete:
            gaps.append("claims_uncovered")
        if row.get("local_claim_gap"):
            gaps.append("accepted_claim_pending")
        claims = self.store.get(self.claim_kind, event_id) or {}
        candidates = (*claims.get("by_buyer", {}).values(), *claims.get("pending", {}).values())
        claim = min((fact for fact in candidates if self._claim_matches(original, fact)), key=self._claim_order, default=None)
        sales = sorted((fact for fact in (shipment, claim) if fact), key=lambda fact: (fact["occurred_at"], fact["kind"]))
        blocks = list(row.get("blocks", {}).values())
        availability = snapshot.get("availability")
        if availability in ("off_shelf", "unavailable"):
            blocks.append({"kind": availability, **{field: snapshot[field] for field in ("source", "product_id", "observed_at")}})
        reasons = [fact["kind"] for fact in (*blocks, *sales)] + gaps
        if not snapshot.get("original_status"):
            reasons.append("original_status_unverified")
        if not availability:
            reasons.append("availability_unverified")
        if "pending_shipment" not in row.get("blocks", {}) and any(order["status"] == "cancelled" for order in orders):
            reasons.append("cancellation_not_rechecked")
        state = "excluded" if blocks or sales else "unknown" if reasons else "recommendable"
        recommendation = {"state": state, "reasons": reasons, "coverage": coverage, "evidence": [*blocks, *sales],
                          "product_id": snapshot.get("product_id")}
        sale = {"state": "confirmed" if shipment else "claimed" if claim else "unknown" if gaps else "no_evidence",
                "reasons": gaps, "coverage": coverage, "evidence": sales, "first": shipment or claim}
        return recommendation, sale

    def update(self, original):
        recommendation, sale = self._states(original)
        self._put(self.recommendation_kind, original["event_id"], recommendation)
        self._put(self.sale_kind, original["event_id"], sale)

    def view(self, original):
        recommendation = self.store.get(self.recommendation_kind, original["event_id"])
        sale = self.store.get(self.sale_kind, original["event_id"])
        if recommendation is None or sale is None:
            recommendation, sale = self._states(original)
        if not self.posts.current(original):
            recommendation = {**recommendation, "state": "excluded",
                              "reasons": ["wecom_group_not_active", *recommendation["reasons"]]}
        metadata = {"id", "_version", "created_at", "updated_at"}
        return {role: {key: value for key, value in item.items() if key not in metadata}
                for role, item in (("recommendation", recommendation), ("first_sale", sale))}
