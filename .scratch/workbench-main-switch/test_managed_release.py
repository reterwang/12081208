import json
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import managed_release as release
from middle_platform.store import TradeStore
from middle_platform.wecom_group_whitelist import WeComGroupWhitelist, route_key
from release_authorization import Authorization
from start_workbench import child_environment
from tests.test_wecom_workbench_ingress import wecom_workbench


SELECTION = {"account_id": "operator", "binding_id": "binding", "listen_port": 17001}
BINDING = {"scope": "synthetic", "account_id": "operator", "binding_id": "binding"}
MANIFEST = {"version": 1, "workbench_commit": "a" * 40, "scrm_commit": "b" * 40, "native_scrm": SELECTION}
PREVIOUS = {"source_commit": "c" * 40}
CURRENT = {"source_commit": MANIFEST["workbench_commit"], "native_group_onboarding": True, "native_scrm": SELECTION}


@pytest.mark.parametrize("old,enabled,workbench,config", [
    (PREVIOUS, False, "replace", "enable"),
    ({"source_commit": CURRENT["source_commit"]}, False, "configure", "enable"),
    (CURRENT, False, "skip", "enable"),
    (CURRENT, True, "skip", "skip"),
    ({**CURRENT, **PREVIOUS}, True, "replace", "skip"),
])
def test_decisions_use_current_commits_not_previous_branch(old, enabled, workbench, config):
    assert release.actions(MANIFEST, old, MANIFEST["scrm_commit"], enabled) == {
        "workbench": workbench, "scrm_code": "skip", "scrm_config": config}


@pytest.mark.parametrize("current,commit,native", [
    (CURRENT, "d" * 40, True), (PREVIOUS, MANIFEST["scrm_commit"], True),
    ({**CURRENT, "native_scrm": {**SELECTION, "account_id": "another"}}, MANIFEST["scrm_commit"], False),
    (CURRENT, MANIFEST["scrm_commit"], 1),
])
def test_mismatches_fail_closed(current, commit, native):
    with pytest.raises(release.ReleaseBlocked):
        release.actions(MANIFEST, current, commit, native)


def test_apply_requires_matching_clean_main(monkeypatch):
    target = MANIFEST["workbench_commit"]
    remote = f"{target}\trefs/heads/main\n".encode()
    for output in ([b"other refs/heads/main"], [remote, b"other"], [remote, target.encode(), b"modified"]):
        monkeypatch.setattr(release, "git", Mock(side_effect=output))
        with pytest.raises(release.ReleaseBlocked, match="clean checkout"):
            release.verify_main(target)
    monkeypatch.setattr(release, "git", Mock(side_effect=[remote, target.encode(), b""]))
    release.verify_main(target)


def test_preflight_is_disposable_and_parallel_apply_is_refused(tmp_path):
    with release.release_directory(tmp_path, False) as preview:
        (preview / "synthetic").touch()
    assert not list(tmp_path.iterdir())
    with release.release_directory(tmp_path, True) as first:
        with pytest.raises(release.ReleaseBlocked, match="another release"):
            with release.release_directory(tmp_path, True):
                pytest.fail("must not run simultaneous switches")
    assert first.is_dir() and first.name.startswith("r-") and len(first.name) <= 20
    assert not (tmp_path / "managed-release.lock").exists()


def test_already_current_does_not_stage_stop_or_save(tmp_path, monkeypatch, groups, capsys):
    groups.activate()
    (tmp_path / "workbench-management.sqlite3").write_bytes(b"existing")
    (tmp_path / "onsale.sqlite3").write_bytes(b"existing")
    original = tmp_path / "original.json"
    original.write_text(json.dumps({"environment": {"TRADE_DATA_DIR": str(tmp_path), "TRADE_SCOPE": groups.store.scope}}))
    current = {**CURRENT, "ui_port": 19483, "backend_port": 19484, "local_reply": {"enabled": True},
               "doris": {"enabled": True}, "members_options": {}, "original_settings_file": str(original),
               "alliance_onsale": {"db_file": str(tmp_path / "onsale.sqlite3")}}
    (tmp_path / "deployment.json").write_text(json.dumps(current))
    scrm = Mock(native=True, receipt={"commit": MANIFEST["scrm_commit"]}, sync_client=False)
    monkeypatch.setattr(release, "Scrm", Mock(return_value=scrm))
    monkeypatch.setattr(release, "native_scrm_options", Mock(return_value={"route": BINDING}))
    reader = Mock()
    reader.group_directory.return_value = groups.catalog
    reader.read.side_effect = lambda route, **options: next(row for row in groups.catalog if row["route"] == route)
    monkeypatch.setattr(release, "WeComMembers", Mock(return_value=reader))
    for name in ("owners", "check_installed", "health"):
        monkeypatch.setattr(release, name, Mock())
    monkeypatch.setattr(release, "git", Mock(return_value=b"other"))
    for name in ("stage_release", "stop", "run", "verify_main", "switch"):
        monkeypatch.setattr(release, name, Mock(side_effect=AssertionError(name)))
    release.release({**MANIFEST, "runtime": str(tmp_path), "scrm_repository": "unused", "scrm_receipt": "unused"},
                    60, apply=True)
    assert json.loads(capsys.readouterr().out)["status"] == "already_current"
    scrm.configure.assert_not_called()


