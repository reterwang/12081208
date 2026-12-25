import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from middle_platform.agent_runtime import MAX_TOOL_RESULT_CHARS
from middle_platform.alliance_recall import REPLY_KIND
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.purchase_agent import PurchaseAgent, _catalog_search, _structured_proofs
from middle_platform.server import configure_purchase_agent
from middle_platform.trade_knowledge import search_trade_knowledge
from tests.test_agent_runtime import ScriptedEndpoint, tool_call
from tests.test_group_posting_compliance import forbid_network
from tests.test_purchase_turn_context import chat
from tests.test_trade_group_patrol import ROUTE


def test_recommendation_reply_summarizes_count_and_price_range():
    reply = PurchaseAgent._recommendation_reply([
        {"title": "手机 华为 Mate X6 12G+512G 曜石黑", "price": 5200},
        {"title": "手机 华为 Mate X6 12G+256G 红色", "price": 5100},
    ])

    assert reply == "本群查到 2 台，当前在架价格约 ¥5100～¥5200，详情看下面合集。"
    assert "Mate X6" not in reply
    assert "曜石黑" not in reply


def test_recommendation_reply_removes_link_and_separator_material():
    reply = PurchaseAgent._recommendation_reply([
        {"title": "iPhone 17 https://example.invalid/a ------ #小程序 256G", "price": 6000},
    ])

    assert reply == "本群查到 1 台，当前在架价格约 ¥6000，详情看下面合集。"


def test_recommendation_reply_does_not_expose_listing_title():
    reply = PurchaseAgent._recommendation_reply([
        {"title": "华为 Pura X 12+256G", "agent_display_title": "华为 Pura X View 12+256G 幻夜黑", "price": 4980},
    ])

    assert reply == "本群查到 1 台，当前在架价格约 ¥4980，详情看下面合集。"


def test_recommendation_reply_limits_display_to_selected_short_records():
    reply = PurchaseAgent._recommendation_reply([
        {"title": f"iPhone 17 Pro {index}", "price": 5000 + index} for index in range(8)
    ])

    assert reply == "本群查到 8 台，当前在架价格约 ¥5000～¥5007，详情看下面合集。"


def requirement(field, *values, **extra):
    return {"field": field, "name": field, "values": list(values), "kind": "hard", "status": "satisfied",
            "evidence": [], **extra}


def decision(*requirements, ids=None):
    return {"action": "recommend", "reply": "已找到", "reason": "已核对", "requirements": list(requirements),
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
                 tool_call("submit_response", decision(requirement("model", "Mate X8"), requirement("capacity", "512G")))]
    result = preview(agent, "找华为matex8 512G", ([local] if local_first else []) + [company, local, *selection])
    calls = result["trace"]["tool_calls"]
    response = next(call["result"] for call in calls if call["name"] == "parse_company_device")
    assert response["resolution"] == {"status": "matched", **company_model()}
    assert response["local_catalog"] == "added"
    assert calls[-4]["result"]["resolution"] == response["resolution"]
    assert result["confirmed_devices"] == [company_model()]
    assert result["action"] == "recommend" and "我理解" not in result["reply"]
    assert result["reply"] == "本群查到 1 台，当前在架价格约 ¥2800，详情看下面合集。"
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
    assert result["action"] == "no_match" and result["reply"] == missing["reply"]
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
        tool_call("submit_response", decision(requirement("model", "Mate X8"))), tool_call("submit_response", partial)])
    calls = result["trace"]["tool_calls"]
    assert [call["result"]["resolution"]["model_id"] for call in calls[:2]] == ["1527242", "1527253"]
    assert result["action"] == "partial" and "典藏" in calls[4]["result"]["error"]
    assert not chat.channel.calls and not chat.post.called


