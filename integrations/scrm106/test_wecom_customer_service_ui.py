"""Contract checks for the dashboard's responsive settings UI."""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path
from unittest import mock


def _dashboard_style() -> str:
    source_path = Path(__file__).with_name("wecom_customer_service_demo.py")
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    assignment = next(
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "DASHBOARD_HTML" for target in node.targets)
    )
    assert isinstance(assignment.value, ast.Constant)
    assert isinstance(assignment.value.value, str)
    match = re.search(r"<style>(.*?)</style>", assignment.value.value, re.S)
    assert match
    return match.group(1)


def _dashboard_html() -> str:
    source_path = Path(__file__).with_name("wecom_customer_service_demo.py")
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    assignment = next(
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "DASHBOARD_HTML" for target in node.targets)
    )
    assert isinstance(assignment.value, ast.Constant)
    assert isinstance(assignment.value.value, str)
    return assignment.value.value


def test_runtime_summary_wraps_long_status_without_overflow():
    style = _dashboard_style()
    child_rule = re.search(r"\.runtime-summary\s*>\s*div:first-child\s*\{([^}]*)\}", style, re.S)
    meta_rule = re.search(r"\.runtime-summary\s+\.meta\s*\{([^}]*)\}", style, re.S)
    assert child_rule and "min-width: 0" in child_rule.group(1)
    assert meta_rule and re.search(
        r"overflow-wrap\s*:\s*anywhere|word-break\s*:\s*break-word", meta_rule.group(1)
    )


def test_runtime_summary_stacks_controls_on_small_screens():
    style = _dashboard_style()
    mobile_start = style.index("@media (max-width: 620px)")
    mobile_end = style.index(".proactive-monitor", mobile_start)
    mobile_rule = style[mobile_start:mobile_end]
    assert ".runtime-summary" in mobile_rule
    assert "flex-direction: column" in mobile_rule


def test_responsive_workbench_ui_contract_is_present():
    html = _dashboard_html()
    for marker in (
        'id="layoutModeControl"',
        'data-layout-mode="wide"',
        'class="mobile-view-tabs"',
        'class="messages-tools"',
        'id="messageSearch"',
        'id="imageLightbox"',
    ):
        assert marker in html


def test_pick_all_groups_button_is_scoped_to_pick_delivery():
    html = _dashboard_html()
    for marker in (
        'id="pickAllGroupsBtn"',
        'id="pickAllGroupsStatus"',
        'allow_all_accessible_groups: true',
        '普通群聊自动回复白名单不会改变',
        '$("pickAllGroupsBtn").addEventListener',
    ):
        assert marker in html


def test_conversation_filters_are_wired_and_message_pane_can_scroll():
    html = _dashboard_html()
    assert "conversationFilter = \"all\"" in html
    assert "data-conversation-filter" in html
    assert "conversationFilter === \"pending\"" in html
    assert "node.addEventListener(\"click\", () =>" in html
    style = _dashboard_style()
    assert ".chat-pane > .messages" in style
    assert "overflow-y: scroll" in style
    assert "min-height: 0" in style


def test_focus_mode_uses_the_class_written_by_the_layout_controller():
    style = _dashboard_style()
    assert "body.layout-focus .app" in style
    assert "body.layout-focus .conversation-pane" in style
    assert "body.layout-mode-focus" not in style


def test_pending_review_panel_loads_both_actionable_ai_draft_states():
    html = _dashboard_html()
    assert 'status: "reviewable"' in html
    source = Path(__file__).with_name("wecom_customer_service_demo.py").read_text(encoding="utf-8")
    assert "r.status IN ('pending_review', 'suggested')" in source


def test_image_retry_loop_rechecks_failed_downloads_after_service_recovery():
    import wecom_customer_service_demo as app

    class StopAfterOneRetry:
        calls = 0

        def wait(self, _seconds):
            self.calls += 1
            return self.calls > 1

    stop_event = StopAfterOneRetry()
    with mock.patch.object(app, "schedule_pending_image_persists", return_value=1) as retry:
        app.image_persist_retry_loop(stop_event, interval_seconds=5)

    retry.assert_called_once_with()


def test_image_recognition_requests_cache_first_media_variant():
    source = Path(__file__).with_name("wecom_customer_service_demo.py").read_text(encoding="utf-8")
    assert 'downloaded = fetch_message_media(message_id, variant="recognition")' in source


