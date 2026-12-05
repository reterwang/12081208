"""An empty connected workbench sends one independently verified native mention."""

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest
from werkzeug.serving import make_server

from middle_platform.server import create_app as create_backend
from middle_platform.workbench_api import create_app
from middle_platform.workbench_group_send import ENTITY, NoticeUnavailable
from tests.test_scrm_manual_group_send import NoticeHarness
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, CLIENT, GROUP, wecom_workbench
from tests.test_workbench_connectivity_manual_notice import (
    REAL_CONNECT, REAL_CREATE_CONNECTION, REAL_RESOLVE, REAL_URL_OPEN, serve,
)
from tests.test_workbench_group_send import PATH, USERS, login, request_for
from tests.test_workbench_wecom_group_whitelist import submission


PREFIX = "MIDDLE_PLATFORM_MANUAL_GROUP_TARGETED_"
MACHINE_PATH = "/v1/channel/wecom-manual-group-targeted"
TOKEN = "synthetic-independent-single-merchant-machine-token"
TEXT = "合成测试：请这位商户核对明天的安排。"


class TargetedCase:
    data_source = "synthetic"

    def __init__(self, source, patch, directory, stack):
        import socket
        import urllib.request

        self.source, self.patch, self.directory, self.stack = source, patch, directory, stack
        self.clock = source.trade.clock
        self.native = NoticeHarness(source, patch, directory)
        self.scrm = source.scrm
        self.route = self.native.target
        self.mapping_reads, self.middle_reads, self.scrm_reads, self.endpoints = [], [], [], []
        self.middle_hook = self.scrm_hook = self.mapping_hook = None
        self.middle_changes, self.scrm_changes = {}, {}
        self.members = [
            {"member_id": "native-one", "membership_id": "membership-one", "nickname": "同名商户", "current": True, "verified": True},
            {"member_id": "native-two", "membership_id": "membership-two", "nickname": "同名商户", "current": True, "verified": True},
            {"member_id": "native-unmapped", "membership_id": "membership-unmapped", "nickname": "普通成员", "current": True, "verified": True},
        ]
        self.mentions = [{"member_id": member["member_id"], "membership_id": member["membership_id"],
                          "mentionable": member["member_id"] != "native-unmapped"} for member in self.members]
        self.mappings = {"native-one": {"merchant_id": "registered-one", "approved": True},
                         "native-two": {"merchant_id": "registered-two", "approved": True},
                         "native-unmapped": {"merchant_id": "", "approved": False, "identity_status": "unmapped"}}
        self.mapping_version = "business-mapping-v1"
        self.key_file = directory / "targeted.key"
        self.key_file.write_text(TOKEN, encoding="ascii")
        for key, value in {"ENABLED": "true", "GROUP": GROUP, "KEY_FILE": str(self.key_file),
                           "OPERATORS": self.native.actor}.items():
            patch.setenv(PREFIX + key, value)
        patch.setenv("MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_ENABLED", "false")
        patch.setattr(self.scrm, "MANUAL_TARGETED_READER", self.read_scrm, raising=False)
        patch.setattr(self.scrm, "MANUAL_TARGETED_RECEIPT_VERIFIER", self.verdict, raising=False)
        self.native.vendor_result = {"fixture_contract": "test-only-11069-v1", "type": 11069, "client": CLIENT,
            "conversation_id": GROUP, "at_list": ["native-two"], "content": TEXT,
            "decision": "submitted", "message_id": "fixture-single-mention-receipt"}
        owner = self

        class CapturingHandler(self.scrm.CallbackHandler):
            def manual_targeted_request(self, parsed):
                owner.endpoints.append((self.command, parsed.path))
                return super().manual_targeted_request(parsed)

        self.ports = set()

        def local_connect(connection, address):
            assert address[0] == "127.0.0.1" and address[1] in self.ports
            return REAL_CONNECT(connection, address)

        def local_resolve(host, port, *args, **kwargs):
            assert host == "127.0.0.1" and (int(port) == 0 or int(port) in self.ports)
            return REAL_RESOLVE(host, port, *args, **kwargs)

        def local_open(opener, request, *args, **kwargs):
            address = urlsplit(request.full_url)
            assert address.hostname == "127.0.0.1" and address.port in self.ports
            return REAL_URL_OPEN(opener, request, *args, **kwargs)

        patch.setattr(socket.socket, "connect", local_connect)
        patch.setattr(socket, "create_connection", REAL_CREATE_CONNECTION)
        patch.setattr(socket, "getaddrinfo", local_resolve)
        patch.setattr(urllib.request.OpenerDirector, "open", local_open)
        self.scrm_origin = serve(stack, ThreadingHTTPServer(("127.0.0.1", 0), CapturingHandler))
        self.ports.add(urlsplit(self.scrm_origin).port)
        self.settings = replace(source.trade.settings, runtime_mode="full", runtime_source="synthetic",
            background_enabled=False, data_dir=str(directory / "targeted-backend"), send_enabled=False,
            wecom_group_mode="production", followup_start_hour=20, followup_end_hour=21,
            manual_group_targeted_enabled=True, manual_group_targeted_url=self.scrm_origin,
            manual_group_targeted_key_file=str(self.key_file))
        self.start()
        patch.setattr(self.scrm.MANUAL_TARGETED_SESSION, "clock", self.clock)
        assert source.submit({"type": 11027}) == (200, b"ok")
        assert self.scrm.MANUAL_TARGETED_SESSION.live_since is None
        assert source.submit({"type": 11026}) == (200, b"ok")
        assert self.scrm.MANUAL_TARGETED_SESSION.live_since == self.clock()

    def source_proof(self, identity, version="v1"):
        return {"id": identity, "domain": "synthetic", "version": version,
                "dataset_id": identity + "-dataset", "observed_at": self.clock()}

    def resolve_member(self, member_id, group_id):
        self.mapping_reads.append(member_id)
        if self.mapping_hook:
            self.mapping_hook(member_id)
        value = self.mappings[member_id]
        if isinstance(value, BaseException):
            raise value
        return {"scope": self.route["scope"], "group_id": group_id, "wechat_id": member_id,
                "data_source": "synthetic", "identity_source": {**self.source_proof("business-identity", self.mapping_version),
                    "current": True}, **copy.deepcopy(value)}

    def proof(self, route, changes):
        return {"route": copy.deepcopy(route), "roster": {"source": self.source_proof("current-roster"),
            "current": True, "complete": True, "members": copy.deepcopy(self.members)},
            "mentions": {"source": self.source_proof("mention-permissions"), "current": True,
                "permission_checked": True, "members": copy.deepcopy(self.mentions)}, **copy.deepcopy(changes)}

    def read_middle(self, route):
        self.middle_reads.append(copy.deepcopy(route))
        if self.middle_hook:
            self.middle_hook()
        return self.proof(route, self.middle_changes)

    def read_scrm(self, route):
        self.scrm_reads.append(copy.deepcopy(route))
        if self.scrm_hook:
            self.scrm_hook()
        return self.proof(route, self.scrm_changes)

    @staticmethod
    def verdict(result, session, action):
        if (isinstance(result, dict) and result.get("fixture_contract") == "test-only-11069-v1"
                and result.get("type") == 11069 and result.get("client") == session[0]
                and result.get("conversation_id") == action["group_id"]
                and result.get("content") == action["text"] and result.get("at_list") == [action["member_id"]]
                and result.get("message_id") == "fixture-single-mention-receipt"):
            return result.get("decision")

    def start(self, *, reader=True):
        self.backend = create_backend(self.settings, manual_target_reader=self.read_middle if reader else None,
            trade_adapters={"backend": self, "clock": self.clock,
                "group_route_reader": lambda: [{"route": self.route, "name": "合成定向授权群"}]})
        self.manager = self.backend.extensions["workbench_bridge"]
        whitelist = self.manager.service.group_whitelist
        if not whitelist.epoch(self.route):
            whitelist.save(submission(whitelist.snapshot(), {GROUP: "production"}), "fixture-admin")
        origin = serve(self.stack, make_server("127.0.0.1", 0, self.backend, threaded=True))
        self.ports.add(urlsplit(origin).port)
        self.frontend_app = create_app(self.directory / "targeted-workbench", mode="connected", remote_url=origin,
            remote_username=self.settings.operator_id, remote_password_file=self.source.trade.credentials["operator"],
            remote_timeout=8, users=USERS)
        self.frontend = self.frontend_app.test_client()
        self.csrf = login(self.frontend, "admin")

    def snapshot(self):
        response = self.frontend.get(PATH)
        assert response.status_code == 200, response.text
        return response.json

    def action(self, merchant="registered-two"):
        target = self.snapshot()["targets"][0]
        member = next(member for member in target["members"] if member["merchant_id"] == merchant)
        return request_for(target, kind="targeted_group_message", merchant_id=merchant, text=TEXT,
                           target_revision=member["target_revision"])

    def send(self, action):
        return self.frontend.post(PATH, headers=self.csrf, json=action)


