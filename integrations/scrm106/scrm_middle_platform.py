"""Durable SCRM source handoff to the merchant operations workbench."""
from __future__ import annotations

import hashlib
import hmac
import html
import http.client
import json
import math
import os
import re
import sqlite3
import stat
import time
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping
from urllib.parse import urlsplit

from scrm_personal_events import personal_conversation_parts
from scrm_personal_wechat import classify_personal_send_result


USER_CONFIG = {
    "MIDDLE_PLATFORM_ENABLED": False,
    "MIDDLE_PLATFORM_URL": "",
    "MIDDLE_PLATFORM_WORKBENCH_URL": "",
    "MIDDLE_PLATFORM_SCOPE": "",
    "MIDDLE_PLATFORM_GROUPS": [],
    "MIDDLE_PLATFORM_PRIVATE_ENABLED": False,
    "MIDDLE_PLATFORM_EXECUTOR_ENABLED": False,
    "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED": False,
    "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "single_sample",
    "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED": False,
    "MIDDLE_PLATFORM_WECOM_POSTING_REMINDERS_ENABLED": False,
    "MIDDLE_PLATFORM_WECOM_GROUP": "",
    "MIDDLE_PLATFORM_WECOM_START_AT": 0,
    "MIDDLE_PLATFORM_WECOM_SENDER": "",
    "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "",
    "MIDDLE_PLATFORM_WECOM_MEDIA_DIR": "",
    "timeout_seconds": 5.0,
    "max_attempts": 5,
    "retry_base_seconds": 2.0,
    "retry_max_seconds": 300.0,
    "lease_seconds": 30.0,
    "poll_seconds": 1.0,
    "max_response_bytes": 65536,
    "trade_probe_seconds": 10.0,
    "trade_observation_max_age_seconds": 30.0,
}

MIDDLE_PLATFORM_DEFAULTS = {key: deepcopy(value) for key, value in USER_CONFIG.items()
                            if key.startswith("MIDDLE_PLATFORM_")}
WECOM_INGRESS_FLAG = "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED"
WECOM_INGRESS_MODE = "MIDDLE_PLATFORM_WECOM_INGRESS_MODE"
WECOM_SINGLE_SAMPLE = "single_sample"
WECOM_CONTINUOUS = "continuous"
WECOM_POSTING_EVIDENCE = "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED"
WECOM_POSTING_REMINDERS = "MIDDLE_PLATFORM_WECOM_POSTING_REMINDERS_ENABLED"
WECOM_POSTING_CLASS = "group_posting_reminder"
WECOM_POSTING_TEXT = "【群规提醒】本群仅限发布求购、商品信息，或买家引用本群商品原帖单独回复「1」。请勿发送其他内容。"
WECOM_MAX_TEXT_CHARS = 65536
WECOM_IMAGE_CONTENT_TYPES = {14, 101}
WECOM_MAX_IMAGES = 4
WECOM_MAX_POSTING_REPLY_CHARS = 4096
WECOM_EVENT_PREFIX = "scrm:wecom:"
WECOM_EVENT_ID = re.compile(r"scrm:wecom:[0-9a-f]{64}")
WECOM_SOURCE_ROW = f"event_id GLOB '{WECOM_EVENT_PREFIX}*'"
TRADE_HANDOFF_PROBE = "scrm.handoff.probe"
TRADE_RECOVERY_MODE = "recovery"
TRADE_INBOUND_FILTER = ("AND direction='in' AND json_extract(CASE WHEN json_valid(payload_json) "
                        "THEN payload_json ELSE '{}' END, '$.occurred_at')>? ")
WECOM_UNOWNED_MESSAGE_SQL = f"""NOT EXISTS (
    SELECT 1 FROM middle_platform_source_outbox AS source
    WHERE source.conversation_id=messages.conversation_id AND source.message_id=messages.message_id
    AND source.account_id=messages.account_id AND source.{WECOM_SOURCE_ROW}
)"""


def _identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 512 or any(
        character.isspace() or ord(character) < 32 for character in value
    ):
        raise ValueError(f"invalid_middle_platform_{field}")
    return value


def _flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in {"1", "true", "on", "0", "false", "off"}:
        return value.lower() in {"1", "true", "on"}
    raise ValueError("invalid_middle_platform_flag")


def _wecom_reminders_configured(config: Mapping[str, object]) -> bool:
    return (config.get(WECOM_POSTING_REMINDERS) is True and config.get(WECOM_INGRESS_FLAG) is True
            and config.get(WECOM_INGRESS_MODE) == WECOM_CONTINUOUS and config.get(WECOM_POSTING_EVIDENCE) is True)


def _wecom_positive_int(value: object, field: str) -> int:
    if isinstance(value, str) and len(value) <= 13 and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 < value <= 9999999999999:
        raise ValueError(f"invalid_middle_platform_wecom_{field}")
    return value


def _wecom_id(value: object, field: str) -> str:
    return _identifier(str(value) if type(value) is int and value > 0 else value, field)


def _wecom_source_id(binding: str, account: str, conversation: str, message_id: str) -> str:
    coordinates = json.dumps([binding, account, conversation, message_id], separators=(",", ":"))
    return WECOM_EVENT_PREFIX + hashlib.sha256(coordinates.encode("utf-8")).hexdigest()


def _accepted_wecom_source(connection: sqlite3.Connection, event_id: str, *, scope: str, binding: str,
                           account: str, group: str, start_at: int, allow_recovery: bool = False) -> dict | None:
    row = connection.execute(
        "SELECT message_id,payload_json FROM middle_platform_source_outbox WHERE event_id=? AND scope=? "
        "AND binding_id=? AND account_id=? AND conversation_id=? AND direction='in' AND status='accepted' "
        "AND accepted_at IS NOT NULL AND receipt_status IN ('accepted','duplicate')",
        (event_id, scope, binding, account, group),
    ).fetchone()
    if row is None:
        return None
    try:
        message_id = _identifier(row[0], "message_id")
        payload = json.loads(row[1])
        if (not isinstance(payload, dict) or event_id != _wecom_source_id(binding, account, group, message_id)
                or (not allow_recovery and payload.get("delivery_mode") == TRADE_RECOVERY_MODE)
                or any(payload.get(key) != value for key, value in {
                    "type": "wechat.message", "event_id": event_id, "scope": scope, "binding_id": binding,
                    "account_id": account, "conversation_id": group, "group_id": group,
                    "message_id": message_id, "direction": "in",
                }.items())
                or type(payload.get("occurred_at")) is not int or not start_at < payload["occurred_at"] <= 9999999999
                or _identifier(payload.get("sender_id"), "sender_id") == account):
            return None
    except (ValueError, TypeError, RecursionError):
        return None
    return payload


def _wecom_precise_time(value: object) -> int:
    timestamp = _wecom_positive_int(value, "send_time")
    return timestamp * 1000 if timestamp <= 9999999999 else timestamp


def apply_middle_platform_environment(config: dict, environ: Mapping[str, str] | None = None) -> dict:
    """Apply explicit environment overrides while keeping the API key out of config."""
    environment = os.environ if environ is None else environ
    result = deepcopy(config)
    result.pop("MIDDLE_PLATFORM_API_KEY", None)
    result.pop("MIDDLE_PLATFORM_EXECUTOR_KEY", None)
    for key in MIDDLE_PLATFORM_DEFAULTS:
        value = environment.get(key)
        if value is None:
            continue
        if key in {"MIDDLE_PLATFORM_ENABLED", "MIDDLE_PLATFORM_PRIVATE_ENABLED", "MIDDLE_PLATFORM_EXECUTOR_ENABLED",
                   WECOM_INGRESS_FLAG, WECOM_POSTING_EVIDENCE, WECOM_POSTING_REMINDERS}:
            result[key] = _flag(value)
        elif key == "MIDDLE_PLATFORM_GROUPS":
            result[key] = json.loads(value)
        else:
            result[key] = value
    return result


def middle_platform_url(value: object) -> str:
    """Validate the explicitly configured service origin without accepting credentials."""
    if not isinstance(value, str) or value != value.strip() or any(ord(character) < 33 for character in value):
        raise ValueError("invalid_middle_platform_url")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError("invalid_middle_platform_url") from None
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or parsed.path not in {"", "/"}
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError("invalid_middle_platform_url")
    return value.rstrip("/")


