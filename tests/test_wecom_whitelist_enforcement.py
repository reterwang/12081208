"""Offline intake and side-effect boundaries of the WeCom group whitelist."""
from dataclasses import replace
import sqlite3

import pytest

from middle_platform.business import TradeService
from middle_platform.server import create_app
from middle_platform.store import TradeStore
from middle_platform.workbench_group_send import GroupRoute, GroupSendService, OfflineGroupChannel, RosterMember
from tests.test_group_posting_compliance import forbid_network
from tests.test_trade_business import product
from tests.test_trade_group_patrol import BUYER, GROUP, ROUTE, SELLER, STAFF, PatrolHarness
from tests.test_workbench_group_send import request_for


OTHER_BINDING = {**ROUTE, "binding_id": "other-binding"}
OTHER_GROUP = {**ROUTE, "account_id": "other-receiver", "binding_id": "other-group-binding", "group_id": "R:other-group"}
MANUAL_PATH = "/api/workbench/bridge/group-sends"
IGNORED = "wecom_group_not_active"


def test_catalog_validation_probe_does_not_require_store_initialization():
    from types import SimpleNamespace
    from middle_platform.wecom_group_whitelist import WeComGroupWhitelist, route_key

    probe = object.__new__(WeComGroupWhitelist)
    probe.mode = "test"
    probe.reader = lambda: [{"route": ROUTE, "name": "合成群"}]
    probe.store = SimpleNamespace(scope=ROUTE["scope"])
    assert probe._catalog()[route_key(ROUTE)]["route"] == ROUTE


class WhitelistHarness(PatrolHarness):
    def __init__(self, directory, *, mode="production"):
        self.mode = mode
        self.routes = [{"route": route, "name": name} for route, name in
                       ((ROUTE, "合成巡查群"), (OTHER_GROUP, "另一合成群"))]
        self.tokens = {role: f"synthetic-whitelist-{role}" * 3 for role in ("api", "internal", "operator")}
        self.credentials = {}
        for role, token in self.tokens.items():
            path = directory / f"{role}.key"
            path.write_text(token, encoding="utf-8")
            self.credentials[f"{role}_key_file"] = str(path)
        self.classified = []
        super().__init__(directory)

    def restart(self):
        self.settings = replace(self.settings, wecom_group_mode=self.mode, send_enabled=True,
                                reply_planning_enabled=True, **self.credentials)
        self.store = TradeStore(self.path, self.settings.scope, clock=self.clock)
        self.trade = TradeService(self.store, self.backend, self.messenger, self.recognizer, self.settings,
            clock=self.clock, posting_classifier=self.record_classification, posting_roster_reader=self.roster,
            posting_product_reader=self.product, posting_outbound=self.channel, group_route_reader=lambda: self.routes)
        application = create_app(self.settings, service=self.trade)
        application.config.update(TESTING=True)
        self.client = application.test_client()
        self.bridge = application.extensions["workbench_bridge"]

    def record_classification(self, text):
        self.classified.append(text)
        return self.classify(text)

    def select(self, category, *, other_group="off", outbound=False, intake=True, other_outbound=False,
               demand_reply=False, sale_announcement=False):
        whitelist = self.trade.group_whitelist
        before = whitelist.snapshot()
        saved = whitelist.save({"expected_version": before["version"], "route_revision": before["route_revision"],
            "selections": [{"route": ROUTE, "category": category, "intake": intake, "outbound": outbound,
                            "demand_reply": demand_reply, "sale_announcement": sale_announcement},
                           {"route": OTHER_GROUP, "category": other_group, "outbound": other_outbound}]}, "admin")
        self.clock.advance(1)
        return saved

    def intake(self, event):
        response = self.client.post("/api/events", headers={"Authorization": "Bearer " + self.tokens["api"]}, json=event)
        assert response.status_code == 202, response.text
        return response.json

    def confirm(self, *employees):
        roster = self.trade.posting.roster
        snapshot = roster.snapshot(GROUP)
        assert snapshot["available"] is True
        roster.confirm({"route": snapshot["route"], "roster_revision": snapshot["roster_revision"],
            "expected_version": snapshot["version"], "employee_ids": list(employees)}, "admin")
        self.clock.advance(1)

    def approve_buyer(self):
        self.backend.approved.add(BUYER)

    def legacy(self, text, **coordinates):
        self.approve_buyer()
        self.recognizer.plans[text] = [{"intent": "clarify", "text": "请确认具体机型。"}]
        return self.event(text, sender=BUYER, **coordinates)


