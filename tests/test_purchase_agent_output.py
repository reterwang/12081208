import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from middle_platform.agent_runtime import MAX_TOOL_RESULT_CHARS
from middle_platform.alliance_recall import REPLY_KIND, AllianceDemandRecall
from middle_platform.alliance_weiling import _receipt
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.purchase_agent import PurchaseAgent, _catalog_search, _structured_proofs, _tablet_variants
from middle_platform.server import configure_purchase_agent
from middle_platform.trade_knowledge import search_trade_knowledge
from middle_platform.wecom_group_outbound import WeComExecChannel, WeComGroupOutbound
from tests.test_agent_runtime import ScriptedEndpoint, tool_call
from tests.test_group_posting_compliance import forbid_network
from tests.test_purchase_turn_context import chat
from tests.test_trade_group_patrol import BUYER, ROUTE


REDUCED = "先给你看这 {count} 台，挂价 {prices}，详情在合集里。"


@pytest.mark.parametrize("bad_reply", [None, "已找到", "看这2台", "找到两台", "这台¥3300", "这台3300", "这台是512G", "卖家写的99新",
                                        "这台是华为 Mate X5 Pro", "白色这台挺合适", "挂价2750～2800",
                                        "电池98%", "充电9次", "看 https://example.invalid", "#小程序://伪造", "------",
                                        "有货我通知你", "请重新发一下", "给你最低价"])
def test_agent_reply_text_cannot_override_program_facts(chat, bad_reply):
    chat.doris.external("101", "华为 Mate X5 256G", price=280000, text="原价3300，充电98次，电池93%")
    agent = attach_agent(chat, sending=False)
    invalid = {"action": "recommend", "selected_item_ids": ["#1"]}
    if bad_reply is not None:
        invalid["reply"] = bad_reply
    result = preview(agent, "找华为X5，3300内", [
        tool_call("find_stock", {"brand": "华为", "models": ["Mate X5"]}),
        tool_call("submit_response", {**invalid, "reply": bad_reply})])
    assert result["action"] == "recommend" and result["reply"] == "这次找到 1 台，在架价 ¥2800，详情看下面合集。"
    assert not chat.post.called and not chat.channel.calls


def test_valid_structured_selection_at_step_limit_uses_program_copy(chat):
    chat.doris.external("101", "华为 Mate X6 256G")
    agent = attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "华为"}),
        tool_call("submit_response", decision(requirement("brand", "华为"), reply="这台 ¥1"))])
    agent.max_steps = 2
    demand = chat.process("找华为", [])
    record = chat.recall.record(demand["id"])
    assert record["state"] == "matched" and "¥2800" in record["text"]
    assert len(chat.channel.calls) == 1 and "¥2800" in chat.channel.calls[0]["text"]


def test_preselection_rejection_uses_only_agent_subset_copy_and_remaining_price(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G", price=280000)
    chat.doris.external("102", "iPhone 15 Pro Max 512G", price=310000, text="卖家标了99新")
    selection = decision(requirement("model", "iPhone 15 Pro"), ids=["101", "102"],
                         reply="有2台，2800～3100，贵的那台512G，卖家标了99新。",
                         reduced="现在能看的有{count}台，挂价{prices}。")
    agent = attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "苹果"}),
                                            tool_call("submit_response", selection)])
    demand = chat.process("找 15 Pro", [])
    record = chat.recall.record(demand["id"])
    assert set(record["agent"]["trace"]["tool_calls"][-1]["result"]["rejected_items"]) == {"102"}
    assert record["collection"]["item_ids"] == ["101"] and len(agent.endpoint.requests) == 2
    assert chat.channel.calls[0]["text"] == "这次找到 1 台，在架价 ¥2800，详情看下面合集。" + record["collection"]["link"]


def test_recommendation_copy_uses_program_facts_after_agent_selection(chat):
    chat.doris.external("101", "iPhone 18 Pro Max 512G", price=1085000, text="全原装99新，电池100，充电4次")
    chat.doris.external("102", "iPhone 18 Pro Max 256G", price=925000, text="纯原装98新，电池100%")
    chat.doris.external("103", "iPhone 18 Pro Max 512G", price=1085000, text="电池100，充电6次")
    agent = attach_agent(chat, sending=False)
    reply = "找到3台18 Pro Max，9250～10850。两台卖家标注98新、99新，另一台写明充电6次但没写成色，放一起给你参考。"
    result = preview(agent, "找18pro max 靓机", [
        tool_call("find_stock", {"brand": "苹果", "models": ["iPhone 18 Pro Max"], "condition": ["靓机"]}),
        tool_call("submit_response", {"action": "recommend", "reply": reply, "reduced_reply": REDUCED,
                                       "requirements": [requirement("model", "iPhone 18 Pro Max"),
                                                       requirement("condition", name="靓机", status="unverified")],
                                       "selected_item_ids": ["#1", "#2", "#3"]}),
    ])

    assert result["reply"] == "这次找到 3 台可参考的货源，成色或机况与需求有差异或尚未确认，在架价 ¥9250～¥10850，详情看下面合集。", result["trace"]
    assert result["similarity"] == ["condition"]
    assert [item["id"] for item in result["selected"]] == ["102", "101", "103"]
    assert not chat.channel.calls and not chat.post.called


def tablet_catalog(chat):
    records = [{"brand_id": "test", "brand": "苹果", "series": "Pro", "series_id": "series", "category": "tablet",
                "model_id": "tablet-" + size, "model": f"iPad Pro (2021) {size}英寸", "attributes": {}}
               for size in ("11.0", "12.9")]
    chat.pool.catalog = PhoneCatalog({"records": records}, "offline")
    return [{field: record[field] for field in ("brand", "category", "model")} for record in records]


@pytest.mark.parametrize("first_tool", ["find_stock", "search_device_catalog"])
def test_confirmed_tablet_sizes_and_complete_other_year_pages_allow_agent_no_match(chat, first_tool):
    variants = tablet_catalog(chat)
    for index in range(7):
        chat.doris.external(str(101 + index), "iPad Pro 2022款 11英寸 256G")
    agent = attach_agent(chat, sending=False)
    agent.max_steps = 10
    agent.company_parser = Mock()
    agent.company_parser.parse.return_value = []
    reply = "iPad Pro 2021（11英寸和12.9英寸）两款都查过了，群里目前没有在架同款。"
    query = {"models": ["iPad Pro 2021"]} if first_tool == "find_stock" else {"query": "iPad Pro 2021"}
    broad = {"brand": "苹果", "model": "iPad Pro", "category": "tablet"}
    result = preview(agent, "找 ipad 21pro", [
        tool_call(first_tool, {**query, "brand": "苹果", "category": "tablet"}),
        *(tool_call("search_inventory", variant) for variant in variants),
        tool_call("search_inventory", {**broad, "limit": 3}), tool_call("search_inventory", {**broad, "offset": 3}),
        tool_call("submit_response", {"action": "no_match", "reply": reply, "requirements": [], "selected_item_ids": []}),
    ])
    calls = result["trace"]["tool_calls"]
    first = calls[0]["result"]
    assert (first["groups"][0] if first_tool == "find_stock" else first)["variants"] == variants
    assert [call["result"]["shown"] for call in calls[1:5]] == [0, 0, 3, 4]
    assert result["action"] == "no_match", calls[-1]
    assert "2021" in result["reply"] and "11" in result["reply"] and "12.9" in result["reply"]
    assert not chat.channel.calls and not chat.post.called


@pytest.mark.parametrize("case", ["one_size", "filtered", "truncated", "truncated_declared", "incomplete", "in_stock", "unknown_year"])
def test_partial_tablet_coverage_cannot_claim_absence(chat, case, monkeypatch):
    variants = tablet_catalog(chat)
    if case in {"in_stock", "unknown_year"}:
        title = "iPad Pro 12.9英寸 2021款 128G" if case == "in_stock" else "iPad Pro 12.9英寸 128G"
        chat.doris.external("101", title)
    agent = attach_agent(chat, sending=False)
    if case == "incomplete":
        read_meta = agent._read_meta
        monkeypatch.setattr(agent, "_read_meta", lambda connection: {**read_meta(connection), "complete": False})
    if case == "filtered":
        variants[1].update(capacity="256G", allow_similar=False)
    missing = {"action": "no_match", "reply": "没有在架同款。", "selected_item_ids": []}
    if case == "truncated_declared":
        missing["requirements"] = [requirement("model", variants[0]["model"], status="missing")]
    result = preview(agent, "找 ipad 21pro", [
        tool_call("search_device_catalog", {"brand": "苹果", "query": "iPad Pro 2021", "category": "tablet",
                                            "limit": 1 if case.startswith("truncated") else 8}),
        *(tool_call("search_inventory", query) for query in variants[:1 if case == "one_size" else 2]),
        tool_call("submit_response", missing),
        tool_call("submit_response", {**missing, "action": "partial", "reply": "这款的尺寸还没查清。"})])
    calls = result["trace"]["tool_calls"]
    assert calls[-2]["result"].get("error") and result["action"] == "partial"
    if case in {"in_stock", "unknown_year"}:
        assert calls[2]["result"]["matching_rows"] == 1
    assert not chat.channel.calls and not chat.post.called

@pytest.mark.parametrize("change", ["fuzzy", "brand", "year", "family"])
def test_ambiguous_catalog_records_are_not_size_variants(chat, change):
    tablet_catalog(chat)
    lookup = _catalog_search(chat.pool.catalog, "iPad Pro 2021", "苹果", "tablet", 8)
    if change == "fuzzy":
        lookup["match_type"] = "fuzzy"
    elif change == "brand":
        lookup["candidates"][1]["brand"] = "其他品牌"
    else:
        wrong = "iPad Air (2021)" if change == "family" else "iPad Pro (2022)"
        lookup["candidates"][1]["model"] = wrong + " 12.9英寸"
    assert not _tablet_variants(lookup)


def requirement(field, *values, **extra):
    return {"field": field, "name": field, "values": list(values), "kind": "hard", "status": "satisfied",
            "evidence": [], **extra}


def decision(*requirements, ids=None, reply="这批在架的放在一起了，先给你参考。", reduced=REDUCED):
    return {"action": "recommend", "reply": reply, "reduced_reply": reduced, "reason": "已核对", "requirements": list(requirements),
            "selected_item_ids": ids or ["101"]}


def test_price_proof_uses_current_price_not_seller_numbers():
    budget = requirement("price", name="价格9000出头", price_min=9000, price_max=9300)
    rows = {"101": {"title": "iPhone 18 Pro Max", "raw_text": "原价9600", "price_fen": 915000}}
    assert _structured_proofs(budget, rows) == [{"item_id": "101", "source": "price", "quote": "9150"}]
    for price in (898000, 940000):
        rows["101"]["price_fen"] = price
        with pytest.raises(ValueError, match="不在预算"):
            _structured_proofs(budget, rows)


def test_model_alternatives_do_not_conflate_pro_and_pro_max():
    rows = {"101": {"title": "17pro 256 白色", "raw_text": "", "spec_model": "iPhone 17 Pro"},
            "102": {"title": "17pm 256 黑色", "raw_text": "", "spec_model": "iPhone 17 Pro Max"}}
    proof = _structured_proofs(requirement("model", "17Pro", "17ProMax"), rows)
    assert [item["quote"] for item in proof] == ["iPhone 17 Pro", "iPhone 17 Pro Max"]
    assert len(_structured_proofs(requirement("capacity", "256G"), rows)) == 2
    with pytest.raises(ValueError, match="102"):
        _structured_proofs(requirement("model", "17pro"), rows)
    with pytest.raises(ValueError, match="102"):
        _structured_proofs(requirement("color", "白色"), rows)


def test_model_proof_preserves_maker_and_version_for_same_name_devices():
    row = {"title": "小米 13 Pro 256G", "raw_text": "可换iPhone 13 Pro", "spec_category": "phone",
           "spec_brand": "小米", "spec_model": "13pro"}
    assert _structured_proofs(requirement("model", "小米 13 Pro"), {"101": row})[0]["quote"] == "13pro"
    for wrong in ("iPhone 13 Pro", "小米 13", "小米 13 Pro Max"):
        with pytest.raises(ValueError, match="101"):
            _structured_proofs(requirement("model", wrong), {"101": row})


def attach_agent(chat, *, sending=True, model_calls=None):
    chat.trade.settings = replace(chat.settings, purchase_agent_enabled=True, model_name="offline",
                                  send_enabled=sending, model_max_calls=8)
    agent = configure_purchase_agent(chat.trade)
    agent.endpoint = ScriptedEndpoint(model_calls or [])
    assert chat.pool.refresh()["available"]
    return agent


def preview(agent, text, calls):
    agent.endpoint = ScriptedEndpoint(calls)
    return agent.respond([{"message_id": "preview", "content": {"text": text}}],
                         {"route": ROUTE, "merchant_id": "buyer"}, source_event_id="preview")


def company_model(model="华为 Mate X8", model_id="1527242", brand="华为", brand_id="10532"):
    return {"category": "phone", "brand_id": brand_id, "brand": brand, "model_id": model_id, "model": model}


def test_batch_preserves_agent_price_matrix_and_uses_only_approved_inventory(chat):
    models = ["华为 Mate X5", "华为 Mate X6"]
    chat.doris.external("101", "华为 Mate X5 256G 蓝色", price=265000, text="外观干净，换过电池")
    chat.doris.external("102", "华为 Mate X6 512G 黑色", price=315000, text="明显划痕")
    chat.doris.external("103", "华为 Mate X6 512G 黑色", price=295000, seller="99")
    chat.doris.external("104", "华为 Mate X6 Pro 512G 黑色", price=295000)
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.side_effect = lambda text, timeout: [company_model(text, str(models.index(text) + 500))]
    request = {"brand": "华为", "models": models, "colors": ["蓝色", "黑色"], "capacities": ["256G", "512G"],
               "bids": [{"model": models[0], "capacity": "256G", "by_color": {"蓝色": 2600, "黑色": 2650}},
                        {"model": models[1], "capacity": "512G", "by_color": {"黑色": 3100, "蓝色": 3050}}],
               "condition": ["轻微磨损"]}
    result = preview(agent, "华为 X5 X6 蓝黑两色收价", [tool_call("find_stock", request),
        tool_call("submit_response", decision(ids=["#2", "#1", "#3", "103"], reply="这几台高于收价。",
                                               reduced="这 {count} 台挂价 {prices}，比收价高，先给你参考。"))])

    assert [item["id"] for item in result["selected"]] == ["102", "101"]
    assert agent.company_parser.parse.call_count == 2
    assert result["similarity"] == ["price", "condition"]
    assert result["reply"] == "这次找到 2 台可参考的货源，价格、成色或机况与需求有差异或尚未确认，在架价 ¥2650～¥3150，详情看下面合集。"
    prices = [term for term in result["requirements"] if term["field"] == "price"]
    assert [term["price_max"] for term in prices] == [2600, 2650, 3100, 3050]
    assert prices[2]["applies_to"] == {"models": [models[1]], "colors": ["黑色"], "capacities": ["512G"]}
    assert len(result["trace"]["steps"]) == 2
    assert not chat.channel.calls and not chat.post.called


