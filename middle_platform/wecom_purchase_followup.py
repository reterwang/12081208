"""Follow up on changes to stock that was actually recommended to a WeCom buyer."""

import hashlib
import json
import math
import re
from contextlib import ExitStack
from datetime import datetime, timedelta

from .inbound import is_wecom_recovery
from .posting_compliance import unavailable_plan
from .store import encode
from .wecom_group_outbound import outbound_key
from .wecom_group_rules import BEIJING, EVIDENCE_ERRORS, _coordinates, _minutes, route_key
from .wecom_reply_configuration import FOLLOWUP_SCENARIO as CATEGORY
from .wecom_test_purchase_quote import COMMANDS, OPERATION


PREFIX = "wecom-purchase-followup:"
VERIFY_PATH = "/internal/wecom-purchase-followup/verify-step"
TARGET_FIELDS = ("event_id", "message_id", "sender_id")
SOURCE_KIND = "wecom_purchase_recommendation"
CHANGE_KIND = "wecom_purchase_followup_change"
REQUEST_KIND = "wecom_purchase_followup_request"


def is_followup(action):
    return action["kind"] == "message" and action["payload"].get("category") == CATEGORY


def request_fingerprint(body):
    canonical = json.dumps({field: value for field, value in body.items() if field != "expires_at"}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def complete_submission(receipt, enabled):
    if not isinstance(receipt, dict) or not any(enabled.values()):
        return False
    aggregate = {"state": "submitted", "reason": "", "proof_level": "submission"}
    if receipt.get("submission") != aggregate or any(receipt.get(field) != value for field, value in aggregate.items()):
        return False
    steps = receipt.get("steps")
    if not isinstance(steps, dict) or steps.keys() != COMMANDS.keys():
        return False
    for name, command in COMMANDS.items():
        step = steps[name]
        expected = aggregate if enabled[name] else {"state": "not_sent", "reason": "configured_disabled", "proof_level": "none"}
        if (not isinstance(step, dict) or type(step.get("command")) is not int or step["command"] != command
                or any(step.get(field) != value for field, value in expected.items())):
            return False
    return True


def stock_identity(stock):
    return tuple(stock[field] for field in ("event_id", "product_id", "merchant_id", "source", "sku"))


def stock_amounts(stock):
    return stock["price"], stock["quantity"]


class WeComPurchaseFollowup:
    def __init__(self, trade, *, native_enabled=False, local=None):
        if type(native_enabled) is not bool:
            raise ValueError("native purchase followup requires an explicit boolean")
        self.trade, self.store = trade, trade.store
        self.native_enabled, self.local = native_enabled, local
        self._next_inspection = {}

    @property
    def rules(self):
        return self.trade.group_rules

    def stocks(self, matches):
        stocks = []
        for match in matches:
            evidence = match.get("followup_stock")
            sku = match.get("sku")
            workbook = match.get("excel_sha256")
            if (self.local is not None and sku and workbook and self.local.accepts_stock(match)):
                evidence = {**match["specs"], "source": match["coverage"]["source"],
                            "excel_version": match["excel_version"], "excel_sha256": workbook}
            if not isinstance(evidence, dict):
                continue
            price, quantity = evidence.get("price"), evidence.get("quantity")
            if (type(price) not in (int, float) or not math.isfinite(price) or price < 0
                    or type(quantity) is not int or quantity <= 0 or not evidence.get("source")):
                continue
            stocks.append({**{field: match[field] for field in ("event_id", "product_id", "merchant_id", "message_id")},
                "sku": sku, "price": price, "quantity": quantity, "source": evidence["source"],
                "coverage": match.get("coverage"),
                **{field: evidence[field] for field in ("excel_version", "excel_sha256", "observed_at") if field in evidence}})
        return stocks

    def capture(self, row, matches):
        stocks = self.stocks(matches)
        if not stocks:
            return None
        return {"route": _coordinates(row), "event_id": row["event_id"], "demand_id": row["demand_id"],
                "condition_version": row["condition_version"], "remaining": row["quantity"],
                "purchase_activation": row.get("activation_id"), "stocks": stocks}

    @staticmethod
    def numbers(snapshot):
        return [(stock_identity(item), stock_amounts(item)) for item in snapshot["stocks"]] if snapshot else None

    def promote(self, snapshot, receipt_key):
        if not snapshot:
            return
        with self.store.transaction():
            if self.store.get("wecom_purchase_recommendation_receipt", receipt_key):
                return
            active = self.rules._activation(route_key(snapshot["route"])).get(CATEGORY, {})
            gate = active.get("activation_id") if active.get("enabled") is True else None
            for stock in snapshot["stocks"]:
                key = outbound_key(snapshot["route"], snapshot["event_id"], snapshot["demand_id"],
                                   snapshot["condition_version"], stock_identity(stock))
                current = self.store.get(SOURCE_KIND, key)
                if current and current["receipt_key"] == receipt_key:
                    continue
                self.store.put(SOURCE_KIND, key, {**{field: value for field, value in snapshot.items() if field != "stocks"},
                    "stock": stock, "last": list(stock_amounts(stock)), "last_change": receipt_key, "receipt_key": receipt_key,
                    "observed_activation": gate},
                    expected_version=current["_version"] if current else 0)
            self.store.put("wecom_purchase_recommendation_receipt", receipt_key, {"event_id": snapshot["event_id"]},
                           expected_version=0)

    def authorized(self, route):
        if self.local is not None:
            return self.local.authorized(route)
        return (self.native_enabled and self.trade.group_replies.outbound.channel is not None
                and self.trade.settings.send_enabled is True and self.trade.group_whitelist.permit(route, sending=True))

    def _reservation(self, demand, action):
        if (not action or not is_followup(action) or demand.get("human_paused")
                or demand.get("pending_notification") != action["action_key"] or action["subject"] != demand["id"]):
            return False
        entries = action["payload"].get("entries", [])
        if len(entries) != 1 or entries[0]["condition_version"] != demand["condition_version"]:
            return False
        key = outbound_key(action["action_key"], demand["id"])[:40]
        held = self.store.get("quota_reservation", key) or {}
        return (held.get("state") == "held" and held.get("day") == entries[0]["quota_day"]
                and held.get("demand_id") == demand["id"] and entries[0]["demand_id"] == demand["id"]
                and entries[0]["tokens"] == action["payload"]["changes"])

    def held(self, demand, action):
        return demand.get("state") == "paused" and demand.get("pause_reason") == "no_response" and self._reservation(demand, action)

    def _window(self, route):
        settings = self.rules._settings(route_key(route))
        return [max(self.trade.settings.followup_start_hour * 60, _minutes(settings["work_start"])),
                min(self.trade.settings.followup_end_hour * 60, _minutes(settings["work_end"], end=True))]

    def _bounds(self, route, frozen, now):
        opening, closing = self._window(route)
        midnight = datetime.fromtimestamp(now, BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
        return ((midnight + timedelta(minutes=max(opening, frozen[0]))).timestamp(),
                (midnight + timedelta(minutes=min(closing, frozen[1]))).timestamp())

    def _accepted(self, route, event_id, merchant, *, message_id=None):
        source = self.store.event_record(event_id)
        event = source["payload"] if source else None
        if (not event or _coordinates(event) != route or source["result"].get("ignored") or is_wecom_recovery(event)
                or message_id is not None and message_id != event.get("message_id")
                or not self.rules._accepted(event) or self.rules._member(event, merchant) != merchant):
            return None
        return event

    def action_allowed(self, action):
        if not is_followup(action):
            return False
        payload = action["payload"]
        if payload["route"]["group_id"] != action["group_id"] or not self.authorized(payload["route"]):
            return False
        source = self._accepted(payload["route"], payload["source_event_id"], action["merchant_id"])
        return bool(source and (self.local is None or self.local.source_current(source))
                    and payload["reply_plan"]["quote_target"] == {field: source[field] for field in TARGET_FIELDS}
                    and payload["reply_plan"]["mention_target"] == source["sender_id"])

    def _unowned_outbound(self, event):
        for observation in self.store.list("outbound_observation"):
            source = observation["event"]
            occurred = source.get("occurred_at")
            if (observation["state"] in {"pending", "operator_review"} and _coordinates(source) == _coordinates(event)
                    and source.get("conversation_id") == event["group_id"]
                    and (occurred if type(occurred) is int else observation["observed_at"]) >= event["occurred_at"]):
                return True
        return False

    def _current(self, snapshot, action=None):
        row = self.store.get(self.rules.decision_kind, snapshot["event_id"])
        if (not row or row["state"] not in {"matched", "empty"} or _coordinates(row) != snapshot["route"]
                or row["demand_id"] != snapshot["demand_id"] or row.get("activation_id") != snapshot["purchase_activation"]):
            return None
        demand, filters, reason = self.rules._current(row, purchase_followup_action=action)
        if (reason or demand["condition_version"] != snapshot["condition_version"]
                or self.rules._remaining(demand) != snapshot["remaining"] or row.get("filters") != filters
                or not self.trade.group_replies._workbench_allowed(row)):
            return None
        source = self._accepted(snapshot["route"], row["event_id"], row["merchant_id"], message_id=row["message_id"])
        if (not source or not self.trade.wecom_source_current(source, sending=self.local is None)
                or self.local is not None and not self.local.source_current(source)):
            return None
        return row, demand, filters, source

    def _lookup(self, row, filters, remaining):
        state, _, matches = self.rules._lookup(row, filters, remaining)
        return {stock_identity(stock): stock for stock in self.stocks(matches)} if state == "matched" else {}

    def _observe(self, baselines, current):
        row, demand, filters, source = current
        route, ready = _coordinates(row), []
        stocks = self._lookup(row, filters, self.rules._remaining(demand))
        active = self.rules._activation(route_key(route)).get(CATEGORY, {})
        gate = active.get("activation_id") if active.get("enabled") is True else None
        eligible = (gate and self.trade.clock() > active["activated_at"] and self.authorized(route)
                    and not self._unowned_outbound(source) and not self.trade._pending_input(demand["merchant_id"])
                    and not self.rules._reply(row, filters, self.rules._remaining(demand)))
        for baseline in baselines:
            prior = baseline["last"]
            stock = stocks.get(stock_identity(baseline["stock"]))
            value = list(stock_amounts(stock)) if stock else None
            same_activation = baseline.get("observed_activation") == gate
            if value == prior:
                if not same_activation:
                    self.store.put(SOURCE_KIND, baseline["id"], {**baseline, "observed_activation": gate},
                                   expected_version=baseline["_version"])
                continue
            key = outbound_key(baseline["id"], baseline["last_change"], value)
            self.store.put(SOURCE_KIND, baseline["id"], {**baseline, "last": value, "last_change": key, "observed_activation": gate},
                           expected_version=baseline["_version"])
            reference = stock_amounts(baseline["stock"])
            improved = value is not None and prior is not None and (value[0] < min(prior[0], reference[0])
                       or value[1] > max(prior[1], reference[1]))
            ready.append((key, baseline, stock, bool(improved and eligible and same_activation)))
        if not ready:
            return
        plan = None
        if any(item[3] for item in ready):
            try:
                plan = self.trade.reply_configuration.plan(route, CATEGORY, event=source)
            except EVIDENCE_ERRORS:
                plan = unavailable_plan(CATEGORY)
        if plan:
            plan = {**plan, "quote_target": {field: source[field] for field in TARGET_FIELDS},
                    "mention_target": source["sender_id"]}
        window = self._window(route)
        for key, baseline, stock, qualified in ready:
            reason = ("no_eligible_change" if not qualified else plan["reason"] if not plan["valid"] else
                      "configured_disabled" if not any(plan[name + "_enabled"] for name in COMMANDS) else "")
            self.store.put(CHANGE_KIND, key, {"baseline_id": baseline["id"], "reference": baseline["receipt_key"],
                "event_id": source["event_id"], "route": route, "stock": stock, "activation": gate, "window": window,
                "plan": plan, "status": "sealed" if reason else "waiting", "reason": reason}, expected_version=0)

    def _schedule(self, changes, current):
        row, demand, filters, source = current
        now, route = self.trade.clock(), _coordinates(row)
        active = self.rules._activation(route_key(route)).get(CATEGORY, {})
        due = []
        for change in changes:
            baseline = self.store.get(SOURCE_KIND, change["baseline_id"])
            if (not baseline or baseline["last_change"] != change["id"] or baseline["receipt_key"] != change["reference"]
                    or active.get("enabled") is not True or active.get("activation_id") != change["activation"]):
                self.store.put(CHANGE_KIND, change["id"], {**change, "status": "sealed", "reason": "change_superseded"})
                continue
            due.append(change)
        if not due or due[0]["created_at"] + self.trade.settings.aggregate_seconds > now:
            return
        first = due[0]
        due = [item for item in due if item["plan"] == first["plan"] and item["window"] == first["window"]
               and item["created_at"] <= first["created_at"] + self.trade.settings.aggregate_seconds]
        opening, closing = self._bounds(route, first["window"], now)
        if not opening <= now < closing:
            return
        day = datetime.fromtimestamp(now, BEIJING).date().isoformat()
        if (not self.authorized(route) or demand.get("pending_notification") or self.trade._has_unresolved_message(demand["id"])
                or self._unowned_outbound(source) or self.trade._pending_input(demand["merchant_id"])
                or self.rules._reply(row, filters, self.rules._remaining(demand))):
            return
        if (demand["quota"].get(day, 0) >= self.trade.settings.followup_daily_limit
                or demand["unanswered"] >= self.trade.settings.unanswered_limit):
            return
        key = PREFIX + outbound_key([item["id"] for item in due])
        payload = {"category": CATEGORY, "followup": True, "route": route, "conversation_id": row["group_id"],
                   "binding_id": route["binding_id"], "account_id": route["account_id"],
                   "source_event_id": source["event_id"], "batch_id": self.store.event_record(source["event_id"])["result"]["batch_id"],
                   "reply_plan": first["plan"], "window": first["window"], "closes_at": closing,
                   "activation": first["activation"], "changes": [item["id"] for item in due]}
        self.trade._reserve_followup(key, [(demand, [item["id"] for item in due])], day,
            lambda entries: self.store.queue(key, "message", demand["id"], {**payload, "entries": entries},
                                             group_id=row["group_id"], merchant_id=demand["merchant_id"]))
        for item in due:
            self.store.put(CHANGE_KIND, item["id"], {**item, "status": "queued", "action_key": key})

    def _live_action(self, action, *, live_lookup=True):
        payload = action["payload"]
        route = payload["route"]
        if (not self.authorized(route) or (self.store.get("action_hold", action["action_key"]) or {}).get("state") == "active"):
            return None
        now = self.trade.clock()
        opening, closing = self._bounds(route, payload["window"], now)
        if not opening <= now < min(closing, payload["closes_at"]):
            return None
        active = self.rules._activation(route_key(route)).get(CATEGORY, {})
        if active.get("enabled") is not True or active.get("activation_id") != payload["activation"]:
            return None
        changes = [self.store.get(CHANGE_KIND, key) for key in payload["changes"]]
        if not changes or any(not change or change.get("action_key") != action["action_key"] for change in changes):
            return None
        sources = [self.store.get(SOURCE_KIND, change["baseline_id"]) for change in changes]
        if any(not original or original["last_change"] != change["id"] or original["receipt_key"] != change["reference"]
               for original, change in zip(sources, changes)):
            return None
        current = self._current(sources[0], action)
        if not current:
            return None
        row, demand, filters, source = current
        if (not self._reservation(demand, action)
                or payload["reply_plan"]["quote_target"] != {field: source[field] for field in TARGET_FIELDS}
                or payload["reply_plan"]["mention_target"] != source["sender_id"]
                or self._unowned_outbound(source) or self.trade._pending_input(demand["merchant_id"])
                or self.rules._reply(row, filters, self.rules._remaining(demand))):
            return None
        expected = [change["stock"] for change in changes]
        if any(not self._accepted(route, stock["event_id"], stock["merchant_id"], message_id=stock["message_id"]) for stock in expected):
            return None
        if live_lookup:
            stocks = self._lookup(row, filters, self.rules._remaining(demand))
            if any(stock_identity(stock) not in stocks or stock_amounts(stocks[stock_identity(stock)]) != stock_amounts(stock)
                   for stock in expected):
                return None
            expected = [stocks[stock_identity(stock)] for stock in expected]
        elif not self.local or not self.local.proves_stock(row, filters, self.rules._remaining(demand),
                                                           self.store.get(REQUEST_KIND, action["action_key"])["stocks"]):
            return None
        return source, expected

    def _native_send(self, action):
        key, payload = action["action_key"], action["payload"]
        outbound = self.trade.group_replies.outbound
        deadline = self.store.get(REQUEST_KIND, key)["expires_at"]
        plan, steps = payload["reply_plan"], {}
        attempted = False
        for step, command in COMMANDS.items():
            if not plan[step + "_enabled"]:
                steps[step] = {"command": command, "state": "not_sent", "reason": "configured_disabled", "proof_level": "none"}
                continue
            child = key + ":" + step

            def prepare():
                latest = self.store.action(key)
                if not latest or latest["state"] != "executing" or latest["lease_token"] != action["lease_token"]:
                    return None, "purchase_followup_claim_changed"
                try:
                    live = self._live_action(action)
                except EVIDENCE_ERRORS:
                    live = None
                if not live or self.trade.clock() >= deadline:
                    return None, "purchase_followup_no_longer_current"
                source, _ = live
                return outbound.native_action(key=child, route=payload["route"], quote={**source, "text": source["content"]["text"]},
                    text=plan[step + "_text"], merchant=action["merchant_id"], sender=source["sender_id"],
                    mention=step == "mention", mention_only=step == "mention")

            if step == "mention" and plan["quote_enabled"] and steps["quote"]["state"] != "submitted":
                steps[step] = {"command": command, "state": "not_sent", "reason": "quote_not_submitted", "proof_level": "none"}
                continue
            result = outbound.attempt(child, {"route": payload["route"], "source_event_id": payload["source_event_id"],
                "track_call_boundary": True, "call_deadline": deadline}, prepare)
            attempted |= result.get("never_called") is not True
            submitted = result["status"] == "submitted" and result["reason"] == "offline_receipt_verified"
            steps[step] = {"command": command, "state": "submitted" if submitted else result["status"],
                "reason": "" if submitted else result["reason"], "proof_level": "submission" if submitted else "none",
                **({"receipt_id": result["receipt_id"]} if submitted else {})}
        enabled = [step for step in steps.values() if step["reason"] != "configured_disabled"]
        state = "submitted" if enabled and all(step["state"] == "submitted" for step in enabled) else (
            "partial" if any(step["state"] == "submitted" for step in enabled) else "unknown" if attempted else "not_sent")
        aggregate = {"state": state, "reason": "" if state == "submitted" else "purchase_followup_incomplete",
                     "proof_level": "submission" if state in ("submitted", "partial") else "none"}
        return {**aggregate, "submission": aggregate, "steps": steps, "never_called": not attempted}

    def _dispatch(self):
        for queued in self.store.actions(("queued",)):
            if not is_followup(queued):
                continue
            key = queued["action_key"]
            prepared = None
            with self.store.transaction():
                action = self.store.action(key)
                if action["state"] != "queued":
                    continue
                try:
                    live = self._live_action(action)
                except EVIDENCE_ERRORS:
                    live = None
                if not live:
                    if self.store.settle(key, "cancelled", {"reason": "purchase_followup_no_longer_current", "never_called": True}):
                        self.trade._release_quota(action)
                    continue
                action = self.store.claim(key)
                if not action:
                    continue
                source, stocks = live
                now = self.trade.clock()
                _, closing = self._bounds(action["payload"]["route"], action["payload"]["window"], now)
                deadline = int(min(now + 60, closing, action["payload"]["closes_at"], action["lease_until"]))
                if self.local and now < deadline:
                    prepared = self.local.prepare(action, source, deadline)
                self.store.put(REQUEST_KIND, key, {"request": prepared, "stocks": stocks,
                    "claim": action["lease_token"], "expires_at": deadline}, expected_version=0)
            receipt = self.local.submit(prepared, action) if self.local and prepared else self._native_send(action) if not self.local else {
                "state": "not_sent", "reason": "purchase_followup_request_unavailable", "never_called": True}
            with self.store.transaction():
                state = "submitted" if complete_submission(receipt, self.enabled_segments(action)) else (
                    "cancelled" if receipt.get("never_called") is True else "unknown")
                if not self.store.settle(key, state, receipt, token=action["lease_token"]):
                    continue
                if state == "submitted":
                    self.trade._apply_action(self.store.action(key))
                elif state == "cancelled":
                    self.trade._release_quota(action)

    def verify_step(self, payload):
        if (not self.local or not isinstance(payload, dict) or payload.keys() != {"request", "step", "data", "challenge"}
                or payload["step"] not in COMMANDS or not isinstance(payload["request"], dict)
                or not isinstance(payload["challenge"], str) or not re.fullmatch(r"[0-9a-f]{32}", payload["challenge"])):
            raise ValueError("invalid purchase followup step")
        body, step = payload["request"], payload["step"]
        identifier = body.get("followup_action_id")
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{64}", identifier):
            raise ValueError("invalid purchase followup action")
        key = PREFIX + identifier
        now = self.trade.clock()
        with ExitStack() as stack:
            stack.enter_context(self.store.purchase_followup_snapshot())
            management = getattr(self.trade.workbench_control, "management", None)
            if management is not None and management is not self.store:
                stack.enter_context(management.purchase_followup_snapshot())
            action = self.store.action(key)
            frozen = self.store.get(REQUEST_KIND, key)
            if (not action or not is_followup(action) or action["state"] != "executing" or not frozen
                    or not isinstance(frozen["request"], dict) or encode(body) != encode(frozen["request"])
                    or type(body.get("expires_at")) is not int or not now < body["expires_at"] <= now + 60
                    or not body.get(step + "_enabled") or body.get("purpose") != CATEGORY
                    or action["lease_token"] != body.get("claim") or action["lease_token"] != frozen["claim"]
                    or now >= action["lease_until"] or body["scope"] != self.store.scope):
                raise PermissionError("purchase followup request is not currently authorized")
            expected = {"conversation_id": body["conversation_id"], **(
                {"message_id": body["message_id"], "text": body["text"]} if step == "quote" else
                {"content": body["mention_text"], "at_list": [body["sender_id"]]})}
            if payload["data"] != expected or not self._live_action(action, live_lookup=False):
                raise PermissionError("purchase followup step is no longer authorized")
            latest = self.trade.clock()
            opening, closing = self._bounds(action["payload"]["route"], action["payload"]["window"], latest)
            if not opening <= latest < min(body["expires_at"], closing, action["lease_until"]):
                raise PermissionError("purchase followup request expired")
        return {"allowed": True, "reason": "", "action_key": key, "step": step, "challenge": payload["challenge"],
                "request_hash": request_fingerprint(body), "expires_at": body["expires_at"]}

    def inspect(self, action):
        frozen = self.store.get(REQUEST_KIND, action["action_key"])
        receipt = self.local.inspect(frozen, action) if self.local and self.local.bound() and frozen and frozen["request"] else None
        return {**action, **({"inspection": receipt} if receipt else {})}

    def outbound_matches(self, event, action):
        attributed = self.store.get("wecom_purchase_followup_outbound", action["action_key"])
        return bool(attributed and attributed["route"] == _coordinates(event) and event.get("direction") == "out"
                    and event.get("sender_id") == attributed["route"]["account_id"]
                    and event.get("conversation_id") == attributed["route"]["group_id"]
                    and event.get("message_id") == attributed["quote_message_id"])

    def _reconcile(self):
        if self.local is None:
            return
        pending = {_coordinates(item["event"])["group_id"] for item in self.store.list("outbound_observation")
                   if item["state"] == "pending"}
        for action in self.store.actions(("submitted", "unknown")):
            if not is_followup(action) or action["group_id"] not in pending:
                continue
            key = action["action_key"]
            if (self.store.get("wecom_purchase_followup_outbound", key)
                    or self._next_inspection.get(key, 0) > self.trade.clock()):
                continue
            self._next_inspection[key] = self.trade.clock() + 15
            verified = self.inspect(action).get("inspection") or {}
            if verified.get("quote_message_id"):
                self.store.put("wecom_purchase_followup_outbound", key, {"route": action["payload"]["route"],
                    "quote_message_id": verified["quote_message_id"]})

    @staticmethod
    def enabled_segments(action):
        return {step: action["payload"]["reply_plan"][step + "_enabled"] for step in COMMANDS}

    def apply(self, action):
        if not complete_submission(action["outcome"], self.enabled_segments(action)):
            return False
        prepared = self.store.get(REQUEST_KIND, action["action_key"])
        changes = action["payload"]["changes"]
        if not prepared or not changes:
            return False
        change = self.store.get(CHANGE_KIND, changes[0])
        baseline = self.store.get(SOURCE_KIND, change["baseline_id"]) if change else None
        if not baseline:
            return False
        self.promote({**baseline, "stocks": prepared["stocks"]}, action["action_key"])
        for key in changes:
            changed = self.store.get(CHANGE_KIND, key)
            self.store.put(CHANGE_KIND, key, {**changed, "status": "submitted"})
        return True

    def run(self):
        if not self.native_enabled and self.local is None:
            return []
        for action in self.store.actions(("executing",)):
            if is_followup(action) and self.trade.clock() >= action["lease_until"]:
                self.store.recover_expired(action["action_key"])
        self._reconcile()
        self.trade._reconcile_outbounds()
        grouped = {}
        for baseline in self.store.list(SOURCE_KIND):
            grouped.setdefault((baseline["event_id"], baseline["demand_id"], baseline["condition_version"]), []).append(baseline)
        for baselines in grouped.values():
            with self.store.transaction():
                current_baselines = [self.store.get(SOURCE_KIND, original["id"]) for original in baselines]
                try:
                    demand = self.store.get("demand", current_baselines[0]["demand_id"])
                    action = self.store.action(demand.get("pending_notification", "")) if demand else None
                    if action and is_followup(action) and action["state"] in {"queued", "executing"}:
                        continue
                    current = self._current(current_baselines[0])
                    if current:
                        self._observe(current_baselines, current)
                        self._schedule([item for item in self.store.list(CHANGE_KIND) if item["status"] == "waiting"
                                        and item["event_id"] == current[0]["event_id"]], current)
                    else:
                        for baseline in current_baselines:
                            if baseline["last"] is not None:
                                self.store.put(SOURCE_KIND, baseline["id"], {**baseline, "last": None,
                                    "last_change": outbound_key(baseline["last_change"], "source_unavailable")},
                                    expected_version=baseline["_version"])
                except EVIDENCE_ERRORS:
                    continue
        self._dispatch()
        now = self.trade.clock()
        timers = []
        for change in self.store.list(CHANGE_KIND):
            if change["status"] != "waiting":
                continue
            due = change["created_at"] + self.trade.settings.aggregate_seconds
            if due > now:
                timers.append(due)
                continue
            opening, closing = self._bounds(change["route"], change["window"], now)
            if opening < closing and now < opening:
                timers.append(opening)
            elif opening < closing and now >= closing:
                timers.append(opening + 24 * 3600)
        return timers

    def snapshot(self, row):
        return [{"action_key": action["action_key"], "status": action["outcome"].get("state", action["state"]),
                 "demand_id": action["subject"], "event_id": row["event_id"], "route": action["payload"]["route"],
                 "receiver_visible": False, "recipient_read": False, "reason": action["outcome"].get("reason", ""),
                 "reply_plan": action["payload"]["reply_plan"], "steps": action["outcome"].get("steps", {})}
                for action in self.store.actions() if is_followup(action) and action["payload"]["route"] == _coordinates(row)
                and action["payload"]["source_event_id"] == row["event_id"]] + [
                    {"status": change["status"], "reason": change["reason"], "reply_plan": change["plan"],
                     "route": change["route"], "event_id": row["event_id"], "demand_id": row["demand_id"]}
                    for change in self.store.list(CHANGE_KIND) if change["route"] == _coordinates(row)
                    and change["event_id"] == row["event_id"] and not change.get("action_key")]
