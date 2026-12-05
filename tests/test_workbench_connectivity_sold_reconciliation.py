"""Persistent seller originals through the full service and connected reconciliation."""
import copy
import json
import os
from pathlib import Path
import subprocess
from dataclasses import replace
from threading import Thread

import pytest
from werkzeug.serving import make_server

from tests.test_group_posting_compliance import PostingBackend
from tests.test_seller_intake import LINK_15
from tests.test_wecom_workbench_ingress import BUYER, GROUP, ORIGIN, _LocalResponse, wecom_workbench
from tests.test_workbench_connectivity_group_product_evidence import EvidenceCase
from tests.test_workbench_connectivity_seller_intake import PASSWORD


class SoldBackend(PostingBackend):
    def __init__(self, clock, *, scope="bridge-real-scope"):
        super().__init__()
        self.clock = clock
        self.sale_scope = scope
        self.permissions[BUYER] = {GROUP}
        self.products = [{"id": "phone-evidence", "stock_id": "sold-shared-stock", "seller_id": BUYER,
            "group_id": GROUP, "status": "available", "quantity": 2, "version": "inventory-v1",
            "brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G", "color": "白色",
            "condition": "靓机", "price": 3000}]
        self.inspections = []
        self.operations = {}
        self.execute_state = "unknown"
        self.inspection_state = "confirmed"
        self.execute_applies = True
        self.receipt_change = None
        self.execute_error = None
        self.permission_change = None
        self.omit_write_permission = False
        self.before_query = None

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        if self.before_query:
            self.before_query()
        snapshot = super().query_goods(viewer_id, filters, seller_id=seller_id, group_id=group_id)
        if not self.omit_write_permission:
            versions = {product["id"]: product.get("version") for product in snapshot["products"]}
            permission = {"scope": self.sale_scope, "viewer_id": viewer_id, "merchant_id": seller_id,
                "seller_id": seller_id, "group_id": group_id, "operation": "mark_sold", "allowed": True,
                "current": True, "product_ids": list(versions), "expected_versions": versions,
                "source": copy.deepcopy(snapshot["query_evidence"]["source"]),
                "route": {"scope": "bridge-real-scope", "account_id": "fixture-wecom-account",
                          "binding_id": "fixture-binding", "group_id": GROUP}}
            if self.permission_change:
                self.permission_change(permission)
            snapshot["sale_permission"] = permission
        return snapshot

    def receipt(self, state, payload, key):
        evidence = payload.get("sale_evidence", {})
        source = evidence.get("inventory", {}).get("query_receipt", {}).get("source", {"id": "offline-business-inventory",
            "domain": "synthetic", "dataset_id": "business-test-inventory", "version": "snapshot-v1"})
        receipt = {"state": state, "operation": "mark_sold", "action_key": key,
            "scope": payload.get("scope"), "merchant_id": payload["merchant_id"], "group_id": payload["group_id"],
            "product_ids": copy.deepcopy(payload["product_ids"]), "sale_quantity": payload["sale_quantity"],
            "all_sold": payload["all_sold"], "expected_versions": copy.deepcopy(payload.get("expected_versions")),
            "source": {**source, "observed_at": self.clock()}, "permission_checked": True,
            "effect_verified": state == "confirmed", "receipt_id": "synthetic-sold-" + state,
            "attempt": sum(item[2] == key for item in self.executions),
            "access_token": "never-expose-sold-secret", "vendor_payload": {"password": "private"}}
        if self.receipt_change:
            self.receipt_change(receipt)
        return receipt

    def execute(self, operation, payload, idempotency_key):
        assert operation == payload["operation"] == "mark_sold"
        self.executions.append((operation, copy.deepcopy(payload), idempotency_key))
        if self.execute_applies and idempotency_key not in self.operations:
            self.operations[idempotency_key] = copy.deepcopy(payload)
            for product in self.products:
                if product["id"] in payload["product_ids"]:
                    product["quantity"] = 0 if payload["all_sold"] else product["quantity"] - payload["sale_quantity"]
                    product["status"] = "available" if product["quantity"] else "sold"
                    product["version"] = "inventory-v2"
        if self.execute_error:
            raise self.execute_error
        return self.receipt(self.execute_state, payload, idempotency_key)

    def inspect(self, action):
        self.inspections.append(copy.deepcopy(action))
        return self.receipt(self.inspection_state, action["payload"], action["action_key"])


