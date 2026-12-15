"""Sale announcement settings through the offline workbench and its loopback bridge."""

import pytest

from middle_platform.wecom_group_rules import WeComGroupRules
from middle_platform.wecom_group_whitelist import WeComGroupWhitelist
from tests.test_workbench_end_to_end import connected
from tests.test_workbench_wecom_group_rules import case, offline
from tests.test_workbench_wecom_group_whitelist import submission


PATH = "/api/workbench/bridge/sale-announcements"


def draft(snapshot, route=None):
    default = snapshot["global"]
    entry = next(row for row in snapshot["routes"] if row["route"] == route) if route else default
    return {"route": route, "expected_version": entry["version"], "expected_global_version": default["version"],
            "values": dict(entry["values"]), "modes": dict(entry["modes"])}


def activate(case, route, version, enabled=True):
    return case.client.put(PATH + "/activation", headers=case.csrf,
                           json={"route": route, "expected_version": version, "enabled": enabled})


def test_draft_preview_on_existing_installation_is_private_and_does_not_enable_or_count(case):
    legacy = case.client.get("/api/workbench/bridge/wecom-group-rules").json["routes"][0]
    saved = case.client.put("/api/workbench/bridge/wecom-group-rules/settings", headers=case.csrf,
                            json={"route": legacy["route"], "settings": {**legacy["settings"], "followup_hours": 16}})
    assert saved.status_code == 200
    before = case.store.evidence()
    snapshot = case.client.get(PATH).json
    assert not any(row["enabled"] for row in snapshot["routes"])
    assert case.service.sale_configuration.active_route() is None
    change = draft(snapshot)
    change["values"].update(fast_minutes=6, purchase_every=1, prompt="更简练一点")
    prompts = []

    def choose(prompt, text):
        prompts.append(prompt)
        return text.splitlines()[-1]

    engine = case.service.sale_announcements
    engine.writer = choose
    preview = case.client.post(PATH + "/preview", headers=case.csrf, json=change).json
    assert preview["ai"] and "更简练一点" in prompts[0]
    assert preview["types"] == ["normal", "purchase"] and preview["number"] == 1
    assert "恭喜老板" in preview["text"] and "iPhone" in preview["quote"]
    engine.writer = lambda prompt, text: "买家老王以 3000 元成交"
    fallback = case.client.post(PATH + "/preview", headers=case.csrf, json=change).json
    assert not fallback["ai"] and "3000" not in fallback["text"] and "老王" not in fallback["text"]
    assert case.client.get(PATH).json == snapshot and case.store.evidence() == before
    persisted = case.client.put(PATH, headers=case.csrf, json=change).json
    assert persisted["global"]["version"] == 1 and case.client.get(PATH).json == persisted
    assert all(row["effective"]["fast_minutes"] == 6 and row["sources"]["fast_minutes"] == "global_default"
               and not row["enabled"] for row in persisted["routes"])
    assert not engine.snapshot(case.route)["actions"] and not case.messenger.sends and not case.store.actions()


def test_group_override_restore_and_concurrent_global_and_group_versions(case):
    initial = case.client.get(PATH).json
    stale = draft(initial, case.route)
    general = draft(initial)
    general["values"]["fast_minutes"] = 4
    saved = case.client.put(PATH, headers=case.csrf, json=general).json
    assert case.client.put(PATH, headers=case.csrf, json=stale).status_code == 409
    local = draft(saved, case.route)
    local["modes"]["fast_minutes"] = "override"
    local["values"]["fast_minutes"] = 9
    preview = case.client.post(PATH + "/preview", headers=case.csrf, json=local).json
    assert preview["types"] == ["fast"]
    saved = case.client.put(PATH, headers=case.csrf, json=local).json
    assert case.client.put(PATH, headers=case.csrf, json=local).status_code == 409
    entries = {row["route"]["group_id"]: row for row in saved["routes"]}
    assert entries[case.route["group_id"]]["sources"]["fast_minutes"] == "group_override"
    assert entries[case.other["group_id"]]["effective"]["fast_minutes"] == 4
    assert activate(case, case.route, 0).status_code == 200
    config = case.service.sale_configuration
    active = config.effective(case.route)
    assert active["fast_minutes"] == 9 and active["enabled"]
    restored = draft(saved, case.route)
    restored["modes"]["fast_minutes"] = "inherit"
    assert case.client.post(PATH + "/preview", headers=case.csrf, json=restored).json["types"] == ["normal"]
    assert case.client.put(PATH, headers=case.csrf, json=restored).status_code == 200
    assert config.effective(case.route) == {**active, "fast_minutes": 4}
    assert not config.effective(case.other)["enabled"]


@pytest.mark.parametrize("change", [dict(fast_minutes=True), dict(hourly_limit=0), dict(purchase_every=-1),
                                    dict(fast_enabled="true"), dict(prompt="   "), dict(enabled=True)])
def test_invalid_config_cannot_save_or_preview(case, change):
    initial = case.client.get(PATH).json
    local = draft(initial, case.route)
    local["values"].update(change)
    assert case.client.put(PATH, headers=case.csrf, json=local).status_code == 400
    assert case.client.post(PATH + "/preview", headers=case.csrf, json=local).status_code == 400
    assert case.client.get(PATH).json == initial


