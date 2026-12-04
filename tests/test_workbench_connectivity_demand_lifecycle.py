"""Isolated acceptance of normal demand lifecycle and reviewed corrections."""
import copy
import json
import os
import subprocess
import urllib.request
from dataclasses import replace
from pathlib import Path
from threading import Thread

import pytest
from werkzeug.serving import make_server

from middle_platform.recognition import TradeRecognizer
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.server import create_app
from middle_platform.workbench import create_app as create_workbench
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, BUYER, GROUP, ORIGIN, _LocalResponse, callback, wecom_workbench
from tests.test_workbench_bridge import BridgeHarness, PREFIX, forbid_network
from tests.test_workbench_group_csv_inventory import case as csv_inventory_case, save_inventory
from tests.test_workbench_group_product_posts import LINK
from tests.test_workbench_wecom_group_rules import case as group_rules_case, offer, run as run_group_rules


def create_demand(case, text, *, filters=None, quantity=5, group="g1", sender="buyer"):
    intent = {"intent": "buy", "filters": filters or {"model": "iPhone 14"}}
    if quantity is not None:
        intent["quantity"] = quantity
    case.recognizer.plans[text] = [intent]
    receipt = case.ingest(text=text, group=group, sender=sender)
    case.clock.advance(case.service.settings.batch_seconds + 1)
    case.worker()
    demand = next(item for item in case.store.list("demand") if receipt["batch_id"] in item.get("source_batch_ids", []))
    return demand, receipt


def decide(case, entity, decision, **fields):
    return case.client.post(PREFIX + "/matters/demand/" + entity["id"] + "/decisions", headers=case.csrf,
                            json={"decision": decision, "expected_version": entity["_version"], **fields})


def test_standard_merge_uses_reviewed_remaining_quantity_and_all_original_sources(tmp_path):
    case = BridgeHarness(tmp_path)
    case.login()
    first, first_receipt = create_demand(case, "第一条明确求购", quantity=5)
    second, second_receipt = create_demand(case, "另一条重复表达", quantity=3)
    first = case.store.get("demand", first["id"])
    response = decide(case, first, "merge", demand_ids=[second["id"]],
                      expected_versions={second["id"]: second["_version"]}, quantity=5,
                      filters=first["filters"], reason="核对两条原文后确认同一需求共五台")
    assert response.status_code == 200, response.text
    merged = response.json
    assert merged["quantity"] == 5
    assert merged["completed_quantity"] == 0
    assert set(merged["source_batch_ids"]) == {first_receipt["batch_id"], second_receipt["batch_id"]}
    assert merged["merge_source_versions"] == {first["id"]: first["_version"], second["id"]: second["_version"]}
    detail = case.client.get(PREFIX + "/matters/demand/" + merged["id"]).json
    assert {event["content"]["text"] for batch in detail["source_batches"] for event in batch["events"]} == {
        "第一条明确求购", "另一条重复表达"}
    assert all(case.store.get("demand", item["id"])["state"] == "merged" for item in (first, second))


@pytest.mark.parametrize("quantity", [None, 9])
def test_standard_merge_requires_explicit_supported_final_quantity(tmp_path, quantity):
    case = BridgeHarness(tmp_path)
    case.login()
    first, _ = create_demand(case, "第一条", quantity=5)
    second, _ = create_demand(case, "第二条", quantity=3)
    first = case.store.get("demand", first["id"])
    before = copy.deepcopy(case.store.list("demand"))
    fields = {"quantity": quantity} if quantity is not None else {}
    response = decide(case, first, "merge", demand_ids=[second["id"]],
                      expected_versions={second["id"]: second["_version"]}, reason="人工核对", **fields)
    assert response.status_code == 400, response.text
    assert case.store.list("demand") == before


@pytest.mark.parametrize("operation", ["correct", "complete", "cancel"])
def test_manual_condition_and_end_decisions_require_reason_and_current_version(tmp_path, operation):
    case = BridgeHarness(tmp_path)
    case.login()
    demand, _ = create_demand(case, "先登记求购")
    fields = {"filters": {"model": "iPhone 15"}} if operation == "correct" else {}
    with pytest.raises(ValueError, match="reason"):
        case.service.decide("demand", demand["id"], {"decision": operation, "expected_version": demand["_version"], **fields}, "operator")
    response = decide(case, demand, operation, **fields)
    assert response.status_code == 400, response.text
    assert case.store.get("demand", demand["id"])["filters"] == demand["filters"]
    response = decide(case, demand, operation, reason="本人原文已核对", **fields)
    assert response.status_code == 200, response.text
    assert decide(case, demand, operation, reason="过期决定", **fields).status_code == 409


@pytest.mark.parametrize("reason", [None, "", " \t"])
@pytest.mark.parametrize("route", ["service", "standard", "issue_service", "issue_standard"])
@pytest.mark.parametrize("decision", ["correct", "resume"])
def test_batch_correction_requires_a_nonblank_reason_in_standard_entry_and_linked_issue(tmp_path, reason, route, decision):
    case = BridgeHarness(tmp_path)
    case.login()
    receipt = case.ingest(text="尚待识别的人工核对原文")
    batch = case.store.get("batch", receipt["batch_id"])
    kind, target = "batch", batch
    body = {"decision": decision, "expected_version": batch["_version"],
            "recognition": {"intents": [{"intent": "buy", "filters": {"model": "iPhone 14"}, "quantity": 2}]}}
    if route.startswith("issue_"):
        kind = "issue"
        target = case.service._issue("batch", batch["id"], "synthetic_review", "合成待核", batch)
        body.update(expected_version=target["_version"], subject_expected_version=batch["_version"], subject_decision=decision)
    if reason is not None:
        body["reason"] = reason
    before = copy.deepcopy((case.store.list("batch"), case.store.list("issue"), case.store.actions(), case.store.evidence()))
    if route.endswith("service"):
        with pytest.raises(ValueError, match="reason"):
            case.service.decide(kind, target["id"], body, "operator")
    else:
        response = case.client.post(f"/api/matters/{kind}/{target['id']}/decisions", headers=case.csrf, json=body)
        assert response.status_code == 400, response.text
    assert (case.store.list("batch"), case.store.list("issue"), case.store.actions(), case.store.evidence()) == before
    body["reason"] = "原文与人工修正字段已核对"
    if route.endswith("service"):
        case.service.decide(kind, target["id"], body, "operator")
    else:
        response = case.client.post(f"/api/matters/{kind}/{target['id']}/decisions", headers=case.csrf, json=body)
        assert response.status_code == 200, response.text
    assert case.store.get("batch", batch["id"])["recognition_revision"] == 1
    assert case.store.get("batch", batch["id"])["corrected_by"]


