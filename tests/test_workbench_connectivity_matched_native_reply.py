"""Persistent SCRM originals and standard full native matched recommendations."""

import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
from dataclasses import replace

import pytest

from middle_platform.recognition import TradeRecognizer
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.server import create_app
from middle_platform.wecom_group_channel import ScrmWeComGroupChannel
from tests.test_seller_intake import ITEM_15, seller_intent
from tests.test_scrm_wecom_group_native import CONTRACT, PREFIX, NativeHarness, native_http
from tests.test_wecom_workbench_ingress import GROUP, wecom_workbench
from tests.test_workbench_connectivity_first_lookup import NativeFirstLookupCase


MATCHED_CONTRACT = {**CONTRACT, "source": "synthetic-matched-provider", "version": "matched-v1"}


class MatchedHarness(NativeHarness):
    def __init__(self, source, patch, directory):
        super().__init__(source, patch, directory)
        patch.setenv(PREFIX + "MATCHED_ENABLED", "true")
        patch.setattr(self.scrm, "WECOM_NATIVE_MATCHED_SENDER", self.send_provider, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_MATCHED_VERIFIER", self.verify_provider, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_MATCHED_CONTRACT", MATCHED_CONTRACT, raising=False)
        self.outcomes = []
        self.provider_hook = None

    def send_provider(self, session, request):
        self.calls.append(copy.deepcopy(request))
        if self.provider_hook:
            self.provider_hook(request)
        outcome = self.outcomes.pop(0) if self.outcomes else self.outcome
        if isinstance(outcome, BaseException):
            raise outcome
        return {"request": copy.deepcopy(request), "client_id": session[0], "contract": MATCHED_CONTRACT,
            "status": outcome, "receipt_id": "synthetic-matched-receipt:" + request["action"]["action_key"]}

    def verify_provider(self, raw, session, request):
        if (isinstance(raw, dict) and raw.get("request") == request and raw.get("client_id") == session[0]
                and raw.get("contract") == MATCHED_CONTRACT):
            return raw


