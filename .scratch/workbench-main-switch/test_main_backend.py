"""Synthetic regression checks for the held, current-main local backend."""

import importlib.util
import json
import socket
import sqlite3
import threading
import time
import urllib.request
from pathlib import Path

import pytest

import local_main_inbox
from middle_platform import server
from middle_platform.config import Settings
from middle_platform.inbound import SCRM_HANDOFF_PROBE, SCRM_ONBOARDING_PROBE
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.store import TradeStore
from middle_platform.wecom_group_rules import SETTINGS, route_key
from middle_platform.workbench_runtime import DEFAULT_POLICIES


SPEC = importlib.util.spec_from_file_location("main_backend", Path(__file__).with_name("main_backend.py"))
backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backend)


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return str(path)


def rows(path):
    with sqlite3.connect(path) as connection:
        return {table: connection.execute("SELECT * FROM " + table).fetchall() for table in backend.TABLES}


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("synthetic launch must not start a thread or contact an external service")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)

    def guarded_start(thread, *args, **kwargs):
        if thread.name not in ("group-invite-sync", "group-invite-schedule"):
            forbidden()
        return None

    monkeypatch.setattr(threading.Thread, "start", guarded_start)
    scope = "q13-synthetic-main-switch"
    directory = tmp_path / "state"
    directory.mkdir()
    secrets = {}
    for name in ("api", "internal", "operator"):
        filename = tmp_path / (name + ".key")
        filename.write_text(name * 40, encoding="utf-8")
        secrets[name] = str(filename)
    settings = Settings(scope=scope, data_dir=str(directory), background_enabled=True,
        reply_planning_enabled=False, api_key_file=secrets["api"], internal_key_file=secrets["internal"],
        operator_key_file=secrets["operator"])
    route = {"scope": scope, "account_id": "account-original", "binding_id": "binding-original", "group_id": "R:original"}
    store = TradeStore(directory / "trade.sqlite3", scope)
    store.put("batch", "historical", {"state": "waiting", "type": "wechat.message", "group_id": route["group_id"],
        "conversation_id": route["group_id"], "sender_id": "sender-original", "subject": "historical", "quiet_at": 1,
        "events": []})
    store.queue("process:historical", "batch_work", "historical", {"batch_id": "historical"}, group_id=route["group_id"])
    store.queue("batch:historical", "orchestrator", "historical", {"id": "batch:historical", "type": "trade.work"})
    store.finish_event("historical-receipt", {"synthetic": True}, {"accepted": True})
    store.audit("historical-evidence", "synthetic", route["group_id"])
    store.put("wecom_group_rule_settings", route_key(route), {"settings": {**SETTINGS, "purchase_wait_minutes": 9}})
    management = TradeStore(directory / "workbench-management.sqlite3", scope + ":workbench")
    policy = {"automation_enabled": True, **{field: getattr(settings, field) for field in DEFAULT_POLICIES
              if field != "automation_enabled"}}
    management.put("policy", "current", {"version": 7, "values": policy, "history": []})
    params = write_json(tmp_path / "params.json", {"Q13_WECOM_" + field.upper(): value for field, value in route.items()
                        if field != "scope"} | {"Q13_WECOM_START_AT": int(time.time()) - 500})
    environment = {"TRADE_SCOPE": scope, "TRADE_DATA_DIR": str(directory), "TRADE_BACKGROUND_ENABLED": "true",
        "TRADE_SEND_ENABLED": "false", "TRADE_REPLY_PLANNING_ENABLED": "false", "TRADE_API_KEY_FILE": secrets["api"],
        "TRADE_INTERNAL_KEY_FILE": secrets["internal"], "TRADE_OPERATOR_KEY_FILE": secrets["operator"]}
    original = write_json(tmp_path / "original.json", {"authorized_route_params_file": params, "environment": environment})
    catalog = write_json(tmp_path / "routes.json", [{"route": route, "name": "Synthetic authorized group"}])
    config = {"original_settings_file": original, "source_directory": str(Path(server.__file__).resolve().parent.parent),
        "source_commit": "0abb8671d355bef731d2a7fbc6d7c6c9beddefb5", "group_routes_file": catalog,
        "members_options": {"route": route}, "hold_reason": "Synthetic identity reconfiguration hold"}
    config_file = write_json(tmp_path / "deployment.json", config)
    return {"file": config_file, "config": config, "route": route, "store": store, "management": management,
            "settings": settings, "directory": directory, "environment": environment}


def app_for(deployment):
    def reader(route):
        assert route == deployment["route"]
        return {"route": route, "members": [{"member_id": "sender-original", "membership_id": "membership-new",
            "nickname": "Synthetic member", "current": True, "verified": True}]}

    application = backend.create_app(deployment["file"], members_reader=reader)
    application.config["TESTING"] = True
    return application


def test_check_reads_only_metadata_and_preserves_both_databases(deployment, monkeypatch):
    before = {name: rows(deployment["directory"] / name) for name in ("trade.sqlite3", "workbench-management.sqlite3")}
    monkeypatch.setattr(backend.server, "create_app", lambda *_: pytest.fail("check constructed an application"))
    backend.main(["--config", deployment["file"], "--check"])
    for name, content in before.items():
        assert rows(deployment["directory"] / name) == content


def test_doris_signup_reader_is_wired_without_connecting(deployment, monkeypatch):
    import pymysql

    deployment["config"]["doris"] = {
        "enabled": True, "host": "127.0.0.1", "port": 9030,
        "user": "offline", "password": "offline", "database": "offline",
    }
    deployment["config"]["supply_bridge"] = {"aes_key": "a" * 32}
    write_json(Path(deployment["file"]), deployment["config"])
    monkeypatch.setattr(pymysql, "connect", lambda *args, **kwargs: pytest.fail("unexpected Doris connection"))
    application = app_for(deployment)
    manager = application.extensions["workbench_bridge"]
    assert callable(manager.tag_signup_reader)
    assert manager.tag_signup_reader.client.config["host"] == "127.0.0.1"


def test_local_patrol_override_is_exact_and_validates_without_app_or_database_changes(deployment, monkeypatch):
    patrol = {"enabled": True, "reminders_enabled": True, "route": deployment["route"]}
    deployment["config"]["local_patrol"] = patrol
    write_json(Path(deployment["file"]), deployment["config"])
    before = {name: rows(deployment["directory"] / name) for name in ("trade.sqlite3", "workbench-management.sqlite3")}
    monkeypatch.setattr(backend.server, "create_app", lambda *_: pytest.fail("validation constructed an application"))
    config = backend.validate_config(deployment["file"])
    assert config["local_patrol"] == patrol
    assert not config["settings"].posting_compliance_enabled
    assert not config["settings"].posting_reminders_enabled
    assert not config["settings"].send_enabled and config["settings"].wecom_group_mode == "test"
    assert before == {name: rows(deployment["directory"] / name) for name in before}