def test_intake_requires_exact_active_route_and_denied_replay_stays_denied(tmp_path):
    harness = WhitelistHarness(tmp_path)
    denied = harness.legacy("刚开始时尚未授权")
    assert harness.intake(denied)["ignored"] == IGNORED
    receipt = harness.store.event_record(denied["event_id"])
    assert set(receipt["payload"]) == {"ignored_digest"}
    harness.select("production")
    harness.confirm(STAFF)
    assert harness.intake(denied)["status"] == "duplicate"
    changed = {**denied, "content": {**denied["content"], "text": "同一事件的新内容"}}
    response = harness.client.post("/api/events", headers={"Authorization": "Bearer " + harness.tokens["api"]}, json=changed)
    assert response.status_code == 409
    for event in (harness.event(binding_id=OTHER_BINDING["binding_id"]), harness.event(account_id="wrong-receiver"),
                  harness.event(group_id=OTHER_GROUP["group_id"]), {**harness.event(), "conversation_id": "R:mismatch"}):
        assert harness.intake(event)["ignored"] == IGNORED
    harness.run()
    assert harness.store.list("batch") == harness.store.actions() == []
    assert harness.classified == harness.recognizer.calls == harness.channel.calls == harness.messenger.sends == []

    fresh = harness.legacy("获准之后收到的新消息")
    assert harness.intake(fresh)["batch_id"]
    harness.run()
    assert [[item["message_id"] for item in messages] for messages, _context in harness.recognizer.calls] == [[fresh["event_id"]]]


def test_trusted_group_catalog_is_read_before_sqlite_write_transaction(tmp_path):
    harness = WhitelistHarness(tmp_path)
    harness.select("production")
    connection = harness.store.connect()
    try:
        connection.execute("CREATE TABLE catalog_lock_probe (value INTEGER NOT NULL)")
        connection.commit()
    finally:
        connection.close()

    attempts = []

    def read_catalog():
        connection = harness.store.connect()
        connection.execute("PRAGMA busy_timeout=100")
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT INTO catalog_lock_probe VALUES (1)")
            connection.rollback()
            attempts.append(True)
        except sqlite3.OperationalError:
            attempts.append(False)
            connection.rollback()
        finally:
            connection.close()
        return harness.routes

    harness.trade.group_whitelist.reader = read_catalog
    event = harness.legacy("目录读取不应占用工作台写锁")
    receipt = harness.intake(event)

    assert receipt["batch_id"]
    assert attempts and all(attempts)


def test_workbench_state_reads_trusted_catalog_before_sqlite_write_transaction(tmp_path):
    harness = WhitelistHarness(tmp_path)
    harness.select("production")
    connection = harness.store.connect()
    try:
        connection.execute("CREATE TABLE catalog_state_lock_probe (value INTEGER NOT NULL)")
        connection.commit()
    finally:
        connection.close()

    attempts = []

    def read_catalog():
        connection = harness.store.connect()
        connection.execute("PRAGMA busy_timeout=100")
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT INTO catalog_state_lock_probe VALUES (1)")
            connection.rollback()
            attempts.append(True)
        except sqlite3.OperationalError:
            attempts.append(False)
            connection.rollback()
        finally:
            connection.close()
        return harness.routes

    harness.trade.group_whitelist.reader = read_catalog
    state = harness.trade.state()

    assert state["scope"] == harness.settings.scope
    assert attempts and all(attempts)


