"""Offline alliance intake, priority and source selection checks."""
from dataclasses import replace
import sqlite3
from pathlib import Path
from threading import Condition, Event
from unittest.mock import Mock, call

import pytest

from middle_platform.alliance_recall import REPLY_KIND, AllianceDemandRecall
from middle_platform.inbound import WECOM_RECOVERY_MODE
from middle_platform.recognition import CatalogTradeRecognizer
from middle_platform.store import TradeConflict
from tests.test_alliance_recall import GROUP, Pool
from tests.test_catalog_purchase_trade import ScriptedModel, catalog, tool_call
from tests.test_group_posting_compliance import forbid_network
from tests.test_sale_announcements import LINK, Sales
from tests.test_trade_group_patrol import BUYER, ROUTE, STAFF
from tests.test_wecom_whitelist_enforcement import WhitelistHarness


@pytest.fixture
def alliance(tmp_path):
    harness = WhitelistHarness(tmp_path)
    harness.routes[0]["name"] = GROUP["group_name"]
    harness.select("production", demand_reply=True)
    harness.confirm(STAFF)
    harness.approve_buyer()
    harness.trade.settings = replace(harness.trade.settings, batch_seconds=30)
    harness.trade.alliance_recall = Mock()
    return harness


@pytest.mark.parametrize("request_text", [
    "求购 iPhone 15 Pro 256G 白色", "给我找苹果 13、14、15，内存256的机器，成色好一点",
    "找苹果14 Pro电池70以上", "我要一台17 PRO，256G，颜色不限。", "想收一台小米14 12+256",
    "求购苹果14pro紫色256G", "帮我找华为 Mate 60 Pro 512G",
    "找一台16pro 4000", "找一台Fold8U 256", "求购三星Flod8U 4千",
    "找一些苹果13大花机", "帮我找苹果14 256小花以上", "找一些 15pm 花机", "找一台4000出头的华为X6",
    "帮我找4000左右的17air", "找华为MateX6 12➕512G 纯原", "帮我找Mate80非凡大师白色靓机",
])
def test_complete_direct_purchase_becomes_runnable_after_one_second(alliance, request_text):
    event = alliance.event("@侠客联盟-AI小助手\u2005" + request_text, sender=BUYER)
    receipt = alliance.trade.ingest(event)
    assert receipt["quiet_at"] == alliance.clock() + 1
    batch = alliance.store.get("batch", receipt["batch_id"])
    work = alliance.trade._work_key(batch)
    assert alliance.store.action(work)["due_at"] == alliance.store.action("batch:" + batch["id"])["due_at"] == receipt["quiet_at"]
    assert alliance.store.pending_batch_work() == []
    alliance.clock.advance(1)
    assert alliance.store.pending_batch_work() == [(work, batch["id"], True)]


@pytest.mark.parametrize("text", [
    "", "你好", "求购", "求购苹果17", "求购 iPhone 256G", "求购苹果17 256G，", "求购苹果17 256G 预算",
    "求购苹果17 256G 或者", "出售苹果17 256G", "求购苹果17 256G\n等一下", "求购苹果17 256G @别人",
])
def test_incomplete_or_ambiguous_mentions_keep_five_seconds(alliance, text):
    receipt = alliance.trade.ingest(alliance.event("@侠客联盟-AI小助手 " + text, sender=BUYER))
    assert receipt["quiet_at"] == alliance.clock() + 5


@pytest.mark.parametrize("content", [
    {"media": [{"type": "image"}]}, {"wecom_posting": {"quote_status": "linked"}},
    {"mentions": [ROUTE["account_id"], "another"]},
])
def test_non_standalone_requests_keep_five_seconds(alliance, content):
    event = alliance.event("@侠客联盟-AI小助手 求购苹果17 256G", sender=BUYER)
    event["content"].update(content)
    assert alliance.trade.ingest(event)["quiet_at"] == alliance.clock() + 5


def test_structured_mention_fast_path_reopens_normal_window_on_supplement(alliance):
    original = alliance.event("求购苹果17 256G", sender=BUYER)
    original["content"]["mentions"] = [{"user_id": ROUTE["account_id"]}]
    first = alliance.trade.ingest(original)
    assert first["quiet_at"] == alliance.clock() + 1
    alliance.clock.advance(0.5)
    extra = alliance.trade.ingest(alliance.event("成色好一点", sender=BUYER))
    assert extra["batch_id"] == first["batch_id"] and extra["quiet_at"] == alliance.clock() + 5
    alliance.clock.advance(1)
    assert alliance.store.pending_batch_work() == []


