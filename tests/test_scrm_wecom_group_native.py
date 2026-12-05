"""Machine-only native quoting with an explicit synthetic external provider."""

import copy
import http.client
import json
import os
import socket
from contextlib import closing, contextmanager
from datetime import datetime, timezone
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
ARRIVAL_CONTRACT = {"source": "synthetic-arrival-provider", "domain": "synthetic", "version": "arrival-v1"}
CORRECTION_CONTRACT = {"source": "synthetic-correction-provider", "domain": "synthetic", "version": "correction-v1"}
CORRECTION_PURPOSE = "posting_publication_correction"
CORRECTION_TEXT = "老板，这条商品帖不满足我们的要求，请重新发送。"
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


class ArrivalNativeHarness(NativeHarness):
    def __init__(self, source, patch, directory):
        super().__init__(source, patch, directory)
        patch.setenv(PREFIX + "ARRIVAL_ENABLED", "true")
        patch.setattr(self.scrm, "WECOM_NATIVE_ARRIVAL_SENDER", self.send_provider, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_ARRIVAL_VERIFIER", self.verify_provider, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_ARRIVAL_CONTRACT", ARRIVAL_CONTRACT, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_ARRIVAL_TARGET_READER", self.technical, raising=False)
        self.technical_reads = []
        self.technical_hook = None
        self.target = {"merchant_id": "registered-buyer", "member_id": "fixture-buyer",
            "membership_id": "membership:fixture-buyer", "target_epoch": "arrival-epoch", "target_revision": "b" * 64,
            "target_proof": {"roster_source": self.proof_source("current-roster"),
                "mentions_source": self.proof_source("mention-permissions"),
                "identity_source": self.proof_source("business-identity"),
                "roster_digest": "06be5e006650743e2f74f36a5138150109232d39b3f0b5572df4e3205006b47b",
                "mentions_digest": "3086a4e4867c92abe1c241dd4b875de9ed8939da65c21b6a6efc9ea512689767"}}

    @staticmethod
    def proof_source(identity):
        return {"id": identity, "domain": "synthetic", "version": "arrival-v1", "dataset_id": identity + "-dataset"}

    def technical(self, route):
        self.technical_reads.append(copy.deepcopy(route))
        if self.technical_hook:
            self.technical_hook()
        members = [{"member_id": member, "membership_id": "membership:" + member, "nickname": "合成商户",
            "current": True, "verified": True} for member in ("fixture-buyer", "fixture-seller")]
        return {"route": copy.deepcopy(route), "roster": {"current": True, "complete": True, "members": members,
            "source": {**self.proof_source("current-roster"), "observed_at": self.source.trade.clock()}},
            "mentions": {"current": True, "permission_checked": True,
                "source": {**self.proof_source("mention-permissions"), "observed_at": self.source.trade.clock()},
                "members": [{"member_id": member["member_id"], "membership_id": member["membership_id"],
                    "mentionable": True} for member in members]}}

    def send_provider(self, session, request):
        self.calls.append(copy.deepcopy(request))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return {"request": copy.deepcopy(request), "client_id": session[0],
            "contract": copy.deepcopy(self.scrm.WECOM_NATIVE_ARRIVAL_CONTRACT),
            "status": self.outcome, "receipt_id": "synthetic-arrival-receipt:" + request["action"]["action_key"]}

    def verify_provider(self, raw, session, request):
        if (isinstance(raw, dict) and raw.get("request") == request and raw.get("client_id") == session[0]
                and raw.get("contract") == self.scrm.WECOM_NATIVE_ARRIVAL_CONTRACT):
            return raw

    def post_original(self, message_id, text, *, sender="fixture-seller", advance=1):
        self.source.trade.clock.advance(advance)
        raw = callback(message_id, int(self.source.trade.clock()), sender=sender, text=text)
        raw["data"].update(reply_conversation_id=GROUP, clientMsgId=int(message_id) + 100000)
        assert self.source.submit(raw) == (200, b"ok")
        assert self.source.deliver_once() is True
        return {"event_id": wecom_event_id(BINDING, ACCOUNT, GROUP, message_id),
            "message_id": message_id, "sender_id": sender, "text": text}

    def arrival(self, *, separate_quote=True, arrival_advance=1):
        purchase = self.purchase()
        quote = self.post_original("971002", "选中商品原帖 https://goods.invalid/selected") if separate_quote else None
        arrival = self.post_original("971003", "首次到货触发原帖 https://goods.invalid/arrival", advance=arrival_advance)
        return {"purpose": "same_day_arrival", "contract": copy.deepcopy(ARRIVAL_CONTRACT),
            "action": {"action_key": "c" * 64, "route": self.route, "operation": "native_mention_and_quote",
                "mention_member_ids": ["fixture-buyer"], "quote": quote or arrival,
                "text": "已核实本群新到货，请核对这条商品原帖。"},
            "decision": {"kind": "same_day_arrival", "purchase_event_id": purchase["decision"]["purchase_event_id"],
                "arrival_event_id": arrival["event_id"], "condition_version": 1,
                "reply_text_version": {"group": 0, "global": 0}, "target": copy.deepcopy(self.target)}}

    def pending_reply(self, message_id, *, sender):
        self.source.trade.clock.advance(1)
        raw = callback("971004", int(self.source.trade.clock()), text="1", sender=sender)
        raw["data"].update(reply_conversation_id=GROUP, clientMsgId=1071004,
            quote={"fields": [{"number": 2, "utf8": str(int(message_id) + 100000)}], "display_text": "1"})
        assert self.source.submit(raw) == (200, b"ok")


@pytest.fixture
def arrival_native(wecom_workbench, tmp_path):
    return ArrivalNativeHarness(*wecom_workbench, tmp_path)


class CorrectionNativeHarness(NativeHarness):
    def __init__(self, source, patch, directory):
        super().__init__(source, patch, directory)
        patch.setenv(PREFIX + "CORRECTION_ENABLED", "true")
        patch.setattr(self.scrm, "WECOM_NATIVE_CORRECTION_SENDER", self.send_provider, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_CORRECTION_VERIFIER", self.verify_provider, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_CORRECTION_CONTRACT", CORRECTION_CONTRACT, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_CORRECTION_TARGET_READER", self.technical, raising=False)
        self.technical_reads = []
        self.technical_hook = None
        self.target = {"member_id": "fixture-seller", "membership_id": "membership:fixture-seller",
            "target_epoch": "correction-epoch", "target_revision": "d" * 64,
            "target_proof": {"roster_source": self.proof_source("current-roster"),
                "mentions_source": self.proof_source("mention-permissions"),
                "roster_digest": "06be5e006650743e2f74f36a5138150109232d39b3f0b5572df4e3205006b47b",
                "mentions_digest": "3086a4e4867c92abe1c241dd4b875de9ed8939da65c21b6a6efc9ea512689767"}}

    @staticmethod
    def proof_source(identity):
        return {"id": identity, "domain": "synthetic", "version": "correction-v1", "dataset_id": identity + "-dataset"}

    technical = ArrivalNativeHarness.technical
    post_original = ArrivalNativeHarness.post_original
    pending_reply = ArrivalNativeHarness.pending_reply

    def send_provider(self, session, request):
        self.calls.append(copy.deepcopy(request))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return {"request": copy.deepcopy(request), "client_id": session[0],
            "contract": copy.deepcopy(self.scrm.WECOM_NATIVE_CORRECTION_CONTRACT),
            "status": self.outcome, "receipt_id": "correction-receipt:" + request["action"]["action_key"]}

    def verify_provider(self, raw, session, request):
        if (isinstance(raw, dict) and raw.get("request") == request and raw.get("client_id") == session[0]
                and raw.get("contract") == self.scrm.WECOM_NATIVE_CORRECTION_CONTRACT):
            return raw

    def correction(self):
        quote = self.post_original("971005", "出售手机，请到外部群扫码购买")
        return {"purpose": CORRECTION_PURPOSE, "contract": copy.deepcopy(CORRECTION_CONTRACT),
            "action": {"action_key": "e" * 64, "route": self.route, "operation": "native_mention_and_quote",
                "mention_member_ids": [quote["sender_id"]], "quote": quote, "text": CORRECTION_TEXT},
            "decision": {"kind": CORRECTION_PURPOSE, "source_event_id": quote["event_id"],
                "violation_reason": "publication_link_missing", "record_version": 1,
                "authorization": {"route_epoch": "correction-epoch", "patrol_activation_id": "patrol-activation",
                    "reminder_activation_id": "reminder-activation", "roster_version": 1,
                    "membership_id": "membership:fixture-seller", "process_activation": "process-activation"},
                "target": copy.deepcopy(self.target)}}


@pytest.fixture
def correction_native(wecom_workbench, tmp_path):
    return CorrectionNativeHarness(*wecom_workbench, tmp_path)


def test_posting_correction_is_separate_member_only_native_combination(correction_native):
    request = correction_native.correction()
    assert correction_native.capabilities(purpose=CORRECTION_PURPOSE, operation="native_mention_and_quote") == (200, {
        "route": correction_native.route, "operations": ["native_mention_and_quote"], "purposes": [CORRECTION_PURPOSE],
        "transport": "scrm_wecom_native", "contract": CORRECTION_CONTRACT, "receiver_visible": False})
    status, receipt = correction_native.request("POST", request)
    assert status == 200 and receipt["status"] == "submitted" and receipt["receiver_visible"] is False
    assert receipt["request"] == request and correction_native.calls == [request]
    assert "merchant_id" not in request["decision"]["target"]
    assert "identity_source" not in request["decision"]["target"]["target_proof"]
    correction_native.patch.setenv(PREFIX + "CORRECTION_ENABLED", "false")
    correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_SENDER", None)
    correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_TARGET_READER", None)
    correction_native.set_state(binding_id="rebound")
    assert correction_native.inspect(request) == correction_native.request("POST", request) == (200, receipt)
    assert len(correction_native.calls) == 1


@pytest.mark.parametrize("missing", ["sender", "verifier", "contract"])
def test_posting_correction_revoked_provider_during_final_target_read_never_submits(correction_native, missing):
    request = correction_native.correction()

    def revoke():
        if len(correction_native.technical_reads) == 4:
            assert correction_native.inspect(request)[1]["status"] == "unknown"
            correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_" + missing.upper(), None)

    correction_native.technical_hook = revoke
    status, receipt = correction_native.request("POST", request)
    assert status == 200 and receipt["status"] == "not_sent"
    assert receipt["reason"] == "native_quote_provider_contract_unverified" and correction_native.calls == []
    assert correction_native.inspect(request) == correction_native.request("POST", request) == (200, receipt)


@pytest.mark.parametrize("surface", ["capabilities", "submission"])
@pytest.mark.parametrize("change", ["purpose", "binding", "client", "lease"])
def test_posting_correction_final_technical_read_cannot_bypass_current_identity_or_purpose(correction_native, surface, change):
    request = correction_native.correction()
    final_read = 1 if surface == "capabilities" else 4

    def revoke():
        if len(correction_native.technical_reads) != final_read:
            return
        if change == "purpose":
            correction_native.patch.setenv(PREFIX + "CORRECTION_ENABLED", "false")
        elif change == "binding":
            correction_native.set_state(binding_id="rebound")
        elif change == "client":
            correction_native.set_state(client_id=CLIENT + 1)
        else:
            correction_native.patch.setattr(correction_native.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)

    correction_native.technical_hook = revoke
    if surface == "capabilities":
        status, result = correction_native.capabilities(purpose=CORRECTION_PURPOSE, operation="native_mention_and_quote")
        assert status == 403 and "error" in result
    else:
        status, receipt = correction_native.request("POST", request)
        assert status == 200 and receipt["status"] == "not_sent"
        assert correction_native.inspect(request) == correction_native.request("POST", request) == (200, receipt)
    assert correction_native.calls == []


@pytest.mark.parametrize("path,value", [
    (("decision", "kind"), "matched"),
    (("decision", "source_event_id"), "different-event"),
    (("decision", "violation_reason"), "publication_link_unknown"),
    (("decision", "record_version"), True),
    (("decision", "record_version"), 0),
    (("decision", "reply_text_version"), {"group": 0, "global": 0}),
    (("decision", "authorization"), None),
    (("decision", "authorization", "extra"), "unexpected"),
    (("decision", "authorization", "route_epoch"), True),
    (("decision", "authorization", "patrol_activation_id"), []),
    (("decision", "authorization", "reminder_activation_id"), ""),
    (("decision", "authorization", "roster_version"), True),
    (("decision", "authorization", "roster_version"), 0),
    (("decision", "authorization", "membership_id"), None),
    (("decision", "authorization", "process_activation"), "space is invalid"),
    (("decision", "target"), None),
    (("decision", "target", "merchant_id"), "business-identity-is-not-this-purpose"),
    (("decision", "target", "member_id"), "fixture-buyer"),
    (("decision", "target", "membership_id"), "different-membership"),
    (("decision", "target", "target_epoch"), "different-epoch"),
    (("decision", "target", "target_revision"), True),
    (("decision", "target", "target_proof", "identity_source"), {"id": "business"}),
    (("decision", "target", "target_proof", "roster_digest"), "invalid"),
    (("decision", "target", "target_proof", "mentions_source"), {"id": "unverified"}),
    (("action", "mention_member_ids"), ["fixture-seller", "fixture-buyer"]),
    (("action", "mention_member_ids"), []),
    (("action", "operation"), "native_quote"),
    (("action", "text"), "老板，这条商品帖不满足要求，请重新发送。"),
    (("action", "text"), CORRECTION_TEXT + " "),
])
def test_posting_correction_wire_requires_exact_decision_authorization_and_member_target(correction_native, path, value):
    request = correction_native.correction()
    target = request
    for field in path[:-1]:
        target = target[field]
    target[path[-1]] = value
    assert correction_native.request("POST", request) == (400, {"error": "native_quote_invalid_fields"})
    assert correction_native.inspect(request) == (404, {"error": "native_quote_not_found"})
    assert correction_native.calls == []


@pytest.mark.parametrize("reason", ["publication_link_missing", "publication_unrelated_promotion"])
def test_posting_correction_only_uses_its_original_not_business_eligibility_or_pending_purchase_reply(correction_native, reason):
    request = correction_native.correction()
    request["decision"]["violation_reason"] = reason
    correction_native.pending_reply(request["action"]["quote"]["message_id"], sender="fixture-buyer")
    status, receipt = correction_native.request("POST", request)
    assert status == 200 and receipt["status"] == "submitted" and correction_native.calls == [request]


@pytest.mark.parametrize("missing", ["permission", "sender", "verifier", "contract", "target_reader"])
def test_posting_correction_permission_and_four_slots_are_independent(correction_native, missing):
    request = correction_native.correction()
    for purpose in ("MATCHED", "ARRIVAL"):
        correction_native.patch.setenv(PREFIX + purpose + "_ENABLED", "true")
        for field, value in {"SENDER": correction_native.send_provider, "VERIFIER": correction_native.verify_provider,
                "CONTRACT": CORRECTION_CONTRACT, "TARGET_READER": correction_native.technical}.items():
            correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_" + purpose + "_" + field, value)
    if missing == "permission":
        correction_native.patch.setenv(PREFIX + "CORRECTION_ENABLED", "false")
        expected = (403, {"error": "native_quote_purpose_not_supported"})
    else:
        correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_" + missing.upper(), None)
        expected = (503, {"error": "native_correction_target_reader_missing" if missing == "target_reader"
            else "native_quote_provider_contract_unverified"})
    assert correction_native.capabilities(purpose=CORRECTION_PURPOSE, operation="native_mention_and_quote") == expected
    assert correction_native.request("POST", request) == expected
    assert correction_native.inspect(request)[0] == 404 and correction_native.calls == []


@pytest.mark.parametrize("change", ["membership", "mentionable", "member_missing", "duplicate_member", "wrong_route"])
def test_posting_correction_current_technical_author_is_rechecked_after_reservation(correction_native, change):
    request = correction_native.correction()

    def technical(route):
        value = correction_native.technical(route)
        if len(correction_native.technical_reads) == 4:
            if change == "membership":
                value["roster"]["members"][1]["membership_id"] = "rejoined-author"
                value["mentions"]["members"][1]["membership_id"] = "rejoined-author"
            elif change == "mentionable":
                value["mentions"]["members"][1]["mentionable"] = False
            elif change == "member_missing":
                value["roster"]["members"].pop()
                value["mentions"]["members"].pop()
            elif change == "duplicate_member":
                value["roster"]["members"].append(copy.deepcopy(value["roster"]["members"][1]))
            else:
                value["route"]["group_id"] = "R:other"
        return value

    correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_TARGET_READER", technical)
    status, receipt = correction_native.request("POST", request)
    assert status == 200 and receipt["status"] == "not_sent"
    assert receipt["reason"] in ("native_correction_target_changed", "native_correction_target_unverified")
    assert correction_native.inspect(request) == correction_native.request("POST", request) == (200, receipt)
    assert correction_native.calls == []


@pytest.mark.parametrize("change", ["purpose", "binding", "client", "lease", "source_text", "source_recovery", "source_status"])
def test_posting_correction_pure_local_tail_follows_final_external_provider(correction_native, change):
    request = correction_native.correction()
    original = correction_native.scrm.native_group_quote_executor()
    changed = []

    def provider():
        value = original.correction_provider()
        if len(correction_native.technical_reads) == 4:
            assert correction_native.inspect(request)[1]["status"] == "unknown"
            changed.append(True)
            if change == "purpose":
                correction_native.patch.setenv(PREFIX + "CORRECTION_ENABLED", "false")
            elif change == "binding":
                correction_native.set_state(binding_id="rebound")
            elif change == "client":
                correction_native.set_state(client_id=CLIENT + 1)
            elif change == "lease":
                correction_native.patch.setattr(correction_native.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
            else:
                with closing(correction_native.scrm.db_connect()) as connection, connection:
                    if change == "source_text":
                        row = connection.execute("SELECT raw_json FROM messages WHERE message_id='971005'").fetchone()
                        raw = json.loads(row[0])
                        raw["data"]["content"] = "changed-after-provider"
                        connection.execute("UPDATE messages SET raw_json=? WHERE message_id='971005'", (json.dumps(raw),))
                    elif change == "source_recovery":
                        row = connection.execute("SELECT payload_json FROM middle_platform_source_outbox WHERE event_id=?",
                            (request["decision"]["source_event_id"],)).fetchone()
                        payload = json.loads(row[0])
                        payload["delivery_mode"] = "recovery"
                        connection.execute("UPDATE middle_platform_source_outbox SET payload_json=? WHERE event_id=?",
                            (json.dumps(payload), request["decision"]["source_event_id"]))
                    else:
                        connection.execute("UPDATE middle_platform_source_outbox SET status='pending' WHERE event_id=?",
                            (request["decision"]["source_event_id"],))
        return value

    executor = type(original)(correction_native.scrm.db_connect, lambda: correction_native.scrm.db_connect(mode="ro"),
        original.identity, original.probe, correction_native.scrm.CONFIG_LOCK,
        correction_provider=provider, correction_target_reader=original.correction_target_reader,
        clock=correction_native.source.trade.clock)
    correction_native.patch.setattr(correction_native.scrm, "native_group_quote_executor", lambda: executor)
    status, receipt = correction_native.request("POST", request)
    assert changed == [True] and status == 200 and receipt["status"] == "not_sent"
    assert correction_native.inspect(request) == correction_native.request("POST", request) == (200, receipt)
    assert correction_native.calls == []


@pytest.mark.parametrize("outcome", ["wrong_author", "wrong_original", "wrong_text", "wrong_authorization", "wrong_client",
    "wrong_contract", "secret", "timeout", "failed", "interrupt"])
def test_posting_correction_finite_receipt_requires_exact_action_and_never_retries(correction_native, outcome):
    request = correction_native.correction()

    def sender(session, body):
        raw = correction_native.send_provider(session, body)
        if outcome == "wrong_author":
            raw["request"]["action"]["quote"]["sender_id"] = "fixture-buyer"
        elif outcome == "wrong_original":
            raw["request"]["action"]["quote"]["text"] = "different-original"
        elif outcome == "wrong_text":
            raw["request"]["action"]["text"] = "different-reminder"
        elif outcome == "wrong_authorization":
            raw["request"]["decision"]["authorization"]["roster_version"] = 2
        elif outcome == "wrong_client":
            raw["client_id"] = CLIENT + 1
        elif outcome == "wrong_contract":
            raw["contract"]["version"] = "different-version"
        elif outcome == "secret":
            raw["receipt_id"] = TOKEN
        return raw

    correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_SENDER", sender)
    correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_VERIFIER", lambda raw, *_arguments: raw)
    if outcome in ("timeout", "interrupt", "failed"):
        correction_native.outcome = {"timeout": TimeoutError(), "interrupt": KeyboardInterrupt(), "failed": "failed"}[outcome]
    if outcome == "interrupt":
        with pytest.raises(KeyboardInterrupt):
            correction_native.request("POST", request)
        status, receipt = correction_native.inspect(request)
        assert receipt["result_at"] is None
    else:
        status, receipt = correction_native.request("POST", request)
    assert status == 200 and receipt["status"] == ("failed" if outcome == "failed" else "unknown")
    assert receipt["receiver_visible"] is False and TOKEN not in str(receipt)
    correction_native.patch.setenv(PREFIX + "CORRECTION_ENABLED", "false")
    correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_SENDER", None)
    correction_native.set_state(binding_id="rebound")
    assert correction_native.inspect(request) == correction_native.request("POST", request) == (200, receipt)
    assert len(correction_native.calls) == 1


@pytest.mark.parametrize("domain", ["synthetic", "provider_verified"])
def test_posting_correction_preserves_declared_finite_contract_without_a_delivery_claim(correction_native, domain):
    request = correction_native.correction()
    contract = {**CORRECTION_CONTRACT, "domain": domain}
    request["contract"] = contract
    correction_native.patch.setattr(correction_native.scrm, "WECOM_NATIVE_CORRECTION_CONTRACT", contract)
    status, receipt = correction_native.request("POST", request)
    assert status == 200 and receipt["status"] == "submitted"
    assert receipt["contract"] == contract and receipt["receiver_visible"] is False


def test_same_day_arrival_native_uses_distinct_persistent_trigger_and_selected_quote(arrival_native):
    request = arrival_native.arrival()
    assert request["decision"]["arrival_event_id"] != request["action"]["quote"]["event_id"]
    assert arrival_native.capabilities(purpose="same_day_arrival", operation="native_mention_and_quote") == (200, {
        "route": arrival_native.route, "operations": ["native_mention_and_quote"], "purposes": ["same_day_arrival"],
        "transport": "scrm_wecom_native", "contract": ARRIVAL_CONTRACT, "receiver_visible": False})
    status, receipt = arrival_native.request("POST", request)
    assert status == 200 and receipt["status"] == "submitted" and receipt["receiver_visible"] is False
    assert receipt["request"] == request and arrival_native.calls == [request]
    arrival_native.patch.setenv(PREFIX + "ARRIVAL_ENABLED", "false")
    arrival_native.patch.setattr(arrival_native.scrm, "WECOM_NATIVE_ARRIVAL_TARGET_READER", None)
    arrival_native.patch.setattr(arrival_native.scrm, "WECOM_NATIVE_ARRIVAL_SENDER", None)
    arrival_native.set_state(binding_id="rebound")
    assert arrival_native.inspect(request) == arrival_native.request("POST", request) == (200, receipt)
    assert len(arrival_native.calls) == 1


@pytest.mark.parametrize("change", ["kind", "settings_version", "extra_decision", "missing_arrival", "missing_target",
    "condition_bool", "condition_zero", "purchase_type", "arrival_type", "same_purchase_arrival", "quote_purchase",
    "reply_group_bool", "reply_global_bool", "reply_extra", "target_extra", "target_proof_extra", "target_revision",
    "mention_seller", "mention_multiple", "operation"])
def test_same_day_arrival_wire_is_strict_and_has_no_first_lookup_settings_version(arrival_native, change):
    request = arrival_native.arrival()
    decision, action = request["decision"], request["action"]
    if change == "kind":
        decision["kind"] = "matched"
    elif change in ("settings_version", "extra_decision"):
        decision["settings_version" if change == "settings_version" else "transition_id"] = 1
    elif change in ("missing_arrival", "missing_target"):
        decision.pop("arrival_event_id" if change == "missing_arrival" else "target")
    elif change in ("condition_bool", "condition_zero"):
        decision["condition_version"] = True if change == "condition_bool" else 0
    elif change in ("purchase_type", "arrival_type"):
        decision["purchase_event_id" if change == "purchase_type" else "arrival_event_id"] = True
    elif change == "same_purchase_arrival":
        decision["arrival_event_id"] = decision["purchase_event_id"]
    elif change == "quote_purchase":
        decision["purchase_event_id"] = action["quote"]["event_id"]
    elif change in ("reply_group_bool", "reply_global_bool", "reply_extra"):
        decision["reply_text_version"][{"reply_group_bool": "group", "reply_global_bool": "global", "reply_extra": "other"}[change]] = True
    elif change == "target_extra":
        decision["target"]["approved"] = True
    elif change == "target_proof_extra":
        decision["target"]["target_proof"]["verified"] = True
    elif change == "target_revision":
        decision["target"]["target_revision"] = "unverified"
    elif change in ("mention_seller", "mention_multiple"):
        action["mention_member_ids"] = ["fixture-seller"] if change == "mention_seller" else ["fixture-buyer", "fixture-seller"]
    else:
        action["operation"] = "native_quote"
    assert arrival_native.request("POST", request) == (400, {"error": "native_quote_invalid_fields"})
    assert arrival_native.inspect(request)[0] == 404 and arrival_native.calls == []


@pytest.mark.parametrize("missing", ["enabled", "sender", "verifier", "contract", "target_reader"])
def test_same_day_arrival_permission_and_four_slots_do_not_fall_back_to_other_purposes(arrival_native, missing):
    request = arrival_native.arrival()
    for suffix, value in {"SENDER": arrival_native.send_provider, "VERIFIER": arrival_native.verify_provider,
            "CONTRACT": ARRIVAL_CONTRACT, "TARGET_READER": arrival_native.technical}.items():
        arrival_native.patch.setattr(arrival_native.scrm, "WECOM_NATIVE_MATCHED_" + suffix, value)
    arrival_native.patch.setenv(PREFIX + "MATCHED_ENABLED", "true")
    if missing == "enabled":
        arrival_native.patch.delenv(PREFIX + "ARRIVAL_ENABLED")
        expected = (403, {"error": "native_quote_purpose_not_supported"})
    else:
        arrival_native.patch.setattr(arrival_native.scrm, "WECOM_NATIVE_ARRIVAL_" + missing.upper(), None)
        expected = (503, {"error": "native_arrival_target_reader_missing" if missing == "target_reader"
            else "native_quote_provider_contract_unverified"})
    assert arrival_native.capabilities(purpose="same_day_arrival", operation="native_mention_and_quote") == expected
    assert arrival_native.request("POST", request) == expected
    assert arrival_native.inspect(request)[0] == 404 and arrival_native.calls == []


@pytest.mark.parametrize("role", ["purchase", "arrival", "quote"])
@pytest.mark.parametrize("corruption", ["unaccepted", "raw_text", "raw_history"])
def test_same_day_arrival_independently_checks_each_persistent_source(arrival_native, role, corruption):
    request = arrival_native.arrival()
    event_id = request["action"]["quote"]["event_id"] if role == "quote" else request["decision"][role + "_event_id"]
    with closing(arrival_native.scrm.db_connect()) as connection, connection:
        if corruption == "unaccepted":
            connection.execute("UPDATE middle_platform_source_outbox SET status='pending' WHERE event_id=?", (event_id,))
        else:
            row = connection.execute("SELECT message_id FROM middle_platform_source_outbox WHERE event_id=?", (event_id,)).fetchone()
            original = connection.execute("SELECT raw_json FROM messages WHERE message_id=?", (row[0],)).fetchone()
            raw = json.loads(original[0])
            raw["data"]["content" if corruption == "raw_text" else "history"] = "altered" if corruption == "raw_text" else True
            connection.execute("UPDATE messages SET raw_json=? WHERE message_id=?", (json.dumps(raw), row[0]))
    status, result = arrival_native.request("POST", request)
    assert status == 403 and result["error"] in {"native_quote_source_unverified", "native_arrival_purchase_source_unverified",
        "native_arrival_trigger_source_unverified"}
    assert arrival_native.inspect(request)[0] == 404 and arrival_native.calls == []


def test_same_day_arrival_target_cannot_replace_persistent_purchase_buyer(arrival_native):
    request = arrival_native.arrival()
    request["decision"]["target"].update(member_id="fixture-seller", membership_id="membership:fixture-seller")
    request["action"]["mention_member_ids"] = ["fixture-seller"]
    assert arrival_native.request("POST", request) == (403, {"error": "native_arrival_purchase_source_unverified"})
    assert arrival_native.calls == []


@pytest.mark.parametrize("timing", ["same_second", "purchase_previous_day", "now_next_day", "same_day_boundary"])
def test_same_day_arrival_requires_purchase_before_trigger_and_current_beijing_day(arrival_native, timing):
    if timing != "same_second":
        arrival_native.source.trade.clock.now = datetime(2026, 11, 13, 15, 59, 57, tzinfo=timezone.utc).timestamp()
    request = arrival_native.arrival(separate_quote=False, arrival_advance=0 if timing == "same_second" else 1)
    if timing == "purchase_previous_day":
        arrival_native.source.trade.clock.advance(1)
        newer = arrival_native.post_original("971004", "北京时间次日新到货 https://goods.invalid/next-day")
        request["decision"]["arrival_event_id"] = newer["event_id"]
        request["action"]["quote"] = newer
    elif timing == "now_next_day":
        arrival_native.source.trade.clock.advance(1)
    status, result = arrival_native.request("POST", request)
    if timing == "same_day_boundary":
        assert status == 200 and result["status"] == "submitted" and len(arrival_native.calls) == 1
    else:
        assert (status, result) == (403, {"error": "native_arrival_trigger_source_unverified"})
        assert arrival_native.calls == []


def test_same_day_arrival_selected_quote_can_precede_purchase_and_be_from_previous_day(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    source.trade.clock.now = datetime(2026, 11, 12, 15, 59, 55, tzinfo=timezone.utc).timestamp()
    native = ArrivalNativeHarness(source, patch, tmp_path)
    patch.setitem(native.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_START_AT", int(source.trade.clock()) - 10)
    quote = native.post_original("971002", "前一日选中商品原帖 https://goods.invalid/selected")
    source.trade.clock.advance(10)
    request = native.arrival(separate_quote=False)
    request["action"]["quote"] = quote
    status, receipt = native.request("POST", request)
    assert status == 200 and receipt["status"] == "submitted" and native.calls == [request]


@pytest.mark.parametrize("role", ["purchase", "arrival", "quote"])
def test_same_day_arrival_checks_pending_reply_after_last_external_probe(arrival_native, role):
    request = arrival_native.arrival()
    message_id = {"purchase": "971001", "arrival": "971003", "quote": "971002"}[role]
    probes, pending = [], []

    def probe(*arguments, **options):
        probes.append(True)
        if len(probes) == 4:
            assert arrival_native.inspect(request)[1]["status"] == "unknown"
            arrival_native.pending_reply(message_id, sender="fixture-seller" if role == "purchase" else "fixture-buyer")
            pending.append(True)
        return arrival_native.probe(*arguments, **options)

    arrival_native.patch.setattr(arrival_native.scrm, "probe_client", probe)
    status, receipt = arrival_native.request("POST", request)
    assert status == 200 and receipt["status"] == "not_sent" and receipt["reason"] == "native_quote_reply_handoff_pending"
    assert pending == [True] and arrival_native.calls == []
    assert arrival_native.inspect(request) == arrival_native.request("POST", request) == (200, receipt)


@pytest.mark.parametrize("role", ["purchase", "arrival", "quote"])
def test_same_day_arrival_pure_db_tail_checks_all_sources_after_final_provider_read(arrival_native, role):
    request = arrival_native.arrival()
    original = arrival_native.scrm.native_group_quote_executor()
    after_technical, pending = [], []
    message_id = {"purchase": "971001", "arrival": "971003", "quote": "971002"}[role]

    def probe(*arguments):
        assert not pending
        return original.probe(*arguments)

    def technical(route):
        assert not pending
        return arrival_native.technical(route)

    def provider():
        assert not pending
        value = original.arrival_provider()
        if len(arrival_native.technical_reads) == 4:
            after_technical.append(True)
            if len(after_technical) == 3:
                assert arrival_native.inspect(request)[1]["status"] == "unknown"
                arrival_native.pending_reply(message_id, sender="fixture-seller" if role == "purchase" else "fixture-buyer")
                pending.append(True)
        return value

    executor = type(original)(arrival_native.scrm.db_connect, lambda: arrival_native.scrm.db_connect(mode="ro"),
        original.identity, probe, arrival_native.scrm.CONFIG_LOCK, provider=original.provider,
        matched_provider=original.matched_provider, target_reader=original.target_reader,
        arrival_provider=provider, arrival_target_reader=technical, clock=arrival_native.source.trade.clock)
    arrival_native.patch.setattr(arrival_native.scrm, "native_group_quote_executor", lambda: executor)
    status, receipt = arrival_native.request("POST", request)
    assert status == 200 and receipt["status"] == "not_sent" and receipt["reason"] == "native_quote_reply_handoff_pending"
    assert pending == [True] and arrival_native.calls == []
    assert arrival_native.inspect(request) == arrival_native.request("POST", request) == (200, receipt)


def test_same_day_arrival_interruption_preserves_unknown_and_original_key_without_current_providers(arrival_native):
    request = arrival_native.arrival()
    arrival_native.outcome = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        arrival_native.request("POST", request)
    status, receipt = arrival_native.inspect(request)
    assert status == 200 and receipt["status"] == "unknown" and receipt["result_at"] is None
    arrival_native.patch.setenv(PREFIX + "ARRIVAL_ENABLED", "false")
    arrival_native.patch.setattr(arrival_native.scrm, "WECOM_NATIVE_ARRIVAL_SENDER", None)
    arrival_native.patch.setattr(arrival_native.scrm, "WECOM_NATIVE_ARRIVAL_TARGET_READER", None)
    arrival_native.set_state(binding_id="rebound")
    assert arrival_native.request("POST", request) == (200, receipt)
    changed = copy.deepcopy(request)
    changed["decision"]["condition_version"] = True
    assert arrival_native.request("POST", changed) == (409, {"error": "native_quote_action_conflict"})
    assert len(arrival_native.calls) == 1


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


@pytest.mark.parametrize("foreign", ["same_day_arrival", "patrol", "targeted_group_message", "native_mention_and_quote"])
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
