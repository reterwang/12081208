import csv

import pytest

from tests.test_group_posting_compliance import ACCOUNT, BINDING, GROUP, PostingHarness, forbid_network
from tests.test_workbench_group_product_posts import LINK, offer, posts, start
from tests.test_workbench_wecom_group_rules import enable, purchase, records, run, settings, write


@pytest.fixture
def case(tmp_path):
    harness = PostingHarness(tmp_path)
    harness.inventory_file = tmp_path / "group-test-inventory.csv"
    harness.route = {"scope": harness.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    start(harness, send_enabled=False, group_test_inventory_file=str(harness.inventory_file))
    assert settings(harness)[0]["activation"] == {}
    assert settings(harness)[0]["inventory_source"] == "group-test-csv"
    enable(harness)
    return harness


def save_inventory(case, variants=(), **updates):
    row = {"short_link": LINK, "merchant_id": "seller", "product_id": "fixture-csv-phone", "model": "iPhone 15 Pro",
           "capacity": "256GB", "quantity": 1, "status": "available", "price": 2800, **updates}
    with case.inventory_file.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=row)
        writer.writeheader()
        writer.writerow(row)
        writer.writerows({**row, **variant} for variant in variants)


def test_csv_inventory_match_previews_exact_original_purchase_once(case):
    save_inventory(case)
    original = offer(case)
    assert case.ingest(original)["status"] == "accepted"
    assert case.ingest(original)["status"] == "duplicate"
    buy = purchase(case, "求购 iPhone 15 Pro 256G 一台")
    run(case, 299)
    assert records(case)[buy["event_id"]]["state"] == "waiting"
    run(case, 1)

    result = records(case)[buy["event_id"]]
    assert result["state"] == "matched"
    match, = result["matches"]
    assert (match["product_id"], match["message_id"], match["short_link"]) == ("fixture-csv-phone", original["message_id"], LINK)
    preview = result["reply_preview"]
    assert preview["sendable"] is False and "仅供演练" in preview["text"]
    assert preview["quote"] == {"event_id": buy["event_id"], "message_id": buy["message_id"],
                                "sender_id": buy["sender_id"], "text": buy["content"]["text"]}
    assert posts(case)[0]["recommendation"]["state"] == "recommendable"
    assert case.ingest(buy)["status"] == "duplicate"
    run(case, 60)
    assert records(case) == {buy["event_id"]: result}
    assert not case.backend.queries and not case.messenger.sends


def test_preview_uses_latest_three_different_products_with_matching_conditions(case):
    variants = [{"short_link": LINK + f"-{index}", "product_id": f"sample-{index}"} for index in range(1, 5)]
    variants[-1]["capacity"] = "512G"
    save_inventory(case, variants)
    case.ingest(offer(case))
    for variant in variants:
        case.clock.advance(1)
        link = variant["short_link"]
        text = "出售测试手机 " + link
        original = case.event(text, sender="seller")
        case.recognizer.plans[text] = [{"intent": "sell", "filters": {"model": "iPhone 15 Pro"},
            "source_links": [link], "source_message_ids": [original["event_id"]]}]
        case.ingest(original)
    buy = purchase(case)
    run(case, 300)
    result = records(case)[buy["event_id"]]
    assert [post["product_id"] for post in result["matches"]] == ["sample-3", "sample-2", "sample-1"]


def test_recent_valid_claim_excludes_product_even_through_another_post(case):
    save_inventory(case)
    original = offer(case)
    repeat = offer(case, "同商品的另一条原帖 " + LINK)
    for event in (original, repeat):
        case.ingest(event)
    buy = purchase(case)
    run(case, 299)
    claim = case.event("１", sender="claiming-buyer", quote_status="linked", quoted=original)
    case.ingest(claim)
    run(case, 1)

    result = records(case)[buy["event_id"]]
    assert result["state"] == "empty" and result["matches"] == []
    assert result["reply_preview"]["quote"]["message_id"] == buy["message_id"]
    assert "暂未查到" in result["reply_preview"]["text"]
    original_view = next(post for post in posts(case) if post["event_id"] == original["event_id"])
    assert original_view["recommendation"]["state"] == "excluded"
    assert original_view["first_sale"]["first"]["event_id"] == claim["event_id"]
    assert not case.messenger.sends


@pytest.mark.parametrize("status", ["off_shelf", "out_of_stock", "pending_shipment", "shipped"])
def test_csv_non_sellable_states_are_not_recommended_or_real_order_proof(case, status):
    save_inventory(case, status=status, quantity=0)
    case.ingest(offer(case))
    buy = purchase(case)
    run(case, 300)
    result = records(case)[buy["event_id"]]
    assert result["state"] == "empty"
    assert result["reply_preview"]["quote"]["message_id"] == buy["message_id"]
    product, = posts(case)
    assert product["first_sale"]["state"] != "confirmed"
    assert product["recommendation"]["coverage"]["data_domain"] == "sample"
    assert not case.messenger.sends


