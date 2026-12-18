"""Loopback-only HTTP interface for connected and simulation workbench runtimes."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import threading
import time
from collections.abc import Mapping
from datetime import timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, jsonify, request, send_from_directory, session
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.exceptions import HTTPException

from .contracts import IntegrationUnavailable
from .store import TradeConflict
from .workbench_group_send import authorize_operator, simulation_group_sends
from .wecom_reply_configuration import UnverifiedInventoryClaim, reply_configuration_shell


WEB_DIRECTORY = Path(__file__).parent / "web" / "workbench"
MATTER_KINDS = frozenset({"demand", "publication", "issue", "action", "batch"})
DIRECTORY_KINDS = frozenset({"account", "group", "merchant"})
VIEWERS = frozenset(f"M{number:02d}" for number in range(1, 6))
REPLY_TEMPLATE_EDITORS = frozenset({"admin", "reply_admin"})
REMEMBER_COOKIE = "trade_workbench_remember"
REMEMBER_PATH = "/api/session/remembered"
REMEMBER_LIFETIME = 30 * 24 * 60 * 60


def _loopback(value):
    if not isinstance(value, str):
        return False
    if value.casefold() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(value)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        return address.is_loopback
    except ValueError:
        return False


def _users(values):
    if not isinstance(values, Mapping) or not values:
        raise ValueError("local workbench users must be configured")
    result = {}
    for username, account in values.items():
        if not isinstance(username, str) or not username.strip() or len(username) > 100 or not isinstance(account, Mapping):
            raise ValueError("invalid local workbench user")
        password = account.get("password")
        role = account.get("role")
        if (not isinstance(password, str) or not password or len(password) > 1024
                or not isinstance(role, str) or role not in {"admin", "operator", "reply_admin"}):
            raise ValueError("local workbench user requires a password and supported role")
        result[username] = {"password": password, "role": role}
    return result


def create_app(data_dir, *, users, initial_scenario="overview", mode="simulation", remote_url="http://127.0.0.1:19460",
               remote_username="e2e-operator", remote_password_file="",
               remote_timeout=60, runtime=None, remember_login_key_file=None) -> Flask:
    if mode not in {"simulation", "connected"}:
        raise ValueError("unsupported workbench mode")
    accounts = _users(users)
    has_reply_admin = any(account["role"] == "reply_admin" for account in accounts.values())
    remember_signer = None
    remember_versions = {}
    remembered_accounts = {}
    if remember_login_key_file:
        if mode != "connected" or (runtime is not None and getattr(runtime, "mode", None) != "connected"):
            raise ValueError("remembered login requires connected mode")
        try:
            remember_key = Path(remember_login_key_file).read_bytes()
        except OSError:
            raise ValueError("remembered login key file is unavailable") from None
        if len(remember_key) < 32:
            raise ValueError("remembered login key must contain at least 32 random bytes")
        remember_signer = URLSafeTimedSerializer(remember_key, salt="trade-workbench-remember-v1",
                                                  signer_kwargs={"digest_method": hashlib.sha256})
        for username, account in accounts.items():
            credential = json.dumps([username, account["password"], account["role"]], separators=(",", ":"))
            version = hmac.digest(remember_key, credential.encode(), "sha256").hex()
            remember_versions[username] = version
            remembered_accounts[version] = username
    if runtime is None:
        if mode == "connected":
            from .workbench_remote import WorkbenchRemoteRuntime

            runtime = WorkbenchRemoteRuntime(data_dir, base_url=remote_url, username=remote_username,
                                             password_file=remote_password_file, timeout=remote_timeout)
        else:
            from .workbench_runtime import WorkbenchRuntime

            runtime = WorkbenchRuntime(data_dir, initial_scenario=initial_scenario)
    runtime_mode = getattr(runtime, "mode", "simulation")
    offline_group_sends = (simulation_group_sends(data_dir, (name for name, account in accounts.items()
                                                           if account["role"] in {"admin", "operator"}))
                           if runtime_mode == mode == "simulation" else None)
    application = Flask(__name__, static_folder=None)
    application.secret_key = secrets.token_bytes(32)
    application.json.ensure_ascii = False
    application.config.update(MAX_CONTENT_LENGTH=1024 * 1024, SESSION_COOKIE_NAME="trade_workbench_session",
                              SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                              SESSION_REFRESH_EACH_REQUEST=remember_signer is None,
                              PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
    application.extensions["workbench_runtime"] = runtime
    login_lock = threading.Lock()
    failures = {}

    def current_operator():
        username = session.get("operator")
        account = accounts.get(username) if isinstance(username, str) else None
        if account is None:
            return None
        return {"id": username, "name": username, "role": account["role"]}

    def remembered_operator():
        token = request.cookies.get(REMEMBER_COOKIE)
        if remember_signer is None or not token:
            return None
        try:
            claims = remember_signer.loads(token, max_age=REMEMBER_LIFETIME)
        except BadData:
            return None
        if not isinstance(claims, dict) or claims.get("origin") != request.host_url.rstrip("/"):
            return None
        version = claims.get("version")
        return remembered_accounts.get(version) if isinstance(version, str) else None

    def identity():
        operator = current_operator()
        result = {"authenticated": operator is not None, "operator": operator["id"] if operator else None,
                  "role": operator["role"] if operator else None, "csrf": session.get("csrf") if operator else None,
                  "mode": runtime_mode}
        if has_reply_admin and operator:
            result["can_edit_wecom_reply_templates"] = operator["role"] in REPLY_TEMPLATE_EDITORS
        if remember_signer is not None:
            result["remember_login_enabled"] = True
        return result

    def start_session(username):
        session.clear()
        session.update(operator=username, csrf=secrets.token_urlsafe(32))
        session.permanent = True

    def clear_remembered_cookie(response):
        if remember_signer is not None:
            response.delete_cookie(REMEMBER_COOKIE, path=REMEMBER_PATH, httponly=True, secure=True, samesite="Strict")
        return response

    def require(role="operator"):
        def decorator(function):
            @wraps(function)
            def guarded(*arguments, **keywords):
                operator = current_operator()
                if operator is None:
                    return jsonify(error="请先登录本地演练工作台"), 401
                if role == "admin" and operator["role"] != "admin":
                    return jsonify(error="此操作需要管理员权限"), 403
                if role == "reply_templates" and operator["role"] not in REPLY_TEMPLATE_EDITORS:
                    return jsonify(error="此操作需要文案配置权限"), 403
                if request.method not in {"GET", "HEAD", "OPTIONS"}:
                    if (operator["role"] == "reply_admin" and role not in {"reply_templates", "reply_configuration"}
                            and request.endpoint != "logout"):
                        return jsonify(error="文案配置账号不能提交其他业务变更"), 403
                    supplied = request.headers.get("X-CSRF-Token", "")
                    expected = session.get("csrf")
                    if not isinstance(expected, str) or not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
                        return jsonify(error="操作会话已失效，请刷新后重试"), 403
                return function(*arguments, **keywords)
            return guarded
        return decorator

    def body():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ValueError("JSON object required")
        json.dumps(payload, allow_nan=False)
        return payload

    def call_runtime(name, *arguments):
        with runtime.lock:
            return jsonify(getattr(runtime, name)(*arguments))

    def matter_kind(kind):
        if kind not in MATTER_KINDS:
            raise ValueError("unsupported matter kind")

    def viewer():
        if runtime_mode == "connected":
            if set(request.args) - {"viewer_id"} or len(request.args.getlist("viewer_id")) > 1:
                raise ValueError("one viewer identity and no URL credentials required")
            selected = request.args.get("viewer_id")
            if selected is not None and (not selected or selected != selected.strip() or len(selected) > 200
                                         or any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in selected)):
                raise ValueError("invalid viewer identity")
            authorization = request.headers.get("Authorization", "")
            credential = ""
            if authorization:
                scheme, separator, credential = authorization.partition(" ")
                if scheme.casefold() != "bearer" or not separator or not credential or any(character.isspace() or ord(character) < 32 for character in credential):
                    raise PermissionError("buyer bearer credential required")
            return {"credential": credential, "viewer_id": selected}
        if len(request.args.getlist("viewer_id")) > 1:
            raise ValueError("one synthetic viewer required")
        selected = request.args.get("viewer_id", "M01")
        if selected not in VIEWERS:
            raise PermissionError("unknown synthetic viewer")
        return selected

    def static_file(name):
        try:
            resolved = (WEB_DIRECTORY / name).resolve(strict=True)
            if not resolved.is_relative_to(WEB_DIRECTORY.resolve()) or not resolved.is_file():
                raise KeyError("asset unavailable")
        except (OSError, ValueError):
            raise KeyError("asset unavailable") from None
        return send_from_directory(WEB_DIRECTORY, name)

    @application.before_request
    def local_access():
        try:
            parsed = urlsplit("//" + request.host)
            host_is_local = (not parsed.path and not parsed.query and not parsed.fragment
                             and parsed.username is None and parsed.password is None and _loopback(parsed.hostname))
            parsed.port
        except ValueError:
            host_is_local = False
        if not _loopback(request.remote_addr) or not host_is_local:
            return jsonify(error="本地演练仅允许回环访问"), 403
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.host_url.rstrip("/")
            if request.headers.get("Origin") and request.headers["Origin"] != origin:
                return jsonify(error="本地演练写操作必须来自同一来源"), 403
            if request.headers.get("Sec-Fetch-Site", "none") not in {"none", "same-origin"}:
                return jsonify(error="本地演练写操作必须来自同一来源"), 403
            referer = request.headers.get("Referer")
            if referer:
                try:
                    parsed_referer = urlsplit(referer)
                    referer_origin = parsed_referer.scheme + "://" + parsed_referer.netloc
                except ValueError:
                    referer_origin = ""
                if referer_origin != origin:
                    return jsonify(error="本地演练写操作必须来自同一来源"), 403

    @application.after_request
    def protect(response):
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                                 "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        return response

    @application.errorhandler(TradeConflict)
    def conflict(_error):
        return jsonify(error="事项或策略已变化，请刷新后重新决定"), 409

    @application.errorhandler(PermissionError)
    def denied(_error):
        return jsonify(error="无权访问此事项或范围"), 403

    @application.errorhandler(KeyError)
    def absent(_error):
        return jsonify(error="事项或资源不存在"), 404

    @application.errorhandler(ValueError)
    @application.errorhandler(TypeError)
    def invalid(_error):
        return jsonify(error="请求内容不符合当前操作要求"), 400

    @application.errorhandler(IntegrationUnavailable)
    def unavailable(_error):
        message = "中台连接暂不可用，请检查连接状态" if runtime_mode == "connected" else "本地演练结果暂不可用，请查看事项记录"
        return jsonify(error=message), 503

    @application.errorhandler(HTTPException)
    def http_error(error):
        messages = {400: "请求内容不符合当前操作要求", 404: "事项或资源不存在",
                    405: "当前接口不支持此操作", 413: "请求内容超过本地演练大小限制"}
        return jsonify(error=messages.get(error.code, "本地演练请求失败")), error.code or 500

    @application.errorhandler(Exception)
    def unexpected(_error):
        application.logger.error("local simulation workbench request failed")
        return jsonify(error="本地演练处理失败，请刷新后重试"), 500

    @application.get("/healthz")
    def health():
        return jsonify(status="ok", component="local-simulation-workbench", mode=runtime_mode)

    @application.get("/")
    @application.get("/ui")
    def workbench():
        return static_file("index.html")

    @application.get("/workbench-assets/<path:name>")
    def asset(name):
        return static_file(name)

    @application.get("/results/<identifier>")
    @application.get("/goods/<identifier>")
    def buyer_page(identifier):
        return static_file("goods.html")

    @application.get("/api/session")
    def session_state():
        return jsonify(identity())

    @application.post("/api/session")
    def login():
        payload = body()
        username = payload.get("username")
        password = payload.get("password")
        remember = payload.get("remember_browser", False)
        if (set(payload) - {"username", "password", "remember_browser"} or not isinstance(username, str)
                or not isinstance(password, str) or len(username) > 100 or len(password) > 1024
                or not isinstance(remember, bool) or (remember and remember_signer is None)):
            raise ValueError("invalid local login payload")
        address = request.remote_addr
        with login_lock:
            attempts, since = failures.get(address, (0, 0))
            if time.monotonic() - since > 300:
                attempts = 0
            if attempts >= 10:
                return jsonify(error="登录尝试过多，请稍后再试"), 429
            account = accounts.get(username)
            expected = account["password"] if account else secrets.token_hex(32)
            valid = hmac.compare_digest(password.encode(), expected.encode()) and account is not None
            if not valid:
                failures[address] = (attempts + 1, time.monotonic())
                return jsonify(error="账号或演练口令错误"), 401
            failures.pop(address, None)
        start_session(username)
        response = jsonify(identity())
        if not remember:
            return clear_remembered_cookie(response)
        token = remember_signer.dumps({"version": remember_versions[username], "origin": request.host_url.rstrip("/")})
        response.set_cookie(REMEMBER_COOKIE, token, max_age=REMEMBER_LIFETIME, path=REMEMBER_PATH,
                            httponly=True, secure=True, samesite="Strict")
        return response

    @application.get(REMEMBER_PATH)
    def remembered_session_state():
        if remember_signer is None:
            return jsonify(error="此工作台未启用一键登录"), 404
        return jsonify(remembered_browser=remembered_operator() is not None)

    @application.post(REMEMBER_PATH)
    def resume_remembered_session():
        if remember_signer is None:
            return jsonify(error="此工作台未启用一键登录"), 404
        if request.headers.get("Origin") != request.host_url.rstrip("/"):
            return jsonify(error="一键登录必须来自当前工作台页面"), 403
        if body():
            raise ValueError("remembered login does not accept credentials")
        username = remembered_operator()
        if username is None:
            response = jsonify(error="记住的登录已失效，请使用账号和密码登录")
            response.status_code = 401
            return clear_remembered_cookie(response)
        start_session(username)
        return jsonify(identity())

    @application.delete("/api/session")
    @require()
    def logout():
        session.clear()
        return clear_remembered_cookie(jsonify(identity()))

    @application.get("/api/workbench/state")
    @application.get("/api/state")
    @require()
    def state():
        if current_operator()["role"] == "reply_admin":
            return jsonify(reply_configuration_shell(current_operator(), runtime_mode))
        return call_runtime("snapshot", current_operator())

    if runtime_mode == "connected":
        @application.get("/api/workbench/connection")
        @require()
        def connection():
            with runtime.lock:
                snapshot = (reply_configuration_shell(current_operator(), runtime_mode)
                            if current_operator()["role"] == "reply_admin" else runtime.snapshot(current_operator()))
                return jsonify(mode=runtime_mode, connection=snapshot.get("connection", {}), readiness=snapshot.get("readiness", {}))

        @application.get("/api/workbench/alliance-onsale")
        @require()
        def alliance_onsale():
            if set(request.args) - {"limit", "offset"}:
                raise ValueError("alliance catalog query only accepts limit and offset")
            for key in request.args:
                if len(request.args.getlist(key)) != 1:
                    raise ValueError("one " + key + " selector is required")
            try:
                limit = int(request.args.get("limit", "1000"))
                offset = int(request.args.get("offset", "0"))
            except (TypeError, ValueError):
                raise ValueError("alliance catalog limit and offset must be integers") from None
            if not 1 <= limit <= 2000 or offset < 0:
                raise ValueError("alliance catalog limit must be between 1 and 2000 and offset non-negative")
            return call_runtime("alliance_onsale", current_operator(), limit, offset)

    @application.get("/api/matters/<kind>/<identifier>")
    @require()
    def detail(kind, identifier):
        matter_kind(kind)
        with runtime.lock:
            result = runtime.detail(kind, identifier)
            if result is None:
                raise KeyError(identifier)
            return jsonify(result)

    @application.post("/api/matters/<kind>/<identifier>/decisions")
    @require()
    def decide(kind, identifier):
        matter_kind(kind)
        return call_runtime("decide", kind, identifier, body(), current_operator())

    @application.post("/api/matters/action/<identifier>/inspect")
    @require()
    def inspect_action(identifier):
        return call_runtime("inspect_action", identifier, body(), current_operator())

    @application.post("/api/workbench/controls")
    @require("admin")
    def control():
        return call_runtime("control", body(), current_operator())

    @application.post("/api/workbench/policies/preview")
    @require("admin")
    def preview_policy():
        return call_runtime("preview_policy", body())

    @application.post("/api/workbench/policies")
    @require("admin")
    def save_policy():
        return call_runtime("save_policy", body(), current_operator())

    @application.get("/api/settings/wecom-reply-templates")
    @require()
    def wecom_reply_templates():
        return call_runtime("wecom_reply_templates")

    @application.put("/api/settings/wecom-reply-templates")
    @require("reply_templates")
    def save_wecom_reply_templates():
        return call_runtime("save_wecom_reply_templates", body(), current_operator())

    @application.get("/api/workbench/wecom-reply-configuration")
    @require("reply_configuration")
    def wecom_reply_configuration():
        return call_runtime("wecom_reply_configuration", current_operator())

    @application.post("/api/workbench/wecom-reply-configuration/preview")
    @require("reply_configuration")
    def preview_wecom_reply_configuration():
        return call_runtime("preview_wecom_reply_configuration", body(), current_operator())

    @application.put("/api/workbench/wecom-reply-configuration")
    @require("reply_templates")
    def save_wecom_reply_configuration():
        try:
            return call_runtime("save_wecom_reply_configuration", body(), current_operator())
        except UnverifiedInventoryClaim as error:
            return jsonify(error.response()), 400

    @application.get("/api/workbench/wecom-group-arrivals")
    @require()
    def wecom_group_arrivals():
        operator = current_operator()
        authorize_operator(operator)
        return call_runtime("wecom_group_arrivals", operator)

    @application.post("/api/workbench/wecom-group-arrivals/<identifier>/followed")
    @require()
    def follow_wecom_group_arrival(identifier):
        operator = current_operator()
        authorize_operator(operator)
        payload = body()
        if payload:
            raise ValueError("follow-up accepts no client-supplied fields")
        return call_runtime("follow_wecom_group_arrival", identifier, payload, operator)

    @application.get("/api/workbench/sale-announcements")
    @require()
    def sale_announcements():
        operator = current_operator()
        authorize_operator(operator)
        return call_runtime("sale_announcements", operator)

    def sale_request(operation):
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime(operation, payload, current_operator())

    @application.post("/api/workbench/sale-announcements/preview")
    @require()
    def preview_sale_announcements():
        return sale_request("preview_sale_announcements")

    @application.post("/api/workbench/sale-announcements/records")
    @require()
    def sale_announcement_records():
        return sale_request("sale_announcement_records")

    @application.put("/api/workbench/sale-announcements")
    @require("admin")
    def save_sale_announcements():
        return sale_request("save_sale_announcements")

    @application.put("/api/workbench/sale-announcements/activation")
    @require("admin")
    def activate_sale_announcements():
        return sale_request("activate_sale_announcements")

    @application.get("/api/workbench/wecom-group-rules")
    @require()
    def wecom_group_rules():
        operator = current_operator()
        authorize_operator(operator)
        return call_runtime("wecom_group_rules", operator)

    @application.put("/api/workbench/wecom-group-rules/settings")
    @require("admin")
    def save_wecom_group_rules():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("save_wecom_group_rules", payload, current_operator())

    @application.put("/api/workbench/wecom-group-rules/activation")
    @require("admin")
    def activate_wecom_group_rule():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("activate_wecom_group_rule", payload, current_operator())

    @application.get("/api/workbench/group-invite-sync")
    @require()
    def group_invite_sync():
        operator = current_operator()
        authorize_operator(operator)
        return call_runtime("group_invite_sync_snapshot", operator)

    @application.put("/api/workbench/group-invite-sync/settings")
    @require("admin")
    def save_group_invite_sync():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("save_group_invite_sync_config", payload, current_operator())

    @application.post("/api/workbench/group-invite-sync/test-account")
    @require()
    def test_group_invite_sync_account():
        operator = current_operator()
        authorize_operator(operator)
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("test_group_invite_sync_account", payload, operator)

    @application.post("/api/workbench/group-invite-sync/run")
    @require("admin")
    def run_group_invite_sync():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("run_group_invite_sync_now", payload, current_operator())

    @application.post("/api/workbench/group-invite-sync/tag-contacts")
    @require("admin")
    def run_tag_sync():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("run_tag_sync", payload, current_operator())

    @application.get("/api/workbench/group-invite")
    @require()
    def group_invite():
        operator = current_operator()
        authorize_operator(operator)
        return call_runtime("group_invite_snapshot", operator)

    @application.put("/api/workbench/group-invite/settings")
    @require("admin")
    def save_group_invite():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("save_group_invite_config", payload, current_operator())

    @application.post("/api/workbench/group-invite/run")
    @require("admin")
    def run_group_invite():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("run_group_invite_now", payload, current_operator())

    @application.get("/api/workbench/wecom-group-whitelist")
    @require()
    def wecom_group_whitelist():
        operator = current_operator()
        authorize_operator(operator)
        return call_runtime("wecom_group_whitelist", operator)

    @application.put("/api/workbench/wecom-group-whitelist")
    @require("admin")
    def save_wecom_group_whitelist():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("save_wecom_group_whitelist", payload, current_operator())

    @application.get("/api/workbench/wecom-patrol-members")
    @require()
    def posting_roster():
        operator = current_operator()
        authorize_operator(operator)
        if request.args:
            group_ids = request.args.getlist("group_id")
            if set(request.args) != {"group_id"} or len(group_ids) != 1 or not group_ids[0]:
                raise ValueError("one WeCom group_id selector is required")
            return call_runtime("posting_roster", operator, group_ids[0])
        return call_runtime("posting_roster", operator)

    @application.get("/api/workbench/wecom-global-employees")
    @require()
    def wecom_global_employees():
        return call_runtime("wecom_global_employees", current_operator())

    @application.put("/api/workbench/wecom-global-employees")
    @require("admin")
    def save_wecom_global_employees():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("save_wecom_global_employees", payload, current_operator())

    @application.put("/api/workbench/wecom-patrol-members")
    @require("admin")
    def confirm_posting_roster():
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        return call_runtime("confirm_posting_roster", payload, current_operator())

    @application.get("/api/workbench/group-sends")
    @require()
    def group_sends():
        operator = current_operator()
        authorize_operator(operator)
        if offline_group_sends is not None:
            return jsonify(offline_group_sends.snapshot(operator))
        return call_runtime("group_sends", operator)

    @application.post("/api/workbench/group-sends")
    @require()
    def submit_group_send():
        operator = current_operator()
        authorize_operator(operator)
        payload = body()
        if "_operator" in payload:
            raise ValueError("operator identity must come from the local session")
        if offline_group_sends is not None:
            return jsonify(offline_group_sends.submit(payload, operator))
        return call_runtime("submit_group_send", payload, operator)

    @application.post("/api/workbench/directory/<kind>/<identifier>")
    @require("admin")
    def directory_update(kind, identifier):
        if kind not in DIRECTORY_KINDS:
            raise ValueError("unsupported directory kind")
        return call_runtime("directory_update", kind, identifier, body(), current_operator())

    @application.post("/api/simulation/scenes")
    @require()
    def reset():
        payload = body()
        if set(payload) != {"scenario_id"}:
            raise ValueError("scenario reset requires one scenario identity")
        return call_runtime("reset", payload["scenario_id"], current_operator())

    @application.post("/api/simulation/messages")
    @require()
    def message():
        return call_runtime("message", body())

    @application.post("/api/simulation/advance")
    @require()
    def advance():
        payload = body()
        if set(payload) != {"seconds"}:
            raise ValueError("business clock requires seconds only")
        return call_runtime("advance", payload["seconds"])

    @application.post("/api/simulation/run")
    @require()
    def run():
        if body():
            raise ValueError("local execution accepts no overrides")
        return call_runtime("run")

    @application.post("/api/simulation/catalog")
    @require()
    def catalog():
        return call_runtime("catalog", body())

    @application.get("/api/simulation/export")
    @require()
    def export():
        response = call_runtime("export")
        response.headers["Content-Disposition"] = 'attachment; filename="gewei-workbench-evidence.json"'
        return response

    @application.get("/api/buyer/results/<identifier>")
    def buyer_result(identifier):
        return call_runtime("buyer_result", identifier, viewer())

    @application.get("/api/buyer/goods/<identifier>")
    def buyer_goods(identifier):
        return call_runtime("buyer_goods", identifier, viewer())

    return application
