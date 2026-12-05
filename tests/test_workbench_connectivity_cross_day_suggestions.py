"""Persistent source, standard full decisions and connected manual suggestions."""

import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import Event, Thread

import pytest
from werkzeug.serving import make_server

from tests.test_seller_intake import ITEM_15, LINK_15, seller_intent
from middle_platform.server import create_app
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, GROUP, wecom_workbench
from tests.test_workbench_connectivity_group_product_evidence import EvidenceCase
from tests.test_workbench_connectivity_seller_intake import PASSWORD


PATH = "/api/workbench/wecom-group-arrivals"
RULES = "/api/workbench/wecom-group-rules"


class CrossDayCase(EvidenceCase):
    def __init__(self, source, patch, directory, *, reply_reader=None):
        self.catalog_reads = []
        self.catalog_complete = True
        self.reply_reader = reply_reader
        self.specification = {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G", "quantity": 2}
        source.trade.clock.now = datetime(2026, 11, 13, 15, 40, tzinfo=timezone.utc).timestamp()
        super().__init__(source, patch, directory)
        self.route = {"scope": self.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}

    def start(self):
        self.adapters["group_rule_catalog"] = self.catalog
        self.adapters["group_rule_reply"] = self.reply_reader
        super().start()

    def catalog(self, route, posts):
        self.catalog_reads.append(copy.deepcopy({"route": route, "posts": posts}))
        return {"route": route, "source": "synthetic-group-catalog", "observed_at": int(self.clock()),
                "complete": self.catalog_complete,
                "products": {post["event_id"]: {"product_id": "phone-evidence", **self.specification} for post in posts}}

    def rules(self):
        response = self.frontend.get(RULES)
        assert response.status_code == 200, response.text
        return response.json["routes"][0]

    def configure(self, **changes):
        current = self.rules()
        response = self.frontend.put(RULES + "/settings", headers=self.csrf, json={"route": self.route,
            "settings": {**current["settings"], **changes}, "expected_version": current["settings_version"],
            "expected_global_version": current["global_reply_version"],
            "reply_modes": {name: value["mode"] for name, value in current["reply_text"].items()}})
        assert response.status_code == 200, response.text
        return response.json

    def activate(self, *, enabled=True, rule="purchase_followup"):
        response = self.frontend.put(RULES + "/activation", headers=self.csrf,
            json={"route": self.route, "rule": rule, "enabled": enabled})
        assert response.status_code == 200, response.text
        self.clock.advance(1)
        return response.json

    def buy(self, *, quantity=2, text=None):
        text = text or f"求购 iPhone 15 Pro 256G {quantity}台"
        event_id, raw = self.submit_native(text, reply_conversation_id=GROUP, clientMsgId=self.serial + 100001)
        self.deliver()
        self.recognize([{"intent": "buy", "brand_source": "explicit", "model_name": "iPhone 15 Pro",
            "catalog_model_id": "apple-15-pro", "version": "Pro",
            "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"}, "quantity": quantity}])
        self.clock.advance(300)
        self.case.worker()
        record = next(row for row in self.rules()["records"] if row["event_id"] == event_id)
        return record, raw

    def purchase_update(self, text, intent):
        event_id, raw = self.submit_native(text, reply_conversation_id=GROUP, clientMsgId=self.serial + 100001)
        self.deliver()
        self.recognize([intent])
        return event_id, raw

    def arrival(self, *, midnight=True):
        if midnight:
            self.clock.now = datetime(2026, 11, 13, 16, 1, tzinfo=timezone.utc).timestamp()
        event_id, raw = self.submit_native(ITEM_15 + " " + LINK_15, sender="fixture-seller",
            reply_conversation_id=GROUP, clientMsgId=self.serial + 100001)
        self.deliver()
        self.recognize([seller_intent(source_message_ids=[event_id])])
        return self.post(event_id), raw

    def suggestions(self):
        response = self.frontend.get(PATH)
        assert response.status_code == 200, response.text
        return response.json["suggestions"]

    def follow(self, row):
        return self.frontend.post(PATH + "/" + row["id"] + "/followed", headers=self.csrf, json={})

    def decide(self, row, decision, **fields):
        demand = self.detail("demand", row["empty"]["demand_id"])
        response = self.frontend.post("/api/matters/demand/" + demand["id"] + "/decisions", headers=self.csrf,
            json={"decision": decision, "expected_version": demand["_version"], "reason": "合成人工核对", **fields})
        assert response.status_code == 200, response.text
        return response.json

    def ready(self, **settings):
        if settings:
            self.configure(**settings)
        self.activate(rule="purchase_lookup")
        self.activate()
        purchase, raw = self.buy()
        assert purchase["state"] == "empty", purchase
        post, original = self.arrival()
        row, = self.suggestions()
        return purchase, raw, post, original, row


