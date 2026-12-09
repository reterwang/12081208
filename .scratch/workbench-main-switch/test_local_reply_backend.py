"""Synthetic acceptance for fresh native purchases over the fixed local sample."""

from copy import deepcopy
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import time
from unittest.mock import Mock

import pytest

import local_reply_backend
from test_main_backend import deployment, rows, write_json

from middle_platform import server
from middle_platform.business import TradeService
from middle_platform.contracts import JsonEndpoint, Messenger
from middle_platform.group_product_csv import PREVIEW_NOTICE
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.store import TradeStore
from middle_platform.wecom_group_rules import SETTINGS, route_key
from middle_platform.wecom_test_purchase_quote import INSPECT_PATH, KEY_PREFIX, PATH
from middle_platform.workbench_bridge import PREFIX


FILTERS = {"brand": "苹果", "model": "iPhone 15 Pro", "memory": "8G", "capacity": "256G", "condition": "靓机"}
BUY_TEXT = "求购苹果 iPhone 15 Pro，8G 256G，靓机，要一台"
ENDPOINT_REQUEST = JsonEndpoint.request


class Clock:
    def __init__(self):
        self.now = int(datetime(2026, 12, 4, 4, tzinfo=timezone.utc).timestamp())

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Recognizer:
    def __init__(self):
        self.requests = []
        self.plans = {}

    def recognize(self, messages, context):
        self.requests.append(deepcopy((messages, context)))
        return deepcopy(self.plans[messages[0]["text"]])


class ReplyHarness:
    def __init__(self, deployment, patch):
        self.deployment, self.patch = deployment, patch
        self.route = deployment["route"]
        self.clock, self.recognizer = Clock(), Recognizer()
        self.requests = []
        self.members = [{"member_id": sender, "membership_id": "membership-" + sender,
            "current": True, "verified": True} for sender in (
                "sender-original", "second-merchant", "employee-sender", "unknown-sender", self.route["account_id"])]
        directory = Path(deployment["file"]).parent
        model_key = directory / "synthetic-model.key"
        model_key.write_text("synthetic-model-key-" * 3, encoding="ascii")
        quote_key = directory / "synthetic-quote.key"
        quote_key.write_text("synthetic-native-quote-key-" * 3, encoding="ascii")
        catalog = write_json(directory / "phone-catalog.json", {"records": [{
            "brand_id": "apple", "brand": "苹果", "series_id": "iphone", "series": "iPhone",
            "model_id": "iphone-15-pro", "model": "iPhone 15 Pro", "attributes": {}}]})
        original_file = Path(deployment["config"]["original_settings_file"])
        original = json.loads(original_file.read_text(encoding="utf-8"))
        original["environment"].update(TRADE_MODEL_URL="https://synthetic-model.example.invalid/v1",
            TRADE_MODEL_NAME="synthetic-recognition-model", TRADE_MODEL_KEY_FILE=str(model_key),
            TRADE_PHONE_CATALOG_FILE=catalog)
        write_json(original_file, original)
        params_file = Path(original["authorized_route_params_file"])
        params = json.loads(params_file.read_text(encoding="utf-8"))
        write_json(params_file, {**params, "Q13_WECOM_START_AT": self.clock() - 500})
        products = [{"id": "product-" + str(index), "stock_id": "stock-" + str(index),
            "seller_id": "seller-" + str(index), "brand": "苹果", "model": "iPhone 15 Pro",
            "memory": "8G", "capacity": "256G", "color": "黑色", "condition": "靓机",
            "price": 3000 + index, "quantity": 2, "status": "available", "version": 1}
            for index in range(1, 8)]
        products[4]["capacity"] = "128G"
        products[5]["status"] = "sold"
        products[6]["quantity"] = 0
        inventory_file = Path(write_json(directory / "inventory.json", {
            "schema_version": 1, "dataset_id": "synthetic-seven-products", "products": products}))
        roles_file = Path(write_json(directory / "roles.json", {"schema_version": 1,
            "data_source": "sample", "dataset_id": "synthetic-reviewed-roles", "route": self.route,
            "members": {"sender-original": "merchant", "second-merchant": "merchant",
                "employee-sender": "employee", self.route["account_id"]: "employee"}}))
        deployment["config"]["local_reply"] = {"enabled": True,
            "inventory_file": str(inventory_file), "inventory_sha256": hashlib.sha256(inventory_file.read_bytes()).hexdigest(),
            "roles_file": str(roles_file), "roles_sha256": hashlib.sha256(roles_file.read_bytes()).hexdigest(),
            "quote_url": "http://127.0.0.1:18082", "quote_key_file": str(quote_key),
            "poll_seconds": 1, "max_batches_per_tick": 20}
        write_json(Path(deployment["file"]), deployment["config"])
        for kind in ("wecom_group_purchase_decision", "wecom_group_purchase_decision_test"):
            deployment["store"].put(kind, "historical-" + kind, {"state": "waiting", "legacy": True})
        deployment["store"].queue("historical-message", "message", "historical", {"synthetic": True},
            group_id=self.route["group_id"])
        deployment["store"].queue("historical-backend", "backend", "historical", {"synthetic": True},
            group_id=self.route["group_id"])
        self.history = {name: rows(deployment["directory"] / name)
            for name in ("trade.sqlite3", "workbench-management.sqlite3")}

        def forbidden(*arguments, **keywords):
            pytest.fail("local sample regression attempted a real model, ordinary sender, or network request")

        def store_factory(*arguments, **keywords):
            return TradeStore(*arguments, **{**keywords, "clock": self.clock})

        def service_factory(*arguments, **keywords):
            return TradeService(*arguments, **{**keywords, "clock": self.clock})

        patch.setattr(time, "time", self.clock)
        patch.setattr(server, "TradeStore", store_factory)
        patch.setattr(server, "TradeService", service_factory)
        patch.setattr(JsonEndpoint, "request", forbidden)
        self.ordinary_send = Mock(side_effect=forbidden)
        patch.setattr(Messenger, "send", self.ordinary_send)
        self.start()
        self.service.group_rules.save({"route": self.route, "settings": {
            **SETTINGS, "purchase_wait_minutes": 1, "work_start": "00:00", "work_end": "24:00"}}, "synthetic-admin")
        self.service.group_rules.activate({"route": self.route, "rule": "purchase_lookup", "enabled": True},
            "synthetic-admin")
        self.clock.advance(1)

    def read_members(self, route):
        assert route == self.route
        return {"route": deepcopy(route), "members": deepcopy(self.members)}

    def start(self, **options):
        self.application = local_reply_backend.create_app(self.deployment["file"],
            members_reader=self.read_members, recognizer=self.recognizer, start_worker=False, **options)
        self.application.config.update(TESTING=True)
        self.client = self.application.test_client()
        self.service = self.application.extensions["trade_service"]
        self.store = self.service.store
        self.manager = self.application.extensions["workbench_bridge"]
        self.runner = self.application.extensions["local_sample_runner"]
        self.patch.setattr(self.service.test_purchase_quotes.endpoint, "request", self.submit)

    def submit(self, method, path, body):
        assert (method, path) == ("POST", PATH)
        self.requests.append(deepcopy(body))
        return {**{field: body[field] for field in (
            "scope", "binding_id", "account_id", "conversation_id", "source_event_id")},
            "action_key": KEY_PREFIX + body["source_event_id"].removeprefix("scrm:wecom:"),
            "quoted_message_id": body["message_id"], "receiver_visible": False,
            "state": "submitted", "proof_level": "submission"}

    def event(self, message, *, sender="sender-original", text=BUY_TEXT, occurred_at=None, **markers):
        return {**self.route, "type": "wechat.message", "direction": "in",
            "conversation_id": self.route["group_id"], "sender_id": sender, "message_id": message,
            "occurred_at": self.clock() if occurred_at is None else occurred_at,
            "event_id": wecom_event_id(self.route["binding_id"], self.route["account_id"], self.route["group_id"], message),
            "content": {"text": text, "media": [], "wecom_posting": {"quote_status": "none"}}, **markers}

    def ingest(self, event):
        token = Path(self.deployment["settings"].api_key_file).read_text(encoding="utf-8")
        response = self.client.post("/api/events", json=event, headers={"Authorization": "Bearer " + token})
        assert response.status_code == 202, response.json
        return response.json

    def buy(self, message="fresh-purchase", *, filters=None, **fields):
        text = fields.get("text", BUY_TEXT)
        self.recognizer.plans[text] = {"intents": [{"intent": "buy", "filters": deepcopy(
            FILTERS if filters is None else filters), "quantity": 1}], "purchase_intake": {"status": "recognized"}}
        event = self.event(message, **fields)
        return event, self.ingest(event)

    def run(self, seconds=0):
        self.clock.advance(seconds)
        return self.runner.run()

    def decision(self, event):
        return self.store.get(self.service.group_rules.decision_kind, event["event_id"])

    def receipt(self, event):
        return self.store.get(self.service.test_purchase_quotes.kind, event["event_id"])

    def pause(self, paused):
        self.manager.management.put("control", "global:all", {"scope_type": "global", "scope_id": "all",
            "paused": paused, "reason": "Synthetic explicit control"})

    def assert_history_unchanged(self):
        for name, original in self.history.items():
            current = rows(self.deployment["directory"] / name)
            for table, originals in original.items():
                assert all(row in current[table] for row in originals), (name, table)
        assert self.store.get("batch", "historical")["state"] == "waiting"
        assert self.store.get("wecom_group_rule_settings", route_key(self.route))["settings"]["purchase_wait_minutes"] == 9
        self.ordinary_send.assert_not_called()


