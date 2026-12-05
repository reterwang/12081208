"""Normal drawer and trace rendering complements the actual connected browser."""
import copy

from tests.test_workbench_notifications_ui import snapshot, ui_script


RECEIPT = {"schema_version": 1, "outcome": "matched", "reason_code": "",
           "query": {"viewer_id": "merchant-ui", "filters": {"model": "15 Pro"}, "group_id": "", "seller_id": ""},
           "source": {"id": "offline-ui-inventory", "domain": "synthetic", "dataset_id": "ui-fixture",
                      "version": "catalog:7", "observed_at": None},
           "coverage": {"complete": True, "basis": "full_enumeration"}, "queried_at": 1796428800}
DEMAND = {"id": "demand-query", "state": "active", "condition_version": 1, "merchant_id": "merchant-ui",
          "group_id": "group-ui", "filters": {"model": "15 Pro"}, "match_condition_version": 1,
          "match_status": "checked", "match_count": 1, "source_batches": [],
          "match_check": {"status": "checked", "permission_checked": True, "condition_version": 1,
                          "checked_at": 1796428800, "count": 1, "quantity": None, "quantity_reliable": False,
                          "preferred_group_id": "group-ui", "group_count": 1, "group_quantity": None,
                          "products": [{"id": "product-ui", "seller_id": "seller-ui", "group_id": "group-ui", "model": "15 Pro"}],
                          "query_receipt": RECEIPT}}


def test_normal_demand_drawer_and_full_trace_show_safe_query_evidence():
    evidence = [{"subject": DEMAND["id"], "name": "matching_checked", "data": {"condition_version": 1, "query_receipt": RECEIPT}}]
    ui_script(snapshot(demands=[DEMAND], evidence=evidence), r"""
responder = async path => path === '/api/matters/demand/demand-query'
  ? {ok: true, json: async () => initial.demands[0]} : null;
await click('matter', {kind: 'demand', id: 'demand-query'});
for (const value of ['本方归一化查询回执', '已匹配', '全部授权货源', 'all_authorized', '优先展示群',
 'group-ui', 'merchant-ui', '合成数据', 'offline-ui-inventory', 'ui-fixture', 'catalog:7',
 '完整枚举', '源观测时间未提供', '我方查询时间', '库存台数待核实']) assert.ok(drawer.innerHTML.includes(value), value);
assert.doesNotMatch(drawer.innerHTML, /已核实正式身份|匹配 1 条 \/ 0 台/);
await click('trace');
for (const value of ['本方归一化查询回执', '历史查询依据', 'query_receipt', 'catalog:7']) assert.ok(drawer.innerHTML.includes(value), value);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#business")


def test_unknown_receipt_explains_safe_reason_and_never_announces_empty_stock():
    demand = copy.deepcopy(DEMAND)
    demand["match_status"] = "unavailable"
    demand["match_check"] = {"status": "unavailable", "condition_version": 1, "preferred_group_id": "group-ui",
        "query_receipt": {key: value for key, value in RECEIPT.items() if key not in {"source", "coverage"}}}
    demand["match_check"]["query_receipt"].update(outcome="unknown", reason_code="coverage_incomplete")
    ui_script(snapshot(demands=[demand], evidence=[]), r"""
responder = async path => path === '/api/matters/demand/demand-query'
  ? {ok: true, json: async () => initial.demands[0]} : null;
await click('matter', {kind: 'demand', id: 'demand-query'});
for (const value of ['查询未知', '覆盖不足或分页未完成', 'coverage_incomplete', '全部授权货源']) assert.ok(drawer.innerHTML.includes(value), value);
assert.doesNotMatch(drawer.innerHTML, /暂未找到符合当前条件|完整枚举|查询时已核验买家权限/);
""", initial_hash="#business")


def test_normal_publication_and_trace_render_original_collection_scope_and_source():
    reference = {"reference": "https://goods.invalid/original?description=<script>bad()</script>",
                 "product_ids": ["product-ui", "product-second"], "viewer_id": "merchant-ui", "seller_id": "seller-ui",
                 "group_id": "group-ui", "permission_checked": True, "source": RECEIPT["source"],
                 "coverage": {"complete": True, "basis": "reference_collection"}, "resolved_at": 1796428800}
    publication = {"id": "publication-query", "state": "linked", "merchant_id": "seller-ui", "group_id": "group-ui",
                   "filters": {"model": "15 Pro"}, "product_ids": reference["product_ids"], "reference_receipts": [reference]}
    evidence = [{"subject": publication["id"], "name": "supply_query_checked",
                 "data": {"association_version": 2, "reference_receipts": [reference]}}]
    ui_script(snapshot(publications=[publication], evidence=evidence), r"""
responder = async path => path === '/api/matters/publication/publication-query'
  ? {ok: true, json: async () => initial.publications[0]} : null;
await click('matter', {kind: 'publication', id: 'publication-query'});
for (const value of ['原链接核验依据', '原短链', 'product-ui', 'product-second', 'seller-ui', 'merchant-ui',
 'group-ui', '完整引用集合', 'catalog:7', '我方解析时间']) assert.ok(drawer.innerHTML.includes(value), value);
assert.match(drawer.innerHTML, /&lt;script&gt;bad\(\)&lt;\/script&gt;/);
assert.doesNotMatch(drawer.innerHTML, /<script>/);
await click('trace');
assert.ok(drawer.innerHTML.includes('原链接核验依据'));
assert.ok(drawer.innerHTML.includes('reference_receipts'));
assert.ok(drawer.innerHTML.includes('历史查询依据'));
assert.ok(drawer.innerHTML.includes('关联 v2'));
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#business/publication")
