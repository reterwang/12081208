"""Offline unit coverage for the Doris supply-check backend."""

import pymysql
import pytest
from unittest.mock import Mock

from middle_platform.contracts import IntegrationUnavailable
from middle_platform.doris_supply import DorisClient, DorisSupplyBackend, parse_product_conditions
from tests.test_trade_business import Clock


ROUTE = {"scope": "supply-test", "account_id": "account-1", "binding_id": "binding-1",
         "group_id": "R:supply-fixture-group"}
TEXT = "出售 iPhone 15 Pro 256G ¥2800 https://short.example/phone"


class QueuedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.queries = []

    def query(self, sql, params=()):
        self.queries.append((sql, params))
        if not self.responses:
            raise AssertionError("unexpected extra Doris query")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def post(**overrides):
    return {**ROUTE, "sender_id": "sender-1", "text": TEXT, **overrides}


def backend(client, bridge=None, catalog=None, whitelist=None, shortlink=None):
    if bridge is None:
        bridge = Mock()
        bridge.resolve.return_value = {"doris_uid": "100"}
    if catalog is None:
        catalog = Mock()
        catalog.lookup.return_value = {"match_type": "exact",
                                       "candidates": [{"model": "iPhone 15 Pro"}]}
    if whitelist is None:
        whitelist = Mock()
        whitelist.category.return_value = "production"
    return DorisSupplyBackend(client, bridge, Clock(), catalog=catalog, whitelist=whitelist,
                              shortlink=shortlink)


def commodity(commodity_id="2001", price=280000, title="iPhone 15 Pro 256G 国行"):
    return {"commodity_id": commodity_id, "commodity_title": title, "commodity_text": "",
            "commodity_price": price, "commodity_state": 1}


def seller(commodity_id="2001", seller_uid="100"):
    return {"commodity_id": commodity_id, "seller_uid": seller_uid}


def member(uid="100", group_id="c8bc7821-ea2f-463f-a3ad-f5749fb85fce", group_name="侠客联盟麒麟贸易群"):
    return {"uid": uid, "group_id": group_id, "group_name": group_name}


def shortlink(link="#小程序://侠客汇/TEST"):
    fake = Mock()
    fake.collection_create.return_value = {"collection_id": "9", "version": "1",
                                           "selected_item_count": 1}
    fake.collection_link.return_value = link
    return fake


def test_parse_product_conditions_extracts_price_capacity_and_models():
    catalog = Mock()
    catalog.lookup.return_value = {"match_type": "exact", "candidates": [{"model": "iPhone 15 Pro"}]}
    conditions = parse_product_conditions(TEXT, catalog)
    assert conditions == {"models": ["iPhone 15 Pro"], "price": 2800.0, "capacity": "256G"}


def test_parse_product_conditions_ignores_partial_catalog_matches():
    catalog = Mock()
    catalog.lookup.return_value = {"match_type": "partial",
                                   "candidates": [{"model": "iPhone 15 Pro"}]}
    conditions = parse_product_conditions(TEXT, catalog)
    assert conditions["models"] == []
    assert conditions["price"] == 2800.0


def test_supply_check_test_group_returns_no_bridge_without_queries():
    client = QueuedClient([])
    whitelist = Mock()
    whitelist.category.return_value = "test"
    bridge = Mock()
    result = backend(client, bridge=bridge, whitelist=whitelist).supply_check(post())
    assert result["status"] == "no_bridge"
    assert not bridge.resolve.called and not client.queries


def test_supply_check_accepts_candidate_rows_without_scope_field():
    client = QueuedClient([[], []])
    whitelist = Mock()
    whitelist.category.return_value = "production"
    whitelist.store.scope = "supply-test"
    candidate = post()
    del candidate["scope"]
    result = backend(client, whitelist=whitelist).supply_check(candidate)
    assert result["status"] == "waiting_listing"
    assert result["doris_uid"] == "100"


def test_supply_check_unpaired_sender_returns_no_bridge():
    bridge = Mock()
    bridge.resolve.return_value = None
    result = backend(QueuedClient([]), bridge=bridge).supply_check(post())
    assert result["status"] == "no_bridge"
    assert bridge.resolve.called


def test_supply_check_needs_review_when_post_is_unparseable():
    bridge = Mock()
    bridge.resolve.return_value = {"doris_uid": "100"}
    catalog = Mock()
    catalog.lookup.return_value = {"match_type": "none", "candidates": []}
    result = backend(QueuedClient([]), bridge=bridge, catalog=catalog).supply_check(post(text="出售 一部靓机"))
    assert result["status"] == "needs_review"


def test_supply_check_waiting_listing_when_merchant_has_no_rows():
    bridge = Mock()
    bridge.resolve.return_value = {"doris_uid": "100"}
    result = backend(QueuedClient([[], []]), bridge=bridge).supply_check(post())
    assert result["status"] == "waiting_listing"
    assert result["doris_uid"] == "100"


def test_supply_check_waiting_listing_when_nothing_matches_conditions():
    bridge = Mock()
    bridge.resolve.return_value = {"doris_uid": "100"}
    rows = [commodity(commodity_id="2002", price=279900, title="iPhone 15 Pro 128G 国行")]
    result = backend(QueuedClient([[], rows]), bridge=bridge).supply_check(post())
    assert result["status"] == "waiting_listing"


def test_supply_check_needs_clarification_on_multiple_matches():
    bridge = Mock()
    bridge.resolve.return_value = {"doris_uid": "100"}
    rows = [commodity(commodity_id="2001"), commodity(commodity_id="2002")]
    result = backend(QueuedClient([[], rows]), bridge=bridge).supply_check(post())
    assert result["status"] == "needs_clarification"
    assert [item["id"] for item in result["products"]] == ["2001", "2002"]


