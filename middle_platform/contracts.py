"""Semantic integration contracts, independently versioned from vendor APIs."""
from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Protocol

from .config import read_secret


class IntegrationUnavailable(RuntimeError):
    """A required verified contract is missing or temporarily unavailable."""


class PurchaseInterpretationStopped(IntegrationUnavailable):
    """Model output needs clarification rather than a service-availability reply."""


def alliance_catalog_query(args):
    if set(args) - {"limit", "offset", "group_id"} or any(len(args.getlist(key)) != 1 for key in args):
        raise ValueError("invalid alliance catalog selectors")
    group_id = args.get("group_id")
    if group_id is not None and not re.fullmatch(r"R:\S{1,510}", group_id):
        raise ValueError("invalid WeCom group")
    limit, offset = int(args.get("limit", "1000")), int(args.get("offset", "0"))
    if not 1 <= limit <= 2000 or offset < 0:
        raise ValueError("invalid alliance catalog page")
    return limit, offset, group_id


class TradeBackend(Protocol):
    def resolve_member(self, wechat_id: str, group_id: str) -> dict: ...
    def query_goods(self, viewer_id: str, filters: dict, *, seller_id: str = "", group_id: str = "") -> dict: ...
    def resolve_product_reference(self, reference: str, viewer_id: str, *, seller_id: str = "", group_id: str = "") -> dict: ...
    def product_link(self, product_ids: list[str], viewer_id: str) -> str: ...
    def result_link(self, result_id: str, filters: dict, buyer_id: str) -> str: ...
    def can_private_message(self, merchant_id: str) -> str: ...
    def execute(self, operation: str, payload: dict, idempotency_key: str) -> dict: ...
    def inspect(self, action: dict) -> dict: ...
    def authenticate_viewer(self, credential: str) -> str: ...


class MissingTradeBackend:
    """Missing adapters never invent identity, visibility or successful writes."""

    def __getattr__(self, name):
        def unavailable(*args, **kwargs):
            raise IntegrationUnavailable("trade platform contract pending: " + name)
        return unavailable


