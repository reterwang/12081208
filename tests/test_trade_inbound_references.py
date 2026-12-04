"""Offline input-link resolution, source mapping and guarded seller association."""
import copy
import json
from dataclasses import replace
from unittest.mock import Mock
import urllib.request

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable, SemanticTradeBackend
from middle_platform.inbound import extract_source_links, parse_sandbox_product_reference, sandbox_product_reference
from middle_platform.recognition import ControlledRecognizer, TradeRecognizer, validate_intents
from middle_platform.sandbox_state import SandboxState
from middle_platform.store import TradeStore
from tests.test_middle_platform_api import ModelEndpoint, call
from tests.test_trade_business import Clock, Recognizer
from tests.test_trade_sandbox_state import product


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def forbidden(*arguments, **keywords):
        pytest.fail("input product references must never cause a network fetch")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)


class Harness:
    def __init__(self, directory, *, strict=True, products=None):
        directory.mkdir(parents=True, exist_ok=True)
        self.clock = Clock()
        self.settings = Settings(scope="e2e-inbound-reference", send_enabled=True, publication_links_required=strict)
        self.store = TradeStore(directory / "trade.sqlite3", self.settings.scope, clock=self.clock)
        self.state = SandboxState(directory / "synthetic", self.settings.scope, self.clock)
        self.state.configure({"products": [product()] if products is None else products})
        self.recognizer = Recognizer()
        self.service = TradeService(self.store, self.state.backend, self.state.messenger, self.recognizer,
                                    self.settings, clock=self.clock)
        self.serial = 0

    def link(self, *identifiers):
        return sandbox_product_reference(self.state.scope, list(identifiers or ("P01",)))

    def message(self, text, intents=None, *, sender="M03", group="G01", identifier=None):
        self.serial += 1
        identifier = identifier or "source-" + str(self.serial)
        self.recognizer.plans[text] = intents or []
        event = {"event_id": identifier, "scope": self.settings.scope, "type": "wechat.message",
                 "conversation_id": group, "group_id": group, "sender_id": sender, "direction": "in",
                 "occurred_at": self.clock(), "content": {"text": text, "media": []}}
        self.service.ingest(event)
        return identifier

    def flush(self):
        self.clock.advance(self.settings.batch_seconds)
        self.service.run({"events": []})

    def publish(self, text=None, intent=None, **coordinates):
        text = "15 Pro靓机2900 " + self.link() if text is None else text
        intent = {"intent": "sell", "filters": {"model": "iPhone 15 Pro", "condition": "靓机"}, "quoted_price": 2900} if intent is None else intent
        identifier = self.message(text, [intent], **coordinates)
        self.flush()
        return identifier

    def catalog(self):
        self.serial += 1
        self.service.ingest({"event_id": "catalog-" + str(self.serial), "scope": self.settings.scope, "type": "catalog.changed",
                             "conversation_id": "G01", "group_id": "G01", "sender_id": "M03", "direction": "in",
                             "occurred_at": self.clock(), "content": {"text": "", "media": []}})
        self.service.run({"events": []})

    def publication(self):
        publications = self.store.list("publication")
        assert len(publications) == 1
        return publications[0]

    def assert_no_execution(self):
        assert self.state.snapshot()["inbox"] == []
        assert self.state.snapshot()["attempts"] == []
        assert self.state.snapshot()["operations"] == []


@pytest.fixture
def harness(tmp_path):
    return Harness(tmp_path)


def test_canonical_reference_round_trip_has_real_scope_and_encoded_product_identities():
    reference = sandbox_product_reference("e2e-scope", ["P-01", "商品:二"])
    assert reference == "http://127.0.0.1:19460/sandbox/goods/e2e-scope/P-01,%E5%95%86%E5%93%81%3A%E4%BA%8C"
    assert parse_sandbox_product_reference(reference, "e2e-scope") == ["P-01", "商品:二"]
    assert extract_source_links("描述 " + reference + "。\n原链接 " + reference) == [reference]


