import { environmentFor } from "./environment.js";

const USER_CONFIG = Object.freeze({
  defaultViewer: "M01",
  viewers: Object.freeze(["M01", "M02", "M03", "M04", "M05"]),
  maxProducts: 100,
  requestTimeoutMs: 15000,
  timeZone: "Asia/Shanghai",
});

const WORKBENCH_NAME = "商户运营AI工作台";
const element = (identifier) => document.getElementById(identifier);
const pageQuery = new URLSearchParams(location.search);
let activeRequest = null;
let requestSequence = 0;
let connectionState = {};
let environment = environmentFor();
let authenticatedViewer = "";
let testViewerSelected = false;

class BuyerPageError extends Error {
  constructor(status, message, code = "") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function node(tag, text, className) {
  const created = document.createElement(tag);
  if (text !== undefined && text !== null) created.textContent = String(text);
  if (className) created.className = className;
  return created;
}

function link(text, href, className) {
  const created = node("a", text, className);
  created.href = href;
  return created;
}

function record(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function textValue(value, fallback = "待补充") {
  return typeof value === "string" && value.trim() ? value.trim() : fallback;
}

function countValue(value) {
  return Number.isInteger(value) && value >= 0 ? value : null;
}

function money(value) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? `¥ ${value.toLocaleString("zh-CN", { maximumFractionDigits: 2 })}`
    : "价格待核实";
}

function formatTime(value) {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) return "";
  const date = new Date(value * 1000);
  if (!Number.isFinite(date.getTime())) return "";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    hour12: false, timeZone: USER_CONFIG.timeZone,
  }).format(date);
}

function currentRoute() {
  const match = /^\/(results|goods)\/([^/]+)\/?$/.exec(location.pathname);
  if (!match) throw new BuyerPageError(404, "入口不存在");
  let identifier;
  try { identifier = decodeURIComponent(match[2]); }
  catch { throw new BuyerPageError(400, "入口不完整"); }
  if (!identifier.trim() || identifier.length > 200 || /[\u0000-\u001f/\\]/.test(identifier)) {
    throw new BuyerPageError(400, "入口不完整");
  }
  return { kind: match[1], identifier };
}

function localPage(kind, identifier, viewer, resultId) {
  const query = new URLSearchParams();
  if (viewer) query.set("viewer_id", viewer);
  if (resultId) query.set("result_id", resultId);
  return `/${kind}/${encodeURIComponent(identifier)}${query.size ? `?${query}` : ""}`;
}

function workbenchLink() {
  return connectionState.mode === "simulation"
    ? { label: "返回模拟演练", href: "/ui#simulation" }
    : { label: "返回工作台", href: "/ui#overview" };
}

function applyEnvironment(state) {
  connectionState = state;
  environment = environmentFor(state);
  const formal = environment.connected && state.synthetic === false;
  const selectable = environment.synthetic;
  const destination = workbenchLink();
  element("goods-brand").href = destination.href;
  element("goods-brand").setAttribute("aria-label", `返回${WORKBENCH_NAME}${environment.connected ? "" : "模拟演练"}`);
  element("goods-workbench").href = destination.href;
  element("goods-workbench").textContent = destination.label;
  element("goods-viewer-label").textContent = environment.connected ? "测试身份" : "演练身份";
  element("goods-viewer-label").hidden = !selectable;
  element("goods-viewer").hidden = !selectable;
  element("goods-viewer").disabled = !selectable;
  element("goods-viewer-identity").hidden = selectable;
  element("goods-viewer-identity").textContent = authenticatedViewer ? `已核对买家 ${authenticatedViewer}` : "买家身份待认证";
  element("goods-environment").textContent = environment.connected
    ? state.synthetic === true ? "已连接测试中台 · 商品与库存为测试数据"
      : formal ? "已连接中台 · 查看范围由买家凭据核对" : "中台连接模式 · 正式买家需使用已认证入口"
    : state.mode === "simulation" ? "本地演练 · 商品与库存为演示数据" : "正在核对连接模式与查看权限";
}

