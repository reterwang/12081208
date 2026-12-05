"""Authenticated trade APIs and a thin operations workbench."""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from datetime import timedelta
from contextlib import nullcontext
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request, send_file, session

from .autoloop_client import AutoloopClient, AutoloopError, OutboxDispatcher
from .business import TradeService
from .config import Settings, read_secret
from .contracts import IntegrationUnavailable, JsonEndpoint, Messenger, MissingTradeBackend, SemanticTradeBackend
from .inbound import SCRM_HANDOFF_PROBE
from .media import ScopedImageResolver
from .notifications import FeishuIssueNotifier, IssueNotificationDispatcher
from .phone_catalog import PhoneCatalog
from .posting_compliance import ISSUE_REASON, PostingTextClassifier
from .recognition import CloudCustomerService, ControlledRecognizer, TradeRecognizer
from .runtime_readiness import RuntimeReadiness
from .scoped_inventory import ScopedInventoryBackend
from .store import TradeConflict, TradeStore


LOGGER = logging.getLogger(__name__)
KINDS = frozenset({"demand", "publication", "batch", "issue", "action"})


def create_app(settings: Settings | None = None, *, service=None, autoloop=None, dispatcher=None, notifications=None,
               trade_adapters=None, runtime_profile=None, manual_target_reader=None, native_target_reader=None) -> Flask:
    """Dependency injection keeps acceptance independent of customer systems."""
    settings = settings or Settings.from_env()
    full = settings.runtime_mode == "full"
    if full and runtime_profile is not None:
        raise ValueError("full mode cannot be mixed with a restricted runtime profile")
    if trade_adapters and (service is not None or settings.sandbox_enabled):
        raise ValueError("trade adapters require the standard business service")
    api_key = read_secret(settings.api_key_file)
    internal_key = read_secret(settings.internal_key_file)
    operator_key = read_secret(settings.operator_key_file)
    if min(map(len, (api_key, internal_key, operator_key))) < 32 or len({api_key, internal_key, operator_key}) != 3:
        raise ValueError("three distinct service and operator credentials of at least 32 characters are required")
    message_types = ("wechat.message", SCRM_HANDOFF_PROBE)
    if settings.sandbox_enabled:
        message_types += ("catalog.changed", "membership.changed")
    source_credentials = [(api_key, message_types)]
    source_files = ((settings.catalog_key_file, "catalog.changed"), (settings.membership_key_file, "membership.changed"))
    reserved_credentials = {api_key, internal_key, operator_key}
    if any(filename for filename, _event_type in source_files):
        reserved_credentials.update(read_secret(getattr(settings, field)) for field in settings.__dataclass_fields__
            if (field.endswith("_key_file") or field == "feishu_secret_file") and field not in {
                "api_key_file", "internal_key_file", "operator_key_file", "catalog_key_file", "membership_key_file"}
            and getattr(settings, field))
    for filename, event_type in source_files:
        if filename:
            credential = read_secret(filename)
            if (not 32 <= len(credential) <= 256 or credential in reserved_credentials
                    or any(not 33 <= ord(character) <= 126 for character in credential)):
                raise ValueError("business event sources require distinct private machine credentials")
            reserved_credentials.add(credential)
            source_credentials.append((credential, (event_type,)))
    if settings.wecom_test_quote_enabled:
        quote_key = read_secret(settings.wecom_test_quote_key_file)
        if (quote_key in {api_key, internal_key, operator_key} or not 32 <= len(quote_key) <= 256
                or any(not 33 <= ord(character) <= 126 for character in quote_key)):
            raise ValueError("WeCom test purchase quoting requires its own machine credential")
    application = Flask(__name__)
    application.secret_key = hashlib.sha256(("trade-session:" + internal_key).encode()).digest()
    application.config.update(MAX_CONTENT_LENGTH=1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
                              SESSION_COOKIE_SAMESITE="Strict", PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
    sandbox = None
    if settings.sandbox_enabled:
        if service is not None:
            raise ValueError("sandbox constructs its isolated business dependencies")
        from .sandbox_runtime import SandboxRuntime
        sandbox = SandboxRuntime(settings)
        service = sandbox
        application.config["MAX_CONTENT_LENGTH"] = settings.media_max_bytes + 65536
    if service is None:
        directory = Path(settings.data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        store = TradeStore(directory / "trade.sqlite3", settings.scope, clock=(trade_adapters or {}).get("clock", time.time))
        endpoint = lambda url, key: JsonEndpoint(url, key, timeout=settings.request_timeout_seconds)
        backend = SemanticTradeBackend(endpoint(settings.platform_url, settings.platform_key_file), settings.scope) if settings.platform_url else MissingTradeBackend()
        messenger = Messenger(endpoint(settings.messenger_url, settings.messenger_key_file), settings.scope, settings.send_enabled,
                              posting_reminders_enabled=settings.posting_reminders_enabled)
        customer = CloudCustomerService(endpoint(settings.customer_service_url, settings.customer_service_key_file))
        media = ScopedImageResolver(settings.media_dir, settings.scope, max_images=settings.media_max_images,
                                    max_bytes=settings.media_max_bytes, max_pixels=settings.media_max_pixels) if settings.media_dir else None
        controlled = ControlledRecognizer(endpoint(settings.model_url, settings.model_key_file), settings.model_name,
                                          max_calls=settings.model_max_calls, media_resolver=media,
                                          vision_model=settings.vision_model_name, max_tokens=settings.model_max_tokens)
        catalog = None
        catalog_status = {"state": "not_configured"}
        if settings.phone_catalog_file:
            try:
                catalog = PhoneCatalog.from_file(settings.phone_catalog_file)
            except (OSError, ValueError, TypeError, AttributeError):
                catalog_status = {"state": "unavailable", "reason": "phone_catalog_load_failed"}
            else:
                catalog_status = {"state": "ready", "sha256": catalog.sha256}
                application.extensions["phone_catalog"] = catalog
        application.extensions["phone_catalog_status"] = catalog_status
        recognizer = TradeRecognizer(controlled, (trade_adapters or {}).get("backend", backend), store, customer,
                                     catalog=catalog, require_catalog=full, catalog_status=catalog_status)
        posting_classifier = PostingTextClassifier(endpoint(settings.model_url, settings.model_key_file), settings.model_name)
        adapters = {"backend": backend, "messenger": messenger, "recognizer": recognizer,
                    "posting_classifier": posting_classifier, **(trade_adapters or {})}
        if settings.wecom_group_native_enabled:
            from .wecom_group_channel import ScrmWeComGroupChannel
            if "group_rule_outbound" in adapters or "posting_outbound" in adapters:
                raise ValueError("the configured native group channel cannot be replaced by another adapter")
            channel = ScrmWeComGroupChannel(settings, target_reader=native_target_reader,
                backend=adapters["backend"], clock=adapters.get("clock", time.time))
            channel.configuration()
            adapters["group_rule_outbound"] = channel
            adapters["posting_outbound"] = channel
        service = TradeService(store, settings=settings, **adapters)
        from .workbench_group_send import AutomaticGroupFollowupMessenger
        service.messenger = AutomaticGroupFollowupMessenger(service.messenger, service)
    if full:
        if (not isinstance(service, TradeService) or service.settings.runtime_mode != "full"
                or isinstance(service.backend, ScopedInventoryBackend) or service.group_rules.test_inventory is not None):
            raise ValueError("full mode requires the standard business service and non-sample dependencies")
    if autoloop is None and settings.autoloop_url:
        autoloop = AutoloopClient(settings.autoloop_url, settings.autoloop_source_key_file,
                                  settings.autoloop_owner_key_file, timeout_seconds=settings.request_timeout_seconds)
    if dispatcher is None and autoloop is not None:
        dispatcher = OutboxDispatcher(service.store, autoloop)
    if sandbox is not None:
        sandbox.autoloop = autoloop
    if notifications is None:
        notifier = FeishuIssueNotifier(settings.feishu_app_id, settings.feishu_secret_file, settings.feishu_chat_id,
                                      settings.workbench_url, enabled=settings.feishu_enabled,
                                      timeout=settings.request_timeout_seconds)
        notifications = IssueNotificationDispatcher(service.store, notifier)
    application.extensions.update(trade_service=service, autoloop=autoloop, dispatcher=dispatcher,
                                  notifications=notifications, settings=settings)
    failures = {}
    login_lock = threading.Lock()
    run_lock = threading.RLock()
    runtime = RuntimeReadiness(settings, mode=runtime_profile or ("sandbox" if sandbox is not None else None),
                               source="synthetic" if sandbox is not None else None)
    application.extensions["runtime_readiness"] = runtime
    if full:
        service.runtime_readiness = runtime
        service.runtime_send_after = service.clock()
        for outbound in (service.posting.outbound, service.group_replies.outbound):
            outbound.submission_guard = service._runtime_native_allowed
            outbound.source_current = service.wecom_source_current

    def queue_notifications():
        try:
            notifications.flush(limit=0)
        except Exception:
            LOGGER.error("issue notification queuing failed; persisted issues retained")

    def run_business(context, runner):
        def execute():
            result = service.run(context)
            queue_notifications()
            return result

        with run_lock:
            return runtime.observe(runner, execute)

    def require(role):
        def decorator(function):
            @wraps(function)
            def guarded(*args, **kwargs):
                if role == "operator":
                    if session.get("operator") != settings.operator_id or session.get("scope") != settings.scope:
                        return jsonify(error="请先登录工作台"), 401
                    if request.method not in {"GET", "HEAD"} and not hmac.compare_digest(
                            request.headers.get("X-CSRF-Token", ""), session.get("csrf", "missing")):
                        return jsonify(error="操作会话已失效，请重新登录"), 403
                elif role == "source":
                    authorization = request.headers.get("Authorization", "").encode("utf-8")
                    allowed = next((event_types for credential, event_types in source_credentials if hmac.compare_digest(
                        authorization, ("Bearer " + credential).encode("utf-8"))), None)
                    if allowed is None:
                        return jsonify(error="authenticated service identity required"), 401
                    if body().get("type") not in allowed:
                        raise PermissionError("event type is not authorized for this source")
                else:
                    if not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer " + internal_key):
                        return jsonify(error="authenticated service identity required"), 401
                return function(*args, **kwargs)
            return guarded
        return decorator

    def body():
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            raise ValueError("JSON object required")
        return value

    @application.post("/internal/recognize/purchase")
    @require("internal")
    def recognize_purchase():
        payload = body()
        if set(payload) != {"merchant_id", "text"}:
            raise ValueError("purchase recognition requires merchant_id and text")
        merchant_id, text = payload["merchant_id"], payload["text"]
        if (not isinstance(merchant_id, str) or not 1 <= len(merchant_id.strip()) <= 200
                or not isinstance(text, str) or not 1 <= len(text.strip()) <= 10000):
            raise ValueError("invalid purchase recognition input")
        catalog = application.extensions.get("phone_catalog")
        if catalog is None:
            if not settings.phone_catalog_file:
                raise IntegrationUnavailable("purchase recognition requires a configured phone catalog")
            try:
                catalog = PhoneCatalog.from_file(settings.phone_catalog_file)
            except (OSError, ValueError, TypeError, AttributeError):
                raise IntegrationUnavailable("the configured phone catalog could not be loaded") from None
            application.extensions["phone_catalog"] = catalog
        endpoint = JsonEndpoint(settings.model_url, settings.model_key_file, timeout=settings.request_timeout_seconds)
        controlled = ControlledRecognizer(endpoint, settings.model_name, mode="purchase",
            max_calls=settings.model_max_calls, max_tokens=settings.model_max_tokens)
        recognizer = TradeRecognizer(controlled, None, None, None, catalog=catalog)
        result = recognizer.recognize([{"text": text, "media": []}], {"merchant_id": merchant_id})
        return jsonify(result=result, catalog_sha256=catalog.sha256,
                       catalog_calls=len(controlled.last_catalog_lookups),
                       inventory_queries_executed=0, business_writes=0, messages_sent=0)

    def known_kind(kind):
        if kind not in KINDS:
            raise ValueError("unsupported matter kind")

    @application.after_request
    def protect(response):
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                                 "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        return response

    @application.errorhandler(TradeConflict)
    def conflict(_error):
        return jsonify(error="事项已变化，请刷新后重新决定"), 409

    @application.errorhandler(IntegrationUnavailable)
    def missing_integration(_error):
        return jsonify(error="所需服务尚未接通或结果待核实，请查看事项记录"), 503

    @application.errorhandler(PermissionError)
    def denied(_error):
        return jsonify(error="无权访问此事项或范围"), 403

    @application.errorhandler(ValueError)
    def invalid(_error):
        return jsonify(error="请求内容不符合当前操作要求"), 400

    @application.errorhandler(KeyError)
    def absent(_error):
        return jsonify(error="事项不存在"), 404

    @application.get("/healthz")
    def health():
        return jsonify(status="ok", component="trade-middle-platform")

    @application.get("/")
    @application.get("/ui")
    def workbench():
        return send_file(Path(__file__).parent / "web" / "index.html")

    @application.get("/assets/<name>")
    def asset(name):
        if name not in {"app.js", "style.css"}:
            return jsonify(error="asset not found"), 404
        return send_file(Path(__file__).parent / "web" / name)

    @application.get("/api/session")
    def identity():
        logged_in = session.get("operator") == settings.operator_id and session.get("scope") == settings.scope
        return jsonify(authenticated=logged_in, operator=session.get("operator") if logged_in else None,
                       csrf=session.get("csrf") if logged_in else None)

    @application.post("/api/session")
    def login():
        if request.headers.get("Origin") and request.headers["Origin"] != request.host_url.rstrip("/"):
            return jsonify(error="同源登录 required"), 403
        payload = body()
        address = request.remote_addr or "unknown"
        with login_lock:
            attempts, since = failures.get(address, (0, 0))
            if time.monotonic() - since > 300:
                attempts = 0
            if attempts >= 10:
                return jsonify(error="登录尝试过多，请稍后再试"), 429
            password = payload.get("password", "")
            username = payload.get("username", "")
            valid = isinstance(password, str) and isinstance(username, str) and hmac.compare_digest(password, operator_key) and hmac.compare_digest(username, settings.operator_id)
            if not valid:
                failures[address] = (attempts + 1, time.monotonic())
                return jsonify(error="账号或访问口令错误"), 401
            failures.pop(address, None)
        session.clear()
        session.update(operator=settings.operator_id, scope=settings.scope, csrf=secrets.token_urlsafe(32))
        session.permanent = True
        return jsonify(authenticated=True, operator=settings.operator_id, csrf=session["csrf"])

    @application.delete("/api/session")
    @require("operator")
    def logout():
        session.clear()
        return jsonify(authenticated=False)

    @application.post("/api/events")
    @require("source")
    def ingest():
        event = body()
        if event.get("type") == SCRM_HANDOFF_PROBE:
            if set(event) != {"type", "scope"}:
                raise ValueError("invalid SCRM handoff probe")
            if event["scope"] != service.store.scope:
                raise PermissionError("probe scope does not match deployment")
            return jsonify({**event, "status": "ready"})
        result = service.ingest(event)
        status = "duplicate" if result.get("duplicate") else "accepted"
        return jsonify({**result, "event_id": event["event_id"], "scope": service.store.scope, "status": status}), 202

    @application.post("/internal/run")
    @require("internal")
    def run():
        return jsonify(run_business(body(), "internal_run"))

    @application.get("/api/state")
    @require("operator")
    def state():
        return jsonify({**service.state(), "readiness": service.settings.readiness(), "operator": session["operator"]})

    @application.get("/api/matters/<kind>/<identifier>")
    @require("operator")
    def detail(kind, identifier):
        known_kind(kind)
        value = service.detail(kind, identifier)
        if value is None:
            raise KeyError(identifier)
        return jsonify(value)

    @application.post("/api/matters/<kind>/<identifier>/decisions")
    @require("operator")
    def decide(kind, identifier):
        known_kind(kind)
        with run_lock:
            result = service.decide(kind, identifier, body(), session["operator"])
            if kind == "issue" and result.get("reason") == ISSUE_REASON:
                return jsonify(result)
            service.store.queue("decision:" + secrets.token_hex(16), "orchestrator", "trade:decisions", {
                "id": "decision:" + secrets.token_hex(16), "type": "trade.decision", "subject": "trade:decisions",
                "summary": "人工决定后重新核对待办", "detail": "{}",
            })
            queue_notifications()
        return jsonify(result)

    @application.get("/api/results/<identifier>")
    def results(identifier):
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer ") or len(authorization) < 8:
            return jsonify(error="viewer authentication required"), 401
        return jsonify(service.results(identifier, authorization[7:]))

    @application.get("/api/orchestrator")
    @require("operator")
    def orchestrator():
        if autoloop is None:
            return jsonify(connected=False, reason="编排服务未配置")
        try:
            observed = autoloop.state()
        except AutoloopError:
            return jsonify(connected=False, reason="编排服务暂不可达"), 503
        return jsonify(connected=True, state=observed)

    @application.get("/api/orchestrator/runs/<int:identifier>/why")
    @require("operator")
    def why(identifier):
        if autoloop is None:
            raise IntegrationUnavailable("orchestrator unavailable")
        try:
            return jsonify(autoloop.why(identifier))
        except AutoloopError:
            raise IntegrationUnavailable("orchestrator unavailable") from None

    from .workbench_bridge import register_workbench_bridge
    register_workbench_bridge(application, service, settings, require, body, run_lock, queue_notifications,
                              manual_target_reader=manual_target_reader)
    application.extensions["workbench_bridge"].runtime_readiness = runtime

    if sandbox is not None:
        from .sandbox_runtime import register_sandbox
        register_sandbox(application, sandbox, require, run_lock, body)
        application.extensions["sandbox"] = sandbox

    def start_worker(name, operation, interval, stop_key):
        stop = threading.Event()

        def work():
            while not stop.is_set():
                try:
                    operation()
                except Exception as error:
                    LOGGER.error("trade runtime worker %s failed (%s)", name, type(error).__name__)
                stop.wait(interval)

        thread = threading.Thread(target=work, name="trade-" + name.replace("_", "-"), daemon=True)
        runtime.track_thread(name, thread, interval)
        thread.start()
        application.extensions[stop_key] = stop
        application.extensions[name + "_thread"] = thread

    def background(name, operation):
        with sandbox.lock if sandbox is not None else nullcontext():
            return runtime.observe(name, lambda: runtime.execute(runtime.modules, name, operation, retain_counts=True))

    def flush_notifications():
        if full:
            notifications.flush(limit=0)
            with service.store.transaction():
                for action in service.store.actions(("queued",)):
                    if action["kind"] == "notification" and not service._runtime_notification_allowed(action):
                        service.store.settle(action["action_key"], "cancelled", {"reason": "runtime_trigger_not_current",
                            "definitely_not_sent": action["attempts"] == 0})
        return notifications.flush(limit=1)

    if settings.background_enabled and dispatcher is not None:
        start_worker("orchestrator_outbox", lambda: background("orchestrator_outbox", dispatcher.flush), 1, "outbox_stop")
    if settings.background_enabled:
        start_worker("notifications", lambda: background("notifications", flush_notifications),
                     1, "notification_stop")
        if full and autoloop is None:
            start_worker("business_poll", lambda: run_business({"events": []}, "business_poll"),
                         settings.runtime_poll_seconds, "business_poll_stop")
    return application


def application(environ, start_response):
    """Lazy WSGI initialization avoids creating services during module import."""
    global _application
    with _application_lock:
        if _application is None:
            _application = create_app()
    return _application(environ, start_response)


_application = None
_application_lock = threading.Lock()
