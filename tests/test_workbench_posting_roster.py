"""Offline patrol roster checks for identity, versioning and workbench permissions."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.posting_roster import ROSTER_KIND, PostingRoster
from middle_platform.store import TradeConflict, TradeStore
from middle_platform.wecom_group_whitelist import WeComGroupWhitelist
from middle_platform.workbench_api import create_app
from tests.test_workbench_end_to_end import connected


PATH = "/api/workbench/wecom-patrol-members"
BRIDGE_PATH = "/api/workbench/bridge/wecom-patrol-members"
USERS = {role: {"password": "test-" + role, "role": role} for role in ("admin", "operator", "reply_admin")}
ACCOUNT, BINDING, GROUP = "receiver", "binding", "R:authorized-patrol"
EMPLOYEE, MERCHANT = "member-employee", "member-merchant"


def route(scope):
    return {"scope": scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}


def route_settings(settings):
    return replace(settings, posting_account_id=ACCOUNT, posting_binding_id=BINDING, posting_group_id=GROUP)


def member(member_id, membership_id, **fields):
    return {"member_id": member_id, "membership_id": membership_id, "nickname": "同名",
            "current": True, "verified": True, **fields}


class Reader:
    def __init__(self, scope):
        self.route = route(scope)
        self.members = [member(EMPLOYEE, "employee-join"), member(MERCHANT, "merchant-join")]
        self.available = True

    def __call__(self, route):
        if not self.available:
            raise IntegrationUnavailable("offline fixture unavailable")
        return {"route": dict(self.route), "members": self.members}


def confirmation(snapshot, employee_ids=()):
    return {"route": snapshot["route"], "roster_revision": snapshot["roster_revision"],
            "expected_version": snapshot["version"], "employee_ids": list(employee_ids)}


def login(client, role, password=None):
    result = client.post("/api/session", json={"username": role, "password": password or USERS[role]["password"]})
    assert result.status_code == 200
    return {"X-CSRF-Token": result.json["csrf"]}


@pytest.fixture
def roster_case(tmp_path):
    scope = "test-patrol"
    clock = SimpleNamespace(now=1_800_000_000)

    def now():
        return clock.now

    settings = route_settings(Settings(scope=scope))
    store = TradeStore(tmp_path / "patrol.sqlite3", scope, clock=now)
    trade = SimpleNamespace(settings=settings, store=store, clock=now, group_whitelist=WeComGroupWhitelist(store, now))
    reader = Reader(scope)
    return SimpleNamespace(roster=PostingRoster(trade, reader), reader=reader, clock=clock, trade=trade)


def test_roles_only_apply_to_new_messages_with_the_reviewed_current_membership(roster_case):
    roster, reader, clock = roster_case.roster, roster_case.reader, roster_case.clock
    snapshot = roster.snapshot()
    payload = confirmation(snapshot, [EMPLOYEE])
    assert roster.version() == 0
    assert roster.role(MERCHANT, version=0, occurred_at=clock.now + 1) == "review"
    assert all(not entry["confirmed"] for entry in snapshot["members"])
    saved = roster.confirm(payload, "operator-admin")
    assert saved["version"] == roster.version() == 1
    assert saved["confirmed_at"] == clock.now
    assert "employee-join" not in str(saved)
    assert roster.role(MERCHANT, version=1, occurred_at=clock.now) == "review"
    for sender, expected in ((MERCHANT, "merchant"), (EMPLOYEE, "employee"), ("同名", "review"),
                             (ACCOUNT, "review"), ("member-unknown", "review")):
        assert roster.role(sender, version=1, occurred_at=clock.now + 1) == expected

    reader.members.reverse()
    reader.members[0]["nickname"] = "新昵称\n"
    changed = roster.snapshot()
    assert changed["roster_revision"] == saved["roster_revision"]
    assert changed["members"][1]["nickname"] == "新昵称"
    assert roster.confirm(confirmation(changed, [EMPLOYEE]), "operator-admin") == changed
    assert len(roster_case.trade.store.evidence()) == 1

    reader.members.append(member("member-new", "new-join"))
    assert roster.role("member-new", version=1, occurred_at=clock.now + 1) == "review"
    assert roster.role(MERCHANT, version=1, occurred_at=clock.now + 1) == "merchant"
    reader.members[1]["membership_id"] = "employee-rejoin"
    assert roster.role(EMPLOYEE, version=1, occurred_at=clock.now + 1) == "review"
    renewed = roster.snapshot()
    assert renewed["members"][0] == {"member_id": EMPLOYEE, "nickname": "同名", "confirmed": False, "employee": False}
    clock.now += 5
    saved = roster.confirm(confirmation(renewed, [EMPLOYEE]), "operator-admin")
    assert saved["version"] == 2
    assert roster.role(EMPLOYEE, version=1, occurred_at=clock.now + 1) == "review"
    assert roster.role(EMPLOYEE, version=2, occurred_at=clock.now - 1) == "review"
    assert roster.role("member-new", version=2, occurred_at=clock.now + 1) == "merchant"
    assert roster.role(EMPLOYEE, version=2, occurred_at=clock.now + 1) == "employee"
    reader.members = [entry for entry in reader.members if entry["member_id"] != MERCHANT]
    assert roster.role(MERCHANT, version=2, occurred_at=clock.now + 1) == "review"
    reader.available = False
    assert roster.snapshot() == {"available": False, "route": reader.route, "members": [], "roster_revision": None,
                                 "version": 2, "confirmed_at": clock.now}
    assert roster.role(EMPLOYEE, version=2, occurred_at=clock.now + 1) == "review"


def test_confirmation_rejects_changed_roster_stale_version_and_unapproved_inputs(roster_case):
    roster, reader = roster_case.roster, roster_case.reader
    original = roster.snapshot()
    payload = confirmation(original, [EMPLOYEE])
    for field in reader.route:
        with pytest.raises(PermissionError):
            roster.confirm({**payload, "route": {**reader.route, field: "wrong"}}, "operator-admin")
    for employee_ids in (["同名"], [EMPLOYEE, EMPLOYEE], ["different-group-member"], [""], "bad"):
        with pytest.raises(ValueError):
            roster.confirm({**payload, "employee_ids": employee_ids}, "operator-admin")
    reader.members.append(member("new-employee", "new-join"))
    with pytest.raises(TradeConflict):
        roster.confirm(payload, "operator-admin")
    current = confirmation(roster.snapshot())
    assert roster.confirm(current, "operator-admin")["version"] == 1
    with pytest.raises(TradeConflict):
        roster.confirm(current, "operator-admin")
    reader.available = False
    with pytest.raises(IntegrationUnavailable):
        roster.confirm({**current, "expected_version": 1}, "operator-admin")
    assert len(roster_case.trade.store.list(ROSTER_KIND)) == 1
    assert roster_case.trade.store.actions() == []


@pytest.mark.parametrize("invalid", ["wrong_route", "duplicate", "unverified", "former", "missing_tenure", "bad_id"])
def test_partial_or_untrusted_roster_proof_is_not_available(roster_case, invalid):
    roster, reader = roster_case.roster, roster_case.reader
    if invalid == "wrong_route":
        reader.route["binding_id"] = "wrong"
    elif invalid == "duplicate":
        reader.members.append(member(EMPLOYEE, "different-tenure"))
    elif invalid == "unverified":
        reader.members[0]["verified"] = 1
    elif invalid == "former":
        reader.members[0]["current"] = False
    elif invalid == "missing_tenure":
        del reader.members[0]["membership_id"]
    else:
        reader.members[0]["member_id"] = "not stable"
    assert roster.configured
    snapshot = roster.snapshot()
    assert snapshot["available"] is False and snapshot["members"] == []
    with pytest.raises(IntegrationUnavailable):
        roster.confirm({**confirmation(snapshot), "roster_revision": "fake"}, "operator-admin")


def test_simulation_roster_confirms_only_as_admin_and_survives_restart(tmp_path):
    application = create_app(tmp_path, users=USERS, initial_scenario="empty")
    administrator, operator, reply_only = (application.test_client() for _role in USERS)
    assert administrator.get(PATH).status_code == 401
    administrator_headers = login(administrator, "admin")
    snapshot = administrator.get(PATH).json
    assert snapshot["available"] and snapshot["route"]["group_id"] == "R:offline-patrol"
    payload = confirmation(snapshot, [snapshot["members"][0]["member_id"]])
    headers = login(operator, "operator")
    assert operator.get(PATH).json == snapshot
    assert operator.put(PATH, json=payload, headers=headers).status_code == 403
    headers = login(reply_only, "reply_admin")
    assert reply_only.get(PATH).status_code == 403
    assert reply_only.put(PATH, json=payload, headers=headers).status_code == 403
    assert administrator.put(PATH, json=payload).status_code == 403
    assert administrator.put(PATH, json={**payload, "_operator": "forged"}, headers=administrator_headers).status_code == 400
    result = administrator.put(PATH, json=payload, headers=administrator_headers)
    assert result.status_code == 200, result.get_data(as_text=True)
    assert result.json["version"] == 1 and result.json["members"][0]["employee"] is True
    assert application.extensions["workbench_runtime"].service.settings.posting_compliance_enabled is False
    restarted = create_app(tmp_path, users=USERS, initial_scenario="empty").test_client()
    login(restarted, "admin")
    assert restarted.get(PATH).json == result.json


def test_connected_reads_only_injected_roster_and_rechecks_bridge_permissions(connected):
    original, client, csrf = connected["original"], connected["client"], connected["csrf"]
    unavailable = client.get(PATH)
    assert unavailable.status_code == 200 and unavailable.json["available"] is False
    assert unavailable.json["members"] == []
    reader = Reader(original.settings.scope)
    original.service.settings = route_settings(original.service.settings)
    original.service.posting.roster = PostingRoster(original.service, reader)
    current = client.get(PATH).json
    assert current["route"] == reader.route and current["available"]
    payload = confirmation(current, [EMPLOYEE])
    operating_client = connected["application"].test_client()
    headers = login(operating_client, "operator", "demo-operator")
    assert operating_client.get(PATH).json == current
    assert operating_client.put(PATH, json=payload, headers=headers).status_code == 403
    bridge_headers = original.login()
    forwarded = {**payload, "_operator": {"id": "operations-user", "role": "operator"}}
    assert original.client.put(BRIDGE_PATH, json=forwarded, headers=bridge_headers).status_code == 403
    assert original.client.put(BRIDGE_PATH, json=payload).status_code == 403
    result = client.put(PATH, json=payload, headers=csrf)
    assert result.status_code == 200, result.get_data(as_text=True)
    assert client.get(PATH).json == result.json
    saved, = original.store.list(ROSTER_KIND)
    assert saved["employee_ids"] == [EMPLOYEE] and saved["_version"] == 1
    audit, = [event for event in original.store.evidence() if event["name"] == "posting_roster_confirmed"]
    assert audit["data"]["operator"] == original.settings.operator_id + "/admin"
    assert original.messenger.sends == []


def test_connected_managed_roster_requires_an_active_exact_group_and_current_epoch(connected):
    original, client, csrf = connected["original"], connected["client"], connected["csrf"]
    first = route(original.store.scope)
    second = {**first, "group_id": "R:second-patrol", "account_id": "other-account", "binding_id": "other-binding"}
    excluded = {**first, "group_id": "R:inactive-patrol"}
    candidates = [{"route": coordinates, "name": f"群 {index}"}
                  for index, coordinates in enumerate((first, second, excluded), 1)]
    original.service.group_whitelist = WeComGroupWhitelist(original.store, original.clock, "production", lambda: candidates)
    reads = []

    def read(coordinates):
        reads.append(coordinates)
        assert coordinates in (first, second, excluded)
        member_id = {first["group_id"]: EMPLOYEE, second["group_id"]: "second-employee",
                     excluded["group_id"]: "test-employee"}[coordinates["group_id"]]
        return {"route": coordinates, "members": [member(member_id, "first-membership")]}

    original.service.posting.roster = PostingRoster(original.service, read)
    whitelist_path = "/api/workbench/wecom-group-whitelist"

    def set_selection(first_category):
        snapshot = client.get(whitelist_path).json
        result = client.put(whitelist_path, headers=csrf, json={"expected_version": snapshot["version"],
            "route_revision": snapshot["route_revision"], "selections": [{"route": entry["route"], "category": category}
                for entry, category in zip(candidates, (first_category, "production", "test"))]})
        assert result.status_code == 200, result.get_data(as_text=True)

    assert client.get(PATH).json["routes"] == []
    set_selection("production")
    unselected = client.get(PATH).json
    assert not unselected["available"] and unselected["route"] is None and unselected["members"] == []
    assert {entry["route"]["group_id"] for entry in unselected["routes"]} == {
        first["group_id"], second["group_id"], excluded["group_id"]}
    assert client.get(PATH, query_string={"group_id": "R:missing-patrol"}).json == unselected
    assert reads == []

    def selected(coordinates):
        result = client.get(PATH, query_string={"group_id": coordinates["group_id"]})
        assert result.status_code == 200 and result.json["available"] and result.json["route"] == coordinates
        return result.json

    first_snapshot = selected(first)
    second_snapshot = selected(second)
    excluded_snapshot = selected(excluded)
    assert reads == [first, second, excluded]
    assert first_snapshot["members"][0]["member_id"] == EMPLOYEE
    assert second_snapshot["members"][0]["member_id"] == "second-employee"
    assert excluded_snapshot["members"][0]["member_id"] == "test-employee"
    draft = confirmation(first_snapshot, [EMPLOYEE])
    assert client.put(PATH, json={**draft, "route": {**first, "binding_id": second["binding_id"]}},
                      headers=csrf).status_code == 403
    assert reads == [first, second, excluded]

    set_selection("off")
    assert not client.get(PATH, query_string={"group_id": first["group_id"]}).json["available"]
    set_selection("production")
    refreshed = selected(first)
    assert refreshed["version"] == draft["expected_version"]
    assert refreshed["roster_revision"] != draft["roster_revision"]
    assert selected(second)["roster_revision"] == second_snapshot["roster_revision"]
    assert client.put(PATH, json=draft, headers=csrf).status_code == 409
    assert original.store.list(ROSTER_KIND) == []
    result = client.put(PATH, json=confirmation(refreshed, [EMPLOYEE]), headers=csrf)
    assert result.status_code == 200 and result.json["members"][0]["employee"] is True
    assert selected(second)["members"][0]["employee"] is False
    assert not original.messenger.sends
