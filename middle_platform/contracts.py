"""Semantic integration contracts, independently versioned from vendor APIs."""
from __future__ import annotations

import copy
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

    def __init__(self, message, *, reason_code="", query_receipt=None):
        super().__init__(message)
        self.reason_code = reason_code
        self.query_receipt = query_receipt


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

    def request(self, method: str, path: str, body=None) -> dict:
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
                with opener.open(request, timeout=self.timeout) as response:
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
        payload = action.get("payload") or {}
        return self._call("inspect", {"action_key": action["action_key"], "operation": payload.get("operation", action.get("kind")),
                                      "payload": copy.deepcopy(payload), "attempt": action.get("attempts")})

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


FILTER_KEYS = frozenset({
    "brand", "model", "memory", "capacity", "condition", "color", "price_min", "price_max",
    "model_options", "options", "battery_min", "battery_max", "original", "location",
    "purchase_channel", "warranty_days_min", "excluded", "unrestricted",
})
SPEC_FILTER_FIELDS = {
    "price_min": "price", "price_max": "price", "battery_min": "battery_health",
    "battery_max": "battery_health", "warranty_days_min": "warranty_days",
}
PRODUCT_CONDITION_FIELDS = frozenset({"battery_health", "original", "location", "purchase_channel", "warranty_days"})
INVENTORY_FACT_FIELDS = ("quantity", "version", "seller_id", "price", "status", "brand", "model", "memory", "capacity",
                         "condition", "color", "battery_health", "warranty_days", "original", "location", "purchase_channel")
STRUCTURED_CONDITION_KEYS = frozenset({
    "model_options", "options", "battery_min", "battery_max", "original", "location",
    "purchase_channel", "warranty_days_min", "excluded",
})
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
    return {
        field: [normalize_filters(option) for option in value] if field == "model_options" else
        {name: list(dict.fromkeys(_normalize_text_filter(name, choice) for choice in choices))
         for name, choices in value.items()} if field == "options" else
        [_normalize_text_filter(field, choice) for choice in value] if field == "unrestricted" else
        list(value) if field == "excluded" else
        _normalize_text_filter(field, value) if isinstance(value, str) else value
        for field, value in filters.items()
    }


def validate_filters(filters: dict) -> dict:
    """Explicit requirements must be representable and finite, never silently removed."""
    if not isinstance(filters, dict) or set(filters) - FILTER_KEYS:
        raise ValueError("unsupported explicit demand conditions")
    for key, value in filters.items():
        if key == "model_options":
            if (not isinstance(value, list) or not 2 <= len(value) <= 10 or
                    set(filters) & {"brand", "model"} or
                    any(not isinstance(option, dict) or set(option) != {"brand", "model"}
                        for option in value)):
                raise ValueError("accepted models require separate brand/model pairs and shared conditions")
            normalized = [validate_filters(option) for option in value]
            if len({json.dumps(option, sort_keys=True, ensure_ascii=False) for option in normalized}) != len(value):
                raise ValueError("accepted models must be distinct")
        elif key == "options":
            if (not isinstance(value, dict) or not value or set(value) - {"capacity", "color", "condition"}
                    or set(value) & set(filters)):
                raise ValueError("alternative specifications conflict with scalar conditions")
            for choices in value.values():
                if (not isinstance(choices, list) or not 1 <= len(choices) <= 20 or
                        any(not isinstance(choice, str) or not choice.strip() or len(choice) > 120
                            for choice in choices)):
                    raise ValueError("invalid alternative specifications")
        elif key == "unrestricted":
            if (not isinstance(value, list) or not 1 <= len(value) <= 3 or
                    any(not isinstance(item, str) or item not in {"condition", "color", "capacity"} for item in value) or
                    len(set(value)) != len(value)):
                raise ValueError("invalid unrestricted fields")
            if any(item in filters or isinstance(filters.get("options"), dict) and item in filters["options"] for item in value):
                raise ValueError("unrestricted field also has a restriction")
        elif key == "excluded":
            if (not isinstance(value, list) or not 1 <= len(value) <= 20 or
                    any(not isinstance(item, str) or not item.strip() or len(item) > 120 for item in value)):
                raise ValueError("invalid excluded conditions")
        elif key == "original":
            if type(value) is not bool:
                raise ValueError("original condition requires a verified boolean")
        elif key in {"price_min", "price_max", "battery_min", "battery_max", "warranty_days_min"}:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError("invalid numeric condition")
            if (key.startswith("battery_") and value > 100 or
                    key == "warranty_days_min" and type(value) is not int):
                raise ValueError("invalid battery or warranty condition")
        elif not isinstance(value, str) or not value.strip() or len(value) > 120:
            raise ValueError("invalid explicit condition")
    if filters.get("price_min", 0) > filters.get("price_max", float("inf")):
        raise ValueError("price range is reversed")
    if filters.get("battery_min", 0) > filters.get("battery_max", 100):
        raise ValueError("battery range is reversed")
    return normalize_filters(filters)


