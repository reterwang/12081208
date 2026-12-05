"""Source-bound seller extraction is evidence, never verified inventory."""
from __future__ import annotations

from copy import deepcopy
import math
import re
import unicodedata

from jsonschema import Draft202012Validator, validators

from .contracts import normalize_filters
from .inbound import extract_source_links
from .phone_catalog import normalize_name
from .purchase import PURCHASE_INTENT_SCHEMA, validate_catalog_evidence


SELLER_CATALOG_FIELDS = frozenset({
    "brand_source", "model_name", "catalog_model_id", "memory", "version", "filters", "quantity", "reason",
    "model_confirmation", "model_candidates",
})
SELLER_INTENT_SCHEMA = {
    "type": "object", "properties": {
        **{name: deepcopy(schema) for name, schema in PURCHASE_INTENT_SCHEMA["properties"].items()
           if name in SELLER_CATALOG_FIELDS},
        "intent": {"type": "string", "enum": ["sell"]},
        "needs_review": {"type": "boolean"},
        "filters": {"type": "object", "properties": {
            name: deepcopy(PURCHASE_INTENT_SCHEMA["properties"]["filters"]["properties"][name])
            for name in ("brand", "model", "capacity", "color", "condition")}, "additionalProperties": False},
        "quoted_price": {"type": "number", "minimum": 0},
        **{name: {"type": "string", "minLength": 1, "maxLength": maximum}
           for name, maximum in (("item_text", 10000), ("price_evidence", 1000), ("quantity_evidence", 1000))},
        "condition_notes": {"type": "array", "maxItems": 20, "uniqueItems": True,
                            "items": {"type": "string", "minLength": 1, "maxLength": 1000}},
        "attributes": {"type": "object", "minProperties": 1, "properties": {
            "battery_health": {"type": "number", "minimum": 0, "maximum": 100},
            "original": {"type": "boolean"},
            "location": {"type": "string", "minLength": 1, "maxLength": 200},
            "purchase_channel": {"type": "string", "minLength": 1, "maxLength": 200},
            "warranty_days": {"type": "integer", "minimum": 0},
        }, "additionalProperties": False},
        "attribute_evidence": {"type": "object", "minProperties": 1, "maxProperties": 5,
                               "additionalProperties": {"type": "string", "minLength": 1, "maxLength": 1000}},
        "source_message_ids": {"type": "array", "minItems": 1, "maxItems": 1,
                               "items": {"type": "string", "minLength": 1, "maxLength": 200}},
        "source_links": {"type": "array", "maxItems": 100, "uniqueItems": True,
                         "items": {"type": "string", "minLength": 1, "maxLength": 65536}},
        "product_ids": {"type": "array", "maxItems": 100, "uniqueItems": True,
                        "items": {"type": "string", "minLength": 1, "maxLength": 200}},
    }, "required": ["intent", "brand_source", "model_name", "source_message_ids", "source_links"],
    "dependentRequired": {"attributes": ["attribute_evidence"], "attribute_evidence": ["attributes"]},
    "additionalProperties": False,
}
SELLER_PROMPT = """
明确卖货逐项保留brand_source、model_name原词、catalog_model_id、version和已说明的规格，先使用同一lookup_phone_models工具查目录。
每项source_message_ids恰好一个原消息，source_links逐字保留该原帖链接，不从其他消息借链接。没有链接仍提交原提取供人工核实。
item_text必须逐字摘取该件商品的连续原文，包含原机型及该件规格、报价和机况，不跨另一件商品。同一帖多件分别给item_text，允许共用原消息及原链接。
quoted_price附price_evidence，quantity附quantity_evidence；证据逐字选自该商品item_text且数值和语义一致。没说数量不默认1，电池、容量、总价或其它商品报价不能当单价或数量。
总价、总计、合计、打包价及整批金额只保留原话，不能作为quoted_price，也不自行按数量换算单价；原文另有明确单价时只核对该单价证据。
condition_notes逐字保留本商品机况。attributes可提battery_health、original、location、purchase_channel、warranty_days，每字段用attribute_evidence同名字段逐字给依据。
换屏、换电芯不能当original=true；国行为location，不是渠道。多台电池、数量或报价不能明确配对时needs_review=true，保留reason，省略不能核实的值，不猜。
提取是自报证据，不代表可售或库存核实；继续保留已有求购、修改、取消、完成、售出、客服、澄清和聊天分流。
"""


def _finite_number(_checker, value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and (isinstance(value, int) or math.isfinite(value)))