@pytest.mark.parametrize("identifier", ["", ".", "..", "P/P", "P\\P", "P?P", "P#P", "P,P", "P%2fP", "P P", "P\nP", "P\x7fP", "P\x80P", "P\x9fP"])
def test_reference_builder_rejects_ambiguous_decoded_identities(identifier):
    with pytest.raises(ValueError):
        sandbox_product_reference("e2e-scope", [identifier])


@pytest.mark.parametrize("product_ids", [[], ["P01", "P01"], ["P01", 2], ["P01"] * 101])
def test_reference_builder_requires_a_bounded_nonempty_unique_collection(product_ids):
    with pytest.raises(ValueError):
        sandbox_product_reference("e2e-scope", product_ids)


@pytest.mark.parametrize("reference", [
    "https://127.0.0.1:19460/sandbox/goods/e2e-scope/P01",
    "http://localhost:19460/sandbox/goods/e2e-scope/P01",
    "http://127.0.0.1:19460.evil.invalid/sandbox/goods/e2e-scope/P01",
    "http://127.0.0.1:19460@evil.invalid/sandbox/goods/e2e-scope/P01",
    "http://127.0.0.1:19461/sandbox/goods/e2e-scope/P01",
    "http://127.0.0.1:19460/sandbox/goods/e2e-scope/P01?token=secret",
    "http://127.0.0.1:19460/sandbox/goods/e2e-scope/P01#fragment",
    "http://127.0.0.1:19460/sandbox/goods/e2e-scope/P01/other",
    "http://127.0.0.1:19460/sandbox/goods/e2e-scope/%2e%2e",
    "http://127.0.0.1:19460/sandbox/goods/e2e-scope/P%2F01",
    "http://127.0.0.1:19460/sandbox/goods/e2e-scope/P%252F01",
    "http://127.0.0.1:19460/sandbox/goods/e2e-scope/P01,P01",
    "http://127.0.0.1:19460/sandbox/goods/e2e-scope/%50%30%31",
    "file:///sandbox/goods/e2e-scope/P01",
])
def test_parser_never_accepts_other_routes_origins_or_noncanonical_encodings(reference):
    with pytest.raises(ValueError):
        parse_sandbox_product_reference(reference, "e2e-scope")


def test_resolver_verifies_the_full_collection_and_preserves_error_classes(harness):
    backend = harness.state.backend
    result = backend.resolve_product_reference(harness.link(), "M03", seller_id="M03", group_id="G01")
    assert result["reference"] == harness.link() and result["product_ids"] == ["P01"]
    assert result["products"] == harness.state.snapshot()["products"]
    assert result["synthetic"] and result["permission_checked"] and result["quantity_reliable"]
    assert result["catalog_version"] == harness.state.snapshot()["catalog_version"]
    evidence = result["query_evidence"]
    assert evidence["query"] == {"viewer_id": "M03", "filters": {}, "seller_id": "M03", "group_id": "G01"}
    assert evidence["reference"] == harness.link() and evidence["product_ids"] == ["P01"]
    assert evidence["source"] == {"id": "sandbox-state", "domain": "synthetic", "dataset_id": harness.state.scope,
                                  "version": "catalog:" + str(result["catalog_version"]), "observed_at": None}
    assert evidence["coverage"] == {"complete": True, "basis": "reference_collection"}
    with pytest.raises(ValueError):
        backend.resolve_product_reference(harness.link("P01", "missing"), "M03")
    for reference, viewer, seller, group in ((sandbox_product_reference("other-scope", ["P01"]), "M03", "M03", "G01"),
                                           (harness.link(), "M04", "", ""), (harness.link(), "M01", "M01", "G01"),
                                           (harness.link(), "M03", "M03", "G02")):
        with pytest.raises(PermissionError):
            backend.resolve_product_reference(reference, viewer, seller_id=seller, group_id=group)
    harness.state.mutate({"products": {"upsert": [{"id": "P01", "status": "sold", "quantity": 0}]}})
    with pytest.raises(ValueError):
        backend.resolve_product_reference(harness.link(), "M03")
    with pytest.raises(PermissionError):
        backend.resolve_product_reference(harness.link(), "M04")
    harness.assert_no_execution()


