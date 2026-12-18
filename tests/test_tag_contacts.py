from copy import deepcopy

import pytest

from integrations.group_invite_sync import sync_group_members as sync, tag_contacts as tags
from middle_platform.group_invite_sync import SYNC_TABLE_ID, default_tag_schedule, tag_sync_request


URL = "https://example.feishu.cn/wiki/ExampleWiki?table=tblExample&view=ViewA"
ACCOUNT = {"name": "企微甲", "client_id": 1, "binding_user_id": "101", "enabled": True,
           "base_url": "http://127.0.0.1:8060/api/client/ExecCommand"}
CONFIG = {"accounts": [ACCOUNT, {**ACCOUNT, "name": "企微乙", "client_id": 2, "binding_user_id": "102"}],
          "weibang_cookie": "offline"}
REQUEST = {"tags": ["标签甲", "标签乙"], "target": URL, "accounts": {"101": "", "102": ""}}


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: pytest.fail("unexpected network call"))
    data = {"records": [], "writes": [], "commands": [], "columns": (*tags.REQUIRED_FIELDS, *tags.OPTIONAL_FIELDS, tags.ENTRY_TIME),
            "customers": {"tagA": [{"name": "顾客 A", "ext_id": "a", "staff_relation": {"remark": "备注"}},
                                   {"name": "重名", "ext_id": "b"}, {"name": "重名", "ext_id": "c"}],
                          "tagB": [{"name": "顾客 A", "ext_id": "a"}, {"name": "未加好友", "ext_id": "d"}]},
            "friends": {1: [{"username": "顾客Ａ", "user_id": "201", "conversation_id": "S:1"},
                            {"username": "重名", "user_id": "202"}], 2: []},
            "signup": {
                "logins": [{"uid": "1001", "nickname": "顾客 A"}, {"uid": "1002", "nickname": "未加好友"},
                           {"uid": "1003", "nickname": "重名"}, {"uid": "1004", "nickname": "重名"}],
                "applications": [{"id": "11", "uid": "1001", "application_no": "101",
                                  "submitted_at": "2026-12-05 10:00:00", "audit_status": 1,
                                  "validity": 1, "store_name": "顾客的小店"}],
            }}
    original_signup = tags.load_signup_data

    def load_signup(reader):
        if reader is None:
            return deepcopy(data["signup"])
        return original_signup(reader)

    def catalog(client, path, params=None):
        assert path == "/external_user_tag/list"
        return {"tag_group_list": [{"tag_list": [{"name": "标签甲", "ext_id": "tagA"},
                                                 {"name": "标签乙", "ext_id": "tagB"}]}]}

    def customers(client, path, params, body):
        assert path == "/external_user/list/v2"
        assert params["tags_union_type"] == "or" and len(body["tag_list"]) == 1
        assert set(body) == {"tag_list"} and not any("staff" in name for name in params)
        batch = data["customers"][body["tag_list"][0]]
        offset = params["offset"]
        return {"success": True, "external_user_list": batch[offset:offset + 1], "total_count": len(batch)}

    def weiling(client, command, payload, client_id):
        data["commands"].append((client_id, command))
        if command == 11035:
            return {"data": {"user_id": str(100 + client_id), "username": data.get("advisors", {}).get(client_id, "")}}
        assert command == 11037
        friends = data["friends"][client_id]
        page = payload["page_num"]
        return {"data": {"user_list": friends[page - 1:page], "has_more": page < len(friends)}}

    def cli(table, command, payload=None, extra=None):
        assert table.identity == "user"
        if command == "+url-resolve":
            assert extra == ["--url", URL.split("&")[0]]
            return {"data": {"base_token": "baseA", "table_id": "tblExample"}}
        assert table.app_token == "baseA" and table.table_id == "tblExample"
        names = data["columns"]
        if command == "+field-list":
            types = {"报名来源": "select", "首次入表时间": "created_at", **data.get("types", {})}
            return {"data": {"fields": [{"name": name, "type": types.get(name, "text"), "multiple": name == "报名来源"}
                                         for name in names]}}
        records = data["records"]
        if command == "+record-list":
            names = [extra[index + 1] for index, item in enumerate(extra) if item == "--field-id"]
            assert names and set(names) <= set(data["columns"])
            offset = int(extra[extra.index("--offset") + 1])
            batch = records[offset:offset + 2]
            return {"data": {"fields": names, "data": [[row.get(name) for name in names] for row in batch],
                             "record_id_list": [str(offset + index) for index in range(len(batch))],
                             "has_more": offset + len(batch) < len(records)}}
        data["writes"].append(command)
        if command == "+field-create":
            fields = {item["name"]: item for item in payload}
            assert fields["报名来源"] == {"name": "报名来源", "type": "select", "multiple": True,
                                         "options": [{"name": "标签甲"}, {"name": "标签乙"}]}
            assert fields["首次入表时间"]["type"] == "created_at"
            data["columns"] += tuple(item["name"] for item in payload)
        elif command == "+record-batch-create":
            assert all("首次入表时间" not in row for row in payload["create_records"])
            records.extend(deepcopy(payload["create_records"]))
        else:
            assert command == "+record-batch-update"
            for record_id, fields in payload["update_records"].items():
                records[int(record_id)].update(fields)
        return {"data": {}}

    monkeypatch.setattr(sync.WeibangClient, "_get", catalog)
    monkeypatch.setattr(sync.WeibangClient, "_post", customers)
    monkeypatch.setattr(sync.WeLingClient, "exec_command", weiling)
    monkeypatch.setattr(sync.FeishuCliBackend, "_run", cli)
    monkeypatch.setattr(tags, "load_signup_data", load_signup)
    data["original_load_signup"] = original_signup
    return data


