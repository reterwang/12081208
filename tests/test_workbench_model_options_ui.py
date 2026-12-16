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
globalThis.setTimeout = () => {};
const models = [{brand: '苹果', model: 'iPhone 17 Pro'}, {brand: '苹果', model: 'iPhone 18 Pro'}];
const intake = {status: 'recognized', model: 'offline', intent: {intent: 'buy', quantity: 1,
  filters: {capacity: '256G'}, model_options: models.map((filters, index) => ({filters, brand_source: 'catalog',
    model_name: `${17 + index}Pro`, catalog_model_id: `phone-${index}`}))},
  lookups: [{query: '17Pro', match_type: 'alias', total: 1, truncated: false, brand_policy: 'unbranded_pro_apple'}]};
const demand = {id: 'either', state: 'active', group_id: 'R:test', merchant_id: 'buyer', filters: {model_options: models,
  price_min: 3800, price_max: 4200, price_prefer: 4000,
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
    assert.equal(path, savedPath);
    saved = JSON.parse(options.body);
    payload = savedPath.includes('/batch/') ? batch : demand;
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
assert.match(drawer.innerHTML, /目标单价.*4000/s);
assert.match(drawer.innerHTML, /70%/);
assert.match(drawer.innerHTML, /白色 \/ 金色/);
await click({action: 'correct'});
assert.match(drawer.innerHTML, /name="model_options"/);
assert.match(drawer.innerHTML, /苹果 \| iPhone 17 Pro\n苹果 \| iPhone 18 Pro/);
assert.match(drawer.innerHTML, /name="battery_min"/);
assert.match(drawer.innerHTML, /name="original"/);
assert.match(drawer.innerHTML, /name="condition_options"/);
let savedPath = '/api/matters/demand/either/decisions';
let values = {model_options: '苹果 | iPhone 17 Pro\n苹果 | iPhone 18 Pro',
  capacity: '256G', quantity: '1', battery_min: '86', original: 'true', color: '',
  color_options: '白色 / 金色', condition_options: '靓 / 小靓', reason: '已核对原文'};
globalThis.FormData = class { *[Symbol.iterator]() { yield* Object.entries(values); } };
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
assert.equal(saved.filters.price_prefer, 4000);
await click({action: 'matter', kind: 'demand', id: 'either'});
await click({action: 'correct'});
values.price_max = '3900';
await handlers.submit({target: form, preventDefault() {}});
assert.equal(saved.filters.price_max, 3900);
assert.equal(saved.filters.price_prefer, undefined);

const apple = {brand: '苹果', model: 'iPhone 13', capacity: '128G', color: '黑色', price_max: 1800};
const xiaomi = {brand: '小米', model: '14', capacity: '256G', color: '白色'};
const requirements = {battery_min: 80, original: false, warranty_days_min: 0};
const options = {condition: ['靓', '小靓']};
const variants = [apple, {...xiaomi, memory: '12G', ...requirements, options}];
demand.filters = {model_options: variants, location: '国行'};
batch.recognition.purchase_intake.intent = {intent: 'buy', quantity: 1, requirements: {location: '国行'},
  model_options: [{filters: apple}, {filters: xiaomi, memory: '12G', requirements, options}]};
await click({action: 'refresh'});
assert.match(page.innerHTML, /苹果 iPhone 13（128G，黑色，单价 ≤ ¥1800） 或 小米 14（运行内存 12G，256G，白色/);
await click({action: 'matter', kind: 'demand', id: 'either'});
assert.match(drawer.innerHTML, /可接受机型<\/dt><dd>苹果 iPhone 13（128G，黑色.*小米 14（运行内存 12G，256G，白色/);
await click({action: 'correct'});
assert.match(drawer.innerHTML, /name="model_0_capacity"[^>]*value="128G"/);
assert.match(drawer.innerHTML, /name="model_1_color"[^>]*value="白色"/);
const identities = '小米 | 14\n苹果 | iPhone 13';
values = {quantity: '2', reason: '核对每款规格', model_0_capacity: '512G', model_1_color: '蓝色'};
saved = null;
for (const changed of ['', '小米 | 14', '小米 | 14\n苹果 | iPhone 15', `${identities}\n小米 | 14`]) {
  values.model_options = changed;
  await handlers.submit({target: form, preventDefault() {}});
  assert.equal(saved, null);
  assert.match(nodes['#toast-root'].innerHTML, /带单独条件/);
}
values.model_options = identities;
await handlers.submit({target: form, preventDefault() {}});
assert.deepEqual(saved.filters, {location: '国行', model_options: [
  {...variants[1], color: '蓝色'}, {...apple, capacity: '512G'}]});

await click({action: 'matter', kind: 'batch', id: 'pending'});
assert.match(drawer.innerHTML, /小米 14（运行内存 12G，256G，白色，电池下限 80%，原机 否，保修期下限 0 天，成色任选 靓 \/ 小靓）/);
await click({action: 'correct'});
savedPath = '/api/matters/batch/pending/decisions';
values = {model_options: '苹果 | iPhone 13\n小米 | 14', quantity: '1', intent: 'buy', reason: '确认原文'};
await handlers.submit({target: form, preventDefault() {}});
assert.deepEqual(saved.recognition.intents[0].filters, {location: '国行', model_options: variants});

const samsung = {brand: '三星', model: 'Galaxy S24'};
demand.filters = samsung;
intake.intent = {intent: 'buy', filters: samsung, catalog_model_id: 's24', model_name: 'S24',
  model_confirmation: {kind: 'model_choice', source_text: 'S24', reason: '按标准版查'}};
intake.lookups = [{query: 'S24', match_type: 'partial', total: 2, truncated: false}];
await click({action: 'matter', kind: 'demand', id: 'either'});
assert.match(drawer.innerHTML, /原文片段：S24.*核对方式：同系列机型推断.*核对依据：按标准版查/s);
"""
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
