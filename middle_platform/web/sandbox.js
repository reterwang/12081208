"use strict";

const USER_CONFIG = Object.freeze({pollIntervalMs:3000, quietSeconds:30, checkpointTimeoutSeconds:180, maxAdvanceSeconds:2678400, maxVisibleRecords:100, maxScenarioSteps:500, maxScenarioBytes:2097152});
const element = (id) => document.getElementById(id);
const merchantIds = ["M01", "M02", "M03", "M04", "M05"];
const fixtureNames = {buyer_clear:"清晰求购图", seller_a:"卖家报价图 A", seller_b:"卖家报价图 B", blur:"模糊图"};
const labels = {active:"持续中", paused:"已暂停", completed:"已完成", cancelled:"已取消", split:"已拆分", merged:"已合并", waiting:"等待合批", processing:"处理中", processed:"已处理", blocked:"等待处理", open:"待人工处理", resolved:"已处理", queued:"待执行", executing:"执行中", submitted:"已提交，待核实", unknown:"结果待核实", confirmed:"已核对合成回执", failed:"失败", waiting_listing:"等待上架", linked:"已关联", price_conflict:"价格待更正", partially_sold:"部分售出", sold:"卖家自报售出", waiting_reference:"等待引用核验", reference_missing:"缺少来源链接", reference_invalid:"引用失效或无效", reference_denied:"引用权限不符", reference_ambiguous:"引用范围待确认", reference_unavailable:"引用服务待核实", description_conflict:"描述不一致", inventory_conflict:"库存待核实", superseded:"已被新事项接续"};
let csrf = "", snapshot = {}, busy = false, refreshing = null, lastRefresh = null, replaying = false, replayStopped = false, selectedResult = "";
let attachments = [], scenarioSteps = [], captureEpoch = null, replayBatchIds = new Set();
let generatedProductLink = null;
let draftContext = null, timelineContext = "", timelineSignature = "";
const assets = new Map();
const drafts = new Map();
const pretty = (value) => JSON.stringify(value, null, 2);
const records = (value) => Array.isArray(value) ? value : value && typeof value === "object" ? Object.entries(value).map(([key, item]) => typeof item === "object" && item !== null ? {id:key, ...item} : {id:key, value:item}) : [];
const say = (message) => { element("feedback").textContent = message || ""; };