def filter_branches(filters: dict) -> list[dict]:
    """Expand accepted models while retaining one shared quantity/condition set."""
    normalized = validate_filters(filters)
    options = normalized.get("model_options")
    if options is None:
        return [normalized]
    shared = {key: value for key, value in normalized.items() if key != "model_options"}
    return [{**shared, **option} for option in options]


def _same_provenance(snapshots: list[dict]) -> bool:
    if not snapshots:
        return False
    fields = ("data_source", "dataset_id", "source", "synthetic", "catalog_version")
    first = snapshots[0]
    return all(all(snapshot.get(field) == first.get(field) for field in fields) for snapshot in snapshots[1:])


def query_goods_options(backend, viewer_id: str, filters: dict, *, query_context=None, **scope) -> dict:
    """Query every accepted model and union only complete, same-source snapshots."""
    branches = filter_branches(filters)
    if any(branch.get("excluded") for branch in branches):
        raise IntegrationUnavailable("raw excluded conditions require authoritative matching evidence")
    snapshots = []
    for branch in branches:
        try:
            snapshot = backend.query_goods(viewer_id, copy.deepcopy(branch), **scope)
            if not isinstance(snapshot, dict) or snapshot.get("permission_checked") is not True:
                raise IntegrationUnavailable("platform must verify current viewer permissions")
            if snapshot.get("complete") is not True:
                raise IntegrationUnavailable("accepted model inventory coverage is incomplete")
            if not any(isinstance(snapshot.get(key), str) and snapshot[key].strip() for key in ("source", "data_source")):
                raise IntegrationUnavailable("inventory source is unverified")
            if snapshot.get("data_source") in {"sample", "synthetic"} and not snapshot.get("dataset_id"):
                raise IntegrationUnavailable("inventory dataset is unverified")
            if not isinstance(snapshot.get("products"), list):
                raise IntegrationUnavailable("invalid inventory products")
            identities = {}
            for product in snapshot["products"]:
                if (not isinstance(product, dict) or not isinstance(product.get("id"), str) or not product["id"].strip() or
                        not isinstance(product.get("stock_id"), str) or not product["stock_id"].strip()):
                    raise IntegrationUnavailable("inventory identity is unverified")
                prior = identities.get(product["stock_id"])
                if prior and any(prior.get(key) != product.get(key) for key in INVENTORY_FACT_FIELDS):
                    raise IntegrationUnavailable("inventory identity has conflicting facts")
                identities.setdefault(product["stock_id"], product)
                if product.get("status") not in {"available", "sold", "unlisted"}:
                    raise IntegrationUnavailable("inventory availability is unverified")
                if type(product.get("quantity")) is not int or product["quantity"] < 0:
                    raise IntegrationUnavailable("inventory quantity is unverified")
                if scope.get("group_id") and product.get("group_id") != scope["group_id"]:
                    raise IntegrationUnavailable("inventory group is outside the query scope")
                if scope.get("seller_id") and product.get("seller_id") != scope["seller_id"]:
                    raise IntegrationUnavailable("inventory seller is outside the query scope")
                if any(key in product and product[key] != snapshot.get(key) for key in ("data_source", "dataset_id", "source")):
                    raise IntegrationUnavailable("inventory product source is inconsistent")
            snapshot = validate_snapshot(snapshot, branch, preferred_group_id=scope.get("group_id", ""),
                                         query_context={**query_context, "filters": branch} if query_context else None)
            if snapshot.get("quantity_reliable") is not True:
                raise IntegrationUnavailable("inventory quantity or identity is unverified")
            snapshots.append(snapshot)
        except (IntegrationUnavailable, PermissionError, OSError, ValueError, TypeError) as error:
            if query_context:
                raise query_unavailable(query_context, getattr(error, "reason_code", "") or "branch_unknown") from None
            raise IntegrationUnavailable(f"model {branch.get('model', '')} inventory query is unknown") from error
    if not _same_provenance(snapshots):
        raise IntegrationUnavailable("accepted model inventory sources are inconsistent")
    if query_context and any(snapshot["query_receipt"]["source"] != snapshots[0]["query_receipt"]["source"]
                             for snapshot in snapshots[1:]):
        raise query_unavailable(query_context, "source_conflict")
    unique = {}
    reliable = all(snapshot.get("quantity_reliable") is True for snapshot in snapshots)
    for snapshot in snapshots:
        for product in snapshot["products"]:
            stock_key = product.get("stock_id") or product.get("id")
            if not isinstance(stock_key, str):
                raise IntegrationUnavailable("invalid inventory identity")
            prior = unique.get(stock_key)
            if prior and any(prior.get(key) != product.get(key) for key in INVENTORY_FACT_FIELDS):
                raise IntegrationUnavailable("inventory identity has conflicting facts")
            unique.setdefault(stock_key, product)
    first = snapshots[0]
    products = list(unique.values())
    group_products = [item for item in products if scope.get("group_id") and item.get("group_id") == scope["group_id"]]
    evidence = {"query_evidence": {"query": _query_fields(query_context), "source": first["query_receipt"]["source"],
                                 "coverage": {"complete": True, "basis": "all_model_branches"}}} if query_context else {}
    return {**first, **evidence, "products": products, "quantity_reliable": reliable,
            "quantity": sum(item["quantity"] for item in products) if reliable else None,
            "group_match_count": len(group_products),
            "group_match_quantity": sum(item["quantity"] for item in group_products) if reliable else None,
            "complete": all(snapshot.get("complete") is True for snapshot in snapshots),
            "model_queries": [{"filters": branch, "status": "checked",
                **({"query_receipt": snapshot["query_receipt"]} if query_context else {})}
                for branch, snapshot in zip(branches, snapshots)]}