_SELLER_VALIDATOR = validators.extend(Draft202012Validator, type_checker=(
    Draft202012Validator.TYPE_CHECKER.redefine("number", _finite_number)
    .redefine("integer", lambda _checker, value: type(value) is int)
))(SELLER_INTENT_SCHEMA)
_AMOUNT = r"(?:0|[1-9]\d*)(?:\.\d{1,2})?"
_PRICE = re.compile(r"(?:报价|单价|售价|卖价|标价|价格|价钱|够卖|💰|￥|¥)\s*[:：为是]?\s*(?P<prefix>" + _AMOUNT + r")"
                    r"|(?<![\d.])(?P<suffix>" + _AMOUNT + r")\s*(?:元|块钱?|💰|￥|¥)")
_TOTAL_PRICE = re.compile(r"总(?:价格?|报价|售价|金额|计|共|额)|合(?:计|共)|共计|一共|打包|整批|整包|一起(?:价|卖|出售)|全部(?:价|报价)"
                         r"|共\s*(?:报价|价格|价)?\s*[:：为是]?\s*(?:￥|¥|💰)?\s*" + _AMOUNT + r"\s*(?:元|块)")
_UNIT_PRICE = re.compile(r"(?:单价|每(?:台|部|个)(?:的)?(?:报价|售价|价格|卖价|价)?|单(?:台|部|个)(?:报价|售价|价格|卖价|价)?)"
                        r"\s*[:：为是]?\s*(?:￥|¥|💰)?\s*$")
_QUANTITY = re.compile(r"(?<![\d.])(?P<amount>\d+|[零一二两三四五六七八九十百千万]+)\s*(?:台|部|个)")
_BATTERY = re.compile(r"(?:电池(?:健康度?|寿命|效率)?|🔋)\s*[:：为是]?\s*(?P<amount>" + _AMOUNT + r")\s*%?")
_WARRANTY = re.compile(r"(?:剩余保修|保修剩余|保修|在保|余保)\s*[:：为是]?\s*(?P<amount>\d+)\s*天")
_AMBIGUOUS_NUMBER = re.compile(r"^\s*(?:[/／~～至到]\s*\d|[.+\d]|起|左右|以上|以下|以内|多|余|不到|万|千|百|[kw])")
_NEGATION = re.compile(r"(?:不|没|非|无|未|不是|并非|至少|最多|大约|约|原价|原来|之前)\s*(?:数量)?\s*$")
_REPAIR = re.compile(r"换(?:过)?(?:屏|电池|电芯|主板|后盖)|更换|有修|维修|非原装|非原机|不是原机")
_ORIGINAL = re.compile(r"全原(?:装)?|原装|原机")


def _text(value):
    return unicodedata.normalize("NFKC", value).casefold()


def _chinese_count(value):
    if value.isdecimal():
        return int(value)
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    total, section, digit, previous_unit, previous_digit = 0, 0, 0, 10000, False
    for character in value:
        if character in digits:
            if character == "零" and not digit:
                previous_digit = False
                continue
            if previous_digit:
                return None
            digit = digits[character]
            previous_digit = True
        elif character == "万":
            if total:
                return None
            total += (section + digit) * 10000
            section, digit, previous_unit, previous_digit = 0, 0, 10000, False
        else:
            unit = {"十": 10, "百": 100, "千": 1000}[character]
            if unit >= previous_unit:
                return None
            section += (digit or 1) * unit
            digit = 0
            previous_unit, previous_digit = unit, False
    return total + section + digit


def _amounts(pattern, text, *, count=False):
    values = []
    normalized = _text(text)
    for match in pattern.finditer(normalized):
        prefix, suffix = normalized[:match.start()], normalized[match.end():]
        if pattern is _PRICE and _TOTAL_PRICE.search(normalized):
            amount_start = match.start("prefix" if match["prefix"] is not None else "suffix")
            if not _UNIT_PRICE.search(normalized[:amount_start]):
                continue
        if (_NEGATION.search(prefix) or _AMBIGUOUS_NUMBER.search(suffix)
                or count and re.search(r"每(?:一)?\s*$", prefix)
                or pattern is _PRICE and re.match(r"\s*(?:台|部|个|g(?:b)?|t(?:b)?|%|天)", suffix, re.IGNORECASE)):
            return None
        token = next(token for token in match.groups() if token is not None)
        values.append(_chinese_count(token) if count else float(token))
    return values


def _numeric_evidence(value, evidence, item_text, pattern, *, count=False):
    if not isinstance(evidence, str) or evidence not in item_text:
        return False
    item_values = _amounts(pattern, item_text, count=count)
    evidence_values = _amounts(pattern, evidence, count=count)
    return bool(item_values and evidence_values and set(item_values) == set(evidence_values) == {value})


def _affirmed_fragment(fragment, text):
    return any(not _NEGATION.search(text[:match.start()])
               for match in re.finditer(re.escape(fragment), text))


