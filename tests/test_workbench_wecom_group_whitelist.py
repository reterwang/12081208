"""Offline authorization and workbench API coverage for trusted WeCom groups."""

import json
from types import SimpleNamespace

import pytest

from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.store import TradeConflict, TradeStore
from middle_platform.wecom_group_whitelist import (MAX_CATALOG_BYTES, WeComGroupWhitelist,
    route_key, wecom_group_route_file_reader)
from middle_platform.workbench_api import create_app
from tests.test_workbench_end_to_end import connected


PATH = "/api/workbench/wecom-group-whitelist"
BRIDGE_PATH = "/api/workbench/bridge/wecom-group-whitelist"
ROSTER_PATH = "/api/workbench/wecom-patrol-members"
SCOPE = "whitelist-fixture"


def candidate(group_id, scope=SCOPE):
    return {"route": {"scope": scope, "account_id": "receiving-account", "binding_id": "registered-binding",
                      "group_id": group_id}, "name": "Approved group " + group_id}


def submission(snapshot, choices=None):
    choices = choices or {}
    return {"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
            "selections": [{"route": row["route"], "category": choices.get(row["route"]["group_id"], row["category"])}
                           for row in snapshot["routes"]]}


@pytest.fixture
def policies(tmp_path):
    catalog = [candidate("R:production"), candidate("R:test"), candidate("R:inactive")]
    clock = lambda: 1_800_000_000
    store = TradeStore(tmp_path / "whitelist.sqlite3", SCOPE, clock=clock)

    def registry(mode="production"):
        return WeComGroupWhitelist(store, clock, mode=mode, reader=lambda: catalog)

    return SimpleNamespace(catalog=catalog, store=store, registry=registry, production=registry())


def test_whitelist_requires_an_explicit_category_and_exact_route_for_each_mode(policies):
    whitelist = policies.production
    production, test, inactive = [entry["route"] for entry in policies.catalog]
    snapshot = whitelist.snapshot()
    assert snapshot["available"] and snapshot["mode"] == "production" and snapshot["version"] == 0
    assert {(row["category"], row["active"]) for row in snapshot["routes"]} == {("off", False)}
    assert whitelist.routes() == {route_key(route): route for route in (production, test, inactive)}
    assert all(not whitelist.permit(route) and whitelist.epoch(route) is None for route in (production, test, inactive))

    payload = submission(snapshot, {production["group_id"]: "production", test["group_id"]: "test"})
    saved = whitelist.save(payload, "synthetic-admin")
    assert saved["version"] == 1 and whitelist.permit(production) and whitelist.permit(test)
    assert not whitelist.permit(production, sending=True) and not whitelist.permit(test, sending=True)
    assert not whitelist.permit(inactive)
    assert {row["route"]["group_id"] for row in saved["routes"] if row["active"]} == {
        production["group_id"], test["group_id"]}
    assert all(row["intake"] and not row["outbound"] for row in saved["routes"])
    for field in production:
        wrong = {**production, field: "R:wrong"}
        assert not whitelist.permit(wrong) and not whitelist.permit(wrong, sending=True)
        assert whitelist.epoch(wrong) is None

    same_mode = policies.registry()
    assert same_mode.snapshot() == saved and same_mode.epoch(production) == whitelist.epoch(production)
    assert same_mode.save(submission(saved), "synthetic-admin") == saved
    test_mode = policies.registry("test")
    assert test_mode.snapshot()["route_revision"] != saved["route_revision"]
    assert test_mode.permit(test) and test_mode.epoch(test)
    assert not test_mode.permit(test, sending=True) and test_mode.permit(production)
    assert not policies.store.actions()


def test_permission_checks_read_one_fresh_catalog_per_decision(policies):
    whitelist = policies.production
    route = policies.catalog[0]["route"]
    payload = submission(whitelist.snapshot(), {route["group_id"]: "production"})
    for selection in payload["selections"]:
        if selection["route"] == route:
            selection["outbound"] = True
    whitelist.save(payload, "synthetic-admin")
    catalogs = iter([policies.catalog, []])
    whitelist.reader = lambda: next(catalogs)
    assert whitelist.permit(route, sending=True)
    assert not whitelist.permit(route, sending=True)


