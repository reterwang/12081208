"""Buyer access through persistent SCRM, full service and an external synthetic provider."""
import copy
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock
import urllib.request
from urllib.parse import quote, urlencode, urlsplit

from flask import Flask, make_response, redirect, request
import pytest
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.serving import make_server

from middle_platform.workbench import create_app as create_workbench
from tests.test_wecom_workbench_ingress import BUYER, GROUP, ORIGIN, _LocalResponse, wecom_workbench
from tests.test_workbench_connectivity_platform_queries import OTHER_GROUP, PlatformQueryBackend, PlatformQueryCase


PASSWORD = "synthetic-buyer-operator-password"
PROVIDER_PASSWORD = "synthetic-independent-buyer-password"
FORWARDED = "independent-forwarded-buyer"
PROVIDER_PATH = "/synthetic-buyer-provider"


class SyntheticBuyerProvider:
    def __init__(self):
        self.contexts = {}
        self.credentials = {}
        self.revoked = set()
        self.reads = 0
        self.failure = None
        self.application = Flask("independent-synthetic-buyer-provider")

        @self.application.route("/login", methods=["GET", "POST"])
        def login():
            destination = request.values.get("next", "")
            target = urlsplit(destination)
            if target.scheme not in {"http", "https"} or target.hostname not in {"localhost", "127.0.0.1"}:
                return "Synthetic provider destination rejected", 400
            if request.method == "GET":
                return '<form method="post"><label>外部合成买家账号<input name="username"></label><label>口令<input name="password" type="password"></label><button>认证并继续</button></form>'
            actor = request.form.get("username")
            if actor not in {BUYER, FORWARDED} or request.form.get("password") != PROVIDER_PASSWORD:
                return "Synthetic provider authentication rejected", 403
            context, credential = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
            self.contexts[context] = credential
            self.credentials[credential] = actor
            response = make_response(redirect(destination))
            response.set_cookie("synthetic_buyer_context", context, httponly=True, samesite="Strict", path="/")
            return response

    def read(self, browser_request):
        self.reads += 1
        if self.failure:
            raise self.failure
        if hasattr(self, "read_result"):
            return self.read_result
        context = browser_request.cookies.get("synthetic_buyer_context")
        credential = self.contexts.get(context)
        if credential in self.revoked:
            raise PermissionError("synthetic provider revoked the browser context")
        return credential

    def authenticate(self, credential):
        if credential not in self.credentials or credential in self.revoked:
            raise PermissionError("synthetic buyer authentication rejected")
        return self.credentials[credential]


class BuyerBackend(PlatformQueryBackend):
    def __init__(self, provider):
        super().__init__()
        self.provider = provider
        self.origin = "http://localhost"
        self.permissions[FORWARDED] = {OTHER_GROUP}
        self.authentications = []
        self.authentication_results = None
        self.link_fault = None

    def authenticate_viewer(self, credential):
        self.authentications.append(credential)
        authenticated = self.provider.authenticate(credential)
        return next(self.authentication_results) if self.authentication_results is not None else authenticated

    def result_link(self, result_id, filters, buyer_id):
        return self.origin + "/results/" + quote(result_id, safe="") + "?generated=synthetic-result#live"

    def product_link(self, product_ids, viewer_id):
        if self.link_fault is not None:
            return self.link_fault
        return self.origin + "/goods/" + quote(product_ids[0], safe="") + "?generated=synthetic-product#live"


