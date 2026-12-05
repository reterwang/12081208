"""Membership synchronization through the normal records and action UI."""
import pytest

from tests.test_workbench_notifications_ui import snapshot, ui_script


def membership_action(state="unknown", *, membership_state="left", outcome=None):
    target = {"scope": "scope-membership", "account_id": "account-stable", "binding_id": "binding-stable",
              "group_id": "group-stable", "sender_id": "sender-stable", "merchant_id": "merchant-stable"}
    evidence = {"target": target, "state": membership_state,
                "source": {"id": "membership-authority", "domain": "synthetic", "dataset_id": "member-fixture",
                           "version": "opaque<revision-A>", "observed_at": 1796428791},
                "source_change": {"id": "native-membership-change", "revision": 17},
                "current": True, "permission_checked": True, "sync_allowed": True}
    execute_receipt = {"state": "submitted", "action_key": "membership:batch-member", "operation": "sync_membership",
                       "target": target, "membership_state": membership_state, "remove_group_display_only": True,
                       "source_change": evidence["source_change"], "source": evidence["source"], "attempt": 1,
                       "receipt_id": "receipt-execute", "permission_checked": True}
    inspect_receipt = {**execute_receipt, "state": "unknown", "receipt_id": "receipt-inspect"}
    return {"action_key": "membership:batch-member", "kind": "backend", "group_id": "group-stable",
            "subject": "batch-member", "state": state, "_version": 7, "updated_at": 1796428800, "attempts": 1,
            "payload": {"operation": "sync_membership", "merchant_id": "merchant-stable", "group_id": "group-stable",
                        "membership_state": membership_state, "remove_group_display_only": True, "membership_evidence": evidence},
            "outcome": outcome if outcome is not None else {"state": "unknown", "reason": "membership_receipt_unverified",
                        "phase": "inspect", "association_verified": False, "receipt": inspect_receipt},
            "evidence": [
                {"name": "membership_preflight", "created_at": 1796428795,
                 "data": {"state": "verified", "evidence": evidence}},
                {"name": "membership_receipt", "created_at": 1796428797,
                 "data": {"phase": "execute", "attempt": 1, "receipt": execute_receipt,
                          "judgment": {"state": "submitted", "reason": "membership_submitted", "association_verified": True}}},
                {"name": "membership_receipt", "created_at": 1796428800,
                 "data": {"phase": "inspect", "attempt": 1, "receipt": inspect_receipt,
                          "judgment": {"state": "unknown", "reason": "membership_receipt_unverified", "association_verified": False}}}]}


ACTION_READER = r"""
responder = async path => path === '/api/matters/action/membership%3Abatch-member'
  ? {ok: true, json: async () => initial.actions[0]} : null;
"""


@pytest.mark.parametrize("membership_state,label", [("left", "已离开"), ("joined", "已加入")])
def test_records_open_membership_target_source_and_receipt_history_without_writing(membership_state, label):
    action = membership_action(membership_state=membership_state)
    ui_script(snapshot(actions=[action]), r"""
assert.match(page.innerHTML, /会员状态同步/);
assert.doesNotMatch(page.innerHTML, /货源变更动作/);
await click('record-detail', {kind: 'action', id: 'membership:batch-member'});
const visible = drawer.innerHTML.split('<details class="technical-details"')[0];
for (const value of ['会员状态同步', '权威状态判断', '范围', 'scope-membership', 'account-stable', 'binding-stable',
  'group-stable', 'sender-stable', 'merchant-stable', 'membership-authority', '合成来源', 'member-fixture',
  'opaque&lt;revision-A&gt;', '源观测时间', 'native-membership-change', '17', '提交前复核',
  '当前来源判断', '同动作核实结果', '关联未核实', '回执历史', '执行提交', '同动作只读核对',
  'receipt-execute', 'receipt-inspect', 'membership_receipt_unverified', '仅移除本群展示']) {
  assert.ok(visible.includes(value), value);
}
assert.ok(visible.includes(__MEMBERSHIP_LABEL__));
assert.doesNotMatch(visible, /已售出|已售完|<input|<select|name="(?:member|state)"/);
assert.match(drawer.innerHTML, /data-action="inspect-action"/);
assert.doesNotMatch(drawer.innerHTML, /data-action="retry-action"/);
await click('refresh');
assert.ok(journal.every(([, method]) => method === 'GET'));
""".replace("__MEMBERSHIP_LABEL__", repr(label)), setup=ACTION_READER)


RETRY_PROOF = {"state": "blocked", "phase": "inspect", "reason": "membership_not_executed",
               "definitely_not_executed": True, "same_key_retry_allowed": True, "association_verified": True,
               "proof_basis": "same_action_inspection", "receipt": {"receipt_id": "not-executed-proof"}}


