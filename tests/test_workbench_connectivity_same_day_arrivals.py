"""Persistent native sources and standard full one-shot same-day arrivals."""

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from middle_platform.recognition import TradeRecognizer
from middle_platform.server import create_app
from middle_platform.wecom_group_channel import ScrmWeComGroupChannel
from middle_platform.wecom_inventory_reply import render_reply_text
from tests.test_catalog_purchase_trade import tool_call
from tests.test_seller_intake import ITEM_15, seller_intent
from tests.test_scrm_wecom_group_native import CONTRACT, PREFIX, NativeHarness, native_http
from tests.test_wecom_workbench_ingress import GROUP, wecom_workbench
from tests.test_workbench_connectivity_matched_native_reply import MatchedCase


ARRIVAL_CONTRACT = {**CONTRACT, "source": "synthetic-arrival-provider", "version": "arrival-v1"}


class ArrivalHarness(NativeHarness):
    def __init__(self, source, patch, directory):
        super().__init__(source, patch, directory)
        patch.setenv(PREFIX + "ARRIVAL_ENABLED", "true")
        patch.setattr(self.scrm, "WECOM_NATIVE_ARRIVAL_SENDER", self.send_arrival, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_ARRIVAL_VERIFIER", self.verify_arrival, raising=False)
        patch.setattr(self.scrm, "WECOM_NATIVE_ARRIVAL_CONTRACT", ARRIVAL_CONTRACT, raising=False)
        self.outcomes, self.provider_hook = [], None

    @property
    def arrival_calls(self):
        return [request for request in self.calls if request["purpose"] == "same_day_arrival"]

    def send_arrival(self, session, request):
        self.calls.append(copy.deepcopy(request))
        if self.provider_hook:
            self.provider_hook(request)
        outcome = self.outcomes.pop(0) if self.outcomes else self.outcome
        if isinstance(outcome, BaseException):
            raise outcome
        return {"request": copy.deepcopy(request), "client_id": session[0], "contract": ARRIVAL_CONTRACT,
            "status": outcome, "receipt_id": "synthetic-arrival-receipt:" + request["action"]["action_key"]}

    def verify_arrival(self, raw, session, request):
        if (isinstance(raw, dict) and raw.get("request") == request and raw.get("client_id") == session[0]
                and raw.get("contract") == ARRIVAL_CONTRACT):
            return raw


class ArrivalCase(MatchedCase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.patch.setattr(self.native.scrm, "WECOM_NATIVE_ARRIVAL_TARGET_READER", self.read_scrm, raising=False)

    def start(self):
        self.settings = replace(self.settings, send_enabled=self.send_enabled, wecom_group_native_enabled=True,
            wecom_group_native_url=self.origin, wecom_group_native_key_file=str(self.native.key_file),
            wecom_arrival_native_enabled=True)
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

    def empty(self, **settings):
        self.configure(purchase_wait_minutes=1, **settings)
        self.activate(rule="purchase_lookup")
        self.activate(rule="purchase_followup")
        purchase, raw = self.purchase()
        self.clock.now = purchase["lookup_wait"]["due_at"]
        self.case.worker()
        current = self.record(purchase)
        assert current["state"] == "empty" and current["reason"] == "complete_group_post_check", current
        assert self.native.arrival_calls == []
        return current, raw

    def offers(self, products):
        originals, intents = [], []
        for index, product in enumerate(products):
            link = f"https://goods.invalid/{product}/{index}"
            self.products[link] = product
            event_id, raw = self.submit_native("  " + ITEM_15 + "\n" + link + "  ", sender="fixture-seller",
                reply_conversation_id=GROUP, clientMsgId=self.serial + 100001)
            self.deliver()
            originals.append((event_id, raw))
            intents.append(seller_intent(source_message_ids=[event_id], source_links=[link]))
        self.model.responses = iter([response for intent in intents for response in (
            tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}), tool_call("finish", {"intents": [intent]}))])
        self.clock.advance(self.settings.batch_seconds + 1)
        self.case.worker()
        return [(self.post(event_id), raw) for event_id, raw in originals]

    def arrival_reply(self, purchase):
        return self.record(purchase)["arrival_push"]


