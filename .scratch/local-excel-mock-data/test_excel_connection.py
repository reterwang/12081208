from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
from subprocess import run as run_command
import sys
import xml.etree.ElementTree as ElementTree
import zipfile

import pytest
from openpyxl import Workbook

WORKBENCH_DIRECTORY = str(Path(__file__).resolve().parent.parent / "workbench-main-switch")
if WORKBENCH_DIRECTORY not in sys.path:
    sys.path.insert(0, WORKBENCH_DIRECTORY)

import excel_reply_backend
from excel_inventory import EXCEL_SOURCE, ExcelInventory, GOODS_HEADERS, STOCK_HEADERS, USER_CONFIG
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.inbound import extract_source_links
from middle_platform.recognition import CatalogTradeRecognizer
from middle_platform.wecom_purchase_followup import CATEGORY, SOURCE_KIND, is_followup
from middle_platform.wecom_reply_configuration import ARRIVAL_SCENARIO
from test_local_reply_backend import (ReplyHarness, install_synthetic_native_quote, save_configured_purchase,
                                     verify_configured_purchase)
from test_main_backend import deployment, rows, write_json
from test_reply_configuration_flow import configuration_payload, login, save_configuration, workbench_snapshot
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call
from tests.test_workbench_wecom_group_whitelist import submission
from tests.test_wecom_workbench_ingress import callback, wecom_workbench


