import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integrations" / "group_invite_sync"))

from sync_group_members import (  # noqa: E402
    HttpError,
    build_existing_index,
    changed_fields,
    comma_list,
    merge_account_rows,
    merge_rows,
    normalize_nickname,
    probe_weling_client,
    validate_weling_base_url,
    row_key,
    weibang_tag_row,
    weling_contact_row,
    weling_room_member_row,
)


def test_normalize_nickname():
    assert normalize_nickname(" ＡＢＣ　12 ") == "abc12"
    assert normalize_nickname("王老板") == "王老板"
    assert normalize_nickname(None) == ""


def test_comma_list():
    assert comma_list("侠客汇, 测试群 ,") == ["侠客汇", "测试群"]
    assert comma_list(["a", " b "]) == ["a", "b"]
    assert comma_list(None) == []


def test_tag_row_requires_nickname():
    assert weibang_tag_row({"name": "  "}) is None
    row = weibang_tag_row({"name": "王老板",
                           "staff_relation": {"remark": "老王"}})
    assert row["微信昵称"] == "王老板"
    assert row["备注名"] == "老王"
    assert row["数据来源"] == ["微伴标签"]
    assert "external_userid" not in row


def test_row_key_stable_for_tag_rows():
    key = row_key("王老板", "", None)
    assert key == "王老板|weibang:tag"
    assert row_key("王老板", "", 2) == key
    assert row_key("王老板", "wr1", None) == "王老板|weibang:wr1"


def test_row_key_includes_tag_and_group_in_config_mode():
    key = row_key("王老板", "R:123", None, "侠客联盟麒麟贸易群-符合标准")
    assert key.startswith("王老板|weibang:tag=")
    assert "|group=R:123" in key
    assert row_key("王老板", "", None, "侠客联盟麒麟贸易群-符合标准") != "王老板|weibang:tag"


def test_contact_row_prefers_username():
    contact = {"username": "王老板", "realname": "", "user_id": "wx001",
               "conversation_id": "S:1_2", "add_time": 1700000000, "sex": 1}
    row = weling_contact_row(contact, client_id=3, nickname_fields=["username", "realname", "nickname"])
    assert row["微信昵称"] == "王老板"
    assert row["WeLing 微信昵称"] == "王老板"
    assert row["WeLing client_id"] == 3
    assert row["微信 user_id"] == "wx001"
    assert "手机号" not in row


def test_room_member_row_prefers_username():
    member = {"username": "王老板", "user_id": "wxr001", "room_nickname": "群内王",
              "remark": "老王"}
    row = weling_room_member_row(member, client_id=2,
                                 nickname_fields=["username", "realname", "nickname"])
    assert row["微信昵称"] == "王老板"
    assert row["WeLing 微信昵称"] == "王老板"
    assert row["WeLing client_id"] == 2
    assert row["微信 user_id"] == "wxr001"
    assert row["群昵称"] == "群内王"
    assert row["数据来源"] == ["WeLing群成员"]


