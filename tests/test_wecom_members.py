from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from middle_platform import wecom_members
from middle_platform.wecom_members import WeComMembers


ROUTE = {"scope": "synthetic-scope", "account_id": "synthetic-account",
         "binding_id": "synthetic-binding", "group_id": "R:synthetic-group"}
ENDPOINT = "http://127.0.0.1:8060/api/client/ExecCommand"
NOW = 1800000000


class SyntheticProvider:
    def __init__(self, route=None, client_id=7):
        self.route = route or ROUTE
        self.client_id = client_id
        self.members = [{"user_id": "member-" + str(number), "join_time": 1700000000 + number,
                         "room_nickname": "Member " + str(number)} for number in range(3)]
        self.commands = []
        self.hook = None
        self.failure = False

    def post(self, endpoint, payload, timeout):
        if self.failure:
            raise TimeoutError("synthetic private detail must not escape")
        self.commands.append(deepcopy(payload))
        if payload["type"] == 11035:
            response = {"type": 11035, "data": {"user_id": self.route["account_id"]}}
        else:
            page = payload["data"]["page_num"]
            size = payload["data"]["page_size"]
            response = {"code": 200, "type": 11040, "client": self.client_id, "data": {
                "conversation_id": self.route["group_id"], "page_num": page, "page_size": size,
                "total": len(self.members), "total_page": (len(self.members) + size - 1) // size,
                "member_list": deepcopy(self.members[(page - 1) * size:page * size])}}
        if self.hook:
            self.hook(payload, response)
        return response


def native_files(directory, route=None, client_id=7, endpoint=ENDPOINT):
    route = route or ROUTE
    directory.mkdir(parents=True, exist_ok=True)
    registry_db = directory / "registry.db"
    state_file = directory / "runtime.json"
    registered = {"binding_id": route["binding_id"], "instance_id": "synthetic-instance",
                  "weling_id": "synthetic-provider", "weling_user_id": route["account_id"],
                  "client_id": str(client_id), "state": "active", "version": 1, "endpoint": endpoint}
    state = {"binding_id": route["binding_id"], "weling_user_id": route["account_id"],
             "client_id": str(client_id), "online": True}
    with closing(sqlite3.connect(registry_db)) as connection:
        with connection:
            connection.execute("CREATE TABLE weling_instances(weling_id TEXT, endpoint TEXT)")
            connection.execute("CREATE TABLE bindings(binding_id TEXT,instance_id TEXT,weling_id TEXT,"
                               "weling_user_id TEXT,client_id TEXT,state TEXT,version INTEGER)")
            connection.execute("INSERT INTO weling_instances VALUES(?,?)", (registered["weling_id"], endpoint))
            connection.execute("INSERT INTO bindings VALUES(?,?,?,?,?,?,?)", tuple(registered[field] for field in (
                "binding_id", "instance_id", "weling_id", "weling_user_id", "client_id", "state", "version")))
    state_file.write_text(json.dumps(state), encoding="utf-8")
    return {"route": deepcopy(route), "endpoint": endpoint, "client_id": client_id,
            "registry_db": str(registry_db), "runtime_state_file": str(state_file), "page_size": 2}, registered, state


def test_complete_native_roster_is_read_without_updating_registry_or_runtime(tmp_path):
    options, _registered, _state = native_files(tmp_path)
    before_registry = Path(options["registry_db"]).read_bytes()
    before_state = Path(options["runtime_state_file"]).read_bytes()
    provider = SyntheticProvider()
    proof = WeComMembers(options, post=provider.post, clock=lambda: NOW)(deepcopy(ROUTE))

    assert proof["route"] == ROUTE
    assert [member["member_id"] for member in proof["members"]] == ["member-0", "member-1", "member-2"]
    assert all(member["current"] is True and member["verified"] is True for member in proof["members"])
    assert [command["type"] for command in provider.commands] == [11035, 11040, 11040, 11035]
    assert all(command["getData"] is True and command["client"] == 7 for command in provider.commands)
    assert Path(options["registry_db"]).read_bytes() == before_registry
    assert Path(options["runtime_state_file"]).read_bytes() == before_state