SKU = "TEST-IP15P-256-BK"
LINK = USER_CONFIG["link_base"] + SKU
OTHER_SKU = "TEST-IP15P-256-SECOND"
OTHER_LINK = USER_CONFIG["link_base"] + OTHER_SKU
FILTERS = {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G", "color": "黑色", "condition": "靓机"}
SELL_TEXT = "【测试商品，不下单】\n手上有4台iPhone 15 Pro，256G，黑色，靓机，2900元一台。有需要的老板看下面商品链接。\n" + LINK
BUY_TEXT = "收一台iPhone 15 Pro，256G，黑色，靓机，预算3100元以内，有货的老板联系一下。"


def fixture_workbook(filename, *, two_products=False):
    workbook = Workbook()
    stock = workbook.active
    stock.title = "库存订单"
    goods = workbook.create_sheet("商品资料")
    for sheet, headers, values in (
        (stock, STOCK_HEADERS, (SKU, "在架", 4, "无订单", 0, "是", "未认领", "是", 1, "2026-12-08T00:00:00+08:00", "")),
        (goods, GOODS_HEADERS, (SKU, "S01", "苹果", "iPhone 15 Pro", "", "256G", "黑色", "靓机", 2900, LINK)),
    ):
        for column, header in enumerate(headers, 2):
            sheet.cell(6, column, header)
        for column, value in enumerate(values, 2):
            sheet.cell(7, column, value)
        if two_products:
            for column, value in enumerate(values, 2):
                sheet.cell(8, column, {SKU: OTHER_SKU, LINK: OTHER_LINK}.get(value, value))
        sheet.cell(9 if two_products else 8, 2, "")
    workbook.save(filename)
    workbook.close()


def fixture_cells(filename, changes):
    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    with zipfile.ZipFile(filename) as source:
        files = {info.filename: source.read(info.filename) for info in source.infolist()}
    sheet = ElementTree.fromstring(files["xl/worksheets/sheet1.xml"])
    for cell in sheet.iter("{" + namespace + "}c"):
        if cell.attrib.get("r") not in changes:
            continue
        value = changes[cell.attrib["r"]]
        for child in list(cell):
            cell.remove(child)
        if value is None:
            cell.attrib.pop("t", None)
        elif isinstance(value, str):
            cell.set("t", "inlineStr")
            ElementTree.SubElement(ElementTree.SubElement(cell, "{" + namespace + "}is"), "{" + namespace + "}t").text = value
        else:
            cell.set("t", "n")
            ElementTree.SubElement(cell, "{" + namespace + "}v").text = str(value)
    files["xl/worksheets/sheet1.xml"] = ElementTree.tostring(sheet, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(filename, "w", zipfile.ZIP_DEFLATED) as output:
        for name, content in files.items():
            output.writestr(name, content)


class ExcelHarness(ReplyHarness):
    def start(self, *, use_configured_recognizer=False, **options):
        directory = Path(self.deployment["file"]).parent
        self.excel_file = directory / "mock.xlsx"
        if not self.excel_file.exists():
            shutil.copyfile(USER_CONFIG["workbook"], self.excel_file)
        snapshot = ExcelInventory(self.excel_file).snapshot()
        write_json(directory / "excel-source.json", {"schema_version": 1, "enabled": True,
            "route": self.route, "workbook": str(self.excel_file), "goods_sha256": snapshot["goods_sha256"],
            "dataset_id": USER_CONFIG["dataset_id"], "seller_binding": "first_verified_test_post"})
        self.recognizer.direct_seller_supply = True
        self.application = excel_reply_backend.create_app(self.deployment["file"],
            members_reader=self.read_members, recognizer=None if use_configured_recognizer else self.recognizer,
            start_worker=False, **options)
        self.application.config.update(TESTING=True)
        self.client = self.application.test_client()
        self.service = self.application.extensions["trade_service"]
        self.store = self.service.store
        self.manager = self.application.extensions["workbench_bridge"]
        self.runner = self.application.extensions["local_sample_runner"]
        self.patch.setattr(self.service.test_purchase_quotes.endpoint, "request", self.submit)

    def post(self, message="new-seller-post", *, sender="second-merchant", link=LINK, filters=None, price=2900):
        text = SELL_TEXT.replace(LINK, link)
        event = self.event(message, sender=sender, text=text)
        self.recognizer.plans[text] = {"intents": [{"intent": "sell", "filters": deepcopy(FILTERS if filters is None else filters),
            "quantity": 4, "quoted_price": price, "source_links": [link], "source_message_ids": [event["event_id"]],
            "catalog_model_id": "iphone-15-pro", "model_name": "iPhone 15 Pro"}],
            "seller_intake": {"status": "recognized", "reasons": []}, "purchase_intake": {"status": "no_draft"}}
        self.ingest(event)
        self.run(30)
        return event

    def purchase(self, message="fresh-excel-purchase", *, filters=None):
        return self.buy(message, text=BUY_TEXT, filters={**FILTERS, "price_max": 3100} if filters is None else filters)[0]

    def supplies(self):
        return self.store.list("publication")

    def enable_patrol(self):
        self.deployment["config"]["local_patrol"] = {
            "enabled": True, "reminders_enabled": True, "route": deepcopy(self.route)}
        write_json(Path(self.deployment["file"]), self.deployment["config"])
        for member in self.members:
            member["nickname"] = member["member_id"]
        self.start()
        self.service.posting.classifier = lambda text: {"category": "publication", "evidence": "手上有"}
        roster = self.service.posting.roster.snapshot(self.route["group_id"])
        self.service.posting.roster.confirm({"route": self.route, "roster_revision": roster["roster_revision"],
            "expected_version": roster["version"], "employee_ids": ["employee-sender", self.route["account_id"]]},
            "synthetic-admin")
        self.clock.advance(1)


@pytest.fixture
def excel(deployment, monkeypatch):
    source = Path(deployment["file"]).with_name("synthetic-source.xlsx")
    fixture_workbook(source)
    monkeypatch.setitem(USER_CONFIG, "workbook", str(source))
    original = hashlib.sha256(source.read_bytes()).hexdigest()
    case = ExcelHarness(deployment, monkeypatch)
    yield case
    case.ordinary_send.assert_not_called()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original


@pytest.mark.parametrize("followup_case", ["both", "quote", "repeat_quote", "mention", "off", "paused_after_quote", "left_after_quote",
    "window_after_quote", "timeout", "malformed", "source_key", "internal_key", "operator_key", "wrong_key", "scope", "conversation_id", "followup_action_id", "text",
    "expires_at", "step"])
def test_actual_excel_followup_reuses_scrm_factory_and_live_step_guard(excel, tmp_path, wecom_workbench, followup_case):
    scrm_case, _ = wecom_workbench
    repeated = followup_case == "repeat_quote"
    original_stock = 1 if repeated else 2
    fixture_cells(excel.excel_file, {"D7": original_stock})
    excel.start(purchase_followup_enabled=True, use_configured_recognizer=True)
    assert isinstance(excel.service.recognizer, CatalogTradeRecognizer)
    excel.service.settings = replace(excel.service.settings, aggregate_seconds=4, unanswered_limit=3 if repeated else 1,
                                     **({"followup_daily_limit": 3} if repeated else {}))
    excel.configuration_headers = login(excel)
    save_configuration(excel, scenario="purchase_first_matched", group=True, values={"quote_enabled": True,
        "mention_enabled": False, "quote_text": "首查结果", "mention_text": "不用发"}, modes={
        "quote_enabled": "override", "mention_enabled": "override", "quote_text": "override", "mention_text": "override"})
    quote_enabled = followup_case not in {"mention", "off"}
    mention_enabled = followup_case not in {"quote", "repeat_quote", "off"}
    quote_text = "同一 SKU 库存变动" if repeated else "变动：{原消息内容}"
    save_configuration(excel, scenario=CATEGORY, group=True, values={"quote_enabled": quote_enabled,
        "mention_enabled": mention_enabled, "quote_text": quote_text, "mention_text": "{提示}"},
        modes={field: "override" for field in ("quote_enabled", "mention_enabled", "quote_text", "mention_text")},
        variables={"提示": {"mode": "override", "value": "同一 SKU 的货源有变化"}})
    response = excel.client.put("/api/workbench/bridge/wecom-group-rules/activation", headers=excel.configuration_headers,
        json={"route": excel.route, "rule": CATEGORY, "enabled": True})
    assert response.status_code == 200, response.json

    def between_steps():
        if followup_case == "paused_after_quote":
            excel.pause(True)
        elif followup_case == "left_after_quote":
            excel.members[:] = [member for member in excel.members if member["member_id"] != "sender-original"]
        elif followup_case == "window_after_quote":
            excel.clock.advance(61)

    bad_guard = followup_case if followup_case not in {"both", "quote", "repeat_quote", "mention", "off", "paused_after_quote",
                                                     "left_after_quote", "window_after_quote"} else None
    commands, seed = install_synthetic_native_quote(excel, tmp_path, followup_scrm=scrm_case.scrm, guard_fault=bad_guard,
                                                     after_followup_quote=between_steps)
    excel.clock.advance(1)
    post = excel.event("912302", sender="second-merchant", text=SELL_TEXT)
    lookup = tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"})
    model = ScriptedModel(tool_call("finish", {"intents": []}), lookup, tool_call("finish", {"intents": [{"intent": "sell", "brand_source": "catalog",
        "catalog_model_id": "iphone-15-pro", "model_name": "iPhone 15 Pro", "filters": FILTERS, "quoted_price": 2900,
        "quantity": 4, "condition_notes": ["靓机"], "source_links": [LINK], "source_message_ids": [post["event_id"]]}]}),
        lookup, tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "catalog", "catalog_model_id": "iphone-15-pro",
        "model_name": "iPhone 15 Pro", "filters": {**FILTERS, "price_max": 3100}, "quantity": 1}]}),
        tool_call("finish", {"intents": []}))
    excel.patch.setattr(excel.service.recognizer.endpoint, "request", model.request)
    seed(post)
    assert excel.ingest(post)["accepted"]
    excel.clock.advance(30)
    excel.service.run()
    excel.clock.advance(1)
    buy = excel.event("912303", text=BUY_TEXT)
    seed(buy)
    if repeated:
        with closing(scrm_case.scrm.db_connect()) as connection, connection:
            connection.execute("UPDATE messages SET raw_json=json_set(raw_json,'$.data.clientMsgId','885533') WHERE message_id=?",
                               (buy["message_id"],))
    assert excel.ingest(buy)["accepted"]
    excel.clock.advance(70)
    excel.service.run()
    row = excel.decision(buy)
    assert row["state"] == "matched", row
    assert [item[0] for item in commands] == [11035, 11068], (excel.receipt(buy), excel.requests)
    baseline, = excel.store.list(SOURCE_KIND)
    assert baseline["stock"]["sku"] == SKU and baseline["stock"]["quantity"] == original_stock
    assert not excel.guard_calls
    fixture_cells(excel.excel_file, {"D7": original_stock + 1, "J7": 2})
    excel.service.run()
    excel.clock.advance(4)
    excel.service.run()
    sent = [action for action in excel.store.actions() if is_followup(action)]
    snapshot = workbench_snapshot(excel)
    record, = snapshot["purchase_followup_records"]
    assert record["reply_plan"]["quote_target"]["event_id"] == buy["event_id"]
    assert record["reply_plan"]["mention_target"] == buy["sender_id"]
    assert record["reply_plan"]["quote_text"] == (quote_text if repeated or not quote_enabled else "变动：" + BUY_TEXT)
    if followup_case == "off":
        assert not sent and record["reason"] == "configured_disabled" and not excel.guard_calls
        assert not excel.store.get("demand", row["demand_id"])["quota"]
        return
    action, = sent
    closed_after_quote = followup_case.endswith("after_quote")
    expected = [11035] if bad_guard else [11035, 11068] if closed_after_quote else [11035] + [command for command, enabled in (
        (11068, quote_enabled), (11069, mention_enabled)) if enabled]
    assert [item[0] for item in commands[2:]] == expected, (action, excel.guard_calls)
    if not bad_guard and quote_enabled:
        assert commands[3][1]["message_id"] == buy["message_id"]
    if not bad_guard and not closed_after_quote and mention_enabled:
        assert commands[-1][1]["at_list"] == [buy["sender_id"]]
    assert excel.store.get("demand", row["demand_id"])["unanswered"] == 1
    assert action["state"] == ("unknown" if bad_guard or closed_after_quote else "submitted")
    assert record["status"] == ("partial" if closed_after_quote else "blocked" if bad_guard else "submitted")
    assert excel.store.list(SOURCE_KIND)[0]["stock"]["quantity"] == original_stock + (not bad_guard and not closed_after_quote)
    assert len(excel.guard_calls) == (1 if bad_guard or not quote_enabled or not mention_enabled or followup_case == "window_after_quote" else 2)
    excel.service.run()
    assert [item[0] for item in commands[2:]] == expected
    if not repeated:
        return

    def observe_outbound(message_id, *, quoted=True):
        account = excel.route["account_id"]
        group = excel.route["group_id"]
        event = callback(message_id, int(excel.clock()), conversation=group, sender=account, text=quote_text)
        event.update(client=78301)
        event["data"].update(direction="out", receiver=group, source="wecom_receive", event_type=2000, is_self=True)
        if quoted:
            event["data"]["quote"] = {"display_text": quote_text, "fields": [{"number": 2, "utf8": "885533"}],
                                      "status": "wire_decoded"}
        assert scrm_case.submit(event) == (200, b"ok")
        persisted, = [item for item in scrm_case.rows("messages") if item["message_id"] == message_id]
        assert persisted["direction"] == "out" and json.loads(persisted["raw_json"]) == event

    observe_outbound("912311")
    consumer = excel.service.purchase_followup
    assert consumer.inspect(action)["inspection"]["quote_message_id"] == "912311"
    fixture_cells(excel.excel_file, {"D7": 3, "J7": 3})
    excel.service.run()
    excel.clock.advance(4)
    excel.service.run()
    second, = [item for item in excel.store.actions() if is_followup(item) and item["action_key"] != action["action_key"]]
    assert second["state"] == "submitted"
    assert [item[0] for item in commands] == [11035, 11068] * 3
    assert commands[3] == commands[5] == (11068, {"conversation_id": buy["group_id"], "message_id": buy["message_id"], "text": quote_text})
    observe_outbound("912312")
    for sent_action, identifier in ((action, "912311"), (second, "912312")):
        assert consumer.inspect(sent_action)["inspection"]["quote_message_id"] == identifier
    demand = excel.store.get("demand", row["demand_id"])
    assert demand["unanswered"] == 2 and list(demand["quota"].values()) == [2]
    assert len(demand["notified_tokens"]) == 2 and not demand["pending_notification"]
    assert excel.store.list(SOURCE_KIND)[0]["stock"]["quantity"] == 3
    assert len(excel.guard_calls) == 2
    observe_outbound("912313", quoted=False)
    fixture_cells(excel.excel_file, {"D7": 4, "J7": 4})
    excel.service.run()
    excel.clock.advance(4)
    excel.service.run()
    third, = [item for item in excel.store.actions() if is_followup(item)
              and item["action_key"] not in {action["action_key"], second["action_key"]}]
    assert third["state"] == "unknown"
    assert excel.store.get("demand", row["demand_id"])["pending_notification"] == third["action_key"]
    assert len([entry for entry in scrm_case.rows("middle_platform_outbound") if entry["action_key"].startswith("wecom-purchase-followup:")]) == 2
    assert excel.store.list(SOURCE_KIND)[0]["stock"]["quantity"] == 3
    assert len(excel.guard_calls) == 2
    assert [item[0] for item in commands] == [11035, 11068] * 3


