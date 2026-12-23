"""Offline group messages through real validation, mirror, collection and quote gates."""

import json
import sqlite3
from contextlib import closing
from unittest.mock import Mock

import pytest

from middle_platform.alliance_onsale import AllianceOnsalePool
from middle_platform.alliance_recall import (REPLY_KIND, TRACE_KIND, AllianceDemandRecall, _mentioned_assistant,
                                             purchase_request_text)
from middle_platform.alliance_shortlink import AllianceShortlinkClient
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.doris_supply import EXTERNAL_VIEW, DorisSupplyBackend
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogTradeRecognizer
from middle_platform.wecom_group_outbound import WeComGroupOutbound
from tests.test_alliance_recall import QILIN_GROUP_NAME, completion as model_completion
from tests.test_alliance_recall_flow import SyntheticDoris
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call
from tests.test_group_posting_compliance import forbid_network
from tests.test_trade_group_patrol import BUYER, ROUTE, STAFF
from tests.test_wecom_whitelist_enforcement import WhitelistHarness


MODELS = {"15Pro": ("苹果", "iPhone 15 Pro"), "16 Pro": ("苹果", "iPhone 16 Pro"), "17PM": ("苹果", "iPhone 17 Pro Max"),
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


def complete_with_continue(name, *, action="unclear", **filters):
    brand, model = MODELS[name]
    return [tool_call("continue_purchase", {"action": action}),
            tool_call("lookup_phone_models", {"query": name}),
            tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "catalog", "catalog_model_id": name,
                "model_name": name, "filters": {"brand": brand, "model": model, **filters}}]})]