@pytest.mark.parametrize("dimensions", [{}, {"colors": ["黑色", "蓝色"], "capacities": ["128G", "256G"]}])
def test_bid_dimensions_need_not_be_repeated_or_use_identical_units(chat, dimensions):
    chat.doris.external("101", "华为 Mate X5 256G 黑色", price=220000)
    agent = attach_agent(chat, sending=False)
    request = {"brand": "华为", "models": ["Mate X5"], **dimensions, "bids": [
        {"model": "Mate X5", "capacity": "128GB", "by_color": {"黑": 1700, "蓝": 1950}},
        {"model": "Mate X5", "capacity": "256", "by_color": {"黑": 2100, "蓝": 2400}}]}
    result = preview(agent, "X5 黑蓝分档收", [tool_call("find_stock", request),
        tool_call("submit_response", decision(ids=["#1"], reply="黑色这台挂价2200，高于预算。"))])
    prices = [item for item in result["requirements"] if item["field"] == "price"]
    assert [item["price_max"] for item in prices] == [1700, 1950, 2100, 2400]
    assert [item["price_max"] for item in prices if item["status"] == "missing"] == [2100]
    assert result["similarity"] == ["price"] and "价格与需求有差异" in result["reply"]


@pytest.mark.parametrize("remaining,similar", [(None, True), (21, True), (40, False)])
def test_batch_dates_can_downgrade_exact_claim_without_removing_the_item(chat, remaining, similar):
    today = datetime.fromtimestamp(chat.clock(), timezone(timedelta(hours=8))).date()
    text = "在保" if remaining is None else "保修至" + (today + timedelta(days=remaining)).strftime("%y.%m.%d")
    chat.doris.external("101", "华为 Mate X5 256G 黑色", text=text)
    agent = attach_agent(chat, sending=False)
    reply = "这台的保修没法按你的要求算，先给你参考。" if similar else "这台还剩40天保修。"
    result = preview(agent, "X5 保修40天以上", [
        tool_call("find_stock", {"brand": "华为", "models": ["Mate X5"], "warranty_days": 40}),
        tool_call("submit_response", {**decision(ids=["#1"], reply=reply), "verified": ["剩余保修≥40天"]})])

    assert [item["id"] for item in result["selected"]] == ["101"]
    assert bool(result["similarity"]) is similar
    assert ("可参考的货源" in result["reply"]) is similar
    assert result["trace"]["tool_calls"][0]["result"]["保修至少到"] == (today + timedelta(days=40)).isoformat()


@pytest.mark.parametrize("pricing", [
    {"bids": [["Mate X5", None, 1000, 2000, 3000]]},
    {"unbound_bids": "1000、2000、3000"},
    {"bids": [{"model": "Mate X5", "by_color": {"黑色": 1800}}, {"model": "Mate X5", "by_color": {"黑色": 2300}}]},
    {"bids": [{"model": "Mate X5", "by_color": {"红色": 2300}}]},
])
def test_unbound_price_tiers_never_block_or_claim_an_exact_price(chat, pricing):
    chat.doris.external("101", "华为 Mate X5 256G 黑色", text="靓机")
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "X5 黑蓝 成色分三档", [
        tool_call("find_stock", {"brand": "华为", "models": ["Mate X5"], "colors": ["黑色", "蓝色"], **pricing}),
        tool_call("submit_response", decision(ids=["#1"], reply="黑色这台有，具体收价没对上档，先看看。"))])
    assert result["action"] == "recommend" and result["similarity"] == ["other"]
    assert "其他条件与需求有差异" in result["reply"]
    assert not any(term["field"] == "price" for term in result["requirements"])
    assert len(result["trace"]["steps"]) == 2


@pytest.mark.parametrize("detail,similar", [("电池健康度93%", True), ("充电98次", True), ("电池98%", False), ("电池100%", False)])
def test_battery_fact_corrects_an_overclaim_without_hiding_the_similar_listing(chat, detail, similar):
    chat.doris.external("101", "华为 Mate X5 256G 蓝色", text=detail)
    agent = attach_agent(chat, sending=False)
    reply = f"卖家标了{detail}，先给你看看。"
    result = preview(agent, "找X5 电池98以上", [
        tool_call("find_stock", {"brand": "华为", "models": ["Mate X5"], "battery_health_min": 98}),
        tool_call("submit_response", {**decision(ids=["#1"], reply=reply), "verified": ["电池健康度≥98%"]})])
    assert [item["id"] for item in result["selected"]] == ["101"]
    assert bool(result["similarity"]) is similar
    assert ("可参考的货源" in result["reply"]) is similar
    assert result["requirements"][-1]["status"] == ("unverified" if similar else "satisfied")


@pytest.mark.parametrize("support,similar", [({}, True), ({"品相好": ["外观如新"]}, True),
                                           ({"品相好": ["外观如新", "成色佳"]}, False)])
def test_shared_semantic_support_only_changes_claim_not_selection(chat, support, similar):
    chat.doris.external("101", "华为 Mate X5 256G 黑色", price=240000, text="外观如新")
    chat.doris.external("102", "华为 Mate X5 512G 黑色", price=250000, text="成色佳")
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找品相好的华为X5", [
        tool_call("find_stock", {"brand": "华为", "models": ["Mate X5"], "condition": ["品相好"]}),
        tool_call("submit_response", {**decision(ids=["#2", "#1"], reply="卖家分别写了成色佳、外观如新，放一起给你看。"),
                                      "verified": ["品相好"], "support": support})])
    assert [item["id"] for item in result["selected"]] == ["102", "101"]
    assert bool(result["similarity"]) is similar
    assert ("成色或机况" in result["reply"]) is similar
    assert result["requirements"][-1]["status"] == ("unverified" if similar else "satisfied")
    assert not result["trace"]["tool_calls"][-1]["result"]["rejected_items"]


def test_compact_first_page_keeps_continuation_for_full_listings(chat, monkeypatch):
    for index in range(4):
        chat.doris.external(str(101 + index), "华为 Mate X5 256G", price=165000 + index * 100, text="简要描述" * 15)
    monkeypatch.setattr("middle_platform.purchase_agent.STOCK_CONTEXT_CHARS", 50)
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找华为X5", [
        tool_call("find_stock", {"brand": "华为", "models": ["Mate X5"]}),
        tool_call("search_inventory", {"brand": "华为", "model": "Mate X5", "offset": 1}),
        tool_call("submit_response", decision(ids=["#1", "page:2"], reply="找到4台，放一起给你看。"))])
    group = result["trace"]["tool_calls"][0]["result"]["groups"][0]
    assert group["next_offset"] == 1 and group["items"][0][-1] == "简要描述" * 15
    assert len(result["selected"]) == 4


def test_batch_warranty_uses_the_selected_item_not_a_different_listing_or_activation_date(chat):
    today = datetime.fromtimestamp(chat.clock(), timezone(timedelta(hours=8))).date()
    future = (today + timedelta(days=100)).isoformat()
    chat.doris.external("101", "华为 Mate X5 256G 黑色", text=f"激活日期{future}，保修未说明", price=210000)
    chat.doris.external("102", "华为 Mate X5 256G 白色", text=f"保修到{future}", price=212000)
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "X5 剩余保修60天以上", [
        tool_call("find_stock", {"brand": "华为", "models": ["Mate X5"], "warranty_days": 60}),
        tool_call("submit_response", {**decision(ids=["#1", "#2"]), "verified": ["剩余保修≥60天"]})])
    assert [item["id"] for item in result["selected"]] == ["102"]
    assert not result["similarity"]
    group = result["trace"]["tool_calls"][0]["result"]["groups"][0]
    assert group["本页剩余保修最长（仍须结合原文核实）"] == {"天数": 100, "短编号": ["#2"]}


def test_batch_keeps_order_and_all_selected_items_with_no_recommendation_count_cap(chat):
    for index in range(12):
        chat.doris.external(str(101 + index), "华为 Mate X5 256G", price=100000 + index * 100)
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找华为X5", [
        tool_call("find_stock", {"brand": "华为", "models": ["Mate X5"]}),
        tool_call("submit_response", decision(ids=[f"#{number}" for number in range(12, 0, -1)], reply="X5 有 12 台，放一起了。"))])
    assert len(result["selected"]) == 12 and "12 台" in result["reply"]
    output = result["trace"]["tool_calls"][-1]["result"]["result"]
    assert output["selected_item_ids"] == [item["id"] for item in result["selected"]]
    assert result["selected"][0]["id"] == "112"


def test_batch_keeps_original_details_for_brand_browse_and_shows_uncertainty(chat):
    chat.doris.external("101", "华为 Mate X5 256G 黑色", text="机器换电池，外观正常")
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "华为 充新" + "。" * 170, [
        tool_call("find_stock", {"brand": "华为", "condition": ["充新"]}),
        tool_call("submit_response", decision(ids=["#1"], reply="这台换过电池，卖家说外观正常，没写充新。"))])
    assert result["similarity"] == ["condition"] and "成色或机况" in result["reply"] and "同型号" not in result["reply"]
    assert result["trace"]["tool_calls"][0]["result"]["groups"][0]["items"][0][-1] == "机器换电池，外观正常"


@pytest.mark.parametrize("second_lookup", ["company", "local", "inventory"])
def test_shared_family_and_omitted_model_use_declared_alternatives_in_one_submission(chat, second_lookup):
    for identifier, model, price in [("101", "Mate X5", 230000), ("102", "Mate X6", 290000),
                                     ("103", "Mate X6 Pro", 250000), ("104", "Mate X5", 330000)]:
        chat.doris.external(identifier, f"华为 {model} 12G+256G", price=price, text="外观几乎没用过")
    chat.doris.external("105", "华为 Mate X6 12G+256G", seller="99")
    calls = [tool_call("parse_company_device", {"text": "华为 Mate X5", "brand": "华为"})]
    if second_lookup == "company":
        calls.append(tool_call("parse_company_device", {"text": "华为 Mate X6", "brand": "华为"}))
    elif second_lookup == "local":
        calls.append(tool_call("search_device_catalog", {"query": "Mate X6", "brand": "华为"}))
    choice = decision(requirement("brand", "华为"), requirement("model", "华为 Mate X5", "华为 Mate X6"),
                      requirement("price", price_max=3000), requirement("condition", name="品相好"),
                      ids=["102", "103", "104", "105", "101"])
    agent = attach_agent(chat, model_calls=[*calls, tool_call("search_inventory", {"brand": "华为"}),
                                            tool_call("submit_response", choice)])
    agent.company_parser = Mock()
    agent.company_parser.parse.side_effect = [[company_model("华为 Mate X5", "501")],
                                              [company_model("华为 Mate X6", "601")]]
    agent.max_steps = len(calls) + 3
    demand = chat.process("华为 Mate X5 和下一代都看，品相好的，三千封顶", [])
    record = chat.recall.record(demand["id"])
    trace = record["agent"]["trace"]["tool_calls"]
    assert all(call["result"]["resolution"]["status"] == "matched" for call in trace[:-2])
    assert [call["name"] for call in trace].count("submit_response") == 1
    assert set(trace[-1]["result"]["rejected_items"]) == {"103", "104", "105"}
    assert record["collection"]["item_ids"] == ["102", "101"]
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["102", "101"]
    assert len(chat.channel.calls) == 1 and "在架价 ¥2300～¥2900" in chat.channel.calls[0]["text"]


def test_declared_colors_and_semantic_conditions_do_not_require_merchant_or_glossary_keywords(chat):
    for identifier, color in [("101", "白色"), ("102", "银色"), ("103", "黑色")]:
        chat.doris.external(identifier, f"iPhone 15 Pro 256G {color}", text="国内专柜购入，出厂盒子线材说明书都在，没动过螺丝")
    agent = attach_agent(chat, sending=False)
    choice = decision(requirement("color", "白色", "银色"), requirement("other", name="全套国行"),
                      requirement("condition", name="全原"), ids=["page:1"])
    choice["requirements"][1].pop("evidence")
    result = preview(agent, "要浅色的国行全套，别来黑色，没修过的", [
        tool_call("search_inventory", {"brand": "苹果"}), tool_call("submit_response", choice)])
    assert [item["id"] for item in result["selected"]] == ["101", "102"]
    assert set(result["trace"]["tool_calls"][-1]["result"]["rejected_items"]) == {"103"}
    assert result["requirements"][1]["evidence"] == []
    assert not chat.channel.calls and not chat.post.called


def test_shared_brand_numeric_aliases_use_company_queries_not_literal_mentions(chat):
    for identifier, model in [("101", "小米 13"), ("102", "小米 14"), ("103", "小米 15"), ("104", "iPhone 14")]:
        chat.doris.external(identifier, f"{model} 256G")
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.side_effect = [[company_model(f"小米 {number}", str(number), "小米", "10531")]
                                              for number in (13, 14, 15)]
    calls = [tool_call("parse_company_device", {"text": text, "brand": "小米"}) for text in ("小米 13", "14", "小米15")]
    result = preview(agent, "小米十三、十四和十五，256的", [*calls, tool_call("search_inventory", {}),
                     tool_call("submit_response", decision(requirement("model", "小米 13", "小米 14", "小米 15"),
                                                          requirement("capacity", "256G"), ids=["page:1"]))])
    assert [device["model_id"] for device in result["confirmed_devices"]] == ["13", "14", "15"]
    assert [item["id"] for item in result["selected"]] == ["101", "102", "103"]
    assert set(result["trace"]["tool_calls"][-1]["result"]["rejected_items"]) == {"104"}
    assert not chat.post.called and not chat.channel.calls


