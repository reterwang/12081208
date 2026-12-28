"""Offline deployment compatibility for the Doris supply-check branch."""

import json
import logging
import sys
from concurrent.futures import Future
from pathlib import Path
from threading import Event, RLock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

WORKBENCH_DIRECTORY = str(Path(__file__).resolve().parent.parent / "workbench-main-switch")
if WORKBENCH_DIRECTORY not in sys.path:
    sys.path.insert(0, WORKBENCH_DIRECTORY)

import excel_reply_backend
import main_backend
import wecom_members
from middle_platform.wecom_group_outbound import WeComExecChannel
from middle_platform.alliance_shortlink import ZZCLI_API_BASE_URL
from test_main_backend import configure_operating_scrm, deployment, write_json
from test_local_reply_backend import ReplyHarness
from tests.test_group_posting_compliance import forbid_network
from tests.test_sale_announcements import Sales
from tests.test_sale_facts import ORDER, PHONE, SINGLE, reader


DORIS = {"enabled": True, "host": "10.40.87.153", "port": 9030, "user": "chx_xh",
         "password": "offline-password", "database": "chx_doris_db_global"}
BRIDGE = {"aes_key": "00" * 16}
ENDPOINT = wecom_members.USER_CONFIG["endpoint"]


def test_shortlink_settings_accepts_persistent_zzcli_auth_without_cookie(monkeypatch):
    monkeypatch.setattr("middle_platform.alliance_shortlink.shutil.which", lambda name: "zzcli.exe")
    settings = excel_reply_backend.shortlink_settings({
        "alliance_shortlink": {"enabled": True, "base_url": ZZCLI_API_BASE_URL,
                               "timeout_seconds": 15, "auth_mode": "zzcli"}
    })
    assert settings["enabled"]
    assert settings["client"].auth_mode == "zzcli"
    assert settings["client"].cookie is None


def test_shortlink_settings_keeps_legacy_cookie_auth(monkeypatch):
    settings = excel_reply_backend.shortlink_settings({
        "alliance_shortlink": {"enabled": True, "base_url": "https://example.invalid/system/api/hero/alliance",
                               "cookie": "sso_code=offline", "timeout_seconds": 5}
    })
    assert settings["client"].auth_mode == "cookie"
    assert settings["client"].cookie == "sso_code=offline"


def members_reader(route):
    return {"route": route, "members": []}


def test_pricing_evidence_is_shared_only_by_doris_purchases_and_onsale_mirror(deployment, monkeypatch, tmp_path):
    harness = ReplyHarness(deployment, monkeypatch)
    configure_doris(deployment, alliance_onsale={"enabled": True, "refresh_seconds": 600,
                                               "db_file": str(tmp_path / "alliance.sqlite3")})
    original_file = Path(deployment["config"]["original_settings_file"])
    original = json.loads(original_file.read_text(encoding="utf-8"))
    original["environment"].update(TRADE_PURCHASE_INTERNAL_PARSE_KEY_FILE=str(tmp_path / "offline.key"),
                                   TRADE_ALLIANCE_SKU_ENABLED="true", TRADE_ALLIANCE_PRICING_BUDGET="5")
    write_json(original_file, original)
    application = excel_reply_backend.create_app(deployment["file"], members_reader=harness.read_members, start_worker=False)
    service = application.extensions["trade_service"]
    pool = service.alliance_recall.pool
    assert service.recognizer.pricing is pool.pricing
    assert pool.pricing.key_file == str(tmp_path / "offline.key")
    assert pool.sku_enabled and pool.pricing_budget == 5


def test_agent_runtime_uses_uncapped_inventory_and_recommendations(deployment, monkeypatch, tmp_path):
    harness = ReplyHarness(deployment, monkeypatch)
    configure_doris(deployment, alliance_onsale={"enabled": True, "refresh_seconds": 600,
                                               "db_file": str(tmp_path / "alliance.sqlite3")})
    original_file = Path(deployment["config"]["original_settings_file"])
    original = json.loads(original_file.read_text(encoding="utf-8"))
    original["environment"].update(TRADE_PURCHASE_AGENT_ENABLED="true", TRADE_MODEL_NAME="offline-purchase")
    write_json(original_file, original)
    application = excel_reply_backend.create_app(deployment["file"], members_reader=harness.read_members,
                                                  recognizer=harness.recognizer, start_worker=False)
    service = application.extensions["trade_service"]
    assert service.purchase_agent.pool is service.alliance_recall.pool
    assert service.purchase_agent.pool.max_rows is None
    health = application.test_client().get("/healthz").json["alliance_onsale"]
    assert health["max_picks"] is None and health["recommendation_model"] == "offline-purchase"


