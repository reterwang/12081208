"use strict";

const byId = (id) => document.getElementById(id);
const timeline = byId("timeline");
const messageList = byId("messageList");
const reply = byId("reply");
const overlay = byId("overlay");
const narrow = window.matchMedia("(max-width: 760px)");
const localReadOnly = document.body.dataset.localReadOnly === "true";
const drafts = new Map();
const readThrough = new Map();
const statusNames = { online: "在线", offline: "断开", unknown: "待确认" };
const preflightErrors = {
  group_unavailable: [404, "该贸易群现在不可用，草稿未提交。"],
  wecom_offline: [409, "企微已断开，草稿未提交。恢复后可手动发送。"],
  reply_not_enabled: [409, "当前执行通道不允许发送，草稿未提交。"],
  reply_busy: [409, "通道正在处理另一条回复，本次草稿未提交。稍后可手动发送。"],
  reply_invalid: [400, "回复内容不受支持，草稿未提交。请检查文字或图片。"],
  reply_too_large: [413, "回复超过通道限制，草稿未提交。请检查文字长度或图片大小。"],
  invalid_origin: [403, "当前页面来源未通过校验，草稿未提交。"],
  reply_target_changed: [409, "登录人员或会话绑定已变更，草稿未提交。"],
};
const clock = new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const calendar = new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "long", day: "numeric" });
const state = {
  groups: [], nameCounts: new Map(), filter: "all", active: null, directoryReady: false,
  refreshing: false, directoryError: false, wecom: {}, workbench: {}, limits: {}, draftScope: "",
};
let directorySignature = "";
let restoreOverlayFocus = null;
let composing = false;
let pickerGroup = null;
let draftDatabase;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", `#icon-${name}`);
  svg.append(use);
  return svg;
}

