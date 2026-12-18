"""Read-only lookup of phone identities from the supplied merchant catalog."""
from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re
import unicodedata
from pathlib import Path

from .tablet_specs import TABLET_MARKER, tablet_model_name, tablet_scope


DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "data" / "phone_catalog.json"
MAX_QUERY_LENGTH = 200
MAX_RESULT_BYTES = 65536
MAX_CANDIDATES = 20
TRADE_BRAND_PROMPT = """本贸易群的品牌规则：明确品牌优先，小米、OPPO、vivo等品牌不能被国行或简称覆盖。未写品牌的数字加Pro/Pro Max/P/PM/Plus/Air默认苹果，例如17Pro、18promax、14pm、15plus、17air；国行加纯数字苹果代际也按苹果查，例如国行13、国行11-128。国行仍作为地域原词保留，品牌是业务规则推断，不是原文明示。lookup可用brand=苹果，也可省略由工具应用规则；query仍取原文机型片段，不把容量、电池、数量当代际。单独Pro/Pro Max、无国行的普通数字、X100 Pro、Note系列不适用。逐个查询并核对目录编号；17air只在目录有该代际的iPhone Air时映射，不能补造型号。工具返回brand_policy时仍写brand_source=catalog，保留原词与目录编号。"""
APPLE_SHORTHAND = r"\d{1,2}(?:pro(?:max)?|pm|p|plus|air)"
FOLD_ALIAS = re.compile(r"(?:三星|samsung)?(?:galaxyz|z)?f(?:ol|lo)d8(u(?:ltra)?)?")
PURCHASE_ALIASES = {
    "huawei_fold": ("华为", re.compile(r"(?:华为|huawei)x([56])(典藏版)?"), r"华为 Mate X\1\2"),
    "huawei_master": ("华为", re.compile(r"(?:华为|huawei)?mate(\d{2})非凡大师"), r"华为 Mate \1 RS 非凡大师"),
    "huawei_xt": ("华为", re.compile(r"(?:华为|huawei)?matext2"), "华为 Mate XT 2 非凡大师"),
    "apple_max_typo": ("苹果", re.compile(r"(?:苹果|iphone|apple)?(1\d)proamx"), r"iPhone \1 Pro Max"),
}


def _standalone_model(query, source):
    text = unicodedata.normalize("NFKC", source).casefold()
    pattern = r"[\s_\-·.()\[\]]*".join(re.escape(character) for character in query)
    for match in re.finditer(pattern, text):
        prefix = text[:match.start()]
        if not prefix or not re.search(r"[a-z0-9]$", prefix):
            return True
        if re.search(r"(?<![a-z0-9])" + APPLE_SHORTHAND + "$", normalize_name(prefix)):
            return True
    return False


def _purchase_alias(query, source_texts):
    texts = [normalize_name(text) for text in source_texts]
    if re.fullmatch(r"x[56](?:典藏版)?", query):
        sources = {brand + query for brand in ("华为", "huawei") for text in texts if brand + query in text}
        if len(sources) != 1:
            return None
        query = sources.pop()
    for policy, (brand, pattern, replacement) in PURCHASE_ALIASES.items():
        match = pattern.fullmatch(query)
        if not match:
            continue
        token = r"[\s_\-·.()\[\]]*".join(map(re.escape, query))
        if not any(re.search(r"(?<![a-z0-9])" + token + r"(?![a-z0-9+]|\s*(?:典藏|鸿蒙|青春版|旗舰版|至尊版|非凡大师))",
                             unicodedata.normalize("NFKC", text).casefold()) for text in source_texts):
            return None
        conflicting = (r"小米|红米|荣耀|vivo|oppo|xiaomi|honor|oneplus|一加|realme|真我|魅族|redmi|iqoo|三星|samsung|"
                       + (r"华为|huawei" if brand == "苹果" else r"苹果|apple|iphone"))
        if any(query in text and re.search(conflicting, text) for text in texts):
            return None
        return brand, match.expand(replacement), policy
    return None


def _unique_purchase_alias(lookup, arguments, brand, target, policy):
    value = lookup(**{**arguments, "query": target, "brand": brand})
    if (value.get("match_type") not in {"exact", "alias"} or value.get("total") != 1
            or value.get("truncated") is not False or len(value.get("candidates", [])) != 1
            or value["candidates"][0]["brand"] != brand
            or normalize_name(target) not in model_aliases({**value["candidates"][0], "attributes": {}})):
        return {**value, "query": arguments["query"], "match_type": "none", "total": 0,
                "truncated": False, "candidates": []}
    if normalize_name(arguments["query"]) in {normalize_name(target), brand + normalize_name(target)}:
        return {**value, "query": arguments["query"]}
    return {**value, "query": arguments["query"], "match_type": "alias", "brand_policy": policy}


