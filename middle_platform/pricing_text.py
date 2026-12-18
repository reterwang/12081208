"""Bounded parsePricingText transport and evidence for purchase and listing text."""

import json
import re
import time
import unicodedata
from http.client import HTTPException, HTTPSConnection

from .alliance_specs import BRAND_PATTERN, normalized_choice
from .config import read_secret
from .phone_catalog import MAX_CANDIDATES, MAX_QUERY_LENGTH, MAX_RESULT_BYTES, model_aliases, normalize_name
from .tablet_specs import ACCESSORIES, compatible_scope, tablet_scope


_BUY = re.compile(r"^(?:请|麻烦)?(?:我|给我|帮我)?想?(?:求购|求|收|找|要|买|需要|准单求|谁有|有没有)\s*(?:[一两\d]*台|一个|个)?\s*")
_UNSAFE = re.compile(r"[\r\n@]|://|------|引用|出售|出货|取消|撤销|不收|不要|不买|微信|电话|\d{7,}|[A-Za-z0-9]{32,}")
_BRAND_IDS = {"10530": "苹果", "10531": "小米", "11509": "荣耀"}
_MODEL_END = re.compile(r"[a-z+]|\d(?!\d{1,3}g)|\s*(?:pro|max|plus|ultra|mini|air|[45]g|典藏版|非凡大师|青春版|至尊版)")


def storage_pair(value):
    if not isinstance(value, str):
        return {}
    match = re.fullmatch(r"\s*(?:(\d{1,2})\s*(?:gb?)?\s*\+\s*)?((?:32|64|128|256|512|1024|2048|4096)\s*(?:gb?)?|[124]\s*tb?)\s*", value, re.I)
    if not match:
        return {}
    sizes = {"capacity": normalized_choice("capacity", match[2].strip())}
    if match[1]:
        sizes["memory"] = f"{int(match[1])}G"
    return sizes


def _identifier(value):
    return str(value) if re.fullmatch(r"[1-9][0-9]{0,18}", str(value)) else None


def _candidate(row):
    if not isinstance(row, dict):
        return None
    category = {"101": "phone", "119": "tablet"}.get(str(row.get("cateId")))
    brand_id, model_id = _identifier(row.get("brandId")), _identifier(row.get("modelId"))
    name = row.get("name")
    if (not category or not brand_id or not model_id or not isinstance(name, str)
            or not re.fullmatch(r"[\w\u4e00-\u9fff .+()（）/-]{1,120}", name) or not name.strip()):
        return None
    scope = tablet_scope(name)
    if (scope is not None) != (category == "tablet"):
        return None
    prefix = re.match(BRAND_PATTERN, name.casefold())
    brands = {_BRAND_IDS.get(brand_id)}
    if prefix:
        brands.add(normalized_choice("brand", prefix[0]))
    brands.discard(None)
    if len(brands) != 1:
        return None
    candidate = {"category": category, "brand_id": brand_id, "brand": brands.pop(), "model_id": model_id,
                 "model": name.strip()}
    sizes = storage_pair(row.get("capacityName"))
    if sizes and (capacity_id := _identifier(row.get("capacityId"))):
        candidate.update(sizes, capacity_id=capacity_id)
    return candidate


def _responses_consistent(candidates):
    return len({(item["category"], item["brand_id"]) for item in candidates}) <= 1


