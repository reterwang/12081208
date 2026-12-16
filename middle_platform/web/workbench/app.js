import { renderAdminPage, handleAdminAction, loadWecomReplyTemplates, saveWecomReplyTemplates, renderArrivalPush } from './admin.js';
import { environmentFor } from './environment.js';
import { renderGroupArrivals, loadGroupArrivals, followGroupArrival } from './group-arrivals.js';

const WORKBENCH_NAME = '商户运营AI工作台';
const PURCHASE_PREVIEW_BOUNDARY = '仅供测试，不创建正式求购、不查询库存、不发送消息。';
const SESSION_PATH = '/api/session';
const REMEMBERED_SESSION_PATH = `${SESSION_PATH}/remembered`;
const application = document.querySelector('#application');
const drawerRoot = document.querySelector('#drawer-root');
const modal = document.querySelector('#modal');
const terminal = new Set(['completed', 'cancelled', 'split', 'merged', 'sold']);
const navigation = [
  ['overview', '总览', 'grid'], ['business', '业务中心', 'briefcase'],
  ['pending', '人工待办', 'check'], ['records', '运行记录', 'activity'],
  ['policies', '自动化策略', 'sliders'], ['accounts', '账号与群', 'users'],
  ['simulation', '模拟演练', 'flask'], ['settings', '基础设置', 'settings'],
];
const ui = { businessTab: 'demand', pendingTab: 'open', recordTab: 'all', filters: {}, drafts: {} };
let state = null;
let session = null;
let selected = null;
let currentPage = 'overview';
let modalSubmit = null;
let previousFocus = null;
let toastTimer;
let refreshTask = null;

function environment() { return environmentFor(state, session); }
function isPurchasePreview() { return state?.wecom_acceptance === 'purchase_preview'; }

function updateConnectionStatus() {
  const status = document.querySelector('#connection-status');
  if (status) {
    status.hidden = !ui.connectionError;
    status.innerHTML = ui.connectionError ? `<p>连接暂不可用，当前保留上次读取的数据，暂停提交操作。${escape(ui.connectionError)}</p><button class="text-button" data-action="refresh">重新连接</button>` : '';
  }
  for (const chip of document.querySelectorAll('.environment-chip')) chip.textContent = ui.connectionError ? '连接异常' : environment().chip;
  const time = document.querySelector('.business-time');
  if (time) time.title = ui.connectionError ? '当前为上次成功读取的数据；恢复连接后再提交操作' : '刷新工作台';
}

function escape(value) {
  return String(value ?? '').replace(/[&<>"']/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[character]));
}

function icon(name) {
  const allowed = ['grid', 'briefcase', 'check', 'activity', 'sliders', 'users', 'flask', 'settings', 'arrow', 'chevron', 'bell', 'pause', 'search', 'link'];
  return allowed.includes(name) ? `<span class="icon" aria-hidden="true"><img src="/workbench-assets/icons/${name}.svg" width="20" height="20" alt=""></span>` : '';
}

function badge(label, tone = 'brand') {
  return `<span class="badge ${escape(tone)}">${escape(label)}</span>`;
}

function formatTime(timestamp, full = false) {
  if (!Number.isFinite(Number(timestamp))) return '—';
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', ...(full ? { year: 'numeric', month: '2-digit', day: '2-digit' } : {}),
    hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(new Date(Number(timestamp) * 1000));
}

function identifier(entity) { return entity?.id || entity?.action_key || ''; }
function shortId(value) { return String(value || '—').length > 22 ? `${String(value).slice(0, 18)}…` : String(value || '—'); }
function groupName(groupId) { return state.directory.groups.find(group => group.id === groupId)?.name || groupId || '私聊'; }
function merchantName(merchantId) { return state.directory.merchants.find(merchant => merchant.id === merchantId)?.name || merchantId || '—'; }
function accountId(entity) { return entity.account_id || state.directory.groups.find(group => group.id === entity.group_id)?.account_id || ''; }
function extraConditionFields(filters) {
  return [['目标单价', filters.price_prefer == null ? null : `¥ ${filters.price_prefer}`],
    ['电池下限', filters.battery_min == null ? null : `${filters.battery_min}%`],
    ['电池上限', filters.battery_max == null ? null : `${filters.battery_max}%`],
    ['原机', filters.original == null ? null : filters.original ? '是' : '否'], ['地区', filters.location], ['渠道', filters.purchase_channel],
    ['保修期下限', filters.warranty_days_min == null ? null : `${filters.warranty_days_min} 天`],
    ...Object.entries(filters.options || {}).map(([key, choices]) => [`${{capacity: '容量', color: '颜色', condition: '成色'}[key]}任选`, choices.join(' / ')])]
    .filter(([, value]) => value != null && value !== '');
}
function intakeFilters(raw) {
  return {...raw.filters, ...raw.requirements, ...(raw.options ? {options: raw.options} : {}),
    ...(raw.memory ? {memory: raw.memory} : {})};
}
function intakeModel(option) {
  return {...intakeFilters(option), brand: option.filters?.brand || '', model: option.filters?.model || option.model_name || ''};
}
function editableFilters(subject) {
  if (subject.filters) return subject.filters;
  const raw = subject.recognition?.purchase_intake?.intent || {};
  return {...intakeFilters(raw), ...(raw.model_options ? {model_options: raw.model_options.map(intakeModel)} : {})};
}
function modelTitle(option) {
  const specs = [option.memory && `运行内存 ${option.memory}`, option.capacity, option.color, option.condition,
    option.price_min != null && `单价 ≥ ¥${option.price_min}`, option.price_max != null && `单价 ≤ ¥${option.price_max}`,
    ...extraConditionFields(option).map(([name, value]) => `${name} ${value}`)].filter(Boolean);
  return [option.brand, option.model].filter(Boolean).join(' ') + (specs.length ? `（${specs.join('，')}）` : '');
}
function conditionTitle(entity) {
  const filters = entity.filters || {};
  const models = filters.model_options?.map(modelTitle).join(' 或 ');
  return [models || filters.brand, models ? '' : filters.model, filters.memory, filters.capacity, filters.condition].filter(Boolean).join(' · ') || entity.title || '条件待确认';
}
function conditionSummary(entity) {
  const filters = entity.filters || {};
  return [filters.model_options?.length ? '机型任选，共享总数量' : '', entity.quantity == null ? '数量未指定' : `${entity.quantity} 台`, filters.color,
    ...extraConditionFields(filters).map(([name, value]) => `${name} ${value}`), filters.price_max != null ? `预算 ≤ ${filters.price_max}` : ''].filter(Boolean).join(' / ');
}
function isPaused(entity) {
  if (typeof entity.effective_paused === 'boolean') return entity.effective_paused;
  return entity.human_paused || state.controls.some(control => control.paused && (
    control.scope_type === 'global' || control.scope_type === 'group' && control.scope_id === entity.group_id ||
    control.scope_type === 'account' && control.scope_id === accountId(entity)
  ));
}
const stockSources = { sample: '样本库存', platform: '平台库存', simulation: '演练库存', group_message: '群内商家自报货源' };
const supplyInventoryStates = { pending: '库存待核', available: '已核实可售', out_of_stock: '已核实缺货', off_shelf: '已核实下架' };

function stockSource(entity) { return Object.hasOwn(stockSources, entity?.data_source) ? stockSources[entity.data_source] : '来源未核实'; }

function currentMatchStatus(entity) {
  if (entity.match_condition_version === entity.condition_version) return entity.match_status;
  return null;
}

function statusOf(entity, kind) {
  const seller = entity.recognition?.seller_intake || entity.seller_intake;
  if (kind === 'batch' && seller && seller.status !== 'not_seller') return sellerIntakeStatus(seller);
  if (kind === 'batch' && entity.recognition?.purchase_intake?.status === 'needs_review') return [
    entity.recognition.purchase_intake.reason === 'recognition_unavailable' ? '求购识别失败' : '求购识别待核对', 'warning'];
  if (kind === 'batch' && isPurchasePreview()) return purchasePreviewStatus(entity);
  if (kind === 'batch' && entity.purchase_intake) return ['历史识别记录', 'neutral'];
  if (kind === 'action' && ['message', 'posting_reminder'].includes(entity.kind)) return messageSendStatus(entity).slice(0, 2);
  if (terminal.has(entity.state)) return [{ completed: '已结束', cancelled: '已取消', split: '已拆分', merged: '已合并', sold: '已售完' }[entity.state], 'neutral'];
  if (['unknown', 'submitted', 'executing'].includes(entity.state)) return [entity.state === 'unknown' ? '结果待核实' : entity.state === 'submitted' ? '已提交' : '执行中', 'warning'];
  if (entity.human_paused) return ['待人工确认', 'warning'];
  if (isPaused(entity)) return ['范围已暂停', 'warning'];
  if (kind === 'demand') {
    const matchStatus = currentMatchStatus(entity);
    if (matchStatus === 'unavailable') return ['查询未完成', 'warning'];
    if (matchStatus !== 'checked') return ['库存待查询', 'neutral'];
    return entity.match_count ? [`已匹配 ${entity.match_count} 条`, 'brand'] : ['等待新货源', 'brand'];
  }
  if (kind === 'publication' && entity.source === 'group_message') return [supplyInventoryStates[entity.inventory_check?.status] || '库存待核', entity.inventory_check?.status === 'available' ? 'brand' : 'warning'];
  if (kind === 'publication') return [{ reported: '商家自报货源', linked: '在售', partially_sold: '部分售出', waiting_reference: '待确认关联', waiting_listing: '等待上架' }[entity.state] || '持续核对中', entity.state === 'waiting_reference' ? 'warning' : 'brand'];
  if (kind === 'issue') return [entity.state === 'open' ? '待人工确认' : '已处理', entity.state === 'open' ? 'warning' : 'success'];
  return [{ confirmed: environment().synthetic ? '合成回执已核对' : '执行回执已核对', queued: '待执行', failed: '执行失败', blocked: '待人工确认', waiting: '等待合批', processed: '已识别', resolved: '已处理' }[entity.state] || entity.state || '已记录', entity.state === 'failed' ? 'error' : 'brand'];
}

async function api(path, options = {}) {
  const writing = !['GET', 'HEAD'].includes((options.method || 'GET').toUpperCase());
  const sessionRequest = path === SESSION_PATH || path === REMEMBERED_SESSION_PATH;
  const requestSession = session;
  if (writing && !sessionRequest) {
    if (ui.connectionError) throw new Error('连接尚未恢复，请先刷新工作台再提交操作');
    if (path.startsWith('/api/simulation/') && !environment().simulationAllowed) throw new Error('当前运行不允许模拟演练操作');
  }
  const headers = { Accept: 'application/json', ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}) };
  if (requestSession?.csrf) headers['X-CSRF-Token'] = requestSession.csrf;
  const response = await fetch(path, {
    ...options, credentials: 'same-origin', headers: { ...headers, ...(options.headers || {}) },
    ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
  });
  const payload = await response.json().catch(() => ({ error: '服务返回了无法读取的响应' }));
  if (!response.ok) {
    const invalidLogin = response.status === 401 && path === SESSION_PATH && options.method === 'POST';
    const error = new Error(invalidLogin && requestSession?.mode !== 'simulation' ? '工作台账号或密码不正确' : payload.error || `请求失败（${response.status}）`);
    error.status = response.status;
    error.payload = payload;
    if (requestSession === session) {
      if (response.status === 503 && state && session?.authenticated) {
        ui.connectionError = error.message;
        updateConnectionStatus();
      }
      if (response.status === 401 && !sessionRequest) showLogin('当前工作台会话已失效，请重新登录。');
    }
    throw error;
  }
  return payload;
}

function toast(message, type = '') {
  clearTimeout(toastTimer);
  document.querySelector('#toast-root').innerHTML = `<div class="toast ${escape(type)}">${escape(message)}</div>`;
  toastTimer = setTimeout(() => { document.querySelector('#toast-root').replaceChildren(); }, 5000);
}

function context(event) {
  return { get state() { return state; }, get session() { return session; }, ui, escape, icon, badge, formatTime, api, refresh, render, toast, openModal, closeModal, showMatter, event };
}

function policyContext(event) {
  const ctx = context(event);
  ctx.render = () => { if (currentPage === 'policies' && session?.authenticated) render(); };
  return ctx;
}

function route() {
  const [page, tab] = location.hash.slice(1).split('/');
  currentPage = navigation.some(item => item[0] === page) ? page : 'overview';
  if (session?.role === 'reply_admin' && !['policies', 'settings'].includes(currentPage)) {
    currentPage = 'policies';
    history.replaceState(null, '', '#policies');
  }
  if (state && currentPage === 'simulation' && !environment().simulationAllowed) {
    currentPage = 'settings';
    history.replaceState(null, '', '#settings');
  }
  if (currentPage === 'business' && ['demand', 'publication', 'group-product-posts', 'group-arrivals', 'matching'].includes(tab)) ui.businessTab = tab;
  selected = null;
  drawerRoot.replaceChildren();
  document.body.style.overflow = '';
  if (state) renderShell();
  if (currentPage === 'policies' && session?.authenticated) void loadWecomReplyTemplates(policyContext());
  if (isGroupArrivalsPage() && session?.authenticated) void loadGroupArrivals(groupArrivalsContext());
}

function isGroupArrivalsPage() { return currentPage === 'business' && ui.businessTab === 'group-arrivals'; }

function groupArrivalsContext() {
  const ctx = context();
  ctx.render = () => { if (isGroupArrivalsPage() && session?.authenticated) render(); };
  return ctx;
}

function shellNavigation(items) {
  return items.filter(([page]) => (session?.role !== 'reply_admin' || ['policies', 'settings'].includes(page))
    && (page !== 'simulation' || environment().simulationAllowed)).map(([page, label, symbol]) => `<button class="nav-item ${currentPage === page ? 'active' : ''}" data-action="navigate" data-page="${page}" ${currentPage === page ? 'aria-current="page"' : ''}>${icon(symbol)}<span>${label}</span>${page === 'pending' ? `<span class="nav-count">${state.issues.filter(issue => issue.state === 'open').length || ''}</span>` : ''}</button>`).join('');
}

function renderShell() {
  const currentEnvironment = environment();
  const title = navigation.find(item => item[0] === currentPage)[1];
  const pending = state.issues.filter(issue => issue.state === 'open').length;
  const [roleLabel, roleMark] = session.role === 'admin' ? ['管理员', '管']
    : session.role === 'reply_admin' ? ['文案配置员', '文'] : ['运营', '运'];
  const mobileNavigation = session.role === 'reply_admin' ? [['policies', '配置', 'sliders'], ['settings', '我的', 'users']]
    : [['overview', '总览', 'grid'], ['business', '业务', 'briefcase'], ['pending', '待办', 'check'], ['settings', '我的', 'users']];
  application.innerHTML = `<aside class="sidebar" aria-label="主要导航">
    <div class="brand-lockup"><span class="brand-mark" aria-hidden="true">商</span><div><div class="brand-name">${WORKBENCH_NAME}</div><div class="brand-subtitle">BUSINESS OPERATIONS</div></div></div>
    <nav class="nav-list">${shellNavigation(navigation.slice(0, 7))}</nav>
    <div class="sidebar-bottom">${shellNavigation(navigation.slice(7))}<div class="environment-card"><strong>${escape(currentEnvironment.title)}</strong><span>${escape(currentEnvironment.description)}</span></div><div class="sidebar-role">${roleLabel} · 运营团队</div></div>
  </aside><div class="workspace">
    <header class="topbar"><span class="breadcrumb">工作台 / ${title}</span><button class="text-button business-time" data-action="refresh" aria-label="刷新工作台">业务时间 ${formatTime(state.now, true)}</button><span class="environment-chip">${escape(currentEnvironment.chip)}</span><button class="icon-button" data-action="notifications" aria-label="站内通知">${icon('bell')}${pending ? '<span class="notification-dot"></span>' : ''}</button><button class="avatar" data-action="navigate" data-page="settings" aria-label="当前身份与设置">${roleMark}</button></header>
    <header class="mobile-header"><div class="mobile-brand"><span class="brand-mark" aria-hidden="true">商</span><span>${WORKBENCH_NAME}</span><span class="environment-chip">${escape(currentEnvironment.chip)}</span></div><div class="mobile-page-title"><h1>${title}</h1><button class="text-button" data-action="notifications" aria-label="站内通知">${icon('bell')}</button></div></header>
    <div id="connection-status" class="notice warning connection-status" role="status" hidden></div>
    <main id="page-content" class="page-content" tabindex="-1"></main>
    <nav class="mobile-bottom-nav" aria-label="移动导航">${mobileNavigation.map(([page, label, symbol]) => `<button data-action="navigate" data-page="${page}" class="${currentPage === page ? 'active' : ''}" ${currentPage === page ? 'aria-current="page"' : ''}>${icon(symbol)}<span>${label}</span></button>`).join('')}</nav>
  </div>`;
  application.setAttribute('aria-busy', 'false');
  updateConnectionStatus();
  render();
}

function heading(title, subtitle, actions = '') {
  return `<div class="page-heading"><div class="heading-copy"><h1>${escape(title)}</h1><p class="page-subtitle">${escape(subtitle)}</p></div><div class="actions desktop-only">${actions}</div></div>`;
}

function render() {
  if (!state || !document.querySelector('#page-content')) return;
  const page = document.querySelector('#page-content');
  const position = window.scrollY;
  const focused = document.activeElement?.id;
  const selectionStart = document.activeElement?.selectionStart;
  const selectionEnd = document.activeElement?.selectionEnd;
  page.dataset.page = currentPage;
  page.innerHTML = ui.operation ? renderOperation() : ({ overview: renderOverview, business: renderBusiness, pending: renderPending, records: renderRecords }[currentPage]?.() ?? renderAdminPage(currentPage, context()));
  if (focused && document.getElementById(focused)) {
    const control = document.getElementById(focused);
    control.focus({ preventScroll: true });
    if (typeof control.setSelectionRange === 'function' && selectionStart != null && control.type !== 'number') control.setSelectionRange(selectionStart, selectionEnd);
  }
  window.scrollTo({ top: position });
}

function empty(title, message, action = '') {
  return `<div class="empty-state">${icon('briefcase')}<h2>${escape(title)}</h2><p>${escape(message)}</p>${action}</div>`;
}

function issueTitle(issue) {
  if (issue.reason === 'seller_conditions_need_review') return '核对卖货商品帖';
  if (isPostingComplianceIssue(issue)) return '核对群规违规发言';
  return ({ recognition_invalid: '求购条件存在歧义', purchase_conditions_need_review: '核对求购条件', matching_unavailable: '库存查询未完成', result_link_unavailable: '买家结果入口未生成', reference_missing: '货源缺少商品链接', reference_ambiguous: '确认商品关联', ambiguous_demand: '求购条件存在歧义', model_decision_error: '业务条件需要确认', action_unknown: '发送结果待核实', unknown_outcome: '核实动作执行结果' })[issue.reason] || (issue.kind === 'action' ? '核实动作执行结果' : issue.kind === 'publication' ? '确认商品关联' : '确认业务条件');
}

