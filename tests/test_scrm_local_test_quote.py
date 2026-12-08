import io
import json
from urllib.error import HTTPError

import pytest

from tests.test_scrm_trade_inbox import LOCAL_FETCH, LOCAL_HOST, local_request
from tests.test_wecom_test_purchase_quote import ORIGIN, OTHER, TOKEN, QuoteHarness
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, CLIENT, GROUP, wecom_workbench


MACHINE_HEADERS = (LOCAL_HOST, ("Authorization", "Bearer " + TOKEN))


@pytest.fixture
def local_quote(tmp_path, wecom_workbench):
    case, patch = wecom_workbench
    quote = QuoteHarness(case, patch, tmp_path)
    scrm = quote.scrm
    patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    patch.setenv("SCRM_TRADE_INBOX_LOCAL_READ_ONLY", "1")
    patch.setenv("SCRM_TRADE_INBOX_LOCAL_TEST_QUOTE", "1")
    patch.setenv("SCRM_MANAGED_INSTANCE", "1")
    patch.setitem(scrm.CONFIG, "listen_port", 18082)
    state = json.loads(quote.client_state.read_text(encoding="utf-8"))
    quote.client_state = scrm.BASE_DIR / "state" / "runtime-client.json"
    quote.client_state.parent.mkdir()
    quote.client_state.write_text(json.dumps(state), encoding="utf-8")
    patch.setenv("SCRM_CLIENT_STATE_FILE", str(quote.client_state))
    callback_url = "http://127.0.0.1:18079/wecom"
    patch.setenv("CALLBACK_URL", callback_url)
    endpoint = scrm.CONFIG["wecom_api"]
    manifest = {"base_dir": str(scrm.BASE_DIR), "db_path": str(scrm.DB_PATH), "listen_host": "127.0.0.1",
                "listen_port": 18082, "wecom_api": endpoint, "callback_url": callback_url, "binding_id": BINDING}
    (scrm.BASE_DIR / "instance-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (scrm.BASE_DIR / "shared-v0.json").write_text(
        json.dumps({"endpoint": endpoint, "weling_user_id": ACCOUNT}), encoding="utf-8")
    scrm.CONFIG_PATH.write_text(json.dumps(scrm.CONFIG), encoding="utf-8")
    patch.setattr(scrm.AUTH_CONTROLLER, "enabled", False)
    patch.setattr(scrm.AUTH_CONTROLLER, "browser_authorized", case.forbidden)
    for operation in ("probe_client", "fetch_message_media", "weiling_exec_command", "schedule_message_image_persist"):
        patch.setattr(scrm, operation, case.forbidden)
    upstream = case.open_upstream

    def open_local(request, timeout=None):
        if request.full_url != ORIGIN + scrm.WECOM_TEST_QUOTE_PATH:
            return upstream(request, timeout)
        body = json.loads(request.data)
        quote.requests.append(body)
        status, response, _ = local_request(scrm, scrm.WECOM_TEST_QUOTE_PATH, MACHINE_HEADERS,
                                           method="POST", payload=body)
        if status != 200:
            raise HTTPError(request.full_url, status, "fixture rejection", {}, io.BytesIO(response))
        return io.BytesIO(response)

    patch.setattr(case, "open_upstream", open_local)
    patch.setattr(case, "submit", lambda payload: local_request(
        scrm, "/wecom", (LOCAL_HOST,), method="POST", payload=payload)[:2])
    scrm.validate_trade_inbox_local_instance()
    return quote


@pytest.fixture
def quote_body(local_quote):
    local_quote.write_inventory(available=False)
    event_id = local_quote.buy()
    local_quote.patch.setattr(local_quote.service.test_purchase_quotes, "run", lambda: None)
    local_quote.run(300)
    body, reason = local_quote.service.test_purchase_quotes._prepare(local_quote.decision(event_id))
    assert reason is None
    return body


def send_local(quote, body, *, headers=MACHINE_HEADERS, peer="127.0.0.1", path=None):
    return local_request(quote.scrm, path or quote.scrm.WECOM_TEST_QUOTE_PATH, headers,
                         method="POST", payload=body, peer=peer)