class SoldCase(EvidenceCase):
    def start(self):
        if not isinstance(self.backend, SoldBackend):
            self.backend = SoldBackend(self.clock)
            self.adapters["backend"] = self.backend
            self.settings = replace(self.settings, send_enabled=True)
        super().start()
        self.case.store.clock = self.clock
        self.remote_client = self.case.application.test_client()

    def submit_native(self, text, **metadata):
        assert self.source.deliver_once() is False
        return super().submit_native(text, **metadata)

    def loopback(self, _opener, request, timeout=None):
        assert request.full_url.startswith(ORIGIN + "/"), request.full_url
        path = request.full_url[len(ORIGIN):]
        response = self.remote_client.open(path, method=request.get_method(), data=request.data,
            headers=dict(request.header_items()))
        if path == "/api/events" and response.status_code == 202:
            self.source.receipts.append(response.json)
        return _LocalResponse(response)

    def sold(self, *, quantity=1, all_sold=False, sender=BUYER, link=LINK_15, **changes):
        text = ("这个原帖全部售完" if all_sold else f"这个原帖已卖出{quantity}台") + " " + link
        event_id, raw = self.submit_native(text, sender=sender)
        self.deliver()
        intent = {"intent": "sold", "quantity": quantity, "all_sold": all_sold,
                  "source_message_ids": [event_id], "source_links": [link], **changes}
        self.recognize([intent], queries=())
        return event_id, raw

    def sale_actions(self):
        return [action for action in self.state()["actions"] if action["payload"].get("operation") == "mark_sold"]

    def inspect(self, action, **changes):
        return self.frontend.post("/api/matters/action/" + action["action_key"] + "/inspect", headers=self.csrf,
            json={"expected_version": action["_version"], "reason": "核对本人报售实际状态", **changes})

    def retry(self, action, **changes):
        return self.frontend.post("/api/matters/action/" + action["action_key"] + "/decisions", headers=self.csrf,
            json={"expected_version": action["_version"], "decision": "retry", "reason": "当前同动作确认未执行后续办", **changes})


