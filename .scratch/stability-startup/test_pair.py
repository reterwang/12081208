import json
import os
import urllib.request

import pytest

from middle_platform.wecom_group_whitelist import WeComGroupWhitelist
from tests.test_wecom_workbench_ingress import (
    ACCOUNT, BINDING, BUYER, GROUP, _LocalResponse, callback, wecom_workbench,
)


@pytest.mark.skipif(not os.environ.get("Q13_WECOM_SCRM_SOURCE_DIR"), reason="requires paired SCRM source checkout")
@pytest.mark.parametrize("outcome", ["fresh", "timeout", "unavailable", "revoked", "restart"])
def test_real_adapters_offline_handoff(wecom_workbench, outcome):
    case, patch = wecom_workbench
    case.scrm.CONFIG.update(MIDDLE_PLATFORM_WECOM_NATIVE_ONBOARDING=True,
        MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous", MIDDLE_PLATFORM_WECOM_SENDER="",
        MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="", MIDDLE_PLATFORM_WECOM_GROUP="")
    patch.setenv("SCRM_MANAGED_INSTANCE", "1")
    case.scrm.middle_platform_bridge().validate_native_runtime()
    patch.setattr(case.scrm, "schedule_message_image_persist", lambda *args, **kwargs: None)
    service = case.trade.service
    route = {"scope": service.store.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    rows = [{"route": route, "name": "Fixture", "binding_revision": "binding", "identity_revision": "account"}]
    directory = WeComGroupWhitelist(service.store, service.clock, mode="test", reader=lambda: rows, native=True)
    service.group_whitelist = directory
    service.native_started_at = case.start
    service.posting.roster.reader = lambda group: {"route": group, "binding_revision": "binding",
        "identity_revision": "account", "members": [{"member_id": BUYER, "membership_id": "joined",
        "nickname": "fixture", "current": True, "verified": True, "joined_at": case.start - 1}]}
    snapshot = directory.snapshot()
    directory.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
                    "selections": [{"route": route, "category": "test"}]}, "operator")
    case.trade.clock.advance(2)
    sent = []
    probes = []

    def upstream(_opener, request, timeout):
        payload = json.loads(request.data)
        if payload["type"] == "scrm.onboarding.v1":
            assert "content" not in payload
            probes.append(timeout)
            if outcome not in ("fresh", "unavailable") and len(probes) <= 2:
                raise TimeoutError
        if payload["type"] == "wechat.message":
            sent.append(payload)
        response = case.trade.application.test_client().post("/api/events", data=request.data,
                                                             headers=dict(request.header_items()))
        assert response.status_code in (200, 202)
        return _LocalResponse(response)

    patch.setattr(urllib.request.OpenerDirector, "open", upstream)
    assert case.scrm.middle_platform_bridge().native_handoff_ready()
    assert not case.rows("middle_platform_source_outbox")
    if outcome == "unavailable":
        directory.reader = lambda: None
    event = callback("paired-source", int(case.trade.clock()))
    event["data"]["at_list"] = [{"user_id": ACCOUNT}]
    assert case.submit(event) == (200, b"ok")
    record, = case.rows("middle_platform_source_outbox")
    assert bool(json.loads(record["payload_json"]).get("_native_onboarding_pending")) == (outcome != "fresh")
    directory.reader = lambda: rows
    if outcome == "revoked":
        rows.clear()
    if outcome == "restart":
        patch.setattr(case.scrm, "NATIVE_HANDOFF_LINK", case.scrm.NativeHandoffLink())
    assert case.deliver_once()
    assert case.submit(event) == (200, b"ok")
    assert not case.deliver_once()
    assert len(case.rows("messages")) == len(case.rows("middle_platform_source_outbox")) == 1
    if outcome == "revoked":
        assert not sent and not service.store.event_record(record["event_id"])
        assert case.rows("middle_platform_source_outbox")[0]["status"] == "ignored"
    else:
        delivered, = sent
        assert delivered["content"]["mentions"] == [{"user_id": ACCOUNT, "nickname": ""}]
        receipt = service.store.event_record(record["event_id"])["result"]
        if outcome == "restart":
            assert delivered["delivery_mode"] == "recovery" and receipt["ignored"] == "wecom_group_not_active"
        else:
            assert "delivery_mode" not in delivered and receipt["batch_id"]
    case.legacy.assert_not_called()
    case.legacy_needs.assert_not_called()