@pytest.mark.parametrize("quote_enabled,mention_enabled,fault", [(False, False, None), (True, False, None),
    (False, True, None), (True, True, None), (True, True, "missing_name"), (True, True, "wrong_receipt"),
    (True, True, "s09_enrolled")])
def test_actual_excel_arrival_freezes_and_executes_both_source_roles(excel, tmp_path, quote_enabled, mention_enabled, fault):
    missing = fault == "missing_name"
    assert "purchase_followup" not in excel.service.group_rules.available_rules
    excel.start(purchase_arrival_enabled=True, purchase_followup_enabled=fault == "s09_enrolled", use_configured_recognizer=True)
    assert isinstance(excel.service.recognizer, CatalogTradeRecognizer)
    excel.configuration_headers = login(excel)
    save_configuration(excel, scenario="purchase_first_empty", group=True, values={"quote_enabled": False, "mention_enabled": False},
                       modes={"quote_enabled": "override", "mention_enabled": "override"})
    with_name = quote_enabled and mention_enabled and not missing
    if with_name:
        for member in excel.members:
            member["nickname"] = {"sender-original": "可信买家", "second-merchant": "可信卖家"}.get(member["member_id"], "合成成员")
        roster = excel.service.posting.roster.snapshot(excel.route["group_id"])
        excel.service.posting.roster.confirm({"route": excel.route, "roster_revision": roster["roster_revision"],
            "expected_version": roster["version"], "employee_ids": ["employee-sender", excel.route["account_id"]]}, "synthetic-admin")
    mention_text = "{商户名称}" if missing else "{商户名称}：{短句}" if with_name else "{短句}"
    if quote_enabled or mention_enabled:
        save_configuration(excel, scenario=ARRIVAL_SCENARIO, group=True, values={"quote_enabled": quote_enabled,
            "mention_enabled": mention_enabled, "quote_text": "到货：{原消息内容}", "mention_text": mention_text},
            modes={"quote_enabled": "override", "mention_enabled": "override", "quote_text": "override", "mention_text": "override"},
            variables={"短句": {"mode": "override", "value": "请查看{原样} @普通文本"}})
    response = excel.client.put("/api/workbench/bridge/wecom-group-rules/activation", headers=excel.configuration_headers,
        json={"route": excel.route, "rule": "purchase_followup", "enabled": True})
    assert response.status_code == 200, response.json
    assert excel.service.settings.send_enabled is False and excel.service.group_whitelist.mode == "test"
    native, seed = install_synthetic_native_quote(excel, tmp_path, arrival=True)
    endpoint = excel.service.test_purchase_quotes.endpoint
    request = endpoint.request

    def traced_request(method, path, body):
        assert getattr(excel.store._local, "connection", None) is None
        receipt = request(method, path, body)
        return {**receipt, "purchase_sender_id": "not-the-buyer"} if fault == "wrong_receipt" else receipt

    excel.patch.setattr(endpoint, "request", traced_request)
    excel.clock.advance(1)
    buy = excel.event("812301", text=BUY_TEXT)
    post = excel.event("812302", sender="second-merchant", text=SELL_TEXT + " {保留原样}", occurred_at=excel.clock() + 71)
    model_lookup = tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"})
    model = ScriptedModel(model_lookup, tool_call("finish", {"intents": [{
        "intent": "buy", "brand_source": "catalog", "catalog_model_id": "iphone-15-pro", "model_name": "iPhone 15 Pro",
        "filters": {**FILTERS, "price_max": 3100}, "quantity": 1}]}), tool_call("finish", {"intents": []}),
        model_lookup, tool_call("finish", {"intents": [{"intent": "sell", "brand_source": "catalog",
            "catalog_model_id": "iphone-15-pro", "model_name": "iPhone 15 Pro", "filters": FILTERS,
            "quoted_price": 2900, "quantity": 4, "condition_notes": ["靓机"], "source_links": [LINK],
            "source_message_ids": [post["event_id"]]}]}))
    excel.patch.setattr(excel.service.recognizer.endpoint, "request", model.request)
    seed(buy)
    assert excel.ingest(buy)["accepted"]
    excel.clock.advance(70)
    excel.service.run()
    assert excel.decision(buy)["reason"] == "checked_group_message_supplies"
    assert not native
    excel.clock.advance(1)
    seed(post)
    assert excel.ingest(post)["accepted"]
    excel.clock.advance(30)
    excel.service.run()
    supply, = excel.supplies()
    assert supply["inventory_check"]["sku"] == SKU and len(supply["inventory_check"]["excel_sha256"]) == 64
    snapshot = workbench_snapshot(excel)
    arrival, = snapshot["arrival_push_records"]
    plan = arrival["reply_plan"]
    assert plan["quote_target"]["event_id"] == post["event_id"] and plan["mention_target"] == buy["sender_id"]
    assert arrival["without_arrival"]["reason"] == "checked_group_message_supplies"
    assert "text" not in arrival["trigger"] and arrival["receiver_visible"] is False
    rule_snapshot = excel.client.get("/api/workbench/bridge/wecom-group-rules").json
    record, = rule_snapshot["routes"][0]["records"]
    assert record["arrival_push"] == arrival
    commands = [] if missing else [command for command, enabled in ((11068, quote_enabled), (11069, mention_enabled)) if enabled]
    assert [kind for kind, _ in native] == ([11035, *commands] if commands else []), (arrival["status"], arrival["reason"], plan["reason"], excel.requests)
    if quote_enabled and not missing:
        assert native[1][1] == {"conversation_id": excel.route["group_id"], "message_id": post["message_id"],
                                "text": "到货：" + post["content"]["text"]}
    if mention_enabled and not missing:
        assert native[-1][1]["at_list"] == [buy["sender_id"]]
        assert native[-1][1]["content"] == ("可信买家：" if with_name else "") + "请查看{原样} @普通文本"
        if with_name:
            assert plan["variables"]["商户名称"] == {"value": "可信买家", "source": "verified_member_profile"}
    assert arrival["status"] == ("unknown" if fault == "wrong_receipt" else "submitted" if commands else "not_sent")
    if commands:
        assert arrival["actions"][0]["expires_at"] == excel.requests[0]["expires_at"] == excel.clock() + 60
    if fault == "wrong_receipt":
        assert {step["state"] for step in arrival["steps"].values()} == {"unknown"}
    if missing:
        assert plan["reason"] == "mention_text:variable_missing:商户名称"
    if fault == "s09_enrolled":
        baseline, = excel.store.list(SOURCE_KIND)
        assert baseline["event_id"] == buy["event_id"] and baseline["stock"]["event_id"] == post["event_id"]
        assert baseline["stock"]["price"] == 2900 and baseline["stock"]["quantity"] == 4
        assert not any(is_followup(action) for action in excel.store.actions())
    preview_path = "/api/workbench/bridge/wecom-reply-configuration/preview"
    draft = configuration_payload(excel, scenario=ARRIVAL_SCENARIO, group=True)
    preview = excel.client.post(preview_path, headers=excel.configuration_headers,
                               json={**draft, "preview_event_id": arrival["transition_id"]})
    assert preview.status_code == 200, preview.json
    assert preview.json["preview_target"]["sender_id"] == post["sender_id"]
    assert preview.json["preview_mention_target"]["sender_id"] == buy["sender_id"]
    assert excel.ingest(post)["duplicate"] is True
    excel.service.run()
    assert workbench_snapshot(excel)["arrival_push_records"] == [arrival]
    assert len(excel.requests) == bool(commands)
    if with_name and not fault:
        script = """
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {renderArrivalPush} from './middle_platform/web/workbench/admin.js';
const arrival = JSON.parse(readFileSync(0, 'utf8'));
const html = renderArrivalPush({escape: (value) => String(value ?? ''), formatTime: String}, arrival);
assert.ok(html.includes(arrival.reply_plan.quote_target.message_id));
assert.ok(html.includes(arrival.reply_plan.mention_target));
assert.ok(html.includes(arrival.reply_plan.mention_text));
assert.ok(html.includes('已提交（未验证送达）'));
"""
        fixture = tmp_path / "synthetic-arrival-ui.json"
        fixture.write_text(json.dumps(arrival), encoding="utf-8")
        with fixture.open("rb") as source:
            run_command(["node", "--input-type=module", "--eval", script], stdin=source, check=True, timeout=15)


