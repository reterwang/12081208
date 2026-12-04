"""Seller reports through the normal records and same-action review UI."""
import pytest

from tests.test_workbench_notifications_ui import snapshot, ui_script


def sold_action(state="unknown", *, outcome=None):
    inventory = {"products": [{"id": "phone-original", "stock_id": "shared-stock", "seller_id": "seller-stable",
                   "group_id": "group-stable", "quantity": 3, "status": "active", "version": "stock<revision-A>"}],
                 "quantity_reliable": True, "permission_checked": True,
                 "query_receipt": {"outcome": "matched", "queried_at": 1796428791,
                     "query": {"viewer_id": "seller-stable", "seller_id": "seller-stable", "group_id": "group-stable"},
                     "source": {"id": "synthetic-inventory", "domain": "synthetic", "dataset_id": "sold-fixture",
                                "version": "inventory-source-A", "observed_at": 1796428791},
                     "coverage": {"complete": True, "basis": "complete_query"}}}
    evidence = {"original_event_id": "original-event", "original_message_id": "original-message",
                "original_batch_id": "original-batch", "short_link": "https://goods.invalid/original",
                "association_revision": "association-A", "inventory": inventory,
                "original_route": {"scope": "scope-sold", "account_id": "account-stable", "binding_id": "binding-stable",
                                   "group_id": "group-stable", "epoch": 4}}
    payload = {"operation": "mark_sold", "publication_id": "seller-report-anchor", "product_ids": ["phone-original"],
               "merchant_id": "seller-stable", "group_id": "group-stable", "sale_quantity": 1, "all_sold": False,
               "source": "seller_report", "platform_order": False, "event_ids": ["sold-event"], "batch_id": "sold-batch",
               "scope": "scope-sold", "expected_versions": {"phone-original": "stock<revision-A>"}, "sale_evidence": evidence}
    receipt = {"state": "submitted", "action_key": "sale:batch-sold", "operation": "mark_sold",
               "scope": "scope-sold", "publication_id": "seller-report-anchor", "merchant_id": "seller-stable",
               "group_id": "group-stable", "product_ids": ["phone-original"], "sale_quantity": 1, "all_sold": False,
               "expected_versions": payload["expected_versions"], "receipt_id": "receipt-execute", "attempt": 1,
               "source": inventory["query_receipt"]["source"], "permission_checked": True, "effect_verified": False}
    inspected = {**receipt, "state": "unknown", "receipt_id": "receipt-inspect"}
    return {"action_key": "sale:batch-sold", "kind": "backend", "group_id": "group-stable", "subject": "seller-report-anchor",
            "state": state, "_version": 7, "updated_at": 1796428800, "attempts": 1, "payload": payload,
            "outcome": outcome if outcome is not None else {"state": "unknown", "phase": "inspect",
                "reason": "sold_receipt_unverified", "association_verified": False, "receipt": inspected},
            "evidence": [
                {"name": "sold_preflight", "created_at": 1796428795, "data": {"state": "verified", "evidence": inventory}},
                {"name": "sold_receipt", "created_at": 1796428797,
                 "data": {"phase": "execute", "attempt": 1, "receipt": receipt,
                          "judgment": {"state": "submitted", "reason": "sold_submitted", "association_verified": True}}},
                {"name": "sold_receipt", "created_at": 1796428800,
                 "data": {"phase": "inspect", "attempt": 1, "receipt": inspected,
                          "judgment": {"state": "unknown", "reason": "sold_receipt_unverified", "association_verified": False}}}]}


ACTION_READER = r"""
responder = async path => path === '/api/matters/action/sale%3Abatch-sold'
  ? {ok: true, json: async () => initial.actions[0]} : null;
"""