function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text !== undefined) result.textContent = String(text);
  if (className) result.className = className;
  return result;
}
function time(value) {
  if (value === undefined || value === null || value === "") return "—";
  const timestamp = typeof value === "number" ? value * 1000 : value;
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat("zh-CN", {timeZone:"Asia/Shanghai", year:"numeric", month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false}).format(date);
}
function table(target, headings, rows) {
  target.replaceChildren();
  if (!rows.length) { target.append(node("p", "当前没有记录。", "empty")); return; }
  const wrapper = node("div", undefined, "table-wrap"), result = node("table"), head = node("thead"), heading = node("tr"), body = node("tbody");
  headings.forEach((title) => heading.append(node("th", title)));
  head.append(heading); result.append(head);
  rows.forEach((values) => { const row = node("tr"); values.forEach((value) => { const cell = node("td"); cell.append(value instanceof Node ? value : document.createTextNode(String(value ?? "—"))); row.append(cell); }); body.append(row); });
  result.append(body); wrapper.append(result); target.append(wrapper);
}
function stateTag(value) {
  const kind = ["blocked", "failed", "unknown", "submitted", "open", "price_conflict"].includes(value) ? " attention" : ["confirmed", "processed", "completed", "resolved"].includes(value) ? " ready" : "";
  return node("span", labels[value] || value || "—", "tag" + kind);
}
function detailButton(value, title = "记录详情") {
  const button = node("button", "详情", "secondary"); button.type = "button";
  button.addEventListener("click", () => { element("record-title").textContent = title; element("record-data").textContent = pretty(value); element("record-dialog").showModal(); });
  return button;
}
async function api(path, options = {}) {
  const multipart = options.body instanceof FormData;
  const response = await fetch(path, {...options, credentials:"same-origin", headers:{...(multipart ? {} : {"Content-Type":"application/json"}), "X-CSRF-Token":csrf, ...(options.headers || {})}});
  let data;
  try { data = await response.json(); } catch { throw new Error(`服务返回了非 JSON 内容（HTTP ${response.status}）`); }
  if (!response.ok) {
    if (response.status === 401 && !path.endsWith("/session")) { csrf = ""; showSession(false); }
    throw new Error(data.error || `请求未完成（HTTP ${response.status}）`);
  }
  return data;
}
const post = (path, body) => api(path, {method:"POST", body:JSON.stringify(body)});
function hasRun() { return Boolean(snapshot.run_id); }
function controls() {
  document.querySelectorAll("[data-run-action]").forEach((button) => { button.disabled = !hasRun() || busy || replaying; });
  element("new-run").disabled = busy || replaying;
  element("clear-scenario").disabled = busy || replaying;
  element("scenario-import").disabled = busy || replaying;
  element("scenario-assets").disabled = busy || replaying;
  element("logout").disabled = busy || replaying;
  element("sender").disabled = busy || replaying;
  element("conversation").disabled = busy || replaying;
  document.querySelectorAll("[data-sender]").forEach((button) => { button.disabled = busy || replaying; });
  element("stop-replay").hidden = !replaying;
  element("replay").disabled = !hasRun() || Boolean(snapshot.clock_frozen) || busy || replaying || !scenarioSteps.length || missingAssets().length > 0;
}
async function work(operation) {
  if (busy || replaying) return;
  busy = true; controls(); say("");
  try { await operation(); } catch (error) { say(error.message); } finally { busy = false; controls(); }
}
function showSession(loggedIn) { element("login-panel").hidden = loggedIn; element("workspace").hidden = !loggedIn; }
function pollingStatus(error = "") {
  element("poll-status").textContent = error ? `更新失败：${error}` : document.hidden ? "页面在后台，轮询暂停" : lastRefresh ? `${time(lastRefresh / 1000)} · 每 3 秒更新` : "等待连接";
}
async function refresh(force = false) {
  if (!csrf) return snapshot;
  if (refreshing) { await refreshing; if (!force) return snapshot; }
  const pending = (async () => {
    try { snapshot = await api("/api/sandbox/state"); lastRefresh = Date.now(); render(); pollingStatus(); return snapshot; }
    catch (error) { pollingStatus(error.message); throw error; }
  })();
  refreshing = pending;
  try { return await pending; } finally { if (refreshing === pending) refreshing = null; }
}
function render() {
  syncDraftRun();
  if (generatedProductLink && generatedProductLink.scope !== snapshot.scope) clearProductLink();
  const accelerated = records(snapshot.trace).some((item) => item.kind === "clock_advanced");
  const timeMode = snapshot.clock_frozen ? `frozen（clock_frozen=true，真实等待不会推进）${accelerated ? " · 历史已加速" : ""}` : accelerated ? "accelerated（clock_frozen=false，随真实时间推进，历史已加速）" : "real（clock_frozen=false，随真实时间推进）";
  element("run-state").textContent = hasRun() ? `运行 ${snapshot.run_id} · 范围 ${snapshot.scope || "—"} · 时间模式 ${timeMode}` : "尚未建立运行，请先展开下方入口建立新运行。";
  element("clock-warning").hidden = !snapshot.clock_frozen;
  element("message-timing").textContent = snapshot.clock_frozen ? "当前业务时钟已冻结。投递后需显式加速并唤醒，或建立新运行后观察真实 30 秒静默窗口。" : "先建立运行。同一商户的连续文字与商品链接按真实 30 秒静默窗口合批；显式加速会缩短业务等待。";
  element("scenario-timing").textContent = snapshot.clock_frozen ? "当前业务时钟已冻结，回放已暂停使用。请建立新运行后回放，避免把真实等待误当作业务时间推进。" : "回放逐条走消息入口，最后等待真实 30 秒静默后唤醒，再观察批次状态。";
  element("business-time").textContent = time(snapshot.business_time);
  element("real-time").textContent = time(snapshot.real_time);
  const business = snapshot.business || {}, fixture = snapshot.fixture || {};
  const modelCount = Array.isArray(snapshot.model_requests) ? snapshot.model_requests.length : Number(snapshot.model_requests?.total ?? snapshot.model_requests ?? 0);
  const metrics = [["持续求购", records(business.demands).filter((item) => item.state === "active").length], ["待人工处理", records(business.issues).filter((item) => item.state === "open").length], ["合成回复", records(fixture.inbox).length], ["累计模型预算已用", Number.isFinite(modelCount) ? modelCount : "见过程"]];
  element("metrics").replaceChildren(...metrics.map(([title, count]) => { const card = node("div", undefined, "metric"); card.append(node("span", title), node("strong", count)); return card; }));
  renderMessagePreview(); renderConversation(); renderInbox(); renderBusiness(); renderTrace(); controls();
}
function linkedText(tag, value, viewer) {
  const result = node(tag); result.append(SandboxProductLinks.text(value, snapshot.scope, viewer)); return result;
}
function renderMessagePreview() {
  const text = element("message-text").value;
  element("message-preview").hidden = !/https?:\/\//.test(text);
  element("message-preview").replaceChildren(SandboxProductLinks.text(text, snapshot.scope, element("sender").value));
}
function draftCoordinates() {
  return {run:snapshot.run_id || "", sender:element("sender").value, conversation:element("conversation").value};
}
function draftKey(context) { return JSON.stringify([context.run, context.sender, context.conversation]); }
function saveDraft() {
  if (draftContext) drafts.set(draftKey(draftContext), {text:element("message-text").value, eventId:element("event-id").value, attachments:[...attachments]});
}
function restoreDraft() {
  const draft = drafts.get(draftKey(draftContext));
  element("message-text").value = draft?.text || ""; element("event-id").value = draft?.eventId || "";
  attachments = [...(draft?.attachments || [])]; renderAttachments(); renderMessagePreview();
}
function syncDraftRun() {
  if (!draftContext) { draftContext = draftCoordinates(); return; }
  if (draftContext.run === (snapshot.run_id || "")) return;
  const initial = !draftContext.run;
  saveDraft(); draftContext = draftCoordinates();
  if (initial) saveDraft(); else restoreDraft();
}
function changeChatContext() {
  saveDraft();
  const sender = element("sender").value, privateChat = element("conversation").value.startsWith("DM/");
  element("private-option").value = `DM/${sender}`; element("private-option").textContent = `DM/${sender} · 私聊`;
  if (privateChat) element("conversation").value = `DM/${sender}`;
  draftContext = draftCoordinates(); restoreDraft(); renderConversation();
}
function merchantIdentity(identifier) { return snapshot.fixture?.identity?.[identifier] || (merchantIds.includes(identifier) ? identifier : String(identifier || "未识别商户")); }
function conversationOf(value) { return value.conversation_id || value.payload?.conversation_id || value.group_id || value.payload?.group_id || ""; }
function timestamp(value, fallback = 0) {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value) { const parsed = Date.parse(value); if (Number.isFinite(parsed)) return parsed / 1000; }
  return fallback;
}
function conversationTimeline(conversation) {
  const entries = new Map(), actions = new Map(records(snapshot.business?.actions).map((action) => [action.action_key, action]));
  for (const batch of records(snapshot.business?.batches)) {
    if (batch.type !== "wechat.message") continue;
    for (const [index, event] of records(batch.events).entries()) {
      if (event.direction === "out" || (conversationOf(event) || conversationOf(batch)) !== conversation) continue;
      const key = `in:${event.event_id || `${batch.id}:${index}`}`, prior = entries.get(key);
      if (prior && timestamp(prior.batch.updated_at) > timestamp(batch.updated_at)) continue;
      entries.set(key, {key, direction:"in", merchant:merchantIdentity(event.sender_id || batch.sender_id), conversation,
        at:timestamp(event.occurred_at, timestamp(batch.created_at)), text:event.content?.text || "", media:records(event.content?.media),
        state:batch.state, humanPaused:Boolean(batch.human_paused), batch, event});
    }
  }
  for (const [index, message] of records(snapshot.fixture?.inbox).entries()) {
    const payload = message.payload || message.message || message;
    if (conversationOf(message) !== conversation && conversationOf(payload) !== conversation) continue;
    const action = actions.get(message.action_key), key = `out:${message.action_key || index}`;
    entries.set(key, {key, direction:"out", merchant:merchantIdentity(payload.merchant_id || message.merchant_id || message.recipient), conversation,
      at:timestamp(message.at, timestamp(message.business_time, timestamp(message.created_at))), text:typeof payload === "string" ? payload : payload.text || payload.content?.text || message.text || "",
      followup:payload.followup === true, state:action?.state || message.receipt?.state || "unknown", message, action});
  }
  return [...entries.values()].sort((first, second) => first.at - second.at || (first.direction === second.direction ? first.key.localeCompare(second.key) : first.direction === "in" ? -1 : 1));
}
function resultButtons(card, text, viewer) {
  const identifiers = new Set(Array.from(String(text).matchAll(/https:\/\/sandbox\.invalid\/results\/([A-Za-z0-9_-]+)/g), (match) => match[1]));
  identifiers.forEach((identifier) => { const button = node("button", "查看当前结果", "secondary"); button.type = "button"; button.title = `以 ${viewer} 重新鉴权`; button.addEventListener("click", () => openResult(identifier, viewer)); card.append(button); });
}
function renderConversation() {
  const sender = element("sender").value, conversation = element("conversation").value, privateChat = conversation.startsWith("DM/");
  element("acting-merchant").textContent = `正在扮演 ${sender}`;
  element("composer-label").textContent = `以 ${sender} 发言 · 文字＋商品链接`;
  document.querySelectorAll("[data-sender]").forEach((button) => { const selected = button.dataset.sender === sender; button.classList.toggle("selected", selected); button.setAttribute("aria-pressed", String(selected)); });
  element("conversation-title").textContent = privateChat ? `${conversation} · 商户私聊` : `${conversation} · ${conversation === "G01" ? "测试群一" : "测试群二"}`;
  const groups = snapshot.fixture?.permissions?.[sender];
  element("identity-context").textContent = `${sender} 当前可进群：${Array.isArray(groups) ? groups.join("、") || "无" : "等待载入"}。切换身份不改变权限；买家、卖家只是预设，可继续发出不同类型的消息。`;
  element("conversation-context").textContent = privateChat ? `当前私聊属于 ${sender}；切换身份会切换到对应商户的私聊。` : `展示本群所有商户的入站和合成回复${Array.isArray(groups) && !groups.includes(conversation) ? `；${sender} 当前没有此群权限，发送前请切换到其可进的群，投递由后台核验。` : "，切换身份保留其他买卖家的上下文。"}`;
  const entries = conversationTimeline(conversation);
  element("conversation-count").textContent = `入站 ${entries.filter((entry) => entry.direction === "in").length} · 合成回复 ${entries.filter((entry) => entry.direction === "out").length}`;
  renderTimeline(entries, sender, conversation); renderConversationStatus(entries, conversation); renderConversationItems(conversation, sender);
}
function renderTimeline(entries, sender, conversation) {
  const target = element("chat-timeline"), context = JSON.stringify([snapshot.run_id || "", snapshot.scope || "", conversation]);
  const visible = entries.slice(-USER_CONFIG.maxVisibleRecords), signature = JSON.stringify([context, sender, visible]);
  if (signature === timelineSignature) return;
  const sameContext = timelineContext === context, previousTop = target.scrollTop;
  const atBottom = !sameContext || target.scrollHeight - target.clientHeight - previousTop <= 40;
  const anchor = sameContext && !atBottom ? [...target.children].find((child) => child.offsetTop + child.offsetHeight > previousTop) : null;
  const anchorKey = anchor?.dataset.messageKey, anchorOffset = anchor ? anchor.offsetTop - previousTop : 0;
  target.replaceChildren();
  if (!hasRun()) target.append(node("p", "尚无运行。请先建立独立运行，再选择身份发言。", "empty"));
  else if (!entries.length) target.append(node("p", "这个会话还没有消息。选择买家发一条求购，再切换卖家分享货源；已受理的消息会保存在当前运行中。", "empty"));
  else {
    if (entries.length > visible.length) target.append(node("p", `展示最近 ${visible.length} 条；更早消息保留在运行证据中。`, "muted"));
    for (const entry of visible) {
      const own = entry.direction === "in" && entry.merchant === sender;
      const card = node("article", undefined, `chat-entry ${entry.direction === "in" ? "incoming" : "outgoing"}${own ? " current-merchant" : ""}`);
      card.dataset.messageKey = entry.key;
      const heading = node("div", undefined, "chat-entry-heading"), direction = entry.direction === "in" ? "入站" : entry.followup ? "主动跟进 · 合成" : "AI / 系统回复 · 合成";
      heading.append(node("strong", entry.direction === "in" ? `${entry.merchant}${own ? " · 当前身份" : ""}` : `系统 → ${entry.merchant}`), node("span", direction, "chat-direction"));
      card.append(heading, node("p", `${entry.conversation} · ${time(entry.at)}`, "inbox-meta"), linkedText("p", entry.text || (entry.media?.length ? "图片消息（内容见原始记录）" : "无文字内容"), sender));
      if (entry.media?.length) card.append(node("p", `附 ${entry.media.length} 张图片 · 图片验收后置`, "muted"));
      const footer = node("div", undefined, "chat-entry-footer"); footer.append(stateTag(entry.state));
      if (entry.humanPaused) footer.append(stateTag("paused"));
      footer.append(detailButton(entry.direction === "in" ? {event:entry.event, batch:entry.batch} : {message:entry.message, action:entry.action}, entry.direction === "in" ? "原始入站与合批状态" : "合成回复与执行状态"));
      card.append(footer); resultButtons(card, entry.text, sender); target.append(card);
    }
  }
  timelineContext = context; timelineSignature = signature;
  if (atBottom) target.scrollTop = target.scrollHeight;
  else {
    const replacement = anchorKey ? [...target.children].find((child) => child.dataset.messageKey === anchorKey) : null;
    target.scrollTop = replacement ? replacement.offsetTop - anchorOffset : previousTop;
  }
  updateLatestButton();
}
function updateLatestButton() {
  const target = element("chat-timeline"); element("chat-latest").hidden = target.scrollHeight - target.clientHeight - target.scrollTop <= 40;
}
function renderConversationStatus(entries, conversation) {
  const batches = records(snapshot.business?.batches).filter((batch) => batch.type === "wechat.message" && conversationOf(batch) === conversation);
  const waiting = batches.filter((batch) => batch.state === "waiting" && !batch.human_paused), processing = batches.filter((batch) => batch.state === "processing");
  const held = batches.filter((batch) => batch.state === "blocked" || batch.human_paused);
  const applied = new Set(records(snapshot.fixture?.inbox).map((item) => item.action_key));
  const pending = records(snapshot.business?.actions).filter((action) => action.kind === "message" && conversationOf(action) === conversation && !applied.has(action.action_key) && ["queued", "executing", "submitted", "unknown", "blocked", "failed"].includes(action.state));
  const messages = [];
  if (!hasRun()) messages.push("请先建立运行，再发送模拟消息。");
  else if (waiting.length) {
    const remaining = Math.max(0, Math.ceil(Math.min(...waiting.map((batch) => Number(batch.quiet_at) || 0)) - Number(snapshot.business_time || 0)));
    messages.push(snapshot.clock_frozen ? `${waiting.length} 个批次等待合批；业务时钟已冻结，真实等待不会推进。` : remaining > 0 ? `${waiting.length} 个批次等待静默窗口，最早约 ${remaining} 秒后可处理；继续发言会刷新该商户的等待。` : `${waiting.length} 个批次已到静默时间，等待编排处理。`);
  }
  if (processing.length) messages.push(`${processing.length} 个批次处理中。`);
  if (held.length) messages.push(`${held.length} 个批次等待人工处理或已暂停，详见右侧待办与过程。`);
  if (pending.length) messages.push(`${pending.length} 条系统动作尚无合成收件记录（${[...new Set(pending.map((action) => labels[action.state] || action.state))].join("、")}），见过程核对。`);
  if (!messages.length) messages.push(entries.length ? "已展示后台当前记录。批次已处理不等于每项业务完成；合成回执不代表真人收到。" : "发言后通常等待真实 30 秒静默处理；服务端受理后才回显入站。");
  element("chat-status").textContent = messages.join(" ");
}
function renderConversationItems(conversation, sender) {
  const business = snapshot.business || {}, batches = new Map(records(business.batches).map((batch) => [batch.id, batch]));
  const related = (item) => conversationOf(item) === conversation || [item.batch_id, item.last_batch_id, ...records(item.source_batch_ids)].some((identifier) => typeof identifier === "string" && conversationOf(batches.get(identifier) || {}) === conversation);
  const demands = records(business.demands), publications = records(business.publications);
  const subjects = new Map([...demands, ...publications, ...records(business.batches), ...records(business.actions).map((action) => ({...action, id:action.action_key}))].map((item) => [item.id, item]));
  const member = (item) => merchantIdentity(item.merchant_id || item.buyer_id || item.seller_id || item.sender_id || (batches.get(item.batch_id) || {}).merchant_id || (batches.get(item.batch_id) || {}).sender_id);
  const belongs = (item) => related(item) || member(item) === sender;
  const groups = [
    ["消息批次 / 等待", "batch", records(business.batches).filter((item) => item.type === "wechat.message" && related(item) && (["waiting", "processing", "blocked"].includes(item.state) || item.human_paused))],
    ["待澄清", "clarification", records(business.clarifications).filter((item) => item.state === "waiting" && belongs(item))],
    ["持续求购", "demand", demands.filter(belongs)],
    ["卖家货源", "publication", publications.filter(belongs)],
    ["待人工处理", "issue", records(business.issues).filter((item) => item.state === "open" && (belongs(item) || belongs(subjects.get(item.subject_id) || {})))]
  ];
  const target = element("conversation-items"); target.replaceChildren();
  element("tracker-context").textContent = `${conversation} 的买卖双方事项，以及 ${sender} 的跨会话事项。高亮当前身份，保留其他商户和原始来源。`;
  if (!hasRun()) { target.append(node("p", "建立运行后，这里会跟踪当前会话的需求、货源和待办。", "empty")); return; }
  for (const [title, kind, items] of groups) {
    const section = node("section", undefined, "tracker-group"); section.append(node("h3", `${title} · ${items.length}`));
    if (!items.length) section.append(node("p", "暂无相关事项", "muted"));
    for (const item of items.slice(-USER_CONFIG.maxVisibleRecords).reverse()) {
      const subject = subjects.get(item.subject_id), owner = member(item) === "未识别商户" && subject ? member(subject) : member(item), card = node("article", undefined, `tracker-card${owner === sender ? " current-merchant" : ""}`);
      const heading = node("div", undefined, "tracker-card-heading"); heading.append(node("strong", `${owner}${owner === sender ? " · 当前身份" : ""}`), kind === "clarification" ? node("span", "等待补充", "tag attention") : stateTag(item.state)); card.append(heading);
      if (item.human_paused) card.append(stateTag("paused"));
      const origin = item.conversation_id || item.payload?.conversation_id
        || [item.batch_id, item.last_batch_id, ...records(item.source_batch_ids)].map((identifier) => { const batch = batches.get(identifier); return batch?.conversation_id || batch?.payload?.conversation_id; }).find(Boolean)
        || subject?.conversation_id || subject?.payload?.conversation_id || item.group_id || item.payload?.group_id || "";
      card.append(node("p", `${origin ? `来源 ${origin}` : "来源见详情"}${!related(item) ? " · 当前身份跨会话事项" : ""}`, "tracker-origin"));
      card.append(node("p", summary(item), "tracker-summary"), node("code", `${kind === "issue" ? "待办 ID" : kind === "batch" ? "批次 ID" : kind === "clarification" ? "澄清 ID" : "主体 ID"} ${item.id}`, "tracker-id"));
      if (item.pause_reason) card.append(node("p", `暂停原因：${item.pause_reason}`, "muted"));
      if (kind === "issue") card.append(node("p", `关联 ${item.kind || "事项"} · ${item.subject_id || "—"}`, "muted"));
      else if (kind === "batch") card.append(node("p", `${records(item.events).length} 条入站${item.state === "waiting" ? ` · 静默截止 ${time(item.quiet_at)}` : ""}`, "muted"));
      else if (kind === "clarification") card.append(node("p", `关联批次 ${item.batch_id || "—"}`, "muted"));
      else {
        const quantity = item.quantity == null ? "数量未知" : `目标 ${item.quantity} · 已完成 ${item.completed_quantity ?? 0}`;
        const matches = kind === "demand" ? item.last_snapshot_at == null ? "尚未取得匹配快照" : `最近匹配 ${item.match_count ?? Object.keys(item.current_matches || {}).length} 份库存 · ${item.quantity_reliable && item.match_quantity != null ? `可售 ${item.match_quantity} 件` : "可售数量待核实"}` : `已关联 ${records(item.product_ids).length} 件商品`;
        card.append(node("p", kind === "demand" ? `${quantity} · 条件 v${item.condition_version ?? "—"}` : `${item.quantity == null ? "发布数量未知" : `发布数量 ${item.quantity}`} · 关联 v${item.association_version ?? 1}`, "muted"), node("p", matches, "tracker-match"));
        if (kind === "demand" && item.last_snapshot_at != null) card.append(node("p", `匹配快照 ${time(item.last_snapshot_at)}`, "muted"));
      }
      const actions = node("div", undefined, "button-row"); actions.append(detailButton(item, `${title}详情`));
      if (kind === "demand" && item.result_id) { const button = node("button", "查看匹配", "secondary"); button.type = "button"; button.title = `以 ${sender} 重新鉴权`; button.addEventListener("click", () => openResult(item.result_id, sender)); actions.append(button); }
      card.append(actions); section.append(card);
    }
    target.append(section);
  }
}
function renderInbox() {
  const viewer = element("inbox-viewer").value;
  const messages = records(snapshot.fixture?.inbox).filter((item) => !viewer || [item.merchant_id, item.recipient, item.target, item.payload?.merchant_id].includes(viewer));
  const target = element("inbox"); target.replaceChildren();
  if (!messages.length) { target.append(node("p", "尚无合成回复。请查看消息批次、等待状态或异常记录。", "empty")); return; }
  messages.slice(-USER_CONFIG.maxVisibleRecords).reverse().forEach((item) => {
    const payload = item.payload || item.message || item;
    const text = typeof payload === "string" ? payload : payload.text || payload.content?.text || item.text || "见合成消息记录";
    const card = node("article", undefined, "inbox-card");
    card.append(node("div", `${item.merchant_id || payload.merchant_id || item.recipient || "测试收件人"} · ${item.conversation_id || payload.conversation_id || "—"} · ${time(item.business_time ?? item.created_at ?? item.at)}`, "inbox-meta"), linkedText("p", text, viewer || item.merchant_id || payload.merchant_id || "M01"));
    resultButtons(card, text, viewer || item.merchant_id || payload.merchant_id || "M01");
    card.append(detailButton(item, "合成回复与回执")); target.append(card);
  });
}
function summary(item) {
  return item.summary || item.reason || item.question || item.text || Object.entries(item.filters || {}).map(([key, value]) => `${key}: ${value}`).join(" / ") || item.kind || item.type || item.id || item.action_key || "记录";
}
function renderBusiness() {
  const kind = element("business-kind").value;
  table(element("business-records"), ["事项 / 条件", "商户 / 会话", "状态", "数量 / 版本", "记录"], records(snapshot.business?.[kind]).slice(-USER_CONFIG.maxVisibleRecords).reverse().map((item) => [summary(item), `${item.merchant_id || item.seller_id || "—"} / ${item.conversation_id || item.group_id || "—"}`, stateTag(item.human_paused ? "paused" : item.state), `${item.quantity == null ? "数量未指定" : `目标 ${item.quantity} · 已完成 ${item.completed_quantity || 0}`}${item.condition_version ? ` · 条件 v${item.condition_version}` : ""}${item._version ? ` · 记录 v${item._version}` : ""}`, detailButton(item)]));
}
function renderTrace() {
  const filter = element("trace-filter").value.trim().toLowerCase();
  const values = records(snapshot.trace).filter((item) => !filter || JSON.stringify(item).toLowerCase().includes(filter)).slice(-USER_CONFIG.maxVisibleRecords).reverse();
  table(element("trace-records"), ["时间", "类别", "关联 / 摘要", "记录"], values.map((item) => [time(item.real_time ?? item.created_at ?? item.at), item.kind || item.name || "—", typeof item.summary === "string" ? item.summary : item.tool || item.name || item.event_id || item.batch_id || item.run_id || item.action_key || "查看完整记录", detailButton(item, "过程证据")]));
  element("model-requests").textContent = pretty({cumulative_requests:snapshot.model_requests || 0, request_budget:snapshot.model_request_budget, current_run_requests:records(snapshot.trace).filter((item) => item.kind === "model_request")});
  element("operation-records").textContent = pretty({operations:snapshot.fixture?.operations || [], receipts:snapshot.fixture?.receipts || []});
}
function loadCatalog() {
  const fixture = snapshot.fixture || {}, value = {products:fixture.products || [], replace:true};
  for (const key of ["permissions", "private_channels", "quantity_reliable", "faults"]) if (fixture[key] !== undefined) value[key] = fixture[key];
  element("catalog-json").value = pretty(value);
  element("catalog-status").textContent = `已载入当前快照 · 目录版本 ${fixture.catalog_version ?? "—"}`;
}
function clearProductLink() {
  generatedProductLink = null; element("product-link-value").value = "";
  element("product-link-result").hidden = true; element("product-link-open").removeAttribute("href");
  element("product-link-status").textContent = "运行已变化，请为当前货盘重新生成链接。";
}
function currentProductLink() {
  if (!generatedProductLink || generatedProductLink.scope !== snapshot.scope) throw new Error("请先为当前运行生成商品链接。");
  return generatedProductLink.reference;
}
function catalogPayload() {
  let value;
  try { value = JSON.parse(element("catalog-json").value); } catch { throw new Error("货盘 JSON 无法解析，请检查括号、引号和逗号。"); }
  if (Array.isArray(value)) return {products:value, replace:true};
  if (!value || typeof value !== "object") throw new Error("货盘须为商品数组或 JSON 对象。");
  const allowed = ["products", "replace", "permissions", "private_channels", "quantity_reliable", "faults"];
  if (Object.keys(value).some((key) => !allowed.includes(key))) throw new Error("货盘含不支持的字段；请只填写页面列出的后台数据字段。");
  return value;
}
function descriptor(value) {
  const result = value.descriptor || value.media || value;
  const media = Array.isArray(result) ? result[0] : result;
  if (!media || typeof media !== "object" || Array.isArray(media)) throw new Error("后台未返回有效图片描述符。");
  return media;
}
async function fixtureMedia(name) { return descriptor(await post("/api/sandbox/media", {fixture:name})); }
async function uploadMedia(file) { const form = new FormData(); form.append("file", file, file.name); return descriptor(await api("/api/sandbox/media-upload", {method:"POST", body:form})); }
async function assetFile(file, uploaded) {
  let sha256;
  if (globalThis.crypto?.subtle) {
    const digest = await globalThis.crypto.subtle.digest("SHA-256", await file.arrayBuffer());
    sha256 = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
  } else {
    if (!hasRun()) throw new Error("请先建立运行，再补齐图片以核验摘要。");
    const media = uploaded || await uploadMedia(file);
    if (!/^sha256:[a-f0-9]{64}$/.test(media.reference || "")) throw new Error("后台未返回可核验的图片摘要。");
    sha256 = media.reference.slice(7);
  }
  const identifier = `sha256:${sha256}`;
  assets.set(identifier, {id:identifier, name:file.name, size:file.size, type:file.type, sha256, file});
  return identifier;
}
function renderAttachments() {
  element("attachments").replaceChildren(...attachments.map((item, index) => { const row = node("li"), remove = node("button", "移除", "secondary"); remove.type = "button"; remove.addEventListener("click", () => { attachments.splice(index, 1); renderAttachments(); }); row.append(node("span", item.label), remove); return row; }));
}
function cleanMessage(value) {
  if (!merchantIds.includes(value.sender) && value.sender !== "unknown_sender") throw new Error("场景中的发言人须为 M01–M05 或 unknown_sender。");
  if (!["G01", "G02", ...merchantIds.map((identifier) => `DM/${identifier}`)].includes(value.conversation)) throw new Error("场景中的会话须为 G01、G02 或 DM/M01–DM/M05。");
  if (typeof value.text !== "string" || value.text.length > 12000) throw new Error("场景消息文本须为不超过 12000 字的字符串。");
  const output = {sender:value.sender, conversation:value.conversation, text:value.text};
  if (value.event_id !== undefined) { if (typeof value.event_id !== "string" || !value.event_id || value.event_id.length > 200) throw new Error("场景 event_id 无效。"); output.event_id = value.event_id; }
  return output;
}
function recordInput(message, media, sentAt) {
  if (!element("record-inputs").checked) return;
  if (captureEpoch === null) captureEpoch = sentAt - (scenarioSteps.at(-1)?.offset_seconds || 0) * 1000;
  scenarioSteps.push({...message, offset_seconds:Math.round((sentAt - captureEpoch) / 100) / 10, media:media.map((item) => ({...item.source}))});
  renderScenario();
}
function missingAssets() { return [...new Set(scenarioSteps.flatMap((step) => step.media.filter((media) => media.asset && !assets.get(media.asset)?.file).map((media) => media.asset)))]; }
function renderScenario() {
  const missing = missingAssets();
  element("asset-status").textContent = missing.length ? `待补齐 ${missing.length} 张原图：${missing.map((identifier) => assets.get(identifier)?.name || identifier).join("、")}` : "内置图将在当前运行重新生成；已补齐的原图将在回放时重新上传。";
  table(element("scenario-steps"), ["顺序 / 相对时间", "商户 / 会话", "原话", "图片"], scenarioSteps.map((step, index) => [`${index + 1} · +${step.offset_seconds} 秒`, `${step.sender} / ${step.conversation}`, linkedText("span", step.text || "仅图片", step.sender), step.media.map((media) => media.fixture ? fixtureNames[media.fixture] : assets.get(media.asset)?.name || media.asset).join("、") || "—"]));
  controls();
}
function scenarioDocument() {
  const used = new Set(scenarioSteps.flatMap((step) => step.media.map((media) => media.asset).filter(Boolean)));
  return {format:"trade-sandbox-inputs/v1", title:element("scenario-title").value.trim() || "我的对话场景", assets:[...used].map((identifier) => { const asset = assets.get(identifier); return {id:identifier, name:asset.name, size:asset.size, type:asset.type, sha256:asset.sha256}; }), steps:scenarioSteps.map((step) => ({...step, media:step.media.map((media) => ({...media}))}))};
}
function parseScenario(value) {
  if (!value || value.format !== "trade-sandbox-inputs/v1" || !Array.isArray(value.steps) || !value.steps.length || value.steps.length > USER_CONFIG.maxScenarioSteps) throw new Error("请选择输入场景 JSON（trade-sandbox-inputs/v1，1–500 步）。");
  if (Object.keys(value).some((key) => !["format", "title", "assets", "steps"].includes(key))) throw new Error("输入场景含额外字段。预期答案与验收规则请单独保存。");
  const imported = new Map();
  for (const asset of value.assets || []) {
    if (!asset || typeof asset.name !== "string" || !/^[a-f0-9]{64}$/.test(asset.sha256 || "") || asset.id !== `sha256:${asset.sha256}` || !Number.isSafeInteger(asset.size) || asset.size < 1) throw new Error("场景图片清单无效。");
    imported.set(asset.id, {...asset, file:assets.get(asset.id)?.file});
  }
  let previous = 0;
  const steps = value.steps.map((step) => {
    if (!step || Object.keys(step).some((key) => !["offset_seconds", "sender", "conversation", "text", "media", "event_id"].includes(key))) throw new Error("场景步骤含不支持的字段；预期答案不会导入。");
    if (typeof step.offset_seconds !== "number" || !Number.isFinite(step.offset_seconds) || step.offset_seconds < previous || step.offset_seconds > 604800) throw new Error("相对时间须递增或相同，范围为 0–604800 秒。");
    previous = step.offset_seconds;
    if (!Array.isArray(step.media)) throw new Error("每步须有 media 数组；没有图片请填 []。");
    const media = step.media.map((item) => { if (item && Object.keys(item).length === 1 && Object.hasOwn(fixtureNames, item.fixture)) return {fixture:item.fixture}; if (item && Object.keys(item).length === 1 && imported.has(item.asset)) return {asset:item.asset}; throw new Error("场景图片须引用内置 fixture 或清单中的 asset。"); });
    const message = cleanMessage(step);
    if (!message.text.trim() && !media.length) throw new Error("场景不能包含既无文字也无图片的消息。");
    return {...message, offset_seconds:step.offset_seconds, media};
  });
  return {steps, imported, title:typeof value.title === "string" ? value.title.slice(0, 120) : "导入的对话场景"};
}
function download(value, filename) {
  const url = URL.createObjectURL(new Blob([pretty(value)], {type:"application/json;charset=utf-8"}));
  const anchor = node("a"); anchor.href = url; anchor.download = filename.replace(/[^A-Za-z0-9_\u4e00-\u9fff.-]/g, "_"); document.body.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function wakeup() { const result = await post("/api/sandbox/wakeup", {}); await refresh(true); return result; }
async function advance(seconds) {
  if (!Number.isSafeInteger(seconds) || seconds < 1 || seconds > USER_CONFIG.maxAdvanceSeconds) throw new Error(`推进秒数须为 1–${USER_CONFIG.maxAdvanceSeconds} 的整数。`);
  await post("/api/sandbox/clock", {advance:seconds}); await wakeup(); say(`业务时间已加速 ${seconds} 秒（accelerated），已提交 Hub 手工测试唤醒。此运行不能用来证明真实静默窗口；业务结果请看事项与回执。`);
}
function checkReplay() {
  if (replayStopped) throw new Error("已停止后续投递；已受理的消息和调度继续保留在当前运行中。");
  if (snapshot.clock_frozen) throw new Error("业务时钟已冻结，真实等待不会推进合批。请建立新运行后回放。");
}
async function waitUntil(deadline, label) {
  while (Date.now() < deadline) { checkReplay(); element("replay-status").textContent = `${label} · 剩余 ${Math.ceil((deadline - Date.now()) / 1000)} 秒${document.hidden ? "（页面在后台，计时可能延后）" : ""}`; await new Promise((resolve) => setTimeout(resolve, Math.min(500, Math.max(1, deadline - Date.now())))); }
  checkReplay();
}
async function checkpoint() {
  const deadline = Date.now() + USER_CONFIG.checkpointTimeoutSeconds * 1000;
  while (Date.now() < deadline) {
    checkReplay(); await refresh();
    const batches = records(snapshot.business?.batches), selected = [...replayBatchIds].map((identifier) => batches.find((batch) => batch.id === identifier));
    if (selected.length && selected.every((batch) => batch && ["processed", "blocked"].includes(batch.state))) {
      const blocked = selected.filter((batch) => batch.state === "blocked").length;
      return blocked ? `回放投递结束，${blocked} 个批次等待处理。请查看异常并验收各项业务结果。` : "回放投递结束，关联批次已处理。请核对事项、合成回复和硬边界；这不是验收通过判定。";
    }
    if (!replayBatchIds.size) return "回放投递结束；入口未返回可关联的批次编号，请在过程页核对。";
    await waitUntil(Math.min(deadline, Date.now() + USER_CONFIG.pollIntervalMs), "等待关联批次处理结果");
  }
  return "观察窗口已结束，仍有批次未确认处理。证据已保留，请查看等待、编排和异常状态。";
}
async function replay() {
  if (busy || replaying || !hasRun() || !scenarioSteps.length) return;
  if (snapshot.clock_frozen) { say("当前业务时钟已冻结，请建立新运行后回放。"); return; }
  if (missingAssets().length) { say("请先补齐场景原图。"); return; }
  replaying = true; replayStopped = false; replayBatchIds = new Set(); controls(); say("");
  const steps = scenarioSteps.map((step) => ({...step, media:step.media.map((media) => ({...media}))})), started = Date.now();
  let lastSent = started;
  try {
    for (const [index, step] of steps.entries()) {
      await waitUntil(started + step.offset_seconds * 1000, `等待第 ${index + 1}/${steps.length} 条消息`);
      const media = [];
      for (const item of step.media) { checkReplay(); media.push(item.fixture ? await fixtureMedia(item.fixture) : await uploadMedia(assets.get(item.asset).file)); }
      checkReplay(); element("replay-status").textContent = `投递第 ${index + 1}/${steps.length} 条 · ${step.sender} / ${step.conversation}`;
      const result = await post("/api/sandbox/messages", {...cleanMessage(step), media});
      lastSent = Date.now(); const batch = result.batch_id || result.result?.batch_id; if (batch) replayBatchIds.add(batch);
      await refresh();
    }
    await waitUntil(lastSent + (USER_CONFIG.quietSeconds + 1) * 1000, "已投递全部消息，等待真实 30 秒静默检查点");
    await wakeup(); element("replay-status").textContent = await checkpoint();
  } catch (error) { element("replay-status").textContent = `回放中止：${error.message}`; say(error.message); }
  finally { replaying = false; controls(); refresh().catch((error) => say(error.message)); }
}
async function queryResult() {
  element("result-data").textContent = ""; element("result-status").textContent = "正在按当前商户权限查询当前货盘……";
  try { const data = await api(`/api/sandbox/results/${encodeURIComponent(selectedResult)}?viewer=${encodeURIComponent(element("result-viewer").value)}`); element("result-data").textContent = pretty(data); element("result-status").textContent = "实际鉴权查询结果如下；请按当前版本与可见商品核对。"; }
  catch (error) { element("result-status").textContent = error.message; }
}
function openResult(identifier, viewer) {
  selectedResult = identifier; element("result-viewer").value = merchantIds.includes(viewer) ? viewer : "M01";
  element("result-dialog").showModal(); queryResult();
}

element("login-form").addEventListener("submit", async (event) => {
  event.preventDefault(); const button = event.submitter; button.disabled = true; say("");
  try { const result = await post("/api/session", {username:element("username").value, password:element("password").value}); csrf = result.csrf; showSession(true); await refresh(); if (hasRun()) loadCatalog(); }
  catch (error) { say(error.message); }
  finally { element("password").value = ""; button.disabled = false; }
});
element("logout").addEventListener("click", () => work(async () => { await api("/api/session", {method:"DELETE"}); csrf = ""; snapshot = {}; replayStopped = true; showSession(false); }));
element("refresh").addEventListener("click", () => refresh().then(() => say("已刷新后台实际状态。")).catch((error) => say(error.message)));
element("run-id").addEventListener("invalid", (event) => { event.preventDefault(); say("运行技术ID可留空自动生成；填写时须为1–90位ASCII字母、数字、下划线、短横线或点，并以字母或数字开头。"); });
element("reset-form").addEventListener("submit", (event) => { event.preventDefault(); work(async () => {
  const payload = {}, identifier = element("run-id").value.trim(), initial = element("initial-time").value;
  if (identifier && (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,89}$/.test(identifier) || identifier.endsWith(".") || /^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$/i.test(identifier.split(".")[0]))) throw new Error("运行技术ID须为1–90位ASCII安全字符，以字母或数字开头，不能以点结尾或使用Windows保留名称；也可留空自动生成。");
  if (identifier) payload.run_id = identifier;
  if (initial) { const timestamp = Date.parse(initial + "+08:00"); if (!Number.isFinite(timestamp)) throw new Error("起始业务时间无效。"); payload.business_time = timestamp / 1000; }
  await post("/api/sandbox/reset", payload); await refresh(true); loadCatalog(); say("已建立独立运行，旧证据保留。当前页的场景输入仍保留；含商品链接的输入须先替换为当前运行的新链接，再回放或重新记录。");
}); });
document.querySelectorAll("[data-panel]").forEach((button) => button.addEventListener("click", () => { document.querySelectorAll("[data-panel]").forEach((item) => { item.classList.toggle("selected", item === button); item.setAttribute("aria-selected", String(item === button)); }); document.querySelectorAll(".content-panel").forEach((panel) => { panel.hidden = panel.id !== `panel-${button.dataset.panel}`; }); }));
element("sender").addEventListener("change", changeChatContext);
element("conversation").addEventListener("change", changeChatContext);
document.querySelectorAll("[data-sender]").forEach((button) => button.addEventListener("click", () => { if (busy || replaying || element("sender").value === button.dataset.sender) return; element("sender").value = button.dataset.sender; changeChatContext(); }));
element("chat-timeline").addEventListener("scroll", updateLatestButton);
element("chat-latest").addEventListener("click", () => { const target = element("chat-timeline"); target.scrollTop = target.scrollHeight; updateLatestButton(); });
element("show-process").addEventListener("click", () => document.querySelector('[data-panel="process"]').click());
element("message-text").addEventListener("input", renderMessagePreview);
element("add-fixture").addEventListener("click", () => work(async () => { const name = element("media-fixture").value; attachments.push({source:{fixture:name}, descriptor:await fixtureMedia(name), label:fixtureNames[name]}); renderAttachments(); }));
element("media-upload").addEventListener("change", (event) => { const files = [...event.target.files]; work(async () => { for (const file of files) { const media = await uploadMedia(file), identifier = await assetFile(file, media); attachments.push({source:{asset:identifier}, descriptor:media, label:file.name}); renderAttachments(); renderScenario(); } }); event.target.value = ""; });
element("message-form").addEventListener("submit", (event) => { event.preventDefault(); work(async () => {
  if (!hasRun()) throw new Error("请先建立新运行。");
  const message = {sender:element("sender").value, conversation:element("conversation").value, text:element("message-text").value}, identifier = element("event-id").value.trim(); if (identifier) message.event_id = identifier;
  if (!message.text.trim() && !attachments.length) throw new Error("请填写消息或添加图片。");
  const sentAt = Date.now(), media = [...attachments], result = await post("/api/sandbox/messages", {...message, media:media.map((item) => item.descriptor)});
  recordInput(message, media, sentAt); attachments = attachments.filter((item) => !media.includes(item)); renderAttachments();
  if (element("message-text").value === message.text) element("message-text").value = "";
  if (element("event-id").value.trim() === identifier) element("event-id").value = "";
  saveDraft(); renderMessagePreview();
  element("send-status").textContent = `消息已受理${result.event_id ? ` · ${result.event_id}` : ""}${result.batch_id ? ` · 批次 ${result.batch_id}` : ""}。${snapshot.clock_frozen ? "业务时钟已冻结，需显式加速并唤醒；真实等待不会推进合批。" : "继续等待真实静默窗口和编排处理。"}`;
  await refresh(true);
}); });
element("inbox-viewer").addEventListener("change", renderInbox);
element("business-kind").addEventListener("change", renderBusiness);
element("trace-filter").addEventListener("input", renderTrace);
element("load-catalog").addEventListener("click", () => work(async () => { await refresh(true); loadCatalog(); }));
element("catalog-form").addEventListener("submit", (event) => { event.preventDefault(); work(async () => { await post("/api/sandbox/catalog", catalogPayload()); await refresh(true); element("catalog-status").textContent = `变更已受理 · 当前目录版本 ${snapshot.fixture?.catalog_version ?? "—"}。请观察后续匹配与调度。`; }); });
element("product-link-form").addEventListener("submit", (event) => { event.preventDefault(); work(async () => {
  clearProductLink(); const identifiers = element("product-link-ids").value.split(",").map((identifier) => identifier.trim()), viewer = element("product-link-viewer").value;
  const data = await api(`/api/sandbox/product-links?product_ids=${encodeURIComponent(identifiers.join(","))}&viewer=${encodeURIComponent(viewer)}`);
  const target = SandboxProductLinks.href(data.reference, snapshot.scope, viewer);
  if (!target || data.scope !== snapshot.scope || data.permission_checked !== true || data.synthetic !== true) throw new Error("返回链接未通过当前运行与权限核对，请刷新后重试。");
  generatedProductLink = data; element("product-link-value").value = data.reference; element("product-link-open").href = target;
  element("product-link-result").hidden = false; element("product-link-status").textContent = `已为 ${viewer} 核对 ${data.product_ids.length} 个合成商品。链接仅属于当前运行，尚未投递消息。`;
}); });
element("copy-product-link").addEventListener("click", () => work(async () => {
  const reference = currentProductLink();
  if (navigator.clipboard?.writeText) { try { await navigator.clipboard.writeText(reference); say("已复制当前运行的测试商品链接。"); return; } catch {} }
  element("product-link-value").focus(); element("product-link-value").select(); say("浏览器未提供剪贴板权限，链接已选中，可手动复制。");
}));
element("fill-product-link").addEventListener("click", () => work(async () => {
  const reference = currentProductLink(), input = element("message-text");
  if (input.value.length + reference.length + 1 > input.maxLength) throw new Error("消息长度不足以加入此链接，请先缩短文字。");
  input.value += (input.value && !/\s$/.test(input.value) ? "\n" : "") + reference;
  renderMessagePreview(); document.querySelector('[data-panel="conversation"]').click(); input.focus(); say("测试商品链接已填入消息，请核对发言商户、会话和描述后投递。尚未发送。");
}));
document.querySelectorAll("[data-advance]").forEach((button) => button.addEventListener("click", () => work(() => advance(Number(button.dataset.advance)))));
element("clock-form").addEventListener("submit", (event) => { event.preventDefault(); work(() => advance(Number(element("advance-seconds").value))); });
element("wakeup").addEventListener("click", () => work(async () => { await wakeup(); say("已提交 Hub 手工测试唤醒；继续核对业务状态与合成回执。"); }));
element("save-scenario").addEventListener("click", () => { if (!scenarioSteps.length) { say("当前没有输入记录。投递消息时勾选记录，或先导入场景。"); return; } download(scenarioDocument(), `${element("scenario-title").value || "scenario"}.json`); });
element("clear-scenario").addEventListener("click", () => { scenarioSteps = []; captureEpoch = null; renderScenario(); element("replay-status").textContent = "已清空本页场景输入，服务端运行证据保留。"; });
element("scenario-import").addEventListener("change", (event) => { const file = event.target.files[0]; work(async () => { if (!file) return; if (file.size > USER_CONFIG.maxScenarioBytes) throw new Error("输入场景 JSON 请控制在 2MB 以内，原图另行补齐。"); let value; try { value = JSON.parse(await file.text()); } catch { throw new Error("输入场景 JSON 无法解析。"); } const imported = parseScenario(value); imported.imported.forEach((asset, identifier) => assets.set(identifier, asset)); scenarioSteps = imported.steps; captureEpoch = null; element("scenario-title").value = imported.title; renderScenario(); element("replay-status").textContent = `已导入 ${scenarioSteps.length} 条输入，尚未执行。请先建立并核对目标运行。`; }); event.target.value = ""; });
element("scenario-assets").addEventListener("change", (event) => { const files = [...event.target.files]; work(async () => { for (const file of files) await assetFile(file); renderScenario(); }); event.target.value = ""; });
element("replay").addEventListener("click", replay);
element("stop-replay").addEventListener("click", () => { replayStopped = true; element("replay-status").textContent = "正在停止后续投递；已提交的请求继续以后台实际状态为准。"; });
element("download-evidence").addEventListener("click", () => work(async () => { download(await api("/api/sandbox/evidence"), `${snapshot.run_id || "sandbox"}-evidence.json`); say("已下载当前运行证据；文件不代表自动验收通过。"); }));
element("close-record").addEventListener("click", () => element("record-dialog").close());
element("close-result").addEventListener("click", () => element("result-dialog").close());
element("result-form").addEventListener("submit", (event) => { event.preventDefault(); queryResult(); });
document.addEventListener("visibilitychange", () => { pollingStatus(); if (!document.hidden && csrf) refresh().catch(() => {}); });
setInterval(() => { if (csrf && !document.hidden) refresh().catch(() => {}); }, USER_CONFIG.pollIntervalMs);
renderScenario();
api("/api/session").then(async (identity) => { if (identity.authenticated) { csrf = identity.csrf; showSession(true); await refresh(); if (hasRun()) loadCatalog(); } }).catch((error) => say(error.message));