def test_runtime_logs_successful_recommendations_once_with_warning_only_parent(monkeypatch, capsys):
    logger = logging.Logger("offline.recommendation")
    logger.parent = logging.Logger("offline")
    parent_handler = logging.StreamHandler()
    parent_handler.setLevel(logging.WARNING)
    logger.parent.addHandler(parent_handler)
    monkeypatch.setattr(excel_reply_backend, "RECOMMENDATION_LOGGER", logger)
    purchase = logging.Logger("offline.purchase")
    purchase.parent = logger.parent
    monkeypatch.setattr(excel_reply_backend, "PURCHASE_LOGGER", purchase)
    monkeypatch.setattr(excel_reply_backend, "create_app", Mock())
    excel_reply_backend.main([])
    excel_reply_backend.main([])
    logger.info("alliance_recommendation success")
    logger.warning("alliance_recommendation failure")
    purchase.info("purchase_recognition success")
    stderr = capsys.readouterr().err
    assert stderr.count("purchase_recognition success") == 1
    assert stderr.count("alliance_recommendation success") == 1
    assert stderr.count("alliance_recommendation failure") == 1


def configure_doris(deployment, *, send_enabled=False, **sections):
    config = deployment["config"]
    config.update(doris=DORIS, supply_bridge=BRIDGE)
    config.update(sections)
    config["members_options"]["registry_db"] = "synthetic-registry"
    write_json(Path(deployment["file"]), config)
    original_file = Path(config["original_settings_file"])
    original = json.loads(original_file.read_text(encoding="utf-8"))
    original["environment"]["TRADE_SEND_ENABLED"] = "true" if send_enabled else "false"
    write_json(original_file, original)


def install_weiling_transport(harness, monkeypatch):
    quotes = []
    monkeypatch.setattr(wecom_members, "read_registry", Mock(return_value={
        "binding_id": harness.route["binding_id"], "weling_user_id": harness.route["account_id"],
        "client_id": 7, "state": "active", "endpoint": ENDPOINT}))
    monkeypatch.setattr(wecom_members, "WeComMembers", Mock(return_value=Mock(_members=lambda route: harness.members)))

    def submit(endpoint, payload, timeout):
        assert endpoint == ENDPOINT and payload["client"] == 7
        if payload["type"] == 11035:
            return {"code": 200, "data": {"user_id": harness.route["account_id"]}}
        assert payload["type"] == 11068
        quotes.append(payload["data"])
        return {"code": 200}

    monkeypatch.setattr(wecom_members, "post_command", submit)
    return quotes


