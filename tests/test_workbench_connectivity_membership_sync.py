"""Trusted membership changes, standard full runtime and connected action review."""
import copy
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Thread
import urllib.request

import pytest
from werkzeug.serving import make_server

from middle_platform.contracts import JsonEndpoint, SemanticTradeBackend
from middle_platform.server import create_app
from middle_platform.workbench import create_app as create_workbench
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, BUYER, GROUP, ORIGIN, _LocalResponse, wecom_workbench


PASSWORD = "synthetic-membership-password"


class MembershipPlatform:
    def __init__(self, clock, route):
        self.clock, self.route = clock, route
        self.requests, self.executions = [], []
        self.applied = {}
        self.inspection = "unknown"
        self.change = {"id": "native-membership-change-01", "revision": 10}
        self.after_resolve = None
        self.read_error = None
        self.receipt_change = None
        self.execute_applies = True
        self.execute_state = "unknown"
        self.execute_error = None
        self.after_inspect = None
        self.member = {"approved": True, "merchant_id": "membership-merchant", "membership_verified": True,
                       "membership_state": "left", "sender_id": BUYER, **route}
        self.refresh_evidence()

    def refresh_evidence(self):
        self.member["membership_evidence"] = {
            "target": {**self.route, "sender_id": BUYER, "merchant_id": self.member["merchant_id"]},
            "state": self.member["membership_state"], "current": True,
            "permission_checked": True, "sync_allowed": True,
            "source": {"id": "synthetic-membership-authority", "domain": "synthetic", "dataset_id": "membership-09",
                       "version": "opaque-source-version", "observed_at": self.clock()},
            "source_change": copy.deepcopy(self.change),
        }

    def transport(self, method, path, body, token):
        assert method == "POST" and token == "synthetic-membership-platform-credential"
        self.requests.append((path, copy.deepcopy(body)))
        if path.endswith("/resolve-member"):
            assert body["wechat_id"] == BUYER and body["group_id"] == GROUP
            if self.read_error:
                raise self.read_error
            result = copy.deepcopy(self.member)
            if self.after_resolve:
                self.after_resolve()
            return result
        if path.endswith("/execute"):
            self.executions.append(copy.deepcopy(body))
            key = body["idempotency_key"]
            if self.execute_applies:
                self.applied.setdefault(key, copy.deepcopy(body["payload"]))
            if self.execute_error:
                raise self.execute_error
            return self.receipt(self.execute_state, key, body["payload"])
        assert path.endswith("/inspect"), path
        if isinstance(self.inspection, Exception):
            raise self.inspection
        result = self.receipt(self.inspection, body["action_key"], body["payload"])
        if self.receipt_change:
            self.receipt_change(result)
        if self.after_inspect:
            self.after_inspect()
        return result

    def receipt(self, state, action_key, payload):
        attempt = sum(item["idempotency_key"] == action_key for item in self.executions)
        return {"state": state, "action_key": action_key, "operation": "sync_membership",
            "target": copy.deepcopy(payload["membership_evidence"]["target"]),
            "membership_state": payload["membership_state"], "remove_group_display_only": True,
            "source_change": copy.deepcopy(payload["membership_evidence"]["source_change"]),
            "source": {**payload["membership_evidence"]["source"], "observed_at": self.clock()},
            "attempt": attempt, "receipt_id": f"synthetic-membership-{attempt}-{state}",
            "permission_checked": True, "effect_verified": state == "confirmed",
            "access_token": "never-expose-this-receipt-secret", "vendor_payload": {"password": "do-not-store"}}