function button(className, text) {
  const node = element("button", className, text);
  node.type = "button";
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

function safeSequence(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function asDate(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  const date = new Date(seconds * 1000);
  return Number.isNaN(date.getTime()) ? null : date;
}

function timeLabel(item, compact = false) {
  const date = asDate(item.timestamp);
  if (!date) return element("span", "", "时间未知");
  const source = item.time_source === "sent" ? "发送" : "接收";
  const day = calendar.format(date);
  const text = compact && day !== calendar.format(new Date())
    ? `${date.getMonth() + 1}/${date.getDate()}` : clock.format(date);
  const node = element("time", "", source === "接收" ? `${compact ? "收 " : "接收 "}${text}` : text);
  node.dateTime = date.toISOString();
  node.title = `${source}时间：${day} ${clock.format(date)}`;
  return node;
}

async function jsonRequest(path, body) {
  const response = await fetch(path, {
    credentials: "same-origin", cache: "no-store",
    ...(path !== "/api/trade-inbox/reply" && { signal: AbortSignal.timeout(12000) }),
    ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (response.status === 401) window.location.assign("/login");
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) {
    throw Object.assign(new Error("收件箱请求未完成"), { status: response.status, code: payload?.error });
  }
  return payload;
}

function groupFor(id) {
  return state.groups.find((group) => group.id === id);
}

function groupDetail(group) {
  return state.nameCounts.get(group?.name) > 1 ? (group.detail || "") : "";
}

function groupUnread(group) {
  if (safeSequence(group.latest_seq) && group.latest_seq <= (readThrough.get(group.id) || 0)) return 0;
  return Math.max(0, Number(group.unread) || 0);
}

function renderDirectory() {
  const query = byId("groupSearch").value.trim().toLocaleLowerCase();
  const totalUnread = state.groups.filter((group) => groupUnread(group) > 0).length;
  const groups = state.groups.filter((group) => group.name.toLocaleLowerCase().includes(query) && (
    state.filter === "all" || groupUnread(group) > 0 || group.id === state.active?.id
  ));
  setText(byId("groupCount"), state.directoryReady ? `${state.groups.length} 个群` : "");
  setText(byId("unreadGroupCount"), String(totalUnread));
  byId("allGroups").setAttribute("aria-pressed", String(state.filter === "all"));
  byId("unreadGroups").setAttribute("aria-pressed", String(state.filter === "unread"));
  byId("retryDirectory").hidden = !state.directoryError;
  setText(byId("directoryNote"), state.directoryError ? "暂时无法刷新群列表。"
    : !state.directoryReady ? "正在读取贸易群…"
      : !state.groups.length ? "暂无受管贸易群。" : !groups.length ? (query ? "没有匹配的贸易群。" : "没有未读群。") : "");

  const signature = JSON.stringify([state.active?.id, groups.map((group) => [
    group.id, group.name, groupDetail(group), group.preview, group.timestamp, group.time_source, groupUnread(group),
  ])]);
  if (signature === directorySignature) return;
  directorySignature = signature;
  const focusGroup = document.activeElement?.dataset?.group;
  const list = byId("groupList");
  const scroll = byId("groupScroll");
  const scrollTop = scroll.scrollTop;
  const fragment = document.createDocumentFragment();
  for (const group of groups) {
    const unread = groupUnread(group);
    const detail = groupDetail(group);
    const row = button("group-button");
    row.dataset.group = group.id;
    row.title = detail ? `${group.name} · ${detail}` : group.name;
    if (group.id === state.active?.id) row.setAttribute("aria-current", "true");
    const avatar = element("span", "group-avatar");
    avatar.append(icon("message"));
    avatar.setAttribute("aria-hidden", "true");
    const copy = element("span", "group-copy");
    copy.append(element("strong", "group-name", group.name));
    if (detail) copy.append(element("span", "group-detail", detail));
    copy.append(element("span", "group-preview", group.preview || "暂无消息"));
    const meta = element("span", "group-meta");
    meta.append(timeLabel(group, true));
    if (unread) {
      const count = element("span", "unread-count", String(unread));
      count.setAttribute("aria-label", `${unread} 条未读`);
      meta.append(count);
    }
    row.append(avatar, copy, meta);
    const item = element("li");
    item.append(row);
    fragment.append(item);
  }
  list.replaceChildren(fragment);
  scroll.scrollTop = scrollTop;
  if (focusGroup) (groupButton(focusGroup) || byId("groupSearch")).focus({ preventScroll: true });
}

function groupButton(id) {
  return Array.from(byId("groupList").querySelectorAll("[data-group]")).find((row) => row.dataset.group === id);
}

function connectionState(connection) {
  return Object.hasOwn(statusNames, connection.state) ? connection.state : "unknown";
}

function renderConnections() {
  for (const [connection, id, label] of [
    [state.wecom, "wecomStatus", "企微"], [state.workbench, "workbenchStatus", "工作台"],
  ]) {
    const status = connectionState(connection);
    const node = byId(id);
    node.dataset.state = status;
    setText(node, `${label}${statusNames[status]}`);
  }
  renderComposer();
}

function renderWorkbenchLink(value) {
  const link = byId("workbenchLink");
  let url = null;
  try { if (value) url = new URL(value, window.location.origin); } catch { url = null; }
  if (url && (url.protocol === "http:" || url.protocol === "https:")) {
    link.href = url.href;
    link.title = "在新标签页打开商户运营工作台";
    link.removeAttribute("aria-disabled");
  } else {
    link.removeAttribute("href");
    link.title = "尚未配置工作台地址";
    link.setAttribute("aria-disabled", "true");
  }
}

async function refreshDirectory() {
  if (state.refreshing) return;
  state.refreshing = true;
  try {
    const data = await jsonRequest("/api/trade-inbox");
    state.groups = data.groups.filter((group) => typeof group.id === "string" && typeof group.name === "string")
      .sort((left, right) => (right.timestamp || 0) - (left.timestamp || 0));
    state.nameCounts = new Map();
    for (const { name } of state.groups) state.nameCounts.set(name, (state.nameCounts.get(name) || 0) + 1);
    state.directoryReady = true;
    state.directoryError = false;
    state.wecom = data.wecom || {};
    state.workbench = data.workbench || {};
    state.limits = data.reply_limits || {};
    const draftScope = typeof data.draft_scope === "string" ? data.draft_scope : "";
    if (state.draftScope !== draftScope) {
      if (state.active) closeGroup("登录人员或会话绑定已变更，请重新打开群。");
      state.draftScope = draftScope;
      pickerGroup = null;
    }
    renderWorkbenchLink(data.workbench_url);
    if (state.active && !groupFor(state.active.id)) closeGroup("该群当前不在收件范围内。");
    if (state.active) renderRoomHeading();
  } catch {
    state.directoryError = true;
    state.wecom = {};
    state.workbench = {};
  } finally {
    state.refreshing = false;
    renderDirectory();
    renderConnections();
    if (state.active?.ready) void pollMessages(state.active);
  }
}

function setGroupsOpen(open, focus = false) {
  document.body.classList.toggle("groups-open", narrow.matches && open);
  byId("openGroups").setAttribute("aria-expanded", String(narrow.matches && open));
  if (focus && narrow.matches) {
    const target = open ? groupButton(state.active?.id) || byId("groupSearch") : byId("openGroups");
    target.focus();
  }
  if (!open && state.active?.ready) void pollMessages(state.active);
}

function viewingConversation() {
  return !document.hidden && !(narrow.matches && document.body.classList.contains("groups-open"));
}

function renderRoomHeading() {
  const group = groupFor(state.active?.id);
  const name = byId("roomName");
  setText(name, group?.name || "群会话");
  name.title = group?.name || "";
  name.disabled = !group;
  const detail = groupDetail(group);
  setText(byId("roomDetail"), detail);
  byId("roomDetail").hidden = !detail;
  setText(byId("targetGroup"), group ? `发送至：${group.name}${detail ? ` · ${detail}` : ""}` : "");
  byId("targetGroup").title = byId("targetGroup").textContent;
}

function closeGroup(note) {
  const hadFocus = byId("conversation").contains(document.activeElement) || overlay.open;
  if (overlay.open) overlay.close();
  state.active = null;
  messageList.replaceChildren();
  reply.value = "";
  byId("attachments").replaceChildren();
  byId("returnQuote").hidden = true;
  byId("chatRoom").hidden = true;
  byId("emptyRoom").hidden = false;
  setText(byId("emptyDescription"), note);
  setGroupsOpen(true);
  renderRoomHeading();
  if (hadFocus) byId("groupSearch").focus();
}

function messagesPage(id, cursor = {}) {
  return jsonRequest(`/api/trade-inbox/messages?${new URLSearchParams({ group: id, ...cursor })}`);
}

function mediaUrl(view, sequence, variant) {
  return `/api/trade-inbox/media?${new URLSearchParams({ group: view.id, message: sequence, variant })}`;
}

function normalizePage(page) {
  return page.messages.filter((message) => safeSequence(message.seq)).sort((left, right) => left.seq - right.seq);
}

function replaceWindow(view, page, messages = normalizePage(page)) {
  view.messages = messages;
  view.hasOlder = Boolean(page.has_older);
  view.hasNewer = Boolean(page.has_newer);
}

function tail(view) {
  return view.messages.at(-1)?.seq || 0;
}

function atBottom() {
  return timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight <= 26;
}

function articleFor(sequence) {
  return messageList.querySelector(`[data-seq="${sequence}"]`);
}

function captureAnchor() {
  const top = timeline.getBoundingClientRect().top;
  const visible = Array.from(messageList.children).find((node) => node.dataset.seq && node.getBoundingClientRect().bottom > top);
  return { seq: visible?.dataset.seq, offset: visible ? visible.getBoundingClientRect().top - top : 0, top: timeline.scrollTop };
}

function restoreAnchor(anchor) {
  const article = anchor.seq ? articleFor(anchor.seq) : null;
  timeline.scrollTop = article ? timeline.scrollTop + article.getBoundingClientRect().top - timeline.getBoundingClientRect().top - anchor.offset : anchor.top;
}

function positionMessage(sequence, focus = false) {
  const article = articleFor(sequence);
  if (!article) return false;
  timeline.scrollTop += article.getBoundingClientRect().top - timeline.getBoundingClientRect().top - 31;
  if (focus) article.focus({ preventScroll: true });
  return true;
}

function goBottom(view) {
  timeline.scrollTop = timeline.scrollHeight;
  view.newCount = 0;
  view.scrollTop = timeline.scrollTop;
  renderHistoryControls(view);
  if (!view.hasNewer) void markRead(view, tail(view));
}

function renderHistoryControls(view) {
  setText(byId("historyNote"), view.error || (!view.ready ? (view.busy ? "正在读取群消息…" : "")
    : !view.messages.length ? "这个群暂无已保存消息。" : ""));
  const older = byId("loadOlder");
  older.hidden = view.ready ? !view.hasOlder : !view.error;
  setText(older, !view.ready ? "重新读取消息" : view.busy === "older" ? "正在读取更早消息…" : "查看更早消息");
  const latest = byId("latest");
  latest.hidden = !view.ready || !(view.hasNewer || view.newCount || view.back || (view.messages.length && !atBottom()));
  setText(byId("latestText"), view.busy === "latest" ? "正在读取…" : view.newCount ? `${view.newCount} 条新消息 · 回到最新` : "回到最新");
  byId("returnQuote").hidden = !view.back;
}

function makeArticle(view, message) {
  const article = element("article", `message${message.direction === "out" ? " out" : ""}`);
  article.dataset.seq = String(message.seq);
  article.tabIndex = -1;
  const sender = message.sender || "未知发件人";
  const avatar = element("span", "message-avatar", Array.from(sender)[0]);
  avatar.setAttribute("aria-hidden", "true");
  const main = element("div", "message-main");
  const meta = element("header", "message-meta");
  meta.append(element("strong", "", sender), timeLabel(message));
  const contents = element("div", "contents");
  if (message.quote) {
    const { quote } = message;
    const canJump = safeSequence(quote.seq);
    const card = canJump ? button("quote-card") : element("div", "quote-card");
    const heading = canJump && quote.sender ? `引用 · ${quote.sender}` : "引用";
    card.append(element("strong", "", heading), element("span", "", canJump ? quote.text || "查看已保存的原文" : "原文不可用"));
    if (canJump) {
      card.dataset.quote = String(quote.seq);
      card.setAttribute("aria-label", `${heading}，查看原文`);
    }
    contents.append(card);
  }
  if (message.text) contents.append(element("p", "original", message.text));
  if (message.image) {
    const trigger = button("media-trigger");
    trigger.dataset.image = String(message.seq);
    trigger.setAttribute("aria-label", "放大群消息图片");
    const image = element("img");
    image.alt = "群消息图片";
    image.loading = "lazy";
    const missing = element("span", "", "图片不可用");
    missing.hidden = true;
    image.addEventListener("error", () => {
      image.hidden = true;
      missing.hidden = false;
      trigger.disabled = true;
    }, { once: true });
    image.src = mediaUrl(view, message.seq, "preview");
    trigger.append(image, missing);
    contents.append(trigger);
  }
  if (!contents.children.length) contents.append(element("span", "", "无可显示的原文"));
  main.append(meta, contents);
  article.append(avatar, main);
  return article;
}

function renderMessages(view, anchor = null) {
  const focused = document.activeElement;
  const focusedSeq = focused?.closest?.("[data-seq]")?.dataset.seq;
  const focusedAction = focused?.dataset?.quote ? "[data-quote]" : focused?.dataset?.image ? "[data-image]" : null;
  const existing = new Map(Array.from(messageList.querySelectorAll("[data-seq]")).map((node) => [node.dataset.seq, node]));
  const fragment = document.createDocumentFragment();
  let previousDay = "";
  for (const message of view.messages) {
    const date = asDate(message.timestamp);
    const day = date ? calendar.format(date) : "日期未知";
    if (previousDay !== day) {
      fragment.append(element("p", "divider", day));
      previousDay = day;
    }
    if (message.seq === view.firstUnread) fragment.append(element("p", "divider unread", "以下是新消息"));
    const prior = existing.get(String(message.seq));
    fragment.append(prior && prior.dataset.group === view.id ? prior : makeArticle(view, message));
    fragment.lastElementChild.dataset.group = view.id;
  }
  messageList.replaceChildren(fragment);
  renderHistoryControls(view);
  if (anchor) restoreAnchor(anchor);
  view.scrollTop = timeline.scrollTop;
  if (focusedSeq) {
    const article = articleFor(focusedSeq);
    const focusTarget = focusedAction ? article?.querySelector(focusedAction) : article;
    (focusTarget || timeline).focus({ preventScroll: true });
  }
}

async function openGroup(id, retry = false) {
  if (!groupFor(id)) return;
  if (state.active?.id === id && !retry) {
    if (narrow.matches) {
      setGroupsOpen(false);
      byId("roomName").focus();
    }
    return;
  }
  const view = { id, messages: [], busy: "initial", ready: false, newCount: 0, scrollTop: 0, tip: 0 };
  state.active = view;
  composing = false;
  byId("chatRoom").hidden = false;
  byId("emptyRoom").hidden = true;
  byId("imageInput").value = "";
  renderRoomHeading();
  renderDirectory();
  renderMessages(view);
  renderComposer(true);
  if (!localReadOnly) void loadDraft(draftFor(id), view);
  if (narrow.matches) setGroupsOpen(false);
  if (!retry) byId("roomName").focus({ preventScroll: true });
  try {
    let page = await messagesPage(id);
    if (state.active !== view) return;
    const firstUnread = page.first_unread;
    let messages = normalizePage(page);
    if (safeSequence(firstUnread) && !messages.some((message) => message.seq === firstUnread)) {
      page = await messagesPage(id, { around: firstUnread });
      if (state.active !== view) return;
      messages = normalizePage(page);
    }
    replaceWindow(view, page, messages);
    view.firstUnread = firstUnread;
    view.tip = Math.max(tail(view), view.hasNewer ? (groupFor(id)?.latest_seq || 0) : 0);
    view.ready = true;
    renderMessages(view);
    if (!view.firstUnread || !positionMessage(view.firstUnread)) goBottom(view);
    view.scrollTop = timeline.scrollTop;
    void markRead(view, tail(view));
  } catch (error) {
    if (state.active !== view) return;
    if (error.code === "group_unavailable" || error.status === 403) closeGroup("该贸易群不可用。");
    else view.error = "暂时无法读取已保存的消息。";
  } finally {
    view.busy = null;
    if (state.active === view) {
      renderHistoryControls(view);
      renderComposer();
    }
  }
}

async function markRead(view, sequence) {
  if (!safeSequence(sequence) || state.active !== view || !viewingConversation()) return;
  if (localReadOnly) {
    readThrough.set(view.id, Math.max(sequence, readThrough.get(view.id) || 0));
    renderDirectory();
    return;
  }
  view.readTarget = Math.max(sequence, view.readTarget || 0);
  const target = view.readTarget;
  if (view.reading || target <= (readThrough.get(view.id) || 0)) return;
  view.reading = true;
  try {
    await jsonRequest("/api/trade-inbox/read", { group: view.id, through: target });
    readThrough.set(view.id, Math.max(target, readThrough.get(view.id) || 0));
    renderDirectory();
  } catch {
    return;
  } finally {
    view.reading = false;
  }
  if (view.readTarget > target) void markRead(view, view.readTarget);
}

async function loadOlder(view) {
  if (view.busy) return;
  if (!view.ready) { void openGroup(view.id, true); return; }
  if (!view.hasOlder || !view.messages.length) return;
  view.busy = "older";
  view.error = "";
  const loadButton = byId("loadOlder");
  renderHistoryControls(view);
  try {
    const page = await messagesPage(view.id, { before: view.messages[0].seq });
    if (state.active !== view) return;
    const anchor = captureAnchor();
    const older = normalizePage(page).filter((message) => message.seq < view.messages[0].seq);
    view.messages = [...older, ...view.messages];
    view.hasOlder = Boolean(page.has_older && older.length);
    const moveFocus = document.activeElement === loadButton;
    renderMessages(view, anchor);
    if (moveFocus && loadButton.hidden) timeline.focus({ preventScroll: true });
  } catch {
    view.error = "更早消息暂时无法读取，可以再次查看。";
  } finally {
    view.busy = null;
    if (state.active === view) renderHistoryControls(view);
  }
}

async function pollMessages(view) {
  if (!viewingConversation() || view.busy || !groupFor(view.id)) return;
  const detached = view.hasNewer && !view.streaming;
  const cursor = detached ? view.tip : tail(view);
  const latestSequence = groupFor(view.id)?.latest_seq;
  if (safeSequence(latestSequence) && latestSequence <= cursor) {
    if (!detached && atBottom() && !view.back) void markRead(view, tail(view));
    return;
  }
  view.busy = "poll";
  try {
    const page = await messagesPage(view.id, cursor ? { after: cursor } : {});
    if (state.active !== view || !viewingConversation()) return;
    const newer = normalizePage(page).filter((message) => message.seq > cursor);
    if (!newer.length) return;
    const follow = !view.back && !detached && atBottom() && !overlay.open;
    if (!follow) view.newCount += newer.filter((message) => message.seq > view.tip).length;
    view.tip = Math.max(view.tip, newer.at(-1).seq);
    if (!detached) {
      const anchor = captureAnchor();
      view.messages.push(...newer);
      view.hasNewer = Boolean(page.has_newer);
      view.streaming = view.hasNewer;
      if (!cursor) view.hasOlder = Boolean(page.has_older);
      renderMessages(view, anchor);
      if (follow) goBottom(view);
    }
  } catch (error) {
    if (state.active === view && (error.code === "group_unavailable" || error.status === 403)) closeGroup("该贸易群不可用。");
  } finally {
    view.busy = null;
    if (state.active === view) renderHistoryControls(view);
  }
}

async function goLatest(view) {
  if (view.busy) return;
  const target = groupFor(view.id)?.latest_seq;
  const needsPage = view.hasNewer || safeSequence(target) && target > tail(view);
  view.busy = "latest";
  view.error = "";
  renderHistoryControls(view);
  try {
    if (needsPage) {
      if (safeSequence(target)) {
        const page = await messagesPage(view.id, { around: target });
        if (state.active !== view) return;
        replaceWindow(view, page);
      }
      while (view.hasNewer) {
        const page = await messagesPage(view.id, { after: tail(view) });
        if (state.active !== view) return;
        const newer = normalizePage(page).filter((message) => message.seq > tail(view));
        if (!newer.length) break;
        view.messages = [...view.messages, ...newer];
        view.hasNewer = Boolean(page.has_newer);
      }
    }
    view.back = null;
    view.streaming = false;
    view.tip = Math.max(view.tip, tail(view));
    renderMessages(view);
    goBottom(view);
    timeline.focus({ preventScroll: true });
  } catch {
    view.error = "最新消息暂时无法读取，可以再试一次。";
  } finally {
    view.busy = null;
    if (state.active === view) renderHistoryControls(view);
  }
}

async function jumpToQuote(view, trigger) {
  if (view.busy) return;
  const source = Number(trigger.closest("[data-seq]").dataset.seq);
  const destination = Number(trigger.dataset.quote);
  if (!safeSequence(destination)) return;
  view.busy = "quote";
  view.error = "";
  const back = { source, anchor: captureAnchor(), previous: view.back };
  try {
    if (!articleFor(destination)) {
      const page = await messagesPage(view.id, { around: destination });
      if (state.active !== view) return;
      const messages = normalizePage(page);
      if (!messages.some((message) => message.seq === destination)) {
        trigger.replaceWith(element("div", "quote-card", "引用原文不可用"));
        articleFor(source)?.focus({ preventScroll: true });
        return;
      }
      back.window = { messages: view.messages, hasOlder: view.hasOlder, hasNewer: view.hasNewer, streaming: view.streaming };
      replaceWindow(view, page, messages);
      view.streaming = false;
    }
    view.back = back;
    renderMessages(view);
    positionMessage(destination, true);
    view.scrollTop = timeline.scrollTop;
  } catch (error) {
    if (state.active !== view) return;
    if (error.status === 404) {
      trigger.replaceWith(element("div", "quote-card", "引用原文不可用"));
      articleFor(source)?.focus({ preventScroll: true });
    } else {
      openOverlay("暂时无法读取引用原文", element("p", "", "可以关闭此提示，在当前消息中再次尝试。"), () => trigger);
    }
  } finally {
    view.busy = null;
    if (state.active === view) renderHistoryControls(view);
  }
}

function returnToQuote(view) {
  if (!view.back || view.busy) return;
  const { source, anchor, previous, window: originalWindow } = view.back;
  if (originalWindow) Object.assign(view, originalWindow);
  view.back = previous;
  renderMessages(view, anchor);
  const original = articleFor(source);
  (original?.querySelector("[data-quote]") || original || timeline).focus({ preventScroll: true });
}

function openOverlay(title, contents, restore) {
  restoreOverlayFocus = restore;
  setText(byId("overlayTitle"), title);
  byId("overlayBody").replaceChildren(contents);
  overlay.showModal();
  byId("closeOverlay").focus();
}

function imageOverlay(title, url, restore) {
  const contents = element("div");
  const image = element("img");
  image.alt = title;
  const status = element("p", "", "正在读取图片…");
  status.setAttribute("role", "status");
  image.hidden = true;
  image.addEventListener("load", () => { status.hidden = true; image.hidden = false; }, { once: true });
  image.addEventListener("error", () => { setText(status, "图片不可用"); }, { once: true });
  image.src = url;
  contents.append(status, image);
  openOverlay(title, contents, restore);
}

function showRoomName(trigger) {
  const group = groupFor(state.active?.id);
  if (!group) return;
  const groupName = element("div");
  groupName.append(element("p", "", group.name));
  if (groupDetail(group)) groupName.append(element("p", "", groupDetail(group)));
  openOverlay("当前贸易群", groupName, () => trigger);
}

function showConnection(which, trigger) {
  const connection = state[which];
  const status = connectionState(connection);
  const details = element("div");
  const lines = which === "wecom" ? [
    status === "online" ? "企微通道已连接。"
      : status === "offline" ? "企微通道断开。可回看已保存消息，暂不可发送。"
        : "企微状态未确认，暂不可发送。",
    connection.can_send === true ? "人工回复仍须手动发起。" : "草稿会保留，不会在恢复后自动发送。",
  ] : [
    status === "online" ? "工作台交接链路已连接。"
      : status === "offline" ? "工作台断开，同步和任务派发可能延迟。" : "暂不能确认工作台同步和任务派发状态。",
    "工作台状态不影响可用的企微收发。",
  ];
  if (which === "workbench" && Number.isInteger(connection.queued) && Number.isInteger(connection.attention)) {
    lines.push(`待同步 ${connection.queued} 条 · 待检查 ${connection.attention} 条`);
  }
  details.append(...lines.map((line) => element("p", "", line)));
  openOverlay(which === "wecom" ? "企微通道" : "工作台连接", details, () => trigger);
}

function draftFor(id) {
  const key = JSON.stringify([state.draftScope, id]);
  if (!drafts.has(key)) drafts.set(key, { key, scope: state.draftScope, text: "", attachments: [], expanded: false,
    sending: false, uncertain: [], feedback: null, loaded: false, storageError: false });
  return drafts.get(key);
}

function openDraftDatabase() {
  draftDatabase ??= new Promise((resolve, reject) => {
    const request = indexedDB.open("scrm-trade-inbox", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("drafts");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("draft_storage_blocked"));
  });
  return draftDatabase;
}

async function draftStorage(key, value) {
  const database = await openDraftDatabase();
  return new Promise((resolve, reject) => {
    const transaction = database.transaction("drafts", value === undefined ? "readonly" : "readwrite");
    const store = transaction.objectStore("drafts");
    const request = value === undefined ? store.get(key) : store.put(value, key);
    transaction.oncomplete = () => resolve(request.result);
    transaction.onabort = () => reject(transaction.error);
  });
}

async function loadDraft(draft, view) {
  if (!draft.scope || draft.loaded) return;
  try {
    const saved = await draftStorage(draft.key);
    if (draft.loaded) return;
    if (saved) {
      draft.text = saved.text;
      draft.attachments = saved.files.map((file) => ({ file, url: URL.createObjectURL(file) }));
      draft.uncertain = saved.uncertain.map(({ kind, index }) => ({ kind, index,
        attachment: kind === "image" ? draft.attachments[index] : null }));
      draft.feedback = saved.feedback;
    }
    draft.loaded = true;
  } catch {
    draft.storageError = true;
  }
  if (state.active === view) renderComposer(true);
}

async function saveDraft(draft, uncertain = draft.uncertain, feedback = draft.feedback) {
  try {
    await draftStorage(draft.key, { text: draft.text, files: draft.attachments.map(({ file }) => file), feedback,
      uncertain: uncertain.map(({ kind, attachment }) => ({ kind, index: draft.attachments.indexOf(attachment) })) });
    draft.storageError = false;
    return true;
  } catch {
    draft.storageError = true;
    return false;
  }
}

function persistDraft(draft) {
  void saveDraft(draft).then(() => {
    if (state.active && draftFor(state.active.id) === draft) renderComposer();
  });
}

function draftLocked(draft) {
  return !draft.loaded || draft.sending || draft.uncertain.length > 0;
}

function sendAvailability(view, draft) {
  if (!draft.scope) return "无法确认草稿所属的登录人员与会话";
  if (draft.storageError) return "无法保存草稿或提交状态，请检查浏览器存储";
  if (!draft.loaded) return "正在读取本地草稿…";
  if (!view.ready || !groupFor(view.id)) return "群消息未就绪，暂不可发送";
  const status = connectionState(state.wecom);
  if (status === "offline") return "企微断开，草稿会保留";
  if (status !== "online") return "企微状态待确认，暂不可发送";
  if (state.wecom.can_send !== true) return "当前执行通道未开放发送";
  if (Number.isInteger(state.limits.text_length) && Array.from(draft.text).length > state.limits.text_length) {
    return `文字超过 ${state.limits.text_length} 字，缩短后可发送`;
  }
  return "";
}

function resetTextarea(draft) {
  if (reply.value !== draft.text) reply.value = draft.text;
  reply.classList.toggle("expanded", draft.expanded);
  byId("expandReply").setAttribute("aria-expanded", String(draft.expanded));
  setText(byId("expandReply").lastElementChild, draft.expanded ? "收起输入" : "展开输入");
}

function renderComposer(sync = false) {
  if (localReadOnly || !state.active) return;
  const draft = draftFor(state.active.id);
  if (sync) {
    resetTextarea(draft);
    renderAttachments(draft);
  }
  const unavailable = sendAvailability(state.active, draft);
  const locked = draftLocked(draft);
  reply.readOnly = locked;
  byId("attach").disabled = locked;
  for (const remove of byId("attachments").querySelectorAll("[data-remove]")) remove.disabled = locked;
  byId("send").disabled = Boolean(locked || unavailable || (!draft.text.trim() && !draft.attachments.length));
  setText(byId("send").lastElementChild, draft.sending ? "提交中" : "发送");
  setText(byId("composeNote"), draft.sending ? "正在向原群提交…"
    : draft.uncertain.length ? "核对提交结果前不能再次发送" : unavailable || "Enter 换行 · Ctrl+Enter 发送");
  byId("composeFeedback").hidden = !draft.feedback;
  byId("composeFeedback").dataset.tone = draft.feedback?.tone || "";
  setText(byId("feedbackText"), draft.feedback?.text || "");
  byId("reviewSend").hidden = !draft.uncertain.length;
}

function renderAttachments(draft) {
  const list = byId("attachments");
  list.hidden = draft.attachments.length === 0;
  const fragment = document.createDocumentFragment();
  for (const [index, item] of draft.attachments.entries()) {
    const holder = element("span", "attachment");
    const preview = button("utility");
    preview.dataset.preview = String(index);
    preview.title = item.file.name;
    preview.setAttribute("aria-label", `预览图片：${item.file.name}`);
    const thumb = element("img");
    thumb.alt = "";
    thumb.src = item.url;
    preview.append(thumb, element("span", "", item.file.name));
    const remove = button("utility");
    remove.dataset.remove = String(index);
    remove.setAttribute("aria-label", `删除图片：${item.file.name}`);
    remove.append(icon("close"));
    holder.append(preview, remove);
    fragment.append(holder);
  }
  list.replaceChildren(fragment);
}

function addAttachments(files, group = state.active?.id) {
  if (!group || !groupFor(group)) return;
  const draft = draftFor(group);
  if (draftLocked(draft)) return;
  let issue = "";
  for (const file of files) {
    if (Number.isInteger(state.limits.images) && draft.attachments.length >= state.limits.images) {
      issue = `当前最多可添加 ${state.limits.images} 张图片。`;
      break;
    }
    if (!file.size || !(/^image\/(jpeg|png|gif|webp|(?:x-)?bmp|x-ms-bmp)$/i.test(file.type) || (!file.type && /\.(jpe?g|png|gif|webp|bmp)$/i.test(file.name)))) {
      issue = "请添加非空的 JPEG、PNG、GIF、WebP 或 BMP 图片。";
      continue;
    }
    if (Number.isInteger(state.limits.image_bytes) && file.size > state.limits.image_bytes) {
      issue = "有图片超过通道允许的单张大小，未添加。";
      continue;
    }
    draft.attachments.push({ file, url: URL.createObjectURL(file) });
  }
  draft.feedback = issue ? { tone: "error", text: issue } : null;
  persistDraft(draft);
  if (state.active?.id === group) renderComposer(true);
}

function removeAttachments(draft, items) {
  draft.attachments = draft.attachments.filter((item) => {
    if (!items.includes(item)) return true;
    URL.revokeObjectURL(item.url);
    return false;
  });
}

function fileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(String(reader.result).split(",", 2)[1]), { once: true });
    reader.addEventListener("error", reject, { once: true });
    reader.readAsDataURL(file);
  });
}

