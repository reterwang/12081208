"""Ground purchase questions in catalog and current listing evidence."""

import math
import re
import unicodedata

from .alliance_specs import BRAND_PATTERN, COLORS


REASK = "请重新 @小助手 发完整求购。"
_FOLDABLES = {"华为": r"Mate\s*X|Pocket|Pura\s*X|nova\s*Flip", "三星": r"Z\s*(?:Fold|Flip)",
              "小米": r"Mix\s*(?:Fold|Flip)", "荣耀": r"Magic\s*(?:V|Flip)",
              "OPPO": r"Find\s*N", "vivo": r"X\s*(?:Fold|Flip)"}
_GRADE_ORDER = {"充新": 0, "靓机": 1, "小靓": 2, "小花靓": 3, "小花": 4, "大花": 5}
_FAULTS = re.compile(r"无法|不开机|不能开机|不充电|主板故障|变形|彩斑|黑斑|漏液|外碎|屏碎|摄像异常|进水|配件机|报废")
_LOCKED = re.compile(r"只要|限于|必须|只收|只看|非.+不可|不要|不接受|一分不加|不加价|不考虑|不(?:能)?超过|不超预算|预算不变|不议价|不(?:能)?低于|封顶|硬性")
_LOCK_PATTERNS = {
    "color": re.compile(r"(?:只要|只收|只看|必须是|不要|不接受|不考虑)\s*(?:其他|别的|换)?\s*(?:白|黑|蓝|金|银|粉|紫|绿|灰|红|黄|橙|原色|沙漠色|钛金属)[色款]?|(?:只要|只收|只看)\s*(?:原色|颜色不变)"),
    "price_max": re.compile(r"(?:预算|价格|价位|单台|最高|封顶).{0,10}(?:不能超过|不超过|不超|最多|上限|不加|不能加)|(?:不能超过|不超过|不超|封顶|不加价).{0,8}(?:预算|价格|\d{3,6})"),
    "battery_min": re.compile(r"(?:电池|电效).{0,10}(?:只要|至少|最低|不低于|必须|不接受|不考虑|不能低于)|(?:只要|必须|至少|不低于).{0,8}\d{2,3}\s*(?:电|%)"),
    "condition": re.compile(r"(?:成色|机况).{0,10}(?:只要|必须|不接受|不考虑|不能低于|不低于)|(?:只要|必须).{0,8}(?:靓机|充新|小靓|小花靓)"),
    "capacity": re.compile(r"(?:容量|内存).{0,10}(?:只要|必须|不能|不接受|不考虑)|(?:只要|必须).{0,8}\d{2,4}\s*[Gg]"),
}
_BUY_PREFIX = re.compile(r"^(?:请|麻烦)?(?:我|给我|帮我)?想?(?:求购|求|收|找|要|买|需要|谁有|有没有)\s*(?:[一两\d]*台|一个|个)?\s*")


def direct_foldable_ambiguity(request):
    """Keep an explicitly broad foldable request from becoming an invented model."""
    body = _BUY_PREFIX.sub("", unicodedata.normalize("NFKC", request)).strip()
    if not body or len(body) > 120 or re.search(r"[\r\n@]|://|------|引用|出售|出货|不要|不收|取消", request):
        return None
    fold = re.fullmatch(r"(.{1,8}?)\s*折[叠迭](?:屏)?(?:手机|机)?(?:[ 、,，的]*(?:样机|靓机|小花|小靓|大花|展示机))?[。?!？！]*", body)
    if fold and fold[1] in _FOLDABLES:
        return {"intent": "buy", "brand_source": "explicit", "model_name": fold[1] + "折叠屏",
                "filters": {"brand": fold[1]}}
    return None


def _label(value):
    if isinstance(value, str) and re.fullmatch(r"[\w +.（）()-]{1,40}", value) and not re.search(r"\d{7}", value):
        return value.strip()
    return ""