def test_semantic_resolver_only_uses_the_explicit_adapter_contract():
    endpoint = Mock()
    endpoint.request.return_value = {"permission_checked": True, "products": []}
    backend = SemanticTradeBackend(endpoint, "pilot")
    backend.resolve_product_reference("https://vendor.invalid/reference", "merchant", seller_id="merchant", group_id="group")
    endpoint.request.assert_called_once_with("POST", "/v1/trade/resolve-product-reference", {
        "scope": "pilot", "reference": "https://vendor.invalid/reference", "viewer_id": "merchant",
        "seller_id": "merchant", "group_id": "group"})


def test_strict_setting_is_opt_in_and_environment_boolean_is_validated():
    assert Settings().publication_links_required is False
    assert Settings.from_env({"TRADE_PUBLICATION_LINKS_REQUIRED": "true"}).publication_links_required is True
    with pytest.raises(ValueError):
        Settings.from_env({"TRADE_PUBLICATION_LINKS_REQUIRED": "perhaps"})
    with pytest.raises(ValueError):
        replace(Settings(), publication_links_required="true")


def test_valid_input_is_linked_from_original_evidence_without_a_mechanical_reply(harness):
    source_id = harness.publish()
    publication = harness.publication()
    assert publication["state"] == "linked" and publication["product_ids"] == ["P01"]
    assert publication["source_links"] == [harness.link()] and publication["source_message_ids"] == [source_id]
    assert publication["sources"] == [{"message_id": source_id, "text": "15 Pro靓机2900 " + harness.link(),
                                       "source_links": [harness.link()]}]
    assert publication["reference_receipts"][0]["permission_checked"] is True
    receipt = publication["reference_receipts"][0]
    assert receipt["source"]["domain"] == "synthetic"
    assert receipt["source"]["observed_at"] is None
    assert receipt["viewer_id"] == receipt["seller_id"] == "M03" and receipt["group_id"] == "G01"
    assert receipt["coverage"] == {"complete": True, "basis": "reference_collection"}
    assert publication["quantity"] is None
    assert not harness.store.list("issue")
    assert harness.state.snapshot()["queries"] == []
    harness.assert_no_execution()


def test_synthetic_inventory_evidence_uses_actual_scope_and_catalog_version(harness):
    result = harness.state.backend.query_goods("M01", {"model": "iPhone 15 Pro"})
    evidence = result["query_evidence"]
    assert result["complete"] is True
    assert evidence["query"] == {"viewer_id": "M01", "filters": {"model": "15 Pro"}, "seller_id": "", "group_id": ""}
    assert evidence["source"]["version"] == "catalog:" + str(result["catalog_version"])
    assert evidence["source"]["observed_at"] is None
    assert evidence["coverage"] == {"complete": True, "basis": "full_enumeration"}
    harness.state.mutate({"products": {"upsert": [{"id": "P01", "quantity": 2}]}})
    changed = harness.state.backend.query_goods("M01", {"model": "iPhone 15 Pro"})
    assert changed["query_evidence"]["source"]["version"] != evidence["source"]["version"]


def test_separate_description_then_one_link_retains_both_message_sources(harness):
    description_id = harness.message("出15 Pro靓机2900", [{"intent": "sell", "filters": {"model": "iPhone 15 Pro"}, "quoted_price": 2900}])
    link_id = harness.message(harness.link())
    harness.flush()
    publication = harness.publication()
    assert publication["state"] == "linked"
    assert publication["source_message_ids"] == [description_id, link_id]
    assert [source["message_id"] for source in publication["sources"]] == [description_id, link_id]
    harness.assert_no_execution()


