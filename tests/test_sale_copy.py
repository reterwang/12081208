"""Verify public sale claims against synthetic purchases and model responses."""
from unittest.mock import Mock

import pytest

from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.sale_configuration import DEFAULTS
from middle_platform.sale_copy import compose_sale, model_writer, purchase_posts
from tests.test_group_posting_compliance import PostingHarness, PURCHASE, forbid_network


PHONE = {"commodity_id": 123, "seller_uid": 701, "commodity_title": "iPhone 15 Pro 256G"}


@pytest.fixture
def group(tmp_path):
    case = PostingHarness(tmp_path)
    case.recognizer.catalog = PhoneCatalog.from_file()
    case.start(reminders=False)
    return case


def test_source_purchase_is_bound_to_authorized_group_identity_and_current_conditions(group):
    plain = "求购 15 Pro 一台"
    group.recognizer.plans[plain] = [{"intent": "buy", "filters": {"model": "iPhone 15 Pro"}}]
    source = group.event(plain)
    group.ingest(source)
    group.ingest(source)
    group.run()
    sources = list(purchase_posts(group.service, group.route))
    assert len(sources) == 1 and sources[0][0] == source
    demand = sources[0][1]
    assert not list(purchase_posts(group.service, {**group.route, "binding_id": "other"}))
    assert not list(purchase_posts(group.service, {**group.route, "group_id": "R:elsewhere"}))

    def restock(title):
        result = compose_sale(group.service, group.route, DEFAULTS, [{"commodity_title": title}], 1)
        return "今天有老板求过" in result["text"]

    assert restock("国行 15 Pro 128GB")
    assert not restock("国行 15 Pro Max 128GB")
    assert not restock("红米 Note 15 Pro 128G")
    filters = {"model": "15 Pro", "capacity": "256GB", "location": "国行"}
    group.store.put("demand", demand["id"], {**demand, "filters": filters})
    assert restock("iPhone 15 Pro 256G 国行")
    for title in ("iPhone 15 Pro 256G", "美版 15 Pro 256G", "国行 15 Pro 128G", "国行 15 Pro 128G/256G"):
        assert not restock(title)
    group.clock.advance(86400)
    assert not restock("iPhone 15 Pro 256G 国行")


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
    text = compose_sale(group.service, group.route, DEFAULTS, [PHONE], 1)["text"]
    assert "今天有老板求过这款" in text and "还在收" not in text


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


def test_alternative_models_and_explicit_specifications_must_all_match(group):
    group.ingest(group.event(PURCHASE))
    group.run()
    demand, = group.store.list("demand")
    conditions = {"model_options": [{"brand": "苹果", "model": "iPhone 15 Pro"},
                                    {"brand": "红米", "model": "红米 Note 15 Pro"}],
                  "memory": "8GB", "options": {"capacity": ["256G", "512G"]}}
    group.store.put("demand", demand["id"], {**demand, "filters": conditions})

    def matching(title):
        return "restock" in compose_sale(group.service, group.route, DEFAULTS, [{"commodity_title": title}], 4)["types"]

    assert matching("15 Pro 8GB+256GB") and matching("15 Pro 8+512G")
    for title in ("15 Pro 256G", "15 Pro 16+256G", "15 Pro 8+128G", "15 Pro Max 8+256G"):
        assert not matching(title)
    for key, value in (("original", True), ("price_max", 3000), ("color", "蓝色"), ("condition", "全新")):
        group.store.put("demand", demand["id"], {**demand, "filters": {**conditions, key: value}})
        assert not matching("15 Pro 8+256G")
    conditions.update(color="蓝色", condition="95新")
    group.store.put("demand", demand["id"], {**demand, "filters": conditions})
    assert matching("15 Pro 8+256G 蓝色 95新")
    assert not matching("15 Pro 8+256G 蓝色 99新")
    assert not matching("15 Pro 8+256G 黑色 95新")


def test_short_model_name_keeps_the_full_version_and_never_guesses_from_post_or_price(group):
    request = "收一台国行 16 PM 1T"
    filters = {"brand": "苹果", "model": "iPhone 16 Pro Max", "location": "国行", "capacity": "1T"}
    group.recognizer.plans[request] = [{"intent": "buy", "filters": filters}]
    group.ingest(group.event(request))
    group.run()

    def announce(title):
        item = {"commodity_title": title, "text": "小李出国行 16 PM 1T，5000 元"}
        return compose_sale(group.service, group.route, DEFAULTS, [item], 2)

    for title in ("国行16pm 1T", "iPhone 16 Pro 1TB Max 国行", "国行 苹果 16 Pro Max 1024GB 💰5000"):
        result = announce(title)
        assert "restock" in result["types"] and "16 PM" in result["text"]
        assert "小李" not in result["text"] and "5000" not in result["text"]
    for title in ("", "美版 16pm 1T", "国行 16 Pro 1T", "国行 16pm", "国行 16PM 512G"):
        assert "restock" not in announce(title)["types"]