class Conversation(WhitelistHarness):
    assistant = "侠客联盟-AI小助手"
    separator = " "
    structured = False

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
        self.event_sent = self.event(("@" + self.assistant + self.separator if mention else "") + text, sender=sender)
        if mention and self.structured:
            self.event_sent["content"]["mentions"] = [{"user_id": ROUTE["account_id"], "nickname": self.assistant}]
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
        self.recall.endpoint = ScriptedModel(*(model_completion(json.dumps(reply)) for reply in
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


@pytest.mark.parametrize("preference", ["成色新点的", "成色好一点", "外观好点", "适合零售"])
def test_omitted_color_and_soft_condition_reach_ranking_without_a_question(chat, preference):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色 靓机")
    chat.doris.external("102", "iPhone 15 Pro 256G 黑色 靓机")
    record = chat.ask(f"求购苹果 15 pro 256g 白色的 {preference}", buy("15Pro", capacity="256G"))
    assert record["state"] == "matched" and not record["purchase_question"]
    assert record["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "白色"}
    ranking, = chat.recall.endpoint.requests
    assert preference in json.loads(ranking["messages"][1]["content"])["request_text"]
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]


def test_unrepaired_color_only_asks_for_color_and_accepts_the_short_answer(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色 靓机", price=350000)
    responses = buy("15Pro", capacity="256G", color="黑色")
    first = chat.ask("求购苹果15Pro 256G 白色 4000以内", [*responses, responses[-1]],
                     replies=[{"reply": "品牌和型号再确认下？"}, {"reply": "颜色按白色找，对吗？"}])
    assert first["state"] == "clarify" and first["purchase_question"]["field"] == "color"
    assert first["text"] == "颜色按白色找，对吗？再 @小助手 回「白色可以」就行。"
    assert not chat.post.called and chat.reply["question_count"] == 1
    second = chat.ask("白色可以", follow("accept"))
    assert second["state"] == "matched" and not second["purchase_question"]
    assert second["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "白色", "price_max": 4000}
    assert len(chat.store.list("demand")) == 1


def test_ambiguous_budget_keeps_other_fields_until_the_budget_is_clarified(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色 电池95", price=350000)
    first = chat.ask("求购苹果15Pro 256G 白色 89电 预算4000以内，预算4500以内", buy("15Pro"),
                     replies=[{"reply": "单台预算上限按多少元？"}])
    assert first["state"] == "clarify" and first["purchase_question"] == {"field": "price_max"}
    assert "型号" not in first["text"] and "预算上限" in first["text"] and not chat.post.called
    assert first["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "白色", "battery_min": 89}
    second = chat.ask("预算4200以内", follow())
    assert second["state"] == "matched" and second["filters"] == {**first["filters"], "price_max": 4200}


def test_wrong_battery_and_budget_clarifies_one_field_then_accepts_short_answer(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色 电池95", price=350000)
    wrong = buy("15Pro", capacity="256G", color="白色", price_max=4500,
                requirements={"battery_min": 95})[-1]
    responses = [buy("15Pro", capacity="256G")[0], wrong, wrong]
    first = chat.ask("求购苹果15Pro 256G 白色 89电 4000以内", responses,
                     replies=[{"reply": "电池下限按89%找，对吗？"}] * 3)

    assert first["state"] == "clarify" and first["purchase_question"] == {
        "field": "battery_min", "target": 89.0, "value": "89%"}
    assert "电池下限" in first["text"] and "型号" not in first["text"] and not chat.post.called
    assert first["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "256G", "color": "白色",
                                "battery_min": 89.0, "price_max": 4000.0}

    second = chat.ask("89%可以", follow("accept"))

    assert second["state"] == "matched" and second["filters"] == first["filters"]


@pytest.mark.parametrize("assistant,separator,structured", [
    ("侠客联盟-AI小助手（锦鲤、鲲鹏暂未开放）", "\u2005", True),
    ("侠客联盟AI助手", " ", False),
    ("侠客联盟AI助手（值班、手机，平板）", " ", False),
    ("侠客联盟AI助手【华为，512G 只要黑色】", "\u2005", False),
    ("侠客联盟AI助手 二组、夜班 预算8000", " ", True),
    ("侠客联盟AI助手-新备注", " ", False),
    ("侠客联盟AI助手夜班", " ", False),
    ("侠客联盟AI助手（临时值班、手机）", "", False),
    ("侠客联盟AI助手临时值班", "\u2005", False),
    ("侠客联盟AI助手", "", False),
])
def test_assistant_prefix_keeps_purchase_text_and_original_quote(chat, assistant, separator, structured):
    chat.assistant, chat.separator, chat.structured = assistant, separator, structured
    chat.doris.external("101", "iPhone 16 Pro 256G 白色", price=400000)
    first = chat.ask("我要苹果16 Pro 256G的", buy("16 Pro", capacity="256G"))
    assert first["state"] == "matched" and first["assistant_mentioned"]
    assert chat.channel.calls[-1]["quote"]["text"] == "@" + assistant + separator + "我要苹果16 Pro 256G的"
    for endpoint in (chat.recognition, chat.recall.endpoint):
        payload = json.loads(endpoint.requests[0]["messages"][1]["content"])
        assert "我要苹果16 Pro 256G的" in str(payload)
        assert not any(label in str(payload) for label in ("鲲鹏", "值班", "夜班", "新备注", "只要黑色"))
    second = chat.ask("512的呢", follow("unclear"))
    assert second["filters"] == {**first["filters"], "capacity": "512G"}
    assert second["demand_id"] == first["demand_id"]


@pytest.mark.parametrize("text,mentions", [
    ("侠客联盟AI助手 帮我找货", []), ("@其他侠客联盟AI助手 帮我找货", []),
    ("@侠客联盟AI助手（轮班） 帮我找货", [{"user_id": "another"}]),
    ("@侠客联盟AI助手 帮我找货", ["all"]),
    ("[引用消息] @侠客联盟AI助手（轮班） 求购\n------\n收到", [ROUTE["account_id"]]),
    ("[引用消息] @侠客联盟AI助手 求购\n------\n@其他人 看到没", []),
])
def test_assistant_prefix_does_not_bypass_mention_scope(text, mentions):
    assert not _mentioned_assistant(ROUTE, {"text": text, "mentions": mentions})


def test_assistant_prefix_works_with_incomplete_display_metadata():
    text = "@侠客联盟AI助手【备注可改】\u2005帮我找几台华为手机"
    assert _mentioned_assistant(ROUTE, {"text": text, "mentions": [{"nickname": "旧备注"}]})
    assert _mentioned_assistant(ROUTE, {"text": "[引用消息] 原帖\n------\n" + text})
    assert not _mentioned_assistant(ROUTE, {"text": "[引用消息] " + text + "\n------\n@其他人 谢谢",
                                            "mentions": [{"user_id": ROUTE["account_id"]}]})


@pytest.mark.parametrize("suffix,body", [
    ("", "苹果16 Pro 256G"), ("（值班，临时）-夜班 ", "帮我找货"), ("(A、B)【临时】", "512的呢"),
    ("【备注】\u2005", "要蓝色的"), (" 最新值班、只看平板\u2005", "预算4000以内"),
    ("：", "我要华为的折叠机"), ("（新备注）", "Mate 80 256G"), ("", "只要白色的"),
])
def test_note_boundaries_do_not_remove_attached_model_or_conditions(suffix, body):
    assert purchase_request_text({"text": "@侠客联盟AI助手" + suffix + body}) == body


def test_interleaved_buyers_keep_their_own_conditions_when_note_changes(chat):
    chat.backend.approved.add("seller")
    chat.assistant = "侠客联盟AI助手（轮班、晚班）"
    chat.separator = "\u2005"
    first = chat.process("我要苹果16 Pro 256G的", buy("16 Pro", capacity="256G"))
    other = chat.process("求华为Mate80 512G", buy("Mate80", capacity="512G"), sender="seller")
    chat.assistant = "侠客联盟AI助手（新批次）"
    white = chat.process("只要白色的", follow("unclear"))
    cheap = chat.process("预算4000以内", follow("unclear"), sender="seller")
    assert white["id"] == first["id"] != other["id"] == cheap["id"]
    assert white["filters"] == {**first["filters"], "color": "白色"}
    assert cheap["filters"] == {**other["filters"], "price_max": 4000}


def test_group_purchase_sequence_with_changing_assistant_note(chat):
    chat.assistant = "侠客联盟-AI小助手（锦鲤、鲲鹏暂未开放）"
    chat.separator, chat.structured = "\u2005", True
    chat.doris.external("101", "iPhone 16 Pro 256G 白色", price=400000)
    chat.doris.external("102", "iPhone 16 Pro 512G 白色", price=410000)
    chat.doris.external("103", "华为 Mate 80 256G")
    chat.doris.external("104", "华为 Mate X6 512G 样机")
    first = chat.ask("我要苹果16 Pro 256G的", buy("16 Pro", capacity="256G"))
    chat.clock.advance(2555)
    white = chat.ask("只要白色的", follow())
    assert white["filters"] == {**first["filters"], "color": "白色"}
    budget = chat.ask("预算4000以内", follow())
    assert budget["filters"] == {**white["filters"], "price_max": 4000}
    chat.assistant = "侠客联盟AI助手（暂停、请勿加价）"
    storage = chat.ask("512的呢", follow("unclear"))
    assert storage["filters"] == {**budget["filters"], "capacity": "512G"}
    assert storage["state"] == "empty" and storage["demand_id"] == first["demand_id"]
    raised = chat.ask("预算再加200", follow())
    assert raised["filters"] == {**storage["filters"], "price_max": 4200} and raised["state"] == "matched"
    clear = chat.ask("颜色不限", follow())
    assert clear["filters"] == {key: value for key, value in raised["filters"].items() if key != "color"}
    guide = chat.ask("帮我找货", [], replies=[{"reply": "想找哪个品牌或型号？"}])
    assert guide["state"] == "clarify" and not guide["filters"] and guide["demand_id"] != first["demand_id"]
    assert "型号" in guide["text"] and "@小助手" in guide["text"] and guide["feedback"]["source"] == "model_repaired"
    assert json.loads(chat.recall.endpoint.requests[0]["messages"][1]["content"])["request_text"] == "帮我找货"
    conflict = chat.ask("帮我找红米mate 80", [], replies=[{"reply": "是找华为 Mate 80，还是找红米的其他型号？"}])
    assert conflict["state"] == "clarify" and not conflict["candidates"] and "红米" in conflict["text"]
    assert conflict["feedback"]["source"] == "model_repaired" and conflict["demand_id"] != guide["demand_id"]
    broad = chat.ask("帮我找几台华为手机", [], selected=(0, 1))
    assert broad["filters"] == {"brand": "华为"} and broad["demand_id"] != conflict["demand_id"]
    assert broad["state"] == "matched" and {item["id"] for item in broad["candidates"]} == {"103", "104"}
    apple = chat.ask("给我找一些苹果的机子", [], selected=(0, 1))
    assert apple["filters"] == {"brand": "苹果"} and apple["state"] == "matched"
    foldable = chat.ask("我要华为的折叠机", [])
    assert [item["id"] for item in foldable["candidates"]] == ["104"]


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


def test_named_phone_series_does_not_use_aliases_unrelated_catalog_entries_or_other_brands(chat):
    catalog = PhoneCatalog({"records": [
        {"category": category, "brand_id": brand, "brand": brand, "series": series, "series_id": series,
         "model_id": model, "model": model, "attributes": {"小型号": ["Mate"]}}
        for category, brand, series, model in [
            ("phone", "华为", "华为·Mate系列", "华为 Mate 80"),
            ("phone", "华为", "华为·Mate系列", "华为 Mate 70"),
            ("phone", "华为", "华为·Mate X系列", "华为 Mate X6"),
            ("phone", "华为", "华为·Pura系列", "华为 Pura 70"),
            ("phone", "荣耀", "荣耀·Mate系列", "荣耀 Mate 80"),
            ("tablet", "华为", "华为·Mate系列", "MatePad Pro 11"),
        ]]}, "offline-series")
    chat.pool.catalog = chat.trade.recognizer.catalog = catalog
    for index, record in enumerate(catalog.records):
        chat.doris.external(str(101 + index), record["model"] + " 256G 电池95", price=400000)
    chat.doris.external("107", "华为 Mate 80 128G 电池95", price=350000)
    chat.doris.external("108", "华为 Mate 80 256G 电池88", price=350000)
    result = chat.ask("找华为 Mate 系列 5000以内 256 90电", [], selected=(0, 1))
    assert result["filters"] == {"brand": "华为", "capacity": "256G", "price_max": 5000, "battery_min": 90}
    assert [item["id"] for item in result["candidates"]] == ["101", "102"]
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101", "102"]


def test_iphone_series_only_expands_on_series_request_and_filters_followup(chat):
    chat.doris.external("101", "苹果15 Pro 256G 白色", price=400000)
    chat.doris.external("102", "iPhone 15 Plus 256G 白色", price=380000)
    chat.doris.external("103", "iPhone 16 Pro 256G 白色", price=390000)
    chat.doris.external("104", "iPhone 15 Plus 512G 白色", price=390000)
    chat.doris.external("105", "iPhone 15 Pro 256G 白色", price=410000, seller="99")
    chat.doris.external("106", "魅族15 Plus 256G 白色", price=200000)
    chat.doris.external("107", "苹果15 Pro 256G 黑色", price=400000)
    chat.doris.external("108", "苹果15 Pro 256G 白色", price=520000)
    series = chat.ask("找一下 iPhone 15 系列的机器，256G 白色 5000以内", [], selected=(0, 1))
    assert series["state"] == "matched" and not series["purchase_question"]
    assert [item["id"] for item in series["candidates"]] == ["102", "101"]
    assert "15 Plus" in series["text"] and "15 Pro" in series["text"]
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["102", "101"]
    narrowed = chat.ask("预算3900以内", follow())
    assert narrowed["demand_id"] == series["demand_id"] and narrowed["browse"] == series["browse"]
    assert [item["id"] for item in narrowed["candidates"]] == ["102"]
    exact = chat.ask("找15Pro 256G", buy("15Pro", capacity="256G"))
    assert not exact["browse"] and {item["id"] for item in exact["candidates"]} == {"101", "107", "108"}


@pytest.mark.parametrize("series,expected", [(True, {"101", "102"}), (False, {"101"})])
def test_explicit_android_tablet_series_preserves_generation_and_exact_base(chat, series, expected):
    chat.doris.external("101", "小米平板6 256G")
    chat.doris.external("102", "小米 Pad 6 Pro 256G")
    chat.doris.external("103", "小米 Pad 7 Pro 256G")
    chat.doris.external("104", "小米 Pad 6 Pro 128G")
    chat.doris.external("105", "小米 6 256G")
    filters = {"category": "tablet", "brand": "小米", "model": "小米 Pad 6", "capacity": "256G"}
    tablet = tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit", "filters": filters}]})
    word = "系列" if series else ""
    result = chat.ask(f"找小米平板6{word} 256G", [tablet], selected=list(range(len(expected))))
    assert result["state"] == "matched" and result["filters"] == filters
    assert {item["id"] for item in result["candidates"]} == expected
    assert set(chat.post.call_args_list[0].args[1]["selection"]["itemIds"]) == expected


def test_ipad_mini_exact_generation_keeps_capacity_and_filters_alternative(chat):
    chat.doris.external("101", "iPad mini 6 64G", price=135000)
    chat.doris.external("102", "iPad mini 7 64G", price=90000)
    chat.doris.external("103", "iPad Air 6 64G", price=110000)
    filters = {"category": "tablet", "brand": "苹果", "model": "iPad mini6", "capacity": "64G", "price_max": 1200}
    tablet = tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit", "filters": filters}]})
    first = chat.ask("找 iPad mini6 64G 1200以内", [tablet], replies=[{"reply": "预算能到1350元吗？"}])
    assert first["state"] == "empty" and first["purchase_question"]["target"] == 1350
    assert not chat.post.called and chat.reply["question_count"] == 1
    accepted = chat.ask("可以", follow("accept"))
    assert accepted["filters"] == {**filters, "price_max": 1350} and accepted["state"] == "matched"
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]


def test_ipad_mini_browse_no_stock_and_missing_listing_status_are_not_questions(chat):
    filters = {"category": "tablet", "brand": "苹果", "model": "iPad mini"}
    tablet = tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit", "filters": filters}]})
    chat.doris.external("101", "iPad mini6 64G")
    chat.doris.external("102", "iPad Air 6 64G")
    first = chat.ask("找一下 ipad mini 的机器", [tablet])
    assert first["state"] == "matched" and first["filters"] == filters
    assert chat.post.call_args_list[0].args[1]["selection"]["itemIds"] == ["101"]
    partial = chat.ask("2024款", follow(), replies=[{"reply": "目前无法确认是否符合你的要求。"}])
    assert partial["state"] == "partial" and partial["feedback"]["source"] == "model"
    assert partial["stats"]["missing_fields"] == ["year"] and "部分商品的年份还没核准" in partial["text"]
    assert "目前无法确认" in partial["text"] and not partial["purchase_question"]
    chat.doris.database.execute(f"UPDATE {EXTERNAL_VIEW} SET commodity_title='iPad Air 6 64G 2021款' WHERE commodity_id='101'")
    result = chat.ask("再查一次", follow("continue"), replies=[{"reply": "本群这批暂时没找到符合要求的，晚点可以再查。"}])
    assert result["state"] == "empty" and result["feedback"]["source"] == "model"
    assert "2024款" in result["text"] and "本群这批" in result["text"] and "@" not in result["text"]
    assert not result["purchase_question"] and chat.reply["question_count"] == 0 and chat.post.call_count == 2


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


def test_exhausted_question_limit_still_generates_a_status_without_another_question(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色 电池90", price=520000)
    chat.ask("15Pro 256G 白色 预算5000以内", buy("15Pro", capacity="256G", color="白色", price_max=5000))
    chat.ask("预算5200以内，电池95以上", follow())
    reply = "这批暂时没找到符合要求的，晚点可以再查。"
    record = chat.ask("电池96以上", follow(), replies=[{"reply": "电池能再低一点吗？"}, {"reply": reply}])
    assert record["state"] == "empty" and record["text"].endswith(reply)
    assert not record["purchase_question"] and chat.reply["question_count"] == 2
    assert record["feedback"]["source"] == "model" and not chat.post.called


def test_new_demand_cancel_and_orphan_followup(chat):
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    second = chat.ask("再帮我找个华为Mate80", buy("Mate80"))
    assert first["demand_id"] != second["demand_id"] and "capacity" not in second["filters"]
    assert chat.ask("算了，不用了", follow("cancel"))["state"] == "cancelled"
    assert chat.store.get("demand", first["demand_id"])["state"] == "active"
    empty = tool_call("finish", {"intents": []})
    orphan = chat.ask("橙色发来", [empty, empty])
    assert orphan["state"] == "guide" and not orphan["filters"]


@pytest.mark.parametrize("action", ["continue", "repeat", "update", "unclear"])
def test_complete_restatement_overrides_model_continuation_and_rechecks_inventory(chat, action):
    chat.doris.external("101", "iPhone 15 Pro 256G 白色", price=400000)
    chat.doris.external("102", "iPhone 15 Pro 256G 白色", price=410000)
    first = chat.ask("华为Mate80 512G", buy("Mate80", capacity="512G"))
    result = chat.ask("求购15 Pro 256G白色1000以内", complete_with_continue("15Pro", action=action,
                     capacity="256G", color="白色", price_max=1000), send=False)
    assert result["demand_id"] != first["demand_id"]
    assert result["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "256G",
                                  "color": "白色", "price_max": 1000}
    assert result["state"] == "empty" and not result["candidates"]
    assert chat.store.get("demand", first["demand_id"])["filters"] == {"brand": "华为", "model": "华为 Mate 80",
                                                                           "capacity": "512G"}


def test_complete_changed_request_replaces_old_conditions_but_short_edits_inherit(chat):
    first = chat.ask("15Pro 256G白色5000以内", buy("15Pro", capacity="256G", color="白色", price_max=5000))
    changed = chat.ask("另找15Pro 512G黑色3000以内", buy("15Pro", capacity="512G", color="黑色", price_max=3000), send=False)
    assert changed["demand_id"] != first["demand_id"]
    assert changed["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "512G",
                                   "color": "黑色", "price_max": 3000}
    refined = chat.ask("预算3200以内", follow("unclear"), send=False)
    assert refined["filters"] == {**changed["filters"], "price_max": 3200}
    other_model = chat.ask("华为Mate X6 512G", buy("Mate X6", capacity="512G"), send=False)
    assert other_model["demand_id"] != first["demand_id"]
    assert other_model["filters"] == {"brand": "华为", "model": "华为 Mate X6", "capacity": "512G"}


def test_complete_restatement_same_model_is_new_turn_not_repeat(chat):
    original = chat.ask("求购15Pro 256G白色5000以内", buy("15Pro", capacity="256G", color="白色", price_max=5000))
    repeated = chat.ask("求购15Pro 256G白色5000以内", buy("15Pro", capacity="256G", color="白色", price_max=5000), send=False)
    assert repeated["demand_id"] == original["demand_id"]
    assert chat.batch["recognition"]["purchase_intake"]["turn"]["action"] == "repeat"
    assert not repeated["purchase_question"]


def test_other_colors_allowed_clears_old_color_and_vague_reference_still_clarifies(chat):
    first = chat.ask("15Pro 256G白色", buy("15Pro", capacity="256G", color="白色"))
    flexible = chat.ask("其他颜色也可以", follow("unclear"), send=False)
    assert flexible["demand_id"] == first["demand_id"]
    assert flexible["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "256G"}
    vague = chat.ask("就刚才那个", follow("unclear"), replies=[{"reply": "是哪一款和什么条件？"},
                                                                    {"reply": "告诉我想找的型号就行。"}])
    assert vague["state"] == "clarify" and vague["demand_id"] == first["demand_id"]
    assert not chat.post.called


@pytest.mark.parametrize("name,description,fields", [
    ("15Plus", "15Plus", {}), ("魅族15Plus", "魅族15Plus", {}),
    ("13", "13 256 小花", {"capacity": "256G", "condition": "小花"}),
])
def test_apple_default_is_catalog_bound_and_respects_explicit_brand(chat, name, description, fields):
    brand, model = MODELS[name]
    record = chat.ask(description, buy(name, **fields))
    assert record["filters"] == {"brand": brand, "model": model, **fields}
    assert record["state"] == "empty" and not record["purchase_question"]


def test_iphone13_bad_ranking_keeps_only_verified_items_in_one_quoted_collection(chat):
    for index in range(20):
        capacity = "128G" if index % 2 else "256G"
        chat.doris.external(str(100 + index), f"苹果 iPhone 13 {capacity}", price=100000 + index * 1000)
    chat.doris.external("200", "苹果 iPhone 13 128G", seller="99")
    chat.doris.external("201", "小米13 128G")
    demand = chat.process("给我找苹果 13", buy("13"))
    assert demand["purchase_turn"] and chat.pool.refresh()["available"]
    chat.recall.endpoint = ScriptedModel(model_completion('{"selected": [}'), model_completion("not JSON"))
    record = chat.recall.check(demand, ROUTE)
    first, retry = chat.recall.endpoint.requests
    assert first["response_format"] == retry["response_format"]
    schema = first["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["selected"] == {"type": "array", "maxItems": 15,
                                                 "items": {"type": "integer", "enum": list(range(20))}}
    assert record["state"] == "matched" and record["recommendation"]["rule_fallback"]
    assert {item["id"] for item in record["candidates"]} == {str(100 + index) for index in range(20)}
    assert chat.recall.send_due() == 1 and chat.recall.send_due() == 0
    assert chat.post.call_count == 2
    collection = chat.post.call_args_list[0].args[1]
    assert collection["selection"]["itemIds"] == [item["id"] for item in record["candidates"][:15]]
    sent, = chat.channel.calls
    assert sent["quote"]["event_id"] == chat.event_sent["event_id"]
    assert "15 台" in sent["text"] and "#小程序://侠客汇/TEST" in sent["text"]


def test_grade_turn_blocks_default_collection_when_ranking_fails(chat):
    chat.doris.external("101", "苹果 iPhone 13 256G 小花")
    record = chat.ask("13 256 靓机", buy("13", capacity="256G", condition="靓机"),
                      replies=[{"selected": [1]}, {"selected": [True]}])
    first, retry = chat.recall.endpoint.requests
    schema = first["response_format"]["json_schema"]["schema"]
    assert "condition_alternative" in schema["required"]
    assert schema["properties"]["condition_alternative"]["anyOf"] == [{"type": "integer", "enum": [0]}, {"type": "null"}]
    assert first["response_format"] == retry["response_format"]
    assert record["state"] == "unavailable" and not record["recommendation"]
    assert not chat.post.called and "#小程序" not in chat.channel.calls[-1]["text"]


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


@pytest.mark.parametrize("case", ["confirmed", "different_source", "different_question", "different_version",
                                  "different_route", "sent_after_answer", "no_proof"])
def test_only_verified_previous_quote_can_ground_explicit_acceptance(chat, case):
    chat.channel.respond = lambda action: None
    chat.doris.external("101", "iPhone 15 Pro 256G 橙色")
    first = chat.ask("15Pro 256G 白色", buy("15Pro", capacity="256G", color="白色"))
    key = chat.reply["action_key"]
    attempt = chat.store.get(WeComGroupOutbound.kind, key)
    chat.store.put(WeComGroupOutbound.kind, key, {**attempt, "steps": {"quote": "unknown"}})
    trace, = chat.store.list(TRACE_KIND)
    trace["local_echo"] = {"proof": "local_echo_confirmed", "message_id": "32", "sent_at": int(chat.clock()),
                           "received_at": int(chat.clock()), "source_to_echo_ms": 6000}
    if case == "different_source":
        trace["source_event_id"] = "another"
    elif case == "different_question":
        trace["question"] = {**trace["question"], "target": "黑色"}
    elif case == "different_version":
        trace["condition_version"] += 1
    elif case == "different_route":
        trace["route"]["group_id"] = "R:other"
    elif case == "sent_after_answer":
        trace["local_echo"]["sent_at"] += 5
    elif case == "no_proof":
        trace["local_echo"].pop("proof")
    chat.store.put(TRACE_KIND, trace["id"], trace)
    chat.restart()
    chat.attach()
    assert not chat.recall.send_due() and not chat.post.called
    assert chat.store.get("demand", first["demand_id"])["filters"]["color"] == "白色"
    chat.channel.respond = None
    current = chat.ask("可以", follow("accept"))
    assert current["filters"]["color"] == ("橙色" if case == "confirmed" else "白色")
    assert chat.post.called == (case == "confirmed")
    assert chat.store.get(WeComGroupOutbound.kind, key)["status"] == "unknown"
    assert len(chat.channel.calls) == 2 and not chat.recall.send_due()


def test_explicit_brand_mismatch_cannot_be_overridden_by_model(chat):
    chat.doris.external("101", "华为 Mate 80 256G")
    corrected_filters = {"brand": "华为", "model": "华为 Mate 80", "capacity": "256G"}
    proposed = {"intent": "buy", "brand_source": "catalog", "model_name": "Mate80",
                "catalog_model_id": "Mate80", "filters": corrected_filters}
    result = chat.ask("帮我找小米的Mate80 256G", [tool_call("lookup_phone_models", {"query": "Mate80"}),
                      tool_call("finish", {"intents": [proposed]})], replies=[
                      {"reply": "找哪个品牌？"}, {"reply": "你要华为 Mate80，还是小米的其他型号？"}])
    assert result["state"] == "clarify" and not chat.post.called and not result["candidates"]
    assert "小米" in result["text"] and "Mate80" in result["text"] and "红米" not in result["text"]
    assert result["feedback"]["source"] == "model_repaired"
    corrected = chat.ask("华为的", follow())
    assert corrected["filters"] == corrected_filters and corrected["state"] == "matched"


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


def test_explicit_brand_resolves_original_model_before_delayed_echo(chat):
    chat.assistant = "侠客联盟AI助手（值班、临时）"
    chat.doris.external("101", "华为 Mate 80 256G")
    chat.doris.external("102", "华为 Mate X6 512G")
    chat.channel.respond = lambda action: None
    conflict = chat.ask("帮我找红米mate 80", [])
    assert chat.reply["status"] == "unknown" and not chat.post.called
    chat.channel.respond = None
    corrected = chat.ask("华为的", follow())
    assert corrected["demand_id"] == conflict["demand_id"]
    assert corrected["filters"] == {"brand": "华为", "model": "华为 Mate 80"}
    assert [item["id"] for item in corrected["candidates"]] == ["101"]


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


def test_explicit_hard_limit_stays_locked_but_partial_listing_can_support_a_price_question(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G", price=520000)
    first = chat.ask("15Pro 256G 预算不能超过5000", buy("15Pro", capacity="256G", price_max=5000))
    assert not first["purchase_question"] and "5200" not in first["text"]
    chat.doris.external("102", "iPhone 15 Pro", price=450000)
    partial = chat.ask("再帮我找15Pro 256G 预算5000以内", buy("15Pro", capacity="256G", price_max=5000))
    assert partial["state"] == "partial" and "无法核实" in partial["text"]
    assert partial["purchase_question"]["field"] == "price_max"
    assert partial["purchase_question"]["target"] == 5200
    assert not chat.post.called


def test_field_locks_only_block_changes_to_that_field(chat):
    from middle_platform.purchase_guidance import locked_fields

    assert locked_fields("只要白色，预算1000以内") == {"color"}
    assert locked_fields("预算不能超过5000") == {"price_max"}
    assert locked_fields("只要白色，预算不能超过5000") == {"color", "price_max"}


def test_recommendation_can_select_a_supported_nonfirst_adjustment(chat):
    chat.doris.external("101", "iPhone 15 Pro 256G 蓝色", price=360000)
    chat.doris.external("102", "iPhone 15 Pro 256G 白色", price=520000)
    result = chat.ask("15Pro 256G 白色 5000以内，其他颜色先问我", buy("15Pro", capacity="256G", color="白色", price_max=5000),
                      replies=[{"selected": [0]}, {"index": 1}, {"reply": "同款还有蓝色的，颜色能考虑吗？"}])
    assert result["purchase_question"]["field"] == "color"
    assert result["purchase_question"]["target"] == "蓝色"
    assert "蓝色" in result["text"]


@pytest.mark.parametrize("request_text,expected", [
    ("15Pro 256G 只要白色 5000以内", "price_max"),
    ("15Pro 256G 白色 预算不能超过5000", "color"),
])
def test_hard_limit_on_one_field_keeps_other_evidence_based_adjustments(chat, request_text, expected):
    chat.doris.external("101", "iPhone 15 Pro 256G 蓝色", price=360000)
    chat.doris.external("102", "iPhone 15 Pro 256G 白色", price=520000)
    result = chat.ask(request_text, buy("15Pro", capacity="256G", color="白色", price_max=5000), replies=[
        {"selected": [0]}, {"index": 0}, {"reply": "能考虑这个调整吗？"}])
    assert result["purchase_question"]["field"] == expected
    assert not chat.post.called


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
        {"selected": [], "condition_alternative": 0}, {"reply": "小花的能考虑吗？"},
        {"reply": "这批暂时没选到适合推荐的。"}])
    assert result["state"] == "declined" and not chat.post.called
    assert len(result["feedback"]["attempts"]) == (1 if allow else 2)
    assert result["feedback"]["source"] == ("model_repaired" if allow else "model")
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
    first = chat.ask("15Pro 256G 89电 5500靓机", responses, replies=[
        {"selected": []}, {"reply": "这批暂时没找到符合条件的，晚点可以再查。"}])
    assert first["state"] == "empty" and not first["purchase_question"] and not chat.post.called
    assert first["feedback"]["source"] == "model" and "88%" not in first["text"]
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
    chat.recall.endpoint = ScriptedModel(model_completion('{"reply":"暂时没找到符合要求的，稍后可以再查。"}'))
    assert chat.recall.check(demand, ROUTE)["feedback"]["source"] == "model"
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
