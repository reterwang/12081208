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
    _accepted_wecom_source, _identifier, _wecom_id, _wecom_positive_int, _wecom_precise_time,
)
from scrm_wecom_quote_mention import OPERATION, combined_result, initial_steps, quote_then_mention


PATH = "/v1/channel/wecom-test-purchase-quote"
INSPECT_PATH = PATH + "/inspect"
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
                raise ValueError("unverified_wecom_command_response")
    return json.loads(raw)


class WeComTestQuoteExecutor:
    fields = frozenset((*ROUTE_FIELDS, *SOURCE_FIELDS, "text", "expires_at"))
    inspect_fields = frozenset((*ROUTE_FIELDS, "source_event_id", "action_key", "quoted_message_id"))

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
        if (not isinstance(body, dict) or body.keys() not in (self.fields, self.fields | {"mention_author"})
                or "mention_author" in body and type(body["mention_author"]) is not bool):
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
        submission = {"state": "unknown" if interrupted else row["state"], "proof_level": row["proof_level"],
                      "reason": row["error_code"] or ("wecom_test_quote_submission_unknown" if interrupted else "")}
        extra = {}
        if evidence.get("operation") == OPERATION:
            steps = evidence["steps"]
            state, reason, proof = combined_result(steps)
            submission = {"state": state, "reason": reason, "proof_level": proof}
            extra = {"operation": OPERATION, "mention_member_ids": evidence["mention_member_ids"],
                     "steps": {name: {field: step[field] for field in ("command", "state", "proof_level", "reason")}
                               for name, step in steps.items()}}
        return {**{field: row[field] for field in (*ROUTE_FIELDS, "action_key")}, **submission, **extra,
                "source_event_id": evidence["source_event_id"], "quoted_message_id": evidence["quoted_message_id"],
                "submission": submission, "receiver_visible": False, "recipient_read": False}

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
        if row["state"] not in {"unknown", "submitted", "sending", "partial"}:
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
                    or _wecom_positive_int(evidence.get("client_id", client), "client") != client):
                return None
            started = evidence.get("submission_started_at", row["created_at"])
            if (type(started) not in (int, float) or not 0 < row["created_at"] <= started <= self.clock()
                    or original["received_at"] > started
                    or row["state"] == "sending" and "submission_started_at" not in evidence):
                return None
            text = row["text"]
            name = original_data.get("sender_name")
            wrapped = '"' + name + '：\n' + original_data["content"] + '"\n------\n' + text if isinstance(name, str) else text
            candidates = connection.execute(
                "SELECT * FROM messages WHERE conversation_id=? AND account_id=? AND client_id=? "
                "AND sender_id=? AND direction='out' AND event_type=11041 AND conversation_type='group' "
                "AND id>? AND send_time BETWEEN ? AND ? AND json_extract(CASE WHEN json_valid(raw_json) "
                "THEN raw_json ELSE '{}' END,'$.data.quote.display_text') IN (?,?) LIMIT 2",
                (group, account, client, account, original["id"], int(started),
                 started + MAX_REQUEST_LIFETIME, text, wrapped),
            ).fetchall()
            if len(candidates) != 1:
                return None
            echo = candidates[0]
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

    def inspect(self, body, authorization):
        self.authorize(authorization)
        route = self._settings(inspecting=True)
        if not isinstance(body, dict) or body.keys() != self.inspect_fields:
            raise ChannelExecutionError("invalid_wecom_test_quote_inspect_body")
        try:
            for field in self.inspect_fields:
                _identifier(body[field], field)
            if (not WECOM_EVENT_ID.fullmatch(body["source_event_id"])
                    or body["action_key"] != KEY_PREFIX + body["source_event_id"].removeprefix(WECOM_EVENT_PREFIX)):
                raise ValueError("invalid quote identity")
        except ValueError:
            raise ChannelExecutionError("invalid_wecom_test_quote_inspect_body") from None
        if tuple(body[field] for field in ROUTE_FIELDS) != route:
            raise ChannelExecutionError("wecom_test_quote_route_mismatch", 403)
        with closing(self.connect()) as connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                     (body["scope"], body["action_key"])).fetchone()
            if row is None:
                raise ChannelExecutionError("wecom_test_quote_action_not_found", 404)
            evidence = json.loads(row["evidence_json"])
            if (tuple(row[field] for field in ROUTE_FIELDS) != route
                    or any(evidence.get(field) != body[field] for field in ("source_event_id", "quoted_message_id"))):
                raise ChannelExecutionError("wecom_test_quote_identity_mismatch", 403)
            receipt = self._receipt(row)
            echo = self._local_echo(connection, row, evidence)
            if echo:
                receipt["local_echo"] = echo
                if receipt.get("operation") != OPERATION:
                    receipt.update(state="local_echo_confirmed", proof_level="local_echo_confirmed",
                                   reason="wecom_test_quote_local_echo_not_delivery")
                elif receipt["steps"]["quote"]["state"] == "unknown":
                    receipt.update(state="partial", proof_level="local_echo_confirmed",
                                   reason="wecom_test_quote_echo_confirmed_mention_not_sent")
            return receipt

    def send(self, body, authorization):
        self.authorize(authorization)
        settings = self._settings()
        self._validate(body, settings)
        route, client, start = settings
        key = KEY_PREFIX + body["source_event_id"].removeprefix(WECOM_EVENT_PREFIX)
        scope = body["scope"]
        canonical = json.dumps({field: body[field] for field in self.fields - {"expires_at"}}, sort_keys=True)
        if body.get("mention_author") is True:
            canonical = json.dumps({**{field: body[field] for field in self.fields - {"expires_at"}},
                                    "mention_author": True}, sort_keys=True)
        request_hash = hashlib.sha256(canonical.encode()).hexdigest()
        token, now = uuid.uuid4().hex, self.clock()
        evidence = {"source_event_id": body["source_event_id"], "quoted_message_id": body["message_id"], "client_id": client}
        if body.get("mention_author") is True:
            steps = initial_steps()
            steps["quote"].update(state="unknown", reason="native_quote_submission_unknown")
            evidence.update(operation=OPERATION, mention_member_ids=[body["sender_id"]], steps=steps)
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
                               (scope, key, *route[1:], body["text"], request_hash, token, json.dumps(evidence), now, now))

        def reverify():
            self.authorize(authorization)
            if self._settings() != settings:
                raise ChannelExecutionError("wecom_test_quote_client_changed", 403)
            with closing(self.connect()) as connection:
                self._verify_source(connection, body, client, start)

        def save_steps(steps):
            evidence["steps"] = steps
            if "response" in steps["quote"]:
                evidence["submission_response"] = steps["quote"]["response"]
            with closing(self.connect()) as connection, connection:
                connection.execute("UPDATE middle_platform_outbound SET evidence_json=?,updated_at=? "
                                   "WHERE scope=? AND action_key=? AND attempt_token=? AND state='sending'",
                                   (json.dumps(evidence), self.clock(), scope, key, token))

        state, reason, proof = "unknown", "wecom_test_quote_submission_unknown", "none"
        try:
            profile = self.command(client, 11035, {}, verify=reverify)
            self._verify_profile(profile, body["account_id"], client)
            evidence["submission_started_at"] = self.clock()
            with closing(self.connect()) as connection, connection:
                connection.execute("UPDATE middle_platform_outbound SET evidence_json=? "
                                   "WHERE scope=? AND action_key=? AND attempt_token=? AND state='sending'",
                                   (json.dumps(evidence), scope, key, token))
            if body.get("mention_author") is True:
                steps = quote_then_mention(self.command, client, conversation_id=body["conversation_id"],
                    message_id=body["message_id"], sender_id=body["sender_id"], text=body["text"],
                    verify=reverify, save=save_steps)
                state, reason, proof = combined_result(steps)
            else:
                response = self.command(client, 11068, {"conversation_id": body["conversation_id"], "text": body["text"],
                                                        "message_id": body["message_id"]}, verify=reverify)
                evidence["submission_response"] = response
                if (MiddlePlatformExecutor._wecom_submitted(response) and response.get("type", 11068) in (11068, "11068")
                        and ("client" not in response or _wecom_positive_int(response["client"], "client") == client)):
                    state, reason, proof = "submitted", "", "submission"
        except ChannelExecutionError as exc:
            state, reason = "blocked", exc.code
            if body.get("mention_author") is True:
                evidence["steps"]["quote"].update(state="blocked", reason=reason)
        except (OSError, ValueError, http.client.HTTPException):
            pass
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE middle_platform_outbound SET state=?,error_code=?,proof_level=?,evidence_json=?,updated_at=? "
                               "WHERE scope=? AND action_key=? AND attempt_token=?",
                               (state, reason, proof, json.dumps(evidence), self.clock(), scope, key, token))
            return self._receipt(connection.execute("SELECT * FROM middle_platform_outbound WHERE scope=? AND action_key=?",
                                                    (scope, key)).fetchone())
