from copy import deepcopy
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from wecom_members import MembersUnavailable, USER_CONFIG, WeComMembers, main, read_registry


ROUTE = {"scope": "synthetic-scope", "account_id": "synthetic-account",
         "binding_id": "synthetic-binding", "group_id": "R:synthetic-group"}
ENDPOINT = "http://127.0.0.1:8060/api/client/ExecCommand"
NOW = 1800000000


def route_revision(route):
    payload = json.dumps([route["account_id"], route["binding_id"], route["group_id"]],
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def identity_revision(route):
    payload = json.dumps([route["account_id"], route["binding_id"]],
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class SyntheticProvider:
    def __init__(self):
        self.members = [{"user_id": "member-" + str(number), "join_time": 1700000000 + number,
                         "room_nickname": "Member " + str(number)} for number in range(3)]
        self.live_client = 1
        self.live_user_id = ROUTE["account_id"]
        self.commands = []
        self.hook = None
        self.failure = False

    def post(self, endpoint, payload, timeout):
        if self.failure:
            raise TimeoutError("synthetic private detail must not escape")
        self.commands.append(deepcopy(payload))
        if payload["type"] == 11035:
            if payload["client"] != self.live_client or self.live_client is None:
                return {"code": 403, "type": 11035, "data": {}}
            response = {"code": 200, "type": 11035, "client": payload["client"],
                        "data": {"user_id": self.live_user_id}}
        else:
            page = payload["data"]["page_num"]
            size = payload["data"]["page_size"]
            response = {"code": 200, "type": 11040, "client": payload["client"], "data": {
                "conversation_id": ROUTE["group_id"], "page_num": page, "page_size": size,
                "total": len(self.members), "total_page": (len(self.members) + size - 1) // size,
                "member_list": deepcopy(self.members[(page - 1) * size:page * size])}}
        if self.hook:
            self.hook(payload, response)
        return response


class WeComMembersTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.options = {"route": ROUTE, "endpoint": ENDPOINT, "client_id": 1,
                        "registry_db": root / "registry.db", "runtime_state_file": root / "state.json",
                        "page_size": 2, "max_client_id": 1, "probe_workers": 1}
        self.registered = {"binding_id": ROUTE["binding_id"], "instance_id": "synthetic-instance",
                           "weling_id": "synthetic-provider", "weling_user_id": ROUTE["account_id"],
                           "state": "active", "client_id": "1", "endpoint": ENDPOINT, "version": 1}
        self.state = {"binding_id": ROUTE["binding_id"], "weling_user_id": ROUTE["account_id"],
                      "client_id": "1", "online": True}
        self.provider = SyntheticProvider()
        self.monotonic = 100.0
        self.registry_writes = 0
        self.state_writes = 0

    def reader(self, **options):
        return WeComMembers({**self.options, **options}, post=self.provider.post,
                            registry_reader=lambda *_arguments: deepcopy(self.registered),
                            state_reader=lambda *_arguments: deepcopy(self.state),
                            registry_writer=self.write_registered,
                            state_writer=self.write_state,
                            clock=lambda: NOW, monotonic=lambda: self.monotonic)

    def write_registered(self, registry_db, registered, live_client, timeout):
        self.registry_writes += 1
        previous = str(registered.get("client_id") or "")
        if previous != str(live_client):
            self.registered["client_id"] = str(live_client)
            self.registered["version"] = int(registered.get("version") or 0) + 1
        return deepcopy(self.registered)

    def write_state(self, runtime_state_file, state, live_client):
        self.state_writes += 1
        self.state.update(client_id=str(live_client), online=True,
                          updated_at=len(self.provider.commands))
        return deepcopy(self.state)

    def assert_unavailable(self, reader=None):
        with self.assertRaises(MembersUnavailable):
            (reader or self.reader())(deepcopy(ROUTE))

    def native_has_more(self, payload, response):
        if payload["type"] != 11040:
            return
        data = response["data"]
        data["has_more"] = data["page_num"] * data["page_size"] < data.pop("total")
        data.pop("total_page")
        data.pop("conversation_id")
        for member in data["member_list"]:
            member["conversation_id"] = ROUTE["group_id"]
            member["join_time"] = str(member["join_time"])
            member["profile_cached"] = True

    def test_complete_pagination_and_account_bracketing(self):
        proof = self.reader()(deepcopy(ROUTE))
        self.assertEqual(proof["route"], ROUTE)
        self.assertEqual([member["member_id"] for member in proof["members"]],
                         ["member-0", "member-1", "member-2"])
        self.assertTrue(all(member["current"] is True and member["verified"] is True
                            for member in proof["members"]))
        self.assertEqual([command["type"] for command in self.provider.commands],
                         [11035, 11035, 11040, 11040, 11035])
        self.assertTrue(all(command["getData"] is True and command["client"] == 1
                            for command in self.provider.commands))

    def test_native_group_directory_is_complete_read_only_and_bound(self):
        rooms = [{"conversation_id": group, "nickname": name, **count} for group, name, count in (
            (ROUTE["group_id"], "Original", {"total": 3}), ("R:second", "Second", {}),
            ("R:third", "Third", {"total": "12"}))]
        calls = []
        incomplete = False

        def post(endpoint, payload, timeout):
            calls.append(payload["type"])
            if payload["type"] != 11038:
                return self.provider.post(endpoint, payload, timeout)
            page, size = payload["data"]["page_num"], payload["data"]["page_size"]
            return {"code": 200, "type": 11038, "client": 1, "data": {"total_page": 2, "total": len(rooms),
                "page_num": page, "page_size": size, "room_list": [] if incomplete and page == 2 else rooms[(page-1)*size:page*size]}}

        reader = self.reader(native_groups=True, group_directory_cache_seconds=2)
        reader.post = post
        directory = reader.group_directory()
        assert [row["member_count"] for row in directory] == [3, None, 12]
        assert [row["binding_revision"] for row in directory] == [route_revision(row["route"]) for row in directory]
        assert len({row["binding_revision"] for row in directory}) == len(rooms)
        assert len({row["identity_revision"] for row in directory}) == 1
        assert all(row["route"]["account_id"] == ROUTE["account_id"] for row in directory)
        assert calls == [11035, 11035, 11038, 11038, 11035]
        self.assertEqual(reader.group_directory(), directory)
        self.assertEqual(calls, [11035, 11035, 11038, 11038, 11035])
        self.registered["version"] += 1
        refreshed = reader.group_directory()
        self.assertEqual(calls[5:], [11035, 11038, 11038, 11035])
        assert reader(ROUTE)["binding_revision"] == route_revision(ROUTE)
        assert reader(ROUTE)["binding_revision"] == refreshed[0]["binding_revision"]
        assert reader(ROUTE)["identity_revision"] == identity_revision(ROUTE)
        assert reader(ROUTE)["identity_revision"] == refreshed[0]["identity_revision"]
        incomplete = True
        self.monotonic += reader.group_directory_cache_seconds
        with self.assertRaises(MembersUnavailable):
            reader.group_directory()
        incomplete = False
        self.state["weling_user_id"] = "unknown-account"
        with self.assertRaises(MembersUnavailable):
            reader.group_directory()
        self.state["weling_user_id"] = ROUTE["account_id"]
        self.registered["version"] += 1
        updated = reader.group_directory()[0]
        assert updated["binding_revision"] == refreshed[0]["binding_revision"]
        assert updated["identity_revision"] == refreshed[0]["identity_revision"]

    def test_native_group_directory_force_refresh_bypasses_short_cache(self):
        room = {"conversation_id": ROUTE["group_id"], "room_name": "First"}
        reader = self.directory_reader([{"has_more": False, "room_list": [room]}], group_directory_cache_seconds=2)
        reader.group_directory()[0]["name"] = "Tampered"
        room["room_name"] = "Changed"
        self.assertEqual(reader.group_directory()[0]["name"], "First")
        self.assertEqual(reader.group_directory(force_refresh=True)[0]["name"], "Changed")
        self.assertEqual(reader.metrics()["directory_reads"], 2)
        self.assertEqual(reader.metrics()["directory_hits"], 1)
        self.state["online"] = False
        with self.assertRaises(MembersUnavailable):
            reader.group_directory()
        self.state["online"] = True
        room["room_name"] = "Recovered"
        self.assertEqual(reader.group_directory()[0]["name"], "Recovered")

    def test_managed_member_refresh_rechecks_profile_and_roster_without_rescanning_clients(self):
        self.options["runtime_state_file"] = self.options["registry_db"].parent / "state" / "runtime-client.json"
        self.registered["base_dir"] = str(self.options["registry_db"].parent)
        reader = self.reader(native_groups=True, native_instance={"listen_port": 18083,
                             "instance_id": self.registered["instance_id"]})
        reader.registry_reader = lambda *args, **kwargs: deepcopy(self.registered)
        reader(ROUTE, force_refresh=True)
        self.provider.commands.clear()
        reader(ROUTE, force_refresh=True)
        self.assertEqual([entry["type"] for entry in self.provider.commands], [11035, 11040, 11040, 11035])
        self.state["client_id"] = "2"
        with self.assertRaises(MembersUnavailable):
            reader(ROUTE, force_refresh=True)

    def directory_reader(self, pages, **options):
        def post(endpoint, payload, timeout):
            if payload["type"] != 11038:
                return self.provider.post(endpoint, payload, timeout)
            page = payload["data"]["page_num"]
            data = {**payload["data"], **pages[page - 1]}
            return {"code": 200, "type": 11038, "client": 1, "data": data}

        reader = self.reader(native_groups=True, **options)
        reader.post = post
        return reader

    def test_native_directory_follows_has_more_and_checks_account_after_last_page(self):
        rooms = [{"conversation_id": "R:" + name, "room_name": name} for name in ("First", "Second", "Third")]
        pages = [{"has_more": True, "room_list": rooms[:2]}, {"has_more": False, "room_list": rooms[2:]}]
        reader = self.directory_reader(pages, max_groups=3)
        assert [row["name"] for row in reader.group_directory()] == ["First", "Second", "Third"]
        assert [command["type"] for command in self.provider.commands] == [11035, 11035, 11035]
        assert not self.registry_writes and not self.state_writes
        for metadata in ({"has_more": False}, {"has_more": False, "total_page": 1, "total": 2}, {"total_page": 1}):
            assert len(self.directory_reader([{**metadata, "room_list": rooms[:2]}]).group_directory()) == 2
        assert self.directory_reader([{"has_more": False, "room_list": []}]).group_directory() == []

        def switch_account(payload, response):
            if payload["type"] == 11035:
                self.registered["version"] += 1

        self.provider.hook = switch_account
        with self.assertRaises(MembersUnavailable):
            reader.group_directory()

    def test_native_directory_never_returns_a_partial_or_contradictory_snapshot(self):
        rooms = [{"conversation_id": group} for group in ("R:first", "R:second", "R:third")]
        first = {"room_list": rooms[:2], "has_more": True}
        last = {"room_list": rooms[2:], "has_more": False}
        for pages in (
            [{"room_list": rooms[:1]}], [{**last, "has_more": 0}], [{**last, "has_more": "false"}],
            [{**last, "page_num": 2}], [{**last, "page_size": 8}], [{**last, "total": 2}],
            [{**first, "total_page": 1}], [{**last, "total_page": 2}], [{**last, "total_page": 1, "has_more": 0}],
            [{**first, "room_list": rooms[:1]}, last], [first, {**last, "room_list": []}],
            [first, {**last, "room_list": rooms[:1]}], [first, {**last, "page_num": 1}],
            [first, {**last, "total_page": 2}], [{**first, "total": 4}, {**last, "total": 3}],
        ):
            with self.subTest(pages=pages), self.assertRaises(MembersUnavailable):
                self.directory_reader(pages).group_directory()
        with self.assertRaises(MembersUnavailable):
            self.directory_reader([first, last], max_groups=2).group_directory()

    def test_default_does_not_cache_confirmation_reads(self):
        reader = self.reader()
        reader(ROUTE)
        reader(ROUTE)
        self.assertEqual(len(self.provider.commands), 9)
        self.assertEqual(USER_CONFIG["cache_seconds"], 0)

    def test_same_membership_is_stable_and_rejoin_changes_it(self):
        reader = self.reader()
        first = reader(ROUTE)["members"][0]
        self.provider.members[0]["room_nickname"] = "Renamed"
        second = reader(ROUTE)["members"][0]
        self.assertEqual(first["membership_id"], second["membership_id"])
        self.provider.members[0]["join_time"] += 1
        third = reader(ROUTE)["members"][0]
        self.assertNotEqual(first["membership_id"], third["membership_id"])
        self.assertEqual(first["member_id"], third["member_id"])

    def test_native_display_fields_only(self):
        self.provider.members[0] = {"user_id": "member-0", "join_time": 1700000000,
                                    "username": "Native\nName", "local_name": "Ignored"}
        self.provider.members[1] = {"user_id": "member-1", "join_time": 1700000001,
                                    "local_name": "Ignored"}
        members = self.reader()(ROUTE)["members"]
        self.assertEqual(members[0]["nickname"], "NativeName")
        self.assertEqual(members[1]["nickname"], "")

    def test_any_route_coordinate_mismatch_stops_before_network(self):
        reader = self.reader()
        for field in ROUTE:
            with self.subTest(field=field):
                with self.assertRaises(MembersUnavailable):
                    reader({**ROUTE, field: ROUTE[field] + "-other"})
        self.assertEqual(self.provider.commands, [])

    def test_registry_binding_state_endpoint_client_and_account_are_required(self):
        mutations = {"state": "paused", "binding_id": "other-binding", "weling_user_id": "other-account",
                     "endpoint": "http://127.0.0.1:8061/api/client/ExecCommand",
                     "weling_id": "", "instance_id": "", "version": 0}
        for field, value in mutations.items():
            with self.subTest(field=field):
                previous = self.registered[field]
                self.registered[field] = value
                self.assert_unavailable()
                self.registered[field] = previous
        self.assertEqual(self.provider.commands, [])

    def test_runtime_identity_required_even_when_registry_matches(self):
        for field, value in (("online", False), ("binding_id", "other-binding"),
                             ("weling_user_id", "other-account")):
            with self.subTest(field=field):
                previous = self.state[field]
                self.state[field] = value
                self.assert_unavailable()
                self.state[field] = previous
        self.assertEqual(self.provider.commands, [])

    def test_live_account_mismatch_prevents_member_query(self):
        def change_account(payload, response):
            if payload["type"] == 11035:
                response["data"]["user_id"] = "another-account"
        self.provider.hook = change_account
        self.assert_unavailable()
        self.assertEqual([command["type"] for command in self.provider.commands], [11035])

    def test_live_account_changes_after_pagination(self):
        def change_account(payload, response):
            if payload["type"] == 11035 and len(self.provider.commands) > 1:
                response["data"]["user_id"] = "another-account"
        self.provider.hook = change_account
        self.assert_unavailable()

    def test_registry_version_changes_during_pagination(self):
        def change_version(payload, response):
            if payload["type"] == 11040:
                self.registered["version"] += 1
        self.provider.hook = change_version
        self.assert_unavailable()

    def test_runtime_client_changes_during_pagination(self):
        def change_client(payload, response):
            if payload["type"] == 11040:
                self.state["client_id"] = "2"
        self.provider.hook = change_client
        self.assertEqual(len(self.reader()(ROUTE)["members"]), 3)
        self.assertEqual(self.state["client_id"], "1")

    def test_metadata_only_runtime_refresh_does_not_change_identity(self):
        def refresh_timestamp(payload, response):
            self.state["updated_at"] = len(self.provider.commands)
        self.provider.hook = refresh_timestamp
        self.assertEqual(len(self.reader()(ROUTE)["members"]), 3)

    def test_live_client_reassignment_refreshes_registry_and_runtime_state(self):
        reader = self.reader(max_client_id=3)
        self.provider.live_client = 2
        self.assertEqual(len(reader(ROUTE)["members"]), 3)
        self.assertEqual(self.registered["client_id"], "2")
        self.assertEqual(self.registered["version"], 2)
        self.assertEqual(self.state["client_id"], "2")
        member_commands = [command for command in self.provider.commands if command["type"] == 11040]
        self.assertTrue(all(command["client"] == 2 for command in member_commands))
        self.assertGreater(self.registry_writes, 0)
        self.assertGreater(self.state_writes, 0)

    def test_stale_configured_client_adopts_persisted_live_client_without_writes(self):
        self.registered["client_id"] = "2"
        self.state["client_id"] = "2"
        self.provider.live_client = 2
        reader = self.reader(client_id=1, max_client_id=3)
        self.assertEqual(len(reader(ROUTE)["members"]), 3)
        self.assertEqual(self.registry_writes, 0)
        self.assertEqual(self.state_writes, 0)
        self.assertEqual(self.registered["version"], 1)
        member_commands = [command for command in self.provider.commands if command["type"] == 11040]
        self.assertTrue(all(command["client"] == 2 for command in member_commands))

    def test_absent_live_account_fails_closed_without_writes(self):
        reader = self.reader(max_client_id=3)
        self.provider.live_client = None
        self.assert_unavailable(reader)
        self.assertEqual(self.registry_writes, 0)
        self.assertEqual(self.state_writes, 0)
        self.assertEqual(self.registered["client_id"], "1")
        self.assertEqual(self.state["client_id"], "1")

    def test_ambiguous_live_directory_fails_closed_without_writes(self):
        reader = self.reader(max_client_id=3)
        previous = self.provider.post
        def duplicated(endpoint, payload, timeout):
            if payload["type"] == 11035 and payload["client"] in (1, 2):
                return {"code": 200, "type": 11035, "data": {"user_id": ROUTE["account_id"]}}
            return previous(endpoint, payload, timeout)
        reader.post = duplicated
        self.assert_unavailable(reader)
        self.assertEqual(self.registry_writes, 0)
        self.assertEqual(self.state_writes, 0)

    def test_unreachable_live_directory_fails_closed_without_writes(self):
        reader = self.reader(max_client_id=3)
        self.provider.failure = True
        self.assert_unavailable(reader)
        self.assertEqual(self.registry_writes, 0)
        self.assertEqual(self.state_writes, 0)

    def test_drift_heals_even_when_config_and_persisted_state_disagree(self):
        reader = self.reader(client_id=3, max_client_id=3)
        self.provider.live_client = 2
        self.assertEqual(len(reader(ROUTE)["members"]), 3)
        self.assertEqual(self.registered["client_id"], "2")
        self.assertEqual(self.state["client_id"], "2")
        self.assertEqual(self.registered["version"], 2)

    def test_incomplete_or_inconsistent_pagination_is_unavailable(self):
        mutations = (("page_num", 2), ("page_size", 100), ("total", 1001), ("total_page", 1),
                     ("total_page", 3), ("conversation_id", "R:other-group"), ("page_num", True),
                     ("total", "3"), ("member_list", []), ("member_list", None))
        for field, value in mutations:
            with self.subTest(field=field, value=value):
                def change_page(payload, response, field=field, value=value):
                    if payload["type"] == 11040:
                        response["data"][field] = value
                self.provider.hook = change_page
                self.assert_unavailable()

    def test_missing_pagination_fields_are_not_inferred(self):
        for field in ("page_num", "page_size", "total", "total_page", "conversation_id", "member_list"):
            with self.subTest(field=field):
                def remove_field(payload, response, field=field):
                    if payload["type"] == 11040:
                        response["data"].pop(field)
                self.provider.hook = remove_field
                self.assert_unavailable()

    def test_later_page_count_change_is_unavailable(self):
        def change_total(payload, response):
            if payload["type"] == 11040 and payload["data"]["page_num"] == 2:
                response["data"]["total"] = 4
                response["data"]["member_list"].append(deepcopy(self.provider.members[0]))
        self.provider.hook = change_total
        self.assert_unavailable()

    def test_duplicates_across_pages_are_not_deduplicated(self):
        self.provider.members[2]["user_id"] = self.provider.members[0]["user_id"]
        self.assert_unavailable()

    def test_invalid_or_missing_member_identity_or_join_time_rejects_whole_roster(self):
        original = deepcopy(self.provider.members)
        mutations = (("user_id", None), ("user_id", "bad id"), ("user_id", 123),
                     ("join_time", None), ("join_time", 0), ("join_time", 123),
                     ("join_time", True), ("join_time", 1700000000.0),
                     ("join_time", "1700000000.0"), ("join_time", NOW + 6),
                     ("join_time", NOW * 1000), ("room_nickname", {}))
        for field, value in mutations:
            with self.subTest(field=field, value=value):
                self.provider.members = deepcopy(original)
                self.provider.members[2][field] = value
                self.assert_unavailable()
        for field in ("user_id", "join_time"):
            with self.subTest(missing=field):
                self.provider.members = deepcopy(original)
                self.provider.members[2].pop(field)
                self.assert_unavailable()

    def test_small_native_clock_skew_is_accepted(self):
        self.provider.members[0]["join_time"] = NOW + 5
        self.assertEqual(len(self.reader()(ROUTE)["members"]), 3)

    def test_optional_envelope_fields_are_checked_when_present(self):
        for field, value in (("code", 403), ("code", 0), ("code", None), ("type", 11038),
                             ("type", "11040"), ("client", 2), ("client", True), ("data", [])):
            with self.subTest(field=field, value=value):
                def change_envelope(payload, response, field=field, value=value):
                    if payload["type"] == 11040:
                        response[field] = value
                self.provider.hook = change_envelope
                self.assert_unavailable()

    def test_documented_responses_without_envelope_fields_are_accepted(self):
        def remove_envelope(payload, response):
            for field in ("code", "type", "client"):
                response.pop(field, None)
        self.provider.hook = remove_envelope
        self.assertEqual(len(self.reader()(ROUTE)["members"]), 3)

    def test_optional_cache_is_bounded_and_force_refresh_reads_native_source(self):
        reader = self.reader(cache_seconds=10)
        first = reader(ROUTE)
        first["members"].clear()
        self.assertEqual(len(reader(ROUTE)["members"]), 3)
        self.assertEqual(len(self.provider.commands), 5)
        self.provider.members.pop()
        self.assertEqual(len(reader.read(ROUTE, force_refresh=True)["members"]), 2)
        self.assertEqual(len(self.provider.commands), 9)
        self.monotonic += 10
        self.assertEqual(len(reader(ROUTE)["members"]), 2)
        self.assertEqual(len(self.provider.commands), 12)

    def test_failed_refresh_never_returns_cached_success(self):
        reader = self.reader(cache_seconds=10)
        reader(ROUTE)
        self.provider.failure = True
        with self.assertRaisesRegex(MembersUnavailable, "^native V0 directory is unreachable$"):
            reader.read(ROUTE, force_refresh=True)
        self.assert_unavailable(reader)
        self.provider.failure = False
        self.provider.members.pop()
        self.assertEqual(len(reader(ROUTE)["members"]), 2)

    def test_cached_roster_does_not_bypass_changed_binding(self):
        reader = self.reader(cache_seconds=10)
        reader(ROUTE)
        self.registered["state"] = "paused"
        self.assert_unavailable(reader)
        self.registered["state"] = "active"
        self.provider.failure = True
        self.assert_unavailable(reader)

    def test_threaded_reads_do_not_interleave_native_snapshots(self):
        reader = self.reader()
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(reader, [deepcopy(ROUTE) for number in range(8)]))
        self.assertEqual(len(results), 8)
        self.assertEqual([command["type"] for command in self.provider.commands],
                         [11035] + [11035, 11040, 11040, 11035] * 8)

    def test_invalid_configuration_stops_without_network(self):
        for name, value in (("endpoint", "http://example.com:8060/api/client/ExecCommand"),
                            ("endpoint", ENDPOINT + "?token=value"),
                            ("endpoint", "http://user:secret@127.0.0.1:8060/api/client/ExecCommand"),
                            ("client_id", True), ("page_size", 0), ("max_members", 1001),
                            ("cache_seconds", 11), ("cache_seconds", float("nan")),
                            ("timeout", 0), ("registry_db", ""), ("min_join_time", 1),
                            ("max_client_id", 0), ("probe_workers", 9),
                            ("probe_ttl_seconds", 301)):
            with self.subTest(name=name, value=value):
                with self.assertRaises(ValueError):
                    self.reader(**{name: value})
        self.assertEqual(self.provider.commands, [])

    def test_real_readers_use_only_temporary_files_and_do_not_update_them(self):
        database = self.options["registry_db"]
        with closing(sqlite3.connect(database)) as connection:
            with connection:
                connection.execute("CREATE TABLE weling_instances(weling_id TEXT, endpoint TEXT)")
                connection.execute("CREATE TABLE bindings(binding_id TEXT,instance_id TEXT,weling_id TEXT,"
                                   "weling_user_id TEXT,client_id TEXT,state TEXT,version INTEGER)")
                connection.execute("INSERT INTO weling_instances VALUES(?,?)", ("synthetic-provider", ENDPOINT))
                connection.execute("INSERT INTO bindings VALUES(?,?,?,?,?,?,?)", (
                    ROUTE["binding_id"], "synthetic-instance", "synthetic-provider", ROUTE["account_id"], "1", "active", 1))
        state_file = self.options["runtime_state_file"]
        state_file.write_text(json.dumps(self.state), encoding="utf-8")
        original_db, original_state = database.read_bytes(), state_file.read_bytes()
        reader = WeComMembers(self.options, post=self.provider.post, clock=lambda: NOW)
        self.assertEqual(len(reader(ROUTE)["members"]), 3)
        self.assertEqual(database.read_bytes(), original_db)
        self.assertEqual(state_file.read_bytes(), original_state)

    def test_missing_registry_is_not_created(self):
        database = self.options["registry_db"]
        with self.assertRaises(FileNotFoundError):
            read_registry(database, ROUTE["binding_id"], 1)
        self.assertFalse(database.exists())

    def test_cli_overrides_config_and_does_not_read_network_by_default(self):
        arguments = []
        for name, value in ROUTE.items():
            arguments.extend(["--" + name.replace("_", "-"), value])
        arguments.extend(["--registry-db", str(self.options["registry_db"]),
                          "--runtime-state-file", str(self.options["runtime_state_file"]),
                          "--page-size", "50", "--cache-seconds", "0", "--no-read"])
        with patch.dict(USER_CONFIG, read=True):
            with patch("wecom_members.post_command", side_effect=AssertionError("network forbidden")):
                with patch("sys.stdout", new_callable=io.StringIO) as output:
                    self.assertEqual(main(arguments), 0)
        self.assertEqual(json.loads(output.getvalue()), {"configured": True, "network_called": False})

    def test_explicit_has_more_native_schema_supports_complete_pagination(self):
        self.provider.hook = self.native_has_more
        proof = self.reader()(ROUTE)
        self.assertEqual(len(proof["members"]), 3)
        self.assertEqual([command["type"] for command in self.provider.commands],
                         [11035, 11035, 11040, 11040, 11035])

    def test_has_more_single_page_and_native_name_fields(self):
        self.provider.members = self.provider.members[:2]
        self.provider.members[0].pop("room_nickname")
        self.provider.members[0]["name"] = "Native name"
        self.provider.members[1].pop("room_nickname")
        self.provider.members[1]["group_nickname"] = "Native group nickname"
        self.provider.hook = self.native_has_more
        proof = self.reader()(ROUTE)
        self.assertEqual([member["nickname"] for member in proof["members"]],
                         ["Native name", "Native group nickname"])
        self.assertEqual(len(self.provider.commands), 4)

    def test_has_more_requires_each_member_to_echo_exact_native_group(self):
        for group in (None, "", "R:other-group"):
            with self.subTest(group=group):
                def change_group(payload, response, group=group):
                    self.native_has_more(payload, response)
                    if payload["type"] == 11040:
                        response["data"]["member_list"][0]["conversation_id"] = group
                self.provider.hook = change_group
                self.assert_unavailable()

    def test_has_more_requires_explicit_boolean_and_rejects_missing_flag(self):
        for more in (None, 0, 1, "false", "true"):
            with self.subTest(more=more):
                def change_more(payload, response, more=more):
                    self.native_has_more(payload, response)
                    if payload["type"] == 11040:
                        response["data"]["has_more"] = more
                self.provider.hook = change_more
                self.assert_unavailable()
        def remove_more(payload, response):
            self.native_has_more(payload, response)
            if payload["type"] == 11040:
                response["data"].pop("has_more")
        self.provider.hook = remove_more
        self.assert_unavailable()

    def test_has_more_true_with_partial_page_is_not_complete(self):
        def partial_page(payload, response):
            self.native_has_more(payload, response)
            if payload["type"] == 11040 and response["data"]["has_more"]:
                response["data"]["member_list"].pop()
        self.provider.hook = partial_page
        self.assert_unavailable()

    def test_has_more_true_cannot_read_past_member_limit(self):
        self.provider.hook = self.native_has_more
        self.assert_unavailable(self.reader(max_members=2))
        self.assertEqual([command["type"] for command in self.provider.commands],
                         [11035, 11035, 11040])

    def test_empty_has_more_roster_requires_root_group_proof(self):
        self.provider.members = []
        self.provider.hook = self.native_has_more
        self.assert_unavailable()
        def root_group(payload, response):
            self.native_has_more(payload, response)
            if payload["type"] == 11040:
                response["data"]["conversation_id"] = ROUTE["group_id"]
        self.provider.hook = root_group
        self.assertEqual(self.reader()(ROUTE)["members"], [])

    def test_native_join_time_string_must_be_ascii_decimal(self):
        for value in ("", "1700000000.0", " 1700000000", "+1700000000", "2026-01-01", "１７００００００００"):
            with self.subTest(value=value):
                def malformed_time(payload, response, value=value):
                    self.native_has_more(payload, response)
                    if payload["type"] == 11040:
                        response["data"]["member_list"][0]["join_time"] = value
                self.provider.hook = malformed_time
                self.assert_unavailable()

    def test_numeric_string_join_time_matches_integer_membership_proof(self):
        original = self.reader()(ROUTE)
        self.provider.hook = self.native_has_more
        current = self.reader()(ROUTE)
        self.assertEqual(original, current)

    def test_pagination_schema_cannot_change_mid_read(self):
        def change_mode(payload, response):
            if payload["type"] == 11040 and payload["data"]["page_num"] == 2:
                self.native_has_more(payload, response)
        self.provider.hook = change_mode
        self.assert_unavailable()

    def test_totals_and_has_more_cannot_contradict_each_other(self):
        def contradict(payload, response):
            if payload["type"] == 11040:
                response["data"]["has_more"] = False
        self.provider.hook = contradict
        self.assert_unavailable()


if __name__ == "__main__":
    unittest.main()