@pytest.mark.parametrize("alliance_enabled", [False, True])
@pytest.mark.parametrize("configured_model,send_enabled,group_outbound", [
    (False, False, True), (True, False, False), (False, True, False), (False, True, True),
])
def test_doris_deployment_config_validates_and_builds_without_any_connection(
        deployment, monkeypatch, configured_model, send_enabled, group_outbound, alliance_enabled):
    harness = ReplyHarness(deployment, monkeypatch)
    if alliance_enabled:
        deployment["config"]["alliance_onsale"] = {"enabled": True, "refresh_seconds": 600,
            "db_file": str(Path(deployment["file"]).with_name("alliance.sqlite3"))}
    monkeypatch.setattr(excel_reply_backend.AllianceOnsalePool, "refresh", lambda self: pytest.fail("unexpected refresh"))
    configure_doris(deployment, send_enabled=send_enabled)
    checked, inventory, doris = excel_reply_backend.validate_config(deployment["file"])
    assert doris["enabled"] is True and inventory is None
    assert doris["conn"] == {field: DORIS[field] for field in ("host", "port", "user", "password", "database")}
    application = excel_reply_backend.create_app(deployment["file"], members_reader=harness.read_members,
                                                 recognizer=None if configured_model else harness.recognizer,
                                                 start_worker=False)
    assert callable(application.extensions["workbench_bridge"].tag_signup_reader)
    source = application.extensions["local_doris_source"]
    assert source["enabled"] is True and source["inventory_source"] == "doris_alliance"
    assert source["recheck_before_reply"] is alliance_enabled
    service = application.extensions["trade_service"]
    runner = service.run.__self__
    assert runner.alliance is service.alliance_recall
    assert runner._refresh_worker is None
    if alliance_enabled:
        assert isinstance(runner.alliance, excel_reply_backend.AllianceDemandRecall)
        assert runner.alliance.live_since == service.posting.started_at
        assert runner.alliance.status()["outbound_transport"] is None
        runner.alliance.check = Mock(side_effect=AssertionError("unexpected synchronous recall"))
        service._refresh({}, initial=True)
        runner.alliance.check.assert_not_called()
        supply = service.backend.supply_backend
        supply.verify_product_link = Mock(return_value=True)
        supply.product_link = Mock(return_value="offline-link")
        assert service.backend.verify_product_link(["item"], expected_items=[]) is True
        supply.verify_product_link.assert_called_once_with(["item"], expected_items=[])
        assert service.backend.product_link(["item"], "buyer", expected_items=[]) == "offline-link"
        supply.product_link.assert_called_once_with(["item"], "buyer", expected_items=[])
    else:
        assert runner.alliance is None
    assert service.recognizer.direct_seller_supply is False
    assert callable(getattr(service.backend, "supply_check", None))
    assert service.group_product_posts.test_route is None
    assert isinstance(service.sale_announcements.reader, excel_reply_backend.DorisSaleReader)
    assert not service.sale_configuration.active_routes()
    assert service.group_whitelist.mode == ("production" if send_enabled else "test")
    assert service.group_replies.outbound.channel is None
    assert isinstance(service.sale_announcements.outbound.channel, WeComExecChannel) is send_enabled
    health = application.test_client().get("/healthz").json
    assert health["local_doris_source"]["match_from"] == "bridged_merchant_uid"
    assert health["local_doris_source"]["recheck_before_reply"] is alliance_enabled
    if alliance_enabled:
        expected_model = "synthetic-recognition-model" if configured_model else ""
        assert getattr(service.recognizer, "model", "") == runner.alliance.pool.model == expected_model
        assert runner.alliance.endpoint is runner.alliance.pool.endpoint is getattr(service.recognizer, "endpoint", None)
        assert health["alliance_onsale"]["recommendation_model"] == ("deepseek-flash" if configured_model else None)
        assert health["alliance_onsale"]["pool"]["pending_refresh"] is True
        states = [{"available": True, "pending_refresh": False, "total_rows": 3},
                  {"available": False, "pending_refresh": False, "last_error": "offline"}]
        with monkeypatch.context() as patch:
            patch.setattr(runner.alliance.pool, "status", Mock(side_effect=states))
            for state in states:
                assert application.test_client().get("/healthz").json["alliance_onsale"]["pool"] == state
    else:
        assert health["alliance_onsale"] == {"enabled": False}
    if configured_model:
        return

    harness.client = application.test_client()
    harness.service = service
    quotes = install_weiling_transport(harness, monkeypatch)
    snapshot = service.group_whitelist.snapshot()
    service.group_whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
        "selections": [{"route": harness.route, "category": service.group_whitelist.mode, "outbound": group_outbound}]},
        "admin")
    monkeypatch.setattr(service.backend.supply_backend, "repair_pairings", Mock())
    version = service.sale_configuration.snapshot()["activation_version"]
    service.sale_configuration.activate({"route": harness.route, "enabled": True, "expected_version": version}, "admin")
    harness.clock.advance(1)
    text = "出 15 Pro 256G #小程序://侠客汇/AbC9"
    original = harness.event("sale-doris", text=text, sender="second-merchant")
    harness.recognizer.plans[text] = {"intents": [{"intent": "sell", "source_message_ids": [original["event_id"]],
        "source_links": [SINGLE["wx_link"]], "filters": {"model": "iPhone 15 Pro"}}]}
    service.backend.supply_backend.bridge.resolve = Mock(return_value=None)
    order = {**ORDER, "order_pay_time": harness.clock() + 8}
    service.sale_announcements.reader.client.query = Mock(side_effect=[[SINGLE], [PHONE], [], [order]] * 2)
    harness.ingest(original)
    harness.clock.advance(31)

    # The synthetic deployment fixture forbids background threads and external connections.
    def inline_submit(executor, function, *args):
        future = Future()
        future.set_result(function(*args))
        return future

    monkeypatch.setattr(excel_reply_backend.concurrent.futures.ThreadPoolExecutor, "submit", inline_submit)
    if alliance_enabled:
        assert service.run()["processed"] == 0
    assert service.run()["processed"] == 1
    result = service.sale_configuration.records({"route": harness.route})
    record, = result["records"]
    assert record["confirmed"] and record["seller_uid"] == "701"
    assert not service.store.list("supply_bridge_pairing")
    assert service.group_whitelist.permit(harness.route, sending=True) is group_outbound
    assert service.group_whitelist.permit(harness.route, sending=True, purpose="sale_announcement")
    assert not service.group_whitelist.permit(harness.route, sending=True, purpose="demand_reply")
    if send_enabled:
        action, = result["actions"]
        assert action["status"] == "submitted"
        assert action["text"] == "秒出" and action["ai"] is False
        assert quotes == [{"conversation_id": harness.route["group_id"], "message_id": original["message_id"],
                           "text": action["text"]}]
    else:
        assert record["reason"] == "系统自动发送未开启" and not result["actions"] and not quotes