def test_fast_path_does_not_extend_zero_policy_or_shorten_non_assistant_messages(alliance):
    text = "求购苹果17 256G"
    normal = alliance.trade.ingest(alliance.event(text, sender=BUYER))
    assert normal["quiet_at"] == alliance.clock() + 30
    alliance.clock.advance(31)
    alliance.trade.settings = replace(alliance.trade.settings, batch_seconds=0)
    receipt = alliance.trade.ingest(alliance.event("@侠客联盟-AI小助手 " + text, sender=BUYER))
    assert receipt["quiet_at"] == alliance.clock()


def test_mention_shortens_existing_context_and_followup_resets_window(alliance):
    service = alliance.trade
    first = service.ingest(alliance.event("求购黑色", sender=BUYER))
    assert first["quiet_at"] == alliance.clock() + 30
    alliance.clock.advance(10)
    mention = alliance.event("iPhone 15 Pro", sender=BUYER)
    mention["content"]["mentions"] = [{"user_id": ROUTE["account_id"]}]
    second = service.ingest(mention)
    assert second["quiet_at"] == alliance.clock() + 5
    alliance.clock.advance(4)
    last = service.ingest(alliance.event("256G", sender=BUYER))
    assert first["batch_id"] == second["batch_id"] == last["batch_id"]
    assert last["quiet_at"] == alliance.clock() + 5
    batch = alliance.store.get("batch", first["batch_id"])
    assert batch["last_ingested_at"] == alliance.clock()
    assert len(batch["events"]) == 3
    assert alliance.store.action(service._work_key(batch))["due_at"] == last["quiet_at"]
    alliance.clock.advance(4)
    assert alliance.store.pending_batch_work() == []
    alliance.clock.advance(1)
    assert alliance.store.pending_batch_work() == [(service._work_key(batch), batch["id"], True)]


@pytest.mark.usefixtures("forbid_network")
@pytest.mark.parametrize("sale_first", [True, False])
def test_active_sale_post_and_assistant_request_keep_separate_sources(tmp_path, catalog, sale_first):
    sales = Sales(tmp_path)
    service = sales.service
    service.alliance_recall = Mock()
    service.settings = replace(service.settings, batch_seconds=30)
    endpoint = ScriptedModel(*(tool_call("finish", {"intents": []}) for index in range(3)))
    service.recognizer = CatalogTradeRecognizer(endpoint, "offline", catalog, max_calls=3, max_tokens=512)
    service.recognizer.direct_seller_supply = False
    links = [LINK + "First", LINK + "Next"]
    offer = "\n".join("出售 iPhone 15 Pro 256G ¥2800 " + link for link in links)
    request = "@侠客联盟-AI小助手 求购苹果17"
    for text in ([offer, request] if sale_first else [request, offer]):
        event = sales.event(text, sender="seller")
        receipt = sales.ingest(event)
        if text == request:
            buyer, request_id = event, receipt["batch_id"]
            assert receipt["quiet_at"] == sales.clock() + 5
        else:
            seller, offer_id = event, receipt["batch_id"]
            assert receipt["quiet_at"] == sales.clock() + 30
        sales.clock.advance(1)
    assert request_id != offer_id
    sales.clock.advance(31)
    for identifier in (request_id, offer_id):
        service._process_batch(sales.store.get("batch", identifier))
    demand, = sales.store.list("demand")
    assert demand["clarify_requested"] and demand["source_message_ids"] == [buyer["event_id"]]
    assert sorted((post["short_link"], post["source_event_id"]) for post in sales.data()["posts"]) == [
        (link, seller["event_id"]) for link in links]
    assert not sales.native.calls


@pytest.mark.usefixtures("forbid_network")
@pytest.mark.parametrize("case", ["inactive", "quote", "other_link"])
def test_untracked_link_does_not_close_the_assistant_window(tmp_path, case):
    sales = Sales(tmp_path)
    sales.service.alliance_recall = Mock()
    if case == "inactive":
        sales.activate(False)
    request = sales.event("@侠客联盟-AI小助手 求购苹果17", sender="seller")
    first = sales.ingest(request)
    link = "https://example.invalid/product" if case == "other_link" else LINK + "Next"
    quote = {"quote_status": "linked", "quoted": request} if case == "quote" else {}
    followup = sales.ingest(sales.event("参考 " + link, sender="seller", **quote))
    assert followup["batch_id"] == first["batch_id"]


