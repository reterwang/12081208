"""The loopback-only SCRM executor for test-group quote-and-mention replies."""

import hashlib
import hmac
import http.client
import json
import os
import re
import time
import uuid
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from scrm_middle_platform import (
    ChannelExecutionError, MiddlePlatformBridge, WECOM_CONTINUOUS, WECOM_EVENT_ID,
    WECOM_EVENT_PREFIX, WECOM_INGRESS_FLAG, WECOM_INGRESS_MODE, WECOM_POSTING_EVIDENCE, WECOM_POSTING_REMINDERS,
    _accepted_wecom_source, _identifier, _wecom_id, _wecom_positive_int, _wecom_precise_time, middle_platform_url,
)
from scrm_wecom_quote_mention import OPERATION, combined_result, initial_steps, quote_then_mention


PATH = "/v1/channel/wecom-test-purchase-quote"
INSPECT_PATH = PATH + "/inspect"
ENABLED = "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED"
GROUP = "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP"
KEY_FILE = "MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE"
VENDOR_ENDPOINT = "http://127.0.0.1:8060/api/Client/ExecCommand"
NOTICE = "【样本库存｜仅供演练，不代表真实可售库存，不可下单】"
SUPPLY_NOTICE = "【群内商家自报货源｜请核对原帖与实时可售情况】"
KEY_PREFIX = "wecom-purchase-quote:"
CORRECTION_ENABLED = "MIDDLE_PLATFORM_WECOM_TEST_CORRECTION_ENABLED"
CORRECTION_PURPOSE = "posting_publication_correction"
NEW_SELLER_ENABLED = "MIDDLE_PLATFORM_WECOM_TEST_NEW_SELLER_ENABLED"
NEW_SELLER_PURPOSE = "new_seller_exposure"
NEW_SELLER_PREFIX = "wecom-new-seller-exposure:"
ARRIVAL_ENABLED = "MIDDLE_PLATFORM_WECOM_TEST_ARRIVAL_ENABLED"
ARRIVAL_PURPOSE = "purchase_arrival"
ARRIVAL_PREFIX = "wecom-purchase-arrival:"
FOLLOWUP_ENABLED = "MIDDLE_PLATFORM_WECOM_TEST_FOLLOWUP_ENABLED"
FOLLOWUP_PURPOSE = "purchase_followup"
FOLLOWUP_PREFIX = "wecom-purchase-followup:"
FOLLOWUP_VERIFY_PATH = "/internal/wecom-purchase-followup/verify-step"
ADVERTISEMENT_CORRECTION = "independent_advertisement"
CORRECTION_TEXT = "老板，这条商品帖不满足我们的要求，请重新发送。"
MAX_INTAKE_DELAY = 30
MAX_REQUEST_LIFETIME = 60
ECHO_WAIT_SECONDS = 3
ECHO_POLL_SECONDS = 0.1
ROUTE_FIELDS = ("scope", "binding_id", "account_id", "conversation_id")
SOURCE_FIELDS = ("source_event_id", "message_id", "sender_id")
ARRIVAL_FIELDS = (*("purchase_" + field for field in SOURCE_FIELDS), "arrival_action_key")
FOLLOWUP_FIELDS = ("followup_action_id", "claim")


def verify_purchase_followup_step(origin, body, key, step, data, authorization):
    challenge = uuid.uuid4().hex
    payload = {"request": body, "step": step, "data": data, "challenge": challenge}
    try:
        route = urlsplit(middle_platform_url(origin))
        connection_type = HTTPConnection if route.scheme == "http" else http.client.HTTPSConnection
        with closing(connection_type(route.hostname, route.port, timeout=4)) as connection:
            connection.request("POST", FOLLOWUP_VERIFY_PATH, json.dumps(payload).encode(),
                               {"Content-Type": "application/json", "Authorization": authorization})
            with connection.getresponse() as response:
                raw = response.read(4097)
                if response.status != 200 or len(raw) > 4096:
                    return False
                observed = json.loads(raw)
    except (OSError, ValueError, TypeError, RecursionError, http.client.HTTPException):
        return False
    return observed == {"allowed": True, "reason": "", "action_key": key, "step": step, "challenge": challenge,
                        "request_hash": _request_hash(body), "expires_at": body["expires_at"]} and observed["allowed"] is True