@pytest.fixture
def reply(deployment, monkeypatch):
    case = ReplyHarness(deployment, monkeypatch)
    yield case
    case.ordinary_send.assert_not_called()


def save_configured_purchase(harness, branch, quote_enabled, mention_enabled, *, mention_text="提示 {原消息内容}"):
    credentials = harness.deployment["settings"]
    login = harness.client.post("/api/session", json={"username": credentials.operator_id,
        "password": Path(credentials.operator_key_file).read_text(encoding="utf-8")})
    assert login.status_code == 200
    path = PREFIX + "/wecom-reply-configuration"
    scenario = "purchase_first_" + branch
    configuration = harness.client.get(path).json["scenarios"][scenario]
    group, = configuration["routes"]
    draft = {"scenario": scenario, "route": harness.route,
             "expected_version": group["version"], "expected_global_version": configuration["global"]["version"],
             "modes": {field: "override" for field in group["values"]},
             "values": {"quote_enabled": quote_enabled, "mention_enabled": mention_enabled,
                        "quote_text": "结果 {短句}", "mention_text": mention_text},
             "variables": {"短句": {"mode": "override", "value": "{原样} @普通文本"}}}
    headers = {"X-CSRF-Token": login.json["csrf"]}
    preview = harness.client.post(path + "/preview", headers=headers, json=draft)
    assert preview.status_code == 200 and preview.json["valid"]
    response = harness.client.put(path, headers=headers, json=draft)
    assert response.status_code == 200, response.json
    return path, headers, {**draft, "expected_version": response.json["routes"][0]["version"]}


def install_synthetic_native_quote(harness, directory, *, seller=False, arrival=False, followup_scrm=None, guard_fault=None,
                                   after_followup_quote=None):
    source = Path(__file__).resolve().parents[2] / "integrations" / "scrm106"
    harness.patch.syspath_prepend(str(source))
    from scrm_middle_platform import ensure_middle_platform_schema
    from scrm_wecom_test_quote import WeComTestQuoteExecutor

    database = directory / "synthetic-scrm.sqlite3"

    def connect():
        connection = sqlite3.connect(database)
        connection.row_factory = sqlite3.Row
        return connection

    with closing(connect()) as connection, connection:
        connection.executescript((source / "customer_service_schema.sql").read_text(encoding="utf-8"))
        ensure_middle_platform_schema(connection)
    route = harness.route
    account, binding, group = (route[field] for field in ("account_id", "binding_id", "group_id"))
    start, client = harness.clock() - 5, 78301
    client_file = write_json(directory / "synthetic-scrm-client.json", {"binding_id": binding, "weling_user_id": account,
        "online": True, "client_id": client, "updated_at": start})
    key_file = directory / "synthetic-scrm-quote.key"
    if seller or arrival or followup_scrm:
        key_file = Path(harness.deployment["config"]["local_reply"]["quote_key_file"])
    else:
        key_file.write_text("synthetic-executor-quote-key-" * 3, encoding="ascii")
    settings = {"messaging_channel": "wecom", "binding_id": binding, "MIDDLE_PLATFORM_SCOPE": route["scope"],
        "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED": True, "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
        "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED": True, "MIDDLE_PLATFORM_WECOM_START_AT": start,
        "MIDDLE_PLATFORM_WECOM_GROUP": group, "wecom_api": "http://127.0.0.1:8060/api/Client/ExecCommand"}
    environment = {"SCRM_WELING_USER_ID": account, "SCRM_BINDING_ID": binding, "SCRM_CLIENT_STATE_FILE": client_file,
        "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED": "true", "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP": group,
        "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE": str(key_file)}
    if seller:
        environment["MIDDLE_PLATFORM_WECOM_TEST_NEW_SELLER_ENABLED"] = "true"
    if arrival:
        environment["MIDDLE_PLATFORM_WECOM_TEST_ARRIVAL_ENABLED"] = "true"
    calls = []

    def vendor(client_id, kind, data, *, verify):
        verify()
        assert client_id == client
        calls.append((kind, deepcopy(data)))
        return {"type": kind, "code": 200, "client": client, "data": {"user_id": account}}

    executor = WeComTestQuoteExecutor(connect, lambda: settings, lease_authorized=lambda: True, cutoff=lambda: start,
                                    command=vendor, clock=harness.clock, environ=environment)
    credential = "Bearer " + key_file.read_text(encoding="ascii")
    if followup_scrm:
        from scrm_wecom_test_quote import FOLLOWUP_ENABLED, FOLLOWUP_PURPOSE, FOLLOWUP_VERIFY_PATH

        test_settings = {**settings, "MIDDLE_PLATFORM_URL": "http://127.0.0.1:19484"}
        for name, value in {**environment, FOLLOWUP_ENABLED: "true"}.items():
            harness.patch.setenv(name, str(value))
        harness.patch.setattr(followup_scrm, "CONFIG", test_settings)
        harness.patch.setattr(followup_scrm, "db_connect", connect)
        harness.patch.setattr(followup_scrm, "now_ts", harness.clock)
        harness.patch.setattr(followup_scrm.AUTH_CONTROLLER, "enabled", True)
        harness.patch.setattr(followup_scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: True)
        harness.patch.setattr(followup_scrm.WECOM_QUOTE_SESSION, "live_since", start)
        harness.guard_calls = []

        class Loopback:
            def __init__(self, host, port, *, timeout):
                assert host == "127.0.0.1" and port in (19484, 8060)
                self.port = port

            def request(self, method, path, data, headers):
                assert method == "POST"
                payload = json.loads(data)
                if self.port == 8060:
                    assert path == "/api/Client/ExecCommand"
                    calls.append((payload["type"], deepcopy(payload["data"])))
                    if payload["type"] == 11068 and len(calls) > 2 and after_followup_quote:
                        after_followup_quote()
                    self.response = io.BytesIO(json.dumps({"type": payload["type"], "code": 200, "client": client,
                                                           "data": {"user_id": account}}).encode())
                    self.response.status = 200
                    return
                assert path == FOLLOWUP_VERIFY_PATH and payload["request"]["purpose"] == FOLLOWUP_PURPOSE
                assert getattr(harness.store._local, "connection", None) is None
                harness.guard_calls.append(deepcopy(payload))
                if guard_fault == "timeout":
                    raise TimeoutError("synthetic step verifier timeout")
                if guard_fault == "malformed":
                    self.response = io.BytesIO(b"invalid-json")
                    self.response.status = 200
                    return
                if guard_fault in {"scope", "conversation_id", "followup_action_id", "text", "expires_at"}:
                    field = guard_fault
                    payload["request"][field] = payload["request"][field] + 1 if field == "expires_at" else "tampered"
                if guard_fault == "step":
                    payload["step"] = "mention" if payload["step"] == "quote" else "quote"
                if guard_fault in {"source_key", "internal_key", "operator_key", "wrong_key"}:
                    field = {"source_key": "api_key_file", "internal_key": "internal_key_file", "operator_key": "operator_key_file"}
                    key = Path(getattr(harness.deployment["settings"], field[guard_fault])).read_text() if guard_fault in field else "incorrect-guard-key"
                    headers = {**headers, "Authorization": "Bearer " + key}
                databases = (harness.store, harness.manager.management)
                before = []
                for store in databases:
                    with closing(store.connect()) as database:
                        before.append(list(database.iterdump()))
                result = harness.application.test_client().post(path, json=payload, headers=headers)
                for store, original in zip(databases, before):
                    with closing(store.connect()) as database:
                        assert list(database.iterdump()) == original
                self.response = io.BytesIO(result.data)
                self.response.status = result.status_code

            def getresponse(self):
                return self.response

            def close(self):
                pass

        harness.patch.setitem(followup_scrm.wecom_test_quote_command.__globals__, "HTTPConnection", Loopback)
        executor = followup_scrm.wecom_test_quote_executor()

    def request(method, path, body, token=None):
        assert method == "POST"
        authorization = "Bearer " + token if token is not None else credential
        if path == INSPECT_PATH:
            return executor.inspect(body, authorization)
        assert path == PATH
        harness.requests.append(deepcopy(body))
        return executor.send(body, authorization)

    def seed(event):
        message, sender, at = (event[field] for field in ("message_id", "sender_id", "occurred_at"))
        raw = {"type": 11041, "client": client, "data": {"conversation_id": group, "sender": sender,
            "receiver": account, "server_id": message, "send_time": at, "content_type": 0, "content": event["content"]["text"]}}
        with closing(connect()) as connection, connection:
            connection.execute("INSERT INTO messages (message_id,server_id,conversation_id,account_id,client_id,"
                "conversation_type,sender_id,receiver_id,event_type,direction,send_time,received_at,raw_json,created_at) "
                "VALUES (?,?,?,?,?,'group',?,?,11041,'in',?,?,?,?)", (message, message, group, account, client,
                sender, account, at, at, json.dumps(raw), at))
            connection.execute("INSERT INTO middle_platform_source_outbox (event_id,scope,account_id,binding_id,"
                "conversation_id,message_id,direction,payload_json,status,receipt_status,available_at,created_at,updated_at,accepted_at) "
                "VALUES (?,?,?,?,?,?,'in',?,'accepted','accepted',?,?,?,?)", (event["event_id"], route["scope"],
                account, binding, group, message, json.dumps(event), at, at, at, at))

    endpoint = harness.service.test_purchase_quotes.endpoint
    if seller or arrival or followup_scrm:
        harness.patch.setattr(endpoint, "request", ENDPOINT_REQUEST.__get__(endpoint, JsonEndpoint))
        harness.patch.setattr(endpoint, "transport", request)
    else:
        harness.patch.setattr(endpoint, "request", request)
    return calls, seed


