"""Format verified sale facts and identify original purchase posts for metrics."""

import re
from datetime import datetime

from .alliance_onsale import COLOR_TOKENS, CONDITION_TOKENS
from .inbound import is_wecom_recovery
from .phone_catalog import normalize_name, trade_catalog_lookup
from .wecom_group_rules import BEIJING


CAPACITY = re.compile(r"(?<![0-9])(?:(32|64|128|256|512|1024|2048)\s*G|([12])\s*T)B?(?![0-9a-z])", re.I)
MEMORY = re.compile(r"(?<!\d)([468]|12|16|18|24)\s*(?:GB?)?\s*\+\s*$", re.I)
BARE_STORAGE = re.compile(r"(?<!\d)(?:[468]|12|16|18|24)\s*(?:GB?)?\s*\+\s*"
                          r"(?:64|128|256|512|1024|2048)(?=$|[\s，,。])", re.I)
ALTERNATE_STORAGE = re.compile(r"(?:[/／、]|或(?:者)?)\s*(?:32|64|128|256|512|1024|2048)(?!\d)")
TABLET = re.compile(r"平板 (?:苹果 (?P<ipad>iPad(?: (?:Air|mini|Pro)?\d{0,2})? \(20\d\d\))|"
                    r"小米 (?P<pad>小米 Pad \d{1,2}(?: Pro| Ultra)?(?: 柔光版)?)) (?P<screen>\d{1,2}(?:\.\d)?英寸)")
COLOR_SUFFIX = re.compile("(?:" + "|".join(map(re.escape, COLOR_TOKENS)) + ")$")
COLOR_ABBREVIATION = re.compile(r"[黑白蓝绿紫粉黄灰橙金青红棕银]{1,3}色?")
REGION = re.compile(r"国行|美版|日版|港版|韩版|欧版|台版|澳版|加版")
APPLE = re.compile(r"^(?P<brand>(?:(?:苹果|apple)\s*)?iphone|苹果|apple)?\s*(?P<gen>[1-2]\d)\s*"
                   r"(?P<version>pro\s*max|pro|pm|plus|mini|air|p|e)?$", re.I)
VERSIONS = {"promax": "Pro Max", "pm": "Pro Max", "p": "Pro", "pro": "Pro",
            "plus": "Plus", "mini": "mini", "air": "Air", "e": "e"}


def _original(trade, route, batch, event):
    posting = trade.group_product_posts._original(event, batch["id"], route)
    text = event.get("content", {}).get("text")
    if (posting is None or posting.get("confirmed_duplicate_of_message_id") or is_wecom_recovery(event)
            or event["sender_id"] != batch.get("sender_id") or event["occurred_at"] > trade.clock()
            or not isinstance(text, str) or text.strip() in {"", "1", "１", "一"}):
        return False
    # Legacy batches predate member_role. Respect identity checks recorded at intake.
    patrol = trade.store.get("posting_record", event["event_id"]) or {}
    if patrol.get("reason") == "patrol_identity_unverified" or patrol.get("state") == "violation":
        return False
    decision = trade.store.get(trade.group_rules.decision_kind, event["event_id"]) or {}
    if decision.get("reason") == "purchase_source_unverified":
        return False
    check = trade.store.action("posting-check:" + event["event_id"]) or {}
    return (check.get("outcome") or {}).get("patrol_exemption") != "employee"


def purchase_posts(trade, route, *, day=None):
    """Yield actual purchase messages, including repeated requests on the same demand."""
    seen = set()
    for demand in trade.store.list("demand"):
        if (demand.get("group_id") != route["group_id"] or demand.get("source") != "buyer_request"
                or not demand.get("merchant_id") or demand.get("buyer_id") != demand["merchant_id"]
                or not demand.get("filters")
                or demand.get("guide_reply") or demand.get("clarify_requested")):
            continue
        for key in demand.get("source_batch_ids") or [demand.get("last_batch_id")]:
            batch = trade.store.get("batch", key) if key else None
            if (not batch or batch.get("merchant_id") != demand["merchant_id"]
                    or "member_role" in batch and batch["member_role"] not in ("merchant", "buyer")
                    or batch.get("state") != "processed" or batch.get("group_id") != route["group_id"]):
                continue
            events = {event["event_id"]: event for event in batch.get("events", [])}
            buys = [(index, intent) for index, intent in enumerate((batch.get("recognition") or {}).get("intents", []))
                    if isinstance(intent, dict) and intent.get("intent") == "buy"]
            for index, intent in buys:
                if intent.get("demand_id") and intent["demand_id"] != demand["id"]:
                    continue
                ids = intent.get("source_message_ids") or (list(events) if len(events) == len(buys) == 1 else [])
                if not isinstance(ids, list) or len(ids) != 1 or not isinstance(ids[0], str):
                    continue
                event_id = ids[0]
                if len(buys) > 1 and not intent.get("demand_id") and event_id not in demand.get("source_message_ids", []):
                    continue
                event = events.get(event_id)
                identity = (event_id, demand["id"])
                if not event or identity in seen or day and datetime.fromtimestamp(event["occurred_at"], BEIJING).date() != day:
                    continue
                receipt = trade.store.event_record(f"intent:{key}:{batch.get('recognition_revision', 0)}:{index}")
                if not receipt or receipt["payload"] != intent or receipt["result"].get("processed") is not True:
                    continue
                if _original(trade, route, batch, event):
                    seen.add(identity)
                    yield event, demand