def test_catalog_intake_uses_open_windows_not_full_histories(alliance):
    service = alliance.trade
    service.recognizer = object.__new__(CatalogTradeRecognizer)
    service.recognizer.recognize = Mock(return_value={"intents": []})
    alliance.store.list = Mock(wraps=alliance.store.list)
    first = service.ingest(alliance.event("请问", sender=BUYER))
    second = service.ingest(alliance.event("@侠客联盟-AI小助手", sender=BUYER))
    assert first["batch_id"] == second["batch_id"]
    alliance.clock.advance(6)
    third = service.ingest(alliance.event("另一件事", sender=BUYER))
    assert third["batch_id"] != first["batch_id"]
    service._process_batch(alliance.store.get("batch", first["batch_id"]))
    service.recognizer.recognize.assert_called_once()
    assert service.recognizer.recognize.call_args.args[1]["account_id"] == ROUTE["account_id"]
    for kind in ("batch", "demand", "publication", "clarification"):
        assert call(kind) not in alliance.store.list.call_args_list


@pytest.mark.parametrize("delay", [0, 2])
def test_second_mention_starts_new_batch_and_followup_joins_latest(alliance, delay):
    service = alliance.trade
    original = alliance.event("@侠客联盟-AI小助手 求购 iPhone 15", sender=BUYER)
    first = service.ingest(original)
    alliance.clock.advance(delay)
    next_event = alliance.event("@侠客联盟-AI小助手 求购 iPhone 16", sender=BUYER)
    second = service.ingest(next_event)
    assert service.ingest(next_event)["duplicate"] is True
    alliance.clock.advance(1)
    extra = alliance.event("256G", sender=BUYER)
    followup = service.ingest(extra)
    assert first["batch_id"] != second["batch_id"] == followup["batch_id"]
    prior = alliance.store.get("batch", first["batch_id"])
    latest = alliance.store.get("batch", second["batch_id"])
    assert prior["events"] == [original] and prior["quiet_at"] == first["quiet_at"]
    assert latest["events"] == [next_event, extra] and latest["quiet_at"] == alliance.clock() + 5


@pytest.mark.parametrize("prefix,mentions", [
    ("", [{"user_id": "other"}]), ("@侠客联盟-AI小助手 ", ["all"]),
    ("@别人\u2005", None), ("@所有人 ", None),
])
def test_other_mentions_keep_request_and_followup_out_of_assistant_batch(alliance, prefix, mentions):
    service = alliance.trade
    original = alliance.event("@侠客联盟-AI小助手 求购苹果17", sender=BUYER)
    first = service.ingest(original)
    other = alliance.event(prefix + "求购华为 Mate 60", sender=BUYER)
    if mentions is not None:
        other["content"]["mentions"] = mentions
    second = service.ingest(other)
    alliance.clock.advance(1)
    extra = alliance.event("只要黑色 256G", sender=BUYER)
    followup = service.ingest(extra)
    assert first["batch_id"] != second["batch_id"] == followup["batch_id"]
    prior = alliance.store.get("batch", first["batch_id"])
    latest = alliance.store.get("batch", second["batch_id"])
    assert prior["events"] == [original] and prior["quiet_at"] == first["quiet_at"]
    assert latest["events"] == [other, extra] and not latest.get("assistant_mentioned")
    assert latest["quiet_at"] == alliance.clock() + 30


def test_followup_cannot_reopen_older_assistant_batch_after_latest_processed(alliance):
    service = alliance.trade
    original = alliance.event("@侠客联盟-AI小助手 求购苹果17", sender=BUYER)
    first = service.ingest(original)
    second = service.ingest(alliance.event("@侠客联盟-AI小助手 求购华为 Mate 60", sender=BUYER))
    alliance.clock.advance(5)
    service.recognizer.recognize = Mock(return_value={"intents": []})
    service._process_batch(alliance.store.get("batch", second["batch_id"]))
    assert alliance.store.get("batch", second["batch_id"])["state"] == "processed"
    followup = service.ingest(alliance.event("只要黑色 256G", sender=BUYER))
    assert followup["batch_id"] not in {first["batch_id"], second["batch_id"]}
    assert followup["quiet_at"] == alliance.clock() + 30
    prior = alliance.store.get("batch", first["batch_id"])
    assert prior["state"] == "waiting" and prior["events"] == [original]


def test_group_pause_resolves_accounts_only_for_active_account_controls(alliance):
    bridge = alliance.bridge
    group = ROUTE["group_id"]
    policy = {"automation_enabled": True}
    bridge._accounts = Mock(return_value={ROUTE["account_id"]})
    paused = {"scope_type": "group", "scope_id": group, "paused": True}
    account = {"scope_type": "account", "scope_id": ROUTE["account_id"], "paused": False}
    assert bridge._blocked(group, policy, [paused, account]) == [paused]
    bridge._accounts.assert_not_called()
    account["paused"] = True
    assert bridge._blocked(group, policy, [paused, account]) == [paused, account]
    bridge._accounts.assert_called_once_with(group, None)


