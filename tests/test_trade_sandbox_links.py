"""Offline browser helpers and the fill-only product-link interaction."""
import shutil
import subprocess
from pathlib import Path

import pytest


WEB = Path(__file__).resolve().parents[1] / "middle_platform" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is required for offline browser checks")


def run_browser_check(script):
    result = subprocess.run([NODE, "-e", script, str(WEB)], capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr


DOM = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const web = process.argv[1], nodes = new Map(), requests = [];
class TestNode {
  constructor(tag = 'div') { this.tag = tag; this.children = []; this.events = {}; this.value = ''; this.maxLength = 12000; this.dataset = {}; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = [...children]; }
  addEventListener(name, handler) { this.events[name] = handler; }
  removeAttribute(name) { delete this[name]; }
  setAttribute(name, value) { this[name] = value; }
  focus() { this.focused = true; }
  select() { this.selected = true; }
  click() { this.clicked = true; }
}
const get = (id) => { if (!nodes.has(id)) nodes.set(id, new TestNode()); return nodes.get(id); };
const document = {getElementById:get, createElement:(tag) => new TestNode(tag), createDocumentFragment:() => new TestNode('fragment'), createTextNode:(text) => ({tag:'#text', textContent:text}), querySelectorAll:() => [], querySelector:() => get('conversation-tab'), addEventListener:() => {}, hidden:false};
const context = vm.createContext({document, Node:TestNode, console, URL, URLSearchParams, FormData, Blob, setTimeout, setInterval:() => {}, navigator:{}, fetch:async (path) => { requests.push(path); return {ok:true, status:200, json:async () => ({authenticated:false})}; }});
vm.runInContext(fs.readFileSync(web + '/sandbox-links.js', 'utf8'), context);
const links = vm.runInContext('SandboxProductLinks', context), scope = 'e2e-' + 'a'.repeat(24);
const canonical = 'http://127.0.0.1:19460/sandbox/goods/' + scope + '/P-A,P-B';
"""


def test_links_only_rewrite_exact_current_run_routes_and_render_as_text():
    run_browser_check(DOM + r"""
assert.equal(links.href(canonical, scope, 'M03'), '/sandbox/goods/' + scope + '/P-A,P-B?viewer=M03');
const encoded = "P-%E6%B5%8B%E8%AF%95%40%E5%BA%97%3A%21";
assert.equal(links.href(canonical.replace('P-A,P-B', encoded), scope), '/sandbox/goods/' + scope + '/' + encoded);
for (const reference of [canonical + '?viewer=M03', canonical + '#other', canonical.replace('127.0.0.1', 'localhost'), canonical.replace('127.0.0.1', '127.0.0.1.evil.invalid'), canonical.replace('127.0.0.1', 'user@127.0.0.1'), canonical.replace(':19460', ':19360'), canonical.replace('http:', 'https:'), canonical.replace(scope, 'e2e-other'), canonical.replace('P-A,P-B', '%2e%2e'), canonical.replace('P-A,P-B', 'P-A%2FP-B'), canonical.replace('P-A,P-B', 'P-A%5CP-B'), canonical.replace('P-A,P-B', 'P-A%252F'), canonical.replace('P-A,P-B', 'P-A%2CP-B'), canonical.replace('P-A,P-B', 'P-A,P-A')]) assert.equal(links.href(reference, scope), null, reference);
assert.equal(links.href(canonical, scope, 'M06'), null);
const fragment = links.text('<img src=x onerror=unsafe> 卖货 ' + canonical + ' https://evil.invalid/private', scope, 'M03');
const anchors = fragment.children.filter((item) => item.tag === 'a');
assert.equal(anchors.length, 1); assert.equal(anchors[0].target, '_blank'); assert.equal(anchors[0].rel, 'noopener');
assert.ok(anchors[0].href.startsWith('/sandbox/goods/'));
assert.ok(fragment.children.some((item) => item.tag === '#text' && item.textContent.includes('<img src=x onerror=unsafe>')));
assert.equal(fragment.children.some((item) => item.tag === 'img'), false);
assert.equal(fragment.children.some((item) => item.tag === 'a' && item.href.includes('evil.invalid')), false);
""")


def test_fill_product_link_only_changes_draft_and_rejects_stale_run():
    run_browser_check(DOM + r"""
vm.runInContext(fs.readFileSync(web + '/sandbox.js', 'utf8'), context);
get('message-text').value = '15 Pro 靓机 2800元'; get('sender').value = 'M03';
vm.runInContext('snapshot = ' + JSON.stringify({run_id:'current-run', scope}) + '; generatedProductLink = ' + JSON.stringify({scope, reference:canonical}) + ';', context);
(async () => {
  await get('fill-product-link').events.click();
  assert.equal(get('message-text').value, '15 Pro 靓机 2800元\n' + canonical);
  assert.equal(get('sender').value, 'M03'); assert.equal(get('conversation-tab').clicked, true);
  assert.equal(requests.some((path) => path.includes('/api/sandbox/messages')), false);
  assert.equal(requests.some((path) => path.includes('/api/sandbox/catalog')), false);
  const draft = get('message-text').value;
  vm.runInContext('snapshot.scope = "e2e-other"', context);
  await get('fill-product-link').events.click();
  assert.equal(get('message-text').value, draft);
  assert.ok(get('feedback').textContent.includes('当前运行'));
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_goods_page_rechecks_viewer_and_clears_stale_goods_on_permission_failure():
    run_browser_check(DOM + r"""
context.location = {pathname:'/sandbox/goods/' + scope + '/P-A', search:'?viewer=M03'};
let reject = false;
context.fetch = async (path) => {
  requests.push(path);
  return {ok:!reject, status:reject ? 403 : 200, json:async () => reject ? {error:'无权访问此事项或范围'} : {synthetic:true, permission_checked:true, run_id:'current-run', scope, catalog_version:3, quantity_reliable:true, products:[{id:'P-A', model:'<img onerror=unsafe>', seller_id:'M03', group_id:'G01', price:2800, quantity:2, status:'available', version:1}]}};
};
vm.runInContext(fs.readFileSync(web + '/sandbox-goods.js', 'utf8'), context);
(async () => {
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(get('goods-viewer').value, 'M03');
  assert.equal(requests.at(-1), '/api/sandbox/goods/' + scope + '/P-A?viewer=M03');
  assert.equal(get('goods-products').children.length, 1);
  const title = get('goods-products').children[0].children[0];
  assert.equal(title.tag, 'h2'); assert.equal(title.textContent, 'P-A · <img onerror=unsafe>');
  assert.equal(get('goods-products').children.some((item) => item.tag === 'img'), false);
  reject = true; get('goods-viewer').value = 'M05';
  await vm.runInContext('queryGoods()', context);
  assert.equal(requests.at(-1), '/api/sandbox/goods/' + scope + '/P-A?viewer=M05');
  assert.equal(get('goods-products').children.length, 0); assert.equal(get('goods-context').textContent, '');
  assert.equal(get('goods-status').textContent, '无权访问此事项或范围'); assert.equal(get('goods-refresh').disabled, false);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")