@pytest.mark.parametrize("scenario", ["missing_file", "different_link", "wrong_seller", "duplicate_row", "bad_csv",
                                      "missing_capacity", "unverified_claim"])
def test_unknown_inventory_or_claim_does_not_reply(case, scenario):
    if scenario != "missing_file":
        save_inventory(case, **{"different_link": {"short_link": LINK + "-another"}, "wrong_seller": {"merchant_id": "other"},
                                "missing_capacity": {"capacity": ""}}.get(scenario, {}))
    if scenario == "bad_csv":
        case.inventory_file.write_text('"unterminated', encoding="utf-8")
    elif scenario == "duplicate_row":
        content = case.inventory_file.read_text(encoding="utf-8-sig")
        case.inventory_file.write_text(content + content.splitlines()[1] + "\n", encoding="utf-8")
    case.ingest(offer(case))
    run(case, 31)
    if scenario == "unverified_claim":
        case.ingest(case.event("1", sender="claiming-buyer", quote_status="unresolved"))
    buy = purchase(case)
    run(case, 300)
    result = records(case)[buy["event_id"]]
    assert result["state"] == "unknown"
    assert "reply_preview" not in result and not case.messenger.sends and not case.backend.queries


def test_uncited_one_other_group_and_wrong_quote_do_not_exclude(case):
    save_inventory(case)
    original = offer(case)
    case.ingest(original)
    run(case, 31)
    for overrides in ({"quote_status": "none"}, {"quote_status": "linked", "quoted": original, "group": "R:other"},
                      {"quote_status": "linked", "quoted": {"message_id": "different-original"}}):
        case.ingest(case.event("1", sender="claiming-buyer", **overrides))
    buy = purchase(case)
    run(case, 300)
    assert records(case)[buy["event_id"]]["state"] == "matched"


def test_pending_product_intake_is_not_no_stock(case):
    save_inventory(case)
    buy = purchase(case)
    run(case, 299)
    case.ingest(offer(case))
    run(case, 1)
    result = records(case)[buy["event_id"]]
    assert (result["state"], result["reason"]) == ("unknown", "group_product_intake_pending")
    assert "reply_preview" not in result


def test_csv_is_not_group_inventory_without_an_original_and_cannot_cross_routes(case):
    save_inventory(case)
    other = {**case.route, "group_id": "R:unapproved"}
    assert write(case, "/activation", {"route": other, "rule": "purchase_lookup", "enabled": True}).status_code == 403
    case.ingest(offer(case, group=other["group_id"]))
    buy = purchase(case)
    run(case, 300)
    assert not posts(case)
    assert records(case)[buy["event_id"]]["state"] == "empty"


@pytest.mark.parametrize("source", [{"message_id": ""}, {"quote_status": "unresolved"}])
def test_unverified_purchase_source_cannot_be_used_as_quote(case, source):
    save_inventory(case)
    case.ingest(offer(case))
    buy = purchase(case, **source)
    run(case, 300)
    result = records(case)[buy["event_id"]]
    assert (result["state"], result["reason"]) == ("unknown", "purchase_source_unverified")
    assert "reply_preview" not in result and not case.backend.queries


def test_file_changes_apply_to_new_purchases_and_csv_records_do_not_leak_to_normal_mode(case):
    save_inventory(case)
    case.ingest(offer(case))
    buy = purchase(case)
    run(case, 300)
    assert records(case)[buy["event_id"]]["state"] == "matched"
    save_inventory(case, status="off_shelf", quantity=0)
    second = purchase(case, "稍后发出另一条求购")
    run(case, 300)
    assert records(case)[second["event_id"]]["state"] == "empty"
    start(case)
    assert records(case) == {}
    assert posts(case)[0]["recommendation"]["state"] == "unknown"


def test_csv_cannot_be_combined_with_outbound(case):
    with pytest.raises(ValueError, match="preview-only"):
        start(case, send_enabled=True, group_test_inventory_file=str(case.inventory_file))


@pytest.mark.parametrize("battery,original,expected", [(86, "true", "matched"), (69, "true", "empty"),
    (86, "false", "empty"), ("", "true", "unknown"), (86, "", "unknown")])
def test_csv_verified_condition_fields_are_required_for_purchase_results(case, battery, original, expected):
    save_inventory(case, battery_health=battery, original=original, color="白色", condition="小靓", location="国行")
    case.ingest(offer(case))
    buy = case.event("求购15 Pro 256白色 原机 电池70以上 靓/小靓 国行")
    case.recognizer.plans[buy["content"]["text"]] = [{"intent": "buy", "filters": {"model": "iPhone 15 Pro",
        "capacity": "256G", "color": "白色", "original": True, "battery_min": 70,
        "options": {"condition": ["靓", "小靓"]}, "location": "国行"}, "quantity": 1}]
    case.ingest(buy)
    run(case, 300)
    assert records(case)[buy["event_id"]]["state"] == expected
    if expected == "unknown":
        assert any(issue["reason"] == "matching_unavailable" for issue in case.store.list("issue"))
    assert not case.messenger.sends
