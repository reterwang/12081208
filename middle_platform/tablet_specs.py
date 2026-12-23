"""Tablet evidence shared by direct requests and in-stock listings."""

import re
import unicodedata


TABLET_FIELDS = {"category", "year", "screen_size", "network", "platform"}
TABLET_MARKER = re.compile(r"平板|ipad|mate\s*pad|magic\s*pad|galaxy\s*tab|(?<![a-z])pad(?![a-z])|小米\s*7s\s*pro\s*12\.5\s*英?寸", re.I)
ACCESSORIES = re.compile(r"保护[套壳]|手机壳|钢化膜|平板[壳套膜]|(?:ipad|pad)\s*[壳套膜]|手写笔|电容笔|键盘|支架|模型机|配件|apple\s*pencil", re.I)
_MAKERS = {
    "苹果": r"苹果|apple|ipad", "华为": r"华为|huawei|mate\s*pad", "小米": r"小米|xiaomi",
    "荣耀": r"荣耀|honor|magic\s*pad", "三星": r"三星|samsung|galaxy\s*tab", "联想": r"联想|lenovo|小新",
    "红米": r"红米|redmi", "oppo": r"oppo", "vivo": r"vivo|iqoo", "一加": r"一加|oneplus", "台电": r"台电",
}
_YEAR = re.compile(r"(?<!\d)(?:20)?(1\d|2\d)\s*(?:年款?|款)|(?<![\d.])20(1\d|2\d)(?![\d.a-z]|\s*(?:元|块|以内|以下|左右|以上))")
_SCREEN = re.compile(r'(?<![\d.])([7-9]|1[0-8])(?:\.(\d{1,2}))?\s*(?:英?寸|inches?|["″])')
_NETWORK = re.compile(r"无线局域网(?:版)?\s*(?:\+|和)\s*蜂窝(?:网络)?|wi[ -]?fi\s*\+\s*(?:蜂窝|cellular)|wi[ -]?fi|无线局域网|蜂窝|插卡|cellular|全网通|(?:4|5)g版")
_FAMILY = re.compile(r"ipad|mate\s*pad|magic\s*pad|galaxy\s*tab|(?<![a-z])pad|平板")
_VERSION = re.compile(r"pro|max|air|mini|plus|ultra|se|lite|柔光版|标准版|青春版|典藏版|性能版|旗舰版|[amsxytz]?\d{1,2}[astx]?(?!\d)")
_NAMES = {"ipad": "iPad", "matepad": "MatePad", "magicpad": "MagicPad", "galaxytab": "Galaxy Tab"}
_SERIES = {"苹果": ("iPad mini", "iPad Air", "iPad Pro"),
           "华为": ("MatePad Pro", "MatePad Air", "MatePad mini", "MatePad SE", "MatePad"),
           "荣耀": ("MagicPad",), "三星": ("Galaxy Tab S", "Galaxy Tab A", "Galaxy Tab"),
           "oppo": ("oppo Pad Air", "oppo Pad Pro"), "vivo": ("vivo Pad Air", "vivo Pad Pro")}
_CAPACITY = re.compile(r"(?<![\d.])(?:32|64|128|256|512|1024|2048|4096)(?![\d.a-z]|\s*(?:元|块|以内|以下|左右|以上|台|毫安))", re.I)
_PRICE_CONTEXT = re.compile(r"(?:预算|价格?|报价|最高|最低|至多|最多|不超过|不高于|不低于|以内|以下|左右|¥)\s*[:：]?\s*$", re.I)


