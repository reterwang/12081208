"""Offline acceptance from WeCom callback to one scoped native quote submission."""

import csv
import io
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest

from middle_platform.business import TradeService
from middle_platform.config import Settings
from middle_platform.group_product_csv import PREVIEW_NOTICE
from middle_platform.server import create_app
from middle_platform.wecom_test_purchase_quote import INSPECT_PATH, PATH
from tests.test_group_posting_compliance import PostingBackend
from tests.test_trade_business import Recognizer
from tests.test_wecom_workbench_ingress import (ACCOUNT, BINDING, CLIENT, GROUP, TEXT, callback,
                                               _LocalResponse, post_callback, wecom_workbench)
from tests.test_workbench_group_product_posts import LINK
from tests.test_workbench_wecom_group_whitelist import submission


ORIGIN = "http://127.0.0.1:18082"
TOKEN = "offline-test-quote-machine-key-" * 2
SELLER = "fixture-seller"
OTHER = "R:fixture-other-approved-group"
SWITCHES = {"MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED": "true", "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP": GROUP}


class VendorResponse(io.BytesIO):
    status = 200


class QuoteHarness:
    def __init__(self, case, patch, directory):
        self.case, self.patch, self.scrm = case, patch, case.scrm
        self.clock, self.trade, self.store = case.trade.clock, case.trade, case.trade.store
        self.commands, self.requests, self.inspections = [], [], []
        self.on_response = lambda _command: None
        self.quote_response = {"type": 11068, "code": 200, "client": CLIENT}
        self.mention_response = {"type": 11069, "code": 200, "client": CLIENT}
        self.profile_account = ACCOUNT
        self.key = directory / "test-quote-machine.key"
        self.key.write_text(TOKEN, encoding="ascii")
        self.inventory = directory / "inventory.csv"
        self.client_state = Path(os.environ["SCRM_CLIENT_STATE_FILE"])
        self.update_client(updated_at=int(self.clock()) - 2)
        self.route = {"scope": self.trade.settings.scope, "binding_id": BINDING, "account_id": ACCOUNT, "group_id": GROUP}
        self.other = {**self.route, "group_id": OTHER}
        self.catalog = [{"route": self.route, "name": "Synthetic pilot"}, {"route": self.other, "name": "Synthetic unrelated"}]
        self.settings = replace(self.trade.settings, send_enabled=False, reply_planning_enabled=False, wecom_group_mode="test",
                                group_test_inventory_file=str(self.inventory), posting_group_id=GROUP,
                                posting_account_id=ACCOUNT, posting_binding_id=BINDING, wecom_test_quote_enabled=True,
                                wecom_test_quote_url=ORIGIN, wecom_test_quote_key_file=str(self.key))
        self.recognizer = Recognizer()
        self.start()
        self.select({GROUP: "test", OTHER: "test"})
        self.enable(True)
        self.clock.advance(1)
        self.scrm.WECOM_QUOTE_SESSION.clock = self.clock
        self.scrm.WECOM_QUOTE_SESSION.live_since = self.clock() - 2
        for name, value in {**SWITCHES, "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE": str(self.key)}.items():
            patch.setenv(name, value)
        for name, value in {"MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous", "MIDDLE_PLATFORM_WECOM_SENDER": "",
                            "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "", "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED": True,
                            "wecom_api": "http://127.0.0.1:8060/api/Client/ExecCommand"}.items():
            patch.setitem(self.scrm.CONFIG, name, value)
        patch.setattr(self.scrm.AUTH_CONTROLLER, "enabled", True)
        patch.setattr(self.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: True)
        patch.setattr(sys.modules["scrm_wecom_test_quote"], "HTTPConnection", self.vendor_connection)
        upstream = case.open_upstream

        def open_fixture(request, timeout=None):
            if request.full_url not in (ORIGIN + PATH, ORIGIN + INSPECT_PATH):
                return upstream(request, timeout)
            body = json.loads(request.data)
            inspecting = request.full_url == ORIGIN + INSPECT_PATH
            (self.inspections if inspecting else self.requests).append(body)
            status, data = post_callback(self.scrm, body, path=INSPECT_PATH if inspecting else PATH,
                                         headers=dict(request.header_items()))
            if status != 200:
                raise HTTPError(request.full_url, status, "fixture rejection", {}, io.BytesIO(data))
            return io.BytesIO(data)

        patch.setattr(case, "open_upstream", open_fixture)

    def update_client(self, **fields):
        state = json.loads(self.client_state.read_text(encoding="utf-8"))
        self.client_state.write_text(json.dumps({**state, **fields}), encoding="utf-8")

    def start(self, **changes):
        settings = replace(self.settings, **changes)
        self.service = TradeService(self.store, PostingBackend(), self.trade.messenger, self.recognizer,
                                    settings, clock=self.clock, group_route_reader=lambda: self.catalog)
        self.trade.application = create_app(settings, service=self.service)
        self.trade.application.config.update(TESTING=True)
        self.trade.client = self.trade.application.test_client()
        self.trade.login()

    def select(self, choices):
        whitelist = self.service.group_whitelist
        whitelist.save(submission(whitelist.snapshot(), choices), "synthetic-admin")

    def enable(self, enabled):
        self.service.group_rules.activate({"route": self.route, "rule": "purchase_lookup", "enabled": enabled}, "synthetic-admin")

    def set_rules(self, **fields):
        route, = self.service.group_rules.snapshot()["routes"]
        self.service.group_rules.save({"route": self.route, "settings": {**route["settings"], **fields}}, "synthetic-admin")

    def vendor_connection(self, host, port, *, timeout):
        assert (host, port, timeout) == ("127.0.0.1", 8060, 5)
        connection = Mock()

        def record(method, path, body, headers):
            assert (method, path, headers) == ("POST", "/api/Client/ExecCommand", {"Content-Type": "application/json"})
            command = json.loads(body)
            assert command["type"] in (11035, 11068, 11069)
            self.commands.append(command)
            self.on_response(command)
            result = ({"type": 11035, "client": CLIENT, "data": {"user_id": self.profile_account}}
                      if command["type"] == 11035 else self.mention_response if command["type"] == 11069 else self.quote_response)
            connection.getresponse.return_value = VendorResponse(json.dumps(result).encode())

        connection.request.side_effect = record
        return connection

    def write_inventory(self, *, available=True):
        with self.inventory.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("short_link", "merchant_id", "product_id", "model", "capacity", "quantity", "status"))
            writer.writerow((LINK, SELLER, "csv-test-product", "15 Pro", "256G", int(available),
                             "available" if available else "off_shelf"))

    def publish(self, payload):
        assert self.case.submit(payload) == (200, b"ok")
        assert self.case.deliver_once() is True
        return self.case.receipts[-1]["event_id"]

    def offer(self):
        text = "出售 15 Pro 256G " + LINK
        self.recognizer.plans[text] = [{"intent": "sell", "filters": {"model": "15 Pro"}, "source_links": [LINK]}]
        payload = callback("810001", int(self.clock()), sender=SELLER, text=text)
        payload["data"]["clientMsgId"] = "885544"
        return self.publish(payload)

    def buy(self, *, message="820001", offset=0, **markers):
        payload = callback(message, int(self.clock()) - offset, text=TEXT)
        payload["data"].update(reply_conversation_id=GROUP, clientMsgId="885533", **markers)
        self.recognizer.plans[TEXT] = [{"intent": "buy", "filters": {"model": "15 Pro", "capacity": "256G"}, "quantity": 1}]
        return self.publish(payload)

    def run(self, seconds=0):
        self.clock.advance(seconds)
        return self.trade.worker()

    def decision(self, event_id):
        return self.store.get(self.service.group_rules.decision_kind, event_id)

    def review(self, event_id):
        result = self.trade.client.get("/api/workbench/bridge/wecom-group-rules")
        assert result.status_code == 200
        route, = result.json["routes"]
        return next(record for record in route["records"] if record["event_id"] == event_id)

    def send_again(self, body, *, token=TOKEN, address="127.0.0.1"):
        return post_callback(self.scrm, body, path=PATH, headers={"Authorization": "Bearer " + token}, address=address)