@pytest.mark.parametrize("failure", ["callback", "callback_url", "not_shared", "identity", "environment", "unmanaged", None])
def test_paired_release_requires_managed_scrm_environment(tmp_path, monkeypatch, failure):
    instance = tmp_path / "multi-account" / "instances" / "fixture" / "scrm-18083"
    (instance / "state").mkdir(parents=True)
    database = instance / "customer_service.db"
    for path in (database, instance / "state" / "runtime-client.json", tmp_path / "local-test.env",
                 tmp_path / "multi-account" / "registry.db"):
        path.touch()
    if failure != "not_shared":
        (instance / "shared-v0.json").write_text("{}")
    scrm = SimpleNamespace(port=18083, binding=BINDING, directory=instance, database=database, receipt={"callback_pid": 17})
    environment = {"SCRM_MANAGED_INSTANCE": "0" if failure == "unmanaged" else "1", "SCRM_BINDING_ID": "binding",
                   "CALLBACK_URL": "http://127.0.0.1:18083/wecom" if failure == "callback_url" else "http://127.0.0.1:18079/wecom",
                   "SCRM_WELING_USER_ID": "wrong" if failure == "identity" else "operator", "SCRM_LISTEN_PORT": "18083",
                   "SCRM_BASE_DIR": str(instance), "SCRM_DB_PATH": str(database),
                   "SCRM_ENV_FILE": str(tmp_path / "local-test.env"),
                   "SCRM_CLIENT_STATE_FILE": str(instance / "state" / "runtime-client.json")}
    if failure == "environment":
        environment.pop("SCRM_ENV_FILE")
    monkeypatch.setattr(release, "listener", lambda port: SimpleNamespace(pid=9 if failure == "callback" else 17))
    process = Mock(environ=Mock(return_value=environment))
    if failure:
        with pytest.raises(release.ReleaseBlocked):
            release.verify_dependencies(scrm, process)
    else:
        assert release.verify_dependencies(scrm, process) == tmp_path


@pytest.mark.parametrize("failure", [None, "startup", "handoff", "workbench", "busy", "unidentified_owner",
                                     "callback_changed", "late_release", "drain_error", "stop_incomplete", "new_owner"])