@pytest.fixture
def targeted(wecom_workbench, tmp_path):
    with ExitStack() as stack:
        yield TargetedCase(*wecom_workbench, tmp_path, stack)


def test_standard_full_empty_connected_ledger_targets_one_current_merchant_and_reads_original_receipt(targeted):
    assert targeted.settings.runtime_mode == "full" and not targeted.settings.manual_group_notice_enabled
    assert not targeted.manager.store.list("demand") and not targeted.manager.store.list("publication")
    preview = targeted.snapshot()
    assert preview["operations"]["targeted_group_message"]["available"] is True
    assert preview["operations"]["group_notice"]["available"] is False
    assert [member["merchant_id"] for member in preview["targets"][0]["members"]] == ["registered-one", "registered-two"]
    assert targeted.native.calls == []
    action = targeted.action()
    targeted.clock.advance(1)
    response = targeted.send(action)
    assert response.status_code == 200, response.text
    record = response.json
    assert record["status"] == "submitted" and record["receiver_visible"] is False, record
    assert record["merchant_id"] == "registered-two" and record["member_id"] == "native-two"
    assert record["membership_id"] == "membership-two" and record["target_revision"] == action["target_revision"]
    assert record["receipt"]["raw_result"]["message_id"] == "fixture-single-mention-receipt"
    assert targeted.native.calls == [(11069, {"conversation_id": GROUP, "content": TEXT, "at_list": ["native-two"]},
                                      {"client_id": CLIENT, "bound_only": True})]
    assert targeted.send(action).json == record
    assert targeted.snapshot()["records"] == [record]
    targeted.start(reader=False)
    assert targeted.snapshot()["records"] == [record]
    assert targeted.send(action).json == record
    assert len(targeted.native.calls) == sum(method == "POST" for method, _path in targeted.endpoints) == 1