def _query_fields(context):
    return {"viewer_id": context["viewer_id"], "filters": copy.deepcopy(validate_filters(context["filters"])),
            "group_id": context.get("group_id", ""), "seller_id": context.get("seller_id", "")}


def query_unavailable(context, reason_code):
    if reason_code not in {"products_missing", "permission_unverified", "permission_denied", "source_unverified", "source_conflict",
                           "query_scope_conflict", "coverage_incomplete", "product_facts_unverified", "query_unavailable",
                           "invalid_snapshot", "branch_unknown"}:
        reason_code = "query_unavailable"
    receipt = {"schema_version": 1, "outcome": "unknown", "reason_code": reason_code,
               "query": _query_fields(context), "queried_at": context.get("queried_at")}
    return IntegrationUnavailable("inventory query is unknown: " + reason_code,
                                  reason_code=reason_code, query_receipt=receipt)


def query_goods_snapshot(backend, viewer_id, filters, *, queried_at, seller_id="", group_id="", preferred_group_id=""):
    context = {"viewer_id": viewer_id, "filters": validate_filters(filters), "seller_id": seller_id,
               "group_id": group_id, "queried_at": queried_at}
    try:
        normalized = context["filters"]
        snapshot = (query_goods_options(backend, viewer_id, copy.deepcopy(normalized), query_context=context,
                                       seller_id=seller_id, group_id=group_id)
                    if STRUCTURED_CONDITION_KEYS & normalized.keys()
                    else backend.query_goods(viewer_id, copy.deepcopy(normalized), seller_id=seller_id, group_id=group_id))
        result = validate_snapshot(snapshot, normalized, preferred_group_id=preferred_group_id, query_context=context)
        result.pop("query_evidence", None)
        return result
    except IntegrationUnavailable as error:
        if error.query_receipt and error.query_receipt.get("query") == _query_fields(context):
            raise
        raise query_unavailable(context, error.reason_code or "invalid_snapshot") from None
    except PermissionError:
        raise query_unavailable(context, "permission_denied") from None
    except (TimeoutError, ConnectionError, OSError):
        raise query_unavailable(context, "query_unavailable") from None
    except (ValueError, TypeError):
        raise query_unavailable(context, "invalid_snapshot") from None