def ensure_middle_platform_schema(connection: sqlite3.Connection) -> None:
    """Add only a source-delivery journal, leaving all business state in the platform."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS middle_platform_source_outbox (
            event_id TEXT PRIMARY KEY, scope TEXT NOT NULL,
            account_id TEXT NOT NULL, binding_id TEXT NOT NULL,
            conversation_id TEXT NOT NULL, message_id TEXT NOT NULL,
            direction TEXT NOT NULL, payload_json TEXT NOT NULL,
            status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            available_at REAL NOT NULL, lease_until REAL, lease_token TEXT,
            last_error TEXT NOT NULL DEFAULT '', receipt_status TEXT,
            created_at REAL NOT NULL, updated_at REAL NOT NULL, accepted_at REAL
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS middle_platform_source_ready
        ON middle_platform_source_outbox(scope, binding_id, account_id, status, available_at)
    """)
    columns = {column[1] for column in connection.execute("PRAGMA table_info(middle_platform_source_outbox)")}
    if "media_json" not in columns:
        connection.execute("ALTER TABLE middle_platform_source_outbox ADD COLUMN media_json TEXT NOT NULL DEFAULT '{}'")
    connection.execute(f"""
        CREATE INDEX IF NOT EXISTS middle_platform_wecom_source_owner
        ON middle_platform_source_outbox(conversation_id, message_id, binding_id, account_id)
        WHERE {WECOM_SOURCE_ROW}
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS middle_platform_outbound (
            scope TEXT NOT NULL, action_key TEXT NOT NULL,
            account_id TEXT NOT NULL, binding_id TEXT NOT NULL,
            conversation_id TEXT NOT NULL, text TEXT NOT NULL, request_hash TEXT NOT NULL,
            state TEXT NOT NULL, attempt_token TEXT NOT NULL,
            outbound_message_id TEXT NOT NULL DEFAULT '', error_code TEXT NOT NULL DEFAULT '',
            proof_level TEXT NOT NULL DEFAULT 'none', evidence_json TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL, updated_at REAL NOT NULL,
            PRIMARY KEY (scope, action_key)
        )
    """)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def _default_transport(request: urllib.request.Request, timeout: float):
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


@dataclass(frozen=True)
class _TradeLinkObservation:
    identity: tuple
    state: str
    checked_at: float
    online_since: float | None