@pytest.mark.parametrize("guard", [None, "same_second", "partial", "old_epoch", "rollback", "other_pending"])
def test_excel_uses_one_successful_current_batch_and_never_revisits_failed_admissions(excel, guard):
    fixture_workbook(excel.excel_file, two_products=True)
    excel.start(purchase_arrival_enabled=True)
    rules, store = excel.service.group_rules, excel.store
    rules.activate({"route": excel.route, "rule": "purchase_followup", "enabled": True}, "synthetic-admin")
    excel.configuration_headers = login(excel)
    save_configuration(excel, scenario="purchase_first_empty", group=True, values={"quote_enabled": False, "mention_enabled": False},
                       modes={"quote_enabled": "override", "mention_enabled": "override"})
    excel.clock.advance(1)
    buy = excel.purchase()
    excel.run(70)
    assert excel.decision(buy)["reason"] == "checked_group_message_supplies"
    excel.clock.advance(1)
    first = excel.event("seller-batch-first", sender="second-merchant", text=SELL_TEXT)
    second = excel.event("seller-batch-second", sender="second-merchant", text=SELL_TEXT.replace(LINK, OTHER_LINK),
                         occurred_at=excel.clock() + (0 if guard == "same_second" else 1))
    for post in (first, second):
        excel.recognizer.plans[post["content"]["text"]] = {"intents": [{"intent": "sell", "filters": FILTERS,
            "quantity": 4, "quoted_price": 2900, "source_links": extract_source_links(item["content"]["text"]),
            "source_message_ids": [item["event_id"]], "catalog_model_id": "iphone-15-pro", "model_name": "iPhone 15 Pro"}
            for item in (first, second)], "seller_intake": {"status": "recognized", "reasons": []}}
    excel.clock.advance(1)
    isolate = rules.isolate_purchase_source
    with excel.patch.context() as patch:
        patch.setattr(rules, "isolate_purchase_source", lambda event: False if event in (first, second) else isolate(event))
        initial = excel.ingest(second)
        assert excel.ingest(first)["batch_id"] == initial["batch_id"]
    batch_id = initial["batch_id"]
    if guard == "other_pending":
        excel.clock.advance(15)
        excel.ingest(excel.event("another-pending-batch", text="合成待处理消息"))
        excel.clock.advance(15)
    else:
        excel.clock.advance(30)

    publish = excel.service.message_supplies.publish
    put = store.put

    def faulty_publish(intent, batch, key):
        if key.endswith(":1") and guard == "partial":
            raise IntegrationUnavailable("synthetic second publication failure")
        publish(intent, batch, key)
        if key.endswith(":1") and guard == "old_epoch":
            whitelist = excel.service.group_whitelist
            for choice in ("off", "test"):
                whitelist.save(submission(whitelist.snapshot(), {excel.route["group_id"]: choice}), "synthetic-admin")

    def faulty_put(kind, identifier, body, **options):
        if guard == "rollback" and kind == "wecom_group_arrival_transition":
            assert getattr(store._local, "connection", None) is not None
            raise RuntimeError("synthetic transition persistence interruption")
        return put(kind, identifier, body, **options)

    with excel.patch.context() as patch:
        patch.setattr(excel.service.message_supplies, "publish", faulty_publish)
        patch.setattr(store, "put", faulty_put)
        excel.service.run()
    assert len(excel.supplies()) == (1 if guard == "partial" else 2)
    if guard == "partial":
        assert store.event(f"intent:{batch_id}:0:0") == {"processed": True}
        assert store.event(f"intent:{batch_id}:0:1") == {"review_required": True}
    assert store.get("batch", batch_id)["state"] == {"old_epoch": "cancelled", "rollback": "blocked"}.get(guard, "processed")
    transitions = store.list("wecom_group_arrival_transition")
    rows = store.list("wecom_group_arrival_push")
    if guard is None:
        transition, = transitions
        assert transition["match"]["event_id"] == first["event_id"]
        assert transition["without_arrival"]["reason"] == "checked_group_message_supplies"
        assert rows[0]["reply_plan"] == transition["reply_plan"]
    else:
        assert not transitions and not rows
    excel.service.run()
    assert store.list("wecom_group_arrival_transition") == transitions and not excel.requests


