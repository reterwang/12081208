"""Personal WeChat HTTP transport for Weiling (separate from WeCom commands).

This module does not enable callbacks or automatic replies. Callers must bind a
stable wxid and re-resolve its online client before each send.
"""
from __future__ import annotations

import base64
import binascii
import http.client
import json
import urllib.error
import urllib.parse
import urllib.request


class PersonalWeChatError(RuntimeError):
    """The personal channel could not safely complete a request."""

    def __init__(self, message: str, *, delivery_state: str = "failed"):
        super().__init__(message)
        if delivery_state not in {"failed", "unknown"}:
            raise ValueError("不支持的个人微信失败状态")
        self.delivery_state = delivery_state


def _payload_nodes(value: object) -> list[dict]:
    pending = [value]
    nodes = []
    for _depth in range(8):
        following = []
        for item in pending:
            if isinstance(item, str):
                try:
                    item = json.loads(item)
                except ValueError:
                    continue
            if not isinstance(item, dict):
                continue
            nodes.append(item)
            following.extend(item[key] for key in ("data", "result") if key in item)
        if not following:
            break
        pending = following
    return nodes


def _status_code(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value)
    return text if text.lstrip("-").isdigit() else None


def _uncertain_gateway_status(code: str) -> bool:
    return code == "408" or (len(code) == 3 and code.startswith("5"))


def _message_id(nodes: list[dict]) -> str:
    for node in reversed(nodes):
        for key in ("newMsgId", "NewMsgId", "newmsgid", "message_id", "messageId", "msg_id", "msgId", "MsgId", "server_id"):
            value = node.get(key)
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                continue
            text = str(value).strip()
            if text and len(text) <= 256 and not any(character.isspace() or ord(character) < 32 for character in text):
                return text
    return ""


def classify_personal_send_result(result: object) -> dict:
    """Classify command acceptance; even success is not a delivery receipt."""
    nodes = _payload_nodes(result)
    classified = {"state": "unknown", "message_id": _message_id(nodes), "reason": "missing_gateway_status"}
    if not isinstance(result, dict):
        return classified
    outer_code = _status_code(result.get("code"))
    if outer_code is None:
        classified["reason"] = "invalid_gateway_status"
        return classified
    if outer_code != "200":
        if _uncertain_gateway_status(outer_code):
            classified["reason"] = "gateway_result_uncertain"
        else:
            classified.update(state="failed", reason="gateway_rejected")
        return classified
    inner_nodes = _payload_nodes(result.get("data"))
    has_success = False
    has_invalid = False
    for node in inner_nodes:
        for key, accepted in (("code", {"0", "1", "200"}), ("errCode", {"1"})):
            if key not in node:
                continue
            code = _status_code(node[key])
            if code is None:
                has_invalid = True
            elif code not in accepted:
                classified.update(state="failed", reason="command_rejected")
                return classified
            else:
                has_success = True
    if has_invalid:
        classified["reason"] = "invalid_command_status"
    elif has_success:
        classified.update(state="submitted", reason="command_submitted")
    else:
        classified["reason"] = "missing_command_status"
    return classified


def personal_endpoint(endpoint: str, operation: str) -> str:
    """Build a personal endpoint from the configured Weiling HTTP address."""
    parsed = urllib.parse.urlsplit(endpoint)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("微灵地址必须是无凭据和查询参数的 HTTP(S) 地址")
    if operation not in {"Clients", "ExecCommand"}:
        raise ValueError("不支持的个人微信接口")
    return urllib.parse.urlunsplit((
        parsed.scheme, parsed.netloc, f"/api/PersonalWeChat/{operation}", "", "",
    ))