def _request_hash(body):
    canonical = json.dumps({field: value for field, value in body.items() if field != "expires_at"}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


class WeComCommandResponseError(ValueError):
    def __init__(self, reason, status, raw):
        super().__init__(reason)
        self.response_diagnostic = {"http_status": status, "response_bytes": len(raw),
                                    "sha256": hashlib.sha256(raw).hexdigest()}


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
    if command not in (11035, 11068, 11069):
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
                raise WeComCommandResponseError("unverified_wecom_command_response", response.status, raw)
            try:
                decoded = json.loads(raw)
                json.dumps(decoded, allow_nan=False)
            except (ValueError, RecursionError):
                raise WeComCommandResponseError("invalid_wecom_command_json", response.status, raw) from None
    return decoded


class WeComTestQuoteExecutor:
    configuration_fields = frozenset({"quote_enabled", "mention_enabled", "mention_text"})
    fields = frozenset((*ROUTE_FIELDS, *SOURCE_FIELDS, "text", "expires_at"))
    inspect_fields = frozenset((*ROUTE_FIELDS, "source_event_id", "action_key", "quoted_message_id"))
    key_prefix = KEY_PREFIX
    purpose = None

    def __init__(self, connect, config, *, lease_authorized, cutoff, command, clock=time.time, environ=None, step_guard=None):
        self.connect, self.config, self.lease_authorized = connect, config, lease_authorized
        self.cutoff, self.command, self.clock = cutoff, command, clock
        self.environ = os.environ if environ is None else environ
        self.step_guard = step_guard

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
        except (OSError, ValueError):
            raise ChannelExecutionError("wecom_test_quote_key_unavailable", 401) from None
        if (not isinstance(authorization, str) or not authorization.isascii()
                or not hmac.compare_digest(authorization, "Bearer " + key)):
            raise ChannelExecutionError("wecom_test_quote_unauthorized", 401)

    def _settings(self, *, inspecting=False):
        config = self.config()
        if (config.get("messaging_channel") != "wecom" or config.get(WECOM_INGRESS_FLAG) is not True
                or config.get(WECOM_INGRESS_MODE) != WECOM_CONTINUOUS or config.get(WECOM_POSTING_EVIDENCE) is not True
                or config.get(WECOM_POSTING_REMINDERS) is True or config.get("MIDDLE_PLATFORM_EXECUTOR_ENABLED") is True):
            raise ChannelExecutionError("wecom_test_quote_ingress_not_isolated", 403)
        if not inspecting and not self.lease_authorized():
            raise ChannelExecutionError("lease_expired", 503)
        bridge = MiddlePlatformBridge(self.connect, lambda: config, clock=self.clock, environ=self.environ)
        try:
            settings = bridge.settings()
            account, binding = settings["wecom_source_account"], settings["binding_id"]
            if not inspecting:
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
        route = (settings["MIDDLE_PLATFORM_SCOPE"], binding, account, group)
        if inspecting:
            return route
        start = max(cutoff, updated_at, settings["MIDDLE_PLATFORM_WECOM_START_AT"])
        return route, client, start

    def _validate(self, body, settings):
        if not self._valid_shape(body):
            raise ChannelExecutionError("invalid_wecom_test_quote_body")
        try:
            for field in (*ROUTE_FIELDS, *SOURCE_FIELDS):
                _identifier(body[field], field)
            if (type(body["expires_at"]) is not int
                    or not WECOM_EVENT_ID.fullmatch(body["source_event_id"])):
                raise ValueError("invalid quote contents")
            self._validate_content(body)
        except ValueError:
            raise ChannelExecutionError("invalid_wecom_test_quote_body") from None
        if tuple(body[field] for field in ROUTE_FIELDS) != settings[0]:
            raise ChannelExecutionError("wecom_test_quote_route_mismatch", 403)

    def _valid_shape(self, body):
        if isinstance(body, dict) and body.keys() == self.fields | self.configuration_fields:
            return type(body["quote_enabled"]) is bool and type(body["mention_enabled"]) is bool
        return (isinstance(body, dict) and body.keys() in (self.fields, self.fields | {"mention_author"})
                and ("mention_author" not in body or type(body["mention_author"]) is bool))

    def _reply_options(self, body):
        if self.configuration_fields <= body.keys():
            return {"quote_enabled": body["quote_enabled"], "mention_author": body["mention_enabled"],
                    "mention_text": body["mention_text"], "retain_disabled": True}
        return {"mention_author": body.get("mention_author", True)}

    def _action_key(self, body):
        return self.key_prefix + body["source_event_id"].removeprefix(WECOM_EVENT_PREFIX)

    def _mention_sender(self, body):
        return body["sender_id"]

    def _inspect_identity(self, body, evidence):
        return (self.purpose is None or evidence.get("purpose") == self.purpose) and all(
            evidence.get(field) == body[field] for field in ("source_event_id", "quoted_message_id"))

    def _validate_content(self, body):
        configured = self.configuration_fields <= body.keys()
        segments = [(body["text"], body.get("quote_enabled", True))]
        if configured:
            segments.append((body["mention_text"], body["mention_enabled"]))
        for text, enabled in segments:
            notice = next((prefix for prefix in (NOTICE, SUPPLY_NOTICE)
                           if isinstance(text, str) and text.startswith(prefix)), "")
            if (not isinstance(text, str) or len(text) > (2000 if configured else len(notice) + 2000)
                    or (enabled and (not notice or not text[len(notice):].strip()))
                    or any(not char.isprintable() and char not in "\r\n\t" for char in text)):
                raise ValueError("invalid quote contents")
            text.encode("utf-8")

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
        submission = {"state": "unknown" if interrupted else row["state"], "proof_level": row["proof_level"],
                      "reason": row["error_code"] or ("wecom_test_quote_submission_unknown" if interrupted else "")}
        if interrupted and evidence.get("steps"):
            steps = evidence["steps"]
            state, reason, proof = combined_result(steps)
            if (state != "blocked" or reason == "configured_disabled"
                    or any(step["state"] != "not_sent" for step in steps.values())):
                submission = {"state": state, "reason": reason, "proof_level": proof}
        return {**{field: row[field] for field in (*ROUTE_FIELDS, "action_key")}, **submission,
                "submission": submission,
                "source_event_id": evidence["source_event_id"], "quoted_message_id": evidence["quoted_message_id"],
                **{field: evidence[field] for field in ("operation", "mention_member_ids") if field in evidence},
                **({"steps": {name: {field: step[field] for field in ("command", "state", "proof_level", "reason")}
                               for name, step in evidence["steps"].items()}} if "steps" in evidence else {}),
                 **({"purpose": evidence["purpose"]} if "purpose" in evidence else {}),
                **({"expires_at": evidence["expires_at"],
                    "new_seller_quote_local_echo_confirmed":
                    evidence["steps"]["quote"].get("confirmation") == "local_outbound_echo"}
                   if evidence.get("purpose") == NEW_SELLER_PURPOSE else {}),
                **({**{field: evidence[field] for field in (*ARRIVAL_FIELDS, "sender_id", "expires_at")},
                    "arrival_quote_local_echo_confirmed": evidence["steps"]["quote"].get("confirmation") == "local_outbound_echo"}
                   if evidence.get("purpose") == ARRIVAL_PURPOSE else {}),
                **({**{field: evidence[field] for field in ("sender_id", "expires_at")}, "request_hash": row["request_hash"]}
                   if "first_request" in evidence else {}),
                **({**{field: evidence[field] for field in (*FOLLOWUP_FIELDS, "sender_id", "expires_at")},
                    "request_hash": row["request_hash"]} if evidence.get("purpose") == FOLLOWUP_PURPOSE else {}),
                **({"quote_local_echo_confirmed": True} if (evidence.get("configured_promotion") is True
                   or evidence.get("configured_advertisement") is True)
                   and evidence["steps"]["quote"].get("confirmation") == "local_outbound_echo" else {}),
                "receiver_visible": False, "recipient_read": False}

    @staticmethod
    def _native_data(event, row, route, client, direction):
        scope, binding, account, group = route
        data = event["data"]
        if (not isinstance(data, dict) or type(event["type"]) is not int or event["type"] != 11041
                or _wecom_positive_int(event["client"], "client") != client
                or data["conversation_id"] != group or data.get("direction") not in (None, direction)
                or _wecom_id(data["sender"], "sender") != row["sender_id"]
                or _wecom_id(data["receiver"], "receiver") != row["receiver_id"]
                or _wecom_id(data["server_id"], "message_id") != row["message_id"]
                or row["server_id"] != row["message_id"]
                or _wecom_precise_time(data["send_time"]) // 1000 != row["send_time"]
                or type(data["content_type"]) is not int or data["content_type"] not in (0, 2)
                or not isinstance(data["content"], str)
                or any(layer.get("channel") == "personal" or layer.get("direction") not in (None, direction)
                       or "is_self" in layer and layer["is_self"] is not (direction == "out")
                       or layer.get("source", "wecom_receive") != "wecom_receive"
                       or any(layer.get(field, value) != value for field, value in
                              (("scope", scope), ("binding_id", binding), ("account_id", account), ("group_id", group)))
                       or layer.get("delivery_mode") == "recovery"
                       or any(layer.get(field, False) not in (False, None, "0")
                              for field in ("history", "is_history", "backfill", "is_offline", "is_replay"))
                       for layer in (event, data))):
            raise ValueError("unverified_native_quote_message")
        return data

    def _local_echo(self, connection, row, evidence):
        if (row["state"] not in {"unknown", "submitted", "sending", "partial"}
                or evidence.get("steps", {}).get("quote", {}).get("reason") == "configured_disabled"):
            return None
        if evidence.get("purpose") == ARRIVAL_PURPOSE and self._competing_quote(connection, row, evidence):
            return None
        followup = evidence.get("purpose") == FOLLOWUP_PURPOSE
        if self._competing_quote(connection, row, evidence, followup_only=not followup, other_purposes=followup):
            return None
        route = tuple(row[field] for field in ROUTE_FIELDS)
        account, group = row["account_id"], row["conversation_id"]
        try:
            source = _accepted_wecom_source(connection, evidence["source_event_id"], scope=row["scope"],
                                            binding=row["binding_id"], account=account, group=group, start_at=0)
            if source is None or source["message_id"] != evidence["quoted_message_id"]:
                return None
            originals = connection.execute(
                "SELECT * FROM messages WHERE conversation_id=? AND account_id=? "
                "AND (message_id=? OR server_id=?) LIMIT 2",
                (group, account, source["message_id"], source["message_id"]),
            ).fetchall()
            if len(originals) != 1:
                return None
            original = originals[0]
            client = _wecom_positive_int(original["client_id"], "client")
            original_data = self._native_data(json.loads(original["raw_json"]), original, route, client, "in")
            if (original["sender_id"] != source["sender_id"] or original["receiver_id"] != account
                    or original["direction"] != "in" or original["event_type"] != 11041
                    or original["conversation_type"] != "group" or original["send_time"] != source["occurred_at"]
                    or original_data["content"] != source["content"]["text"] or "quote" in original_data
                    or source["content"].get("media") or source["content"].get("wecom_posting") != {"quote_status": "none"}
                    or original_data.get("reply_conversation_id", group) != group
                    or type(original["received_at"]) is not int
                    or not 0 <= original["received_at"] - original["send_time"] <= MAX_INTAKE_DELAY
                    or _wecom_positive_int(evidence["client_id"], "client") != client):
                return None
            ceiling = 2**63 - 1
            if followup:
                boundary = self._followup_quote_boundary(row, evidence)
                step = evidence["steps"]["quote"]
                if (boundary is None or step["command"] != 11068 or step["state"] != "submitted"
                        or step["proof_level"] != "submission" or step["reason"] != "" or "confirmation" in step):
                    return None
                started, cursor = boundary
                peers = self._followup_quote_peers(connection, row, evidence)
                if len(peers) > 64:
                    return None
                for peer in peers:
                    other = self._followup_quote_boundary(peer, json.loads(peer["evidence_json"]))
                    if other is None:
                        return None
                    other_started, other_cursor = other
                    if (other_cursor == cursor or other_started < started and other_cursor > cursor
                            or other_started > started and other_cursor < cursor):
                        return None
                    if other_cursor > cursor:
                        ceiling = min(ceiling, other_cursor)
            else:
                started, cursor = evidence["submission_started_at"], evidence["submission_message_cursor"]
            if (type(started) not in (int, float) or not 0 < row["created_at"] <= started <= self.clock()
                    or original["received_at"] > started or type(cursor) is not int or cursor < original["id"]):
                return None
            text = row["text"]
            name = original_data.get("sender_name")
            wrapped = '"' + name + '：\n' + original_data["content"] + '"\n------\n' + text if isinstance(name, str) else text
            candidates = connection.execute(
                "SELECT * FROM messages WHERE conversation_id=? AND account_id=? AND client_id=? "
                "AND sender_id=? AND direction='out' AND event_type=11041 AND conversation_type='group' "
                "AND id>? AND id<=? AND send_time BETWEEN ? AND ? AND json_extract(CASE WHEN json_valid(raw_json) "
                "THEN raw_json ELSE '{}' END,'$.data.quote.display_text') IN (?,?) LIMIT 2",
                (group, account, client, account, cursor, ceiling, int(started), started + MAX_REQUEST_LIFETIME, text, wrapped),
            ).fetchall()
            if len(candidates) != 1:
                return None
            echo = candidates[0]
            if evidence.get("purpose") in (NEW_SELLER_PURPOSE, ARRIVAL_PURPOSE, FOLLOWUP_PURPOSE) and echo["send_time"] >= evidence["expires_at"]:
                return None
            message = echo["message_id"]
            if not isinstance(message, str) or not message.isascii() or not message.isdecimal() or not 0 < int(message) <= 2**64 - 1:
                return None
            event = json.loads(echo["raw_json"])
            data = self._native_data(event, echo, route, client, "out")
            if (echo["receiver_id"] not in (account, group) or type(echo["received_at"]) is not int
                    or not int(started) <= echo["received_at"] <= self.clock()
                    or not 0 <= echo["received_at"] - echo["send_time"] <= MAX_INTAKE_DELAY
                    or echo["received_at"] > started + MAX_REQUEST_LIFETIME + MAX_INTAKE_DELAY):
                return None
            payload = {**{field: row[field] for field in ROUTE_FIELDS}, "group_id": group,
                       "message_id": echo["message_id"], "occurred_at": echo["send_time"]}
            bridge = MiddlePlatformBridge(self.connect, lambda: {"MIDDLE_PLATFORM_WECOM_START_AT": max(1, source["occurred_at"] - 1)},
                                          clock=self.clock, environ=self.environ)
            quote = data.get("quote")
            if (not isinstance(quote, dict)
                    or bridge._wecom_quoted_message(connection, event, quote, payload) != source["message_id"]):
                return None
            direct = quote.get("display_text") == text and data["content"] == text
            decoded = (isinstance(name, str) and quote.get("status") == "wire_decoded"
                       and quote.get("display_text") == wrapped and data["content"] == "[引用消息] " + wrapped
                       and data.get("summary") == data["content"] and data.get("real_content") == ""
                       and data.get("text") == "" and data.get("segments") == [])
            if not direct and not decoded:
                return None
            return {"status": "confirmed", "message_id": echo["message_id"], "observed_at": echo["received_at"],
                    "client_id": client, "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return None

    @staticmethod
    def _competing_quote(connection, row, evidence, *, followup_only=False, other_purposes=False):
        condition = " AND json_extract(evidence_json,'$.purpose')='purchase_followup'" if followup_only else ""
        if other_purposes:
            condition = " AND COALESCE(json_extract(evidence_json,'$.purpose'),'')!='purchase_followup'"
        return connection.execute(
            "SELECT 1 FROM middle_platform_outbound WHERE scope=? AND binding_id=? AND account_id=? "
            "AND conversation_id=? AND action_key!=? AND text=? "
            "AND json_extract(evidence_json,'$.client_id')=? AND json_extract(evidence_json,'$.source_event_id')=? "
            "AND json_extract(evidence_json,'$.quoted_message_id')=? "
            "AND json_extract(evidence_json,'$.submission_started_at') IS NOT NULL" + condition + " LIMIT 1",
            (*[row[field] for field in ROUTE_FIELDS], row["action_key"], row["text"], evidence["client_id"],
             evidence["source_event_id"], evidence["quoted_message_id"]),
        ).fetchone() is not None

    @staticmethod
    def _followup_quote_boundary(row, evidence):
        boundary = evidence.get("quote_boundary")
        if not isinstance(boundary, dict) or not row["attempt_token"] or boundary.get("attempt") != row["attempt_token"]:
            return None
        started, cursor = boundary.get("at"), boundary.get("cursor")
        prepared, floor = evidence.get("submission_started_at"), evidence.get("submission_message_cursor")
        if (type(started) not in (int, float) or type(prepared) not in (int, float)
                or not 0 < row["created_at"] <= prepared <= started < evidence["expires_at"]
                or type(cursor) is not int or type(floor) is not int or not 0 < floor <= cursor):
            return None
        return started, cursor

    @staticmethod
    def _followup_quote_peers(connection, row, evidence):
        return connection.execute(
            "SELECT * FROM middle_platform_outbound WHERE scope=? AND binding_id=? AND account_id=? "
            "AND conversation_id=? AND action_key!=? AND text=? "
            "AND json_extract(evidence_json,'$.client_id')=? AND json_extract(evidence_json,'$.source_event_id')=? "
            "AND json_extract(evidence_json,'$.quoted_message_id')=? "
            "AND json_extract(evidence_json,'$.purpose')='purchase_followup' "
            "AND json_extract(evidence_json,'$.submission_started_at') IS NOT NULL "
            "AND (COALESCE(json_type(evidence_json,'$.quote_boundary'),'legacy')!='null' "
            "OR json_extract(evidence_json,'$.steps.quote.state')='submitted') LIMIT 65",
            (*[row[field] for field in ROUTE_FIELDS], row["action_key"], row["text"], evidence["client_id"],
             evidence["source_event_id"], evidence["quoted_message_id"]),
        ).fetchall()

    def _confirm_quote(self, key, token, body, settings):
        wait_seconds = max(0, ECHO_WAIT_SECONDS)
        deadline = time.monotonic() + wait_seconds
        while True:
            with closing(self.connect()) as connection:
                connection.execute("PRAGMA busy_timeout=0")
                connection.execute("PRAGMA query_only=ON")
                if self.purpose == ARRIVAL_PURPOSE:
                    connection.execute("BEGIN")
                row = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                         (body["scope"], key)).fetchone()
                if row is None or row["attempt_token"] != token or row["state"] != "unknown":
                    return None
                evidence = json.loads(row["evidence_json"])
                if (tuple(row[field] for field in ROUTE_FIELDS) != settings[0]
                        or evidence.get("source_event_id") != body["source_event_id"]
                        or evidence.get("quoted_message_id") != body["message_id"]
                        or evidence.get("steps", {}).get("quote", {}).get("state") != "unknown"):
                    return None
                echo = self._local_echo(connection, row, evidence)
            if echo is not None:
                return echo if wait_seconds == 0 or time.monotonic() <= deadline else None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(max(0.001, ECHO_POLL_SECONDS), remaining))
            if time.monotonic() >= deadline:
                return None

    def inspect(self, body, authorization):
        if type(self) is WeComTestQuoteExecutor and isinstance(body, dict):
            if body.get("purpose") == NEW_SELLER_PURPOSE:
                return self._executor(WeComTestNewSellerExecutor).inspect(body, authorization)
            if body.get("purpose") == ARRIVAL_PURPOSE:
                return self._executor(WeComTestArrivalExecutor).inspect(body, authorization)
            if body.get("purpose") == FOLLOWUP_PURPOSE:
                return self._executor(WeComTestFollowupExecutor).inspect(body, authorization)
        self.authorize(authorization)
        route = self._settings(inspecting=True)
        if not isinstance(body, dict) or body.keys() != self.inspect_fields:
            raise ChannelExecutionError("invalid_wecom_test_quote_inspect_body")
        try:
            for field in self.inspect_fields - {"expires_at"}:
                _identifier(body[field], field)
            if (not WECOM_EVENT_ID.fullmatch(body["source_event_id"])
                    or body["action_key"] != self._action_key(body)):
                raise ValueError("invalid quote identity")
        except ValueError:
            raise ChannelExecutionError("invalid_wecom_test_quote_inspect_body") from None
        if tuple(body[field] for field in ROUTE_FIELDS) != route:
            raise ChannelExecutionError("wecom_test_quote_route_mismatch", 403)
        with closing(self.connect()) as connection:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                     (body["scope"], body["action_key"])).fetchone()
            if row is None:
                raise ChannelExecutionError("wecom_test_quote_action_not_found", 404)
            evidence = json.loads(row["evidence_json"])
            if (tuple(row[field] for field in ROUTE_FIELDS) != route
                    or not self._inspect_identity(body, evidence)):
                raise ChannelExecutionError("wecom_test_quote_identity_mismatch", 403)
            receipt = self._receipt(row)
            echo = self._local_echo(connection, row, evidence)
            if echo:
                receipt["local_echo"] = echo
                if evidence.get("purpose") == FOLLOWUP_PURPOSE:
                    return receipt
                if (receipt.get("operation") != OPERATION or "purpose" not in evidence
                        and receipt["steps"].get("mention", {}).get("reason") == "configured_disabled"
                        or evidence.get("purpose") in (NEW_SELLER_PURPOSE, ARRIVAL_PURPOSE)
                        and receipt["steps"]["mention"]["reason"] == "configured_disabled"):
                    receipt.update(state="local_echo_confirmed", proof_level="local_echo_confirmed",
                                   reason="wecom_test_quote_local_echo_not_delivery")
                elif receipt["steps"]["quote"]["state"] == "unknown":
                    receipt.update(state="partial", proof_level="local_echo_confirmed",
                                   reason="wecom_test_quote_echo_confirmed_mention_not_sent")
            return receipt

    def send(self, body, authorization):
        if isinstance(body, dict) and "purpose" in body:
            if body["purpose"] == CORRECTION_PURPOSE:
                return self._executor(WeComTestPostingCorrectionExecutor)._send(body, authorization)
            if body["purpose"] == NEW_SELLER_PURPOSE:
                return self._executor(WeComTestNewSellerExecutor)._send(body, authorization)
            if body["purpose"] == ARRIVAL_PURPOSE:
                return self._executor(WeComTestArrivalExecutor)._send(body, authorization)
            if body["purpose"] == FOLLOWUP_PURPOSE:
                return self._executor(WeComTestFollowupExecutor)._send(body, authorization)
            self.authorize(authorization)
            raise ChannelExecutionError("invalid_wecom_test_quote_body")
        return self._send(body, authorization)

    def _executor(self, executor_type):
        return executor_type(self.connect, self.config, lease_authorized=self.lease_authorized,
                             cutoff=self.cutoff, command=self.command, clock=self.clock, environ=self.environ,
                             step_guard=self.step_guard)

    def _send(self, body, authorization):
        self.authorize(authorization)
        settings = self._settings()
        self._validate(body, settings)
        route, client, start = settings
        key = self._action_key(body)
        scope = body["scope"]
        request_hash = _request_hash(body)
        token, now = uuid.uuid4().hex, self.clock()
        options = self._reply_options(body)
        mention_author = options["mention_author"]
        evidence = {"source_event_id": body["source_event_id"], "quoted_message_id": body["message_id"], "client_id": client,
                    "operation": OPERATION if mention_author or options.get("retain_disabled") else "native_quote",
                    "steps": initial_steps(mention_author, quote_enabled=options.get("quote_enabled", True),
                                           retain_disabled=options.get("retain_disabled", False))}
        if mention_author or options.get("retain_disabled"):
            evidence["mention_member_ids"] = [self._mention_sender(body)] if mention_author else []
        if "purpose" in body:
            evidence["purpose"] = body["purpose"]
        if "purpose" not in body and self.configuration_fields <= body.keys():
            evidence["mention_text"] = body["mention_text"]
        if body.get("reason") == "publication_unrelated_promotion" and self.configuration_fields <= body.keys():
            evidence.update(configured_promotion=True, mention_text=body["mention_text"])
        if body.get("reason") == ADVERTISEMENT_CORRECTION:
            evidence.update(configured_advertisement=True, mention_text=body["mention_text"])
        if body.get("purpose") == NEW_SELLER_PURPOSE:
            evidence.update(mention_text=body["mention_text"], expires_at=body["expires_at"])
        if body.get("purpose") == ARRIVAL_PURPOSE:
            evidence.update({field: body[field] for field in (*ARRIVAL_FIELDS, "sender_id", "mention_text", "expires_at")})
        if body.get("purpose") == FOLLOWUP_PURPOSE:
            evidence.update({field: body[field] for field in (*FOLLOWUP_FIELDS, "sender_id", "expires_at")})
            evidence.update(request_hash=request_hash, quote_boundary=None)
        if "purpose" not in body and self.step_guard is not None and self.environ.get(FOLLOWUP_ENABLED) == "true":
            evidence.update(first_request=True, expires_at=body["expires_at"], sender_id=body["sender_id"])
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                       (scope, key)).fetchone()
            if prior:
                if prior["request_hash"] != request_hash or self.purpose == FOLLOWUP_PURPOSE and (
                        json.loads(prior["evidence_json"]).get("expires_at") != body["expires_at"]):
                    raise ChannelExecutionError("wecom_test_quote_identity_conflict", 409)
                return self._receipt(prior)
            self._verify_source(connection, body, client, start)
            connection.execute("INSERT INTO middle_platform_outbound (scope,action_key,binding_id,account_id,conversation_id,"
                               "text,request_hash,state,attempt_token,evidence_json,created_at,updated_at) "
                               "VALUES (?,?,?,?,?,?,?,'sending',?,?,?,?)",
                               (scope, key, *route[1:], body["text"], request_hash, token, json.dumps(evidence), now, now))

        def reverify():
            self.authorize(authorization)
            if self._settings() != settings:
                raise ChannelExecutionError("wecom_test_quote_client_changed", 403)
            with closing(self.connect()) as connection:
                self._verify_source(connection, body, client, start)
                if self.purpose == ARRIVAL_PURPOSE and evidence["steps"]["quote"].get("confirmation") == "local_outbound_echo":
                    row = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                             (scope, key)).fetchone()
                    if row is None or self._competing_quote(connection, row, evidence):
                        raise ChannelExecutionError("wecom_test_arrival_quote_echo_ambiguous", 409)
                elif self.purpose != FOLLOWUP_PURPOSE and evidence["steps"]["quote"].get("confirmation") == "local_outbound_echo":
                    row = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                             (scope, key)).fetchone()
                    if row is None or self._competing_quote(connection, row, evidence, followup_only=True):
                        raise ChannelExecutionError("wecom_test_quote_echo_ambiguous", 409)

        def guarded_command(current_client, operation, data, *, verify):
            step = {11068: "quote", 11069: "mention"}.get(operation)
            if current_client != client or step is None:
                raise ChannelExecutionError("wecom_test_followup_step_invalid", 403)
            verify()
            try:
                allowed = self.step_guard(body, key, step, data, authorization)
            except Exception:
                allowed = False
            if allowed is not True:
                raise ChannelExecutionError("wecom_test_followup_step_denied", 403)
            verify()

            def verify_at_call():
                verify()
                if step == "quote":
                    self._open_quote_boundary(scope, key, token, evidence, body, client, start)

            return self.command(current_client, operation, data, verify=verify_at_call)

        def save(steps):
            evidence["steps"] = steps
            state, reason, proof = combined_result(steps)
            with closing(self.connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                if steps["quote"]["state"] == "unknown" and "submission_started_at" not in evidence:
                    evidence["submission_started_at"] = self.clock()
                    evidence["submission_message_cursor"] = connection.execute(
                        "SELECT COALESCE(MAX(id),0) FROM messages").fetchone()[0]
                updated = connection.execute(
                    "UPDATE middle_platform_outbound SET state=?,error_code=?,proof_level=?,evidence_json=?,updated_at=? "
                    "WHERE scope=? AND action_key=? AND attempt_token=?",
                    (state, reason, proof, json.dumps(evidence), self.clock(), scope, key, token),
                )
                if updated.rowcount != 1:
                    raise ChannelExecutionError("wecom_test_quote_attempt_lost", 409)

        enabled = [step for step in evidence["steps"].values() if step["reason"] != "configured_disabled"]
        if not enabled:
            save(evidence["steps"])
            with closing(self.connect()) as connection:
                return self._receipt(connection.execute(
                    "SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?", (scope, key)).fetchone())
        try:
            profile = self.command(client, 11035, {}, verify=reverify)
            self._verify_profile(profile, body["account_id"], client)
        except ChannelExecutionError as exc:
            enabled[0].update(state="blocked", reason=exc.code)
            save(evidence["steps"])
        except (OSError, ValueError, http.client.HTTPException):
            enabled[0].update(state="blocked", reason="wecom_test_quote_profile_unverified")
            save(evidence["steps"])
        else:
            followup = self.purpose == FOLLOWUP_PURPOSE
            quote_then_mention(guarded_command if followup else self.command, client, conversation_id=body["conversation_id"],
                               message_id=body["message_id"], sender_id=self._mention_sender(body), text=body["text"],
                               verify=reverify, save=save,
                               confirm_quote=None if followup else lambda: self._confirm_quote(key, token, body, settings),
                               **options)
        with closing(self.connect()) as connection:
            return self._receipt(connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                                    (scope, key)).fetchone())