class MiddlePlatformBridge:
    """Own selected messages atomically and retry only their idempotent event handoff."""

    def __init__(self, connect: Callable[[], sqlite3.Connection], config: Callable[[], dict], *,
                 transport: Callable = _default_transport, clock: Callable[[], float] = time.time,
                 environ: Mapping[str, str] | None = None,
                 timeout_seconds: float = USER_CONFIG["timeout_seconds"],
                 max_attempts: int = USER_CONFIG["max_attempts"],
                 retry_base_seconds: float = USER_CONFIG["retry_base_seconds"],
                 lease_seconds: float = USER_CONFIG["lease_seconds"],
                 trade_inbox_active: Callable[[], bool] | None = None):
        if (not 0 < timeout_seconds <= 30 or not 1 <= max_attempts <= 100
                or retry_base_seconds < 0 or lease_seconds <= timeout_seconds):
            raise ValueError("invalid_middle_platform_retry_settings")
        self.connect = connect
        self.config = config
        self.transport = transport
        self.clock = clock
        self.environ = os.environ if environ is None else environ
        self.timeout_seconds = float(timeout_seconds)
        self.max_attempts = int(max_attempts)
        self.retry_base_seconds = float(retry_base_seconds)
        self.lease_seconds = float(lease_seconds)
        self.trade_inbox_active = trade_inbox_active
        self._trade_link: _TradeLinkObservation | None = None

    def settings(self, *, require_url: bool = False) -> dict:
        """Validate routing coordinates; network availability never changes ownership."""
        config = self.config()
        result = {**deepcopy(MIDDLE_PLATFORM_DEFAULTS), **config}
        result.pop("MIDDLE_PLATFORM_API_KEY", None)
        result.pop("MIDDLE_PLATFORM_EXECUTOR_KEY", None)
        if result.get("messaging_channel") == "wecom":
            if any(type(result[flag]) is not bool for flag in (WECOM_INGRESS_FLAG, WECOM_POSTING_EVIDENCE, WECOM_POSTING_REMINDERS)):
                raise ValueError("invalid_middle_platform_flag")
            mode = result[WECOM_INGRESS_MODE]
            if mode not in (WECOM_SINGLE_SAMPLE, WECOM_CONTINUOUS):
                raise ValueError("invalid_middle_platform_wecom_mode")
            if mode == WECOM_CONTINUOUS and (result["MIDDLE_PLATFORM_WECOM_SENDER"] != ""
                                             or result["MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT"] != ""):
                raise ValueError("invalid_middle_platform_wecom_continuous_sample")
            if result[WECOM_INGRESS_FLAG]:
                _identifier(result.get("MIDDLE_PLATFORM_SCOPE"), "scope")
                group = _identifier(result["MIDDLE_PLATFORM_WECOM_GROUP"], "group")
                if not group.startswith("R:") or len(group) <= 2:
                    raise ValueError("invalid_middle_platform_wecom_group")
                start = _wecom_positive_int(result["MIDDLE_PLATFORM_WECOM_START_AT"], "start_at")
                if start > 9999999999:
                    raise ValueError("invalid_middle_platform_wecom_start_at")
                result["MIDDLE_PLATFORM_WECOM_START_AT"] = start
                account = self._wecom_account(result.get("binding_id"))
                if mode == WECOM_SINGLE_SAMPLE:
                    sender = _identifier(result["MIDDLE_PLATFORM_WECOM_SENDER"], "sender")
                    sample = result["MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT"]
                    if (sender == account or not isinstance(sample, str)
                            or not 0 < len(sample) <= WECOM_MAX_TEXT_CHARS or not sample.strip()):
                        raise ValueError("invalid_middle_platform_wecom_sample")
                result["wecom_source_account"] = account
                if require_url:
                    middle_platform_url(result["MIDDLE_PLATFORM_URL"])
            return result
        for key in ("MIDDLE_PLATFORM_ENABLED", "MIDDLE_PLATFORM_PRIVATE_ENABLED"):
            if not isinstance(result[key], bool):
                raise ValueError("invalid_middle_platform_flag")
        if not result["MIDDLE_PLATFORM_ENABLED"]:
            return result
        if result.get("messaging_channel") != "personal":
            raise ValueError("middle_platform_requires_personal_channel")
        _identifier(result.get("MIDDLE_PLATFORM_SCOPE"), "scope")
        _identifier(result.get("binding_id"), "binding")
        account = _identifier(result.get("personal_wechat_account_wxid"), "account")
        groups = result.get("MIDDLE_PLATFORM_GROUPS")
        if not isinstance(groups, list) or any(not isinstance(item, str) for item in groups):
            raise ValueError("invalid_middle_platform_groups")
        for group in groups:
            parts = personal_conversation_parts(group)
            if not parts or parts[0] != account or not parts[2]:
                raise ValueError("invalid_middle_platform_group_scope")
        if require_url:
            middle_platform_url(result["MIDDLE_PLATFORM_URL"])
        return result

    def selected_conversation(self, conversation_id: object) -> bool:
        """Select configured canonical conversations of the currently bound account."""
        settings = self.settings()
        if settings.get("messaging_channel") != "personal" or not settings["MIDDLE_PLATFORM_ENABLED"]:
            return False
        parts = personal_conversation_parts(conversation_id)
        if not parts or parts[0] != settings["personal_wechat_account_wxid"]:
            return False
        return (conversation_id in settings["MIDDLE_PLATFORM_GROUPS"] if parts[2]
                else settings["MIDDLE_PLATFORM_PRIVATE_ENABLED"])

    def _coordinates(self, event: dict) -> tuple[str, str, str, str, str, str]:
        data = event.get("data") if isinstance(event, dict) else None
        if not isinstance(data, dict) or event.get("channel") != "personal" or event.get("type") != 11041:
            raise ValueError("invalid_middle_platform_normalized_event")
        config = self.config()
        account = _identifier(config.get("personal_wechat_account_wxid"), "account")
        binding = _identifier(config.get("binding_id"), "binding")
        conversation = _identifier(data.get("conversation_id"), "conversation")
        parts = personal_conversation_parts(conversation)
        if (not parts or parts[0] != account or event.get("robot_id") != account
                or data.get("account_id") != account):
            raise PermissionError("middle_platform_account_mismatch")
        message_id = _identifier(data.get("server_id") or data.get("local_id"), "message_id")
        direction = data.get("direction")
        sender = _identifier(data.get("sender"), "sender")
        receiver = _identifier(data.get("receiver"), "receiver")
        if (direction not in {"in", "out"} or (direction == "out") != (sender == account)
                or (not parts[2] and (sender if direction == "in" else receiver) != parts[1])
                or (direction == "in" and receiver != account)
                or (parts[2] and direction == "out" and receiver != parts[1])):
            raise PermissionError("middle_platform_direction_mismatch")
        canonical = json.dumps([binding, account, conversation, message_id, direction], separators=(",", ":"))
        event_id = "scrm:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return event_id, binding, account, conversation, message_id, direction

    @staticmethod
    def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
        return connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None

    def _owner(self, connection: sqlite3.Connection, coordinates: tuple) -> str:
        event_id, binding, account, _conversation, message_id, _direction = coordinates
        if self._table_exists(connection, "middle_platform_source_outbox") and connection.execute(
            "SELECT 1 FROM middle_platform_source_outbox WHERE event_id=?", (event_id,)
        ).fetchone():
            return "middle_platform"
        if self._table_exists(connection, "personal_callback_handoffs") and connection.execute(
            "SELECT 1 FROM personal_callback_handoffs WHERE binding_id=? AND account_id=? AND message_id=? "
            "AND status!='pending_schema' AND COALESCE(reason,'')!='middle_platform_owned'",
            (binding, account, message_id),
        ).fetchone():
            return "legacy"
        return ""

    def _wecom_account(self, binding: object) -> str:
        binding = _identifier(binding, "binding")
        account = _identifier(self.environ.get("SCRM_WELING_USER_ID"), "account")
        if self.environ.get("SCRM_BINDING_ID") != binding:
            raise ValueError("invalid_middle_platform_wecom_runtime_binding")
        return account

    def _wecom_client_state(self, binding: str, account: str) -> dict:
        state_path = self.environ.get("SCRM_CLIENT_STATE_FILE")
        if not state_path:
            raise ValueError("invalid_middle_platform_wecom_runtime_binding")
        try:
            state = json.loads(Path(state_path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise ValueError("invalid_middle_platform_wecom_runtime_binding") from None
        if (not isinstance(state, dict) or state.get("binding_id") != binding
                or state.get("weling_user_id") != account or state.get("online") is not True):
            raise ValueError("invalid_middle_platform_wecom_runtime_binding")
        return state

    def _wecom_client(self, binding: str, account: str) -> int:
        return _wecom_positive_int(self._wecom_client_state(binding, account).get("client_id"), "client")

    def wecom_source_event(self, event: dict, *, recordable: bool = True) -> tuple[bool, dict | None]:
        """Decide exclusive ownership before legacy processing; on replay return no new payload."""
        config = self.config()
        if (config.get("messaging_channel") != "wecom" or not isinstance(event, dict)
                or event.get("channel") == "personal" or type(event.get("type")) is not int or event["type"] not in {11041, 11042}):
            return False, None
        data = event.get("data")
        if not isinstance(data, dict):
            return False, None
        conversation = data.get("conversation_id")
        if not isinstance(conversation, str) or not conversation.startswith("R:"):
            return False, None
        binding = self.environ.get("SCRM_BINDING_ID") or config.get("binding_id")
        message_id = ""
        try:
            conversation = _identifier(conversation, "conversation")
            message_id = _wecom_id(data.get("server_id"), "message_id")
        except ValueError:
            pass
        if message_id and self._wecom_task_owned(binding, conversation, [message_id]):
            return True, None
        if (not recordable or not config.get(WECOM_INGRESS_FLAG)
                or conversation != config.get("MIDDLE_PLATFORM_WECOM_GROUP")):
            return False, None
        image = type(data.get("content_type")) is int and data["content_type"] in WECOM_IMAGE_CONTENT_TYPES
        text = data.get("content", "") if image else data.get("content")
        if (type(data.get("content_type")) is not int or not isinstance(text, str)
                or (not image and (event["type"] != 11041 or data["content_type"] not in {0, 2}))):
            return False, None
        mode = config.get(WECOM_INGRESS_MODE, WECOM_SINGLE_SAMPLE)
        if mode == WECOM_SINGLE_SAMPLE:
            if image or text != config.get("MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT"):
                return False, None
        elif mode == WECOM_CONTINUOUS:
            if len(text) > WECOM_MAX_TEXT_CHARS or (not image and not text.strip()):
                return False, None
        else:
            raise ValueError("invalid_middle_platform_wecom_mode")
        sender = _wecom_id(data.get("sender"), "sender")
        if (sender == self.environ.get("SCRM_WELING_USER_ID") or data.get("direction") == "out"
                or (mode == WECOM_SINGLE_SAMPLE and sender != config.get("MIDDLE_PLATFORM_WECOM_SENDER"))):
            return False, None
        timestamp = _wecom_positive_int(data.get("send_time"), "send_time")
        if timestamp > 9999999999:
            timestamp //= 1000
        settings = self.settings()
        if (not settings[WECOM_INGRESS_FLAG] or conversation != settings["MIDDLE_PLATFORM_WECOM_GROUP"]
                or mode != settings[WECOM_INGRESS_MODE]
                or (mode == WECOM_SINGLE_SAMPLE and (sender != settings["MIDDLE_PLATFORM_WECOM_SENDER"]
                                                    or text != settings["MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT"]))):
            raise ValueError("middle_platform_wecom_settings_changed")
        if timestamp <= settings["MIDDLE_PLATFORM_WECOM_START_AT"]:
            return False, None
        if not message_id or binding != settings["binding_id"]:
            raise ValueError("invalid_middle_platform_wecom_message")
        receiver = _wecom_id(data.get("receiver"), "receiver")
        client = self._wecom_client(binding, settings["wecom_source_account"])
        if receiver != settings["wecom_source_account"] or _wecom_positive_int(
                event.get("client"), "client") != client:
            raise PermissionError("middle_platform_wecom_account_mismatch")
        return True, {
            "event_id": _wecom_source_id(binding, receiver, conversation, message_id),
            "scope": settings["MIDDLE_PLATFORM_SCOPE"], "type": "wechat.message",
            "message_id": message_id, "account_id": receiver, "binding_id": binding,
            "conversation_id": conversation, "group_id": conversation, "sender_id": sender,
            "occurred_at": timestamp, "direction": "in", "content": {"text": text, "media": []},
        }

    def persist_wecom_media_payload(self, connection: sqlite3.Connection, event: dict, payload: dict) -> dict:
        """Reserve an image source without making a partial event deliverable."""
        data = event["data"]
        images = data.get("image_list") if "image_list" in data else [data]
        error = ""
        if not isinstance(images, list) or not images:
            images, error = [], "wecom_media_original_missing"
        elif len(images) > WECOM_MAX_IMAGES:
            error = "wecom_media_count_exceeded"
        elif any(not isinstance(image, dict) or not isinstance(image.get("cdn"), dict)
                 or not image["cdn"] for image in images):
            error = "wecom_media_original_missing"
        count = len(images)
        evidence = {"state": "failed" if error else "pending", "count": count,
                    "source_fingerprint": hashlib.sha256(json.dumps(event, ensure_ascii=True, sort_keys=True,
                                                                     separators=(",", ":")).encode()).hexdigest(),
                    "images": [{"index": index, "status": "pending"} for index in range(min(count, WECOM_MAX_IMAGES))]}
        if error:
            evidence["error"] = error
        result = self.persist_source_payload(connection, payload)
        state = "unsupported" if error else "media_pending"
        connection.execute(
            "UPDATE middle_platform_source_outbox SET status=?,last_error=?,media_json=? WHERE event_id=?",
            (state, error, json.dumps(evidence, separators=(",", ":")), payload["event_id"]),
        )
        return {**result, "status": state}

    def wecom_media_source(self, message_id: str) -> dict | None:
        """Read a current reserved image source without scanning historical messages."""
        settings = self.settings()
        if settings.get("messaging_channel") != "wecom" or not settings[WECOM_INGRESS_FLAG]:
            return None
        with closing(self.connect()) as connection:
            if not self._table_exists(connection, "middle_platform_source_outbox"):
                return None
            row = connection.execute(
                "SELECT event_id,payload_json,media_json,status FROM middle_platform_source_outbox "
                "WHERE message_id=? AND scope=? AND binding_id=? AND account_id=? AND conversation_id=? "
                f"AND {WECOM_SOURCE_ROW}",
                (message_id, settings["MIDDLE_PLATFORM_SCOPE"], settings["binding_id"], settings["wecom_source_account"],
                 settings["MIDDLE_PLATFORM_WECOM_GROUP"]),
            ).fetchone()
        if row is None:
            return None
        payload, media = json.loads(row[1]), json.loads(row[2])
        if (not media or type(payload.get("occurred_at")) is not int
                or payload["occurred_at"] <= settings["MIDDLE_PLATFORM_WECOM_START_AT"]):
            return None
        return {"event_id": row[0], "payload": payload, "media": media, "status": row[3]}

    def materialize_wecom_image(self, source: dict, downloaded: dict) -> dict:
        """Place one original in an explicitly authorized scope and revalidate its bytes."""
        configured = self.environ.get("MIDDLE_PLATFORM_WECOM_MEDIA_DIR", self.config().get("MIDDLE_PLATFORM_WECOM_MEDIA_DIR", ""))
        if not isinstance(configured, str) or not configured or not Path(configured).is_absolute():
            raise ValueError("wecom_media_root_missing")
        try:
            from middle_platform.media import ScopedImageResolver
        except ImportError:
            raise ValueError("wecom_media_resolver_unavailable") from None
        root = Path(configured)
        try:
            for component in (*reversed(root.parents), root):
                information = component.lstat()
                if (not stat.S_ISDIR(information.st_mode) or stat.S_ISLNK(information.st_mode)
                        or getattr(information, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
                    raise ValueError("wecom_media_root_unsafe")
        except OSError:
            raise ValueError("wecom_media_root_unavailable") from None
        try:
            resolver = ScopedImageResolver(root, source["payload"]["scope"])
        except ValueError:
            raise ValueError("wecom_media_scope_invalid") from None
        if (not isinstance(downloaded, dict) or downloaded.get("ok") is not True
                or downloaded.get("original_verified") is not True or downloaded.get("source_variant") != "original"):
            raise ValueError("wecom_media_original_unavailable")
        raw = downloaded.get("content")
        mime_type = downloaded.get("content_type")
        if not isinstance(raw, bytes) or not 0 < len(raw) <= resolver.max_bytes:
            raise ValueError("wecom_media_bytes_exceeded")
        if mime_type not in {"image/png", "image/jpeg"}:
            raise ValueError("wecom_media_format_unsupported")
        try:
            resolver._decode(raw, mime_type)
        except Exception:
            raise ValueError("wecom_media_validation_failed") from None
        digest = hashlib.sha256(raw).hexdigest()
        descriptor = {"type": "image", "reference": "sha256:" + digest, "mime_type": mime_type}
        resolver.scope_root.mkdir(exist_ok=True)
        scope_stat = resolver.scope_root.lstat()
        if (not stat.S_ISDIR(scope_stat.st_mode) or stat.S_ISLNK(scope_stat.st_mode)
                or getattr(scope_stat, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            raise ValueError("wecom_media_root_unsafe")
        destination = resolver.scope_root / (digest + (".png" if mime_type == "image/png" else ".jpg"))
        try:
            descriptor_number = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
                                        | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(descriptor_number, "wb") as stream:
                stream.write(raw)
        try:
            resolver.resolve([{"message_id": source["payload"]["message_id"], "media": [descriptor]}])
        except Exception:
            raise ValueError("wecom_media_validation_failed") from None
        return descriptor

    def complete_wecom_media(self, source: dict, descriptors: list[dict], *, error: str = "", failed_index: int | None = None) -> dict:
        """Finalize only the original reserved event; failures never become text-only events."""
        media = deepcopy(source["media"])
        if not error and len(descriptors) != media.get("count"):
            error = "wecom_media_incomplete"
        for index, descriptor in enumerate(descriptors):
            media["images"][index] = {"index": index, "status": "verified", **descriptor}
        media["state"] = "failed" if error else "ready"
        if error:
            media["error"] = error
            failure = len(descriptors) if failed_index is None else failed_index
            if 0 <= failure < len(media.get("images", [])):
                media["images"][failure].update(status="failed", error=error)
        payload = deepcopy(source["payload"])
        if not error:
            payload["content"]["media"] = descriptors
        state = "unsupported" if error else "pending"
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE middle_platform_source_outbox SET payload_json=?,status=?,media_json=?,last_error=?,updated_at=? "
                "WHERE event_id=? AND status='media_pending' AND payload_json=?",
                (json.dumps(payload, ensure_ascii=True, separators=(",", ":")), state,
                 json.dumps(media, separators=(",", ":")), error, self.clock(), source["event_id"],
                 json.dumps(source["payload"], ensure_ascii=True, separators=(",", ":"))),
            )
        return {"ok": not error, "status": state, "error": error}

    def with_wecom_posting_evidence(self, connection: sqlite3.Connection, event: dict, payload: dict) -> dict:
        """Attach only evidence from a known quote format and an accepted same-scope original."""
        settings = self.config()
        if settings.get(WECOM_INGRESS_MODE) != WECOM_CONTINUOUS or settings.get(WECOM_POSTING_EVIDENCE) is not True:
            return payload
        data = event["data"]
        quote = data.get("quote")
        has_quote_indicator = ("quote" in data or ("reply_conversation_id" in data
                                                   and data["reply_conversation_id"] != payload["group_id"]))
        evidence = {"quote_status": "unavailable" if has_quote_indicator or data.get("content", "").strip() in {"1", "１", "一"} else "none"}
        if isinstance(quote, dict):
            reply_text = quote.get("display_text")
            if isinstance(reply_text, str) and 0 < len(reply_text) <= WECOM_MAX_POSTING_REPLY_CHARS and reply_text.strip():
                try:
                    reply_text.encode("utf-8")
                except UnicodeError:
                    pass
                else:
                    evidence["reply_text"] = reply_text
            target = self._wecom_quoted_message(connection, event, quote, payload)
            if target is not None:
                evidence.update(quote_status="linked", quoted_message_id=target)
        return {**payload, "content": {**payload["content"], "wecom_posting": evidence}}

    def _wecom_quoted_message(self, connection: sqlite3.Connection, event: dict, quote: dict, payload: dict) -> str | None:
        fields = quote.get("fields")
        if not isinstance(fields, list) or not 0 < len(fields) <= 64:
            return None
        identifiers = [field.get("utf8") for field in fields if isinstance(field, dict)
                       and type(field.get("number")) is int and field["number"] == 2]
        if (len(identifiers) != 1 or not isinstance(identifiers[0], str)
                or not re.fullmatch(r"[1-9][0-9]{0,19}", identifiers[0]) or int(identifiers[0]) > 2**64 - 1):
            return None
        reference = identifiers[0]
        group, account = payload["group_id"], payload["account_id"]
        if any(container.get("reply_conversation_id") not in (None, "", group) for container in (event["data"], quote)):
            return None
        client = _wecom_positive_int(event["client"], "client")
        candidates = connection.execute(
            "SELECT message_id,server_id,sender_id,send_time,raw_json FROM messages WHERE conversation_id=? "
            "AND account_id=? AND receiver_id=? AND client_id=? AND event_type=11041 AND direction='in' "
            "AND conversation_type='group' AND id<(SELECT id FROM messages WHERE message_id=?) AND send_time<=? "
            "AND ((CASE WHEN json_valid(raw_json) THEN raw_json ELSE '{}' END) -> '$.data.clientMsgId') IN (?,?) LIMIT 2",
            (group, account, account, client, payload["message_id"], payload["occurred_at"], reference, json.dumps(reference)),
        ).fetchall()
        if len(candidates) != 1:
            return None
        message_id, server_id, sender_id, sent_at, raw_json = candidates[0]
        try:
            original = json.loads(raw_json)
            original_data = original["data"]
            precise_time = _wecom_precise_time(original_data.get("send_time"))
            if (type(original.get("type")) is not int or original["type"] != 11041
                    or _wecom_positive_int(original.get("client"), "client") != client
                    or original_data.get("conversation_id") != group or original_data.get("direction") == "out"
                    or _wecom_id(original_data.get("receiver"), "account") != account
                    or _wecom_id(original_data.get("sender"), "sender") != sender_id
                    or _wecom_id(original_data.get("server_id"), "message_id") != message_id or server_id != message_id
                    or sent_at != precise_time // 1000 or precise_time >= _wecom_precise_time(event["data"].get("send_time"))):
                return None
            binding = payload["binding_id"]
            accepted = _accepted_wecom_source(
                connection, _wecom_source_id(binding, account, group, message_id), scope=payload["scope"],
                binding=binding, account=account, group=group,
                start_at=_wecom_positive_int(self.config().get("MIDDLE_PLATFORM_WECOM_START_AT"), "start_at"),
                allow_recovery=True,
            )
            if accepted and accepted["sender_id"] == sender_id and accepted["occurred_at"] == sent_at:
                return message_id
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return None
        return None

    def wecom_slot_used(self, connection: sqlite3.Connection, payload: dict) -> bool:
        """Check the single-sample quota under the write lock; continuous ingress has no quota."""
        if self.config().get(WECOM_INGRESS_MODE) == WECOM_CONTINUOUS:
            return False
        return connection.execute(
            "SELECT 1 FROM middle_platform_source_outbox WHERE binding_id=? AND account_id=? AND conversation_id=? "
            f"AND {WECOM_SOURCE_ROW} LIMIT 1",
            (payload["binding_id"], payload["account_id"], payload["conversation_id"]),
        ).fetchone() is not None

    def _wecom_task_owned(self, binding: object, conversation: str, message_ids: list[str]) -> bool:
        if not binding or not message_ids:
            return False
        with closing(self.connect()) as connection:
            return self._table_exists(connection, "middle_platform_source_outbox") and connection.execute(
                "SELECT 1 FROM middle_platform_source_outbox WHERE binding_id=? AND conversation_id=? "
                f"AND {WECOM_SOURCE_ROW} AND message_id IN (SELECT value FROM json_each(?)) LIMIT 1",
                (binding, conversation, json.dumps(message_ids)),
            ).fetchone() is not None

    def routes_event(self, event: dict, *, connection: sqlite3.Connection | None = None) -> bool:
        """Honor committed ownership even after a switch, scope change, or replay."""
        config = self.config()
        if not isinstance(event, dict) or event.get("channel") != "personal":
            return False
        if not config.get("binding_id"):
            if config.get("MIDDLE_PLATFORM_ENABLED") is True:
                raise ValueError("invalid_middle_platform_binding")
            return False
        coordinates = self._coordinates(event)
        if connection is None:
            with closing(self.connect()) as opened:
                owner = self._owner(opened, coordinates)
        else:
            owner = self._owner(connection, coordinates)
        return owner == "middle_platform" or (owner != "legacy" and self.selected_conversation(coordinates[3]))

    def persist(self, connection: sqlite3.Connection, event: dict) -> dict:
        """Write a selected normalized message inside the caller's raw-message transaction."""
        coordinates = self._coordinates(event)
        event_id, binding, account, conversation, message_id, direction = coordinates
        if not self.routes_event(event, connection=connection):
            raise ValueError("middle_platform_message_not_selected")
        existing = connection.execute(
            "SELECT event_id,scope,status FROM middle_platform_source_outbox WHERE event_id=?", (event_id,)
        ).fetchone()
        if existing is not None:
            return {"event_id": existing[0], "scope": existing[1], "status": existing[2], "duplicate": True}
        settings = self.settings()
        data = event["data"]
        timestamp = data.get("send_time")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp) or timestamp <= 0:
            raise ValueError("invalid_middle_platform_occurred_at")
        text = data.get("content")
        supported = data.get("content_type") == 2 and isinstance(text, str) and 0 < len(text) <= 65536
        parts = personal_conversation_parts(conversation)
        payload = {
            "event_id": event_id, "scope": settings["MIDDLE_PLATFORM_SCOPE"], "type": "wechat.message",
            "message_id": message_id, "account_id": account, "binding_id": binding,
            "conversation_id": conversation, "group_id": parts[1] if parts[2] else "",
            "sender_id": data["sender"], "occurred_at": timestamp, "direction": direction,
            "content": {"text": text if supported else "", "media": []},
        }
        return self.persist_source_payload(connection, payload, supported=supported)

    def persist_source_payload(self, connection: sqlite3.Connection, payload: dict, *, supported: bool = True) -> dict:
        """Insert a validated source payload inside its original-message transaction."""
        current = self.clock()
        connection.execute(
            "INSERT INTO middle_platform_source_outbox "
            "(event_id,scope,account_id,binding_id,conversation_id,message_id,direction,payload_json,status,"
            "available_at,last_error,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (payload["event_id"], payload["scope"], payload["account_id"], payload["binding_id"],
             payload["conversation_id"], payload["message_id"], payload["direction"],
             json.dumps(payload, ensure_ascii=True, separators=(",", ":")), "pending" if supported else "unsupported",
             current, "" if supported else "unconfirmed_normalized_media_contract", current, current),
        )
        return {"event_id": payload["event_id"], "scope": payload["scope"], "status": "pending" if supported else "unsupported",
                "duplicate": False}

    def blocks_legacy_task(self, task: dict) -> bool:
        """Keep replayed or direct task entry points from answering platform-owned messages."""
        config = self.config()
        if config.get("messaging_channel") == "wecom":
            conversation = task.get("conversation_id")
            message_ids = [str(value) for value in task.get("message_ids") or []]
            binding = self.environ.get("SCRM_BINDING_ID") or config.get("binding_id")
            return (isinstance(conversation, str) and conversation.startswith("R:")
                    and self._wecom_task_owned(binding, conversation, message_ids))
        if config.get("messaging_channel") != "personal" or not config.get("binding_id"):
            return False
        conversation = task.get("conversation_id")
        parts = personal_conversation_parts(conversation)
        if not parts or parts[0] != config.get("personal_wechat_account_wxid"):
            return False
        message_ids = [str(value) for value in task.get("message_ids") or []]
        with closing(self.connect()) as connection:
            if self._table_exists(connection, "middle_platform_source_outbox"):
                rows = connection.execute(
                    "SELECT message_id FROM middle_platform_source_outbox WHERE binding_id=? AND account_id=? "
                    "AND conversation_id=?", (config["binding_id"], parts[0], conversation),
                ).fetchall()
                if set(message_ids).intersection(row[0] for row in rows):
                    return True
            if not self.selected_conversation(conversation):
                return False
            if message_ids and self._table_exists(connection, "personal_callback_handoffs"):
                rows = connection.execute(
                    "SELECT message_id FROM personal_callback_handoffs WHERE binding_id=? AND account_id=? "
                    "AND status!='pending_schema' AND COALESCE(reason,'')!='middle_platform_owned'",
                    (config["binding_id"], parts[0]),
                ).fetchall()
                if set(message_ids).issubset(row[0] for row in rows):
                    return False
        return True

    def _claim(self, settings: dict, *, trade_online_since: float | None = None) -> dict | None:
        current = self.clock()
        wecom = settings.get("messaging_channel") == "wecom"
        account = settings["wecom_source_account"] if wecom else settings["personal_wechat_account_wxid"]
        group = settings["MIDDLE_PLATFORM_WECOM_GROUP"] if wecom else None
        coordinates = (settings["MIDDLE_PLATFORM_SCOPE"], settings["binding_id"], account, int(wecom), group, group)
        source = (f"scope=? AND binding_id=? AND account_id=? AND ({WECOM_SOURCE_ROW})=? "
                  "AND (? IS NULL OR conversation_id=?) ")
        if trade_online_since is not None:
            source += TRADE_INBOUND_FILTER
            coordinates += (settings["MIDDLE_PLATFORM_WECOM_START_AT"],)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE middle_platform_source_outbox SET status='manual_required',lease_token=NULL,lease_until=NULL,"
                "last_error='handoff_attempts_exhausted',updated_at=? WHERE " + source
                + "AND attempts>=? AND (status='pending' OR (status='sending' AND lease_until<=?))",
                (current, *coordinates, self.max_attempts, current),
            )
            row = connection.execute(
                "SELECT * FROM middle_platform_source_outbox WHERE " + source
                + "AND attempts<? AND ((status='pending' AND available_at<=?) OR (status='sending' AND lease_until<=?)) "
                "ORDER BY created_at,event_id LIMIT 1", (*coordinates, self.max_attempts, current, current),
            ).fetchone()
            if row is None:
                return None
            record = dict(zip((column[1] for column in connection.execute("PRAGMA table_info(middle_platform_source_outbox)")), row))
            if trade_online_since is not None:
                payload = json.loads(record["payload_json"])
                recovery = (record["created_at"] <= trade_online_since or record["attempts"]
                            or payload["occurred_at"] <= trade_online_since)
                if recovery and payload.get("delivery_mode") != TRADE_RECOVERY_MODE:
                    payload["delivery_mode"] = TRADE_RECOVERY_MODE
                    record["payload_json"] = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
                    connection.execute("UPDATE middle_platform_source_outbox SET payload_json=? WHERE event_id=?",
                                       (record["payload_json"], record["event_id"]))
            token = uuid.uuid4().hex
            connection.execute(
                "UPDATE middle_platform_source_outbox SET status='sending',attempts=attempts+1,lease_token=?,lease_until=?,"
                "updated_at=? WHERE event_id=?", (token, current + self.lease_seconds, current, record["event_id"]),
            )
            record.update(lease_token=token, attempts=record["attempts"] + 1)
            return record

    def _source_access(self, settings: dict) -> tuple[str, str]:
        key = self.environ.get("MIDDLE_PLATFORM_API_KEY", "")
        if not key or key != key.strip() or any(ord(character) < 33 for character in key):
            raise ValueError("middle_platform_api_key_missing")
        return middle_platform_url(settings["MIDDLE_PLATFORM_URL"]), key

    def _post(self, payload: bytes, settings: dict) -> dict:
        origin, key = self._source_access(settings)
        request = urllib.request.Request(
            origin + "/api/events", data=payload, method="POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + key,
                     "Accept": "application/json"},
        )
        with self.transport(request, timeout=self.timeout_seconds) as response:
            status = getattr(response, "status", 200)
            raw = response.read(int(USER_CONFIG["max_response_bytes"]) + 1)
            if not 200 <= status < 300 or len(raw) > USER_CONFIG["max_response_bytes"]:
                raise ValueError("middle_platform_invalid_receipt")
        receipt = json.loads(raw.decode("utf-8"))
        if not isinstance(receipt, dict) or receipt.get("scope") != settings["MIDDLE_PLATFORM_SCOPE"]:
            raise ValueError("middle_platform_invalid_receipt")
        return receipt

    def _send(self, record: dict, settings: dict) -> str:
        receipt = self._post(record["payload_json"].encode("utf-8"), settings)
        if (receipt.get("scope") != record["scope"]
                or receipt.get("event_id") != record["event_id"] or receipt.get("status") not in {"accepted", "duplicate"}):
            raise ValueError("middle_platform_invalid_receipt")
        return receipt["status"]

    def _trade_identity(self, settings: dict) -> tuple | None:
        if settings[WECOM_INGRESS_MODE] != WECOM_CONTINUOUS:
            return None
        try:
            origin, key = self._source_access(settings)
        except ValueError:
            return None
        return (origin, hashlib.sha256(key.encode("utf-8")).digest(), settings["MIDDLE_PLATFORM_SCOPE"],
                settings["binding_id"], settings["wecom_source_account"], settings["MIDDLE_PLATFORM_WECOM_GROUP"],
                settings["MIDDLE_PLATFORM_WECOM_START_AT"])

    def _trade_observation(self, identity: tuple) -> _TradeLinkObservation | None:
        observation = self._trade_link
        if (observation is not None and observation.identity == identity
                and 0 <= self.clock() - observation.checked_at <= USER_CONFIG["trade_observation_max_age_seconds"]):
            return observation
        return None

    def _observe_trade_link(self, identity: tuple, state: str) -> _TradeLinkObservation:
        prior, current = self._trade_observation(identity), self.clock()
        online_since = None
        if state == "online":
            online_since = prior.online_since if prior and prior.state == "online" else current
        self._trade_link = _TradeLinkObservation(identity, state, current, online_since)
        return self._trade_link

    def _probe_trade_link(self, settings: dict, identity: tuple) -> _TradeLinkObservation:
        prior = self._trade_observation(identity)
        if prior and self.clock() - prior.checked_at < USER_CONFIG["trade_probe_seconds"]:
            return prior
        probe = {"type": TRADE_HANDOFF_PROBE, "scope": settings["MIDDLE_PLATFORM_SCOPE"]}
        try:
            receipt = self._post(json.dumps(probe).encode("utf-8"), settings)
            if receipt != {**probe, "status": "ready"}:
                raise ValueError("middle_platform_invalid_probe")
        except (OSError, ValueError, TypeError, http.client.HTTPException):
            return self._observe_trade_link(identity, "offline")
        return self._observe_trade_link(identity, "online")

    def deliver_once(self) -> bool:
        """Deliver one leased source event, retaining unknown or failed handoffs for review."""
        settings = self.settings()
        enabled_flag = WECOM_INGRESS_FLAG if settings.get("messaging_channel") == "wecom" else "MIDDLE_PLATFORM_ENABLED"
        if not settings[enabled_flag]:
            return False
        identity, online_since = None, None
        if enabled_flag == WECOM_INGRESS_FLAG and self.trade_inbox_active and self.trade_inbox_active():
            identity = self._trade_identity(settings)
            if identity is None:
                return False
            online_since = self._probe_trade_link(settings, identity).online_since
            if online_since is None:
                return False
        record = self._claim(settings, trade_online_since=online_since)
        if record is None:
            return False
        accepted, receipt_status, error = False, None, ""
        try:
            receipt_status = self._send(record, settings)
            accepted = True
        except (OSError, ValueError, TypeError, urllib.error.URLError, http.client.HTTPException) as exception:
            error = "handoff_" + type(exception).__name__
        if identity is not None:
            self._observe_trade_link(identity, "online" if accepted else "offline")
        state = "accepted" if accepted else ("manual_required" if record["attempts"] >= self.max_attempts else "pending")
        current = self.clock()
        delay = min(float(USER_CONFIG["retry_max_seconds"]), self.retry_base_seconds * 2 ** (record["attempts"] - 1))
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE middle_platform_source_outbox SET status=?,available_at=?,lease_until=NULL,lease_token=NULL,"
                "last_error=?,receipt_status=?,updated_at=?,accepted_at=? WHERE event_id=? AND lease_token=?",
                (state, current + delay, error, receipt_status, current, current if accepted else None,
                 record["event_id"], record["lease_token"]),
            )
        return True

    def run(self, stop_event, on_error: Callable[[str], None] | None = None) -> None:
        """Consume bounded handoff attempts until the existing SCRM stop event is set."""
        while not stop_event.is_set():
            try:
                progressed = self.deliver_once()
            except (OSError, ValueError, sqlite3.Error) as exception:
                if on_error is not None:
                    on_error(type(exception).__name__)
                progressed = False
            if stop_event.wait(0.01 if progressed else float(USER_CONFIG["poll_seconds"])):
                return

    def status(self) -> dict:
        """Expose technical backlog counts without messages or service credentials."""
        config = self.config()
        wecom = config.get("messaging_channel") == "wecom"
        account = self.environ.get("SCRM_WELING_USER_ID") if wecom else config.get("personal_wechat_account_wxid")
        enabled_flag = WECOM_INGRESS_FLAG if wecom else "MIDDLE_PLATFORM_ENABLED"
        executor_enabled = config.get("MIDDLE_PLATFORM_EXECUTOR_ENABLED") is True
        if wecom:
            executor_enabled = executor_enabled and _wecom_reminders_configured(config)
        counts = {}
        media_handoff = {"configured": bool(self.environ.get("MIDDLE_PLATFORM_WECOM_MEDIA_DIR",
                                                           config.get("MIDDLE_PLATFORM_WECOM_MEDIA_DIR"))),
                         "latest": None}
        with closing(self.connect()) as connection:
            if self._table_exists(connection, "middle_platform_source_outbox"):
                counts = dict(connection.execute(
                    "SELECT status,COUNT(*) FROM middle_platform_source_outbox WHERE binding_id=? AND account_id=? "
                    f"AND ({WECOM_SOURCE_ROW})=? GROUP BY status",
                    (str(config.get("binding_id") or ""), str(account or ""), int(wecom)),
                ).fetchall())
                if wecom:
                    latest = connection.execute(
                        "SELECT event_id,message_id,status,last_error,media_json FROM middle_platform_source_outbox "
                        "WHERE binding_id=? AND account_id=? AND scope=? AND conversation_id=? AND media_json!='{}' "
                        "ORDER BY created_at DESC,event_id DESC LIMIT 1",
                        (str(config.get("binding_id") or ""), str(account or ""), str(config.get("MIDDLE_PLATFORM_SCOPE") or ""),
                         str(config.get("MIDDLE_PLATFORM_WECOM_GROUP") or "")),
                    ).fetchone()
                    if latest:
                        media_handoff["latest"] = {"event_id": latest[0], "message_id": latest[1], "status": latest[2],
                                                   "error": latest[3], "evidence": json.loads(latest[4])}
        try:
            origin = middle_platform_url(config.get("MIDDLE_PLATFORM_URL"))
        except ValueError:
            origin = ""
        return {"enabled": config.get(enabled_flag) is True, "counts": counts,
                "ui_url": origin + "/ui" if origin else "", "api_key_configured": bool(self.environ.get("MIDDLE_PLATFORM_API_KEY")),
                "executor_enabled": executor_enabled,
                "executor_key_configured": bool(self.environ.get("MIDDLE_PLATFORM_EXECUTOR_KEY")),
                "media_handoff": media_handoff}

    def trade_inbox_status(self) -> dict:
        """Report recent authenticated handoff evidence and exact-route backlog without a network call."""
        result = {"state": "unknown", "queued": 0, "attention": 0}
        try:
            settings = self.settings()
            if (settings.get("messaging_channel") != "wecom" or not settings[WECOM_INGRESS_FLAG]
                    or not self.trade_inbox_active or not self.trade_inbox_active()):
                return result
            coordinates = (settings["MIDDLE_PLATFORM_SCOPE"], settings["binding_id"], settings["wecom_source_account"],
                           settings["MIDDLE_PLATFORM_WECOM_GROUP"], settings["MIDDLE_PLATFORM_WECOM_START_AT"])
            with closing(self.connect()) as connection:
                if self._table_exists(connection, "middle_platform_source_outbox"):
                    counts = dict(connection.execute(
                        "SELECT status,COUNT(*) FROM middle_platform_source_outbox WHERE scope=? AND binding_id=? "
                        f"AND account_id=? AND conversation_id=? AND {WECOM_SOURCE_ROW} "
                        + TRADE_INBOUND_FILTER + "GROUP BY status", coordinates,
                    ).fetchall())
                    result.update(queued=counts.get("pending", 0) + counts.get("sending", 0) + counts.get("media_pending", 0),
                                  attention=counts.get("manual_required", 0) + counts.get("unsupported", 0))
            identity = self._trade_identity(settings)
            if identity is not None and (observation := self._trade_observation(identity)):
                result["state"] = observation.state
        except (ValueError, sqlite3.Error):
            pass
        return result

    def workbench_html(self) -> str:
        """Render a local entry; the platform authenticates its own browser session."""
        status = self.status()
        entry = (f'<a href="{html.escape(status["ui_url"], quote=True)}" target="_blank" rel="noopener noreferrer">打开 AI 运营中台</a>'
                 if status["enabled"] and status["ui_url"] else "当前实例尚未启用 AI 运营中台。")
        counts = html.escape(json.dumps(status["counts"], ensure_ascii=False))
        return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>AI 运营中台</title>'
                '<body><h1>AI 运营中台</h1><p>' + entry + '</p><p>中台页面需要独立登录；账号密钥仅由服务端保存。</p>'
                '<p>消息交接技术状态：' + counts + '</p><p>accepted 表示中台已持久接收，业务执行结果请在中台核对。</p>'
                '<a href="/dashboard">返回 SCRM 工作台</a></body></html>')


