"""群邀请同步适配：工作台配置校验、账号探测与执行入口。

同步核心在 integrations/group_invite_sync/sync_group_members.py（本机 lark-cli
写飞书，微伴 Cookie 与 WeLing 账号组由工作台配置提供）。本模块只负责把工作台
保存的配置翻译成同步核心的入参，并统一错误与结果结构。
"""
from __future__ import annotations

import sys
import urllib.parse
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from integrations.group_invite_sync.sync_group_members import (  # noqa: E402
    probe_weling_client,
    validate_weling_base_url,
)
from integrations.group_invite_sync.tag_contacts import SIGNUP_ADVISORS


SYNC_APP_TOKEN = "CynNbLb2aaxk25sDCOAcDR5bncd"
SYNC_TABLE_ID = "tbld2T2a85tePs4c"
SYNC_GROUP_CONFIG_TABLE_ID = "tblr30zU5h5SeD4v"
SYNC_ROSTER_TABLE_ID = "tblyQGCaaHwFqQZO"
SYNC_FEISHU_VIA = "cli"

DEFAULT_VALUES = {
    "enabled": False,
    "interval_minutes": 30,
    "weibang_cookie": "",
    "accounts": [],
}
CONFIG_FIELDS = frozenset(DEFAULT_VALUES)
MAX_ACCOUNTS = 16

SIGNUP_TAGS = (
    "侠客联盟小程序-识图扫码用户",
    "侠客汇APP跳转资源顾问入口【指引去小程序】",
    "侠客联盟小程序-发商品底部试图扫码用户",
)
SIGNUP_TABLE = "https://zhuanspirit.feishu.cn/base/NCnib1SUpaLwcJs1lgUczDFantc?table=tblQ0joggKtBALZz"


def default_tag_schedule():
    return {"version": 0, "enabled": False, "interval_minutes": 30, "next_run_at": None,
            "last_run": None, "last_success_at": None,
            "request": {"target": SIGNUP_TABLE, "tags": list(SIGNUP_TAGS), "accounts": dict(SIGNUP_ADVISORS)}}


INVITE_DEFAULT_VALUES = {
    "enabled": False,
    "interval_minutes": 60,
    "run_limit": 20,
    "daily_limit": 100,
}
INVITE_CONFIG_FIELDS = frozenset(INVITE_DEFAULT_VALUES)
INVITE_INTERVAL_RANGE = (5, 1440)
INVITE_RUN_LIMIT_RANGE = (1, 100)
INVITE_DAILY_LIMIT_RANGE = (1, 1000)


def cookie_masked(cookie: str) -> str:
    text = str(cookie or "")
    if not text:
        return ""
    if len(text) <= 12:
        return text[:3] + "…" + text[-3:]
    return text[:8] + "…" + text[-6:]


def _clean_account(account) -> dict:
    if not isinstance(account, dict):
        raise ValueError("WeLing 账号配置须为对象")
    name = str(account.get("name") or "").strip()
    if not name or len(name) > 100 or any(ord(character) < 32 for character in name):
        raise ValueError("WeLing 账号名称须为 1-100 字符")
    base_url = validate_weling_base_url(account.get("base_url"))
    try:
        client_id = int(account.get("client_id"))
    except (TypeError, ValueError):
        raise ValueError(f"账号 {name} 的 client_id 无效") from None
    if not 1 <= client_id <= 9999:
        raise ValueError(f"账号 {name} 的 client_id 无效")
    binding = str(account.get("binding_user_id") or "").strip()
    if binding and (not binding.isdigit() or len(binding) > 32):
        raise ValueError(f"账号 {name} 的绑定 user_id 须为纯数字")
    enabled = bool(account.get("enabled", True))
    timeout = account.get("weiling_timeout_seconds", 5)
    if type(timeout) is not int or not 1 <= timeout <= 30:
        raise ValueError("WeLing 请求超时须为 1-30 秒的整数")
    return {"name": name, "base_url": base_url, "client_id": client_id,
            "binding_user_id": binding, "enabled": enabled, "weiling_timeout_seconds": timeout}


