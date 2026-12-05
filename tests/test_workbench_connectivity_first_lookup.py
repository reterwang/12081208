"""Persistent SCRM sources, standard full first lookup and connected receipts."""

import copy
import http.client
import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from tests.test_wecom_workbench_ingress import GROUP, wecom_workbench
from tests.test_scrm_wecom_group_native import CONTRACT, NativeHarness, native_http
from tests.test_workbench_connectivity_cross_day_suggestions import CrossDayCase


class FirstLookupCase(CrossDayCase):
    def purchase(self, *, text="求购 iPhone 15 Pro 256G 2台", quantity=2):
        event_id, raw = self.purchase_update(text, {"intent": "buy", "brand_source": "explicit",
            "model_name": "iPhone 15 Pro", "catalog_model_id": "apple-15-pro", "version": "Pro",
            "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"}, "quantity": quantity})
        return next(row for row in self.rules()["records"] if row["event_id"] == event_id), raw

    def record(self, purchase):
        return next(row for row in self.rules()["records"] if row["event_id"] == purchase["event_id"])


class NativeFirstLookupCase(FirstLookupCase):
    def __init__(self, source, patch, directory, native, origin, *, send_enabled=True, reply_reader=None):
        self.native, self.origin, self.send_enabled = native, origin, send_enabled
        self.catalog_hook = None
        super().__init__(source, patch, directory, reply_reader=reply_reader)

    def start(self):
        self.settings = replace(self.settings, send_enabled=self.send_enabled, wecom_group_native_enabled=True,
            wecom_group_native_url=self.origin, wecom_group_native_key_file=str(self.native.key_file))
        super().start()

    def catalog(self, route, posts):
        if self.catalog_hook:
            self.catalog_hook()
        return super().catalog(route, posts)