function summarizeParts(draft, parts, expected) {
  const submitted = [];
  const failed = [];
  const uncertain = [];
  for (const item of expected) {
    const matches = Array.isArray(parts) ? parts.filter((part) => part?.kind === item.kind && part?.index === item.index) : [];
    if (matches.length === 1 && matches[0].status === "submitted") submitted.push(item);
    else if (matches.length === 1 && matches[0].status === "failed") failed.push(item);
    else uncertain.push(item);
  }
  if (submitted.some((item) => item.kind === "text")) draft.text = "";
  removeAttachments(draft, submitted.flatMap((item) => item.attachment ? [item.attachment] : []));
  draft.uncertain = uncertain;
  const notes = [];
  if (submitted.length) notes.push(`${submitted.length} 项已提交（不代表送达）。`);
  if (failed.length) notes.push(`${failed.length} 项未提交，已保留在草稿。`);
  if (uncertain.length) notes.push(`${uncertain.length} 项结果不明，请先去企微原群核对。`);
  draft.feedback = { tone: uncertain.length ? "warning" : failed.length ? "error" : "success", text: notes.join("") };
}

async function sendReply(view) {
  const draft = draftFor(view.id);
  const text = draft.text.trim() ? draft.text : "";
  const attachments = [...draft.attachments];
  if (draftLocked(draft) || sendAvailability(view, draft) || (!text && !attachments.length)) return;
  const expected = attachments.map((attachment, index) => ({ kind: "image", index, attachment }));
  if (text) expected.unshift({ kind: "text", index: 0 });
  draft.sending = true;
  draft.feedback = null;
  if (document.activeElement === byId("send")) reply.focus({ preventScroll: true });
  renderComposer();
  let attempted = false;
  let pendingSaved = false;
  const target = groupFor(view.id)?.name || view.id;
  try {
    const images = await Promise.all(attachments.map(async ({ file }) => ({ name: file.name, base64: await fileBase64(file) })));
    const unavailable = sendAvailability(view, draft);
    if (unavailable) {
      draft.feedback = { tone: "warning", text: `${unavailable}，草稿未提交。` };
      return;
    }
    const pendingFeedback = { tone: "warning", text: "页面上次未确认提交结果，请先去企微原群核对。" };
    pendingSaved = await saveDraft(draft, expected, pendingFeedback);
    if (!pendingSaved) return;
    if (state.draftScope !== draft.scope) return;
    attempted = true;
    const response = await jsonRequest("/api/trade-inbox/reply", { group: view.id, draft_scope: draft.scope, text, images });
    summarizeParts(draft, response.group === view.id ? response.parts : null, expected);
    draft.feedback.text = `目标：${target}。${draft.feedback.text}`;
    void refreshDirectory();
  } catch (error) {
    const known = Object.hasOwn(preflightErrors, error.code) ? preflightErrors[error.code] : null;
    const rejected = known && known[0] === error.status ? known[1] : null;
    if (!attempted || rejected || error.status === 401) {
      draft.feedback = { tone: "error", text: rejected || "无法准备回复内容，草稿未提交。" };
      if (error.code === "wecom_offline" || error.code === "reply_not_enabled") {
        state.wecom.can_send = false;
        if (error.code === "wecom_offline") state.wecom.state = "offline";
        renderConnections();
      }
    } else {
      summarizeParts(draft, null, expected);
    }
  } finally {
    if (pendingSaved) await saveDraft(draft);
    draft.sending = false;
    if (state.active && draftFor(state.active.id) === draft) renderComposer(true);
  }
}

