"""Offline acceptance of configured patrol replies through the native outbound ledger."""

from copy import deepcopy

import pytest

from middle_platform.business import TradeService
from middle_platform.store import TradeStore
from middle_platform.wecom_group_outbound import WeComGroupOutbound
from middle_platform.wecom_reply_configuration import FIELDS, SCENARIO
from tests.test_group_posting_compliance import forbid_network
from tests.test_trade_group_patrol import GROUP, LINKLESS, ROUTE, SELLER, STAFF, PatrolHarness


QUOTE_TEXT = "合成巡检引用正文：请补上合规商品链接。\nhttps://example.test/group-rules"
MENTION_TEXT = "合成巡检艾特正文：老板，请按要求重新发布。"
OPERATIONS = ("native_quote", "native_mention", "native_quote_then_mention")


class ConfiguredPatrolHarness(PatrolHarness):
    def restart(self):
        self.store = TradeStore(self.path, ROUTE["scope"], clock=self.clock)
        self.trade = TradeService(self.store, self.backend, self.messenger, self.recognizer, self.settings,
            clock=self.clock, group_rule_routes=(dict(ROUTE),), posting_classifier=self.classify,
            posting_roster_reader=self.roster, posting_product_reader=self.product, posting_outbound=self.channel)

    def capabilities(self, route):
        return {"route": dict(ROUTE), "operations": list(OPERATIONS)}

    def configure(self, *, quote_enabled=True, mention_enabled=True, quote_text=QUOTE_TEXT, mention_text=MENTION_TEXT,
                  variables=None):
        configuration = self.trade.reply_configuration
        snapshot = configuration.snapshot()
        group, = snapshot["routes"]
        configuration.save({"scenario": SCENARIO, "route": dict(ROUTE),
            "values": {"quote_enabled": quote_enabled, "mention_enabled": mention_enabled,
                       "quote_text": quote_text, "mention_text": mention_text}, "variables": variables or {},
            "modes": {field: "override" for field in FIELDS}, "expected_version": group["version"],
            "expected_global_version": snapshot["global"]["version"]}, "synthetic-reply-admin")
        plan = configuration.plan(dict(ROUTE))
        assert plan["valid"] and plan["config_versions"]["group"] > 0
        return plan


@pytest.fixture
def configured_patrol(tmp_path):
    patrol = ConfiguredPatrolHarness(tmp_path)
    assert type(patrol.trade.posting.outbound) is WeComGroupOutbound
    assert patrol.trade.posting.test_remediation is None
    assert list(patrol.trade.group_rules.routes.values()) == [ROUTE]
    patrol.confirm(STAFF)
    return patrol


def accepted_violation(patrol, text=LINKLESS):
    event = patrol.event(text)
    assert patrol.trade.ingest(event)["accepted"] is True
    assert patrol.trade.ingest(event)["duplicate"] is True
    patrol.run()
    record, = patrol.trade.state()["posting_compliance"]["records"]
    assert (record["event_id"], record["state"], record["reason"]) == (
        event["event_id"], "violation", "publication_link_missing")
    return event, record, patrol.store.action(record["action_key"])


@pytest.mark.parametrize("template,original,reason", [
    ("群：{群名称}", LINKLESS, "mention_text:variable_missing:群名称"),
    ("{原消息内容}", LINKLESS + "\x00", "mention_text:invalid_rendered_characters:原消息内容"),
    ("{原消息内容}", LINKLESS + "长" * 2000, "mention_text:rendered_text_too_long"),
])
def test_runtime_template_errors_block_both_ledger_submissions(configured_patrol, template, original, reason):
    patrol = configured_patrol
    patrol.configure(mention_text=template)
    _, record, action = accepted_violation(patrol, original)
    assert record["reply_plan"]["reason"] == reason
    assert action["state"] == "blocked" and action["outcome"]["definitely_not_sent"]
    assert action["outcome"]["reply_plan"] == record["reply_plan"]
    assert {step["state"] for step in action["outcome"]["steps"].values()} == {"not_sent"}
    assert not patrol.channel.calls and not patrol.store.list(WeComGroupOutbound.kind)
    assert patrol.trade.posting.state()["violation_counts"][0]["count"] == 1
    assert_no_business_fallback(patrol)


def test_rendered_variable_snapshots_reach_the_native_ledger_with_closed_missing_segment(configured_patrol):
    patrol = configured_patrol
    patrol.configure(quote_enabled=False, quote_text="{群名称}", mention_text="{商户名称}：{要求} {原消息内容}",
                     variables={"要求": {"mode": "override", "value": "@另一个人 {不递归}"}})
    event, record, action = accepted_violation(patrol, LINKLESS + " {备注}")
    expected = "同名：@另一个人 {不递归} " + event["content"]["text"]
    native, = patrol.channel.calls
    assert native["text"] == expected and native["mention_member_ids"] == [SELLER]
    assert native["quote"]["message_id"] == event["message_id"]
    row, = patrol.store.list(WeComGroupOutbound.kind)
    assert row["id"] == record["action_key"] + ":mention" and row["status"] == "submitted"
    assert action["outcome"]["reply_plan"]["mention_text"] == expected
    assert action["outcome"]["steps"]["quote"]["reason"] == "configured_disabled"


