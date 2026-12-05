"""Machine-only native quoting with an explicit synthetic external provider."""

import copy
import http.client
import json
import os
import socket
from contextlib import closing, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlencode

import pytest

from middle_platform.posting_compliance import wecom_event_id
from tests.test_scrm_trade_inbox import LOCAL_HOST, local_request
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, CLIENT, GROUP, callback, wecom_workbench


PATH = "/v1/channel/wecom-group-native"
PREFIX = "MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_"
TOKEN = "synthetic-independent-first-lookup-native-quote-machine-token"
CONTRACT = {"source": "synthetic-native-provider", "domain": "synthetic", "version": "fixture-v1"}
CONNECT = socket.socket.connect


@contextmanager
def native_http(native):
    server = ThreadingHTTPServer(("127.0.0.1", 0), native.scrm.CallbackHandler)
    host, port = server.server_address
    thread = Thread(target=server.serve_forever, daemon=True)

    def connect(connection):
        assert connection.host == host and connection.port == port
        connection.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        connection.sock.settimeout(connection.timeout)
        CONNECT(connection.sock, (host, port))

    with native.patch.context() as patch:
        patch.setattr(http.client.HTTPConnection, "connect", connect)
        thread.start()
        try:
            yield f"http://{host}:{port}"
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class NativeHarness:
    def __init__(self, source, patch, directory):
        self.source, self.patch, self.scrm = source, patch, source.scrm
        self.calls = []
        self.outcome = "submitted"
        self.key_file = directory / "native-quote.key"
        self.key_file.write_text(TOKEN, encoding="ascii")
        self.route = {"scope": source.trade.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING,
                      "group_id": GROUP}
        for name, value in {"ENABLED": "true", "GROUP": GROUP, "KEY_FILE": str(self.key_file)}.items():
            patch.setenv(PREFIX + name, value)
        for name, value in {"send_mode": "live", "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
                           "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "", "MIDDLE_PLATFORM_WECOM_SENDER": "",
                           "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED": True}.items():
            patch.setitem(self.scrm.CONFIG, name, value)
        patch.setattr(self.scrm.AUTH_CONTROLLER, "enabled", True)
        patch.setattr(self.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: True)
        patch.setattr(self.scrm.WECOM_NATIVE_SESSION, "live_since", source.trade.clock() - 1)
        self.state_path = Path(os.environ["SCRM_CLIENT_STATE_FILE"])
        self.state = {**json.loads(self.state_path.read_text(encoding="utf-8")),
                      "updated_at": int(source.trade.clock()) - 1}
        self.set_state()
        patch.setattr(self.scrm, "probe_client", self.probe)
        patch.setattr(self.scrm, "WECOM_NATIVE_QUOTE_SENDER", self.send_provider)
        patch.setattr(self.scrm, "WECOM_NATIVE_QUOTE_VERIFIER", self.verify_provider)
        patch.setattr(self.scrm, "WECOM_NATIVE_QUOTE_CONTRACT", CONTRACT)

    def set_state(self, **changes):
        self.state_path.write_text(json.dumps({**self.state, **changes}), encoding="utf-8")

    def probe(self, endpoint, client, *, timeout):
        assert endpoint == self.scrm.CONFIG["wecom_api"] and client == CLIENT
        return {"user_id": ACCOUNT}

    def send_provider(self, session, request):
        self.calls.append(copy.deepcopy(request))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return {"request": copy.deepcopy(request), "client_id": session[0],
                "contract": copy.deepcopy(self.scrm.WECOM_NATIVE_QUOTE_CONTRACT),
                "status": self.outcome, "receipt_id": "synthetic-native-receipt:" + request["action"]["action_key"]}

    def verify_provider(self, raw, session, request):
        if (isinstance(raw, dict) and raw.get("request") == request and raw.get("client_id") == session[0]
                and raw.get("contract") == self.scrm.WECOM_NATIVE_QUOTE_CONTRACT):
            return {"request": request, "client_id": session[0], "contract": copy.deepcopy(raw["contract"]),
                    "status": raw.get("status"), "receipt_id": raw.get("receipt_id")}

    def request(self, method, body, *, token=TOKEN, headers=(), peer="127.0.0.1"):
        path = PATH + ("?" + urlencode(body) if method == "GET" else "")
        status, raw, _ = local_request(self.scrm, path, (LOCAL_HOST, ("Authorization", "Bearer " + token), *headers),
            method=method, payload=body if method == "POST" else None, peer=peer)
        return status, json.loads(raw)

    def capabilities(self, **changes):
        return self.request("GET", {**self.route, "purpose": "first_lookup_empty", "operation": "native_quote", **changes})

    def inspect(self, request):
        return self.request("GET", {**request["action"]["route"], "action_key": request["action"]["action_key"]})

    def purchase(self):
        self.source.trade.clock.advance(1)
        raw = callback("971001", int(self.source.trade.clock()))
        raw["data"].update(reply_conversation_id=GROUP, clientMsgId=1071001)
        assert self.source.submit(raw) == (200, b"ok")
        assert self.source.deliver_once() is True
        source = raw["data"]
        event_id = wecom_event_id(BINDING, ACCOUNT, GROUP, source["server_id"])
        return {"purpose": "first_lookup_empty", "contract": copy.deepcopy(CONTRACT),
            "action": {"action_key": "a" * 64, "route": self.route,
            "operation": "native_quote", "mention_member_ids": [], "quote": {"event_id": event_id,
                "message_id": source["server_id"], "sender_id": source["sender"], "text": source["content"]},
            "text": "已核实，暂未查到符合条件的本群商品。"}, "decision": {"kind": "empty",
                "purchase_event_id": event_id, "condition_version": 1, "settings_version": 0,
                "reply_text_version": {"group": 0, "global": 0}}}