def _attribute_matches(name, value, evidence, item_text):
    if evidence not in item_text:
        return False
    if name in {"battery_health", "warranty_days"}:
        return _numeric_evidence(value, evidence, item_text, _BATTERY if name == "battery_health" else _WARRANTY)
    if name == "original":
        if value:
            return bool(_ORIGINAL.search(evidence) and not _REPAIR.search(item_text)
                        and any(_affirmed_fragment(match[0], item_text) for match in _ORIGINAL.finditer(evidence)))
        return bool(_REPAIR.search(evidence) and not _ORIGINAL.search(_REPAIR.sub("", item_text))
                    and any(_affirmed_fragment(match[0], item_text) for match in _REPAIR.finditer(evidence)))
    if (value not in evidence or not _affirmed_fragment(value, evidence)
            or not _affirmed_fragment(value, item_text)):
        return False
    if name == "location":
        return bool(re.search(r"国行|美版|港版|日版|韩版|欧版|海外版|大陆版|台湾版|地区|所在地", evidence))
    if name == "purchase_channel":
        return bool(re.search(r"卡贴|有锁|无锁|官网|官方|京东|天猫|淘宝|拼多多|渠道|资源机|零售机|监管机|展示机", evidence))
    return False


def _specification_matches(name, value, item_text):
    if name in {"color", "condition"}:
        return value in item_text and _affirmed_fragment(value, item_text)
    source = _text(item_text)
    paired = list(re.finditer(r"(?<![\d.])(\d+)\s*(?:g(?:b)?)?\s*\+\s*(\d+)\s*(?:g(?:b)?)?(?!\d)", source))
    values = [match[1 if name == "memory" else 2] + "G" for match in paired]
    if name == "memory":
        values.extend(match[1] + "G" for match in re.finditer(r"(?:运行内存|运存|ram)\s*[:：为是]?\s*(\d+)\s*(?:g(?:b)?)?", source))
    else:
        for match in paired:
            source = source.replace(match[0], " ")
        source = re.sub(r"(?:运行内存|运存|ram)\s*[:：为是]?\s*\d+\s*(?:g(?:b)?)?", " ", source)
        values.extend(match[0] for match in re.finditer(r"(?<![\d.])\d+\s*[gt](?:b)?(?![a-z\d])", source))
        values.extend(match[1] + "G" for match in re.finditer(r"(?:容量|存储|储存)\s*[:：为是]?\s*(\d+)(?!\d)", source))
    expected = normalize_filters({name: value})[name]
    return expected in [normalize_filters({name: candidate})[name] for candidate in values]


def _item_reasons(intent, lookups, messages, *, shared_source, catalog_status, other_models, duplicated_item):
    identifiers = intent.get("source_message_ids", [])
    sources = [message for message in messages if isinstance(identifiers, list) and len(identifiers) == 1
               and message.get("message_id") == identifiers[0]]
    text = sources[0]["text"] if len(sources) == 1 and isinstance(sources[0].get("text"), str) else ""
    materials = [text, *sources[0].get("image_texts", [])] if len(sources) == 1 else []
    if not _SELLER_VALIDATOR.is_valid(intent):
        return ["seller_schema_invalid"], text
    if not any(materials):
        return ["source_unverified"], ""
    reasons = ["recognition_ambiguous"] if intent.get("needs_review") else []
    links = intent["source_links"]
    if not links:
        reasons.append("product_link_missing")
    elif links != extract_source_links(text) or len(links) != 1:
        reasons.append("source_ambiguous")
    item_text = intent.get("item_text", "" if shared_source else text)
    if (not item_text or not any(item_text in material for material in materials if material)
            or normalize_name(intent["model_name"]) not in normalize_name(item_text)):
        return list(dict.fromkeys([*reasons, "item_evidence_unverified"])), text
    model_name, normalized_item = normalize_name(intent["model_name"]), normalize_name(item_text)
    if (duplicated_item or shared_source and (sum(material.count(item_text) for material in materials) != 1 or normalized_item.count(model_name) != 1)
            or any(other not in model_name and other in normalized_item for other in other_models if other)
            or any(not _specification_matches(name, value, item_text) for name, value in intent.get("filters", {}).items()
                   if name in {"capacity", "color", "condition"})
            or "memory" in intent and not _specification_matches("memory", intent["memory"], item_text)):
        reasons.append("item_evidence_unverified")
    if any(note not in item_text for note in intent.get("condition_notes", [])):
        reasons.append("condition_evidence_unverified")
    attributes, evidence = intent.get("attributes", {}), intent.get("attribute_evidence", {})
    if (attributes.keys() != evidence.keys()
            or any(not _attribute_matches(name, value, evidence.get(name, ""), item_text) for name, value in attributes.items())):
        reasons.append("attribute_evidence_unverified")
    source_lookups = [lookup for lookup in lookups if normalize_name(lookup.get("query", ""))
                     and normalize_name(lookup["query"]) in model_name
                     and normalize_name(lookup["query"]) in normalized_item]
    catalog_intent = {key: item for key, item in intent.items() if key in SELLER_CATALOG_FIELDS}
    catalog_intent["intent"] = "buy"
    try:
        validate_catalog_evidence({"intents": [catalog_intent]}, source_lookups, item_text)
        if not intent.get("catalog_model_id"):
            raise ValueError("seller model is unresolved")
        version = normalize_name(intent.get("version", "")).replace("+", "plus")
        selected_model = normalize_name(intent.get("filters", {}).get("model", "")).replace("+", "plus")
        if version and (not selected_model.endswith(version) or selected_model == version):
            raise ValueError("seller version does not match its model")
    except (ValueError, KeyError, TypeError):
        reasons.append("catalog_unavailable" if catalog_status.get("state") in {"unavailable", "not_configured"}
                       else "model_unresolved")
    for field, evidence, pattern, reason in (
            ("quoted_price", "price_evidence", _PRICE, "price_evidence_unverified"),
            ("quantity", "quantity_evidence", _QUANTITY, "quantity_evidence_unverified")):
        if field in intent:
            if not _numeric_evidence(intent[field], intent.get(evidence), item_text, pattern, count=field == "quantity"):
                reasons.append(reason)
    return list(dict.fromkeys(reasons)), text