@pytest.fixture
def buy(alliance):
    service = alliance.trade
    service._refresh = Mock()

    def purchase(*, mention=True, **fields):
        text = ("@侠客联盟-AI小助手 " if mention else "") + "求购 iPhone 15 黑色"
        intent = {"intent": "buy", "filters": {"model": "iPhone 15", "color": "黑色"}, **fields}
        service.recognizer.recognize = Mock(return_value={"intents": [intent], "purchase_intake": {"status": "recognized"}})
        receipt = service.ingest(alliance.event(text, sender=BUYER))
        alliance.clock.advance(31)
        service._process_batch(alliance.store.get("batch", receipt["batch_id"]))
        return receipt["batch_id"]

    return purchase


def test_independent_mentions_do_not_share_an_ordinary_or_previous_request(alliance, buy):
    first = buy(mention=False)
    second = buy()
    third = buy()
    last = buy(mention=False)
    by_source = {item["last_batch_id"]: item for item in alliance.store.list("demand")}
    assert set(by_source) == {second, third, last}
    assert by_source[last]["source_batch_ids"] == [first, last]
    assert by_source[second]["source_batch_ids"] == [second]
    assert by_source[third]["source_batch_ids"] == [third]


def test_independent_mention_respects_existing_pause_and_rule_owner(alliance, buy):
    first = buy()
    original, = alliance.store.list("demand")
    held = alliance.store.put("demand", original["id"], {**original, "human_paused": True,
                            "group_rule_routes": [ROUTE], "group_rule_source": "earlier"})
    second = buy()
    assert first != second
    assert alliance.store.list("demand") == [held]
    assert any(issue["reason"] == "demand_paused" for issue in alliance.store.list("issue"))
    alliance.trade._refresh.assert_called_once()


def test_explicit_update_still_targets_existing_request(alliance, buy):
    first = buy()
    original, = alliance.store.list("demand")
    second = buy(demand_id=original["id"], filters={"capacity": "256G"})
    updated, = alliance.store.list("demand")
    assert updated["source_batch_ids"] == [first, second]
    assert updated["filters"] == {**original["filters"], "capacity": "256G"}


@pytest.mark.parametrize("case", ["no_alliance", "other_mention", "recovery"])
def test_ordinary_window_without_live_assistant_mention(alliance, case):
    event = alliance.event("@侠客联盟-AI小助手 求购", sender=BUYER)
    if case == "no_alliance":
        alliance.trade.alliance_recall = None
    if case == "other_mention":
        event["content"]["text"] = "@其他助手 求购"
    if case == "recovery":
        event["delivery_mode"] = WECOM_RECOVERY_MODE
    received = alliance.trade.ingest(event)
    assert received["quiet_at"] == alliance.clock() + 30
    assert not alliance.store.get("batch", received["batch_id"]).get("assistant_mentioned")


@pytest.mark.parametrize("reason,flag", [("model_unresolved", "clarify_requested"),
                                          ("recognition_unclear", "clarify_requested"),
                                          ("invalid_text_batch", "clarify_requested"),
                                          ("input_too_large", "clarify_requested"),
                                          ("recognition_unavailable", "system_unavailable")])
def test_needs_review_keeps_issue_and_targets_latest_mention(alliance, reason, flag):
    service = alliance.trade
    service.ingest(alliance.event("求购", sender=BUYER))
    mention = alliance.event("@侠客联盟-AI小助手 iPhone 256G", sender=BUYER)
    service.ingest(mention)
    receipt = service.ingest(alliance.event("只要黑色", sender=BUYER))
    alliance.clock.advance(5)
    started_at = alliance.clock()

    def recognize(messages, context):
        assert len(messages) == 3
        alliance.clock.advance(2)
        return {"intents": [], "purchase_intake": {"status": "needs_review", "reason": reason,
                "intent": {"model_name": "iPhone", "filters": {"capacity": "256G", "color": "黑色"}}}}

    service.recognizer.recognize = recognize
    service._process_batch(alliance.store.get("batch", receipt["batch_id"]))
    batch = alliance.store.get("batch", receipt["batch_id"])
    assert batch["recognition_started_at"] == started_at
    assert batch["recognition_finished_at"] == started_at + 2
    assert batch["state"] == "blocked"
    assert any(item["reason"] == "purchase_conditions_need_review" for item in alliance.store.list("issue"))
    demand, = alliance.store.list("demand")
    assert demand[flag] is True and demand["filters"] == {}
    assert demand["source_message_ids"] == [mention["event_id"]]


