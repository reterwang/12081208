from unittest.mock import Mock

import pytest

from middle_platform.phone_catalog import PhoneCatalog
from tests.test_agent_runtime import tool_call
from tests.test_group_posting_compliance import forbid_network
from tests.test_purchase_agent_output import attach_agent, company_model, preview, requirement
from tests.test_purchase_turn_context import chat


XIAOMI = {"brand": "小米", "category": "phone", "models": ["小米 17 Pro Max"]}
BASE = "华为 Mate X7"
EDITION = BASE + " 典藏版"
HUAWEI = {"brand": "华为", "category": "phone", "models": [BASE]}


def submit(action, *ids, **extra):
    return tool_call("submit_response", {"action": action, "selected_item_ids": list(ids), **extra})


def xiaomi_agent(chat):
    agent = attach_agent(chat, sending=False)
    agent.company_parser = Mock()
    agent.company_parser.parse.side_effect = lambda text, timeout: [company_model(text, text, "小米", "mi")]
    return agent


@pytest.mark.parametrize("action", ["no_match", "partial"])
def test_unfinished_iphone_expansion_does_not_veto_completed_xiaomi_request(chat, action):
    for identifier in ("101", "102"):
        chat.doris.external(identifier, "iPhone 17 Pro Max 256G")
    result = preview(xiaomi_agent(chat), "帮我找一下小米17promax", [
        tool_call("find_stock", XIAOMI),
        tool_call("search_inventory", {"category": "phone", "query_any": ["17 Pro Max", "17promax"], "limit": 1}),
        submit(action),
    ])
    initial, expansion, final = [call["result"] for call in result["trace"]["tool_calls"]]
    assert initial["groups"][0]["total"] == 0 and initial["request_complete"]
    assert expansion["next_offset"] == 1 and expansion["request_complete"]
    assert final["result"]["request_complete"] and result["action"] == action
    assert "没查完" not in result["reply"] and ("暂时没有" in result["reply"]) == (action == "no_match")
    assert not chat.channel.calls and not chat.post.called


@pytest.mark.parametrize("broad", [False, True])
def test_each_original_branch_needs_all_pages_even_if_other_queries_finished(chat, monkeypatch, broad):
    for identifier in ("101", "102"):
        chat.doris.external(identifier, "小米 17 Pro Max 256G")
    chat.doris.external("103", "iPhone 17 Pro Max 256G")
    monkeypatch.setattr("middle_platform.purchase_agent.STOCK_CONTEXT_CHARS", 60)
    request = {"category": "phone"} if broad else {**XIAOMI, "models": ["小米 17", "小米 17 Pro Max"]}
    filters = {"category": "phone"} if broad else {"category": "phone", "brand": "小米", "model": "小米 17 Pro Max"}
    result = preview(xiaomi_agent(chat), "找手机" if broad else "小米17或小米17 Pro Max", [
        tool_call("find_stock", request), tool_call("search_inventory", {"brand": "苹果"}), submit("no_match"),
        tool_call("search_inventory", {**filters, "offset": 1}), submit("no_match"),
    ])
    calls = [call["result"] for call in result["trace"]["tool_calls"]]
    assert calls[0]["groups"][-1]["next_offset"] == 1 and not calls[1]["request_complete"]
    assert "未查完" in calls[2]["error"] and calls[3]["request_complete"]
    assert result["action"] == "no_match"


@pytest.mark.parametrize("stale", [True, False])
def test_empty_original_still_requires_current_complete_mirror(chat, monkeypatch, stale):
    agent = xiaomi_agent(chat)
    lookup = agent._search_inventory

    def changed_snapshot(arguments, **options):
        page = lookup(arguments, **options)
        if arguments.get("brand") == "小米":
            if stale:
                page["observed_at"] -= 1
            else:
                page["complete_mirror"] = False
        return page

    monkeypatch.setattr(agent, "_search_inventory", changed_snapshot)
    result = preview(agent, "小米17promax", [tool_call("find_stock", XIAOMI),
        tool_call("search_inventory", {"brand": "苹果"}), submit("no_match"), submit("partial")])
    calls = [call["result"] for call in result["trace"]["tool_calls"]]
    assert not calls[1]["request_complete"] and "error" in calls[2]
    assert result["action"] == "partial" and not calls[3]["result"]["request_complete"]


