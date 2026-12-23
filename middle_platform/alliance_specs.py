"""Normalize evidence once when importing alliance listings, before recall."""

from __future__ import annotations

import re
import unicodedata

from .contracts import normalize_filters
from .phone_catalog import normalize_name
from .tablet_specs import ACCESSORIES, TABLET_MARKER, tablet_capacity_text, tablet_scope


SPEC_TYPES = {
    "category": "TEXT", "model_id": "TEXT", "year": "TEXT", "screen_size": "TEXT", "network": "TEXT", "platform": "TEXT",
    "brand": "TEXT", "model": "TEXT", "memory": "TEXT", "capacity": "TEXT", "color": "TEXT",
    "condition": "TEXT", "battery_health": "INTEGER", "original": "INTEGER", "location": "TEXT",
    "purchase_channel": "TEXT", "warranty_days": "INTEGER",
}
BRANDS = {
    "iphone": "苹果", "apple": "苹果", "苹果": "苹果", "小米": "小米", "xiaomi": "小米",
    "华为": "华为", "huawei": "华为", "redmi": "红米", "红米": "红米", "荣耀": "荣耀", "honor": "荣耀",
    "三星": "三星", "samsung": "三星", "一加": "一加", "oneplus": "一加", "vivo": "vivo", "oppo": "oppo",
    "iqoo": "vivo", "realme": "真我", "真我": "真我", "魅族": "魅族", "meizu": "魅族",
}
BRAND_PATTERN = "|".join(BRANDS)
BRAND_PREFIX = re.compile(rf"^({BRAND_PATTERN})")
MODEL_SEPARATORS = re.compile(r"[-_‐‑–—/·【】()\[\]「」]+|\.(?!\s*\d)")
VERSION = r"pro\s*max|pro\s*\+|ultra|pro|plus|max|mini|air|pm|p|e|s|青春版|至尊版"
NON_MODEL_SUFFIX = r"\s*(?:\.\s*\d|系统|ios\b|元|块|台(?!版)|个|部|件|折|%|人民币|美元|港币|rmb\b)"
MODEL_END = rf"(?![a-z0-9+]|{NON_MODEL_SUFFIX}|\s*(?:{VERSION}|(?:标准|探索|卫星|典藏|旗舰)版)(?![a-z0-9]))"
PHONE = re.compile(
    rf"(?<![a-z0-9])(?P<brand>{BRAND_PATTERN})\s*(?:iphone\s*)?"
    rf"(?P<model>(?:(?:galaxy|mate|nova|pura|find|magic|note|reno|mix|fold|flip|iqoo)\s*)?"
    rf"[a-z]{{0,2}}\s*\d{{1,4}}(?:\s*(?:rs\s*非凡大师|非凡大师|rs|{VERSION}))?(?:\s*[45]g)?)"
    rf"{MODEL_END}"
)
APPLE_SHORT = re.compile(rf"(?<![a-z0-9.])\d{{1,2}}\s*(?:pro\s*max|pro|pm|p|plus|air){MODEL_END}")
SHORT_TITLE = re.compile(rf"^(?:国行\s*)?(\d{{1,2}}(?:\s*(?:{VERSION}))?){MODEL_END}(?=$|[\s/-])")
CASE = r"手机壳|保护壳|手机套|保护套|钢化膜"
OTHER_PRODUCTS = re.compile(rf"ipad|平板|airpods|watch|{CASE}|模型机", re.I)
STORAGE = r"(?:32|64|128|256|512|1024|2048|4096)\s*gb?|[124]\s*tb?"
CAPACITY = re.compile(rf"(?<!\d)({STORAGE})(?![a-z0-9])")
MEMORY_JOIN = r"(?:\+\+(?=\s*(?:32|64|128|256|512|1024|2048|4096)(?!\d))|\+|➕\ufe0f?)"
EXCLUDED_STORAGE = re.compile(
    rf"(?:非|不是|并非|不含|(?:可|支持)?扩(?:容|展)?(?:到|至)?)\s*[:：]?\s*(?:\d{{1,2}}\s*g?\s*{MEMORY_JOIN}\s*)?"
    rf"({STORAGE}|32|64|128|256|512|1024|2048|4096)(?![a-z0-9])"
)
BARE_CAPACITY = re.compile(
    rf"^(?:国行\s*)?(?:{BRAND_PATTERN})?\s*(?:iphone\s*)?\d{{1,2}}(?:\s*(?:{VERSION}))?"
    r"[\s/-]+(32|64|128|256|512|1024|2048)(?=$|\s|[黑白银金灰蓝紫红绿粉青米橙黄])"
)
MEMORY_PAIR = re.compile(rf"(?<!\d)(\d{{1,2}})\s*(?:gb?)?\s*{MEMORY_JOIN}\s*(\d{{2,4}})(?:\s*gb?)?(?![a-z0-9]|\s*(?:元|块|毫安))")
MEMORY_LABEL = re.compile(r"(?:运行内存|运存|ram)\s*[:：]?\s*(\d{1,2})(?:\s*gb?)?(?![a-z0-9])")
BATTERY = re.compile(r"(?<!充)(?:电池(?:健康(?:度)?)?|电|电效|🔋)\s*[:：]?\s*(\d{1,3})(?![\d./]|\s*mah)")
WARRANTY = re.compile(r"(?:保修|质保|在保)(?:剩余|剩|还有)?\s*[:：]?\s*(\d{1,4})\s*天")
ORIGINAL = re.compile(r"(?:(?:非|不是|不)\s*)?(?:全原装?|纯原装?(?!装|色)|原装|原机(?!型))|换屏|换电池|换电芯")
LOCATION = re.compile(r"国行|港版|美版|日版|韩版|欧版|台版|澳版|加版|国际版")
CHANNEL = re.compile(r"无卡贴|非卡贴|卡贴|官方渠道|官网|京东|天猫|直营店")
COLORS = {
    alias: color + "色" for color in "黑白银金灰蓝紫红绿粉青米橙黄"
    for alias in (color, color + "色")
}
COLORS.update({
    "白色钛金属": "白色", "白钛": "白色", "黑色钛金属": "黑色", "黑钛": "黑色",
    "原色钛金属": "原色", "原色": "原色", "蓝色钛金属": "蓝色", "蓝钛": "蓝色",
    "深空黑": "深空黑", "深空灰": "深空灰", "曜石黑": "曜石黑", "星光色": "星光色",
    "沙漠色钛金属": "沙漠色", "沙漠色": "沙漠色", "宇宙橙": "宇宙橙", "深蓝色": "深蓝色",
})
COLOR_PATTERN = re.compile("|".join(sorted(COLORS, key=len, reverse=True)))
ACCESSORY = r"充电线|数据线|充电器|充电头|耳机|充电宝"
PART_OR_ACCESSORY = rf"(?:{ACCESSORY}|{CASE}|配件|充电|包装|盒子?|屏幕?|电池|电芯|主板|摄像头|边框|后盖|机?壳)"
UNCERTAIN_ORIGINAL = r"是否|疑似|可能|不保(?:证)?|不确定|不清楚|不知道|不详|未知|待确认|待验"
ORIGINAL_PREFIX = re.compile(
    rf"(?:赠品|赠|送|带|含|配|不要求|不要|无需|{UNCERTAIN_ORIGINAL}|{PART_OR_ACCESSORY}\s*(?:都|均|全部)?)\s*(?:是|为|:)?\s*$")