def test_same_merchant_cannot_update_or_merge_a_demand_from_another_group(tmp_path):
    case = BridgeHarness(tmp_path)
    case.login()
    first, _ = create_demand(case, "一群求购", quantity=5)
    second, _ = create_demand(case, "二群求购", quantity=3, group="g2")
    before = copy.deepcopy(case.store.get("demand", first["id"]))
    case.recognizer.plans["跨群取消"] = [{"intent": "cancel", "demand_id": first["id"]}]
    case.ingest(text="跨群取消", group="g2")
    case.clock.advance(31)
    case.worker()
    assert case.store.get("demand", first["id"])["state"] == before["state"]
    response = decide(case, case.store.get("demand", first["id"]), "merge", demand_ids=[second["id"]],
                      expected_versions={second["id"]: second["_version"]}, quantity=5, reason="跨群不应合并")
    assert response.status_code == 409, response.text


def normal_full(case, directory, monkeypatch, *responses, settings_overrides=None):
    catalog_path = directory / "phone-catalog.json"
    catalog_path.write_text(json.dumps({"records": [{"brand_id": "apple", "brand": "苹果", "series_id": "iphone",
        "series": "iPhone", "model_id": "apple-14", "model": "iPhone 14", "attributes": {}},
        {"brand_id": "apple", "brand": "苹果", "series_id": "iphone", "series": "iPhone", "model_id": "apple-15-pro",
         "model": "iPhone 15 Pro", "attributes": {}}]}, ensure_ascii=False), encoding="utf-8")
    model = ScriptedModel(*responses)
    monkeypatch.setattr("middle_platform.server.JsonEndpoint.request", lambda endpoint, method, path, body: model.request(method, path, body))
    settings = replace(case.settings, runtime_mode="full", runtime_source="synthetic", phone_catalog_file=str(catalog_path),
                       model_name="synthetic-full-model", model_max_calls=4, send_enabled=False)
    settings = replace(settings, **(settings_overrides or {}))
    case.backend.products = [{**product, "brand": product.get("brand", "苹果")} for product in case.backend.products]
    application = create_app(settings, notifications=case.notifications,
                             trade_adapters={"backend": case.backend, "messenger": case.messenger})
    service = application.extensions["trade_service"]
    service.clock = case.clock
    service.store.clock = case.clock
    service.group_whitelist.clock = case.clock
    service.runtime_send_after = case.clock()
    case.application, case.service, case.store = application, service, service.store
    case.settings, case.client = settings, application.test_client()
    case.login()
    assert type(service.recognizer) is TradeRecognizer
    return model