@pytest.mark.parametrize("routes", [(ROUTE,), (ROUTE, OTHER_GROUP)])
def test_native_post_list_reads_members_once_outside_writer_and_refreshes_per_view(tmp_path, routes):
    harness = WhitelistHarness(tmp_path)
    harness.backend.approved.add(SELLER)
    for entry in harness.routes:
        entry.update(binding_revision="binding-v1", identity_revision="identity-v1")
    reads = []

    def read_members(route):
        connection = harness.store.connect()
        try:
            connection.execute("PRAGMA busy_timeout=10")
            connection.execute("BEGIN IMMEDIATE")
            reads.append(route)
        except sqlite3.OperationalError:
            reads.append("writer held")
        finally:
            connection.close()
        return {"route": route, "binding_revision": "binding-v1", "identity_revision": "identity-v1",
                "members": [{**member, "joined_at": 1} for member in harness.roster(route)["members"]]}

    service = harness.trade = TradeService(harness.store, harness.backend, harness.messenger, harness.recognizer,
        harness.settings, clock=harness.clock, group_route_reader=lambda: harness.routes,
        posting_roster_reader=read_members, native_groups=True)
    harness.select("production", other_group="production" if OTHER_GROUP in routes else "off")
    for route in routes:
        epoch = service.group_whitelist.epoch(route)
        for index in range(3):
            event = harness.event(**route, wecom_onboarding_epoch=epoch["id"])
            assert service.ingest(event).get("batch_id")
            harness.store.put(service.group_product_posts.kind, event["event_id"], {
                **event, "merchant_id": "business-" + SELLER, "slot_index": index})
    reads.clear()
    posts = service.state()["group_product_posts"]
    assert len(reads) == len(routes) and all(route in reads for route in routes)
    assert len(posts) == 3 * len(routes)
    assert all(post["wecom_group_current"] == (post["group_id"] == GROUP) for post in posts)
    del harness.members[SELLER]
    reads.clear()
    posts = service.state()["group_product_posts"]
    assert len(reads) == len(routes) and all(route in reads for route in routes)
    assert all(not post["wecom_group_current"] and post["recommendation"]["state"] == "excluded" for post in posts)
    service.native_started_at = harness.clock()
    reads.clear()
    assert not any(post["wecom_group_current"] for post in service.group_product_posts.list())
    assert not reads


def test_first_reply_start_reads_trusted_catalog_before_sqlite_write_transaction(tmp_path):
    harness = WhitelistHarness(tmp_path)
    harness.select("production")
    event_id = "purchase-for-lock-probe"
    harness.store.put(harness.trade.group_rules.decision_kind, event_id, {
        **ROUTE,
        "state": "matched",
        "first_reply_gate": {"in_window": False, "activation_id": None, "enabled": False, "offline": False},
    }, expected_version=0)
    connection = harness.store.connect()
    try:
        connection.execute("CREATE TABLE catalog_reply_lock_probe (value INTEGER NOT NULL)")
        connection.commit()
    finally:
        connection.close()

    attempts = []

    def read_catalog():
        connection = harness.store.connect()
        connection.execute("PRAGMA busy_timeout=100")
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT INTO catalog_reply_lock_probe VALUES (1)")
            connection.rollback()
            attempts.append(True)
        except sqlite3.OperationalError:
            attempts.append(False)
            connection.rollback()
        finally:
            connection.close()
        return harness.routes

    harness.trade.group_whitelist.reader = read_catalog
    harness.trade.group_replies._start(event_id)

    assert harness.store.get(harness.trade.group_replies.kind, event_id)
    assert attempts and all(attempts)