def assert_no_business_fallback(patrol):
    state = patrol.trade.state()
    assert state["group_product_posts"] == state["publications"] == state["demands"] == []
    assert not [action for action in state["actions"] if action["kind"] == "message"]
    assert not patrol.recognizer.calls and not patrol.messenger.sends and not patrol.backend.executions


def restart_without_replay(patrol, event, record):
    calls = deepcopy(patrol.channel.calls)
    attempts = deepcopy(patrol.store.list(WeComGroupOutbound.kind))
    patrol.restart()
    assert patrol.trade.ingest(event)["duplicate"] is True
    patrol.run()
    patrol.run()
    assert patrol.channel.calls == calls
    assert patrol.store.list(WeComGroupOutbound.kind) == attempts
    assert patrol.store.action(record["action_key"])["attempts"] == 1
    assert_no_business_fallback(patrol)


@pytest.mark.parametrize("quote_enabled,mention_enabled", [(True, True), (True, False), (False, True), (False, False)])
def test_configured_patrol_uses_selected_segments_exact_copy_and_stable_keys(configured_patrol, quote_enabled, mention_enabled):
    patrol = configured_patrol
    plan = patrol.configure(quote_enabled=quote_enabled, mention_enabled=mention_enabled)
    event, record, action = accepted_violation(patrol)
    assert record["reply_plan"] == action["payload"]["reply_plan"] == plan
    assert action["attempts"] == 1
    expected = [("quote", "native_quote", QUOTE_TEXT)] if quote_enabled else []
    if mention_enabled:
        expected.append(("mention", "native_mention", MENTION_TEXT))
    assert patrol.channel.calls == [{"action_key": record["action_key"] + ":" + name, "route": ROUTE,
        "operation": operation, "mention_member_ids": [SELLER] if name == "mention" else [], "text": text,
        "quote": {"event_id": event["event_id"], "message_id": event["message_id"], "sender_id": SELLER, "text": LINKLESS}}
        for name, operation, text in expected]
    outcome = action["outcome"]
    assert outcome["receiver_visible"] is outcome["recipient_read"] is False
    assert outcome["reply_plan"] == plan and outcome["purpose"] == "posting_publication_correction"
    assert outcome["remediation_status"] == ("submitted" if expected else "not_sent")
    assert action["state"] == ("submitted" if expected else "blocked")
    assert outcome["proof_level"] == ("submission" if expected else "none")
    assert outcome["definitely_not_sent"] is (not expected)
    if expected:
        assert outcome["operation"] == "native_quote_then_mention"
    for name in ("quote", "mention"):
        enabled = plan[name + "_enabled"]
        assert outcome["steps"][name]["state"] == ("submitted" if enabled else "not_sent")
        assert outcome["steps"][name]["proof_level"] == ("submission" if enabled else "none")
        if not enabled:
            assert outcome["steps"][name]["reason"] == "configured_disabled"
    attempts = patrol.store.list(WeComGroupOutbound.kind)
    assert {attempt["id"] for attempt in attempts} == {record["action_key"] + ":" + name for name, _, _ in expected}
    assert all(attempt["status"] == "submitted" for attempt in attempts)
    count, = patrol.trade.state()["posting_compliance"]["violation_counts"]
    assert (count["group_id"], count["sender_id"], count["count"]) == (GROUP, SELLER, 1)
    restart_without_replay(patrol, event, record)
    assert patrol.trade.state()["posting_compliance"]["violation_counts"] == [count]


@pytest.mark.parametrize("result", ["failed", "unknown", "timeout"])
def test_quote_failure_or_uncertainty_never_sends_or_later_replays_the_mention(configured_patrol, result):
    patrol = configured_patrol
    patrol.configure()

    def respond(action):
        assert action["operation"] == "native_quote"
        if result == "timeout":
            raise TimeoutError("synthetic quote response lost")
        return {"action": action, "status": result, "receipt_id": "offline:configured-quote"}

    patrol.channel.respond = respond
    event, record, action = accepted_violation(patrol)
    outcome = action["outcome"]
    assert action["state"] == outcome["remediation_status"] == "unknown"
    assert outcome["steps"]["quote"]["state"] == "unknown"
    assert outcome["steps"]["mention"]["state"] == "not_sent"
    assert outcome["steps"]["mention"]["proof_level"] == "none"
    assert outcome["receiver_visible"] is outcome["recipient_read"] is False
    assert outcome["proof_level"] == "none"
    assert [call["action_key"] for call in patrol.channel.calls] == [record["action_key"] + ":quote"]
    attempt, = patrol.store.list(WeComGroupOutbound.kind)
    assert attempt["status"] == ("failed" if result == "failed" else "unknown")
    patrol.channel.respond = None
    restart_without_replay(patrol, event, record)


