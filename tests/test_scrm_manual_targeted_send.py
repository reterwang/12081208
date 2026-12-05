"""Independent machine authorization and durable single-member command boundaries."""

import hashlib
import json
from contextlib import closing
from urllib.parse import urlencode
from uuid import uuid4

import pytest

from tests.test_workbench_connectivity_manual_targeted import (
    MACHINE_PATH, PREFIX, TEXT, TOKEN, targeted,
)
from tests.test_wecom_workbench_ingress import CLIENT, GROUP, wecom_workbench


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def action_for(case):
    sources = {name: {"id": identity, "domain": "synthetic", "version": "v1", "dataset_id": identity + "-dataset"}
               for name, identity in (("roster_source", "current-roster"), ("mentions_source", "mention-permissions"),
                                      ("identity_source", "business-identity"))}
    sources["identity_source"]["version"] = "business-mapping-v1"
    return {**case.route, "operator": case.native.actor, "role": "admin", "request_id": str(uuid4()),
            "kind": "targeted_group_message", "text": TEXT, "expires_at": int(case.clock()) + 30,
            "merchant_id": "registered-two", "member_id": "native-two", "membership_id": "membership-two",
            "target_revision": "a" * 64, "target_epoch": "synthetic-whitelist-epoch",
            "target_proof": {**sources, "roster_digest": digest(sorted(
                (member["member_id"], member["membership_id"]) for member in case.members)),
                "mentions_digest": digest(sorted((member["member_id"], member["membership_id"], member["mentionable"])
                                                  for member in case.mentions))}}


def machine(case, method, action, **options):
    if method == "GET":
        fields = {field: action[field] for field in ("scope", "account_id", "binding_id", "group_id", "operator", "role", "request_id")}
        return case.native.request(method, MACHINE_PATH + "?" + urlencode(fields), token=TOKEN, **options)
    return case.native.request(method, MACHINE_PATH, token=options.pop("token", TOKEN), payload=action, **options)


def test_targeted_machine_alone_emits_one_original_member_and_persists_a_readonly_receipt(targeted):
    action = action_for(targeted)
    assert machine(targeted, "GET", action) == (404, {"error": "manual_targeted_not_found"})
    with closing(targeted.scrm.db_connect()) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='manual_group_targeted'").fetchone() is None
    targeted.native.vendor_result["credentials"] = {"machine": TOKEN}
    status, record = machine(targeted, "POST", action)
    assert status == 200 and record["status"] == "submitted" and record["receiver_visible"] is False
    assert record["raw_result"]["credentials"] == "[redacted]"
    assert targeted.native.calls == [(11069, {"conversation_id": GROUP, "content": TEXT, "at_list": ["native-two"]},
                                      {"client_id": CLIENT, "bound_only": True})]
    targeted.patch.setattr(targeted.scrm, "MANUAL_TARGETED_READER", None)
    targeted.patch.setattr(targeted.scrm, "MANUAL_TARGETED_RECEIPT_VERIFIER", None)
    assert machine(targeted, "GET", action) == machine(targeted, "POST", action) == (200, record)
    for field, value in {"member_id": "native-one", "membership_id": "different-generation", "merchant_id": "registered-one",
                         "target_revision": "b" * 64, "text": "different text"}.items():
        assert machine(targeted, "POST", {**action, field: value}) == (409, {"error": "manual_targeted_request_conflict"})
    assert len(targeted.native.calls) == 1 and targeted.mapping_reads == []


@pytest.mark.parametrize("scenario,reason", [("disabled", "manual_targeted_disabled"), ("key", "manual_targeted_unauthorized"),
    ("shared-key-path", "manual_targeted_key_unavailable"), ("shared-key-content", "manual_targeted_key_unavailable"),
    ("scope", "manual_targeted_route_mismatch"), ("account", "manual_targeted_route_mismatch"),
    ("binding", "manual_targeted_binding_unverified"), ("group", "manual_targeted_route_not_allowed"),
    ("operator", "manual_targeted_operator_not_allowed"), ("reader", "manual_targeted_reader_missing"),
    ("contract", "manual_targeted_receipt_contract_unverified"), ("session", "manual_targeted_binding_unverified"),
    ("permission", "manual_targeted_target_changed"), ("rejoined", "manual_targeted_target_changed"),
    ("incomplete", "manual_targeted_target_unverified"), ("source", "manual_targeted_target_changed"),
    ("origin", "manual_targeted_requires_machine_loopback"), ("peer", "manual_targeted_requires_machine_loopback"),
    ("read-only", "local_inbox_read_only")])
