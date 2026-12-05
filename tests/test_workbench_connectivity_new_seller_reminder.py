"""Persistent native originals through full business runs and connected review."""

import copy
import http.client
import json
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from middle_platform.wecom_group_rules import BEIJING
from tests.test_scrm_wecom_group_native import CONTRACT, NativeHarness, native_http
from tests.test_seller_intake import ITEM_15, LINK_15, seller_intent
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, GROUP, wecom_workbench
from tests.test_workbench_connectivity_group_product_evidence import EvidenceCase


RULES = "/api/workbench/wecom-group-rules"


class NewSellerCase(EvidenceCase):
    def __init__(self, source, patch, directory, native, origin):
        self.native, self.origin = native, origin
        self.originals = []
        self.joined = int(source.trade.clock()) - 3600
        self.membership_epoch = "synthetic-membership-1"
        self.history_reads = []
        self.history_changes = {}
        self.history_hook = None
        self.history_transform = lambda proof: proof
        self.middle_allowed = True
        patch.setenv("MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_NEW_SELLER_ENABLED", "true")
        super().__init__(source, patch, directory)
        self.route = {"scope": self.settings.scope, "account_id": ACCOUNT, "binding_id": BINDING, "group_id": GROUP}

    def start(self):
        self.settings = replace(self.settings, send_enabled=True, wecom_group_native_enabled=True,
            wecom_group_native_url=self.origin, wecom_group_native_key_file=str(self.native.key_file),
            wecom_new_seller_native_enabled=self.middle_allowed)
        self.adapters["new_seller_reader"] = self.history_reader
        super().start()

    def history_reader(self, key):
        self.history_reads.append(copy.deepcopy(key))
        if self.history_hook:
            self.history_hook()
        source = {"domain": "synthetic", "dataset_id": "independent-seller-history",
                  "observed_at": int(self.clock())}
        interval = {"complete": True, "complete_from": self.joined, "complete_through": int(self.clock())}
        originals = [row for row in self.originals if row["occurred_at"] >= self.joined]
        proof = {"key": key, "current": True, "joined_at": self.joined, "membership_epoch": self.membership_epoch,
            "membership": {**source, "id": "synthetic-membership", "revision": self.membership_epoch},
            "originals": {**source, **interval, "id": "synthetic-original-history", "revision": str(len(originals)),
                "first_event_id": originals[0]["event_id"] if originals else None,
                "event_ids": [row["event_id"] for row in originals]},
            "claims": {**source, **interval, "id": "synthetic-claim-history", "revision": "claims-1"},
            "orders": {**source, **interval, "id": "synthetic-shipment-history", "revision": "orders-1"}}
        return self.history_transform({**proof, **copy.deepcopy(self.history_changes)})

    def rules(self):
        response = self.frontend.get(RULES)
        assert response.status_code == 200, response.text
        return response.json["routes"][0]

    def configure(self, *, copy_mode=None, **changes):
        current = self.rules()
        modes = {name: value["mode"] for name, value in current["reply_text"].items()}
        if copy_mode:
            modes["new_seller"] = copy_mode
        response = self.frontend.put(RULES + "/settings", headers=self.csrf, json={"route": self.route,
            "settings": {**current["settings"], **changes}, "expected_version": current["settings_version"],
            "expected_global_version": current["global_reply_version"], "reply_modes": modes})
        assert response.status_code == 200, response.text
        return response.json

    def activate(self, enabled=True):
        response = self.frontend.put(RULES + "/activation", headers=self.csrf,
            json={"route": self.route, "rule": "new_seller", "enabled": enabled})
        assert response.status_code == 200, response.text
        self.clock.advance(1)
        return response.json

    def publish(self, *, process=True):
        assert self.source.deliver_once() is False
        event_id, raw = self.submit_native(ITEM_15 + " " + LINK_15, reply_conversation_id=GROUP,
                                         clientMsgId=self.serial + 100001)
        self.originals.append({"event_id": event_id, "occurred_at": raw["data"]["send_time"]})
        self.deliver()
        if process:
            self.recognize([seller_intent(source_message_ids=[event_id])])
        return event_id, raw

    def record(self, event_id):
        return next(row for row in self.rules()["new_seller_records"] if row["trigger"]["event_id"] == event_id)

    def day(self, number, *, hour=10, minute=0, second=0):
        initial = datetime.fromtimestamp(self.originals[0]["occurred_at"], BEIJING)
        self.clock.now = (initial.replace(hour=hour, minute=minute, second=second)
                          + timedelta(days=number - 1)).timestamp()