@pytest.mark.parametrize("text,intent,state", [
    ("出15 Pro靓机2900", {"intent": "sell"}, "reference_missing"),
    ("出15 Pro https://vendor.invalid/product/P01", {"intent": "sell"}, "reference_invalid"),
    (None, {"intent": "sell", "source_links": ["https://invented.invalid/P01"], "source_message_ids": ["source-1"]}, "reference_ambiguous"),
    (None, {"intent": "sell", "source_message_ids": ["invented-message"]}, "reference_ambiguous"),
    (None, {"intent": "sell", "product_ids": ["invented-product"]}, "reference_invalid"),
    (None, {"intent": "sell", "filters": {"model": "iPhone 16 Pro"}}, "description_conflict"),
    (None, {"intent": "sell", "quantity": 4}, "inventory_conflict"),
])
def test_missing_forged_or_conflicting_inputs_produce_visible_review_without_search_fallback(harness, text, intent, state):
    harness.publish(text=text, intent=intent)
    publication = harness.publication()
    assert publication["state"] == state and publication["product_ids"] == []
    assert any(issue["subject_id"] == publication["id"] and issue["reason"] == state and issue["state"] == "open"
               for issue in harness.store.list("issue"))
    assert harness.state.snapshot()["queries"] == []
    harness.assert_no_execution()


@pytest.mark.parametrize("sender,group,mutations,state", [
    ("M01", "G01", {}, "reference_denied"),
    ("M03", "G01", {"products": {"upsert": [{"id": "P01", "group_id": "G02"}]}}, "reference_denied"),
    ("M03", "G01", {"products": {"upsert": [{"id": "P01", "status": "sold", "quantity": 0}]}}, "reference_invalid"),
    ("M03", "G01", {"products": {"upsert": [{"id": "P01", "status": "unlisted"}]}}, "reference_invalid"),
])
def test_seller_group_and_current_availability_are_rechecked_in_business(harness, sender, group, mutations, state):
    harness.state.mutate(mutations)
    harness.publish(sender=sender, group=group)
    assert harness.publication()["state"] == state
    harness.assert_no_execution()


def test_price_conflict_rechecks_the_original_link_on_catalog_change_and_resolves_issue(harness):
    harness.publish(intent={"intent": "sell", "quoted_price": 2800})
    publication = harness.publication()
    assert publication["state"] == "price_conflict" and publication["human_paused"] is False
    harness.state.mutate({"products": {"upsert": [{"id": "P01", "price": 2800}]}})
    harness.catalog()
    assert harness.publication()["state"] == "linked"
    assert all(issue["state"] == "resolved" for issue in harness.store.list("issue"))
    assert harness.publication()["source_links"] == [harness.link()]
    harness.assert_no_execution()


def test_price_conflict_can_also_recover_at_the_controlled_maintenance_interval(harness):
    harness.publish(intent={"intent": "sell", "quoted_price": 2800})
    harness.state.mutate({"products": {"upsert": [{"id": "P01", "price": 2800}]}})
    harness.clock.advance(59)
    harness.service.run({"events": []})
    assert harness.publication()["state"] == "price_conflict"
    harness.clock.advance(1)
    harness.service.run({"events": []})
    assert harness.publication()["state"] == "linked"
    assert all(issue["state"] == "resolved" for issue in harness.store.list("issue"))


def test_unavailable_resolver_remains_distinct_and_can_recover_offline(harness):
    original = harness.state.backend.resolve_product_reference
    harness.state.backend.resolve_product_reference = Mock(side_effect=IntegrationUnavailable("offline unavailable"))
    harness.publish()
    assert harness.publication()["state"] == "reference_unavailable"
    harness.assert_no_execution()
    harness.state.backend.resolve_product_reference = original
    harness.clock.advance(60)
    harness.service.run({"events": []})
    assert harness.publication()["state"] == "linked"
    assert all(issue["state"] == "resolved" for issue in harness.store.list("issue"))


