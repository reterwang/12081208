"""Offline unit coverage for the nickname bridge and its pairing guarantees."""

import pytest
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from middle_platform.contracts import IntegrationUnavailable
from middle_platform.supply_bridge import SupplyBridge, decrypt_wx_nickname
from middle_platform.store import TradeStore
from tests.test_trade_business import Clock


KEY = "00" * 16
GROUP = "R:bridge-fixture-group"


def encrypt(text, key=KEY):
    cipher = AES.new(bytes.fromhex(key), AES.MODE_CBC, iv=b"\x00" * 16)
    return "ENC:v1:" + cipher.encrypt(pad(text.encode("utf-8"), 16)).hex()


@pytest.fixture
def bridge(tmp_path):
    clock = Clock()
    store = TradeStore(tmp_path / "trade.sqlite3", "supply-bridge-test", clock=clock)
    state = {"members": {}, "directory": {}, "feishu": []}

    def member_reader():
        return [{"uid": uid, "joined_wx_nickname": nickname}
                for uid, nickname in state["members"].items()]

    def directory_reader(group_id):
        return dict(state["directory"])

    def feishu_reader():
        return list(state["feishu"])

    bridge = SupplyBridge(store, clock, aes_key_hex=KEY, member_reader=member_reader,
                          directory_reader=directory_reader, feishu_reader=feishu_reader)
    bridge.state = state
    bridge.store = store
    bridge.clock = clock
    return bridge


def test_decrypt_round_trip_and_envelope_rejection():
    plaintext = "A 橙子数码 1号 全新二手手机"
    assert decrypt_wx_nickname(encrypt(plaintext), KEY) == plaintext
    assert decrypt_wx_nickname(None, KEY) is None
    for value in ("", plaintext, "ENC:v2:" + "00" * 16, "ENC:v1:not-hex"):
        with pytest.raises(ValueError):
            decrypt_wx_nickname(value, KEY)
    with pytest.raises(ValueError):
        decrypt_wx_nickname(encrypt(plaintext), "abcd")


def test_plaintext_member_rows_still_bridge(bridge):
    bridge.state["directory"]["sender-1"] = "张三"
    bridge.state["members"]["100"] = "张三"
    assert bridge.resolve("sender-1", GROUP)["doris_uid"] == "100"


def test_exact_nickname_auto_pairs_once_and_survives_nickname_change(bridge):
    bridge.state["directory"]["sender-1"] = "张三"
    bridge.state["members"]["100"] = encrypt("张三")
    assert bridge.resolve("sender-1", GROUP)["doris_uid"] == "100"
    bridge.state["members"]["100"] = encrypt("李四")
    bridge.state["members"]["101"] = encrypt("张三")
    assert bridge.resolve("sender-1", GROUP)["doris_uid"] == "100"


def test_ambiguous_nickname_never_auto_pairs(bridge):
    bridge.state["directory"]["sender-1"] = "张三"
    bridge.state["members"]["100"] = encrypt("张三")
    bridge.state["members"]["101"] = encrypt("张三")
    assert bridge.resolve("sender-1", GROUP) is None


def test_missing_directory_nickname_never_auto_pairs(bridge):
    bridge.state["members"]["100"] = encrypt("张三")
    assert bridge.resolve("sender-1", GROUP) is None


def test_feishu_override_wins_over_frozen_auto_pair(bridge):
    bridge.state["directory"]["sender-1"] = "张三"
    bridge.state["members"]["100"] = encrypt("张三")
    assert bridge.resolve("sender-1", GROUP)["doris_uid"] == "100"
    bridge.state["feishu"].append({"weling_user_id": "sender-1", "doris_uid": "888", "status": "active"})
    bridge.clock.advance(301)
    assert bridge.resolve("sender-1", GROUP)["doris_uid"] == "888"


def test_repair_refreshes_members_and_pairs_unpaired_senders(bridge):
    bridge.state["directory"] = {"sender-1": "张三", "sender-2": "王五"}
    bridge.state["members"] = {"100": encrypt("张三")}
    bridge.resolve("sender-1", GROUP)
    bridge.state["members"]["101"] = encrypt("王五")
    result = bridge.repair(GROUP)
    assert result["paired"] == 1
    assert bridge.resolve("sender-2", GROUP)["doris_uid"] == "101"
    assert bridge.repair(GROUP)["paired"] == 0


def test_repair_respects_limit(bridge):
    bridge.state["directory"] = {f"sender-{index}": f"商户{index}" for index in range(5)}
    bridge.state["members"] = {str(100 + index): encrypt(f"商户{index}") for index in range(5)}
    assert bridge.repair(GROUP, limit=2)["paired"] == 2
    assert bridge.repair(GROUP)["paired"] == 3


def test_unavailable_members_leave_unpaired_without_exception(bridge):
    bridge.state["directory"]["sender-1"] = "张三"

    def unavailable():
        raise IntegrationUnavailable("member table down")

    bridge.member_reader = unavailable
    assert bridge.resolve("sender-1", GROUP) is None