def test_preview_write_verify_rerun_and_preserve_bound_id(offline):
    request = tag_sync_request(REQUEST, CONFIG)
    preview, revision = tags.execute(CONFIG, request)
    assert preview == {"tags": {"标签甲": 3, "标签乙": 2}, "rows": 4, "matched": 1, "conflict": 2,
                       "unmatched": 1, "created": 4, "updated": 0, "unchanged": 0, "missing_id": 0, "unmapped": 0,
                       "missing_wm": 4, "weiban_wm": 0, "signup_matched": 2, "signup_reported": 1,
                       "signup_not_reported": 1, "signup_conflict": 2, "signup_unmatched": 0,
                       "signup_needs_review": 0}
    assert offline["writes"] == []
    assert offline["commands"].count((1, 11037)) == 2
    assert offline["commands"].count((2, 11037)) == 1
    assert tags.execute(CONFIG, request, revision) == (preview, None)
    row = offline["records"][0]
    assert row["报名来源"] == ["标签乙", "标签甲"]
    assert row["来源企微账号"] == "企微甲" and row["微信 user_id"] == "201" and row["私聊会话ID"] == "S:1"
    assert row["备注名"] == "备注" and row["企微账号ID"] == "101"
    assert row["侠客汇 UID"] == "1001" and row["是否报名"] == "是" and row["端内匹配状态"] == "疑似已报名"
    assert row["小程序昵称"] == "顾客 A" and row["店铺名称"] == "顾客的小店"
    assert row["审核状态"] == "通过" and row["报名有效性"] == "有效"
    assert row["报名时间"] == "2026-12-05 10:00:00"
    row["人工记录"] = "保留"
    assert tags.execute(CONFIG, request)[0]["unchanged"] == 4
    offline["friends"][2].append({"username": "顾客 A", "user_id": "204"})
    preview, revision = tags.execute(CONFIG, request)
    assert preview["updated"] == 0 and preview["conflict"] == 2
    tags.execute(CONFIG, request, revision)
    assert row["匹配结果"] == "已匹配" and row["微信 user_id"] == "201" and row["私聊会话ID"] == "S:1"
    assert row["人工记录"] == "保留"
    assert offline["writes"] == ["+record-batch-create"]


def test_legacy_staff_labels_do_not_select_between_namesakes(offline):
    offline["customers"]["tagA"] = [
        {"id": "1", "name": "同名", "staff_relation": {"staff_id": "a"}},
        {"id": "2", "name": "同名", "staff_relation": [{"staff": {"name": "乙"}}]},
        {"id": "3", "name": "顾客", "staff_relation": {"staff_id": "unknown"}}]
    offline["friends"] = {1: [{"username": "同名", "user_id": "201"}],
                          2: [{"username": "同名", "user_id": "202"}, {"username": "顾客", "user_id": "203"}]}
    request = tag_sync_request({**REQUEST, "tags": ["tagA"], "accounts": {"101": "a", "102": "乙"}}, CONFIG)
    assert request["accounts"] == {"101": "", "102": ""}
    preview, revision = tags.execute(CONFIG, request)
    assert preview["matched"] == 1 and preview["conflict"] == 2
    tags.execute(CONFIG, request, revision)
    assert [row.get("微信 user_id") for row in offline["records"]] == [None, None, "203"]


def test_advisor_ids_bridge_once_from_verified_profile_not_configured_name(offline):
    customer = {"name": "顾客 A", "ext_id": "wmA", "staff_relation": {
        "staff_id": "wb-7", "staff_name": "侠客联盟·资源顾问-小茹"}}
    offline["customers"] = {"tagA": [customer], "tagB": []}
    offline["advisors"] = {1: "侠客联盟-资源顾问-小茹", 2: "大麦"}
    request = {**REQUEST, "accounts": {"101": "旧员工名", "102": "侠客联盟·资源顾问-小茹"}}
    links = {}
    preview, revision = tags.execute(CONFIG, request, advisor_links=links)
    assert preview["matched"] == 1 and preview["new_advisor_links"] == 1 and not links
    assert {client for client, command in offline["commands"] if command == 11037} == {1, 2}
    tags.execute(CONFIG, request, revision, advisor_links=links)
    assert links == {"wb-7": "101"}
    row, = offline["records"]
    assert row["微伴跟进员工"] == "侠客联盟·资源顾问-小茹" and row["企微账号ID"] == "101"
    offline["advisors"] = {1: "已改名", 2: "侠客联盟·资源顾问-小茹"}
    customer["staff_relation"]["staff_name"] = "大麦"
    offline["friends"][1].append({"username": "顾客三", "user_id": "298"})
    offline["friends"][2] = [{"username": "新顾客", "user_id": "299"}]
    offline["customers"]["tagA"].extend([{**customer, "name": "新顾客", "ext_id": "wmB"},
                                         {**customer, "name": "顾客三", "ext_id": "wmC"}])
    stats, _ = tags.execute(CONFIG, request, scheduled=True, advisor_links=links)
    assert links == {"wb-7": "101"} and stats["conflict"] == 1 and stats["matched"] == 2
    assert not offline["records"][1].get("微信 user_id")
    assert offline["records"][2]["微信 user_id"] == "298"