def exercise_lifecycle_browser(application, frontend, csrf, case, patch, demand, raw, text, restart, directory):
    patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
    server = make_server("127.0.0.1", 0, application, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    origin = f"http://127.0.0.1:{server.server_port}"
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    page = None
    browser_log = []
    artifacts = Path(os.environ.get("ORCA_DEMAND_EVIDENCE_DIR", directory / "browser-evidence"))
    artifacts.mkdir(parents=True, exist_ok=True)
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    selector = os.environ.get("ORCA_BROWSER_WORKTREE", "path:C:\\Users\\admin\\orca\\workspaces\\自动化群运营系统\\workbench-connectivity-sol")

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=45,
                                env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = json.loads(result.stdout)
        browser_log.append({"command": arguments[0], "result": reply.get("result"), "error": reply.get("error")})
        assert result.returncode == 0 and reply["ok"], (arguments[0], result.stdout, result.stderr)
        return reply["result"]

    def wait(selector):
        browser("wait", "--selector", selector)

    def click(selector):
        browser("click", "--element", selector)

    def fill(selector, value):
        browser("fill", "--element", selector, "--value", value)

    def evaluate(expression):
        return browser("eval", "--expression", expression)

    def assert_field(name, value, form="#correction-form"):
        evaluate(f"(() => {{ if (document.querySelector({json.dumps(form + ' [name=' + name + ']')}).value !== {json.dumps(value)}) throw new Error('draft field {name} changed'); }})()")

    def open_demand(identifier):
        click(f'[data-action="matter"][data-kind="demand"][data-id="{identifier}"]')
        wait('#drawer-root [data-action="correct"]')

    def current(identifier):
        return frontend.get("/api/matters/demand/" + identifier).json

    def api_correct(identifier, filters, reason):
        detail = current(identifier)
        response = frontend.post("/api/matters/demand/" + identifier + "/decisions", headers=csrf,
            json={"decision": "correct", "expected_version": detail["_version"], "filters": filters, "reason": reason})
        assert response.status_code == 200, response.text
        return response.json

    try:
        page = browser("tab", "create", "--worktree", selector, "--url", origin + "/#business")["browserPageId"]
        browser("snapshot", "--interactive")
        wait('#login-form input[name="username"]')
        fill('#login-form input[name="username"]', "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin="synthetic-lifecycle-password")
        click('#login-form button[type="submit"]')
        wait('[data-page="business"] [data-action="matter"]')
        open_demand(demand["id"])
        evaluate(f"(() => {{ const body = document.querySelector('#drawer-root').innerText; for (const value of {json.dumps([text, '原始识别', '当前生效条件', '共享总量', '128G / 256G', '不限'], ensure_ascii=False)}) if (!body.includes(value)) throw new Error('missing original detail: ' + value); }})()")
        click('#drawer-root [data-action="correct"]')
        wait('#correction-form textarea[name="model_options"]')
        fill('#correction-form input[name="battery_min"]', "88")
        fill('#correction-form textarea[name="reason"]', "浏览器核对原文后保留的条件草稿")
        api_correct(demand["id"], {**demand["filters"], "battery_min": 86}, "另一处理人的并发核对")
        click('#correction-form button[type="submit"]')
        wait('#modal[open] [data-modal-submit]')
        evaluate("(() => { if (!document.querySelector('#modal').innerText.includes('事项已变化')) throw new Error('no correction conflict'); })()")
        assert current(demand["id"])["filters"]["battery_min"] == 86
        click('#modal [data-modal-submit]')
        wait('#correction-form input[name="battery_min"]')
        assert_field("battery_min", "88")
        assert_field("reason", "浏览器核对原文后保留的条件草稿")
        assert_field("capacity", "128G / 256G")
        assert_field("color", "不限")
        click('#correction-form button[type="submit"]')
        wait('#drawer-root [data-action="split"]')
        assert current(demand["id"])["filters"]["battery_min"] == 88
        assert current(demand["id"])["source_batches"][0]["purchase_intake"]["intent"] == raw
        browser("screenshot")
        click('#drawer-root [data-action="split"]')
        wait('form[data-form="operation"] input[name="part0_quantity"]')
        fill('form[data-form="operation"] input[name="part0_quantity"]', "2")
        fill('form[data-form="operation"] input[name="part1_quantity"]', "3")
        fill('form[data-form="operation"] input[name="part0_color"]', "黑色")
        fill('form[data-form="operation"] textarea[name="reason"]', "原文分为两条剩余量子事项")
        click('form[data-form="operation"] button[type="submit"]')
        wait('#modal[open] [data-modal-submit]')
        click('#modal [data-modal-submit]')
        wait('#drawer-root .drawer-header')
        split = current(demand["id"])
        assert split["state"] == "split"
        first_id, second_id = split["split_children"]
        click('#drawer-root [data-action="close-drawer"]')
        open_demand(first_id)
        click('#drawer-root [data-action="merge"]')
        wait('form[data-form="operation"] input[name="demand_ids"]')
        browser("check", "--element", f'form[data-form="operation"] input[name="demand_ids"][value="{second_id}"]')
        fill('form[data-form="operation"] input[name="quantity"]', "4")
        fill('form[data-form="operation"] input[name="battery_min"]', "89")
        fill('form[data-form="operation"] textarea[name="reason"]', "确认共四台并保留完整合并草稿")
        browser("check", "--element", 'form[data-form="operation"] input[name="quantity_confirmed"]')
        api_correct(first_id, current(first_id)["filters"], "并发刷新合并来源版本")
        click('form[data-form="operation"] button[type="submit"]')
        wait('#modal[open] [data-modal-submit]')
        click('#modal [data-modal-submit]')
        wait('#modal[open] [data-modal-submit]')
        evaluate("(() => { if (!document.querySelector('#modal').innerText.includes('事项已变化')) throw new Error('no merge conflict'); })()")
        click('#modal [data-modal-submit]')
        wait('form[data-form="operation"] input[name="quantity"]')
        assert_field("quantity", "4", 'form[data-form="operation"]')
        assert_field("battery_min", "89", 'form[data-form="operation"]')
        assert_field("reason", "确认共四台并保留完整合并草稿", 'form[data-form="operation"]')
        evaluate("(() => { if (!document.querySelector('[name=quantity_confirmed]').checked || !document.querySelector('[name=demand_ids]').checked) throw new Error('merge selection draft lost'); })()")
        browser("screenshot")
        click('form[data-form="operation"] button[type="submit"]')
        wait('#modal[open] [data-modal-submit]')
        click('#modal [data-modal-submit]')
        wait('#drawer-root [data-action="complete"]')
        merged, = [item for item in case.store.list("demand") if item.get("merged_from")]
        assert merged["quantity"] == 4 and merged["filters"]["battery_min"] == 89
        assert set(merged["source_batch_ids"]) == set(demand["source_batch_ids"])
        click('#drawer-root [data-action="complete"]')
        wait('#modal[open] textarea[name="reason"]')
        fill('#modal textarea[name="reason"]', "合成验收结束，保留全量历史")
        click('#modal [data-modal-submit]')
        wait('#drawer-root .drawer-status')
        assert current(merged["id"])["state"] == "completed"
        restart()
        browser("reload")
        wait('[data-page="business"]')
        evaluate("(() => { const input = document.querySelector('select[data-field=state]'); if (input) {input.value = ''; input.dispatchEvent(new Event('change', {bubbles:true}));} })()")
        wait(f'[data-action="matter"][data-kind="demand"][data-id="{merged["id"]}"]')
        click(f'[data-action="matter"][data-kind="demand"][data-id="{merged["id"]}"]')
        wait('#drawer-root .drawer-header')
        evaluate(f"(() => {{ const body = document.querySelector('#drawer-root').innerText; for (const value of {json.dumps([text, '已结束', '89%', '合成验收结束'], ensure_ascii=False)}) if (!body.includes(value)) throw new Error('restart history missing: ' + value); }})()")
        browser("snapshot")
        browser("screenshot")
        browser("console", "--limit", "40")
    finally:
        try:
            if page:
                browser("tab", "close", "--page", page)
        finally:
            (artifacts / "lifecycle-browser.json").write_text(json.dumps(browser_log, ensure_ascii=False, indent=2), encoding="utf-8")
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            assert not thread.is_alive()


def test_normal_full_server_uses_catalog_without_replacing_generic_trade_recognizer(tmp_path, monkeypatch):
    case = BridgeHarness(tmp_path)
    purchase = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-14", "model_name": "iPhone 14",
                "filters": {"brand": "苹果", "model": "iPhone 14", "capacity": "256G"}, "quantity": 5}
    model = normal_full(case, tmp_path, monkeypatch, tool_call("lookup_phone_models", {"query": "iPhone 14"}),
                        tool_call("finish", {"intents": [purchase]}))
    assert case.service.recognizer.catalog is not None
    case.clock.advance(1)
    receipt = case.ingest(text="求购iPhone 14，256G共5台")
    case.clock.advance(31)
    case.worker()
    demand, = case.store.list("demand")
    assert demand["quantity"] == 5
    assert demand["filters"] == {"brand": "苹果", "model": "iPhone 14", "capacity": "256G"}
    recognition = case.store.get("batch", receipt["batch_id"])["recognition"]
    assert recognition["purchase_intake"]["status"] == "recognized"
    assert recognition["purchase_intake"]["intent"] == purchase
    assert case.service.recognizer.backend is case.backend
    assert {tool["function"]["name"] for tool in model.requests[0]["tools"]} >= {
        "lookup_phone_models", "list_demands", "query_goods", "resolve_product_reference", "finish"}
    assert case.messenger.sends == []


@pytest.mark.parametrize("catalog_failure", ["missing", "invalid_json"])
def test_standard_full_catalog_load_failure_only_blocks_new_purchases_and_keeps_generic_lifecycle(tmp_path, monkeypatch, catalog_failure):
    case = BridgeHarness(tmp_path)
    raw = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-14", "model_name": "iPhone 14",
           "filters": {"brand": "苹果", "model": "iPhone 14"}, "quantity": 5}
    normal_full(case, tmp_path, monkeypatch, tool_call("lookup_phone_models", {"query": "iPhone 14"}),
                tool_call("finish", {"intents": [raw]}))
    case.clock.advance(1)
    case.ingest(text="求购iPhone 14共5台")
    case.clock.advance(31)
    case.worker()
    first, = case.store.list("demand")
    unavailable_path = tmp_path / (catalog_failure + ".json")
    if catalog_failure == "invalid_json":
        unavailable_path.write_text("{broken-json", encoding="utf-8")
    model = normal_full(case, tmp_path, monkeypatch, settings_overrides={"phone_catalog_file": str(unavailable_path)})
    monkeypatch.setattr("middle_platform.server.JsonEndpoint.request", lambda endpoint, method, path, body:
        {"auto_send": False, "final_action": "handoff", "risk_level": "high", "reply": "合成客服转人工"}
        if path == "/api/chat" else model.request(method, path, body))
    assert case.service.recognizer.catalog is None
    assert case.application.extensions["phone_catalog_status"] == {"state": "unavailable", "reason": "phone_catalog_load_failed"}
    assert str(unavailable_path) not in json.dumps(case.application.extensions["phone_catalog_status"])
    full_input(case, model, "同一项继续但改黑色", {"intent": "revise", "demand_id": first["id"], "filters": {"color": "黑色"}},
               {"intent": "clarify", "text": "请确认其它条件"})
    assert case.store.get("demand", first["id"])["filters"]["color"] == "黑色"
    assert len(case.store.list("clarification")) == 1
    full_input(case, model, "目录不可用时的新求购iPhone 14", raw)
    assert len(case.store.list("demand")) == 1
    intake = next(batch["recognition"]["purchase_intake"] for batch in case.store.list("batch")
                  if batch.get("recognition", {}).get("purchase_intake", {}).get("status") == "needs_review")
    assert intake["catalog_status"] == {"state": "unavailable", "reason": "phone_catalog_load_failed"}
    full_input(case, model, "原事项已经收齐", {"intent": "complete", "demand_id": first["id"]})
    assert case.store.get("demand", first["id"])["state"] == "completed"
    full_input(case, model, "客服仍可安全转人工", {"intent": "customer_service"})
    assert any(issue["reason"].startswith("customer_service") for issue in case.store.list("issue"))
    assert case.messenger.sends == []