def test_records_open_seller_report_source_inventory_and_receipt_history_without_writing():
    ui_script(snapshot(actions=[sold_action()]), r"""
assert.match(page.innerHTML, /卖家报售/);
assert.doesNotMatch(page.innerHTML, /货源变更动作|会员状态同步/);
await click('record-detail', {kind: 'action', id: 'sale:batch-sold'});
const visible = drawer.innerHTML.split('<details class="technical-details"')[0];
for (const value of ['卖家报售', 'seller_report', 'platform_order=false', '原帖关联', 'original-event', 'original-message',
  'original-batch', 'https://goods.invalid/original', 'seller-report-anchor', 'association-A', 'sold-event', 'sold-batch',
  'scope-sold', 'account-stable', 'binding-stable', 'group-stable', 'seller-stable', 'phone-original', '报售数量', '1 台',
  '部分报售', '预期库存版本', 'stock&lt;revision-A&gt;', '复核时可售', '3 台', 'shared-stock', 'synthetic-inventory',
  '提交前复核', '同动作核实结果', '关联未核实', '回执历史', '执行提交', '同动作只读核对',
  'receipt-execute', 'receipt-inspect', 'sold_receipt_unverified']) assert.ok(visible.includes(value), value);
assert.doesNotMatch(visible, /<input|<select|name="(?:product|quantity)"/);
assert.match(drawer.innerHTML, /data-action="inspect-action"/);
assert.doesNotMatch(drawer.innerHTML, /data-action="retry-action"/);
await click('refresh');
assert.ok(journal.every(([, method]) => method === 'GET'));
""", setup=ACTION_READER)


@pytest.mark.parametrize("allowed,label", [(False, "写权限未核实"), (True, "写权限已核实")])
def test_inventory_read_permission_does_not_replace_explicit_sale_write_authority(allowed, label):
    action = sold_action()
    if allowed:
        action["payload"]["sale_evidence"]["sale_permission"] = {
            "allowed": True, "current": True, "operation": "mark_sold", "scope": "scope-sold",
            "viewer_id": "seller-stable", "merchant_id": "seller-stable", "seller_id": "seller-stable",
            "group_id": "group-stable", "product_ids": ["phone-original"],
            "expected_versions": action["payload"]["expected_versions"]}
    ui_script(snapshot(actions=[action]), r"""
await click('record-detail', {kind: 'action', id: 'sale:batch-sold'});
assert.match(drawer.innerHTML, /报售写权限依据/);
assert.ok(drawer.innerHTML.includes(__LABEL__));
assert.ok(journal.every(([, method]) => method === 'GET'));
""".replace("__LABEL__", repr(label)), setup=ACTION_READER)


FORM_SUBMITTER = r"""
let reasonValue = '';
globalThis.FormData = class { *[Symbol.iterator]() {yield ['reason', reasonValue];} };
const errorBox = {hidden: true, isConnected: true};
const form = {dataset: {}, querySelector: selector => selector === '.form-error' ? errorBox : null,
  closest: selector => selector === '#modal' ? modal : null};
const submit = async () => handlers.submit({target: form, preventDefault() {}});
"""


def test_seller_report_inspection_keeps_its_reason_and_requires_a_new_decision_after_conflict():
    ui_script(snapshot(actions=[sold_action()]), r"""
let currentAction = {...initial.actions[0], _version: 9};
const requests = [];
responder = async (path, options) => {
  if (path.endsWith('/inspect')) {
    requests.push({body: JSON.parse(options.body), headers: options.headers});
    if (requests.length === 1) {
      currentAction = {...currentAction, _version: 10, outcome: {...currentAction.outcome, reason: 'sold_effect_unknown'}};
      return {ok: false, status: 409, json: async () => ({error: 'action version changed'})};
    }
    currentAction = {...currentAction, _version: 11, state: 'confirmed', outcome: {state: 'confirmed', phase: 'inspect',
      reason: 'sold_effect_verified', association_verified: true, receipt: {receipt_id: 'receipt-final'}}};
    return {ok: true, json: async () => currentAction};
  }
  if (path === '/api/matters/action/sale%3Abatch-sold') return {ok: true, json: async () => currentAction};
  return null;
};
await click('record-detail', {kind: 'action', id: 'sale:batch-sold'});
await click('inspect-action');
assert.match(modal.innerHTML, /核对同一卖家报售动作/);
assert.match(modal.innerHTML, /不重新提交卖家报售/);
reasonValue = '  人工核对本人的原帖报售  ';
await submit();
assert.equal(requests.length, 1);
assert.deepEqual(requests[0].body, {expected_version: 9, reason: '人工核对本人的原帖报售'});
assert.equal(requests[0].headers['X-CSRF-Token'], 'synthetic-csrf');
assert.equal(modal.open, false);
assert.match(drawer.innerHTML, /v10/);
assert.match(drawer.innerHTML, /sold_effect_unknown/);
assert.match(toast.innerHTML, /版本已变化/);
await click('inspect-action');
assert.match(modal.innerHTML, /人工核对本人的原帖报售/);
await submit();
assert.deepEqual(requests[1].body, {expected_version: 10, reason: '人工核对本人的原帖报售'});
assert.match(drawer.innerHTML, /同动作效果已核实/);
assert.match(drawer.innerHTML, /sold_effect_verified/);
assert.match(drawer.innerHTML, /receipt-execute/);
assert.match(drawer.innerHTML, /receipt-inspect/);
assert.doesNotMatch(drawer.innerHTML, /data-action="retry-action"/);
assert.ok(journal.filter(([, method]) => method === 'POST').every(([path]) => path.endsWith('/inspect')));
""", setup=FORM_SUBMITTER + "sessionPayload.csrf = 'synthetic-csrf';")


