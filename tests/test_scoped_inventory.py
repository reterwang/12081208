"""Keep sample inventory bound to its authorized WeCom group and data source."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from middle_platform.business import stable_id
from middle_platform.contracts import IntegrationUnavailable, validate_snapshot
from middle_platform.scoped_inventory import ScopedInventoryBackend


MANIFEST = Path(__file__).resolve().parents[1] / ".scratch/trade-group-automation/fixtures/on-shelf-inventory.json"
SCOPE = "q13-isolated-inventory-tests"
GROUP = "R:authorized-group"
SENDER = "stable-wecom-sender"
MATE_FILTERS = {"model": "华为 Mate X6 典藏版", "brand": "华为", "memory": "16G", "capacity": "512G"}


@pytest.fixture
def backend():
    return ScopedInventoryBackend.from_file(MANIFEST, scope=SCOPE, group_id=GROUP)


def save_manifest(directory, change):
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    change(manifest)
    path = directory / "inventory.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return path


def buyer_for(backend):
    return backend.resolve_member(SENDER, GROUP)["merchant_id"]


def test_inventory_matches_exact_specs_and_only_positive_available_stock(backend):
    viewer_id = buyer_for(backend)
    snapshot = validate_snapshot(backend.query_goods(viewer_id, MATE_FILTERS), MATE_FILTERS, preferred_group_id=GROUP)
    assert snapshot["permission_checked"] is True
    assert snapshot["quantity_reliable"] is True
    assert snapshot["data_source"] == "sample" and snapshot["dataset_id"] == "q13-on-shelf-v1"
    assert snapshot["quantity"] == snapshot["group_match_quantity"] == 2
    product, = snapshot["products"]
    assert product["memory"] == "16G" and product["capacity"] == "512G"
    assert product["group_id"] == GROUP and product["seller_id"].startswith("sample-seller-")
    assert product["data_source"] == "sample" and product["dataset_id"] == snapshot["dataset_id"]
    assert backend.query_goods(viewer_id, {**MATE_FILTERS, "capacity": "256G"})["products"] == []
    assert backend.query_goods(viewer_id, {**MATE_FILTERS, "brand": "苹果"})["products"] == []
    assert backend.query_goods(viewer_id, {**MATE_FILTERS, "price_max": 7000})["products"] == []


def test_apple_inventory_uses_canonical_matching_and_unchanged_loaded_rows(backend):
    viewer_id = buyer_for(backend)
    criteria = {"model": "15pro", "capacity": "256G", "condition": "靓机", "price_max": 3000}
    local = backend.query_goods(viewer_id, criteria, group_id=GROUP)
    product, = local["products"]
    assert product["brand"] == "苹果" and product["quantity"] == 4
    product["quantity"] = 0
    current, = backend.query_goods(viewer_id, criteria, seller_id=product["seller_id"])["products"]
    assert current["quantity"] == 4


@pytest.mark.parametrize("group_id,select_seller", [("", False), (GROUP, False), ("", True), (GROUP, True)])
def test_query_receipt_binds_normalized_conditions_scope_and_immutable_sample_source(backend, group_id, select_seller):
    viewer_id = buyer_for(backend)
    filters = {"model": "15pro", "capacity": "256gb", "condition": "靓机", "price_max": 3000}
    product, = backend.query_goods(viewer_id, filters)["products"]
    seller_id = product["seller_id"] if select_seller else ""
    snapshot = backend.query_goods(viewer_id, filters, group_id=group_id, seller_id=seller_id)
    assert len(snapshot["products"]) == 1 and snapshot["complete"] is True
    assert snapshot["query_evidence"] == {
        "query": {"viewer_id": viewer_id,
                  "filters": {"model": "15 Pro", "capacity": "256G", "condition": "靓机", "price_max": 3000},
                  "group_id": group_id, "seller_id": seller_id},
        "source": {"id": "scoped-inventory", "domain": "sample", "dataset_id": "q13-on-shelf-v1",
                   "version": "sha256:58eba10768dc4af5b39af9f71650c0936a1458e90aac49c70e619b6f0b6c5854",
                   "observed_at": None},
        "coverage": {"complete": True, "basis": "full_enumeration"},
    }


@pytest.mark.parametrize("group_id", ["", GROUP])
def test_local_sample_query_receipt_preserves_file_fingerprint_and_actual_source(group_id):
    module_path = Path(__file__).resolve().parents[1] / ".scratch/workbench-main-switch/sample_inventory.py"
    module_spec = importlib.util.spec_from_file_location("local_sample_query_receipt", module_path)
    local_sample = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(local_sample)
    route = {"scope": SCOPE, "group_id": GROUP, "account_id": "synthetic-account", "binding_id": "synthetic-binding"}
    roles = {"schema_version": 1, "data_source": "sample", "dataset_id": "synthetic-roles-v1", "route": route,
             "members": {route["account_id"]: "employee", SENDER: "merchant"}}
    fingerprint = hashlib.sha256(MANIFEST.read_bytes()).hexdigest()

    def current_members(request_route):
        return {"route": dict(request_route), "members": [{"member_id": SENDER, "membership_id": "synthetic-join",
                                                         "verified": True, "current": True}]}

    backend = local_sample.LocalSampleInventoryBackend(MANIFEST, fingerprint, route, roles, current_members)
    viewer_id = buyer_for(backend)
    filters = {"model": "15pro", "capacity": "256gb", "condition": "靓机", "price_max": 3000}
    snapshot = backend.query_goods(viewer_id, filters, group_id=group_id)
    assert len(snapshot["products"]) == 1 and snapshot["complete"] is True
    assert snapshot["source"] == "sample-miniapp-json" and snapshot["data_source"] == "sample"
    assert snapshot["query_evidence"] == {
        "query": {"viewer_id": viewer_id,
                  "filters": {"model": "15 Pro", "capacity": "256G", "condition": "靓机", "price_max": 3000},
                  "group_id": group_id, "seller_id": ""},
        "source": {"id": "sample-miniapp-json", "domain": "sample", "dataset_id": "q13-on-shelf-v1",
                   "version": "sha256:" + fingerprint, "observed_at": None},
        "coverage": {"complete": True, "basis": "full_enumeration"},
    }
    reopened = local_sample.LocalSampleInventoryBackend(MANIFEST, fingerprint, route, roles, current_members)
    assert buyer_for(reopened) == viewer_id
    assert reopened.query_goods(viewer_id, filters, group_id=group_id) == snapshot


def test_forged_ids_and_wrong_group_or_seller_have_no_access(backend):
    rejected = backend.resolve_member(SENDER, "different-group")
    assert rejected["approved"] is False and rejected["merchant_id"] == ""
    assert backend.resolve_member(" ", GROUP)["approved"] is False
    assert backend.resolve_member(SENDER, "")["approved"] is False
    with pytest.raises(PermissionError):
        backend.query_goods("sample-buyer-" + "f" * 40, {})
    viewer_id = buyer_for(backend)
    with pytest.raises(PermissionError):
        backend.query_goods(viewer_id, {}, group_id="different-group")
    with pytest.raises(PermissionError):
        backend.query_goods(viewer_id, {}, seller_id="shop-a")
    with pytest.raises(ValueError, match="unsupported explicit"):
        backend.query_goods(viewer_id, {"unknown_requirement": "must keep"})


def test_ids_are_stable_and_cannot_be_borrowed_across_scopes(backend):
    original = buyer_for(backend)
    assert SENDER not in original and GROUP not in original
    assert backend.resolve_member("another-wecom-sender", GROUP)["merchant_id"] != original
    reopened = ScopedInventoryBackend.from_file(MANIFEST, scope=SCOPE, group_id=GROUP)
    with pytest.raises(PermissionError):
        reopened.query_goods(original, {})
    assert buyer_for(reopened) == original
    assert reopened.query_goods(original, {}) == backend.query_goods(original, {})
    foreign = ScopedInventoryBackend.from_file(MANIFEST, scope="q13-another-scope", group_id=GROUP)
    foreign_buyer = buyer_for(foreign)
    assert foreign_buyer != original
    with pytest.raises(PermissionError):
        foreign.query_goods(original, {})
    original_stocks = {row["stock_id"] for row in backend.query_goods(original, {})["products"]}
    assert original_stocks.isdisjoint(row["stock_id"] for row in foreign.query_goods(foreign_buyer, {})["products"])
    other_group = ScopedInventoryBackend.from_file(MANIFEST, scope=SCOPE, group_id="another-desired-group")
    assert other_group.resolve_member(SENDER, "another-desired-group")["merchant_id"] != original


def test_canonical_snapshot_dedups_stock_mirrors_without_extra_units(tmp_path):
    def mirror(manifest):
        manifest["products"].append({**manifest["products"][0], "id": "mirror-record"})

    file = save_manifest(tmp_path, mirror)
    backend = ScopedInventoryBackend.from_file(file, scope=SCOPE, group_id=GROUP)
    snapshot = backend.query_goods(buyer_for(backend), MATE_FILTERS)
    assert len(snapshot["products"]) == 2
    checked = validate_snapshot(snapshot, MATE_FILTERS, preferred_group_id=GROUP)
    assert len(checked["products"]) == 1 and checked["quantity"] == 2


@pytest.mark.parametrize("change", [
    lambda manifest: manifest.update(schema_version=True),
    lambda manifest: manifest.update(dataset_id="../../wrong"),
    lambda manifest: manifest["products"][0].update(group_id="not-from-runtime"),
    lambda manifest: manifest["products"][0].update(price=float("nan")),
    lambda manifest: manifest["products"][0].update(quantity=True),
    lambda manifest: manifest["products"][0].update(version=0),
    lambda manifest: manifest["products"].append(manifest["products"][0]),
])
def test_unsafe_manifest_fields_and_duplicate_listing_ids_are_rejected(tmp_path, change):
    file = save_manifest(tmp_path, change)
    with pytest.raises(ValueError):
        ScopedInventoryBackend.from_file(file, scope=SCOPE, group_id=GROUP)


def test_result_link_buyer_auth_and_external_actions_remain_unavailable(backend):
    viewer_id = buyer_for(backend)
    result_id = stable_id("local", "result")
    with pytest.raises(IntegrationUnavailable):
        backend.result_link(result_id, {}, viewer_id)
    with pytest.raises(IntegrationUnavailable):
        backend.authenticate_viewer(viewer_id)
    with pytest.raises(IntegrationUnavailable):
        backend.execute("mark_sold", {}, "key")
    with pytest.raises(ValueError, match="requires a Q13 scope"):
        ScopedInventoryBackend.from_file(MANIFEST, scope="production", group_id=GROUP)
