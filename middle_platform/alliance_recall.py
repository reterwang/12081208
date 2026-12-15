"""Demand-side alliance recall over the local on-sale mirror.

For each active group purchase, match its structured conditions against the
mirrored mini-program on-sale pool restricted to merchants currently active in
a valid alliance group, ask the model to pick and phrase a recommendation, and
drive one group reply (native quote plus mention) under the per-group outbound
switch. Before sending, the selected products become an alliance collection in
recommendation order and the reply carries the issued collection short link;
the collection identifier is cached on the check record so retries reuse the
same link instead of creating duplicate collections.
"""
from __future__ import annotations

import concurrent.futures
import json
import re
from datetime import datetime

from .contracts import IntegrationUnavailable, filter_branches, validate_filters
from .wecom_group_outbound import outbound_key
from .wecom_group_rules import BEIJING, _minutes, route_key


CHECK_KIND = "wecom_group_alliance_check"
REPLY_KIND = "wecom_group_alliance_reply"

CLARIFY_REPLY_TEXT = ("已收到你的求购，但条件还不够明确，请补充品牌机型、容量和颜色"
                      "（如：iPhone 15 Pro 256G 黑色）后再 @我 一次。")
GUIDE_REPLY_TEXT = "已收到，我目前只处理群内求购，其他功能待开发中，请等待。"

ASSISTANT_MENTION_NAMES = ("侠客联盟-AI小助手",)
MENTION_TOKEN = re.compile(r"@([^\s@，。.!！?？、:：]+)")

RECOMMEND_PROMPT = """你是二手手机求购的货源推荐助手。输入给出一条结构化求购（filters）和按相关度排序的候选在架商品（candidates，带 index/id/title/price/seller_uid）。
职责：只从候选中挑选，不超过 {max_picks} 条；优先机型、容量、成色与预算最贴近的；价格单位是元。
输出严格 JSON：{{"selected":[候选 index 整数数组],"text":"一段中文推荐文案","reason":"挑选依据"}}
selected 必须按推荐优先级从高到低排列，第一个是最推荐的商品。
text 要求：一句简短中文总结（仅用于内部审计，外发文案由系统统一生成）；总长不超过 300 字，不使用 Markdown 链接。没有合适候选时 selected 为空数组，text 说明没有符合商品。"""


def _parse_model_json(content):
    match = re.search(r"\{.*\}", str(content or ""), re.DOTALL)
    return json.loads(match.group(0)) if match else None


def _mentioned_assistant(route, content):
    """True only when the inbound message explicitly @s the assistant account."""
    account = str((route or {}).get("account_id") or "")
    content = content or {}
    mentions = content.get("mentions")
    if isinstance(mentions, list):
        for entry in mentions:
            user_id = entry.get("user_id") if isinstance(entry, dict) else entry
            if account and str(user_id or "") == account:
                return True
    text = content.get("text")
    if not isinstance(text, str):
        return False
    for token in MENTION_TOKEN.findall(text):
        if account and token == account:
            return True
        if token in ASSISTANT_MENTION_NAMES:
            return True
    return False