@pytest.mark.parametrize("filename", ["", "relative.xlsx"])
def test_workbook_source_requires_an_explicit_absolute_path(filename):
    with pytest.raises(ValueError, match="explicit absolute workbook path"):
        ExcelInventory(filename)


@pytest.mark.parametrize("branch", ["matched", "empty"])
@pytest.mark.parametrize("quote_enabled,mention_enabled", [(True, True), (True, False), (False, True), (False, False)])
def test_excel_first_check_uses_shared_configuration_and_native_receipt(excel, tmp_path, branch, quote_enabled, mention_enabled):
    if branch == "matched":
        excel.post()
    path, headers, draft = save_configured_purchase(excel, branch, quote_enabled, mention_enabled)
    calls, seed = install_synthetic_native_quote(excel, tmp_path)
    event = excel.purchase("820102")
    seed(event)
    excel.run(60)
    row, detail = verify_configured_purchase(excel, event, branch, quote_enabled, mention_enabled, calls)
    preview = excel.client.post(path + "/preview", headers=headers, json={**draft, "preview_event_id": event["event_id"]})
    assert preview.status_code == 200, preview.json
    for field in ("quote_text", "mention_text"):
        assert preview.json[field] == detail["reply_plan"][field]
    assert detail["source"] == EXCEL_SOURCE
    check = excel.store.get("match_check", row["demand_id"])
    assert check["status"] == "checked" and check["count"] == (1 if branch == "matched" else 0)
    if branch == "matched":
        version, = detail["inventory_versions"]
        assert version["sku"] == SKU and version["excel_version"] == row["matches"][0]["excel_version"]
        assert version["excel_sha256"] == hashlib.sha256(excel.excel_file.read_bytes()).hexdigest()


def test_excel_missing_trusted_name_stops_both_segments_but_keeps_checked_supply(excel):
    excel.post()
    path, headers, draft = save_configured_purchase(excel, "matched", True, True, mention_text="{商户名称}")
    preview = excel.client.post(path + "/preview", headers=headers, json=draft)
    assert preview.json["pending"] == [{"field": "mention_text", "reason": "system_field_pending_event", "variable": "商户名称"}]
    event = excel.purchase("820103")
    excel.run(60)
    row = excel.decision(event)
    assert row["state"] == "matched" and not excel.requests
    assert excel.store.get("match_check", row["demand_id"])["count"] == 1
    receipt = excel.receipt(event)
    assert receipt["status"] == "not_sent" and receipt["reason"] == "mention_text:variable_missing:商户名称"
    assert all(step["state"] == "not_sent" for step in receipt["steps"].values())


