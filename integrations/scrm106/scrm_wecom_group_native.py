"""Explicitly permitted quote purposes over a verified external contract."""

import hmac
import json
import os
import re
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scrm_middle_platform import (ChannelExecutionError, _accepted_wecom_source, _identifier,
                                  _reject_automatic_followup_key, _wecom_id, _wecom_positive_int, _wecom_precise_time, _wecom_source_id)
from scrm_manual_group_send import _technical_target


PATH = "/v1/channel/wecom-group-native"
PREFIX = "MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_"
ADDRESS = ("scope", "account_id", "binding_id", "group_id")
PURPOSE = "first_lookup_empty"
NEW_SELLER_PURPOSE = "new_seller"
MATCHED_PURPOSE = "first_lookup_matched"
ARRIVAL_PURPOSE = "same_day_arrival"
CORRECTION_PURPOSE = "posting_publication_correction"
CORRECTION_TEXT = "老板，这条商品帖不满足我们的要求，请重新发送。"
OPERATION = "native_quote"
MATCHED_OPERATION = "native_mention_and_quote"
TRANSPORT = "scrm_wecom_native"
KEY = re.compile(r"[0-9a-f]{64}")
RECEIPT = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


class NativeGroupQuote:
    def __init__(self, connect, read_only, identity, probe, lock, *, provider=None, matched_provider=None,
                 target_reader=None, arrival_provider=None, arrival_target_reader=None, correction_provider=None,
                 correction_target_reader=None, clock=time.time, environ=None):
        self.connect, self.read_only, self.identity, self.probe = connect, read_only, identity, probe
        self.lock, self.provider, self.clock = lock, provider, clock
        self.matched_provider, self.target_reader = matched_provider, target_reader
        self.arrival_provider, self.arrival_target_reader = arrival_provider, arrival_target_reader
        self.correction_provider, self.correction_target_reader = correction_provider, correction_target_reader
        self.environ = os.environ if environ is None else environ

    def authorize(self, authorization):
        if self.environ.get(PREFIX + "ENABLED") != "true":
            raise ChannelExecutionError("native_quote_disabled", 403)
        try:
            path = Path(self.environ.get(PREFIX + "KEY_FILE", ""))
            if not path.is_absolute():
                raise ValueError
            with path.open("rb") as stream:
                raw = stream.read(513)
            key = raw.decode("ascii").strip()
            if len(raw) > 512 or not re.fullmatch(r"[!-~]{32,256}", key):
                raise ValueError
            if key in (self.environ.get(name, "").strip() for name in ("MIDDLE_PLATFORM_API_KEY", "MIDDLE_PLATFORM_EXECUTOR_KEY")):
                raise ValueError
            _reject_automatic_followup_key(self.environ, key, key_file=path)
            for name in ("MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE", "MIDDLE_PLATFORM_MANUAL_GROUP_NOTICE_KEY_FILE",
                         "MIDDLE_PLATFORM_OPERATOR_KEY_FILE"):
                if not self.environ.get(name):
                    continue
                other = Path(self.environ[name])
                if other.resolve() == path.resolve():
                    raise ValueError
                if other.is_absolute() and other.is_file():
                    with other.open("rb") as stream:
                        if stream.read(513).strip() == key.encode("ascii"):
                            raise ValueError
        except (OSError, ValueError, UnicodeError):
            raise ChannelExecutionError("native_quote_key_unavailable", 401) from None
        if not isinstance(authorization, str) or not authorization.isascii() or not hmac.compare_digest(authorization, "Bearer " + key):
            raise ChannelExecutionError("native_quote_unauthorized", 401)
        return key

    @staticmethod
    def _route(route):
        if not isinstance(route, dict) or route.keys() != set(ADDRESS):
            raise ValueError
        for field in ADDRESS:
            _identifier(route[field], field)
        if not route["group_id"].startswith("R:") or len(route["group_id"]) <= 2:
            raise ValueError

    @staticmethod
    def _valid_contract(contract):
        return (isinstance(contract, dict) and contract.keys() == {"source", "domain", "version"}
            and contract["domain"] in ("synthetic", "provider_verified")
            and all(isinstance(contract[field], str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", contract[field])
                    for field in ("source", "version")))

    def _provider(self, expected=None, *, purpose=PURPOSE):
        reader = (self.correction_provider if purpose == CORRECTION_PURPOSE else self.arrival_provider
            if purpose == ARRIVAL_PURPOSE else self.matched_provider if purpose == MATCHED_PURPOSE else self.provider)
        provider = reader() if callable(reader) else None
        if (not isinstance(provider, dict) or provider.keys() != {"sender", "verifier", "contract"}
                or not callable(provider["sender"]) or not callable(provider["verifier"])
                or not self._valid_contract(provider["contract"])):
            raise ChannelExecutionError("native_quote_provider_contract_unverified", 503)
        if expected is not None and provider["contract"] != expected:
            raise ChannelExecutionError("native_quote_contract_changed", 409)
        return {**provider, "contract": dict(provider["contract"])}

    def _purpose(self, purpose):
        if (purpose not in (PURPOSE, NEW_SELLER_PURPOSE, MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE) or purpose == NEW_SELLER_PURPOSE
                and self.environ.get(PREFIX + "NEW_SELLER_ENABLED") != "true" or purpose == MATCHED_PURPOSE
                and self.environ.get(PREFIX + "MATCHED_ENABLED") != "true" or purpose == ARRIVAL_PURPOSE
                and self.environ.get(PREFIX + "ARRIVAL_ENABLED") != "true" or purpose == CORRECTION_PURPOSE
                and self.environ.get(PREFIX + "CORRECTION_ENABLED") != "true"):
            raise ChannelExecutionError("native_quote_purpose_not_supported", 403)

    @staticmethod
    def _target_fields(target, *, member_only=False):
        fields = {"member_id", "membership_id", "target_epoch", "target_revision", "target_proof"}
        if not member_only:
            fields.add("merchant_id")
        if not isinstance(target, dict) or target.keys() != fields:
            raise ValueError
        for field in fields - {"target_revision", "target_proof"}:
            _identifier(target[field], field)
        proof = target["target_proof"]
        source_fields = {"roster_source", "mentions_source"} | (set() if member_only else {"identity_source"})
        if (not isinstance(target["target_revision"], str) or not KEY.fullmatch(target["target_revision"])
                or not isinstance(proof, dict) or proof.keys() != source_fields | {"roster_digest", "mentions_digest"}
                or any(not isinstance(proof[field], str) or not KEY.fullmatch(proof[field])
                    for field in ("roster_digest", "mentions_digest"))):
            raise ValueError
        for field in source_fields:
            source = proof[field]
            fields = {"id", "domain", "version"} | ({"dataset_id"} if isinstance(source, dict) and source.get("domain") == "synthetic" else set())
            if (not isinstance(source, dict) or source.keys() != fields or source.get("domain") not in ("synthetic", "provider")
                    or any(not isinstance(source[name], str) or not RECEIPT.fullmatch(source[name]) for name in fields - {"domain"})):
                raise ValueError

    def _technical(self, route, *, purpose=MATCHED_PURPOSE):
        reader = (self.correction_target_reader if purpose == CORRECTION_PURPOSE else self.arrival_target_reader
            if purpose == ARRIVAL_PURPOSE else self.target_reader)
        reason = "native_correction" if purpose == CORRECTION_PURPOSE else "native_arrival" if purpose == ARRIVAL_PURPOSE else "native_matched"
        if not callable(reader):
            raise ChannelExecutionError(reason + "_target_reader_missing", 503)
        try:
            value = reader(dict(route))
            if value is None:
                raise ChannelExecutionError(reason + "_target_reader_missing", 503)
            return _technical_target(value, route, self.clock())
        except ChannelExecutionError:
            raise
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise ChannelExecutionError(reason + "_target_unverified", 403) from None

    def _sources_and_target(self, connection, body, session):
        if body["purpose"] not in (MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE):
            self._source(connection, body, session)
            return
        route, target = body["action"]["route"], body["decision"]["target"]
        first = self._technical(route, purpose=body["purpose"])
        self._source(connection, body, session)
        members, permissions, stable = self._technical(route, purpose=body["purpose"])
        if (first[2] != stable or any(target["target_proof"][field] != value for field, value in stable.items())
                or members.get(target["member_id"], {}).get("membership_id") != target["membership_id"]
                or permissions.get(target["member_id"], {}).get("mentionable") is not True):
            reason = "native_correction" if body["purpose"] == CORRECTION_PURPOSE else "native_arrival" if body["purpose"] == ARRIVAL_PURPOSE else "native_matched"
            raise ChannelExecutionError(reason + "_target_changed", 409)

    @classmethod
    def _correction_decision(cls, decision, quote):
        if (not isinstance(decision, dict) or decision.keys() != {"kind", "source_event_id", "violation_reason",
                "record_version", "authorization", "target"} or decision["kind"] != CORRECTION_PURPOSE
                or decision["source_event_id"] != quote["event_id"]
                or decision["violation_reason"] not in ("publication_link_missing", "publication_unrelated_promotion")
                or type(decision["record_version"]) is not int or decision["record_version"] < 1):
            raise ValueError
        authorization = decision["authorization"]
        fields = {"route_epoch", "patrol_activation_id", "reminder_activation_id", "roster_version", "membership_id", "process_activation"}
        if (not isinstance(authorization, dict) or authorization.keys() != fields
                or type(authorization["roster_version"]) is not int or authorization["roster_version"] < 1):
            raise ValueError
        for field in fields - {"roster_version"}:
            _identifier(authorization[field], field)
        target = decision["target"]
        cls._target_fields(target, member_only=True)
        if (target["target_epoch"] != authorization["route_epoch"] or target["membership_id"] != authorization["membership_id"]
                or target["member_id"] != quote["sender_id"]):
            raise ValueError

    @staticmethod
    def _new_seller_decision(decision, quote):
        if (not isinstance(decision, dict) or decision.keys() != {"kind", "trigger_event_id", "merchant_id",
                "membership_epoch", "first_event_id", "day", "window", "settings_version", "reply_text_version",
                "evidence_revision"} or decision["kind"] != NEW_SELLER_PURPOSE
                or decision["trigger_event_id"] != quote["event_id"]
                or decision["first_event_id"] == quote["event_id"]
                or type(decision["day"]) is not int or not 2 <= decision["day"] <= 14
                or type(decision["settings_version"]) is not int or decision["settings_version"] < 0
                or not isinstance(decision["evidence_revision"], str) or not KEY.fullmatch(decision["evidence_revision"])):
            raise ValueError
        for field in ("merchant_id", "first_event_id"):
            _identifier(decision[field], field)
        if (not isinstance(decision["membership_epoch"], str)
                or not RECEIPT.fullmatch(decision["membership_epoch"])):
            raise ValueError
        window = decision["window"]
        if (not isinstance(window, dict) or window.keys() != {"first_day", "last_day"}
                or any(type(window[field]) is not int for field in window)
                or not 2 <= window["first_day"] <= decision["day"] <= window["last_day"] <= 14):
            raise ValueError

    @classmethod
    def _validate(cls, body):
        try:
            if (not isinstance(body, dict) or body.keys() != {"purpose", "action", "decision", "contract"}
                    or body["purpose"] not in (PURPOSE, NEW_SELLER_PURPOSE, MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE) or not cls._valid_contract(body["contract"])):
                raise ValueError
            action, decision = body["action"], body["decision"]
            correction = body["purpose"] == CORRECTION_PURPOSE
            combined = body["purpose"] in (MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE)
            if (not isinstance(action, dict) or action.keys() != {"action_key", "route", "operation", "mention_member_ids", "quote", "text"}
                    or not isinstance(action["action_key"], str) or not KEY.fullmatch(action["action_key"])
                    or action["operation"] != (MATCHED_OPERATION if combined else OPERATION)):
                raise ValueError
            cls._route(action["route"])
            quote = action["quote"]
            if not isinstance(quote, dict) or quote.keys() != {"event_id", "message_id", "sender_id", "text"}:
                raise ValueError
            for field in ("event_id", "message_id", "sender_id"):
                _identifier(quote[field], field)
            route = action["route"]
            if quote["event_id"] != _wecom_source_id(route["binding_id"], route["account_id"], route["group_id"], quote["message_id"]):
                raise ValueError
            for text, limit in ((action["text"], 2000), (quote["text"], 10000)):
                if (not isinstance(text, str) or not 0 < len(text.strip()) <= limit or len(text) > limit
                        or any(not char.isprintable() and char not in "\r\n\t" for char in text)):
                    raise ValueError
            matched = body["purpose"] == MATCHED_PURPOSE
            if body["purpose"] in (PURPOSE, MATCHED_PURPOSE):
                fields = {"kind", "purchase_event_id", "condition_version", "settings_version", "reply_text_version"}
                if (not isinstance(decision, dict) or decision.keys() != fields | ({"target"} if matched else set())
                        or decision["kind"] != ("matched" if matched else "empty")
                        or not matched and decision["purchase_event_id"] != quote["event_id"]
                        or type(decision["condition_version"]) is not int or decision["condition_version"] < 1
                        or type(decision["settings_version"]) is not int or decision["settings_version"] < 0):
                    raise ValueError
            elif body["purpose"] == ARRIVAL_PURPOSE:
                if (not isinstance(decision, dict) or decision.keys() != {"kind", "purchase_event_id", "arrival_event_id",
                        "condition_version", "reply_text_version", "target"} or decision["kind"] != ARRIVAL_PURPOSE
                        or type(decision["condition_version"]) is not int or decision["condition_version"] < 1
                        or decision["purchase_event_id"] in (decision["arrival_event_id"], quote["event_id"])):
                    raise ValueError
                _identifier(decision["arrival_event_id"], "arrival_event_id")
            elif correction:
                cls._correction_decision(decision, quote)
                if action["text"] != CORRECTION_TEXT:
                    raise ValueError
            else:
                cls._new_seller_decision(decision, quote)
            if combined and not correction:
                _identifier(decision["purchase_event_id"], "purchase_event_id")
                cls._target_fields(decision["target"])
            if action["mention_member_ids"] != ([decision["target"]["member_id"]] if combined else []):
                raise ValueError
            if not correction:
                version = decision["reply_text_version"]
                if (not isinstance(version, dict) or version.keys() != {"group", "global"}
                        or type(version["group"]) is not int or version["group"] < 0
                        or version["global"] is not None and (type(version["global"]) is not int or version["global"] < 0)):
                    raise ValueError
        except (ValueError, TypeError, KeyError):
            raise ChannelExecutionError("native_quote_invalid_fields", 400) from None

    def _current_identity(self, route, authorization):
        self.authorize(authorization)
        if route["group_id"] != self.environ.get(PREFIX + "GROUP"):
            raise ChannelExecutionError("native_quote_route_not_allowed", 403)
        expected, session = self.identity()
        if tuple(route[field] for field in ADDRESS) != expected:
            raise ChannelExecutionError("native_quote_route_mismatch", 403)
        return session

    def _current(self, route, authorization, purpose=PURPOSE):
        session = self._current_identity(route, authorization)
        self._provider(purpose=purpose)
        return session

    def _check(self, route, authorization, purpose=PURPOSE):
        session = self._current(route, authorization, purpose)
        if self.probe(session, route["account_id"]) is not True:
            raise ChannelExecutionError("native_quote_client_offline", 403)
        if self._current(route, authorization, purpose) != session:
            raise ChannelExecutionError("native_quote_identity_changed", 403)
        return session

    def _source(self, connection, request, session):
        route, quote = request["action"]["route"], request["action"]["quote"]
        start = max(session[1], session[2], session[4])
        source = _accepted_wecom_source(connection, quote["event_id"], scope=route["scope"], binding=route["binding_id"],
                                        account=route["account_id"], group=route["group_id"], start_at=start)
        error = ChannelExecutionError("native_quote_source_unverified", 403)
        if (not source or any(source.get(field) != quote[field] for field in ("event_id", "message_id", "sender_id"))
                or source["occurred_at"] > self.clock() or source["content"].get("text") != quote["text"]
                or source["content"].get("media") or source["content"].get("wecom_posting") != {"quote_status": "none"}):
            raise error
        if request["purpose"] == NEW_SELLER_PURPOSE:
            decision = request["decision"]
            first = _accepted_wecom_source(connection, decision["first_event_id"], scope=route["scope"],
                binding=route["binding_id"], account=route["account_id"], group=route["group_id"], start_at=start)
            if (not first or first.get("sender_id") != quote["sender_id"] or first["occurred_at"] >= source["occurred_at"]
                    or first["content"].get("media")
                    or first["content"].get("wecom_posting") != {"quote_status": "none"}):
                raise error
            zone = timezone(timedelta(hours=8))
            first_day = datetime.fromtimestamp(first["occurred_at"], zone).date()
            day = (datetime.fromtimestamp(source["occurred_at"], zone).date() - first_day).days + 1
            if day != decision["day"] or (datetime.fromtimestamp(self.clock(), zone).date() - first_day).days + 1 > decision["window"]["last_day"]:
                raise error
        rows = connection.execute("SELECT message_id,server_id,sender_id,receiver_id,client_id,conversation_type,"
            "event_type,direction,send_time,received_at,raw_json FROM messages WHERE conversation_id=? AND account_id=? "
            "AND (message_id=? OR server_id=?) LIMIT 2", (route["group_id"], route["account_id"], quote["message_id"], quote["message_id"])).fetchall()
        if (len(rows) != 1 or tuple(rows[0])[:9] != (quote["message_id"], quote["message_id"], quote["sender_id"],
                route["account_id"], session[0], "group", 11041, "in", source["occurred_at"])
                or type(rows[0]["received_at"]) is not int or not 0 <= rows[0]["received_at"] - source["occurred_at"] <= 30):
            raise error
        try:
            raw = json.loads(rows[0]["raw_json"])
            data = raw["data"]
            if (raw.get("channel") == "personal" or type(raw["type"]) is not int or raw["type"] != 11041
                    or _wecom_positive_int(raw["client"], "client") != session[0] or data["conversation_id"] != route["group_id"]
                    or data.get("direction") not in (None, "in") or _wecom_id(data["sender"], "sender") != quote["sender_id"]
                    or _wecom_id(data["receiver"], "account") != route["account_id"]
                    or _wecom_id(data["server_id"], "message_id") != quote["message_id"]
                    or _wecom_precise_time(data["send_time"]) // 1000 != source["occurred_at"]
                    or type(data["content_type"]) is not int or data["content_type"] not in (0, 2)
                    or "quote" in data or data.get("reply_conversation_id", route["group_id"]) != route["group_id"]
                    or data["content"] != quote["text"] or any(layer.get(field, False) not in (False, None, "0")
                        for layer in (raw, data) for field in ("history", "is_history", "backfill", "is_offline", "is_replay"))):
                raise error
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise error from None
        if request["purpose"] != CORRECTION_PURPOSE:
            pending = connection.execute("SELECT 1 FROM middle_platform_source_outbox WHERE scope=? AND binding_id=? "
                "AND account_id=? AND conversation_id=? AND direction='in' AND status!='accepted' "
                "AND json_extract(payload_json,'$.content.wecom_posting.quote_status')='linked' "
                "AND json_extract(payload_json,'$.content.wecom_posting.quoted_message_id')=? "
                "AND json_extract(payload_json,'$.sender_id')!=? AND json_extract(payload_json,'$.occurred_at')>=? LIMIT 1",
                (*[route[field] for field in ("scope", "binding_id", "account_id", "group_id")], quote["message_id"],
                 quote["sender_id"], source["occurred_at"])).fetchone()
            if pending:
                raise ChannelExecutionError("native_quote_reply_handoff_pending", 409)
        if request["purpose"] in (MATCHED_PURPOSE, ARRIVAL_PURPOSE):
            decision = request["decision"]
            purchase = _accepted_wecom_source(connection, decision["purchase_event_id"], scope=route["scope"],
                binding=route["binding_id"], account=route["account_id"], group=route["group_id"], start_at=start)
            if not purchase or purchase.get("sender_id") != decision["target"]["member_id"]:
                raise ChannelExecutionError("native_arrival_purchase_source_unverified" if request["purpose"] == ARRIVAL_PURPOSE
                    else "native_matched_purchase_source_unverified", 403)
            self._source(connection, {**request, "purpose": PURPOSE, "action": {**request["action"], "quote": {
                **{field: purchase[field] for field in ("event_id", "message_id", "sender_id")},
                "text": purchase["content"].get("text")}}}, session)
            if request["purpose"] == ARRIVAL_PURPOSE:
                arrival = _accepted_wecom_source(connection, decision["arrival_event_id"], scope=route["scope"],
                    binding=route["binding_id"], account=route["account_id"], group=route["group_id"], start_at=start)
                now = self.clock()
                zone = timezone(timedelta(hours=8))
                if (not arrival or not purchase["occurred_at"] < arrival["occurred_at"] <= now
                        or datetime.fromtimestamp(purchase["occurred_at"], zone).date() != datetime.fromtimestamp(arrival["occurred_at"], zone).date()
                        or datetime.fromtimestamp(arrival["occurred_at"], zone).date() != datetime.fromtimestamp(now, zone).date()):
                    raise ChannelExecutionError("native_arrival_trigger_source_unverified", 403)
                if arrival["event_id"] != quote["event_id"]:
                    self._source(connection, {**request, "purpose": PURPOSE, "action": {**request["action"], "quote": {
                        **{field: arrival[field] for field in ("event_id", "message_id", "sender_id")},
                        "text": arrival["content"].get("text")}}}, session)

    @staticmethod
    def _read(connection, key):
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wecom_native_quotes'").fetchone():
            return None, None
        row = connection.execute("SELECT request_json,receipt_json FROM wecom_native_quotes WHERE action_key=?", (key,)).fetchone()
        return (json.loads(row[0]), json.loads(row[1])) if row else (None, None)

    def get(self, body, authorization):
        self.authorize(authorization)
        try:
            if not isinstance(body, dict) or body.keys() not in (set(ADDRESS) | {"purpose", "operation"}, set(ADDRESS) | {"action_key"}):
                raise ValueError
            route = {field: body[field] for field in ADDRESS}
            self._route(route)
            if "action_key" in body:
                if not isinstance(body["action_key"], str) or not KEY.fullmatch(body["action_key"]):
                    raise ValueError
            elif (body["purpose"] not in (PURPOSE, NEW_SELLER_PURPOSE, MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE)
                    or body["operation"] != (MATCHED_OPERATION if body["purpose"] in (MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE) else OPERATION)):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise ChannelExecutionError("native_quote_invalid_fields", 400) from None
        if "action_key" in body:
            with closing(self.read_only()) as connection:
                request, receipt = self._read(connection, body["action_key"])
            if request is None or request["action"]["route"] != route:
                raise ChannelExecutionError("native_quote_not_found", 404)
            return receipt
        with self.lock:
            self._purpose(body["purpose"])
            session = self._check(route, authorization, body["purpose"])
            if body["purpose"] in (MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE):
                self._technical(route, purpose=body["purpose"])
            contract = self._provider(purpose=body["purpose"])["contract"]
            if body["purpose"] == CORRECTION_PURPOSE:
                if self._current_identity(route, authorization) != session:
                    raise ChannelExecutionError("native_quote_identity_changed", 403)
                self._purpose(body["purpose"])
        return {"route": route, "operations": [body["operation"]], "purposes": [body["purpose"]], "transport": TRANSPORT,
                "contract": contract, "receiver_visible": False}

    def send(self, body, authorization):
        secret = self.authorize(authorization)
        try:
            key = body["action"]["action_key"]
            if not isinstance(key, str) or not KEY.fullmatch(key):
                raise ValueError
        except (TypeError, KeyError, ValueError):
            raise ChannelExecutionError("native_quote_invalid_fields", 400) from None
        with self.lock:
            with closing(self.connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                previous, receipt = self._read(connection, key)
                if previous is not None:
                    if json.dumps(previous, sort_keys=True, separators=(",", ":")) != json.dumps(body, sort_keys=True, separators=(",", ":")):
                        raise ChannelExecutionError("native_quote_action_conflict", 409)
                    return receipt
                self._validate(body)
                self._purpose(body["purpose"])
                action = body["action"]
                session = self._check(action["route"], authorization, body["purpose"])
                self._sources_and_target(connection, body, session)
                self._purpose(body["purpose"])
                if body["purpose"] in (MATCHED_PURPOSE, ARRIVAL_PURPOSE) and self._check(action["route"], authorization, body["purpose"]) != session:
                    raise ChannelExecutionError("native_quote_identity_changed", 403)
                self._provider(body["contract"], purpose=body["purpose"])
                receipt = {"id": key, "action_key": key, "request": body, "status": "unknown", "receiver_visible": False,
                    "reason": "native_quote_submission_uncertain", "receipt_id": None, "transport": TRANSPORT,
                    "contract": dict(body["contract"]), "reserved_at": self.clock(), "result_at": None}
                connection.execute("CREATE TABLE IF NOT EXISTS wecom_native_quotes "
                    "(action_key TEXT PRIMARY KEY,request_json TEXT NOT NULL,receipt_json TEXT NOT NULL)")
                connection.execute("INSERT INTO wecom_native_quotes VALUES (?,?,?)", (key, json.dumps(body), json.dumps(receipt)))
            try:
                if self._check(action["route"], authorization, body["purpose"]) != session:
                    raise ChannelExecutionError("native_quote_identity_changed", 403)
                if body["purpose"] == CORRECTION_PURPOSE:
                    provider = self._provider(body["contract"], purpose=body["purpose"])
                    with closing(self.read_only()) as connection:
                        self._sources_and_target(connection, body, session)
                        provider = self._provider(body["contract"], purpose=body["purpose"])
                        if self._current_identity(action["route"], authorization) != session:
                            raise ChannelExecutionError("native_quote_identity_changed", 403)
                        self._purpose(body["purpose"])
                        self._source(connection, body, session)
                else:
                    with closing(self.read_only()) as connection:
                        self._sources_and_target(connection, body, session)
                    self._purpose(body["purpose"])
                    if body["purpose"] in (MATCHED_PURPOSE, ARRIVAL_PURPOSE) and self._check(action["route"], authorization, body["purpose"]) != session:
                        raise ChannelExecutionError("native_quote_identity_changed", 403)
                    provider = self._provider(body["contract"], purpose=body["purpose"])
                    if body["purpose"] in (MATCHED_PURPOSE, ARRIVAL_PURPOSE):
                        with closing(self.read_only()) as connection:
                            self._source(connection, body, session)
            except ChannelExecutionError as error:
                receipt.update(status="not_sent", reason=error.code)
            else:
                try:
                    raw = provider["sender"](session, body)
                    verdict = provider["verifier"](raw, session, body)
                    if (isinstance(verdict, dict)
                            and json.dumps(verdict.get("request"), sort_keys=True, separators=(",", ":")) == json.dumps(body, sort_keys=True, separators=(",", ":"))
                            and type(verdict.get("client_id")) is type(session[0]) and verdict.get("client_id") == session[0]
                            and verdict.get("contract") == receipt["contract"] and verdict.get("status") in ("submitted", "failed")
                            and isinstance(verdict.get("receipt_id"), str) and RECEIPT.fullmatch(verdict["receipt_id"])
                            and secret not in verdict["receipt_id"]):
                        receipt.update(status=verdict["status"], receipt_id=verdict["receipt_id"],
                            reason="native_quote_delivery_unverified" if verdict["status"] == "submitted" else "native_quote_provider_rejected")
                    else:
                        receipt["reason"] = "native_quote_provider_receipt_unverified"
                except Exception:
                    receipt["reason"] = "native_quote_provider_outcome_unknown"
            receipt["result_at"] = self.clock()
            with closing(self.connect()) as connection, connection:
                connection.execute("UPDATE wecom_native_quotes SET receipt_json=? WHERE action_key=?", (json.dumps(receipt), key))
            return receipt