def test_group_switches_gate_intake_and_outbound_independently(policies):
    whitelist = policies.production
    production, test = policies.catalog[0]["route"], policies.catalog[1]["route"]
    snapshot = whitelist.snapshot()
    rows = [{"route": production, "category": "production", "intake": True, "outbound": True},
            {"route": test, "category": "test", "intake": False},
            {"route": policies.catalog[2]["route"], "category": "off"}]
    saved = whitelist.save({**submission(snapshot), "selections": rows}, "synthetic-admin")
    assert whitelist.permit(production) and whitelist.permit(production, sending=True)
    assert not whitelist.permit(test) and not whitelist.permit(test, sending=True)
    assert {row["route"]["group_id"]: row["outbound"] for row in saved["routes"]} == {
        production["group_id"]: True, test["group_id"]: False, policies.catalog[2]["route"]["group_id"]: False}
    assert whitelist.category(production) == "production" and whitelist.category(test) == "test"
    assert whitelist.toggles(test) == {"intake": False, "outbound": False}

    repeated = whitelist.save({**submission(saved), "selections": rows}, "synthetic-admin")
    assert repeated == saved and whitelist.epoch(production) is not None


def test_whitelist_generations_survive_restart_and_only_rotate_on_observed_activation_changes(policies):
    whitelist = policies.production
    first, test, second = [entry["route"] for entry in policies.catalog]
    choices = {route["group_id"]: "production" for route in (first, second)}
    whitelist.save(submission(whitelist.snapshot(), choices), "synthetic-admin")
    original_first, original_second = whitelist.epoch(first), whitelist.epoch(second)
    assert policies.registry().epoch(first) == original_first

    whitelist.save(submission(whitelist.snapshot(), {**choices, first["group_id"]: "off"}), "synthetic-admin")
    assert whitelist.epoch(first) is None
    assert whitelist.epoch(second) == original_second
    whitelist.save(submission(whitelist.snapshot(), choices), "synthetic-admin")
    restored = whitelist.epoch(first)
    assert restored["id"] != original_first["id"] and restored["started_at"] == original_first["started_at"]
    assert whitelist.epoch(second) == original_second

    policies.registry("test")
    restarted = policies.registry()
    assert restarted.epoch(first) == restored
    assert restarted.epoch(second) == original_second
    assert restarted.epoch(test) is None


def test_whitelist_rejects_partial_unapproved_or_stale_selections(policies):
    whitelist = policies.production
    snapshot = whitelist.snapshot()
    payload = submission(snapshot)
    selections = payload["selections"]
    for rows in (selections[1:], [*selections, selections[0]], [{**selections[0], "category": []}, *selections[1:]]):
        with pytest.raises(ValueError):
            whitelist.save({**payload, "selections": rows}, "synthetic-admin")
    for field in ("group_id", "account_id", "binding_id"):
        unknown = {**selections[0]["route"], field: "R:unapproved"}
        with pytest.raises(PermissionError):
            whitelist.save({**payload, "selections": [{"route": unknown, "category": "production"},
                                                       *selections[1:]]}, "synthetic-admin")
    assert whitelist.snapshot() == snapshot
    assert policies.store.evidence() == []

    policies.catalog.append(candidate("R:new-candidate"))
    with pytest.raises(TradeConflict):
        whitelist.save(payload, "synthetic-admin")
    snapshot = whitelist.snapshot()
    saved = whitelist.save(submission(snapshot, {"R:new-candidate": "production"}), "synthetic-admin")
    with pytest.raises(TradeConflict):
        whitelist.save(submission(snapshot), "synthetic-admin")
    assert whitelist.snapshot() == saved


