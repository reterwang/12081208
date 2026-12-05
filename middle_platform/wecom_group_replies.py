"""First-result orchestration for current WeCom purchase sources only."""

from .posting_compliance import CLAIM_TEXT, valid_id
from .wecom_group_channel import MATCHED_PURPOSE, PURPOSE, TRANSPORT, ScrmWeComGroupChannel
from .wecom_group_outbound import WeComGroupOutbound, outbound_key
from .wecom_group_rules import _coordinates, route_key


class WeComGroupReplies:
    kind = "wecom_group_purchase_first_reply"

    def __init__(self, trade, channel):
        self.trade, self.store = trade, trade.store
        source_current = trade.wecom_source_current if trade.group_whitelist.managed else None
        self.outbound = WeComGroupOutbound(trade.store, trade.clock, channel, source_current)

    @property
    def rules(self):
        return self.trade.group_rules

    def decision_gate(self, row, *, state=None):
        route = _coordinates(row)
        window = self.rules.automatic_window(route, "purchase_lookup")
        settings = self.rules._settings(route_key(route))
        gate = {"in_window": window["in_window"], "activation_id": window.get("activation_id"),
                "work_start": settings["work_start"], "work_end": settings["work_end"],
                "enabled": self.trade.settings.send_enabled is True and self._workbench_allowed(row),
                "offline": self.outbound.channel is not None}
        if type(self.outbound.channel) is ScrmWeComGroupChannel:
            purpose = MATCHED_PURPOSE if state == "matched" else PURPOSE
            proof = self.outbound.channel.capabilities(route, purpose) if gate["enabled"] else {}
            gate.update(offline=False, transport=TRANSPORT, channel_ready=proof.get("purposes") == [purpose],
                channel_reason=proof.get("reason", "native_quote_purpose_not_supported"), contract=proof.get("contract"))
        return gate

    def _workbench_allowed(self, row):
        control = self.trade.workbench_control
        if control is None:
            return True
        demand = self.store.get("demand", row["demand_id"])
        return bool(demand and control.group_allowed(row["group_id"]) and control.demand_group(demand) == row["group_id"])

    def snapshot(self, row):
        plan = self.store.get(self.kind, row["event_id"])
        if not plan or plan["route"] != _coordinates(row):
            return None
        actions = []
        planned = {item["id"]: item for item in plan.get("actions", [])}
        for key in plan["action_keys"]:
            action = self.store.get(self.outbound.kind, key)
            if action is None and key in planned:
                action = {**planned[key], "route": plan["route"], "status": "not_sent", "reason": "plan_not_completed"}
            if action and action["route"] == plan["route"]:
                actions.append({field: action[field] for field in ("id", "status", "reason", "target_event_id",
                    "product_id", "operation", "mention_member_ids", "quoted_message_id", "reserved_at",
                    "attempted_at", "receipt_id", "purpose", "transport", "contract", "quote", "text", "reply_text",
                    "decision", "receiver_visible", "purchase_event_id", "buyer_id", "merchant_id") if field in action})
        statuses = {action["status"] for action in actions}
        reasons = {action["reason"] for action in actions}
        if len(actions) < len(plan["action_keys"]):
            statuses.add("not_sent")
            reasons.add("plan_not_completed")
        return {"status": next(iter(statuses)) if len(statuses) == 1 else "mixed" if statuses else "not_sent",
                "reason": next(iter(reasons)) if len(reasons) == 1 else "see_action_results" if reasons else plan["reason"],
                "at": plan["created_at"], "actions": actions}

    def run(self):
        if not self.rules.routes:
            return
        for row in self.store.list(self.rules.decision_kind):
            if row["state"] not in ("matched", "empty") or "first_reply_gate" not in row:
                continue
            self._start(row["event_id"])

    def _start(self, event_id):
        prior = self.store.get(self.kind, event_id)
        if prior is not None:
            for key in prior["action_keys"]:
                self.outbound.reconcile(key)
            return
        with self.store.transaction():
            if self.store.get(self.kind, event_id):
                return
            row = self.store.get(self.rules.decision_kind, event_id)
            if row["state"] not in ("matched", "empty"):
                return
            route = _coordinates(row)
            if self.rules.routes.get(route_key(route)) != route:
                return
            gate = row["first_reply_gate"]
            reason = self._decision_reason(gate)
            destinations = {}
            if not reason:
                if row["state"] == "empty":
                    destinations[None] = event_id
                else:
                    reason = self._gate(row)
                    state, _, matches = self.rules._lookup(row, row["filters"], row["quantity"]) if not reason else (None, None, [])
                    reason = reason or self._gate(row)
                    if not reason and state != "matched":
                        reason = "lookup_result_changed"
                    ordered = sorted(matches if not reason else [], key=lambda post: (post["occurred_at"], post["event_id"]), reverse=True)
                    for post in ordered:
                        destinations.setdefault(post["product_id"], post["event_id"])
                        if len(destinations) == 3:
                            break
            actions = [(outbound_key(self.kind, route_key(route), event_id, product_id, target), product_id, target)
                       for product_id, target in destinations.items()]
            planned = []
            for key, product_id, target in actions:
                accepted = self.store.event_record(target)
                source = accepted["payload"] if accepted else None
                planned.append({"id": key, "purchase_event_id": event_id, "buyer_id": row["sender_id"],
                    "merchant_id": row["merchant_id"], "product_id": product_id, "target_event_id": target,
                    "text": gate["text"], "reply_text": gate.get("reply_text"),
                    "operation": "native_mention_and_quote" if product_id is not None else "native_quote",
                    **({"purpose": MATCHED_PURPOSE if product_id is not None else PURPOSE,
                        "transport": TRANSPORT, "contract": gate.get("contract"), "receiver_visible": False}
                        if type(self.outbound.channel) is ScrmWeComGroupChannel else {}),
                    **({"quote": {**{field: source[field] for field in ("event_id", "message_id", "sender_id")},
                        "text": source["content"].get("text")}} if source else {})})
            self.store.put(self.kind, event_id, {"route": route, "decision": row["state"], "actions": planned,
                "action_keys": [key for key, _, _ in actions], "reason": reason or "native_target_unverified"},
                expected_version=0)
        for key, product_id, target in actions:
            identity = {"route": route, "purchase_event_id": event_id,
                "target_event_id": target, "product_id": product_id, "reply_text": gate.get("reply_text"),
                "buyer_id": row["sender_id"], "merchant_id": row["merchant_id"]}
            initial_reason = None
            if type(self.outbound.channel) is ScrmWeComGroupChannel:
                accepted = self.store.event_record(target)
                source = accepted["payload"] if accepted else None
                if source:
                    action = {"action_key": key, "route": route, "operation": "native_quote", "mention_member_ids": [],
                        "quote": {**{field: source[field] for field in ("event_id", "message_id", "sender_id")},
                                  "text": source["content"].get("text")},
                        "text": gate["text"], "purpose": PURPOSE, "decision": self._native_decision(row),
                        "contract": gate.get("contract")}
                    if row["state"] == "matched":
                        action, initial_reason = self._prepare(row, key, product_id, target)
                    if action:
                        identity.update(action=action, quote=action["quote"], text=action["text"], purpose=action["purpose"],
                            decision=action["decision"], contract=action["contract"], transport=TRANSPORT,
                            operation=action["operation"], mention_member_ids=action["mention_member_ids"],
                            quoted_message_id=action["quote"]["message_id"], receiver_visible=False)
            self.outbound.attempt(key, identity,
                lambda: (None, initial_reason) if initial_reason else self._prepare(row, key, product_id, target))

    @staticmethod
    def _native_decision(row):
        effective = row["first_reply_gate"]["reply_text"]
        return {"kind": row["state"], "purchase_event_id": row["event_id"],
            "condition_version": row["condition_version"], "settings_version": row["lookup_wait"]["settings_version"],
            "reply_text_version": {"group": effective["group_version"], "global": effective["global_version"]}}

    @staticmethod
    def _decision_reason(gate):
        if gate["in_window"] is not True:
            return "silent_at_decision"
        if not gate["activation_id"]:
            return "activation_unverified_at_decision"
        if gate["enabled"] is not True:
            return "automatic_disabled_at_decision"
        if "channel_ready" in gate and gate["channel_ready"] is not True:
            return gate["channel_reason"]
        if gate.get("channel_ready", gate["offline"]) is not True:
            return "offline_channel_unavailable_at_decision"
        return None

    def _gate(self, expected):
        verdict = self.rules.before_send(expected["event_id"])
        current = verdict.get("record")
        if not current or verdict["state"] != expected["state"]:
            return verdict["reason"]
        window = verdict["window"]
        if window.get("activation_id") != expected["first_reply_gate"]["activation_id"]:
            return "activation_changed"
        if not window["in_window"]:
            return "silent_at_attempt"
        if not verdict["allowed"] or current["_version"] != expected["_version"]:
            return "decision_changed"
        if self.trade.settings.send_enabled is not True or not self._workbench_allowed(expected):
            return "automatic_paused_or_disabled"
        if expected["first_reply_gate"].get("reply_text") != self.rules.effective_reply_text(_coordinates(expected), expected["state"]):
            return "first_reply_text_changed"
        return None

    @staticmethod
    def _stable_product_evidence(value):
        if isinstance(value, dict):
            return {key: WeComGroupReplies._stable_product_evidence(item) for key, item in value.items()
                if key not in {"id", "_version", "created_at", "updated_at", "read_at", "observed_at"}}
        if isinstance(value, list):
            return [WeComGroupReplies._stable_product_evidence(item) for item in value]
        return value

    def _local_product_projection(self, route, target):
        posts = self.trade.group_product_posts
        original = self.store.get(posts.kind, target)
        if not original:
            return None
        claims = {}
        for batch in self.store.list("batch"):
            if batch.get("group_id") != route["group_id"]:
                continue
            for event in batch.get("events", []):
                if (any(event.get(field) != value for field, value in route.items())
                        or event.get("type") != "wechat.message" or event.get("direction") != "in"
                        or event["sender_id"] == original["sender_id"] or event["occurred_at"] < original["occurred_at"]):
                    continue
                content = event.get("content", {})
                quote = content.get("wecom_posting")
                if not isinstance(quote, dict) or content.get("media"):
                    continue
                reply = quote.get("reply_text")
                if (content.get("text", "").strip() not in CLAIM_TEXT
                        and (not isinstance(reply, str) or reply.strip() not in CLAIM_TEXT)):
                    continue
                if quote.get("quote_status") == "none" and "quoted_message_id" not in quote and "reply_text" not in quote:
                    continue
                if quote.get("quote_status") == "linked":
                    message_id = quote.get("quoted_message_id")
                    if valid_id(message_id) and message_id != original["message_id"]:
                        continue
                    if (quote.get("quoted_event_id", target) != target
                            or quote.get("quoted_sender_id", original["sender_id"]) != original["sender_id"]
                            or any(quote.get("quoted_" + field, value) != value for field, value in route.items())):
                        continue
                accepted = self.store.event_record(event["event_id"])
                if (accepted and accepted["result"].get("accepted") is True
                        and accepted["result"].get("batch_id") == batch["id"] and accepted["payload"] == event):
                    claims[event["event_id"]] = accepted
        evidence = posts.evidence
        return {"original": original, "source": self.store.event_record(target), "claims": claims,
            "evidence": {kind: self._stable_product_evidence(self.store.get(kind, target)) for kind in (
                evidence.read_kind, evidence.claim_kind, evidence.recommendation_kind, evidence.sale_kind)}}

    def _prepare(self, row, key, product_id, target):
        if reason := self._gate(row):
            return None, reason
        route = _coordinates(row)
        verdict, _, matches = self.rules._lookup(row, row["filters"], row["quantity"])
        if verdict != row["state"]:
            return None, "lookup_result_changed"
        accepted = self.store.event_record(target)
        source = accepted["payload"] if accepted else None
        if not source or _coordinates(source) != route or not self.rules._accepted(source):
            return None, "native_quote_unverified"
        text = source["content"].get("text")
        if product_id is not None:
            match = next((post for post in matches if post["product_id"] == product_id and post["event_id"] == target), None)
            if not match or match["message_id"] != source["message_id"] or match["text"] != text:
                return None, "product_original_no_longer_recommendable"
        elif source["message_id"] != row["message_id"] or source["sender_id"] != row["sender_id"]:
            return None, "native_quote_unverified"
        native = type(self.outbound.channel) is ScrmWeComGroupChannel
        action, reason = self.outbound.native_action(key=key, route=route, quote={**source, "text": text},
            text=row["first_reply_gate"]["text"], merchant=row["merchant_id"] if product_id is not None or not native else None,
            sender=row["sender_id"], mention=product_id is not None,
            purpose=(MATCHED_PURPOSE if row["state"] == "matched" else PURPOSE) if native else None,
            decision=self._native_decision(row) if native else None,
            target_epoch=self.trade.group_whitelist.epoch(route) if native and product_id is not None else None)
        if action is None:
            return None, reason
        if native and product_id is not None and action["contract"] != row["first_reply_gate"].get("contract"):
            return None, "native_quote_contract_changed"
        if reason := self._gate(row):
            return None, reason
        if product_id is not None:
            verdict, _, current_matches = self.rules._lookup(row, row["filters"], row["quantity"])
            if verdict != "matched" or not any(post["product_id"] == product_id and post["event_id"] == target
                    and post["message_id"] == source["message_id"] and post["text"] == text for post in current_matches):
                return None, "product_original_no_longer_recommendable"
            product_projection = self._local_product_projection(route, target) if native else None
            if reason := self._gate(row):
                return None, reason
            if native:
                try:
                    target_proof = self.outbound.channel.target(route, row["merchant_id"], row["sender_id"],
                        self.trade.group_whitelist.epoch(route))
                except Exception as error:
                    reason = str(error)
                    return None, reason if reason in {"native_matched_target_reader_missing", "native_matched_target_unverified",
                        "native_matched_mapping_unverified", "native_matched_mapping_ambiguous",
                        "native_matched_target_changed"} else "native_matched_target_unverified"
                if target_proof != action["decision"]["target"]:
                    return None, "native_matched_target_changed"
                if reason := self._gate(row):
                    return None, reason
                if target_proof["target_epoch"] != (self.trade.group_whitelist.epoch(route) or {}).get("id"):
                    return None, "native_matched_target_changed"
                if product_projection is None or self._local_product_projection(route, target) != product_projection:
                    return None, "product_original_no_longer_recommendable"
        return action, None