def clarification(intake, request, catalog):
    intent = intake.get("intent") or {}
    filters = intent.get("filters") or {}
    name = _label(intent.get("model_name"))
    brand = _label(filters.get("brand"))
    candidates = [entry for entry in intent.get("model_candidates", []) if isinstance(entry, dict)]
    if not candidates and name and not filters.get("model") and catalog and name.isdecimal():
        candidates = catalog.lookup(name, brand=brand).get("candidates", [])
    apple_numeric_default = False
    if name.isdecimal():
        candidates = [entry for entry in candidates if name in re.findall(r"\d+", _label(entry.get("model")))]
        apple_candidates = [entry for entry in candidates if _label(entry.get("brand")) == "苹果"]
        if not brand and apple_candidates:
            candidates = apple_candidates
            apple_numeric_default = True
    brands = list(dict.fromkeys(_label(entry.get("brand")) for entry in candidates))
    brands = [value for value in brands if value]
    if not brand and len(brands) > 1:
        brands.sort(key=lambda value: {"苹果": 0, "小米": 1}.get(value, 2))
        return {"field": "brand", "choices": brands[:2], "model_name": name,
                "question": f"你说的{name or '这款'}是{brands[0]}、{brands[1]}，还是其他品牌？"}
    models = [_label(entry.get("model")) for entry in candidates if not brand or entry.get("brand") == brand]
    foldable = re.search(r"折[叠迭]", request) and not intent.get("catalog_model_id")
    if foldable:
        brand = brand or next((value for value in _FOLDABLES if value in request), "")
        if brand in _FOLDABLES and catalog:
            records = getattr(catalog, "records", ())
            model_labels = set()
            for entry in records:
                if entry["brand"] == brand and re.search(_FOLDABLES[brand], entry["model"], re.I):
                    label = entry["model"].removeprefix(brand).strip(" ·")
                    label = re.sub(r"\s*(?:典藏版|鸿蒙NEXT先锋版|优享版|非凡大师|\([45]G\))$", "", label, flags=re.I)
                    model_labels.add(_label(label))

            def priority(value):
                patterns = ((5, r"Mate X(\d+)"), (4, r"Mate XT\s*(\d*)"),
                            (3, r"Pura X(?:\s+Max)?"), (2, r"nova Flip(?:\s+S)?"), (1, r"Pocket\s*(\d*)"))
                for rank, pattern in patterns:
                    match = re.fullmatch(pattern, value, re.I)
                    if match:
                        number = next((int(part) for part in match.groups() if part and part.isdigit()), 0)
                        return rank, number, value.casefold()
                return 0, 0, value.casefold()

            models = sorted((value for value in model_labels if value), key=priority, reverse=True)
    models = list(dict.fromkeys(model for model in models if model))[:3]
    if models and (foldable or (not filters.get("model") and not apple_numeric_default)):
        return {"field": "model", "choices": models,
                "question": f"{brand}具体想找哪款？比如{'、'.join(models)}，还是别的型号？"}
    if name and not filters.get("model") and not apple_numeric_default:
        return {"field": "model", "question": f"你说的{name}具体是哪款？麻烦带上品牌和型号。"}
    if filters.get("model"):
        if re.search(r"加价|能加|可以加", request):
            return {"field": "premium", "question": "哪些情况可以加价，最多能加到多少？"}
        if re.search(r"电池|电效|\d电", request):
            return {"field": "battery", "question": "电池最低接受多少，其他电池情况也考虑吗？"}
        if re.search(r"预算|价格|\d{3,5}元", request):
            return {"field": "price", "question": "单台预算上限是多少？"}
    return {}


def alternative(field, original, candidates, listings):
    options = []
    for item in candidates:
        specs = item.get("specs") or {}
        title, description = listings.get(item["id"], (item.get("title", ""), ""))
        if _FAULTS.search(f"{title} {description}"):
            continue
        value = specs.get(field)
        distance = 0
        if field in ("price_max", "battery_min"):
            value = item.get("price") if field == "price_max" else specs.get("battery_health")
            if type(value) not in (int, float) or not math.isfinite(value):
                continue
            if field == "price_max" and value > original:
                display = f"{value}元" if not float(value).is_integer() else f"{int(value)}元"
                question = f"同款看到有标价{display}的，预算能到这个价吗？"
            elif field == "battery_min" and 0 < value < original:
                display = f"{value:g}%"
                question = f"同款电池健康度{display}的也考虑吗？"
            else:
                continue
            distance = abs(value - original)
        elif (isinstance(value, str) and value != original and (
                field == "color" and value in COLORS.values()
                or field == "capacity" and re.fullmatch(r"\d{2,4}G", value)
                or field == "year" and re.fullmatch(r"20[12]\d", value)
                or field == "condition" and value in _GRADE_ORDER)):
            display = value + "款" if field == "year" else value
            question = f"同款有{display}的，能考虑吗？"
            if field == "condition" and original in _GRADE_ORDER:
                if value not in title + description or re.search(r"(?:不是|非|不算|达不到|不够)\s*" + re.escape(value), title + description):
                    continue
                distance = abs(_GRADE_ORDER[value] - _GRADE_ORDER[original])
        else:
            continue
        options.append((distance, {"field": field, "value": display, "target": value, "question": question}))
    return min(options, key=lambda option: option[0])[1] if options else {}


def adjustment_locked(request):
    return bool(_LOCKED.search(request))


def locked_fields(request):
    """Return only purchase constraints explicitly marked as non-negotiable."""
    return {field for field, pattern in _LOCK_PATTERNS.items() if pattern.search(request)}