def test_normal_persistent_scrm_source_reaches_standard_full_connected_and_survives_restart(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = source.trade
    route = {"scope": case.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    routes_path = tmp_path / "trusted-routes.json"
    routes_path.write_text(json.dumps([{"route": route, "name": "Synthetic lifecycle group"}]), encoding="utf-8")
    settings_overrides = {"wecom_group_mode": "production", "wecom_group_routes_file": str(routes_path)}
    model = normal_full(case, tmp_path, patch, settings_overrides=settings_overrides)
    case.backend.permissions[BUYER] = {GROUP}
    case.backend.products = [{**product, "group_id": GROUP, "battery_health": 90, "original": True}
                             for product in case.backend.products]
    query = case.backend.query_goods
    patch.setattr(case.backend, "query_goods", lambda *args, **kwargs: {**query(*args, **kwargs),
                  "complete": True, "source": "synthetic-full-adapter"})

    def loopback(_opener, request, timeout=None):
        assert request.full_url.startswith(ORIGIN + "/"), request.full_url
        path = request.full_url[len(ORIGIN):]
        response = case.client.open(path, method=request.get_method(), data=request.data,
                                    headers=dict(request.header_items()))
        if path == "/api/events" and response.status_code == 202:
            source.receipts.append(response.json)
        return _LocalResponse(response)

    patch.setattr(urllib.request.OpenerDirector, "open", loopback)
    source.scrm.CONFIG.update(MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous", MIDDLE_PLATFORM_WECOM_SENDER="",
                              MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="")
    patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    frontend_app = create_workbench(tmp_path / "connected-ui", mode="connected", remote_url=ORIGIN,
        remote_username=case.settings.operator_id, remote_password_file=case.settings.operator_key_file,
        users={"admin": {"password": "synthetic-lifecycle-password", "role": "admin"}})
    frontend = frontend_app.test_client()
    login = frontend.post("/api/session", json={"username": "admin", "password": "synthetic-lifecycle-password"})
    assert login.status_code == 200
    csrf = {"X-CSRF-Token": login.json["csrf"]}
    whitelist_path = "/api/workbench/wecom-group-whitelist"
    current = frontend.get(whitelist_path).json
    saved = frontend.put(whitelist_path, headers=csrf, json={"expected_version": current["version"],
        "route_revision": current["route_revision"], "selections": [{"route": route, "category": "production"}]})
    assert saved.status_code == 200, saved.text
    raw = {"intent": "buy", "model_options": [
        {"brand_source": "explicit", "catalog_model_id": "apple-14", "model_name": "iPhone 14",
         "filters": {"brand": "苹果", "model": "iPhone 14"}},
        {"brand_source": "explicit", "catalog_model_id": "apple-15-pro", "model_name": "iPhone 15 Pro", "version": "Pro",
         "filters": {"brand": "苹果", "model": "iPhone 15 Pro"}}], "quantity": 5,
        "options": {"capacity": ["128G", "256G"]}, "unrestricted": ["color"], "requirements": {"original": True}}
    text = "求购iPhone 14或iPhone 15 Pro，共5台，128G或256G，颜色不限，要原机"
    model.responses = iter([tool_call("lookup_phone_models", {"query": "iPhone 14"}),
                            tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}),
                            tool_call("finish", {"intents": [raw]})])
    case.clock.advance(1)
    original = callback("960001", int(case.clock()), text=text)
    assert source.submit(original) == source.submit(original) == (200, b"ok")
    assert source.deliver_once() is True
    assert source.deliver_once() is False
    case.clock.advance(31)
    case.worker()
    assert len(source.rows("messages")) == len(source.rows("middle_platform_source_outbox")) == 1
    outbox, = source.rows("middle_platform_source_outbox")
    assert outbox["status"] == "accepted"
    demand, = case.store.list("demand")
    assert demand["merchant_id"] == BUYER and demand["group_id"] == GROUP
    assert demand["quantity"] == 5 and len(demand["filters"]["model_options"]) == 2
    path = "/api/matters/demand/" + demand["id"]
    original_detail = frontend.get(path).json
    assert original_detail["source_batches"][0]["events"][0]["content"]["text"] == text
    assert original_detail["source_batches"][0]["purchase_intake"]["intent"] == raw
    assert frontend.get("/api/state").json["readiness"]["runtime"]["mode"] == "full"

    def decide_frontend(identifier, decision, **fields):
        detail = frontend.get("/api/matters/demand/" + identifier).json
        response = frontend.post("/api/matters/demand/" + identifier + "/decisions", headers=csrf,
            json={"decision": decision, "expected_version": detail["_version"], "reason": "合成原文已逐项核对", **fields})
        assert response.status_code == 200, response.text
        return response.json

    def recovery_and_restart():
        before = copy.deepcopy(case.store.list("demand"))
        bridge = source.scrm.middle_platform_bridge()
        available = False

        def transport(request, timeout=None):
            if not available:
                raise ConnectionRefusedError("synthetic lifecycle source outage")
            return loopback(None, request, timeout)

        patch.setattr(bridge, "transport", transport)
        case.clock.advance(11)
        assert bridge.deliver_once() is False
        assert bridge.trade_inbox_status()["state"] == "offline"
        case.clock.advance(1)
        occurred_at = int(case.clock())
        assert source.submit(callback("960002", occurred_at, text="合成断线期间请澄清")) == (200, b"ok")
        assert bridge.trade_inbox_status()["queued"] == 1
        available = True
        case.clock.advance(11)
        assert bridge.deliver_once() is True
        recovered = source.receipts[-1]
        payload = json.loads(next(row["payload_json"] for row in source.rows("middle_platform_source_outbox")
                                  if row["event_id"] == recovered["event_id"]))
        assert payload["occurred_at"] == occurred_at and payload["delivery_mode"] == "recovery"
        model.responses = iter([tool_call("finish", {"intents": [{"intent": "clarify", "text": "请确认哪条原事项"}]})])
        case.clock.advance(31)
        case.worker()
        assert case.store.list("demand") == before
        assert any(action["kind"] == "message" and action["outcome"].get("reason") == "wecom_recovery_no_send"
                   for action in case.store.actions())
        history = copy.deepcopy(case.store.evidence())
        normal_full(case, tmp_path, patch, settings_overrides=settings_overrides)
        assert case.store.list("demand") == before
        assert case.store.evidence() == history
        case.worker()
        assert case.store.list("demand") == before
        after = frontend.get(path).json
        assert after["source_batches"][0]["purchase_intake"]["intent"] == raw
        assert after["source_batches"][0]["events"][0]["content"]["text"] == text
        assert len(frontend.get("/api/state").json["messages"]) == 2
        assert not source.rows("middle_platform_outbound") and not case.messenger.sends
        source.legacy.assert_not_called()
        source.legacy_needs.assert_not_called()

    if os.environ.get("ORCA_DEMAND_LIFECYCLE_BROWSER") == "1":
        exercise_lifecycle_browser(frontend_app, frontend, csrf, case, patch, demand, raw, text, recovery_and_restart, tmp_path)
    else:
        assert frontend.post(path + "/decisions", headers=csrf, json={"decision": "correct",
            "expected_version": demand["_version"], "filters": demand["filters"]}).status_code == 400
        corrected = decide_frontend(demand["id"], "correct", filters={**demand["filters"], "battery_min": 85})
        assert frontend.post(path + "/decisions", headers=csrf, json={"decision": "correct", "reason": "过期草稿",
            "expected_version": demand["_version"], "filters": demand["filters"]}).status_code == 409
        split = decide_frontend(demand["id"], "split", parts=[{"filters": corrected["filters"], "quantity": 2},
                                                                         {"filters": corrected["filters"], "quantity": 3}])
        first, second = [frontend.get("/api/matters/demand/" + identifier).json for identifier in split["split_children"]]
        merged = decide_frontend(first["id"], "merge", demand_ids=[second["id"]],
            expected_versions={second["id"]: second["_version"]}, filters=first["filters"], quantity=4)
        assert merged["quantity"] == 4 and merged["source_batch_ids"] == demand["source_batch_ids"]
        ended = decide_frontend(merged["id"], "complete")
        assert ended["state"] == "completed"
        recovery_and_restart()