def test_intake_toggle_blocks_ingress_and_retires_waiting_batches_without_affecting_other_groups(tmp_path):
    harness = WhitelistHarness(tmp_path)
    switches = {"other_group": "production", "sale_announcement": True, "demand_reply": True}
    harness.select("production", **switches)
    whitelist = harness.trade.group_whitelist
    other = whitelist.epoch(OTHER_GROUP)
    old = harness.legacy("收件关闭前等待处理")
    before = harness.intake(old)
    activation = harness.trade.sale_configuration.effective(ROUTE)
    harness.select("production", intake=False, **switches)
    denied = harness.legacy("收件关闭时原文不落库")
    assert harness.intake(denied)["ignored"] == IGNORED
    assert set(harness.store.event_record(denied["event_id"])["payload"]) == {"ignored_digest"}
    assert whitelist.demand_reply_enabled_at(ROUTE) is None
    assert not harness.trade.sale_configuration.effective(ROUTE)["enabled"]
    assert not harness.trade.wecom_source_current(old)
    harness.select("production", **switches)
    assert whitelist.epoch(OTHER_GROUP) == other and whitelist.epoch(ROUTE)["id"] != before["wecom_epoch"]
    assert harness.trade.sale_configuration.effective(ROUTE)["activation_id"] != activation["activation_id"]
    assert not whitelist.demand_reply_current(ROUTE, old["occurred_at"])
    assert harness.intake(denied)["status"] == "duplicate"
    late = {**harness.legacy("从停收期间延迟到达"), "occurred_at": denied["occurred_at"]}
    assert harness.intake(late)["ignored"] == IGNORED
    fresh = harness.legacy("重新收件后可以识别")
    assert harness.intake(fresh)["batch_id"]
    harness.run()
    assert [[item["message_id"] for item in messages] for messages, _ in harness.recognizer.calls] == [[fresh["event_id"]]]
    assert not harness.messenger.sends


def test_demand_only_sends_new_purchases_not_clarifications_or_old_queued_replies(tmp_path):
    harness = WhitelistHarness(tmp_path)
    harness.select("production", demand_reply=True)
    harness.approve_buyer()
    harness.backend.permissions["business-" + BUYER] = {GROUP}

    def buy(model, mention=True):
        text = ("@侠客联盟-AI小助手 " if mention else "") + "求购一台 " + model
        harness.recognizer.plans[text] = [{"intent": "buy", "filters": {"model": model}, "quantity": 1}]
        assert harness.intake(harness.event(text, sender=BUYER))["batch_id"]

    buy("iPhone 14")
    harness.clock.advance(harness.settings.batch_seconds + 1)
    assert harness.intake(harness.legacy("另一个需要澄清的问题"))["batch_id"]
    harness.trade.run({})
    queued, = [action for action in harness.store.actions() if action["kind"] == "message"]
    assert queued["state"] == "queued" and queued["payload"]["entries"]
    harness.select("production", sale_announcement=True)
    harness.select("production", demand_reply=True)
    harness.restart()
    harness.run()
    assert not harness.messenger.sends and harness.store.action(queued["action_key"])["state"] == "cancelled"
    buy("iPhone 13", mention=False)
    harness.run()
    assert not harness.messenger.sends
    buy("iPhone 15")
    harness.run()
    (reply, _), = harness.messenger.sends
    assert reply["entries"] and reply["conversation_id"] == GROUP


def test_automatic_switches_do_not_authorize_posting_corrections(tmp_path):
    harness = WhitelistHarness(tmp_path)
    harness.select("production", demand_reply=True, sale_announcement=True)
    harness.confirm(STAFF)
    post = harness.event(sender=SELLER)
    assert harness.intake(post)["batch_id"]
    harness.run()
    assert harness.records()[post["event_id"]]["state"] == "violation"
    assert not harness.channel.calls and not harness.messenger.sends