def test_paired_release_only_restarts_bound_instance_and_restores_safe_failures(tmp_path, monkeypatch, failure):
    prior, target = tmp_path / "previous", tmp_path / "candidate"
    config = tmp_path / "config.json"
    config.write_text("{}")
    (tmp_path / "deployment.json").write_text(json.dumps(PREVIOUS))
    previous = Mock(root=prior, directory=tmp_path, binding=BINDING, config=config, port=18083, timeout=15,
                    original={}, disk={}, manual=0, receipt={"commit": "d" * 40, "callback_pid": 21, "pid": 55})
    manager = Mock()
    manager._operable_account.return_value = {"channel": "wecom", "listen_port": 18083, "base_dir": str(tmp_path),
        "weling_user_id": "operator", "instance_id": "instance", "principal_id": "principal", "client_id": "3",
        "listen_host": "127.0.0.1", "endpoint": "loopback"}
    manager.check_weling_ready.return_value = {"ready": True, "client_id": 3}
    manager.runtime.stop.return_value = {"alive": failure == "stop_incomplete"}
    manager._scrm_command.side_effect = lambda: [sys.executable, str(manager.install_dir / "wecom_customer_service_demo.py")]
    launched = []

    def launch(principal, binding, command, *, callback_url):
        assert principal == "principal" and binding == "binding"
        assert release.os.environ["SCRM_ENV_FILE"] == str(tmp_path / "local-test.env")
        assert callback_url == "http://127.0.0.1:18079/wecom"
        assert command == [sys.executable, str(manager.install_dir / "wecom_customer_service_demo.py")]
        launched.append(manager.install_dir.parent)
        if failure == "startup" and launched == [target]:
            raise RuntimeError("startup failed")
        return {"healthy": True, "pid": 55}

    manager.runtime.start.side_effect = launch
    monkeypatch.setitem(sys.modules, "scrm_account_manager", SimpleNamespace(USER_CONFIG={}, AccountManager=lambda *_: manager))
    monkeypatch.setattr(release, "verify_scrm_target", Mock())
    monkeypatch.setattr(release, "verify_dependencies", Mock(return_value=tmp_path))
    def listener(port):
        if port == 18079:
            return SimpleNamespace(pid=22 if failure == "callback_changed" else 21)
        return Mock(pid=55, create_time=lambda: 19, exe=lambda: sys.executable)

    monkeypatch.setattr(release, "listener", listener)
    foreign = SimpleNamespace(pid=99, laddr=SimpleNamespace(ip="127.0.0.1"))
    monkeypatch.setattr(release, "listeners", Mock(side_effect=[[foreign], []]) if failure == "new_owner" else lambda port: [])
    monkeypatch.setattr(release, "git", lambda root, *args: b"d" * 40 if args[0] == "rev-parse" else b"")
    monkeypatch.setattr(release, "snapshot", Mock())
    monkeypatch.setattr(release, "wait_idle", Mock())
    monkeypatch.setattr(release, "check_idle", Mock(side_effect=release.ReleaseBlocked("busy") if failure == "busy" else None))
    observations = []

    def port_open(port):
        observations.append(port)
        if failure == "drain_error" and len(observations) == 1:
            raise OSError("temporary port check error")
        return failure == "unidentified_owner" or failure == "late_release" and len(observations) <= 2

    monkeypatch.setattr(release, "port_open", port_open)
    monkeypatch.setattr(release, "time", SimpleNamespace(monotonic=lambda: len(observations) * 2, sleep=Mock()))
    def verify(enabled, *, check_handoff=True):
        if failure == "handoff" and check_handoff and launched[-1] == target:
            raise release.ReleaseBlocked("handoff unavailable")

    monkeypatch.setattr(release, "Scrm", Mock(return_value=Mock(original={}, disk={}, manual=0, verify=verify,
                                                             receipt={"pid": 55})))
    monkeypatch.delenv("SCRM_ENV_FILE", raising=False)
    options = {"endpoint": "loopback", "native_instance": {"instance_id": "instance"}, "client_id": 3}

    def deploy():
        with release.paired_scrm(previous, target, {**MANIFEST, "runtime": str(tmp_path)}, options, tmp_path, tmp_path / "work.db"):
            assert "SCRM_ENV_FILE" not in release.os.environ
            if failure == "workbench":
                raise RuntimeError("workbench failed")

    if failure and failure != "late_release":
        with pytest.raises((RuntimeError, OSError)):
            deploy()
    else:
        deploy()
    assert "SCRM_ENV_FILE" not in release.os.environ
    if failure in ("startup", "handoff", "workbench"):
        assert launched == [target, prior]
        restored = release.read_json(tmp_path / "restored-manifest.json")
        assert restored["workbench_commit"] == PREVIOUS["source_commit"] and restored["scrm_commit"] == "d" * 40
    elif failure == "drain_error":
        assert launched == [prior]
        assert release.read_json(tmp_path / "restored-manifest.json")["scrm_commit"] == "d" * 40
    elif failure in ("busy", "callback_changed", "unidentified_owner", "stop_incomplete", "new_owner"):
        assert not launched
        if failure in ("busy", "callback_changed"):
            manager.runtime.stop.assert_not_called()
    else:
        assert launched == [target]
        if failure == "late_release":
            assert observations == [18083, 18083, 18083]
            manager.runtime.stop.assert_called_once()
        assert release.read_json(tmp_path / "manifest.json")["scrm_repository"] == str(target)
    manager.stop.assert_not_called()
    manager.start_scrm.assert_not_called()
    manager.shared_router.assert_not_called()


