"""Offline group messages through real validation, mirror, collection and quote gates."""

import json
import sqlite3
from contextlib import closing
from unittest.mock import Mock

import pytest

from middle_platform.alliance_onsale import AllianceOnsalePool
from middle_platform.alliance_recall import REPLY_KIND, AllianceDemandRecall
from middle_platform.alliance_shortlink import AllianceShortlinkClient
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.doris_supply import EXTERNAL_VIEW, DorisSupplyBackend
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogTradeRecognizer
from tests.test_alliance_recall import QILIN_GROUP_NAME, completion
from tests.test_alliance_recall_flow import SyntheticDoris
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call
from tests.test_group_posting_compliance import forbid_network
from tests.test_trade_group_patrol import BUYER, ROUTE, STAFF
from tests.test_wecom_whitelist_enforcement import WhitelistHarness


MODELS = {"15Pro": ("苹果", "iPhone 15 Pro"), "17PM": ("苹果", "iPhone 17 Pro Max"),
          "15Plus": ("苹果", "iPhone 15 Plus"), "魅族15Plus": ("魅族", "魅族 15 Plus"),
          "13": ("苹果", "iPhone 13"), "小米13": ("小米", "小米 13"),
          "Mate80": ("华为", "华为 Mate 80"), "Mate X6": ("华为", "华为 Mate X6"),
          "Mate X5": ("华为", "华为 Mate X5"), "Pura 70": ("华为", "华为 Pura 70")}


def buy(name, *, requirements=None, **filters):
    brand, model = MODELS[name]
    explicit = brand in name or brand == "华为"
    intent = {"intent": "buy", "brand_source": "explicit" if explicit else "catalog", "model_name": name,
              "catalog_model_id": name, "filters": {"brand": brand, "model": model, **filters}}
    if requirements:
        intent["requirements"] = requirements
    return [tool_call("lookup_phone_models", {"query": name}), tool_call("finish", {"intents": [intent]})]


def follow(action="update"):
    return [tool_call("continue_purchase", {"action": action})]


class Conversation(WhitelistHarness):
    def __init__(self, path, database):
        super().__init__(path)
        self.routes[0]["name"] = QILIN_GROUP_NAME
        self.select("production", demand_reply=True)
        self.confirm(STAFF)
        self.approve_buyer()
        self.catalog = PhoneCatalog({"records": [{"brand_id": brand, "brand": brand, "series": "series",
            "series_id": "series", "model_id": key, "model": model, "attributes": {}}
            for key, (brand, model) in MODELS.items()]}, "offline")
        self.doris = SyntheticDoris(database)
        self.pool = AllianceOnsalePool(path / "pool.sqlite3", self.doris, self.clock, catalog=self.catalog)
        shortlink = AllianceShortlinkClient({"base_url": "https://offline.invalid", "cookie": "fixture", "timeout_seconds": 3})
        self.post = shortlink._post = Mock(side_effect=lambda path, body: {"collectionId": "812"} if path == "/collection/save"
                                          else {"link": "#小程序://侠客汇/TEST"})
        offline = DorisSupplyBackend(self.doris, None, self.clock, shortlink=shortlink)
        self.backend.product_link = offline.product_link
        self.channel.roster = lambda route: {"route": route, "members": [
            {"merchant_id": "business-" + sender, "member_id": sender, "verified": True, "current": True,
             "mentionable": True} for sender in self.members]}
        self.attach()

    def attach(self):
        self.trade.recognizer = CatalogTradeRecognizer(None, "offline", self.catalog, max_calls=4, max_tokens=1024)
        self.trade.recognizer.direct_seller_supply = False
        self.recall = self.trade.alliance_recall = AllianceDemandRecall(self.trade, self.pool, model="offline")
        self.recall.outbound.channel = self.channel
        self.trade._refresh = Mock()

    def process(self, text, responses, *, sender=BUYER, mention=True):
        self.clock.advance(2)
        self.event_sent = self.event(("@侠客联盟-AI小助手 " if mention else "") + text, sender=sender)
        receipt = self.trade.ingest(self.event_sent)
        self.clock.advance(6)
        self.recognition = self.trade.recognizer.endpoint = ScriptedModel(*responses)
        self.trade._process_batch(self.store.get("batch", receipt["batch_id"]))
        self.batch = self.store.get("batch", receipt["batch_id"])
        return next((demand for demand in self.store.list("demand") if demand.get("last_batch_id") == self.batch["id"]), None)

    def ask(self, text, responses, *, selected=(0,), replies=(), send=True):
        self.demand = self.process(text, responses)
        assert self.demand, (self.batch.get("recognition"), self.store.list("issue"))
        if self.demand["state"] == "cancelled":
            return self.demand
        assert self.pool.refresh()["available"]
        self.recall.endpoint = ScriptedModel(*(completion(json.dumps(reply)) for reply in
            (list(replies) or [{"selected": selected}, {"reply": "无法核验9999999"}, {"reply": "无法核验9999999"}])))
        record = self.recall.check(self.demand, ROUTE)
        if send:
            before = len(self.channel.calls)
            assert self.recall.send_due() == 1, (record, self.store.list(REPLY_KIND))
            assert len(self.channel.calls) == before + 1, (record, self.store.list(REPLY_KIND))
            assert self.channel.calls[-1]["quote"]["event_id"] == self.event_sent["event_id"]
            self.reply = self.store.get(REPLY_KIND, self.demand["id"])
        return record