class MembershipCase:
    def __init__(self, source, patch, directory):
        self.source, self.case, self.patch = source, source.trade, patch
        self.directory, self.clock = directory, self.case.clock
        self.route = {"scope": self.case.settings.scope, "account_id": ACCOUNT,
                      "binding_id": BINDING, "group_id": GROUP}
        self.platform = MembershipPlatform(self.clock, self.route)
        member_file = directory / "membership.key"
        self.member_key = "synthetic-membership-change-credential"
        member_file.write_text(self.member_key, encoding="utf-8")
        platform_file = directory / "membership-platform.key"
        platform_file.write_text("synthetic-membership-platform-credential", encoding="utf-8")
        route_file = directory / "membership-routes.json"
        route_file.write_text(json.dumps([{"route": self.route, "name": "Synthetic membership group"}]), encoding="utf-8")
        self.settings = replace(self.case.settings, runtime_mode="full", runtime_source="synthetic",
            membership_key_file=str(member_file), wecom_group_mode="production", wecom_group_routes_file=str(route_file),
            send_enabled=True, reply_planning_enabled=False)
        self.backend = SemanticTradeBackend(JsonEndpoint("https://membership.invalid", str(platform_file),
            transport=self.platform.transport), self.settings.scope)
        self.start()
        patch.setattr(urllib.request.OpenerDirector, "open",
                      lambda opener, request, timeout=None: self.loopback(opener, request, timeout))
        self.frontend_app = create_workbench(directory / "connected-membership", mode="connected", remote_url=ORIGIN,
            remote_username=self.settings.operator_id, remote_password_file=self.settings.operator_key_file,
            users={"admin": {"password": PASSWORD, "role": "admin"}})
        self.frontend = self.frontend_app.test_client()
        login = self.frontend.post("/api/session", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 200, login.text
        self.csrf = {"X-CSRF-Token": login.json["csrf"]}
        path = "/api/workbench/wecom-group-whitelist"
        current_response = self.frontend.get(path)
        assert current_response.status_code == 200, current_response.text
        current = current_response.json
        response = self.frontend.put(path, headers=self.csrf, json={"expected_version": current["version"],
            "route_revision": current["route_revision"], "selections": [{"route": self.route, "category": "production"}]})
        assert response.status_code == 200, response.text

    def start(self):
        self.case.application = create_app(self.settings, notifications=self.case.notifications,
            trade_adapters={"backend": self.backend, "messenger": self.case.messenger, "clock": self.clock})
        self.case.settings, self.case.client = self.settings, self.case.application.test_client()
        self.remote_client = self.case.application.test_client()
        self.case.service = self.case.application.extensions["trade_service"]
        self.case.store = self.case.service.store
        self.case.store.clock = self.clock
        self.case.login()

    def loopback(self, opener, request, timeout=None):
        assert request.full_url.startswith(ORIGIN + "/"), request.full_url
        response = self.remote_client.open(request.full_url[len(ORIGIN):], method=request.get_method(),
            data=request.data, headers=dict(request.header_items()))
        return _LocalResponse(response)

    def submit(self, identifier="membership-change-01", **changes):
        self.clock.advance(1)
        self.platform.refresh_evidence()
        event = {"type": "membership.changed", "event_id": identifier, "sender_id": BUYER,
                 "occurred_at": self.clock(), **self.route, **changes}
        response = self.case.client.post("/api/events", json=event,
            headers={"Authorization": "Bearer " + self.member_key})
        assert response.status_code == 202, response.text
        return response.json, event

    def state(self):
        response = self.frontend.get("/api/state")
        assert response.status_code == 200, response.text
        return response.json

    def action(self):
        action, = [item for item in self.state()["actions"] if item["kind"] == "backend"]
        return action

    def inspect(self, action):
        return self.frontend.post("/api/matters/action/" + action["action_key"] + "/inspect", headers=self.csrf,
            json={"expected_version": action["_version"], "reason": "核对原会员同步动作"})

    def retry(self, action, **changes):
        return self.frontend.post("/api/matters/action/" + action["action_key"] + "/decisions", headers=self.csrf,
            json={"expected_version": action["_version"], "decision": "retry", "reason": "按同动作未执行证明办理", **changes})


def test_connected_membership_inspection_uses_the_original_operation_and_target(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit()
    membership.case.worker()
    action = membership.action()
    assert action["state"] == "unknown" and len(membership.platform.applied) == 1
    before = len(membership.platform.requests)
    assert membership.state()["connection"]["mode"] == "connected"
    assert len(membership.platform.requests) == before
    membership.platform.inspection = "confirmed"
    response = membership.inspect(action)
    assert response.status_code == 200, response.text
    request = next(body for path, body in reversed(membership.platform.requests) if path.endswith("/inspect"))
    assert request["operation"] == "sync_membership"
    assert request["action_key"] == action["action_key"]
    assert request["payload"] == action["payload"]
    assert response.json["state"] == "confirmed"
    assert len(membership.platform.executions) == 1
    assert source.rows("middle_platform_outbound") == [] and membership.case.messenger.sends == []


def test_membership_without_authoritative_source_evidence_never_executes(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit(membership_state="joined", source="client-claims-authority")
    membership.platform.member.pop("membership_evidence")
    membership.case.worker()
    state = membership.state()
    assert membership.platform.executions == []
    assert not any(item["kind"] == "backend" for item in state["actions"])
    batch, = state["batches"]
    assert batch["state"] == "blocked"
    assert state["issues"] and source.rows("middle_platform_outbound") == []


def test_one_authoritative_change_keeps_one_action_across_new_event_ids_and_restart(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit()
    membership.case.worker()
    original = membership.action()
    membership.submit("same-change-new-envelope")
    membership.case.worker()
    assert len(membership.platform.executions) == 1
    assert membership.action()["action_key"] == original["action_key"]
    membership.start()
    membership.submit("same-change-after-restart")
    membership.case.worker()
    assert len(membership.platform.executions) == len(membership.platform.applied) == 1
    assert membership.action()["action_key"] == original["action_key"]
    assert {batch["membership_action_key"] for batch in membership.state()["batches"]} == {original["action_key"]}


@pytest.mark.parametrize("change", ["reentered", "identity", "revoked", "read_failed"])
def test_membership_rechecks_current_authority_after_queue_before_execute(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit()

    def change_authority():
        membership.platform.after_resolve = None
        if change == "reentered":
            membership.platform.member["membership_state"] = "joined"
            membership.platform.change = {"id": "native-reentry", "revision": 11}
            membership.platform.refresh_evidence()
        elif change == "identity":
            membership.platform.member["merchant_id"] = "different-merchant"
            membership.platform.refresh_evidence()
        elif change == "revoked":
            membership.platform.member["membership_evidence"]["sync_allowed"] = False
        else:
            membership.platform.read_error = PermissionError("synthetic authority unavailable")

    membership.platform.after_resolve = change_authority
    membership.case.worker()
    assert membership.platform.executions == []
    action = membership.action()
    assert action["state"] == "blocked" and action["outcome"]["reason"] == "membership_changed_before_execution"
    assert action["outcome"].get("definitely_not_sent") is not True
    assert action["outcome"].get("definitely_not_executed") is not True
    assert source.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("change", ["older_revision", "conflicting_revision", "source_changed", "older_observation", "hint_conflict"])
def test_unordered_or_conflicting_membership_changes_cannot_create_another_write(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit()
    membership.case.worker()
    original = membership.action()
    original_observation = membership.platform.member["membership_evidence"]["source"]["observed_at"]
    membership.platform.member["membership_state"] = "joined"
    membership.platform.change = {"id": "native-later-change", "revision": 11}
    hints = {"source_change": {"id": "event-claims-newer", "revision": 12}} if change == "hint_conflict" else {}
    membership.submit("different-membership-envelope", **hints)
    evidence = membership.platform.member["membership_evidence"]
    if change == "older_revision":
        evidence["source_change"]["revision"] = 9
    elif change == "conflicting_revision":
        evidence["source_change"]["revision"] = 10
    elif change == "source_changed":
        evidence["source"]["id"] = "another-authority-with-unrelated-revisions"
    elif change == "older_observation":
        evidence["source"]["observed_at"] = original_observation - 1
    membership.case.worker()
    assert len(membership.platform.executions) == 1
    assert membership.action()["action_key"] == original["action_key"]
    rejected = next(item for item in membership.state()["batches"] if item["events"][0]["event_id"] == "different-membership-envelope")
    assert rejected["state"] == "blocked"


@pytest.mark.parametrize("conflict", ["action", "operation", "target", "source_change", "attempt", "permission"])
def test_membership_inspection_cannot_confirm_a_different_or_unverified_action(wecom_workbench, tmp_path, conflict):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit()
    membership.case.worker()
    action = membership.action()
    membership.platform.inspection = "confirmed"

    def wrong_receipt(result):
        if conflict == "action":
            result["action_key"] = "another-action"
        elif conflict == "operation":
            result["operation"] = "mark_sold"
        elif conflict == "target":
            result["target"]["merchant_id"] = "another-merchant"
        elif conflict == "source_change":
            result["source_change"]["revision"] -= 1
        elif conflict == "attempt":
            result["attempt"] -= 1
        else:
            result["permission_checked"] = False

    membership.platform.receipt_change = wrong_receipt
    response = membership.inspect(action)
    assert response.status_code == 200, response.text
    assert response.json["state"] == "unknown"
    assert response.json["outcome"]["reason"] == "membership_receipt_unverified"
    assert response.json["outcome"].get("definitely_not_executed") is not True
    assert len(membership.platform.executions) == 1


def test_automatic_membership_inspection_keeps_original_safe_receipt_and_same_action_rules(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit()
    membership.case.worker()
    action = membership.action()
    membership.platform.inspection = "confirmed"
    membership.platform.receipt_change = lambda receipt: receipt.update(action_key="another-membership-action")
    membership.case.worker()
    assert membership.action()["state"] == "unknown"
    membership.platform.receipt_change = None
    membership.case.worker()
    current = membership.action()
    assert current["state"] == "confirmed" and current["outcome"]["association_verified"] is True
    detail = membership.frontend.get("/api/matters/action/" + action["action_key"])
    assert detail.status_code == 200, detail.text
    history = [item["data"] for item in detail.json["evidence"] if item["name"] == "membership_receipt"]
    assert {item["phase"] for item in history} == {"execute", "inspect"}
    assert any(item["phase"] == "execute" and item["receipt"]["state"] == "unknown" for item in history)
    assert any(item["phase"] == "inspect" and item["judgment"]["association_verified"] is False for item in history)
    assert any(item["phase"] == "inspect" and item["judgment"]["state"] == "confirmed" for item in history)
    assert "never-expose-this-receipt-secret" not in detail.text
    assert "do-not-store" not in detail.text and "vendor_payload" not in detail.text
    membership.start()
    membership.case.worker()
    assert membership.action()["state"] == "confirmed" and len(membership.platform.executions) == 1


def test_membership_nonexecution_requires_explicit_same_key_retry_contract(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.platform.execute_applies = False
    membership.submit()
    membership.case.worker()
    membership.platform.inspection = "blocked"
    membership.platform.receipt_change = lambda receipt: receipt.update(definitely_not_executed=True, same_key_retry_allowed=False)
    inspected = membership.inspect(membership.action())
    assert inspected.status_code == 200 and inspected.json["state"] == "blocked"
    denied = membership.retry(inspected.json)
    assert denied.status_code == 409, denied.text
    assert membership.action()["state"] == "blocked" and len(membership.platform.executions) == 1
    assert membership.platform.applied == {}


def test_proven_nonexecution_allows_one_reviewed_retry_using_the_original_key(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.platform.execute_applies = False
    membership.submit()
    membership.case.worker()
    original = membership.action()
    membership.platform.inspection = "blocked"
    membership.platform.receipt_change = lambda receipt: receipt.update(definitely_not_executed=True, same_key_retry_allowed=True)
    proof = membership.inspect(original)
    assert proof.status_code == 200 and proof.json["outcome"]["proof_basis"] == "same_action_inspection"
    assert membership.retry(proof.json, expected_version=original["_version"]).status_code == 409
    assert membership.retry(proof.json, reason="").status_code == 400
    reviewed = membership.retry(proof.json)
    assert reviewed.status_code == 200 and reviewed.json["state"] == "queued"
    assert membership.retry(proof.json).status_code == 409
    assert len(membership.platform.executions) == 1
    membership.platform.execute_applies = True
    membership.platform.execute_state = "confirmed"
    membership.case.worker()
    current = membership.action()
    assert current["state"] == "confirmed" and current["attempts"] == 2
    assert {call["idempotency_key"] for call in membership.platform.executions} == {original["action_key"]}
    assert len(membership.platform.applied) == 1
    membership.case.worker()
    membership.start()
    membership.case.worker()
    assert len(membership.platform.executions) == 2 and membership.action()["state"] == "confirmed"


@pytest.mark.parametrize("failure", ["message_proof", "timeout", "bad_structure", "bad_source", "revoked", "reentered"])
def test_bad_inspection_never_authorizes_membership_retry_or_loses_execute_history(wecom_workbench, tmp_path, failure):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit()
    membership.case.worker()
    original = membership.action()
    membership.platform.inspection = "blocked"
    if failure == "message_proof":
        membership.platform.receipt_change = lambda receipt: receipt.update(definitely_not_sent=True, same_key_retry_allowed=True)
    elif failure == "timeout":
        membership.platform.inspection = TimeoutError("private-provider-error")
    elif failure == "bad_structure":
        membership.platform.receipt_change = lambda receipt: receipt.clear()
    elif failure == "bad_source":
        membership.platform.receipt_change = lambda receipt: receipt.update(source={"domain": []})
    elif failure == "revoked":
        membership.platform.member["membership_evidence"]["sync_allowed"] = False
    else:
        membership.platform.member["membership_state"] = "joined"
        membership.platform.change = {"id": "native-reentry", "revision": 11}
        membership.platform.refresh_evidence()
    response = membership.inspect(original)
    assert response.status_code == 200, response.text
    assert response.json["state"] == "unknown"
    assert membership.retry(response.json).status_code == 409
    detail = membership.frontend.get("/api/matters/action/" + original["action_key"])
    history = [entry["data"] for entry in detail.json["evidence"] if entry["name"] == "membership_receipt"]
    assert any(entry["phase"] == "execute" and entry["receipt"]["state"] == "unknown" for entry in history)
    assert len(membership.platform.executions) == len(membership.platform.applied) == 1


def test_revocation_during_inspection_keeps_safe_raw_receipt_without_confirming(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.submit()
    membership.case.worker()
    action = membership.action()
    membership.platform.inspection = "confirmed"
    membership.platform.after_inspect = lambda: membership.platform.member["membership_evidence"].update(sync_allowed=False)
    response = membership.inspect(action)
    assert response.status_code == 200 and response.json["state"] == "unknown"
    detail = membership.frontend.get("/api/matters/action/" + action["action_key"])
    history = [entry["data"] for entry in detail.json["evidence"] if entry["name"] == "membership_receipt"]
    assert any(entry["phase"] == "inspect" and entry["receipt"].get("state") == "confirmed"
               and entry["judgment"]["state"] == "unknown" for entry in history)
    assert "never-expose-this-receipt-secret" not in detail.text and len(membership.platform.executions) == 1


def test_known_newer_membership_revision_prevents_old_action_inspection_and_retry(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.platform.execute_applies = False
    membership.submit()
    membership.case.worker()
    original = membership.action()
    membership.platform.member["membership_state"] = "joined"
    membership.platform.change = {"id": "native-membership-reentry", "revision": 11}
    membership.submit("newer-authoritative-membership-change")
    membership.case.worker()
    assert len(membership.platform.executions) == 2
    membership.platform.member["membership_state"] = "left"
    membership.platform.change = {"id": "native-membership-change-01", "revision": 10}
    membership.platform.refresh_evidence()
    membership.platform.inspection = "blocked"
    membership.platform.receipt_change = lambda receipt: receipt.update(definitely_not_executed=True, same_key_retry_allowed=True)
    current = next(action for action in membership.state()["actions"] if action["action_key"] == original["action_key"])
    checked = membership.inspect(current)
    assert checked.status_code == 200, checked.text
    assert checked.json["state"] == "unknown"
    assert membership.retry(checked.json).status_code == 409
    assert len(membership.platform.executions) == 2 and membership.platform.applied == {}


def test_unrecognized_execute_state_keeps_safe_original_receipt_for_review(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.platform.execute_state = "vendor_pending"
    membership.submit()
    membership.case.worker()
    action = membership.action()
    assert action["state"] == "unknown"
    detail = membership.frontend.get("/api/matters/action/" + action["action_key"])
    receipt, = [entry["data"]["receipt"] for entry in detail.json["evidence"]
                if entry["name"] == "membership_receipt" and entry["data"]["phase"] == "execute"]
    assert receipt["action_key"] == action["action_key"]
    assert receipt["receipt_id"] == "synthetic-membership-1-vendor_pending"
    assert receipt["target"] == action["payload"]["membership_evidence"]["target"]
    assert "state" not in receipt
    assert "never-expose-this-receipt-secret" not in detail.text and "vendor_payload" not in detail.text
    assert len(membership.platform.executions) == len(membership.platform.applied) == 1


def test_concurrent_duplicate_member_events_and_workers_execute_one_action(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    _, event = membership.submit()

    def replay(_index):
        return membership.case.application.test_client().post("/api/events", json=event,
            headers={"Authorization": "Bearer " + membership.member_key})

    with ThreadPoolExecutor(max_workers=3) as executor:
        duplicates = list(executor.map(replay, range(3)))
    assert all(response.status_code == 202 and response.json["status"] == "duplicate" for response in duplicates)
    conflict = membership.case.client.post("/api/events", json={**event, "sender_id": "other-member"},
        headers={"Authorization": "Bearer " + membership.member_key})
    assert conflict.status_code == 409

    def run_worker(_index):
        return membership.case.application.test_client().post("/internal/run", json={"events": []},
            headers=membership.case.token("internal"))

    with ThreadPoolExecutor(max_workers=3) as executor:
        workers = list(executor.map(run_worker, range(3)))
    assert all(response.status_code == 200 for response in workers)
    action = membership.action()
    assert action["state"] == "unknown" and len(membership.platform.executions) == len(membership.platform.applied) == 1
    before = copy.deepcopy(membership.platform.requests)
    for _index in range(2):
        assert membership.frontend.get("/api/matters/action/" + action["action_key"]).status_code == 200
        membership.state()
    assert membership.platform.requests == before
    assert source.rows("middle_platform_outbound") == [] and membership.case.messenger.sends == []


def test_execute_timeout_after_effect_only_inspects_the_same_action_after_restart(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.platform.execute_error = TimeoutError("private-provider-error")
    membership.submit()
    membership.case.worker()
    original = membership.action()
    assert original["state"] == "unknown" and len(membership.platform.applied) == 1
    membership.start()
    membership.case.worker()
    membership.platform.inspection = "confirmed"
    checked = membership.inspect(membership.action())
    assert checked.status_code == 200 and checked.json["state"] == "confirmed", checked.text
    assert checked.json["action_key"] == original["action_key"]
    assert len(membership.platform.executions) == len(membership.platform.applied) == 1
    detail = membership.frontend.get("/api/matters/action/" + original["action_key"])
    assert "private-provider-error" not in detail.text


def test_newer_membership_state_after_nonexecution_proof_prevents_reviewed_retry(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    membership = MembershipCase(source, patch, tmp_path)
    membership.platform.execute_applies = False
    membership.submit()
    membership.case.worker()
    membership.platform.inspection = "blocked"
    membership.platform.receipt_change = lambda receipt: receipt.update(definitely_not_executed=True, same_key_retry_allowed=True)
    proof = membership.inspect(membership.action())
    assert proof.status_code == 200 and proof.json["outcome"]["same_key_retry_allowed"] is True
    membership.platform.member["membership_state"] = "joined"
    membership.platform.change = {"id": "native-member-rejoined", "revision": 11}
    membership.platform.refresh_evidence()
    assert membership.retry(proof.json).status_code == 409
    assert len(membership.platform.executions) == 1 and membership.platform.applied == {}


def exercise_membership_browser(membership, directory):
    membership.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
    server = make_server("127.0.0.1", 0, membership.frontend_app, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    selector = os.environ["ORCA_BROWSER_WORKTREE"]
    artifacts = Path(os.environ.get("ORCA_MEMBERSHIP_EVIDENCE_DIR", directory / "browser-evidence"))
    artifacts.mkdir(parents=True, exist_ok=True)
    page, journal = None, []

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=45,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = json.loads(result.stdout)
        journal.append({"command": arguments[0], "result": reply.get("result"), "error": reply.get("error")})
        assert result.returncode == 0 and reply["ok"], (arguments[0], result.stdout, result.stderr)
        return reply["result"]

    def verify(values):
        expression = "(() => { const body = document.querySelector('#drawer-root').innerText;"
        expression += "for (const text of " + json.dumps(values, ensure_ascii=False) + ") if (!body.includes(text)) throw new Error('missing: ' + text);"
        expression += "if (body.includes('never-expose-this-receipt-secret') || body.includes('do-not-store')) throw new Error('unsafe receipt'); })()"
        browser("eval", "--expression", expression)

    try:
        membership.submit()
        membership.case.worker()
        action = membership.action()
        assert action["state"] == "unknown"
        reads = len(membership.platform.requests)
        page = browser("tab", "create", "--worktree", selector, "--url", origin + "/#records")["browserPageId"]
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        row = '[data-action="record-detail"][data-kind="action"][data-id="' + action["action_key"] + '"]'
        browser("wait", "--selector", row)
        browser("click", "--element", row)
        browser("wait", "--text", "同步结果待核实")
        verify(["会员状态同步", "已离开", "synthetic-membership-authority", "opaque-source-version",
                ACCOUNT, BINDING, GROUP, BUYER, "membership-merchant", "回执历史", "执行提交"])
        assert len(membership.platform.requests) == reads
        browser("screenshot")
        membership.platform.inspection = "confirmed"
        browser("click", "--element", '#drawer-root [data-action="inspect-action"]')
        browser("wait", "--selector", '#modal[open] textarea[name="reason"]')
        browser("fill", "--element", '#modal textarea[name="reason"]', "--value", "核对本次会员状态同步的原动作回执")
        browser("click", "--element", '#modal button[type="submit"]')
        browser("wait", "--text", "同动作效果已核实")
        verify(["同动作效果已核实", "本动作与目标关联已核实", "执行提交", "同动作只读核对", "synthetic-membership-1-confirmed"])
        assert membership.action()["state"] == "confirmed" and len(membership.platform.executions) == 1
        browser("screenshot")
        inspected_reads = len(membership.platform.requests)
        membership.start()
        browser("reload")
        browser("wait", "--selector", row)
        browser("click", "--element", row)
        browser("wait", "--text", "同动作效果已核实")
        verify(["回执历史", "执行提交", "同动作只读核对", "synthetic-membership-1-confirmed"])
        assert len(membership.platform.requests) == inspected_reads
        assert len(membership.platform.executions) == len(membership.platform.applied) == 1
        assert membership.source.rows("middle_platform_outbound") == [] and membership.case.messenger.sends == []
        browser("screenshot")
        return {"browser_page_id": page, "origin": origin, "action_key": action["action_key"],
                "execution_count": len(membership.platform.executions), "effect_count": len(membership.platform.applied)}
    finally:
        try:
            if page:
                browser("tab", "close", "--page", page)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            (artifacts / "membership-browser-log.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_MEMBERSHIP_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
def test_actual_connected_browser_inspects_membership_and_reopens_original_history(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    receipt = exercise_membership_browser(MembershipCase(source, patch, tmp_path), tmp_path)
    artifacts = Path(os.environ.get("ORCA_MEMBERSHIP_EVIDENCE_DIR", tmp_path / "browser-evidence"))
    (artifacts / "membership-browser-receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
