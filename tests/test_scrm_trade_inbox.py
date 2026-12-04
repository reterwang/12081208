import base64
import io
import json
from contextlib import closing
from email.message import Message
from http.client import BadStatusLine
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from unittest.mock import Mock

import pytest

from tests.test_wecom_workbench_ingress import ACCOUNT, BUYER, CLIENT, GROUP, callback, post_callback, wecom_workbench


COOKIE = "scrm_session=fixture-operator"
IMG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==")


@pytest.fixture
def inbox(wecom_workbench):
    case, patch = wecom_workbench
    scrm = case.scrm
    patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    patch.setitem(scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_INGRESS_MODE", "continuous")
    patch.setitem(scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_SENDER", "")
    patch.setitem(scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT", "")
    patch.setitem(scrm.CONFIG, "MIDDLE_PLATFORM_WORKBENCH_URL", "https://fixture-workbench.invalid")
    patch.setattr(scrm.AUTH_CONTROLLER, "enabled", True)
    patch.setattr(scrm.AUTH_CONTROLLER, "browser_authorized", lambda cookie: cookie == COOKIE)
    patch.setattr(scrm.AUTH_CONTROLLER, "_user", lambda: {"username": "fixture-operator"})
    patch.setattr(scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: True)
    probe = Mock(return_value={"user_id": ACCOUNT, "client_id": str(CLIENT)})
    patch.setattr(scrm, "probe_client", probe)
    scrm.ensure_database()
    return case, patch, probe


def get(scrm, path, *, authenticated=True):
    handler = scrm.CallbackHandler.__new__(scrm.CallbackHandler)
    handler.path = path
    handler.headers = {"Cookie": COOKIE} if authenticated else {}
    handler.command = "GET"
    handler.wfile = io.BytesIO()
    handler.send_response = Mock()
    handler.send_header = Mock()
    handler.end_headers = Mock()
    handler.do_GET()
    return handler.send_response.call_args.args[0], handler.wfile.getvalue()


def listing(scrm, **parameters):
    return get(scrm, "/api/trade-inbox/messages?" + urlencode({"group": GROUP, **parameters}))


def post(scrm, operation, body, **headers):
    if operation == "reply" and "draft_scope" not in body:
        index = json.loads(get(scrm, "/api/trade-inbox")[1])
        body = {**body, "draft_scope": index.get("draft_scope")}
    return post_callback(scrm, body, path="/api/trade-inbox/" + operation, headers={"Cookie": COOKIE, **headers})


LOCAL_HOST = ("Host", "127.0.0.1:18082")
LOCAL_FETCH = ("Sec-Fetch-Site", "same-origin")


def local_request(scrm, path, headers=(LOCAL_HOST, LOCAL_FETCH), *, method="GET", payload=None, peer="127.0.0.1"):
    handler = scrm.CallbackHandler.__new__(scrm.CallbackHandler)
    handler.server = SimpleNamespace(server_address=("127.0.0.1", 18082))
    handler.client_address = (peer, 10123)
    handler.command = method
    handler.request_version = "HTTP/1.1"
    handler.requestline = f"{method} {path} {handler.request_version}"
    handler.path = path
    handler.headers = Message()
    for name, value in headers:
        handler.headers[name] = value
    body = json.dumps(payload).encode() if payload is not None else b""
    if body:
        handler.headers["Content-Length"] = str(len(body))
        handler.headers["Content-Type"] = "application/json"
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler.send_response = Mock()
    handler.send_header = Mock()
    handler._headers_buffer = []
    getattr(handler, f"do_{method}")()
    handler.send_response.assert_called_once()
    return handler.send_response.call_args.args[0], handler.wfile.getvalue().removeprefix(b"\r\n"), dict(
        call.args for call in handler.send_header.call_args_list)


@pytest.fixture
def local_inbox(inbox):
    case, patch, _ = inbox
    scrm = case.scrm
    patch.setenv("SCRM_TRADE_INBOX_LOCAL_READ_ONLY", "1")
    patch.setattr(scrm.AUTH_CONTROLLER, "browser_authorized", case.forbidden)
    for operation in ("probe_client", "fetch_message_media", "weiling_exec_command", "schedule_message_image_persist"):
        patch.setattr(scrm, operation, case.forbidden)
    return case, patch


def test_local_inbox_opens_without_identity_and_reads_only_its_group(local_inbox):
    case, _ = local_inbox
    scrm = case.scrm
    status, page, headers = local_request(scrm, "/", (LOCAL_HOST, ("Sec-Fetch-Site", "none"),
                                                    ("Sec-Fetch-Dest", "document")))
    assert status == 200 and b'data-local-read-only="true"' in page
    assert "Set-Cookie" not in headers and headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert local_request(scrm, "/trade-inbox/assets/inbox.js")[0] == 200
    assert json.loads(local_request(scrm, "/api/trade-inbox")[1])["wecom"]["can_send"] is False
    for path in ("/login", "/api/auth/status", "/api/config", "/trade-inbox/settings"):
        assert local_request(scrm, path)[0] == 404
    event = callback("local-inbox-message", case.start + 1)
    assert local_request(scrm, "/wecom", (LOCAL_HOST,), method="POST", payload=event)[:2] == (200, b"ok")
    query = urlencode({"group": GROUP})
    assert json.loads(local_request(scrm, f"/api/trade-inbox/messages?{query}")[1])["messages"][0]["id"] == "local-inbox-message"
    assert local_request(scrm, "/api/trade-inbox/messages?group=R%3Aoutside")[0] == 404
    assert local_request(scrm, "/wecom", method="POST", payload=event)[0] == 403
    for path in ("/api/trade-inbox/read", "/api/trade-inbox/reply", "/v1/channel/send", "/api/update/install"):
        assert local_request(scrm, path, method="POST", payload={})[0] == 403
    with closing(scrm.db_connect()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM trade_inbox_reads").fetchone()[0] == 0
    case.forbidden.assert_not_called()


def test_local_inbox_keeps_native_device_gate_and_existing_workbench_delivery(local_inbox):
    case, patch = local_inbox
    scrm = case.scrm
    event = callback("local-bridge-message", case.start + 1)
    patch.setattr(scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
    assert local_request(scrm, "/wecom", (LOCAL_HOST,), method="POST", payload=event)[0] == 503
    assert local_request(scrm, "/", (LOCAL_HOST,))[0] == 200
    assert not case.rows("middle_platform_source_outbox")
    patch.setattr(scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: True)
    assert local_request(scrm, "/wecom", (LOCAL_HOST,), method="POST", payload=event)[0] == 200
    assert case.deliver_once() and not case.deliver_once()
    assert len(case.receipts) == 1 and case.receipts[0]["status"] == "accepted"
    assert "delivery_mode" not in json.loads(case.rows("middle_platform_source_outbox")[0]["payload_json"])
    case.forbidden.assert_not_called()


@pytest.mark.parametrize("headers,peer", [
    ((LOCAL_HOST,), "127.0.0.1"),
    ((LOCAL_HOST, ("Sec-Fetch-Site", "cross-site")), "127.0.0.1"),
    ((LOCAL_HOST, ("Sec-Fetch-Site", "same-site")), "127.0.0.1"),
    ((LOCAL_HOST, LOCAL_FETCH, ("Origin", "http://other.invalid")), "127.0.0.1"),
    ((LOCAL_HOST, LOCAL_FETCH, ("X-Forwarded-Host", "other.invalid")), "127.0.0.1"),
    ((("Host", "localhost:18082"), LOCAL_FETCH), "127.0.0.1"),
    ((LOCAL_HOST, LOCAL_HOST, LOCAL_FETCH), "127.0.0.1"),
    ((LOCAL_HOST, LOCAL_FETCH), "192.0.2.1"),
])
def test_local_inbox_rejects_noncanonical_reads(local_inbox, headers, peer):
    case, _ = local_inbox
    assert local_request(case.scrm, "/api/trade-inbox", headers, peer=peer)[0] == 403


def test_local_inbox_only_reads_media_already_inside_its_directory(local_inbox, tmp_path):
    case, _ = local_inbox
    scrm = case.scrm
    cache = scrm.local_media_directory()
    cache.mkdir(exist_ok=True)
    image_path = cache / "fixture.png"
    image_path.write_bytes(IMG)
    outside = tmp_path / "outside.png"
    outside.write_bytes(IMG)
    with closing(scrm.db_connect()) as connection, connection:
        connection.execute("INSERT INTO conversations(conversation_id,account_id,conversation_type,created_at,updated_at) "
                           "VALUES (?,?,'group',1,1)", (GROUP, ACCOUNT))
        sequence = connection.execute(
            "INSERT INTO messages(message_id,conversation_id,account_id,conversation_type,message_type,content_type,"
            "received_at,created_at,raw_json) VALUES ('cached-image',?,?,'group','image',3,1,1,'{}')",
            (GROUP, ACCOUNT)).lastrowid
        connection.execute("INSERT INTO media_files(message_id,conversation_id,account_id,media_type,file_path,download_status,"
                           "created_at,updated_at) VALUES ('cached-image',?,?,'image',?,'completed',1,1)",
                           (GROUP, ACCOUNT, str(outside)))
    query = urlencode({"group": GROUP, "message": sequence})
    assert local_request(scrm, f"/api/trade-inbox/media?{query}")[0] == 404
    with closing(scrm.db_connect()) as connection, connection:
        connection.execute("UPDATE media_files SET file_path=? WHERE message_id='cached-image'", (str(image_path),))
    assert local_request(scrm, f"/api/trade-inbox/media?{query}")[:2] == (200, IMG)
    case.forbidden.assert_not_called()


def test_local_inbox_reads_existing_schema_without_creating_a_read_table(local_inbox):
    case, _ = local_inbox
    scrm = case.scrm
    with closing(scrm.db_connect()) as connection, connection:
        connection.execute("DROP TABLE trade_inbox_reads")
    assert local_request(scrm, "/api/trade-inbox")[0] == 200
    assert local_request(scrm, "/api/trade-inbox/messages?" + urlencode({"group": GROUP}))[0] == 200
    with closing(scrm.db_connect()) as connection:
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE name='trade_inbox_reads'").fetchone() is None


def test_local_inbox_startup_requires_original_loopback_instance(local_inbox):
    case, patch = local_inbox
    scrm = case.scrm
    state_path = scrm.BASE_DIR / "state" / "runtime-client.json"
    state_path.parent.mkdir()
    endpoint = "http://127.0.0.1:8060/api/client/ExecCommand"
    callback_url = "http://127.0.0.1:18079/wecom"
    manifest = {"base_dir": str(scrm.BASE_DIR), "db_path": str(scrm.DB_PATH), "listen_host": "127.0.0.1",
                "listen_port": 18082, "wecom_api": endpoint, "callback_url": callback_url,
                "binding_id": scrm.CONFIG["binding_id"]}
    (scrm.BASE_DIR / "instance-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    state_path.write_text(json.dumps({"binding_id": scrm.CONFIG["binding_id"], "weling_user_id": ACCOUNT,
                                     "client_id": str(CLIENT), "online": False}), encoding="utf-8")
    marker = {"endpoint": endpoint, "weling_user_id": ACCOUNT}
    marker_path = scrm.BASE_DIR / "shared-v0.json"
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    patch.setitem(scrm.CONFIG, "listen_port", 18082)
    patch.setitem(scrm.CONFIG, "wecom_api", endpoint)
    patch.setenv("CALLBACK_URL", callback_url)
    patch.setenv("SCRM_CLIENT_STATE_FILE", str(state_path))
    patch.setenv("SCRM_MANAGED_INSTANCE", "1")
    scrm.validate_trade_inbox_local_instance()
    marker_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="配置、实例绑定或回调不一致"):
        scrm.validate_trade_inbox_local_instance()
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    with patch.context() as mismatch:
        mismatch.setenv("CALLBACK_URL", "http://127.0.0.1:18078/wecom")
        with pytest.raises(ValueError, match="配置、实例绑定或回调不一致"):
            scrm.validate_trade_inbox_local_instance()
    patch.setitem(scrm.CONFIG, "listen_host", "0.0.0.0")
    with pytest.raises(ValueError, match="企微回环实例"):
        scrm.validate_trade_inbox_local_instance()
    patch.setitem(scrm.CONFIG, "listen_host", "127.0.0.1")
    patch.setattr(scrm, "DB_PATH", scrm.BASE_DIR / "missing.db")
    with pytest.raises(ValueError, match="原聊天数据库"):
        scrm.validate_trade_inbox_local_instance()


def test_managed_a_page_reads_original_clock_quote_and_scoped_media(inbox, tmp_path):
    case, patch, probe = inbox
    scrm = case.scrm
    assert get(scrm, "/dashboard", authenticated=False)[0] == 302
    page_status, page = get(scrm, "/dashboard")
    assert page_status == 200 and b"/trade-inbox/assets/inbox.js" in page
    assert get(scrm, "/api/trade-inbox", authenticated=False)[0] == 401
    assert get(scrm, "/api/config")[0] == 404

    sent_at = case.start + 1
    original = callback("inbox-native-original", sent_at, text=" 报价?\n15 Pro 256G\n ")
    original["data"]["clientMsgId"] = "78101"
    original["data"]["conversation_name"] = "获准贸易群"
    assert case.submit(original) == (200, b"ok")
    assert case.submit(original) == (200, b"ok")
    assert case.submit(callback("inbox-plain-one", sent_at + 1, text="1")) == (200, b"ok")
    quote = callback("inbox-quoted-one", sent_at + 2, text="1")
    quote["data"]["quote"] = {"fields": [{"number": 2, "utf8": "78101"}]}
    assert case.submit(quote) == (200, b"ok")
    missing = callback("inbox-missing-one", sent_at + 2, text="1")
    missing["data"]["quote"] = {"fields": [{"number": 2, "utf8": "78102"}]}
    assert case.submit(missing) == (200, b"ok")
    image = callback("inbox-image", sent_at + 3)
    image["type"] = 11042
    image["data"].update(content_type=14, content="")
    del image["data"]["send_time"]
    save_image = Mock(return_value=True)
    patch.setattr(scrm, "schedule_message_image_persist", save_image)
    assert case.submit(image) == (200, b"ok")
    assert case.submit(callback("inbox-wrong-group", sent_at + 4, conversation="R:outside")) == (200, b"ok")
    bad_account = callback("inbox-wrong-account", sent_at + 4)
    bad_account["data"]["receiver"] = "different-account"
    assert case.submit(bad_account)[0] == 403

    status, payload = get(scrm, "/api/trade-inbox")
    index = json.loads(payload)
    assert status == 200 and index["wecom"]["state"] == "online"
    assert index["workbench_url"] == "https://fixture-workbench.invalid/ui"
    assert [entry["id"] for entry in index["groups"]] == [GROUP]
    assert index["groups"][0]["unread"] == 5
    status, payload = listing(scrm)
    data = json.loads(payload)
    rows = data["messages"]
    assert status == 200 and data["first_unread"] == rows[0]["seq"]
    assert rows[0]["text"] == original["data"]["content"]
    assert (rows[0]["timestamp"], rows[0]["time_source"]) == (sent_at, "sent")
    assert rows[1]["text"] == "1" and rows[1]["quote"] is None
    assert rows[2]["quote"]["seq"] == rows[0]["seq"] and rows[2]["quote"]["text"] == rows[0]["text"]
    assert rows[3]["quote"]["seq"] is None
    assert rows[4]["image"] is True and rows[4]["time_source"] == "received"
    assert json.loads(listing(scrm, before=rows[2]["seq"])[1])["messages"] == rows[:2]
    assert json.loads(listing(scrm, after=rows[2]["seq"])[1])["messages"] == rows[3:]
    assert get(scrm, "/api/trade-inbox/messages?group=R%3Aoutside")[0] == 404

    image_path = tmp_path / "accepted.png"
    image_path.write_bytes(IMG)
    with closing(scrm.db_connect()) as connection, connection:
        connection.execute("INSERT INTO conversations(conversation_id,account_id,conversation_type,created_at,updated_at) "
                           "VALUES ('R:outside',?,'group',1,1)", (ACCOUNT,))
        connection.executemany("INSERT INTO media_files(message_id,conversation_id,account_id,media_type,file_path,"
                               "download_status,created_at,updated_at) VALUES ('inbox-image',?,?,'image',?,'completed',1,1)",
                               ((GROUP, ACCOUNT, str(image_path)), (GROUP, "different-account", str(image_path)),
                                ("R:outside", ACCOUNT, str(image_path))))
    probe.return_value = None
    patch.setattr(scrm, "TRADE_INBOX_CLIENT_STATUS", (None, 0, False))
    image_path_query = "/api/trade-inbox/media?" + urlencode({"group": GROUP, "message": rows[-1]["seq"]})
    assert get(scrm, image_path_query) == (200, IMG)
    assert get(scrm, image_path_query.replace("fixture-trade-group", "outside"))[0] == 404
    assert get(scrm, "/api/messages/inbox-image/media")[0] == 404
    with closing(scrm.db_connect()) as connection, connection:
        connection.execute("DELETE FROM media_files WHERE conversation_id=? AND account_id=?", (GROUP, ACCOUNT))
    assert get(scrm, image_path_query)[0] == 404
    assert post(scrm, "read", {"group": GROUP, "through": rows[-1]["seq"]})[0] == 200
    assert json.loads(get(scrm, "/api/trade-inbox")[1])["groups"][0]["unread"] == 0
    assert sorted(row["message_id"] for row in case.rows("messages")) == sorted(row["id"] for row in rows)
    save_image.assert_called_once_with("inbox-image")


@pytest.mark.parametrize("transport_error", [TimeoutError(), BadStatusLine("synthetic invalid status")])
def test_manual_reply_uses_only_bound_group_and_separates_partial_outcomes(inbox, transport_error):
    case, patch, probe = inbox
    scrm = case.scrm
    observed = []

    def transport(command, data, *, client_id, bound_only, **options):
        assert data["conversation_id"] == GROUP and client_id == CLIENT and bound_only
        observed.append((command, data))
        if command == 11030:
            assert Path(data["file"]).read_bytes() == IMG
            raise transport_error
        return {"code": 200, "data": {"message_id": "submitted-not-delivered"}}

    patch.setattr(scrm, "weiling_exec_command", transport)
    reply = {"group": GROUP, "text": "  已收到\n稍后跟进", "images": [{"base64": base64.b64encode(IMG).decode()}] * 2}
    assert post(scrm, "reply", {**reply, "group": "R:outside"})[0] == 404
    assert post(scrm, "reply", reply, Origin="https://other.invalid")[0] == 403
    assert post_callback(scrm, reply, path="/api/trade-inbox/reply")[0] == 401
    direct = "/api/conversations/" + GROUP + "/manual-reply"
    assert post_callback(scrm, reply, path=direct, headers={"Cookie": COOKIE})[0] == 404
    probe.return_value = {"user_id": "wrong-account"}
    assert json.loads(post(scrm, "reply", reply)[1]) == {"error": "wecom_offline"}
    assert observed == []
    probe.return_value = {"user_id": ACCOUNT}
    assert json.loads(get(scrm, "/api/trade-inbox")[1])["workbench"]["state"] != "online"
    status, response = post(scrm, "reply", reply)
    assert status == 200
    assert [part["status"] for part in json.loads(response)["parts"]] == ["submitted", "unknown", "failed"]
    assert [entry[0] for entry in observed] == [11029, 11030]
    assert observed[0][1]["content"] == reply["text"]
    with closing(scrm.db_connect()) as connection:
        records = connection.execute("SELECT conversation_id,account_id,status FROM reply_records ORDER BY id").fetchall()
        assert [tuple(row) for row in records] == [(GROUP, ACCOUNT, "submitted"), (GROUP, ACCOUNT, "unknown")]
    mock_rejection = Mock(return_value={"code": 403})
    patch.setattr(scrm, "weiling_exec_command", mock_rejection)
    status, response = post(scrm, "reply", {"group": GROUP, "text": "另一条待回复"})
    assert status == 200 and json.loads(response)["parts"][0]["status"] == "failed"
    mock_rejection.assert_called_once()


def test_unidentified_image_submission_uses_only_the_scoped_echo_descriptor(inbox, tmp_path):
    case, patch, _ = inbox
    scrm = case.scrm
    patch.setattr(scrm, "weiling_exec_command", Mock(return_value={"code": 200}))
    status, result = post(scrm, "reply", {"group": GROUP, "images": [{"base64": base64.b64encode(IMG).decode()}]})
    assert status == 200 and json.loads(result)["parts"][0]["status"] == "submitted"
    with closing(scrm.db_connect()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM media_files").fetchone()[0] == 0

    echo = callback("inbox-image-echo", case.start + 1, sender=ACCOUNT)
    echo["type"] = 11042
    echo["data"].update(content_type=14, direction="out", cdn_type=1, cdn={"url": "fixture-echo-image", "size": len(IMG)})
    schedule = Mock(return_value=True)
    patch.setattr(scrm, "schedule_message_image_persist", schedule)
    assert case.submit(echo) == (200, b"ok")
    schedule.assert_called_once_with("inbox-image-echo")
    assert json.loads(listing(scrm)[1])["messages"][0]["direction"] == "out"
    transport = Mock(return_value=(IMG, "image/png"))
    patch.setattr(scrm, "weiling_exec_command_bytes", transport)
    patch.setattr(scrm, "read_wxwork_mapped_image", Mock(side_effect=AssertionError("unscoped client cache")))
    patch.setattr(scrm, "local_media_directory", lambda: tmp_path)
    assert scrm.persist_message_image("inbox-image-echo")["original_status"] == "verified"
    assert transport.call_args.args[0] == 11171 and transport.call_args.args[1]["url"] == "fixture-echo-image"
    assert transport.call_args.kwargs["client_id"] == CLIENT and transport.call_args.kwargs["bound_only"] is True
    sequence = json.loads(listing(scrm)[1])["messages"][0]["seq"]
    assert get(scrm, "/api/trade-inbox/media?" + urlencode({"group": GROUP, "message": sequence})) == (200, IMG)
    transport.assert_called_once()


def test_manual_reply_revalidates_view_scope_and_session_between_parts(inbox):
    case, patch, _ = inbox
    scrm = case.scrm
    active_user = {"username": "fixture-operator"}
    patch.setattr(scrm.AUTH_CONTROLLER, "_user", lambda: active_user)
    draft_scope = json.loads(get(scrm, "/api/trade-inbox")[1]).get("draft_scope")
    reply = {"group": GROUP, "draft_scope": draft_scope, "text": "fixture text",
             "images": [{"base64": base64.b64encode(IMG).decode()}]}

    def submit_then_expire(*_args, **_kwargs):
        patch.setattr(scrm.AUTH_CONTROLLER, "browser_authorized", lambda _cookie: False)
        return {"code": 200}

    transport = Mock(side_effect=submit_then_expire)
    patch.setattr(scrm, "weiling_exec_command", transport)
    active_user["username"] = "another-operator"
    assert post(scrm, "reply", reply) == (409, b'{"error": "reply_target_changed"}')
    transport.assert_not_called()
    active_user["username"] = "fixture-operator"
    status, response = post(scrm, "reply", reply)
    result = json.loads(response)
    assert status == 200 and result["group"] == GROUP
    assert [part["status"] for part in result["parts"]] == ["submitted", "failed"]
    assert result["parts"][1]["reason"] == "not_attempted"
    transport.assert_called_once()