class WeComTestPostingCorrectionExecutor(WeComTestQuoteExecutor):
    fields = WeComTestQuoteExecutor.fields | {"purpose", "reason"}
    configuration_fields = frozenset({"quote_enabled", "mention_enabled", "mention_text"})
    key_prefix = "wecom-posting-correction:"

    def authorize(self, authorization):
        super().authorize(authorization)
        if self.environ.get(CORRECTION_ENABLED) != "true":
            raise ChannelExecutionError("wecom_test_correction_disabled", 403)

    def _validate_content(self, body):
        if (body["purpose"] != CORRECTION_PURPOSE
                or body["reason"] not in ("publication_link_missing", "publication_unrelated_promotion", ADVERTISEMENT_CORRECTION)):
            raise ValueError("invalid posting correction contents")
        if self.configuration_fields <= body.keys():
            for name in ("quote", "mention"):
                text = body["text"] if name == "quote" else body["mention_text"]
                if (not isinstance(text, str) or len(text) > 2000
                        or any(not char.isprintable() and char not in "\r\n\t" for char in text)
                        or body[name + "_enabled"] and not text.strip()):
                    raise ValueError("invalid configured correction contents")
                text.encode("utf-8")
        elif (body["reason"] == ADVERTISEMENT_CORRECTION or body["text"] != CORRECTION_TEXT
                or body.get("mention_author", True) is not True):
            raise ValueError("invalid posting correction contents")

    def _valid_shape(self, body):
        if isinstance(body, dict) and body.keys() == self.fields | self.configuration_fields:
            return type(body["quote_enabled"]) is bool and type(body["mention_enabled"]) is bool
        return super()._valid_shape(body)

    def _reply_options(self, body):
        if self.configuration_fields <= body.keys():
            return {"quote_enabled": body["quote_enabled"], "mention_author": body["mention_enabled"],
                    "mention_text": body["mention_text"], "retain_disabled": True}
        return super()._reply_options(body)


