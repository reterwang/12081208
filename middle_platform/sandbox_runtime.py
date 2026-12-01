"""Explicitly enabled acceptance runtime over the real trade engine and Hub."""
from __future__ import annotations

import contextvars
import hashlib
import io
import json
import math
import re
import sqlite3
import threading
import time
import uuid
import urllib.error
import urllib.request
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from flask import jsonify, request, send_file

from .business import TradeService
from .config import read_secret
from .contracts import IntegrationUnavailable, JsonEndpoint
from .inbound import sandbox_product_reference
from .media import ScopedImageResolver
from .recognition import CloudCustomerService, ControlledRecognizer, TradeRecognizer
from .store import TradeConflict, TradeStore


TRACE_CONTEXT = contextvars.ContextVar("sandbox_trace", default={})


def valid_run_id(run_id):
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{number}" for number in range(1, 10)), *(f"LPT{number}" for number in range(1, 10))}
    return (isinstance(run_id, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,89}", run_id)
            and not run_id.endswith(".") and run_id.split(".")[0].upper() not in reserved)


class SandboxSourceEndpoint(JsonEndpoint):
    def request(self, method, path, body):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, request, response, code, message, headers, new_url):
                return None
        token = read_secret(self.key_file)
        if len(token) < 32:
            raise IntegrationUnavailable("sandbox source credential unavailable")
        outgoing = urllib.request.Request(self.url + path, method=method,
            data=json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
            with opener.open(outgoing, timeout=self.timeout) as response:
                raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise IntegrationUnavailable("sandbox source response exceeds budget")
            return json.loads(raw)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            if status == 409:
                raise TradeConflict("source event identity conflict") from None
            if status == 403:
                raise PermissionError("source scope rejected") from None
            if status == 400:
                raise ValueError("source event rejected") from None
            raise IntegrationUnavailable("sandbox source request was not accepted") from None
        except (OSError, ValueError, urllib.error.URLError) as error:
            raise IntegrationUnavailable("sandbox source response unconfirmed") from error


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


class SandboxClock:
    """Persist an advancing business clock without changing the host or Hub clock."""

    def __init__(self, path, initial=None):
        self.path = Path(path)
        self.lock = threading.RLock()
        if not self.path.exists():
            initial = time.time() if initial is None else float(initial)
            if not math.isfinite(initial) or initial < 0:
                raise ValueError("invalid initial business time")
            write_json(self.path, {"business": initial, "real": time.time()})
        self.anchor = json.loads(self.path.read_text(encoding="utf-8"))
        self.last = self.anchor["business"]

    def __call__(self):
        with self.lock:
            elapsed = 0 if self.anchor.get("frozen") else max(0, time.time() - self.anchor["real"])
            self.last = max(self.last, self.anchor["business"] + elapsed)
            return self.last

    def freeze(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("freeze must be a boolean")
        with self.lock:
            self.anchor = {"business": self(), "real": time.time(), "frozen": enabled}
            write_json(self.path, self.anchor)

    def advance(self, seconds):
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or not 0 <= seconds <= 31 * 86400:
            raise ValueError("business clock only advances by a bounded positive interval")
        with self.lock:
            self.anchor = {"business": self() + seconds, "real": time.time(), "frozen": self.anchor.get("frozen", False)}
            self.last = self.anchor["business"]
            write_json(self.path, self.anchor)
            return self()


class SandboxEvidence:
    def __init__(self, filename, maximum):
        self.filename, self.maximum = filename, maximum
        with closing(sqlite3.connect(filename)) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS trace(id INTEGER PRIMARY KEY,run_id TEXT,kind TEXT,body TEXT)")
            connection.execute("CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY,run_id TEXT,real_time REAL)")

    def record(self, run_id, kind, value):
        row = {**TRACE_CONTEXT.get(), **value, "kind": kind, "type": kind, "real_time": time.time()}
        with closing(sqlite3.connect(self.filename, timeout=30)) as connection, connection:
            connection.execute("INSERT INTO trace(run_id,kind,body) VALUES(?,?,?)", (run_id, kind, json.dumps(row, ensure_ascii=False, allow_nan=False)))

    def reserve(self, run_id, run_limit=None):
        with closing(sqlite3.connect(self.filename, timeout=30)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT COUNT(*) FROM requests").fetchone()[0] >= min(self.maximum, run_limit or self.maximum):
                raise IntegrationUnavailable("sandbox model request budget exhausted")
            connection.execute("INSERT INTO requests(run_id,real_time) VALUES(?,?)", (run_id, time.time()))

    def count(self):
        with closing(sqlite3.connect(self.filename)) as connection:
            return connection.execute("SELECT COUNT(*) FROM requests").fetchone()[0]

    def rows(self, run_id):
        with closing(sqlite3.connect(self.filename)) as connection:
            return [{"trace_id": identifier, **json.loads(body)} for identifier, body in connection.execute(
                "SELECT id,body FROM trace WHERE run_id=? ORDER BY id", (run_id,))]


def validate_media_descriptors(media):
    if not isinstance(media, list):
        raise ValueError("synthetic message media must be a list")
    for descriptor in media:
        if (not isinstance(descriptor, dict) or set(descriptor) != {"type", "reference", "mime_type"}
                or descriptor["type"] != "image" or not isinstance(descriptor["mime_type"], str)
                or descriptor["mime_type"] not in {"image/png", "image/jpeg"}
                or not isinstance(descriptor["reference"], str)
                or re.fullmatch(r"sha256:[0-9a-fA-F]{64}", descriptor["reference"]) is None):
            raise ValueError("synthetic image requires a scoped SHA-256 descriptor")
    return media


def safe_tool_call_id(identifier):
    return identifier if isinstance(identifier, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier) else "invalid"


def safe_arguments(arguments):
    try:
        value = json.loads(arguments) if isinstance(arguments, str) else arguments
        if not isinstance(value, dict):
            return {"invalid": True}
        allowed = {"intents", "intent", "filters", "target_filters", "model", "capacity", "condition", "color",
                   "price_min", "price_max", "quantity", "demand_id", "publication_id", "product_ids", "quoted_price", "all_sold", "text", "reason",
                   "source_links", "source_message_ids", "reference"}
        def clean(item):
            if isinstance(item, dict):
                return {key: clean(content) for key, content in item.items() if key in allowed}
            if isinstance(item, list):
                return [clean(content) for content in item[:100]]
            return item[:1000] if isinstance(item, str) else item
        return clean(value)
    except (ValueError, TypeError):
        return {"invalid": True}


class SandboxModelEndpoint:
    def __init__(self, endpoint, runtime, state):
        self.endpoint, self.runtime, self.state = endpoint, runtime, state

    def request(self, method, path, body):
        fault = self.state.consume_fault("model")
        started = time.monotonic()
        metadata = {"model": body["model"], "business_time": self.runtime.clock(), "injected": bool(fault)}
        for message in body.get("messages", []):
            if message.get("role") == "tool":
                try:
                    result = json.loads(message["content"])
                except (ValueError, TypeError):
                    result = {"error": "invalid_tool_result"}
                if isinstance(result.get("result"), dict):
                    snapshot = result["result"]
                    summary = {key: snapshot.get(key) for key in ("quantity", "quantity_reliable", "permission_checked")}
                    summary["product_ids"] = [item.get("id") for item in snapshot.get("products", [])]
                    summary.update(safe_arguments({key: snapshot[key] for key in ("reference", "source_links", "source_message_ids") if key in snapshot}))
                elif isinstance(result.get("result"), list):
                    summary = {"demand_ids": [item.get("id") for item in result["result"] if isinstance(item, dict)]}
                else:
                    summary = {"error": bool(result.get("error"))}
                self.runtime.record("tool_result", {"tool_call_id": safe_tool_call_id(message.get("tool_call_id")), "summary": summary})
        try:
            if fault in {"timeout", "error"}:
                raise IntegrationUnavailable("injected sandbox model " + fault)
            if fault in {"invalid", "invalid_response"}:
                result = {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{
                    "id": "injected-invalid", "function": {"name": "finish", "arguments": '{"intents":[{"intent":"buy","quantity":0}]}'},
                }]}}]}
            else:
                self.runtime.evidence.reserve(self.runtime.run_id, self.runtime.active["model_limit"])
                result = self.endpoint.request(method, path, body)
            if (not isinstance(result.get("choices"), list) or not result["choices"]
                    or not isinstance(result["choices"][0], dict)):
                raise IntegrationUnavailable("model decision shape is invalid")
            choice = (result.get("choices") or [{}])[0]
            reason = choice.get("finish_reason")
            safe_reason = reason if reason is None or isinstance(reason, str) and reason in {"stop", "tool_calls", "length", "content_filter", "function_call", "error"} else "invalid"
            usage = result.get("usage") or {}
            if not isinstance(usage, dict) or not isinstance(choice.get("message"), dict):
                raise IntegrationUnavailable("model decision metadata is invalid")
            calls = choice["message"].get("tool_calls") or []
            if not isinstance(calls, list) or any(not isinstance(call, dict) or not isinstance(call.get("function"), dict) for call in calls):
                raise IntegrationUnavailable("model tool call shape is invalid")
            metadata.update(finish_reason=safe_reason, usage={key: value for key, value in usage.items()
                            if key in {"prompt_tokens", "completion_tokens", "total_tokens"} and type(value) is int})
            for call in calls:
                function = call.get("function", {})
                name = function.get("name")
                self.runtime.record("tool", {"name": name if name in {"list_demands", "query_goods", "resolve_product_reference", "finish"} else "rejected",
                                            "tool_call_id": safe_tool_call_id(call.get("id")), "arguments": safe_arguments(function.get("arguments")),
                                            "injected": bool(fault)})
            return result
        except Exception as error:
            metadata["error"] = type(error).__name__
            raise
        finally:
            metadata["elapsed_seconds"] = time.monotonic() - started
            self.runtime.record("model_request", metadata)