RETRY_PROOF = {"state": "blocked", "phase": "inspect", "reason": "sold_not_executed", "definitely_not_executed": True,
               "same_key_retry_allowed": True, "association_verified": True, "proof_basis": "same_action_inspection",
               "receipt": {"receipt_id": "not-executed-proof"}}


def test_verified_seller_report_retry_requires_a_reason_and_preserves_the_original_action():
    ui_script(snapshot(actions=[sold_action("blocked", outcome=RETRY_PROOF)]), r"""
let currentAction = {...initial.actions[0], _version: 12};
const requests = [];
responder = async (path, options) => {
  if (path.endsWith('/decisions')) {
    requests.push([path, JSON.parse(options.body)]);
    currentAction = {...currentAction, _version: 13, state: 'queued'};
    return {ok: true, json: async () => currentAction};
  }
  if (path === '/api/matters/action/sale%3Abatch-sold') return {ok: true, json: async () => currentAction};
  return null;
};
await click('record-detail', {kind: 'action', id: 'sale:batch-sold'});
assert.match(drawer.innerHTML, /data-action="retry-action"/);
await click('retry-action');
assert.match(modal.innerHTML, /卖家报售/);
assert.match(modal.innerHTML, /原动作键/);
assert.match(modal.innerHTML, /库存、数量、版本和权限/);
assert.doesNotMatch(modal.innerHTML, /<input|<select|name="(?:product|quantity)"/);
reasonValue = '   ';
await submit();
assert.equal(requests.length, 0);
assert.equal(errorBox.hidden, false);
assert.match(errorBox.textContent, /请填写决定原因/);
reasonValue = '  已核实同一报售动作未执行且允许原键重试  ';
await submit();
assert.deepEqual(requests, [['/api/matters/action/sale%3Abatch-sold/decisions', {
  decision: 'retry', expected_version: 12, reason: '已核实同一报售动作未执行且允许原键重试'}]]);
assert.equal(modal.open, false);
assert.match(drawer.innerHTML, /sale:batch-sold/);
assert.doesNotMatch(drawer.innerHTML, /data-action="retry-action"/);
""", setup=FORM_SUBMITTER)


