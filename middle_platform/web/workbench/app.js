import { renderAdminPage, handleAdminAction, loadWecomReplyTemplates, saveWecomReplyTemplates, patrolControlReason } from './admin.js';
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
const ui = { businessTab: 'demand', pendingTab: 'open', recordTab: 'all', filters: {}, drafts: {}, postReviews: {} };
let state = null;
let session = null;
let selected = null;
let currentPage = 'overview';
let modalSubmit = null;
let previousFocus = null;
let toastTimer;
let refreshTask = null;
let matterRequest = 0;
let notificationModal = false;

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
function isMembershipAction(action) { return action.kind === 'backend' && action.payload?.operation === 'sync_membership'; }
function isSoldAction(action) { return action.kind === 'backend' && action.payload?.operation === 'mark_sold'; }
function shortId(value) { return String(value || '—').length > 22 ? `${String(value).slice(0, 18)}…` : String(value || '—'); }
function groupName(groupId) { return state.directory.groups.find(group => group.id === groupId)?.name || groupId || '私聊'; }
function merchantName(merchantId) { return state.directory.merchants.find(merchant => merchant.id === merchantId)?.name || merchantId || '—'; }
function accountId(entity) { return entity.account_id || state.directory.groups.find(group => group.id === entity.group_id)?.account_id || ''; }
function specificationText(filters, name) {
  return filters.unrestricted?.includes(name) ? '不限' : filters.options?.[name]?.join(' / ') || filters[name];
}
function conditionDetails(filters, quantity) {
  return [['品牌', filters.brand], ['机型', filters.model],
    ['可接受机型（共享总量）', filters.model_options?.map(option => `${option.brand} · ${option.model}`).join(' / ')],
    ['运行内存', filters.memory], ['容量', specificationText(filters, 'capacity')],
    ['需求数量', quantity == null ? null : `${quantity} 台`], ['成色', specificationText(filters, 'condition')],
    ['颜色', specificationText(filters, 'color')], ['单价下限', filters.price_min == null ? null : `¥ ${filters.price_min} / 台`],
    ['单价上限', filters.price_max == null ? null : `¥ ${filters.price_max} / 台`],
    ['原机', filters.original == null ? null : filters.original ? '是' : '否'], ['地区', filters.location], ['购买渠道', filters.purchase_channel],
    ['电池下限', filters.battery_min == null ? null : `${filters.battery_min}%`], ['电池上限', filters.battery_max == null ? null : `${filters.battery_max}%`],
    ['保修期下限', filters.warranty_days_min == null ? null : `${filters.warranty_days_min} 天`], ['排除项', filters.excluded?.join('、')]];
}
function conditionTitle(entity) {
  const filters = entity.filters || {};
  return [filters.model_options?.map(option => `${option.brand} ${option.model}`).join(' / ') || [filters.brand, filters.model].filter(Boolean).join(' '), filters.memory, specificationText(filters, 'capacity'), specificationText(filters, 'condition')].filter(Boolean).join(' · ') || entity.title || '条件待确认';
}
function conditionSummary(entity) {
  const filters = entity.filters || {};
  return [entity.quantity == null ? '数量未指定' : `${entity.quantity} 台${filters.model_options ? '（多机型共享）' : ''}`, specificationText(filters, 'color'), filters.price_max != null ? `预算 ≤ ${filters.price_max}` : ''].filter(Boolean).join(' / ');
}
function isNoResponsePaused(entity) { return entity.state === 'paused' && entity.pause_reason === 'no_response'; }
function canResumeMatter(entity) { return Boolean(entity.human_paused || isNoResponsePaused(entity)); }
function isPaused(entity) {
  if (isNoResponsePaused(entity)) return true;
  if (typeof entity.effective_paused === 'boolean') return entity.effective_paused;
  return entity.human_paused || state.controls.some(control => control.paused && (
    control.scope_type === 'global' || control.scope_type === 'group' && control.scope_id === entity.group_id ||
    control.scope_type === 'account' && control.scope_id === accountId(entity)
  ));
}
const stockSources = { sample: '样本库存', platform: '平台库存', simulation: '演练库存' };

function stockSource(entity) { return Object.hasOwn(stockSources, entity?.data_source) ? stockSources[entity.data_source] : '来源未核实'; }

function currentMatchStatus(entity) {
  if (entity.match_condition_version === entity.condition_version) return entity.match_status;
  return null;
}

function statusOf(entity, kind) {
  if (kind === 'batch' && isPurchasePreview()) return purchasePreviewStatus(entity);
  if (kind === 'batch' && entity.seller_intake) return entity.seller_intake.status === 'needs_review' ? ['卖货提取待核对', 'warning'] : ['卖货提取已记录', 'neutral'];
  if (kind === 'batch' && entity.purchase_intake) return ['历史识别记录', 'neutral'];
  if (kind === 'action' && ['message', 'posting_reminder'].includes(entity.kind)) return messageSendStatus(entity).slice(0, 2);
  if (kind === 'publication' && entity.seller_report_anchor === true) return [entity.state === 'sold' ? '卖家已报告售完' : entity.state === 'partially_sold' ? '卖家已报告部分售出' : '报售关联已记录', 'neutral'];
  if (terminal.has(entity.state)) return [{ completed: '已结束', cancelled: '已取消', split: '已拆分', merged: '已合并', sold: '已售完' }[entity.state], 'neutral'];
  if (['unknown', 'submitted', 'executing'].includes(entity.state)) return [entity.state === 'unknown' ? '结果待核实' : entity.state === 'submitted' ? '已提交' : '执行中', 'warning'];
  if (entity.human_paused) return ['待人工确认', 'warning'];
  if (kind === 'demand' && isNoResponsePaused(entity)) return ['无回应，普通跟进已暂停', 'warning'];
  if (isPaused(entity)) return ['范围已暂停', 'warning'];
  if (kind === 'demand') {
    const matchStatus = currentMatchStatus(entity);
    if (matchStatus === 'unavailable') return ['查询未完成', 'warning'];
    if (matchStatus !== 'checked') return ['库存待查询', 'neutral'];
    return entity.match_count ? [`已匹配 ${entity.match_count} 条`, 'brand'] : ['等待新货源', 'brand'];
  }
  if (kind === 'publication') return [{ linked: '在售', partially_sold: '部分售出', waiting_reference: '待确认关联', waiting_listing: '等待上架' }[entity.state] || '持续核对中', entity.state === 'waiting_reference' ? 'warning' : 'brand'];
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
  if (state && currentPage === 'simulation' && !environment().simulationAllowed) {
    currentPage = 'settings';
    history.replaceState(null, '', '#settings');
  }
  if (currentPage === 'business' && ['demand', 'publication', 'group-product-posts', 'group-arrivals', 'matching'].includes(tab)) ui.businessTab = tab;
  selected = null;
  matterRequest += 1;
  drawerRoot.replaceChildren();
  document.body.style.overflow = '';
  if (state) renderShell();
  if (currentPage === 'policies' && session?.authenticated) void loadWecomReplyTemplates(policyContext());
  if (isGroupArrivalsPage() && session?.authenticated) void loadGroupArrivals(groupArrivalsContext());
  if (state && session?.authenticated && location.hash.startsWith('#issue=')) {
    const issueId = new URLSearchParams(location.hash.slice(1)).get('issue');
    void openNotificationIssue(issueId, null, location.hash);
  }
}

function isGroupArrivalsPage() { return currentPage === 'business' && ui.businessTab === 'group-arrivals'; }

function groupArrivalsContext() {
  const ctx = context();
  ctx.render = () => { if (isGroupArrivalsPage() && session?.authenticated) render(); };
  return ctx;
}

function shellNavigation(items) {
  return items.filter(([page]) => page !== 'simulation' || environment().simulationAllowed).map(([page, label, symbol]) => `<button class="nav-item ${currentPage === page ? 'active' : ''}" data-action="navigate" data-page="${page}" ${currentPage === page ? 'aria-current="page"' : ''}>${icon(symbol)}<span>${label}</span>${page === 'pending' ? `<span class="nav-count">${state.issues.filter(issue => issue.state === 'open').length || ''}</span>` : ''}</button>`).join('');
}

function renderShell() {
  const currentEnvironment = environment();
  const title = navigation.find(item => item[0] === currentPage)[1];
  const pending = state.issues.filter(issue => issue.state === 'open').length;
  const [roleLabel, roleMark] = session.role === 'admin' ? ['管理员', '管']
    : session.role === 'reply_admin' ? ['文案配置员', '文'] : ['运营', '运'];
  application.innerHTML = `<aside class="sidebar" aria-label="主要导航">
    <div class="brand-lockup"><span class="brand-mark" aria-hidden="true">商</span><div><div class="brand-name">${WORKBENCH_NAME}</div><div class="brand-subtitle">BUSINESS OPERATIONS</div></div></div>
    <nav class="nav-list">${shellNavigation(navigation.slice(0, 7))}</nav>
    <div class="sidebar-bottom">${shellNavigation(navigation.slice(7))}<div class="environment-card"><strong>${escape(currentEnvironment.title)}</strong><span>${escape(currentEnvironment.description)}</span></div><div class="sidebar-role">${roleLabel} · 运营团队</div></div>
  </aside><div class="workspace">
    <header class="topbar"><span class="breadcrumb">工作台 / ${title}</span><button class="text-button business-time" data-action="refresh" aria-label="刷新工作台">业务时间 ${formatTime(state.now, true)}</button><span class="environment-chip">${escape(currentEnvironment.chip)}</span><button class="icon-button" data-action="notifications" aria-label="站内通知">${icon('bell')}${pending ? '<span class="notification-dot"></span>' : ''}</button><button class="avatar" data-action="navigate" data-page="settings" aria-label="当前身份与设置">${roleMark}</button></header>
    <header class="mobile-header"><div class="mobile-brand"><span class="brand-mark" aria-hidden="true">商</span><span>${WORKBENCH_NAME}</span><span class="environment-chip">${escape(currentEnvironment.chip)}</span></div><div class="mobile-page-title"><h1>${title}</h1><button class="text-button" data-action="notifications" aria-label="站内通知">${icon('bell')}</button></div></header>
    <div id="connection-status" class="notice warning connection-status" role="status" hidden></div>
    <main id="page-content" class="page-content" tabindex="-1"></main>
    <nav class="mobile-bottom-nav" aria-label="移动导航">${[['overview', '总览', 'grid'], ['business', '业务', 'briefcase'], ['pending', '待办', 'check'], ['settings', '我的', 'users']].map(([page, label, symbol]) => `<button data-action="navigate" data-page="${page}" class="${currentPage === page ? 'active' : ''}" ${currentPage === page ? 'aria-current="page"' : ''}>${icon(symbol)}<span>${label}</span></button>`).join('')}</nav>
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
  if (isPostingComplianceIssue(issue)) return '核对群规违规发言';
  if (issue.reason === 'seller_conditions_need_review') return '核对卖货提取与原帖';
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

function newestNotifications() {
  return [...state.notifications].sort((first, second) => (second.at || second.created_at || 0) - (first.at || first.created_at || 0));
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
  const notifications = newestNotifications().slice(0, 3);
  const steps = [['01  消息接入', `${state.messages.length} 条已记录`], ['02  业务识别', `${state.batches.length} 批 · ${state.batches.filter(item => item.state !== 'processed').length} 批待确认`], ['03  持续事项', `${demands.length + publications.length} 项活跃`], ['04  严格匹配', `${matches} 条当前匹配`], ['05  动作执行', `${unknown} 条结果待核实`]];
  const globalPause = state.controls.find(control => control.scope_type === 'global' && control.scope_id === 'all' && control.paused);
  const adminOnly = session.role !== 'admin' ? 'disabled title="需要管理员权限"' : '';
  return `${heading('让业务持续运行', '需要你判断的例外，在这里集中处理。', `<button class="button secondary" data-action="scope-control" ${adminOnly}>暂停范围</button>${globalPause ? `<button class="button primary" data-action="global-resume" ${adminOnly}>恢复全局</button>` : ''}${currentEnvironment.simulationAllowed ? '<button class="button primary" data-action="navigate" data-page="simulation">进入模拟演练</button>' : ''}`)}
    ${globalPause ? `<div class="notice warning"><p>全局自动化已暂停 · ${escape(controlSummary([globalPause]))}</p></div>` : ''}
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
    const title = intent && [intent.filters?.brand, intent.filters?.model || intent.model_name].filter(Boolean).join(' · ');
    return `<article class="pending-item"><div class="pending-item-copy"><h3 class="source-quote">${escape(title || label)}</h3><p class="pending-description source-quote">${escape(groupName(batch.group_id))} · ${formatTime(batch.updated_at, true)}</p><div>${badge(label, tone)}</div></div><button type="button" class="text-button" data-action="matter" data-kind="batch" data-id="${escape(batch.id)}">查看批次</button></article>`;
  }).join('');
  return `<section class="card stack" aria-labelledby="purchase-preview-heading"><div class="card-header"><h2 id="purchase-preview-heading">企微测试求购草稿</h2>${badge('只读预览')}</div><p class="muted">${PURCHASE_PREVIEW_BOUNDARY}</p>
    ${drafts.length ? `<div class="pending-list">${rows(drafts)}</div>` : empty('暂无测试草稿', '识别为明确的新求购后，草稿会显示在这里。')}
    ${other.length ? `<details class="technical-details"><summary>其他测试批次（${other.length}）</summary><div class="pending-list">${rows(other)}</div></details>` : ''}</section>`;
}

const postEvidenceReasons = {
  claim: '交易认领', shipment: '对应订单已发货', pending_shipment: '有效待发货订单',
  withdrawn: '原帖已撤回', off_shelf: '商品已下架', unavailable: '商品已核实不可售',
  not_checked: '尚未核验', reader_unavailable: '证据来源不可用', association_unverified: '原短链与商品关联未核实',
  observation_time_unverified: '观察时间未核实', orders_unverified: '订单或商品归属未核实',
  conflicting_observation: '同一观察时间的证据冲突', orders_uncovered: '订单覆盖不足', claims_uncovered: '本群认领覆盖不足',
  stale_observation: '源观测时间早于上次已核实的证据', accepted_claim_pending: '已接收的认领存在关联或身份缺口',
  shipment_history_uncovered: '缺少退款前的发货历史', original_status_unverified: '原帖是否撤回未核实',
  availability_unverified: '可售状态未核实', cancellation_not_rechecked: '取消订单不自动恢复推荐',
  wecom_group_not_active: '群未启用或该原帖来自上次启用，仅供回看',
  multiple_products_need_review: '一帖包含多件商品，须逐件核对平台关联',
};

function postEvidenceBadges(post) {
  const recommendation = ({ recommendable: ['核实可推荐', 'success'], excluded: ['排除推荐', 'warning'] })[post.recommendation?.state];
  const sale = ({ confirmed: ['首台成交已核实', 'brand'], claimed: ['已认领', 'warning'], no_evidence: ['覆盖内无认领或发货证据', 'neutral'] })[post.first_sale?.state];
  return badge(...(recommendation || ['推荐状态未知', 'neutral'])) + badge(...(sale || ['成交证据未知', 'neutral']));
}