def validate_values(payload, *, keep_cookie: str = "") -> dict:
    """校验并归一化工作台配置；weibang_cookie 为空时保留旧值。"""
    if not isinstance(payload, dict) or not set(payload) <= CONFIG_FIELDS:
        raise ValueError("群邀请同步配置字段无效")
    enabled = payload.get("enabled", DEFAULT_VALUES["enabled"])
    if type(enabled) is not bool:
        raise ValueError("启用开关须为布尔值")
    interval = payload.get("interval_minutes", DEFAULT_VALUES["interval_minutes"])
    if type(interval) is not int or not 5 <= interval <= 1440:
        raise ValueError("同步间隔须为 5-1440 分钟的整数")
    cookie = payload.get("weibang_cookie", "")
    if cookie is None:
        cookie = ""
    if not isinstance(cookie, str) or len(cookie) > 20000:
        raise ValueError("微伴 Cookie 无效")
    cookie = cookie.strip()
    if not cookie:
        cookie = str(keep_cookie or "").strip()
    accounts = payload.get("accounts", [])
    if not isinstance(accounts, list) or len(accounts) > MAX_ACCOUNTS:
        raise ValueError(f"WeLing 账号组最多 {MAX_ACCOUNTS} 个")
    cleaned = [_clean_account(account) for account in accounts]
    return {"enabled": enabled, "interval_minutes": interval,
            "weibang_cookie": cookie, "accounts": cleaned}


def test_account(account: dict, *, probe_max_clients: int = 16,
                 probe_timeout: int = 5) -> dict:
    """测试单个 WeLing 账号连接：11035 探测当前 client 与绑定身份。"""
    cleaned = _clean_account(account)
    try:
        client_id, info = probe_weling_client(cleaned["base_url"], cleaned["binding_user_id"],
                                                  cleaned["client_id"], max_clients=probe_max_clients,
                                                  timeout=cleaned["weiling_timeout_seconds"])
    except Exception as exc:  # 网络/校验错误统一转为结果，不向界面抛出
        return {"ok": False, "error": str(exc), "client_id": None,
                "user_id": "", "username": ""}
    if client_id is None:
        if cleaned["binding_user_id"]:
            error = (f"未在 1-{probe_max_clients} 中找到绑定 user_id（"
                     f"{cleaned['binding_user_id']}）对应的 client，账号身份可能已变化")
        else:
            error = f"未在 1-{probe_max_clients} 中找到可用 client"
        return {"ok": False, "error": error, "client_id": None, "user_id": "", "username": ""}
    user_id = str(info.get("user_id") or "").strip()
    username = str(info.get("username") or info.get("name") or "").strip()
    return {"ok": True, "client_id": client_id, "user_id": user_id, "username": username,
            "binding_matches": not cleaned["binding_user_id"] or user_id == cleaned["binding_user_id"]}


def execute_sync(values: dict) -> tuple[dict, list[str]]:
    """执行一次同步；返回 (统计, 过程行)。异常直接上抛，由调用方记录失败。"""
    from integrations.group_invite_sync import sync_group_members

    config = {
        "weibang_cookie": values["weibang_cookie"],
        "weibang_tags": [],
        "weiling_accounts": values["accounts"],
        "feishu_app_token": SYNC_APP_TOKEN,
        "feishu_table_id": SYNC_TABLE_ID,
        "feishu_group_config_table_id": SYNC_GROUP_CONFIG_TABLE_ID,
        "feishu_roster_table_id": SYNC_ROSTER_TABLE_ID,
        "feishu_via": SYNC_FEISHU_VIA,
        "group_config_mode": "on",
        "verbose": False,
    }
    lines: list[str] = []

    def report(message):
        lines.append(str(message))

    stats = sync_group_members.run_sync(config, reporter=report)
    return stats, lines


