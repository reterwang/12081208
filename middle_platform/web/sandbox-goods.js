"use strict";

const USER_CONFIG = Object.freeze({maxProducts:100});
const element = (identifier) => document.getElementById(identifier);
function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text !== undefined) result.textContent = String(text);
  if (className) result.className = className;
  return result;
}
async function queryGoods() {
  element("goods-products").replaceChildren(); element("goods-context").textContent = "";
  element("goods-status").textContent = "正在核对当前权限……"; element("goods-refresh").disabled = true;
  try {
    if (!/^\/sandbox\/goods\/e2e-[a-f0-9]{24}\/.+$/.test(location.pathname)) throw new Error("商品入口不属于有效测试运行。");
    const viewer = element("goods-viewer").value;
    const response = await fetch(`/api${location.pathname}?viewer=${encodeURIComponent(viewer)}`, {credentials:"same-origin"});
    const data = await response.json();
    if (!response.ok) throw new Error(response.status === 401 ? "请先返回测试台登录操作员，再打开此链接。" : data.error || `查询失败（HTTP ${response.status}）`);
    if (!data.synthetic || data.permission_checked !== true || !Array.isArray(data.products)) throw new Error("商品结果尚未通过合成范围与权限核对。");
    element("goods-context").textContent = `运行 ${data.run_id} · 范围 ${data.scope} · 货盘版本 ${data.catalog_version} · 查看商户 ${viewer}`;
    for (const product of data.products.slice(0, USER_CONFIG.maxProducts)) {
      const card = node("article", undefined, "inbox-card");
      card.append(node("h2", `${product.id} · ${product.model}`));
      const details = node("dl", undefined, "goods-details");
      for (const [label, value] of [["卖家", product.seller_id], ["展示群", product.group_id], ["机况", product.condition], ["容量", product.capacity], ["颜色", product.color], ["价格", `${product.price} 元`], ["当前可售数量", data.quantity_reliable ? `${product.quantity} 台` : "数量待核实"], ["状态", product.status], ["商品版本", product.version]]) {
        if (value !== undefined && value !== "") details.append(node("dt", label), node("dd", value));
      }
      card.append(details); element("goods-products").append(card);
    }
    element("goods-status").textContent = data.products.length ? "已按当前商户重新鉴权，展示本次查询的合成现货。" : "当前没有可见现货。";
  } catch (error) { element("goods-status").textContent = error.message || "查询未完成，请刷新重试。"; }
  finally { element("goods-refresh").disabled = false; }
}
const initialViewer = new URLSearchParams(location.search).get("viewer");
if (/^M0[1-5]$/.test(initialViewer || "")) element("goods-viewer").value = initialViewer;
element("goods-viewer-form").addEventListener("submit", (event) => { event.preventDefault(); queryGoods(); });
queryGoods();
