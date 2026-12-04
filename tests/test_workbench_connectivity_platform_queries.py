"""Query evidence through persistent SCRM, the standard full factory and connected UI."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
from threading import Thread
import urllib.request

import pytest
from werkzeug.serving import make_server

from middle_platform.contracts import validate_filters
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.workbench import create_app as create_workbench
from tests.test_catalog_purchase_trade import tool_call
from tests.test_trade_business import Backend, product
from tests.test_wecom_workbench_ingress import (
    ACCOUNT, BINDING, BUYER, GROUP, ORIGIN, _LocalResponse, callback, wecom_workbench,
)
from tests.test_workbench_connectivity_demand_lifecycle import normal_full


OTHER_GROUP = "R:other-authorized-group"
TEXT = "求购iPhone 14一台"
REFERENCE = "https://synthetic.invalid/collection/original"


class PlatformQueryBackend(Backend):
    def __init__(self):
        super().__init__()
        self.permissions[BUYER] = {GROUP, OTHER_GROUP}
        self.products = [product("local", group=GROUP), product("other", group=OTHER_GROUP)]
        self.fault = ""
        self.references = []

    def resolve_product_reference(self, reference, viewer_id, *, seller_id="", group_id=""):
        self.references.append((reference, viewer_id, seller_id, group_id))
        if reference != REFERENCE:
            raise ValueError("unknown original reference")
        if self.fault == "reference_timeout":
            raise TimeoutError("PRIVATE_PLATFORM_CREDENTIAL must not be displayed")
        products = [copy.deepcopy(row) for row in self.products if row["id"] == "local"]
        if len(products) != 1 or products[0]["group_id"] not in self.permissions.get(viewer_id, set()):
            raise PermissionError("original reference collection is not visible")
        version = hashlib.sha256(json.dumps(self.products, sort_keys=True).encode()).hexdigest()
        snapshot = {"reference": reference, "product_ids": ["local"], "products": products,
            "permission_checked": True, "quantity_reliable": self.quantity_reliable, "complete": True,
            "synthetic": True, "data_source": "synthetic", "source": "offline-platform-query",
            "dataset_id": "platform-query-fixture", "query_evidence": {
                "query": {"viewer_id": viewer_id, "filters": {}, "seller_id": seller_id, "group_id": group_id},
                "reference": reference, "product_ids": ["local"],
                "source": {"id": "offline-platform-query", "domain": "synthetic", "dataset_id": "platform-query-fixture",
                           "version": "sha256:" + version, "observed_at": None},
                "coverage": {"complete": True, "basis": "reference_collection"},
            }}
        if self.fault == "reference_missing_coverage":
            snapshot["query_evidence"].pop("coverage")
        elif self.fault == "reference_source_conflict":
            snapshot["source"] = "different-reference-source"
        return snapshot

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        if self.fault == "timeout":
            raise TimeoutError("PRIVATE_PLATFORM_CREDENTIAL must not be displayed")
        snapshot = super().query_goods(viewer_id, filters, seller_id=seller_id, group_id=group_id)
        version = hashlib.sha256(json.dumps(self.products, sort_keys=True).encode()).hexdigest()
        snapshot.update(complete=True, synthetic=True, data_source="synthetic", source="offline-platform-query",
                        dataset_id="platform-query-fixture", query_evidence={
            "query": {"viewer_id": viewer_id, "filters": validate_filters(filters),
                      "group_id": group_id, "seller_id": seller_id},
            "source": {"id": "offline-platform-query", "domain": "synthetic", "dataset_id": "platform-query-fixture",
                       "version": "sha256:" + version, "observed_at": None},
            "coverage": {"complete": True, "basis": "full_enumeration"},
        })
        if self.fault == "missing_products":
            snapshot.pop("products")
        elif self.fault == "missing_coverage":
            snapshot.pop("complete")
            snapshot["query_evidence"].pop("coverage")
        elif self.fault == "missing_source":
            snapshot["query_evidence"].pop("source")
        elif self.fault == "wrong_viewer":
            snapshot["query_evidence"]["query"]["viewer_id"] = "another-merchant"
        elif self.fault == "incomplete":
            snapshot["complete"] = False
        elif self.fault == "denied":
            snapshot["permission_checked"] = False
        elif self.fault == "pagination":
            snapshot["has_more"] = True
        elif self.fault == "source_conflict":
            snapshot["source"] = "different-source"
        elif self.fault == "product_scope":
            snapshot["products"][0]["seller_id"] = "different-seller"
        elif self.fault == "provider_alias":
            snapshot.update(data_source="platform", synthetic=False)
            snapshot["query_evidence"]["source"]["domain"] = "provider"
        elif self.fault == "nested_source_only":
            snapshot.pop("synthetic")
            snapshot.pop("data_source")
        elif self.fault == "branch_incomplete" and "15" in filters.get("model", ""):
            snapshot["complete"] = False
        elif self.fault == "branch_version" and "15" in filters.get("model", ""):
            snapshot["query_evidence"]["source"]["version"] = "catalog:another-version"
        return snapshot


class PlatformQueryCase:
    def __init__(self, source_fixture, directory, **settings_overrides):
        self.source, self.patch = source_fixture
        self.directory = directory
        self.case = self.source.trade
        self.backend = self.case.backend = PlatformQueryBackend()
        route = {"scope": self.case.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
        routes_path = directory / "trusted-routes.json"
        routes_path.write_text(json.dumps([{"route": route, "name": "Synthetic query group"}]), encoding="utf-8")
        self.overrides = {
            "wecom_group_mode": "production", "wecom_group_routes_file": str(routes_path),
            "reply_planning_enabled": False, "send_enabled": False, "publication_links_required": True, **settings_overrides}
        self.restart()

        def loopback(_opener, request, timeout=None):
            assert request.full_url.startswith(ORIGIN + "/"), request.full_url
            path = request.full_url[len(ORIGIN):]
            response = self.case.client.open(path, method=request.get_method(), data=request.data,
                                             headers=dict(request.header_items()))
            if path == "/api/events" and response.status_code == 202:
                self.source.receipts.append(response.json)
            return _LocalResponse(response)

        self.patch.setattr(urllib.request.OpenerDirector, "open", loopback)
        self.source.scrm.CONFIG.update(MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous", MIDDLE_PLATFORM_WECOM_SENDER="",
                                       MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="")
        self.patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
        self.frontend_app = create_workbench(directory / "connected", mode="connected", remote_url=ORIGIN,
            remote_username=self.case.settings.operator_id, remote_password_file=self.case.settings.operator_key_file,
            users={"admin": {"password": "synthetic-query-password", "role": "admin"}})
        self.frontend = self.frontend_app.test_client()
        login = self.frontend.post("/api/session", json={"username": "admin", "password": "synthetic-query-password"})
        assert login.status_code == 200
        self.csrf = {"X-CSRF-Token": login.json["csrf"]}
        path = "/api/workbench/wecom-group-whitelist"
        current = self.frontend.get(path).json
        saved = self.frontend.put(path, headers=self.csrf, json={"expected_version": current["version"],
            "route_revision": current["route_revision"], "selections": [{"route": route, "category": "production"}]})
        assert saved.status_code == 200, saved.text
        self.serial = 0

    def restart(self):
        self.model = normal_full(self.case, self.directory, self.patch, settings_overrides=self.overrides)

    def message(self, text, responses, *, sender=BUYER):
        self.serial += 1
        self.model.responses = iter(responses)
        self.case.clock.advance(1)
        original = callback("query-callback-" + str(self.serial), int(self.case.clock()), text=text, sender=sender)
        assert self.source.submit(original) == (200, b"ok")
        self.original = original
        pending = [row for row in self.source.rows("middle_platform_source_outbox")
                   if row["message_id"] == original["data"]["server_id"]]
        assert len(pending) == 1 and pending[0]["status"] == "pending"
        assert self.source.deliver_once() is True
        self.case.clock.advance(31)
        self.case.worker()
        state = self.frontend.get("/api/workbench/state")
        assert state.status_code == 200, state.text
        return state.json

    def purchase(self, *, query_tool=False, tool_arguments=None):
        responses = [tool_call("lookup_phone_models", {"query": "iPhone 14"})]
        if tool_arguments:
            responses.append(tool_call("query_goods", tool_arguments))
        if query_tool:
            responses.append(tool_call("query_goods", {"filters": {"brand": "苹果", "model": "iPhone 14"}}))
        responses.append(
            tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-14",
                "model_name": "iPhone 14", "filters": {"brand": "苹果", "model": "iPhone 14"}, "quantity": 1}]}))
        state = self.message(TEXT, responses)
        demand = state["demands"][-1]
        detail = self.frontend.get("/api/matters/demand/" + demand["id"])
        assert detail.status_code == 200, detail.text
        return detail.json

    def publish(self):
        self.backend.products[0]["seller_id"] = BUYER
        event_id = wecom_event_id(BINDING, ACCOUNT, GROUP, "query-callback-" + str(self.serial + 1))
        text = "出iPhone 14 报价2000 数量1台 " + REFERENCE
        state = self.message(text, [tool_call("lookup_phone_models", {"query": "iPhone 14"}),
            tool_call("resolve_product_reference", {"reference": REFERENCE}),
            tool_call("finish", {"intents": [{"intent": "sell", "brand_source": "explicit", "catalog_model_id": "apple-14",
                "model_name": "iPhone 14", "filters": {"brand": "苹果", "model": "iPhone 14"},
                "source_message_ids": [event_id], "source_links": [REFERENCE], "product_ids": ["local"],
                "item_text": "出iPhone 14 报价2000 数量1台", "quoted_price": 2000, "price_evidence": "报价2000",
                "quantity": 1, "quantity_evidence": "数量1台"}]})])
        batch_id = self.source.receipts[-1]["batch_id"]
        publication, = [row for row in state["publications"]
                        if row["batch_id"] == batch_id or batch_id in row.get("source_batch_ids", [])]
        response = self.frontend.get("/api/matters/publication/" + publication["id"])
        assert response.status_code == 200, response.text
        return response.json

    def correct(self, identifier, filters):
        detail = self.frontend.get("/api/matters/demand/" + identifier).json
        response = self.frontend.post("/api/matters/demand/" + identifier + "/decisions", headers=self.csrf,
            json={"decision": "correct", "expected_version": detail["_version"], "filters": filters,
                  "reason": "按合成原文核对当前查询条件"})
        assert response.status_code == 200, response.text
        self.case.worker()
        return self.frontend.get("/api/matters/demand/" + identifier).json

    def legacy_publication(self):
        self.backend.products = [{**row, "seller_id": BUYER} for row in self.backend.products]
        event_id = wecom_event_id(BINDING, ACCOUNT, GROUP, "query-callback-" + str(self.serial + 1))
        state = self.message("出iPhone 14 报价2000 数量1台 " + REFERENCE, [
            tool_call("lookup_phone_models", {"query": "iPhone 14"}),
            tool_call("finish", {"intents": [{"intent": "sell", "brand_source": "explicit", "catalog_model_id": "apple-14",
                "model_name": "iPhone 14", "filters": {"brand": "苹果", "model": "iPhone 14"},
                "source_message_ids": [event_id], "source_links": [REFERENCE],
                "item_text": "出iPhone 14 报价2000 数量1台", "quoted_price": 2000, "price_evidence": "报价2000",
                "quantity": 1, "quantity_evidence": "数量1台"}]})])
        publication, = state["publications"]
        return self.frontend.get("/api/matters/publication/" + publication["id"]).json

    def associate(self, identifier, **fields):
        detail = self.frontend.get("/api/matters/publication/" + identifier).json
        response = self.frontend.post("/api/matters/publication/" + identifier + "/decisions", headers=self.csrf,
            json={"decision": "correct", "expected_version": detail["_version"], "product_ids": ["local"],
                  "reason": "按合成原文核对当前商品范围与报价", **fields})
        assert response.status_code == 200, response.text
        return self.frontend.get("/api/matters/publication/" + identifier).json


@pytest.fixture
def platform(wecom_workbench, tmp_path):
    return PlatformQueryCase(wecom_workbench, tmp_path)


def test_missing_products_cannot_become_a_verified_empty_result(platform):
    platform.backend.fault = "missing_products"
    detail = platform.purchase()
    assert detail["match_check"]["status"] == "unavailable"
    receipt = detail["match_check"]["query_receipt"]
    assert receipt["outcome"] == "unknown"
    assert receipt["reason_code"] == "products_missing"
    assert receipt["query"]["viewer_id"] == BUYER
    assert receipt["query"]["group_id"] == ""
    assert "products" not in detail["match_check"]
    assert platform.source.rows("middle_platform_outbound") == []


def test_actual_recognizer_and_business_share_bound_all_authorized_evidence(platform):
    detail = platform.purchase(query_tool=True)
    check = detail["match_check"]
    tool_result = json.loads(platform.model.requests[-1]["messages"][-1]["content"])["result"]
    for snapshot in (check, tool_result):
        receipt = snapshot["query_receipt"]
        assert receipt["outcome"] == "matched"
        assert receipt["query"] == {"viewer_id": BUYER, "filters": detail["filters"], "group_id": "", "seller_id": ""}
        assert receipt["source"]["domain"] == "synthetic"
        assert receipt["source"]["version"].startswith("sha256:")
        assert receipt["source"]["observed_at"] is None
        assert receipt["coverage"] == {"complete": True, "basis": "full_enumeration"}
        assert snapshot["preferred_group_id"] == GROUP
        assert {product["id"] for product in snapshot["products"]} == {"local", "other"}
    assert [row[3] for row in platform.backend.queries] == ["", ""]
    assert check["group_count"] == 1 and check["count"] == 2
    evidence = [row["data"] for row in platform.case.store.evidence() if row["name"] == "matching_checked"]
    assert evidence[-1]["query_receipt"] == check["query_receipt"]
    assert platform.source.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("fault,reason", [
    ("missing_coverage", "coverage_incomplete"), ("missing_source", "source_unverified"),
    ("wrong_viewer", "query_scope_conflict"), ("incomplete", "coverage_incomplete"),
    ("denied", "permission_unverified"), ("timeout", "query_unavailable"),
    ("pagination", "coverage_incomplete"), ("source_conflict", "source_conflict"),
])
def test_unverified_inventory_remains_unknown_with_safe_durable_reason(platform, fault, reason):
    platform.backend.fault = fault
    detail = platform.purchase()
    check = detail["match_check"]
    assert check["status"] == "unavailable" and "products" not in check
    assert check["query_receipt"]["outcome"] == "unknown"
    assert check["query_receipt"]["reason_code"] == reason
    assert check["query_receipt"]["query"]["filters"] == detail["filters"]
    assert "source" not in check["query_receipt"] and "coverage" not in check["query_receipt"]
    state = platform.frontend.get("/api/workbench/state").json
    failures = [row for row in state["evidence"] if row["name"] == "matching_unavailable"]
    assert failures[-1]["data"]["query_receipt"] == check["query_receipt"]
    assert "PRIVATE_PLATFORM_CREDENTIAL" not in json.dumps([detail, state])
    assert not any(row["kind"] == "message" for row in state["actions"])


def test_complete_empty_and_quantity_uncertainty_remain_distinct(platform):
    platform.backend.quantity_reliable = False
    detail = platform.purchase()
    assert detail["match_check"]["query_receipt"]["outcome"] == "matched"
    assert detail["match_check"]["count"] == 2 and detail["match_check"]["quantity"] is None
    platform.backend.products = []
    detail = platform.purchase()
    check = detail["match_check"]
    assert check["status"] == "checked" and check["count"] == 0
    assert check["query_receipt"]["outcome"] == "empty"
    assert check["query_receipt"]["coverage"]["complete"] is True


def test_mapped_platform_source_alias_and_model_scope_rejection(platform):
    platform.backend.fault = "provider_alias"
    detail = platform.purchase(query_tool=True, tool_arguments={
        "filters": {"model": "iPhone 14"}, "viewer_id": "admin", "group_id": OTHER_GROUP, "seller_id": "victim"})
    rejected = json.loads(platform.model.requests[-2]["messages"][-1]["content"])
    assert "error" in rejected and "result" not in rejected
    assert all(row[0] == BUYER and row[2:] == ("", "") for row in platform.backend.queries)
    assert detail["match_check"]["query_receipt"]["source"]["domain"] == "provider"
    assert detail["match_check"]["data_source"] == "platform"


@pytest.mark.parametrize("empty", [False, True])
def test_normalized_synthetic_source_cannot_default_to_platform_when_flat_flags_are_missing(platform, empty):
    platform.backend.fault = "nested_source_only"
    if empty:
        platform.backend.products = []
    detail = platform.purchase()
    assert detail["match_check"]["query_receipt"]["outcome"] == ("empty" if empty else "matched")
    assert detail["match_check"]["data_source"] == detail["data_source"] == "simulation"
    assert detail["match_check"]["dataset_id"] == "platform-query-fixture"


def test_approved_adapter_mapping_is_recorded_without_formal_identity_claim(platform):
    detail = platform.purchase()
    mapping = detail["source_batches"][0]["identity_mapping"]
    assert mapping == {"basis": "adapter_approved_mapping", "sender_id": BUYER, "merchant_id": BUYER,
                       "group_id": GROUP, "scope": platform.case.settings.scope}
    assert "verified_identity" not in json.dumps(detail)


@pytest.mark.parametrize("conflict", [
    {"sender_id": "another-sender"}, {"group_id": OTHER_GROUP}, {"scope": "another-scope"},
    {"synthetic": True, "data_source": "sample"},
])
def test_conflicting_identity_context_cannot_start_a_query(platform, conflict):
    platform.patch.setattr(platform.backend, "resolve_member", lambda sender, group: {
        "approved": True, "merchant_id": BUYER, **conflict})
    state = platform.message(TEXT, [])
    assert state["demands"] == [] and platform.backend.queries == [] and platform.model.requests == []
    assert state["issues"] and platform.source.rows("middle_platform_outbound") == []


def test_original_collection_receipt_uses_seller_group_without_inventory_search(platform):
    detail = platform.publish()
    assert detail["state"] == "linked" and detail["product_ids"] == ["local"]
    receipt, = detail["reference_receipts"]
    assert receipt["reference"] == REFERENCE and receipt["product_ids"] == ["local"]
    assert receipt["viewer_id"] == receipt["seller_id"] == BUYER and receipt["group_id"] == GROUP
    assert receipt["source"]["domain"] == "synthetic" and receipt["source"]["version"].startswith("sha256:")
    assert receipt["coverage"] == {"complete": True, "basis": "reference_collection"}
    tool_result = json.loads(platform.model.requests[-1]["messages"][-1]["content"])["result"]
    assert tool_result["reference_receipt"]["reference"] == REFERENCE
    assert platform.backend.queries == [] and len(platform.backend.references) == 2
    assert all(row == (REFERENCE, BUYER, BUYER, GROUP) for row in platform.backend.references)
    assert platform.source.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("fault", ["reference_missing_coverage", "reference_source_conflict", "reference_timeout"])
def test_unverified_original_collection_never_uses_similar_inventory_as_fallback(platform, fault):
    platform.backend.fault = fault
    detail = platform.publish()
    assert detail["state"] == "reference_unavailable" and detail["product_ids"] == []
    assert not detail.get("reference_receipts") and platform.backend.queries == []
    assert "PRIVATE_PLATFORM_CREDENTIAL" not in json.dumps(platform.frontend.get("/api/workbench/state").json)


@pytest.mark.parametrize("conflict", [False, True])
def test_existing_seller_query_keeps_its_explicit_restrictions(wecom_workbench, tmp_path, conflict):
    case = PlatformQueryCase(wecom_workbench, tmp_path, publication_links_required=False)
    case.backend.fault = "product_scope" if conflict else ""
    detail = case.publish()
    receipt = detail["query_receipt"]
    assert receipt["query"]["viewer_id"] == receipt["query"]["seller_id"] == BUYER
    assert receipt["query"]["group_id"] == GROUP
    assert receipt["outcome"] == ("unknown" if conflict else "matched")
    assert receipt["reason_code"] == ("query_scope_conflict" if conflict else "")
    assert detail["product_ids"] == ([] if conflict else ["local"])
    assert case.backend.queries[-1][2:] == (BUYER, GROUP)


def test_condition_receipts_remain_immutable_after_requery_restart_and_duplicate(platform):
    first = platform.purchase()
    original = copy.deepcopy(first["match_check"]["query_receipt"])
    second = platform.correct(first["id"], {**first["filters"], "price_max": 1000})
    assert second["match_check"]["query_receipt"]["outcome"] == "empty"
    assert second["match_check"]["query_receipt"]["query"]["filters"]["price_max"] == 1000
    platform.backend.fault = "timeout"
    third = platform.correct(first["id"], {**first["filters"], "price_max": 3000})
    current = copy.deepcopy(third["match_check"])
    assert current["status"] == "unavailable" and current["condition_version"] == 3
    history = platform.frontend.get("/api/workbench/state").json["evidence"]
    assert any(row["data"].get("condition_version") == 1 and row["data"].get("query_receipt") == original for row in history)
    assert any(row["data"].get("condition_version") == 2 and row["data"].get("query_receipt", {}).get("outcome") == "empty" for row in history)
    platform.restart()
    assert platform.frontend.get("/api/matters/demand/" + first["id"]).json["match_check"] == current
    before = copy.deepcopy((platform.backend.queries, platform.case.store.actions(), platform.case.store.evidence()))
    assert platform.source.submit(platform.original) == (200, b"ok")
    assert platform.source.deliver_once() is False
    platform.case.worker()
    assert (platform.backend.queries, platform.case.store.actions(), platform.case.store.evidence()) == before


def test_same_clock_empty_corrections_keep_every_condition_receipt_after_restart(platform):
    first = platform.purchase()
    expected = {}
    for maximum in (1000, 900, 800):
        detail = platform.correct(first["id"], {**first["filters"], "price_max": maximum})
        receipt = detail["match_check"]["query_receipt"]
        assert receipt["outcome"] == "empty"
        expected[detail["condition_version"]] = receipt
    platform.restart()
    history = platform.frontend.get("/api/workbench/state").json["evidence"]
    for version, receipt in expected.items():
        assert any(row["name"] == "matching_checked" and row["data"].get("condition_version") == version
                   and row["data"].get("query_receipt") == receipt for row in history)


@pytest.mark.parametrize("outcome,state", [
    ("empty", "waiting_listing"), ("ambiguous", "needs_clarification"),
    ("price_conflict", "price_conflict"), ("unknown", "waiting_listing"),
])
def test_seller_query_receipt_survives_every_early_linking_return(wecom_workbench, tmp_path, outcome, state):
    case = PlatformQueryCase(wecom_workbench, tmp_path, publication_links_required=False)
    if outcome == "empty":
        case.backend.products = []
    elif outcome == "ambiguous":
        case.backend.products[1]["group_id"] = GROUP
    elif outcome == "price_conflict":
        case.backend.products[0]["price"] = 2100
    else:
        case.backend.fault = "timeout"
    detail = case.legacy_publication()
    assert detail["state"] == state
    receipt = detail["query_receipt"]
    assert receipt["outcome"] == ("unknown" if outcome == "unknown" else "empty" if outcome == "empty" else "matched")
    history = case.frontend.get("/api/workbench/state").json["evidence"]
    assert any(row["subject"] == detail["id"] and row["data"].get("query_receipt") == receipt for row in history)
    assert case.source.rows("middle_platform_outbound") == []


def test_same_clock_seller_association_keeps_each_actual_query_before_relink(wecom_workbench, tmp_path):
    case = PlatformQueryCase(wecom_workbench, tmp_path, publication_links_required=False)
    detail = case.legacy_publication()
    assert detail["state"] == "linked"
    expected = {1: detail["query_receipt"]}
    for price in (2100, 2200):
        case.backend.products[0]["price"] = price
        detail = case.associate(detail["id"])
        receipt = detail["query_receipt"]
        expected[detail["association_version"]] = receipt
        immediate = case.frontend.get("/api/workbench/state").json["evidence"]
        assert any(row["subject"] == detail["id"] and row["data"].get("query_receipt") == receipt for row in immediate)
        case.case.worker()
    case.restart()
    history = case.frontend.get("/api/workbench/state").json["evidence"]
    for version, receipt in expected.items():
        assert any(row["subject"] == detail["id"] and row["data"].get("association_version") == version
                   and row["data"].get("query_receipt") == receipt for row in history)


def test_same_clock_reference_corrections_preserve_each_original_collection_version(platform):
    detail = platform.publish()
    expected = {1: detail["reference_receipts"]}
    for price in (2100, 2200):
        platform.backend.products[0]["price"] = price
        detail = platform.associate(detail["id"], quoted_price=price,
                                    source_links=[REFERENCE], source_message_ids=detail["source_message_ids"])
        receipts = detail["reference_receipts"]
        assert receipts[0]["source"]["version"] != expected[1][0]["source"]["version"]
        expected[detail["association_version"]] = receipts
        history = platform.frontend.get("/api/workbench/state").json["evidence"]
        assert any(row["subject"] == detail["id"] and row["data"].get("reference_receipts") == receipts for row in history)
        platform.case.worker()
    platform.restart()
    history = platform.frontend.get("/api/workbench/state").json["evidence"]
    for version, receipts in expected.items():
        assert any(row["subject"] == detail["id"] and row["data"].get("association_version") == version
                   and row["data"].get("reference_receipts") == receipts for row in history)


def test_browser_publication_sequence_selects_each_accepted_batch_after_restart(wecom_workbench, tmp_path):
    case = PlatformQueryCase(wecom_workbench, tmp_path, publication_links_required=False)
    first = case.publish()
    first_batch = case.source.receipts[-1]["batch_id"]
    assert first["batch_id"] == first_batch and first["state"] == "linked"
    case.overrides["publication_links_required"] = True
    case.restart()
    second = case.publish()
    second_batch = case.source.receipts[-1]["batch_id"]
    assert second["batch_id"] == second_batch and second["state"] == "linked"
    assert first["id"] != second["id"] and first_batch != second_batch
    assert case.frontend.get("/api/matters/publication/" + first["id"]).json["query_receipt"] == first["query_receipt"]
    assert second["reference_receipts"][0]["reference"] == REFERENCE
    assert len(case.frontend.get("/api/workbench/state").json["publications"]) == 2
    assert case.source.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("fault,outcome,reason", [
    ("", "matched", ""), ("branch_incomplete", "unknown", "branch_unknown"), ("branch_version", "unknown", "source_conflict"),
])
def test_all_model_branches_require_same_complete_source_and_preserve_original_query(platform, fault, outcome, reason):
    first = platform.purchase()
    platform.backend.fault = fault
    filters = {"model_options": [{"brand": "苹果", "model": "iPhone 14"}, {"brand": "苹果", "model": "iPhone 15 Pro"}]}
    detail = platform.correct(first["id"], filters)
    receipt = detail["match_check"]["query_receipt"]
    assert receipt["outcome"] == outcome and receipt["reason_code"] == reason
    assert receipt["query"]["filters"] == detail["filters"]
    assert receipt["query"]["group_id"] == ""
    if not fault:
        branches = detail["match_check"]["model_queries"]
        assert len(branches) == 2 and detail["match_check"]["count"] == 2
        assert [row["query_receipt"]["outcome"] for row in branches] == ["matched", "empty"]
        assert all(row["query_receipt"]["query"]["filters"] == row["filters"] for row in branches)
        assert receipt["coverage"]["basis"] == "all_model_branches"
    else:
        assert "products" not in detail["match_check"] and "count" not in detail["match_check"]


def exercise_query_browser(platform, directory):
    platform.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
    server = make_server("127.0.0.1", 0, platform.frontend_app, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    selector = os.environ.get("ORCA_BROWSER_WORKTREE", "path:C:\\Users\\admin\\orca\\workspaces\\自动化群运营系统\\workbench-connectivity-sol")
    artifacts = Path(os.environ.get("ORCA_PLATFORM_EVIDENCE_DIR", directory / "browser-evidence"))
    artifacts.mkdir(parents=True, exist_ok=True)
    page = None
    journal = []

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=45,
                                env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = json.loads(result.stdout)
        journal.append({"command": arguments[0], "result": reply.get("result"), "error": reply.get("error")})
        assert result.returncode == 0 and reply["ok"], (arguments[0], result.stdout, result.stderr)
        return reply["result"]

    def wait(element):
        browser("wait", "--selector", element)

    def click(element):
        browser("click", "--element", element)

    def evaluate(expression):
        return browser("eval", "--expression", expression)

    def open_matter(kind, identifier):
        evaluate("location.hash = " + json.dumps("#business/" + kind))
        evaluate("location.reload()")
        element = f'[data-action="matter"][data-kind="{kind}"][data-id="{identifier}"]'
        wait(element)
        click(element)
        wait('#drawer-root [data-action="trace"]')

    def body_includes(values):
        evaluate("(() => { const body = document.querySelector('#drawer-root').innerText; for (const value of " +
                 json.dumps(values, ensure_ascii=False) + ") if (!body.includes(value)) throw new Error('missing query evidence: ' + value); })()")

    try:
        demand = platform.purchase()
        products = copy.deepcopy(platform.backend.products)
        page = browser("tab", "create", "--worktree", selector, "--url", origin + "/#business")["browserPageId"]
        browser("snapshot", "--interactive")
        wait('#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin="synthetic-query-password")
        click('#login-form button[type="submit"]')
        wait('[data-page="business"] [data-action="matter"]')
        open_matter("demand", demand["id"])
        wait('[data-query-outcome="matched"]')
        body_includes([TEXT, "本方归一化查询回执", "全部授权货源", "all_authorized", "优先展示群", "合成数据",
                       "offline-platform-query", "完整枚举", "源观测时间未提供", "我方查询时间"])
        browser("screenshot")
        click('#drawer-root [data-action="trace"]')
        click('#drawer-root details.technical-details:last-of-type > summary')
        body_includes(["历史查询依据", "query_receipt", "all_authorized"])
        platform.backend.products = []
        empty = platform.purchase()
        open_matter("demand", demand["id"])
        wait('[data-query-outcome="empty"]')
        body_includes(["完整查询无匹配", "完整枚举"])
        platform.backend.products = products
        for index, fault in enumerate(("missing_coverage", "denied", "timeout", "source_conflict")):
            platform.backend.fault = fault
            current = platform.correct(demand["id"], {**demand["filters"], "price_max": 2100 + index * 100})
            open_matter("demand", demand["id"])
            wait('[data-query-outcome="unknown"]')
            body_includes(["查询未知", current["match_check"]["query_receipt"]["reason_code"]])
            evaluate("(() => { const body = document.querySelector('#drawer-root').innerText; if (body.includes('PRIVATE_PLATFORM_CREDENTIAL') || body.includes('暂未找到符合当前条件')) throw new Error('unsafe unknown rendering'); })()")
        browser("screenshot")
        platform.backend.fault = ""
        seller = platform.publish()
        open_matter("publication", seller["id"])
        wait('[data-query-outcome="matched"]')
        body_includes(["限定群", BUYER, GROUP, "完整枚举"])
        assert seller["query_receipt"]["query"]["seller_id"] == BUYER
        platform.overrides["publication_links_required"] = True
        platform.restart()
        original = platform.publish()
        open_matter("publication", original["id"])
        body_includes(["原链接核验依据", REFERENCE, "local", BUYER, GROUP, "完整引用集合", "我方解析时间"])
        click('#drawer-root [data-action="trace"]')
        click('#drawer-root details.technical-details:last-of-type > summary')
        body_includes(["原链接核验依据", "reference_receipts"])
        browser("screenshot")
        before = copy.deepcopy((platform.case.store.list("publication"), platform.case.store.evidence(), platform.backend.queries))
        assert platform.source.submit(platform.original) == (200, b"ok")
        assert platform.source.deliver_once() is False
        platform.case.worker()
        assert (platform.case.store.list("publication"), platform.case.store.evidence(), platform.backend.queries) == before
        assert platform.source.rows("middle_platform_outbound") == []
        return {"browser_page_id": page, "origin": origin, "matched_id": demand["id"], "empty_outcome": empty["match_check"]["query_receipt"]["outcome"],
                "seller_id": seller["id"], "reference_id": original["id"], "source_scope": platform.case.settings.scope}
    finally:
        try:
            if page:
                browser("tab", "close", "--page", page)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            (artifacts / "platform-browser-log.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_PLATFORM_BROWSER") != "1", reason="actual Orca browser is an explicit isolated acceptance")
def test_actual_connected_browser_shows_queries_seller_scope_and_original_references(wecom_workbench, tmp_path):
    platform = PlatformQueryCase(wecom_workbench, tmp_path, publication_links_required=False)
    receipt = exercise_query_browser(platform, tmp_path)
    artifacts = Path(os.environ.get("ORCA_PLATFORM_EVIDENCE_DIR", tmp_path / "browser-evidence"))
    (artifacts / "platform-browser-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