class MatchedCase(NativeFirstLookupCase):
    def __init__(self, *args, **kwargs):
        self.members = ["fixture-buyer", "fixture-seller"]
        self.middle_reads, self.mapping_reads, self.scrm_reads = [], [], []
        self.middle_hook = self.mapping_hook = self.scrm_hook = None
        self.target_version, self.mapping_version = "v1", "v1"
        self.mapping_changes = {}
        self.permissions = {}
        self.products = {}
        super().__init__(*args, **kwargs)
        self.patch.setattr(self.native.scrm, "WECOM_NATIVE_MATCHED_TARGET_READER", self.read_scrm, raising=False)

    def start(self):
        self.settings = replace(self.settings, send_enabled=self.send_enabled, wecom_group_native_enabled=True,
            wecom_group_native_url=self.origin, wecom_group_native_key_file=str(self.native.key_file),
            wecom_matched_native_enabled=True)
        self.backend.data_source = "synthetic"
        self.patch.setattr(self.backend, "resolve_member", self.resolve_member)
        self.adapters.update(group_rule_catalog=self.catalog, group_rule_reply=self.reply_reader)
        self.case.application = create_app(self.settings, notifications=self.case.notifications,
            trade_adapters=self.adapters, native_target_reader=self.read_middle)
        self.case.settings, self.case.client = self.settings, self.case.application.test_client()
        self.case.service = self.case.application.extensions["trade_service"]
        self.case.store = self.case.service.store
        self.case.login()
        assert type(self.case.service.recognizer) is TradeRecognizer
        assert self.case.service.clock is self.clock

    def source_proof(self, identity, version="v1"):
        return {"id": identity, "domain": "synthetic", "version": version,
            "dataset_id": identity + "-dataset", "observed_at": self.clock()}

    def submit_native(self, text, **metadata):
        assert self.source.deliver_once() is False
        return super().submit_native(text, **metadata)

    def reader(self, key):
        return {**super().reader(key), "product_id": self.products.get(key["short_link"], "phone-evidence")}

    def catalog(self, route, posts):
        result = super().catalog(route, posts)
        for post in posts:
            result["products"][post["event_id"]]["product_id"] = self.products.get(post["short_link"], "phone-evidence")
        return result

    def offer(self, product_id):
        link = "https://goods.invalid/" + product_id
        self.products[link] = product_id
        event_id, raw = self.submit_native("  " + ITEM_15 + "\n" + link + "  ", sender="fixture-seller",
            reply_conversation_id=GROUP, clientMsgId=self.serial + 100001)
        self.deliver()
        self.recognize([seller_intent(source_message_ids=[event_id], source_links=[link])])
        return self.post(event_id), raw

    def decide_lookup(self, purchase):
        self.clock.now = max(self.clock(), purchase["lookup_wait"]["due_at"])
        self.case.service.group_rules.run()
        assert self.record(purchase)["state"] == "matched"

    def complete_lookup(self, purchase):
        self.decide_lookup(purchase)
        self.case.service.group_replies.run()
        return self.record(purchase)["first_reply"]

    def resolve_member(self, member_id, group_id):
        self.mapping_reads.append(member_id)
        if self.mapping_hook:
            self.mapping_hook(member_id)
        return {"scope": self.native.route["scope"], "group_id": group_id, "wechat_id": member_id,
            "approved": True, "member_role": "merchant", "merchant_id": member_id, "data_source": "synthetic",
            "identity_source": {**self.source_proof("business-identity", self.mapping_version), "current": True},
            **self.mapping_changes.get(member_id, {})}

    def target_proof(self, route):
        members = [{"member_id": member, "membership_id": "membership:" + member, "nickname": "同名商户",
            "current": True, "verified": True} for member in self.members]
        return {"route": copy.deepcopy(route), "roster": {"source": self.source_proof("current-roster", self.target_version),
            "current": True, "complete": True, "members": members}, "mentions": {
            "source": self.source_proof("mention-permissions", self.target_version), "current": True,
            "permission_checked": True, "members": [{"member_id": member["member_id"],
                "membership_id": member["membership_id"], "mentionable": self.permissions.get(member["member_id"], True)} for member in members]}}

    def read_middle(self, route):
        self.middle_reads.append(copy.deepcopy(route))
        if self.middle_hook:
            self.middle_hook()
        return self.target_proof(route)

    def read_scrm(self, route):
        self.scrm_reads.append(copy.deepcopy(route))
        if self.scrm_hook:
            self.scrm_hook()
        return self.target_proof(route)