def test_route_file_reconciles_removal_and_revokes_selections_on_unavailability(tmp_path):
    path = tmp_path / "routes.json"
    entries = [candidate("R:first"), candidate("R:second")]
    first, second = [entry["route"] for entry in entries]
    clock = lambda: 1_800_000_000
    store = TradeStore(tmp_path / "file-registry.sqlite3", SCOPE, clock=clock)
    whitelist = WeComGroupWhitelist(store, clock, "production", wecom_group_route_file_reader(path))
    assert not whitelist.snapshot()["available"] and not whitelist.permit(first)

    def write(records):
        path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")

    write(entries)
    original = whitelist.snapshot()
    assert original["available"] and len(original["routes"]) == 2
    write(list(reversed(entries)))
    assert whitelist.snapshot() == original
    saved = whitelist.save(submission(original, {"R:first": "production", "R:second": "production"}), "synthetic-admin")
    second_epoch = whitelist.epoch(second)
    write(entries[1:])
    with pytest.raises(TradeConflict):
        whitelist.save(submission(saved), "synthetic-admin")
    write(entries)
    assert whitelist.epoch(first) is None and whitelist.epoch(second) == second_epoch

    path.write_bytes(b" " * (MAX_CATALOG_BYTES + 1))
    assert whitelist.routes() == {} and not whitelist.permit(second)
    with pytest.raises(IntegrationUnavailable):
        whitelist.save(submission(saved), "synthetic-admin")
    write(entries)
    assert whitelist.snapshot()["available"] and not whitelist.permit(first) and not whitelist.permit(second)


@pytest.mark.parametrize("corrupt", ["duplicate-field", "duplicate-route", "ambiguous-group", "non-native", "wrong-scope"])
def test_invalid_catalog_is_unavailable_without_partial_authorization(tmp_path, corrupt):
    path = tmp_path / "routes.json"
    good = candidate("R:allowed")
    entries = [good]
    if corrupt == "duplicate-field":
        path.write_text(json.dumps(entries).replace('"name": ', '"name": "shadowed", "name": '), encoding="utf-8")
    else:
        bad = {**good, "route": {**good["route"], "binding_id": "second-binding"}} if corrupt == "ambiguous-group" else {
            "duplicate-route": good, "non-native": candidate("private"),
            "wrong-scope": candidate("R:other", "other-scope")}.get(corrupt)
        path.write_text(json.dumps([*entries, bad]), encoding="utf-8")
    clock = lambda: 1_800_000_000
    store = TradeStore(tmp_path / "invalid-registry.sqlite3", SCOPE, clock=clock)
    whitelist = WeComGroupWhitelist(store, clock, "production", wecom_group_route_file_reader(path))
    assert not whitelist.snapshot()["available"] and whitelist.routes() == {} and not whitelist.permit(good["route"])


def test_settings_are_fail_closed_for_normal_deployment_but_leave_offline_di_compatible(policies):
    assert Settings().wecom_group_mode == ""
    assert Settings.from_env({}).wecom_group_mode == "production"
    assert Settings.from_env({"TRADE_WECOM_GROUP_MODE": ""}).wecom_group_mode == "production"
    sandbox = {"TRADE_SANDBOX_ENABLED": "true", "TRADE_SCOPE": "e2e-whitelist"}
    assert Settings.from_env(sandbox).wecom_group_mode == ""
    with pytest.raises(ValueError):
        Settings.from_env({**sandbox, "TRADE_WECOM_GROUP_MODE": "test"})
    explicit = Settings.from_env({"TRADE_WECOM_GROUP_MODE": "test", "TRADE_WECOM_GROUP_ROUTES_FILE": "routes.json",
                                  "TRADE_POSTING_COMPLIANCE_ENABLED": "true"})
    assert explicit.wecom_group_mode == "test" and explicit.wecom_group_routes_file == "routes.json"
    assert explicit.posting_compliance_enabled and not explicit.posting_group_id
    with pytest.raises(ValueError):
        Settings.from_env({"TRADE_WECOM_GROUP_MODE": "typo"})
    legacy = policies.registry("")
    assert not legacy.managed and legacy.permit({}, sending=True) and legacy.epoch({}) is None
    assert not legacy.snapshot()["available"] and legacy.routes() == {}