def test_connected_suggestion_separates_trigger_from_latest_read_only_evidence(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    purchase, _, original, _, row = case.ready(followup_hours=2)
    assert row["state"] == "pending"
    assert row["match"]["event_id"] == original["event_id"]
    assert row["current_candidate"]["recommendation"]["state"] == "recommendable"
    assert row["current_candidate"]["evidence_check"] == original["evidence_check"]
    assert row["current_candidate"]["recheck_revision"] == original["recheck_revision"]
    assert row["current_purchase"]["quantity"] == 2
    assert row["deadline"] == {"followup_hours": 2, "settings_version": 1,
        "purchase_occurred_at": purchase["occurred_at"], "configured_expires_at": purchase["occurred_at"] + 7200,
        "created_expires_at": purchase["occurred_at"] + 7200}
    before = copy.deepcopy((case.reads, case.catalog_reads, case.state()["evidence"], case.case.store.actions()))
    assert case.suggestions() == case.suggestions() == [row]
    assert (case.reads, case.catalog_reads, case.state()["evidence"], case.case.store.actions()) == before
    case.clock.advance(1)
    case.proof = {"availability": "off_shelf"}
    reviewed = case.recheck(original)
    assert reviewed.status_code == 200, reviewed.text
    current, = case.suggestions()
    assert current["state"] == "inactive"
    assert "off_shelf" in current["eligibility"]["reasons"]
    assert current["current_candidate"]["recommendation"]["state"] == "excluded"
    assert current["match"] == row["match"]
    assert case.follow(current).status_code == 409
    assert source.rows("middle_platform_outbound") == []
    assert case.case.messenger.sends == [] and case.backend.executions == []


@pytest.mark.parametrize("change", ["conditions", "paused", "deadline"])
def test_manual_follow_rejects_changes_during_authoritative_evidence_read(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    _, _, _, _, row = case.ready()

    def changed():
        case.during_read = None
        if change == "conditions":
            case.decide(row, "correct", filters={"model": "iPhone 15 Pro", "capacity": "512G"})
        elif change == "paused":
            response = case.frontend.post("/api/workbench/controls", headers=case.csrf,
                json={"scope_type": "global", "scope_id": "all", "paused": True, "reason": "合成复核竞态"})
            assert response.status_code == 200, response.text
        else:
            case.clock.now = row["expires_at"]

    case.during_read = changed
    response = case.follow(row)
    assert response.status_code == 409, response.text
    current, = case.suggestions()
    assert current["state"] == ("expired" if change == "deadline" else "inactive")
    assert "followed_by" not in current and "followed_at" not in current
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("reader_phase", ["product", "member", "reply"])
def test_separate_public_writer_can_correct_demand_while_follow_reads_evidence(wecom_workbench, tmp_path, reader_phase):
    source, patch = wecom_workbench
    reply_calls = []

    def reply_reader(event, original):
        reply_calls.append(event["event_id"])
        during_read()
        return {"event_id": event["event_id"], "target_event_id": original["event_id"],
            "source": "synthetic-native-reply", "product": {**case.specification, "status": "available"}}

    case = CrossDayCase(source, patch, tmp_path, reply_reader=reply_reader if reader_phase == "reply" else None)
    purchase, raw, _, _, row = case.ready()
    if reader_phase == "reply":
        reply_id, _ = case.submit_native("我有符合条件的两台手机", sender="fixture-seller", reply_conversation_id=GROUP,
            quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}],
                   "display_text": "我有符合条件的两台手机"})
        case.deliver()
        reply_batch = case.detail("batch", source.receipts[-1]["batch_id"])
        accepted_reply = next(event for event in reply_batch["events"] if event["event_id"] == reply_id)
        assert accepted_reply["content"]["wecom_posting"] == {"quote_status": "linked",
            "quoted_message_id": purchase["message_id"], "reply_text": "我有符合条件的两台手机"}

    writer_app = create_app(case.settings, notifications=case.case.notifications, trade_adapters=case.adapters)
    client = writer_app.test_client()
    login = client.post("/api/session", json={"username": case.settings.operator_id,
        "password": case.case.credentials["operator"].read_text(encoding="utf-8")})
    assert login.status_code == 200, login.text
    demand_path = "/api/workbench/bridge/matters/demand/" + row["empty"]["demand_id"]
    demand_response = client.get(demand_path)
    assert demand_response.status_code == 200, demand_response.text
    demand = demand_response.json
    started, completed = Event(), Event()
    results = []
    diagnostic = {}
    writer = None

    def correct():
        try:
            started.set()
            results.append(client.post(demand_path + "/decisions",
                headers={"X-CSRF-Token": login.json["csrf"]}, json={"decision": "correct",
                    "expected_version": demand["_version"], "reason": "独立写者在证据读取期间核对条件",
                    "filters": {"model": "iPhone 15 Pro", "capacity": "512G"}}))
        finally:
            completed.set()

    def during_read():
        nonlocal writer
        case.during_read = None
        writer = Thread(target=correct, daemon=True)
        writer.start()
        assert started.wait(1)
        diagnostic["writer_finished_during_reader"] = completed.wait(3)

    if reader_phase == "product":
        case.during_read = during_read
    elif reader_phase == "member":
        original_resolve = case.backend.resolve_member
        armed = True

        def resolve(sender, group):
            nonlocal armed
            if armed:
                armed = False
                during_read()
            return original_resolve(sender, group)

        patch.setattr(case.backend, "resolve_member", resolve)
    try:
        response = case.follow(row)
    finally:
        if writer:
            writer.join(timeout=10)
    assert completed.is_set() and len(results) == 1, {**diagnostic, "follow_status": response.status_code,
        "follow_response": response.text, "reply_calls": reply_calls}
    assert results[0].status_code == 200, results[0].text
    current, = case.suggestions()
    assert current["state"] == "inactive" and "purchase_conditions_changed" in current["eligibility"]["reasons"]
    assert current["current_purchase"]["filters"] == {"model": "15 Pro", "capacity": "512G"}
    assert "followed_at" not in current
    if reader_phase == "reply":
        assert reply_calls == [reply_id]
        record = next(item for item in case.rules()["records"] if item["event_id"] == purchase["event_id"])
        assert record["state"] == "skipped" and record["reason"] == "verified_native_reply"
        assert record["reply"]["event_id"] == reply_id
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
    assert case.backend.executions == []
    assert diagnostic["writer_finished_during_reader"], {"phase": reader_phase, **diagnostic,
        "follow_status": response.status_code, "writer_status": results[0].status_code}
    assert response.status_code == 409, response.text


