"""Source-bound WeCom product candidates, independent of inventory and delivery."""

from .inbound import extract_source_links, select_source_references, source_message_evidence
from .posting_compliance import valid_id, wecom_event_id


class GroupProductPosts:
    kind = "group_product_post"

    def __init__(self, trade):
        self.trade = trade
        self.store = trade.store

    def _coordinates(self):
        settings = self.trade.settings
        group, account, binding = settings.posting_group_id, settings.posting_account_id, settings.posting_binding_id
        if (not settings.sandbox_enabled and all(valid_id(value) for value in (group, account, binding))
                and group.startswith("R:") and len(group) > 2):
            return {"group_id": group, "account_id": account, "binding_id": binding}
        return None

    def handles(self, batch):
        coordinates = self._coordinates()
        return coordinates is not None and batch["group_id"] == coordinates["group_id"]

    def _original(self, event, batch_id, coordinates):
        if (event.get("scope") != self.store.scope or any(event.get(key) != value for key, value in coordinates.items())
                or event.get("type") != "wechat.message" or event.get("direction") != "in"
                or event.get("conversation_id") != coordinates["group_id"]
                or not valid_id(event.get("sender_id")) or event["sender_id"] == coordinates["account_id"]
                or type(event.get("occurred_at")) is not int or not 0 < event["occurred_at"] <= self.trade.clock() + 5
                or not valid_id(event.get("message_id"))
                or event["event_id"] != wecom_event_id(event["binding_id"], event["account_id"],
                                                       event["group_id"], event["message_id"])):
            return None
        source = self.store.event_record(event["event_id"])
        if (not source or source["result"].get("accepted") is not True
                or source["result"].get("batch_id") != batch_id or source["payload"] != event):
            return None
        content = source["payload"]["content"]
        posting = content.get("wecom_posting", {"quote_status": "none"})
        if (content.get("media") or not isinstance(posting, dict) or posting.get("quote_status") != "none"
                or "quoted_message_id" in posting or "reply_text" in posting):
            return None
        return posting

    def _confirmed_repeat(self, original, merchant, posting):
        target = posting.get("confirmed_duplicate_of_message_id")
        if not valid_id(target) or target == original["message_id"]:
            return False
        target_id = wecom_event_id(original["binding_id"], original["account_id"], original["group_id"], target)
        prior = self.store.get(self.kind, target_id)
        return (prior is not None and prior["merchant_id"] == merchant
                and prior["occurred_at"] <= original["occurred_at"])

    def collect(self, batch, member):
        coordinates = self._coordinates()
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
                links, message_ids = select_source_references(intent, sources, allow_fallback=len(sells) == len(events) == 1)
            except ValueError:
                continue
            for event_id in message_ids:
                mapped.setdefault(event_id, []).append((links, message_ids, intent.get("product_ids", [])))

        verified = []
        with self.store.transaction():
            for event_id, event in events.items():
                mappings = mapped.get(event_id, [])
                if len(mappings) != 1:
                    continue
                links, message_ids, products = mappings[0]
                text = event["content"].get("text", "")
                if (len(message_ids) != 1 or len(links) != 1 or extract_source_links(text) != links
                        or not isinstance(products, list) or len(products) > 1):
                    continue
                posting = self._original(event, batch["id"], coordinates)
                if posting is not None:
                    verified.append((event, posting, text, links[0]))

            for event, posting, text, link in sorted(verified, key=lambda item: item[0]["occurred_at"]):
                event_id = event["event_id"]
                if self.store.get(self.kind, event_id) or self._confirmed_repeat(event, merchant, posting):
                    continue
                original = {key: event[key] for key in ("event_id", "message_id", "sender_id", "occurred_at", *coordinates)}
                self.store.put(self.kind, event_id, {**original, "merchant_id": merchant, "text": text, "short_link": link,
                                                    "state": "candidate"})

    def list(self):
        coordinates = self._coordinates()
        if coordinates is None:
            return []
        return sorted((post for post in self.store.list(self.kind)
                       if all(post.get(key) == value for key, value in coordinates.items())),
                      key=lambda post: (post["occurred_at"], post["event_id"]), reverse=True)