def test_explicit_route_list_maps_each_reader_and_rejects_unconfigured_routes(tmp_path):
    first, _registered, _state = native_files(tmp_path / "first")
    second_route = {**ROUTE, "account_id": "synthetic-account-2", "binding_id": "synthetic-binding-2",
                    "group_id": "R:synthetic-group-2"}
    second, _registered, _state = native_files(tmp_path / "second", second_route, client_id=9)
    config_file = tmp_path / "members.json"
    config_file.write_text(json.dumps([first, second]), encoding="utf-8")
    providers = {7: SyntheticProvider(), 9: SyntheticProvider(second_route, 9)}

    def post(endpoint, payload, timeout):
        return providers[payload["client"]].post(endpoint, payload, timeout)

    with patch.object(wecom_members, "post_command", side_effect=post):
        reader = wecom_members.build_wecom_members_reader(str(config_file), ROUTE["scope"])
        assert all(not provider.commands for provider in providers.values())
        assert reader(ROUTE)["route"] == ROUTE
        assert reader(second_route)["route"] == second_route
        assert len(reader(ROUTE)["members"]) == 3
        for coordinate in ROUTE:
            with pytest.raises(wecom_members.MembersUnavailable):
                reader({**ROUTE, coordinate: ROUTE[coordinate] + "-unconfigured"})


def test_empty_configuration_does_not_read_any_source():
    with patch.object(Path, "open", side_effect=AssertionError("file access forbidden")):
        with patch.object(wecom_members, "post_command", side_effect=AssertionError("network forbidden")):
            assert wecom_members.build_wecom_members_reader("", ROUTE["scope"]) is None
            assert wecom_members.build_wecom_members_reader(None, ROUTE["scope"]) is None


@pytest.fixture
def native(tmp_path):
    options, registered, state = native_files(tmp_path)
    provider = SyntheticProvider()
    clock = SimpleNamespace(now=NOW, monotonic=100.0)

    def reader(**settings):
        return WeComMembers({**options, **settings}, post=provider.post,
            registry_reader=lambda *_arguments: deepcopy(registered),
            state_reader=lambda *_arguments: deepcopy(state),
            clock=lambda: clock.now, monotonic=lambda: clock.monotonic)

    return SimpleNamespace(options=options, registered=registered, state=state, provider=provider,
                           clock=clock, reader=reader)


@pytest.mark.parametrize(("name", "value"), [
    ("endpoint", ""), ("endpoint", "http://example.com:8060/api/client/ExecCommand"),
    ("endpoint", "http://localhost:8060/api/client/ExecCommand"),
    ("endpoint", "http://127.0.0.1:0/api/client/ExecCommand"),
    ("endpoint", "http://user:secret@127.0.0.1:8060/api/client/ExecCommand"),
    ("endpoint", ENDPOINT + "?token=value"), ("endpoint", ENDPOINT + "#fragment"),
    ("endpoint", ENDPOINT.replace("http:", "https:")),
    ("client_id", True), ("client_id", None), ("client_id", 0), ("client_id", "７"),
    ("page_size", 0), ("page_size", True), ("max_members", 1001),
    ("cache_seconds", 11), ("cache_seconds", float("nan")), ("cache_seconds", -1),
    ("timeout", 0), ("timeout", 31), ("timeout", float("inf")),
    ("registry_db", ""), ("registry_db", "relative/registry.db"),
    ("runtime_state_file", "relative/runtime.json"), ("min_join_time", 1),
    ("route", {**ROUTE, "group_id": "not-a-wecom-group"}),
    ("arbitrary_provider", "module.function"),
])
def test_configuration_rejects_guesses_and_unsafe_limits_before_any_read(native, name, value):
    with pytest.raises(ValueError):
        native.reader(**{name: value})
    assert not native.provider.commands


def test_endpoint_and_client_have_no_implicit_runtime_identity(native):
    for missing in ("endpoint", "client_id", "route", "registry_db", "runtime_state_file"):
        options = {name: value for name, value in native.options.items() if name != missing}
        with pytest.raises(ValueError):
            WeComMembers(options, post=native.provider.post)
    assert not native.provider.commands