def huawei_agent(chat, *, catalog=True, exact=False):
    models = [BASE, EDITION] if catalog else [BASE]
    records = [{**company_model(model, str(index)), "series_id": "fold", "series": "Mate X", "attributes": {}}
               for index, model in enumerate(models, 1)]
    chat.pool.catalog = PhoneCatalog({"records": records}, "offline")
    chat.doris.external("101", EDITION + " 16G+512G", price=820000)
    if exact:
        chat.doris.external("102", BASE + " 512G", price=710000)
    agent = attach_agent(chat, sending=False)
    with chat.pool._connect() as connection:
        connection.execute("UPDATE items SET spec_brand='华为', spec_category='phone', spec_model='matex7典藏版', "
                           "spec_model_id=NULL WHERE commodity_id='101'")
    return agent


@pytest.mark.parametrize("reference", ["#1", "1", "101"])
def test_verified_collector_is_only_a_reference_and_inherits_model_scoped_price(chat, reference):
    request = {**HUAWEI, "bids": [{"model": BASE, "price_max": 8000}]}
    result = preview(huawei_agent(chat), "找华为mate x7 8000", [tool_call("find_stock", request), submit("recommend", reference)])
    primary, alternative = result["trace"]["tool_calls"][0]["result"]["groups"]
    assert primary["total"] == 0 and alternative["alternative_for"] == BASE
    assert result["action"] == "recommend" and result["similarity"] == ["model", "price"]
    model = next(item for item in result["requirements"] if item["field"] == "model")
    assert model["values"] == [BASE] and model["status"] == "missing" and not model["evidence"]
    assert EDITION in result["reply"] and "备选" in result["reply"] and "¥8200" in result["reply"]
    assert not chat.channel.calls and not chat.post.called


def test_bare_number_must_not_resolve_to_a_different_viewed_product_id(chat):
    chat.doris.external("1", "iPhone 15 Pro 128G")
    result = preview(huawei_agent(chat), "找华为 Mate X7", [
        tool_call("find_stock", HUAWEI), tool_call("get_inventory_items", {"ids": ["1"]}),
        submit("recommend", "1"), submit("recommend", "#1")])
    assert "重名" in result["trace"]["tool_calls"][2]["result"]["error"]
    assert [item["id"] for item in result["selected"]] == ["101"]


def test_collector_cannot_override_a_hard_model_ban_or_scoped_budget(chat):
    strict = requirement("model", BASE, allow_similar=False)
    budget = requirement("price", price_max=8000, applies_to={"models": [BASE]}, allow_similar=False)
    result = preview(huawei_agent(chat), "找华为 Mate X7", [
        tool_call("find_stock", HUAWEI), submit("recommend", "#1", requirements=[strict]),
        submit("recommend", "#1", requirements=[requirement("model", BASE), budget]), submit("partial")])
    assert result["action"] == "partial" and not result["selected"]
    assert all("error" in call["result"] for call in result["trace"]["tool_calls"][1:3])


@pytest.mark.parametrize("text,options", [("只要普通版", {}), ("不要典藏版", {}), ("不接受替代", {}),
                                          ("", {"allow_similar": False})])
def test_collector_cannot_bypass_customer_exclusion_by_rewriting_model(chat, text, options):
    result = preview(huawei_agent(chat), "求购华为mateX7 " + text, [
        tool_call("find_stock", {**HUAWEI, **options}), tool_call("get_inventory_items", {"ids": ["101"]}),
        submit("recommend", "101", requirements=[requirement("model", EDITION)]), submit("no_match")])
    calls = result["trace"]["tool_calls"]
    assert len(calls[0]["result"]["groups"]) == 1 and "error" in calls[2]["result"]
    assert result["action"] == "no_match" and not result["selected"]


@pytest.mark.parametrize("field,value", [("spec_model", "matex8典藏版"), ("spec_model", "matex7pro"),
                                         ("spec_model", "matex7典藏版plus"), ("spec_model", None),
                                         ("spec_model_id", "different"), ("spec_brand", "荣耀"),
                                         ("spec_category", "tablet"), ("catalog", None)])
def test_collector_requires_exact_edition_evidence_not_a_name_prefix(chat, field, value):
    agent = huawei_agent(chat, catalog=field != "catalog")
    if field != "catalog":
        with chat.pool._connect() as connection:
            connection.execute(f"UPDATE items SET {field}=? WHERE commodity_id='101'", (value,))
    result = preview(agent, "求购华为mateX7", [tool_call("find_stock", HUAWEI),
        tool_call("get_inventory_items", {"ids": ["101"]}), submit("recommend", "101"), submit("partial")])
    assert result["action"] == "partial" and not result["selected"]
    assert "error" in result["trace"]["tool_calls"][2]["result"]