@pytest.mark.parametrize("quote,mention,guard", [(True, True, None), (True, False, None), (False, True, None),
    (False, False, None), (True, True, "key"), (True, True, "membership"), (True, True, "pause"),
    (True, True, "stale_coverage"), (True, True, "late_claim"), (True, True, "confirmed_first_sale"),
    (True, True, "off_shelf"), (True, True, "evidence_error")])
def test_fresh_runner_exposure_with_real_seller_recognizer_and_scrm(reply, tmp_path, quote, mention, guard):
    from middle_platform.phone_catalog import PhoneCatalog
    from middle_platform.recognition import CatalogTradeRecognizer
    from middle_platform.wecom_reply_configuration import NEW_SELLER_SCENARIO
    from tests.test_catalog_purchase_trade import ScriptedModel, tool_call

    assert reply.service.new_seller.reader is reply.service.group_product_posts.evidence.reader is None
    assert "new_seller" not in reply.service.group_rules.available_rules
    history = []
    final_guards = {"stale_coverage", "late_claim", "confirmed_first_sale", "off_shelf", "evidence_error"}
    preparing = False
    joined = reply.clock() - 60
    model = []
    link = "https://short.example/phone"
    text = "iPhone 15 Pro 256G " + link
    events = [reply.event(str(830000 + index), text=text, occurred_at=reply.clock() + index * 3 * 86400 + 2)
              for index in range(2)]
    for event in events:
        model.extend((tool_call("finish", {"intents": []}), tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}),
            tool_call("finish", {"intents": [{"intent": "sell", "brand_source": "catalog", "model_name": "iPhone 15 Pro",
                "catalog_model_id": "iphone-15-pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"},
                "condition_notes": [], "source_message_ids": [event["event_id"]], "source_links": [link]}]})))
    catalog = PhoneCatalog.from_file(reply.service.settings.phone_catalog_file)
    reply.recognizer = CatalogTradeRecognizer(ScriptedModel(*model), "synthetic-seller-model", catalog,
                                              max_calls=6, max_tokens=4096)

    def membership(key):
        nonlocal preparing
        worker = reply.service.new_seller
        for row in reply.store.list(worker.kind):
            if guard in final_guards and row["trigger"]["event_id"] == events[-1]["event_id"] and row["status"] == "planned":
                assert row["qualified"] is True
                assert reply.store.get(worker.outbound.kind, row["id"])["opportunity"] == "reserved"
                preparing = True
                reply.clock.advance(1)
                if guard == "evidence_error":
                    raise ValueError("synthetic membership reader error")
        return {"key": deepcopy(key), "source": "synthetic-complete-membership", "joined_at": joined,
                "complete_from": joined, "complete_through": reply.clock(), "event_ids": list(history),
                "first_event_id": history[0]}

    def evidence(key):
        is_trigger = key["event_id"] == events[-1]["event_id"]
        if guard == "late_claim" and is_trigger and preparing:
            claim = reply.event("830003", sender="second-merchant", text="1")
            claim["content"]["wecom_posting"] = {"quote_status": "linked", "reply_text": "1", "quoted_message_id": "830000"}
            assert reply.service.ingest(claim)["accepted"] is True
        orders = ([{"order_id": "synthetic-first-order", "product_id": key["event_id"], "status": "shipped",
                    "occurred_at": events[0]["occurred_at"]}]
                  if guard == "confirmed_first_sale" and preparing and not is_trigger else [])
        availability = "off_shelf" if guard == "off_shelf" and preparing and is_trigger else "sellable"
        return {"key": key, "product_id": key["event_id"], "source": "synthetic-complete-evidence", "availability": availability,
                "original_status": "active", "observed_at": reply.clock() - (1 if guard == "stale_coverage" and preparing else 0),
                "claims_complete": True, "orders_complete": True, "orders": orders}

    reply.start(new_seller_exposure_enabled=True, new_seller_reader=membership, group_product_reader=evidence)
    settings = reply.deployment["settings"]
    login = reply.client.post("/api/session", json={"username": settings.operator_id,
        "password": Path(settings.operator_key_file).read_text(encoding="utf-8")})
    assert login.status_code == 200
    headers = {"X-CSRF-Token": login.json["csrf"]}
    config_path, rule_path = PREFIX + "/wecom-reply-configuration", PREFIX + "/wecom-group-rules"
    activation = {"route": reply.route, "rule": "new_seller", "enabled": True}
    assert reply.client.put(rule_path + "/activation", headers=headers, json=activation).status_code == 200
    reply.service.group_rules.save({"route": reply.route, "settings": {**SETTINGS, "work_end": "12:02"}}, "synthetic-admin")
    effective = reply.client.get(config_path).json["scenarios"][NEW_SELLER_SCENARIO]
    group, = effective["routes"]
    assert (group["effective"]["quote_enabled"], group["effective"]["mention_enabled"]) == (True, False)
    draft = {"scenario": NEW_SELLER_SCENARIO, "route": reply.route, "expected_version": group["version"],
             "expected_global_version": effective["global"]["version"], "modes": dict.fromkeys(group["values"], "override"),
             "values": {"quote_enabled": quote, "mention_enabled": mention, "quote_text": "推荐 {短句}",
                        "mention_text": "请看 {原消息内容}"}, "variables": {"短句": {"mode": "override", "value": "{原样} @普通文字"}}}
    response = reply.client.put(config_path, headers=headers, json=draft)
    assert response.status_code == 200, response.json
    assert reply.client.put(config_path, headers=headers, json=draft).status_code == 409
    version = response.json["routes"][0]["version"]
    calls, seed = install_synthetic_native_quote(reply, tmp_path, seller=True)
    for event in events:
        reply.clock.now = event["occurred_at"]
        history.append(event["event_id"])
        seed(event)
        intake = reply.ingest(event)
        if event is events[-1]:
            if guard == "key":
                Path(reply.service.test_purchase_quotes.endpoint.key_file).write_text("rotated-synthetic-key-" * 3, encoding="ascii")
            elif guard == "pause":
                reply.pause(True)
            elif guard == "membership":
                for member in reply.members:
                    if member["member_id"] == event["sender_id"]:
                        member["membership_id"] = "changed-join"
        reply.run(60)
        if event is events[-1] and guard in ("pause", "membership"):
            assert not calls and not reply.requests
            return
        batch = reply.store.get("batch", intake["batch_id"])
        assert reply.service.group_product_posts.get(event["event_id"]), json.dumps(batch.get("recognition"), ensure_ascii=False)
    first, trigger = events
    login = reply.client.post("/api/session", json={"username": settings.operator_id,
        "password": Path(settings.operator_key_file).read_text(encoding="utf-8")})
    assert login.status_code == 200
    response = reply.client.get(rule_path)
    assert response.status_code == 200, response.json
    records = response.json["routes"][0]["new_seller_records"]
    row = next(item for item in records if item["trigger"]["event_id"] == trigger["event_id"])
    if guard:
        assert not calls and not reply.requests
        assert row["reason"] == {"key": "local_new_seller_channel_not_authorized", "stale_coverage": "first_sale_unverified",
            "late_claim": "first_sale_unverified", "confirmed_first_sale": "first_sale_confirmed",
            "off_shelf": "trigger_not_recommendable", "evidence_error": "preflight_evidence_unavailable"}[guard], row
        assert row["qualified"] is False and row["opportunity"] == "available"
        if guard in final_guards:
            assert preparing
            assert reply.client.get(PREFIX + "/state").json["new_seller_records"] == [{"route": reply.route, "records": records}]
        if guard == "confirmed_first_sale":
            assert row["first_sale"]["evidence"]["order_id"] == "synthetic-first-order"
        expected_gap = {"stale_coverage": "sale_coverage_stale", "late_claim": "accepted_claim_pending",
                        "off_shelf": "off_shelf", "evidence_error": "evidence_reader_unavailable"}.get(guard)
        if expected_gap:
            assert expected_gap in row["gaps"]
        return
    assert row["qualified"] is True and row["day"] == 4 and row["first_post"]["event_id"] == first["event_id"], row
    assert row["reply_plan"]["config_versions"]["group"] == version
    assert row["reply_plan"]["variables"].get("原消息内容", {}).get("value") is None
    assert row["opportunity"] == ("consumed" if quote or mention else "available")
    assert [kind for kind, _ in calls] == ([11035] if quote or mention else []) + [
        command for enabled, command in ((quote, 11068), (mention, 11069)) if enabled]
    if quote:
        assert calls[1][1]["message_id"] == trigger["message_id"] and calls[1][1]["text"] == "推荐 {原样} @普通文字"
    if mention:
        assert calls[-1][1]["at_list"] == [trigger["sender_id"]] and calls[-1][1]["content"] == "请看 " + text
    if calls:
        request, = reply.requests
        window_end = datetime(2026, 12, 7, 4, 2, tzinfo=timezone.utc).timestamp()
        assert request["purpose"] == NEW_SELLER_SCENARIO and request["expires_at"] == window_end < reply.clock() + 60
        assert row["receipt"]["expires_at"] == request["expires_at"]
    assert row["receiver_visible"] is row["recipient_read"] is False
    assert reply.client.get(PREFIX + "/state").json["new_seller_records"] == [{"route": reply.route, "records": records}]
    preview = reply.client.post(config_path + "/preview", headers={"X-CSRF-Token": login.json["csrf"]},
        json={**draft, "expected_version": version, "preview_event_id": trigger["event_id"]})
    assert preview.status_code == 200, preview.json
    assert preview.json["preview_target"] == {"message_id": trigger["message_id"], "sender_id": trigger["sender_id"]}
    assert preview.json["quote_text"] == row["reply_plan"]["quote_text"]
    assert preview.json["mention_text"] == row["reply_plan"]["mention_text"]