def test_new_advisor_link_must_be_one_to_one_and_selected(offline):
    first = {"name": "顾客 A", "ext_id": "wmA", "staff": {"id": 47, "name": "顾问·一"}}
    offline["customers"] = {"tagA": [first], "tagB": []}
    offline["advisors"] = {1: "顾问-一", 2: "顾问·一"}
    links = {}
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True, advisor_links=links)
    assert not links and stats["unmapped"] == 1 and not stats["matched"]
    offline["advisors"][2] = "顾问二"
    offline["customers"]["tagB"] = [{"name": "顾客 B", "ext_id": "wmB", "staff": {"id": 48, "name": "顾问·一"}}]
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True, advisor_links=links)
    assert not links and stats["unmapped"] == 2
    offline["customers"]["tagB"].clear()
    links["47"] = "102"
    stats, _ = tags.execute(CONFIG, {**REQUEST, "accounts": {"101": ""}}, scheduled=True, advisor_links=links)
    assert stats["unmapped"] == 1 and not stats["matched"] and links == {"47": "102"}


def test_advisor_mapping_changes_invalidate_preview_and_failed_write_does_not_bind(offline, monkeypatch):
    offline["customers"] = {"tagA": [{"id": "1", "name": "无好友", "staff": {"id": 7, "name": "顾问"}}], "tagB": []}
    offline["advisors"] = {1: "顾问", 2: "其他"}
    links = {}
    _, revision = tags.execute(CONFIG, REQUEST, advisor_links=links)
    offline["advisors"] = {2: "顾问", 1: "其他"}
    with pytest.raises(tags.SyncError, match="已变化"):
        tags.execute(CONFIG, REQUEST, revision, advisor_links=links)
    assert not links and not offline["writes"]
    monkeypatch.setattr(sync.FeishuCliBackend, "batch_create", lambda *_: [])
    monkeypatch.setattr(tags.time, "sleep", lambda *_: None)
    with pytest.raises(tags.SyncError, match="回读与预览不一致"):
        tags.execute(CONFIG, REQUEST, scheduled=True, advisor_links=links)
    assert not links


def test_previously_linked_advisor_works_when_another_advisor_is_offline(offline, monkeypatch):
    offline["customers"] = {"tagA": [{"id": "1", "name": "顾客 A", "staff_relation": {"staff_id": "wb-7"}},
                                     {"id": "2", "name": "顾客 B", "staff_relation": {"staff_id": "wb-8"}}], "tagB": []}
    offline["friends"][1].append({"username": "顾客 B", "user_id": "250"})
    original = sync.WeLingClient.external_contacts

    def contacts(client, client_id, **kwargs):
        if client_id == 2:
            raise sync.HttpError("offline")
        return original(client, client_id, **kwargs)

    monkeypatch.setattr(sync.WeLingClient, "external_contacts", contacts)
    links = {"wb-7": "101", "wb-8": "102"}
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True, advisor_links=links)
    assert stats["matched"] == 1 and stats["unmatched"] == 1 and stats["unavailable_accounts"] == ["102"]
    first, second = offline["records"]
    assert first["企微账号ID"] == "101" and first["微信 user_id"] == "201"
    assert not second.get("微信 user_id") and "暂不可用" in second["匹配说明"]


def test_same_friend_or_signup_uid_under_different_nicknames_is_not_bound_twice(offline):
    offline["customers"] = {"tagA": [{"name": "顾客 A", "id": "a"}, {"name": "顾客 B", "id": "b"}], "tagB": []}
    offline["friends"][2] = [{"username": "顾客 B", "user_id": "201"}]
    offline["signup"]["logins"].append({"uid": "1001", "nickname": "顾客 B"})
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True)
    assert stats["conflict"] == stats["signup_conflict"] == 2
    assert all(not row.get("微信 user_id") and not row.get("侠客汇 UID") for row in offline["records"])
    assert tags.execute(CONFIG, REQUEST, scheduled=True)[0]["unchanged"] == 2


def test_advisors_disambiguate_new_namesakes_without_inventing_a_signup_uid(offline):
    offline["customers"] = {"tagA": [{"id": "a", "name": "顾客 A", "staff": {"id": "102", "name": "顾问一"}},
                                     {"id": "b", "name": "顾客 A", "staff": {"id": "101", "name": "顾问二"}}], "tagB": []}
    offline["advisors"] = {1: "顾问一", 2: "顾问二"}
    offline["friends"][2] = [{"username": "顾客 A", "user_id": "202"}]
    links = {}
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True, advisor_links=links)
    assert links == {"102": "101", "101": "102"}
    assert stats["matched"] == stats["signup_conflict"] == 2
    assert [row["微信 user_id"] for row in offline["records"]] == ["201", "202"]
    assert all(not row.get("侠客汇 UID") for row in offline["records"])


