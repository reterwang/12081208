"""Read-only lookup of phone identities from the supplied merchant catalog."""
from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re
import unicodedata
from pathlib import Path


DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "data" / "phone_catalog.json"
MAX_QUERY_LENGTH = 200
MAX_RESULT_BYTES = 65536
MAX_CANDIDATES = 20
TRADE_BRAND_PROMPT = """本贸易群的品牌规则：明确品牌优先，小米、OPPO、vivo等品牌不能被国行或简称覆盖。未写品牌的数字加Pro/Pro Max/P/PM/Plus/Air默认苹果，例如17Pro、18promax、14pm、15plus、17air；国行加纯数字苹果代际也按苹果查，例如国行13、国行11-128。国行仍作为地域原词保留，品牌是业务规则推断，不是原文明示。lookup可用brand=苹果，也可省略由工具应用规则；query仍取原文机型片段，不把容量、电池、数量当代际。单独Pro/Pro Max、无国行的普通数字、X100 Pro、Note系列不适用。逐个查询并核对目录编号；17air只在目录有该代际的iPhone Air时映射，不能补造型号。工具返回brand_policy时仍写brand_source=catalog，保留原词与目录编号。"""
APPLE_SHORTHAND = r"\d{1,2}(?:pro(?:max)?|pm|p|plus|air)"
FOLD_ALIAS = re.compile(r"(?:三星|samsung)?(?:galaxyz|z)?f(?:ol|lo)d8(u(?:ltra)?)?")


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


def purchase_catalog_lookup(lookup, arguments, source_texts):
    query = normalize_name(arguments["query"])
    fold = FOLD_ALIAS.fullmatch(query)
    if not fold:
        return trade_catalog_lookup(lookup, arguments, source_texts)
    supplied = normalize_name(arguments.get("brand", ""))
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
    value = lookup(**{**arguments, "query": target, "brand": "三星"})
    if (value.get("match_type") not in {"exact", "alias"} or value.get("total") != 1
            or value.get("truncated") is not False or len(value.get("candidates", [])) != 1
            or value["candidates"][0]["brand"] != "三星"
            or normalize_name(target) not in model_aliases(value["candidates"][0])):
        return {**value, "query": arguments["query"], "match_type": "none", "total": 0,
                "truncated": False, "candidates": []}
    if query in {normalize_name(target), "三星" + normalize_name(target)}:
        return {**value, "query": arguments["query"]}
    return {**value, "query": arguments["query"], "match_type": "alias", "brand_policy": "samsung_fold8"}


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
        for index, record in enumerate(self.records):
            for field in ("brand_id", "brand", "model_id", "model", "series_id", "series"):
                if not isinstance(record.get(field), str):
                    raise ValueError(f"phone catalog record {index} requires string {field}")
            if not isinstance(record.get("attributes"), dict):
                raise ValueError(f"phone catalog record {index} requires attributes")
            self._exact.setdefault(normalize_name(record["model"]), set()).add(index)
            for alias in model_aliases(record):
                self._aliases.setdefault(alias, set()).add(index)
            for brand_name in _brand_names(record["brand"]) | {normalize_name(record["brand_id"])}:
                self._brands.setdefault(brand_name, set()).add(index)
            if record["brand"] == "vivo" and normalize_name(record["model"]).startswith("vivoiqoo"):
                self._brands.setdefault("iqoo", set()).add(index)

    @classmethod
    def from_file(cls, path: str | Path = DEFAULT_CATALOG_PATH) -> "PhoneCatalog":
        content = Path(path).read_bytes()
        payload = json.loads(content.decode("utf-8-sig"))
        if not isinstance(payload, dict):
            raise ValueError("phone catalog must be a JSON object")
        return cls(payload, hashlib.sha256(content).hexdigest())

    def lookup(self, query: str, brand: str = "", limit: int = 8) -> dict:
        if not isinstance(query, str) or not isinstance(brand, str):
            raise ValueError("query and brand must be strings")
        if len(query) > MAX_QUERY_LENGTH or len(brand) > 100:
            raise ValueError("phone catalog query or brand is too long")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("limit must be an integer")
        result_limit = min(MAX_CANDIDATES, max(1, limit))
        normalized = normalize_name(query)
        allowed = self._brands.get(normalize_name(brand), set()) if brand.strip() else None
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
