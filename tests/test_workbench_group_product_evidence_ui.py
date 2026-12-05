"""Normal group tray review controls and source evidence in the workbench UI."""
import copy

from tests.test_workbench_notifications_ui import snapshot, ui_script


POST = {"event_id": "source-ui", "message_id": "native-ui", "merchant_id": "seller-ui", "group_id": "group-ui",
        "account_id": "account-ui", "binding_id": "binding-ui", "occurred_at": 1796428700,
        "text": "原始卖货消息 <script>bad()</script>", "short_link": "https://short.invalid/ui",
        "wecom_group_current": True, "recheck_revision": "revision-ui",
        "recommendation": {"state": "unknown", "reasons": ["not_checked"], "evidence": []},
        "first_sale": {"state": "unknown", "reasons": ["orders_uncovered", "claims_uncovered"], "coverage": {}},
        "evidence_check": {"read_at": None, "observed_at": None, "source": None, "error": "not_checked"}}


def test_explicit_review_posts_only_current_revision_and_renders_readback():
    ui_script(snapshot(group_product_posts=[POST]), r"""
assert.match(page.innerHTML, /data-action="group-product-recheck"/);
assert.match(page.innerHTML, /尚未读取/);
assert.match(page.innerHTML, /&lt;script&gt;bad\(\)&lt;\/script&gt;/);
assert.ok(journal.every(([, method]) => method === 'GET'));
let finish;
let submissions = 0;
responder = async (path, options) => {
  if (path !== '/api/workbench/group-product-posts/source-ui/recheck') return null;
  submissions++;
  assert.equal(options.method, 'POST');
  assert.deepEqual(JSON.parse(options.body), {expected_revision: 'revision-ui'});
  await new Promise(resolve => {finish = resolve;});
  return {ok: true, json: async () => ({...initial.group_product_posts[0], recheck_revision: 'checked-ui',
    evidence_check: {read_at: 1796428800, observed_at: 1796428750, source: 'reader-ui', error: null},
    recommendation: {state: 'excluded', reasons: ['claim'], evidence: [{kind: 'claim', source: 'wecom_native_quote',
      occurred_at: 1796428740, message_id: 'claim-ui'}]},
    first_sale: {state: 'claimed', reasons: [], coverage: {orders_complete: true, claims_complete: true},
      first: {kind: 'claim'}}})};
};
const pending = click('group-product-recheck', {id: 'source-ui'});
await tick();
assert.match(page.innerHTML, /复核中/);
await click('group-product-recheck', {id: 'source-ui'});
assert.equal(submissions, 1);
finish();
await pending;
for (const value of ['已认领', '交易认领', 'wecom_native_quote', 'claim-ui', '我方读取时间',
  '源观测时间', 'reader-ui', '订单历史覆盖：完整', '认领覆盖：完整']) assert.ok(page.innerHTML.includes(value), value);
assert.doesNotMatch(page.innerHTML, /首台成交已核实|首台成交 ·/);
assert.equal(journal.filter(([, method]) => method === 'POST').length, 1);
""", initial_hash="#business/group-product-posts")


def test_conflict_stays_visible_and_does_not_retry_the_read():
    ui_script(snapshot(group_product_posts=[POST]), r"""
responder = async path => path.endsWith('/recheck')
  ? {ok: false, status: 409, json: async () => ({error: '<changed>'})} : null;
await click('group-product-recheck', {id: 'source-ui'});
assert.match(page.innerHTML, /版本已变化/);
assert.match(page.innerHTML, /&lt;changed&gt;/);
assert.match(page.innerHTML, /先刷新/);
assert.equal(journal.filter(([, method]) => method === 'POST').length, 1);
assert.doesNotMatch(page.innerHTML, /核实可推荐/);
""", initial_hash="#business/group-product-posts")


def test_simulation_and_reply_admin_do_not_expose_executable_review():
    for role, mode in (("operator", "simulation"), ("reply_admin", "connected")):
        ui_script(snapshot(group_product_posts=[POST]), r"""
assert.doesNotMatch(page.innerHTML, /data-action="group-product-recheck"/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#business/group-product-posts",
            setup=f"sessionPayload.role = '{role}'; sessionPayload.mode = '{mode}';")


def test_source_times_coverage_and_shipment_are_separate_and_revoked_review_is_disabled():
    post = copy.deepcopy(POST)
    post.update(wecom_group_current=False, evidence_check={"read_at": 1796428800, "observed_at": 1796428700,
                "source": "prior-reader", "error": "wecom_group_not_active"})
    post["recommendation"] = {"state": "excluded", "reasons": ["wecom_group_not_active"],
        "evidence": [{"kind": "shipment", "source": "prior-reader", "order_id": "shipment-ui", "occurred_at": 1796428700}]}
    post["first_sale"] = {"state": "confirmed", "first": {"kind": "shipment"}, "reasons": ["orders_uncovered"],
                          "coverage": {"orders_complete": False, "claims_complete": True}}
    ui_script(snapshot(group_product_posts=[post]), r"""
for (const value of ['首台成交已核实', 'shipment-ui', '我方读取时间', '源观测时间',
  '订单历史覆盖：不足', '认领覆盖：完整', '仅供回看']) assert.ok(page.innerHTML.includes(value), value);
assert.match(page.innerHTML, /data-action="group-product-recheck"[^>]*disabled/);
""", initial_hash="#business/group-product-posts")


def test_expired_review_session_can_log_in_and_review_again():
    ui_script(snapshot(group_product_posts=[POST]), r"""
let submissions = 0;
responder = async (path, options) => {
  if (path === '/api/session' && options.method === 'POST') return {ok: true, json: async () => ({...sessionPayload})};
  if (!path.endsWith('/recheck')) return null;
  submissions++;
  return submissions === 1 ? {ok: false, status: 401, json: async () => ({error: 'expired'})}
    : {ok: true, json: async () => initial.group_product_posts[0]};
};
await click('group-product-recheck', {id: 'source-ui'});
const form = {dataset: {form: 'login'}, elements: {username: {value: 'operator-01'}, password: {value: 'synthetic'}},
  querySelectorAll: () => [], querySelector: () => ({hidden: true}), isConnected: true};
await handlers.submit({target: form, preventDefault() {}});
assert.doesNotMatch(page.innerHTML, /复核中/);
await click('group-product-recheck', {id: 'source-ui'});
assert.equal(submissions, 2);
""", initial_hash="#business/group-product-posts")
