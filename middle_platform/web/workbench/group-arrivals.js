const path = '/api/workbench/wecom-group-arrivals';
const labels = { pending: '待人工跟进', needs_review: '待核实', followed: '已人工跟进', expired: '已过期', inactive: '已失效' };
const reasons = {
  purchase_source_no_longer_current: '原求购不属于当前群启用周期', followup_disabled: '到货跟进规则已停用',
  followup_activation_changed: '到货跟进启用周期已变化', lookup_activation_changed: '首查启用周期已变化',
  empty_decision_no_longer_effective: '原无匹配判定已失效', purchase_no_longer_effective: '原求购不再生效',
  purchase_paused: '求购已暂停', purchase_conditions_changed: '当前求购条件已变化',
  purchase_quantity_changed: '当前剩余量已变化', automation_paused: '上级自动化已暂停',
  suggestion_expired: '建议已到期', candidate_not_available: '原帖证据不可用',
  candidate_association_changed: '当前商品关联与触发时不一致', off_shelf: '商品已下架', unavailable: '商品不可售',
  pending_shipment: '存在待发货订单', shipment: '对应订单已发货', claim: '商品已被认领', withdrawn: '原帖已撤回',
  reader_unavailable: '证据来源不可用', not_checked: '尚未核实', orders_uncovered: '订单覆盖不足',
  claims_uncovered: '认领覆盖不足', accepted_claim_pending: '已接收的认领仍待核实',
  stale_observation: '源观测时间早于上次核实', conflicting_observation: '相同观测时间的证据冲突',
  association_unverified: '商品关联未核实', wecom_group_not_active: '原帖不属于当前群启用周期',
  original_status_unverified: '原帖状态未核实', availability_unverified: '可售状态未核实',
  shipment_history_uncovered: '发货历史覆盖不足', cancellation_not_rechecked: '取消订单尚未重新核实',
};

function currentCandidate(ctx, item) {
  const { escape, formatTime, badge } = ctx;
  const candidate = item.current_candidate;
  if (!candidate) return '<p class="notice">最近一次核实：待核实，原帖证据不可用。</p>';
  const recommendation = candidate.recommendation || {};
  const coverage = recommendation.coverage || {};
  const check = candidate.evidence_check || {};
  const status = { recommendable: '最近核实可推荐', excluded: '排除推荐', unknown: '待核实' }[recommendation.state] || '待核实';
  const sale = { claimed: '已认领（不代表成交）', confirmed: '已核实发货', no_evidence: '没有认领或发货证据', unknown: '待核实' }[candidate.first_sale?.state] || '待核实';
  const detail = [...new Set([...(recommendation.reasons || []), check.error].filter(Boolean))];
  const date = value => typeof value === 'number' ? formatTime(value, true) : '尚未读取';
  return `<div class="detail-block"><h4>最近一次核实 · ${badge(status, recommendation.state === 'recommendable' ? 'success' : 'neutral')}</h4>
    <p>商品 ${escape(recommendation.product_id || '待核实')} · ${escape(sale)}</p>
    <p class="caption muted">来源 ${escape(check.source || coverage.source || '未提供')} · 源观测时间 ${date(check.observed_at ?? coverage.observed_at)} · 我方读取时间 ${date(check.read_at)}</p>
    <p class="caption muted">订单历史覆盖：${coverage.orders_complete === true ? '完整' : '不足'} · 认领覆盖：${coverage.claims_complete === true ? '完整' : '不足'}</p>
    ${detail.length ? `<p>${detail.map(reason => escape(reasons[reason] || reason)).join('；')}</p>` : ''}
    <p class="caption muted">原帖事件 ${escape(candidate.event_id)}</p>
    <a class="button secondary" href="#business/group-product-posts">查看本群原帖并显式复核</a>
  </div>`;
}

