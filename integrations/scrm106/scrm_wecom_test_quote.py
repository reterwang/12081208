"""The loopback-only SCRM executor for automated test-group quotes."""

import hashlib
import hmac
import http.client
import json
import os
import time
import uuid
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

from scrm_middle_platform import (
    ChannelExecutionError, MiddlePlatformBridge, MiddlePlatformExecutor, WECOM_CONTINUOUS, WECOM_EVENT_ID,
    WECOM_EVENT_PREFIX, WECOM_INGRESS_FLAG, WECOM_INGRESS_MODE, WECOM_POSTING_EVIDENCE, WECOM_POSTING_REMINDERS,
    _accepted_wecom_source, _identifier, _reject_automatic_followup_key, _wecom_id, _wecom_positive_int, _wecom_precise_time,
)


PATH = "/v1/channel/wecom-test-purchase-quote"
ENABLED = "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED"
GROUP = "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP"
KEY_FILE = "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE"
VENDOR_ENDPOINT = "http://127.0.0.1:8060/api/Client/ExecCommand"
NOTICE = "【样本库存｜仅供演练，不代表真实可售库存，不可下单】"
KEY_PREFIX = "wecom-purchase-quote:"
MAX_INTAKE_DELAY = 30
MAX_REQUEST_LIFETIME = 60
ROUTE_FIELDS = ("scope", "binding_id", "account_id", "conversation_id")
SOURCE_FIELDS = ("source_event_id", "message_id", "sender_id")


class WeComQuoteSession:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.live_since = clock()

    def observe(self, event):
        event_type = event.get("type")
        if type(event_type) is not int:
            return
        if event_type == 11027:
            self.live_since = None
        elif event_type in (11026, 11179) or event_type == 11024 and self.live_since is not None:
            self.live_since = self.clock()


def vendor_command(client, command, data, *, verify, lock):
    if command not in (11035, 11068):
        raise ValueError("unsupported_wecom_test_quote_command")
    payload = {"client": client, "type": command, "data": data}
    if command == 11035:
        payload["getData"] = True
    body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    with closing(HTTPConnection("127.0.0.1", 8060, timeout=5)) as connection:
        with lock:
            verify()
            connection.request("POST", "/api/Client/ExecCommand", body, {"Content-Type": "application/json"})
        with connection.getresponse() as response:
            raw = response.read(65537)
            if response.status != 200 or len(raw) > 65536:
                raise ValueError("unverified_wecom_command_response")
    return json.loads(raw)