@pytest.fixture
def native(wecom_workbench, tmp_path):
    return NativeHarness(*wecom_workbench, tmp_path)


def test_native_endpoint_is_default_disabled_without_any_provider(wecom_workbench):
    source, _ = wecom_workbench
    status, raw, _ = local_request(source.scrm, PATH, (LOCAL_HOST,), method="POST", payload={})
    assert (status, json.loads(raw)) == (403, {"error": "native_quote_disabled"})


def test_machine_native_quote_has_one_durable_receipt_and_no_delivery_claim(native):
    request = native.purchase()
    assert native.inspect(request) == (404, {"error": "native_quote_not_found"})
    status, capabilities = native.capabilities()
    assert status == 200 and capabilities == {"route": native.route, "operations": ["native_quote"],
        "purposes": ["first_lookup_empty"], "transport": "scrm_wecom_native", "contract": CONTRACT,
        "receiver_visible": False}
    status, receipt = native.request("POST", request)
    assert status == 200 and receipt["status"] == "submitted" and receipt["receiver_visible"] is False
    assert receipt["action_key"] == receipt["id"] == request["action"]["action_key"]
    assert receipt["request"] == request and receipt["contract"] == CONTRACT
    assert native.calls == [request]
    native.patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_CONTRACT", {**CONTRACT, "version": "fixture-v2"})
    native.set_state(binding_id="rebound")
    assert native.inspect(request) == native.request("POST", request) == (200, receipt)
    changes = [({"purpose": "new_seller"}, None), ({"condition_version": 2}, "decision"),
        ({"settings_version": 1}, "decision"), ({"reply_text_version": {"group": 1, "global": None}}, "decision"),
        ({"text": "另一正文"}, "action"), ({"operation": "native_mention_and_quote"}, "action"),
        ({"mention_member_ids": ["different"]}, "action"), ({"sender_id": "different"}, "quote"),
        ({"text": "另一求购原文"}, "quote"), ({"message_id": "971002"}, "quote")]
    changes += [({field: value}, "contract") for field, value in {
        "source": "synthetic-native-provider-next", "domain": "provider_verified", "version": "fixture-v2"}.items()]
    changes += [({field: "R:other" if field == "group_id" else "other"}, "route") for field in native.route]
    for fields, nested in changes:
        changed = copy.deepcopy(request)
        target = changed if nested is None else changed[nested] if nested in ("decision", "contract") else changed["action"]
        if nested in ("quote", "route"):
            target = target[nested]
        target.update(fields)
        assert native.request("POST", changed) == (409, {"error": "native_quote_action_conflict"})
    assert len(native.calls) == 1


