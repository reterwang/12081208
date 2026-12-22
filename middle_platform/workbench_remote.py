"""Authenticated server-side connection to the middle-platform workbench bridge."""
from __future__ import annotations

import http.client
import ipaddress
import json
import math
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from http.cookiejar import CookieJar
from pathlib import Path

from .contracts import IntegrationUnavailable
from .wecom_reply_configuration import UnverifiedInventoryClaim, require_reply_configuration_actor
from .posting_roster import unavailable_roster
from .store import TradeConflict
from .wecom_group_whitelist import unavailable_whitelist
from .workbench_group_send import UNAVAILABLE


BRIDGE_PREFIX = "/api/workbench/bridge"
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 128 * 1024 * 1024
REQUEST_FAILED = "middle platform request failed; inspect external state before retrying a write"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class _RemoteStatus(Exception):
    def __init__(self, status):
        self.status = status


def _base_url(value):
    if (not isinstance(value, str) or not value or any(character.isspace() or ord(character) < 32 for character in value)
            or any(character in value for character in "\\?#")):
        raise ValueError("middle platform URL must be a root HTTP address without credentials")
    try:
        parsed = urllib.parse.urlsplit(value)
        hostname, port = parsed.hostname, parsed.port
        if (parsed.scheme not in {"http", "https"} or not hostname or parsed.username is not None
                or parsed.password is not None or parsed.path not in {"", "/"} or port == 0):
            raise ValueError
        if hostname.casefold() == "localhost":
            loopback = True
        else:
            try:
                address = ipaddress.ip_address(hostname)
                if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                    address = address.ipv4_mapped
                loopback = address.is_loopback
            except ValueError:
                loopback = False
        if parsed.scheme == "http" and not loopback:
            raise ValueError
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
    except ValueError:
        raise ValueError("middle platform URL requires HTTPS outside loopback and no embedded credentials or path") from None


def _segment(value):
    if not isinstance(value, str) or not value or value in {".", ".."}:
        raise ValueError("workbench object identifier is invalid")
    return urllib.parse.quote(value, safe="")


def _operator(value):
    if (not isinstance(value, Mapping) or not isinstance(value.get("id"), str) or not value["id"].strip()
            or not isinstance(value.get("role"), str) or value["role"] not in {"admin", "operator"}):
        raise PermissionError("a local workbench operator is required")
    return {"id": value["id"], "role": value["role"]}


def _payload(value, operator=None):
    if not isinstance(value, Mapping):
        raise ValueError("workbench request must be a JSON object")
    result = dict(value)
    if operator is not None:
        result["_operator"] = _operator(operator)
    elif "_operator" in result:
        raise ValueError("operator identity must come from the local session")
    return result


def _reply_payload(value, operator):
    if not isinstance(value, Mapping) or "_operator" in value:
        raise ValueError("operator identity must come from the local session")
    require_reply_configuration_actor(operator)
    return {**value, "_operator": {"id": operator["id"], "role": operator["role"]}}


def _invalid_constant(value):
    raise ValueError("non-finite JSON number")