@pytest.mark.parametrize("state,changes,allowed", [
    ("blocked", {}, True),
    ("blocked", {"definitely_not_executed": False, "definitely_not_sent": True}, False),
    ("blocked", {"same_key_retry_allowed": False}, False),
    ("blocked", {"same_key_retry_allowed": "true"}, False),
    ("blocked", {"association_verified": False}, False),
    ("blocked", {"proof_basis": "execute_rejection"}, False),
    ("unknown", {}, False),
    ("submitted", {}, False),
])
def test_membership_retry_requires_verified_same_action_non_execution_and_permission(state, changes, allowed):
    action = membership_action(state, outcome={**RETRY_PROOF, **changes})
    ui_script(snapshot(actions=[action]), r"""
await click('record-detail', {kind: 'action', id: 'membership:batch-member'});
assert.equal(drawer.innerHTML.includes('data-action="retry-action"'), __ALLOWED__);
assert.ok(journal.every(([, method]) => method === 'GET'));
""".replace("__ALLOWED__", str(allowed).lower()), setup=ACTION_READER)


def test_reply_admin_can_read_membership_history_without_inspection_or_retry_controls():
    action = membership_action("blocked", outcome=RETRY_PROOF)
    ui_script(snapshot(actions=[action]), r"""
await click('record-detail', {kind: 'action', id: 'membership:batch-member'});
assert.match(drawer.innerHTML, /会员状态同步|回执历史/);
assert.doesNotMatch(drawer.innerHTML, /data-action="inspect-action"|data-action="retry-action"/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", setup=ACTION_READER + "sessionPayload.role = 'reply_admin';")


FORM_SUBMITTER = r"""
let reasonValue = '';
globalThis.FormData = class { *[Symbol.iterator]() {yield ['reason', reasonValue];} };
const errorBox = {hidden: true, isConnected: true};
const form = {dataset: {}, querySelector: selector => selector === '.form-error' ? errorBox : null,
  closest: selector => selector === '#modal' ? modal : null};
const submit = async () => handlers.submit({target: form, preventDefault() {}});
"""


@pytest.mark.parametrize("reason", ["", "   "])
def test_inspection_requires_a_non_blank_reason_before_the_public_request(reason):
    ui_script(snapshot(actions=[membership_action()]), r"""
await click('record-detail', {kind: 'action', id: 'membership:batch-member'});
await click('inspect-action');
assert.match(modal.innerHTML, /核对原因（必填）/);
assert.match(modal.innerHTML, /name="reason" required/);
reasonValue = __REASON__;
await submit();
assert.ok(journal.every(([, method]) => method === 'GET'));
assert.equal(errorBox.hidden, false);
assert.match(errorBox.textContent, /请填写核对原因/);
assert.equal(modal.open, true);
""".replace("__REASON__", repr(reason)), setup=ACTION_READER + FORM_SUBMITTER)


def test_inspection_uses_current_detail_version_and_requires_a_new_decision_after_conflict():
    ui_script(snapshot(actions=[membership_action()]), r"""
let currentAction = {...initial.actions[0], _version: 9};
const requests = [];
responder = async (path, options) => {
  if (path.endsWith('/inspect')) {
    requests.push({body: JSON.parse(options.body), headers: options.headers});
    if (requests.length === 1) {
      currentAction = {...currentAction, _version: 10, outcome: {...currentAction.outcome,
        reason: 'membership_effect_unknown'}};
      return {ok: false, status: 409, json: async () => ({error: 'action version changed'})};
    }
    currentAction = {...currentAction, _version: 11, state: 'confirmed', outcome: {state: 'confirmed',
      phase: 'inspect', reason: 'membership_effect_verified', association_verified: true, receipt: {receipt_id: 'receipt-final'}}};
    return {ok: true, json: async () => currentAction};
  }
  if (path === '/api/matters/action/membership%3Abatch-member') return {ok: true, json: async () => currentAction};
  return null;
};
await click('record-detail', {kind: 'action', id: 'membership:batch-member'});
await click('inspect-action');
reasonValue = '  合成人工核对原会员同步动作  ';
await submit();
assert.equal(requests.length, 1);
assert.deepEqual(requests[0].body, {expected_version: 9, reason: '合成人工核对原会员同步动作'});
assert.equal(requests[0].headers['X-CSRF-Token'], 'synthetic-csrf');
assert.equal(modal.open, false);
assert.match(drawer.innerHTML, /v10/);
assert.match(drawer.innerHTML, /membership_effect_unknown/);
assert.match(toast.innerHTML, /版本已变化/);
await click('inspect-action');
await submit();
assert.equal(requests.length, 2);
assert.deepEqual(requests[1].body, {expected_version: 10, reason: '合成人工核对原会员同步动作'});
assert.match(drawer.innerHTML, /同动作效果已核实/);
assert.match(drawer.innerHTML, /membership_effect_verified/);
assert.doesNotMatch(drawer.innerHTML, /data-action="retry-action"/);
assert.ok(journal.filter(([, method]) => method === 'POST').every(([path]) => path.endsWith('/inspect')));
""", setup=FORM_SUBMITTER + "sessionPayload.csrf = 'synthetic-csrf';")


def test_verified_retry_keeps_the_original_action_and_requires_a_reason():
    ui_script(snapshot(actions=[membership_action("blocked", outcome=RETRY_PROOF)]), r"""
let currentAction = {...initial.actions[0], _version: 12};
const requests = [];
responder = async (path, options) => {
  if (path.endsWith('/decisions')) {
    requests.push([path, JSON.parse(options.body)]);
    currentAction = {...currentAction, _version: 13, state: 'queued'};
    return {ok: true, json: async () => currentAction};
  }
  if (path === '/api/matters/action/membership%3Abatch-member') return {ok: true, json: async () => currentAction};
  return null;
};
await click('record-detail', {kind: 'action', id: 'membership:batch-member'});
await click('retry-action');
assert.match(modal.innerHTML, /原动作键/);
assert.match(modal.innerHTML, /决定原因（必填）/);
reasonValue = '   ';
await submit();
assert.equal(requests.length, 0);
assert.equal(errorBox.hidden, false);
assert.match(errorBox.textContent, /请填写决定原因/);
reasonValue = '  已核对本动作明确未执行并允许同键重试  ';
await submit();
assert.deepEqual(requests, [['/api/matters/action/membership%3Abatch-member/decisions', {
  decision: 'retry', expected_version: 12, reason: '已核对本动作明确未执行并允许同键重试'}]]);
assert.equal(modal.open, false);
assert.match(drawer.innerHTML, /membership:batch-member/);
assert.doesNotMatch(drawer.innerHTML, /data-action="retry-action"/);
""", setup=FORM_SUBMITTER)


@pytest.mark.parametrize("kind,proof", [
    ("message", {"definitely_not_sent": True}),
    ("backend", {"definitely_not_executed": True}),
])
def test_other_action_types_retain_their_existing_proof_and_inspection_controls(kind, proof):
    payload = {"operation": "mark_sold"}
    cases = [(proof, True)]
    if kind == "backend":
        source = {"id": "sold-authority", "domain": "synthetic", "dataset_id": "sold-fixture",
                  "version": "stock-source-A", "observed_at": 1796428791}
        payload = {"operation": "mark_sold", "scope": "scope-sold", "merchant_id": "merchant-stable", "group_id": "group-stable",
                   "product_ids": ["phone-original"], "sale_quantity": 1, "all_sold": False,
                   "expected_versions": {"phone-original": "stock-version-A"},
                   "sale_evidence": {"inventory": {"query_receipt": {"source": source}}}}
        receipt = {**{field: payload[field] for field in ("operation", "scope", "merchant_id", "group_id", "product_ids",
                   "sale_quantity", "all_sold", "expected_versions")}, "state": "blocked", "action_key": "membership:batch-member",
                   "attempt": 1, "receipt_id": "same-sold-action-proof", "source": source, "permission_checked": True,
                   "definitely_not_executed": True, "same_key_retry_allowed": True}
        cases = [({"state": "blocked", "phase": "inspect", "definitely_not_executed": True, "same_key_retry_allowed": True,
                   "association_verified": True, "proof_basis": "same_action_inspection", "receipt": receipt}, True), (proof, False)]
    for outcome, allowed in cases:
        action = {**membership_action("blocked", outcome=outcome), "kind": kind, "payload": payload}
        ui_script(snapshot(actions=[action]), r"""
await click('matter', {kind: 'action', id: 'membership:batch-member'});
assert.equal(drawer.innerHTML.includes('data-action="retry-action"'), __ALLOWED__);
assert.match(drawer.innerHTML, /data-action="inspect-action"/);
assert.doesNotMatch(drawer.innerHTML, /<h1>会员状态同步<\/h1>/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""".replace("__ALLOWED__", str(allowed).lower()), setup=ACTION_READER)


def test_changed_authority_and_blocked_preflight_keep_the_original_evidence_labelled_as_a_snapshot():
    action = membership_action(outcome={"state": "unknown", "phase": "inspect",
                                       "reason": "membership_authority_changed", "association_verified": False,
                                       "receipt": {"receipt_id": "original-receipt"}})
    action["evidence"].append({"name": "membership_preflight", "created_at": 1796428801,
                               "data": {"state": "blocked", "reason": "membership_changed_before_execution"}})
    ui_script(snapshot(actions=[action]), r"""
await click('record-detail', {kind: 'action', id: 'membership:batch-member'});
const visible = drawer.innerHTML.split('<details class="technical-details"')[0];
for (const value of ['原权威状态判断', '快照', '查看或刷新不重新读取权威来源',
  '当前权威状态或权限已变化', '提交前状态或权限已变化，原动作未提交']) assert.ok(visible.includes(value), value);
assert.match(visible, /已离开/);
assert.doesNotMatch(visible, /同动作效果已核实/);
assert.doesNotMatch(drawer.innerHTML, /data-action="retry-action"/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", setup=ACTION_READER)
