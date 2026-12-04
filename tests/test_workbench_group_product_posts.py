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


def test_one_original_with_two_extracted_items_is_retained_for_visible_review(tray):
    event = offer(tray, "iPhone 15 Pro 报价3000 数量2台；iPhone 16 Pro 报价4000 数量3台 " + LINK)
    receipt = tray.ingest(event)
    batch = tray.store.get("batch", receipt["batch_id"])
    items = [{"intent_index": index, "source_message_ids": [event["event_id"]], "source_links": [LINK],
              "source_text": event["content"]["text"], "status": "recognized", "reasons": [],
              "raw_intent": {"intent": "sell", "item_text": text, "quoted_price": price, "quantity": quantity},
              "effective_intent": {"intent": "sell", "source_message_ids": [event["event_id"]], "source_links": [LINK]}}
             for index, text, price, quantity in ((0, "iPhone 15 Pro 报价3000 数量2台", 3000, 2),
                                                  (1, "iPhone 16 Pro 报价4000 数量3台", 4000, 3))]
    tray.store.put("batch", batch["id"], {**batch, "recognition": {"intents": [item["effective_intent"] for item in items],
        "seller_intake": {"status": "recognized", "model": "synthetic", "items": items, "reasons": []}}})
    tray.run()
    original, = posts(tray)
    assert original["message_id"] == event["message_id"] and original["seller_items"] == items
    assert original["seller_status"] == "needs_review"
    assert "multiple_products_need_review" in original["seller_reasons"]
    assert original["recommendation"]["state"] != "recommendable"
    service = tray.client.application.extensions["trade_service"]
    reads = []
    proof = lambda key: reads.append(key)
    assert service.group_product_posts.recheck(event["event_id"], reader=proof)["recommendation"]["state"] == "unknown"
    assert len(reads) == 1 and reads[0]["event_id"] == event["event_id"]
    current = tray.store.get("batch", batch["id"])
    assert current["state"] == "blocked" and current["seller_intake"]["status"] == "needs_review"
    assert any(issue["subject_id"] == batch["id"] and issue["reason"] == "seller_conditions_need_review"
               for issue in tray.state()["issues"])
    detail = service.detail("batch", batch["id"])
    assert detail["source_batches"][0]["seller_intake"]["collection_failures"][0]["reason"] == "multiple_products_need_review"
    assert not tray.state()["publications"] and not tray.backend.queries and not tray.messenger.sends
    service.decide("batch", batch["id"], {"decision": "resume", "expected_version": current["_version"],
                                          "reason": "重新检查来源仍不得把多件当一件"}, "operator")
    tray.run()
    assert tray.store.get("batch", batch["id"])["state"] == "blocked"
    assert len(posts(tray)) == 1 and posts(tray)[0]["recommendation"]["state"] == "unknown"
    claim = tray.event("1", sender="another-seller", quote_status="linked", quoted=event)
    tray.ingest(claim)
    tray.run()
    recommendation = posts(tray)[0]["recommendation"]
    assert recommendation["state"] == "excluded" and recommendation["product_id"] is None
    assert {"claim", "multiple_products_need_review"} <= set(recommendation["reasons"])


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