CONDITION_LABELS = {"color": "颜色", "capacity": "容量", "memory": "运存", "condition": "成色",
                    "price_min": "最低价", "price_max": "预算上限", "price_prefer": "目标价",
                    "battery_min": "电池下限", "battery_max": "电池上限", "warranty_days_min": "保修天数下限",
                    "location": "地区版本", "purchase_channel": "渠道", "original": "原装要求",
                    "specs": "颜色和容量的搭配", "constraints": "没核准的条件"}


def condition_question(field, filters):
    label = CONDITION_LABELS.get(field)
    if not label:
        return {}
    if field == "specs":
        return {"field": field, "question": "这次想先看哪种颜色和容量的搭配？"}
    if field == "constraints":
        return {"field": field, "question": "机型记下了，其他要求里哪些是必须满足的？"}
    target = filters.get(field)
    if target is None:
        return {"field": field, "question": f"这次的{label}怎么定？"}
    if field == "original":
        value = "全原" if target else "非原装"
    elif type(target) in (int, float):
        unit = "元" if field.startswith("price_") else "%" if field.startswith("battery_") else "天"
        value = f"{target}{unit}" if not float(target).is_integer() else f"{int(target)}{unit}"
    else:
        value = target
    return {"field": field, "target": target, "value": value, "question": f"{label}按{value}找，对吗？"}


def short_answer(evidence):
    value = evidence.get("value")
    if value:
        return f"再 @小助手 回「{value}可以」就行。"
    label = {**CONDITION_LABELS, "brand": "品牌", "model": "型号", "budget_base": "预算上限",
             "brand_conflict": "正确的品牌或型号"}
    return "再 @小助手 补一下" + label.get(evidence.get("field"), "这一项") + "就行。"


def _validate_result(text, kind):
    if (len(text) > 100 or re.search(r"[?？@a-z]|能否|要不要|考虑|接受|吗|告诉|回复|重发|再发|补充|换个|加价|放宽|调整|"
                                    r"通知|跟进|留意|盯着|到货|链接|合集|发货|保证|全网|市场|报价|元|块钱|台|折叠屏|"
                                    r"预算|价格|价位|成色|电池|容量|颜色|型号|机型|屏幕|品牌|运存|维修|便宜|重新发|"
                                    rf"{BRAND_PATTERN}", text, re.I) or any(color in text for color in COLORS.values())):
        return None, "invalid_result_reply"
    if re.search(r"有货|无货|没货|现货|库存|售罄|卖完|在售|在架|有符合|有合适|有匹配|可以推荐", text.replace("没有", "没")):
        return None, "unverified_stock_status"
    empty = re.search(r"(?:没|未|暂无)(?:有|能)?(?:找到|查到|搜到|碰到|匹配|符合|合适|满足|筛到)", text)
    uncertain = re.search(r"无法|不能|不好|不确定|不清楚|还没|未能|暂未核实|不全|不够[齐全]|不完整|不齐|不足|缺失|待核实|没法|看不准", text)
    declined = re.search(r"(?:没|未|暂无)(?:有|能)?(?:挑|选|筛|合适|适合|推荐)|不推荐|不太合适", text)
    if kind == "partial":
        valid = uncertain and not empty and re.search(r"信息|资料|核实|确认|核准|判断", text)
    elif kind == "declined":
        valid = declined and re.search(r"推荐|挑到|选到|筛到|不勉强推", text) and not re.search(r"没找到|没有符合|没查到|无法核实", text)
    else:
        valid = kind == "empty" and empty and not re.search(r"无法|信息不|资料不|不确定|待核实|不推荐", text)
    return (text, None) if valid else (None, "unverified_stock_status")