@pytest.fixture
def runner(alliance, monkeypatch, request):
    scratch = Path(__file__).resolve().parents[1] / ".scratch"
    monkeypatch.syspath_prepend(str(scratch / "workbench-main-switch"))
    monkeypatch.syspath_prepend(str(scratch / "local-excel-mock-data"))
    from excel_reply_backend import MultigroupSupplyRunner

    worker = MultigroupSupplyRunner(None, alliance.trade, alliance.bridge, Mock(), alliance.clock() - 1,
                                    alliance=alliance.trade.alliance_recall, workers=getattr(request, "param", 2))
    worker.next_alliance_refresh_at = alliance.clock() + 300
    yield worker
    worker._executor.shutdown(wait=True)
    worker._maintenance.shutdown(wait=True)


def test_poll_dispatches_by_deadline_and_leaves_maintenance_on_its_own_clock(alliance, runner):
    runner.stop_event = Event()
    start = alliance.clock()
    activities = []
    runner.run = Mock(side_effect=lambda: activities.append(("maintain", alliance.clock() - start)))

    def dispatch():
        activities.append(("batch", alliance.clock() - start))
        return []

    def advance(delay):
        if len(activities) >= 3:
            runner.stop_event.set()
            return
        alliance.clock.advance(delay)

    runner._dispatch_batches = dispatch
    runner._batch_wake.wait = advance
    runner.notify_batch({"batch_id": "first", "quiet_at": start + 1})
    runner.notify_batch({"batch_id": "first", "quiet_at": start + 5})
    runner.notify_batch({"batch_id": "second", "quiet_at": start + 2})
    runner.notify_batch({"batch_id": "second", "quiet_at": start, "duplicate": True})
    runner.notify_batch({"batch_id": "ignored"})
    runner.notify_batch({"ignored": "outbound"})
    assert runner._batch_wake.is_set()
    runner.poll(4)
    assert activities == [("batch", 2), ("maintain", 4), ("batch", 5)]
    assert not runner._batch_deadlines


def test_claim_reads_directory_once_without_a_sqlite_writer_and_rechecks_pause(alliance, runner):
    receipt = alliance.trade.ingest(alliance.event("@侠客联盟-AI小助手 求购苹果17", sender=BUYER))
    alliance.clock.advance(5)
    reads = []

    def read_catalog():
        connection = alliance.store.connect()
        try:
            connection.execute("PRAGMA busy_timeout=50")
            connection.execute("BEGIN IMMEDIATE")
            connection.rollback()
            reads.append(True)
        except sqlite3.OperationalError:
            reads.append(False)
        finally:
            connection.close()
        batch = alliance.store.get("batch", receipt["batch_id"])
        alliance.store.put("batch", receipt["batch_id"], {**batch, "human_paused": True})
        return alliance.routes

    alliance.trade.group_whitelist.reader = read_catalog
    runner._submit_batches()
    assert reads == [True]
    assert not runner._running
    assert alliance.store.action("process:" + receipt["batch_id"])["state"] == "queued"


def test_native_dispatch_leaves_pre_restart_queue_untouched(alliance, runner):
    previous = alliance.trade.ingest(alliance.event("@侠客联盟-AI小助手 求购苹果17", sender=BUYER))
    alliance.clock.advance(6)
    boundary = alliance.clock()
    alliance.clock.advance(1)
    fresh = alliance.trade.ingest(alliance.event("@侠客联盟-AI小助手 求购苹果16", sender=BUYER))
    alliance.clock.advance(6)
    assert previous["batch_id"] != fresh["batch_id"]
    assert alliance.store.pending_batch_work(started_after=boundary) == [
        ("process:" + fresh["batch_id"], fresh["batch_id"], True)]
    assert alliance.store.action("process:" + previous["batch_id"])["state"] == "queued"


def test_send_and_admin_review_do_not_trust_short_lived_directory(alliance):
    whitelist = alliance.trade.group_whitelist
    previous = whitelist.snapshot()
    whitelist.refresh_reader = Mock(return_value=[])
    assert not whitelist.permit(ROUTE, sending=True, purpose="demand_reply")
    assert whitelist.refresh_reader.call_count == 1
    with pytest.raises(TradeConflict):
        whitelist.save({"selections": [], "expected_version": previous["version"],
                        "route_revision": previous["route_revision"]}, "tester")
    assert whitelist.refresh_reader.call_count == 2