function reviewUncertain(view) {
  const draft = draftFor(view.id);
  if (!draft.uncertain.length) return;
  const form = element("form");
  form.append(element("p", "", "请在企微原群逐项核对。只在确认未提交时保留该项；这里不会自动重发。"));
  for (const [index, item] of draft.uncertain.entries()) {
    const fieldset = element("fieldset");
    fieldset.append(element("legend", "", item.kind === "text" ? "文字回复" : `图片：${item.attachment.file.name}`));
    for (const [value, text] of [["seen", "已在企微群看到，移出草稿"], ["not_submitted", "已确认未提交，保留草稿"]]) {
      const label = element("label");
      const input = element("input");
      input.type = "radio";
      input.name = `part-${index}`;
      input.value = value;
      input.required = true;
      label.append(input, element("span", "", text));
      fieldset.append(label);
    }
    form.append(fieldset);
  }
  const confirm = element("button", "primary", "确认核对结果");
  confirm.type = "submit";
  form.append(confirm);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const decisions = new FormData(form);
    const seen = draft.uncertain.filter((item, index) => decisions.get(`part-${index}`) === "seen");
    if (seen.some((item) => item.kind === "text")) draft.text = "";
    removeAttachments(draft, seen.flatMap((item) => item.attachment ? [item.attachment] : []));
    draft.uncertain = [];
    draft.feedback = { tone: "success", text: "已记录人工核对结果，没有自动重发。" };
    persistDraft(draft);
    if (state.active === view) renderComposer(true);
    restoreOverlayFocus = () => reply;
    overlay.close();
  });
  openOverlay("先在企微原群核对", form, () => byId("reviewSend"));
}

