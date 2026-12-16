"""Verify fixed sale replies and the purchase sources used for participation metrics."""
from datetime import datetime, timedelta

import pytest

from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.sale_configuration import DEFAULTS
from middle_platform.sale_copy import compose_sale, purchase_posts
from middle_platform.wecom_group_rules import BEIJING
from tests.test_group_posting_compliance import PostingHarness, PURCHASE, forbid_network


PHONE = {"commodity_id": 123, "seller_uid": 701, "commodity_title": "iPhone 15 Pro 256G"}


@pytest.fixture
def group(tmp_path):
    case = PostingHarness(tmp_path)
    case.recognizer.catalog = PhoneCatalog.from_file()
    case.start(reminders=False)
    return case


def test_source_purchase_is_bound_to_authorized_group_identity_and_day(group):
    plain = "求购 15 Pro 一台"
    group.recognizer.plans[plain] = [{"intent": "buy", "filters": {"model": "iPhone 15 Pro"}}]
    source = group.event(plain)
    group.ingest(source)
    group.ingest(source)
    group.run()
    sources = list(purchase_posts(group.service, group.route))
    assert len(sources) == 1 and sources[0][0] == source
    assert not list(purchase_posts(group.service, {**group.route, "binding_id": "other"}))
    assert not list(purchase_posts(group.service, {**group.route, "group_id": "R:elsewhere"}))
    day = datetime.fromtimestamp(source["occurred_at"], BEIJING).date()
    assert list(purchase_posts(group.service, group.route, day=day)) == sources
    assert not list(purchase_posts(group.service, group.route, day=day + timedelta(days=1)))


def test_count_original_posts_once_and_keep_completed_requests_in_history(group):
    originals = []
    for sender in ("buyer", "buyer", "buyer", "another-buyer"):
        original = group.event(PURCHASE, sender=sender)
        originals.append(original)
        group.ingest(original)
        group.ingest(original)
        group.run()
    for demand in group.store.list("demand"):
        group.store.put("demand", demand["id"], {**demand, "state": "completed", "completed_quantity": 1})
    purchases = list(purchase_posts(group.service, group.route))
    assert len(purchases) == 4
    assert {event["event_id"] for event, _ in purchases} == {e["event_id"] for e in originals}
    assert {demand["merchant_id"] for _, demand in purchases} == {"buyer", "another-buyer"}
    assert len({demand["id"] for _, demand in purchases}) == 2
    assert compose_sale(group.service, group.route, DEFAULTS, [PHONE], 3)["text"] == "已售"


def test_legacy_verified_batch_and_explicit_role(group):
    group.ingest(group.event(PURCHASE))
    group.run()
    batch, = group.store.list("batch")
    assert batch.pop("member_role") == "merchant"
    group.store.put("batch", batch["id"], batch)
    assert len(list(purchase_posts(group.service, group.route))) == 1
    for role in ("buyer", "employee", None, "assistant"):
        group.store.put("batch", batch["id"], {**batch, "member_role": role})
        assert bool(list(purchase_posts(group.service, group.route))) is (role == "buyer")


def test_missing_message_attribution_in_multi_message_batch_cannot_prove_purchase(group):
    group.ingest(group.event(PURCHASE))
    group.ingest(group.event("再看看"))
    group.run()
    assert not list(purchase_posts(group.service, group.route))


def test_only_the_explicit_source_in_a_batch_can_prove_purchase(group):
    other = group.event("在吗")
    source = group.event(PURCHASE)
    plan = {"intent": "buy", "filters": {"model": "iPhone 15 Pro"}, "source_message_ids": [source["event_id"]]}
    group.recognizer.plans[PURCHASE] = [plan]
    group.ingest(other)
    group.ingest(source)
    group.run()
    assert [event for event, _ in purchase_posts(group.service, group.route)] == [source]
    group.store.put(group.service.group_rules.decision_kind, source["event_id"], {
        "state": "unknown", "reason": "purchase_source_unverified"})
    assert not list(purchase_posts(group.service, group.route))


@pytest.mark.parametrize("source", ["employee", "role-unknown", "confirmed_duplicate", "recovery", "quote"])
def test_ineligible_sources_cannot_prove_active_purchase(group, source):
    event = group.event(PURCHASE, sender=source if source in ("employee", "role-unknown") else "buyer")
    if source == "confirmed_duplicate":
        event["content"]["wecom_posting"]["confirmed_duplicate_of_message_id"] = "earlier"
    elif source == "recovery":
        event["delivery_mode"] = "recovery"
    elif source == "quote":
        event["content"]["wecom_posting"] = {"quote_status": "linked", "quoted_message_id": "earlier", "reply_text": "1"}
    group.ingest(event)
    group.run()
    assert not list(purchase_posts(group.service, group.route))


