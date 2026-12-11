# -*- coding: utf-8 -*-
"""离线验收：群成员实况（11040 实测名单）同步、缺席退群与成员映射对账。"""
from __future__ import annotations

import unittest

from integrations.group_invite_sync import sync_group_members as core


class SyntheticFeishu:
    """内存版飞书多维表格后端，记录 fields 为内部表示（datetime 毫秒、number 数字）。"""

    def __init__(self, rows=None):
        self.rows = [{"record_id": row["record_id"], "fields": dict(row["fields"])}
                     for row in (rows or [])]
        self.updated = []

    def all_records(self):
        return ([{"record_id": row["record_id"], "fields": dict(row["fields"])}
                 for row in self.rows], {})

    def batch_create(self, rows):
        ids = []
        for row in rows:
            max_num = max((int(item["record_id"][3:]) for item in self.rows
                           if item["record_id"][:3] == "rec"
                           and item["record_id"][3:].isdigit()), default=0)
            record_id = f"rec{max_num + 1}"
            ids.append(record_id)
            self.rows.append({"record_id": record_id, "fields": dict(row)})
        return ids

    def batch_update(self, rows, *, include_nulls=False):
        for record_id, fields in rows:
            for row in self.rows:
                if row["record_id"] != record_id:
                    continue
                for name, value in fields.items():
                    if not include_nulls and value is None:
                        continue
                    if value is None:
                        row["fields"].pop(name, None)
                    else:
                        row["fields"][name] = value
                break
        self.updated.extend(rows)


def group_source(conv="R:123", name="测试群", internal=None):
    return {"群名称": name, "conversation_id": conv,
            "internal_user_ids": set(internal or [])}


def member(user_id, nickname="", *, inviter="", join_time=None, admin=0,
           room_nickname="", join_scene="3"):
    return {"user_id": user_id, "username": nickname, "realname": "", "nickname": "",
            "invite_user_id": inviter, "join_scene": join_scene,
            "join_time": join_time, "is_admin": admin, "room_nickname": room_nickname}


def source(name, members, ok=True):
    return {"name": name, "room_raw": members, "room_ok": ok}


class RosterRowTests(unittest.TestCase):
    def test_member_row_fields(self):
        group = group_source(internal={"1688"})
        row = core.roster_member_row(
            member("u1", "张三", inviter="1688", join_time=1700000000),
            group, "大麦", internal_user_ids=group["internal_user_ids"], now_ms=1000)
        self.assertEqual(row["微信昵称"], "张三")
        self.assertEqual(row["微信 user_id"], "u1")
        self.assertEqual(row["邀请人类型"], "内部员工")
        self.assertEqual(row["入群时间"], 1700000000 * 1000)
        self.assertEqual(row["在群状态"], "在群")
        self.assertEqual(row["缺席轮数"], 0)
        self.assertEqual(row["核实账号"], "大麦")
        self.assertEqual(row["成员身份"], "商户")

    def test_inviter_types(self):
        group = group_source(internal={"1688"})
        self.assertEqual(
            core.roster_member_row(member("u1", "甲", inviter="888"),
                                   group, "大麦", internal_user_ids=group["internal_user_ids"],
                                   now_ms=1000)["邀请人类型"], "群成员")
        self.assertEqual(
            core.roster_member_row(member("u1", "甲"),
                                   group, "大麦", internal_user_ids=group["internal_user_ids"],
                                   now_ms=1000)["邀请人类型"], "未知")

    def test_member_identity_from_nicknames(self):
        group = group_source()
        nicknames = {"张三", "侠客联盟.交易顾问"}
        self.assertEqual(core.roster_member_row(
            member("u1", "张三"), group, "大麦",
            internal_user_ids=group["internal_user_ids"],
            internal_nicknames=nicknames, now_ms=1000)["成员身份"], "内部员工")
        self.assertEqual(core.roster_member_row(
            member("u2", "李四", room_nickname="侠客联盟.交易顾问"), group, "大麦",
            internal_user_ids=group["internal_user_ids"],
            internal_nicknames=nicknames, now_ms=1000)["成员身份"], "内部员工")
        self.assertEqual(core.roster_member_row(
            member("u3", "王五"), group, "大麦",
            internal_user_ids=group["internal_user_ids"],
            internal_nicknames=nicknames, now_ms=1000)["成员身份"], "商户")

    def test_join_time_string_and_missing(self):
        group = group_source()
        row = core.roster_member_row(member("u1", "甲", join_time="1700000000"),
                                     group, "大麦", internal_user_ids=group["internal_user_ids"],
                                     now_ms=1000)
        self.assertEqual(row["入群时间"], 1700000000 * 1000)
        row = core.roster_member_row(member("u1", "甲"), group, "大麦",
                                     internal_user_ids=group["internal_user_ids"], now_ms=1000)
        self.assertIsNone(row["入群时间"])

    def test_no_user_id_skipped_and_placeholder_nickname(self):
        group = group_source()
        self.assertIsNone(core.roster_member_row(member("", "甲"), group, "大麦",
                                                 internal_user_ids=group["internal_user_ids"],
                                                 now_ms=1000))
        row = core.roster_member_row(member("u1", ""), group, "大麦",
                                     internal_user_ids=group["internal_user_ids"], now_ms=1000)
        self.assertEqual(row["微信昵称"], "未设置昵称")

    def test_link_cell_formats(self):
        self.assertEqual(core.cell_value("关联拉人记录",
                                         ["rec1", {"id": "rec2"}], {}),
                         ["rec1", "rec2"])
        self.assertEqual(core.cli_cell("关联拉人记录", ["rec1"]), [{"id": "rec1"}])
        self.assertEqual(core.coerce_read_value("关联拉人记录",
                                                [{"id": "rec1"}, "rec2"]),
                         ["rec1", "rec2"])


