"""Offline unit coverage for the Doris supply-check backend."""

import pymysql
import pytest
from unittest.mock import MagicMock, Mock

from middle_platform.contracts import IntegrationUnavailable
from middle_platform.doris_supply import (GROUP_TABLE, DorisClient, DorisSupplyBackend, clean_listing_text, listing_digest,
                                          parse_product_conditions)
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
        if f"FROM {GROUP_TABLE} " in sql:
            return [{"group_id": identifier, "group_name": name, "corp_id": "corp", "chat_id": "chat-" + identifier}
                    for identifier, name in {(item["group_id"], item["group_name"]) for item in self.responses[0]}]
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
    return {"commodity_id": commodity_id, "seller_uid": seller_uid, "state": 1, "commodity_state": 1,
            "commodity_price": 280000, "create_time": "2026-01-02"}


def selection(**overrides):
    return [{"id": "2001", "seller_uid": "100", "price": 2800.0, "seller_group_id": member()["group_id"],
             "seller_group_name": member()["group_name"], "commodity_created_at": "2026-01-02",
             "seller_group_binding": listing_digest("corp", "chat-" + member()["group_id"]),
             **overrides}]


def member(uid="100", group_id="fixture-main-group", group_name="侠客联盟麒麟贸易群"):
    return {"uid": uid, "group_id": group_id, "group_name": group_name, "active_flag": 1, "group_state": 1,
            "joined_time": "2026-01-01", "left_time": None}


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
    assert args[0] == member()["group_id"]
    assert args[1] == ["2001"]
    assert kwargs["name"].startswith("侠客联盟麒麟贸易群-商品集-")
    fake.collection_link.assert_called_once_with("9")
    assert "dw_hero_alliance_fixed_price_info_detail_rt_view" in client.queries[0][0]
    assert "alliance_member_period" in client.queries[1][0]


def test_product_link_preserves_product_order_in_collection_selection():
    fake = shortlink()
    fake.collection_create.return_value["selected_item_count"] = 2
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
        backend(QueuedClient([[]]), shortlink=fake).product_link(["2001"], "viewer")
    assert not fake.collection_create.called


def test_product_link_rejects_offshelf_commodity_state():
    fake = shortlink()
    offshelf = {**seller(), "state": 0}
    with pytest.raises(IntegrationUnavailable, match="已下架"):
        backend(QueuedClient([[offshelf]]), shortlink=fake).product_link(["2001"], "viewer")
    assert not fake.collection_create.called


def test_product_link_rejects_duplicate_or_empty_identities():
    fake = shortlink()
    for broken in ([], ["2001", "2001"], [2001, "2001"], [None], ["  "]):
        with pytest.raises(ValueError):
            backend(QueuedClient([]), shortlink=fake).product_link(broken, "viewer")
    assert not fake.collection_create.called


def test_verify_product_link_checks_both_sources_without_calling_shortlink():
    fake = shortlink()
    client = QueuedClient([[seller()], [member()]])
    group = backend(client, shortlink=fake).verify_product_link(["2001"], expected_items=selection())
    assert group["group_id"] == member()["group_id"]
    listings, directory, members = client.queries
    assert "UNION ALL" in listings[0] and "hero_own_uid" in listings[0]
    assert "s.is_latest_by_commodity=1" in listings[0] and "COALESCE" not in listings[0]
    assert listings[1] == ("2001", "2001")
    assert "m.state=1 AND m.left_time IS NULL THEN m.active_flag" in members[0]
    assert "m.joined_time" in members[0] and "chat_id" in directory[0] and "state=1" in directory[0]
    assert not fake.mock_calls


def test_listing_digest_uses_both_full_fields_and_preserves_explicit_limits():
    title, text = "标题" * 120 + "甲", "正文" * 120 + "乙"
    assert clean_listing_text(title) == title
    assert clean_listing_text(title, limit=240) == title[:240]
    assert clean_listing_text(text, limit=0) == ""
    assert listing_digest(title, None) == listing_digest(title, "")
    assert listing_digest("苹果17", "256G") != listing_digest("苹果", "17256G")
    client = QueuedClient([[{**seller(), "commodity_title": title, "commodity_text": text}], [member()]])
    expected = selection(listing_digest=listing_digest(title, text))
    assert backend(client).verify_product_link(["2001"], expected_items=expected)["group_id"] == member()["group_id"]