@pytest.mark.parametrize("override", [
    None, {}, {"enabled": False, "reminders_enabled": False},
    {"enabled": 1, "reminders_enabled": True}, {"enabled": True, "reminders_enabled": 1},
    {"enabled": True, "reminders_enabled": True, "extra": "unreviewed"},
    {"enabled": True, "reminders_enabled": True, "route": {"group_id": "R:other"}},
])
def test_local_patrol_override_rejects_partial_or_unauthorized_configuration(deployment, override):
    deployment["config"]["local_patrol"] = ({"route": deployment["route"], **override}
                                              if isinstance(override, dict) else override)
    write_json(Path(deployment["file"]), deployment["config"])
    before = rows(deployment["directory"] / "trade.sqlite3")
    with pytest.raises(ValueError, match="local patrol"):
        backend.validate_config(deployment["file"])
    assert rows(deployment["directory"] / "trade.sqlite3") == before


@pytest.fixture
def inbox_deployment(deployment, tmp_path):
    route = deployment["route"]
    original = json.loads(Path(deployment["config"]["original_settings_file"]).read_text(encoding="utf-8"))
    original["environment"]["TRADE_POSTING_REMINDERS_ENABLED"] = "false"
    original["backend_port"] = 19484
    source = write_json(tmp_path / "inbox-original.json", original)
    params = json.loads(Path(original["authorized_route_params_file"]).read_text(encoding="utf-8"))
    root = tmp_path / "inbox"
    base = root / "multi-account" / "instances" / "synthetic-instance"
    (base / "state").mkdir(parents=True)
    database = base / "customer_service.db"
    database.touch()
    registry = root / "multi-account" / "registry.db"
    endpoint = local_main_inbox.USER_CONFIG["provider_url"]
    with sqlite3.connect(registry) as connection:
        connection.execute("CREATE TABLE scrm_instances (instance_id,tenant_id,base_dir,db_path,listen_host,listen_port)")
        connection.execute("CREATE TABLE bindings (binding_id,state,instance_id,weling_id,client_id)")
        connection.execute("CREATE TABLE weling_instances (weling_id,endpoint)")
        connection.execute("INSERT INTO scrm_instances VALUES (?,?,?,?,?,?)",
            ("synthetic-instance", "synthetic-tenant", str(base), str(database), "127.0.0.1", 18082))
        connection.execute("INSERT INTO bindings VALUES (?,?,?,?,?)",
            (route["binding_id"], "active", "synthetic-instance", "synthetic-provider", 42))
        connection.execute("INSERT INTO weling_instances VALUES (?,?)", ("synthetic-provider", endpoint))
    write_json(base / "instance-manifest.json", {"instance_id": "synthetic-instance", "tenant_id": "synthetic-tenant",
        "base_dir": str(base), "db_path": str(database), "callback_url": "http://127.0.0.1:18079/wecom",
        "wecom_api": endpoint, "listen_host": "127.0.0.1", "listen_port": 18082,
        "binding_id": route["binding_id"], "account_id": route["account_id"]})
    write_json(base / "shared-v0.json", {"messaging_channel": "wecom", "endpoint": endpoint,
        "weling_user_id": route["account_id"]})
    write_json(base / "state" / "runtime-client.json", {"binding_id": route["binding_id"],
        "weling_user_id": route["account_id"], "client_id": 42})
    write_json(base / "customer_service_config.json", {"messaging_channel": "wecom", "auth_enabled": False,
        "MIDDLE_PLATFORM_EXECUTOR_ENABLED": False, "MIDDLE_PLATFORM_SCOPE": route["scope"],
        "MIDDLE_PLATFORM_WECOM_GROUP": route["group_id"], "MIDDLE_PLATFORM_WECOM_START_AT": params["Q13_WECOM_START_AT"]})
    key = tmp_path / "inbox-quote.key"
    key.write_text("synthetic-inbox-quote-key-" * 3, encoding="ascii")
    reply = {"original_settings_file": source, "backend_port": 19484, "ui_port": 19483,
        "local_reply": {"enabled": True, "quote_key_file": str(key), "quote_url": "http://127.0.0.1:18082"},
        "local_patrol": {"enabled": True, "reminders_enabled": True, "route": route}}
    reply_file = write_json(tmp_path / "inbox-reply.json", reply)
    options = {"data_root": str(root), "release_dir": str(tmp_path / "synthetic-release"),
        "deployment_file": source, "reply_deployment_file": reply_file}
    return {"options": options, "reply": reply, "reply_file": reply_file}


@pytest.mark.parametrize("reminders_enabled", [False, True])
def test_inbox_derives_scoped_correction_switch_and_clears_it_for_legacy(inbox_deployment, reminders_enabled):
    reply = inbox_deployment["reply"]
    reply["local_patrol"]["reminders_enabled"] = reminders_enabled
    write_json(Path(inbox_deployment["reply_file"]), reply)
    inbox = local_main_inbox.LocalMainInbox(inbox_deployment["options"])
    environment = inbox.child_environment(False)
    assert environment["MIDDLE_PLATFORM_WECOM_TEST_CORRECTION_ENABLED"] == str(reminders_enabled).lower()
    assert environment["MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED"] == "true"
    assert environment["MIDDLE_PLATFORM_EXECUTOR_ENABLED"] == "false"
    legacy = inbox.child_environment(True)
    assert "MIDDLE_PLATFORM_WECOM_TEST_CORRECTION_ENABLED" not in legacy
    assert legacy["MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED"] == "false"
    assert "SCRM_TRADE_INBOX_LOCAL_TEST_QUOTE" not in legacy


@pytest.mark.parametrize("override", [
    {}, {"enabled": False}, {"enabled": 1}, {"reminders_enabled": 1},
    {"route": {"group_id": "R:other"}}, {"unexpected": True},
])
def test_inbox_rejects_unverified_or_extended_correction_configuration(inbox_deployment, override):
    reply = inbox_deployment["reply"]
    reply["local_patrol"] = {**reply["local_patrol"], **override} if override else {}
    write_json(Path(inbox_deployment["reply_file"]), reply)
    with pytest.raises(ValueError, match="本机商品整改配置与原测试群不符"):
        local_main_inbox.LocalMainInbox(inbox_deployment["options"])


def test_held_main_preserves_original_rows_rules_and_policy(deployment):
    trade_before = rows(deployment["directory"] / "trade.sqlite3")
    management_before = rows(deployment["directory"] / "workbench-management.sqlite3")
    application = app_for(deployment)
    service = application.extensions["trade_service"]
    assert service.run({"events": []}) == {"outcome": "nothing", "summary": deployment["config"]["hold_reason"]}
    for table, original_rows in trade_before.items():
        assert all(row in rows(deployment["directory"] / "trade.sqlite3")[table] for row in original_rows)
    assert rows(deployment["directory"] / "workbench-management.sqlite3") == management_before
    assert service.store.get("batch", "historical")["state"] == "waiting"
    assert service.group_rules.snapshot()["routes"][0]["settings"]["purchase_wait_minutes"] == 9
    assert service.group_rules.snapshot()["routes"][0]["activation"] == {}
    assert service.settings.background_enabled and application.extensions["settings"].background_enabled
    assert not {"outbox_stop", "notification_stop", "test_outbox_thread"} & application.extensions.keys()
    assert application.extensions["local_processing_hold"]["active"]
    for kind in backend.BLOCKED_ACTIONS:
        assert not service.store.action_guard({"kind": kind})
    assert service.backend.__class__.__name__ == "MissingTradeBackend"
    assert service.recognizer.controlled.endpoint.__class__.__name__ == "JsonEndpoint"


