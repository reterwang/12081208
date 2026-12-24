from dataclasses import replace
from unittest.mock import Mock

import pytest

from middle_platform.alliance_recall import REPLY_KIND
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.purchase_agent import PurchaseAgent, _catalog_search, _structured_proofs
from middle_platform.server import configure_purchase_agent
from tests.test_agent_runtime import ScriptedEndpoint, tool_call
from tests.test_group_posting_compliance import forbid_network
from tests.test_purchase_turn_context import chat
from tests.test_trade_group_patrol import ROUTE


def test_recommendation_reply_uses_only_selected_listing_titles_and_prices():
    reply = PurchaseAgent._recommendation_reply([
        {"title": "手机 华为 Mate X6 12G+512G 曜石黑", "price": 5200},
        {"title": "手机 华为 Mate X6 12G+256G 红色", "price": 5100},
    ])

    assert "¥5200｜手机 华为 Mate X6 12G+512G 曜石黑" in reply
    assert "¥5100｜手机 华为 Mate X6 12G+256G 红色" in reply
    assert "电池" not in reply
    assert "保修" not in reply


def test_recommendation_reply_removes_link_and_separator_material():
    reply = PurchaseAgent._recommendation_reply([
        {"title": "iPhone 17 https://example.invalid/a ------ #小程序 256G", "price": 6000},
    ])

    assert "https://" not in reply
    assert "------" not in reply
    assert "#小程序" not in reply


def test_recommendation_reply_prefers_listing_text_when_title_is_inconsistent():
    reply = PurchaseAgent._recommendation_reply([
        {"title": "华为 Pura X 12+256G", "agent_display_title": "华为 Pura X View 12+256G 幻夜黑", "price": 4980},
    ])

    assert "Pura X View" in reply
    assert "Pura X 12+256G" not in reply


def test_recommendation_reply_limits_display_to_selected_short_records():
    reply = PurchaseAgent._recommendation_reply([
        {"title": f"iPhone 17 Pro {index}", "price": 5000 + index} for index in range(8)
    ])

    assert len(reply) <= 450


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
    assert "华为 Mate X8" in result["reply"]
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
    ("找17pro 256白", "17Pro256 银色", [requirement("color", "白色", "银色")], "白色不是银色"),
    ("找17pro、17promax花机", "17ProMax 壳花右上角漏液", [requirement("model", "17pro", "17pm")], "严重瑕疵"),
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
        assert all(title in chat.channel.calls[0]["text"] for title in titles)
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