def test_workbench_exposes_recognition_summary_and_completed_status():
    html = _dashboard_html()
    assert "识图摘要" in html
    assert "item.image_summary" in html
    assert "latest.recognition_status" in html
    assert "latest.recognized" in html


def test_focus_mode_uses_wide_single_scroll_workbench_layout():
    style = _dashboard_style()
    assert "width: min(calc(100% - 32px), 1120px)" in style
    assert "body.layout-focus #currentTitle" in style
    assert "body.layout-focus .pending-panel" in style
    assert "body.layout-focus .manual-reply textarea" in style


def test_workbench_header_height_variable_is_declared_for_app_height():
    style = _dashboard_style()
    assert "--workbench-header-height: 64px" in style
    assert "height: calc(100dvh - var(--workbench-header-height))" in style
    assert "\n+\n" not in style


def test_live_polling_skips_unchanged_message_and_record_renders():
    html = _dashboard_html()
    assert "messagesPayloadSignature" in html
    assert "recordsPayloadSignature" in html
    assert "if (nextSignature === messagesPayloadSignature) return;" in html
    assert "if (nextSignature === recordsPayloadSignature) return;" in html


def test_live_polling_skips_unchanged_pending_review_render():
    html = _dashboard_html()
    assert "pendingPayloadSignature" in html
    assert "if (nextSignature === pendingPayloadSignature)" in html


def test_pending_review_sync_clears_only_its_own_stale_auto_fill():
    html = _dashboard_html()
    function = html.split("    function syncLatestAiDraftToManualReply() {", 1)[1].split(
        "    function renderPendingReviews()", 1
    )[0]
    node = shutil.which("node")
    assert node, "Node.js is required to verify the dashboard draft synchronizer"
    script = """
const assert = require('node:assert/strict');
const input = {value: '', dataset: {}, dispatchEvent() {}};
const $ = () => input;
const setManualReplyCollapsed = () => {};
let aiDraftAutoValue = '';
let currentPendingRecords = [{id: 1, reply_content: 'old draft'}];
""" + "function syncLatestAiDraftToManualReply() {" + function + """
syncLatestAiDraftToManualReply();
assert.equal(input.value, 'old draft');
input.value = 'operator edit';
currentPendingRecords = [{id: 2, reply_content: 'new draft'}];
syncLatestAiDraftToManualReply();
assert.equal(input.value, 'operator edit');
currentPendingRecords = [];
syncLatestAiDraftToManualReply();
assert.equal(input.value, 'operator edit');
input.value = aiDraftAutoValue;
syncLatestAiDraftToManualReply();
assert.equal(input.value, '');
assert.equal(input.dataset.aiDraftRecordId, undefined);
currentPendingRecords = [{id: 3, reply_content: 'current draft'}];
syncLatestAiDraftToManualReply();
assert.equal(input.value, 'current draft');
currentPendingRecords = [{id: 4, reply_content: 'latest draft'}];
syncLatestAiDraftToManualReply();
assert.equal(input.value, 'latest draft');
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_member_sync_keeps_progress_and_result_visible_in_member_panel():
    html = _dashboard_html()
    for marker in (
        'id="membersSyncStatus"',
        'role="status"',
        'aria-live="polite"',
        'button.textContent = "同步中…"',
        'status.textContent = result.ok ? `已同步群成员：${result.updated || 0} 个`',
    ):
        assert marker in html

    function = html.split("    async function syncMembers() {", 1)[1].split(
        "    function addInternalSender", 1
    )[0]
    node = shutil.which("node")
    assert node, "Node.js is required to verify the dashboard member synchronizer"
    script = """
