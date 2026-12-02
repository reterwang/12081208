const path = '/api/workbench/wecom-group-arrivals';

export function renderGroupArrivals(ctx) {
  const { ui, escape, formatTime, badge } = ctx;
  const labels = { pending: '待人工跟进', followed: '已人工跟进', expired: '已过期', inactive: '已失效' };
  const tones = { pending: 'brand', followed: 'success' };
  const writable = ['admin', 'operator'].includes(ctx.session?.role);
  const rows = ui.groupArrivals || [];
  return `<section class="card stack" aria-labelledby="group-arrivals-heading">
    <div class="card-header"><h2 id="group-arrivals-heading">跨日到货跟进建议</h2><button class="button secondary" data-action="group-arrivals-reload">刷新建议</button></div>
    <p class="muted">仅供人工跟进参考，不会发送消息或修改求购和订单。</p>
    ${ui.groupArrivalsError ? `<p class="notice error" role="alert">${escape(ui.groupArrivalsError)}</p>` : ''}
    ${rows.map(item => `<article class="detail-block"><div class="card-header"><h3>群 ${escape(item.route.group_id)}</h3>${badge(labels[item.state] || '待核实', tones[item.state] || 'neutral')}</div>
      <p class="source-quote"><strong>求购：</strong>${escape(item.purchase.text || item.purchase.message_id)} · ${formatTime(item.purchase.occurred_at, true)}</p>
      <p class="source-quote"><strong>命中原帖：</strong>${escape(item.match.text)} · ${formatTime(item.match.occurred_at, true)} · 原消息 ${escape(item.match.message_id)} · 商品 ${escape(item.match.product_id)}</p>
      <p class="caption muted">此前无匹配 ${formatTime(item.empty.decided_at, true)} · 跟进时限 ${formatTime(item.expires_at, true)}</p>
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