def test_company_match_does_not_authorize_another_model_or_an_unrelated_accessory_quote(chat):
    chat.doris.external("101", "华为 Mate 8 512G 全套")
    chat.doris.external("102", "华为 Mate X8 512G", text="全国随便飞")
    chat.doris.external("103", "华为 Mate X8 512G", text="原盒配件齐全")
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.return_value = [company_model()]

    def submit(identifier, model, quote):
        proof = requirement("other", name="全套", evidence=[{"item_id": identifier, "quote": quote}])
        return tool_call("submit_response", decision(requirement("model", model), proof, ids=[identifier]))

    result = preview(agent, "找华为 Mate X8 全套", [
        tool_call("parse_company_device", {"text": "华为 Mate X8"}),
        tool_call("search_inventory", {"brand": "华为"}),
        tool_call("get_inventory_items", {"ids": ["101", "102", "103"]}),
        submit("101", "华为 Mate 8", "全套"), submit("102", "华为 Mate X8", "全国随便飞"),
        submit("103", "华为 Mate X8", "配件齐全")])
    calls = result["trace"]["tool_calls"]
    assert "品牌型号不符" in calls[3]["result"]["error"]
    assert "全套" in calls[4]["result"]["error"]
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
                                             requirement("color", "白色"))),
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
    ("找17pro 256白", "17Pro256 银色", [requirement("color", "白色", "银色")], "买家指定的颜色"),
    ("找17pro 256白", "17Pro256 银色", [requirement("color", "白色")], "无法证实 color"),
    ("只收没修过的17pro", "17Pro", [requirement("condition", name="无修", status="unverified")], "not satisfied"),
    ("找17pro", "17Pro", [requirement("condition", evidence=[{"item_id": "101", "quote": "未换屏"}])], "引文不符"),
    ("找17promax内置卡贴", "17ProMax 卡贴超薄方案", [requirement("model", "17pm")], "内置卡贴"),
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
                                             requirement("capacity", "256G"), requirement("price", price_max=3000))),
    ])
    demand = chat.process(f"需要{stated} {fragment} 256G 3000以内", [])
    record = chat.recall.record(demand["id"])
    calls = record["agent"]["trace"]["tool_calls"]
    assert calls[0]["result"]["resolution"] == {"status": "corrected", "model_id": "target", "category": "phone",
                                                 "brand": brand, "model": model}
    assert calls[1]["result"]["matching_rows"] == 1
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]
    reply = chat.channel.calls[0]["text"]
    assert reply.startswith(f"我理解您问的是{model}。\n") and "¥2800" in reply and "#小程序" in reply
    assert "？" not in reply and stated not in reply


@pytest.mark.parametrize("action", ["partial", "no_match"])
def test_agent_corrected_query_without_verified_items_keeps_explanation_and_no_link(chat, action):
    submit = {"action": action, "reply": "暂未找到符合条件的在架商品。", "requirements": [], "selected_item_ids": []}
    attach_agent(chat, model_calls=[
        tool_call("search_device_catalog", {"brand": "荣耀", "query": "Pura 70"}),
        tool_call("search_inventory", {"brand": "华为", "model": "华为 Pura 70"}),
        tool_call("submit_response", {**submit, "reply": "目前只翻到256G白色，您要的容量暂无匹配。"}),
        tool_call("submit_response", submit),
    ])
    demand = chat.process("找荣耀 Pura 70 1T", [])
    record = chat.recall.record(demand["id"])["agent"]
    assert record["action"] == action
    assert "替代商品" in record["trace"]["tool_calls"][2]["result"]["error"]
    assert chat.channel.calls[0]["text"] == "我理解您问的是华为 Pura 70。\n" + submit["reply"]
    assert not chat.post.called


def test_catalog_keeps_valid_pairs_and_never_resolves_by_first_hit_or_changed_family(chat):
    def lookup(brand, query, limit=8):
        return _catalog_search(chat.catalog, query, brand, "phone", limit, f"找{brand}{query}")["resolution"]

    assert lookup("魅族", "15 Plus")["status"] == "matched"
    assert lookup("荣耀", "荣耀 Pura 70")["status"] == "corrected"
    assert lookup("荣耀", "15 Plus", limit=1)["status"] == "unresolved"
    for fragment in ("15 Plus", "Pura 70 Pro", "Pura 71", "Pura 70S", "Mate X80", "Pura"):
        assert lookup("荣耀", fragment)["status"] == "unresolved"
    assert _catalog_search(chat.catalog, "Pura 70", "荣耀", "phone", 8, "收其他款")["resolution"]["status"] == "unresolved"
    for text in ("荣耀 Pura 700", "荣耀 Pura 70 Pro", "荣耀 Pura 70 典藏版"):
        assert _catalog_search(chat.catalog, "Pura 70", "荣耀", "phone", 8, text)["resolution"]["status"] == "unresolved"
    truncated = _catalog_search(chat.catalog, "Pura 70", "华为", "phone", 8, "收华为 Pura 70 Pro")
    assert truncated["resolution"]["status"] == "unresolved"
    paired = _catalog_search(chat.catalog, "Pura 70", "荣耀", "phone", 8, "收荣耀手机和华为Pura70")
    assert paired["resolution"]["status"] == "matched"


@pytest.mark.parametrize("brand,query", [("乙厂", "Flux 9 1T"), ("", "Flux 9"), ("甲厂", "Flux 9"),
                                        ("乙厂", "乙厂 Flux 9 16+512G"), ("乙厂", "Flux 9X")])
