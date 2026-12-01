"""Offline chat, role switching, and persistent snapshot rendering checks."""
import pytest

from tests.test_trade_sandbox_links import DOM, NODE, run_browser_check


pytestmark = pytest.mark.skipif(NODE is None, reason="Node is required for offline browser checks")


CHAT_DOM = DOM + r"""
Object.defineProperty(TestNode.prototype, 'classList', {get() {
  const target = this;
  return {
    toggle(name, force) {
      const classes = new Set((target.className || '').split(/\s+/).filter(Boolean));
      const enabled = force === undefined ? !classes.has(name) : force;
      if (enabled) classes.add(name); else classes.delete(name);
      target.className = [...classes].join(' ');
      return enabled;
    },
    contains(name) { return (target.className || '').split(/\s+/).includes(name); }
  };
}});
Object.assign(TestNode.prototype, {scrollTop:0, scrollHeight:400, clientHeight:400, offsetTop:0, offsetHeight:40});
const merchants = ['M01', 'M02', 'M03', 'M04', 'M05'];
document.querySelectorAll = (selector) => selector === '[data-sender]' ? merchants.map((merchant) => {
  const button = get('identity-' + merchant); button.dataset.sender = merchant; return button;
}) : [];
let page = context;
vm.runInContext(fs.readFileSync(web + '/sandbox.js', 'utf8'), page);
const evaluate = (script) => vm.runInContext(script, page);
const read = (script) => JSON.parse(JSON.stringify(evaluate(script)));
const textOf = (target) => [target.textContent || '', ...(target.children || []).map(textOf)].join(' ');
const descendants = (target) => [target, ...(target.children || []).flatMap(descendants)];
const cards = () => get('chat-timeline').children.filter((item) => item.dataset?.messageKey);
const keys = () => cards().map((item) => item.dataset.messageKey);
const fire = (target, name) => { assert.equal(typeof target.events[name], 'function', name); return target.events[name]({target}); };
const batch = (identifier, merchant, conversation, at, text, state = 'processed') => ({
  id:identifier, type:'wechat.message', sender_id:merchant, conversation_id:conversation,
  group_id:conversation.startsWith('DM/') ? '' : conversation, state, created_at:at, updated_at:at,
  quiet_at:at + 30, events:[{event_id:'event-' + identifier, type:'wechat.message', sender_id:merchant,
    conversation_id:conversation, direction:'in', occurred_at:at, content:{text, media:[]}}]
});
const message = (key, merchant, conversation, at, text, state = 'confirmed') => ({
  action_key:key, at, synthetic:true, payload:{merchant_id:merchant, conversation_id:conversation, text},
  receipt:{state, synthetic:true, receiver_visible:false, recipient_read:false}
});
const action = (key, merchant, conversation, state = 'confirmed') => ({
  action_key:key, kind:'message', state, payload:{merchant_id:merchant, conversation_id:conversation}
});
const demand = (identifier, merchant, conversation) => ({
  id:identifier, merchant_id:merchant, buyer_id:merchant, conversation_id:conversation,
  group_id:conversation, state:'active', filters:{model:'15 Pro', condition:'靓机', price_max:3000},
  quantity:5, completed_quantity:0, condition_version:1
});
const publication = (identifier, merchant, conversation, state = 'linked') => ({
  id:identifier, merchant_id:merchant, conversation_id:conversation, group_id:conversation, state,
  filters:{model:'15 Pro', condition:'靓机'}, quantity:2, quoted_price:2800, product_ids:['product-' + identifier]
});
const makeState = () => ({
  run_id:'chat-current', scope, business_time:200, real_time:900, clock_frozen:false,
  fixture:{identity:Object.fromEntries(merchants.flatMap((merchant) => [[merchant, merchant], ['wx-' + merchant, merchant]])),
    permissions:Object.fromEntries(merchants.map((merchant) => [merchant, merchant === 'M05' ? ['G02'] : ['G01']])), inbox:[]},
  business:{batches:[], demands:[], publications:[], issues:[], clarifications:[], actions:[]}, trace:[], model_requests:0
});
function show(state, merchant = get('sender').value || 'M01', conversation = get('conversation').value || 'G01') {
  get('sender').value = merchant; get('conversation').value = conversation;
  evaluate('snapshot = ' + JSON.stringify(state) + '; render();');
}
function reload() {
  nodes.clear();
  page = vm.createContext({document, Node:TestNode, console, URL, URLSearchParams, FormData, Blob,
    setTimeout, setInterval:() => {}, navigator:{}, fetch:context.fetch});
  vm.runInContext(fs.readFileSync(web + '/sandbox-links.js', 'utf8'), page);
  vm.runInContext(fs.readFileSync(web + '/sandbox.js', 'utf8'), page);
}
"""