@pytest.mark.parametrize("slots, prefix", [(1, ""), (3, "iPhone 15 Pro 256G ")])
@pytest.mark.parametrize("seconds, minutes, text, kind", [
    (30, 10, "发布商品后仅用30秒就卖出了", "fast"),
    (481, 10, "发布商品后仅用8分钟1秒就卖出了", "fast"),
    (600, 10, "发布商品后仅用10分钟就卖出了", "fast"),
    (601, 10, "已售", "normal"),
    (601, 15, "已售", "normal"),
    (300, 5, "发布商品后仅用5分钟就卖出了", "fast"),
    (301, 5, "已售", "normal"),
    (None, 10, "已售", "normal"),
    (0, 10, "已售", "normal"),
])
def test_elapsed_time_depends_on_the_payment_not_the_post_size(slots, prefix, seconds, minutes, text, kind):
    item = {**PHONE, "slot_count": slots, "elapsed_seconds": seconds}
    result = compose_sale(None, None, {**DEFAULTS, "fast_minutes": minutes}, [item], 3)
    assert result == {"text": prefix + text, "types": [kind], "ai": False}


@pytest.mark.parametrize("title, sku", [
    ("国行16pm 1T", "iPhone 16 Pro Max 1T"),
    ("iPhone 16 Pro 1TB Max 国行", "iPhone 16 Pro Max 1T"),
    ("国行 苹果 16 Pro Max 1024GB 💰5000", "iPhone 16 Pro Max 1024G"),
    ("国行 16 Pro", "iPhone 16 Pro"),
    ("红米 Note 15 Pro 8GB+256GB 蓝色 95新", "红米 Note 15 Pro 8G+256G"),
    ("iPhone 15 Pro 256G ￥3200 私密昵称", "iPhone 15 Pro 256G"),
    ("手机 苹果 iPhone 16 Pro Max 256G 深空黑", "iPhone 16 Pro Max 256G"),
    ("手机 苹果 iPhone 16 Pro 1TB Max 国行", "iPhone 16 Pro Max 1T"),
    ("手机 华为 华为 Mate 70 12G+512G 黑色", "华为 Mate 70 12G+512G"),
    ("华为mate70 12+512 黑色，保修到年底", "华为 Mate 70 12G+512G"),
    ("华为mate70 12+512 黑金，电池健康", "华为 Mate 70 12G+512G"),
    ("16promax白色256G电池90，成色好", "iPhone 16 Pro Max 256G"),
    ("平板 小米 小米 Pad 8 柔光版 11.2英寸 12G+256G 蓝色", "小米 Pad 8 柔光版 11.2英寸 12G+256G"),
    ("平板 苹果 iPad Pro (2024) 11.0英寸 256G 深空黑", "iPad Pro (2024) 11.0英寸 256G"),
])
def test_multiple_product_reply_exposes_only_verified_model_and_capacity(group, title, sku):
    item = {"slot_count": 2, "commodity_title": title, "buyer_id": "私密买家", "text": "小李出国行 16 PM 1T，5000 元"}
    result = compose_sale(group.service, group.route, DEFAULTS, [item], 6)
    assert result["text"] == f"{sku} 已售"


@pytest.mark.parametrize("title", [
    "", "昵称小李，3200 元", "国行 15 Pro 128G/256G", "手机 苹果 iPhone 15 Pro 256G/512",
    "平板 苹果 iPad Pro (2024) 11.0英寸 256G 或512", "平板 小米 小李自用机 11.2英寸 12G+256G 蓝色",
    "华为 Mate 70 Pro 12+512G", "华为 Mate 70 12+512 Pro，黑色",
])
def test_multiple_product_reply_never_uses_a_slot_number_for_an_unverified_sku(group, title):
    item = {"commodity_title": title, "slot_count": 3, "slot_index": 2}
    with pytest.raises(ValueError, match="缺少可核实的商品规格"):
        compose_sale(group.service, group.route, DEFAULTS, [item], 1)


def test_same_model_units_keep_independent_durations_even_with_matching_purchase(group):
    group.ingest(group.event(PURCHASE))
    group.run()
    items = [{**PHONE, "slot_count": 2, "slot_index": 1, "elapsed_seconds": 601},
             {**PHONE, "commodity_id": 124, "slot_count": 2, "slot_index": 2, "elapsed_seconds": 33}]
    for number in (3, 4):
        result = compose_sale(group.service, group.route, DEFAULTS, items, number)
        assert result == {"text": "iPhone 15 Pro 256G 已售\niPhone 15 Pro 256G 发布商品后仅用33秒就卖出了",
                          "types": ["fast"], "ai": False}
