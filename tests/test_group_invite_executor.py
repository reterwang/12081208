"""离线验收：自动拉人执行器选人、11060/11040 流程、状态回写与名额上限。"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integrations" / "group_invite_sync"))

from sync_group_members import HttpError, invite_status_update, run_group_invites  # noqa: E402


BASE_URL = "http://127.0.0.1:8060/api/client/ExecCommand"
ACCOUNT_SPEC = {"name": "本机汪威", "base_url": BASE_URL, "client_id": 2,
                "binding_user_id": "1688856455833132", "enabled": True}
RESOLVED = [{"name": "本机汪威", "base_url": BASE_URL, "client_id": 2,
             "ok": True, "error": "", "user_id": "1688856455833132", "username": "汪威"}]


class FakeFeishuTable:
    def __init__(self, records):
        self.records = list(records)
        self.updated = []
        self.created = []

    def all_records(self):
        return list(self.records), {}

    def batch_update(self, rows, *, include_nulls=False):
        self.updated.extend(rows)


class FakeWeLingClient:
    def __init__(self, shared, base_url, *, timeout=20, page_size=100):
        self.shared = shared

    def group_members(self, conversation_id, client_id):
        self.shared["member_requests"] += 1
        if self.shared.get("member_error"):
            raise HttpError(self.shared["member_error"])
        return list(self.shared["members"].get((client_id, conversation_id), []))

    def invite_members(self, user_ids, conversation_id, client_id):
        self.shared["invites"].append((list(user_ids), conversation_id, client_id))
        user_id = user_ids[0]
        if user_id in self.shared.get("invite_errors", {}):
            raise HttpError(self.shared["invite_errors"][user_id])
        self.shared["members"].setdefault((client_id, conversation_id), [])
        self.shared["members"][(client_id, conversation_id)].append({"user_id": user_id})
        return {"code": 200, "data": {"state": "completed", "task_id": "t-" + user_id}}


def fake_clients(shared):
    class Factory:
        def __call__(self, base_url, *, timeout=20, page_size=100):
            return FakeWeLingClient(shared, base_url, timeout=timeout, page_size=page_size)

    return Factory()


def group_config_row(conv="R:123"):
    return {"record_id": "g1", "fields": {"群名称": "111测试群", "微伴标签名": "侠客联盟麒麟贸易群-符合标准",
                                          "WeLing conversation_id": conv, "启用": True}}


def main_row(record_id, status="待拉取", conv="R:123", user_id="u1", account="本机汪威"):
    return {"record_id": record_id, "fields": {"微信昵称": "商户" + record_id,
                                               "拉人状态": status, "来源群ID": conv,
                                               "微信 user_id": user_id,
                                               "user_id来源账号": account}}


def run(config=None, *, dry_run=False, max_per_run=20, max_daily_remaining=100,
        main_rows=None, config_rows=None, shared=None):
    shared = shared if shared is not None else {}
    shared.setdefault("members", {})
    shared.setdefault("invites", [])
    shared.setdefault("member_requests", 0)
    main = FakeFeishuTable(main_rows or [])
    config_table = FakeFeishuTable(config_rows or [group_config_row()])
    with patch("sync_group_members.make_feishu_backend",
               side_effect=lambda settings, table_id: main if table_id == "tbld2T2a85tePs4c" else config_table), \
         patch("sync_group_members.resolve_weling_accounts", return_value=list(RESOLVED)), \
         patch("sync_group_members.WeLingClient", new=fake_clients(shared)):
        stats = run_group_invites(config or {"weiling_accounts": [ACCOUNT_SPEC]},
                                  dry_run=dry_run, max_per_run=max_per_run,
                                  max_daily_remaining=max_daily_remaining)
    return stats, main, shared


def test_dry_run_lists_plan_without_network():
    rows = [
        main_row("r1", user_id="u1"),
        main_row("r2", status="失败", user_id="u2"),
        main_row("r3", status="待确认", user_id="u3"),
        main_row("r4", status="已在群", user_id="u4"),
        main_row("r5", conv="R:999", user_id="u5"),
    ]
    stats, main, shared = run(dry_run=True, main_rows=rows)
    assert stats["candidates"] == 2
    assert stats["verify_candidates"] == 1
    assert len(stats["plan"]) == 3
    assert any("将执行 11060 拉人" in line for line in stats["plan"])
    assert any("待确认复核" in line for line in stats["plan"])
    assert shared["member_requests"] == 0
    assert shared["invites"] == []
    assert main.updated == []


def test_real_flow_verifies_and_writes_statuses():
    rows = [
        main_row("r1", user_id="u1"),
        main_row("r2", user_id="u2"),
        main_row("r3", user_id="u3"),
        main_row("r4", user_id="u4"),
        main_row("r5", status="待确认", user_id="u5"),
    ]
    shared = {"members": {(2, "R:123"): [{"user_id": "u1"}, {"user_id": "u5"}]},
              "invite_errors": {"u4": "该好友拒绝群邀请"}}
    stats, main, _ = run(main_rows=rows, shared=shared)
    assert stats["invite_calls"] == 3
    assert stats["already_in_group"] == 1
    assert stats["invited_ok"] == 2
    assert stats["pending_confirm"] == 0
    assert stats["failed"] == 1
    assert stats["verified_upgraded"] == 1
    written = {record_id: changes for record_id, changes in main.updated}
    assert written["r1"]["拉人状态"] == "已在群跳过"
    assert written["r2"]["拉人状态"] == "已在群"
    assert written["r4"]["拉人状态"] == "失败"
    assert "11060 拉人失败" in written["r4"]["拉人失败原因"]
    assert written["r5"]["拉人状态"] == "已在群"
    assert isinstance(written["r1"]["拉人时间"], int)
    assert isinstance(written["r4"]["拉人时间"], int)
    assert "拉人失败原因" not in written["r1"]


def test_pending_confirm_when_recheck_not_in_group():
    rows = [main_row("r1", user_id="u1")]
    shared = {"members": {(2, "R:123"): []}, "no_join": {"u1"},
              "member_requests": 0, "invites": []}

    class NoJoinClient(FakeWeLingClient):
        def invite_members(self, user_ids, conversation_id, client_id):
            self.shared["invites"].append((list(user_ids), conversation_id, client_id))
            return {"code": 200, "data": {"state": "completed", "task_id": "t-x"}}

    def factory(base_url, *, timeout=20, page_size=100):
        return NoJoinClient(shared, base_url, timeout=timeout, page_size=page_size)

    main = FakeFeishuTable(rows)
    config_table = FakeFeishuTable([group_config_row()])
    with patch("sync_group_members.make_feishu_backend",
               side_effect=lambda settings, table_id: main if table_id == "tbld2T2a85tePs4c" else config_table), \
         patch("sync_group_members.resolve_weling_accounts", return_value=list(RESOLVED)), \
         patch("sync_group_members.WeLingClient", new=factory):
        stats = run_group_invites({"weiling_accounts": [ACCOUNT_SPEC]},
                                  max_per_run=20, max_daily_remaining=100)
    assert stats["pending_confirm"] == 1
    assert stats["invited_ok"] == 0
    written = {record_id: changes for record_id, changes in main.updated}
    assert written["r1"]["拉人状态"] == "待确认"


def test_run_limit_caps_invites():
    rows = [main_row("r" + str(index), user_id="u" + str(index)) for index in range(1, 4)]
    stats, main, shared = run(main_rows=rows, max_per_run=2)
    assert stats["invite_calls"] == 2
    assert len(shared["invites"]) == 2
    written = {record_id: changes for record_id, changes in main.updated}
    assert len(written) == 2
    assert any("名额上限" in message for message in stats["errors"])


def test_daily_remaining_caps_invites():
    rows = [main_row("r" + str(index), user_id="u" + str(index)) for index in range(1, 4)]
    stats, main, shared = run(main_rows=rows, max_per_run=20, max_daily_remaining=1)
    assert stats["invite_calls"] == 1
    assert len(shared["invites"]) == 1


def test_invalid_conversation_skips_group():
    stats, main, shared = run(config_rows=[group_config_row(conv="conversation_id 待填写")])
    assert stats["candidates"] == 0
    assert any("R: 开头" in message for message in stats["errors"])
    assert shared["invites"] == []


def test_missing_account_and_user_id_mark_failed():
    rows = [
        main_row("r1", user_id=""),
        main_row("r2", account=""),
        main_row("r3", account="未配置账号"),
    ]
    stats, main, _ = run(main_rows=rows)
    written = {record_id: changes for record_id, changes in main.updated}
    assert written["r1"]["拉人状态"] == "失败"
    assert "user_id" in written["r1"]["拉人失败原因"]
    assert written["r2"]["拉人状态"] == "失败"
    assert written["r3"]["拉人状态"] == "失败"
    assert stats["invite_calls"] == 0


def test_retired_rows_are_never_invited():
    rows = [
        main_row("r1", user_id="u1"),
        main_row("r2", status="失败", user_id="u2"),
        main_row("r3", user_id="u3"),
    ]
    rows[1]["fields"]["是否已退群"] = True
    rows[2]["fields"]["是否已退群"] = True
    shared = {"members": {(2, "R:123"): []}}
    stats, main, _ = run(main_rows=rows, shared=shared)
    assert stats["skipped_retired"] == 2
    assert stats["invite_calls"] == 1
    written = {record_id: changes for record_id, changes in main.updated}
    assert "r2" not in written
    assert "r3" not in written
    assert written["r1"]["拉人状态"] == "已在群"


def test_dry_run_reports_retired_skips():
    rows = [main_row("r1", user_id="u1")]
    rows[0]["fields"]["是否已退群"] = True
    stats, main, shared = run(dry_run=True, main_rows=rows)
    assert stats["candidates"] == 0
    assert stats["skipped_retired"] == 1
    assert len(stats["plan"]) == 0
    assert shared["invites"] == []
    assert main.updated == []


def test_status_update_clears_reason_and_skips_noop():
    record = {"record_id": "r1", "fields": {"拉人状态": "失败", "拉人失败原因": "旧原因"}}
    record_id, changes = invite_status_update(record, "已在群", "", 1700000000000)
    assert record_id == "r1"
    assert changes["拉人状态"] == "已在群"
    assert changes["拉人失败原因"] is None
    assert changes["拉人时间"] == 1700000000000
    noop = {"record_id": "r2", "fields": {"拉人状态": "待拉取", "拉人失败原因": ""}}
    _, changes2 = invite_status_update(noop, "待拉取", "", 1700000000000)
    assert "拉人状态" not in changes2