def test_excel_first_check_allows_verified_evidence_but_blocks_an_operator_claim(excel, tmp_path):
    from middle_platform.wecom_group_rules import PREVIEW_NOTICE

    excel.post()
    path, headers, draft = save_configured_purchase(excel, "matched", True, False)
    draft["values"]["quote_text"] = "{group_result}\n原求购：{原消息内容}"
    draft["values"]["mention_text"] = "{承诺}"
    draft["variables"]["承诺"] = {"mode": "override", "value": "保证有货，现有99台，可直接下单"}
    saved = excel.client.put(path, headers=headers, json=draft)
    assert saved.status_code == 200, saved.json
    draft["expected_version"] = saved.json["routes"][0]["version"]
    calls, seed = install_synthetic_native_quote(excel, tmp_path)
    event = excel.purchase("820104")
    seed(event)
    excel.run(60)
    assert [kind for kind, _ in calls] == [11035, 11068]
    sent = calls[-1][1]["text"]
    assert sent.startswith(PREVIEW_NOTICE) and LINK in sent and "4台可推荐" in sent and BUY_TEXT in sent
    assert "99台" not in sent

    draft["values"]["mention_enabled"] = True
    preview = excel.client.post(path + "/preview", headers=headers, json={**draft, "preview_event_id": event["event_id"]})
    error = {"field": "mention_text", "reason": "unverified_inventory_claim", "variable": "承诺"}
    assert preview.status_code == 200 and preview.json["errors"] == [error]
    assert excel.client.put(path, headers=headers, json=draft).status_code == 400
    config = excel.service.reply_configuration
    key = config._key(excel.route, draft["scenario"])
    excel.store.put(config.kind, key, {field: draft[field] for field in ("scenario", "route", "values", "modes", "variables")},
                    expected_version=draft["expected_version"])
    blocked = excel.purchase("820105")
    seed(blocked)
    excel.run(60)
    row = excel.decision(blocked)
    assert row["state"] == "matched" and row["matches"][0]["sku"] == SKU
    check = excel.store.get("match_check", row["demand_id"])
    assert check["status"] == "checked" and check["count"] == 1
    receipt = excel.receipt(blocked)
    assert receipt["status"] == "not_sent" and receipt["reply_plan"]["errors"] == [error]
    assert [kind for kind, _ in calls] == [11035, 11068]


def test_new_post_registers_source_specs_quantity_price_excel_and_native_purchase_quote(excel):
    source = excel.post()
    supply, = excel.supplies()
    assert supply["text"] == SELL_TEXT and supply["event_id"] == source["event_id"]
    assert supply["source_links"] == [LINK] and supply["source"] == "group_message"
    assert supply["quantity"] == 4 and supply["quoted_price"] == 2900
    assert supply["inventory_check"]["status"] == "available"
    assert supply["inventory_check"]["quantity"] == 4
    assert supply["inventory_check"]["sku"] == SKU
    assert supply["inventory_check"]["data_source"] == "sample"
    state = excel.manager.snapshot({"id": "synthetic-admin", "role": "admin"})
    assert state["readiness"]["inventory_source"] == EXCEL_SOURCE
    assert state["readiness"]["match_source"] == "registered_group_supplies"
    assert state["publications"][0]["inventory_check"]["sku"] == SKU
    assert len(excel.store.list("local_excel_mock_seller_binding")) == 1
    event = excel.purchase()
    excel.run(30)
    assert excel.decision(event)["state"] == "waiting" and not excel.requests
    excel.run(30)
    decision = excel.decision(event)
    assert decision["state"] == "matched" and len(decision["matches"]) == 1
    assert decision["matches"][0]["supply_id"] == supply["id"]
    assert decision["reply_preview"]["source"] == EXCEL_SOURCE
    assert decision["reply_preview"]["operation"] == "native_quote"
    assert LINK in excel.requests[0]["text"] and "2900元一台" in excel.requests[0]["text"]
    assert "4台可推荐" in excel.requests[0]["text"]
    assert excel.requests[0]["message_id"] == event["message_id"]
    assert excel.receipt(event)["status"] == "submitted"
    assert excel.receipt(event)["reason"] == "native_quote_submitted_not_delivered"
    assert excel.store.get("match_check", decision["demand_id"])["products"][0]["supply_id"] == supply["id"]
    assert excel.ingest(source)["duplicate"] is True
    excel.run(5)
    assert len(excel.requests) == 1 and len(excel.supplies()) == 1
    excel.assert_history_unchanged()


def test_excel_rows_do_not_become_group_supplies_without_a_new_post(excel):
    event = excel.purchase()
    excel.run(60)
    assert excel.decision(event)["state"] == "empty" and not excel.supplies()
    assert LINK not in excel.requests[0]["text"]
    excel.assert_history_unchanged()


@pytest.mark.parametrize("changes,status,decision", [
    ({"E7": "待付款", "F7": 1}, "pending", "unknown"),
    ({"E7": "待发货", "F7": 1}, "out_of_stock", "empty"),
    ({"E7": "已发货", "F7": 1}, "out_of_stock", "empty"),
    ({"E7": "已取消", "F7": 1}, "available", "matched"),
    ({"E7": "已退款", "F7": 1}, "pending", "unknown"),
    ({"D7": 0}, "out_of_stock", "empty"),
    ({"C7": "下架"}, "off_shelf", "empty"),
    ({"H7": "已认领"}, "out_of_stock", "empty"),
    ({"H7": "未知", "I7": "否"}, "pending", "unknown"),
    ({"E7": "未知", "G7": "否"}, "pending", "unknown"),
    ({"E7": "已取消", "F7": 1, "H7": "已认领"}, "out_of_stock", "empty"),
])
def test_changed_sku_is_reloaded_for_matching_without_restart(excel, changes, status, decision):
    excel.post()
    fixture_cells(excel.excel_file, {**changes, "J7": 2})
    event = excel.purchase()
    excel.run(60)
    assert excel.supplies()[0]["inventory_check"]["status"] == status
    assert excel.supplies()[0]["inventory_check"]["excel_version"] == 2
    assert excel.decision(event)["state"] == decision
    if decision == "unknown":
        assert not excel.requests and excel.receipt(event) is None
        demand = excel.store.get("demand", excel.decision(event)["demand_id"])
        assert demand["match_status"] == "unavailable" and demand["match_count"] is None
    elif decision == "empty":
        assert LINK not in excel.requests[0]["text"]


