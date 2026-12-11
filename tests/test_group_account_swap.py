# -*- coding: utf-8 -*-
"""离线验收：商户换号记录回填、主表冻结/继承与拉人候选排除。"""
from __future__ import annotations

import unittest

from integrations.group_invite_sync import sync_group_members as core


class SyntheticFeishu:
    """内存版飞书多维表格后端，记录 fields 为内部表示。"""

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


class AccountSwapPhaseTests(unittest.TestCase):
    def test_swapped_away_helper(self):
        self.assertTrue(core.swapped_away({"换号指向": "张三数码新号#uB"}))
        self.assertFalse(core.swapped_away({"换号指向": ""}))
        self.assertFalse(core.swapped_away({}))

    def test_resolve_by_nicknames_and_mark_effective(self):
        swap = SyntheticFeishu([
            {"record_id": "s1", "fields": {
                "旧微信昵称": "张三数码", "新微信昵称": "张三数码新号",
                "状态": "待确认"}}])
        main = SyntheticFeishu([
            {"record_id": "m1", "fields": {
                "微信昵称": "张三数码", "微信 user_id": "uA", "拉人状态": "已在群"}},
            {"record_id": "m2", "fields": {
                "微信昵称": "张三数码新号", "微信 user_id": "uB", "拉人状态": "待拉取"}},
        ])
        stats = core.run_account_swap_phase(swap, main)
        self.assertEqual(stats["resolved"], 1)
        self.assertEqual(stats["old_marked"], 1)
        self.assertGreaterEqual(stats["new_inherited"], 2)
        swap_fields = swap.rows[0]["fields"]
        self.assertEqual(swap_fields["旧微信 user_id"], "uA")
        self.assertEqual(swap_fields["新微信 user_id"], "uB")
        self.assertEqual(swap_fields["状态"], "已生效")
        self.assertIsInstance(swap_fields["生效时间"], int)
        self.assertIn("uA", swap_fields["匹配说明"])
        self.assertIn("uB", swap_fields["匹配说明"])
        main_by_id = {row["record_id"]: row["fields"] for row in main.rows}
        self.assertEqual(main_by_id["m1"]["换号指向"], "张三数码新号#uB")
        self.assertEqual(main_by_id["m2"]["换号继承"], "张三数码#uA")
        self.assertEqual(main_by_id["m2"]["拉人状态"], "已在群")

    def test_partial_match_stays_pending(self):
        swap = SyntheticFeishu([
            {"record_id": "s1", "fields": {
                "旧微信昵称": "张三数码", "新微信昵称": "李四新号",
                "状态": "待确认"}}])
        main = SyntheticFeishu([
            {"record_id": "m1", "fields": {
                "微信昵称": "张三数码", "微信 user_id": "uA", "拉人状态": "已在群"}},
        ])
        stats = core.run_account_swap_phase(swap, main)
        self.assertEqual(stats["pending"], 1)
        swap_fields = swap.rows[0]["fields"]
        self.assertEqual(swap_fields["旧微信 user_id"], "uA")
        self.assertEqual(swap_fields["状态"], "待确认")
        self.assertIn("新号", swap_fields["匹配说明"])
        self.assertNotIn("换号指向", main.rows[0]["fields"])

    def test_ambiguous_nickname_stays_pending(self):
        swap = SyntheticFeishu([
            {"record_id": "s1", "fields": {
                "旧微信昵称": "张三数码", "新微信昵称": "李四新号",
                "状态": "待确认"}}])
        main = SyntheticFeishu([
            {"record_id": "m1", "fields": {"微信昵称": "张三数码", "微信 user_id": "uA"}},
            {"record_id": "m2", "fields": {"微信昵称": "张三数码", "微信 user_id": "uA2"}},
        ])
        stats = core.run_account_swap_phase(swap, main)
        self.assertEqual(stats["pending"], 1)
        swap_fields = swap.rows[0]["fields"]
        self.assertNotIn("旧微信 user_id", swap_fields)
        self.assertEqual(swap_fields["状态"], "待确认")

    def test_resolve_by_uid_when_nickname_changed(self):
        swap = SyntheticFeishu([
            {"record_id": "s1", "fields": {
                "旧微信昵称": "张三数码", "新微信昵称": "李四新号",
                "旧微信 user_id": "uA", "新微信 user_id": "uB",
                "状态": "待确认"}}])
        main = SyntheticFeishu([
            {"record_id": "m1", "fields": {
                "微信昵称": "张三数码改", "微信 user_id": "uA", "拉人状态": "待确认"}},
            {"record_id": "m2", "fields": {
                "微信昵称": "李四新号改", "微信 user_id": "uB", "拉人状态": "待拉取"}},
        ])
        stats = core.run_account_swap_phase(swap, main)
        self.assertEqual(stats["resolved"], 1)
        main_by_id = {row["record_id"]: row["fields"] for row in main.rows}
        self.assertEqual(main_by_id["m1"]["换号指向"], "李四新号#uB")
        self.assertEqual(main_by_id["m2"]["拉人状态"], "待确认")

    def test_second_run_is_idempotent(self):
        swap = SyntheticFeishu([
            {"record_id": "s1", "fields": {
                "旧微信昵称": "张三数码", "新微信昵称": "张三数码新号",
                "状态": "待确认"}}])
        main = SyntheticFeishu([
            {"record_id": "m1", "fields": {
                "微信昵称": "张三数码", "微信 user_id": "uA", "拉人状态": "已在群"}},
            {"record_id": "m2", "fields": {
                "微信昵称": "张三数码新号", "微信 user_id": "uB", "拉人状态": "待拉取"}},
        ])
        core.run_account_swap_phase(swap, main)
        effective_at = swap.rows[0]["fields"]["生效时间"]
        swap.updated.clear()
        main.updated.clear()
        core.run_account_swap_phase(swap, main)
        self.assertEqual(swap.rows[0]["fields"]["生效时间"], effective_at)
        self.assertEqual(swap.updated, [])
        self.assertEqual(main.updated, [])


if __name__ == "__main__":
    unittest.main()