class WeComTestNewSellerExecutor(WeComTestQuoteExecutor):
    fields = WeComTestQuoteExecutor.fields | {"purpose"}
    inspect_fields = WeComTestQuoteExecutor.inspect_fields | {"purpose"}
    key_prefix = NEW_SELLER_PREFIX
    purpose = NEW_SELLER_PURPOSE

    def authorize(self, authorization):
        super().authorize(authorization)
        if self.environ.get(NEW_SELLER_ENABLED) != "true":
            raise ChannelExecutionError("wecom_test_new_seller_disabled", 403)

    def _valid_shape(self, body):
        return (isinstance(body, dict) and body.keys() == self.fields | self.configuration_fields
                and type(body["quote_enabled"]) is bool and type(body["mention_enabled"]) is bool)

    def _validate_content(self, body):
        if body["purpose"] != self.purpose:
            raise ValueError("invalid new seller purpose")
        for name, text in (("quote", body["text"]), ("mention", body["mention_text"])):
            if (not isinstance(text, str) or len(text) > 2000
                    or any(not char.isprintable() and char not in "\r\n\t" for char in text)
                    or body[name + "_enabled"] and not text.strip()):
                raise ValueError("invalid new seller contents")
            text.encode("utf-8")


class WeComTestFollowupExecutor(WeComTestNewSellerExecutor):
    fields = WeComTestNewSellerExecutor.fields | set(FOLLOWUP_FIELDS)
    inspect_fields = WeComTestNewSellerExecutor.inspect_fields | {*FOLLOWUP_FIELDS, "sender_id", "request_hash", "expires_at"}
    key_prefix = FOLLOWUP_PREFIX
    purpose = FOLLOWUP_PURPOSE

    def authorize(self, authorization):
        WeComTestQuoteExecutor.authorize(self, authorization)
        if self.environ.get(FOLLOWUP_ENABLED) != "true" or not callable(self.step_guard):
            raise ChannelExecutionError("wecom_test_followup_disabled", 403)

    def _action_key(self, body):
        if not re.fullmatch(r"[0-9a-f]{64}", body["followup_action_id"]):
            raise ValueError("invalid purchase followup identity")
        return self.key_prefix + body["followup_action_id"]

    def _validate_content(self, body):
        super()._validate_content(body)
        self._action_key(body)
        if (not isinstance(body["claim"], str) or not re.fullmatch(r"[0-9a-f]{32}", body["claim"])
                or not (body["quote_enabled"] or body["mention_enabled"])):
            raise ValueError("invalid purchase followup claim or segments")

    def _inspect_identity(self, body, evidence):
        return (super()._inspect_identity(body, evidence) and type(body["expires_at"]) is int
                and all(evidence.get(field) == body[field] for field in (*FOLLOWUP_FIELDS, "sender_id", "request_hash", "expires_at")))

    def _open_quote_boundary(self, scope, key, token, evidence, body, client, start):
        uncertain = ChannelExecutionError("wecom_test_followup_outbound_unattributed", 409)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                     (scope, key)).fetchone()
            if (row is None or row["attempt_token"] != token or row["state"] != "unknown"
                    or json.loads(row["evidence_json"]) != evidence or evidence["quote_boundary"] is not None):
                raise ChannelExecutionError("wecom_test_quote_attempt_lost", 409)
            self._verify_source(connection, body, client, start)
            peers = self._followup_quote_peers(connection, row, evidence)
            if len(peers) > 64 or any(not self._local_echo(connection, peer, json.loads(peer["evidence_json"])) for peer in peers):
                raise uncertain
            cursor = connection.execute("SELECT COALESCE(MAX(id),0) FROM messages").fetchone()[0]
            now = self.clock()
            boundary = {"attempt": token, "at": now, "cursor": cursor}
            updated_evidence = {**evidence, "quote_boundary": boundary}
            if self._followup_quote_boundary(row, updated_evidence) is None:
                raise uncertain
            connection.execute("UPDATE middle_platform_outbound SET evidence_json=? WHERE scope=? AND action_key=? AND attempt_token=?",
                               (json.dumps(updated_evidence), scope, key, token))
        evidence["quote_boundary"] = boundary

    def _verify_source(self, connection, body, client, start):
        super()._verify_source(connection, body, client, start)
        account, group, binding, scope = (body[field] for field in ("account_id", "conversation_id", "binding_id", "scope"))
        original = connection.execute("SELECT id,send_time FROM messages WHERE conversation_id=? AND account_id=? "
                                      "AND message_id=? AND client_id=?", (group, account, body["message_id"], client)).fetchone()
        uncertain = ChannelExecutionError("wecom_test_followup_outbound_unattributed", 409)
        if not original:
            raise uncertain
        observed = connection.execute(
            "SELECT message_id FROM messages WHERE conversation_id=? AND account_id=? AND client_id=? "
            "AND direction='out' AND conversation_type='group' AND id>? AND send_time>=? LIMIT 65",
            (group, account, client, original["id"], original["send_time"])).fetchall()
        if not observed:
            return
        if len(observed) > 64:
            raise uncertain
        candidates = connection.execute(
            "SELECT * FROM middle_platform_outbound WHERE scope=? AND binding_id=? AND account_id=? AND conversation_id=? "
            "AND created_at>=? AND json_extract(evidence_json,'$.client_id')=? "
            "AND json_extract(evidence_json,'$.submission_started_at') IS NOT NULL LIMIT 65",
            (scope, binding, account, group, original["send_time"], client)).fetchall()
        if len(candidates) > 64:
            raise uncertain
        owners = {}
        for row in candidates:
            evidence = json.loads(row["evidence_json"])
            echo = self._local_echo(connection, row, evidence)
            if echo:
                owners.setdefault(echo["message_id"], []).append((row["action_key"], "quote"))
        if any(len(owners.get(item["message_id"], [])) != 1 for item in observed):
            raise uncertain


