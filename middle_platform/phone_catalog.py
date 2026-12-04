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
APPLE_SHORTHAND = r"\d{1,2}(?:pro(?:max)?|pm|p|plus|air)"
TRADE_BRAND_PROMPT = """本贸易群的品牌规则有界：明确品牌优先。未写品牌的数字加Pro/Pro Max/P/PM/Plus/Air可按苹果查询；国行加纯数字代际也可按苹果查。它们是业务规则推断，brand_source仍为catalog。单独Pro、普通裸数字、X100、Note和目录没有的代际不能默认苹果。每个可接受机型独立查目录，机型、编号必须来自实际候选；目录颜色容量不替买家改条件。"""


def normalize_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    return re.sub(r"[\s_\-·.()\[\]]+", "", normalized)


def _standalone_model(query, source):
    text = unicodedata.normalize("NFKC", source).casefold()
    pattern = r"[\s_\-·.()\[\]]*".join(re.escape(character) for character in query)
    for match in re.finditer(pattern, text):
        prefix = text[:match.start()]
        suffix = text[match.end():]
        if suffix and (suffix[0].isdigit() or query.isdecimal() and re.match(r"[a-z]|台|部|个", suffix)):
            continue
        if not prefix or not re.search(r"[a-z0-9]$", prefix):
            return True
        if re.search(r"(?<![a-z0-9])" + APPLE_SHORTHAND + "$", normalize_name(prefix)):
            return True
    return False


def _trade_brand_contexts(query, texts, names):
    contexts = []
    for text in texts:
        normalized = normalize_name(text)
        for occurrence in re.finditer(re.escape(query), normalized):
            prefix, suffix = normalized[:occurrence.start()], normalized[occurrence.end():]
            following = re.search(APPLE_SHORTHAND, suffix)
            if following:
                suffix = suffix[:following.start()]
            suffix = re.split(r"或者|还是|以及|或|和|、|/|，|,|；|;", suffix)[0]
            previous = list(re.finditer(APPLE_SHORTHAND, prefix))
            latest = prefix[previous[-1].end():] if previous else prefix
            if any(name in latest for name in names):
                prefix = latest
            contexts.append((prefix + " " + suffix, _standalone_model(query, prefix + query + suffix)))
    return contexts


def trade_catalog_lookup(lookup, arguments, source_texts):
    """Apply only authorized trade shorthand rules to a source-backed lookup."""
    if (not isinstance(arguments, dict) or not isinstance(arguments.get("query"), str)
            or set(arguments) - {"query", "brand", "limit"}):
        raise ValueError("invalid catalog lookup arguments")
    query = normalize_name(arguments["query"])
    texts = [text for text in source_texts if isinstance(text, str) and query in normalize_name(text)]
    if not query or not texts:
        raise ValueError("catalog query must occur in the original message")
    owner = getattr(lookup, "__self__", None)
    records = getattr(owner, "records", [])
    names = {name for record in records for name in _brand_names(record["brand"]) if len(name) >= 2}
    names.update({"苹果", "apple", "iphone", "小米", "xiaomi", "红米", "redmi", "华为", "huawei",
                  "荣耀", "honor", "vivo", "iqoo", "oppo", "realme", "真我", "三星", "samsung", "一加", "oneplus"})
    model_query = re.sub(r"^国行", "", query)
    shorthand = re.fullmatch(APPLE_SHORTHAND, model_query)
    normalized_texts = [normalize_name(text) for text in texts]
    contexts = (_trade_brand_contexts(query, texts, names) if shorthand or model_query.isdecimal()
                else [(text, _standalone_model(query, text)) for text in normalized_texts])
    mentioned = {name for name in names if any(name in text for text, _standalone in contexts)}
    query_brands = {name for name in mentioned if name in query}
    mainland = (model_query.isdecimal() and 1 <= len(model_query) <= 2 and any(
        re.search(r"国行[\s_\-]*" + re.escape(model_query) + r"(?![0-9a-z]|台|部|个)",
                  unicodedata.normalize("NFKC", text).casefold()) for text in texts))
    default_apple = bool((shorthand or mainland) and any(standalone and not any(name in text for name in names)
                                                       for text, standalone in contexts))
    supplied = arguments.get("brand", "")
    if not isinstance(supplied, str):
        raise ValueError("catalog brand must be a string")
    supplied = normalize_name(supplied)
    apple_names = {"苹果", "apple", "iphone"}
    if supplied and not (supplied in mentioned or supplied in apple_names and mentioned & apple_names
                         or default_apple and supplied in apple_names):
        raise ValueError("catalog brand must occur in the original message or follow the trade rule")
    effective = dict(arguments)
    policy = None
    if default_apple and (not supplied or supplied in apple_names):
        effective["brand"] = "苹果"
        policy = "mainland_generation_apple" if mainland else "unbranded_pro_apple"
    elif not supplied and mentioned and not query_brands and (shorthand or model_query.isdecimal()):
        if mentioned <= apple_names:
            effective["brand"] = "苹果"
        elif len(mentioned) == 1:
            effective["brand"] = next(iter(mentioned))
    if query.startswith("国行") and (default_apple or effective.get("brand")):
        effective["query"] = model_query
    result = lookup(**effective)
    if effective["query"] != arguments["query"]:
        result = {**result, "query": arguments["query"]}
    if policy:
        result = {**result, "brand_policy": policy}
    return result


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
