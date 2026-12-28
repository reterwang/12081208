"""Offline coverage for the alliance collection short-link client."""

import json
import urllib.request
from types import SimpleNamespace

import pytest

import middle_platform.alliance_shortlink as shortlink
from middle_platform.alliance_shortlink import AllianceShortlinkClient, _NoRedirect
from middle_platform.contracts import IntegrationUnavailable


CONFIG = {"base_url": "https://heromanage.example/system/api/hero/alliance",
          "cookie": "sso_uid=1; sso_code=2", "timeout_seconds": 15}
PROFILE_DEBUG = ("[zzcli] profile 命中: hostname=heromanage.zhuanspirit.com, "
                 "path=/system/api/hero/alliance/collection/link, mode=auto\n")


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


def test_client_accepts_zzcli_profile_auth_without_cookie(monkeypatch):
    monkeypatch.setattr(shortlink.shutil, "which", lambda name: "zzcli.exe")
    client = AllianceShortlinkClient({"base_url": "https://heromanage.zhuanspirit.com/system/api/hero/alliance",
                                      "timeout_seconds": 15, "auth_mode": "zzcli"})
    assert client.auth_mode == "zzcli"
    assert client.cookie is None


def test_zzcli_auth_can_be_enabled_for_legacy_deployment_config(monkeypatch):
    monkeypatch.setenv("TRADE_ALLIANCE_SHORTLINK_AUTH_MODE", "zzcli")
    monkeypatch.setattr(shortlink.shutil, "which", lambda name: "zzcli.exe")
    client = AllianceShortlinkClient({**CONFIG, "base_url": shortlink.ZZCLI_API_BASE_URL})
    assert client.auth_mode == "zzcli"
    assert client.cookie is None