def test_unknown_route_stops_before_reading_any_source(native):
    def forbidden(*arguments):
        raise AssertionError("unauthorized read")

    reader = WeComMembers(native.options, post=forbidden, registry_reader=forbidden, state_reader=forbidden)
    for coordinate in ROUTE:
        with pytest.raises(wecom_members.MembersUnavailable, match="route is not authorized"):
            reader({**ROUTE, coordinate: ROUTE[coordinate] + "-wrong"})


@pytest.mark.parametrize(("source", "field", "value"), [
    ("registered", "binding_id", "wrong-binding"), ("registered", "weling_user_id", "wrong-account"),
    ("registered", "state", "paused"), ("registered", "endpoint", ENDPOINT.replace(":8060", ":8061")),
    ("registered", "client_id", "8"), ("registered", "version", 0),
    ("registered", "instance_id", ""), ("registered", "weling_id", ""),
    ("state", "binding_id", "wrong-binding"), ("state", "weling_user_id", "wrong-account"),
    ("state", "client_id", "8"), ("state", "online", 1),
])
def test_binding_and_online_account_must_match_before_query(native, source, field, value):
    getattr(native, source)[field] = value
    with pytest.raises(wecom_members.MembersUnavailable):
        native.reader()(ROUTE)
    assert not native.provider.commands


@pytest.mark.parametrize("change", ["account_before", "account_after", "binding_version", "runtime_client"])
def test_identity_is_checked_before_and_after_complete_native_read(native, change):
    def mutate(payload, response):
        if payload["type"] == 11035:
            if change == "account_before" or change == "account_after" and len(native.provider.commands) > 1:
                response["data"]["user_id"] = "wrong-account"
        elif change == "binding_version":
            native.registered["version"] += 1
        elif change == "runtime_client":
            native.state["client_id"] = "8"

    native.provider.hook = mutate
    with pytest.raises(wecom_members.MembersUnavailable):
        native.reader()(ROUTE)
    if change == "account_before":
        assert [command["type"] for command in native.provider.commands] == [11035]


@pytest.mark.parametrize(("field", "value"), [
    ("page_num", 2), ("page_num", True), ("page_size", 100), ("total", 1001), ("total", "3"),
    ("total_page", 1), ("total_page", 3), ("conversation_id", "R:wrong-group"),
    ("member_list", []), ("member_list", None), ("has_more", False),
])
def test_incomplete_or_contradictory_totals_never_return_partial_roster(native, field, value):
    def mutate(payload, response):
        if payload["type"] == 11040:
            response["data"][field] = value

    native.provider.hook = mutate
    with pytest.raises(wecom_members.MembersUnavailable):
        native.reader()(ROUTE)


@pytest.mark.parametrize("field", ["page_num", "page_size", "total", "total_page", "conversation_id", "member_list"])
def test_missing_completeness_fields_are_not_inferred(native, field):
    def mutate(payload, response):
        if payload["type"] == 11040:
            response["data"].pop(field)

    native.provider.hook = mutate
    with pytest.raises(wecom_members.MembersUnavailable):
        native.reader()(ROUTE)


def test_second_page_total_change_and_duplicate_member_are_not_accepted(native):
    def mutate(payload, response):
        if payload["type"] == 11040 and payload["data"]["page_num"] == 2:
            response["data"]["total"] = 4
            response["data"]["member_list"].append(deepcopy(native.provider.members[0]))

    native.provider.hook = mutate
    with pytest.raises(wecom_members.MembersUnavailable):
        native.reader()(ROUTE)
    native.provider.hook = None
    native.provider.members[2]["user_id"] = native.provider.members[0]["user_id"]
    with pytest.raises(wecom_members.MembersUnavailable):
        native.reader()(ROUTE)


@pytest.mark.parametrize(("field", "value"), [
    ("user_id", None), ("user_id", "bad id"), ("user_id", 123),
    ("join_time", None), ("join_time", 0), ("join_time", True), ("join_time", 1700000000.0),
    ("join_time", "1700000000.0"), ("join_time", " 1700000000"), ("join_time", "１７００００００００"),
    ("join_time", NOW + 6), ("join_time", NOW * 1000), ("room_nickname", {}),
])
def test_unproven_member_or_join_time_rejects_entire_roster(native, field, value):
    native.provider.members[2][field] = value
    with pytest.raises(wecom_members.MembersUnavailable):
        native.reader()(ROUTE)