def test_runtime_distinguishes_manual_suggestions_from_automatic_arrival_delivery(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    case.ready()
    runtime = case.state()["readiness"]["runtime"]
    arrival = runtime["modules"]["arrivals"]
    assert runtime["sending_enabled"] is False
    assert "native_mention_quote_channel" in arrival["missing"]
    manual = arrival["functions"]["manual_suggestions"]
    automatic = arrival["functions"]["same_day_push"]
    assert manual["switch_on"] is True and manual["groups"] == [GROUP]
    assert manual["missing"] == []
    assert set(manual["dependencies"]) == {"route_catalog", "group_catalog", "product_evidence"}
    assert automatic["switch_on"] is False
    assert "native_mention_quote_channel" in automatic["missing"]
    assert "last_finished_at" not in manual and "last_finished_at" not in automatic


def test_connected_manual_follow_survives_restart_and_never_advances_purchase(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    purchase, raw, original, original_raw, row = case.ready(followup_hours=2)
    before = copy.deepcopy(case.detail("demand", purchase["demand_id"]))
    response = case.follow(row)
    assert response.status_code == 200, response.text
    followed = response.json
    assert followed["state"] == "followed"
    assert followed["followed_by"] == "pilot-operator/admin"
    assert followed["followed_at"] == case.clock()
    assert case.detail("demand", purchase["demand_id"]) == before
    assert case.follow(row).json == followed
    assert source.submit(raw) == source.submit(original_raw) == (200, b"ok")
    assert source.deliver_once() is False
    case.start()
    assert case.suggestions() == [followed]
    assert case.post(original["event_id"])["evidence_check"] == followed["current_candidate"]["evidence_check"]
    case.clock.now = row["expires_at"]
    current, = case.suggestions()
    assert current["state"] == "followed" and current["eligibility"]["state"] == "expired"
    assert current["followed_by"] == followed["followed_by"] and current["followed_at"] == followed["followed_at"]
    assert case.detail("demand", purchase["demand_id"]) == before
    assert len(source.rows("messages")) == len(source.rows("middle_platform_source_outbox")) == 2
    assert source.rows("middle_platform_outbound") == []
    assert case.case.messenger.sends == [] and case.backend.executions == []


@pytest.mark.parametrize("change", ["claim", "pending_shipment", "shipment", "off_shelf", "failure"])
def test_latest_explicit_review_disables_stale_manual_suggestions_without_refresh_reads(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    _, _, original, raw, row = case.ready()
    case.clock.advance(2)
    if change == "claim":
        case.submit_native("１", sender="another-buyer", reply_conversation_id=GROUP,
            quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": "１"})
        case.deliver()
    elif change == "failure":
        case.read_error = TimeoutError()
    elif change == "off_shelf":
        case.proof = {"availability": "off_shelf"}
    else:
        case.proof = {"orders": [{"order_id": "synthetic-arrival-order", "product_id": "phone-evidence",
            "status": "shipped" if change == "shipment" else "pending_shipment", "occurred_at": int(case.clock())}]}
    response = case.recheck(original)
    assert response.status_code == 200, response.text
    current, = case.suggestions()
    assert current["state"] == ("needs_review" if change == "failure" else "inactive")
    assert current["match"] == row["match"]
    assert current["current_candidate"]["recommendation"] == response.json["recommendation"]
    if change == "claim":
        assert current["current_candidate"]["first_sale"]["state"] == "claimed"
    if change == "shipment":
        assert current["current_candidate"]["first_sale"]["state"] == "confirmed"
    before = copy.deepcopy((case.reads, case.catalog_reads, case.state()["evidence"], case.case.store.actions()))
    assert case.suggestions() == [current]
    assert case.follow(row).status_code == 409
    assert (case.reads, case.catalog_reads, case.state()["evidence"], case.case.store.actions()) == before
    case.start()
    assert case.suggestions() == [current]
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


def test_lengthening_settings_never_restores_a_suggestion_that_already_expired(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    purchase, _, _, _, row = case.ready(followup_hours=2)
    case.configure(followup_hours=4)
    assert case.suggestions()[0]["expires_at"] == row["expires_at"]
    case.configure(followup_hours=1)
    shortened, = case.suggestions()
    assert shortened["expires_at"] == purchase["occurred_at"] + 3600
    case.clock.now = shortened["expires_at"]
    assert case.suggestions()[0]["state"] == "expired"
    case.configure(followup_hours=2)
    current, = case.suggestions()
    assert current["state"] == "expired"
    assert current["expires_at"] == shortened["expires_at"]
    assert current["deadline"]["created_expires_at"] == row["expires_at"]
    unchanged = copy.deepcopy((current, case.state()["evidence"]))
    case.configure(followup_hours=2)
    assert (case.suggestions()[0], case.state()["evidence"]) == unchanged
    case.start()
    assert case.suggestions() == [current]


def test_followed_history_keeps_its_processing_deadline_when_settings_shorten(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    _, _, _, _, row = case.ready(followup_hours=2)
    response = case.follow(row)
    assert response.status_code == 200, response.text
    followed = response.json
    case.configure(followup_hours=1)
    current, = case.suggestions()
    assert current["state"] == "followed" and current["expires_at"] == followed["expires_at"]
    assert (current["followed_by"], current["followed_at"]) == (followed["followed_by"], followed["followed_at"])


@pytest.mark.parametrize("change", ["partial", "conditions", "latest_source", "disabled", "reactivated", "revoked"])
def test_current_purchase_route_and_activation_invalidate_without_losing_trigger_history(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    purchase, _, _, _, row = case.ready()
    if change == "partial":
        case.purchase_update("这项已经收到一台", {"intent": "complete", "demand_id": purchase["demand_id"], "quantity": 1})
    elif change == "conditions":
        case.decide(row, "correct", filters={"model": "iPhone 15 Pro", "capacity": "512G"})
    elif change == "latest_source":
        case.purchase_update("这项更新明确求购 iPhone 15 Pro 256G 1台", {"intent": "buy", "demand_id": purchase["demand_id"],
            "brand_source": "explicit", "model_name": "iPhone 15 Pro", "catalog_model_id": "apple-15-pro", "version": "Pro",
            "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"}, "quantity": 1})
    elif change in ("disabled", "reactivated"):
        case.activate(enabled=False)
        if change == "reactivated":
            case.activate()
    else:
        path = "/api/workbench/wecom-group-whitelist"
        current = case.frontend.get(path).json
        response = case.frontend.put(path, headers=case.csrf, json={"expected_version": current["version"],
            "route_revision": current["route_revision"], "selections": [{"route": case.route, "category": "off"}]})
        assert response.status_code == 200, response.text
    current, = case.suggestions()
    assert current["state"] == "inactive"
    assert current["match"] == row["match"] and current["purchase"] == row["purchase"]
    assert case.follow(row).status_code == 409
    if change == "partial":
        assert current["current_purchase"]["quantity"] == 1
        assert "purchase_quantity_changed" in current["eligibility"]["reasons"]
    case.start()
    assert case.suggestions() == [current]
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


def test_catalog_withdrawal_only_performs_existing_authorization_safety_audit(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    _, _, original, _, row = case.ready()
    before = copy.deepcopy((case.reads, case.catalog_reads, case.state()["evidence"], case.case.store.actions()))
    case.routes_file.write_text(json.dumps([]), encoding="utf-8")
    assert case.suggestions() == []
    state = case.state()
    current = case.post(original["event_id"])
    assert current["recommendation"]["state"] == "excluded"
    assert current["wecom_group_current"] is False
    assert case.follow(row).status_code == 404
    audit = [entry for entry in state["evidence"] if entry not in before[2]]
    assert len(audit) == 1 and audit[0]["name"] == "wecom_group_whitelist_changed"
    assert (case.reads, case.catalog_reads, case.case.store.actions()) == (before[0], before[1], before[3])
    assert source.rows("middle_platform_outbound") == []


def test_default_deadline_starts_at_latest_effective_purchase_message(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    case.activate(rule="purchase_lookup")
    case.activate()
    first, _ = case.buy()
    case.clock.advance(60)
    updated_id, raw = case.purchase_update("这项重新明确求购 iPhone 15 Pro 256G 2台", {"intent": "buy",
        "demand_id": first["demand_id"], "brand_source": "explicit", "model_name": "iPhone 15 Pro",
        "catalog_model_id": "apple-15-pro", "version": "Pro",
        "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"}, "quantity": 2})
    case.clock.advance(300)
    case.case.worker()
    updated = next(item for item in case.rules()["records"] if item["event_id"] == updated_id)
    assert updated["state"] == "empty" and updated["demand_id"] == first["demand_id"]
    case.arrival()
    row, = case.suggestions()
    assert row["purchase"]["event_id"] == updated_id
    assert row["purchase"]["text"] == raw["data"]["content"]
    assert row["deadline"]["followup_hours"] == 12
    assert row["expires_at"] == updated["occurred_at"] + 12 * 3600
    assert row["expires_at"] > first["occurred_at"] + 12 * 3600


def test_unknown_purchase_never_claims_a_later_arrival_as_its_first_match(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = CrossDayCase(source, patch, tmp_path)
    case.catalog_complete = False
    case.activate(rule="purchase_lookup")
    case.activate()
    purchase, _ = case.buy()
    assert purchase["state"] == "unknown"
    case.catalog_complete = True
    original, raw = case.arrival()
    assert original["recommendation"]["state"] == "unknown"
    checked = case.recheck(original)
    assert checked.status_code == 200
    assert checked.json["recommendation"]["state"] == "recommendable"
    assert case.suggestions() == []
    case.start()
    assert source.submit(raw) == (200, b"ok") and source.deliver_once() is False
    case.case.worker()
    assert case.suggestions() == []
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


def exercise_cross_day_browser(case, directory):
    case.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
    server = make_server("127.0.0.1", 0, case.frontend_app, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    artifacts = Path(os.environ.get("ORCA_CROSS_DAY_EVIDENCE_DIR", directory / "browser-evidence"))
    artifacts.mkdir(parents=True, exist_ok=True)
    page, journal = None, []
    receipt = {}

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=45,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = json.loads(result.stdout)
        journal.append({"command": arguments[0], "result": reply.get("result"), "error": reply.get("error")})
        assert result.returncode == 0 and reply["ok"], (arguments[0], result.stdout, result.stderr)
        return reply["result"]

    def verify(values, *, selector="main", absent=()):
        expression = "(() => { const body = document.querySelector(" + json.dumps(selector) + ").innerText;"
        expression += "for (const text of " + json.dumps(values, ensure_ascii=False) + ") if (!body.includes(text)) throw new Error('missing: ' + text);"
        expression += "for (const text of " + json.dumps(absent, ensure_ascii=False) + ") if (body.includes(text)) throw new Error('unexpected: ' + text); })()"
        browser("eval", "--expression", expression)

    def navigate(fragment, selector):
        browser("eval", "--expression", "location.hash = " + json.dumps(fragment))
        browser("wait", "--selector", selector)

    def screenshot(name):
        result = browser("screenshot")
        path = result.get("path") if isinstance(result, dict) else None
        if path and Path(path).is_file():
            shutil.copyfile(path, artifacts / name)

    try:
        page = browser("tab", "create", "--worktree", os.environ["ORCA_BROWSER_WORKTREE"],
                       "--url", origin + "/#policies")["browserPageId"]
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        browser("wait", "--selector", '[data-action="admin-wecom-rules-read"]')
        browser("click", "--element", '[data-action="admin-wecom-rules-read"]')
        browser("wait", "--selector", '.admin-wecom-rule-form [name="followup_hours"]')
        verify(["默认 12 小时", "最新有效求购原消息", "延长不会延寿"])
        browser("fill", "--element", '.admin-wecom-rule-form [name="followup_hours"]', "--value", "2")
        browser("click", "--element", '[data-action="admin-wecom-rules-save"]')
        browser("wait", "--text", "群参数 v1")
        for rule in ("purchase_lookup", "purchase_followup"):
            browser("click", "--element", f'[data-action="admin-wecom-rules-activate"][data-rule="{rule}"]')
            browser("wait", "--selector", f'[data-action="admin-wecom-rules-activate"][data-rule="{rule}"][data-enabled="false"]')
            case.clock.advance(1)
        assert case.rules()["settings"]["followup_hours"] == 2
        assert case.suggestions() == []
        purchase, _ = case.buy()
        assert purchase["state"] == "empty"
        original, _ = case.arrival()
        row, = case.suggestions()
        demand = copy.deepcopy(case.detail("demand", purchase["demand_id"]))
        navigate("business/group-arrivals", '[data-action="group-arrivals-follow"]')
        element = f'[data-group-arrival="{row["id"]}"]'
        verify(["触发时命中原帖", "最近一次核实", "最近核实可推荐", "synthetic-order-history", "2 小时",
                "订单历史覆盖：完整", "认领覆盖：完整", "当前剩余量 2", "查看本群原帖并显式复核"], selector=element)
        screenshot("pending.png")
        before = copy.deepcopy((case.reads, case.catalog_reads, case.state()["evidence"], case.case.store.actions()))
        browser("click", "--element", '[data-action="group-arrivals-reload"]')
        browser("wait", "--selector", '[data-action="group-arrivals-follow"]')
        assert (case.reads, case.catalog_reads, case.state()["evidence"], case.case.store.actions()) == before
        browser("click", "--element", f'[data-action="group-arrivals-follow"][data-id="{row["id"]}"]')
        browser("wait", "--text", "已人工跟进")
        followed, = case.suggestions()
        assert followed["state"] == "followed"
        assert case.detail("demand", purchase["demand_id"]) == demand
        case.clock.advance(2)
        case.proof = {"availability": "off_shelf"}
        navigate("business/group-product-posts", '[data-action="group-product-recheck"]')
        browser("click", "--element", f'[data-group-product-post="{original["event_id"]}"] > summary')
        browser("click", "--element", f'[data-action="group-product-recheck"][data-id="{original["event_id"]}"]')
        browser("wait", "--text", "商品已下架")
        case.start()
        browser("reload")
        browser("wait", "--selector", '[data-action="group-product-recheck"]')
        navigate("business/group-arrivals", element)
        verify(["已人工跟进", "pilot-operator/admin", "已失效", "商品已下架", "排除推荐"],
               selector=element, absent=["记录人工跟进"])
        screenshot("followed-after-restart.png")
        current, = case.suggestions()
        assert current["followed_by"] == followed["followed_by"] and current["followed_at"] == followed["followed_at"]
        navigate("settings", ".admin-settings-layout")
        verify(["跨日人工建议", "同日自动到货", "不依赖发送开关、原生通道或自动工作窗口", "沿用到货模块观测"])
        assert case.detail("demand", purchase["demand_id"]) == demand
        assert case.source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
        receipt.update(browser_page_id=page, origin=origin, suggestion_id=row["id"], original_id=original["event_id"],
            reader_calls=len(case.reads), catalog_calls=len(case.catalog_reads), followed_by=followed["followed_by"],
            followed_at=followed["followed_at"], settings_hours=case.rules()["settings"]["followup_hours"],
            group_sends=0, platform_writes=0)
        return receipt
    finally:
        try:
            if page:
                browser("tab", "close", "--page", page)
                receipt["closed"] = True
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            (artifacts / "cross-day-browser-log.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")
            (artifacts / "cross-day-browser-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_CROSS_DAY_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
def test_actual_connected_browser_configures_follows_and_rechecks_after_restart(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    exercise_cross_day_browser(CrossDayCase(source, patch, tmp_path), tmp_path)
