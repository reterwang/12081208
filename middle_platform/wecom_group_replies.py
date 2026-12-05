"""First-result orchestration for current WeCom purchase sources only."""

from .wecom_group_channel import PURPOSE, TRANSPORT, ScrmWeComGroupChannel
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
            proof = self.outbound.channel.capabilities(route) if state == "empty" and gate["enabled"] else {}
            gate.update(offline=False, transport=TRANSPORT, channel_ready=proof.get("purposes") == [PURPOSE],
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
        for key in plan["action_keys"]:
            action = self.store.get(self.outbound.kind, key)
            if action and action["route"] == plan["route"]:
                actions.append({field: action[field] for field in ("id", "status", "reason", "target_event_id",
                    "product_id", "operation", "mention_member_ids", "quoted_message_id", "reserved_at",
                    "attempted_at", "receipt_id", "purpose", "transport", "contract", "quote", "text", "reply_text",
                    "decision", "receiver_visible") if field in action})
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
                    ordered = sorted(row["matches"], key=lambda post: (post["occurred_at"], post["event_id"]), reverse=True)
                    for post in ordered:
                        destinations.setdefault(post["product_id"], post["event_id"])
                        if len(destinations) == 3:
                            break
            actions = [(outbound_key(self.kind, route_key(route), event_id, product_id, target), product_id, target)
                       for product_id, target in destinations.items()]
            self.store.put(self.kind, event_id, {"route": route, "decision": row["state"],
                "action_keys": [key for key, _, _ in actions], "reason": reason or "native_target_unverified"},
                expected_version=0)
        for key, product_id, target in actions:
            identity = {"route": route, "purchase_event_id": event_id,
                "target_event_id": target, "product_id": product_id, "reply_text": gate.get("reply_text")}
            if type(self.outbound.channel) is ScrmWeComGroupChannel:
                accepted = self.store.event_record(target)
                source = accepted["payload"] if accepted else None
                if source:
                    action = {"action_key": key, "route": route, "operation": "native_quote", "mention_member_ids": [],
                        "quote": {**{field: source[field] for field in ("event_id", "message_id", "sender_id")},
                                  "text": source["content"].get("text")},
                        "text": gate["text"], "purpose": PURPOSE, "decision": self._native_decision(row),
                        "contract": gate.get("contract")}
                    identity.update(action=action, quote=action["quote"], text=action["text"], purpose=PURPOSE,
                        decision=action["decision"], contract=action["contract"], transport=TRANSPORT,
                        operation=action["operation"], mention_member_ids=[], quoted_message_id=action["quote"]["message_id"],
                        receiver_visible=False)
            self.outbound.attempt(key, identity,
                lambda: self._prepare(row, key, product_id, target))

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
            text=row["first_reply_gate"]["text"], merchant=None if native else row["merchant_id"], sender=row["sender_id"],
            mention=product_id is not None, purpose=PURPOSE if native and row["state"] == "empty" else None,
            decision=self._native_decision(row) if native else None)
        if action is None:
            return None, reason
        if reason := self._gate(row):
            return None, reason
        return action, None