class JsonEndpoint:
    """Authenticated JSON transport with bounded reads and no redirected credentials."""

    def __init__(self, url: str, key_file: str, *, timeout: int = 20, transport=None):
        self.url = url.rstrip("/")
        self.key_file = key_file
        self.timeout = timeout
        self.transport = transport
        if self.url:
            parsed = urllib.parse.urlsplit(self.url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("integration URL must be an HTTP address without embedded credentials")

    def request(self, method: str, path: str, body=None, *, timeout=None) -> dict:
        if not self.url:
            raise IntegrationUnavailable("integration endpoint is not configured")
        token = read_secret(self.key_file)
        if not token:
            raise IntegrationUnavailable("integration credential is not configured")
        if self.transport:
            result = self.transport(method, path, body, token)
        else:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, request, response, code, message, headers, new_url):
                    return None

            encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8") if body is not None else None
            request = urllib.request.Request(self.url + path, data=encoded, method=method,
                                             headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
                with opener.open(request, timeout=self.timeout if timeout is None else timeout) as response:
                    raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise IntegrationUnavailable("integration response exceeds limit")
                result = json.loads(raw)
            except (OSError, ValueError, urllib.error.URLError) as exc:
                raise IntegrationUnavailable("integration request failed; inspect external state before retrying a write") from exc
        if not isinstance(result, dict) or result.get("ok") is False:
            raise IntegrationUnavailable("integration returned an invalid response")
        return result


class SemanticTradeBackend:
    """Our adapter protocol; platform teams map it to authoritative business APIs."""

    def __init__(self, endpoint: JsonEndpoint, scope: str):
        self.endpoint = endpoint
        self.scope = scope

    def _call(self, name: str, payload: dict) -> dict:
        return self.endpoint.request("POST", "/v1/trade/" + name, {"scope": self.scope, **payload})

    def resolve_member(self, wechat_id, group_id):
        return self._call("resolve-member", {"wechat_id": wechat_id, "group_id": group_id})

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        return self._call("query-goods", {"viewer_id": viewer_id, "filters": filters, "seller_id": seller_id, "group_id": group_id})

    def resolve_product_reference(self, reference, viewer_id, *, seller_id="", group_id=""):
        return self._call("resolve-product-reference", {"reference": reference, "viewer_id": viewer_id,
                                                      "seller_id": seller_id, "group_id": group_id})

    def product_link(self, product_ids, viewer_id):
        return self._link(self._call("product-link", {"product_ids": product_ids, "viewer_id": viewer_id}))

    def result_link(self, result_id, filters, buyer_id):
        return self._link(self._call("result-link", {"result_id": result_id, "filters": filters, "buyer_id": buyer_id}))

    @staticmethod
    def _link(result):
        link = result.get("url")
        if not isinstance(link, str) or not link.startswith("https://"):
            raise IntegrationUnavailable("platform did not provide a verified HTTPS result link")
        return link

    def can_private_message(self, merchant_id):
        result = self._call("private-channel", {"merchant_id": merchant_id})
        return str(result.get("conversation_id") or "") if result.get("allowed") is True else ""

    def execute(self, operation, payload, idempotency_key):
        if operation not in {"mark_sold", "sync_membership"}:
            raise ValueError("platform operation is outside the approved allowlist")
        return self._call("execute", {"operation": operation, "payload": payload, "idempotency_key": idempotency_key})

    def inspect(self, action):
        return self._call("inspect", {"action_key": action["action_key"], "operation": action.get("kind")})

    def authenticate_viewer(self, credential):
        result = self._call("authenticate-viewer", {"credential": credential})
        if result.get("authenticated") is not True or not result.get("merchant_id"):
            raise PermissionError("viewer authentication required")
        return str(result["merchant_id"])


GROUP_POSTING_REMINDER_CLASS = "group_posting_reminder"


class Messenger:
    """Channel executor; submission and recipient-visible delivery remain distinct."""

    def __init__(self, endpoint: JsonEndpoint, scope: str, enabled: bool = False, *, posting_reminders_enabled: bool = False):
        self.endpoint, self.scope, self.enabled = endpoint, scope, enabled
        self.posting_reminders_enabled = posting_reminders_enabled

    def send(self, payload, idempotency_key):
        enabled = self.posting_reminders_enabled if payload.get("message_class") == GROUP_POSTING_REMINDER_CLASS else self.enabled
        if not enabled:
            return {"state": "blocked", "reason": "outbound execution is not enabled"}
        channel_payload = {field: value for field, value in payload.items() if field not in {"batch_id", "category", "supersedes"}}
        return self.endpoint.request("POST", "/v1/channel/send", {
            "scope": self.scope, "payload": channel_payload, "idempotency_key": idempotency_key,
        })

    def inspect(self, action):
        return self.endpoint.request("POST", "/v1/channel/inspect", {
            "scope": self.scope, "action_key": action["action_key"],
        })


DEVICE_FIELDS = frozenset({"category", "model_id", "year", "screen_size", "network", "platform"})
FILTER_KEYS = DEVICE_FIELDS | frozenset({"brand", "model", "memory", "capacity", "condition", "color", "price_min", "price_max", "price_prefer",
                         "model_options", "options", "battery_min", "battery_max", "original", "location", "purchase_channel", "warranty_days_min"})
SPEC_FILTER_FIELDS = {"price_min": "price", "price_max": "price", "battery_min": "battery_health",
                      "battery_max": "battery_health", "warranty_days_min": "warranty_days"}
PRODUCT_CONDITION_FIELDS = frozenset({"battery_health", "original", "location", "purchase_channel", "warranty_days"})
STRUCTURED_CONDITION_KEYS = DEVICE_FIELDS | frozenset({"model_options", "options", "battery_min", "battery_max", "original", "location", "purchase_channel", "warranty_days_min"})
MODEL_ALIASES = {"15pro": "15 Pro", "iphone15pro": "15 Pro", "16pro": "16 Pro", "iphone16pro": "16 Pro"}
BRAND_ALIASES = {"apple": "苹果", "iphone": "苹果", "huawei": "华为"}
GIGABYTE_SPEC = re.compile(r"([0-9]+)\s*([gt])b?", re.IGNORECASE)


def normalize_model(value: str) -> str:
    return MODEL_ALIASES.get("".join(value.split()).casefold(), value)


def _normalize_text_filter(field: str, value: str) -> str:
    if field == "model":
        return normalize_model(value)
    if field == "brand":
        return BRAND_ALIASES.get(value.strip().casefold(), value)
    if field in {"memory", "capacity"} and (size := GIGABYTE_SPEC.fullmatch(value.strip())):
        return str(int(size[1]) * (1024 if size[2].casefold() == "t" else 1)) + "G"
    return value


def normalize_filters(filters: dict) -> dict:
    return {field: [normalize_filters(option) for option in value] if field == "model_options" else
            {name: list(dict.fromkeys(_normalize_text_filter(name, choice) for choice in choices))
             for name, choices in value.items()} if field == "options" else
            _normalize_text_filter(field, value) if isinstance(value, str) else value
            for field, value in filters.items()}


def _model_branch(shared: dict, model: dict) -> dict:
    common_options = shared.get("options", {})
    local_options = model.get("options", {})
    for common, local in ((shared, model), (common_options, local_options)):
        if any(common[key] != local[key] for key in common.keys() & local.keys() if key != "options"):
            raise ValueError("model-specific conditions cannot override shared conditions")
    branch = {**shared, **model}
    if common_options or local_options:
        branch["options"] = {**common_options, **local_options}
    return branch


def validate_filters(filters: dict, *, text_limit: int = 120) -> dict:
    """Explicit requirements must be representable and finite, never silently removed."""
    if not isinstance(filters, dict) or set(filters) - FILTER_KEYS:
        raise ValueError("unsupported explicit demand conditions")
    if DEVICE_FIELDS & filters.keys():
        if "model_options" in filters or ("model_id" in filters and not {"brand", "model"} <= filters.keys()):
            raise ValueError("device identity must belong to one model")
        if filters.get("category", "phone") != "tablet" and (DEVICE_FIELDS - {"model_id"}) & filters.keys():
            raise ValueError("tablet conditions require a tablet request")
        for field, pattern in (("model_id", r"[1-9][0-9]{0,18}"), ("year", r"20[12]\d"),
                               ("screen_size", r"(?:[7-9]|1[0-8])(?:\.\d{1,2})?"),
                               ("network", "wifi|cellular"), ("platform", "android")):
            if field in filters and (not isinstance(filters[field], str) or not re.fullmatch(pattern, filters[field])):
                raise ValueError("invalid device specification")
    if "model_options" in filters:
        models = filters["model_options"]
        if (not isinstance(models, list) or not 2 <= len(models) <= 10 or set(filters) & {"brand", "model"}
                or any(not isinstance(model, dict) or "model_options" in model or not {"brand", "model"} <= model.keys()
                       for model in models)):
            raise ValueError("accepted models require separate brand/model pairs")
        shared = validate_filters({key: value for key, value in filters.items() if key != "model_options"},
                                  text_limit=text_limit)
        normalized = [validate_filters(model, text_limit=text_limit) for model in models]
        identities = {(model["brand"].strip().casefold(), model["model"].strip().casefold()) for model in normalized}
        if len(identities) != len(models):
            raise ValueError("accepted models must be distinct")
        for model in normalized:
            validate_filters(_model_branch(shared, model), text_limit=text_limit)
        return {**shared, "model_options": normalized}
    for key, value in filters.items():
        if key == "options":
            if (not isinstance(value, dict) or not value or set(value) - {"capacity", "color", "condition"}
                    or set(value) & set(filters)):
                raise ValueError("alternative specifications conflict with scalar conditions")
            for choices in value.values():
                if (not isinstance(choices, list) or not 1 <= len(choices) <= 20
                        or any(not isinstance(choice, str) or not choice.strip() or len(choice) > 120 for choice in choices)):
                    raise ValueError("invalid alternative specifications")
        elif key == "original":
            if type(value) is not bool:
                raise ValueError("original condition requires a verified boolean")
        elif key in {"price_min", "price_max", "price_prefer", "battery_min", "battery_max", "warranty_days_min"}:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError("invalid numeric condition")
            if key.startswith("battery_") and value > 100 or key == "warranty_days_min" and type(value) is not int:
                raise ValueError("invalid battery or warranty condition")
        elif not isinstance(value, str) or not value.strip() or len(value) > text_limit:
            raise ValueError("invalid explicit condition")
    if filters.get("price_min", 0) > filters.get("price_max", float("inf")):
        raise ValueError("price range is reversed")
    if "price_prefer" in filters and not filters.get("price_min", 0) <= filters["price_prefer"] <= filters.get("price_max", float("inf")):
        raise ValueError("preferred price must be inside the price range")
    if filters.get("battery_min", 0) > filters.get("battery_max", 100):
        raise ValueError("battery range is reversed")
    return normalize_filters(filters)


def filter_branches(filters: dict) -> list[dict]:
    filters = validate_filters(filters)
    options = filters.get("model_options")
    if options is None:
        return [filters]
    shared = {key: value for key, value in filters.items() if key != "model_options"}
    return [_model_branch(shared, option) for option in options]


def query_goods_options(backend, viewer_id: str, filters: dict, **scope) -> dict:
    branches = filter_branches(filters)
    if len(branches) == 1:
        return backend.query_goods(viewer_id, branches[0], **scope)
    snapshots = []
    for branch in branches:
        try:
            snapshot = backend.query_goods(viewer_id, branch, **scope)
            if (not isinstance(snapshot, dict) or snapshot.get("complete") is not True
                    or snapshot.get("permission_checked") is not True or not isinstance(snapshot.get("products"), list)):
                raise IntegrationUnavailable("model inventory coverage is incomplete")
            snapshots.append(snapshot)
        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError) as error:
            raise IntegrationUnavailable(f"机型 {branch['model']} 查货未完成，请核对后重查全部可接受机型") from error
    first = snapshots[0]
    provenance = ("data_source", "dataset_id", "source", "synthetic", "catalog_version")
    if any(any(snapshot.get(key) != first.get(key) for key in provenance) for snapshot in snapshots):
        raise IntegrationUnavailable("各机型的查货来源不一致，查询未完成")
    products = [snapshot["products"][index] for index in range(max(len(snapshot["products"]) for snapshot in snapshots))
                for snapshot in snapshots if index < len(snapshot["products"])]
    return {**first, "products": products,
            "quantity_reliable": all(snapshot.get("quantity_reliable") is True for snapshot in snapshots),
            "complete": True, "model_queries": [{"filters": branch, "status": "checked"} for branch in branches]}