function renderPostEvidence(post) {
  const recommendation = post.recommendation || {};
  const sale = post.first_sale || {};
  const coverage = sale.coverage || {};
  const check = post.evidence_check || {};
  const reasons = (item, fallback) => (item.reasons || []).map(reason => postEvidenceReasons[reason]).filter(Boolean).join('、') || fallback;
  return `<div class="detail-block">
    ${coverage.data_domain === 'sample' ? '<p class="caption muted">CSV 演练样本，不代表真实库存或订单覆盖。</p>' : ''}
    <p><strong>推荐依据：</strong>${escape(reasons(recommendation, recommendation.state === 'recommendable' ? '原帖有效、商品可售、订单和认领覆盖齐全' : '尚未核验'))}</p>
    <p><strong>认领与发货证据：</strong>${escape(reasons(sale, coverage.orders_complete && coverage.claims_complete ? '订单与认领覆盖齐全' : '尚未核验'))}</p>
    <p class="caption">订单历史覆盖：${coverage.orders_complete === true ? '完整' : '不足'} · 认领覆盖：${coverage.claims_complete === true ? '完整' : '不足'}</p>
    <p class="caption muted">我方读取时间：${check.read_at == null ? '尚未读取' : formatTime(check.read_at, true)} · 源观测时间：${check.observed_at == null ? '未提供' : formatTime(check.observed_at, true)}</p>
    ${check.source ? `<p class="caption muted source-quote">核验来源：${escape(check.source)}${recommendation.product_id ? ` · 对应商品 ${escape(recommendation.product_id)}` : ''}${check.error ? ` · ${escape(postEvidenceReasons[check.error] || check.error)}` : ''}</p>` : ''}
    ${(recommendation.evidence || []).map(fact => `<p class="caption source-quote">${fact.kind === 'shipment' && sale.first?.kind === 'shipment' ? '首台成交 · ' : ''}${escape(postEvidenceReasons[fact.kind] || fact.kind)} · ${formatTime(fact.occurred_at ?? fact.observed_at, true)} · ${escape(fact.source)}${fact.order_id || fact.message_id ? ` · ${escape(fact.order_id || fact.message_id)}` : ''}</p>`).join('')}
  </div>`;
}

function renderPostReview(post) {
  if (!environment().connected) return '<p class="caption muted">单帖证据受控复核在 connected 接入模式提供。</p>';
  if (!['admin', 'operator'].includes(session?.role)) return '';
  const review = ui.postReviews[post.event_id] || {};
  const disabled = review.busy || ui.connectionError || post.wecom_group_current === false || !post.recheck_revision;
  return `<div class="actions"><button type="button" class="button secondary" data-action="group-product-recheck" data-id="${escape(post.event_id)}" ${disabled ? 'disabled' : ''}>${review.busy ? '复核中…' : '复核当前原帖'}</button></div>
    ${review.error ? `<p class="form-error" role="alert">${escape(review.error)}</p>` : ''}`;
}

async function recheckGroupProductPost(identifier) {
  if (ui.postReviews[identifier]?.busy) return;
  const post = (state.group_product_posts || []).find(item => item.event_id === identifier);
  if (!environment().connected || !post?.recheck_revision || post.wecom_group_current === false) throw new Error('当前原帖不能复核，请先刷新并核对群白名单');
  const requestSession = session;
  ui.postReviews[identifier] = {busy: true};
  render();
  try {
    const checked = await api(`/api/workbench/group-product-posts/${encodeURIComponent(identifier)}/recheck`, {
      method: 'POST', body: {expected_revision: post.recheck_revision},
    });
    if (requestSession !== session) return;
    state.group_product_posts = state.group_product_posts.map(item => item.event_id === identifier ? checked : item);
    ui.postReviews[identifier] = {};
  } catch (error) {
    if (requestSession !== session) return;
    ui.postReviews[identifier] = {error: error.status === 409 ? `版本已变化，请先刷新原帖再复核。${error.message}` : error.message};
  } finally {
    if (requestSession === session) { ui.postReviews[identifier].busy = false; render(); }
  }
}

function renderGroupProductPosts(posts) {
  const groups = [...new Set(posts.map(post => post.group_id))];
  const expanded = new Set([...document.querySelectorAll('details[data-group-product-post][open]')].map(item => item.dataset.groupProductPost));
  const group = ui.filters.business?.postGroup;
  const rows = posts.filter(post => !group || post.group_id === group);
  const page = Math.min(ui.businessPage || 0, Math.max(0, Math.ceil(rows.length / 20) - 1));
  return `<section class="card stack" aria-labelledby="group-product-posts-heading">
    <div class="card-header"><h2 id="group-product-posts-heading">本群商品原帖</h2>${badge('本群候选')}</div>
    <p class="muted">回看授权群内已收录的商户原帖，包括往日记录。展开与刷新只读取已保存结果；点击复核后读取该原帖证据，认领与发货分别显示。</p>
    <div class="filters">${selectFilter('postGroup', '来源群', [['', '全部授权群'], ...groups.map(id => [id, `${groupName(id)} · ${id}`])])}</div>
    ${rows.length ? rows.slice(page * 20, page * 20 + 20).map(post => `<details data-group-product-post="${escape(post.event_id)}" ${expanded.has(post.event_id) ? 'open' : ''}>
      <summary>${formatTime(post.occurred_at, true)} · ${escape(groupName(post.group_id))} · ${escape(merchantName(post.merchant_id))} · ${escape(post.message_id)} ${postEvidenceBadges(post)}</summary>
      <dl class="key-values"><div class="key-value"><dt>群 ID</dt><dd>${escape(post.group_id)}</dd></div><div class="key-value"><dt>卖家 ID</dt><dd>${escape(post.merchant_id)}</dd></div><div class="key-value"><dt>原消息 ID</dt><dd>${escape(post.message_id)}</dd></div><div class="key-value"><dt>原短链</dt><dd>${escape(post.short_link)}</dd></div></dl>
      <pre class="source-quote">${escape(post.text)}</pre>
      ${post.seller_items ? renderSellerIntake({ ...post.seller_catalog, status: post.seller_status, items: post.seller_items, reasons: post.seller_reasons }) : ''}
      ${renderPostEvidence(post)}
      ${renderPostReview(post)}
    </details>`).join('') : empty('暂无已收录的商品原帖', '平台库存和其他群的消息不会出现在这里。')}
    ${rows.length > 20 ? `<div class="pagination"><span>每页 20 条 · 共 ${rows.length} 条</span><button data-action="business-page" data-page="${page - 1}" ${page === 0 ? 'disabled' : ''}>上一页</button><span class="current">${page + 1}</span><button data-action="business-page" data-page="${page + 1}" ${(page + 1) * 20 >= rows.length ? 'disabled' : ''}>下一页</button></div>` : ''}
  </section>`;
}

function renderBusiness() {
  const simulationAllowed = environment().simulationAllowed;
  const kind = ui.businessTab;
  const preview = isPurchasePreview();
  const posts = state.group_product_posts || [];
  const tabs = [['demand', '求购', state.demands.length], ['publication', '货源', state.publications.length], ['group-product-posts', '本群商品原帖', posts.length], ['matching', '匹配与跟进', state.actions.filter(item => item.payload?.followup).length], ['group-arrivals', '跨日到货建议']];
  const tabList = `<div class="tabs" role="tablist" aria-label="业务类型">${tabs.map(([value, label, count]) => `<button role="tab" aria-selected="${kind === value}" class="tab ${kind === value ? 'active' : ''}" data-action="business-tab" data-tab="${value}">${label}${preview || count === undefined ? '' : ` ${count}`}</button>`).join('')}</div>`;
  if (preview && kind === 'demand') return `${heading('业务中心', '查看企微测试群的求购识别结果。')}${tabList}${renderPurchaseDrafts()}`;
  if (kind === 'group-product-posts') return `${heading('业务中心', '按来源群回看商品原文。')}${tabList}${renderGroupProductPosts(posts)}`;
  if (kind === 'group-arrivals') return `${heading('业务中心', '回看本群新货首次匹配的跨日建议。')}${tabList}${renderGroupArrivals(groupArrivalsContext())}`;
  const filters = ui.filters.business || {};
  const source = kind === 'demand' ? state.demands : kind === 'publication' ? state.publications : [...state.demands, ...state.actions.filter(item => item.payload?.followup || ['message', 'backend'].includes(item.kind))];
  const rows = filterRows(source).filter(item => kind !== 'demand' || !filters.dataSource || item.data_source === filters.dataSource);
  const page = Math.min(ui.businessPage || 0, Math.max(0, Math.ceil(rows.length / 20) - 1));
  const titles = { demand: '求购事项', publication: '货源事项', matching: '匹配与跟进' };
  return `${heading('业务中心', '围绕持续事项，连接消息、条件、货源与后续动作。', simulationAllowed ? '<button class="button primary" data-action="new-matter">新建人工事项</button>' : '')}
    ${tabList}
    <div class="filters"><label class="field search-field"><input id="business-search" data-action="filter" data-field="search" placeholder="搜索事项编号、商品或商户" aria-label="搜索事项" value="${escape(filters.search || '')}"></label>${selectFilter('account', '接入账号', [['', '全部账号'], ...state.directory.accounts.map(item => [item.id, item.name])])}${selectFilter('group', '来源群', [['', '全部群'], ...state.directory.groups.map(item => [item.id, item.name])])}${selectFilter('status', '业务状态', [['', '全部状态'], ['active', '进行中'], ['paused', '已暂停'], ['ended', '已结束']])}${kind === 'demand' ? selectFilter('dataSource', '库存来源', [['', '全部来源'], ...Object.entries(stockSources)]) : ''}<button class="text-button clear-filters" data-action="clear-filters">清除筛选</button></div>
    <section class="card table-card"><div class="table-title"><h2>${titles[kind]}</h2><span>${rows.length} 项 · 当前显示 ${Math.min(rows.length - page * 20, 20)} 项</span></div><div class="table-scroll"><table class="data-table business-table"><colgroup><col><col><col><col><col><col></colgroup><thead><tr>${[kind === 'publication' ? '货源事项 / 商品' : kind === 'matching' ? '关联业务 / 动作' : '求购事项 / 来源', kind === 'publication' ? '当前可售 / 原价' : '关键条件', '范围', '状态', '最近更新', '操作'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.slice(page * 20, page * 20 + 20).map(item => businessRow(item, item.action_key ? 'action' : kind === 'matching' ? 'demand' : kind)).join('')}</tbody></table>${rows.length ? '' : empty('没有符合筛选的事项', state.demands.length + state.publications.length ? '可以清除筛选或调整搜索条件。' : simulationAllowed ? '载入演练场景，或发送一条模拟求购 / 货源消息。' : '等待中台接收消息并生成业务事项。', simulationAllowed ? '<button class="button secondary" data-action="navigate" data-page="simulation">进入模拟演练</button>' : '')}</div><div class="pagination"><span>每页 20 项</span><button data-action="business-page" data-page="${page - 1}" ${page === 0 ? 'disabled' : ''}>上一页</button><span class="current">${page + 1}</span><button data-action="business-page" data-page="${page + 1}" ${(page + 1) * 20 >= rows.length ? 'disabled' : ''}>下一页</button></div></section><p class="page-footnote">选择事项后在右侧查看详情；条件、权限和结果始终保留版本。</p>`;
}

function businessRow(item, kind) {
  const [status, tone] = statusOf(item, kind);
  const product = kind === 'publication' ? state.products.find(product => (item.product_ids || []).includes(product.id)) : null;
  const anchor = kind === 'publication' && item.seller_report_anchor === true;
  const title = anchor ? '卖家报售关联' : kind === 'action' ? isSoldAction(item) ? '卖家报售' : item.payload?.followup ? '求购状态跟进' : item.kind === 'message' ? '求购结果入口通知' : '货源状态更新' : conditionTitle(item);
  const summary = anchor ? '本地原帖关联 · 不作为平台订单成交证明' : kind === 'publication' ? `可售 ${product?.quantity ?? '待核对'} 台 / 平台价 ${product?.price ?? '待核对'}${item.quoted_price != null ? ` · 自报报价 ${item.quoted_price}` : ''}` : kind === 'action' ? '按当前条件与策略办理' : conditionSummary(item);
  return `<tr><td><div class="primary-cell"><strong>${escape(title)}</strong><small>${escape(shortId(identifier(item)))} · ${escape(merchantName(item.merchant_id))} ${escape(item.merchant_id || '')} · ${kind === 'publication' ? `商品 ${escape((item.product_ids || []).join(' / ') || '待关联')}` : `条件 v${item.condition_version || 1}`}</small></div></td><td class="muted"><div class="primary-cell">${escape(summary)}${kind === 'demand' ? `<small>${escape(stockSource(item))}</small>` : ''}</div></td><td class="scope-cell">${escape(groupName(item.group_id))} · ${escape(accountId(item))}</td><td><span class="status-label ${tone}">${escape(status)}</span></td><td class="caption muted number">${formatTime(item.updated_at || item.created_at)}</td><td><button class="text-button" data-action="matter" data-kind="${kind}" data-id="${escape(identifier(item))}">查看详情</button></td></tr>`;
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
  return POSTING_REASONS[record.reason] || record.reason || '未提供判定依据';
}

function postingReminder(record) {
  return record?.action_key && state.actions.find(action => action.action_key === record.action_key);
}

