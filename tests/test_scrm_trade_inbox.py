import base64
import io
import json
from contextlib import closing
from pathlib import Path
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
    return post_callback(scrm, body, path="/api/trade-inbox/" + operation, headers={"Cookie": COOKIE, **headers})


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


def test_manual_reply_uses_only_bound_group_and_separates_partial_outcomes(inbox):
    case, patch, probe = inbox
    scrm = case.scrm
    observed = []

    def transport(command, data, *, client_id, bound_only, **options):
        assert data["conversation_id"] == GROUP and client_id == CLIENT and bound_only
        observed.append((command, data))
        if command == 11030:
            assert Path(data["file"]).read_bytes() == IMG
            raise TimeoutError()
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