const assert = require('node:assert/strict');
const button = {disabled: false, textContent: '同步成员'};
const status = {textContent: '', className: 'meta'};
const configHint = {textContent: ''};
const elements = {membersBtn: button, membersSyncStatus: status, configHint};
const $ = (id) => elements[id];
let currentId = 'R:test';
const conversations = [{conversation_id: currentId, conversation_type: 'group'}];
let resolveRequest;
let rejectRequest;
const api = (url, options) => {
  assert.match(url, /\\/members\\/refresh$/);
  assert.equal(options.method, 'POST');
  return new Promise((resolve, reject) => {
    resolveRequest = resolve;
    rejectRequest = reject;
  });
};
let loadMembersCalls = 0;
async function loadMembers() { loadMembersCalls += 1; }
""" + "async function syncMembers() {" + function + """
(async () => {
  const success = syncMembers();
  assert.equal(button.disabled, true);
  assert.equal(button.textContent, '同步中…');
  assert.equal(status.textContent, '正在从微灵读取群成员…');
  resolveRequest({ok: true, updated: 12});
  await success;
  assert.equal(button.disabled, false);
  assert.equal(button.textContent, '同步成员');
  assert.equal(status.textContent, '已同步群成员：12 个');
  assert.equal(configHint.textContent, status.textContent);
  assert.equal(loadMembersCalls, 1);

  const failure = syncMembers();
  rejectRequest(new Error('微灵超时'));
  await failure;
  assert.equal(button.disabled, false);
  assert.equal(status.textContent, '群成员同步失败：微灵超时');
  assert.equal(configHint.textContent, status.textContent);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

def test_conversation_list_only_rebuilds_changed_markup():
    html = _dashboard_html()
    assert "conversationListMarkup" in html
    assert "if (nextMarkup === conversationListMarkup) return;" in html


def test_conversation_list_render_preserves_scroll_position():
    html = _dashboard_html()
    assert "const previousScrollTop = conversationList.scrollTop;" in html
    assert "conversationList.scrollTop = previousScrollTop;" in html


def test_reply_dock_reserves_most_of_the_workbench_for_messages():
    style = _dashboard_style()
    dock_rule = re.search(r"\.reply-dock\s*\{([^}]*)\}", style, re.S)
    assert dock_rule
    assert "grid-template-rows: minmax(0, 1fr)" in dock_rule.group(1)
    assert ".reply-dock > .reply-mode-panel.hidden" in style


def test_workbench_panes_and_reply_dock_are_resizable():
    html = _dashboard_html()
    style = _dashboard_style()
    for marker in (
        'id="leftPaneResizer"',
        'id="rightPaneResizer"',
        'id="replyDockResizer"',
        "function initializeWorkbenchResizers()",
        "--left-pane-width",
        "--right-pane-width",
        "--reply-dock-height",
        "scrm_workbench_left_width",
        "scrm_workbench_right_width",
        "scrm_workbench_reply_height",
    ):
        assert marker in html or marker in style
    assert "touch-action: none" in style
    assert "@media (max-width: 980px)" in style


def test_right_pane_is_closed_by_default_once_and_then_respects_user_choice():
    html = _dashboard_html()
    assert "scrm_layout_defaults_v2" in html
    assert 'localStorage.setItem(layoutCollapsedKey("right"), "1")' in html
    assert "initializeLayoutDefaults();" in html


def test_reply_dock_switches_between_ai_drafts_and_manual_reply():
    html = _dashboard_html()
    for marker in (
        'id="manualReplyPanel"',
        'id="manualReplyInput"',
        'function setReplyDockMode(mode, options = {})',
        'syncLatestAiDraftToManualReply()',
        'approveReview(latestPending.id)',
    ):
        assert marker in html
    assert 'class="reply-mode-tabs"' not in html
    assert 'AI 回复会自动填入，可直接修改后发送' in html
    assert 'id="pendingReviewPanel" class="pending-panel reply-mode-panel hidden"' in html
    assert 'id="manualToReviewBtn"' not in html


def test_conversation_search_includes_message_participants():
    html = _dashboard_html()
    assert "item.participant_names" in html


def test_image_preview_suppresses_redundant_placeholder_text():
    html = _dashboard_html()
    assert 'const visibleText = isImage && text.trim() === "[图片]" ? "" : text;' in html
    assert '${visibleText ? `<div class="message-text">${esc(visibleText)}</div>` : ""}' in html


def test_image_messages_do_not_reserve_template_or_fixed_ratio_whitespace():
    style = _dashboard_style()
    body_rules = re.findall(r"\.message\s+\.body\s*\{([^}]*)\}", style, re.S)
    text_rules = re.findall(r"\.message-text\s*\{([^}]*)\}", style, re.S)
    image_rules = re.findall(r"\.message-media\s+img\s*\{([^}]*)\}", style, re.S)

    assert body_rules and all("white-space: normal" in rule for rule in body_rules)
    assert text_rules and all("white-space: pre-wrap" in rule for rule in text_rules)
    assert image_rules and all("aspect-ratio" not in rule for rule in image_rules)
    assert all("max-height: 360px" in rule for rule in image_rules)