def _serializable_evidence(value):
    if isinstance(value, float) and not math.isfinite(value):
        return {"invalid_number": "NaN" if math.isnan(value) else "Infinity" if value > 0 else "-Infinity"}
    if isinstance(value, dict):
        return {key: _serializable_evidence(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serializable_evidence(item) for item in value]
    return deepcopy(value)


def seller_result(intents, *, model, catalog_sha256, catalog_status, lookups, messages):
    sells = [(index, intent) for index, intent in enumerate(intents) if intent.get("intent") == "sell"]
    if not sells:
        return {"intents": intents}
    items, effective = [], []
    for index, intent in enumerate(intents):
        if intent.get("intent") != "sell":
            effective.append(intent)
            continue
        shared_source = sum(other.get("source_message_ids") == intent.get("source_message_ids") for _, other in sells) > 1
        reasons, text = _item_reasons(intent, lookups, messages, shared_source=shared_source, catalog_status=catalog_status,
                                     other_models=[normalize_name(other.get("model_name", "")) for _, other in sells
                                                   if other is not intent and isinstance(other.get("model_name", ""), str)],
                                     duplicated_item=shared_source and sum(
                                         other.get("source_message_ids") == intent.get("source_message_ids")
                                         and other.get("item_text") == intent.get("item_text") for _, other in sells) > 1)
        references = {key: deepcopy(intent[key]) if isinstance(intent.get(key), list)
                      and all(isinstance(value, str) and value for value in intent[key]) else []
                      for key in ("source_message_ids", "source_links")}
        item = {"intent_index": index, **references, "source_text": text,
                "status": "needs_review" if reasons else "recognized", "reasons": reasons, "raw_intent": _serializable_evidence(intent)}
        source = next((message for message in messages if references["source_message_ids"] == [message.get("message_id")]), {})
        if source.get("image_texts"):
            indexes = [index for index, material in enumerate(source["image_texts"]) if intent.get("item_text") and intent["item_text"] in material]
            item.update(source_kind="image" if indexes else "text", source_image_indexes=indexes)
        if not reasons:
            converted = deepcopy(intent)
            converted["filters"] = normalize_filters({**intent.get("filters", {}),
                **({"memory": intent["memory"]} if "memory" in intent else {})})
            item["effective_intent"] = converted
            effective.append(converted)
        items.append(item)
    reasons = list(dict.fromkeys(reason for item in items for reason in item["reasons"]))
    intake = {"status": "needs_review" if reasons else "recognized", "model": model,
              "catalog_sha256": catalog_sha256, "catalog_status": dict(catalog_status),
              "intents": [_serializable_evidence(intent) for _, intent in sells], "items": items, "reasons": reasons,
              "lookups": [{key: lookup[key] for key in ("query", "match_type", "total", "truncated", "brand_policy")
                           if key in lookup} for lookup in lookups]}
    if reasons:
        intake["failures"] = [{"intent_index": item["intent_index"], "reasons": item["reasons"]}
                              for item in items if item["reasons"]]
    return {"intents": effective, "seller_intake": intake}
