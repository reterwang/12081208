"""Rendering checks complement the real connected Orca acceptance."""
from tests.test_workbench_notifications_ui import snapshot, ui_script


ITEM = {"intent_index": 0, "source_message_ids": ["event-seller"], "source_links": ["https://goods.invalid/original"],
        "source_text": "iPhone 15 Pro 报价3000 数量2台 电池90 全原 <script>untrusted()</script>",
        "status": "recognized", "reasons": [],
        "raw_intent": {"intent": "sell", "model_name": "iPhone 15 Pro", "catalog_model_id": "apple-15-pro",
            "version": "Pro", "memory": "8G", "filters": {"capacity": "256G", "color": "蓝色", "condition": "靓机"},
            "quantity": 2, "quoted_price": 3000, "item_text": "iPhone 15 Pro 报价3000 数量2台",
            "price_evidence": "报价3000", "quantity_evidence": "数量2台", "condition_notes": ["电池90", "全原"],
            "attributes": {"battery_health": 90, "original": True},
            "attribute_evidence": {"battery_health": "电池90", "original": "全原"}},
        "effective_intent": {"intent": "sell", "filters": {"brand": "苹果", "model": "15 Pro"},
                             "quantity": 2, "quoted_price": 3000}}
INTAKE = {"status": "recognized", "model": "synthetic-seller", "catalog_sha256": "synthetic-catalog-digest",
          "catalog_status": {"state": "ready"}, "items": [ITEM], "reasons": []}


def test_normal_batch_drawer_displays_each_reported_field_evidence_and_effective_processing():
    batch = {"id": "batch-seller", "state": "processed", "group_id": "R:test", "seller_intake": INTAKE,
             "recognition": {"intents": [ITEM["effective_intent"]], "seller_intake": INTAKE},
             "source_batches": [{"batch_id": "batch-seller", "seller_intake": INTAKE,
                "original_recognition": {"seller_intake": INTAKE}, "effective_recognition": {"intents": [ITEM["effective_intent"]]},
                "events": [{"event_id": "event-seller", "message_id": "native-seller", "sender_id": "seller",
                            "occurred_at": 1796428800, "content": {"text": ITEM["source_text"]}}]}]}
    ui_script(snapshot(batches=[batch]), r"""
responder = async path => path === '/api/matters/batch/batch-seller'
  ? {ok: true, json: async () => initial.batches[0]} : null;
await click('record-detail', {kind: 'batch', id: 'batch-seller'});
for (const value of ['卖货自报提取', 'iPhone 15 Pro', '3000', '256G', '8G', '蓝色', '靓机', '电池90',
 '全原', '报价3000', '数量2台', '原短链', 'https://goods.invalid/original', 'apple-15-pro',
 'synthetic-seller', 'synthetic-catalog-digest', '当前有效处理', '自报提取不代表已核实库存']) {
  assert.ok(drawer.innerHTML.includes(value), value);
}
assert.match(drawer.innerHTML, /&lt;script&gt;untrusted\(\)&lt;\/script&gt;/);
assert.doesNotMatch(drawer.innerHTML, /<script>/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""")


def test_product_original_tab_preserves_multiple_items_and_review_reasons():
    second = {**ITEM, "intent_index": 1, "status": "needs_review", "reasons": ["price_evidence_unverified"],
              "raw_intent": {**ITEM["raw_intent"], "model_name": "iPhone 16 Pro", "quoted_price": 4000}}
    post = {"event_id": "post-seller", "message_id": "native-seller", "group_id": "R:test", "merchant_id": "seller",
            "text": ITEM["source_text"], "short_link": "https://goods.invalid/original", "seller_status": "needs_review",
            "seller_reasons": ["multiple_products_need_review"], "seller_items": [ITEM, second],
            "seller_catalog": {"model": "synthetic-seller", "catalog_sha256": "synthetic-catalog-digest"},
            "recommendation": {"state": "unknown", "reasons": ["multiple_products_need_review"]}}
    ui_script(snapshot(group_product_posts=[post]), r"""
await click('business-tab', {tab: 'group-product-posts'});
location.hash = '#business/group-product-posts';
windowHandlers.hashchange();
for (const value of ['本群商品原帖', '卖货自报提取', 'iPhone 15 Pro', 'iPhone 16 Pro', '3000', '4000',
 '一帖包含多件商品', '报价与原话不一致或依据不足', '待核对', '推荐状态未知']) assert.ok(page.innerHTML.includes(value), value);
assert.doesNotMatch(page.innerHTML, /核实可推荐/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#business")


def test_invalid_seller_values_are_labelled_and_do_not_break_evidence_rendering():
    invalid = {**ITEM, "status": "needs_review", "reasons": ["seller_schema_invalid"],
               "raw_intent": {**ITEM["raw_intent"], "quoted_price": {"invalid_number": "NaN"},
                   "condition_notes": "malformed", "model_candidates": [None, "bad-shape"],
                   "model_confirmation": "malformed", "attributes": {"battery_health": {"invalid_number": "Infinity"}}}}
    intake = {**INTAKE, "status": "needs_review", "items": [invalid], "reasons": ["seller_schema_invalid"]}
    batch = {"id": "invalid-seller", "state": "blocked", "seller_intake": intake,
             "source_batches": [{"batch_id": "invalid-seller", "seller_intake": intake, "effective_recognition": {"intents": []}}]}
    ui_script(snapshot(batches=[batch]), r"""
responder = async path => path === '/api/matters/batch/invalid-seller'
  ? {ok: true, json: async () => initial.batches[0]} : null;
await click('record-detail', {kind: 'batch', id: 'invalid-seller'});
for (const value of ['卖货自报提取', '无效数字（NaN）', '无效数字（Infinity）', '卖货字段不完整或格式有误', '当前有效处理']) {
  assert.ok(drawer.innerHTML.includes(value), value);
}
assert.doesNotMatch(drawer.innerHTML, /\[object Object\]/);
""")


def test_reported_quote_is_not_displayed_as_an_authoritative_platform_price():
    publication = {"id": "unverified-publication", "state": "waiting_reference", "quoted_price": 3000,
                   "filters": {"model": "iPhone 15 Pro"}, "product_ids": []}
    ui_script(snapshot(publications=[publication]), r"""
assert.ok(page.innerHTML.includes('平台价 待核对'));
assert.ok(page.innerHTML.includes('自报报价 3000'));
assert.doesNotMatch(page.innerHTML, /原价 3000/);
""", initial_hash="#business/publication")
