"""Keep sale claims and calls to action bound to verified, public facts."""

import re
from collections import Counter
from datetime import datetime

from .alliance_onsale import COLOR_TOKENS, CONDITION_TOKENS
from .contracts import filter_branches, match_conditions
from .inbound import is_wecom_recovery
from .phone_catalog import normalize_name, trade_catalog_lookup
from .wecom_group_rules import BEIJING


CAPACITY = re.compile(r"(?<![0-9])(?:(32|64|128|256|512|1024|2048)\s*G|([12])\s*T)B?(?![0-9a-z])", re.I)
MEMORY = re.compile(r"(?<!\d)([468]|12|16|18|24)\s*(?:GB?)?\s*\+\s*$", re.I)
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


def _phone(title, catalog):
    # Never forward the merchant's raw title, free text, price, link or identities.
    if not isinstance(title, str):
        return {}
    title = re.split(r"[¥￥💰]", title, maxsplit=1)[0]
    capacities = list(CAPACITY.finditer(title))
    if len(capacities) > 1:
        return {}
    product = {}
    if capacities:
        capacity = capacities[0]
        product["capacity"] = f"{capacity[1]}G" if capacity[1] else f"{capacity[2]}T"
        prefix = title[:capacity.start()]
        if memory := MEMORY.search(prefix):
            product["memory"] = f"{memory[1]}G"
            prefix = prefix[:memory.start()]
        # Keep version suffixes on either side of the storage specification.
        title = prefix + " " + title[capacity.end():]
    location = set(REGION.findall(title))
    if len(location) == 1:
        product["location"] = location.pop()
    words = re.split(r"[\s，,|【】()（）]+", REGION.sub(" ", title))
    for field, known in (("color", COLOR_TOKENS), ("condition", CONDITION_TOKENS)):
        matches = set(words).intersection(known)
        if len(matches) == 1:
            product[field] = matches.pop()
            words = [word for word in words if word != product[field]]
    if product.get("condition") == "原机":
        product["original"] = True
    name = " ".join(words).strip(" -/")
    if not name or len(name) > 120:
        return product
    # The local catalog may cover only some generations. Keep explicit, complete
    # Apple names and the trade group's approved Pro/PM/Plus shorthand intact.
    model = _apple_model(name, product.get("location"))
    if model and not model.endswith(" Air"):
        product.update(brand="苹果", model=model)
    elif catalog and not name.isdecimal():
        try:
            result = trade_catalog_lookup(catalog.lookup, {"query": name}, [title])
            if result.get("match_type") in ("exact", "alias") and result.get("total") == 1 and not result.get("truncated"):
                candidate = result["candidates"][0]
                product.update(brand=candidate["brand"], model=candidate["model"])
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            pass
    return product


def _same_product(product, filters):
    if not product.get("model"):
        return False
    try:
        for branch in filter_branches(filters):
            if not branch.get("model"):
                continue
            expected = branch["model"]
            if product.get("brand") == "苹果":
                expected = _apple_model(expected) or expected
            if normalize_name(product["model"]) != normalize_name(expected):
                continue
            remaining = {key: value for key, value in branch.items() if key != "model"}
            if match_conditions(product, remaining) is True:
                return True
    except (TypeError, ValueError):
        return False
    return False


def _restock(trade, route, products):
    if trade is None:
        return None
    today = datetime.fromtimestamp(trade.clock(), BEIJING).date()
    # Read the source, current conditions and processing receipt together.
    # Release the database before requesting the model rewrite.
    with trade.store.transaction():
        for _, demand in purchase_posts(trade, route, day=today):
            for index, product in enumerate(products):
                if _same_product(product, demand["filters"]):
                    return index
    return None


def _duration(seconds):
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    parts = [f"{count} {unit}" for count, unit in ((hours, "小时"), (minutes, "分钟"), (seconds, "秒")) if count]
    return " ".join(parts)