def test_batch_reclassification_cannot_recreate_matters_after_registration_or_a_human_decision(tmp_path):
    case = BridgeHarness(tmp_path)
    case.login()
    demand, receipt = create_demand(case, "已经登记过的原始求购")
    before = copy.deepcopy(case.store.list("demand"))
    batch = case.store.get("batch", receipt["batch_id"])
    response = case.client.post(PREFIX + "/matters/batch/" + batch["id"] + "/decisions", headers=case.csrf,
        json={"decision": "correct", "expected_version": batch["_version"], "reason": "不能借重识别重复建事项",
              "recognition": {"intents": [{"intent": "buy", "filters": {"model": "iPhone 15"}, "quantity": 2}]}})
    assert response.status_code == 409, response.text
    assert case.store.list("demand") == before
    assert case.store.get("demand", demand["id"])["source_batch_ids"] == [receipt["batch_id"]]


@pytest.mark.parametrize("decision", ["resume", "continue", "correct", "associate"])
@pytest.mark.parametrize("route", ["batch", "issue"])
@pytest.mark.parametrize("ending", ["complete", "cancel"])
def test_normal_full_batch_requeue_without_replacement_cannot_recreate_a_human_ended_demand(tmp_path, monkeypatch, decision, route, ending):
    case = BridgeHarness(tmp_path)
    model = normal_full(case, tmp_path, monkeypatch, tool_call("lookup_phone_models", {"query": "iPhone 14"}),
        tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-14",
            "model_name": "iPhone 14", "filters": {"brand": "苹果", "model": "iPhone 14"}, "quantity": 5},
            {"intent": "clarify", "text": "请提供身份证"}]}))
    receipt = case.ingest(text="求购iPhone 14共5台")
    case.clock.advance(31)
    case.worker()
    demand, = case.store.list("demand")
    response = case.client.post(f"/api/matters/demand/{demand['id']}/decisions", headers=case.csrf,
        json={"decision": ending, "expected_version": demand["_version"], "reason": "核对后结束当前求购"})
    assert response.status_code == 200, response.text
    batch = case.store.get("batch", receipt["batch_id"])
    target = batch if route == "batch" else next(item for item in case.store.list("issue")
        if item["kind"] == "batch" and item["subject_id"] == batch["id"])
    body = {"decision": decision, "expected_version": target["_version"], "reason": "旧源继续"}
    if route == "issue":
        body.update(decision="resume", subject_decision=decision, subject_expected_version=batch["_version"])
    before = copy.deepcopy((case.store.list("demand"), case.store.list("batch"), case.store.list("issue"),
                            case.store.actions(), case.store.evidence()))
    calls = len(model.requests)
    response = case.client.post(f"/api/matters/{route}/{target['id']}/decisions", headers=case.csrf, json=body)
    assert response.status_code == 409, response.text
    assert (case.store.list("demand"), case.store.list("batch"), case.store.list("issue"),
            case.store.actions(), case.store.evidence()) == before
    case.worker()
    assert [(item["id"], item["state"]) for item in case.store.list("demand")] == [
        (demand["id"], "completed" if ending == "complete" else "cancelled")]
    assert len(model.requests) == calls
    assert case.messenger.sends == []