@pytest.fixture
def quote(tmp_path, wecom_workbench):
    case, patch = wecom_workbench
    return QuoteHarness(case, patch, tmp_path)


@pytest.mark.parametrize("available,expected", [(True, "matched"), (False, "empty")])
def test_wait_csv_result_native_quote_and_durable_deduplication(quote, available, expected):
    quote.write_inventory(available=available)
    quote.offer()
    event_id = quote.buy()
    quote.run(299)
    assert quote.decision(event_id)["state"] == "waiting" and quote.commands == quote.requests == []
    quote.run(1)
    reply = quote.review(event_id)
    assert reply["state"] == expected and reply["test_quote_reply"]["status"] == "submitted"
    preview = reply["reply_preview"]
    assert preview["text"].startswith(PREVIEW_NOTICE) and preview["sendable"] is False
    assert quote.commands == [{"type": 11035, "data": {}, "client": CLIENT, "getData": True},
        {"type": 11068, "client": CLIENT, "data": {"conversation_id": GROUP, "message_id": "820001", "text": preview["text"]}}]
    request, = quote.requests
    with ThreadPoolExecutor(max_workers=3) as executor:
        replays = list(executor.map(quote.send_again, [request] * 3))
    for status, data in replays:
        receipt = json.loads(data)
        assert status == 200 and receipt["state"] == "submitted" and receipt["receiver_visible"] is False
        assert receipt["quoted_message_id"] == "820001" and receipt["source_event_id"] == event_id
    assert quote.send_again({**request, "text": request["text"] + "修改文案"})[0] == 409
    quote.run(15)
    row, = quote.case.rows("middle_platform_outbound")
    assert row["state"] == "submitted" and row["proof_level"] == "submission"
    assert len(quote.commands) == 2 and len(quote.requests) == 1
    assert not quote.service.group_whitelist.permit(quote.route, sending=True)
    assert not quote.service.group_rules.before_send(event_id)["allowed"]
    quote.case.forbidden.assert_not_called()


