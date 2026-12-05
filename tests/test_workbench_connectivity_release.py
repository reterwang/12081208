"""Same-source synthetic release checks and data-preserving version transitions."""

from contextlib import ExitStack, closing, contextmanager
import copy
from dataclasses import replace
from http.server import ThreadingHTTPServer
from http.cookies import SimpleCookie
import io
import inspect
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tarfile
from threading import Thread, local
import urllib.request
from urllib.parse import urlencode, urlsplit
from zipfile import ZipFile

import pytest
from werkzeug.serving import make_server

from tests.test_wecom_workbench_ingress import ACCOUNT, BUYER, CLIENT, GROUP, ORIGIN, _LocalResponse, callback, wecom_workbench
from tests.test_scrm_trade_inbox import IMG, inbox
from tests.test_scrm_automatic_group_followup import followup
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call
from tests.test_trade_business import product
from tests.test_workbench_connected_api import USERS
from tests.test_workbench_connectivity_buyer_access import BuyerCase, FORWARDED, PASSWORD, PROVIDER_PASSWORD, PROVIDER_PATH
from tests.test_workbench_connectivity_followup import connected_followup
from tests.test_workbench_connectivity_notifications import NotificationResponse, notification_callback_case
from tests.test_workbench_connectivity_platform_queries import OTHER_GROUP
from tests.workbench_browser import headless_browser


USER_CONFIG = {
    "legacy_sha": "ecaabd2dd9bb18712d1f2544b09989631227795d",
    "release_sha": "a849729c9a292891beacbdb21ba5edfafc8fc9a5",
    "browser_switch": "CONNECTIVITY_RELEASE_BROWSER",
    "protected_ports": {19483, 19484, 18082, 18079},
    "shutdown_seconds": 5,
}
REAL_CONNECT = socket.socket.connect
REAL_CONNECT_EX = socket.socket.connect_ex
REAL_BIND = socket.socket.bind
REAL_RESOLVE = socket.getaddrinfo
REAL_CREATE_CONNECTION = socket.create_connection
REAL_SOCKETPAIR = socket.socketpair


def allow_loopback(patch, ports):
    pair_state = local()

    def connect(connection, address):
        assert address[0] == "127.0.0.1" and (address[1] in ports or getattr(pair_state, "creating", False))
        return REAL_CONNECT(connection, address)

    def connect_ex(connection, address):
        assert address[0] == "127.0.0.1" and address[1] in ports
        return REAL_CONNECT_EX(connection, address)

    def bind(connection, address):
        assert address == ("127.0.0.1", 0)
        result = REAL_BIND(connection, address)
        port = connection.getsockname()[1]
        assert port not in USER_CONFIG["protected_ports"]
        ports.add(port)
        return result

    def resolve(host, port, *arguments, **keywords):
        assert host == "127.0.0.1" and (int(port) == 0 or int(port) in ports)
        return REAL_RESOLVE(host, port, *arguments, **keywords)

    def socketpair(*arguments, **keywords):
        pair_state.creating = True
        try:
            return REAL_SOCKETPAIR(*arguments, **keywords)
        finally:
            pair_state.creating = False

    patch.setattr(socket.socket, "connect", connect)
    patch.setattr(socket.socket, "connect_ex", connect_ex)
    patch.setattr(socket.socket, "bind", bind)
    patch.setattr(socket, "getaddrinfo", resolve)
    patch.setattr(socket, "create_connection", REAL_CREATE_CONNECTION)
    patch.setattr(socket, "socketpair", socketpair)


@contextmanager
def running_server(server):
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        try:
            server.shutdown()
        finally:
            server.server_close()
            worker.join(timeout=USER_CONFIG["shutdown_seconds"])
            assert not worker.is_alive()


def save_page(page, directory, name):
    page.screenshot(path=str(directory / (name + ".png")), full_page=True)
    (directory / (name + ".html")).write_text(page.content(), encoding="utf-8")


def sanitize_trace(path, secrets=()):
    source = io.BytesIO(path.read_bytes())
    target = io.BytesIO()
    private = set(filter(None, secrets))
    sensitive = {"cookie", "setcookie", "xcsrftoken", "csrf", "csrftoken", "authorization", "proxyauthorization"}

    def field_name(value):
        return str(value).casefold().replace("-", "").replace("_", "")

    def remember(value, *, cookie=False):
        if isinstance(value, str) and value:
            private.add(value)
            if cookie:
                parsed = SimpleCookie()
                try:
                    parsed.load(value)
                except Exception:
                    return
                private.update(item.value for item in parsed.values() if item.value)

    def collect(value, *, cookies=False):
        if isinstance(value, dict):
            name = field_name(value.get("name", ""))
            if name in sensitive or cookies:
                remember(value.get("value"), cookie=name in {"cookie", "setcookie"})
            for key, item in value.items():
                normalized = field_name(key)
                if normalized in sensitive:
                    remember(item, cookie=normalized in {"cookie", "setcookie"})
                collect(item, cookies=normalized == "cookies")
        elif isinstance(value, list):
            for item in value:
                collect(item, cookies=cookies)
        elif isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith(("{", "[")):
                try:
                    nested = json.loads(stripped)
                except (ValueError, TypeError):
                    pass
                else:
                    collect(nested)
            for match in re.finditer(r'"(?:csrf|csrf_token|csrfToken)"\s*:\s*"([^"\r\n]+)"', value):
                remember(match.group(1))

    with ZipFile(source) as original:
        texts = {}
        for entry in original.infolist():
            content = original.read(entry.filename)
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError:
                continue
            texts[entry.filename] = text
            for line in text.splitlines():
                try:
                    collect(json.loads(line))
                except (ValueError, TypeError):
                    collect(line)
        with ZipFile(target, "w") as sanitized:
            for entry in original.infolist():
                if entry.filename in texts:
                    content = texts[entry.filename]
                    for secret in sorted(private, key=len, reverse=True):
                        content = content.replace(secret, "[redacted]")
                    content = content.encode("utf-8")
                else:
                    content = original.read(entry.filename)
                sanitized.writestr(entry, content)
    with ZipFile(target) as sanitized:
        assert sanitized.testzip() is None
    path.write_bytes(target.getvalue())


def finish_trace(context, path, secrets=()):
    context.tracing.stop(path=str(path))
    sanitize_trace(path, secrets)