@pytest.mark.parametrize("model,chosen", [(BASE, "102"), (EDITION, "101")])
def test_exact_base_and_explicit_collector_are_distinct(chat, model, chosen):
    result = preview(huawei_agent(chat, exact=True), "求购" + model, [
        tool_call("find_stock", {**HUAWEI, "models": [model]}),
        tool_call("get_inventory_items", {"ids": ["101", "102"]}), submit("recommend", "101", "102")])
    assert len(result["trace"]["tool_calls"][0]["result"]["groups"]) == 1
    assert [item["id"] for item in result["selected"]] == [chosen]
    assert not result["similarity"] and "备选" not in result["reply"]


@pytest.mark.parametrize("category", [{"category": "phone"}, {}])
def test_bulk_stock_filters_known_specs_and_price_but_keeps_missing_evidence_for_review(chat, category):
    for identifier, spec, price in [("101", "8+256", 42000), ("102", "12+256", 50000),
                                    ("103", "6+256", 39000), ("104", "8+128", 38000),
                                    ("105", "12+256", 50001), ("106", "", 35000), ("107", "8+256", 40000)]:
        chat.doris.external(identifier, "小米 13 " + spec, price=price, seller="99" if identifier == "107" else "77")
    agent = attach_agent(chat, sending=False)
    with chat.pool._connect() as connection:
        connection.execute("UPDATE items SET spec_memory=NULL WHERE commodity_id IN ('102', '106')")
    request = {**category, "memories": ["8GB", "12"], "capacities": ["256G"], "price_max": 500,
               "buyer_minimum": {"quantity": 30, "quote": "几十台"}}
    result = preview(agent, "找几十台8+256 12+256工作机，不超过500", [
        tool_call("find_stock", request), submit("recommend", "#1", "#2", "#3")])
    first, final = [call["result"] for call in result["trace"]["tool_calls"]]
    assert first["request_complete"] and first["progress"]["matched"] == first["progress"]["shown"] == 3
    assert first["progress"]["reviewed"] == 0 and first["groups"][0]["query"]["memory_any"] == ["8G", "12G"]
    assert {item["id"] for item in result["selected"]} == {"101", "102"}
    assert set(final["rejected_items"]) == {"106"}
    assert result["buyer_minimum"] == 1 and "还差" not in result["reply"] and "30 台" not in result["reply"]
    assert not chat.channel.calls and not chat.post.called


def test_review_continues_without_offsets_or_rescanning_and_keeps_agent_decisions(chat, monkeypatch):
    for identifier, text in [("101", "功能正常"), ("102", "电池鼓包"), ("103", "已换电池，功能正常")]:
        chat.doris.external(identifier, "小米 13 8+256", text=text)
    agent = attach_agent(chat, sending=False)
    monkeypatch.setattr("middle_platform.purchase_agent.STOCK_CONTEXT_CHARS", 40)
    seen_indexes = []
    read_page = agent._read_inventory_index

    def track_index(connection, index, *args):
        seen_indexes.append(index["published"])
        return read_page(connection, index, *args)

    monkeypatch.setattr(agent, "_read_inventory_index", track_index)
    result = preview(agent, "找一批小米工作机", [
        tool_call("find_stock", {"brand": "小米", "bulk": True}),
        tool_call("review_stock", {"fit": ["#1"]}),
        tool_call("review_stock", {"not_fit": ["#2"], "reason": "电池鼓包"}),
        submit("recommend", "reviewed:fit", "#1", "#2", "#3")])
    pages = [call["result"] for call in result["trace"]["tool_calls"][:-1]]
    assert len(seen_indexes) == 3 and all(index is seen_indexes[0] for index in seen_indexes)
    assert [page["progress"]["remaining"] for page in pages] == [2, 1, 0]
    assert [page["progress"]["reviewed"] for page in pages] == [0, 1, 2]
    assert [page["groups"][0]["items"][0][0] for page in pages] == ["#1", "#2", "#3"]
    assert pages[-1]["reviewed:fit"] == {"count": 1, "refs": ["#1"]}
    assert result["progress"]["reviewed"] == 3 and result["progress"]["selected"] == 2
    assert [item["id"] for item in result["selected"]] == ["101", "103"]
    assert set(result["trace"]["tool_calls"][-1]["result"]["rejected_items"]) == {"102"}