ORIGINAL_SUFFIX = re.compile(
    rf"\s*(?:的\s*)?(?:\?|吗|与否|{UNCERTAIN_ORIGINAL}|"
    rf"(?:(?:{COLOR_PATTERN.pattern}|手机|全套|快充|无线|\d+\s*w)\s*)?{PART_OR_ACCESSORY})")
NEXT_HANDSET_FIELD = re.compile(rf"\s+(?:{BATTERY.pattern}|屏幕?\s*(?:无|没|有|正常|完好))")
NON_HANDSET_PREFIX = re.compile(
    rf"(?:赠|送|非|不是|无|换|改|配|(?:屏幕?|边框|{ACCESSORY})(?:上)?(?:有|带有|出现|为|是|呈)?)\s*[:：]?\s*$")
NON_HANDSET_SUFFIX = re.compile(
    rf"\s*(?:的\s*)?(?:(?:手机)?(?:壳|套|膜|屏(?!幕?(?:上|有|带|出现))|边框)|(?:原装|快充)?(?:{ACCESSORY})|"
    r"(?:小|大|细)?(?:斑|点|条纹|竖线|横线|划痕|坏点|色块))")
GIFT_CASE = re.compile(rf"(?:附赠|赠送|加送|赠品|赠|送)\s*[:：]?\s*[一两二\d]*[个只张件]?\s*"
                       rf"(?:原装|全新)?\s*({COLOR_PATTERN.pattern})?\s*(?:透明|硅胶)?\s*(?:{CASE})")