def test_speculative_catalog_lookups_cannot_veto_or_describe_an_unrelated_selected_model(chat):
    chat.doris.external("101", "华为 Mate X6 256G")
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找荣耀 Pura 70 或者华为 Mate X6，256的", [
        tool_call("search_device_catalog", {"brand": "荣耀", "query": "Pura 70"}),
        tool_call("search_inventory", {"brand": "华为"}),
        tool_call("submit_response", decision(requirement("model", "华为 Pura 70", "华为 Mate X6")))])
    assert result["trace"]["tool_calls"][0]["result"]["resolution"]["status"] == "corrected"
    assert result["action"] == "recommend" and "我理解" not in result["reply"]
    assert [item["id"] for item in result["selected"]] == ["101"]


def test_model_scoped_budgets_colors_and_storage_keep_only_each_matching_combination(chat):
    for identifier, title, price in [
        ("101", "华为 Mate X5 12G+256G 白色", 190000), ("102", "华为 Mate X6 16G+512G 蓝色", 310000),
        ("103", "华为 Mate X5 12G+256G 白色", 260000), ("104", "华为 Mate X6 16G+256G 蓝色", 210000),
        ("105", "华为 Mate X5 12G+256G 蓝色", 170000), ("106", "华为 Mate X6 12G+512G 蓝色", 240000),
        ("107", "华为 Mate X6 16G+512G 蓝色", 360000), ("108", "华为 Mate X5 12G+256G 白色", 185000),
    ]:
        chat.doris.external(identifier, title, price=price)
    first, second = "华为 Mate X5", "华为 Mate X6"
    selection = decision(requirement("price", price_max=2000, applies_to_models=[first]),
                         requirement("price", price_max=3200, applies_to_models=["华为matex6"]),
                         requirement("color", "白色", applies_to_models=[first]),
                         requirement("color", "蓝色", applies_to_models=[second]),
                         requirement("capacity", "256G", applies_to_models=[first]),
                         requirement("capacity", "512G", applies_to_models=[second]),
                         requirement("memory", "16G", applies_to_models=[second]),
                         requirement("model", first, second),
                         ids=["102", "page:404", "101", "page:1", "102"])
    attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "华为"}),
                                    tool_call("submit_response", selection)])
    demand = chat.process("华为Mate X5白的256两千封顶，X6要蓝的16加512，三千二内", [])
    record = chat.recall.record(demand["id"])
    search, submit = record["agent"]["trace"]["tool_calls"]
    assert search["result"]["shown"] == 8
    assert set(submit["result"]["rejected_items"]) == {"103", "104", "105", "106", "107", "page:404"}
    assert record["collection"]["item_ids"] == ["102", "101", "108"]
    assert [proof["item_id"] for proof in record["agent"]["requirements"][1]["evidence"]] == ["102"]
    assert "在架价 ¥1850～¥3100" in chat.channel.calls[0]["text"]


def test_price_requirements_are_scoped_to_model_capacity_and_color(chat):
    listings = [
        ("101", "iPhone 15 Pro Max 256G 黑色", 510000),
        ("102", "iPhone 15 Pro Max 256G 蓝色", 500000),
        ("103", "iPhone 15 Pro Max 512G 黑色", 580000),
        ("104", "iPhone 15 Pro Max 512G 蓝色", 565000),
        ("105", "iPhone 15 Pro 256G 黑色", 410000),
        ("106", "iPhone 15 Pro 256G 蓝色", 400000),
        ("107", "iPhone 15 Pro 512G 黑色", 470000),
        ("108", "iPhone 15 Pro 512G 蓝色", 465000),
        ("109", "iPhone 15 256G 黑色", 310000),
    ]
    for identifier, title, price in listings:
        chat.doris.external(identifier, title, price=price)
    model_values = ["iPhone 15 Pro Max", "iPhone 15 Pro"]
    requirements = [requirement("model", *model_values)]
    targets = [
        (model_values[0], "256G", "黑色", 5100), (model_values[0], "256G", "蓝色", 5000),
        (model_values[0], "512G", "黑色", 5800), (model_values[0], "512G", "蓝色", 5650),
        (model_values[1], "256G", "黑色", 4100), (model_values[1], "256G", "蓝色", 4000),
        (model_values[1], "512G", "黑色", 4700), (model_values[1], "512G", "蓝色", 4650),
    ]
    requirements.extend(requirement("price", name=f"{model} {capacity} {color} 收价", price_max=price,
                                    applies_to={"models": [model], "capacities": [capacity], "colors": [color]})
                        for model, capacity, color, price in targets)
    selection = decision(*requirements, ids=[item[0] for item in listings])
    agent = attach_agent(chat, model_calls=[
        tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("submit_response", selection),
    ])
    demand = chat.process("收15系列黑/蓝，pm 256:5100/5000 512:5800/5650，pro 256:4100/4000 512:4700/4650", [])
    record = chat.recall.record(demand["id"])
    assert record["collection"]["item_ids"] == [item[0] for item in listings[:8]]
    price_requirements = [item for item in record["agent"]["requirements"] if item["field"] == "price"]
    assert len(price_requirements) == 8
    assert all(item["status"] == "satisfied" and len(item["evidence"]) == 1 for item in price_requirements)
    assert {proof["item_id"] for item in price_requirements for proof in item["evidence"]} == {item[0] for item in listings[:8]}


def test_higher_priced_same_model_is_sent_as_an_explicit_similar_recommendation(chat):
    chat.doris.external("101", "华为 Mate X8 16G+512G 白色", price=1520000, text="全套充新")
    chat.doris.external("102", "华为 Mate X8 16G+512G 黑色", price=1505000, text="全套")
    chat.doris.external("103", "华为 Mate X6 16G+512G 黑色", price=1200000, text="全套")
    choice = decision(requirement("brand", "华为"), requirement("model", "华为 Mate X8"),
                      requirement("price", price_max=14200), requirement("other", name="全套"), ids=["102", "101"],
                      reply="Mate X8 全套有 2 台，¥15050～¥15200，都高于预算，放一起给你参考。")
    attach_agent(chat, model_calls=[
        tool_call("search_inventory", {"brand": "华为", "model": "Mate X8", "price_max": 14200}),
        tool_call("submit_response", choice),
    ])
    demand = chat.process("收一套华为 Mate X8，预算14200", [])
    record = chat.recall.record(demand["id"])
    search, submit = record["agent"]["trace"]["tool_calls"]
    assert search["result"]["fallback"]["exact_rows"] == 0 and search["result"]["matching_rows"] == 2
    assert submit["result"]["accepted"] and record["agent"]["similarity"] == ["price"]
    assert record["agent"]["requirements"][2]["status"] == "missing"
    assert record["agent"]["requirements"][2]["price_max"] == 14200
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == record["collection"]["item_ids"] == ["102", "101"]
    text = chat.channel.calls[0]["text"]
    assert text == record["text"] + record["collection"]["link"]
    assert "价格与需求有差异" in text and "¥15050～¥15200" in text and "#小程序" in text
    assert "白色" not in text and "黑色" not in text


def test_similar_selection_keeps_the_agent_condition_judgment_and_original_color(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 蓝色", text="边框轻微使用痕迹，功能正常")
    chat.doris.external("102", "iPhone 15 Pro Max 256G 白色", text="全新")
    agent = attach_agent(chat, sending=False)
    choice = decision(requirement("model", "iPhone 15 Pro"), requirement("color", "白色", status="missing"),
                      requirement("condition", name="充新", status="partial"),
                      requirement("other", name="全套", status="unverified", allow_similar=True), ids=["page:1"],
                      reply="白色没找到，这台颜色是蓝色，成色方面卖家说边框有轻微使用痕迹，没写是不是全套。")
    result = preview(agent, "找15 Pro白色全套充新", [
        tool_call("search_inventory", {"model": "iPhone 15 Pro", "color": "白色"}),
        tool_call("submit_response", choice)])
    assert [item["id"] for item in result["selected"]] == ["101"]
    assert result["similarity"] == ["color", "condition", "other"]
    assert result["requirements"][1]["values"] == ["白色"]
    assert "颜色" in result["reply"] and "成色" in result["reply"] and "预算" not in result["reply"]
    assert not chat.channel.calls and not chat.post.called


@pytest.mark.parametrize("narrow_first", [True, False])
def test_same_model_fallback_reuses_a_reviewed_page_in_either_search_order(chat, narrow_first):
    chat.doris.external("101", "华为 Mate X6 256G 蓝色", price=360000)
    agent = attach_agent(chat, sending=False)
    agent._search_inventory = Mock(wraps=agent._search_inventory)
    broad = {"brand": "华为", "model": "Mate X6"}
    narrow = {**broad, "color": "白色"}
    first, second = (narrow, broad) if narrow_first else (broad, narrow)
    selection = decision(requirement("model", "Mate X6"), requirement("color", "白色"), ids=["page:1"])
    result = preview(agent, "华为 Mate X6 白色", [tool_call("search_inventory", first),
                                              tool_call("search_inventory", second),
                                              tool_call("submit_response", selection)])
    pages = [call["result"] for call in result["trace"]["tool_calls"][:2]]
    assert agent._search_inventory.call_count == 2
    assert pages[0]["page_ref"] == pages[1]["page_ref"] == "page:1" and "items" not in pages[1]
    assert result["similarity"] == ["color"] and [item["id"] for item in result["selected"]] == ["101"]


def test_explicit_ban_keeps_search_strict_without_retrieving_undesired_items(chat):
    chat.doris.external("101", "小米 13 256G 蓝色", price=220000)
    agent = attach_agent(chat, sending=False)
    filters = {"brand": "小米", "model": "13", "price_max": 2000, "allow_similar": False}
    response = {"action": "no_match", "selected_item_ids": [], "reply": "没找到符合预算的货源。",
                "requirements": [requirement("model", "小米 13"),
                                 requirement("price", price_max=2000, allow_similar=False, status="missing")]}
    result = preview(agent, "小米13 两千以内，超过这个价不要推", [tool_call("search_inventory", filters),
                                                              tool_call("submit_response", response)])
    page = result["trace"]["tool_calls"][0]["result"]
    assert page["matching_rows"] == 0 and "fallback" not in page and not page["items"]
    assert result["action"] == "no_match" and not result["selected"] and not result["similarity"]


@pytest.mark.parametrize("invalid", [requirement("price"), requirement("price", price_min=4000, price_max=2000),
                                     requirement("color"), requirement("capacity", "未知"),
                                     requirement("price", price_max=2000, allow_similar="false")])
def test_invalid_requirement_is_not_a_similar_match(chat, invalid):
    chat.doris.external("101", "华为 Mate X6 256G 蓝色", price=360000)
    agent = attach_agent(chat, sending=False)
    details = {}
    agent._get_items(["101"], details=details, group_id="eligible")
    with pytest.raises(ValueError, match="price|color|capacity|allow_similar"):
        agent._submit(decision(requirement("model", "Mate X6"), invalid), group=chat.recall._trade_group(ROUTE),
                      details=details, holder={})


def test_similar_selection_never_overrides_explicit_exclusions_or_unverified_evidence(chat):
    for identifier, title in [("101", "iPhone 15 Pro 白色"), ("102", "iPhone 15 Pro Max 白色"),
                              ("103", "iPhone 15 Pro 黑色"), ("104", "iPhone 15 Pro 白色")]:
        chat.doris.external(identifier, title, price=350000)
    agent = attach_agent(chat, sending=False)
    choice = decision(requirement("price", price_max=3000), requirement("model", "15pro", allow_similar=True),
                      requirement("color", "白色", allow_similar=False),
                      requirement("condition", status="partial", evidence=[{"item_id": "104", "quote": "没有任何划痕"}]),
                      ids=["page:1", "105"])
    result = preview(agent, "15pro 三千以内，充新，只要白的其他颜色不要", [
        tool_call("search_inventory", {"brand": "苹果"}), tool_call("submit_response", choice)])
    assert [item["id"] for item in result["selected"]] == ["101"]
    rejected = result["trace"]["tool_calls"][-1]["result"]["rejected_items"]
    assert "model" in rejected["102"] and "color" in rejected["103"]
    assert "引文不符" in rejected["104"] and "未读取" in rejected["105"]
    assert result["similarity"] == ["price", "condition"] and "颜色" not in result["reply"]


def test_same_model_shortfall_reports_actual_count_without_substituting_another_model(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色")
    chat.doris.external("102", "iPhone 15 Pro Max 256G 白色")
    agent = attach_agent(chat, sending=False)
    choice = decision(requirement("model", "15pro"), ids=["page:1"],
                      reduced="还有 {count} 台，挂价 {prices}，数量还没凑齐。")
    choice["buyer_minimum"] = {"quantity": 10, "quote": "要十台"}
    result = preview(agent, "15pro要十台", [tool_call("search_inventory", {"brand": "苹果"}),
                                         tool_call("submit_response", choice)])
    assert [item["id"] for item in result["selected"]] == ["101"]
    assert "1 台" in result["reply"] and "还差 9 台" in result["reply"] and "相似" not in result["reply"]


def test_program_reports_the_verified_shortfall_not_agent_text(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G")
    agent = attach_agent(chat, sending=False)
    selection = decision(requirement("model", "15pro"), reply="找到了1台，还差10台。")
    selection["buyer_minimum"] = {"quantity": 10, "quote": "要10台"}
    reply = "找到1台，还差9台，先看看这台。"
    result = preview(agent, "15pro要10台", [tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("submit_response", selection)])
    assert result["reply"] == "这次找到 1 台，离需要的数量还差 9 台，在架价 ¥2800，详情看下面合集。"
    assert result["buyer_minimum"] == 10


def test_exact_match_suppresses_similar_candidates_even_when_older_or_ranked_last(chat):
    chat.doris.external("101", "华为 Mate X6 256G 黑色", price=300000)
    chat.doris.external("102", "华为 Mate X6 256G 白色", price=350000)
    chat.doris.external("103", "华为 Mate X6 256G 白色", price=290000, created=str(int(chat.clock() - 4 * 86400)))
    agent = attach_agent(chat, sending=False)
    choice = decision(requirement("price", price_max=3000, status="partial"), requirement("color", "白色"),
                      requirement("model", "华为 Mate X6"), ids=["101", "102", "103"])
    result = preview(agent, "找白色Mate X6，3000以内", [tool_call("search_inventory", {"brand": "华为"}),
                                                       tool_call("submit_response", choice)])
    assert [item["id"] for item in result["selected"]] == ["103"]
    assert result["similarity"] == [] and "相似" not in result["reply"]
    assert result["requirements"][0]["status"] == "satisfied"
    assert "¥2900" in result["reply"] and "3500" not in result["reply"]


def test_similar_pages_keep_only_final_window_differences_and_truthful_price_direction(chat):
    for index, hours in enumerate([1, 2, 3, 30]):
        color = "白色" if hours < 24 else "黑色"
        chat.doris.external(str(101 + index), f"小米 13 256G {color}", price=180000 + 10000 * index,
                            created=str(int(chat.clock() - hours * 3600)))
    agent = attach_agent(chat, sending=False)
    filters = {"brand": "小米", "model": "13"}
    choice = decision(requirement("model", "小米 13"), requirement("price", price_min=2200),
                      requirement("color", "白色"), ids=["page:2", "page:1", "page:3"])
    result = preview(agent, "小米13白色，2200以上的", [
        tool_call("search_inventory", {**filters, "price_min": 2200, "color": "白色", "limit": 2}),
        tool_call("search_inventory", {**filters, "offset": 2}),
        tool_call("search_inventory", {**filters, "offset": 3}), tool_call("submit_response", choice)])
    assert [item["id"] for item in result["selected"]] == ["103", "101", "102"]
    assert result["publication"]["window_hours"] == 24 and result["similarity"] == ["price"]
    assert "颜色" not in result["reply"] and "高于预算" not in result["reply"] and "¥1800～¥2000" in result["reply"]
    assert all(proof["item_id"] != "104" for item in result["requirements"] for proof in item["evidence"])


def test_recent_inventory_of_one_model_cannot_hide_another_selected_model(chat):
    for index, hours in enumerate([1, 2, 3, 30, 31]):
        model = "iPhone 15 Pro" if index < 4 else "iPhone 16 Pro"
        chat.doris.external(str(101 + index), model, created=str(int(chat.clock() - hours * 3600)))
    agent = attach_agent(chat, sending=False)
    choice = decision(requirement("model", "15pro", "16pro"), ids=["105", "page:1", "104"])
    result = preview(agent, "找15pro和16pro", [tool_call("search_inventory", {"brand": "苹果"}),
                                             tool_call("search_inventory", {"brand": "苹果", "offset": 3}),
                                             tool_call("submit_response", choice)])
    assert [item["id"] for item in result["selected"]] == ["105", "101", "102", "103"]
    assert result["publication"]["extended_models"] == {"16pro": None}


def test_rapid_mentions_isolate_prompts_and_keep_earlier_unsent_request_retryable(chat):
    chat.doris.external("101", "华为 Mate X6 256G", price=310000)
    chat.doris.external("102", "苹果 iPhone 15 Pro 256G", price=280000)
    agent = attach_agent(chat, model_calls=[
        tool_call("search_inventory", {"brand": "华为"}),
        tool_call("submit_response", decision(requirement("model", "华为 Mate X6"))),
        tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("submit_response", decision(requirement("model", "iPhone 15 Pro"), ids=["102"]))])
    agent.respond = Mock(wraps=agent.respond)
    chat.post.side_effect = [IntegrationUnavailable("offline"), {"collectionId": "1012"},
                             {"link": "#小程序://侠客汇/B"}, {"collectionId": "1011"}, {"link": "#小程序://侠客汇/A"}]
    first = chat.trade.ingest(chat.event("@侠客联盟-AI小助手 求购华为 Mate X6", sender=BUYER))
    extra = chat.trade.ingest(chat.event("只要黑色", sender=BUYER))
    second = chat.trade.ingest(chat.event("@侠客联盟-AI小助手 找苹果 15 Pro", sender=BUYER))
    assert first["quiet_at"] == second["quiet_at"] == chat.clock()
    assert len({row["batch_id"] for row in (first, extra, second)}) == 3
    for receipt in (first, second):
        chat.trade._process_batch(chat.store.get("batch", receipt["batch_id"]))
    assert len(chat.channel.calls) == 1
    prompts = [[entry["content"] for entry in request["messages"] if entry["role"] == "user"]
               for request in agent.endpoint.requests[::2]]
    assert len(prompts) == 2 and all(len(prompt) == 1 and "只要黑色" not in prompt[0] for prompt in prompts)
    assert "求购华为 Mate X6" not in prompts[1][0]
    chat.clock.advance(3)
    assert len(list(chat.recall._due_demands(None, {ROUTE["group_id"]: ROUTE}))) == 1
    assert chat.recall.send_due() == 1 and not chat.recall.send_due()
    assert [(action["quote"]["event_id"], action["text"][-1]) for action in chat.channel.calls] == [
        (second["event_id"], "B"), (first["event_id"], "A")]
    dialog = chat.store.list("wecom_purchase_dialog")
    assert len(dialog) == 1
    assert dialog[0]["_version"] == 2
    contexts = [call.args[1] for call in agent.respond.call_args_list]
    assert {context["dialog_id"] for context in contexts} == {dialog[0]["id"]}
    assert len({context["session_id"] for context in contexts}) == 2


@pytest.mark.parametrize("change", ["refresh", "mirror", "live", "both", "group"])
def test_agent_refresh_revalidates_original_selection_and_reprices_only_survivors(chat, change):
    for index in range(3):
        chat.doris.external(str(101 + index), "华为 Mate X6 256G", price=300000 + index * 10000)
    original = "这 3 台 Mate X6 挂价 ¥3000～¥3200，放一起了。"
    agent = attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "华为"}),
        tool_call("submit_response", decision(requirement("model", "华为 Mate X6"), ids=["103", "102", "101"], reply=original))])
    respond = agent.respond

    def refresh_during_handoff(*args, **kwargs):
        result = respond(*args, **kwargs)
        chat.clock.advance(1)
        assert chat.pool.refresh()["available"]
        if change in ("mirror", "both"):
            with chat.pool._connect() as connection:
                connection.execute("UPDATE items SET price_fen=1 WHERE commodity_id='103'")
        if change in ("live", "both"):
            from middle_platform.doris_supply import EXTERNAL_VIEW
            chat.doris.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_state=0 WHERE commodity_id='101'")
        if change == "group":
            result["candidates"][0]["seller_group_binding"] = "changed"
        return result

    agent.respond = refresh_during_handoff
    demand = chat.process("找华为 Mate X6", [])
    expected = {"refresh": ["103", "102", "101"], "mirror": ["102", "101"], "live": ["103", "102"],
                "both": ["102"], "group": ["102", "101"]}[change]
    record = chat.recall.record(demand["id"])
    assert record["collection"]["item_ids"] == expected
    assert [item["id"] for item in record["recommendation"]["selected"]] == expected
    assert record["stats"]["selected"] == len(expected)
    assert {proof["item_id"] for entry in record["agent"]["requirements"] for proof in entry["evidence"]} == set(expected)
    action, = chat.channel.calls
    assert f"{len(expected)} 台" in action["text"] and action["text"] == record["text"] + record["collection"]["link"]
    assert ("¥3200" in action["text"]) == ("103" in expected)
    assert ("¥3000" in action["text"]) == ("101" in expected)
    assert record["text"].startswith(f"这次找到 {len(expected)} 台")
    assert len(agent.endpoint.requests) == 2
    assert not chat.recall.send_due()