def verify_configured_purchase(harness, event, branch, quote_enabled, mention_enabled, calls):
    row = harness.decision(event)
    assert row["state"] == branch
    result = harness.receipt(event)
    assert result["status"] == ("submitted" if quote_enabled or mention_enabled else "not_sent")
    assert [kind for kind, _ in calls] == ([11035] if quote_enabled or mention_enabled else []) + [
        code for code, enabled in ((11068, quote_enabled), (11069, mention_enabled)) if enabled]
    for kind, data in calls[1:]:
        if kind == 11068:
            assert data["message_id"] == event["message_id"] and data["text"].endswith("结果 {原样} @普通文本")
        else:
            assert data["at_list"] == [event["sender_id"]] and data["content"].endswith("提示 " + event["content"]["text"])
    for name, enabled in (("quote", quote_enabled), ("mention", mention_enabled)):
        assert result["steps"][name]["state"] == ("submitted" if enabled else "not_sent")
    detail = harness.client.get(PREFIX + "/matters/demand/" + row["demand_id"]).json["wecom_reply_preview"]
    state = harness.client.get(PREFIX + "/state").json
    surfaced, = [demand["wecom_reply_preview"] for demand in state["demands"] if demand["id"] == row["demand_id"]]
    assert surfaced == detail and detail["receipt"]["reply_plan"] == result["reply_plan"]
    assert detail["receipt"]["receiver_visible"] is False
    return row, detail


@pytest.mark.parametrize("branch", ["matched", "empty"])
@pytest.mark.parametrize("quote_enabled,mention_enabled", [(True, True), (True, False), (False, True), (False, False)])
def test_fresh_sample_runner_consumes_shared_segments(reply, tmp_path, branch, quote_enabled, mention_enabled):
    save_configured_purchase(reply, branch, quote_enabled, mention_enabled)
    calls, seed = install_synthetic_native_quote(reply, tmp_path)
    event, _ = reply.buy("820101", filters=FILTERS if branch == "matched" else {**FILTERS, "model": "iPhone 16 Pro"})
    seed(event)
    reply.run(60)
    verify_configured_purchase(reply, event, branch, quote_enabled, mention_enabled, calls)