@pytest.mark.parametrize("decision", ["resume", "continue"])
@pytest.mark.parametrize("blocked", [False, True])
def test_normal_full_unregistered_batch_can_resume_after_pause_or_recognition_failure(tmp_path, monkeypatch, decision, blocked):
    case = BridgeHarness(tmp_path)
    responses = [{"choices": []}] if blocked else []
    normal_full(case, tmp_path, monkeypatch, *responses, tool_call("lookup_phone_models", {"query": "iPhone 14"}),
        tool_call("finish", {"intents": [{"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-14",
            "model_name": "iPhone 14", "filters": {"brand": "苹果", "model": "iPhone 14"}, "quantity": 5}]}))
    receipt = case.ingest(text="求购iPhone 14共5台")
    if blocked:
        case.clock.advance(31)
        case.worker()
        assert case.store.get("batch", receipt["batch_id"])["state"] == "blocked"
    else:
        batch = case.store.get("batch", receipt["batch_id"])
        response = case.client.post(f"/api/matters/batch/{batch['id']}/decisions", headers=case.csrf,
            json={"decision": "pause", "expected_version": batch["_version"], "reason": "先核实未处理原文"})
        assert response.status_code == 200, response.text
        case.clock.advance(31)
        case.worker()
    assert case.store.list("demand") == []
    batch = case.store.get("batch", receipt["batch_id"])
    response = case.client.post(f"/api/matters/batch/{batch['id']}/decisions", headers=case.csrf,
        json={"decision": decision, "expected_version": batch["_version"], "reason": "恢复尚未登记的批次"})
    assert response.status_code == 200, response.text
    case.worker()
    demand, = case.store.list("demand")
    assert demand["state"] == "active" and demand["quantity"] == 5
    assert demand["source_batch_ids"] == [receipt["batch_id"]]
    assert case.store.get("batch", batch["id"])["state"] == "processed"
    assert case.messenger.sends == []