def test_current_saved_wait_and_version_are_consumed_when_lookup_runs(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = FirstLookupCase(source, patch, tmp_path)
    case.configure(purchase_wait_minutes=2)
    case.activate(rule="purchase_lookup")
    purchase, _ = case.purchase()
    assert purchase["state"] == "waiting"
    assert purchase["lookup_wait"] == {"minutes": 2, "settings_version": 1,
        "source_occurred_at": purchase["occurred_at"], "due_at": purchase["occurred_at"] + 120}
    case.configure(purchase_wait_minutes=3)
    assert case.record(purchase)["lookup_wait"] == purchase["lookup_wait"]
    case.case.worker()
    current = case.record(purchase)
    assert current["state"] == "waiting" and current["lookup_wait"] == {"minutes": 3, "settings_version": 2,
        "source_occurred_at": purchase["occurred_at"], "due_at": purchase["occurred_at"] + 180}
    case.clock.now = purchase["occurred_at"] + 179
    case.case.worker()
    assert case.record(purchase)["state"] == "waiting"
    case.clock.advance(1)
    case.case.worker()
    decided = case.record(purchase)
    assert decided["state"] == "empty" and decided["lookup_wait"] == current["lookup_wait"]
    assert decided["due_at"] == purchase["occurred_at"] + 180
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("shape", ["body", "strict_original"])
def test_trusted_native_reply_suppresses_even_before_its_recognition_batch(wecom_workbench, tmp_path, shape):
    source, patch = wecom_workbench
    reads = []

    def reply_reader(event, original):
        reads.append(event["event_id"])
        return {"event_id": event["event_id"], "target_event_id": original["event_id"],
            "source": "synthetic-native-reply", "product": {**case.specification, "status": "available"}}

    case = FirstLookupCase(source, patch, tmp_path, reply_reader=reply_reader)
    case.activate(rule="purchase_lookup")
    purchase, raw = case.purchase()
    case.clock.now = purchase["lookup_wait"]["due_at"] - 1
    body = "我有符合条件的两台手机"
    text = body if shape == "body" else "引用：" + raw["data"]["content"] + "\n" + body
    reply_id, _ = case.submit_native(text, sender="fixture-seller", reply_conversation_id=GROUP,
        quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": body})
    case.deliver()
    reply_batch = source.receipts[-1]["batch_id"]
    case.clock.now = purchase["lookup_wait"]["due_at"]
    case.case.worker()
    current = case.record(purchase)
    assert current["state"] == "skipped" and current["reason"] == "verified_native_reply"
    assert current["reply"]["event_id"] == reply_id and current["reply"]["text"] == body
    assert reads == [reply_id]
    assert case.detail("batch", reply_batch)["state"] == "waiting"
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("problem", ["polite", "no_stock", "wrong_original", "wrong_quote", "same_sender",
    "same_merchant", "unknown_member", "untrusted", "insufficient", "unavailable"])
def test_text_or_unverified_or_foreign_reply_does_not_suppress(wecom_workbench, tmp_path, problem):
    source, patch = wecom_workbench

    def reply_reader(event, original):
        if problem == "untrusted":
            return None
        return {"event_id": event["event_id"], "target_event_id": original["event_id"],
            "source": "synthetic-native-reply", "product": {**case.specification,
                "quantity": 1 if problem == "insufficient" else 2,
                "status": "off_shelf" if problem == "unavailable" else "available"}}

    case = FirstLookupCase(source, patch, tmp_path, reply_reader=reply_reader)
    case.activate(rule="purchase_lookup")
    purchase, raw = case.purchase()
    case.clock.now = purchase["lookup_wait"]["due_at"] - 1
    body = {"polite": "收到！", "no_stock": "无货"}.get(problem, "我有符合条件的两台手机")
    text = "引用：另一条求购\n" + body if problem == "wrong_original" else body
    sender = {"same_sender": "fixture-buyer", "unknown_member": "role-unknown"}.get(problem, "fixture-seller")
    if problem == "same_merchant":
        resolve = case.backend.resolve_member
        patch.setattr(case.backend, "resolve_member", lambda member, group: {
            **resolve(member, group), "merchant_id": purchase["merchant_id"]})
    case.submit_native(text, sender=sender, reply_conversation_id=GROUP,
        quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"] + (1 if problem == "wrong_quote" else 0))}],
            "display_text": body})
    case.deliver()
    case.case.worker()
    assert case.record(purchase)["state"] == "empty"
    assert "reply" not in case.record(purchase)
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


def test_standard_full_factory_empty_uses_native_machine_boundary_and_original_receipt(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.activate(rule="purchase_lookup")
        purchase, raw = case.purchase()
        assert native.calls == []
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        row = case.record(purchase)
        assert row["state"] == "empty" and row["first_reply"]["status"] == "submitted"
        action, = row["first_reply"]["actions"]
        request, = native.calls
        assert request["purpose"] == "first_lookup_empty" and request["decision"]["kind"] == "empty"
        assert request["decision"]["purchase_event_id"] == purchase["event_id"]
        assert request["decision"]["settings_version"] == 1
        assert request["action"]["quote"] == {"event_id": purchase["event_id"], "message_id": purchase["message_id"],
            "sender_id": purchase["sender_id"], "text": raw["data"]["content"]}
        assert request["action"]["mention_member_ids"] == [] and request["action"]["operation"] == "native_quote"
        assert request["action"]["text"] == row["first_reply_gate"]["text"]
        assert action["contract"] == CONTRACT and action["transport"] == "scrm_wecom_native"
        assert action["quote"] == request["action"]["quote"] and action["text"] == request["action"]["text"]
        assert action["receiver_visible"] is False and action["reply_text"] == row["first_reply_gate"]["reply_text"]
        assert native.inspect(request)[1]["status"] == "submitted"
        before = case.record(purchase)["first_reply"]
        case.case.worker()
        case.start()
        case.case.worker()
        assert case.record(purchase)["first_reply"] == before
        assert len(native.calls) == 1 and source.rows("middle_platform_outbound") == []
        assert case.case.messenger.sends == []


def test_runtime_does_not_treat_empty_quote_as_other_native_consumer_readiness(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        runtime = case.state()["readiness"]["runtime"]
        assert runtime["modules"]["first_reply"]["dependencies"]["native_quote_channel"]["adapter_loaded"] is True
        assert runtime["modules"]["arrivals"]["dependencies"]["native_mention_quote_channel"]["adapter_loaded"] is False
        assert runtime["modules"]["new_seller"]["dependencies"]["native_quote_channel"]["adapter_loaded"] is False
        empty = runtime["modules"]["first_reply"]["functions"]["empty_quote"]
        matched = runtime["modules"]["first_reply"]["functions"]["matched_recommendations"]
        assert "first_lookup_empty_contract" in empty["missing"]
        assert "native_mention_quote_channel" in matched["missing"]
        assert runtime["native_channel"] == {"deployment_configured": True, "adapter_loaded": True,
            "transport": "scrm_wecom_native", "operations": ["native_quote"], "purposes": ["first_lookup_empty"],
            "observed_capabilities": [], "live": "not_verified"}
        assert origin not in str(runtime) and str(native.key_file) not in str(runtime)
        assert native.calls == []


@pytest.mark.parametrize("outcome", ["empty", "unknown", "matched", "provider_missing"])
def test_full_lookup_distinguishes_complete_empty_unknown_matched_and_missing_provider(wecom_workbench, tmp_path, outcome):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        if outcome == "matched":
            case.arrival(midnight=False)
        elif outcome == "unknown":
            case.catalog_complete = False
        elif outcome == "provider_missing":
            patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_VERIFIER", None)
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        current = case.record(purchase)
        assert current["state"] == ("empty" if outcome == "provider_missing" else outcome)
        if outcome == "empty":
            assert current["first_reply"]["status"] == "submitted" and len(native.calls) == 1
        else:
            assert native.calls == []
            if outcome == "unknown":
                assert "first_reply" not in current and "first_reply_gate" not in current
            else:
                assert current["first_reply"]["status"] == "not_sent" and current["first_reply"]["actions"] == []
                assert current["first_reply"]["reason"] == ("native_quote_purpose_not_supported" if outcome == "matched"
                    else "native_quote_provider_contract_unverified")
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("change", ["late_reply", "conditions", "member", "route", "paused", "activation", "copy"])
def test_final_guard_rejects_public_changes_during_last_lookup_read(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)

    def reply_reader(event, original):
        return {"event_id": event["event_id"], "target_event_id": original["event_id"],
            "source": "synthetic-native-reply", "product": {**case.specification, "status": "available"}}

    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin, reply_reader=reply_reader)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.activate(rule="purchase_lookup")
        purchase, raw = case.purchase()
        calls = []

        def mutate():
            calls.append(True)
            if len(calls) != 2:
                return
            if change == "late_reply":
                body = "我有符合条件的两台手机"
                case.submit_native("引用：" + raw["data"]["content"] + "\n" + body, sender="fixture-seller",
                    reply_conversation_id=GROUP, quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}],
                        "display_text": body})
                case.deliver()
                assert case.detail("batch", source.receipts[-1]["batch_id"])["state"] == "waiting"
            elif change == "conditions":
                demand = case.detail("demand", purchase["demand_id"])
                response = case.frontend.post("/api/matters/demand/" + demand["id"] + "/decisions", headers=case.csrf,
                    json={"decision": "correct", "expected_version": demand["_version"], "reason": "合成送前条件核对",
                        "filters": {"model": "iPhone 15 Pro", "capacity": "512G"}})
                assert response.status_code == 200, response.text
            elif change == "member":
                patch.setattr(case.backend, "resolve_member", lambda *_args: {"approved": False})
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
            elif change == "activation":
                case.activate(rule="purchase_lookup", enabled=False)
            else:
                case.configure(empty_text="请稍后按相同条件查询。")

        case.catalog_hook = mutate
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        stored = case.case.store.get(case.case.service.group_rules.decision_kind, purchase["event_id"])
        result = case.case.service.group_replies.snapshot(stored)
        assert result["status"] == "not_sent" and native.calls == []
        assert result["actions"][0]["reason"] in {"verified_native_reply", "purchase_conditions_changed",
            "purchase_source_no_longer_effective", "route_not_authorized", "automatic_paused_or_disabled",
            "activation_changed", "first_reply_text_changed", "native_quote_unverified"}, result
        assert stored["state"] == ("skipped" if change == "late_reply" else "empty")
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("field", ["source", "domain", "version"])
def test_lost_native_http_ack_reconciles_original_action_by_get_after_rebinding(wecom_workbench, tmp_path, field):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        response = http.client.HTTPConnection.getresponse

        def lost_ack(connection):
            result = response(connection)
            if connection._method == "POST":
                result.close()
                raise TimeoutError("synthetic lost acknowledgement")
            return result

        with patch.context() as interrupted:
            interrupted.setattr(http.client.HTTPConnection, "getresponse", lost_ack)
            case.clock.now = purchase["lookup_wait"]["due_at"]
            case.case.worker()
        unknown = case.record(purchase)["first_reply"]
        assert unknown["status"] == "unknown" and len(native.calls) == 1
        original = copy.deepcopy(native.calls[0])
        assert original["contract"] == unknown["actions"][0]["contract"] == CONTRACT
        changed = {"source": "synthetic-native-provider-next", "domain": "provider_verified", "version": "fixture-v2"}
        patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_CONTRACT", {**CONTRACT, field: changed[field]})
        native.set_state(binding_id="rebound")
        with patch.context() as replay:
            request = http.client.HTTPConnection.request

            def get_only(connection, method, *arguments, **options):
                assert method == "GET"
                return request(connection, method, *arguments, **options)

            replay.setattr(http.client.HTTPConnection, "request", get_only)
            case.case.worker()
        reconciled = case.record(purchase)["first_reply"]
        assert reconciled["status"] == "submitted" and len(native.calls) == 1
        assert reconciled["actions"][0]["id"] == unknown["actions"][0]["id"]
        assert reconciled["actions"][0]["quote"] == original["action"]["quote"]
        assert reconciled["actions"][0]["text"] == unknown["actions"][0]["text"]
        case.start()
        case.case.worker()
        assert case.record(purchase)["first_reply"] == reconciled and len(native.calls) == 1


