"""Offline behavior of the Workbench's source-bound candidate tray."""

import pytest

from tests.test_group_posting_compliance import ACCOUNT, BINDING, GROUP, PostingHarness, forbid_network
from tests.test_trade_business import product


LINK = "https://short.example/phone"
TEXT = f"出售 iPhone 15 Pro 256G，原价 2800 元 {LINK}"


@pytest.fixture
def tray(tmp_path):
    harness = PostingHarness(tmp_path)
    start(harness)
    return harness


def start(harness, **overrides):
    harness.start(enabled=False, reminders=False, **{
        "posting_group_id": GROUP, "posting_binding_id": BINDING, "posting_account_id": ACCOUNT, **overrides,
    })


def offer(harness, text=TEXT, **source):
    event = harness.event(text, sender=source.pop("sender", "seller"), **source)
    harness.recognizer.plans[text] = [{"intent": "sell", "filters": {"model": "iPhone 15 Pro"},
        "source_message_ids": [event["event_id"]], "source_links": [LINK]}]
    return event


def posts(harness):
    return harness.state()["group_product_posts"]


def test_authorized_post_keeps_original_evidence_after_day_change_and_restart(tray):
    event = offer(tray)
    assert tray.ingest(event)["status"] == "accepted"
    assert tray.ingest(event)["status"] == "duplicate"
    tray.run()
    original, = posts(tray)
    for field in ("event_id", "message_id", "group_id", "sender_id", "occurred_at", "binding_id", "account_id"):
        assert original[field] == event[field]
    assert (original["text"], original["short_link"], original["merchant_id"]) == (TEXT, LINK, "seller")
    assert original["state"] == "candidate"
    assert not tray.state()["publications"]
    assert not tray.state()["posting_compliance"]["records"]
    assert not tray.backend.queries
    assert not tray.messenger.sends

    tray.clock.advance(2 * 86400)
    start(tray)
    assert posts(tray) == [original]
    start(tray, posting_binding_id="revoked-binding")
    assert posts(tray) == []
    start(tray, posting_group_id="R:another-authorized-group")
    assert posts(tray) == []


def test_only_same_group_with_stable_intake_and_verified_merchant_is_admitted(tray):
    tray.backend.products = [{**product(), "group_id": GROUP, "short_link": LINK}]
    assert posts(tray) == []
    for label, source in (
        ("other group", {"group": "R:other-group"}), ("other binding", {"binding": "other-binding"}),
        ("other account", {"account": "other-account"}), ("unknown identity", {"sender": "role-unknown"}),
        ("unapproved", {"sender": "unapproved"}), ("unstable event", {"event_id": "arbitrary"}),
        ("no native ID", {"message_id": ""}), ("quote", {"quote_status": "linked"}),
        ("no original time", {"occurred_at": 0}),
    ):
        tray.ingest(offer(tray, f"{label} {TEXT}", **source))
        tray.run()
    tray.ingest(offer(tray, "no original link"))
    tray.ingest(offer(tray, f"another link {TEXT} https://short.example/other"))
    tray.run()
    assert posts(tray) == []


def test_batch_keeps_separate_originals_and_rejects_ambiguous_product_mapping(tray):
    first = offer(tray)
    second = offer(tray, "另一个原帖：" + TEXT)
    repeated = offer(tray, "同一秒重发：" + TEXT)
    repeated["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = first["message_id"]
    ambiguous = offer(tray, "两个商品：" + TEXT)
    tray.recognizer.plans[ambiguous["content"]["text"]][0]["product_ids"] = ["phone-1", "phone-2"]
    batches = {tray.ingest(event)["batch_id"] for event in (first, second, repeated, ambiguous)}
    assert len(batches) == 1
    tray.run()
    assert {post["message_id"] for post in posts(tray)} == {first["message_id"], second["message_id"]}
    assert not tray.messenger.sends


def test_verified_repeat_is_not_a_new_post_but_similar_text_is_not_proof(tray):
    first = offer(tray)
    tray.ingest(first)
    tray.run()
    original, = posts(tray)

    repeat = offer(tray, "再次发布：" + TEXT)
    repeat["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = first["message_id"]
    tray.ingest(repeat)
    tray.run()
    assert posts(tray) == [original]

    similar = offer(tray, "补货：" + TEXT)
    similar["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = "unknown-message"
    tray.ingest(similar)
    tray.run()
    assert [post["message_id"] for post in posts(tray)] == [similar["message_id"], first["message_id"]]