def test_drain_waits_only_for_verified_listener_and_never_takes_over_another(monkeypatch):
    local = SimpleNamespace(ip="127.0.0.1")
    prior = SimpleNamespace(pid=55, laddr=local)
    other = SimpleNamespace(pid=56, laddr=local)
    monkeypatch.setattr(release, "listeners", Mock(side_effect=[[prior], [other]]))
    monkeypatch.setattr(release, "port_open", Mock(return_value=False))
    with pytest.raises(release.ReleaseBlocked, match="owner changed"):
        release.wait_port_release(18083, 55, 5)
    release.port_open.assert_not_called()


def test_git_failure_identifies_component_and_command_without_private_stderr(monkeypatch):
    error = release.subprocess.CalledProcessError(128, ["git"], stderr=b"private detail")
    monkeypatch.setattr(release.subprocess, "run", Mock(side_effect=error))
    with pytest.raises(release.ReleaseBlocked, match="workbench git ls-remote") as failed:
        release.git(release.ROOT, "ls-remote", "origin", "refs/heads/main")
    assert "private detail" not in str(failed.value)


def test_launcher_uses_only_original_database_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADE_DATA_DIR", "wrong")
    original = tmp_path / "original.json"
    config = {"original_settings_file": str(original)}
    for path in ("relative", str(tmp_path)):
        original.write_text(json.dumps({"environment": {"TRADE_DATA_DIR": path}}))
        with pytest.raises(ValueError, match="absolute original"):
            child_environment(tmp_path, config)
    for name in ("trade.sqlite3", "workbench-management.sqlite3"):
        (tmp_path / name).touch()
    assert child_environment(tmp_path, config)["TRADE_DATA_DIR"] == str(tmp_path)


@pytest.fixture
def groups(tmp_path):
    database = tmp_path / "trade.sqlite3"
    store = TradeStore(database, BINDING["scope"])
    rows = [{"name": f"room-{index}", "route": {**BINDING, "group_id": f"R:{index}"}} for index in range(5)]
    legacy = WeComGroupWhitelist(store, lambda: 100, "production", lambda: rows)
    original = legacy.snapshot()
    legacy.save({"expected_version": original["version"], "route_revision": original["route_revision"],
                 "selections": [{"route": row["route"], "category": "production", "sale_announcement": index < 3,
                                 "demand_reply": index > 1, "outbound": index == 2}
                                for index, row in enumerate(rows)]}, "test")
    catalog = [{"name": f"room-{index}", "route": {**BINDING, "group_id": f"R:{index}"},
                "binding_revision": f"proof-{index}", "identity_revision": "same-account"} for index in range(14)]
    before = Authorization.read(database, store.scope)
    target, active = before.rehearse(BINDING, catalog, already_native=False)

    def activate():
        return WeComGroupWhitelist(store, lambda: 200, "production", lambda: catalog,
                                   native=True, native_binding=BINDING)

    return SimpleNamespace(database=database, store=store, before=before, target=target, active=active,
                           activate=activate, legacy=legacy, catalog=catalog)


def test_rehearsal_and_restore_keep_new_messages_and_authorizations(groups):
    scope = groups.store.scope
    assert len(groups.active) == 5 and len(groups.catalog) == 14
    assert Authorization.read(groups.database, scope) == groups.before
    native = groups.activate()
    assert sum(row["category"] == "off" for row in native.snapshot()["routes"]) == 9
    assert Authorization.read(groups.database, scope) == groups.target
    assert groups.target.rehearse(BINDING, groups.catalog, already_native=True)[0] == groups.target
    groups.store.put("new_message", "one", {"received": True})
    groups.target.restore(groups.database, scope, groups.target)
    groups.before.restore(groups.database, scope, groups.target)
    assert groups.store.get("new_message", "one")["received"] is True
    assert sum(row["active"] for row in groups.legacy.snapshot()["routes"]) == 5
    restored = Authorization.read(groups.database, scope)
    assert restored.body == groups.before.body and restored.version > groups.target.version
    assert groups.store.evidence()[-1]["source"] == "managed_release_rollback"