def release_version_phase():
    from contextlib import ExitStack, closing
    import copy
    from dataclasses import replace
    import hashlib
    import importlib.util
    import io
    import json
    import os
    from pathlib import Path
    import socket
    import sqlite3
    import sys
    import time
    from types import SimpleNamespace
    import urllib.request
    from urllib.parse import urlencode, urlsplit
    import pytest
    from middle_platform.config import Settings
    from middle_platform.server import create_app
    from middle_platform.workbench import create_app as create_workbench
    from tests.test_catalog_purchase_trade import tool_call
    from tests.test_trade_business import Backend, Clock, product
    from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, BUYER, CLIENT, GROUP, ORIGIN, callback, post_callback

    manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    phase = sys.argv[2]
    final = phase in {"upgrade", "reupgrade"}
    if final:
        from tests import test_workbench_connectivity_followup as followup_module
        from tests import test_workbench_connectivity_manual_targeted as targeted_module
        from tests import test_workbench_connectivity_native_correction as correction_module
        from tests.test_scrm_automatic_group_followup import FollowupHarness
        from tests.test_workbench_connectivity_manual_notice import serve
        from tests.test_workbench_connectivity_patrol import SELLER
        from http.server import ThreadingHTTPServer
    directory = Path(manifest["data"])
    directory.mkdir(parents=True, exist_ok=True)
    scrm_directory = directory / "scrm"
    scrm_directory.mkdir(exist_ok=True)
    clock = Clock()
    checkpoint = directory / "clock.json"
    if checkpoint.exists():
        clock.now = json.loads(checkpoint.read_text(encoding="utf-8")) + 1
    started_at = clock()
    wall_started_at = time.time()
    credentials = {}
    for role in ("api", "internal", "operator", "platform", "model", "messenger", "executor"):
        path = directory / (role + ".key")
        if not path.exists():
            path.write_text("synthetic-release24-" + role * 32, encoding="ascii")
        credentials[role] = path
    route = {"scope": "release24-upgrade", "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    routes = directory / "routes.json"
    routes.write_text(json.dumps([{"route": route, "name": "Synthetic release upgrade group"}]), encoding="utf-8")
    catalog = directory / "phone-catalog.json"
    catalog.write_text(json.dumps({"records": [{"brand_id": "apple", "brand": "苹果", "series_id": "iphone",
        "series": "iPhone", "model_id": "release-15-pro", "model": "iPhone 15 Pro", "attributes": {}}]}), encoding="utf-8")
    values = {"scope": route["scope"], "data_dir": str(directory / "backend"), "background_enabled": False,
        "batch_seconds": 1, "aggregate_seconds": 60, "followup_start_hour": 0, "followup_end_hour": 24,
        "send_enabled": phase == "seed", "phone_catalog_file": str(catalog), "reply_planning_enabled": True,
        "platform_url": "https://platform.release.invalid", "model_url": "https://model.release.invalid",
        "messenger_url": "https://messenger.release.invalid", "model_name": "synthetic-release-model",
        "wecom_group_mode": "production", "wecom_group_routes_file": str(routes), "feishu_enabled": False,
        **{role + "_key_file": str(path) for role, path in credentials.items() if role != "executor"}}
    if final:
        values.update(runtime_mode="full", runtime_source="synthetic", runtime_version=manifest["release_sha"])
    settings = Settings(**values)
    active = {}
    external_calls = []
    model_calls = []
    backend = Backend()
    backend.permissions.update({member: {GROUP} for member in (BUYER, "release-second-buyer")})
    backend.products = [{**product(group=GROUP, model="15 Pro"), "brand": "苹果"}]
    message_calls = []
    ports = set()
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_bind = socket.socket.bind
    real_resolve = socket.getaddrinfo
    real_open = urllib.request.OpenerDirector.open

    class Response(io.BytesIO):
        def __init__(self, value, status=200):
            super().__init__(value if isinstance(value, bytes) else json.dumps(value).encode("utf-8"))
            self.status = status

        def getcode(self):
            return self.status

    def external(opener, request, *arguments, **keywords):
        parsed = urlsplit(request.full_url)
        if parsed.hostname == "127.0.0.1" and parsed.port in ports:
            return real_open(opener, request, *arguments, **keywords)
        payload = json.loads(request.data) if request.data else {}
        external_calls.append((request.get_method(), parsed.netloc, parsed.path))
        if request.full_url.startswith(ORIGIN + "/"):
            response = active["client"].open(parsed.path + ("?" + parsed.query if parsed.query else ""),
                method=request.get_method(), data=request.data, headers=dict(request.header_items()))
            return Response(response.data, response.status_code)
        assert parsed.netloc in {"model.release.invalid", "platform.release.invalid", "messenger.release.invalid"}
        assert request.get_method() == "POST"
        if parsed.netloc == "model.release.invalid":
            assert parsed.path == "/chat/completions"
            model_calls.append(copy.deepcopy(payload))
            tool_names = {entry["function"]["name"] for entry in payload.get("tools", [])}
            if "lookup_phone_models" in tool_names and not any(entry.get("role") == "tool" for entry in payload["messages"]):
                return Response(tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}))
            raw = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "release-15-pro",
                "model_name": "iPhone 15 Pro", "quantity": 1, "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"}}
            if "lookup_phone_models" not in tool_names:
                raw = {field: raw[field] for field in ("intent", "quantity", "filters")}
            text = json.dumps(payload.get("messages", []), ensure_ascii=False)
            return Response(tool_call("finish", {"intents": [] if "出售" in text else [raw]}))
        if parsed.netloc == "messenger.release.invalid":
            if parsed.path.endswith("/inspect"):
                return Response({"state": "unknown"})
            assert parsed.path == "/v1/channel/send"
            message_calls.append(copy.deepcopy(payload))
            if (payload["payload"].get("merchant_id") == "release-followup-buyer"
                    and payload["payload"].get("followup") is False and payload["idempotency_key"].startswith("reply:")):
                return Response({"state": "confirmed", "receiver_visible": False})
            if len(message_calls) == 2:
                raise TimeoutError("synthetic ordinary submission unknown")
            return Response({"state": "submitted", "receiver_visible": False})
        operation = parsed.path.removeprefix("/v1/trade/")
        if operation == "resolve-member":
            target = active.get("targeted")
            if target and payload["wechat_id"] in target.mappings:
                return Response(target.resolve_member(payload["wechat_id"], payload["group_id"]))
            return Response(backend.resolve_member(payload["wechat_id"], payload["group_id"]))
        if operation == "query-goods":
            return Response(backend.query_goods(payload["viewer_id"], payload["filters"], seller_id=payload["seller_id"], group_id=payload["group_id"]))
        if operation in {"result-link", "product-link"}:
            return Response({"url": "https://synthetic-release.invalid/results/" + payload.get("result_id", "product")})
        if operation == "private-channel":
            return Response({"allowed": False})
        if operation == "inspect":
            return Response({"state": "unknown"})
        raise AssertionError("unexpected release operation: " + operation)

    def connect(connection, address):
        assert address[0] == "127.0.0.1" and address[1] in ports
        return real_connect(connection, address)

    def connect_ex(connection, address):
        assert address[0] == "127.0.0.1" and address[1] in ports
        return real_connect_ex(connection, address)

    def bind(connection, address):
        assert address == ("127.0.0.1", 0)
        result = real_bind(connection, address)
        assert connection.getsockname()[1] not in manifest["protected_ports"]
        ports.add(connection.getsockname()[1])
        return result

    def resolve(host, port, *arguments, **keywords):
        assert host == "127.0.0.1" and (int(port) == 0 or int(port) in ports)
        return real_resolve(host, port, *arguments, **keywords)

    with pytest.MonkeyPatch.context() as patch, ExitStack() as resources:
        patch.setattr(socket.socket, "connect", connect)
        patch.setattr(socket.socket, "connect_ex", connect_ex)
        patch.setattr(socket.socket, "bind", bind)
        patch.setattr(socket, "getaddrinfo", resolve)
        patch.setattr(urllib.request.OpenerDirector, "open", external)
        client_file = scrm_directory / "runtime-client.json"
        client_file.write_text(json.dumps({"binding_id": BINDING, "weling_user_id": ACCOUNT, "client_id": str(CLIENT),
            "online": True, "updated_at": int(clock()) - 1}), encoding="utf-8")
        config_path = scrm_directory / "customer_service_config.json"
        if not config_path.exists():
            config_path.write_text(json.dumps({"messaging_channel": "wecom", "binding_id": BINDING, "client_id": str(CLIENT),
                "send_mode": "live", "auth_enabled": False, "auto_reply_enabled": False, "ai_reply_enabled": False,
                "proactive_contacts_enabled": False, "proactive_groups_enabled": False, "high_intent_pipeline_enabled": False,
                "feishu_handoff_enabled": False, "cloud_sync_enabled": False, "MIDDLE_PLATFORM_ENABLED": False,
                "MIDDLE_PLATFORM_EXECUTOR_ENABLED": True, "MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED": True,
                "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED": True, "MIDDLE_PLATFORM_WECOM_POSTING_REMINDERS_ENABLED": True,
                "MIDDLE_PLATFORM_WECOM_GROUP": GROUP, "MIDDLE_PLATFORM_WECOM_INGRESS_MODE": "continuous",
                "MIDDLE_PLATFORM_WECOM_SENDER": "", "MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT": "",
                "MIDDLE_PLATFORM_WECOM_START_AT": int(clock()) - 10, "MIDDLE_PLATFORM_SCOPE": settings.scope,
                "MIDDLE_PLATFORM_URL": ORIGIN}), encoding="utf-8")
        environment = {"SCRM_BASE_DIR": scrm_directory, "SCRM_DB_PATH": scrm_directory / "customer_service.db",
            "SCRM_ENV_FILE": scrm_directory / "isolated.env", "SCRM_BINDING_ID": BINDING, "SCRM_WELING_USER_ID": ACCOUNT,
            "SCRM_CLIENT_STATE_FILE": client_file, "SCRM_TRADE_INBOX_ENABLED": "1",
            "MIDDLE_PLATFORM_API_KEY": credentials["api"].read_text(encoding="ascii"),
            "MIDDLE_PLATFORM_EXECUTOR_KEY": credentials["executor"].read_text(encoding="ascii")}
        for name in tuple(os.environ):
            if name.upper().startswith(("SCRM_", "MIDDLE_PLATFORM_", "WECOM_", "WORKBENCH_", "AUTOLOOP_", "WEILING_")) or name.upper() == "DB_PATH":
                patch.delenv(name)
        for name, value in environment.items():
            patch.setenv(name, str(value))
        Path(environment["SCRM_ENV_FILE"]).touch(exist_ok=True)
        source_path = Path.cwd() / "integrations" / "scrm106"
        patch.syspath_prepend(str(source_path))
        spec = importlib.util.spec_from_file_location("release24_isolated_scrm", source_path / "wecom_customer_service_demo.py")
        scrm = importlib.util.module_from_spec(spec)
        patch.setitem(sys.modules, spec.name, scrm)
        spec.loader.exec_module(scrm)
        patch.setattr(scrm, "now_ts", clock)
        scrm.ensure_database()

        def construct(selected, **options):
            configured = replace(selected, data_dir=settings.data_dir, phone_catalog_file=str(catalog),
                platform_url=settings.platform_url, platform_key_file=settings.platform_key_file,
                model_url=settings.model_url, model_key_file=settings.model_key_file, model_name=settings.model_name,
                messenger_url=settings.messenger_url, messenger_key_file=settings.messenger_key_file,
                reply_planning_enabled=True)
            if final:
                adapters = dict(options.pop("trade_adapters", {}))
                adapters.pop("recognizer", None)
                adapters.pop("backend", None)
                adapters.pop("messenger", None)
                adapters["clock"] = clock
                options["trade_adapters"] = adapters
            application = create_app(configured, **options)
            service = application.extensions["trade_service"]
            service.clock = service.store.clock = service.group_whitelist.clock = clock
            if final:
                service.runtime_send_after = clock()
            active["application"] = application
            active["client"] = application.test_client()
            return application

        application = construct(settings)
        service = application.extensions["trade_service"]
        source = SimpleNamespace(scrm=scrm, patch=patch, receipts=[], start=int(clock()) - 10)
        source.trade = SimpleNamespace(clock=clock, settings=settings, credentials={role: path for role, path in credentials.items() if role != "executor"},
            application=application, client=application.test_client(), service=service, store=service.store)
        source.submit = lambda payload: post_callback(scrm, payload)
        source.deliver_once = lambda: scrm.middle_platform_bridge().deliver_once()

        def rows(table):
            assert table in {"messages", "middle_platform_source_outbox", "middle_platform_outbound"}
            with closing(scrm.db_connect()) as connection:
                return [dict(row) for row in connection.execute("SELECT * FROM " + table)]

        source.rows = rows
        source.open_upstream = lambda request, timeout=None: external(None, request, timeout=timeout)
        frontend = create_workbench(directory / "connected", mode="connected", remote_url=ORIGIN,
            remote_username=settings.operator_id, remote_password_file=settings.operator_key_file,
            users={"admin": {"password": "synthetic-release-admin", "role": "admin"}}).test_client()
        logged_in = frontend.post("/api/session", json={"username": "admin", "password": "synthetic-release-admin"})
        assert logged_in.status_code == 200, logged_in.text
        csrf = {"X-CSRF-Token": logged_in.json["csrf"]}

        def run():
            response = active["application"].test_client().post("/internal/run", json={"events": []},
                headers={"Authorization": "Bearer " + credentials["internal"].read_text(encoding="ascii")})
            assert response.status_code == 200, response.text

        def bind_application(selected):
            source.trade.application = selected
            source.trade.client = selected.test_client()
            source.trade.service = selected.extensions["trade_service"]
            source.trade.store = source.trade.service.store
            source.trade.settings = source.trade.service.settings
            active["application"] = selected
            active["client"] = selected.test_client()

        phase_actions = {}

        if phase == "seed":
            current = frontend.get("/api/workbench/wecom-group-whitelist").json
            response = frontend.put("/api/workbench/wecom-group-whitelist", headers=csrf, json={"expected_version": current["version"],
                "route_revision": current["route_revision"], "selections": [{"route": route, "category": "production"}]})
            assert response.status_code == 200, response.text
            policy = frontend.get("/api/state").json["policies"]
            response = frontend.post("/api/workbench/policies", headers=csrf, json={"expected_version": policy["version"],
                "values": {"batch_seconds": 1, "followup_daily_limit": 3}, "reason": "Synthetic seed policy persists"})
            assert response.status_code == 200, response.text
            assert not source.deliver_once()
            originals = []
            for index, member in enumerate((BUYER, "release-second-buyer"), 1):
                clock.advance(1)
                raw = callback("release-legacy-" + str(index), int(clock()), sender=member, text="求购 iPhone 15 Pro 256G 1台")
                originals.append(raw)
                assert source.submit(raw) == source.submit(raw) == (200, b"ok")
                assert source.deliver_once()
                clock.advance(2)
                run()
            (directory / "originals.json").write_text(json.dumps(originals), encoding="utf-8")
            assert service.store.list("demand") and len(message_calls) == 2, service.store.list("issue")
            assert {row["state"] for row in service.store.actions() if row["kind"] == "message"} == {"submitted", "unknown"}
            from scrm_middle_platform import MiddlePlatformExecutor, WECOM_POSTING_CLASS, WECOM_POSTING_TEXT
            from scrm_operations import OperationsStore

            legacy_provider = []

            def send_legacy(client, conversation, text):
                assert (client, conversation, text) == (CLIENT, GROUP, WECOM_POSTING_TEXT)
                legacy_provider.append({"client": client, "conversation": conversation, "text": text})
                if len(legacy_provider) == 2:
                    raise TimeoutError("synthetic legacy provider accepted without a receipt")
                return {"code": 200}

            executor = MiddlePlatformExecutor(scrm.db_connect, lambda: scrm.CONFIG,
                send_text=lambda *_arguments: pytest.fail("personal sender is outside release24"),
                validate_target=lambda *_arguments: pytest.fail("personal target is outside release24"),
                inspect_echo=lambda *_arguments: pytest.fail("personal echo is outside release24"),
                send_wecom_text=send_legacy, clock=clock)
            legacy_receipts = []
            for index, record in enumerate(source.rows("middle_platform_source_outbox"), 1):
                body = {"scope": settings.scope, "idempotency_key": "release-legacy-outbound-" + str(index),
                    "payload": {"conversation_id": GROUP, "group_id": GROUP, "text": WECOM_POSTING_TEXT,
                        "message_class": WECOM_POSTING_CLASS, "source_event_id": record["event_id"]}}
                legacy_receipts.append(executor.send(body, "Bearer " + credentials["executor"].read_text(encoding="ascii")))
            assert {record["state"] for record in legacy_receipts} == {"submitted", "unknown"}
            assert len(legacy_provider) == 2
            operations = OperationsStore(scrm.db_connect, clock=clock)
            assert operations.create_flow(["release-member-pending", "release-member-review"], run_id="release-pending-flow")["status"] == "active"
            assert operations.set_member_stage("release-member-review", "needs_review", run_id="release-pending-flow") == 1
            operations.defer_until_window("release-wait", {"run_id": "release-pending-flow", "stage": "first_greeting"})
            assert operations.acquire("release-held-stage", "release-phase-seed", lease_seconds=86400)
        else:
            assert not source.deliver_once()
            for raw in json.loads((directory / "originals.json").read_text(encoding="utf-8")):
                assert source.submit(raw) == (200, b"ok")
            assert not source.deliver_once()
            response = frontend.get("/api/state")
            assert response.status_code == 200
            original_state = response.json
            legacy_demands = [row for row in original_state["demands"] if row["buyer_id"] in {BUYER, "release-second-buyer"}]
            assert len(legacy_demands) == 2
            assert all(row["quantity"] == 1 and row["filters"] == {"brand": "苹果", "model": "15 Pro", "capacity": "256G"}
                for row in legacy_demands)
            original_messages = [row for row in source.trade.store.actions() if row["kind"] == "message"
                and row["merchant_id"] in {BUYER, "release-second-buyer"}]
            assert {row["state"] for row in original_messages} == {"submitted", "unknown"}
            assert all(row["attempts"] == 1 for row in original_messages)
            assert original_state["policies"]["values"]["followup_daily_limit"] == (3 if phase == "upgrade" else 4)
            phase_actions["legacy_public_readback"] = {"demands": legacy_demands, "messages": original_messages,
                "policy": original_state["policies"]}
            assert message_calls == []
            if phase == "upgrade":
                with ExitStack() as targeted_resources, patch.context() as targeted_patch:
                    targeted_patch.setattr(targeted_module, "create_backend", construct)
                    targeted = targeted_module.TargetedCase(source, targeted_patch, directory, targeted_resources)
                    active["targeted"] = targeted
                    ports.update(targeted.ports)
                    targeted_patch.setattr(socket.socket, "connect", connect)
                    targeted_patch.setattr(socket, "getaddrinfo", resolve)
                    targeted_patch.setattr(urllib.request.OpenerDirector, "open", external)
                    bind_application(targeted.backend)
                    targeted_records = []
                    for outcome in ("submitted", "unknown"):
                        action = targeted.action()
                        if outcome == "unknown":
                            targeted.native.vendor_result = TimeoutError("synthetic targeted provider accepted without a receipt")
                        clock.advance(1)
                        response = targeted.send(action)
                        assert response.status_code == 200, response.text
                        record = response.json
                        assert record["receipt"]["status"] == outcome, record
                        assert record["status"] == ("submitted" if outcome == "submitted" else "pending_review"), record
                        targeted_records.append(record)
                    assert len(targeted.native.calls) == 2
                    phase_actions["targeted"] = targeted_records
                    phase_actions["targeted_provider_calls"] = len(targeted.native.calls)
                    phase_actions["targeted_machine_posts"] = sum(method == "POST" for method, _path in targeted.endpoints)
                    with closing(scrm.db_connect(mode="ro")) as connection:
                        phase_actions["targeted_machine"] = {row["request_id"]: json.loads(row["receipt_json"])
                            for row in connection.execute("SELECT * FROM manual_group_targeted")}
                    from tests.test_scrm_manual_group_send import NoticeHarness

                    notice = NoticeHarness(source, targeted_patch, directory)
                    notice_action = notice.action()
                    status, receipt = notice.send(notice_action)
                    assert status == 200 and receipt["status"] == "submitted", receipt
                    phase_actions["manual_notice"] = receipt
                    assert len(notice.calls) == 1
                with ExitStack() as correction_resources, patch.context() as correction_patch:
                    native = correction_module.CorrectionHarness(source, correction_patch, directory)
                    native_server = ThreadingHTTPServer(("127.0.0.1", 0), scrm.CallbackHandler)
                    native_origin = serve(correction_resources, native_server)
                    ports.add(native_server.server_port)
                    correction_patch.setattr(correction_module, "create_backend", construct)
                    case = correction_module.CorrectionCase(source, correction_patch, directory,
                        correction_resources, native, native_origin, ports)
                    bind_application(case.application)
                    backend.permissions[SELLER] = {GROUP}
                    correction_patch.setattr(urllib.request.OpenerDirector, "open", external)
                    case.enable()
                    case.enable_reminders()
                    assert case.snapshot_roster()["available"] is True
                    assert case.controls()["patrol"]["effective"] and case.controls()["reminders"]["effective"]
                    records = []
                    for outcome in ("submitted", "unknown"):
                        native.outcome = outcome if outcome == "submitted" else TimeoutError("synthetic correction provider accepted without a receipt")
                        event_id, raw = case.submit()
                        clock.advance(2)
                        case.run()
                        record, = [entry for entry in case.store.list("posting_record") if entry["event_id"] == event_id]
                        action = case.store.action(record["action_key"])
                        assert action["state"] == outcome and action["attempts"] == 1, action
                        outbound = case.store.get("wecom_group_native_outbound", action["outcome"]["native_action_key"])
                        assert outbound["status"] == outcome, outbound
                        key = outbound["native_action_key"]
                        assert len(key) == 64 and all(character in "0123456789abcdef" for character in key)
                        assert key == outbound["id"] == action["outcome"]["native_action_key"] and key != action["action_key"]
                        assert outbound["business_action_key"] == action["action_key"] == record["action_key"]
                        decision = outbound["decision"]
                        assert decision["source_event_id"] == event_id and decision["record_version"] == record["_version"]
                        assert decision["authorization"] == action["payload"]["authorization"]
                        assert set(decision["authorization"]) == {"route_epoch", "patrol_activation_id", "reminder_activation_id",
                            "roster_version", "membership_id", "process_activation"}
                        assert decision["target"]["member_id"] == raw["data"]["sender"]
                        assert decision["target"]["membership_id"] == decision["authorization"]["membership_id"]
                        check = case.store.action("posting-check:" + event_id)
                        issue = case.store.get("issue", record["issue_id"])
                        assert check["state"] == "confirmed" and issue["state"] == "open"
                        assert any(entry["name"] == "group_posting_violation" and entry["subject"] == event_id
                            for entry in case.store.evidence())
                        with closing(scrm.db_connect(mode="ro")) as connection:
                            machine_row = dict(connection.execute("SELECT * FROM wecom_native_quotes WHERE action_key=?", (key,)).fetchone())
                        machine_request, machine_receipt = json.loads(machine_row["request_json"]), json.loads(machine_row["receipt_json"])
                        native_action = outbound["action"]
                        assert machine_request == {"purpose": native_action["purpose"], "decision": native_action["decision"],
                            "contract": native_action["contract"], "action": {field: native_action[field] for field in
                                ("action_key", "route", "operation", "mention_member_ids", "quote", "text")}}
                        assert machine_receipt["request"] == machine_request and machine_receipt["status"] == outcome
                        assert machine_receipt["id"] == machine_receipt["action_key"] == key
                        records.append({"event_id": event_id, "raw": raw, "record": record, "action": action, "outbound": outbound,
                            "check": check, "issue": issue, "machine_row": machine_row})
                    assert len(native.calls) == 2
                    assert len({entry["outbound"]["native_action_key"] for entry in records}) == 2
                    record = records[0]["record"]
                    response = case.client.post("/api/matters/issue/" + record["issue_id"] + "/decisions", headers=case.csrf,
                        json={"decision": "mark_false_positive", "reason": "Synthetic release confirmed false positive",
                            "expected_version": case.store.get("issue", record["issue_id"])["_version"],
                            "subject_expected_version": case.store.get("batch", record["batch_id"])["_version"]})
                    assert response.status_code == 200, response.text
                    resolved = case.store.get("posting_record", record["id"])
                    assert resolved["resolution"] == "mark_false_positive" and resolved["_version"] == record["_version"] + 1
                    assert case.store.get("issue", record["issue_id"])["state"] == "resolved"
                    assert case.store.get("wecom_group_native_outbound", records[0]["outbound"]["id"]) == records[0]["outbound"]
                    assert any(entry["name"] == "human_decision" and entry["subject"] == record["issue_id"]
                        and entry["data"]["decision"]["decision"] == "mark_false_positive" for entry in case.store.evidence())
                    phase_actions["correction"] = records
                    phase_actions["false_positive"] = resolved
                    phase_actions["correction_provider_calls"] = len(native.calls)
                with ExitStack() as followup_resources, patch.context() as followup_patch:
                    machine = FollowupHarness(source, followup_patch, directory)
                    followup_patch.setattr(followup_module, "create_backend", construct)
                    case = followup_module.FollowupCase(machine, directory, followup_resources)
                    ports.update(case.ports)
                    followup_patch.setattr(socket.socket, "connect", connect)
                    followup_patch.setattr(socket, "getaddrinfo", resolve)
                    followup_patch.setattr(urllib.request.OpenerDirector, "open", external)
                    bind_application(case.application)
                    backend.products = []
                    backend.permissions["release-followup-buyer"] = {GROUP}
                    clock.advance(1)
                    descriptor = machine.source("release-new-followup", text="求购 iPhone 15 Pro 256G 1台", sender="release-followup-buyer")
                    clock.advance(2)
                    case.run()
                    backend.products = [{**product(group=GROUP, model="15 Pro"), "brand": "苹果"}]
                    case.catalog(backend.products)
                    clock.advance(60)
                    case.run()
                    stored = case.service.store
                    demand, = [entry for entry in stored.list("demand") if entry["last_batch_id"] == stored.event_record(descriptor["event_id"])["result"]["batch_id"]]
                    matches = [entry for entry in stored.actions() if entry["payload"].get("followup") and entry["subject"] == demand["id"]]
                    assert len(matches) == 1, {"demand": demand, "now": clock(), "next_window": case.service._next_window(),
                        "settings": {field: getattr(case.service.settings, field) for field in ("reply_planning_enabled", "send_enabled", "aggregate_seconds", "followup_daily_limit", "unanswered_limit")},
                        "group_current": case.service._entity_group_current(demand, sending=True),
                        "group": case.service.workbench_control.demand_group(demand), "runtime_after": case.service.runtime_send_after,
                        "control_after": case.service.runtime.execution_after(GROUP, ACCOUNT, (demand,)),
                        "source_current": case.service.runtime.followup_source_current(demand, GROUP)}
                    action, = matches
                    assert demand["state"] == "paused" and demand["pause_reason"] == "no_response" and action["state"] == "submitted", (demand, action)
                    assert demand["unanswered"] == 1 and sum(demand["quota"].values()) == 1 and action["attempts"] == 1
                    paused = copy.deepcopy(demand)
                    automatic = stored.get("automatic_wecom_group_followup", action["action_key"])
                    assert automatic["wire"]["action_key"] == action["action_key"] and automatic["wire"]["kind"] == "automatic_group_followup"
                    assert machine.calls == [(11029, {"conversation_id": GROUP, "content": automatic["wire"]["text"]},
                        {"client_id": CLIENT, "bound_only": True})]
                    with closing(scrm.db_connect(mode="ro")) as connection:
                        automatic_row = dict(connection.execute("SELECT * FROM automatic_group_followups WHERE action_key=?", (action["action_key"],)).fetchone())
                    assert json.loads(automatic_row["action_json"]) == automatic["wire"]
                    automatic_receipt = json.loads(automatic_row["receipt_json"])
                    assert automatic_receipt["status"] == "submitted" and automatic_receipt["receiver_visible"] is False
                    before_quota = copy.deepcopy(demand["quota"])
                    resume = {"decision": "resume", "reason": "Synthetic release direct no-response resume", "expected_version": demand["_version"]}
                    response = case.client.post("/api/matters/demand/" + demand["id"] + "/decisions", headers=case.csrf,
                        json=resume)
                    assert response.status_code == 200, response.text
                    assert response.json["unanswered"] == 0 and response.json["quota"] == before_quota
                    assert response.json["state"] == "active" and response.json["pause_reason"] == "" and response.json["automation_after"] == clock()
                    audit, = [entry for entry in stored.evidence() if entry["name"] == "human_decision" and entry["subject"] == demand["id"]
                        and entry["data"].get("decision") == resume]
                    assert audit["source"] == "operator" and audit["data"]["target_kind"] == "demand"
                    assert stored.action(action["action_key"]) == action and stored.get("automatic_wecom_group_followup", action["action_key"]) == automatic
                    assert len(machine.calls) == 1
                    phase_actions["followup"] = {"descriptor": descriptor, "paused": paused, "demand": response.json, "action": action,
                        "automatic": automatic, "machine_row": automatic_row, "resume_audit": audit,
                        "inventory_refreshed_at": stored.get("match_check", legacy_demands[0]["id"])["checked_at"]}
                    phase_actions["policy_after"] = case.state()["policies"]
                    phase_actions["followup_provider_calls"] = len(machine.calls)
                (directory / "new-records.json").write_text(json.dumps(phase_actions, ensure_ascii=False, indent=2), encoding="utf-8")
            elif phase == "reupgrade":
                from tests.test_scrm_trade_inbox import LOCAL_HOST, local_request

                history = json.loads((directory / "new-records.json").read_text(encoding="utf-8"))
                for prefix, filename in (("MIDDLE_PLATFORM_MANUAL_GROUP_TARGETED_", "targeted.key"),
                                         ("MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_", "native-quote.key")):
                    for suffix, value in {"ENABLED": "true", "GROUP": GROUP, "KEY_FILE": str(directory / filename)}.items():
                        patch.setenv(prefix + suffix, value)
                for name in ("MANUAL_TARGETED_READER", "MANUAL_TARGETED_RECEIPT_VERIFIER",
                             "WECOM_NATIVE_CORRECTION_SENDER", "WECOM_NATIVE_CORRECTION_VERIFIER",
                             "WECOM_NATIVE_CORRECTION_CONTRACT", "WECOM_NATIVE_CORRECTION_TARGET_READER"):
                    patch.setattr(scrm, name, None, raising=False)
                patch.setattr(scrm, "probe_client", lambda *_arguments, **_keywords: pytest.fail("history GET cannot probe current identity"))
                patch.setattr(scrm, "weiling_exec_command", lambda *_arguments, **_keywords: pytest.fail("history GET cannot submit a provider command"))
                machine_calls = []

                class HistoryHandler(scrm.CallbackHandler):
                    def native_group_quote_request(self, parsed):
                        machine_calls.append((self.command, parsed.path))
                        return super().native_group_quote_request(parsed)

                native_server = ThreadingHTTPServer(("127.0.0.1", 0), HistoryHandler)
                native_origin = serve(resources, native_server)
                ports.add(native_server.server_port)
                application = construct(replace(settings, wecom_group_native_enabled=True,
                    wecom_group_native_url=native_origin, wecom_group_native_key_file=str(directory / "native-quote.key"),
                    manual_group_targeted_enabled=True, manual_group_targeted_url=native_origin,
                    manual_group_targeted_key_file=str(directory / "targeted.key")))
                bind_application(application)
                service = source.trade.service
                readbacks = []
                for record in history["targeted"]:
                    fields = {**route, "operator": record["operator"], "role": record["role"], "request_id": record["request_id"]}
                    status, raw, _headers = local_request(scrm, "/v1/channel/wecom-manual-group-targeted?" + urlencode(fields),
                        (LOCAL_HOST, ("Authorization", "Bearer " + (directory / "targeted.key").read_text(encoding="ascii"))), method="GET")
                    assert status == 200, raw
                    receipt = json.loads(raw)
                    assert receipt == history["targeted_machine"][record["request_id"]]
                    readbacks.append(receipt)
                for record in history["correction"]:
                    key = record["outbound"]["native_action_key"]
                    fields = {**route, "action_key": key}
                    status, raw, _headers = local_request(scrm, "/v1/channel/wecom-group-native?" + urlencode(fields),
                        (LOCAL_HOST, ("Authorization", "Bearer " + (directory / "native-quote.key").read_text(encoding="ascii"))), method="GET")
                    assert status == 200, raw
                    receipt = json.loads(raw)
                    assert receipt == json.loads(record["machine_row"]["receipt_json"])
                    readbacks.append(receipt)
                    before = service.store.get("wecom_group_native_outbound", key)
                    after = service.posting.outbound.reconcile(key)
                    assert after == before
                assert machine_calls == [("GET", "/v1/channel/wecom-group-native")]
                assert message_calls == []
                phase_actions.update(history_gets=readbacks, machine_calls=machine_calls, provider_calls=0)
        checkpoint.write_text(json.dumps(clock()), encoding="utf-8")
        captured = {"phase": phase, "pid": os.getpid(), "source_root": str(Path.cwd()), "version": manifest["release_sha"] if final else manifest["legacy_sha"],
            "started_at": started_at, "ended_at": clock(), "wall_started_at": wall_started_at, "wall_ended_at": time.time(), "ports": sorted(ports),
            "message_calls": len(message_calls), "external_calls": external_calls, "actions": phase_actions, "databases": {}}
    for name, filename in {"trade": directory / "backend" / "trade.sqlite3", "management": directory / "backend" / "workbench-management.sqlite3",
                           "scrm": scrm_directory / "customer_service.db"}.items():
        assert filename.is_file()
        backup_path = Path(manifest["reports"]) / (phase + "-" + name + ".sqlite3")
        with closing(sqlite3.connect(filename.as_uri() + "?mode=ro", uri=True)) as original, closing(sqlite3.connect(backup_path)) as backup:
            assert original.execute("PRAGMA quick_check").fetchone() == ("ok",)
            original.backup(backup)
            assert backup.execute("PRAGMA quick_check").fetchone() == ("ok",)
            backup.row_factory = sqlite3.Row
            tables = [row[0] for row in backup.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            summary = {table: [dict(row) for row in backup.execute('SELECT * FROM "' + table.replace('"', '""') + '"')] for table in tables}
            assert any(summary.values()), name
            schema = {table: [dict(row) for row in backup.execute('PRAGMA table_info("' + table.replace('"', '""') + '")')] for table in tables}
            captured["databases"][name] = {"path": str(filename), "backup": str(backup_path), "tables": summary, "schema": schema,
                "sha256": hashlib.sha256(backup_path.read_bytes()).hexdigest()}
    Path(manifest["reports"], phase + ".json").write_text(json.dumps(captured, ensure_ascii=False, indent=2), encoding="utf-8")


def test_release_nonempty_three_databases_survive_four_separate_version_processes(tmp_path):
    import hashlib

    repository = Path(__file__).resolve().parents[1]
    reports = tmp_path / "phase-reports"
    reports.mkdir()
    sources = {}
    for version in ("legacy", "release"):
        sha = USER_CONFIG[version + "_sha"]
        archive = subprocess.run(["git", "archive", "--format=tar", sha], cwd=repository, capture_output=True, check=True)
        directory = tmp_path / (version + "-source")
        directory.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as snapshot:
            for entry in snapshot.getmembers():
                assert (directory / entry.name).resolve().is_relative_to(directory.resolve())
                assert not entry.issym() and not entry.islnk()
            snapshot.extractall(directory, filter="data")
        sources[version] = directory
    manifest = {"legacy_sha": USER_CONFIG["legacy_sha"], "release_sha": USER_CONFIG["release_sha"],
        "protected_ports": sorted(USER_CONFIG["protected_ports"]),
        "data": str(tmp_path / "same-nonempty-data"), "reports": str(reports)}
    manifest_path = tmp_path / "phase-manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    program = inspect.getsource(release_version_phase) + "\nrelease_version_phase()\n"
    observations = []
    for phase, version in (("seed", "legacy"), ("upgrade", "release"), ("rollback", "legacy"), ("reupgrade", "release")):
        environment = {name: value for name, value in os.environ.items() if not name.upper().startswith(
            ("TRADE_", "MIDDLE_PLATFORM_", "Q13_", "SCRM_", "ORCA_", "WECOM_", "WORKBENCH_", "AUTOLOOP_", "WEILING_"))}
        environment.update(PYTHONPATH=str(sources[version]), PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
        result = subprocess.run([sys.executable, "-X", "utf8", "-c", "import sys; exec(sys.stdin.read())", str(manifest_path), phase], cwd=sources[version],
            env=environment, input=program, capture_output=True, text=True, encoding="utf-8", timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        (reports / (phase + ".log")).write_text(result.stdout + result.stderr, encoding="utf-8")
        assert result.returncode == 0, phase + ": " + result.stderr[-9000:]
        observations.append(json.loads((reports / (phase + ".json")).read_text(encoding="utf-8")))
    assert len({item["pid"] for item in observations}) == 4
    assert all(item["message_calls"] == 0 for item in observations[2:])
    assert len({item["databases"]["trade"]["path"] for item in observations}) == 1
    for name in ("trade", "management", "scrm"):
        assert len({item["databases"][name]["path"] for item in observations}) == 1
    assert observations[1]["databases"]["scrm"]["tables"].get("manual_group_targeted")
    seed_demands = {row["id"]: json.loads(row["body"]) for row in observations[0]["databases"]["trade"]["tables"]["trade_entities"]
        if row["kind"] == "demand"}
    assert len(seed_demands) == 2
    changes = []
    comparisons = []
    for earlier, later in zip(observations, observations[1:]):
        upgrading = earlier["phase"] == "seed" and later["phase"] == "upgrade"
        for database, contents in earlier["databases"].items():
            current = later["databases"][database]
            for table, previous_rows in contents["tables"].items():
                assert table in current["tables"]
                columns = [column["name"] for column in contents["schema"][table]]
                primary = [column["name"] for column in sorted(contents["schema"][table], key=lambda column: column["pk"]) if column["pk"]]
                assert set(columns) <= {column["name"] for column in current["schema"][table]}
                assert primary == [column["name"] for column in sorted(current["schema"][table], key=lambda column: column["pk"]) if column["pk"]]
                identifiers = primary or columns
                current_rows = {tuple(row[column] for column in identifiers): row for row in current["tables"][table]}
                assert len(current_rows) == len(current["tables"][table])
                for previous in previous_rows:
                    identity = tuple(previous[column] for column in identifiers)
                    assert identity in current_rows, (earlier["phase"], later["phase"], database, table, identity)
                    retained = current_rows[identity]
                    expected = dict(previous)
                    reason = ""
                    if database == "scrm" and table == "settings" and previous["key"] == "schema_version":
                        expected["updated_at"] = int(later["started_at"])
                        reason = "schema_version startup observation timestamp"
                    elif upgrading and database == "scrm" and table == "conversations":
                        assert previous["conversation_id"] == GROUP
                        latest = max(json.loads(row["raw_json"])["data"]["send_time"] for row in later["databases"]["scrm"]["tables"]["messages"])
                        expected.update(last_message_at=latest, updated_at=latest)
                        reason = "normal callback advances the existing group conversation timestamp"
                    elif upgrading and database == "trade" and table == "trade_entities" and previous["kind"] == "wecom_group_whitelist":
                        assert previous["id"] == "current" and retained["body"] == previous["body"]
                        expected.update(version=previous["version"] + 2, updated_at=later["actions"]["policy_after"]["history"][-1]["at"])
                        reason = "public connected fixture setup re-saves the same whitelist without changing route or epoch"
                    elif upgrading and database == "trade" and table == "trade_entities" and previous["id"] in seed_demands and previous["kind"] in {"demand", "match_check"}:
                        original_body = json.loads(previous["body"])
                        refreshed_at = later["actions"]["followup"]["inventory_refreshed_at"]
                        body = {**original_body, "data_source": "simulation", "dataset_id": "business-test-inventory"}
                        if previous["kind"] == "demand":
                            body["last_snapshot_at"] = refreshed_at
                        else:
                            legacy = seed_demands[previous["id"]]
                            stock_version = hashlib.sha256(json.dumps([{**product(group=GROUP, model="15 Pro"), "brand": "苹果"}], sort_keys=True).encode("utf-8")).hexdigest()
                            body.update(checked_at=refreshed_at, catalog_version=None, model_queries=[], query_receipt={
                                "schema_version": 1, "queried_at": refreshed_at, "outcome": "matched", "reason_code": "",
                                "query": {"viewer_id": legacy["merchant_id"], "filters": legacy["filters"], "seller_id": "", "group_id": ""},
                                "source": {"id": "offline-business-inventory", "domain": "synthetic", "dataset_id": "business-test-inventory",
                                    "version": "sha256:" + stock_version, "observed_at": None},
                                "coverage": {"complete": True, "basis": "full_enumeration"}})
                        assert json.loads(retained["body"]) == body
                        expected.update(body=retained["body"], version=previous["version"] + 1, updated_at=refreshed_at)
                        reason = "normal complete inventory refresh adds explicit synthetic lineage while preserving original demand and matches"
                    elif upgrading and database == "management" and table == "trade_entities" and previous["kind"] == "policy":
                        original_body, current_body = json.loads(previous["body"]), json.loads(retained["body"])
                        assert original_body["values"]["followup_daily_limit"] == 3
                        values = {**original_body["values"], "followup_daily_limit": 4, "followup_start_hour": 9,
                            "followup_end_hour": 21, "unanswered_limit": 1}
                        assert current_body["version"] == original_body["version"] + 1 and current_body["values"] == values
                        assert current_body["history"][:-1] == original_body["history"]
                        history = current_body["history"][-1]
                        assert history["before"] == original_body["values"] and history["after"] == values
                        assert history["reason"] == "合成普通跟进策略" and history["operator"] == original_body["history"][-1]["operator"]
                        assert history["changes"] == [{"key": field, "before": original_body["values"][field], "after": values[field]}
                            for field in sorted(values) if original_body["values"][field] != values[field]]
                        assert later["wall_started_at"] <= retained["updated_at"] <= later["wall_ended_at"]
                        assert current_body == {**original_body, "version": original_body["version"] + 1,
                            "values": values, "history": [*original_body["history"], history]}
                        expected.update(body=retained["body"], version=previous["version"] + 1, updated_at=retained["updated_at"])
                        reason = "explicit authenticated policy change retains the prior history and records its exact before and after"
                    assert {column: retained[column] for column in columns} == expected, (earlier["phase"], later["phase"], database, table, identity, reason)
                    comparisons.append({"from": earlier["phase"], "to": later["phase"], "database": database, "table": table,
                        "primary_key": dict(zip(identifiers, identity)), "columns": columns})
                    if reason:
                        changes.append({**comparisons[-1], "reason": reason})
    for observation in observations:
        assert observation["source_root"] == str(sources["legacy" if observation["phase"] in {"seed", "rollback"} else "release"])
        assert observation["version"] == USER_CONFIG[("legacy" if observation["phase"] in {"seed", "rollback"} else "release") + "_sha"]
        assert not set(observation["ports"]) & USER_CONFIG["protected_ports"]
        for database in observation["databases"].values():
            assert hashlib.sha256(Path(database["backup"]).read_bytes()).hexdigest() == database["sha256"]
    (reports / "preservation.json").write_text(json.dumps({"compared_rows": comparisons, "legal_changes": changes},
        ensure_ascii=False, indent=2), encoding="utf-8")


def login_workbench(page, origin, password, *, destination="/#business"):
    page.goto(origin + destination)
    page.locator('#login-form input[name="username"]').fill("admin")
    page.locator('#login-form input[name="password"]').fill(password)
    page.locator('#login-form button[type="submit"]').click()
    page.locator("#login-form").wait_for(state="hidden")


def authenticate_buyer(page, origin, destination, actor):
    page.goto(origin + PROVIDER_PATH + "/login?" + urlencode({"next": destination}))
    page.locator('input[name="username"]').fill(actor)
    page.locator('input[name="password"]').fill(PROVIDER_PASSWORD)
    with page.expect_response(lambda response: response.request.method == "POST"
                             and response.url.startswith(origin + PROVIDER_PATH + "/login")) as submitted:
        page.locator("form button").click()
    assert submitted.value.status == 302
    page.locator("#goods-products .product-row").first.wait_for()


def attach_image(page, filename):
    with page.expect_file_chooser() as chooser:
        page.locator("#attach").click()
    chooser.value.set_files(str(filename))


def submit_modal(page, origin, path, reason, *, expected_status=200):
    modal = page.locator("#modal")
    modal.locator('[name="reason"]').fill(reason)
    with ExitStack() as requests:
        refreshed = requests.enter_context(page.expect_response(lambda response:
            response.url == origin + "/api/workbench/state" and response.request.method == "GET")) if expected_status == 200 else None
        submitted = requests.enter_context(page.expect_response(lambda response: response.url == origin + path
            and response.request.method == "POST"))
        modal.locator("[data-modal-submit]").click()
    assert submitted.value.status == expected_status
    if refreshed:
        refreshed.value.finished()
        modal.wait_for(state="hidden")
    return submitted.value.json()


@pytest.mark.parametrize("missing", ["", "model", "catalog", "inventory"])
def test_release_standard_full_retains_source_and_continues_independent_stages(wecom_workbench, tmp_path, missing):
    from middle_platform.recognition import TradeRecognizer

    catalog = tmp_path / "release-phone-catalog.json"
    catalog.write_text(json.dumps({"records": [{"brand_id": "apple", "brand": "苹果", "series_id": "iphone",
        "series": "iPhone", "model_id": "release-15-pro", "model": "iPhone 15 Pro", "attributes": {}}]}), encoding="utf-8")
    raw = {"intent": "buy", "brand_source": "explicit", "catalog_model_id": "release-15-pro",
        "model_name": "iPhone 15 Pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"}, "quantity": 1}
    model = ScriptedModel(tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}), tool_call("finish", {"intents": [raw]}))
    options = {"runtime_version": USER_CONFIG["release_sha"], "phone_catalog_file": str(catalog), "batch_seconds": 1,
        "reply_planning_enabled": True}
    if missing == "model":
        options["model_url"] = ""
    if missing == "catalog":
        options["phone_catalog_file"] = ""
        model = ScriptedModel(tool_call("finish", {"intents": [raw]}))
    with notification_callback_case(tmp_path / "standard-full", wecom_workbench, **options) as case:
        original = case.transport.open
        queries = []

        def external(request, timeout=None):
            parsed = urlsplit(request.full_url)
            payload = json.loads(request.data) if request.data else None
            if parsed.netloc == "model.notifications.invalid":
                return NotificationResponse(200, model.request(request.get_method(), parsed.path, payload))
            if parsed.netloc == "platform.notifications.invalid" and parsed.path != "/v1/trade/resolve-member":
                assert request.get_method() == "POST" and payload["scope"] == case.settings.scope
                if parsed.path == "/v1/trade/query-goods":
                    queries.append(copy.deepcopy(payload))
                    query = {field: payload[field] for field in ("viewer_id", "filters", "seller_id", "group_id")}
                    result = {"products": [{**product(group=GROUP, model="iPhone 15 Pro"), "brand": "苹果"}],
                        "permission_checked": True, "quantity_reliable": True, "complete": True, "synthetic": True,
                        "data_source": "synthetic", "source": "release-inventory", "dataset_id": "release24",
                        "query_evidence": {"query": query, "source": {"id": "release-inventory", "domain": "synthetic",
                            "dataset_id": "release24", "version": "release-stock-v1", "observed_at": case.clock()},
                            "coverage": {"complete": True, "basis": "full_enumeration"}}}
                    if missing == "inventory":
                        result.pop("query_evidence")
                    return NotificationResponse(200, result)
                if parsed.path in {"/v1/trade/result-link", "/v1/trade/product-link"}:
                    return NotificationResponse(200, {"url": "https://synthetic-release.invalid/results/" + payload.get("result_id", "product")})
                if parsed.path == "/v1/trade/private-channel":
                    return NotificationResponse(200, {"allowed": False})
                raise AssertionError("unexpected synthetic release platform operation: " + parsed.path)
            return original(request, timeout)

        case.transport.open = external
        service = case.application.extensions["trade_service"]
        assert type(service.recognizer) is TradeRecognizer
        assert type(service.backend).__name__ == "SemanticTradeBackend"
        assert Path(case.settings.data_dir, "trade.sqlite3").is_file()
        receipt, event = case.ingest_callback("release-standard-" + (missing or "healthy"), text="求购 iPhone 15 Pro 256G 1台")
        case.clock.advance(2)
        observed = case.wait_for(lambda state: any(batch["id"] == receipt["batch_id"] and batch["state"] in {"processed", "blocked"}
            for batch in state["batches"]) and state["readiness"]["runtime"]["modules"].get("coalesce", {}).get("last_finished_at"))
        runtime = observed["readiness"]["runtime"]
        assert runtime["mode"] == "full" and runtime["version"] == USER_CONFIG["release_sha"]
        assert runtime["runners"]["business_poll"]["thread_alive"] is True
        for stage in ("batches", "maintenance", "refresh", "coalesce", "patrol", "first_lookup", "arrivals", "new_seller"):
            assert runtime["modules"][stage]["last_finished_at"], stage
        assert runtime["modules"]["batches"]["missing"] == (["recognizer"] if missing == "model" else ["phone_catalog"] if missing == "catalog" else [])
        assert runtime["modules"]["first_reply"]["missing"] == ["native_quote_channel"]
        assert runtime["modules"]["new_seller"]["missing"] == ["seller_history", "native_quote_channel"]
        assert "roster" in runtime["modules"]["patrol"]["missing"]
        stored = service.store.event_record(event["event_id"])
        assert stored["payload"] == event
        assert case.source.submit(case.callback_originals[0]) == (200, b"ok")
        assert not case.source.deliver_once()
        assert case.source.rows("middle_platform_outbound") == []
        if missing in {"model", "catalog"}:
            assert observed["demands"] == [] and observed["issues"]
            assert not queries
        else:
            demand, = observed["demands"]
            assert demand["quantity"] == 1 and demand["filters"]["model"] == "15 Pro"
            assert service.store.get("batch", receipt["batch_id"])["recognition"]["purchase_intake"]["intent"] == raw
            assert queries
            if missing == "inventory":
                assert observed["issues"] and not observed["results"]
            else:
                result, = observed["results"]
                assert demand["match_status"] == "checked" and demand["match_count"] == 1
                assert result["link"].startswith("https://synthetic-release.invalid/results/")
                assert result["demand_id"] == demand["id"] and result["condition_version"] == demand["condition_version"]
        (tmp_path / "release-standard-readback.json").write_text(json.dumps(observed, ensure_ascii=False, indent=2), encoding="utf-8")
    assert all(not application.extensions["business_poll_thread"].is_alive() for application in case.applications)
    assert all(not application.extensions["notifications_thread"].is_alive() for application in case.applications)