def purchase_catalog_lookup(lookup, arguments, source_texts):
    query = normalize_name(arguments["query"])
    supplied = normalize_name(arguments.get("brand", ""))
    alias = _purchase_alias(query, source_texts)
    if alias:
        brand, target, policy = alias
        if supplied and supplied not in _brand_names(brand) | ({"huawei"} if brand == "华为" else set()):
            raise ValueError("purchase alias conflicts with the requested brand")
        return _unique_purchase_alias(lookup, arguments, brand, target, policy)
    fold = FOLD_ALIAS.fullmatch(query)
    if not fold:
        return trade_catalog_lookup(lookup, arguments, source_texts)
    if supplied and supplied not in {"三星", "samsung"}:
        raise ValueError("Fold8 shorthand conflicts with the requested brand")
    if not any(re.search(r"f(?:ol|lo)d\s*8(?!\d)", unicodedata.normalize("NFKC", text).casefold())
               for text in source_texts):
        raise ValueError("Fold8 shorthand must preserve the generation")
    for text in source_texts:
        for found in re.finditer(re.escape(query), normalize_name(text)):
            prefix = found.string[:found.start()]
            if re.search(r"(?:小米|苹果|红米|华为|荣耀|vivo|oppo|xiaomi|huawei|honor|oneplus|一加|realme|真我|魅族|redmi|iqoo|iphone|apple)(?:mix|magic|find|x|z)?$", prefix):
                raise ValueError("Fold8 shorthand conflicts with the original brand")
    target = "Galaxy Z Fold8" + (" Ultra" if fold[1] else "")
    return _unique_purchase_alias(lookup, arguments, "三星", target, "samsung_fold8")


def trade_catalog_lookup(lookup, arguments, source_texts):
    query = normalize_name(arguments["query"])
    model_query = re.sub(r"^国行", "", query)
    owner = getattr(lookup, "__self__", None)
    brands = getattr(owner, "_brands", {})
    names = {name for name in brands if len(name) >= 2 and not name.isdecimal()}
    names.update({"苹果", "apple", "iphone", "小米", "xiaomi", "红米", "redmi", "华为", "huawei",
                  "荣耀", "honor", "vivo", "iqoo", "oppo", "realme", "真我", "三星", "samsung", "一加", "oneplus"})
    texts = [normalize_name(text) for text in source_texts if query in normalize_name(text)]
    standalone = any(_standalone_model(query, text) for text in source_texts)
    shorthand = re.fullmatch(APPLE_SHORTHAND, model_query)
    if shorthand or model_query.isdecimal():
        scoped = []
        for text in texts:
            for position in re.finditer(re.escape(query), text):
                prefix, suffix = text[:position.start()], text[position.end():]
                following = re.search(APPLE_SHORTHAND, suffix)
                if following:
                    suffix = suffix[:following.start()]
                    suffix = re.split(r"或者|还是|以及|或|和|、|/", suffix)[0]
                previous = list(re.finditer(APPLE_SHORTHAND, prefix))
                latest = prefix[previous[-1].end():] if previous else prefix
                if any(name in latest for name in names):
                    prefix = latest
                scoped.append(prefix + " " + suffix)
        texts = scoped
    mentioned = {name for name in names if any(name in text for text in texts)}
    query_brands = {name for name in mentioned if name in query}
    apple_names = {"苹果", "apple", "iphone"}
    mainland_generation = model_query.isdecimal() and len(model_query) <= 2 and (query.startswith("国行") or any("国行" in text for text in texts))
    default_apple = bool((shorthand or mainland_generation) and not mentioned and standalone)
    supplied = normalize_name(arguments.get("brand", ""))
    if supplied and not (supplied in mentioned or supplied in apple_names and mentioned & apple_names
                         or default_apple and supplied in apple_names):
        raise ValueError("catalog brand filter must occur in the original message or follow the trade Apple rule")
    effective = dict(arguments)
    policy = None
    if default_apple:
        effective["brand"] = "苹果"
        policy = ("mainland_generation_apple" if mainland_generation else "unbranded_pro_apple"
                  if re.fullmatch(r"\d+pro(?:max)?", query) else "apple_shorthand")
    elif not supplied and mentioned and not query_brands and (shorthand or model_query.isdecimal()):
        selected = mentioned
        if selected <= apple_names:
            effective["brand"] = "苹果"
        elif len(selected) == 1:
            effective["brand"] = next(iter(selected))
    if query.startswith("国行") and (default_apple or effective.get("brand")):
        effective["query"] = model_query
    value = lookup(**effective)
    if effective["query"] != arguments["query"]:
        value = {**value, "query": arguments["query"]}
    if policy:
        value = {**value, "brand_policy": policy}
    return value