def test_independent_change_does_not_get_overwritten(groups):
    native = groups.activate()
    row = groups.active[0]
    key = route_key(row["route"])
    updated = not groups.before.body["toggles"][key]["sale_announcement"]
    native.activate_sale(row["route"], updated, groups.target.version, "operator")
    with pytest.raises(ValueError, match="independently"):
        groups.before.restore(groups.database, groups.store.scope, groups.target)
    assert native.toggles(row["route"])["sale_announcement"] is updated


@pytest.mark.parametrize("failure", ["lost", "changed", "duplicate", "empty", "different-binding"])
def test_directory_drift_blocks_migration(groups, failure):
    catalog = groups.catalog
    if failure == "lost":
        catalog.pop(0)
    elif failure == "changed":
        catalog[0]["name"] = "renamed"
    elif failure == "duplicate":
        catalog.append(catalog[0])
    elif failure == "different-binding":
        catalog[0]["route"]["binding_id"] = "someone-else"
    else:
        catalog.clear()
    with pytest.raises(ValueError):
        groups.before.rehearse(BINDING, catalog, already_native=False)
    assert Authorization.read(groups.database, groups.store.scope) == groups.before


def test_scrm_hot_save_does_not_resend_public_metadata_or_change_other_options(tmp_path):
    scrm = object.__new__(release.Scrm)
    scrm.native = False
    scrm.original = {release.NATIVE: False, "client_id": "current", "messaging_channel": "wecom",
                     "send_mode": "off", "MIDDLE_PLATFORM_WECOM_GROUP": "R:old"}
    scrm.disk = {**scrm.original, "client_id": "old", "quality_ai_token": "synthetic"}
    scrm.config = tmp_path / "config.json"
    scrm.config.write_text(json.dumps(scrm.disk))
    scrm.verify_owner = Mock()
    effective = dict(scrm.original)
    saves = []

    def api(path, payload=None):
        assert path == "/api/config"
        if payload is not None:
            saves.append(payload)
            effective.update(payload)
            scrm.config.write_text(json.dumps({**scrm.disk, **effective}))
        return {**effective, "dashboard_config_password_configured": False, "knowledge_review_scope_token": "not-config"}

    scrm.api = api
    scrm.configure(True)
    scrm.configure(True)
    scrm.configure(False)
    assert saves == [{**scrm.original, release.NATIVE: True}, scrm.original]
    effective["send_mode"] = "changed"
    with pytest.raises(release.ReleaseBlocked):
        scrm.configure(True)
    assert len(saves) == 2


def test_native_save_round_trip_through_scrm_configuration(wecom_workbench):
    fixture, patch = wecom_workbench
    app = fixture.scrm
    patch.setitem(app.CONFIG, "MIDDLE_PLATFORM_WECOM_INGRESS_MODE", "continuous")
    patch.setitem(app.CONFIG, "MIDDLE_PLATFORM_WECOM_SENDER", "")
    patch.setitem(app.CONFIG, "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT", "")
    patch.setitem(app.CONFIG, "dashboard_config_password", "")
    patch.setitem(app.CONFIG, "quality_ai_token", "synthetic-local-only")
    patch.setattr(app, "dashboard_config_password", lambda: "")
    app.save_config(app.CONFIG)
    scrm = object.__new__(release.Scrm)
    scrm.native = False
    scrm.original = release.settings(app.public_config())
    scrm.config = app.CONFIG_PATH
    scrm.disk = release.read_json(scrm.config)
    scrm.verify_owner = Mock()

    def api(path, payload=None):
        assert path == "/api/config"
        if payload is not None:
            assert app.verify_config_save_password(payload)[0]
            app.save_config(payload)
        return app.public_config()

    scrm.api = api
    scrm.configure(True)
    assert app.middle_platform_bridge().settings()[release.NATIVE] is True
    scrm.configure(False)
    assert app.middle_platform_bridge().settings()[release.NATIVE] is False
    assert release.read_json(scrm.config) == scrm.disk