class ChannelExecutionError(ValueError):
    """A fixed, non-sensitive channel API rejection."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


class MiddlePlatformExecutor:
    """An independently authenticated, text-only executor with a durable send reservation."""

    PAYLOAD_FIELDS = frozenset({"conversation_id", "text", "group_id", "merchant_id", "entries", "followup", "message_class"})
    WECOM_PAYLOAD_FIELDS = frozenset({"conversation_id", "group_id", "text", "message_class", "source_event_id"})

    def __init__(self, connect: Callable[[], sqlite3.Connection], config: Callable[[], dict], *,
                 send_text: Callable[[str, str], dict], validate_target: Callable[[str], object],
                 inspect_echo: Callable[[dict], dict], clock: Callable[[], float] = time.time,
                 environ: Mapping[str, str] | None = None,
                 send_wecom_text: Callable[[int, str, str], object] | None = None):
        self.connect = connect
        self.config = config
        self.send_text = send_text
        self.validate_target = validate_target
        self.inspect_echo = inspect_echo
        self.clock = clock
        self.environ = os.environ if environ is None else environ
        self.send_wecom_text = send_wecom_text

    def authorize(self, authorization: object) -> None:
        """Require the independent executor switch and key, without accepting browser sessions."""
        if self.config().get("MIDDLE_PLATFORM_EXECUTOR_ENABLED") is not True:
            raise ChannelExecutionError("middle_platform_executor_disabled", 403)
        expected = self.environ.get("MIDDLE_PLATFORM_EXECUTOR_KEY", "")
        if (not isinstance(expected, str) or not expected or not expected.isascii()
                or any(ord(character) < 33 for character in expected)):
            raise ChannelExecutionError("middle_platform_executor_key_missing", 401)
        if (not isinstance(authorization, str) or not authorization.isascii()
                or not hmac.compare_digest(authorization, "Bearer " + expected)):
            raise ChannelExecutionError("middle_platform_executor_unauthorized", 401)

    def _scope(self, body: dict) -> dict:
        settings = self.config()
        if not isinstance(body, dict):
            raise ChannelExecutionError("invalid_channel_body")
        if settings.get("messaging_channel") == "wecom":
            if not _wecom_reminders_configured(settings) or self.send_wecom_text is None:
                raise ChannelExecutionError("middle_platform_executor_wecom_reminders_disabled", 403)
            bridge = MiddlePlatformBridge(self.connect, lambda: settings, environ=self.environ)
            try:
                settings = bridge.settings()
                settings["wecom_client"] = bridge._wecom_client(settings["binding_id"], settings["wecom_source_account"])
            except (ValueError, KeyError, RecursionError):
                raise ChannelExecutionError("middle_platform_executor_wecom_binding_unverified", 403) from None
            if body.get("scope") != settings["MIDDLE_PLATFORM_SCOPE"]:
                raise ChannelExecutionError("middle_platform_executor_scope_mismatch", 403)
            return settings
        try:
            scope = _identifier(settings.get("MIDDLE_PLATFORM_SCOPE"), "scope")
            _identifier(settings.get("binding_id"), "binding")
            _identifier(settings.get("personal_wechat_account_wxid"), "account")
        except ValueError:
            raise ChannelExecutionError("middle_platform_executor_binding_missing", 409) from None
        if settings.get("messaging_channel") != "personal" or body.get("scope") != scope:
            raise ChannelExecutionError("middle_platform_executor_scope_mismatch", 403)
        return settings

    def _target(self, payload: dict, settings: dict) -> tuple[str, str]:
        if settings.get("messaging_channel") == "wecom":
            if not isinstance(payload, dict) or set(payload) != self.WECOM_PAYLOAD_FIELDS:
                raise ChannelExecutionError("unsupported_channel_payload")
            conversation = settings["MIDDLE_PLATFORM_WECOM_GROUP"]
            if payload["conversation_id"] != conversation or payload["group_id"] != conversation:
                raise ChannelExecutionError("middle_platform_executor_target_mismatch", 403)
            if payload["text"] != WECOM_POSTING_TEXT or payload["message_class"] != WECOM_POSTING_CLASS:
                raise ChannelExecutionError("unsupported_channel_payload")
            source_event_id = payload["source_event_id"]
            if not isinstance(source_event_id, str) or not WECOM_EVENT_ID.fullmatch(source_event_id):
                raise ChannelExecutionError("invalid_channel_source_event")
            return conversation, WECOM_POSTING_TEXT
        if not isinstance(payload, dict) or set(payload) - self.PAYLOAD_FIELDS:
            raise ChannelExecutionError("unsupported_channel_payload")
        conversation, text = payload.get("conversation_id"), payload.get("text")
        parts = personal_conversation_parts(conversation)
        if not parts or parts[0] != settings["personal_wechat_account_wxid"]:
            raise ChannelExecutionError("middle_platform_executor_target_mismatch", 403)
        if (parts[2] and conversation not in settings.get("MIDDLE_PLATFORM_GROUPS", [])) or (
            not parts[2] and settings.get("MIDDLE_PLATFORM_PRIVATE_ENABLED") is not True
        ):
            raise ChannelExecutionError("middle_platform_executor_target_not_enabled", 403)
        if not isinstance(text, str) or not text.strip() or len(text) > 65536:
            raise ChannelExecutionError("invalid_channel_text")
        try:
            text.encode("utf-8")
        except UnicodeError:
            raise ChannelExecutionError("invalid_channel_text") from None
        return conversation, text

    @staticmethod
    def _coordinate(settings: dict) -> tuple:
        if settings.get("messaging_channel") == "wecom":
            return ("wecom", settings["binding_id"], settings["wecom_source_account"], settings["wecom_client"])
        return ("personal", settings["binding_id"], settings["personal_wechat_account_wxid"])

    @staticmethod
    def _verify_wecom_source(connection: sqlite3.Connection, payload: dict, settings: dict) -> None:
        source = _accepted_wecom_source(connection, payload["source_event_id"], scope=settings["MIDDLE_PLATFORM_SCOPE"],
                                        binding=settings["binding_id"], account=settings["wecom_source_account"],
                                        group=settings["MIDDLE_PLATFORM_WECOM_GROUP"],
                                        start_at=settings["MIDDLE_PLATFORM_WECOM_START_AT"])
        if source is None:
            raise ChannelExecutionError("middle_platform_executor_source_unverified", 403)
        content = source.get("content")
        posting = content.get("wecom_posting") if isinstance(content, dict) else None
        if not isinstance(posting, dict) or posting.get("quote_status") not in ("none", "linked"):
            raise ChannelExecutionError("middle_platform_executor_source_evidence_unavailable", 403)

    @staticmethod
    def _wecom_submitted(response: object) -> bool:
        if not isinstance(response, dict) or type(response.get("code")) not in (int, str) or response["code"] not in (200, "200"):
            return False
        data = response.get("data")
        for layer in (response, data if isinstance(data, dict) else {}):
            if ("success" in layer and layer["success"] is not True or layer.get("error")
                    or layer.get("error_code") not in (None, "", 0, "0")):
                return False
        if data is None:
            return True
        if not isinstance(data, dict):
            return False
        code = data.get("code")
        return code is None or type(code) in (int, str) and code in (0, "0", 200, "200")

    @staticmethod
    def _receipt(record: dict, *, wecom: bool = False) -> dict:
        state = record["state"]
        message_id = record["outbound_message_id"]
        scoped_id = (f"personal:{record['conversation_id'].split(':')[1]}:{message_id}"
                     if not wecom and message_id and message_id.isascii() and message_id.isdecimal() else message_id)
        return {"scope": record["scope"], "action_key": record["action_key"],
                "state": "unknown" if state == "sending" else state,
                "message_id": scoped_id, "account_id": record["account_id"],
                "binding_id": record["binding_id"], "conversation_id": record["conversation_id"],
                "proof_level": record["proof_level"],
                "local_echo_confirmed": record["proof_level"] == "local_echo_confirmed",
                "receiver_visible": False, "recipient_read": False,
                "reason": record["error_code"] or ("execution_in_progress_or_interrupted" if state == "sending" else ""),
                "evidence": json.loads(record["evidence_json"])}

    def send(self, body: dict, authorization: object) -> dict:
        """Reserve once before calling the existing bound sender; uncertain sends never repeat."""
        self.authorize(authorization)
        settings = self._scope(body)
        if set(body) != {"scope", "payload", "idempotency_key"}:
            raise ChannelExecutionError("unsupported_channel_body")
        try:
            key = _identifier(body.get("idempotency_key"), "action_key")
        except ValueError:
            raise ChannelExecutionError("invalid_channel_action_key") from None
        payload = body["payload"]
        conversation, text = self._target(payload, settings)
        coordinate = self._coordinate(settings)
        channel, binding, account = coordinate[:3]
        wecom = channel == "wecom"
        identity = [channel, conversation, WECOM_POSTING_CLASS, payload["source_event_id"], text] if wecom else [conversation, text]
        canonical = json.dumps(identity, ensure_ascii=True, separators=(",", ":"))
        request_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        current = self.clock()
        token = uuid.uuid4().hex
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                     (body["scope"], key)).fetchone()
            if row is not None:
                record = dict(row)
                if (record["request_hash"] != request_hash or record["binding_id"] != binding
                        or record["account_id"] != account):
                    raise ChannelExecutionError("channel_idempotency_conflict", 409)
                return self._receipt(record, wecom=wecom)
            if wecom:
                self._verify_wecom_source(connection, payload, settings)
                existing = connection.execute(
                    "SELECT 1 FROM middle_platform_outbound WHERE scope=? AND binding_id=? AND account_id=? "
                    "AND conversation_id=? AND request_hash=? LIMIT 1",
                    (body["scope"], binding, account, conversation, request_hash),
                ).fetchone()
                if existing:
                    raise ChannelExecutionError("channel_source_already_reserved", 409)
            else:
                try:
                    self.validate_target(conversation)
                except (ValueError, RuntimeError, PermissionError):
                    raise ChannelExecutionError("middle_platform_executor_target_unverified", 403) from None
            connection.execute(
                "INSERT INTO middle_platform_outbound "
                "(scope,action_key,account_id,binding_id,conversation_id,text,request_hash,state,attempt_token,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,'sending',?,?,?)",
                (body["scope"], key, account, binding, conversation,
                 text, request_hash, token, current, current),
            )
        state, message_id, error, proof = "unknown", "", "", "none"
        try:
            current_settings = self._scope(body)
            if self._coordinate(current_settings) != coordinate:
                raise ChannelExecutionError("middle_platform_executor_binding_changed", 409)
            self.authorize(authorization)
            self._target(payload, current_settings)
            if wecom:
                with closing(self.connect()) as connection:
                    self._verify_wecom_source(connection, payload, current_settings)
                if self._wecom_submitted(self.send_wecom_text(current_settings["wecom_client"], conversation, text)):
                    state = "submitted"
            else:
                result = classify_personal_send_result(self.send_text(conversation, text))
                state = result["state"]
                message_id = result["message_id"]
            proof = "submission" if state == "submitted" else "none"
            error = "" if state == "submitted" else "channel_submission_requires_reconciliation"
        except ChannelExecutionError as exception:
            state, error = "blocked", exception.code
        except Exception as exception:
            state = "failed" if not wecom and getattr(exception, "delivery_state", None) == "failed" else "unknown"
            error = "channel_" + type(exception).__name__
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE middle_platform_outbound SET state=?,outbound_message_id=?,error_code=?,proof_level=?,updated_at=? "
                "WHERE scope=? AND action_key=? AND attempt_token=?",
                (state, message_id, error, proof, self.clock(), body["scope"], key, token),
            )
            record = dict(connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                             (body["scope"], key)).fetchone())
        return self._receipt(record, wecom=wecom)

    def inspect(self, body: dict, authorization: object) -> dict:
        """Check exact local outbound echoes without claiming receiver visibility or read status."""
        self.authorize(authorization)
        settings = self._scope(body)
        if set(body) != {"scope", "action_key"}:
            raise ChannelExecutionError("unsupported_channel_body")
        try:
            key = _identifier(body.get("action_key"), "action_key")
        except ValueError:
            raise ChannelExecutionError("invalid_channel_action_key") from None
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                     (body["scope"], key)).fetchone()
        if row is None:
            raise ChannelExecutionError("channel_action_not_found", 404)
        record = dict(row)
        channel, binding, account = self._coordinate(settings)[:3]
        if record["binding_id"] != binding or record["account_id"] != account:
            raise ChannelExecutionError("middle_platform_executor_scope_mismatch", 403)
        if channel == "wecom":
            if record["conversation_id"] != settings["MIDDLE_PLATFORM_WECOM_GROUP"] or record["text"] != WECOM_POSTING_TEXT:
                raise ChannelExecutionError("middle_platform_executor_scope_mismatch", 403)
            return self._receipt(record, wecom=True)
        parts = personal_conversation_parts(record["conversation_id"])
        if not parts or parts[0] != account:
            raise ChannelExecutionError("middle_platform_executor_scope_mismatch", 403)
        if record["outbound_message_id"] and record["state"] in {"submitted", "unknown", "sending"}:
            evidence = self.inspect_echo(record)
            message_id = record["outbound_message_id"]
            expected_id = (f"personal:{record['conversation_id'].split(':')[1]}:{message_id}"
                           if message_id.isascii() and message_id.isdecimal() else message_id)
            if (isinstance(evidence, dict) and evidence.get("local_echo_confirmed") is True
                    and evidence.get("message_id") == expected_id):
                record.update(state="submitted", proof_level="local_echo_confirmed", error_code="",
                              evidence_json=json.dumps({"source": "local_outbound_echo", "message_id": evidence["message_id"],
                                                        "conversation_id": record["conversation_id"]}, ensure_ascii=True))
                with closing(self.connect()) as connection, connection:
                    connection.execute(
                        "UPDATE middle_platform_outbound SET state=?,proof_level=?,error_code='',evidence_json=?,updated_at=? "
                        "WHERE scope=? AND action_key=? AND attempt_token=?",
                        (record["state"], record["proof_level"], record["evidence_json"], self.clock(),
                         body["scope"], key, record["attempt_token"]),
                    )
        return self._receipt(record)