def test_zzcli_link_uses_persisted_bot_profile_and_stdin_body(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        if "--dry-run" in args:
            return SimpleNamespace(returncode=0,
                                   stdout="> cookie: sso_code=BOT_test-token; sso_uid=123; sso_company_code=0\n",
                                   stderr=PROFILE_DEBUG)
        return SimpleNamespace(returncode=0,
                               stdout=json.dumps({"respCode": 0, "respData": {"link": "#小程序://侠客汇/CODE"}}),
                               stderr="")

    monkeypatch.setattr(shortlink.shutil, "which", lambda name: "zzcli.exe")
    monkeypatch.setattr(shortlink.subprocess, "run", run)
    client = AllianceShortlinkClient({"base_url": shortlink.ZZCLI_API_BASE_URL,
                                      "timeout_seconds": 15, "auth_mode": "zzcli"})

    assert client.collection_link("9") == "#小程序://侠客汇/CODE"
    assert len(calls) == 2
    dry_run_args, dry_run_kwargs = calls[0]
    request_args, request_kwargs = calls[1]
    assert "--dry-run" in dry_run_args
    assert "-vv" in dry_run_args
    assert request_args[-3:] == ["alliance", "collection", "link"]
    assert request_kwargs["input"] == '{"collectionId": "9"}'
    assert "BOT_test-token" not in " ".join(request_args)
    assert "heromanage.zhuanspirit.com" in request_kwargs["env"]["NO_PROXY"]
    assert "@-" in request_args
    assert dry_run_kwargs["input"] == '{"collectionId": "profile-check"}'


def test_zzcli_environment_removes_pythonhome_but_preserves_pythonpath(monkeypatch):
    monkeypatch.setenv("PYTHONHOME", "C:/python312")
    monkeypatch.setenv("PYTHONPATH", "C:/workbench/source")
    monkeypatch.setattr(shortlink.shutil, "which", lambda name: "zzcli.exe")
    client = AllianceShortlinkClient({"base_url": shortlink.ZZCLI_API_BASE_URL,
                                      "timeout_seconds": 15, "auth_mode": "zzcli"})

    environment = client._zzcli_environment()

    assert "PYTHONHOME" not in environment
    assert environment["PYTHONPATH"] == "C:/workbench/source"


def test_zzcli_auth_rejects_missing_persisted_bot_token(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="> cookie: sso_code=ordinary-session; sso_uid=123\n",
                               stderr="[zzcli] browser 命中: hostname=heromanage.zhuanspirit.com\n")

    monkeypatch.setattr(shortlink.shutil, "which", lambda name: "zzcli.exe")
    monkeypatch.setattr(shortlink.subprocess, "run", run)
    client = AllianceShortlinkClient({"base_url": shortlink.ZZCLI_API_BASE_URL,
                                      "timeout_seconds": 15, "auth_mode": "zzcli"})

    with pytest.raises(IntegrationUnavailable, match="persistent BOT Token"):
        client.collection_link("9")
    assert len(calls) == 1
    assert "--dry-run" in calls[0]


def test_zzcli_auth_surfaces_sso_authorization_errors(monkeypatch):
    outputs = iter((
        SimpleNamespace(returncode=0, stdout="> cookie: sso_code=BOT_test-token; sso_uid=123\n",
                        stderr=PROFILE_DEBUG),
        SimpleNamespace(returncode=0,
                        stdout=json.dumps({"ssoErrorCode": "403", "ssoErrorMessage": "api not authorized"}),
                        stderr="")))
    monkeypatch.setattr(shortlink.shutil, "which", lambda name: "zzcli.exe")
    monkeypatch.setattr(shortlink.subprocess, "run", lambda *args, **kwargs: next(outputs))
    client = AllianceShortlinkClient({"base_url": shortlink.ZZCLI_API_BASE_URL,
                                      "timeout_seconds": 15, "auth_mode": "zzcli"})

    with pytest.raises(IntegrationUnavailable, match="api not authorized"):
        client.collection_link("9")


def test_zzcli_transport_preserves_create_and_list_payloads(monkeypatch):
    calls = []
    responses = iter((
        SimpleNamespace(returncode=0, stdout="> cookie: sso_code=BOT_test-token; sso_uid=123\n",
                        stderr=PROFILE_DEBUG),
        SimpleNamespace(returncode=0,
                        stdout=json.dumps({"respCode": 0, "respData": {"collectionId": "9",
                                                                         "selectedItemCount": 1}}),
                        stderr=""),
        SimpleNamespace(returncode=0, stdout=json.dumps({"respCode": 0,
                                                          "respData": {"total": "1", "rows": []}}), stderr="")))

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return next(responses)

    monkeypatch.setattr(shortlink.shutil, "which", lambda name: "zzcli.exe")
    monkeypatch.setattr(shortlink.subprocess, "run", run)
    client = AllianceShortlinkClient({"base_url": shortlink.ZZCLI_API_BASE_URL,
                                      "timeout_seconds": 15, "auth_mode": "zzcli"})
    request_key = "85715fd8-f2a1-432f-825b-89fb8f387476"

    created = client.collection_create("group-uuid", ["2001"], request_key=request_key)
    listed = client._post("/collection/list", {"pageNo": 1, "pageSize": 10})

    assert created == {"collection_id": "9", "version": "", "selected_item_count": 1}
    assert listed == {"total": "1", "rows": []}
    assert calls[1][0][-3:] == ["alliance", "collection", "save"]
    assert json.loads(calls[1][1]["input"])["requestKey"] == request_key
    assert calls[2][0][-3:] == ["alliance", "collection", "list"]
    assert json.loads(calls[2][1]["input"]) == {"pageNo": 1, "pageSize": 10}


def test_zzcli_config_declares_only_the_supported_collection_endpoints():
    config = json.loads(shortlink.ZZCLI_CONFIG_PATH.read_text(encoding="utf-8"))
    commands = config["commands"]["alliance"]["children"]["collection"]["children"]
    assert set(commands) == {"list", "save", "link"}
    assert {command["http_request_metadata"]["method"] for command in commands.values()} == {"POST"}
    assert {command["http_request_metadata"]["path"] for command in commands.values()} == {
        "/system/api/hero/alliance/collection/list",
        "/system/api/hero/alliance/collection/save",
        "/system/api/hero/alliance/collection/link",
    }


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


def test_post_surfaces_sso_authorization_error(monkeypatch):
    fake_transport(monkeypatch, [FakeResponse(403, {"ssoErrorCode": "403",
                                                      "ssoErrorMessage": "api not authorized"})])
    with pytest.raises(IntegrationUnavailable, match="api not authorized"):
        AllianceShortlinkClient(CONFIG)._post("/collection/link", {"collectionId": "9"})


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