def test_group_chat_preserves_each_seller_and_deduplicates_stable_message_ids():
    run_browser_check(CHAT_DOM + r"""
const state = makeState();
const first = batch('seller-first', 'wx-M03', 'G01', 103, 'M03 出15 Pro，货号P-A，2800元');
const second = batch('seller-second', 'M04', 'G01', 101, 'M04 出15 Pro，货号P-B，2800元');
const stale = JSON.parse(JSON.stringify(first)); stale.id = 'stale-copy'; stale.state = 'waiting'; stale.updated_at = 90;
state.business.batches = [first, batch('other-group', 'M05', 'G02', 99, '其他群消息'), second, stale];
state.business.actions = [action('reply-first', 'M03', 'G01'), action('reply-second', 'M04', 'G01')];
const firstReply = message('reply-first', 'M03', 'G01', 104, '已核验M03的P-A');
state.fixture.inbox = [firstReply, message('reply-second', 'M04', 'G01', 102, '已核验M04的P-B'), firstReply];
state.business.demands = [demand('demand-buyer-one', 'M01', 'G01'), demand('demand-buyer-two', 'M02', 'G01')];
state.business.publications = [publication('publication-first', 'M03', 'G01'), publication('publication-second', 'M04', 'G01', 'price_conflict'), publication('publication-other', 'M05', 'G02')];
show(state, 'M03', 'G01');
assert.deepEqual(read('conversationTimeline("G01").map(({key, merchant, state}) => ({key, merchant, state}))'), [
  {key:'in:event-seller-second', merchant:'M04', state:'processed'},
  {key:'out:reply-second', merchant:'M04', state:'confirmed'},
  {key:'in:event-seller-first', merchant:'M03', state:'processed'},
  {key:'out:reply-first', merchant:'M03', state:'confirmed'}
]);
assert.equal(cards().length, 4);
assert.deepEqual(cards().filter((card) => card.classList.contains('current-merchant')).map((card) => card.dataset.messageKey), ['in:event-seller-first']);
const sidebar = textOf(get('conversation-items'));
for (const identifier of ['publication-first', 'publication-second', 'demand-buyer-one', 'demand-buyer-two']) assert.ok(sidebar.includes(identifier), identifier);
assert.equal(sidebar.includes('publication-other'), false);
const tracked = descendants(get('conversation-items')).filter((item) => item.tag === 'article');
const firstPublication = tracked.find((item) => textOf(item).includes('publication-first'));
const secondPublication = tracked.find((item) => textOf(item).includes('publication-second'));
assert.ok(textOf(firstPublication).includes('M03')); assert.ok(textOf(firstPublication).includes('已关联'));
assert.equal(textOf(firstPublication).includes('价格待更正'), false);
assert.ok(textOf(secondPublication).includes('M04')); assert.ok(textOf(secondPublication).includes('价格待更正'));
fire(get('identity-M04'), 'click');
assert.equal(get('sender').value, 'M04'); assert.equal(get('conversation').value, 'G01');
assert.deepEqual(cards().filter((card) => card.classList.contains('current-merchant')).map((card) => card.dataset.messageKey), ['in:event-seller-second']);
show(state);
assert.equal(cards().length, 4); assert.equal(new Set(keys()).size, 4);
assert.equal(requests.some((path) => path !== '/api/session'), false);
""")


