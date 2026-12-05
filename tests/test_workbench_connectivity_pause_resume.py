"""Public connected control decisions and their submission boundaries."""

import urllib.request
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from middle_platform.workbench import create_app as create_workbench
from middle_platform.server import create_app
from tests.test_group_posting_compliance import ACCOUNT, GROUP, NON_TRADE, posting
from tests.test_wecom_test_purchase_quote import quote
from tests.test_wecom_workbench_ingress import _LocalResponse, wecom_workbench
from tests.test_workbench_bridge import BridgeHarness, forbid_network
from tests.test_workbench_connected_api import USERS, login
from tests.test_workbench_group_product_posts import offer
from tests.test_workbench_wecom_group_arrival_push import admit, review as arrival_review, setup
from tests.test_workbench_wecom_group_replies import replies, review
from tests.test_workbench_wecom_group_rules import case, enable, purchase, run


CONTROLS = "/api/workbench/controls"


def set_control(client, csrf, kind, identifier, paused, version=None):
    payload = {"scope_type": kind, "scope_id": identifier, "paused": paused,
               "reason": f"synthetic {kind} {'pause' if paused else 'resume'}"}
    if version is not None:
        payload["expected_version"] = version
    return client.post(CONTROLS, headers=csrf, json=payload)


@pytest.fixture
def connected(tmp_path, monkeypatch):
    trade = BridgeHarness(tmp_path)
    origin = "http://127.0.0.1:19602"
    upstream = trade.application.test_client()

    def loopback(_opener, request, timeout=None):
        assert request.full_url.startswith(origin + "/")
        return _LocalResponse(upstream.open(request.full_url[len(origin):],
            method=request.get_method(), data=request.data, headers=dict(request.header_items())))

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", loopback)
    frontend = create_workbench(tmp_path / "frontend", mode="connected", users=USERS, remote_url=origin,
        remote_username=trade.settings.operator_id, remote_password_file=trade.settings.operator_key_file)
    return trade, frontend


def test_connected_global_resume_does_not_submit_paused_input(connected):
    trade, frontend = connected
    client = frontend.test_client()
    csrf = login(client)
    control = {"scope_type": "global", "scope_id": "all", "paused": True, "reason": "synthetic emergency"}
    path = "/api/workbench/controls"
    assert client.post(path, headers=csrf, json=control).status_code == 200
    trade.clock.advance(1)
    old = trade.ingest()
    trade.clock.advance(31)
    trade.worker()
    assert trade.messenger.sends == []

    assert client.post(path, headers=csrf, json={**control, "paused": False}).status_code == 200
    trade.worker()
    assert trade.messenger.sends == []
    assert trade.store.get("batch", old["batch_id"])["events"]

    trade.clock.advance(1)
    trade.ingest()
    trade.clock.advance(31)
    trade.worker()
    sent, = trade.messenger.sends
    assert sent[0]["conversation_id"] == "g1"


def test_connected_nested_controls_keep_parent_blockers_and_versions(connected):
    trade, frontend = connected
    admin, operator = frontend.test_client(), frontend.test_client()
    csrf, operator_csrf = login(admin), login(operator, "operator")
    trade.ingest()
    trade.clock.advance(31)
    trade.worker()
    state = admin.get("/api/state").json
    demand, = state["demands"]
    matter = f"/api/matters/demand/{demand['id']}/decisions"
    assert set_control(operator, operator_csrf, "global", "all", True).status_code == 403
    assert set_control(admin, {}, "global", "all", True).status_code == 403
    assert set_control(admin, csrf, "group", "missing", True).status_code == 400
    for kind, identifier in [("global", "all"), ("account", "original-account"), ("group", "g1")]:
        paused = set_control(admin, csrf, kind, identifier, True, 0)
        assert paused.status_code == 200, paused.text
        assert paused.json["_version"] == 1
    hold = operator.post(matter, headers=operator_csrf, json={"expected_version": demand["_version"],
        "decision": "pause", "reason": "synthetic matter review"})
    assert hold.status_code == 200, hold.text
    held, = operator.get("/api/state").json["demands"]
    assert {row["scope_type"] for row in held["blocked_by"]} == {"global", "account", "group", "item"}
    assert any(row["reason"] == "synthetic matter review" for row in held["blocked_by"])
    restored = operator.post(matter, headers=operator_csrf, json={"expected_version": held["_version"],
        "decision": "resume", "reason": "synthetic matter ready"})
    assert restored.status_code == 200, restored.text
    assert set_control(admin, csrf, "group", "g1", False, 0).status_code == 409
    trade.clock.advance(1)
    group = set_control(admin, csrf, "group", "g1", False, 1)
    assert group.status_code == 200, group.text
    assert {row["scope_type"] for row in group.json["blocked_by"]} == {"global", "account"}
    trade.clock.advance(1)
    repeated = set_control(admin, csrf, "group", "g1", False, 2)
    assert repeated.json == group.json
    account = set_control(admin, csrf, "account", "original-account", False, 1)
    assert {row["scope_type"] for row in account.json["blocked_by"]} == {"global"}
    version = state["policies"]["version"]
    for enabled in (False, True):
        policy = admin.post("/api/workbench/policies", headers=csrf, json={"expected_version": version,
            "values": {"automation_enabled": enabled}, "reason": "synthetic enable does not clear global stop"})
        assert policy.status_code == 200, policy.text
        version = policy.json["version"]
        readback, = admin.get("/api/state").json["demands"]
        assert readback["effective_paused"]
    assert set_control(admin, csrf, "global", "all", False, 1).json["blocked_by"] == []
    released, = admin.get("/api/state").json["demands"]
    assert not released["effective_paused"]
    restarted = create_app(trade.settings, service=trade.service, notifications=trade.notifications)
    manager = restarted.extensions["workbench_bridge"]
    assert manager.management.get("control", "group:g1")["automation_after"] == group.json["automation_after"]