@pytest.mark.parametrize("field", ["commodity_title", "commodity_text"])
def test_changed_content_after_character_240_blocks_collection(field):
    fake = shortlink()
    title, text = "标题" * 120 + "苹果17", "正文" * 120 + "256G"
    expected = selection(listing_digest=listing_digest(title, text))
    current = {**seller(), "commodity_title": title, "commodity_text": text}
    current[field] = current[field][:240] + "小米17 128G"
    client = QueuedClient([[current], [member()]])
    with pytest.raises(IntegrationUnavailable, match="商品信息已变更或无法核实"):
        backend(client, shortlink=fake).product_link(["2001"], "viewer", expected_items=expected)
    assert not fake.mock_calls


@pytest.mark.parametrize("fields", [
    {"commodity_title": "小米17", "commodity_text": "256G"},
    {"commodity_title": "苹果17", "commodity_text": "128G"},
    {"commodity_title": "苹果17"}, {"commodity_text": "256G"},
])
def test_listing_digest_blocks_changed_or_missing_content_before_issuing_a_link(fields):
    fake = shortlink()
    expected = selection(listing_digest=listing_digest("苹果17", "256G"))
    client = QueuedClient([[{**seller(), **fields}]])
    with pytest.raises(IntegrationUnavailable, match="商品信息已变更或无法核实"):
        backend(client, shortlink=fake).product_link(["2001"], "viewer", expected_items=expected, collection_id="9")
    assert not fake.mock_calls


def test_partially_missing_digests_cannot_downgrade_a_collection_check():
    expected = selection(listing_digest=listing_digest("苹果17", "256G")) + selection(id="2002")
    with pytest.raises(IntegrationUnavailable, match="清单信息不完整"):
        backend(QueuedClient([])).verify_product_link(["2001", "2002"], expected_items=expected)


@pytest.mark.parametrize("updated", [{"commodity_state": None}, {"commodity_state": 0}, {"state": None},
                                     {"state": True}, {"seller_uid": None}, {"seller_uid": "200"},
                                     {"commodity_price": None}, {"commodity_price": "nan"},
                                     {"commodity_price": 280000.5}, {"commodity_price": 280001}])
def test_alliance_selection_requires_current_state_price_and_owner(updated):
    fake = shortlink()
    client = QueuedClient([[{**seller(), **updated}]])
    with pytest.raises(IntegrationUnavailable):
        backend(client, shortlink=fake).product_link(["2001"], "viewer", expected_items=selection())
    assert not fake.mock_calls


@pytest.mark.parametrize("listings", [[seller(), seller()], [seller(), seller(seller_uid="200")], [seller("9")]])
def test_alliance_selection_rejects_duplicate_or_unexpected_listings(listings):
    with pytest.raises(IntegrationUnavailable):
        backend(QueuedClient([listings])).verify_product_link(["2001"])


@pytest.mark.parametrize("members", [[], [member(group_id="")], [member(group_name="其他联盟群")],
                                      [member(group_id="moved")], [member(), member(group_id="another")]])
def test_alliance_selection_rejects_changed_inactive_or_ambiguous_group(members):
    fake = shortlink()
    client = QueuedClient([[seller()], members])
    with pytest.raises(IntegrationUnavailable):
        backend(client, shortlink=fake).product_link(["2001"], "viewer", expected_items=selection())
    assert not fake.mock_calls