def test_role_switch_preserves_group_and_separates_private_conversations_and_drafts():
    run_browser_check(CHAT_DOM + r"""
const state = makeState();
state.business.batches = [batch('buyer-private', 'M01', 'DM/M01', 101, '买家私聊原文'), batch('seller-private', 'M03', 'DM/M03', 102, '卖家私聊原文')];
state.fixture.inbox = [message('buyer-answer', 'M01', 'DM/M01', 103, '买家私聊答复'), message('seller-answer', 'M03', 'DM/M03', 104, '卖家私聊答复')];
state.business.demands = [demand('buyer-origin-group', 'M01', 'G01'), demand('other-buyer-origin', 'M02', 'G01')];
state.business.publications = [publication('seller-origin-group', 'M03', 'G01')];
show(state, 'M01', 'G01');
get('message-text').value = 'M01群聊草稿'; get('event-id').value = 'draft-buyer-group';
get('sender').value = 'M03'; fire(get('sender'), 'change');
assert.equal(get('conversation').value, 'G01'); assert.equal(get('message-text').value, ''); assert.equal(get('event-id').value, '');
get('message-text').value = 'M03群聊草稿';
get('sender').value = 'M01'; fire(get('sender'), 'change');
assert.equal(get('message-text').value, 'M01群聊草稿'); assert.equal(get('event-id').value, 'draft-buyer-group');
get('conversation').value = 'DM/M01'; fire(get('conversation'), 'change');
assert.equal(get('message-text').value, '');
get('message-text').value = 'M01私聊草稿'; get('event-id').value = 'draft-buyer-private';
get('sender').value = 'M03'; fire(get('sender'), 'change');
assert.equal(get('conversation').value, 'DM/M03'); assert.equal(get('private-option').value, 'DM/M03');
assert.equal(get('message-text').value, ''); assert.equal(get('event-id').value, '');
assert.ok(textOf(get('chat-timeline')).includes('卖家私聊原文'));
assert.ok(textOf(get('chat-timeline')).includes('卖家私聊答复'));
assert.equal(textOf(get('chat-timeline')).includes('买家私聊'), false);
assert.ok(textOf(get('conversation-items')).includes('seller-origin-group'));
assert.equal(textOf(get('conversation-items')).includes('other-buyer-origin'), false);
get('message-text').value = 'M03私聊草稿';
get('sender').value = 'M01'; fire(get('sender'), 'change');
assert.equal(get('conversation').value, 'DM/M01');
assert.equal(get('message-text').value, 'M01私聊草稿'); assert.equal(get('event-id').value, 'draft-buyer-private');
assert.ok(textOf(get('chat-timeline')).includes('买家私聊答复'));
assert.equal(textOf(get('chat-timeline')).includes('卖家私聊'), false);
assert.ok(textOf(get('conversation-items')).includes('buyer-origin-group'));
assert.equal(textOf(get('conversation-items')).includes('other-buyer-origin'), false);
get('conversation').value = 'G01'; fire(get('conversation'), 'change');
assert.equal(get('message-text').value, 'M01群聊草稿');
state.business.demands[0].result_id = 'buyer-result';
state.business.batches.push(batch('buyer-group-link', 'M01', 'G01', 105, '查看货源 ' + canonical));
state.fixture.inbox.push(message('buyer-result', 'M01', 'G01', 106, '查看 https://sandbox.invalid/results/buyer-result'));
show(state, 'M02', 'G01');
evaluate('globalThis.openedResults = []; openResult = (identifier, viewer) => openedResults.push({identifier, viewer});');
const buyerReply = cards().find((card) => card.dataset.messageKey === 'out:buyer-result');
const replyButton = descendants(buyerReply).find((item) => item.tag === 'button' && item.textContent === '查看当前结果');
fire(replyButton, 'click');
const buyerMatter = descendants(get('conversation-items')).find((item) => item.tag === 'article' && textOf(item).includes('buyer-origin-group'));
const matchButton = descendants(buyerMatter).find((item) => item.tag === 'button' && item.textContent === '查看匹配');
fire(matchButton, 'click');
assert.deepEqual(read('openedResults'), [{identifier:'buyer-result', viewer:'M02'}, {identifier:'buyer-result', viewer:'M02'}]);
const productAnchors = descendants(get('chat-timeline')).filter((item) => item.tag === 'a');
assert.equal(productAnchors.length, 1); assert.equal(productAnchors[0].href, '/sandbox/goods/' + scope + '/P-A,P-B?viewer=M02');
assert.equal(requests.some((path) => path !== '/api/session'), false);
""")