def test_connected_pause_and_resume_serialize_with_message_submission(connected, monkeypatch):
    trade, frontend = connected
    client = frontend.test_client()
    csrf = login(client)
    entered, release, posting = Event(), Event(), Event()
    send = trade.messenger.send

    def submit(payload, key):
        entered.set()
        assert release.wait(5)
        return send(payload, key)

    def pause():
        posting.set()
        return set_control(client, csrf, "global", "all", True, 0)

    monkeypatch.setattr(trade.messenger, "send", submit)
    trade.ingest()
    trade.clock.advance(31)
    with ThreadPoolExecutor(max_workers=2) as workers:
        dispatch = workers.submit(trade.worker)
        try:
            assert entered.wait(5)
            change = workers.submit(pause)
            assert posting.wait(5)
            assert not change.done()
        finally:
            release.set()
        dispatch.result(timeout=5)
        assert change.result(timeout=5).status_code == 200
    submitted, = trade.messenger.sends
    assert set_control(client, csrf, "global", "all", False, 1).status_code == 200
    trade.worker()
    assert trade.messenger.sends == [submitted]


def test_connected_account_cutoff_does_not_cross_accounts_sharing_a_group(connected):
    trade, frontend = connected
    client = frontend.test_client()
    csrf = login(client)
    trade.ingest(account="account-one")
    assert set_control(client, csrf, "account", "account-one", True, 0).status_code == 200
    trade.clock.advance(1)
    trade.ingest(account="account-two")
    trade.clock.advance(31)
    trade.worker()
    allowed, = trade.messenger.sends
    state = client.get("/api/state").json
    group, = state["directory"]["groups"]
    assert group["account_blockers"]["account-one"][0]["scope_id"] == "account-one"
    assert group["account_blockers"]["account-two"] == []

    assert set_control(client, csrf, "account", "account-one", False, 1).status_code == 200
    trade.worker()
    assert trade.messenger.sends == [allowed]
    trade.clock.advance(1)
    trade.ingest(account="account-one")
    trade.clock.advance(31)
    trade.worker()
    assert len(trade.messenger.sends) == 2


def test_account_pause_uses_the_posting_event_account_in_a_shared_group(posting):
    other_account = "second-posting-account"
    posting.start()
    observed = posting.event(account=other_account)
    assert posting.ingest(observed)["status"] == "accepted"
    paused = posting.event()
    assert posting.ingest(paused)["status"] == "accepted"
    posting.pause(True, "account", ACCOUNT)
    posting.run()
    assert posting.state()["posting_compliance"]["records"] == posting.classified == posting.messenger.sends == []

    posting.pause(False, "account", ACCOUNT)
    posting.run()
    old_record, = posting.state()["posting_compliance"]["records"]
    assert old_record["event_id"] == paused["event_id"]
    assert posting.messenger.sends == []

    posting.pause(True, "account", other_account)
    posting.clock.advance(1)
    fresh = posting.event()
    assert posting.ingest(fresh)["status"] == "accepted"
    posting.run()
    assert posting.classified == [NON_TRADE, NON_TRADE]
    assert {record["event_id"] for record in posting.state()["posting_compliance"]["records"]} == {paused["event_id"], fresh["event_id"]}
    (payload, action_key), = posting.messenger.sends
    assert (payload["source_event_id"], payload["group_id"]) == (fresh["event_id"], GROUP)
    assert posting.ingest(fresh)["status"] == "duplicate"
    posting.run()
    assert posting.messenger.sends == [(payload, action_key)]