@pytest.mark.parametrize("remove_all", [False, True])
def test_agent_last_check_discards_stale_body_and_link_before_quote(chat, remove_all):
    chat.doris.external("101", "华为 Mate X6 256G", price=265000, text="卖家标注99新")
    chat.doris.external("102", "华为 Mate X6 256G", price=280000)
    selected = decision(requirement("model", "华为 Mate X6"), ids=["101", "102"],
                        reply="这2台挂价2650～2800，便宜那台卖家标了99新。",
                        reduced="刚又看了下，还能看 {count} 台，挂价 {prices}。")
    chat.post.side_effect = [{"collectionId": "812"}, {"link": "#小程序://侠客汇/OLD"},
                             {"collectionId": "813"}, {"link": "#小程序://侠客汇/NEW"}]
    transport = Mock(return_value={"code": 200})

    def check_client(route):
        if chat.post.call_count == 2:
            with chat.pool._connect() as connection:
                connection.execute("UPDATE items SET onsale_state=0 WHERE commodity_id='101' OR ?", (remove_all,))
        return 7

    chat.recall.outbound.channel = WeComExecChannel(
        transport=transport, client_for=check_client, receipt_check=_receipt, roster_reader=chat.channel.roster,
        merchant_for=lambda route, member: "business-" + member)
    chat.recall = chat.trade.alliance_recall = AllianceDemandRecall(chat.trade, chat.pool, outbound=chat.recall.outbound)
    agent = attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "华为"}),
                                            tool_call("submit_response", selected)])
    demand = chat.process("找华为 Mate X6", [])
    receipt = chat.store.get(REPLY_KIND, demand["id"])
    assert not chat.recall.send_due() and len(agent.endpoint.requests) == 2
    if remove_all:
        assert not transport.called and not receipt["retryable"] and chat.post.call_count == 2
    else:
        first, second = [call.args[1] for call in chat.post.call_args_list if call.args[0] == "/collection/save"]
        assert first["requestKey"] != second["requestKey"] and second["selection"]["itemIds"] == ["102"]
        assert receipt["attempts"] == 2 and transport.call_count == 1
        assert transport.call_args.args[2]["text"] == "这次找到 1 台，在架价 ¥2800，详情看下面合集。#小程序://侠客汇/NEW"


@pytest.mark.parametrize("invalid", [None, "原来2台，现有{count}台，{prices}", "{count}台都是全新，{prices}",
                                     "{count}台，{prices} #小程序://伪造", "{count}台，{prices}，请重新发一下"])
def test_program_builds_safe_subset_copy_after_multi_item_handoff(chat, invalid):
    for identifier in ("101", "102"):
        chat.doris.external(identifier, "华为 Mate X6 256G", price=260000)
    first = decision(requirement("brand", "华为"), ids=["page:1"], reply="找到2台，都是2600元。", reduced=invalid)
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找华为", [tool_call("search_inventory", {"brand": "华为"}),
        tool_call("submit_response", first)])
    assert result["reply"] == "这次找到 2 台，在架价 ¥2600，详情看下面合集。"
    assert "reduced_reply" not in result
    assert not chat.channel.calls and not chat.post.called


def test_agent_link_failure_exhausts_retry_without_program_written_quote(chat):
    chat.doris.external("101", "华为 Mate X6 256G")
    attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "华为"}),
                                    tool_call("submit_response", decision(requirement("brand", "华为")))])
    chat.post.side_effect = IntegrationUnavailable("offline")
    demand = chat.process("找华为", [])
    for delay in [3, 10]:
        chat.clock.advance(delay)
        assert chat.recall.send_due() == 1
    receipt = chat.store.get(REPLY_KIND, demand["id"])
    assert receipt["retry_exhausted"] and receipt["attempts"] == 3 and not receipt["retryable"]
    assert not chat.channel.calls and not chat.recall.send_due()


@pytest.mark.parametrize("remove", ["101", "102"])
def test_filtered_collection_mentions_only_retained_corrections_and_actual_quantity(chat, remove):
    chat.doris.external("101", "华为 Pura 70 256G", price=320000)
    chat.doris.external("102", "华为 Mate X6 256G", price=290000)
    choice = decision(requirement("model", "华为 Pura 70", "华为 Mate X6"), ids=["101", "102"],
                      reply="按华为 Pura 70 和 Mate X6 找了2台，给你看看。",
                      reduced="先给你看这 {count} 台{corrected}，挂价 {prices}，数量还没凑齐。")
    choice["buyer_minimum"] = {"quantity": 2, "quote": "至少两台"}
    agent = attach_agent(chat, model_calls=[
        tool_call("search_device_catalog", {"brand": "荣耀", "query": "Pura 70"}),
        tool_call("search_inventory", {"brand": "华为"}), tool_call("submit_response", choice)])
    original = agent.respond

    def delist(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result["reply"].startswith("按 华为 Pura 70 查找，这次找到 2 台")
        with chat.pool._connect() as connection:
            connection.execute("UPDATE items SET onsale_state=0 WHERE commodity_id=?", (remove,))
        return result

    agent.respond = delist
    demand = chat.process("求购荣耀 Pura 70、华为 Mate X6，至少两台", [])
    action, = chat.channel.calls
    assert ("华为 Pura 70" in action["text"]) == (remove != "101")
    assert "1 台" in action["text"] and "还差 1 台" in action["text"]
    assert remove not in chat.recall.record(demand["id"])["collection"]["item_ids"]


def test_incomplete_mirror_cannot_identify_a_missing_item_for_removal(chat):
    for identifier in ["101", "102"]:
        chat.doris.external(identifier, "华为 Mate X6 256G")
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "华为 Mate X6", [tool_call("search_inventory", {"brand": "华为"}),
        tool_call("submit_response", decision(requirement("model", "华为 Mate X6"), ids=["101", "102"]))])
    with chat.pool._connect() as connection:
        connection.execute("UPDATE meta SET value='0' WHERE key='complete'")
        connection.execute("DELETE FROM items WHERE commodity_id='101'")
    with pytest.raises(IntegrationUnavailable, match="snapshot incomplete"):
        chat.recall._verify_agent_items(result["candidates"], result["trade_group"], result["observed_at"])


@pytest.mark.parametrize("change", ["receipt", "conditions", "pause"])
def test_previous_receipt_does_not_invalidate_a_new_agent_turn_but_demand_edits_do(chat, change):
    chat.doris.external("101", "华为 Mate X6 256G", price=310000)
    calls = [tool_call("search_inventory", {"brand": "华为"}),
             tool_call("submit_response", decision(requirement("model", "华为 Mate X6")))]
    agent = attach_agent(chat, sending=False, model_calls=calls * 2)
    previous = chat.process("找华为Mate X6", [])
    previous_key = chat.batch["purchase_guard"]["reply_key"]
    original = agent.respond

    def update_during_lookup(*args, **kwargs):
        result = original(*args, **kwargs)
        if change == "receipt":
            chat.store.put(WeComGroupOutbound.kind, previous_key, {"status": "unknown", "steps": {"quote": "unknown"}})
        else:
            edit = {"filters": {"price_max": 2000}} if change == "conditions" else {"human_paused": True}
            chat.store.put("demand", previous["id"], {**previous, **edit})
        return result

    agent.respond = update_during_lookup
    current = chat.process("华为Mate X6还在吗", [])
    stale = any(issue["reason"] == "stale_purchase_turn" for issue in chat.store.list("issue"))
    if change == "receipt":
        assert current and current["id"] != previous["id"] and not stale
        assert chat.batch["state"] == "processed" and chat.recall.record(current["id"])["state"] == "matched"
    else:
        assert current is None and stale
    assert not chat.channel.calls and not chat.post.called