@pytest.mark.parametrize("contract", ["missing", None, {}, {**CONTRACT, "extra": "unapproved"},
    {"source": CONTRACT["source"], "domain": "synthetic"}, {**CONTRACT, "source": ""},
    {**CONTRACT, "source": "provider secret"}, {**CONTRACT, "domain": "provider"},
    {**CONTRACT, "version": 1}, {**CONTRACT, "version": "version\n"}])
def test_expected_provider_contract_has_an_exact_bounded_structure(native, contract):
    request = native.purchase()
    if contract == "missing":
        request.pop("contract")
    else:
        request["contract"] = contract
    assert native.request("POST", request) == (400, {"error": "native_quote_invalid_fields"})
    assert native.inspect(request) == (404, {"error": "native_quote_not_found"}) and native.calls == []


@pytest.mark.parametrize("missing", ["sender", "verifier", "contract"])
def test_provider_contract_missing_is_unavailable_for_capabilities_and_submission(native, missing):
    request = native.purchase()
    attribute = {"sender": "WECOM_NATIVE_QUOTE_SENDER", "verifier": "WECOM_NATIVE_QUOTE_VERIFIER",
                 "contract": "WECOM_NATIVE_QUOTE_CONTRACT"}[missing]
    native.patch.setattr(native.scrm, attribute, None)
    assert native.capabilities() == native.request("POST", request) == (
        503, {"error": "native_quote_provider_contract_unverified"})
    assert native.calls == [] and native.inspect(request)[0] == 404


@pytest.mark.parametrize("foreign", ["new_seller", "same_day_arrival", "patrol", "targeted_group_message", "native_mention_and_quote"])
def test_native_quote_does_not_authorize_other_purposes_or_combined_operation(native, foreign):
    request = native.purchase()
    if foreign == "native_mention_and_quote":
        request["action"]["operation"] = foreign
        capability = native.capabilities(operation=foreign)
    else:
        request["purpose"] = foreign
        capability = native.capabilities(purpose=foreign)
    assert capability == native.request("POST", request) == (400, {"error": "native_quote_invalid_fields"})
    assert native.calls == []


@pytest.mark.parametrize("surface", ["post", "capabilities", "receipt"])
@pytest.mark.parametrize("header", ["origin", "referer", "cookie", "sec-fetch-site", "transfer-encoding", "peer", "key"])
def test_every_native_operation_is_independently_machine_authenticated(native, surface, header):
    request = native.purchase()
    if surface == "receipt":
        assert native.request("POST", request)[0] == 200
    options = {"token": "wrong-key"} if header == "key" else {"peer": "192.0.2.1"} if header == "peer" else {
        "headers": [(header, "http://foreign.invalid")]}
    body = request if surface == "post" else ({**native.route, "action_key": request["action"]["action_key"]}
        if surface == "receipt" else {**native.route, "purpose": "first_lookup_empty", "operation": "native_quote"})
    status, result = native.request("POST" if surface == "post" else "GET", body, **options)
    assert (status, result) == ((401, {"error": "native_quote_unauthorized"}) if header == "key" else
                               (403, {"error": "native_quote_requires_machine_loopback"}))
    assert len(native.calls) == (1 if surface == "receipt" else 0)