def test_connected_group_resume_does_not_replay_backend_writes(connected, monkeypatch):
    trade, frontend = connected
    client = frontend.test_client()
    csrf = login(client)
    original_query = trade.backend.query_goods
    original_execute = trade.backend.execute

    def query_with_sale_permission(viewer_id, filters, *, seller_id="", group_id=""):
        snapshot = original_query(viewer_id, filters, seller_id=seller_id, group_id=group_id)
        versions = {item["id"]: item["version"] for item in snapshot["products"]}
        snapshot["sale_permission"] = {
            "scope": trade.store.scope, "viewer_id": viewer_id, "merchant_id": seller_id,
            "seller_id": seller_id, "group_id": group_id, "operation": "mark_sold",
            "allowed": True, "current": True, "product_ids": list(versions),
            "expected_versions": versions, "source": dict(snapshot["query_evidence"]["source"]),
        }
        return snapshot

    def execute_with_sale_receipt(operation, payload, action_key):
        assert operation == payload["operation"] == "mark_sold"
        original_execute(operation, payload, action_key)
        source = payload["sale_evidence"]["inventory"]["query_receipt"]["source"]
        return {
            "state": "confirmed", "operation": operation, "action_key": action_key,
            "scope": payload["scope"], "merchant_id": payload["merchant_id"], "group_id": payload["group_id"],
            "product_ids": list(payload["product_ids"]), "sale_quantity": payload["sale_quantity"],
            "all_sold": payload["all_sold"], "expected_versions": dict(payload["expected_versions"]),
            "source": {**source, "observed_at": trade.clock()}, "permission_checked": True,
            "effect_verified": True, "receipt_id": "synthetic-pause-sale-effect",
            "attempt": sum(item[2] == action_key for item in trade.backend.executions),
        }

    monkeypatch.setattr(trade.backend, "query_goods", query_with_sale_permission)
    monkeypatch.setattr(trade.backend, "execute", execute_with_sale_receipt)
    trade.recognizer.plans["listed"] = [{"intent": "sell", "filters": {"model": "iPhone 14"}, "product_ids": ["p1"]}]
    trade.recognizer.plans["reported sale"] = [{"intent": "sold", "product_ids": ["p1"], "sale_quantity": 1}]
    trade.ingest(sender="seller", text="listed")
    trade.clock.advance(31)
    trade.worker()
    assert trade.store.list("publication")[0]["state"] == "linked"
    with monkeypatch.context() as patch:
        patch.setattr(trade.service, "_dispatch", lambda: None)
        trade.ingest(sender="seller", text="reported sale")
        trade.clock.advance(31)
        trade.worker()
    initial, = [row for row in trade.store.actions(("queued",)) if row["kind"] == "backend"]
    assert set_control(client, csrf, "group", "g1", True, 0).status_code == 200
    trade.clock.advance(1)
    trade.ingest(sender="seller", text="reported sale")
    trade.clock.advance(31)
    trade.worker()
    assert trade.backend.executions == []

    assert set_control(client, csrf, "group", "g1", False, 1).status_code == 200
    trade.worker()
    assert trade.backend.executions == []
    assert trade.store.action(initial["action_key"])["state"] == "cancelled"
    trade.clock.advance(1)
    trade.ingest(sender="seller", text="reported sale")
    trade.clock.advance(31)
    trade.worker()
    operation, payload, key = trade.backend.executions[0]
    assert len(trade.backend.executions) == 1
    assert operation == "mark_sold" and payload["sale_quantity"] == 1 and key != initial["action_key"]
    completed = trade.store.action(key)
    assert completed["state"] == "confirmed" and completed["attempts"] == 1
    assert completed["outcome"]["association_verified"] is True
    assert trade.backend.products[0]["quantity"] == 2
    assert trade.backend.products[0]["version"] == 2


def test_connected_item_resume_holds_queued_message_but_not_a_new_purchase(connected, monkeypatch):
    trade, frontend = connected
    client = frontend.test_client()
    csrf = login(client, "operator")
    with monkeypatch.context() as patch:
        patch.setattr(trade.service, "_dispatch", lambda: None)
        trade.ingest()
        trade.clock.advance(31)
        trade.worker()
    initial, = [row for row in trade.store.actions(("queued",)) if row["kind"] == "message"]
    demand, = client.get("/api/state").json["demands"]
    path = f"/api/matters/demand/{demand['id']}/decisions"
    for decision in ("pause", "resume"):
        trade.clock.advance(1)
        result = client.post(path, headers=csrf, json={"decision": decision, "expected_version": demand["_version"],
            "reason": f"synthetic item {decision}"})
        assert result.status_code == 200, result.text
        demand = result.json
        trade.worker()
        assert trade.messenger.sends == []
    assert trade.store.action(initial["action_key"])["state"] == "cancelled"
    trade.clock.advance(1)
    fresh = trade.ingest()
    trade.clock.advance(31)
    trade.worker()
    payload, key = trade.messenger.sends[0]
    assert len(trade.messenger.sends) == 1
    assert payload["batch_id"] == fresh["batch_id"] and key != initial["action_key"]


