"""Public runtime checks on a workbench connected to an isolated trade ledger."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from threading import Barrier
import time
import urllib.request

import pytest

from middle_platform.business import TradeService
from middle_platform.notifications import FeishuIssueNotifier, IssueNotificationDispatcher
from middle_platform.server import create_app
from middle_platform.store import TradeStore
from middle_platform.workbench import create_app as create_workbench
from tests.test_trade_business import Backend, Messenger, Recognizer, product
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, BUYER, GROUP, ORIGIN, TEXT, _LocalResponse, callback, wecom_workbench
from tests.test_workbench_bridge import BridgeHarness, forbid_network
from tests.test_workbench_group_product_posts import offer
from tests.test_workbench_wecom_group_replies import replies, review
from tests.test_workbench_wecom_group_rules import case, enable, purchase, run


def test_full_mode_reports_executed_stages_without_claiming_missing_adapters(tmp_path):
    case = BridgeHarness(tmp_path)
    settings = replace(case.settings, runtime_mode="full", runtime_version="isolated-test")
    case.service.settings = settings
    case.application = create_app(settings, service=case.service, notifications=case.notifications)
    case.client = case.application.test_client()
    case.login()
    initial = case.state()["readiness"]["runtime"]
    assert initial["mode"] == "full"
    assert initial["version"] == "isolated-test"
    assert initial["runners"]["internal_run"]["status"] == "not_observed"
    assert initial["modules"]["new_seller"]["missing"] == ["seller_history", "native_quote_channel"]
    assert initial["verification"]["live"] == "not_verified"

    case.clock.advance(2)
    case.ingest()
    case.clock.advance(31)
    case.worker()
    state = case.state()
    executed = state["readiness"]["runtime"]
    assert executed["runners"]["internal_run"]["last_finished_at"]
    for name in ("batches", "maintenance", "refresh", "followups", "dispatch", "patrol", "first_lookup", "arrivals", "new_seller"):
        assert executed["modules"][name]["last_finished_at"]
    assert len(state["demands"]) == 1
    assert len(case.messenger.sends) == 1


def test_full_runtime_keeps_other_stages_running_after_dependency_failure(tmp_path, monkeypatch):
    case = BridgeHarness(tmp_path)
    settings = replace(case.settings, runtime_mode="full", runtime_source="synthetic")
    case.service.settings = settings
    case.application = create_app(settings, service=case.service, notifications=case.notifications)
    case.client = case.application.test_client()
    case.login()

    def unavailable():
        raise TimeoutError("sensitive fixture text must not appear in status")

    monkeypatch.setattr(case.service.group_rules, "run", unavailable)
    case.clock.advance(2)
    case.ingest()
    case.clock.advance(31)
    case.worker()
    report = case.state()["readiness"]["runtime"]
    assert report["modules"]["first_lookup"]["last_error"] == "TimeoutError"
    assert "sensitive fixture text" not in json.dumps(report)
    assert report["modules"]["arrivals"]["last_success_at"]
    assert len(case.messenger.sends) == 1


def test_full_native_restarts_hold_old_triggers_but_keep_older_eligible_quote_targets(replies):
    case = replies
    full = {"runtime_mode": "full", "runtime_source": "synthetic"}
    case.start(reminders=False, **full)
    original = offer(case)
    case.ingest(original)
    run(case, 31)
    enable(case)
    before_restart = purchase(case, "求购第一台合成手机")
    run(case, 31)
    case.start(reminders=False, **full)
    run(case, 300)
    assert review(case, before_restart)["actions"][0]["reason"] == "runtime_trigger_not_current"
    assert case.channel.calls == []

    fresh = purchase(case, "求购第二台合成手机")
    assert case.ingest(fresh)["status"] == "duplicate"
    run(case, 300)
    submitted, = case.channel.calls
    assert submitted["quote"]["event_id"] == original["event_id"]
    assert submitted["mention_member_ids"] == [fresh["sender_id"]]
    assert review(case, fresh)["actions"][0]["status"] == "submitted"
    case.start(reminders=False, **full)
    assert case.ingest(fresh)["status"] == "duplicate"
    run(case, 300)
    assert case.channel.calls == [submitted]

    recovered = purchase(case, "合成恢复求购", delivery_mode="recovery")
    run(case, 300)
    assert review(case, recovered)["actions"][0]["reason"] == "wecom_recovery_no_send"
    assert case.channel.calls == [submitted]


def test_full_native_missing_or_ambiguous_trigger_and_interrupted_reservation_do_not_submit(replies):
    case = replies
    case.start(reminders=False, runtime_mode="full", runtime_source="synthetic")
    original = offer(case)
    case.ingest(original)
    native = case.service.group_replies.outbound
    quote = {field: original[field] for field in ("event_id", "message_id", "sender_id")}
    quote["text"] = original["content"]["text"]
    identity = {"route": case.route, "source_event_id": original["event_id"]}

    def prepare(key):
        return native.native_action(key=key, route=case.route, quote=quote, text="isolated verification")

    assert native.attempt("missing", {"route": case.route}, lambda: prepare("missing"))["status"] == "not_sent"
    ambiguous = {**identity, "purchase_event_id": original["event_id"]}
    assert native.attempt("ambiguous", ambiguous, lambda: prepare("ambiguous"))["reason"] == "runtime_trigger_not_current"
    unavailable = {"route": case.route, "purchase_event_id": "missing-event"}
    assert native.attempt("unknown-source", unavailable, lambda: prepare("unknown-source"))["status"] == "not_sent"

    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        native.attempt("interrupted", identity, interrupted)
    assert native.attempt("interrupted", identity, lambda: prepare("interrupted"))["status"] == "unknown"
    assert not case.channel.calls


def test_connected_full_runtime_runs_scrm_batch_maintenance_and_notification_once(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    trade = source.trade
    route = {"scope": trade.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    secret_file = tmp_path / "feishu.key"
    secret_file.write_text("synthetic-notifier-secret", encoding="utf-8")
    settings = replace(trade.settings, runtime_mode="full", runtime_source="synthetic", runtime_version="fixture-01",
        runtime_poll_seconds=0.04, background_enabled=True, wecom_group_mode="production", posting_compliance_enabled=True,
        feishu_enabled=True, batch_seconds=10)
    backend = Backend()
    backend.permissions[BUYER] = {GROUP}
    backend.products = [product(model="15 Pro", group=GROUP)]
    messenger = Messenger()
    recognizer = Recognizer()
    recognizer.plans[TEXT] = [{"intent": "buy", "filters": {"model": "15 Pro", "capacity": "256G"}, "quantity": 1}]
    malformed = "求购缺条件的合成手机"
    recognizer.plans[malformed] = [{"intent": "buy", "filters": {}}]
    backend.membership = "joined"
    notifications = []

    def feishu_transport(method, url, headers, body, timeout):
        assert method == "POST"
        if url.endswith("/tenant_access_token/internal"):
            return 200, b'{"code":0,"tenant_access_token":"fixture-access-token","expire":3600}'
        assert url.endswith("/im/v1/messages?receive_id_type=chat_id")
        notifications.append(json.loads(body))
        return 200, b'{"code":0,"data":{"message_id":"om_fixture"}}'

    notifier = FeishuIssueNotifier("cli_fixture", secret_file, "oc_fixture", "https://example.invalid/workbench",
                                  enabled=True, transport=feishu_transport)
    backend_apps = []

    def start():
        store = TradeStore(tmp_path / "full-trade.sqlite3", settings.scope, clock=trade.clock)
        service = TradeService(store, backend, messenger, recognizer, settings, clock=trade.clock,
            group_route_reader=lambda: [{"route": route, "name": "Synthetic group"}],
            group_rule_catalog=lambda selected, posts: {"route": selected, "source": "fixture", "observed_at": int(trade.clock()),
                                                        "complete": True, "products": {}},
            posting_classifier=lambda text: {"category": "purchase", "evidence": "求购"})
        application = create_app(settings, service=service, notifications=IssueNotificationDispatcher(store, notifier))
        backend_apps.append(application)
        trade.application = application
        trade.client = application.test_client()
        return service

    def stop(application):
        for stop_key, thread_key in (("business_poll_stop", "business_poll_thread"), ("notification_stop", "notifications_thread")):
            application.extensions[stop_key].set()
            application.extensions[thread_key].join(timeout=5)
            assert not application.extensions[thread_key].is_alive()

    def loopback(_opener, request, timeout=None):
        assert request.full_url.startswith(ORIGIN + "/")
        path = request.full_url[len(ORIGIN):]
        if path == "/api/events":
            response = trade.application.test_client().open(path, method=request.get_method(), data=request.data,
                                                            headers=dict(request.header_items()))
            if response.status_code == 202:
                source.receipts.append(response.json)
        else:
            response = trade.client.open(path, method=request.get_method(), data=request.data, headers=dict(request.header_items()))
        return _LocalResponse(response)

    def wait_for(predicate):
        until = time.monotonic() + 8
        while time.monotonic() < until:
            state = frontend.get("/api/state")
            assert state.status_code == 200, state.text
            if predicate(state.json):
                return state.json
            time.sleep(0.05)
        pytest.fail("full runtime did not publish the expected business readback")

    patch.setattr(urllib.request.OpenerDirector, "open", loopback)
    source.scrm.CONFIG.update(MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous", MIDDLE_PLATFORM_WECOM_SENDER="",
                              MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="")
    try:
        start()
        frontend = create_workbench(tmp_path / "connected-ui", mode="connected", remote_url=ORIGIN,
            remote_username=settings.operator_id, remote_password_file=settings.operator_key_file,
            users={"admin": {"password": "isolated-ui-password", "role": "admin"}}).test_client()
        login = frontend.post("/api/session", json={"username": "admin", "password": "isolated-ui-password"})
        assert login.status_code == 200
        csrf = {"X-CSRF-Token": login.json["csrf"]}
        whitelist_path = "/api/workbench/wecom-group-whitelist"
        current = frontend.get(whitelist_path).json
        saved = frontend.put(whitelist_path, headers=csrf, json={"expected_version": current["version"],
            "route_revision": current["route_revision"], "selections": [{"route": route, "category": "production"}]})
        assert saved.status_code == 200, saved.text
        policy = frontend.get("/api/state").json["policies"]
        saved = frontend.post("/api/workbench/policies", headers=csrf, json={"expected_version": policy["version"],
            "values": {"batch_seconds": 4, "followup_start_hour": 8}, "reason": "synthetic saved runtime policy"})
        assert saved.status_code == 200, saved.text
        handoff = source.scrm.MiddlePlatformBridge(source.scrm.db_connect, lambda: source.scrm.CONFIG, clock=trade.clock,
            transport=lambda request, timeout=None: loopback(None, request, timeout), trade_inbox_active=lambda: True)
        assert handoff.deliver_once() is False

        trade.clock.advance(1)
        payload = callback("950001", int(trade.clock()))
        assert source.submit(payload) == source.submit(payload) == (200, b"ok")
        assert handoff.deliver_once() is True
        assert source.receipts[-1]["quiet_at"] == trade.clock() + 4
        assert len(source.rows("messages")) == 1
        assert not frontend.get("/api/state").json["demands"]
        trade.clock.advance(5)
        barrier = Barrier(2)

        def orchestrated(round_id):
            barrier.wait(timeout=5)
            with trade.application.test_client() as client:
                return client.post("/internal/run", json={"_rule": "trade-events", "_run_id": round_id, "events": []},
                                   headers=trade.token("internal")).status_code

        with ThreadPoolExecutor(2) as pool:
            assert list(pool.map(orchestrated, ["one", "two"])) == [200, 200]
        assert len(wait_for(lambda state: len(state["demands"]) == 1)["demands"]) == 1
        sent, = messenger.sends
        assert sent[0]["conversation_id"] == GROUP and sent[0]["entries"][0]["demand_id"]

        maintenance = {"type": "membership.changed", "event_id": "fixture-membership", "sender_id": BUYER,
                       "group_id": GROUP, "occurred_at": trade.clock(), **route}
        client = trade.application.test_client()
        assert client.post("/api/events", json=maintenance, headers=trade.token("api")).json["status"] == "accepted"
        assert client.post("/api/events", json=maintenance, headers=trade.token("api")).json["status"] == "duplicate"
        wait_for(lambda state: any(action["kind"] == "backend" and action["state"] == "confirmed" for action in state["actions"]))
        executed, = backend.executions
        assert executed[0] == "sync_membership" and executed[1]["membership_state"] == "joined"

        trade.clock.advance(1)
        assert source.submit(callback("950002", int(trade.clock()), text=malformed)) == (200, b"ok")
        assert handoff.deliver_once() is True
        trade.clock.advance(5)
        state = wait_for(lambda state: any(row["state"] == "submitted" for row in state["notification_delivery"]))
        assert state["notification_delivery"][0]["outcome"]["message_id"] == "om_fixture"
        assert len(notifications) == 1 and "fixture" in notifications[0]["receive_id"]
        runtime = state["readiness"]["runtime"]
        assert runtime["assets_match"] is True
        assert runtime["runners"]["business_poll"]["thread_alive"] is True
        assert runtime["runners"]["notifications"]["last_finished_at"]
        assert runtime["modules"]["patrol"]["missing"] == ["roster"]
        assert runtime["modules"]["batches"]["last_counts"]["completed"] >= 0

        rules_path = "/api/workbench/wecom-group-rules"
        rule_config = frontend.get(rules_path).json["routes"][0]["settings"]
        changed = {**rule_config, "purchase_wait_minutes": 9, "work_start": "08:30"}
        saved_rules = frontend.put(rules_path + "/settings", headers=csrf, json={"route": route, "settings": changed})
        assert saved_rules.status_code == 200, saved_rules.text
        paused = frontend.post("/api/workbench/controls", headers=csrf, json={"scope_type": "global", "scope_id": "all",
            "paused": True, "reason": "synthetic persisted pause before restart"})
        assert paused.status_code == 200, paused.text

        stopped = backend_apps[-1]
        stop(stopped)
        assert wait_for(lambda state: state["readiness"]["runtime"]["runners"]["business_poll"]["status"] == "stopped")
        start()
        assert trade.application.test_client().post("/api/events", json=maintenance, headers=trade.token("api")).json["status"] == "duplicate"
        after = wait_for(lambda state: state["readiness"]["runtime"]["runners"]["notifications"].get("last_finished_at"))
        assert after["policies"]["values"]["batch_seconds"] == 4
        assert after["readiness"]["runtime"]["active_groups"] == [GROUP]
        assert after["readiness"]["runtime"]["blocked_groups"][GROUP][0]["scope_type"] == "global"
        assert frontend.get(rules_path).json["routes"][0]["settings"] == changed
        assert messenger.sends == [sent] and backend.executions == [executed] and len(notifications) == 1
    finally:
        for application in backend_apps:
            stop(application)