def test_outbound_callback_on_another_binding_never_closes_or_pauses_current_batch(tmp_path):
    harness = WhitelistHarness(tmp_path)
    harness.select("production")
    harness.approve_buyer()
    first = harness.event("第一段回复内容", sender=BUYER)
    batch_id = harness.intake(first)["batch_id"]
    harness.clock.advance(0.25)
    outbound = {**harness.event("另一个绑定的人工出站", binding_id=OTHER_BINDING["binding_id"]), "direction": "out"}
    assert harness.intake(outbound)["ignored"] == IGNORED
    assert harness.store.list("outbound_observation") == []
    assert not harness.store.get("batch", batch_id).get("closed_by_outbound")
    second = harness.event("仍属于原批次的补充", sender=BUYER)
    assert harness.intake(second)["batch_id"] == batch_id
    harness.run()
    ready = harness.store.get("batch", batch_id)
    assert ready["state"] == "processed" and not ready.get("human_paused")
    assert [[item["message_id"] for item in messages] for messages, _context in harness.recognizer.calls] == [
        [first["event_id"], second["event_id"]]]


@pytest.mark.parametrize("mode,category", [("test", "production"), ("production", "test")])
def test_exact_selected_route_accepts_both_categories_but_source_submission_depends_on_runtime(tmp_path, mode, category):
    harness = WhitelistHarness(tmp_path, mode=mode)
    harness.select(category, demand_reply=True)
    event = harness.legacy("按实际接收账号和绑定收件")
    assert harness.intake(event)["batch_id"]
    assert harness.trade.group_whitelist.category(ROUTE) == category
    assert harness.trade.wecom_source_current(event)
    assert harness.trade.wecom_source_current(event, sending=True) is (mode == "production")
    assert not harness.messenger.sends and not harness.channel.calls


@pytest.mark.parametrize("mode", ["test", "production"])
def test_submission_mode_is_enforced_independently_for_native_legacy_and_manual(tmp_path, mode):
    harness = WhitelistHarness(tmp_path, mode=mode)
    harness.select(mode, other_group="test" if mode == "production" else "production",
                   outbound=(mode == "production"))
    assert harness.intake(harness.event(group_id=OTHER_GROUP["group_id"]))["ignored"] == IGNORED
    harness.confirm(STAFF)
    post = harness.event(sender=SELLER)
    assert harness.intake(post)["batch_id"]
    assert harness.intake(harness.legacy("需要回复的合成消息"))["batch_id"]
    harness.run()
    assert harness.records()[post["event_id"]]["state"] == "violation"
    assert len(harness.recognizer.calls) == 1
    if mode == "production":
        native, = harness.channel.calls
        assert native["route"] == ROUTE and native["quote"]["event_id"] == post["event_id"]
        (legacy, _key), = harness.messenger.sends
        assert {field: legacy[field] for field in ROUTE} == ROUTE
        assert legacy["conversation_id"] == GROUP
    else:
        assert harness.channel.calls == harness.messenger.sends == []

    operator = harness.settings.operator_id
    operator_headers = {"X-CSRF-Token": harness.client.post("/api/session", json={"username": operator,
        "password": harness.tokens["operator"]}).json["csrf"]}
    channel = OfflineGroupChannel([GroupRoute(**coordinates, name="替身名录", operators=frozenset({operator}),
        members=(RosterMember("merchant", "native-id", "合成商户"),)) for coordinates in (ROUTE, OTHER_BINDING, OTHER_GROUP)])
    harness.bridge.group_sends = GroupSendService(harness.bridge.management, ROUTE["scope"], channel)
    targets = harness.client.get(MANUAL_PATH).json["targets"]
    assert [{field: target[field] for field in ROUTE} for target in targets] == ([ROUTE] if mode == "production" else [])
    assert harness.client.post(MANUAL_PATH, headers=operator_headers, json=request_for(OTHER_BINDING)).status_code == 403
    assert harness.client.post(MANUAL_PATH, headers=operator_headers, json=request_for(OTHER_GROUP)).status_code == 403
    assert channel.calls == []
    command = request_for(ROUTE)
    outcome = harness.client.post(MANUAL_PATH, headers=operator_headers, json=command)
    if mode == "production":
        assert outcome.status_code == 200, outcome.text
        assert harness.client.post(MANUAL_PATH, headers=operator_headers, json=command).json == outcome.json
        assert len(channel.calls) == 1
    else:
        assert outcome.status_code == 403, outcome.text
        assert channel.calls == []