function renderPostingCounts(counts, limit, provided, formatGroup = groupName) {
  if (!provided) return '<p class="caption muted">当前中台未提供违规次数。</p>';
  const total = counts.reduce((sum, row) => sum + row.count, 0);
  const rows = counts.slice(0, limit).map(row => `<tr><td>${escape(formatGroup(row.group_id))}</td><td class="source-quote">${escape(row.sender_id)}</td><td class="number">${escape(row.date)}</td><td class="number">${escape(row.count)}</td></tr>`);
  return `<section class="card table-card" aria-label="确认违规次数"><div class="card-header"><h2>确认违规次数</h2>${badge(`${total} 次`, total ? 'warning' : 'neutral')}</div>
    ${rows.length ? `<div class="table-scroll"><table class="data-table"><thead><tr>${['来源群', '发言人 ID', '日期（北京时间）', '违规次数'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>` : '<p class="caption muted">当前筛选无已确认的违规次数。</p>'}</section>`;
}

function postingControlStatus(setting) {
  if (!setting || typeof setting.saved_enabled !== 'boolean' || typeof setting.effective !== 'boolean') return '<p class="caption muted">未提供可核实的状态</p>';
  const reasons = Array.isArray(setting.blocked_by) ? setting.blocked_by.map(patrolControlReason) : [];
  return `${badge(setting.saved_enabled ? '已保存开启' : '已保存关闭', setting.saved_enabled ? 'brand' : 'neutral')} ${badge(setting.effective ? '当前生效' : '当前不生效', setting.effective ? 'success' : 'neutral')}
    <p class="caption muted">启用起点 ${setting.started_at == null ? '—' : formatTime(setting.started_at, true)} · 操作人 ${escape(setting.operator || '—')}</p>${reasons.length ? `<p class="caption muted">${escape(reasons.join('；'))}</p>` : ''}`;
}

function renderPostingRoutes(routes, selectedGroup) {
  const entries = routes.filter(entry => !selectedGroup || entry.route.group_id === selectedGroup);
  const rows = entries.map(entry => `<tr><td><div class="primary-cell"><strong>${escape(entry.name || groupName(entry.route.group_id))}</strong><small>${escape(entry.route.group_id)}</small><small>${escape(entry.route.account_id)} · ${escape(entry.route.binding_id)} · ${escape(entry.route.scope)}</small></div></td>
    <td>${postingControlStatus(entry.patrol)}</td><td>${postingControlStatus(entry.reminders)}</td><td class="caption muted">版本 ${escape(entry.version)}<p>群授权 ${escape(entry.route_epoch?.id || '未生效')}</p></td></tr>`);
  return `<section class="card table-card" aria-label="逐群巡检状态"><div class="card-header"><h2>逐群巡检状态</h2></div>${rows.length ? `<div class="table-scroll"><table class="data-table"><thead><tr>${['授权群 / 账号 / 绑定 / 作用域', '巡检', '整改提醒', '配置版本'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>` : '<p class="caption muted">当前筛选没有可核实的授权群状态。</p>'}</section>`;
}

function renderPostingCompliance() {
  const compliance = state.posting_compliance;
  const mode = !compliance.enabled ? '未启用' : compliance.reminders_enabled ? '已配置提醒' : '仅观察';
  const group = compliance.group_id;
  const managed = compliance.managed === true;
  const routes = Array.isArray(compliance.routes) ? compliance.routes.filter(entry => entry?.route?.group_id) : [];
  const routeNames = new Map(routes.filter(entry => entry.name).map(entry => [entry.route.group_id, entry.name]));
  const postingGroupName = groupId => routeNames.get(groupId) || groupName(groupId);
  const records = (compliance.records || []).map(record => ({ ...record, date: Number.isFinite(record.occurred_at) ? POSTING_DAY.format(record.occurred_at * 1000) : '' }));
  const hasCounts = Array.isArray(compliance.violation_counts);
  const counts = hasCounts ? compliance.violation_counts : [];
  const options = (field, label, format = value => value) => [['', label], ...Array.from(
    new Set([...records, ...counts, ...(field === 'group_id' ? routes.map(entry => entry.route) : [])].map(row => row[field]).filter(Boolean))).sort().map(value => [value, format(value)])];
  const fields = [
    ['posting-group', '来源群', 'group_id', options('group_id', '全部来源群', postingGroupName)],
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
    const resolution = POSTING_DECISIONS[record.resolution]?.[1];
    const source = record.event_id && state.messages.some(message => message.id === record.event_id) ?
      `<button class="text-button" data-action="record-detail" data-kind="message" data-id="${escape(record.event_id)}">查看原消息</button>` :
      record.batch_id ? `<button class="text-button" data-action="record-detail" data-kind="batch" data-id="${escape(record.batch_id)}">查看批次</button>` : '未提供';
    const original = record.quoted_event_id && state.messages.some(message => message.id === record.quoted_event_id) ?
      `<button class="text-button" data-action="record-detail" data-kind="message" data-id="${escape(record.quoted_event_id)}">查看被引消息</button>` : '';
    const issue = record.issue_id ? `<button class="text-button" data-action="matter" data-kind="issue" data-id="${escape(record.issue_id)}">查看待办</button>` : '';
    const excerpt = record.excerpt ? `<small class="source-quote">${escape(record.excerpt)}</small>` : '';
    return `<tr><td class="caption muted number">${formatTime(record.occurred_at, true)}</td><td><div class="primary-cell"><strong>${escape(postingGroupName(record.group_id))}</strong><small>${escape(record.sender_id || '未记录发言人')}</small></div></td><td>${badge(resolution ? `原判定：${label}` : label, tone)}${resolution ? `<p class="caption muted">${escape(resolution)}</p>` : ''}</td><td><div class="primary-cell">${escape(postingComplianceReason(record))}${excerpt}</div></td><td>${badge(reminder, reminderTone)}${reminderReason ? `<p class="caption muted">${escape(reminderReason)}</p>` : ''}</td><td>${source}${original}${issue}</td></tr>`;
  });
  const summary = managed ? `${badge('逐群巡检', 'neutral')} <strong>${routes.length} 个授权群</strong>`
    : `${badge(mode, compliance.enabled ? 'brand' : 'neutral')} <strong>${escape(group ? groupName(group) : '未配置群')}</strong>${group && groupName(group) !== group ? ` <span class="caption muted">${escape(group)}</span>` : ''}`;
  const selectedGroup = selectedFilters.some(([name]) => name === 'posting-group') ? filters['posting-group'] : '';
  return `<section class="notice"><div>${summary}</div><p>${managed ? '白名单授权与巡检启用分别保存；每群实际状态见下方。' : '仅显示授权群的巡检记录。'}提醒配置不代表已发送；接收方可见须核实。处罚仅记录人工决定。</p></section>
    <div class="filters">${fields.map(([name, label, , choices]) => selectFilter(name, label, choices)).join('')}</div>
    ${managed ? renderPostingRoutes(routes, selectedGroup) : ''}${renderPostingCounts(dailyCounts, limit, hasCounts, postingGroupName)}<p class="page-footnote">每条原消息最多计一次；待核、误报不计，提醒结果不影响次数。</p>
    <section class="card table-card" aria-label="最近群规判定">${rows.length ? `<div class="table-scroll"><table class="data-table"><thead><tr>${['时间', '来源群 / 发言人', '判定与处置', '判定依据', '提醒状态', '关联记录'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>` : empty('暂无对应的群规巡检记录', '调整筛选；暂无可读回的判定不代表没有违规发言。')}</section>${entries.length > limit || dailyCounts.length > limit ? '<div class="pagination"><button data-action="more-records">加载更多记录</button></div>' : ''}`;
}

function records() {
  const currentEnvironment = environment();
  const messages = state.messages.map(item => ({ type: 'message', typeName: ['out', 'outbound'].includes(item.direction) ? currentEnvironment.synthetic ? '出站合成消息' : '出站消息' : '入站消息', title: item.text, meta: item.id, at: item.at, group_id: item.group_id, state: '已记录', kind: 'message', id: item.id, raw: item }));
  const batches = state.batches.map(item => ({ type: 'batch', typeName: '识别批次', title: isPurchasePreview() ? '企微求购识别预览' : item.human_paused ? '条件缺少参照，转人工确认' : currentEnvironment.connected ? '原中台业务识别' : '有限场景规则处理', meta: `${item.id} · ${item.events?.length || 0} 条原文`, at: item.updated_at, group_id: item.group_id, state: statusOf(item, 'batch')[0], kind: 'batch', id: item.id, raw: item }));
  const actionTitles = { message: '求购结果 / 状态通知', backend: '货源变更动作', posting_check: '检查群规发言', posting_reminder: '群规违规提醒' };
  const actions = state.actions.map(item => ({ type: 'action', typeName: '动作与回执', title: isMembershipAction(item) ? '会员状态同步' : isSoldAction(item) ? '卖家报售' : actionTitles[item.kind] || '业务处理', meta: `${item.action_key} · ${item.kind}`, at: item.updated_at, group_id: item.group_id, state: statusOf(item, 'action')[0], kind: 'action', id: item.action_key, raw: item }));
  const labels = { human_decision: '人工决定', human_decision_required: '转人工确认', demand_created: '求购已记录', demand_revised: '求购条件更新', match_changed: '匹配结果已更新', supply_published: '货源已关联', seller_report_sale: '卖家报告售出', sold_preflight: '报售提交前复核', sold_receipt: '卖家报售回执', result_opened: '买家打开了结果入口' };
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
  notificationModal = false;
  if (!modal.open) previousFocus = document.activeElement;
  modalSubmit = onSubmit;
  modal.innerHTML = `<form class="modal-form"><header class="modal-header"><div><h1 id="modal-title">${escape(title)}</h1>${subtitle ? `<p class="muted">${escape(subtitle)}</p>` : ''}</div><button type="button" class="text-button" data-modal-close aria-label="关闭对话框">关闭</button></header><div class="modal-body">${body}</div><p class="form-error" role="alert" hidden></p><footer class="modal-footer">${footer || '<button type="button" class="button secondary" data-modal-close>取消</button><button type="submit" class="button primary" data-modal-submit>确认</button>'}</footer></form>`;
  modal.querySelectorAll('[data-modal-submit]').forEach(button => { button.type = 'submit'; });
  modal.querySelectorAll('[data-modal-close]').forEach(button => { button.type = 'button'; });
  if (!modal.open) modal.showModal();
}

function closeModal() {
  notificationModal = false;
  modal.close();
  modalSubmit = null;
  previousFocus?.focus?.({ preventScroll: true });
}

function closeDrawer() {
  matterRequest += 1;
  selected = null;
  drawerRoot.replaceChildren();
  document.body.style.overflow = '';
  previousFocus?.focus?.({ preventScroll: true });
  if (location.hash.startsWith('#issue=')) { history.replaceState(null, '', '#pending'); route(); }
}

function drawerFrame(content, label = '事项详情') {
  if (selected?.kind === 'issue' && selected.fromNotification) {
    const issue = selected.detail;
    const version = selected.notificationVersion;
    const historical = Number.isInteger(version) && version !== issue._version;
    const notice = `<section class="detail-block" aria-label="通知待办来源"><p>待办 ${escape(issue.id)} · 当前待办 v${escape(issue._version)} · ${issue.state === 'open' ? '待处理' : '已处理'}</p>
      ${Number.isInteger(version) ? `<p>通知对应待办版本 v${version}${historical ? ' · 历史版本；下方为当前事项，历史投递结果保留在通知列表。' : ' · 与当前待办版本一致。'}</p>` : ''}</section>`;
    content = content.replace('</header>', `</header>${notice}`);
  }
  drawerRoot.innerHTML = `<div class="drawer-scrim" data-action="close-drawer"></div><section class="drawer" role="dialog" aria-modal="true" aria-label="${escape(label)}" tabindex="-1">${content}</section>`;
  document.body.style.overflow = 'hidden';
  drawerRoot.querySelector('.drawer').focus({ preventScroll: true });
}

function detailUrl(kind, id) { return `/api/matters/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`; }

async function showMatter(kind, id, options = {}) {
  const requestSession = session;
  const requestId = ++matterRequest;
  const isCurrent = () => requestSession === session && session?.authenticated && requestId === matterRequest;
  previousFocus = document.activeElement;
  try {
    const detail = await api(detailUrl(kind, id));
    if (!isCurrent()) return false;
    const subject = kind === 'issue' ? await api(detailUrl(detail.kind, detail.subject_id)) : detail;
    if (!isCurrent()) return false;
    selected = { kind, id, detail, subject, subjectKind: kind === 'issue' ? detail.kind : kind, mode: 'detail', ...options };
    renderDrawer();
    return true;
  } catch (error) {
    if (!isCurrent()) return false;
    throw error;
  }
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

function messageSendStatus(action) {
  const proof = action.outcome || {};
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
  const scrmRecorded = proof.synthetic !== true && proof.binding_id && proof.account_id && action.scope && action.action_key && proof.scope === action.scope &&
    proof.action_key === action.action_key && action.payload?.conversation_id && proof.conversation_id === action.payload.conversation_id;
  return `<div class="drawer-status">${badge(label, tone)}<span class="caption muted">${formatTime(action.updated_at)}</span></div>
    <p class="muted">${escape(reason)}</p>${scrmRecorded ? '<p class="caption muted">SCRM 已登记发送指令，登记不等于发出。</p>' : ''}
    <div class="key-value"><span class="caption muted">${targetLabel}</span><p class="source-quote">${escape(target)}</p></div>
    <div class="key-value"><span class="caption muted">拟发文案</span><p class="source-quote">${escape(action.payload?.text || '未提供')}</p></div>${renderNativeCorrectionReceipt(action)}${renderAutomaticFollowupReceipt(action)}`;
}

function renderNativeCorrectionReceipt(action) {
  const proof = action.outcome || {};
  if (action.kind !== 'posting_reminder' || proof.purpose !== 'posting_publication_correction') return '';
  const native = proof.action || {};
  const quote = proof.quote || native.quote || {};
  const route = proof.route || native.route || {};
  const contract = proof.contract || native.contract || {};
  const rows = [['原动作键', action.action_key], ['原生动作键', proof.native_action_key],
    ['组合动作', proof.operation === 'native_mention_and_quote' ? '同条原生 @ 与引用' : proof.operation],
    ['原作者 ID', quote.sender_id], ['原消息 ID', quote.message_id], ['原事件 ID', quote.event_id],
    ['原生 @ 成员', (proof.mention_member_ids || native.mention_member_ids || []).join('、')],
    ['作用域', route.scope], ['接收账号', route.account_id], ['绑定', route.binding_id], ['原群', route.group_id],
    ['受理回执 ID', proof.receipt_id], ['合同来源', contract.source], ['合同版本', contract.version],
    ['来源域', contract.domain === 'synthetic' ? '合成合同' : contract.domain === 'provider_verified' ? '提供方合同' : '待核实']];
  return `<section class="detail-block" aria-label="商品帖原生整改回执"><h3>商品帖原生整改回执</h3>
    <div class="key-value"><span class="caption muted">${action.state === 'submitted' ? '已提交正文' : '固定整改正文'}</span><p class="source-quote">${escape(proof.text || native.text || action.payload?.text || '未提供')}</p></div>
    <div class="key-value"><span class="caption muted">引用原帖</span><p class="source-quote">${escape(quote.text || '未提供')}</p></div>
    <dl class="key-values">${rows.map(([label, value]) => `<div class="key-value"><dt>${label}</dt><dd class="source-quote">${escape(value || '未提供')}</dd></div>`).join('')}</dl>
    <p class="caption muted">本记录保存同一条组合动作的受理依据；已提交仍不代表收件端可见。结果未知时保留原动作，不自动重发。</p></section>`;
}

function renderAutomaticFollowupReceipt(action) {
  const proof = action.outcome || {};
  if (action.payload?.followup !== true || (!action.payload?.automatic_group_followup && proof.purpose !== 'automatic_group_followup')) return '';
  const receipt = proof.receipt || {};
  const labels = { submitted: '已受理', unknown: '结果未知', failed: '已核实未提交', not_submitted: '已核实未提交' };
  const status = labels[receipt.status] || (proof.definitely_not_sent === true ? '已核实未提交' : '结果待核实');
  const raw = receipt.raw_result || {};
  const allowed = ['type', 'client', 'conversation_id', 'decision', 'message_id', 'receipt_id', 'code', 'success'];
  const safe = Object.fromEntries(allowed.filter(field => Object.hasOwn(raw, field) &&
    (typeof raw[field] === 'boolean' || typeof raw[field] === 'number' && Number.isFinite(raw[field]) || typeof raw[field] === 'string' && raw[field].length <= 256)).map(field => [field, raw[field]]));
  return `<section class="detail-block" aria-label="普通跟进回执"><h3>普通跟进回执</h3><dl class="key-values">
    <div class="key-value"><dt>业务用途</dt><dd>普通跟进（独立自动用途）</dd></div>
    <div class="key-value"><dt>原动作键</dt><dd class="source-quote">${escape(action.action_key)}</dd></div>
    <div class="key-value"><dt>同动作关联</dt><dd>${proof.association_verified === true ? '已核对' : '待核实'}</dd></div>
    <div class="key-value"><dt>通道受理结果</dt><dd>${escape(status)}</dd></div>
    ${typeof receipt.result_at === 'number' ? `<div class="key-value"><dt>回执记录时间</dt><dd>${formatTime(receipt.result_at, true)}</dd></div>` : ''}</dl>
    <p class="caption muted">受理回执只记录原动作结果，收件人可见仍未核实。已提交或结果未知时保留原动作继续核对，不自动重发。</p>
    ${Object.keys(safe).length ? `<details><summary>有限通道回执字段</summary><pre>${escape(JSON.stringify(safe, null, 2))}</pre></details>` : ''}</section>`;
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
  const version = copy?.source === 'group_override' ? `分群覆盖 v${copy.group_version}`
    : copy ? `全局默认 v${copy.global_version}` : preview.template_version !== undefined ? `v${preview.template_version}` : '';
  return `<section class="detail-block" aria-labelledby="wecom-reply-preview">
    <div class="card-header"><h2 id="wecom-reply-preview">企微引用回复预览</h2>${badge(preview.reason === 'group_rule_recorded_preview' ? '判定正文留档' : preview.status === 'preview' ? '仅预览，未发送' : '不外发', preview.status === 'preview' ? 'neutral' : 'warning')}</div>
    ${preview.data_domain === 'sample' ? '<p class="caption muted">库存来源：演练样本，不可作为真实可售或下单依据。</p>' : ''}
    <p class="muted">${reason}</p>
    ${quote ? `<div><h3>拟引用的求购原消息</h3>${originalText ? `<p class="source-quote">${escape(originalText)}</p>` : '<p class="muted">详情中未找到此 ID 对应的原文。</p>'}<p class="caption muted source-quote">${messageIdLabel}：${escape(quote.message_id)} · 发送人 ID：${escape(quote.sender_id)} · 会话 ID：${escape(quote.conversation_id ?? preview.route?.group_id)}</p></div>` : ''}
    ${preview.text ? `<div><h3>回复正文${template ? ` · ${template} ${escape(version)}` : ' · 核实提示'}</h3><p class="source-quote">${escape(preview.text)}</p></div>` : ''}
  </section>`;
}

function buyerLink(entity) {
  if ((session?.mode || state?.connection?.mode || state?.mode) === 'simulation') {
    return entity.result_id ? `/results/${encodeURIComponent(entity.result_id)}?viewer_id=${encodeURIComponent(entity.merchant_id || 'M01')}` : '';
  }
  const result = entity.result_id ? state.results?.find(item => item.id === entity.result_id) : null;
  return safeBuyerLink(result?.link, result);
}

function safeBuyerLink(value, proof = {}) {
  if (typeof value !== 'string' || !value || value !== value.trim() || /[\u0000-\u001f\u007f]/.test(value)) return '';
  try {
    const candidate = new URL(value, location.origin);
    if (candidate.username || candidate.password) return '';
    if (candidate.protocol === 'https:' && /^https:\/\//i.test(value)) return value;
    const loopback = ['localhost', '[::1]'].includes(candidate.hostname) || /^127(?:\.\d{1,3}){3}$/.test(candidate.hostname);
    const synthetic = environment().synthetic || proof?.data_source === 'simulation' && typeof proof.dataset_id === 'string' && proof.dataset_id.trim();
    return synthetic && loopback && candidate.protocol === 'http:' &&
      (/^http:\/\//i.test(value) || value.startsWith('/') && !value.startsWith('//')) ? value : '';
  } catch { return ''; }
}

function currentMatchCheck(entity) {
  return entity.match_check?.condition_version === entity.condition_version ? entity.match_check : null;
}

function matchCheckText(check) {
  if (!check) return '当前条件尚无可核验的查询结果。';
  if (!validMatchCheck(check)) return '查询未完成，无法判断是否有符合条件的在架货源。';
  if (check.count === 0) return '暂未找到符合当前条件的在架货源。';
  return `匹配 ${check.count} 条${check.quantity_reliable ? ` / ${check.quantity} 台` : '，库存台数待核实'}。`;
}

function validMatchCheck(check) {
  return check?.status === 'checked' && check.permission_checked === true &&
    ['matched', 'empty'].includes(check.query_receipt?.outcome) && check.query_receipt?.coverage?.complete === true;
}

function renderSourceProof(source, coverage) {
  const domains = {sample: '样本数据', synthetic: '合成数据', provider: '平台数据'};
  const bases = {full_enumeration: '完整枚举', complete_query: '完整查询', all_model_branches: '全部机型分支已覆盖', reference_collection: '完整引用集合'};
  return `<dl class="key-values"><div class="key-value"><dt>来源</dt><dd>${escape(domains[source?.domain] || '来源未核实')} · ${escape(source?.id || '未提供')}</dd></div>
    <div class="key-value"><dt>数据集 / 源版本</dt><dd>${escape(source?.dataset_id || '未提供')} · ${escape(source?.version || '未提供')}</dd></div>
    <div class="key-value"><dt>源观测时间</dt><dd>${source?.observed_at == null ? '源观测时间未提供' : formatTime(source.observed_at, true)}</dd></div>
    <div class="key-value"><dt>覆盖依据</dt><dd>${escape(coverage?.complete === true ? bases[coverage.basis] || '覆盖依据待核实' : '完整覆盖未证实')}</dd></div></dl>`;
}

function renderQueryReceipt(receipt, preferredGroupId = '') {
  if (!receipt) return '';
  const query = receipt.query || {};
  const outcomes = {matched: '已匹配', empty: '完整查询无匹配', unknown: '查询未知'};
  const reasons = {products_missing: '缺少明确商品列表', permission_unverified: '适配器权限未核实', permission_denied: '当前查询无权访问',
    source_unverified: '来源或版本依据缺失', source_conflict: '来源或版本相互冲突', query_scope_conflict: '查询身份或范围冲突',
    coverage_incomplete: '覆盖不足或分页未完成', product_facts_unverified: '商品事实不完整', query_unavailable: '查询依赖暂不可用',
    invalid_snapshot: '查询证据无法核实', branch_unknown: '部分机型查询未完成'};
  return `<section class="detail-block" data-query-outcome="${escape(receipt.outcome)}"><h3>本方归一化查询回执 · ${escape(outcomes[receipt.outcome] || '查询未知')}</h3>
    ${receipt.outcome === 'unknown' ? `<p class="notice warning">${escape(reasons[receipt.reason_code] || '查询证据不足')} · ${escape(receipt.reason_code)}</p>` : ''}
    <dl class="key-values"><div class="key-value"><dt>实际查询主体</dt><dd>${escape(query.viewer_id || '未提供')}</dd></div>
    <div class="key-value"><dt>实际查询范围</dt><dd>${escape(query.group_id ? `限定群：${groupName(query.group_id)} · ${query.group_id}` : '全部授权货源（all_authorized）')} · ${escape(query.seller_id ? `卖家 ${query.seller_id}` : '未限定卖家')}</dd></div>
    <div class="key-value"><dt>优先展示群</dt><dd>${escape(preferredGroupId ? `${groupName(preferredGroupId)} · ${preferredGroupId}` : '未指定')}（仅排序与群小计）</dd></div>
    <div class="key-value"><dt>我方查询时间</dt><dd>${receipt.queried_at == null ? '未提供' : formatTime(receipt.queried_at, true)}</dd></div></dl>
    ${renderSourceProof(receipt.source, receipt.coverage)}<details><summary>本次实际查询条件</summary><pre>${escape(JSON.stringify(query.filters || {}, null, 2))}</pre></details></section>`;
}

function renderReferenceReceipts(subject) {
  const receipts = subject.reference_receipts || [];
  if (!receipts.length) return '';
  return `<section class="detail-block"><h2>原链接核验依据</h2>${receipts.map(receipt => `<div class="detail-block">
    <p class="source-quote">原短链：${escape(receipt.reference)}</p><p>原集合商品：${escape((receipt.product_ids || []).join(' / '))}</p>
    <dl class="key-values"><div class="key-value"><dt>实际查看者 / 卖家</dt><dd>${escape(receipt.viewer_id || '未提供')} / ${escape(receipt.seller_id || '未提供')}</dd></div>
    <div class="key-value"><dt>适用群</dt><dd>${escape(receipt.group_id || '未提供')}</dd></div>
    <div class="key-value"><dt>权限</dt><dd>${receipt.permission_checked === true ? '本次适配器权限校验已通过' : '未核实'}</dd></div>
    <div class="key-value"><dt>我方解析时间</dt><dd>${receipt.resolved_at == null ? '未提供' : formatTime(receipt.resolved_at, true)}</dd></div></dl>
    ${renderSourceProof(receipt.source, receipt.coverage)}</div>`).join('')}</section>`;
}

function renderStockRows(products, subject, linkProducts, quantityReliable = true) {
  return products.map(product => {
    const localSimulation = (session?.mode || state?.connection?.mode || state?.mode) === 'simulation';
    const href = linkProducts ? localSimulation
      ? `/goods/${encodeURIComponent(product.id)}?viewer_id=${encodeURIComponent(subject.merchant_id || 'M01')}`
      : safeBuyerLink(product.goods_url, product) : '';
    const quantity = product.status === 'sold' ? '已售完' : quantityReliable && Number.isInteger(product.quantity) ? `可售 ${product.quantity} 台` : '台数待核实';
    const contents = `<div class="primary-cell"><strong>${escape([product.brand, product.model, product.memory, product.capacity, product.color].filter(Boolean).join(' · '))}</strong><small>${escape(product.id)} · ${escape(merchantName(product.seller_id))} · ${escape(product.condition)}</small></div><span class="caption brand-text">${quantity}</span><strong class="number">¥ ${escape(product.price ?? '—')}</strong>`;
    return href ? `<a class="match-row" href="${escape(href)}" target="_blank" rel="noopener">${contents}${icon('chevron')}</a>` : `<div class="match-row">${contents}</div>`;
  }).join('');
}

function renderDemandMatch(subject) {
  const check = currentMatchCheck(subject);
  const valid = validMatchCheck(check);
  const link = valid ? buyerLink(subject) : '';
  const products = valid ? check.products || [] : [];
  const groupSummary = valid && check.preferred_group_id ? `来源群 ${check.group_count} 条${check.quantity_reliable ? ` / ${check.group_quantity} 台` : ''} · ` : '';
  return `<section class="detail-block"><div class="card-header"><h2>符合条件的当前货源</h2>${link ? `<a href="${escape(link)}" target="_blank" rel="noopener" class="text-button">打开买家结果</a>` : ''}</div>
    <p>${escape(matchCheckText(check))}</p><p class="caption muted">库存来源：${escape(stockSource(check?.data_source ? check : subject))}${valid && check.dataset_id ? ` · ${escape(check.dataset_id)}` : ''}</p>
    ${check ? `<p class="caption muted">${escape(groupSummary)}${valid ? '本次适配器权限校验已通过 · ' : ''}条件 v${escape(check.condition_version)} · ${formatTime(check.checked_at, true)}</p>` : ''}
    ${renderStockRows(products, subject, Boolean(link) && environment().synthetic, Boolean(check?.quantity_reliable))}${valid && products.length < check.count ? `<p class="caption muted">仅展示前 ${products.length} 条库存明细。</p>` : ''}</section>${renderQueryReceipt(check?.query_receipt, check?.preferred_group_id)}`;
}

function renderFollowupStatus(demand) {
  if (demand.group_rule_source || demand.group_rule_routes?.length) return '';
  const policy = state.policies || {};
  const values = policy.values || {};
  const day = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(Number(state.now) * 1000));
  const used = demand.quota?.[day] ?? 0;
  const window = Number.isInteger(values.followup_start_hour) && Number.isInteger(values.followup_end_hour)
    ? `${String(values.followup_start_hour).padStart(2, '0')}:00–${String(values.followup_end_hour).padStart(2, '0')}:00` : '未提供';
  return `<section class="detail-block" aria-label="普通跟进状态"><h2>普通跟进状态</h2>
    ${isNoResponsePaused(demand) ? '<div class="notice warning"><p>无回应次数达到上限，普通跟进已自动暂停。可直接恢复事项，重新判断后续动作。</p></div>' : ''}
    <dl class="key-values"><div class="key-value"><dt>无回应次数 / 上限</dt><dd>${escape(demand.unanswered ?? '未提供')} / ${escape(values.unanswered_limit ?? '未提供')}</dd></div>
    <div class="key-value"><dt>今日已用或占用额度 / 日额度</dt><dd>${escape(used)} / ${escape(values.followup_daily_limit ?? '未提供')} · 北京时间 ${escape(day)}</dd></div>
    <div class="key-value"><dt>当前策略版本</dt><dd>v${escape(policy.version ?? '未提供')}</dd></div>
    <div class="key-value"><dt>聚合间隔</dt><dd>${escape(values.aggregate_seconds ?? '未提供')} 秒</dd></div>
    <div class="key-value"><dt>自动跟进窗口（北京时间）</dt><dd>${escape(window)}</dd></div></dl>
    <p class="caption muted">恢复只解除本事项暂停并重置无回应计数，日额度和上级暂停继续生效，不补发旧动作。已提交与结果未知动作继续核对。</p></section>`;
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
    ['容量任选', options.capacity?.join(' / ')], ['颜色任选', options.color?.join(' / ')],
    ['成色任选', options.condition?.join(' / ')],
    ['不限条件', intent.unrestricted?.map(key => ({ capacity: '容量', color: '颜色', condition: '成色' }[key])).join('、')],
    ['原机', requirements.original == null ? null : requirements.original ? '是' : '否'], ['地区', requirements.location], ['购买渠道', requirements.purchase_channel],
    ['电池下限', requirements.battery_min == null ? null : `${requirements.battery_min}%`], ['电池上限', requirements.battery_max == null ? null : `${requirements.battery_max}%`],
    ['保修期下限', requirements.warranty_days_min == null ? null : `${requirements.warranty_days_min} 天`], ['排除项', requirements.excluded?.join('、')],
    ['偏好', [preferences.price === 'lower' && '价格较低', preferences.battery === 'higher' && '电池较好', preferences.condition === 'newer' && '成色较新'].filter(Boolean).join('、')],
  ].filter(([, value]) => value != null && value !== '');
  return `<section class="detail-block"><h2>系统识别结果</h2>${intent.model_options?.length ? `<p>可接受机型共享总需求数量，不分别累加。</p>${intent.model_options.map(option => `<div class="notice"><p class="source-quote">${escape(option.filters?.brand || '品牌待核')} · ${escape(option.filters?.model || option.model_name)} · 版本 ${escape(option.version || '未指定')} · 目录编号 ${escape(option.catalog_model_id || '未确定')}</p><p class="caption source-quote">原词：${escape(option.model_name)}${option.model_confirmation ? `；核对依据：${escape(option.model_confirmation.reason)}` : ''}</p></div>`).join('')}` : ''}<dl class="key-values">${fields.map(([label, value]) => `<div class="key-value"><dt>${label}</dt><dd class="source-quote">${escape(value)}</dd></div>`).join('')}</dl><p class="caption muted">这是原消息的识别记录，不等同于当前生效条件。未提及或无法确认的条件不作默认补全。</p>${intent.reason ? `<p class="source-quote">${escape(intent.reason)}</p>` : ''}</section>`;
}

function renderSourceRecognition(subject) {
  const sources = subject.source_batches || [];
  const original = sources.map(batch => {
    const intake = batch.purchase_intake;
    const seller = batch.seller_intake;
    const intents = intake?.intents || (intake?.intent ? [intake.intent] : []);
    return `<section class="detail-block"><h2>原始识别 · ${escape(shortId(batch.batch_id))}</h2>${intake ? `${intents.map(renderPurchaseIntakeFields).join('')}${renderPurchaseIntakeEvidence(intake)}` : ''}${seller ? renderSellerIntake(seller) : ''}${!intake && !seller ? `<pre class="source-quote">${escape(JSON.stringify(batch.original_recognition || {}, null, 2))}</pre>` : ''}${seller ? `<h3>当前有效处理</h3><pre class="source-quote">${escape(JSON.stringify(batch.effective_recognition?.intents || [], null, 2))}</pre><p class="caption muted">待核提取保留原记录，不作为已核实库存；同批其他有效业务继续独立处理。</p>` : ''}</section>`;
  }).join('');
  const latest = [...(subject.evidence || [])].reverse().find(item => item.name === 'human_decision');
  return `${original}${latest ? `<section class="detail-block"><h2>最新人工决定</h2><p>${escape(latest.data?.operator || '')} · ${formatTime(latest.created_at)}</p><p class="source-quote">${escape(latest.data?.decision?.reason || '')}</p><p class="caption muted">当前生效条件与原始识别分别保留。</p></section>` : ''}`;
}

const sellerEvidenceReasons = {
  product_link_missing: '缺少原商品链接', source_ambiguous: '原消息关联不唯一', source_unverified: '原消息或链接未核实',
  model_unresolved: '机型未唯一确认', catalog_unavailable: '机型目录未载入', seller_schema_invalid: '卖货字段不完整或格式有误',
  item_evidence_unverified: '逐件商品原话不足或关联不唯一', price_evidence_unverified: '报价与原话不一致或依据不足',
  quantity_evidence_unverified: '数量与原话不一致或依据不足', attribute_evidence_unverified: '属性与原话不一致或依据不足',
  condition_evidence_unverified: '机况原话未核实', recognition_ambiguous: '业务识别不明确',
  seller_original_unverified: '原帖来源或发布身份未核实', multiple_products_need_review: '一帖包含多件商品，须逐件核对平台关联',
};

function renderSellerIntake(intake) {
  const reasons = entries => (entries || []).map(reason => sellerEvidenceReasons[reason] || '提取依据待核对').join('；');
  const attributes = { battery_health: '电池健康', original: '是否原机', location: '所在地', purchase_channel: '购买渠道', warranty_days: '保修天数' };
  const reported = value => value && typeof value === 'object' && Object.hasOwn(value, 'invalid_number') ? `无效数字（${value.invalid_number}）` : value;
  return `<section class="detail-block" data-seller-intake><div class="card-header"><h2>卖货自报提取</h2>${badge(intake.status === 'needs_review' ? '待核对' : '提取依据已核对', intake.status === 'needs_review' ? 'warning' : 'neutral')}</div>
    <p class="caption muted">自报提取不代表已核实库存。实际可售数量、平台价格和订单分别核验。</p>
    ${intake.reasons?.length ? `<p class="source-quote">${escape(reasons(intake.reasons))}</p>` : ''}
    ${(intake.items || []).map((item, index) => {
      const intent = item.raw_intent || {};
      const filters = intent.filters || {};
      const notes = Array.isArray(intent.condition_notes) ? intent.condition_notes : [];
      const fields = [['机型原词', intent.model_name || filters.model], ['版本', intent.version], ['运行内存', intent.memory || filters.memory],
        ['容量', filters.capacity], ['颜色', filters.color], ['成色', filters.condition], ['自报报价', intent.quoted_price], ['自报数量', intent.quantity]];
      return `<article class="detail-block" data-seller-item><h3>商品 ${index + 1} · ${item.status === 'needs_review' ? '待核对' : '提取依据已核对'}</h3>
        <dl class="key-values">${fields.map(([label, value]) => `<div class="key-value"><dt>${label}</dt><dd class="source-quote">${escape(reported(value) ?? '未提取')}</dd></div>`).join('')}</dl>
        <p class="source-quote">逐件原话：${escape(intent.item_text || item.source_text || '未记录')}</p>
        <p class="source-quote">报价依据：${escape(intent.price_evidence || '未提供')} · 数量依据：${escape(intent.quantity_evidence || '未提供')}</p>
        ${notes.length ? `<p class="source-quote">机况原话：${escape(notes.join('；'))}</p>` : ''}
        ${Object.entries(intent.attributes || {}).map(([field, value]) => `<p class="source-quote">${escape(attributes[field] || '自报属性')}：${escape(value === true ? '是' : value === false ? '否' : reported(value))} · 原话 ${escape(intent.attribute_evidence?.[field] || '未提供')}</p>`).join('')}
        <p class="caption source-quote">来源事件：${escape((item.source_message_ids || []).join(' / ') || '未唯一确认')}</p>
        <p class="caption source-quote">原短链：${escape((item.source_links || []).join(' / ') || '未提供')}</p>
        ${item.reasons?.length ? `<p class="source-quote">${escape(reasons(item.reasons))}</p>` : ''}
        ${renderPurchaseIntakeEvidence({ ...intake, intent })}</article>`;
    }).join('')}</section>`;
}

function renderPurchaseIntakeEvidence(intake) {
  const intent = intake.intent || {};
  const confirmation = intent.model_confirmation && typeof intent.model_confirmation === 'object' ? intent.model_confirmation : null;
  const confirmationKind = { typo: '错字纠正', homophone: '谐音核对', mixed_attributes: '属性拆分' }[confirmation?.kind];
  const candidates = Array.isArray(intent.model_candidates) ? intent.model_candidates.filter(item => item && typeof item === 'object') : [];
  const lookups = Array.isArray(intake.lookups) ? intake.lookups : [];
  if (!intake.model && !intake.catalog_sha256 && !intent.catalog_model_id && !confirmation && !candidates.length && !lookups.length) return '';
  return `<section class="detail-block"><h2>机型目录与识别依据</h2>
    ${intent.catalog_model_id ? `<p class="source-quote">标准目录编号：${escape(intent.catalog_model_id)}</p>` : ''}
    ${confirmation ? `<p class="source-quote">原文片段：${escape(confirmation.source_text)}${confirmationKind ? `<br>核对方式：${confirmationKind}` : ''}<br>核对依据：${escape(confirmation.reason)}</p>` : ''}
    ${candidates.length ? `<div><p>目录候选</p><ul>${candidates.map(item => `<li class="source-quote">${escape(item.brand)} · ${escape(item.model)} · ${escape(item.model_id)}</li>`).join('')}</ul></div>` : ''}
    ${lookups.length ? `<div><p>模型查表记录</p><ul>${lookups.map(item => `<li class="source-quote">${escape(item.query)} · ${escape({ exact: '精确', alias: '别名', partial: '部分', fuzzy: '近似', none: '未查到' }[item.match_type] || item.match_type)} · ${escape(item.total)} 个候选${item.truncated ? '（候选未完整返回）' : ''}</li>`).join('')}</ul></div>` : ''}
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
  if (kind === 'publication' && subject.seller_report_anchor === true) { renderSoldAnchorDrawer(subject); return; }
  const [status, tone] = statusOf(subject, kind);
  const kindName = { demand: '求购事项', publication: '货源事项', issue: '人工待办', action: '动作与回执', batch: '识别批次' }[kind] || '业务事项';
  if (kind === 'action') { renderActionDrawer(); return; }
  const historical = kind === 'batch' && Boolean(subject.purchase_intake);
  const canDecide = session.role !== 'reply_admin';
  const filters = subject.filters || {};
  const fields = conditionDetails(filters, subject.quantity);
  const productIds = subject.product_ids || [];
  const products = state.products.filter(product => productIds.includes(product.id));
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">${kindName}${selected.kind === 'issue' ? ` · ${escape(shortId(detail.id))}` : ''}</p><h1>${escape(kind === 'batch' ? '核对消息中的业务条件' : conditionTitle(subject))}</h1><p class="caption muted">${escape(shortId(identifier(subject)))} · ${escape(merchantName(subject.merchant_id))} ${escape(subject.merchant_id || '')} · ${escape(groupName(subject.group_id))}</p></div><button class="text-button" data-action="close-drawer">关闭</button></header>
    <div class="drawer-status">${badge(status, tone)}<span class="caption muted">${historical ? '保留原记录，未纳入求购事项 · ' : `条件 v${subject.condition_version || 1} · `}更新于 ${formatTime(subject.updated_at || subject.created_at)}</span>${canDecide && !historical && !terminal.has(subject.state) ? `<button class="button secondary desktop-only" data-action="matter-pause">${canResumeMatter(subject) ? '恢复事项' : '暂停事项'}</button>` : ''}</div>
    <div class="drawer-content">${subject.blocked_by?.length ? `<div class="notice warning"><p>${escape(controlSummary(subject.blocked_by))}</p><p>事项操作仅改变本事项，不解除上级控制。</p></div>` : ''}${selected.kind === 'issue' && detail.state === 'open' ? `<div class="notice warning"><p>${escape(issueSummary(detail))}</p></div>` : ''}
    ${kind !== 'batch' ? `<section class="detail-block"><div class="card-header"><h2>${kind === 'publication' ? '当前货源条件' : '当前生效条件'}</h2>${canDecide && !terminal.has(subject.state) ? '<button class="text-button desktop-only" data-action="correct">纠正条件</button>' : ''}</div><dl class="key-values">${fields.map(([label, value]) => `<div class="key-value"><dt>${label}</dt><dd>${escape(value ?? '未指定')}</dd></div>`).join('')}</dl><p class="caption muted">明确的条件严格匹配；价格保留来源商品原价。</p></section>` : ''}
    ${kind === 'demand' ? renderDemandMatch(subject) : kind === 'publication' ? `<section class="detail-block"><h2>已关联商品</h2>${renderStockRows(products, subject, true) || `<p class="muted">当前未提供商品明细 · 关联编号：${escape(productIds.join(' / ') || '未关联')}</p>`}</section>${renderReferenceReceipts(subject)}${renderQueryReceipt(subject.query_receipt)}` : ''}
    ${kind === 'demand' ? wecomReplyPreview(subject) : ''}
    ${kind === 'demand' ? renderFollowupStatus(subject) : ''}
    <section class="detail-block"><div class="card-header"><h2>来源与判断依据</h2><button class="text-button" data-action="trace">展开完整链路</button></div>${sourceContent(subject)}<p class="caption muted">${environment().connected ? '原中台识别与人工决定' : '有限场景规则识别'} · 已保留原文</p></section>
    ${renderSourceRecognition(subject)}
    ${kind === 'demand' ? renderDemandReceipts(subject) : ''}</div>
    ${canDecide && kind === 'demand' && !terminal.has(subject.state) ? '<footer class="drawer-footer desktop-only"><span class="caption muted">更多事项操作</span><button class="text-button" data-action="split">拆分事项</button><button class="text-button" data-action="merge">合并事项</button><button class="text-button muted" data-action="complete">结束求购</button></footer>' : ''}
    ${canDecide && !historical && (kind === 'batch' || selected.kind === 'issue' && detail.state === 'open') ? '<button class="button primary desktop-only" data-action="correct">核对并纠正条件</button>' : ''}${canDecide ? '<div class="mobile-only notice"><p>请在电脑端完成纠正、拆分与合并。</p></div>' : ''}`, kindName);
}

function decisionFields(subject, prefix = '', draft = ui.drafts[identifier(subject)] || {}) {
  const filters = subject.filters || {};
  const numeric = [['quantity', '数量'], ['price_min', '单价下限'], ['price_max', '单价上限'], ['battery_min', '电池下限（%）'], ['battery_max', '电池上限（%）'], ['warranty_days_min', '保修期下限（天）']];
  const fields = [['brand', '品牌', 'text'], ['model', '单一机型', 'text'], ['memory', '运行内存', 'text'], ['capacity', '容量', 'text'], ['condition', '成色', 'text'], ['color', '颜色', 'text'], ['location', '地区', 'text'], ['purchase_channel', '购买渠道', 'text'], ...numeric.map(([name, label]) => [name, label, 'number'])];
  return `<div class="field-grid">${fields.map(([name, label, type]) => `<label class="field">${label}<input name="${prefix}${name}" data-draft="${name}" type="${type}" ${name === 'quantity' ? 'min="1" max="1000000" step="1"' : type === 'number' ? `min="0" step="${name === 'warranty_days_min' ? '1' : '0.01'}"` : ''} value="${escape(draft[name] ?? (name === 'quantity' ? subject.quantity : specificationText(filters, name)) ?? '')}"></label>`).join('')}<label class="field">原机<select name="${prefix}original" data-draft="original">${[['', '未指定'], ['true', '是'], ['false', '否']].map(([value, label]) => `<option value="${value}" ${String(draft.original ?? filters.original ?? '') === value ? 'selected' : ''}>${label}</option>`).join('')}</select></label></div><label class="field">可接受机型（每行“品牌 | 完整机型”）<textarea name="${prefix}model_options" data-draft="model_options" rows="3">${escape(draft.model_options ?? filters.model_options?.map(option => `${option.brand} | ${option.model}`).join('\n') ?? '')}</textarea></label><p class="caption muted">单一机型与可接受机型择一填写；多机型共用一份总数量。容量、颜色、成色可用“ / ”分隔任选值，明确不限请填写“不限”。</p><label class="field">排除项（每行一项）<textarea name="${prefix}excluded" data-draft="excluded">${escape(draft.excluded ?? filters.excluded?.join('\n') ?? '')}</textarea></label><p class="caption muted">库存缺少所需属性或排除项证据时，查询保留为待核实。</p>`;
}

function renderCorrection() {
  const { subject, subjectKind: kind, detail } = selected;
  const reason = ui.drafts[identifier(subject)]?.reason || '';
  if (kind === 'publication' && !state.products.some(product => product.seller_id === subject.merchant_id)) {
    drawerFrame(`<header class="drawer-header"><h1>暂时无法纠正商品关联</h1><button class="text-button" data-action="drawer-back">返回详情</button></header><div class="notice warning"><p>当前中台未提供可选择的卖家商品明细。保留原关联 ${escape((subject.product_ids || []).join(' / ') || '未提供')}，取得有权商品后再提交决定。</p></div>${sourceContent(subject)}`, '商品关联待核对');
    return;
  }
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">${selected.kind === 'issue' ? `待办 ${escape(shortId(detail.id))}` : '人工纠正'} · 条件确认</p><h1>确认后，让事项继续</h1></div><button class="text-button" data-action="close-drawer">关闭</button></header><div class="drawer-status">${badge('当前事项待人工确认', 'warning')}<span class="caption muted">${escape(shortId(identifier(subject)))} · 条件 v${subject.condition_version || 1}</span></div>
    <section class="detail-block warning"><h2>买家 / 卖家原文</h2>${sourceContent(subject)}<p class="muted">${subject.human_paused || subject.effective_paused ? '当前事项暂停自动动作，其他获准事项继续。' : '提交前请核对当前条件；保存后按最新状态重新判断。'}</p></section>
    <form id="correction-form" class="drawer-form" data-form="correction"><h2>核对并纠正业务条件</h2>${decisionFields(subject)}${kind === 'batch' ? '<label class="field">业务类型<select name="intent"><option value="buy">求购</option><option value="sell">货源描述加商品链接</option></select></label>' : ''}${kind === 'publication' ? `<label class="field">关联商品（按当前卖家货盘选择）<select name="product_id" required>${state.products.filter(product => product.seller_id === subject.merchant_id).map(product => `<option value="${escape(product.id)}" ${(subject.product_ids || []).includes(product.id) ? 'selected' : ''}>${escape(product.id)} · ${escape(product.model)} · ${escape(product.capacity)}</option>`).join('')}</select></label><p class="caption muted">引用原文已有的商品链接与消息，不创建新的链接证据。</p>` : ''}<label class="field">决定原因（必填）<textarea name="reason" required maxlength="1000" data-draft="reason" placeholder="填写核对依据和判断原因">${escape(reason)}</textarea></label><div class="detail-block brand"><h3>确认后将发生什么</h3><p class="muted">保存条件与决定，记录处理人和原因。按最新条件、库存、权限和策略重新判断尚未提交动作。</p></div><p class="form-error" role="alert" hidden></p><footer class="drawer-footer"><button type="button" class="button secondary" data-action="drawer-back">暂不处理</button><span></span><button type="submit" class="button primary">确认决定并续办</button></footer><p class="caption muted">提交前再次校验事项版本；如已变化，本次决定不提交并保留原因草稿。</p></form>`, '人工纠正');
}

function formConditions(data, existing = {}) {
  const filters = { ...existing };
  const options = { ...existing.options };
  const unrestricted = new Set(existing.unrestricted || []);
  for (const key of ['brand', 'model', 'memory', 'capacity', 'condition', 'color', 'price_min', 'price_max', 'battery_min', 'battery_max', 'warranty_days_min', 'location', 'purchase_channel']) {
    if (data[key] == null) continue;
    const value = String(data[key]).trim();
    delete filters[key];
    if (['capacity', 'color', 'condition'].includes(key)) {
      delete options[key];
      unrestricted.delete(key);
      if (value === '不限') unrestricted.add(key);
      else if (value) {
        const choices = [...new Set(value.split(/\s*(?:\/|或|、|，|,)\s*/).filter(Boolean))];
        if (choices.length > 1) options[key] = choices;
        else filters[key] = choices[0];
      }
    } else if (value) filters[key] = ['price_min', 'price_max', 'battery_min', 'battery_max', 'warranty_days_min'].includes(key) ? Number(value) : value;
  }
  if (Object.keys(options).length) filters.options = options;
  else delete filters.options;
  if (unrestricted.size) filters.unrestricted = [...unrestricted];
  else delete filters.unrestricted;
  if (data.model_options != null) {
    delete filters.model_options;
    const rows = String(data.model_options).split(/\r?\n/).map(value => value.trim()).filter(Boolean);
    if (rows.length) {
      if (filters.brand || filters.model) throw new Error('单一机型与可接受机型请选择一种');
      const choices = rows.map(row => row.split('|').map(value => value.trim()));
      if (choices.length < 2 || choices.length > 10 || choices.some(pair => pair.length !== 2 || pair.some(value => !value))) throw new Error('可接受机型须填写2至10行品牌与完整机型');
      filters.model_options = choices.map(([brand, model]) => ({brand, model}));
    }
  } else if ((data.brand || data.model) && !existing.model_options?.length) delete filters.model_options;
  if (data.original != null) {
    if (data.original === '') delete filters.original;
    else filters.original = data.original === 'true';
  }
  if (data.excluded != null) {
    const values = String(data.excluded).split(/\r?\n|、|，|,/).map(value => value.trim()).filter(Boolean);
    if (values.length) filters.excluded = [...new Set(values)];
    else delete filters.excluded;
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

function membershipStateLabel(value) { return { joined: '已加入', left: '已离开' }[value] || '状态未核实'; }

function membershipResultLabel(value) {
  return { queued: '等待同步提交', executing: '同步提交中', submitted: '已提交，效果待核实',
    unknown: '同步结果待核实', blocked: '同步已阻塞', confirmed: '同动作效果已核实',
    cancelled: '同步已取消', failed: '同步失败' }[value] || '同步结果待核实';
}

function membershipReason(value) {
  const reasons = { membership_effect_verified: '已核实本动作的会员同步效果', membership_not_executed: '已核实本动作未执行',
    membership_effect_unknown: '同步效果仍待核实', membership_receipt_unverified: '回执或同动作关联尚未核实',
    membership_authority_changed: '当前权威状态或权限已变化，原回执不作为效果核实依据',
    membership_changed_before_execution: '提交前状态或权限已变化，原动作未提交',
    membership_preflight_unverified: '提交前的当前状态或权限未核实', membership_submitted: '已提交，尚未核实同步效果' };
  return `${reasons[value] || '按保留的原因继续核对'}${value ? ` · ${value}` : ''}`;
}

function membershipRetryAllowed(action) {
  const proof = action.outcome || {};
  return action.state === 'blocked' && proof.definitely_not_executed === true && proof.same_key_retry_allowed === true &&
    proof.association_verified === true && proof.proof_basis === 'same_action_inspection';
}

function renderMembershipFields(fields) {
  return `<dl class="key-values">${fields.map(([label, value]) => `<div class="key-value"><dt>${escape(label)}</dt><dd class="source-quote">${escape(value ?? '未提供')}</dd></div>`).join('')}</dl>`;
}

function renderMembershipAuthority(evidence = {}) {
  const target = evidence.target || {};
  const source = evidence.source || {};
  return renderMembershipFields([['范围', target.scope], ['账号', target.account_id], ['绑定', target.binding_id],
    ['群', target.group_id], ['稳定发送人', target.sender_id], ['稳定商户', target.merchant_id],
    ['权威会员状态', membershipStateLabel(evidence.state)], ['来源', source.id],
    ['来源类型', { synthetic: '合成来源', provider: '提供方来源' }[source.domain] || '来源未核实'],
    ['来源数据集', source.dataset_id], ['不透明来源版本', source.version],
    ['源观测时间', source.observed_at == null ? '未提供' : formatTime(source.observed_at, true)],
    ['源变更', evidence.source_change?.id], ['源变更修订', evidence.source_change?.revision],
    ['当前来源判断', evidence.current === true ? '源观测时声明当前有效' : '源观测时的当前性未核实'],
    ['权限核对', evidence.permission_checked === true ? '已核对' : '未核实'],
    ['同步权限', evidence.sync_allowed === true ? '本次允许同步' : '不允许或未核实']]);
}

function renderMembershipActionDrawer(action) {
  const proof = action.outcome || {};
  const entries = action.evidence || [];
  const preflight = entries.filter(item => item.name === 'membership_preflight').at(-1)?.data;
  const receipts = entries.filter(item => item.name === 'membership_receipt');
  const inspectAllowed = ['submitted', 'unknown', 'blocked'].includes(action.state) && Number.isInteger(action._version);
  const retryAllowed = membershipRetryAllowed(action);
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">动作与回执</p><h1>会员状态同步</h1><p class="caption source-quote">${escape(action.action_key)} · 当前动作 v${escape(action._version ?? '未提供')}</p></div><button class="text-button" data-action="close-drawer">关闭</button></header>
    <section class="detail-block"><h2>原权威状态判断</h2>${renderMembershipAuthority(action.payload.membership_evidence)}<p class="caption muted">以下为原判断与提交前复核时保留的来源快照，查看或刷新不重新读取权威来源。</p><p class="caption muted">${action.payload.remove_group_display_only === true ? '仅移除本群展示；加入或离开均不改变商品库存、售出状态或商户权限。' : '群展示变更范围未核实。'}</p></section>
    <section class="detail-block"><h2>提交前复核</h2>${preflight?.state === 'verified' ? renderMembershipAuthority(preflight.evidence) : `<p>${escape(preflight ? membershipReason(preflight.reason) : '尚无提交前复核记录')}</p>`}</section>
    <section class="detail-block warning"><h2>同动作核实结果</h2>${badge(membershipResultLabel(action.state), action.state === 'confirmed' ? 'success' : 'warning')}
      ${renderMembershipFields([['最近阶段', proof.phase === 'inspect' ? '同动作只读核对' : proof.phase === 'execute' ? '执行提交' : '尚未提交'],
        ['关联校验', proof.association_verified === true ? '本动作与目标关联已核实' : '关联未核实'],
        ['原因', membershipReason(proof.reason)], ['更新时间', formatTime(action.updated_at, true)]])}
      <p class="caption muted">来源状态判断、执行提交与同动作效果核实分别记录。受理、超时或未知结果不证明未执行。</p></section>
    <section class="detail-block"><h2>回执历史 · ${receipts.length} 条</h2>${receipts.length ? receipts.map(item => {
      const entry = item.data || {};
      const receipt = entry.receipt || {};
      const judgment = entry.judgment || {};
      return `<article class="detail-block"><h3>${entry.phase === 'inspect' ? '同动作只读核对' : '执行提交'} · 尝试 ${escape(entry.attempt ?? '未提供')}</h3>
        ${renderMembershipFields([['回执编号', receipt.receipt_id], ['原回执状态', receipt.state], ['动作键', receipt.action_key],
          ['判定结果', membershipResultLabel(judgment.state)], ['原因', membershipReason(judgment.reason)],
          ['关联校验', judgment.association_verified === true ? '本动作与目标关联已核实' : '关联未核实'],
          ['记录时间', formatTime(item.created_at, true)]])}<details><summary>安全原回执</summary><pre>${escape(JSON.stringify(receipt, null, 2))}</pre></details></article>`;
    }).join('') : '<p class="muted">尚无执行或核对回执。</p>'}</section>
    <div class="notice"><p>核对仅查询这个动作的执行效果，不重新提交同步。合成来源与合成回执不表示正式提供方已验收。</p></div>
    ${session.role === 'reply_admin' ? '' : `<div class="actions desktop-only"><button class="button primary" data-action="inspect-action" ${inspectAllowed ? '' : 'disabled'}>核对同一会员同步动作</button>${retryAllowed ? '<button class="button secondary" data-action="retry-action">确认未执行，使用原动作键重新办理</button>' : '<button class="button secondary" disabled>尚不满足同键重试条件</button>'}</div>`}
    <details class="technical-details"><summary>展开技术详情</summary><pre>${escape(JSON.stringify(action, null, 2))}</pre></details>`, '会员状态同步与回执');
}

function askGuardedInspection() {
  const reviewed = selected;
  const action = reviewed.subject;
  if (!['submitted', 'unknown', 'blocked'].includes(action.state) || !Number.isInteger(action._version)) throw new Error('当前动作不满足核对条件，请刷新后再核对');
  const actionLabel = isSoldAction(action) ? '卖家报售' : '会员同步';
  const draftKey = isSoldAction(action) ? 'soldInspectionReason' : 'membershipInspectionReason';
  const requestSession = session;
  const isCurrent = () => requestSession === session && session?.authenticated && selected === reviewed;
  const draft = (ui.drafts[action.action_key] ||= {});
  openModal({ title: `核对同一${actionLabel}动作`, subtitle: `${action.action_key} · 当前动作 v${action._version}`,
    body: `<p class="muted">只读核对原动作的执行效果，不重新提交${actionLabel}。结果不明时继续保持待核实。</p><label class="field">核对原因（必填）<textarea name="reason" required>${escape(draft[draftKey] || '')}</textarea></label>`,
    onSubmit: async data => {
      const reason = String(data.reason || '').trim();
      if (!reason) throw new Error('请填写核对原因');
      if (!isCurrent()) throw new Error('当前动作已变化，请重新打开并核对');
      draft[draftKey] = reason;
      try {
        await api(`${detailUrl('action', action.action_key)}/inspect`, { method: 'POST', body: { expected_version: action._version, reason } });
      } catch (error) {
        if (!isCurrent()) return;
        if (error.status !== 409) throw error;
        closeModal();
        await refresh();
        if (isCurrent() && await showMatter(reviewed.kind, reviewed.id)) toast('动作版本已变化，请核对最新状态后重新提交；原因草稿已保留');
        return;
      }
      if (!isCurrent()) return;
      delete draft[draftKey];
      closeModal();
      await refresh();
      if (isCurrent() && await showMatter(reviewed.kind, reviewed.id)) toast(`同一${actionLabel}动作已核对，请以当前结果为准`);
    } });
}

function soldResultLabel(value) {
  return { queued: '等待报售提交', executing: '报售提交中', submitted: '已提交，效果待核实',
    unknown: '报售结果待核实', blocked: '报售已阻塞', confirmed: '同动作效果已核实',
    cancelled: '报售已取消', failed: '报售失败', partial: '部分效果待核实', conflict: '报售结果存在冲突' }[value] || '报售结果待核实';
}

function soldReason(value) {
  const reasons = { sold_effect_verified: '已核实本动作的卖家报售效果', sold_not_executed: '已核实本动作未执行',
    sold_effect_unknown: '报售效果仍待核实', sold_receipt_unverified: '回执或同动作关联尚未核实',
    sold_authority_changed: '当前原帖、身份或权限已变化，原回执不作为效果核实依据',
    sold_partial_requires_review: '提供方报告部分效果，保留原范围等待核实', sold_conflict_requires_review: '提供方报告冲突，保留原范围等待核实',
    sold_changed_before_execution: '提交前来源、库存或权限已变化，原动作未提交',
    sold_preflight_unverified: '提交前的来源、库存或权限未核实', sold_submitted: '已提交，尚未核实报售效果' };
  return `${reasons[value] || '按保留的原因继续核对'}${value ? ` · ${value}` : ''}`;
}

function soldRetryAllowed(action) {
  const proof = action.outcome || {};
  return action.state === 'blocked' && proof.phase === 'inspect' && proof.definitely_not_executed === true &&
    proof.same_key_retry_allowed === true && proof.association_verified === true && proof.proof_basis === 'same_action_inspection';
}

function renderSoldFields(fields) {
  return `<dl class="key-values">${fields.map(([label, value]) => `<div class="key-value"><dt>${escape(label)}</dt><dd class="source-quote">${escape(value ?? '未提供')}</dd></div>`).join('')}</dl>`;
}

function renderSoldVersions(versions) {
  if (!versions || typeof versions !== 'object' || Array.isArray(versions)) return '<p class="muted">预期库存版本未提供。</p>';
  const fields = Object.entries(versions).filter(([, value]) => ['string', 'number'].includes(typeof value));
  return fields.length ? renderSoldFields(fields) : '<p class="muted">预期库存版本未提供。</p>';
}

function renderSoldInventory(inventory = {}) {
  const products = Array.isArray(inventory.products) ? inventory.products.filter(item => item && typeof item === 'object') : [];
  return `${renderSoldFields([['库存数量依据', inventory.quantity_reliable === true ? '台数已核实' : '台数未核实'],
    ['库存权限核对', inventory.permission_checked === true ? '已核对' : '未核实']])}
    ${products.map(product => `<article class="detail-block">${renderSoldFields([['精确商品', product.id], ['共享库存', product.stock_id],
      ['库存卖家', product.seller_id], ['库存群', product.group_id], ['复核时可售', inventory.quantity_reliable === true && Number.isInteger(product.quantity) ? `${product.quantity} 台` : '台数未核实'],
      ['库存状态', product.status], ['库存版本', product.version]])}</article>`).join('') || '<p class="muted">尚无可核对的库存快照。</p>'}
    ${renderQueryReceipt(inventory.query_receipt)}`;
}

function safeSoldReceipt(receipt) {
  if (!receipt || typeof receipt !== 'object' || Array.isArray(receipt)) return {};
  const safe = Object.fromEntries(['state', 'reason', 'action_key', 'operation', 'scope', 'publication_id', 'merchant_id', 'group_id',
    'sale_quantity', 'all_sold', 'source', 'attempt', 'receipt_id', 'permission_checked', 'effect_verified',
    'definitely_not_executed', 'same_key_retry_allowed', 'proof_basis'].filter(key =>
    ['string', 'number', 'boolean'].includes(typeof receipt[key]) || receipt[key] === null).map(key => [key, receipt[key]]));
  if (Array.isArray(receipt.product_ids)) safe.product_ids = receipt.product_ids.filter(value => typeof value === 'string');
  if (receipt.expected_versions && typeof receipt.expected_versions === 'object' && !Array.isArray(receipt.expected_versions)) {
    safe.expected_versions = Object.fromEntries(Object.entries(receipt.expected_versions).filter(([, value]) => ['string', 'number'].includes(typeof value)));
  }
  if (receipt.source && typeof receipt.source === 'object' && !Array.isArray(receipt.source)) {
    safe.source = Object.fromEntries(['id', 'domain', 'dataset_id', 'version', 'observed_at'].filter(key =>
      ['string', 'number'].includes(typeof receipt.source[key])).map(key => [key, receipt.source[key]]));
  }
  return safe;
}

function renderSoldActionDrawer(action) {
  const payload = action.payload || {};
  const source = payload.sale_evidence || {};
  const permission = source.sale_permission || {};
  const route = source.original_route || {};
  const proof = action.outcome || {};
  const entries = Array.isArray(action.evidence) ? action.evidence : [];
  const preflight = entries.filter(item => item.name === 'sold_preflight').at(-1)?.data;
  const receipts = entries.filter(item => item.name === 'sold_receipt');
  const inspectAllowed = ['submitted', 'unknown', 'blocked'].includes(action.state) && Number.isInteger(action._version);
  const retryAllowed = soldRetryAllowed(action);
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">动作与回执</p><h1>卖家报售</h1><p class="caption source-quote">${escape(action.action_key)} · 当前动作 v${escape(action._version ?? '未提供')}</p></div><button class="text-button" data-action="close-drawer">关闭</button></header>
    <section class="detail-block"><h2>卖家原话报售</h2><p>source=${escape(payload.source || '未提供')} · platform_order=false · 卖家报售记录不作为平台订单成交证明。</p>
      ${renderSoldFields([['卖家', payload.merchant_id], ['本群', payload.group_id], ['范围', payload.scope],
        ['精确商品', (payload.product_ids || []).join(' / ')], ['报售数量', Number.isInteger(payload.sale_quantity) ? `${payload.sale_quantity} 台` : '未指定'],
        ['报售范围', payload.all_sold === true ? '全部报售' : payload.all_sold === false ? '部分报售' : '未核实'],
        ['报售事件', (payload.event_ids || []).join(' / ')], ['报售批次', payload.batch_id]])}</section>
    <section class="detail-block"><h2>原帖关联</h2>${renderSoldFields([['本地报售关联', payload.publication_id], ['原帖事件', source.original_event_id],
      ['原消息', source.original_message_id], ['原帖批次', source.original_batch_id], ['原短链', source.short_link],
      ['关联版本', source.association_revision], ['原帖范围', route.scope], ['原帖账号', route.account_id],
      ['原帖绑定', route.binding_id], ['原帖群', route.group_id]])}<p class="caption muted">关联锚点保留原帖，不创建平台商品或订单。</p></section>
    <section class="detail-block"><h2>预期库存版本</h2>${renderSoldVersions(payload.expected_versions)}</section>
    <section class="detail-block"><h2>原报售写权限依据</h2>${renderSoldFields([
      ['写权限', permission.allowed === true && permission.current === true && permission.operation === 'mark_sold' ? '写权限已核实' : '写权限未核实'],
      ['写操作', permission.operation], ['权限范围', permission.scope], ['授权卖家', permission.seller_id],
      ['授权群', permission.group_id], ['授权商品', (permission.product_ids || []).join(' / ')]])}
      <p class="caption muted">此处保留当次明确写授权；读取库存的权限不能代替报售写权限。</p></section>
    <section class="detail-block"><h2>原库存核对快照</h2>${renderSoldInventory(source.inventory)}<p class="caption muted">显示当次读取的库存依据；查看或刷新不重新读取平台库存，不从待核报售推算当前剩余量。</p></section>
    <section class="detail-block"><h2>提交前复核</h2>${preflight?.state === 'verified' ? renderSoldInventory(preflight.evidence) : `<p>${escape(preflight ? soldReason(preflight.reason) : '尚无提交前复核记录')}</p>`}</section>
    <section class="detail-block warning"><h2>同动作核实结果</h2>${badge(soldResultLabel(action.state), action.state === 'confirmed' ? 'success' : 'warning')}
      ${renderSoldFields([['最近阶段', proof.phase === 'inspect' ? '同动作只读核对' : proof.phase === 'execute' ? '执行提交' : '尚未提交'],
        ['关联校验', proof.association_verified === true ? '本动作与目标关联已核实' : '关联未核实'],
        ['原因', soldReason(proof.reason)], ['更新时间', formatTime(action.updated_at, true)]])}
      <p class="caption muted">已提交、超时与未知结果均不证明未执行；核对只读取原动作，不重复提交报售。</p></section>
    <section class="detail-block"><h2>回执历史 · ${receipts.length} 条</h2>${receipts.length ? receipts.map(item => {
      const entry = item.data || {};
      const receipt = safeSoldReceipt(entry.receipt);
      const judgment = entry.judgment || {};
      return `<article class="detail-block"><h3>${entry.phase === 'inspect' ? '同动作只读核对' : '执行提交'} · 尝试 ${escape(entry.attempt ?? '未提供')}</h3>
        ${renderSoldFields([['回执编号', receipt.receipt_id], ['原回执状态', receipt.state], ['动作键', receipt.action_key],
          ['判定结果', soldResultLabel(judgment.state)], ['原因', soldReason(judgment.reason)],
          ['关联校验', judgment.association_verified === true ? '本动作与目标关联已核实' : '关联未核实'],
          ['记录时间', formatTime(item.created_at, true)]])}<details><summary>安全原回执</summary><pre>${escape(JSON.stringify(receipt, null, 2))}</pre></details></article>`;
    }).join('') : '<p class="muted">尚无执行或核对回执。</p>'}</section>
    <div class="notice"><p>每次执行与核对分别留存，后续核实不覆盖最初回执。合成库存与回执不表示正式提供方已验收。</p></div>
    ${session.role === 'reply_admin' ? '' : `<div class="actions desktop-only"><button class="button primary" data-action="inspect-action" ${inspectAllowed ? '' : 'disabled'}>核对同一卖家报售动作</button>${retryAllowed ? '<button class="button secondary" data-action="retry-action">确认未执行，使用原动作键重新办理</button>' : '<button class="button secondary" disabled>尚不满足同键重试条件</button>'}</div>`}`, '卖家报售与回执');
}

function renderSoldAnchorDrawer(anchor) {
  const route = anchor.original_route || {};
  const actions = linkedActions(anchor).filter(isSoldAction);
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">本地原帖关联</p><h1>卖家报售关联</h1><p class="caption source-quote">${escape(anchor.id)}</p></div><button class="text-button" data-action="close-drawer">关闭</button></header>
    <section class="detail-block"><p>source=${escape(anchor.source || '未提供')} · platform_order=false · 本地关联保留卖家原帖，不创建平台商品或订单。</p>
      ${renderSoldFields([['卖家', anchor.merchant_id], ['本群', anchor.group_id], ['精确商品', (anchor.product_ids || []).join(' / ')],
        ['原帖事件', (anchor.source_message_ids || []).join(' / ')], ['原消息', (anchor.source_native_message_ids || []).join(' / ')],
        ['原帖批次', anchor.batch_id], ['原短链', (anchor.source_links || []).join(' / ')], ['原帖关联版本', anchor.association_version],
        ['原帖范围', route.scope], ['原帖账号', route.account_id], ['原帖绑定', route.binding_id], ['原帖群', route.group_id]])}</section>
    <section class="detail-block"><h2>原帖与来源</h2>${sourceContent(anchor)}</section>
    <section class="detail-block"><h2>卖家报售动作与回执</h2>${actions.length ? actions.map(action => `<article class="detail-block">
      ${badge(soldResultLabel(action.state), action.state === 'confirmed' ? 'success' : 'warning')}
      <p class="caption source-quote">${escape(action.action_key)} · ${formatTime(action.updated_at, true)}</p>
      <button class="text-button" data-action="matter" data-kind="action" data-id="${escape(action.action_key)}">查看报售来源与同动作回执</button></article>`).join('') : '<p class="muted">当前快照未提供关联报售动作，请刷新后核对。</p>'}</section>
    <div class="notice"><p>此关联仅供回看原帖及报售结果。执行核对和受控续办请打开原报售动作。</p></div>`, '卖家报售关联');
}

function renderActionDrawer() {
  const ledger = environment().synthetic ? '合成账本' : '执行账本';
  const action = selected.subject;
  if (isMembershipAction(action)) { renderMembershipActionDrawer(action); return; }
  if (isSoldAction(action)) { renderSoldActionDrawer(action); return; }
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
  const check = currentMatchCheck(entity);
  const queryHistory = linkedEvidence.filter(item => item.data?.query_receipt || item.data?.reference_receipts?.length);
  const queryHistoryHtml = queryHistory.length ? `<details class="technical-details"><summary>历史查询依据 · ${queryHistory.length} 条</summary>${queryHistory.map(item => `<p>${item.data.condition_version !== undefined ? '条件' : '关联'} v${escape(item.data.condition_version ?? item.data.association_version)}</p>${item.data.query_receipt ? renderQueryReceipt(item.data.query_receipt) : renderReferenceReceipts(item.data)}`).join('')}</details>` : '';
  const stages = [
    ['01  原始消息', events.length ? events.map(event => `${event.event_id} · ${event.content?.text || event.text || '附件消息'}`).join('\n') : '当前动作的原文请沿关联事项查看。'],
    [environment().connected ? '02  中台业务识别' : '02  有限场景识别', `${(entity.source_batches || []).length} 个来源批次；${environment().connected ? '沿原中台识别、人工判断与来源记录核对。' : '识别范围仅限本地演练规则。'}`],
    ['03  持续事项版本', `${identifier(entity)} · 条件 v${entity.condition_version || 1} · 当前数据版本 ${entity._version ?? entity.updated_at}`],
    ['04  匹配与权限校验', selected.subjectKind === 'demand' ? matchCheckText(currentMatchCheck(entity)) : '权限与库存由服务端校验。'],
    ['05  动作提交', relevantActions.length ? relevantActions.map(action => `${action.action_key} · ${statusOf(action, 'action')[0]}`).join('\n') : '当前没有关联的已提交动作。'],
    ['06  结果核对', relevantActions.some(action => action.state === 'unknown') ? '仍有结果待核实。未证明未执行前，不自动重试。' : `${environment().synthetic ? '合成账本' : '执行账本'}状态与业务结束分别记录，接收方可见与交易完成须另行核实。`],
  ];
  drawerFrame(`<header class="drawer-header"><div class="drawer-heading"><p class="eyebrow">运行链路</p><h1>为什么得到这个结果</h1><p class="caption muted">${escape(shortId(identifier(entity)))}</p></div><button class="text-button" data-action="close-drawer">关闭</button></header>${stages.map(([title, body]) => `<section class="trace-step"><h3>${title}</h3><p class="source-quote">${escape(body)}</p></section>`).join('')}${renderQueryReceipt(check?.query_receipt || entity.query_receipt, check?.preferred_group_id)}${renderReferenceReceipts(entity)}${renderSourceRecognition(entity)}${queryHistoryHtml}<details class="technical-details"><summary>展开技术详情 · ${linkedEvidence.length} 条业务依据</summary><pre>${escape(JSON.stringify({ source_batches: entity.source_batches, query_receipt: check?.query_receipt || entity.query_receipt, reference_receipts: entity.reference_receipts, model_queries: check?.model_queries, evidence: linkedEvidence, actions: relevantActions }, null, 2))}</pre></details>${actionToInspect ? `<footer class="drawer-footer desktop-only"><span></span><button class="button primary" data-action="matter" data-kind="action" data-id="${escape(actionToInspect.action_key)}">去核实结果</button></footer>` : ''}`, '完整运行链路');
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
  const draft = operation.draft || {};
  const partDraft = index => Object.fromEntries(Object.entries(draft).filter(([key]) => key.startsWith(`part${index}_`)).map(([key, value]) => [key.slice(6), value]));
  const candidates = state.demands.filter(item => item.id !== subject.id && item.merchant_id === subject.merchant_id && item.group_id === subject.group_id && !terminal.has(item.state));
  const source = `<section class="card stack"><div class="card-header"><h2>原事项 ${escape(shortId(subject.id))} · 条件 v${subject.condition_version}</h2>${badge('当前版本已载入')}</div><p class="caption muted">${escape(merchantName(subject.merchant_id))} ${escape(subject.merchant_id)} · ${escape(groupName(subject.group_id))}</p>${sourceContent(subject)}<p class="caption muted">当前剩余数量 ${subject.quantity == null ? '未指定' : `${subject.quantity - (subject.completed_quantity || 0)} 台`}，全部原文与数量关系保留。</p></section>`;
  return `${heading(isSplit ? '将复合求购拆成明确事项' : '合并重复事项，保留每一条来源', isSplit ? '拆分前核对原文、数量和条件；历史记录保留关联。' : '先核对主体、条件与数量关系；数量依据需明确。', '<button class="button secondary" data-action="cancel-operation">返回事项</button>')}
    <form data-form="operation" class="operation-layout">${source}${isSplit ? `<div class="split-grid">${operation.parts.map((part, index) => `<section class="card"><h2>子事项 ${index === 0 ? 'A' : 'B'}</h2>${decisionFields({ id: `${subject.id}-part-${index}`, filters: part.filters, quantity: part.quantity }, `part${index}_`, partDraft(index))}<p class="caption muted">各子事项数量合计必须等于原事项剩余数量。</p></section>`).join('')}</div>` : `<section class="card stack"><h2>选择同一买家的相关事项</h2><div class="merge-candidate">${badge('主事项')}<div class="primary-cell"><strong>${escape(conditionTitle(subject))}</strong><small>${escape(shortId(subject.id))} · 条件 v${subject.condition_version}</small></div><span>需求 ${subject.quantity ?? '未指定'} 台</span></div>${candidates.map(item => `<label class="merge-candidate"><input type="checkbox" name="demand_ids" value="${escape(item.id)}" ${operation.selectedIds.includes(item.id) ? 'checked' : ''}><div class="primary-cell"><strong>${escape(conditionTitle(item))}</strong><small>${escape(shortId(item.id))} · 条件 v${item.condition_version} · ${escape(conditionSummary(item))}</small></div><span>剩余 ${item.quantity == null ? '未指定' : item.quantity - (item.completed_quantity || 0)} 台</span></label>`).join('') || '<p class="muted">没有可合并的同买家事项。请返回并核对来源。</p>'}</section><section class="card stack warning"><h2>确认最终条件与数量关系</h2><p>同一需求的重复表达不累加数量。请核对原文，在下方填写合并后的总需求数量。</p><p class="caption muted">不同买家、已结束、在途或结果未核实的事项不能合并。最终数量不能超过来源的剩余数量合计；全部来源与数量解释保留。</p>${decisionFields(subject, '', draft)}<label class="choice"><input type="checkbox" name="quantity_confirmed" required ${draft.quantity_confirmed ? 'checked' : ''}>我已核对原文，确认最终条件和总需求数量</label></section>`}
    <section class="card stack"><label class="field">${isSplit ? '拆分' : '合并'}原因（必填）<textarea name="reason" required maxlength="1000" placeholder="填写原文依据和数量解释">${escape(operation.reason)}</textarea></label><p class="caption muted">确认后重新判断未提交的匹配和跟进；已提交与未知动作保留，全部来源与决定记录留存。</p></section><p class="form-error" role="alert" hidden></p><footer class="operation-footer"><span class="caption muted">提交前再次核验原事项与关联事项版本</span><button type="button" class="button secondary" data-action="cancel-operation">取消</button><button type="submit" class="button primary">${isSplit ? '预览并确认拆分' : '预览并确认合并'}</button></footer></form>`;
}

async function submitOperation(form) {
  const operation = ui.operation;
  const values = new FormData(form);
  const data = Object.fromEntries(values);
  operation.draft = data;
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

const controlScopeNames = { global: '全局', account: '账号', group: '群', item: '事项', policy: '策略' };

function controlSummary(blockers) {
  return blockers.map(control => `${controlScopeNames[control.scope_type] || '控制'} · ${control.reason || '已暂停'}${control._version ? `（v${control._version}）` : ''}`).join('；');
}

function scopeControl(resume = false) {
  const reviewed = new Map(state.controls.map(control => [`${control.scope_type}:${control.scope_id}`, control]));
  const global = reviewed.get('global:all');
  if (resume && !global?.paused) return;
  const choices = [['global:all', '全部账号与群'], ...state.directory.accounts.map(item => [`account:${item.id}`, `接入账号 · ${item.name}`]), ...state.directory.groups.map(item => [`group:${item.id}`, `群 · ${item.name}`])];
  const summary = resume ? `<div class="notice warning"><p>${escape(controlSummary([global]))}</p><p>只解除全局暂停。账号、群、事项及部署、规则约束继续生效，不补发旧动作。</p></div>` : `<label class="field">暂停范围<select name="scope">${choices.map(([value, label]) => `<option value="${escape(value)}">${escape(label)}</option>`).join('')}</select></label><div class="notice warning"><p>已提交与结果未知动作继续核对；暂停不会撤回已提交的动作。</p></div>`;
  const label = resume ? '恢复' : '暂停';
  openModal({ title: resume ? '恢复全局自动动作' : '暂停范围内的自动动作', subtitle: '入站消息继续记录，其他获准范围仍可运行。', body: `${summary}<label class="field">${label}原因（必填）<textarea name="reason" required></textarea></label>`, footer: `<button class="button secondary" data-modal-close>取消</button><button class="button primary" data-modal-submit>确认${label}</button>`, onSubmit: async data => {
    const scope = resume ? 'global:all' : data.scope;
    const separator = scope.indexOf(':');
    try {
      const result = await api('/api/workbench/controls', { method: 'POST', body: { scope_type: scope.slice(0, separator), scope_id: scope.slice(separator + 1), paused: !resume, reason: data.reason, expected_version: reviewed.get(scope)?._version ?? 0 } });
      closeModal();
      await refresh();
      toast(`${resume ? '全局恢复' : '范围暂停'}已记录（v${result._version}）`);
    } catch (error) {
      if (error.status !== 409) throw error;
      closeModal();
      await refresh();
      toast('控制版本已变化，请核对当前状态后重新操作');
    }
  } });
}

function askMatterDecision(decision) {
  const subject = selected.subject;
  const reviewed = selected;
  const requestSession = session;
  const membershipRetry = decision === 'retry' && isMembershipAction(subject);
  const soldRetry = decision === 'retry' && isSoldAction(subject);
  const guardedRetry = membershipRetry || soldRetry;
  const isCurrent = () => selected === reviewed && session === requestSession && session?.authenticated;
  const retryMessage = membershipRetry ? '已核实原动作未执行且允许同键重试；重新办理仍使用原动作键，提交前再次核对当前身份、权限和权威会员状态。'
    : soldRetry ? '已核实同一卖家报售动作未执行且允许同键重试；重新办理仍使用原动作键，提交前再次核对原帖关联、库存、数量、版本和权限。' : '仅在账本已证明未执行时允许重新排队，仍受额度与时段限制。';
  const title = { pause: '暂停这个事项', resume: '按最新状态重新判断', complete: '结束这条求购', retry: '确认未执行，重新办理' }[decision];
  openModal({ title, subtitle: `${shortId(identifier(subject))} · 当前版本已载入`, body: `<div class="notice ${decision === 'resume' ? '' : 'warning'}"><p>${decision === 'resume' ? '恢复后按最新条件、库存、权限和策略重新判断。上层暂停仍然生效，不集中补发旧消息。' : decision === 'complete' ? '结束后停止继续匹配和跟进，保留历史和旧结果入口。' : decision === 'retry' ? retryMessage : '仅暂停当前事项的自动动作，入站消息仍然保留。'}</p></div><label class="field">决定原因（必填）<textarea name="reason" required></textarea></label>`, onSubmit: async data => {
    const reason = guardedRetry ? String(data.reason || '').trim() : data.reason;
    if (guardedRetry && !reason) throw new Error('请填写决定原因');
    if (guardedRetry && (!isCurrent() || !(soldRetry ? soldRetryAllowed(subject) : membershipRetryAllowed(subject)))) throw new Error('当前动作或重试证明已变化，请重新打开并核对');
    try {
      await submitDecision(decision, { reason });
      if (guardedRetry && !isCurrent()) return;
      closeModal();
      await refresh();
      if (guardedRetry && !isCurrent()) return;
      await showMatter(selected.kind, selected.id);
      toast('决定已保存，当前状态已重新核对');
    } catch (error) {
      if (guardedRetry && !isCurrent()) return;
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
        if (!await showMatter(kind, id)) return;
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

const NOTIFICATION_REASONS = {
  feishu_api_accepted: '飞书接口已受理，未核实收件人可见或已读。',
  feishu_not_configured: '飞书通知缺少部署配置或尚未启用。',
  feishu_credentials_unavailable: '部署凭据不可读取，请由部署管理员核对私有凭据文件。',
  feishu_auth_rejected: '飞书令牌申请被拒绝，请核对应用权限与部署配置。',
  feishu_auth_incomplete: '飞书令牌响应不完整，未提交消息。',
  feishu_send_rejected: '飞书拒绝本次消息，请核对应用和目的地权限。',
  feishu_rate_limited: '飞书明确限流且未提交消息，等待既有受控重试。',
  feishu_transport_unconfirmed: '请求未取得确定回执；是否允许重试以本条安全回执为准。',
  feishu_send_unconfirmed: '消息提交结果不明，不自动重发。',
  feishu_retry_limit: '已达到有限自动重试上限，不再自动尝试。',
  notification_lease_expired: '执行占位到期，无法确认是否提交，不自动重发。',
  notification_issue_stale: '对应待办已处理或版本变化，本次投递已取消。',
  notification_issue_invalid: '待办来源或状态无法核实，未提交消息。',
  runtime_trigger_not_current: '原触发已不适用于当前运行，本次投递已取消。',
};

function notificationIssueButton(id, version) {
  if (!id) return '<span class="caption muted">未提供可追溯的待办编号</span>';
  return `<button type="button" class="text-button" data-action="notification-issue" data-id="${escape(id)}"${Number.isInteger(version) ? ` data-version="${version}"` : ''}>打开对应事项</button>`;
}

async function openNotificationIssue(id, version, hash) {
  const requestSession = session;
  if (modal.open) closeModal();
  try {
    if (typeof id !== 'string' || !/^[A-Za-z0-9_.:-]{1,128}$/.test(id)) throw new Error('通知待办编号无法核实');
    await showMatter('issue', id, {fromNotification: true, notificationVersion: version});
  } catch (error) {
    if (requestSession !== session || !session?.authenticated || hash && location.hash !== hash) return;
    openModal({title: '通知事项暂不可用', body: `<p>${escape(error.status === 404 ? '对应待办不存在或已不在当前可见范围，请刷新站内通知核对。' : '无法读取对应事项，请恢复连接后重新核对。')}</p>`,
      footer: '<button type="button" class="button primary" data-modal-close>关闭</button>'});
  }
}

function renderNotificationDelivery(action) {
  const outcome = action.outcome || {};
  const labels = { queued: ['排队等待', 'neutral'], executing: ['投递中 · 等待回执', 'warning'],
    submitted: ['飞书 API 已受理', 'brand'], confirmed: ['飞书 API 已受理', 'brand'],
    failed: ['投递失败', 'error'], blocked: ['投递受阻', 'warning'], unknown: ['投递结果待核实', 'warning'], cancelled: ['已取消', 'neutral'] };
  const [label, tone] = labels[action.state] || ['投递状态待核实', 'warning'];
  const issueId = action.payload?.issue_id;
  const version = action.payload?.issue_version;
  const current = state.issues.find(issue => issue.id === issueId);
  const provenance = Number.isInteger(version) ? `通知对应待办版本 v${version} · ${current ? current._version === version ? '当前版本' : `历史版本，当前 v${current._version}` : '当前待办未在快照中，打开后核对'}` : '通知对应待办版本未提供';
  const reason = NOTIFICATION_REASONS[outcome.reason] || (outcome.reason ? '保留的投递原因请查看安全回执。' : '尚无投递回执。');
  const safeReceipt = Object.fromEntries(['state', 'reason', 'definitely_not_sent', 'retryable', 'api_accepted',
    'receiver_visible', 'read', 'http_status', 'api_code', 'message_id', 'retry_at'].filter(key => key in outcome).map(key => [key, outcome[key]]));
  const retry = action.state === 'queued' && outcome.retryable === true && outcome.definitely_not_sent === true && outcome.retry_at;
  return `<article class="notification-row" data-notification-action="${escape(action.action_key)}"><h3>${badge(label, tone)}${outcome.definitely_not_sent === true ? ' · 明确未提交消息' : ''}</h3>
    <p>${escape(reason)}</p><p class="caption source-quote">待办 ${escape(issueId || '未提供')} · ${escape(provenance)}</p>
    <p class="caption muted">尝试 ${escape(action.attempts ?? '未提供')} 次 · 更新 ${formatTime(action.updated_at, true)}${retry ? ` · 下次受控重试 ${formatTime(outcome.retry_at, true)}` : ''}</p>
    ${['submitted', 'confirmed'].includes(action.state) ? '<p class="caption muted">未核实收件人可见或已读。</p>' : ''}
    ${['unknown', 'executing'].includes(action.state) ? '<p class="caption muted">保持原动作，不手工重发；不明结果不自动重试。</p>' : ''}
    <details class="technical-details"><summary>展开安全回执</summary><pre>${escape(JSON.stringify(safeReceipt, null, 2))}</pre></details>
    ${notificationIssueButton(issueId, version)}</article>`;
}

function renderNotificationReadiness() {
  const readiness = state.readiness || {};
  const runtime = readiness.runtime || {};
  const module = runtime.modules?.notifications;
  const enabled = module?.switch_on ?? readiness.feishu_enabled;
  const loaded = module?.dependencies?.notification_destination?.adapter_loaded;
  const runner = runtime.runners?.notifications;
  const runnerLabels = { heartbeat: '通知后台近期有心跳', executing: '通知后台正在执行检查',
    stopped: '通知后台已停止', error: '通知后台执行异常', stale: '通知后台心跳过期',
    starting: '通知后台启动中', not_observed: '尚未观测到通知后台执行', observed_invocation: '仅观测到一次通知执行' };
  const running = readiness.background_enabled === false ? '通知后台未启用'
    : runner?.thread_alive === false ? runnerLabels.stopped : runnerLabels[runner?.status] || '未提供通知后台运行观测';
  const destination = loaded === true ? '目的地与凭据已装载，权限仍以投递回执核对'
    : loaded === false || module?.missing?.includes('notification_destination') || readiness.feishu_configured === false ? '目的地与凭据未就绪'
      : readiness.feishu_configured === true ? '部署声明已有目的地与凭据，实际装载待核对' : '未提供目的地与凭据状态';
  return `<section class="detail-block" aria-label="通知投递条件"><h2>通知投递条件</h2>
    <p>${enabled === true ? '部署开关已启用' : enabled === false ? '部署开关已关闭' : '部署开关状态未提供'} · ${escape(destination)}</p>
    <p>${ui.connectionError ? '上次观测：' : ''}${escape(running)}${runner?.last_finished_at ? ` · 最近完成 ${formatTime(runner.last_finished_at, true)}` : ''}${runner?.last_error ? ` · 最近异常 ${escape(runner.last_error)}` : ''}</p>
    <p class="caption muted">站内待办保留；外部通知需开关、依赖与后台同时满足。缺项或异常请由部署管理员核对启用配置、私有凭据、目的地权限及后台进程。本页不编辑凭据或启用通知。</p></section>`;
}

function showNotifications() {
  const limit = ui.notificationLimit || 30;
  const notices = newestNotifications();
  const deliveries = [...(state.notification_delivery || [])].sort((first, second) => second.updated_at - first.updated_at);
  openModal({ title: '站内通知', subtitle: `${environment().runLabel}的重要业务变化`,
    body: `<div class="notice ${ui.connectionError ? 'warning' : ''}" role="status"><p>${ui.connectionError ? '连接异常 · 上次成功快照；当前后台状态待恢复连接后核对。' : '快照读取时间'} · ${formatTime(ui.lastUpdated, true)}</p><button type="button" class="text-button" data-action="notifications-refresh">只读刷新通知</button></div>
      ${renderNotificationReadiness()}<section class="notifications"><h2>站内待办与业务变化</h2>${notices.slice(0, limit).map(item => `<article class="notification-row"><h3>${escape(notificationTitle(item))}</h3><p>${escape(item.description || item.summary || '')}</p><p class="caption muted">${formatTime(item.at || item.created_at, true)} · ${escape(item.subject_id || item.subject)}</p>${item.kind === 'issue' ? notificationIssueButton(item.subject_id) : ''}</article>`).join('') || '<p class="muted">当前没有新的站内通知。</p>'}</section>
      <section class="notifications"><h2>飞书通知投递</h2><p class="caption muted">仅对已证明未提交且既有契约允许的失败进行有限自动重试；本页只读，不提供重发。</p>${deliveries.slice(0, limit).map(renderNotificationDelivery).join('') || '<p class="muted">当前没有飞书投递记录；站内待办仍可查看。</p>'}</section>`,
    footer: `${Math.max(notices.length, deliveries.length) > limit ? '<button type="button" class="button secondary" data-action="notifications-more">查看更多历史</button>' : ''}<button class="button primary" data-modal-close>知道了</button>` });
  notificationModal = true;
}

async function refreshNotifications() {
  const requestSession = session;
  try { await refresh(); }
  catch { }
  if (requestSession === session && session?.authenticated && state && modal.open && notificationModal) showNotifications();
}

async function handleAction(action, element, event) {
  const writeActions = ['scope-control', 'global-resume', 'new-matter', 'correct', 'matter-pause', 'complete', 'retry-action', 'inspect-action', 'split', 'merge', 'posting-decision', 'group-product-recheck'];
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
  else if (action === 'group-product-recheck') await recheckGroupProductPost(element.dataset.id);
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
  else if (action === 'matter-pause') { askMatterDecision(canResumeMatter(selected.subject) ? 'resume' : 'pause'); }
  else if (action === 'posting-decision') { askPostingDecision(element.dataset.decision); }
  else if (action === 'complete') { askMatterDecision('complete'); }
  else if (action === 'retry-action') {
    if (isMembershipAction(selected.subject) && !membershipRetryAllowed(selected.subject)) throw new Error('尚无本动作明确未执行且允许同键重试的核对证明');
    if (isSoldAction(selected.subject) && !soldRetryAllowed(selected.subject)) throw new Error('尚无本动作明确未执行且允许同键重试的核对证明');
    askMatterDecision('retry');
  }
  else if (action === 'inspect-action') {
    if (isMembershipAction(selected.subject) || isSoldAction(selected.subject)) { askGuardedInspection(); return true; }
    openModal({ title: environment().synthetic ? '核对合成账本' : '核对执行账本', subtitle: '读取这个动作保留的执行效果与回执。', body: '<p class="muted">核对结果仍不明确时，动作继续保持待核实。</p><label class="field">核对原因（必填）<textarea name="reason" required></textarea></label>', onSubmit: async data => { await api(`${detailUrl('action', selected.subject.action_key)}/inspect`, { method: 'POST', body: { expected_version: selected.subject._version, reason: data.reason } }); closeModal(); await refresh(); await showMatter(selected.kind, selected.id); toast('账本已重新核对，请以当前结果为准'); } });
  }
  else if (action === 'split' || action === 'merge') { startOperation(action); }
  else if (action === 'cancel-operation') { const id = ui.operation.id; ui.operation = null; render(); await showMatter('demand', id); }
  else if (action === 'scope-control') { scopeControl(); }
  else if (action === 'global-resume') { scopeControl(true); }
  else if (action === 'new-matter') { newMatter(); }
  else if (action === 'notifications') { showNotifications(); }
  else if (action === 'notifications-more') { ui.notificationLimit = (ui.notificationLimit || 30) + 30; showNotifications(); }
  else if (action === 'notifications-refresh') { await refreshNotifications(); }
  else if (action === 'notification-issue') { await openNotificationIssue(element.dataset.id, element.dataset.version ? Number(element.dataset.version) : null); }
  else if (action === 'record-detail') {
    if (['action', 'batch', 'demand', 'publication'].includes(element.dataset.kind)) {
      if (await showMatter(element.dataset.kind, element.dataset.id) && !isMembershipAction(selected.subject) && !isSoldAction(selected.subject) && selected.subject.seller_report_anchor !== true) { selected.mode = 'trace'; renderDrawer(); }
    }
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
  const filters = formConditions(data, subject.filters);
  const extra = { reason: data.reason.trim(), filters, quantity: data.quantity === '' ? null : Number(data.quantity) };
  if (selected.subjectKind === 'publication') {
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
    if (error.status === 409) conflict(error, async () => { const { kind, id } = selected; await refresh(); if (await showMatter(kind, id)) { selected.mode = 'correct'; renderDrawer(); } });
    else throw error;
  }
}

function showLogin(message = '', checkRemembered = true) {
  if (session) session = { ...session, authenticated: false, csrf: null };
  refreshTask = null;
  matterRequest += 1;
  ui.groupArrivals = [];
  ui.groupArrivalsError = '';
  ui.postReviews = {};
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