def test_repeated_valid_share_reuses_publication_and_sold_reference_cannot_revive_it(harness):
    first = harness.publish()
    identifier = harness.publication()["id"]
    second = harness.publish(text="再次分享 " + harness.link())
    publication = harness.publication()
    assert publication["id"] == identifier and publication["source_message_ids"] == [first, second]
    assert len(publication["sources"]) == 2
    harness.state.mutate({"products": {"upsert": [{"id": "P01", "status": "sold", "quantity": 0}]}})
    harness.publish(text="售出后又发 " + harness.link())
    publications = harness.store.list("publication")
    assert len(publications) == 2
    assert next(item for item in publications if item["id"] != identifier)["state"] == "reference_invalid"
    assert len(harness.store.get("publication", identifier)["sources"]) == 2
    assert harness.state.snapshot()["products"][0]["status"] == "sold"
    harness.assert_no_execution()


def test_repeated_share_preserves_partial_sale_stage_and_manual_pause(harness):
    harness.publish()
    original = harness.publication()
    harness.store.put("publication", original["id"], {**original, "state": "partially_sold"})
    harness.publish(text="部分售出后仍有货 " + harness.link())
    assert harness.publication()["state"] == "partially_sold"
    partial = harness.publication()
    harness.service.decide("publication", partial["id"], {"decision": "pause", "expected_version": partial["_version"]}, "operator")
    paused = harness.publication()
    harness.state.mutate({"products": {"upsert": [{"id": "P01", "price": 2800}]}})
    harness.clock.advance(60)
    harness.catalog()
    assert harness.publication() == paused
    assert harness.publication()["human_paused"] is True
    harness.assert_no_execution()


@pytest.mark.parametrize("state", ["linked", "partially_sold"])
def test_paused_publication_collects_repeated_share_until_operator_resumes(harness, state):
    first_id = harness.publish()
    original = harness.publication()
    original = harness.store.put("publication", original["id"], {**original, "state": state})
    harness.service.decide("publication", original["id"], {"decision": "pause", "expected_version": original["_version"]}, "operator")
    paused = harness.publication()
    harness.state.mutate({"products": {"upsert": [{"id": "P01", "price": 2800}]}})
    second_id = harness.publish(text="同一台改报价2800 " + harness.link(), intent={"intent": "sell", "quoted_price": 2800})
    collected = harness.publication()
    assert collected["id"] == original["id"] and collected["state"] == state and collected["human_paused"] is True
    assert collected["quoted_price"] == paused["quoted_price"] == 2900
    assert collected["source_message_ids"] == [first_id, second_id]
    assert collected["collected_publication"]["quoted_price"] == 2800
    harness.state.mutate({"products": {"upsert": [product("P02", stock="S02")]}})
    harness.publish(text="另一台独立商品 " + harness.link("P02"), intent={"intent": "sell", "quoted_price": 2900})
    independent = next(item for item in harness.store.list("publication") if item["id"] != original["id"])
    assert independent["state"] == "linked" and not independent.get("human_paused")
    assert independent["product_ids"] == ["P02"]
    collected = harness.store.get("publication", original["id"])
    harness.service.decide("publication", original["id"], {"decision": "resume", "expected_version": collected["_version"]}, "operator")
    harness.service.run({"events": []})
    resumed = harness.store.get("publication", original["id"])
    assert resumed["state"] == state and resumed["human_paused"] is False
    assert resumed["quoted_price"] == 2800 and not resumed.get("collected_publication")
    assert resumed["source_message_ids"] == [first_id, second_id]
    assert len(harness.store.list("publication")) == 2
    harness.assert_no_execution()


