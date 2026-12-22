"""Read bound native WeCom directories without SCRM writes."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
import time
import urllib.parse
import urllib.request


USER_CONFIG = {
    "route": {"scope": "", "account_id": "", "binding_id": "", "group_id": ""},
    "endpoint": "http://127.0.0.1:8060/api/client/ExecCommand",
    "client_id": 1,
    "registry_db": "",
    "runtime_state_file": "",
    "max_client_id": 10,
    "probe_workers": 4,
    "probe_ttl_seconds": 60.0,
    "cache_seconds": 0,
    "page_size": 100,
    "max_members": 1000,
    "max_groups": 256,
    "native_groups": False,
    "group_directory_cache_seconds": 0.0,
    "timeout": 5,
    "min_join_time": 946684800,
    "read": False,
    "force_refresh": False,
}

ROUTE_FIELDS = {"scope", "account_id", "binding_id", "group_id"}
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def _route_revision(route):
    payload = json.dumps([route["account_id"], route["binding_id"], route["group_id"]],
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _identity_revision(route):
    payload = json.dumps([route["account_id"], route["binding_id"]],
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class MembersUnavailable(Exception):
    """The complete, current, correctly bound native roster could not be proven."""


def _identifier(value):
    return (isinstance(value, str) and 0 < len(value) <= 512
            and all(character.isprintable() and not character.isspace() for character in value))


def _client(value):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise MembersUnavailable("invalid client identity")
    if not str(value).isascii() or not str(value).isdigit() or int(value) <= 0:
        raise MembersUnavailable("invalid client identity")
    return int(value)


def _integer(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise MembersUnavailable("invalid native roster integer")
    return value


def read_registry(registry_db, binding_id, timeout, *, scrm_port=None):
    database = Path(registry_db).resolve(strict=True)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=timeout)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        fields = "b.binding_id,b.instance_id,b.weling_id,b.weling_user_id,b.client_id,b.state,b.version,w.endpoint"
        source = " FROM bindings b JOIN weling_instances w ON w.weling_id=b.weling_id "
        if scrm_port is None:
            rows = connection.execute("SELECT " + fields + source + "WHERE b.binding_id=?", (binding_id,)).fetchall()
        else:
            rows = connection.execute("SELECT " + fields + ",s.base_dir,s.listen_host" + source +
                "JOIN scrm_instances s ON s.instance_id=b.instance_id WHERE s.listen_port=? AND b.state='active'",
                (scrm_port,)).fetchall()
    if (len(rows) != 1 or rows[0]["binding_id"] != binding_id
            or scrm_port is not None and rows[0]["listen_host"] != "127.0.0.1"):
        raise MembersUnavailable("authorized binding is unavailable")
    return dict(rows[0])


def read_runtime_state(runtime_state_file):
    return json.loads(Path(runtime_state_file).read_text(encoding="utf-8-sig"))


def native_scrm_options(options, selection, backend_port):
    if (not isinstance(selection, dict) or set(selection) != {"listen_port", "binding_id", "account_id"}
            or type(selection["listen_port"]) is not int or not 1 <= selection["listen_port"] <= 65535
            or type(backend_port) is not int or not 1 <= backend_port <= 65535
            or not _identifier(selection["binding_id"]) or not _identifier(selection["account_id"])):
        raise ValueError("native SCRM requires an explicit port, binding and account")
    route = {"scope": options["route"]["scope"], "binding_id": selection["binding_id"], "account_id": selection["account_id"]}
    try:
        registry = Path(options["registry_db"])
        if not registry.is_absolute():
            raise MembersUnavailable("invalid registry path")
        registered = read_registry(registry, route["binding_id"], options.get("timeout", USER_CONFIG["timeout"]),
                                   scrm_port=selection["listen_port"])
        base = Path(registered["base_dir"])
        if not base.is_absolute() or registered["weling_user_id"] != route["account_id"]:
            raise MembersUnavailable("invalid operating instance")
        config = read_runtime_state(base / "customer_service_config.json")
        backend_url = f"http://127.0.0.1:{backend_port}"
        if (not isinstance(config, dict) or config.get("messaging_channel") != "wecom"
                or config.get("binding_id") != route["binding_id"] or config.get("MIDDLE_PLATFORM_SCOPE") != route["scope"]
                or config.get("MIDDLE_PLATFORM_URL") not in (backend_url, backend_url + "/")):
            raise MembersUnavailable("invalid operating SCRM configuration")
        resolved = {**options, "route": route, "native_groups": True, "cache_seconds": 0,
                    "endpoint": registered["endpoint"], "client_id": _client(registered["client_id"]),
                    "runtime_state_file": str(base / "state" / "runtime-client.json"),
                    "native_instance": {"listen_port": selection["listen_port"], "instance_id": registered["instance_id"]}}
        WeComMembers(resolved)._registration()
    except (MembersUnavailable, OSError, sqlite3.Error, KeyError, ValueError, TypeError):
        raise ValueError("native SCRM registration, workbench scope or online identity could not be verified") from None
    return resolved


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def post_command(endpoint, payload, timeout):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
    with opener.open(request, timeout=timeout) as response:
        if response.status != 200 or response.geturl() != endpoint:
            raise MembersUnavailable("native roster transport failed")
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise MembersUnavailable("native roster response is too large")
    return json.loads(raw.decode("utf-8-sig"))


_PROBE_SUCCESS_CODES = (None, "", 0, "0", 200, "200")


def probe_live_clients(endpoint, account_id, timeout, *, max_client_id=10, workers=4, post=None):
    """Return the live Client ID that currently owns ``account_id``, or ``None``.

    Weiling reassigns Client IDs on every login, so only the stable ``user_id``
    can identify the bound account.  ``11035`` answers for one client at a
    time (``code=200`` with the account payload while logged in, an error
    otherwise), so the live directory is a bounded probe of Client IDs 1..N.
    """
    post = post or post_command
    limit = int(max_client_id)
    if limit < 1:
        raise MembersUnavailable("native client probe limit is invalid")

    def read(client_id):
        try:
            response = post(endpoint, {"client": int(client_id), "type": 11035,
                                       "data": {}, "getData": True}, timeout)
        except Exception as exc:
            if isinstance(exc, MembersUnavailable):
                raise
            return None
        if not isinstance(response, dict) or response.get("code") not in _PROBE_SUCCESS_CODES:
            return None
        data = response.get("data")
        if not isinstance(data, dict):
            return None
        user_id = str(data.get("user_id") or "").strip()
        return user_id or None

    matches = []
    reachable = False
    with ThreadPoolExecutor(max_workers=max(1, min(int(workers), limit))) as pool:
        for client_id, user_id in enumerate(pool.map(read, range(1, limit + 1)), start=1):
            if user_id is not None:
                reachable = True
            if user_id == account_id:
                matches.append(client_id)
    if len(matches) == 1:
        return matches[0]
    if not reachable:
        raise MembersUnavailable("native V0 directory is unreachable")
    return None


def refresh_registry_client(registry_db, registered, live_client, timeout):
    """Repoint the binding's Client ID without touching its stable identity.

    Only ``client_id``/``version`` are updated and only while the row keeps
    the same binding, active state, and ``weling_user_id``.  The unique
    ``(weling_id, client_id)`` index is checked first so another binding can
    never have its route stolen by this refresh.
    """
    database = Path(registry_db).resolve(strict=True)
    connection = sqlite3.connect(database, timeout=timeout)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT binding_id,weling_id,weling_user_id,client_id,state,version FROM bindings WHERE binding_id=?",
            (registered["binding_id"],),
        ).fetchone()
        if (row is None or row["binding_id"] != registered["binding_id"] or row["state"] != "active"
                or row["weling_user_id"] != registered["weling_user_id"]):
            raise MembersUnavailable("authorized binding changed during client refresh")
        if str(row["client_id"]) == str(live_client):
            return {**registered, "client_id": str(live_client)}
        occupied = connection.execute(
            "SELECT binding_id FROM bindings WHERE weling_id=? AND client_id=? AND binding_id<>?",
            (registered["weling_id"], str(live_client), registered["binding_id"]),
        ).fetchone()
        if occupied:
            raise MembersUnavailable("live client index is owned by another binding")
        connection.execute(
            "UPDATE bindings SET client_id=?,version=version+1,updated_at=unixepoch() WHERE binding_id=?",
            (str(live_client), registered["binding_id"]),
        )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
    return {**registered, "client_id": str(live_client),
            "version": int(registered.get("version") or 0) + 1}


def write_runtime_client(runtime_state_file, state, live_client):
    """Publish the live Client ID to the per-instance runtime state file."""
    path = Path(runtime_state_file).resolve()
    updated = dict(state)
    updated.update({"client_id": str(live_client), "online": True, "updated_at": int(time.time())})
    temporary = path.with_name(path.name + ".refresh.tmp")
    temporary.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return updated


class WeComMembers:
    """Callable posting_roster_reader; failures never return a prior roster."""

    def __init__(self, options, *, post=None, registry_reader=None, state_reader=None,
                 registry_writer=None, state_writer=None,
                 clock=time.time, monotonic=time.monotonic):
        settings = {**USER_CONFIG, **deepcopy(options)}
        route = settings["route"]
        if not isinstance(route, dict) or not all(_identifier(value) for value in route.values()):
            raise ValueError("invalid native WeCom route")
        if set(route) == ROUTE_FIELDS:
            if not route["group_id"].startswith("R:") or len(route["group_id"]) <= 2:
                raise ValueError("invalid native WeCom group")
        elif settings["native_groups"] is not True or set(route) != ROUTE_FIELDS - {"group_id"}:
            raise ValueError("one complete native WeCom route is required")
        self.route = deepcopy(route)
        self.native_instance = settings.get("native_instance")
        self.endpoint = settings["endpoint"]
        try:
            endpoint = urllib.parse.urlsplit(self.endpoint)
            valid_endpoint = (endpoint.scheme == "http" and ipaddress.ip_address(endpoint.hostname).is_loopback
                              and endpoint.port is not None and endpoint.username is None and endpoint.password is None
                              and endpoint.path.lower() == "/api/client/execcommand"
                              and not endpoint.query and not endpoint.fragment)
        except (AttributeError, TypeError, ValueError):
            valid_endpoint = False
        if not valid_endpoint:
            raise ValueError("a fixed loopback Weiling ExecCommand endpoint is required")
        try:
            self.client_id = _client(settings["client_id"])
        except MembersUnavailable as exc:
            raise ValueError("a fixed positive Client ID is required") from exc
        for name in ("registry_db", "runtime_state_file"):
            if not isinstance(settings[name], (str, Path)) or not str(settings[name]):
                raise ValueError("registry and runtime-state paths are required")
        self.registry_db = Path(settings["registry_db"]).resolve()
        self.runtime_state_file = Path(settings["runtime_state_file"]).resolve()
        self.page_size, self.max_members = settings["page_size"], settings["max_members"]
        if (type(self.page_size) is not int or not 1 <= self.page_size <= 1000
                or type(self.max_members) is not int or not 1 <= self.max_members <= 1000):
            raise ValueError("page size and member limit must be between 1 and 1000")
        self.native_groups, self.max_groups = settings["native_groups"], settings["max_groups"]
        if type(self.native_groups) is not bool or type(self.max_groups) is not int or not 1 <= self.max_groups <= 256:
            raise ValueError("invalid native group directory configuration")
        self.group_directory_cache_seconds = settings["group_directory_cache_seconds"]
        if (isinstance(self.group_directory_cache_seconds, bool)
                or not isinstance(self.group_directory_cache_seconds, (int, float))
                or not math.isfinite(self.group_directory_cache_seconds)
                or not 0 <= self.group_directory_cache_seconds <= 10):
            raise ValueError("native group directory cache must be between 0 and 10 seconds")
        self.cache_seconds, self.timeout = settings["cache_seconds"], settings["timeout"]
        if (isinstance(self.cache_seconds, bool) or not isinstance(self.cache_seconds, (int, float))
                or not math.isfinite(self.cache_seconds) or not 0 <= self.cache_seconds <= 10
                or isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float))
                or not math.isfinite(self.timeout) or self.timeout <= 0):
            raise ValueError("cache must be between 0 and 10 seconds and timeout must be positive")
        self.min_join_time = settings["min_join_time"]
        if type(self.min_join_time) is not int or self.min_join_time < 946684800:
            raise ValueError("join-time lower bound must be a plausible Unix timestamp")
        self.max_client_id, self.probe_workers = settings["max_client_id"], settings["probe_workers"]
        if type(self.max_client_id) is not int or not 1 <= self.max_client_id <= 256 \
                or type(self.probe_workers) is not int or not 1 <= self.probe_workers <= 8:
            raise ValueError("client probe limit and worker count must be small positive integers")
        self.probe_ttl_seconds = settings["probe_ttl_seconds"]
        if (isinstance(self.probe_ttl_seconds, bool) or not isinstance(self.probe_ttl_seconds, (int, float))
                or not math.isfinite(self.probe_ttl_seconds) or not 0 <= self.probe_ttl_seconds <= 300):
            raise ValueError("client probe cache must be between 0 and 300 seconds")
        self.post = post or post_command
        self.registry_reader = registry_reader or read_registry
        self.state_reader = state_reader or read_runtime_state
        self.registry_writer = registry_writer or refresh_registry_client
        self.state_writer = state_writer or write_runtime_client
        self.clock, self.monotonic = clock, monotonic
        self._lock = threading.Lock()
        self._cache = None
        self._group_directory_cache = None
        self._live_client_cache = None
        self._metrics = {"directory_reads": 0, "directory_hits": 0, "directory_ms": 0,
                         "roster_reads": 0, "roster_ms": 0, "lock_wait_ms": 0, "errors": 0}

    def metrics(self):
        return dict(self._metrics)

    def _registration(self):
        lookup = {"scrm_port": self.native_instance["listen_port"]} if self.native_instance else {}
        registered = self.registry_reader(self.registry_db, self.route["binding_id"], self.timeout, **lookup)
        state = self.state_reader(self.runtime_state_file)
        if (not isinstance(registered, dict) or not isinstance(state, dict)
                or registered.get("binding_id") != self.route["binding_id"] or registered.get("state") != "active"
                or registered.get("weling_user_id") != self.route["account_id"]
                or registered.get("endpoint") != self.endpoint
                or state.get("binding_id") != self.route["binding_id"] or state.get("online") is not True
                or state.get("weling_user_id") != self.route["account_id"]
                or not _identifier(registered.get("weling_id")) or not _identifier(registered.get("instance_id"))):
            raise MembersUnavailable("authorized binding or runtime identity changed")
        if self.native_instance and (registered["instance_id"] != self.native_instance["instance_id"]
                or (Path(registered["base_dir"]) / "state" / "runtime-client.json").resolve() != self.runtime_state_file
                or _client(registered.get("client_id")) != _client(state.get("client_id"))):
            raise MembersUnavailable("operating instance or client changed")
        return registered, state

    def _binding(self):
        registered, state = self._registration()
        version = _integer(registered.get("version"), 1)
        live_client = self._live_client()
        if (_client(registered.get("client_id")) != live_client
                or _client(state.get("client_id")) != live_client):
            if self.native_instance:
                raise MembersUnavailable("operating client is not current")
            registered, state = self.registry_writer(
                self.registry_db, registered, live_client, self.timeout), self.state_writer(
                self.runtime_state_file, state, live_client)
            if (not isinstance(registered, dict) or not isinstance(state, dict)
                    or registered.get("binding_id") != self.route["binding_id"]
                    or registered.get("state") != "active"
                    or registered.get("weling_user_id") != self.route["account_id"]
                    or _client(registered.get("client_id")) != live_client
                    or _client(state.get("client_id")) != live_client
                    or state.get("binding_id") != self.route["binding_id"]
                    or state.get("online") is not True
                    or state.get("weling_user_id") != self.route["account_id"]):
                raise MembersUnavailable("authorized binding or runtime identity changed")
            version = _integer(registered.get("version"), 1)
        self.client_id = live_client
        return (registered["binding_id"], registered["instance_id"], registered["weling_id"],
                registered["weling_user_id"], self.client_id, version, registered["state"], registered["endpoint"])

    def _live_client(self):
        if self._live_client_cache is not None:
            probed_at, probed = self._live_client_cache
            if 0 <= self.monotonic() - probed_at < self.probe_ttl_seconds:
                return probed
        probed = probe_live_clients(self.endpoint, self.route["account_id"], self.timeout,
                                    max_client_id=self.max_client_id, workers=self.probe_workers,
                                    post=self.post)
        if probed is None:
            raise MembersUnavailable("native account is not in the live V0 directory")
        self._live_client_cache = (self.monotonic(), probed)
        return probed

    def _command(self, command_type, data):
        response = self.post(self.endpoint, {"client": self.client_id, "type": command_type,
                                            "data": data, "getData": True}, self.timeout)
        if not isinstance(response, dict):
            raise MembersUnavailable("invalid native roster response")
        if ("code" in response and (type(response["code"]) not in (int, str)
                                   or str(response["code"]) != "200")):
            raise MembersUnavailable("native roster command failed")
        if "type" in response and (type(response["type"]) is not int or response["type"] != command_type):
            raise MembersUnavailable("native roster command mismatch")
        if "client" in response and _client(response["client"]) != self.client_id:
            raise MembersUnavailable("native roster client mismatch")
        if not isinstance(response.get("data"), dict):
            raise MembersUnavailable("native roster data is unavailable")
        return response["data"]

    def _verify_account(self):
        if self._command(11035, {}).get("user_id") != self.route["account_id"]:
            raise MembersUnavailable("native account identity changed")

    def _members(self, route):
        members = {}
        pagination, totals, page_num = None, None, 1
        while True:
            data = self._command(11040, {"conversation_id": route["group_id"],
                                         "page_num": page_num, "page_size": self.page_size})
            echoed_group = data.get("conversation_id")
            if ("conversation_id" in data and echoed_group != route["group_id"]
                    or _integer(data.get("page_num"), 1) != page_num
                    or _integer(data.get("page_size"), 1) != self.page_size):
                raise MembersUnavailable("native roster pagination is invalid")
            mode = "totals" if "total" in data or "total_page" in data else "has_more"
            if pagination is None:
                pagination = mode
            if pagination != mode:
                raise MembersUnavailable("native roster changed during pagination")
            current = data.get("member_list")
            if not isinstance(current, list) or len(current) > self.page_size:
                raise MembersUnavailable("native roster page is incomplete")
            if mode == "totals":
                total = _integer(data.get("total"))
                page_count = _integer(data.get("total_page"))
                if (echoed_group != route["group_id"] or total > self.max_members
                        or (total > 0 and page_count != (total + self.page_size - 1) // self.page_size)
                        or (total == 0 and page_count not in (0, 1))):
                    raise MembersUnavailable("native roster pagination is invalid")
                if totals is None:
                    totals = (total, page_count)
                if totals != (total, page_count):
                    raise MembersUnavailable("native roster changed during pagination")
                expected_count = min(self.page_size, max(0, total - (page_num - 1) * self.page_size))
                more = page_num < page_count
                if len(current) != expected_count:
                    raise MembersUnavailable("native roster page is incomplete")
                if "has_more" in data and (type(data["has_more"]) is not bool or data["has_more"] != more):
                    raise MembersUnavailable("native roster pagination is inconsistent")
            else:
                more = data.get("has_more")
                if (type(more) is not bool or (more and len(current) != self.page_size)
                        or (not current and echoed_group != route["group_id"])):
                    raise MembersUnavailable("native roster completeness is unproven")
            if len(members) + len(current) > self.max_members:
                raise MembersUnavailable("native roster exceeds the authorized limit")
            for member in current:
                if not isinstance(member, dict):
                    raise MembersUnavailable("invalid native member")
                if ((mode == "has_more" or "conversation_id" in member)
                        and member.get("conversation_id") != route["group_id"]):
                    raise MembersUnavailable("native member group is unproven")
                identifier = member.get("user_id")
                joined_at = member.get("join_time")
                if isinstance(joined_at, str) and joined_at.isascii() and joined_at.isdigit():
                    joined_at = int(joined_at)
                joined_at = _integer(joined_at, self.min_join_time)
                if not _identifier(identifier) or identifier in members or joined_at > int(self.clock()) + 5:
                    raise MembersUnavailable("native member identity or join time is unproven")
                nickname = ""
                for field in ("room_nickname", "group_nickname", "username", "nickname", "realname", "name", "remark"):
                    candidate = member.get(field)
                    if candidate is not None and not isinstance(candidate, str):
                        raise MembersUnavailable("invalid native member display name")
                    if candidate and not nickname:
                        nickname = "".join(character for character in candidate[:200] if character.isprintable())
                proof = json.dumps([route, identifier, joined_at], ensure_ascii=False,
                                   sort_keys=True, separators=(",", ":")).encode("utf-8")
                members[identifier] = {"member_id": identifier,
                    "membership_id": "wecom-join:" + hashlib.sha256(proof).hexdigest(),
                    "nickname": nickname, "current": True, "verified": True,
                    **({"joined_at": joined_at} if self.native_groups else {})}
            if not more:
                break
            if len(members) >= self.max_members:
                raise MembersUnavailable("native roster exceeds the authorized limit")
            page_num += 1
        if totals is not None and len(members) != totals[0]:
            raise MembersUnavailable("native roster is incomplete")
        return [members[identifier] for identifier in sorted(members)]

    def _group_page(self, page_num, pagination):
        data = self._command(11038, {"page_num": page_num, "page_size": self.page_size})
        pages = _integer(data["total_page"]) if "total_page" in data else None
        total = _integer(data["total"]) if "total" in data else None
        metadata = (pages, total, "has_more" in data)
        if (pagination is not None and metadata != pagination
                or pages is None and not {"page_num", "page_size", "has_more"} <= data.keys()
                or "page_num" in data and _integer(data["page_num"], 1) != page_num
                or "page_size" in data and _integer(data["page_size"], 1) != self.page_size):
            raise MembersUnavailable("native group pagination changed or is unproven")
        more = data["has_more"] if pages is None else page_num < pages
        if (type(more) is not bool or data.get("has_more", more) is not more
                or pages is not None and pages > (self.max_groups + self.page_size - 1) // self.page_size):
            raise MembersUnavailable("native group pagination is inconsistent")
        rows = data.get("room_list")
        if (not isinstance(rows, list) or len(rows) > self.page_size or more and len(rows) != self.page_size
                or pages == 0 and rows or page_num > 1 and not rows):
            raise MembersUnavailable("native group page is incomplete")
        received = (page_num - 1) * self.page_size + len(rows)
        if received > self.max_groups or more and received == self.max_groups:
            raise MembersUnavailable("native directory exceeds the authorized limit")
        if total is not None and (not received <= total <= self.max_groups or more != (received < total)):
            raise MembersUnavailable("native group count is invalid")
        return rows, more, metadata

    def group_directory(self, *, force_refresh=False):
        if not self.native_groups:
            raise MembersUnavailable("native group directory is not configured")
        waiting = time.monotonic()
        with self._lock:
            started = time.monotonic()
            self._metrics["lock_wait_ms"] += round((started - waiting) * 1000)
            try:
                before = self._binding()
                if (not force_refresh and self._group_directory_cache is not None
                        and self._group_directory_cache[1] == before
                        and 0 <= self.monotonic() - self._group_directory_cache[0] < self.group_directory_cache_seconds):
                    self._metrics["directory_hits"] += 1
                    return deepcopy(self._group_directory_cache[2])
                self._group_directory_cache = None
                self._metrics["directory_reads"] += 1
                self._verify_account()
                catalog, pagination = {}, None
                page_num = 1
                while True:
                    rows, more, pagination = self._group_page(page_num, pagination)
                    for room in rows:
                        if not isinstance(room, dict):
                            raise MembersUnavailable("invalid native group")
                        group = room.get("conversation_id")
                        if not _identifier(group) or not group.startswith("R:") or len(group) <= 2 or group in catalog:
                            raise MembersUnavailable("invalid or duplicate native group")
                        name = room.get("nickname") or room.get("room_name") or room.get("roomname")
                        if name is not None and not isinstance(name, str):
                            raise MembersUnavailable("invalid native group name")
                        members = room.get("total")
                        if isinstance(members, str) and members.isascii() and members.isdigit() and len(members) <= 10:
                            members = int(members)
                        room_route = {**self.route, "group_id": group}
                        catalog[group] = {"route": room_route,
                            "name": "".join(char for char in (name or "")[:200] if char.isprintable()).strip() or group[:200],
                            "member_count": members if type(members) is int and members >= 0 else None,
                            "binding_revision": _route_revision(room_route),
                            "identity_revision": _identity_revision(room_route)}
                    if not more:
                        break
                    page_num += 1
                self._verify_account()
                if self._binding() != before:
                    raise MembersUnavailable("native groups or binding changed during directory read")
                entries = list(catalog.values())
                self._group_directory_cache = (self.monotonic(), before, deepcopy(entries))
                return entries
            except Exception as error:
                self._metrics["errors"] += 1
                self._group_directory_cache = self._live_client_cache = None
                if isinstance(error, MembersUnavailable):
                    raise
                raise MembersUnavailable("native group directory is unavailable") from None
            finally:
                self._metrics["directory_ms"] += round((time.monotonic() - started) * 1000)

    def __call__(self, route, *, force_refresh=False):
        return self.read(route, force_refresh=force_refresh)

    def read(self, route, *, force_refresh=False):
        waiting = time.monotonic()
        with self._lock:
            started = time.monotonic()
            self._metrics["lock_wait_ms"] += round((started - waiting) * 1000)
            try:
                if (not isinstance(route, dict) or route.keys() != ROUTE_FIELDS
                        or any(route[field] != self.route[field] for field in ROUTE_FIELDS - {"group_id"})
                        or not _identifier(route["group_id"]) or not route["group_id"].startswith("R:")
                        or len(route["group_id"]) <= 2 or not self.native_groups and route != self.route):
                    raise MembersUnavailable("native roster route is not authorized")
                if force_refresh and not self.native_instance:
                    self._live_client_cache = None
                before = self._binding()
                if self._cache is not None and not force_refresh:
                    cached_at, cached_binding, cached = self._cache
                    if cached_binding == before and cached["route"] == route and 0 <= self.monotonic() - cached_at < self.cache_seconds:
                        return deepcopy(cached)
                self._cache = None
                self._metrics["roster_reads"] += 1
                self._verify_account()
                members = self._members(route)
                self._verify_account()
                if self._binding() != before:
                    raise MembersUnavailable("authorized binding changed during roster read")
                result = {"route": deepcopy(route), "members": members,
                          **({"binding_revision": _route_revision(route), "identity_revision": _identity_revision(route)}
                             if self.native_groups else {})}
                if self.cache_seconds:
                    self._cache = (self.monotonic(), before, deepcopy(result))
                return result
            except Exception as exc:
                self._metrics["errors"] += 1
                self._cache = self._live_client_cache = self._group_directory_cache = None
                if isinstance(exc, MembersUnavailable):
                    raise
                raise MembersUnavailable("current native roster is unavailable") from None
            finally:
                self._metrics["roster_ms"] += round((time.monotonic() - started) * 1000)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("scope", "account_id", "binding_id", "group_id"):
        parser.add_argument("--" + name.replace("_", "-"))
    for name in ("endpoint", "registry_db", "runtime_state_file"):
        parser.add_argument("--" + name.replace("_", "-"))
    for name in ("client_id", "page_size", "max_members", "max_groups", "min_join_time"):
        parser.add_argument("--" + name.replace("_", "-"), type=int)
    for name in ("cache_seconds", "timeout"):
        parser.add_argument("--" + name.replace("_", "-"), type=float)
    for name in ("read", "force_refresh", "native_groups"):
        parser.add_argument("--" + name.replace("_", "-"), action=argparse.BooleanOptionalAction, default=None)
    arguments = vars(parser.parse_args(argv))
    options = deepcopy(USER_CONFIG)
    for name in ROUTE_FIELDS:
        value = arguments.pop(name)
        if value is not None:
            options["route"][name] = value
    options.update({name: value for name, value in arguments.items() if value is not None})
    try:
        reader = WeComMembers(options)
        result = reader.read(options["route"], force_refresh=options["force_refresh"]) if options["read"] else {
            "configured": True, "network_called": False}
    except (ValueError, MembersUnavailable):
        print(json.dumps({"available": False, "reason": "native roster configuration or evidence is unavailable"}))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