def test_whitelist_single_test_route_and_roster_unconfirmed(deployment):
    application = app_for(deployment)
    service = application.extensions["trade_service"]
    snapshot = service.group_whitelist.snapshot()
    assert snapshot["available"] and snapshot["mode"] == "test"
    assert len(snapshot["routes"]) == 1
    assert snapshot["routes"][0] == {"route": deployment["route"], "name": "Synthetic authorized group",
                                      "category": "test", "active": True,
                                      "intake": True, "outbound": False,
                                      "sale_announcement": False, "demand_reply": False}
    epoch = service.group_whitelist.epoch(deployment["route"])
    assert not service.group_whitelist.permit(deployment["route"], sending=True)
    roster = service.posting.roster.snapshot(deployment["route"]["group_id"])
    assert roster["available"] and not roster["members"][0]["confirmed"]
    assert not service.store.list("posting_roster")
    assert app_for(deployment).extensions["trade_service"].group_whitelist.epoch(deployment["route"]) == epoch
    write_json(Path(deployment["config"]["group_routes_file"]), [{"route": {**deployment["route"], "group_id": "R:other"}, "name": "Other"}])
    assert not service.group_whitelist.snapshot()["available"]
    assert not service.group_whitelist.permit({**deployment["route"], "group_id": "R:other"})


def test_administrator_disabled_group_stays_disabled_after_restart(deployment):
    service = app_for(deployment).extensions["trade_service"]
    whitelist = service.group_whitelist
    assert whitelist.epoch(deployment["route"]) is not None
    snapshot = whitelist.snapshot()
    disabled = whitelist.save({"expected_version": snapshot["version"],
        "route_revision": snapshot["route_revision"],
        "selections": [{"route": deployment["route"], "category": "off"}]}, "synthetic-admin")
    assert disabled["routes"][0]["category"] == "off"
    assert not disabled["routes"][0]["active"]
    assert whitelist.epoch(deployment["route"]) is None
    restarted = app_for(deployment).extensions["trade_service"].group_whitelist
    assert restarted.snapshot() == disabled
    assert restarted.epoch(deployment["route"]) is None
    assert not restarted.permit(deployment["route"])


def test_main_internal_run_and_authenticated_rule_edit_remain_available(deployment):
    application = app_for(deployment)
    client = application.test_client()
    headers = {"Authorization": "Bearer " + Path(deployment["settings"].internal_key_file).read_text()}
    before = rows(deployment["directory"] / "trade.sqlite3")
    assert client.post("/internal/run", json={}).status_code == 401
    assert client.post("/internal/run", json={}, headers=headers).json == {
        "outcome": "nothing", "summary": deployment["config"]["hold_reason"]}
    assert rows(deployment["directory"] / "trade.sqlite3") == before
    login = client.post("/api/session", json={"username": deployment["settings"].operator_id,
        "password": Path(deployment["settings"].operator_key_file).read_text()})
    assert login.status_code == 200
    headers = {"X-CSRF-Token": login.json["csrf"]}
    path = "/api/workbench/bridge/wecom-group-rules/settings"
    payload = {"route": deployment["route"], "settings": {**SETTINGS, "purchase_wait_minutes": 17}}
    assert client.put(path, json=payload).status_code == 403
    assert client.put(path, json=payload, headers=headers).json["settings"]["purchase_wait_minutes"] == 17
    roster = client.get("/api/workbench/bridge/wecom-patrol-members?group_id=R:original")
    proof = roster.json
    response = client.put("/api/workbench/bridge/wecom-patrol-members", headers=headers,
        json={"route": deployment["route"], "roster_revision": proof["roster_revision"],
              "expected_version": proof["version"], "employee_ids": []})
    assert response.status_code == 200 and response.json["members"][0]["confirmed"]
    assert application.extensions["trade_service"].store.get("batch", "historical")["state"] == "waiting"


def test_ingress_retains_main_auth_probe_and_exact_route(deployment):
    application = app_for(deployment)
    service = application.extensions["trade_service"]
    client = application.test_client()
    headers = {"Authorization": "Bearer " + Path(deployment["settings"].api_key_file).read_text()}
    probe = {"type": SCRM_HANDOFF_PROBE, "scope": deployment["route"]["scope"]}
    assert client.post("/api/events", json=probe).status_code == 401
    assert client.post("/api/events", json=probe, headers=headers).json["status"] == "ready"
    route = deployment["route"]
    event = {**route, "type": "wechat.message", "direction": "in", "conversation_id": route["group_id"],
        "sender_id": "sender-original", "message_id": "fresh-message", "occurred_at": time.time(),
        "content": {"text": "synthetic fresh message", "media": []}}
    event["event_id"] = wecom_event_id(route["binding_id"], route["account_id"], route["group_id"], event["message_id"])
    assert client.post("/api/events", json=event).status_code == 401
    before = rows(deployment["directory"] / "trade.sqlite3")
    for field, value in (("scope", "other"), ("account_id", "other"), ("binding_id", "other"),
                         ("group_id", "R:other"), ("direction", "out"),
                         ("occurred_at", 1)):
        assert client.post("/api/events", json={**event, field: value}, headers=headers).status_code == 403
        assert rows(deployment["directory"] / "trade.sqlite3") == before
    conversation = {**event, "conversation_id": "R:other", "message_id": "conversation-mismatch",
                    "event_id": wecom_event_id(route["binding_id"], route["account_id"],
                                               route["group_id"], "conversation-mismatch")}
    assert client.post("/api/events", json=conversation, headers=headers).status_code == 202
    response = client.post("/api/events", json=event, headers=headers)
    assert response.status_code == 202 and "batch_id" in response.json
    assert service.store.get("batch", "historical")["state"] == "waiting"
    assert client.get("/healthz").json["component"] == "trade-middle-platform"