class AllianceDemandRecall:
    """Recall, recommendation and outbound orchestration for group purchases."""

    def __init__(self, service, pool, *, endpoint=None, model="", max_candidates=20, max_picks=15,
                 outbound=None, workers=8, send_workers=4, send_limit=None):
        if type(max_candidates) is not int or not 1 <= max_candidates <= 50:
            raise ValueError("alliance candidate cap must be between 1 and 50")
        if type(max_picks) is not int or not 1 <= max_picks <= 15:
            raise ValueError("alliance recommendation picks must be between 1 and 15")
        if type(workers) is not int or not 1 <= workers <= 16:
            raise ValueError("alliance check workers must be between 1 and 16")
        if type(send_workers) is not int or not 1 <= send_workers <= 16:
            raise ValueError("alliance send workers must be between 1 and 16")
        if send_limit is not None and (type(send_limit) is not int or send_limit < 1):
            raise ValueError("alliance send limit must be a positive integer or None")
        self.service = service
        self.pool = pool
        self.endpoint = endpoint
        self.model = model
        self.max_candidates = max_candidates
        self.max_picks = max_picks
        self.workers = workers
        self.send_workers = send_workers
        self.send_limit = send_limit
        self.outbound = service.group_replies.outbound if outbound is None else outbound
        self.live_since = service.clock() if outbound is not None else None
        self._check_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=self.workers, thread_name_prefix="alliance-check")
        self._send_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=self.send_workers, thread_name_prefix="alliance-send")

    @property
    def store(self):
        return self.service.store

    @property
    def available(self):
        return self.pool is not None

    def record(self, demand_id):
        return self.store.get(CHECK_KIND, demand_id)

    def _demand_source_event(self, demand, route=None):
        """Resolve the demand's own inbound message when no quote-pipeline source exists.

        Group purchases normally arrive as plain 求购 messages; the quote-pipeline
        ``group_rule_source`` is only populated by the legacy purchase lookup flow.
        A batch can carry several messages from the same sender, so prefer the
        message the recognition explicitly bound to the demand
        (``source_message_ids``), then the newest assistant-mentioning message,
        then the newest message overall; never assume the first message in the
        batch is the one being answered.
        """
        merchant = str(demand.get("merchant_id") or "")
        batch_ids = [demand.get("last_batch_id"), *demand.get("source_batch_ids", ())]
        sender = merchant.rsplit(":", 1)[-1] if ":" in merchant else ""
        seen = set()
        candidates = []
        for batch_id in batch_ids:
            if not batch_id or batch_id in seen:
                continue
            seen.add(batch_id)
            batch = self.store.get("batch", batch_id)
            if not isinstance(batch, dict):
                continue
            if batch.get("merchant_id") and merchant and batch["merchant_id"] != merchant:
                continue
            for event in batch.get("events", ()):
                if not isinstance(event, dict) or event.get("type") != "wechat.message" \
                        or event.get("direction") != "in" or event.get("group_id") != demand.get("group_id"):
                    continue
                if sender and event.get("sender_id") != sender:
                    continue
                if event.get("event_id"):
                    candidates.append(event)
        if not candidates:
            return ""
        candidates.sort(key=lambda event: event.get("occurred_at", 0))
        by_id = {event.get("event_id"): event for event in candidates}
        for event_id in demand.get("source_message_ids", ()):
            if event_id in by_id:
                return event_id
        mentioned = [event for event in candidates
                     if _mentioned_assistant(route or {}, event.get("content"))]
        preferred = mentioned or candidates
        return preferred[-1].get("event_id") or ""

    def status(self):
        pool = self.pool.status() if self.pool is not None else None
        return {"enabled": self.available, "pool": pool,
                "outbound_transport": "weiling_loopback" if self.live_since is not None else None,
                "recommendation_model": self.model or None, "max_picks": self.max_picks,
                "workers": self.workers, "send_workers": self.send_workers}

    def _recommend(self, filters, candidates):
        if not (self.endpoint and self.model) or not candidates:
            return None
        payload = {"filters": filters,
                   "candidates": [{"index": index, "id": candidate["id"], "title": candidate["title"],
                                   "price": candidate["price"], "seller_uid": candidate["seller_uid"]}
                                  for index, candidate in enumerate(candidates[:20])]}
        try:
            result = self.endpoint.request("POST", "/chat/completions", {
                "model": self.model,
                "messages": [{"role": "system", "content": RECOMMEND_PROMPT.format(max_picks=self.max_picks)},
                             {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                "stream": False, "max_tokens": 1024,
            })
            content = (result.get("choices") or [{}])[0].get("message", {}).get("content")
            parsed = _parse_model_json(content)
            if not isinstance(parsed, dict) or not isinstance(parsed.get("selected"), list):
                return None
            selected = parsed["selected"]
            if (not 1 <= len(selected) <= self.max_picks
                    or any(type(index) is not int or not 0 <= index < len(candidates) for index in selected)
                    or len(set(selected)) != len(selected)):
                return None
            text = parsed.get("text")
            reason = parsed.get("reason", "")
            if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 300
                    or not isinstance(reason, str) or len(reason) > 200
                    or any(not character.isprintable() and character not in "\r\n" for character in text)):
                return None
            picks = [{"id": candidates[index]["id"], "title": candidates[index]["title"],
                      "price": candidates[index]["price"]} for index in selected]
            return {"selected": picks, "text": text.strip(), "reason": reason, "model": self.model}
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            return None

    def _demand_first_line(self, source_event_id):
        if not source_event_id:
            return ""
        source = self.store.event_record(source_event_id)
        text = (((source or {}).get("payload") or {}).get("content") or {}).get("text")
        if not isinstance(text, str):
            return ""
        return next((line.strip() for line in text.splitlines() if line.strip()), "")

    @staticmethod
    def _choice_text(value):
        if isinstance(value, list):
            return "/".join(str(item).strip() for item in value if str(item).strip())
        if isinstance(value, str):
            return value.strip()
        return ""

    @classmethod
    def _condition_text(cls, filters):
        options = filters.get("model_options") or []
        source = {**{key: value for key, value in filters.items() if key != "model_options"},
                  **(options[0] if options else {})}
        parts = [cls._choice_text(source.get(key)) for key in ("brand", "model")]
        capacity = cls._choice_text(source.get("capacity")) or cls._choice_text(source.get("memory"))
        if not capacity:
            capacity = cls._choice_text((filters.get("options") or {}).get("capacity"))
        if capacity:
            parts.append(capacity)
        color = cls._choice_text(source.get("color"))
        if not color:
            color = cls._choice_text((filters.get("options") or {}).get("color"))
        if color:
            parts.append(color)
        return " ".join(part for part in parts if part)

    def check(self, demand, route, *, force=False):
        """Recompute one demand's alliance recall record; idempotent per pool version."""
        observed = (self.pool.status() if self.pool is not None else {}).get("observed_at")
        source_event_id = demand.get("group_rule_source") or self._demand_source_event(demand, route) or ""
        record = self.store.get(CHECK_KIND, demand["id"])
        if (not force and record and record.get("pool_observed_at") == observed
                and record.get("condition_version") == demand.get("condition_version")
                and record.get("source_event_id") == source_event_id):
            return record
        source = self.store.event_record(source_event_id) if source_event_id else None
        assistant_mentioned = _mentioned_assistant(route, ((source or {}).get("payload") or {}).get("content"))
        recommendation = None
        candidates = []
        if demand.get("guide_reply") is True:
            state, text = "guide", GUIDE_REPLY_TEXT
        elif demand.get("clarify_requested") is True:
            state, text = "clarify", CLARIFY_REPLY_TEXT
        else:
            filters = demand.get("filters") or {}
            try:
                validated = validate_filters(filters)
                branches = filter_branches(validated)
            except (ValueError, TypeError):
                validated, branches = filters, []
            condition = self._condition_text(validated) or self._demand_first_line(source_event_id) or "您发布的求购"
            state = "unavailable"
            if branches and self.pool is not None:
                try:
                    result = self.pool.matches(validated, limit=self.max_candidates * 2, active_only=True)
                except IntegrationUnavailable:
                    candidates, state = [], "unavailable"
                else:
                    candidates = result["candidates"][:self.max_candidates]
                    state = "matched" if candidates else "empty" if result["complete"] else "partial"
            recommendation = self._recommend(validated, candidates) if candidates else None
            if recommendation is None and candidates:
                picks = [{"id": candidate["id"], "title": candidate["title"], "price": candidate["price"]}
                         for candidate in candidates[:self.max_picks]]
                recommendation = {"selected": picks, "text": "", "reason": "model recommendation unavailable",
                                  "model": None}
            picks = (recommendation or {}).get("selected") or []
            if picks:
                text = f"已按 {condition}，为您找到 {len(picks)} 台，点合集看全部："
            elif state == "unavailable":
                text = ""
            else:
                text = f"已按 {condition}，暂时没找到符合的"
        body = {"route": dict(route), "group_id": route["group_id"], "merchant_id": demand["merchant_id"],
                "demand_id": demand["id"],
                "source_event_id": source_event_id,
                "condition_version": demand.get("condition_version"), "checked_at": self.service.clock(),
                "pool_observed_at": observed, "state": state, "candidates": candidates,
                "recommendation": recommendation, "text": text,
                "assistant_mentioned": assistant_mentioned}
        if record and record.get("collection"):
            body["collection"] = record["collection"]
        return self.store.put(CHECK_KIND, demand["id"], body,
                              expected_version=record["_version"] if record else 0)

    def refresh_active(self, *, limit=30):
        if self.pool is None:
            return 0
        routes = self.service.group_whitelist.routes() if self.service.group_whitelist.managed else {}
        targets = []
        for demand in reversed(self.store.list("demand")):
            if len(targets) >= limit:
                break
            if demand.get("state") not in ("active", "partial") or demand.get("human_paused"):
                continue
            group_id = demand.get("group_id")
            route = next((entry for entry in routes.values() if entry.get("group_id") == group_id), None)
            if route is None:
                continue
            targets.append((demand, route))
        if not targets:
            return 0
        futures = [self._check_executor.submit(self._check_record, demand, route)
                   for demand, route in targets]
        checked = 0
        for future in futures:
            try:
                if future.result():
                    checked += 1
            except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError):
                continue
        return checked

    def _check_record(self, demand, route):
        try:
            self.check(demand, route)
            return True
        except (IntegrationUnavailable, ValueError, TypeError):
            return False

    def _in_work_window(self, route):
        try:
            settings = self.service.group_rules._settings(route_key(route))
            city = datetime.fromtimestamp(self.service.clock(), BEIJING)
            minute = city.hour * 60 + city.minute
            return _minutes(settings["work_start"]) <= minute < _minutes(settings["work_end"], end=True)
        except (ValueError, KeyError):
            return False

    def _send_gate(self, record, demand):
        route = record["route"]
        if self.service.group_whitelist.permit(route, sending=True) is not True:
            return "group_outbound_disabled"
        if self.service.settings.send_enabled is not True:
            return "automatic_send_disabled"
        if not self._in_work_window(route):
            return "silent_outside_work_window"
        control = self.service.workbench_control
        if control is not None and not (control.group_allowed(route["group_id"])
                                        and control.demand_group(demand) == route["group_id"]):
            return "workbench_control_disallowed"
        return None

    def send_due(self, *, limit=None):
        if self.pool is None:
            return 0
        if limit is None:
            limit = self.send_limit
        targets = []
        for record in reversed(self.store.list(CHECK_KIND)):
            if limit is not None and len(targets) >= limit:
                break
            if record.get("state") not in ("matched", "empty", "clarify", "guide") or not record.get("text"):
                continue
            demand = self.store.get("demand", record["demand_id"])
            if not demand or demand.get("state") not in ("active", "partial") or demand.get("human_paused"):
                continue
            targets.append((record, demand))
        if not targets:
            return 0
        futures = [self._send_executor.submit(self._send_record, record, demand)
                   for record, demand in targets]
        sent = 0
        for future in futures:
            try:
                if future.result():
                    sent += 1
            except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError):
                continue
        return sent

    def _send_record(self, record, demand):
        """Send one due check record; independent so send_due can fan out concurrently."""
        if not record.get("source_event_id"):
            self._block_reply(record, "demand_source_unavailable")
            return False
        if record.get("assistant_mentioned") is not True:
            self._block_reply(record, "assistant_not_mentioned")
            return False
        prior = self.store.get(REPLY_KIND, record["demand_id"])
        if self.live_since is not None:
            source = self.store.event_record(record["source_event_id"])
            if (not source or source["payload"].get("occurred_at", 0) <= self.live_since
                    or prior and prior.get("action_key") and prior.get("status") != "blocked"):
                return False
        if (prior and prior.get("status") == "submitted"
                and prior.get("condition_version") == record.get("condition_version")):
            return False
        reason = self._send_gate(record, demand)
        if reason:
            self._block_reply(record, reason)
            return False
        return self._start(record, demand)

    def _block_reply(self, record, reason):
        prior = self.store.get(REPLY_KIND, record["demand_id"])
        if prior is None:
            try:
                self.store.put(REPLY_KIND, record["demand_id"], {"route": record["route"],
                    "demand_id": record["demand_id"], "condition_version": record.get("condition_version"),
                    "status": "blocked", "reason": reason, "created_at": self.service.clock()},
                    expected_version=0)
            except (ValueError, TypeError):
                pass

    def _start(self, record, demand):
        route = record["route"]
        key = outbound_key(REPLY_KIND, route_key(route), record["demand_id"])
        attempt = self.outbound.attempt(key, {"route": route, "purchase_event_id": record["source_event_id"],
            "condition_version": record["condition_version"], "demand_id": record["demand_id"]},
            lambda: self._prepare(record, demand, key), verify=lambda: self._verify_dispatch(record),
            retry_not_sent=True)
        status = attempt["status"] if attempt["status"] in ("submitted", "partial", "unknown") else "blocked"
        prior = self.store.get(REPLY_KIND, record["demand_id"])
        self.store.put(REPLY_KIND, record["demand_id"], {"route": route, "demand_id": record["demand_id"],
            "condition_version": record["condition_version"], "status": status,
            "reason": "" if status == "submitted" else attempt.get("reason", "attempt_not_reconciled"),
            **({"steps": attempt["steps"]} if "steps" in attempt else {}),
            "action_key": key, "created_at": self.service.clock(),
            "updated_at": self.service.clock()},
            expected_version=prior["_version"] if prior else 0)
        return True

    def _verify_dispatch(self, record):
        demand = self.store.get("demand", record["demand_id"])
        current = self.store.get(CHECK_KIND, record["demand_id"])
        if (not demand or demand.get("state") not in ("active", "partial") or demand.get("human_paused")
                or demand.get("condition_version") != record["condition_version"]
                or not current or any(current.get(field) != record.get(field) for field in
                                      ("recommendation", "text", "source_event_id", "route", "state",
                                       "assistant_mentioned"))
                or self._send_gate(record, demand)
                or not self.outbound._approved_source(record["route"], record["source_event_id"])):
            raise IntegrationUnavailable("alliance reply authorization changed")

    def _prepare(self, record, demand, key):
        if reason := self._send_gate(record, demand):
            return None, reason
        source = self.outbound._approved_source(record["route"], record["source_event_id"])
        if source is None:
            return None, "native_quote_unverified"
        current = self.store.get(CHECK_KIND, record["demand_id"])
        if not current or current.get("text") != record.get("text") or current.get("state") != record.get("state"):
            return None, "recommendation_changed"
        text = record["text"]
        picks = (current.get("recommendation") or {}).get("selected") or []
        if picks:
            item_ids = [item["id"] for item in picks if isinstance(item, dict) and item.get("id")]
            if len(item_ids) != len(picks) or len(set(item_ids)) != len(item_ids):
                return None, "recommendation_products_invalid"
            cached = current.get("collection") or {}
            link = cached.get("link")
            if not (cached.get("item_ids") == item_ids and isinstance(link, str) and link.strip()):
                backend = getattr(self.service, "backend", None)
                if backend is None:
                    return None, "product_link_unavailable"
                try:
                    link = backend.product_link(item_ids, demand["merchant_id"])
                except IntegrationUnavailable as error:
                    return None, "product_link_unavailable: " + str(error)[:120]
                if not isinstance(link, str) or not link.strip():
                    return None, "product_link_unavailable"
                try:
                    current = self.store.put(CHECK_KIND, record["demand_id"],
                                             {**current, "collection": {"item_ids": item_ids, "link": link}},
                                             expected_version=current["_version"])
                except (ValueError, TypeError):
                    return None, "recommendation_changed"
            if self.live_since is not None and not re.fullmatch(r"#小程序://侠客汇/[^\s/]+", link):
                return None, "product_link_unavailable"
            text = text + link
        action, reason = self.outbound.native_action(
            key=key, route=record["route"], quote={**source, "text": source["content"].get("text")},
            text=text, merchant=demand["merchant_id"], sender=source["sender_id"], mention=True)
        if action is None:
            return None, reason
        if self._send_gate(record, demand):
            return None, "gates_changed"
        return action, None