def test_native_action_survives_main_transaction_interruption_and_restart_get_only(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        response = http.client.HTTPConnection.getresponse
        http_calls = []

        def crash_after_ack(connection):
            result = response(connection)
            http_calls.append(connection._method)
            if connection._method == "POST":
                result.close()
                raise KeyboardInterrupt
            return result

        with patch.context() as interrupted:
            interrupted.setattr(http.client.HTTPConnection, "getresponse", crash_after_ack)
            case.clock.now = purchase["lookup_wait"]["due_at"]
            with pytest.raises(KeyboardInterrupt):
                case.case.worker()
        assert http_calls.count("POST") == 1 and len(native.calls) == 1
        original = copy.deepcopy(native.calls[0])
        unknown = case.record(purchase)["first_reply"]
        assert unknown["status"] == "unknown"
        stored = case.case.store.get(case.case.service.group_replies.outbound.kind, unknown["actions"][0]["id"])
        assert stored["action"]["quote"] == original["action"]["quote"]
        assert stored["action"]["text"] == original["action"]["text"]
        assert stored["action"]["decision"] == original["decision"]
        assert stored["action"]["contract"] == original["contract"] == CONTRACT
        for attribute in ("WECOM_NATIVE_QUOTE_SENDER", "WECOM_NATIVE_QUOTE_VERIFIER", "WECOM_NATIVE_QUOTE_CONTRACT"):
            patch.setattr(native.scrm, attribute, None)
        native.set_state(binding_id="rebound")
        case.configure(empty_text="重启后新的文案。")
        case.start()
        with patch.context() as replay:
            def get_only(connection, method, *arguments, **options):
                assert method == "GET"
                return request(connection, method, *arguments, **options)
            request = http.client.HTTPConnection.request
            replay.setattr(http.client.HTTPConnection, "request", get_only)
            case.case.worker()
        current = case.record(purchase)["first_reply"]
        assert current["status"] == "submitted" and len(native.calls) == 1
        assert current["actions"][0]["quote"] == original["action"]["quote"]
        assert current["actions"][0]["text"] == original["action"]["text"]


def test_changed_external_contract_cannot_replace_the_durably_reserved_action(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        reads = []

        def change_contract():
            reads.append(True)
            if len(reads) == 2:
                patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_CONTRACT", {**CONTRACT, "version": "different"})

        case.catalog_hook = change_contract
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        action, = case.record(purchase)["first_reply"]["actions"]
        assert action["status"] == "not_sent" and action["reason"] == "native_quote_reserved_action_changed"
        assert action["contract"] == CONTRACT and native.calls == []


@pytest.mark.parametrize("field", ["unchanged", "source", "domain", "version"])
def test_contract_is_bound_before_native_http_post_can_execute(wecom_workbench, tmp_path, field):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        original_request = http.client.HTTPConnection.request
        posted, http_calls = [], []

        def switch_before_post(connection, method, url, body=None, headers=None, **options):
            http_calls.append(method)
            if method == "POST":
                posted.append(json.loads(body))
                if field != "unchanged":
                    changed = {"source": "synthetic-native-provider-next", "domain": "provider_verified", "version": "fixture-v2"}
                    patch.setattr(native.scrm, "WECOM_NATIVE_QUOTE_CONTRACT", {**CONTRACT, field: changed[field]})
            return original_request(connection, method, url, body, headers or {}, **options)

        patch.setattr(http.client.HTTPConnection, "request", switch_before_post)
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        reply = case.record(purchase)["first_reply"]
        action, = reply["actions"]
        assert len(native.calls) == int(field == "unchanged"), {"reply": reply, "effects": native.calls}
        assert http_calls == ["GET", "GET", "POST"] and len(posted) == 1
        assert posted[0]["contract"] == action["contract"] == CONTRACT
        assert reply["status"] == ("submitted" if field == "unchanged" else "unknown")
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
        if field != "unchanged":
            assert native.inspect(posted[0]) == (404, {"error": "native_quote_not_found"})
            case.start()
            case.case.worker()
            assert http_calls == ["GET", "GET", "POST", "GET"] and native.calls == []
            current = case.record(purchase)["first_reply"]
            assert current["status"] == "unknown" and current["actions"][0]["contract"] == CONTRACT


@pytest.mark.parametrize("hour,submitted", [(1, True), (13, False)])
def test_first_quote_work_window_is_beijing_start_inclusive_end_exclusive(wecom_workbench, tmp_path, hour, submitted):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1)
        case.activate(rule="purchase_lookup")
        boundary = datetime(2026, 11, 14, hour, tzinfo=timezone.utc).timestamp()
        case.clock.now = boundary - 61
        assert source.deliver_once() is False
        purchase, _ = case.purchase()
        assert purchase["lookup_wait"]["due_at"] == boundary
        case.clock.now = boundary
        case.case.worker()
        reply = case.record(purchase)["first_reply"]
        assert reply["status"] == ("submitted" if submitted else "not_sent"), reply
        assert len(native.calls) == int(submitted)
        if not submitted:
            assert reply["reason"] == "silent_at_decision"


def test_restart_during_wait_holds_old_trigger_and_accepts_only_fresh_purchase(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = NativeHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = NativeFirstLookupCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        case.activate(rule="purchase_lookup")
        purchase, _ = case.purchase()
        case.start()
        case.clock.now = purchase["lookup_wait"]["due_at"]
        case.case.worker()
        prior = case.record(purchase)["first_reply"]
        assert prior["status"] == "not_sent" and prior["actions"][0]["reason"] == "runtime_trigger_not_current"
        assert native.calls == []
        assert source.deliver_once() is False
        fresh, _ = case.purchase(text="新起点再次求购 iPhone 15 Pro 256G 2台")
        case.clock.now = fresh["lookup_wait"]["due_at"]
        case.case.worker()
        assert case.record(fresh)["first_reply"]["status"] == "submitted" and len(native.calls) == 1, case.record(fresh)
        assert case.record(purchase)["first_reply"] == prior