@pytest.mark.parametrize("lookup_state", ["matched", "empty"])
def test_configuration_changes_the_next_actual_quote_without_replaying_prior_work(reply, lookup_state):
    credentials = reply.deployment["settings"]
    login = reply.client.post("/api/session", json={"username": credentials.operator_id,
        "password": Path(credentials.operator_key_file).read_text(encoding="utf-8")})
    assert login.status_code == 200
    csrf = {"X-CSRF-Token": login.json["csrf"]}
    global_path = PREFIX + "/settings/wecom-reply-templates"
    group_path = PREFIX + "/wecom-group-rules"
    defaults = reply.client.get(global_path).json
    saved = reply.client.put(global_path, headers=csrf, json={"expected_version": defaults["_version"],
        "matched": "全局文案：{group_result}{other_result}。", "empty": "全局文案：{group_result}{other_result}。",
        "new_seller": "全局卖家文案，请核对原帖。"})
    assert saved.status_code == 200, saved.json
    entry = reply.client.get(group_path).json["routes"][0]
    assert entry["reply_text"][lookup_state]["source"] == "group_override"
    group_settings = {**entry["settings"], lookup_state + "_text": "分群文案，请核对结果。"}
    modes = {branch: "override" for branch in ("matched", "empty", "new_seller")}
    payload = {"route": reply.route, "settings": group_settings, "reply_modes": modes,
               "expected_version": entry["settings_version"], "expected_global_version": saved.json["_version"]}
    result = reply.client.put(group_path + "/settings", json=payload, headers=csrf)
    assert result.status_code == 200, result.json
    assert reply.client.put(group_path + "/settings", json=payload, headers=csrf).status_code == 409
    assert not reply.requests
    filters = FILTERS if lookup_state == "matched" else {**FILTERS, "model": "iPhone 16 Pro"}
    purchase, _ = reply.buy("new-overridden-purchase", filters=filters)
    reply.run(60)
    preview = reply.decision(purchase)["reply_preview"]
    assert preview["source"] == "sample-miniapp-json" and preview["route"] == reply.route
    assert preview["reply_text"]["source"] == "group_override" and preview["reply_text"]["branch"] == lookup_state
    assert "分群文案" in preview["text"] and "全局文案" not in preview["text"]
    assert reply.requests[0]["text"] == preview["text"]
    assert reply.receipt(purchase)["status"] == "submitted"
    modes[lookup_state] = "inherit"
    payload["expected_version"] = result.json["settings_version"]
    assert reply.client.put(group_path + "/settings", json=payload, headers=csrf).status_code == 200
    assert len(reply.requests) == 1
    reply.start()
    reply.run(1)
    assert len(reply.requests) == 1
    purchase, _ = reply.buy("new-inherited-purchase", filters=filters)
    reply.run(60)
    preview = reply.decision(purchase)["reply_preview"]
    assert preview["reply_text"]["source"] == "global_default" and preview["reply_text"]["global_version"] == saved.json["_version"]
    assert "全局文案" in preview["text"] and "分群文案" not in preview["text"] and "{group_result}" not in preview["text"]
    assert reply.requests[1]["text"] == preview["text"] and reply.requests[1]["message_id"] == purchase["message_id"]


def test_copy_change_after_decision_preserves_action_key_without_submitting(reply, monkeypatch):
    credentials = reply.deployment["settings"]
    login = reply.client.post("/api/session", json={"username": credentials.operator_id,
        "password": Path(credentials.operator_key_file).read_text(encoding="utf-8")})
    csrf = {"X-CSRF-Token": login.json["csrf"]}
    group_path = PREFIX + "/wecom-group-rules"
    event, _ = reply.buy("purchase-decided-before-copy-change")
    quotes = reply.service.test_purchase_quotes
    dispatch = quotes.run
    monkeypatch.setattr(quotes, "run", lambda: None)
    reply.run(60)
    assert reply.decision(event)["state"] == "matched" and reply.receipt(event) is None
    entry = reply.client.get(group_path).json["routes"][0]
    result = reply.client.put(group_path + "/settings", headers=csrf, json={"route": reply.route,
        "settings": {**entry["settings"], "matched_text": "已更新正文。"},
        "reply_modes": dict.fromkeys(entry["reply_text"], "override"), "expected_version": entry["settings_version"],
        "expected_global_version": entry["global_reply_version"]})
    assert result.status_code == 200, result.json
    monkeypatch.setattr(quotes, "run", dispatch)
    reply.run()
    receipt = reply.receipt(event)
    assert receipt["status"] == "not_sent" and receipt["reason"] == "test_quote_preview_changed"
    assert receipt["action_key"] == KEY_PREFIX + event["event_id"].removeprefix("scrm:wecom:")
    reply.run(1)
    assert reply.receipt(event) == receipt and not reply.requests