def test_historical_contact_and_signup_ids_survive_renames_and_reused_nicknames(offline):
    customer = {"name": "顾客 A", "ext_id": "wmA", "id": "330"}
    offline["customers"] = {"tagA": [customer], "tagB": []}
    tags.execute(CONFIG, REQUEST, scheduled=True)
    customer["name"] = "新的微伴名"
    offline["friends"] = {1: [{"username": "新的微伴名", "user_id": "999"}],
                          2: [{"username": "好友改名", "user_id": "201", "conversation_id": "S:2"}]}
    offline["signup"]["logins"] = [{"uid": "1001", "nickname": "小程序改名"}, {"uid": "999", "nickname": customer["name"]}]
    offline["signup"]["applications"][0]["store_name"] = "更新后的店铺"
    preview, revision = tags.execute(CONFIG, REQUEST)
    assert preview["updated"] == 1 and preview["matched"] == 1
    tags.execute(CONFIG, REQUEST, revision)
    row, = offline["records"]
    assert row["微信 user_id"] == "201" and row["WeLing 微信昵称"] == "好友改名"
    assert row["企微账号ID"] == "102" and row["私聊会话ID"] == "S:2"
    assert row["侠客汇 UID"] == "1001" and row["小程序昵称"] == "小程序改名"
    assert row["店铺名称"] == "更新后的店铺"
    offline["friends"][2].clear()
    offline["signup"]["logins"].pop(0)
    for _ in range(2):
        tags.execute(CONFIG, REQUEST, scheduled=True)
        assert row["微信 user_id"] == "201" and row["匹配结果"] != "已匹配"
        assert row["侠客汇 UID"] == "1001" and row["是否报名"] == "待核实"
        assert row["店铺名称"] == "更新后的店铺"
    offline["friends"][2] = [{"user_id": "201"}]
    tags.execute(CONFIG, REQUEST, scheduled=True)
    assert row["微信 user_id"] == "201" and row["匹配结果"] == "已匹配"


def test_wm_takes_precedence_over_same_name_and_expands_by_friend_id(offline):
    offline["customers"] = {"tagA": [{"name": "顾客 A", "ext_id": "wmA"}], "tagB": []}
    offline["friends"][1][0].update(username="另一个昵称", external_userid="wmA")
    offline["friends"][2] = [{"username": "顾客 A", "user_id": "999"},
                             {"username": "不同的名字", "user_id": "201", "conversation_id": "S:2"}]
    tags.execute(CONFIG, REQUEST, scheduled=True)
    row, = offline["records"]
    assert row["微信 user_id"] == "201" and row["企微账号ID"] == "101\n102"
    assert row["私聊会话ID"] == "S:1\nS:2"


def test_previously_bound_friend_cannot_be_claimed_by_a_new_customer(offline):
    offline["customers"] = {"tagA": [{"name": "顾客 A", "ext_id": "wmA"}], "tagB": []}
    tags.execute(CONFIG, REQUEST, scheduled=True)
    offline["customers"]["tagA"] = [{"name": "顾客 A", "ext_id": "wmB"}]
    tags.execute(CONFIG, REQUEST, scheduled=True)
    original, other = offline["records"]
    assert original["微信 user_id"] == "201" and original["侠客汇 UID"] == "1001"
    assert other["匹配结果"] == "冲突" and not other.get("微信 user_id")
    assert other["是否报名"] == "待核实" and not other.get("侠客汇 UID")


def test_missing_customer_ids_keep_both_same_name_records_and_check_blank_names(offline):
    offline["customers"] = {"tagA": [{"name": "重名"}, {"name": "重名"}, {"name": ""}], "tagB": []}
    stats, revision = tags.execute(CONFIG, REQUEST)
    assert stats["missing_id"] == 3 and stats["conflict"] == 2 and stats["unmatched"] == 1
    tags.execute(CONFIG, REQUEST, revision)
    assert len({row["同步键"] for row in offline["records"]}) == 3
    assert tags.execute(CONFIG, REQUEST)[0]["unchanged"] == 3


def test_changed_preview_and_duplicate_table_keys_do_not_write(offline):
    _, revision = tags.execute(CONFIG, REQUEST)
    offline["customers"]["tagB"].append({"name": "变化", "id": "e"})
    with pytest.raises(tags.SyncError, match="已变化"):
        tags.execute(CONFIG, REQUEST, revision)
    offline["records"] = [{"同步键": "duplicate"}] * 2
    with pytest.raises(tags.SyncError, match="同步键重复"):
        tags.execute(CONFIG, REQUEST)
    assert not offline["writes"]


def test_no_silent_skip_for_unresolved_tag_or_unavailable_owners(offline, monkeypatch):
    with pytest.raises(tags.SyncError, match="未找到微伴标签"):
        tags.execute(CONFIG, {**REQUEST, "tags": ["标签甲", "不存在"]})
    monkeypatch.setattr(sync.WeibangClient, "tag_catalog", lambda client: [("a", "标签甲"), ("b", "标签甲")])
    with pytest.raises(tags.SyncError, match="重名"):
        tags.execute(CONFIG, REQUEST)
    monkeypatch.setattr(sync.WeibangClient, "tag_catalog", lambda client: [("tagA", "标签甲"), ("tagB", "标签乙")])
    monkeypatch.setattr(sync.WeLingClient, "self_info", lambda client, index: {"user_id": "666"})
    stats, _ = tags.execute(CONFIG, REQUEST)
    assert stats["unavailable_accounts"] == ["101", "102"] and not stats["matched"]
    assert not offline["writes"]