def normalize_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    return re.sub(r"[\s_\-·.()\[\]]+", "", normalized)


def _brand_names(brand: str) -> set[str]:
    names = {normalize_name(brand)}
    if brand == "苹果":
        names.update({"apple", "iphone"})
    parts = re.split(r"[（()）/]", brand)
    names.update(normalize_name(part) for part in parts if part.strip())
    return {name for name in names if name}


def model_aliases(record: dict) -> set[str]:
    canonical = normalize_name(record["model"])
    aliases = {canonical}
    for brand_name in _brand_names(record["brand"]):
        if canonical.startswith(brand_name) and len(canonical) > len(brand_name):
            aliases.add(canonical[len(brand_name):])
        else:
            aliases.add(brand_name + canonical)
    if record["brand"] == "苹果" and canonical.startswith("iphone"):
        suffix = canonical[len("iphone"):]
        aliases.update({suffix, "苹果" + suffix})
        match = re.fullmatch(r"(\d+)(pro|max|promax)?", suffix)
        if match:
            generation, version = match.groups()
            abbreviation = {"pro": "p", "promax": "pm"}.get(version)
            if abbreviation:
                short_name = generation + abbreviation
                aliases.update({short_name, "苹果" + short_name, "iphone" + short_name})
        if suffix == "air" and (generation := re.search(r"iPhone\s*(\d+)系列", record.get("series", ""), re.IGNORECASE)):
            aliases.add(generation[1] + "air")
    for model_code in record.get("attributes", {}).get("小型号", []):
        aliases.add(normalize_name(model_code))
    if record.get("category") == "tablet":
        name = tablet_model_name(record["model"])
        names = {name, name.replace("平板", "pad")}
        for name in names:
            aliases.add(normalize_name(name))
            for brand_name in _brand_names(record["brand"]):
                normalized = normalize_name(name)
                if normalized.startswith(brand_name) and len(normalized) > len(brand_name):
                    aliases.add(normalized[len(brand_name):])
                else:
                    aliases.add(brand_name + normalized)
    return {alias for alias in aliases if alias}