def test_doris_default_reader_preserves_native_directory_and_refreshes_members(deployment, monkeypatch):
    harness = ReplyHarness(deployment, monkeypatch)
    configure_doris(deployment, native_group_onboarding=True,
        alliance_onsale={"enabled": True, "refresh_seconds": 600, "db_file": None})
    route = {**harness.route, "group_id": "R:synthetic-native"}
    reader = Mock(return_value=members_reader(route))
    reader.group_directory.return_value = [{"route": route, "name": "Synthetic", "binding_revision": "client-proof"}]
    monkeypatch.setattr(wecom_members, "WeComMembers", Mock(return_value=reader))
    application = excel_reply_backend.create_app(deployment["file"], recognizer=harness.recognizer, start_worker=False)
    service = application.extensions["trade_service"]
    assert service.alliance_recall is not None and service.run.__self__._refresh_worker is None
    groups = service.group_whitelist.snapshot()
    assert groups["native"] and groups["available"]
    assert [(entry["route"], entry["active"]) for entry in groups["routes"]] == [(route, False)]
    assert service.posting.roster.reader(route) == members_reader(route)
    reader.assert_called_with(route, force_refresh=True)


def test_doris_operating_account_does_not_inherit_sample_merchant_or_quote_authority(deployment, monkeypatch, tmp_path):
    harness = ReplyHarness(deployment, monkeypatch)
    configure_doris(deployment, alliance_onsale={"enabled": True, "refresh_seconds": 600,
                                               "db_file": str(tmp_path / "alliance.sqlite3")})
    selected = configure_operating_scrm(deployment, tmp_path)["selection"]
    route = {"scope": harness.route["scope"], "account_id": selected["account_id"],
             "binding_id": selected["binding_id"], "group_id": "R:operating"}

    def post(endpoint, payload, timeout):
        assert payload["client"] == 2
        if payload["type"] == 11035:
            return {"data": {"user_id": selected["account_id"]}}
        assert payload["type"] == 11038
        return {"data": {**payload["data"], "has_more": False, "room_list": [{"conversation_id": route["group_id"]}]}}

    monkeypatch.setattr(wecom_members, "post_command", post)
    monkeypatch.setattr(wecom_members, "probe_live_clients", lambda *args, **kwargs: 2)
    application = excel_reply_backend.create_app(deployment["file"], recognizer=harness.recognizer, start_worker=False)
    service = application.extensions["trade_service"]
    assert service.test_purchase_quotes.endpoint.url == "http://127.0.0.1:18082"
    assert service.backend.route == harness.route and not service.backend._startup_memberships
    snapshot = service.group_whitelist.snapshot()
    assert [row["route"] for row in snapshot["routes"]] == [route]
    service.group_whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
        "selections": [{"route": route, "category": "test"}]}, "synthetic-admin")
    assert not service.group_whitelist.permit(harness.route)
    assert not service.test_purchase_quotes.configured
    merchant = service.backend.resolve_member("sender-original", route["group_id"])
    assert merchant["merchant_id"] == "native-merchant:R:operating:sender-original"
    assert not service.backend.resolve_member("sender-original", harness.route["group_id"])["approved"]
    harness.ordinary_send.assert_not_called()


@pytest.mark.parametrize("send_enabled,shortlink", [(True, False), (True, True), (False, True), (False, False)])
def test_native_directory_and_outbound_are_independent_of_shortlink_generation(
        deployment, monkeypatch, send_enabled, shortlink):
    harness = ReplyHarness(deployment, monkeypatch)
    configure_doris(deployment, send_enabled=send_enabled, native_group_onboarding=True,
        alliance_onsale={"enabled": True, "refresh_seconds": 600, "db_file": None},
        alliance_shortlink={"enabled": shortlink, "base_url": "https://example.invalid", "cookie": "offline",
                            "timeout_seconds": 5})
    directory = [{"route": harness.route, "name": "Synthetic directory", "binding_revision": "test"}]
    reader = Mock(group_directory=Mock(return_value=directory))
    monkeypatch.setattr(wecom_members, "WeComMembers", Mock(return_value=reader))
    app = excel_reply_backend.create_app(deployment["file"], recognizer=harness.recognizer, start_worker=False)
    service = app.extensions["trade_service"]
    assert reader.group_directory.called and service.group_whitelist.snapshot()["available"]
    assert service.group_whitelist.mode == ("production" if send_enabled or shortlink else "test")
    assert not service.sale_configuration.active_routes()
    assert isinstance(service.sale_announcements.outbound.channel, WeComExecChannel) is send_enabled
    assert service.group_replies.outbound.channel is None
    assert service.alliance_recall.live_since == service.posting.started_at
    if send_enabled and shortlink:
        assert service.alliance_recall.outbound is not service.sale_announcements.outbound
        assert isinstance(service.alliance_recall.outbound.channel, WeComExecChannel)
    else:
        assert not service.alliance_recall.live_transport and service.alliance_recall.outbound.channel is None