def test_independent_targeted_gates_cannot_inherit_notice_authority(targeted, scenario, reason):
    action, options = action_for(targeted), {}
    if scenario == "disabled":
        targeted.patch.setenv(PREFIX + "ENABLED", "false")
        targeted.patch.setenv("MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_ENABLED", "true")
    elif scenario == "key":
        options["token"] = "another-machine-key"
    elif scenario == "shared-key-path":
        targeted.patch.setenv("MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_KEY_FILE", str(targeted.key_file))
    elif scenario == "shared-key-content":
        other = targeted.directory / "duplicated-key.key"
        other.write_text(TOKEN, encoding="ascii")
        targeted.patch.setenv("MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_KEY_FILE", str(other))
    elif scenario in {"scope", "account", "operator"}:
        action[{"scope": "scope", "account": "account_id", "operator": "operator"}[scenario]] = "different"
    elif scenario == "binding":
        targeted.native.set_state(binding_id="another-binding")
    elif scenario == "group":
        action["group_id"] = "R:other-group"
    elif scenario == "reader":
        targeted.patch.setattr(targeted.scrm, "MANUAL_TARGETED_READER", None)
    elif scenario == "contract":
        targeted.patch.setattr(targeted.scrm, "MANUAL_TARGETED_RECEIPT_VERIFIER", None)
    elif scenario == "session":
        assert targeted.source.submit({"type": 11027}) == (200, b"ok")
    elif scenario == "permission":
        targeted.mentions[1]["mentionable"] = False
    elif scenario == "rejoined":
        targeted.members[1]["membership_id"] = targeted.mentions[1]["membership_id"] = "second-join"
    elif scenario in {"incomplete", "source"}:
        roster = targeted.proof(targeted.route, {})["roster"]
        if scenario == "incomplete":
            roster["complete"] = False
        else:
            roster["source"]["version"] = "new-roster-version"
        targeted.scrm_changes["roster"] = roster
    elif scenario == "origin":
        options["headers"] = [("Origin", "http://127.0.0.1")]
    elif scenario == "peer":
        options["peer"] = "192.0.2.9"
    else:
        targeted.patch.setenv("SCRM_TRADE_INBOX_LOCAL_READ_ONLY", "1")
    assert machine(targeted, "POST", action, **options)[1] == {"error": reason}
    assert targeted.native.calls == [] and targeted.mapping_reads == []


@pytest.mark.parametrize("change", ["unchanged", "permission-revoked", "rejoined", "wrong-route"])
def test_scrm_last_independent_target_check_covers_changes_after_durable_reservation(targeted, change):
    action = action_for(targeted)

    def last_technical_read():
        if len(targeted.scrm_reads) == 4:
            assert machine(targeted, "GET", action)[1]["status"] == "unknown"
            if change == "permission-revoked":
                targeted.mentions[1]["mentionable"] = False
            elif change == "rejoined":
                targeted.members[1]["membership_id"] = targeted.mentions[1]["membership_id"] = "last-second-join"
            elif change == "wrong-route":
                targeted.scrm_changes["route"] = {**targeted.route, "binding_id": "other-binding"}

    targeted.scrm_hook = last_technical_read
    status, record = machine(targeted, "POST", action)
    assert len(targeted.scrm_reads) == 4
    assert status == 200 and record["status"] == ("submitted" if change == "unchanged" else "not_submitted")
    assert len(targeted.native.calls) == int(change == "unchanged")
    assert machine(targeted, "GET", action) == machine(targeted, "POST", action) == (200, record)


@pytest.mark.parametrize("outcome", ["ambiguous", "wrong-target", "wrong-content", "timeout", "rejected"])
def test_targeted_provider_result_never_turns_an_unverified_receipt_into_delivery(targeted, outcome):
    action = action_for(targeted)
    if outcome == "ambiguous":
        targeted.native.vendor_result = {"code": 0, "success": True}
    elif outcome == "wrong-target":
        targeted.native.vendor_result["at_list"] = ["native-one"]
    elif outcome == "wrong-content":
        targeted.native.vendor_result["content"] = "another message"
    elif outcome == "timeout":
        targeted.native.vendor_result = TimeoutError("unknown fixture transport outcome")
    else:
        targeted.native.vendor_result["decision"] = "failed"
    status, record = machine(targeted, "POST", action)
    assert status == 200 and record["status"] == ("failed" if outcome == "rejected" else "unknown")
    assert record["receiver_visible"] is False
    assert machine(targeted, "GET", action) == machine(targeted, "POST", action) == (200, record)
    assert len(targeted.native.calls) == 1


@pytest.mark.parametrize("phase", ["reserved", "called"])
def test_scrm_interruption_keeps_the_original_durable_action_get_only(targeted, phase):
    action = action_for(targeted)
    original = targeted.scrm.manual_targeted_executor

    def interrupted_executor():
        executor = original()
        if phase == "called":
            command = executor.command

            def interrupted(*args):
                command(*args)
                raise KeyboardInterrupt

            executor.command = interrupted
        else:
            probe = executor.probe
            probes = []

            def interrupted(*args):
                probes.append(True)
                if len(probes) == 2:
                    raise KeyboardInterrupt
                return probe(*args)

            executor.probe = interrupted
        return executor

    targeted.patch.setattr(targeted.scrm, "manual_targeted_executor", interrupted_executor)
    with pytest.raises(KeyboardInterrupt):
        machine(targeted, "POST", action)
    targeted.patch.setattr(targeted.scrm, "manual_targeted_executor", original)
    targeted.patch.setattr(targeted.scrm, "MANUAL_TARGETED_READER", None)
    status, record = machine(targeted, "GET", action)
    assert status == 200 and record["status"] == "unknown"
    assert machine(targeted, "POST", action) == (200, record)
    assert len(targeted.native.calls) == int(phase == "called")
