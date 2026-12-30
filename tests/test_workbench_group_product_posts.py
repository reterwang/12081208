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


def test_managed_whitelist_admits_second_group_without_test_route_binding(tray):
    original = tray.route
    second = {**original, "group_id": "R:managed-second"}
    tray.start(enabled=True, reminders=False, wecom_group_mode="test",
               group_route_reader=lambda: [{"route": dict(original), "name": "Original group"},
                                           {"route": dict(second), "name": "Second group"}])
    whitelist = tray.service.group_whitelist
    snapshot = whitelist.snapshot()
    whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
                    "selections": [{"route": original, "category": "test"},
                                   {"route": second, "category": "test"}]}, "synthetic-admin")
    assert whitelist.epoch(second) is not None and whitelist.permit(second)
    assert tray.service.group_product_posts.test_route is None

    tray.clock.advance(2)
    event = offer(tray, group=second["group_id"], binding=second["binding_id"], account=second["account_id"])
    assert tray.ingest(event)["batch_id"]
    tray.run()
    admitted, = posts(tray)
    assert (admitted["group_id"], admitted["merchant_id"], admitted["state"]) == (
        second["group_id"], "seller", "candidate")


def test_managed_whitelist_still_rejects_unselected_or_original_route_posts(tray):
    original = tray.route
    second, unselected = ({**original, "group_id": group} for group in ("R:managed-second", "R:unselected"))
    tray.start(enabled=True, reminders=False, wecom_group_mode="test",
               group_route_reader=lambda: [{"route": dict(original), "name": "Original group"},
                                           {"route": dict(second), "name": "Second group"},
                                           {"route": dict(unselected), "name": "Unselected group"}])
    whitelist = tray.service.group_whitelist
    snapshot = whitelist.snapshot()
    whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
                    "selections": [{"route": original, "category": "test"},
                                   {"route": second, "category": "test"},
                                   {"route": unselected, "category": "off"}]}, "synthetic-admin")
    tray.clock.advance(2)
    for target in (unselected, {**second, "group_id": "R:unlisted"}):
        tray.ingest(offer(tray, f"unselected {target['group_id']}: " + TEXT,
                          group=target["group_id"], binding=target["binding_id"], account=target["account_id"]))
        tray.run()
    assert posts(tray) == []


def test_supply_maintenance_checks_group_membership_before_opening_write_transaction(tray, monkeypatch):
    tray.ingest(offer(tray))
    tray.run()
    tray.backend.supply_check = lambda post: {"status": "waiting_listing", "products": []}
    monkeypatch.setattr(type(tray.service.group_whitelist), "managed", property(lambda _self: True))

    def current_without_store_transaction(_post):
        assert getattr(tray.store._local, "connection", None) is None
        return True

    monkeypatch.setattr(tray.service.group_product_posts, "current", current_without_store_transaction)
    tray.service.group_product_posts.maintain()

    post, = tray.store.list("group_product_post")
    assert post["supply_check"]["status"] == "waiting_listing"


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
    tray.ingest(similar)
    tray.run()
    assert [post["message_id"] for post in posts(tray)] == [similar["message_id"], first["message_id"]]