@pytest.mark.parametrize("outcome", ["recognized", "needs_review", "error", "resumed", "dismissed"])
def test_inflight_recognition_cannot_overwrite_operator_decisions(alliance, runner, outcome):
    service = alliance.trade
    service._refresh = Mock()
    entered, release = Event(), Event()
    batch_id = service.ingest(alliance.event("@侠客联盟-AI小助手 求购苹果17", sender=BUYER))["batch_id"]
    key = "process:" + batch_id

    def recognize(messages, context):
        entered.set()
        assert release.wait(10)
        if outcome in {"error", "resumed"}:
            raise TimeoutError()
        if outcome == "needs_review":
            return {"intents": [], "purchase_intake": {"status": "needs_review", "reason": "model_unresolved"}}
        return {"intents": [{"intent": "buy", "filters": {"brand": "苹果", "model": "iPhone 17"}}]}

    service.recognizer.recognize = recognize
    alliance.clock.advance(5)
    runner.run()
    try:
        assert entered.wait(5)
        current = alliance.store.get("batch", batch_id)
        decision = "dismiss" if outcome == "dismissed" else "pause"
        reviewed = service.decide("batch", batch_id, {"decision": decision, "expected_version": current["_version"]}, "tester")
        if outcome == "resumed":
            reviewed = service.decide("batch", batch_id, {"decision": "resume", "expected_version": reviewed["_version"]}, "tester")
    finally:
        release.set()
    assert not runner._running[key].result(timeout=5)
    assert alliance.store.get("batch", batch_id) == reviewed
    assert alliance.store.action(key)["state"] == "cancelled"
    assert not alliance.store.list("demand") and not alliance.store.list("issue")
    assert call(batch_id=batch_id) not in service.alliance_recall.schedule_due.call_args_list
    if outcome == "resumed":
        assert alliance.store.action(service._work_key(reviewed))["state"] == "queued"


@pytest.mark.parametrize("runner", [8], indirect=True)
def test_twenty_mentions_drain_through_polling_while_one_check_is_slow(alliance, runner):
    from excel_reply_backend import USER_CONFIG

    service = alliance.trade
    buyers = (BUYER, "other-buyer")
    alliance.members[buyers[1]] = "other-membership"
    alliance.backend.approved.update(buyers)
    alliance.confirm(STAFF)
    alliance.channel.roster = lambda route: {"route": route, "members": [
        {"merchant_id": "business-" + buyer, "member_id": buyer, "verified": True, "current": True,
         "mentionable": True} for buyer in buyers]}
    outbound = service.group_replies.outbound
    outbound.channel = alliance.channel
    service._refresh = Mock()
    recall = AllianceDemandRecall(service, Pool(), outbound=outbound, live_since=runner.started_at,
                                  workers=USER_CONFIG["alliance_workers"], send_workers=USER_CONFIG["alliance_send_workers"],
                                  send_limit=USER_CONFIG["alliance_send_limit"])
    runner.alliance = service.alliance_recall = recall
    progress = Condition(recall._pending_lock)
    checks, sends = [], []
    release_checks, release_sends, release_slow = Event(), Event(), Event()
    check, send, complete = recall.check, recall._send_record, recall._completed

    def gated_check(demand, route):
        with progress:
            checks.append(demand["id"])
            release = release_slow if len(checks) == 1 else release_checks
            progress.notify_all()
        assert release.wait(30)
        return check(demand, route)

    def gated_send(record, demand):
        with progress:
            sends.append(demand["id"])
            progress.notify_all()
        assert release_sends.wait(30)
        return send(record, demand)

    def completed(identifier, future):
        complete(identifier, future)
        with progress:
            progress.notify_all()

    def wait_for(predicate):
        with progress:
            assert progress.wait_for(predicate, timeout=10)

    recall.check, recall._send_record, recall._completed = gated_check, gated_send, completed
    originals = {}
    try:
        for index in range(20):
            model = f"合成机型-{index:02d}"
            text = f"@侠客联盟-AI小助手 求购 {model}"
            event = alliance.event(text, sender=buyers[index % len(buyers)])
            alliance.recognizer.plans[text] = [{"intent": "buy", "filters": {"model": model}}]
            receipt = service.ingest(event)
            assert receipt["quiet_at"] == alliance.clock() + 5
            originals[receipt["batch_id"]] = event, model
        assert len(originals) == 20
        alliance.clock.advance(5)
        for offset in range(0, 20, runner.workers):
            runner.run()
            assert len(runner._running) == min(20 - offset, runner.workers)
            for future in runner._running.values():
                assert future.result(timeout=10)
        wait_for(lambda: len(checks) >= 8)
        assert len(checks) == recall.workers == 8
        assert len(recall._pending) == 12 and len(alliance.store.list("demand")) == 20
        release_checks.set()
        wait_for(lambda: len(sends) >= 4)
        assert len(sends) == recall.send_workers == 4
        release_sends.set()
        wait_for(lambda: recall._pending == {checks[0]})
        assert len(alliance.channel.calls) == 11
        for _ in range(2):
            runner.run()
            wait_for(lambda: recall._pending == {checks[0]})
        assert len(alliance.channel.calls) == 19 and checks[0] not in sends
        release_slow.set()
        wait_for(lambda: not recall._pending)
        runner.run()
    finally:
        release_checks.set()
        release_sends.set()
        release_slow.set()
        recall._check_executor.shutdown(wait=True)
        recall._send_executor.shutdown(wait=True)
    assert len(checks) == len(sends) == len(alliance.channel.calls) == 20
    assert len(set(checks)) == 20 and set(checks) == set(sends)
    actions = {action["quote"]["event_id"]: action for action in alliance.channel.calls}
    assert len(actions) == 20
    for demand in alliance.store.list("demand"):
        event, model = originals[demand["last_batch_id"]]
        assert demand["merchant_id"] == "business-" + event["sender_id"]
        assert demand["filters"]["model"] == model
        reply = alliance.store.get(REPLY_KIND, demand["id"])
        assert reply["status"] == "submitted" and reply["source_event_id"] == event["event_id"]
        action = actions[event["event_id"]]
        assert action["quote"] == {"event_id": event["event_id"], "message_id": event["message_id"],
                                   "sender_id": event["sender_id"], "text": event["content"]["text"]}
        assert action["mention_member_ids"] == []
        assert model in action["text"]
        assert action["action_key"] == reply["action_key"]