async function readEnvironment(signal, sequence) {
  const response = await fetch("/healthz", {
    credentials: "same-origin", cache: "no-store", signal, headers: { Accept: "application/json" },
  });
  if (!response.ok) throw new BuyerPageError(503, "连接模式核对未完成");
  const health = record(await response.json());
  if (sequence !== requestSequence) return;
  if (!["connected", "simulation"].includes(health.mode)) throw new BuyerPageError(503, "连接模式未确认");
  if (connectionState.mode !== health.mode) authenticatedViewer = "";
  applyEnvironment({ ...(connectionState.mode === health.mode ? connectionState : {}), mode: health.mode });
}

function generatedLink(value, payload) {
  if (typeof value !== "string" || !value || value !== value.trim() || /[\u0000-\u001f\u007f]/.test(value)) return "";
  try {
    const candidate = new URL(value, location.origin);
    if (candidate.username || candidate.password) return "";
    if (candidate.protocol === "https:" && /^https:\/\//i.test(value)) return value;
    const synthetic = connectionState.mode === "simulation" || payload.query_receipt?.source?.domain === "synthetic";
    const loopback = ["localhost", "[::1]"].includes(candidate.hostname) || /^127(?:\.\d{1,3}){3}$/.test(candidate.hostname);
    return synthetic && loopback && candidate.protocol === "http:" &&
      (/^http:\/\//i.test(value) || value.startsWith("/") && !value.startsWith("//")) ? value : "";
  } catch { return ""; }
}

function localGeneratedRoute(value, kind, identifier) {
  if (!value) return false;
  try {
    const candidate = new URL(value, location.origin);
    const match = new RegExp(`^/${kind}/([^/]+)/?$`).exec(candidate.pathname);
    return candidate.origin === location.origin && match && decodeURIComponent(match[1]) === identifier;
  } catch { return false; }
}

function contextualLink(value, kind, identifier, viewer, resultId = "") {
  if (!localGeneratedRoute(value, kind, identifier)) return value;
  const candidate = new URL(value, location.origin);
  if (environment.synthetic && viewer) candidate.searchParams.set("viewer_id", viewer);
  if (resultId) candidate.searchParams.set("result_id", resultId);
  return candidate.href;
}

function currentResultLink(value, viewer, payload) {
  const destination = generatedLink(value, payload);
  if (!destination) return "";
  const candidate = new URL(destination, location.origin);
  const match = /^\/results\/([^/]+)\/?$/.exec(candidate.pathname);
  if (!match) return destination;
  try { return contextualLink(destination, "results", decodeURIComponent(match[1]), viewer); }
  catch { return ""; }
}

function badge(product) {
  const current = record(product);
  if (current.status === "sold") return node("span", "已售出", "status-badge is-unavailable");
  if (current.status === "unlisted") return node("span", "已下架", "status-badge is-unavailable");
  if (current.status === "available" && current.quantity !== 0) return node("span", "在售", "status-badge");
  return node("span", "状态待核实", "status-badge is-unknown");
}

function sellerLabel(product) {
  return textValue(product.seller_name, product.seller_id ? `商户 ${product.seller_id}` : "发布者待补充");
}

function groupLabel(product) {
  return textValue(product.group_name, product.group_id ? `群 ${product.group_id}` : "展示范围待核实");
}

function productSpecs(product) {
  return [product.capacity, product.color, product.condition]
    .filter((value) => typeof value === "string" && value.trim()).join(" · ") || "规格待补充";
}

function clearContent() {
  element("goods-title").textContent = "正在核对货源…";
  element("goods-eyebrow").textContent = "查看权限与库存核对中";
  element("goods-eyebrow").classList.remove("product-eyebrow");
  element("goods-description").textContent = "核对完成后展示当前身份可查看的货源。";
  document.title = `正在核对货源 · ${WORKBENCH_NAME}`;
  element("goods-products").replaceChildren();
  element("goods-detail").replaceChildren();
  element("goods-detail").hidden = true;
  element("goods-notices").replaceChildren();
  element("goods-empty").replaceChildren();
  element("goods-empty").hidden = true;
  element("goods-conditions").replaceChildren();
  element("goods-conditions-panel").hidden = true;
  element("goods-summary").replaceChildren();
  element("goods-summary").hidden = true;
  element("goods-back").hidden = true;
  element("goods-breadcrumb").replaceChildren();
}

function announce(message, error = false) {
  element("goods-status").textContent = message;
  element("goods-permission").classList.toggle("is-error", error);
}

function emptyState(title, description, { error = false, retry = false, action } = {}) {
  const panel = element("goods-empty");
  panel.hidden = false;
  panel.classList.toggle("is-error", error);
  panel.replaceChildren(node("h2", title), node("p", description));
  const actions = node("div", null, "empty-actions");
  if (retry) {
    const retryButton = node("button", "重新查询", "button button-primary");
    retryButton.type = "button";
    retryButton.addEventListener("click", queryGoods);
    actions.append(retryButton);
  }
  if (action) actions.append(link(action.label, action.href, "button button-secondary"));
  const destination = workbenchLink();
  actions.append(link(destination.label, destination.href, "button button-secondary"));
  panel.append(actions);
}

function showError(error) {
  clearContent();
  const status = error.status || 0;
  const connected = environment.connected;
  authenticatedViewer = "";
  if (connected) applyEnvironment({mode: "connected"});
  element("goods-viewer-identity").textContent = "买家身份未确认";
  element("goods-environment").textContent = connected ? "中台连接模式 · 本次查询未完成，当前未展示货源" : "本次查询未完成 · 当前未展示货源";
  const states = {
    400: ["查看入口不完整", connected ? "请检查商品或结果链接与买家身份。M01—M05 仅适用于测试中台。" : "请检查商品或结果链接，并选择 M01—M05 范围内的演练身份后重新查询。"],
    401: [connected ? "需要买家认证" : "需要重新登录演练", connected ? "正式中台须从已认证的买家入口进入；工作台登录与测试身份选择不能代替买家认证。" : "请返回模拟演练登录，再打开此入口核对当前权限。"],
    403: ["当前身份无权查看", connected ? "尚未取得此货源的买家查看权限。正式中台须从已认证的买家入口进入；M01—M05 仅供测试中台核对权限。" : "这条货源不在当前商户可查看的范围内。可以切换获准的演练身份，或返回工作台核对账号与群关系。"],
    404: ["这个入口暂时不可用", connected ? "中台未返回此商品或结果。请核对买家权限，并从工作台获取当前有效的结果链接。" : "商品或结果可能不属于当前演练，也可能已被重置。请返回模拟演练获取新的结果链接。"],
    408: ["货源查询超时", "本次未能完成权限与库存核对，尚未展示旧数据。请稍后重新查询。"],
    502: ["查询依据尚待核实", "本次身份、权限或货源查询依据未能完整核对，当前未展示货源。请重新查询。"],
    503: ["货源连接暂不可用", "本次未能完成连接与库存核对，请恢复服务连接后重新查询。"],
  };
  const authentication = {
    buyer_auth_unavailable: ["买家认证接入未就绪", "此入口尚未接入可核实的买家认证。请由部署方完成买家认证接入后再访问。"],
    buyer_auth_required: ["需要买家认证", "请通过已认证的买家入口访问。工作台账号和页面中填写的身份不能代替买家认证。"],
    buyer_auth_failed: ["买家认证未通过", "本次买家认证未能核实，或原认证上下文已失效。请从已认证的买家入口重新进入。"],
  };
  const [title, description] = authentication[error.code] || states[status] || ["暂时无法查询货源", "本次未能完成权限与库存核对。请检查服务连接，然后重新查询。"];
  element("goods-title").textContent = "查看货源";
  element("goods-eyebrow").textContent = `${environment.connected ? "中台连接模式" : connectionState.mode === "simulation" ? "本地演练" : "连接待核对"} · 货源查询`;
  element("goods-eyebrow").classList.remove("product-eyebrow");
  element("goods-description").textContent = "权限与库存核对完成后，才会展示当前结果。";
  element("goods-permission").textContent = status === 403 ? "当前身份未获准查看" : "本次查询未完成";
  element("goods-footer-icon").hidden = true;
  element("goods-footer-note").textContent = "本次查询尚未完成；请重新核对查看权限与库存。";
  document.title = `查询未完成 · ${WORKBENCH_NAME}`;
  announce(title, true);
  emptyState(title, description, { error: true, retry: ![401, 404].includes(status) });
}

function notice(title, description, action) {
  const created = node("section", null, "notice");
  const copy = node("div", null, "notice-copy");
  copy.append(node("h2", title, "notice-title"), node("p", description, "notice-body"));
  created.append(copy);
  if (action) created.append(link(action.label, action.href, "button button-secondary"));
  element("goods-notices").append(created);
}

function renderFilters(filters, version, changed) {
  const labels = { model: "机型", capacity: "容量", condition: "成色", color: "颜色", price_min: "最低价", price_max: "最高价" };
  const panel = element("goods-conditions-panel");
  const chips = element("goods-conditions");
  chips.replaceChildren();
  for (const [key, label] of Object.entries(labels)) {
    const value = filters[key];
    if (value === undefined || value === null || value === "") continue;
    const chip = node("span", null, "condition-chip");
    chip.append(node("span", label, "condition-label"), node("span", key.startsWith("price_") ? money(value) : value));
    chips.append(chip);
  }
  if (!chips.childElementCount) chips.append(node("span", "未限定机型、成色或价格", "condition-chip"));
  element("goods-conditions-title").textContent = changed ? "此链接的求购条件" : "当前求购条件";
  element("goods-condition-version").textContent = countValue(version) !== null ? `v${version}` : "版本待确认";
  panel.hidden = false;
}

function productRow(product, quantityReliable, viewer, resultId, payload) {
  const row = node("article", null, "product-row");
  const copy = node("div", null, "product-copy");
  const heading = node("div", null, "product-heading");
  heading.append(node("h2", textValue(product.model, "商品信息待补充"), "product-title"), badge(product));
  copy.append(heading, node("p", productSpecs(product), "product-spec"), node("p", `发布者 ${sellerLabel(product)} · ${groupLabel(product)}`, "product-seller"));
  const priceStock = node("div", null, "product-price-stock");
  priceStock.append(node("p", `${money(product.price)}${typeof product.price === "number" ? " / 台" : ""}`, "product-price"));
  const quantity = countValue(product.quantity);
  priceStock.append(node("span", quantityReliable && quantity !== null ? `可售 ${quantity} 台` : "数量待核实", "stock-quantity"));
  const destination = generatedLink(product.goods_url, payload);
  row.append(copy, priceStock, destination
    ? link("查看商品", contextualLink(destination, "goods", product.id, viewer, resultId), "button button-primary")
    : node("span", "商品入口待核实", "stock-quantity"));
  return row;
}

function normalizeResult(payload) {
  const snapshot = record(payload.snapshot);
  const products = payload.products ?? snapshot.products;
  if (!Array.isArray(products) || products.some((product) => !product || typeof product !== "object" || !product.id)) {
    throw new BuyerPageError(502, "查询未完成");
  }
  const quantity = countValue(payload.quantity ?? snapshot.quantity);
  const reliable = (payload.quantity_reliable ?? snapshot.quantity_reliable) === true && quantity !== null;
  return {
    products, quantity, reliable,
    filters: record(payload.filters ?? snapshot.filters),
    version: payload.condition_version,
    changed: payload.changed === true || payload.condition_updated === true,
    latestVersion: payload.latest_condition_version ?? payload.current_condition_version,
    latestLink: payload.latest_link ?? payload.current_link,
    ended: payload.ended === true,
    queriedAt: payload.queried_at ?? snapshot.queried_at,
  };
}

function verifyQueryEvidence(payload, route) {
  if (!environment.connected) return;
  const receipt = record(payload.query_receipt);
  const source = record(receipt.source);
  const query = record(receipt.query);
  const observation = source.observed_at;
  const sourceValid = ["sample", "synthetic", "provider"].includes(source.domain) &&
    typeof source.id === "string" && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$/.test(source.id) &&
    (typeof source.version === "string" && source.version.trim() || typeof observation === "number" && Number.isFinite(observation) && observation >= 0) &&
    (source.domain === "provider" || typeof source.dataset_id === "string" && source.dataset_id.trim()) &&
    (!payload.synthetic || source.domain === "synthetic");
  const products = payload.products ?? payload.snapshot?.products;
  const outcome = route.kind === "results" && Array.isArray(products) && !products.length ? "empty" : "matched";
  if (receipt.schema_version !== 1 || query.viewer_id !== payload.viewer_id || !sourceValid ||
      typeof query.group_id !== "string" || typeof query.seller_id !== "string" ||
      !query.filters || typeof query.filters !== "object" || Array.isArray(query.filters) ||
      receipt.coverage?.complete !== true || !["full_enumeration", "complete_query", "all_model_branches", "reference_collection"].includes(receipt.coverage.basis) ||
      receipt.outcome !== outcome) throw new BuyerPageError(502, "查询依据未核实");
}

function renderResults(payload, route, viewer) {
  const result = normalizeResult(payload);
  const resultLink = generatedLink(payload.result_link, payload);
  const resultId = localGeneratedRoute(resultLink, "results", route.identifier) || connectionState.mode === "simulation" ? route.identifier : "";
  const timestamp = formatTime(result.queriedAt);
  element("goods-eyebrow").textContent = `匹配结果 · 商户 ${viewer}`;
  element("goods-title").textContent = "符合条件的现货";
  element("goods-description").textContent = `${timestamp ? `查询于 ${timestamp}` : "查询时间待记录"} · 每次打开重新核对权限`;
  document.title = `匹配结果 · ${WORKBENCH_NAME}`;
  const summary = element("goods-summary");
  summary.replaceChildren(
    node("span", result.reliable ? `${result.quantity} 台` : "数量待核实", `summary-value${result.reliable ? "" : " is-pending"}`),
    node("span", `${result.products.length} 条${result.reliable ? "去重库存 · 数量已核实" : "有权货源 · 不估算台数"}`, "summary-label"),
  );
  summary.hidden = false;
  renderFilters(result.filters, result.version, result.changed);
  if (result.changed) {
    const latest = currentResultLink(result.latestLink, viewer, payload);
    const currentVersion = countValue(result.latestVersion) !== null ? `v${result.latestVersion}` : "新条件";
    notice(
      `此链接使用${countValue(result.version) !== null ? ` v${result.version}` : "旧条件"}，当前已更新为 ${currentVersion}`,
      "旧链接按原有条件查询当前库存。请使用当前入口查看最新条件对应的匹配结果。",
      latest ? { label: `当前 ${currentVersion} 结果入口`, href: latest } : null,
    );
  }
  if (result.ended) notice("此求购事项已结束", "当前页面仍按此链接的条件核对可见库存；该求购不再继续自动跟进。可返回工作台查看事项记录。");
  if (!result.reliable && result.products.length) notice("可售数量尚待核实", "当前可以查看符合条件的货源，不合计尚未核实的库存数量。请刷新查询，或返回工作台核对货盘。");
  for (const product of result.products.slice(0, USER_CONFIG.maxProducts)) {
    element("goods-products").append(productRow(product, result.reliable, viewer, resultId, payload));
  }
  if (result.products.length > USER_CONFIG.maxProducts) {
    notice("当前展示部分货源", `本次共有 ${result.products.length} 条结果，页面展示前 ${USER_CONFIG.maxProducts} 条。可返回工作台缩小求购条件后查看。`);
  }
  if (!result.products.length) {
    const latest = result.changed ? currentResultLink(result.latestLink, viewer, payload) : "";
    emptyState("暂时没有符合条件的现货", "当前没有同时符合此链接条件和查看权限的在售货源。可刷新核对最新库存，或返回工作台调整条件与查看范围。", {
      retry: true, action: latest ? { label: "查看当前条件结果", href: latest } : null,
    });
  }
  element("goods-footer-icon").hidden = false;
  element("goods-footer-note").textContent = "每次查询重新核对可见在售商品，并按同一货源去重库存。";
  announce(result.products.length ? `已核对当前权限，展示 ${result.products.length} 条匹配货源。` : "当前没有符合条件且有权查看的现货。");
}

function fact(label, value, valueClass, note) {
  const pair = node("dl", null, "spec-pair");
  const content = node("dd", value, valueClass);
  if (note) content.append(node("span", note, "detail-extra"));
  pair.append(node("dt", label), content);
  return pair;
}

function renderQueryEvidence(payload) {
  const receipt = record(payload.query_receipt);
  if (!Object.keys(receipt).length) return;
  const query = record(receipt.query);
  const source = record(receipt.source);
  const domains = {sample: "样本数据", synthetic: "合成数据", provider: "平台数据"};
  const bases = {full_enumeration: "完整枚举", complete_query: "完整查询", all_model_branches: "全部机型分支已覆盖", reference_collection: "完整引用集合"};
  const evidence = node("section", null, "notice");
  const copy = node("div", null, "notice-copy");
  copy.append(node("h2", `本次查询依据 · ${receipt.outcome === "matched" ? "已匹配" : receipt.outcome === "empty" ? "完整查询无匹配" : "查询未知"}`, "notice-title"),
    fact("实际查询主体", textValue(query.viewer_id, "未提供")),
    fact("实际查询范围", `${query.group_id ? `限定群 ${query.group_id}` : "全部授权货源（all_authorized）"} · ${query.seller_id ? `卖家 ${query.seller_id}` : "未限定卖家"}`),
    fact("优先展示群", `${payload.preferred_group_id || "未指定"}（仅排序与群小计）`),
    fact("来源", `${domains[source.domain] || "来源未核实"} · ${textValue(source.id, "未提供")}`),
    fact("数据集 / 源版本", `${textValue(source.dataset_id, "未提供")} · ${textValue(source.version, "未提供")}`),
    fact("源观测时间", formatTime(source.observed_at) || "源观测时间未提供"),
    fact("我方查询时间", formatTime(receipt.queried_at) || "未提供"),
    fact("覆盖依据", receipt.coverage?.complete === true ? bases[receipt.coverage.basis] || "覆盖依据待核实" : "完整覆盖未证实"));
  evidence.append(copy);
  element("goods-notices").append(evidence);
}

function renderProduct(payload, route, viewer) {
  const product = record(payload.product);
  if (!product.id) throw new BuyerPageError(502, "商品信息未返回");
  const quantity = countValue(product.quantity);
  const reliable = (payload.quantity_reliable ?? product.quantity_reliable) === true && quantity !== null;
  const updatedAt = formatTime(product.updated_at ?? product.last_updated_at);
  const queriedAt = formatTime(payload.queried_at);
  const productLink = generatedLink(product.goods_url, payload);
  const context = pageQuery.get("result_id") || "";
  const resultId = localGeneratedRoute(productLink, "goods", route.identifier) && context.length <= 200 &&
    !/[\u0000-\u001f/\\]/.test(context) ? context : "";
  const destination = workbenchLink();
  const back = resultId ? localPage("results", resultId, environment.synthetic ? viewer : "") : destination.href;
  const breadcrumb = element("goods-breadcrumb");
  breadcrumb.append(link(resultId ? "匹配结果" : environment.connected ? "工作台" : "模拟演练", back), node("span", "›", "breadcrumb-separator"), node("span", "商品详情"));
  element("goods-eyebrow").textContent = `商品 ${product.id} · ${environment.connected ? payload.synthetic ? "中台测试货源" : "中台货源" : "演示货源"}`;
  element("goods-eyebrow").classList.add("product-eyebrow");
  element("goods-title").textContent = [textValue(product.model, "商品详情"), product.capacity].filter(Boolean).join(" · ");
  element("goods-description").textContent = `${[product.color, product.condition].filter(Boolean).join(" · ")} · 发布者 ${sellerLabel(product)}`;
  const summary = element("goods-summary");
  summary.replaceChildren(badge(product));
  summary.hidden = false;
  document.title = `${textValue(product.model, "商品详情")} · ${WORKBENCH_NAME}`;
  const details = element("goods-detail");
  details.hidden = false;
  const inventory = node("section", null, "detail-card");
  const stats = node("div", null, "detail-main-stats");
  stats.append(
    fact("当前报价", `${money(product.price)}${typeof product.price === "number" ? " / 台" : ""}`, "detail-number is-price"),
    fact("当前可售", reliable ? `${quantity} 台` : "数量待核实", reliable ? "detail-number" : "", !reliable && quantity !== null ? `登记数量 ${quantity} 台，待核实` : ""),
    fact(updatedAt ? "最近更新" : "最近查询", updatedAt || queriedAt || "时间待记录", "", `${reliable ? "数量已核实" : "数量待核实"}${product.stock_id ? ` · 库存记录 ${product.stock_id}` : ""}`),
  );
  const specs = node("div", null, "detail-facts");
  specs.append(fact("机型", textValue(product.model)), fact("容量与颜色", [product.capacity, product.color].filter(Boolean).join(" · ") || "待补充"), fact("成色", textValue(product.condition)));
  const scope = node("div", null, "detail-scope");
  scope.append(fact("发布者", `${sellerLabel(product)}${product.seller_name && product.seller_id ? ` · 商户 ${product.seller_id}` : ""}`), fact("查看权限范围", `${groupLabel(product)} · 当前身份 ${viewer} 可见`));
  inventory.append(stats, specs, scope);
  const source = record(payload.source ?? product.source);
  const description = textValue(product.source_description ?? product.description ?? source.text ?? payload.description, "尚未记录原始描述。请返回工作台，查看对应卖货消息中的商品说明。");
  const descriptionCard = node("section", null, "detail-card");
  const sourceAt = formatTime(source.at ?? product.published_at ?? product.created_at);
  descriptionCard.append(node("h2", "卖家原始描述"), node("p", description, "source-description"), node("p", `来自 ${sellerLabel(product)} · ${groupLabel(product)}${sourceAt ? ` · ${sourceAt}` : ""}`, "source-context"));
  const sourceLink = node("div", null, "source-link-box");
  sourceLink.append(node("span", "商品链接", "source-link-label"), productLink
    ? link(new URL(productLink, location.origin).href, contextualLink(productLink, "goods", product.id, viewer, resultId), "source-link")
    : node("span", "商品入口待核实"), node("span", `${environment.connected ? "当前中台入口" : "本地演练地址"} · 打开时重新核对查看权限`, "source-link-note"));
  descriptionCard.append(sourceLink);
  details.append(inventory, descriptionCard);
  element("goods-back").hidden = false;
  element("goods-back").textContent = resultId ? "返回匹配结果" : destination.label;
  element("goods-back").href = back;
  element("goods-footer-icon").hidden = true;
  element("goods-footer-note").textContent = "商品信息随库存变化更新；本页不提供下单与支付。";
  if (product.status !== "available" || quantity === 0) notice("这条商品当前不可售", "当前商品已售出、下架或可售状态待核实。请返回匹配结果查看其他货源，或刷新核对最新状态。");
  announce("已按当前身份重新核对商品信息与查看权限。");
}

async function queryGoods() {
  const sequence = ++requestSequence;
  if (activeRequest) activeRequest.abort();
  const controller = new AbortController();
  activeRequest = controller;
  let timedOut = false;
  let timeout;
  clearContent();
  element("goods-content").setAttribute("aria-busy", "true");
  element("goods-refresh").disabled = true;
  element("goods-refresh-label").textContent = "正在核对…";
  element("goods-viewer-identity").textContent = "买家身份待核对";
  element("goods-permission").textContent = "正在核对查看权限";
  announce("正在核对当前身份与最新库存。");
  try {
    const route = currentRoute();
    timeout = setTimeout(() => { timedOut = true; controller.abort(); }, USER_CONFIG.requestTimeoutMs);
    await readEnvironment(controller.signal, sequence);
    if (sequence !== requestSequence) return;
    if (!environment.connected && !testViewerSelected && initialViewer && !USER_CONFIG.viewers.includes(initialViewer)) throw new BuyerPageError(400, "演练身份无效");
    const viewer = environment.synthetic
      ? testViewerSelected || !environment.connected ? element("goods-viewer").value : initialViewer
      : authenticatedViewer || initialViewer;
    if ((!environment.connected && !USER_CONFIG.viewers.includes(viewer)) || viewer && (viewer.length > 200 || viewer !== viewer.trim() || /[\u0000-\u001f\u007f-\u009f]/.test(viewer))) {
      throw new BuyerPageError(400, "查看身份无效");
    }
    const address = new URL(location.href);
    if (viewer) address.searchParams.set("viewer_id", viewer);
    else address.searchParams.delete("viewer_id");
    address.searchParams.delete("viewer");
    history.replaceState(null, "", `${address.pathname}${address.search}${address.hash}`);
    const response = await fetch(`/api/buyer/${route.kind}/${encodeURIComponent(route.identifier)}${viewer ? `?viewer_id=${encodeURIComponent(viewer)}` : ""}`, {
      credentials: "same-origin", cache: "no-store", signal: controller.signal, headers: { Accept: "application/json" },
    });
    if (!response.ok) {
      const failure = await response.json().catch(() => ({}));
      const code = ["buyer_auth_unavailable", "buyer_auth_required", "buyer_auth_failed"].includes(failure?.error_code) ? failure.error_code : "";
      throw new BuyerPageError(response.status, "查询未完成", code);
    }
    let payload;
    try { payload = await response.json(); }
    catch { throw new BuyerPageError(502, "查询未完成"); }
    if (sequence !== requestSequence) return;
    if (typeof payload?.synthetic !== "boolean" || !environment.connected && payload.synthetic !== true) throw new BuyerPageError(502, "数据来源未确认");
    if (payload.permission_checked !== true || typeof payload.viewer_id !== "string" || !payload.viewer_id.trim() || viewer && payload.viewer_id !== viewer) throw new BuyerPageError(403, "身份核对未通过");
    verifyQueryEvidence(payload, route);
    authenticatedViewer = payload.viewer_id;
    applyEnvironment({ mode: connectionState.mode, synthetic: payload.synthetic });
    if (route.kind === "results") renderResults(payload, route, authenticatedViewer);
    else renderProduct(payload, route, authenticatedViewer);
    renderQueryEvidence(payload);
    element("goods-permission").textContent = "已按当前权限核对";
  } catch (error) {
    if (sequence !== requestSequence) return;
    if (error.name === "AbortError" && !timedOut) return;
    showError(timedOut ? new BuyerPageError(408, "查询超时") : error);
  } finally {
    clearTimeout(timeout);
    if (sequence === requestSequence) {
      element("goods-content").setAttribute("aria-busy", "false");
      element("goods-refresh").disabled = false;
      element("goods-refresh-label").textContent = "刷新货源";
      activeRequest = null;
    }
  }
}

const initialViewer = pageQuery.get("viewer_id") ?? pageQuery.get("viewer") ?? "";
element("goods-viewer").value = USER_CONFIG.viewers.includes(initialViewer) ? initialViewer : USER_CONFIG.defaultViewer;
element("goods-viewer-form").addEventListener("submit", (event) => { event.preventDefault(); testViewerSelected = environment.synthetic; queryGoods(); });
element("goods-viewer").addEventListener("change", () => { testViewerSelected = true; queryGoods(); });
window.addEventListener("pageshow", (event) => { if (event.persisted) queryGoods(); });
applyEnvironment({});
queryGoods();