@pytest.mark.parametrize("similar", [True, False])
def test_changed_or_inactive_items_are_removed_before_submission_not_sent_with_survivors(chat, similar):
    for identifier in ["101", "102", "103", "104", "105"]:
        chat.doris.external(identifier, "华为 Mate X6 256G")
    agent = attach_agent(chat, sending=False)
    details = {}
    ids = ["101", "102", "103", "104", "105"]
    agent._get_items(ids, details=details, group_id="eligible")
    with chat.pool._connect() as connection:
        connection.execute("UPDATE items SET price_fen=1 WHERE commodity_id='102'")
        connection.execute("UPDATE items SET onsale_state=0 WHERE commodity_id='103'")
        connection.execute("UPDATE items SET seller_group_id='other' WHERE commodity_id='104'")
        connection.execute("UPDATE items SET seller_group_binding='changed' WHERE commodity_id='105'")
    choice = decision(requirement("model", "华为 Mate X6"), ids=ids)
    if similar:
        choice["requirements"].append(requirement("price", price_max=1))
    result = agent._submit(choice, group=chat.recall._trade_group(ROUTE), details=details, holder={})
    assert result["accepted"] and result["result"]["selected_item_ids"] == ["101"]
    assert result["result"]["similarity"] == (["price"] if similar else [])
    assert set(result["rejected_items"]) == {"102", "103", "104", "105"}
    assert not chat.post.called and not chat.channel.calls


@pytest.mark.parametrize("retry_ids", [["101", "102"], ["102"]])
def test_repeated_unusable_selection_finishes_as_unverified_without_a_collection(chat, retry_ids):
    chat.doris.external("101", "华为 Mate X5 256G", price=350000)
    chat.doris.external("102", "华为 Mate X5 256G", price=320000)
    selection = decision(requirement("model", "Mate X5"), requirement("price", price_max=3000, allow_similar=False),
                         ids=["101", "102"])
    partial = {"action": "partial", "reply": "这批价格都超了，预算内的还没核实到。", "selected_item_ids": [],
               "requirements": [{**item, "status": "unverified"} for item in selection["requirements"]]}
    agent = attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "华为"}),
                                            tool_call("submit_response", selection),
                                            tool_call("submit_response", {**selection, "selected_item_ids": retry_ids}),
                                            tool_call("submit_response", partial)])
    demand = chat.process("华为 Mate X5，三千以内，超预算的别发", [])
    record = chat.recall.record(demand["id"])
    assert record["state"] == "partial" and not record["candidates"] and not record["recommendation"]
    assert len(agent.endpoint.requests) == 4
    first, retry, final = record["agent"]["trace"]["tool_calls"][1:]
    assert "不在预算" in first["result"]["error"]
    assert "partial" in retry["result"]["error"] and final["result"]["accepted"]
    assert all(item["status"] == "unverified" and not item["evidence"] for item in record["agent"]["requirements"])
    assert not chat.post.called and len(chat.channel.calls) == 1
    assert chat.channel.calls[0]["text"] == "这次有些条件还没核实清楚，先不推荐商品。"


def test_new_details_allow_selection_to_be_corrected_but_rereading_old_details_does_not(chat):
    for identifier, price in [("101", 320000), ("102", 310000), ("103", 280000)]:
        chat.doris.external(identifier, "华为 Mate X5 256G", price=price)
    agent = attach_agent(chat, sending=False)
    selection = decision(requirement("price", price_max=3000))
    first = [tool_call("search_inventory", {"price_min": 3200}), tool_call("submit_response", selection)]
    result = preview(agent, "华为 Mate X5，三千以内", [*first, tool_call("get_inventory_items", {"ids": ["101"]}),
                     tool_call("submit_response", selection), tool_call("submit_response", {
                         "action": "partial", "reply": "预算内的还在核实。", "selected_item_ids": []})])
    assert "重复提交" in result["trace"]["tool_calls"][3]["result"]["error"]
    assert result["action"] == "partial"
    result = preview(agent, "华为 Mate X5，三千以内", [*first, tool_call("get_inventory_items", {"ids": ["102", "103"]}),
                     tool_call("submit_response", {**selection, "selected_item_ids": ["102"]}),
                     tool_call("submit_response", {**selection, "selected_item_ids": ["103"]})])
    assert result["action"] == "recommend" and [item["id"] for item in result["selected"]] == ["103"]
    assert not chat.post.called and not chat.channel.calls


def test_tablet_variant_with_noncanonical_title_can_be_recommended(chat):
    variants = tablet_catalog(chat)
    chat.doris.external("101", "iPad Pro 12.9英寸 2021款 128G")
    agent = attach_agent(chat, sending=False)
    reply = "2021款 iPad Pro 找到1台，12.9英寸，挂价2800。"
    result = preview(agent, "找 ipad 21pro", [
        tool_call("search_device_catalog", {"brand": "苹果", "query": "iPad Pro 2021", "category": "tablet"}),
        *(tool_call("search_inventory", variant) for variant in variants),
        tool_call("submit_response", decision(requirement("model", variants[1]["model"]), reply=reply)),
    ])
    assert result["action"] == "recommend" and "¥2800" in result["reply"]
    assert [item["id"] for item in result["selected"]] == ["101"]
    assert not chat.channel.calls and not chat.post.called


def test_unresolved_catalog_attempt_only_blocks_absence_for_the_declared_target(chat):
    agent = attach_agent(chat, sending=False)
    lookup = tool_call("search_device_catalog", {"brand": "华为", "query": "Nova 99"})
    missing = {"action": "no_match", "reply": "没有匹配的商品。", "selected_item_ids": []}
    for model, expected in [("华为 Nova 99", "partial"), ("华为 Mate X5", "no_match")]:
        selection = {**missing, "requirements": [requirement("model", model, status="missing")]}
        result = preview(agent, f"找{model}", [lookup, tool_call("search_inventory", {"model": model}),
                         tool_call("submit_response", selection),
                         tool_call("submit_response", {**selection, "action": "partial", "reply": "具体型号暂未核实。"})])
        assert result["action"] == expected and not result["selected"]
    assert not chat.post.called and not chat.channel.calls


@pytest.mark.parametrize("local_first", [False, True])
def test_company_model_overrides_missing_local_before_or_after_lookup_and_survives_restart(chat, local_first):
    chat.doris.external("101", "华为 Mate X8 12G+512G 白色")
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.return_value = [{**company_model(), "capacity": "512G", "memory": "12G"}]
    local = tool_call("search_device_catalog", {"query": "Mate X8", "brand": "华为"})
    company = tool_call("parse_company_device", {"text": "matex8", "brand": "华为"})
    selection = [tool_call("search_inventory", {"brand": "华为", "model": "Mate X8"}),
                 tool_call("get_inventory_items", {"ids": ["101"]}),
                 tool_call("submit_response", decision(requirement("model", "Mate X8"), requirement("capacity", "512G"),
                                                       reply="Mate X8 512G 找到1台，挂价2800元。"))]
    result = preview(agent, "找华为matex8 512G", ([local] if local_first else []) + [company, local, *selection])
    calls = result["trace"]["tool_calls"]
    response = next(call["result"] for call in calls if call["name"] == "parse_company_device")
    assert response["resolution"] == {"status": "matched", **company_model()}
    assert response["local_catalog"] == "added"
    assert calls[-4]["result"]["resolution"] == response["resolution"]
    assert result["confirmed_devices"] == [company_model()]
    assert result["action"] == "recommend" and "我理解" not in result["reply"]
    assert result["reply"] == "这次找到 1 台，在架价 ¥2800，详情看下面合集。"
    assert not chat.channel.calls and not chat.post.called
    assert not any(item["model_id"] == "1527242" for item in chat.catalog.records)
    restarted = configure_purchase_agent(chat.trade)
    result = preview(restarted, "找华为 Mate X8 512G", [local, *selection])
    learned = result["trace"]["tool_calls"][0]["result"]
    assert learned["resolution"]["status"] == "matched" and learned["resolution"]["model_id"] == "1527242"
    assert learned["total"] == 1 and "capacity" not in learned["candidates"][0]
    assert result["action"] == "recommend"


def test_company_success_is_not_a_correction_or_stock_and_does_not_clear_other_unknown_models(chat):
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.return_value = [company_model("华为 Nova 45", "345")]
    search = tool_call("search_inventory", {"query": "Nova 45"})
    missing = {"action": "no_match", "reply": "没找到符合要求的商品。", "requirements": [], "selected_item_ids": []}
    company = tool_call("parse_company_device", {"text": "华为 Nova 45"})
    result = preview(agent, "求购华为 Nova 45", [company, search, tool_call("submit_response", missing)])
    assert result["action"] == "no_match" and "暂时没有符合要求的商品" in result["reply"]
    assert result["confirmed_devices"] == agent.company_parser.parse.return_value
    partial = {**missing, "action": "partial", "reply": "还有一款型号没核实。"}
    result = preview(agent, "求购华为 Nova 45 或华为 Nova 99", [
        tool_call("search_device_catalog", {"brand": "华为", "query": "Nova 99"}), company, search,
        tool_call("submit_response", missing), tool_call("submit_response", partial)])
    calls = result["trace"]["tool_calls"]
    assert calls[1]["result"]["local_catalog"] == "existing"
    assert result["action"] == "partial" and "目录未确定" in calls[3]["result"]["error"]


@pytest.mark.parametrize("candidates", [None, [], [company_model(), company_model("华为 Mate X8 典藏版", "1527253")],
                                       [company_model("华为 Mate 8", "2327")],
                                       [company_model("荣耀 X8", "95601", "荣耀", "11509")]])
def test_ambiguous_failed_or_unrelated_responses_never_supplement_the_catalog(chat, candidates):
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.return_value = candidates
    partial = {"action": "partial", "reply": "型号暂未核实。", "requirements": [], "selected_item_ids": []}
    result = preview(agent, "求购华为 Mate X8", [
        tool_call("parse_company_device", {"text": "华为 Mate X8"}),
        tool_call("search_device_catalog", {"brand": "华为", "query": "Mate X8"}),
        tool_call("search_inventory", {"query": "Mate X8"}), tool_call("submit_response", partial)])
    assert result["trace"]["tool_calls"][1]["result"]["resolution"]["status"] == "unresolved"
    assert result["action"] == "partial" and agent.catalog.current is chat.catalog


def test_company_match_retains_edition_when_base_model_is_returned(chat):
    chat.doris.external("101", "华为 Mate X8 512G")
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.side_effect = [[company_model()], [company_model("华为 Mate X8 典藏版", "1527253")]]
    partial = {"action": "partial", "reply": "未核实到符合典藏要求的机器。", "requirements": [], "selected_item_ids": []}
    result = preview(agent, "找华为mate x8典藏 512G", [
        tool_call("parse_company_device", {"text": "华为mate x8典藏"}),
        tool_call("parse_company_device", {"text": "华为 Mate X8 典藏版"}),
        tool_call("search_inventory", {"model": "Mate X8"}), tool_call("get_inventory_items", {"ids": ["101"]}),
        tool_call("submit_response", decision(requirement("model", "Mate X8"),
                                              requirement("other", name="典藏版", status="unverified"))),
        tool_call("submit_response", partial)])
    calls = result["trace"]["tool_calls"]
    assert [call["result"]["resolution"]["model_id"] for call in calls[:2]] == ["1527242", "1527253"]
    assert result["action"] == "partial" and "not satisfied" in calls[4]["result"]["error"]
    assert not chat.channel.calls and not chat.post.called


def test_company_match_does_not_authorize_another_model_or_a_fabricated_accessory_quote(chat):
    chat.doris.external("101", "华为 Mate 8 512G 全套")
    chat.doris.external("102", "华为 Mate X8 512G", text="全国随便飞")
    chat.doris.external("103", "华为 Mate X8 512G", text="原盒配件齐全")
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.return_value = [company_model()]

    proof = requirement("other", name="全套", evidence=[{"item_id": "101", "quote": "全套"},
                                                   {"item_id": "102", "quote": "原盒线材都在"},
                                                   {"item_id": "103", "quote": "配件齐全"}])
    result = preview(agent, "找华为 Mate X8 全套", [
        tool_call("parse_company_device", {"text": "华为 Mate X8"}),
        tool_call("search_inventory", {"brand": "华为"}),
        tool_call("submit_response", decision(requirement("model", "华为 Mate X8"), proof, ids=["page:1"]))])
    rejected = result["trace"]["tool_calls"][-1]["result"]["rejected_items"]
    assert "无法证实 model" in rejected["101"]
    assert "引文不符" in rejected["102"]
    assert [item["id"] for item in result["selected"]] == ["103"]


def test_local_conflict_cannot_correct_an_api_confirmed_device_to_another_brand(chat):
    chat.doris.external("101", "小米 15 Plus 256G")
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    model = company_model("小米 15 Plus", "901", "小米", "10531")
    agent.company_parser.parse.return_value = [model]
    result = preview(agent, "求购小米 15 Plus", [
        tool_call("search_device_catalog", {"query": "15 Plus", "brand": "小米"}),
        tool_call("parse_company_device", {"text": "小米 15 Plus", "brand": "小米"}),
        tool_call("search_inventory", {"brand": "小米", "query": "15 Plus"}),
        tool_call("get_inventory_items", {"ids": ["101"]}),
        tool_call("submit_response", decision(requirement("brand", "小米"), requirement("model", "小米 15 Plus")))])
    assert result["action"] == "recommend" and result["confirmed_devices"] == [model]
    assert "我理解" not in result["reply"]


