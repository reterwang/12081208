"""Offline coverage for the alliance collection short-link client."""

import json
import urllib.request

import pytest

from middle_platform.alliance_shortlink import AllianceShortlinkClient, _NoRedirect
from middle_platform.contracts import IntegrationUnavailable


CONFIG = {"base_url": "https://heromanage.example/system/api/hero/alliance",
          "cookie": "sso_uid=1; sso_code=2", "timeout_seconds": 15}


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self.payload = payload

    def getcode(self):
        return self.status

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def fake_transport(monkeypatch, responses):
    calls = {"handlers": [], "request": None}

    def build_opener(*handlers):
        calls["handlers"] = list(handlers)
        opener = type("Opener", (), {})()
        opener.open = lambda request, timeout=None: serve(request)
        return opener

    def serve(request):
        if not responses:
            raise AssertionError("unexpected extra shortlink call")
        calls["request"] = request
        return responses.pop(0)

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    return calls


def test_client_rejects_invalid_config():
    for broken in ({}, {"base_url": "", "cookie": "c", "timeout_seconds": 10},
                   {**CONFIG, "extra": True},
                   {**CONFIG, "timeout_seconds": "10"},
                   {**CONFIG, "timeout_seconds": 1}):
        with pytest.raises(ValueError):
            AllianceShortlinkClient(broken)


def test_post_disables_proxy_and_sends_cookie_json(monkeypatch):
    calls = fake_transport(monkeypatch, [FakeResponse(200, {"respCode": 0, "respData": {"ok": True}})])
    client = AllianceShortlinkClient(CONFIG)
    assert client._post("/collection/list", {"pageNo": 1}) == {"ok": True}
    handlers = calls["handlers"]
    proxy = next(handler for handler in handlers if isinstance(handler, urllib.request.ProxyHandler))
    assert proxy.proxies == {}
    assert any(isinstance(handler, _NoRedirect) for handler in handlers)
    request = calls["request"]
    assert request.get_method() == "POST"
    assert request.get_header("Cookie") == CONFIG["cookie"]
    assert json.loads(request.data.decode("utf-8")) == {"pageNo": 1}


def test_post_treats_redirect_as_expired_cookie(monkeypatch):
    fake_transport(monkeypatch, [FakeResponse(302, {"respCode": 0, "respData": None})])
    with pytest.raises(IntegrationUnavailable, match="过期"):
        AllianceShortlinkClient(CONFIG)._post("/collection/list", {})


def test_post_surfaces_business_error_message(monkeypatch):
    fake_transport(monkeypatch, [FakeResponse(200, {"respCode": 100, "errorMsg": "分享参数不合法"})])
    with pytest.raises(IntegrationUnavailable, match="分享参数不合法"):
        AllianceShortlinkClient(CONFIG)._post("/collection/save", {})


def test_collection_create_payload_shape_and_order(monkeypatch):
    calls = fake_transport(monkeypatch, [
        FakeResponse(200, {"respCode": 0, "respData": {"collectionId": "9", "version": "1",
                                                        "selectedItemCount": 2}})])
    client = AllianceShortlinkClient(CONFIG)
    result = client.collection_create("group-uuid", ["2002", "2001"], name="测试商品集")
    body = json.loads(calls["request"].data.decode("utf-8"))
    assert body["groupId"] == "group-uuid"
    assert body["name"] == "测试商品集"
    assert body["selection"] == {"itemIds": ["2002", "2001"]}
    assert body["validity"] == {"mode": "LONG_TERM"}
    assert isinstance(body["requestKey"], str) and len(body["requestKey"]) > 8
    assert result == {"collection_id": "9", "version": "1", "selected_item_count": 2}


def test_collection_create_defaults_long_term_validity_and_no_name(monkeypatch):
    calls = fake_transport(monkeypatch, [
        FakeResponse(200, {"respCode": 0, "respData": {"collectionId": "9", "version": "1"}})])
    client = AllianceShortlinkClient(CONFIG)
    client.collection_create("group-uuid", ["2001"])
    body = json.loads(calls["request"].data.decode("utf-8"))
    assert "name" not in body and body["validity"] == {"mode": "LONG_TERM"}


def test_collection_create_reuses_caller_request_key_on_retry(monkeypatch):
    calls = fake_transport(monkeypatch, [FakeResponse(200, {"respCode": 0, "respData": {"collectionId": 9}})] * 2)
    client = AllianceShortlinkClient(CONFIG)
    request_key = "85715fd8-f2a1-432f-825b-89fb8f387476"
    for attempt in range(2):
        client.collection_create("group-uuid", ["2001"], request_key=request_key)
        assert json.loads(calls["request"].data)["requestKey"] == request_key


def test_collection_link_returns_stripped_link(monkeypatch):
    fake_transport(monkeypatch, [
        FakeResponse(200, {"respCode": 0, "respData": {"link": " #小程序://侠客汇/CODE "}})])
    assert AllianceShortlinkClient(CONFIG).collection_link("9") == "#小程序://侠客汇/CODE"


@pytest.mark.parametrize("data", [{"link": None}, ["invalid"], "invalid"])
def test_collection_link_rejects_malformed_or_empty_link(monkeypatch, data):
    fake_transport(monkeypatch, [FakeResponse(200, {"respCode": 0, "respData": data})])
    with pytest.raises(IntegrationUnavailable):
        AllianceShortlinkClient(CONFIG).collection_link("9")