def without_gifts(text):
    return GIFT_CASE.sub(" ", text)


def other_product(title, text):
    source = without_gifts(title.strip() or text)
    return bool(OTHER_PRODUCTS.search(source) or TABLET_MARKER.search(source) or ACCESSORIES.search(source))


def _unique(values):
    values = set(values)
    return values.pop() if len(values) == 1 else None


def _brand(value):
    normalized = normalize_name(value)
    return BRANDS.get(normalized, normalized)


def numeric_model_in_title(title, model):
    title = MODEL_SEPARATORS.sub(" ", unicodedata.normalize("NFKC", title).casefold()).strip()
    short = SHORT_TITLE.match(title)
    return bool(short and short[1] == model) or any(
        match["model"].strip() == model for match in PHONE.finditer(CAPACITY.sub(" ", title)))


def model_identity(brand, model):
    """Use an exact brand/model pair, keeping product families and versions distinct."""
    name = normalize_name(MODEL_SEPARATORS.sub(" ", model))
    maker = _brand(brand)
    prefix = BRAND_PREFIX.match(name)
    iqoo = normalize_name(brand) == "iqoo" or name.startswith("iqoo")
    if prefix:
        explicit = _brand(prefix[1])
        if maker and maker != explicit:
            return None
        maker = explicit
        name = name[prefix.end():]
    if iqoo and not name.startswith("iqoo"):
        name = "iqoo" + name
    if not maker and APPLE_SHORT.fullmatch(name):
        maker = "苹果"
    if maker == "华为":
        if name in {"x5", "x6"}:
            name = "mate" + name
        if master := re.fullmatch(r"mate([6-9]0)(?:rs|非凡大师)", name):
            name = f"mate{master[1]}rs非凡大师"
        if name == "matext2":
            name = "matext2非凡大师"
    if maker == "苹果":
        name = name.removeprefix("iphone")
        if name in {"air", "17air"}:
            return maker, "iPhone Air"
        apple = re.fullmatch(r"(\d{1,2})(promax|pm|p|pro|plus|max|mini|air|e|s)?", name)
        if apple:
            versions = {"pm": "Pro Max", "promax": "Pro Max", "p": "Pro", "pro": "Pro",
                        "plus": "Plus", "max": "Max", "mini": "mini", "air": "Air", "e": "e", "s": "s"}
            return maker, f"iPhone {apple[1]} {versions.get(apple[2], '')}".strip()
        if name.startswith(("ipad", "watch", "mac", "airpods")):
            return None
    if not maker or not name:
        return None
    return maker, name