@pytest.mark.parametrize("missing", ["roster", "orders", "native", "notification"])
def test_release_standard_full_isolates_named_dependency_failures(wecom_workbench, tmp_path, missing):
    from datetime import datetime, timedelta
    from middle_platform import server as server_module
    from middle_platform.recognition import TradeRecognizer
    from middle_platform.wecom_group_rules import BEIJING
    from tests import test_workbench_connectivity_notifications as notification_module
    from tests.test_scrm_wecom_group_native import NativeHarness
    from tests.test_seller_intake import ITEM_15, LINK_15, seller_intent
    from tests.test_wecom_workbench_ingress import BINDING

    source, patch = wecom_workbench
    ports = set()
    allow_loopback(patch, ports)
    native = NativeHarness(source, patch, tmp_path)
    patch.setenv("MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_NEW_SELLER_ENABLED", "true")
    catalog = tmp_path / "slot-phone-catalog.json"
    catalog.write_text(json.dumps({"records": [{"brand_id": "apple", "brand": "苹果", "series_id": "iphone",
        "series": "iPhone", "model_id": "apple-15-pro", "model": "iPhone 15 Pro", "attributes": {}}]}), encoding="utf-8")
    messenger_key = tmp_path / "slot-messenger.key"
    messenger_key.write_text("synthetic-release-slot-messenger-credential-0123456789", encoding="ascii")
    route = {"scope": notification_module.SCOPE, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}
    ordinary_calls, queries, histories = [], [], []
    active = {"orders_complete": True}
    factory = server_module.create_app

    def read_roster(coordinates):
        return {"route": coordinates, "members": [{"member_id": member, "membership_id": "slot-tenure:" + member,
            "nickname": "合成成员", "current": True, "verified": True} for member in (BUYER, "release-slot-staff")]}

    def read_product(coordinates, event_id, links):
        return {"route": coordinates, "event_id": event_id, "links": links, "status": "verified_product_link"}

    def read_original(key):
        return {"key": key, "source": "synthetic-slot-original-orders", "observed_at": int(active["case"].clock()),
            "product_id": "slot-original-product", "availability": "sellable", "original_status": "active",
            "orders_complete": True, "claims_complete": True, "orders": []}

    def read_catalog(coordinates, posts):
        return {"route": coordinates, "source": "synthetic-slot-group-catalog", "observed_at": int(active["case"].clock()),
            "complete": True, "products": {}}

    def read_history(key):
        case = active["case"]
        originals = sorted((post for post in case.application.extensions["trade_service"].group_product_posts.list()
            if post["merchant_id"] == key["merchant_id"]), key=lambda post: (post["occurred_at"], post["event_id"]))
        provenance = {"domain": "synthetic", "dataset_id": "release-slot-history", "observed_at": int(case.clock())}
        interval = {"complete": True, "complete_from": active["joined_at"], "complete_through": int(case.clock())}
        proof = {"key": key, "current": True, "joined_at": active["joined_at"], "membership_epoch": "slot-epoch-1",
            "membership": {**provenance, "id": "slot-membership", "revision": "slot-epoch-1"},
            "originals": {**provenance, **interval, "id": "slot-originals", "revision": str(len(originals)),
                "event_ids": [post["event_id"] for post in originals],
                "first_event_id": originals[0]["event_id"] if originals else None},
            "claims": {**provenance, **interval, "id": "slot-claims", "revision": "claims-1"},
            "orders": {**provenance, **interval, "id": "slot-orders", "revision": "orders-1"}}
        proof["orders"]["complete"] = active["orders_complete"]
        histories.append(copy.deepcopy(proof))
        return proof

    def construct(settings, **options):
        adapters = {**options.pop("trade_adapters", {}), "posting_roster_reader": read_roster,
            "posting_product_reader": read_product, "group_product_reader": read_original,
            "group_rule_catalog": read_catalog, "new_seller_reader": read_history}
        return factory(settings, trade_adapters=adapters, **options)

    patch.setattr(notification_module, "create_app", construct)
    server = ThreadingHTTPServer(("127.0.0.1", 0), source.scrm.CallbackHandler)
    settings = {"runtime_version": USER_CONFIG["release_sha"], "phone_catalog_file": str(catalog), "batch_seconds": 1,
        "reply_planning_enabled": True, "send_enabled": True, "posting_compliance_enabled": True,
        "wecom_group_native_enabled": True, "wecom_group_native_key_file": str(native.key_file),
        "wecom_new_seller_native_enabled": True, "messenger_url": "https://messenger.release-slots.invalid",
        "messenger_key_file": str(messenger_key)}
    if missing == "notification":
        settings["feishu_chat_id"] = ""
    with running_server(server) as origin, notification_callback_case(tmp_path / "named-slots", wecom_workbench,
            wecom_group_native_url=origin, **settings) as case:
        allow_loopback(patch, ports)
        active.update(case=case, joined_at=int(case.clock()) - 3600)
        native.route = route
        patch.setattr(source.trade, "clock", case.clock)
        patch.setattr(source.scrm.WECOM_NATIVE_SESSION, "live_since", case.clock() - 1)
        original_transport = case.transport.open
        service = case.application.extensions["trade_service"]

        def external(request, timeout=None):
            parsed = urlsplit(request.full_url)
            payload = json.loads(request.data) if request.data else {}
            if parsed.netloc == "model.notifications.invalid":
                assert request.get_method() == "POST" and parsed.path == "/chat/completions"
                supplied = json.loads(next(entry["content"] for entry in payload["messages"] if entry["role"] == "user"))
                if payload.get("response_format"):
                    text = supplied["text"]
                    category, evidence = ("purchase", "求购") if "求购" in text else ("publication", "iPhone")
                    return NotificationResponse(200, {"choices": [{"finish_reason": "stop", "message": {
                        "content": json.dumps({"category": category, "evidence": evidence})}}]})
                messages = supplied["messages"]
                text = "\n".join(entry["text"] for entry in messages)
                if "请人工核对这条合成通知" in text:
                    intents = [{"intent": "clarify", "reason": "合成事项需要人工核对"}]
                elif "合成待核来源" in text:
                    intents = [{"intent": "chat"}]
                else:
                    if not any(entry.get("role") == "tool" for entry in payload["messages"]):
                        return NotificationResponse(200, tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}))
                    if LINK_15 in text:
                        intents = [seller_intent(source_message_ids=[entry["message_id"]]) for entry in messages]
                    else:
                        intents = [{"intent": "buy", "brand_source": "explicit", "catalog_model_id": "apple-15-pro",
                            "model_name": "iPhone 15 Pro", "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"},
                            "quantity": 1}]
                return NotificationResponse(200, tool_call("finish", {"intents": intents}))
            if parsed.netloc == "messenger.release-slots.invalid":
                assert request.get_method() == "POST" and parsed.path in {"/v1/channel/send", "/v1/channel/inspect"}
                if parsed.path.endswith("/send"):
                    ordinary_calls.append(copy.deepcopy(payload))
                return NotificationResponse(200, {"state": "confirmed", "receiver_visible": False})
            if parsed.netloc == "platform.notifications.invalid":
                assert request.get_method() == "POST" and payload["scope"] == case.settings.scope
                if parsed.path == "/v1/trade/resolve-member":
                    return NotificationResponse(200, {"merchant_id": payload["wechat_id"], "approved": True, "member_role": "merchant"})
                if parsed.path == "/v1/trade/query-goods":
                    queries.append(copy.deepcopy(payload))
                    query = {field: payload[field] for field in ("viewer_id", "filters", "seller_id", "group_id")}
                    return NotificationResponse(200, {"products": [{**product(group=GROUP, model="iPhone 15 Pro"), "brand": "苹果"}],
                        "permission_checked": True, "quantity_reliable": True, "complete": True, "synthetic": True,
                        "data_source": "synthetic", "source": "slot-inventory", "dataset_id": "release24-slots",
                        "query_evidence": {"query": query, "source": {"id": "slot-inventory", "domain": "synthetic",
                            "dataset_id": "release24-slots", "version": "slot-stock-1", "observed_at": case.clock()},
                            "coverage": {"complete": True, "basis": "full_enumeration"}}})
                if parsed.path in {"/v1/trade/result-link", "/v1/trade/product-link"}:
                    return NotificationResponse(200, {"url": "https://synthetic-release.invalid/results/" + payload.get("result_id", "product")})
                if parsed.path == "/v1/trade/private-channel":
                    return NotificationResponse(200, {"allowed": False})
                raise AssertionError("unexpected slot platform operation: " + parsed.path)
            return original_transport(request, timeout)

        case.transport.open = external
        csrf = {"X-CSRF-Token": case.client.get("/api/session").json["csrf"]}

        def put(path, payload):
            response = case.client.put(path, headers=csrf, json=payload)
            assert response.status_code == 200, response.text
            return response.json

        def rules():
            response = case.client.get("/api/workbench/wecom-group-rules")
            assert response.status_code == 200, response.text
            return next(row for row in response.json["routes"] if row["route"] == route)

        def activate(name, enabled=True):
            return put("/api/workbench/wecom-group-rules/activation", {"route": route, "rule": name, "enabled": enabled})

        def ingest(identifier, text):
            assert not source.deliver_once()
            receipt, event = case.ingest_callback(identifier, text=text)
            assert "delivery_mode" not in service.store.event_record(event["event_id"])["payload"]
            case.clock.advance(2)
            case.wait_for(lambda state: any(batch["id"] == receipt["batch_id"] and batch["state"] in {"processed", "blocked"}
                for batch in state["batches"]))
            return receipt, event

        assert type(service.recognizer) is TradeRecognizer and type(service.backend).__name__ == "SemanticTradeBackend"
        baseline = case.state()["readiness"]["runtime"]["modules"]
        for module, expected in {"batches": [], "patrol": ["no_enabled_group"], "first_lookup": ["no_enabled_group"],
                "first_reply": ["no_enabled_group"], "new_seller": ["seller_history_contract", "new_seller_contract"]}.items():
            assert baseline[module]["missing"] == expected, (module, baseline[module])
        if missing == "roster":
            member_path, control_path = "/api/workbench/wecom-patrol-members", "/api/workbench/wecom-patrol-controls"
            roster = case.client.get(member_path, query_string={"group_id": GROUP}).json
            put(member_path, {"route": route, "roster_revision": roster["roster_revision"], "expected_version": roster["version"],
                "employee_ids": ["release-slot-staff"]})
            control = next(row for row in case.client.get(control_path).json["routes"] if row["route"] == route)
            enabled = put(control_path, {"route": route, "expected_version": control["version"],
                "route_epoch": control["route_epoch"]["id"], "target": "patrol", "enabled": True})
            assert enabled["patrol"]["effective"] is True
            patch.setattr(service.posting.roster, "reader", None)
            assert case.client.get(member_path, query_string={"group_id": GROUP}).json["available"] is False
            control = next(row for row in case.client.get(control_path).json["routes"] if row["route"] == route)
            assert control["patrol"]["saved_enabled"] and not control["patrol"]["effective"]
            assert control["patrol"]["blocked_by"] == ["patrol_roster_unavailable"]
            _, event = ingest("slot-roster-source", "iPhone 15 Pro 合成待核来源")
            record, = [row for row in service.store.list("posting_record") if row["event_id"] == event["event_id"]]
            assert (record["state"], record["reason"], record["category"], record["merchant_id"]) == (
                "review", "patrol_identity_unverified", "uncertain", "")
            assert not [row for row in service.store.list("posting_record") if row["state"] == "violation"]
            assert case.state()["readiness"]["runtime"]["modules"]["patrol"]["missing"] == ["roster"]
        elif missing in {"orders", "native"}:
            current = rules()
            put("/api/workbench/wecom-group-rules/settings", {"route": route,
                "settings": {**current["settings"], "purchase_wait_minutes": 1, "work_start": "00:00", "work_end": "24:00"},
                "expected_version": current["settings_version"], "expected_global_version": current["global_reply_version"],
                "reply_modes": {name: value["mode"] for name, value in current["reply_text"].items()}})
            if missing == "orders":
                activate("new_seller")
                _, first = ingest("slot-seller-first", ITEM_15 + " " + LINK_15)
                case.wait_for(lambda _state: any(row["trigger"]["event_id"] == first["event_id"] for row in rules()["new_seller_records"]))
                active["orders_complete"] = False
                first_time = datetime.fromtimestamp(first["occurred_at"], BEIJING)
                target = (first_time.replace(hour=10, minute=0, second=0) + timedelta(days=3)).timestamp()
                case.clock.advance(target - case.clock())
                _, trigger = ingest("slot-seller-orders-missing", ITEM_15 + " " + LINK_15)
                case.wait_for(lambda _state: any(row["trigger"]["event_id"] == trigger["event_id"] and row["status"] == "not_sent"
                    and row["reason"] for row in rules()["new_seller_records"]))
                record = next(row for row in rules()["new_seller_records"] if row["trigger"]["event_id"] == trigger["event_id"])
                assert record["reason"] == "first_sale_unverified" and record["gaps"] == ["shipment_history_uncovered"], record
                assert record["membership"]["current"] is True and record["coverage"]["orders"]["complete"] is False
                assert record["coverage"]["originals"]["complete"] and record["coverage"]["claims"]["complete"]
                assert histories[-1]["originals"]["event_ids"] == [first["event_id"], trigger["event_id"]]
                assert histories[-1]["originals"]["first_event_id"] == first["event_id"]
            else:
                patch.setattr(source.scrm, "WECOM_NATIVE_QUOTE_VERIFIER", None)
                activate("purchase_lookup")
                _, purchase = ingest("slot-native-provider-missing", "求购 iPhone 15 Pro 256G 1台")
                case.clock.advance(60)
                case.wait_for(lambda _state: any(row["event_id"] == purchase["event_id"] and row["state"] == "empty" for row in rules()["records"]))
                record = next(row for row in rules()["records"] if row["event_id"] == purchase["event_id"])
                assert record["first_reply"]["status"] == "not_sent" and record["first_reply"]["actions"] == [], record
                assert record["first_reply"]["reason"] == "native_quote_provider_contract_unverified"
                assert ordinary_calls == []
                activate("purchase_lookup", False)
            assert native.calls == [] and source.rows("middle_platform_outbound") == []
        else:
            receipt, event = ingest("slot-notification-target-missing", "请人工核对这条合成通知")
            observed = case.wait_for(lambda state: any(issue["subject_id"] == receipt["batch_id"] for issue in state["issues"])
                and bool(state["notification_delivery"]))
            issue, = [row for row in observed["issues"] if row["subject_id"] == receipt["batch_id"]]
            delivery, = [row for row in observed["notification_delivery"] if row["payload"]["issue_id"] == issue["id"]]
            assert issue["state"] == "open" and issue["reason"] == "clarify" and issue["evidence_ids"] == [event["event_id"]]
            assert delivery["state"] == "queued" and delivery["attempts"] == 0 and delivery["outcome"] == {}
            assert delivery["payload"]["issue_version"] == issue["_version"]
            assert not case.transport.tokens and not case.transport.sent
            assert observed["readiness"]["runtime"]["modules"]["notifications"]["missing"] == ["notification_destination"]
        queries.clear()
        receipt, event = ingest("slot-independent-buy-" + missing, "求购 iPhone 15 Pro 256G 1台")
        observed = case.wait_for(lambda state: any(result["demand_id"] in {demand["id"] for demand in state["demands"]
            if demand["last_batch_id"] == receipt["batch_id"]} for result in state["results"]))
        demand, = [row for row in observed["demands"] if row["last_batch_id"] == receipt["batch_id"]]
        result, = [row for row in observed["results"] if row["demand_id"] == demand["id"] and row["condition_version"] == demand["condition_version"]]
        assert demand["match_status"] == "checked" and demand["match_count"] == 1 and queries
        assert result["link"].startswith("https://synthetic-release.invalid/results/")
        assert service.store.event_record(event["event_id"])["payload"] == event
        assert all(observed["readiness"]["runtime"]["modules"][stage]["last_finished_at"] for stage in ("batches", "patrol", "first_lookup", "new_seller"))
        (tmp_path / ("release-slot-" + missing + "-readback.json")).write_text(json.dumps({"state": observed,
            "native_calls": native.calls, "ordinary_calls": ordinary_calls, "queries": queries, "history_reads": histories},
            ensure_ascii=False, indent=2), encoding="utf-8")
    assert all(not application.extensions["business_poll_thread"].is_alive() for application in case.applications)
    assert all(not application.extensions["notifications_thread"].is_alive() for application in case.applications)


