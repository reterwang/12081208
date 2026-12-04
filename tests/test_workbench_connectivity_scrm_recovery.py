import json
import os
import subprocess
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from tests.test_scrm_trade_inbox import IMG, inbox
from tests.test_wecom_workbench_ingress import ACCOUNT, CLIENT, GROUP, ORIGIN, _LocalResponse, callback, wecom_workbench


@pytest.mark.skipif(os.environ.get("SCRM_ORCA_BROWSER_TEST") != "1", reason="requires the local Orca browser")
def test_authenticated_scrm_browser_preserves_draft_and_reads_partial_submission(inbox, tmp_path):
    case, patch, _probe = inbox
    scrm = case.scrm
    auth = scrm.AUTH_CONTROLLER
    patch.setattr(auth, "browser_authorized", type(auth).browser_authorized.__get__(auth))

    class FixtureAuthClient:
        device_id = "synthetic-device"
        logged_in = False

        def login(self, username, password):
            assert (username, password) == ("fixture-operator", "synthetic-test-password")
            self.logged_in = True
            return {"ok": True}

        def claims(self):
            return {}

    patch.setattr(auth, "client", FixtureAuthClient())
    patch.setattr(auth, "_configured_client", lambda: auth.client)
    patch.setattr(auth, "_lease_valid", lambda: auth.client.logged_in)
    patch.setattr(scrm, "schedule_message_image_persist", lambda _identifier: True)
    available = False

    def transport(upstream_request, timeout):
        assert upstream_request.full_url == ORIGIN + "/api/events"
        if not available:
            raise ConnectionRefusedError("synthetic outage")
        payload = json.loads(upstream_request.data)
        if payload["type"] == "scrm.handoff.probe":
            response = case.trade.client.post("/api/events", json=payload, headers=dict(upstream_request.header_items()))
            return _LocalResponse(response)
        return case.open_upstream(upstream_request, timeout)

    bridge = scrm.MiddlePlatformBridge(scrm.db_connect, lambda: scrm.CONFIG, clock=case.trade.clock,
                                       transport=transport, trade_inbox_active=lambda: True)
    patch.setattr(scrm, "middle_platform_bridge", lambda: bridge)
    assert not bridge.deliver_once()
    sent_at = int(case.trade.clock())
    original = callback("browser-native-original", sent_at, text="Synthetic original message")
    original["data"].update(conversation_name="Synthetic Trade Group", clientMsgId="84101")
    quote = callback("browser-native-quote", sent_at, text="Synthetic quoted message")
    quote["data"]["quote"] = {"fields": [{"number": 2, "utf8": "84101"}]}
    image = callback("browser-native-image", sent_at)
    image["type"] = 11042
    image["data"].update(content_type=14, content="")
    for sample in (original, quote, image, original):
        assert case.submit(sample) == (200, b"ok")
    image_path = tmp_path / "synthetic.png"
    image_path.write_bytes(IMG)
    with closing(scrm.db_connect()) as connection, connection:
        connection.execute("INSERT INTO media_files(message_id,conversation_id,account_id,media_type,file_path,"
                           "download_status,created_at,updated_at) VALUES (?,?,?,'image',?,'completed',1,1)",
                           ("browser-native-image", GROUP, ACCOUNT, str(image_path)))
    submitted = []

    def send(command_number, body, *, client_id, bound_only, **_options):
        assert client_id == CLIENT and bound_only and body["conversation_id"] == GROUP
        content = body["content"] if command_number == 11029 else Path(body["file"]).read_bytes()
        submitted.append((command_number, content))
        if len(submitted) == 2:
            raise TimeoutError("synthetic unknown submission")
        return {"code": 200}

    patch.setattr(scrm, "weiling_exec_command", send)
    with ThreadingHTTPServer(("127.0.0.1", 0), scrm.CallbackHandler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        page = None

        def browser(*arguments, target=None, stdin=None):
            command = ["orca", *arguments, "--json"]
            if page and arguments[0] != "tab":
                command.extend(["--page", page])
            if target:
                command.extend(["--expect-url", origin + target])
            result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=30,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            assert result.returncode == 0, (arguments[0], result.stdout, result.stderr)
            response = json.loads(result.stdout)
            assert response["ok"], response
            return response["result"]

        def evaluate(expression):
            return browser("eval", "--expression", expression, target="/dashboard")

        def wait_for(selector):
            browser("wait", "--selector", selector)

        try:
            page = browser("tab", "create", "--url", origin + "/login")["browserPageId"]
            browser("fill", "--element", "#username", "--value", "fixture-operator", target="/login")
            browser("fill", "--element", "#password", "--value-stdin", stdin="synthetic-test-password", target="/login")
            browser("click", "--element", "#authForm button[type=submit]", target="/login")
            browser("wait", "--url", "/dashboard")
            wait_for("#groupList [data-group]")
            evaluate("document.querySelector('#groupList [data-group]').click()")
            wait_for("#reply:not([readonly])")
            wait_for("#workbenchStatus[data-state=offline]")
            wait_for("#wecomStatus[data-state=online]")
            wait_for(".quote-card[data-quote]")
            wait_for("#messageList img[src*='trade-inbox/media']")
            assert len(case.rows("messages")) == 3 and len(case.rows("middle_platform_source_outbox")) == 2
            evaluate("(() => { const input = document.querySelector('#reply'); input.value = 'Synthetic manual draft'; "
                     "input.dispatchEvent(new Event('input', {bubbles:true})); input.dispatchEvent(new Event('compositionstart')); "
                     "input.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter',ctrlKey:true,bubbles:true})); "
                     "input.dispatchEvent(new Event('compositionend')); })()")
            evaluate("(async () => { const response = await fetch(document.querySelector('#messageList img[src*=media]').src); "
                     "if (!response.ok || response.headers.get('Content-Type') !== 'image/png') throw new Error('native image'); })()")
            browser("upload", "--element", "#attach", "--files", str(image_path), target="/dashboard")
            wait_for("#attachments [data-preview]")
            assert not submitted
            alternate_group = "R:another-synthetic-group"
            scrm.CONFIG["MIDDLE_PLATFORM_WECOM_GROUP"] = alternate_group
            browser("reload", target="/dashboard")
            wait_for(f"#groupList [data-group='{alternate_group}']")
            evaluate("document.querySelector('#groupList [data-group]').click()")
            wait_for("#reply:not([readonly])")
            evaluate("(() => { if (document.querySelector('#reply').value || "
                     "document.querySelector('#attachments [data-preview]')) throw new Error('cross-group draft'); })()")
            scrm.CONFIG["MIDDLE_PLATFORM_WECOM_GROUP"] = GROUP
            browser("reload", target="/dashboard")
            wait_for("#groupList [data-group]")
            evaluate("document.querySelector('#groupList [data-group]').click()")
            wait_for("#attachments [data-preview]")
            evaluate("(() => { if (document.querySelector('#reply').value !== 'Synthetic manual draft') throw new Error('draft'); "
                     "document.querySelector('#send').click(); })()")
            wait_for("#composeFeedback[data-tone=warning]:not([hidden])")
            assert submitted == [(11029, "Synthetic manual draft"), (11030, IMG)]
            browser("reload", target="/dashboard")
            wait_for("#groupList [data-group]")
            evaluate("document.querySelector('#groupList [data-group]').click()")
            wait_for("#reviewSend:not([hidden])")
            evaluate("(() => { if (document.querySelector('#reply').value || !document.querySelector('#send').disabled) "
                     "throw new Error('partial or unknown draft'); })()")

            available = True
            case.trade.clock.advance(11)
            assert bridge.deliver_once() and bridge.deliver_once() and not bridge.deliver_once()
            wait_for("#workbenchStatus[data-state=online]")
            assert all(row["status"] == "accepted" for row in case.rows("middle_platform_source_outbox"))
            assert all(case.trade.store.event_record(item["event_id"])["payload"]["delivery_mode"] == "recovery"
                       for item in case.receipts)
            assert len(submitted) == 2 and not case.rows("middle_platform_outbound")
            frontend = case.workbench_app(tmp_path / "browser-recovery-workbench").test_client()
            assert frontend.post("/api/session", json={"username": "operator", "password": "isolated-q13-operator-fixture"}).status_code == 200
            assert {(item["text"], item["at"]) for item in frontend.get("/api/state").json["messages"]} == {
                (original["data"]["content"], sent_at), (quote["data"]["content"], sent_at)}

            evaluate("document.querySelector('#reviewSend').click()")
            wait_for("#overlay[open] input[value=seen]")
            evaluate("(() => { const overlay = document.querySelector('#overlay'); "
                     "overlay.querySelector('input[value=seen]').click(); overlay.querySelector('form').requestSubmit(); })()")
            wait_for("#composeFeedback[data-tone=success]:not([hidden])")
            assert len(submitted) == 2
            browser("upload", "--element", "#attach", "--files", str(image_path), target="/dashboard")
            wait_for("#send:not([disabled])")
            evaluate("document.querySelector('#send').click()")
            wait_for("#composeFeedback[data-tone=success]:not([hidden])")
            assert submitted[-1] == (11030, IMG) and len(submitted) == 3
        finally:
            try:
                if page:
                    browser("tab", "close", "--page", page)
            finally:
                server.shutdown()
                thread.join(timeout=5)