@pytest.fixture
def reminder(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NewSellerCase(source, patch, tmp_path, native, origin)
        case.configure(work_start="00:00", work_end="24:00")
        case.activate()
        case.first_id, case.first_raw = case.publish()
        yield case


def test_connected_full_new_seller_uses_current_post_copy_and_durable_native_receipt(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NewSellerCase(source, patch, tmp_path, native, origin)
        configured = case.configure(new_seller_gap_days=3, new_seller_last_day=10,
            work_start="00:00", work_end="24:00", new_seller_text="请关注这位新卖家的当前商品。", copy_mode="override")
        assert not case.rules()["activation"] and native.calls == []
        case.activate()
        first_id, _ = case.publish()
        assert case.record(first_id)["day"] == 1 and native.calls == []
        case.day(4)
        trigger_id, raw = case.publish()
        row = case.record(trigger_id)
        assert row["status"] == "submitted", (row["reason"], row["gaps"], row.get("receipt"))
        request, = native.calls
        assert request["purpose"] == request["decision"]["kind"] == "new_seller"
        assert request["decision"]["trigger_event_id"] == trigger_id
        assert request["decision"]["first_event_id"] == first_id
        assert request["decision"]["membership_epoch"] == "synthetic-membership-1"
        assert request["decision"]["window"] == {"first_day": 4, "last_day": 10}
        assert request["decision"]["day"] == 4
        assert request["decision"]["settings_version"] == configured["settings_version"]
        assert request["action"]["quote"] == {"event_id": trigger_id, "message_id": raw["data"]["server_id"],
            "sender_id": raw["data"]["sender"], "text": raw["data"]["content"]}
        assert request["action"]["text"] == "请关注这位新卖家的当前商品。"
        assert request["action"]["mention_member_ids"] == [] and request["action"]["operation"] == "native_quote"
        assert row["membership"]["membership_epoch"] == "synthetic-membership-1"
        assert row["coverage"]["originals"]["id"] == "synthetic-original-history"
        assert row["coverage"]["claims"]["id"] == "synthetic-claim-history"
        assert row["coverage"]["orders"]["id"] == "synthetic-shipment-history"
        assert row["reply_text"] == configured["reply_text"]["new_seller"]
        assert row["text"] == request["action"]["text"] and row["contract"] == CONTRACT
        assert row["receipt"]["receiver_visible"] is False
        assert native.inspect(request)[1]["status"] == "submitted"
        before = copy.deepcopy(row)
        case.case.worker()
        case.start()
        case.case.worker()
        assert case.record(trigger_id) == before and len(native.calls) == 1
        assert len(source.rows("messages")) == len(source.rows("middle_platform_source_outbox")) == 2
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("problem", ["missing", "timeout"])
def test_verified_shipment_remains_visible_when_membership_history_cannot_be_read(reminder, problem):
    case = reminder
    case.clock.advance(3)
    case.proof = {"orders": [{"order_id": "independent-shipment", "product_id": "phone-evidence",
        "status": "shipped", "occurred_at": int(case.clock())}]}
    original = case.post(case.first_id)
    checked = case.recheck(original)
    assert checked.status_code == 200 and checked.json["first_sale"]["state"] == "confirmed"
    case.proof = {"orders": []}
    if problem == "missing":
        case.history_transform = lambda _proof: None
    else:
        def unavailable():
            raise TimeoutError("synthetic history unavailable")
        case.history_hook = unavailable
    case.day(4)
    trigger_id, _ = case.publish()
    row = case.record(trigger_id)
    assert row["reason"] == "first_sale_confirmed", row
    assert row["first_sale"]["evidence"]["kind"] == "shipment"
    assert row["first_sale"]["evidence"]["order_id"] == "independent-shipment"
    assert row["status"] == "not_sent" and case.native.calls == []


def test_runtime_distinguishes_new_seller_transport_permission_and_formal_evidence(reminder):
    case = reminder
    case.day(4)
    trigger_id, _ = case.publish()
    assert case.record(trigger_id)["status"] == "submitted"
    runtime = case.state()["readiness"]["runtime"]
    seller = runtime["modules"]["new_seller"]
    assert seller["switch_on"] is True and seller["groups"] == [GROUP]
    assert seller["dependencies"]["native_quote_channel"]["adapter_loaded"] is True
    assert seller["dependencies"]["native_quote_channel"]["deployment_configured"] is True
    assert seller["dependencies"]["seller_history"]["adapter_loaded"] is True
    assert {"new_seller_contract", "seller_history_contract"} <= set(seller["missing"])
    assert runtime["native_channel"]["purposes"] == ["first_lookup_empty", "new_seller"]
    assert runtime["verification"]["live"] == "not_verified"
    assert case.origin not in str(runtime) and str(case.native.key_file) not in str(runtime)


@pytest.mark.parametrize("day,hour,minute,send", [(3, 10, 0, False), (3, 23, 59, False),
    (4, 0, 0, True), (14, 23, 58, True), (15, 0, 0, False)])
def test_native_reminder_consumes_beijing_natural_day_window(reminder, day, hour, minute, send):
    case = reminder
    assert case.record(case.first_id)["reason"] == "first_post"
    case.day(day, hour=hour, minute=minute)
    trigger_id, _ = case.publish()
    row = case.record(trigger_id)
    assert row["day"] == day and row["window"] == {"first_day": 4, "last_day": 14}
    assert row["status"] == ("submitted" if send else "not_sent")
    assert len(case.native.calls) == int(send)
    if send:
        assert case.native.calls[0]["decision"]["day"] == day
        assert case.native.calls[0]["action"]["quote"]["event_id"] == trigger_id
    else:
        assert row["reason"] == "outside_new_seller_days"


@pytest.mark.parametrize("failure,gap", [
    ("missing", "membership_source_unavailable"), ("foreign-key", "membership_identity_unverified"),
    ("joined-bool", "join_time_unverified"), ("no-epoch", "membership_epoch_unverified"),
    ("not-current", "membership_not_current"), ("missing-membership-source", "membership_source_unavailable"),
    ("unknown-original", "original_set_unverified"), ("no-first", "first_original_unverified"),
    ("originals", "original_history_uncovered"), ("claims", "claims_uncovered"),
    ("orders", "shipment_history_uncovered"), ("stale-source", "claims_uncovered"),
    ("wrong-join-boundary", "shipment_history_uncovered")])
def test_authoritative_history_gaps_are_separate_and_never_replay_after_recovery(reminder, failure, gap):
    case = reminder

    def unavailable(proof):
        if failure == "missing":
            return None
        if failure == "foreign-key":
            proof["key"] = {**proof["key"], "merchant_id": "another-seller"}
        elif failure == "joined-bool":
            proof["joined_at"] = True
        elif failure == "no-epoch":
            proof["membership_epoch"] = ""
        elif failure == "not-current":
            proof["current"] = False
        elif failure == "missing-membership-source":
            proof.pop("membership")
        elif failure == "unknown-original":
            proof["originals"]["event_ids"].append("independent-original-not-accepted-here")
        elif failure == "no-first":
            proof["originals"]["first_event_id"] = None
        elif failure == "stale-source":
            proof["claims"]["observed_at"] -= 60
        elif failure == "wrong-join-boundary":
            proof["orders"]["complete_from"] += 1
        else:
            proof[failure]["complete"] = False
        return proof

    case.history_transform = unavailable
    case.day(4)
    trigger_id, _ = case.publish()
    before = case.record(trigger_id)
    assert before["status"] == "not_sent" and gap in before["gaps"], before
    assert case.native.calls == []
    case.history_transform = lambda proof: proof
    case.configure()
    case.case.worker()
    case.start()
    case.case.worker()
    assert case.record(trigger_id) == before and case.native.calls == []
    new_id, _ = case.publish()
    assert case.record(new_id)["status"] == "submitted" and len(case.native.calls) == 1


@pytest.mark.parametrize("side", ["middle", "scrm"])
def test_first_lookup_permission_never_authorizes_new_seller_and_old_post_is_not_retried(reminder, side):
    case = reminder
    assert case.native.capabilities()[0] == 200
    if side == "middle":
        case.middle_allowed = False
        case.start()
    else:
        case.patch.delenv("MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_NEW_SELLER_ENABLED")
    case.day(4)
    trigger_id, _ = case.publish()
    prior = case.record(trigger_id)
    assert prior["status"] == "not_sent" and case.native.calls == []
    assert case.native.capabilities()[0] == 200
    case.middle_allowed = True
    case.patch.setenv("MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_NEW_SELLER_ENABLED", "true")
    case.start()
    case.case.worker()
    assert case.record(trigger_id) == prior and case.native.calls == []
    new_id, _ = case.publish()
    assert case.record(new_id)["status"] == "submitted" and len(case.native.calls) == 1


@pytest.mark.parametrize("change,reason", [("text", "new_seller_text_changed"),
    ("activation", "activation_changed"), ("membership-epoch", "new_seller_evidence_changed"),
    ("stock", "trigger_not_recommendable"), ("member", "membership_identity_unverified"),
    ("route", "route_epoch_changed"), ("paused", "automatic_paused_or_disabled")])
def test_prepare_rechecks_read_time_changes_against_the_original_planned_action(reminder, change, reason):
    case = reminder
    expected_read = len(case.history_reads) + 3

    def change_at_prepare():
        if len(case.history_reads) != expected_read:
            return
        if change == "text":
            case.configure(new_seller_text="读取期间修改的新卖家正文", copy_mode="override")
        elif change == "activation":
            case.activate(False)
            case.activate()
        elif change == "membership-epoch":
            case.membership_epoch = "synthetic-membership-2"
        elif change == "member":
            case.patch.setattr(case.backend, "resolve_member", lambda *_args: {"approved": False})
        elif change == "route":
            path = "/api/workbench/wecom-group-whitelist"
            current = case.frontend.get(path).json
            response = case.frontend.put(path, headers=case.csrf, json={"expected_version": current["version"],
                "route_revision": current["route_revision"], "selections": [{"route": case.route, "category": "off"}]})
            assert response.status_code == 200, response.text
        elif change == "paused":
            response = case.frontend.post("/api/workbench/controls", headers=case.csrf,
                json={"scope_type": "global", "scope_id": "all", "paused": True, "reason": "合成送前暂停"})
            assert response.status_code == 200, response.text
        else:
            case.clock.advance(1)
            case.proof = {"availability": "off_shelf"}

    case.history_hook = change_at_prepare
    case.day(4)
    trigger_id, _ = case.publish()
    row = case.record(trigger_id)
    assert row["status"] == "not_sent" and row["reason"] == reason, row
    assert case.native.calls == [] and case.case.messenger.sends == []


def test_accepted_exact_claim_suppresses_new_seller_before_claim_batch_is_processed(reminder):
    case = reminder
    expected_read = len(case.history_reads) + 3
    claims = []

    def accept_claim_at_prepare():
        if len(case.history_reads) != expected_read:
            return
        claim_id, _ = case.submit_native("1", sender="independent-buyer", reply_conversation_id=GROUP,
            quote={"fields": [{"number": 2, "utf8": str(case.first_raw["data"]["clientMsgId"])}], "display_text": "1"})
        case.deliver()
        claims.append(claim_id)
        assert case.detail("batch", case.source.receipts[-1]["batch_id"])["state"] == "waiting"

    case.history_hook = accept_claim_at_prepare
    case.day(4)
    trigger_id, _ = case.publish()
    row = case.record(trigger_id)
    assert row["status"] == "not_sent" and row["reason"] == "transaction_claimed", row
    assert row["first_sale"]["evidence"]["kind"] == "claim"
    assert row["first_sale"]["evidence"]["event_id"] == claims[0]
    assert row["first_sale"]["evidence"]["source"] == "wecom_native_quote"
    assert case.native.calls == [] and case.case.messenger.sends == []
    case.history_hook = None
    case.history_transform = lambda _proof: None
    case.proof = {"orders": []}
    next_id, _ = case.publish()
    assert case.record(next_id)["reason"] == "transaction_claimed"
    assert case.native.calls == []


@pytest.mark.parametrize("outcome", ["submitted", "failed", "timeout", "wrong-echo"])
def test_submitted_failed_unknown_keep_seller_quota_across_rejoin_and_restart(reminder, outcome):
    case = reminder
    if outcome == "timeout":
        case.native.outcome = TimeoutError("synthetic provider timeout")
    elif outcome == "wrong-echo":
        verify = case.native.scrm.WECOM_NATIVE_QUOTE_VERIFIER

        def wrong_echo(raw, session, request):
            verdict = verify(raw, session, request)
            return {**verdict, "request": {**request, "purpose": "first_lookup_empty"}}

        case.patch.setattr(case.native.scrm, "WECOM_NATIVE_QUOTE_VERIFIER", wrong_echo)
    else:
        case.native.outcome = outcome
    case.day(4)
    trigger_id, _ = case.publish()
    row = case.record(trigger_id)
    assert row["status"] == (outcome if outcome in ("submitted", "failed") else "unknown"), row
    assert len(case.native.calls) == 1
    case.membership_epoch = "synthetic-membership-rejoined"
    case.joined = int(case.clock())
    case.start()
    next_id, _ = case.publish()
    assert case.record(next_id)["reason"] == "seller_attempt_already_reserved"
    assert len(case.native.calls) == 1 and case.record(trigger_id)["status"] == row["status"]


@pytest.mark.parametrize("interrupted", [False, True])
def test_original_new_seller_action_survives_lost_ack_or_main_interrupt_and_get_only_recovery(reminder, interrupted):
    case = reminder
    case.day(4)
    trigger_id, _ = case.publish(process=False)
    getresponse = http.client.HTTPConnection.getresponse
    methods = []

    def lose_ack(connection):
        result = getresponse(connection)
        methods.append(connection._method)
        if connection._method == "POST":
            result.close()
            if interrupted:
                raise KeyboardInterrupt
            raise TimeoutError("synthetic acknowledgement lost after durable SCRM acceptance")
        return result

    with case.patch.context() as lost:
        lost.setattr(http.client.HTTPConnection, "getresponse", lose_ack)
        if interrupted:
            with pytest.raises(KeyboardInterrupt):
                case.recognize([seller_intent(source_message_ids=[trigger_id])])
        else:
            case.recognize([seller_intent(source_message_ids=[trigger_id])])
    prior = case.record(trigger_id)
    assert prior["status"] == "unknown" and methods.count("POST") == len(case.native.calls) == 1
    original = copy.deepcopy(case.native.calls[0])
    assert prior["quote"] == original["action"]["quote"] and prior["decision"] == original["decision"]
    case.configure(new_seller_text="重启后修改正文", copy_mode="override")
    case.patch.delenv("MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_NEW_SELLER_ENABLED")
    for attribute in ("WECOM_NATIVE_QUOTE_SENDER", "WECOM_NATIVE_QUOTE_VERIFIER", "WECOM_NATIVE_QUOTE_CONTRACT"):
        case.patch.setattr(case.native.scrm, attribute, None)
    case.native.set_state(binding_id="rebound-after-original-acceptance")
    case.middle_allowed = False
    case.start()
    request = http.client.HTTPConnection.request
    recovered_methods = []

    def get_only(connection, method, *arguments, **options):
        recovered_methods.append(method)
        assert method == "GET"
        return request(connection, method, *arguments, **options)

    with case.patch.context() as recovery:
        recovery.setattr(http.client.HTTPConnection, "request", get_only)
        case.case.worker()
    row = case.record(trigger_id)
    assert row["status"] == "submitted" and recovered_methods == ["GET"]
    assert row["quote"] == prior["quote"] and row["text"] == prior["text"]
    assert row["decision"] == prior["decision"] and row["contract"] == prior["contract"]
    assert len(case.native.calls) == 1 and case.case.messenger.sends == []


def test_new_seller_machine_decision_is_strict_and_existing_request_survives_permission_revocation(reminder):
    case = reminder
    case.day(4)
    trigger_id, _ = case.publish()
    original, = case.native.calls
    invalid = [{"day": True}, {"settings_version": True}, {"membership_epoch": "bad epoch"},
        {"first_event_id": trigger_id}, {"trigger_event_id": case.first_id}, {"evidence_revision": "b" * 63},
        {"window": {"first_day": 5, "last_day": 14}}, {"window": {"first_day": 4, "last_day": 15}},
        {"reply_text_version": {"group": True, "global": None}}, {"reply_text_version": {"group": 1, "global": -1}},
        {"extra": "forbidden"}]
    for index, changes in enumerate(invalid):
        request = copy.deepcopy(original)
        request["action"]["action_key"] = format(index + 1, "064x")
        request["decision"].update(changes)
        assert case.native.request("POST", request) == (400, {"error": "native_quote_invalid_fields"})
        assert case.native.inspect(request) == (404, {"error": "native_quote_not_found"})
    receipt = case.native.inspect(original)
    assert receipt[0] == 200 and receipt[1]["status"] == "submitted"
    case.patch.delenv("MIDDLE_PLATFORM_WECOM_GROUP_NATIVE_NEW_SELLER_ENABLED")
    assert case.native.capabilities(purpose="new_seller") == (403, {"error": "native_quote_purpose_not_supported"})
    assert case.native.capabilities()[0] == 200
    assert case.native.inspect(original) == case.native.request("POST", original) == receipt
    changed = copy.deepcopy(original)
    changed["decision"]["membership_epoch"] = "another-epoch"
    assert case.native.request("POST", changed) == (409, {"error": "native_quote_action_conflict"})
    assert len(case.native.calls) == 1


@pytest.mark.parametrize("change", ["unchanged", "rejoin", "history-revision"])
def test_history_is_rechecked_after_later_prepare_product_reads(reminder, change):
    case = reminder
    case.day(4)
    trigger_id, _ = case.publish(process=False)
    changes = []
    expected_read = len(case.history_reads) + 2

    def alter_history_during_later_product_read():
        if len(case.history_reads) < expected_read or changes:
            return
        case.clock.advance(1)
        if change == "rejoin":
            case.joined = int(case.clock())
            case.membership_epoch = "synthetic-membership-rejoined-during-product-read"
        elif change == "history-revision":
            case.history_transform = lambda proof: {**proof, "orders": {**proof["orders"], "revision": "orders-after-read"}}
        changes.append(change)

    case.during_read = alter_history_during_later_product_read
    case.recognize([seller_intent(source_message_ids=[trigger_id])])
    row = case.record(trigger_id)
    assert changes == [change]
    assert row["status"] == ("submitted" if change == "unchanged" else "not_sent"), row
    assert len(case.native.calls) == int(change == "unchanged")
    if change != "unchanged":
        assert row["reason"] == "new_seller_evidence_changed"
        assert row["decision"]["membership_epoch"] == "synthetic-membership-1"
