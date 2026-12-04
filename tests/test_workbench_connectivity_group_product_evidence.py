"""Persistent SCRM source, standard full service and connected evidence review."""
import copy
import json
import os
from pathlib import Path
import subprocess
from threading import Thread

import pytest
from werkzeug.serving import make_server

from middle_platform.posting_compliance import wecom_event_id
from middle_platform.workbench import create_app as create_workbench
from tests.test_seller_intake import ITEM_15, LINK_15, seller_intent
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, GROUP, ORIGIN, callback, wecom_workbench
from tests.test_workbench_connectivity_seller_intake import PASSWORD, SellerCase


PATH = "/api/workbench/group-product-posts/"


class EvidenceCase(SellerCase):
    def __init__(self, source, patch, directory):
        self.proof = {}
        self.read_error = None
        self.during_read = None
        self.omit_orders = False
        super().__init__(source, patch, directory)
        source.scrm.CONFIG["MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED"] = True

    def reader(self, key):
        self.reads.append(copy.deepcopy(key))
        if self.during_read:
            self.during_read()
        if self.read_error:
            raise self.read_error
        result = {"key": key, "source": "synthetic-order-history", "observed_at": int(self.clock()),
                "product_id": "phone-evidence", "availability": "sellable", "original_status": "active",
                "orders_complete": True, "claims_complete": True, "orders": [], **self.proof}
        if self.omit_orders:
            result.pop("orders")
        return result

    def original(self, *, text=ITEM_15):
        event_id, raw = self.submit_native(text + " " + LINK_15, reply_conversation_id=GROUP,
                                         clientMsgId=self.serial + 100001)
        self.deliver()
        self.recognize([seller_intent(source_message_ids=[event_id], item_text=text)])
        return self.post(event_id), raw

    def submit_native(self, text, *, sender="fixture-buyer", **metadata):
        self.serial += 1
        self.clock.advance(1)
        raw = callback(str(self.serial), int(self.clock()), text=text, sender=sender)
        raw["data"].update(metadata)
        assert self.source.submit(raw) == self.source.submit(raw) == (200, b"ok")
        return wecom_event_id(BINDING, ACCOUNT, GROUP, raw["data"]["server_id"]), raw

    def post(self, event_id):
        return next(post for post in self.state()["group_product_posts"]
                    if event_id in (post["event_id"], post["message_id"]))

    def recheck(self, post, **payload):
        return self.frontend.post(PATH + post["event_id"] + "/recheck", headers=self.csrf,
            json={"expected_revision": post["recheck_revision"], **payload})


