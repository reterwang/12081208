"""Offline template fidelity, ownership and real trade-engine continuation."""
import copy

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.inbound import sandbox_product_reference
from middle_platform.sandbox_state import DEFAULT_PERMISSIONS, SandboxState
from middle_platform.store import TradeStore
from middle_platform.workbench_simulation import DEFAULT_PRODUCTS, DIRECTORY, SCENARIOS, LimitedRecognizer


@pytest.fixture
def store(tmp_path):
    return TradeStore(tmp_path / "trade.sqlite3", "template-test", clock=lambda: 1794970800.0)


def recognize(store, text, merchant="M01"):
    return LimitedRecognizer(store).recognize([{"message_id": "source-1", "text": text}], {"merchant_id": merchant})


def demand(store, identifier="demand-1", merchant="M01", model="iPhone 15 Pro", state="active"):
    return store.put("demand", identifier, {"merchant_id": merchant, "buyer_id": merchant, "state": state,
                                          "filters": {"model": model}, "quantity": 5})


def test_directory_and_scenarios_have_consistent_local_scope(tmp_path):
    state = SandboxState(tmp_path / "catalog", "fixtures", lambda: 1794970800.0)
    configured = state.configure({"products": copy.deepcopy(DEFAULT_PRODUCTS)})
    assert configured["synthetic"] is True
    assert configured["products"] == DEFAULT_PRODUCTS
    assert [account["id"] for account in DIRECTORY["accounts"]] == ["A01", "A02"]
    assert {merchant["id"]: merchant["groups"] for merchant in DIRECTORY["merchants"]} == DEFAULT_PERMISSIONS
    groups = {group["id"]: group for group in DIRECTORY["groups"]}
    assert {scenario["id"] for scenario in SCENARIOS} == {"overview", "matching", "changes", "review", "control", "empty"}
    for scenario in SCENARIOS:
        for step in scenario["steps"]:
            assert step["account_id"] == groups[step["group_id"]]["account_id"]
            assert step["sender_id"] in groups[step["group_id"]]["member_ids"]
    assert next(scenario for scenario in SCENARIOS if scenario["id"] == "empty")["steps"] == []


def test_buy_preserves_every_explicit_field_and_marks_rule_source(store):
    result = recognize(store, "求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台")
    assert result == {"intents": [{"intent": "buy", "filters": {"model": "iPhone 15 Pro", "capacity": "256G",
                      "color": "黑色", "condition": "靓机", "price_max": 3000}, "quantity": 5}],
                      "source": "simulation_rules", "synthetic": True}


def test_missing_optional_fields_are_not_invented(store):
    assert recognize(store, "求购16 Pro靓机")["intents"] == [{"intent": "buy", "filters": {"model": "16 Pro", "condition": "靓机"}}]


@pytest.mark.parametrize("text", [
    "那批机器改一下，能收就先收两台", "求购 iPhone 15 Pro 或 iPhone 16 Pro 5台",
    "求购 iPhone 15 Pro 不要黑色 5台", "求购 iPhone 15 Pro 黑色 白色 5台",
    "求购 iPhone 15 Pro 3000以内 2800以内 5台", "求购 iPhone 15 Pro 0台",
    "求购 iPhone 15 Pro 后帮我取消上次的求购", "求购 5台", "出货 iPhone 15 Pro 报价2900元 3台",
    "出货 iPhone 15 Pro http://example.local/goods/P01 http://example.local/goods/P03",
    "求购 iPhone 15 Pro 翻新机 3000以内 5台", "修改求购", "部分完成", "取消求购 2台",
])
def test_unsupported_or_ambiguous_input_requires_review(store, text):
    with pytest.raises(ValueError):
        recognize(store, text)
    assert store.list("demand") == []
    assert store.actions() == []


def test_seller_links_are_selected_from_original_evidence_by_business(store):
    result = recognize(store, "出货 iPhone 15 Pro 256G 黑色 靓机 报价2900元 6台 http://example.local/goods/P01", "M03")
    intent = result["intents"][0]
    assert intent["intent"] == "sell"
    assert intent["quoted_price"] == 2900
    assert intent["quantity"] == 6
    assert intent["filters"]["condition"] == "靓机"
    assert not {"product_ids", "source_links", "source_message_ids"}.intersection(intent)
    assert store.list("publication") == []


def test_relative_seller_reference_is_a_template_without_invented_provenance(store):
    assert recognize(store, "出货 iPhone 15 Pro 报价2900元 /goods/P01", "M03")["intents"] == [
        {"intent": "sell", "filters": {"model": "iPhone 15 Pro"}, "quoted_price": 2900}]


