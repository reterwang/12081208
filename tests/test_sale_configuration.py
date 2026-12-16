"""Sale announcement settings through the offline workbench and its loopback bridge."""

import pytest

from middle_platform.wecom_group_rules import WeComGroupRules
from middle_platform.wecom_group_whitelist import WeComGroupWhitelist, route_key
from tests.test_workbench_end_to_end import connected
from tests.test_workbench_wecom_group_rules import case, offline
from tests.test_workbench_wecom_group_whitelist import submission


PATH = "/api/workbench/bridge/sale-announcements"
OLD_COPY = {"normal_enabled": True, "normal_every": 1, "fast_enabled": False, "fast_every": 1,
            "purchase_enabled": True, "purchase_every": 3, "restock_enabled": True, "restock_every": 1,
            "prompt": "旧版自定义提示词"}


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
    assert change["values"]["fast_minutes"] == 10 and not OLD_COPY.keys() & change["values"].keys()
    change["values"]["fast_minutes"] = 6
    engine = case.service.sale_announcements
    preview = case.client.post(PATH + "/preview", headers=case.csrf, json=change).json
    assert preview["types"] == ["normal"] and preview["number"] == 1 and preview["ai"] is False
    assert preview["text"] == "已售" and "iPhone" in preview["quote"] and preview["synthetic"]
    assert preview["multi"]["text"] == "iPhone 15 Pro 256G 已售" and preview["multi"]["types"] == ["normal"]
    assert preview["multi"]["ai"] is False and len(preview["multi"]["quote"].splitlines()) == 2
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
    local["values"]["fast_minutes"] = 8
    preview = case.client.post(PATH + "/preview", headers=case.csrf, json=local).json
    assert preview["text"] == "发布商品后仅用8分钟就卖出了" and preview["types"] == ["fast"]
    assert preview["multi"]["types"] == ["fast"] and preview["multi"]["text"] == "iPhone 15 Pro 256G 发布商品后仅用8分钟就卖出了"
    saved = case.client.put(PATH, headers=case.csrf, json=local).json
    assert case.client.put(PATH, headers=case.csrf, json=local).status_code == 409
    entries = {row["route"]["group_id"]: row for row in saved["routes"]}
    assert entries[case.route["group_id"]]["sources"]["fast_minutes"] == "group_override"
    assert entries[case.other["group_id"]]["effective"]["fast_minutes"] == 4
    assert activate(case, case.route, 0).status_code == 200
    config = case.service.sale_configuration
    active = config.effective(case.route)
    assert active["fast_minutes"] == 8 and active["enabled"]
    restored = draft(saved, case.route)
    restored["modes"]["fast_minutes"] = "inherit"
    preview = case.client.post(PATH + "/preview", headers=case.csrf, json=restored).json
    assert preview["types"] == preview["multi"]["types"] == ["normal"]
    assert preview["text"] == "已售" and preview["multi"]["text"] == "iPhone 15 Pro 256G 已售"
    assert case.client.put(PATH, headers=case.csrf, json=restored).status_code == 200
    assert config.effective(case.route) == {**active, "fast_minutes": 4}
    assert not config.effective(case.other)["enabled"]


def test_saved_legacy_settings_are_read_without_migration_and_old_clients_can_update(case):
    settings = "sale_announcement_settings"
    global_values = {**draft(case.client.get(PATH).json)["values"], **OLD_COPY, "fast_minutes": 15}
    modes = {key: "inherit" for key in global_values}
    modes.update(fast_minutes="override", prompt="override")
    case.store.put(settings, "global", {"values": global_values, "modes": {}})
    key = route_key(case.route)
    case.store.put(settings, key, {"values": {**global_values, "fast_minutes": 25}, "modes": modes})
    snapshot = case.client.get(PATH).json
    assert snapshot["global"]["values"]["fast_minutes"] == 10
    assert case.store.get(settings, "global")["values"] == global_values
    for entry in [snapshot["global"], *snapshot["routes"]]:
        for field in ["values", "modes", "effective", "sources"]:
            assert not OLD_COPY.keys() & entry[field].keys()
        assert entry["effective"]["fast_minutes"] == 10
    assert activate(case, case.route, 0).status_code == 200
    config = case.service.sale_configuration
    assert config.effective(case.route)["fast_minutes"] == 10
    general = draft(snapshot)
    general["values"] = {**global_values, "fast_minutes": 1}
    saved = case.client.put(PATH, headers=case.csrf, json=general).json
    assert draft(saved, case.other)["values"]["fast_minutes"] == 1
    assert config.effective(case.route)["fast_minutes"] == 10
    local = draft(saved, case.route)
    local.update(values=global_values, modes={**modes, "fast_minutes": "inherit"})
    preview = case.client.post(PATH + "/preview", headers=case.csrf, json=local).json
    assert preview["text"] == "已售" and preview["multi"]["text"] == "iPhone 15 Pro 256G 已售"
    saved = case.client.put(PATH, headers=case.csrf, json=local).json
    assert draft(saved, case.route)["values"]["fast_minutes"] == 10
    assert config.effective(case.route)["fast_minutes"] == 1
    for name in ["global", key]:
        row = case.store.get(settings, name)
        assert not OLD_COPY.keys() & (row["modes"].keys() | row["values"].keys())


@pytest.mark.parametrize("change", [dict(fast_minutes=True), dict(fast_minutes=0), dict(fast_minutes=11),
                                    dict(hourly_limit=0), dict(prompt="旧版部分字段"), dict(enabled=True),
                                    dict(OLD_COPY, purchase_every=-1), dict(OLD_COPY, fast_enabled="true"),
                                    dict(OLD_COPY, prompt="   ")])
def test_invalid_config_cannot_save_or_preview(case, change):
    initial = case.client.get(PATH).json
    local = draft(initial, case.route)
    local["values"].update(change)
    local["modes"] = dict.fromkeys(local["values"], "inherit")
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
        assert preview["number"] == 3 and preview["types"] == ["fast"]
        assert preview["multi"]["types"] == ["fast"] and preview["multi"]["ai"] is False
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
    preview = operator.post(path + "/preview", headers=read_headers, json=change).json
    assert preview["text"] == "发布商品后仅用8分钟就卖出了"
    assert preview["multi"]["text"] == "iPhone 15 Pro 256G 发布商品后仅用8分钟就卖出了"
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
