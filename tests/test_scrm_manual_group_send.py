import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import pytest

from tests.test_scrm_trade_inbox import LOCAL_HOST, local_request
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, CLIENT, GROUP, wecom_workbench


PATH = "/v1/channel/wecom-manual-group-notice"
PREFIX = "MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_"
TOKEN = "synthetic-independent-operations-notice-machine-token"
TEXT = "合成测试：明天上午正常营业"


class NoticeHarness:
    def __init__(self, case, patch, directory):
        self.case, self.patch, self.scrm = case, patch, case.scrm
        self.calls = []
        self.actor = case.trade.settings.operator_id + "/admin"
        self.key_file = directory / "notice.key"
        self.key_file.write_text(TOKEN, encoding="ascii")
        self.target = {"scope": case.trade.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
        self.identity = {"operator": self.actor, "role": "admin"}
        for key, value in {"ENABLED": "true", "GROUP": GROUP, "KEY_FILE": str(self.key_file), "OPERATORS": self.actor}.items():
            patch.setenv(PREFIX + key, value)
        for key, value in {"send_mode": "live", "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
                           "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "", "MIDDLE_PLATFORM_WECOM_SENDER": ""}.items():
            patch.setitem(self.scrm.CONFIG, key, value)
        patch.setattr(self.scrm.AUTH_CONTROLLER, "enabled", True)
        patch.setattr(self.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: True)
        patch.setattr(self.scrm.MANUAL_NOTICE_SESSION, "live_since", case.trade.clock() - 1)
        self.state_path = Path(os.environ["SCRM_CLIENT_STATE_FILE"])
        self.state = {**json.loads(self.state_path.read_text(encoding="utf-8")), "updated_at": int(case.trade.clock()) - 1}
        self.set_state()
        patch.setattr(self.scrm, "probe_client", self.probe)
        patch.setattr(self.scrm, "weiling_exec_command", self.command)
        patch.setattr(self.scrm, "MANUAL_NOTICE_RECEIPT_VERIFIER", self.fixture_verdict)
        self.vendor_result = {"fixture_contract": "test-only-11029-v1", "type": 11029, "client": CLIENT,
                              "conversation_id": GROUP, "decision": "submitted", "message_id": "fixture-vendor-id"}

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
        if (isinstance(result, dict) and result.get("fixture_contract") == "test-only-11029-v1"
                and result.get("type") == 11029 and result.get("client") == session[0]
                and result.get("conversation_id") == action["group_id"] and result.get("message_id") == "fixture-vendor-id"):
            return result.get("decision")

    def action(self, **changes):
        return {**self.target, **self.identity, "request_id": str(uuid4()), "kind": "group_notice", "text": TEXT,
                "expires_at": int(self.case.trade.clock()) + 30, **changes}

    def send(self, action, *, token=TOKEN, headers=(), peer="127.0.0.1"):
        return self.request("POST", PATH, headers, token=token, peer=peer, payload=action)

    def inspect(self, action):
        fields = {field: action[field] for field in (*self.target, *self.identity, "request_id")}
        return self.request("GET", PATH + "?" + urlencode(fields))

    def request(self, method, path, headers=(), *, token=TOKEN, peer="127.0.0.1", payload=None):
        status, body, _ = local_request(self.scrm, path, (LOCAL_HOST, ("Authorization", "Bearer " + token), *headers),
                                       method=method, payload=payload, peer=peer)
        return status, json.loads(body)


@pytest.fixture
def notice(tmp_path, wecom_workbench):
    return NoticeHarness(*wecom_workbench, tmp_path)


def test_manual_endpoint_requires_its_own_explicit_enablement(wecom_workbench):
    case, patch = wecom_workbench
    patch.setenv("SCRM_TRADE_INBOX_ENABLED", "1")
    status, body, _ = local_request(case.scrm, PATH, (LOCAL_HOST,), method="POST", payload={})
    assert (status, json.loads(body)) == (403, {"error": "manual_notice_disabled"})


def test_plain_group_command_persisted_receipt_conflicts_and_replay(notice):
    action = notice.action()
    assert notice.inspect(action) == (404, {"error": "manual_notice_not_found"})
    with closing(notice.scrm.db_connect()) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='manual_group_notices'").fetchone() is None
    notice.vendor_result["credentials"] = {"machine": TOKEN}
    notice.vendor_result["diagnostic"] = "value=" + TOKEN
    status, record = notice.send(action)
    assert status == 200 and record["status"] == "submitted" and record["receiver_visible"] is False
    assert record["raw_result"]["credentials"] == "[redacted]"
    assert record["raw_result"]["diagnostic"] == "value=[redacted]"
    assert notice.calls == [(11029, {"conversation_id": GROUP, "content": TEXT}, {"client_id": CLIENT, "bound_only": True})]
    assert notice.inspect(action) == (200, record)
    assert notice.send(action) == (200, record)
    for field in (*notice.target, "operator", "text"):
        value = "R:other" if field == "group_id" else "different"
        assert notice.send({**action, field: value}) == (409, {"error": "manual_notice_request_conflict"})
    assert len(notice.calls) == 1


@pytest.mark.parametrize("scenario,reason", [
    ("key", "manual_notice_unauthorized"), ("read_only", "local_inbox_read_only"), ("lease", "manual_notice_lease_expired"),
    ("no_contract", "manual_notice_receipt_contract_unverified"), ("binding", "manual_notice_binding_unverified"),
    ("account", "manual_notice_client_offline"), ("expired", "manual_notice_expired"),
    ("operator", "manual_notice_operator_not_allowed"), ("transport", "manual_notice_transport_disabled"),
    ("scope", "manual_notice_route_mismatch"), ("group", "manual_notice_route_not_allowed"),
    ("targeted", "manual_notice_invalid_fields"), ("quote", "manual_notice_invalid_fields"),
    ("origin", "manual_notice_requires_machine_loopback"), ("peer", "manual_notice_requires_machine_loopback"),
    ("disconnect", "manual_notice_binding_unverified"),
])
def test_independent_gates_do_not_issue_11029(notice, scenario, reason):
    action, options = notice.action(), {}
    if scenario == "key":
        options["token"] = "not-authorized"
    elif scenario == "read_only":
        notice.patch.setenv("SCRM_TRADE_INBOX_LOCAL_READ_ONLY", "1")
        notice.patch.setenv("SCRM_TRADE_INBOX_LOCAL_TEST_QUOTE", "1")
    elif scenario == "lease":
        notice.patch.setattr(notice.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
    elif scenario == "no_contract":
        notice.patch.setattr(notice.scrm, "MANUAL_NOTICE_RECEIPT_VERIFIER", None)
    elif scenario == "binding":
        notice.set_state(binding_id="switched")
    elif scenario == "account":
        notice.patch.setattr(notice.scrm, "probe_client", lambda *_args, **_kwargs: {"user_id": "other"})
    elif scenario == "expired":
        action["expires_at"] -= 60
    elif scenario == "operator":
        action["operator"] = "other"
    elif scenario == "transport":
        notice.patch.setitem(notice.scrm.CONFIG, "send_mode", "dry_run")
    elif scenario == "scope":
        action["scope"] = "different"
    elif scenario == "group":
        action["group_id"] = "R:different"
    elif scenario == "targeted":
        action.update(kind="targeted_group_message", merchant_id="merchant")
    elif scenario == "quote":
        action["quote_id"] = "quote"
    elif scenario == "origin":
        options["headers"] = [("Origin", "http://127.0.0.1")]
    elif scenario == "peer":
        options["peer"] = "192.0.2.5"
    elif scenario == "disconnect":
        notice.scrm.MANUAL_NOTICE_SESSION.observe({"type": 11027})
    assert notice.send(action, **options)[1] == {"error": reason}
    assert notice.calls == []


@pytest.mark.parametrize("problem,expected", [("binding", "manual_notice_binding_unverified"),
    ("lease", "manual_notice_lease_expired"), ("expiry", "manual_notice_expired")])
def test_after_reservation_revalidates_state_before_any_submission(notice, problem, expected):
    probes = []
    action = notice.action()

    def probe(*args, **kwargs):
        probes.append(True)
        if len(probes) == 2:
            assert notice.inspect(action)[1]["status"] == "unknown"
            if problem == "binding":
                notice.set_state(weling_user_id="rebound")
            elif problem == "lease":
                notice.patch.setattr(notice.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: False)
            else:
                notice.case.trade.clock.advance(action["expires_at"] - notice.case.trade.clock())
        return notice.probe(*args, **kwargs)

    notice.patch.setattr(notice.scrm, "probe_client", probe)
    status, record = notice.send(action)
    assert status == 200 and (record["status"], record["reason"]) == ("not_submitted", expected)
    assert notice.send(action) == (200, record)
    assert notice.calls == []


@pytest.mark.parametrize("outcome,state", [("ambiguous", "unknown"), ("wrong_group", "unknown"),
                                           ("timeout", "unknown"), ("rejected", "failed")])
def test_concurrent_and_restarted_calls_do_not_send_again(notice, outcome, state):
    action = notice.action()
    if outcome == "timeout":
        notice.vendor_result = TimeoutError("unknown portable transport result")
    elif outcome == "wrong_group":
        notice.vendor_result["conversation_id"] = "R:other"
    elif outcome == "rejected":
        notice.vendor_result["decision"] = "failed"
    else:
        notice.vendor_result = {"code": 200, "success": True}
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(notice.send, [action, action])
    assert first == second and first[0] == 200 and first[1]["status"] == state
    assert first[1]["raw_result"] == (None if outcome == "timeout" else notice.vendor_result)
    assert notice.inspect(action) == notice.send(action) == first
    assert len(notice.calls) == 1


@pytest.mark.parametrize("phase", ["after_reserve", "after_call"])
def test_crash_after_durable_reservation_or_command_never_submits_twice(notice, phase):
    action = notice.action()
    executor = notice.scrm.manual_notice_executor()
    if phase == "after_reserve":
        original_probe = executor.probe

        def probe(*args, **kwargs):
            if notice.inspect(action)[0] == 200:
                raise KeyboardInterrupt
            return original_probe(*args, **kwargs)
        notice.patch.setattr(executor, "probe", probe)
    else:
        def command(*args, **kwargs):
            notice.command(*args, **kwargs)
            raise KeyboardInterrupt
        notice.patch.setattr(notice.scrm, "weiling_exec_command", command)
    with pytest.raises(KeyboardInterrupt):
        executor.send(action, "Bearer " + TOKEN)
    assert notice.inspect(action)[1]["status"] == "unknown"
    assert notice.send(action)[1]["status"] == "unknown"
    assert len(notice.calls) == (phase == "after_call")