@pytest.mark.parametrize("independent", [True, False])
@pytest.mark.parametrize("multiple_models", [True, False])
def test_workbench_native_local_reply_combination(reply, monkeypatch, independent, multiple_models):
    import sqlite3
    from contextlib import closing
    from tests.test_wecom_workbench_ingress import _LocalResponse, callback

    route = reply.route
    second = {**route, "group_id": "R:second-native"}
    unselected = {**route, "group_id": "R:unselected-native"}
    root = Path(reply.deployment["file"]).parent
    config = reply.deployment["config"]
    config["native_group_onboarding"] = True
    write_json(Path(reply.deployment["file"]), config)
    original = json.loads(Path(config["original_settings_file"]).read_text(encoding="utf-8"))
    platform_key = root / "independent-platform.key"
    platform_key.write_text("synthetic-independent-platform" * 2, encoding="ascii")
    if independent:
        original["environment"].update(TRADE_PLATFORM_URL="http://127.0.0.1:19723", TRADE_PLATFORM_KEY_FILE=str(platform_key))
    write_json(Path(config["original_settings_file"]), original)
    directory = [{"route": item, "name": item["group_id"], "binding_revision": "client-proof"} for item in (route, second, unselected)]
    roster_available = True

    def members(group):
        if not roster_available:
            return None
        return {"route": group, "binding_revision": "client-proof", "members": [
            {**member, "nickname": "Synthetic", "joined_at": int(reply.clock()) - 500} for member in reply.members]}

    queries = []
    approvals = []

    def platform(endpoint, method, path, body=None):
        assert endpoint.url == "http://127.0.0.1:19723" and method == "POST"
        assert body["group_id"] == second["group_id"]
        if path == "/v1/trade/resolve-member":
            approvals.append(body["wechat_id"])
            return {"approved": body["wechat_id"] == "second-merchant", "merchant_id": "independent-merchant", "member_role": "merchant"}
        assert path == "/v1/trade/query-goods"
        assert body["viewer_id"] == "independent-merchant"
        queries.append(body)
        identifier = "independent-" + body["filters"]["model"].replace(" ", "-")
        return {"products": [{"id": identifier, "stock_id": identifier, **body["filters"],
            "price": 2600, "quantity": 2, "seller_id": "independent-seller", "status": "available",
            "group_id": second["group_id"]}], "permission_checked": True, "quantity_reliable": True,
            "complete": True, "data_source": "platform"}

    monkeypatch.setattr(JsonEndpoint, "request", platform)
    app = local_reply_backend.create_app(reply.deployment["file"], members_reader=members, recognizer=reply.recognizer,
                                         group_directory=lambda: directory, start_worker=False)
    service = app.extensions["trade_service"]
    client = app.test_client()
    groups = service.group_whitelist.snapshot()
    def save_groups(groups, second_category="test"):
        return service.group_whitelist.save({"expected_version": groups["version"], "route_revision": groups["route_revision"],
            "selections": [{"route": route, "category": "test"}, {"route": second, "category": second_category},
                           {"route": unselected, "category": "off"}]}, "synthetic-admin")

    save_groups(groups)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "integrations" / "scrm106"))
    from scrm_middle_platform import MiddlePlatformBridge, ensure_middle_platform_schema

    runtime = Path(write_json(root / "source-runtime.json", {"binding_id": route["binding_id"],
        "weling_user_id": route["account_id"], "client_id": "73", "online": True}))
    setting = {"messaging_channel": "wecom", "binding_id": route["binding_id"], "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED": True,
        "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous", "MIDDLE_PLATFORM_WECOM_NATIVE_ONBOARDING": True,
        "MIDDLE_PLATFORM_WECOM_GROUP": route["group_id"], "MIDDLE_PLATFORM_WECOM_START_AT": int(reply.clock()) - 500,
        "MIDDLE_PLATFORM_SCOPE": route["scope"], "MIDDLE_PLATFORM_URL": "http://127.0.0.1:19724"}

    def connect():
        return sqlite3.connect(root / "source.sqlite3")

    with closing(connect()) as connection, connection:
        ensure_middle_platform_schema(connection)

    def transport(request, timeout):
        assert request.full_url == setting["MIDDLE_PLATFORM_URL"] + "/api/events"
        return _LocalResponse(client.post("/api/events", data=request.data, headers=dict(request.header_items())))

    source = MiddlePlatformBridge(connect, lambda: setting, transport=transport, clock=reply.clock, environ={
        "SCRM_BINDING_ID": route["binding_id"], "SCRM_WELING_USER_ID": route["account_id"], "SCRM_CLIENT_STATE_FILE": str(runtime),
        "MIDDLE_PLATFORM_API_KEY": Path(reply.deployment["settings"].api_key_file).read_text()})
    reply.clock.advance(2)
    filters = ({**{field: value for field, value in FILTERS.items() if field not in ("brand", "model")},
        "model_options": [{"brand": "苹果", "model": model} for model in ("iPhone 15 Pro", "iPhone 16 Pro")]}
        if multiple_models else FILTERS)
    reply.recognizer.plans[BUY_TEXT] = {"intents": [{"intent": "buy", "filters": filters, "quantity": 1}]}
    def intake(message_id, target=second, sender="second-merchant", timestamp=None, deliver=True):
        incoming = callback(message_id, int(reply.clock()) if timestamp is None else timestamp,
                            conversation=target["group_id"], sender=sender, text=BUY_TEXT)
        incoming["data"]["receiver"] = route["account_id"]
        owned, payload = source.wecom_source_event(incoming)
        assert owned
        if payload and deliver:
            with closing(connect()) as connection, connection:
                source.persist_source_payload(connection, payload)
            assert source.deliver_once()
        return payload

    assert intake("901")
    reply.clock.advance(31)
    client.post("/api/session", json={"username": service.settings.operator_id, "password": "operator" * 40})

    def group_status():
        before = (len(approvals), len(queries), len(reply.recognizer.requests))
        response = client.get("/api/workbench/bridge/wecom-group-whitelist")
        assert response.status_code == 200
        assert before == (len(approvals), len(queries), len(reply.recognizer.requests))
        return {row["route"]["group_id"]: row for row in response.json["routes"]}

    status = group_status()
    assert status[second["group_id"]]["active"] is True
    assert status[second["group_id"]]["business_identity"] == ("requires_member_approval" if independent else "pending")
    assert status[route["group_id"]]["business_identity"] == "sample"
    assert status[route["group_id"]]["status"] == "handoff_unverified"
    assert status[unselected["group_id"]]["active"] is False
    for field in ("account_id", "binding_id", "scope"):
        for group in (route, second):
            assert service.backend.business_identity_capability({**group, field: "other"}) == "pending"

    result = service.run({})
    if independent:
        assert result["outcome"] == "done"
        demand, = service.store.list("demand")
        check = service.store.get("match_check", demand["id"])
        assert check["status"] == "checked" and check["data_source"] == "platform"
        assert len(check["products"]) == (2 if multiple_models else 1)
        assert all(item["id"].startswith("independent-") and item["group_id"] == second["group_id"]
                   for item in check["products"])
        if multiple_models:
            assert len(check["model_queries"]) == 2
            assert all(item["status"] == "checked" for item in check["model_queries"])
        assert queries
        assert len(queries) == (2 if multiple_models else 1)
        assert {query["filters"]["model"] for query in queries} == (
            {"15 Pro", "16 Pro"} if multiple_models else {"15 Pro"})
        assert all(query["group_id"] == second["group_id"] and "model_options" not in query["filters"]
                   for query in queries)
    else:
        assert not service.store.list("demand")
        assert not approvals and not queries
    assert not service.store.list(service.test_purchase_quotes.kind)
    assert service.store.get("batch", "historical")["state"] == "waiting"
    readback = client.get("/api/workbench/bridge/state").json
    assert [demand["group_id"] for demand in readback["demands"]] == ([second["group_id"]] if independent else [])
    assert len(reply.recognizer.requests) == int(independent)

    domain = service.posting.roster.global_snapshot()["domains"][0]
    service.posting.roster.save_global({"domain_id": domain["domain_id"], "roster_revision": domain["roster_revision"],
        "expected_version": domain["version"], "employee_ids": ["employee-sender"]}, "synthetic-admin")
    assert intake("902", sender="employee-sender") is None
    assert intake("903", target=unselected) is None
    assert intake("904", sender="unknown-sender")
    reply.clock.advance(31)
    service.run({})
    assert len(reply.recognizer.requests) == int(independent)
    assert any(batch.get("reason") == "wecom_business_identity_pending" for batch in service.store.list("batch"))
    previous = intake("905", deliver=False)
    assert previous
    save_groups(service.group_whitelist.snapshot(), "off")
    save_groups(service.group_whitelist.snapshot())
    assert group_status()[second["group_id"]]["status"] == "handoff_unverified"
    with closing(connect()) as connection, connection:
        source.persist_source_payload(connection, previous)
    assert source.deliver_once()
    assert group_status()[second["group_id"]]["status"] == "handoff_unverified"
    assert len(reply.recognizer.requests) == int(independent)
    assert not service.group_whitelist.permit(second, sending=True)
    reply.clock.advance(2)
    assert intake("906")
    assert group_status()[second["group_id"]]["active"] is True
    roster_available = False
    assert group_status()[second["group_id"]]["status"] == "handoff_unverified"
    directory.clear()
    assert not any(row["active"] for row in group_status().values())
    reply.ordinary_send.assert_not_called()


def test_preflight_is_read_only_and_sample_metadata_is_explicit(reply, monkeypatch):
    before = {name: rows(reply.deployment["directory"] / name)
        for name in ("trade.sqlite3", "workbench-management.sqlite3")}
    monkeypatch.setattr(server, "create_app", lambda *_: pytest.fail("check constructed an application"))
    local_reply_backend.main(["--config", reply.deployment["file"], "--check"])
    assert before == {name: rows(reply.deployment["directory"] / name) for name in before}
    assert reply.application.extensions["local_sample_reply"] == {"enabled": True,
        "inventory_source": "sample-miniapp-json", "product_count": 7,
        "dataset_id": "synthetic-seven-products", "started_at": reply.runner.started_at}
    assert not reply.application.extensions["local_processing_hold"]["active"]
    assert reply.application.extensions["local_processing_hold"]["historical_processing_held"]
    assert "local_sample_worker" not in reply.application.extensions
    reply.assert_history_unchanged()


def test_health_reports_sample_source_and_count_without_private_configuration(reply):
    response = reply.client.get("/healthz")
    assert response.status_code == 200 and response.is_json
    assert response.json["component"] == "trade-middle-platform"
    sample = response.json["local_sample_reply"]
    assert sample == {"enabled": True, "inventory_source": "sample-miniapp-json", "product_count": 7,
        "dataset_id": "synthetic-seven-products", "started_at": reply.runner.started_at}
    public = response.get_data(as_text=True)
    assert "key" not in json.dumps(sample) and "sha256" not in json.dumps(sample)
    for filename in (reply.service.settings.api_key_file, reply.service.settings.internal_key_file,
            reply.service.settings.operator_key_file, reply.service.settings.model_key_file,
            reply.deployment["config"]["local_reply"]["quote_key_file"]):
        assert filename not in public and Path(filename).read_text(encoding="utf-8") not in public


def test_runtime_quote_key_rotation_to_operator_credential_disables_native_submission(reply):
    event, _ = reply.buy()
    reply.run(30)
    quotes = reply.service.test_purchase_quotes
    assert quotes.configured
    quote_file = Path(reply.deployment["config"]["local_reply"]["quote_key_file"])
    quote_file.write_text(Path(reply.service.settings.operator_key_file).read_text(encoding="utf-8"), encoding="utf-8")
    assert not quotes.configured
    reply.run(30)
    decision = reply.decision(event)
    assert decision["state"] == "matched" and "test_quote_gate" not in decision
    assert reply.receipt(event) is None and not reply.requests
    assert len(reply.recognizer.requests) == 1
    reply.run(5)
    assert not quotes.configured and not reply.requests
    reply.assert_history_unchanged()