def test_realtime_reserve_and_no_wait_for_slow_batch_or_maintenance(alliance, runner):
    service = alliance.trade
    slow = service.ingest(alliance.event("普通消息", sender=BUYER))["batch_id"]
    alliance.clock.advance(31)
    queued = service.ingest(alliance.event("另一条普通消息", sender=BUYER))["batch_id"]
    alliance.clock.advance(31)
    release = Event()
    processing = Event()
    maintenance = Event()
    scheduled = Event()
    posts = service.group_product_posts
    posts.current = Mock(return_value=True)
    alliance.store.put(posts.kind, "post", {"event_id": "post", "state": "candidate"})

    def check(post):
        maintenance.set()
        release.wait(5)
        return {"status": "checking"}

    def process(batch):
        if batch["id"] == slow:
            processing.set()
            release.wait(5)
        alliance.store.put("batch", batch["id"], {**batch, "state": "processed"})

    def schedule(*, batch_id=None):
        if batch_id and batch_id != slow:
            scheduled.set()

    service.backend.supply_check = check
    service._process_batch = process
    service.alliance_recall.schedule_due.side_effect = schedule
    try:
        runner.run()
        assert processing.wait(2) and maintenance.wait(2)
        assert alliance.store.action("process:" + queued)["state"] == "queued"
        first_job = runner._maintenance_job
        urgent = service.ingest(alliance.event("@侠客联盟-AI小助手 求购", sender=BUYER))["batch_id"]
        alliance.clock.advance(5)
        runner.run()
        assert scheduled.wait(2)
        assert runner._maintenance_job is first_job and not first_job.done()
        assert alliance.store.action("process:" + urgent)["state"] == "confirmed"
        assert alliance.store.action("process:" + slow)["state"] == "executing"
        assert alliance.store.action("process:" + queued)["state"] == "queued"
        service.alliance_recall.schedule_due.assert_any_call(batch_id=urgent)
        runner.run()
        assert alliance.store.action("process:" + urgent)["attempts"] == 1
        alliance.store.put(posts.kind, "post", {"event_id": "post", "state": "cancelled"})
    finally:
        release.set()
    first_job.result(timeout=2)
    runner._running["process:" + slow].result(timeout=2)
    calls = service.alliance_recall.schedule_due.call_args_list
    assert call() in calls
    assert [item for item in calls if item != call()] == [call(batch_id=urgent)]
    assert alliance.store.get(posts.kind, "post")["state"] == "cancelled"


def test_recover_only_internal_expired_leases_and_recheck_guard(alliance, runner):
    service = alliance.trade
    batch_id = service.ingest(alliance.event("@侠客联盟-AI小助手 求购", sender=BUYER))["batch_id"]
    alliance.clock.advance(5)
    key = "process:" + batch_id
    store = alliance.store
    store.claim(key, lease_seconds=1)
    store.queue("external", "message", "subject", {})
    store.action_guard = None
    store.claim("external", lease_seconds=1)
    alliance.clock.advance(2)
    store.recover_batch_work(running={key})
    assert store.action(key)["state"] == "executing"
    store.action_guard = Mock(return_value=False)
    runner.run()
    assert store.action(key)["state"] == "queued"
    assert store.action("external")["state"] == "executing"
    store.action_guard.assert_called_once()
    assert not runner._running