def test_recovered_older_price_conflict_is_superseded_without_overwriting_newer_quote(harness):
    first_id = harness.publish(text="出15 Pro 2800 " + harness.link(), intent={"intent": "sell", "quoted_price": 2800})
    older = harness.publication()
    assert older["state"] == "price_conflict"
    second_id = harness.publish(text="更正为2900 " + harness.link(), intent={"intent": "sell", "quoted_price": 2900})
    newer = next(item for item in harness.store.list("publication") if item["id"] != older["id"])
    assert newer["state"] == "linked" and newer["quoted_price"] == 2900
    harness.state.mutate({"products": {"upsert": [{"id": "P01", "price": 2800}]}})
    harness.catalog()
    superseded = harness.store.get("publication", older["id"])
    current = harness.store.get("publication", newer["id"])
    assert superseded["state"] == "superseded" and superseded["superseded_by"] == newer["id"]
    assert current["state"] == "linked" and current["quoted_price"] == 2900
    assert current["source_message_ids"] == [first_id, second_id]
    assert [source["message_id"] for source in current["sources"]] == [first_id, second_id]
    assert all(issue["state"] == "resolved" for issue in harness.store.list("issue"))
    resolver = Mock(wraps=harness.state.backend.resolve_product_reference)
    harness.state.backend.resolve_product_reference = resolver
    harness.clock.advance(120)
    harness.service.run({"events": []})
    resolver.assert_not_called()
    assert harness.store.get("publication", newer["id"])["quoted_price"] == 2900
    harness.assert_no_execution()


def test_multiple_messages_require_explicit_disjoint_link_mapping(tmp_path):
    harness = Harness(tmp_path, products=[product(), {**product("P02", stock="S02", price=2800), "model": "iPhone 16 Pro"}])
    first_id = harness.message("15 Pro 2900 " + harness.link("P01"), [{"intent": "sell", "quoted_price": 2900,
        "source_links": [harness.link("P01")], "source_message_ids": ["source-1"]}])
    second_id = harness.message("16 Pro 2800 " + harness.link("P02"), [{"intent": "sell", "quoted_price": 2800,
        "source_links": [harness.link("P02")], "source_message_ids": ["source-2"]}])
    harness.flush()
    publications = harness.store.list("publication")
    assert len(publications) == 2 and all(item["state"] == "linked" for item in publications)
    assert {(tuple(item["product_ids"]), tuple(item["source_links"]), tuple(item["source_message_ids"])) for item in publications} == {
        (("P01",), (harness.link("P01"),), (first_id,)), (("P02",), (harness.link("P02"),), (second_id,))}
    harness.assert_no_execution()


@pytest.mark.parametrize("paused", [False, True])
def test_explicit_sale_publication_cannot_select_another_same_seller_product(tmp_path, paused):
    harness = Harness(tmp_path, products=[product(), product("P02", stock="S02")])
    for identifier in ("P01", "P02"):
        harness.publish(text="出15 Pro 2900 " + harness.link(identifier),
                        intent={"intent": "sell", "quoted_price": 2900})
    first = next(item for item in harness.store.list("publication") if item["product_ids"] == ["P01"])
    if paused:
        first = harness.store.put("publication", first["id"], {**first, "human_paused": True})
    before = copy.deepcopy(harness.state.snapshot()["products"])
    harness.message("第一条商品售出一台", [{"intent": "sold", "publication_id": first["id"],
                    "product_ids": ["P02"], "quantity": 1}])
    harness.flush()
    current = harness.store.get("publication", first["id"])
    assert harness.state.snapshot()["products"] == before
    assert current["state"] == "linked" and "collected_sale" not in current
    assert any("publication" in issue["summary"] for issue in harness.store.list("issue"))
    harness.assert_no_execution()


