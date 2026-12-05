from contextlib import AbstractContextManager
import json
import os
from pathlib import Path
import urllib.request

import pytest

from middle_platform import run_business, wecom_members
from tests.test_wecom_members import ENDPOINT, ROUTE, SyntheticProvider, native_files


PREFIX = "/api/workbench/bridge"


@pytest.fixture
def launch(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith(("TRADE_", "AUTOLOOP_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("TRADE_SCOPE", ROUTE["scope"])
    monkeypatch.setenv("TRADE_BACKGROUND_ENABLED", "false")
    monkeypatch.setenv("TRADE_REPLY_PLANNING_ENABLED", "false")
    monkeypatch.setenv("TRADE_SEND_ENABLED", "false")
    monkeypatch.setenv("TRADE_OPERATOR_ID", "synthetic-roster-operator")
    for role in ("api", "internal", "operator"):
        path = tmp_path / (role + ".key")
        path.write_text("synthetic-roster-" + role * 40, encoding="utf-8")
        monkeypatch.setenv("TRADE_" + role.upper() + "_KEY_FILE", str(path))
    routes_file = tmp_path / "routes.json"
    routes_file.write_text(json.dumps([{"route": ROUTE, "name": "Synthetic patrol group"}]), encoding="utf-8")
    monkeypatch.setenv("TRADE_WECOM_GROUP_ROUTES_FILE", str(routes_file))

    def no_network(*arguments, **keywords):
        raise AssertionError("real network forbidden")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", no_network)
    servers = []
    observations = []

    class Server(AbstractContextManager):
        app = None

        def __init__(self, observer):
            self.observer = observer
            self.closed = False

        def serve_forever(self):
            observations.append(self.observer(self.app))

        def __exit__(self, *arguments):
            self.closed = True

    def start(arguments=(), observe=None):
        def make_server(host, port, application, threaded):
            assert host == "127.0.0.1" and port == 19584 and application is None and threaded is True
            server = Server(observe or inspect_roster)
            servers.append(server)
            return server

        monkeypatch.setattr(run_business, "make_server", make_server)
        run_business.main(["--data-dir", str(tmp_path / "business"), *arguments])
        assert servers[-1].closed
        return observations[-1]

    start.servers = servers
    return start


def inspect_roster(application):
    client = application.test_client()
    login = client.post("/api/session", json={"username": "synthetic-roster-operator",
        "password": "synthetic-roster-" + "operator" * 40})
    assert login.status_code == 200, login.text
    csrf = {"X-CSRF-Token": login.json["csrf"]}
    current = client.get(PREFIX + "/wecom-group-whitelist")
    assert current.status_code == 200, current.text
    selected = client.put(PREFIX + "/wecom-group-whitelist", headers=csrf,
        json={"expected_version": current.json["version"], "route_revision": current.json["route_revision"],
              "selections": [{"route": ROUTE, "category": "production"}]})
    assert selected.status_code == 200, selected.text
    roster = client.get(PREFIX + "/wecom-patrol-members", query_string={"group_id": ROUTE["group_id"]})
    assert roster.status_code == 200, roster.text
    return roster.json


def test_cli_explicit_roster_configuration_reaches_standard_constructed_service(launch, tmp_path, monkeypatch):
    options, _registered, _state = native_files(tmp_path / "native")
    assert options["endpoint"] == ENDPOINT
    config_file = tmp_path / "members.json"
    config_file.write_text(json.dumps([options]), encoding="utf-8")
    provider = SyntheticProvider()
    monkeypatch.setattr(wecom_members, "post_command", provider.post)
    snapshot = launch(["--wecom-members-config-file", str(config_file)])

    assert snapshot["available"] is True and snapshot["route"] == ROUTE
    assert [member["member_id"] for member in snapshot["members"]] == ["member-0", "member-1", "member-2"]
    assert all(not member["confirmed"] for member in snapshot["members"])


def test_omitted_configuration_keeps_standard_service_roster_unavailable_without_source_reads(launch, monkeypatch):
    def forbidden(*arguments, **keywords):
        raise AssertionError("native source read forbidden")

    monkeypatch.setattr(wecom_members, "post_command", forbidden)
    monkeypatch.setattr(wecom_members, "read_registry", forbidden)
    monkeypatch.setattr(wecom_members, "read_runtime_state", forbidden)
    snapshot = launch()
    assert snapshot["available"] is False and snapshot["members"] == []


def test_user_config_is_editable_and_explicit_empty_cli_option_overrides_it(launch, tmp_path, monkeypatch):
    options, _registered, _state = native_files(tmp_path / "native")
    config_file = tmp_path / "members.json"
    config_file.write_text(json.dumps([options]), encoding="utf-8")
    monkeypatch.setitem(run_business.USER_CONFIG, "wecom_members_config_file", str(config_file))
    monkeypatch.setattr(wecom_members, "post_command", SyntheticProvider().post)
    assert launch()["available"] is True
    assert launch(["--wecom-members-config-file", ""])["available"] is False


def test_valid_config_does_not_read_registry_runtime_or_network_during_startup(launch, tmp_path, monkeypatch):
    options, _registered, _state = native_files(tmp_path / "native")
    options["registry_db"] = str(tmp_path / "unread-registry.db")
    options["runtime_state_file"] = str(tmp_path / "unread-runtime.json")
    config_file = tmp_path / "members.json"
    config_file.write_text(json.dumps([options]), encoding="utf-8")

    def forbidden(*arguments, **keywords):
        raise AssertionError("startup must not read a native source")

    monkeypatch.setattr(wecom_members, "post_command", forbidden)
    monkeypatch.setattr(wecom_members, "read_registry", forbidden)
    monkeypatch.setattr(wecom_members, "read_runtime_state", forbidden)
    assert launch(["--wecom-members-config-file", str(config_file)], observe=lambda _application: "started") == "started"


@pytest.mark.parametrize("failure", ["relative", "missing", "bad_json", "scope", "duplicate", "partial"])
def test_invalid_roster_configuration_rejects_startup_before_binding_any_port(launch, tmp_path, failure):
    config_file = tmp_path / "members.json"
    options, _registered, _state = native_files(tmp_path / "native")
    rows = [options]
    if failure == "relative":
        config_file = Path("relative-members.json")
    elif failure == "scope":
        options["route"]["scope"] += "-wrong"
    elif failure == "duplicate":
        rows.append(options)
    elif failure == "partial":
        options.pop("client_id")
    if failure not in {"relative", "missing"}:
        config_file.write_text("not-json" if failure == "bad_json" else json.dumps(rows), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        launch(["--wecom-members-config-file", str(config_file)])
    assert error.value.code == 2
    assert launch.servers == []
    assert not (tmp_path / "business").exists()