def test_standard_full_arrival_uses_independent_native_purpose_after_complete_empty(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        purchase, _ = case.empty(work_start="00:00", work_end="24:00")
        assert purchase["first_reply"]["status"] == "submitted"
        original, raw = case.offers(["one"])[0]
        result = case.arrival_reply(purchase)
        assert result["status"] == "submitted", result
        request, = native.arrival_calls
        assert set(request) == {"purpose", "action", "decision", "contract"}
        assert request["purpose"] == request["decision"]["kind"] == "same_day_arrival"
        assert set(request["decision"]) == {"kind", "purchase_event_id", "arrival_event_id", "condition_version", "reply_text_version", "target"}
        assert request["decision"]["purchase_event_id"] == purchase["event_id"]
        assert request["decision"]["arrival_event_id"] == original["event_id"]
        assert request["action"]["operation"] == "native_mention_and_quote"
        assert request["action"]["mention_member_ids"] == [purchase["sender_id"]]
        assert request["action"]["quote"] == {"event_id": original["event_id"], "message_id": original["message_id"],
            "sender_id": "fixture-seller", "text": raw["data"]["content"]}
        action, = result["actions"]
        assert action["contract"] == ARRIVAL_CONTRACT and action["transport"] == "scrm_wecom_native"
        assert action["receiver_visible"] is False and action["quote"] == request["action"]["quote"]
        assert native.inspect(request)[1]["status"] == "submitted"
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []
        runtime = case.state()["readiness"]["runtime"]
        arrival = runtime["modules"]["arrivals"]["functions"]["same_day_push"]
        assert arrival["groups"] == [GROUP] and arrival["switch_on"] is True
        assert arrival["dependencies"]["arrival_target_reader"]["adapter_loaded"] is True
        assert "same_day_arrival_contract" in arrival["missing"]
        assert "first_lookup_matched_contract" not in arrival["dependencies"]
        assert any(proof["purposes"] == ["same_day_arrival"] and proof["contract"] == ARRIVAL_CONTRACT
            for proof in runtime["native_channel"]["observed_capabilities"])


@pytest.mark.parametrize("products,selected", [(["one"], [0]), (["one", "two"], [1, 0]),
    (["one", "two", "three"], [2, 1, 0]), (["fourth", "third", "second", "latest", "latest"], [4, 2, 1])])
def test_arrival_quotes_latest_three_distinct_products_without_replacing_trigger(wecom_workbench, tmp_path, products, selected):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        purchase, _ = case.empty(work_start="00:00", work_end="24:00")
        originals = case.offers(products)
        result = case.arrival_reply(purchase)
        assert result["status"] == "submitted", result
        assert result["trigger"]["event_id"] == originals[0][0]["event_id"]
        assert [call["action"]["quote"]["event_id"] for call in native.arrival_calls] == [originals[index][0]["event_id"] for index in selected]
        assert all(call["decision"]["arrival_event_id"] == originals[0][0]["event_id"] for call in native.arrival_calls)
        before = copy.deepcopy(result)
        reads = (len(case.middle_reads), len(case.mapping_reads), len(case.scrm_reads), len(case.reads), len(case.catalog_reads))
        case.rules()
        case.rules()
        case.case.worker()
        case.start()
        case.case.worker()
        assert case.arrival_reply(purchase) == before
        assert len(native.arrival_calls) == len(selected)
        assert reads == (len(case.middle_reads), len(case.mapping_reads), len(case.scrm_reads), len(case.reads), len(case.catalog_reads))


def test_same_day_arrival_waits_until_open_and_rechecks_once(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        case.clock.now = datetime(2026, 11, 14, 0, 20, tzinfo=timezone.utc).timestamp()
        purchase, _ = case.empty(work_start="09:00", work_end="21:00")
        case.offers(["one"])
        waiting = case.arrival_reply(purchase)
        assert waiting["status"] == "waiting" and native.arrival_calls == [], waiting
        case.clock.now = waiting["due_at"]
        case.case.worker()
        assert case.arrival_reply(purchase)["status"] == "submitted"
        case.case.worker()
        assert len(native.arrival_calls) == 1


def test_waiting_arrival_keeps_frozen_keys_and_rejects_only_claimed_selected_quote_at_open(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        case.clock.now = datetime(2026, 11, 14, 0, 20, tzinfo=timezone.utc).timestamp()
        purchase, _ = case.empty(work_start="09:00", work_end="21:00")
        originals = case.offers(["trigger", "selected"])
        waiting = copy.deepcopy(case.arrival_reply(purchase))
        assert waiting["status"] == "waiting" and native.arrival_calls == []
        assert [action["product_id"] for action in waiting["actions"]] == ["selected", "trigger"]
        case.clock.now = waiting["due_at"]
        raw = originals[1][1]
        case.submit_native("1", reply_conversation_id=GROUP,
            quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": "1"})
        case.deliver()
        case.case.worker()
        result = case.arrival_reply(purchase)
        assert result["status"] == "mixed", result
        assert [action["status"] for action in result["actions"]] == ["not_sent", "submitted"]
        assert result["actions"][0]["reason"] == "trigger_or_target_no_longer_recommendable"
        assert [(action["action_key"], action["quote"], action["text"]) for action in result["actions"]] == [
            (action["action_key"], action["quote"], action["text"]) for action in waiting["actions"]]
        request, = native.arrival_calls
        assert request["action"]["quote"]["event_id"] == request["decision"]["arrival_event_id"] == originals[0][0]["event_id"]
        case.start()
        case.case.service.group_arrival_push.run()
        assert case.arrival_reply(purchase) == result and len(native.arrival_calls) == 1


def edit_arrival_copy(case, *, mode="override", text="分群到货：请核对原帖。", global_text="到货：{group_result}{other_result}。"):
    path = "/api/settings/wecom-reply-templates"
    current = case.frontend.get(path).json
    saved = case.frontend.put(path, headers=case.csrf, json={**{branch: current[branch] for branch in ("matched", "empty", "new_seller")},
        "matched": global_text, "expected_version": current["_version"]})
    assert saved.status_code == 200, saved.text
    current = case.rules()
    response = case.frontend.put("/api/workbench/wecom-group-rules/settings", headers=case.csrf, json={
        "route": case.route, "settings": {**current["settings"], "matched_text": text},
        "expected_version": current["settings_version"], "expected_global_version": current["global_reply_version"],
        "reply_modes": {**{branch: value["mode"] for branch, value in current["reply_text"].items()}, "matched": mode}})
    assert response.status_code == 200, response.text
    return case.rules()["reply_text"]["matched"]


@pytest.mark.parametrize("mode", ["inherit", "override"])
def test_arrival_plan_and_wire_use_current_effective_matched_copy_after_old_empty(wecom_workbench, tmp_path, mode):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        purchase, _ = case.empty(work_start="00:00", work_end="24:00")
        effective = edit_arrival_copy(case, mode=mode)
        case.offers(["one"])
        result = case.arrival_reply(purchase)
        assert result["status"] == "submitted", result
        action, = result["actions"]
        request, = native.arrival_calls
        assert action["reply_text"] == effective
        assert action["text"] == request["action"]["text"] == render_reply_text(effective, verified_group_result="已查到符合条件的本群商品原帖")
        assert request["decision"]["reply_text_version"] == {"group": effective["group_version"], "global": effective["global_version"]}
        assert case.record(purchase)["first_reply"] == purchase["first_reply"]


@pytest.mark.parametrize("change", ["seller_override", "followup_hours", "seller_global"])
def test_unrelated_saved_configuration_does_not_invalidate_original_empty_before_new_plan(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        purchase, _ = case.empty(work_start="00:00", work_end="24:00")
        if change == "seller_global":
            path = "/api/settings/wecom-reply-templates"
            current = case.frontend.get(path).json
            response = case.frontend.put(path, headers=case.csrf, json={**{branch: current[branch] for branch in ("matched", "empty", "new_seller")},
                "new_seller": "新的卖家提示，请核对原帖。", "expected_version": current["_version"]})
            assert response.status_code == 200, response.text
        else:
            case.configure(**({"new_seller_text": "新的卖家提示，请核对原帖。"} if change == "seller_override" else {"followup_hours": 13}))
        case.offers(["one"])
        assert case.arrival_reply(purchase)["status"] == "submitted"
        assert case.record(purchase)["first_reply"] == purchase["first_reply"]
        assert len(native.arrival_calls) == 1


@pytest.mark.parametrize("missing", ["permission", "sender", "verifier", "contract", "reader", "middle_switch"])
def test_missing_arrival_purpose_never_waits_or_backfills_when_later_enabled(wecom_workbench, tmp_path, missing):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        case.clock.now = datetime(2026, 11, 14, 0, 20, tzinfo=timezone.utc).timestamp()
        purchase, _ = case.empty(work_start="09:00", work_end="21:00")
        with patch.context() as unavailable:
            if missing == "permission":
                unavailable.setenv(PREFIX + "ARRIVAL_ENABLED", "false")
            elif missing == "middle_switch":
                unavailable.setattr(case.case.service.group_replies.outbound.channel, "settings",
                    replace(case.settings, wecom_arrival_native_enabled=False))
            else:
                unavailable.setattr(native.scrm, "WECOM_NATIVE_ARRIVAL_" + {"reader": "TARGET_READER"}.get(missing, missing.upper()), None)
            case.offers(["one"])
        result = case.arrival_reply(purchase)
        assert result["status"] == "not_sent" and native.arrival_calls == [], result
        case.clock.now = datetime(2026, 11, 14, 1, 0, tzinfo=timezone.utc).timestamp()
        case.case.worker()
        case.start()
        case.case.worker()
        assert case.arrival_reply(purchase) == result and native.arrival_calls == []


@pytest.mark.parametrize("mode", ["inherit", "override"])
def test_waiting_arrival_freezes_original_copy_targets_and_key(wecom_workbench, tmp_path, mode):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        case.clock.now = datetime(2026, 11, 14, 0, 20, tzinfo=timezone.utc).timestamp()
        purchase, _ = case.empty(work_start="09:00", work_end="21:00")
        edit_arrival_copy(case, mode=mode)
        case.offers(["one"])
        waiting = case.arrival_reply(purchase)
        assert waiting["status"] == "waiting"
        edit_arrival_copy(case, mode=mode, text="变更后分群正文。", global_text="变更后：{group_result}{other_result}。")
        case.clock.now = waiting["due_at"]
        case.case.worker()
        stopped = case.arrival_reply(purchase)
        assert stopped["status"] == "not_sent" and stopped["reason"] == "arrival_reply_text_changed", stopped
        assert stopped["actions"][0]["action_key"] == waiting["actions"][0]["action_key"]
        assert stopped["actions"][0]["text"] == waiting["actions"][0]["text"]
        case.case.worker()
        assert native.arrival_calls == []


@pytest.mark.parametrize("late_discovery", [False, True])
def test_same_day_arrival_crosses_midnight_only_to_manual_suggestion(wecom_workbench, tmp_path, late_discovery):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        purchase, _ = case.empty(work_start="09:00", work_end="21:00")
        if late_discovery:
            case.clock.now = datetime(2026, 11, 13, 15, 59, 45, tzinfo=timezone.utc).timestamp()
        original, _ = case.offers(["one"])[0]
        if not late_discovery:
            assert case.arrival_reply(purchase)["status"] == "waiting"
            case.clock.now = datetime(2026, 11, 13, 16, 0, tzinfo=timezone.utc).timestamp()
            case.case.worker()
        result = case.arrival_reply(purchase)
        assert result["status"] == "suggested" and native.arrival_calls == [], result
        suggestion, = case.suggestions()
        assert suggestion["match"]["event_id"] == original["event_id"]


def test_partial_arrival_receipts_concurrent_runs_and_restart_do_not_resubmit(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    native.outcomes = ["submitted", "failed", RuntimeError("synthetic uncertain arrival")]
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        purchase, _ = case.empty(work_start="00:00", work_end="24:00")
        case.offers(["one", "two", "three"])
        result = case.arrival_reply(purchase)
        assert result["status"] == "mixed"
        assert [action["status"] for action in result["actions"]] == ["submitted", "failed", "unknown"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: case.case.service.group_arrival_push.run(), range(2)))
        case.start()
        case.case.worker()
        assert case.arrival_reply(purchase) == result and len(native.arrival_calls) == 3


def test_complete_arrival_plan_interrupted_before_reservation_never_reselects_or_backfills(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        purchase, _ = case.empty(work_start="00:00", work_end="24:00")

        def interrupt(*_args, **_kwargs):
            raise KeyboardInterrupt("synthetic interruption before arrival reservation")

        with patch.context() as interrupted:
            interrupted.setattr(case.case.service.group_arrival_push.outbound, "attempt", interrupt)
            with pytest.raises(KeyboardInterrupt):
                case.offers(["one", "two", "three"])
        frozen = copy.deepcopy(case.arrival_reply(purchase))
        assert [action["product_id"] for action in frozen["actions"]] == ["three", "two", "one"]
        assert {action["reason"] for action in frozen["actions"]} == {"plan_not_completed"}
        case.offers(["newer"])
        case.start()
        case.case.worker()
        assert case.arrival_reply(purchase) == frozen and native.arrival_calls == []


def test_arrival_interruption_after_provider_reconciles_original_get_without_current_slots(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)
    calls, interrupted = [], []
    original_request = ScrmWeComGroupChannel._request

    def request(channel, body, *, submit=False):
        calls.append(("POST" if submit else "GET", copy.deepcopy(body)))
        result = original_request(channel, body, submit=submit)
        if submit and body.get("purpose") == "same_day_arrival" and not interrupted:
            interrupted.append(True)
            raise KeyboardInterrupt("synthetic interruption after durable arrival receipt")
        return result

    patch.setattr(ScrmWeComGroupChannel, "_request", request)
    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin)
        purchase, _ = case.empty(work_start="00:00", work_end="24:00")
        with pytest.raises(KeyboardInterrupt):
            case.offers(["one"])
        before, = case.arrival_reply(purchase)["actions"]
        assert before["status"] == "unknown" and len(native.arrival_calls) == 1
        patch.setenv(PREFIX + "ARRIVAL_ENABLED", "false")
        for slot in ("SENDER", "VERIFIER", "CONTRACT", "TARGET_READER"):
            patch.setattr(native.scrm, "WECOM_NATIVE_ARRIVAL_" + slot, None)
        native.set_state(binding_id="synthetic-arrival-rebound")
        case.members.clear()
        case.start()
        marker = len(calls)
        case.case.worker()
        after, = case.arrival_reply(purchase)["actions"]
        assert after["status"] == "submitted" and after["id"] == before["id"]
        assert after["decision"] == before["decision"] and len(native.arrival_calls) == 1
        assert calls[marker:] == [("GET", {**native.route, "action_key": before["id"]})]


@pytest.mark.parametrize("change", ["unchanged", "observed_forward", "claim_trigger", "claim_target", "trigger_off_shelf", "target_off_shelf",
    "member", "route", "conditions", "quantity", "late_reply"])
def test_last_target_read_preserves_both_arrival_trigger_and_selected_quote(wecom_workbench, tmp_path, change):
    source, patch = wecom_workbench
    native = ArrivalHarness(source, patch, tmp_path)

    def reply_reader(event, original):
        return {"event_id": event["event_id"], "target_event_id": original["event_id"],
            "source": "synthetic-native-reply", "product": {**case.specification, "status": "available"}}

    with native_http(native) as origin:
        case = ArrivalCase(source, patch, tmp_path, native, origin, reply_reader=reply_reader)
        purchase, purchase_raw = case.empty(work_start="00:00", work_end="24:00")
        observed, final_catalog_reads = [], []

        def unknown_action():
            return next((row for row in case.case.store.list(case.case.service.group_replies.outbound.kind)
                if row.get("purpose") == "same_day_arrival" and row["status"] == "unknown"), None)

        def note_final_product_read():
            if unknown_action():
                final_catalog_reads.append(True)

        def mutate_after_final_product_read():
            entry = unknown_action()
            if observed or not entry or len(final_catalog_reads) < 2:
                return
            assert native.arrival_calls == []
            observed.append(entry["id"])
            if change == "observed_forward":
                case.clock.advance(1)
            elif change == "member":
                case.members.remove("fixture-buyer")
            elif change == "route":
                path = "/api/workbench/wecom-group-whitelist"
                current = case.frontend.get(path).json
                response = case.frontend.put(path, headers=case.csrf, json={"expected_version": current["version"],
                    "route_revision": current["route_revision"], "selections": [{"route": case.route, "category": "off"}]})
                assert response.status_code == 200, response.text
            elif change == "conditions":
                demand = case.detail("demand", purchase["demand_id"])
                response = case.frontend.post("/api/matters/demand/" + demand["id"] + "/decisions", headers=case.csrf,
                    json={"decision": "correct", "expected_version": demand["_version"], "reason": "合成条件变更",
                        "filters": {"model": "iPhone 15 Pro", "capacity": "512G"}})
                assert response.status_code == 200, response.text
            elif change == "quantity":
                case.purchase_update("这项已经收到一台", {"intent": "complete", "demand_id": purchase["demand_id"], "quantity": 1})
            elif change == "late_reply":
                body = "我有符合条件的两台手机"
                case.submit_native(body, sender="fixture-seller", reply_conversation_id=GROUP,
                    quote={"fields": [{"number": 2, "utf8": str(purchase_raw["data"]["clientMsgId"])}], "display_text": body})
                case.deliver()
            elif change != "unchanged":
                target_id = entry["arrival_event_id"] if "trigger" in change else entry["target_event_id"]
                if "off_shelf" in change:
                    case.proof["availability"] = "off_shelf"
                    response = case.recheck(case.post(target_id))
                    assert response.status_code == 200, response.text
                else:
                    stored = next(row for row in source.rows("messages") if row["server_id"] == case.post(target_id)["message_id"])
                    raw = json.loads(stored["raw_json"])
                    event_id, _ = case.submit_native("1", reply_conversation_id=GROUP,
                        quote={"fields": [{"number": 2, "utf8": str(raw["data"]["clientMsgId"])}], "display_text": "1"})
                    case.deliver()
                    assert case.case.store.event_record(event_id)["result"]["accepted"] is True

        case.catalog_hook = note_final_product_read
        case.middle_hook = mutate_after_final_product_read
        case.offers(["trigger", "selected"])
        result = case.arrival_reply(purchase)
        assert len(observed) == 1
        positive = change in {"unchanged", "observed_forward"}
        assert len(native.arrival_calls) == (2 if positive else 1 if change == "claim_target" else 0), result
        first = result["actions"][0]
        assert first["action_key"] == observed[0]
        assert first["quote"]["event_id"] != result["trigger"]["event_id"]
        assert first["status"] == ("submitted" if positive else "not_sent")
        if change in {"claim_trigger", "claim_target", "trigger_off_shelf", "target_off_shelf"}:
            assert first["reason"] == "trigger_or_target_no_longer_recommendable"