def test_ingress_admits_whitelisted_second_group_and_injects_epoch(deployment, monkeypatch):
    route = deployment["route"]
    second = {**route, "group_id": "R:second-native"}
    catalog = [{"route": route, "name": "Synthetic authorized group"},
               {"route": second, "name": "Synthetic second group"}]
    deployment["config"]["group_routes_file"] = write_json(Path(deployment["directory"]) / "routes-two.json", catalog)
    write_json(Path(deployment["file"]), deployment["config"])
    now = int(time.time())
    monkeypatch.setattr(time, "time", lambda: now)

    def members(target):
        if target == route:
            membership = "membership-original"
        else:
            assert target == second
            membership = "membership-second"
        return {"route": target, "members": [
            {"member_id": "sender-original", "membership_id": membership,
             "nickname": "Synthetic member", "current": True, "verified": True, "joined_at": now - 100}]}

    application = backend.create_app(deployment["file"], members_reader=members)
    application.config["TESTING"] = True
    service = application.extensions["trade_service"]
    client = application.test_client()
    headers = {"Authorization": "Bearer " + Path(deployment["settings"].api_key_file).read_text()}
    whitelist = service.group_whitelist
    snapshot = whitelist.snapshot()
    assert {row["route"]["group_id"] for row in snapshot["routes"]} == {route["group_id"], second["group_id"]}
    whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
        "selections": [{"route": route, "category": "test"}, {"route": second, "category": "test"}]},
        "synthetic-admin")
    epoch = whitelist.epoch(second)
    assert epoch is not None

    def event_for(target, identifier):
        return {**target, "type": "wechat.message", "direction": "in", "conversation_id": target["group_id"],
                "sender_id": "sender-original", "message_id": identifier, "occurred_at": now + 2,
                "content": {"text": "synthetic second group message", "media": []},
                "event_id": wecom_event_id(target["binding_id"], target["account_id"], target["group_id"], identifier)}

    before = rows(deployment["directory"] / "trade.sqlite3")
    unselected = event_for({**second, "group_id": "R:unselected"}, "unselected-message")
    assert client.post("/api/events", json=unselected, headers=headers).status_code == 403
    stale = {**event_for(second, "stale-message"), "occurred_at": epoch["started_at"]}
    assert client.post("/api/events", json=stale, headers=headers).status_code == 403
    assert rows(deployment["directory"] / "trade.sqlite3") == before

    event = event_for(second, "second-message")
    response = client.post("/api/events", json=event, headers=headers)
    assert response.status_code == 202 and "batch_id" in response.json
    record = service.store.event_record(event["event_id"])
    assert record["payload"]["wecom_onboarding_epoch"] == epoch["id"]
    assert record["result"]["wecom_epoch"] == epoch["id"]

    original = event_for(route, "original-message")
    assert client.post("/api/events", json=original, headers=headers).status_code == 202


def configure_operating_scrm(deployment, tmp_path):
    selection = {"listen_port": 18083, "binding_id": "operating-binding", "account_id": "operating-account"}
    registry = tmp_path / "registry.db"
    base = tmp_path / "operating-instance"
    (base / "state").mkdir(parents=True)
    endpoint = "http://127.0.0.1:8060/api/client/ExecCommand"
    with sqlite3.connect(registry) as connection:
        connection.execute("CREATE TABLE scrm_instances(instance_id,base_dir,listen_host,listen_port)")
        connection.execute("CREATE TABLE bindings(binding_id,instance_id,weling_id,weling_user_id,client_id,state,version)")
        connection.execute("CREATE TABLE weling_instances(weling_id,endpoint)")
        connection.execute("INSERT INTO weling_instances VALUES ('provider',?)", (endpoint,))
        for instance, directory, port, route, client in (
                ("sample", tmp_path / "offline", 18082, deployment["route"], 1),
                ("operating", base, selection["listen_port"], selection, 2)):
            connection.execute("INSERT INTO scrm_instances VALUES (?,?,?,?)", (instance, str(directory), "127.0.0.1", port))
            connection.execute("INSERT INTO bindings VALUES (?,?,'provider',?,?,'active',1)",
                               (route["binding_id"], instance, route["account_id"], client))
    state = {"binding_id": selection["binding_id"], "weling_user_id": selection["account_id"], "client_id": "2", "online": True}
    state_file = base / "state" / "runtime-client.json"
    write_json(state_file, state)
    scrm = {"messaging_channel": "wecom", "binding_id": selection["binding_id"],
            "MIDDLE_PLATFORM_SCOPE": deployment["route"]["scope"], "MIDDLE_PLATFORM_URL": "http://127.0.0.1:19484"}
    write_json(base / "customer_service_config.json", scrm)
    config = deployment["config"]
    config["members_options"].update(registry_db=str(registry), endpoint=endpoint, client_id=1,
                                     runtime_state_file=str(tmp_path / "offline" / "runtime-client.json"))
    config.update(native_group_onboarding=True, native_scrm=selection, backend_port=19484)
    write_json(Path(deployment["file"]), config)
    return {"selection": selection, "registry": registry, "state_file": state_file, "state": state, "base": base, "scrm": scrm}


@pytest.fixture
def operating_scrm(deployment, tmp_path):
    return configure_operating_scrm(deployment, tmp_path)


def test_prepare_runtime_keeps_sample_route_separate_from_operating_selection(deployment, operating_scrm, tmp_path):
    import prepare_runtime
    import sys

    route = deployment["route"]
    sample = tmp_path / "offline"
    (sample / "state").mkdir(parents=True)
    write_json(sample / "state" / "runtime-client.json", {"binding_id": route["binding_id"],
        "weling_user_id": route["account_id"], "client_id": 1, "online": False})
    with sqlite3.connect(sample / "inbox.db") as connection:
        connection.execute("CREATE TABLE conversations(display_name,conversation_id,account_id,conversation_type)")
    with sqlite3.connect(operating_scrm["registry"]) as connection:
        connection.execute("ALTER TABLE scrm_instances ADD COLUMN db_path")
        connection.execute("UPDATE scrm_instances SET db_path=? WHERE instance_id='sample'", (str(sample / "inbox.db"),))
    original = json.loads(Path(deployment["config"]["original_settings_file"]).read_text(encoding="utf-8"))
    original["environment"]["TRADE_OPERATOR_ID"] = "operator"
    (tmp_path / "q13-inbound-runtime").mkdir()
    write_json(tmp_path / "q13-inbound-runtime" / "backend.settings.json", {**original, "backend_port": 19484})
    commit = deployment["config"]["source_commit"]
    source = tmp_path / ("source-" + commit[:12])
    source.mkdir()
    source.with_suffix(".zip").touch()
    (tmp_path / "frontend-data").mkdir()
    (tmp_path / "frontend-data" / "remember-login.key").touch()
    (tmp_path / "ui-admin.key").touch()
    selected = operating_scrm["selection"]
    options = {"operator_password_file": deployment["settings"].operator_key_file,
               "native_scrm_port": selected["listen_port"], "native_binding_id": selected["binding_id"]}
    args = (tmp_path, operating_scrm["registry"], sys.executable, commit)
    with pytest.raises(ValueError, match="native SCRM"):
        prepare_runtime.prepare(*args, write=True, options=options)
    assert not (tmp_path / "main-runtime").exists()
    prepare_runtime.prepare(*args, write=True, options={**options, "native_account_id": selected["account_id"]})
    saved = json.loads((tmp_path / "main-runtime" / "deployment.json").read_text(encoding="utf-8"))
    assert saved["native_group_onboarding"] and saved["native_scrm"] == selected
    assert saved["members_options"]["route"] == route and saved["members_options"]["client_id"] == 1