def test_lock_before_recognition_releases_only_own_batch_and_bounds_retries(alliance, runner):
    service, store = alliance.trade, alliance.store
    batch_id = service.ingest(alliance.event("普通新消息", sender=BUYER))["batch_id"]
    key = "process:" + batch_id
    store.queue("external", "message", "subject", {})
    store.action_guard = None
    external = store.claim("external")
    alliance.clock.advance(31)

    def contend(batch):
        writer, contender = store.connect(), store.connect()
        try:
            writer.execute("BEGIN IMMEDIATE")
            contender.execute("PRAGMA busy_timeout=1")
            contender.execute("BEGIN IMMEDIATE")
        finally:
            contender.close()
            writer.close()

    service._process_batch = Mock(side_effect=contend)
    runner._submit_batches()
    assert not runner._running[key].result(timeout=3)
    action = store.action(key)
    assert action["state"] == "queued" and not action["lease_token"] and action["due_at"] > alliance.clock()
    runner._dispatch_batches()
    assert not runner._running
    alliance.clock.advance(10)
    runner._submit_batches()
    assert not runner._running[key].result(timeout=3)
    assert store.action(key)["state"] == store.get("batch", batch_id)["state"] == "blocked"
    assert len(store.list("issue")) == 1
    alliance.clock.advance(1801)
    runner._dispatch_batches()
    assert not runner._running and service._process_batch.call_count == 2
    assert store.action("external") == external
    service.alliance_recall.schedule_due.assert_not_called()


@pytest.mark.parametrize(("completed", "late_busy"), [(False, True), (True, False), (True, True)])
def test_settlement_lock_never_repeats_progressed_business_work(alliance, runner, monkeypatch, completed, late_busy):
    service, store = alliance.trade, alliance.store
    batch_id = service.ingest(alliance.event("@侠客联盟-AI小助手 求购苹果17", sender=BUYER))["batch_id"]
    key = "process:" + batch_id
    alliance.clock.advance(5)
    settle = store.settle
    attempts = []

    def busy():
        error = sqlite3.OperationalError("database is locked")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise error

    def settle_once(*args, **kwargs):
        attempts.append(args[0])
        if len(attempts) == 1:
            busy()
        return settle(*args, **kwargs)

    def process(batch):
        store.put("batch", batch_id, {**batch, "recognition": {"intents": []},
                                      "state": "processed" if completed else "processing"})
        if late_busy:
            busy()

    monkeypatch.setattr(store, "settle", settle_once)
    service._process_batch = Mock(side_effect=process)
    runner._submit_batches()
    assert runner._running[key].result(timeout=3) is completed
    assert store.action(key)["state"] == ("confirmed" if completed else "blocked")
    assert store.get("batch", batch_id)["state"] == ("processed" if completed else "blocked")
    assert attempts == [key, key]
    runner._dispatch_batches()
    service._process_batch.assert_called_once()
    assert service.alliance_recall.schedule_due.call_args_list == ([call(batch_id=batch_id)] if completed else [])


@pytest.mark.parametrize("change", ["paused", "reclaimed"])
def test_busy_worker_cannot_resume_paused_or_reclaimed_batch(alliance, runner, change):
    service, store = alliance.trade, alliance.store
    batch_id = service.ingest(alliance.event("普通新消息", sender=BUYER))["batch_id"]
    key = "process:" + batch_id
    alliance.clock.advance(31)

    def interrupt(batch):
        if change == "paused":
            store.put("batch", batch_id, {**batch, "human_paused": True})
        else:
            alliance.clock.advance(runner.lease_seconds + 1)
            store.recover_batch_work()
            assert store.claim(key)
        error = sqlite3.OperationalError("database is locked")
        error.sqlite_errorcode = sqlite3.SQLITE_LOCKED
        raise error

    service._process_batch = Mock(side_effect=interrupt)
    runner._submit_batches()
    assert not runner._running[key].result(timeout=5)
    action = store.action(key)
    if change == "paused":
        assert action["state"] == "cancelled" and store.get("batch", batch_id)["human_paused"]
    else:
        assert action["state"] == "executing" and action["attempts"] == 2 and action["lease_token"]
    assert not store.list("issue")
    service.alliance_recall.schedule_due.assert_not_called()


def test_non_lock_database_error_is_not_retried_as_contention(alliance, runner):
    service = alliance.trade
    batch_id = service.ingest(alliance.event("普通新消息", sender=BUYER))["batch_id"]
    alliance.clock.advance(31)
    error = sqlite3.OperationalError("disk I/O error")
    error.sqlite_errorcode = sqlite3.SQLITE_IOERR
    service._process_batch = Mock(side_effect=error)
    runner._submit_batches()
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        runner._running["process:" + batch_id].result(timeout=5)
    service._process_batch.assert_called_once()
    service.alliance_recall.schedule_due.assert_not_called()