@pytest.mark.parametrize("problem", ["lease", "binding", "account", "read_only", "transport", "disconnect", "source_text",
    "source_sender", "source_message", "source_recovery", "persisted_text", "persisted_client"])
def test_route_current_client_and_persistent_original_are_required(native, problem):
    request = native.purchase()
    if problem == "lease":
        native.patch.setattr(native.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
    elif problem == "binding":
        native.set_state(binding_id="different")
    elif problem == "account":
        native.patch.setattr(native.scrm, "probe_client", lambda *_args, **_kwargs: {"user_id": "different"})
    elif problem == "read_only":
        native.patch.setenv("SCRM_TRADE_INBOX_LOCAL_READ_ONLY", "1")
    elif problem == "transport":
        native.patch.setitem(native.scrm.CONFIG, "send_mode", "dry_run")
    elif problem == "disconnect":
        native.scrm.WECOM_NATIVE_SESSION.observe({"type": 11027})
    elif problem in ("source_text", "source_sender"):
        request["action"]["quote"]["text" if problem == "source_text" else "sender_id"] = "forged"
    elif problem == "source_message":
        quote = request["action"]["quote"]
        quote["message_id"] = "971002"
        quote["event_id"] = wecom_event_id(BINDING, ACCOUNT, GROUP, quote["message_id"])
        request["decision"]["purchase_event_id"] = quote["event_id"]
    else:
        with closing(native.scrm.db_connect()) as connection, connection:
            if problem == "source_recovery":
                row = connection.execute("SELECT payload_json FROM middle_platform_source_outbox").fetchone()
                payload = json.loads(row[0])
                payload["delivery_mode"] = "recovery"
                connection.execute("UPDATE middle_platform_source_outbox SET payload_json=?", (json.dumps(payload),))
            elif problem == "persisted_text":
                row = connection.execute("SELECT raw_json FROM messages").fetchone()
                payload = json.loads(row[0])
                payload["data"]["content"] = "different"
                connection.execute("UPDATE messages SET raw_json=?", (json.dumps(payload),))
            else:
                connection.execute("UPDATE messages SET client_id=?", (CLIENT + 1,))
    status, result = native.request("POST", request)
    assert status in (403, 503), result
    assert native.calls == []


@pytest.mark.parametrize("outcome", ["ambiguous", "wrong_quote", "secret", "timeout", "failed"])
def test_provider_receipt_requires_exact_request_and_never_reposts_unknown(native, outcome):
    request = native.purchase()
    if outcome == "ambiguous":
        native.patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_SENDER", lambda *_args: {"code": 0, "success": True})
    elif outcome == "wrong_quote":
        def wrong(session, body):
            raw = native.send_provider(session, body)
            raw["request"]["action"]["quote"]["sender_id"] = "different"
            return raw
        native.patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_SENDER", wrong)
    elif outcome == "secret":
        def leaked(session, body):
            raw = native.send_provider(session, body)
            raw["receipt_id"] = "synthetic:" + TOKEN
            return raw
        native.patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_SENDER", leaked)
    elif outcome == "timeout":
        native.outcome = TimeoutError()
    else:
        native.outcome = "failed"
    first = native.request("POST", request)
    assert first[0] == 200 and first[1]["status"] == ("failed" if outcome == "failed" else "unknown")
    assert first[1]["receiver_visible"] is False
    assert TOKEN not in str(first)
    assert native.inspect(request) == native.request("POST", request) == first
    assert len(native.calls) == (0 if outcome == "ambiguous" else 1)


def test_durable_unknown_survives_interruption_after_external_call(native):
    request = native.purchase()
    native.outcome = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        native.request("POST", request)
    status, receipt = native.inspect(request)
    assert status == 200 and receipt["status"] == "unknown" and receipt["result_at"] is None
    native.set_state(binding_id="rebound")
    assert native.request("POST", request) == (200, receipt)
    assert len(native.calls) == 1


@pytest.mark.parametrize("problem", ["binding", "lease", "source"])
def test_rechecks_current_binding_and_source_after_durable_reservation(native, problem):
    request = native.purchase()
    probes = []

    def probe(*arguments, **options):
        probes.append(True)
        if len(probes) == 2:
            assert native.inspect(request)[1]["status"] == "unknown"
            if problem == "binding":
                native.set_state(weling_user_id="rebound")
            elif problem == "lease":
                native.patch.setattr(native.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
            else:
                with closing(native.scrm.db_connect()) as connection, connection:
                    connection.execute("UPDATE middle_platform_source_outbox SET status='pending'")
        return native.probe(*arguments, **options)

    native.patch.setattr(native.scrm, "probe_client", probe)
    status, receipt = native.request("POST", request)
    assert status == 200 and receipt["status"] == "not_sent"
    assert native.request("POST", request) == (200, receipt)
    assert native.calls == []


@pytest.mark.parametrize("field", ["unchanged", "source", "domain", "version"])
@pytest.mark.parametrize("phase", ["after_reservation", "after_source_recheck"])
def test_expected_contract_is_rechecked_before_provider_effect(native, field, phase):
    import scrm_wecom_group_native

    request = native.purchase()
    probes, source_reads = [], []
    original_source = scrm_wecom_group_native._accepted_wecom_source

    def change_contract():
        assert native.inspect(request)[1]["status"] == "unknown"
        if field != "unchanged":
            changed = {"source": "synthetic-native-provider-next", "domain": "provider_verified", "version": "fixture-v2"}
            native.patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_CONTRACT", {**CONTRACT, field: changed[field]})

    def probe(*arguments, **options):
        probes.append(True)
        if len(probes) == 2 and phase == "after_reservation":
            change_contract()
        return native.probe(*arguments, **options)

    def read_source(*arguments, **options):
        result = original_source(*arguments, **options)
        source_reads.append(True)
        if len(source_reads) == 2 and phase == "after_source_recheck":
            change_contract()
        return result

    native.patch.setattr(native.scrm, "probe_client", probe)
    native.patch.setattr(scrm_wecom_group_native, "_accepted_wecom_source", read_source)
    status, receipt = native.request("POST", request)
    assert len(native.calls) == int(field == "unchanged"), receipt
    assert status == 200 and receipt["status"] == ("submitted" if field == "unchanged" else "not_sent")
    assert receipt["contract"] == CONTRACT and receipt["request"] == request and receipt["receiver_visible"] is False
    if field != "unchanged":
        assert receipt["reason"] == "native_quote_contract_changed"
    assert native.inspect(request) == native.request("POST", request) == (200, receipt)
    assert len(native.calls) == int(field == "unchanged")


@pytest.mark.parametrize("missing", ["sender", "verifier", "contract"])
def test_provider_revocation_after_reservation_is_not_sent(native, missing):
    request = native.purchase()
    probes = []

    def probe(*arguments, **options):
        probes.append(True)
        if len(probes) == 2:
            assert native.inspect(request)[1]["status"] == "unknown"
            attribute = {"sender": "WECOM_NATIVE_QUOTE_SENDER", "verifier": "WECOM_NATIVE_QUOTE_VERIFIER",
                "contract": "WECOM_NATIVE_QUOTE_CONTRACT"}[missing]
            native.patch.setattr(native.scrm, attribute, None)
        return native.probe(*arguments, **options)

    native.patch.setattr(native.scrm, "probe_client", probe)
    status, receipt = native.request("POST", request)
    assert native.calls == [], receipt
    assert status == 200 and receipt["status"] == "not_sent"
    assert receipt["reason"] == "native_quote_provider_contract_unverified" and receipt["contract"] == CONTRACT
    assert native.inspect(request) == native.request("POST", request) == (200, receipt)