def test_connected_workbench_whitelist_checks_session_csrf_admin_and_exact_review(connected):
    original, browser, csrf = connected["original"], connected["client"], connected["csrf"]
    assert browser.get(PATH).json["available"] is False
    catalog = [candidate("R:one", original.settings.scope)]
    original.service.group_whitelist = WeComGroupWhitelist(original.store, original.clock, "production", lambda: catalog)
    snapshot = browser.get(PATH).json
    assert snapshot == original.service.group_whitelist.snapshot() and snapshot["available"]
    payload = submission(snapshot, {"R:one": "production"})

    other = connected["application"].test_client()
    assert other.get(PATH).status_code == 401
    login = other.post("/api/session", json={"username": "operator", "password": "demo-operator"})
    assert login.status_code == 200
    assert other.get(PATH).json == snapshot
    assert other.put(PATH, json=payload, headers={"X-CSRF-Token": login.json["csrf"]}).status_code == 403
    assert browser.put(PATH, json=payload).status_code == 403
    assert browser.put(PATH, json={**payload, "_operator": "forged"}, headers=csrf).status_code == 400

    upstream_headers = original.login()
    assert original.client.get(BRIDGE_PATH + "?operator_id=local-user&operator_role=operator").json == snapshot
    assert original.client.put(BRIDGE_PATH, json=payload).status_code == 403
    forged = {**payload, "_operator": {"id": "local-user", "role": "operator"}}
    assert original.client.put(BRIDGE_PATH, json=forged, headers=upstream_headers).status_code == 403

    result = browser.put(PATH, json=payload, headers=csrf)
    assert result.status_code == 200 and result.json["routes"][0]["active"] is True
    assert browser.get(PATH).json == result.json
    assert browser.put(PATH, json=payload, headers=csrf).status_code == 409
    audit, = [row for row in original.store.evidence() if row["name"] == "wecom_group_whitelist_changed"]
    assert audit["data"]["operator"] == original.settings.operator_id + "/admin"
    assert not original.messenger.sends and not original.hub.emitted


def test_simulation_whitelist_does_not_expose_a_deployment_catalog(tmp_path):
    application = create_app(tmp_path, users={"admin": {"password": "test-admin", "role": "admin"},
                                             "reply": {"password": "test-reply", "role": "reply_admin"}},
                             initial_scenario="empty")
    admin, reply = application.test_client(), application.test_client()
    assert admin.post("/api/session", json={"username": "admin", "password": "test-admin"}).status_code == 200
    assert admin.get(PATH).json == {"available": False, "mode": "", "version": 0, "route_revision": None, "routes": []}
    assert reply.post("/api/session", json={"username": "reply", "password": "test-reply"}).status_code == 200
    assert reply.get(PATH).status_code == 403


def test_connected_roster_selector_is_forwarded_exactly_without_changing_legacy_reads(connected):
    original, client = connected["original"], connected["client"]
    selections = []

    def snapshot(group_id=None):
        selections.append(group_id)
        return {"group_id": group_id}

    original.service.posting.roster = SimpleNamespace(snapshot=snapshot)
    assert client.get(ROSTER_PATH).json == {"group_id": None}
    selector = "R:approved+group&bound"
    assert client.get(ROSTER_PATH, query_string={"group_id": selector}).json == {"group_id": selector}
    assert client.get(ROSTER_PATH + "?group_id=R:one&group_id=R:two").status_code == 400
    assert client.get(ROSTER_PATH + "?group_id=").status_code == 400
    assert client.get(ROSTER_PATH + "?display_name=same").status_code == 400
    assert selections == [None, selector]
