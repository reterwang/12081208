"""Read explicitly configured WeCom rosters without changing SCRM state."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import hashlib
import ipaddress
import json
import math
from pathlib import Path
import sqlite3
import threading
import time
import urllib.parse
import urllib.request


USER_CONFIG = {
    "route": {"scope": "", "account_id": "", "binding_id": "", "group_id": ""},
    "endpoint": "",
    "client_id": None,
    "registry_db": "",
    "runtime_state_file": "",
    "cache_seconds": 0,
    "page_size": 100,
    "max_members": 1000,
    "timeout": 5,
    "min_join_time": 946684800,
}

ROUTE_FIELDS = {"scope", "account_id", "binding_id", "group_id"}
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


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


def _absolute_path(value):
    if not isinstance(value, (str, Path)) or not str(value) or not Path(value).is_absolute():
        raise ValueError("an explicit absolute native roster path is required")
    return Path(value).resolve()


def read_registry(registry_db, binding_id, timeout):
    database = _absolute_path(registry_db).resolve(strict=True)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=timeout)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        rows = connection.execute(
            "SELECT b.binding_id,b.instance_id,b.weling_id,b.weling_user_id,b.client_id,b.state,b.version,w.endpoint "
            "FROM bindings b JOIN weling_instances w ON w.weling_id=b.weling_id WHERE b.binding_id=?",
            (binding_id,),
        ).fetchall()
    if len(rows) != 1:
        raise MembersUnavailable("authorized binding is unavailable")
    return dict(rows[0])


def read_runtime_state(runtime_state_file):
    return json.loads(_absolute_path(runtime_state_file).read_text(encoding="utf-8-sig"))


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


class WeComMembers:
    """Callable posting_roster_reader; failures never return a prior roster."""

    def __init__(self, options, *, post=None, registry_reader=None, state_reader=None,
                 clock=time.time, monotonic=time.monotonic):
        if not isinstance(options, dict) or set(options) - set(USER_CONFIG):
            raise ValueError("only named native roster settings are supported")
        settings = {**USER_CONFIG, **deepcopy(options)}
        route = settings["route"]
        if (not isinstance(route, dict) or set(route) != ROUTE_FIELDS
                or not all(_identifier(value) for value in route.values())
                or not route["group_id"].startswith("R:") or len(route["group_id"]) <= 2):
            raise ValueError("one complete native WeCom route is required")
        self.route = deepcopy(route)
        self.endpoint = settings["endpoint"]
        try:
            endpoint = urllib.parse.urlsplit(self.endpoint)
            valid_endpoint = (endpoint.scheme == "http" and ipaddress.ip_address(endpoint.hostname).is_loopback
                              and endpoint.port is not None and 1 <= endpoint.port <= 65535
                              and endpoint.username is None and endpoint.password is None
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
        self.registry_db = _absolute_path(settings["registry_db"])
        self.runtime_state_file = _absolute_path(settings["runtime_state_file"])
        self.page_size, self.max_members = settings["page_size"], settings["max_members"]
        if (type(self.page_size) is not int or not 1 <= self.page_size <= 1000
                or type(self.max_members) is not int or not 1 <= self.max_members <= 1000):
            raise ValueError("page size and member limit must be between 1 and 1000")
        self.cache_seconds, self.timeout = settings["cache_seconds"], settings["timeout"]
        if (isinstance(self.cache_seconds, bool) or not isinstance(self.cache_seconds, (int, float))
                or not math.isfinite(self.cache_seconds) or not 0 <= self.cache_seconds <= 10
                or isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float))
                or not math.isfinite(self.timeout) or not 0 < self.timeout <= 30):
            raise ValueError("cache must be between 0 and 10 seconds and timeout between 0 and 30 seconds")
        self.min_join_time = settings["min_join_time"]
        if type(self.min_join_time) is not int or self.min_join_time < 946684800:
            raise ValueError("join-time lower bound must be a plausible Unix timestamp")
        self.post = post or post_command
        self.registry_reader = registry_reader or read_registry
        self.state_reader = state_reader or read_runtime_state
        self.clock, self.monotonic = clock, monotonic
        self._lock = threading.Lock()
        self._cache = None

    def _binding(self):
        registered = self.registry_reader(self.registry_db, self.route["binding_id"], self.timeout)
        state = self.state_reader(self.runtime_state_file)
        if (not isinstance(registered, dict) or not isinstance(state, dict)
                or registered.get("binding_id") != self.route["binding_id"] or registered.get("state") != "active"
                or registered.get("weling_user_id") != self.route["account_id"]
                or registered.get("endpoint") != self.endpoint or _client(registered.get("client_id")) != self.client_id
                or state.get("binding_id") != self.route["binding_id"] or state.get("online") is not True
                or state.get("weling_user_id") != self.route["account_id"]
                or _client(state.get("client_id")) != self.client_id
                or not _identifier(registered.get("weling_id")) or not _identifier(registered.get("instance_id"))):
            raise MembersUnavailable("authorized binding or runtime identity changed")
        version = _integer(registered.get("version"), 1)
        return (registered["binding_id"], registered["instance_id"], registered["weling_id"],
                registered["weling_user_id"], self.client_id, version, registered["state"], registered["endpoint"])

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

    def _members(self):
        members = {}
        pagination, totals, page_num = None, None, 1
        while True:
            data = self._command(11040, {"conversation_id": self.route["group_id"],
                                         "page_num": page_num, "page_size": self.page_size})
            echoed_group = data.get("conversation_id")
            if ("conversation_id" in data and echoed_group != self.route["group_id"]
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
                if (echoed_group != self.route["group_id"] or total > self.max_members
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
                        or (not current and echoed_group != self.route["group_id"])):
                    raise MembersUnavailable("native roster completeness is unproven")
            if len(members) + len(current) > self.max_members:
                raise MembersUnavailable("native roster exceeds the authorized limit")
            for member in current:
                if not isinstance(member, dict):
                    raise MembersUnavailable("invalid native member")
                if ((mode == "has_more" or "conversation_id" in member)
                        and member.get("conversation_id") != self.route["group_id"]):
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
                proof = json.dumps([self.route, identifier, joined_at], ensure_ascii=False,
                                   sort_keys=True, separators=(",", ":")).encode("utf-8")
                members[identifier] = {"member_id": identifier,
                    "membership_id": "wecom-join:" + hashlib.sha256(proof).hexdigest(),
                    "nickname": nickname, "current": True, "verified": True}
            if not more:
                break
            if len(members) >= self.max_members:
                raise MembersUnavailable("native roster exceeds the authorized limit")
            page_num += 1
        if totals is not None and len(members) != totals[0]:
            raise MembersUnavailable("native roster is incomplete")
        return [members[identifier] for identifier in sorted(members)]

    def __call__(self, route, *, force_refresh=False):
        return self.read(route, force_refresh=force_refresh)

    def read(self, route, *, force_refresh=False):
        with self._lock:
            try:
                if not isinstance(route, dict) or route != self.route:
                    raise MembersUnavailable("native roster route is not authorized")
                before = self._binding()
                if self._cache is not None and not force_refresh:
                    cached_at, cached_binding, cached = self._cache
                    if cached_binding == before and 0 <= self.monotonic() - cached_at < self.cache_seconds:
                        return deepcopy(cached)
                self._cache = None
                self._verify_account()
                members = self._members()
                self._verify_account()
                if self._binding() != before:
                    raise MembersUnavailable("authorized binding changed during roster read")
                result = {"route": deepcopy(self.route), "members": members}
                if self.cache_seconds:
                    self._cache = (self.monotonic(), before, deepcopy(result))
                return result
            except Exception as exc:
                self._cache = None
                if isinstance(exc, MembersUnavailable):
                    raise
                raise MembersUnavailable("current native roster is unavailable") from None


def build_wecom_members_reader(config_file, scope):
    """Build a reader from an explicit JSON list; configuration never reads a roster."""
    if config_file is None or config_file == "":
        return None
    if not _identifier(scope):
        raise ValueError("an explicit deployment scope is required for native rosters")
    with _absolute_path(config_file).open("rb") as configured_file:
        raw = configured_file.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("native roster configuration is too large")
    configured_routes = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(configured_routes, list) or not 1 <= len(configured_routes) <= 1000:
        raise ValueError("a finite nonempty native roster route list is required")
    readers = {}
    coordinates = ("scope", "account_id", "binding_id", "group_id")
    required = {"route", "endpoint", "client_id", "registry_db", "runtime_state_file"}
    for options in configured_routes:
        if not isinstance(options, dict) or not required <= set(options):
            raise ValueError("each native roster route requires explicit identity and source settings")
        reader = WeComMembers(options)
        if reader.route["scope"] != scope:
            raise ValueError("native roster route scope does not match deployment")
        identity = tuple(reader.route[field] for field in coordinates)
        if identity in readers:
            raise ValueError("duplicate native roster routes are not supported")
        readers[identity] = reader

    def read(route, *, force_refresh=False):
        if (not isinstance(route, dict) or set(route) != ROUTE_FIELDS
                or not all(_identifier(value) for value in route.values())):
            raise MembersUnavailable("native roster route is not authorized")
        reader = readers.get(tuple(route[field] for field in coordinates))
        if reader is None:
            raise MembersUnavailable("native roster route is not authorized")
        return reader(route, force_refresh=force_refresh)

    return read