def resolve_product_reference_snapshot(backend, reference, viewer_id, *, resolved_at, seller_id="", group_id=""):
    context = {"viewer_id": viewer_id, "filters": {}, "seller_id": seller_id, "group_id": group_id, "queried_at": resolved_at}
    try:
        resolved = backend.resolve_product_reference(reference, viewer_id, seller_id=seller_id, group_id=group_id)
        if not isinstance(resolved, dict) or resolved.get("reference") != reference:
            raise IntegrationUnavailable("original reference was not verified")
        identifiers, products = resolved.get("product_ids"), resolved.get("products")
        if (not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 100
                or any(not isinstance(identifier, str) or not identifier.strip() for identifier in identifiers)
                or len(set(identifiers)) != len(identifiers) or not isinstance(products, list)
                or len(products) != len(identifiers) or any(not isinstance(product, dict) for product in products)
                or {product.get("id") for product in products} != set(identifiers)):
            raise IntegrationUnavailable("original reference collection is incomplete")
        if any(seller_id and product.get("seller_id") != seller_id or group_id and product.get("group_id") != group_id
               for product in products):
            raise PermissionError("original reference is outside the requested seller or group")
        if any(not exact_match(product, {}) for product in products):
            raise ValueError("original reference is no longer available")
        evidence = resolved.get("query_evidence")
        if (not isinstance(evidence, dict) or evidence.get("reference") != reference
                or evidence.get("product_ids") != identifiers
                or not isinstance(evidence.get("coverage"), dict)
                or evidence["coverage"].get("basis") != "reference_collection"):
            raise IntegrationUnavailable("original reference coverage is unverified")
        snapshot = validate_snapshot(resolved, {}, query_context=context)
        proof = snapshot["query_receipt"]
        receipt = {"schema_version": 1, "reference": reference, "product_ids": list(identifiers),
                   "viewer_id": viewer_id, "seller_id": seller_id, "group_id": group_id,
                   "source": proof["source"], "coverage": proof["coverage"], "permission_checked": True,
                   "catalog_version": resolved.get("catalog_version") if type(resolved.get("catalog_version")) is int else None,
                   "synthetic": proof["source"]["domain"] == "synthetic",
                   "resolved_at": resolved_at}
        return {"reference": reference, "product_ids": list(identifiers), "products": copy.deepcopy(products),
                "permission_checked": True, "quantity_reliable": snapshot["quantity_reliable"],
                "reference_receipt": receipt}
    except PermissionError:
        raise PermissionError("original reference permission or scope was denied") from None
    except (ValueError, TypeError):
        raise ValueError("original reference or current availability is invalid") from None
    except (IntegrationUnavailable, OSError):
        raise IntegrationUnavailable("original reference resolution is unknown") from None


