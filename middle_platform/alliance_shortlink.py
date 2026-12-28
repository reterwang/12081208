"""Alliance mini-program sharing client: collections and short links.

Verified live on 2026-12-12 against ``heromanage.zhuanspirit.com`` with the
operator scan-login cookie:

- ``collection/save`` (create): ``requestKey`` (uuid4, idempotent) +
  ``groupId`` + optional ``name`` + ``selection.itemIds`` (array order is the
  collection display order) + ``validity``; returns ``collectionId``/``version``
  with ``link`` left null.
- ``collection/link``: returns a fresh ``#小程序://侠客汇/<code>`` per call;
  the collection keeps one stable link token, so previously issued codes keep
  resolving. The link is never written back into ``collection/list``.
- HTTP 302 means the SSO cookie expired; all requests must disable the local
  proxy or TLS handshakes fail.

Credentials live in the instance-level deployment config and never enter Git.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
import urllib.request
from pathlib import Path

from .contracts import IntegrationUnavailable


CONFIG_FIELDS = {"base_url", "cookie", "timeout_seconds"}
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
ZZCLI_API_BASE_URL = "https://heromanage.zhuanspirit.com/system/api/hero/alliance"
ZZCLI_COMMANDS = {"list": "alliance collection list", "save": "alliance collection save",
                 "link": "alliance collection link"}
ZZCLI_CONFIG_PATH = Path(__file__).with_name("alliance_shortlink_zzcli.json")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class AllianceShortlinkClient:
    """Bounded transport for the alliance collection sharing endpoints."""

    def __init__(self, config):
        if not isinstance(config, dict):
            raise ValueError("invalid alliance shortlink config")
        base_url = config.get("base_url")
        timeout_seconds = config.get("timeout_seconds")
        auth_mode = (config.get("auth_mode") or os.environ.get("TRADE_ALLIANCE_SHORTLINK_AUTH_MODE")
                    or ("cookie" if "cookie" in config else "zzcli"))
        common_fields = {"base_url", "timeout_seconds", "auth_mode"}
        allowed_fields = common_fields | {"cookie", "zzcli_path"}
        if (not {"base_url", "timeout_seconds"}.issubset(config) or config.keys() - allowed_fields
                or not isinstance(base_url, str) or not base_url
                or type(timeout_seconds) is not int or not 3 <= timeout_seconds <= 120):
            raise ValueError("invalid alliance shortlink settings")
        if auth_mode not in ("cookie", "zzcli"):
            raise ValueError("alliance shortlink auth_mode must be cookie or zzcli")
        if auth_mode == "cookie" and (not isinstance(config.get("cookie"), str) or not config["cookie"]):
            raise ValueError("cookie auth requires a shortlink cookie")
        if auth_mode == "zzcli" and base_url.rstrip("/") != ZZCLI_API_BASE_URL:
            raise ValueError("ZZ CLI auth requires the alliance API base URL")
        self.base_url = base_url.rstrip("/")
        self.auth_mode = auth_mode
        self.cookie = config.get("cookie") if auth_mode == "cookie" else None
        self.timeout_seconds = timeout_seconds
        self.zzcli_path = None
        self._zzcli_profile_verified = False
        if auth_mode == "zzcli":
            self.zzcli_path = (config.get("zzcli_path") or os.environ.get("TRADE_ALLIANCE_ZZCLI_PATH")
                               or shutil.which("zzcli.exe") or shutil.which("zzcli"))
            if not isinstance(self.zzcli_path, str) or not self.zzcli_path:
                raise ValueError("ZZ CLI auth requires zzcli.exe on PATH or TRADE_ALLIANCE_ZZCLI_PATH")
            if not ZZCLI_CONFIG_PATH.is_file():
                raise ValueError("ZZ CLI alliance command config is missing")

    def _zzcli_environment(self):
        environment = os.environ.copy()
        environment.pop("PYTHONHOME", None)
        for name in ("NO_PROXY", "no_proxy"):
            entries = [entry.strip() for entry in environment.get(name, "").split(",") if entry.strip()]
            if "heromanage.zhuanspirit.com" not in entries:
                entries.append("heromanage.zhuanspirit.com")
            environment[name] = ",".join(entries)
        return environment

    def _zzcli_call(self, operation, body, *, dry_run=False):
        command = ZZCLI_COMMANDS[operation]
        args = [self.zzcli_path, "--config", str(ZZCLI_CONFIG_PATH)]
        if dry_run:
            args.extend(("-vv", "--dry-run"))
        args.extend(("--body", "@-", *command.split()))
        try:
            result = subprocess.run(
                args,
                input=json.dumps(body, ensure_ascii=False),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds + 5,
                env=self._zzcli_environment())
        except subprocess.TimeoutExpired:
            raise IntegrationUnavailable("ZZ CLI alliance shortlink request timed out") from None
        except OSError:
            raise IntegrationUnavailable("ZZ CLI alliance shortlink request could not start") from None
        if result.returncode != 0:
            raise IntegrationUnavailable("ZZ CLI alliance shortlink request failed")
        return result

    def _verify_zzcli_bot_profile(self):
        if self._zzcli_profile_verified:
            return
        result = self._zzcli_call("link", {"collectionId": "profile-check"}, dry_run=True)
        output = "\n".join(part for part in (result.stdout, result.stderr) if part)
        profile_source = re.search(
            r"(?im)\[zzcli\]\s+profile\s+命中:\s+hostname=heromanage\.zhuanspirit\.com,"
            r"\s+path=/system/api/hero/alliance/collection/link(?:,|\s)", output)
        cookie_line = re.search(r"(?im)(?:^|\n)>\s*cookie:\s*([^\r\n]*)", output)
        if not cookie_line:
            cookie_line = re.search(r"(?im)\[zzcli\]\s+profile\s+cookie:\s*([^\r\n]*)", output)
        if (not profile_source or not cookie_line
                or not re.search(r"(?:^|;\s*)sso_code=BOT_[A-Za-z0-9_-]+(?:;|$)", cookie_line.group(1))):
            raise IntegrationUnavailable("ZZ CLI has no persistent BOT Token profile for alliance shortlinks")
        self._zzcli_profile_verified = True

    @staticmethod
    def _decode_payload(raw):
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError) as error:
            raise IntegrationUnavailable("alliance shortlink response is not valid JSON") from error
        if not isinstance(payload, dict):
            raise IntegrationUnavailable("alliance shortlink response is invalid")
        if payload.get("ssoErrorCode") is not None:
            raise IntegrationUnavailable(str(payload.get("ssoErrorMessage") or
                                              f"alliance SSO error {payload['ssoErrorCode']}"))
        code = payload.get("respCode")
        if code not in (0, None):
            raise IntegrationUnavailable(str(payload.get("errorMsg") or f"alliance respCode={code}"))
        return payload.get("respData") or {}

    def _post(self, path, body):
        if self.auth_mode == "zzcli":
            operation = path.rsplit("/", 1)[-1]
            if operation not in ZZCLI_COMMANDS:
                raise ValueError("unsupported ZZ CLI alliance shortlink operation")
            self._verify_zzcli_bot_profile()
            result = self._zzcli_call(operation, body)
            return self._decode_payload(result.stdout.encode("utf-8"))
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Cookie": self.cookie, "Content-Type": "application/json",
                     "User-Agent": USER_AGENT},
            method="POST")
        try:
            response = _opener().open(request, timeout=self.timeout_seconds)
            status = response.getcode()
            raw = response.read()
        except urllib.error.HTTPError as error:
            status = error.code
            raw = error.read()
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise IntegrationUnavailable("alliance shortlink request failed") from error
        if status in (301, 302):
            raise IntegrationUnavailable("短链接口登录态已过期（302 跳转 SSO），请重新扫码更新 Cookie")
        if status != 200:
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                payload = None
            if isinstance(payload, dict) and payload.get("ssoErrorCode") is not None:
                return self._decode_payload(raw)
            raise IntegrationUnavailable(f"alliance shortlink http {status}")
        return self._decode_payload(raw)

    def collection_create(self, group_id, item_ids, *, name="", validity=None, request_key=None):
        """Create a collection; ``item_ids`` order is the collection order."""
        if not item_ids:
            raise ValueError("collection selection requires at least one item")
        request_key = uuid.uuid4() if request_key is None else uuid.UUID(str(request_key))
        payload = {"requestKey": str(request_key), "groupId": str(group_id),
                   "selection": {"itemIds": [str(item) for item in item_ids]},
                   "validity": validity or {"mode": "LONG_TERM"}}
        if name:
            payload["name"] = str(name)
        data = self._post("/collection/save", payload)
        collection_id = data.get("collectionId") if isinstance(data, dict) else None
        if type(collection_id) not in (int, str) or not str(collection_id).strip():
            raise IntegrationUnavailable("alliance collection save returned no collection id")
        return {"collection_id": str(collection_id),
                "version": str(data.get("version") or ""),
                "selected_item_count": data.get("selectedItemCount")}

    def collection_link(self, collection_id):
        """Issue a fresh share code for an existing collection."""
        data = self._post("/collection/link", {"collectionId": str(collection_id)})
        link = data.get("link") if isinstance(data, dict) else None
        if not isinstance(link, str) or not link.strip():
            raise IntegrationUnavailable("alliance collection link unavailable")
        return link.strip()

    def collection_detail(self, collection_id):
        """Read a collection summary plus its ordered selected items."""
        data = self._post("/collection/detail", {"collectionId": str(collection_id)})
        if not isinstance(data, dict) or not isinstance(data.get("summary"), dict):
            raise IntegrationUnavailable("alliance collection detail unavailable")
        return data
