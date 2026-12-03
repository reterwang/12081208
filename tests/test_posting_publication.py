import pytest

from middle_platform.posting_publication import PostingPublication


ROUTE = {"scope": "patrol-fixture", "account_id": "account", "binding_id": "binding", "group_id": "R:group"}
EVENT_ID = "scrm:wecom:publication-fixture"
PUBLICATION = "出售 iPhone 15 Pro 256G，一台 2800 元"
WEB_LINK = "https://share.example/phone"
MINI_LINK = "#小程序://示例店铺/fixture"
ALLOWED = ("allowed", "publication")
MISSING = ("violation", "publication_link_missing")
UNVERIFIED = ("review", "publication_link_unverified")


@pytest.fixture
def event():
    return {**ROUTE, "event_id": EVENT_ID, "content": {"media": []}}


def proof(route, event_id, links, status):
    return {"route": route, "event_id": event_id, "links": links, "status": status}


def test_clear_linkless_product_post_does_not_call_reader(event):
    def unused_reader(*args):
        pytest.fail("linkless posts must not need resolver evidence")

    assert PostingPublication(unused_reader).check(event, PUBLICATION) == MISSING


@pytest.mark.parametrize("status,expected", [
    ("verified_product_link", ALLOWED), ("no_product_link", MISSING), ("unknown", UNVERIFIED),
])
def test_link_verdict_requires_exact_source_bound_evidence(event, status, expected):
    def reader(route, event_id, links):
        assert (route, event_id, links) == (ROUTE, EVENT_ID, [MINI_LINK, WEB_LINK])
        return proof(route, event_id, links, status)

    text = f"{PUBLICATION} {MINI_LINK}，{WEB_LINK}。{MINI_LINK}"
    assert PostingPublication(reader).check(event, text) == expected


def test_reader_missing_or_failed_does_not_treat_unverified_link_as_missing(event):
    def unavailable_reader(*args):
        raise TimeoutError("fixture unavailable")

    text = f"{PUBLICATION} {WEB_LINK}"
    assert PostingPublication().check(event, text) == UNVERIFIED
    assert PostingPublication(unavailable_reader).check(event, text) == UNVERIFIED


@pytest.mark.parametrize("overrides", [
    {"route": {**ROUTE, "binding_id": "other-binding"}}, {"event_id": "other-event"},
    {"links": [WEB_LINK, MINI_LINK]}, {"links": [MINI_LINK]}, {"status": "verified"}, {"status": []},
])
def test_reader_cannot_verify_a_different_source_or_invalid_status(event, overrides):
    def reader(route, event_id, links):
        return {**proof(route, event_id, links, "verified_product_link"), **overrides}

    assert PostingPublication(reader).check(event, f"{PUBLICATION} {MINI_LINK} {WEB_LINK}") == UNVERIFIED


def test_reader_cannot_mutate_expected_echo(event):
    def reader(route, event_id, links):
        route["group_id"] = "R:other-group"
        links.append(MINI_LINK)
        return proof(route, event_id, links, "verified_product_link")

    assert PostingPublication(reader).check(event, f"{PUBLICATION} {WEB_LINK}") == UNVERIFIED


@pytest.mark.parametrize("marker", ["[小程序卡片]", "【卡片】", "weixin://", "https://", "share.example/phone"])
def test_unparsed_url_or_card_evidence_is_not_a_confirmed_missing_link(event, marker):
    assert PostingPublication().check(event, f"{PUBLICATION} {marker}") == UNVERIFIED


def test_confirmed_wrong_link_does_not_cover_an_unparsed_card(event):
    def reader(route, event_id, links):
        return proof(route, event_id, links, "no_product_link")

    assert PostingPublication(reader).check(event, f"{PUBLICATION} {WEB_LINK} [小程序卡片]") == UNVERIFIED


def test_incomplete_media_or_route_does_not_trigger_a_violation(event):
    publication = PostingPublication()
    assert publication.check({**event, "content": {"media": [{}]}}, PUBLICATION) == UNVERIFIED
    assert publication.check({**event, "binding_id": ""}, PUBLICATION) == UNVERIFIED
