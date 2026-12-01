"use strict";
const element = (id) => document.getElementById(id);
const titles = {demands:"持续求购",publications:"卖家货源",issues:"待人工处理",actions:"执行记录",batches:"消息批次"};
const kinds = {demands:"demand",publications:"publication",issues:"issue",actions:"action",batches:"batch"};
const labels = {active:"持续中",paused:"已暂停",completed:"已完成",cancelled:"已取消",split:"已拆分",merged:"已合并",open:"待处理",resolved:"已处理",queued:"待执行",executing:"执行中",submitted:"已提交，待核实",unknown:"结果待核实",confirmed:"已核对",failed:"失败",blocked:"等待处理",waiting:"等待合批",processed:"已处理",waiting_listing:"等待上架",linked:"已补链",price_conflict:"价格待更正",partially_sold:"部分售出",sold:"卖家自报售出"};
let csrf = "", snapshot = {}, tab = "demands", selected = null, openedIssue = "";
const say = (message) => { element("feedback").textContent = message || ""; };
async function api(path, options = {}) {
  const response = await fetch(path, {...options, credentials:"same-origin", headers:{"Content-Type":"application/json", "X-CSRF-Token":csrf, ...(options.headers || {})}});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求暂未完成，请稍后刷新");
  return data;
}
function node(tag, text, className) { const value = document.createElement(tag); if (text !== undefined) value.textContent = text; if (className) value.className = className; return value; }
function table(target, headings, rows) {
  target.replaceChildren();
  if (!rows.length) { target.append(node("p", "当前没有记录。接入消息后，这里会显示实际进展。", "empty")); return; }
  const wrapper = node("div", undefined, "table-wrap"), result = node("table"), head = node("tr");
  headings.forEach((text) => head.append(node("th", text))); result.append(head);
  rows.forEach((values) => { const row = node("tr"); values.forEach((value) => { const cell = node("td"); cell.append(value instanceof Node ? value : document.createTextNode(String(value ?? "—"))); row.append(cell); }); result.append(row); });
  wrapper.append(result); target.append(wrapper);
}
function summary(item) { return item.summary || item.reason || Object.entries(item.filters || {}).map(([key, value]) => `${key}: ${value}`).join(" / ") || item.kind || item.type || item.id || item.action_key; }
function renderList() {
  element("list-title").textContent = titles[tab];
  const search = element("search").value.toLowerCase();
  const records = (snapshot[tab] || []).filter((item) => !search || JSON.stringify(item).toLowerCase().includes(search));
  table(element("list"), ["事项 / 条件", "状态", "数量 / 版本", "操作"], records.map((item) => {
    const button = node("button", "查看"); button.addEventListener("click", () => openDetail(kinds[tab], item.id || item.action_key));
    const state = item.human_paused ? "人工暂停" : (labels[item.state] || item.state || "—");
    const quantity = item.quantity == null ? "未指定数量" : `目标 ${item.quantity} · 完成 ${item.completed_quantity || 0}`;
    return [summary(item), state, `${quantity}${item.condition_version ? " · 条件 v" + item.condition_version : ""}`, button];
  }));
}
async function refresh() {
  snapshot = await api("/api/state");
  element("scope").textContent = `当前范围：${snapshot.scope}`;
  element("identity").textContent = snapshot.operator;
  const readiness = snapshot.readiness || {}, checks = {platform_configured:"业务后台",recognizer_configured:"理解模型",image_input_configured:"图片输入",feishu_configured:"飞书配置",feishu_enabled:"飞书通知",messenger_configured:"消息执行",cloud_customer_service_configured:"云端客服",orchestrator_configured:"编排连接",sending_enabled:"对外执行"};
  element("readiness").replaceChildren(...Object.entries(checks).map(([key, name]) => node("span", `${name} · ${readiness[key] ? "已配置" : "未启用"}`, `chip ${readiness[key] ? "ready" : "pending"}`)));
  const values = [["持续求购",(snapshot.demands || []).filter((item) => item.state === "active").length],["等待人工",(snapshot.issues || []).filter((item) => item.state === "open").length],["结果待核实",(snapshot.actions || []).filter((item) => ["unknown","submitted"].includes(item.state) && item.kind !== "orchestrator").length],["消息批次",(snapshot.batches || []).length]];
  element("metrics").replaceChildren(...values.map(([title,count]) => { const card = node("div", undefined,"metric"); card.append(node("span",title),node("strong",count)); return card; }));
  renderList();
  table(element("daily"),["群", "日期", "实际记录"],(snapshot.daily_metrics || []).map((item) => [item.group_id || "私聊", item.date, Object.entries(item.counts).map(([key,count]) => `${key}: ${count}`).join(" / ")]));
  try {
    const hub = await api("/api/orchestrator");
    element("orchestrator-status").textContent = hub.connected ? "编排服务已连接；状态来自实际运行记录。" : hub.reason;
    const state = hub.state || {};
    const runs = Array.isArray(state.runs) ? state.runs : Array.isArray(state.recent) ? state.recent : [];
    table(element("runs"),["轮次", "规则", "状态", "过程"],runs.slice(0,20).map((item) => { const button = node("button","查看过程"); button.addEventListener("click",async () => { try { const result = await api(`/api/orchestrator/runs/${item.id}/why`); selected = null; element("detail-data").textContent = JSON.stringify(result,null,2); element("decision-form").hidden = true; element("detail-summary").textContent = `编排轮次 ${item.id}`; element("detail").showModal(); } catch(error) { say(error.message); } }); return [item.id,item.rule || item.rule_name,labels[item.state] || item.state || item.outcome,button]; }));
  } catch (error) { element("orchestrator-status").textContent = error.message; }
  await openLinkedIssue();
}
async function openLinkedIssue() {
  if (!csrf || !location.hash.startsWith("#issue=")) return;
  let identifier;
  try { identifier = decodeURIComponent(location.hash.slice(7)); } catch { return; }
  if (!/^[a-f0-9]{40}$/.test(identifier) || identifier === openedIssue) return;
  openedIssue = identifier;
  await openDetail("issue",identifier);
}
async function openDetail(kind,id) {
  try {
    const item = await api(`/api/matters/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`);
    selected = {kind,id,item}; element("detail-summary").textContent = summary(item); element("detail-data").textContent = JSON.stringify(item,null,2);
    const subject = kind === "issue" && item.subject_id ? await api(`/api/matters/${encodeURIComponent(item.kind)}/${encodeURIComponent(item.subject_id)}`).catch(() => null) : null;
    selected.subject = subject;
    element("open-subject").hidden = !subject;
    element("open-subject").onclick = () => openDetail(item.kind,item.subject_id);
    const sourceEvents = item.events || subject?.events || (item.source_batches || subject?.source_batches || []).flatMap((batch) => batch.events || []);
    element("source-messages").replaceChildren(...sourceEvents.map((event) => node("p",event.content?.text || "图片或其他原始消息")));
    element("decision-form").hidden = false; element("reason").value = "";
    const valid = kind === "demand" ? ["pause","resume","correct","complete","cancel","split","merge"] : kind === "action" ? ["retry","cancel"] : kind === "publication" ? ["pause","resume","associate"] : kind === "batch" ? ["pause","resume","associate","dismiss"] : subject ? ["resume"] : ["pause"];
    Array.from(element("decision").options).forEach((option) => { option.hidden = !valid.includes(option.value); option.disabled = !valid.includes(option.value); });
    element("decision").value = valid[0];
    for (const [field,id] of [["model","model"],["capacity","capacity"],["condition","condition"],["color","color"],["price_min","price-min"],["price_max","price-max"]]) element(id).value = item.filters?.[field] ?? "";
    element("quantity").value = item.quantity ?? ""; element("product-ids").value = (item.product_ids || []).join("\n");
    element("merge-options").replaceChildren(...(snapshot.demands || []).filter((candidate) => candidate.id !== id && candidate.merchant_id === item.merchant_id && !["completed","cancelled","split","merged"].includes(candidate.state)).map((candidate) => {
      const label = node("label",undefined,"choice"), checkbox = node("input"); checkbox.type = "checkbox"; checkbox.value = candidate.id; checkbox.dataset.version = candidate._version;
      label.append(checkbox,node("span",`${summary(candidate)} · 目标 ${candidate.quantity ?? "未指定"} · 已完成 ${candidate.completed_quantity || 0} · ${candidate.id}`)); return label;
    }));
    configureDecision(); if (!element("detail").open) element("detail").showModal();
  } catch(error) { say(error.message); }
}
function field(container,title,key,value,type="text") {
  const label = node("label",title), input = node("input"); input.dataset.field = key; input.type = type; input.value = value ?? "";
  if (type === "number") input.min = ["quantity"].includes(key) ? "1" : "0";
  label.append(input); container.append(label); return input;
}
function addPart(initial={}) {
  if (element("parts-list").children.length >= 10) return;
  const row = node("fieldset",undefined,"part"), grid = node("div",undefined,"field-grid");
  const isBatch = selected.kind === "batch";
  if (isBatch) {
    const label = node("label","正确含义"), select = node("select"); select.dataset.field = "intent";
    for (const [value,text] of [["buy","新增求购"],["revise","更新求购"],["complete","部分或全部收齐"],["cancel","取消求购"],["sell","发布货源"],["sold","卖家自报售出"],["customer_service","客服问题"],["chat","普通聊天"],["clarify","需要向商户追问"]]) { const option = node("option",text); option.value = value; select.append(option); }
    select.value = initial.intent || "buy"; label.append(select); grid.append(label);
    field(grid,"对应求购编号（更新、取消、完成时填写）","demand_id",initial.demand_id);
    field(grid,"对应货源事项编号（售出时填写）","publication_id",initial.publication_id);
  }
  const filters = initial.filters || selected.item.filters || {};
  for (const [title,key] of [["型号","model"],["容量","capacity"],["成色","condition"],["颜色","color"],["最低价格","price_min"],["最高价格","price_max"]]) field(grid,title,key,filters[key],key.startsWith("price") ? "number" : "text");
  field(grid,isBatch ? "明确数量" : "此项剩余数量","quantity",initial.quantity,"number");
  if (isBatch) {
    field(grid,"商品编号（逗号分隔）","product_ids",(initial.product_ids || []).join(","));
    field(grid,"卖家群报价","quoted_price",initial.quoted_price,"number");
    field(grid,"向商户追问的内容","text",initial.text);
    const label = node("label",undefined,"choice"), checkbox = node("input"); checkbox.type = "checkbox"; checkbox.dataset.field = "all_sold"; checkbox.checked = initial.all_sold === true; label.append(checkbox,node("span","明确全部售出")); grid.append(label);
  }
  const remove = node("button","移除此项","secondary"); remove.type = "button"; remove.addEventListener("click",() => row.remove()); row.append(grid,remove); element("parts-list").append(row);
}
function configureDecision() {
  const decision = element("decision").value, batch = selected?.kind === "batch";
  element("correction-fields").hidden = !["correct","merge"].includes(decision);
  element("merge-fields").hidden = decision !== "merge";
  element("association-fields").hidden = decision !== "associate" || batch;
  element("parts-fields").hidden = decision !== "split" && !(decision === "associate" && batch);
  element("parts-list").replaceChildren();
  if (decision === "split") { element("parts-hint").textContent = "将剩余求购拆成两项或更多；数量合计须等于原事项的剩余数量。"; addPart(); addPart(); }
  if (decision === "associate" && batch) { element("parts-hint").textContent = "按原消息纠正含义，可拆为多项。已执行或结果不明的动作必须先核对。"; const intents = selected.item.recognition?.intents || [{}]; intents.forEach(addPart); }
}
function readParts() {
  return Array.from(element("parts-list").children).map((row) => {
    const output = {filters:{}};
    row.querySelectorAll("[data-field]").forEach((input) => {
      const key = input.dataset.field, value = input.value.trim();
      if (input.type === "checkbox") { if (input.checked) output[key] = true; return; }
      if (!value) return;
      if (["model","capacity","condition","color","price_min","price_max"].includes(key)) output.filters[key] = key.startsWith("price") ? Number(value) : value;
      else output[key] = key === "product_ids" ? value.split(/[,，\s]+/).filter(Boolean) : ["quantity","quoted_price"].includes(key) ? Number(value) : value;
    }); return output;
  });
}
element("login-form").addEventListener("submit", async (event) => { event.preventDefault(); try { const result = await api("/api/session",{method:"POST",body:JSON.stringify({username:element("username").value,password:element("password").value})}); csrf = result.csrf; element("password").value = ""; element("login-panel").hidden = true; element("workspace").hidden = false; say(""); await refresh(); } catch(error) { say(error.message); } });
element("refresh").addEventListener("click", () => refresh().then(() => say("已刷新实际状态")).catch((error) => say(error.message)));
element("logout").addEventListener("click", async () => { try { await api("/api/session",{method:"DELETE"}); location.reload(); } catch(error) { say(error.message); } });
element("search").addEventListener("input",renderList);
window.addEventListener("hashchange", () => openLinkedIssue());
document.querySelectorAll("[data-tab]").forEach((button) => button.addEventListener("click", () => { tab = button.dataset.tab; document.querySelectorAll("[data-tab]").forEach((value) => value.classList.toggle("selected",value === button)); renderList(); }));
element("close-detail").addEventListener("click", () => element("detail").close());
element("decision").addEventListener("change",configureDecision);
element("add-part").addEventListener("click",() => addPart());
element("decision-form").addEventListener("submit", async (event) => {
  event.preventDefault(); if (!selected) return;
  const body = {decision:element("decision").value,expected_version:selected.item._version,reason:element("reason").value};
  if (["correct","merge"].includes(body.decision)) { body.filters = {}; for (const [field,id] of [["model","model"],["capacity","capacity"],["condition","condition"],["color","color"],["price_min","price-min"],["price_max","price-max"]]) { const value = element(id).value.trim(); if (value) body.filters[field] = field.startsWith("price") ? Number(value) : value; } if (body.decision === "correct" && element("quantity").value) body.quantity = Number(element("quantity").value); }
  if (body.decision === "merge") { const choices = Array.from(element("merge-options").querySelectorAll("input:checked")); body.demand_ids = choices.map((input) => input.value); body.expected_versions = Object.fromEntries(choices.map((input) => [input.value,Number(input.dataset.version)])); }
  if (body.decision === "split") body.parts = readParts();
  if (body.decision === "associate") { if (selected.kind === "batch") body.recognition = {intents:readParts()}; else body.product_ids = element("product-ids").value.split(/[,，\s]+/).filter(Boolean); }
  if (selected.kind === "issue" && selected.subject) body.subject_expected_version = selected.subject._version;
  const button = event.submitter; button.disabled = true;
  try { await api(`/api/matters/${encodeURIComponent(selected.kind)}/${encodeURIComponent(selected.id)}/decisions`,{method:"POST",body:JSON.stringify(body)}); element("detail").close(); await refresh(); say("决定已登记，后续动作以执行记录为准。"); } catch(error) { say(error.message); } finally { button.disabled = false; }
});
api("/api/session").then(async (identity) => { if (identity.authenticated) { csrf = identity.csrf; element("login-panel").hidden = true; element("workspace").hidden = false; await refresh(); } }).catch((error) => say(error.message));