@pytest.mark.skipif(os.environ.get(USER_CONFIG["browser_switch"]) != "1", reason="explicit isolated release Chrome acceptance")
def test_release_workbench_browser_consumes_policy_and_nested_controls(connected_followup, tmp_path):
    from playwright.sync_api import expect

    case = connected_followup
    allow_loopback(case.patch, case.ports)
    errors = []
    with headless_browser() as (page, context):
        context.route("**/*", lambda route: route.continue_()
            if route.request.url.startswith(case.web_origin + "/") else route.abort())
        page.on("pageerror", lambda error: errors.append(str(error)))
        context.tracing.start(screenshots=True, snapshots=True)
        try:
            login_workbench(page, case.web_origin, USERS["admin"]["password"], destination="/#settings")
            expect(page.locator("body")).to_contain_text("当前工作台身份")
            expect(page.locator("body")).to_contain_text("运行环境")
            page.goto(case.web_origin + "/#policies")
            form = page.locator('[data-admin-form="policy"]')
            expect(form).to_be_visible()
            form.locator('[name="aggregate_minutes"]').fill("1")
            form.locator('[name="followup_daily_limit"]').fill("5")
            form.locator('[name="unanswered_limit"]').fill("1")
            form.locator('[name="followup_start_hour"]').select_option("09:00")
            form.locator('[name="followup_end_hour"]').select_option("21:00")
            form.locator('[data-action="admin-policy-preview"]').click()
            saved = submit_modal(page, case.web_origin, "/api/workbench/policies", "Release normal policy")
            assert saved["values"]["aggregate_seconds"] == 60 and saved["values"]["unanswered_limit"] == 1
            form.locator('[name="followup_daily_limit"]').fill("7")
            form.locator('[data-action="admin-policy-preview"]').click()
            expect(page.locator("#modal")).to_be_visible()
            updated = case.policy(followup_daily_limit=6)
            submit_modal(page, case.web_origin, "/api/workbench/policies", "Release stale policy must conflict", expected_status=409)
            expect(page.locator("body")).to_contain_text("版本")
            page.reload()
            expect(form.locator('[name="followup_daily_limit"]')).to_have_value("6")
            assert case.state()["policies"]["version"] == updated["version"]
            page.locator('[data-action="admin-wecom-rules-read"]').click()
            rules = page.locator(".admin-wecom-rule-card")
            expect(rules).to_contain_text("保存参数不启用规则")
            rules.locator('[name="purchase_wait_minutes"]').fill("7")
            with page.expect_response(lambda response: response.url == case.web_origin + "/api/workbench/wecom-group-rules/settings"
                                     and response.request.method == "PUT") as saved_rules:
                rules.locator('[data-action="admin-wecom-rules-save"]').click()
            assert saved_rules.value.status == 200
            assert saved_rules.value.json()["settings"]["purchase_wait_minutes"] == 7
            page.reload()
            page.locator('[data-action="admin-wecom-rules-read"]').click()
            expect(rules.locator('[name="purchase_wait_minutes"]')).to_have_value("7")
            expect(rules.locator('[data-action="admin-wecom-rules-activate"][data-enabled="true"]')).to_have_count(3)
            case.callback()
            case.catalog([product(model="15 Pro", group=GROUP)])
            case.clock.advance(60)
            case.run()
            state = case.state()
            demand, = state["demands"]
            original, = [action for action in state["actions"] if action["payload"].get("followup")]
            assert demand["pause_reason"] == "no_response" and original["state"] == "submitted"
            assert len(case.machine.calls) == 1
            page.goto(case.web_origin + "/#business")
            page.reload()
            matter = f'[data-action="matter"][data-kind="demand"][data-id="{demand["id"]}"]'
            page.locator(matter).click()
            detail = page.locator("#drawer-root .drawer")
            expect(detail).to_contain_text("无回应，普通跟进已暂停")
            expect(detail.locator('[aria-label="普通跟进状态"]')).to_contain_text("60 秒")
            expect(detail.locator('[aria-label="普通跟进状态"]')).to_contain_text("1 / 6")
            expect(detail.locator('[aria-label="普通跟进回执"]')).to_contain_text(original["action_key"])
            expect(detail).to_contain_text("已提交、送达未核实")
            detail.locator('[data-action="matter-pause"]').click()
            expect(page.locator("#modal")).to_contain_text("上层暂停仍然生效，不集中补发旧消息")
            case.clock.advance(1)
            resumed = submit_modal(page, case.web_origin, f'/api/matters/demand/{demand["id"]}/decisions',
                "Release direct no-response resume")
            assert resumed["unanswered"] == 0 and resumed["automation_after"] == case.clock()
            assert resumed["quota"] == demand["quota"]
            expect(detail).not_to_contain_text("无回应，普通跟进已暂停")
            expect(detail.locator('[aria-label="普通跟进状态"] .notice.warning')).to_have_count(0)
            save_page(page, tmp_path, "release-workbench-direct-resume")
            page.goto(case.web_origin + "/#overview")
            page.locator('[data-action="scope-control"]').click()
            page.locator('#modal [name="scope"]').select_option("global:all")
            submit_modal(page, case.web_origin, "/api/workbench/controls", "Release global pause")
            page.goto(case.web_origin + "/#accounts")
            account_button = page.locator(f'[data-action="admin-control"][data-kind="account"][data-id="{ACCOUNT}"]')
            account_button.click()
            submit_modal(page, case.web_origin, "/api/workbench/controls", "Release account pause")
            group_button = page.locator(f'[data-action="admin-control"][data-kind="group"][data-id="{GROUP}"]')
            group_button.click()
            submit_modal(page, case.web_origin, "/api/workbench/controls", "Release group pause")
            page.goto(case.web_origin + "/#business")
            page.locator(matter).click()
            detail.locator('[data-action="matter-pause"]').click()
            submit_modal(page, case.web_origin, f'/api/matters/demand/{demand["id"]}/decisions', "Release item pause")
            held, = case.state()["demands"]
            assert {control["scope_type"] for control in held["blocked_by"]} == {"global", "account", "group", "item"}
            detail.locator('[data-action="matter-pause"]').click()
            submit_modal(page, case.web_origin, f'/api/matters/demand/{demand["id"]}/decisions', "Release item resume")
            page.goto(case.web_origin + "/#accounts")
            group_button.click()
            expect(page.locator("#modal")).to_contain_text("仍有上级范围暂停")
            group_state = submit_modal(page, case.web_origin, "/api/workbench/controls", "Release group resume")
            assert {control["scope_type"] for control in group_state["blocked_by"]} == {"global", "account"}
            account_button.click()
            expect(page.locator("#modal")).to_contain_text("仍有上级范围暂停")
            account_state = submit_modal(page, case.web_origin, "/api/workbench/controls", "Release account resume")
            assert {control["scope_type"] for control in account_state["blocked_by"]} == {"global"}
            page.goto(case.web_origin + "/#overview")
            page.locator('[data-action="global-resume"]').click()
            final_control = submit_modal(page, case.web_origin, "/api/workbench/controls", "Release global resume")
            assert final_control["blocked_by"] == []
            current, = case.state()["demands"]
            assert not current["effective_paused"]
            page.goto(case.web_origin + "/#business/group-product-posts")
            expect(page.locator("#group-product-posts-heading")).to_have_text("本群商品原帖")
            expect(page.locator("body")).to_contain_text("暂无已收录的商品原帖")
            original_text = "出售 iPhone 15 Pro 256G，原价 2800 元 https://short.example/release24-original"
            case.patch.setitem(case.source.scrm.CONFIG, "MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED", True)
            case.patch.setattr(case.service.group_product_posts.evidence, "reader", lambda key: None)
            member_reader = case.backend.resolve_member

            def source_member(wechat_id, group_id):
                member = member_reader(wechat_id, group_id)
                return {**member, "member_role": "merchant"} if (wechat_id, group_id) == (BUYER, GROUP) else member

            case.patch.setattr(case.backend, "resolve_member", source_member)
            assert not case.source.deliver_once()
            case.clock.advance(1)
            descriptor = case.machine.source("release24-original-post", text=original_text, sender=BUYER)
            assert "delivery_mode" not in case.service.store.event_record(descriptor["event_id"])["payload"]
            case.recognizer.plans[original_text] = [{"intent": "sell", "filters": {"model": "iPhone 15 Pro"},
                "source_message_ids": [descriptor["event_id"]], "source_links": ["https://short.example/release24-original"]}]
            case.clock.advance(case.service.settings.batch_seconds + 1)
            case.run()
            original_post, = case.state()["group_product_posts"]
            assert original_post["event_id"] == descriptor["event_id"] and original_post["text"] == original_text
            assert original_post["state"] == "candidate" and original_post["group_id"] == GROUP
            assert original_post["recommendation"]["state"] == "unknown"
            page.reload()
            source_post = page.locator(f'[data-group-product-post="{descriptor["event_id"]}"]')
            source_post.locator("summary").click()
            expect(source_post.locator("pre.source-quote")).to_have_text(original_text)
            for value in (GROUP, BUYER, "release24-original-post", "https://short.example/release24-original"):
                expect(source_post).to_contain_text(value)
            save_page(page, tmp_path, "release-workbench-nonempty-original-post")
            page.goto(case.web_origin + "/#records")
            expect(page.locator("body")).to_contain_text("运行记录")
            page.locator('[data-action="notifications"]').first.click()
            expect(page.locator("#modal")).to_contain_text("站内待办与业务变化")
            expect(page.locator("#modal")).to_contain_text("飞书通知投递")
            save_page(page, tmp_path, "release-workbench-notifications")
            case.run()
            after = next(action for action in case.state()["actions"] if action["action_key"] == original["action_key"])
            assert after["state"] == "submitted" and after["attempts"] == 1 and len(case.machine.calls) == 1
            assert errors == []
        finally:
            finish_trace(context, tmp_path / "release-workbench-trace.zip", (USERS["admin"]["password"],
                *(cookie["value"] for cookie in context.cookies())))