def _identifier(value: object, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise PersonalWeChatError(f"{label} 无效")
    text = str(value).strip()
    if not text or len(text) > 256 or any(c.isspace() or ord(c) < 32 for c in text):
        raise PersonalWeChatError(f"{label} 无效")
    return text


def _recipient(value: object) -> str:
    recipient = _identifier(value, "接收微信账号")
    if recipient.startswith(("S:", "R:", "SIM:")):
        raise PersonalWeChatError("个人微信不能使用企微或模拟会话 ID")
    return recipient


def _media_source(*, path: str, path_field: str, url: str, base64_data: str, max_bytes: int) -> dict:
    if sum(bool(value) for value in (path, url, base64_data)) != 1:
        raise ValueError("媒体必须且只能提供一种来源")
    if path:
        if not isinstance(path, str) or len(path) > 4096 or any(ord(character) < 32 for character in path):
            raise ValueError("媒体路径无效")
        return {path_field: path}
    if url:
        if not isinstance(url, str) or len(url) > 8192 or any(ord(character) < 32 for character in url):
            raise ValueError("媒体 URL 无效")
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.fragment:
            raise ValueError("媒体 URL 必须是无凭据的 HTTP(S) 地址")
        return {"url": url}
    if not isinstance(base64_data, str) or len(base64_data) > ((max_bytes + 2) // 3) * 4:
        raise ValueError("媒体 base64 无效或过大")
    try:
        decoded = base64.b64decode(base64_data, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("媒体 base64 无效") from None
    if not decoded or len(decoded) > max_bytes:
        raise ValueError("媒体 base64 为空或过大")
    return {"base64": base64_data}


def _download_data(media_type: str, data: dict, audio_format: str) -> tuple[str, dict]:
    schemas = {
        "image": ("download_img", {"to_user", "from_user", "start_pos", "total_len", "data_len", "compress_type", "MsgId"}),
        "file": ("download_file", {"from_user", "total_len", "MsgId", "path", "attachid"}),
        "video": ("download_video", {"total_len", "NewMsgId", "path"}),
        "voice": ("download_voice", {"newMsgId", "length", "MsgId"}),
    }
    if media_type not in schemas:
        raise ValueError("不支持的个人微信媒体类型")
    action, required = schemas[media_type]
    allowed = required | ({"format"} if media_type == "voice" else set())
    if not isinstance(data, dict) or not required.issubset(data) or not set(data).issubset(allowed):
        raise ValueError("个人微信媒体下载字段缺失或不受支持")
    validated = dict(data)
    for key, value in validated.items():
        if key in {"start_pos", "total_len", "data_len", "compress_type", "length"}:
            if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).isdigit() or len(str(value)) > 20:
                raise ValueError("个人微信媒体数值字段无效")
        elif key in {"MsgId", "NewMsgId", "newMsgId", "to_user", "from_user"}:
            _identifier(value, "个人微信媒体标识")
        elif not isinstance(value, str) or not value or len(value) > 1024 * 1024 or any(ord(character) < 32 for character in value):
            raise ValueError("个人微信媒体字段无效")
    requested_format = audio_format or validated.get("format", "")
    if requested_format:
        if media_type != "voice" or requested_format not in {"mp3", "wav"}:
            raise ValueError("语音格式只支持 mp3 或 wav")
        if audio_format and validated.get("format", audio_format) != audio_format:
            raise ValueError("语音格式参数冲突")
        validated["format"] = requested_format
    return action, validated


class PersonalWeChatClient:
    """Use the documented personal HTTP protocol without automatic retries."""

    def __init__(
        self, endpoint: str, *, timeout: float = 4, opener=None,
        max_upload_bytes: int = 16 * 1024 * 1024, max_download_bytes: int = 128 * 1024 * 1024,
    ):
        self.clients_url = personal_endpoint(endpoint, "Clients")
        self.command_url = personal_endpoint(endpoint, "ExecCommand")
        if not 0 < timeout <= 30:
            raise ValueError("timeout 必须在 0 到 30 秒之间")
        self.timeout = timeout
        self.opener = opener or urllib.request.urlopen
        for limit in (max_upload_bytes, max_download_bytes):
            if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
                raise ValueError("个人微信媒体大小限制必须为正整数")
        self.max_upload_bytes = max_upload_bytes
        self.max_download_bytes = max_download_bytes

    def _request(self, url: str, payload: dict | None = None) -> dict:
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url, data=body, method="GET" if payload is None else "POST",
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )
        uncertain_state = "failed" if payload is None else "unknown"
        try:
            with self.opener(request, timeout=self.timeout) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise PersonalWeChatError("个人微信响应过大", delivery_state=uncertain_state)
            result = json.loads(raw.decode("utf-8-sig"))
        except (OSError, http.client.HTTPException, urllib.error.URLError, UnicodeError, ValueError):
            raise PersonalWeChatError("个人微信接口请求失败，未自动重试", delivery_state=uncertain_state) from None
        if not isinstance(result, dict) or _status_code(result.get("code")) != "200":
            gateway_code = _status_code(result.get("code")) if isinstance(result, dict) else None
            explicit_rejection = gateway_code is not None and not _uncertain_gateway_status(gateway_code)
            raise PersonalWeChatError(
                "微灵个人微信接口未返回成功状态",
                delivery_state="failed" if explicit_rejection else uncertain_state,
            )
        return result

    def _request_binary(self, payload: dict) -> bytes:
        request = urllib.request.Request(
            self.command_url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
            headers={"Accept": "application/octet-stream, application/json", "Content-Type": "application/json"},
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                headers = getattr(response, "headers", {})
                content_type = str(headers.get("Content-Type", "")).lower()
                content_length = str(headers.get("Content-Length", ""))
                if content_length.isdigit() and int(content_length) > self.max_download_bytes:
                    raise PersonalWeChatError("个人微信媒体响应过大", delivery_state="unknown")
                raw = response.read(self.max_download_bytes + 1)
            if len(raw) > self.max_download_bytes:
                raise PersonalWeChatError("个人微信媒体响应过大", delivery_state="unknown")
            if not raw:
                raise PersonalWeChatError("个人微信媒体响应为空", delivery_state="unknown")
            if "json" in content_type or raw.lstrip().startswith((b"{", b"[", b"\xef\xbb\xbf{")):
                try:
                    result = json.loads(raw.decode("utf-8-sig"))
                except (UnicodeError, ValueError):
                    result = None
                state = classify_personal_send_result(result)["state"]
                raise PersonalWeChatError(
                    "个人微信媒体接口返回 JSON，未取得文件内容",
                    delivery_state="failed" if state == "failed" else "unknown",
                )
            return raw
        except (OSError, http.client.HTTPException, urllib.error.URLError, UnicodeError, ValueError):
            raise PersonalWeChatError("个人微信媒体下载失败，未自动重试", delivery_state="unknown") from None

    def online_clients(self) -> list[dict]:
        """Return validated online identities from PersonalWeChat/Clients."""
        rows = self._request(self.clients_url).get("data")
        if not isinstance(rows, list):
            raise PersonalWeChatError("个人微信账号目录格式不受支持")
        clients = []
        for row in rows:
            if not isinstance(row, dict):
                raise PersonalWeChatError("个人微信账号目录条目无效")
            if row.get("isOnline") not in (True, 1, "true", "1"):
                continue
            clients.append({
                "channel": "personal",
                "client_id": _identifier(row.get("clientId"), "Client ID"),
                "user_id": _identifier(row.get("wxId"), "微信账号"),
                "username": str(row.get("nickname") or ""),
            })
        return clients

    def _bound_account(self, account_wxid: str) -> str:
        account = _identifier(account_wxid, "绑定微信账号")
        directory = self.online_clients()
        matches = [row for row in directory if row["user_id"] == account]
        if len(matches) != 1:
            raise PersonalWeChatError("绑定微信账号离线或存在多个匹配，拒绝发送")
        client_id = matches[0]["client_id"]
        if sum(row["client_id"] == client_id for row in directory) != 1:
            raise PersonalWeChatError("个人微信 Client ID 存在冲突，拒绝发送")
        return account

    def _command(self, *, account_wxid: str, action: str, data: dict) -> dict:
        account = self._bound_account(account_wxid)
        result = self._request(self.command_url, {
            "client": account, "action": action, "data": data,
        })
        for node in _payload_nodes(result.get("data")):
            if "account_wxid" in node and node["account_wxid"] != account:
                raise PersonalWeChatError("个人微信响应账号与绑定不一致，请核对结果", delivery_state="unknown")
        if action in {"get_frien_lists", "update_all_friend"} and isinstance(result.get("data"), dict):
            friend_data = result["data"]
            if "contact_list" in friend_data and not any(key in friend_data for key in ("code", "errCode")):
                from scrm_personal_directory import PersonalDirectoryError, parse_personal_directory
                try:
                    parse_personal_directory(result, "friends", account_wxid=account)
                except PersonalDirectoryError:
                    raise PersonalWeChatError("个人微信好友目录格式不受支持") from None
                return result
        classified = classify_personal_send_result(result)
        if classified["state"] != "submitted":
            raise PersonalWeChatError(
                "个人微信未确认指令成功，请核对结果后再决定是否重发",
                delivery_state=classified["state"],
            )
        return result

    def send_text(self, *, account_wxid: str, recipient_wxid: str, text: str) -> dict:
        """Send once using a stable wxid; return raw command acceptance data."""
        recipient = _recipient(recipient_wxid)
        if not isinstance(text, str) or not text.strip():
            raise ValueError("发送文本不能为空")
        return self._command(
            account_wxid=account_wxid, action="send_text_msg",
            data={"wxid": recipient, "msg": text},
        )

    def friends(self, *, account_wxid: str, refresh: bool = False) -> dict:
        """Read the friend cache, or refresh it once when explicitly requested."""
        if type(refresh) is not bool:
            raise ValueError("好友目录刷新参数必须为布尔值")
        action = "update_all_friend" if refresh else "get_frien_lists"
        return self._command(account_wxid=account_wxid, action=action, data={})

    def groups(self, *, account_wxid: str) -> dict:
        """Request the documented group list without guessing response fields."""
        return self._command(account_wxid=account_wxid, action="get_chatroom_list", data={})

    def room_members(self, *, account_wxid: str) -> dict:
        """Request the documented no-argument member cache operation."""
        return self._command(account_wxid=account_wxid, action="get_room_members", data={})

    def chatroom_info(self, *, account_wxid: str) -> dict:
        """Request group information with the document's empty data object."""
        return self._command(account_wxid=account_wxid, action="get_chatroom_info", data={})

    def group_member_contact(self, *, account_wxid: str, member_wxid: str) -> dict:
        """Request member information using the sole documented wxid field."""
        return self._command(
            account_wxid=account_wxid, action="get_group_member_contact",
            data={"wxid": _recipient(member_wxid)},
        )

    def send_group_at_text(self, *, account_wxid: str, group_wxid: str, member_wxids: list[str], text: str) -> dict:
        """Reject group mentions until the vendor defines the target field."""
        raise PersonalWeChatError("个人微信群目标字段尚未定义，群 @ 消息未发送")

    def send_image(
        self, *, account_wxid: str, recipient_wxid: str, file_path: str = "", url: str = "", base64_data: str = "",
    ) -> dict:
        """Submit an image using the documented filepath, URL or base64 source."""
        data = {"wxid": _recipient(recipient_wxid)}
        data.update(_media_source(path=file_path, path_field="filepath", url=url, base64_data=base64_data, max_bytes=self.max_upload_bytes))
        return self._command(account_wxid=account_wxid, action="send_image_msg", data=data)

    def send_file(self, *, account_wxid: str, recipient_wxid: str, url: str = "", base64_data: str = "") -> dict:
        """Submit a file by URL or base64; its local path field is unspecified."""
        data = {"wxid": _recipient(recipient_wxid)}
        data.update(_media_source(path="", path_field="", url=url, base64_data=base64_data, max_bytes=self.max_upload_bytes))
        return self._command(account_wxid=account_wxid, action="send_file_msg", data=data)

    def send_voice(
        self, *, account_wxid: str, recipient_wxid: str, silk_path: str = "", url: str = "", base64_data: str = "",
    ) -> dict:
        """Submit voice using toWxid and the documented silkPath/source fields."""
        data = {"toWxid": _recipient(recipient_wxid)}
        data.update(_media_source(path=silk_path, path_field="silkPath", url=url, base64_data=base64_data, max_bytes=self.max_upload_bytes))
        return self._command(account_wxid=account_wxid, action="send_voice", data=data)

    def send_mp3_voice(self, *, account_wxid: str, recipient_wxid: str, url: str = "", base64_data: str = "") -> dict:
        """Submit MP3 voice by URL or base64 without guessing a path field."""
        data = {"wxid": _recipient(recipient_wxid)}
        data.update(_media_source(path="", path_field="", url=url, base64_data=base64_data, max_bytes=self.max_upload_bytes))
        return self._command(account_wxid=account_wxid, action="send_mp3_voice", data=data)

    def download_media(self, *, account_wxid: str, media_type: str, data: dict, audio_format: str = "") -> bytes:
        """Download bounded binary using exact message fields and optional MP3/WAV."""
        action, validated = _download_data(media_type, data, audio_format)
        account = self._bound_account(account_wxid)
        return self._request_binary({"client": account, "action": action, "data": validated})