def test_merge_matched():
    weibang = [{"微信昵称": "王老板", "备注名": None, "群昵称": "", "来源群ID": "wr1",
                "数据来源": ["微伴群成员"]}]
    weling = [{"微信昵称": "王老板", "微信 user_id": "wx001", "备注名": "老王",
               "群昵称": "王总", "数据来源": ["WeLing好友"]}]
    rows = merge_rows(weibang, weling, [], ["username", "realname"], now_ms=123)
    assert len(rows) == 1
    row = rows[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wx001"
    assert set(row["数据来源"]) == {"微伴群成员", "WeLing好友"}
    assert row["备注名"] == "老王"
    assert row["群昵称"] == "王总"


def test_merge_weibang_value_wins_over_weling():
    weibang = [{"微信昵称": "王老板", "备注名": "老王2", "群昵称": "群内王",
                "数据来源": ["微伴群成员"]}]
    weling = [{"微信昵称": "王老板", "备注名": "老王", "群昵称": "王总",
               "数据来源": ["WeLing好友"]}]
    row = merge_rows(weibang, weling, [], ["username", "realname"], now_ms=123)[0]
    assert row["备注名"] == "老王2"
    assert row["群昵称"] == "群内王"


def test_merge_matches_by_remark_name():
    weibang = [{"微信昵称": "侠客汇-售后顾问-洁萍", "备注名": "刘洁萍", "群昵称": "",
                "数据来源": ["微伴群成员"]}]
    weling = [{"微信昵称": "刘洁萍", "微信 user_id": "wx100", "数据来源": ["WeLing好友"]}]
    rows = merge_rows(weibang, weling, [], ["username", "realname"], now_ms=123)
    assert len(rows) == 1
    assert rows[0]["匹配状态"] == "已匹配"
    assert rows[0]["微信 user_id"] == "wx100"


def test_merge_conflict_across_keys():
    weibang = [{"微信昵称": "张三", "备注名": "张总", "群昵称": "",
                "数据来源": ["微伴群成员"]}]
    weling = [
        {"微信昵称": "张三", "微信 user_id": "wx1", "数据来源": ["WeLing好友"]},
        {"微信昵称": "张总", "微信 user_id": "wx2", "数据来源": ["WeLing好友"]},
    ]
    rows = merge_rows(weibang, weling, [], ["username", "realname"], now_ms=123)
    assert rows[0]["匹配状态"] == "冲突"
    assert "wx1" in rows[0]["冲突说明"] and "wx2" in rows[0]["冲突说明"]


def test_merge_conflict_and_no_leftover_friends():
    weibang = [{"微信昵称": "王老板", "来源群ID": "wr1", "数据来源": ["微伴群成员"]}]
    weling = [
        {"微信昵称": "王老板", "微信 user_id": "wx001", "数据来源": ["WeLing好友"]},
        {"微信昵称": "王老板", "微信 user_id": "wx002", "数据来源": ["WeLing好友"]},
        {"微信昵称": "李老板", "微信 user_id": "wx003", "数据来源": ["WeLing好友"]},
    ]
    rows = merge_rows(weibang, weling, [], ["username", "realname"], now_ms=123)
    assert len(rows) == 1
    member_row = next(row for row in rows if row.get("来源群ID") == "wr1")
    assert member_row["匹配状态"] == "冲突"
    assert "2 个相同微信昵称" in member_row["冲突说明"]
    assert "wx001" in member_row["冲突说明"] and "wx002" in member_row["冲突说明"]


def test_merge_room_member_fills_user_id():
    weibang = [{"微信昵称": "王老板", "备注名": None, "群昵称": "", "来源群ID": "wr1",
                "数据来源": ["微伴群成员"]}]
    room = [{"微信昵称": "王老板", "微信 user_id": "wxr001", "群昵称": "群内王",
             "数据来源": ["WeLing群成员"]}]
    rows = merge_rows(weibang, [], room, ["username", "realname"], now_ms=123)
    assert len(rows) == 1
    row = rows[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wxr001"
    assert set(row["数据来源"]) == {"微伴群成员", "WeLing群成员"}
    assert row["群昵称"] == "群内王"


def test_merge_keeps_weibang_nickname_and_records_weling_nickname():
    weibang = [{"微信昵称": "侠客汇-售后顾问-洁萍", "备注名": "刘洁萍", "群昵称": "",
                "数据来源": ["微伴群成员"]}]
    room = [{"微信昵称": "刘洁萍", "WeLing 微信昵称": "刘洁萍", "微信 user_id": "wxr100",
             "数据来源": ["WeLing群成员"]}]
    row = merge_rows(weibang, [], room, ["username", "realname"], now_ms=123)[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信昵称"] == "侠客汇-售后顾问-洁萍"
    assert row["WeLing 微信昵称"] == "刘洁萍"
    assert row["微信 user_id"] == "wxr100"


def test_merge_room_member_beats_friend():
    weibang = [{"微信昵称": "王老板", "备注名": None, "群昵称": "",
                "数据来源": ["微伴群成员"]}]
    friends = [{"微信昵称": "王老板", "微信 user_id": "wxf001", "数据来源": ["WeLing好友"]}]
    room = [{"微信昵称": "王老板", "微信 user_id": "wxr001", "数据来源": ["WeLing群成员"]}]
    row = merge_rows(weibang, friends, room, ["username", "realname"], now_ms=123)[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wxr001"
    assert set(row["数据来源"]) == {"微伴群成员", "WeLing群成员"}
    assert "已按群成员填充" in row["冲突说明"]


def test_merge_room_member_and_same_friend_keeps_both_sources():
    weibang = [{"微信昵称": "王老板", "备注名": None, "群昵称": "",
                "数据来源": ["微伴群成员"]}]
    friends = [{"微信昵称": "王老板", "微信 user_id": "wxr001", "数据来源": ["WeLing好友"]}]
    room = [{"微信昵称": "王老板", "微信 user_id": "wxr001", "数据来源": ["WeLing群成员"]}]
    row = merge_rows(weibang, friends, room, ["username", "realname"], now_ms=123)[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wxr001"
    assert set(row["数据来源"]) == {"微伴群成员", "WeLing群成员", "WeLing好友"}
    assert "冲突说明" not in row


def test_merge_room_member_conflict():
    weibang = [{"微信昵称": "王老板", "备注名": None, "群昵称": "",
                "数据来源": ["微伴群成员"]}]
    room = [
        {"微信昵称": "王老板", "微信 user_id": "wxr001", "数据来源": ["WeLing群成员"]},
        {"微信昵称": "王老板", "微信 user_id": "wxr002", "数据来源": ["WeLing群成员"]},
    ]
    row = merge_rows(weibang, [], room, ["username", "realname"], now_ms=123)[0]
    assert row["匹配状态"] == "冲突"
    assert "wxr001" in row["冲突说明"] and "wxr002" in row["冲突说明"]


def test_merge_room_member_none_falls_back_to_friend():
    weibang = [{"微信昵称": "王老板", "备注名": None, "群昵称": "",
                "数据来源": ["微伴群成员"]}]
    friends = [{"微信昵称": "王老板", "微信 user_id": "wxf001", "数据来源": ["WeLing好友"]}]
    row = merge_rows(weibang, friends, [], ["username", "realname"], now_ms=123)[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wxf001"
    assert set(row["数据来源"]) == {"微伴群成员", "WeLing好友"}


def test_changed_fields_preserves_status_after_caller_filter():
    field_types = {"微信昵称": 1, "群昵称": 1, "拉人状态": 3}
    existing = {"微信昵称": "王老板", "群昵称": "旧昵称", "拉人状态": "已拉取"}
    desired = {"微信昵称": "王老板", "群昵称": "新昵称", "拉人状态": "待拉取"}
    changes = changed_fields(existing, desired, field_types)
    changes.pop("拉人状态", None)
    assert changes == {"群昵称": "新昵称"}


def test_validate_weling_base_url():
    assert validate_weling_base_url("http://127.0.0.1:8060/api/Client/ExecCommand")
    assert validate_weling_base_url("http://192.168.1.10:8060/api/client/execCommand")
    for invalid in ("ftp://127.0.0.1:8060/api/client/ExecCommand",
                    "http://user:pw@127.0.0.1:8060/api/client/ExecCommand",
                    "http://127.0.0.1:8060/api/client/ExecCommand?x=1",
                    "http://127.0.0.1:8060/other"):
        try:
            validate_weling_base_url(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected invalid URL rejected: {invalid}")


def _member(user_id, nickname="王老板"):
    return {"微信昵称": nickname, "WeLing 微信昵称": nickname, "微信 user_id": user_id,
            "群昵称": "群内王", "数据来源": ["WeLing群成员"]}


def _friend(user_id, nickname="王老板"):
    return {"微信昵称": nickname, "WeLing 微信昵称": nickname, "微信 user_id": user_id,
            "备注名": "老王", "数据来源": ["WeLing好友"]}


def test_merge_account_rows_first_account_wins():
    weibang = [{"微信昵称": "王老板", "备注名": "老王", "来源群ID": "R:1",
                "企业标签": "标签A", "数据来源": ["微伴标签"]}]
    sources = [
        {"client_id": 2, "name": "账号A", "friends": [], "room": [_member("wx-a")]},
        {"client_id": 3, "name": "账号B", "friends": [], "room": [_member("wx-b")]},
    ]
    row = merge_account_rows(weibang, sources, ["username"], now_ms=123)[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wx-a"
    assert row["WeLing client_id"] == 2
    assert "账号B" in row["冲突说明"] and "wx-b" in row["冲突说明"] and "保留先写入的" in row["冲突说明"]
    assert row["微信昵称"] == "王老板"
    assert row["来源群ID"] == "R:1"
    assert row["企业标签"] == "标签A"


def test_merge_account_rows_same_user_across_accounts_merges_sources():
    weibang = [{"微信昵称": "王老板", "来源群ID": "R:1", "数据来源": ["微伴标签"]}]
    sources = [
        {"client_id": 2, "name": "账号A", "friends": [_friend("wx-1")], "room": [_member("wx-1")]},
        {"client_id": 3, "name": "账号B", "friends": [], "room": [_member("wx-1")]},
    ]
    row = merge_account_rows(weibang, sources, ["username"], now_ms=123)[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wx-1"
    assert set(row["数据来源"]) == {"微伴标签", "WeLing好友", "WeLing群成员"}
    assert "冲突说明" not in row


def test_merge_account_rows_room_beats_friend_and_notes_mismatch():
    weibang = [{"微信昵称": "王老板", "数据来源": ["微伴标签"]}]
    sources = [
        {"client_id": 2, "name": "账号A", "friends": [_friend("wx-f")], "room": [_member("wx-r")]},
    ]
    row = merge_account_rows(weibang, sources, ["username"], now_ms=123)[0]
    assert row["微信 user_id"] == "wx-r"
    assert "已按群成员填充" in row["冲突说明"]


def test_merge_account_rows_friend_fallback_when_room_missing():
    weibang = [{"微信昵称": "王老板", "数据来源": ["微伴标签"]}]
    sources = [
        {"client_id": 2, "name": "账号A", "friends": [_friend("wx-f")], "room": []},
    ]
    row = merge_account_rows(weibang, sources, ["username"], now_ms=123)[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wx-f"
    assert "WeLing好友" in row["数据来源"]


def test_merge_account_rows_conflict_within_account_does_not_block_next_account():
    weibang = [{"微信昵称": "王老板", "数据来源": ["微伴标签"]}]
    sources = [
        {"client_id": 2, "name": "账号A", "friends": [], "room": [_member("wx-1"), _member("wx-2")]},
        {"client_id": 3, "name": "账号B", "friends": [], "room": [_member("wx-3")]},
    ]
    row = merge_account_rows(weibang, sources, ["username"], now_ms=123)[0]
    assert row["匹配状态"] == "已匹配"
    assert row["微信 user_id"] == "wx-3"
    assert "账号A" in row["冲突说明"] and "wx-1" in row["冲突说明"]


def test_merge_account_rows_unmatched_stays_unmatched():
    weibang = [{"微信昵称": "王老板", "数据来源": ["微伴标签"]}]
    sources = [
        {"client_id": 2, "name": "账号A", "friends": [_friend("wx-1", "李老板")], "room": []},
    ]
    row = merge_account_rows(weibang, sources, ["username"], now_ms=123)[0]
    assert row["匹配状态"] == "待匹配"
    assert "微信 user_id" not in row


def test_build_existing_index_dual_key_migration():
    legacy = {"record_id": "rec-legacy", "fields": {"微信昵称": "王老板", "匹配状态": "待匹配"}}
    config_row = {"record_id": "rec-config", "fields": {"微信昵称": "王老板", "来源群ID": "R:1",
                                                      "企业标签": "标签A", "微信 user_id": "wx-1"}}
    index, fallback = build_existing_index([legacy, config_row], config_mode=True)
    assert fallback.get("王老板|weibang:tag")["record_id"] == "rec-legacy"
    tagged_key = row_key("王老板", "R:1", None, "标签A")
    assert index.get(tagged_key)["record_id"] == "rec-config"
    # 固定群模式下，已有行全部回退裸键（先到先得），避免与配置模式交叉产生重复行。
    index2, fallback2 = build_existing_index([legacy, config_row], config_mode=False)
    assert fallback2.get("王老板|weibang:tag")["record_id"] == "rec-legacy"


def test_probe_weling_client_finds_binding_user_id(monkeypatch):
    responses = {
        (1, 11035): {"code": 403, "message": "not logged in"},
        (2, 11035): {"code": 200, "data": {"user_id": "1688856455833132", "username": "汪威"}},
        (3, 11035): {"code": 403, "message": "not logged in"},
    }

    def fake_http_json(url, *, method="GET", payload=None, headers=None, timeout=20):
        client_id = (payload or {}).get("client")
        command = (payload or {}).get("type")
        response = responses.get((client_id, command))
        if response is None:
            raise RuntimeError(f"unexpected probe call: {payload}")
        if response.get("code") == 403:
            raise HttpError("HTTP 403", status=403)
        return response

    monkeypatch.setattr("sync_group_members.http_json", fake_http_json)
    client_id, info = probe_weling_client("http://127.0.0.1:8060/api/Client/ExecCommand",
                                          "1688856455833132", 2, max_clients=3, timeout=5)
    assert client_id == 2
    assert info["username"] == "汪威"


def test_probe_weling_client_fails_closed_without_binding(monkeypatch):
    def fake_http_json(url, *, method="GET", payload=None, headers=None, timeout=20):
        raise HttpError("HTTP 403", status=403)

    monkeypatch.setattr("sync_group_members.http_json", fake_http_json)
    client_id, info = probe_weling_client("http://127.0.0.1:8060/api/Client/ExecCommand",
                                          "1688856455833132", 2, max_clients=3, timeout=5)
    assert client_id is None
    assert info == {}
