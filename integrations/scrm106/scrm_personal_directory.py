"""Parse verified personal directories and cache names without network access."""
from __future__ import annotations

import sqlite3
import unicodedata
from typing import Literal


class PersonalDirectoryError(ValueError):
    """Reject an untrusted directory or cache with a fixed, redacted reason."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__("个人微信目录数据无效：" + reason)


def _identifier(value: object, reason: str) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 256:
        raise PersonalDirectoryError(reason)
    if any(character.isspace() or unicodedata.category(character) == "Cc" for character in value):
        raise PersonalDirectoryError(reason)
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise PersonalDirectoryError(reason) from None
    return value


def _account(value: object) -> str:
    account = _identifier(value, "invalid_bound_account")
    if account.endswith("@chatroom"):
        raise PersonalDirectoryError("invalid_bound_account")
    return account


def _check_account_claims(value: object, account: str) -> None:
    pending = [value]
    visited = set()
    while pending:
        container = pending.pop()
        if not isinstance(container, (dict, list)) or id(container) in visited:
            continue
        visited.add(id(container))
        if isinstance(container, dict):
            for key in ("robot_id", "account_wxid", "account_id"):
                if key in container and container[key] != account:
                    raise PersonalDirectoryError("account_identity_mismatch")
            pending.extend(container.values())
        else:
            pending.extend(container)


def _name(value: object) -> str:
    if not isinstance(value, str) or len(value) > 256:
        raise PersonalDirectoryError("invalid_directory_name")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise PersonalDirectoryError("invalid_directory_name") from None
    return value


def _protobuf_string(container: dict, key: str, reason: str) -> str:
    nested = container.get(key)
    if not isinstance(nested, dict) or not isinstance(nested.get("String"), str):
        raise PersonalDirectoryError(reason)
    return nested["String"]


def _validate_remote_id(value: object, kind: str) -> str:
    remote_id = _identifier(value, "invalid_remote_id")
    if (remote_id.endswith("@chatroom") != (kind == "group")
            or remote_id == "@chatroom"):
        raise PersonalDirectoryError("invalid_remote_kind")
    return remote_id


def _validate_count(value: object, length: int) -> None:
    if type(value) is not int or value < 0 or value != length:
        raise PersonalDirectoryError("invalid_directory_count")


def _deduplicate(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    unique = {}
    for row in rows:
        key = (row["kind"], row["remote_id"])
        if key in unique and unique[key] != row:
            raise PersonalDirectoryError("conflicting_directory_entry")
        unique[key] = row
    return list(unique.values())


def parse_personal_directory(
    result: object, kind: Literal["friends", "groups"], *, account_wxid: str,
) -> list[dict[str, str]]:
    """Parse only the verified friend/group replies, preserving names as text."""
    account = _account(account_wxid)
    if kind not in ("friends", "groups"):
        raise PersonalDirectoryError("unsupported_directory_kind")
    if not isinstance(result, dict) or type(result.get("code")) is not int or result["code"] != 200:
        raise PersonalDirectoryError("invalid_gateway_status")
    if "errCode" in result and (type(result["errCode"]) is not int or result["errCode"] != 1):
        raise PersonalDirectoryError("invalid_gateway_status")
    _check_account_claims(result, account)
    data = result.get("data")
    if not isinstance(data, dict):
        raise PersonalDirectoryError("invalid_directory_data")
    status_reason = "invalid_group_status" if kind == "groups" else "invalid_friend_status"
    if "errCode" in data and (type(data["errCode"]) is not int or data["errCode"] != 1):
        raise PersonalDirectoryError(status_reason)
    if kind == "groups":
        if type(data.get("code")) is not int or data["code"] != 1:
            raise PersonalDirectoryError("invalid_group_status")
        batch = data.get("data")
        count = data.get("total")
    else:
        if "code" in data and (type(data["code"]) is not int or data["code"] not in (0, 1, 200)):
            raise PersonalDirectoryError("invalid_friend_status")
        batch = data.get("contact_list")
        count = data.get("friend_count")
    if not isinstance(batch, list):
        raise PersonalDirectoryError("invalid_directory_list")
    _validate_count(count, len(batch))
    rows = []
    for item in batch:
        if not isinstance(item, dict):
            raise PersonalDirectoryError("invalid_directory_entry")
        row_kind = "friend" if kind == "friends" else "group"
        remote_id = _validate_remote_id(item.get("username"), row_kind)
        if kind == "friends":
            if type(item.get("ret")) is not int or item["ret"] != 0:
                raise PersonalDirectoryError("invalid_friend_status")
            contact = item.get("contact")
            if not isinstance(contact, dict):
                raise PersonalDirectoryError("invalid_friend_contact")
            nested_id = _protobuf_string(contact, "userName", "invalid_nested_remote_id")
            if _validate_remote_id(nested_id, row_kind) != remote_id:
                raise PersonalDirectoryError("conflicting_remote_id")
            nickname = _name(_protobuf_string(contact, "nickName", "invalid_directory_name"))
            remark = _name(_protobuf_string(contact, "remark", "invalid_directory_name"))
        else:
            nickname = _name(item.get("nick_name"))
            remark = _name(item.get("remark"))
        rows.append({"remote_id": remote_id, "nickname": nickname, "remark": remark, "kind": row_kind})
    return _deduplicate(rows)


def _check_cache_schema(conn: sqlite3.Connection) -> None:
    expected = [
        ("binding_id", "TEXT", 1, 1),
        ("account_wxid", "TEXT", 1, 2),
        ("kind", "TEXT", 1, 3),
        ("remote_id", "TEXT", 1, 4),
        ("nickname", "TEXT", 1, 0),
        ("remark", "TEXT", 1, 0),
        ("updated_at", "INTEGER", 1, 0),
    ]
    columns = conn.execute("PRAGMA table_info(personal_directory_cache)").fetchall()
    actual = [(row[1], str(row[2]).upper(), row[3], row[5]) for row in columns]
    if actual != expected:
        raise PersonalDirectoryError("invalid_cache_schema")


def ensure_personal_directory_schema(conn: sqlite3.Connection) -> None:
    """Create or validate the additive names-only cache without committing."""
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS personal_directory_cache ("
            "binding_id TEXT NOT NULL,account_wxid TEXT NOT NULL,kind TEXT NOT NULL,"
            "remote_id TEXT NOT NULL,nickname TEXT NOT NULL,remark TEXT NOT NULL,"
            "updated_at INTEGER NOT NULL,PRIMARY KEY(binding_id,account_wxid,kind,remote_id))"
        )
        _check_cache_schema(conn)
    except sqlite3.Error:
        raise PersonalDirectoryError("invalid_cache_schema") from None


def _scope(binding_id: object, account_wxid: object) -> tuple[str, str]:
    return _identifier(binding_id, "invalid_binding_id"), _account(account_wxid)


def _cache_rows(rows: object, account: str) -> list[dict[str, str]]:
    if not isinstance(rows, list):
        raise PersonalDirectoryError("invalid_directory_rows")
    _check_account_claims(rows, account)
    validated = []
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") not in ("friend", "group"):
            raise PersonalDirectoryError("invalid_directory_entry")
        validated.append({
            "remote_id": _validate_remote_id(row.get("remote_id"), row["kind"]),
            "nickname": _name(row.get("nickname")),
            "remark": _name(row.get("remark")),
            "kind": row["kind"],
        })
    return _deduplicate(validated)


def store_personal_directory(
    conn: sqlite3.Connection, rows: list[dict[str, str]], *, binding_id: str,
    account_wxid: str, updated_at: int,
) -> int:
    """Upsert validated names in the caller's transaction, retaining older IDs."""
    binding, account = _scope(binding_id, account_wxid)
    if type(updated_at) is not int or not 0 <= updated_at <= 2**63 - 1:
        raise PersonalDirectoryError("invalid_cache_timestamp")
    validated = _cache_rows(rows, account)
    try:
        _check_cache_schema(conn)
        conn.executemany(
            "INSERT INTO personal_directory_cache "
            "(binding_id,account_wxid,kind,remote_id,nickname,remark,updated_at) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(binding_id,account_wxid,kind,remote_id) DO UPDATE SET "
            "nickname=excluded.nickname,remark=excluded.remark,updated_at=excluded.updated_at",
            [(binding, account, row["kind"], row["remote_id"], row["nickname"], row["remark"], updated_at)
             for row in validated],
        )
    except sqlite3.Error:
        raise PersonalDirectoryError("invalid_cache_storage") from None
    return len(validated)


def load_personal_directory(
    conn: sqlite3.Connection, *, binding_id: str, account_wxid: str,
) -> dict[tuple[str, str], dict[str, str | int]]:
    """Return names belonging only to the requested binding and account."""
    binding, account = _scope(binding_id, account_wxid)
    try:
        _check_cache_schema(conn)
        records = conn.execute(
            "SELECT binding_id,account_wxid,kind,remote_id,nickname,remark,updated_at "
            "FROM personal_directory_cache WHERE binding_id=? AND account_wxid=? ORDER BY kind,remote_id",
            (binding, account),
        ).fetchall()
    except sqlite3.Error:
        raise PersonalDirectoryError("invalid_cache_storage") from None
    result = {}
    columns = ("binding_id", "account_wxid", "kind", "remote_id", "nickname", "remark", "updated_at")
    for record in records:
        row = dict(zip(columns, record))
        if type(row["updated_at"]) is not int or not 0 <= row["updated_at"] <= 2**63 - 1:
            raise PersonalDirectoryError("invalid_cache_timestamp")
        validated = _cache_rows([row], account)[0]
        result[(validated["kind"], validated["remote_id"])] = row
    return result