class PricingText:
    def __init__(self, key_file):
        self.key_file = key_file

    def parse(self, text, *, timeout=1.5):
        if not text or len(text) > MAX_QUERY_LENGTH or _UNSAFE.search(text) or ACCESSORIES.search(text):
            return []
        try:
            token = read_secret(self.key_file)
            if not token:
                return None
            data = json.dumps({"text": text, "token": token}, ensure_ascii=False).encode("utf-8")
            connection = HTTPSConnection("openapi.zhuanzhuan.com", timeout=min(1.5, timeout))
            try:
                connection.request("POST", "/api/hero_ai/parsePricingText", body=data,
                                   headers={"Content-Type": "application/json"})
                response = connection.getresponse()
                if response.status != 200:
                    return None
                raw = response.read(MAX_RESULT_BYTES + 1)
            finally:
                connection.close()
            if len(raw) > MAX_RESULT_BYTES:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict) or str(payload.get("respCode")) != "0":
                return None
            rows = payload.get("respData")
            if not isinstance(rows, list) or len(rows) > MAX_CANDIDATES:
                return None
            candidates = {}
            for row in rows:
                item = _candidate(row)
                if not item:
                    return None
                identity = item["category"], item["brand_id"], item["model_id"]
                if candidates.setdefault(identity, item) != item:
                    return None
            return list(candidates.values())
        except (OSError, HTTPException, ValueError, RecursionError, OverflowError):
            return None


def _phone_fragment(text, candidate, brand=""):
    source = unicodedata.normalize("NFKC", text).casefold()
    brands = {normalized_choice("brand", word) for word in re.findall(BRAND_PATTERN, source)}
    if brands - {candidate["brand"]}:
        return None
    raw_model = normalize_name(candidate["model"])
    canonical_alias = (raw_model[len("iphone"):] if candidate["brand"] == "苹果" and raw_model.startswith("iphone")
                       else raw_model)
    if canonical_alias and re.search(r"(?<![a-z0-9])" + re.escape(canonical_alias) + r"(?![a-z0-9])", source):
        match = re.search(r"(?<![a-z0-9])" + re.escape(canonical_alias) + r"(?![a-z0-9])", source)
        if _MODEL_END.match(source[match.end():]):
            return None
        start = match.start()
        if candidate["brand"] == "苹果" and not brands:
            if not re.fullmatch(r"(?:苹果|apple|iphone)?1\d(?:pro(?:max)?|pm|p|plus|air)", canonical_alias) \
                    and normalized_choice("brand", brand) != candidate["brand"]:
                return None
            return text[start:match.end()]
        if not brands and not brand and re.fullmatch(r"1\d(?:pro(?:max)?|pm|p|plus|air)", canonical_alias):
            return text[start:match.end()]
        return text[start:match.end()]
    for alias in sorted(model_aliases(candidate), key=len, reverse=True):
        if not brands and not (candidate["brand"] == "苹果" and re.fullmatch(r"1\d(?:pro(?:max)?|p|pm|plus|air)", alias)):
            continue
        if alias.isdecimal() or len(alias) > 120:
            continue
        match = re.search(r"(?<![a-z0-9])" + r"[\s_·.()\-]*".join(map(re.escape, alias)), source)
        if not match or _MODEL_END.match(source[match.end():]):
            continue
        if alias == normalize_name(candidate["brand"]):
            continue
        if candidate["brand"] == "苹果" and not brands and normalized_choice("brand", brand) != candidate["brand"]:
            continue
        return text[match.start():match.end()]
    return None


def matched_candidate(text, candidates, *, tablet=None, brand=""):
    """Never promote a generic category, a price, or a partial name to an exact hit."""
    matches = []
    for candidate in candidates or ():
        if candidate["category"] == "tablet":
            scope = tablet_scope(candidate["model"])
            model_match = bool(tablet and scope and (
                scope.get("model") == tablet.get("model")
                or tablet.get("screen_size")
                and scope.get("model") == (tablet.get("model", "") + " " + tablet["screen_size"]).strip()
            ))
            compatible = bool(tablet and scope and all(tablet[key] == scope[key]
                                                       for key in tablet.keys() & scope.keys() if key != "model"))
            if (not tablet or tablet == {} or not compatible
                    or scope.get("brand") != candidate["brand"] or not model_match):
                continue
            fragment = text
        elif tablet is not None or not (fragment := _phone_fragment(text, candidate, brand)):
            continue
        matches.append((fragment, candidate))
    return matches[0] if len(matches) == 1 else (None, None)