@pytest.mark.usefixtures("forbid_network")
def test_multigroup_cycle_quotes_payment_without_another_inbound_message(tmp_path):
    sales = Sales(tmp_path)
    event = sales.post("AbC9", sender="seller")
    order = {**ORDER, "order_pay_time": event["occurred_at"] + 480}
    resolved = ([SINGLE], [PHONE], [])
    lookup = reader(*resolved, [], *resolved, [order], *resolved, [order])
    sales.engine.reader = lookup
    runner = excel_reply_backend.MultigroupSupplyRunner(None, sales.service, SimpleNamespace(lock=RLock()),
                                                       Mock(), sales.clock() - 1, workers=2)
    with runner._executor:
        sales.clock.advance(31)
        assert runner.run()["processed"] == 1
        assert sales.data()["posts"][0]["commodity_id"] == "123"
        assert not sales.native.calls
        sales.clock.advance(509)
        assert runner.run()["processed"] == 0
    call, = sales.native.calls
    assert call["quote"]["message_id"] == event["message_id"] and call["operation"] == "native_quote"
    result = sales.service.sale_configuration.records({"route": sales.route})
    assert result["metrics"]["submitted_count"] == result["metrics"]["confirmed_count"] == 1
    assert result["records"][0]["elapsed_seconds"] == 480


@pytest.mark.usefixtures("forbid_network")
@pytest.mark.parametrize("alliance_enabled", [False, True])
def test_slow_sale_check_does_not_hold_up_group_processing_or_queue_multiple_polls(tmp_path, alliance_enabled):
    sales = Sales(tmp_path)
    stop, entered, release, rerun = Event(), Event(), Event(), Event()
    alliance = Mock() if alliance_enabled else None
    runner = excel_reply_backend.MultigroupSupplyRunner(None, sales.service, SimpleNamespace(lock=RLock()),
                                                       Mock(), sales.clock() - 1, stop_event=stop, workers=1,
                                                       alliance=alliance)

    def check():
        if entered.is_set():
            rerun.set()
        else:
            entered.set()
            release.wait(10)

    sales.engine.run = Mock(side_effect=check)
    runner.start_sale_worker(60)
    try:
        with runner._executor, runner._maintenance:
            for code in ("one", "two", "three"):
                sales.post(code)
                sales.clock.advance(31)
                if alliance_enabled:
                    assert runner.run()["processed"] == 0
                    job, = runner._running.values()
                    assert job.result(timeout=2)
                    alliance.schedule_due.assert_called_with()
                assert runner.run()["processed"] == 1
                assert entered.wait(2)
            assert sales.engine.run.call_count == 1
            release.set()
            assert rerun.wait(2)
    finally:
        release.set()
        stop.set()
        runner._sale_wake.set()
        runner._sale_worker.join(2)
    assert not runner._sale_worker.is_alive()
    assert sales.engine.run.call_count == 2


@pytest.mark.parametrize("doris,bridge,message", [
    ({**DORIS, "enabled": False}, BRIDGE, "Doris supply checks require"),
    ({**DORIS, "port": 0}, BRIDGE, "invalid Doris"),
    (DORIS, {"aes_key": "abcd"}, "invalid Doris"),
    (DORIS, None, "Doris supply checks require"),
    (None, BRIDGE, "Doris supply checks require"),
])
def test_incomplete_doris_settings_are_rejected(deployment, monkeypatch, doris, bridge, message):
    ReplyHarness(deployment, monkeypatch)
    configure_doris(deployment, send_enabled=True, doris=doris, supply_bridge=bridge)
    with pytest.raises(ValueError, match=message):
        main_backend.validate_config(deployment["file"])
    with pytest.raises(ValueError, match=message):
        excel_reply_backend.validate_config(deployment["file"])