def test_overlap_reuses_full_text_and_only_counts_intersecting_ids(chat, monkeypatch):
    for identifier in ("101", "102", "103"):
        chat.doris.external(identifier, "小米 13 8+256", price=int(identifier) * 100)
    chat.doris.external("104", "iPhone 15 256G", price=9900)
    monkeypatch.setattr("middle_platform.purchase_agent.STOCK_CONTEXT_CHARS", 30)
    result = preview(attach_agent(chat, sending=False), "找小米", [
        tool_call("find_stock", {"brand": "小米"}), tool_call("search_inventory", {"price_max": 102}),
        tool_call("review_stock", {"fit": ["#1"]}), submit("recommend", "reviewed:fit", "#3")])
    first, other, last, final = [call["result"] for call in result["trace"]["tool_calls"]]
    repeated = next(item for item in other["items"] if item["item_id"] == "101")
    assert repeated["previous_ref"] == "#1" and "raw_text" not in repeated
    assert not first["request_complete"] and not other["request_complete"] and last["request_complete"]
    assert last["progress"]["matched"] == last["progress"]["shown"] == 3
    assert [row[1] for row in last["groups"][0]["items"]] == [103]
    assert final["result"]["selected_item_ids"] == ["101", "103"]


@pytest.mark.parametrize("invalid", [{"fit": ["#2"]}, {"fit": ["#1"], "uncertain": ["#1"]}, {"fit": ["101"]}])
def test_review_does_not_advance_or_record_unknown_and_conflicting_refs(chat, monkeypatch, invalid):
    for identifier in ("101", "102"):
        chat.doris.external(identifier, "小米 13 8+256")
    monkeypatch.setattr("middle_platform.purchase_agent.STOCK_CONTEXT_CHARS", 25)
    result = preview(attach_agent(chat, sending=False), "找小米", [
        tool_call("find_stock", {"brand": "小米"}), tool_call("review_stock", invalid),
        tool_call("review_stock", {}), submit("recommend", "#2", rest_not_fit=True)])
    calls = result["trace"]["tool_calls"]
    assert "error" in calls[1]["result"] and calls[2]["result"]["progress"]["reviewed"] == 0
    assert result["progress"]["pending_review"] == 1 and result["selected"][0]["id"] == "102"


@pytest.mark.parametrize("quote", ["10台", "十台"])
@pytest.mark.parametrize("complete", [True, False])
def test_minimum_is_a_goal_not_a_veto_for_structured_stock(chat, monkeypatch, quote, complete):
    for identifier in ("101", "102"):
        chat.doris.external(identifier, "小米 13 8+256")
    if not complete:
        monkeypatch.setattr("middle_platform.purchase_agent.STOCK_CONTEXT_CHARS", 30)
    request = {"category": "phone", "buyer_minimum": {"quantity": 10, "quote": quote}}
    result = preview(attach_agent(chat, sending=False), "求购手机" + quote, [
        tool_call("find_stock", request), submit("recommend", "#1", rest_not_fit=True)])
    assert result["action"] == "recommend" and result["buyer_minimum"] == 10
    assert result["request_complete"] == complete and ("还差 9 台" in result["reply"]) == complete
    assert ("先给你看" in result["reply"]) != complete
    assert result["progress"]["reviewed"] == (2 if complete else 1)


def test_bulk_keeps_older_verified_rows_after_three_recent_hits(chat):
    for number, hours in enumerate((1, 2, 3, 120), 101):
        chat.doris.external(str(number), "小米 13 8+256", created=str(int(chat.clock() - hours * 3600)))
    result = preview(attach_agent(chat, sending=False), "找一批小米手机", [
        tool_call("find_stock", {"brand": "小米", "bulk": True}), submit("recommend", "#1", "#2", "#3", "#4")])
    assert result["request_complete"] and len(result["selected"]) == 4