class RequestEvidence:
    """One direct mention, with a shared budget for precheck and model-initiated lookups."""

    def __init__(self, request, provider, deadline, catalog_lookup=None):
        self.request = request
        self.provider = provider
        self.deadline = deadline
        self.catalog_lookup = catalog_lookup
        self.tablet = tablet_scope(request)
        self.cache = {}
        self.raw_cache = {}
        self.calls = 0

    @staticmethod
    def _bounded(result):
        if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) <= MAX_RESULT_BYTES:
            return result
        candidates = list(result.get("candidates", []))
        while candidates and len(json.dumps({**result, "candidates": candidates},
                                             ensure_ascii=False).encode("utf-8")) > MAX_RESULT_BYTES:
            candidates.pop()
        return {**result, "candidates": candidates, "truncated": True}

    def lookup(self, query=None, brand="", limit=8):
        text = query or self.request
        if not text or text not in self.request or _UNSAFE.search(text) or len(text) > MAX_QUERY_LENGTH:
            return None
        if query is None and not (_BUY.match(text) or self.tablet and re.search(r"安卓平板|android", text)):
            return None
        key = (text, brand, limit)
        if key in self.cache:
            return self.cache[key]
        if self.tablet == {}:
            return None
        if text in self.raw_cache:
            rows = self.raw_cache[text]
        else:
            rows = []
            remaining = self.deadline - time.monotonic() if self.deadline is not None else 1.5
            if self.provider and self.calls < 4 and remaining > 0.1:
                self.calls += 1
                rows = self.provider.parse(text, timeout=min(1.5, remaining))
            self.raw_cache[text] = rows
        if isinstance(rows, list) and not _responses_consistent(rows):
            rows = []
        fragment, item = matched_candidate(text, rows, tablet=self.tablet, brand=brand)
        if item and brand and normalized_choice("brand", brand) != item["brand"]:
            item = None
            fragment = None
        if not item and rows:
            relevant = []
            for candidate in rows:
                candidate_fragment, matched = matched_candidate(text, [candidate], tablet=self.tablet, brand=brand)
                if matched and (not brand or normalized_choice("brand", brand) == matched["brand"]):
                    relevant.append((candidate_fragment, matched))
            if relevant:
                result = {
                    "query": relevant[0][0] or text, "provider": "internal_api",
                    "match_type": "exact" if len(relevant) == 1 else "ambiguous",
                    "truncated": False, "total": len(relevant),
                    "candidates": [candidate for _fragment, candidate in relevant],
                }
                if self.tablet is not None:
                    result["tablet_scope"] = self.tablet
                result = self._bounded(result)
                self.cache[key] = result
                return result
        local_allowed = self.catalog_lookup and (
            query is not None or self.tablet is not None and self.tablet.get("model"))
        if not item and local_allowed:
            category = "tablet" if self.tablet is not None else "phone"
            local_query = self.request if self.tablet is not None else text
            try:
                local = self.catalog_lookup(query=local_query, brand=brand, limit=limit, category=category)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                local = None
            if isinstance(local, dict) and isinstance(local.get("candidates"), list):
                result = {**local, "query": text, "provider": "local_catalog"}
                if self.tablet is not None:
                    result["tablet_scope"] = self.tablet
                result = self._bounded(result)
                self.cache[key] = result
                return result
        if not item and self.tablet is None and not local_allowed:
            return None
        result = {"query": fragment or text, "provider": "internal_api" if item else "tablet_text",
                  "match_type": "exact" if item else "none", "truncated": False,
                  "total": int(bool(item)), "candidates": [item] if item else []}
        if self.tablet:
            result["tablet_scope"] = self.tablet
        result = self._bounded(result)
        self.cache[key] = result
        if fragment:
            self.cache[(fragment, brand, limit)] = result
        return result
