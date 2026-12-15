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
import uuid
import urllib.request

from .contracts import IntegrationUnavailable


CONFIG_FIELDS = {"base_url", "cookie", "timeout_seconds"}
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class AllianceShortlinkClient:
    """Bounded transport for the alliance collection sharing endpoints."""

    def __init__(self, config):
        if not isinstance(config, dict) or config.keys() != CONFIG_FIELDS:
            raise ValueError("alliance shortlink config must contain base_url, cookie and timeout_seconds")
        base_url = config["base_url"]
        cookie = config["cookie"]
        timeout_seconds = config["timeout_seconds"]
        if (not isinstance(base_url, str) or not base_url
                or not isinstance(cookie, str) or not cookie
                or type(timeout_seconds) is not int or not 3 <= timeout_seconds <= 120):
            raise ValueError("invalid alliance shortlink settings")
        self.base_url = base_url.rstrip("/")
        self.cookie = cookie
        self.timeout_seconds = timeout_seconds

    def _post(self, path, body):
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
            raise IntegrationUnavailable(f"alliance shortlink http {status}")
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError) as error:
            raise IntegrationUnavailable("alliance shortlink response is not valid JSON") from error
        if not isinstance(payload, dict):
            raise IntegrationUnavailable("alliance shortlink response is invalid")
        code = payload.get("respCode")
        if code not in (0, None):
            raise IntegrationUnavailable(str(payload.get("errorMsg") or f"alliance respCode={code}"))
        return payload.get("respData") or {}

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