def test_server_snapshot_refresh_and_page_reload_restore_chat_without_old_scope_records():
    run_browser_check(CHAT_DOM + r"""
const state = makeState();
state.business.batches = [batch('waiting-buy', 'M01', 'G01', 100, '服务端已保存的求购', 'waiting'), batch('processed-sell', 'M03', 'G01', 101, '服务端已保存的卖货')];
state.fixture.inbox = [message('saved-answer', 'M03', 'G01', 102, '服务端已保存的答复')];
state.business.demands = [demand('saved-demand', 'M01', 'G01')];
state.business.publications = [publication('saved-publication', 'M03', 'G01')];
show(state, 'M01', 'G01');
const initialKeys = keys();
show(JSON.parse(JSON.stringify(state)));
assert.deepEqual(keys(), initialKeys); assert.ok(textOf(get('chat-status')).includes('等待'));
state.business.batches[0].state = 'processed';
state.fixture.inbox.push(message('new-answer', 'M01', 'G01', 103, '处理后的新答复'));
show(state);
const persistedKeys = keys(); assert.equal(persistedKeys.length, 4);
reload(); show(JSON.parse(JSON.stringify(state)), 'M01', 'G01');
assert.deepEqual(keys(), persistedKeys);
for (const text of ['服务端已保存的求购', '服务端已保存的卖货', '服务端已保存的答复', '处理后的新答复']) assert.ok(textOf(get('chat-timeline')).includes(text), text);
assert.ok(textOf(get('conversation-items')).includes('saved-demand'));
assert.ok(textOf(get('conversation-items')).includes('saved-publication'));
assert.equal(read('scenarioSteps.length'), 0);
get('message-text').value = '旧运行未发草稿';
const next = makeState(); next.run_id = 'chat-next'; next.scope = 'e2e-' + 'b'.repeat(24);
next.business.batches = [batch('next-message', 'M01', 'G01', 105, '新运行消息')];
show(next);
assert.deepEqual(keys(), ['in:event-next-message']); assert.equal(get('message-text').value, '');
assert.equal(textOf(get('chat-timeline')).includes('服务端已保存'), false);
assert.equal(textOf(get('conversation-items')).includes('saved-demand'), false);
assert.equal(textOf(get('conversation-items')).includes('saved-publication'), false);
assert.equal(requests.some((path) => path !== '/api/session'), false);
""")


def test_uncertain_actions_keep_pending_labels_and_never_duplicate_applied_messages():
    run_browser_check(CHAT_DOM + r"""
const state = makeState();
state.business.batches = [batch('source', 'M01', 'G01', 100, '求购原文')];
state.business.actions = [action('uncertain', 'M01', 'G01', 'unknown'), action('queued-only', 'M01', 'G01', 'queued'), action('blocked-only', 'M01', 'G01', 'blocked')];
const applied = message('uncertain', 'M01', 'G01', 101, '已经产生的合成副作用');
state.fixture.inbox = [applied, JSON.parse(JSON.stringify(applied))];
show(state, 'M01', 'G01');
assert.deepEqual(keys(), ['in:event-source', 'out:uncertain']);
assert.deepEqual(read('conversationTimeline("G01").filter((entry) => entry.direction === "out").map(({state}) => state)'), ['unknown']);
const uncertainCard = cards().find((card) => card.dataset.messageKey === 'out:uncertain');
assert.ok(textOf(uncertainCard).includes('结果待核实'));
assert.equal(textOf(uncertainCard).includes('已核对合成回执'), false);
assert.ok(textOf(get('chat-status')).includes('2 条系统动作尚无合成收件记录'));
assert.equal(cards().some((card) => ['out:queued-only', 'out:blocked-only'].includes(card.dataset.messageKey)), false);
show(JSON.parse(JSON.stringify(state))); assert.equal(cards().length, 2);
state.business.actions[0].state = 'confirmed';
show(state);
assert.deepEqual(keys(), ['in:event-source', 'out:uncertain']);
assert.ok(textOf(cards()[1]).includes('已核对合成回执'));
assert.equal(textOf(cards()[1]).includes('结果待核实'), false);
assert.equal(requests.some((path) => path !== '/api/session'), false);
""")