def test_agent_runs_from_original_mention_to_one_offline_quote(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色", text="国行白色 原价 3300")
    chat.doris.external("102", "iPhone 15 Pro 256G 白色", seller="99")
    agent = attach_agent(chat, model_calls=[
        tool_call("search_inventory", {"query": "15pro"}),
        tool_call("get_inventory_items", {"ids": ["101", "102"]}),
        tool_call("submit_response", decision(requirement("model", "iPhone 15 Pro"), requirement("capacity", "256G"),
                                             requirement("color", "白色"), reply="白色的 15 Pro，256G，挂价 ¥2800。")),
    ])
    demand = chat.process("找15pro 256白", [])
    assert demand["agent_managed"] and not demand["preview_only"]
    assert "找15pro 256白" in agent.endpoint.requests[0]["messages"][-1]["content"]
    record = chat.recall.record(demand["id"])
    tools = record["agent"]["trace"]["tool_calls"]
    assert tools[0]["result"]["matching_rows"] == 1
    assert tools[1]["result"]["items"][1]["available"] is False
    assert chat.recall.check(demand, ROUTE, force=True) == record
    assert chat.recall.refresh_active() == 0
    assert chat.recall.send_due() == 0
    action, = chat.channel.calls
    assert action["quote"]["event_id"] == chat.event_sent["event_id"]
    assert "¥2800" in action["text"] and "3300" not in action["text"]
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]
    assert chat.store.get(REPLY_KIND, demand["id"])["status"] == "submitted"
    assert chat.trade.ingest(chat.event_sent)
    assert len(chat.channel.calls) == 1


def test_agent_preview_cannot_be_sent_later_even_if_enabled(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色")
    attach_agent(chat, sending=False, model_calls=[
        tool_call("get_inventory_items", {"ids": ["101"]}),
        tool_call("submit_response", decision(requirement("model", "15pro"))),
    ])
    demand = chat.process("找15pro", [])
    assert demand["preview_only"]
    chat.trade.settings = replace(chat.trade.settings, send_enabled=True)
    assert chat.recall.send_due() == 0
    assert chat.recall.schedule_due() == 0
    assert not chat.channel.calls and not chat.post.called


@pytest.mark.parametrize("request_text,description,conditions,reason", [
    ("找17pro 256白", "17Pro256 银色", [requirement("color", "白色", "蓝色")], "无法证实 color"),
    ("找17pro 256白", "17Pro256 银色", [requirement("color", "白色")], "无法证实 color"),
    ("只收没修过的17pro", "17Pro", [requirement("condition", name="无修", status="unverified")], "not satisfied"),
    ("找17pro", "17Pro", [requirement("condition", evidence=[{"item_id": "101", "quote": "未换屏"}])], "引文不符"),
    ("找17promax内置卡贴", "17ProMax 卡贴超薄方案", [requirement("other", name="内置卡贴", status="partial")], "not satisfied"),
    ("两款分预算", "17Pro256 银色", [requirement("model", "17pro"),
                                    requirement("price", price_max=1200, applies_to_models=["16pro"])], "applies_to_models"),
    ("找17pro", "17Pro", [requirement("other", evidence=[{"item_id": "101", "quote": "不存在的文字"}])], "引文不符"),
])
def test_agent_rejects_incompatible_or_fabricated_evidence(chat, request_text, description, conditions, reason):
    chat.doris.external("101", description)
    agent = attach_agent(chat)
    details = {}
    agent._get_items(["101"], details=details, group_id="eligible")
    with pytest.raises(ValueError, match=reason):
        agent._submit(decision(*conditions), group=chat.recall._trade_group(ROUTE), details=details,
                      holder={"customer_text": request_text})


@pytest.mark.parametrize("brand,category,titles", [
    ("苹果", "phone", ["iPhone 15 Pro 256G", "iPhone 16 Pro 512G"]),
    ("华为", "phone", ["华为 Mate X6 256G", "华为 Pura 70 512G"]),
    ("苹果", "tablet", ["iPad Pro 2024 256G", "iPad Air 2024 512G"]),
])
def test_agent_browses_by_explicit_constraints_without_inventing_a_model(chat, brand, category, titles):
    for identifier, title in zip(["101", "102"], titles):
        chat.doris.external(identifier, title)
    chat.doris.external("103", "小米 13 128G", text=f"可换{brand}手机")
    chat.doris.external("104", f"{brand}手机壳")
    chat.doris.external("105", "iPad mini 128G" if category == "phone" else "iPhone 15 Pro 256G")
    agent = attach_agent(chat, model_calls=[
        tool_call("search_inventory", {"brand": brand, "category": category}),
        tool_call("get_inventory_items", {"ids": ["101", "102"]}),
        tool_call("submit_response", decision(requirement("brand", brand), requirement("category", category),
                                             ids=["101", "102"])),
    ])
    demand = chat.process(f"给我找一些{brand}" + ("手机" if category == "phone" else "平板"), [])
    record = chat.recall.record(demand["id"])
    search = record["agent"]["trace"]["tool_calls"][0]["result"]
    assert [item["item_id"] for item in search["items"]] == ["101", "102"]
    assert {item["field"] for item in record["agent"]["requirements"]} == {"category", "brand"}
    assert all(len(item["evidence"]) == 2 for item in record["agent"]["requirements"])
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101", "102"]
    assert "我理解" not in chat.channel.calls[0]["text"] and "#小程序" in chat.channel.calls[0]["text"]
    if category == "phone":
        assert all(title not in chat.channel.calls[0]["text"] for title in titles)
    assert len(agent.endpoint.requests) == 3


@pytest.mark.parametrize("stated,fragment,brand,model", [
    ("红米", "Mate X3X", "华为", "华为 Mate X3"),
    ("华为", "Find X8", "OPPO", "OPPO Find X8"),
    ("小米", "Magic 7", "荣耀", "荣耀 Magic 7"),
    ("荣耀", "X100 Pro", "vivo", "vivo X100 Pro"),
])
def test_agent_corrects_from_directory_and_keeps_the_other_conditions(chat, stated, fragment, brand, model):
    entry = {"brand_id": "maker", "brand": brand, "model_id": "target", "model": model,
             "series": "series", "series_id": "series", "attributes": {}}
    chat.pool.catalog = PhoneCatalog({"records": [entry]}, "offline")
    chat.doris.external("101", f"{model} 256G 白色")
    chat.doris.external("102", f"{model} 512G 白色")
    chat.doris.external("103", f"{model} 256G 白色", price=360000)
    chat.doris.external("104", f"{model} 256G 白色", seller="99")
    attach_agent(chat, model_calls=[
        tool_call("search_device_catalog", {"brand": stated, "query": fragment}),
        tool_call("search_inventory", {"category": "phone", "brand": brand, "model": model,
                                       "capacity": "256G", "price_max": 3000}),
        tool_call("get_inventory_items", {"ids": ["101"]}),
        tool_call("submit_response", decision(requirement("brand", brand), requirement("model", model),
                                             requirement("capacity", "256G"), requirement("price", price_max=3000),
                                             reply=f"按{model}找的，256G 有1台，¥2800。")),
    ])
    demand = chat.process(f"需要{stated} {fragment} 256G 3000以内", [])
    record = chat.recall.record(demand["id"])
    calls = record["agent"]["trace"]["tool_calls"]
    assert calls[0]["result"]["resolution"] == {"status": "corrected", "model_id": "target", "category": "phone",
                                                 "brand": brand, "model": model}
    assert calls[1]["result"]["matching_rows"] == 1
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]
    reply = chat.channel.calls[0]["text"]
    assert reply.startswith(f"按 {model} 查找，这次找到 1 台") and "¥2800" in reply and "#小程序" in reply
    assert "？" not in reply and stated not in reply


@pytest.mark.parametrize("action", ["partial", "no_match"])
def test_agent_corrected_query_without_verified_items_keeps_explanation_and_no_link(chat, action):
    reply = "按华为 Pura 70 查的，容量还没确认。" if action == "partial" else "华为 Pura 70 的 1T 这次没找到。"
    submit = {"action": action, "reply": reply, "requirements": [], "selected_item_ids": []}
    attach_agent(chat, model_calls=[
        tool_call("search_device_catalog", {"brand": "荣耀", "query": "Pura 70"}),
        tool_call("search_inventory", {"brand": "华为", "model": "华为 Pura 70"}),
        tool_call("submit_response", submit),
    ])
    demand = chat.process("找荣耀 Pura 70 1T", [])
    record = chat.recall.record(demand["id"])["agent"]
    assert record["action"] == action
    assert "256G" not in chat.channel.calls[0]["text"]
    assert chat.channel.calls[0]["text"].startswith("按 华为 Pura 70 查找，")
    assert not chat.post.called


def test_catalog_keeps_valid_pairs_and_never_resolves_by_first_hit_or_changed_family(chat):
    def lookup(brand, query, limit=8):
        return _catalog_search(chat.catalog, query, brand, "phone", limit)["resolution"]

    assert lookup("魅族", "15 Plus")["status"] == "matched"
    assert lookup("荣耀", "荣耀 Pura 70")["status"] == "corrected"
    assert lookup("荣耀", "15 Plus", limit=1)["status"] == "unresolved"
    for fragment in ("15 Plus", "Pura 70 Pro", "Pura 71", "Pura 70S", "Mate X80", "Pura", "Pura 700", "Pura 70 典藏版"):
        assert lookup("荣耀", fragment)["status"] == "unresolved"
    assert lookup("华为", "Pura 70")["status"] == "matched"


@pytest.mark.parametrize("brand,query", [("乙厂", "Flux 9 1T"), ("", "Flux 9"), ("甲厂", "Flux 9"),
                                        ("乙厂", "乙厂 Flux 9 16+512G"), ("乙厂", "Flux 9X")])
def test_catalog_correction_works_for_new_brands_without_device_rules(brand, query):
    model = {"brand_id": "maker", "brand": "甲厂", "model_id": "new", "model": "甲厂 Flux 9",
             "series": "Flux", "series_id": "line", "attributes": {}}
    other = {**model, "brand_id": "other", "brand": "乙厂", "model_id": "old", "model": "乙厂 Aurora 3"}
    catalog = PhoneCatalog({"records": [model, other]}, "offline")
    result = _catalog_search(catalog, query, brand, "phone", 8)
    status = "corrected" if brand == "乙厂" else "matched"
    assert result["resolution"] == {"status": status, "brand": "甲厂", "model": "甲厂 Flux 9",
                                    "category": "phone", "model_id": "new"}


def test_identical_request_follows_catalog_changes_without_a_fixed_mapping():
    def resolve(*makers):
        records = [{"brand_id": maker, "brand": maker, "model_id": maker + "-9", "model": maker + " Flux 9",
                    "series": "Flux", "series_id": "line", "attributes": {}} for maker in makers]
        records.append({**records[0], "brand_id": "乙厂", "brand": "乙厂", "model_id": "old", "model": "乙厂 Aurora 3"})
        catalog = PhoneCatalog({"records": records}, "offline")
        result = _catalog_search(catalog, "ＦＬＵＸ９", "乙厂", "phone", 1)["resolution"]
        return result["status"], result.get("model_id")

    assert resolve("甲厂") == ("corrected", "甲厂-9")
    assert resolve("丙厂") == ("corrected", "丙厂-9")
    assert resolve("甲厂", "丙厂") == ("unresolved", None)
    assert resolve("甲厂", "乙厂", "丙厂") == ("matched", "乙厂-9")


def test_agent_never_substitutes_another_listing_or_accepts_free_text_correction(chat):
    chat.doris.external("101", "华为 Mate X5 256G")
    chat.doris.external("102", "华为 Mate X6 256G")
    wrong = decision(requirement("brand", "华为"), requirement("model", "华为 Mate X6"), ids=["101"])
    right = decision(requirement("model", "华为 Mate X6"), ids=["102"], reply="按华为 Mate X6 查的，这台可以看看。")
    attach_agent(chat, model_calls=[
        tool_call("search_device_catalog", {"brand": "小米", "query": "Mate X6"}),
        tool_call("search_inventory", {"brand": "华为", "model": "Mate X6"}),
        tool_call("get_inventory_items", {"ids": ["101", "102"]}),
        tool_call("submit_response", wrong),
        tool_call("submit_response", {**right, "correction": "错误文案 https://invalid.example"}),
        tool_call("submit_response", right),
    ])
    demand = chat.process("找小米 Mate X6", [])
    record = chat.recall.record(demand["id"])
    calls = record["agent"]["trace"]["tool_calls"]
    assert "无法证实 model" in calls[3]["result"]["error"] and "自由文案" in calls[4]["result"]["error"]
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["102"]
    assert "错误文案" not in chat.channel.calls[0]["text"]


def test_unresolved_pair_cannot_guess_from_inventory_or_ask_again(chat):
    chat.doris.external("101", "iPhone 15 Plus 256G")
    partial = {"action": "partial", "reply": "这次没能核实您要的具体型号。", "requirements": [], "selected_item_ids": []}
    attach_agent(chat, model_calls=[
        tool_call("search_device_catalog", {"brand": "荣耀", "query": "15 Plus"}),
        tool_call("search_inventory", {"query": "15 Plus"}),
        tool_call("get_inventory_items", {"ids": ["101"]}),
        tool_call("submit_response", decision(requirement("model", "iPhone 15 Plus", status="unverified"))),
        tool_call("submit_response", {**partial, "action": "no_match"}),
        tool_call("submit_response", {**partial, "reply": "请重新发一下品牌和型号。"}),
        tool_call("submit_response", partial),
    ])
    demand = chat.process("求购荣耀 15 Plus", [])
    record = chat.recall.record(demand["id"])
    assert record["state"] == "partial" and not chat.post.called
    assert all(call["result"].get("error") for call in record["agent"]["trace"]["tool_calls"][3:5])
    assert chat.channel.calls[0]["text"] == "这次有些条件还没核实清楚，先不推荐商品。"


def test_incomplete_mirror_allows_corrected_partial_but_not_no_match(chat, monkeypatch):
    partial = {"action": "partial", "reply": "华为 Pura 70 这批信息不全，还没法核实容量。", "requirements": [], "selected_item_ids": []}
    agent = attach_agent(chat, model_calls=[
        tool_call("search_device_catalog", {"brand": "小米", "query": "Pura 70 1T"}),
        tool_call("search_inventory", {"brand": "华为", "model": "Pura 70", "capacity": "1T"}),
        tool_call("submit_response", {**partial, "action": "no_match"}),
        tool_call("submit_response", partial),
    ])
    read_meta = agent._read_meta
    monkeypatch.setattr(agent, "_read_meta", lambda connection: {**read_meta(connection), "complete": False})
    demand = chat.process("求购小米 Pura 70 1T", [])
    record = chat.recall.record(demand["id"])
    assert "覆盖不完整" in record["agent"]["trace"]["tool_calls"][2]["result"]["error"]
    assert record["state"] == "partial" and not chat.post.called
    assert chat.channel.calls[0]["text"] == "按 华为 Pura 70 查找，这次有些条件还没核实清楚，先不推荐商品。"


