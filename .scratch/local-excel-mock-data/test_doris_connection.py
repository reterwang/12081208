"""Offline deployment compatibility for the Doris supply-check branch."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import excel_reply_backend
from test_main_backend import deployment, write_json
from test_local_reply_backend import ReplyHarness


DORIS = {"enabled": True, "host": "10.40.87.153", "port": 9030, "user": "chx_xh",
         "password": "offline-password", "database": "chx_doris_db_global"}
BRIDGE = {"aes_key": "00" * 16}


def members_reader(route):
    return {"route": route, "members": []}


@pytest.mark.parametrize("alliance_enabled", [False, True])
def test_doris_deployment_config_validates_and_builds_without_any_connection(deployment, monkeypatch, alliance_enabled):
    harness = ReplyHarness(deployment, monkeypatch)
    config = json.loads(Path(deployment["file"]).read_text(encoding="utf-8-sig"))
    config.update({"doris": DORIS, "supply_bridge": BRIDGE})
    if alliance_enabled:
        config["alliance_onsale"] = {"enabled": True, "refresh_seconds": 600,
                                     "db_file": str(Path(deployment["file"]).with_name("alliance.sqlite3"))}
    monkeypatch.setattr(excel_reply_backend.AllianceOnsalePool, "refresh", lambda self: pytest.fail("unexpected refresh"))
    write_json(Path(deployment["file"]), config)
    checked, inventory, doris = excel_reply_backend.validate_config(deployment["file"])
    assert doris["enabled"] is True and inventory is None
    assert doris["conn"] == {field: DORIS[field] for field in ("host", "port", "user", "password", "database")}
    application = excel_reply_backend.create_app(deployment["file"], members_reader=harness.read_members,
                                                 recognizer=harness.recognizer, start_worker=False)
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
    health = application.test_client().get("/healthz").json
    assert health["local_doris_source"]["match_from"] == "bridged_merchant_uid"
    assert health["local_doris_source"]["recheck_before_reply"] is alliance_enabled
    if alliance_enabled:
        assert health["alliance_onsale"]["pool"]["pending_refresh"] is True
        states = [{"available": True, "pending_refresh": False, "total_rows": 3},
                  {"available": False, "pending_refresh": False, "last_error": "offline"}]
        monkeypatch.setattr(runner.alliance.pool, "status", Mock(side_effect=states))
        for state in states:
            assert application.test_client().get("/healthz").json["alliance_onsale"]["pool"] == state
    else:
        assert health["alliance_onsale"] == {"enabled": False}


def test_doris_default_reader_preserves_native_directory_and_refreshes_members(deployment, monkeypatch):
    harness = ReplyHarness(deployment, monkeypatch)
    filename = Path(deployment["file"])
    write_json(filename, {**deployment["config"], "doris": DORIS, "supply_bridge": BRIDGE,
        "native_group_onboarding": True, "alliance_onsale": {"enabled": True, "refresh_seconds": 600,
            "db_file": str(filename.with_name("alliance.sqlite3"))}})
    route = {**harness.route, "group_id": "R:synthetic-native"}
    reader = Mock(return_value=members_reader(route))
    reader.group_directory.return_value = [{"route": route, "name": "Synthetic", "binding_revision": "client-proof"}]
    monkeypatch.setattr("wecom_members.WeComMembers", Mock(return_value=reader))
    application = excel_reply_backend.create_app(deployment["file"], recognizer=harness.recognizer, start_worker=False)
    service = application.extensions["trade_service"]
    assert service.alliance_recall is not None and service.run.__self__._refresh_worker is None
    groups = service.group_whitelist.snapshot()
    assert groups["native"] and groups["available"]
    assert [(entry["route"], entry["active"]) for entry in groups["routes"]] == [(route, False)]
    assert service.posting.roster.reader(route) == members_reader(route)
    reader.assert_called_with(route, force_refresh=True)


@pytest.mark.parametrize("doris,bridge,message", [
    ({"enabled": False, "host": "10.40.87.153", "port": 9030, "user": "chx_xh",
      "password": "offline-password", "database": "chx_doris_db_global"}, BRIDGE, "Doris supply checks require"),
        (DORIS, {"aes_key": "abcd"}, "invalid Doris"),
    (DORIS, None, "Doris supply checks require"),
    (None, BRIDGE, "Doris supply checks require"),
])
def test_incomplete_doris_settings_are_rejected(deployment, monkeypatch, doris, bridge, message):
    ReplyHarness(deployment, monkeypatch)
    config = json.loads(Path(deployment["file"]).read_text(encoding="utf-8-sig"))
    config.update({"doris": doris, "supply_bridge": bridge})
    write_json(Path(deployment["file"]), config)
    with pytest.raises(ValueError, match=message):
        excel_reply_backend.validate_config(deployment["file"])