class RosterPhaseTests(unittest.TestCase):
    def test_internal_nicknames_expand_inviter_ids(self):
        roster = SyntheticFeishu()
        main = SyntheticFeishu()
        group = group_source()
        sources = [source("大麦", [member("u1", "boni"),
                                   member("u2", "张三", inviter="u1"),
                                   member("u3", "李四", inviter="u9")])]
        core.run_roster_phase(roster, main, [(group, sources)], absence_rounds=3,
                              internal_nicknames={"boni"})
        rows = {row["fields"]["微信 user_id"]: row["fields"] for row in roster.rows}
        self.assertEqual(rows["u1"]["成员身份"], "内部员工")
        self.assertEqual(rows["u1"]["邀请人类型"], "未知")
        self.assertEqual(rows["u2"]["成员身份"], "商户")
        self.assertEqual(rows["u2"]["邀请人类型"], "内部员工")
        self.assertEqual(rows["u3"]["成员身份"], "商户")
        self.assertEqual(rows["u3"]["邀请人类型"], "群成员")

    def test_recompute_inviter_type_when_list_changes(self):
        roster = SyntheticFeishu([
            {"record_id": "rec1", "fields": {
                "微信昵称": "张三", "微信 user_id": "u2", "来源群ID": "R:123",
                "群名称": "测试群", "在群状态": "在群", "缺席轮数": 0,
                "核实账号": "大麦", "最近核实账号": "大麦",
                "邀请人 user_id": "u1", "邀请人类型": "群成员",
                "成员身份": "商户"}}])
        main = SyntheticFeishu()
        group = group_source()
        sources = [source("大麦", [member("u1", "boni"),
                                   member("u2", "张三", inviter="u1")])]
        core.run_roster_phase(roster, main, [(group, sources)], absence_rounds=3,
                              internal_nicknames={"boni"})
        row = next(r for r in roster.rows if r["fields"]["微信 user_id"] == "u2")["fields"]
        self.assertEqual(row["邀请人类型"], "内部员工")
        self.assertEqual(row["成员身份"], "商户")

    def test_lifecycle_create_absence_rejoin(self):
        roster = SyntheticFeishu()
        main = SyntheticFeishu()
        group = group_source()
        rounds = [
            [source("大麦", [member("u1", "张三"), member("u2", "李四")])],
            [source("大麦", [member("u1", "张三")])],
            [source("大麦", [member("u1", "张三")])],
            [source("大麦", [member("u1", "张三")])],
            [source("大麦", [member("u1", "张三"), member("u2", "李四")])],
        ]
        stats = core.run_roster_phase(roster, main, [(group, rounds[0])],
                                      absence_rounds=3)
        self.assertEqual(stats["created"], 2)
        self.assertEqual({row["fields"]["在群状态"] for row in roster.rows}, {"在群"})

        stats = core.run_roster_phase(roster, main, [(group, rounds[1])], absence_rounds=3)
        u2 = next(row for row in roster.rows
                  if row["fields"]["微信 user_id"] == "u2")
        self.assertEqual(u2["fields"]["缺席轮数"], 1)
        self.assertEqual(u2["fields"]["在群状态"], "在群")
        self.assertIsNotNone(u2["fields"]["离开群时间"])

        core.run_roster_phase(roster, main, [(group, rounds[2])], absence_rounds=3)
        self.assertEqual(u2["fields"]["缺席轮数"], 2)
        stats = core.run_roster_phase(roster, main, [(group, rounds[3])], absence_rounds=3)
        self.assertEqual(u2["fields"]["缺席轮数"], 3)
        self.assertEqual(u2["fields"]["在群状态"], "已退群")
        self.assertEqual(stats["left_group"], 1)

        stats = core.run_roster_phase(roster, main, [(group, rounds[4])], absence_rounds=3)
        self.assertEqual(u2["fields"]["在群状态"], "在群")
        self.assertEqual(u2["fields"]["缺席轮数"], 0)
        self.assertNotIn("离开群时间", u2["fields"])
        self.assertEqual(stats["rejoined"], 1)

    def test_absence_only_counted_by_verifying_account(self):
        roster = SyntheticFeishu([
            {"record_id": "rec1", "fields": {
                "微信昵称": "张三", "微信 user_id": "u1", "来源群ID": "R:123",
                "群名称": "测试群", "在群状态": "在群", "缺席轮数": 0,
                "核实账号": "大麦", "最近核实账号": "大麦"}}])
        main = SyntheticFeishu()
        group = group_source()
        # 本轮只有小麦成功扫描且未看到 u1：大麦缺席不计
        core.run_roster_phase(roster, main,
                              [(group, [source("大麦", [], ok=False),
                                        source("小麦", [member("u2", "李四")])])],
                              absence_rounds=3)
        row = roster.rows[0]["fields"]
        self.assertEqual(row["缺席轮数"], 0)
        # 大麦成功扫描且未看到 u1：缺席 1
        core.run_roster_phase(roster, main,
                              [(group, [source("大麦", [member("u2", "李四")])])],
                              absence_rounds=3)
        self.assertEqual(roster.rows[0]["fields"]["缺席轮数"], 1)

    def test_first_write_wins_across_accounts(self):
        roster = SyntheticFeishu()
        main = SyntheticFeishu()
        group = group_source()
        sources = [source("大麦", [member("u1", "张三", room_nickname="群昵称A")]),
                   source("小麦", [member("u1", "张三", room_nickname="群昵称B")])]
        core.run_roster_phase(roster, main, [(group, sources)], absence_rounds=3)
        self.assertEqual(len(roster.rows), 1)
        row = roster.rows[0]["fields"]
        self.assertEqual(row["核实账号"], "大麦")
        self.assertEqual(row["WeLing 群内昵称"], "群昵称A")

    def test_internal_ids_merge_account_probes(self):
        entry = {"internal_user_ids": {"1688extra"}}
        accounts = [{"name": "大麦", "ok": True, "user_id": "1688damai"},
                    {"name": "小麦", "ok": True, "user_id": "1688xiaomai"},
                    {"name": "离线机", "ok": False, "user_id": "1688offline"}]
        ids = core.internal_user_ids_for(entry, accounts)
        self.assertEqual(ids, {"1688extra", "1688damai", "1688xiaomai"})