def test_available_again_uses_the_same_sku_and_publication(excel):
    excel.post()
    before, = excel.supplies()
    fixture_cells(excel.excel_file, {"E7": "待发货", "F7": 1, "J7": 2})
    excel.service.run()
    assert excel.supplies()[0]["inventory_check"]["status"] == "out_of_stock"
    fixture_cells(excel.excel_file, {"E7": "已取消", "J7": 3})
    excel.service.run()
    after, = excel.supplies()
    assert after["id"] == before["id"] and after["inventory_check"]["status"] == "available"


@pytest.mark.parametrize("change", ["pending_shipment", "native_claim", "missing_file", "blank_stock", "pause"])
def test_last_moment_change_blocks_prepared_reply(excel, change):
    source = excel.post()
    event = excel.purchase()
    excel.run(30)
    excel.clock.advance(30)
    excel.service.group_rules.run()
    assert excel.decision(event)["state"] == "matched" and not excel.requests
    if change == "pending_shipment":
        fixture_cells(excel.excel_file, {"E7": "待发货", "F7": 1, "J7": 2})
    elif change == "native_claim":
        claim = excel.event("late-native-claim", text="1")
        claim["content"]["wecom_posting"] = {"quote_status": "linked", "quoted_message_id": source["message_id"],
            "quoted_event_id": source["event_id"], "quoted_sender_id": source["sender_id"], "reply_text": "1"}
        excel.ingest(claim)
    elif change == "missing_file":
        excel.excel_file.rename(excel.excel_file.with_suffix(".unavailable"))
    elif change == "blank_stock":
        fixture_cells(excel.excel_file, {"D7": None})
    else:
        excel.pause(True)
    excel.service.test_purchase_quotes.run()
    assert not excel.requests and excel.receipt(event)["status"] == "not_sent"


def test_native_claim_completes_supply_without_excel_refresh_or_restart_reopening_it(excel):
    source = excel.post()
    claim = excel.event("native-claim", text="1")
    claim["content"]["wecom_posting"] = {"quote_status": "linked", "quoted_message_id": source["message_id"],
        "quoted_event_id": source["event_id"], "quoted_sender_id": source["sender_id"], "reply_text": "1"}
    excel.ingest(claim)
    excel.recognizer.plans["1"] = {"intents": [{"intent": "chat"}]}
    excel.run(30)
    supply, = excel.supplies()
    assert supply["state"] == "completed" and supply["end_reason"] == "native_quote_claim"
    assert supply["end_claim"]["event_id"] == claim["event_id"]
    assert supply["quantity"] == 4
    excel.service.message_supplies.refresh()
    assert excel.supplies() == [supply]
    excel.start()
    excel.run(1)
    assert excel.supplies() == [supply]
    event = excel.purchase()
    excel.run(60)
    assert excel.supplies() == [supply]
    assert excel.decision(event)["state"] == "empty"
    assert all(LINK not in request["text"] for request in excel.requests)


@pytest.mark.parametrize("failure", ["wrong_link", "wrong_specs", "wrong_price", "seller_conflict"])
def test_mismatched_source_is_pending_instead_of_inventing_stock(excel, failure):
    if failure == "seller_conflict":
        excel.post()
    excel.post("different-post", sender="sender-original" if failure == "seller_conflict" else "second-merchant",
        link=USER_CONFIG["link_base"] + "TEST-NOT-FOUND" if failure == "wrong_link" else LINK,
        filters={**FILTERS, "capacity": "512G"} if failure == "wrong_specs" else None,
        price=2800 if failure == "wrong_price" else 2900)
    supply = next(item for item in excel.supplies() if item["message_id"] == "different-post")
    assert supply["inventory_check"]["status"] == "pending"


@pytest.mark.parametrize("sender", ["employee-sender", "unknown-sender", "account-original"])
def test_unapproved_and_employee_posts_do_not_bind_or_publish(excel, sender):
    excel.post(sender=sender)
    assert not excel.supplies() and not excel.store.list("local_excel_mock_seller_binding")
    assert not excel.requests


def test_restart_preserves_supplies_and_never_replays_old_purchases(excel):
    excel.post()
    source, = excel.supplies()
    event = excel.purchase()
    excel.run(30)
    original = excel.decision(event)
    excel.start()
    excel.run(60)
    assert excel.decision(event) == original and not excel.requests
    assert excel.supplies()[0]["id"] == source["id"]
    excel.clock.advance(1)
    new_event = excel.purchase("purchase-after-restart")
    excel.run(60)
    assert excel.decision(new_event)["state"] == "matched" and len(excel.requests) == 1
    excel.assert_history_unchanged()


@pytest.mark.parametrize("restart", [False, True])
def test_pending_seller_batch_blocks_only_current_runtime(excel, restart):
    text = "出售iPhone 15 Pro 256G，黑色，1台，4500元，九成新。"
    unresolved = excel.event("unresolved-seller-post", text=text)
    excel.recognizer.plans[text] = {"intents": [], "seller_intake": {
        "status": "needs_review", "reasons": ["product_link_missing"]},
        "purchase_intake": {"status": "no_draft"}}
    accepted = excel.ingest(unresolved)
    excel.run(30)
    original = excel.store.get("batch", accepted["batch_id"])
    assert original["state"] == "blocked"
    if restart:
        excel.start()
        excel.clock.advance(1)
    excel.post()
    event = excel.purchase()
    excel.run(60)
    assert excel.decision(event)["state"] == ("matched" if restart else "unknown")
    assert len(excel.requests) == (1 if restart else 0)
    assert excel.store.get("batch", original["id"]) == original
    excel.assert_history_unchanged()


def test_historical_native_claim_still_blocks_after_restart(excel):
    source = excel.post()
    claim = excel.event("historical-native-claim", text="1")
    claim["content"]["wecom_posting"] = {"quote_status": "linked", "quoted_message_id": source["message_id"],
        "quoted_event_id": source["event_id"], "quoted_sender_id": source["sender_id"], "reply_text": "1"}
    accepted = excel.ingest(claim)
    original = excel.store.get("batch", accepted["batch_id"])
    excel.clock.advance(1)
    excel.start()
    excel.clock.advance(1)
    event = excel.purchase()
    excel.run(60)
    assert excel.supplies()[0]["inventory_check"]["native_claim_pending"] is True
    assert excel.decision(event)["state"] == "unknown" and not excel.requests
    assert excel.store.get("batch", original["id"]) == original