class PhoneCatalog:
    def __init__(self, payload: dict, sha256: str):
        records = payload.get("records")
        if not isinstance(records, list):
            raise ValueError("phone catalog must contain a records array")
        self.records = copy.deepcopy(records)
        self.sha256 = sha256
        self.source = copy.deepcopy(payload.get("source", {}))
        self._exact: dict[str, set[int]] = {}
        self._aliases: dict[str, set[int]] = {}
        self._brands: dict[str, set[int]] = {}
        self._categories: dict[str, set[int]] = {"phone": set(), "tablet": set()}
        self._tablet_scopes = {}
        for index, record in enumerate(self.records):
            for field in ("brand_id", "brand", "model_id", "model", "series_id", "series"):
                if not isinstance(record.get(field), str):
                    raise ValueError(f"phone catalog record {index} requires string {field}")
            if not isinstance(record.get("attributes"), dict):
                raise ValueError(f"phone catalog record {index} requires attributes")
            category = record.get("category", "phone")
            if category not in self._categories:
                raise ValueError(f"phone catalog record {index} has an invalid category")
            self._categories[category].add(index)
            if category == "tablet":
                self._tablet_scopes[index] = tablet_scope(record["model"]) or {}
            self._exact.setdefault(normalize_name(record["model"]), set()).add(index)
            for alias in model_aliases(record):
                self._aliases.setdefault(alias, set()).add(index)
            for brand_name in _brand_names(record["brand"]) | {normalize_name(record["brand_id"])}:
                self._brands.setdefault(brand_name, set()).add(index)
            if record["brand"] == "vivo" and normalize_name(record["model"]).startswith("vivoiqoo"):
                self._brands.setdefault("iqoo", set()).add(index)

    @classmethod
    def from_file(cls, path: str | Path = DEFAULT_CATALOG_PATH, *, tablet_path: str | Path = "") -> "PhoneCatalog":
        content = Path(path).read_bytes()
        payload = json.loads(content.decode("utf-8-sig"))
        if not isinstance(payload, dict):
            raise ValueError("phone catalog must be a JSON object")
        if tablet_path:
            tablet_content = Path(tablet_path).read_bytes()
            tablets = json.loads(tablet_content.decode("utf-8-sig"))
            if not isinstance(tablets, dict) or not isinstance(tablets.get("records"), list):
                raise ValueError("tablet catalog must contain a records array")
            records = []
            for record in tablets["records"]:
                if (not isinstance(record, dict) or record.get("category") != "tablet"
                        or str(record.get("category_id")) != "119"):
                    raise ValueError("tablet catalog must contain only tablet records")
                records.append(record)
            base = cls(payload, hashlib.sha256(content).hexdigest())
            payload = {"records": [*base.records, *records],
                       "source": {"catalogs": [base.source, tablets.get("source", {})]}}
            content += b"\0" + tablet_content
        return cls(payload, hashlib.sha256(content).hexdigest())

    def lookup(self, query: str, brand: str = "", limit: int = 8, *, category: str = "") -> dict:
        if not isinstance(query, str) or not isinstance(brand, str):
            raise ValueError("query and brand must be strings")
        if len(query) > MAX_QUERY_LENGTH or len(brand) > 100:
            raise ValueError("phone catalog query or brand is too long")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("limit must be an integer")
        if category not in ("", "phone", "tablet"):
            raise ValueError("invalid catalog category")
        result_limit = min(MAX_CANDIDATES, max(1, limit))
        scope = tablet_scope(query) if TABLET_MARKER.search(query) else None
        category = category or ("tablet" if scope is not None else "phone")
        allowed = set(self._categories[category])
        if brand.strip():
            allowed &= self._brands.get(normalize_name(brand), set())
        search = query
        if category == "tablet" and scope is not None:
            if not scope:
                allowed.clear()
            else:
                if scope.get("brand"):
                    allowed &= self._brands.get(normalize_name(scope["brand"]), set())
                for field in ("year", "screen_size", "network"):
                    if field in scope:
                        allowed = {index for index in allowed
                                   if self._tablet_scopes[index].get(field) == scope[field]}
                search = scope.get("model", "")
        normalized = normalize_name(search)
        matches: set[int] = set()
        match_type = "none"
        if normalized and (allowed is None or allowed):
            matches = self._filter(self._exact.get(normalized, set()), allowed)
            if matches:
                match_type = "exact"
                matches.update(self._filter(self._aliases.get(normalized, set()), allowed))
            else:
                matches = self._filter(self._aliases.get(normalized, set()), allowed)
                if matches:
                    match_type = "alias"
            if not matches and len(normalized) >= 2:
                for alias, indices in self._aliases.items():
                    if normalized in alias:
                        matches.update(self._filter(indices, allowed))
                if matches:
                    match_type = "partial"
            if not matches and len(normalized) >= 4:
                matches = self._fuzzy_matches(normalized, allowed)
                if matches:
                    match_type = "fuzzy"
        if category == "tablet" and scope and scope.get("model"):
            matches = {index for index in matches
                       if self._tablet_scopes[index].get("model") == scope["model"]}
            if not matches:
                match_type = "none"
        ranked = sorted(matches, key=lambda index: (
            len(normalize_name(self.records[index]["model"])),
            self.records[index]["brand"], self.records[index]["model"],
            self.records[index]["model_id"],
        ))
        result = {
            "query": query,
            "total": len(ranked),
            "truncated": len(ranked) > result_limit,
            "match_type": match_type,
            "scope": "provided_catalog",
            "catalog_sha256": self.sha256,
            "candidates": [],
        }
        for index in ranked[:result_limit]:
            candidate = copy.deepcopy(self.records[index])
            result["candidates"].append(candidate)
            if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > MAX_RESULT_BYTES:
                result["candidates"].pop()
                result["truncated"] = True
                break
        return result

    @staticmethod
    def _filter(indices: set[int], allowed: set[int] | None) -> set[int]:
        return indices & allowed if allowed is not None else set(indices)

    def _fuzzy_matches(self, query: str, allowed: set[int] | None) -> set[int]:
        query_numbers = re.findall(r"\d+", query)
        scored = []
        for alias, indices in self._aliases.items():
            eligible = self._filter(indices, allowed)
            if not eligible or re.findall(r"\d+", alias) != query_numbers:
                continue
            score = difflib.SequenceMatcher(None, query, alias).ratio()
            if score >= 0.78:
                scored.append((score, eligible))
        if not scored:
            return set()
        best_score = max(score for score, _ in scored)
        matches = set()
        for score, indices in scored:
            if score >= best_score - 0.04:
                matches.update(indices)
        return matches