def match_conditions(product: dict, filters: dict) -> bool | None:
    filters = validate_filters(filters)
    if not isinstance(product, dict):
        return None
    if "model_options" in filters:
        matches = [match_conditions(product, branch) for branch in filter_branches(filters)]
        return True if True in matches else None if None in matches else False
    missing = False
    for key, expected in filters.items():
        if key == "price_prefer":
            continue
        if key == "options":
            for field, choices in expected.items():
                value = product.get(field)
                if not isinstance(value, str) or not value.strip():
                    missing = True
                elif not any(_normalize_text_filter(field, value).casefold().replace(" ", "") ==
                             choice.casefold().replace(" ", "") for choice in choices):
                    return False
            continue
        field = SPEC_FILTER_FIELDS.get(key, key)
        actual = product.get(field)
        if key == "original":
            if type(actual) is not bool:
                missing = True
            elif actual != expected:
                return False
        elif key in SPEC_FILTER_FIELDS:
            if (type(actual) not in (int, float) or not math.isfinite(actual) or actual < 0
                    or field == "battery_health" and actual > 100
                    or field == "warranty_days" and type(actual) is not int):
                missing = True
            elif key.endswith("_min") and actual < expected or key.endswith("_max") and actual > expected:
                return False
        elif not isinstance(actual, str) or not actual.strip():
            missing = True
        elif _normalize_text_filter(key, actual).casefold().replace(" ", "") != expected.casefold().replace(" ", ""):
            return False
    return None if missing else True