@pytest.mark.parametrize("change", ["unchanged", "observation-advanced", "approval-revoked", "mapping-reassigned"])
def test_last_target_source_read_cannot_leave_a_revoked_business_mapping_authorized(targeted, change):
    action = targeted.action()
    expected_read = len(targeted.middle_reads) + 4

    def during_last_technical_read():
        if len(targeted.middle_reads) == expected_read:
            if change == "approval-revoked":
                targeted.mappings["native-two"]["approved"] = False
                targeted.mapping_version = "business-mapping-v2"
            elif change == "mapping-reassigned":
                targeted.mappings["native-two"]["merchant_id"] = "registered-replacement"
                targeted.mapping_version = "business-mapping-v2"
            elif change == "observation-advanced":
                targeted.clock.advance(1)

    targeted.middle_hook = during_last_technical_read
    response = targeted.send(action)
    assert len(targeted.middle_reads) >= expected_read
    if change in {"unchanged", "observation-advanced"}:
        assert response.status_code == 200 and response.json["status"] == "submitted"
        assert len(targeted.native.calls) == 1
    else:
        assert response.status_code in (200, 403, 409), response.text
        assert response.json.get("status") != "submitted", response.json
        assert targeted.native.calls == []


@pytest.mark.parametrize("problem", ["approved-missing", "approved-number", "context", "sender-alias", "identity-source",
    "not-current", "future-observation", "source-domain", "unmapped-without-proof", "known-unapproved-alias", "read-failure"])