def test_fresh_looking_recovery_can_be_decided_but_neither_endpoint_sends_a_quote(quote):
    quote.write_inventory()
    ready = True
    upstream = quote.case.open_upstream

    def transport(request, timeout=None):
        payload = json.loads(request.data)
        if payload["type"] == "scrm.handoff.probe":
            if not ready:
                raise ConnectionRefusedError("fixture workbench outage")
            response = quote.trade.client.post("/api/events", json=payload, headers=dict(request.header_items()))
            return _LocalResponse(response)
        assert ready
        return upstream(request, timeout)

    bridge = quote.scrm.MiddlePlatformBridge(quote.scrm.db_connect, lambda: quote.scrm.CONFIG, clock=quote.clock,
                                             transport=transport, trade_inbox_active=lambda: True)
    quote.patch.setattr(quote.scrm, "middle_platform_bridge", lambda: bridge)
    assert bridge.deliver_once() is False
    quote.clock.advance(1)
    quote.offer()
    ready = False
    quote.clock.advance(11)
    assert bridge.deliver_once() is False
    quote.clock.advance(1)
    quote.recognizer.plans[TEXT] = [{"intent": "buy", "filters": {"model": "15 Pro", "capacity": "256G"}, "quantity": 1}]
    assert quote.case.submit(callback("820001", int(quote.clock()))) == (200, b"ok")
    ready = True
    quote.clock.advance(10)
    assert bridge.deliver_once() is True
    event_id = quote.case.receipts[-1]["event_id"]
    receipt = quote.store.event_record(event_id)
    assert receipt["payload"]["delivery_mode"] == "recovery"
    assert receipt["created_at"] - receipt["payload"]["occurred_at"] == 10

    quote.run(290)
    result = quote.review(event_id)
    assert result["state"] == "matched"
    assert result["test_quote_reply"]["status"] == "not_sent"
    assert result["test_quote_reply"]["reason"] == "wecom_recovery_no_send"
    assert quote.requests == quote.commands == []
    envelope = receipt["payload"]
    body = {field: envelope[field] for field in ("scope", "binding_id", "account_id", "conversation_id", "message_id", "sender_id")}
    body.update(source_event_id=event_id, text=result["reply_preview"]["text"], expires_at=int(quote.clock()) + 30)
    status, data = quote.send_again(body)
    assert status == 403 and json.loads(data)["error"] == "wecom_test_quote_source_unverified"
    assert not quote.commands and not quote.case.rows("middle_platform_outbound")


def human_reply(quote, *, formatted=False):
    text = "有符合条件的货：" + LINK
    payload = callback("820002", int(quote.clock()), text=f"引用：{TEXT}\n{text}" if formatted else text, sender=SELLER)
    payload["data"]["quote"] = {"display_text": text, "fields": [{"number": 2, "utf8": "885533"}]}
    return payload