@pytest.mark.parametrize("proof", ["confirmed", "technical_submitted"])
def test_normal_full_requeue_cannot_replay_an_already_sent_clarification(tmp_path, monkeypatch, proof):
    case = BridgeHarness(tmp_path)
    route = {"scope": case.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    routes_path = tmp_path / "trusted-clarification-routes.json"
    routes_path.write_text(json.dumps([{"route": route, "name": "Synthetic clarification group"}]), encoding="utf-8")
    normal_full(case, tmp_path, monkeypatch, tool_call("finish", {"intents": [
        {"intent": "clarify", "text": "请确认哪条原事项"}]}), settings_overrides={"send_enabled": True,
            "wecom_group_mode": "production", "wecom_group_routes_file": str(routes_path)})
    path = PREFIX + "/wecom-group-whitelist"
    current = case.client.get(path).json
    response = case.client.put(path, headers=case.csrf, json={"expected_version": current["version"],
        "route_revision": current["route_revision"], "selections": [{"route": route, "category": "production"}]})
    assert response.status_code == 200, response.text
    if proof == "technical_submitted":
        case.messenger.outcome = {"scope": case.settings.scope, "state": "submitted", "proof_level": "submission",
            "message_id": "synthetic-clarification-reply", "account_id": ACCOUNT, "binding_id": BINDING,
            "conversation_id": GROUP, "receiver_visible": False}
    case.clock.advance(1)
    event = {**route, "event_id": wecom_event_id(BINDING, ACCOUNT, GROUP, "synthetic-clarification"),
        "message_id": "synthetic-clarification", "type": "wechat.message", "direction": "in", "sender_id": BUYER,
        "conversation_id": GROUP, "occurred_at": int(case.clock()),
        "content": {"text": "请澄清求购具体事项", "media": [], "wecom_posting": {"quote_status": "none"}}}
    response = case.client.post("/api/events", headers=case.token("api"), json=event)
    assert response.status_code == 202, response.text
    case.clock.advance(31)
    case.worker()
    action, = [item for item in case.store.actions() if item["kind"] == "message"]
    if proof == "technical_submitted":
        case.messenger.inspection = {**case.messenger.outcome, "action_key": action["action_key"],
            "proof_level": "local_echo_confirmed", "local_echo_confirmed": True,
            "evidence": {"source": "local_outbound_echo", "message_id": "synthetic-clarification-reply",
                         "conversation_id": GROUP}}
        case.worker()
        action = case.store.action(action["action_key"])
        assert action["state"] == "submitted" and action["outcome"]["local_echo_confirmed"] is True
    else:
        assert action["state"] == "confirmed"
    assert len(case.messenger.sends) == 1
    assert case.client.get("/api/matters/action/" + action["action_key"]).status_code == 200
    batch, = case.store.list("batch")
    before = copy.deepcopy((case.store.list("batch"), case.store.list("clarification"),
                            case.store.actions(), case.store.evidence()))
    response = case.client.post("/api/matters/batch/" + batch["id"] + "/decisions", headers=case.csrf,
        json={"decision": "resume", "expected_version": batch["_version"], "reason": "旧源不能重发已提交的消息"})
    assert response.status_code == 409, response.text
    assert (case.store.list("batch"), case.store.list("clarification"), case.store.actions(), case.store.evidence()) == before
    case.worker()
    assert len(case.store.list("clarification")) == 1 and len(case.messenger.sends) == 1


def test_old_unlinked_model_buy_cannot_create_a_second_demand_after_manual_correction(tmp_path):
    case = BridgeHarness(tmp_path)
    case.login()
    demand, _ = create_demand(case, "求购旧条件")
    case.recognizer.plans["人工前待识别的原文"] = [{"intent": "buy", "filters": demand["filters"], "quantity": 5}]
    receipt = case.ingest(text="人工前待识别的原文")
    response = decide(case, case.store.get("demand", demand["id"]), "correct",
                      filters={"model": "iPhone 15"}, reason="核对后改为新条件")
    assert response.status_code == 200, response.text
    case.clock.advance(31)
    case.worker()
    assert len(case.store.list("demand")) == 1
    assert case.store.get("demand", demand["id"])["filters"] == {"model": "iPhone 15"}
    assert any(issue["reason"] == "stale_before_manual_correction" and issue["subject_id"] == receipt["batch_id"]
               for issue in case.store.list("issue"))


@pytest.mark.parametrize("operation", ["split", "merge"])
@pytest.mark.parametrize("old_intent", ["buy", "revise", "cancel", "complete"])
def test_old_public_inbound_cannot_overwrite_structural_human_decisions_or_recreate_a_demand(tmp_path, operation, old_intent):
    case = BridgeHarness(tmp_path)
    case.login()
    first, _ = create_demand(case, "第一个来源", filters={"model": "iPhone 14", "price_max": 3000}, quantity=5)
    second = None
    if operation == "merge":
        second, _ = create_demand(case, "第二个来源", filters={"model": "iPhone 14", "price_max": 3000}, quantity=3)
    old = {"intent": old_intent}
    if old_intent in {"buy", "revise"}:
        old["filters"] = {"model": "iPhone 14", "price_max": 1000}
    if old_intent == "buy":
        old["quantity"] = 2
    else:
        old["target_filters"] = {"model": "iPhone 14", "price_max": 2800}
    case.recognizer.plans["人工决定前已经排队的旧输入"] = [old]
    receipt = case.ingest(text="人工决定前已经排队的旧输入")
    first = case.store.get("demand", first["id"])
    if operation == "merge":
        response = decide(case, first, "merge", demand_ids=[second["id"]],
            expected_versions={second["id"]: second["_version"]}, quantity=4,
            filters={"model": "iPhone 14", "price_max": 2800}, reason="人工确认合并后的当前条件")
    else:
        response = decide(case, first, "split", parts=[{"filters": {"price_max": 2800}, "quantity": 2},
            {"filters": {"price_max": 3200}, "quantity": 3}], reason="人工确认不同条件子事项")
    assert response.status_code == 200, response.text
    expected = {item["id"]: (item["filters"], item["quantity"], item["state"], item["condition_version"])
                for item in case.store.list("demand")}
    case.clock.advance(31)
    case.worker()
    assert {item["id"]: (item["filters"], item["quantity"], item["state"], item["condition_version"])
            for item in case.store.list("demand")} == expected
    assert any(issue["reason"] == "stale_before_manual_correction" and issue["subject_id"] == receipt["batch_id"]
               for issue in case.store.list("issue"))
    assert case.store.get("batch", receipt["batch_id"])["events"][0]["content"]["text"] == "人工决定前已经排队的旧输入"


def test_group_model_options_share_a_stock_total_without_erasing_distinct_original_posts(group_rules_case):
    case = group_rules_case
    originals = []
    for _index in range(2):
        event = offer(case)
        originals.append(event)
        case.ingest(event)
        run_group_rules(case, 31)
    case.spec.update(brand="苹果", stock_id="same-stable-stock", battery_health=90)
    filters = {"model_options": [{"brand": "苹果", "model": "15 Pro"}, {"brand": "苹果", "model": "iPhone 14"}],
               "battery_min": 85}
    row = case.route
    state, _, matches = case.service.group_rules._lookup(row, filters, 3)
    assert state == "matched"
    assert {item["event_id"] for item in matches} == {event["event_id"] for event in originals}
    assert case.service.group_rules._lookup(row, filters, 4)[0] == "empty"
    case.spec.pop("battery_health")
    assert case.service.group_rules._lookup(row, filters, 3)[0] == "unknown"
    case.spec["battery_health"] = 90
    case.covered = False
    assert case.service.group_rules._lookup(row, filters, 3)[0] == "unknown"


def test_csv_model_options_count_only_final_products_after_a_claim_excludes_repeated_posts(csv_inventory_case):
    case = csv_inventory_case
    second_link = LINK + "-iphone14"
    save_inventory(case, [{"short_link": second_link, "product_id": "other-phone", "model": "iPhone 14", "quantity": 1}],
                   brand="苹果", quantity=3)
    original = offer(case)
    repeat = offer(case, "同商品另一条原帖 " + LINK)
    second = case.event("出售iPhone 14 " + second_link, sender="seller")
    case.recognizer.plans[second["content"]["text"]] = [{"intent": "sell", "filters": {"model": "iPhone 14"},
        "source_links": [second_link], "source_message_ids": [second["event_id"]]}]
    for event in (original, repeat, second):
        case.ingest(event)
    run_group_rules(case, 31)
    case.ingest(case.event("1", sender="claiming-buyer", quote_status="linked", quoted=original))
    run_group_rules(case, 31)
    service = case.client.application.extensions["trade_service"]
    filters = {"model_options": [{"brand": "苹果", "model": "iPhone 15 Pro"}, {"brand": "苹果", "model": "iPhone 14"}]}
    state, _, matches = service.group_rules._lookup(case.route, filters, 3)
    assert (state, matches) == ("empty", [])
    state, _, matches = service.group_rules._lookup(case.route, filters, 1)
    assert state == "matched" and [item["event_id"] for item in matches] == [second["event_id"]]
    assert {item["event_id"] for item in service.group_product_posts.list()} == {
        original["event_id"], repeat["event_id"], second["event_id"]}
    assert case.messenger.sends == [] and case.backend.queries == []


def test_csv_model_options_total_is_not_limited_by_three_display_recommendations(csv_inventory_case):
    case = csv_inventory_case
    variants = [{"short_link": LINK + "-" + str(index), "product_id": "other-phone-" + str(index),
                 "model": "iPhone 14"} for index in range(1, 4)]
    save_inventory(case, variants, brand="苹果", quantity=1)
    case.ingest(offer(case))
    for row in variants:
        case.clock.advance(1)
        event = case.event("出售iPhone 14 " + row["short_link"], sender="seller")
        case.recognizer.plans[event["content"]["text"]] = [{"intent": "sell", "filters": {"model": "iPhone 14"},
            "source_links": [row["short_link"]], "source_message_ids": [event["event_id"]]}]
        case.ingest(event)
    run_group_rules(case, 31)
    service = case.client.application.extensions["trade_service"]
    filters = {"model_options": [{"brand": "苹果", "model": "iPhone 15 Pro"}, {"brand": "苹果", "model": "iPhone 14"}]}
    state, _, matches = service.group_rules._lookup(case.route, filters, 4)
    assert state == "matched" and len(matches) == 3
    assert len(service.group_product_posts.list()) == 4
    assert service.group_rules._lookup(case.route, filters, 5)[0] == "empty"
    assert case.messenger.sends == [] and case.backend.queries == []


@pytest.mark.parametrize("decision", ["complete", "cancel"])
def test_an_old_unlinked_buy_cannot_recreate_a_human_ended_demand(tmp_path, decision):
    case = BridgeHarness(tmp_path)
    case.login()
    demand, _ = create_demand(case, "当前求购")
    case.recognizer.plans["人工结束前的旧求购"] = [{"intent": "buy", "filters": demand["filters"], "quantity": 5}]
    receipt = case.ingest(text="人工结束前的旧求购")
    response = decide(case, case.store.get("demand", demand["id"]), decision, reason="原文核对后结束当前事项")
    assert response.status_code == 200, response.text
    case.clock.advance(31)
    case.worker()
    assert len(case.store.list("demand")) == 1
    assert case.store.get("demand", demand["id"])["state"] == ("completed" if decision == "complete" else "cancelled")
    assert any(issue["reason"] == "stale_before_manual_correction" and issue["subject_id"] == receipt["batch_id"]
               for issue in case.store.list("issue"))


def test_normal_full_multiple_accepted_models_share_quantity_and_recheck_structured_facts(tmp_path, monkeypatch):
    case = BridgeHarness(tmp_path)
    options = [{"brand_source": "explicit", "catalog_model_id": "apple-14", "model_name": "iPhone 14",
                "filters": {"brand": "苹果", "model": "iPhone 14"}},
               {"brand_source": "explicit", "catalog_model_id": "apple-15-pro", "model_name": "iPhone 15 Pro",
                "version": "Pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro"}}]
    purchase = {"intent": "buy", "model_options": options, "quantity": 5,
                "options": {"capacity": ["128G", "256G"]}, "unrestricted": ["color"],
                "requirements": {"original": True, "battery_min": 85}}
    normal_full(case, tmp_path, monkeypatch, tool_call("lookup_phone_models", {"query": "iPhone 14"}),
                tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}), tool_call("finish", {"intents": [purchase]}))
    case.backend.products = [{"id": "listing-14", "stock_id": "stock-14", "brand": "苹果", "model": "iPhone 14",
        "capacity": "128G", "original": True, "battery_health": 90, "quantity": 3, "price": 2000,
        "status": "available", "version": 1, "seller_id": "seller", "group_id": "g1"},
        {"id": "listing-15", "stock_id": "stock-15", "brand": "苹果", "model": "15 Pro", "capacity": "256G",
         "original": True, "battery_health": 90, "quantity": 2, "price": 2500, "status": "available", "version": 1,
         "seller_id": "seller", "group_id": "g1"}]
    query = case.backend.query_goods
    monkeypatch.setattr(case.backend, "query_goods", lambda *args, **kwargs: {**query(*args, **kwargs),
                        "complete": True, "source": "synthetic-full-adapter"})
    case.clock.advance(1)
    receipt = case.ingest(text="求购iPhone 14或iPhone 15 Pro，共5台，128G或256G，颜色不限，要原机电池85以上")
    case.clock.advance(31)
    case.worker()
    demand, = case.store.list("demand")
    assert demand["quantity"] == 5
    assert demand["match_status"] == "checked"
    assert demand["match_quantity"] == 5
    assert demand["match_count"] == 2
    assert len(case.store.get("match_check", demand["id"])["model_queries"]) == 2
    detail = case.client.get(PREFIX + "/matters/demand/" + demand["id"]).json
    assert detail["source_batches"][0]["purchase_intake"]["intent"] == purchase
    assert "共享" in case.store.actions()[0]["payload"].get("text", "") or not case.store.actions()[0]["kind"] == "message"
    case.backend.products[1].pop("battery_health")
    response = decide(case, case.store.get("demand", demand["id"]), "correct", filters=demand["filters"],
                      reason="按当前条件重新核对库存属性")
    assert response.status_code == 200, response.text
    current = case.store.get("demand", demand["id"])
    assert current["match_status"] == "unavailable"
    assert current["match_quantity"] is None
    assert current["match_count"] is None
    assert current["filters"] == demand["filters"]
    assert case.messenger.sends == []