class BuyerCase(PlatformQueryCase):
    def __init__(self, source_fixture, directory, *, reader=True):
        self.provider = SyntheticBuyerProvider()
        super().__init__(source_fixture, directory, reply_planning_enabled=True)
        self.remote_client = self.case.application.test_client()
        self.patch.setattr(urllib.request.OpenerDirector, "open", lambda opener, upstream, timeout=None: self.loopback(opener, upstream, timeout))
        options = {"buyer_credential_reader": self.provider.read} if reader else {}
        self.frontend_app = create_workbench(directory / "connected-buyer", mode="connected", remote_url=ORIGIN,
            remote_username=self.case.settings.operator_id, remote_password_file=self.case.settings.operator_key_file,
            users={"admin": {"password": PASSWORD, "role": "admin"}}, **options)
        self.frontend_app.wsgi_app = DispatcherMiddleware(self.frontend_app.wsgi_app,
            {PROVIDER_PATH: self.provider.application})
        self.frontend = self.frontend_app.test_client()
        login = self.frontend.post("/api/session", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 200
        self.csrf = {"X-CSRF-Token": login.json["csrf"]}
        self.browser = self.frontend_app.test_client()

    def restart(self):
        if not isinstance(self.backend, BuyerBackend):
            self.backend = self.case.backend = BuyerBackend(self.provider)
        super().restart()
        self.remote_client = self.case.application.test_client()

    def loopback(self, _opener, upstream, timeout=None):
        assert upstream.full_url.startswith(ORIGIN + "/"), upstream.full_url
        path = upstream.full_url[len(ORIGIN):]
        response = self.remote_client.open(path, method=upstream.get_method(), data=upstream.data,
            headers=dict(upstream.header_items()))
        if path == "/api/events" and response.status_code == 202:
            self.source.receipts.append(response.json)
        return _LocalResponse(response)

    def saved_result(self, demand):
        state = self.frontend.get("/api/state")
        assert state.status_code == 200
        return next(result for result in state.json["results"] if result["id"] == demand["result_id"])

    def authenticate(self, link, *, actor=BUYER, client=None):
        client = self.browser if client is None else client
        path = PROVIDER_PATH + "/login?" + urlencode({"next": link})
        assert client.get(path).status_code == 200
        response = client.post(path, data={"username": actor, "password": PROVIDER_PASSWORD})
        assert response.status_code == 302 and response.location == link
        page = client.get(response.location)
        assert page.status_code == 200 and b"goods.js" in page.data
        return client

    def result(self, demand, *, client=None, suffix="", headers=None):
        client = self.browser if client is None else client
        return client.get("/api/buyer/results/" + demand["result_id"] + suffix, headers=headers)


def test_missing_buyer_reader_is_explicit_after_normal_scrm_result_generation(wecom_workbench, tmp_path):
    buyer = BuyerCase(wecom_workbench, tmp_path, reader=False)
    demand = buyer.purchase()
    result = buyer.saved_result(demand)
    assert result["link"].startswith("http://localhost/results/")
    buyer.authenticate(result["link"])
    response = buyer.result(demand)
    assert response.status_code == 503
    assert response.json == {"error": "买家认证接入未就绪", "error_code": "buyer_auth_unavailable"}
    assert buyer.backend.authentications == []
    assert len(buyer.source.rows("messages")) == len(buyer.source.rows("middle_platform_source_outbox")) == 1
    assert buyer.source.rows("middle_platform_outbound") == []


def test_normal_generated_result_and_goods_use_external_browser_identity_after_restart(wecom_workbench, tmp_path):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    saved = buyer.saved_result(demand)
    buyer.authenticate(saved["link"])
    response = buyer.result(demand)
    assert response.status_code == 200, response.text
    result = response.json
    assert result["result_link"] == saved["link"]
    assert result["viewer_id"] == BUYER and result["permission_checked"] is True
    assert [row["id"] for row in result["products"]] == ["local", "other"]
    assert result["query_receipt"]["query"] == {"viewer_id": BUYER, "filters": {"brand": "苹果", "model": "iPhone 14"},
        "group_id": "", "seller_id": ""}
    assert result["query_receipt"]["source"]["domain"] == "synthetic"
    assert result["query_receipt"]["source"]["observed_at"] is None
    generated_product = result["products"][0]["goods_url"]
    assert generated_product == "http://localhost/goods/local?generated=synthetic-product#live"
    assert buyer.browser.get(generated_product).status_code == 200
    goods = buyer.browser.get("/api/buyer/goods/local")
    assert goods.status_code == 200, goods.text
    assert goods.json["product"]["goods_url"] == generated_product
    assert goods.json["viewer_id"] == goods.json["query_receipt"]["query"]["viewer_id"] == BUYER
    assert goods.json["query_receipt"]["query"]["filters"] == {}
    buyer.restart()
    reopened = buyer.result(demand)
    assert reopened.status_code == 200 and reopened.json["result_link"] == saved["link"]
    assert reopened.json["products"] == result["products"]
    state = buyer.frontend.get("/api/state")
    serialized = json.dumps([result, goods.json, reopened.json, state.json])
    assert all(credential not in serialized for credential in buyer.provider.credentials)
    assert all(context not in serialized for context in buyer.provider.contexts)
    assert len(buyer.source.rows("messages")) == len(buyer.source.rows("middle_platform_source_outbox")) == 1
    assert buyer.source.rows("middle_platform_outbound") == []


def test_one_access_cannot_query_a_different_second_authenticated_buyer(wecom_workbench, tmp_path):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.authenticate(buyer.saved_result(demand)["link"])
    before = copy.deepcopy(buyer.backend.queries)
    buyer.backend.authentication_results = iter([BUYER, FORWARDED])
    response = buyer.result(demand)
    assert response.status_code == 403, response.text
    assert buyer.backend.queries == before
    assert "products" not in response.json and FORWARDED not in response.text


@pytest.mark.parametrize("identity", [True, 11, " ", "buyer\nforged"])
def test_invalid_authenticated_identity_never_reaches_inventory(wecom_workbench, tmp_path, identity):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.authenticate(buyer.saved_result(demand)["link"])
    before = copy.deepcopy(buyer.backend.queries)
    buyer.backend.authentication_results = iter([identity, identity])
    response = buyer.browser.get("/api/buyer/goods/local")
    assert response.status_code == 403
    assert buyer.backend.queries == before
    buyer.backend.authentication_results = iter([identity])
    credential, = buyer.provider.credentials
    direct = buyer.case.client.get("/api/results/" + demand["result_id"], headers={"Authorization": "Bearer " + credential})
    assert direct.status_code == 403
    assert buyer.backend.queries == before


def test_operator_session_and_selected_viewer_cannot_replace_external_buyer_authentication(wecom_workbench, tmp_path):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    assert buyer.frontend.get("/api/session").json["authenticated"] is True
    for suffix in ("", "?viewer_id=" + BUYER):
        response = buyer.result(demand, client=buyer.frontend, suffix=suffix)
        assert response.status_code == 403
        assert response.json["error_code"] == "buyer_auth_required"
    assert buyer.backend.authentications == []


@pytest.mark.parametrize("authorization", ["", "Basic synthetic-private", "Bearer", "Bearer ",
                                          "Bearer first second", "Bearer forged-credential"])
def test_explicit_invalid_authorization_never_falls_back_to_valid_external_context(wecom_workbench, tmp_path, authorization):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.authenticate(buyer.saved_result(demand)["link"])
    reads = buyer.provider.reads
    response = buyer.result(demand, headers={"Authorization": authorization})
    assert response.status_code == 403
    assert response.json["error_code"] == "buyer_auth_failed"
    assert buyer.provider.reads == reads
    assert "synthetic-private" not in response.text and "products" not in response.json


@pytest.mark.parametrize("credential", [True, {"viewer_id": BUYER}, b"opaque", "contains space", "bad\x7fvalue", "x" * 8193])
def test_external_reader_bad_credential_is_rejected_before_backend_authentication(wecom_workbench, tmp_path, credential):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.provider.read_result = credential
    response = buyer.result(demand)
    assert response.status_code == 403 and response.json["error_code"] == "buyer_auth_failed"
    assert buyer.backend.authentications == []
    assert "products" not in response.json


@pytest.mark.parametrize("failure,status,code", [(TimeoutError("private-provider-credential"), 503, "buyer_auth_unavailable"),
    (RuntimeError("private-provider-credential"), 503, "buyer_auth_unavailable"),
    (PermissionError("private-provider-credential"), 403, "buyer_auth_failed")])
def test_external_provider_failures_are_finite_and_do_not_disclose_credentials(wecom_workbench, tmp_path, failure, status, code):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.provider.failure = failure
    response = buyer.result(demand)
    assert response.status_code == status and response.json["error_code"] == code
    assert "private-provider-credential" not in response.text and "products" not in response.json
    assert buyer.backend.authentications == []


def test_revoked_external_context_and_conflicting_selected_viewer_do_not_query(wecom_workbench, tmp_path):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.authenticate(buyer.saved_result(demand)["link"])
    assert buyer.result(demand).status_code == 200
    before = copy.deepcopy(buyer.backend.queries)
    conflict = buyer.result(demand, suffix="?viewer_id=" + FORWARDED)
    assert conflict.status_code == 403 and buyer.backend.queries == before
    buyer.provider.revoked.update(buyer.provider.credentials)
    revoked = buyer.result(demand)
    assert revoked.status_code == 403 and revoked.json["error_code"] == "buyer_auth_failed"
    assert "products" not in revoked.json and buyer.backend.queries == before


def test_forwarded_buyer_keeps_old_conditions_and_other_authorized_groups(wecom_workbench, tmp_path):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    buyer.backend.products.append({**copy.deepcopy(buyer.backend.products[1]), "id": "new-model", "stock_id": "new-model",
                                  "model": "iPhone 15 Pro"})
    demand = buyer.purchase()
    old = buyer.saved_result(demand)
    changed = buyer.correct(demand["id"], {"brand": "苹果", "model": "iPhone 15 Pro"})
    latest = buyer.saved_result(changed)
    buyer.authenticate(old["link"], actor=FORWARDED)
    response = buyer.result(demand)
    assert response.status_code == 200, response.text
    result = response.json
    assert result["viewer_id"] == FORWARDED and [row["id"] for row in result["products"]] == ["other"]
    assert result["preferred_group_id"] == GROUP and result["group_match_count"] == 0
    assert result["filters"] == {"brand": "苹果", "model": "iPhone 14"}
    assert result["changed"] is True and result["latest_link"] == latest["link"]
    assert result["result_link"] == old["link"] and "buyer_id" not in result and "demand_id" not in result
    current = buyer.result(changed)
    assert current.status_code == 200 and [row["id"] for row in current.json["products"]] == ["new-model"]
    assert buyer.browser.get("/api/buyer/goods/local").status_code == 404
    buyer.backend.permissions[FORWARDED] = set()
    empty = buyer.result(demand)
    assert empty.status_code == 200 and empty.json["products"] == []
    assert empty.json["query_receipt"]["outcome"] == "empty"
    assert buyer.browser.get("/api/buyer/goods/other").status_code == 404
    assert buyer.saved_result(demand)["filters"] == old["filters"]


@pytest.mark.parametrize("fault", ["missing_products", "missing_coverage", "wrong_viewer", "source_conflict", "incomplete",
                                  "denied", "pagination", "timeout"])
def test_buyer_goods_requires_the_same_strict_query_receipt_as_results(wecom_workbench, tmp_path, fault):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.authenticate(buyer.saved_result(demand)["link"])
    assert buyer.browser.get("/api/buyer/goods/local").status_code == 200
    buyer.backend.fault = fault
    response = buyer.browser.get("/api/buyer/goods/local")
    assert response.status_code == 503
    assert "product" not in response.json and "PRIVATE_PLATFORM_CREDENTIAL" not in response.text
    result = buyer.result(demand)
    assert result.status_code == 503 and "products" not in result.json


@pytest.mark.parametrize("link", ["javascript:alert(1)", "http://uncontrolled.invalid/goods/local", "https://private:secret@host.invalid/goods/local", ""])
def test_unverified_generated_product_link_does_not_become_a_local_fallback(wecom_workbench, tmp_path, link):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.authenticate(buyer.saved_result(demand)["link"])
    buyer.backend.link_fault = link
    response = buyer.result(demand)
    assert response.status_code == 503 and "products" not in response.json
    assert "private:secret" not in response.text


def test_provider_source_keeps_exact_https_product_link_and_rejects_http_loopback(wecom_workbench, tmp_path):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.authenticate(buyer.saved_result(demand)["link"])
    assert buyer.result(demand).status_code == 200
    buyer.backend.fault = "provider_alias"
    buyer.backend.link_fault = "https://buyers.example.test/catalog/local?view=current&scope=authorized#facts"
    https = buyer.result(demand)
    assert https.status_code == 200
    assert https.json["query_receipt"]["source"]["domain"] == "provider"
    assert https.json["products"][0]["goods_url"] == buyer.backend.link_fault
    buyer.backend.link_fault = "http://localhost/goods/local?generated=synthetic-product#live"
    rejected = buyer.result(demand)
    assert rejected.status_code == 503 and "products" not in rejected.json


def test_explicit_valid_bearer_and_direct_service_api_keep_independent_authentication(wecom_workbench, tmp_path):
    buyer = BuyerCase(wecom_workbench, tmp_path)
    demand = buyer.purchase()
    buyer.authenticate(buyer.saved_result(demand)["link"])
    credential, = buyer.provider.credentials
    reads = buyer.provider.reads
    anonymous = buyer.frontend_app.test_client()
    authenticated = buyer.result(demand, client=anonymous, headers={"Authorization": "Bearer " + credential})
    assert authenticated.status_code == 200 and authenticated.json["viewer_id"] == BUYER
    assert buyer.provider.reads == reads
    path = "/api/results/" + demand["result_id"]
    assert buyer.case.client.get(path).status_code == 401
    assert buyer.case.client.get(path, headers={"Authorization": "Bearer forged"}).status_code == 403
    direct = buyer.case.client.get(path, headers={"Authorization": "Bearer " + credential})
    assert direct.status_code == 200 and direct.json["query_receipt"]["query"]["viewer_id"] == BUYER


def exercise_buyer_browser(buyer, directory):
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    selector = os.environ["ORCA_BROWSER_WORKTREE"]
    artifacts = Path(os.environ.get("ORCA_BUYER_EVIDENCE_DIR", directory / "browser-evidence"))
    artifacts.mkdir(parents=True, exist_ok=True)
    page, created, journal = None, [], []
    server, thread, origin = None, None, None

    def sanitized(value):
        encoded = json.dumps(value, ensure_ascii=False)
        for secret in [PASSWORD, PROVIDER_PASSWORD, *buyer.provider.contexts, *buyer.provider.credentials]:
            encoded = encoded.replace(secret, "[redacted]")
        return json.loads(encoded)

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=45,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = json.loads(result.stdout)
        journal.append(sanitized({"command": arguments[0], "result": reply.get("result"), "error": reply.get("error")}))
        assert result.returncode == 0 and reply["ok"], sanitized([arguments[0], reply, result.stderr])
        return reply["result"]

    def verify(values, expression=""):
        script = "(() => { const body = document.body.innerText; for (const value of "
        script += json.dumps(values, ensure_ascii=False) + ") if (!body.includes(value)) throw new Error('missing buyer evidence: ' + value);"
        script += expression + " })()"
        browser("eval", "--expression", script)

    def authenticate(actor, destination):
        browser("goto", "--url", origin + PROVIDER_PATH + "/login?" + urlencode({"next": destination}))
        browser("wait", "--selector", 'input[name="username"]')
        browser("fill", "--element", 'input[name="username"]', "--value", actor)
        browser("fill", "--element", 'input[name="password"]', "--value-stdin", stdin=PROVIDER_PASSWORD)
        browser("click", "--element", "form button")
        browser("wait", "--selector", "#goods-products .product-row")

    try:
        buyer.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
        server = make_server("127.0.0.1", 0, buyer.frontend_app, threaded=True)
        assert server.server_port not in {19483, 19484, 18082, 18079}
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
        thread.start()
        origin = buyer.backend.origin = f"http://127.0.0.1:{server.server_port}"
        demand = buyer.purchase()
        saved = buyer.saved_result(demand)
        assert saved["link"].startswith(origin + "/results/")
        page = browser("tab", "create", "--worktree", selector, "--url", origin + "/#business")["browserPageId"]
        created.append(page)
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        matter = '[data-action="matter"][data-kind="demand"][data-id="' + demand["id"] + '"]'
        browser("wait", "--selector", matter)
        browser("click", "--element", matter)
        generated = '#drawer-root a.text-button[href*="/results/"]'
        browser("wait", "--selector", generated)
        browser("eval", "--expression", "(() => { if (document.querySelector(" + json.dumps(generated) + ").href !== " +
                json.dumps(saved["link"]) + ") throw new Error('workbench changed the generated result URL'); })()")
        browser("click", "--element", generated)
        tabs = browser("tab", "list", "--worktree", selector)["tabs"]
        opened = [tab["browserPageId"] for tab in tabs if tab.get("url", "").startswith(saved["link"]) and tab["browserPageId"] not in created]
        assert len(opened) == 1, sanitized(tabs)
        page = opened[0]
        created.append(page)
        browser("wait", "--text", "需要买家认证")
        verify(["需要买家认证"], "if (document.querySelector('#goods-products').childElementCount) throw new Error('operator session granted buyer access');")
        assert buyer.backend.authentications == []
        authenticate(BUYER, saved["link"])
        verify([BUYER, "实际查询主体", "全部授权货源", "all_authorized", "优先展示群", GROUP,
                "合成数据", "offline-platform-query", "源观测时间未提供", "完整枚举"],
            "if (!document.querySelector('#goods-viewer').hidden || document.querySelectorAll('#goods-products .product-row').length !== 2) throw new Error('unverified buyer controls or scope');")
        browser("screenshot")
        browser("click", "--element", '#goods-products a[href*="/goods/local"]')
        browser("wait", "--selector", "#goods-detail .detail-card")
        verify([BUYER, "实际查询主体", "商品链接"],
            "if (!location.search.includes('generated=synthetic-product') || !location.search.includes('result_id=')) throw new Error('product destination lost generated context');")
        browser("click", "--element", "#goods-back")
        browser("wait", "--selector", "#goods-products .product-row")
        browser("reload")
        browser("wait", "--selector", "#goods-products .product-row")
        verify([BUYER, "iPhone 14"])
        browser("click", "--element", "#goods-refresh")
        browser("wait", "--selector", "#goods-products .product-row")
        browser("eval", "--expression", "(() => { if (new URL(location.href).searchParams.has('viewer_id')) throw new Error('refresh bound display identity to forwarded URL'); })()")
        forwarded_address = browser("snapshot", "--interactive")["url"]
        buyer.backend.products.append({**copy.deepcopy(buyer.backend.products[1]), "id": "new-model", "stock_id": "new-model", "model": "iPhone 15 Pro"})
        current = buyer.correct(demand["id"], {"brand": "苹果", "model": "iPhone 15 Pro"})
        latest = buyer.saved_result(current)
        browser("click", "--element", "#goods-refresh")
        browser("wait", "--text", "旧链接按原有条件查询当前库存")
        newest = '#goods-notices a[href*="/results/"]'
        browser("eval", "--expression", "(() => { if (document.querySelector(" + json.dumps(newest) + ").href !== " +
                json.dumps(latest["link"]) + ") throw new Error('latest generated result URL changed'); })()")
        browser("click", "--element", newest)
        browser("wait", "--selector", "#goods-products .product-row")
        verify([BUYER, "iPhone 15 Pro"])
        authenticate(FORWARDED, forwarded_address)
        verify([FORWARDED, "iPhone 14", "旧链接按原有条件查询当前库存", "all_authorized", OTHER_GROUP],
            "if (document.querySelectorAll('#goods-products .product-row').length !== 1 || document.querySelector('#goods-products a[href*=\"/goods/local\"]')) throw new Error('forwarded buyer inherited original permissions');")
        browser("screenshot")
        buyer.backend.fault = "missing_coverage"
        browser("click", "--element", "#goods-refresh")
        browser("wait", "--text", "货源连接暂不可用")
        verify(["货源连接暂不可用"], "if (document.querySelector('#goods-products').childElementCount) throw new Error('unknown query kept old goods');")
        buyer.backend.fault = ""
        browser("click", "--element", "#goods-refresh")
        browser("wait", "--selector", "#goods-products .product-row")
        buyer.provider.revoked.update(buyer.provider.credentials)
        browser("click", "--element", "#goods-refresh")
        browser("wait", "--text", "买家认证未通过")
        verify(["买家认证未通过"], "if (document.querySelector('#goods-products').childElementCount || document.querySelector('#goods-detail').childElementCount || !document.querySelector('#goods-viewer').hidden) throw new Error('revoked context kept buyer content');")
        browser("screenshot")
        assert buyer.source.rows("middle_platform_outbound") == []
        return {"browser_page_ids": created, "origin": origin, "result_id": demand["result_id"], "latest_result_id": current["result_id"],
                "authenticated_buyer": BUYER, "forwarded_buyer": FORWARDED, "outbound_count": 0,
                "forwarded_refreshed_browser_url": forwarded_address,
                "authentication": "external synthetic provider HTTP form and verified opaque context"}
    finally:
        primary_error = sys.exc_info()[1]
        closed, failed_pages, cleanup_errors = [], [], []
        for identifier in reversed(created):
            try:
                browser("tab", "close", "--page", identifier)
                closed.append(identifier)
            except BaseException as error:
                failed_pages.append(identifier)
                cleanup_errors.append(error)
        try:
            if server is not None and thread is not None and thread.is_alive():
                server.shutdown()
        except BaseException as error:
            cleanup_errors.append(error)
        try:
            if server is not None:
                server.server_close()
        except BaseException as error:
            cleanup_errors.append(error)
        try:
            if thread is not None and thread.ident is not None:
                thread.join(timeout=5)
                if thread.is_alive():
                    raise RuntimeError("buyer browser server did not stop")
        except BaseException as error:
            cleanup_errors.append(error)
        try:
            (artifacts / "buyer-browser-log.json").write_text(json.dumps(sanitized(journal), ensure_ascii=False, indent=2), encoding="utf-8")
        except BaseException as error:
            cleanup_errors.append(error)
        try:
            (artifacts / "buyer-browser-cleanup.json").write_text(json.dumps({"closed_page_ids": closed,
                "failed_page_ids": failed_pages, "cleanup_errors": [type(error).__name__ for error in cleanup_errors],
                "server_thread_alive": thread.is_alive() if thread is not None else False, "origin": origin}, indent=2), encoding="utf-8")
        except BaseException as error:
            cleanup_errors.append(error)
        if cleanup_errors:
            raise BaseExceptionGroup("buyer browser cleanup failed", ([primary_error] if primary_error is not None else []) + cleanup_errors) from None


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_BUYER_BROWSER") != "1", reason="explicit isolated Orca buyer-browser acceptance")
def test_actual_buyer_browser_authenticates_and_follows_normal_generated_links(wecom_workbench, tmp_path):
    receipt = exercise_buyer_browser(BuyerCase(wecom_workbench, tmp_path), tmp_path)
    artifacts = Path(os.environ.get("ORCA_BUYER_EVIDENCE_DIR", tmp_path / "browser-evidence"))
    (artifacts / "buyer-browser-receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.parametrize("failure", ["missing_worktree", "unwritable_artifacts"])
def test_buyer_browser_preflight_failure_starts_no_resources(monkeypatch, tmp_path, failure):
    server_factory = Mock(side_effect=AssertionError("preflight must finish before server startup"))
    thread_factory = Mock(side_effect=AssertionError("preflight must finish before thread startup"))
    monkeypatch.setattr(sys.modules[__name__], "make_server", server_factory)
    monkeypatch.setattr(sys.modules[__name__], "Thread", thread_factory)
    buyer = SimpleNamespace(patch=monkeypatch, frontend_app=object())
    if failure == "missing_worktree":
        monkeypatch.delenv("ORCA_BROWSER_WORKTREE", raising=False)
        expected = KeyError
    else:
        monkeypatch.setenv("ORCA_BROWSER_WORKTREE", "path:synthetic-cleanup-test")
        blocked = tmp_path / "artifact-blocker"
        blocked.write_text("not a directory", encoding="utf-8")
        monkeypatch.setenv("ORCA_BUYER_EVIDENCE_DIR", str(blocked))
        expected = FileExistsError
    with pytest.raises(expected):
        exercise_buyer_browser(buyer, tmp_path)
    server_factory.assert_not_called()
    thread_factory.assert_not_called()


def test_buyer_browser_thread_start_failure_still_closes_the_created_server(monkeypatch, tmp_path):
    monkeypatch.setenv("ORCA_BROWSER_WORKTREE", "path:synthetic-cleanup-test")
    monkeypatch.setenv("ORCA_BUYER_EVIDENCE_DIR", str(tmp_path / "artifacts"))
    server = Mock(server_port=19866)
    thread = Mock(ident=None)
    thread.is_alive.return_value = False
    thread.start.side_effect = RuntimeError("synthetic thread start failure")
    monkeypatch.setattr(sys.modules[__name__], "make_server", Mock(return_value=server))
    monkeypatch.setattr(sys.modules[__name__], "Thread", Mock(return_value=thread))
    buyer = SimpleNamespace(patch=monkeypatch, frontend_app=object(), backend=SimpleNamespace(),
                            provider=SimpleNamespace(contexts={}, credentials={}))
    with pytest.raises(RuntimeError, match="synthetic thread start failure"):
        exercise_buyer_browser(buyer, tmp_path)
    server.server_close.assert_called_once_with()
    server.shutdown.assert_not_called()
    thread.join.assert_not_called()


def test_buyer_browser_first_close_failure_still_closes_other_page_and_service(monkeypatch, tmp_path):
    monkeypatch.setenv("ORCA_BROWSER_WORKTREE", "path:synthetic-cleanup-test")
    artifacts = tmp_path / "artifacts"
    monkeypatch.setenv("ORCA_BUYER_EVIDENCE_DIR", str(artifacts))
    server = Mock(server_port=19866)
    thread = Mock(ident=1)
    thread.is_alive.return_value = True
    server.shutdown.side_effect = lambda: setattr(thread.is_alive, "return_value", False)
    monkeypatch.setattr(sys.modules[__name__], "make_server", Mock(return_value=server))
    monkeypatch.setattr(sys.modules[__name__], "Thread", Mock(return_value=thread))
    closed = []
    buyer = SimpleNamespace(patch=monkeypatch, frontend_app=object(), backend=SimpleNamespace(authentications=[]),
        provider=SimpleNamespace(contexts={}, credentials={}), purchase=lambda: {"id": "demand-cleanup"})
    buyer.saved_result = lambda demand: {"link": buyer.backend.origin + "/results/result-cleanup"}

    def cli(command, **options):
        result = {}
        if command[1:3] == ["tab", "create"]:
            result = {"browserPageId": "operator-page"}
        elif command[1:3] == ["tab", "list"]:
            result = {"tabs": [{"browserPageId": "buyer-page", "url": buyer.backend.origin + "/results/result-cleanup"}]}
        elif command[1] == "goto":
            raise RuntimeError("synthetic browser body failure")
        elif command[1:3] == ["tab", "close"]:
            identifier = command[command.index("--page") + 1]
            closed.append(identifier)
            if identifier == "buyer-page":
                return subprocess.CompletedProcess(command, 1, json.dumps({"ok": False, "error": "synthetic close failure"}), "")
        return subprocess.CompletedProcess(command, 0, json.dumps({"ok": True, "result": result}), "")

    monkeypatch.setattr(subprocess, "run", cli)
    with pytest.raises(BaseException) as caught:
        exercise_buyer_browser(buyer, tmp_path)
    assert closed == ["buyer-page", "operator-page"]
    server.shutdown.assert_called_once_with()
    server.server_close.assert_called_once_with()
    thread.join.assert_called_once_with(timeout=5)
    assert isinstance(caught.value, BaseExceptionGroup)
    assert any(isinstance(error, RuntimeError) and str(error) == "synthetic browser body failure" for error in caught.value.exceptions)
    assert any(isinstance(error, AssertionError) and "synthetic close failure" in str(error) for error in caught.value.exceptions)
    cleanup = json.loads((artifacts / "buyer-browser-cleanup.json").read_text(encoding="utf-8"))
    assert cleanup["closed_page_ids"] == ["operator-page"]
    assert cleanup["server_thread_alive"] is False
