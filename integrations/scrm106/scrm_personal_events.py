"""Classify account-scoped callbacks without guessing undocumented event schemas.

The imported legacy bridge supports 2000 (group) and 2004 (private), using
protobuf-style strings, msgType, newMsgId and createTime. Modern from_wxid/
msg_type callbacks and separate send receipts need an authoritative schema.
"""
from __future__ import annotations

from urllib.parse import quote, unquote


def _identifier(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    result = str(value)
    if not result or len(result) > 256 or any(c.isspace() or ord(c) < 32 for c in result):
        return None
    try:
        result.encode("utf-8")
    except UnicodeError:
        return None
    return result


def personal_conversation_parts(conversation_id: object) -> tuple[str, str, bool] | None:
    """Decode a canonical account-scoped personal conversation, or reject it."""
    if not isinstance(conversation_id, str):
        return None
    parts = conversation_id.split(":")
    if len(parts) != 3 or parts[0] not in {"PS", "PR"}:
        return None
    try:
        account, peer = (unquote(part, errors="strict") for part in parts[1:])
    except UnicodeError:
        return None
    if not _identifier(account) or not _identifier(peer):
        return None
    if [quote(account, safe=""), quote(peer, safe="")] != parts[1:]:
        return None
    is_group = parts[0] == "PR"
    if account.endswith("@chatroom") or peer.endswith("@chatroom") != is_group:
        return None
    return account, peer, is_group


def _string_field(data: dict, key: str) -> str | None:
    nested = data.get(key)
    if key in data and (not isinstance(nested, dict) or not isinstance(nested.get("String"), str)):
        return None
    result = nested.get("String") if isinstance(nested, dict) else None
    flat = data.get(f"{key}.String")
    if result is not None and flat is not None and result != flat:
        return None
    value = result if result is not None else flat
    return value if isinstance(value, str) else None


def _positive_integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    if isinstance(value, str) and (not value.isascii() or not value.isdecimal() or len(value) > 20):
        return None
    number = int(value)
    return number if 0 < number <= 2**64 - 1 else None


def _parse_result(status: str, reason: str, event: dict | None = None) -> dict:
    return {"status": status, "reason": reason, "event": event}


def parse_personal_event(payload: object, *, account_wxid: str) -> dict:
    """Distinguish valid legacy messages, unknown schemas, and malformed inputs.

    The trusted bound account and every explicit account claim must agree.
    Reasons contain fixed codes only. Callers retain unsupported/invalid raw
    callbacks in their durable inbox; this function never changes its input.
    """
    account = _identifier(account_wxid)
    if not account or account.endswith("@chatroom"):
        return _parse_result("invalid", "invalid_bound_account")
    if not isinstance(payload, dict):
        return _parse_result("invalid", "invalid_payload")
    account_keys = ("robot_id", "account_wxid", "account_id")
    identities = [payload[key] for key in account_keys if key in payload]
    if not identities or any(_identifier(value) != account for value in identities):
        return _parse_result("invalid", "account_identity_mismatch")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        return _parse_result("invalid", "invalid_data_wrapper")
    if any(key in data and _identifier(data[key]) != account for key in account_keys):
        return _parse_result("invalid", "account_identity_mismatch")
    event_type = _positive_integer(payload.get("event_type", payload.get("even_type")))
    if "event_type" in payload and "even_type" in payload:
        if event_type != _positive_integer(payload["even_type"]):
            return _parse_result("invalid", "conflicting_event_type")
    if event_type is None:
        return _parse_result("invalid", "invalid_event_type")
    if event_type not in {2000, 2004}:
        return _parse_result("unsupported", "unsupported_event_type")
    legacy_fields = all(key in data for key in ("msgType", "newMsgId", "createTime")) and all(
        key in data or f"{key}.String" in data for key in ("fromUserName", "toUserName")
    )
    if not legacy_fields:
        status = "unsupported" if "from_wxid" in data or "msg_type" in data else "invalid"
        reason = "unconfirmed_callback_schema" if status == "unsupported" else "missing_legacy_message_fields"
        return _parse_result(status, reason)
    message_type = _positive_integer(data.get("msgType"))
    if message_type is None:
        return _parse_result("invalid", "invalid_message_type")
    if message_type != 1:
        return _parse_result("unsupported", "unsupported_message_type")
    source = _identifier(_string_field(data, "fromUserName"))
    target = _identifier(_string_field(data, "toUserName"))
    message_id = _positive_integer(data.get("newMsgId"))
    timestamp = _positive_integer(data.get("createTime"))
    if not source or not target:
        return _parse_result("invalid", "invalid_message_participants")
    if not message_id or not timestamp:
        return _parse_result("invalid", "invalid_message_id_or_time")
    is_group = event_type == 2000
    if is_group:
        if not source.endswith("@chatroom") or target != account:
            return _parse_result("invalid", "invalid_group_participants")
        sender = _identifier(data.get("room_sender_by"))
        if not sender or sender.endswith("@chatroom"):
            return _parse_result("invalid", "invalid_group_sender")
        direction = "out" if sender == account else "in"
        peer = source
        receiver = source if direction == "out" else account
    else:
        if source.endswith("@chatroom") or target.endswith("@chatroom") or source == target:
            return _parse_result("invalid", "invalid_private_participants")
        if source == account:
            direction, peer = "out", target
        elif target == account:
            direction, peer = "in", source
        else:
            return _parse_result("invalid", "unbound_message_participants")
        sender, receiver = source, target
    raw_content = _string_field(data, "content")
    if ("content" in data or "content.String" in data) and raw_content is None:
        return _parse_result("invalid", "invalid_content")
    if is_group and raw_content and ":\n" in raw_content:
        prefix = raw_content.partition(":\n")[0]
        if prefix != sender:
            return _parse_result("invalid", "conflicting_group_sender")
    content = data.get("real_content", raw_content)
    if not isinstance(content, str):
        return _parse_result("invalid", "invalid_content")
    try:
        content.encode("utf-8")
    except UnicodeError:
        return _parse_result("invalid", "invalid_content")
    if is_group and content.startswith(f"{sender}:\n"):
        content = content[len(sender) + 2:]
    if not content.strip() or len(content) > 65536:
        return _parse_result("invalid", "empty_or_oversized_content")
    conversation_id = f"{'PR' if is_group else 'PS'}:{quote(account, safe='')}:{quote(peer, safe='')}"
    event = {
        "type": 11041, "channel": "personal", "robot_id": account,
        "data": {
            "conversation_id": conversation_id, "sender": sender,
            "receiver": receiver, "account_id": account, "direction": direction,
            "content": content, "content_type": 2,
            "server_id": f"personal:{quote(account, safe='')}:{message_id}",
            "send_time": timestamp,
        },
    }
    return _parse_result("normalized", "legacy_text_message", event)


def normalize_personal_event(payload: object, *, account_wxid: str) -> dict | None:
    """Return a normalized message, retaining the original optional-event API."""
    return parse_personal_event(payload, account_wxid=account_wxid)["event"]