def test_unknown_or_duplicate_mapping_on_any_current_member_prevents_a_sendable_preview(targeted, problem):
    member = targeted.mappings["native-unmapped"]
    if problem == "approved-missing":
        member["approved"] = None
    elif problem == "approved-number":
        member["approved"] = 0
    elif problem == "context":
        member["scope"] = "another-scope"
    elif problem == "sender-alias":
        member["sender_id"] = "another-member"
    elif problem == "identity-source":
        member["identity_source"] = None
    elif problem == "not-current":
        member["identity_source"] = {**targeted.source_proof("business-identity"), "current": False}
    elif problem == "future-observation":
        member["identity_source"] = {**targeted.source_proof("business-identity"), "current": True,
                                     "observed_at": targeted.clock() + 1}
    elif problem == "source-domain":
        member["data_source"] = "provider"
    elif problem == "unmapped-without-proof":
        del member["identity_status"]
    elif problem == "known-unapproved-alias":
        member.update(merchant_id="registered-two", approved=False)
    else:
        targeted.mappings["native-unmapped"] = TimeoutError("synthetic source timeout")
    preview = targeted.snapshot()
    assert preview["operations"]["targeted_group_message"]["available"] is False
    assert preview["targets"] == [] and targeted.native.calls == []
    assert targeted.manager.management.list(ENTITY) == []


def test_one_backend_read_per_member_in_each_round_keeps_explicit_known_negatives(targeted):
    targeted.mappings["native-unmapped"] = {"merchant_id": "known-unapproved", "approved": False}
    before = len(targeted.mapping_reads)
    preview = targeted.snapshot()
    reads = targeted.mapping_reads[before:]
    expected = [member["member_id"] for member in targeted.members]
    assert reads[:len(expected)] == reads[len(expected):] == expected
    assert [member["merchant_id"] for member in preview["targets"][0]["members"]] == ["registered-one", "registered-two"]
    assert targeted.native.calls == []


def test_same_current_members_in_a_different_source_order_keep_the_same_sendable_target(targeted):
    def reorder_same_members():
        if len(targeted.middle_reads) % 2 == 0:
            targeted.members.reverse()
            targeted.mentions.reverse()

    targeted.middle_hook = reorder_same_members
    preview = targeted.snapshot()
    assert preview["operations"]["targeted_group_message"]["available"] is True, preview
    target, = preview["targets"]
    member = next(member for member in target["members"] if member["merchant_id"] == "registered-two")
    action = request_for(target, kind="targeted_group_message", merchant_id="registered-two", text=TEXT,
                         target_revision=member["target_revision"])
    refreshed = targeted.snapshot()["targets"][0]
    assert next(member for member in refreshed["members"] if member["merchant_id"] == "registered-two")["target_revision"] == action["target_revision"]
    assert targeted.send(action).json["status"] == "submitted"
    expected = sorted(member["member_id"] for member in targeted.members)
    assert all(sorted(targeted.mapping_reads[start:start + 3]) == expected for start in range(0, len(targeted.mapping_reads), 3))
    assert len(targeted.native.calls) == 1