def test_membership_is_stable_across_display_changes_and_changes_only_on_native_rejoin(native):
    reader = native.reader()
    original = reader(ROUTE)
    native.provider.members[0]["room_nickname"] = "Renamed\nMember"
    renamed = reader(ROUTE)
    assert original["members"][0]["membership_id"] == renamed["members"][0]["membership_id"]
    assert renamed["members"][0]["nickname"] == "RenamedMember"
    native.provider.members[0]["join_time"] += 1
    rejoined = reader(ROUTE)
    assert original["members"][0]["membership_id"] != rejoined["members"][0]["membership_id"]
    assert original["members"][0]["member_id"] == rejoined["members"][0]["member_id"]
    assert original["members"][1:] == rejoined["members"][1:]


def use_has_more(payload, response):
    if payload["type"] != 11040:
        return
    data = response["data"]
    data["has_more"] = data["page_num"] * data["page_size"] < data.pop("total")
    data.pop("total_page")
    group_id = data.pop("conversation_id")
    for member in data["member_list"]:
        member["conversation_id"] = group_id
        member["join_time"] = str(member["join_time"])


def test_explicit_has_more_schema_matches_totals_membership_proof(native):
    expected = native.reader()(ROUTE)
    native.provider.hook = use_has_more
    assert native.reader()(ROUTE) == expected


@pytest.mark.parametrize("failure", ["wrong_member_group", "missing_more", "nonboolean_more", "partial_more",
                                     "schema_change", "over_limit", "empty_unproven"])
def test_has_more_requires_complete_explicit_same_group_pagination(native, failure):
    def mutate(payload, response):
        if failure != "schema_change" or payload.get("data", {}).get("page_num") == 2:
            use_has_more(payload, response)
        if payload["type"] != 11040:
            return
        data = response["data"]
        if failure == "wrong_member_group":
            data["member_list"][0]["conversation_id"] = "R:wrong-group"
        elif failure == "missing_more":
            data.pop("has_more")
        elif failure == "nonboolean_more":
            data["has_more"] = "false"
        elif failure == "partial_more" and data["has_more"]:
            data["member_list"].pop()

    if failure == "empty_unproven":
        native.provider.members.clear()
    native.provider.hook = mutate
    reader = native.reader(max_members=2) if failure == "over_limit" else native.reader()
    with pytest.raises(wecom_members.MembersUnavailable):
        reader(ROUTE)


def test_empty_verified_group_is_supported_only_with_explicit_group_evidence(native):
    native.provider.members.clear()
    assert native.reader()(ROUTE)["members"] == []

    def mutate(payload, response):
        use_has_more(payload, response)
        if payload["type"] == 11040:
            response["data"]["conversation_id"] = ROUTE["group_id"]

    native.provider.hook = mutate
    assert native.reader()(ROUTE)["members"] == []


def test_default_reads_current_source_and_cache_expiry_or_force_refresh_never_returns_stale_list(native):
    uncached = native.reader()
    uncached(ROUTE)
    native.provider.members.pop()
    assert len(uncached(ROUTE)["members"]) == 2
    cached = native.reader(cache_seconds=10)
    first = cached(ROUTE)
    first["members"].clear()
    native.provider.members.pop()
    assert len(cached(ROUTE)["members"]) == 2
    assert len(cached(ROUTE, force_refresh=True)["members"]) == 1
    native.provider.members.clear()
    native.clock.monotonic += 10
    assert cached(ROUTE)["members"] == []


def test_failed_forced_refresh_clears_last_success_and_sanitizes_failure(native):
    reader = native.reader(cache_seconds=10)
    reader(ROUTE)
    native.provider.failure = True
    with pytest.raises(wecom_members.MembersUnavailable, match="^current native roster is unavailable$"):
        reader(ROUTE, force_refresh=True)
    with pytest.raises(wecom_members.MembersUnavailable):
        reader(ROUTE)
    native.provider.failure = False
    native.provider.members.pop()
    assert len(reader(ROUTE)["members"]) == 2