@pytest.mark.parametrize("failure", ["disabled", "partial", "wrong_port", "account", "binding", "offline", "client",
                                     "scope", "backend", "nonlocal", "ambiguous", "inactive"])
def test_native_operating_instance_requires_exact_private_binding(deployment, operating_scrm, failure):
    selection = operating_scrm["selection"]
    if failure == "disabled":
        deployment["config"]["native_group_onboarding"] = False
    elif failure == "partial":
        selection.pop("account_id")
    elif failure == "wrong_port":
        selection["listen_port"] = 18082
    elif failure in ("account", "binding"):
        selection[failure + "_id"] = "wrong"
    elif failure in ("offline", "client"):
        change = {"online": False} if failure == "offline" else {"client_id": 1}
        write_json(operating_scrm["state_file"], {**operating_scrm["state"], **change})
    elif failure in ("scope", "backend"):
        field = "MIDDLE_PLATFORM_SCOPE" if failure == "scope" else "MIDDLE_PLATFORM_URL"
        write_json(operating_scrm["base"] / "customer_service_config.json", {**operating_scrm["scrm"], field: "wrong"})
    else:
        with sqlite3.connect(operating_scrm["registry"]) as connection:
            connection.execute({"nonlocal": "UPDATE scrm_instances SET listen_host='0.0.0.0'",
                                "ambiguous": "UPDATE scrm_instances SET listen_port=18083",
                                "inactive": "UPDATE bindings SET state='paused'"}[failure])
    write_json(Path(deployment["file"]), deployment["config"])
    with pytest.raises(ValueError, match="native SCRM"):
        backend.validate_config(deployment["file"])


def test_native_directory_roster_and_ingress_use_operating_binding_only(deployment, operating_scrm, monkeypatch):
    import wecom_members

    original = deployment["route"]
    selection = operating_scrm["selection"]
    account = {"scope": original["scope"], "account_id": selection["account_id"], "binding_id": selection["binding_id"]}
    route = {**account, "group_id": "R:new"}
    config = backend.validate_config(deployment["file"])
    assert config["route"] == original and config["settings"].posting_binding_id == original["binding_id"]
    assert config["members_options"]["route"] == account
    assert Path(config["members_options"]["runtime_state_file"]) == operating_scrm["state_file"]
    files = [operating_scrm["registry"], operating_scrm["state_file"], operating_scrm["base"] / "customer_service_config.json",
             Path(deployment["config"]["group_routes_file"]), Path(deployment["file"])]
    before = [path.read_bytes() for path in files]
    now = int(time.time())
    live_client = 2
    writers = []

    def post(endpoint, payload, timeout):
        assert payload["client"] == 2
        page = payload["data"]
        if payload["type"] == 11035:
            return {"data": {"user_id": account["account_id"]}}
        if payload["type"] == 11038:
            return {"data": {**page, "has_more": False, "room_list": [
                {"conversation_id": group, "nickname": group} for group in ("R:new", "R:off")]}}
        assert payload["type"] == 11040 and page["conversation_id"] == route["group_id"]
        connection = sqlite3.connect(deployment["directory"] / "trade.sqlite3", timeout=0.05)
        try:
            connection.execute("BEGIN IMMEDIATE")
            writers.append(True)
        except sqlite3.OperationalError:
            writers.append(False)
        finally:
            connection.close()
        return {"data": {**page, "has_more": False, "member_list": [
            {"conversation_id": route["group_id"], "user_id": "buyer", "join_time": now - 100}]}}

    monkeypatch.setattr(wecom_members, "post_command", post)
    monkeypatch.setattr(wecom_members, "probe_live_clients", lambda *args, **kwargs: live_client)
    app = backend.create_app(deployment["file"], start_worker=False)
    service = app.extensions["trade_service"]
    client = app.test_client()
    headers = {"Authorization": "Bearer " + Path(deployment["settings"].api_key_file).read_text()}
    whitelist = service.group_whitelist
    snapshot = whitelist.snapshot()
    assert {row["route"]["group_id"] for row in snapshot["routes"]} == {"R:new", "R:off"}
    assert not any(row["active"] for row in snapshot["routes"])
    whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
        "selections": [{"route": row["route"], "category": "test" if row["route"] == route else "off"}
                       for row in snapshot["routes"]]}, "synthetic-admin")
    epoch = whitelist.epoch(route)
    probe = {**route, "type": SCRM_ONBOARDING_PROBE, "sender_id": "buyer", "occurred_at": int(epoch["started_at"]) + 1}
    assert client.post("/api/events", json={**probe, **original}, headers=headers).status_code == 403
    assert client.post("/api/events", json={**probe, "group_id": "R:off"}, headers=headers).json["status"] == "not_active"
    result = client.post("/api/events", json=probe, headers=headers).json
    assert result["epoch"] == epoch["id"] and result["status"] == "non_employee"
    event = {**probe, "type": "wechat.message", "direction": "in", "conversation_id": route["group_id"],
             "message_id": "fresh", "wecom_onboarding_epoch": epoch["id"], "content": {"text": "synthetic", "media": []},
             "event_id": wecom_event_id(route["binding_id"], route["account_id"], route["group_id"], "fresh")}
    wrong_id = wecom_event_id(original["binding_id"], original["account_id"], route["group_id"], "fresh")
    assert client.post("/api/events", json={**event, "event_id": wrong_id}, headers=headers).status_code == 403
    response = client.post("/api/events", json=event, headers=headers)
    assert response.status_code == 202 and service.store.get("batch", response.json["batch_id"])["group_id"] == "R:new"
    assert writers and all(writers)
    assert not whitelist.permit(route, sending=True, purpose="demand_reply")
    reader = wecom_members.WeComMembers(config["members_options"])
    with pytest.raises(wecom_members.MembersUnavailable):
        reader(original)
    live_client = 3
    with pytest.raises(wecom_members.MembersUnavailable):
        reader.group_directory()
    assert [path.read_bytes() for path in files] == before
    with sqlite3.connect(operating_scrm["registry"]) as connection:
        connection.execute("UPDATE scrm_instances SET listen_port=18084 WHERE instance_id='operating'")
    assert not whitelist.snapshot()["available"]


