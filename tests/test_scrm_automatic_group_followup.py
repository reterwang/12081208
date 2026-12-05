import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

import pytest

from tests.test_scrm_trade_inbox import LOCAL_HOST, local_request
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, BUYER, CLIENT, GROUP, ORIGIN, _LocalResponse, callback, wecom_workbench


PATH = "/v1/channel/wecom-automatic-group-followup"
PREFIX = "MIDDLE_PLATFORM_AUTOMATIC_GROUP_FOLLOWUP_"
TOKEN = "synthetic-independent-automatic-followup-machine-token"
TEXT = "合成跟进：15 Pro 256G现有1台可供核实"


class FollowupHarness:
    def __init__(self, case, patch, directory):
        self.case, self.patch, self.scrm = case, patch, case.scrm
        self.calls = []
        self.key_file = directory / "automatic-followup.key"
        self.key_file.write_text(TOKEN, encoding="ascii")
        self.target = {"scope": case.trade.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
        for field, value in {"ENABLED": "true", "GROUP": GROUP, "KEY_FILE": str(self.key_file)}.items():
            patch.setenv(PREFIX + field, value)
        patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
        for field, value in {"send_mode": "live", "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
                             "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "", "MIDDLE_PLATFORM_WECOM_SENDER": ""}.items():
            patch.setitem(self.scrm.CONFIG, field, value)
        patch.setattr(self.scrm.AUTH_CONTROLLER, "enabled", True)
        patch.setattr(self.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: True)
        session = getattr(self.scrm, "AUTOMATIC_GROUP_FOLLOWUP_SESSION", None)
        if session is not None:
            patch.setattr(session, "live_since", case.trade.clock() - 1)
        self.state_path = Path(os.environ["SCRM_CLIENT_STATE_FILE"])
        self.state = {**json.loads(self.state_path.read_text(encoding="utf-8")), "updated_at": int(case.trade.clock()) - 1}
        self.set_state()
        patch.setattr(self.scrm, "probe_client", self.probe)
        patch.setattr(self.scrm, "weiling_exec_command", self.command)
        patch.setattr(self.scrm, "AUTOMATIC_GROUP_FOLLOWUP_RECEIPT_VERIFIER", self.fixture_verdict, raising=False)
        self.vendor_result = {"fixture_contract": "test-only-automatic-11029-v1", "type": 11029, "client": CLIENT,
                              "conversation_id": GROUP, "decision": "submitted", "message_id": "fixture-followup-id"}
        previous_upstream = case.open_upstream

        def open_upstream(request, timeout=None):
            if (request.full_url == ORIGIN + "/api/events" and request.get_method() == "POST"
                    and json.loads(request.data).get("type") == "scrm.handoff.probe"):
                response = case.trade.application.test_client().open("/api/events", method="POST", data=request.data,
                                                                     headers=dict(request.header_items()))
                assert response.status_code == 200
                return _LocalResponse(response)
            return previous_upstream(request, timeout)

        patch.setattr(case, "open_upstream", open_upstream)
        assert case.deliver_once() is False
        case.trade.clock.advance(1)

    def probe(self, endpoint, client, *, timeout):
        assert endpoint == self.scrm.CONFIG["wecom_api"] and client == CLIENT
        return {"user_id": ACCOUNT}

    def set_state(self, **changes):
        self.state_path.write_text(json.dumps({**self.state, **changes}), encoding="utf-8")

    def command(self, operation, data, **options):
        self.calls.append((operation, data, options))
        if isinstance(self.vendor_result, BaseException):
            raise self.vendor_result
        return self.vendor_result

    @staticmethod
    def fixture_verdict(result, session, action):
        if (isinstance(result, dict) and result.get("fixture_contract") == "test-only-automatic-11029-v1"
                and result.get("type") == 11029 and result.get("client") == session[0]
                and result.get("conversation_id") == action["group_id"] and result.get("message_id") == "fixture-followup-id"):
            return result.get("decision")

    def source(self, message_id="automatic-source-1", *, text="求购15 Pro 256G 1台", sender=BUYER, timestamp=None, deliver=True):
        original = callback(message_id, int(self.case.trade.clock()) if timestamp is None else timestamp, sender=sender, text=text)
        assert self.case.submit(original) == (200, b"ok")
        if deliver:
            assert self.case.deliver_once() is True
        row = next(row for row in self.case.rows("middle_platform_source_outbox") if row["message_id"] == message_id)
        return self.source_descriptor(row)

    @staticmethod
    def source_descriptor(row):
        payload = json.loads(row["payload_json"])
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        return {"event_id": row["event_id"], "sha256": hashlib.sha256(b"automatic_group_followup/source-v1\x00" + canonical).hexdigest()}

    def action(self, **changes):
        entries = changes.pop("entries", None)
        if entries is None:
            entries = [{"demand_id": "fixture-demand-1", "condition_version": 1, "sources": [self.source()]}]
        return {**self.target, "kind": "automatic_group_followup", "action_key": "a" * 64,
                "merchant_id": "fixture-merchant", "text": TEXT, "entries": entries, **changes}

    def send(self, action, *, token=TOKEN, headers=(), peer="127.0.0.1"):
        return self.request("POST", PATH, headers, token=token, peer=peer, payload=action)

    def inspect(self, action):
        fields = {field: action[field] for field in (*self.target, "kind", "action_key")}
        return self.request("GET", PATH + "?" + urlencode(fields))

    def capability(self):
        return self.request("GET", PATH + "?" + urlencode({**self.target, "kind": "automatic_group_followup"}))

    def request(self, method, path, headers=(), *, token=TOKEN, peer="127.0.0.1", payload=None):
        status, body, _ = local_request(self.scrm, path, (LOCAL_HOST, ("Authorization", "Bearer " + token), *headers),
                                       method=method, payload=payload, peer=peer)
        return status, json.loads(body)


@pytest.fixture
def followup(tmp_path, wecom_workbench):
    return FollowupHarness(*wecom_workbench, tmp_path)


def test_regular_callback_source_reaches_independent_automatic_endpoint_once(followup):
    action = followup.action()
    assert len(followup.case.rows("messages")) == 1
    assert followup.case.rows("middle_platform_source_outbox")[0]["receipt_status"] == "accepted"
    assert followup.capability() == (200, {"available": True, **followup.target, "kind": "automatic_group_followup"})
    assert followup.inspect(action) == (404, {"error": "automatic_followup_not_found"})
    with closing(followup.scrm.db_connect()) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='automatic_group_followups'").fetchone() is None
    status, receipt = followup.send(action)
    assert status == 200 and receipt["status"] == "submitted" and receipt["receiver_visible"] is False
    assert all(receipt[field] == value for field, value in action.items())
    assert followup.calls == [(11029, {"conversation_id": GROUP, "content": TEXT}, {"client_id": CLIENT, "bound_only": True})]
    assert followup.inspect(action) == followup.send(action) == (200, receipt)
    assert len(followup.calls) == 1


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("credential", ["valid", "missing", "relative", "invalid", "non_ascii", "oversized", "directory"])
def test_optional_automatic_credential_does_not_block_current_inbound_handoff(followup, enabled, credential):
    followup.patch.setenv(PREFIX + "ENABLED", "true" if enabled else "false")
    configured = followup.key_file
    if credential == "missing":
        configured = configured.with_name("missing-automatic-purpose.key")
    elif credential == "relative":
        configured = "relative-automatic-purpose.key"
    elif credential == "invalid":
        configured.write_text("invalid key", encoding="ascii")
    elif credential == "non_ascii":
        configured.write_bytes(b"\xff" * 32)
    elif credential == "oversized":
        configured.write_bytes(b"x" * 513)
    elif credential == "directory":
        configured = configured.parent
    followup.patch.setenv(PREFIX + "KEY_FILE", str(configured))

    descriptor = followup.source("independent-inbound-credential-check", deliver=False)
    assert followup.case.deliver_once() is True
    row = next(row for row in followup.case.rows("middle_platform_source_outbox")
               if row["event_id"] == descriptor["event_id"])
    assert row["status"] == row["receipt_status"] == "accepted" and row["attempts"] == 1
    status, response = followup.capability()
    if not enabled:
        assert (status, response) == (403, {"error": "automatic_followup_disabled"})
    elif credential == "valid":
        assert status == 200 and response["available"] is True
    else:
        assert (status, response) == (401, {"error": "automatic_followup_key_unavailable"})
    assert followup.calls == []


@pytest.mark.parametrize("collision", ["same_value", "same_path"])
def test_disabled_automatic_credential_still_rejects_available_collisions(followup, collision):
    followup.patch.setenv(PREFIX + "ENABLED", "false")
    if collision == "same_value":
        followup.key_file.write_text(os.environ["MIDDLE_PLATFORM_API_KEY"], encoding="ascii")
        with pytest.raises(ValueError, match="automatic_followup_key_must_be_independent"):
            followup.scrm.middle_platform_bridge()._source_access(followup.scrm.CONFIG)
    else:
        followup.patch.setenv("MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_ENABLED", "true")
        followup.patch.setenv("MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_KEY_FILE", str(followup.key_file))
        with pytest.raises(Exception) as failure:
            followup.scrm.manual_notice_executor().authorize("Bearer " + TOKEN)
        assert failure.value.code == "manual_notice_key_unavailable" and failure.value.status == 401
    assert followup.calls == []


@pytest.mark.parametrize("gate,reason", [
    ("disabled", "automatic_followup_disabled"), ("no_contract", "automatic_followup_receipt_contract_unverified"),
    ("lease", "automatic_followup_lease_expired"), ("transport", "automatic_followup_transport_disabled"),
    ("binding", "automatic_followup_binding_unverified"), ("offline", "automatic_followup_client_offline"),
    ("scope", "automatic_followup_route_mismatch"), ("group", "automatic_followup_route_not_allowed"),
    ("session", "automatic_followup_binding_unverified"), ("readonly", "local_inbox_read_only"),
    ("token", "automatic_followup_unauthorized"), ("origin", "automatic_followup_requires_machine_loopback"),
    ("peer", "automatic_followup_requires_machine_loopback"),
])
def test_independent_automatic_gates_never_call_provider(followup, gate, reason):
    action, options = followup.action(), {}
    if gate == "disabled":
        followup.patch.delenv(PREFIX + "ENABLED")
    elif gate == "no_contract":
        followup.patch.setattr(followup.scrm, "AUTOMATIC_GROUP_FOLLOWUP_RECEIPT_VERIFIER", None)
    elif gate == "lease":
        followup.patch.setattr(followup.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
    elif gate == "transport":
        followup.patch.setitem(followup.scrm.CONFIG, "send_mode", "dry_run")
    elif gate == "binding":
        followup.set_state(binding_id="different")
    elif gate == "offline":
        followup.patch.setattr(followup.scrm, "probe_client", lambda *_arguments, **_options: {"user_id": "different"})
    elif gate == "scope":
        action["scope"] = "different"
    elif gate == "group":
        action["group_id"] = "R:different"
    elif gate == "session":
        followup.scrm.AUTOMATIC_GROUP_FOLLOWUP_SESSION.observe({"type": 11027})
    elif gate == "readonly":
        followup.patch.setenv("SCRM_TRADE_INBOX_LOCAL_READ_ONLY", "1")
    elif gate == "token":
        options["token"] = "different"
    elif gate == "origin":
        options["headers"] = [("Origin", "http://127.0.0.1")]
    elif gate == "peer":
        options["peer"] = "192.0.2.9"
    status, result = followup.send(action, **options)
    assert status >= 400 and result == {"error": reason}
    assert followup.calls == []


def _replace_payload(followup, action, change, *, rehash=True):
    event_id = action["entries"][0]["sources"][0]["event_id"]
    with closing(followup.scrm.db_connect()) as connection, connection:
        row = dict(connection.execute("SELECT * FROM middle_platform_source_outbox WHERE event_id=?", (event_id,)).fetchone())
        payload = json.loads(row["payload_json"])
        change(payload)
        row["payload_json"] = json.dumps(payload, ensure_ascii=False)
        connection.execute("UPDATE middle_platform_source_outbox SET payload_json=? WHERE event_id=?", (row["payload_json"], event_id))
    if rehash:
        action["entries"][0]["sources"][0] = followup.source_descriptor(row)


@pytest.mark.parametrize("problem", ["hash", "full_payload", "recovery", "unknown_mode", "null_mode", "content", "image", "depth", "bytes"])
def test_complete_accepted_payload_is_independently_bound_and_bounded(followup, problem):
    action = followup.action()
    reason = "automatic_followup_source_unverified"
    if problem == "hash":
        action["entries"][0]["sources"][0]["sha256"] = "0" * 64
    elif problem == "full_payload":
        _replace_payload(followup, action, lambda payload: payload.update(extra_untrusted="changed"), rehash=False)
    elif problem in ("recovery", "unknown_mode", "null_mode"):
        mode = {"recovery": "recovery", "unknown_mode": "live", "null_mode": None}[problem]
        _replace_payload(followup, action, lambda payload: payload.update(delivery_mode=mode))
    elif problem == "content":
        _replace_payload(followup, action, lambda payload: payload["content"].update(text="forged persisted content"))
    elif problem == "image":
        _replace_payload(followup, action, lambda payload: payload["content"].update(media=[{
            "type": "image", "reference": "sha256:" + "a" * 64, "mime_type": "image/png"}]))
        reason = "automatic_followup_image_source_unverified"
    elif problem == "depth":
        nested = "leaf"
        for _index in range(34):
            nested = [nested]
        _replace_payload(followup, action, lambda payload: payload.update(extra=nested))
    else:
        _replace_payload(followup, action, lambda payload: payload.update(extra="x" * (1024 * 1024)))
    assert followup.send(action) == (403, {"error": reason})
    assert followup.calls == []


@pytest.mark.parametrize("field,value", [("client_id", CLIENT + 1), ("sender_id", "forged"), ("receiver_id", "forged"),
                                        ("event_type", 11042), ("content", "forged"), ("direction", "out")])
def test_message_row_evidence_is_required_in_addition_to_accepted_outbox(followup, field, value):
    action = followup.action()
    with closing(followup.scrm.db_connect()) as connection, connection:
        connection.execute(f"UPDATE messages SET {field}=?", (value,))
    assert followup.send(action) == (403, {"error": "automatic_followup_source_unverified"})
    assert followup.calls == []


@pytest.mark.parametrize("field,value", [("client", CLIENT + 1), ("sender", "forged"), ("server_id", "forged"),
                                        ("content", "forged"), ("history", True), ("send_time", 1)])
def test_native_raw_callback_is_verified_independently(followup, field, value):
    action = followup.action()
    with closing(followup.scrm.db_connect()) as connection, connection:
        row = connection.execute("SELECT raw_json FROM messages").fetchone()
        raw = json.loads(row[0])
        (raw if field == "client" else raw["data"])[field] = value
        connection.execute("UPDATE messages SET raw_json=?", (json.dumps(raw),))
    assert followup.send(action) == (403, {"error": "automatic_followup_source_unverified"})
    assert followup.calls == []


def test_every_entry_and_source_is_checked_without_30_second_or_quote_none_restrictions(followup):
    first = followup.source(text="  求购15 Pro 256G 1台\n保留原文  ")
    followup.patch.setitem(followup.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED", True)
    second = followup.source("automatic-source-2", text="1")
    action = followup.action(entries=[{"demand_id": "first", "condition_version": 1, "sources": [first]},
                                      {"demand_id": "second", "condition_version": 2, "sources": [first, second]}])
    with closing(followup.scrm.db_connect()) as connection, connection:
        connection.execute("UPDATE middle_platform_source_outbox SET receipt_status='duplicate'")
        connection.execute("UPDATE messages SET received_at=send_time+40")
    followup.case.trade.clock.advance(40)
    status, receipt = followup.send(action)
    assert status == 200, receipt
    assert receipt["status"] == "submitted"
    assert len(followup.calls) == 1


@pytest.mark.parametrize("change", ["new_source", "raw", "binding"])
def test_after_last_external_probe_database_source_tail_prevents_stale_submission(followup, change):
    action = followup.action()
    calls = []

    def probe(*arguments, **options):
        calls.append(True)
        if len(calls) == 2:
            assert followup.inspect(action)[1]["status"] == "unknown"
            if change == "new_source":
                followup.source("automatic-new-condition", text="现在改为512G", deliver=False)
            elif change == "raw":
                with closing(followup.scrm.db_connect()) as connection, connection:
                    connection.execute("UPDATE messages SET content='changed'")
            else:
                followup.set_state(binding_id="changed")
        return followup.probe(*arguments, **options)

    followup.patch.setattr(followup.scrm, "probe_client", probe)
    status, receipt = followup.send(action)
    expected = {"new_source": "automatic_followup_source_handoff_pending", "raw": "automatic_followup_source_unverified",
                "binding": "automatic_followup_binding_unverified"}[change]
    assert status == 200 and (receipt["status"], receipt["reason"]) == ("not_submitted", expected)
    assert followup.send(action) == followup.inspect(action) == (200, receipt)
    assert followup.calls == []


@pytest.mark.parametrize("outcome,expected", [("code0", "unknown"), ("timeout", "unknown"), ("rejected", "failed"),
                                            ("wrong_group", "unknown"), ("submitted", "submitted")])
def test_unknown_submitted_and_explicit_rejection_never_repeat_after_recreation(followup, outcome, expected):
    action = followup.action()
    if outcome == "code0":
        followup.vendor_result = {"code": 0, "success": True}
    elif outcome == "timeout":
        followup.vendor_result = TimeoutError("synthetic uncertain command")
    elif outcome == "rejected":
        followup.vendor_result["decision"] = "failed"
    elif outcome == "wrong_group":
        followup.vendor_result["conversation_id"] = "R:other"
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(followup.send, [action, action])
    assert first == second and first[0] == 200 and first[1]["status"] == expected
    assert followup.inspect(action) == followup.send(action) == first
    assert len(followup.calls) == 1
    followup.patch.setattr(followup.scrm, "AUTOMATIC_GROUP_FOLLOWUP_RECEIPT_VERIFIER", None)
    followup.set_state(binding_id="different")
    with closing(followup.scrm.db_connect()) as connection, connection:
        connection.execute("DELETE FROM middle_platform_source_outbox")
    assert followup.inspect(action) == followup.send(action) == first


@pytest.mark.parametrize("phase", ["reserved", "command"])
def test_crash_before_or_after_command_keeps_durable_original_unknown(followup, phase):
    action = followup.action()
    executor = followup.scrm.automatic_followup_executor()
    if phase == "reserved":
        previous = executor.probe

        def interrupt(*arguments, **options):
            if followup.inspect(action)[0] == 200:
                raise KeyboardInterrupt
            return previous(*arguments, **options)
        followup.patch.setattr(executor, "probe", interrupt)
    else:
        def interrupt(*arguments, **options):
            followup.command(*arguments, **options)
            raise KeyboardInterrupt
        followup.patch.setattr(followup.scrm, "weiling_exec_command", interrupt)
    with pytest.raises(KeyboardInterrupt):
        executor.send(action, "Bearer " + TOKEN)
    assert followup.inspect(action)[1]["status"] == "unknown"
    assert followup.send(action)[1]["status"] == "unknown"
    assert len(followup.calls) == (phase == "command")


def test_limited_receipt_projection_excludes_private_provider_payloads(followup):
    action = followup.action()
    followup.vendor_result.update(credentials={"token": TOKEN}, private_payload={"full_response": "private"},
                                  message_id="fixture-followup-id", receipt_id=TOKEN, diagnostic="private")
    _, receipt = followup.send(action)
    assert receipt["status"] == "submitted"
    assert receipt["raw_result"] == {field: value for field, value in followup.vendor_result.items()
                                      if field in {"type", "client", "conversation_id", "decision", "message_id"}} | {"receipt_id": "[redacted]"}
    assert TOKEN not in json.dumps(receipt)
    with closing(followup.scrm.db_connect()) as connection:
        assert "private" not in connection.execute("SELECT receipt_json FROM automatic_group_followups").fetchone()[0]


@pytest.mark.parametrize("change", ["operator", "kind", "boolean_version", "duplicate_entry", "duplicate_source", "uppercase_sha", "text_limit", "entry_limit", "source_limit"])
def test_strict_automatic_wire_rejects_whole_action_without_clipping(followup, change):
    action = followup.action()
    if change == "operator":
        action["operator"] = "fabricated"
    elif change == "kind":
        action["kind"] = "group_notice"
    elif change == "boolean_version":
        action["entries"][0]["condition_version"] = True
    elif change == "duplicate_entry":
        action["entries"].append(action["entries"][0])
    elif change == "duplicate_source":
        action["entries"][0]["sources"] *= 2
    elif change == "uppercase_sha":
        action["entries"][0]["sources"][0]["sha256"] = "A" * 64
    elif change == "text_limit":
        action["text"] = "x" * 2001
    elif change == "entry_limit":
        action["entries"] = [{**action["entries"][0], "demand_id": f"demand-{index}"} for index in range(101)]
    else:
        action["entries"][0]["sources"] = [{"event_id": f"event-{index}", "sha256": "a" * 64} for index in range(101)]
    assert followup.send(action) == (400, {"error": "automatic_followup_invalid_fields"})
    assert followup.calls == []


@pytest.mark.parametrize("purpose", ["api", "executor", "manual", "targeted", "native", "test_quote"])
def test_automatic_key_collisions_are_rejected_in_both_directions(followup, purpose):
    if purpose in ("api", "executor"):
        followup.patch.setenv("MIDDLE_PLATFORM_" + ("API_KEY" if purpose == "api" else "EXECUTOR_KEY"), TOKEN)
    else:
        prefix = {"manual": "MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_", "targeted": "MIDDLE_PLATFORM_MANUAL_GROUP_TARGETED_",
                  "native": "MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_", "test_quote": "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_"}[purpose]
        other_file = followup.key_file.with_name(purpose + ".key")
        other_file.write_text(TOKEN, encoding="ascii")
        followup.patch.setenv(prefix + "KEY_FILE", str(other_file))
        followup.patch.setenv(prefix + "ENABLED", "true")
    with pytest.raises(Exception) as failure:
        followup.scrm.automatic_followup_executor().authorize("Bearer " + TOKEN)
    assert failure.value.code == "automatic_followup_key_unavailable"
    if purpose == "api":
        with pytest.raises(ValueError, match="independent"):
            followup.scrm.middle_platform_bridge()._source_access(followup.scrm.CONFIG)
    else:
        followup.patch.setitem(followup.scrm.CONFIG, "MIDDLE_PLATFORM_EXECUTOR_ENABLED", True)
        factory = {"executor": "middle_platform_executor", "manual": "manual_notice_executor", "targeted": "manual_targeted_executor",
                   "native": "native_group_quote_executor", "test_quote": "wecom_test_quote_executor"}[purpose]
        with pytest.raises(Exception) as failure:
            getattr(followup.scrm, factory)().authorize("Bearer " + TOKEN)
        assert failure.value.status == 401
    assert followup.calls == []


def test_same_key_full_action_conflicts_and_auth_only_history(followup):
    action = followup.action()
    status, receipt = followup.send(action)
    assert status == 200
    for field in (*followup.target, "merchant_id", "text", "entries"):
        changed = {**action, field: ([{**action["entries"][0], "condition_version": 2}] if field == "entries"
                                     else "R:different" if field == "group_id" else "different")}
        assert followup.send(changed) == (409, {"error": "automatic_followup_action_conflict"})
    followup.patch.setenv(PREFIX + "GROUP", "R:changed")
    followup.patch.setattr(followup.scrm, "AUTOMATIC_GROUP_FOLLOWUP_RECEIPT_VERIFIER", None)
    assert followup.inspect(action) == (200, receipt)
    assert followup.capability()[0] == 403
    assert len(followup.calls) == 1


def test_second_entry_source_cannot_be_hidden_behind_valid_first_entry(followup):
    first = followup.source()
    second = followup.source("automatic-source-2")
    second["sha256"] = "0" * 64
    action = followup.action(entries=[{"demand_id": "first", "condition_version": 1, "sources": [first]},
                                      {"demand_id": "second", "condition_version": 2, "sources": [second]}])
    assert followup.send(action) == (403, {"error": "automatic_followup_source_unverified"})
    assert followup.calls == []


def test_utf8_request_byte_limit_blocks_whole_valid_shape_without_submitting(followup):
    source = followup.source()
    action = followup.action(text="合" * 2000, entries=[{"demand_id": "demand-" + str(index) + "x" * 400,
        "condition_version": 1, "sources": [source]} for index in range(100)])
    assert len(json.dumps(action, ensure_ascii=False).encode("utf-8")) > 32768
    assert followup.send(action) == (400, {"error": "automatic_followup_invalid_request"})
    with pytest.raises(Exception) as failure:
        followup.scrm.automatic_followup_executor().send(action, "Bearer " + TOKEN)
    assert failure.value.code == "automatic_followup_invalid_fields"
    assert followup.calls == []


def test_pending_other_sender_does_not_block_unrelated_current_source(followup):
    action = followup.action()
    followup.source("automatic-unrelated-source", sender="different-member", deliver=False)
    assert followup.send(action)[1]["status"] == "submitted"
    assert len(followup.calls) == 1


def test_shared_private_key_file_path_is_rejected_by_both_purposes(followup):
    followup.patch.setenv("MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_ENABLED", "true")
    followup.patch.setenv("MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_KEY_FILE", str(followup.key_file))
    for factory in (followup.scrm.automatic_followup_executor, followup.scrm.manual_notice_executor):
        with pytest.raises(Exception) as failure:
            factory().authorize("Bearer " + TOKEN)
        assert failure.value.status == 401
    assert followup.calls == []