class ReconciliationTests(unittest.TestCase):
    def test_reconcile_links_and_status(self):
        roster = SyntheticFeishu([
            {"record_id": "rec3", "fields": {
                "微信昵称": "王五", "微信 user_id": "u3", "来源群ID": "R:123",
                "群名称": "测试群", "在群状态": "已退群", "缺席轮数": 3,
                "核实账号": "大麦", "最近核实账号": "大麦"}}])
        main = SyntheticFeishu([
            {"record_id": "m1", "fields": {
                "微信昵称": "张三", "微信 user_id": "u1", "来源群ID": "R:123",
                "拉人状态": "待确认", "是否已退群": True}},
            {"record_id": "m2", "fields": {
                "微信昵称": "李四", "微信 user_id": "", "来源群ID": "R:123",
                "拉人状态": "待拉取"}},
            {"record_id": "m3", "fields": {
                "微信昵称": "王五", "微信 user_id": "u3", "来源群ID": "R:123",
                "拉人状态": "已在群", "是否已退群": False}},
        ])
        group = group_source()
        sources = [source("大麦", [member("u1", "张三"), member("u2", "李四"),
                                   member("u4", "赵六")])]
        stats = core.run_roster_phase(roster, main, [(group, sources)],
                                      absence_rounds=3)
        self.assertEqual(stats["linked"], 3)
        self.assertEqual(stats["outside_mapping"], 1)
        self.assertGreaterEqual(stats["mapping_status_updates"], 2)

        roster_rows = {row["fields"]["微信 user_id"]: row["fields"] for row in roster.rows}
        self.assertEqual(roster_rows["u1"]["对账状态"], "已关联拉人记录")
        self.assertEqual(roster_rows["u1"]["关联拉人记录"], ["m1"])
        self.assertEqual(roster_rows["u2"]["关联拉人记录"], ["m2"])
        self.assertEqual(roster_rows["u3"]["对账状态"], "已关联拉人记录")
        self.assertEqual(roster_rows["u4"]["对账状态"], "拉人表外成员")

        main_rows = {row["record_id"]: row["fields"] for row in main.rows}
        self.assertEqual(main_rows["m1"]["拉人状态"], "已在群")
        self.assertIs(main_rows["m1"]["是否已退群"], False)
        self.assertNotIn("拉人失败原因", main_rows["m1"])
        self.assertEqual(main_rows["m1"]["实况关联"], ["rec4"])
        self.assertEqual(main_rows["m2"]["拉人状态"], "已在群")
        self.assertIs(main_rows["m3"]["是否已退群"], True)


if __name__ == "__main__":
    unittest.main()
