import {environmentFor} from "./environment.js";

const POLICY_FIELDS = {
  automation_enabled: "规则内自动执行",
  batch_seconds: "消息合批间隔",
  aggregate_seconds: "跟进间隔",
  followup_daily_limit: "单事项每日跟进上限",
  followup_start_hour: "允许发送的开始时间",
  followup_end_hour: "允许发送的结束时间",
  unanswered_limit: "连续无回应上限",
};

const WECOM_REPLY_PATH = "/api/settings/wecom-reply-templates";
const WECOM_REPLY_FIELDS = {matched: "有匹配", empty: "已核实无匹配", new_seller: "新卖家"};
const WECOM_REPLY_LIMIT = 500;
const WECOM_REPLY_RESULTS = ["{group_result}", "{other_result}"];
const REPLY_CONFIGURATION_PATH = "/api/workbench/wecom-reply-configuration";
const REPLY_CONFIGURATION_FIELDS = {quote_enabled: "引用开关", mention_enabled: "艾特开关", quote_text: "引用正文", mention_text: "艾特正文"};
const REPLY_VARIABLE_MODES = [{value: "inherit", label: "沿用全局"}, {value: "override", label: "本群单独设置"}];
const GROUP_SEND_PATH = "/api/workbench/group-sends";
const GROUP_SEND_ADDRESS = ["scope", "account_id", "binding_id", "group_id"];
const GROUP_SEND_KINDS = {group_notice: "群通知（不 @）", targeted_group_message: "定向群消息（原生 @ 一名商户）"};
const GROUP_SEND_STATES = {submitted: "已提交 · 未核实送达", failed: "失败 · 替身拒收", pending_review: "待核实"};
const PATROL_MEMBERS_PATH = "/api/workbench/wecom-patrol-members";
const GROUP_WHITELIST_PATH = "/api/workbench/wecom-group-whitelist";
const GLOBAL_EMPLOYEES_PATH = "/api/workbench/wecom-global-employees";
const GROUP_WHITELIST_LABELS = {off: "不参与", test: "测试群", production: "正式群"};
const GROUP_WHITELIST_MODES = {test: "测试模式", production: "正式模式"};
const GROUP_WHITELIST_HELP = "新群默认只收件。成交播报和求购自动回复分别授权，关闭收件会暂停两项。仅商户主动 @小助手 才自动回复求购。重新开启不补发历史消息。";
const WECOM_RULE_PATH = "/api/workbench/wecom-group-rules";
const SALE_PATH = "/api/workbench/sale-announcements";
const SALE_TYPES = {normal: "普通成交", fast: "快速成交", purchase: "引导求购", restock: "引导补货"};
const SALE_RECEIPTS = {
  attempt_not_reconciled: "引用结果待核实", offline_receipt_verified: "离线通道回执已核实",
  offline_receipt_unverified: "离线通道回执待核实", offline_channel_unavailable: "引用通道未接入",
  weiling_submitted: "企微已接受引用", weiling_unknown: "企微回执待核实", weiling_failed: "企微提交失败",
  native_action_unverified: "原生引用内容待核实", native_capability_unverified: "引用能力待核实",
  current_member_unverified: "在群身份待核实", preflight_evidence_unavailable: "提交前复核依据不足",
  wecom_recovery_no_send: "历史恢复消息", native_source_not_authorized: "原帖来源授权已失效",
};
const SALE_LIMITS = {
  tracking_hours: "成交跟踪期（小时）", freshness_minutes: "付款后播报有效期（分钟）",
  group_interval_minutes: "本群最短间隔（分钟）", seller_interval_minutes: "同卖家最短间隔（分钟）",
  hourly_limit: "每小时上限（条）", daily_limit: "每日上限（条）", fast_minutes: "“秒出”时间上限（1–10 分钟）",
};
const ALLIANCE_ONSALE_PATH = "/api/workbench/alliance-onsale";
const GROUP_INVITE_SYNC_PATH = "/api/workbench/group-invite-sync";
const GROUP_INVITE_SYNC_ACCOUNT_FIELDS = {name: "名称", base_url: "WeLing 地址", client_id: "client_id（兜底）", binding_user_id: "绑定 user_id"};
const GROUP_INVITE_PATH = "/api/workbench/group-invite";
const GROUP_INVITE_FIELDS = {interval_minutes: "拉人间隔", run_limit: "单次上限", daily_limit: "每日上限"};
const WECOM_RULE_LABELS = {purchase_lookup: "求购等待与查货", purchase_followup: "同日到货推送与跨日跟进建议（离线）", new_seller: "新卖家首台未成交提醒（离线）"};
const ALLIANCE_CHECK_LABELS = {matched: "有匹配", empty: "无匹配", partial: "货源待核实", unavailable: "回查不可用",
  pending_refresh: "等待货盘刷新", declined: "暂无合适推荐", clarify: "求购条件待补充", guide: "非求购引导"};
const WECOM_RULE_FIELDS = {purchase_wait_minutes: "求购等待（分钟）", followup_hours: "跟进建议时限（小时）",
  new_seller_gap_days: "新卖家间隔（自然日）", new_seller_last_day: "新卖家最晚日（含）",
  work_start: "北京时间开始（HH:MM）", work_end: "北京时间结束（HH:MM）"};
const WECOM_RULE_STATES = {waiting: "等待中", skipped: "有效引用回复，跳过", matched: "有匹配", empty: "已核实无匹配", unknown: "未知 / 待核实"};
const PRODUCT_STATES = {available: "在售", sold: "已售完", unlisted: "未上架"};
const ROLE_LABELS = {admin: "管理员", operator: "运营人员", reply_admin: "文案配置员", buyer: "买家", seller: "卖家", both: "买卖双方"};
const SCENE_ORDER = ["overview", "matching", "changes", "review", "control", "empty"];
const ACTIVE_REQUESTS = new Set();
const SIMULATION_WRITES = new Set(["admin-scene-open", "admin-product-edit", "admin-message-send", "admin-advance", "admin-run"]);

const list = (value) => Array.isArray(value) ? value : [];
const escape = (ctx, value) => ctx.escape(String(value ?? ""));
const encoded = (value) => encodeURIComponent(String(value));
const admin = (ctx) => (ctx.session?.role || ctx.state.operator?.role) === "admin";
const canEditReplyTemplates = (ctx) => admin(ctx) || ctx.session?.can_edit_wecom_reply_templates === true;
const mobile = () => typeof window !== "undefined" && Boolean(window.matchMedia?.("(max-width: 760px)").matches);
const roleName = (role) => ROLE_LABELS[role] || "未指定";
const merchantRole = (item) => item.role ? roleName(item.role) : "按消息表达识别";
const directory = (ctx) => ctx.state.directory || {};
const rowsFor = (ctx, kind) => list(directory(ctx)[kind]);
const entity = (ctx, kind, id) => rowsFor(ctx, kind).find((item) => item.id === id);
const displayName = (ctx, kind, id) => entity(ctx, kind, id)?.name || id || "—";
const time = (ctx, value) => value ? escape(ctx, ctx.formatTime(value)) : "—";
const environment = (ctx) => environmentFor(ctx.state, ctx.session);
const configuration = (value) => value === true ? "已配置" : value === false ? "未配置" : "未提供";
const enabledState = (value) => value === true ? "已开启" : value === false ? "已关闭" : "未提供";
const accountIds = (group) => [...new Set([group?.account_id, ...list(group?.account_ids)].filter(Boolean))];
const syntheticItem = (ctx, item) => typeof item.synthetic === "boolean" ? item.synthetic : environment(ctx).synthetic;

function ui(ctx) {
  ctx.ui.admin ||= {};
  return ctx.ui.admin;
}

function button(ctx, label, action, options = {}) {
  const attrs = Object.entries(options.data || {}).map(([key, value]) => ` data-${key}="${escape(ctx, value)}"`).join("");
  const disabled = options.disabled ? ` disabled title="${escape(ctx, options.disabledReason || "此操作需要管理员权限")}"` : "";
  return `<button type="button" class="button ${options.className || "secondary"}" data-action="${action}"${attrs}${disabled}>${options.icon ? ctx.icon(options.icon) : ""}${escape(ctx, label)}</button>`;
}

function notice(ctx, text, tone = "brand") {
  return `<div class="notice admin-notice admin-notice-${tone}">${escape(ctx, text)}</div>`;
}

function heading(ctx, title, description, actions = "") {
  return `<header class="page-heading admin-page-heading"><div><h1>${escape(ctx, title)}</h1><p class="page-subtitle">${escape(ctx, description)}</p></div><div class="admin-heading-actions">${actions}</div></header>`;
}

function mobileNotice(ctx) {
  return `<div class="admin-mobile-notice">${ctx.icon("sliders")}<span>手机端可查看当前状态；修改配置、运行演练和处理复杂表单请使用电脑。</span></div>`;
}

function empty(ctx, title, description = "") {
  return `<div class="empty-state admin-empty"><strong>${escape(ctx, title)}</strong>${description ? `<p>${escape(ctx, description)}</p>` : ""}</div>`;
}