def tag_sync_request(payload, values):
    from integrations.group_invite_sync import tag_contacts, sync_group_members

    tags = payload.get("tags")
    if (not isinstance(tags, list) or not 1 <= len(tags) <= 50
            or any(not isinstance(item, str) or not 1 <= len(item.strip()) <= 200 for item in tags)):
        raise ValueError("请提供 1 至 50 个微伴企业标签名或标签 ID")
    if not values.get("weibang_cookie"):
        raise ValueError("请先在群邀请同步中保存微伴接入配置，无需开启定时同步")
    target = payload.get("target", "")
    if target != "" or payload.get("action") != "preview":
        target, _, table_id = tag_contacts.table_coordinates(target)
        if table_id in (SYNC_TABLE_ID, SYNC_GROUP_CONFIG_TABLE_ID, SYNC_ROSTER_TABLE_ID,
                        sync_group_members.USER_CONFIG["feishu_account_swap_table_id"]):
            raise ValueError("请使用独立的客户名单数据表，避免影响群邀请相关记录")
    selections = payload.get("accounts")
    tag_contacts.select_accounts(selections, values["accounts"])
    return {"tags": list(dict.fromkeys(item.strip() for item in tags)), "target": target,
            "accounts": {key: value.strip() for key, value in selections.items()}}


def validate_invite_values(payload) -> dict:
    """校验并归一化自动拉人配置（独立开关与间隔；账号组沿用同步配置）。"""
    if not isinstance(payload, dict) or not set(payload) <= INVITE_CONFIG_FIELDS:
        raise ValueError("自动拉人配置字段无效")
    enabled = payload.get("enabled", INVITE_DEFAULT_VALUES["enabled"])
    if type(enabled) is not bool:
        raise ValueError("自动拉人开关须为布尔值")
    interval = payload.get("interval_minutes", INVITE_DEFAULT_VALUES["interval_minutes"])
    if type(interval) is not int or not INVITE_INTERVAL_RANGE[0] <= interval <= INVITE_INTERVAL_RANGE[1]:
        raise ValueError(f"拉人间隔须为 {INVITE_INTERVAL_RANGE[0]}-{INVITE_INTERVAL_RANGE[1]} 分钟的整数")
    run_limit = payload.get("run_limit", INVITE_DEFAULT_VALUES["run_limit"])
    if type(run_limit) is not int or not INVITE_RUN_LIMIT_RANGE[0] <= run_limit <= INVITE_RUN_LIMIT_RANGE[1]:
        raise ValueError(f"单次拉人上限须为 {INVITE_RUN_LIMIT_RANGE[0]}-{INVITE_RUN_LIMIT_RANGE[1]} 的整数")
    daily_limit = payload.get("daily_limit", INVITE_DEFAULT_VALUES["daily_limit"])
    if (type(daily_limit) is not int
            or not INVITE_DAILY_LIMIT_RANGE[0] <= daily_limit <= INVITE_DAILY_LIMIT_RANGE[1]):
        raise ValueError(f"每日拉人上限须为 {INVITE_DAILY_LIMIT_RANGE[0]}-{INVITE_DAILY_LIMIT_RANGE[1]} 的整数")
    return {"enabled": enabled, "interval_minutes": interval,
            "run_limit": run_limit, "daily_limit": daily_limit}


def execute_invite(values: dict, sync_values: dict, *, dry_run: bool = False,
                   max_per_run: int | None = None, max_daily_remaining: int | None = None) -> tuple[dict, list[str]]:
    """执行一次自动拉人；返回 (统计, 过程行)。异常直接上抛，由调用方记录失败。"""
    from integrations.group_invite_sync import sync_group_members

    config = {
        "weiling_accounts": sync_values.get("accounts") or [],
        "feishu_app_token": SYNC_APP_TOKEN,
        "feishu_table_id": SYNC_TABLE_ID,
        "feishu_group_config_table_id": SYNC_GROUP_CONFIG_TABLE_ID,
        "feishu_via": SYNC_FEISHU_VIA,
        "group_config_mode": "on",
        "verbose": False,
    }
    lines: list[str] = []

    def report(message):
        lines.append(str(message))

    stats = sync_group_members.run_group_invites(
        config, dry_run=dry_run,
        max_per_run=int(values.get("run_limit") if max_per_run is None else max_per_run),
        max_daily_remaining=int(values.get("daily_limit")
                                if max_daily_remaining is None else max_daily_remaining),
        reporter=report)
    return stats, lines
