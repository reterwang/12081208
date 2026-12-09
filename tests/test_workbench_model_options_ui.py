from pathlib import Path
from subprocess import run


def test_actual_drawer_shows_alternative_models_pending_reason_and_preserves_correction():
    script = r"""
import assert from 'node:assert/strict';
const page = {innerHTML: '', dataset: {}};
const drawer = {innerHTML: '', replaceChildren() {}, querySelectorAll: () => [], querySelector: () => ({focus() {}})};
const nodes = {'#application': {setAttribute() {}, querySelector: () => ({addEventListener() {}})}, '#drawer-root': drawer,
  '#modal': {addEventListener() {}, open: false}, '#page-content': page};
const handlers = {};
globalThis.document = {body: {style: {}}, querySelector: selector => nodes[selector], querySelectorAll: () => [],
  addEventListener(type, handler) { handlers[type] = handler; }};
globalThis.window = {scrollY: 0, scrollTo() {}, addEventListener() {}, matchMedia: () => ({matches: false})};
globalThis.location = {hash: '#business'};
globalThis.setInterval = () => {};
const models = [{brand: '苹果', model: 'iPhone 17 Pro'}, {brand: '苹果', model: 'iPhone 18 Pro'}];
const intake = {status: 'recognized', model: 'offline', intent: {intent: 'buy', quantity: 1,
  filters: {capacity: '256G'}, model_options: models.map((filters, index) => ({filters, brand_source: 'catalog',
    model_name: `${17 + index}Pro`, catalog_model_id: `phone-${index}`}))},
  lookups: [{query: '17Pro', match_type: 'alias', total: 1, truncated: false, brand_policy: 'unbranded_pro_apple'}]};
const demand = {id: 'either', state: 'active', group_id: 'R:test', merchant_id: 'buyer', filters: {model_options: models,
  capacity: '256G', battery_min: 70, original: true, location: '国行', options: {color: ['白色', '金色'], condition: ['靓', '小靓']}}, quantity: 1, condition_version: 1, _version: 2, updated_at: 100, match_status: 'checked',
  match_condition_version: 1, source_batches: [{batch_id: 'original', events: [], purchase_intake: intake}]};
const batch = {id: 'pending', state: 'blocked', group_id: 'R:test', events: [], updated_at: 100,
  recognition: {intents: [], purchase_intake: {...intake, status: 'needs_review', reason: 'model_option_unresolved'}}};
const current = {synthetic: false, now: 100, demands: [demand], products: [], batches: [batch], issues: [], actions: [],
  publications: [], controls: [], directory: {accounts: [], groups: [], merchants: []}};
let saved;
globalThis.fetch = async (path, options) => {
  let payload;
  if (options.method === 'POST') {
    assert.equal(path, '/api/matters/demand/either/decisions');
    saved = JSON.parse(options.body);
    payload = demand;
  } else payload = path === '/api/session' ? {authenticated: true, mode: 'connected', role: 'operator'} :
    path === '/api/workbench/state' ? current : path === '/api/matters/demand/either' ? demand :
    path === '/api/matters/batch/pending' ? batch : null;
  assert.ok(payload, path);
  return {ok: true, json: async () => payload};
};
async function click(dataset) {
  const button = {dataset, matches: () => false, closest: selector => selector === '[data-action]' ? button : null};
  await handlers.click({type: 'click', target: button, preventDefault() {}});
}
await import('./middle_platform/web/workbench/app.js');
assert.match(page.innerHTML, /iPhone 17 Pro.*iPhone 18 Pro/s);
assert.match(page.innerHTML, /共享总数量/);
await click({action: 'matter', kind: 'batch', id: 'pending'});
assert.match(drawer.innerHTML, /某个可接受机型尚未核实/);
assert.match(drawer.innerHTML, /重新识别这条消息/);
assert.match(drawer.innerHTML, /同一项求购，机型任选，共享一份总数量/);
await click({action: 'matter', kind: 'demand', id: 'either'});
assert.match(drawer.innerHTML, /iPhone 17 Pro.*iPhone 18 Pro/s);
assert.match(drawer.innerHTML, /数字 \+ Pro／Pro Max，按苹果规则查表/);
assert.match(drawer.innerHTML, /电池下限/);
assert.match(drawer.innerHTML, /70%/);
assert.match(drawer.innerHTML, /白色 \/ 金色/);
await click({action: 'correct'});
assert.match(drawer.innerHTML, /name="model_options"/);
assert.match(drawer.innerHTML, /苹果 \| iPhone 17 Pro\n苹果 \| iPhone 18 Pro/);
assert.match(drawer.innerHTML, /name="battery_min"/);
assert.match(drawer.innerHTML, /name="original"/);
assert.match(drawer.innerHTML, /name="condition_options"/);
globalThis.FormData = class {
  *[Symbol.iterator]() { yield* Object.entries({model_options: '苹果 | iPhone 17 Pro\n苹果 | iPhone 18 Pro',
    capacity: '256G', quantity: '1', battery_min: '86', original: 'true', color: '',
    color_options: '白色 / 金色', condition_options: '靓 / 小靓', reason: '已核对原文'}); }
};
nodes['#toast-root'] = {append() {}, replaceChildren() {}};
document.createElement = () => ({className: '', textContent: '', remove() {}});
const form = {dataset: {form: 'correction'}, querySelector: () => null, closest: () => null};
await handlers.submit({target: form, preventDefault() {}});
assert.deepEqual(saved.filters.model_options, models);
assert.equal(saved.quantity, 1);
assert.equal(saved.expected_version, 2);
assert.equal(saved.filters.capacity, '256G');
assert.equal(saved.filters.model, undefined);
assert.equal(saved.filters.battery_min, 86);
assert.equal(saved.filters.original, true);
assert.deepEqual(saved.filters.options, {color: ['白色', '金色'], condition: ['靓', '小靓']});
assert.equal(saved.filters.location, '国行');
"""
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