function table(ctx, headings, rows, emptyTitle = "当前没有记录") {
  if (!rows.length) return empty(ctx, emptyTitle, environment(ctx).simulationAllowed ? "这里显示当前运行中服务端保存的记录。" : "当前原中台快照未提供此类记录。");
  return `<div class="admin-table-scroll"><table class="table admin-table"><thead><tr>${headings.map((label) => `<th scope="col">${escape(ctx, label)}</th>`).join("")}</tr></thead><tbody>${rows.map((row) => `<tr>${row.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function field(ctx, label, name, value, options = {}) {
  const input = options.readonly
    ? `<div class="admin-readout">${escape(ctx, value || "—")}</div>`
    : `<input name="${name}" type="${options.type || "text"}" value="${escape(ctx, value)}"${options.required ? " required" : ""}${options.disabled ? " disabled" : ""}${options.min !== undefined ? ` min="${options.min}"` : ""}${options.max !== undefined ? ` max="${options.max}"` : ""}${options.step !== undefined ? ` step="${options.step}"` : ""}${options.maxlength ? ` maxlength="${options.maxlength}"` : ""}${options.draft ? ` data-action="admin-input" data-draft="${options.draft}"` : ""}${options.autocomplete ? ` autocomplete="${options.autocomplete}"` : ""}>`;
  return `<label class="field admin-field${options.className ? ` ${options.className}` : ""}"><span>${escape(ctx, label)}</span>${options.unit ? `<span class="admin-unit-input">${input}<span>${escape(ctx, options.unit)}</span></span>` : input}${options.hint ? `<small class="admin-field-hint">${escape(ctx, options.hint)}</small>` : ""}</label>`;
}

function renderOptions(ctx, options, value) {
  return options.map((option) => `<option value="${escape(ctx, option.value)}"${String(option.value) === String(value) ? " selected" : ""}>${escape(ctx, option.label)}</option>`).join("");
}

function select(ctx, label, name, options, value, attributes = "") {
  return `<label class="field admin-field"><span>${escape(ctx, label)}</span><select name="${name}" ${attributes}>${renderOptions(ctx, options, value)}</select></label>`;
}

function scopeText(ctx) {
  const accounts = rowsFor(ctx, "accounts").map((item) => item.id).join("、") || "暂无账号";
  const groups = rowsFor(ctx, "groups").map((item) => item.id).join("、") || "暂无群";
  return `${accounts} · ${groups}`;
}

function controls(ctx) {
  const value = ctx.state.controls;
  return Array.isArray(value) ? value : value && typeof value === "object" ? Object.values(value) : [];
}

function paused(ctx, kind, id) {
  return controls(ctx).some((item) => item.scope_type === kind && item.scope_id === id && item.paused === true);
}

function rangeState(ctx, kind, item) {
  if (paused(ctx, "global", "all")) return {label: "全局已暂停", tone: "warning"};
  if (kind === "group" && accountIds(item).some((id) => paused(ctx, "account", id))) return {label: "账号已暂停", tone: "warning"};
  if (paused(ctx, kind, item.id)) return {label: "已暂停", tone: "warning"};
  if (ctx.state.policies?.values?.automation_enabled === false) return {label: "策略已停用", tone: "warning"};
  return {label: "运行中", tone: "brand"};
}

function policyDraft(ctx) {
  const store = ui(ctx);
  const policy = ctx.state.policies || {};
  if (!store.policy || !store.policy.dirty && store.policy.version !== policy.version) {
    const values = policy.values || {};
    store.policy = {
      version: policy.version,
      dirty: false,
      reason: "",
      draft: {
        automation_enabled: values.automation_enabled === true,
        batch_seconds: values.batch_seconds ?? "",
        aggregate_minutes: values.aggregate_seconds === undefined ? "" : values.aggregate_seconds / 60,
        followup_daily_limit: values.followup_daily_limit ?? "",
        followup_start_hour: values.followup_start_hour === undefined ? "" : `${String(values.followup_start_hour).padStart(2, "0")}:00`,
        followup_end_hour: values.followup_end_hour === undefined ? "" : `${String(values.followup_end_hour).padStart(2, "0")}:00`,
        unanswered_limit: values.unanswered_limit ?? "",
      },
    };
  }
  return store.policy;
}

function policyValue(ctx, key, value) {
  if (value === undefined || value === null) return "未设置";
  if (key === "automation_enabled") return value ? "启用" : "停用";
  if (key === "batch_seconds") return `${value} 秒`;
  if (key === "aggregate_seconds") return Number(value) % 60 === 0 ? `${Number(value) / 60} 分钟` : `${value} 秒`;
  if (key.endsWith("_hour")) return `${String(value).padStart(2, "0")}:00`;
  return `${value} 次`;
}

function historyContent(ctx, records) {
  if (!records.length) return empty(ctx, "尚无策略修改记录", "第一次确认生效后，保留版本、前后值与修改人。");
  return `<div class="admin-history">${records.map((item) => {
    const changes = list(item.changes);
    return `<article class="admin-history-item"><strong>v${escape(ctx, item.version ?? "—")} <span>· ${time(ctx, item.at || item.updated_at || item.created_at)} ${escape(ctx, item.operator || item.actor || "")}</span></strong>${item.reason ? `<p>${escape(ctx, item.reason)}</p>` : ""}${changes.map((change) => `<p>${escape(ctx, POLICY_FIELDS[change.key] || change.key)} ${escape(ctx, policyValue(ctx, change.key, change.before))} → ${escape(ctx, policyValue(ctx, change.key, change.after))}</p>`).join("")}</article>`;
  }).join("")}</div>`;
}

function replyTemplatesState(ctx) {
  return ui(ctx).wecomReplyTemplates ||= {};
}

function applyReplyTemplates(store, values) {
  if (!Number.isSafeInteger(values?._version) || values._version < 0
      || Object.keys(WECOM_REPLY_FIELDS).some((name) => typeof values[name] !== "string")) {
    throw new Error("未收到可用的企微回复文案版本。");
  }
  store.values = values;
  store.draft = Object.fromEntries(Object.keys(WECOM_REPLY_FIELDS).map((name) => [name, values[name]]));
  store.conflicted = false;
}

export async function loadWecomReplyTemplates(ctx, reload = false) {
  const store = replyTemplatesState(ctx);
  if (store.loading || store.saving || !reload && (store.values || store.error)) return;
  store.loading = true;
  store.error = "";
  ctx.render();
  try {
    applyReplyTemplates(store, await ctx.api(WECOM_REPLY_PATH));
    reflectGlobalReplies(ctx, store.values);
  } catch (error) {
    store.error = [404, 405, 501].includes(error.status)
      ? "当前服务暂不支持读取企微回复文案。原有贸易群策略不受影响。"
      : "暂时无法读取企微回复文案，请重试。原有贸易群策略不受影响。";
  } finally {
    store.loading = false;
    ctx.render();
  }
}

function renderReplyTemplates(ctx) {
  const store = replyTemplatesState(ctx);
  const readonly = !canEditReplyTemplates(ctx) || mobile();
  const busy = store.loading || store.saving;
  const version = store.values?._version;
  const switchAccount = ctx.session?.can_edit_wecom_reply_templates === false && !mobile()
    ? button(ctx, "使用文案配置账号", "admin-role-switch", {data: {role: "reply_admin"}}) : "";
  return `<form class="card admin-policy-card admin-reply-card" data-admin-form="wecom-reply-templates" aria-labelledby="wecom-reply-title">
    <div class="admin-card-heading"><div><h2 id="wecom-reply-title">企微求购回复文案 · 全局默认</h2><p class="muted">仅对选择继承全局默认的群和文案分支生效。分群覆盖请在「企微授权群规则」核对。</p></div>${version === undefined ? "" : ctx.badge(`v${version}`, "brand")}</div>
    <p class="admin-help" id="wecom-reply-help">有匹配和无匹配须按顺序各保留一次 <code>{group_result}</code>、<code>{other_result}</code>。未获准披露其他结果时，后一个占位替换为空。新卖家文案不用占位符。每份最多 ${WECOM_REPLY_LIMIT} 字，不加链接、写死的数量或可售承诺。</p>
    <p class="admin-help">「无匹配」只用于查数成功且范围完整的情况；查数未知、失败或引用未核实均不外发。样本回复由系统固定添加「仅供演练，不代表真实可售库存，不可下单」声明。</p>
    ${store.values ? `<div class="admin-field-grid">${Object.entries(WECOM_REPLY_FIELDS).map(([name, label]) => `<label class="field admin-field" for="wecom-reply-${name}"><span>${label}</span><textarea id="wecom-reply-${name}" name="${name}" rows="4" maxlength="${WECOM_REPLY_LIMIT}" aria-describedby="wecom-reply-help" data-action="admin-input" data-draft="wecom-reply-templates" required${readonly || busy ? " readonly" : ""}>
${escape(ctx, store.draft[name])}</textarea><span class="admin-cell-meta">已保存的全局默认 v${version}</span><span class="source-quote">${escape(ctx, store.values[name])}</span></label>`).join("")}</div>` : ""}
    ${busy || !store.values && !store.error ? `<p class="admin-help" role="status">${store.saving ? "正在保存企微回复文案…" : "正在读取企微回复文案…"}</p>` : ""}
    ${store.conflicted ? `<p class="form-error" role="alert">文案已有更新，本次未保存。草稿已保留；可先复制，再载入最新文案核对后重新编辑。</p>` : ""}
    ${store.error ? `<p class="form-error" role="alert">${escape(ctx, store.error)}</p>` : ""}
    <footer class="admin-card-footer"><span class="muted">仅电脑端获授权的账号可修改，运营人员可查看。保存文案不会启用外发。</span><div class="actions">${button(ctx, store.error && !store.values ? "重试读取" : "载入最新文案", "admin-reply-templates-reload", {disabled: busy, disabledReason: "正在处理请求"})}${switchAccount}${!readonly && store.values ? `<button type="submit" class="button primary admin-desktop-write"${busy || store.conflicted ? " disabled" : ""}>保存文案</button>` : ""}</div></footer>
  </form>`;
}

function ruleState(ctx) {
  const key = JSON.stringify([ctx.session?.operator, ctx.session?.role]);
  const store = ui(ctx);
  if (store.wecomRules?.key !== key) store.wecomRules = {key};
  return store.wecomRules;
}

function saleState(ctx) {
  const key = JSON.stringify([ctx.session?.operator, ctx.session?.role]);
  const store = ui(ctx);
  if (store.sales?.key !== key) store.sales = {key};
  return store.sales;
}

function selectSaleScope(store, key) {
  const entry = store.snapshot.routes.find(item => groupSendKey(item.route) === key) || store.snapshot.global;
  store.scope = entry.route ? groupSendKey(entry.route) : "global";
  store.draft = {route: entry.route, values: {...entry.values}, modes: {...entry.modes},
    expected_version: entry.version, expected_global_version: store.snapshot.global.version};
  store.preview = null;
  store.records = null;
  store.error = "";
}

function saleInput(ctx, element, value) {
  const store = saleState(ctx);
  if (store.busy || !store.draft) return;
  const name = element.name;
  if (name === "sale_scope") {
    selectSaleScope(store, value);
    ctx.render();
    return;
  }
  if (!admin(ctx) || mobile()) return;
  store.preview = null;
  if (name.startsWith("source_")) {
    store.draft.modes[name.slice(7)] = value;
    ctx.render();
  } else if (Object.hasOwn(store.draft.values, name)) {
    store.draft.values[name] = value;
    element.closest?.("form")?.querySelector("[data-sale-preview]")?.remove();
  }
}

function saleField(ctx, store, name, label, readonly) {
  const {values, modes, route} = store.draft;
  const inherited = route && modes[name] === "inherit";
  const value = inherited ? store.snapshot.global.values[name] : values[name];
  const disabled = readonly || inherited;
  const attributes = `data-action="admin-input" data-draft="sale"`;
  const source = route ? `<select name="source_${name}" aria-label="${label}的来源" ${attributes}${readonly ? " disabled" : ""}>
    ${renderOptions(ctx, [{value: "inherit", label: "继承通用"}, {value: "override", label: "本群覆盖"}], modes[name])}</select>` : "";
  const editor = field(ctx, label, name, value, {type: "number", min: 1, max: name === "fast_minutes" ? 10 : 100000,
    step: 1, required: true, disabled, draft: "sale"});
  return `<div class="sale-field">${editor}${source}</div>`;
}

function saleTypes(ctx, types) {
  return list(types).map(type => escape(ctx, SALE_TYPES[type] || type)).join("、") || "基础文案";
}

function renderSaleRecords(ctx, data) {
  const metric = data.metrics;
  const count = value => escape(ctx, value ?? "待核实");
  const ratio = value => Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "待核实";
  const beijing = new Intl.DateTimeFormat("zh-CN", {timeZone: "Asia/Shanghai", dateStyle: "short", timeStyle: "medium", hour12: false});
  const dateTime = value => value ? beijing.format(value * 1000) : "—";
  const summary = {post_count: "商品原帖", slot_count: "识别商品段", product_count: "关联平台商品",
    confirmed_count: "确认成交订单", eligible_count: "限频前符合条件", limited_count: "限频跳过", submitted_count: "已提交播报"};
  const days = list(metric.daily).map(day => {
    const weekday = new Date(`${day.date}T00:00:00Z`).getUTCDay();
    return [`${escape(ctx, day.date)} 周${"日一二三四五六"[weekday] || "—"}`, `<strong>${count(day.buyers)}</strong>`,
      count(day.purchases), count(day.working_buyers), count(day.working_purchases), count(day.first_buyers),
      count(day.sellers), ratio(day.buyer_share), count(day.after_30m), ratio(day.sale_rate)];
  });
  const statuses = {pending: "待核实", skipped: "已跳过", rate_limited: "限频跳过", submitted: "已提交",
    unknown: "结果待核实", not_sent: "未发", failed: "失败"};
  const actions = new Map(data.actions.map(item => [item.action_id, item]));
  const orders = new Map();
  for (const row of data.records) {
    if (!orders.has(row.event_id)) orders.set(row.event_id, []);
    orders.get(row.event_id).push(row);
  }
  const productKey = post => JSON.stringify([post.commodity_id, post.seller_uid]);
  const orderSources = new Map();
  for (const post of data.posts) {
    if (!orders.has(post.event_id) || !post.commodity_id || !post.seller_uid) continue;
    const key = productKey(post);
    if (!orderSources.has(key)) orderSources.set(key, new Set());
    const slot = post.slot_count > 1 ? ` 第 ${post.slot_index} 台` : "";
    orderSources.get(key).add(post.message_id + slot);
  }
  const rows = [];
  for (const post of [...data.posts].sort((a, b) => b.occurred_at - a.occurred_at)) {
    const source = `<details><summary>${escape(ctx, post.message_id)} · ${dateTime(post.occurred_at)}</summary><p>${escape(ctx, post.source_text || post.text)}</p></details>
      <span class="admin-cell-meta">发帖商户 ${escape(ctx, post.merchant_id || "待核实")} · 卖家 UID ${escape(ctx, post.seller_uid || "待核实")}</span>`;
    const position = post.slot_count > 1 ? `第 ${count(post.slot_index)} 台 · ` : "";
    const product = `${position}${escape(ctx, post.commodity_title || "待核实")}<span class="admin-cell-meta">${escape(ctx, post.commodity_id || "待关联")} · ${escape(ctx, post.short_link || "短链待核实")}</span>`;
    const related = orderSources.get(productKey(post));
    if (!orders.has(post.event_id) && !post.reason && related) {
      rows.push([source, product, "—", "—", `同一商品的订单见原帖 ${escape(ctx, [...related].join("、"))}`, "—"]);
      continue;
    }
    for (const record of orders.get(post.event_id) || [null]) {
      const action = actions.get(record?.action_id);
      const status = action?.status || record?.status;
      const reason = action?.reason || record?.reason || post.reason;
      const sellerCount = action?.status === "submitted" ? action.seller_counts?.[post.seller_uid] ?? action.seller_count : record?.seller_count;
      const result = `<strong>${escape(ctx, statuses[status] || status || "待核实")}</strong><span class="admin-cell-meta">${escape(ctx, SALE_RECEIPTS[reason] || reason)}</span>
        ${record ? `<span class="admin-cell-meta">卖家当日播报 ${sellerCount == null ? "待核实" : `${count(sellerCount)} 条`}</span>` : ""}`;
      const message = action ? `<details><summary>${saleTypes(ctx, action.types)}<span class="admin-cell-meta">尝试 ${dateTime(action.attempted_at)}<br>提交 ${dateTime(action.submitted_at)}</span></summary>
        <p>${escape(ctx, action.text)}</p><span class="admin-cell-meta">引用 ${escape(ctx, action.action_id)} · 订单 ${escape(ctx, action.order_ids.join("、"))}
        ${action.receipt_id ? ` · 回执 ${escape(ctx, action.receipt_id)}` : ""} · ${action.delivery === "verified" ? "收件人可见已核实" : "收件人可见待核实"}</span></details>` : "—";
      const timing = record ? `支付 ${dateTime(record.paid_at)}<br>发现 ${dateTime(record.discovered_at)}<br>耗时 ${record.elapsed_seconds == null ? "—" : count(record.elapsed_seconds) + " 秒"}` : "—";
      const order = record ? `${escape(ctx, record.order_id)}<span class="admin-cell-meta">状态码 ${count(record.order_status)} · 对账码 ${count(record.middle_ground_order_status)}</span>` : "—";
      rows.push([source, product, order, timing, result, message]);
    }
  }
  return `<div class="sale-summary">${Object.entries(summary).map(([key, label]) => `<div><span>${label}</span><strong>${count(metric[key])}</strong></div>`).join("")}</div>
    <h3>每日主动求购 · 北京时间</h3>${table(ctx, ["日期", "求购买家", "求购帖", "工作时段买家", "工作时段求购帖", "首次求购", "发帖卖家", "买家发言占比", "播报后 30 分钟求购", "成交率"], days, "暂无求购记录")}
    <p class="admin-help">买家发言占比按当日主动求购商户的发言数占已核实商户发言数计算。成交率按当日发布、已核实关联的商品去重计算。首次求购以本群已收录历史为准。</p>
    <h3>原帖与播报明细</h3>${table(ctx, ["原帖与卖家", "商品与短链", "订单", "成交时间", "处理结果", "引用与回执"], rows, "暂无商品记录")}`;
}

function renderSales(ctx) {
  const store = saleState(ctx);
  const {snapshot, preview, busy, scope} = store;
  const editable = admin(ctx) && !mobile() && !ctx.ui.connectionError;
  const entry = snapshot?.routes.find(item => groupSendKey(item.route) === scope);
  const scopes = [{label: "通用配置", value: "global"}, ...list(snapshot?.routes).map(item => ({
    value: groupSendKey(item.route), label: `${item.name} · ${item.route.group_id} · ${item.route.account_id} / ${item.route.binding_id}${item.enabled ? " · 已启用" : ""}`,
  }))];
  const editor = (name, label) => saleField(ctx, store, name, label, busy || !editable);
  const read = button(ctx, snapshot ? "重新读取配置" : "读取成交播报", "admin-sale-read", {disabled: busy});
  const error = store.error ? `<p class="form-error" role="alert">${escape(ctx, store.error)}</p>` : "";
  const header = `<div class="admin-card-heading"><div><h2 id="sale-title">成交播报</h2><p class="muted">核实付款后引用本群商品原帖。可同时启用多个群，各群独立计时和限频，与群接入页共用同一开关。</p></div>${read}</div>`;
  const opening = `<section class="card admin-policy-card admin-sale" aria-labelledby="sale-title">${header}${error}`;
  if (!snapshot) return opening + "</section>";
  const activation = entry && editable ? button(ctx, entry.enabled ? "停用成交播报" : "按已保存配置启用", "admin-sale-activate", {
    data: {enabled: String(!entry.enabled)}, disabled: busy, disabledReason: "正在处理请求",
  }) : "";
  return `${opening}${select(ctx, "配置范围", "sale_scope", scopes, scope, `data-action="admin-input" data-draft="sale"${busy ? " disabled" : ""}`)}
    ${entry ? `<div class="admin-card-footer"><span>${ctx.badge(entry.enabled ? "已启用" : "已停用", entry.enabled ? "brand" : "muted")}
      北京时间 ${escape(ctx, entry.work_start)}–${escape(ctx, entry.work_end)}${entry.intake === false ? " · 群收件关闭，暂停播报" : ""}</span>${activation}</div>`
    : `<p class="admin-help">${snapshot.routes.length ? "继承通用配置的群将使用下方设置。选择群可逐项覆盖、启停并查看记录。" : "暂无已获准的群。"}</p>`}
    <p class="admin-help">通用配置 v${escape(ctx, snapshot.global.version)}${entry ? ` · 本群配置 v${escape(ctx, entry.version)}` : ""}${entry?.activated_at ? ` · 本次启用 ${escape(ctx, ctx.formatTime(entry.activated_at, true))}` : ""}</p>
    <form class="admin-sale-form">
      <h3>跟踪与频率</h3><div class="admin-field-grid">${Object.entries(SALE_LIMITS).map(([name, label]) => editor(name, label)).join("")}</div>
      <p class="admin-help">从本群首次发布商品到买家付款，用时在上限内回复“秒出”，超过上限回复“已售”。多品帖逐行列出机型和规格。</p>
      <div class="actions">${button(ctx, "预览草稿", "admin-sale-preview", {disabled: busy})}
      ${editable ? button(ctx, "保存配置", "admin-sale-save", {className: "primary", disabled: busy}) : ""}</div>
      ${preview ? `<div class="admin-field-grid" data-sale-preview>
        <div class="admin-readout"><small>单品帖 · 发帖后 8 分钟售出</small>
          <blockquote>${escape(ctx, preview.quote)}</blockquote><p>${escape(ctx, preview.text)}</p></div>
        ${preview.multi ? `<div class="admin-readout"><small>多品帖 · 发帖后 8 分钟售出第一台</small>
          <blockquote>${escape(ctx, preview.multi.quote)}</blockquote><p>${escape(ctx, preview.multi.text)}</p></div>` : ""}</div>` : ""}
    </form>
    ${entry ? `<div class="admin-card-heading"><h3>成交与求购记录</h3>${button(ctx, store.records ? "刷新记录" : "读取记录", "admin-sale-records", {disabled: busy})}</div>` : ""}
    ${store.records ? renderSaleRecords(ctx, store.records) : ""}</section>`;
}

async function useSales(ctx, action, element) {
  const store = saleState(ctx);
  if (store.busy || !["admin", "operator"].includes(ctx.session?.role)) return;
  const {scope, draft, snapshot} = store;
  if (action !== "admin-sale-read" && !draft) return;
  if (["admin-sale-save", "admin-sale-activate"].includes(action) && (!admin(ctx) || mobile() || ctx.ui.connectionError)) return;
  let options, suffix = "";
  if (action === "admin-sale-activate") {
    if (!draft.route) return;
    suffix = "/activation";
    options = {method: "PUT", body: {route: draft.route, enabled: element.dataset.enabled === "true", expected_version: snapshot.activation_version}};
  } else if (action === "admin-sale-records") {
    if (!draft.route) return;
    suffix = "/records";
    options = {method: "POST", body: {route: draft.route}};
  } else if (["admin-sale-preview", "admin-sale-save"].includes(action)) {
    if (!element.closest("form")?.reportValidity()) return;
    const values = {...draft.values};
    for (const key of Object.keys(values)) {
      if (draft.modes[key] === "inherit") values[key] = snapshot.routes.find(item => groupSendKey(item.route) === scope).values[key];
      values[key] = Number(values[key]);
    }
    if (action === "admin-sale-preview") suffix = "/preview";
    options = {method: suffix ? "POST" : "PUT", body: {...draft, values}};
  } else if (action !== "admin-sale-read") return;
  store.busy = true;
  store.error = "";
  ctx.render();
  try {
    const result = await ctx.api(SALE_PATH + suffix, options);
    if (suffix === "/preview") store.preview = result;
    else if (suffix === "/records") store.records = result;
    else {
      store.snapshot = result;
      selectSaleScope(store, scope);
      if (suffix === "/activation" && ui(ctx).groupWhitelist?.snapshot) {
        ui(ctx).groupWhitelist.stale = true;
        ui(ctx).groupWhitelist.feedback = {text: "成交播报开关已变化，请刷新群白名单。", tone: "warning"};
      }
      if (options) ctx.toast(suffix ? "已更新成交播报启停状态" : "已保存成交播报配置");
    }
  } catch (error) {
    store.error = error.status === 409 ? "配置或启用群已变化，请重新读取配置后再操作。" : error.message || "成交播报操作失败";
  } finally {
    store.busy = false;
    ctx.render();
  }
}

function groupInviteSyncState(ctx) {
  const key = JSON.stringify([ctx.session?.operator, ctx.session?.role]);
  const store = ui(ctx);
  if (store.groupInviteSync?.key !== key) store.groupInviteSync = {key};
  return store.groupInviteSync;
}

function applyGroupInviteSync(store, snapshot) {
  if (!Number.isSafeInteger(snapshot?.version) || snapshot.version < 0) {
    throw new Error("未收到可用的群邀请同步配置版本。");
  }
  store.version = snapshot.version;
  store.snapshot = snapshot;
  const schedule = snapshot.tag_schedule;
  const previous = schedule?.enabled ? schedule : snapshot.tag_sync || schedule;
  if (!store.tagDirty || schedule?.enabled) {
    const request = previous?.request;
    store.tagDraft = {tags: list(request?.tags).join("\n"), target: request?.target || "",
      accounts: Object.fromEntries(Object.keys(request?.accounts || {}).map(binding => [binding, ""])),
      interval_minutes: previous?.interval_minutes ?? 30};
    store.tagDirty = false;
  }
  store.draft = {
    enabled: snapshot.values?.enabled === true,
    interval_minutes: snapshot.values?.interval_minutes ?? 30,
    cookie: "",
    accounts: list(snapshot.values?.accounts).map((account) => ({
      name: account.name || "",
      base_url: account.base_url || "",
      client_id: account.client_id ?? "",
      binding_user_id: account.binding_user_id || "",
      enabled: account.enabled !== false,
      timeout_seconds: account.weiling_timeout_seconds ?? 5,
    })),
    reason: "",
  };
  store.conflicted = false;
  store.dirty = false;
}

function groupInviteSyncBusy(store) {
  return Boolean(store.busy || store.saving);
}

function groupInviteState(ctx) {
  const key = JSON.stringify([ctx.session?.operator, ctx.session?.role]);
  const store = ui(ctx);
  if (store.groupInvite?.key !== key) store.groupInvite = {key};
  return store.groupInvite;
}

function applyGroupInvite(store, snapshot) {
  if (!Number.isSafeInteger(snapshot?.version) || snapshot.version < 0) {
    throw new Error("未收到可用的自动拉人配置版本。");
  }
  store.version = snapshot.version;
  store.snapshot = snapshot;
  store.draft = {
    enabled: snapshot.values?.enabled === true,
    interval_minutes: snapshot.values?.interval_minutes ?? 60,
    run_limit: snapshot.values?.run_limit ?? 20,
    daily_limit: snapshot.values?.daily_limit ?? 100,
    reason: "",
  };
  store.conflicted = false;
  store.dirty = false;
}

function groupInviteBusy(store) {
  return Boolean(store.busy || store.saving);
}

const REPLY_SCENARIOS = {publication_link_missing: "商品帖缺合规链接", publication_unrelated_promotion: "商品帖夹带无关引流", independent_advertisement: "独立广告或引流", purchase_first_matched: "求购首查有货", purchase_first_empty: "求购首查无货", new_seller_exposure: "新卖家曝光", purchase_arrival: "到货提醒"};

function replyConfigurationState(ctx) {
  const identity = JSON.stringify([ctx.session?.operator, ctx.session?.role]);
  const store = ui(ctx);
  if (store.replyConfiguration?.identity !== identity) store.replyConfiguration = {identity, drafts: new Map(), otherDrafts: new Map(), route: ""};
  return store.replyConfiguration;
}

function currentReplyConfiguration(ctx, store) {
  return ui(ctx).replyConfiguration === store
    && store.identity === JSON.stringify([ctx.session?.operator, ctx.session?.role]);
}

function replyConfigurationEntry(store) {
  return store.route ? list(store.snapshot?.routes).find(entry => groupSendKey(entry.route) === store.route) : store.snapshot?.global;
}

function replyConfigurationDraft(store) {
  const entry = replyConfigurationEntry(store);
  if (!entry) return null;
  if (!store.drafts.has(store.route)) store.drafts.set(store.route, {values: {...entry.values}, modes: {...entry.modes}, variables: {...entry.variables},
    expectedVersion: entry.version, expectedGlobalVersion: store.snapshot.global.version});
  return store.drafts.get(store.route);
}

function replyConfigurationDraftDirty(store, key, draft) {
  const entry = key ? list(store.snapshot?.routes).find(item => groupSendKey(item.route) === key) : store.snapshot?.global;
  return entry && (JSON.stringify(draft.values) !== JSON.stringify(entry.values) || JSON.stringify(draft.modes) !== JSON.stringify(entry.modes)
    || JSON.stringify(draft.variables) !== JSON.stringify(entry.variables || {}));
}

function replyConfigurationDirty(store) {
  return [...store.drafts].some(([key, draft]) => replyConfigurationDraftDirty(store, key, draft))
    || [...store.otherDrafts].some(([scenario, drafts]) => [...drafts].some(([key, draft]) =>
      replyConfigurationDraftDirty({snapshot: store.scenarios[scenario]}, key, draft)));
}

async function readReplyConfiguration(ctx, store, confirmed = false) {
  if (store.busy) return;
  if (!confirmed && replyConfigurationDirty(store)) {
    ctx.openModal({title: "载入最新群回复配置", body: notice(ctx, "成功载入后将替换尚未保存的草稿。可先复制正文再继续。", "warning"),
      footer: footer(ctx, "载入最新配置"), onSubmit: async () => {
        if (!currentReplyConfiguration(ctx, store)) throw new Error("会话已变化，请重新读取配置");
        ctx.closeModal();
        await readReplyConfiguration(ctx, store, true);
      }});
    return;
  }
  store.busy = true;
  store.error = "";
  ctx.render();
  try {
    const snapshot = await ctx.api(REPLY_CONFIGURATION_PATH);
    if (!currentReplyConfiguration(ctx, store)) return;
    if (snapshot?.scenario !== "publication_link_missing" || !snapshot.global?.values || !Array.isArray(snapshot.routes)) {
      throw new Error("未收到可用的群回复配置");
    }
    store.scenarios = snapshot.scenarios || {[snapshot.scenario]: snapshot};
    store.snapshot = store.scenarios[store.snapshot?.scenario] || snapshot;
    if (store.route && !store.snapshot.routes.some(entry => groupSendKey(entry.route) === store.route)) store.route = "";
    store.drafts = new Map();
    store.otherDrafts.clear();
    store.preview = null;
    store.previewEvent = "";
    store.newVariable = "";
    store.conflicted = false;
    store.feedback = "";
  } catch (error) {
    if (currentReplyConfiguration(ctx, store)) store.error = error.message;
  } finally {
    store.busy = false;
    if (currentReplyConfiguration(ctx, store)) ctx.render();
  }
}

function replyConfigurationPayload(store) {
  const entry = replyConfigurationEntry(store), draft = replyConfigurationDraft(store);
  return {scenario: store.snapshot.scenario, route: entry.route || null, values: {...draft.values}, modes: {...draft.modes}, variables: {...draft.variables},
    expected_version: draft.expectedVersion, expected_global_version: draft.expectedGlobalVersion};
}

function replyConfigurationProblem(plan) {
  const labels = {enabled_text_empty: "开启后正文不能为空", invalid_placeholder: "占位符语法无效", unknown_variable: "未知变量",
    variable_missing: "变量缺值", invalid_rendered_characters: "含不可用字符", rendered_text_too_long: "渲染正文超过 2000 字",
    unverified_inventory_claim: "首查正文不能添加未经核实的数字、链接或可售承诺"};
  return list(plan.errors).map(error => `${error.route ? `${error.route.group_id} · ` : ""}${REPLY_CONFIGURATION_FIELDS[error.field] || error.field}：${labels[error.reason] || error.reason}${error.variable ? ` ${error.variable}` : ""}`).join("；") || plan.reason;
}

function replyVariableNames(store, draft) {
  return [...new Set([...Object.keys(store.route ? store.snapshot.global.variables || {} : {}), ...Object.keys(draft.variables)])].sort();
}

function editReplyVariable(ctx, store, action, element) {
  if (!canEditReplyTemplates(ctx) || mobile()) return;
  const draft = replyConfigurationDraft(store);
  if (!draft) return;
  const names = replyVariableNames(store, draft);
  if (action === "admin-reply-configuration-add-variable") {
    const name = (store.newVariable || "").trim();
    if (!/^[\p{L}_][\p{L}\p{N}_]{0,31}$/u.test(name) || list(store.snapshot.system_fields).includes(name) || names.includes(name)) {
      store.error = "变量名称须以字母、汉字或下划线开头，最多 32 字，不得重复或与系统字段同名。";
      ctx.render();
      return;
    }
    draft.variables = {...draft.variables, [name]: store.route ? {mode: "override", value: ""} : ""};
    store.newVariable = "";
  } else {
    const {segment, variable} = element.dataset;
    if (!["quote_text", "mention_text"].includes(segment) || (store.route && draft.modes[segment] !== "override")
      || ![...list(store.snapshot.system_fields), ...names].includes(variable)) return;
    const id = `reply-configuration-${segment}`;
    const control = globalThis.document?.getElementById(id);
    const text = draft.values[segment], token = `{${variable}}`;
    const start = control?.selectionStart ?? text.length, end = control?.selectionEnd ?? start;
    const inserted = text.slice(0, start) + token + text.slice(end);
    if ([...inserted].length > store.snapshot.text_limit) {
      store.error = "插入后超过正文长度上限。";
      ctx.render();
      return;
    }
    draft.values[segment] = inserted;
    store.preview = null;
    store.error = "";
    store.feedback = "";
    ctx.render();
    const updated = globalThis.document?.getElementById(id);
    updated?.focus({preventScroll: true});
    updated?.setSelectionRange(start + token.length, start + token.length);
    return;
  }
  store.preview = null;
  store.error = "";
  store.feedback = "";
  ctx.render();
}

async function useReplyConfiguration(ctx, action, element) {
  const store = replyConfigurationState(ctx);
  if (action === "admin-reply-configuration-read") return readReplyConfiguration(ctx, store);
  if (!store.snapshot || store.busy || store.conflicted) return;
  if (["admin-reply-configuration-add-variable", "admin-reply-configuration-insert"].includes(action)) {
    return editReplyVariable(ctx, store, action, element);
  }
  const saving = action === "admin-reply-configuration-save";
  if (saving && (!canEditReplyTemplates(ctx) || mobile())) return;
  const payload = replyConfigurationPayload(store);
  if (!saving && store.route && ctx.session?.role !== "reply_admin" && store.previewEvent?.trim()) payload.preview_event_id = store.previewEvent.trim();
  store.busy = true;
  store.error = "";
  store.feedback = "";
  ctx.render();
  try {
    if (saving) {
      const preview = await ctx.api(REPLY_CONFIGURATION_PATH + "/preview", {method: "POST", body: payload});
      if (!currentReplyConfiguration(ctx, store)) return;
      if (!preview.valid) {
        store.preview = preview;
        store.error = replyConfigurationProblem(preview);
        return;
      }
    }
    const response = await ctx.api(REPLY_CONFIGURATION_PATH + (saving ? "" : "/preview"), {method: saving ? "PUT" : "POST", body: payload});
    if (!currentReplyConfiguration(ctx, store)) return;
    if (saving) {
      store.drafts = new Map([...store.drafts].filter(([key, draft]) => replyConfigurationDraftDirty(store, key, draft)));
      store.snapshot = response;
      store.scenarios = response.scenarios || {...store.scenarios, [response.scenario]: response};
      store.drafts.delete(store.route);
      store.preview = null;
      store.feedback = "配置已保存。后续新触发生效，无需重启。";
    } else store.preview = response;
  } catch (error) {
    if (currentReplyConfiguration(ctx, store)) {
      store.error = error.message;
      if (error.status === 409) store.conflicted = true;
    }
  } finally {
    store.busy = false;
    if (currentReplyConfiguration(ctx, store)) ctx.render();
  }
}

function renderReplyConfiguration(ctx) {
  const store = replyConfigurationState(ctx), entry = replyConfigurationEntry(store), draft = replyConfigurationDraft(store);
  const readonly = !canEditReplyTemplates(ctx) || mobile(), disabled = readonly || store.busy;
  const global = store.snapshot?.global;
  const purchase = store.snapshot?.scenario?.startsWith("purchase_first_");
  const arrival = store.snapshot?.scenario === "purchase_arrival";
  const names = draft ? replyVariableNames(store, draft) : [];
  const draftAttrs = `data-action="admin-input" data-draft="reply-configuration"`;
  const previewEvents = entry?.route && ctx.session?.role !== "reply_admin" ? arrival ? list(ctx.state?.arrival_push_records)
    .filter(record => groupSendKey(record.route) === groupSendKey(entry.route)).map(record => ({event_id: record.transition_id})) : list(ctx.state?.posting_compliance?.records)
    .filter(record => (record.reason === store.snapshot.scenario || record.violations?.some(hit => hit.reason === store.snapshot.scenario)) && record.event_id
      && ["group_id", "account_id", "binding_id"].every(field => record[field] === entry.route[field])) : [];
  const options = [{value: "", label: "通用配置"}, ...list(store.snapshot?.routes).map(item => ({value: groupSendKey(item.route),
    label: `${item.route.group_id} · ${item.route.account_id} / ${item.route.binding_id}`}))];
  const fields = draft ? Object.entries(REPLY_CONFIGURATION_FIELDS).map(([name, label]) => {
    const inherited = Boolean(store.route && draft.modes[name] === "inherit");
    const value = inherited ? global.values[name] : draft.values[name];
    const valueControl = name.endsWith("_enabled")
      ? `<label class="admin-toggle-label"><input id="reply-configuration-${name}" type="checkbox" name="${name}" data-action="admin-input" data-draft="reply-configuration"${draft.values[name] ? " checked" : ""}${disabled || inherited ? " disabled" : ""}><span>${draft.values[name] ? "开启" : "关闭"}</span></label>`
      : `<textarea id="reply-configuration-${name}" name="${name}" rows="3" maxlength="${store.snapshot.text_limit}" data-action="admin-input" data-draft="reply-configuration"${disabled || inherited ? " disabled" : ""}>${escape(ctx, draft.values[name])}</textarea>`;
    const source = store.route ? select(ctx, `${label}生效来源`, `mode_${name}`, REPLY_VARIABLE_MODES, draft.modes[name],
      `data-action="admin-input" data-draft="reply-configuration"${disabled ? " disabled" : ""}`) : '<p class="muted">来源：通用配置</p>';
    const savedSource = ({legacy_global: "兼容原全局配置", legacy_group: "兼容原本群设置"})[entry.effective?.sources?.[name]];
    const insert = name.endsWith("_text") && !readonly ? [...list(store.snapshot.system_fields), ...names].map(variable =>
      button(ctx, `{${variable}}`, "admin-reply-configuration-insert", {className: "secondary", disabled: disabled || inherited || store.conflicted,
        disabledReason: "此正文当前不可编辑", data: {segment: name, variable}})).join("") : "";
    return `<section class="detail-block"><h3>${label}</h3>${source}<label class="field admin-field"><span>${store.route ? "本群备用值" : "通用值"}</span>${valueControl}</label>
      ${insert ? `<div class="actions" aria-label="插入${label}变量">${insert}</div>` : ""}
      <div class="admin-field-hint">当前生效：${inherited ? "沿用全局" : store.route ? "本群单独设置" : "通用配置"}${savedSource ? ` · ${savedSource}` : ""} · ${name.endsWith("_enabled") ? value ? "开启" : "关闭" : `<pre class="source-quote">${escape(ctx, value)}</pre>`}</div></section>`;
  }).join("") : "";
  const variables = names.map(name => {
    const variable = Object.hasOwn(draft.variables, name) ? draft.variables[name] : null;
    const own = variable?.value ?? "", mode = variable?.mode || "inherit";
    const inherited = store.route && mode === "inherit";
    const value = store.route ? inherited ? (Object.hasOwn(global.variables || {}, name) ? global.variables[name] : "") : own : variable;
    return `<section class="detail-block"><h4>${escape(ctx, `{${name}}`)}</h4>
      ${store.route ? select(ctx, "生效来源", `variable_mode_${escape(ctx, name)}`, REPLY_VARIABLE_MODES, mode, `${draftAttrs}${disabled ? " disabled" : ""}`) : ""}
      <label class="field admin-field"><span>${store.route ? "本群备用值" : "通用值"}</span><textarea id="reply-variable-${escape(ctx, name)}" name="variable_value_${escape(ctx, name)}" rows="2" maxlength="${store.snapshot.text_limit}" ${draftAttrs}${disabled || inherited ? " disabled" : ""}>${escape(ctx, store.route ? own : variable)}</textarea></label>
      <div class="admin-field-hint">当前生效：${inherited ? "沿用全局" : store.route ? "本群单独设置" : "通用配置"}<pre class="source-quote">${escape(ctx, value?.trim() ? value : "未填写")}</pre></div></section>`;
  }).join("");
  const variableEditor = draft ? `<section class="detail-block"><h3>自定义文字变量</h3><p class="muted">变量值仅替换一次，其中的花括号保留为普通文字。</p>
    ${!readonly ? `<label class="field admin-field"><span>新变量名</span><input id="reply-new-variable" name="new_variable" value="${escape(ctx, store.newVariable || "")}" maxlength="32" ${draftAttrs}${disabled ? " disabled" : ""}></label>${button(ctx, "添加文字变量", "admin-reply-configuration-add-variable", {disabled: disabled || store.conflicted})}` : ""}
    <div class="admin-field-grid">${variables}</div></section>` : "";
  const preview = store.preview;
  const target = preview?.preview_target;
  const mention = preview?.preview_mention_target || (!arrival ? target : null);
  const previewContent = preview ? `<section class="detail-block"><h3>草稿预览</h3><p class="muted">引用目标：${target ? escape(ctx, target.message_id) : arrival ? "首次到货卖家原帖" : purchase ? "原求购消息" : "本次违规商品原帖"}；原生艾特对象：${mention ? escape(ctx, mention.sender_id) : arrival || purchase ? "原求购人" : "原发帖商户"}。当前预览不会发送消息。</p>
    ${preview.valid ? "" : `<p class="form-error">${escape(ctx, replyConfigurationProblem(preview))}</p>`}
    ${list(preview.pending).length ? `<p class="muted">下列系统字段待事件：${escape(ctx, list(preview.pending).map(item => `${REPLY_CONFIGURATION_FIELDS[item.field]} {${item.variable}}`).join("、"))}。此处不是最终正文。</p>` : ""}
    <strong>引用段 · ${preview.quote_enabled ? "开启" : "关闭"}</strong><pre class="source-quote">${escape(ctx, preview.quote_text)}</pre>
    <strong>艾特段 · ${preview.mention_enabled ? "开启" : "关闭"}</strong><pre class="source-quote">${escape(ctx, preview.mention_text)}</pre></section>` : "";
  return `<section class="card admin-policy-card admin-reply-card" aria-labelledby="group-reply-configuration-title"><div class="admin-card-heading"><div><h2 id="group-reply-configuration-title">群回复配置</h2>
    <p class="muted">按场景分别控制引用和原生艾特。当前场景：${REPLY_SCENARIOS[store.snapshot?.scenario] || REPLY_SCENARIOS.publication_link_missing}。</p></div>${button(ctx, store.snapshot ? "载入最新群回复配置" : "读取群回复配置", "admin-reply-configuration-read", {disabled: store.busy})}</div>
    ${store.snapshot ? `${select(ctx, "场景", "reply_configuration_scenario", Object.keys(store.scenarios).map(value => ({value, label: REPLY_SCENARIOS[value]})), store.snapshot.scenario, `${draftAttrs}${store.busy ? " disabled" : ""}`)}${select(ctx, "生效范围", "reply_configuration_route", options, store.route, `data-action="admin-input" data-draft="reply-configuration"${store.busy ? " disabled" : ""}`)}
      <p class="admin-help">通用版本 v${global.version} · 本群版本 v${entry?.version ?? 0}。沿用全局时保留本群备用值。关闭消息段仍保留正文和后台巡检。</p><div class="admin-field-grid">${fields}</div>
      <p class="admin-help">可以直接填写固定文字，或插入字段。两段均开启时先引用再单独艾特。业务规则、群授权和外发门禁仍需满足。</p>${variableEditor}
      ${store.route && ctx.session?.role !== "reply_admin" ? `<label class="field admin-field"><span>预览用${arrival ? "到货转变" : purchase ? "求购事件" : "违规事件"} ID（可留空）</span><input id="reply-preview-event" name="preview_event" list="reply-preview-events" maxlength="128" value="${escape(ctx, store.previewEvent || "")}" ${draftAttrs}${store.busy ? " disabled" : ""}></label><datalist id="reply-preview-events">${previewEvents.map(record => `<option value="${escape(ctx, record.event_id)}"></option>`).join("")}</datalist>` : ""}${previewContent}` : ""}
    ${store.busy ? '<p role="status">正在处理群回复配置…</p>' : ""}${store.feedback ? `<p role="status">${escape(ctx, store.feedback)}</p>` : ""}
    ${store.conflicted ? '<p class="form-error" role="alert">配置已有更新，本次未保存。草稿已保留；请核对后载入最新配置。</p>' : ""}${store.error ? `<p class="form-error" role="alert">${escape(ctx, store.error)}</p>` : ""}
    <footer class="admin-card-footer"><span class="muted">保存不启用业务规则、不发送消息、不补发历史。</span><div class="actions">${draft ? button(ctx, "预览草稿", "admin-reply-configuration-preview", {disabled: store.busy || store.conflicted}) : ""}
      ${draft && !readonly ? button(ctx, "保存群回复配置", "admin-reply-configuration-save", {className: "primary admin-desktop-write", disabled: store.busy || store.conflicted}) : ""}</div></footer></section>`;
}

function selectRuleRoute(store, key) {
  const entry = list(store.snapshot?.routes).find((item) => groupSendKey(item.route) === key);
  store.route = entry ? key : "";
  store.draft = entry ? {...entry.settings} : null;
  store.modes = entry?.reply_text ? Object.fromEntries(Object.entries(entry.reply_text).map(([branch, copy]) => [branch, copy.mode])) : null;
  store.editGlobalVersion = entry?.global_reply_version;
  store.conflicted = false;
  store.dirty = false;
}

function reflectGlobalReplies(ctx, values) {
  const store = ruleState(ctx);
  for (const entry of list(store.snapshot?.routes)) {
    if (!entry.reply_text || values._version < entry.global_reply_version) continue;
    entry.global_reply_version = values._version;
    for (const [branch, copy] of Object.entries(entry.reply_text)) {
      if (copy.mode === "inherit") Object.assign(copy, {text: values[branch], global_version: values._version});
    }
  }
  if (!store.dirty) store.editGlobalVersion = list(store.snapshot?.routes).find((item) => groupSendKey(item.route) === store.route)?.global_reply_version;
}

function replyTextSource(copy) {
  if (!copy) return "";
  return copy.source === "group_override" ? `分群覆盖 v${copy.group_version}` : `全局默认 v${copy.global_version} · 分群 v${copy.group_version}`;
}

function renderRuleCopy(ctx, entry, store, disabled) {
  return Object.entries(WECOM_REPLY_FIELDS).map(([branch, label]) => {
    const name = `${branch}_text`;
    const copy = entry.reply_text?.[branch];
    const inherits = store.modes?.[branch] === "inherit";
    const mode = copy ? select(ctx, `${label}来源`, `reply_mode_${branch}`, [
      {value: "inherit", label: "继承全局默认"}, {value: "override", label: "分群覆盖"},
    ], store.modes[branch], `data-action="admin-input" data-draft="wecom-rules"${disabled ? " disabled" : ""}`) : "";
    return `<div>${mode}<label class="field admin-field"><span>${label}覆盖草稿</span><textarea name="${name}" rows="3" maxlength="2000" required data-action="admin-input" data-draft="wecom-rules"${disabled || inherits ? " disabled" : ""}>\n${escape(ctx, store.draft[name])}</textarea></label>${copy ? `
      <p class="admin-cell-meta">已保存覆盖值：${escape(ctx, copy.saved_text ?? "未保存")}</p>
      <p class="admin-cell-meta">当前有效 · ${escape(ctx, replyTextSource(copy))}</p><p class="source-quote">${escape(ctx, copy.text)}</p>` : ""}</div>`;
  }).join("");
}

const FIRST_REPLY_STATES = {not_sent: "未发", submitted: "已提交（离线回执）", failed: "提交失败", unknown: "待核实", mixed: "见各动作结果"};

function renderFirstReplyPlan(ctx, plan, steps) {
  if (!plan) return "";
  const seller = plan.scenario === "new_seller_exposure";
  const arrival = plan.scenario === "purchase_arrival";
  const sources = {legacy_global: "原全局设置", legacy_group: "原本群设置", global_default: "通用", group_override: "本群"};
  return `<details><summary>查看冻结的引用与艾特计划</summary><p>通用 v${escape(ctx, plan.config_versions?.global)} · 本群 v${escape(ctx, plan.config_versions?.group)}</p>
    ${plan.valid ? "" : `<p class="form-error">整组未发：${escape(ctx, replyConfigurationProblem(plan))}。${seller ? "资格判定仍保留" : "查货结果仍保留"}。</p>`}
    ${Object.entries({quote: "引用", mention: "艾特"}).map(([name, title]) => {
      const step = steps?.[name];
      const label = !plan[`${name}_enabled`] ? "配置关闭" : step?.confirmation === "local_outbound_echo" ? "本机回传已核对" : (seller || arrival) && step?.state === "submitted" ? "已提交（未验证送达）" : step ? FIRST_REPLY_STATES[step.state] || step.state : "无回执";
      const target = name === "quote" ? plan.quote_target?.message_id : plan.mention_target;
      const source = sources[plan.sources?.[`${name}_text`]];
      const scope = arrival ? `开关：${sources[plan.sources?.[`${name}_enabled`]] ?? "—"} · 正文：${source ?? "—"}` : source;
      return `<div><strong>${title} · ${escape(ctx, label)}</strong><span class="admin-cell-meta">${escape(ctx, target)} · ${escape(ctx, scope)} · ${escape(ctx, step?.reason)}</span><pre class="source-quote">${escape(ctx, plan[`${name}_text`])}</pre></div>`;
    }).join("")}</details>`;
}

function renderFirstReply(ctx, reply) {
  if (!reply) return "—";
  const label = ["silent_at_decision", "silent_at_attempt"].includes(reply.reason) ? "静默未发" : FIRST_REPLY_STATES[reply.status];
  return `${escape(ctx, label)}<span class="admin-cell-meta">${escape(ctx, reply.reason)} · ${time(ctx, reply.at)}</span>${list(reply.actions).map((action) =>
    `<div>${escape(ctx, FIRST_REPLY_STATES[action.status])} · ${escape(ctx, action.product_id ?? action.quoted_message_id ?? action.target_event_id)}<span class="admin-cell-meta">${escape(ctx, action.receipt_id ?? action.reason)}</span></div>`).join("")}${renderFirstReplyPlan(ctx, reply.reply_plan, reply.steps)}`;
}

function renderCsvReply(ctx, preview, reply) {
  const source = ({group_message: "群内商家自报货源", "sample-miniapp-json": "JSON 样本", "local-excel-group-supplies": "Excel 模拟货源"})[preview.source] || "CSV 演练";
  const states = {submitted: "已提交 · 未验证送达", unknown: "结果待核实 · 不重试", not_sent: "未发送", blocked: "未发送",
    partial: "部分完成 · 查看分步结果",
    local_echo_confirmed: "发送账号已回传 · 收件未核实"};
  const plan = reply?.reply_plan || preview.reply_plan;
  const mention = plan ? plan.mention_enabled : (reply?.operation ?? preview.operation) === "native_quote_then_mention";
  const complete = reply?.steps?.quote?.state === "submitted" && reply?.steps?.mention?.state === "submitted";
  const label = mention && (!plan || plan.quote_enabled) && reply?.status === "submitted"
    ? complete ? "引用与 @ 已提交 · 未验证送达" : "引用已提交 · @ 结果待核实" : states[reply?.status] ?? "未发送";
  const steps = reply?.steps ? `<div class="admin-cell-meta">${Object.entries({quote: "引用回复", mention: "@ 求购人"}).map(([name, title]) =>
    `${title}：${escape(ctx, reply.steps[name]?.reason === "configured_disabled" ? "配置关闭" : name === "quote" && reply.local_echo?.status === "confirmed"
      ? states.local_echo_confirmed : states[reply.steps[name]?.state] ?? "结果待核实")} · ${escape(ctx, reply.steps[name]?.reason)}`).join("<br>")}</div>` : "";
  const evidence = reply?.submission ? `<details><summary>查看回执依据</summary><p>原接口回执：${escape(ctx,
    ({submitted: "已提交", unknown: "结果待核实", blocked: "未发送", partial: "部分完成"})[reply.submission.state] ?? "结果待核实")}。</p>
    ${reply.local_echo?.status === "confirmed" ? `<p>发送账号原生回传消息：${escape(ctx, reply.local_echo.message_id)} · ${time(ctx, reply.local_echo.observed_at)}</p>` : ""}
    <p>对方是否收到、是否已读：尚未核实。</p></details>` : "";
  return `<strong>${source} · ${escape(ctx, label)}</strong>${reply ? `<span class="admin-cell-meta">${escape(ctx, reply.reason)} · ${time(ctx, reply.updated_at)}</span>` : ""}
    <span class="admin-cell-meta">${mention ? `${!plan || plan.quote_enabled ? "引用后单独" : "单独"} @ 原求购人 ${escape(ctx, preview.quote?.sender_id)}` : "未启用 @ 求购人"}</span>${steps}<details><summary>${!plan || plan.quote_enabled ? "引用" : ""}求购原消息 ${escape(ctx, preview.quote?.message_id)}</summary>
    <pre class="source-quote">${escape(ctx, preview.quote?.text)}</pre>${plan ? "" : `<span class="admin-cell-meta">${escape(ctx, replyTextSource(preview.reply_text))}</span><p>${escape(ctx, preview.text)}</p>`}</details>${renderFirstReplyPlan(ctx, plan, reply?.steps)}${evidence}`;
}

export function renderArrivalPush(ctx, push) {
  if (!push) return "—";
  const label = ({ready: "待复核", waiting: "静默待开工", suggested: "已转跨日人工建议", submitted: "已提交（未验证送达）", partial: "部分提交", blocked: "通道拒绝"})[push.status] ?? FIRST_REPLY_STATES[push.status];
  return `${escape(ctx, label)}<span class="admin-cell-meta">${escape(ctx, push.reason)} · ${time(ctx, push.due_at ?? push.at)}</span>
    <div>原无匹配：${time(ctx, push.empty?.decided_at)} · ${escape(ctx, push.empty?.reason)} · 触发原帖 ${escape(ctx, push.trigger?.message_id)}
    ${push.without_arrival ? `<span class="admin-cell-meta">剔除该帖后仍无匹配：${escape(ctx, push.without_arrival.reason)}</span>` : ""}
    <span class="admin-cell-meta">${escape(ctx, push.transition_reason)} · ${time(ctx, push.at)} · ${escape(ctx, push.merchant_id)}</span></div>
    ${renderFirstReplyPlan(ctx, push.reply_plan, push.steps)}
    ${list(push.actions).map((action) => `<div>${escape(ctx, action.product_id)}<span class="admin-cell-meta">${escape(ctx, action.receipt_id ?? action.reason)}</span></div>`).join("")}`;
}

function renderWecomRules(ctx) {
  if (!["admin", "operator"].includes(ctx.session?.role)) return "";
  const store = ruleState(ctx);
  const entries = list(store.snapshot?.routes);
  const entry = entries.find((item) => groupSendKey(item.route) === store.route);
  const editable = admin(ctx) && !mobile();
  const busy = Boolean(store.busy);
  const options = entries.map(({route, name}) => ({value: groupSendKey(route), label: `${name ? name + " · " : ""}${route.group_id} · ${route.account_id} / ${route.binding_id}`}));
  const disabled = busy || !editable;
  const rows = list(entry?.records).map((record) => [
    `${escape(ctx, record.message_id)}<span class="admin-cell-meta">${escape(ctx, record.event_id)}</span>`,
    escape(ctx, record.merchant_id), time(ctx, record.occurred_at), escape(ctx, WECOM_RULE_STATES[record.state]),
    `${escape(ctx, record.reason)}<span class="admin-cell-meta">${time(ctx, record.decided_at)}</span>`,
    record.reply ? `${escape(ctx, record.reply.message_id)} · ${time(ctx, record.reply.occurred_at)}<span class="admin-cell-meta">${escape(ctx, record.reply.text)}</span>` : "—",
    list(record.matches).map((post) => `<div>${escape(ctx, post.product_id)} · ${escape(ctx, post.message_id)}<span class="admin-cell-meta">${escape(ctx, post.short_link)}</span></div>`).join("") || "—",
    record.reply_preview ? renderCsvReply(ctx, record.reply_preview, record.test_quote_reply) : renderFirstReply(ctx, record.first_reply),
    renderArrivalPush(ctx, record.arrival_push),
    renderAllianceCheck(ctx, record.alliance_check),
  ]);
  const sellerRows = list(entry?.new_seller_records).map((record) => [
    escape(ctx, record.merchant_id),
    record.first_post ? `${escape(ctx, record.first_post.message_id)} · ${time(ctx, record.first_post.occurred_at)}` : "—",
    `${escape(ctx, record.trigger.message_id)} · ${time(ctx, record.trigger.occurred_at)}`,
    `${record.window ? `${escape(ctx, record.day ?? "—")} / ${escape(ctx, record.window.first_day)}–${escape(ctx, record.window.last_day)} 日` : "—"}
     ${record.work_window ? `<span class="admin-cell-meta">原帖工作窗 ${escape(ctx, record.work_window.work_start)}–${escape(ctx, record.work_window.work_end)}</span>` : ""}`,
    `${escape(ctx, ({submitted: "已提交（未验证送达）", partial: "部分提交", blocked: "通道拒绝"})[record.status] ?? FIRST_REPLY_STATES[record.status] ?? "待复核")}<span class="admin-cell-meta">${escape(ctx, record.reason ?? "")}</span>
      ${record.qualified === true ? '<span class="admin-cell-meta">满足业务资格</span>' : ""}
      ${record.opportunity ? `<span class="admin-cell-meta">机会：${escape(ctx, ({available: "未占用", reserved: "占位，不重试", consumed: "已使用"})[record.opportunity])}</span>` : ""}`,
    `${escape(ctx, list(record.gaps).join(" · ") || record.first_sale?.evidence?.kind || "—")}
      <span class="admin-cell-meta">${escape(ctx, record.receipt?.receipt_id ?? "")}</span>${renderFirstReplyPlan(ctx, record.reply_plan, record.steps)}`,
  ]);
  return `<section class="card admin-policy-card admin-wecom-rule-card" aria-labelledby="wecom-group-rules-title">
    <div class="admin-card-heading"><div><h2 id="wecom-group-rules-title">企微授权群规则</h2><p class="muted">默认停用；保存参数不启用规则。工作时间只约束自动外发；已提交不是已送达。</p></div>
    ${button(ctx, store.snapshot ? "刷新设置与判定" : "读取授权群规则", "admin-wecom-rules-read", {disabled: busy, disabledReason: "正在处理请求"})}</div>
    ${store.error ? notice(ctx, store.error, "warning") : ""}
    ${store.conflicted ? notice(ctx, "配置已有更新，本次未保存。草稿已保留；请先复制需要保留的内容，再刷新载入最新版本。", "warning") : ""}
    ${store.snapshot && !entries.length ? notice(ctx, "没有已核实的企微规则授权路由。") : ""}
    ${entry?.inventory_source === "group-test-csv" ? notice(ctx, entry.test_quote_configured
      ? "当前只查本群 CSV 样本库存。首查规则启用后，符合条件的新求购会按下方设置引用回复，可选随后单独 @ 求购人。"
      : "当前只查本群 CSV 样本库存。结果引用求购原消息，只有工作台预览，不发送。") : ""}
    ${entry?.inventory_source === "group_message" ? notice(ctx, "当前只匹配本群商品帖形成的商家自报货源，不查询其他库存；请核对原帖和实时可售情况。自动回复仍须满足现有启用设置及发送门禁。") : ""}
    ${store.snapshot?.alliance_onsale?.enabled ? notice(ctx, `联盟在架回查：全量镜像 ${escape(ctx, String(store.snapshot.alliance_onsale.pool?.total_rows ?? 0))} 条 · ${store.snapshot.alliance_onsale.pool?.available ? "已导出" : "导出异常"} · ${store.snapshot.alliance_onsale.pool?.complete ? "覆盖完整" : "覆盖不完整"}${store.snapshot.alliance_onsale.pool?.last_error ? ` · ${escape(ctx, store.snapshot.alliance_onsale.pool.last_error)}` : ""}。仅推荐发布到本群的商品，回复受本群「求购自动回复」开关与工作时间约束。`) : ""}
    ${entry ? `${select(ctx, "授权路由", "rule_route", options, store.route, `data-action="admin-input" data-draft="wecom-rules"${busy ? " disabled" : ""}`)}
      <form class="admin-wecom-rule-form">
        ${entry.window_only ? `<p class="admin-help">仅设置本群的工作时段；不改变收件、成交播报、求购自动回复开关或样本货源规则。</p>
        <div class="admin-field-grid">${["work_start", "work_end"].map((name) => field(ctx, WECOM_RULE_FIELDS[name], name, store.draft[name], {required: true, disabled, draft: "wecom-rules"})).join("")}</div>` : `
        <div class="admin-field-grid">${Object.entries(WECOM_RULE_FIELDS).map(([name, label]) => field(ctx, label, name, store.draft[name], {type: name.startsWith("work_") ? "text" : "number", required: true, min: name.startsWith("work_") ? undefined : 1, disabled, draft: "wecom-rules"})).join("")}</div>
        ${entry.inventory_source ? `${select(ctx, "引用回复时是否 @ 求购人", "purchase_reply_mention",
          [{value: "false", label: "否"}, {value: "true", label: "是"}], String(store.draft.purchase_reply_mention === true || store.draft.purchase_reply_mention === "true"),
          `data-action="admin-input" data-draft="wecom-rules"${disabled ? " disabled" : ""}`)}
          <p class="admin-help">选是：先引用回复，引用提交成功后再单独 @ 原求购人。两步分别记录；结果不明或失败不自动补发。选否：只引用回复。保存不会发送历史消息。</p>` : ""}
        ${entry.reply_text ? `<p class="admin-help">群参数 v${escape(ctx, entry.settings_version)}。分群覆盖使用普通正文，不用占位符；每份新文案最多 ${WECOM_REPLY_LIMIT} 字。切换来源只更新草稿，保存后生效。</p>` : ""}
        <div class="admin-field-grid">${renderRuleCopy(ctx, entry, store, disabled)}</div>`}
        ${editable ? button(ctx, "保存参数（不启用）", "admin-wecom-rules-save", {className: "primary", disabled: busy || store.conflicted, disabledReason: store.conflicted ? "请载入最新版本" : "正在处理请求"}) : ""}
      </form>
      ${entry.window_only ? "" : `<div class="admin-wecom-rule-toggles">${list(store.snapshot.rules).filter((rule) => Object.hasOwn(WECOM_RULE_LABELS, rule)).map((rule) => {
        const active = entry.activation?.[rule];
        return `<div><strong>${WECOM_RULE_LABELS[rule]}</strong> · ${active?.enabled ? `已启用 · 起点 ${time(ctx, active.activated_at)}` : "已停用"}
          ${editable ? button(ctx, active?.enabled ? "停用" : "从现在启用", "admin-wecom-rules-activate", {data: {rule, enabled: String(!active?.enabled)}, disabled: busy, disabledReason: "正在处理请求"}) : ""}</div>`;
      }).join("")}</div>
      ${table(ctx, ["原生消息 / 事件", "求购商户", "来源时间", "状态", "判定依据 / 时间", "引用回复证据", "本群匹配原帖", "首次结果回复 / 回执", "同日到货 / 回执", "联盟在架回查 / AI 推荐"], rows, "该路由暂无求购规则判定")}
      <h3>新卖家首台未成交提醒</h3>
      ${table(ctx, ["卖家", "首帖", "触发原帖", "北京时间自然日 / 窗口", "状态 / 未发原因", "证据缺项 / 离线回执"], sellerRows, "该路由暂无新卖家提醒记录")}`}` : ""}
  </section>`;
}

function renderAllianceCheck(ctx, check) {
  if (!check) return "—";
  const candidates = list(check.candidates).map((candidate) =>
    `<div>${escape(ctx, candidate.id)} · ${escape(ctx, candidate.title)}<span class="admin-cell-meta">¥${escape(ctx, String(candidate.price))}</span></div>`).join("");
  return `${escape(ctx, ALLIANCE_CHECK_LABELS[check.state] ?? check.state)}<span class="admin-cell-meta">${time(ctx, check.checked_at)}</span>${candidates || "—"}${check.recommendation?.text ? `<span class="admin-cell-meta">${escape(ctx, check.recommendation.text)}</span>` : ""}`;
}

async function useWecomRules(ctx, action, element) {
  const store = ruleState(ctx);
  if (!["admin", "operator"].includes(ctx.session?.role) || store.busy) return;
  const entry = list(store.snapshot?.routes).find((item) => groupSendKey(item.route) === store.route);
  if (action !== "admin-wecom-rules-read" && (!entry || !admin(ctx) || mobile())) return;
  let request = null;
  if (action === "admin-wecom-rules-save") {
    if (store.conflicted || !element.closest("form")?.reportValidity()) return;
    const settings = {...store.draft};
    for (const key of Object.keys(WECOM_RULE_FIELDS).filter((key) => !key.startsWith("work_"))) settings[key] = Number(settings[key]);
    if (Object.hasOwn(settings, "purchase_reply_mention")) settings.purchase_reply_mention = settings.purchase_reply_mention === true || settings.purchase_reply_mention === "true";
    request = ["/settings", entry.window_only ? {route: entry.route, work_window: {
      work_start: settings.work_start, work_end: settings.work_end}, expected_version: entry.settings_version} : {route: entry.route, settings, ...(store.modes ? {reply_modes: {...store.modes},
      expected_version: entry.settings_version, expected_global_version: store.editGlobalVersion} : {})}];
  } else if (action === "admin-wecom-rules-activate" && Object.hasOwn(WECOM_RULE_LABELS, element.dataset.rule)) {
    request = ["/activation", {route: entry.route, rule: element.dataset.rule, enabled: element.dataset.enabled === "true"}];
  }
  if (!request && action !== "admin-wecom-rules-read") return;
  store.busy = true;
  store.error = "";
  ctx.render();
  try {
    if (request) {
      const [suffix, body] = request;
      const saved = await ctx.api(WECOM_RULE_PATH + suffix, {method: "PUT", body});
      if (suffix === "/settings") {
        Object.assign(entry, saved);
        selectRuleRoute(store, store.route);
        ctx.toast("规则参数已保存；启用状态未改变。");
      } else {
        entry.activation = saved.activation;
        ctx.toast("已更新当前规则启用状态；不会回放旧消息。");
      }
    } else {
      store.snapshot = await ctx.api(WECOM_RULE_PATH);
      const routes = list(store.snapshot?.routes);
      const selected = routes.find((item) => groupSendKey(item.route) === store.route) || routes[0];
      selectRuleRoute(store, selected ? groupSendKey(selected.route) : "");
    }
  } catch (error) {
    if (request?.[0] === "/settings" && error.status === 409) store.conflicted = true;
    else store.error = error.message || "未能确认规则操作，请刷新核对。";
  } finally {
    store.busy = false;
    ctx.render();
  }
}

function renderTagContacts(ctx) {
  if (!admin(ctx) || mobile() || !environment(ctx).connected || environment(ctx).synthetic) return "";
  const store = groupInviteSyncState(ctx);
  const draft = store.tagDraft;
  const snapshot = store.snapshot;
  const schedule = snapshot?.tag_schedule;
  const active = schedule?.enabled === true;
  const job = snapshot?.tag_sync || schedule?.last_run;
  const stats = job?.stats;
  const busy = Boolean(store.tagBusy || schedule?.running || job?.running || store.busy);
  const accounts = list(snapshot?.values?.accounts).filter(account => account.enabled && account.binding_user_id);
  const accountLabel = binding => {
    const account = list(snapshot?.values?.accounts).find(item => item.binding_user_id === binding);
    return account?.name ? `${account.name} · ${binding}` : binding;
  };
  const unavailable = Object.keys(draft?.accounts || {}).filter(binding => !accounts.some(account => account.binding_user_id === binding));
  const options = {draft: "tag-contacts", disabled: busy || active};
  const ready = snapshot?.cookie_set && Object.keys(draft?.accounts || {}).length && !store.dirty && !store.conflicted;
  const canWrite = ready && job?.ok && job.action === "preview" && job.version === store.version && !store.tagDirty && Boolean(draft?.target.trim());
  const summary = stats ? `<div class="admin-history" role="status">
    <strong>${job.action === "preview" ? "预览完成，尚未写入" : "已写入并核对"} · ${stats.rows} 行</strong>
    <p>${escape(ctx, Object.entries(stats.tags).map(([label, count]) => `${label} ${count} 人`).join(" · "))}</p>
    ${stats.new_advisor_links ? `<p>${job.action === "preview" ? "拟新增" : "已新增"}顾问 ID 关联 ${stats.new_advisor_links} 个</p>` : ""}
    <p>微零好友已匹配 ${stats.matched} · 冲突 ${stats.conflict} · 待匹配 ${stats.unmatched}</p>
    ${stats.signup_matched !== undefined ? `<p>端内 UID 关联 ${stats.signup_matched} · 疑似已报名 ${stats.signup_reported} · 疑似未报名 ${stats.signup_not_reported} · 重名待核实 ${stats.signup_conflict} · 未匹配 ${stats.signup_unmatched}${stats.signup_needs_review ? ` · 待核实 ${stats.signup_needs_review}` : ""}</p>` : ""}
    <p>微伴提供 wm ID ${stats.weiban_wm ?? 0} · 关联后仍缺 wm ID ${stats.missing_wm ?? 0}</p>
    ${stats.unavailable_accounts?.length ? notice(ctx, `以下账号的好友列表暂不可用，已保留报名信息，后续同步会再次核对。${stats.unavailable_accounts.map(accountLabel).join("、")}`, "warning") : ""}
    ${stats.signup_conflict ? notice(ctx, "重名未自动关联端内 UID，请在飞书核对。", "warning") : ""}
    ${stats.signup_needs_review ? notice(ctx, `${stats.signup_needs_review} 条昵称或已关联 UID 暂无法核对，已标为待核实。`, "warning") : ""}
    ${stats.signup_unmatched ? notice(ctx, "未匹配到端内用户不等于未报名；请在端内报名表核对。", "warning") : ""}
    ${stats.missing_wm ? notice(ctx, "缺少 wm ID 的报名记录仍保留，external_userid 留空。", "warning") : ""}
    ${stats.created === undefined ? notice(ctx, "本次仅核对名单。填入飞书链接并重新预览后可写入。") : `<p>新增 ${stats.created} · 更新 ${stats.updated} · 无变化 ${stats.unchanged}</p>`}
    ${stats.new_fields?.length ? notice(ctx, `${job.action === "preview" ? "确认后将补充" : "已补充"}字段 ${stats.new_fields.join("、")}`) : ""}
    ${stats.unmapped ? notice(ctx, `${stats.unmapped} 条跟进员工未能对应到所选账号，不跨账号按昵称补绑。已关联的 ID 会保留。`, "warning") : ""}
    ${stats.missing_id ? notice(ctx, `${stats.missing_id} 条缺少微伴客户 ID，按标签分开保留，改名后可能新增。`, "warning") : ""}
  </div>` : "";
  return `<section class="card admin-policy-card" aria-labelledby="tag-contacts-title">
    <div class="admin-card-heading"><div><h2 id="tag-contacts-title">二群、三群报名名单（微伴标签名单）</h2>
      <p class="muted">任一标签命中即入表，按客户累计报名来源。首次按唯一微信昵称关联好友和小程序登录用户，之后按已关联的 ID 核对，改名不换绑。只同步名单，不打标、不拉群。</p></div>
      ${button(ctx, snapshot ? "刷新状态" : "读取账号", "admin-tag-contacts-read", {disabled: store.tagBusy || store.busy || store.dirty, disabledReason: "请先保存账号配置"})}</div>
    ${store.tagError ? notice(ctx, store.tagError, "warning") : ""}
    ${!ready ? notice(ctx, "沿用「群邀请同步」已保存的微伴接入和已启用的绑定账号。无需开启群邀请同步。") : ""}
    ${schedule ? `<div class="admin-automation-toggle"><div><strong>${active ? `每 ${schedule.interval_minutes} 分钟自动更新` : "定时同步未开启"}</strong>
      <p class="muted">最近成功 ${time(ctx, schedule.last_success_at)} · 下次同步 ${time(ctx, schedule.next_run_at)}</p></div>
      ${active ? button(ctx, "暂停定时同步", "admin-tag-contacts-pause", {disabled: store.busy || store.tagBusy, disabledReason: "正在处理请求"}) : ""}</div>` : ""}
    ${draft ? `<form data-admin-form="tag-contacts">
      <div class="admin-field-grid">
        <label class="field admin-field"><span>微伴企业标签</span><textarea name="tags" rows="4" required maxlength="10200" data-action="admin-input" data-draft="tag-contacts" placeholder="每行一个标签名或标签 ID"${options.disabled ? " disabled" : ""}>${escape(ctx, draft.tags)}</textarea></label>
        ${field(ctx, "飞书报名表链接", "target", draft.target, {...options, type: "url", maxlength: 2048, hint: "复制带 table 参数的专用数据表链接。留空可先核对名单。"})}
        ${field(ctx, "自动更新间隔", "interval_minutes", draft.interval_minutes, {...options, type: "number", min: 5, max: 1440, step: 1, required: true, unit: "分钟", hint: "工作台后端运行时生效，重启后自动恢复。"})}
      </div>
      <h3>核对客户的企微账号</h3>
      <p class="admin-help">按绑定 ID 核验并读取每个勾选账号的好友。顾问首次用微伴员工名和微零登录昵称唯一匹配，写入成功后固定两边的 ID。工作台账号名只用于展示。</p>
      ${unavailable.length ? notice(ctx, "以下账号尚未在同步配置中启用。可先同步微伴报名名单，账号接入后再补好友信息。", "warning") : ""}
      ${unavailable.map(binding => `<label class="admin-checkbox"><input type="checkbox" checked name="choose" data-action="admin-input" data-draft="tag-contacts" value="${escape(ctx, binding)}"${options.disabled ? " disabled" : ""}>${escape(ctx, accountLabel(binding))}</label>`).join("")}
      <div class="admin-field-grid">${accounts.map(account => {
        const binding = account.binding_user_id;
        const checked = Object.hasOwn(draft.accounts, binding);
        return `<label class="admin-checkbox"><input type="checkbox" name="choose" data-action="admin-input" data-draft="tag-contacts" value="${escape(ctx, binding)}"${checked ? " checked" : ""}${options.disabled ? " disabled" : ""}>${escape(ctx, accountLabel(binding))}</label>`;
      }).join("")}</div>
      ${job?.running || schedule?.running ? notice(ctx, job?.action === "preview" ? "正在核对名单，请稍候。" : "正在同步名单。暂停定时后本轮仍会完成。") : ""}
      ${job?.error ? notice(ctx, job.error, "warning") : ""}
      ${store.tagDirty && stats ? notice(ctx, "同步范围已调整，请重新预览。") : summary}
      <footer class="admin-card-footer"><span class="muted">${active ? "暂停后可修改配置，已报名客户会保留。" : "仅更新名单列，保留手工列和历史报名记录。"}</span><div class="actions">
        ${active ? button(ctx, "立即同步一次", "admin-tag-contacts-run", {disabled: busy || !ready, disabledReason: "请检查已保存账号，或等待当前同步完成"}) : `
          ${button(ctx, "预览名单", "admin-tag-contacts-preview", {disabled: busy || !ready, disabledReason: "请先读取已保存的微伴和企微账号配置"})}
          ${button(ctx, "仅写入本次", "admin-tag-contacts-write", {disabled: busy || !canWrite, disabledReason: "请先填写飞书链接并预览名单"})}
          ${button(ctx, "写入飞书并开启定时", "admin-tag-contacts-enable", {className: "primary", disabled: busy || !canWrite, disabledReason: "请先填写飞书链接并预览名单"})}`}
      </div></footer>
    </form>` : ""}
  </section>`;
}

async function useTagContacts(ctx, action, element) {
  const store = groupInviteSyncState(ctx);
  if (!admin(ctx) || mobile() || store.busy || store.tagBusy) return;
  const draft = store.tagDraft;
  const command = action.slice("admin-tag-contacts-".length);
  const schedule = store.snapshot?.tag_schedule;
  const submit = ["preview", "write", "enable"].includes(command);
  const write = command === "write" || command === "enable";
  if (command !== "pause" && store.dirty) return;
  if (submit && (!draft || !element.closest("form")?.reportValidity() || (write && (store.tagDirty || !draft.target.trim())))) return;
  store.tagBusy = true;
  store.tagError = "";
  ctx.render();
  try {
    if (command === "read") {
      applyGroupInviteSync(store, await ctx.api(GROUP_INVITE_SYNC_PATH));
    } else {
      const body = {action: command, expected_version: store.version, schedule_version: schedule?.version};
      if (submit) Object.assign(body, {target: draft.target.trim(), interval_minutes: Number(draft.interval_minutes),
        tags: draft.tags.split(/[\n,，]+/).map(tag => tag.trim()).filter(Boolean), accounts: draft.accounts});
      if (write) body.preview_id = store.snapshot.tag_sync?.id;
      const response = await ctx.api(`${GROUP_INVITE_SYNC_PATH}/tag-contacts`, {method: "POST", body});
      if (command === "pause") {
        store.snapshot.tag_schedule = (await ctx.api(GROUP_INVITE_SYNC_PATH)).tag_schedule;
        ctx.toast("已暂停报名名单定时同步");
        return;
      }
      store.snapshot.tag_sync = response;
      store.tagDirty = false;
    }
    ctx.render();
    for (let attempt = 0; attempt < 60 && (store.snapshot.tag_sync?.running || store.snapshot.tag_schedule?.running); attempt += 1) {
      await new Promise(resolve => setTimeout(resolve, 2000));
      if (groupInviteSyncState(ctx) !== store) return;
      const result = await ctx.api(GROUP_INVITE_SYNC_PATH);
      store.snapshot.tag_sync = result.tag_sync;
      store.snapshot.tag_schedule = result.tag_schedule;
      if (result.version !== store.version) store.conflicted = true;
    }
  } catch (error) {
    store.tagError = error.message || "未能核对名单同步状态，请刷新后确认。";
  } finally {
    store.tagBusy = false;
    ctx.render();
  }
}

function renderGroupInviteSync(ctx) {
  if (!["admin", "operator"].includes(ctx.session?.role)) return "";
  const store = groupInviteSyncState(ctx);
  const editable = admin(ctx) && !mobile();
  const busy = groupInviteSyncBusy(store);
  const snapshot = store.snapshot;
  const draft = store.draft;
  const conflict = store.conflicted || Boolean(draft && snapshot && store.version !== snapshot.version);
  const cookieHint = snapshot?.cookie_set
    ? `已保存 ${escape(ctx, snapshot.cookie_masked)}；留空保持不变`
    : "未配置：先粘贴微伴 Cookie 再启用";
  const last = snapshot?.last_run || null;
  const runSummary = last?.ok && last.stats
    ? `共 ${last.stats.rows ?? "?"} 行：已匹配 ${last.stats.matched ?? 0} / 冲突 ${last.stats.conflict ?? 0} / 待匹配 ${last.stats.unmatched ?? 0}；新增 ${last.stats.created ?? 0}，更新 ${last.stats.updated ?? 0}，无变化 ${last.stats.unchanged ?? 0}`
    : "";
  const runIssues = last?.ok && last.stats
    ? [...list(last.stats.errors), ...list(last.stats.accounts).filter((account) => !account.ok).map((account) => `账号 ${account.name}：${account.error}`),
       ...list(last.stats.groups).filter((group) => !group.ok).map((group) => `群「${group["群名称"] || group["微伴标签名"]}」：${group.error}`)]
    : [];
  const disabled = busy || !editable;
  const draftAttributes = `data-action="admin-input" data-draft="group-invite-sync"${disabled ? " disabled" : ""}`;
  const accountCards = draft ? draft.accounts.map((account, index) => {
    const testResult = store.testResults?.[index];
    const testError = store.testErrors?.[index];
    return `<article class="admin-group-invite-account">
      <div class="admin-card-heading"><div><h3>账号 ${index + 1}</h3><p class="muted">多台电脑各自登录企微时，分别添加一个账号；按顺序写入，先写入的 user_id 优先。</p></div>
    <label class="admin-toggle-label"><input class="admin-toggle" name="account_${index}_enabled" type="checkbox" data-action="admin-input" data-draft="group-invite-sync"${account.enabled ? " checked" : ""}${disabled ? " disabled" : ""}><span>${account.enabled ? "启用" : "停用"}</span></label></div>
      <div class="admin-field-grid">
        ${field(ctx, GROUP_INVITE_SYNC_ACCOUNT_FIELDS.name, `account_${index}_name`, account.name, {required: true, maxlength: 100, disabled, draft: "group-invite-sync"})}
        ${field(ctx, GROUP_INVITE_SYNC_ACCOUNT_FIELDS.base_url, `account_${index}_base_url`, account.base_url, {required: true, maxlength: 500, disabled, draft: "group-invite-sync"})}
        ${field(ctx, GROUP_INVITE_SYNC_ACCOUNT_FIELDS.client_id, `account_${index}_client_id`, account.client_id, {type: "number", required: true, min: 1, max: 9999, disabled, draft: "group-invite-sync"})}
        ${field(ctx, GROUP_INVITE_SYNC_ACCOUNT_FIELDS.binding_user_id, `account_${index}_binding_user_id`, account.binding_user_id, {maxlength: 32, disabled, draft: "group-invite-sync", hint: "填了之后每次按 11035 探测当前 client_id，漂移自动找回；留空只用上面 client_id。"})}
        ${field(ctx, "单账号请求超时（秒）", `account_${index}_timeout_seconds`, account.timeout_seconds ?? 5, {type: "number", required: true, min: 1, max: 30, step: 1, disabled, draft: "group-invite-sync", hint: "上游暂不可用时缩短等待时间。"})}
      </div>
      <div class="admin-row-actions">${editable ? button(ctx, "移除账号", "admin-group-invite-sync-remove-account", {className: "ghost admin-warning-text", disabled: busy, data: {index}}) : ""}${button(ctx, "测试连接", "admin-group-invite-sync-test", {disabled: busy, disabledReason: "正在处理请求", data: {index}})}
        ${testResult ? `${testResult.ok ? ctx.badge(`探测成功 · client ${testResult.client_id} · ${testResult.user_id}${testResult.username ? ` · ${testResult.username}` : ""}`, "brand") : ctx.badge(testResult.error, "warning")}` : testError ? ctx.badge(testError, "warning") : ""}</div>
    </article>`;
  }).join("") : "";
  const runBlock = last ? `<section class="admin-group-invite-run">
    <div class="admin-card-heading"><div><h3>最近执行</h3><p class="muted">${escape(ctx, runSummary)}</p></div>${last.ok ? ctx.badge("成功", "brand") : ctx.badge("失败", "warning")}</div>
    <p class="admin-help">${time(ctx, last.started_at)} · ${escape(ctx, last.trigger || "—")}${last.error ? ` · ${escape(ctx, last.error)}` : ""}</p>
    ${runIssues.length ? `<div class="admin-history">${runIssues.slice(0, 5).map((issue) => `<p>${escape(ctx, issue)}</p>`).join("")}${runIssues.length > 5 ? `<p>另有 ${runIssues.length - 5} 条，见执行日志。</p>` : ""}</div>` : ""}
  </section>` : "";
  const nextRun = snapshot?.next_run_at ? `<span class="muted">下次定时：${time(ctx, snapshot.next_run_at)}${snapshot.running ? " · 正在执行" : ""}</span>` : `<span class="muted">${snapshot?.values?.enabled ? "等待执行" : "未启用"}</span>`;
  return `<section class="card admin-policy-card admin-group-invite-sync-card" aria-labelledby="group-invite-sync-title">
    <div class="admin-card-heading"><div><h2 id="group-invite-sync-title">群邀请同步（数据底座）</h2><p class="muted">独立开关；按间隔把微伴标签客户与 WeLing 群成员/好友按微信昵称关联写回飞书。本轮只做数据同步，不执行拉人。</p></div>
    ${button(ctx, snapshot ? "刷新状态" : "读取配置", "admin-group-invite-sync-read", {disabled: busy, disabledReason: "正在处理请求"})}</div>
    ${store.error ? notice(ctx, store.error, "warning") : ""}
    ${conflict ? notice(ctx, "配置已有更新，本次未保存。草稿已保留；请刷新载入最新版本。", "warning") : ""}
    ${snapshot && !draft ? notice(ctx, "配置读取失败，请刷新重试。", "warning") : ""}
    ${!snapshot ? notice(ctx, "飞书群配置表维护「群名称 / 微伴标签名 / WeLing conversation_id / 启用」；程序按表内启用行逐群同步，并自动用 11038 回填 conversation_id。", "brand") : ""}
    ${draft ? `<form class="admin-group-invite-sync-form" data-admin-form="group-invite-sync">
      <div class="admin-automation-toggle"><div><label for="admin-group-invite-sync-enabled">自动拉人数据同步</label><p class="muted">开启后按下方间隔自动执行；关闭后停表不删数据。</p></div><label class="admin-toggle-label"><input id="admin-group-invite-sync-enabled" class="admin-toggle" name="enabled" type="checkbox" data-action="admin-input" data-draft="group-invite-sync"${draft.enabled ? " checked" : ""}${disabled ? " disabled" : ""}><span>${draft.enabled ? "启用" : "停用"}</span></label></div>
      <div class="admin-field-grid">
        ${field(ctx, "同步间隔", "interval_minutes", draft.interval_minutes, {type: "number", required: true, min: 5, max: 1440, step: 1, unit: "分钟", disabled, draft: "group-invite-sync", hint: "后台线程按此间隔执行；工作台关闭时同步停止。"})}
        ${field(ctx, "微伴 Cookie", "cookie", draft.cookie, {type: "password", autocomplete: "off", maxlength: 20000, disabled, draft: "group-invite-sync", hint: cookieHint})}
      </div>
      <div class="admin-rule"></div>
      <h3>WeLing 账号组</h3>
      ${accountCards || empty(ctx, "尚未配置 WeLing 账号", "点击「新增账号」添加本机或局域网其他电脑的 WeLing ExecCommand 地址。")}
      ${editable ? button(ctx, "新增账号", "admin-group-invite-sync-add-account", {disabled: busy, disabledReason: "正在处理请求"}) : ""}
      <p class="admin-help">群与标签映射在飞书「自动拉人群配置」表维护；程序对每个启用行按标签拉微伴客户，再按群名称自动识别 conversation_id。</p>
      <footer class="admin-card-footer"><span class="muted">${nextRun}</span><div class="actions">${button(ctx, "立即执行一次", "admin-group-invite-sync-run", {className: "secondary admin-desktop-write", disabled: busy || conflict || !snapshot || !draft.enabled, disabledReason: busy ? "正在处理请求" : "请先保存并启用配置"})}${editable ? button(ctx, "保存配置", "admin-group-invite-sync-save", {className: "primary admin-desktop-write", disabled: busy || conflict, disabledReason: busy ? "正在处理请求" : conflict ? "请载入最新版本" : "正在处理请求"}) : ""}</footer>
    </form>${runBlock}` : ""}
  </section>${renderTagContacts(ctx)}`;
}

async function useGroupInviteSync(ctx, action, element) {
  const store = groupInviteSyncState(ctx);
  if (!["admin", "operator"].includes(ctx.session?.role)) return;
  if (action === "admin-group-invite-sync-read") {
    if (store.busy) return;
    store.busy = true;
    store.error = "";
    ctx.render();
    try {
      applyGroupInviteSync(store, await ctx.api(GROUP_INVITE_SYNC_PATH));
    } catch (error) {
      store.error = error.message || "暂时无法读取群邀请同步配置。";
    } finally {
      store.busy = false;
      ctx.render();
    }
    return;
  }
  const draft = store.draft;
  if (!draft) return;
  if (action === "admin-group-invite-sync-test") {
    const index = Number(element.dataset.index);
    const account = draft.accounts[index];
    if (!account || store.busy) return;
    store.busy = true;
    store.testResults ||= {};
    store.testErrors ||= {};
    delete store.testResults[index];
    store.testErrors[index] = "";
    ctx.render();
    try {
      store.testResults[index] = await ctx.api(GROUP_INVITE_SYNC_PATH + "/test-account", {
        method: "POST",
        body: {
          name: String(account.name || "").trim(),
          base_url: String(account.base_url || "").trim(),
          client_id: Number(account.client_id),
          binding_user_id: String(account.binding_user_id || "").trim(),
          enabled: account.enabled !== false,
          weiling_timeout_seconds: Number(account.timeout_seconds ?? 5),
        },
      });
    } catch (error) {
      store.testErrors[index] = error.message || "测试失败";
    } finally {
      store.busy = false;
      ctx.render();
    }
    return;
  }
  if (!admin(ctx) || mobile()) return;
  if (action === "admin-group-invite-sync-add-account") {
    draft.accounts.push({name: "", base_url: "http://127.0.0.1:8060/api/client/ExecCommand", client_id: "2", binding_user_id: "", enabled: true});
    store.dirty = true;
    ctx.render();
    return;
  }
  if (action === "admin-group-invite-sync-remove-account") {
    const index = Number(element.dataset.index);
    if (Number.isInteger(index) && index >= 0) {
      draft.accounts.splice(index, 1);
      store.dirty = true;
      ctx.render();
    }
    return;
  }
  if (action === "admin-group-invite-sync-save") {
    const form = element.closest("form");
    if (store.conflicted || !form?.reportValidity()) return;
    store.busy = true;
    store.error = "";
    ctx.render();
    try {
      const body = {
        enabled: draft.enabled === true,
        interval_minutes: Number(draft.interval_minutes),
        weibang_cookie: String(draft.cookie || "").trim(),
        accounts: draft.accounts.map((account) => ({
          name: String(account.name || "").trim(),
          base_url: String(account.base_url || "").trim(),
          client_id: Number(account.client_id),
          binding_user_id: String(account.binding_user_id || "").trim(),
          enabled: account.enabled !== false,
          weiling_timeout_seconds: Number(account.timeout_seconds ?? 5),
        })),
        expected_version: store.version,
        reason: "管理员在自动化策略页调整群邀请同步配置",
      };
      applyGroupInviteSync(store, await ctx.api(GROUP_INVITE_SYNC_PATH + "/settings", {method: "PUT", body}));
      ctx.toast("群邀请同步配置已保存；调度线程按新间隔执行。");
    } catch (error) {
      if (error.status === 409) {
        store.conflicted = true;
        try { applyGroupInviteSync(store, await ctx.api(GROUP_INVITE_SYNC_PATH)); } catch {}
      } else {
        store.error = error.message || "保存失败，请核对后重试。";
      }
    } finally {
      store.busy = false;
      ctx.render();
    }
    return;
  }
  if (action === "admin-group-invite-sync-run") {
    if (store.busy) return;
    store.busy = true;
    store.error = "";
    ctx.render();
    try {
      await ctx.api(GROUP_INVITE_SYNC_PATH + "/run", {method: "POST", body: {}});
      ctx.toast("已提交执行；结果稍后显示在最近执行记录，可刷新状态查看。");
    } catch (error) {
      store.error = error.message || "提交执行失败。";
    } finally {
      store.busy = false;
      ctx.render();
    }
    return;
  }
}

function renderGroupInvite(ctx) {
  if (!["admin", "operator"].includes(ctx.session?.role)) return "";
  const store = groupInviteState(ctx);
  const editable = admin(ctx) && !mobile();
  const busy = groupInviteBusy(store);
  const snapshot = store.snapshot;
  const draft = store.draft;
  const conflict = store.conflicted || Boolean(draft && snapshot && store.version !== snapshot.version);
  const last = snapshot?.last_run || null;
  const daily = snapshot?.daily || {};
  const runSummary = last?.ok && last.stats
    ? `候选 ${last.stats.candidates ?? 0}：已在群 ${last.stats.invited_ok ?? 0} / 待确认 ${last.stats.pending_confirm ?? 0} / 已在群跳过 ${last.stats.already_in_group ?? 0} / 失败 ${last.stats.failed ?? 0}；11060 调用 ${last.stats.invite_calls ?? 0}，状态回写 ${last.stats.updated ?? 0}`
    : "";
  const runIssues = last?.ok && last.stats
    ? [...list(last.stats.errors), ...list(last.stats.plan)]
    : [];
  const disabled = busy || !editable;
  const runBlock = last ? `<section class="admin-group-invite-run">
    <div class="admin-card-heading"><div><h3>最近执行</h3><p class="muted">${escape(ctx, runSummary)}</p></div>${last.ok ? ctx.badge(last.dry_run ? "干跑完成" : "成功", "brand") : ctx.badge("失败", "warning")}</div>
    <p class="admin-help">${time(ctx, last.started_at)} · ${escape(ctx, last.trigger || "—")}${last.error ? ` · ${escape(ctx, last.error)}` : ""}</p>
    ${runIssues.length ? `<div class="admin-history">${runIssues.slice(0, 8).map((issue) => `<p>${escape(ctx, issue)}</p>`).join("")}${runIssues.length > 8 ? `<p>另有 ${runIssues.length - 8} 条，见执行日志。</p>` : ""}</div>` : ""}
  </section>` : "";
  const dailyText = `今日已用 ${daily.attempts ?? 0} / ${daily.limit ?? 100}${snapshot?.running ? " · 正在执行" : ""}`;
  const nextRun = snapshot?.next_run_at ? `<span class="muted">下次定时：${time(ctx, snapshot.next_run_at)}</span>` : "";
  const footerText = [nextRun, dailyText].filter(Boolean).join(" · ");
  return `<section class="card admin-policy-card admin-group-invite-sync-card" aria-labelledby="group-invite-title">
    <div class="admin-card-heading"><div><h2 id="group-invite-title">自动拉人（定时 + 手动）</h2><p class="muted">独立开关与间隔，和数据同步分开调度。按主表「待拉取/失败」行调用来源账号 11060 拉进群配置表对应群，并用 11040 复核后回写状态。</p></div>
    ${button(ctx, snapshot ? "刷新状态" : "读取配置", "admin-group-invite-read", {disabled: busy, disabledReason: "正在处理请求"})}</div>
    ${store.error ? notice(ctx, store.error, "warning") : ""}
    ${conflict ? notice(ctx, "配置已有更新，本次未保存。草稿已保留；请刷新载入最新版本。", "warning") : ""}
    ${snapshot && !draft ? notice(ctx, "配置读取失败，请刷新重试。", "warning") : ""}
    ${!snapshot ? notice(ctx, "账号组沿用上方「群邀请同步」的 WeLing 账号；候选行需先由同步补全微信 user_id 与 user_id来源账号。", "brand") : ""}
    ${draft ? `<form class="admin-group-invite-sync-form" data-admin-form="group-invite">
      <div class="admin-automation-toggle"><div><label for="admin-group-invite-enabled">自动拉人开关</label><p class="muted">开启后按下方间隔自动拉人；关闭后仍可干跑选人与手动拉人。</p></div><label class="admin-toggle-label"><input id="admin-group-invite-enabled" class="admin-toggle" name="enabled" type="checkbox" data-action="admin-input" data-draft="group-invite"${draft.enabled ? " checked" : ""}${disabled ? " disabled" : ""}><span>${draft.enabled ? "启用" : "停用"}</span></label></div>
      <div class="admin-field-grid">
        ${field(ctx, "拉人间隔", "interval_minutes", draft.interval_minutes, {type: "number", required: true, min: 5, max: 1440, step: 1, unit: "分钟", disabled, draft: "group-invite", hint: "独立于数据同步的定时节奏；到点自动执行一轮拉人，仍受单次/每日上限约束。"})}
        ${field(ctx, "单次上限", "run_limit", draft.run_limit, {type: "number", required: true, min: 1, max: 100, step: 1, unit: "人", disabled, draft: "group-invite", hint: "每次手动执行最多发起的 11060 拉人次数。"})}
        ${field(ctx, "每日上限", "daily_limit", draft.daily_limit, {type: "number", required: true, min: 1, max: 1000, step: 1, unit: "人", disabled, draft: "group-invite", hint: "按北京时间自然日累计 11060 调用次数，超限后当日不再拉人。"})}
      </div>
      <footer class="admin-card-footer"><span class="muted">${footerText}</span><div class="actions">${editable ? button(ctx, "干跑选人", "admin-group-invite-dry-run", {className: "secondary admin-desktop-write", disabled: busy || !snapshot, disabledReason: busy ? "正在处理请求" : "请先读取配置"}) : ""}${editable ? button(ctx, "立即拉人", "admin-group-invite-run", {className: "secondary admin-warning-text admin-desktop-write", disabled: busy || conflict || !snapshot || !draft.enabled, disabledReason: busy ? "正在处理请求" : conflict ? "请载入最新版本" : "请先保存并启用配置"}) : ""}${editable ? button(ctx, "保存配置", "admin-group-invite-save", {className: "primary admin-desktop-write", disabled: busy || conflict, disabledReason: busy ? "正在处理请求" : conflict ? "请载入最新版本" : "正在处理请求"}) : ""}</div></footer>
    </form>${runBlock}` : ""}
  </section>`;
}

async function useGroupInvite(ctx, action, element) {
  const store = groupInviteState(ctx);
  if (!["admin", "operator"].includes(ctx.session?.role)) return;
  if (action === "admin-group-invite-read") {
    if (store.busy) return;
    store.busy = true;
    store.error = "";
    ctx.render();
    try {
      applyGroupInvite(store, await ctx.api(GROUP_INVITE_PATH));
    } catch (error) {
      store.error = error.message || "暂时无法读取自动拉人配置。";
    } finally {
      store.busy = false;
      ctx.render();
    }
    return;
  }
  const draft = store.draft;
  if (!draft) return;
  if (!admin(ctx) || mobile()) return;
  if (action === "admin-group-invite-save") {
    const form = element.closest("form");
    if (store.conflicted || !form?.reportValidity()) return;
    store.busy = true;
    store.error = "";
    ctx.render();
    try {
      const body = {
        enabled: draft.enabled === true,
        interval_minutes: Number(draft.interval_minutes),
        run_limit: Number(draft.run_limit),
        daily_limit: Number(draft.daily_limit),
        expected_version: store.version,
        reason: "管理员在自动化策略页调整自动拉人配置",
      };
      applyGroupInvite(store, await ctx.api(GROUP_INVITE_PATH + "/settings", {method: "PUT", body}));
      ctx.toast("自动拉人配置已保存。");
    } catch (error) {
      if (error.status === 409) {
        store.conflicted = true;
        try { applyGroupInvite(store, await ctx.api(GROUP_INVITE_PATH)); } catch {}
      } else {
        store.error = error.message || "保存失败，请核对后重试。";
      }
    } finally {
      store.busy = false;
      ctx.render();
    }
    return;
  }
  if (action === "admin-group-invite-run" || action === "admin-group-invite-dry-run") {
    if (store.busy) return;
    store.busy = true;
    store.error = "";
    ctx.render();
    const dry = action === "admin-group-invite-dry-run";
    try {
      await ctx.api(GROUP_INVITE_PATH + "/run", {method: "POST", body: {dry_run: dry}});
      ctx.toast(dry ? "已提交干跑选人；结果稍后显示在最近执行记录。" : "已提交拉人执行；结果稍后显示在最近执行记录。");
    } catch (error) {
      store.error = error.message || "提交执行失败。";
    } finally {
      store.busy = false;
      ctx.render();
    }
    return;
  }
}

function renderPolicies(ctx) {
  if (ctx.session?.role === "reply_admin") return `${mobileNotice(ctx)}${heading(ctx, "自动化策略", "配置各场景的群内回复。")}${renderReplyConfiguration(ctx)}${renderReplyTemplates(ctx)}`;
  const policy = ctx.state.policies || {};
  const values = policy.values || {};
  const stored = policyDraft(ctx);
  const draft = stored.draft;
  const conflict = stored.conflicted || stored.version !== policy.version;
  const readonly = !admin(ctx) || mobile();
  const mutable = {draft: "policy", disabled: readonly, required: true};
  const history = [...list(policy.history)].reverse();
  const stateBadge = ctx.badge(values.automation_enabled ? "已启用" : "已停用", values.automation_enabled ? "brand" : "warning");
  const hourAttributes = `data-action="admin-input" data-draft="policy" required${readonly ? " disabled" : ""}`;
  const hourOptions = (start, count) => Array.from({length: count}, (_, index) => {
    const label = `${String(index + start).padStart(2, "0")}:00`;
    return {value: label, label};
  });
  return `${mobileNotice(ctx)}${heading(ctx, "自动化策略", "让自动化在明确的时间、频次与业务范围内运行。")}
    ${!admin(ctx) ? notice(ctx, "运营人员可以查看当前策略；修改与确认生效需要管理员身份。") : ""}
    ${conflict ? `<div class="admin-conflict notice">本次草稿基于 v${escape(ctx, stored.version)}，服务端当前为 v${escape(ctx, policy.version)}。草稿已保留，请核对最新策略后重新预览。${button(ctx, "载入最新策略", "admin-policy-reload", {className: "ghost"})}</div>` : ""}
    <div class="admin-policy-layout">
      <form class="card admin-policy-card" data-admin-form="policy">
        <div class="admin-card-heading"><div><h2>贸易群业务策略</h2><p class="muted">设置后续自动化判断与跟进方式。</p></div>${ctx.badge(`v${policy.version ?? "—"} · 已生效`, "brand")}</div>
        <div class="admin-automation-toggle"><div><label for="admin-automation-enabled">规则内自动执行</label><p class="muted">常规登记、匹配与跟进由系统推进；例外交由人工决定。</p></div><label class="admin-toggle-label"><input id="admin-automation-enabled" class="admin-toggle" name="automation_enabled" type="checkbox" data-action="admin-input" data-draft="policy"${draft.automation_enabled ? " checked" : ""}${readonly ? " disabled" : ""}><span>${draft.automation_enabled ? "启用" : "停用"}</span></label></div>
        <div class="admin-rule"></div>
        <div class="admin-field-grid">
          ${field(ctx, "消息合批间隔", "batch_seconds", draft.batch_seconds, {...mutable, type: "number", min: 0, max: 3600, step: 1, unit: "秒"})}
          ${field(ctx, "跟进间隔", "aggregate_minutes", draft.aggregate_minutes, {...mutable, type: "number", min: 0, max: 1440, step: "any", unit: "分钟"})}
        </div>
        <p class="admin-help">同一身份的连续消息按静默间隔合并。跟进前重新核对最新条件与可用货源。</p>
        <div class="admin-field-grid">
          ${select(ctx, "允许发送的开始时间", "followup_start_hour", hourOptions(0, 24), draft.followup_start_hour, hourAttributes)}
          ${select(ctx, "允许发送的结束时间", "followup_end_hour", hourOptions(1, 24), draft.followup_end_hour, hourAttributes)}
          ${field(ctx, "单事项每日跟进上限", "followup_daily_limit", draft.followup_daily_limit, {...mutable, type: "number", min: 1, max: 100, step: 1, unit: "次", hint: "按单个求购事项分别计算。"})}
          ${field(ctx, "连续无回应上限", "unanswered_limit", draft.unanswered_limit, {...mutable, type: "number", min: 1, max: 100, step: 1, unit: "次"})}
        </div>
        ${field(ctx, "当前执行范围", "scope", scopeText(ctx), {readonly: true})}
        <div class="admin-rule"></div>
        <p class="admin-help">新策略影响尚未提交的任务。已使用额度、已提交动作与待核对回执保留原记录。</p>
        <footer class="admin-card-footer"><span class="muted">仅管理员可修改策略</span>${button(ctx, "预览变更", "admin-policy-preview", {className: "primary admin-desktop-write", disabled: readonly || !policy.version, disabledReason: readonly ? "需要电脑端管理员身份" : "尚未读取策略版本"})}</footer>
      </form>
      <aside class="admin-policy-aside">
        <section class="card admin-context-card"><h2>生效范围</h2><p class="muted">版本 v${escape(ctx, policy.version ?? "—")} · ${stateBadge}</p><strong>贸易业务 · 全部已授权群</strong><p class="muted">${rowsFor(ctx, "accounts").length} 个接入账号 / ${rowsFor(ctx, "groups").length} 个群</p><div class="admin-rule"></div><strong>暂停依然有效</strong><p class="admin-help">事项、群、账号与全局的暂停共同约束自动动作；策略启用不会越过暂停范围。</p></section>
        <section class="card admin-context-card"><h2>最近修改</h2><p class="muted">每次生效保留前后值与修改人。</p>${historyContent(ctx, history.slice(0, 3))}${history.length ? button(ctx, "查看全部版本记录", "admin-policy-history", {className: "ghost"}) : ""}</section>
      </aside>
    </div>${renderReplyConfiguration(ctx)}${renderReplyTemplates(ctx)}`;
}

function directoryActions(ctx, kind, item) {
  const readonly = !admin(ctx);
  const isPaused = paused(ctx, kind, item.id);
  return `<div class="admin-row-actions">${button(ctx, "编辑档案", "admin-directory-edit", {className: "ghost admin-desktop-write", disabled: readonly, data: {kind, id: item.id}})}${button(ctx, isPaused ? "恢复" : "暂停", "admin-control", {className: `ghost admin-desktop-write${isPaused ? "" : " admin-warning-text"}`, disabled: readonly, data: {kind, id: item.id, paused: String(!isPaused)}})}</div>`;
}

function accountTable(ctx) {
  const rows = rowsFor(ctx, "accounts").map((item) => {
    const groups = rowsFor(ctx, "groups").filter((group) => accountIds(group).includes(item.id));
    const status = rangeState(ctx, "account", item);
    const env = environment(ctx);
    const source = env.connected ? syntheticItem(ctx, item) ? "原中台合成账号" : "原中台观测账号" : "本地演练账号";
    const connection = env.connected ? syntheticItem(ctx, item) ? "合成接入" : item.status === "observed" ? "已观察到消息" : item.status === "offline" ? "离线记录" : "接入状态未核实" : item.status === "offline" ? "模拟离线" : "模拟接入";
    return [`<strong>${escape(ctx, item.name || item.id)}</strong><span class="admin-cell-meta">${escape(ctx, item.id)} · ${source}</span>`, groups.map((group) => `${escape(ctx, group.id)} · ${escape(ctx, group.name)}`).join("<br>") || "尚未关联群", ctx.badge(connection, "neutral"), ctx.badge(status.label, status.tone), time(ctx, item.updated_at), directoryActions(ctx, "account", item)];
  });
  return `<section class="card admin-directory-card"><div class="admin-table-heading"><h2>接入账号</h2><p class="muted">账号负责接入，商户代表买卖双方身份；观测记录不代表当前在线。</p></div>${table(ctx, ["接入账号", "关联群", "接入状态", "自动化状态", "更新时间", "操作"], rows, "暂无接入账号记录")}</section>`;
}

function groupTable(ctx) {
  const rows = rowsFor(ctx, "groups").map((item) => {
    const members = list(item.member_ids).length ? item.member_ids : rowsFor(ctx, "merchants").filter((merchant) => list(merchant.groups).includes(item.id)).map((merchant) => merchant.id);
    const status = rangeState(ctx, "group", item);
    return [`<strong>${escape(ctx, item.name || item.id)}</strong><span class="admin-cell-meta">${escape(ctx, item.id)} · 关联账号 ${escape(ctx, accountIds(item).join("、") || "未提供")}</span>`, members.map((id) => escape(ctx, id)).join(" · ") || "暂无成员记录", `${members.length} 位商户`, ctx.badge(status.label, status.tone), button(ctx, "商户权限", "admin-permissions", {className: "ghost", data: {id: item.id}}), directoryActions(ctx, "group", item)];
  });
  return `<section class="card admin-directory-card"><div class="admin-table-heading"><h2>群与运行范围</h2><p class="muted">${environment(ctx).connected && !environment(ctx).synthetic ? "目录来自已观察到的消息，群关系不代表当前成员或货源授权。" : "暂停期间仍然接收并记录入站消息。"}</p></div>${table(ctx, ["群 / 接入账号", "商户关系", "成员", "运行状态", "可见范围", "操作"], rows, "暂无群档案记录")}</section>`;
}

function permissionMap(ctx) {
  const explicit = ctx.state.permissions || ctx.state.catalog?.permissions;
  return explicit && typeof explicit === "object" && !Array.isArray(explicit) ? explicit : null;
}

function permissionsFor(permissions, merchantId) {
  return Array.isArray(permissions?.[merchantId]) ? permissions[merchantId] : null;
}

function merchantTable(ctx) {
  const permissions = permissionMap(ctx);
  const rows = rowsFor(ctx, "merchants").map((item) => {
    const visible = permissionsFor(permissions, item.id);
    return [`<strong>${escape(ctx, item.name || item.id)}</strong><span class="admin-cell-meta">${escape(ctx, item.id)} · 独立业务身份</span>`, escape(ctx, merchantRole(item)), list(item.groups).map((id) => escape(ctx, displayName(ctx, "groups", id))).join("、") || "未关联", visible ? visible.map((id) => escape(ctx, id)).join("、") || "无可见范围" : "权限快照尚未提供", button(ctx, "编辑名称", "admin-directory-edit", {className: "ghost admin-desktop-write", disabled: !admin(ctx), data: {kind: "merchant", id: item.id}})];
  });
  return `<section class="card admin-directory-card"><div class="admin-table-heading"><h2>商户与成员</h2><p class="muted">商户身份与微信接入账号分别管理。</p></div>${table(ctx, ["商户", "业务身份", "关联群", "当前货源可见范围", "操作"], rows, "暂无商户档案记录")}</section>`;
}

const canReadPatrolMembers = (ctx) => ctx.session?.authenticated !== false && ["admin", "operator"].includes(ctx.session?.role);
const patrolIdentifier = (value) => typeof value === "string" && value.length > 0 && !/\s/.test(value);
const patrolRoute = (route) => route && GROUP_SEND_ADDRESS.every((field) => patrolIdentifier(route[field]))
  ? Object.fromEntries(GROUP_SEND_ADDRESS.map((field) => [field, route[field]])) : null;

function patrolMemberState(ctx) {
  const settings = ui(ctx);
  const session = ctx.session;
  if (settings.patrolMembers?.session !== session || settings.patrolMembers?.role !== session.role) {
    settings.patrolMembers = {session, role: session.role, groupId: "", selected: new Set(), query: ""};
  }
  return settings.patrolMembers;
}

const currentPatrolState = (ctx, store) => canReadPatrolMembers(ctx) && ctx.session === store.session
  && ctx.session.role === store.role && ctx.ui.admin?.patrolMembers === store;
const patrolCanEdit = (ctx, store) => currentPatrolState(ctx, store) && store.role === "admin" && !mobile()
  && Boolean(store.snapshot) && !store.busy && !store.stale;
const patrolHasChanges = (store) => Boolean(store.snapshot?.members.some((member) => member.employee !== store.selected.has(member.member_id)));
const patrolCanConfirm = (ctx, store) => patrolCanEdit(ctx, store) && (store.snapshot.version === 0
  || store.snapshot.members.some((member) => !member.confirmed) || patrolHasChanges(store));
const patrolSelectionText = (store) => `已勾选 ${store.selected.size} 人为员工${patrolHasChanges(store) ? " · 尚未保存" : ""}`;
const patrolSearchValue = (member) => `${member.nickname} ${member.member_id}`.toLowerCase();

function readPatrolSnapshot(value) {
  const route = patrolRoute(value?.route);
  if (value?.available !== true || !route || !patrolIdentifier(value.roster_revision) || !Number.isSafeInteger(value.version)
      || value.version < 0 || !Array.isArray(value.members) || (value.confirmed_at !== null && !Number.isSafeInteger(value.confirmed_at))) return null;
  const members = value.members;
  if (members.some((member) => !patrolIdentifier(member?.member_id) || typeof member.nickname !== "string"
      || typeof member.confirmed !== "boolean" || typeof member.employee !== "boolean" || member.employee && !member.confirmed)
      || new Set(members.map((member) => member.member_id)).size !== members.length) return null;
  return {route, members, roster_revision: value.roster_revision, version: value.version, confirmed_at: value.confirmed_at};
}

function applyPatrolSnapshot(store, snapshot) {
  store.route = snapshot.route;
  store.snapshot = snapshot;
  store.selected = new Set(snapshot.members.filter((member) => member.employee).map((member) => member.member_id));
  store.stale = false;
}

function clearPatrolMembers(store, route = null) {
  store.route = route;
  store.snapshot = null;
  store.selected.clear();
  store.query = "";
  store.stale = false;
}

function readPatrolGroups(entries) {
  if (!Array.isArray(entries)) throw new Error("invalid patrol group choices");
  const groups = new Map();
  for (const entry of entries) {
    const route = patrolRoute(entry?.route);
    if (!route?.group_id.startsWith("R:") || route.group_id.length <= 2 || typeof entry.name !== "string" || groups.has(route.group_id)) {
      throw new Error("unverified patrol group choice");
    }
    groups.set(route.group_id, {route, name: entry.name});
  }
  return groups;
}

function patrolScope(ctx, route) {
  return `<p class="admin-help admin-patrol-scope">群 ${escape(ctx, route.group_id)} · 接收账号 ${escape(ctx, route.account_id)} · 绑定 ${escape(ctx, route.binding_id)} · 作用域 ${escape(ctx, route.scope)}</p>`;
}

function renderPatrolMembers(ctx) {
  if (!canReadPatrolMembers(ctx)) return "";
  const globalEmployees = renderGlobalEmployees(ctx);
  if (groupWhitelistState(ctx).native || globalEmployeeState(ctx).snapshot?.configured === true) return globalEmployees;
  const store = patrolMemberState(ctx);
  const {snapshot, route, busy, feedback, groups, groupId} = store;
  const mobileView = mobile();
  const editable = patrolCanEdit(ctx, store);
  const groupOptions = groups ? [{value: "", label: "请选择群"}, ...[...groups.values()].map(({route: groupRoute, name}) => ({
    value: groupRoute.group_id, label: `${name ? `${name} · ` : ""}${groupRoute.group_id} · ${groupRoute.account_id} / ${groupRoute.binding_id}`,
  }))] : [];
  const query = store.query.trim().toLowerCase();
  const rows = list(snapshot?.members).map((member) => {
    const name = member.nickname || "未提供昵称";
    const search = patrolSearchValue(member);
    const status = member.confirmed ? ctx.badge(member.employee ? "已确认员工" : "已确认商户", member.employee ? "brand" : "neutral") : ctx.badge("待确认", "warning");
    return `<li data-patrol-member-search="${escape(ctx, search)}"${search.includes(query) ? "" : " hidden"}><label class="admin-checkbox"><input type="checkbox" data-action="admin-input" data-draft="patrol-member" value="${escape(ctx, member.member_id)}" aria-label="将 ${escape(ctx, name)}（${escape(ctx, member.member_id)}）标记为员工"${store.selected.has(member.member_id) ? " checked" : ""}${editable ? "" : " disabled"}><span>${escape(ctx, name)}<small class="admin-cell-meta">${escape(ctx, member.member_id)}</small></span></label>${status}</li>`;
  });
  const pending = list(snapshot?.members).filter((member) => !member.confirmed).length;
  const loading = busy === "groups" ? "正在读取可巡查群…" : busy === "read" ? "正在读取当前群成员…" : busy === "save" ? "正在确认巡查员工名单…" : "";
  const idle = !groups ? "尚未读取当前群成员。" : groupId ? "尚未读取所选群成员。"
    : groups.size ? "请选择当前模式下的群，再读取成员。" : "当前模式没有可巡查的白名单群。";
  const readLabel = groups ? snapshot ? "刷新所选群成员" : "读取所选群成员" : snapshot || feedback ? "刷新当前成员" : "读取当前成员";
  return `<section class="card admin-policy-card admin-patrol-card" aria-labelledby="admin-patrol-title" aria-busy="${Boolean(busy)}">
    <div class="admin-card-heading"><div><h2 id="admin-patrol-title">巡查员工名单</h2><p class="muted">仅核对已授权群的当前成员；与下方本地档案和商户业务身份无关。</p></div><div class="admin-heading-actions">
    ${groups ? button(ctx, "刷新可巡查群", "admin-patrol-members-groups", {disabled: busy, disabledReason: "正在处理请求"}) : ""}
    ${button(ctx, readLabel, "admin-patrol-members-read", {disabled: busy || groups && !groupId, disabledReason: busy ? "正在处理请求" : "请先选择群"})}</div></div>
    ${groups?.size ? select(ctx, "当前模式下可巡查的群", "patrol_group", groupOptions, groupId, `data-action="admin-input" data-draft="patrol-group"${busy ? " disabled" : ""}`) : ""}
    ${route ? patrolScope(ctx, route) : ""}
    <p class="admin-help" role="status">${loading || (!snapshot && !feedback ? idle : snapshot ? `${store.stale ? "上次读取" : "当前"} ${snapshot.members.length} 人 · ${pending} 人待确认 · ${snapshot.confirmed_at === null ? "名单尚未确认" : `最近确认 ${time(ctx, snapshot.confirmed_at)}`}` : "")}</p>
    ${feedback ? `<div role="status">${notice(ctx, feedback.text, feedback.tone)}</div>` : ""}
    ${snapshot ? `<p class="admin-help">勾选员工后确认名单；已确认的未勾选成员按商户巡查。新加入或重新入群的成员在确认前只待核实。</p>
      ${rows.length ? `${field(ctx, "按昵称或成员 ID 筛选", "patrol_member_query", store.query, {type: "search", autocomplete: "off", draft: "patrol-member-query"})}<ul class="admin-patrol-roster" aria-label="${store.stale ? "上次读取的群成员" : "当前群成员"}">${rows.join("")}</ul><p class="admin-help" role="status" data-patrol-search-status>${snapshot.members.some((member) => patrolSearchValue(member).includes(query)) ? "" : "没有匹配的成员。"}</p>` : `<p class="admin-help">${store.stale ? "上次读取未查到成员。" : "已核实当前群没有成员。"}</p>`}
      <footer class="admin-card-footer"><span class="muted" data-patrol-selection role="status">${patrolSelectionText(store)}</span>${store.role === "admin" && !mobileView ? button(ctx, "确认员工名单", "admin-patrol-members-confirm", {className: "primary admin-desktop-write", disabled: !patrolCanConfirm(ctx, store), disabledReason: store.stale ? "请先刷新当前成员" : "名单未变化或正在处理请求"}) : '<span class="muted">仅电脑端管理员可以确认名单。</span>'}</footer>` : ""}
  </section>${globalEmployees}`;
}

async function loadPatrolMembers(ctx, store, requested, listOnly) {
  if (!currentPatrolState(ctx, store) || store.busy) return;
  store.busy = listOnly ? "groups" : "read";
  store.feedback = null;
  ctx.render();
  try {
    const value = await ctx.api(requested ? `${PATROL_MEMBERS_PATH}?group_id=${encoded(requested.group_id)}` : PATROL_MEMBERS_PATH);
    if (!currentPatrolState(ctx, store)) return;
    if (Object.hasOwn(value ?? {}, "routes")) {
      const groups = readPatrolGroups(value.routes);
      if (!requested && (value.available !== false || value.route !== null || !Array.isArray(value.members) || value.members.length
          || value.roster_revision !== null || value.version !== 0 || value.confirmed_at !== null)) throw new Error("invalid unselected patrol roster");
      const previous = store.groups?.get(store.groupId)?.route;
      const current = groups.get(store.groupId)?.route;
      store.groups = groups;
      if (!current || !previous || groupSendKey(current) !== groupSendKey(previous)) store.groupId = "";
      if (!requested || !store.groupId) {
        clearPatrolMembers(store, store.groupId ? current : null);
        if (requested) store.feedback = {text: "所选群已不在当前巡查范围，请重新选择。", tone: "warning"};
        return;
      }
      const returned = patrolRoute(value.route);
      if ((value.available === true || value.route !== null) && (!returned || groupSendKey(returned) !== groupSendKey(requested))) {
        throw new Error("patrol roster route changed");
      }
    } else if (requested) throw new Error("missing patrol group choices");
    else { store.groups = undefined; store.groupId = ""; }
    const snapshot = readPatrolSnapshot(value);
    if (snapshot) applyPatrolSnapshot(store, snapshot);
    else {
      clearPatrolMembers(store, requested || patrolRoute(value?.route));
      store.feedback = {text: "当前企微群成员名单不可用；不会使用本地档案替代，请稍后刷新。", tone: "warning"};
    }
  } catch {
    if (!currentPatrolState(ctx, store)) return;
    if (!requested && store.groups) { store.groups = new Map(); store.groupId = ""; }
    clearPatrolMembers(store, store.groups?.get(store.groupId)?.route);
    store.feedback = {text: "未能读取当前企微群成员名单；请检查连接后刷新。", tone: "warning"};
  } finally {
    store.busy = "";
    if (currentPatrolState(ctx, store)) ctx.render();
  }
}

function reloadPatrolMembers(ctx, listOnly = false) {
  const store = patrolMemberState(ctx);
  if (store.busy) return;
  const {groups, groupId} = store;
  if (!listOnly && groups && !groups.has(groupId)) return;
  const requested = listOnly ? null : groups?.get(groupId)?.route;
  if (!patrolHasChanges(store)) return loadPatrolMembers(ctx, store, requested, listOnly);
  ctx.openModal({title: listOnly ? "刷新可巡查群" : "刷新当前群成员", body: notice(ctx, "刷新会丢弃当前尚未保存的勾选。请按最新名单重新核对。", "warning"),
    footer: footer(ctx, "刷新名单"), onSubmit: async () => {
      if (!currentPatrolState(ctx, store) || store.busy || store.groups !== groups || store.groupId !== groupId) return;
      ctx.closeModal();
      await loadPatrolMembers(ctx, store, requested, listOnly);
    }});
}

function choosePatrolGroup(ctx, element, value) {
  if (!canReadPatrolMembers(ctx)) return;
  const store = patrolMemberState(ctx);
  const {groups, groupId} = store;
  if (!groups || store.busy || groupId === value || typeof value !== "string" || value && !groups.has(value)) return;
  const selectGroup = () => {
    store.groupId = value;
    clearPatrolMembers(store, groups.get(value)?.route);
    store.feedback = null;
    ctx.render();
  };
  if (!patrolHasChanges(store)) return selectGroup();
  element.value = groupId;
  ctx.openModal({title: "切换巡查群", body: notice(ctx, "切换会丢弃当前尚未保存的员工勾选。", "warning"),
    footer: footer(ctx, "切换群"), onSubmit: async () => {
      if (!currentPatrolState(ctx, store) || store.busy || store.groups !== groups || store.groupId !== groupId) return;
      ctx.closeModal();
      selectGroup();
    }});
}

function confirmPatrolMembers(ctx) {
  const store = patrolMemberState(ctx);
  if (!patrolCanConfirm(ctx, store)) return;
  const snapshot = store.snapshot;
  const employeeIds = [...store.selected].sort();
  const body = {route: snapshot.route, roster_revision: snapshot.roster_revision, expected_version: snapshot.version, employee_ids: employeeIds};
  ctx.openModal({title: "确认巡查员工名单", subtitle: "仅适用于以下授权群的后续巡查，不会发送消息或改变接入范围。",
    body: patrolScope(ctx, snapshot.route) + notice(ctx, employeeIds.length ? `本次确认 ${employeeIds.length} 名员工。其他当前成员按商户巡查。` : "本次明确确认没有员工。当前名单中的成员均按商户巡查。", "warning"),
    footer: footer(ctx, employeeIds.length ? "确认保存" : "确认无员工"), onSubmit: async () => {
      if (!patrolCanConfirm(ctx, store) || store.snapshot !== snapshot || employeeIds.length !== store.selected.size
          || employeeIds.some((memberId) => !store.selected.has(memberId))) throw new Error("当前名单、勾选或会话已变化，请关闭后重新核对。");
      store.busy = "save";
      store.feedback = null;
      ctx.closeModal();
      ctx.render();
      try {
        const result = readPatrolSnapshot(await ctx.api(PATROL_MEMBERS_PATH, {method: "PUT", body}));
        if (!currentPatrolState(ctx, store)) return;
        const saved = list(result?.members).filter((member) => member.employee).map((member) => member.member_id).sort();
        if (!result || groupSendKey(result.route) !== groupSendKey(body.route) || result.roster_revision !== body.roster_revision
            || result.version < body.expected_version || result.members.some((member) => !member.confirmed)
            || JSON.stringify(saved) !== JSON.stringify(employeeIds)) throw new Error("patrol roster confirmation not verified");
        applyPatrolSnapshot(store, result);
        store.feedback = {text: `已确认巡查员工名单（${employeeIds.length} 名员工），未发送消息。`, tone: "brand"};
      } catch (error) {
        if (!currentPatrolState(ctx, store)) return;
        store.stale = true;
        const text = error?.status === 409 ? "群成员或确认版本已变化。本次未保存，请刷新后重新核对。"
          : error?.status === 403 ? "当前会话无权保存。请核对管理员身份后刷新名单。"
            : "未能核实保存结果。请刷新名单确认生效状态，不要直接重试。";
        store.feedback = {text, tone: "warning"};
      } finally {
        store.busy = "";
        if (currentPatrolState(ctx, store)) ctx.render();
      }
    }});
}

function groupWhitelistState(ctx) {
  const settings = ui(ctx);
  const session = ctx.session;
  if (settings.groupWhitelist?.session !== session || settings.groupWhitelist?.role !== session.role) {
    settings.groupWhitelist = {session, role: session.role, draft: new Map(), pickerOpen: false};
  }
  return settings.groupWhitelist;
}

const currentGroupWhitelist = (ctx, store) => canReadPatrolMembers(ctx) && environment(ctx).connected
  && ctx.session === store.session && ctx.session.role === store.role && ctx.ui.admin?.groupWhitelist === store;
const canEditGroupWhitelist = (ctx, store) => currentGroupWhitelist(ctx, store) && store.role === "admin"
  && !mobile() && Boolean(store.snapshot) && !store.stale && !store.busy;
const matchesGroupDraft = (draft, entry) => draft?.category === entry.category && draft.intake === entry.intake
  && draft.outbound === entry.outbound && draft.sale_announcement === entry.sale_announcement
  && draft.demand_reply === entry.demand_reply && draft.catalog_group_id === (entry.catalog_group_id ?? "");
const groupWhitelistChanges = (store) => list(store.snapshot?.routes).filter((entry) =>
  !matchesGroupDraft(store.draft.get(groupSendKey(entry.route)), entry) || entry.status === "confirmation_required");
const groupWhitelistStatus = (changes) => changes.length ? `${changes.length} 个路由的分组尚未保存` : "未修改分组";

function readGroupWhitelist(value) {
  if (value?.available !== true || typeof value.mode !== "string" || !Object.hasOwn(GROUP_WHITELIST_MODES, value.mode)
      || !Number.isSafeInteger(value.version) || value.version < 0 || !patrolIdentifier(value.route_revision)
      || !Array.isArray(value.routes)) return null;
  const routes = [];
  const groupIds = new Set();
  for (const entry of value.routes) {
    const route = patrolRoute(entry?.route);
    if (!route?.group_id.startsWith("R:") || route.group_id.length <= 2 || typeof entry.name !== "string"
        || typeof entry.category !== "string" || !Object.hasOwn(GROUP_WHITELIST_LABELS, entry.category) || typeof entry.active !== "boolean"
        || typeof entry.intake !== "boolean" || typeof entry.outbound !== "boolean"
        || entry.sale_announcement !== undefined && typeof entry.sale_announcement !== "boolean"
        || entry.demand_reply !== undefined && typeof entry.demand_reply !== "boolean"
        || entry.catalog_group_id !== undefined && typeof entry.catalog_group_id !== "string" || groupIds.has(route.group_id)) return null;
    groupIds.add(route.group_id);
    routes.push({route, name: entry.name, category: entry.category, active: entry.active, status: entry.status,
      intake: entry.intake, outbound: entry.outbound,
      sale_announcement: entry.sale_announcement ?? false, demand_reply: entry.demand_reply ?? entry.outbound,
      catalog_group_id: entry.catalog_group_id || "",
      member_count: Number.isSafeInteger(entry.member_count) && entry.member_count >= 0 ? entry.member_count : null,
      business_identity: entry.business_identity, trade_group_id: entry.trade_group_id});
  }
  const catalogs = list(value.catalogs).filter((entry) => patrolIdentifier(entry?.id) && typeof entry.name === "string" && entry.name);
  return {mode: value.mode, version: value.version, route_revision: value.route_revision, native: value.native === true, routes, catalogs};
}

function applyGroupWhitelist(store, snapshot) {
  store.snapshot = snapshot;
  store.draft = new Map(list(snapshot?.routes).map(({route, category, intake, outbound, sale_announcement, demand_reply, catalog_group_id}) =>
    [groupSendKey(route), {category, intake, outbound, sale_announcement, demand_reply, catalog_group_id}]));
  store.stale = false;
}

function groupWhitelistEffective(state, active, native) {
  if (state === "confirmation_required") return {label: "待重新确认", tone: "warning"};
  if (state === "intake_disabled") return {label: "已授权，收件关闭", tone: "neutral"};
  if (state === "handoff_unverified") return {label: "已授权，最近未核实交接", tone: "warning"};
  if (active) return {label: native ? "已接管" : "在白名单内", tone: "brand"};
  return {label: "不参与", tone: "neutral"};
}

function catalogLabel(catalogs, id) {
  if (!id) return "自动匹配（按群名）";
  return catalogs.find(catalog => catalog.id === id)?.name || `货盘不可用（${id}）`;
}

function catalogSummary(ctx, catalogs, row) {
  return catalogs.length || row.catalog_group_id ? ` · 货盘：${escape(ctx, catalogLabel(catalogs, row.catalog_group_id))}` : "";
}

function groupSwitches(ctx, route, draft, editable, catalogs) {
  const target = `data-action="admin-input" data-draft="group-whitelist" data-route-key="${escape(ctx, groupSendKey(route))}"`;
  const disabled = editable && draft.category !== "off" ? "" : " disabled";
  const toggle = (field, title) => `<label class="admin-toggle-label"><input type="checkbox" name="${field}" ${target} aria-label="${escape(ctx, route.group_id)} ${title}"${draft[field] ? " checked" : ""}${disabled}><span>${title}</span></label>`;
  const selected = draft.catalog_group_id;
  const options = [{value: "", label: catalogLabel(catalogs, "")}, ...catalogs.map(({id, name}) => ({value: id, label: name}))];
  if (selected && !catalogs.some(catalog => catalog.id === selected)) {
    options.push({value: selected, label: catalogLabel(catalogs, selected)});
  }
  const catalogPicker = catalogs.length || selected ? select(ctx, "推荐货盘", "catalog_group_id", options, selected,
    `${target} aria-label="选择 ${escape(ctx, route.group_id)} 的推荐货盘"${disabled}`) : "";
  return `<div class="admin-group-switches">${toggle("intake", "收件")}${toggle("sale_announcement", "成交播报")}${toggle("demand_reply", "求购自动回复")}
    <details><summary>其他外发 · ${draft?.outbound ? "开" : "关"}</summary>${toggle("outbound", "允许人工群发、到货提醒等")}</details>${catalogPicker}</div>`;
}

function renderGroupWhitelist(ctx) {
  if (!canReadPatrolMembers(ctx)) return "";
  const connected = environment(ctx).connected;
  const store = groupWhitelistState(ctx);
  const {snapshot, busy, feedback, stale} = store;
  const editable = canEditGroupWhitelist(ctx, store);
  const canConfigure = store.role === "admin" && !mobile();
  const options = Object.entries(GROUP_WHITELIST_LABELS).map(([value, label]) => ({value, label}));
  const query = String(store.query || "").trim().toLowerCase();
  const native = snapshot?.native === true;
  const catalogs = list(snapshot?.catalogs);
  const identityNote = (identity) => ({pending: "商户身份后端未就绪", requires_member_approval: "业务身份须逐人核准",
    sample: "仅原群样本身份，非真实商户后端"}[identity] || "");
  const tradeLabel = id => id === undefined ? "" : `<small class="admin-cell-meta">当前贸易群 ID：${id ? escape(ctx, id) : "待核实，不借用其他群货盘"}</small>`;
  const visible = list(snapshot?.routes).filter(({route, name, trade_group_id}) => `${name} ${route.group_id} ${trade_group_id || ""}`.toLowerCase().includes(query));
  const rows = native ? [] : visible.map(({route, name, category, active, status: state, trade_group_id, business_identity: identity}) => {
    const key = groupSendKey(route);
    const draft = store.draft.get(key);
    const adjustment = [
      select(ctx, "分组草稿", "whitelist_category", options, draft?.category,
        `data-action="admin-input" data-draft="group-whitelist" data-route-key="${escape(ctx, key)}" aria-label="调整 ${escape(ctx, route.group_id)}（${escape(ctx, route.account_id)} / ${escape(ctx, route.binding_id)}）的分组"${editable ? "" : " disabled"}`),
      groupSwitches(ctx, route, draft, editable, catalogs),
    ].join("");
    const effective = groupWhitelistEffective(state, active, native);
    const note = identityNote(identity);
    return [`<strong>${escape(ctx, name || route.group_id)}</strong>${patrolScope(ctx, route)}${tradeLabel(trade_group_id)}`,
      escape(ctx, GROUP_WHITELIST_LABELS[category]),
      ctx.badge(effective.label, effective.tone) + (note ? `<small>${note}</small>` : "") + (canConfigure ? "" : groupSwitches(ctx, route, draft, false, catalogs)),
      ...(canConfigure ? [adjustment] : [])];
  });
  const included = entry => store.draft.get(groupSendKey(entry.route))?.category !== "off";
  const selected = native ? list(snapshot?.routes).filter(included) : [];
  const chips = selected.map(({route, name, active, status: state, trade_group_id, business_identity: identity}) => {
    const effective = groupWhitelistEffective(state, active, true);
    const note = identityNote(identity);
    const draft = store.draft.get(groupSendKey(route));
    return `<span class="admin-group-chip"><strong>${escape(ctx, name || route.group_id)}</strong><small>企微群 ID：${escape(ctx, route.group_id)} · ${effective.label}${note ? ` · ${note}` : ""}</small>${tradeLabel(trade_group_id)}<small>收件${draft.intake ? "开" : "关"} · 成交${draft.sale_announcement ? "开" : "关"} · 求购${draft.demand_reply ? "开" : "关"} · 其他外发${draft.outbound ? "开" : "关"}${catalogSummary(ctx, catalogs, draft)}</small></span>`;
  }).join("");
  const pickerItems = native ? visible.sort((left, right) => Number(included(right)) - Number(included(left))).map(({route, name, active, status: state, member_count: count}) => {
    const key = groupSendKey(route);
    const effective = groupWhitelistEffective(state, active, true);
    const draft = store.draft.get(key);
    const checked = draft.category !== "off";
    return `<li><label class="admin-checkbox"><input type="checkbox" data-action="admin-input" data-draft="group-whitelist" data-route-key="${escape(ctx, key)}" aria-label="纳入 ${escape(ctx, name || route.group_id)}（${escape(ctx, route.group_id)}）"${checked ? " checked" : ""}${editable ? "" : " disabled"}><span>${escape(ctx, name || route.group_id)}<small class="admin-cell-meta">${escape(ctx, route.group_id)} · 人数：${count ?? "未知"} · ${effective.label}</small></span></label>${checked ? groupSwitches(ctx, route, draft, editable, catalogs) : ""}</li>`;
  }) : [];
  const changes = groupWhitelistChanges(store);
  const status = busy === "read" ? "正在读取群白名单…" : busy === "save" ? "正在核对群白名单保存结果…"
    : snapshot ? `${stale ? "上次核实模式" : "当前运行模式"}：${GROUP_WHITELIST_MODES[snapshot.mode]}（只读）${native ? ` · 已选 ${selected.length} 个群` : ""}`
      : feedback ? "" : "尚未读取群白名单。";
  const nativePanel = native && snapshot ? `
      ${selected.length ? `<p class="admin-group-chips" aria-label="已选群">${chips}</p>` : `<p class="admin-help">尚未勾选任何群。</p>`}
      ${canConfigure ? button(ctx, store.pickerOpen ? "收起群列表" : "添加 / 调整群", "admin-group-whitelist-picker", {className: "ghost admin-desktop-write", disabled: !editable, disabledReason: stale ? "请先刷新群白名单" : "正在处理请求"}) : ""}
      <div class="admin-group-picker"${store.pickerOpen ? "" : " hidden"}>
        ${field(ctx, "按群名、企微群 ID 或贸易群 ID 搜索", "group_query", store.query || "", {type: "search", draft: "group-whitelist-query"})}
        <ul class="admin-patrol-roster" aria-label="可勾选接入的群">${pickerItems.join("") || "<li>没有匹配的群</li>"}</ul>
      </div>` : "";
  return `<section class="card admin-policy-card admin-group-whitelist" aria-labelledby="admin-group-whitelist-title" aria-busy="${Boolean(connected && busy)}">
    <div class="admin-card-heading"><div><h2 id="admin-group-whitelist-title">${store.native ? "企微群接入" : "企微群白名单"}</h2><p class="muted">只选择当前绑定账号可核实的原生群。选择接管不授权发送。</p></div>
    ${connected ? button(ctx, snapshot || feedback ? "刷新群白名单" : "读取群白名单", "admin-group-whitelist-read", {disabled: busy, disabledReason: "正在处理请求"}) : ""}</div>
    ${connected ? `<p class="admin-help" role="status">${status}</p>${feedback ? `<div role="status">${notice(ctx, feedback.text, feedback.tone)}</div>` : ""}`
      : notice(ctx, "仅连接中台时可读取群白名单；本地演练不能配置正式接入范围。")}
    ${store.pending?.length ? `<ul>${store.pending.map(({route, name}) => `<li>${escape(ctx, name)} · ${patrolScope(ctx, route)} · 已保存，目录待核</li>`).join("")}</ul>` : ""}
    ${connected && snapshot ? `${native ? nativePanel : `${table(ctx, ["已授权路由", stale ? "上次保存分组" : "已保存分组", stale ? "上次白名单状态" : "当前模式白名单", ...(canConfigure ? ["调整分组"] : [])], rows, "没有可配置的授权群路由")}`}
      <p class="admin-help">${GROUP_WHITELIST_HELP}</p>
      <p class="admin-help">${catalogs.length ? "推荐货盘只影响查货和商品合集，回复仍发回原群。指定货盘不可用时不会自动改查其他群。" : "暂无可选的推荐货盘，请检查联盟在架货同步状态。"}</p>
      ${canConfigure ? `<footer class="admin-card-footer"><span class="muted" data-whitelist-status role="status">${groupWhitelistStatus(changes)}</span>${button(ctx, "核对后保存", "admin-group-whitelist-confirm", {className: "primary admin-desktop-write", disabled: !editable || !changes.length, disabledReason: stale ? "请先刷新群白名单" : "没有修改或正在处理请求"})}</footer>`
        : '<p class="admin-help">仅电脑端管理员可以修改分组。</p>'}` : ""}
  </section>`;
}

async function loadGroupWhitelist(ctx, store) {
  if (!currentGroupWhitelist(ctx, store) || store.busy) return;
  store.busy = "read";
  store.feedback = null;
  ctx.render();
  try {
    const value = await ctx.api(GROUP_WHITELIST_PATH);
    if (!currentGroupWhitelist(ctx, store)) return;
    store.native = value?.native === true;
    store.pending = list(value?.pending_routes).filter((entry) => patrolRoute(entry?.route) && typeof entry.name === "string");
    if (value?.available === false) {
      applyGroupWhitelist(store, null);
      store.feedback = {text: "中台未提供可核实的群白名单；不会从本地档案或入站记录补充群。", tone: "warning"};
      return;
    }
    const snapshot = readGroupWhitelist(value);
    if (!snapshot) throw new Error("invalid whitelist snapshot");
    applyGroupWhitelist(store, snapshot);
  } catch {
    if (!currentGroupWhitelist(ctx, store)) return;
    store.stale = true;
    store.feedback = {text: "未能核实当前群白名单，请检查连接后刷新。", tone: "warning"};
  } finally {
    store.busy = "";
    if (currentGroupWhitelist(ctx, store)) ctx.render();
  }
}

function reloadGroupWhitelist(ctx, store) {
  if (store.busy) return;
  if (store.stale || !groupWhitelistChanges(store).length) return loadGroupWhitelist(ctx, store);
  ctx.openModal({title: "刷新群白名单", body: notice(ctx, "刷新将丢弃尚未保存的分组修改。", "warning"),
    footer: footer(ctx, "刷新白名单"), onSubmit: async () => {
      if (!currentGroupWhitelist(ctx, store) || store.busy) return;
      ctx.closeModal();
      await loadGroupWhitelist(ctx, store);
    }});
}

function confirmGroupWhitelist(ctx, store) {
  if (!canEditGroupWhitelist(ctx, store)) return;
  const snapshot = store.snapshot;
  const changes = groupWhitelistChanges(store);
  if (!changes.length) return;
  const draft = new Map(store.draft);
  const selections = snapshot.routes.map(({route, catalog_group_id}) => {
    const row = draft.get(groupSendKey(route));
    return {route, category: row.category, intake: row.intake, outbound: row.outbound,
      sale_announcement: row.sale_announcement, demand_reply: row.demand_reply,
      ...(snapshot.catalogs.length || catalog_group_id ? {catalog_group_id: row.catalog_group_id} : {})};
  });
  const productionChange = changes.some(({route, category}) => category === "production"
    || draft.get(groupSendKey(route))?.category === "production");
  const outboundChange = changes.some(entry => {
    const row = draft.get(groupSendKey(entry.route));
    return row.intake && ["sale_announcement", "demand_reply"].some(field => row[field]
      && (!entry.intake || !entry[field] || entry.category !== row.category || entry.status === "confirmation_required"));
  });
  const otherChange = changes.some(entry => !entry.outbound && draft.get(groupSendKey(entry.route)).outbound);
  const label = row => row.category === "off" ? GROUP_WHITELIST_LABELS.off :
    `${GROUP_WHITELIST_LABELS[row.category]} · 收件${row.intake ? "开" : "关"} · 成交${row.sale_announcement ? "开" : "关"} · 求购${row.demand_reply ? "开" : "关"} · 其他外发${row.outbound ? "开" : "关"}${catalogSummary(ctx, snapshot.catalogs, row)}`;
  const rows = changes.map(entry => [`<strong>${escape(ctx, entry.name || entry.route.group_id)}</strong>${patrolScope(ctx, entry.route)}`,
    label(entry), label(draft.get(groupSendKey(entry.route)))]);
  ctx.openModal({title: "确认企微群白名单变更", subtitle: `当前运行模式：${GROUP_WHITELIST_MODES[snapshot.mode]}（只读）`,
    body: `${productionChange ? notice(ctx, "本次变更涉及正式群，请逐一核对接收账号、绑定、群及作用域。", "warning") : ""}${outboundChange ? notice(ctx, "本次变更开启成交播报或求购自动回复，仍受系统停发、工作时段和发送前核验约束。", "warning") : ""}
      ${otherChange ? notice(ctx, "本次还允许其他外发，包括人工群发、到货提醒等。此权限不控制成交播报或求购自动回复。", "warning") : ""}
      ${table(ctx, ["已授权路由", "修改前", "修改后"], rows)}${notice(ctx, "保存后开关立即生效，不补发历史消息。")}`,
    footer: footer(ctx, productionChange ? "确认保存正式群变更" : "确认保存分组"), onSubmit: async () => {
      if (!canEditGroupWhitelist(ctx, store) || store.snapshot !== snapshot
          || selections.some(entry => !matchesGroupDraft(store.draft.get(groupSendKey(entry.route)), entry))) {
        throw new Error("白名单、分组或会话已变化，请关闭后重新核对。");
      }
      store.busy = "save";
      store.feedback = null;
      ctx.closeModal();
      ctx.render();
      try {
        const body = {expected_version: snapshot.version, route_revision: snapshot.route_revision, selections};
        const saved = readGroupWhitelist(await ctx.api(GROUP_WHITELIST_PATH, {method: "PUT", body}));
        if (!currentGroupWhitelist(ctx, store)) return;
        if (!saved || saved.mode !== snapshot.mode || saved.route_revision !== snapshot.route_revision || saved.version <= snapshot.version
            || saved.routes.length !== selections.length
            || saved.routes.some(entry => !matchesGroupDraft(draft.get(groupSendKey(entry.route)), entry))) {
          throw new Error("unverified whitelist save");
        }
        applyGroupWhitelist(store, saved);
        delete ui(ctx).sales;
        store.feedback = {text: "已核实群分组保存结果及各群开关。", tone: "brand"};
      } catch (error) {
        if (!currentGroupWhitelist(ctx, store)) return;
        store.stale = true;
        const text = error?.status === 409 ? "群路由、货盘或配置版本已变化，本次未保存。请刷新后重新核对。"
          : error?.status === 403 ? "当前会话无权修改群白名单，请核对管理员身份后刷新。"
            : "未能核实保存结果。请刷新群白名单确认当前状态，不要直接重试。";
        store.feedback = {text, tone: "warning"};
      } finally {
        store.busy = "";
        if (currentGroupWhitelist(ctx, store)) ctx.render();
      }
    }});
}

function updateGroupWhitelistDraft(ctx, element, value) {
  if (!canReadPatrolMembers(ctx)) return;
  const store = groupWhitelistState(ctx);
  const key = element.dataset.routeKey;
  if (!canEditGroupWhitelist(ctx, store) || !store.draft.has(key)) return;
  const draft = { ...store.draft.get(key) };
  if (element.name === "catalog_group_id") {
    if (draft.category === "off" || typeof value !== "string"
        || value && !store.snapshot.catalogs.some(catalog => catalog.id === value)) return;
    draft.catalog_group_id = value;
  } else if (typeof value === "boolean") {
    if (["intake", "sale_announcement", "demand_reply", "outbound"].includes(element.name)) {
      if (draft.category === "off") return;
      draft[element.name] = value;
    } else if (store.snapshot?.native) {
      draft.category = value ? store.snapshot.mode : "off";
    } else {
      return;
    }
  } else if (typeof value === "string" && Object.hasOwn(GROUP_WHITELIST_LABELS, value)) {
    draft.category = value;
  } else {
    return;
  }
  if (draft.category === "off") Object.assign(draft, {intake: true, outbound: false, sale_announcement: false, demand_reply: false, catalog_group_id: ""});
  const categoryChanged = store.draft.get(key).category !== draft.category;
  store.draft.set(key, draft);
  if (store.snapshot.native || categoryChanged || element.name === "outbound" || element.name === "catalog_group_id") return ctx.render();
  const changes = groupWhitelistChanges(store);
  const panel = element.closest?.(".admin-group-whitelist");
  const status = panel?.querySelector("[data-whitelist-status]");
  const confirm = panel?.querySelector('[data-action="admin-group-whitelist-confirm"]');
  if (status) status.textContent = groupWhitelistStatus(changes);
  if (confirm) {
    confirm.disabled = !changes.length;
    confirm.title = confirm.disabled ? "没有修改" : "";
  }
}

function globalEmployeeState(ctx) {
  const settings = ui(ctx);
  if (settings.globalEmployees?.session !== ctx.session) settings.globalEmployees = {session: ctx.session, query: ""};
  return settings.globalEmployees;
}

function renderGlobalEmployees(ctx) {
  if (!canReadPatrolMembers(ctx) || !environment(ctx).connected) return "";
  const store = globalEmployeeState(ctx);
  const domain = list(store.snapshot?.domains).find((row) => row.domain_id === store.domain);
  const editable = admin(ctx) && !mobile() && !store.busy && !store.stale && domain?.available;
  const statuses = {employee: "员工", non_employee: "非员工 · 商户权限另核", legacy_conflict: "旧角色冲突 · 待处理", review: "当前在群身份待核"};
  const reasons = {identity_continuity_unproven: "原角色的身份延续待核", legacy_membership_changed: "旧入群代次不匹配", roster_unavailable: "当前原生名单待核"};
  const query = store.query.trim().toLowerCase();
  const groupLabel = (id) => list(groupWhitelistState(ctx).snapshot?.routes).find((row) => row.route.group_id === id)?.name || id;
  const rows = list(domain?.members).filter((member) => patrolSearchValue(member).includes(query)).map((member) =>
    `<li><label class="admin-checkbox"><input type="checkbox" data-action="admin-input" data-draft="global-employee" value="${escape(ctx, member.member_id)}" ${store.selected?.has(member.member_id) ? "checked" : ""}${editable && (member.groups.length || member.employee) ? "" : " disabled"}> <span>${escape(ctx, member.nickname || "未提供昵称")} · ${escape(ctx, member.member_id)}<small class="admin-cell-meta">${escape(ctx, member.groups.map(groupLabel).join("、") || "当前不在可核实的接管群")}</small></span></label>${ctx.badge(statuses[member.status] || statuses.review, member.status === "employee" ? "brand" : "neutral")}${reasons[member.review_reason] ? `<small>${reasons[member.review_reason]}</small>` : ""}</li>`);
  return `<section class="card admin-policy-card admin-patrol-card" aria-label="全局员工名单"><div class="admin-card-heading"><div><h2>全局员工名单</h2><p class="muted">同一账号和绑定中的原生成员只维护一次；不会授权商户交易。</p></div>${button(ctx, "刷新全局员工", "admin-global-employees-read", {disabled: store.busy})}</div>
    ${store.feedback ? notice(ctx, store.feedback, store.stale ? "warning" : "brand") : ""}
    ${store.snapshot?.configured === false ? '<p>中台尚未启用原生群接管。</p>' : ""}
    ${store.snapshot?.available === true && !domain ? '<p>当前没有可核实的已选群。</p>' : ""}
    ${list(store.snapshot?.unassigned_legacy_employee_ids).length ? `<p>未能关联到当前身份域的旧员工记录（待核）：${escape(ctx, store.snapshot.unassigned_legacy_employee_ids.join("、"))}</p>` : ""}
    ${domain ? `${select(ctx, "身份域", "employee_domain", store.snapshot.domains.map((row) => ({value: row.domain_id,
      label: `${row.scope} · ${row.account_id} / ${row.binding_id}`})), domain.domain_id, 'data-action="admin-input" data-draft="employee-domain"')}
      ${!domain.available ? notice(ctx, "至少一个当前成员名单不可核实，不能保存。", "warning") : ""}
      ${field(ctx, "按昵称或成员 ID 搜索", "employee_query", store.query, {type: "search", draft: "global-employee-query"})}
      <ul class="admin-patrol-roster">${rows.join("") || "<li>没有匹配的成员</li>"}</ul>
      ${button(ctx, "保存全局员工", "admin-global-employees-save", {disabled: !editable, className: "primary admin-desktop-write"})}` : ""}</section>`;
}

function selectGlobalDomain(store, key) {
  const domain = list(store.snapshot?.domains).find((row) => row.domain_id === key);
  store.domain = domain?.domain_id;
  store.selected = new Set(list(domain?.members).filter((member) => member.employee).map((member) => member.member_id));
  store.reviewed = new Set();
}

async function useGlobalEmployees(ctx, action) {
  if (!canReadPatrolMembers(ctx) || !environment(ctx).connected) return;
  const store = globalEmployeeState(ctx);
  if (store.busy) return;
  const save = action === "admin-global-employees-save";
  const domain = list(store.snapshot?.domains).find((row) => row.domain_id === store.domain);
  if (save && (!admin(ctx) || mobile() || store.stale || !domain?.available)) return;
  store.busy = true;
  ctx.render();
  try {
    const result = save ? await ctx.api(GLOBAL_EMPLOYEES_PATH, {method: "PUT", body: {
      domain_id: domain.domain_id, expected_version: domain.version, roster_revision: domain.roster_revision,
      employee_ids: [...store.selected].sort(),
      review_ids: [...store.reviewed].sort(),
    }}) : await ctx.api(GLOBAL_EMPLOYEES_PATH);
    if (store.session !== ctx.session) return;
    if (!Array.isArray(result?.domains) || result.domains.some((row) => !Array.isArray(row.members)
        || row.members.some((member) => !Array.isArray(member.groups)))) throw new Error("invalid employee readback");
    store.snapshot = result;
    selectGlobalDomain(store, result.domains.some((row) => row.domain_id === store.domain) ? store.domain : result.domains[0]?.domain_id);
    store.stale = result.configured === true && result.available !== true;
    store.feedback = store.stale ? "原生目录不可用，当前成员待核。" : save ? "已保存并读回全局员工名单。" : "";
  } catch {
    if (store.session !== ctx.session) return;
    store.stale = true;
    store.feedback = "未能核实成员或保存结果，请刷新后重新确认。";
  } finally {
    store.busy = false;
    if (store.session === ctx.session) ctx.render();
  }
}

function renderAccounts(ctx) {
  const selected = ui(ctx).directoryTab || "accounts";
  const active = controls(ctx).filter((item) => item.paused === true);
  const tabs = [["accounts", "接入账号"], ["groups", "群与范围"], ["merchants", "商户与成员"]];
  const firstAccount = rowsFor(ctx, "accounts")[0];
  const summary = rowsFor(ctx, "merchants").map((item) => `${item.id} ${list(item.groups).join(" / ") || "未关联群"}`).join("；");
  return `${mobileNotice(ctx)}${heading(ctx, "账号与群", "管理接入账号、群范围和商户关系，明确每个自动动作的归属。", firstAccount ? button(ctx, "编辑本地档案", "admin-directory-edit", {disabled: !admin(ctx), className: "secondary admin-desktop-write", data: {kind: "account", id: firstAccount.id}}) : "")}${!admin(ctx) ? notice(ctx, "运营人员可查看档案和当前权限；编辑档案、权限及大范围控制需要管理员身份。") : ""}${renderGroupWhitelist(ctx)}${renderPatrolMembers(ctx)}<nav class="tabs admin-directory-tabs" aria-label="档案分类">${tabs.map(([value, label]) => `<button type="button" class="${value === selected ? "active" : ""}" data-action="admin-directory-tab" data-tab="${value}" aria-current="${value === selected ? "page" : "false"}">${label}</button>`).join("")}</nav>${notice(ctx, active.length ? `${active.map((item) => `${item.scope_type === "global" ? "全局" : item.scope_id} 已暂停`).join("；")}。入站照常记录，其他获准且未暂停的范围可以继续。` : "暂停群或账号仅限制对应范围的自动动作；入站继续记录，其他获准范围可以继续。", active.length ? "warning" : "brand")}${selected === "merchants" ? merchantTable(ctx) : selected === "groups" ? groupTable(ctx) : `${accountTable(ctx)}${groupTable(ctx)}`}<footer class="admin-directory-footer"><div><strong>商户是独立业务身份</strong><p class="muted">${escape(ctx, summary || "尚无商户与群关联。")}</p></div>${button(ctx, "查看商户与权限", "admin-directory-tab", {data: {tab: "merchants"}})}</footer>`;
}

const canGroupSend = (ctx) => ["admin", "operator"].includes(ctx.session?.role);
const groupSendKey = (target) => JSON.stringify(GROUP_SEND_ADDRESS.map((field) => target[field]));
const emptyGroupSend = () => ({kind: "group_notice", target: "", merchant_id: "", merchant_query: "", text: ""});
const GROUP_SEND_PLACEHOLDER = {value: "", label: "请选择"};
const groupSendTarget = (store) => list(store.snapshot?.targets).find((item) => groupSendKey(item) === store.draft.target);

function groupSendMerchantOptions(ctx, target, query) {
  const search = query.trim().toLowerCase();
  return list(target?.members).flatMap((member) => {
    const name = entity(ctx, "merchants", member.merchant_id)?.name;
    if (search && ![name, member.nickname].some((value) => value?.toLowerCase().includes(search))) return [];
    return [{value: member.merchant_id, label: `${member.merchant_id} · ${name || member.nickname || "未提供名称"}`}];
  });
}

const groupSendSearchFeedback = (options) => options.length ? "" : "没有匹配的已核实商户。";

function groupSendState(ctx) {
  const identity = JSON.stringify([ctx.session?.operator, ctx.session?.role]);
  const state = ui(ctx);
  if (state.groupSend?.identity !== identity) state.groupSend = {identity, draft: emptyGroupSend()};
  return state.groupSend;
}

function renderGroupSends(ctx) {
  if (!canGroupSend(ctx)) return "";
  const store = groupSendState(ctx);
  const {draft, snapshot, active, reading, sending, readError, submitError} = store;
  const options = list(snapshot?.targets);
  const target = groupSendTarget(store);
  const targeted = draft.kind === "targeted_group_message" && target;
  const merchantOptions = targeted ? groupSendMerchantOptions(ctx, target, draft.merchant_query) : [];
  const locked = Boolean(active || reading || sending || readError);
  const attributes = `data-action="admin-input" data-draft="group-send" required${locked ? " disabled" : ""}`;
  const status = sending ? "提交中…" : active ? (GROUP_SEND_STATES[active.status] || "待核实") : "未提交";
  const rows = list(snapshot?.records).map((record) => [
    `${escape(ctx, record.group_name || record.group_id)}<span class="admin-cell-meta">${escape(ctx, record.group_id)} · ${escape(ctx, record.account_id)} / ${escape(ctx, record.binding_id)}</span>`,
    `${escape(ctx, GROUP_SEND_KINDS[record.kind])}<span class="admin-cell-meta">${escape(ctx, record.merchant_id || "无 @ 对象")}</span>`,
    `${escape(ctx, record.operator)}<span class="admin-cell-meta">${time(ctx, record.created_at)}</span>`,
    escape(ctx, record.text), escape(ctx, GROUP_SEND_STATES[record.status] || "待核实"),
    `${escape(ctx, record.receipt?.submission_id || "无可核对回执编号")}<span class="admin-cell-meta">动作 ${escape(ctx, record.request_id)}</span>`,
  ]);
  return `<section class="card admin-policy-card admin-group-send" aria-labelledby="admin-group-send-title">
    <div class="admin-card-heading"><div><h2 id="admin-group-send-title">人工群消息</h2><p class="muted">仅离线 SCRM 替身。无需求购或原帖，不发送私聊，不代表实际送达。</p></div>
    ${button(ctx, snapshot ? "刷新回执与名录" : "读取授权群与回执", "admin-group-send-read", {disabled: reading || sending, disabledReason: "正在处理请求"})}</div>
    ${reading ? '<p role="status">正在读取授权群与回执…</p>' : ""}
    ${readError ? notice(ctx, readError, "warning") : ""}
    ${snapshot?.available === false ? notice(ctx, "未配置离线通道；真实企微发送不可用。") : ""}
    ${snapshot?.available && !options.length ? notice(ctx, "当前身份没有获准的离线发送群。") : ""}
    ${targeted ? `${field(ctx, "按商户名称查找", "merchant_query", draft.merchant_query, {type: "search", autocomplete: "off", disabled: locked, draft: "group-send"})}
      <span class="admin-field-hint" role="status" data-group-send-search-feedback>${groupSendSearchFeedback(merchantOptions)}</span>` : ""}
    ${options.length || active ? `<form class="admin-group-send-form">
      <div class="admin-field-grid">
        ${select(ctx, "授权群", "target", [GROUP_SEND_PLACEHOLDER, ...options.map((item) => ({value: groupSendKey(item), label: `${item.name} · ${item.group_id} · ${item.account_id} / ${item.binding_id}`}))], draft.target, attributes)}
        ${select(ctx, "动作", "kind", Object.entries(GROUP_SEND_KINDS).map(([value, label]) => ({value, label})), draft.kind, attributes)}
        ${targeted ? select(ctx, "已核实商户登记 ID", "merchant_id", [GROUP_SEND_PLACEHOLDER, ...merchantOptions], draft.merchant_id, attributes) : ""}
      </div>
      <label class="field admin-field"><span>消息文案</span><textarea name="text" rows="3" maxlength="2000" ${attributes}>\n${escape(ctx, draft.text)}</textarea></label>
      <p role="status">${status}${active ? ` · 动作 ${escape(ctx, active.request_id)}` : ""}</p>
      ${submitError ? notice(ctx, submitError, "warning") : ""}
      <div class="actions">${button(ctx, "提交到离线替身", "admin-group-send-submit", {className: "primary", disabled: locked || !target, disabledReason: "请核对回执或选择授权群"})}
      ${active?.recorded ? button(ctx, "另建动作", "admin-group-send-new", {disabled: reading || sending, disabledReason: "正在处理请求"}) : ""}</div>
    </form>` : ""}
    ${snapshot ? table(ctx, ["目标群 / 接收账号 / 绑定", "动作 / 商户", "操作人", "文案", "状态", "替身回执"], rows, "暂无本账号的提交记录") : ""}
  </section>`;
}

async function readGroupSends(ctx, store) {
  if (store.reading || store.sending) return;
  store.reading = true;
  store.readError = "";
  ctx.render();
  try {
    store.snapshot = await ctx.api(GROUP_SEND_PATH);
    const found = list(store.snapshot?.records).find((item) => item.request_id === store.active?.request_id);
    if (found) {
      store.active = {request_id: found.request_id, status: found.status, recorded: true};
      store.submitError = "";
    }
  } catch {
    store.readError = "暂时无法读取授权群或回执；请刷新核对。";
  } finally {
    store.reading = false;
    ctx.render();
  }
}

async function submitGroupSend(ctx, element, store) {
  if (store.active || store.reading || store.sending || store.readError || !element.closest("form")?.reportValidity()) return;
  const {draft} = store;
  const target = groupSendTarget(store);
  const text = draft.text.trim();
  if (!target || !text || !Object.hasOwn(GROUP_SEND_KINDS, draft.kind)
      || draft.kind === "targeted_group_message" && !groupSendMerchantOptions(ctx, target, draft.merchant_query).some((item) => item.value === draft.merchant_id)) {
    store.submitError = "请选择有效的授权群和定向对象，并填写非空文案。";
    ctx.render();
    return;
  }
  const requestId = crypto.randomUUID();
  const body = {...Object.fromEntries(GROUP_SEND_ADDRESS.map((field) => [field, target[field]])),
    request_id: requestId, kind: draft.kind, text,
    ...(draft.kind === "targeted_group_message" ? {merchant_id: draft.merchant_id} : {})};
  store.active = {request_id: requestId};
  store.sending = true;
  store.submitError = "";
  ctx.render();
  try {
    const record = await ctx.api(GROUP_SEND_PATH, {method: "POST", body});
    if (record?.request_id !== requestId || !Object.hasOwn(GROUP_SEND_STATES, record.status)) throw new Error("invalid receipt");
    store.active = {request_id: requestId, status: record.status, recorded: true};
    store.snapshot.records = [record, ...list(store.snapshot.records).filter((item) => item.request_id !== requestId)];
  } catch (error) {
    if ([400, 403].includes(error.status)) {
      store.active = null;
      store.submitError = "未提交：请核对授权范围、商户名录和文案，并刷新后再操作。";
    } else {
      store.submitError = "没有收到可核对的回执。请刷新回执核实，不要重复提交同一动作。";
    }
  } finally {
    store.sending = false;
    ctx.render();
  }
}

function simulationDraft(ctx) {
  const store = ui(ctx);
  const groups = rowsFor(ctx, "groups");
  const group = groups.find((item) => item.id === store.simulation?.group_id) || groups[0];
  if (!store.simulation) {
    const run = list(ctx.state.runs).find((item) => item.run_id === ctx.state.run_id);
    store.simulation = {sender_id: "", group_id: group?.id || "", account_id: group?.account_id || "", text: "", scenario_id: ctx.state.scenario_id || run?.scenario_id || ctx.state.scenario?.id || "overview", minutes: "30"};
  }
  if (!store.simulation.sender_id) store.simulation.sender_id = membersFor(ctx, store.simulation.group_id)[0]?.id || "";
  return store.simulation;
}

function membersFor(ctx, groupId) {
  const group = entity(ctx, "groups", groupId);
  return rowsFor(ctx, "merchants").filter((item) => list(item.groups).includes(groupId) || list(group?.member_ids).includes(item.id));
}

function messageReferences(ctx, message) {
  const ids = new Set([message.id, message.event_id].filter(Boolean));
  const batchIds = [...new Set([message.batch_id, ...list(ctx.state.batches).filter((batch) => list(batch.events).some((event) => ids.has(event.event_id || event.id))).map((batch) => batch.id)].filter(Boolean))];
  const links = [];
  if (["out", "outbound"].includes(message.direction)) links.push({kind: "action", id: message.id});
  for (const [kind, key] of [["demand", "demands"], ["publication", "publications"]]) {
    for (const item of list(ctx.state[key])) {
      if (batchIds.includes(item.batch_id) || batchIds.includes(item.last_batch_id) || list(item.source_batch_ids).some((id) => batchIds.includes(id))) links.push({kind, id: item.id});
    }
  }
  if (!links.length && batchIds.length) links.push({kind: "batch", id: batchIds[0]});
  return links.slice(0, 3).map((link) => button(ctx, {batch: "查看消息批次", demand: "查看求购事项", publication: "查看货源事项", action: "查看执行动作"}[link.kind], "admin-matter", {className: "ghost", data: link})).join("");
}

function messageFeed(ctx, draft) {
  const messages = list(ctx.state.messages).filter((item) => !draft.group_id || item.group_id === draft.group_id).slice(-30);
  if (!messages.length) return empty(ctx, "这个会话还没有消息", environment(ctx).simulationAllowed ? "选择左侧场景，或用下方输入框提交一条模拟消息。" : "当前会话没有可展示的原中台消息记录。");
  return `<div class="admin-message-feed" data-admin-feed>${messages.map((item) => {
    const outbound = ["out", "outbound"].includes(item.direction);
    const identity = outbound ? "自动处理" : `${displayName(ctx, "merchants", item.sender_id)} ${item.sender_id || ""}`;
    const delivery = item.receiver_visible === true ? "收件端已核实" : item.state === "submitted" ? "已提交 · 送达未核实" : item.state === "confirmed" ? "动作已确认 · 收件端未核实" : "送达未核实";
    const label = syntheticItem(ctx, item) ? outbound ? "合成出站 · 不表示真实送达" : "合成入站" : outbound ? delivery : "入站记录";
    return `<article class="admin-message${outbound ? " admin-message-outbound" : ""}"><header><span>${escape(ctx, identity)} · ${escape(ctx, displayName(ctx, "groups", item.group_id))} · ${time(ctx, item.at || item.created_at)} · ${label}</span></header><p>${escape(ctx, item.text || item.content?.text || "无文字消息")}</p>${messageReferences(ctx, item)}</article>`;
  }).join("")}</div>`;
}

function renderSimulation(ctx) {
  const env = environment(ctx);
  const readiness = ctx.state.readiness || {};
  const draft = simulationDraft(ctx);
  const scenarios = [...list(ctx.state.scenarios)].sort((first, second) => SCENE_ORDER.indexOf(first.id) - SCENE_ORDER.indexOf(second.id));
  const selected = scenarios.find((item) => item.id === draft.scenario_id) || scenarios[0];
  const group = entity(ctx, "groups", draft.group_id);
  const merchants = membersFor(ctx, draft.group_id);
  const senderOptions = merchants.map((item) => ({value: item.id, label: `${item.id} · ${item.name || item.id}`}));
  const groups = rowsFor(ctx, "groups").map((item) => ({value: item.id, label: `${item.id} · ${item.name || item.id}`}));
  const steps = list(selected?.steps);
  const run = list(ctx.state.runs).find((item) => item.run_id === ctx.state.run_id);
  const currentScene = run?.scenario_id || ctx.state.scenario_id || "empty";
  const demand = list(ctx.state.demands).find((item) => item.merchant_id === draft.sender_id && item.group_id === draft.group_id && item.result_id);
  const resultLink = demand ? `<a class="button ghost" href="/results/${encoded(demand.result_id)}?viewer_id=${encoded(demand.merchant_id)}" target="_blank" rel="noopener">打开买家结果</a>` : button(ctx, "打开买家结果", "admin-buyer-result", {className: "ghost", disabled: true, disabledReason: "当前商户在此会话尚未生成求购结果"});
  const quickActions = `<span class="muted">关联业务</span><a class="button ghost" href="#business/demand">查看求购事项</a>${resultLink}<a class="button ghost" href="#records">查看运行记录</a>`;
  const execution = env.connected ? `原中台模型 ${readiness.text_model || "未提供"} · 请求 ${readiness.model_requests ?? "未提供"} / 预算 ${readiness.model_request_budget ?? "未提供"} · 原 Worker / Autoloop ${orchestratorState(ctx)}` : "有限场景规则 · 本地合成执行";
  return `${mobileNotice(ctx)}${heading(ctx, env.simulationAllowed ? "把业务跑一遍" : "运行会话", env.simulationAllowed ? "载入场景、提交消息、推进业务时间，再回到业务页核对。" : "查看原中台会话与执行记录，当前运行未开放模拟写入。", `${button(ctx, "保存与导出", "admin-export")}${env.simulationAllowed ? button(ctx, "重置当前演练", "admin-scene-open", {data: {id: currentScene, reset: "true"}, className: "secondary admin-desktop-write"}) : ""}`)}
    <div class="admin-simulation-notice">${ctx.badge(env.chip, "brand")}<span>${escape(ctx, env.description)}</span><small>${escape(ctx, ctx.state.run_id || env.runLabel)}</small></div>
    ${notice(ctx, env.simulationAllowed ? execution : "当前原中台运行未确认是沙盒，场景切换、模拟消息、货盘修改和时间推进已关闭。", env.simulationAllowed ? "brand" : "warning")}
    <div class="admin-simulation-layout">
      <aside class="card admin-scenes">
        <h2>场景库</h2>
        ${env.simulationAllowed && scenarios.length ? scenarios.map((item, index) => `<button type="button" class="admin-scene${selected?.id === item.id ? " selected" : ""}" data-action="admin-scene-select" data-id="${escape(ctx, item.id)}"><strong>${String(index + 1).padStart(2, "0")}  ${escape(ctx, item.title)}</strong><span>${escape(ctx, item.description || "")}</span></button>`).join("") : empty(ctx, env.simulationAllowed ? "未读取到场景目录" : "当前运行未开放演练场景", env.simulationAllowed ? "刷新后重试。" : "会话和执行记录可继续查看。")}
        ${env.simulationAllowed && selected ? button(ctx, "载入选中场景", "admin-scene-open", {className: "primary admin-desktop-write", data: {id: selected.id}}) : ""}
        <p class="admin-scene-caption">${env.simulationAllowed ? `当前选中：${escape(ctx, selected?.title || "未选择")}<br>刷新保留服务端当前运行状态` : "模拟操作仅对服务端明确标记的沙盒运行开放。"}</p>
      </aside>
      <section class="card admin-conversation">
        <header class="admin-conversation-heading"><h2>业务时间 ${time(ctx, ctx.state.now)}</h2><div>${env.simulationAllowed ? button(ctx, "+ 30 分钟", "admin-advance", {data: {minutes: 30}, className: "secondary admin-desktop-write"}) : ""}${button(ctx, env.simulationAllowed ? "货盘变更" : "查看货盘", "admin-catalog-open", {className: "secondary"})}</div></header>
        <form data-admin-form="message" class="admin-composer">
          <div class="admin-message-context">${select(ctx, env.simulationAllowed ? "演练商户" : "商户身份", "sender_id", senderOptions, draft.sender_id, `data-action="admin-input" data-draft="simulation" required${env.simulationAllowed ? "" : " disabled"}`)}${select(ctx, "会话范围", "group_id", groups, draft.group_id, 'data-action="admin-input" data-draft="simulation" required')}<span class="admin-account-caption">接入账号 ${escape(ctx, accountIds(group).join("、") || draft.account_id || "—")}</span></div>
          ${messageFeed(ctx, draft)}
          ${env.simulationAllowed ? `<label class="field admin-field admin-compose-field"><span>编辑并提交模拟消息</span><textarea name="text" rows="3" maxlength="4000" required data-action="admin-input" data-draft="simulation" placeholder="例如：求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台">${escape(ctx, draft.text)}</textarea></label><div class="admin-composer-footer"><small class="muted">${env.connected ? "使用原中台模型、预算和 Worker；提交后查看处理进展" : "超出演练规则的输入会转人工确认"}</small>${button(ctx, "提交模拟消息", "admin-message-send", {className: "primary admin-desktop-write", disabled: !groups.length || !senderOptions.length, disabledReason: "请先载入带有身份和群的场景"})}</div>` : ""}
        </form>
        <footer class="admin-simulation-links">${quickActions}</footer>
        ${env.simulationAllowed ? `<details class="admin-extended-tools"><summary>更多演练操作</summary>
          ${steps.length ? `<div class="admin-example-list"><p>填入此场景的示例消息</p>${steps.map((step, index) => `<button type="button" data-action="admin-example" data-scene="${escape(ctx, selected.id)}" data-index="${index}"><span>${escape(ctx, step.sender_id)} · ${escape(ctx, step.group_id)}</span>${escape(ctx, step.text)}</button>`).join("")}</div>` : ""}
          <div class="admin-clock-tools"><form data-admin-form="clock"><label class="field admin-field"><span>推进业务时间</span><span class="admin-unit-input"><input type="number" name="minutes" min="1" max="44640" step="1" value="${escape(ctx, draft.minutes)}" data-action="admin-input" data-draft="simulation" required><span>分钟</span></span></label>${button(ctx, env.connected ? "推进并提交任务" : "推进并运行", "admin-advance", {className: "secondary admin-desktop-write"})}${button(ctx, env.connected ? "提交到期任务" : "运行到期任务", "admin-run", {className: "secondary admin-desktop-write"})}</form><p class="muted">合成回执不表示真实送达。${env.connected ? "切换场景将改变共享原中台沙盒运行，处理使用原模型预算与 Worker。" : "新演练保留历史文件、策略与范围控制。"}</p></div>
        </details>` : ""}
      </section>
    </div>`;
}

function orchestratorState(ctx) {
  const orchestrator = ctx.state.orchestrator || {};
  const configured = orchestrator.configured ?? ctx.state.readiness?.orchestrator_configured;
  if (orchestrator.connected === true) return "已连接";
  if (configured === false) return "未配置";
  if (configured === true) return orchestrator.connected === false ? "已配置 · 当前不可达" : "已配置 · 连接未核实";
  return "状态未提供";
}

function channelState(mode, configured) {
  if (mode === "synthetic") return "合成通道";
  if (mode === "unconfigured") return "未配置";
  return configuration(configured);
}

function renderSettings(ctx) {
  const env = environment(ctx);
  const readiness = ctx.state.readiness || {};
  const session = ctx.session || {};
  const currentRole = session.role || ctx.state.operator?.role;
  const operator = typeof session.operator === "string" ? session.operator : session.operator?.id || ctx.state.operator?.id || "—";
  const currentName = roleName(currentRole);
  const rows = [
    [`<strong>运营人员</strong><span class="admin-cell-meta">operator · 本地工作台身份</span>`, "查看 / 处理人工待办", "事项暂停与恢复", ctx.badge("策略只读", "neutral"), currentRole === "operator" ? "当前角色" : "可切换"],
    [`<strong>管理员</strong><span class="admin-cell-meta">admin · 本地工作台身份</span>`, "包含运营全部能力", "策略 / 档案 / 范围", ctx.badge("完整管理", "brand"), currentRole === "admin" ? "当前角色" : "需管理员凭据"],
  ];
  const recognition = env.connected ? `原中台识别 · ${configuration(readiness.recognizer_configured)}` : readiness.recognizer === "finite_local_rules" ? "有限规则模拟识别" : "未提供";
  const worker = readiness.worker_path === "local_trade_runner" ? "本机业务处理" : orchestratorState(ctx);
  const modelFields = env.connected ? `${field(ctx, "文本模型", "text_model", readiness.text_model || "未提供", {readonly: true, hint: `视觉模型：${readiness.vision_model || "未提供"}`})}${field(ctx, "模型请求 / 预算", "model_budget", `${readiness.model_requests ?? "未提供"} / ${readiness.model_request_budget ?? "未提供"}`, {readonly: true})}${field(ctx, "业务 Worker", "orchestrator", worker, {readonly: true, hint: `Autoloop：${orchestratorState(ctx)}`})}` : "";
  const channels = `平台：${channelState(readiness.platform_mode, readiness.platform_configured)} / 消息：${channelState(readiness.messenger_mode, readiness.messenger_configured)}`;
  const stock = ["sample", "group_message"].includes(readiness.inventory_data_source) ? field(ctx, "当前货源来源", "inventory_source", readiness.inventory_data_source === "group_message" ? "群内商家商品帖（结构化自报）" : "样本库存", {readonly: true, hint: readiness.inventory_dataset_id}) : "";
  const sending = `发送开关${enabledState(readiness.sending_enabled)} · 飞书${enabledState(readiness.feishu_enabled)} / ${configuration(readiness.feishu_configured)}`;
  const sessionHelp = session.remember_login_enabled ? "退出也会清除本浏览器的一键登录。" : "切换后按对应角色限制操作。";
  const switchRole = button(ctx, currentRole === "admin" ? "切换为运营身份" : "切换为管理员", "admin-role-switch", {className: "secondary admin-desktop-write", data: {role: currentRole === "admin" ? "operator" : "admin"}});
  return `${mobileNotice(ctx)}${heading(ctx, "基础设置", "查看当前工作台身份、权限边界与服务端运行状态。")}<div class="admin-settings-layout"><section class="card admin-identity-card"><h2>当前工作台身份</h2><p class="muted">本地工作台登录与原中台接入账号、买卖商户身份分别校验。</p><div class="admin-field-grid">${field(ctx, "账号", "operator", operator, {readonly: true})}${field(ctx, "角色", "role", currentName, {readonly: true})}${field(ctx, "工作空间", "workspace", env.title, {readonly: true})}${field(ctx, "目录范围", "scope", scopeText(ctx), {readonly: true})}</div><div class="admin-rule"></div><footer class="admin-card-footer"><span class="muted">${sessionHelp}</span><div class="actions admin-session-actions">${switchRole}${button(ctx, "退出登录", "logout")}</div></footer></section><section class="card admin-context-card admin-environment-card"><h2>运行环境</h2><p class="muted">${escape(ctx, env.description)}</p>${field(ctx, "业务判定", "recognition", recognition, {readonly: true})}${modelFields}${field(ctx, "平台 / 消息通道", "connection", channels, {readonly: true})}${stock}${field(ctx, "消息发送 / 飞书通知", "sending", sending, {readonly: true})}<p class="admin-help">配置状态只表示服务端已提供配置。执行结果与收件端送达以运行记录和独立回执为准；合成回执不表示真实送达。</p></section></div><section class="card admin-directory-card"><div class="admin-table-heading"><h2>角色与操作范围</h2><p class="muted">服务端与界面共同校验角色权限。</p></div>${table(ctx, ["角色", "业务操作", "控制范围", "管理权限", "当前身份"], rows)}</section>${notice(ctx, "运营提示：可处理业务和待办，策略、接入档案与大范围启停为只读。")}`;
}

export function renderAdminPage(page, ctx) {
  const renderers = {policies: (ctx) => renderPolicies(ctx) + (ctx.session?.role === "reply_admin" ? "" : renderSales(ctx) + renderWecomRules(ctx) + renderGroupInviteSync(ctx) + renderGroupInvite(ctx)), accounts: (ctx) => renderAccounts(ctx) + renderGroupSends(ctx), simulation: renderSimulation, settings: renderSettings};
  return renderers[page] ? `<div class="admin-page">${renderers[page](ctx)}</div>` : "";
}

function requireDesktop(ctx) {
  if (mobile()) throw new Error("请在电脑端完成此操作，手机端可继续查看当前状态。");
}

function requireAdmin(ctx) {
  if (!admin(ctx)) throw new Error("当前运营身份只能查看此配置。请使用管理员身份完成修改。");
}

function requireSimulation(ctx) {
  if (!environment(ctx).simulationAllowed) throw new Error("当前原中台运行未确认是沙盒，模拟写入已关闭。请查看当前运行记录。");
}

function formData(form) {
  return Object.fromEntries(new FormData(form));
}

function reloadReplyTemplates(ctx) {
  const store = replyTemplatesState(ctx);
  if (!store.values || Object.keys(WECOM_REPLY_FIELDS).every((name) => store.values[name] === store.draft[name])) {
    return loadWecomReplyTemplates(ctx, true);
  }
  ctx.openModal({title: "载入最新企微回复文案", subtitle: "此操作不会发送消息", body: notice(ctx, "成功载入后，服务端文案将替换当前未保存的草稿。", "warning"), footer: footer(ctx, "载入最新文案"), onSubmit: async () => {
    ctx.closeModal();
    await loadWecomReplyTemplates(ctx, true);
  }});
}

export async function saveWecomReplyTemplates(ctx, form) {
  requireDesktop(ctx);
  if (!canEditReplyTemplates(ctx)) throw new Error("此操作需要文案配置权限");
  const store = replyTemplatesState(ctx);
  if (!store.values || store.loading || store.saving || store.conflicted) return;
  store.draft = formData(form);
  store.error = "";
  const [groupResult, otherResult] = WECOM_REPLY_RESULTS;
  for (const [name, label] of Object.entries(WECOM_REPLY_FIELDS)) {
    const template = (store.draft[name] || "").trim();
    if (!template || [...template].length > WECOM_REPLY_LIMIT) {
      store.error = `「${label}」文案须填写 1 至 ${WECOM_REPLY_LIMIT} 字。`;
    } else if (name !== "new_seller" && (template.split(groupResult).length !== 2 || template.split(otherResult).length !== 2
        || template.indexOf(groupResult) > template.indexOf(otherResult))) {
      store.error = `「${label}」文案须按 {group_result}、{other_result} 的顺序各保留一次。`;
    }
    if (store.error) { ctx.render(); return; }
  }
  store.saving = true;
  ctx.render();
  try {
    const body = {...Object.fromEntries(Object.keys(WECOM_REPLY_FIELDS).map((name) => [name, store.draft[name].trim()])),
      expected_version: store.values._version};
    applyReplyTemplates(store, await ctx.api(WECOM_REPLY_PATH, {method: "PUT", body}));
    reflectGlobalReplies(ctx, store.values);
    ctx.toast("企微回复文案已保存；未启用或执行外发。");
  } catch (error) {
    if (error.status === 409) store.conflicted = true;
    else if (error.status === 400) store.error = "未保存：请检查是否使用了其他占位、写死的数量、链接、可售承诺或不支持的字符。";
    else if (error.status === 403) store.error = "当前身份无权保存文案，或页面会话已失效。请用管理员身份重新登录。";
    else store.error = "未能确认文案已保存，草稿保留。请载入最新文案核对后再试。";
  } finally {
    store.saving = false;
    ctx.render();
  }
}

function integer(value, title, minimum = 0) {
  if (value === "" || value === undefined || value === null || !Number.isSafeInteger(Number(value)) || Number(value) < minimum) throw new Error(`${title}须填写不小于 ${minimum} 的整数。`);
  return Number(value);
}

function nonnegative(value, title) {
  if (value === "" || value === undefined || value === null || !Number.isFinite(Number(value)) || Number(value) < 0) throw new Error(`${title}须填写有效的非负数字。`);
  return Number(value);
}

function policyBody(ctx, form) {
  const draft = policyDraft(ctx);
  if (form) {
    draft.draft = {...formData(form), automation_enabled: form.elements.automation_enabled.checked};
    draft.dirty = true;
  }
  const values = draft.draft;
  const hours = (value, label, maximum = 23) => {
    if (!/^\d{2}:00$/.test(value || "")) throw new Error(`${label}请使用整点时间。`);
    const hour = Number(value.slice(0, 2));
    if (hour > maximum) throw new Error(`${label}不在有效范围内。`);
    return hour;
  };
  const start = hours(values.followup_start_hour, "开始时间");
  const end = hours(values.followup_end_hour, "结束时间", 24);
  if (start >= end) throw new Error("结束时间须晚于开始时间，首版使用同一天的发送时段。");
  const minutes = nonnegative(values.aggregate_minutes, "跟进间隔");
  const seconds = Math.round(minutes * 60);
  if (Math.abs(minutes * 60 - seconds) > 0.000001 || seconds > 86400) throw new Error("跟进间隔须精确到整秒，且不超过 1440 分钟。");
  return {expected_version: draft.version, values: {
    automation_enabled: values.automation_enabled === true,
    batch_seconds: integer(values.batch_seconds, "合批间隔"),
    aggregate_seconds: seconds,
    followup_daily_limit: integer(values.followup_daily_limit, "单事项每日跟进上限", 1),
    followup_start_hour: start,
    followup_end_hour: end,
    unanswered_limit: integer(values.unanswered_limit, "无回应上限", 1),
  }};
}

function footer(ctx, confirm, options = {}) {
  return `<button type="button" class="button secondary" data-modal-close>取消</button><button type="submit" class="button ${options.danger ? "danger" : "primary"}" data-modal-submit>${escape(ctx, confirm)}</button>`;
}

async function previewPolicy(ctx, element) {
  requireAdmin(ctx);
  const form = element.closest("form");
  if (form && !form.reportValidity()) return;
  const body = policyBody(ctx, form);
  const preview = await ctx.api("/api/workbench/policies/preview", {method: "POST", body});
  const changes = list(preview.changes);
  if (!changes.length) { ctx.toast("策略与当前生效值一致，无需保存。"); return; }
  const policy = policyDraft(ctx);
  const rows = changes.map((item) => [escape(ctx, POLICY_FIELDS[item.key] || item.key), escape(ctx, policyValue(ctx, item.key, item.before)), `<strong>${escape(ctx, policyValue(ctx, item.key, item.after))}</strong>`]);
  ctx.openModal({
    title: "策略变更预览",
    subtitle: `基于 v${body.expected_version} · 确认后影响后续自动化判断`,
    body: `${table(ctx, ["策略项", "当前值", "变更后"], rows)}${notice(ctx, `将重新评估 ${preview.affected_tasks ?? "尚未返回数量的"} 个未提交任务。已用额度、已提交和结果未知的动作保留。`, "warning")}${field(ctx, "修改原因", "reason", policy.reason, {required: true, maxlength: 500})}`,
    footer: footer(ctx, "确认生效"),
    onSubmit: async (data) => {
      requireDesktop(ctx);
      requireAdmin(ctx);
      policy.reason = String(data.reason || "").trim();
      if (!policy.reason) throw new Error("请填写本次修改原因。");
      try {
        await ctx.api("/api/workbench/policies", {method: "POST", body: {...body, reason: policy.reason}});
      } catch (error) {
        if (error.status === 409) { policy.conflicted = true; await ctx.refresh(); }
        throw error;
      }
      delete ui(ctx).policy;
      ctx.closeModal();
      await ctx.refresh();
      ctx.toast("策略已确认生效，后续任务按新规则重新评估。");
    },
  });
}

function openDirectoryEdit(ctx, element) {
  requireAdmin(ctx);
  const kind = element.dataset.kind;
  const collection = {account: "accounts", group: "groups", merchant: "merchants"}[kind];
  const item = entity(ctx, collection, element.dataset.id);
  if (!item) throw new Error("档案已发生变化，请刷新后重试。");
  const associations = kind === "account" ? rowsFor(ctx, "groups").filter((group) => accountIds(group).includes(item.id)).map((group) => `${group.id} · ${group.name}`).join("、") : kind === "group" ? accountIds(item).join("、") : list(item.groups).join("、");
  const title = {account: "编辑接入账号", group: "编辑群档案", merchant: "编辑商户档案"}[kind];
  ctx.openModal({
    title,
    subtitle: `本地档案 · ${item.id}`,
    body: `${notice(ctx, kind === "account" ? `接入账号 ${item.id} 负责消息接入，与买卖商户是不同对象。` : "修改工作台显示名称，不修改真实微信资料或平台档案。")}${field(ctx, "档案编号", "id", item.id, {readonly: true})}${field(ctx, "显示名称", "name", item.name || item.id, {required: true, maxlength: 80})}${field(ctx, kind === "account" ? "关联群 · 当前只读" : "关联范围 · 当前只读", "groups", associations || "暂无关联", {readonly: true, hint: "关联关系尚未开放修改；本次仅保存显示名称。"})}<p class="admin-help">档案名称用于工作台展示；接入状态与群关系以服务端快照为准。</p>`,
    footer: footer(ctx, "保存本地档案"),
    onSubmit: async (data) => {
      requireDesktop(ctx);
      requireAdmin(ctx);
      const name = String(data.name || "").trim();
      if (!name) throw new Error("请输入显示名称。");
      await ctx.api(`/api/workbench/directory/${kind}/${encoded(item.id)}`, {method: "POST", body: {name}});
      ctx.closeModal();
      await ctx.refresh();
      ctx.toast("本地档案名称已保存。");
    },
  });
}

function openControl(ctx, element) {
  requireAdmin(ctx);
  const kind = element.dataset.kind;
  const id = element.dataset.id;
  const pause = element.dataset.paused === "true";
  const item = entity(ctx, kind === "account" ? "accounts" : "groups", id);
  if (!item) throw new Error("未找到此运行范围，请刷新后重试。");
  const parent = paused(ctx, "global", "all") || kind === "group" && accountIds(item).some((accountId) => paused(ctx, "account", accountId));
  ctx.openModal({
    title: `${pause ? "暂停" : "恢复"}${kind === "account" ? "账号" : "群"}自动化`,
    subtitle: `${item.name || id} · ${id}`,
    body: `${notice(ctx, pause ? "只暂停所选范围的新自动动作，继续接收并记录入站消息。其他获准范围可以继续。" : "恢复后按最新业务状态重新判断，不补发过期动作；已提交和结果未知的动作继续核对。", "warning")}${!pause && parent ? notice(ctx, "仍有上级范围暂停。解除当前暂停不会绕过账号或全局约束。", "warning") : ""}${field(ctx, "操作原因", "reason", "", {required: true, maxlength: 500})}`,
    footer: footer(ctx, pause ? "确认暂停" : "确认恢复", {danger: pause}),
    onSubmit: async (data) => {
      requireDesktop(ctx);
      requireAdmin(ctx);
      const reason = String(data.reason || "").trim();
      if (!reason) throw new Error("请填写操作原因。");
      await ctx.api("/api/workbench/controls", {method: "POST", body: {scope_type: kind, scope_id: id, paused: pause, reason}});
      ctx.closeModal();
      await ctx.refresh();
      ctx.toast(`${id} 的${pause ? "暂停" : "恢复"}决定已保存${!pause && parent ? "，仍受上级暂停约束" : ""}。`);
    },
  });
}

function openPermissions(ctx, groupId) {
  const group = entity(ctx, "groups", groupId);
  if (!group) throw new Error("群档案已发生变化，请刷新后重试。");
  const permissions = permissionMap(ctx);
  const merchants = rowsFor(ctx, "merchants");
  const rows = merchants.map((item) => {
    const visible = permissionsFor(permissions, item.id);
    return [
      `<strong>${escape(ctx, item.id)}</strong><span class="admin-cell-meta">${escape(ctx, merchantRole(item))} · ${escape(ctx, item.name || item.id)}</span>`,
      visible ? `<label class="admin-checkbox"><input type="checkbox"${visible.includes(groupId) ? " checked" : ""} disabled><span>允许查看</span></label>` : "未提供权限快照",
      visible ? escape(ctx, visible.filter((id) => id !== groupId).join("、") || "无其他群") : "—",
    ];
  });
  ctx.openModal({
    title: "群商户权限",
    subtitle: `${groupId} · ${group.name || "群档案"}`,
    body: `${notice(ctx, "当前可查看商户货源可见范围；权限调整暂不可用。")}${table(ctx, ["商户 / 业务身份", "本群货源", "其他可见群"], rows)}${notice(ctx, "暂停群或账号只阻止对应自动动作；入站照收，其他获准范围继续。", "warning")}`,
    footer: `<button type="button" class="button secondary" data-modal-close>关闭</button><button type="button" class="button primary" disabled>权限调整暂不可用</button>`,
  });
}

function openScene(ctx, scenarioId, reset = false) {
  requireSimulation(ctx);
  const env = environment(ctx);
  const scenario = list(ctx.state.scenarios).find((item) => item.id === scenarioId);
  if (!scenario) throw new Error("场景目录已变化，请刷新后重新选择。");
  ctx.openModal({
    title: env.connected ? "切换原中台沙盒场景" : reset ? "重置当前演练" : scenarioId === "empty" ? "创建新的空白演练" : "载入演练场景",
    subtitle: scenario.title,
    body: `${notice(ctx, env.connected ? "本次将切换共享原中台的沙盒运行，其他使用此原中台的页面也会看到变化。场景输入将提交给原中台，使用原模型、模型预算和 Worker / Autoloop 处理。" : reset ? "将按当前场景创建新的独立演练。原演练历史文件、自动化策略和运行范围控制都会保留。" : "将创建新的独立演练。当前历史文件、自动化策略和运行范围控制都会保留。", "warning")}<p class="admin-modal-description">${escape(ctx, scenario.description || "")}</p><p class="admin-help">${env.connected ? "这会改变原中台当前运行。可以先导出当前记录；任务提交不代表模型处理完成。" : "可以先保存当前记录，再开始新场景。"}</p>${button(ctx, "先保存与导出", "admin-export", {className: "secondary"})}`,
    footer: footer(ctx, reset ? "确认重置演练" : scenarioId === "empty" ? "确认新建演练" : "确认载入场景"),
    onSubmit: async () => {
      requireDesktop(ctx);
      requireSimulation(ctx);
      await ctx.api("/api/simulation/scenes", {method: "POST", body: {scenario_id: scenarioId}});
      delete ui(ctx).simulation;
      ctx.closeModal();
      await ctx.refresh();
      const draft = simulationDraft(ctx);
      draft.scenario_id = scenarioId;
      ctx.render();
      ctx.toast(env.connected ? "原中台沙盒场景已切换，场景输入已提交。处理进展以原 Worker 运行记录为准。" : "新演练已创建，历史、策略与范围控制保留。");
    },
  });
}

function safeProductTitle(product) {
  return product.title || [product.model, product.capacity, product.condition].filter(Boolean).join(" · ") || product.id;
}

function allianceSourceLabel(source) {
  return {external_view: "联盟在架视图", internal_index: "内部索引"}[source] || source || "—";
}

function allianceExtractionLabel(source) {
  return {model: "模型抽取", deterministic: "规则抽取", deterministic_partial: "规则部分抽取"}[source] || source || "—";
}

function alliancePrice(priceFen) {
  const value = Number(priceFen);
  return Number.isFinite(value) ? `¥${(value / 100).toFixed(2)}` : "—";
}

function allianceProductLine(ctx, row) {
  const fields = row.extracted || {};
  const details = [fields.brand, fields.model, fields.capacity, fields.color, fields.condition].filter(Boolean).join(" · ");
  return `<strong>${escape(ctx, row.title || details || row.id)}</strong>${details ? `<span class="admin-cell-meta">${escape(ctx, details)}</span>` : ""}<span class="admin-cell-meta">${escape(ctx, row.id)} · ${escape(ctx, allianceSourceLabel(row.source))} · ${escape(ctx, allianceExtractionLabel(row.extraction_source))}</span>`;
}

function allianceSellerLine(ctx, row) {
  const group = row.seller_group_name || row.seller_group_id || "—";
  const flag = row.seller_active_flag;
  const membership = flag === 1 ? ctx.badge("在群", "brand") : flag === 0 ? ctx.badge("已退群", "neutral") : "";
  return `<span class="admin-cell-meta">${escape(ctx, row.seller_uid)}</span><span class="admin-cell-meta">${escape(ctx, group)}${membership ? ` ${membership}` : ""}</span>`;
}

async function openAllianceCatalog(ctx, groupId) {
  let data;
  let failure = "";
  try {
    const result = await ctx.api(ALLIANCE_ONSALE_PATH + (groupId ? `?group_id=${encodeURIComponent(groupId)}` : ""));
    const selected = list(result.groups).find(group => group.group_id === result.group_id);
    if ((groupId && result.group_id !== groupId) || list(result.rows).some(row => !selected?.trade_group_id
        || row.seller_group_id !== selected.trade_group_id || row.seller_group_name !== (selected.trade_group_name || selected.name))) {
      throw new Error("货盘与所选群不一致，请重新读取。");
    }
    data = result;
  } catch (error) {
    failure = error?.message || "读取联盟在架货失败，请检查连接后重试。";
  }
  const rows = list(data?.rows).map((row) => [allianceProductLine(ctx, row), alliancePrice(row.price_fen),
    ctx.badge(allianceExtractionLabel(row.extraction_source), row.extraction_source === "model" ? "brand" : "neutral"),
    allianceSellerLine(ctx, row), escape(ctx, ctx.formatTime(row.refreshed_at, true))]);
  const updated = data?.observed_at ? ` · 导出时间 ${escape(ctx, ctx.formatTime(data.observed_at, true))}` : "";
  const groups = list(data?.groups);
  const current = groups.find(group => group.group_id === data.group_id);
  const buttons = groups.map(group => button(ctx, group.name + (group.trade_group_id ? "" : " · 待核实"), "admin-catalog-open",
    {className: group === current ? "primary" : "secondary", data: {"group-id": group.group_id}})).join("");
  const notices = [];
  if (failure) notices.push(notice(ctx, failure, "warning"));
  else if (!data?.enabled) notices.push(notice(ctx, "尚未接入联盟在架货盘。"));
  else if (!current) notices.push(notice(ctx, groups.length ? "请选择要查看的群。" : "暂无可核实的授权群。"));
  else if (data?.available === false) notices.push(notice(ctx, `联盟在架导出暂不可用：${data.last_error || "最近一次导出未完成"}。`, "warning"));
  else if (data?.complete === false) notices.push(notice(ctx, "本次导出覆盖不完整。", "warning"));
  if (data?.truncated) notices.push(notice(ctx, `当前仅显示前 ${data.rows.length} 条，共 ${data.total_rows} 条。`, "warning"));
  const mapped = current?.trade_group_name && current.trade_group_name !== current.name ? ` · 货盘：${current.trade_group_name}` : "";
  ctx.openModal({title: "联盟在架货", subtitle: current ? `${current.name}${mapped} · ${current.trade_group_id || "群 ID 待核实"} · 共 ${data.total_rows} 行${updated}` : "按发布群查看",
    body: `<div class="actions">${buttons}</div>${notices.join("")}${current?.trade_group_id ? notice(ctx, "按商品创建时唯一有效的贸易群推断发布群，仅显示卖家仍在所选货盘对应贸易群的在架商品。归属不明的商品不列入。") + table(ctx, ["商品 / 解析", "价格", "解析方式", "卖家 / 发布群", "更新"], rows, "当前快照暂无可核实的货盘商品") : ""}`,
    footer: `<button type="button" class="button secondary" data-modal-close>关闭</button>`});
}

function openCatalog(ctx, groupId) {
  const env = environment(ctx);
  if (env.connected && !env.simulationAllowed) return openAllianceCatalog(ctx, groupId);
  const products = list(ctx.state.products);
  const rows = products.map((item) => [`<strong>${escape(ctx, safeProductTitle(item))}</strong><span class="admin-cell-meta">${escape(ctx, item.id)} · ${escape(ctx, item.seller_id)} · ${escape(ctx, item.group_id)}</span>`, item.price === undefined ? "未提供" : `¥${escape(ctx, item.price)}`, item.quantity === undefined ? "未提供" : `${escape(ctx, item.quantity)} 台`, ctx.badge(PRODUCT_STATES[item.status] || "状态待确认", item.status === "available" ? "brand" : "neutral"), env.simulationAllowed ? button(ctx, "修改", "admin-product-edit", {className: "ghost admin-desktop-write", data: {id: item.id}}) : "只读"]);
  ctx.openModal({title: env.simulationAllowed ? "模拟货盘" : "货盘快照", subtitle: env.connected ? env.simulationAllowed ? "修改共享原中台沙盒货盘；后续业务处理使用原 Worker。" : "当前原中台运行未开放模拟货盘修改。" : "修改当前本地演练的合成商品。", body: `${notice(ctx, env.simulationAllowed ? "商品状态、价格和库存来自当前沙盒，不代表真实商品或成交。" : "仅展示当前快照提供的商品。未返回商品不代表真实货盘为空。")}${table(ctx, ["商品 / 来源", "价格", "库存", "状态", "操作"], rows, "当前快照未提供商品")}`, footer: `<button type="button" class="button secondary" data-modal-close>关闭</button>${env.simulationAllowed ? button(ctx, "新增模拟商品", "admin-product-edit", {className: "primary admin-desktop-write"}) : ""}`});
}

function openProduct(ctx, productId) {
  requireSimulation(ctx);
  const env = environment(ctx);
  const item = list(ctx.state.products).find((product) => product.id === productId);
  if (productId && !item) throw new Error("商品已发生变化，请重新打开货盘。");
  const product = item || {};
  const sellers = rowsFor(ctx, "merchants").filter((merchant) => ["seller", "both"].includes(merchant.role));
  const sellerOptions = (sellers.length ? sellers : rowsFor(ctx, "merchants")).map((merchant) => ({value: merchant.id, label: `${merchant.id} · ${merchant.name || merchant.id}`}));
  const groups = rowsFor(ctx, "groups").map((group) => ({value: group.id, label: `${group.id} · ${group.name || group.id}`}));
  ctx.openModal({
    title: item ? "修改模拟商品" : "新增模拟商品",
    subtitle: env.connected ? "共享原中台沙盒货盘 · 不修改正式库存" : "受控货盘字段 · 不修改正式库存",
    body: `${notice(ctx, env.connected ? "变更将提交到共享原中台沙盒货盘。相关事项的后续判断与原模型、预算及 Worker 共用运行环境。" : "保存后记录货盘变化，并按最新库存和权限重新评估相关事项。")}${field(ctx, "商品编号", "id", product.id || "", {readonly: Boolean(item), required: true, maxlength: 80})}<div class="admin-field-grid">${select(ctx, "卖家身份", "seller_id", sellerOptions, product.seller_id || sellerOptions[0]?.value, item ? "disabled" : "required")}${select(ctx, "来源群", "group_id", groups, product.group_id || groups[0]?.value, item ? "disabled" : "required")}${field(ctx, "型号", "model", product.model || "", {required: true, maxlength: 100})}${field(ctx, "容量", "capacity", product.capacity || "", {maxlength: 40})}${field(ctx, "成色", "condition", product.condition || "", {maxlength: 80})}${field(ctx, "颜色", "color", product.color || "", {maxlength: 40})}${field(ctx, "价格", "price", product.price ?? "", {type: "number", required: true, min: 0, step: 0.01})}${field(ctx, "可售数量", "quantity", product.quantity ?? "", {type: "number", required: true, min: 0, step: 1})}</div>${select(ctx, "商品状态", "status", Object.entries(PRODUCT_STATES).map(([value, label]) => ({value, label})), product.status || "available")}`,
    footer: footer(ctx, "保存模拟货盘"),
    onSubmit: async (data) => {
      requireDesktop(ctx);
      requireSimulation(ctx);
      const id = String(item?.id || data.id || "").trim();
      if (!id) throw new Error("请填写商品编号。");
      if (!item && list(ctx.state.products).some((candidate) => candidate.id === id)) throw new Error("此商品编号已存在，请使用新编号。");
      const patch = {id, seller_id: item?.seller_id || data.seller_id, group_id: item?.group_id || data.group_id, model: String(data.model || "").trim(), capacity: String(data.capacity || "").trim(), condition: String(data.condition || "").trim(), color: String(data.color || "").trim(), price: nonnegative(data.price, "商品价格"), quantity: integer(data.quantity, "可售数量"), status: data.status};
      if (!patch.model) throw new Error("请填写商品型号。");
      if (patch.status === "sold" && patch.quantity !== 0) throw new Error("已售完商品的可售数量须为 0。");
      if (!item) patch.stock_id = id;
      await ctx.api("/api/simulation/catalog", {method: "POST", body: {products: {upsert: [patch]}}});
      ctx.closeModal();
      await ctx.refresh();
      ctx.toast(env.connected ? "原中台沙盒货盘变更已提交。后续业务判断以事项和运行记录为准。" : "模拟货盘已保存。处理进展以事项和运行记录为准。");
    },
  });
}

function openRoleSwitch(ctx, targetRole) {
  const role = ["admin", "reply_admin"].includes(targetRole) ? targetRole : "operator";
  const replyOnly = role === "reply_admin";
  const details = replyOnly ? notice(ctx, "文案配置账号仅能修改企微求购回复文案，不能处理事项、修改其他策略或发送消息。")
    : `<div class="admin-role-summary"><strong>运营可以处理</strong><p>查看业务和执行记录 · 处理团队人工待办<br>纠正事项信息 · 暂停与恢复单个事项</p><strong>管理员额外负责</strong><p>自动化策略 · 账号与群档案 · 群 / 账号 / 全局控制</p></div>${notice(ctx, "运营写入管理配置会由服务端拒绝；切换到管理员需要管理员凭据。", "warning")}`;
  ctx.openModal({
    title: `切换到${roleName(role)}身份`,
    subtitle: "本地工作台登录 · 按服务端会话校验权限",
    body: `${notice(ctx, "切换会重新登录本地工作台，并读取对应角色的实际权限。工作台登录与原中台接入账号、买卖商户身份分别校验，当前业务记录保留。")}${details}${field(ctx, "工作台账号", "username", replyOnly ? "" : role, {required: true, autocomplete: "username"})}${field(ctx, "密码", "password", "", {type: "password", required: true, autocomplete: "current-password"})}${environment(ctx).connected || replyOnly ? "" : button(ctx, "填入默认本地工作台凭据", "admin-role-demo", {className: "ghost", data: {role}})}<p class="admin-help">请使用本地工作台启动配置中的凭据。</p>`,
    footer: footer(ctx, "登录并切换身份"),
    onSubmit: async (data) => {
      requireDesktop(ctx);
      await ctx.api("/api/session", {method: "POST", body: {username: data.username, password: data.password}});
      ctx.closeModal();
      window.location.reload();
    },
  });
}

async function exportRun(ctx) {
  const data = await ctx.api("/api/simulation/export");
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = `gewei-workbench-${String(ctx.state.run_id || "local").replace(/[^a-zA-Z0-9_-]/g, "_")}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  ctx.toast(environment(ctx).connected ? "已导出当前原中台运行记录，原始合成标识与回执状态保留。" : "已导出当前本地演练记录，合成标识保留。");
}

function updateDraft(ctx, element) {
  const value = element.type === "checkbox" ? element.checked : element.value;
  if (element.dataset.draft === "tag-contacts") {
    const store = groupInviteSyncState(ctx);
    const draft = store.tagDraft;
    if (!draft || store.tagBusy || store.snapshot?.tag_schedule?.enabled || !admin(ctx) || mobile()) return;
    if (element.name === "choose") {
      if (value) draft.accounts[element.value] ??= "";
      else delete draft.accounts[element.value];
    } else if (["target", "tags", "interval_minutes"].includes(element.name)) {
      draft[element.name] = value;
    }
    store.tagDirty = true;
    const buttons = element.closest("form")?.querySelectorAll('[data-action="admin-tag-contacts-write"],[data-action="admin-tag-contacts-enable"]');
    buttons?.forEach(button => { button.disabled = true; });
    if (element.type === "checkbox") ctx.render();
    return;
  }
  if (element.dataset.draft === "sale") return saleInput(ctx, element, value);
  if (element.dataset.draft === "reply-configuration") {
    const store = replyConfigurationState(ctx);
    if (store.busy) return;
    if (element.name === "reply_configuration_scenario") {
      if (!Object.hasOwn(store.scenarios, value) || store.snapshot.scenario === value) return;
      store.otherDrafts.set(store.snapshot.scenario, store.drafts);
      store.snapshot = store.scenarios[value];
      store.drafts = store.otherDrafts.get(value) || new Map();
      store.otherDrafts.delete(value);
      if (store.route && !replyConfigurationEntry(store)) store.route = "";
      Object.assign(store, {preview: null, previewEvent: "", newVariable: "", feedback: ""});
      ctx.render();
      return;
    }
    if (element.name === "reply_configuration_route") {
      if (value && !list(store.snapshot?.routes).some(entry => groupSendKey(entry.route) === value)) return;
      store.route = value;
      store.preview = null;
      store.previewEvent = "";
      store.newVariable = "";
      store.feedback = "";
      ctx.render();
      return;
    }
    if (element.name === "preview_event" && store.route && ctx.session?.role !== "reply_admin") {
      store.previewEvent = value;
      store.preview = null;
      ctx.render();
      return;
    }
    if (!canEditReplyTemplates(ctx) || mobile() || store.conflicted) return;
    const draft = replyConfigurationDraft(store);
    if (!draft) return;
    if (element.name === "new_variable") {
      store.newVariable = value;
      return;
    }
    if (element.name.startsWith("variable_mode_") && store.route) {
      const name = element.name.slice("variable_mode_".length);
      if (!replyVariableNames(store, draft).includes(name) || !["inherit", "override"].includes(value)) return;
      const previous = Object.hasOwn(draft.variables, name) ? draft.variables[name].value : "";
      draft.variables = {...draft.variables, [name]: {mode: value, value: previous}};
    } else if (element.name.startsWith("variable_value_")) {
      const name = element.name.slice("variable_value_".length);
      if (!Object.hasOwn(draft.variables, name) || (store.route && draft.variables[name].mode !== "override")) return;
      draft.variables = {...draft.variables, [name]: store.route ? {mode: "override", value} : value};
    } else if (element.name.startsWith("mode_") && store.route) {
      const field = element.name.slice(5);
      if (!Object.hasOwn(REPLY_CONFIGURATION_FIELDS, field) || !["inherit", "override"].includes(value)) return;
      draft.modes[field] = value;
    } else if (Object.hasOwn(REPLY_CONFIGURATION_FIELDS, element.name) && (!store.route || draft.modes[element.name] === "override")) {
      draft.values[element.name] = value;
    } else return;
    store.preview = null;
    store.feedback = "";
    ctx.render();
    return;
  }
  if (["group-whitelist-query", "global-employee-query"].includes(element.dataset.draft)) {
    const store = element.dataset.draft === "group-whitelist-query" ? groupWhitelistState(ctx) : globalEmployeeState(ctx);
    store.query = value;
    const start = element.selectionStart;
    const end = element.selectionEnd;
    ctx.render();
    const replacement = document.querySelector(`input[name="${element.name}"]`);
    replacement?.focus();
    replacement?.setSelectionRange(start, end);
    return;
  }
  if (element.dataset.draft === "employee-domain") {
    selectGlobalDomain(globalEmployeeState(ctx), value);
    ctx.render();
    return;
  }
  if (element.dataset.draft === "global-employee") {
    const store = globalEmployeeState(ctx);
    const domain = list(store.snapshot?.domains).find((row) => row.domain_id === store.domain);
    if (admin(ctx) && !mobile() && !store.busy && !store.stale && domain?.available
        && domain.members.some((member) => member.member_id === element.value)) {
      if (value) store.selected.add(element.value);
      else store.selected.delete(element.value);
      if (domain.members.some((member) => member.member_id === element.value && member.groups.length
          && ["review", "legacy_conflict"].includes(member.status))) store.reviewed.add(element.value);
    }
    return;
  }
  if (element.dataset.draft === "patrol-group") {
    choosePatrolGroup(ctx, element, value);
    return;
  }
  if (element.dataset.draft === "group-whitelist") {
    updateGroupWhitelistDraft(ctx, element, value);
    return;
  }
  if (["patrol-member", "patrol-member-query"].includes(element.dataset.draft) && canReadPatrolMembers(ctx)) {
    const store = patrolMemberState(ctx);
    if (!store.snapshot) return;
    const panel = element.closest?.(".admin-patrol-card");
    if (element.dataset.draft === "patrol-member-query") {
      store.query = value;
      const query = store.query.trim().toLowerCase();
      const rows = [...(panel?.querySelectorAll("[data-patrol-member-search]") || [])];
      for (const row of rows) row.hidden = !row.dataset.patrolMemberSearch.includes(query);
      const feedback = panel?.querySelector("[data-patrol-search-status]");
      if (feedback) feedback.textContent = rows.some((row) => !row.hidden) ? "" : "没有匹配的成员。";
    } else if (patrolCanEdit(ctx, store) && store.snapshot.members.some((member) => member.member_id === element.value)) {
      if (value) store.selected.add(element.value);
      else store.selected.delete(element.value);
      const status = panel?.querySelector("[data-patrol-selection]");
      const confirm = panel?.querySelector('[data-action="admin-patrol-members-confirm"]');
      if (status) status.textContent = patrolSelectionText(store);
      if (confirm) {
        confirm.disabled = !patrolCanConfirm(ctx, store);
        confirm.title = confirm.disabled ? "名单未变化" : "";
      }
    }
    return;
  }
  if (element.dataset.draft === "wecom-rules") {
    const store = ruleState(ctx);
    if (store.busy) return;
    if (element.name === "rule_route") {
      selectRuleRoute(store, value);
      ctx.render();
    } else if (admin(ctx) && !mobile() && store.modes && Object.hasOwn(store.modes, element.name.replace(/^reply_mode_/, ""))) {
      store.modes[element.name.slice("reply_mode_".length)] = value;
      store.dirty = true;
      ctx.render();
    } else if (admin(ctx) && !mobile() && store.draft && Object.hasOwn(store.draft, element.name)) {
      store.draft[element.name] = value;
      store.dirty = true;
    }
  }
  if (element.dataset.draft === "group-send" && canGroupSend(ctx)) {
    const store = groupSendState(ctx);
    if (store.active || store.reading || store.sending || store.readError || !Object.hasOwn(store.draft, element.name)) return;
    store.draft[element.name] = value;
    if (["kind", "target"].includes(element.name)) {
      store.draft.merchant_id = "";
      store.draft.merchant_query = "";
      ctx.render();
    } else if (element.name === "merchant_query") {
      const options = groupSendMerchantOptions(ctx, groupSendTarget(store), value);
      if (!options.some((item) => item.value === store.draft.merchant_id)) store.draft.merchant_id = "";
      const panel = element.closest?.(".admin-group-send");
      const merchant = panel?.querySelector('select[name="merchant_id"]');
      const feedback = panel?.querySelector("[data-group-send-search-feedback]");
      if (merchant) merchant.innerHTML = renderOptions(ctx, [GROUP_SEND_PLACEHOLDER, ...options], store.draft.merchant_id);
      if (feedback) feedback.textContent = groupSendSearchFeedback(options);
    }
  }
  if (element.dataset.draft === "wecom-reply-templates" && canEditReplyTemplates(ctx) && !mobile()) {
    const store = replyTemplatesState(ctx);
    if (store.draft && !store.loading && !store.saving && Object.hasOwn(WECOM_REPLY_FIELDS, element.name)) {
      store.draft[element.name] = value;
    }
  }
  if (element.dataset.draft === "group-invite-sync") {
    if (!admin(ctx) || mobile()) return;
    const store = groupInviteSyncState(ctx);
    const draft = store.draft;
    if (!draft || store.busy) return;
    if (element.name.startsWith("account_")) {
      const parts = element.name.split("_");
      const index = Number(parts[1]);
      const field = parts.slice(2).join("_");
      if (!Number.isInteger(index) || !(Object.hasOwn(GROUP_INVITE_SYNC_ACCOUNT_FIELDS, field) || field === "timeout_seconds") || !draft.accounts[index]) return;
      draft.accounts[index][field] = value;
    } else if (Object.hasOwn(draft, element.name)) {
      draft[element.name] = value;
    } else {
      return;
    }
    store.dirty = true;
    if (element.type === "checkbox" && element.nextElementSibling) element.nextElementSibling.textContent = value ? "启用" : "停用";
    if (element.type === "checkbox") ctx.render();
  }
  if (element.dataset.draft === "group-invite") {
    if (!admin(ctx) || mobile()) return;
    const store = groupInviteState(ctx);
    const draft = store.draft;
    if (!draft || store.busy) return;
    if (Object.hasOwn(GROUP_INVITE_FIELDS, element.name)) {
      draft[element.name] = value;
    } else if (element.name === "enabled") {
      draft.enabled = value;
    } else {
      return;
    }
    store.dirty = true;
    if (element.type === "checkbox" && element.nextElementSibling) element.nextElementSibling.textContent = value ? "启用" : "停用";
    if (element.type === "checkbox") ctx.render();
  }
  if (element.dataset.draft === "policy") {
    if (!admin(ctx) || mobile()) return;
    const policy = policyDraft(ctx);
    policy.draft[element.name] = value;
    policy.dirty = true;
    if (element.type === "checkbox" && element.nextElementSibling) element.nextElementSibling.textContent = value ? "启用" : "停用";
  }
  if (element.dataset.draft === "simulation") {
    const draft = simulationDraft(ctx);
    draft[element.name] = value;
    if (element.name === "group_id") {
      draft.account_id = entity(ctx, "groups", value)?.account_id || "";
      if (!membersFor(ctx, value).some((item) => item.id === draft.sender_id)) draft.sender_id = membersFor(ctx, value)[0]?.id || "";
      ctx.render();
    }
  }
}

export async function handleAdminAction(action, element, ctx) {
  if (!action.startsWith("admin-")) return false;
  if (action === "admin-input") {
    if (!ctx.event || ["input", "change"].includes(ctx.event.type)) updateDraft(ctx, element);
    return true;
  }
  if (ctx.event && ctx.event.type !== "click") return true;
  ctx.event?.preventDefault();
  if (action.startsWith("admin-reply-configuration-")) {
    await useReplyConfiguration(ctx, action, element);
    return true;
  }
  if (action.startsWith("admin-group-whitelist-")) {
    if (!canReadPatrolMembers(ctx) || !environment(ctx).connected) return true;
    const store = groupWhitelistState(ctx);
    if (action === "admin-group-whitelist-read") await reloadGroupWhitelist(ctx, store);
    if (action === "admin-group-whitelist-confirm") confirmGroupWhitelist(ctx, store);
    if (action === "admin-group-whitelist-picker" && canEditGroupWhitelist(ctx, store)) {
      store.pickerOpen = !store.pickerOpen;
      ctx.render();
    }
    return true;
  }
  if (action === "admin-global-employees-read" || action === "admin-global-employees-save") {
    await useGlobalEmployees(ctx, action);
    return true;
  }
  if (action.startsWith("admin-patrol-members-")) {
    if (!canReadPatrolMembers(ctx)) return true;
    if (action === "admin-patrol-members-read") await reloadPatrolMembers(ctx);
    if (action === "admin-patrol-members-groups") await reloadPatrolMembers(ctx, true);
    if (action === "admin-patrol-members-confirm") confirmPatrolMembers(ctx);
    return true;
  }
  if (action.startsWith("admin-sale-")) {
    await useSales(ctx, action, element);
    return true;
  }
  if (action.startsWith("admin-wecom-rules-")) {
    await useWecomRules(ctx, action, element);
    return true;
  }
  if (action.startsWith("admin-group-invite-sync-")) {
    await useGroupInviteSync(ctx, action, element);
    return true;
  }
  if (action.startsWith("admin-tag-contacts-")) {
    await useTagContacts(ctx, action, element);
    return true;
  }
  if (action.startsWith("admin-group-invite-")) {
    await useGroupInvite(ctx, action, element);
    return true;
  }
  if (action.startsWith("admin-group-send-")) {
    if (!canGroupSend(ctx)) return true;
    const store = groupSendState(ctx);
    if (action === "admin-group-send-read") await readGroupSends(ctx, store);
    if (action === "admin-group-send-submit") await submitGroupSend(ctx, element, store);
    if (action === "admin-group-send-new" && store.active?.recorded && !store.reading && !store.sending) {
      store.active = null;
      store.submitError = "";
      store.draft = emptyGroupSend();
      ctx.render();
    }
    return true;
  }
  if (action === "admin-reply-templates-reload") { await reloadReplyTemplates(ctx); return true; }
  if (action === "admin-directory-tab") { ui(ctx).directoryTab = element.dataset.tab; ctx.render(); return true; }
  if (action === "admin-scene-select") { simulationDraft(ctx).scenario_id = element.dataset.id; ctx.render(); return true; }
  if (action === "admin-matter") { await ctx.showMatter(element.dataset.kind, element.dataset.id); return true; }
  if (action === "admin-policy-history") {
    ctx.openModal({title: "策略版本记录", subtitle: "服务端保存的完整修改历史", body: historyContent(ctx, [...list(ctx.state.policies?.history)].reverse()), footer: '<button type="button" class="button secondary" data-modal-close>关闭</button>'});
    return true;
  }
  if (action === "admin-policy-reload") {
    ctx.openModal({title: "载入最新策略", subtitle: "当前编辑草稿将被最新生效值替换", body: notice(ctx, "此前草稿未提交。继续后请重新编辑并预览。", "warning"), footer: footer(ctx, "载入最新值"), onSubmit: async () => { delete ui(ctx).policy; ctx.closeModal(); await ctx.refresh(); }});
    return true;
  }
  const readActions = new Set(["admin-export", "admin-catalog-open", "admin-permissions"]);
  const requestKey = `${action}:${element.dataset.id || ""}`;
  if (ACTIVE_REQUESTS.has(requestKey)) return true;
  ACTIVE_REQUESTS.add(requestKey);
  const previousDisabled = element.disabled;
  if (element.tagName === "BUTTON") element.disabled = true;
  try {
    if (SIMULATION_WRITES.has(action)) requireSimulation(ctx);
    if (!readActions.has(action)) requireDesktop(ctx);
    if (action === "admin-policy-preview") await previewPolicy(ctx, element);
    else if (action === "admin-directory-edit") openDirectoryEdit(ctx, element);
    else if (action === "admin-control") openControl(ctx, element);
    else if (action === "admin-permissions") openPermissions(ctx, element.dataset.id);
    else if (action === "admin-scene-open") openScene(ctx, element.dataset.id, element.dataset.reset === "true");
    else if (action === "admin-catalog-open") await openCatalog(ctx, element.dataset.groupId);
    else if (action === "admin-product-edit") openProduct(ctx, element.dataset.id);
    else if (action === "admin-role-switch") openRoleSwitch(ctx, element.dataset.role);
    else if (action === "admin-role-demo") {
      const form = element.closest("form");
      const role = element.dataset.role === "admin" ? "admin" : "operator";
      form.elements.username.value = role;
      form.elements.password.value = `demo-${role}`;
    } else if (action === "admin-export") await exportRun(ctx);
    else if (action === "admin-example") {
      const step = list(list(ctx.state.scenarios).find((item) => item.id === element.dataset.scene)?.steps)[Number(element.dataset.index)];
      if (!step) throw new Error("场景示例已变化，请重新选择。");
      Object.assign(simulationDraft(ctx), {sender_id: step.sender_id, group_id: step.group_id, account_id: step.account_id || entity(ctx, "groups", step.group_id)?.account_id || "", text: step.text});
      ctx.render();
    } else if (action === "admin-message-send") {
      const form = element.closest("form");
      if (!form.reportValidity()) return true;
      const data = formData(form);
      const draft = simulationDraft(ctx);
      Object.assign(draft, data);
      const text = String(data.text || "").trim();
      if (!text) throw new Error("请先输入模拟消息。");
      const group = entity(ctx, "groups", data.group_id);
      if (!group) throw new Error("请选择有效的群会话。");
      await ctx.api("/api/simulation/messages", {method: "POST", body: {text, sender_id: data.sender_id, group_id: data.group_id, account_id: group.account_id}});
      draft.text = "";
      await ctx.refresh();
      ctx.toast(environment(ctx).connected ? "模拟消息已提交给原中台。处理进展以原 Worker、事项和运行记录为准。" : "模拟消息已记录。处理进展以事项和运行记录为准。");
    } else if (action === "admin-advance") {
      const form = element.closest("form");
      if (form && !form.reportValidity()) return true;
      const minutes = integer(element.dataset.minutes || form?.elements.minutes?.value || simulationDraft(ctx).minutes, "推进时间", 1);
      if (minutes > 44640) throw new Error("单次推进时间最多为 31 天。");
      await ctx.api("/api/simulation/advance", {method: "POST", body: {seconds: minutes * 60}});
      await ctx.refresh();
      ctx.toast(environment(ctx).connected ? `业务时间已推进 ${minutes} 分钟，到期任务已提交给原 Worker。处理结果以运行记录为准。` : `业务时间已推进 ${minutes} 分钟，并运行本地到期任务。`);
    } else if (action === "admin-run") {
      await ctx.api("/api/simulation/run", {method: "POST", body: {}});
      await ctx.refresh();
      ctx.toast(environment(ctx).connected ? "到期任务已提交给原 Worker。任务提交不代表处理完成，请查看运行记录。" : "本地到期任务已运行，请查看实际状态与回执。");
    } else return false;
  } catch (error) {
    if (action === "admin-policy-preview" && error.status === 409) {
      policyDraft(ctx).conflicted = true;
      await ctx.refresh();
    }
    ctx.toast(error.status === 409 ? "状态已被更新，本次操作未提交。草稿保留，请载入最新状态后核对。" : error.message || "操作未完成，请稍后重试。", "error");
  } finally {
    ACTIVE_REQUESTS.delete(requestKey);
    if (element.isConnected && element.tagName === "BUTTON") element.disabled = previousDisabled;
  }
  return true;
}