def test_catalog_correction_works_for_new_brands_without_device_rules(brand, query):
    model = {"brand_id": "maker", "brand": "甲厂", "model_id": "new", "model": "甲厂 Flux 9",
             "series": "Flux", "series_id": "line", "attributes": {}}
    other = {**model, "brand_id": "other", "brand": "乙厂", "model_id": "old", "model": "乙厂 Aurora 3"}
    catalog = PhoneCatalog({"records": [model, other]}, "offline")
    source = "乙厂 " + query.removeprefix("乙厂 ")
    result = _catalog_search(catalog, query, brand, "phone", 8, source)
    assert result["resolution"] == {"status": "corrected", "brand": "甲厂", "model": "甲厂 Flux 9",
                                    "category": "phone", "model_id": "new"}


def test_identical_request_follows_catalog_changes_without_a_fixed_mapping():
    def resolve(*makers):
        records = [{"brand_id": maker, "brand": maker, "model_id": maker + "-9", "model": maker + " Flux 9",
                    "series": "Flux", "series_id": "line", "attributes": {}} for maker in makers]
        records.append({**records[0], "brand_id": "乙厂", "brand": "乙厂", "model_id": "old", "model": "乙厂 Aurora 3"})
        catalog = PhoneCatalog({"records": records}, "offline")
        result = _catalog_search(catalog, "Flux 9", "", "phone", 1, "找乙厂的ＦＬＵＸ９")["resolution"]
        return result["status"], result.get("model_id")

    assert resolve("甲厂") == ("corrected", "甲厂-9")
    assert resolve("丙厂") == ("corrected", "丙厂-9")
    assert resolve("甲厂", "丙厂") == ("unresolved", None)
    assert resolve("甲厂", "乙厂", "丙厂") == ("matched", "乙厂-9")


def test_agent_never_substitutes_another_listing_or_accepts_free_text_correction(chat):
    chat.doris.external("101", "华为 Mate X5 256G")
    chat.doris.external("102", "华为 Mate X6 256G")
    wrong = decision(requirement("brand", "华为"), ids=["101"])
    right = decision(requirement("model", "华为 Mate X6"), ids=["102"])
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
    assert "目录" in calls[3]["result"]["error"] and "自由文案" in calls[4]["result"]["error"]
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["102"]
    assert "错误文案" not in chat.channel.calls[0]["text"]


def test_unresolved_pair_cannot_guess_from_inventory_or_ask_again(chat):
    chat.doris.external("101", "iPhone 15 Plus 256G")
    partial = {"action": "partial", "reply": "这次没能核实您要的具体型号。", "requirements": [], "selected_item_ids": []}
    attach_agent(chat, model_calls=[
        tool_call("search_device_catalog", {"brand": "荣耀", "query": "15 Plus"}),
        tool_call("search_inventory", {"query": "15 Plus"}),
        tool_call("get_inventory_items", {"ids": ["101"]}),
        tool_call("submit_response", decision(requirement("model", "iPhone 15 Plus"))),
        tool_call("submit_response", {**partial, "action": "no_match"}),
        tool_call("submit_response", {**partial, "reply": "请重新发一下品牌和型号。"}),
        tool_call("submit_response", partial),
    ])
    demand = chat.process("求购荣耀 15 Plus", [])
    record = chat.recall.record(demand["id"])
    assert record["state"] == "partial" and not chat.post.called
    assert all(call["result"].get("error") for call in record["agent"]["trace"]["tool_calls"][3:6])
    assert chat.channel.calls[0]["text"] == partial["reply"]


def test_incomplete_mirror_allows_corrected_partial_but_not_no_match(chat, monkeypatch):
    partial = {"action": "partial", "reply": "这批货源信息不全，还没法核实容量。", "requirements": [], "selected_item_ids": []}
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
    assert chat.channel.calls[0]["text"] == "我理解您问的是华为 Pura 70。\n" + partial["reply"]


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


def test_other_hard_requirements_share_identical_descriptions_but_still_need_a_quote(chat):
    for identifier, description in [("101", "健康度95%"), ("102", "健康度95%"), ("103", "功能正常")]:
        chat.doris.external(identifier, "iPhone 15 Pro 256G", text=description)
    evidence = [{"item_id": "101", "quote": "健康度95%"}]
    selection = decision(requirement("other", name="电池健康度至少90%", evidence=evidence), ids=["101", "102", "103"])
    attach_agent(chat, model_calls=[tool_call("search_inventory", {"brand": "苹果"}),
                                    tool_call("submit_response", selection)])
    demand = chat.process("要苹果手机，电池健康度至少90%", [])
    record = chat.recall.record(demand["id"])
    submit = record["agent"]["trace"]["tool_calls"][-1]
    assert set(submit["result"]["rejected_items"]) == {"103"}
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101", "102"]
    assert record["agent"]["requirements"][0]["evidence"] == [evidence[0], {"item_id": "102", "quote": "健康度95%"}]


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


