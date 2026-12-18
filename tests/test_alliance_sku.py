import pytest

from middle_platform.alliance_sku import load_listing_specs


class QueuedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.queries = []

    def query(self, sql, params=()):
        self.queries.append((sql, params))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def listing(identifier="2001", seller="77", title="iPhone 15 256G"):
    return {"id": identifier, "seller_uid": seller, "title": title, "text": "unused", "state": 1}


def live(identifier="2001", seller="77", title="iPhone 15 256G", category=101):
    return {"info_id": identifier, "uid": seller, "title": title, "content": "ignored",
            "cate_grand_id": category}


def daily(identifier="2001", seller="77", **fields):
    return {"commodity_id": identifier, "seller_uid": seller, "brand_name": fields.get("brand", "Apple"),
            "model_name": fields.get("model", "iPhone 15"),
            "spec_capacity_name": fields.get("capacity", "12G+256G"),
            "spec_net_name": fields.get("network", "5G全网通"),
            "spec_color_name": fields.get("color", "黑色")}


def test_enrichment_uses_verified_live_identity_and_daily_hints():
    client = QueuedClient([[live()], [daily()]])
    assert load_listing_specs(client, [listing()]) == {
        "2001": {"category": "phone", "brand": "Apple", "model": "iPhone 15",
                 "capacity": "12G+256G", "color": "黑色", "network": "5G全网通"}}
    assert len(client.queries) == 2
    assert "info_id IN (%s)" in client.queries[0][0] and client.queries[0][1] == ("2001",)
    assert "DATE_SUB(CURDATE(), INTERVAL 1 DAY)" in client.queries[1][0]
    assert client.queries[1][1] == ("2001",)


def test_live_identity_checks_seller_and_title_and_maps_categories():
    client = QueuedClient([[live(seller="other"), live(title="changed"), live(category=100)],
                           []])
    result = load_listing_specs(client, [listing()])
    assert result == {"2001": {"category": "other"}}
    assert len(client.queries) == 2


def test_duplicate_conflicting_rows_and_categories_are_unknown():
    client = QueuedClient([[live(category=119), live(category=101)], [daily(), daily(model="iPhone 15 Pro")]])
    assert load_listing_specs(client, [listing()]) == {
        "2001": {"brand": "Apple", "capacity": "12G+256G", "color": "黑色", "network": "5G全网通"}}


@pytest.mark.parametrize("category,expected", [(119, "tablet"), (101, "phone"), (100, "other"), (None, None)])
def test_live_numeric_category_is_the_only_category_evidence(category, expected):
    client = QueuedClient([[live(category=category)], [daily()]])
    result = load_listing_specs(client, [listing()])
    assert result["2001"].get("category") == expected


def test_live_and_daily_numeric_identity_is_normalized_and_batched():
    records = [listing(str(index), title=f"item {index}") for index in range(501)]
    live_rows = [live(str(index), title=f"item {index}", category=119) for index in range(501)]
    daily_rows = [daily(str(index)) for index in range(501)]
    client = QueuedClient([live_rows[:500], live_rows[500:], daily_rows[:500], daily_rows[500:]])
    result = load_listing_specs(client, records)
    assert len(result) == 501
    assert result["500"]["category"] == "tablet"
    assert len(client.queries) == 4
    assert len(client.queries[0][1]) == 500 and len(client.queries[1][1]) == 1
    assert len(client.queries[2][1]) == 500 and len(client.queries[3][1]) == 1


def test_daily_failure_and_live_failure_degrade_to_empty():
    first = QueuedClient([[live(category=119)], RuntimeError("private failure")])
    assert load_listing_specs(first, [listing()]) == {"2001": {"category": "tablet"}}
    second = QueuedClient([RuntimeError("private failure")])
    assert load_listing_specs(second, [listing()]) == {}


def test_ambiguous_input_ids_are_skipped_and_empty_input_does_not_query():
    client = QueuedClient([])
    assert load_listing_specs(client, []) == {}
    assert load_listing_specs(client, [listing(), listing(seller="88")]) == {}
    assert client.queries == []