@pytest.mark.parametrize("phase", ["before-post", "after-post", "middle-writeback"])
def test_original_targeted_request_is_get_only_after_interruption_and_reader_removal(targeted, phase):
    action = targeted.action()
    service = targeted.manager.group_sends
    channel = service.targeted_channel
    request = channel.request

    def interrupted(body, *, submit=False):
        if not submit:
            return request(body)
        if phase == "after-post":
            request(body, submit=True)
        raise NoticeUnavailable("manual_targeted_adapter_outcome_unknown")

    if phase == "middle-writeback":
        def interrupted_writeback(*_args):
            raise KeyboardInterrupt
        targeted.patch.setattr(service, "_finish", interrupted_writeback)
        with pytest.raises(KeyboardInterrupt):
            service.submit(action, {"id": targeted.native.actor, "role": "admin"})
    else:
        targeted.patch.setattr(channel, "request", interrupted)
        assert targeted.send(action).json["status"] == "pending_review"
    before = len(targeted.mapping_reads)
    targeted.start(reader=False)
    targeted.patch.setattr(targeted.scrm, "MANUAL_TARGETED_READER", None)
    assert targeted.send(action).json["status"] == "pending_review"
    record, = targeted.snapshot()["records"]
    assert record["member_id"] == "native-two" and record["target_revision"] == action["target_revision"]
    assert record["status"] == ("pending_review" if phase == "before-post" else "submitted")
    assert len(targeted.mapping_reads) == before
    assert len(targeted.native.calls) == int(phase != "before-post")
    for field, value in {"merchant_id": "registered-one", "target_revision": "b" * 64, "text": "changed"}.items():
        assert targeted.send({**action, field: value}).status_code == 409
    assert len(targeted.native.calls) == int(phase != "before-post")


def test_concurrent_requests_bind_one_original_target_without_a_second_post(targeted):
    action = targeted.action()

    def send(_index):
        client = targeted.frontend_app.test_client()
        return client.post(PATH, headers=login(client, "admin"), json=action)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send, range(2)))
    assert all(response.status_code == 200 for response in responses)
    assert responses[0].json == responses[1].json
    assert responses[0].json["status"] == "submitted"
    assert len(targeted.native.calls) == sum(method == "POST" for method, _path in targeted.endpoints) == 1


@pytest.mark.parametrize("change", ["left", "rejoined", "permission-revoked", "permission-missing", "roster-incomplete",
    "reader-missing", "mapping-reassigned", "duplicate-unapproved", "mapping-unknown"])
def test_changed_preview_is_definitely_unsubmitted_and_can_be_refreshed(targeted, change):
    action = targeted.action()
    if change == "left":
        targeted.members = targeted.members[:1] + targeted.members[2:]
        targeted.mentions = targeted.mentions[:1] + targeted.mentions[2:]
    elif change == "rejoined":
        targeted.members[1]["membership_id"] = "membership-second-join"
        targeted.mentions[1]["membership_id"] = "membership-second-join"
    elif change == "permission-revoked":
        targeted.mentions[1]["mentionable"] = False
    elif change == "permission-missing":
        targeted.mentions.pop(1)
    elif change == "roster-incomplete":
        roster = targeted.proof(targeted.route, {})["roster"]
        targeted.middle_changes["roster"] = {**roster, "complete": False}
    elif change == "reader-missing":
        targeted.manager.group_sends.target_reader = None
    elif change == "mapping-reassigned":
        targeted.mappings["native-two"]["merchant_id"] = "new-stable-merchant"
    elif change == "duplicate-unapproved":
        targeted.mappings["native-unmapped"].update(merchant_id="registered-two", approved=False)
    else:
        targeted.mappings["native-unmapped"] = TimeoutError("synthetic identity source unavailable")
    response = targeted.send(action)
    assert response.status_code == 403, response.text
    assert targeted.manager.management.list(ENTITY) == []
    assert targeted.native.calls == []
    assert not any(method == "POST" for method, _path in targeted.endpoints)
    if change in {"rejoined", "reader-missing"}:
        targeted.manager.group_sends.target_reader = targeted.read_middle
        refreshed = targeted.action()
        if change == "rejoined":
            assert refreshed["target_revision"] != action["target_revision"]
        assert targeted.send(refreshed).json["status"] == "submitted"
        assert len(targeted.native.calls) == 1


@pytest.mark.parametrize("field,value", [("member_id", "native-one"), ("at_list", ["native-one"]),
    ("membership_id", "client-generation"), ("quote", {"message_id": "old"}), ("mentionable", True)])
def test_browser_cannot_supply_a_native_target_or_permission(targeted, field, value):
    action = targeted.action()
    response = targeted.send({**action, field: value})
    assert response.status_code == 400
    assert targeted.manager.management.list(ENTITY) == [] and targeted.native.calls == []