def test_confirmed_repeat_before_original_never_enters_tray(tray):
    first = offer(tray)
    tray.clock.advance(1)
    repeat = offer(tray, "乱序重发：" + TEXT)
    repeat["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = first["message_id"]
    assert tray.ingest(repeat)["status"] == "accepted"
    tray.run()
    assert posts(tray) == []
    start(tray)
    assert tray.ingest(repeat)["status"] == "duplicate"
    tray.ingest(first)
    tray.run()
    original, = posts(tray)
    assert (original["message_id"], original["occurred_at"], original["text"]) == (first["message_id"], first["occurred_at"], TEXT)


def test_delayed_duplicate_target_must_match_seller_and_exact_channel(tray):
    other_seller = offer(tray, "另一个商家的原帖：" + TEXT, sender="another-seller")
    foreign = [offer(tray, f"其他接入 {label}：{TEXT}", **scope) for label, scope in (
        ("group", {"group": "R:other"}), ("binding", {"binding": "other"}), ("account", {"account": "other"}),
    )]
    tray.clock.advance(1)
    independent = offer(tray, "独立原帖：" + TEXT)
    independent["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = other_seller["message_id"]
    tray.ingest(independent)
    for target in foreign:
        pending = offer(tray, f"待核对来源 {target['message_id']}：{TEXT}")
        pending["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = target["message_id"]
        tray.ingest(pending)
        tray.ingest(target)
    tray.run()
    assert posts(tray) == []
    tray.ingest(other_seller)
    tray.run()
    assert {post["message_id"]: post["occurred_at"] for post in posts(tray)} == {
        item["message_id"]: item["occurred_at"] for item in (independent, other_seller)
    }


def test_multi_product_message_splits_into_one_candidate_per_link(tray):
    first = "https://short.example/phone-1"
    second = "https://short.example/phone-2"
    text = f"出售 iPhone 15 Pro 256G，2800 元 {first}\n\n出售 iPhone 16 Pro 512G，4500 元 {second}"
    event = tray.event(text, sender="seller")
    tray.recognizer.plans[text] = [{"intent": "sell", "filters": {"model": "iPhone 15 Pro"},
        "source_message_ids": [event["event_id"]], "source_links": [first, second],
        "product_ids": ["phone-1", "phone-2"]}]
    assert tray.ingest(event)["batch_id"]
    tray.run()
    admitted = sorted(posts(tray), key=lambda post: post["slot_index"])
    assert len(admitted) == 2
    assert [post["event_id"] for post in admitted] == [
        event["event_id"] + ":slot-1", event["event_id"] + ":slot-2"]
    assert [post["short_link"] for post in admitted] == [first, second]
    assert [post["product_ids"] for post in admitted] == [["phone-1"], ["phone-2"]]
    assert [post["source_event_id"] for post in admitted] == [event["event_id"]] * 2
    assert [post["slot_index"] for post in admitted] == [1, 2]
    assert all(post["state"] == "candidate" for post in admitted)
    assert [post["text"] for post in admitted] == [
        f"出售 iPhone 15 Pro 256G，2800 元 {first}",
        f"出售 iPhone 16 Pro 512G，4500 元 {second}",
    ]
    assert not tray.messenger.sends


def test_multi_product_split_keeps_per_slot_evidence_and_restart(tray):
    first = "https://short.example/phone-1"
    second = "https://short.example/phone-2"
    text = f"换电芯 13 {first}\n\n全原 14 {second}"
    event = tray.event(text, sender="seller")
    tray.recognizer.plans[text] = [{"intent": "sell",
        "source_message_ids": [event["event_id"]], "source_links": [first, second]}]
    assert tray.ingest(event)["status"] == "accepted"
    tray.run()
    admitted = posts(tray)
    assert len(admitted) == 2
    tray.clock.advance(2 * 86400)
    start(tray)
    assert posts(tray) == admitted


def test_message_without_link_is_one_whole_slot(tray):
    text = "出售 iPhone 15 Pro 256G，2800 元，无链接"
    event = tray.event(text, sender="seller")
    tray.recognizer.plans[text] = [{"intent": "sell",
        "source_message_ids": [event["event_id"]], "source_links": []}]
    assert tray.ingest(event)["batch_id"]
    tray.run()
    original, = posts(tray)
    assert original["event_id"] == event["event_id"]
    assert original["short_link"] == ""
    assert original["slot_index"] == 1 and original["slot_count"] == 1
    assert original["text"] == text


def test_ambiguous_product_count_goes_to_manual_review_not_silently_dropped(tray):
    text = f"两个商品 {LINK}"
    event = offer(tray, text)
    tray.recognizer.plans[text][0]["product_ids"] = ["phone-1", "phone-2"]
    assert tray.ingest(event)["batch_id"]
    tray.run()
    assert posts(tray) == []
    assert [issue["reason"] for issue in tray.state()["issues"]] == ["product_slot_parse_review"]