@pytest.fixture
def direct_profile(local_quote):
    quote = local_quote
    profile = {"code": 200, "data": {"user_id": ACCOUNT}, "msg": "ok", "time": 1}

    def connection(host, port, *, timeout):
        vendor = quote.vendor_connection(host, port, timeout=timeout)
        original_request = vendor.request.side_effect

        def request(method, path, body, headers):
            original_request(method, path, body, headers)
            if json.loads(body)["type"] == 11035:
                response = io.BytesIO(json.dumps(profile).encode("utf-8"))
                response.status = 200
                vendor.getresponse.return_value = response

        vendor.request.side_effect = request
        return vendor

    quote.patch.setitem(quote.scrm.wecom_test_quote_command.__globals__, "HTTPConnection", connection)
    return quote, profile


@pytest.mark.parametrize("code", [200, "200"])
def test_local_quote_accepts_direct_profile_success_without_type_or_client(direct_profile, quote_body, code):
    quote, profile = direct_profile
    profile["code"] = code
    status, response, _ = send_local(quote, quote_body)
    receipt = json.loads(response)
    assert status == 200 and receipt["state"] == "submitted" and receipt["proof_level"] == "submission"
    assert receipt["receiver_visible"] is False and receipt["quoted_message_id"] == quote_body["message_id"]
    assert quote.commands == [
        {"type": 11035, "data": {}, "client": CLIENT, "getData": True},
        {"type": 11068, "client": CLIENT, "data": {"conversation_id": GROUP,
            "message_id": quote_body["message_id"], "text": quote_body["text"]}},
        {"type": 11069, "client": CLIENT, "data": {"conversation_id": GROUP,
            "content": "请查看上面的回复。", "at_list": [quote_body["sender_id"]]}},
    ]
    quote.case.forbidden.assert_not_called()


@pytest.mark.parametrize("problem", ["missing_code", "zero_code", "string_zero_code", "true_code", "false_code",
    "float_code", "bad_code", "null_type", "wrong_type", "wrong_client", "wrong_account",
    "conflicting_account", "error", "nested_failure"])
def test_local_quote_rejects_unverified_direct_profiles_without_native_quote(direct_profile, quote_body, problem):
    quote, profile = direct_profile
    if problem == "missing_code":
        profile.pop("code")
    elif problem in ("zero_code", "string_zero_code", "true_code", "false_code", "float_code", "bad_code"):
        profile["code"] = {"zero_code": 0, "string_zero_code": "0", "true_code": True, "false_code": False,
            "float_code": 200.0, "bad_code": 500}[problem]
    elif problem == "null_type":
        profile["type"] = None
    elif problem == "wrong_type":
        profile["type"] = 11068
    elif problem == "wrong_client":
        profile["client"] = CLIENT + 1
    elif problem == "wrong_account":
        profile["data"]["user_id"] = "different-account"
    elif problem == "conflicting_account":
        profile["data"]["userId"] = "different-account"
    elif problem == "error":
        profile["error"] = "synthetic-error"
    else:
        profile["data"]["success"] = False
    status, response, _ = send_local(quote, quote_body)
    receipt = json.loads(response)
    assert status == 200 and receipt["state"] == "blocked" and receipt["proof_level"] == "none"
    assert receipt["reason"] == "wecom_test_quote_profile_unverified" and receipt["receiver_visible"] is False
    assert quote.commands == [{"type": 11035, "data": {}, "client": CLIENT, "getData": True}]
    profile.clear()
    profile.update({"code": 200, "data": {"user_id": ACCOUNT}})
    duplicate_status, duplicate_response, _ = send_local(quote, quote_body)
    assert duplicate_status == 200 and json.loads(duplicate_response) == receipt
    assert quote.commands == [{"type": 11035, "data": {}, "client": CLIENT, "getData": True}]
    quote.case.forbidden.assert_not_called()


