"""Buyer access through normal workbench and goods-page controls."""
import copy
import json
from pathlib import Path
from subprocess import run as run_command

import pytest

from tests.test_workbench_notifications_ui import snapshot, ui_script
from tests.test_workbench_platform_queries_ui import DEMAND, RECEIPT


def buyer_page(payload, checks, *, address="http://127.0.0.1:19499/results/result-ui", setup=""):
    harness = r"""
import assert from 'node:assert/strict';
class Element {
  constructor(tag = 'div') {
    this.tag = tag; this.children = []; this.hidden = false; this.disabled = false;
    this.events = {}; this.attributes = {}; this.value = ''; this.content = '';
    const classes = new Set();
    this.classList = {add: value => classes.add(value), remove: value => classes.delete(value),
      toggle(value, enabled) {if (enabled) classes.add(value); else classes.delete(value);}};
  }
  set textContent(value) {this.content = String(value); this.children = [];}
  get textContent() {return this.content + this.children.map(child => child.textContent).join('');}
  get childElementCount() {return this.children.length;}
  append(...children) {this.children.push(...children);}
  replaceChildren(...children) {this.content = ''; this.children = children;}
  setAttribute(name, value) {this.attributes[name] = value;}
  addEventListener(name, handler) {this.events[name] = handler;}
}
const nodes = new Map();
const get = identifier => {
  if (!nodes.has(identifier)) nodes.set(identifier, new Element());
  return nodes.get(identifier);
};
const all = element => [element, ...element.children.flatMap(all)];
const contents = () => [...nodes.values()].map(element => element.textContent).join('\n');
globalThis.document = {getElementById: get, createElement: tag => new Element(tag), title: ''};
globalThis.location = new URL(__ADDRESS__);
globalThis.history = {replaceState(_state, _title, address) {globalThis.location = new URL(address, location.origin);}};
const handlers = {};
globalThis.window = {addEventListener(name, handler) {handlers[name] = handler;}};
const journal = [];
let payload = __PAYLOAD__;
let status = 200;
let apiError = {};
let health = {mode: 'connected'};
let responder = null;
globalThis.fetch = async (path, options) => {
  journal.push([path, options]);
  if (responder) {
    const response = await responder(path, options);
    if (response) return response;
  }
  return {ok: path === '/healthz' || status < 400, status: path === '/healthz' ? 200 : status,
    json: async () => path === '/healthz' ? health : status < 400 ? payload : apiError};
};
const tick = () => new Promise(resolve => setImmediate(resolve));
const refresh = async () => {
  await get('goods-viewer-form').events.submit({preventDefault() {}});
  await tick();
};
__SETUP__
await import('./middle_platform/web/workbench/goods.js');
await tick();
__CHECKS__
"""
    script = harness.replace("__ADDRESS__", json.dumps(address)).replace(
        "__PAYLOAD__", json.dumps(payload, ensure_ascii=False)).replace("__SETUP__", setup).replace("__CHECKS__", checks)
    result = run_command(["node", "--input-type=module", "-"], input=script, encoding="utf-8", capture_output=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=20)
    assert result.returncode == 0, result.stderr


def buyer_result(**changes):
    receipt = copy.deepcopy(RECEIPT)
    receipt["source"] = {"domain": "provider", "id": "buyer-platform", "version": "inventory:7", "observed_at": None}
    return {"viewer_id": "merchant-ui", "synthetic": False, "permission_checked": True,
            "query_receipt": receipt, "filters": {"model": "15 Pro"}, "condition_version": 1,
            "preferred_group_id": "group-ui", "quantity": 2, "quantity_reliable": True,
            "result_link": "https://buyers.example.test/results/result-ui?view=original#matches",
            "products": [{"id": "product-ui", "model": "15 Pro", "seller_id": "seller-ui", "group_id": "group-other",
                          "stock_id": "stock-ui", "quantity": 2, "status": "available", "price": 2800,
                          "goods_url": "https://buyers.example.test/products/product-ui?view=current#facts"}], **changes}