def test_workbench_native_second_group_via_scrm(deployment, tmp_path, monkeypatch):
    from tests.test_scrm_trade_inbox import LOCAL_HOST, local_request
    from tests.test_trade_business import Backend, Recognizer
    from tests.test_wecom_workbench_ingress import (
        ACCOUNT, BINDING, BUYER, GROUP, ROOT, TEXT, WeComWorkbenchCase, _LocalResponse, callback,
    )
    from unittest.mock import Mock

    original = deployment["route"]
    second, unselected, future = ({**original, "group_id": group} for group in ("R:second", "R:unselected", "R:future"))
    original["account_id"], original["binding_id"], original["group_id"] = ACCOUNT, BINDING, GROUP
    for route in (second, unselected, future):
        route["account_id"], route["binding_id"] = ACCOUNT, BINDING
    original_file = json.loads(Path(deployment["config"]["original_settings_file"]).read_text())
    write_json(Path(original_file["authorized_route_params_file"]), {
        "Q13_WECOM_" + field.upper(): value for field, value in original.items() if field != "scope"
    } | {"Q13_WECOM_START_AT": int(time.time()) - 500})
    write_json(Path(deployment["config"]["group_routes_file"]), [{"route": original, "name": "Original"}])
    deployment["environment"]["TRADE_BATCH_SECONDS"] = "0"
    policy = deployment["management"].get("policy", "current")
    deployment["management"].put("policy", "current", {**policy, "values": {**policy["values"], "batch_seconds": 0}})
    original_file["environment"] = deployment["environment"]
    write_json(Path(deployment["config"]["original_settings_file"]), original_file)
    deployment["config"]["native_group_onboarding"] = True
    write_json(Path(deployment["file"]), deployment["config"])

    proof = "fixture-binding-revision"
    identity = "fixture-stable-identity"
    rows = [{"route": route, "name": name, "binding_revision": proof, "member_count": count}
            for route, name, count in ((original, "Original", 4), (second, "Second", None), (unselected, "Unselected", 4))]
    directory_failed = False
    now = int(time.time())
    monkeypatch.setattr(time, "time", lambda: now)
    joined, nickname = now - 100, "Synthetic employee"
    reviewed, rejected = "fixture-employee", "unknown"

    def directory():
        return None if directory_failed else [{**row, "binding_revision": proof, "identity_revision": identity} for row in rows]

    def members(route):
        return {"route": route, "binding_revision": proof, "identity_revision": identity, "members": [
            {"member_id": sender, "membership_id": f"{route['group_id']}:{sender}:{joined}", "nickname": nickname,
             "current": True, "verified": True, "joined_at": joined} for sender in (BUYER, reviewed, rejected, ACCOUNT)]}

    application = backend.create_app(deployment["file"], members_reader=members, group_directory=directory, start_worker=False)
    service = application.extensions["trade_service"]
    service.clock = service.group_whitelist.clock = service.store.clock = lambda: now
    service.native_started_at = now - 1
    service.backend = Backend()
    service.recognizer = Recognizer()
    service.recognizer.plans[TEXT] = [{"intent": "buy", "filters": {"model": "iPhone 15 Pro"}, "quantity": 1}]
    forbidden = Mock(side_effect=AssertionError("synthetic acceptance may not execute business writes or send messages"))
    service.messenger.send = service.backend.execute = forbidden
    upstream = application.test_client()
    operator = upstream.post("/api/session", json={"username": service.settings.operator_id, "password": "operator" * 40}).json
    headers = {"X-CSRF-Token": operator["csrf"]}
    whitelist_path = "/api/workbench/bridge/wecom-group-whitelist"
    global_path = "/api/workbench/bridge/wecom-global-employees"

    def save_groups(snapshot, selected, *, intake_off=None):
        payload = {"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
            "selections": [{"route": row["route"], "category": "test" if row["route"]["group_id"] in selected else "off",
                            "intake": row["route"] != intake_off}
                           for row in snapshot["routes"]]}
        return upstream.put(whitelist_path, json=payload, headers=headers)

    initial = upstream.get(whitelist_path).json
    selected = {original["group_id"], second["group_id"]}
    assert all(not row["active"] for row in initial["routes"])
    assert save_groups(initial, selected).status_code == 200
    assert save_groups(initial, selected).status_code == 409
    epoch = service.group_whitelist.epoch(second)
    assert service.group_whitelist.epoch(unselected) is None
    assert all(not row["active"] for row in upstream.get(whitelist_path).json["routes"])

    case = WeComWorkbenchCase(tmp_path, ROOT / "integrations" / "scrm106", monkeypatch, forbidden, instance_config={
        "MIDDLE_PLATFORM_WECOM_NATIVE_ONBOARDING": True, "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
        "MIDDLE_PLATFORM_SCOPE": service.store.scope, "MIDDLE_PLATFORM_WECOM_START_AT": now - 500,
        "MIDDLE_PLATFORM_WECOM_SENDER": "", "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "",
        "internal_sender_ids": [BUYER], "group_whitelist": [unselected["group_id"]],
    })
    monkeypatch.setenv("MIDDLE_PLATFORM_API_KEY", "api" * 40)
    assert case.scrm.managed_trade_inbox_route().group == GROUP
    assert case.scrm.in_scope(unselected["group_id"]) and not case.scrm.in_scope(second["group_id"])
    monkeypatch.setattr(case.scrm, "now_ts", lambda: now)
    monkeypatch.setattr(case.scrm, "schedule_message_image_persist", Mock())
    receipts = []
    disconnected = False
    reject_event = False

    def source_open(_opener, request, timeout=None):
        assert request.full_url == "http://127.0.0.1:19873/api/events"
        if disconnected or reject_event and "event_id" in json.loads(request.data):
            raise OSError("synthetic disconnect")
        response = upstream.post("/api/events", data=request.data, headers=dict(request.header_items()))
        receipts.append(response.json)
        return _LocalResponse(response)

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", source_open)
    domain = upstream.get(global_path).json["domains"][0]
    payload = {"domain_id": domain["domain_id"], "expected_version": domain["version"],
               "roster_revision": domain["roster_revision"], "employee_ids": [reviewed]}
    assert upstream.put(global_path, json=payload).status_code == 403
    assert upstream.put(global_path, json={**payload, "_operator": {"id": "staff", "role": "operator"}}, headers=headers).status_code == 403
    assert upstream.put(global_path, json={**payload, "domain_id": "other-account"}, headers=headers).status_code == 403
    assert upstream.put(global_path, json=payload, headers=headers).status_code == 200
    assert upstream.put(global_path, json=payload, headers=headers).status_code == 409
    now += 2

    def submit(identifier, route, sender=BUYER, timestamp=None):
        return case.submit(callback(identifier, timestamp if timestamp is not None else now,
                                    conversation=route["group_id"], sender=sender))

    def assert_delivered(identifier, route):
        assert case.deliver_once()
        assert receipts[-1]["event_id"] == wecom_event_id(BINDING, ACCOUNT, route["group_id"], identifier)
        return receipts[-1]

    with monkeypatch.context() as invalid_source:
        invalid_source.setenv("MIDDLE_PLATFORM_API_KEY", "internal" * 40)
        assert submit("400", second) == (200, b"ok")
        assert receipts == [{"error": "authenticated service identity required"}]
    assert submit("401", unselected) == (200, b"ok")
    assert receipts[-1]["status"] == "not_active"
    assert submit("402", second, reviewed) == (200, b"ok")
    assert submit("403", second, timestamp=epoch["started_at"]) == (200, b"ok")
    assert next(row for row in upstream.get(whitelist_path).json["routes"] if row["route"] == second)["active"] is False
    assert not case.rows("middle_platform_source_outbox"), receipts
    assert submit("409", original, reviewed) == (200, b"ok")
    assert submit("409", original, reviewed) == (200, b"ok")
    assert {row["message_id"] for row in case.rows("messages")} == {"409"}
    image = callback("410", now, conversation=original["group_id"])
    image["data"]["content_type"] = 101
    assert case.submit(image) == (200, b"ok")
    assert submit("411", original, ACCOUNT) == (200, b"ok")
    inbox = {row["message_id"]: row for row in case.rows("messages")}
    assert json.loads(inbox["409"]["raw_json"])["data"]["content"] == TEXT
    assert json.loads(inbox["410"]["raw_json"])["data"]["content_type"] == 101
    assert inbox["411"]["direction"] == "out"
    assert submit("404", second) == (200, b"ok")
    accepted = assert_delivered("404", second)
    assert "batch_id" in accepted
    assert submit("404", second) == (200, b"ok")
    assert len(case.rows("middle_platform_source_outbox")) == 1
    assert submit("405", original) == (200, b"ok")
    assert_delivered("405", original)
    assert submit("406", second, rejected) == (200, b"ok")
    pending = assert_delivered("406", second)
    service.run({})
    assert service.store.get("batch", pending["batch_id"])["reason"] == "wecom_business_identity_pending"
    assert service.store.get("batch", "historical")["state"] == "waiting"
    assert not service.group_whitelist.permit(second, sending=True)
    assert not service.test_purchase_quotes.configured
    readback = upstream.get("/api/workbench/bridge/state").json
    assert {demand["group_id"] for demand in readback["demands"]} == selected
    assert any(row["route"] == second and row["active"] for row in upstream.get(whitelist_path).json["routes"])
    assert submit("412", second) == (200, b"ok")
    now += 11
    disconnected = True
    assert not case.deliver_once()
    assert next(row for row in case.rows("middle_platform_source_outbox") if row["message_id"] == "412")["attempts"] == 0
    now += 11
    disconnected = False
    recovered_pending = assert_delivered("412", second)
    assert recovered_pending["ignored"] == "wecom_group_not_active"
    assert submit("413", second) == (200, b"ok")
    assert "batch_id" in assert_delivered("413", second)
    assert service.run({})["outcome"] == "done"
    assert submit("414", second) == (200, b"ok")
    reject_event = True
    assert case.deliver_once()
    retry = next(row for row in case.rows("middle_platform_source_outbox") if row["message_id"] == "414")
    assert retry["status"] == "pending" and retry["attempts"] == 1
    reject_event = False
    now = max(now + 1, int(retry["available_at"]) + 1)
    assert assert_delivered("414", second)["ignored"] == "wecom_group_not_active"
    assert submit("415", second) == (200, b"ok")
    bridge = case.scrm.middle_platform_bridge()
    monkeypatch.setattr(case.scrm, "MIDDLE_PLATFORM_BRIDGE", type(bridge)(
        bridge.connect, bridge.config, clock=lambda: now, environ=bridge.environ))
    assert assert_delivered("415", second)["ignored"] == "wecom_group_not_active"
    assert submit("416", second) == (200, b"ok")
    assert "batch_id" in assert_delivered("416", second)
    assert service.run({})["outcome"] == "done"
    now += 121
    assert next(row for row in upstream.get(whitelist_path).json["routes"] if row["route"] == second)["active"] is False

    rows.append({"route": future, "name": "Future", "binding_revision": proof})
    assert submit("417", future) == (200, b"ok")
    assert receipts[-1]["status"] == "not_active" and not case.deliver_once()
    expanded = selected | {future["group_id"]}
    assert save_groups(upstream.get(whitelist_path).json, expanded).status_code == 200
    assert service.group_whitelist.epoch(second) == epoch
    now += 1
    with monkeypatch.context() as local:
        local.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
        local.setenv("SCRM_TRADE_INBOX_LOCAL_READ_ONLY", "1")
        incoming = callback("418", now, conversation=future["group_id"])
        assert local_request(case.scrm, "/wecom", (LOCAL_HOST,), method="POST", payload=incoming)[:2] == (200, b"ok")
        assert receipts[-1]["epoch"] == service.group_whitelist.epoch(future)["id"]
        accepted = assert_delivered("418", future)
        assert service.store.get("batch", accepted["batch_id"])["group_id"] == future["group_id"]
        assert local_request(case.scrm, "/api/trade-inbox/messages?group=" + future["group_id"])[0] == 404
    assert case.scrm.CONFIG["MIDDLE_PLATFORM_WECOM_GROUP"] == GROUP
    assert case.scrm.CONFIG["group_whitelist"] == [unselected["group_id"]]
    assert not case.scrm.in_scope(future["group_id"])
    with pytest.raises(ValueError, match="pick_record_group_not_in_whitelist"):
        case.scrm._pick_record_group_id({"group_conversation_id": future["group_id"]})
    assert not case.rows("middle_platform_outbound")
    assert submit("419", future) == (200, b"ok")
    assert save_groups(upstream.get(whitelist_path).json, expanded, intake_off=future).status_code == 200
    now += 1
    assert submit("420", future) == (200, b"ok")
    assert receipts[-1]["status"] == "not_active"
    assert save_groups(upstream.get(whitelist_path).json, expanded).status_code == 200
    assert assert_delivered("419", future)["ignored"] == "wecom_group_not_active"
    assert submit("422", future) == (200, b"ok")
    assert receipts[-1]["status"] == "outside_activation"
    assert not case.deliver_once() and service.group_whitelist.epoch(second) == epoch
    now += 1
    assert submit("423", future) == (200, b"ok")
    assert "batch_id" in assert_delivered("423", future)
    nickname = "Renamed employee"
    assert service.posting.roster.effective_role(future, reviewed, now) == "employee"
    assert service.posting.roster.effective_role(second, reviewed, now) == "employee"
    joined = now
    assert service.posting.roster.effective_role(second, reviewed, now) == "review"
    assert service.posting.roster.effective_role(second, reviewed, now + 1) == "employee"
    joined = now - 100
    domain = upstream.get(global_path).json["domains"][0]
    assert {row["nickname"] for row in domain["members"]} == {nickname}
    assert upstream.put(global_path, headers=headers, json={**payload, "employee_ids": [],
        "expected_version": domain["version"], "roster_revision": domain["roster_revision"]}).status_code == 200
    assert service.posting.roster.effective_role(second, reviewed, now) == "review"
    assert service.posting.roster.effective_role(second, reviewed, now + 1) == "non_employee"
    assert service.posting.roster.effective_role(second, BUYER, now - 1) == "non_employee"

    from middle_platform.posting_roster import ROSTER_KIND, _digest

    for route, employee in ((original, True), (second, False)):
        service.store.put(ROSTER_KIND, _digest(route), {"route": route, "confirmed_at": now - 10,
            "memberships": {rejected: f"{route['group_id']}:{rejected}:{joined}"},
            "employee_ids": [rejected] if employee else []})
    saved_global = service.store.list("wecom_global_employees")[0]
    service.store.put("wecom_global_employees", saved_global["id"], {**saved_global,
        "reviewed_ids": [sender for sender in saved_global["reviewed_ids"] if sender != rejected]})
    assert service.posting.roster.effective_role(second, rejected, now + 1) == "review"
    conflict = next(row for row in upstream.get(global_path).json["domains"][0]["members"] if row["member_id"] == rejected)
    assert conflict["status"] == "legacy_conflict"
    assert service.posting.roster.effective_role({**second, "account_id": "other"}, reviewed, now + 1) == "review"
    assert service.posting.roster.effective_role({**second, "binding_id": "other"}, reviewed, now + 1) == "review"

    assert save_groups(upstream.get(whitelist_path).json, {original["group_id"]}).status_code == 200
    assert service.group_whitelist.epoch(second) is None
    now += 1
    assert save_groups(upstream.get(whitelist_path).json, expanded).status_code == 200
    assert service.group_whitelist.epoch(second)["id"] != epoch["id"]
    assert submit("408", second, timestamp=now) == (200, b"ok")
    assert not case.deliver_once()

    now += 1
    original_epoch = service.group_whitelist.epoch(original)
    directory_failed = True
    unavailable = upstream.get(whitelist_path).json
    assert not unavailable["available"] and len(unavailable["pending_routes"]) == 3
    assert submit("421", second) == (200, b"ok")
    assert receipts[-1]["status"] == "directory_unavailable" and not case.deliver_once()
    directory_failed = False
    assert service.group_whitelist.epoch(original) == original_epoch
    withdrawn = next(row for row in rows if row["route"] == second)
    rows.remove(withdrawn)
    assert service.group_whitelist.epoch(second) is None
    assert service.group_whitelist.epoch(original) == original_epoch
    rows.append(withdrawn)
    recovered = upstream.get(whitelist_path).json
    assert any(row["route"] == second and row["status"] == "confirmation_required" for row in recovered["routes"])
    assert save_groups(recovered, selected).status_code == 200
    assert service.group_whitelist.epoch(second)["id"] != epoch["id"]
    assert submit("404", second) == (200, b"ok")
    assert not case.deliver_once()
    restarted = backend.create_app(deployment["file"], members_reader=members, group_directory=directory, start_worker=False)
    assert restarted.extensions["trade_service"].group_whitelist.epoch(second) == service.group_whitelist.epoch(second)
    restarted_service = restarted.extensions["trade_service"]
    assert not any(row["active"] for row in restarted_service.wecom_group_status(restarted_service.group_whitelist.snapshot())["routes"])
    assert restarted.extensions["trade_service"].run({})["outcome"] == "nothing"
    domain = upstream.get(global_path).json["domains"][0]
    assert upstream.put(global_path, headers=headers, json={**payload, "expected_version": domain["version"],
        "roster_revision": domain["roster_revision"]}).status_code == 200
    proof = "new-client-and-binding-metadata"
    awaiting = upstream.get(whitelist_path).json
    assert not any(row["active"] for row in awaiting["routes"])
    assert save_groups(awaiting, selected).status_code == 200
    now += 1
    assert service.posting.roster.effective_role(second, reviewed, now) == "employee"
    assert upstream.get(global_path).json["domains"][0]["domain_id"] == domain["domain_id"]
    identity = "new-unproven-native-provider"
    assert save_groups(upstream.get(whitelist_path).json, selected).status_code == 200
    now += 1
    assert service.posting.roster.effective_role(second, reviewed, now) == "review"
    assert next(row for row in upstream.get(global_path).json["domains"][0]["members"] if row["member_id"] == reviewed)[
        "review_reason"] == "identity_continuity_unproven"
    service.store.put(ROSTER_KIND, _digest(original), {"route": original, "confirmed_at": now - 10,
        "memberships": {reviewed: "previous-join"}, "employee_ids": [reviewed]})
    service.store.put(ROSTER_KIND, _digest(second), {"route": second, "confirmed_at": now - 10,
        "memberships": {BUYER: "previous-buyer-join"}, "employee_ids": [BUYER]})
    domain = upstream.get(global_path).json["domains"][0]
    assert next(row for row in domain["members"] if row["member_id"] == BUYER)["review_reason"] == "legacy_membership_changed"
    assert service.posting.roster.effective_role(second, BUYER, now) == "review"
    assert upstream.put(global_path, headers=headers, json={**payload, "employee_ids": [rejected],
        "expected_version": domain["version"], "roster_revision": domain["roster_revision"]}).status_code == 200
    assert service.posting.roster.effective_role(second, BUYER, now + 1) == "review"
    domain = upstream.get(global_path).json["domains"][0]
    assert upstream.put(global_path, headers=headers, json={**payload, "review_ids": [reviewed, BUYER],
        "expected_version": domain["version"], "roster_revision": domain["roster_revision"]}).status_code == 200
    assert service.posting.roster.effective_role(second, BUYER, now) == "review"
    assert service.posting.roster.effective_role(second, BUYER, now + 1) == "non_employee"
    case.legacy.assert_not_called()
    case.legacy_needs.assert_not_called()
    forbidden.assert_not_called()