def _apple_model(name, region=None):
    match = APPLE.fullmatch(name)
    if not match:
        return None
    version = VERSIONS.get(normalize_name(match["version"] or ""), "")
    if not match["brand"] and version in ("", "mini", "e") and region != "国行":
        return None
    return f"iPhone {match['gen']} {version}".strip()


def _catalog_model(name, catalog):
    # Some product names include a model-specific colour before the storage.
    base, _, color = name.rpartition(" ")
    for query in (name, base):
        if not query or query.isdecimal():
            continue
        try:
            result = trade_catalog_lookup(catalog.lookup, {"query": query}, [name])
            if result["match_type"] not in ("exact", "alias") or result["total"] != 1 or result["truncated"]:
                continue
            candidate = result["candidates"][0]
            if query == name or color in candidate.get("attributes", {}).get("颜色", []):
                return candidate["model"]
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return ""
    return ""


def sale_sku(item, trade):
    """Only expose recognized models and sizes from the verified commodity title."""
    title = item.get("commodity_title")
    if not isinstance(title, str):
        return ""
    title = re.split(r"[¥￥💰]", title, maxsplit=1)[0].strip()
    title = BARE_STORAGE.sub(r"\g<0>G", title)
    # The commodity index formats titles as category, brand, model, size, colour.
    # The model may already include the brand, e.g. 手机 华为 华为 Mate 70 ...
    title = re.sub(r"^手机\s+(?:(\S+)\s+(?=\1\s))?", "", title, count=1, flags=re.I)
    capacities = list(CAPACITY.finditer(title))
    if len(capacities) > 1 or ALTERNATE_STORAGE.search(title):
        return ""
    size = ""
    if capacities:
        capacity = capacities[0]
        size = f"{capacity[1]}G" if capacity[1] else f"{capacity[2]}T"
        prefix = title[:capacity.start()].rstrip()
        if memory := MEMORY.search(prefix):
            size = f"{memory[1]}G+{size}"
            prefix = prefix[:memory.start()].rstrip()
        suffix = re.split(r"电池|成色|保修", title[capacity.end():], maxsplit=1)[0].strip()
        # Tablets are absent from the phone catalog. Accept only the complete
        # structured model and screen fields, never an arbitrary title fragment.
        if tablet := TABLET.fullmatch(prefix):
            if suffix and not re.fullmatch(r"[\u4e00-\u9fff]{0,6}[黑白蓝绿紫粉黄灰橙金青色红棕银]", suffix):
                return ""
            return f"{tablet['ipad'] or tablet['pad']} {tablet['screen']} {size}"
        # Keep versions after storage (e.g. 1TB Max) in the model lookup.
        if memory:
            suffix = re.split(r"[，,。\n]", suffix, maxsplit=1)[0].strip()
        if COLOR_ABBREVIATION.fullmatch(suffix):
            suffix = ""
        title = COLOR_SUFFIX.sub("", prefix) + " " + suffix
    regions = set(REGION.findall(title))
    words = re.split(r"[\s，,|【】()（）]+", REGION.sub(" ", title))
    name = " ".join(w for w in words if w and w not in COLOR_TOKENS and w not in CONDITION_TOKENS).strip(" -/")
    if not name or len(name) > 120:
        return ""
    # The local catalog may cover only some generations. Keep explicit, complete
    # Apple names and the trade group's approved Pro/PM/Plus shorthand intact.
    model = _apple_model(name, regions.pop() if len(regions) == 1 else None)
    if not model or model.endswith(" Air"):
        catalog = getattr(getattr(trade, "recognizer", None), "catalog", None)
        model = _catalog_model(name, catalog) if catalog else ""
    return f"{model} {size}".strip() if model else ""


def _duration(seconds):
    minutes, seconds = divmod(seconds, 60)
    return (f"{minutes}分钟" if minutes else "") + (f"{seconds}秒" if seconds else "")


def compose_sale(trade, route, settings, items, number):
    """The original post determines the format even when only one of several items sold."""
    if not items:
        raise ValueError("成交播报需要已核实的商品")
    multi = len(items) > 1 or items[0].get("slot_count", 1) > 1
    limit = min(10, settings.get("fast_minutes", 10)) * 60
    lines = []
    timed = False
    for item in items:
        line = "已售"
        seconds = item.get("elapsed_seconds")
        if type(seconds) is int and 0 < seconds <= limit:
            line = f"发布商品后仅用{_duration(seconds)}就卖出了"
            timed = True
        if multi:
            sku = sale_sku(item, trade)
            if not sku:
                raise ValueError("多品帖缺少可核实的商品规格")
            line = f"{sku} {line}"
        lines.append(line)
    return {"text": "\n".join(lines), "types": ["fast" if timed else "normal"], "ai": False}