@pytest.mark.skipif(os.environ.get(USER_CONFIG["browser_switch"]) != "1", reason="explicit isolated release Chrome acceptance")
def test_release_buyer_browser_uses_external_identity_and_generated_links(wecom_workbench, tmp_path):
    from playwright.sync_api import expect

    buyer = BuyerCase(wecom_workbench, tmp_path)
    ports = set()
    allow_loopback(buyer.patch, ports)
    server = make_server("127.0.0.1", 0, buyer.frontend_app, threaded=True)
    with running_server(server) as origin, headless_browser() as (admin_page, admin_context), ExitStack() as resources:
        buyer.backend.origin = origin
        demand = buyer.purchase()
        result = buyer.saved_result(demand)
        assert result["link"].startswith(origin + "/results/")
        for context in (admin_context,):
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
        login_workbench(admin_page, origin, PASSWORD)
        admin_page.locator(f'[data-action="matter"][data-kind="demand"][data-id="{demand["id"]}"]').click()
        generated = admin_page.locator('#drawer-root a.text-button[href*="/results/"]')
        expect(generated).to_have_attribute("href", result["link"])
        context = admin_context.browser.new_context(locale="zh-CN", timezone_id="Asia/Shanghai")
        resources.callback(context.close)
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
        page = context.new_page()
        context.tracing.start(screenshots=True, snapshots=True)
        try:
            page.goto(result["link"])
            expect(page.locator("body")).to_contain_text("需要买家认证")
            expect(page.locator("#goods-products .product-row")).to_have_count(0)
            assert buyer.backend.authentications == []
            authenticate_buyer(page, origin, result["link"], BUYER)
            expect(page.locator("#goods-products .product-row")).to_have_count(2)
            for text in (BUYER, "实际查询主体", "全部授权货源", "all_authorized", "offline-platform-query", "完整枚举"):
                expect(page.locator("body")).to_contain_text(text)
            expect(page.locator("#goods-viewer")).to_be_hidden()
            page.locator('#goods-products a[href*="/goods/local"]').click()
            expect(page.locator("#goods-detail .detail-card").first).to_be_visible()
            assert "generated=synthetic-product" in page.url and "result_id=" in page.url
            page.locator("#goods-back").click()
            page.reload()
            expect(page.locator("#goods-products .product-row")).to_have_count(2)
            page.locator("#goods-refresh").click()
            expect(page.locator("#goods-products .product-row")).to_have_count(2)
            assert "viewer_id=" not in page.url
            original_link = page.url
            buyer.backend.products.append({**copy.deepcopy(buyer.backend.products[1]), "id": "new-model",
                "stock_id": "new-model", "model": "iPhone 15 Pro"})
            current = buyer.correct(demand["id"], {"brand": "苹果", "model": "iPhone 15 Pro"})
            latest = buyer.saved_result(current)
            page.locator("#goods-refresh").click()
            expect(page.locator("#goods-notices")).to_contain_text("旧链接按原有条件查询当前库存")
            expect(page.locator('#goods-notices a[href*="/results/"]')).to_have_attribute("href", latest["link"])
            save_page(page, tmp_path, "release-buyer-original-conditions")
            forwarded_context = admin_context.browser.new_context(locale="zh-CN", timezone_id="Asia/Shanghai")
            resources.callback(forwarded_context.close)
            forwarded_context.route("**/*", lambda route: route.continue_()
                if route.request.url.startswith(origin + "/") else route.abort())
            forwarded = forwarded_context.new_page()
            authenticate_buyer(forwarded, origin, original_link, FORWARDED)
            expect(forwarded.locator("#goods-products .product-row")).to_have_count(1)
            expect(forwarded.locator("body")).to_contain_text(FORWARDED)
            expect(forwarded.locator("body")).to_contain_text(OTHER_GROUP)
            expect(forwarded.locator('#goods-products a[href*="/goods/local"]')).to_have_count(0)
            save_page(forwarded, tmp_path, "release-buyer-forwarded")
            buyer.backend.fault = "missing_coverage"
            page.locator("#goods-refresh").click()
            expect(page.locator("body")).to_contain_text("货源连接暂不可用")
            expect(page.locator("#goods-products .product-row")).to_have_count(0)
            buyer.backend.fault = ""
            page.locator("#goods-refresh").click()
            expect(page.locator("#goods-products .product-row")).to_have_count(2)
            buyer.provider.revoked.update(buyer.provider.credentials)
            page.locator("#goods-refresh").click()
            expect(page.locator("body")).to_contain_text("买家认证未通过")
            expect(page.locator("#goods-products .product-row")).to_have_count(0)
            expect(page.locator("#goods-detail .detail-card")).to_have_count(0)
            save_page(page, tmp_path, "release-buyer-revoked")
            assert len(buyer.source.rows("messages")) > 0 and buyer.source.rows("middle_platform_outbound") == []
        finally:
            finish_trace(context, tmp_path / "release-buyer-trace.zip", (PASSWORD, PROVIDER_PASSWORD,
                *buyer.provider.contexts, *buyer.provider.credentials))