def test_reenable_does_not_revive_old_waiting_batches_or_queued_sends(tmp_path):
    harness = WhitelistHarness(tmp_path)
    harness.select("production", outbound=True)
    harness.confirm(STAFF)
    old_source = harness.legacy("要回复，但等待后续补充")
    assert harness.intake(old_source)["batch_id"]
    harness.clock.advance(harness.settings.batch_seconds + 1)
    waiting = harness.event("旧版本授权下尚未处理的补充", sender=BUYER)
    waiting_batch = harness.intake(waiting)["batch_id"]
    harness.trade.run({})
    legacy, = [action for action in harness.store.actions() if action["kind"] == "message"]
    assert legacy["state"] == "queued" and harness.messenger.sends == []
    assert harness.store.get("batch", waiting_batch)["state"] == "waiting"
    stale_post = harness.event(sender=SELLER)
    assert harness.intake(stale_post)["batch_id"]
    assert harness.store.action("posting-check:" + stale_post["event_id"])["state"] == "queued"

    harness.select("off")
    harness.select("production", outbound=True)
    harness.restart()
    harness.run()
    assert harness.channel.calls == harness.messenger.sends == []
    assert stale_post["event_id"] not in harness.records()
    assert [[item["message_id"] for item in messages] for messages, _context in harness.recognizer.calls] == [
        [old_source["event_id"]]]
    assert harness.store.action(legacy["action_key"])["attempts"] == 0

    fresh = harness.legacy("重新获准之后的独立消息")
    assert harness.intake(fresh)["batch_id"] != waiting_batch
    harness.run()
    assert len(harness.messenger.sends) == 1
    assert harness.messenger.sends[0][1] != legacy["action_key"]


@pytest.mark.parametrize("conversation", ["private:buyer", OTHER_GROUP["group_id"]])
def test_legacy_queue_cannot_fall_back_to_private_or_another_enabled_group(tmp_path, conversation):
    harness = WhitelistHarness(tmp_path)
    harness.select("production", other_group="production", outbound=True, other_outbound=True)
    event = harness.legacy("原群内才允许回复")
    batch_id = harness.intake(event)["batch_id"]
    harness.clock.advance(harness.settings.batch_seconds + 1)
    assert harness.intake(harness.event("延后提交直至补充", sender=BUYER))["batch_id"] != batch_id
    harness.trade.run({})
    genuine, = [action for action in harness.store.actions() if action["kind"] == "message"]
    assert genuine["state"] == "queued"
    retarget = OTHER_GROUP if conversation == OTHER_GROUP["group_id"] else ROUTE
    harness.store.queue("old-retargeted-group-reply", "message", batch_id,
        {**genuine["payload"], **retarget, "conversation_id": conversation}, group_id=retarget["group_id"],
        merchant_id=genuine["merchant_id"])
    harness.run()
    (sent, key), = harness.messenger.sends
    assert key == genuine["action_key"]
    assert sent["conversation_id"] == GROUP and {field: sent[field] for field in ROUTE} == ROUTE
    assert harness.store.action("old-retargeted-group-reply")["attempts"] == 0