@pytest.mark.parametrize("formatted", [False, True])
def test_valid_human_reply_during_wait_prevents_bot_reply(quote, formatted):
    quote.write_inventory()
    quote.offer()
    event_id = quote.buy()
    quote.run(299)
    quote.publish(human_reply(quote, formatted=formatted))
    quote.run(1)
    assert quote.decision(event_id)["reason"] == "verified_native_reply"
    assert not quote.requests and not quote.commands


def test_scrm_does_not_send_while_a_concurrent_quote_is_waiting_for_handoff(quote):
    quote.write_inventory()
    quote.offer()
    quote.buy()
    quote.run(299)
    assert quote.case.submit(human_reply(quote, formatted=True)) == (200, b"ok")
    quote.run(1)
    assert len(quote.requests) == 1 and not quote.commands and not quote.case.rows("middle_platform_outbound")
    assert quote.case.deliver_once() is True
    quote.run(15)
    assert len(quote.requests) == 1 and not quote.commands


def test_scrm_formatted_quote_of_one_excludes_the_product_before_its_batch_runs(quote):
    quote.write_inventory()
    quote.offer()
    quote.clock.advance(1)
    event_id = quote.buy()
    quote.run(299)
    claim = callback("820003", int(quote.clock()), sender="fixture-claimant", text=f"引用：出售 15 Pro 256G {LINK}\n1")
    claim["data"]["quote"] = {"display_text": "1", "fields": [{"number": 2, "utf8": "885544"}]}
    quote.publish(claim)
    quote.run(1)
    row = quote.review(event_id)
    assert row["state"] == "empty" and row["test_quote_reply"]["status"] == "submitted"
    assert quote.commands[-1]["data"]["message_id"] == "820001"


@pytest.mark.parametrize("change", ["late_human", "inventory_changed", "paused_at_attempt"])
def test_revalidates_evidence_between_lookup_and_the_send_attempt(quote, change):
    quote.write_inventory()
    quote.offer()
    event_id = quote.buy()
    dispatch = quote.service.test_purchase_quotes.run
    quote.service.test_purchase_quotes.run = lambda: None
    quote.run(300)
    assert quote.decision(event_id)["state"] == "matched"
    if change == "late_human":
        quote.publish(human_reply(quote, formatted=True))
    elif change == "inventory_changed":
        quote.write_inventory(available=False)
    else:
        response = quote.trade.post("/controls", {"scope_type": "global", "scope_id": "all", "paused": True,
                                                  "reason": "offline rollback test"})
        assert response.status_code == 200
    dispatch()
    assert not quote.requests and not quote.commands
    assert quote.service.test_purchase_quotes.snapshot(quote.decision(event_id))["status"] == "not_sent"


@pytest.mark.parametrize("scenario", ["unknown_csv", "silent", "silent_due", "late_run", "whitelist_revoked", "rule_reenabled",
                                      "restarted", "preview_only", "old_source", "delayed_source"])
def test_workbench_blocks_unknown_silence_prior_batches_and_revocation(quote, scenario):
    if scenario != "unknown_csv":
        quote.write_inventory()
    if scenario == "silent":
        quote.clock.now = datetime(2026, 11, 13, 12, 58, tzinfo=timezone.utc).timestamp()
    elif scenario == "silent_due":
        quote.set_rules(work_start="10:06")
        quote.clock.advance(30)
    if scenario == "preview_only":
        quote.start(wecom_test_quote_enabled=False)
    quote.offer()
    offset = 2 if scenario == "old_source" else 0
    if scenario == "delayed_source":
        quote.clock.advance(61)
        offset = 31
    event_id = quote.buy(offset=offset)
    quote.run(299 - offset)
    if scenario == "whitelist_revoked":
        quote.select({GROUP: "off", OTHER: "test"})
    elif scenario == "rule_reenabled":
        quote.enable(False)
        quote.enable(True)
    elif scenario == "restarted":
        quote.start()
    quote.run({"late_run": 62, "silent_due": 31}.get(scenario, 1))
    assert not quote.requests and not quote.commands
    if scenario == "preview_only":
        assert quote.review(event_id)["reply_preview"]["sendable"] is False


@pytest.mark.parametrize("scenario", ["session_changed", "profile_mismatch", "client_refreshed", "device_lease_expired",
                                      "auth_not_enabled", "marked_history", "test_group_changed", "missing_quote_proof"])