@pytest.fixture
def installation(tmp_path, groups, monkeypatch):
    runtime = tmp_path / "runtime"
    stage = tmp_path / "stage"
    routes = tmp_path / "routes.json"
    routes.write_text("[]")
    old = {**PREVIOUS, "group_routes_file": str(routes), "members_options": {}, "backend_port": 19484}
    candidate = {**old, **CURRENT}
    for directory, config in ((runtime, old), (stage, candidate)):
        directory.mkdir()
        (directory / "deployment.json").write_text(json.dumps(config))
        for name in release.ADAPTERS:
            (directory / name).write_text(config["source_commit"])
    (runtime / "running.json").write_text("{}")
    scrm = Mock(native=False, manual=19, database=tmp_path / "inbox.db", config=tmp_path / "config.json", disk={})
    scrm.config.write_text("{}")
    scrm.counts.return_value = {"accepted": 15, "manual_required": 19}
    with sqlite3.connect(scrm.database) as connection:
        connection.execute("CREATE TABLE middle_platform_source_outbox(status TEXT)")
    calls = []

    def launch(directory, config, timeout, *, start):
        assert start and release.read_json(directory / "deployment.json") == config
        calls.append(config["source_commit"])
        if config == candidate:
            groups.activate()
            groups.store.put("new_message", "during-switch", {"received": True})
        else:
            groups.legacy.snapshot()

    monkeypatch.setattr(release, "owners", Mock(return_value="verified"))
    monkeypatch.setattr(release, "native_scrm_options", Mock(return_value={"route": BINDING}))
    monkeypatch.setattr(release, "verify_directory", Mock(return_value=(groups.target, 14, 5)))
    monkeypatch.setattr(release, "stop", Mock())
    monkeypatch.setattr(release, "port_open", lambda port: False)
    monkeypatch.setattr(release, "health", Mock())
    monkeypatch.setattr(release, "check_installed", Mock())
    monkeypatch.setattr(release, "run", Mock(side_effect=launch))

    def switch(timeout=10):
        release.switch(runtime, old, stage, candidate, scrm, [groups.database], groups.store.scope,
                       groups.before, groups.target, timeout, True)

    return SimpleNamespace(switch=switch, runtime=runtime, scrm=scrm, calls=calls, launch=launch)


def test_switch_copies_adapters_and_only_enables_scrm_config(installation, groups):
    installation.switch()
    assert installation.calls == [MANIFEST["workbench_commit"]]
    installation.scrm.configure.assert_called_once_with(True)
    assert Authorization.read(groups.database, groups.store.scope) == groups.target
    assert (installation.runtime / "main_backend.py").read_text() == MANIFEST["workbench_commit"]


@pytest.mark.parametrize("failure", ["startup", "pre-switch-health", "post-write", "verification"])
def test_failed_switch_preserves_later_records_and_restores_old_code(installation, groups, failure):
    def startup(*args, **kwargs):
        installation.launch(*args, **kwargs)
        if len(installation.calls) == 1:
            raise RuntimeError("startup")

    if failure == "startup":
        release.run.side_effect = startup
    elif failure == "pre-switch-health":
        release.health.side_effect = [None, RuntimeError("pre-switch-health"), None]
    elif failure == "post-write":
        installation.scrm.configure.side_effect = [TimeoutError("post-write"), None]
    else:
        release.health.side_effect = [None, None, RuntimeError("verification"), None]
    with pytest.raises((TimeoutError, RuntimeError), match=failure):
        installation.switch()
    assert installation.calls == [MANIFEST["workbench_commit"], PREVIOUS["source_commit"]]
    assert (installation.runtime / "main_backend.py").read_text() == PREVIOUS["source_commit"]
    assert Authorization.read(groups.database, groups.store.scope).body == groups.before.body
    assert groups.store.get("new_message", "during-switch")["received"]
    if failure in ("post-write", "verification"):
        installation.scrm.configure.assert_called_with(False)
    else:
        installation.scrm.configure.assert_not_called()


@pytest.mark.parametrize("status", ["pending", "sending"])
def test_busy_handoff_prevents_stop(installation, status):
    with sqlite3.connect(installation.scrm.database) as db:
        db.execute("INSERT INTO middle_platform_source_outbox VALUES(?)", (status,))
    with pytest.raises(release.ReleaseBlocked, match="in flight"):
        installation.switch(timeout=0)
    release.stop.assert_not_called()
    installation.scrm.configure.assert_not_called()


def test_binding_drift_between_preflight_and_cutover_never_stops_workbench(installation):
    release.verify_directory.side_effect = ValueError("binding changed")
    with pytest.raises(ValueError, match="binding changed"):
        installation.switch()
    release.stop.assert_not_called()
    installation.scrm.configure.assert_not_called()