@pytest.mark.parametrize("query,kind,expected", [
    ("大花机", "term", "成色档"), ("屏幕未换屏", "grading", "更换屏幕"),
    ("要小花靓的机器", "case", "成色档"), ("无网络锁", "rule", "有锁/卡贴"),
])
def test_knowledge_finds_existing_terms_in_long_queries_across_kinds(query, kind, expected):
    results = search_trade_knowledge({"query": query, "kind": kind})["results"]
    assert expected in [record["key"] for record in results]
    assert not search_trade_knowledge({"query": "完全未录入的行话"})["results"]


@pytest.mark.parametrize("text,quote", [
    ("找15pro靓机", "整机品相干净，几乎没有使用痕迹"),
    ("找15pro大花机", "四角和背盖大面积深划痕，功能正常"),
    ("找15pro无拆修", "原装无拆修，未换屏，无漏液"),
    ("找15pro漏液故障机", "屏幕漏液，其他功能正常"),
])
def test_agent_decides_condition_from_complete_text_without_mandatory_quotes(chat, text, quote):
    chat.doris.external("101", "iPhone 15 Pro 256G", text=quote)
    requirement_text = text.removeprefix("找15pro")
    condition = requirement("condition", name=requirement_text)
    selection = decision(requirement("model", "15pro"), condition)
    agent = attach_agent(chat, model_calls=[
        tool_call("search_trade_knowledge", {"query": requirement_text, "kind": "term"}),
        tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("submit_response", selection),
    ])
    demand = chat.process(text, [])
    schema = next(tool["function"]["parameters"] for tool in agent.endpoint.requests[0]["tools"]
                  if tool["function"]["name"] == "submit_response")
    assert "risk_evidence" not in schema["properties"]
    assert "condition" in schema["properties"]["requirements"]["items"]["properties"]["field"]["enum"]
    calls = chat.recall.record(demand["id"])["agent"]["trace"]["tool_calls"]
    assert calls[1]["result"]["items"][0]["raw_text"] == quote
    assert calls[-1]["result"]["result"]["requirements"][1] == condition
    assert calls[-1]["result"]["rejected_items"] == {}
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]
    assert quote not in chat.channel.calls[0]["text"]


def test_batch_uses_only_returned_listings_and_glossary_terms_are_advisory(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G", text="使用痕迹明显，功能正常")
    chat.doris.external("102", "iPhone 15 Pro 256G", text="使用痕迹明显，右下漏液")
    chat.doris.external("103", "iPhone 15 Pro 256G", text="使用痕迹明显，无漏液")
    chat.doris.external("104", "iPhone 15 Pro 256G", text="使用痕迹明显，屏幕外爆")
    selection = decision(requirement("brand", "苹果"), requirement("condition", name="外观有磨损，屏幕损伤也可"),
                         ids=["page:1"])
    attach_agent(chat, model_calls=[
        tool_call("search_inventory", {"brand": "苹果", "query_any": [str(index) for index in range(10)]}),
        tool_call("submit_response", {**selection, "selected_item_ids": ["page:2"]}),
        tool_call("submit_response", selection),
    ])
    demand = chat.process("找苹果手机，成色要使用痕迹明显的，漏液和外爆也能收", [])
    record = chat.recall.record(demand["id"])
    search, invalid, submit = record["agent"]["trace"]["tool_calls"]
    assert search["result"]["items"][1]["knowledge_topics"] == search["result"]["items"][2]["knowledge_topics"]
    assert isinstance(search["result"]["guidance"]["屏幕漏液/外爆"], str)
    assert "page_ref" in invalid["result"]["error"]
    assert submit["result"]["rejected_items"] == {}
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101", "102", "103", "104"]


def test_shared_quote_is_checked_against_each_selected_listing(chat):
    for identifier, description in [("101", "健康度95%"), ("102", "健康度95%"), ("103", "功能正常")]:
        chat.doris.external(identifier, "iPhone 15 Pro 256G", text=description)
    evidence = [{"item_id": "selected", "quote": "健康度95%"}]
    selection = decision(requirement("other", name="电池健康度至少90%", evidence=evidence), ids=["101", "102", "103"])
    attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "苹果"}),
                                    tool_call("submit_response", selection)])
    demand = chat.process("要苹果手机，电池健康度至少90%", [])
    record = chat.recall.record(demand["id"])
    submit = record["agent"]["trace"]["tool_calls"][-1]
    assert set(submit["result"]["rejected_items"]) == {"103"}
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101", "102"]
    assert record["agent"]["requirements"][0]["evidence"] == [
        {"item_id": identifier, "quote": "健康度95%"} for identifier in ["101", "102"]]


@pytest.mark.parametrize("wording,order", [
    ("靓机优先", ["103", "102", "101"]),
    ("花一点的优先", ["102", "103", "101"]),
])
def test_collection_preserves_agent_ranking_not_price_or_publication_order(chat, wording, order):
    descriptions = ["复检已排除烧屏和主板故障", "边框磨花，换过电池", "整机几乎没用过，未发现漏液"]
    for index, description in enumerate(descriptions):
        chat.doris.external(str(101 + index), "iPhone 15 Pro 256G", price=200000 + 100 * index,
                            created=str(int(chat.clock() - 3600 * (index + 1))), text=description)
    condition = requirement("condition", name=wording, kind="preference", status="partial")
    selection = decision(requirement("model", "15pro"), condition, ids=order)
    attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "苹果"}),
                                    tool_call("submit_response", selection)])
    demand = chat.process("求购15pro，" + wording, [])
    record = chat.recall.record(demand["id"])
    search, submit = record["agent"]["trace"]["tool_calls"]
    assert [row["item_id"] for row in search["result"]["items"]] == ["101", "102", "103"]
    assert submit["result"]["rejected_items"] == {}
    assert record["collection"]["item_ids"] == chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == order


def test_hard_repair_decision_is_not_reclassified_by_glossary_terms(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G", text="没动过一颗螺丝，全机出厂件，主板故障已排除")
    chat.doris.external("102", "iPhone 15 Pro 256G", text="原装屏，换过后盖")
    agent = attach_agent(chat, sending=False)
    condition = requirement("condition", name="必须全原无修")
    result = preview(agent, "收苹果手机，必须全原无修", [tool_call("search_inventory", {"brand": "苹果"}),
                     tool_call("submit_response", decision(requirement("brand", "苹果"), condition, ids=["101"]))])
    assert [item["id"] for item in result["selected"]] == ["101"]
    assert result["trace"]["tool_calls"][-1]["result"]["rejected_items"] == {}
    assert not chat.post.called and not chat.channel.calls


@pytest.mark.parametrize("wording,values", [
    ("蓝钛或黑钛", ["蓝色", "黑色"]), ("蓝黑原", ["蓝色", "黑色", "原色"]),
    ("星光色和蓝色", ["星光色", "蓝色"]),
])
def test_color_choices_use_shared_aliases_and_check_each_listing(chat, wording, values):
    chat.doris.external("101", "iPhone 15 Pro 256G 蓝色")
    chat.doris.external("102", "iPhone 15 Pro 256G 红色")
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找15pro " + wording, [tool_call("search_inventory", {"brand": "苹果"}),
                     tool_call("submit_response", decision(requirement("color", *values), ids=["page:1"]))])
    assert [item["id"] for item in result["selected"]] == ["101"]
    assert set(result["trace"]["tool_calls"][-1]["result"]["rejected_items"]) == {"102"}


@pytest.mark.parametrize("declared,offered,allowed", [
    ("松石绿", "松石绿色", True), ("樱花粉", "樱花粉", True), ("深空灰", "深空灰", True), ("白钛", "白色钛金属", True),
    ("蓝色", "暮光紫色", False), ("黑色", "白色钛金属", False), ("白色", "白玉金色", False),
])
def test_only_declared_color_values_are_checked_against_listing_specs(declared, offered, allowed):
    rows = {"101": {"spec_color": offered, "title": offered, "raw_text": ""}}
    color = requirement("color", declared)
    rejected = {}
    PurchaseAgent._check_requirements([color], rows, rejected)
    if allowed:
        assert not rejected
        assert color["evidence"][0]["item_id"] == "101"
    else:
        assert "无法证实 color" in rejected["101"] and not color["evidence"]


def test_one_submission_keeps_only_verified_items_in_evidence_price_and_collection(chat):
    for identifier, price, text in [("101", 200000, "国行"), ("102", 220000, "国行"),
                                    ("103", 180000, "港版"), ("104", 320000, "国行"),
                                    ("105", 150000, "屏幕很干净")]:
        chat.doris.external(identifier, "iPhone 15 Pro 256G", price=price, text=text)
    chat.doris.external("106", "iPhone 15 Pro 256G", seller="99", text="国行")
    selection = decision(requirement("model", "15pro"), requirement("price", price_max=2500),
                         requirement("other", name="国行", evidence=[{"item_id": identifier, "quote": "国行"}
                                     for identifier in ["101", "102", "103", "104", "105", "106"]]),
                         ids=["102", "103", "104", "105", "106", "101"])
    attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "苹果"}),
                                    tool_call("submit_response", selection)])
    demand = chat.process("找2500以内的国行15Pro", [])
    record = chat.recall.record(demand["id"])
    submit = record["agent"]["trace"]["tool_calls"][-1]["result"]
    assert set(submit["rejected_items"]) == {"103", "104", "105", "106"}
    assert submit["result"]["selected_item_ids"] == ["102", "101"]
    assert all({proof["item_id"] for proof in item["evidence"]} == {"101", "102"}
               for item in record["agent"]["requirements"])
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["102", "101"]
    assert "在架价 ¥2000～¥2200" in chat.channel.calls[0]["text"]


@pytest.mark.parametrize("ages,window,count", [
    ([0, 1, 2, 3, 4, 86400, 86401, 259201], 24, 6),
    ([1, 86400, 86401, 172800, 172801], 48, 4),
    ([86401, 172800, 172801, 259200, 259201], 72, 4),
    ([86400, 259200, 259201, 604800], None, 4),
    ([1, 604800], None, 2),
    ([604800], None, 1),
])
def test_publication_window_keeps_every_match_in_the_first_sufficient_period(chat, ages, window, count):
    identifiers = [str(200 - index) for index in range(len(ages))]
    for index, age in enumerate(ages):
        chat.doris.external(identifiers[index], "iPhone 15 Pro 256G", price=300000 - 100 * index,
                            created=str(int(chat.clock() - age)))
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找苹果手机", [tool_call("search_inventory", {"brand": "苹果"}),
                     tool_call("submit_response", decision(requirement("brand", "苹果"), ids=["page:1"]))])
    page = result["trace"]["tool_calls"][0]["result"]
    assert page["matching_rows"] == len(ages) and page["window_end"] == count
    assert page["next_offset"] == (count if count < len(ages) else None)
    assert page["window_hours"] == result["publication"]["window_hours"] == window
    assert [item["id"] for item in result["selected"]] == identifiers[:count]


def test_publication_time_uses_turn_start_not_refresh_or_historical_session_time(chat):
    reference = int(chat.clock()) + 10
    beijing = timezone(timedelta(hours=8))
    boundary = datetime.fromtimestamp(reference - 86400, beijing)
    for identifier, created in [("101", boundary.replace(tzinfo=None).isoformat(" ")),
                                ("102", boundary.astimezone(timezone.utc).isoformat()),
                                ("103", str(int(boundary.timestamp() * 1000))),
                                ("104", str(int(boundary.timestamp()) - 1))]:
        chat.doris.external(identifier, "iPhone 15 Pro 256G", created=created)
    agent = attach_agent(chat, sending=False, model_calls=[
        tool_call("search_inventory", {"limit": 2}), tool_call("search_inventory", {"offset": 2}),
        tool_call("submit_response", decision(requirement("brand", "苹果"), ids=["page:1", "page:2"]))])
    chat.clock.advance(10)
    result = agent.respond([{"message_id": "preview", "content": {"text": "找苹果手机"}}],
                           {"route": ROUTE, "merchant_id": "buyer", "session_at": reference - 7 * 86400},
                           source_event_id="preview")
    first, second, submit = result["trace"]["tool_calls"]
    assert first["result"]["next_offset"] == 2 < first["result"]["window_end"]
    assert second["result"]["next_offset"] == second["result"]["window_end"] == 3
    assert submit["result"]["result"]["publication"]["as_of"] == reference
    assert [item["id"] for item in result["selected"]] == ["101", "102", "103"]


def test_repeated_inventory_page_is_rejected_instead_of_reading_it_again(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G")
    agent = attach_agent(chat, sending=False, model_calls=[
        tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("submit_response", decision(requirement("brand", "苹果"), ids=["page:1"])),
    ])

    result = preview(agent, "找苹果手机", [
        tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("submit_response", decision(requirement("brand", "苹果"), ids=["page:1"])),
    ])

    calls = result["trace"]["tool_calls"]
    assert "相同条件和分页已经查过" in calls[1]["result"]["error"]
    assert calls[2]["result"]["accepted"] is True


def test_publication_widens_after_agent_selection_and_price_check_preserving_rank(chat):
    for identifier, hours, price, text in [
        ("101", 1, 210000, "整机近新，无漏液"), ("102", 2, 210000, "整机近新，右下漏液"),
        ("103", 3, 300000, "整机近新"), ("104", 4, 180000, "有明显磨损"),
        ("105", 25, 220000, "整机近新"), ("106", 38, 230000, "整机近新"),
        ("107", 41, 240000, "整机近新"), ("108", 49, 100000, "整机近新，无漏液"),
    ]:
        chat.doris.external(identifier, "iPhone 15 Pro 256G", price=price, text=text,
                            created=str(int(chat.clock() - hours * 3600)))
    chat.doris.external("109", "iPhone 15 Pro 256G", seller="99", created=str(int(chat.clock())))
    condition = requirement("condition", name="整机近新")
    selection = decision(requirement("brand", "苹果"), requirement("price", price_max=2500), condition,
                         ids=["107", "108", "101", "103", "page:2"])
    attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "苹果"}),
                                    tool_call("search_inventory", {"brand": "苹果", "offset": 4}),
                                    tool_call("get_inventory_items", {"ids": ["108", "109", "101"]}),
                                    tool_call("submit_response", selection)])
    demand = chat.process("要2500以内的苹果手机，只收整机近新", [])
    record = chat.recall.record(demand["id"])
    first, second, detail, submit = [call["result"] for call in record["agent"]["trace"]["tool_calls"]]
    assert first["window_hours"] == 24 and first["next_offset"] == 4
    assert second["window_hours"] == 48 and second["next_offset"] == 7
    assert not detail["items"][1]["available"]
    assert set(submit["rejected_items"]) == {"103"}
    assert record["stats"]["publication"]["window_hours"] == 48 and record["stats"]["publication"]["verified"] == 5
    expected = ["107", "101", "105", "106"]
    assert record["collection"]["item_ids"] == chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == expected
    assert "在架价 ¥2100～¥2400" in chat.channel.calls[0]["text"]
    assert all({proof["item_id"] for proof in item["evidence"]} == set(expected) for item in record["agent"]["requirements"][:2])
    assert record["agent"]["requirements"][2] == condition