@pytest.mark.parametrize("failure", ("missing_db", "wrong_scope", "policy", "catalog", "source", "sends"))
def test_preflight_rejects_unsafe_inputs_without_replacing_existing_rows(deployment, failure):
    if failure == "missing_db":
        (deployment["directory"] / "trade.sqlite3").unlink()
    elif failure == "wrong_scope":
        TradeStore(deployment["directory"] / "trade.sqlite3", "other-scope").put("synthetic", "x", {})
    elif failure == "policy":
        policy = deployment["management"].get("policy", "current")
        deployment["management"].put("policy", "current", {**policy, "values": {**policy["values"], "automation_enabled": False}})
    elif failure == "catalog":
        write_json(Path(deployment["config"]["group_routes_file"]), [{"route": {**deployment["route"], "group_id": "R:other"}, "name": "Other"}])
    elif failure == "source":
        deployment["config"]["source_directory"] = str(deployment["directory"])
        write_json(Path(deployment["file"]), deployment["config"])
    else:
        original = json.loads(Path(deployment["config"]["original_settings_file"]).read_text())
        original["environment"]["TRADE_SEND_ENABLED"] = "true"
        write_json(Path(deployment["config"]["original_settings_file"]), original)
    with pytest.raises((ValueError, OSError)):
        backend.validate_config(deployment["file"])