export function renderGroupArrivals(ctx) {
  const { ui, escape, formatTime, badge } = ctx;
  const tones = { pending: 'brand', followed: 'success' };
  const writable = ['admin', 'operator'].includes(ctx.session?.role);
  const rows = ui.groupArrivals || [];
  return `<section class="card stack" aria-labelledby="group-arrivals-heading">
    <div class="card-header"><h2 id="group-arrivals-heading">跨日到货跟进建议</h2><button class="button secondary" data-action="group-arrivals-reload">刷新建议</button></div>
    <p class="muted">仅供人工跟进参考，不会发送消息或修改求购和订单。触发快照不代表当前仍有货；刷新只读最近核实结果，需要更新证据时请显式复核原帖。</p>
    ${ui.groupArrivalsError ? `<p class="notice error" role="alert">${escape(ui.groupArrivalsError)}</p>` : ''}
    ${rows.map(item => `<article class="detail-block" data-group-arrival="${escape(item.id)}"><div class="card-header"><h3>群 ${escape(item.route.group_id)}</h3>${badge(labels[item.state] || '待核实', tones[item.state] || 'neutral')}</div>
      <p class="source-quote"><strong>求购：</strong>${escape(item.purchase.text || item.purchase.message_id)} · ${formatTime(item.purchase.occurred_at, true)}</p>
      <p class="source-quote"><strong>触发时命中原帖：</strong>${escape(item.match.text)} · ${formatTime(item.match.occurred_at, true)} · 原消息 ${escape(item.match.message_id)} · 商品 ${escape(item.match.product_id)}</p>
      <p class="caption muted">触发时规格来源 ${escape(item.match.specification_source || '未提供')} · 源观测时间 ${typeof item.match.specification_observed_at === 'number' ? formatTime(item.match.specification_observed_at, true) : '未提供'}</p>
      <p class="caption muted">此前无匹配 ${formatTime(item.empty.decided_at, true)} · 跟进时限 ${formatTime(item.expires_at, true)}</p>
      ${item.deadline ? `<p class="caption muted">当前配置 ${escape(item.deadline.followup_hours)} 小时 · 群参数 v${escape(item.deadline.settings_version)} · 从最新有效求购原消息 ${formatTime(item.deadline.purchase_occurred_at, true)} 起算；创建时到期 ${formatTime(item.deadline.created_expires_at, true)}，采用更早期限。</p>` : ''}
      ${item.current_purchase ? `<p>当前生效条件：${escape(Object.entries(item.current_purchase.filters || {}).map(([name, value]) => `${name}=${value}`).join('、') || '待核实')} · 当前剩余量 ${escape(item.current_purchase.quantity ?? '待核实')} · 条件版本 ${escape(item.current_purchase.condition_version ?? '未提供')}</p>` : ''}
      ${currentCandidate(ctx, item)}
      ${item.eligibility ? `<p>当前建议资格：${escape(labels[item.eligibility.state] || '待核实')}${item.eligibility.reasons.length ? ` · ${item.eligibility.reasons.map(reason => escape(reasons[reason] || reason)).join('；')}` : ''}</p>` : ''}
      ${item.state === 'followed' ? `<p>跟进记录：${escape(item.followed_by)} · ${formatTime(item.followed_at, true)}</p>` : ''}
      ${item.state === 'pending' && writable && !ui.groupArrivalsError ? `<button class="button secondary" data-action="group-arrivals-follow" data-id="${escape(item.id)}">记录人工跟进</button>` : ''}
    </article>`).join('') || '<p class="muted">暂无已读取的跨日跟进建议。</p>'}
  </section>`;
}

export async function loadGroupArrivals(ctx) {
  const session = ctx.session;
  try {
    const result = await ctx.api(path);
    if (ctx.session !== session) return;
    ctx.ui.groupArrivals = result.suggestions;
    ctx.ui.groupArrivalsError = '';
  } catch (error) {
    if (ctx.session !== session) return;
    ctx.ui.groupArrivals = [];
    ctx.ui.groupArrivalsError = error.message;
  }
  ctx.render();
}

export async function followGroupArrival(ctx, id) {
  if (!['admin', 'operator'].includes(ctx.session?.role)) throw new Error('当前角色不能记录人工跟进');
  try {
    await ctx.api(`${path}/${encodeURIComponent(id)}/followed`, { method: 'POST', body: {} });
  } finally {
    await loadGroupArrivals(ctx);
  }
}
