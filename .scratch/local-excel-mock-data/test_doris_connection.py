"""Offline deployment compatibility for the Doris supply-check branch."""

import json
from pathlib import Path

import pytest

import excel_reply_backend
from test_main_backend import deployment, write_json
from test_local_reply_backend import ReplyHarness


DORIS = {"enabled": True, "host": "10.40.87.153", "port": 9030, "user": "chx_xh",
         "password": "offline-password", "database": "chx_doris_db_global"}
BRIDGE = {"aes_key": "00" * 16}


def members_reader(route):
    return {"route": route, "members": []}


def test_doris_deployment_config_validates_and_builds_without_any_connection(deployment, monkeypatch):
    harness = ReplyHarness(deployment, monkeypatch)
    config = json.loads(Path(deployment["file"]).read_text(encoding="utf-8-sig"))
    config.update({"doris": DORIS, "supply_bridge": BRIDGE})
    write_json(Path(deployment["file"]), config)
    checked, inventory, doris = excel_reply_backend.validate_config(deployment["file"])
    assert doris["enabled"] is True and inventory is None
    assert doris["conn"] == {field: DORIS[field] for field in ("host", "port", "user", "password", "database")}
    application = excel_reply_backend.create_app(deployment["file"], members_reader=harness.read_members,
                                                 recognizer=harness.recognizer, start_worker=False)
    source = application.extensions["local_doris_source"]
    assert source["enabled"] is True and source["inventory_source"] == "doris_alliance"
    service = application.extensions["trade_service"]
    assert service.recognizer.direct_seller_supply is False
    assert callable(getattr(service.backend, "supply_check", None))
    assert service.group_product_posts.test_route is None
    health = application.test_client().get("/healthz").json
    assert health["local_doris_source"]["match_from"] == "bridged_merchant_uid"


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