@pytest.mark.parametrize("override", [{"tags": []}, {"target": "https://example.feishu.cn/wiki/test"},
                                      {"target": f"https://example.feishu.cn/base/abc?table={SYNC_TABLE_ID}"},
                                      {"accounts": {}}, {"accounts": {"109": ""}},
                                      {"accounts": {"101": 123}}])
def test_require_explicit_target_and_authorized_account_selection(override):
    with pytest.raises(ValueError):
        tag_sync_request({**REQUEST, **override}, CONFIG)


def test_failure_reading_contacts_preserves_signups_without_exposing_response(offline, monkeypatch):
    def fail(*args, **kwargs):
        raise sync.HttpError("unexpected confidential response")

    monkeypatch.setattr(sync.WeLingClient, "external_contacts", fail)
    offline["customers"]["tagB"][1].update(ext_id="wmCustomer")
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True)
    assert stats["unavailable_accounts"] == ["101", "102"] and stats["matched"] == 0
    assert "confidential" not in str((stats, offline["records"]))
    assert len(offline["records"]) == 4
    assert offline["records"][-1]["external_userid"] == "wmCustomer"
    assert offline["records"][-1]["匹配结果"] == "待匹配"


def test_truncated_contact_page_cannot_clear_existing_matches(offline, monkeypatch):
    _, revision = tags.execute(CONFIG, REQUEST)
    tags.execute(CONFIG, REQUEST, revision)
    original = sync.WeLingClient.exec_command

    def truncated(client, command, payload, client_id):
        if command == 11037:
            return {"data": {"user_list": [], "total": 10, "has_more": False}}
        return original(client, command, payload, client_id)

    monkeypatch.setattr(sync.WeLingClient, "exec_command", truncated)
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True)
    row = offline["records"][0]
    assert stats["unavailable_accounts"] == ["101", "102"]
    assert row["微信 user_id"] == "201" and row["私聊会话ID"] == "S:1"
    assert row["匹配结果"] == "待匹配" and "保留上次" in row["匹配说明"]
    monkeypatch.setattr(sync.WeLingClient, "exec_command", original)
    assert tags.execute(CONFIG, REQUEST, scheduled=True)[0]["matched"] == 1
    assert row["匹配结果"] == "已匹配"


def test_table_schema_checked_before_customer_reads(offline):
    offline["types"] = {"同步键": "formula"}
    with pytest.raises(tags.SyncError, match="同步键"):
        tags.execute(CONFIG, REQUEST)
    assert not offline["commands"] and not offline["writes"]


def test_blank_table_creates_only_previewed_columns_on_confirmation(offline):
    offline["columns"] = ("手工列", "微信昵称")
    offline["records"].append({"手工列": "客户备注", "微信昵称": "重名"})
    preview, revision = tags.execute(CONFIG, REQUEST)
    assert "同步键" in preview["new_fields"] and "微信昵称" not in preview["new_fields"]
    assert not offline["writes"]
    tags.execute(CONFIG, REQUEST, revision)
    assert offline["writes"] == ["+field-create", "+record-batch-create"]
    assert offline["records"][0] == {"手工列": "客户备注", "微信昵称": "重名"}
    assert tags.execute(CONFIG, REQUEST)[0]["unchanged"] == 4


def test_all_selected_accounts_queried_and_same_id_in_two_accounts(offline):
    offline["customers"] = {"tagA": [{"name": "顾客 A", "id": "aa", "staff_relation": {"staff_id": "a"}}],
                            "tagB": []}
    request = {**REQUEST, "accounts": {"101": "a", "102": "b"}}
    stats, _ = tags.execute(CONFIG, request)
    assert stats["matched"] == 1
    assert {account_id for account_id, command in offline["commands"]} == {1, 2}
    assert tags.execute(CONFIG, REQUEST)[0]["unmapped"] == 0
    offline["friends"][2] = [{"username": "顾客 A", "user_id": "201", "conversation_id": "S:2"}]
    stats, revision = tags.execute(CONFIG, REQUEST)
    assert stats["matched"] == 1
    tags.execute(CONFIG, REQUEST, revision)
    assert offline["records"][0]["来源企微账号"] == "企微甲\n企微乙"
    assert offline["records"][0]["私聊会话ID"] == "S:1\nS:2"


def test_staff_names_and_numeric_staff_ids_cannot_choose_an_account(offline):
    offline["customers"] = {"tagA": [{"name": "顾客 A", "id": "aa", "staff_relation": {"staff_name": "企微乙"}}],
                            "tagB": []}
    stats, _ = tags.execute(CONFIG, REQUEST)
    assert stats["matched"] == 1 and not stats["unmapped"]
    assert {client for client, command in offline["commands"]} == {1, 2}
    offline["customers"]["tagA"][0]["staff_relation"] = {"staff_id": "102"}
    assert tags.execute(CONFIG, REQUEST)[0]["matched"] == 1
    offline["commands"].clear()
    assert tags.execute(CONFIG, {**REQUEST, "accounts": {"102": ""}})[0]["matched"] == 0
    assert offline["commands"] == [(2, 11035), (2, 11037), (2, 11035)]