byId("groupList").addEventListener("click", (event) => {
  const row = event.target.closest("[data-group]");
  if (row) void openGroup(row.dataset.group);
});
byId("groupSearch").addEventListener("input", renderDirectory);
byId("allGroups").addEventListener("click", () => { state.filter = "all"; renderDirectory(); });
byId("unreadGroups").addEventListener("click", () => { state.filter = "unread"; renderDirectory(); });
byId("retryDirectory").addEventListener("click", refreshDirectory);
byId("openGroups").addEventListener("click", () => setGroupsOpen(true, true));
byId("closeGroups").addEventListener("click", () => setGroupsOpen(false, true));
byId("roomName").addEventListener("click", (event) => showRoomName(event.currentTarget));
byId("targetGroup").addEventListener("click", (event) => showRoomName(event.currentTarget));
byId("wecomStatus").addEventListener("click", (event) => showConnection("wecom", event.currentTarget));
byId("workbenchStatus").addEventListener("click", (event) => showConnection("workbench", event.currentTarget));
narrow.addEventListener("change", () => setGroupsOpen(!state.active, true));
byId("closeOverlay").addEventListener("click", () => overlay.close());
overlay.addEventListener("close", () => {
  const target = restoreOverlayFocus?.();
  restoreOverlayFocus = null;
  if (target?.isConnected && target.getClientRects().length && !target.disabled) target.focus({ preventScroll: true });
});