def test_health_is_explicit_and_direct_old_json_inventory_is_unavailable(excel):
    health = excel.client.get("/healthz").json
    assert health["local_excel_source"]["enabled"]
    assert health["local_sample_reply"]["inventory_source"] == EXCEL_SOURCE
    assert health["local_excel_source"]["match_from"] == "registered_group_supplies"
    assert str(excel.excel_file) not in json.dumps(health)
    member = excel.service.backend.resolve_member("sender-original", excel.route["group_id"])
    with pytest.raises(IntegrationUnavailable):
        excel.service.backend.query_goods(member["merchant_id"], {})
    before = {name: rows(excel.deployment["directory"] / name) for name in ("trade.sqlite3", "workbench-management.sqlite3")}
    excel_reply_backend.validate_config(excel.deployment["file"], Path(excel.deployment["file"]).with_name("excel-source.json"))
    assert before == {name: rows(excel.deployment["directory"] / name) for name in before}


def test_patrol_accepts_known_excel_test_link_without_promoting_its_authority(excel):
    excel.enable_patrol()
    event = excel.post()
    record = excel.store.get("posting_record", event["event_id"])
    assert (record["state"], record["reason"]) == ("allowed", "publication")
    reader = excel.service.posting.publication.reader
    proof = reader(excel.route, event["event_id"], [LINK])
    assert proof == {"route": excel.route, "event_id": event["event_id"], "links": [LINK],
        "status": "verified_product_link", "source": EXCEL_SOURCE, "data_source": "sample", "synthetic": True,
        "dataset_id": USER_CONFIG["dataset_id"], "basis": "known_excel_test_product_url"}
    supply, = excel.supplies()
    assert supply["inventory_check"]["data_source"] == "sample"
    assert not excel.service.posting.state()["violation_counts"]
    assert not excel.requests
    health = excel.client.get("/healthz").json["local_excel_source"]
    assert health["posting_link_check"] == "known_excel_test_product_url"
    assert health["data_source"] == "sample"


@pytest.mark.parametrize("changes,status", [
    ({"D7": 0}, "out_of_stock"),
    ({"C7": "下架"}, "off_shelf"),
    ({"E7": "未知", "G7": "否"}, "pending"),
])
def test_patrol_link_type_does_not_depend_on_inventory_availability(excel, changes, status):
    excel.enable_patrol()
    fixture_cells(excel.excel_file, {**changes, "J7": 2})
    event = excel.post()
    record = excel.store.get("posting_record", event["event_id"])
    assert (record["state"], record["reason"]) == ("allowed", "publication")
    assert excel.supplies()[0]["inventory_check"]["status"] == status
    assert not excel.service.posting.state()["violation_counts"]


@pytest.mark.parametrize("suffix", [
    USER_CONFIG["link_base"] + "TEST-UNKNOWN",
    "https://unknown.example.invalid/product/123",
    LINK + "\nhttps://unknown.example.invalid/product/123",
    LINK + "\n" + USER_CONFIG["link_base"] + "TEST-IP17PM-512",
    LINK + "\nhttp:/unparsed.example.invalid/product/123",
])
def test_patrol_unknown_multiple_or_unparsed_links_remain_review(excel, suffix):
    excel.enable_patrol()
    text = SELL_TEXT.replace(LINK, suffix)
    event = excel.event("link-review", sender="second-merchant", text=text)
    links = extract_source_links(text)
    excel.recognizer.plans[text] = {"intents": [{"intent": "sell", "filters": deepcopy(FILTERS),
        "quantity": 4, "quoted_price": 2900, "source_links": links,
        "source_message_ids": [event["event_id"]]}], "seller_intake": {"status": "recognized", "reasons": []},
        "purchase_intake": {"status": "no_draft"}}
    excel.ingest(event)
    excel.run(30)
    record = excel.store.get("posting_record", event["event_id"])
    assert (record["state"], record["reason"]) == ("review", "publication_link_unverified")
    assert excel.service.posting.publication.reader(excel.route, event["event_id"], links) is None
    assert not excel.service.posting.state()["violation_counts"]
    assert not excel.requests


@pytest.mark.parametrize("field", ["scope", "account_id", "binding_id", "group_id"])
def test_patrol_link_reader_rejects_a_different_route_without_mutation(excel, field):
    excel.enable_patrol()
    event = excel.post()
    before = {name: rows(excel.deployment["directory"] / name)
        for name in ("trade.sqlite3", "workbench-management.sqlite3")}
    route = {**excel.route, field: "R:other" if field == "group_id" else "other"}
    assert excel.service.posting.publication.reader(route, event["event_id"], [LINK]) is None
    assert before == {name: rows(excel.deployment["directory"] / name) for name in before}


@pytest.mark.parametrize("failure", ["event_id", "links", "duplicate_links", "media", "quote", "recovery"])
def test_patrol_link_reader_requires_the_accepted_original_and_exact_candidates(excel, failure):
    excel.enable_patrol()
    event = excel.event("source-bound-link", sender="second-merchant", text=SELL_TEXT)
    if failure == "media":
        event["content"]["media"] = [{"type": "image", "url": "https://unknown.example.invalid/image.png"}]
    elif failure == "quote":
        event["content"]["wecom_posting"] = {"quote_status": "unavailable"}
    elif failure == "recovery":
        event["delivery_mode"] = "recovery"
    excel.ingest(event)
    links = [LINK, LINK] if failure == "duplicate_links" else [LINK + "?other"] if failure == "links" else [LINK]
    event_id = "scrm:wecom:" + "0" * 64 if failure == "event_id" else event["event_id"]
    assert excel.service.posting.publication.reader(excel.route, event_id, links) is None
    assert not excel.supplies() and not excel.requests


def test_patrol_verified_link_does_not_bypass_existing_excel_seller_ownership(excel):
    excel.enable_patrol()
    original = excel.post()
    other = excel.post("other-seller", sender="sender-original")
    records = {event["event_id"]: excel.store.get("posting_record", event["event_id"])
        for event in (original, other)}
    assert all(record["state"] == "allowed" for record in records.values())
    supply = next(item for item in excel.supplies() if item["event_id"] == other["event_id"])
    assert supply["inventory_check"]["status"] == "pending"
    assert "归属待核" in supply["inventory_check"]["reason"]
    assert len(excel.store.list("local_excel_mock_seller_binding")) == 1
    assert not excel.requests


def test_excel_patrol_reader_is_not_installed_without_explicit_local_patrol(excel):
    assert excel.service.posting.publication.reader is None
    assert excel.client.get("/healthz").json["local_excel_source"]["posting_link_check"] == "disabled"