def test_original_to_unknown_sale_and_connected_inspection_applies_once(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    original, _ = sale.original()
    assert sale.state()["publications"] == [] and sale.backend.executions == []
    checked = sale.recheck(original)
    assert checked.status_code == 200 and checked.json["recommendation"]["product_id"] == "phone-evidence"
    sold_id, raw = sale.sold()
    action, = sale.sale_actions()
    assert action["state"] == "unknown" and len(sale.backend.executions) == 1, action["outcome"]
    assert sale.backend.products[0]["quantity"] == 1 and len(sale.backend.operations) == 1
    publication, = sale.state()["publications"]
    assert publication["seller_report_anchor"] is True
    assert publication["batch_id"] == original["batch_id"]
    assert publication["source_message_ids"] == [original["event_id"]]
    assert action["payload"]["event_ids"] == [sold_id]
    assert action["payload"]["expected_versions"] == {"phone-evidence": "inventory-v1"}
    detail = sale.detail("action", action["action_key"])
    execute, = [entry for entry in detail["evidence"] if entry["name"] == "sold_receipt"]
    assert execute["data"]["phase"] == "execute"
    assert "never-expose-sold-secret" not in str(detail)
    assert sale.backend.inspections == []
    response = sale.inspect(action)
    assert response.status_code == 200, response.text
    assert response.json["state"] == "confirmed" and response.json["outcome"]["association_verified"] is True
    confirmed = sale.detail("action", action["action_key"])
    assert [entry["data"]["phase"] for entry in confirmed["evidence"] if entry["name"] == "sold_receipt"] == ["execute", "inspect"]
    publication, = sale.state()["publications"]
    assert publication["state"] == "partially_sold"
    audits = [entry for entry in sale.detail("publication", publication["id"])["evidence"]
              if entry["name"] == "seller_report_sale"]
    assert len(audits) == 1 and audits[0]["data"]["platform_order"] is False
    sale.start()
    sale.case.worker()
    sale.case.worker()
    assert source.submit(raw) == (200, b"ok") and source.deliver_once() is False
    assert len(sale.backend.executions) == len(sale.backend.operations) == 1
    assert len(sale.state()["publications"]) == 1
    assert sale.backend.products[0]["quantity"] == 1
    assert source.rows("middle_platform_outbound") == []


def test_all_sold_confirms_the_explicit_current_quantity_without_claiming_an_order(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.execute_state = "confirmed"
    sale.sold(quantity=2, all_sold=True)
    action, = sale.sale_actions()
    assert action["state"] == "confirmed" and action["outcome"]["association_verified"] is True
    assert sale.backend.products[0]["quantity"] == 0
    publication, = sale.state()["publications"]
    assert publication["state"] == "sold" and publication["platform_order"] is False
    assert sale.state()["group_product_posts"][0]["first_sale"]["state"] == "no_evidence"
    assert len(sale.backend.executions) == 1 and source.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("state", ["partial", "conflict"])
def test_partial_or_conflicting_receipt_preserves_its_limited_state_without_full_projection(wecom_workbench, tmp_path, state):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.execute_state = state
    sale.sold()
    action, = sale.sale_actions()
    assert action["state"] == "unknown"
    assert action["outcome"]["receipt"]["state"] == state
    assert action["outcome"]["reason"] == "sold_" + state + "_requires_review"
    publication, = sale.state()["publications"]
    assert publication["state"] == "linked"
    assert sale.retry(action).status_code == 409
    assert len(sale.backend.executions) == 1


@pytest.mark.parametrize("field,value", [
    ("operation", "sync_membership"), ("action_key", "another-sale"), ("scope", "foreign-scope"),
    ("merchant_id", "another-seller"), ("group_id", "another-group"), ("product_ids", ["another-product"]),
    ("sale_quantity", 2), ("all_sold", True), ("expected_versions", {"phone-evidence": "wrong-version"}),
    ("attempt", 0), ("permission_checked", False), ("effect_verified", False),
])
def test_unassociated_confirmed_receipt_cannot_confirm_or_retry_the_sale(wecom_workbench, tmp_path, field, value):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.execute_state = "confirmed"
    sale.backend.receipt_change = lambda receipt: receipt.update({field: value})
    sale.sold()
    action, = sale.sale_actions()
    assert action["state"] == "unknown" and len(sale.backend.executions) == 1
    assert sale.state()["publications"][0]["state"] == "linked"
    assert sale.retry(action).status_code == 409
    response = sale.inspect(action)
    assert response.status_code == 200 and response.json["state"] == "unknown"
    assert len(sale.backend.executions) == 1 and len(sale.backend.inspections) == 1
    assert "never-expose-sold-secret" not in str(sale.detail("action", action["action_key"]))


def test_strict_same_action_nonexecution_allows_only_manual_same_key_retry(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.execute_applies = False
    sale.sold()
    action, = sale.sale_actions()
    assert sale.retry(action).status_code == 409
    sale.backend.inspection_state = "blocked"
    sale.backend.receipt_change = lambda receipt: receipt.update(definitely_not_executed=True, same_key_retry_allowed=True)
    response = sale.inspect(action)
    assert response.status_code == 200 and response.json["state"] == "blocked"
    checked = response.json
    assert checked["outcome"]["proof_basis"] == "same_action_inspection"
    assert sale.retry(checked, reason=" ").status_code == 400
    assert sale.retry(checked, expected_version=action["_version"]).status_code == 409
    sale.backend.receipt_change = None
    sale.backend.execute_applies = True
    sale.backend.execute_state = "confirmed"
    retried = sale.retry(checked)
    assert retried.status_code == 200 and retried.json["state"] == "queued", retried.text
    sale.case.worker()
    final, = sale.sale_actions()
    assert final["state"] == "confirmed" and final["attempts"] == 2
    assert [item[2] for item in sale.backend.executions] == [action["action_key"], action["action_key"]]
    assert len(sale.backend.operations) == 1 and sale.backend.products[0]["quantity"] == 1
    assert len(sale.state()["publications"]) == 1 and source.rows("middle_platform_outbound") == []


def test_message_not_sent_proof_cannot_authorize_platform_sale_retry(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.execute_applies = False
    sale.sold()
    action, = sale.sale_actions()
    sale.backend.inspection_state = "blocked"
    sale.backend.receipt_change = lambda receipt: receipt.update(definitely_not_sent=True, same_key_retry_allowed=True)
    response = sale.inspect(action)
    assert response.status_code == 200 and response.json["state"] == "unknown"
    assert sale.retry(response.json).status_code == 409
    assert len(sale.backend.executions) == 1 and sale.backend.operations == {}


@pytest.mark.parametrize("case", ["foreign-author", "invented-link", "explicit-publication", "explicit-product", "ambiguous-link",
                                  "excess-quantity", "all-sold-quantity", "missing-version", "permission", "unreliable-quantity"])
def test_invalid_seller_source_inventory_and_explicit_targets_never_execute(wecom_workbench, tmp_path, case):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    changes = {}
    if case == "foreign-author":
        changes["sender"] = "other-seller"
    elif case == "invented-link":
        changes["source_links"] = ["https://foreign.invalid/product"]
    elif case == "explicit-publication":
        changes["publication_id"] = "missing-explicit-publication"
    elif case == "explicit-product":
        changes["product_ids"] = ["another-product"]
    elif case == "ambiguous-link":
        sale.original()
    elif case == "excess-quantity":
        changes["quantity"] = 3
    elif case == "all-sold-quantity":
        changes.update(all_sold=True, quantity=1)
    elif case == "missing-version":
        sale.backend.products[0].pop("version")
    elif case == "permission":
        sale.backend.permissions[BUYER] = set()
    elif case == "unreliable-quantity":
        sale.backend.quantity_reliable = False
    sale.sold(**changes)
    assert sale.sale_actions() == []
    assert sale.state()["publications"] == []
    assert sale.backend.executions == [] and sale.backend.operations == {}
    assert sale.state()["issues"] and source.rows("middle_platform_outbound") == []


def test_local_report_anchor_cannot_be_resumed_as_a_new_publication(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.execute_state = "confirmed"
    sale.sold()
    publication, = sale.state()["publications"]
    response = sale.frontend.post("/api/matters/publication/" + publication["id"] + "/decisions", headers=sale.csrf,
        json={"expected_version": publication["_version"], "decision": "resume", "reason": "核对关联用途"})
    assert response.status_code == 409
    assert sale.state()["publications"][0]["state"] == "partially_sold"
    assert len(sale.backend.executions) == 1


def test_read_inventory_permission_does_not_grant_sale_write_permission(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.omit_write_permission = True
    sale.sold()
    assert sale.backend.permission_checked is True
    assert sale.backend.executions == []
    assert sale.sale_actions() == [] and sale.state()["publications"] == []


@pytest.mark.parametrize("field,value", [("allowed", False), ("current", False), ("scope", "foreign-scope"),
    ("seller_id", "foreign-seller"), ("group_id", "foreign-group"), ("product_ids", ["foreign-product"]),
    ("expected_versions", {"phone-evidence": "wrong-version"}), ("route", {}), ("source", {})])
def test_sale_write_permission_requires_current_same_source_scope_and_product_versions(wecom_workbench, tmp_path, field, value):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.permission_change = lambda permission: permission.update({field: value})
    sale.sold()
    assert sale.backend.permission_checked is True
    assert sale.backend.executions == [] and sale.sale_actions() == []
    assert sale.state()["publications"] == []


@pytest.mark.parametrize("change", ["permission", "quantity", "version", "seller", "original-association"])
def test_changes_after_reservation_block_the_same_queued_sale_without_execution(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()

    def mutate():
        if len(sale.backend.queries) != 1:
            return
        if change == "permission":
            sale.backend.permission_change = lambda permission: permission.update(allowed=False)
        elif change == "quantity":
            sale.backend.products[0]["quantity"] = 3
        elif change == "version":
            sale.backend.products[0]["version"] = "inventory-v2"
        elif change == "seller":
            sale.backend.products[0]["seller_id"] = "another-seller"
        elif change == "original-association":
            sale.proof = {"product_id": "another-product"}

    sale.backend.before_query = mutate
    sale.sold()
    action, = sale.sale_actions()
    assert action["state"] == "blocked", action["outcome"]
    assert sale.backend.executions == [] and sale.backend.operations == {}
    assert sale.retry(action).status_code == 409


def test_effect_before_timeout_is_inspected_after_restart_without_executing_again(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    sale.original()
    sale.backend.execute_error = TimeoutError("synthetic response interrupted after the durable effect")
    sale.sold()
    original, = sale.sale_actions()
    assert original["state"] == "unknown" and sale.backend.products[0]["quantity"] == 1
    sale.clock.advance(1)
    sale.start()
    sale.case.worker()
    sale.case.worker()
    current, = sale.sale_actions()
    assert current["state"] == "confirmed" and current["action_key"] == original["action_key"]
    assert len(sale.backend.executions) == len(sale.backend.operations) == 1
    history = [entry["data"] for entry in sale.detail("action", current["action_key"])["evidence"]
               if entry["name"] == "sold_receipt"]
    assert [entry["phase"] for entry in history] == ["execute", "inspect"]
    assert history[0]["receipt"] == {"state": "unknown"}
    assert history[0]["judgment"]["state"] == "unknown"
    assert history[0]["judgment"]["association_verified"] is False
    assert history[1]["judgment"]["state"] == "confirmed"


def test_native_standalone_claim_does_not_create_a_sale_action_or_anchor(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    sale = SoldCase(source, patch, tmp_path)
    original, raw = sale.original()
    sale.submit_native("1", sender="independent-buyer", reply_conversation_id=GROUP,
        quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": "1"})
    sale.deliver()
    sale.recognize([{"intent": "chat"}], queries=())
    checked = sale.recheck(sale.post(original["event_id"]))
    assert checked.status_code == 200 and checked.json["first_sale"]["state"] == "claimed"
    assert sale.sale_actions() == [] and sale.state()["publications"] == []
    assert sale.backend.executions == [] and sale.backend.products[0]["quantity"] == 2
    assert source.rows("middle_platform_outbound") == []


def exercise_sold_browser(sale, directory):
    sale.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
    server = make_server("127.0.0.1", 0, sale.frontend_app, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    selector = os.environ["ORCA_BROWSER_WORKTREE"]
    artifacts = Path(os.environ.get("ORCA_SOLD_EVIDENCE_DIR", directory / "browser-evidence"))
    artifacts.mkdir(parents=True, exist_ok=True)
    page, journal = None, []

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--json"]
        if page and arguments[0] != "tab":
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=45,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = json.loads(result.stdout)
        journal.append({"command": arguments[0], "result": reply.get("result"), "error": reply.get("error")})
        assert result.returncode == 0 and reply["ok"], (arguments[0], result.stdout, result.stderr)
        return reply["result"]

    def verify(values):
        expression = "(() => { const body = document.querySelector('#drawer-root').innerText;"
        expression += "for (const text of " + json.dumps(values, ensure_ascii=False) + ") if (!body.includes(text)) throw new Error('missing: ' + text);"
        expression += "if (body.includes('never-expose-sold-secret') || body.includes('private')) throw new Error('unsafe receipt'); })()"
        browser("eval", "--expression", expression)

    try:
        original, _ = sale.original()
        sale.sold()
        action, = sale.sale_actions()
        assert action["state"] == "unknown"
        reads = len(sale.backend.queries)
        page = browser("tab", "create", "--worktree", selector, "--url", origin + "/#records")["browserPageId"]
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        row = '[data-action="record-detail"][data-kind="action"][data-id="' + action["action_key"] + '"]'
        browser("wait", "--selector", row)
        browser("click", "--element", row)
        browser("wait", "--text", "报售结果待核实")
        verify(["卖家报售", "seller_report", "platform_order=false", "原帖关联", original["event_id"],
                "phone-evidence", "inventory-v1", "1 台", "写权限已核实", "回执历史", "执行提交"])
        assert len(sale.backend.queries) == reads and sale.backend.inspections == []
        browser("screenshot")
        browser("click", "--element", '#drawer-root [data-action="inspect-action"]')
        browser("wait", "--selector", '#modal[open] textarea[name="reason"]')
        browser("fill", "--element", '#modal textarea[name="reason"]', "--value", "核对本人原帖的这一报售动作实际效果")
        browser("click", "--element", '#modal button[type="submit"]')
        browser("wait", "--text", "同动作效果已核实")
        verify(["同动作效果已核实", "本动作与目标关联已核实", "执行提交", "同动作只读核对", "synthetic-sold-confirmed"])
        assert len(sale.backend.executions) == len(sale.backend.operations) == 1
        browser("screenshot")
        inspected = len(sale.backend.inspections)
        sale.start()
        browser("reload")
        browser("wait", "--selector", row)
        browser("click", "--element", row)
        browser("wait", "--text", "同动作效果已核实")
        verify(["回执历史", "执行提交", "同动作只读核对", "synthetic-sold-confirmed"])
        assert len(sale.backend.inspections) == inspected
        assert len(sale.backend.executions) == len(sale.backend.operations) == 1
        assert sale.backend.products[0]["quantity"] == 1 and sale.source.rows("middle_platform_outbound") == []
        browser("screenshot")
        return {"browser_page_id": page, "origin": origin, "action_key": action["action_key"],
                "original_event_id": original["event_id"], "execution_count": 1, "effect_count": 1,
                "product_id": "phone-evidence", "remaining_quantity": 1}
    finally:
        try:
            if page:
                browser("tab", "close", "--page", page)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            (artifacts / "sold-browser-log.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_SOLD_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
def test_actual_connected_browser_inspects_seller_report_and_reopens_history(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    receipt = exercise_sold_browser(SoldCase(source, patch, tmp_path), tmp_path)
    artifacts = Path(os.environ.get("ORCA_SOLD_EVIDENCE_DIR", tmp_path / "browser-evidence"))
    (artifacts / "sold-browser-receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