def test_supply_check_links_single_matching_product_without_outbound():
    bridge = Mock()
    bridge.resolve.return_value = {"doris_uid": "100"}
    result = backend(QueuedClient([[], [commodity()]]), bridge=bridge).supply_check(post())
    assert result["status"] == "linked"
    assert result["products"] == [{"id": "2001", "price": 2800.0, "title": "iPhone 15 Pro 256G 国行",
                                   "commodity_state": 1}]


def test_internal_and_external_sellers_route_to_different_tables():
    bridge = Mock()
    bridge.resolve.return_value = {"doris_uid": "100"}
    internal_client = QueuedClient([[{"uid": 100}], [commodity()]])
    backend(internal_client, bridge=bridge).supply_check(post())
    assert "hero_commodity_index" in internal_client.queries[1][0]
    external_client = QueuedClient([[], [commodity()]])
    backend(external_client, bridge=bridge).supply_check(post())
    assert "dw_hero_alliance_fixed_price_info_detail_rt_view" in external_client.queries[1][0]


def test_query_goods_requires_a_bridged_seller():
    bridge = Mock()
    bridge.resolve.return_value = None
    with pytest.raises(IntegrationUnavailable):
        backend(QueuedClient([]), bridge=bridge).query_goods("viewer", {"model": "iPhone 15 Pro"},
                                                             seller_id="sender-1", group_id=ROUTE["group_id"])
    assert bridge.resolve.called


def test_query_goods_returns_incomplete_read_only_catalog():
    bridge = Mock()
    bridge.resolve.return_value = {"doris_uid": "100"}
    result = backend(QueuedClient([[], [commodity()]]), bridge=bridge).query_goods(
        "viewer", {"model": "iPhone 15 Pro"}, seller_id="sender-1", group_id=ROUTE["group_id"])
    assert result["permission_checked"] is True
    assert result["complete"] is False
    assert result["products"][0]["seller_id"] == "100"


def test_product_link_never_generates_an_outbound_entry():
    with pytest.raises(IntegrationUnavailable):
        backend(QueuedClient([])).product_link(["2001"], "viewer")


def test_product_link_creates_collection_and_returns_short_link():
    fake = shortlink()
    client = QueuedClient([[seller()], [member()]])
    result = backend(client, shortlink=fake).product_link(["2001"], "viewer")
    assert result == "#小程序://侠客汇/TEST"
    assert fake.collection_create.call_count == 1
    args, kwargs = fake.collection_create.call_args
    assert args[0] == "c8bc7821-ea2f-463f-a3ad-f5749fb85fce"
    assert args[1] == ["2001"]
    assert kwargs["name"].startswith("侠客联盟麒麟贸易群-商品集-")
    fake.collection_link.assert_called_once_with("9")
    assert "dw_hero_alliance_fixed_price_info_detail_rt_view" in client.queries[0][0]
    assert "alliance_member_period" in client.queries[1][0]


def test_product_link_preserves_product_order_in_collection_selection():
    fake = shortlink()
    client = QueuedClient([[seller("2002", "100"), seller("2001", "100")], [member()]])
    backend(client, shortlink=fake).product_link(["2002", "2001"], "viewer")
    assert fake.collection_create.call_args.args[1] == ["2002", "2001"]


def test_product_link_requires_a_single_alliance_group():
    fake = shortlink()
    client = QueuedClient([[seller("2001", "100"), seller("2002", "101")],
                           [member("100", group_id="group-a"), member("101", group_id="group-b")]])
    with pytest.raises(IntegrationUnavailable, match="多个联盟群"):
        backend(client, shortlink=fake).product_link(["2001", "2002"], "viewer")
    assert not fake.collection_create.called


def test_product_link_unavailable_when_commodity_unknown():
    fake = shortlink()
    with pytest.raises(IntegrationUnavailable, match="不在在架目录"):
        backend(QueuedClient([[], []]), shortlink=fake).product_link(["2001"], "viewer")
    assert not fake.collection_create.called


def test_product_link_rejects_offshelf_commodity_state():
    fake = shortlink()
    offshelf = {**seller(), "state": 0}
    with pytest.raises(IntegrationUnavailable, match="已下架"):
        backend(QueuedClient([[offshelf]]), shortlink=fake).product_link(["2001"], "viewer")
    assert not fake.collection_create.called


def test_product_link_rejects_duplicate_or_empty_identities():
    fake = shortlink()
    for broken in ([], ["2001", "2001"]):
        with pytest.raises(ValueError):
            backend(QueuedClient([]), shortlink=fake).product_link(broken, "viewer")
    assert not fake.collection_create.called


def test_repair_pairings_delegates_to_bridge():
    bridge = Mock()
    bridge.repair.return_value = {"members": 3, "paired": 1}
    result = backend(QueuedClient([]), bridge=bridge).repair_pairings(ROUTE["group_id"])
    bridge.refresh_members.assert_called_once_with()
    bridge.repair.assert_called_once_with(ROUTE["group_id"], limit=None)
    assert result["paired"] == 1


def test_doris_client_config_validation_and_query_errors():
    config = {"host": "10.40.87.153", "port": 9030, "user": "chx_xh", "password": "secret",
              "database": "chx_doris_db_global"}
    for broken in ({}, {"host": "", "port": 0, "user": "", "password": "", "database": ""},
                   {**config, "extra": True}):
        with pytest.raises(ValueError):
            DorisClient(broken)

    def exploding_connect(**keywords):
        raise pymysql.MySQLError("connection refused")

    client = DorisClient(config, connect=exploding_connect)
    with pytest.raises(IntegrationUnavailable):
        client.query("SELECT 1")