def validate_reply(reply, evidence, kind, request, *, continuing=False, informational=False, result_only=False):
    if not isinstance(reply, str) or not reply.strip():
        return None, "missing_reply"
    text = re.sub(r"@\s*(?:侠客联盟AI助手|(?:侠客联盟-AI)?小助手)", "@小助手", reply.strip())
    if (len(text) > 300 or any(not char.isprintable() and char not in "\r\n" for char in text)
            or re.search(r"://|www\.|@|\d{7,}|加微信|私聊|已下单|保证有货", text.replace("@小助手", ""), re.I)):
        return None, "unsafe_or_invalid_reply"
    choices = evidence.get("choices", [])
    compact = re.sub(r"\s", "", text).casefold().replace("iphone", "苹果")
    if choices and sum(re.sub(r"\s", "", choice).casefold().replace("iphone", "苹果") in compact
                       for choice in choices) < min(len(choices), 2):
        return None, "missing_choices"
    if evidence.get("field") == "brand_conflict":
        model = evidence["model_name"].removeprefix(evidence["candidate_brand"])
        if re.sub(r"\s", "", model).casefold().replace("iphone", "苹果") not in compact:
            return None, "missing_choices"
    number_source = (" ".join([request, *choices]) if kind in ("guide", "clarify") else evidence.get("value", ""))
    numbers = r"\d+(?:\.\d+)?"
    if not set(re.findall(numbers, text)).issubset(re.findall(numbers, number_source)):
        return None, "unverified_number"
    if result_only:
        return _validate_result(text, kind)
    if kind in ("partial", "declined") and re.search(r"没货|无货|没有货|没找到|卖完|售罄|有现货|有货", text):
        return None, "unverified_stock_status"
    if evidence.get("value"):
        value = evidence["value"].casefold()
        if value.rstrip("元%") not in compact or re.search(r"无货|已售罄|有现货|没有货|在售|下单|保证|现货", text):
            return None, "unverified_alternative"
        if "最低价" in text and evidence["field"] != "price_min":
            return None, "unverified_alternative"
        if evidence["field"] == "price_max" and ("%" in text or not re.search(r"元|块|预算|价|钱", text)):
            return None, "unverified_alternative"
        if evidence["field"] == "battery_min" and not re.search(r"%|电", text):
            return None, "unverified_alternative"
    if evidence.get("field") == "flexibility" and re.search(r"\d|有货|无货|报价|现货", text):
        return None, "unverified_alternative"
    if evidence.get("field") == "locked" and re.search(r"调整|放宽|提高|加价|接受|考虑|能到|可到|预算|容量|成色", text):
        return None, "conflicts_with_hard_condition"
    if informational:
        if (re.search(r"[?？@]|请|麻烦|回复|再发|补充|告诉|多少|哪|什么|是否|考虑|确认一下|说下|吗|呢|库存|有货|无货|没货|现货|\d", text)
                or not re.search(r"求购|找货|查货|手机|平板", text)):
            return None, "unexpected_prompt"
        return text, None
    if continuing:
        if (re.search(r"完整|一次说清|全部条件|重发|重新发|发全|写全|保证|现货|没货|无货|有货|售罄|库存", text)
                or len(re.findall("[?？]", text)) > 1):
            return None, "invalid_turn_guidance"
        topic = evidence.get("field")
        if kind == "clarify" and topic in CONDITION_LABELS and topic != "constraints":
            if re.search(r"品牌|型号|机型|哪款", text):
                return None, "unrelated_question"
            if not evidence.get("value") and not re.search({
                    "price_max": "预算|上限|最高", "price_min": "起价|最低|下限", "battery_min": "电池|电效",
                    "battery_max": "电池|电效", "specs": "颜色.*容量|容量.*颜色"}.get(topic, CONDITION_LABELS[topic]), text):
                return None, "unrelated_question"
            if topic == "price_min" and re.search(r"上限|以内|以下|最高", text) or topic == "price_max" and re.search(r"下限|以上|最低", text):
                return None, "unrelated_question"
            if topic == "battery_min" and re.search(r"上限|以下|最高", text) or topic == "battery_max" and re.search(r"下限|以上|最低", text):
                return None, "unrelated_question"
        related = {"price_min": "price_max", "price_prefer": "price_max", "battery_max": "battery_min",
                   "budget_base": "price_max", "memory": "capacity"}.get(topic, topic)
        for field, pattern in (("price_max", r"预算|价格|加价|多少钱"), ("battery_min", r"电池|电效"),
                               ("color", r"颜色|换色"), ("condition", r"成色|机况"), ("capacity", r"容量|内存")):
            if related != field and not (topic == "specs" and field in {"color", "capacity"}) and re.search(pattern, text):
                return None, "unrelated_question"
        if topic == "color" and any(color in text and color not in evidence.get("value", "") for color in COLORS.values()):
            return None, "unverified_alternative"
        if not re.search(r"[?？]|哪|什么|是否|多少|能否|考虑|接受|确认|补充|说下|说一下", text):
            return None, "missing_question"
        if "@小助手" not in text:
            text = text.rstrip("，, ") + ("" if text.endswith(("。", "？", "！", "?", "!")) else "。") + short_answer(evidence)
    elif "@小助手" not in text:
        text = text.rstrip("，, ") + ("" if text.endswith(("。", "？", "！", "?", "!")) else "。") + REASK
    else:
        if not re.search(r"再|重新|重发|新消息|另发", text):
            text = text.replace("@小助手", "重新 @小助手", 1)
        if not re.search(r"完整|一[起次并]|全[部都]|说全|写全|发全|带上.*(?:需求|条件)", text):
            text = text.rstrip("。，, ") + "，把完整需求一起发来。"
    if len(text) > 300:
        return None, "reply_contract_exceeded_limit"
    return text, None