def test_report_anchor_opens_its_original_source_and_report_action_without_publication_editing():
    anchor = {"id": "seller-report-anchor", "state": "partially_sold", "merchant_id": "seller-stable", "group_id": "group-stable",
              "seller_report_anchor": True, "source": "seller_report", "platform_order": False, "_version": 3,
              "batch_id": "original-batch", "product_ids": ["phone-original"], "source_message_ids": ["original-event"],
              "source_native_message_ids": ["original-message"], "source_links": ["https://goods.invalid/original"],
              "association_version": 4, "original_route": sold_action()["payload"]["sale_evidence"]["original_route"]}
    ui_script(snapshot(publications=[anchor], actions=[sold_action()]), r"""
responder = async path => path === '/api/matters/publication/seller-report-anchor'
  ? {ok: true, json: async () => initial.publications[0]}
  : path === '/api/matters/action/sale%3Abatch-sold' ? {ok: true, json: async () => initial.actions[0]} : null;
assert.match(page.innerHTML, /卖家报售关联/);
await click('matter', {kind: 'publication', id: 'seller-report-anchor'});
for (const value of ['卖家报售关联', '本地', 'seller_report', 'platform_order=false', 'original-event', 'original-message',
  'original-batch', 'https://goods.invalid/original', 'seller-stable', 'group-stable', 'phone-original', '报售结果待核实']) {
  assert.ok(drawer.innerHTML.includes(value), value);
}
assert.doesNotMatch(drawer.innerHTML, /data-action="(?:correct|matter-pause)"|<input|<select/);
assert.match(drawer.innerHTML, /data-kind="action" data-id="sale:batch-sold"/);
await click('matter', {kind: 'action', id: 'sale:batch-sold'});
assert.match(drawer.innerHTML, /核对同一卖家报售动作|回执历史/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#business/publication")


@pytest.mark.parametrize("state,changes,allowed", [
    ("blocked", {}, True),
    ("blocked", {"definitely_not_executed": False, "definitely_not_sent": True}, False),
    ("blocked", {"phase": "execute"}, False),
    ("blocked", {"phase": None}, False),
    ("blocked", {"same_key_retry_allowed": False}, False),
    ("blocked", {"same_key_retry_allowed": "true"}, False),
    ("blocked", {"association_verified": False}, False),
    ("blocked", {"proof_basis": "local_preflight"}, False),
    ("unknown", {}, False),
    ("submitted", {}, False),
])
def test_seller_report_retry_requires_inspected_same_action_proof_and_explicit_permission(state, changes, allowed):
    action = sold_action(state, outcome={**RETRY_PROOF, **changes})
    ui_script(snapshot(actions=[action]), r"""
await click('record-detail', {kind: 'action', id: 'sale:batch-sold'});
assert.equal(drawer.innerHTML.includes('data-action="retry-action"'), __ALLOWED__);
assert.ok(journal.every(([, method]) => method === 'GET'));
""".replace("__ALLOWED__", str(allowed).lower()), setup=ACTION_READER)


@pytest.mark.parametrize("reason", ["", "   "])
def test_seller_report_inspection_rejects_a_blank_reason_before_request(reason):
    ui_script(snapshot(actions=[sold_action()]), r"""
await click('record-detail', {kind: 'action', id: 'sale:batch-sold'});
await click('inspect-action');
reasonValue = __REASON__;
await submit();
assert.ok(journal.every(([, method]) => method === 'GET'));
assert.equal(errorBox.hidden, false);
assert.match(errorBox.textContent, /请填写核对原因/);
assert.equal(modal.open, true);
""".replace("__REASON__", repr(reason)), setup=ACTION_READER + FORM_SUBMITTER)


def test_reply_admin_can_read_seller_report_history_without_write_controls():
    ui_script(snapshot(actions=[sold_action("blocked", outcome=RETRY_PROOF)]), r"""
await click('record-detail', {kind: 'action', id: 'sale:batch-sold'});
assert.match(drawer.innerHTML, /卖家报售|回执历史/);
assert.doesNotMatch(drawer.innerHTML, /data-action="inspect-action"|data-action="retry-action"/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", setup=ACTION_READER + "sessionPayload.role = 'reply_admin';")


def test_seller_report_history_is_finite_escaped_and_keeps_unknown_receipts_after_authority_changes():
    action = sold_action(outcome={"state": "unknown", "phase": "inspect", "reason": "sold_authority_changed",
                                  "association_verified": False})
    receipt = action["evidence"][1]["data"]["receipt"]
    receipt["receipt_id"] = "receipt<script>unsafe()</script>"
    receipt["authorization"] = "hidden-provider-secret"
    receipt["source"]["token"] = "hidden-source-secret"
    action["evidence"].append({"name": "sold_preflight", "created_at": 1796428801,
                               "data": {"state": "blocked", "reason": "sold_changed_before_execution"}})
    ui_script(snapshot(actions=[action]), r"""
await click('record-detail', {kind: 'action', id: 'sale:batch-sold'});
for (const value of ['receipt&lt;script&gt;unsafe()&lt;/script&gt;', 'receipt-inspect', 'synthetic-inventory',
  'inventory-source-A', '当前原帖、身份或权限已变化', '提交前来源、库存或权限已变化', '原库存核对快照', '3 台']) {
  assert.ok(drawer.innerHTML.includes(value), value);
}
assert.doesNotMatch(drawer.innerHTML, /<script>|hidden-provider-secret|hidden-source-secret|同动作效果已核实/);
assert.doesNotMatch(drawer.innerHTML, /data-action="retry-action"/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", setup=ACTION_READER)