function issueSummary(issue) {
  if (isPostingComplianceIssue(issue)) return '请核对原消息与群规，记录处置决定；工作台不会执行处罚。';
  if (issue.reason === 'matching_unavailable') return '库存查询未取得可核验的权限或结果，不能据此判定无货。';
  if (issue.reason === 'result_link_unavailable') return '库存查询与买家入口分开记录，请先核对当前匹配，再确认买家入口是否可用。';
  if (!issue.summary || !/[\u3400-\u9fff]/.test(issue.summary)) return issue.kind === 'action' ? '请核对当前动作的执行记录与回执，按最新结果判断后续处理。' : issue.kind === 'publication' ? '请核对原始描述、商品链接与当前卖家货盘。' : '原文条件缺少明确参照，确认后继续匹配。';
  return issue.summary;
}

function notificationTitle(item) {
  const issue = item.kind === 'issue' ? state.issues.find(issue => issue.id === item.subject_id) : null;
  return issue ? issueTitle(issue) : /[\u3400-\u9fff]/.test(item.title || '') ? item.title : '业务状态已更新';
}

function pendingItem(issue) {
  return `<article class="pending-item"><div class="pending-item-copy"><h3>${escape(issueTitle(issue))}</h3><p class="pending-description">${escape(issueSummary(issue))}</p><p class="pending-meta">${escape(shortId(issue.subject_id))} · ${escape(groupName(issue.group_id))} · ${formatTime(issue.updated_at || issue.created_at)}</p></div><button class="text-button" data-action="matter" data-kind="issue" data-id="${escape(issue.id)}">${issue.state === 'open' ? '去处理' : '查看决定'}</button></article>`;
}

function renderOverview() {
  const currentEnvironment = environment();
  const demands = state.demands.filter(item => !terminal.has(item.state));
  const publications = state.publications.filter(item => !terminal.has(item.state));
  const pending = state.issues.filter(item => item.state === 'open');
  const followups = state.actions.filter(item => item.payload?.followup && !['confirmed', 'cancelled'].includes(item.state));
  const unknown = state.actions.filter(item => item.state === 'unknown').length;
  const pauses = state.controls.filter(control => control.paused).length + [...demands, ...publications].filter(item => item.human_paused).length;
  const matches = demands.reduce((count, item) => count + (currentMatchStatus(item) === 'checked' ? item.match_count || 0 : 0), 0);
  const metrics = [
    ['自动运行', demands.length + publications.length + followups.length, `${demands.length} 求购 · ${publications.length} 货源 · ${followups.length} 跟进`],
    ['待人工判断', pending.length, `${pending.filter(item => item.kind !== 'action').length} 条件确认 · ${unknown} 结果待核实`],
    ['当前匹配', matches, '严格满足买家条件的货源'], ['当前暂停', pauses, pauses ? '仍记录入站 · 其他范围正常' : '获准范围正常运行'],
  ];
  const notifications = [...state.notifications].reverse().slice(0, 3);
  const steps = [['01  消息接入', `${state.messages.length} 条已记录`], ['02  业务识别', `${state.batches.length} 批 · ${state.batches.filter(item => item.state !== 'processed').length} 批待确认`], ['03  持续事项', `${demands.length + publications.length} 项活跃`], ['04  严格匹配', `${matches} 条当前匹配`], ['05  动作执行', `${unknown} 条结果待核实`]];
  return `${heading('让业务持续运行', '需要你判断的例外，在这里集中处理。', `<button class="button secondary" data-action="scope-control" ${session.role !== 'admin' ? 'disabled title="需要管理员权限"' : ''}>暂停范围</button>${currentEnvironment.simulationAllowed ? '<button class="button primary" data-action="navigate" data-page="simulation">进入模拟演练</button>' : ''}`)}
    <section class="mobile-only card mobile-running-card"><div class="card-header"><h2>业务正在持续运行</h2>${badge(currentEnvironment.chip)}</div><p class="muted">${state.messages.length} 条消息已记录 · ${state.batches.filter(item => item.state === 'processed').length} 批已处理</p><p class="caption muted">业务时间 ${formatTime(state.now, true)}</p><button class="text-button" data-action="navigate" data-page="records">查看运行脉络 ${icon('arrow')}</button></section>
    <section class="metrics-grid" aria-label="当前运行状态">${metrics.map(([label, count, note], index) => `<article class="metric-card ${index > 1 ? 'desktop-only' : ''}"><span class="metric-label">${label}</span><strong class="metric-value">${count}</strong><span class="metric-note">${escape(note)}</span></article>`).join('')}</section>
    <section class="card desktop-only"><div class="card-header"><h2>运行脉络</h2></div><div class="flow-strip">${steps.map(([title, description]) => `<div class="flow-step"><strong>${title}</strong><span>${description}</span></div>`).join('')}</div></section>
    <div class="overview-grid"><section class="card pending-panel"><div class="card-header"><h2>需要你的判断</h2>${badge(`${pending.length} 项待处理`, 'warning')}<button class="text-button" data-action="navigate" data-page="pending">查看全部</button></div><div class="pending-list">${pending.slice(0, 3).map(pendingItem).join('') || empty('当前没有待处理例外', '新待办会出现在团队共用池。')}</div></section>
    <section class="card"><div class="card-header"><h2>重点业务变化</h2></div><div class="changes-list">${notifications.map(item => `<article class="change-item"><strong>${formatTime(item.at || item.created_at)} ${escape(notificationTitle(item))}</strong><p>${escape(item.description || item.summary || `${shortId(item.subject_id || item.subject)} · ${currentEnvironment.runLabel}的业务记录`)}</p></article>`).join('') || '<p class="muted">暂无新的业务变化</p>'}</div></section></div><p class="page-footnote">${ui.connectionError ? '上次读取的快照 · 连接恢复后再提交操作' : `更新于 ${formatTime(ui.lastUpdated)} · 保留当前筛选和阅读位置`} · ${escape(currentEnvironment.runLabel)}${currentEnvironment.synthetic ? ' · 合成测试数据' : ''}</p>`;
}

function selectFilter(name, label, options) {
  const filters = ui.filters[currentPage] || {};
  return `<label class="field filter-field">${label}<select id="filter-${name}" data-action="filter" data-field="${name}">${options.map(([value, text]) => `<option value="${escape(value)}" ${filters[name] === value ? 'selected' : ''}>${escape(text)}</option>`).join('')}</select></label>`;
}

function filterRows(rows) {
  const filters = ui.filters[currentPage] || {};
  return rows.filter(item => (!filters.group || item.group_id === filters.group) && (!filters.account || accountId(item) === filters.account) &&
    (!filters.status || (filters.status === 'paused' ? isPaused(item) : filters.status === 'active' ? !terminal.has(item.state) : terminal.has(item.state))) &&
    (!filters.search || JSON.stringify([identifier(item), item.filters, item.merchant_id, item.summary, merchantName(item.merchant_id)]).toLowerCase().includes(filters.search.toLowerCase())));
}

function purchasePreviewStatus(batch) {
  const intake = batch.purchase_intake || {};
  const reason = {
    input_too_large: '原文超过本次识别长度上限，已保留原文。',
    interrupted: '识别中断，已保留原文。',
    model_unavailable: '模型暂不可用或未返回可校验的结果，已保留原文。',
  }[intake.reason];
  return {
    draft: ['求购草稿', 'brand', '已生成测试草稿，请结合原文核对。'],
    no_draft: ['未生成草稿', 'neutral', '未识别为单条明确的新求购，已保留原文。'],
    unavailable: ['识别未完成', 'error', reason || '本批未完成识别，已保留原文。'],
    skipped: ['未运行识别', 'neutral', reason || '本批未运行求购识别，已保留原文。'],
  }[intake.status] || (batch.quiet_at > state.now
    ? ['等待合批', 'neutral', '消息已记录，等待 30 秒静默窗口结束。']
    : ['等待识别', 'neutral', '消息已记录，尚未生成识别结果。']);
}

function renderPurchaseDrafts() {
  const batches = [...state.batches].sort((first, second) => second.updated_at - first.updated_at);
  const drafts = batches.filter(batch => batch.purchase_intake?.status === 'draft');
  const other = batches.filter(batch => batch.purchase_intake?.status !== 'draft');
  const rows = entries => entries.map(batch => {
    const [label, tone] = purchasePreviewStatus(batch);
    const intent = batch.purchase_intake?.intent;
    const title = intent && (intent.model_options?.map(option => modelTitle(intakeModel(option))).join(' 或 ') ||
      [intent.filters?.brand, intent.filters?.model || intent.model_name].filter(Boolean).join(' · '));
    return `<article class="pending-item"><div class="pending-item-copy"><h3 class="source-quote">${escape(title || label)}</h3><p class="pending-description source-quote">${escape(groupName(batch.group_id))} · ${formatTime(batch.updated_at, true)}</p><div>${badge(label, tone)}</div></div><button type="button" class="text-button" data-action="matter" data-kind="batch" data-id="${escape(batch.id)}">查看批次</button></article>`;
  }).join('');
  return `<section class="card stack" aria-labelledby="purchase-preview-heading"><div class="card-header"><h2 id="purchase-preview-heading">企微测试求购草稿</h2>${badge('只读预览')}</div><p class="muted">${PURCHASE_PREVIEW_BOUNDARY}</p>
    ${drafts.length ? `<div class="pending-list">${rows(drafts)}</div>` : empty('暂无测试草稿', '识别为明确的新求购后，草稿会显示在这里。')}
    ${other.length ? `<details class="technical-details"><summary>其他测试批次（${other.length}）</summary><div class="pending-list">${rows(other)}</div></details>` : ''}</section>`;
}

const postEvidenceReasons = {
  claim: '核实的引用认领', shipment: '对应订单已发货', pending_shipment: '有效待发货订单',
  withdrawn: '原帖已撤回', off_shelf: '商品已下架', unavailable: '商品已核实不可售',
  not_checked: '尚未核验', reader_unavailable: '证据来源不可用', association_unverified: '原短链与商品关联未核实',
  observation_time_unverified: '观察时间未核实', orders_unverified: '订单或商品归属未核实',
  conflicting_observation: '同一观察时间的证据冲突', orders_uncovered: '订单覆盖不足', claims_uncovered: '本群认领覆盖不足',
  shipment_history_uncovered: '缺少退款前的发货历史', original_status_unverified: '原帖是否撤回未核实',
  availability_unverified: '可售状态未核实', cancellation_not_rechecked: '取消订单不自动恢复推荐',
  wecom_group_not_active: '群未启用或该原帖来自上次启用，仅供回看',
};

function postEvidenceBadges(post) {
  const recommendation = ({ recommendable: ['核实可推荐', 'success'], excluded: ['排除推荐', 'warning'] })[post.recommendation?.state];
  const sale = ({ confirmed: ['首台成交已核实', 'brand'], no_evidence: ['覆盖内无成交证据', 'neutral'] })[post.first_sale?.state];
  return badge(...(recommendation || ['推荐状态未知', 'neutral'])) + badge(...(sale || ['成交证据未知', 'neutral']));
}

function renderPostEvidence(post) {
  const recommendation = post.recommendation || {};
  const sale = post.first_sale || {};
  const coverage = sale.coverage || {};
  const reasons = (item, fallback) => (item.reasons || []).map(reason => postEvidenceReasons[reason]).filter(Boolean).join('、') || fallback;
  return `<div class="detail-block">
    ${coverage.data_domain === 'sample' ? '<p class="caption muted">CSV 演练样本，不代表真实库存或订单覆盖。</p>' : ''}
    <p><strong>推荐依据：</strong>${escape(reasons(recommendation, recommendation.state === 'recommendable' ? '原帖有效、商品可售、订单和认领覆盖齐全' : '尚未核验'))}</p>
    <p><strong>成交证据覆盖：</strong>${escape(reasons(sale, coverage.orders_complete && coverage.claims_complete ? '订单与认领覆盖齐全' : '尚未核验'))}</p>
    ${coverage.source ? `<p class="caption muted source-quote">核验来源：${escape(coverage.source)} · ${formatTime(coverage.observed_at, true)}${recommendation.product_id ? ` · 对应商品 ${escape(recommendation.product_id)}` : ''}</p>` : ''}
    ${(recommendation.evidence || []).map(fact => `<p class="caption source-quote">${sale.first?.kind === fact.kind ? '首台成交 · ' : ''}${escape(postEvidenceReasons[fact.kind] || fact.kind)} · ${formatTime(fact.occurred_at ?? fact.observed_at, true)} · ${escape(fact.source)}${fact.order_id || fact.message_id ? ` · ${escape(fact.order_id || fact.message_id)}` : ''}</p>`).join('')}
  </div>`;
}

function renderGroupProductPosts(posts) {
  const groups = [...new Set(posts.map(post => post.group_id))];
  const expanded = new Set([...document.querySelectorAll('details[data-group-product-post][open]')].map(item => item.dataset.groupProductPost));
  const group = ui.filters.business?.postGroup;
  const rows = posts.filter(post => !group || post.group_id === group);
  const page = Math.min(ui.businessPage || 0, Math.max(0, Math.ceil(rows.length / 20) - 1));
  return `<section class="card stack" aria-labelledby="group-product-posts-heading">
    <div class="card-header"><h2 id="group-product-posts-heading">本群商品原帖</h2>${badge('本群候选')}</div>
    <p class="muted">仅回看授权群内已收录的商户原帖，包括往日记录。推荐状态和首台成交证据分别核验。</p>
    <div class="filters">${selectFilter('postGroup', '来源群', [['', '全部授权群'], ...groups.map(id => [id, `${groupName(id)} · ${id}`])])}</div>
    ${rows.length ? rows.slice(page * 20, page * 20 + 20).map(post => `<details data-group-product-post="${escape(post.event_id)}" ${expanded.has(post.event_id) ? 'open' : ''}>
      <summary>${formatTime(post.occurred_at, true)} · ${escape(groupName(post.group_id))} · ${escape(merchantName(post.merchant_id))} · ${escape(post.message_id)} ${postEvidenceBadges(post)}</summary>
      <dl class="key-values"><div class="key-value"><dt>群 ID</dt><dd>${escape(post.group_id)}</dd></div><div class="key-value"><dt>卖家 ID</dt><dd>${escape(post.merchant_id)}</dd></div><div class="key-value"><dt>原消息 ID</dt><dd>${escape(post.message_id)}</dd></div><div class="key-value"><dt>原短链</dt><dd>${escape(post.short_link)}</dd></div></dl>
      <pre class="source-quote">${escape(post.text)}</pre>
      ${renderPostEvidence(post)}
    </details>`).join('') : empty('暂无已收录的商品原帖', '平台库存和其他群的消息不会出现在这里。')}
    ${rows.length > 20 ? `<div class="pagination"><span>每页 20 条 · 共 ${rows.length} 条</span><button data-action="business-page" data-page="${page - 1}" ${page === 0 ? 'disabled' : ''}>上一页</button><span class="current">${page + 1}</span><button data-action="business-page" data-page="${page + 1}" ${(page + 1) * 20 >= rows.length ? 'disabled' : ''}>下一页</button></div>` : ''}
  </section>`;
}

function renderBusiness() {
  const simulationAllowed = environment().simulationAllowed;
  const kind = ui.businessTab;
  const preview = isPurchasePreview();
  const posts = state.group_product_posts || [];
  const activePublications = state.publications.filter(item => !terminal.has(item.state));
  const tabs = [['demand', '求购', state.demands.length], ['publication', '货源', activePublications.length], ['group-product-posts', '本群商品原帖', posts.length], ['matching', '匹配与跟进', state.actions.filter(item => item.payload?.followup).length], ['group-arrivals', '跨日到货建议']];
  const tabList = `<div class="tabs" role="tablist" aria-label="业务类型">${tabs.map(([value, label, count]) => `<button role="tab" aria-selected="${kind === value}" class="tab ${kind === value ? 'active' : ''}" data-action="business-tab" data-tab="${value}">${label}${preview || count === undefined ? '' : ` ${count}`}</button>`).join('')}</div>`;
  if (preview && kind === 'demand') return `${heading('业务中心', '查看企微测试群的求购识别结果。')}${tabList}${renderPurchaseDrafts()}`;
  if (kind === 'group-product-posts') return `${heading('业务中心', '按来源群回看商品原文。')}${tabList}${renderGroupProductPosts(posts)}`;
  if (kind === 'group-arrivals') return `${heading('业务中心', '回看本群新货首次匹配的跨日建议。')}${tabList}${renderGroupArrivals(groupArrivalsContext())}`;
  const filters = ui.filters.business || {};
  const source = kind === 'demand' ? state.demands : kind === 'publication' ? state.publications : [...state.demands, ...state.actions.filter(item => item.payload?.followup || ['message', 'backend'].includes(item.kind))];
  const rows = filterRows(source).filter(item => kind !== 'demand' || !filters.dataSource || item.data_source === filters.dataSource);
  const page = Math.min(ui.businessPage || 0, Math.max(0, Math.ceil(rows.length / 20) - 1));
  const titles = { demand: '求购事项', publication: '货源事项', matching: '匹配与跟进' };
  const catalogAction = environment().connected && !environment().simulationAllowed
    ? '<button class="button secondary" data-action="admin-catalog-open">查看联盟在架货</button>' : '';
  return `${heading('业务中心', '围绕持续事项，连接消息、条件、货源与后续动作。', `${catalogAction}${simulationAllowed ? '<button class="button primary" data-action="new-matter">新建人工事项</button>' : ''}`)}
    ${tabList}
    <div class="filters"><label class="field search-field"><input id="business-search" data-action="filter" data-field="search" placeholder="搜索事项编号、商品或商户" aria-label="搜索事项" value="${escape(filters.search || '')}"></label>${selectFilter('account', '接入账号', [['', '全部账号'], ...state.directory.accounts.map(item => [item.id, item.name])])}${selectFilter('group', '来源群', [['', '全部群'], ...state.directory.groups.map(item => [item.id, item.name])])}${selectFilter('status', '业务状态', [['', '全部状态'], ['active', '进行中'], ['paused', '已暂停'], ['ended', '已结束']])}${kind === 'demand' ? selectFilter('dataSource', '库存来源', [['', '全部来源'], ...Object.entries(stockSources)]) : ''}<button class="text-button clear-filters" data-action="clear-filters">清除筛选</button></div>
    <section class="card table-card"><div class="table-title"><h2>${titles[kind]}</h2><span>${rows.length} 项 · 当前显示 ${Math.min(rows.length - page * 20, 20)} 项</span></div><div class="table-scroll"><table class="data-table business-table"><colgroup><col><col><col><col><col><col></colgroup><thead><tr>${[kind === 'publication' ? '货源事项 / 商品' : kind === 'matching' ? '关联业务 / 动作' : '求购事项 / 来源', kind === 'publication' ? '当前可售 / 原价' : '关键条件', '范围', '状态', '最近更新', '操作'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.slice(page * 20, page * 20 + 20).map(item => businessRow(item, item.action_key ? 'action' : kind === 'matching' ? 'demand' : kind)).join('')}</tbody></table>${rows.length ? '' : empty('没有符合筛选的事项', state.demands.length + state.publications.length ? '可以清除筛选或调整搜索条件。' : simulationAllowed ? '载入演练场景，或发送一条模拟求购 / 货源消息。' : '等待中台接收消息并生成业务事项。', simulationAllowed ? '<button class="button secondary" data-action="navigate" data-page="simulation">进入模拟演练</button>' : '')}</div><div class="pagination"><span>每页 20 项</span><button data-action="business-page" data-page="${page - 1}" ${page === 0 ? 'disabled' : ''}>上一页</button><span class="current">${page + 1}</span><button data-action="business-page" data-page="${page + 1}" ${(page + 1) * 20 >= rows.length ? 'disabled' : ''}>下一页</button></div></section><p class="page-footnote">选择事项后在右侧查看详情；条件、权限和结果始终保留版本。</p>`;
}