@pytest.fixture
def chat(tmp_path):
    with closing(sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)) as database:
        yield Conversation(tmp_path, database)


def test_result_then_adjustments_do_not_invent_budget_or_repeat_event(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色 靓机")
    first = chat.ask("给我找15Pro256的机子", buy("15Pro", capacity="256G"))
    assert first["state"] == "matched" and not first["purchase_question"]
    assert "@小助手" not in first["text"] and chat.post.call_count == 2
    no_base = chat.ask("预算再加200", follow())
    assert no_base["state"] == "clarify" and "price_max" not in no_base["filters"]
    assert "预算" in no_base["text"] and chat.reply["question_count"] == 1
    assert chat.ask("预算5000以内", follow())["filters"]["price_max"] == 5000
    later = chat.ask("再加200", follow())
    assert later["filters"]["price_max"] == 5200
    assert chat.trade.ingest(chat.event_sent)["duplicate"] and not chat.recall.send_due()
    assert chat.ask("512的呢", follow())["filters"] == {**later["filters"], "capacity": "512G"}


def test_alternative_after_restart_rechecks_listing_and_keeps_confirmed_conditions(chat):
    chat.doris.external("101", "iPhone 17 Pro Max 512G 橙色 靓机 电池97", price=590000)
    first = chat.ask("17PM 512 白色 靓机", buy("17PM", capacity="512G", color="白色", condition="靓机"),
                     replies=[{"selected": [0]}, {"reply": "同款橙色的考虑吗？"}])
    assert first["state"] == "empty" and first["filters"]["color"] == "白色"
    assert "橙色" in first["text"] and "@小助手" in first["text"] and "完整" not in first["text"]
    assert not chat.post.called and chat.reply["question_count"] == 1
    chat.doris.database.execute(f"DELETE FROM {EXTERNAL_VIEW}")
    chat.doris.external("102", "iPhone 17 Pro Max 512G 橙色 靓机 电池97", price=580000)
    chat.clock.advance(86400)
    chat.restart()
    chat.attach()
    second = chat.ask("橙色发来", follow("accept"))
    assert second["filters"] == {**first["filters"], "color": "橙色"}
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["102"]
    chat.ask("电池95以上", follow())
    fourth = chat.ask("预算6000以内", follow())
    assert fourth["filters"] == {**second["filters"], "battery_min": 95, "price_max": 6000}
    fifth = chat.ask("颜色不限", follow())
    payload = json.loads(chat.recognition.requests[0]["messages"][1]["content"])
    assert len(payload["context"]["purchase_dialog"]["history"]) == 3
    assert "color" not in fifth["filters"] and fifth["filters"]["capacity"] == "512G"
    assert chat.reply["question_count"] == 1 and len(chat.store.list("demand")) == 1


def test_brand_browsing_and_sample_do_not_mix_other_groups_or_devices(chat):
    chat.doris.external("101", "华为 Mate 80 256G")
    chat.doris.external("102", "华为 Mate 80 256G")
    chat.doris.external("103", "华为 Mate X6 512G 样机", price=500000)
    chat.doris.external("104", "华为 Mate X5 512G", seller="99")
    chat.doris.external("105", "iPhone 15 Pro 256G")
    chat.doris.external("106", "华为 MatePad Pro 11 平板 256G")
    chat.recall.max_candidates = 2
    broad = chat.ask("找几台华为手机", [], selected=(0, 1))
    assert [item["id"] for item in broad["candidates"]] == ["101", "103"]
    assert "256G" in broad["text"] and "512G" in broad["text"]
    samples = chat.ask("华为折叠屏样机", [])
    assert [item["id"] for item in samples["candidates"]] == ["103"]
    assert "样机" in samples["text"]
    conflict = chat.ask("红米Mate80", [])
    assert conflict["state"] == "clarify" and "红米" in conflict["text"] and "Mate" in conflict["text"]
    assert chat.post.call_count == 4


def test_two_different_questions_then_stop_but_keep_searching(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色 电池90", price=520000)
    first = chat.ask("15Pro 256G 白色 预算5000以内", buy("15Pro", capacity="256G", color="白色", price_max=5000))
    assert "5200" in first["text"] and chat.reply["question_count"] == 1
    second = chat.ask("预算5200以内，电池95以上", follow())
    assert "90%" in second["text"] and chat.reply["question_count"] == 2
    chat.restart()
    chat.attach()
    for text in ("不要，还是原条件", "电池90以上，黑色", "预算5500以内"):
        result = chat.ask(text, follow())
        assert chat.reply["question_count"] == 2 and "？" not in result["text"] and "@小助手" not in result["text"]
    last = chat.ask("白色发来", follow())
    assert last["state"] == "matched" and last["filters"]["price_max"] == 5500


def test_new_demand_cancel_and_orphan_followup(chat):
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    second = chat.ask("再帮我找个华为Mate80", buy("Mate80"))
    assert first["demand_id"] != second["demand_id"] and "capacity" not in second["filters"]
    assert chat.ask("算了，不用了", follow("cancel"))["state"] == "cancelled"
    assert chat.store.get("demand", first["demand_id"])["state"] == "active"
    empty = tool_call("finish", {"intents": []})
    orphan = chat.ask("橙色发来", [empty, empty])
    assert orphan["state"] == "guide" and not orphan["filters"]


@pytest.mark.parametrize("name,description,fields", [
    ("15Plus", "15Plus", {}), ("魅族15Plus", "魅族15Plus", {}),
    ("13", "13 256 小花", {"capacity": "256G", "condition": "小花"}),
])
def test_apple_default_is_catalog_bound_and_respects_explicit_brand(chat, name, description, fields):
    brand, model = MODELS[name]
    record = chat.ask(description, buy(name, **fields))
    assert record["filters"] == {"brand": brand, "model": model, **fields}
    assert record["state"] == "empty" and not record["purchase_question"]


def test_no_confirmation_of_multiple_options_or_unverified_sample(chat):
    chat.doris.external("101", "华为 Mate X6 512G 靓机")
    first = chat.ask("华为折叠屏样机", [])
    assert "Mate X6" in first["text"] and "Mate X5" in first["text"] and not chat.post.called
    unclear = chat.ask("可以", follow("accept"))
    assert unclear["state"] == "clarify" and "model" not in unclear["filters"] and not chat.post.called
    refined = chat.ask("X6", follow())
    assert refined["filters"]["model"] == "华为 Mate X6" and "样机" in refined["text"]
    assert not refined["candidates"] and not chat.post.called


def test_rejection_does_not_cancel_or_offer_more_alternatives(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 橙色")
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    assert chat.reply["question_count"] == 1 and "橙色" in first["text"]
    declined = chat.ask("不要橙色，只看白色", follow("reject"))
    assert declined["filters"] == first["filters"] and "橙色" not in declined["text"]
    assert not declined["purchase_question"] and chat.reply["question_count"] == 1
    assert chat.ask("颜色不限", follow())["state"] == "matched"


def test_other_merchant_and_unmentioned_chat_do_not_participate(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 橙色")
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    empty = tool_call("finish", {"intents": []})
    chat.backend.approved.add("seller")
    for text, sender, mention in (("橙色发来", "seller", True), ("2550", BUYER, False),
                                  ("[引用消息] @侠客联盟-AI小助手 求购\n------\n橙色发来", BUYER, False),
                                  ("@所有人 黑色", BUYER, False)):
        demand = chat.process(text, [empty, empty], sender=sender, mention=mention)
        assert not json.loads(chat.recognition.requests[0]["messages"][1]["content"])["context"].get("purchase_dialog")
        assert not demand or demand.get("guide_reply") and demand["id"] != first["demand_id"]
    accepted = chat.ask("可以", follow("accept"))
    assert accepted["demand_id"] == first["demand_id"] and accepted["filters"]["color"] == "橙色"
    assert len(chat.channel.calls) == 2


def test_same_request_and_unsubmitted_draft_do_not_consume_question_budget(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 橙色")
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"), send=False)
    assert first["purchase_question"] and not chat.channel.calls
    chat.recall.outbound.channel = None
    assert chat.recall.send_due() == 1
    blocked = chat.store.get(REPLY_KIND, first["demand_id"])
    assert blocked["status"] == "blocked" and blocked["question_count"] == 0
    chat.recall.outbound.channel = chat.channel
    repeated = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    assert not repeated["purchase_question"] and chat.reply["question_count"] == 0
    assert repeated["demand_id"] == first["demand_id"] and len(chat.channel.calls) == 1
    assert chat.ask("黑色发来", follow())["purchase_question"]["target"] == "橙色"


def test_unknown_quote_never_resends_or_implies_acceptance(chat):
    chat.channel.respond = lambda action: None
    chat.doris.external("101", "iPhone 15 Pro 256G 橙色")
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    assert chat.reply["status"] == "unknown" and not chat.recall.send_due()
    assert chat.reply["question_count"] == 0 and chat.reply["unconfirmed_questions"] == 1
    chat.restart()
    chat.attach()
    assert not chat.recall.send_due()
    chat.channel.respond = None
    next_turn = chat.ask("可以", follow("accept"))
    assert next_turn["filters"] == first["filters"] and not chat.post.called
    assert not next_turn["purchase_question"] and len(chat.channel.calls) == 2


def test_late_check_manual_edit_and_changed_authorization_cannot_replay(chat):
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"), send=False)
    previous = chat.demand
    chat.ask("512的呢", follow())
    with pytest.raises(IntegrationUnavailable):
        chat.recall.check(previous, ROUTE, force=True)
    assert chat.recall.record(first["demand_id"])["filters"]["capacity"] == "512G"
    current = chat.demand
    chat.trade.decide("demand", current["id"], {"decision": "correct", "expected_version": current["_version"],
                      "filters": {**current["filters"], "color": "黑色"}}, "operator")
    assert chat.ask("预算4000以内", follow())["filters"]["color"] == "黑色"
    chat.select("production", demand_reply=False)
    empty = tool_call("finish", {"intents": []})
    chat.process("橙色发来", [empty, empty])
    chat.select("production", demand_reply=True)
    orphan = chat.ask("橙色发来", [empty, empty])
    assert orphan["state"] == "guide" and not orphan["filters"]


def test_model_failure_keeps_original_and_never_asks_to_restate(chat):
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    error = chat.ask("512的呢", [IntegrationUnavailable("offline")])
    assert error["state"] == "unavailable" and "完整" not in error["text"] and not chat.post.called
    retry = chat.ask("512的呢", follow())
    assert retry["filters"] == {**first["filters"], "capacity": "512G"}


def test_question_with_result_counts_and_includes_only_original_matches(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色")
    chat.doris.external("102", "iPhone 15 Pro 256G 橙色")
    first = chat.ask("15Pro 256G 白色，其他颜色先问我", buy("15Pro", capacity="256G", color="白色"),
                     replies=[{"selected": [0]}, {"reply": "橙色的也考虑吗？"}])
    assert first["state"] == "matched" and "橙色" in first["text"] and chat.reply["question_count"] == 1
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]
    second = chat.ask("不要，就白色", follow("reject"))
    assert second["state"] == "matched" and not second["purchase_question"] and chat.reply["question_count"] == 1


def test_catalog_conflict_is_corrected_by_brand_and_no_duplicate_question(chat):
    first = chat.ask("红米Mate80", [])
    corrected = chat.ask("华为的", follow())
    assert corrected["filters"] == {"brand": "华为", "model": "华为 Mate 80"}
    assert first["demand_id"] == corrected["demand_id"] and chat.reply["question_count"] == 1
    no_scope = chat.ask("求购", [])
    assert no_scope["state"] == "clarify" and chat.reply["question_count"] == 1
    again = chat.ask("求购", [])
    assert no_scope["demand_id"] == again["demand_id"] and not again["purchase_question"]


def test_same_stream_queued_by_ingress_order_and_manual_change_during_recognition(chat):
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    chat.store.settle("process:" + first["batch_id"], "confirmed", {})
    previous = chat.demand
    early = chat.trade.ingest(chat.event("@侠客联盟-AI小助手 预算4000以内", sender=BUYER))
    late = chat.trade.ingest(chat.event("@侠客联盟-AI小助手 预算再加200", sender=BUYER))
    chat.clock.advance(6)
    assert [row[1] for row in chat.store.pending_batch_work()] == [early["batch_id"]]
    model = ScriptedModel(*follow())

    def correct(*arguments):
        chat.trade.decide("demand", previous["id"], {"decision": "correct", "expected_version": previous["_version"],
                          "filters": {**previous["filters"], "price_max": 3800}}, "operator")
        return model.request(*arguments)

    chat.trade.recognizer.endpoint = Mock(request=correct)
    chat.trade._process_batch(chat.store.get("batch", early["batch_id"]))
    assert chat.store.get("demand", previous["id"])["filters"]["price_max"] == 3800
    assert any(issue["reason"] == "stale_purchase_turn" for issue in chat.store.list("issue"))
    assert [row[1] for row in chat.store.pending_batch_work()] == [late["batch_id"]]
    assert not chat.recall.send_due()


def test_explicit_hard_limit_and_unverified_coverage_never_suggest_a_price(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G", price=520000)
    first = chat.ask("15Pro 256G 预算不能超过5000", buy("15Pro", capacity="256G", price_max=5000))
    assert not first["purchase_question"] and "5200" not in first["text"]
    chat.doris.external("102", "iPhone 15 Pro", price=450000)
    partial = chat.ask("再帮我找15Pro 256G 预算5000以内", buy("15Pro", capacity="256G", price_max=5000))
    assert partial["state"] == "partial" and "无法核实" in partial["text"]
    assert not partial["purchase_question"] and not chat.post.called


def test_brand_choice_retains_explicit_grade_and_capacity_across_two_questions(chat):
    chat.doris.external("101", "iPhone 13 256G 小花")
    first = chat.ask("找十三、二五六G小花", [], replies=[{"reply": "你想要苹果的还是小米的？"}])
    assert "苹果" in first["text"] and "小米" in first["text"] and not chat.post.called
    assert first["filters"] == {"capacity": "256G", "condition": "小花"}
    second = chat.ask("可以", follow("accept"))
    assert second["state"] == "clarify" and chat.reply["question_count"] == 2 and not chat.post.called
    final = chat.ask("苹果的", follow())
    assert final["filters"] == {**first["filters"], "brand": "苹果", "model": "iPhone 13"}
    assert final["state"] == "matched" and chat.reply["question_count"] == 2


@pytest.mark.parametrize("title,allow", [("小花", True), ("小花 外碎", False), ("不是小花", False)])
def test_grade_adjustment_requires_listing_and_model_evidence(chat, title, allow):
    chat.doris.external("101", "iPhone 15 Pro 256G " + title)
    result = chat.ask("15Pro 256G 靓机", buy("15Pro", capacity="256G", condition="靓机"), replies=[
        {"selected": [], "condition_alternative": 0}, {"reply": "小花的能考虑吗？"}])
    assert result["state"] == "declined" and not chat.post.called
    assert ("小花" in result["text"]) is allow and chat.reply["question_count"] == int(allow)
    if allow:
        assert chat.ask("小花可以", follow("accept"))["filters"]["condition"] == "小花"


def test_sample_evidence_requires_affirmative_description(chat):
    chat.doris.external("101", "华为 Mate X6 512G", text="不是样机")
    chat.doris.external("102", "华为 Mate X6 512G", text="仅样机模式")
    chat.doris.external("103", "华为 Mate X6 512G", text="门店展示机")
    result = chat.ask("华为折叠屏样机", [])
    assert [item["id"] for item in result["candidates"]] == ["103"]


def test_group_paused_and_restarted_cannot_replay_old_check(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色")
    first = chat.ask("15Pro 256G", buy("15Pro", capacity="256G"), send=False)
    chat.select("production", demand_reply=False)
    assert not chat.recall.send_due() and not chat.post.called
    chat.select("production", demand_reply=True)
    assert not chat.recall.send_due() and not chat.channel.calls
    assert chat.store.get(REPLY_KIND, first["demand_id"])["status"] == "blocked"


def test_followup_does_not_change_the_input_gate_or_send_to_another_assistant(chat):
    first = chat.ask("15Pro 256G", buy("15Pro", capacity="256G"))
    event = chat.event("@侠客联盟-AI小助手 黑色发来", sender=BUYER)
    event["content"]["mentions"] = [{"user_id": "someone-else"}]
    receipt = chat.trade.ingest(event)
    assert not chat.store.get("batch", receipt["batch_id"]).get("assistant_mentioned")
    chat.clock.advance(10)
    updated = chat.ask("512的呢", follow())
    assert updated["filters"] == {**first["filters"], "capacity": "512G"}
    assert len(chat.channel.calls) == 2


def test_inferred_grade_cannot_substitute_for_approval_of_battery_change(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 靓机 电池88", text="边框有明显使用痕迹")
    responses = buy("15Pro", capacity="256G", condition="靓机", price_max=5500, requirements={"battery_min": 89})
    first = chat.ask("15Pro 256G 89电 5500靓机", responses, replies=[{"selected": []}])
    assert first["state"] == "empty" and not first["purchase_question"] and not chat.post.called
    second = chat.ask("预算5600以内", follow(), replies=[{"selected": [0]}, {"reply": "电池88%可以考虑吗？"}])
    assert "88%" in second["text"] and second["filters"]["battery_min"] == 89 and not chat.post.called
    accepted = chat.ask("88%可以", follow("accept"))
    assert accepted["filters"]["battery_min"] == 88 and accepted["state"] == "matched"


def test_tablet_browse_and_year_followup_never_match_a_phone(chat):
    chat.doris.external("101", "华为 MatePad Pro 11英寸 平板 2023款 256G")
    chat.doris.external("102", "华为 MatePad Pro 11英寸 平板 2024款 512G")
    chat.doris.external("103", "华为 Mate 80 512G")
    buy_tablet = tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit",
                           "filters": {"category": "tablet", "brand": "华为"}}]})
    first = chat.ask("找华为平板", [buy_tablet], selected=(0, 1))
    assert {item["id"] for item in first["candidates"]} == {"101", "102"}
    refined = chat.ask("2024款", follow())
    assert refined["filters"] == {**first["filters"], "year": "2024"}
    assert [item["id"] for item in refined["candidates"]] == ["102"]


def test_one_batch_supplement_is_a_single_turn_quoting_the_mention(chat):
    chat.ask("15Pro 256G", buy("15Pro", capacity="256G"))
    mention = chat.event("@侠客联盟-AI小助手 电池95以上", sender=BUYER)
    first = chat.trade.ingest(mention)
    supplement = chat.trade.ingest(chat.event("预算5000以内", sender=BUYER))
    assert first["batch_id"] == supplement["batch_id"]
    chat.clock.advance(6)
    chat.trade.recognizer.endpoint = ScriptedModel(*follow())
    chat.trade._process_batch(chat.store.get("batch", first["batch_id"]))
    demand, = chat.store.list("demand")
    assert demand["filters"] == {**chat.demand["filters"], "battery_min": 95, "price_max": 5000}
    assert demand["condition_version"] == 2
    chat.recall.check(demand, ROUTE)
    assert chat.recall.send_due() == 1 and not chat.recall.send_due()
    assert chat.channel.calls[-1]["quote"]["event_id"] == mention["event_id"]


def test_unrelated_mention_does_not_replace_the_current_purchase_or_solicit_details(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 橙色")
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    empty = tool_call("finish", {"intents": []})
    guide = chat.ask("在吗", [empty, empty], replies=[{"reply": "请再发完整需求"}, {"reply": "我在，找货的条件还是按之前的。"}])
    assert guide["state"] == "guide" and "之前" in guide["text"] and "完整" not in guide["text"]
    accepted = chat.ask("可以", follow("accept"))
    assert accepted["demand_id"] == first["demand_id"] and accepted["filters"]["color"] == "橙色"
    assert chat.reply["question_count"] == 1
