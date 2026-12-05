"""Verify ordinary followup controls through the real connected workbench UI."""

import json
import os
import socket

import pytest

from tests.test_scrm_automatic_group_followup import followup
from tests.test_trade_business import product
from tests.test_wecom_workbench_ingress import GROUP, wecom_workbench
from tests.test_workbench_connected_api import USERS
from tests.test_workbench_connectivity_followup import connected_followup
from tests.test_workbench_notifications_ui import snapshot, ui_script
from tests.workbench_browser import headless_browser


def test_no_response_detail_explains_current_policy_and_offers_direct_resume():
    demand = {"id": "demand-followup", "state": "paused", "pause_reason": "no_response",
              "human_paused": False, "effective_paused": True, "automation_after": 1796428700,
              "unanswered": 1, "condition_version": 2, "_version": 4, "filters": {"model": "15 Pro"},
              "merchant_id": "synthetic-buyer", "group_id": "synthetic-group", "updated_at": 1796428800}
    action = {"action_key": "followup:original", "kind": "message", "subject": demand["id"],
              "state": "submitted", "updated_at": 1796428800,
              "payload": {"followup": True, "text": "合成普通跟进", "conversation_id": "synthetic-group"},
              "outcome": {"state": "submitted", "receiver_visible": False, "purpose": "automatic_group_followup",
                          "association_verified": True, "receipt": {"status": "submitted", "raw_result": {
                              "type": 11029, "message_id": "fixture-followup-id", "decision": "submitted",
                              "private_payload": "forbidden-private-followup"}}}}
    ui_script(snapshot(synthetic=False, demands=[demand], actions=[action], policies={"version": 7, "values": {
        "aggregate_seconds": 60, "followup_daily_limit": 4, "unanswered_limit": 1,
        "followup_start_hour": 9, "followup_end_hour": 21}}), r"""
assert.match(page.innerHTML, /无回应，普通跟进已暂停/);
await click('matter', {kind: 'demand', id: 'demand-followup'});
assert.match(drawer.innerHTML, /aria-label="普通跟进状态"/);
assert.match(drawer.innerHTML, /1 \/ 1/);
assert.match(drawer.innerHTML, /当前策略版本<\/dt><dd>v7/);
assert.match(drawer.innerHTML, /60 秒/);
assert.match(drawer.innerHTML, /09:00–21:00/);
assert.match(drawer.innerHTML, /data-action="matter-pause">恢复事项/);
assert.match(drawer.innerHTML, /已提交、送达未核实/);
assert.match(drawer.innerHTML, /尚未核实接收方是否可见/);
assert.match(drawer.innerHTML, /aria-label="普通跟进回执"/);
assert.match(drawer.innerHTML, /普通跟进（独立自动用途）/);
assert.match(drawer.innerHTML, /followup:original/);
assert.match(drawer.innerHTML, /同动作关联<\/dt><dd>已核对/);
assert.match(drawer.innerHTML, /通道受理结果<\/dt><dd>已受理/);
assert.match(drawer.innerHTML, /收件人可见仍未核实/);
assert.match(drawer.innerHTML, /有限通道回执字段/);
assert.match(drawer.innerHTML, /fixture-followup-id/);
assert.doesNotMatch(drawer.innerHTML, /private_payload|forbidden-private-followup/);
await click('matter-pause');
assert.equal(modal.open, true);
assert.match(modal.innerHTML, /按最新状态重新判断/);
assert.match(modal.innerHTML, /上层暂停仍然生效，不集中补发旧消息/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#business", setup=r"""
responder = async path => path === '/api/matters/demand/demand-followup'
  ? {ok: true, json: async () => initial.demands[0]} : null;
""")


@pytest.mark.skipif(os.environ.get("CONNECTIVITY_FOLLOWUP_BROWSER") != "1",
                    reason="set CONNECTIVITY_FOLLOWUP_BROWSER=1 for isolated headless Chrome acceptance")
def test_headless_normal_followup_policy_pause_and_direct_resume(connected_followup):
    from playwright.sync_api import expect

    case = connected_followup
    case.policy(aggregate_seconds=120, followup_daily_limit=3, unanswered_limit=2,
                followup_start_hour=8, followup_end_hour=22)
    prior_version = case.state()["policies"]["version"]
    page_errors = []
    original_bind = socket.socket.bind

    def register_browser_loopback(connection, address):
        assert address == ("127.0.0.1", 0)
        result = original_bind(connection, address)
        case.ports.add(connection.getsockname()[1])
        return result

    case.patch.setattr(socket.socket, "bind", register_browser_loopback)
    with headless_browser() as (page, context):
        context.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(case.web_origin + "/") else route.abort())
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.goto(case.web_origin + "/#policies")
        page.locator('#login-form input[name="username"]').fill("admin")
        page.locator('#login-form input[name="password"]').fill(USERS["admin"]["password"])
        page.locator('#login-form button[type="submit"]').click()
        policy_form = page.locator('[data-admin-form="policy"]')
        expect(policy_form).to_be_visible()
        policy_form.locator('[name="aggregate_minutes"]').fill("1")
        policy_form.locator('[name="followup_daily_limit"]').fill("4")
        policy_form.locator('[name="unanswered_limit"]').fill("1")
        policy_form.locator('[name="followup_start_hour"]').select_option("09:00")
        policy_form.locator('[name="followup_end_hour"]').select_option("21:00")
        policy_form.locator('[data-action="admin-policy-preview"]').click()
        modal = page.locator("#modal")
        expect(modal).to_contain_text("策略变更预览")
        modal.locator('[name="reason"]').fill("合成界面验收：一分钟跟进、一次无回应暂停")
        with page.expect_response(lambda response: response.url == case.web_origin + "/api/workbench/policies"
                                  and response.request.method == "POST") as policy_saved:
            modal.locator("[data-modal-submit]").click()
        assert policy_saved.value.status == 200
        expect(modal).not_to_be_visible()
        policies = case.state()["policies"]
        assert policies["version"] == prior_version + 1
        assert {key: policies["values"][key] for key in (
            "aggregate_seconds", "followup_daily_limit", "unanswered_limit",
            "followup_start_hour", "followup_end_hour")} == {
                "aggregate_seconds": 60, "followup_daily_limit": 4, "unanswered_limit": 1,
                "followup_start_hour": 9, "followup_end_hour": 21}

        case.machine.vendor_result.update(private_payload={"full_response": "forbidden-private-followup"},
                                         credentials={"token": "forbidden-token-followup"},
                                         diagnostic="forbidden-diagnostic-followup")
        case.callback()
        case.catalog([product(model="15 Pro", group=GROUP)])
        case.clock.advance(60)
        case.run()
        demand, = case.state()["demands"]
        original, = [action for action in case.state()["actions"] if action["payload"].get("followup")]
        assert demand["state"] == "paused" and demand["pause_reason"] == "no_response"
        assert original["state"] == "submitted" and original["outcome"]["receiver_visible"] is False
        assert len(case.machine.calls) == 1

        page.goto(case.web_origin + "/#business")
        page.reload()
        page.locator(f'[data-action="matter"][data-kind="demand"][data-id="{demand["id"]}"]').click()
        detail = page.locator("#drawer-root .drawer")
        expect(detail).to_contain_text("无回应，普通跟进已暂停")
        status = detail.locator('[aria-label="普通跟进状态"]')
        expect(status).to_contain_text("1 / 1")
        expect(status).to_contain_text("1 / 4")
        expect(status).to_contain_text(f'v{policies["version"]}')
        expect(status).to_contain_text("60 秒")
        expect(status).to_contain_text("09:00–21:00")
        expect(detail.locator('[aria-label="动作与回执"]')).to_contain_text("已提交、送达未核实")

        def assert_followup_receipt():
            receipt = detail.locator('[aria-label="普通跟进回执"]')
            expect(receipt).to_be_visible()
            for text in ("普通跟进（独立自动用途）", original["action_key"], "已核对", "已受理",
                         "收件人可见仍未核实"):
                expect(receipt).to_contain_text(text)
            receipt.get_by_text("有限通道回执字段", exact=True).click()
            raw = json.loads(receipt.locator("details pre").inner_text())
            assert raw["message_id"] == "fixture-followup-id" and raw["decision"] == "submitted"
            assert not {"private_payload", "credentials", "diagnostic", "receiver_visible"} & raw.keys()
            for private in ("forbidden-private-followup", "forbidden-token-followup", "forbidden-diagnostic-followup"):
                expect(detail).not_to_contain_text(private)

        assert_followup_receipt()
        resume = detail.locator('[data-action="matter-pause"]')
        expect(resume).to_have_text("恢复事项")
        resume.click()
        expect(modal).to_contain_text("按最新状态重新判断")
        expect(modal).to_contain_text("上层暂停仍然生效，不集中补发旧消息")
        modal.locator('textarea[name="reason"]').fill("合成界面验收：直接恢复普通跟进事项")
        case.clock.advance(1)
        decision_path = f'/api/matters/demand/{demand["id"]}/decisions'
        with page.expect_response(lambda response: response.url == case.web_origin + decision_path
                                  and response.request.method == "POST") as resumed:
            modal.locator("[data-modal-submit]").click()
        assert resumed.value.status == 200
        expect(modal).not_to_be_visible()
        expect(status).to_contain_text("0 / 1")
        expect(detail.locator('[data-action="matter-pause"]')).to_have_text("暂停事项")
        after = case.state()
        current, = after["demands"]
        assert current["state"] == "active" and current["pause_reason"] == ""
        assert current["unanswered"] == 0 and current["automation_after"] == case.clock()
        assert current["quota"] == demand["quota"]
        retained = next(action for action in after["actions"] if action["action_key"] == original["action_key"])
        assert retained["state"] == "submitted" and retained["outcome"]["receiver_visible"] is False
        detail.locator(f'[data-action="matter"][data-kind="action"][data-id="{original["action_key"]}"]').click()
        expect(detail).to_contain_text("通知发送详情")
        expect(detail).to_contain_text("已提交、送达未核实")
        assert_followup_receipt()
        case.run()
        assert len(case.machine.calls) == 1
        assert page_errors == []