function businessRow(item, kind) {
  const [status, tone] = statusOf(item, kind);
  const product = kind === 'publication' ? state.products.find(product => (item.product_ids || []).includes(product.id)) : null;
  const title = kind === 'action' ? item.payload?.followup ? '求购状态跟进' : item.kind === 'message' ? '求购结果入口通知' : '货源状态更新' : conditionTitle(item);
  const summary = kind === 'publication' ? item.source === 'group_message' ? `自报数量 ${item.quantity == null ? '未提供' : `${item.quantity} 台`} / 报价 ${item.quoted_price == null ? '未提供' : `¥ ${item.quoted_price}`}` : `可售 ${product?.quantity ?? '待核对'} 台 / 原价 ${product?.price ?? item.quoted_price ?? '待核对'}` : kind === 'action' ? '按当前条件与策略办理' : conditionSummary(item);
  return `<tr><td><div class="primary-cell"><strong>${escape(title)}</strong><small>${escape(shortId(identifier(item)))} · ${escape(merchantName(item.merchant_id))} ${escape(item.merchant_id || '')} · ${kind === 'publication' ? item.source === 'group_message' ? `原消息 ${escape(item.message_id)}` : `商品 ${escape((item.product_ids || []).join(' / ') || '待关联')}` : `条件 v${item.condition_version || 1}`}</small></div></td><td class="muted"><div class="primary-cell">${escape(summary)}${kind === 'demand' ? `<small>${escape(stockSource(item))}</small>` : ''}</div></td><td class="scope-cell">${escape(groupName(item.group_id))} · ${escape(accountId(item))}</td><td><span class="status-label ${tone}">${escape(status)}</span></td><td class="caption muted number">${formatTime(item.updated_at || item.created_at)}</td><td><button class="text-button" data-action="matter" data-kind="${kind}" data-id="${escape(identifier(item))}">查看详情</button></td></tr>`;
}

function renderPending() {
  const rows = filterRows(state.issues).filter(item => ui.pendingTab === 'all' || item.state === ui.pendingTab);
  const pending = state.issues.filter(item => item.state === 'open').length;
  return `${heading('把例外处理清楚', '团队共用待办池，决定、原因和处理人会保留记录。', '<button class="button primary" data-action="processing-history">查看处理记录</button>')}
    <div class="tabs">${[['open', `待处理 ${pending}`], ['resolved', '已处理'], ['all', '全部']].map(([value, label]) => `<button class="tab ${ui.pendingTab === value ? 'active' : ''}" data-action="pending-tab" data-tab="${value}">${label}</button>`).join('')}</div><div class="filters">${selectFilter('type', '待办类型', [['', '全部类型'], ['demand', '求购条件'], ['publication', '商品关联'], ['action', '执行结果'], ['batch', '消息识别']])}${selectFilter('account', '接入账号', [['', '全部账号'], ...state.directory.accounts.map(item => [item.id, item.name])])}${selectFilter('group', '来源群', [['', '全部群'], ...state.directory.groups.map(item => [item.id, item.name])])}<span class="caption muted desktop-only">自动更新 · 保留筛选</span></div>
    <div class="pending-grid"><section class="card pending-panel"><div class="card-header"><h2>${ui.pendingTab === 'resolved' ? '已处理事项' : '待处理事项'}</h2>${badge(`${rows.length} 项`, 'warning')}</div><div class="pending-list">${rows.filter(item => !ui.filters.pending?.type || item.kind === ui.filters.pending.type).map(pendingItem).join('') || empty('当前没有待办', '需要人工判断时，会保留依据并进入这里。')}</div></section><aside class="card advice-card desktop-only">${badge('处理提示')}<h2>先确认，再让业务续办</h2><p>1. 查看原文和当前条件<br>2. 修改判断并填写原因<br>3. 确认决定，重新判断后续动作</p><h3>事项已变化时</h3><p>旧版本决定会被拒绝，保留原因草稿，刷新后重新核对。</p><h2>最近处理</h2>${recentDecision()}</aside></div><p class="page-footnote">处理待办只记录业务决定；不会以 AI 身份代发自由回复。</p><div class="mobile-only card"><p class="muted">手机端可查看待办和依据</p><p class="caption muted">请在电脑端完成纠正、拆分与合并。</p></div>`;
}

function recentDecision() {
  const recent = [...state.evidence].reverse().find(item => item.name === 'human_decision');
  return recent ? `<p class="caption">${formatTime(recent.created_at)} ${escape(recent.data?.operator || '团队成员')} 已处理<br>${escape(shortId(recent.subject))}<br>原因：${escape(recent.data?.decision?.reason || '已记录业务决定')}</p>` : '<p class="caption muted">暂无人工处理记录</p>';
}

const POSTING_RESULTS = { allowed: ['允许发言', 'success'], review: ['待核实', 'warning'], violation: ['违规发言', 'error'] };
const POSTING_REASONS = {
  purchase: '识别为求购', publication: '识别为商品发布', quoted_publication: '引用商品消息并回复 1',
  non_trade_message: '不属于允许的交易发言', uncited_claim: '回复 1 但未引用商品消息',
  invalid_quote_target: '引用目标不符合群规', quote_unavailable: '缺少可核验的引用信息',
  quote_target_unavailable: '暂不能核实被引用的原消息', classification_uncertain: '证据不足，无法可靠分类',
  unsupported_content: '当前无法判定此消息类型', patrol_identity_unverified: '巡查身份待确认',
  publication_link_missing: '未附合规的小程序商品链接', publication_unrelated_promotion: '商品帖夹带无关引流',
  independent_advertisement: '独立广告或引流', normal_communication: '正常交流（不违规）', legacy_non_trade_unresolved: '旧非交易分类待核',
  publication_link_unverified: '暂不能核实小程序商品链接',
};
const POSTING_DAY = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' });
const POSTING_NOT_SENT = {
  offline_channel_unavailable: '未配置原生引用加 @ 的通道，仅登记本次违规。',
  native_capability_unverified: '未核实原群通道支持原生引用加 @，仅登记本次违规。',
  current_member_unverified: '无法核实原群中可 @ 的发帖人，仅登记本次违规。',
};
const POSTING_DECISIONS = {
  record_penalty: ['记录处罚决定', '处罚决定已记录，工作台未执行处罚。'],
  mark_false_positive: ['标记误报', '已标记误报，保留原始判定。'],
  resolve_violation: ['不处罚并结案', '已结案，不处罚。'],
};

function isPostingComplianceIssue(issue) {
  return issue?.kind === 'batch' && issue.reason === 'group_posting_violation';
}

function postingComplianceReason(record) {
  if (record.violations?.length) return record.violations.map(hit => POSTING_REASONS[hit.reason] || hit.reason).join('；');
  return POSTING_REASONS[record.reason] || record.reason || '未提供判定依据';
}

function postingViolationEvidence(violations) {
  return (violations || []).map(hit => `<small class="source-quote">${escape(POSTING_REASONS[hit.reason] || hit.reason)}${hit.evidence?.excerpt ? `：${escape(hit.evidence.excerpt)}` : ''}${hit.evidence?.rule === 'trade_group_no_unrelated_advertising' ? '（适用群规：禁止无关广告或引流）' : ''}</small>`).join('');
}

function postingReminder(record) {
  return record?.action_key && state.actions.find(action => action.action_key === record.action_key);
}