def test_explicit_sale_publication_retains_its_valid_partial_sale_path(tmp_path):
    harness = Harness(tmp_path, products=[product(), product("P02", stock="S02")])
    for identifier in ("P01", "P02"):
        harness.publish(text="出15 Pro 2900 " + harness.link(identifier),
                        intent={"intent": "sell", "quoted_price": 2900})
    first = next(item for item in harness.store.list("publication") if item["product_ids"] == ["P01"])
    harness.message("第一条商品售出一台", [{"intent": "sold", "publication_id": first["id"],
                    "product_ids": ["P01"], "quantity": 1}])
    harness.flush()
    assert {item["id"]: item["quantity"] for item in harness.state.snapshot()["products"]} == {"P01": 2, "P02": 3}
    assert harness.store.get("publication", first["id"])["state"] == "partially_sold"
    assert not harness.store.list("issue")


def test_one_collection_can_map_distinct_products_and_different_quotes_to_two_intents(tmp_path):
    harness = Harness(tmp_path, products=[product(), {**product("P02", stock="S02", price=2800), "model": "iPhone 16 Pro"}])
    reference = harness.link("P01", "P02")
    intents = [{"intent": "sell", "filters": {"model": model}, "quoted_price": price, "product_ids": [identifier],
                "source_links": [reference], "source_message_ids": ["source-1"]}
               for identifier, model, price in (("P01", "iPhone 15 Pro", 2900), ("P02", "iPhone 16 Pro", 2800))]
    harness.message("15Pro 2900；16Pro 2800，合成合集 " + reference, intents)
    harness.flush()
    publications = harness.store.list("publication")
    assert len(publications) == 2 and all(item["state"] == "linked" for item in publications)
    assert {(tuple(item["product_ids"]), item["quoted_price"]) for item in publications} == {(("P01",), 2900), (("P02",), 2800)}
    assert all(item["source_links"] == [reference] and item["source_message_ids"] == ["source-1"] for item in publications)
    harness.assert_no_execution()


@pytest.mark.parametrize("selection", [None, ["P01"]])
def test_shared_collection_does_not_accept_implicit_or_overlapping_product_mappings(tmp_path, selection):
    harness = Harness(tmp_path, products=[product(), product("P02", stock="S02")])
    reference = harness.link("P01", "P02")
    intent = {"intent": "sell", "source_links": [reference], "source_message_ids": ["source-1"]}
    if selection is not None:
        intent["product_ids"] = selection
    harness.message("两条不明范围描述 合成合集 " + reference, [copy.deepcopy(intent), copy.deepcopy(intent)])
    harness.flush()
    assert len(harness.store.list("publication")) == 2
    assert all(item["state"] == "reference_ambiguous" for item in harness.store.list("publication"))
    harness.assert_no_execution()


def test_operator_association_cannot_invent_a_link_or_bypass_resolution_with_ids(tmp_path):
    harness = Harness(tmp_path, products=[product(), product("P02", stock="S02")])
    reference = harness.link("P01", "P02")
    harness.publish(text="其中一台 合成合集 " + reference, intent={"intent": "sell"})
    publication = harness.publication()
    assert publication["state"] == "reference_ambiguous"
    decision = {"decision": "associate", "expected_version": publication["_version"], "reason": "复核原始分享",
                "product_ids": ["P02"]}
    with pytest.raises(ValueError):
        harness.service.decide("publication", publication["id"], decision, "operator")
    with pytest.raises(ValueError):
        harness.service.decide("publication", publication["id"], {**decision, "source_links": [harness.link("P02")],
                                "source_message_ids": ["source-1"]}, "operator")
    harness.service.decide("publication", publication["id"], {**decision, "source_links": [reference],
                            "source_message_ids": ["source-1"]}, "operator")
    harness.service.run({"events": []})
    assert harness.publication()["state"] == "linked" and harness.publication()["product_ids"] == ["P02"]
    assert all(issue["state"] == "resolved" for issue in harness.store.list("issue"))
    harness.assert_no_execution()