def test_local_quote_requires_explicit_machine_mode_and_preserves_native_quote_checks(local_quote):
    quote = local_quote
    quote.write_inventory()
    quote.offer()
    event_id = quote.buy()
    quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
    quote.run(300)
    reply = quote.review(event_id)
    assert reply["state"] == "matched" and reply["test_quote_reply"]["status"] == "submitted"
    assert quote.commands == [
        {"type": 11035, "data": {}, "client": CLIENT, "getData": True},
        {"type": 11068, "client": CLIENT, "data": {"conversation_id": GROUP, "message_id": "820001",
                                                   "text": reply["reply_preview"]["text"]}},
        {"type": 11069, "client": CLIENT, "data": {"conversation_id": GROUP,
            "content": "请查看上面的回复。", "at_list": ["fixture-buyer"]}},
    ]
    request, = quote.requests
    assert json.loads(send_local(quote, request)[1])["state"] == "submitted"
    assert send_local(quote, {**request, "text": request["text"] + "changed"})[0] == 409
    assert len(quote.commands) == 3
    quote.case.forbidden.assert_not_called()


@pytest.mark.parametrize("headers,peer", [
    ((LOCAL_HOST,), "127.0.0.1"),
    ((LOCAL_HOST, ("Authorization", "Bearer wrong-key")), "127.0.0.1"),
    (MACHINE_HEADERS, "192.0.2.1"),
    (MACHINE_HEADERS, "::1"),
    ((MACHINE_HEADERS[1], ("Host", "localhost:18082")), "127.0.0.1"),
    ((*MACHINE_HEADERS, LOCAL_HOST), "127.0.0.1"),
    ((*MACHINE_HEADERS, MACHINE_HEADERS[1]), "127.0.0.1"),
    ((*MACHINE_HEADERS, ("Content-Length", "2")), "127.0.0.1"),
    ((*MACHINE_HEADERS, ("Transfer-Encoding", "chunked")), "127.0.0.1"),
    ((*MACHINE_HEADERS, ("Origin", ORIGIN)), "127.0.0.1"),
    ((*MACHINE_HEADERS, ("Origin", "http://cross-site.invalid")), "127.0.0.1"),
    ((*MACHINE_HEADERS, ("Referer", ORIGIN + "/")), "127.0.0.1"),
    ((*MACHINE_HEADERS, LOCAL_FETCH), "127.0.0.1"),
    ((*MACHINE_HEADERS, ("Sec-Fetch-Mode", "cors")), "127.0.0.1"),
    ((*MACHINE_HEADERS, ("X-Forwarded-For", "127.0.0.1")), "127.0.0.1"),
])
def test_local_quote_rejects_browser_ambiguous_headers_and_nonloopback(local_quote, quote_body, headers, peer):
    assert send_local(local_quote, quote_body, headers=headers, peer=peer)[0] in {401, 403}
    assert local_quote.commands == [] and local_quote.case.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("path", [
    "/v1/channel/wecom-test-purchase-quote?other=1",
    "http://127.0.0.1:18082/v1/channel/wecom-test-purchase-quote",
    "//127.0.0.1:18082/v1/channel/wecom-test-purchase-quote",
    "/v1/channel/send", "/api/trade-inbox/reply", "/api/trade-inbox/read", "/api/config", "/api/auth/login",
])
def test_local_quote_only_allows_the_exact_machine_endpoint(local_quote, quote_body, path):
    assert send_local(local_quote, quote_body, path=path)[0] == 403
    assert local_quote.commands == [] and local_quote.case.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("changes", [
    {"conversation_id": OTHER}, {"message_id": "unverified-source"}, {"sender_id": ACCOUNT},
    {"account_id": "wrong-account"}, {"binding_id": "wrong-binding"},
])
def test_local_quote_keeps_original_source_and_route_gates(local_quote, quote_body, changes):
    assert send_local(local_quote, {**quote_body, **changes})[0] == 403
    assert local_quote.commands == [] and local_quote.case.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("problem", ["missing", "relative", "reused", "source_key", "invalid_ascii"])
def test_local_quote_requires_an_independent_absolute_machine_key(local_quote, quote_body, problem):
    quote = local_quote
    if problem == "missing":
        quote.patch.delenv("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE")
    elif problem == "relative":
        quote.patch.setenv("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE", "relative-machine.key")
    elif problem == "reused":
        quote.patch.setenv("MIDDLE_PLATFORM_EXECUTOR_KEY", TOKEN)
    elif problem == "source_key":
        quote.patch.setenv("MIDDLE_PLATFORM_API_KEY", TOKEN)
    else:
        quote.key.write_bytes(b"\xff" * 64)
    with pytest.raises(ValueError, match="机器密钥"):
        quote.scrm.validate_trade_inbox_local_instance()
    assert send_local(quote, quote_body)[0] == 401
    assert quote.commands == []