def test_explicit_buyer_minimum_can_extend_the_window_but_is_not_a_cap(chat):
    for index, hours in enumerate([1, 2, 3, 25, 26, 27, 49]):
        chat.doris.external(str(101 + index), "iPhone 15 Pro 256G", created=str(int(chat.clock() - hours * 3600)))
    agent = attach_agent(chat, sending=False)
    selection = decision(requirement("brand", "苹果"), ids=["page:1", "page:2"])
    minimum = {"quantity": 5, "quote": "至少要五台"}
    result = preview(agent, "苹果手机，至少要五台", [
        tool_call("search_inventory", {}),
        tool_call("submit_response", {**selection, "selected_item_ids": ["page:1"], "buyer_minimum": minimum}),
        tool_call("search_inventory", {"offset": 3}),
        tool_call("submit_response", {**selection, "buyer_minimum": {"quantity": 5, "quote": "五台起收"}}),
        tool_call("submit_response", {**selection, "buyer_minimum": minimum})])
    assert "未达到" in result["trace"]["tool_calls"][1]["result"]["error"]
    assert "最低采购量" in result["trace"]["tool_calls"][3]["result"]["error"]
    assert result["publication"]["window_hours"] == 48 and result["publication"]["min_matches"] == 5
    assert len(result["selected"]) == 6


def test_no_match_cannot_skip_older_publication_windows_after_rejecting_all_newer_items(chat):
    for index, hours in enumerate([1, 2, 3, 36, 60, 90]):
        chat.doris.external(str(101 + index), "iPhone 15 Pro 256G", created=str(int(chat.clock() - hours * 3600)),
                            text="整机近新" if hours == 90 else "明显磨损")
    agent = attach_agent(chat, sending=False)
    calls = []
    for offset in (0, 3, 4, 5):
        calls.append(tool_call("search_inventory", {"brand": "苹果", "offset": offset}))
        if not offset:
            calls.append(tool_call("submit_response", {"action": "no_match", "reply": "没找到符合要求的货。",
                                                        "requirements": [], "selected_item_ids": []}))
    condition = requirement("condition", name="整机近新")
    calls.append(tool_call("submit_response", decision(requirement("brand", "苹果"), condition, ids=["page:4"])))
    result = preview(agent, "求购苹果手机，只收整机近新", calls)
    trace = result["trace"]["tool_calls"]
    assert "未查完" in trace[1]["result"]["error"]
    assert [call["result"]["window_hours"] for call in trace if call["name"] == "search_inventory"] == [24, 48, 72, None]
    assert [item["id"] for item in result["selected"]] == ["106"]


def test_invalid_or_future_publication_does_not_count_even_with_no_time_limit(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G", created=str(int(chat.clock()) + 1))
    chat.doris.external("102", "iPhone 15 Pro 256G")
    agent = attach_agent(chat, sending=False)
    with chat.pool._connect() as connection:
        connection.execute("UPDATE items SET commodity_created_at='invalid' WHERE commodity_id='102'")
    partial = {"action": "partial", "reply": "这次还没能核实。", "requirements": [], "selected_item_ids": []}
    result = preview(agent, "找苹果手机", [tool_call("search_inventory", {"brand": "苹果"}),
                     tool_call("get_inventory_items", {"ids": ["101", "102"]}),
                     tool_call("submit_response", {**partial, "action": "no_match"}),
                     tool_call("submit_response", partial)])
    search, detail, invalid, _ = result["trace"]["tool_calls"]
    assert not search["result"]["items"] and not search["result"]["complete_mirror"]
    assert not any(item["available"] for item in detail["result"]["items"])
    assert "货盘覆盖不完整" in invalid["result"]["error"]
    assert result["action"] == "partial" and not result["selected"]


def test_large_explicit_selection_accepts_every_id_and_quote(chat):
    identifiers = [str(100 + index) for index in range(55)]
    for identifier in identifiers:
        chat.doris.external(identifier, "iPhone 15 Pro 256G", text="整机近新")
    proofs = [{"item_id": identifier, "quote": "整机近新"} for identifier in identifiers]
    selection = decision(requirement("condition", name="成色", evidence=proofs), ids=identifiers)
    attach_agent(chat, model_calls=[tool_call("get_inventory_items", {"ids": identifiers}),
                                    tool_call("submit_response", selection)])
    demand = chat.process("找整机近新的机器", [])
    assert chat.recall.record(demand["id"])["agent"]["requirements"][0]["evidence"] == proofs
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == identifiers


def test_cross_page_selection_exceeds_old_agent_sql_and_executor_caps(chat):
    identifiers = [str(10000 + index) for index in range(1001)]
    for index, identifier in enumerate(identifiers):
        chat.doris.external(identifier, "iPhone 15 Pro 256G", price=200000 + 100 * index, text="整机近新")
    searches = [tool_call("search_inventory", {"brand": "苹果", "offset": offset, "limit": 110})
                for offset in range(0, len(identifiers), 110)]
    references = [f"page:{index + 1}" for index in range(len(searches))]
    selection = decision(requirement("brand", "苹果"), requirement("condition", name="整机近新", evidence=[
        {"item_id": reference, "quote": "整机近新"} for reference in references]), ids=references,
        reply="汇总了 1001 台，挂价 ¥2000～¥3000，按匹配程度排好了。")
    agent = attach_agent(chat, model_calls=[*searches, tool_call("submit_response", selection)])
    agent.max_steps = 12
    demand = chat.process("找苹果整机近新的货", [])
    record = chat.recall.record(demand["id"])
    assert chat.recall.status()["max_picks"] is None
    assert record["stats"]["selected"] == 1001
    assert all(len(entry["evidence"]) == 1001 for entry in record["agent"]["requirements"])
    assert record["collection"]["item_ids"] == identifiers
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == identifiers
    assert len(chat.channel.calls) == 1 and chat.channel.calls[0]["text"] == record["text"] + record["collection"]["link"]
    assert chat.recall.send_due() == 0
    with pytest.raises(IntegrationUnavailable):
        chat.recall._selected_items(record)
    with chat.pool._connect() as connection:
        connection.execute("UPDATE items SET price_fen=1 WHERE commodity_id=?", (identifiers[-1],))
    with pytest.raises(IntegrationUnavailable, match="mirror_listing_changed"):
        chat.recall._verify_agent_items(record["candidates"], record["trade_group"], record["pool_observed_at"])


def test_page_budget_never_marks_unseen_detail_as_reviewed(chat):
    identifiers = [str(100 + index) for index in range(17)]
    for identifier in identifiers:
        chat.doris.external(identifier, "iPhone 15 Pro 256G", text="整机" * 1800 + identifier)
    agent = attach_agent(chat, sending=False)
    for by_ids in (True, False):
        details = {}
        offset = 0
        while offset is not None:
            if by_ids:
                result = agent._get_items(identifiers, group_id="eligible", details=details, offset=offset)
            else:
                result = agent._search_inventory({"offset": offset, "limit": 100000}, group_id="eligible", details=details)
            assert len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))) < MAX_TOOL_RESULT_CHARS
            assert result["shown"] > 0 and result["shown"] < len(identifiers)
            assert list(details) == identifiers[:offset + result["shown"]]
            assert all(item["raw_text"].endswith(item["item_id"]) for item in result["items"])
            offset = result["next_offset"]
        assert list(details) == identifiers


def test_no_match_requires_all_pages_even_with_repeated_or_out_of_order_queries(chat):
    for identifier in ("101", "102", "103"):
        chat.doris.external(identifier, "iPhone 15 Pro 256G", text="外观磨损明显")
    agent = attach_agent(chat, sending=False)
    agent.max_steps = 12
    no_match = tool_call("submit_response", {"action": "no_match", "reply": "没找到符合要求的货。",
                                             "requirements": [], "selected_item_ids": []})
    first_page = tool_call("search_inventory", {"brand": "苹果", "limit": 1})
    result = preview(agent, "找整机近新的苹果手机", [
        first_page, no_match, first_page, tool_call("search_inventory", {"brand": "苹果", "offset": 2}),
        tool_call("search_inventory", {"brand": "苹果", "query": "近新"}), no_match,
        tool_call("search_inventory", {"brand": "苹果", "offset": 1, "limit": 2}), no_match])
    calls = result["trace"]["tool_calls"]
    assert all("未查完" in calls[index]["result"]["error"] for index in (1, 5))
    assert result["action"] == "no_match" and not chat.channel.calls and not chat.post.called


def test_incomplete_search_can_report_uncertainty_or_send_verified_matches(chat):
    for identifier in ("101", "102"):
        chat.doris.external(identifier, "iPhone 15 Pro 256G")
    agent = attach_agent(chat, sending=False)
    first_page = tool_call("search_inventory", {"brand": "苹果", "limit": 1})
    partial = {"action": "partial", "reply": "这次还没核实完。", "requirements": [], "selected_item_ids": []}
    result = preview(agent, "找苹果手机", [first_page, tool_call("submit_response", partial)])
    assert result["action"] == "partial"
    selected = decision(requirement("brand", "苹果"), ids=["page:1"])
    result = preview(agent, "找苹果手机", [first_page, tool_call("submit_response", selected)])
    assert result["action"] == "recommend" and [item["id"] for item in result["selected"]] == ["101"]


def test_final_submission_keeps_verified_earlier_items_and_skips_unseen_pages(chat):
    for identifier in ("101", "102", "103"):
        chat.doris.external(identifier, "iPhone 15 Pro 256G", text="全机无修" if identifier != "102" else "换屏")
    agent = attach_agent(chat, sending=False)
    agent.max_steps = 4
    pages = [tool_call("search_inventory", {"brand": "苹果", "limit": 1, "offset": offset}) for offset in (0, 1)]
    selection = decision(requirement("brand", "苹果"), requirement("other", name="全机无修", evidence=[
        {"item_id": "selected", "quote": "全机无修"}]), ids=["page:1", "page:2", "103"])
    result = preview(agent, "收全机无修的苹果手机", [*pages, tool_call("submit_response", selection)])
    assert result["action"] == "recommend"
    assert [item["id"] for item in result["selected"]] == ["101"]
    assert result["trace"]["tool_calls"][1]["result"]["next_offset"] == 2
    assert agent.endpoint.requests[-1]["tool_choice"] == {"type": "function", "function": {"name": "submit_response"}}
    assert not chat.post.called and not chat.channel.calls


def test_partial_after_unfinished_search_cannot_imply_confirmed_absence(chat):
    for identifier in ("101", "102", "103"):
        chat.doris.external(identifier, "iPhone 15 Pro 256G", text="整机全原" if identifier == "103" else "换屏")
    agent = attach_agent(chat, sending=False)
    agent.max_steps = 5
    pages = [tool_call("search_inventory", {"brand": "苹果", "limit": 1, "offset": offset}) for offset in (0, 1)]
    missing = {"action": "no_match", "reply": "本群暂时没有符合条件的商品。", "reason": "没查完",
               "selected_item_ids": [], "requirements": [requirement("brand", "苹果")]}
    result = preview(agent, "求购全原苹果手机", [*pages, tool_call("submit_response", missing),
                                            tool_call("submit_response", {**missing, "action": "partial"}),
                                            tool_call("submit_response", {**missing, "action": "partial",
                                                                          "reply": "还没查完，原装情况还没核实。"})])
    assert result["action"] == "partial" and not result["selected"]
    assert "还没查完" in result["reply"] and "没有" not in result["reply"]
    assert not chat.post.called and not chat.channel.calls


def test_unconfirmed_numeric_model_without_brand_is_not_confirmed_absence(chat):
    agent = attach_agent(chat, sending=False)
    partial = {"action": "partial", "reply": "具体机型还没核实。", "requirements": [], "selected_item_ids": []}
    result = preview(agent, "找 Aurora 98Z", [
        tool_call("search_device_catalog", {"query": "Aurora 98Z"}),
        tool_call("search_inventory", {"query": "Aurora 98Z"}),
        tool_call("submit_response", {**partial, "action": "no_match"}), tool_call("submit_response", partial)])
    assert result["action"] == "partial" and "未确定型号" in result["trace"]["tool_calls"][2]["result"]["error"]


@pytest.mark.parametrize("action", ["partial", "no_match"])
@pytest.mark.parametrize("text,model", [("找苹果十三 256G", "苹果13"), ("找 ipad 21pro", "iPad Pro 2021")])
def test_unconfirmed_model_numbers_require_agent_rewrite(chat, action, text, model):
    agent = attach_agent(chat, sending=False)
    reply = "具体型号还没核实。" if action == "partial" else "这款群里暂时没找到。"
    submit = {"action": action, "requirements": [], "selected_item_ids": []}
    result = preview(agent, text, [tool_call("search_inventory", {"query": model}),
        tool_call("submit_response", {**submit, "reply": model + "，" + reply})])
    assert result["action"] == action and model not in result["reply"]
    assert not chat.post.called and not chat.channel.calls


def test_uncertain_hard_requirement_cannot_be_reported_as_no_stock(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G", text="外观磨损明显，功能正常")
    condition = requirement("other", name="明显磨损", evidence=[{"item_id": "101", "quote": "外观磨损明显"}])
    first = {"action": "no_match", "reply": "没有符合要求的。", "selected_item_ids": [],
             "requirements": [{**condition, "status": "partial"}]}
    attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "苹果"}),
                                    tool_call("submit_response", first),
                                    tool_call("submit_response", decision(requirement("brand", "苹果"), condition))])
    demand = chat.process("找苹果，外观磨损明显的", [])
    calls = chat.recall.record(demand["id"])["agent"]["trace"]["tool_calls"]
    assert "未核实" in calls[1]["result"]["error"]
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]
