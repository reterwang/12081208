"""Normalize one account-scoped text-send request and its server response."""
from __future__ import annotations

from urllib.parse import quote

from scrm_personal_events import _identifier, _positive_integer


def _result(status: str, reason: str, event: dict | None = None) -> dict:
    return {"status": status, "reason": reason, "event": event}


def _strict_positive_integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 < value <= 2**64 - 1 else None


def _event_type(payload: dict) -> tuple[int | None, str | None]:
    event_type = _positive_integer(payload.get("event_type", payload.get("even_type")))
    if event_type is None:
        return None, "invalid_event_type"
    if "event_type" in payload and "even_type" in payload:
        if event_type != _positive_integer(payload["even_type"]):
            return None, "conflicting_event_type"
    return event_type, None


def _recipient(item: dict) -> str | None:
    values = []
    if "toUserName" in item:
        nested = item["toUserName"]
        if not isinstance(nested, dict) or not isinstance(nested.get("String"), str):
            return None
        values.append(nested["String"])
    if "toUserName.String" in item:
        if not isinstance(item["toUserName.String"], str):
            return None
        values.append(item["toUserName.String"])
    if not values or any(value != values[0] for value in values):
        return None
    return _identifier(values[0])


def parse_personal_text_send_pair(first: dict, second: dict, *, account_wxid: str) -> dict:
    """Normalize matching event 1/7 text callbacks without mutating either input.

    A result never establishes recipient delivery. Unsupported batches and
    invalid pairs stay available to the caller for durable raw-event handling.
    Reasons are fixed codes and never contain callback values.
    """
    account = _identifier(account_wxid)
    if not account or account.endswith("@chatroom"):
        return _result("invalid", "invalid_bound_account")
    if not isinstance(first, dict) or not isinstance(second, dict):
        return _result("invalid", "invalid_payload")
    first_type, first_error = _event_type(first)
    second_type, second_error = _event_type(second)
    if first_error or second_error:
        return _result("invalid", first_error or second_error)
    if {first_type, second_type} != {1, 7}:
        return _result("unsupported", "unsupported_event_pair")
    request, response = (first, second) if first_type == 1 else (second, first)
    clients = []
    items = []
    for payload in (request, response):
        account_keys = ("robot_id", "account_wxid", "account_id")
        identities = [payload[key] for key in account_keys if key in payload]
        if not identities or any(_identifier(value) != account for value in identities):
            return _result("invalid", "account_identity_mismatch")
        client = _positive_integer(payload.get("client"))
        if client is None:
            return _result("invalid", "invalid_client")
        if "http_port" in payload and _positive_integer(payload["http_port"]) != client:
            return _result("invalid", "http_port_client_mismatch")
        clients.append(client)
        batch = payload.get("list")
        if not isinstance(batch, list) or not batch:
            return _result("invalid", "invalid_send_batch")
        if len(batch) != 1:
            return _result("unsupported", "unsupported_send_batch")
        if not isinstance(batch[0], dict):
            return _result("invalid", "invalid_send_item")
        if "count" in payload:
            if type(payload["count"]) is not int or payload["count"] != 1:
                return _result("invalid", "invalid_batch_count")
        items.append(batch[0])
    if clients[0] != clients[1]:
        return _result("invalid", "client_mismatch")
    request_item, response_item = items
    for item in items:
        message_type = _strict_positive_integer(item.get("type"))
        if message_type is None:
            return _result("invalid", "invalid_message_type")
        if message_type != 1:
            return _result("unsupported", "unsupported_message_type")
    request_id = _strict_positive_integer(request_item.get("clientMsgId"))
    response_id = _strict_positive_integer(response_item.get("clientMsgId"))
    if request_id is None or response_id is None:
        return _result("invalid", "invalid_client_message_id")
    if request_id != response_id:
        return _result("invalid", "client_message_id_mismatch")
    request_time = _strict_positive_integer(request_item.get("createTime"))
    response_time = _strict_positive_integer(response_item.get("createTime"))
    if request_time is None or response_time is None:
        return _result("invalid", "invalid_create_time")
    if request_time != response_time:
        return _result("invalid", "create_time_mismatch")
    recipient = _recipient(request_item)
    response_recipient = _recipient(response_item)
    if any(not value or value in {account, "@chatroom"} for value in (recipient, response_recipient)):
        return _result("invalid", "invalid_recipient")
    if recipient != response_recipient:
        return _result("invalid", "recipient_mismatch")
    response_ret = response_item.get("ret")
    if type(response_ret) is not int or response_ret != 0:
        return _result("invalid", "invalid_response_ret")
    message_id = _positive_integer(response_item.get("newMsgId"))
    if message_id is None:
        return _result("invalid", "invalid_server_message_id")
    content = request_item.get("content")
    if not isinstance(content, str):
        return _result("invalid", "invalid_content")
    try:
        content.encode("utf-8")
    except UnicodeError:
        return _result("invalid", "invalid_content")
    if not content.strip() or len(content) > 65536:
        return _result("invalid", "empty_or_oversized_content")
    is_group = recipient.endswith("@chatroom")
    conversation_id = (
        f"{'PR' if is_group else 'PS'}:{quote(account, safe='')}:{quote(recipient, safe='')}"
    )
    event = {
        "type": 11041,
        "channel": "personal",
        "robot_id": account,
        "data": {
            "conversation_id": conversation_id,
            "sender": account,
            "receiver": recipient,
            "account_id": account,
            "direction": "out",
            "content": content,
            "content_type": 2,
            "server_id": f"personal:{quote(account, safe='')}:{message_id}",
            "send_time": request_time,
        },
    }
    return _result("normalized", "paired_text_send", event)