@pytest.mark.parametrize("problem", ["unmanaged", "manifest", "group", "evidence", "executor", "reminders", "callback"])
def test_local_quote_revalidates_managed_identity_and_isolation_each_time(local_quote, quote_body, problem):
    quote = local_quote
    if problem == "unmanaged":
        quote.patch.delenv("SCRM_MANAGED_INSTANCE")
    elif problem == "manifest":
        (quote.scrm.BASE_DIR / "instance-manifest.json").write_text("{}", encoding="utf-8")
    elif problem == "group":
        quote.patch.setenv("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP", OTHER)
    elif problem == "evidence":
        quote.patch.setitem(quote.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED", False)
    elif problem == "executor":
        quote.patch.setitem(quote.scrm.CONFIG, "MIDDLE_PLATFORM_EXECUTOR_ENABLED", True)
    elif problem == "reminders":
        quote.patch.setitem(quote.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_POSTING_REMINDERS_ENABLED", True)
    else:
        quote.patch.setenv("CALLBACK_URL", "http://127.0.0.1:18078/wecom")
    with pytest.raises(ValueError):
        quote.scrm.validate_trade_inbox_local_instance()
    assert send_local(quote, quote_body)[0] in {403, 503}
    assert quote.commands == [] and quote.case.rows("middle_platform_outbound") == []


def test_local_quote_rechecks_original_instance_before_native_quote_submission(local_quote, quote_body):
    quote = local_quote

    def change_binding(command):
        if command["type"] == 11035:
            quote.update_client(binding_id="changed-binding")

    quote.on_response = change_binding
    status, response, _ = send_local(quote, quote_body)
    receipt = json.loads(response)
    assert status == 200 and receipt["state"] == "blocked" and receipt["reason"] == "lease_expired"
    assert [command["type"] for command in quote.commands] == [11035]


def test_old_local_read_only_mode_still_rejects_quotes_even_with_a_device_lease(local_quote, quote_body):
    quote = local_quote
    quote.patch.delenv("SCRM_TRADE_INBOX_LOCAL_TEST_QUOTE")
    quote.patch.setattr(quote.scrm.AUTH_CONTROLLER, "enabled", True)
    assert send_local(quote, quote_body)[0] == 403
    assert quote.scrm.wecom_test_quote_executor().lease_authorized() is False
    with pytest.raises(ValueError, match="外发执行器"):
        quote.scrm.validate_trade_inbox_local_instance()
    assert quote.commands == []


def test_local_quote_keeps_inbox_ui_read_only_without_login(local_quote):
    scrm = local_quote.scrm
    status, page, headers = local_request(scrm, "/", (LOCAL_HOST, ("Sec-Fetch-Site", "none")))
    assert status == 200 and b'data-local-read-only="true"' in page and "Set-Cookie" not in headers
    assert json.loads(local_request(scrm, "/api/trade-inbox")[1])["wecom"]["can_send"] is False
    assert local_request(scrm, "/login", (LOCAL_HOST, LOCAL_FETCH))[0] == 404
    local_quote.case.forbidden.assert_not_called()


@pytest.mark.parametrize("read_only,quote_mode,valid", [
    (None, None, True), ("0", "0", True), ("1", None, True), ("1", "0", True), ("1", "1", True),
    (None, "1", False), ("0", "1", False), ("true", "1", False), ("1", "true", False), ("1", "", False),
])
def test_local_quote_startup_options_are_explicit(local_quote, read_only, quote_mode, valid):
    for option, value in (("SCRM_TRADE_INBOX_LOCAL_READ_ONLY", read_only),
                          ("SCRM_TRADE_INBOX_LOCAL_TEST_QUOTE", quote_mode)):
        if value is None:
            local_quote.patch.delenv(option)
        else:
            local_quote.patch.setenv(option, value)
    if valid:
        local_quote.scrm.validate_trade_inbox_local_options()
    else:
        with pytest.raises(ValueError):
            local_quote.scrm.validate_trade_inbox_local_options()