def test_persistent_full_connected_explicit_review_keeps_get_read_only(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, raw = evidence.original()
    assert original["text"] == raw["data"]["content"]
    assert original["short_link"] == LINK_15
    assert original["recommendation"]["state"] == "unknown"
    assert evidence.post(original["event_id"]) == original and evidence.reads == []
    assert isinstance(original.get("recheck_revision"), str)
    actions = copy.deepcopy(evidence.case.store.actions())
    response = evidence.recheck(original)
    assert response.status_code == 200, response.text
    checked = response.json
    assert checked == evidence.post(original["event_id"])
    assert checked["recommendation"]["state"] == "recommendable"
    assert checked["first_sale"]["state"] == "no_evidence"
    assert checked["evidence_check"]["read_at"] == evidence.clock()
    assert checked["recommendation"]["coverage"]["observed_at"] == int(evidence.clock())
    assert checked["recheck_revision"] != original["recheck_revision"]
    assert evidence.reads == [{"scope": evidence.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING,
        "group_id": GROUP, "event_id": original["event_id"], "message_id": original["message_id"],
        "merchant_id": original["merchant_id"], "short_link": LINK_15}]
    assert evidence.recheck(original).status_code == 409
    assert len(evidence.reads) == 1
    evidence.start()
    assert evidence.post(original["event_id"]) == checked
    assert len(source.rows("messages")) == len(source.rows("middle_platform_source_outbox")) == 1
    assert source.rows("middle_platform_outbound") == [] and evidence.case.messenger.sends == []
    assert evidence.case.store.actions() == actions


@pytest.mark.parametrize("text", ["1", "１", "一"])
def test_persistent_native_claim_is_not_a_sale_before_recognition(wecom_workbench, tmp_path, text):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, raw = evidence.original()
    claim_id, _ = evidence.submit_native(text, sender="independent-buyer", reply_conversation_id=GROUP,
        quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": text})
    evidence.deliver()
    claim_batch = evidence.detail("batch", source.receipts[-1]["batch_id"])
    assert claim_batch["state"] == "waiting"
    actions = copy.deepcopy(evidence.case.store.actions())
    checked = evidence.recheck(original)
    assert checked.status_code == 200, checked.text
    row = checked.json
    assert row["recommendation"]["state"] == "excluded"
    assert row["first_sale"]["state"] == "claimed"
    claim, = row["first_sale"]["evidence"]
    assert claim["kind"] == "claim" and claim["event_id"] == claim_id
    assert claim["source"] == "wecom_native_quote"
    assert evidence.detail("batch", claim_batch["id"])["state"] == "waiting"
    assert evidence.case.store.actions() == actions
    evidence.start()
    assert evidence.post(original["event_id"]) == row
    assert len(source.rows("messages")) == len(source.rows("middle_platform_source_outbox")) == 2
    assert source.rows("middle_platform_outbound") == [] and evidence.case.messenger.sends == []


def test_older_source_observation_is_unknown_and_records_the_new_read_time(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, _ = evidence.original()
    checked = evidence.recheck(original).json
    evidence.clock.advance(5)
    evidence.proof = {"observed_at": checked["evidence_check"]["observed_at"] - 1}
    response = evidence.recheck(checked)
    assert response.status_code == 200, response.text
    current = response.json
    assert current["recommendation"]["state"] == current["first_sale"]["state"] == "unknown"
    assert current["evidence_check"]["read_at"] == evidence.clock()
    assert current["evidence_check"]["observed_at"] == checked["evidence_check"]["observed_at"]
    assert current["evidence_check"]["error"] == "stale_observation"
    assert current["recheck_revision"] != checked["recheck_revision"]


@pytest.mark.parametrize("gap", ["unavailable", "role-unknown", "unapproved"])
def test_pending_claim_gaps_override_readers_complete_declaration(wecom_workbench, tmp_path, gap):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, raw = evidence.original()
    metadata = {} if gap == "unavailable" else {
        "quote": {"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": "1"}}
    evidence.submit_native("1", sender="independent-buyer" if gap == "unavailable" else gap,
                           reply_conversation_id=GROUP, **metadata)
    evidence.deliver()
    response = evidence.recheck(original)
    assert response.status_code == 200, response.text
    checked = response.json
    assert checked["recommendation"]["state"] == checked["first_sale"]["state"] == "unknown"
    assert checked["recommendation"]["coverage"]["claims_complete"] is False
    assert "accepted_claim_pending" in checked["recommendation"]["reasons"]
    assert evidence.detail("batch", source.receipts[-1]["batch_id"])["state"] == "waiting"
    assert source.rows("middle_platform_outbound") == []


def test_processed_claim_with_unknown_role_keeps_its_local_coverage_gap(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, raw = evidence.original()
    evidence.submit_native("1", sender="role-unknown", reply_conversation_id=GROUP,
        quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": "1"})
    evidence.deliver()
    checked = evidence.recheck(original).json
    assert checked["recommendation"]["state"] == "unknown"
    claim_batch = source.receipts[-1]["batch_id"]
    evidence.clock.advance(evidence.settings.batch_seconds + 1)
    evidence.case.worker()
    assert evidence.detail("batch", claim_batch)["state"] == "processed"
    current = evidence.recheck(evidence.post(original["event_id"])).json
    assert current["recommendation"]["state"] == "unknown"
    assert "accepted_claim_pending" in current["recommendation"]["reasons"]


@pytest.mark.parametrize("failure", ["missing-orders", "timeout", "permission", "type", "key", "foreign-key", "foreign-order"])
def test_failed_review_cannot_preserve_prior_recommendable_state(wecom_workbench, tmp_path, failure):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, _ = evidence.original()
    checked = evidence.recheck(original).json
    evidence.clock.advance(3)
    if failure == "missing-orders":
        evidence.omit_orders = True
    elif failure in ("timeout", "permission", "type", "key"):
        evidence.read_error = {"timeout": TimeoutError(), "permission": PermissionError(),
                               "type": TypeError(), "key": KeyError()}[failure]
    elif failure == "foreign-key":
        evidence.proof = {"key": {**evidence.reads[-1], "merchant_id": "foreign-seller"}}
    else:
        evidence.proof = {"orders": [{"order_id": "foreign-order", "product_id": "another-phone",
            "status": "shipped", "occurred_at": int(evidence.clock())}]}
    response = evidence.recheck(checked)
    assert response.status_code == 200, response.text
    current = response.json
    assert current["recommendation"]["state"] == current["first_sale"]["state"] == "unknown"
    assert current["evidence_check"]["read_at"] == evidence.clock()
    assert current["recheck_revision"] != checked["recheck_revision"]
    assert current["recommendation"]["coverage"]["orders_complete"] is False
    evidence.start()
    assert evidence.post(original["event_id"]) == current
    assert source.rows("middle_platform_outbound") == [] and evidence.case.messenger.sends == []


def test_confirmed_shipment_survives_read_failure_empty_history_and_refund(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, _ = evidence.original()
    shipment = {"order_id": "independent-shipment", "product_id": "phone-evidence", "status": "shipped",
                "occurred_at": int(evidence.clock()) - 3}
    evidence.proof = {"orders": [shipment], "observed_at": int(evidence.clock()) - 2}
    checked = evidence.recheck(original).json
    first = checked["first_sale"]["first"]
    assert checked["first_sale"]["state"] == "confirmed" and first["kind"] == "shipment"
    assert checked["evidence_check"]["observed_at"] < checked["evidence_check"]["read_at"]
    for proof, error in (({}, TimeoutError()), ({}, None),
                         ({"orders": [{**shipment, "status": "refunded"}]}, None)):
        evidence.clock.advance(3)
        evidence.proof, evidence.read_error = proof, error
        response = evidence.recheck(checked)
        assert response.status_code == 200, response.text
        checked = response.json
        assert checked["recommendation"]["state"] == "excluded"
        assert checked["first_sale"]["state"] == "confirmed" and checked["first_sale"]["first"] == first
    evidence.start()
    assert evidence.post(original["event_id"]) == checked


def test_recheck_authorization_csrf_and_server_owned_association(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, _ = evidence.original()
    path = PATH + original["event_id"] + "/recheck"
    payload = {"expected_revision": original["recheck_revision"]}
    assert evidence.frontend_app.test_client().post(path, json=payload).status_code == 401
    assert evidence.frontend.post(path, json=payload).status_code == 403
    assert evidence.frontend.post(path, json=payload, headers={**evidence.csrf, "Origin": "https://foreign.invalid"}).status_code == 403
    for field in ("scope", "group_id", "account_id", "binding_id", "merchant_id", "product_id", "operator"):
        assert evidence.recheck(original, **{field: "forged"}).status_code == 400
    for role, status in (("reply_admin", 403), ("operator", 200)):
        frontend = create_workbench(tmp_path / role, mode="connected", remote_url=ORIGIN,
            remote_username=evidence.settings.operator_id, remote_password_file=evidence.settings.operator_key_file,
            users={role: {"password": PASSWORD, "role": role}}).test_client()
        login = frontend.post("/api/session", json={"username": role, "password": PASSWORD})
        assert login.status_code == 200
        response = frontend.post(path, json=payload, headers={"X-CSRF-Token": login.json["csrf"]})
        assert response.status_code == status, response.text
        assert len(evidence.reads) == (1 if role == "operator" else 0)


def test_revoked_or_reactivated_route_never_accepts_an_old_revision(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, _ = evidence.original()
    path = "/api/workbench/wecom-group-whitelist"
    current = evidence.frontend.get(path).json
    route = current["routes"][0]["route"]

    def select(category):
        saved = evidence.frontend.get(path).json
        response = evidence.frontend.put(path, headers=evidence.csrf, json={
            "expected_version": saved["version"], "route_revision": saved["route_revision"],
            "selections": [{"route": route, "category": category}]})
        assert response.status_code == 200, response.text

    evidence.during_read = lambda: select("off")
    response = evidence.recheck(original)
    assert response.status_code == 200, response.text
    checked = response.json
    assert checked["recommendation"]["state"] == "excluded" and checked["wecom_group_current"] is False
    assert checked["evidence_check"]["error"] == "wecom_group_not_active"
    assert evidence.recheck(original).status_code == 409 and len(evidence.reads) == 1
    evidence.during_read = None
    evidence.clock.advance(2)
    select("production")
    current = evidence.post(original["event_id"])
    assert current["recommendation"]["state"] == "excluded" and current["wecom_group_current"] is False
    assert evidence.recheck(current).status_code == 409 and len(evidence.reads) == 1


def test_seller_needing_review_reads_negative_evidence_without_becoming_recommendable(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, _ = evidence.original(text=ITEM_15.replace("报价3000", "总价3000元"))
    assert original["seller_status"] == "needs_review"
    checked = evidence.recheck(original).json
    assert len(evidence.reads) == 1
    assert checked["recommendation"]["state"] == "unknown" and checked["recommendation"]["product_id"] is None
    evidence.clock.advance(2)
    evidence.proof = {"orders": [{"order_id": "review-negative", "product_id": "phone-evidence",
        "status": "shipped", "occurred_at": int(evidence.clock())}]}
    response = evidence.recheck(checked)
    assert response.status_code == 200, response.text
    checked = response.json
    assert checked["recommendation"]["state"] == "excluded" and checked["recommendation"]["product_id"] is None
    assert checked["first_sale"]["state"] == "confirmed" and "shipment" in checked["recommendation"]["reasons"]
    assert source.rows("middle_platform_outbound") == [] and evidence.backend.executions == []


def test_pending_order_and_its_history_remain_excluded_after_empty_or_failed_reads(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    evidence = EvidenceCase(source, patch, tmp_path)
    original, _ = evidence.original()
    evidence.proof = {"orders": [{"order_id": "pending-order", "product_id": "phone-evidence",
        "status": "pending_shipment", "occurred_at": int(evidence.clock())}]}
    checked = evidence.recheck(original).json
    assert checked["recommendation"]["state"] == "excluded" and checked["first_sale"]["state"] == "no_evidence"
    for error in (None, TimeoutError()):
        evidence.clock.advance(3)
        evidence.proof, evidence.read_error = {}, error
        checked = evidence.recheck(checked).json
        assert checked["recommendation"]["state"] == "excluded"
        assert "pending_shipment" in checked["recommendation"]["reasons"]


def exercise_evidence_browser(evidence, directory):
    evidence.patch.setattr("werkzeug.serving.get_sockaddr", lambda host, port, family: (host, port))
    server = make_server("127.0.0.1", 0, evidence.frontend_app, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}
    selector = os.environ["ORCA_BROWSER_WORKTREE"]
    artifacts = Path(os.environ.get("ORCA_GROUP_PRODUCT_EVIDENCE_DIR", directory / "browser-evidence"))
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

    def verify(post, values, *, absent=()):
        element = f'[data-group-product-post="{post["event_id"]}"]'
        expression = "(() => { const body = document.querySelector(" + json.dumps(element) + ").innerText;"
        expression += "for (const text of " + json.dumps(values, ensure_ascii=False) + ") if (!body.includes(text)) throw new Error('missing: ' + text);"
        expression += "for (const text of " + json.dumps(absent, ensure_ascii=False) + ") if (body.includes(text)) throw new Error('unexpected: ' + text); })()"
        browser("eval", "--expression", expression)

    def review(post, text):
        element = f'[data-action="group-product-recheck"][data-id="{post["event_id"]}"]'
        browser("wait", "--selector", element + ":not([disabled])")
        browser("click", "--element", element)
        browser("wait", "--text", text)

    def show(post):
        browser("reload")
        summary = f'[data-group-product-post="{post["event_id"]}"] > summary'
        browser("wait", "--selector", summary)
        browser("click", "--element", summary)

    try:
        original, _ = evidence.original()
        actions = copy.deepcopy(evidence.case.store.actions())
        evidence.proof = {"observed_at": int(evidence.clock()) - 1}
        page = browser("tab", "create", "--worktree", selector,
                       "--url", origin + "/#business/group-product-posts")["browserPageId"]
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        browser("wait", "--selector", '[data-action="group-product-recheck"]')
        browser("click", "--element", f'[data-group-product-post="{original["event_id"]}"] > summary')
        verify(original, [original["text"], original["short_link"], "尚未读取", "订单历史覆盖：不足"])
        assert evidence.reads == []
        review(original, "核实可推荐")
        verify(original, ["核实可推荐", "我方读取时间", "源观测时间", "synthetic-order-history", "订单历史覆盖：完整"])
        browser("screenshot")
        evidence.clock.advance(2)
        evidence.proof, evidence.omit_orders = {}, True
        review(original, "订单覆盖不足")
        verify(original, ["推荐状态未知", "订单历史覆盖：不足"], absent=["核实可推荐"])
        evidence.clock.advance(2)
        evidence.omit_orders = False
        order = {"order_id": "browser-order", "product_id": "phone-evidence",
                 "status": "pending_shipment", "occurred_at": int(evidence.clock())}
        evidence.proof = {"orders": [order]}
        review(original, "有效待发货订单")
        verify(original, ["排除推荐", "有效待发货订单"], absent=["首台成交已核实"])
        evidence.clock.advance(2)
        evidence.proof = {"orders": [{**order, "status": "shipped", "occurred_at": int(evidence.clock())}]}
        review(original, "首台成交已核实")
        verify(original, ["对应订单已发货", "browser-order", "首台成交已核实"])
        evidence.clock.advance(2)
        evidence.read_error = TimeoutError()
        review(original, "证据来源不可用")
        verify(original, ["排除推荐", "首台成交已核实", "订单历史覆盖：不足"])
        browser("screenshot")
        assert evidence.case.store.actions() == actions
        evidence.read_error, evidence.proof = None, {}
        claimed, raw = evidence.original()
        evidence.submit_native("１", sender="browser-buyer", reply_conversation_id=GROUP,
            quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": "１"})
        evidence.deliver()
        show(claimed)
        reads = len(evidence.reads)
        review(claimed, "已认领")
        verify(claimed, ["已认领", "交易认领", "wecom_native_quote", "排除推荐"], absent=["首台成交已核实", "首台成交 ·"])
        assert len(evidence.reads) == reads + 1
        checked = evidence.post(claimed["event_id"])
        evidence.start()
        show(claimed)
        verify(claimed, ["已认领", "交易认领", "wecom_native_quote"])
        assert len(evidence.reads) == reads + 1 and evidence.post(claimed["event_id"]) == checked
        browser("screenshot")
        assert evidence.source.rows("middle_platform_outbound") == [] and evidence.case.messenger.sends == []
        return {"browser_page_id": page, "origin": origin, "original_id": original["event_id"],
                "claim_id": claimed["event_id"], "reader_calls": len(evidence.reads)}
    finally:
        try:
            if page:
                browser("tab", "close", "--page", page)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            (artifacts / "group-product-browser-log.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.skipif(os.environ.get("ORCA_CONNECTIVITY_GROUP_PRODUCT_BROWSER") != "1", reason="explicit isolated Orca browser acceptance")
def test_actual_connected_browser_rechecks_originals_and_separates_claim_from_shipment(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    receipt = exercise_evidence_browser(EvidenceCase(source, patch, tmp_path), tmp_path)
    artifacts = Path(os.environ.get("ORCA_GROUP_PRODUCT_EVIDENCE_DIR", tmp_path / "browser-evidence"))
    (artifacts / "group-product-browser-receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