@pytest.mark.parametrize("requested,offered,allowed", [
    ("绿", "松石绿色", True), ("粉色", "樱花粉", True), ("灰", "深空灰", True),
    ("蓝色", "暮光紫色", False), ("黑色", "白色钛金属", False), ("白色", "白玉金色", False),
])
def test_buyer_color_family_can_include_specific_finishes_but_not_another_family(requested, offered, allowed):
    rows = {"101": {"spec_color": offered, "title": offered, "raw_text": ""}}
    color = requirement("color", offered)
    if allowed:
        PurchaseAgent._check_requirements([color], rows, "找手机要" + requested, {})
        assert color["evidence"][0]["item_id"] == "101"
    else:
        with pytest.raises(ValueError, match="买家指定的颜色"):
            PurchaseAgent._check_requirements([color], rows, "找手机要" + requested, {})


def test_one_submission_keeps_only_verified_items_in_evidence_price_and_collection(chat):
    for identifier, price, text in [("101", 200000, "国行"), ("102", 220000, "国行"),
                                    ("103", 180000, "港版"), ("104", 320000, "国行"),
                                    ("105", 150000, "屏幕很干净")]:
        chat.doris.external(identifier, "iPhone 15 Pro 256G", price=price, text=text)
    chat.doris.external("106", "iPhone 15 Pro 256G", seller="99", text="国行")
    selection = decision(requirement("model", "15pro"), requirement("price", price_max=2500),
                         requirement("other", name="国行", evidence=[{"item_id": identifier, "quote": "国行"}
                                     for identifier in ["101", "102", "103", "104", "106"]]),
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
    assert "2 台，当前在架价格约 ¥2000～¥2200" in chat.channel.calls[0]["text"]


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
    assert "4 台，当前在架价格约 ¥2100～¥2400" in chat.channel.calls[0]["text"]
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
        {"item_id": reference, "quote": "整机近新"} for reference in references]), ids=references)
    agent = attach_agent(chat, model_calls=[*searches, tool_call("submit_response", selection)])
    agent.max_steps = 12
    demand = chat.process("找苹果整机近新的货", [])
    record = chat.recall.record(demand["id"])
    assert chat.recall.status()["max_picks"] is None
    assert record["stats"]["selected"] == 1001
    assert all(len(entry["evidence"]) == 1001 for entry in record["agent"]["requirements"])
    assert record["collection"]["item_ids"] == identifiers
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == identifiers
    assert len(chat.channel.calls) == 1 and "1001 台，当前在架价格约 ¥2000～¥3000" in chat.channel.calls[0]["text"]
    assert chat.recall.send_due() == 0
    with pytest.raises(IntegrationUnavailable):
        chat.recall._selected_items(record)
    with chat.pool._connect() as connection:
        connection.execute("UPDATE items SET price_fen=1 WHERE commodity_id=?", (identifiers[-1],))
    assert not chat.recall._verify_agent_items(record["candidates"], record["trade_group"], record["pool_observed_at"])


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
    agent.max_steps = 4
    pages = [tool_call("search_inventory", {"brand": "苹果", "limit": 1, "offset": offset}) for offset in (0, 1)]
    missing = {"action": "no_match", "reply": "本群暂时没有符合条件的商品。", "reason": "没查完",
               "selected_item_ids": [], "requirements": [requirement("brand", "苹果")]}
    result = preview(agent, "求购全原苹果手机", [*pages, tool_call("submit_response", missing),
                                            tool_call("submit_response", {**missing, "action": "partial"})])
    assert "未查完" in result["trace"]["tool_calls"][2]["result"]["error"]
    assert result["action"] == "partial" and not result["selected"]
    assert "核实" in result["reply"] and "没有" not in result["reply"]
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
def test_unverified_numbers_are_removed_without_resubmitting_the_decision(chat, action):
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找苹果十三 256G", [
        tool_call("search_inventory", {"brand": "苹果"}),
        tool_call("submit_response", {"action": action, "reply": "没找到符合条件的苹果13。",
                                      "requirements": [], "selected_item_ids": []})])
    assert result["action"] == action and "13" not in result["reply"]
    assert len(result["trace"]["steps"]) == 2 and not chat.post.called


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