def full_input(case, model, text, *intents, group="g1", sender="buyer"):
    model.responses = iter([tool_call("finish", {"intents": list(intents)})])
    receipt = case.ingest(text=text, group=group, sender=sender)
    case.clock.advance(31)
    case.worker()
    return receipt


def test_normal_full_generic_lifecycle_preserves_unique_ownership_continuation_and_endings(tmp_path, monkeypatch):
    case = BridgeHarness(tmp_path)
    raw = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-14", "model_name": "iPhone 14",
           "filters": {"brand": "苹果", "model": "iPhone 14"}, "quantity": 5}
    model = normal_full(case, tmp_path, monkeypatch, tool_call("lookup_phone_models", {"query": "iPhone 14"}),
                        tool_call("finish", {"intents": [raw]}))
    case.clock.advance(1)
    case.ingest(text="求购iPhone 14共5台")
    case.clock.advance(31)
    case.worker()
    first, = case.store.list("demand")
    full_input(case, model, "同一项改黑色", {"intent": "revise", "demand_id": first["id"], "filters": {"color": "黑色"}})
    current = case.store.get("demand", first["id"])
    assert current["condition_version"] == 2
    assert current["filters"]["color"] == "黑色"
    full_input(case, model, "继续这项", {"intent": "buy", "demand_id": first["id"]})
    assert len(case.store.list("demand")) == 1
    assert case.store.get("demand", first["id"])["condition_version"] == 2
    full_input(case, model, "已收两台", {"intent": "complete", "demand_id": first["id"], "quantity": 2})
    assert case.store.get("demand", first["id"])["completed_quantity"] == 2
    full_input(case, model, "他人试图取消", {"intent": "cancel", "demand_id": first["id"]}, sender="other")
    full_input(case, model, "异群试图取消", {"intent": "cancel", "demand_id": first["id"]}, group="g2")
    assert case.store.get("demand", first["id"])["state"] == "active"
    full_input(case, model, "剩下收齐了", {"intent": "complete", "demand_id": first["id"]})
    assert case.store.get("demand", first["id"])["state"] == "completed"
    assert case.messenger.sends == []


@pytest.mark.parametrize("answer", [
    {"auto_send": True, "final_action": "reply", "risk_level": "low", "reply": "这是一条合成客服答复"},
    {"auto_send": False, "final_action": "handoff", "risk_level": "high", "reply": "人工核对"},
    RuntimeError("synthetic customer service unavailable"),
])
def test_normal_full_keeps_customer_service_and_clarification_when_new_purchase_needs_review(tmp_path, monkeypatch, answer):
    case = BridgeHarness(tmp_path)
    model = normal_full(case, tmp_path, monkeypatch)

    def endpoint_request(endpoint, method, path, body):
        if path == "/api/chat":
            if isinstance(answer, Exception):
                from middle_platform.contracts import IntegrationUnavailable
                raise IntegrationUnavailable("synthetic customer service unavailable")
            return copy.deepcopy(answer)
        return model.request(method, path, body)

    monkeypatch.setattr("middle_platform.server.JsonEndpoint.request", endpoint_request)
    full_input(case, model, "咨询与待核新求购", {"intent": "buy", "filters": {"model": "目录尚未消歧"}},
               {"intent": "customer_service"}, {"intent": "clarify", "text": "请确认具体哪条旧事项？"})
    assert case.store.list("demand") == []
    assert len(case.store.list("clarification")) == 1
    batch, = case.store.list("batch")
    assert batch["state"] == "blocked"
    assert batch["recognition"]["purchase_intake"]["status"] == "needs_review"
    if isinstance(answer, dict) and answer.get("auto_send"):
        assert any(action["payload"].get("category") == "" and action["payload"].get("text") == answer["reply"]
                   for action in case.store.actions() if action["kind"] == "message")
    else:
        assert any(issue["reason"].startswith(("customer_service", "intent_")) for issue in case.store.list("issue"))
    assert case.messenger.sends == []