def test_one_authorized_route_only_replayed_activation_and_wrong_binding_fail(case):
    wrong = {**case.route, "binding_id": "unapproved-binding"}
    assert activate(case, wrong, 0).status_code == 403
    assert case.client.post(PATH + "/records", headers=case.csrf, json={"route": wrong}).status_code == 403
    assert activate(case, case.route, 0).status_code == 200
    config = case.service.sale_configuration
    initial = config.effective(case.route)
    assert not config.effective(wrong)["enabled"]
    assert activate(case, case.other, 1).status_code == 409
    assert activate(case, case.route, 1).json["activation_version"] == 1
    assert activate(case, case.route, 1, enabled=False).status_code == 200
    assert not config.effective(case.route)["enabled"]
    assert activate(case, case.route, 0).status_code == 409
    case.clock.advance(2)
    assert activate(case, case.route, 2).status_code == 200
    active = config.effective(case.route)
    assert active["activation_id"] != initial["activation_id"] and active["activated_at"] > initial["activated_at"]
    case.start(reminders=False)
    assert case.service.sale_configuration.effective(case.route) == active


def test_bridge_requires_admin_for_activation_and_changes_even_with_valid_csrf(case):
    snapshot = case.client.get(PATH).json
    actor = {"id": "offline-reader", "role": "operator"}
    edit = {**draft(snapshot, case.route), "_operator": actor}
    edit["values"]["fast_minutes"] = 7
    activation = {"route": case.route, "expected_version": 0, "enabled": True, "_operator": actor}
    assert case.client.put(PATH, headers=case.csrf, json=edit).status_code == 403
    assert case.client.put(PATH + "/activation", headers=case.csrf, json=activation).status_code == 403
    assert case.client.get(PATH).json == snapshot


def test_live_whitelist_overrides_sample_rule_catalog_and_invalidates_old_activation(case):
    route = {**case.route, "group_id": "R:approved-outside-sample"}
    catalog = [{"route": route, "name": "获准的贸易群"}]
    whitelist = WeComGroupWhitelist(case.store, case.clock, mode="production", reader=lambda: catalog)
    case.service.group_whitelist = whitelist
    assert case.client.get(PATH).json["routes"] == []
    selection = {route["group_id"]: "production"}
    whitelist.save(submission(whitelist.snapshot(), selection), "admin")
    entry, = case.client.get(PATH).json["routes"]
    assert entry["route"] == route and not entry["enabled"] and not entry["outbound"]
    assert activate(case, case.route, 0).status_code == 403
    assert activate(case, route, 0).status_code == 200
    config = case.service.sale_configuration
    old = config.effective(route)
    assert old["enabled"]
    whitelist.save(submission(whitelist.snapshot(), {route["group_id"]: "off"}), "admin")
    assert config.active_route() is None and not config.effective(route)["enabled"]
    whitelist.save(submission(whitelist.snapshot(), selection), "admin")
    assert config.active_route() is None and not config.effective(route)["enabled"]
    assert activate(case, route, 1).status_code == 200
    assert config.effective(route)["activation_id"] != old["activation_id"]


def test_preview_uses_submitted_count_only_and_leaves_actions_untouched(case, monkeypatch):
    engine = case.service.sale_announcements
    actions = [{"status": status} for status in ["submitted", "unknown", "failed", "not_sent", "submitted"]]
    monkeypatch.setattr(engine, "snapshot", lambda route: {"actions": actions})
    payload = draft(case.client.get(PATH).json, case.route)
    for _ in range(2):
        preview = case.client.post(PATH + "/preview", headers=case.csrf, json=payload).json
        assert preview["number"] == 3 and preview["types"] == ["fast", "purchase"]
    assert not case.messenger.sends and not case.store.actions()


def test_connected_workbench_reads_writes_and_enforces_local_authority(connected):
    service = connected["original"].service
    route = {"scope": service.store.scope, "account_id": "receiver", "binding_id": "binding", "group_id": "R:offline"}
    service.group_rules = WeComGroupRules(service, [route])
    admin, headers = connected["client"], connected["csrf"]
    path = "/api/workbench/sale-announcements"
    operator = connected["application"].test_client()
    assert operator.get(path).status_code == 401
    login = operator.post("/api/session", json={"username": "operator", "password": "demo-operator"})
    read_headers = {"X-CSRF-Token": login.json["csrf"]}
    change = draft(operator.get(path).json)
    change["values"]["daily_limit"] = 10
    activation = {"route": route, "enabled": True, "expected_version": 0}
    assert operator.post(path + "/preview", headers=read_headers, json=change).status_code == 200
    assert operator.put(path, headers=read_headers, json=change).status_code == 403
    assert operator.put(path + "/activation", headers=read_headers, json=activation).status_code == 403
    assert admin.put(path, json=change).status_code == 403
    assert admin.put(path, headers=headers, json={**change, "_operator": {}}).status_code == 400
    assert admin.put(path, headers=headers, json=change).status_code == 200
    assert admin.put(path, headers=headers, json=change).status_code == 409
    assert admin.put(path + "/activation", headers=headers, json=activation).status_code == 200
    assert service.sale_configuration.effective(route)["daily_limit"] == 10
    assert any(row["data"].get("operator") == service.settings.operator_id + "/admin" for row in service.store.evidence())
    records = operator.post(path + "/records", headers=read_headers, json={"route": route}).json
    assert records["metrics"]["submitted_count"] == 0 and not records["actions"]