@pytest.mark.parametrize("reserved_state", ["unknown", "executing", "submitted", "confirmed"])
def test_connected_resume_keeps_reserved_message_key_and_uses_original_inspect(connected, monkeypatch, reserved_state):
    trade, frontend = connected
    client = frontend.test_client()
    csrf = login(client)
    inspected = []
    monkeypatch.setattr(trade.messenger, "inspect", lambda action: inspected.append(action["action_key"]) or {"state": "unknown"})
    trade.messenger.outcome = {"state": reserved_state, "receiver_visible": False}
    trade.ingest()
    trade.clock.advance(31)
    if reserved_state == "executing":
        submit = trade.messenger.send

        def interrupted(payload, key):
            submit(payload, key)
            raise KeyboardInterrupt

        monkeypatch.setattr(trade.messenger, "send", interrupted)
        with pytest.raises(KeyboardInterrupt):
            trade.client.post("/internal/run", json={}, headers=trade.token("internal"))
    else:
        trade.worker()
    original, = [row for row in trade.store.actions() if row["kind"] == "message"]
    assert original["state"] == reserved_state
    assert set_control(client, csrf, "global", "all", True, 0).status_code == 200
    trade.clock.advance(1)
    assert set_control(client, csrf, "global", "all", False, 1).status_code == 200
    trade.worker()
    remaining, = [row for row in trade.store.actions() if row["kind"] == "message"]
    assert remaining == original and len(trade.messenger.sends) == 1
    assert inspected == ([original["action_key"]] if reserved_state in {"unknown", "submitted"} else [])


def test_native_resume_only_submits_new_purchase_and_can_quote_an_old_offer(replies):
    native = replies
    original = offer(native)
    native.ingest(original)
    run(native, 31)
    enable(native)
    old = purchase(native, "求购暂停前的合成手机")
    run(native, 31)
    native.pause(True)
    native.clock.advance(1)
    during = purchase(native, "求购暂停期间的合成手机")
    run(native, 31)
    native.pause(False)
    run(native, 300)
    assert native.channel.calls == []
    assert review(native, old)["actions"][0]["status"] == "not_sent"
    assert review(native, during)["actions"][0]["status"] == "not_sent"
    fresh = purchase(native, "求购恢复后的合成手机")
    run(native, 300)
    submission, = native.channel.calls
    assert submission["quote"]["event_id"] == original["event_id"]
    assert review(native, fresh)["actions"][0]["status"] == "submitted"


def test_native_arrival_after_resume_can_use_a_purchase_from_before_pause(replies):
    native = replies
    old, = setup(native)
    native.pause(True)
    run(native, 1)
    native.pause(False)
    run(native)
    assert native.channel.calls == []
    arrived = admit(native, advance=10)
    submission, = native.channel.calls
    assert submission["quote"]["event_id"] == arrived["event_id"]
    assert submission["mention_member_ids"] == [old["sender_id"]]


def test_native_arrival_waiting_for_work_window_cannot_cross_resume(replies):
    native = replies
    old, = setup(native, 0, 30)
    admit(native, advance=10)
    waiting = arrival_review(native, old)
    assert waiting["status"] == "waiting"
    native.pause(True)
    native.clock.advance(1)
    native.pause(False)
    native.clock.now = waiting["due_at"]
    run(native)
    assert native.channel.calls == []
    result = arrival_review(native, old)
    assert result["actions"] and result["actions"][0]["reason"] == "runtime_trigger_not_current", result


def test_restricted_sample_does_not_call_quote_endpoint_until_a_new_purchase(quote):
    quote.write_inventory()
    old = quote.buy(message="820001")
    quote.run(31)
    payload = {"scope_type": "global", "scope_id": "all", "paused": True, "reason": "synthetic sample pause"}
    assert quote.trade.post("/controls", payload).status_code == 200
    quote.run(1)
    during = quote.buy(message="820002")
    quote.run(31)
    assert quote.trade.post("/controls", {**payload, "paused": False}).status_code == 200
    quote.run(269)
    assert quote.requests == quote.commands == []
    assert quote.review(old)["test_quote_reply"]["reason"] == "runtime_trigger_not_current"
    assert quote.review(during)["test_quote_reply"]["reason"] == "runtime_trigger_not_current"
    fresh = quote.buy(message="820003")
    quote.run(300)
    request, = quote.requests
    assert request["source_event_id"] == fresh
    assert quote.review(fresh)["test_quote_reply"]["status"] == "submitted"