def _safe_source(source):
    if not isinstance(source, dict) or source.get("domain") not in {"sample", "synthetic", "provider"}:
        return None
    if not isinstance(source.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", source["id"]):
        return None
    result = {"id": source["id"], "domain": source["domain"]}
    for field in ("dataset_id", "version"):
        value = source.get(field)
        if value is not None:
            if not isinstance(value, str) or not value.strip() or len(value) > 200 or not value.isprintable():
                return None
            result[field] = value
    observed = source.get("observed_at")
    if observed is not None and (type(observed) not in {int, float} or not math.isfinite(observed) or observed < 0):
        return None
    result["observed_at"] = observed
    if not result.get("version") and observed is None:
        return None
    if result["domain"] in {"sample", "synthetic"} and not result.get("dataset_id"):
        return None
    return result


def membership_snapshot(member, target, *, observed_after, now):
    evidence = member.get("membership_evidence")
    if not isinstance(evidence, dict):
        raise IntegrationUnavailable("authoritative membership evidence is unavailable")
    declared_source = evidence.get("source")
    source = (_safe_source(declared_source) if isinstance(declared_source, dict)
              and isinstance(declared_source.get("domain"), str) else None)
    change = evidence.get("source_change")
    if (member.get("membership_verified") is not True or member.get("membership_state") not in {"joined", "left"}
            or evidence.get("state") != member["membership_state"] or evidence.get("target") != target
            or member.get("merchant_id") != target["merchant_id"]
            or any(evidence.get(field) is not True for field in ("current", "permission_checked", "sync_allowed"))
            or source is None or source["domain"] not in {"synthetic", "provider"}
            or type(source["observed_at"]) not in {int, float}
            or type(observed_after) not in {int, float} or not math.isfinite(observed_after)
            or not 0 < observed_after <= source["observed_at"] <= now
            or not isinstance(change, dict) or type(change.get("revision")) is not int or change["revision"] < 0
            or not isinstance(change.get("id"), str) or not 1 <= len(change["id"]) <= 200
            or not change["id"].isprintable()):
        raise IntegrationUnavailable("current membership source, target, ordering or write permission is unverified")
    return {"target": dict(target), "state": evidence["state"], "source": source,
            "source_change": {"id": change["id"], "revision": change["revision"]},
            "current": True, "permission_checked": True, "sync_allowed": True}


def membership_receipt(raw, action, *, phase, now):
    receipt = {}
    if isinstance(raw, dict):
        for field, choices in (("state", {"unknown", "submitted", "confirmed", "blocked", "failed"}),
                               ("operation", {"sync_membership", "mark_sold"}), ("membership_state", {"joined", "left"})):
            if isinstance(raw.get(field), str) and raw[field] in choices:
                receipt[field] = raw[field]
        for field in ("action_key", "receipt_id"):
            if isinstance(raw.get(field), str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", raw[field]):
                receipt[field] = raw[field]
        for field in ("remove_group_display_only", "permission_checked", "effect_verified",
                      "definitely_not_executed", "same_key_retry_allowed"):
            if type(raw.get(field)) is bool:
                receipt[field] = raw[field]
        if type(raw.get("attempt")) is int and raw["attempt"] >= 0:
            receipt["attempt"] = raw["attempt"]
        target = raw.get("target")
        target_fields = ("scope", "account_id", "binding_id", "group_id", "sender_id", "merchant_id")
        if isinstance(target, dict) and all(isinstance(target.get(field), str) and len(target[field]) <= 200
                                            and (not target[field] or target[field].isprintable()) for field in target_fields):
            receipt["target"] = {field: target[field] for field in target_fields}
        change = raw.get("source_change")
        if (isinstance(change, dict) and isinstance(change.get("id"), str) and 1 <= len(change["id"]) <= 200
                and change["id"].isprintable() and type(change.get("revision")) is int and change["revision"] >= 0):
            receipt["source_change"] = {"id": change["id"], "revision": change["revision"]}
        declared_source = raw.get("source")
        source = (_safe_source(declared_source) if isinstance(declared_source, dict)
                  and isinstance(declared_source.get("domain"), str) else None)
        if source is not None:
            receipt["source"] = source
    payload = action["payload"]
    evidence = payload.get("membership_evidence") or {}
    source = receipt.get("source") or {}
    original_source = evidence.get("source") or {}
    associated = bool(evidence and receipt.get("action_key") == action["action_key"]
        and receipt.get("operation") == "sync_membership" and receipt.get("target") == evidence.get("target")
        and receipt.get("membership_state") == payload.get("membership_state")
        and receipt.get("remove_group_display_only") is True and receipt.get("source_change") == evidence.get("source_change")
        and receipt.get("attempt") == action["attempts"] and receipt.get("receipt_id")
        and receipt.get("permission_checked") is True
        and all(source.get(field) == original_source.get(field) for field in ("id", "domain", "dataset_id"))
        and type(source.get("observed_at")) in {int, float}
        and original_source["observed_at"] <= source["observed_at"] <= now)
    outcome = {"state": "unknown", "reason": "membership_receipt_unverified", "phase": phase,
               "association_verified": associated, "receipt": receipt}
    if associated:
        if receipt.get("state") == "confirmed" and receipt.get("effect_verified") is True:
            outcome.update(state="confirmed", reason="membership_effect_verified")
        elif (phase == "inspect" and receipt.get("state") == "blocked"
              and receipt.get("definitely_not_executed") is True):
            outcome.update(state="blocked", reason="membership_not_executed", definitely_not_executed=True,
                           same_key_retry_allowed=receipt.get("same_key_retry_allowed") is True,
                           proof_basis="same_action_inspection")
        elif receipt.get("state") in {"unknown", "submitted"}:
            outcome.update(state=receipt["state"], reason="membership_effect_unknown")
    return outcome


def sale_versions(products):
    versions = {}
    for product in products:
        version = product.get("version")
        if not (type(version) is int and version >= 0 or isinstance(version, str)
                and 1 <= len(version) <= 200 and version.isprintable()):
            raise IntegrationUnavailable("sale inventory requires an authoritative product version")
        versions[product["id"]] = version
    return versions


def sale_permission_snapshot(snapshot, products, target, *, route=None):
    permission = snapshot.get("sale_permission")
    source = snapshot["query_receipt"]["source"]
    versions = sale_versions(products)
    declared = permission.get("source") if isinstance(permission, dict) else None
    safe_source = (_safe_source(declared) if isinstance(declared, dict)
                   and isinstance(declared.get("domain"), str) else None)
    grants = permission.get("expected_versions") if isinstance(permission, dict) else None
    identifiers = permission.get("product_ids") if isinstance(permission, dict) else None
    if (not isinstance(permission, dict) or permission.get("operation") != "mark_sold"
            or permission.get("allowed") is not True or permission.get("current") is not True
            or any(permission.get(field) != value for field, value in target.items())
            or route is not None and permission.get("route") != route
            or safe_source != source or source.get("domain") not in {"synthetic", "provider"}
            or not isinstance(grants, dict) or not isinstance(identifiers, list)
            or any(not isinstance(identifier, str) for identifier in identifiers)
            or len(set(identifiers)) != len(identifiers) or set(identifiers) != set(grants)
            or not versions or any(grants.get(identifier) != version for identifier, version in versions.items())):
        raise IntegrationUnavailable("current sale write permission, source, scope or expected versions are unverified")
    if sale_versions([{"id": identifier, "version": grants[identifier]} for identifier in versions]) != versions:
        raise IntegrationUnavailable("sale write permission has no exact versioned product grant")
    return {"operation": "mark_sold", **target, "allowed": True, "current": True,
            "product_ids": sorted(versions), "expected_versions": versions, "source": source,
            **({"route": dict(route)} if route is not None else {})}


def sold_receipt(raw, action, *, phase, now):
    receipt = {}
    if isinstance(raw, dict):
        for field, choices in (("state", {"unknown", "submitted", "confirmed", "blocked", "failed", "partial", "conflict"}),
                               ("operation", {"mark_sold", "sync_membership"})):
            if isinstance(raw.get(field), str) and raw[field] in choices:
                receipt[field] = raw[field]
        for field in ("action_key", "receipt_id", "scope", "merchant_id", "group_id"):
            value = raw.get(field)
            if isinstance(value, str) and 1 <= len(value) <= 200 and value.isprintable():
                receipt[field] = value
        for field in ("all_sold", "permission_checked", "effect_verified", "definitely_not_executed", "same_key_retry_allowed"):
            if type(raw.get(field)) is bool:
                receipt[field] = raw[field]
        if type(raw.get("attempt")) is int and raw["attempt"] > 0:
            receipt["attempt"] = raw["attempt"]
        if "sale_quantity" in raw and (raw["sale_quantity"] is None or type(raw["sale_quantity"]) is int and raw["sale_quantity"] > 0):
            receipt["sale_quantity"] = raw.get("sale_quantity")
        identifiers = raw.get("product_ids")
        if (isinstance(identifiers, list) and 1 <= len(identifiers) <= 100
                and all(isinstance(identifier, str) and 1 <= len(identifier) <= 200 and identifier.isprintable()
                        for identifier in identifiers) and len(set(identifiers)) == len(identifiers)):
            receipt["product_ids"] = list(identifiers)
        versions = raw.get("expected_versions")
        if isinstance(versions, dict) and set(versions) == set(receipt.get("product_ids", [])):
            try:
                receipt["expected_versions"] = sale_versions([{"id": identifier, "version": version}
                                                              for identifier, version in versions.items()])
            except IntegrationUnavailable:
                pass
        source = raw.get("source")
        if isinstance(source, dict) and isinstance(source.get("domain"), str):
            safe = _safe_source(source)
            if safe is not None:
                receipt["source"] = safe
    payload = action["payload"]
    inventory = (payload.get("sale_evidence") or {}).get("inventory") or {}
    proof = inventory.get("query_receipt") or {}
    expected_source = proof.get("source") or {}
    source = receipt.get("source") or {}
    associated = bool(proof and receipt.get("operation") == "mark_sold"
        and "sale_quantity" in receipt
        and receipt.get("action_key") == action["action_key"] and receipt.get("scope") == payload.get("scope")
        and all(receipt.get(field) == payload.get(field) for field in
                ("merchant_id", "group_id", "sale_quantity", "all_sold", "expected_versions"))
        and set(receipt.get("product_ids", [])) == set(payload["product_ids"])
        and receipt.get("attempt") == action["attempts"] and receipt.get("receipt_id")
        and receipt.get("permission_checked") is True
        and source.get("domain") in {"synthetic", "provider"}
        and all(source.get(field) == expected_source.get(field) for field in ("id", "domain", "dataset_id"))
        and type(source.get("observed_at")) in {int, float}
        and proof.get("queried_at", float("inf")) <= source["observed_at"] <= now)
    outcome = {"state": "unknown", "reason": "sold_receipt_unverified", "phase": phase,
               "association_verified": associated, "receipt": receipt}
    if associated:
        if receipt.get("state") == "confirmed" and receipt.get("effect_verified") is True:
            outcome.update(state="confirmed", reason="sold_effect_verified")
        elif phase == "inspect" and receipt.get("state") == "blocked" and receipt.get("definitely_not_executed") is True:
            outcome.update(state="blocked", reason="sold_not_executed", definitely_not_executed=True,
                           same_key_retry_allowed=receipt.get("same_key_retry_allowed") is True,
                           proof_basis="same_action_inspection")
        elif receipt.get("state") in {"unknown", "submitted"}:
            outcome.update(state=receipt["state"], reason="sold_effect_unknown")
        elif receipt.get("state") in {"partial", "conflict"}:
            outcome["reason"] = "sold_" + receipt["state"] + "_requires_review"
    return outcome


def _query_receipt(snapshot, filters, context):
    evidence = snapshot.get("query_evidence")
    if not isinstance(evidence, dict):
        raise query_unavailable(context, "source_unverified")
    if evidence.get("query") != _query_fields(context):
        raise query_unavailable(context, "query_scope_conflict")
    source = _safe_source(evidence.get("source"))
    if source is None:
        raise query_unavailable(context, "source_unverified")
    domains = {"platform": "provider", "simulation": "synthetic"}
    declared = domains.get(snapshot.get("data_source"), snapshot.get("data_source"))
    if (declared and declared != source["domain"]
            or snapshot.get("source") and snapshot["source"] != source["id"]
            or snapshot.get("dataset_id") and snapshot["dataset_id"] != source.get("dataset_id")
            or snapshot.get("synthetic") is True and source["domain"] != "synthetic"):
        raise query_unavailable(context, "source_conflict")
    coverage = evidence.get("coverage")
    if (snapshot.get("complete") is not True or not isinstance(coverage, dict) or coverage.get("complete") is not True
            or coverage.get("basis") not in {"full_enumeration", "complete_query", "all_model_branches", "reference_collection"}
            or snapshot.get("has_more") is True or snapshot.get("next_cursor")):
        raise query_unavailable(context, "coverage_incomplete")
    for product in snapshot["products"]:
        if (not isinstance(product, dict) or not isinstance(product.get("id"), str) or not product["id"].strip()
                or product.get("status") not in {"available", "sold", "unlisted"}):
            raise query_unavailable(context, "product_facts_unverified")
        if product["status"] == "available" and (type(product.get("quantity")) is not int or product["quantity"] < 0):
            raise query_unavailable(context, "product_facts_unverified")
        if context.get("group_id") and product.get("group_id") != context["group_id"]:
            raise query_unavailable(context, "query_scope_conflict")
        if context.get("seller_id") and product.get("seller_id") != context["seller_id"]:
            raise query_unavailable(context, "query_scope_conflict")
        if (product.get("source") and product["source"] != source["id"]
                or product.get("dataset_id") and product["dataset_id"] != source.get("dataset_id")
                or product.get("data_source") and domains.get(product["data_source"], product["data_source"]) != source["domain"]):
            raise query_unavailable(context, "source_conflict")
    return {"schema_version": 1, "query": _query_fields(context), "source": source,
            "coverage": {"complete": True, "basis": coverage["basis"]}, "queried_at": context.get("queried_at")}


def match_conditions(product: dict, filters: dict) -> bool | None:
    """Return true/false when all requested facts are known, otherwise unknown."""
    normalized = validate_filters(filters)
    if not isinstance(product, dict):
        return None
    if "model_options" in normalized:
        results = [match_conditions(product, branch) for branch in filter_branches(normalized)]
        return True if True in results else None if None in results else False
    unknown = False
    for key, expected in normalized.items():
        if key == "model_options" or key == "unrestricted":
            continue
        if key == "options":
            for field, choices in expected.items():
                actual = product.get(field)
                if not isinstance(actual, str) or not actual.strip():
                    unknown = True
                elif not any(_normalize_text_filter(field, actual).casefold().replace(" ", "") ==
                             choice.casefold().replace(" ", "") for choice in choices):
                    return False
            continue
        if key == "excluded":
            unknown = True
            continue
        field = SPEC_FILTER_FIELDS.get(key, key)
        actual = product.get(field)
        if key == "original":
            if type(actual) is not bool:
                unknown = True
            elif actual != expected:
                return False
        elif key in SPEC_FILTER_FIELDS:
            if (type(actual) not in (int, float) or not math.isfinite(actual) or actual < 0 or
                    (field == "battery_health" and actual > 100) or
                    (field == "warranty_days" and type(actual) is not int)):
                unknown = True
            elif key.endswith("_min") and actual < expected or key.endswith("_max") and actual > expected:
                return False
        elif not isinstance(actual, str) or not actual.strip():
            unknown = True
        elif _normalize_text_filter(key, actual).casefold().replace(" ", "") != expected.casefold().replace(" ", ""):
            return False
    return None if unknown else True


def exact_match(product: dict, filters: dict) -> bool:
    try:
        filters = validate_filters(filters)
        quantity = product.get("quantity", 1)
        return (product.get("status") == "available" and type(quantity) is int and quantity > 0
                and match_conditions(product, filters) is True)
    except (TypeError, ValueError):
        return False


def validate_snapshot(snapshot: dict, filters: dict, *, preferred_group_id: str = "", query_context=None) -> dict:
    """Match inventory; bound query consumers additionally require source and coverage evidence."""
    validate_filters(filters)
    if not isinstance(snapshot, dict) or snapshot.get("permission_checked") is not True:
        if query_context:
            raise query_unavailable(query_context, "permission_unverified")
        raise IntegrationUnavailable("platform must verify current viewer permissions")
    if not isinstance(snapshot.get("products"), list):
        if query_context:
            raise query_unavailable(query_context, "products_missing")
        raise IntegrationUnavailable("invalid platform inventory snapshot")
    receipt = _query_receipt(snapshot, filters, query_context) if query_context else None
    if STRUCTURED_CONDITION_KEYS & filters.keys() and snapshot.get("complete") is not True:
        raise IntegrationUnavailable("inventory coverage for explicit conditions is incomplete")
    unique = {}
    reliable = snapshot.get("quantity_reliable") is True
    products = snapshot["products"]
    if preferred_group_id:
        products = sorted(products, key=lambda product: not isinstance(product, dict) or product.get("group_id") != preferred_group_id)
    for product in products:
        if (isinstance(product, dict) and product.get("status") == "available"
                and not (type(product.get("quantity")) is int and product["quantity"] == 0)
                and match_conditions(product, filters) is None):
            raise IntegrationUnavailable("inventory is missing a requested condition")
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
    proof = {"query_receipt": {**receipt, "outcome": "matched" if matched else "empty", "reason_code": ""}} if receipt else {}
    return {**snapshot, **proof, "products": matched, "quantity_reliable": reliable,
            "quantity": sum(item["quantity"] for item in matched) if reliable else None,
            "preferred_group_id": preferred_group_id, "group_match_count": len(group_matches),
            "group_match_quantity": sum(item["quantity"] for item in group_matches) if reliable else None}