function renderPostingCounts(counts, limit, provided) {
  if (!provided) return '<p class="caption muted">当前中台未提供违规次数。</p>';
  const total = counts.reduce((sum, row) => sum + row.count, 0);
  const rows = counts.slice(0, limit).map(row => `<tr><td>${escape(groupName(row.group_id))}</td><td class="source-quote">${escape(row.sender_id)}</td><td class="number">${escape(row.date)}</td><td class="number">${escape(row.count)}</td></tr>`);
  return `<section class="card table-card" aria-label="确认违规次数"><div class="card-header"><h2>确认违规次数</h2>${badge(`${total} 次`, total ? 'warning' : 'neutral')}</div>
    ${rows.length ? `<div class="table-scroll"><table class="data-table"><thead><tr>${['来源群', '发言人 ID', '日期（北京时间）', '违规次数'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>` : '<p class="caption muted">当前筛选无已确认的违规次数。</p>'}</section>`;
}

function renderPostingCompliance() {
  const compliance = state.posting_compliance;
  const runtime = compliance.runtime || {};
  const publicationReminders = runtime.publication_reminders_effective === true;
  const remindersBlocked = compliance.reminders_enabled && runtime.publication_reminders_effective === false;
  const mode = !compliance.enabled ? '未启用' : publicationReminders ? '巡检及商品帖整改已启用' : remindersBlocked ? '巡检已启用，提醒受阻' : compliance.reminders_enabled ? '已配置提醒' : '仅观察';
  const group = compliance.group_id || runtime.group_id;
  const blockerLabels = {
    test_group_remediation_transport_unavailable: '原测试群的整改发送通道尚未接通',
    native_mention_and_quote_provider_missing: '商品帖的引用及单独 @ 发送能力尚未接通',
    generic_patrol_sender_missing: '其他群规的通用提醒发送通道尚未接通',
    generic_sender_missing: '其他群规目前仅登记，通用提醒发送通道尚未接通',
    publication_remediation_transport_unavailable: '商品帖的引用及单独 @ 发送通道当前不可用',
  };
  const blockers = (runtime.blocked_by || []).map(reason => blockerLabels[reason] || reason);
  const execution = runtime.last_finished_at ? `最近一次巡检执行：${formatTime(runtime.last_finished_at, true)}` : runtime.started_at ? '巡检执行入口已装配，等待本次启动后的新消息' : '';
  const records = (compliance.records || []).map(record => ({ ...record, date: Number.isFinite(record.occurred_at) ? POSTING_DAY.format(record.occurred_at * 1000) : '' }));
  const hasCounts = Array.isArray(compliance.violation_counts);
  const counts = hasCounts ? compliance.violation_counts : [];
  const options = (field, label, format = value => value) => [['', label], ...Array.from(
    new Set([...records, ...counts].map(row => row[field]).filter(Boolean))).sort().map(value => [value, format(value)])];
  const fields = [
    ['posting-group', '来源群', 'group_id', options('group_id', '全部来源群', groupName)],
    ['posting-sender', '发言人 ID', 'sender_id', options('sender_id', '全部发言人')],
    ['posting-date', '日期（北京时间）', 'date', options('date', '全部日期')],
  ];
  const filters = ui.filters.records || {};
  const selectedFilters = fields.filter(([name, , , choices]) => filters[name] && choices.some(([value]) => value === filters[name]));
  const matches = row => selectedFilters.every(([name, , field]) => row[field] === filters[name]);
  const entries = records.filter(matches).sort((first, second) => second.occurred_at - first.occurred_at);
  const dailyCounts = counts.filter(matches).sort((first, second) => second.date.localeCompare(first.date));
  const limit = ui.recordLimit || 20;
  const rows = entries.slice(0, limit).map(record => {
    const [label, tone] = POSTING_RESULTS[record.state] || ['未提供', 'neutral'];
    const action = postingReminder(record);
    const [reminder, reminderTone, reminderReason] = action ? messageSendStatus(action) : [record.action_key ? '未读到回执' : '未生成提醒', 'neutral'];
    const correctionSteps = postingCorrectionSteps(action);
    const planProblem = !action && record.reply_plan?.valid === false ? postingReplyProblem(record.reply_plan) : '';
    const resolution = POSTING_DECISIONS[record.resolution]?.[1];
    const source = record.event_id && state.messages.some(message => message.id === record.event_id) ?
      `<button class="text-button" data-action="record-detail" data-kind="message" data-id="${escape(record.event_id)}">查看原消息</button>` :
      record.batch_id ? `<button class="text-button" data-action="record-detail" data-kind="batch" data-id="${escape(record.batch_id)}">查看批次</button>` : '未提供';
    const original = record.quoted_event_id && state.messages.some(message => message.id === record.quoted_event_id) ?
      `<button class="text-button" data-action="record-detail" data-kind="message" data-id="${escape(record.quoted_event_id)}">查看被引消息</button>` : '';
    const issue = record.issue_id ? `<button class="text-button" data-action="matter" data-kind="issue" data-id="${escape(record.issue_id)}">查看待办</button>` : '';
    const receipt = action ? `<button class="text-button" data-action="matter" data-kind="action" data-id="${escape(action.action_key)}">查看提醒回执</button>` : '';
    const excerpt = postingViolationEvidence(record.violations) || (record.excerpt ? `<small class="source-quote">${escape(record.excerpt)}</small>` : '');
    const unresolvedLink = record.violations?.length && record.link_check?.state === 'review' ? `<small class="source-quote">${escape(postingComplianceReason(record.link_check))}（未计为缺链接）</small>` : '';
    return `<tr><td class="caption muted number">${formatTime(record.occurred_at, true)}</td><td><div class="primary-cell"><strong>${escape(groupName(record.group_id))}</strong><small>${escape(record.sender_id || '未记录发言人')}</small></div></td><td>${badge(resolution ? `原判定：${label}` : label, tone)}${resolution ? `<p class="caption muted">${escape(resolution)}</p>` : ''}</td><td><div class="primary-cell">${escape(postingComplianceReason(record))}${excerpt}${unresolvedLink}</div></td><td>${badge(reminder, reminderTone)}${reminderReason || planProblem ? `<p class="caption muted">${escape(reminderReason || planProblem)}</p>` : ''}${correctionSteps ? `<p class="caption muted">${escape(correctionSteps)}</p>` : ''}</td><td>${source}${original}${issue}${receipt}</td></tr>`;
  });
  return `<section class="notice"><div>${badge(mode, remindersBlocked ? 'warning' : compliance.enabled ? 'brand' : 'neutral')} <strong>${escape(group ? groupName(group) : '未配置群')}</strong>${group && groupName(group) !== group ? ` <span class="caption muted">${escape(group)}</span>` : ''}</div><p>仅显示授权群的巡检记录。提醒配置不代表已发送；接收方可见须核实。处罚仅记录人工决定。</p>${publicationReminders ? '<p>商品帖整改先引用原帖，确认提交后再单独 @ 原作者；两步分别保留回执。</p>' : ''}${execution ? `<p class="caption muted">${escape(execution)}</p>` : ''}${blockers.length ? `<p class="caption">${escape(blockers.join('；'))}。</p>` : ''}${runtime.last_error ? `<p class="caption">最近执行异常：${escape(runtime.last_error)}</p>` : ''}</section>
    <div class="filters">${fields.map(([name, label, , choices]) => selectFilter(name, label, choices)).join('')}</div>
    ${renderPostingCounts(dailyCounts, limit, hasCounts)}<p class="page-footnote">每条原消息最多计一次；待核、误报不计，提醒结果不影响次数。</p>
    <section class="card table-card" aria-label="最近群规判定">${rows.length ? `<div class="table-scroll"><table class="data-table"><thead><tr>${['时间', '来源群 / 发言人', '判定与处置', '判定依据', '提醒状态', '关联记录'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>` : empty('暂无对应的群规巡检记录', '调整筛选；暂无可读回的判定不代表没有违规发言。')}</section>${entries.length > limit || dailyCounts.length > limit ? '<div class="pagination"><button data-action="more-records">加载更多记录</button></div>' : ''}`;
}

function records() {
  const currentEnvironment = environment();
  const messages = state.messages.map(item => ({ type: 'message', typeName: ['out', 'outbound'].includes(item.direction) ? currentEnvironment.synthetic ? '出站合成消息' : '出站消息' : '入站消息', title: item.text, meta: item.id, at: item.at, group_id: item.group_id, state: '已记录', kind: 'message', id: item.id, raw: item }));
  const batches = state.batches.map(item => ({ type: 'batch', typeName: '识别批次', title: isPurchasePreview() ? '企微求购识别预览' : item.human_paused ? '条件缺少参照，转人工确认' : currentEnvironment.connected ? '原中台业务识别' : '有限场景规则处理', meta: `${item.id} · ${item.events?.length || 0} 条原文`, at: item.updated_at, group_id: item.group_id, state: statusOf(item, 'batch')[0], kind: 'batch', id: item.id, raw: item }));
  const actionTitles = { message: '求购结果 / 状态通知', backend: '货源变更动作', posting_check: '检查群规发言', posting_reminder: '群规违规提醒' };
  const actions = state.actions.map(item => ({ type: 'action', typeName: '动作与回执', title: actionTitles[item.kind] || '业务处理', meta: `${item.action_key} · ${item.kind}`, at: item.updated_at, group_id: item.group_id, state: statusOf(item, 'action')[0], kind: 'action', id: item.action_key, raw: item }));
  const labels = { human_decision: '人工决定', human_decision_required: '转人工确认', demand_created: '求购已记录', demand_revised: '求购条件更新', match_changed: '匹配结果已更新', supply_published: '货源已关联', seller_report_sale: '卖家报告售出', result_opened: '买家打开了结果入口' };
  const evidence = state.evidence.map(item => ({ type: item.source === 'operator' || /policy|control|directory/.test(item.name) ? 'audit' : 'evidence', typeName: item.source === 'operator' ? '人工审计' : '业务依据', title: labels[item.name] || item.name, meta: `${item.subject || ''} · ${item.source || (currentEnvironment.connected ? '原中台记录' : '本地规则')}`, at: item.created_at, group_id: item.group_id, state: '已记录', kind: 'evidence', id: item.event_key, raw: item }));
  return [...messages, ...batches, ...actions, ...evidence].sort((first, second) => (second.at || 0) - (first.at || 0));
}

function renderRecords() {
  if (!environment().connected || !state.posting_compliance) {
    if (ui.recordTab === 'posting-compliance') ui.recordTab = 'all';
    return renderOperationalRecords();
  }
  if (ui.recordTab === 'posting-compliance') {
    const back = '<button type="button" class="button secondary" data-action="record-tab" data-tab="all">返回运行记录</button>';
    return heading('群规巡检', '查看授权群的发言判定、提醒和人工处置。', back) + renderPostingCompliance();
  }
  const entry = '<div class="notice"><div><strong>群规巡检</strong><p class="muted">发言判定、提醒回执与人工处置相互独立。</p></div><button type="button" class="button secondary" data-action="record-tab" data-tab="posting-compliance">查看群规巡检</button></div>';
  return entry + renderOperationalRecords();
}

function renderOperationalRecords() {
  const currentEnvironment = environment();
  const receiptLabel = currentEnvironment.synthetic ? '合成回执已核对' : '执行回执已核对';
  const filters = ui.filters.records || {};
  const rows = records().filter(item => (ui.recordTab === 'all' || item.type === ui.recordTab) && (!filters.search || JSON.stringify(item).toLowerCase().includes(filters.search.toLowerCase())) && (!filters.result || (filters.result === 'unknown' ? item.raw.state === 'unknown' : item.raw.state === filters.result)));
  const unknown = state.actions.filter(item => item.state === 'unknown').length;
  return `${heading('每一步，都有依据', '从消息原文到执行结果，按同一条业务链路回看。', '<a class="button primary" href="/api/simulation/export" download>导出记录</a>')}<div class="tabs">${[['all', '全部记录'], ['message', '消息'], ['batch', '识别批次'], ['action', '动作与回执'], ['audit', '人工审计']].map(([value, label]) => `<button class="tab ${ui.recordTab === value ? 'active' : ''}" data-action="record-tab" data-tab="${value}">${label}</button>`).join('')}</div><div class="filters"><label class="field filter-field">记录范围<select aria-label="记录范围"><option>${escape(currentEnvironment.runLabel)}</option></select></label>${selectFilter('result', '结果状态', [['', '全部状态'], ['unknown', '结果待核实'], ['confirmed', receiptLabel], ['failed', '执行失败']])}<label class="field search-field">关联编号<input id="records-search" data-action="filter" data-field="search" value="${escape(filters.search || '')}" placeholder="搜索消息 / 事项 / 动作 ID"></label></div>${unknown ? `<div class="notice warning">${badge(`${unknown} 条结果待核实`, 'warning')}<p>未确认执行结果前，不自动重试。</p><button class="text-button" data-action="unknown-records">查看待核实动作</button></div>` : ''}<section class="card table-card"><div class="table-scroll"><table class="data-table record-table"><colgroup><col><col><col><col><col><col></colgroup><thead><tr>${['时间', '类型', '事件 / 依据', '结果', '范围', '操作'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.slice(0, ui.recordLimit || 20).map(item => `<tr><td class="caption muted number">${formatTime(item.at)}</td><td>${escape(item.typeName)}</td><td><div class="primary-cell"><strong>${escape(item.title)}</strong><small>${escape(shortId(item.meta))}</small></div></td><td class="status-label ${item.raw.state === 'unknown' ? 'warning' : ''}">${escape(item.state)}</td><td class="scope-cell">${escape(groupName(item.group_id))}</td><td><button class="text-button" data-action="record-detail" data-kind="${item.kind}" data-id="${escape(item.id)}">查看依据</button></td></tr>`).join('')}</tbody></table>${rows.length ? '' : empty('暂无对应记录', '调整筛选，或等待新的中台记录。')}</div>${rows.length > (ui.recordLimit || 20) ? '<div class="pagination"><button data-action="more-records">加载更多记录</button></div>' : ''}</section><p class="page-footnote">“已提交”“${receiptLabel}”“业务结束”分别记录；${currentEnvironment.synthetic ? '合成记录不表示真人收到或交易完成' : '接收方可见与交易完成须分别核实'}。</p>`;
}

async function refresh(options = {}) {
  if (refreshTask) {
    await refreshTask;
    if (!options.background) return refresh(options);
    return;
  }
  const requestSession = session;
  const task = api('/api/workbench/state');
  refreshTask = task;
  try {
    const previousEnvironment = environment();
    const next = await task;
    if (requestSession !== session) return;
    state = { directory: { accounts: [], groups: [], merchants: [] }, demands: [], publications: [], issues: [], actions: [], batches: [], results: [], messages: [], products: [], evidence: [], notifications: [], controls: [], ...next };
    ui.connectionError = '';
    ui.lastUpdated = Date.now() / 1000;
    if (previousEnvironment.simulationAllowed !== environment().simulationAllowed || previousEnvironment.title !== environment().title) route();
    else if (!document.querySelector('#page-content')) renderShell();
    else {
      const time = document.querySelector('.business-time');
      if (time) time.textContent = `业务时间 ${formatTime(state.now, true)}`;
      const count = document.querySelector('.nav-count');
      if (count) count.textContent = state.issues.filter(item => item.state === 'open').length || '';
      if (!options.background || (!selected && !modal.open && !['policies', 'accounts', 'simulation', 'settings'].includes(currentPage) && !document.activeElement?.matches('input,select,textarea'))) render();
    }
    updateConnectionStatus();
  } catch (error) {
    if (requestSession === session && session?.authenticated) {
      ui.connectionError = error.message;
      updateConnectionStatus();
    }
    throw error;
  } finally { if (refreshTask === task) refreshTask = null; }
}

function openModal({ title, subtitle = '', body, footer = '', onSubmit }) {
  if (!modal.open) previousFocus = document.activeElement;
  modalSubmit = onSubmit;
  modal.innerHTML = `<form class="modal-form"><header class="modal-header"><div><h1 id="modal-title">${escape(title)}</h1>${subtitle ? `<p class="muted">${escape(subtitle)}</p>` : ''}</div><button type="button" class="text-button" data-modal-close aria-label="关闭对话框">关闭</button></header><div class="modal-body">${body}</div><p class="form-error" role="alert" hidden></p><footer class="modal-footer">${footer || '<button type="button" class="button secondary" data-modal-close>取消</button><button type="submit" class="button primary" data-modal-submit>确认</button>'}</footer></form>`;
  modal.querySelectorAll('[data-modal-submit]').forEach(button => { button.type = 'submit'; });
  modal.querySelectorAll('[data-modal-close]').forEach(button => { button.type = 'button'; });
  if (!modal.open) modal.showModal();
}

function closeModal() {
  modal.close();
  modalSubmit = null;
  previousFocus?.focus?.({ preventScroll: true });
}

function closeDrawer() {
  selected = null;
  drawerRoot.replaceChildren();
  document.body.style.overflow = '';
  previousFocus?.focus?.({ preventScroll: true });
}

function drawerFrame(content, label = '事项详情') {
  drawerRoot.innerHTML = `<div class="drawer-scrim" data-action="close-drawer"></div><section class="drawer" role="dialog" aria-modal="true" aria-label="${escape(label)}" tabindex="-1">${content}</section>`;
  document.body.style.overflow = 'hidden';
  drawerRoot.querySelector('.drawer').focus({ preventScroll: true });
}

function detailUrl(kind, id) { return `/api/matters/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`; }

async function showMatter(kind, id) {
  previousFocus = document.activeElement;
  const detail = await api(detailUrl(kind, id));
  const subject = kind === 'issue' ? await api(detailUrl(detail.kind, detail.subject_id)) : detail;
  selected = { kind, id, detail, subject, subjectKind: kind === 'issue' ? detail.kind : kind, mode: 'detail' };
  renderDrawer();
}

function sourceEvents(entity) {
  return (entity.source_batches || []).flatMap(batch => batch.events || []);
}

function sourceContent(entity, eventId = '') {
  const events = sourceEvents(entity).filter(event => !eventId || (event.event_id || event.id) === eventId);
  const entries = events.map(event => `<div><p class="source-quote">${escape(event.content?.text || event.text || '消息包含附件，请查看原始记录')}</p><p class="caption muted source-quote">${formatTime(event.occurred_at ?? event.at, true)} · ${escape(groupName(event.group_id || entity.group_id))}${event.sender_id ? ` · 发送人 ID：${escape(event.sender_id)}` : ''} · ${escape(event.event_id || event.id || '')}</p></div>`);
  return entries.join('') || '<p class="muted">当前事项没有附带可显示的原消息，请展开完整链路核对。</p>';
}

function linkedActions(entity) {
  const id = identifier(entity);
  return state.actions.filter(item => item.subject === id || (item.payload?.entries || []).some(entry => entry.demand_id === id));
}

function postingCorrectionSteps(action) {
  const proof = action?.outcome;
  if (proof?.purpose !== 'posting_publication_correction' || !proof.steps) return '';
  const labels = {submitted: '已提交', unknown: '结果待核', blocked: '未发出', not_sent: '未发送'};
  const label = name => proof.steps[name]?.reason === 'configured_disabled' ? '配置关闭' :
    proof.steps[name]?.confirmation === 'local_outbound_echo' ? '已核对本机回传，未核实送达' : labels[proof.steps[name]?.state] || '未提供';
  const plan = proof.reply_plan || action.payload?.reply_plan;
  const configuration = plan ? `；${postingConfigurationSummary(plan)}` : '';
  return `引用：${label('quote')}；单独 @：${label('mention')}${configuration}`;
}

function postingConfigurationSummary(plan) {
  const sources = {global_default: '通用', group_override: '本群', legacy_global: '兼容原配置'};
  const describe = item => `配置：全局 v${item.config_versions.global ?? '未提供'} / 本群 v${item.config_versions.group ?? '未提供'}；引用正文来源：${sources[item.sources.quote_text] || '未提供'}；@ 正文来源：${sources[item.sources.mention_text] || '未提供'}`;
  return plan.merge_order ? `合并顺序：${plan.merge_order.map(scenario => {
    const item = plan.scenario_plans[scenario];
    return `${POSTING_REASONS[scenario]}（${describe(item)}；引用开关：${sources[item.sources.quote_enabled] || '未提供'} · ${item.quote_enabled ? '开启' : '关闭'}；艾特开关：${sources[item.sources.mention_enabled] || '未提供'} · ${item.mention_enabled ? '开启' : '关闭'}）`;
  }).join(' → ')}` : describe(plan);
}

function postingReplyProblem(plan) {
  const segments = {quote_text: '引用正文', mention_text: '艾特正文'};
  const reasons = {variable_missing: '变量缺值', rendered_text_too_long: '渲染正文超过 2000 字', invalid_rendered_characters: '含不可用字符',
    unknown_variable: '未知变量', invalid_placeholder: '占位符语法无效', enabled_text_empty: '启用段正文为空',
    reply_configuration_unavailable: '无法读取群回复配置',
    unverified_inventory_claim: '首查正文不能添加未经核实的数字、链接或可售承诺'};
  return (plan?.errors || []).map(error => {
    const scenarios = (error.scenarios || (error.scenario ? [error.scenario] : [])).map(name => POSTING_REASONS[name] || name);
    return `${scenarios.length ? scenarios.join(' + ') + ' · ' : ''}${segments[error.field] || error.field}：${reasons[error.reason] || error.reason}${error.variable ? ` ${error.variable}` : ''}`;
  }).join('；')
    || (plan?.reason === 'reply_configuration_unavailable' ? '无法读取群回复配置' : plan?.reason) || '请核对群回复配置';
}

function messageSendStatus(action) {
  const proof = action.outcome || {};
  if (action.kind === 'posting_reminder' && proof.reason === 'configured_disabled') return ['群回复已关闭', 'neutral', '本次两段均关闭；违规事实、次数及后台登记仍保留。'];
  if (action.kind === 'posting_reminder' && proof.reason === 'reply_configuration_invalid') return ['配置缺项、未发送', 'warning', `本次整组未发送：${postingReplyProblem(proof.reply_plan || action.payload?.reply_plan)}。后台登记仍保留。`];
  if (action.kind === 'posting_reminder' && proof.remediation_status === 'partial') return ['整改部分完成', 'warning', '引用已提交，单独 @ 尚未完成；请核对分步回执，不自动重发。'];
  if (action.kind === 'posting_reminder' && proof.reason === 'patrol_roster_unverified') return ['确认未发', 'warning', '缺少当前已核验的巡检成员名单；不使用通用提醒代发。'];
  if (action.state === 'cancelled') return ['已取消', 'neutral', proof.reason === 'queued_message_reassessment' ? '发送前按最新条件重新核对，此版本拟发文案已取消。' : '这条发送指令已取消。'];
  if (action.state === 'queued') return isPaused(action) ? ['范围已暂停', 'warning', '当前暂停提交此通知。'] : ['待提交', 'neutral', '等待工作台按现有规则处理。'];
  if (action.state === 'executing') return ['发送处理中', 'warning', '尚未取得发送结果。'];
  if (action.state === 'submitted' || action.state === 'confirmed') {
    if (action.kind === 'posting_reminder' && proof.synthetic === true) return ['合成提交已记录', 'brand', '仅验证原生动作契约，不代表真实群里可见。'];
    if (proof.synthetic === true || environment().synthetic) return ['合成回执已核对', 'brand', '这是合成回执，不代表真实微信送达。'];
    if (proof.receiver_visible === true) return ['接收方可见已核实', 'success', '已核实接收方可见，不代表已读。'];
    return ['已提交、送达未核实', 'warning', proof.local_echo_confirmed === true ? '已核对本机出站记录，接收方是否可见仍未核实。' : '已有通道执行回执，尚未核实接收方是否可见。'];
  }
  if (['blocked', 'failed'].includes(action.state) && (proof.definitely_not_sent === true || proof.definitely_not_executed === true)) {
    const nativeReason = action.kind === 'posting_reminder' && Object.hasOwn(POSTING_NOT_SENT, proof.reason) ? POSTING_NOT_SENT[proof.reason] : '';
    const reason = nativeReason || (proof.reason === 'external execution disabled' ? '工作台未开启外发，此通知未进入发送通道。' :
      /[\u3400-\u9fff]/.test(proof.reason || '') ? proof.reason : '现有账本有明确证据证明此通知未发出。');
    return ['确认未发', 'warning', reason];
  }
  if (action.kind === 'posting_reminder' && action.state === 'failed' && proof.synthetic === true) return ['合成提交失败', 'warning', '替身返回失败，不自动重试。'];
  return ['发送结果待核实', 'warning', '现有回执不足以判断是否发出；先核对记录，不自动重发。'];
}

function messageTarget(action) {
  const conversation = action.payload?.conversation_id;
  if (typeof conversation !== 'string' || !conversation) return ['发送目标', '未提供'];
  const personal = /^(PR|PS):[^:]+:([^:]+)$/.exec(conversation);
  let target = conversation;
  if (personal) {
    try { target = decodeURIComponent(personal[2]); }
    catch { return ['发送目标', conversation]; }
    if (personal[1] === 'PS') return ['私聊对象', target];
  }
  const group = state.directory.groups.find(item => item.id === target || item.id === conversation);
  return personal || group || target.endsWith('@chatroom') ? ['目标群', group?.name || target] : ['发送目标', target];
}

function renderMessageReceipt(action) {
  const [label, tone, reason] = messageSendStatus(action);
  const [targetLabel, target] = messageTarget(action);
  const proof = action.outcome || {};
  const plan = proof.reply_plan || action.payload?.reply_plan;
  const configured = action.kind === 'posting_reminder' && ['publication_link_missing', 'publication_unrelated_promotion', 'independent_advertisement'].includes(plan?.scenario);
  const frozenTarget = action.payload?.reply_target;
  const variableSources = {global_default: '通用配置', group_override: '本群设置', trusted_group_catalog: '可信群目录',
    verified_member_profile: '已核验成员档案', quoted_source_event: '原消息', posting_scenario: '违规场景', missing: '未提供'};
  const variables = (plan?.merge_order?.map(scenario => plan.scenario_plans[scenario]) || [plan]).flatMap(item =>
    Object.entries(item?.variables || {}).map(([name, variable]) =>
      `${plan?.merge_order ? POSTING_REASONS[item.scenario] + ' · ' : ''}${name}：${variableSources[variable.source] || '未提供'}${variable.value?.trim() ? '' : '（缺值）'}`)).join('；');
  const copy = configured ? `<div class="key-value"><span class="caption muted">引用目标（原消息 ID）</span><p class="source-quote">${escape(frozenTarget?.message_id || (plan.quote_enabled ? proof.quoted_message_id || '未提供' : '配置关闭'))}</p></div>
    <div class="key-value"><span class="caption muted">艾特对象（成员 ID）</span><p class="source-quote">${escape(frozenTarget?.sender_id || (plan.mention_enabled ? proof.mention_member_ids?.join('、') || '未提供' : '配置关闭'))}</p></div>
    ${[['quote', '引用'], ['mention', '艾特']].map(([name, title]) => `<div class="key-value"><span class="caption muted">${title}${plan[name + '_enabled'] ? (plan.errors || []).some(error => error.field === name + '_text') ? '模板（未生成最终正文）' : '正文' : '备用正文（配置关闭）'}</span><p class="source-quote">${escape(plan[name + '_text'] || '未填写')}</p></div>`).join('')}`
    : `<div class="key-value"><span class="caption muted">拟发文案</span><p class="source-quote">${escape(action.payload?.text || '未提供')}</p></div>`;
  const scrmRecorded = proof.synthetic !== true && proof.binding_id && proof.account_id && action.scope && action.action_key && proof.scope === action.scope &&
    proof.action_key === action.action_key && action.payload?.conversation_id && proof.conversation_id === action.payload.conversation_id;
  return `<div class="drawer-status">${badge(label, tone)}<span class="caption muted">${formatTime(action.updated_at)}</span></div>
    <p class="muted">${escape(reason)}</p>${postingCorrectionSteps(action) ? `<p class="caption muted">${escape(postingCorrectionSteps(action))}</p>` : ''}${scrmRecorded ? '<p class="caption muted">SCRM 已登记发送指令，登记不等于发出。</p>' : ''}
    <div class="key-value"><span class="caption muted">${targetLabel}</span><p class="source-quote">${escape(target)}</p></div>
    ${postingViolationEvidence(action.payload?.violations)}${copy}${configured && variables ? `<p class="caption muted">冻结变量来源：${escape(variables)}</p>` : ''}`;
}

function renderDemandReceipts(demand) {
  const actions = linkedActions(demand).filter(action => action.kind === 'message');
  const replaced = new Set(actions.map(action => action.payload?.supersedes).filter(Boolean));
  const visible = actions.filter(action => action.state !== 'cancelled' || !replaced.has(action.action_key));
  if (!visible.length) return '';
  visible.sort((first, second) => second.updated_at - first.updated_at);
  return `<section class="detail-block" aria-label="动作与回执"><h2>动作与回执</h2>${visible.map(action => `<article class="trace-step">
    ${renderMessageReceipt(action)}<div><button class="text-button" data-action="matter" data-kind="action" data-id="${escape(action.action_key)}">查看回执详情</button></div>
    </article>`).join('')}</section>`;
}

function wecomReplyPreview(entity) {
  const preview = entity.wecom_reply_preview;
  if (!preview) return '';
  const { quote } = preview;
  const event = quote?.event_id ? sourceEvents(entity).find(item => item.event_id === quote.event_id) : null;
  const originalText = event?.content?.text || event?.text || quote?.text;
  const messageIdLabel = entity.synthetic === true ? '模拟原消息 ID' : entity.synthetic === false ? '企微原消息 ID' : '原消息 ID';
  const reason = {
    native_quote_unverified: '原消息已定位；企微原生引用发送尚未验收，当前不会外发。',
    quote_source_unverified: '无法核实这条求购的原消息；不会用其他消息替代，不外发。',
    inventory_unverified: '本次查数暂未核实；不会按“无匹配”回复，不外发。',
    group_rule_recorded_preview: '此处显示首查判定时保存的正文；提交结果见授权群规则。',
  }[preview.reason] || '仅供工作台查看，不外发。';
  const template = { matched: '有匹配', empty: '无匹配' }[preview.template];
  const copy = preview.reply_text;
  const plan = preview.receipt?.reply_plan || preview.reply_plan;
  const steps = preview.receipt?.steps;
  const source = {global_default: '通用', group_override: '本群', legacy_global: '原全局配置', legacy_group: '原本群设置'};
  const segments = plan ? Object.entries({quote: '引用', mention: '艾特'}).map(([name, label]) => {
    const step = steps?.[name];
    const status = !plan[`${name}_enabled`] ? '配置关闭' : ({submitted: '已提交，未验证送达', unknown: '待核实', blocked: '未发送', not_sent: '未发送', failed: '提交失败'})[step?.state] || '尚无回执';
    return `<div><h3>${label}正文 · ${status}</h3><p class="caption muted">${escape(source[plan.sources?.[`${name}_text`]])} ${name === 'mention' && plan.mention_target ? `· 原生对象 ID：${escape(plan.mention_target)}` : ''}</p><pre class="source-quote">${escape(plan[`${name}_text`])}</pre>${step?.reason ? `<p class="caption muted">${escape(step.reason)}</p>` : ''}</div>`;
  }).join('') : '';
  const version = copy?.source === 'group_override' ? `分群覆盖 v${copy.group_version}`
    : copy ? `全局默认 v${copy.global_version}` : preview.template_version !== undefined ? `v${preview.template_version}` : '';
  return `<section class="detail-block" aria-labelledby="wecom-reply-preview">
    <div class="card-header"><h2 id="wecom-reply-preview">企微引用回复预览</h2>${badge(preview.reason === 'group_rule_recorded_preview' ? '判定正文留档' : preview.status === 'preview' ? '仅预览，未发送' : '不外发', preview.status === 'preview' ? 'neutral' : 'warning')}</div>
    ${preview.data_domain === 'sample' ? '<p class="caption muted">库存来源：演练样本，不可作为真实可售或下单依据。</p>' : ''}
    <p class="muted">${reason}</p>
    ${quote ? `<div><h3>拟引用的求购原消息</h3>${originalText ? `<p class="source-quote">${escape(originalText)}</p>` : '<p class="muted">详情中未找到此 ID 对应的原文。</p>'}<p class="caption muted source-quote">${messageIdLabel}：${escape(quote.message_id)} · 发送人 ID：${escape(quote.sender_id)} · 会话 ID：${escape(quote.conversation_id ?? preview.route?.group_id)}</p></div>` : ''}
    ${plan ? `<p class="caption muted">配置版本：通用 v${escape(plan.config_versions?.global)} · 本群 v${escape(plan.config_versions?.group)}</p>${!plan.valid ? `<p class="caption muted">整组未发：${escape(postingReplyProblem(plan))}。查货结果仍保留。</p>` : ''}${segments}` : preview.text ? `<div><h3>回复正文${template ? ` · ${template} ${escape(version)}` : ' · 核实提示'}</h3><p class="source-quote">${escape(preview.text)}</p></div>` : ''}
  </section>`;
}

function buyerLink(entity) {
  const viewer = environment().synthetic ? `?viewer_id=${encodeURIComponent(entity.merchant_id || 'M01')}` : '';
  return entity.result_id ? `/results/${encodeURIComponent(entity.result_id)}${viewer}` : '';
}

function currentMatchCheck(entity) {
  return entity.match_check?.condition_version === entity.condition_version ? entity.match_check : null;
}

function matchCheckText(check) {
  if (!check) return '当前条件尚无可核验的查询结果。';
  if (check.status !== 'checked' || check.permission_checked !== true) return '查询未完成，无法判断是否有符合条件的在架货源。';
  if (check.count === 0) return '暂未找到符合当前条件的在架货源。';
  return `匹配 ${check.count} 条${check.quantity_reliable ? ` / ${check.quantity} 台` : '，库存台数待核实'}。`;
}

function renderStockRows(products, subject, linkProducts, quantityReliable = true) {
  return products.map(product => {
    const href = linkProducts ? `/goods/${encodeURIComponent(product.id)}${environment().synthetic ? `?viewer_id=${encodeURIComponent(subject.merchant_id || 'M01')}` : ''}` : '';
    const quantity = product.status === 'sold' ? '已售完' : quantityReliable && Number.isInteger(product.quantity) ? `可售 ${product.quantity} 台` : '台数待核实';
    const contents = `<div class="primary-cell"><strong>${escape([product.brand, product.model, product.memory, product.capacity, product.color].filter(Boolean).join(' · '))}</strong><small>${escape(product.id)} · ${escape(merchantName(product.seller_id))} · ${escape(product.condition)}</small></div><span class="caption brand-text">${quantity}</span><strong class="number">¥ ${escape(product.price ?? '—')}</strong>`;
    return href ? `<a class="match-row" href="${href}" target="_blank" rel="noopener">${contents}${icon('chevron')}</a>` : `<div class="match-row">${contents}</div>`;
  }).join('');
}

function renderDemandMatch(subject) {
  const check = currentMatchCheck(subject);
  const valid = check?.status === 'checked' && check.permission_checked === true;
  const alliance = subject.alliance_check;
  const link = valid && !alliance ? buyerLink(subject) : '';
  const products = valid && !alliance ? check.products || [] : [];
  const groupSummary = valid && !alliance && check.preferred_group_id ? `来源群 ${check.group_count} 条${check.quantity_reliable ? ` / ${check.group_quantity} 台` : ''} · ` : '';
  const allianceText = { matched: '联盟镜像找到符合条件候选', empty: '联盟镜像暂无符合条件候选',
    partial: '货源信息不完整，尚不能确认是否有货', unavailable: '联盟回查暂不可用', pending_refresh: '等待货盘刷新',
    declined: '有候选，暂无合适推荐', clarify: '求购条件待补充', guide: '非求购引导' }[alliance?.state] || '联盟回查待执行';
  const allianceRows = (alliance?.candidates || []).map((candidate) => `<div class="match-row"><div class="primary-cell"><strong>${escape(candidate.title)}</strong><small>${escape(candidate.id)} · 商户 UID ${escape(candidate.seller_uid)} · ${escape(Object.keys(candidate.matched_fields || {}).join(' · '))}</small></div><strong class="number">¥ ${escape(candidate.price ?? '—')}</strong></div>`).join('');
  return `<section class="detail-block"><div class="card-header"><h2>符合条件的当前货源</h2>${link ? `<a href="${link}" target="_blank" rel="noopener" class="text-button">打开买家结果</a>` : ''}</div>
    ${alliance ? `<p>${escape(allianceText)}${alliance.candidates ? ` · 候选 ${alliance.candidates.length} 条` : ''}${alliance.pool_observed_at ? ` · 镜像版本 ${formatTime(alliance.pool_observed_at, true)}` : ''}</p>
      ${alliance.recommendation?.text ? `<p class="source-quote">${escape(alliance.recommendation.text)}</p>` : ''}
      ${allianceRows}
      <p class="caption muted">库存来源：联盟在架镜像（Doris 导出） · 回查于 ${escape(formatTime(alliance.checked_at, true))}</p>` : `<p>${escape(matchCheckText(check))}</p><p class="caption muted">库存来源：${escape(stockSource(check?.data_source ? check : subject))}${valid && check.dataset_id ? ` · ${escape(check.dataset_id)}` : ''}</p>
      ${!valid && check?.reason ? `<p class="source-quote warning">${escape(check.reason)}</p>` : ''}
      ${check ? `<p class="caption muted">${escape(groupSummary)}${valid ? '查询时已核验买家权限 · ' : ''}条件 v${escape(check.condition_version)} · ${formatTime(check.checked_at, true)}</p>` : ''}
      ${check?.model_queries?.length ? `<ul>${check.model_queries.map(query => `<li>${escape(conditionTitle(query))} · ${query.status === 'checked' ? '已完成查货' : '查货未完成'}</li>`).join('')}</ul>` : ''}
      ${renderStockRows(products, subject, Boolean(link) && environment().synthetic, Boolean(check?.quantity_reliable))}${valid && products.length < check.count ? `<p class="caption muted">仅展示前 ${products.length} 条库存明细。</p>` : ''}`}</section>`;
}

function renderPurchaseIntakeFields(intent) {
  const filters = intent.filters || {};
  const options = intent.options || {};
  const requirements = intent.requirements || {};
  const preferences = intent.preferences || {};
  const fields = [
    ['品牌', filters.brand], ['品牌依据', { explicit: '原文明示', catalog: '由机型目录补全', unresolved: '尚未确定' }[intent.brand_source]],
    [intent.catalog_model_id ? '标准机型' : '机型', filters.model], ['原文机型', intent.model_name], ['版本', intent.version],
    ['运行内存', intent.memory], ['容量', filters.capacity], ['颜色', filters.color], ['成色', filters.condition],
    ['数量', intent.quantity == null ? null : `${intent.quantity} 台`],
    ['单价下限', filters.price_min == null ? null : `¥ ${filters.price_min} / 台`], ['单价上限', filters.price_max == null ? null : `¥ ${filters.price_max} / 台`],
    ['容量任选', options.capacity?.join(' / ')], ['颜色任选', options.color?.join(' / ')], ['成色任选', options.condition?.join(' / ')],
    ['不限条件', intent.unrestricted?.map(key => ({ capacity: '容量', color: '颜色', condition: '成色' }[key])).join('、')],
    ['原机', requirements.original == null ? null : requirements.original ? '是' : '否'], ['地区', requirements.location], ['购买渠道', requirements.purchase_channel],
    ['电池下限', requirements.battery_min == null ? null : `${requirements.battery_min}%`], ['电池上限', requirements.battery_max == null ? null : `${requirements.battery_max}%`],
    ['保修期下限', requirements.warranty_days_min == null ? null : `${requirements.warranty_days_min} 天`], ['排除项', requirements.excluded?.join('、')],
    ['偏好', [preferences.price === 'lower' && '价格较低', preferences.battery === 'higher' && '电池较好', preferences.condition === 'newer' && '成色较新'].filter(Boolean).join('、')],
    ['原文条件说明', intent.reason],
  ].filter(([, value]) => value != null && value !== '');
  const models = intent.model_options?.map((option, index) => `<div class="key-value"><dt>可接受机型 ${index + 1}</dt><dd class="source-quote">${escape(modelTitle(intakeModel(option)))}${option.catalog_model_id ? ' · 已核实目录' : ' · 机型待核实'}</dd></div>`).join('') || '';
  return `<section class="detail-block"><h2>系统识别结果</h2>${models ? '<p>同一项求购，机型任选，共享一份总数量和共同条件。</p>' : ''}<dl class="key-values">${models}${fields.map(([label, value]) => `<div class="key-value"><dt>${label}</dt><dd class="source-quote">${escape(value)}</dd></div>`).join('')}</dl><p class="caption muted">这是原消息的识别记录，不等同于当前生效条件。未提及或无法确认的条件不作默认补全。</p>${intent.reason ? `<p class="source-quote">${escape(intent.reason)}</p>` : ''}</section>`;
}

function renderSourceRecognition(subject) {
  const sources = subject.source_batches || [];
  const seller = sources.find(batch => batch.seller_intake)?.seller_intake || subject.recognition?.seller_intake;
  if (seller && seller.status !== 'not_seller') return renderSellerIntake(seller);
  const intake = sources.find(batch => batch.batch_id === subject.last_batch_id)?.purchase_intake || sources.find(batch => batch.purchase_intake)?.purchase_intake;
  const purchase = intake || subject.recognition?.purchase_intake;
  if (!purchase) return '';
  const reasons = {model_option_unresolved: '某个可接受机型尚未核实，整项求购待核对，尚未完成查货。',
    model_unresolved: '机型尚未核实，求购待核对。', unsupported_conditions: '部分原文条件尚不能完整用于查货，求购待核对。',
    recognition_unclear: '重复查表或校验后仍无法确定求购条件，原文已保留。',
    recognition_unavailable: '求购识别调用或结果校验失败，原文已保留，可重新识别或人工纠正。',
    purchase_intent_unresolved: '原文有明确求购表达，但尚未取得有效机型和条件，已保留待核，不能当作处理完成。',
    version_not_in_model: '目录机型与原文版本不一致，求购待核对。'};
  return `${purchase.status === 'needs_review' ? `<div class="notice warning"><p>${escape(reasons[purchase.reason] || '求购识别未完成，请核对原文和目录依据。')}</p></div>` : ''}${purchase.intent ? renderPurchaseIntakeFields(purchase.intent) : ''}${renderPurchaseIntakeEvidence(purchase)}`;
}

function sellerIntakeStatus(intake) {
  if (intake.reasons?.includes('model_unavailable')) return ['卖货识别未完成', 'error'];
  if (intake.reasons?.includes('model_unresolved')) return ['卖货机型待核实', 'warning'];
  if (intake.reasons?.includes('recognition_ambiguous')) return ['商品信息待核对', 'warning'];
  if (intake.reasons?.includes('product_link_missing')) return ['卖货待补商品链接', 'warning'];
  if (intake.status === 'needs_review' || intake.status === 'unavailable') return ['卖货待核对', 'warning'];
  return ['卖货已识别', 'brand'];
}

function renderSellerIntake(intake) {
  const reasons = {
    product_link_missing: '缺少原文商品链接，尚未收录为本群商品原帖。',
    source_ambiguous: '商品与原消息或链接不能一一对应，需要核对。',
    model_unresolved: '机型尚未通过目录核实，保留原词和候选。',
    recognition_ambiguous: '买卖语义或商品条件存在歧义，需要核对原文。',
    model_unavailable: '识别暂不可用，原文已保留。',
    source_unverified: '本群商品原帖来源未核实，暂不收录。',
  };
  const [label, tone] = sellerIntakeStatus(intake);
  return `<section class="detail-block"><div class="card-header"><h2>卖货识别结果</h2>${badge(label, tone)}</div>
    ${(intake.reasons || []).map(reason => `<p class="source-quote">${escape(reasons[reason] || '请核对原文和识别依据。')}</p>`).join('')}
    ${intake.reason ? `<p class="source-quote">${escape(intake.reason)}</p>` : ''}
    ${(intake.intents || []).map((intent, index) => {
      const filters = intent.filters || {};
      const fields = [['品牌', filters.brand], ['机型', filters.model || intent.model_name], ['原机型词', intent.model_name],
        ['运行内存', intent.memory], ['容量', filters.capacity], ['颜色', filters.color], ['成色', filters.condition],
        ['卖家报价', intent.quoted_price == null ? null : `¥ ${intent.quoted_price} / 台`],
        ['数量', intent.quantity == null ? null : `${intent.quantity} 台`], ['机况原文', (intent.condition_notes || []).join('；')],
        ['商品链接', (intent.source_links || []).join('；') || '未提供']].filter(([, value]) => value != null && value !== '');
      return `<h3>商品 ${index + 1}</h3><dl class="key-values">${fields.map(([name, value]) => `<div class="key-value"><dt>${name}</dt><dd class="source-quote">${escape(value)}</dd></div>`).join('')}</dl>${renderPurchaseIntakeEvidence({...intake, intent})}`;
    }).join('')}<p class="caption muted">沿用原商品链接与原帖收录门槛；收录后自动结构化登记到货源，再核实库存。报价、数量和机况保留商家原意。</p></section>`;
}

function renderReportedSupply(supply) {
  const attributes = supply.attributes || {};
  const fields = [['商家报价', supply.quoted_price == null ? '未提供' : `¥ ${supply.quoted_price} / 台`],
    ['自报数量', supply.quantity == null ? '未提供' : `${supply.quantity} 台`],
    ['库存核实', supplyInventoryStates[supply.inventory_check?.status] || '库存待核'],
    ['核实可售数量', supply.inventory_check?.status === 'available' ? `${supply.inventory_check.quantity} 台` : '—'],
    ['核实依据', ({not_checked: '尚未核实', supply_changed: '货源规格或数量已变更，请重新核实'})[supply.inventory_check?.reason] || supply.inventory_check?.reason || '尚未核实'],
    ['核实人', supply.inventory_check?.operator || '—'],
    ['核实时间', supply.inventory_check?.checked_at ? formatTime(supply.inventory_check.checked_at, true) : '—'],
    ['电池健康', attributes.battery_health == null ? '未提供' : `${attributes.battery_health}%`],
    ['原机', attributes.original == null ? '未提供' : attributes.original ? '是' : '否'],
    ['地区', attributes.location || '未提供'], ['渠道', attributes.purchase_channel || '未提供'],
    ['机况原文', (supply.condition_notes || []).join('；') || '未提供'], ['商品链接', (supply.source_links || []).join('；') || '未提供']];
  return `<section class="detail-block"><h2>商品帖结构化货源</h2><dl class="key-values">${fields.map(([name, value]) => `<div class="key-value"><dt>${name}</dt><dd class="source-quote">${escape(value)}</dd></div>`).join('')}</dl><p class="caption muted">商品帖已登记，库存单独核实；未查询其他库存。可在“核对并纠正条件”中记录核实结果；库存待核时不作为已核实匹配，不代表订单或成交。</p></section>`;
}

function reportedSupplyFields(subject) {
  const draft = ui.drafts[identifier(subject)] || {};
  const fields = [['brand', '品牌'], ['model', '机型'], ['memory', '运行内存'], ['capacity', '容量'], ['condition', '成色'], ['color', '颜色']];
  return `<div class="field-grid">${fields.map(([name, label]) => `<label class="field">${label}<input name="${name}" data-draft="${name}" value="${escape(draft[name] ?? subject.filters?.[name] ?? '')}" ${['brand', 'model'].includes(name) ? 'required' : ''}></label>`).join('')}
    <label class="field">商家自报数量<input name="quantity" data-draft="quantity" type="number" min="1" max="1000000" step="1" value="${escape(draft.quantity ?? subject.quantity ?? '')}"></label>
    <label class="field">商家报价<input name="quoted_price" data-draft="quoted_price" type="number" min="0" step="0.01" value="${escape(draft.quoted_price ?? subject.quoted_price ?? '')}"></label></div>
    <section class="detail-block"><h3>核实此货源的库存</h3><p class="muted">当前：${escape(supplyInventoryStates[subject.inventory_check?.status] || '库存待核')}。先核对原帖与商家，再记录结果和下方依据；只更新此货源，不修改外部平台库存。</p>
    <div class="field-grid"><label class="field">本次核实结果<select name="inventory_status" data-draft="inventory_status">${[['', '不改变当前结果'], ...Object.entries(supplyInventoryStates)].map(([value, label]) => `<option value="${value}" ${draft.inventory_status === value ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
    <label class="field">核实可售数量<input name="inventory_quantity" data-draft="inventory_quantity" type="number" min="0" max="1000000" step="1" value="${escape(draft.inventory_quantity ?? subject.inventory_check?.quantity ?? '')}"></label></div><p class="caption muted">确认可售须填写明确正整数数量；缺货、下架记为零。修改规格或自报数量后，旧核实结果失效，需重新核实。</p></section>`;
}

function renderPurchaseIntakeEvidence(intake) {
  const intent = intake.intent || {};
  if (intent.model_options) return intent.model_options.map((option, index) => `<h3>可接受机型 ${index + 1} 的依据</h3>${renderPurchaseIntakeEvidence({...intake, intent: option})}`).join('');
  const confirmation = intent.model_confirmation;
  const confirmationKind = { typo: '错字纠正', homophone: '谐音核对', mixed_attributes: '属性拆分', model_choice: '同系列机型推断' }[confirmation?.kind];
  const candidates = intent.model_candidates || [];
  const lookups = intake.lookups || [];
  if (!intake.model && !intake.catalog_sha256 && !intent.catalog_model_id && !confirmation && !candidates.length && !lookups.length) return '';
  return `<section class="detail-block"><h2>机型目录与识别依据</h2>
    ${intent.catalog_model_id ? `<p class="source-quote">标准目录编号：${escape(intent.catalog_model_id)}</p>` : ''}
    ${confirmation ? `<p class="source-quote">原文片段：${escape(confirmation.source_text)}${confirmationKind ? `<br>核对方式：${confirmationKind}` : ''}<br>核对依据：${escape(confirmation.reason)}</p>` : ''}
    ${candidates.length ? `<div><p>目录候选</p><ul>${candidates.map(item => `<li class="source-quote">${escape(item.brand)} · ${escape(item.model)} · ${escape(item.model_id)}</li>`).join('')}</ul></div>` : ''}
    ${lookups.length ? `<div><p>模型查表记录</p><ul>${lookups.map(item => `<li class="source-quote">${escape(item.query)} · ${escape({ exact: '精确', alias: '别名', partial: '部分', fuzzy: '近似', none: '未查到' }[item.match_type] || item.match_type)} · ${escape(item.total)} 个候选${item.truncated ? '（候选未完整返回）' : ''}${escape({unbranded_pro_apple: ' · 未注明品牌的数字 + Pro／Pro Max，按苹果规则查表', mainland_generation_apple: ' · 国行加基础代际，按本群苹果规则查表', apple_shorthand: ' · 苹果机型简称，按本群规则查表', samsung_fold8: ' · 三星 Fold8 系列简称，已核对目录'}[item.brand_policy] || '')}</li>`).join('')}</ul></div>` : ''}
    ${intake.model ? `<p class="caption muted source-quote">模型：${escape(intake.model)}</p>` : ''}
    ${intake.catalog_sha256 ? `<p class="caption muted source-quote">目录 SHA-256：${escape(intake.catalog_sha256)}</p>` : ''}
    <p class="caption muted">目录提供机型参考，不代表实际库存。</p></section>`;
}

function renderPurchasePreviewDrawer(batch) {
  const intake = batch.purchase_intake || {};
  const [label, tone, description] = purchasePreviewStatus(batch);
  const sources = sourceEvents(batch);
  const events = sources.length ? sources : (batch.events || []);
  const sourceRows = events.map(event => `<div><p class="source-quote">${escape(event.content?.text ?? event.text ?? '')}</p><p class="caption muted source-quote">${formatTime(event.occurred_at ?? event.at, true)} · 发送人 ID：${escape(event.sender_id || batch.sender_id || '未记录')} · 事件 ID：${escape(event.event_id || event.id || '未记录')}</p></div>`).join('');
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">企微测试 · 只读预览</p><h1>${intake.status === 'draft' ? '测试求购草稿' : '测试消息识别批次'}</h1><p class="caption muted source-quote">${escape(groupName(batch.group_id))} · 批次 ${escape(batch.id)}</p></div><button type="button" class="text-button" data-action="close-drawer">关闭</button></header>
    <div class="drawer-status">${badge(label, tone)}<span class="caption muted">${escape(description)}</span></div>
    <div class="drawer-content"><div class="notice"><p>${PURCHASE_PREVIEW_BOUNDARY}</p></div>
    <section class="detail-block"><h2>企微消息原文</h2>${sourceRows || '<p class="muted">本批暂无可显示的原文。</p>'}</section>
    ${intake.status === 'draft' && intake.intent ? renderPurchaseIntakeFields(intake.intent) : ''}${renderPurchaseIntakeEvidence(intake)}</div>`, '企微测试识别预览');
}

function renderPostingIssue() {
  const { detail, subject } = selected;
  const record = state.posting_compliance?.records?.find(item => item.issue_id === detail.id);
  const action = postingReminder(record);
  const resolution = POSTING_DECISIONS[record?.resolution || detail.resolution || detail.decision]?.[1];
  const reason = record?.resolution_reason || detail.resolution_reason;
  const actor = record?.resolved_by || detail.resolved_by;
  const open = detail.state === 'open';
  const decisions = open ? Object.entries(POSTING_DECISIONS).map(([key, [label]]) =>
    `<button class="button secondary" data-action="posting-decision" data-decision="${key}">${label}</button>`).join('') : '';
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">人工待办 · ${escape(shortId(detail.id))}</p><h1>${issueTitle(detail)}</h1><p class="caption muted">${escape(groupName(detail.group_id || subject.group_id))}</p></div><button class="text-button" data-action="close-drawer">关闭</button></header>
    <div class="drawer-status">${badge(open ? '待处理' : '已处理', open ? 'warning' : 'success')}</div>
    <div class="drawer-content"><section class="detail-block"><h2>判定与原消息</h2><p>${escape(record ? postingComplianceReason(record) : issueSummary(detail))}</p>${sourceContent(subject, record?.event_id)}</section>
    ${action ? `<section class="detail-block"><h2>违规提醒回执</h2>${renderMessageReceipt(action)}</section>` : ''}
    ${resolution ? `<section class="detail-block"><h2>处置结果</h2><p>${escape(resolution)}</p>${actor ? `<p class="caption muted">处理人：${escape(actor)}</p>` : ''}${reason ? `<p class="source-quote">原因：${escape(reason)}</p>` : ''}</section>` : ''}
    ${open ? '<div class="notice"><p>本次操作只记录人工决定，不执行处罚，也不会撤回已提交的提醒。</p></div>' : ''}</div>
    ${open ? `<footer class="drawer-footer desktop-only">${decisions}</footer><div class="mobile-only notice"><p>请在电脑端记录处置决定。</p></div>` : ''}`, '群规违规待办');
}

function renderDrawer() {
  if (!selected) return;
  if (selected.kind === 'issue' && environment().connected && state.posting_compliance && isPostingComplianceIssue(selected.detail)) { renderPostingIssue(); return; }
  if (selected.subjectKind === 'batch' && isPurchasePreview()) { renderPurchasePreviewDrawer(selected.subject); return; }
  if (selected.mode === 'correct') { renderCorrection(); return; }
  if (selected.mode === 'trace') { renderTrace(); return; }
  const { subject, subjectKind: kind, detail } = selected;
  const [status, tone] = statusOf(subject, kind);
  const kindName = { demand: '求购事项', publication: '货源事项', issue: '人工待办', action: '动作与回执', batch: '识别批次' }[kind] || '业务事项';
  if (kind === 'action') { renderActionDrawer(); return; }
  const historical = kind === 'batch' && Boolean(subject.purchase_intake);
  const canDecide = session.role !== 'reply_admin';
  const filters = subject.filters || {};
  const fields = [['品牌', filters.brand], ['机型', filters.model], ['可接受机型', filters.model_options?.map(modelTitle).join(' 或 ')], ['运行内存', filters.memory], ['容量', filters.capacity],
    ['需求数量', subject.quantity == null ? null : `${subject.quantity} 台`], ['成色', filters.condition], ['颜色', filters.color],
    ['单价下限', filters.price_min == null ? null : `¥ ${filters.price_min} / 台`], ['单价上限', filters.price_max == null ? null : `¥ ${filters.price_max} / 台`], ...extraConditionFields(filters)];
  const productIds = subject.product_ids || [];
  const products = state.products.filter(product => productIds.includes(product.id));
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">${kindName}${selected.kind === 'issue' ? ` · ${escape(shortId(detail.id))}` : ''}</p><h1>${escape(kind === 'batch' ? '核对消息中的业务条件' : conditionTitle(subject))}</h1><p class="caption muted">${escape(shortId(identifier(subject)))} · ${escape(merchantName(subject.merchant_id))} ${escape(subject.merchant_id || '')} · ${escape(groupName(subject.group_id))}</p></div><button class="text-button" data-action="close-drawer">关闭</button></header>
    <div class="drawer-status">${badge(status, tone)}<span class="caption muted">${historical ? '保留原记录，未纳入求购事项 · ' : `条件 v${subject.condition_version || 1} · `}更新于 ${formatTime(subject.updated_at || subject.created_at)}</span>${canDecide && !historical && !terminal.has(subject.state) ? `<button class="button secondary desktop-only" data-action="matter-pause">${subject.human_paused ? '恢复事项' : '暂停事项'}</button>` : ''}</div>
    <div class="drawer-content">${selected.kind === 'issue' && detail.state === 'open' ? `<div class="notice warning"><p>${escape(issueSummary(detail))}</p></div>` : ''}
    ${kind !== 'batch' ? `<section class="detail-block"><div class="card-header"><h2>${kind === 'publication' ? '当前货源条件' : '当前生效条件'}</h2>${canDecide && !terminal.has(subject.state) ? `<button class="text-button desktop-only" data-action="correct">${kind === 'publication' && subject.source === 'group_message' ? '核对并纠正条件' : '纠正条件'}</button>` : ''}</div><dl class="key-values">${fields.map(([label, value]) => `<div class="key-value"><dt>${label}</dt><dd>${escape(value ?? '未指定')}</dd></div>`).join('')}</dl><p class="caption muted">明确的条件严格匹配；价格保留来源商品原价。</p></section>` : ''}
    ${kind === 'demand' ? renderDemandMatch(subject) : kind === 'publication' ? subject.source === 'group_message' ? renderReportedSupply(subject) : `<section class="detail-block"><h2>已关联商品</h2>${renderStockRows(products, subject, true) || `<p class="muted">当前未提供商品明细 · 关联编号：${escape(productIds.join(' / ') || '未关联')}</p>`}</section>` : ''}
    ${kind === 'demand' ? wecomReplyPreview(subject) : ''}
    ${kind === 'demand' ? (state.arrival_push_records || []).filter(record => record.empty?.demand_id === subject.id)
      .map(record => `<section class="detail-block"><h3>到货提醒</h3>${renderArrivalPush(context(), record)}</section>`).join('') : ''}
    <section class="detail-block"><div class="card-header"><h2>来源与判断依据</h2><button class="text-button" data-action="trace">展开完整链路</button></div>${sourceContent(subject)}<p class="caption muted">${environment().connected ? '原中台识别与人工决定' : '有限场景规则识别'} · 已保留原文</p></section>
    ${renderSourceRecognition(subject)}
    ${kind === 'demand' ? renderDemandReceipts(subject) : ''}</div>
    ${canDecide && kind === 'demand' && !terminal.has(subject.state) ? '<footer class="drawer-footer desktop-only"><span class="caption muted">更多事项操作</span><button class="text-button" data-action="split">拆分事项</button><button class="text-button" data-action="merge">合并事项</button><button class="text-button muted" data-action="complete">结束求购</button></footer>' : ''}
    ${canDecide && !historical && kind === 'batch' && subject.state === 'blocked' && !subject.corrected_by && !subject.recognition?.intents?.length ? '<button class="button secondary desktop-only" data-action="reidentify">重新识别这条消息</button>' : ''}
    ${canDecide && !historical && (kind === 'batch' || selected.kind === 'issue' && detail.state === 'open') ? '<button class="button primary desktop-only" data-action="correct">核对并纠正条件</button>' : ''}${canDecide ? '<div class="mobile-only notice"><p>请在电脑端完成纠正、拆分与合并。</p></div>' : ''}`, kindName);
}

function hasModelSpecs(option) {
  return Object.keys(option).some(key => key !== 'brand' && key !== 'model');
}

function modelSpecFields(options = [], prefix) {
  const rows = options.map((option, index) => {
    if (!hasModelSpecs(option)) return '';
    const fields = ['capacity', 'color'].filter(key => option[key] != null).map(key =>
      `<label class="field">${key === 'capacity' ? '容量' : '颜色'}<input name="${prefix}model_${index}_${key}" required maxlength="120" value="${escape(option[key])}"></label>`);
    return `<div class="detail-block"><h3>${escape(modelTitle(option))}</h3><div class="field-grid">${fields.join('')}</div></div>`;
  }).join('');
  return rows ? `<p class="caption muted">以下条件仅适用于对应机型。可调整机型顺序，请保留带单独条件的品牌和机型。</p>${rows}` : '';
}

function decisionFields(subject, prefix = '') {
  const filters = editableFilters(subject);
  const draft = ui.drafts[identifier(subject)] || {};
  const models = filters.model_options?.map(option => `${option.brand} | ${option.model}`).join('\n') || '';
  return `<div class="field-grid">${[['brand', '品牌', 'text'], ['model', '机型', 'text'], ['memory', '运行内存', 'text'], ['capacity', '容量', 'text'], ['quantity', '数量', 'number'], ['condition', '成色', 'text'], ['color', '颜色', 'text'], ['price_min', '单价下限', 'number'], ['price_max', '单价上限', 'number'], ['battery_min', '电池下限（%）', 'number'], ['battery_max', '电池上限（%）', 'number'], ['location', '地区（原词）', 'text'], ['warranty_days_min', '保修至少天数', 'number']].map(([name, label, type]) => `<label class="field">${label}<input name="${prefix}${name}" data-draft="${name}" type="${type}" ${models && ['brand', 'model'].includes(name) ? 'disabled' : ''} ${name === 'quantity' ? 'min="1" max="1000000" step="1"' : name.startsWith('battery_') ? 'min="0" max="100" step="0.1"' : type === 'number' ? 'min="0" step="0.01"' : ''} value="${escape(draft[name] ?? (name === 'quantity' ? subject.quantity ?? subject.recognition?.purchase_intake?.intent?.quantity : filters[name]) ?? '')}"></label>`).join('')}
    <label class="field">渠道（原词）<input name="${prefix}purchase_channel" data-draft="purchase_channel" value="${escape(draft.purchase_channel ?? filters.purchase_channel ?? '')}" maxlength="120"></label>
    <label class="field">原机要求<select name="${prefix}original" data-draft="original">${[['', '未指定'], ['true', '要求原机'], ['false', '明确要求非原机']].map(([value, label]) => `<option value="${value}" ${String(draft.original ?? filters.original ?? '') === value ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
    ${['capacity', 'color', 'condition'].map(name => `<label class="field">${{capacity: '容量', color: '颜色', condition: '成色'}[name]}任选（用 / 分隔）<input name="${prefix}${name}_options" data-draft="${name}_options" value="${escape(draft[`${name}_options`] ?? filters.options?.[name]?.join(' / ') ?? '')}" maxlength="2400"></label>`).join('')}</div><label class="field">可接受机型（每行：品牌 | 机型）<textarea name="${prefix}model_options" data-draft="model_options" maxlength="3000" placeholder="苹果 | iPhone 17 Pro&#10;苹果 | iPhone 18 Pro">${escape(draft.model_options ?? models)}</textarea></label><p class="caption muted">多行表示任选，共享上方的数量与其他条件。${filters.model_options?.some(hasModelSpecs) ? '含单独条件时需保留至少两款机型。' : '一行改为单一机型。不填写时使用上方的品牌与机型。'}填写任选后替代该项单值；原机未指定表示未限制，不代表允许忽略已有原机要求。</p>
    ${modelSpecFields(filters.model_options, prefix)}`;
}

function renderCorrection() {
  const { subject, subjectKind: kind, detail } = selected;
  const reason = ui.drafts[identifier(subject)]?.reason || '';
  if (kind === 'publication' && subject.source !== 'group_message' && !state.products.some(product => product.seller_id === subject.merchant_id)) {
    drawerFrame(`<header class="drawer-header"><h1>暂时无法纠正商品关联</h1><button class="text-button" data-action="drawer-back">返回详情</button></header><div class="notice warning"><p>当前中台未提供可选择的卖家商品明细。保留原关联 ${escape((subject.product_ids || []).join(' / ') || '未提供')}，取得有权商品后再提交决定。</p></div>${sourceContent(subject)}`, '商品关联待核对');
    return;
  }
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">${selected.kind === 'issue' ? `待办 ${escape(shortId(detail.id))}` : '人工纠正'} · 条件确认</p><h1>确认后，让事项继续</h1></div><button class="text-button" data-action="close-drawer">关闭</button></header><div class="drawer-status">${badge('当前事项待人工确认', 'warning')}<span class="caption muted">${escape(shortId(identifier(subject)))} · 条件 v${subject.condition_version || 1}</span></div>
    <section class="detail-block warning"><h2>买家 / 卖家原文</h2>${sourceContent(subject)}<p class="muted">${subject.human_paused || subject.effective_paused ? '当前事项暂停自动动作，其他获准事项继续。' : '提交前请核对当前条件；保存后按最新状态重新判断。'}</p></section>
    <form id="correction-form" class="drawer-form" data-form="correction"><h2>核对并纠正业务条件</h2>${kind === 'publication' && subject.source === 'group_message' ? reportedSupplyFields(subject) : decisionFields(subject)}${kind === 'batch' ? '<label class="field">业务类型<select name="intent"><option value="buy">求购</option><option value="sell">货源描述加商品链接</option></select></label>' : ''}${kind === 'publication' && subject.source !== 'group_message' ? `<label class="field">关联商品（按当前卖家货盘选择）<select name="product_id" required>${state.products.filter(product => product.seller_id === subject.merchant_id).map(product => `<option value="${escape(product.id)}" ${(subject.product_ids || []).includes(product.id) ? 'selected' : ''}>${escape(product.id)} · ${escape(product.model)} · ${escape(product.capacity)}</option>`).join('')}</select></label><p class="caption muted">引用原文已有的商品链接与消息，不创建新的链接证据。</p>` : ''}<label class="field">决定原因（必填）<textarea name="reason" required maxlength="1000" data-draft="reason" placeholder="填写核对依据和判断原因">${escape(reason)}</textarea></label><div class="detail-block brand"><h3>确认后将发生什么</h3><p class="muted">保存条件与决定，记录处理人和原因。按最新条件、库存、权限和策略重新判断尚未提交动作。</p></div><p class="form-error" role="alert" hidden></p><footer class="drawer-footer"><button type="button" class="button secondary" data-action="drawer-back">暂不处理</button><span></span><button type="submit" class="button primary">确认决定并续办</button></footer><p class="caption muted">提交前再次校验事项版本；如已变化，本次决定不提交并保留原因草稿。</p></form>`, '人工纠正');
}

function formConditions(data, existing = {}) {
  const filters = { ...existing };
  for (const key of ['brand', 'model', 'memory', 'capacity', 'condition', 'color', 'price_min', 'price_max', 'battery_min', 'battery_max', 'warranty_days_min', 'location', 'purchase_channel']) {
    if (data[key] === '') delete filters[key];
    else if (data[key] != null) filters[key] = key.startsWith('price_') || key.startsWith('battery_') || key === 'warranty_days_min' ? Number(data[key]) : data[key].trim();
  }
  if (filters.price_min !== existing.price_min || filters.price_max !== existing.price_max) delete filters.price_prefer;
  if (data.original != null) {
    if (data.original === '') delete filters.original;
    else filters.original = data.original === 'true';
  }
  const alternatives = {...filters.options};
  for (const name of ['capacity', 'color', 'condition']) {
    if (data[`${name}_options`] == null) continue;
    const choices = [...new Set(data[`${name}_options`].split(/[／/]/).map(value => value.trim()).filter(Boolean))];
    if (choices.length > 20 || choices.some(value => value.length > 120)) throw new Error('每项最多填写二十个有效任选条件。');
    if (choices.length) { alternatives[name] = choices; delete filters[name]; }
    else delete alternatives[name];
  }
  if (Object.keys(alternatives).length) filters.options = alternatives;
  else delete filters.options;
  if (data.model_options != null) {
    delete filters.model_options;
    const choices = data.model_options.split(/\r?\n/).filter(line => line.trim()).map(line => {
      const fields = line.split('|').map(value => value.trim());
      if (fields.length !== 2 || fields.some(value => !value || value.length > 120)) throw new Error('每行可接受机型须填写“品牌 | 机型”。');
      return {brand: fields[0], model: fields[1]};
    });
    if (choices.length > 10) throw new Error('一次最多接受十个机型。');
    existing.model_options?.forEach((option, index) => {
      if (!hasModelSpecs(option)) return;
      const {brand, model, ...specs} = option;
      const matches = choices.filter(choice => (!brand || choice.brand === brand) && choice.model === model);
      if (choices.length < 2 || matches.length !== 1 || hasModelSpecs(matches[0])) {
        throw new Error(`请保留至少两款机型，并确保带单独条件的“${brand} ${model}”只出现一次。`);
      }
      for (const key of ['capacity', 'color']) {
        const value = data[`model_${index}_${key}`];
        if (specs[key] == null || value == null) continue;
        if (!value.trim()) throw new Error('请填写该机型原有的容量或颜色。');
        specs[key] = value.trim();
      }
      Object.assign(matches[0], specs);
    });
    if (choices.length) {
      delete filters.brand;
      delete filters.model;
      if (choices.length === 1) Object.assign(filters, choices[0]);
      else filters.model_options = choices;
    }
  }
  return filters;
}

function decisionBody(decision, extra = {}) {
  const { kind, detail, subject } = selected;
  return { decision, expected_version: detail._version ?? detail.updated_at,
    ...(kind === 'issue' ? { subject_expected_version: subject._version ?? subject.updated_at, subject_decision: decision } : {}), ...extra };
}

async function submitDecision(decision, extra = {}) {
  return api(`${detailUrl(selected.kind, selected.id)}/decisions`, { method: 'POST', body: decisionBody(decision, extra) });
}

function conflict(error, retry) {
  openModal({ title: '事项已变化，请重新核对', subtitle: '本次决定未提交。原因草稿已保留。', body: `<div class="notice warning"><p>${escape(error.message)}</p></div><p class="muted">刷新后请核对当前条件、数量和版本，再提交新的决定。不会自动覆盖其他人的处理。</p>`, footer: '<button class="button secondary" data-modal-close>保留草稿</button><button class="button primary" data-modal-submit>刷新当前事项</button>', onSubmit: async () => { closeModal(); await retry(); } });
}

function renderActionDrawer() {
  const ledger = environment().synthetic ? '合成账本' : '执行账本';
  const action = selected.subject;
  const proof = action.outcome || {};
  const retryAllowed = ['message', 'backend'].includes(action.kind) && action.state === 'blocked' && (proof.definitely_not_sent === true || proof.definitely_not_executed === true);
  const inspectAllowed = ['message', 'backend'].includes(action.kind) && ['submitted', 'unknown', 'blocked'].includes(action.state);
  const storedMessage = proof.message || proof.reason || '';
  const outcomeMessage = /[\u3400-\u9fff]/.test(storedMessage) ? storedMessage : action.state === 'unknown' ? '暂时无法确认是否执行，不能直接重试。' : retryAllowed ? `${ledger}已证明未执行，可核对后重新办理。` : action.state === 'confirmed' ? `${ledger}中的执行记录与回执已核对。` : '按账本保留的结果继续核对。';
  const actionKind = { message: '发送业务消息', backend: environment().synthetic ? '更新合成货盘' : '更新平台货盘', posting_reminder: '群规违规提醒' }[action.kind] || '业务处理';
  const isMessage = ['message', 'posting_reminder'].includes(action.kind);
  const [label, tone] = statusOf(action, 'action');
  const result = isMessage ? `<section class="detail-block"><h2>通知发送详情</h2>${renderMessageReceipt(action)}</section>` :
    `${badge(label, tone)}<section class="detail-block warning"><h2>当前执行结果</h2><p>${escape(outcomeMessage)}</p><p class="caption muted">已提交、超时或未知结果，都不能当作未执行证明。</p></section>`;
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">动作与回执</p><h1>先核对，再决定是否续办</h1>${isMessage ? '' : `<p class="caption muted">${escape(shortId(action.action_key))}</p>`}</div><button class="text-button" data-action="close-drawer">关闭</button></header>
    ${result}<section class="detail-block"><h2>可核对的记录</h2><dl class="key-values"><div class="key-value"><dt>动作类型</dt><dd>${escape(actionKind)}</dd></div><div class="key-value"><dt>更新时间</dt><dd>${formatTime(action.updated_at)}</dd></div>${isMessage ? '' : `<div class="key-value"><dt>结果依据</dt><dd>${proof.definitely_not_executed || proof.definitely_not_sent ? '已证明未执行' : action.state === 'confirmed' ? `${ledger}已核对` : '仍待核对'}</dd></div>`}</dl><button class="text-button" data-action="trace">查看完整运行链路</button></section>
    <div class="notice"><p>仅核对这个动作保留的执行记录与回执，结果不明确时继续保持待核实；接收方可见须另行核验。</p></div><div class="actions desktop-only"><button class="button primary" data-action="inspect-action" ${inspectAllowed ? '' : 'disabled'}>核对${ledger}</button>${retryAllowed ? '<button class="button secondary" data-action="retry-action">确认未执行，重新办理</button>' : '<button class="button secondary" disabled>尚不满足重试条件</button>'}</div><details class="technical-details"><summary>展开技术详情</summary><pre>${escape(JSON.stringify(action, null, 2))}</pre></details>`, '未知结果核对');
}

function renderTrace() {
  const entity = selected.subject;
  const events = sourceEvents(entity);
  const linkedEvidence = state.evidence.filter(item => item.subject === identifier(entity) || item.subject === entity.subject || item.subject === entity.subject_id);
  const relevantActions = selected.subjectKind === 'action' ? [entity] : linkedActions(entity);
  const actionToInspect = relevantActions.find(action => ['message', 'backend'].includes(action.kind) && ['unknown', 'submitted', 'blocked'].includes(action.state));
  const stages = [
    ['01  原始消息', events.length ? events.map(event => `${event.event_id} · ${event.content?.text || event.text || '附件消息'}`).join('\n') : '当前动作的原文请沿关联事项查看。'],
    [environment().connected ? '02  中台业务识别' : '02  有限场景识别', `${(entity.source_batches || []).length} 个来源批次；${environment().connected ? '沿原中台识别、人工判断与来源记录核对。' : '识别范围仅限本地演练规则。'}`],
    ['03  持续事项版本', `${identifier(entity)} · 条件 v${entity.condition_version || 1} · 当前数据版本 ${entity._version ?? entity.updated_at}`],
    ['04  匹配与权限校验', selected.subjectKind === 'demand' ? matchCheckText(currentMatchCheck(entity)) : '权限与库存由服务端校验。'],
    ['05  动作提交', relevantActions.length ? relevantActions.map(action => `${action.action_key} · ${statusOf(action, 'action')[0]}`).join('\n') : '当前没有关联的已提交动作。'],
    ['06  结果核对', relevantActions.some(action => action.state === 'unknown') ? '仍有结果待核实。未证明未执行前，不自动重试。' : `${environment().synthetic ? '合成账本' : '执行账本'}状态与业务结束分别记录，接收方可见与交易完成须另行核实。`],
  ];
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">运行链路</p><h1>为什么得到这个结果</h1><p class="caption muted">${escape(shortId(identifier(entity)))}</p></div><button class="text-button" data-action="close-drawer">关闭</button></header>${stages.map(([title, body]) => `<section class="trace-step"><h3>${title}</h3><p class="source-quote">${escape(body)}</p></section>`).join('')}<details class="technical-details"><summary>展开技术详情 · ${linkedEvidence.length} 条业务依据</summary><pre>${escape(JSON.stringify({ source_batches: entity.source_batches, evidence: linkedEvidence, actions: relevantActions }, null, 2))}</pre></details>${actionToInspect ? `<footer class="drawer-footer desktop-only"><span></span><button class="button primary" data-action="matter" data-kind="action" data-id="${escape(actionToInspect.action_key)}">去核实结果</button></footer>` : ''}`, '完整运行链路');
}

function startOperation(type) {
  const subject = selected.subject;
  ui.operation = { type, id: identifier(subject), subject, version: subject._version, kind: selected.subjectKind,
    parts: [{ filters: { ...subject.filters }, quantity: subject.quantity == null ? null : Math.ceil((subject.quantity - (subject.completed_quantity || 0)) / 2) },
      { filters: { ...subject.filters }, quantity: subject.quantity == null ? null : Math.floor((subject.quantity - (subject.completed_quantity || 0)) / 2) }], selectedIds: [], reason: '' };
  closeDrawer();
  render();
  window.scrollTo({ top: 0 });
}

function renderOperation() {
  const operation = ui.operation;
  const subject = operation.subject;
  const isSplit = operation.type === 'split';
  const candidates = state.demands.filter(item => item.id !== subject.id && item.merchant_id === subject.merchant_id && !terminal.has(item.state));
  const source = `<section class="card stack"><div class="card-header"><h2>原事项 ${escape(shortId(subject.id))} · 条件 v${subject.condition_version}</h2>${badge('当前版本已载入')}</div><p class="caption muted">${escape(merchantName(subject.merchant_id))} ${escape(subject.merchant_id)} · ${escape(groupName(subject.group_id))}</p>${sourceContent(subject)}<p class="caption muted">当前剩余数量 ${subject.quantity == null ? '未指定' : `${subject.quantity - (subject.completed_quantity || 0)} 台`}，全部原文与数量关系保留。</p></section>`;
  return `${heading(isSplit ? '将复合求购拆成明确事项' : '合并重复事项，保留每一条来源', isSplit ? '拆分前核对原文、数量和条件；历史记录保留关联。' : '先核对主体、条件与数量关系；数量依据需明确。', '<button class="button secondary" data-action="cancel-operation">返回事项</button>')}
    <form data-form="operation" class="operation-layout">${source}${isSplit ? `<div class="split-grid">${operation.parts.map((part, index) => `<section class="card"><h2>子事项 ${index === 0 ? 'A' : 'B'}</h2>${decisionFields({ id: `${subject.id}-part-${index}`, filters: part.filters, quantity: part.quantity }, `part${index}_`)}<p class="caption muted">各子事项数量合计必须等于原事项剩余数量。</p></section>`).join('')}</div>` : `<section class="card stack"><h2>选择同一买家的相关事项</h2><div class="merge-candidate">${badge('主事项')}<div class="primary-cell"><strong>${escape(conditionTitle(subject))}</strong><small>${escape(shortId(subject.id))} · 条件 v${subject.condition_version}</small></div><span>需求 ${subject.quantity ?? '未指定'} 台</span></div>${candidates.map(item => `<label class="merge-candidate"><input type="checkbox" name="demand_ids" value="${escape(item.id)}" ${operation.selectedIds.includes(item.id) ? 'checked' : ''}><div class="primary-cell"><strong>${escape(conditionTitle(item))}</strong><small>${escape(shortId(item.id))} · 条件 v${item.condition_version} · ${escape(conditionSummary(item))}</small></div><span>剩余 ${item.quantity == null ? '未指定' : item.quantity - (item.completed_quantity || 0)} 台</span></label>`).join('') || '<p class="muted">没有可合并的同买家事项。请返回并核对来源。</p>'}</section><section class="card stack warning"><h2>确认最终条件与数量关系</h2><p>同一需求的重复表达不累加数量。请核对原文，在下方填写合并后的总需求数量。</p><p class="caption muted">不同买家、已结束、在途或结果未核实的事项不能合并。最终数量不能超过来源的剩余数量合计；全部来源与数量解释保留。</p>${decisionFields(subject)}<label class="choice"><input type="checkbox" name="quantity_confirmed" required>我已核对原文，确认最终条件和总需求数量</label></section>`}
    <section class="card stack"><label class="field">${isSplit ? '拆分' : '合并'}原因（必填）<textarea name="reason" required maxlength="1000" placeholder="填写原文依据和数量解释">${escape(operation.reason)}</textarea></label><p class="caption muted">确认后重新判断未提交的匹配和跟进；已提交与未知动作保留，全部来源与决定记录留存。</p></section><p class="form-error" role="alert" hidden></p><footer class="operation-footer"><span class="caption muted">提交前再次核验原事项与关联事项版本</span><button type="button" class="button secondary" data-action="cancel-operation">取消</button><button type="submit" class="button primary">${isSplit ? '预览并确认拆分' : '预览并确认合并'}</button></footer></form>`;
}

async function submitOperation(form) {
  const operation = ui.operation;
  const values = new FormData(form);
  const data = Object.fromEntries(values);
  const reason = data.reason.trim();
  if (!reason) throw new Error('请填写决定原因');
  operation.reason = reason;
  const request = { decision: operation.type, expected_version: operation.version, reason };
  if (operation.type === 'split') {
    request.parts = [0, 1].map(index => {
      const part = Object.fromEntries(Object.entries(data).filter(([key]) => key.startsWith(`part${index}_`)).map(([key, value]) => [key.slice(6), value]));
      return { filters: formConditions(part, operation.subject.filters), quantity: part.quantity === '' ? null : Number(part.quantity) };
    });
    const remaining = operation.subject.quantity == null ? null : operation.subject.quantity - (operation.subject.completed_quantity || 0);
    if (remaining != null && request.parts.reduce((sum, part) => sum + part.quantity, 0) !== remaining) throw new Error(`子事项数量合计必须等于剩余 ${remaining} 台`);
  } else {
    request.demand_ids = values.getAll('demand_ids');
    operation.selectedIds = request.demand_ids;
    if (!request.demand_ids.length) throw new Error('请至少选择一个同买家的关联事项');
    request.expected_versions = Object.fromEntries(request.demand_ids.map(id => [id, state.demands.find(item => item.id === id)._version]));
    request.filters = formConditions(data, operation.subject.filters);
    const sources = [operation.subject, ...request.demand_ids.map(id => state.demands.find(item => item.id === id))];
    if (data.quantity === '' && sources.some(item => item.quantity != null)) throw new Error('请明确填写合并后的总需求数量，避免重复表达被累加');
    if (data.quantity !== '') request.quantity = Number(data.quantity);
  }
  openModal({ title: operation.type === 'split' ? '确认拆分事项' : '确认合并事项', subtitle: '将保留原事项、原文和全部处理记录。', body: `<div class="notice"><p>${operation.type === 'split' ? `生成 ${request.parts.length} 个子事项，数量 ${request.parts.map(part => part.quantity ?? '未知').join(' + ')}。` : `合并 ${request.demand_ids.length + 1} 个同买家事项，总需求数量 ${request.quantity ?? '未指定'} 台。`}</p></div><p class="muted">${escape(reason)}</p><p class="caption muted">保存时再次验证所有来源版本，不能重复提交已经在途的动作。</p>`, onSubmit: async () => {
    try {
      const result = await api(`${detailUrl('demand', operation.id)}/decisions`, { method: 'POST', body: request });
      ui.operation = null;
      closeModal();
      await refresh();
      toast('决定已记录，已重新判断后续任务');
      await showMatter('demand', operation.type === 'merge' ? result.id : operation.id);
    } catch (error) {
      if (error.status === 409) { conflict(error, async () => { operation.subject = await api(detailUrl('demand', operation.id)); operation.version = operation.subject._version; await refresh(); }); }
      else throw error;
    }
  } });
}

function scopeControl() {
  openModal({ title: '暂停范围内的自动动作', subtitle: '入站消息继续记录，其他获准范围仍可运行。', body: `<label class="field">暂停范围<select name="scope">${[['global:all', '全部账号与群'], ...state.directory.accounts.map(item => [`account:${item.id}`, `接入账号 · ${item.name}`]), ...state.directory.groups.map(item => [`group:${item.id}`, `群 · ${item.name}`])].map(([value, label]) => `<option value="${escape(value)}">${escape(label)}</option>`).join('')}</select></label><label class="field">暂停原因（必填）<textarea name="reason" required placeholder="说明本次暂停的业务原因"></textarea></label><div class="notice warning"><p>已提交与结果未知动作继续保留核对流程；暂停不会撤回已经提交的动作。</p></div>`, footer: '<button class="button secondary" data-modal-close>暂不暂停</button><button class="button primary" data-modal-submit>确认暂停</button>', onSubmit: async data => {
    const separator = data.scope.indexOf(':');
    const scope_type = data.scope.slice(0, separator);
    const scope_id = data.scope.slice(separator + 1);
    await api('/api/workbench/controls', { method: 'POST', body: { scope_type, scope_id, paused: true, reason: data.reason } });
    closeModal();
    await refresh();
    toast('范围暂停已记录，入站消息继续收集');
  } });
}

function askMatterDecision(decision) {
  const subject = selected.subject;
  const title = { pause: '暂停这个事项', resume: '按最新状态重新判断', complete: '结束这条求购', retry: '确认未执行，重新办理', reidentify: '重新识别这条消息' }[decision];
  openModal({ title, subtitle: `${shortId(identifier(subject))} · 当前版本已载入`, body: `<div class="notice ${decision === 'resume' ? '' : 'warning'}"><p>${decision === 'reidentify' ? '保留当前批次原文和上次识别结果，重新提取机型与条件。仅限尚未产生业务事项、未经人工纠正的待核消息；继续遵守群授权和发送门禁。' : decision === 'resume' ? '恢复后按最新条件、库存、权限和策略重新判断。上层暂停仍然生效，不集中补发旧消息。' : decision === 'complete' ? '结束后停止继续匹配和跟进，保留历史和旧结果入口。' : decision === 'retry' ? '仅在账本已证明未执行时允许重新排队，仍受额度与时段限制。' : '仅暂停当前事项的自动动作，入站消息仍然保留。'}</p></div><label class="field">决定原因（必填）<textarea name="reason" required></textarea></label>`, onSubmit: async data => {
    try {
      await submitDecision(decision, { reason: data.reason });
      closeModal();
      await refresh();
      await showMatter(selected.kind, selected.id);
      toast('决定已保存，当前状态已重新核对');
    } catch (error) {
      if (error.status === 409) conflict(error, async () => { await refresh(); await showMatter(selected.kind, selected.id); });
      else throw error;
    }
  } });
}

function askPostingDecision(decision, draft = '') {
  const { kind, id, detail, subject } = selected || {};
  if (!environment().connected || !state.posting_compliance || kind !== 'issue' || !isPostingComplianceIssue(detail) || detail.state !== 'open' || !Object.hasOwn(POSTING_DECISIONS, decision)) return;
  const [title, message] = POSTING_DECISIONS[decision];
  openModal({ title, subtitle: draft ? '事项已刷新，请在核对后重新提交。' : shortId(id),
    body: `<div class="notice"><p>仅记录人工决定，不自动执行处罚。</p></div><label class="field">决定原因（必填）<textarea name="reason" required maxlength="1000">${escape(draft)}</textarea></label>`,
    onSubmit: async data => {
      const reason = data.reason.trim();
      if (!reason) throw new Error('请填写决定原因');
      try {
        await api(`${detailUrl(kind, id)}/decisions`, { method: 'POST', body: { decision, expected_version: detail._version, subject_expected_version: subject._version, reason } });
      } catch (error) {
        if (error.status !== 409) throw error;
        closeModal();
        await refresh();
        await showMatter(kind, id);
        if (selected.detail.state === 'open') askPostingDecision(decision, reason);
        else toast('此待办已处理，本次决定未提交。');
        return;
      }
      closeModal();
      await refresh();
      await showMatter(kind, id);
      toast(message);
    },
  });
}

function newMatter() {
  if (!environment().simulationAllowed) throw new Error('当前运行不允许通过模拟消息创建事项');
  openModal({ title: '通过模拟消息创建事项', subtitle: environment().connected ? '提交到共享中台测试运行，由原识别器处理，可能使用原模型预算并触发编排。' : '保留原始描述，经本地有限规则识别后进入业务列表。', body: `<div class="field-grid"><label class="field">商户<select name="sender_id">${state.directory.merchants.map(item => `<option value="${escape(item.id)}">${escape(item.name)} · ${escape(item.id)}</option>`).join('')}</select></label><label class="field">来源群<select name="group_id">${state.directory.groups.map(item => `<option value="${escape(item.id)}">${escape(item.name)}</option>`).join('')}</select></label></div><label class="field">业务原文<textarea name="text" required placeholder="例如：收 iPhone 15 Pro 256G，10台，原装无修。"></textarea></label><p class="caption muted">卖货请提供描述和商品链接；识别批次与后续动作请在提交后按记录核对。</p>`, footer: '<button class="button secondary" data-modal-close>取消</button><button class="button primary" data-modal-submit>记录并提交识别</button>', onSubmit: async data => {
    const group = state.directory.groups.find(item => item.id === data.group_id);
    await api('/api/simulation/messages', { method: 'POST', body: { ...data, account_id: group?.account_id || '' } });
    closeModal();
    await refresh();
    toast('原文已记录，请查看识别批次与业务事项');
  } });
}

function showNotifications() {
  openModal({ title: '站内通知', subtitle: `${environment().runLabel}的重要业务变化`, body: `<div class="notifications">${[...state.notifications].reverse().slice(0, 30).map(item => `<article class="notification-row"><h3>${escape(notificationTitle(item))}</h3><p>${escape(item.description || item.summary || '')}</p><small>${formatTime(item.at || item.created_at, true)} · ${escape(shortId(item.subject_id || item.subject))}</small></article>`).join('') || '<p class="muted">当前没有新的站内通知。</p>'}</div>`, footer: '<button class="button primary" data-modal-close>知道了</button>' });
}

async function handleAction(action, element, event) {
  const writeActions = ['scope-control', 'new-matter', 'correct', 'matter-pause', 'complete', 'retry-action', 'inspect-action', 'split', 'merge', 'posting-decision'];
  if (session?.role === 'reply_admin' && writeActions.includes(action)) throw new Error('文案配置账号不能提交其他业务变更');
  if (ui.connectionError && writeActions.includes(action)) throw new Error('当前为上次读取的数据，请先恢复连接再处理');
  if (window.matchMedia('(max-width:700px)').matches && writeActions.includes(action)) { toast('请在电脑端完成业务处理'); return true; }
  if (action === 'admin-reply-templates-reload') return handleAdminAction(action, element, policyContext(event));
  if (action.startsWith('admin-')) return handleAdminAction(action, element, context(event));
  if (event.type !== 'click' && action !== 'filter') return false;
  if (action === 'navigate') { ui.operation = null; location.hash = element.dataset.page; if (currentPage === element.dataset.page) route(); }
  else if (action === 'refresh') { await refresh(); toast('已更新当前运行状态'); }
  else if (action === 'business-tab') { ui.businessTab = element.dataset.tab; ui.businessPage = 0; location.hash = `business/${ui.businessTab}`; }
  else if (action === 'group-arrivals-reload') await loadGroupArrivals(groupArrivalsContext());
  else if (action === 'group-arrivals-follow') await followGroupArrival(groupArrivalsContext(), element.dataset.id);
  else if (action === 'pending-tab') { ui.pendingTab = element.dataset.tab; render(); }
  else if (action === 'record-tab') { ui.recordTab = element.dataset.tab; ui.recordLimit = 20; render(); }
  else if (action === 'filter') { (ui.filters[currentPage] ||= {})[element.dataset.field] = element.value; ui.businessPage = 0; render(); }
  else if (action === 'clear-filters') { ui.filters[currentPage] = {}; render(); }
  else if (action === 'business-page') { ui.businessPage = Number(element.dataset.page); render(); }
  else if (action === 'more-records') { ui.recordLimit = (ui.recordLimit || 20) + 20; render(); }
  else if (action === 'processing-history') { ui.recordTab = 'audit'; location.hash = 'records'; }
  else if (action === 'unknown-records') { ui.recordTab = 'action'; (ui.filters.records ||= {}).result = 'unknown'; render(); }
  else if (action === 'matter') { await showMatter(element.dataset.kind, element.dataset.id); }
  else if (action === 'close-drawer') { closeDrawer(); }
  else if (action === 'correct') { selected.mode = 'correct'; renderDrawer(); }
  else if (action === 'drawer-back') { selected.mode = 'detail'; renderDrawer(); }
  else if (action === 'trace') { selected.mode = 'trace'; renderDrawer(); }
  else if (action === 'matter-pause') { askMatterDecision(selected.subject.human_paused ? 'resume' : 'pause'); }
  else if (action === 'posting-decision') { askPostingDecision(element.dataset.decision); }
  else if (action === 'complete') { askMatterDecision('complete'); }
  else if (action === 'retry-action') { askMatterDecision('retry'); }
  else if (action === 'reidentify') { askMatterDecision('reidentify'); }
  else if (action === 'inspect-action') {
    openModal({ title: environment().synthetic ? '核对合成账本' : '核对执行账本', subtitle: '读取这个动作保留的执行效果与回执。', body: '<p class="muted">核对结果仍不明确时，动作继续保持待核实。</p><label class="field">核对原因（必填）<textarea name="reason" required></textarea></label>', onSubmit: async data => { await api(`${detailUrl('action', selected.subject.action_key)}/inspect`, { method: 'POST', body: { expected_version: selected.subject._version, reason: data.reason } }); closeModal(); await refresh(); await showMatter(selected.kind, selected.id); toast('账本已重新核对，请以当前结果为准'); } });
  }
  else if (action === 'split' || action === 'merge') { startOperation(action); }
  else if (action === 'cancel-operation') { const id = ui.operation.id; ui.operation = null; render(); await showMatter('demand', id); }
  else if (action === 'scope-control') { scopeControl(); }
  else if (action === 'new-matter') { newMatter(); }
  else if (action === 'notifications') { showNotifications(); }
  else if (action === 'record-detail') {
    if (['action', 'batch', 'demand', 'publication'].includes(element.dataset.kind)) { await showMatter(element.dataset.kind, element.dataset.id); selected.mode = 'trace'; renderDrawer(); }
    else {
      const record = records().find(item => item.id === element.dataset.id);
      openModal({ title: record.typeName, subtitle: record.id, body: `<p class="source-quote">${escape(record.title)}</p><p class="caption muted">${formatTime(record.at, true)} · ${escape(groupName(record.group_id))}</p><details><summary>展开保留的原始记录</summary><pre>${escape(JSON.stringify(record.raw, null, 2))}</pre></details>`, footer: '<button class="button primary" data-modal-close>关闭</button>' });
    }
  }
  else if (action === 'demo-login' && session?.mode === 'simulation') {
    const form = document.querySelector('#login-form');
    form.elements.username.value = element.dataset.role === 'admin' ? 'admin' : 'operator';
    form.elements.password.value = element.dataset.role === 'admin' ? 'demo-admin' : 'demo-operator';
    form.querySelector('[type="submit"]').focus();
  }
  else if (action === 'remembered-login') { await login(element.closest('form'), true); }
  else if (action === 'logout' && session?.authenticated) { await logout(); }
  return true;
}

async function handleCorrection(form) {
  const data = Object.fromEntries(new FormData(form));
  const subject = selected.subject;
  if (!data.reason.trim()) throw new Error('请填写决定原因');
  const directSupply = selected.subjectKind === 'publication' && subject.source === 'group_message';
  const filters = directSupply ? Object.fromEntries(['brand', 'model', 'memory', 'capacity', 'condition', 'color'].filter(name => data[name]?.trim()).map(name => [name, data[name].trim()])) : formConditions(data, editableFilters(subject));
  const extra = { reason: data.reason.trim(), filters, quantity: data.quantity === '' ? null : Number(data.quantity) };
  if (directSupply) {
    extra.quoted_price = data.quoted_price === '' ? null : Number(data.quoted_price);
    if (data.inventory_status) {
      extra.inventory_status = data.inventory_status;
      extra.inventory_quantity = data.inventory_status === 'pending' ? null : data.inventory_status === 'available' ? Number(data.inventory_quantity) : 0;
    }
  }
  if (selected.subjectKind === 'publication' && subject.source !== 'group_message') {
    if (!state.products.some(product => product.id === data.product_id && product.seller_id === subject.merchant_id)) throw new Error('缺少可核验的卖家商品，请取得商品明细后再提交');
    extra.product_ids = [data.product_id];
    extra.source_links = subject.source_links?.length ? subject.source_links : (subject.sources || []).flatMap(source => source.source_links || []);
    extra.source_message_ids = subject.source_message_ids?.length ? subject.source_message_ids : (subject.sources || []).map(source => source.message_id).filter(Boolean);
  }
  if (selected.subjectKind === 'batch') extra.recognition = { intents: [{ intent: data.intent, filters, quantity: extra.quantity }] };
  try {
    await submitDecision('correct', extra);
    delete ui.drafts[identifier(subject)];
    await refresh();
    await showMatter(selected.kind, selected.id);
    toast('人工决定已保存，业务已重新判断');
  } catch (error) {
    if (error.status === 409) conflict(error, async () => { const { kind, id } = selected; await refresh(); await showMatter(kind, id); selected.mode = 'correct'; renderDrawer(); });
    else throw error;
  }
}

function showLogin(message = '', checkRemembered = true) {
  if (session) session = { ...session, authenticated: false, csrf: null };
  refreshTask = null;
  ui.groupArrivals = [];
  ui.groupArrivalsError = '';
  state = null;
  selected = null;
  ui.operation = null;
  ui.connectionError = '';
  const currentEnvironment = environment();
  const localSimulation = session?.mode === 'simulation';
  const demoAccounts = localSimulation ? '<div class="login-demo"><strong>本机演练账号</strong><span>管理员 admin / demo-admin<br>运营 operator / demo-operator</span><div class="actions"><button class="text-button" data-action="demo-login" data-role="admin">填入管理员</button><button class="text-button" data-action="demo-login" data-role="operator">填入运营</button></div></div>' : '';
  const loginHelp = localSimulation ? '仅使用本机合成数据，未连接真实微信、平台或通知。' : '请使用当前实例配置的工作台账号和密码。工作台登录与上游中台认证分开。';
  const canRemember = !localSimulation && session?.remember_login_enabled === true;
  const rememberOption = canRemember ? '<div class="login-remember-option"><label class="login-check"><input name="remember_browser" type="checkbox" aria-describedby="remember-login-help">记住此浏览器</label><p id="remember-login-help" class="caption muted">首次勾选后，30 天内可使用「一键登录」。工作台不会为此保存密码，请仅在私人浏览器上勾选。</p></div>' : '';
  const rememberedLogin = canRemember ? '<div class="login-remembered" hidden><button class="button primary" type="button" data-action="remembered-login" aria-describedby="remembered-login-help">一键登录</button><p id="remembered-login-help" class="caption muted">使用此浏览器记住的工作台身份。</p></div>' : '';
  drawerRoot.replaceChildren();
  document.body.style.overflow = '';
  if (modal.open) closeModal();
  application.setAttribute('aria-busy', 'false');
  application.innerHTML = `<main class="login-wrap"><section class="card login-card"><div class="brand-lockup"><span class="brand-mark" aria-hidden="true">商</span><div><div class="brand-name">${WORKBENCH_NAME}</div><p class="caption muted">${escape(currentEnvironment.title)}</p></div></div><div class="stack"><h1>登录工作台</h1><p class="muted">查看业务、处理例外，让自动化继续。</p></div><form id="login-form" data-form="login"><p class="form-error notice error" role="alert" ${message ? '' : 'hidden'}>${escape(message)}</p>${rememberedLogin}<label class="field">工作台账号<input name="username" autocomplete="username" required></label><label class="field">密码<input name="password" type="password" autocomplete="current-password" required></label>${rememberOption}<button class="button primary" type="submit">进入工作台</button></form>${demoAccounts}<p class="caption muted">${loginHelp}</p></section></main>`;
  if (canRemember && checkRemembered) {
    const form = application.querySelector('#login-form');
    const panel = form.querySelector('.login-remembered');
    void api(REMEMBERED_SESSION_PATH).then(result => {
      if (result.remembered_browser !== true || !panel.isConnected || session?.authenticated) return;
      panel.hidden = false;
      form.querySelector('[type="submit"]').classList.replace('primary', 'secondary');
    }).catch(() => {});
  }
}

async function login(form, remembered = false) {
  if (!form || form.dataset.busy) return;
  form.dataset.busy = 'true';
  const buttons = form.querySelectorAll('button');
  const errorBox = form.querySelector('.form-error');
  for (const button of buttons) button.disabled = true;
  errorBox.hidden = true;
  try {
    if (remembered) {
      session = await api(REMEMBERED_SESSION_PATH, { method: 'POST', body: {} });
    } else {
      const body = { username: form.elements.username.value, password: form.elements.password.value };
      if (form.elements.remember_browser?.checked) body.remember_browser = true;
      session = await api(SESSION_PATH, { method: 'POST', body });
      form.elements.password.value = '';
    }
    await refresh();
    route();
  } catch (error) {
    if (!form.isConnected) return;
    const expired = remembered && error.status === 401;
    if (expired) {
      form.querySelector('.login-remembered').hidden = true;
      form.querySelector('[type="submit"]').classList.replace('secondary', 'primary');
    }
    errorBox.textContent = expired ? '一键登录已失效，请使用工作台账号和密码登录。' : error.message;
    errorBox.hidden = false;
    if (expired) form.elements.username.focus();
  } finally {
    delete form.dataset.busy;
    for (const button of buttons) button.disabled = false;
  }
}

async function logout() {
  try {
    session = await api(SESSION_PATH, { method: 'DELETE' });
  } catch (error) {
    if (error.status !== 401) throw error;
    showLogin(session?.remember_login_enabled ? '会话已失效，尚未清除一键登录。请重新登录后再退出。' : '当前工作台会话已失效，请重新登录。');
    return;
  }
  delete ui.admin;
  ui.drafts = {};
  clearTimeout(toastTimer);
  document.querySelector('#toast-root').replaceChildren();
  showLogin('', false);
}

document.addEventListener('click', async event => {
  const close = event.target.closest('[data-modal-close]');
  if (close) { event.preventDefault(); closeModal(); return; }
  const element = event.target.closest('[data-action]');
  if (!element || element.disabled) return;
  if (element.matches('input,select,textarea') || element.dataset.action === 'reload') return;
  event.preventDefault();
  if (element.dataset.busy) return;
  element.dataset.busy = 'true';
  try { await handleAction(element.dataset.action, element, event); }
  catch (error) { toast(error.message, 'error'); }
  finally { delete element.dataset.busy; }
});

for (const type of ['input', 'change']) {
  document.addEventListener(type, async event => {
    const element = event.target;
    if (element.dataset.draft && selected) (ui.drafts[identifier(selected.subject)] ||= {})[element.dataset.draft] = element.value;
    if (!element.dataset.action) return;
    if (type === 'input' && element.tagName === 'SELECT') return;
    if (type === 'change' && element.tagName === 'INPUT' && element.type === 'text') return;
    try { await handleAction(element.dataset.action, element, event); }
    catch (error) { toast(error.message, 'error'); }
  });
}

document.addEventListener('submit', async event => {
  const form = event.target;
  event.preventDefault();
  if (form.dataset.form === 'login') { await login(form); return; }
  const button = form.querySelector('[type="submit"]');
  const errorBox = form.querySelector('.form-error');
  if (button?.disabled) return;
  if (button) button.disabled = true;
  if (errorBox) errorBox.hidden = true;
  try {
    if (form.closest('#modal')) await modalSubmit?.(Object.fromEntries(new FormData(form)), form);
    else if (form.dataset.form === 'correction') await handleCorrection(form);
    else if (form.dataset.form === 'operation') await submitOperation(form);
    else if (form.dataset.adminForm === 'wecom-reply-templates') await saveWecomReplyTemplates(policyContext(), form);
  } catch (error) {
    if (errorBox?.isConnected) { errorBox.textContent = error.message; errorBox.hidden = false; }
    else toast(error.message, 'error');
  } finally { if (button?.isConnected) button.disabled = false; }
});

document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && selected && !modal.open) { event.preventDefault(); closeDrawer(); }
  if (event.key === 'Tab' && selected && !modal.open) {
    const focusables = [...drawerRoot.querySelectorAll('button:not(:disabled),a[href],input,select,textarea,summary')].filter(element => element.offsetParent !== null);
    if (focusables.length && event.shiftKey && document.activeElement === focusables[0]) { event.preventDefault(); focusables.at(-1).focus(); }
    else if (focusables.length && !event.shiftKey && document.activeElement === focusables.at(-1)) { event.preventDefault(); focusables[0].focus(); }
  }
});
modal.addEventListener('click', event => { if (event.target === modal) closeModal(); });
modal.addEventListener('cancel', () => { modalSubmit = null; });
window.addEventListener('hashchange', route);

async function initialize() {
  route();
  try {
    session = await api(SESSION_PATH);
    if (!session.authenticated) showLogin();
    else { await refresh(); route(); }
  } catch (error) {
    application.innerHTML = `<main class="error-page card">${empty('工作台暂时无法载入', error.message, '<button class="button primary" data-action="reload">重新载入</button>')}<p class="caption muted">请确认工作台服务及上游连接正常；不会自动切换为本地演练。</p></main>`;
    application.setAttribute('aria-busy', 'false');
    application.querySelector('[data-action="reload"]').addEventListener('click', () => location.reload());
  }
}

await initialize();
setInterval(async () => {
  if (!session?.authenticated || !state || document.hidden || selected || modal.open || ui.operation) return;
  try { await refresh({ background: true }); }
  catch { updateConnectionStatus(); }
}, 20000);