class SandboxRecognizer:
    def __init__(self, inner, runtime):
        self.inner, self.runtime = inner, runtime

    def recognize(self, messages, context):
        event_ids = [message["message_id"] for message in messages]
        batches = self.runtime.active["service"].store.list("batch")
        batch_id = next((batch["id"] for batch in batches if [event["event_id"] for event in batch["events"]] == event_ids), "")
        token = TRACE_CONTEXT.set({**TRACE_CONTEXT.get(), "batch_id": batch_id, "event_ids": event_ids})
        try:
            result = self.inner.recognize(messages, context)
            self.runtime.record("recognition", {"intents": result["intents"], "merchant_id": context["merchant_id"]})
            return result
        finally:
            TRACE_CONTEXT.reset(token)

    def answer(self, messages, context):
        return self.inner.answer(messages, context)


class SandboxStoreProxy:
    def __init__(self, runtime):
        self.runtime = runtime

    def __getattr__(self, name):
        return getattr(self.runtime.active["service"].store, name)


class SandboxRuntime:
    def __init__(self, settings):
        from .sandbox_state import SandboxState
        self.state_class = SandboxState
        self.settings = settings
        self.model_endpoint = JsonEndpoint(settings.model_url, settings.model_key_file, timeout=settings.request_timeout_seconds)
        if (not self.model_endpoint.url.startswith("https://")
                or self.model_endpoint.url != settings.sandbox_model_allowed_url.rstrip("/")):
            raise ValueError("sandbox model endpoint must match the explicitly allowed HTTPS address")
        self.directory = Path(settings.data_dir) / "sandbox"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.quiet_probes = {}
        self.evidence = SandboxEvidence(self.directory / "evidence.sqlite3", settings.sandbox_model_max_requests)
        self.autoloop = None
        self.source_endpoint = None
        if settings.sandbox_source_url:
            if settings.sandbox_source_url != "http://127.0.0.1:8000":
                raise ValueError("sandbox source proxy must address the same local test service")
            self.source_endpoint = SandboxSourceEndpoint(settings.sandbox_source_url, settings.api_key_file,
                                               timeout=settings.request_timeout_seconds)
        self.store = SandboxStoreProxy(self)
        current = self.directory / "current.json"
        if current.exists():
            self._load(json.loads(current.read_text(encoding="utf-8")))
        else:
            self.reset("interactive-" + uuid.uuid4().hex[:12], {})

    @property
    def run_id(self):
        return self.active["run_id"]

    @property
    def clock(self):
        return self.active["clock"]

    def record(self, kind, value):
        self.evidence.record(self.run_id, kind, {"scope": self.store.scope, "business_time": self.clock(), **value})

    def _load(self, metadata, fixture=None):
        run_id = metadata["run_id"]
        if not valid_run_id(run_id):
            raise ValueError("invalid sandbox run identifier")
        directory = self.directory / run_id
        directory.mkdir(exist_ok=True)
        scope = "e2e-" + hashlib.sha256((self.settings.scope + ":" + run_id).encode()).hexdigest()[:24]
        clock = SandboxClock(directory / "clock.json", metadata.get("business_time"))
        state = self.state_class(directory, scope, clock)
        if fixture is not None:
            state.configure(fixture)
        media_root = directory / "media"
        (media_root / scope).mkdir(parents=True, exist_ok=True)
        store = TradeStore(directory / "trade.sqlite3", scope, clock=clock)
        run_settings = replace(self.settings, scope=scope, data_dir=str(directory), media_dir=str(media_root),
                               send_enabled=True, publication_links_required=True)
        controlled = ControlledRecognizer(SandboxModelEndpoint(self.model_endpoint, self, state), run_settings.model_name,
            max_calls=run_settings.model_max_calls, max_tokens=run_settings.model_max_tokens,
            vision_model=run_settings.vision_model_name,
            media_resolver=ScopedImageResolver(media_root, scope, max_images=run_settings.media_max_images,
                max_bytes=run_settings.media_max_bytes, max_pixels=run_settings.media_max_pixels))
        customer = CloudCustomerService(JsonEndpoint("", ""))
        recognizer = SandboxRecognizer(TradeRecognizer(controlled, state.backend, store, customer), self)
        service = TradeService(store, state.backend, state.messenger, recognizer, run_settings, clock=clock)
        self.active = {"run_id": run_id, "clock": clock, "state": state, "service": service, "media_root": media_root,
                       "directory": directory, "model_limit": metadata.get("model_limit", self.evidence.maximum)}
        manager = self.__dict__.get("workbench_manager")
        if manager is not None:
            manager.bind(service)

    def reset(self, run_id, fixture, business_time=None, model_request_limit=None):
        with self.lock:
            if not valid_run_id(run_id):
                raise ValueError("invalid sandbox run identifier")
            if (self.directory / run_id).exists():
                raise TradeConflict("sandbox run already exists; evidence cannot be replaced")
            if business_time is None:
                business_time = datetime.now(timezone.utc).replace(hour=2, minute=0, second=0, microsecond=0).timestamp()
            if model_request_limit is not None and (type(model_request_limit) is not int or model_request_limit < 1):
                raise ValueError("invalid run request budget")
            model_limit = min(self.evidence.maximum, self.evidence.count() + model_request_limit) if model_request_limit else self.evidence.maximum
            metadata = {"run_id": run_id, "business_time": business_time, "model_limit": model_limit}
            self._load(metadata, fixture)
            write_json(self.directory / "current.json", metadata)
            self.record("run_created", {"synthetic": True})

    def __getattr__(self, name):
        target = getattr(self.active["service"], name)
        if not callable(target):
            return target
        def locked(*arguments, **keywords):
            with self.lock:
                return getattr(self.active["service"], name)(*arguments, **keywords)
        return locked

    def run(self, context):
        with self.lock:
            rule = context.get("_rule", "")
            run_id = str(context.get("_run_id", ""))
            token = TRACE_CONTEXT.set({"hub_run_id": run_id, "rule": rule})
            started = time.monotonic()
            before = {batch["id"]: batch["_version"] for batch in self.store.list("batch")}
            try:
                why = self.autoloop.why(int(run_id)) if self.autoloop and run_id.isdigit() else []
            except Exception:
                why = [{"unavailable": True}]
            try:
                result = self.active["service"].run(context)
                for later in result.get("later", []):
                    business_at = datetime.fromisoformat(later["at"]).timestamp()
                    later["at"] = datetime.fromtimestamp(time.time() + max(0, business_at - self.clock()), timezone.utc).isoformat()
                return result
            finally:
                batches = [batch["id"] for batch in self.store.list("batch") if before.get(batch["id"]) != batch["_version"]]
                self.record("hub_run", {"run_id": run_id, "rule": rule, "why": why, "batch_ids": batches,
                                        "elapsed_seconds": time.monotonic() - started})
                TRACE_CONTEXT.reset(token)

    def ingest(self, event):
        with self.lock:
            if event.get("type") == "wechat.message":
                content = event.get("content")
                if not isinstance(content, dict):
                    raise ValueError("invalid synthetic message content")
                validate_media_descriptors(content.get("media", []))
                conversation = event.get("conversation_id", "")
                sender = event.get("sender_id", "")
                group = event.get("group_id", "")
                if not isinstance(sender, str) or not isinstance(conversation, str) or not isinstance(group, str):
                    raise ValueError("invalid synthetic source coordinates")
                identity = self.active["state"].snapshot()["identity"].get(sender)
                if conversation in {"G01", "G02"}:
                    if group != conversation:
                        raise PermissionError("synthetic group coordinate mismatch")
                elif not isinstance(conversation, str) or not conversation.startswith("DM/") or group or conversation[3:] != identity:
                    raise PermissionError("synthetic conversation owner mismatch")
            result = self.active["service"].ingest(event)
            self.record("source_input", {"event_id": event["event_id"], "batch_id": result.get("batch_id"), "receipt": result})
            return result

    def snapshot(self):
        with self.lock:
            business = self.active["service"].state()
            for name, kind in (("results", "result"), ("clarifications", "clarification"),
                               ("quota_reservations", "quota_reservation"), ("applied", "applied")):
                business[name] = self.store.list(kind)
            business["evidence"] = self.store.evidence()
            manifest_file = Path(__file__).parent.parent / "e2e-source-manifest.json"
            build = {"source_manifest_sha256": hashlib.sha256(manifest_file.read_bytes()).hexdigest() if manifest_file.exists() else None}
            return {"sandbox": True, "synthetic": True, "run_id": self.run_id, "scope": self.store.scope,
                    "business_time": self.clock(), "real_time": time.time(), "fixture": self.active["state"].snapshot(),
                    "clock_frozen": bool(self.clock.anchor.get("frozen")),
                    "business": business, "trace": self.evidence.rows(self.run_id), "model_requests": self.evidence.count(),
                    "model_request_budget": self.settings.sandbox_model_max_requests,
                    "models": {"text": self.settings.model_name, "vision": self.settings.vision_model_name,
                               "max_calls_per_batch": self.settings.model_max_calls, "max_output_tokens": self.settings.model_max_tokens,
                               "request_timeout_seconds": self.settings.request_timeout_seconds},
                    "build": build,
                    "media_limits": {"max_images": self.settings.media_max_images, "max_bytes": self.settings.media_max_bytes,
                                     "max_pixels": self.settings.media_max_pixels},
                    "isolation": {"synthetic_backend": True, "synthetic_messenger": True, "real_platform_calls": 0,
                                  "real_wechat_calls": 0, "real_feishu_calls": 0}}

    def quiet_probe(self, batch_id):
        with self.lock:
            if not isinstance(batch_id, str) or not batch_id:
                raise ValueError("batch_id is required")
            store, clock = self.active["service"].store, self.clock
            batch = store.get("batch", batch_id)
            if not batch or batch.get("type") != "wechat.message" or batch.get("state") != "waiting":
                raise TradeConflict("quiet probe requires a waiting message batch")
            if clock.anchor.get("frozen"):
                raise TradeConflict("quiet probe requires a naturally advancing business clock")
            run_id, scope = self.run_id, store.scope
            probe_key = (run_id, batch_id)
            if probe_key in self.quiet_probes:
                raise TradeConflict("quiet probe is already armed for this batch")
            target_at = batch["quiet_at"] - 0.1
            delay = target_at - clock()
            if not 0 < delay <= self.settings.batch_seconds:
                raise TradeConflict("quiet probe must be armed before its observation time")
            probe = {"probe_id": uuid.uuid4().hex, "batch_id": batch_id,
                     "quiet_at": batch["quiet_at"], "target_at": target_at}

            def observe():
                with closing(store.connect()) as connection:
                    connection.execute("PRAGMA query_only=ON")
                    row = connection.execute("SELECT body FROM trade_entities WHERE scope=? AND kind='batch' AND id=?",
                                             (scope, batch_id)).fetchone()
                current = json.loads(row[0]) if row else {}
                observed_at = clock()
                requests = [row for row in self.evidence.rows(run_id)
                            if row["kind"] == "model_request" and row.get("batch_id") == batch_id]
                self.evidence.record(run_id, "quiet_probe", {**probe, "scope": scope, "business_time": observed_at,
                    "state": current.get("state"), "recognition_present": "recognition" in current,
                    "current_quiet_at": current.get("quiet_at"), "model_requests": len(requests)})

            timer = threading.Timer(delay, observe)
            timer.daemon = True
            self.quiet_probes[probe_key] = timer
            self.record("quiet_probe_armed", probe)
            timer.start()
            return probe

    def message(self, payload):
        with self.lock:
            sender = payload.get("sender", "M01")
            conversation = payload.get("conversation", "G01")
            if not isinstance(sender, str) or not isinstance(conversation, str):
                raise ValueError("invalid synthetic sender or conversation")
            if conversation not in {"G01", "G02", *("DM/M0" + str(number) for number in range(1, 6))}:
                raise ValueError("unknown synthetic conversation")
            if conversation.startswith("DM/") and conversation[3:] != sender.removeprefix("wx-"):
                raise PermissionError("synthetic private conversation owner mismatch")
            identifier = payload.get("event_id") or "sandbox-" + uuid.uuid4().hex
            previous = self.store.event_record(identifier)
            event = {"event_id": identifier, "scope": self.store.scope, "type": "wechat.message", "sender_id": sender,
                     "conversation_id": conversation, "group_id": conversation if conversation.startswith("G") else "",
                     "direction": "in", "occurred_at": previous["payload"]["occurred_at"] if previous else self.clock(),
                     "content": {"text": payload.get("text", ""), "media": validate_media_descriptors(payload.get("media", []))}}
        result = self.source_endpoint.request("POST", "/api/events", event) if self.source_endpoint else self.ingest(event)
        with self.lock:
            self.record("input", {"event": event, "receipt": result})
            return result

    def catalog(self, payload):
        with self.lock:
            changes = {key: value for key, value in payload.items() if key not in {"event_id", "replace"}}
            self.active["state"].mutate(changes)
            event = {"event_id": payload.get("event_id") or "catalog-" + uuid.uuid4().hex,
                     "scope": self.store.scope, "type": "catalog.changed", "occurred_at": self.clock()}
        result = self.source_endpoint.request("POST", "/api/events", event) if self.source_endpoint else self.ingest(event)
        with self.lock:
            self.record("catalog_changed", {"event": event, "catalog_version": self.active["state"].snapshot()["catalog_version"]})
            return result

    def product_links(self, product_ids, viewer):
        with self.lock:
            backend = self.active["state"].backend
            reference = backend.product_link(product_ids, viewer)
            return {**backend.resolve_product_reference(reference, viewer), "scope": self.store.scope, "run_id": self.run_id}

    def goods(self, scope, product_ids, viewer):
        with self.lock:
            if scope != self.store.scope:
                raise PermissionError("product page belongs to another sandbox run")
            reference = sandbox_product_reference(scope, product_ids)
            return {**self.active["state"].backend.resolve_product_reference(reference, viewer),
                    "scope": self.store.scope, "run_id": self.run_id}

    def media(self, recipe=None, uploaded=None):
        from PIL import Image, ImageDraw, ImageFont
        recipe = recipe or "buyer_clear"
        if uploaded is not None:
            raw = uploaded.read(self.settings.media_max_bytes + 1)
            if not 0 < len(raw) <= self.settings.media_max_bytes:
                raise ValueError("uploaded image exceeds byte budget")
            try:
                with Image.open(io.BytesIO(raw)) as image:
                    mime = {"PNG": "image/png", "JPEG": "image/jpeg"}.get(image.format)
            except (OSError, ValueError) as error:
                raise ValueError("uploaded image cannot be decoded") from error
            if not mime:
                raise ValueError("static PNG or JPEG is required")
            ScopedImageResolver(self.active["media_root"], self.store.scope, max_bytes=self.settings.media_max_bytes,
                                max_pixels=self.settings.media_max_pixels)._decode(raw, mime)
        else:
            recipes = {"buyer_clear", "buyer_conflict", "seller_a", "seller_b", "blur", "broken", "hash_mismatch",
                       "cross_scope", "wrong_mime", "over_bytes", "over_pixels", "multiframe"}
            if recipe not in recipes:
                raise ValueError("unknown synthetic image recipe")
            size = (4001, 4000) if recipe == "over_pixels" else (1000, 620)
            image = Image.new("RGB", size, "white")
            if recipe in {"buyer_clear", "buyer_conflict", "seller_a", "seller_b"}:
                font_path = Path(self.settings.sandbox_font_file)
                if not font_path.is_file():
                    raise IntegrationUnavailable("Chinese test image font is not configured")
                font = ImageFont.truetype(str(font_path), 42)
                if recipe.startswith("buyer"):
                    text = "求购\n15 Pro 靓机\n最高价格：" + ("3500" if recipe == "buyer_conflict" else "3000") + "元\n数量：5台"
                else:
                    text = "卖家报价\n" + ("货号：P-A\n15 Pro 靓机\n2800元 / 2台" if recipe == "seller_a" else "货号：P-B\n16 Pro 靓机\n2900元 / 3台")
                ImageDraw.Draw(image).multiline_text((40, 40), text, font=font, fill="black", spacing=20)
            buffer = io.BytesIO()
            mime = "image/jpeg" if recipe in {"seller_a", "wrong_mime"} else "image/png"
            if recipe == "multiframe":
                image.save(buffer, format="PNG", save_all=True, append_images=[Image.new("RGB", size, "black")], duration=100, loop=0)
            else:
                image.save(buffer, format="JPEG" if mime == "image/jpeg" else "PNG")
            raw = buffer.getvalue()
            if recipe == "broken":
                raw = b"synthetic broken PNG"
            if recipe == "over_bytes":
                raw += b"X" * (self.settings.media_max_bytes + 1 - len(raw))
            if recipe == "wrong_mime":
                mime = "image/png"
        digest = hashlib.sha256(raw).hexdigest()
        reference_digest = "0" * 64 if recipe == "hash_mismatch" else digest
        scope_root = self.active["media_root"] / ("e2e-other-scope" if recipe == "cross_scope" else self.store.scope)
        scope_root.mkdir(parents=True, exist_ok=True)
        target = scope_root / (reference_digest + (".png" if mime == "image/png" else ".jpg"))
        if target.exists() and target.read_bytes() != raw:
            raise TradeConflict("media identity collision")
        target.write_bytes(raw)
        descriptor = {"type": "image", "reference": "sha256:" + reference_digest, "mime_type": mime}
        self.record("media", {"recipe": recipe, "descriptor": descriptor, "sha256": digest, "bytes": len(raw)})
        return descriptor