def phone_series_models(catalog, brand, series):
    """Resolve an explicit series to canonical mirror names, never aliases or fuzzy hits."""
    key = normalize_name(series).removeprefix("iphone") if brand == "苹果" else normalize_name(series)
    if not brand or not key or key in {"其他", "数字"}:
        return []
    models = set()
    for entry in getattr(catalog, "records", ()):
        if entry.get("category", "phone") != "phone" or _brand(entry["brand"]) != brand:
            continue
        identity = model_identity(brand, entry["model"])
        if not identity or identity[0] != brand:
            continue
        name = normalize_name(identity[1]).removeprefix("iphone")
        label = normalize_name(entry["series"].split("·")[-1].removesuffix("系列")).removeprefix("iphone")
        if key[-1].isdigit():
            if not re.fullmatch(re.escape(key) + rf"(?:{VERSION}|rs非凡大师|非凡大师)?", name):
                continue
        elif label != key or not name.startswith(key):
            continue
        models.add(identity[1])
    return sorted(models)


def _evidenced_identity(title, text, extracted, stated_brands, verified):
    if OTHER_PRODUCTS.search(text) or extracted.get("ambiguous_model"):
        return None
    without_sizes = CAPACITY.sub(" ", MODEL_SEPARATORS.sub(" ", text))
    found = {model_identity(match["brand"], match["model"]) for match in PHONE.finditer(without_sizes)}
    model = extracted.get("model")
    maker = extracted.get("brand") or ""
    if isinstance(model, str) and model and isinstance(maker, str):
        identity = model_identity(maker, model)
        if not identity and maker:
            return None
        token = normalize_name(model)
        if identity and (short := SHORT_TITLE.match(title)):
            found.add(model_identity(maker or identity[0], short[1]))
        if not found and any(re.search(rf"(?<!\d){digits}{NON_MODEL_SUFFIX}", text)
                             for digits in re.findall(r"\d+", token)):
            return None
        if identity and (found or not token.isdecimal() and (verified or token in normalize_name(text))):
            found.add(identity)
    if not stated_brands - {"苹果"}:
        found.update(model_identity("苹果", match[0]) for match in APPLE_SHORT.finditer(without_sizes))
    identity = _unique(found)
    if not identity or stated_brands - {identity[0]}:
        return None
    return identity


def _colors(text):
    values, excluded = set(), set()
    for match in COLOR_PATTERN.finditer(text):
        before, after = text[:match.start()], text[match.end():]
        if NON_HANDSET_PREFIX.search(before) or NON_HANDSET_SUFFIX.match(after):
            excluded.add(COLORS[match[0]])
            continue
        if len(match[0]) == 1:
            if before and before[-1].isalpha() and before[-1] not in "gtb色":
                continue
            if after and after[0].isalpha() and not after.startswith(("全原", "靓", "国行")):
                continue
        values.add(COLORS[match[0]])
    return values, excluded


def _original(text):
    values = set()
    for match in ORIGINAL.finditer(text):
        if match[0].startswith("换"):
            values.add(False)
            continue
        if ORIGINAL_PREFIX.search(text, max(0, match.start() - 24), match.start()):
            continue
        if ORIGINAL_SUFFIX.match(text, match.end()) and not NEXT_HANDSET_FIELD.match(text, match.end()):
            continue
        values.add(match[0] in {"全原", "全原装", "纯原", "纯原装", "原装", "原机"})
    return _unique(values)


def _device_specs(title, source, extracted, identity, stated_brands):
    standard = extracted.get("standard") or {}
    category = standard.get("category")
    primary = without_gifts(title) or source
    scope = tablet_scope(source)
    fields = {"category": "other", "model_id": None, "year": None, "screen_size": None,
              "network": None, "platform": None, "brand": None, "model": None}
    if category == "other" or ACCESSORIES.search(primary) or re.search(r"airpods|watch|模型机|手机套", primary):
        return fields
    if scope is not None or category == "tablet":
        if scope == {} or category == "phone":
            fields["category"] = None
            return fields
        fields.update(scope or {"category": "tablet"})
        if standard.get("model") or standard.get("network"):
            details = " ".join(standard.get(key, "") for key in ("brand", "model", "network"))
            extra = tablet_scope(details if TABLET_MARKER.search(details) else "平板 " + details)
            if extra:
                for key, value in extra.items():
                    if fields[key] is None:
                        fields[key] = value
                    elif value != fields[key]:
                        fields["category"] = None
                        return fields
        if fields["brand"] in {"小米", "红米", "荣耀", "联想", "vivo", "oppo", "一加", "三星", "台电"}:
            fields["platform"] = "android"
        elif fields["brand"] == "苹果":
            fields["platform"] = "ipados"
    else:
        fields.update(category="phone", brand=identity[0] if identity else _unique(stated_brands),
                      model=identity[1] if identity else None)
    if fields["model"] and fields["brand"] and standard.get("model_id"):
        fields["model_id"] = standard["model_id"]
    return fields