@pytest.mark.skipif(os.environ.get(USER_CONFIG["browser_switch"]) != "1", reason="explicit isolated release Chrome acceptance")
def test_release_scrm_browser_preserves_originals_drafts_and_partial_receipts(inbox, tmp_path):
    from playwright.sync_api import expect

    case, patch, _probe = inbox
    scrm = case.scrm
    auth = scrm.AUTH_CONTROLLER

    class SyntheticAuthClient:
        device_id = "synthetic-release-device"
        logged_in = False

        def login(self, username, password):
            assert (username, password) == ("fixture-operator", "synthetic-release-password")
            self.logged_in = True
            return {"ok": True}

        def claims(self):
            return {}

    patch.setattr(auth, "browser_authorized", type(auth).browser_authorized.__get__(auth))
    patch.setattr(auth, "client", SyntheticAuthClient())
    patch.setattr(auth, "_configured_client", lambda: auth.client)
    patch.setattr(auth, "_lease_valid", lambda: auth.client.logged_in)
    patch.setattr(scrm, "schedule_message_image_persist", lambda _identifier: True)
    available = False

    def transport(request, timeout):
        assert request.full_url == ORIGIN + "/api/events"
        if not available:
            raise ConnectionRefusedError("synthetic release outage")
        payload = json.loads(request.data)
        if payload["type"] == "scrm.handoff.probe":
            return _LocalResponse(case.trade.client.post("/api/events", json=payload,
                headers=dict(request.header_items())))
        return case.open_upstream(request, timeout)

    bridge = scrm.MiddlePlatformBridge(scrm.db_connect, lambda: scrm.CONFIG, clock=case.trade.clock,
        transport=transport, trade_inbox_active=lambda: True)
    patch.setattr(scrm, "middle_platform_bridge", lambda: bridge)
    assert not bridge.deliver_once()
    sent_at = int(case.trade.clock())
    original = callback("release-original", sent_at, text="Release original product description")
    original["data"].update(conversation_name="Synthetic release group", clientMsgId="84201")
    quote = callback("release-quote", sent_at, text="Release original quote")
    quote["data"]["quote"] = {"fields": [{"number": 2, "utf8": "84201"}]}
    image = callback("release-image", sent_at)
    image["type"] = 11042
    image["data"].update(content_type=14, content="")
    for raw in (original, quote, image, original):
        assert case.submit(raw) == (200, b"ok")
    image_path = tmp_path / "release-synthetic.png"
    image_path.write_bytes(IMG)
    with closing(scrm.db_connect()) as connection, connection:
        connection.execute("INSERT INTO media_files(message_id,conversation_id,account_id,media_type,file_path,"
            "download_status,created_at,updated_at) VALUES (?,?,?,'image',?,'completed',1,1)",
            ("release-image", GROUP, ACCOUNT, str(image_path)))
    submitted = []

    def send(command, payload, *, client_id, bound_only, **options):
        assert client_id == CLIENT and bound_only and payload["conversation_id"] == GROUP
        content = payload["content"] if command == 11029 else Path(payload["file"]).read_bytes()
        submitted.append((command, content))
        if len(submitted) == 2:
            raise TimeoutError("synthetic release image outcome unknown")
        return {"code": 200}

    patch.setattr(scrm, "weiling_exec_command", send)
    ports = set()
    allow_loopback(patch, ports)
    server = ThreadingHTTPServer(("127.0.0.1", 0), scrm.CallbackHandler)
    with running_server(server) as origin, headless_browser() as (page, context):
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
        context.tracing.start(screenshots=True, snapshots=True)
        try:
            page.goto(origin + "/login")
            page.locator("#username").fill("fixture-operator")
            page.locator("#password").fill("synthetic-release-password")
            page.locator("#authForm button[type=submit]").click()
            page.wait_for_url(origin + "/dashboard")
            page.locator("#groupList [data-group]").first.click()
            expect(page.locator("#workbenchStatus[data-state=offline]")).to_be_visible()
            expect(page.locator("#wecomStatus[data-state=online]")).to_be_visible()
            expect(page.locator(".quote-card[data-quote]").first).to_be_visible()
            media = page.locator('#messageList img[src*="trade-inbox/media"]').first
            expect(media).to_be_visible()
            assert media.evaluate("element => element.complete && element.naturalWidth > 0")
            page.locator("#reply").fill("Synthetic release draft")
            attach_image(page, image_path)
            expect(page.locator("#attachments [data-preview]")).to_have_count(1)
            assert submitted == []
            alternate = "R:release-second-group"
            scrm.CONFIG["MIDDLE_PLATFORM_WECOM_GROUP"] = alternate
            page.reload()
            page.locator(f'#groupList [data-group="{alternate}"]').click()
            expect(page.locator("#reply")).to_have_value("")
            expect(page.locator("#attachments [data-preview]")).to_have_count(0)
            scrm.CONFIG["MIDDLE_PLATFORM_WECOM_GROUP"] = GROUP
            page.reload()
            page.locator(f'#groupList [data-group="{GROUP}"]').click()
            expect(page.locator("#reply")).to_have_value("Synthetic release draft")
            expect(page.locator("#attachments [data-preview]")).to_have_count(1)
            page.locator("#send").click()
            expect(page.locator("#composeFeedback[data-tone=warning]")).to_be_visible()
            assert submitted == [(11029, "Synthetic release draft"), (11030, IMG)]
            page.reload()
            page.locator(f'#groupList [data-group="{GROUP}"]').click()
            expect(page.locator("#reviewSend")).to_be_visible()
            expect(page.locator("#reply")).to_have_value("")
            expect(page.locator("#send")).to_be_disabled()
            save_page(page, tmp_path, "release-scrm-partial")
            available = True
            case.trade.clock.advance(11)
            assert bridge.deliver_once() and bridge.deliver_once() and not bridge.deliver_once()
            expect(page.locator("#workbenchStatus[data-state=online]")).to_be_visible()
            assert all(row["status"] == "accepted" for row in case.rows("middle_platform_source_outbox"))
            assert all(case.trade.store.event_record(item["event_id"])["payload"]["delivery_mode"] == "recovery"
                for item in case.receipts)
            assert len(submitted) == 2 and case.rows("middle_platform_outbound") == []
            page.locator("#reviewSend").click()
            overlay = page.locator("#overlay[open]")
            overlay.locator('input[value="seen"]').check()
            overlay.locator("form").evaluate("form => form.requestSubmit()")
            expect(page.locator("#composeFeedback[data-tone=success]")).to_be_visible()
            assert len(submitted) == 2
            attach_image(page, image_path)
            expect(page.locator("#send")).to_be_enabled()
            page.locator("#send").click()
            expect(page.locator("#composeFeedback[data-tone=success]")).to_be_visible()
            assert submitted[-1] == (11030, IMG) and len(submitted) == 3
            save_page(page, tmp_path, "release-scrm-recovered-new-manual-action")
        finally:
            finish_trace(context, tmp_path / "release-scrm-trace.zip", ("synthetic-release-password",
                *(cookie["value"] for cookie in context.cookies())))
