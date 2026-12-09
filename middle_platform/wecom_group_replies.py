"""First-result orchestration for current WeCom purchase sources only."""

from .wecom_group_outbound import WeComGroupOutbound, outbound_key
from .wecom_group_rules import _coordinates, route_key
from .inbound import is_wecom_recovery


class WeComGroupReplies:
    kind = "wecom_group_purchase_first_reply"

    def __init__(self, trade, channel):
        self.trade, self.store = trade, trade.store
        source_current = trade.wecom_source_current if trade.group_whitelist.managed else None
        self.outbound = WeComGroupOutbound(trade.store, trade.clock, channel, source_current)

    @property
    def rules(self):
        return self.trade.group_rules

    def decision_gate(self, row):
        route = _coordinates(row)
        window = self.rules.automatic_window(route, "purchase_lookup")
        settings = self.rules._settings(route_key(route))
        return {"in_window": window["in_window"], "activation_id": window.get("activation_id"),
                "work_start": settings["work_start"], "work_end": settings["work_end"],
                "enabled": self.trade.settings.send_enabled is True and self._workbench_allowed(row),
                "offline": self.outbound.channel is not None}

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
                    "attempted_at", "receipt_id") if field in action})
        statuses = {action["status"] for action in actions}
        reasons = {action["reason"] for action in actions}
        if len(actions) < len(plan["action_keys"]):
            statuses.add("not_sent")
            reasons.add("plan_not_completed")
        frozen = plan.get("reply_plan")
        steps = {}
        if frozen:
            by_key = {action["id"]: action for action in actions}
            for name in ("quote", "mention"):
                action = by_key.get(plan.get("segment_keys", {}).get(name))
                steps[name] = {"state": action["status"] if action else "not_sent",
                               "reason": action["reason"] if action else "configured_disabled"
                               if frozen["valid"] and not frozen[name + "_enabled"] else plan["reason"]}
        return {"status": next(iter(statuses)) if len(statuses) == 1 else "mixed" if statuses else "not_sent",
                "reason": next(iter(reasons)) if len(reasons) == 1 else "see_action_results" if reasons else plan["reason"],
                "at": plan["created_at"], "actions": actions,
                **({"reply_plan": frozen, "steps": steps} if frozen else {})}

    def run(self):
        if not self.rules.routes:
            return
        for row in self.store.list(self.rules.decision_kind):
            if row["state"] not in ("matched", "empty") or "first_reply_gate" not in row:
                continue
            self._start(row["event_id"])
            if self.trade.purchase_followup.native_enabled:
                self._finish_baseline(row["event_id"])

    def _start(self, event_id):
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
            plan = gate.get("reply_plan")
            reason = self._decision_reason(gate) or ("first_reply_snapshot_unavailable" if not plan else
                plan["reason"] if not plan["valid"] else "configured_disabled"
                if not (plan["quote_enabled"] or plan["mention_enabled"]) else None)
            actions = {}
            if not reason:
                for name in ("quote", "mention"):
                    if plan[name + "_enabled"]:
                        actions[name] = outbound_key(self.kind, route_key(route), event_id,
                                                     None if name == "quote" else name, event_id)
            self.store.put(self.kind, event_id, {"route": route, "decision": row["state"],
                "action_keys": list(actions.values()), "segment_keys": actions, "reply_plan": plan,
                "reason": reason or "plan_not_completed"},
                expected_version=0)
        quote_submitted = None
        track = row["state"] == "matched" and self.trade.purchase_followup.native_enabled
        for name, key in actions.items():
            result = self.outbound.attempt(key, {"route": route, "purchase_event_id": event_id,
                "target_event_id": event_id, "segment": name, **({"track_call_boundary": True} if track else {})},
                lambda: (None, "quote_not_submitted")
                if quote_submitted is False else self._prepare(row, key, name))
            if name == "quote":
                quote_submitted = result["status"] == "submitted"

    def _finish_baseline(self, event_id):
        plan = self.store.get(self.kind, event_id) or {}
        baseline = None
        for segment, key in plan.get("segment_keys", {}).items():
            frozen = self.store.get("wecom_purchase_first_native_request", key)
            receipt = self.store.get(self.outbound.kind, key)
            if not frozen or not frozen["snapshot"] or not receipt:
                return
            action = frozen["action"]
            if (receipt["status"] != "submitted" or receipt["reason"] != "offline_receipt_verified"
                    or not receipt.get("receipt_id") or receipt.get("segment") != segment
                    or receipt.get("route") != action["route"] or receipt.get("operation") != action["operation"]
                    or receipt.get("quoted_message_id") != action["quote"]["message_id"]
                    or receipt.get("mention_member_ids") != action["mention_member_ids"]
                    or baseline is not None and baseline != frozen["snapshot"]):
                return
            baseline = frozen["snapshot"]
        if baseline:
            self.trade.purchase_followup.promote(baseline, "first-native:" + event_id)

    @staticmethod
    def _decision_reason(gate):
        if gate["in_window"] is not True:
            return "silent_at_decision"
        if not gate["activation_id"]:
            return "activation_unverified_at_decision"
        if gate["enabled"] is not True:
            return "automatic_disabled_at_decision"
        if gate["offline"] is not True:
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
        preview = self.rules._purchase_preview(expected, expected["state"])
        if not preview or expected["first_reply_gate"].get("reply_plan") != preview["reply_plan"]:
            return "first_reply_text_changed"
        return None

    def _prepare(self, row, key, segment):
        if reason := self._gate(row):
            return None, reason
        route = _coordinates(row)
        verdict, _, matches = self.rules._lookup(row, row["filters"], row["quantity"])
        def evidence(posts):
            return [(post["event_id"], post["message_id"], post["product_id"], post["text"]) for post in posts]

        if verdict != row["state"] or evidence(matches) != evidence(row["matches"]):
            return None, "lookup_result_changed"
        for match in matches:
            record = self.store.event_record(match["event_id"])
            if record and is_wecom_recovery(record["payload"]):
                return None, "wecom_recovery_no_send"
        accepted = self.store.event_record(row["event_id"])
        source = accepted["payload"] if accepted else None
        if not source or _coordinates(source) != route or not self.rules._accepted(source):
            return None, "native_quote_unverified"
        text = source["content"].get("text")
        if source["message_id"] != row["message_id"] or source["sender_id"] != row["sender_id"]:
            return None, "native_quote_unverified"
        action, reason = self.outbound.native_action(key=key, route=route, quote={**source, "text": text},
            text=row["first_reply_gate"]["reply_plan"][segment + "_text"], merchant=row["merchant_id"],
            sender=row["sender_id"], mention=segment == "mention", mention_only=segment == "mention")
        if action is None:
            return None, reason
        if reason := self._gate(row):
            return None, reason
        if row["state"] == "matched" and self.trade.purchase_followup.native_enabled:
            kind = "wecom_purchase_first_native_request"
            capture = self.trade.purchase_followup.capture(row, matches)
            frozen = self.store.get(kind, key)
            record = {"action": action, "snapshot": capture}
            if frozen and (frozen["action"] != action or self.trade.purchase_followup.numbers(frozen["snapshot"])
                           != self.trade.purchase_followup.numbers(capture)):
                return None, "first_reply_request_changed"
            if not frozen:
                other = self.store.get(self.kind, row["event_id"])["segment_keys"].get("quote")
                prior = self.store.get(kind, other) if other and other != key else None
                if prior and self.trade.purchase_followup.numbers(prior["snapshot"]) != self.trade.purchase_followup.numbers(capture):
                    return None, "first_reply_request_changed"
                self.store.put(kind, key, {**record, "snapshot": prior["snapshot"] if prior else capture}, expected_version=0)
        return action, None