class WorkbenchRemoteRuntime:
    mode = "connected"

    def __init__(self, data_dir=None, *, base_url, username, password_file, timeout=20):
        self.lock = threading.RLock()
        self.base_url = _base_url(base_url)
        if not isinstance(username, str) or not username.strip() or len(username) > 200:
            raise ValueError("middle platform username is required")
        if not password_file:
            raise ValueError("middle platform password file is required")
        try:
            self.password_file = Path(password_file)
        except (TypeError, ValueError):
            raise ValueError("middle platform password file is invalid") from None
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout)
                or not 0 < timeout <= 300):
            raise ValueError("middle platform timeout must be between zero and 300 seconds")
        self.username = username
        self.timeout = timeout
        self._cookies = CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                        urllib.request.HTTPCookieProcessor(self._cookies), _NoRedirect())
        self._csrf = None
        self._bridge_ready = False

    def _exchange(self, method, path, payload=None, *, headers=None):
        try:
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8") if payload is not None else None
        except (TypeError, ValueError, UnicodeError, OverflowError):
            raise ValueError("workbench request must contain valid JSON values") from None
        request_headers = {"Accept": "application/json", **(headers or {})}
        if encoded is not None:
            request_headers["Content-Type"] = "application/json"
        snapshot = method == "GET" and path in {BRIDGE_PREFIX + "/state", BRIDGE_PREFIX + "/export"}
        limit = MAX_SNAPSHOT_BYTES if snapshot else MAX_RESPONSE_BYTES
        try:
            request = urllib.request.Request(self.base_url + path, data=encoded, method=method, headers=request_headers)
            with self._opener.open(request, timeout=self.timeout) as response:
                status = response.getcode()
                if not 200 <= status < 300:
                    raise _RemoteStatus(status)
                raw = response.read(limit + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            problem = None
            try:
                if (status == 400 and method == "PUT" and path == BRIDGE_PREFIX + "/wecom-reply-configuration"
                        and error.fp is not None):
                    raw = error.read(4097)
                    if len(raw) <= 4096:
                        problem = UnverifiedInventoryClaim.from_response(json.loads(raw))
            except (OSError, ValueError, RecursionError, http.client.HTTPException):
                pass
            finally:
                error.close()
            if problem is not None:
                raise problem from None
            raise _RemoteStatus(status) from None
        except (OSError, urllib.error.URLError, ValueError, http.client.HTTPException):
            raise IntegrationUnavailable(REQUEST_FAILED) from None
        if len(raw) > limit:
            raise IntegrationUnavailable("middle platform response exceeds the allowed size")
        try:
            result = json.loads(raw.decode("utf-8"), parse_constant=_invalid_constant)
        except (ValueError, UnicodeError, RecursionError):
            raise IntegrationUnavailable("middle platform returned invalid JSON") from None
        if not isinstance(result, dict) or result.get("ok") is False:
            raise IntegrationUnavailable("middle platform returned an invalid response")
        return result

    def _login(self):
        self._csrf = None
        self._cookies.clear()
        try:
            password = self.password_file.read_text(encoding="utf-8").strip()
        except (OSError, ValueError, UnicodeError):
            raise IntegrationUnavailable("middle platform password file is unavailable") from None
        if not password:
            raise IntegrationUnavailable("middle platform password file is empty")
        try:
            result = self._exchange("POST", "/api/session", {"username": self.username, "password": password})
        except _RemoteStatus as error:
            if error.status in {401, 403}:
                raise PermissionError("middle platform session login was rejected") from None
            raise IntegrationUnavailable("middle platform session endpoint is unavailable") from None
        csrf = result.get("csrf")
        if (result.get("authenticated") is not True or not isinstance(csrf, str) or not csrf or len(csrf) > 1024
                or any(character.isspace() or ord(character) < 33 or ord(character) > 126 for character in csrf)):
            raise IntegrationUnavailable("middle platform did not establish an authenticated session")
        self._csrf = csrf

    def _authenticated(self, method, path, payload=None, *, headers=None, object_path=False):
        if self._csrf is None:
            self._login()
        for attempt in range(2):
            request_headers = dict(headers or {})
            if method not in {"GET", "HEAD", "OPTIONS"}:
                request_headers["X-CSRF-Token"] = self._csrf
            try:
                return self._exchange(method, BRIDGE_PREFIX + path, payload, headers=request_headers)
            except _RemoteStatus as error:
                if error.status == 401 and attempt == 0:
                    self._login()
                    continue
                if error.status == 401:
                    self._csrf = None
                    raise PermissionError("middle platform session authentication failed") from None
                if error.status == 403:
                    raise PermissionError("middle platform permission denied") from None
                if error.status == 409:
                    raise TradeConflict("middle platform object changed; refresh before retrying") from None
                if error.status == 404:
                    if object_path:
                        raise KeyError("middle platform object is unavailable") from None
                    raise IntegrationUnavailable("middle platform workbench bridge is unavailable") from None
                if error.status in {400, 422}:
                    raise ValueError("middle platform rejected the workbench request") from None
                if 300 <= error.status < 400:
                    raise IntegrationUnavailable("middle platform redirects are not permitted") from None
                raise IntegrationUnavailable(REQUEST_FAILED) from None

    def _request(self, method, path, payload=None, *, headers=None, object_path=False):
        with self.lock:
            if path != "/state" and not self._bridge_ready:
                self._authenticated("GET", "/state", headers={"X-Workbench-Probe": "1"})
                self._bridge_ready = True
            result = self._authenticated(method, path, payload, headers=headers, object_path=object_path)
            if path == "/state":
                self._bridge_ready = True
            return result

    def _reply_request(self, method, path, payload=None):
        with self.lock:
            return self._authenticated(method, path, payload)

    def snapshot(self, operator):
        _operator(operator)
        result = self._request("GET", "/state")
        connection = result.get("connection", {})
        if not isinstance(connection, dict):
            raise IntegrationUnavailable("middle platform returned an invalid connection status")
        return {**result, "operator": dict(operator), "connection": {**connection, "mode": self.mode, "base_url": self.base_url}}

    def alliance_onsale(self, operator, limit=1000, offset=0, group_id=None):
        _operator(operator)
        query = urllib.parse.urlencode({"limit": limit, "offset": offset, **({"group_id": group_id} if group_id else {})})
        try:
            return self._request("GET", "/alliance-onsale?" + query, object_path=True)
        except KeyError:
            return {"enabled": False, "available": False, "complete": False, "observed_at": None,
                    "refreshed_at": None, "total_rows": 0, "rows": [], "limit": limit, "offset": offset,
                    "truncated": False}

    def detail(self, kind, identifier):
        return self._request("GET", "/matters/" + _segment(kind) + "/" + _segment(identifier), object_path=True)

    def decide(self, kind, identifier, payload, operator):
        return self._request("POST", "/matters/" + _segment(kind) + "/" + _segment(identifier) + "/decisions",
                             _payload(payload, operator), object_path=True)

    def inspect_action(self, identifier, payload, operator):
        return self._request("POST", "/matters/action/" + _segment(identifier) + "/inspect",
                             _payload(payload, operator), object_path=True)

    def control(self, payload, operator):
        return self._request("POST", "/controls", _payload(payload, operator))

    def preview_policy(self, payload):
        return self._request("POST", "/policies/preview", _payload(payload))

    def save_policy(self, payload, operator):
        return self._request("POST", "/policies", _payload(payload, operator))

    def wecom_reply_templates(self):
        return self._reply_request("GET", "/settings/wecom-reply-templates")

    def save_wecom_reply_templates(self, payload, operator):
        require_reply_configuration_actor(operator, editing=True)
        return self._reply_request("PUT", "/settings/wecom-reply-templates", _reply_payload(payload, operator))

    def wecom_reply_configuration(self, operator):
        require_reply_configuration_actor(operator)
        return self._reply_request("GET", "/wecom-reply-configuration")

    def preview_wecom_reply_configuration(self, payload, operator):
        return self._reply_request("POST", "/wecom-reply-configuration/preview", _reply_payload(payload, operator))

    def save_wecom_reply_configuration(self, payload, operator):
        require_reply_configuration_actor(operator, editing=True)
        return self._reply_request("PUT", "/wecom-reply-configuration", _reply_payload(payload, operator))

    def wecom_group_arrivals(self, operator):
        _operator(operator)
        return self._request("GET", "/wecom-group-arrivals")

    def follow_wecom_group_arrival(self, identifier, payload, operator):
        return self._request("POST", "/wecom-group-arrivals/" + _segment(identifier) + "/followed",
                             _payload(payload, operator), object_path=True)

    def sale_announcements(self, operator):
        _operator(operator)
        return self._request("GET", "/sale-announcements")

    def preview_sale_announcements(self, payload, operator):
        return self._request("POST", "/sale-announcements/preview", _payload(payload, operator))

    def sale_announcement_records(self, payload, operator):
        return self._request("POST", "/sale-announcements/records", _payload(payload, operator))

    def save_sale_announcements(self, payload, operator):
        return self._request("PUT", "/sale-announcements", _payload(payload, operator))

    def activate_sale_announcements(self, payload, operator):
        return self._request("PUT", "/sale-announcements/activation", _payload(payload, operator))

    def wecom_group_rules(self, operator):
        _operator(operator)
        return self._request("GET", "/wecom-group-rules")

    def save_wecom_group_rules(self, payload, operator):
        return self._request("PUT", "/wecom-group-rules/settings", _payload(payload, operator))

    def activate_wecom_group_rule(self, payload, operator):
        return self._request("PUT", "/wecom-group-rules/activation", _payload(payload, operator))

    def wecom_group_whitelist(self, operator):
        actor = _operator(operator)
        query = urllib.parse.urlencode({"operator_id": actor["id"], "operator_role": actor["role"]})
        try:
            return self._request("GET", "/wecom-group-whitelist?" + query, object_path=True)
        except KeyError:
            return unavailable_whitelist()

    def save_wecom_group_whitelist(self, payload, operator):
        actor = _operator(operator)
        if actor["role"] != "admin":
            raise PermissionError("a local workbench administrator is required")
        return self._request("PUT", "/wecom-group-whitelist", _payload(payload, actor))

    def group_invite_sync_snapshot(self, operator):
        actor = _operator(operator)
        query = urllib.parse.urlencode({"operator_id": actor["id"], "operator_role": actor["role"]})
        return self._request("GET", "/group-invite-sync?" + query, object_path=True)

    def save_group_invite_sync_config(self, payload, operator):
        actor = _operator(operator)
        if actor["role"] != "admin":
            raise PermissionError("a local workbench administrator is required")
        return self._request("PUT", "/group-invite-sync/settings", _payload(payload, actor))

    def test_group_invite_sync_account(self, payload, operator):
        actor = _operator(operator)
        return self._request("POST", "/group-invite-sync/test-account", _payload(payload, actor))

    def run_group_invite_sync_now(self, payload, operator):
        actor = _operator(operator)
        if actor["role"] != "admin":
            raise PermissionError("a local workbench administrator is required")
        return self._request("POST", "/group-invite-sync/run", _payload(payload, actor))

    def run_tag_sync(self, payload, operator):
        actor = _operator(operator)
        if actor["role"] != "admin":
            raise PermissionError("a local workbench administrator is required")
        return self._request("POST", "/group-invite-sync/tag-contacts", _payload(payload, actor))

    def group_invite_snapshot(self, operator):
        actor = _operator(operator)
        query = urllib.parse.urlencode({"operator_id": actor["id"], "operator_role": actor["role"]})
        return self._request("GET", "/group-invite?" + query, object_path=True)

    def save_group_invite_config(self, payload, operator):
        actor = _operator(operator)
        if actor["role"] != "admin":
            raise PermissionError("a local workbench administrator is required")
        return self._request("PUT", "/group-invite/settings", _payload(payload, actor))

    def run_group_invite_now(self, payload, operator):
        actor = _operator(operator)
        if actor["role"] != "admin":
            raise PermissionError("a local workbench administrator is required")
        return self._request("POST", "/group-invite/run", _payload(payload, actor))

    def posting_roster(self, operator, group_id=None):
        _operator(operator)
        query = "" if group_id is None else "?" + urllib.parse.urlencode({"group_id": group_id})
        try:
            return self._request("GET", "/wecom-patrol-members" + query, object_path=True)
        except KeyError:
            return unavailable_roster()

    def confirm_posting_roster(self, payload, operator):
        return self._request("PUT", "/wecom-patrol-members", _payload(payload, operator))

    def wecom_global_employees(self, operator):
        _operator(operator)
        try:
            return self._request("GET", "/wecom-global-employees", object_path=True)
        except KeyError:
            return {"configured": False, "available": False, "domains": []}

    def save_wecom_global_employees(self, payload, operator):
        actor = _operator(operator)
        if actor["role"] != "admin":
            raise PermissionError("a local workbench administrator is required")
        return self._request("PUT", "/wecom-global-employees", _payload(payload, actor))

    def group_sends(self, operator):
        actor = _operator(operator)
        query = urllib.parse.urlencode({"operator_id": actor["id"], "operator_role": actor["role"]})
        try:
            return self._request("GET", "/group-sends?" + query, object_path=True)
        except KeyError:
            return UNAVAILABLE

    def submit_group_send(self, payload, operator):
        return self._request("POST", "/group-sends", _payload(payload, operator))

    def directory_update(self, kind, identifier, payload, operator):
        return self._request("POST", "/directory/" + _segment(kind) + "/" + _segment(identifier),
                             _payload(payload, operator), object_path=True)

    def reset(self, scenario_id, operator):
        return self._request("POST", "/simulation/scenes", _payload({"scenario_id": scenario_id}, operator))

    def message(self, payload):
        return self._request("POST", "/simulation/messages", _payload(payload))

    def advance(self, seconds):
        return self._request("POST", "/simulation/advance", {"seconds": seconds})

    def run(self):
        return self._request("POST", "/simulation/run", {})

    def catalog(self, payload):
        return self._request("POST", "/simulation/catalog", _payload(payload))

    def export(self):
        return self._request("GET", "/export")

    def _buyer(self, collection, identifier, viewer):
        if isinstance(viewer, str):
            identity, credential = viewer, ""
        elif isinstance(viewer, Mapping):
            identity, credential = viewer.get("viewer_id"), viewer.get("credential", "")
        else:
            raise PermissionError("buyer identity is invalid")
        if identity is not None and not isinstance(identity, str):
            raise PermissionError("buyer identity is invalid")
        if (not isinstance(credential, str) or len(credential) > 8192
                or any(ord(character) < 33 or ord(character) > 126 for character in credential)):
            raise PermissionError("buyer credential is invalid")
        path = "/buyer/" + collection + "/" + _segment(identifier)
        if identity is not None:
            path += "?" + urllib.parse.urlencode({"viewer_id": identity})
        headers = {"Authorization": "Bearer " + credential} if credential else None
        return self._request("GET", path, headers=headers, object_path=True)

    def buyer_result(self, identifier, viewer):
        return self._buyer("results", identifier, viewer)

    def buyer_goods(self, identifier, viewer):
        return self._buyer("goods", identifier, viewer)