def test_unverified_feishu_write_is_not_a_success(offline, monkeypatch):
    _, revision = tags.execute(CONFIG, REQUEST)
    monkeypatch.setattr(sync.FeishuCliBackend, "batch_create", lambda *_: [])
    monkeypatch.setattr(tags.time, "sleep", lambda *_: None)
    with pytest.raises(tags.SyncError, match="回读与预览不一致"):
        tags.execute(CONFIG, REQUEST, revision)


def test_signup_defaults_and_preview_four_accounts_without_a_table(offline, monkeypatch):
    defaults = default_tag_schedule()
    assert defaults["request"]["target"].endswith("?table=tblQ0joggKtBALZz")
    request = {**defaults["request"], "target": ""}
    assert defaults["interval_minutes"] == 30 and defaults["enabled"] is False
    assert request["tags"] == ["侠客联盟小程序-识图扫码用户", "侠客汇APP跳转资源顾问入口【指引去小程序】",
                               "侠客联盟小程序-发商品底部试图扫码用户"]
    assert request["accounts"] == {"1688854726912521": "", "1688854726912077": "",
                                   "1688855052829309": "", "1688854341820944": ""}
    bindings = list(request["accounts"])
    accounts = [{**ACCOUNT, "binding_user_id": binding, "client_id": index, "name": f"账号{index}"}
                for index, binding in enumerate(bindings, start=1)]
    values = {**CONFIG, "accounts": [*accounts, {**ACCOUNT, "client_id": 5}]}
    monkeypatch.setattr(sync.WeLingClient, "self_info", lambda client, index: {"user_id": bindings[index - 1]})
    monkeypatch.setattr(sync.WeibangClient, "tag_catalog", lambda client: list(zip(["tagA", "tagB", "tagC"], request["tags"])))
    monkeypatch.setattr(tags, "open_table", lambda *_: pytest.fail("no table was selected"))
    offline["customers"] = {"tagA": [{"name": "同名", "ext_id": "wmOne", "staff_relation": {"staff_name": "账号1"}}],
                            "tagB": [{"name": "同名", "external_user_id": "wmTwo", "staff_relation": {"staff_id": bindings[1]}}],
                            "tagC": [{"name": "唯一昵称", "id": "internal"}]}
    offline["friends"] = {1: [{"username": "同名", "user_id": "1"}], 2: [{"username": "同名", "user_id": "2"}],
                          3: [], 4: [{"username": "唯一昵称", "user_id": "4", "external_id": "wmFour"}]}
    validated = tag_sync_request({**request, "action": "preview"}, values)
    stats, revision = tags.execute(values, validated)
    assert revision is None and "created" not in stats
    assert stats["matched"] == 1 and stats["conflict"] == 2 and stats["weiban_wm"] == 2 and not stats["missing_wm"]
    assert offline["commands"] == [(index, 11037) for index in range(1, 5)]
    with pytest.raises(ValueError, match="链接"):
        tag_sync_request({**request, "action": "enable"}, values)


def test_real_external_id_is_separate_and_source_tags_accumulate(offline):
    offline["customers"] = {"tagA": [{"name": "顾客 A", "id": "88", "external_userid": "wm001"}],
                            "tagB": [{"name": "顾客 A", "id": "88", "ext_id": "wm001"}]}
    offline["friends"][1][0]["acctid"] = "not-an-external-id"
    preview, revision = tags.execute(CONFIG, REQUEST)
    assert preview["rows"] == preview["weiban_wm"] == 1 and preview["missing_wm"] == 0
    tags.execute(CONFIG, REQUEST, revision)
    row = offline["records"][0]
    assert row["external_userid"] == "wm001" and row["微信 user_id"] == "201" and row["微伴客户ID"] == "88"
    assert row["报名来源"] == ["标签乙", "标签甲"]
    offline["customers"]["tagA"].clear()
    row["报名来源"].reverse()
    assert tags.execute(CONFIG, REQUEST, scheduled=True)[0]["unchanged"] == 1
    offline["friends"][1][0]["external_userid"] = "wmOther"
    tags.execute(CONFIG, REQUEST, scheduled=True)
    assert row["external_userid"] == "wm001" and row["匹配结果"] == "冲突" and row["微信 user_id"] == "201"
    offline["customers"]["tagB"].clear()
    assert tags.execute(CONFIG, REQUEST, scheduled=True)[0]["rows"] == 0
    assert len(offline["records"]) == 1 and len(row["报名来源"]) == 2


def test_nickname_match_can_supplement_wm_but_never_uses_acctid_or_customer_id(offline):
    offline["friends"][1][0].update(acctid="wmNotAnExternalId", external_id="other")
    tags.execute(CONFIG, REQUEST, scheduled=True)
    row = offline["records"][0]
    assert not row.get("external_userid") and row["微信 user_id"] == "201"
    offline["friends"][1][0]["external_id"] = "wmContact"
    tags.execute(CONFIG, REQUEST, scheduled=True)
    assert len(offline["records"]) == 4 and row["external_userid"] == "wmContact"
    offline["friends"][2] = [{"username": "顾客 A", "user_id": "202", "external_id": "wmDifferent"}]
    tags.execute(CONFIG, REQUEST, scheduled=True)
    assert row["external_userid"] == "wmContact" and row["微信 user_id"] == "201" and row["匹配结果"] == "已匹配"