class WeComTestArrivalExecutor(WeComTestNewSellerExecutor):
    fields = WeComTestNewSellerExecutor.fields | set(ARRIVAL_FIELDS)
    inspect_fields = WeComTestNewSellerExecutor.inspect_fields | {*ARRIVAL_FIELDS, "sender_id"}
    key_prefix = ARRIVAL_PREFIX
    purpose = ARRIVAL_PURPOSE

    def authorize(self, authorization):
        WeComTestQuoteExecutor.authorize(self, authorization)
        if self.environ.get(ARRIVAL_ENABLED) != "true":
            raise ChannelExecutionError("wecom_test_arrival_disabled", 403)

    def _action_key(self, body):
        if (not re.fullmatch(r"[0-9a-f]{64}", body["arrival_action_key"])
                or not WECOM_EVENT_ID.fullmatch(body["purchase_source_event_id"])):
            raise ValueError("invalid arrival identity")
        return self.key_prefix + body["arrival_action_key"]

    def _mention_sender(self, body):
        return body["purchase_sender_id"]

    def _validate_content(self, body):
        super()._validate_content(body)
        for field in ARRIVAL_FIELDS:
            _identifier(body[field], field)
        self._action_key(body)
        if body["purchase_source_event_id"] == body["source_event_id"] or body["purchase_message_id"] == body["message_id"]:
            raise ValueError("arrival requires two source messages")

    def _inspect_identity(self, body, evidence):
        return (body["purpose"] == self.purpose and super()._inspect_identity(body, evidence)
                and all(evidence.get(field) == body[field] for field in (*ARRIVAL_FIELDS, "sender_id")))

    def _verify_source(self, connection, body, client, start):
        super()._verify_source(connection, body, client, start)
        purchase = {**body, **{field: body["purchase_" + field] for field in SOURCE_FIELDS}}
        super()._verify_source(connection, purchase, client, start)
