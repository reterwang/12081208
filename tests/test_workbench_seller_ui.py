"""Seller evidence is visible in the actual connected-workbench drawer."""

from pathlib import Path
from subprocess import run


def test_seller_issue_shows_extracted_fields_and_missing_link_without_purchase_empty_label():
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
globalThis.location = {hash: '#records'};
globalThis.setInterval = () => {};
const seller = {status: 'needs_review', reasons: ['product_link_missing'], model: 'offline', intents: [
  {filters: {brand: '苹果', model: 'iPhone 13', capacity: '256G', color: '白色'}, model_name: '13',
   quoted_price: 1350, condition_notes: ['换电芯', '🔋94', '<img src=x onerror=alert(1)>'], source_links: []}]};
const batch = {id: 'seller-batch', state: 'blocked', group_id: 'R:test', events: [], updated_at: 100,
  recognition: {intents: [], purchase_intake: {status: 'no_draft'}, seller_intake: seller}};
const detail = {...batch, source_batches: [{batch_id: batch.id, events: [], seller_intake: seller,
  purchase_intake: {status: 'no_draft'}}]};
globalThis.fetch = async (path, options) => {
  assert.equal(options.method, undefined);
  const payload = path === '/api/session' ? {authenticated: true, mode: 'connected', role: 'operator'} :
    path === '/api/workbench/state' ? {synthetic: false, now: 100, batches: [batch],
      directory: {accounts: [], groups: [], merchants: []}} :
    path === '/api/matters/batch/seller-batch' ? detail : null;
  assert.ok(payload, path);
  return {ok: true, json: async () => payload};
};
await import('./middle_platform/web/workbench/app.js');
assert.match(page.innerHTML, /卖货待补商品链接/, nodes['#application'].innerHTML);
const button = {dataset: {action: 'matter', kind: 'batch', id: 'seller-batch'}, matches: () => false,
  closest: selector => selector === '[data-action]' ? button : null};
await handlers.click({type: 'click', target: button, preventDefault() {}});
assert.match(drawer.innerHTML, /卖货识别结果/);
assert.match(drawer.innerHTML, /iPhone 13/);
assert.match(drawer.innerHTML, /256G/);
assert.match(drawer.innerHTML, /1350/);
assert.match(drawer.innerHTML, /换电芯.*🔋94/s);
assert.match(drawer.innerHTML, /缺少原文商品链接/);
assert.match(drawer.innerHTML, /&lt;img/);
assert.doesNotMatch(drawer.innerHTML, /<img|未识别为单条明确的新求购/);
"""
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_structured_supply_enters_business_center_and_inventory_can_be_verified_there():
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
globalThis.location = {hash: '#business/publication'};
globalThis.setInterval = () => {};
const supply = {id: 'supply-13', state: 'reported', source: 'group_message', data_source: 'group_message',
  merchant_id: 'seller', group_id: 'R:test', message_id: 'native-post-13', filters: {brand: '苹果', model: 'iPhone 13', capacity: '256G'},
  quoted_price: 1350, quantity: null, attributes: {battery_health: 94, location: '国行'}, source_links: ['https://short.example/phone'], product_ids: [],
  inventory_check: {status: 'pending', reason: 'not_checked'},
  condition_notes: ['换电芯', '<img src=x onerror=alert(1)>'], updated_at: 100,
  _version: 2,
  source_batches: [{events: [{event_id: 'event-13', content: {text: '国行13 256换电芯🔋94白色1350'}}]}]};
let saved;
globalThis.fetch = async (path, options) => {
  if (options.method === 'POST') {
    assert.equal(path, '/api/matters/publication/supply-13/decisions');
    saved = JSON.parse(options.body);
    return {ok: true, json: async () => supply};
  }
  const payload = path === '/api/session' ? {authenticated: true, mode: 'connected', role: 'operator'} :
    path === '/api/workbench/state' ? {synthetic: false, now: 100, publications: [supply], products: [],
      directory: {accounts: [], groups: [], merchants: []}} :
    path === '/api/matters/publication/supply-13' ? supply : null;
  assert.ok(payload, path);
  return {ok: true, json: async () => payload};
};
await import('./middle_platform/web/workbench/app.js');
async function click(dataset) {
  const button = {dataset, matches: () => false, closest: selector => selector === '[data-action]' ? button : null};
  await handlers.click({type: 'click', target: button, preventDefault() {}});
}
assert.match(page.innerHTML, /库存待核/);
assert.match(page.innerHTML, /1350/);
assert.match(page.innerHTML, /自报数量 未提供/);
assert.doesNotMatch(page.innerHTML, /待关联|等待上架/);
await click({action: 'matter', kind: 'publication', id: 'supply-13'});
assert.match(drawer.innerHTML, /商品帖结构化货源/);
assert.match(drawer.innerHTML, /换电芯/);
assert.match(drawer.innerHTML, /94%/);
assert.match(drawer.innerHTML, /https:\/\/short.example\/phone/);
assert.match(drawer.innerHTML, /库存待核/);
assert.match(drawer.innerHTML, /&lt;img/);
assert.doesNotMatch(drawer.innerHTML, /已关联商品|<img/);
await click({action: 'correct'});
assert.match(drawer.innerHTML, /核对并纠正业务条件/);
assert.match(drawer.innerHTML, /核实此货源的库存/);
assert.match(drawer.innerHTML, /name="inventory_status"/);
assert.match(drawer.innerHTML, /name="inventory_quantity"/);
assert.doesNotMatch(drawer.innerHTML, /暂时无法纠正商品关联|name="product_id"/);
globalThis.FormData = class {
  *[Symbol.iterator]() { yield* Object.entries({brand: '苹果', model: 'iPhone 13', capacity: '256G',
    quantity: '', quoted_price: '1350', inventory_status: 'available', inventory_quantity: '2', reason: '已向商家核实'}); }
};
nodes['#toast-root'] = {append() {}, replaceChildren() {}};
document.createElement = () => ({remove() {}});
const form = {dataset: {form: 'correction'}, querySelector: () => null, closest: () => null};
await handlers.submit({target: form, preventDefault() {}});
assert.equal(saved.decision, 'correct');
assert.equal(saved.expected_version, 2);
assert.equal(saved.inventory_status, 'available');
assert.equal(saved.inventory_quantity, 2);
assert.equal(saved.quantity, null);
assert.equal(saved.quoted_price, 1350);
assert.deepEqual(saved.filters, supply.filters);
assert.equal(saved.product_ids, undefined);
"""
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr


def test_completed_supply_leaves_active_counts_and_remains_in_ended_history():
    script = r"""
import assert from 'node:assert/strict';
const page = {innerHTML: '', dataset: {}};
const drawer = {innerHTML: '', replaceChildren() {}, querySelectorAll: () => [], querySelector: () => ({focus() {}})};
const nodes = {'#application': {setAttribute() {}, querySelector: () => ({addEventListener() {}})}, '#drawer-root': drawer,
  '#modal': {addEventListener() {}, open: false}, '#page-content': page};
const handlers = {};
const windowHandlers = {};
globalThis.document = {body: {style: {}}, querySelector: selector => nodes[selector], querySelectorAll: () => [],
  addEventListener(type, handler) { handlers[type] = handler; }};
globalThis.window = {scrollY: 0, scrollTo() {}, addEventListener(type, handler) { windowHandlers[type] = handler; },
  matchMedia: () => ({matches: false})};
globalThis.location = {hash: '#overview'};
let refreshInterval;
globalThis.setInterval = callback => { refreshInterval = callback; };
let supply = {id: 'supply-15', state: 'reported', source: 'group_message', data_source: 'group_message',
  merchant_id: 'seller', group_id: 'R:test', message_id: 'native-post-15',
  filters: {brand: '苹果', model: 'iPhone 15 Pro', capacity: '256G', color: '黑色'},
  quoted_price: 2900, quantity: 4, product_ids: [], inventory_check: {status: 'pending', reason: 'not_checked'},
  updated_at: 100};
globalThis.fetch = async (path, options) => {
  assert.equal(options.method, undefined);
  const payload = path === '/api/session' ? {authenticated: true, mode: 'connected', role: 'operator'} :
    path === '/api/workbench/state' ? {synthetic: false, now: 100, publications: [supply],
      demands: [{id: 'ended-demand', state: 'completed'}], group_product_posts: [{event_id: 'post-15'}],
      directory: {accounts: [], groups: [], merchants: []}} : null;
  assert.ok(payload, path);
  return {ok: true, json: async () => structuredClone(payload)};
};
await import('./middle_platform/web/workbench/app.js');
function visit(hash) {
  location.hash = hash;
  windowHandlers.hashchange();
}
async function filterStatus(value) {
  await handlers.change({type: 'change', target: {tagName: 'SELECT', value,
    dataset: {action: 'filter', field: 'status'}}});
}
assert.match(page.innerHTML, /0 求购 · 1 货源 · 0 跟进/);
visit('#business/publication');
assert.match(page.innerHTML, /data-tab="publication">货源 1<\/button>/);
assert.match(page.innerHTML, /data-tab="demand">求购 1<\/button>/);
assert.match(page.innerHTML, /data-tab="group-product-posts">本群商品原帖 1<\/button>/);
assert.match(page.innerHTML, /自报数量 4 台/);
await filterStatus('active');
assert.match(page.innerHTML, /原消息 native-post-15/);
supply = {...supply, state: 'completed', updated_at: 101};
await refreshInterval();
assert.match(page.innerHTML, /data-tab="publication">货源 0<\/button>/);
assert.doesNotMatch(page.innerHTML, /原消息 native-post-15/);
await filterStatus('ended');
assert.match(page.innerHTML, /原消息 native-post-15/);
assert.match(page.innerHTML, /class="status-label neutral">已结束<\/span>/);
assert.match(page.innerHTML, /自报数量 4 台 \/ 报价 ¥ 2900/);
assert.match(page.innerHTML, /data-tab="publication">货源 0<\/button>/);
assert.match(page.innerHTML, /data-tab="demand">求购 1<\/button>/);
assert.match(page.innerHTML, /data-tab="group-product-posts">本群商品原帖 1<\/button>/);
visit('#overview');
assert.match(page.innerHTML, /0 求购 · 0 货源 · 0 跟进/);
assert.match(page.innerHTML, /0 项活跃/);
"""
    result = run(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                 cwd=Path(__file__).resolve().parents[1], timeout=15)
    assert result.returncode == 0, result.stderr