@pytest.mark.parametrize("strict", [False, True])
def test_specific_model_preserves_fallback_unless_explicitly_forbidden(chat, strict):
    chat.doris.external("101", "小米 17 Pro Max 256G", price=820000)
    request = {**XIAOMI, "price_max": 8000, "allow_similar": not strict}
    result = preview(xiaomi_agent(chat), "找小米17 Pro Max 8000", [tool_call("find_stock", request),
        submit("no_match") if strict else submit("recommend", "#1")])
    assert result["progress"]["matched"] == (0 if strict else 1)
    assert result["action"] == ("no_match" if strict else "recommend")
    assert result["similarity"] == ([] if strict else ["price"])


def test_progress_stops_at_snapshot_boundary_and_does_not_cross_turns(chat, monkeypatch):
    for identifier in ("101", "102"):
        chat.doris.external(identifier, "小米 13 8+256")
    agent = attach_agent(chat, sending=False)
    monkeypatch.setattr("middle_platform.purchase_agent.STOCK_CONTEXT_CHARS", 25)
    read_meta = agent._read_meta
    snapshots = iter((0, 1, 1, 1))

    def changed(connection):
        meta = read_meta(connection)
        return {**meta, "observed_at": meta["observed_at"] + next(snapshots)}

    monkeypatch.setattr(agent, "_read_meta", changed)
    first = tool_call("find_stock", {"brand": "小米"})
    result = preview(agent, "找小米", [first, tool_call("review_stock", {"not_fit": ["#1"]}),
                                       submit("no_match"), submit("partial")])
    assert result["action"] == "partial" and not result["request_complete"]
    assert "货盘已更新" in result["trace"]["tool_calls"][1]["result"]["error"]
    monkeypatch.setattr(agent, "_read_meta", read_meta)
    again = preview(agent, "找小米", [first, submit("recommend", "#1")])
    assert again["selected"][0]["id"] == "101" and again["progress"]["reviewed"] == 1


def test_oversize_stock_response_never_authorizes_unseen_items_or_no_match(chat):
    chat.doris.external("101", "小米 13 8+256")
    agent = attach_agent(chat, sending=False)
    result = preview(agent, "找小米", [
        tool_call("find_stock", {"brand": "小米", "condition": ["外观" * 16500]}),
        submit("recommend", "#1", requirements=[requirement("brand", "小米")]), submit("no_match"),
        tool_call("find_stock", {"brand": "小米"}), submit("recommend", "#1")])
    calls = [call["result"] for call in result["trace"]["tool_calls"]]
    assert "未记为已读" in calls[0]["error"] and "未读取商品详情" in calls[1]["error"] and "error" in calls[2]
    assert calls[3]["groups"][0]["items"][0][0] == "#1" and result["action"] == "recommend"


def test_exact_specs_rank_first_even_when_older_and_an_alternative_costs_less(chat, monkeypatch):
    chat.doris.external("101", "小米 17 Pro Max 128G", price=420000)
    chat.doris.external("102", "小米 17 Pro Max 256G", price=520000, created=str(int(chat.clock() - 96 * 3600)))
    monkeypatch.setattr("middle_platform.purchase_agent.STOCK_CONTEXT_CHARS", 30)
    result = preview(xiaomi_agent(chat), "小米17 Pro Max 256G", [
        tool_call("find_stock", {**XIAOMI, "capacities": ["256 GB"]}), submit("recommend", "#1")])
    assert result["progress"]["matched"] == 2 and not result["request_complete"]
    assert result["selected"][0]["id"] == "102" and not result["similarity"]


def test_final_exclusions_win_over_conflicting_selection_without_a_batch_veto(chat):
    chat.doris.external("101", "小米 13 8+256", text="电池鼓包", price=33000)
    chat.doris.external("102", "小米 13 8+256", text="无鼓包，功能正常", price=42000)
    result = preview(attach_agent(chat, sending=False), "找一批工作机 500 内", [
        tool_call("find_stock", {"category": "phone", "price_max": 500, "bulk": True, "other": ["工作机"]}),
        submit("recommend", "#2", "#1", not_fit=["#1"], reason="排除电池鼓包")])
    batch = result["trace"]["tool_calls"][0]["result"]
    assert batch["purpose"] == "工作机" and not batch["checks"]
    assert batch["逐台复核提示（非判定）"] == {"#1": ["鼓包"], "#2": ["鼓包"]}
    assert [item["id"] for item in result["selected"]] == ["102"]
    assert not result["similarity"]
    assert "¥420" in result["reply"] and "330" not in result["reply"]
    assert result["progress"]["not_fit"] == 1 and result["progress"]["reviewed"] == 2
    assert len(result["trace"]["steps"]) == 2