timeline.addEventListener("scroll", () => {
  const view = state.active;
  if (!view?.ready) return;
  const previous = view.scrollTop;
  view.scrollTop = timeline.scrollTop;
  if (view.busy || overlay.open) return;
  if (atBottom() && !view.back && !view.hasNewer) {
    view.newCount = 0;
    void markRead(view, tail(view));
  } else if (view.hasOlder && view.scrollTop < previous && view.scrollTop < 28) {
    void loadOlder(view);
  }
  renderHistoryControls(view);
});
byId("loadOlder").addEventListener("click", () => { if (state.active) void loadOlder(state.active); });
byId("latest").addEventListener("click", () => { if (state.active) void goLatest(state.active); });
byId("returnQuote").addEventListener("click", () => { if (state.active) returnToQuote(state.active); });
messageList.addEventListener("click", (event) => {
  const view = state.active;
  if (!view) return;
  const quote = event.target.closest("[data-quote]");
  if (quote) { void jumpToQuote(view, quote); return; }
  const image = event.target.closest("[data-image]");
  if (image) imageOverlay("群消息图片", mediaUrl(view, image.dataset.image, "full"), () => image);
});

byId("expandReply").addEventListener("click", () => {
  if (!state.active) return;
  const draft = draftFor(state.active.id);
  const anchor = captureAnchor();
  const follow = atBottom() && !state.active.back;
  draft.expanded = !draft.expanded;
  resetTextarea(draft);
  if (follow) timeline.scrollTop = timeline.scrollHeight;
  else restoreAnchor(anchor);
  reply.focus({ preventScroll: true });
});
reply.addEventListener("input", () => {
  if (!state.active) return;
  const draft = draftFor(state.active.id);
  if (!draftLocked(draft)) {
    draft.text = reply.value;
    persistDraft(draft);
  }
  renderComposer();
});
reply.addEventListener("compositionstart", () => { composing = true; });
reply.addEventListener("compositionend", () => { composing = false; });
reply.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || !event.ctrlKey || event.isComposing || event.keyCode === 229 || composing) return;
  event.preventDefault();
  if (!event.repeat && !byId("send").disabled) byId("replyForm").requestSubmit();
});
reply.addEventListener("paste", (event) => {
  const images = Array.from(event.clipboardData?.items || []).filter((item) => item.kind === "file" && item.type.startsWith("image/"))
    .map((item) => item.getAsFile()).filter(Boolean);
  if (images.length) { event.preventDefault(); addAttachments(images); }
});
byId("attach").addEventListener("click", () => {
  pickerGroup = { id: state.active?.id, scope: state.draftScope };
  byId("imageInput").click();
});
byId("imageInput").addEventListener("cancel", () => { pickerGroup = null; });
byId("imageInput").addEventListener("change", (event) => {
  if (pickerGroup?.scope === state.draftScope) addAttachments(event.target.files, pickerGroup.id);
  pickerGroup = null;
  event.target.value = "";
});
byId("attachments").addEventListener("click", (event) => {
  if (!state.active) return;
  const draft = draftFor(state.active.id);
  const preview = event.target.closest("[data-preview]");
  const remove = event.target.closest("[data-remove]");
  if (preview) {
    const index = Number(preview.dataset.preview);
    const item = draft.attachments[index];
    if (item) imageOverlay(item.file.name, item.url, () => byId("attachments").querySelector(`[data-preview="${index}"]`));
  } else if (remove && !draftLocked(draft)) {
    const index = Number(remove.dataset.remove);
    removeAttachments(draft, [draft.attachments[index]]);
    persistDraft(draft);
    renderComposer(true);
    const neighbor = Math.min(index, draft.attachments.length - 1);
    (byId("attachments").querySelector(`[data-remove="${neighbor}"]`) || reply).focus({ preventScroll: true });
  }
});
byId("replyForm").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!localReadOnly && state.active && !composing) void sendReply(state.active);
});
byId("reviewSend").addEventListener("click", () => { if (state.active) reviewUncertain(state.active); });

if (localReadOnly) {
  setText(byId("emptyDescription"), "本机只读 · 可以查看原文、图片和引用，不会发送消息。");
}
setGroupsOpen(true);
window.addEventListener("online", refreshDirectory);
document.addEventListener("visibilitychange", () => { if (!document.hidden) void refreshDirectory(); });
window.setInterval(() => { if (!document.hidden) void refreshDirectory(); }, 4000);
void refreshDirectory();