def register_sandbox(application, runtime, require, run_lock, body):
    @application.get("/sandbox")
    def sandbox_page():
        return send_file(Path(__file__).parent / "web/sandbox.html")

    @application.get("/sandbox-assets/<name>")
    def sandbox_assets(name):
        if name not in {"sandbox.js", "sandbox.css", "sandbox-links.js", "sandbox-goods.js"}:
            return jsonify(error="asset not found"), 404
        return send_file(Path(__file__).parent / "web" / name)

    @application.get("/sandbox/goods/<scope>/<path:identifiers>")
    @require("operator")
    def sandbox_goods_page(scope, identifiers):
        runtime.goods(scope, identifiers.split(","), request.args.get("viewer", "M01"))
        return send_file(Path(__file__).parent / "web/sandbox-goods.html")

    @application.get("/api/sandbox/goods/<scope>/<path:identifiers>")
    @require("operator")
    def sandbox_goods(scope, identifiers):
        return jsonify(runtime.goods(scope, identifiers.split(","), request.args.get("viewer", "M01")))

    @application.get("/api/sandbox/product-links")
    @require("operator")
    def sandbox_product_links():
        return jsonify(runtime.product_links(request.args.get("product_ids", "").split(","), request.args.get("viewer", "M01")))

    @application.get("/api/sandbox/state")
    @application.get("/api/sandbox/evidence")
    @require("operator")
    def sandbox_state():
        return jsonify(runtime.snapshot())

    @application.post("/api/sandbox/reset")
    @require("operator")
    def sandbox_reset():
        payload = body()
        with run_lock:
            runtime.reset(payload.get("run_id") or "interactive-" + uuid.uuid4().hex[:12], payload.get("fixture", {}), payload.get("business_time"), payload.get("model_request_limit"))
        return jsonify(runtime.snapshot())

    @application.post("/api/sandbox/messages")
    @require("operator")
    def sandbox_message():
        return jsonify(runtime.message(body())), 202

    @application.post("/api/sandbox/catalog")
    @require("operator")
    def sandbox_catalog():
        return jsonify(runtime.catalog(body())), 202

    @application.post("/api/sandbox/quiet-probe")
    @require("operator")
    def sandbox_quiet_probe():
        return jsonify(runtime.quiet_probe(body().get("batch_id"))), 202

    @application.post("/api/sandbox/clock")
    @require("operator")
    def sandbox_clock():
        payload = body()
        with run_lock, runtime.lock:
            if runtime.store.actions(("executing",)):
                raise TradeConflict("wait for active actions before advancing time")
            before = runtime.clock()
            if "freeze" in payload:
                runtime.clock.freeze(payload["freeze"])
            if payload.get("resume") is True:
                runtime.clock.freeze(False)
            after = runtime.clock.advance(payload.get("advance", 0))
            runtime.record("clock_advanced" if payload.get("advance", 0) > 0 else "clock_mode_changed",
                           {"before": before, "after": after, "frozen": bool(runtime.clock.anchor.get("frozen"))})
        return jsonify(business_time=after)

    @application.post("/api/sandbox/wakeup")
    @require("operator")
    def sandbox_wakeup():
        if runtime.autoloop is None:
            raise IntegrationUnavailable("real Hub must be configured")
        result = runtime.autoloop.run("trade-maintenance", reason="manual_test_wakeup", subject="sandbox:" + runtime.run_id)
        runtime.record("manual_test_wakeup", {"result": result})
        return jsonify(result)

    @application.post("/api/sandbox/media")
    @require("operator")
    def sandbox_media():
        with runtime.lock:
            return jsonify(media=runtime.media(body().get("fixture")))

    @application.post("/api/sandbox/media-upload")
    @require("operator")
    def sandbox_media_upload():
        uploaded = request.files.get("file")
        if uploaded is None:
            raise ValueError("file is required")
        with runtime.lock:
            return jsonify(media=runtime.media(uploaded=uploaded))

    @application.get("/api/sandbox/results/<identifier>")
    @require("operator")
    def sandbox_results(identifier):
        viewer = request.args.get("viewer", "M01")
        return jsonify(runtime.results(identifier, "viewer:" + viewer))