def test_continuation_selects_only_current_merchants_live_matter(store):
    demand(store, "other-owner", merchant="M02")
    demand(store, "ended", state="completed")
    demand(store, "current")
    assert recognize(store, "修改求购 2800以内 4台")["intents"] == [
        {"intent": "revise", "filters": {"price_max": 2800}, "quantity": 4, "demand_id": "current"}]
    assert recognize(store, "部分完成 2台")["intents"] == [{"intent": "partial", "quantity": 2, "demand_id": "current"}]
    assert recognize(store, "求购已完成")["intents"] == [{"intent": "complete", "demand_id": "current"}]
    assert recognize(store, "取消求购")["intents"] == [{"intent": "cancel", "demand_id": "current"}]
    with pytest.raises(ValueError):
        recognize(store, "取消求购 #other-owner")


def test_multiple_live_matters_require_an_id_or_explicit_existing_conditions(store):
    demand(store, "first")
    demand(store, "second", model="iPhone 16 Pro")
    with pytest.raises(ValueError):
        recognize(store, "修改求购 2800以内")
    with pytest.raises(ValueError):
        recognize(store, "取消求购")
    assert recognize(store, "修改求购 #first 2800以内")["intents"][0]["demand_id"] == "first"
    assert recognize(store, "取消求购 iPhone 16 Pro")["intents"][0]["demand_id"] == "second"


def test_seller_scope_is_not_inferred_from_another_merchants_publication(store):
    store.put("publication", "pub-1", {"merchant_id": "M03", "state": "linked", "filters": {}, "product_ids": ["P01"]})
    store.put("publication", "pub-2", {"merchant_id": "M04", "state": "linked", "filters": {}, "product_ids": ["P02"]})
    assert recognize(store, "售出 2台", "M03")["intents"] == [{"intent": "sold", "quantity": 2, "publication_id": "pub-1"}]
    assert recognize(store, "全部售完", "M03")["intents"] == [{"intent": "sold", "publication_id": "pub-1", "all_sold": True}]
    with pytest.raises(ValueError):
        recognize(store, "售出 #pub-2 2台", "M03")
    with pytest.raises(ValueError):
        recognize(store, "售出", "M03")


def test_unknown_message_invalidates_a_batch_instead_of_applying_a_partial_guess(store):
    with pytest.raises(ValueError):
        LimitedRecognizer(store).recognize([
            {"message_id": "first", "text": "求购 iPhone 15 Pro 5台"},
            {"message_id": "second", "text": "刚才的可能不是这个意思"},
        ], {"merchant_id": "M01"})
    assert store.list("demand") == []


def test_missing_identity_media_and_customer_service_are_not_guessed(store):
    recognizer = LimitedRecognizer(store)
    with pytest.raises(ValueError):
        recognizer.recognize([{"text": "求购 iPhone 15 Pro 5台"}], {})
    with pytest.raises(ValueError):
        recognizer.recognize([{"text": "求购 iPhone 15 Pro 5台", "media": [{"type": "image"}]}], {"merchant_id": "M01"})
    with pytest.raises(IntegrationUnavailable):
        recognizer.answer([{"text": "如何退款"}], {"merchant_id": "M01"})


def test_templates_continue_through_real_business_validation_and_synthetic_executors(store, tmp_path):
    clock = lambda: 1794970800.0
    sandbox = SandboxState(tmp_path / "sandbox", store.scope, clock)
    sandbox.configure({"products": copy.deepcopy(DEFAULT_PRODUCTS)})
    settings = Settings(scope=store.scope, batch_seconds=0, send_enabled=True, publication_links_required=True)
    service = TradeService(store, sandbox.backend, sandbox.messenger, LimitedRecognizer(store), settings, clock=clock)
    serial = 0

    def send(text, sender="M01"):
        nonlocal serial
        serial += 1
        service.ingest({"event_id": "event-" + str(serial), "scope": store.scope, "type": "wechat.message",
                        "conversation_id": "G01", "group_id": "G01", "sender_id": sender,
                        "occurred_at": clock(), "direction": "in", "content": {"text": text, "media": []}})
        service.run({"events": []})

    send("求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台")
    current = store.list("demand")[0]
    assert current["quantity"] == 5
    assert current["condition_version"] == 1
    source_link = sandbox_product_reference(store.scope, ["P01"])
    send("出货 iPhone 15 Pro 256G 黑色 靓机 报价2900元 6台 " + source_link, "M03")
    publication = store.list("publication")[0]
    assert publication["state"] == "linked"
    assert publication["source_links"] == [source_link]
    assert publication["sources"][0]["text"].endswith(source_link)
    send("修改求购 3100以内 4台")
    current = store.get("demand", current["id"])
    assert current["condition_version"] == 2
    assert current["filters"]["price_max"] == 3100
    send("部分完成 2台")
    assert store.get("demand", current["id"])["completed_quantity"] == 2
    send("售出 2台", "M03")
    assert sandbox.snapshot()["products"][0]["quantity"] == 4
    send("全部售完", "M03")
    assert sandbox.snapshot()["products"][0]["status"] == "sold"
    send("求购已完成")
    assert store.get("demand", current["id"])["state"] == "completed"
    send("这批不确定，帮我改一下")
    assert store.list("issue")
    assert all(operation["response"]["synthetic"] for operation in sandbox.snapshot()["operations"])
