"""Isolated persistent source to standard full seller recognition and connected UI."""
import copy
import json
import os
from dataclasses import replace
from pathlib import Path
import socket
import subprocess
from threading import Thread
import urllib.request

import pytest
from werkzeug.serving import make_server

from middle_platform.posting_compliance import wecom_event_id
from middle_platform.recognition import TradeRecognizer
from middle_platform.server import create_app
from middle_platform.workbench import create_app as create_workbench
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call
from tests.test_group_posting_compliance import PostingBackend
from tests.test_seller_intake import ITEM_15, ITEM_16, LINK_15, LINK_16, seller_intent
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, BUYER, GROUP, ORIGIN, _LocalResponse, callback, wecom_workbench


PASSWORD = "synthetic-seller-password"


class SellerCase:
    def __init__(self, source, patch, directory, *, catalog_available=True):
        self.source, self.patch, self.directory = source, patch, directory
        self.case = source.trade
        self.clock = self.case.clock
        route = {"scope": self.case.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
        self.routes_file = directory / "trusted-routes.json"
        self.routes_file.write_text(json.dumps([{"route": route, "name": "Synthetic seller group"}]), encoding="utf-8")
        catalog_file = directory / "seller-catalog.json"
        if catalog_available:
            catalog_file.write_text(json.dumps({"records": [
                {"brand_id": "apple", "brand": "苹果", "series_id": "iphone", "series": "iPhone",
                 "model_id": identifier, "model": model, "attributes": {}}
                for identifier, model in (("apple-15-pro", "iPhone 15 Pro"), ("apple-16-pro", "iPhone 16 Pro"))
            ]}, ensure_ascii=False), encoding="utf-8")
        self.settings = replace(self.case.settings, runtime_mode="full", runtime_source="synthetic",
            phone_catalog_file=str(catalog_file), wecom_group_mode="production", wecom_group_routes_file=str(self.routes_file),
            model_name="synthetic-full-seller", model_max_calls=5, send_enabled=False, reply_planning_enabled=False)
        self.model = ScriptedModel()
        patch.setattr("middle_platform.server.JsonEndpoint.request", self.model.request)
        self.backend = PostingBackend()
        patch.setattr(self.backend, "execute", source.forbidden)
        self.reads = []
        self.adapters = {"backend": self.backend, "messenger": self.case.messenger,
                         "clock": self.clock, "group_product_reader": self.reader}
        self.start()
        patch.setattr(urllib.request.OpenerDirector, "open", lambda opener, request, timeout=None: self.loopback(opener, request, timeout))
        source.scrm.CONFIG.update(MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous", MIDDLE_PLATFORM_WECOM_SENDER="",
                                  MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="")
        patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
        self.frontend_app = create_workbench(directory / "connected-seller", mode="connected", remote_url=ORIGIN,
            remote_username=self.settings.operator_id, remote_password_file=self.settings.operator_key_file,
            users={"admin": {"password": PASSWORD, "role": "admin"}})
        self.frontend = self.frontend_app.test_client()
        login = self.frontend.post("/api/session", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 200
        self.csrf = {"X-CSRF-Token": login.json["csrf"]}
        path = "/api/workbench/wecom-group-whitelist"
        current_response = self.frontend.get(path)
        assert current_response.status_code == 200, current_response.text
        current = current_response.json
        saved = self.frontend.put(path, headers=self.csrf, json={"expected_version": current["version"],
            "route_revision": current["route_revision"], "selections": [{"route": route, "category": "production"}]})
        assert saved.status_code == 200, saved.text
        assert source.deliver_once() is False
        self.serial = 980000

    def reader(self, key):
        self.reads.append(copy.deepcopy(key))
        return None

    def start(self):
        self.case.application = create_app(self.settings, notifications=self.case.notifications, trade_adapters=self.adapters)
        self.case.settings, self.case.client = self.settings, self.case.application.test_client()
        self.case.service = self.case.application.extensions["trade_service"]
        self.case.store = self.case.service.store
        self.case.login()
        assert type(self.case.service.recognizer) is TradeRecognizer
        assert self.case.service.clock is self.clock

    def loopback(self, _opener, request, timeout=None):
        assert request.full_url.startswith(ORIGIN + "/"), request.full_url
        path = request.full_url[len(ORIGIN):]
        response = self.case.client.open(path, method=request.get_method(), data=request.data,
                                         headers=dict(request.header_items()))
        if path == "/api/events" and response.status_code == 202:
            self.source.receipts.append(response.json)
        return _LocalResponse(response)

    def submit(self, text):
        self.serial += 1
        self.clock.advance(1)
        native_id = str(self.serial)
        original = callback(native_id, int(self.clock()), text=text)
        assert self.source.submit(original) == self.source.submit(original) == (200, b"ok")
        return wecom_event_id(BINDING, ACCOUNT, GROUP, native_id), original

    def deliver(self):
        while self.source.deliver_once():
            pass

    def recognize(self, intents, *, queries=("iPhone 15 Pro",)):
        self.model.responses = iter([*(tool_call("lookup_phone_models", {"query": query}) for query in queries),
                                     tool_call("finish", {"intents": intents})])
        self.clock.advance(self.settings.batch_seconds + 1)
        self.case.worker()

    def state(self):
        response = self.frontend.get("/api/state")
        assert response.status_code == 200, response.text
        return response.json

    def detail(self, kind, identifier):
        response = self.frontend.get(f"/api/matters/{kind}/{identifier}")
        assert response.status_code == 200, response.text
        return response.json


def second_intent(event_id, *, link=LINK_16):
    return seller_intent(model_name="iPhone 16 Pro", catalog_model_id="apple-16-pro",
        filters={"brand": "苹果", "model": "iPhone 16 Pro", "capacity": "512G", "color": "黑色", "condition": "小花"},
        quantity=3, quoted_price=4000, source_message_ids=[event_id], source_links=[link], item_text=ITEM_16,
        price_evidence="报价4000", quantity_evidence="数量3台", condition_notes=["电池80", "换屏"],
        attributes={"battery_health": 80, "original": False}, attribute_evidence={"battery_health": "电池80", "original": "换屏"})


def test_persistent_seller_source_keeps_per_post_evidence_and_multi_item_review(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    seller = SellerCase(source, patch, tmp_path)
    first_id, first_raw = seller.submit(ITEM_15 + " " + LINK_15)
    second_id, second_raw = seller.submit(ITEM_16 + " " + LINK_16)
    seller.deliver()
    first_intent = seller_intent(source_message_ids=[first_id])
    next_intent = second_intent(second_id)
    seller.recognize([first_intent, next_intent], queries=("iPhone 15 Pro", "iPhone 16 Pro"))
    initial = seller.state()
    assert initial["connection"]["mode"] == "connected"
    assert initial["readiness"]["runtime"]["mode"] == "full"
    catalog = initial["readiness"]["runtime"]["modules"]["batches"]["dependencies"]["phone_catalog"]
    assert catalog == {"deployment_configured": True, "adapter_loaded": True, "contract_verified": False}
    posts = {post["event_id"]: post for post in initial["group_product_posts"]}
    assert set(posts) == {first_id, second_id}
    assert [(posts[event_id]["short_link"], posts[event_id]["seller_items"][0]["raw_intent"]["quoted_price"])
            for event_id in (first_id, second_id)] == [(LINK_15, 3000), (LINK_16, 4000)]
    batch, = seller.case.store.list("batch")
    assert batch["state"] == "processed" and batch["seller_intake"]["status"] == "recognized"
    detail = seller.detail("batch", batch["id"])
    assert detail["source_batches"][0]["seller_intake"]["intents"] == [first_intent, next_intent]
    assert [event["event_id"] for event in detail["source_batches"][0]["events"]] == [first_id, second_id]
    assert any(entry["name"] == "seller_intake_recorded" for entry in detail["evidence"])
    assert {json.loads(row["raw_json"])["data"]["server_id"] for row in source.rows("messages")} == {
        first_raw["data"]["server_id"], second_raw["data"]["server_id"]}

    multi_id, _ = seller.submit(ITEM_15 + "；" + ITEM_16 + " " + LINK_15)
    seller.deliver()
    multi_intents = [seller_intent(source_message_ids=[multi_id]), second_intent(multi_id, link=LINK_15)]
    seller.recognize(multi_intents, queries=("iPhone 15 Pro", "iPhone 16 Pro"))
    multi_receipt = source.receipts[-1]
    multi = seller.detail("batch", multi_receipt["batch_id"])
    assert multi["state"] == "blocked" and multi["seller_intake"]["status"] == "needs_review"
    assert len(multi["seller_intake"]["items"]) == 2
    assert "multiple_products_need_review" in multi["seller_intake"]["reasons"]

    missing_id, _ = seller.submit(ITEM_15)
    seller.deliver()
    seller.recognize([seller_intent(source_message_ids=[missing_id], source_links=[])])
    missing = seller.detail("batch", source.receipts[-1]["batch_id"])
    assert missing["state"] == "blocked" and "product_link_missing" in missing["seller_intake"]["reasons"]
    invalid_id, _ = seller.submit(ITEM_15 + " " + LINK_15)
    seller.deliver()
    seller.recognize([seller_intent(source_message_ids=[invalid_id], quoted_price=float("nan")),
                      {"intent": "clarify", "text": "请确认具体商品"}])
    invalid = seller.detail("batch", source.receipts[-1]["batch_id"])
    assert invalid["state"] == "blocked"
    assert invalid["seller_intake"]["items"][0]["raw_intent"]["quoted_price"] == {"invalid_number": "NaN"}
    total_text = ITEM_15.replace("报价3000", "总价3000元")
    total_id, _ = seller.submit(total_text + " " + LINK_15)
    seller.deliver()
    seller.recognize([seller_intent(source_message_ids=[total_id], item_text=total_text, price_evidence="总价3000元")])
    total = seller.detail("batch", source.receipts[-1]["batch_id"])
    assert total["state"] == "blocked" and "price_evidence_unverified" in total["seller_intake"]["reasons"]
    issues = seller.state()["issues"]
    assert {item["subject_id"] for item in issues if item["reason"] == "seller_conditions_need_review"} == {
        multi["id"], missing["id"], invalid["id"], total["id"]}
    assert all(item["state"] == "open" for item in issues)
    assert len(seller.state()["group_product_posts"]) == 5
    assert len(source.rows("messages")) == len(source.rows("middle_platform_source_outbox")) == 6
    assert all(row["status"] == "accepted" for row in source.rows("middle_platform_source_outbox"))
    assert seller.case.store.list("publication") == [] and seller.backend.products == []
    assert seller.backend.queries == [] and seller.reads == []
    assert source.rows("middle_platform_outbound") == []
    source.legacy.assert_not_called()
    source.legacy_needs.assert_not_called()

    if os.environ.get("ORCA_CONNECTIVITY_SELLER_BROWSER") == "1":
        exercise_seller_browser(seller, batch, multi, missing, invalid, total)
    before = copy.deepcopy((seller.case.store.list("batch"), seller.case.store.list("group_product_post"),
                            seller.case.store.list("issue"), seller.case.store.actions()))
    seller.start()
    seller.case.worker()
    seller.case.worker()
    assert source.submit(first_raw) == (200, b"ok") and source.deliver_once() is False
    after = (seller.case.store.list("batch"), seller.case.store.list("group_product_post"),
             seller.case.store.list("issue"), seller.case.store.actions())
    assert after == before
    assert seller.detail("batch", multi["id"])["source_batches"][0]["seller_intake"] == multi["seller_intake"]


def test_standard_full_seller_missing_catalog_is_visible_without_creating_supply(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    seller = SellerCase(source, patch, tmp_path, catalog_available=False)
    event_id, _ = seller.submit(ITEM_15 + " " + LINK_15)
    seller.deliver()
    seller.recognize([seller_intent(source_message_ids=[event_id])], queries=())
    batch, = seller.case.store.list("batch")
    assert batch["state"] == "blocked"
    assert "catalog_unavailable" in batch["seller_intake"]["reasons"]
    state = seller.state()
    readiness = state["readiness"]["runtime"]["modules"]["batches"]
    assert "phone_catalog" in readiness["missing"]
    assert readiness["dependencies"]["phone_catalog"]["adapter_loaded"] is False
    assert state["publications"] == [] and seller.backend.queries == []
    assert seller.detail("issue", state["issues"][0]["id"])["source_batches"][0]["seller_intake"]["items"]


@pytest.mark.parametrize("price_text", ["总价3000元", "打包价3000元", "总计3000元", "合计3000元"])
def test_total_seller_price_is_reviewable_without_losing_other_valid_full_intents(wecom_workbench, tmp_path, price_text):
    source, patch = wecom_workbench
    seller = SellerCase(source, patch, tmp_path)
    item_text = ITEM_15.replace("报价3000", price_text)
    event_id, _ = seller.submit(item_text + " " + LINK_15 + "；另求购iPhone 15 Pro一台")
    seller.deliver()
    intent = seller_intent(source_message_ids=[event_id], item_text=item_text, price_evidence=price_text)
    seller.backend.permissions[BUYER] = {GROUP}
    seller.recognize([intent, {"intent": "clarify", "text": "请确认单价"},
        {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-15-pro",
         "model_name": "iPhone 15 Pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro"},
         "quantity": 1, "source_message_ids": [event_id]}])
    detail = seller.detail("batch", source.receipts[-1]["batch_id"])
    assert detail["state"] == "blocked" and detail["seller_intake"]["status"] == "needs_review"
    item, = detail["seller_intake"]["items"]
    assert "price_evidence_unverified" in item["reasons"] and item["raw_intent"] == intent
    assert "effective_intent" not in item and item_text in item["source_text"]
    assert {item["intent"] for item in detail["recognition"]["intents"]} == {"buy", "clarify"}
    assert len(seller.case.store.list("demand")) == len(seller.case.store.list("clarification")) == 1
    assert seller.case.store.list("publication") == [] and seller.backend.products == []
    assert source.rows("middle_platform_outbound") == []


def test_full_explicit_unit_price_with_a_total_keeps_the_original_unit_value(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    seller = SellerCase(source, patch, tmp_path)
    item_text = ITEM_15.replace("报价3000 数量2台", "数量2台 单价1500元 总价3000元")
    event_id, _ = seller.submit(item_text + " " + LINK_15)
    seller.deliver()
    seller.recognize([seller_intent(source_message_ids=[event_id], item_text=item_text,
                                   quoted_price=1500, price_evidence="单价1500元")])
    detail = seller.detail("batch", source.receipts[-1]["batch_id"])
    assert detail["state"] == "processed" and detail["seller_intake"]["status"] == "recognized"
    item, = detail["seller_intake"]["items"]
    assert item["effective_intent"]["quoted_price"] == item["raw_intent"]["quoted_price"] == 1500
    assert item["raw_intent"]["quantity"] == 2 and item["raw_intent"]["price_evidence"] == "单价1500元"
    assert seller.case.store.list("publication") == [] and seller.backend.products == []


@pytest.mark.parametrize("invalid_price,label", [(float("nan"), "NaN"), (float("inf"), "Infinity"),
                                                (float("-inf"), "-Infinity")])
@pytest.mark.parametrize("with_buy", [False, True])
def test_invalid_seller_numbers_remain_reviewable_and_preserve_other_valid_intents(
        wecom_workbench, tmp_path, invalid_price, label, with_buy):
    source, patch = wecom_workbench
    seller = SellerCase(source, patch, tmp_path)
    text = ITEM_15 + " " + LINK_15 + ("；另求购iPhone 15 Pro共一台" if with_buy else "")
    event_id, _ = seller.submit(text)
    seller.deliver()
    invalid = seller_intent(source_message_ids=[event_id], quoted_price=invalid_price)
    clarify = {"intent": "clarify", "text": "请确认具体商品"}
    intents = [invalid, clarify]
    if with_buy:
        seller.backend.permissions[BUYER] = {GROUP}
        intents.append({"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-15-pro",
            "model_name": "iPhone 15 Pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro"},
            "quantity": 1, "source_message_ids": [event_id]})
    seller.recognize(intents)
    detail = seller.detail("batch", source.receipts[-1]["batch_id"])
    assert detail["seller_intake"]["status"] == "needs_review"
    item, = detail["seller_intake"]["items"]
    assert "seller_schema_invalid" in item["reasons"] and "effective_intent" not in item
    assert item["raw_intent"]["quoted_price"] == {"invalid_number": label}
    assert detail["seller_intake"]["intents"] == [item["raw_intent"]]
    assert clarify in detail["recognition"]["intents"]
    assert len(seller.case.store.list("clarification")) == 1
    assert not any(intent["intent"] == "sell" for intent in detail["recognition"]["intents"])
    if with_buy:
        assert len(seller.case.store.list("demand")) == 1
        assert detail["recognition"]["purchase_intake"]["original_intents"][0] == item["raw_intent"]
    assert all(issue["reason"] != "recognition_invalid" for issue in seller.state()["issues"])
    json.dumps(seller.state(), allow_nan=False)


def test_recovered_seller_callback_remains_source_bound_and_cannot_replay_actions(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    seller = SellerCase(source, patch, tmp_path)
    bridge = source.scrm.middle_platform_bridge()
    available = False

    def transport(request, timeout=None):
        if not available:
            raise ConnectionRefusedError("synthetic seller source interruption")
        return seller.loopback(None, request, timeout)

    patch.setattr(bridge, "transport", transport)
    seller.clock.advance(11)
    assert source.deliver_once() is False
    assert bridge.trade_inbox_status()["state"] == "offline"
    event_id, raw = seller.submit(ITEM_15 + " " + LINK_15)
    assert bridge.trade_inbox_status()["queued"] == 1
    available = True
    seller.clock.advance(11)
    seller.deliver()
    receipt = source.receipts[-1]
    payload = json.loads(source.rows("middle_platform_source_outbox")[0]["payload_json"])
    assert payload["event_id"] == event_id and payload["content"]["text"] == raw["data"]["content"]
    assert payload["delivery_mode"] == "recovery"
    seller.recognize([seller_intent(source_message_ids=[event_id])])
    original, = seller.state()["group_product_posts"]
    assert original["event_id"] == event_id and original["seller_items"][0]["source_message_ids"] == [event_id]
    batch = seller.detail("batch", receipt["batch_id"])
    assert batch["source_batches"][0]["events"] == [payload]
    assert batch["seller_intake"]["status"] == "recognized"
    assert seller.case.service.group_work_current(batch, sending=True) is False
    before = copy.deepcopy(seller.case.store.actions())
    seller.case.worker()
    seller.start()
    seller.case.worker()
    assert seller.case.store.actions() == before
    assert len(seller.state()["group_product_posts"]) == 1 and source.rows("middle_platform_outbound") == []


def exercise_seller_browser(seller, success, multi, missing, invalid, total):
    def local_bind_address(host, port, family, socket_type, protocol, flags=0):
        assert (host, port, family, socket_type, protocol, flags) == (
            "127.0.0.1", 0, socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, 0)
        return [(family, socket_type, protocol, "", (host, port))]

    with seller.patch.context() as bind_patch:
        bind_patch.setattr(socket, "getaddrinfo", local_bind_address)
        server = make_server("127.0.0.1", 0, seller.frontend_app, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    origin = f"http://127.0.0.1:{server.server_port}"
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    page = None
    journal = []
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    worktree = os.environ.get("ORCA_BROWSER_WORKTREE", "path:C:\\Users\\admin\\orca\\workspaces\\自动化群运营系统\\workbench-connectivity-sol")

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--worktree", worktree, "--json"]
        if page:
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=30,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        response = json.loads(result.stdout)
        journal.append({"command": arguments[0], "ok": response.get("ok"), "result": response.get("result")})
        assert result.returncode == 0 and response["ok"], (arguments[0], result.stdout, result.stderr)
        return response["result"]

    def contains(selector, values):
        expression = "(() => {const text = document.querySelector(" + json.dumps(selector) + ").innerText; for (const value of " + json.dumps(values, ensure_ascii=False) + ") if (!text.includes(value)) throw new Error('missing seller evidence: ' + value); return text;})()"
        return browser("eval", "--expression", expression)

    try:
        page = browser("tab", "create", "--url", origin + "/#records")["browserPageId"]
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        browser("wait", "--selector", '[data-page="records"] [data-action="record-detail"]')
        browser("click", "--element", '[data-action="record-tab"][data-tab="batch"]')
        for batch, expected in ((success, ["卖货自报提取", "3000", "4000", "原短链", "目录 SHA-256"]),
                                (multi, ["卖货自报提取", "一帖包含多件商品", "数量2台", "数量3台"]),
                                (missing, ["卖货自报提取", "缺少原商品链接", "待核对"]),
                                (invalid, ["卖货自报提取", "无效数字（NaN）", "卖货字段不完整或格式有误"]),
                                (total, ["卖货自报提取", "总价3000元", "报价与原话不一致或依据不足", "待核对"])):
            browser("click", "--element", f'[data-action="record-detail"][data-kind="batch"][data-id="{batch["id"]}"]')
            browser("wait", "--selector", '#drawer-root [data-seller-intake]')
            contains("#drawer-root", expected)
            browser("click", "--element", '#drawer-root [data-action="close-drawer"]')
        browser("click", "--element", '[data-action="navigate"][data-page="business"]')
        browser("wait", "--selector", '[data-action="business-tab"][data-tab="group-product-posts"]')
        browser("click", "--element", '[data-action="business-tab"][data-tab="group-product-posts"]')
        browser("wait", "--selector", '[data-group-product-post]')
        for original in seller.state()["group_product_posts"]:
            browser("click", "--element", f'details[data-group-product-post="{original["event_id"]}"] summary')
        contains("#page-content", ["本群商品原帖", "卖货自报提取", "3000", "4000", "一帖包含多件商品", "无效数字（NaN）",
                                     "总价3000元", "报价与原话不一致或依据不足", GROUP, BUYER, "980001", "980002"])
        journal.append({"checks": ["standard-full-scrm", "success-per-post", "multiple-items-review", "missing-link-review",
                                    "invalid-number-review", "total-price-review", "native-source"]})
    finally:
        try:
            if page:
                browser("tab", "close")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            target = Path(os.environ.get("ORCA_SELLER_EVIDENCE_DIR", seller.directory / "browser-evidence"))
            target.mkdir(parents=True, exist_ok=True)
            (target / "seller-browser.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")