@pytest.mark.parametrize("lookup_state", ["matched", "empty"])
def test_fresh_purchase_demand_sample_decision_and_exact_native_quote_once(reply, lookup_state):
    filters = FILTERS if lookup_state == "matched" else {**FILTERS, "model": "iPhone 16 Pro"}
    event, accepted = reply.buy(filters=filters)
    assert reply.run(30)["summary"].startswith("已处理 1 个")
    batch = reply.store.get("batch", accepted["batch_id"])
    assert batch["state"] == "processed" and len(reply.recognizer.requests) == 1
    decision = reply.decision(event)
    assert decision["state"] == "waiting" and not reply.requests
    demand = reply.store.get("demand", decision["demand_id"])
    assert demand["group_rule_source"] == event["event_id"]
    assert demand["filters"] == {**filters, "model": "15 Pro" if lookup_state == "matched" else "16 Pro"}
    assert demand["merchant_id"] == batch["merchant_id"] and demand["quantity"] == 1
    reply.run(30)
    decision = reply.decision(event)
    assert decision["state"] == lookup_state
    assert decision["reason"] == ("exact_sample_inventory_conditions" if lookup_state == "matched"
        else "complete_sample_inventory_check")
    preview = decision["reply_preview"]
    assert preview["source"] == "sample-miniapp-json" and preview["data_source"] == "sample"
    assert preview["text"].startswith(PREVIEW_NOTICE + "\n模拟小程序查询")
    assert preview["sendable"] is False and preview["operation"] == "native_quote"
    assert preview["quote"] == {"event_id": event["event_id"], "message_id": event["message_id"],
        "sender_id": event["sender_id"], "text": event["content"]["text"]}
    assert "http" not in preview["text"] and len(preview["text"]) < 2000
    if lookup_state == "matched":
        assert len(decision["matches"]) == len(preview["product_ids"]) == 3
        assert all(match["event_id"].startswith("sample-inventory:") for match in decision["matches"])
        for detail in ("型号 iPhone 15 Pro", "内存 8G", "容量 256G", "成色 靓机", "价格 3001 元", "库存 2 台"):
            assert detail in preview["text"]
    else:
        assert decision["matches"] == preview["product_ids"] == []
        assert "暂无符合条件" in preview["text"]
    assert reply.requests == [{"scope": reply.route["scope"], "binding_id": reply.route["binding_id"],
        "account_id": reply.route["account_id"], "conversation_id": reply.route["group_id"],
        "source_event_id": event["event_id"], "message_id": event["message_id"],
        "sender_id": event["sender_id"], "text": preview["text"], "expires_at": event["occurred_at"] + 120,
        "mention_author": False}]
    assert reply.receipt(event)["status"] == "submitted"
    assert reply.receipt(event)["reason"] == "native_quote_submitted_not_delivered"
    assert not reply.service.group_whitelist.permit(reply.route, sending=True)
    assert not reply.service.group_rules.before_send(event["event_id"])["allowed"]
    assert reply.ingest(event)["duplicate"] is True
    reply.run(5)
    reply.start()
    reply.run(5)
    assert len(reply.requests) == len(reply.recognizer.requests) == 1
    assert not reply.store.list("group_product_post")
    reply.assert_history_unchanged()


@pytest.mark.parametrize("sender", ["employee-sender", "unknown-sender", "account-original"])
def test_employee_unknown_and_self_are_processed_without_model_or_reply(reply, sender):
    event, accepted = reply.buy(sender=sender)
    reply.run(60)
    batch = reply.store.get("batch", accepted["batch_id"])
    assert batch["state"] == "processed"
    assert batch["recognition"] == {"intents": [], "purchase_intake": {
        "status": "no_draft", "reason": "local_test_employee_or_unapproved_member"}}
    assert reply.recognizer.requests == reply.requests == []
    assert reply.decision(event) is None and reply.receipt(event) is None
    assert not reply.store.list("demand")
    reply.assert_history_unchanged()


def test_local_sample_reconciles_previous_session_without_resending(reply):
    submit = reply.submit

    def unknown(method, path, body):
        return {**submit(method, path, body), "state": "unknown", "proof_level": "none",
                "reason": "wecom_test_quote_submission_unknown"}

    reply.patch.setattr(reply.service.test_purchase_quotes.endpoint, "request", unknown)
    event, _ = reply.buy()
    reply.run(60)
    assert reply.receipt(event)["status"] == "unknown"
    original, = reply.requests
    observed = reply.clock()
    reply.start()
    inspections = []

    def inspect(method, path, body):
        assert (method, path) == ("POST", INSPECT_PATH)
        inspections.append(body)
        return {**body, "state": "local_echo_confirmed", "proof_level": "local_echo_confirmed",
                "reason": "wecom_test_quote_local_echo_not_delivery", "receiver_visible": False, "recipient_read": False,
                "submission": {"state": "unknown", "proof_level": "none", "reason": "wecom_test_quote_submission_unknown"},
                "local_echo": {"status": "confirmed", "message_id": "840002", "observed_at": observed,
                               "text_sha256": hashlib.sha256(original["text"].encode("utf-8")).hexdigest()}}

    reply.patch.setattr(reply.service.test_purchase_quotes.endpoint, "request", inspect)
    reply.run(120)
    result = reply.receipt(event)
    assert result["status"] == "local_echo_confirmed"
    assert result["submission"]["state"] == "unknown"
    assert len(inspections) == len(reply.requests) == len(reply.recognizer.requests) == 1
    reply.ordinary_send.assert_not_called()
    reply.assert_history_unchanged()


@pytest.mark.parametrize("matched", [True, False])
def test_sample_runner_consumes_mention_setting_for_the_same_original_buyer(reply, matched):
    rules = reply.service.group_rules
    rules.save({"route": reply.route, "settings": {**rules._settings(route_key(reply.route)),
        "purchase_reply_mention": True}}, "synthetic-admin")

    def submit(method, path, body):
        assert body["mention_author"] is True
        receipt = reply.submit(method, path, body)
        return {**receipt, "operation": "native_quote_then_mention", "mention_member_ids": [body["sender_id"]],
                "submission": {"state": "submitted", "proof_level": "submission", "reason": ""},
                "steps": {name: {"command": command, "state": "submitted", "proof_level": "submission", "reason": ""}
                          for name, command in (("quote", 11068), ("mention", 11069))}}

    reply.patch.setattr(reply.service.test_purchase_quotes.endpoint, "request", submit)
    event, _ = reply.buy(filters=FILTERS if matched else {**FILTERS, "model": "iPhone 16 Pro"})
    reply.run(60)
    decision = reply.decision(event)
    assert decision["state"] == ("matched" if matched else "empty")
    assert decision["reply_preview"]["operation"] == "native_quote_then_mention"
    assert decision["reply_preview"]["mention_member_ids"] == [event["sender_id"]]
    result = reply.receipt(event)
    assert result["status"] == "submitted" and result["steps"]["mention"]["state"] == "submitted"
    reply.run(5)
    reply.start()
    reply.run(5)
    assert len(reply.requests) == 1
    reply.assert_history_unchanged()


@pytest.mark.parametrize("marker", ["recovery", "fractional_timestamp"])
def test_recovery_and_non_native_timestamp_never_enter_model_or_quote(reply, marker):
    fields = {"delivery_mode": "recovery"} if marker == "recovery" else {"occurred_at": reply.clock() + 0.5}
    event, accepted = reply.buy(**fields)
    reply.run(60)
    assert reply.store.get("batch", accepted["batch_id"])["state"] == "waiting"
    assert reply.decision(event) is None and reply.receipt(event) is None
    assert reply.recognizer.requests == reply.requests == []
    reply.assert_history_unchanged()


def test_paused_processing_stays_waiting_then_resumes_only_fresh_work(reply):
    event, accepted = reply.buy()
    reply.pause(True)
    reply.run(30)
    assert reply.store.get("batch", accepted["batch_id"])["state"] == "waiting"
    assert reply.recognizer.requests == reply.requests == []
    reply.pause(False)
    reply.run()
    assert reply.decision(event)["state"] == "waiting"
    reply.run(30)
    assert len(reply.requests) == len(reply.recognizer.requests) == 1
    assert reply.store.get("batch", "historical")["state"] == "waiting"