def test_uncertain_mention_retains_submitted_quote_evidence_without_repeating_either_step(configured_patrol):
    patrol = configured_patrol
    patrol.configure()

    def respond(action):
        status = "submitted" if action["operation"] == "native_quote" else "unknown"
        return {"action": action, "status": status, "receipt_id": "offline:configured-" + action["operation"]}

    patrol.channel.respond = respond
    event, record, action = accepted_violation(patrol)
    outcome = action["outcome"]
    assert action["state"] == "unknown" and outcome["remediation_status"] == "partial"
    assert outcome["steps"]["quote"]["state"] == "submitted"
    assert outcome["steps"]["mention"]["state"] == "unknown"
    assert outcome["proof_level"] == "submission" and outcome["definitely_not_sent"] is False
    assert [call["operation"] for call in patrol.channel.calls] == ["native_quote", "native_mention"]
    attempts = {attempt["id"]: attempt for attempt in patrol.store.list(WeComGroupOutbound.kind)}
    assert attempts[record["action_key"] + ":quote"]["status"] == "submitted"
    assert attempts[record["action_key"] + ":mention"]["status"] == "unknown"
    patrol.channel.respond = None
    restart_without_replay(patrol, event, record)


@pytest.mark.parametrize("missing", ["native_quote", "native_mention"])
def test_each_enabled_segment_requires_its_own_explicit_capability(configured_patrol, missing):
    patrol = configured_patrol
    patrol.configure()
    patrol.channel.capabilities = lambda route: {"route": dict(ROUTE),
        "operations": [operation for operation in OPERATIONS if operation != missing]}
    event, record, action = accepted_violation(patrol)
    outcome = action["outcome"]
    blocked_step = "quote" if missing == "native_quote" else "mention"
    assert outcome["steps"][blocked_step]["state"] == "blocked"
    assert outcome["steps"][blocked_step]["reason"] == "native_capability_unverified"
    assert outcome["remediation_status"] == ("not_sent" if blocked_step == "quote" else "partial")
    assert [call["operation"] for call in patrol.channel.calls] == ([] if blocked_step == "quote" else ["native_quote"])
    restart_without_replay(patrol, event, record)


def test_process_interruption_after_durable_quote_submission_never_adds_a_late_mention(configured_patrol, monkeypatch):
    patrol = configured_patrol
    patrol.configure()
    original = patrol.trade.posting.outbound.attempt

    def interrupt_after_quote(key, identity, prepare):
        result = original(key, identity, prepare)
        if key.endswith(":quote"):
            assert result["status"] == "submitted"
            raise SystemExit("synthetic interruption between native segments")
        return result

    monkeypatch.setattr(patrol.trade.posting.outbound, "attempt", interrupt_after_quote)
    event = patrol.event()
    assert patrol.trade.ingest(event)["accepted"] is True
    with pytest.raises(SystemExit):
        patrol.run()
    record, = patrol.trade.state()["posting_compliance"]["records"]
    action = patrol.store.action(record["action_key"])
    assert action["state"] == "executing" and action["attempts"] == 1
    attempt, = patrol.store.list(WeComGroupOutbound.kind)
    assert (attempt["id"], attempt["status"]) == (record["action_key"] + ":quote", "submitted")
    patrol.clock.advance(121)
    restart_without_replay(patrol, event, record)
    assert patrol.store.action(record["action_key"])["state"] == "unknown"
    assert [call["operation"] for call in patrol.channel.calls] == ["native_quote"]
    durable = deepcopy(patrol.store.action(record["action_key"]))
    for _ in range(2):
        viewed = next(action for action in patrol.trade.state()["actions"] if action["action_key"] == record["action_key"])
        assert viewed["state"] == "unknown"
        assert viewed["outcome"]["remediation_status"] == "partial"
        assert viewed["outcome"]["steps"]["quote"]["state"] == "submitted"
        assert viewed["outcome"]["steps"]["mention"]["state"] == "not_sent"
        assert viewed["outcome"]["reply_plan"] == record["reply_plan"]
        assert viewed["outcome"]["receiver_visible"] is False
        assert patrol.trade.detail("action", record["action_key"])["outcome"] == viewed["outcome"]
        assert patrol.store.action(record["action_key"]) == durable
        assert [call["operation"] for call in patrol.channel.calls] == ["native_quote"]