def test_two_production_routes_receive_and_send_independently(tmp_path, monkeypatch):
    harness = WhitelistHarness(tmp_path)
    harness.select("production", other_group="production", outbound=True, other_outbound=True)
    original_resolver = harness.backend.resolve_member
    monkeypatch.setattr(harness.backend, "resolve_member", lambda sender, group: original_resolver(
        sender, GROUP if group == OTHER_GROUP["group_id"] else group))
    first = harness.legacy("第一群请确认商品信息")
    second = harness.legacy("第二群请确认商品信息", **OTHER_GROUP)
    assert harness.intake(first)["batch_id"] != harness.intake(second)["batch_id"]
    harness.run()
    assert len(harness.messenger.sends) == 2
    destinations = {sent["conversation_id"]: {field: sent[field] for field in ROUTE} for sent, _key in harness.messenger.sends}
    assert destinations == {GROUP: ROUTE, OTHER_GROUP["group_id"]: OTHER_GROUP}

    retired = harness.legacy("第一群尚未处理的补充")
    survivor = harness.legacy("第二群保留待处理的补充", **OTHER_GROUP)
    assert harness.intake(retired)["batch_id"] != harness.intake(survivor)["batch_id"]
    harness.select("off", other_group="production", other_outbound=True)
    harness.run()
    assert len(harness.messenger.sends) == 3
    sent, _key = harness.messenger.sends[-1]
    assert sent["conversation_id"] == OTHER_GROUP["group_id"] and {field: sent[field] for field in ROUTE} == OTHER_GROUP
    recognized = [[item["message_id"] for item in messages] for messages, _context in harness.recognizer.calls]
    assert sorted(recognized) == sorted([[event["event_id"]] for event in (first, second, survivor)])


def test_revocation_during_followup_planning_does_not_reserve_quota(tmp_path, monkeypatch):
    harness = WhitelistHarness(tmp_path)
    harness.select("production", outbound=True, demand_reply=True)
    harness.approve_buyer()
    harness.backend.permissions["business-" + BUYER] = {GROUP}
    purchase = "@侠客联盟-AI小助手 求购一台 iPhone 14"
    harness.recognizer.plans[purchase] = [{"intent": "buy", "filters": {"model": "iPhone 14"}, "quantity": 1}]
    assert harness.intake(harness.event(purchase, sender=BUYER))["batch_id"]
    harness.run()
    assert len(harness.messenger.sends) == 1
    harness.backend.products = [product(group=GROUP)]
    catalog = {"event_id": "synthetic-catalog-change", "scope": ROUTE["scope"], "type": "catalog.changed"}
    assert harness.intake(catalog)["batch_id"]
    harness.run()
    demand, = harness.store.list("demand")
    assert demand["pending_since"] is not None

    refresh = harness.backend.query_goods

    def revoke_during_refresh(*arguments, **keywords):
        snapshot = refresh(*arguments, **keywords)
        harness.routes = []
        return snapshot

    monkeypatch.setattr(harness.backend, "query_goods", revoke_during_refresh)
    harness.clock.advance(harness.settings.aggregate_seconds)
    harness.run()
    assert harness.routes == []
    demand, = harness.store.list("demand")
    assert demand["quota"] == {} and demand["unanswered"] == 0 and not demand["pending_notification"]
    assert harness.store.list("quota_reservation") == []
    assert len(harness.messenger.sends) == 1


def test_manual_permission_is_rechecked_after_reservation_and_before_submission(tmp_path):
    operator = {"id": "operator", "role": "operator"}
    route = GroupRoute(**ROUTE, name="替身名录", operators=frozenset({operator["id"]}), members=())
    store = TradeStore(tmp_path / "manual.sqlite3", ROUTE["scope"])
    channel = OfflineGroupChannel([route])
    service = GroupSendService(store, ROUTE["scope"], channel)
    checks = []

    def revoked(presented):
        checks.append(presented)
        return len(checks) == 1

    with pytest.raises(PermissionError):
        service.submit(request_for(ROUTE), operator, route_allowed=revoked)
    assert checks == [ROUTE, ROUTE]
    assert service.snapshot(operator)["records"] == channel.calls == []