def test_scheduled_sync_never_recreates_missing_columns(offline):
    offline["columns"] = ("微信昵称",)
    with pytest.raises(tags.SyncError, match="字段缺失"):
        tags.execute(CONFIG, REQUEST, scheduled=True)
    assert not offline["commands"] and not offline["writes"]


def test_missing_advisor_does_not_claim_another_advisors_friend(offline):
    missing = "1688854341820944"
    name = "侠客联盟-资源顾问-小茹"
    request = tag_sync_request({**REQUEST, "accounts": {"101": "企微甲", missing: name}}, CONFIG)
    offline["customers"] = {"tagA": [
        {"id": "1", "name": "顾客 A", "staff": {"id": 7, "name": name}},
        {"id": "2", "name": "重名"}, {"id": "3", "name": "同事", "staff": {"name": "企微甲"}}], "tagB": []}
    offline["friends"][1].append({"username": "同事", "user_id": "203"})
    stats, _ = tags.execute(CONFIG, request, scheduled=True)
    assert stats["unavailable_accounts"] == [missing] and not stats["matched"]
    assert [row.get("微信 user_id") for row in offline["records"]] == [None, None, None]
    assert offline["records"][0]["微伴跟进员工"] == name
    assert all(client_id == 1 for client_id, _ in offline["commands"])


def test_contact_binding_changed_after_read_does_not_yield_a_false_match(offline, monkeypatch):
    first = iter(["101", "102"])
    monkeypatch.setattr(sync.WeLingClient, "self_info", lambda client, index: {"user_id": next(first) if index == 1 else "102"})
    offline["friends"][2].append({"username": "顾客 A", "user_id": "205"})
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True)
    assert stats["unavailable_accounts"] == ["101"] and stats["matched"] == 0
    assert not offline["records"][0].get("微信 user_id")


def test_unreachable_weiling_service_stops_client_lookup_for_that_account(offline, monkeypatch):
    checked = []

    def timeout(client, client_id):
        checked.append(client_id)
        raise sync.HttpError("timeout", status=503)

    monkeypatch.setattr(sync, "probe_weling_client", lambda *args, **kwargs: (timeout(None, args[2]), {}))
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True)
    assert checked == [1, 2]
    assert stats["unavailable_accounts"] == ["101", "102"] and stats["created"] == 4


def test_customer_id_recovers_original_record_when_wm_arrives(offline):
    customer = {"name": "顾客 A", "id": "88"}
    offline["customers"] = {"tagA": [customer], "tagB": []}
    tags.execute(CONFIG, REQUEST, scheduled=True)
    customer["ext_id"] = "wmVerified"
    offline["customers"] = {"tagA": [], "tagB": [customer]}
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True)
    assert stats["updated"] == 1 and not stats["created"]
    row, = offline["records"]
    assert row["同步键"] == "customer:88" and row["external_userid"] == "wmVerified"
    assert row["报名来源"] == ["标签乙", "标签甲"]
    customer["ext_id"] = "wmOther"
    assert tags.execute(CONFIG, REQUEST, scheduled=True)[0]["conflict"] == 1
    assert row["external_userid"] == "wmVerified" and row["微信 user_id"] == "201"


def test_same_customer_with_partial_wm_across_tags_uses_one_record(offline):
    customer = {"name": "顾客 A", "id": "88"}
    offline["customers"] = {"tagA": [customer], "tagB": [{**customer, "ext_id": "wmVerified"}]}
    stats, _ = tags.execute(CONFIG, REQUEST, scheduled=True)
    assert stats["matched"] == stats["created"] == stats["rows"] == 1
    row, = offline["records"]
    assert row["external_userid"] == "wmVerified" and row["报名来源"] == ["标签乙", "标签甲"]
    offline["customers"]["tagA"].clear()
    offline["customers"]["tagB"][0].pop("id")
    assert tags.execute(CONFIG, REQUEST, scheduled=True)[0]["unchanged"] == 1
    assert row["微伴客户ID"] == "88"
    offline["customers"]["tagA"] = [customer]
    offline["customers"]["tagB"].clear()
    assert tags.execute(CONFIG, REQUEST, scheduled=True)[0]["unchanged"] == 1
    assert row["external_userid"] == "wmVerified"


@pytest.mark.parametrize("method", ["_get", "_post"])
def test_expired_weiban_login_never_writes(offline, monkeypatch, method):
    monkeypatch.setattr(sync.WeibangClient, method, lambda *args, **kwargs: {"success": False, "status_code": 10031})
    with pytest.raises(tags.SyncError, match="10031"):
        tags.execute(CONFIG, REQUEST, scheduled=True)
    assert not offline["writes"] and not offline["commands"]


def test_weiban_next_offset_and_truncated_pages(offline, monkeypatch):
    offsets = []

    def customers(client, path, params, body):
        offset = params["offset"]
        offsets.append(offset)
        return {"success": True, "external_user_list": [{"id": str(offset), "name": f"商户{offset}"}],
                "has_next": offset == 0, "next_offset": 51, "total_count": 2}

    monkeypatch.setattr(sync.WeibangClient, "_post", customers)
    assert tags.execute(CONFIG, {**REQUEST, "tags": ["标签甲"]})[0]["rows"] == 2
    assert offsets == [0, 51]
    monkeypatch.setattr(sync.WeibangClient, "_post", lambda *args, **kwargs: {
        "success": True, "total_count": 1, "has_next": False, "external_user_list": []})
    with pytest.raises(tags.SyncError, match="拉取微伴"):
        tags.execute(CONFIG, REQUEST, scheduled=True)
    assert not offline["writes"]