def tablet_text(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _is_price_context(source, start, end):
    if _PRICE_CONTEXT.search(source[:start]):
        return True
    return bool(re.match(r"\s*(?:k|千|万|元|块|以内|以下|左右|以上)", source[end:], re.I))


def tablet_capacity_text(text):
    def add_unit(match):
        if re.search(r"(?:价格|预算|报价|最高|最低|至多|不超过|¥)\s*[:：]?\s*$|[+➕]\s*$", text[:match.start()]):
            return match[0]
        return match[0] + "g"

    return _CAPACITY.sub(add_unit, text)


def tablet_budget_text(text):
    def remove_year(match):
        return match[0] if not _is_price_context(text, match.start(), match.end()) else " "

    return _SCREEN.sub(" ", _YEAR.sub(remove_year, text))


def tablet_model_name(text):
    source = tablet_text(text)
    source = _NETWORK.sub(" ", _YEAR.sub(" ", _SCREEN.sub(" ", source)))
    return re.sub(r"[\s()（）]+", " ", source).strip()


def tablet_series(brand, model):
    return model if model in _SERIES.get(brand, ()) else None


def tablet_generation_series(request, filters):
    model = filters.get("model", "")
    if not filters.get("brand") or not re.fullmatch(r"(?:\w+ Pad|MagicPad|MatePad|Galaxy Tab) [AS]?\d{1,2}", model):
        return False
    generation = model.rsplit(" ", 1)[1].casefold()
    return bool(re.search(r"(?:平板|pad|tab)\s*" + generation + r"\s*系列", tablet_text(request)))


def in_tablet_series(model, series):
    if not model:
        return None
    name = model.replace(" ", "").casefold()
    root = series.replace(" ", "").casefold()
    if not name.startswith(root):
        return False
    tail = name[len(root):]
    if root[-1].isdigit():
        return bool(re.fullmatch(r"(?:pro(?:max)?|max|plus|ultra|lite|se)?(?:柔光版|标准版|性能版|典藏版)?", tail))
    if series == "MatePad":
        tail = re.sub(r"^(?:pro|air|mini|se)", "", tail)
    elif series == "Galaxy Tab":
        tail = re.sub(r"^[as]", "", tail)
    return bool(re.fullmatch(r"(?:[am]?\d{1,2}[st]?)?(?:plus|ultra|lite|max|柔光版|标准版|性能版|典藏版)?", tail))


def _model(source, brand):
    marker = _FAMILY.search(source)
    if not marker:
        return None
    family = _NAMES.get(marker[0].replace(" ", ""), "Pad")
    tail = source[marker.end():].lstrip()
    if family == "Pad" and re.match(r"(?:ipad|mate\s*pad|magic\s*pad|galaxy\s*tab|小米|苹果|华为|荣耀|三星|pad)", tail):
        return _model(tail, brand)
    versions = []
    while tail:
        if re.match(r"(?:\d{1,2}\s*(?:g?\s*[+➕]|台|个|成新|\.\d|[gt]b?(?![a-z]))|\d{3,}|(?:32|64)(?!\d))", tail):
            break
        if family == "Galaxy Tab" and not versions and re.match(r"[as](?![a-z\d])", tail):
            versions.append(tail[0].upper())
            break
        version = _VERSION.match(tail)
        if not version:
            break
        token = version[0]
        versions.append(token.upper() if any(char.isdigit() for char in token) or token == "se" else token.title())
        tail = tail[version.end():].lstrip()
    if family == "iPad" and versions == ["A16"]:
        versions = ["11"]
    if not versions and family in ("Pad", "iPad"):
        return None
    if family == "Pad" and brand:
        family = brand + " Pad"
    return " ".join([family, *versions]).replace("Mini ", "mini").replace(" Mini", " mini")


def tablet_scope(text):
    """None: no tablet signal. Empty: ambiguous, excluded or contradictory."""
    source = tablet_text(text)
    if not TABLET_MARKER.search(source):
        return None
    if ACCESSORIES.search(source) or re.search(r"iphone|手机(?!号)|apple\s*watch|airpods|不要(?:平板|ipad|插卡|蜂窝)|不收(?:平板|ipad)", source):
        return {}
    makers = {maker for maker, pattern in _MAKERS.items() if re.search(pattern, source)}
    years = {"20" + (match[1] or match[2]) for match in _YEAR.finditer(source)
             if not _is_price_context(source, match.start(), match.end())}
    screens = {f"{float(match[1] + '.' + (match[2] or '0')):g}" for match in _SCREEN.finditer(source)
               if not _is_price_context(source, match.start(), match.end())}
    if not screens and (size := re.search(r"(?:pro|pad|air)\s*(1[0-8]\.\d)(?!\d)", source)) \
            and not _is_price_context(source, size.start(1), size.end(1)):
        screens.add(size[1])
    network_matches = list(_NETWORK.finditer(source))
    network_values = set()
    for match in network_matches:
        value = "wifi" if re.fullmatch(r"wi[ -]?fi|无线局域网", match[0]) else "cellular"
        if re.search(r"(?:不(?:要|收|接受|考虑)?|非)\s*$", source[max(0, match.start() - 5):match.start()]):
            return {}
        network_values.add(value)
    networks = network_values
    fields = {"category": "tablet"}
    for key, values in (("brand", makers), ("year", years), ("screen_size", screens), ("network", networks)):
        if len(values) > 1:
            return {}
        if values:
            fields[key] = next(iter(values))
    if re.search(r"安卓|android", source):
        if makers & {"苹果"} or re.search(r"ipad|apple", source):
            return {}
        fields["platform"] = "android"
    stripped = _YEAR.sub(" ", _SCREEN.sub(" ", source))
    if "小米" in makers and not TABLET_MARKER.search(stripped):
        stripped = re.sub(r"小米\s*7s", "小米 pad 7s", stripped)
    if model := _model(stripped, fields.get("brand")):
        fields["model"] = model
    return fields


def compatible_scope(left, right):
    return bool(left and right and all(left[key] == right[key] for key in left.keys() & right.keys()))