@pytest.mark.parametrize("pause_scope", ["global", "demand"])
def test_pause_after_recognition_prevents_quote_and_does_not_backfill(reply, pause_scope):
    event, _ = reply.buy()
    reply.run(30)
    if pause_scope == "global":
        reply.pause(True)
    else:
        decision = reply.decision(event)
        demand = reply.store.get("demand", decision["demand_id"])
        reply.store.put("demand", demand["id"], {**demand, "human_paused": True})
    reply.run(30)
    if pause_scope == "global":
        assert reply.receipt(event)["status"] == "not_sent"
        assert reply.receipt(event)["reason"] == "automation_paused"
        reply.pause(False)
    else:
        assert reply.decision(event)["state"] == "unknown"
        assert reply.decision(event)["reason"] == "purchase_source_no_longer_effective"
    reply.run(1)
    assert reply.requests == [] and len(reply.recognizer.requests) == 1


@pytest.mark.parametrize("restart_point", ["before_processing", "waiting_decision", "before_submission"])
def test_restart_never_replays_prior_session_purchases(reply, restart_point):
    event, accepted = reply.buy()
    if restart_point != "before_processing":
        reply.run(30)
    else:
        reply.clock.advance(30)
    if restart_point == "before_submission":
        reply.clock.advance(30)
        reply.service.group_rules.run()
        assert reply.decision(event)["test_quote_gate"]["reason"] is None
    original_batch = reply.store.get("batch", accepted["batch_id"])
    original_decision = reply.decision(event)
    original_receipt = reply.receipt(event)
    reply.start()
    reply.run(30)
    assert reply.store.get("batch", accepted["batch_id"]) == original_batch
    assert reply.decision(event) == original_decision and reply.receipt(event) == original_receipt
    if restart_point == "before_processing":
        assert reply.store.get("batch", accepted["batch_id"])["state"] == "waiting"
        assert reply.recognizer.requests == []
    else:
        assert len(reply.recognizer.requests) == 1
    assert not reply.requests
    reply.assert_history_unchanged()


def test_after_restart_only_new_purchase_can_enter_model_and_native_quote(reply):
    old_event, accepted = reply.buy(message="previous-start-purchase")
    reply.clock.advance(30)
    reply.start()
    reply.clock.advance(1)
    new_event, _ = reply.buy(message="current-start-purchase")
    reply.run(60)
    assert reply.store.get("batch", accepted["batch_id"])["state"] == "waiting"
    assert reply.decision(old_event) is None and reply.receipt(old_event) is None
    assert reply.decision(new_event)["state"] == "matched"
    assert reply.receipt(new_event)["status"] == "submitted"
    assert len(reply.recognizer.requests) == len(reply.requests) == 1
    assert reply.requests[0]["source_event_id"] == new_event["event_id"]
    reply.assert_history_unchanged()


@pytest.mark.parametrize("result", ["connection_error", "different_source", "channel_rejected"])
def test_uncertain_or_rejected_native_submission_is_never_retried(reply, result):
    event, _ = reply.buy()
    reply.run(30)

    def endpoint(method, path, body):
        receipt = reply.submit(method, path, body)
        if result == "connection_error":
            raise ConnectionError("synthetic lost response")
        if result == "different_source":
            return {**receipt, "source_event_id": "different-event"}
        return {**receipt, "state": "blocked", "proof_level": "none"}

    reply.patch.setattr(reply.service.test_purchase_quotes.endpoint, "request", endpoint)
    reply.run(30)
    receipt = reply.receipt(event)
    assert receipt["status"] == ("not_sent" if result == "channel_rejected" else "unknown")
    assert receipt["reason"] == ("native_quote_rejected_by_channel" if result == "channel_rejected"
        else "test_quote_submission_unknown")
    reply.run(5)
    reply.start()
    reply.run(5)
    assert reply.receipt(event) == receipt and len(reply.requests) == 1
    assert len(reply.recognizer.requests) == 1
    reply.assert_history_unchanged()


@pytest.mark.parametrize("failure", ["late_intake", "expired_decision"])
def test_freshness_and_expiry_fail_closed_without_retry(reply, failure):
    if failure == "late_intake":
        reply.clock.advance(100)
        event, _ = reply.buy(occurred_at=reply.clock() - 31)
        reply.run(30)
    else:
        event, _ = reply.buy()
        reply.run(121)
    assert reply.decision(event)["state"] == "matched"
    assert reply.receipt(event)["status"] == "not_sent"
    assert reply.receipt(event)["reason"] == ("test_quote_source_not_fresh" if failure == "late_intake"
        else "test_quote_window_elapsed")
    reply.run(30)
    assert reply.requests == [] and len(reply.recognizer.requests) == 1


@pytest.mark.parametrize("change", ["inventory", "membership"])
def test_changed_inventory_or_membership_cannot_produce_a_verified_reply(reply, change):
    event, _ = reply.buy()
    reply.run(30)
    if change == "inventory":
        Path(reply.deployment["config"]["local_reply"]["inventory_file"]).write_text("{}", encoding="utf-8")
    else:
        reply.members[0]["membership_id"] = "different-membership"
    reply.run(30)
    assert reply.decision(event)["state"] == "unknown"
    assert reply.decision(event)["reason"] == ("sample_inventory_read_failed" if change == "inventory"
        else "purchase_source_no_longer_effective")
    assert reply.receipt(event) is None and not reply.requests


def test_exact_verified_native_human_reply_suppresses_sample_reply_without_claiming_stock(reply):
    event, _ = reply.buy()
    reply.run(30)
    human = reply.event("human-native-quote", sender="second-merchant", text="我看看")
    human["content"]["wecom_posting"] = {"quote_status": "linked", "quoted_message_id": event["message_id"],
        "quoted_event_id": event["event_id"], "quoted_sender_id": event["sender_id"], "reply_text": "我看看"}
    reply.recognizer.plans["我看看"] = {"intents": [{"intent": "chat"}]}
    reply.ingest(human)
    reply.run(30)
    decision = reply.decision(event)
    assert decision["state"] == "skipped" and decision["reason"] == "native_quote_seen_stock_unverified"
    assert decision["reply"]["source"] == "local_sample_native_reply_seen"
    assert decision["reply"]["availability_verified"] is False
    assert reply.receipt(event) is None and not reply.requests


@pytest.mark.parametrize("failure", ["inventory_digest", "roles_digest", "quote_origin", "quote_key_path",
    "quote_key_content", "model_http"])
def test_preflight_rejects_unreviewed_or_shared_credentials_without_database_changes(reply, failure):
    config = reply.deployment["config"]
    settings = config["local_reply"]
    if failure in ("inventory_digest", "roles_digest"):
        settings[failure.replace("_digest", "_sha256")] = "0" * 64
    elif failure == "quote_origin":
        settings["quote_url"] = "http://127.0.0.1:18083"
    elif failure == "quote_key_path":
        settings["quote_key_file"] = reply.deployment["settings"].api_key_file
    elif failure == "quote_key_content":
        Path(settings["quote_key_file"]).write_text(
            Path(reply.deployment["settings"].api_key_file).read_text(encoding="utf-8"), encoding="utf-8")
    else:
        original_file = Path(config["original_settings_file"])
        original = json.loads(original_file.read_text(encoding="utf-8"))
        original["environment"]["TRADE_MODEL_URL"] = "http://synthetic-model.example.invalid/v1"
        write_json(original_file, original)
    write_json(Path(reply.deployment["file"]), config)
    before = rows(reply.deployment["directory"] / "trade.sqlite3")
    with pytest.raises(ValueError):
        local_reply_backend.create_app(reply.deployment["file"], members_reader=reply.read_members,
            recognizer=reply.recognizer, start_worker=False)
    assert rows(reply.deployment["directory"] / "trade.sqlite3") == before
    assert not reply.requests