def test_quick_threshold_and_purchase_take_precedence_over_restock(group):
    group.ingest(group.event(PURCHASE))
    group.run()
    items = [{**PHONE, "slot_count": 3, "slot_index": 1, "elapsed_seconds": 901},
             {"commodity_title": "iPhone 17 128G", "slot_count": 3, "slot_index": 3, "elapsed_seconds": 900}]
    purchase = compose_sale(group.service, group.route, DEFAULTS, items, 3)
    assert purchase["types"] == ["fast", "purchase"]
    assert "第3台 17 128G 发出来 15 分钟" in purchase["text"]
    assert "求购" in purchase["text"] and "求过" not in purchase["text"]
    restock = compose_sale(group.service, group.route, DEFAULTS, items, 4)
    assert "今天有老板求过第1台 15 Pro 256G" in restock["text"]
    assert "求购" not in restock["text"]
    assert compose_sale(group.service, group.route, DEFAULTS, items[:1], 4)["types"] == ["normal", "restock"]


def test_model_cannot_rewrite_facts_or_reveal_private_fields():
    endpoint = Mock()
    writer = model_writer(endpoint, "offline")
    items = [{"commodity_title": "iPhone 15 Pro 256G ￥3200 私密昵称", "buyer_id": "私密买家", "elapsed_seconds": 480}]
    fallback = compose_sale(None, None, DEFAULTS, items, 3)
    assert "8 分钟" in fallback["text"] and "恭喜老板" in fallback["text"]
    for suffix in ["私密买家", "售价3200", "又出了5台", "全群疯抢", "只用1分钟"]:
        endpoint.request.return_value = {"choices": [{"message": {"content": fallback["text"] + suffix}}]}
        assert compose_sale(None, None, DEFAULTS, items, 3, writer) == fallback
    request = endpoint.request.call_args.args[2]
    assert "3200" not in str(request) and "私密" not in str(request)
    variant = request["messages"][1]["content"].splitlines()[-1]
    endpoint.request.return_value = {"choices": [{"message": {"content": variant}}]}
    assert compose_sale(None, None, DEFAULTS, items, 3, writer) == {**fallback, "ai": True, "text": variant}
    rewrite = variant.replace("发出来", "发帖后").replace("就出了", "就卖出去了") + "🎉"
    endpoint.request.return_value = {"choices": [{"message": {"content": rewrite}}]}
    assert compose_sale(None, None, DEFAULTS, items, 3, writer) == {**fallback, "ai": True, "text": rewrite}
    for invalid in (rewrite.replace("8 分钟", "3 分钟"), rewrite.replace("256G", "512G"),
                    rewrite.replace("这台", "这三台"), rewrite + "👏", rewrite.replace("恭喜老板", "恭喜张总")):
        endpoint.request.return_value = {"choices": [{"message": {"content": invalid}}]}
        assert compose_sale(None, None, DEFAULTS, items, 3, writer) == fallback
    endpoint.request.return_value = {"choices": [{"message": {"content": rewrite}, "finish_reason": "length"}]}
    assert compose_sale(None, None, DEFAULTS, items, 3, writer) == fallback
    endpoint.request.side_effect = TimeoutError()
    assert compose_sale(None, None, DEFAULTS, items, 3, writer) == fallback
    disabled = {**DEFAULTS, **{key: False for key in DEFAULTS if key.endswith("_enabled")}}
    basic = compose_sale(None, None, disabled, items, 3)
    assert not basic["types"] and basic["text"] == "恭喜老板！这台 15 Pro 256G 成交了。"


def test_merged_same_model_points_to_exact_fast_slot_and_hides_unknown_title():
    items = [{**PHONE, "slot_count": 3, "slot_index": 1, "elapsed_seconds": 961},
             {**PHONE, "commodity_id": 124, "slot_count": 3, "slot_index": 2, "elapsed_seconds": 33},
             {"commodity_id": 125, "commodity_title": "昵称小李，3200 元", "slot_count": 3, "slot_index": 3}]
    result = compose_sale(None, None, DEFAULTS, items, 5)
    assert result["types"] == ["fast"]
    assert "成交了 3 台" in result["text"] and "第2台 15 Pro 256G 发出来 33 秒就出了" in result["text"]
    assert "第3台" in result["text"] and "3200" not in result["text"] and "小李" not in result["text"]
    assert compose_sale(None, None, DEFAULTS, items, 6)["types"] == ["fast", "purchase"]
    assert compose_sale(None, None, DEFAULTS, items, 9)["types"] == ["fast", "purchase"]


def test_repeated_model_is_grouped_only_for_a_fully_sold_post():
    items = [{**PHONE, "slot_count": 3, "slot_index": 1},
             {**PHONE, "commodity_id": 124, "slot_count": 3, "slot_index": 2},
             {"commodity_id": 125, "commodity_title": "16 PM 128G", "slot_count": 3, "slot_index": 3}]
    text = compose_sale(None, None, DEFAULTS, items, 1)["text"]
    assert "3 台，2 台 15 Pro 256G、1 台 16 PM 128G" in text
    partial = compose_sale(None, None, DEFAULTS, items[1:], 1)["text"]
    assert "第2台" in partial and "第3台" in partial and "第1台" not in partial