def test_alliance_selection_allows_membership_in_another_group_only_after_publication():
    fake = shortlink()
    other = member(group_id="other", group_name="其他联盟群")
    with pytest.raises(IntegrationUnavailable):
        backend(QueuedClient([[seller()], [other, member()]]), shortlink=fake).product_link(
            ["2001"], "viewer", expected_items=selection())
    client = QueuedClient([[seller()], [{**other, "joined_time": "2026-01-03"}, member()]])
    backend(client, shortlink=fake).product_link(["2001"], "viewer", expected_items=selection())
    assert fake.collection_create.call_args.args == (member()["group_id"], ["2001"])
    with pytest.raises(IntegrationUnavailable, match="多个联盟群"):
        backend(QueuedClient([[seller()], [other, member()]]), shortlink=fake).product_link(["2001"], "viewer")
    assert fake.collection_create.call_count == 1


def test_other_active_membership_cannot_replace_one_sellers_qilin_membership():
    expected = selection() + selection(id="2002", seller_uid="101")
    client = QueuedClient([[seller(), seller("2002", "101")],
                           [member(), member("101", group_id="other", group_name="其他联盟群")]])
    with pytest.raises(IntegrationUnavailable):
        backend(client).verify_product_link(["2001", "2002"], expected_items=expected)


def test_generic_product_link_still_supports_other_alliance_groups():
    fake = shortlink()
    client = QueuedClient([[seller()], [member(group_name="其他联盟群")]])
    backend(client, shortlink=fake).product_link(["2001"], "viewer")
    assert "commodity_title" not in client.queries[0][0] and "commodity_text" not in client.queries[0][0]
    assert fake.collection_create.call_args.kwargs["name"].startswith("其他联盟群-")


def test_alliance_link_failure_resumes_collection_only_after_reverification():
    fake = shortlink()
    fake.collection_link.side_effect = [IntegrationUnavailable("timeout"), "#小程序://侠客汇/TEST"]
    client = QueuedClient([[seller()], [member()], [{**seller(), "commodity_state": 0}], [seller()], [member()]])
    supply = backend(client, shortlink=fake)
    saved = []
    request_key = "85715fd8-f2a1-432f-825b-89fb8f387476"
    with pytest.raises(IntegrationUnavailable, match="timeout"):
        supply.product_link(["2001"], "viewer", expected_items=selection(), on_created=saved.append,
                            request_key=request_key)
    assert saved == ["9"]
    assert fake.collection_create.call_args.kwargs["request_key"] == request_key
    with pytest.raises(IntegrationUnavailable, match="已下架"):
        supply.product_link(["2001"], "viewer", expected_items=selection(), collection_id=saved[0])
    assert fake.collection_link.call_count == 1
    link = supply.product_link(["2001"], "viewer", expected_items=selection(), collection_id=saved[0])
    assert link == "#小程序://侠客汇/TEST"
    assert fake.collection_create.call_count == 1
    assert fake.collection_link.call_args.args == ("9",)


def test_one_connection_per_live_check_without_reusing_results_across_checks():
    config = {"host": "offline.invalid", "port": 9030, "user": "test", "password": "test", "database": "fixture"}
    connect = MagicMock()
    connection = connect.return_value.__enter__.return_value
    cursor = connection.cursor.return_value.__enter__.return_value
    group = {**member(), "corp_id": "corp", "chat_id": "chat-" + member()["group_id"]}
    cursor.fetchall.side_effect = [[seller()], [group], [member()], [{**seller(), "commodity_state": 0}]]
    supply = backend(DorisClient(config, connect=connect), shortlink=shortlink())
    timings = {}
    assert supply.product_link(["2001"], "viewer", expected_items=selection(), timings=timings).endswith("/TEST")
    assert connect.call_count == 1 and cursor.execute.call_count == 3
    assert connect.return_value.__exit__.call_count == 1 and "connection_ms" in timings
    with pytest.raises(IntegrationUnavailable, match="已下架"):
        supply.verify_product_link(["2001"], expected_items=selection())
    assert connect.call_count == 2 and connect.return_value.__exit__.call_count == 2


def test_incomplete_collection_never_issues_link():
    fake = shortlink()
    fake.collection_create.return_value["selected_item_count"] = 0
    with pytest.raises(IntegrationUnavailable, match="数量"):
        backend(QueuedClient([[seller()], [member()]]), shortlink=fake).product_link(
            ["2001"], "viewer", expected_items=selection())
    assert not fake.collection_link.called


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