def test_workbench_opens_the_persisted_generated_buyer_result_link():
    demand = {**copy.deepcopy(DEMAND), "result_id": "result-ui"}
    result_link = "https://buyers.example.test/catalog/matches/result-ui?view=original%20conditions&scope=all#stock"
    ui_script(snapshot(synthetic=False, demands=[demand], results=[{"id": "result-ui", "link": result_link}]), r"""
responder = async path => path === '/api/matters/demand/demand-query'
  ? {ok: true, json: async () => initial.demands[0]} : null;
await click('matter', {kind: 'demand', id: 'demand-query'});
assert.match(drawer.innerHTML, /href="https:\/\/buyers\.example\.test\/catalog\/matches\/result-ui\?view=original%20conditions&amp;scope=all#stock"/);
assert.match(drawer.innerHTML, /打开买家结果/);
assert.doesNotMatch(drawer.innerHTML, /href="\/results\/result-ui/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#business", setup="location.origin = 'http://127.0.0.1:19499';")


def test_explicit_local_simulation_keeps_its_normal_buyer_result_button():
    demand = {**copy.deepcopy(DEMAND), "result_id": "result-ui", "merchant_id": "M03"}
    ui_script(snapshot(mode="simulation", demands=[demand], results=[{"id": "result-ui",
        "link": "https://sandbox.invalid/results/result-ui"}]), r"""
responder = async path => path === '/api/matters/demand/demand-query'
  ? {ok: true, json: async () => initial.demands[0]} : null;
await click('matter', {kind: 'demand', id: 'demand-query'});
assert.match(drawer.innerHTML, /href="\/results\/result-ui\?viewer_id=M03"/);
assert.doesNotMatch(drawer.innerHTML, /href="https:\/\/sandbox\.invalid/);
""", initial_hash="#business", setup="sessionPayload.mode = 'simulation'; location.origin = 'http://127.0.0.1:19499';")


def test_connected_synthetic_inventory_keeps_the_generated_external_result_url():
    demand = {**copy.deepcopy(DEMAND), "result_id": "result-ui", "merchant_id": "M03"}
    ui_script(snapshot(synthetic=False, demands=[demand], results=[{"id": "result-ui", "data_source": "simulation",
        "dataset_id": "buyer-ui-fixture", "link": "https://buyers.example.test/results/result-ui?keep=original#matches"}]), r"""
responder = async path => path === '/api/matters/demand/demand-query'
  ? {ok: true, json: async () => initial.demands[0]} : null;
await click('matter', {kind: 'demand', id: 'demand-query'});
assert.match(drawer.innerHTML, /href="https:\/\/buyers\.example\.test\/results\/result-ui\?keep=original#matches"/);
assert.doesNotMatch(drawer.innerHTML, /viewer_id=M03|href="\/results\/result-ui/);
""", initial_hash="#business", setup="location.origin = 'http://127.0.0.1:19499';")


def test_connected_page_keeps_test_identity_hidden_before_authentication_evidence():
    buyer_page(buyer_result(), r"""
assert.equal(get('goods-viewer').hidden, true);
assert.equal(get('goods-viewer').disabled, true);
assert.equal(get('goods-viewer-label').hidden, true);
assert.equal(get('goods-viewer-identity').hidden, false);
assert.match(get('goods-viewer-identity').textContent, /买家身份待核对|买家身份待认证/);
assert.doesNotMatch(get('goods-environment').textContent, /已连接测试中台|库存为测试数据/);
assert.equal(journal.length, 2);
assert.equal(journal[1][0], '/api/buyer/results/result-ui');
assert.equal(journal[1][1].credentials, 'same-origin');
assert.deepEqual(journal[1][1].headers, {Accept: 'application/json'});
release();
await tick();
assert.equal(get('goods-viewer').hidden, true);
assert.match(get('goods-viewer-identity').textContent, /已核对买家 merchant-ui/);
""", setup=r"""
let release;
const pending = new Promise(resolve => {release = resolve;});
responder = async path => {
  if (path === '/healthz') return null;
  await pending;
  return {ok: true, status: 200, json: async () => payload};
};
""")


def test_authenticated_forwarded_result_shows_actual_buyer_and_complete_query_scope():
    buyer_page(buyer_result(), r"""
assert.equal(get('goods-products').children.length, 1);
assert.match(get('goods-viewer-identity').textContent, /已核对买家 merchant-ui/);
for (const value of ['实际查询主体', 'merchant-ui', '全部授权货源', 'all_authorized', '未限定卖家',
 '优先展示群', 'group-ui', '仅排序', '平台数据', 'buyer-platform', 'inventory:7', '源观测时间未提供',
 '完整枚举', '我方查询时间', '15 Pro', '已匹配']) assert.ok(contents().includes(value), value);
assert.ok(contents().includes('group-other'));
const observation = all(get('goods-notices')).find(element => element.tag === 'dl' && element.children[0].textContent === '源观测时间');
assert.equal(observation.children[1].textContent, '源观测时间未提供');
assert.doesNotMatch(contents(), /当前身份 M01/);
assert.equal(journal[1][0], '/api/buyer/results/result-ui');
""")


@pytest.mark.parametrize("invalid", ["permission_missing", "permission_false", "receipt_missing", "query_viewer_conflict",
                                   "query_scope_missing", "query_filters_missing", "source_missing", "source_domain_conflict",
                                   "coverage_incomplete", "outcome_unknown", "outcome_conflict"])
def test_unverified_query_clears_previous_products_without_claiming_empty_inventory(invalid):
    buyer_page(buyer_result(), r"""
assert.equal(get('goods-products').children.length, 1);
payload = structuredClone(payload);
const invalid = __INVALID__;
if (invalid === 'permission_missing') delete payload.permission_checked;
if (invalid === 'permission_false') payload.permission_checked = false;
if (invalid === 'receipt_missing') delete payload.query_receipt;
if (invalid === 'query_viewer_conflict') payload.query_receipt.query.viewer_id = 'other-buyer';
if (invalid === 'query_scope_missing') delete payload.query_receipt.query.group_id;
if (invalid === 'query_filters_missing') delete payload.query_receipt.query.filters;
if (invalid === 'source_missing') delete payload.query_receipt.source;
if (invalid === 'source_domain_conflict') payload.query_receipt.source.domain = 'synthetic';
if (invalid === 'coverage_incomplete') payload.query_receipt.coverage.complete = false;
if (invalid === 'outcome_unknown') payload.query_receipt.outcome = 'unknown';
if (invalid === 'outcome_conflict') payload.query_receipt.outcome = 'empty';
await refresh();
assert.equal(get('goods-products').children.length, 0);
assert.equal(get('goods-detail').children.length, 0);
assert.equal(get('goods-summary').hidden, true);
assert.match(get('goods-status').textContent, /核实|未完成|无权查看/);
assert.doesNotMatch(get('goods-empty').textContent, /暂时没有符合条件|当前没有同时符合/);
assert.doesNotMatch(get('goods-viewer-identity').textContent, /已核对买家/);
""".replace("__INVALID__", json.dumps(invalid)))


@pytest.mark.parametrize(("status", "code", "title"), [(503, "buyer_auth_unavailable", "买家认证接入未就绪"),
                                                         (403, "buyer_auth_required", "需要买家认证"),
                                                         (403, "buyer_auth_failed", "买家认证未通过")])
def test_authentication_errors_show_the_specific_safe_state_and_clear_old_goods(status, code, title):
    buyer_page(buyer_result(), r"""
assert.equal(get('goods-products').children.length, 1);
status = __STATUS__;
apiError = {error_code: __CODE__, error: 'provider secret credential=opaque-private-value'};
await refresh();
assert.equal(get('goods-status').textContent, __TITLE__);
assert.equal(get('goods-products').children.length, 0);
assert.equal(get('goods-detail').children.length, 0);
assert.equal(get('goods-viewer').hidden, true);
assert.doesNotMatch(contents(), /opaque-private-value|provider secret|管理员登录|admin|localStorage|Bearer/);
assert.doesNotMatch(get('goods-viewer-identity').textContent, /已核对买家/);
status = 200;
payload = structuredClone(payload);
payload.viewer_id = 'forwarded-buyer';
payload.query_receipt.query.viewer_id = 'forwarded-buyer';
await refresh();
assert.equal(journal.at(-1)[0], '/api/buyer/results/result-ui');
assert.equal(get('goods-products').children.length, 1);
assert.match(get('goods-viewer-identity').textContent, /已核对买家 forwarded-buyer/);
""".replace("__STATUS__", str(status)).replace("__CODE__", json.dumps(code)).replace("__TITLE__", json.dumps(title)))


def test_result_product_and_latest_links_preserve_the_actual_external_destinations():
    payload = buyer_result(changed=True, latest_condition_version=2,
                           latest_link="https://other-buyers.example.test/results/result-new?view=new%20conditions&scope=all#updated")
    buyer_page(payload, r"""
const product = all(get('goods-products')).find(element => element.tag === 'a');
assert.equal(product.href, 'https://buyers.example.test/products/product-ui?view=current#facts');
const latest = all(get('goods-notices')).find(element => element.tag === 'a' && element.textContent.includes('当前 v2'));
assert.equal(latest.href, 'https://other-buyers.example.test/results/result-new?view=new%20conditions&scope=all#updated');
assert.match(get('goods-conditions-title').textContent, /此链接的求购条件/);
assert.match(get('goods-condition-version').textContent, /v1/);
assert.ok(contents().includes('旧链接按原有条件查询当前库存'));
assert.ok(journal.every(([, options]) => !options.headers.Authorization));
""")


def test_external_product_url_is_not_rebuilt_or_given_a_local_result_context():
    result = buyer_result()
    product = result.pop("products")[0]
    buyer_page({**result, "product": product}, r"""
const sourceLink = all(get('goods-detail')).find(element => element.tag === 'a');
assert.equal(sourceLink.href, 'https://buyers.example.test/products/product-ui?view=current#facts');
assert.equal(sourceLink.textContent, 'https://buyers.example.test/products/product-ui?view=current#facts');
assert.equal(get('goods-back').href, '/ui#overview');
assert.equal(get('goods-back').textContent, '返回工作台');
assert.ok(all(get('goods-breadcrumb')).every(element => !element.href || !element.href.includes('/results/result-ui')));
""", address="http://127.0.0.1:19499/goods/product-ui?result_id=result-ui")


def synthetic_inventory_result():
    result = buyer_result()
    result["query_receipt"]["source"] = {"domain": "synthetic", "id": "buyer-fixture", "dataset_id": "buyer-ui-fixture",
                                         "version": "inventory:7", "observed_at": None}
    result["result_link"] = "http://127.0.0.1:19499/results/result-ui?view=original#matches"
    result["products"][0]["goods_url"] = "http://127.0.0.1:19499/goods/product-ui?view=current#facts"
    return result


def test_same_origin_verified_routes_keep_result_context_without_enabling_test_identity():
    buyer_page(synthetic_inventory_result(), r"""
const product = all(get('goods-products')).find(element => element.tag === 'a');
assert.equal(product.href, 'http://127.0.0.1:19499/goods/product-ui?view=current&result_id=result-ui#facts');
assert.equal(get('goods-viewer').hidden, true);
assert.match(get('goods-viewer-identity').textContent, /已核对买家 merchant-ui/);
assert.ok(contents().includes('合成数据'));
assert.ok(contents().includes('buyer-ui-fixture'));
assert.doesNotMatch(get('goods-environment').textContent, /测试身份/);
""")
    result = synthetic_inventory_result()
    product = result.pop("products")[0]
    buyer_page({**result, "product": product}, r"""
assert.equal(get('goods-back').href, '/results/result-ui');
assert.equal(get('goods-back').textContent, '返回匹配结果');
assert.equal(all(get('goods-detail')).find(element => element.tag === 'a').href,
  'http://127.0.0.1:19499/goods/product-ui?view=current&result_id=result-ui#facts');
assert.match(contents(), /实际查询主体merchant-ui/);
""", address="http://127.0.0.1:19499/goods/product-ui?result_id=result-ui")


def test_complete_empty_query_is_the_only_empty_inventory_success():
    result = buyer_result(products=[], quantity=0)
    result["query_receipt"]["outcome"] = "empty"
    buyer_page(result, r"""
assert.equal(get('goods-products').children.length, 0);
assert.match(get('goods-status').textContent, /当前没有符合条件且有权查看/);
assert.match(get('goods-empty').textContent, /暂时没有符合条件的现货/);
assert.match(get('goods-summary').textContent, /0 台/);
assert.ok(contents().includes('完整查询无匹配'));
assert.ok(contents().includes('完整枚举'));
""")


@pytest.mark.parametrize("destination", ["javascript:alert(1)", "http://buyers.example.test/goods/product-ui",
                                         "https://credential@buyers.example.test/goods/product-ui",
                                         "http://127.0.0.1.evil.invalid/goods/product-ui", ""])
def test_unverified_product_destination_has_no_reconstructed_fallback(destination):
    result = buyer_result(changed=True, latest_condition_version=2, latest_link=destination)
    result["products"][0]["goods_url"] = destination
    buyer_page(result, r"""
assert.equal(get('goods-products').children.length, 1);
assert.equal(all(get('goods-products')).filter(element => element.tag === 'a').length, 0);
assert.equal(all(get('goods-notices')).filter(element => element.tag === 'a').length, 0);
assert.ok(contents().includes('商品入口待核实'));
""")


def test_workbench_allows_loopback_only_for_explicit_synthetic_result_evidence():
    demand = {**copy.deepcopy(DEMAND), "result_id": "result-ui"}
    ui_script(snapshot(synthetic=False, demands=[demand], results=[{"id": "result-ui", "data_source": "simulation",
        "dataset_id": "buyer-ui-fixture", "link": "http://127.0.0.1:19499/results/result-ui?view=current#stock"}]), r"""
responder = async path => path === '/api/matters/demand/demand-query'
  ? {ok: true, json: async () => initial.demands[0]} : null;
await click('matter', {kind: 'demand', id: 'demand-query'});
assert.match(drawer.innerHTML, /href="http:\/\/127\.0\.0\.1:19499\/results\/result-ui\?view=current#stock"/);
nextState = {...initial, results: initial.results.map(result => ({...result, data_source: 'platform', dataset_id: ''}))};
await click('refresh');
await click('matter', {kind: 'demand', id: 'demand-query'});
assert.doesNotMatch(drawer.innerHTML, /打开买家结果/);
assert.doesNotMatch(drawer.innerHTML, /href="\/results\/result-ui/);
""", initial_hash="#business", setup="location.origin = 'http://127.0.0.1:19499';")


def test_explicit_synthetic_loopback_destination_keeps_its_own_origin():
    result = synthetic_inventory_result()
    result["products"][0]["goods_url"] = "http://127.0.0.2:19499/goods/product-ui?view=current#facts"
    buyer_page(result, r"""
const product = all(get('goods-products')).find(element => element.tag === 'a');
assert.ok(product);
assert.equal(product.href, 'http://127.0.0.2:19499/goods/product-ui?view=current#facts');
assert.equal(get('goods-viewer').hidden, true);
""")


def test_explicit_simulation_keeps_its_existing_viewer_and_local_page_contract():
    result = buyer_result(synthetic=True, viewer_id="M03", result_link="/results/result-ui?viewer_id=M03")
    result.pop("query_receipt")
    result["products"][0]["goods_url"] = "/goods/product-ui"
    buyer_page(result, r"""
assert.equal(get('goods-viewer').hidden, false);
assert.equal(get('goods-viewer').disabled, false);
assert.equal(get('goods-viewer').value, 'M03');
assert.match(get('goods-environment').textContent, /本地演练/);
assert.equal(journal[1][0], '/api/buyer/results/result-ui?viewer_id=M03');
assert.equal(all(get('goods-products')).find(element => element.tag === 'a').href,
  'http://127.0.0.1:19499/goods/product-ui?viewer_id=M03&result_id=result-ui');
status = 403;
get('goods-viewer').value = 'M05';
await get('goods-viewer').events.change();
await tick();
assert.equal(journal.at(-1)[0], '/api/buyer/results/result-ui?viewer_id=M05');
assert.equal(get('goods-products').children.length, 0);
assert.equal(get('goods-viewer').hidden, false);
""", address="http://127.0.0.1:19499/results/result-ui?viewer_id=M03", setup="health = {mode: 'simulation'};")


def test_connected_refresh_does_not_turn_the_authenticated_display_identity_into_a_selected_viewer():
    buyer_page(synthetic_inventory_result(), r"""
assert.match(get('goods-viewer-identity').textContent, /已核对买家 merchant-ui/);
await refresh();
assert.equal(location.search, '');
assert.equal(journal.at(-1)[0], '/api/buyer/results/result-ui');
payload = structuredClone(payload);
payload.viewer_id = 'forwarded-buyer';
payload.query_receipt.query.viewer_id = 'forwarded-buyer';
payload.products[0].id = 'forwarded-product';
payload.products[0].goods_url = 'http://127.0.0.1:19499/goods/forwarded-product?generated=current#facts';
await refresh();
assert.equal(location.search, '');
assert.equal(journal.at(-1)[0], '/api/buyer/results/result-ui');
assert.match(get('goods-viewer-identity').textContent, /已核对买家 forwarded-buyer/);
assert.equal(get('goods-products').children.length, 1);
assert.equal(all(get('goods-products')).find(element => element.tag === 'a').href,
  'http://127.0.0.1:19499/goods/forwarded-product?generated=current&result_id=result-ui#facts');
assert.equal(get('goods-viewer').hidden, true);
""")


def test_connected_explicit_selected_viewer_still_rejects_a_different_authenticated_buyer():
    result = synthetic_inventory_result()
    buyer_page(result, r"""
assert.match(get('goods-viewer-identity').textContent, /已核对买家 merchant-ui/);
payload = structuredClone(payload);
payload.viewer_id = 'forwarded-buyer';
payload.query_receipt.query.viewer_id = 'forwarded-buyer';
await refresh();
assert.equal(location.search, '?viewer_id=merchant-ui');
assert.equal(journal.at(-1)[0], '/api/buyer/results/result-ui?viewer_id=merchant-ui');
assert.equal(get('goods-products').children.length, 0);
assert.doesNotMatch(get('goods-viewer-identity').textContent, /已核对买家/);
assert.match(get('goods-status').textContent, /无权查看/);
""", address="http://127.0.0.1:19499/results/result-ui?viewer_id=merchant-ui")