def structured_specs(title, text, extracted, *, verified=True):
    """Merge reliable fields and independent listing evidence; never accept a disagreement."""
    title = unicodedata.normalize("NFKC", title).casefold().strip()
    original_text = title + " " + unicodedata.normalize("NFKC", text).casefold()
    excluded = {normalized_choice("capacity", value) for value in EXCLUDED_STORAGE.findall(original_text)}
    source = EXCLUDED_STORAGE.sub(" ", without_gifts(original_text))
    standard = extracted.get("standard") or {}
    if TABLET_MARKER.search(source) or standard.get("category") == "tablet":
        source = tablet_capacity_text(source)
    stated_brands = {_brand(value) for value in re.findall(BRAND_PATTERN, source)}
    if isinstance(extracted.get("brand"), str) and extracted["brand"].strip():
        stated_brands.add(_brand(extracted["brand"]))
    model_title = MODEL_SEPARATORS.sub(" ", title).strip()
    identity = _evidenced_identity(model_title, source, extracted, stated_brands, verified)
    pairs = MEMORY_PAIR.findall(source)
    memory = {f"{int(size)}G" for size in MEMORY_LABEL.findall(source)}
    memory.update(f"{int(size)}G" for size, _capacity in pairs)
    if standard.get("memory"):
        memory.add(standard["memory"])
    capacities = {normalize_filters({"capacity": value})["capacity"] for value in CAPACITY.findall(source)}
    capacities.update(f"{int(size)}G" for _memory, size in pairs)
    if identity and (bare := BARE_CAPACITY.match(model_title)):
        capacities.add(bare[1] + "G")
    for size in re.findall(r"(?<!\d)(32|64|128|256|512|1024)\s*[/、]\s*(?=\d+\s*gb?)", source):
        capacities.add(size + "G")
    colors, excluded_colors = _colors(source)
    excluded_colors.update(COLORS[gift[1]] for gift in GIFT_CASE.finditer(original_text) if gift[1])
    for field, evidence in (("capacity", capacities), ("color", colors)):
        value = extracted.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        normalized = normalized_choice(field, value)
        if field == "capacity" and normalized in excluded:
            continue
        if field == "color" and normalized in excluded_colors:
            continue
        if evidence or (verified and value.casefold() not in original_text) or (
                field == "color" and value not in COLORS and value in source.split()):
            evidence.add(normalized)
    capacities.difference_update(excluded)
    battery = _unique(int(value) for value in BATTERY.findall(source))
    specs = {
        **_device_specs(title, source, extracted, identity, stated_brands),
        "capacity": _unique(capacities), "memory": _unique(memory), "color": _unique(colors),
        "condition": extracted.get("condition") if isinstance(extracted.get("condition"), str) else None,
        "original": _original(source),
        "battery_health": battery if battery is not None and battery <= 100 else None,
        "location": _unique(LOCATION.findall(source)), "purchase_channel": _unique(CHANNEL.findall(source)),
        "warranty_days": _unique(int(value) for value in WARRANTY.findall(source)),
    }
    for field in ("location", "purchase_channel"):
        if specs[field] and re.search(r"(?:非|不是|不含)\s*" + re.escape(specs[field]), source):
            specs[field] = None
    return specs


def normalized_choice(field, value):
    if field == "color":
        return COLORS.get(value.strip(), value.strip())
    if field == "brand":
        return _brand(value)
    if field in ("capacity", "memory") and value.strip().isdecimal():
        return value.strip() + "G"
    return normalize_filters({field: value})[field]