class WeComTestQuoteExecutor:
    fields = frozenset((*ROUTE_FIELDS, *SOURCE_FIELDS, "text", "expires_at"))

    def __init__(self, connect, config, *, lease_authorized, cutoff, command, clock=time.time, environ=None):
        self.connect, self.config, self.lease_authorized = connect, config, lease_authorized
        self.cutoff, self.command, self.clock = cutoff, command, clock
        self.environ = os.environ if environ is None else environ

    def authorize(self, authorization):
        if self.environ.get(ENABLED) != "true":
            raise ChannelExecutionError("wecom_test_quote_disabled", 403)
        try:
            file = Path(self.environ.get(KEY_FILE, ""))
            if not file.is_absolute():
                raise ValueError("quote key file must be absolute")
            with file.open("rb") as stream:
                raw = stream.read(513)
            key = raw.decode("ascii").strip()
            if len(raw) > 512 or not 32 <= len(key) <= 256 or any(not 33 <= ord(char) <= 126 for char in key):
                raise ValueError("invalid quote key file")
            if any(key == self.environ.get(name, "").strip() for name in ("MIDDLE_PLATFORM_API_KEY", "MIDDLE_PLATFORM_EXECUTOR_KEY")):
                raise ValueError("quote key must be independent")
            _reject_automatic_followup_key(self.environ, key, key_file=file)
        except (OSError, ValueError):
            raise ChannelExecutionError("wecom_test_quote_key_unavailable", 401) from None
        if (not isinstance(authorization, str) or not authorization.isascii()
                or not hmac.compare_digest(authorization, "Bearer " + key)):
            raise ChannelExecutionError("wecom_test_quote_unauthorized", 401)

    def _settings(self):
        config = self.config()
        if (config.get("messaging_channel") != "wecom" or config.get(WECOM_INGRESS_FLAG) is not True
                or config.get(WECOM_INGRESS_MODE) != WECOM_CONTINUOUS or config.get(WECOM_POSTING_EVIDENCE) is not True
                or config.get(WECOM_POSTING_REMINDERS) is True or config.get("MIDDLE_PLATFORM_EXECUTOR_ENABLED") is True):
            raise ChannelExecutionError("wecom_test_quote_ingress_not_isolated", 403)
        if not self.lease_authorized():
            raise ChannelExecutionError("lease_expired", 503)
        bridge = MiddlePlatformBridge(self.connect, lambda: config, clock=self.clock, environ=self.environ)
        try:
            settings = bridge.settings()
            account, binding = settings["wecom_source_account"], settings["binding_id"]
            state = bridge._wecom_client_state(binding, account)
            client = _wecom_positive_int(state.get("client_id"), "client")
            updated_at = _wecom_positive_int(state.get("updated_at"), "client_updated_at")
            cutoff = self.cutoff()
            if cutoff is None or not 0 < updated_at <= self.clock() or cutoff > self.clock():
                raise ValueError("current client session unverified")
        except (ValueError, KeyError, RecursionError):
            raise ChannelExecutionError("wecom_test_quote_client_unverified", 403) from None
        group, endpoint = settings["MIDDLE_PLATFORM_WECOM_GROUP"], config.get("wecom_api")
        if (group != self.environ.get(GROUP) or not isinstance(endpoint, str)
                or endpoint.lower() != VENDOR_ENDPOINT.lower()):
            raise ChannelExecutionError("wecom_test_quote_route_unverified", 403)
        start = max(cutoff, updated_at, settings["MIDDLE_PLATFORM_WECOM_START_AT"])
        return (settings["MIDDLE_PLATFORM_SCOPE"], binding, account, group), client, start

    def _validate(self, body, settings):
        if not isinstance(body, dict) or body.keys() != self.fields:
            raise ChannelExecutionError("invalid_wecom_test_quote_body")
        try:
            for field in (*ROUTE_FIELDS, *SOURCE_FIELDS):
                _identifier(body[field], field)
            text = body["text"]
            if (type(body["expires_at"]) is not int
                    or not WECOM_EVENT_ID.fullmatch(body["source_event_id"]) or not isinstance(text, str)
                    or len(text) > len(NOTICE) + 2000 or not text.startswith(NOTICE)
                    or not text[len(NOTICE):].strip()
                    or any(not char.isprintable() and char not in "\r\n\t" for char in text)):
                raise ValueError("invalid quote contents")
            text.encode("utf-8")
        except ValueError:
            raise ChannelExecutionError("invalid_wecom_test_quote_body") from None
        if tuple(body[field] for field in ROUTE_FIELDS) != settings[0]:
            raise ChannelExecutionError("wecom_test_quote_route_mismatch", 403)

    def _verify_source(self, connection, body, client, start):
        account, group, message = (body[field] for field in ("account_id", "conversation_id", "message_id"))
        now = self.clock()
        if not now < body["expires_at"] <= now + MAX_REQUEST_LIFETIME:
            raise ChannelExecutionError("wecom_test_quote_expired", 403)
        source = _accepted_wecom_source(connection, body["source_event_id"], scope=body["scope"],
                                        binding=body["binding_id"], account=account, group=group, start_at=start)
        error = ChannelExecutionError("wecom_test_quote_source_unverified", 403)
        if (source is None or source["message_id"] != message or source["sender_id"] != body["sender_id"]
                or source["occurred_at"] > now):
            raise error
        rows = connection.execute(
            "SELECT message_id,server_id,sender_id,receiver_id,client_id,conversation_type,event_type,direction,"
            "send_time,received_at,raw_json FROM messages WHERE conversation_id=? AND account_id=? "
            "AND (message_id=? OR server_id=?) LIMIT 2", (group, account, message, message),
        ).fetchall()
        sender, sent_at = source["sender_id"], source["occurred_at"]
        if (len(rows) != 1 or tuple(rows[0])[:9] != (message, message, sender, account, client, "group", 11041, "in", sent_at)
                or type(rows[0]["received_at"]) is not int or not 0 <= rows[0]["received_at"] - sent_at <= MAX_INTAKE_DELAY):
            raise error
        try:
            raw = json.loads(rows[0]["raw_json"])
            data, content = raw["data"], source["content"]
            if (raw.get("channel") == "personal" or type(raw["type"]) is not int or raw["type"] != 11041
                    or _wecom_positive_int(raw["client"], "client") != client or data["conversation_id"] != group
                    or data.get("direction") not in (None, "in") or _wecom_id(data["sender"], "sender") != sender
                    or _wecom_id(data["receiver"], "account") != account or _wecom_id(data["server_id"], "message_id") != message
                    or _wecom_precise_time(data["send_time"]) // 1000 != sent_at
                    or type(data["content_type"]) is not int or data["content_type"] not in (0, 2)
                    or "quote" in data or data.get("reply_conversation_id", group) != group
                    or any(layer.get(field, False) not in (False, None, "0") for layer in (raw, data)
                           for field in ("history", "is_history", "backfill", "is_offline", "is_replay"))
                    or content.get("media") or content.get("wecom_posting") != {"quote_status": "none"}
                    or data["content"] != content["text"]):
                raise error
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise error from exc
        pending_reply = connection.execute(
            "SELECT 1 FROM middle_platform_source_outbox WHERE scope=? AND binding_id=? AND account_id=? "
            "AND conversation_id=? AND direction='in' AND status!='accepted' "
            "AND json_extract(payload_json,'$.content.wecom_posting.quote_status')='linked' "
            "AND json_extract(payload_json,'$.content.wecom_posting.quoted_message_id')=? "
            "AND json_extract(payload_json,'$.sender_id')!=? AND json_extract(payload_json,'$.occurred_at')>=? LIMIT 1",
            (body["scope"], body["binding_id"], account, group, message, sender, sent_at),
        ).fetchone()
        if pending_reply:
            raise ChannelExecutionError("wecom_test_quote_reply_handoff_pending", 409)

    @staticmethod
    def _verify_profile(response, account, client):
        try:
            data = response["data"]
            if not isinstance(data, dict):
                raise ValueError("invalid profile")
            identifiers = [_wecom_id(data[field], "account") for field in ("user_id", "userId") if field in data]
            if (not identifiers or any(identifier != account for identifier in identifiers)
                    or "type" in response and response["type"] not in (11035, "11035")
                    or "type" not in response and (type(response.get("code")) not in (int, str)
                        or response["code"] not in (200, "200"))
                    or "client" in response and _wecom_positive_int(response["client"], "client") != client
                    or any(isinstance(layer.get("code"), bool) or layer.get("code") not in (None, 0, "0", 200, "200")
                           or layer.get("error") or layer.get("error_code") not in (None, "", 0, "0")
                           or layer.get("success", True) is not True for layer in (response, data))):
                raise ValueError("invalid profile")
        except (TypeError, KeyError, ValueError, AttributeError):
            raise ChannelExecutionError("wecom_test_quote_profile_unverified", 403) from None

    @staticmethod
    def _receipt(row):
        evidence = json.loads(row["evidence_json"])
        interrupted = row["state"] == "sending"
        return {**{field: row[field] for field in (*ROUTE_FIELDS, "action_key", "proof_level")},
                "source_event_id": evidence["source_event_id"], "quoted_message_id": evidence["quoted_message_id"],
                "state": "unknown" if interrupted else row["state"],
                "reason": row["error_code"] or ("wecom_test_quote_submission_unknown" if interrupted else ""),
                "receiver_visible": False}

    def send(self, body, authorization):
        self.authorize(authorization)
        settings = self._settings()
        self._validate(body, settings)
        route, client, start = settings
        key = KEY_PREFIX + body["source_event_id"].removeprefix(WECOM_EVENT_PREFIX)
        scope = body["scope"]
        canonical = json.dumps({field: body[field] for field in self.fields - {"expires_at"}}, sort_keys=True)
        request_hash = hashlib.sha256(canonical.encode()).hexdigest()
        token, now = uuid.uuid4().hex, self.clock()
        evidence = json.dumps({"source_event_id": body["source_event_id"], "quoted_message_id": body["message_id"]})
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                       (scope, key)).fetchone()
            if prior:
                if prior["request_hash"] != request_hash:
                    raise ChannelExecutionError("wecom_test_quote_identity_conflict", 409)
                return self._receipt(prior)
            self._verify_source(connection, body, client, start)
            connection.execute("INSERT INTO middle_platform_outbound (scope,action_key,binding_id,account_id,conversation_id,"
                               "text,request_hash,state,attempt_token,evidence_json,created_at,updated_at) "
                               "VALUES (?,?,?,?,?,?,?,'sending',?,?,?,?)",
                               (scope, key, *route[1:], body["text"], request_hash, token, evidence, now, now))

        def reverify():
            self.authorize(authorization)
            if self._settings() != settings:
                raise ChannelExecutionError("wecom_test_quote_client_changed", 403)
            with closing(self.connect()) as connection:
                self._verify_source(connection, body, client, start)

        state, reason, proof = "unknown", "wecom_test_quote_submission_unknown", "none"
        try:
            profile = self.command(client, 11035, {}, verify=reverify)
            self._verify_profile(profile, body["account_id"], client)
            response = self.command(client, 11068, {"conversation_id": body["conversation_id"], "text": body["text"],
                                                    "message_id": body["message_id"]}, verify=reverify)
            if (MiddlePlatformExecutor._wecom_submitted(response) and response.get("type", 11068) in (11068, "11068")
                    and ("client" not in response or _wecom_positive_int(response["client"], "client") == client)):
                state, reason, proof = "submitted", "", "submission"
        except ChannelExecutionError as exc:
            state, reason = "blocked", exc.code
        except (OSError, ValueError, http.client.HTTPException):
            pass
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE middle_platform_outbound SET state=?,error_code=?,proof_level=?,updated_at=? "
                               "WHERE scope=? AND action_key=? AND attempt_token=?",
                               (state, reason, proof, self.clock(), scope, key, token))
            return self._receipt(connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                                    (scope, key)).fetchone())