def test_standard_full_matched_quotes_seller_and_mentions_buyer_in_one_native_action(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        assert source.deliver_once() is False
        original, raw = case.arrival(midnight=False)
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        for event_id in (original["event_id"], purchase["event_id"]):
            accepted = case.case.store.event_record(event_id)["payload"]
            assert accepted.get("delivery_mode") != "recovery", accepted
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        current = case.record(purchase)
        assert current["state"] == "matched"
        assert current["first_reply"]["status"] == "submitted", current["first_reply"]
        action, = current["first_reply"]["actions"]
        request, = native.calls
        assert request["purpose"] == "first_lookup_matched"
        assert request["action"]["operation"] == "native_mention_and_quote"
        assert request["action"]["mention_member_ids"] == [purchase["sender_id"]]
        assert request["action"]["quote"] == {"event_id": original["event_id"], "message_id": original["message_id"],
            "sender_id": "fixture-seller", "text": raw["data"]["content"]}
        assert request["action"]["route"]["group_id"] == GROUP
        assert request["action"]["text"] == current["first_reply_gate"]["text"]
        assert action["quote"] == request["action"]["quote"] and action["contract"] == MATCHED_CONTRACT
        assert action["receiver_visible"] is False
        assert native.inspect(request)[1]["status"] == "submitted"
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("products,selected", [(["one"], [0]), (["one", "two"], [1, 0]),
    (["one", "two", "three"], [2, 1, 0]), (["fourth", "third", "second", "latest", "latest"], [4, 2, 1])])
def test_latest_one_two_three_distinct_products_freeze_complete_native_originals(wecom_workbench, tmp_path, products, selected):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        originals = [case.offer(product) for product in products]
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        reply = case.complete_lookup(purchase)
        assert reply["status"] == "submitted", reply
        assert [call["action"]["quote"]["event_id"] for call in native.calls] == [originals[index][0]["event_id"] for index in selected]
        for call, index in zip(native.calls, selected):
            assert call["action"]["quote"]["text"] == originals[index][1]["data"]["content"]
            assert call["action"]["mention_member_ids"] == [purchase["sender_id"]]
            assert call["decision"]["target"]["merchant_id"] == purchase["merchant_id"]
        before = copy.deepcopy(reply)
        reads = (len(case.middle_reads), len(case.mapping_reads), len(case.scrm_reads))
        case.rules()
        case.rules()
        case.case.worker()
        assert case.record(purchase)["first_reply"] == before and len(native.calls) == len(selected)
        assert reads == (len(case.middle_reads), len(case.mapping_reads), len(case.scrm_reads))
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


def test_new_original_after_decision_is_selected_before_first_persistent_plan(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("older")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.decide_lookup(purchase)
        newer, _ = case.offer("newer")
        assert native.calls[0]["action"]["quote"]["event_id"] == newer["event_id"]
        assert [action["product_id"] for action in case.record(purchase)["first_reply"]["actions"]] == ["newer", "older"]


@pytest.mark.parametrize("change", ["unapproved", "unknown", "ambiguous_unapproved", "missing_reader", "technical_version",
    "mapping_version", "technical_reordered", "observed_forward"])
def test_full_target_rounds_reject_changed_sources_and_keep_order_time_positives(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.decide_lookup(purchase)
        if change == "unapproved":
            case.mapping_changes["fixture-buyer"] = {"approved": False}
        elif change == "unknown":
            case.mapping_changes["fixture-seller"] = {"identity_source": None}
        elif change == "ambiguous_unapproved":
            case.mapping_changes["fixture-seller"] = {"approved": False, "merchant_id": "fixture-buyer"}
        elif change == "missing_reader":
            patch.setattr(case.case.service.group_replies.outbound.channel, "target_reader", None)
        else:
            reads = []

            def mutate():
                reads.append(True)
                if len(reads) != 2:
                    return
                if change == "technical_version":
                    case.target_version = "v2"
                elif change == "mapping_version":
                    case.mapping_version = "v2"
                elif change == "technical_reordered":
                    case.members.reverse()
                else:
                    case.clock.advance(1)

            case.middle_hook = mutate
        case.case.service.group_replies.run()
        reply = case.record(purchase)["first_reply"]
        positive = change in {"technical_reordered", "observed_forward"}
        assert reply["status"] == ("submitted" if positive else "not_sent"), reply
        assert len(native.calls) == int(positive)


@pytest.mark.parametrize("missing", ["permission", "sender", "verifier", "contract", "reader", "quote_only"])
def test_matched_requires_independent_purpose_provider_and_target_reader(wecom_workbench, tmp_path, missing):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        if missing == "permission":
            patch.setenv(PREFIX + "MATCHED_ENABLED", "false")
        elif missing == "quote_only":
            case.settings = replace(case.settings, wecom_matched_native_enabled=False)
            patch.setattr(case.case.service.group_replies.outbound.channel, "settings", case.settings)
        else:
            field = {"reader": "TARGET_READER"}.get(missing, missing.upper())
            patch.setattr(native.scrm, "WECOM_NATIVE_MATCHED_" + field, None)
        reply = case.complete_lookup(purchase)
        assert reply["status"] == "not_sent" and native.calls == []
        assert case.case.messenger.sends == [] and source.rows("middle_platform_outbound") == []


def test_partial_receipts_are_per_item_and_never_resubmit_the_batch(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    native.outcomes = ["submitted", "failed", RuntimeError("synthetic provider interrupted")]
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        for product in ("one", "two", "three"):
            case.offer(product)
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        reply = case.complete_lookup(purchase)
        assert [action["status"] for action in reply["actions"]] == ["submitted", "failed", "unknown"]
        assert reply["status"] == "mixed" and len(native.calls) == 3
        reads = (len(case.middle_reads), len(case.mapping_reads), len(case.scrm_reads))
        patch.setattr(native.scrm, "WECOM_NATIVE_MATCHED_TARGET_READER", None)
        patch.setattr(native.scrm, "WECOM_NATIVE_MATCHED_SENDER", None)
        case.start()
        case.case.worker()
        assert case.record(purchase)["first_reply"] == reply
        assert reads == (len(case.middle_reads), len(case.mapping_reads), len(case.scrm_reads))
        assert len(native.calls) == 3


def test_machine_rejects_target_member_not_bound_to_persistent_purchase_sender(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        assert case.complete_lookup(purchase)["status"] == "submitted"
        request = copy.deepcopy(native.calls[0])
        request["action"]["action_key"] = hashlib.sha256(b"synthetic-forged-buyer").hexdigest()
        request["action"]["mention_member_ids"] = ["fixture-seller"]
        request["decision"]["target"].update(merchant_id="fixture-seller", member_id="fixture-seller",
            membership_id="membership:fixture-seller")
        status, result = native.request("POST", request)
        assert (status, result) == (403, {"error": "native_matched_purchase_source_unverified"})
        assert len(native.calls) == 1


@pytest.mark.parametrize("change", ["copy", "conditions", "paused", "activation", "route", "late_reply", "claimed"])
def test_business_is_rechecked_after_capability_and_target_reads(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)

    def reply_reader(event, original):
        return {"event_id": event["event_id"], "target_event_id": original["event_id"],
            "source": "synthetic-native-reply", "product": {**case.specification, "status": "available"}}

    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin, reply_reader=reply_reader)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        _, original_raw = case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, raw = case.purchase()
        case.decide_lookup(purchase)
        changes = []

        def mutate():
            if changes:
                return
            changes.append(True)
            if change == "copy":
                case.configure(matched_text="请核对这条本群原帖。")
            elif change == "conditions":
                demand = case.detail("demand", purchase["demand_id"])
                response = case.frontend.post("/api/matters/demand/" + demand["id"] + "/decisions", headers=case.csrf,
                    json={"decision": "correct", "expected_version": demand["_version"], "reason": "合成条件变更",
                        "filters": {"model": "iPhone 15 Pro", "capacity": "512G"}})
                assert response.status_code == 200, response.text
            elif change == "paused":
                response = case.frontend.post("/api/workbench/controls", headers=case.csrf,
                    json={"scope_type": "global", "scope_id": "all", "paused": True, "reason": "合成暂停"})
                assert response.status_code == 200, response.text
            elif change == "activation":
                case.activate(rule="purchase_lookup", enabled=False)
            elif change == "route":
                path = "/api/workbench/wecom-group-whitelist"
                current = case.frontend.get(path).json
                response = case.frontend.put(path, headers=case.csrf, json={"expected_version": current["version"],
                    "route_revision": current["route_revision"], "selections": [{"route": case.route, "category": "off"}]})
                assert response.status_code == 200, response.text
            elif change == "late_reply":
                body = "我有符合条件的两台手机"
                case.submit_native(body, sender="fixture-seller", reply_conversation_id=GROUP,
                    quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": body})
                case.deliver()
            else:
                case.submit_native("1", reply_conversation_id=GROUP,
                    quote={"fields": [{"number": 2, "utf8": str(original_raw["data"]["clientMsgId"])}], "display_text": "1"})
                case.deliver()

        case.middle_hook = mutate
        case.case.service.group_replies.run()
        reply = case.record(purchase)["first_reply"]
        assert reply["status"] == "not_sent" and native.calls == [], reply


def test_persistent_plan_never_reselects_after_interruption_or_fills_missing_actions(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        for product in ("one", "two", "three"):
            case.offer(product)
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.decide_lookup(purchase)
        outbound = case.case.service.group_replies.outbound

        def interrupt(*_args, **_kwargs):
            raise KeyboardInterrupt("synthetic process interruption before action reservation")

        with patch.context() as interrupted:
            interrupted.setattr(outbound, "attempt", interrupt)
            with pytest.raises(KeyboardInterrupt):
                case.case.service.group_replies.run()
        frozen = copy.deepcopy(case.record(purchase)["first_reply"])
        assert [action["product_id"] for action in frozen["actions"]] == ["three", "two", "one"]
        assert {action["reason"] for action in frozen["actions"]} == {"plan_not_completed"}
        case.offer("newer")
        case.start()
        case.case.worker()
        assert case.record(purchase)["first_reply"] == frozen and native.calls == []


def test_interrupted_transport_reconciles_only_original_get_after_restart(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    calls, interrupt = [], [True]
    original_request = ScrmWeComGroupChannel._request

    def request(channel, body, *, submit=False):
        calls.append(("POST" if submit else "GET", copy.deepcopy(body)))
        result = original_request(channel, body, submit=submit)
        if submit and interrupt[0]:
            interrupt[0] = False
            raise KeyboardInterrupt("synthetic interruption after durable provider receipt")
        return result

    patch.setattr(ScrmWeComGroupChannel, "_request", request)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.decide_lookup(purchase)
        with pytest.raises(KeyboardInterrupt):
            case.case.service.group_replies.run()
        before = case.record(purchase)["first_reply"]["actions"][0]
        assert before["status"] == "unknown" and len(native.calls) == 1
        patch.setattr(native.scrm, "WECOM_NATIVE_MATCHED_TARGET_READER", None)
        patch.setattr(native.scrm, "WECOM_NATIVE_MATCHED_SENDER", None)
        native.set_state(binding_id="synthetic-rebound")
        case.members.clear()
        case.start()
        marker = len(calls)
        case.case.worker()
        after = case.record(purchase)["first_reply"]["actions"][0]
        assert after["status"] == "submitted" and after["id"] == before["id"]
        assert after["decision"] == before["decision"] and len(native.calls) == 1
        assert calls[marker:] == [("GET", {**native.route, "action_key": before["id"]})]


def test_concurrent_existing_runner_reserves_one_plan_and_one_submission(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.decide_lookup(purchase)
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(lambda _index: case.case.service.group_replies.run(), range(2)))
        assert case.record(purchase)["first_reply"]["status"] == "submitted" and len(native.calls) == 1


def test_matched_readiness_keeps_independent_contract_and_arrival_permission_missing(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        assert case.complete_lookup(purchase)["status"] == "submitted"
        runtime = case.state()["readiness"]["runtime"]
        matched = runtime["modules"]["first_reply"]["functions"]["matched_recommendations"]
        assert matched["dependencies"]["native_mention_quote_channel"]["adapter_loaded"] is True
        assert matched["dependencies"]["matched_target_reader"]["adapter_loaded"] is True
        assert matched["missing"] == ["first_lookup_matched_contract"]
        assert runtime["modules"]["arrivals"]["dependencies"]["native_mention_quote_channel"]["adapter_loaded"] is False


@pytest.mark.parametrize("change", ["member", "permission", "contract", "purchase_handoff"])
def test_scrm_rechecks_target_source_and_contract_after_durable_unknown(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, raw = case.purchase()
        case.decide_lookup(purchase)
        changed = []

        def mutate():
            if changed:
                return
            with closing(native.scrm.db_connect(mode="ro")) as connection:
                if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='wecom_native_quotes'").fetchone():
                    return
                if not connection.execute("SELECT 1 FROM wecom_native_quotes").fetchone():
                    return
            changed.append(True)
            if change in ("member", "permission"):
                if change == "member":
                    case.members.remove("fixture-buyer")
                else:
                    case.permissions["fixture-buyer"] = False
            elif change == "contract":
                patch.setattr(native.scrm, "WECOM_NATIVE_MATCHED_CONTRACT", {**MATCHED_CONTRACT, "version": "matched-v2"})
            else:
                body = "我有符合条件的两台手机"
                case.submit_native(body, sender="fixture-seller", reply_conversation_id=GROUP,
                    quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": body})

        case.scrm_hook = mutate
        case.case.service.group_replies.run()
        reply = case.record(purchase)["first_reply"]
        assert reply["status"] == "not_sent" and changed == [True] and native.calls == [], reply
        expected = "native_quote_contract_changed" if change == "contract" else (
            "native_quote_reply_handoff_pending" if change == "purchase_handoff" else "native_matched_target_changed")
        assert reply["actions"][0]["reason"] == expected


@pytest.mark.parametrize("change", ["condition_version", "extra_target", "mentions", "route", "source", "contract"])
def test_machine_rejects_forged_or_changed_matched_wire(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        assert case.complete_lookup(purchase)["status"] == "submitted"
        body = copy.deepcopy(native.calls[0])
        if change == "condition_version":
            body["decision"]["condition_version"] = True
        elif change == "extra_target":
            body["decision"]["target"]["approved"] = True
        elif change == "mentions":
            body["action"]["mention_member_ids"].append("fixture-seller")
        elif change == "route":
            body["action"]["route"]["binding_id"] = "synthetic-other-binding"
        elif change == "source":
            body["decision"]["purchase_event_id"] = "synthetic-unaccepted-purchase"
        else:
            body["contract"]["version"] = "matched-v2"
        assert native.request("POST", body)[0] == 409
        body["action"]["action_key"] = hashlib.sha256(change.encode()).hexdigest()
        assert native.request("POST", body)[0] in {400, 403, 409}
        assert len(native.calls) == 1


@pytest.mark.parametrize("mode", ["inherit", "override"])
def test_matched_preview_plan_and_actual_message_use_same_effective_copy_version(wecom_workbench, tmp_path, mode):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        path = "/api/settings/wecom-reply-templates"
        current = case.frontend.get(path).json
        saved = case.frontend.put(path, headers=case.csrf, json={**{branch: current[branch] for branch in ("matched", "empty", "new_seller")},
            "matched": "合成全局：{group_result}{other_result}。", "expected_version": current["_version"]})
        assert saved.status_code == 200, saved.text
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        current = case.rules()
        edited = case.frontend.put("/api/workbench/wecom-group-rules/settings", headers=case.csrf, json={
            "route": case.route, "settings": {**current["settings"], "matched_text": "合成分群：请核对这条原帖。"},
            "expected_version": current["settings_version"], "expected_global_version": current["global_reply_version"],
            "reply_modes": {**{branch: value["mode"] for branch, value in current["reply_text"].items()}, "matched": mode}})
        assert edited.status_code == 200, edited.text
        effective = case.rules()["reply_text"]["matched"]
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        reply = case.complete_lookup(purchase)
        assert reply["status"] == "submitted", reply
        action, = reply["actions"]
        request, = native.calls
        row = case.record(purchase)
        assert row["first_reply_gate"]["reply_text"] == action["reply_text"] == effective
        assert effective["source"] == ("global_default" if mode == "inherit" else "group_override")
        assert request["action"]["text"] == action["text"] == row["first_reply_gate"]["text"]
        assert request["decision"]["reply_text_version"] == {"group": effective["group_version"], "global": effective["global_version"]}


def test_provider_cannot_echo_boolean_version_as_the_original_integer_version(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)

    def forged_echo(raw, session, request):
        result = copy.deepcopy(raw)
        result["request"]["decision"]["condition_version"] = True
        return result

    patch.setattr(native.scrm, "WECOM_NATIVE_MATCHED_VERIFIER", forged_echo)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        reply = case.complete_lookup(purchase)
        assert reply["status"] == "unknown" and len(native.calls) == 1
        assert reply["actions"][0]["reason"] == "native_quote_provider_receipt_unverified"


@pytest.mark.parametrize("change", ["unchanged", "observed_forward", "duplicate_known_negative", "unknown_mapping", "identity_revision"])
def test_final_product_read_rechecks_complete_frozen_target_mapping(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.decide_lookup(purchase)
        observations, reserved_catalog_reads = [], []

        def during_final_product_read():
            entries = case.case.store.list(case.case.service.group_replies.outbound.kind)
            if len(entries) != 1 or entries[0]["status"] != "unknown":
                return
            reserved_catalog_reads.append(len(case.middle_reads))
            if observations or len(reserved_catalog_reads) != 2:
                return
            assert reserved_catalog_reads[1] > reserved_catalog_reads[0]
            assert entries[0]["action"]["decision"]["target"]["target_proof"]["identity_source"]["version"] == "v1"
            assert native.calls == []
            observations.append(entries[0]["id"])
            if change == "duplicate_known_negative":
                case.mapping_changes["fixture-seller"] = {"approved": False, "merchant_id": "fixture-buyer"}
            elif change == "unknown_mapping":
                case.mapping_changes["fixture-seller"] = {"identity_source": None}
            elif change == "identity_revision":
                case.mapping_version = "v2"
            elif change == "observed_forward":
                case.clock.advance(1)

        case.catalog_hook = during_final_product_read
        case.case.service.group_replies.run()
        reply = case.record(purchase)["first_reply"]
        assert len(observations) == 1
        positive = change in {"unchanged", "observed_forward"}
        assert len(native.calls) == int(positive)
        assert reply["status"] == ("submitted" if positive else "not_sent"), reply
        if not positive:
            assert reply["actions"][0]["reason"] == {"duplicate_known_negative": "native_matched_mapping_ambiguous",
                "unknown_mapping": "native_matched_mapping_unverified", "identity_revision": "native_matched_target_changed"}[change]
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("phase", ["unchanged", "observed_forward", "first_technical", "last_technical"])
def test_scrm_final_technical_read_rechecks_persisted_purchase_reply(wecom_workbench, tmp_path, phase):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, raw = case.purchase()
        case.decide_lookup(purchase)
        observations, reserved_technical_reads = [], []

        def during_technical_read():
            with closing(native.scrm.db_connect(mode="ro")) as connection:
                if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='wecom_native_quotes'").fetchone():
                    return
                if not connection.execute("SELECT 1 FROM wecom_native_quotes").fetchone():
                    return
            reserved_technical_reads.append(len(case.scrm_reads))
            if observations or len(reserved_technical_reads) != (1 if phase == "first_technical" else 2):
                return
            assert native.calls == []
            observations.append(phase)
            if phase == "observed_forward":
                case.clock.advance(1)
            elif phase != "unchanged":
                body = "我有符合条件的两台手机"
                case.submit_native(body, sender="fixture-seller", reply_conversation_id=GROUP,
                    quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": body})

        case.scrm_hook = during_technical_read
        case.case.service.group_replies.run()
        reply = case.record(purchase)["first_reply"]
        assert observations == [phase]
        positive = phase in {"unchanged", "observed_forward"}
        assert len(native.calls) == int(positive)
        assert reply["status"] == ("submitted" if positive else "not_sent"), reply
        if not positive:
            assert reply["actions"][0]["reason"] == "native_quote_reply_handoff_pending"
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("change", ["unchanged", "observed_forward", "evidence_observed_forward", "canonical_none",
    "other_original_quote", "quoted_non_claim", "unavailable_claim", "unavailable_reference", "pending_claim", "processed_claim", "off_shelf"])
def test_final_target_reads_preserve_current_local_product_and_claim_evidence(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        if change == "other_original_quote":
            other_original, other_raw = case.offer("other-product")
        original, raw = case.offer("one")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.decide_lookup(purchase)
        observations, reserved_catalog_reads = [], []

        def note_final_product_read():
            entries = case.case.store.list(case.case.service.group_replies.outbound.kind)
            if len(entries) == 1 and entries[0]["status"] == "unknown":
                reserved_catalog_reads.append(len(case.middle_reads))

        def during_final_target_read():
            if observations or len(reserved_catalog_reads) < 2:
                return
            entry, = case.case.store.list(case.case.service.group_replies.outbound.kind)
            assert entry["status"] == "unknown" and native.calls == []
            assert entry["action"]["decision"]["target"]["target_proof"]["identity_source"]["version"] == "v1"
            observations.append(entry["id"])
            if change == "observed_forward":
                case.clock.advance(1)
            elif change == "canonical_none":
                case.clock.advance(1)
                event = copy.deepcopy(case.case.store.event_record(purchase["event_id"])["payload"])
                event.update(message_id="synthetic-canonical-none", occurred_at=int(case.clock()),
                    content={"text": "1", "media": [], "wecom_posting": {"quote_status": "none"}})
                event["event_id"] = wecom_event_id(event["binding_id"], event["account_id"], event["group_id"], event["message_id"])
                response = case.case.client.post("/api/events", headers=case.case.token("api"), json=event)
                assert response.status_code == 202 and response.json["accepted"] is True, response.text
            elif change in {"evidence_observed_forward", "off_shelf"}:
                case.clock.advance(1)
                if change == "off_shelf":
                    case.proof["availability"] = "off_shelf"
                response = case.recheck(case.post(original["event_id"]))
                assert response.status_code == 200, response.text
                assert response.json["recommendation"]["state"] == ("excluded" if change == "off_shelf" else "recommendable")
            elif change != "unchanged":
                body = "收到" if change == "quoted_non_claim" else "1"
                quoted = other_raw if change == "other_original_quote" else raw
                metadata = {} if change == "unavailable_claim" else {"quote": {"fields": [{"number": 2,
                    "utf8": str(quoted["data"]["clientMsgId"] + (1000 if change == "unavailable_reference" else 0))}], "display_text": body}}
                event_id, _ = case.submit_native(body, reply_conversation_id=GROUP, **metadata)
                case.deliver()
                accepted = case.case.store.event_record(event_id)
                assert accepted["result"]["accepted"] is True
                quote = accepted["payload"]["content"]["wecom_posting"]
                if change in {"unavailable_claim", "unavailable_reference"}:
                    assert quote["quote_status"] == "unavailable"
                else:
                    assert quote["quote_status"] == "linked"
                    assert quote["quoted_message_id"] == (other_original if change == "other_original_quote" else original)["message_id"]
                if change == "processed_claim":
                    response = case.recheck(case.post(original["event_id"]))
                    assert response.status_code == 200, response.text
                    assert response.json["first_sale"]["state"] == "claimed"
                    assert response.json["recommendation"]["state"] == "excluded"

        case.catalog_hook = note_final_product_read
        case.middle_hook = during_final_target_read
        case.case.service.group_replies.run()
        reply = case.record(purchase)["first_reply"]
        assert len(observations) == 1
        positive = change not in {"unavailable_claim", "unavailable_reference", "pending_claim", "processed_claim", "off_shelf"}
        assert len(native.calls) == int(positive), {"reply": reply, "observations": observations}
        assert reply["status"] == ("mixed" if change == "other_original_quote" else "submitted" if positive else "not_sent"), reply
        assert reply["actions"][0]["id"] == observations[0]
        if change == "other_original_quote":
            assert native.calls[0]["action"]["quote"]["event_id"] == original["event_id"]
            assert reply["actions"][0]["status"] == "submitted"
            assert reply["actions"][1]["target_event_id"] == other_original["event_id"]
            assert reply["actions"][1]["status"] == "not_sent"
            assert case.post(other_original["event_id"])["first_sale"]["state"] == "claimed"
        if not positive:
            assert reply["actions"][0]["reason"] == "product_original_no_longer_recommendable"
        if change in {"unavailable_claim", "unavailable_reference"}:
            assert case.post(original["event_id"])["first_sale"]["state"] not in {"claimed", "confirmed"}
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