def exact_match(product: dict, filters: dict) -> bool:
    try:
        quantity = product.get("quantity", 1)
        return (product.get("status") == "available" and type(quantity) is int and quantity > 0
                and match_conditions(product, filters) is True)
    except (TypeError, ValueError):
        return False


def validate_snapshot(snapshot: dict, filters: dict, *, preferred_group_id: str = "") -> dict:
    """Require permission proof and deduplicate by stable inventory identity."""
    validate_filters(filters)
    if not isinstance(snapshot, dict) or snapshot.get("permission_checked") is not True:
        raise IntegrationUnavailable("platform must verify current viewer permissions")
    if STRUCTURED_CONDITION_KEYS & filters.keys() and snapshot.get("complete") is not True:
        raise IntegrationUnavailable("求购全部机型和条件的库存覆盖尚未核实，不能确认匹配或无货")
    unique = {}
    reliable = snapshot.get("quantity_reliable") is True
    products = snapshot.get("products", [])
    if not isinstance(products, list):
        raise IntegrationUnavailable("invalid platform inventory snapshot")
    if preferred_group_id:
        products = sorted(products, key=lambda product: not isinstance(product, dict) or product.get("group_id") != preferred_group_id)
    for product in products:
        if (isinstance(product, dict) and product.get("status") == "available"
                and match_conditions(product, filters) is None):
            raise IntegrationUnavailable("货源缺少或未核实求购条件所需参数，不能确认匹配或无货")
        if not isinstance(product, dict) or not product.get("id") or not exact_match(product, filters):
            continue
        stock_key = product.get("stock_id") or product["id"]
        if not isinstance(stock_key, str):
            raise IntegrationUnavailable("invalid inventory identity")
        prior = unique.get(stock_key)
        if prior and any(prior.get(key) != product.get(key) for key in ("quantity", "version", "seller_id", "price")):
            reliable = False
        unique.setdefault(stock_key, product)
        if type(product.get("quantity")) is not int or product["quantity"] < 0 or not product.get("stock_id"):
            reliable = False
    matched = list(unique.values())
    group_matches = [item for item in matched if preferred_group_id and item.get("group_id") == preferred_group_id]
    return {**snapshot, "products": matched, "quantity_reliable": reliable,
            "quantity": sum(item["quantity"] for item in matched) if reliable else None,
            "preferred_group_id": preferred_group_id, "group_match_count": len(group_matches),
            "group_match_quantity": sum(item["quantity"] for item in group_matches) if reliable else None}