def test_scrm_independently_rejects_unverified_routes_sessions_and_sources(quote, scenario):
    quote.write_inventory(available=False)
    quote.offer()
    event_id = quote.buy(**({"history": True} if scenario == "marked_history" else {}))
    if scenario == "session_changed":
        quote.scrm.WECOM_QUOTE_SESSION.observe({"type": 11027})
        quote.clock.advance(1)
        quote.scrm.WECOM_QUOTE_SESSION.observe({"type": 11179})
        quote.clock.advance(-1)
    elif scenario == "profile_mismatch":
        quote.profile_account = "fixture-different-account"
    elif scenario == "client_refreshed":
        quote.update_client(updated_at=int(quote.clock()))
    elif scenario == "device_lease_expired":
        quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
    elif scenario == "auth_not_enabled":
        quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "enabled", False)
    elif scenario == "test_group_changed":
        quote.patch.setenv("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP", OTHER)
    elif scenario == "missing_quote_proof":
        quote.patch.setitem(quote.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED", False)
    quote.run(300)
    assert quote.review(event_id)["test_quote_reply"]["status"] in {"not_sent", "unknown"}
    assert [command["type"] for command in quote.commands] == ([11035] if scenario == "profile_mismatch" else [])


@pytest.mark.parametrize("vendor_problem", ["timeout", "non_ack", "wrong_command"])
def test_uncertain_vendor_submission_is_not_retried_or_reported_as_delivered(quote, vendor_problem):
    quote.write_inventory(available=False)
    event_id = quote.buy()
    if vendor_problem == "timeout":
        def timeout(command):
            if command["type"] == 11068:
                raise TimeoutError("offline fixture timeout")

        quote.on_response = timeout
    elif vendor_problem == "non_ack":
        quote.quote_response = {"success": True}
    else:
        quote.quote_response = {"type": 11029, "code": 200}
    quote.run(300)
    reply = quote.review(event_id)["test_quote_reply"]
    assert reply["status"] == "unknown"
    request, = quote.requests
    status, response = quote.send_again(request)
    assert status == 200 and json.loads(response)["state"] == "unknown"
    quote.run(20)
    assert [command["type"] for command in quote.commands] == [11035, 11068]


def test_wrong_group_or_machine_identity_cannot_submit_and_expired_window_fails(quote):
    quote.write_inventory(available=False)
    status, _ = quote.case.submit(callback("830001", int(quote.clock()), conversation=OTHER))
    assert status == 200 and quote.case.deliver_once() is False
    event_id = quote.buy()
    quote.service.test_purchase_quotes.run = lambda: None
    quote.run(300)
    row = quote.decision(event_id)
    body, reason = quote.service.test_purchase_quotes._prepare(row)
    assert reason is None
    for changed in ({"conversation_id": OTHER}, {"message_id": "invalid-original"}, {"sender_id": ACCOUNT},
                    {"account_id": "changed-account"}, {"binding_id": "changed-binding"}, {"expires_at": int(quote.clock())}):
        assert quote.send_again({**body, **changed})[0] == 403
    assert quote.send_again(body, token="wrong-machine-key")[0] == 401
    assert quote.send_again(body, address="192.0.2.1")[0] == 403
    quote.patch.setenv("MIDDLE_PLATFORM_EXECUTOR_KEY", TOKEN)
    assert quote.send_again(body)[0] == 401
    assert not quote.commands and not quote.case.rows("middle_platform_outbound")


def test_workbench_refuses_a_reused_service_key(quote):
    with pytest.raises(ValueError, match="own machine credential"):
        quote.start(wecom_test_quote_key_file=str(quote.trade.credentials["api"]))


def test_quote_switch_cannot_enable_with_production_or_ordinary_sender(tmp_path):
    values = {"wecom_group_mode": "test", "group_test_inventory_file": str(tmp_path / "inventory.csv"),
              "posting_group_id": GROUP, "posting_binding_id": BINDING, "posting_account_id": ACCOUNT,
              "reply_planning_enabled": False, "wecom_test_quote_enabled": True,
              "wecom_test_quote_url": ORIGIN, "wecom_test_quote_key_file": str(tmp_path / "unused.key")}
    assert Settings(**values).wecom_test_quote_enabled
    for invalid in ({"send_enabled": True}, {"reply_planning_enabled": True}, {"wecom_group_mode": "production"},
                    {"wecom_test_quote_url": "http://remote.invalid:18082"}, {"wecom_test_quote_url": ORIGIN + "/other"},
                    {"wecom_test_quote_key_file": "relative.key"}, {"group_test_inventory_file": ""}):
        with pytest.raises(ValueError):
            Settings(**{**values, **invalid})