def test_operator_can_correct_a_description_using_the_same_original_link(harness):
    harness.publish(intent={"intent": "sell", "filters": {"model": "iPhone 16 Pro"}})
    publication = harness.publication()
    assert publication["state"] == "description_conflict"
    harness.service.decide("publication", publication["id"], {"decision": "associate", "expected_version": publication["_version"],
        "reason": "复核原文机型", "product_ids": ["P01"], "source_links": [harness.link()],
        "source_message_ids": ["source-1"], "filters": {"model": "iPhone 15 Pro"}, "quoted_price": 2900}, "operator")
    harness.service.run({"events": []})
    assert harness.publication()["state"] == "linked"
    assert all(issue["state"] == "resolved" for issue in harness.store.list("issue"))


def test_bound_resolver_tool_only_reads_original_links_in_current_merchant_and_group(harness):
    endpoint = ModelEndpoint([[call("resolve_product_reference", {"reference": harness.link()})],
                              [call("resolve_product_reference", {"reference": harness.link("P02")})],
                              [call("finish", {"intents": [{"intent": "sell", "source_links": [harness.link()],
                                      "source_message_ids": ["source-1"], "product_ids": ["P01"]}]})]])
    resolver = Mock(wraps=harness.state.backend.resolve_product_reference)
    harness.state.backend.resolve_product_reference = resolver
    recognizer = TradeRecognizer(ControlledRecognizer(endpoint, "offline-model"), harness.state.backend, harness.store, Mock())
    result = recognizer.recognize([{"message_id": "source-1", "text": "分享 " + harness.link()}], {"merchant_id": "M03", "group_id": "G01"})
    assert result["intents"][0]["source_links"] == [harness.link()]
    resolver.assert_called_once_with(harness.link(), "M03", seller_id="M03", group_id="G01")
    assert json.loads(endpoint.requests[1]["messages"][-1]["content"])["result"]["product_ids"] == ["P01"]
    assert "error" in json.loads(endpoint.requests[2]["messages"][-1]["content"])
    harness.assert_no_execution()


def test_model_tool_cannot_override_seller_or_group_scope(harness):
    endpoint = ModelEndpoint([[call("resolve_product_reference", {"reference": harness.link(), "seller_id": "M01", "group_id": "G02"})],
                              [call("finish", {"intents": [{"intent": "clarify", "text": "请确认具体商品"}]})]])
    resolver = Mock(wraps=harness.state.backend.resolve_product_reference)
    harness.state.backend.resolve_product_reference = resolver
    recognizer = TradeRecognizer(ControlledRecognizer(endpoint, "offline-model"), harness.state.backend, harness.store, Mock())
    recognizer.recognize([{"message_id": "source-1", "text": harness.link()}], {"merchant_id": "M03", "group_id": "G01"})
    resolver.assert_not_called()


def test_legacy_seller_flow_and_unknown_quantity_buy_remain_available(tmp_path):
    legacy = Harness(tmp_path / "legacy", strict=False)
    legacy.publish(text="出15 Pro靓机2900")
    assert legacy.publication()["state"] == "linked"
    assert len(legacy.state.snapshot()["inbox"]) == 1
    strict = Harness(tmp_path / "strict")
    intent = {"intent": "buy", "filters": {"model": "iPhone 15 Pro", "condition": "靓机", "price_max": 3000}}
    validate_intents({"intents": [intent]})
    strict.message("求购15Pro靓机3000以内", [intent], sender="M01")
    strict.flush()
    demand = strict.store.list("demand")[0]
    assert demand["quantity"] is None and demand["state"] == "active"
    assert len(strict.state.snapshot()["inbox"]) == 1
    assert "还需" not in strict.state.snapshot()["inbox"][0]["payload"]["text"]


@pytest.mark.parametrize("field,value", [("source_links", "https://invalid"), ("source_links", [""]),
                                         ("source_links", ["same", "same"]), ("source_message_ids", ["x" * 201]),
                                         ("source_message_ids", [None])])
def test_model_source_mapping_schema_rejects_invalid_arrays(field, value):
    with pytest.raises(ValueError):
        validate_intents({"intents": [{"intent": "sell", field: value}]})