def test_cached_source_still_rechecks_binding_and_does_not_resurrect_prior_success(native):
    reader = native.reader(cache_seconds=10)
    reader(ROUTE)
    native.registered["state"] = "paused"
    with pytest.raises(wecom_members.MembersUnavailable):
        reader(ROUTE)
    native.registered["state"] = "active"
    native.provider.failure = True
    with pytest.raises(wecom_members.MembersUnavailable):
        reader(ROUTE)


def test_threaded_native_reads_are_complete_and_serialized(native):
    reader = native.reader()
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(reader, [deepcopy(ROUTE) for _number in range(8)]))
    assert all(len(result["members"]) == 3 for result in results)
    assert [command["type"] for command in native.provider.commands] == [11035, 11040, 11040, 11035] * 8


def test_missing_registry_is_not_created(tmp_path):
    database = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        wecom_members.read_registry(database, ROUTE["binding_id"], 1)
    assert not database.exists()


@pytest.mark.parametrize("failure", ["scope", "duplicate", "root_object", "empty_list", "relative_path",
                                     "missing_endpoint", "missing_client", "missing_route", "missing_registry",
                                     "missing_runtime", "unknown_option", "relative_source"])
def test_route_configuration_rejects_partial_duplicate_or_out_of_scope_sources(tmp_path, failure):
    options, _registered, _state = native_files(tmp_path / "native")
    rows = [options]
    scope = ROUTE["scope"]
    if failure == "scope":
        scope += "-wrong"
    elif failure == "duplicate":
        rows.append(deepcopy(options))
    elif failure == "root_object":
        rows = {"routes": rows}
    elif failure == "empty_list":
        rows = []
    elif failure in {"missing_endpoint", "missing_client", "missing_route", "missing_registry", "missing_runtime"}:
        field = {"missing_endpoint": "endpoint", "missing_client": "client_id", "missing_route": "route",
                 "missing_registry": "registry_db", "missing_runtime": "runtime_state_file"}[failure]
        options.pop(field)
    elif failure == "unknown_option":
        options["provider"] = "arbitrary.module"
    elif failure == "relative_source":
        options["registry_db"] = "relative/registry.db"
    config_file = tmp_path / "members.json"
    config_file.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(ValueError):
        wecom_members.build_wecom_members_reader("relative-members.json" if failure == "relative_path" else config_file,
                                                scope)


@pytest.fixture
def native_http(tmp_path):
    provider = SyntheticProvider()
    transport = SimpleNamespace(mode="normal", redirected=0)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if transport.mode == "redirect":
                self.send_response(302)
                self.send_header("Location", "/unexpected-target")
                self.end_headers()
                return
            self.send_response(503 if transport.mode == "server_error" else 200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if transport.mode == "oversized":
                self.wfile.write(b" " * (2 * 1024 * 1024 + 1))
            else:
                response = provider.post(transport.endpoint, payload, 5)
                self.wfile.write(json.dumps(response).encode("utf-8"))

        def do_GET(self):
            transport.redirected += 1
            self.send_response(200)
            self.end_headers()

        def log_message(self, *arguments):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    transport.endpoint = f"http://127.0.0.1:{server.server_port}/api/client/ExecCommand"
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()
    transport.options, _registered, _state = native_files(tmp_path, endpoint=transport.endpoint)
    try:
        yield transport
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)
        assert not worker.is_alive()


def test_native_transport_ignores_proxy_and_reads_only_explicit_synthetic_loopback(native_http, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")
    result = WeComMembers(native_http.options, clock=lambda: NOW)(ROUTE)
    assert len(result["members"]) == 3


@pytest.mark.parametrize("failure", ["redirect", "oversized", "server_error"])
def test_native_transport_rejects_redirects_oversized_responses_and_non_success(native_http, failure):
    native_http.mode = failure
    with pytest.raises(wecom_members.MembersUnavailable) as error:
        WeComMembers(native_http.options, clock=lambda: NOW)(ROUTE)
    if failure == "oversized":
        assert str(error.value) == "native roster response is too large"
    assert native_http.redirected == 0


def test_registry_filename_is_uri_escaped_and_never_creates_a_missing_database(tmp_path):
    options, registered, _state = native_files(tmp_path / "registry # &")
    assert wecom_members.read_registry(options["registry_db"], ROUTE["binding_id"], 1) == registered