def _labels(items, products):
    names = []
    for product in products:
        model = product.get("model", "").removeprefix("iPhone ")
        if product.get("brand") == "苹果":
            model = model.replace(" Pro Max", " PM")
        names.append(f"{model} {product.get('capacity', '')}".strip() if model else "")
    counts = Counter(names)
    # Collapse a repeated specification only when this sale covers the full post.
    # The speed and restock clauses still refer to individual source slots.
    complete = all(item.get("slot_count", len(items)) == len(items) for item in items)
    details = ""
    if complete and all(names) and len(counts) < len(names):
        details = "、".join(f"{count} 台 {name}" for name, count in counts.items())
    for index, (item, name) in enumerate(zip(items, names)):
        if item.get("slot_count", 1) > len(items) or counts[name] > 1 or not name:
            if item.get("slot_index") and item.get("slot_count", 1) > 1:
                names[index] = f"第{item['slot_index']}台 {name}".strip()
            elif not name:
                names[index] = "这台手机"
    return names, details or "、".join(names)


def model_writer(endpoint, model):
    def write(prompt, text):
        response = endpoint.request("POST", "/chat/completions", {
            "model": model, "stream": False, "max_tokens": 256,
            "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": text}]})
        choice, = response["choices"]
        if choice.get("finish_reason") not in (None, "stop"):
            return ""
        return choice["message"]["content"]
    return write


def _rewrite(writer, prompt, phrases, invitation):
    # Keep the noun phrases, elapsed times and action together as indivisible facts.
    variants = [line + invitation for phrase in phrases for line in (
        f"恭喜老板！{phrase}。", f"{phrase}，恭喜老板！", f"恭喜老板，{phrase}！")]
    if writer:
        instructions = ("\n请参考下列示例润色一条简短的群内成交祝贺，只输出正文。保留‘恭喜老板’、商品、"
                        "台数、时间和引导原意。可调换祝贺语顺序、标点，‘成交了’可改成‘已成交’，"
                        "‘出了’可改成‘卖出去了’，‘发出来’可改成‘发帖后’，末尾可加一个🎉或👏。")
        try:
            chosen = writer(prompt + instructions, "\n".join(variants)).strip()
            normalized = re.sub(r"[🎉👏]$", "", chosen).rstrip()
            normalized = normalized.replace("已成交", "成交了").replace("卖出去了", "出了")
            normalized = re.sub(r"发帖后(?= \d)", "发出来", normalized)
            if normalized.replace("！", "。") in [line.replace("！", "。") for line in variants]:
                return chosen, True
        except Exception:
            pass
    return variants[0], False


def compose_sale(trade, route, settings, items, number, writer=None):
    """Select verified claims, then let the model vary only the approved wording."""
    def due(kind):
        every = settings.get(f"{kind}_every", 3 if kind == "purchase" else 1)
        return settings.get(f"{kind}_enabled", True) and number % every == 0

    if not items:
        raise ValueError("成交播报需要已核实的商品")
    catalog = getattr(getattr(trade, "recognizer", None), "catalog", None)
    products = [_phone(item.get("commodity_title") or "", catalog) for item in items]
    names, details = _labels(items, products)
    types = []
    quick = [i for i, item in enumerate(items) if type(item.get("elapsed_seconds")) is int
             and 0 < item["elapsed_seconds"] <= settings.get("fast_minutes", 15) * 60]
    if quick and due("fast"):
        types.append("fast")
    elif due("normal"):
        types.append("normal")
    if len(items) == 1:
        name = names[0]
        subject = name if name.startswith(("第", "这台")) else f"这台 {name}"
        if "fast" in types:
            subject += f" 发出来 {_duration(items[0]['elapsed_seconds'])}就"
        elif subject[-1].isascii():
            subject += " "
        phrases = [f"{subject}成交了", f"{subject}出了"]
    else:
        phrases = [f"这批成交了 {len(items)} 台，{details}", f"这批出了 {len(items)} 台，{details}"]
        if "fast" in types:
            index = min(quick, key=lambda i: items[i]["elapsed_seconds"])
            speed = f"，其中 {names[index]} 发出来 {_duration(items[index]['elapsed_seconds'])}就出了"
            phrases = [phrase + speed for phrase in phrases]
    invitation = ""
    if due("purchase"):
        invitation = "想收同款的老板可以直接在群里发求购。"
        types.append("purchase")
    elif due("restock"):
        index = _restock(trade, route, products)
        if index is not None:
            target = "这款" if len(items) == 1 else f"{names[index]} 这个型号"
            invitation = f"今天有老板求过{target}，有货的可以发出来看看。"
            types.append("restock")
    text, ai = _rewrite(writer, settings.get("prompt", ""), phrases, invitation)
    return {"text": text, "types": types, "ai": ai}