def test_signup_uid_join_latest_application_and_ambiguity(offline):
    names = ["甲", "丙", "乙", "重名登录", "用户_1234", "未登录", "微伴重名", "微伴重名"]
    offline["customers"] = {"tagA": [{"id": str(index), "name": name}
                                     for index, name in enumerate(names, start=1)], "tagB": []}
    offline["friends"] = {1: [{"username": name, "user_id": f"wx{index}"}
                              for index, name in enumerate(dict.fromkeys(names), start=1)], 2: []}
    offline["signup"] = {
        "logins": [
            {"uid": "u甲", "nickname": "甲"},
            {"uid": "u丙", "nickname": "丙"},
            {"uid": "u乙", "nickname": "乙"},
            {"uid": "u重1", "nickname": "重名登录"},
            {"uid": "u重2", "nickname": "重名登录"},
            {"uid": "u占", "nickname": "用户_1234"},
            {"uid": "u微", "nickname": "微伴重名"},
        ],
        "applications": [
            {"id": "1", "uid": "u甲", "application_no": "101", "submitted_at": "2026-12-05 09:00:00",
             "audit_status": 0, "validity": 2, "store_name": "旧店"},
            {"id": "2", "uid": "u甲", "application_no": "102", "submitted_at": "2026-12-06 10:00:00",
             "audit_status": 0, "validity": 2, "store_name": "同日较早申请"},
            {"id": "3", "uid": "u甲", "application_no": "103", "submitted_at": "2026-12-06 10:00:00",
             "audit_status": 1, "validity": 1, "store_name": "新店"},
            {"id": "4", "uid": "u丙", "application_no": "104", "submitted_at": "2026-12-04 08:00:00",
             "audit_status": 2, "validity": 2, "store_name": "丙店"},
        ],
    }
    preview, revision = tags.execute(CONFIG, REQUEST)
    assert preview["signup_matched"] == 3 and preview["signup_reported"] == 2
    assert preview["signup_not_reported"] == 1 and preview["signup_conflict"] == 3
    assert preview["signup_unmatched"] == 1 and preview["signup_needs_review"] == 1
    tags.execute(CONFIG, REQUEST, revision)
    grouped = {}
    for record in offline["records"]:
        grouped.setdefault(record["微信昵称"], []).append(record)

    jia = grouped["甲"][0]
    assert jia["侠客汇 UID"] == "u甲" and jia["小程序昵称"] == "甲"
    assert jia["是否报名"] == "是" and jia["端内匹配状态"] == "疑似已报名"
    assert jia["报名时间"] == "2026-12-06 10:00:00" and jia["店铺名称"] == "新店"
    assert jia["审核状态"] == "通过" and jia["报名有效性"] == "有效"
    assert "3 条申请记录" in jia["端内匹配说明"]

    bing = grouped["丙"][0]
    assert bing["审核状态"] == "驳回" and bing["报名有效性"] == "已失效"

    yi = grouped["乙"][0]
    assert yi["侠客汇 UID"] == "u乙" and yi["是否报名"] == "否"
    assert yi["端内匹配状态"] == "疑似未报名" and not yi.get("报名时间")

    duplicate_login = grouped["重名登录"][0]
    assert not duplicate_login.get("侠客汇 UID") and duplicate_login["是否报名"] == "待核实"
    assert duplicate_login["端内匹配状态"] == "重名待核实" and "2 个同名 UID" in duplicate_login["端内匹配说明"]

    placeholder = grouped["用户_1234"][0]
    assert placeholder["端内匹配状态"] == "待核实" and "默认占位" in placeholder["端内匹配说明"]

    unmatched = grouped["未登录"][0]
    assert unmatched["是否报名"] == "待核实" and unmatched["端内匹配状态"] == "未匹配到端内用户"

    duplicate_weiban = grouped["微伴重名"]
    assert len(duplicate_weiban) == 2
    assert all(row["端内匹配状态"] == "重名待核实" and "微伴名单" in row["端内匹配说明"]
               for row in duplicate_weiban)


def test_signup_read_failure_blocks_writes_and_preserves_existing_rows(offline):
    _, revision = tags.execute(CONFIG, REQUEST)
    tags.execute(CONFIG, REQUEST, revision)
    before = deepcopy(offline["records"])
    writes = list(offline["writes"])

    def unavailable():
        raise RuntimeError("doris unavailable")

    with pytest.raises(tags.SyncError, match="端内报名"):
        tags.execute(CONFIG, REQUEST, scheduled=True, signup_reader=unavailable)
    assert offline["records"] == before
    assert offline["writes"] == writes


def test_missing_signup_reader_is_an_explicit_failure(offline, monkeypatch):
    monkeypatch.setattr(tags, "load_signup_data", offline["original_load_signup"])
    with pytest.raises(tags.SyncError, match="尚未配置"):
        tags.execute(CONFIG, REQUEST)
    assert not offline["writes"]
