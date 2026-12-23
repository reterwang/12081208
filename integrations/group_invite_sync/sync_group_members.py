# -*- coding: utf-8 -*-
"""微伴标签客户 + WeLing 群成员/好友 -> 飞书多维表格，按微信昵称关联。

两种运行模式：

1. 群配置表模式（默认）：读取飞书「自动拉人群配置」表（群名称 / 微伴标签名 /
   WeLing conversation_id / 启用），逐行按微伴企业标签拉客户，再按群名称经
   11038 自动补全 conversation_id，调用 11040 群成员（优先）与 11037 好友
   （兜底）补充 user_id 等 WeLing 字段，合并写回主表。支持多 WeLing 账号
   （多台电脑）：每个账号先经 11035 按绑定 user_id 探测当前 client_id，
   同一客户被多账号命中时保留先写入的 user_id，冲突写入「冲突说明」。

2. 固定群模式（旧）：--weiling-group 指定 conversation_id，不读群配置表。

运行：python sync_group_members.py --once | --loop
参数默认值见 USER_CONFIG；命令行参数覆盖默认值。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable

# ============================ 可编辑配置 ============================
USER_CONFIG: dict[str, Any] = {
    # --- 微伴助手（weibanzhushou.com）---
    "weibang_cookie_env": "WB_COOKIE",
    "weibang_cookie_file": "cookie.txt",
    "weibang_cookie": "",             # 直接传入的 Cookie（工作台配置用），优先于 env / 文件
    "weibang_tags": ["侠客联盟麒麟贸易群-符合标准"],  # 固定群模式默认标签；群配置表模式以表内标签为准
    "weibang_tags_union": "or",        # or / and
    "weibang_page_size": 500,
    "weibang_member_limit": 0,         # 每次运行最多处理的微伴客户数，0 不限
    "weibang_timeout_seconds": 30,
    # --- WeLing ---
    "weiling_base_url": "http://127.0.0.1:8060/api/client/ExecCommand",
    "weiling_clients": [2],            # 固定群模式 / 无账号组时的 client_id 列表
    "weiling_groups": [],              # 固定群模式 11040 群成员主关联源；有值则不再用群配置表
    "weiling_accounts": [],            # 群配置表模式账号组：[{"name","base_url","client_id","binding_user_id","enabled"}]
    "weiling_probe_max_clients": 16,   # 11035 探测 client 1..N 的上限
    "weiling_probe_timeout_seconds": 5,
    "weiling_page_size": 100,
    "weiling_timeout_seconds": 20,
    "weiling_nickname_fields": ["username", "realname", "nickname"],
    # --- 飞书多维表格 ---
    "feishu_app_id_env": "FEISHU_APP_ID",
    "feishu_app_secret_env": "FEISHU_APP_SECRET",
    "feishu_app_token_env": "FEISHU_APP_TOKEN",
    "feishu_table_id_env": "FEISHU_TABLE_ID",
    "feishu_app_token": "CynNbLb2aaxk25sDCOAcDR5bncd",
    "feishu_table_id": "tbld2T2a85tePs4c",
    "feishu_group_config_table_id": "tblr30zU5h5SeD4v",  # 群配置表：群名称/微伴标签名/WeLing conversation_id/启用
    "feishu_roster_table_id": "tblyQGCaaHwFqQZO",  # 群成员实况表：11040 实测在群名单与对账
    "feishu_roster_table_id_env": "FEISHU_ROSTER_TABLE_ID",
    "feishu_account_swap_table_id": "tblvfggUKwDgqtGA",  # 商户换号记录：人工填昵称，系统回填 user_id/生效时间/状态
    "roster_absence_rounds": 3,       # 连续缺席多少轮成功扫描才判定已退群
    # 内部员工名单（微信昵称精确匹配，含 WeLing 群内昵称别名）；
    # 实况表「成员身份」与「邀请人类型」据此判定，名单内成员的 user_id 视为内部账号。
    "internal_employee_nicknames": [
        "侠客联盟·资源顾问-大麦", "侠客联盟·资源顾问-小麦", "侠客联盟-群规助手",
        "侠客联盟-AI小助手", "boni", "V", "王伟 侠客汇", "佳什么丽", "18",
        "武月", "liber", "金丽华", "tameless-水木", "🥥", "马鹏飞", "果果",
        "福尔摩思雨", "。。。。。。", "lizhi", "Stan", "紫微",
        "侠客联盟.交易顾问",
    ],
    "feishu_timeout_seconds": 20,
    "feishu_via": "cli",               # api=应用凭据直连；cli=本机 lark-cli 用户身份
    "group_config_mode": "auto",       # on=群配置表；off=固定群；auto=有配置表且未指定固定群时用配置表
    # --- 调度与行为 ---
    "interval_minutes": 30,
    "dry_run": False,
    "verbose": False,
}

WEIBANG_BASE = "https://weibanzhushou.com/api"
WEIBANG_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
FEISHU_BASE = "https://open.feishu.cn/open-apis"

# 与飞书表字段名保持一致；顺序无关，仅用于生成字段值。
TEXT_FIELDS = ("微信昵称", "WeLing 微信昵称", "备注名", "群昵称", "external_userid",
               "微信 user_id", "acctid", "私聊会话ID", "来源群ID", "来源群名称",
               "企业标签", "冲突说明", "拉人失败原因", "目标群", "user_id来源账号")
SELECT_FIELDS = ("匹配状态", "拉人状态", "邀请人类型", "在群状态", "对账状态", "状态")
MULTI_SELECT_FIELDS = ("数据来源", "报名来源")
NUMBER_FIELDS = ("WeLing client_id", "缺席轮数")
DATETIME_FIELDS = ("最近同步时间", "拉人时间", "入群时间", "首次发现时间",
                   "最近在群时间", "离开群时间", "生效时间")
CHECKBOX_FIELDS = ("是否已退群", "是否管理员")
LINK_FIELDS = ("关联拉人记录", "实况关联")
PRESERVED_STATUS_FIELDS = ("拉人状态", "拉人失败原因", "目标群", "拉人时间")
# 微伴为主表；这些字段在微伴为空时用 WeLing 侧的值补充。
WELING_SUPPLEMENT_FIELDS = ("备注名", "群昵称")
GROUP_CONFIG_FIELDS = ("群名称", "微伴标签名", "WeLing conversation_id", "启用", "备注")


def normalize_nickname(value: Any) -> str:
    """微信昵称规范化：全角转半角、去空白、大小写归一，用于关联键。"""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    return "".join(text.split()).casefold()


def first_text(*values: Any) -> str:
    for value in values:
        if value is not None:
            text = str(value).strip()
            if text:
                return text
    return ""


def comma_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value).split(",") if item.strip()]


def _link_ids(value: Any) -> list[str]:
    """把 link 字段 CellValue 归一化成 record_id 字符串列表。"""
    if not value:
        return []
    if isinstance(value, (str, int)):
        return [str(value)]
    ids: list[str] = []
    items = value if isinstance(value, (list, tuple)) else ()
    for item in items:
        if isinstance(item, dict):
            text = first_text(item.get("id"), item.get("record_id"))
        else:
            text = first_text(item)
        if text:
            ids.append(text)
    return ids


def split_id_lines(value: Any) -> set[str]:
    """把多行/逗号分隔的 user_id 清单解析为集合。"""
    if not value:
        return set()
    text = str(value)
    for separator in (",", "，", "、", ";", "；", "\r", "\t", " "):
        text = text.replace(separator, "\n")
    return {part.strip() for part in text.split("\n") if part.strip()}


class HttpError(RuntimeError):
    def __init__(self, message: str, status: int = 0, code: Any = ""):
        super().__init__(message)
        self.status = status
        self.code = code


def http_json(url: str, *, method: str = "GET", payload: dict | None = None,
              headers: dict | None = None, timeout: int = 20) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request_headers = {"Accept": "application/json", **dict(headers or {})}
    if body is not None:
        request_headers["Content-Type"] = "application/json; charset=utf-8"
    request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except OSError:
                pass
            raise HttpError(f"HTTP {exc.code} {detail}", status=exc.code) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt == 2:
                raise HttpError(f"请求失败: {exc}", status=503) from exc
            time.sleep(0.4 * (attempt + 1))
    raise HttpError(f"请求失败: {last_error}", status=503)


class WeibangClient:
    """微伴助手（weibanzhushou.com）标签客户读取。"""

    def __init__(self, cookie: str, *, timeout: int = 30, page_size: int = 500):
        self.cookie = str(cookie or "").strip()
        if not self.cookie:
            raise ValueError("微伴 Cookie 未配置（--cookie / WB_COOKIE / cookie.txt）")
        self.timeout = timeout
        self.page_size = page_size

    def _headers(self) -> dict:
        return {
            "User-Agent": WEIBANG_UA,
            "Referer": "https://weibanzhushou.com/",
            "Cookie": self.cookie,
        }

    def _get(self, path: str, params: dict | None = None) -> Any:
        url = WEIBANG_BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return http_json(url, headers=self._headers(), timeout=self.timeout)

    def _post(self, path: str, params: dict | None = None, body: dict | None = None) -> Any:
        url = WEIBANG_BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return http_json(url, method="POST", payload=body or {}, headers=self._headers(),
                         timeout=self.timeout)

    def tag_catalog(self) -> list[tuple[str, str]]:
        data = self._get("/external_user_tag/list")
        if data.get("success") is False:
            raise HttpError("微伴标签目录读取失败", code=data.get("status_code"))
        found = []
        for group in data.get("tag_group_list") or []:
            for tag in group.get("tag_list") or []:
                ext_id = str(tag.get("ext_id") or "").strip()
                name = str(tag.get("name") or "").strip()
                if ext_id:
                    found.append((ext_id, name))
        return found

    def tag_ids(self, tags: Iterable[str]) -> list[str]:
        wanted = {str(tag).strip() for tag in tags if str(tag).strip()}
        if not wanted:
            return []
        return [ext_id for ext_id, name in self.tag_catalog() if name in wanted or ext_id in wanted]

    def tag_customers(self, tag_ids: Iterable[str], union_type: str,
                      member_limit: int = 0, *, strict: bool = False) -> list[dict]:
        ids = [str(item) for item in tag_ids if str(item).strip()]
        if not ids:
            return []
        customers: list[dict] = []
        offset = 0
        while True:
            data = self._post("/external_user/list/v2", params={
                "offset": offset, "limit": self.page_size,
                "tags_union_type": union_type or "or",
                "source": "customer_management", "to_hide": "true",
                "hide_list": '["phone_number"]'}, body={"tag_list": ids})
            if not data.get("success"):
                raise HttpError("微伴标签客户接口失败", code=data.get("status_code"))
            batch = data.get("external_user_list") or []
            if strict and not isinstance(data.get("external_user_list"), list):
                raise HttpError("微伴未返回标签客户列表")
            customers.extend(batch)
            total = int(data["total_count"]) if data.get("total_count") is not None else None
            if member_limit and len(customers) >= member_limit:
                customers = customers[:member_limit]
                break
            if not strict:
                if not batch or len(customers) >= (total or 0):
                    break
                offset += len(batch)
                continue
            more = data.get("has_next", data.get("has_more"))
            if more is not None and type(more) is not bool:
                raise HttpError("微伴标签客户分页标识无效")
            if total is not None and len(customers) >= total:
                if len(customers) != total or more is True:
                    raise HttpError("微伴标签客户总数与分页结果不符")
                break
            if total is None and (more is False or more is None and len(batch) < self.page_size):
                break
            next_offset = int(data.get("next_offset", offset + len(batch)))
            if (not batch or more is False or next_offset <= offset
                    or total is None and offset and batch == customers[-2 * len(batch):-len(batch)]):
                raise HttpError("微伴标签客户分页不完整")
            offset = next_offset
        return customers


class WeLingClient:
    """WeLing ExecCommand 只读调用：账号信息、群列表、外部联系人与群成员。"""

    def __init__(self, base_url: str, *, timeout: int = 20, page_size: int = 100):
        self.base_url = str(base_url or "").rstrip("/")
        if not self.base_url:
            raise ValueError("WeLing base_url 未配置")
        self.timeout = timeout
        self.page_size = page_size

    def exec_command(self, command_type: int, data: dict, client_id: int) -> dict:
        payload = {"type": command_type, "data": data, "client": int(client_id), "getData": True}
        result = http_json(self.base_url, method="POST", payload=payload, timeout=self.timeout)
        if not isinstance(result, dict):
            raise HttpError("WeLing 返回格式无效", code="invalid")
        code = result.get("code")
        if code not in (None, 200, "200", 0, "0"):
            raise HttpError(f"WeLing ExecCommand 失败: code={code}, message={result.get('message')}",
                            code=code)
        return result

    def self_info(self, client_id: int) -> dict:
        result = self.exec_command(11035, {}, client_id)
        return result.get("data") if isinstance(result.get("data"), dict) else {}

    def external_contacts(self, client_id: int, *, strict: bool = False) -> list[dict]:
        contacts: list[dict] = []
        page_num = 1
        while True:
            result = self.exec_command(11037, {"page_num": page_num, "page_size": self.page_size},
                                       client_id)
            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            batch = [contact for contact in data.get("user_list") or []
                     if isinstance(contact, dict)]
            if strict and (not isinstance(data.get("user_list"), list)
                           or len(batch) != len(data["user_list"])
                           or not batch and (page_num > 1 or data.get("has_more"))
                           or page_num > 1 and batch == contacts[-len(batch):]):
                raise HttpError("微零外部联系人分页不完整")
            contacts.extend(batch)
            has_more = data.get("has_more")
            if strict:
                if has_more is not None and type(has_more) is not bool:
                    raise HttpError("微零外部联系人分页标识无效")
                if has_more is None and data.get("total_page") is None and len(batch) >= self.page_size:
                    raise HttpError("微零外部联系人缺少分页标识")
                if has_more is False and int(data.get("total_page") or 0) > page_num:
                    raise HttpError("微零外部联系人分页标识冲突")
            if not batch or has_more is False:
                break
            if has_more is True:
                page_num += 1
                continue
            try:
                total_page = max(page_num, int(data.get("total_page") or page_num))
            except (TypeError, ValueError):
                if strict:
                    raise HttpError("微零外部联系人页数无效") from None
                total_page = page_num
            if page_num >= total_page:
                break
            page_num += 1
        if strict and data.get("total") is not None and len(contacts) != int(data["total"]):
            raise HttpError("微零外部联系人总数与分页结果不符")
        return contacts

    def room_list(self, client_id: int, *, max_pages: int = 200) -> list[dict]:
        rooms: list[dict] = []
        page_num = 1
        while page_num <= max_pages:
            result = self.exec_command(11038, {"page_num": page_num, "page_size": self.page_size},
                                       client_id)
            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            batch = [room for room in data.get("room_list") or [] if isinstance(room, dict)]
            rooms.extend(batch)
            if not data.get("has_more") or not batch:
                break
            page_num += 1
        return rooms

    def find_room(self, client_id: int, room_name: str) -> dict | None:
        """按群名称（规范化后）在 11038 群列表中定位 conversation_id。"""
        target = normalize_nickname(room_name)
        if not target:
            return None
        page_num = 1
        while page_num <= 200:
            result = self.exec_command(11038, {"page_num": page_num, "page_size": self.page_size},
                                       client_id)
            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            for room in data.get("room_list") or []:
                if not isinstance(room, dict):
                    continue
                for field in ("room_name", "group_name", "nickname", "name"):
                    if normalize_nickname(room.get(field)) == target:
                        return room
            if not data.get("has_more"):
                return None
            page_num += 1
        return None

    def group_members(self, conversation_id: str, client_id: int) -> list[dict]:
        members: list[dict] = []
        page_num = 1
        while True:
            result = self.exec_command(11040, {
                "conversation_id": str(conversation_id),
                "page_num": page_num, "page_size": self.page_size}, client_id)
            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            batch = [member for member in data.get("member_list") or []
                     if isinstance(member, dict)]
            members.extend(batch)
            has_more = data.get("has_more")
            if not batch or has_more is False:
                break
            if has_more is True:
                page_num += 1
                continue
            try:
                total_page = max(page_num, int(data.get("total_page") or page_num))
            except (TypeError, ValueError):
                total_page = page_num
            if page_num >= total_page:
                break
            page_num += 1
        return members

    def invite_members(self, user_ids: list, conversation_id: str, client_id: int) -> dict:
        """11060 邀请好友进群；返回 ExecCommand 原始响应（data.state=completed 为完成）。"""
        ids = [str(user_id) for user_id in user_ids if str(user_id).strip()]
        if not ids:
            raise ValueError("11060 邀请名单不能为空")
        return self.exec_command(11060, {
            "user_list": ids, "conversation_id": str(conversation_id)}, client_id)


def validate_weling_base_url(value: Any) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 500:
        raise ValueError("WeLing ExecCommand 地址无效")
    try:
        parsed = urllib.parse.urlsplit(text)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or parsed.port in (None, 0)
                or parsed.path.rstrip("/").lower() != "/api/client/execcommand"):
            raise ValueError
    except ValueError:
        raise ValueError("WeLing 地址须为 http(s)://主机:端口/api/Client/ExecCommand，不含账号与查询参数") from None
    return text


def probe_weling_client(base_url: str, binding_user_id: Any, fallback_client_id: Any, *,
                        max_clients: int = 16, timeout: int = 5,
                        stop_on_transport_error: bool = False) -> tuple[int | None, dict]:
    """按绑定 user_id 经 11035 探测当前 client_id，client_id 漂移时自动找回。

    优先尝试配置的 client_id（兜底值），再按顺序探测 1..max_clients。
    binding_user_id 为空时返回第一个可用的 client。找不到返回 (None, {})。
    """
    client = WeLingClient(validate_weling_base_url(base_url), timeout=timeout, page_size=100)
    binding = str(binding_user_id or "").strip()
    candidates: list[int] = []
    if fallback_client_id not in (None, ""):
        try:
            candidates.append(int(fallback_client_id))
        except (TypeError, ValueError):
            pass
    for index in range(1, max(int(max_clients or 16), 1) + 1):
        if index not in candidates:
            candidates.append(index)
    for client_id in candidates:
        try:
            info = client.self_info(client_id)
        except HttpError as exc:
            if stop_on_transport_error and exc.status == 503:
                raise
            continue
        user_id = str(info.get("user_id") or "").strip()
        if not user_id:
            continue
        if not binding or user_id == binding:
            return client_id, info
    return None, {}


def parse_account_spec(value: Any) -> dict:
    """把 name,base_url,client_id,binding_user_id 文本解析为账号配置。"""
    if isinstance(value, dict):
        account = dict(value)
    elif isinstance(value, str):
        parts = [part.strip() for part in value.split(",")]
        if len(parts) != 4:
            raise ValueError(f"账号参数格式无效（应为 name,base_url,client_id,binding_user_id）: {value}")
        account = {"name": parts[0], "base_url": parts[1], "client_id": parts[2],
                   "binding_user_id": parts[3], "enabled": True}
    else:
        raise ValueError("WeLing 账号参数格式无效")
    name = str(account.get("name") or "").strip()
    if not name or len(name) > 100:
        raise ValueError("WeLing 账号名称须为 1-100 字符")
    client_id = account.get("client_id")
    try:
        client_id = int(client_id)
    except (TypeError, ValueError):
        raise ValueError(f"账号 {name} 的 client_id 无效") from None
    if not 1 <= client_id <= 9999:
        raise ValueError(f"账号 {name} 的 client_id 无效")
    binding = str(account.get("binding_user_id") or "").strip()
    if binding and (not binding.isdigit() or len(binding) > 32):
        raise ValueError(f"账号 {name} 的绑定 user_id 须为纯数字")
    return {"name": name, "base_url": validate_weling_base_url(account.get("base_url")),
            "client_id": client_id, "binding_user_id": binding,
            "enabled": account.get("enabled", True) is not False}


def resolve_weling_accounts(config: dict) -> list[dict]:
    """把配置解析为账号列表并完成 11035 探测；探测失败按账号记错误（fail closed）。"""
    accounts = []
    for item in config.get("weiling_accounts") or []:
        accounts.append(parse_account_spec(item))
    if not accounts:
        base_url = first_text(config.get("weiling_base_url"))
        if base_url:
            for client_id in comma_list(config.get("weiling_clients")):
                accounts.append({"name": f"client {client_id}", "base_url": validate_weling_base_url(base_url),
                                 "client_id": int(client_id), "binding_user_id": "", "enabled": True})
    max_clients = int(config.get("weiling_probe_max_clients") or 16)
    probe_timeout = int(config.get("weiling_probe_timeout_seconds") or 5)
    resolved: list[dict] = []
    for account in accounts:
        entry = {"name": account["name"], "base_url": account["base_url"],
                 "configured_client_id": account["client_id"],
                 "binding_user_id": account["binding_user_id"],
                 "enabled": account["enabled"], "client_id": None, "user_id": "",
                 "username": "", "ok": True, "error": ""}
        if not account["enabled"]:
            entry["ok"] = False
            entry["error"] = "账号已停用"
            resolved.append(entry)
            continue
        try:
            client_id, info = probe_weling_client(account["base_url"], account["binding_user_id"],
                                                  account["client_id"], max_clients=max_clients,
                                                  timeout=probe_timeout)
        except (HttpError, ValueError) as exc:
            client_id, info = None, {}
            entry["error"] = str(exc)
        if client_id is None:
            entry["ok"] = False
            if not entry["error"]:
                if account["binding_user_id"]:
                    entry["error"] = (f"未在 1-{max_clients} 中找到绑定 user_id（"
                                      f"{account['binding_user_id']}）对应的 client，账号身份可能已变化")
                else:
                    entry["error"] = f"未在 1-{max_clients} 中找到可用 client"
        else:
            entry["client_id"] = client_id
            entry["user_id"] = first_text(info.get("user_id"))
            entry["username"] = first_text(info.get("username"), info.get("name"))
        resolved.append(entry)
    return resolved


class FeishuBitableClient:
    """飞书多维表格读写（租户 token），需要应用具备 bitable 记录读写权限。"""

    def __init__(self, app_id: str, app_secret: str, app_token: str, table_id: str, *,
                 timeout: int = 20):
        self.app_id = str(app_id or "").strip()
        self.app_secret = str(app_secret or "").strip()
        self.app_token = str(app_token or "").strip()
        self.table_id = str(table_id or "").strip()
        self.timeout = timeout
        self._token = ""
        self._token_expires_at = 0.0
        if not self.app_id or not self.app_secret:
            raise ValueError("飞书应用凭据未配置（FEISHU_APP_ID / FEISHU_APP_SECRET）")
        if not self.app_token or not self.table_id:
            raise ValueError("飞书多维表格未配置（FEISHU_APP_TOKEN / FEISHU_TABLE_ID）")

    def _token_request(self) -> str:
        if self._token and self._token_expires_at > time.time() + 60:
            return self._token
        payload = http_json(
            FEISHU_BASE + "/auth/v3/tenant_access_token/internal",
            method="POST",
            payload={"app_id": self.app_id, "app_secret": self.app_secret},
            timeout=self.timeout)
        if not isinstance(payload, dict) or int(payload.get("code") or 0) != 0:
            raise HttpError(f"飞书 token 获取失败: {payload}", code=payload.get("code") if isinstance(payload, dict) else "")
        self._token = str(payload["tenant_access_token"])
        self._token_expires_at = time.time() + max(60, int(payload.get("expire") or 7200) - 300)
        return self._token

    def _request(self, method: str, path: str, payload: dict | None = None) -> Any:
        url = FEISHU_BASE + path
        headers = {"Authorization": "Bearer " + self._token_request()}
        return http_json(url, method=method, payload=payload, headers=headers, timeout=self.timeout)

    def all_records(self) -> tuple[list[dict], dict[str, str]]:
        """返回 (records, {字段ID: 字段名})，records 的 fields 用字段名索引。"""
        field_names: dict[str, str] = {}
        page_token = ""
        while True:
            suffix = "&page_token=" + urllib.parse.quote(page_token) if page_token else ""
            result = self._request("GET", f"/bitable/v1/apps/{self.app_token}/tables/"
                                          f"{self.table_id}/fields?page_size=100{suffix}")
            data = result.get("data") if isinstance(result, dict) else {}
            for item in data.get("items") or []:
                if isinstance(item, dict):
                    field_names[str(item.get("field_id") or "")] = str(item.get("field_name") or "")
            if not data.get("has_more"):
                break
            page_token = str(data.get("page_token") or "")
        records: list[dict] = []
        page_token = ""
        while True:
            suffix = "&page_token=" + urllib.parse.quote(page_token) if page_token else ""
            result = self._request("GET", f"/bitable/v1/apps/{self.app_token}/tables/"
                                          f"{self.table_id}/records?page_size=500{suffix}")
            data = result.get("data") if isinstance(result, dict) else {}
            for item in data.get("items") or []:
                if not isinstance(item, dict):
                    continue
                raw = item.get("fields") or {}
                fields = {field_names.get(key, key): value for key, value in raw.items()}
                records.append({"record_id": str(item.get("record_id") or ""), "fields": fields})
            if not data.get("has_more"):
                break
            page_token = str(data.get("page_token") or "")
        return records, field_names

    def batch_create(self, rows: list[dict]) -> list[str]:
        record_ids: list[str] = []
        for chunk in chunks(rows, 400):
            result = self._request("POST", f"/bitable/v1/apps/{self.app_token}/tables/"
                                           f"{self.table_id}/records/batch_create",
                                   {"records": [{"fields": row} for row in chunk]})
            if not isinstance(result, dict) or int(result.get("code") or 0) != 0:
                raise HttpError(f"飞书记录创建失败: {result}")
            data = result.get("data") if isinstance(result, dict) else {}
            for item in data.get("records") or []:
                if isinstance(item, dict):
                    record_id = first_text(item.get("record_id"), item.get("id"))
                    if record_id:
                        record_ids.append(record_id)
        return record_ids

    def batch_update(self, rows: list[tuple[str, dict]], *, include_nulls: bool = False) -> None:
        """批量更新；include_nulls 时 None 值显式写入 null，用于清除文本/日期等单元格。"""
        for chunk in chunks(rows, 400):
            result = self._request("POST", f"/bitable/v1/apps/{self.app_token}/tables/"
                                           f"{self.table_id}/records/batch_update",
                                   {"records": [{"record_id": record_id, "fields": {
                                       name: value for name, value in fields.items()
                                       if include_nulls or value is not None}}
                                                for record_id, fields in chunk]})
            if not isinstance(result, dict) or int(result.get("code") or 0) != 0:
                raise HttpError(f"飞书记录更新失败: {result}")


class FeishuCliBackend:
    """通过本机 lark-cli（用户身份）读写多维表格，作为无应用凭据时的兜底。"""

    def __init__(self, app_token: str, table_id: str, *, cli: str = "lark-cli",
                 identity: str = "user", timeout: int = 120):
        self.app_token = str(app_token or "").strip()
        self.table_id = str(table_id or "").strip()
        self.cli = cli
        self.identity = identity
        self.timeout = timeout
        self.work_dir = str(Path(__file__).resolve().parent)
        if not self.app_token or not self.table_id:
            raise ValueError("飞书多维表格未配置（FEISHU_APP_TOKEN / FEISHU_TABLE_ID）")

    def _run(self, command: str, payload: dict | list | None = None,
             extra: list[str] | None = None) -> dict:
        target = [] if command == "+url-resolve" else ["--base-token", self.app_token, "--table-id", self.table_id]
        args = [self.cli, "base", command, *target, "--as", self.identity,
                *list(extra or []), "--format", "json"]
        use_shell = False
        if os.name == "nt":
            for candidate in (self.cli + ".cmd", self.cli + ".ps1", self.cli):
                resolved = shutil.which(candidate)
                if resolved:
                    args[0] = resolved
                    if resolved.lower().endswith((".cmd", ".bat")):
                        use_shell = True
                    elif resolved.lower().endswith(".ps1"):
                        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                "-File", resolved, *args[1:]]
                    break
        temp_file: Path | None = None
        if payload is not None:
            temp_file = Path(self.work_dir) / f".tmp_sync_{uuid.uuid4().hex}.json"
            temp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            args.extend(["--json", "@" + temp_file.name])
        try:
            invocation = subprocess.list2cmdline(args) if use_shell else args
            result = subprocess.run(invocation, capture_output=True, text=True, shell=use_shell, cwd=self.work_dir,
                                    encoding="utf-8", errors="replace", timeout=self.timeout)
            if result.returncode != 0:
                raise HttpError(f"lark-cli {command} 失败: {(result.stderr or '').strip()[:300]}")
            output = json.loads(result.stdout)
            if not output.get("ok"):
                raise HttpError(f"lark-cli {command} 失败: {output}")
            return output
        finally:
            if temp_file is not None:
                temp_file.unlink(missing_ok=True)

    def all_records(self, *, fields: Iterable[str] = ()) -> tuple[list[dict], dict[str, str]]:
        records: list[dict] = []
        offset = 0
        fields = tuple(fields)
        projection = [argument for name in fields for argument in ("--field-id", name)]
        while True:
            output = self._run("+record-list", extra=["--offset", str(offset), "--limit", "200", *projection])
            data = output.get("data") or {}
            names = data.get("fields") or []
            matrix = data.get("data") or []
            record_ids = data.get("record_id_list") or []
            if projection and (not isinstance(data.get("data"), list) or len(record_ids) != len(matrix)
                               or data.get("has_more") and not matrix or matrix and not set(fields).issubset(names)):
                raise HttpError("飞书名单记录读取不完整")
            for index, row in enumerate(matrix):
                cells = {name: value for name, value in zip(names, row) if value is not None}
                records.append({"record_id": str(record_ids[index]) if index < len(record_ids) else "",
                                "fields": cells})
            if not data.get("has_more") or not matrix:
                break
            offset += len(matrix)
        return records, {}

    def batch_create(self, rows: list[dict]) -> list[str]:
        record_ids: list[str] = []
        for chunk in chunks(rows, 200):
            payload = {"create_records": [
                {name: cli_cell(name, value) for name, value in row.items()
                 if cli_cell(name, value) is not None} for row in chunk]}
            output = self._run("+record-batch-create", payload)
            data = output.get("data") or {}
            batch_ids = [str(item) for item in (data.get("record_id_list") or [])]
            if not batch_ids:
                batch_ids = [first_text(item.get("record_id"), item.get("id"))
                             for item in (data.get("records") or [])
                             if isinstance(item, dict)
                             and first_text(item.get("record_id"), item.get("id"))]
            record_ids.extend(batch_ids)
        return record_ids

    def batch_update(self, rows: list[tuple[str, dict]], *, include_nulls: bool = False) -> None:
        for chunk in chunks(rows, 200):
            payload = {"update_records": {
                record_id: {name: cli_cell(name, value) for name, value in fields.items()
                            if include_nulls or cli_cell(name, value) is not None}
                for record_id, fields in chunk}}
            self._run("+record-batch-update", payload)


def chunks(items: list, size: int) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


# ---------------------------- 行构建与关联 ----------------------------

def weibang_tag_row(customer: dict) -> dict | None:
    """把微伴企业标签客户转成主表行（数据来源 微伴标签）。"""
    nickname = first_text(customer.get("name"))
    if not normalize_nickname(nickname):
        return None
    relation = customer.get("staff_relation") or {}
    return {
        "微信昵称": nickname,
        "备注名": first_text(relation.get("remark") if isinstance(relation, dict) else ""),
        "数据来源": ["微伴标签"],
    }


def weling_contact_row(contact: dict, client_id: int, nickname_fields: Iterable[str]) -> dict | None:
    nickname = first_text(*(contact.get(field) for field in nickname_fields))
    if not normalize_nickname(nickname):
        return None
    return {
        "微信昵称": nickname,
        "WeLing 微信昵称": nickname,
        "WeLing client_id": int(client_id),
        "微信 user_id": first_text(contact.get("user_id"), contact.get("uin")),
        "acctid": first_text(contact.get("acctid")),
        "私聊会话ID": first_text(contact.get("conversation_id")),
        "备注名": first_text(contact.get("remark"), contact.get("nickname")),
        "数据来源": ["WeLing好友"],
    }


def weling_room_member_row(member: dict, client_id: int,
                           nickname_fields: Iterable[str]) -> dict | None:
    """把 WeLing 11040 群成员转成补充行（数据来源 WeLing群成员）。"""
    nickname = first_text(*(member.get(field) for field in nickname_fields))
    if not normalize_nickname(nickname):
        return None
    return {
        "微信昵称": nickname,
        "WeLing 微信昵称": nickname,
        "WeLing client_id": int(client_id),
        "微信 user_id": first_text(member.get("user_id"), member.get("uin")),
        "acctid": first_text(member.get("acctid")),
        "备注名": first_text(member.get("remark")),
        "群昵称": first_text(member.get("room_nickname")),
        "数据来源": ["WeLing群成员"],
    }


def row_match_keys(row: dict) -> set[str]:
    """行的候选关联键：微信昵称、备注名、群昵称的规范化值。"""
    return {key for key in (normalize_nickname(row.get(field))
                            for field in ("微信昵称", "备注名", "群昵称")) if key}


def row_key(nickname: str, group_id: str, client_id: int | None = None, tag: str | None = None) -> str:
    """主表行键。tag 非空时按「标签 + 群」区分（群配置表模式），否则兼容旧键。"""
    if tag:
        source = f"weibang:tag={normalize_nickname(tag)}"
        if first_text(group_id):
            source += f"|group={first_text(group_id)}"
    else:
        source = f"weibang:{first_text(group_id)}" if first_text(group_id) else "weibang:tag"
    return f"{normalize_nickname(nickname)}|{source}"


def merge_rows(weibang_rows: list[dict], weling_rows: list[dict], room_rows: list[dict],
               nickname_fields: Iterable[str], now_ms: int) -> list[dict]:
    """按规范化昵称/备注名/群昵称把 WeLing 信息并入微伴主表行（单账号，固定群模式）。

    优先用 WeLing 群成员（11040，含 user_id）关联；群成员匹配不到时回退到
    WeLing 好友（11037）。输出只有微伴主表行，WeLing 侧不单独成行。
    """
    merged: list[dict] = []
    for row in weibang_rows:
        member_keys = row_match_keys(row)
        room_hits = [member for member in room_rows
                     if row_match_keys(member) & member_keys]
        friends = [friend for friend in weling_rows
                   if row_match_keys(friend) & member_keys]
        combined = {**row, "最近同步时间": now_ms}
        if len(room_hits) == 1:
            member = room_hits[0]
            sources = set(row["数据来源"]) | {"WeLing群成员"}
            notes = []
            if len(friends) == 1:
                if first_text(friends[0].get("微信 user_id")) == first_text(member.get("微信 user_id")):
                    sources.add("WeLing好友")
                else:
                    notes.append(f"好友列表同名 user_id（{first_text(friends[0].get('微信 user_id'))}）"
                                 "与群成员不一致，已按群成员填充")
            elif len(friends) > 1:
                ids = "、".join(first_text(friend.get("微信 user_id")) for friend in friends)
                notes.append(f"好友列表存在 {len(friends)} 个相同微信昵称（{ids}），已按群成员填充")
            combined = {**member, **row, "数据来源": sorted(sources),
                        "匹配状态": "已匹配", "最近同步时间": now_ms}
            for field in WELING_SUPPLEMENT_FIELDS:
                if not combined.get(field) and member.get(field):
                    combined[field] = member[field]
            if notes:
                combined["冲突说明"] = "；".join(notes)
        elif len(room_hits) > 1:
            combined["匹配状态"] = "冲突"
            ids = "、".join(first_text(member.get("微信 user_id")) for member in room_hits)
            combined["冲突说明"] = f"WeLing 群成员列表存在 {len(room_hits)} 个相同微信昵称（{ids}）"
        elif len(friends) == 1:
            friend = friends[0]
            combined = {**friend, **row, "数据来源": sorted(set(row["数据来源"]) | {"WeLing好友"}),
                        "匹配状态": "已匹配", "最近同步时间": now_ms}
            for field in WELING_SUPPLEMENT_FIELDS:
                if not combined.get(field) and friend.get(field):
                    combined[field] = friend[field]
        elif len(friends) > 1:
            combined["匹配状态"] = "冲突"
            ids = "、".join(first_text(friend.get("微信 user_id")) for friend in friends)
            combined["冲突说明"] = f"WeLing 好友列表存在 {len(friends)} 个相同微信昵称（{ids}）"
        else:
            combined["匹配状态"] = "待匹配"
        merged.append(combined)
    return merged


def merge_account_rows(weibang_rows: list[dict], sources: list[dict],
                       nickname_fields: Iterable[str], now_ms: int) -> list[dict]:
    """多 WeLing 账号合并（群配置表模式）。

    sources 按账号顺序给出：[{"client_id","name","friends","room"}]；同一客户被多个
    账号命中时保留先写入账号的 user_id，不一致的记入「冲突说明」。单账号内仍优先
    群成员（11040），好友（11037）兜底。
    """
    merged: list[dict] = []
    for row in weibang_rows:
        row_keys = row_match_keys(row)
        combined = {**row, "最近同步时间": now_ms}
        adopted = first_text(combined.get("微信 user_id"))
        notes: list[str] = []
        for source in sources:
            room_hits = [member for member in source["room"]
                         if row_match_keys(member) & row_keys]
            friend_hits = [friend for friend in source["friends"]
                           if row_match_keys(friend) & row_keys]
            if len(room_hits) > 1:
                ids = "、".join(first_text(member.get("微信 user_id")) for member in room_hits)
                notes.append(f"账号 {source['name']} 群成员存在 {len(room_hits)} 个相同微信昵称（{ids}）")
            if len(friend_hits) > 1:
                ids = "、".join(first_text(friend.get("微信 user_id")) for friend in friend_hits)
                notes.append(f"账号 {source['name']} 好友存在 {len(friend_hits)} 个相同微信昵称（{ids}）")
            candidate = room_hits[0] if len(room_hits) == 1 else friend_hits[0] if len(friend_hits) == 1 else None
            kind = "WeLing群成员" if len(room_hits) == 1 else "WeLing好友" if len(friend_hits) == 1 else ""
            if candidate is None:
                continue
            candidate_id = first_text(candidate.get("微信 user_id"), candidate.get("uin"))
            if not candidate_id:
                notes.append(f"账号 {source['name']} 命中微信昵称但未返回 user_id")
                continue
            if not adopted:
                adopted = candidate_id
                combined = {**candidate, **row,
                            "数据来源": sorted(set(row.get("数据来源") or []) | {kind}),
                            "匹配状态": "已匹配", "最近同步时间": now_ms,
                            "WeLing client_id": int(source["client_id"]),
                            "user_id来源账号": source["name"],
                            "微信 user_id": candidate_id}
                for field in WELING_SUPPLEMENT_FIELDS:
                    if not combined.get(field) and candidate.get(field):
                        combined[field] = candidate[field]
                if len(room_hits) == 1 and len(friend_hits) == 1:
                    friend_id = first_text(friend_hits[0].get("微信 user_id"))
                    if friend_id == candidate_id:
                        combined["数据来源"] = sorted(set(combined["数据来源"]) | {"WeLing好友"})
                    else:
                        notes.append(f"账号 {source['name']} 好友同名 user_id（{friend_id}）"
                                     "与群成员不一致，已按群成员填充")
            elif adopted == candidate_id:
                combined["数据来源"] = sorted(set(combined.get("数据来源") or []) | {kind})
                combined["匹配状态"] = "已匹配"
                if len(room_hits) == 1 and len(friend_hits) == 1:
                    if first_text(friend_hits[0].get("微信 user_id")) == candidate_id:
                        combined["数据来源"] = sorted(set(combined["数据来源"]) | {"WeLing好友"})
            else:
                notes.append(f"账号 {source['name']} 的 user_id（{candidate_id}）与已写入（{adopted}）"
                             "不一致，保留先写入的")
        if not adopted:
            combined["匹配状态"] = "冲突" if notes else "待匹配"
        if notes:
            combined["冲突说明"] = "；".join(dict.fromkeys(notes))
        merged.append(combined)
    return merged


def cell_value(name: str, value: Any, field_types: dict[str, int]) -> Any | None:
    if name in DATETIME_FIELDS:
        return value if isinstance(value, int) else None
    if name in NUMBER_FIELDS:
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if name in CHECKBOX_FIELDS:
        return bool(value)
    if name in MULTI_SELECT_FIELDS:
        return [str(item) for item in value if str(item).strip()] if value else None
    if name in LINK_FIELDS:
        ids = sorted(set(_link_ids(value)))
        return ids if ids else None
    if value in (None, ""):
        return None
    if name in SELECT_FIELDS:
        return str(value)
    return str(value)


def cli_cell(name: str, value: Any) -> Any | None:
    """lark-cli 写入用的 CellValue 格式。"""
    if name in DATETIME_FIELDS:
        if isinstance(value, int):
            return datetime.datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d %H:%M")
        return None
    if name in NUMBER_FIELDS:
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if name in CHECKBOX_FIELDS:
        return bool(value)
    if name in MULTI_SELECT_FIELDS:
        return [str(item) for item in value if str(item).strip()] if value else None
    if name in LINK_FIELDS:
        ids = sorted(set(_link_ids(value)))
        return [{"id": item} for item in ids] if ids else None
    if name in SELECT_FIELDS:
        return [str(value)]
    if value in (None, ""):
        return None
    return str(value)


def coerce_read_value(name: str, value: Any) -> Any:
    """把 lark-cli 读回的字符串值转成与内部表示一致，便于 diff。"""
    if name in SELECT_FIELDS and isinstance(value, list):
        return value[0] if value else None
    if name in MULTI_SELECT_FIELDS and isinstance(value, str):
        return [value]
    if name in LINK_FIELDS:
        return sorted(set(_link_ids(value)))
    if name in DATETIME_FIELDS and isinstance(value, str):
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return int(datetime.datetime.strptime(value.strip(), pattern).timestamp() * 1000)
            except ValueError:
                continue
        try:
            return int(datetime.datetime.fromisoformat(value.strip()).timestamp() * 1000)
        except ValueError:
            pass
        return None
    if name in NUMBER_FIELDS and isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return value
    if name in CHECKBOX_FIELDS and isinstance(value, str):
        return value.strip().lower() in ("true", "1")
    return value


def changed_fields(existing: dict, desired: dict, field_types: dict[str, int]) -> dict:
    changes: dict[str, Any] = {}
    for name, value in desired.items():
        new_value = cell_value(name, value, field_types)
        old_value = cell_value(name, existing.get(name), field_types)
        if (name in DATETIME_FIELDS and isinstance(old_value, int) and isinstance(new_value, int)
                and old_value // 60000 == new_value // 60000):
            continue
        if old_value != new_value:
            changes[name] = new_value
    return changes


def coerce_cli_fields(record: dict) -> dict:
    return {name: coerce_read_value(name, value) for name, value in record["fields"].items()}


def build_existing_index(existing_records: list[dict], *, config_mode: bool) -> tuple[dict, dict]:
    """主表已有行索引：config_mode 时 (标签+群主键 -> 行, 旧裸键 -> 行)，否则裸键 -> 行。"""
    index: dict[str, dict] = {}
    fallback: dict[str, dict] = {}
    for record in existing_records:
        fields = record["fields"]
        nickname = first_text(fields.get("微信昵称"))
        if not nickname:
            continue
        bare_key = row_key(nickname, "", None)
        if config_mode:
            group_id = first_text(fields.get("来源群ID"))
            tag = first_text(fields.get("企业标签"))
            client_id = fields.get("WeLing client_id")
            if tag or group_id:
                key = row_key(nickname, group_id, client_id if isinstance(client_id, int) else None, tag)
                index.setdefault(key, record)
            else:
                fallback.setdefault(bare_key, record)
        else:
            fallback.setdefault(bare_key, record)
    return index, fallback


def desired_row_fields(row: dict, field_types: dict[str, int]) -> dict:
    desired = {name: value for name, value in row.items()
               if cell_value(name, value, field_types) is not None}
    if ("拉人状态" not in desired and row.get("匹配状态") == "已匹配"
            and any("微伴" in str(source) for source in (row.get("数据来源") or []))):
        desired["拉人状态"] = "待拉取"
    return desired


def apply_main_table(feishu_main, rows: list[dict], *, config_mode: bool, stats: dict,
                     dry_run: bool, verbose: bool, reporter: Callable[[str], None]) -> None:
    """按行键幂等写主表：config_mode 先按「标签+群」主键找，再回退旧裸键（一次性迁移）。"""
    existing_records, _ = feishu_main.all_records()
    if isinstance(feishu_main, FeishuCliBackend):
        for record in existing_records:
            record["fields"] = coerce_cli_fields(record)
    index, fallback = build_existing_index(existing_records, config_mode=config_mode)
    field_types: dict[str, int] = {}
    creates: list[dict] = []
    updates: list[tuple[str, dict]] = []
    for row in rows:
        desired = desired_row_fields(row, field_types)
        if config_mode:
            key = row_key(row["微信昵称"], first_text(row.get("来源群ID")),
                          row.get("WeLing client_id"), first_text(row.get("企业标签")))
            record = index.get(key) or fallback.get(row_key(row["微信昵称"], "", None))
        else:
            key = row_key(row["微信昵称"], first_text(row.get("来源群ID")), row.get("WeLing client_id"))
            record = fallback.get(key)
        if record is None:
            creates.append(desired)
            stats["created"] += 1
            continue
        changes = changed_fields(record["fields"], desired, field_types)
        for field in PRESERVED_STATUS_FIELDS:
            changes.pop(field, None)
        changes.pop("最近同步时间", None)
        if not changes:
            stats["unchanged"] += 1
            continue
        now_ms = desired.get("最近同步时间")
        if isinstance(now_ms, int):
            changes["最近同步时间"] = now_ms
        updates.append((record["record_id"], changes))
        stats["updated"] += 1
    if verbose:
        reporter(f"计划写入: 新增 {stats['created']} 行，更新 {stats['updated']} 行，"
                 f"无变化 {stats['unchanged']} 行")
    if dry_run:
        reporter("dry-run：跳过飞书主表写入")
        return
    if creates:
        feishu_main.batch_create(creates)
    if updates:
        feishu_main.batch_update(updates)


def load_weibang_cookie(direct: Any, config: dict) -> str:
    if direct and str(direct).strip():
        return str(direct).strip()
    cookie = os.environ.get(config["weibang_cookie_env"], "")
    if cookie.strip():
        return cookie
    path = config["weibang_cookie_file"]
    if path:
        candidates = [Path(__file__).resolve().parent / path, Path(path)]
        for candidate in candidates:
            if candidate.is_file():
                with open(candidate, "r", encoding="utf-8") as handle:
                    line = handle.readline().strip()
                if line:
                    return line
    return ""


def empty_stats() -> dict:
    return {"weibang_customers": 0, "weling_contacts": 0, "weling_room_members": 0,
            "rows": 0, "matched": 0, "conflict": 0, "unmatched": 0,
            "created": 0, "updated": 0, "unchanged": 0,
            "skipped_empty_nickname": 0, "skipped_duplicate_nickname": 0,
            "accounts": [], "groups": [], "errors": []}


def count_rows(stats: dict, rows: list[dict]) -> None:
    stats["rows"] += len(rows)
    for row in rows:
        state = row.get("匹配状态")
        if state == "已匹配":
            stats["matched"] += 1
        elif state == "冲突":
            stats["conflict"] += 1
        else:
            stats["unmatched"] += 1


def read_group_configs(feishu_config_table) -> tuple[list[dict], list[str]]:
    """读取群配置表启用行；返回 (行列表, 跳过说明)。

    行包含 internal_user_ids（「内部账号 user_id」清单解析后的集合），
    用于实况表「邀请人类型」判定，不写死在代码里。
    """
    records, _ = feishu_config_table.all_records()
    if isinstance(feishu_config_table, FeishuCliBackend):
        for record in records:
            record["fields"] = coerce_cli_fields(record)
    rows: list[dict] = []
    skipped: list[str] = []
    for record in records:
        fields = record["fields"]
        enabled = fields.get("启用")
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() in ("true", "1")
        name = first_text(fields.get("群名称"))
        tag = first_text(fields.get("微伴标签名"))
        conv = first_text(fields.get("WeLing conversation_id"))
        if enabled is not True:
            skipped.append(f"群配置「{name or conv or '未命名'}」已停用，跳过")
            continue
        if not tag:
            skipped.append(f"群配置「{name or conv or '未命名'}」缺少微伴标签名，跳过")
            continue
        if not name and not conv:
            skipped.append(f"群配置（标签 {tag}）群名称与 conversation_id 均为空，跳过")
            continue
        rows.append({"record_id": record["record_id"], "群名称": name,
                     "微伴标签名": tag, "conversation_id": conv,
                     "internal_user_ids": split_id_lines(fields.get("内部账号 user_id"))})
    return rows, skipped


# ---------------------------- 群成员实况（11040 实测名单） ----------------------------

def roster_key(conv: str, user_id: str) -> tuple[str, str]:
    """实况表唯一键：来源群ID + 微信 user_id。"""
    return (first_text(conv), first_text(user_id))


def roster_member_row(member: dict, group: dict, account_name: str, *,
                      internal_user_ids: set[str],
                      internal_nicknames: set[str] | None = None,
                      now_ms: int) -> dict | None:
    """把 11040 原始群成员转成实况表行；无 user_id 无法锚定返回 None。

    成员身份按微信昵称/群内昵称精确命中内部名单判定；邀请人类型按
    internal_user_ids（含本轮名单内成员的 user_id）判定。
    """
    user_id = first_text(member.get("user_id"), member.get("uin"))
    if not user_id:
        return None
    nickname = first_text(*(member.get(field) for field in ("username", "realname", "nickname")))
    room_nickname = first_text(member.get("room_nickname"))
    internal_nicknames = internal_nicknames or set()
    is_internal = bool(
        (nickname and nickname in internal_nicknames)
        or (room_nickname and room_nickname in internal_nicknames))
    inviter = first_text(member.get("invite_user_id"))
    if inviter:
        inviter_type = "内部员工" if inviter in internal_user_ids else "群成员"
    else:
        inviter_type = "未知"
    join_time = member.get("join_time")
    if isinstance(join_time, str) and join_time.strip().isdigit():
        join_time = int(join_time.strip())
    if isinstance(join_time, (int, float)) and not isinstance(join_time, bool):
        join_ms = int(join_time) * 1000
    else:
        join_ms = None
    return {
        "微信昵称": nickname or "未设置昵称",
        "微信 user_id": user_id,
        "WeLing 群内昵称": room_nickname,
        "来源群ID": group["conversation_id"],
        "群名称": group["群名称"],
        "入群时间": join_ms,
        "邀请人 user_id": inviter,
        "邀请人类型": inviter_type,
        "成员身份": "内部员工" if is_internal else "商户",
        "入群来源类型": first_text(member.get("join_scene")),
        "在群状态": "在群",
        "首次发现时间": now_ms,
        "最近在群时间": now_ms,
        "是否管理员": bool(member.get("is_admin")),
        "核实账号": account_name,
        "最近核实账号": account_name,
        "缺席轮数": 0,
    }


def roster_existing_index(records: list[dict]) -> dict[tuple[str, str], dict]:
    index: dict[tuple[str, str], dict] = {}
    for record in records:
        fields = record["fields"]
        key = roster_key(fields.get("来源群ID"), fields.get("微信 user_id"))
        if key[0] and key[1]:
            index.setdefault(key, record)
    return index


def internal_user_ids_for(entry: dict, accounts: list[dict]) -> set[str]:
    """内部账号 user_id 集合：群配置表清单 + WeLing 账号组自身探测到的 user_id。"""
    ids = set(entry.get("internal_user_ids") or set())
    for account in accounts:
        if account.get("ok") and account.get("user_id"):
            ids.add(str(account["user_id"]))
    return ids


def run_roster_phase(feishu_roster, feishu_main, group_sources: list[tuple[dict, list[dict]]], *,
                     absence_rounds: int = 3, dry_run: bool = False, verbose: bool = False,
                     reporter: Callable[[str], None] | None = None,
                     internal_nicknames: set[str] | None = None) -> dict:
    """11040 实测群名单写入「群成员实况」并与成员映射双向对账。

    group_sources: [(群配置含 conversation_id/群名称/internal_user_ids,
                     [{"name","room_raw","room_ok"}...])]，room_ok=False 的账号
    本轮不参与缺席计数，避免账号离线把全群误标退群。

    规则：唯一键 来源群ID+微信 user_id；多账号并集先写入优先；在群状态连续
    absence_rounds 轮成功扫描缺席才标已退群；扫到即清零并回「在群」。
    对账：实况行与成员映射按 user_id（昵称兜底）关联，双向写 link；映射侧
    在群的升级「已在群」，实况已退群的给映射勾「是否已退群」。
    """
    stats = {"created": 0, "updated": 0, "unchanged": 0, "left_group": 0,
             "rejoined": 0, "skipped_no_user_id": 0, "reconciled": 0,
             "linked": 0, "outside_mapping": 0, "ambiguous": 0,
             "mapping_status_updates": 0, "errors": []}
    report = reporter or (lambda message: None)
    now_ms = int(time.time() * 1000)
    threshold = max(1, int(absence_rounds or 3))

    existing_records, _ = feishu_roster.all_records()
    if isinstance(feishu_roster, FeishuCliBackend):
        for record in existing_records:
            record["fields"] = coerce_cli_fields(record)
    index = roster_existing_index(existing_records)

    fresh_by_group: dict[str, dict[str, dict]] = {}
    scanning_accounts: dict[str, set[str]] = {}
    for group, sources in group_sources:
        conv = group["conversation_id"]
        internal_ids = set(group.get("internal_user_ids") or set())
        fresh: dict[str, dict] = {}
        ok_names: set[str] = set()
        for source in sources:
            if not source.get("room_ok"):
                continue
            ok_names.add(source["name"])
            for member in source.get("room_raw") or []:
                row = roster_member_row(member, group, source["name"],
                                        internal_user_ids=internal_ids,
                                        internal_nicknames=internal_nicknames,
                                        now_ms=now_ms)
                if row is None:
                    stats["skipped_no_user_id"] += 1
                    continue
                fresh.setdefault(row["微信 user_id"], row)
        # 名单内成员自身的 user_id 也计入内部账号，用于邀请人类型判定
        for row in fresh.values():
            if row.get("成员身份") == "内部员工":
                internal_ids.add(row["微信 user_id"])
        for row in fresh.values():
            inviter = row.get("邀请人 user_id")
            row["邀请人类型"] = ("内部员工" if inviter and inviter in internal_ids
                                 else "群成员" if inviter else "未知")
        fresh_by_group[conv] = fresh
        scanning_accounts[conv] = ok_names

    creates: list[dict] = []
    updates: list[tuple[str, dict]] = []
    final_rows: list[dict] = []
    created_slots: list[int] = []
    for conv, fresh in fresh_by_group.items():
        ok_names = scanning_accounts.get(conv, set())
        for (key_conv, user_id), record in index.items():
            if key_conv != conv:
                continue
            fields = record["fields"]
            fresh_row = fresh.get(user_id)
            if fresh_row is not None:
                changes: dict[str, Any] = {}
                if fields.get("在群状态") != "在群":
                    if fields.get("在群状态") == "已退群":
                        stats["rejoined"] += 1
                    changes["在群状态"] = "在群"
                if fields.get("缺席轮数"):
                    changes["缺席轮数"] = 0
                if fields.get("离开群时间"):
                    changes["离开群时间"] = None
                if first_text(fields.get("微信昵称")) == "未设置昵称" \
                        and fresh_row["微信昵称"] != "未设置昵称":
                    changes["微信昵称"] = fresh_row["微信昵称"]
                for fill in ("WeLing 群内昵称", "入群时间", "邀请人 user_id",
                             "入群来源类型"):
                    if not first_text(fields.get(fill)) and fresh_row.get(fill):
                        changes[fill] = fresh_row[fill]
                if fresh_row.get("邀请人 user_id") \
                        and first_text(fields.get("邀请人类型")) != fresh_row.get("邀请人类型"):
                    changes["邀请人类型"] = fresh_row["邀请人类型"]
                if first_text(fields.get("成员身份")) != fresh_row.get("成员身份"):
                    changes["成员身份"] = fresh_row["成员身份"]
                if not fields.get("是否管理员") and fresh_row.get("是否管理员"):
                    changes["是否管理员"] = True
                changes["最近在群时间"] = now_ms
                changes["最近核实账号"] = fresh_row["最近核实账号"]
                if changes:
                    updates.append((record["record_id"], changes))
                    stats["updated"] += 1
                    merged = {**fields, **changes}
                else:
                    stats["unchanged"] += 1
                    merged = fields
                final_rows.append({"record_id": record["record_id"], "fields": merged})
                continue
            verifier = first_text(fields.get("最近核实账号"), fields.get("核实账号"))
            if verifier not in ok_names:
                stats["unchanged"] += 1
                final_rows.append({"record_id": record["record_id"], "fields": fields})
                continue
            absence = fields.get("缺席轮数")
            if not isinstance(absence, int):
                try:
                    absence = int(absence)
                except (TypeError, ValueError):
                    absence = 0
            absence += 1
            changes = {"缺席轮数": absence}
            if absence == 1:
                changes["离开群时间"] = now_ms
            if absence >= threshold and fields.get("在群状态") != "已退群":
                changes["在群状态"] = "已退群"
                stats["left_group"] += 1
            updates.append((record["record_id"], changes))
            stats["updated"] += 1
            final_rows.append({"record_id": record["record_id"],
                               "fields": {**fields, **changes}})
        for user_id, fresh_row in fresh.items():
            if (conv, user_id) in index:
                continue
            creates.append(fresh_row)
            stats["created"] += 1
            created_slots.append(len(final_rows))
            final_rows.append({"record_id": None, "fields": fresh_row})

    if dry_run:
        report(f"群成员实况 dry-run：新增 {stats['created']}，更新 {stats['updated']}，"
               f"无变化 {stats['unchanged']}，缺席标记退群 {stats['left_group']}，"
               f"重新在群 {stats['rejoined']}，跳过无 user_id {stats['skipped_no_user_id']}")
        return stats

    if creates:
        created_ids = feishu_roster.batch_create(creates)
        for slot, record_id in zip(created_slots, created_ids):
            if slot < len(final_rows):
                final_rows[slot]["record_id"] = record_id
    if updates:
        feishu_roster.batch_update(updates, include_nulls=True)

    mapping_records, _ = feishu_main.all_records()
    if isinstance(feishu_main, FeishuCliBackend):
        for record in mapping_records:
            record["fields"] = coerce_cli_fields(record)
    by_id: dict[tuple[str, str], list[dict]] = {}
    by_nick: dict[tuple[str, str], list[dict]] = {}
    for record in mapping_records:
        fields = record["fields"]
        conv = first_text(fields.get("来源群ID"))
        nick = normalize_nickname(fields.get("微信昵称"))
        if not conv or not nick:
            continue
        user_id = first_text(fields.get("微信 user_id"))
        if user_id:
            by_id.setdefault((conv, user_id), []).append(record)
        else:
            by_nick.setdefault((conv, nick), []).append(record)

    roster_desired: dict[str, dict[str, Any]] = {}
    mapping_desired: dict[str, dict[str, Any]] = {}
    mapping_fields: dict[str, dict] = {}
    for row in final_rows:
        fields = row["fields"]
        conv = fields["来源群ID"]
        user_id = fields["微信 user_id"]
        record_id = row["record_id"]
        stats["reconciled"] += 1
        matches = list(by_id.get((conv, user_id)) or [])
        if not matches:
            nickname_matches = by_nick.get((conv, normalize_nickname(fields.get("微信昵称")))) or []
            if len(nickname_matches) == 1:
                matches = nickname_matches
            elif len(nickname_matches) > 1:
                stats["ambiguous"] += 1
        if not matches:
            stats["outside_mapping"] += 1
            if record_id:
                desired = roster_desired.setdefault(record_id, {})
                if fields.get("对账状态") != "拉人表外成员":
                    desired["对账状态"] = "拉人表外成员"
            continue
        stats["linked"] += 1
        if record_id:
            desired = roster_desired.setdefault(record_id, {})
            desired["对账状态"] = "已关联拉人记录"
            linked_ids = set(_link_ids(fields.get("关联拉人记录")))
            linked_ids.update(match["record_id"] for match in matches)
            desired["关联拉人记录"] = sorted(linked_ids)
        in_group = fields.get("在群状态") == "在群"
        for match in matches:
            target_id = match["record_id"]
            mapping_fields.setdefault(target_id, match["fields"])
            desired = mapping_desired.setdefault(target_id, {})
            existing_ids = set(_link_ids(match["fields"].get("实况关联")))
            if record_id:
                existing_ids.add(record_id)
            desired["实况关联"] = sorted(existing_ids)
            status = match["fields"].get("拉人状态")
            if in_group:
                if status in ("待拉取", "失败", "待确认", "已在群跳过"):
                    desired["拉人状态"] = "已在群"
                    desired["拉人失败原因"] = None
                if match["fields"].get("是否已退群"):
                    desired["是否已退群"] = False
            elif status == "已在群" and not match["fields"].get("是否已退群"):
                desired["是否已退群"] = True

    roster_changes: list[tuple[str, dict]] = []
    for record_id, desired in roster_desired.items():
        fields = next((row["fields"] for row in final_rows
                       if row["record_id"] == record_id), None)
        if fields is None:
            continue
        changes = changed_fields(fields, desired, {})
        if changes:
            roster_changes.append((record_id, changes))
    mapping_changes: list[tuple[str, dict]] = []
    for record_id, desired in mapping_desired.items():
        changes = changed_fields(mapping_fields[record_id], desired, {})
        if changes:
            mapping_changes.append((record_id, changes))
            if "拉人状态" in changes or "是否已退群" in changes:
                stats["mapping_status_updates"] += 1
    if roster_changes:
        feishu_roster.batch_update(roster_changes, include_nulls=True)
    if mapping_changes:
        feishu_main.batch_update(mapping_changes, include_nulls=True)

    report(f"群成员实况：新增 {stats['created']}，更新 {stats['updated']}，"
           f"无变化 {stats['unchanged']}，缺席标记退群 {stats['left_group']}，"
           f"重新在群 {stats['rejoined']}；对账 {stats['reconciled']} 行"
           f"（关联拉人记录 {stats['linked']}，拉人表外 {stats['outside_mapping']}，"
           f"昵称歧义 {stats['ambiguous']}，主表状态回写 {stats['mapping_status_updates']}）")
    if verbose and stats["errors"]:
        for message in stats["errors"]:
            report(" - " + str(message))
    return stats


# ---------------------------- 商户换号联动 ----------------------------

def swapped_away(fields: dict) -> bool:
    """主表行是否已换号冻结（换号指向非空）。"""
    return bool(first_text(fields.get("换号指向")))


def run_account_swap_phase(feishu_swap, feishu_main, *, dry_run: bool = False,
                           reporter: Callable[[str], None] | None = None) -> dict:
    """商户换号：读「商户换号记录」，回填 user_id/生效时间/状态并联动主表。

    人工只填 旧微信昵称/新微信昵称（备注选填）；系统按昵称在主表精确匹配
    （规范化）自动回填旧/新微信 user_id。两条都匹配成功 → 状态=已生效、
    生效时间=本轮时间（立即生效）；否则保持待确认并写匹配说明。

    已生效记录联动主表：旧号行写「换号指向」（冻结，不再作为拉人候选），
    新号行写「换号继承」，其拉人状态为空/待拉取时继承旧号状态。
    """
    report = reporter or (lambda message: None)
    stats = {"resolved": 0, "pending": 0, "old_marked": 0,
             "new_inherited": 0, "errors": []}
    now_ms = int(time.time() * 1000)
    swap_records, _ = feishu_swap.all_records()
    if isinstance(feishu_swap, FeishuCliBackend):
        for record in swap_records:
            record["fields"] = coerce_cli_fields(record)
    main_records, _ = feishu_main.all_records()
    if isinstance(feishu_main, FeishuCliBackend):
        for record in main_records:
            record["fields"] = coerce_cli_fields(record)
    by_uid: dict[str, dict] = {}
    by_nick: dict[str, list[dict]] = {}
    for record in main_records:
        fields = record["fields"]
        uid = first_text(fields.get("微信 user_id"))
        if uid:
            by_uid.setdefault(uid, record)
        nick = normalize_nickname(first_text(fields.get("微信昵称")))
        if nick:
            by_nick.setdefault(nick, []).append(record)

    def resolve(fields: dict, nick_name: str, uid_name: str) -> dict | None:
        uid = first_text(fields.get(uid_name))
        if uid and uid in by_uid:
            return by_uid[uid]
        nick = normalize_nickname(first_text(fields.get(nick_name)))
        if not nick:
            return None
        matches = by_nick.get(nick) or []
        return matches[0] if len(matches) == 1 else None

    swap_updates: list[tuple[str, dict]] = []
    main_updates: dict[str, dict] = {}
    for record in swap_records:
        fields = record["fields"]
        old_nick = first_text(fields.get("旧微信昵称"))
        new_nick = first_text(fields.get("新微信昵称"))
        if not old_nick or not new_nick:
            continue
        old_row = resolve(fields, "旧微信昵称", "旧微信 user_id")
        new_row = resolve(fields, "新微信昵称", "新微信 user_id")
        old_uid = first_text(fields.get("旧微信 user_id")) or \
            (first_text(old_row["fields"].get("微信 user_id")) if old_row else "")
        new_uid = first_text(fields.get("新微信 user_id")) or \
            (first_text(new_row["fields"].get("微信 user_id")) if new_row else "")
        swap_changes: dict[str, Any] = {}
        if old_uid and first_text(fields.get("旧微信 user_id")) != old_uid:
            swap_changes["旧微信 user_id"] = old_uid
        if new_uid and first_text(fields.get("新微信 user_id")) != new_uid:
            swap_changes["新微信 user_id"] = new_uid
        if old_row and new_row:
            if first_text(fields.get("状态")) != "已生效":
                swap_changes["状态"] = "已生效"
                swap_changes["生效时间"] = now_ms
                stats["resolved"] += 1
            else:
                stats["resolved"] += 1
            note = (f"旧号已匹配「{first_text(old_row['fields'].get('微信昵称')) or old_nick}」"
                    f"（{old_uid or '无 user_id'}），新号已匹配"
                    f"「{first_text(new_row['fields'].get('微信昵称')) or new_nick}」"
                    f"（{new_uid or '无 user_id'}）")
            if first_text(fields.get("匹配说明")) != note:
                swap_changes["匹配说明"] = note
            old_target = f"{new_nick}#{new_uid}" if new_uid else new_nick
            if first_text(old_row["fields"].get("换号指向")) != old_target:
                main_updates.setdefault(old_row["record_id"], {})["换号指向"] = old_target
                stats["old_marked"] += 1
            new_source = f"{old_nick}#{old_uid}" if old_uid else old_nick
            new_changes = main_updates.setdefault(new_row["record_id"], {})
            if first_text(new_row["fields"].get("换号继承")) != new_source:
                new_changes["换号继承"] = new_source
                stats["new_inherited"] += 1
            old_status = first_text(old_row["fields"].get("拉人状态"))
            new_status = first_text(new_row["fields"].get("拉人状态"))
            if old_status and new_status in ("", "待拉取"):
                new_changes["拉人状态"] = old_status
                stats["new_inherited"] += 1
        else:
            missing: list[str] = []
            if not old_row:
                missing.append(f"旧号「{old_nick}」未在主表找到唯一行")
            if not new_row:
                missing.append(f"新号「{new_nick}」未在主表找到唯一行")
            note = "；".join(missing) or "待匹配"
            if first_text(fields.get("匹配说明")) != note:
                swap_changes["匹配说明"] = note
            stats["pending"] += 1
        if swap_changes:
            swap_updates.append((record["record_id"], swap_changes))
    if dry_run:
        report(f"商户换号 dry-run：已生效 {stats['resolved']}，待确认 {stats['pending']}，"
               f"旧号冻结 {stats['old_marked']}，新号继承 {stats['new_inherited']}")
        return stats
    if swap_updates:
        feishu_swap.batch_update(swap_updates)
    if main_updates:
        feishu_main.batch_update([(record_id, changes) for record_id, changes
                                  in main_updates.items() if changes])
    report(f"商户换号：已生效 {stats['resolved']}，待确认 {stats['pending']}，"
           f"旧号冻结 {stats['old_marked']}，新号继承 {stats['new_inherited']}")
    return stats


def run_config_mode(config: dict, cookie: str, feishu_main, feishu_config_table,
                    feishu_roster=None, feishu_swap=None, *,
                    dry_run: bool, verbose: bool, reporter: Callable[[str], None]) -> dict:
    stats = empty_stats()
    stats["mode"] = "group_config"
    accounts = resolve_weling_accounts(config)
    stats["accounts"] = [{key: account[key] for key in
                          ("name", "base_url", "configured_client_id", "binding_user_id",
                           "client_id", "user_id", "username", "ok", "error")} for account in accounts]
    usable = [account for account in accounts if account["ok"]]
    if not usable:
        detail = "；".join(f"{account['name']}: {account['error']}" for account in accounts)
        raise ValueError(f"没有可用的 WeLing 账号：{detail}")
    group_configs, skipped = read_group_configs(feishu_config_table)
    stats["errors"].extend(skipped)
    if not group_configs:
        reporter("群配置表中没有可用的启用行")
        return stats

    now_ms = int(time.time() * 1000)
    member_limit = int(config["weibang_member_limit"] or 0)
    weibang = WeibangClient(cookie, timeout=int(config["weibang_timeout_seconds"]),
                            page_size=int(config["weibang_page_size"]))
    nickname_fields = config["weiling_nickname_fields"]
    account_clients = [(account, WeLingClient(
        account["base_url"], timeout=int(config["weiling_timeout_seconds"]),
        page_size=int(config["weiling_page_size"]))) for account in usable]
    tag_cache: dict[str, list[dict]] = {}
    all_rows: list[dict] = []
    conversation_updates: list[tuple[str, dict]] = []
    group_sources: list[tuple[dict, list[dict]]] = []

    for entry in group_configs:
        tag = entry["微伴标签名"]
        conv = entry["conversation_id"]
        group_entry = {"群名称": entry["群名称"], "微伴标签名": tag,
                       "conversation_id": conv, "resolved_conversation_id": False,
                       "ok": True, "error": "", "matched": 0, "conflict": 0, "unmatched": 0}
        if not conv:
            for account, client in account_clients:
                try:
                    room = client.find_room(account["client_id"], entry["群名称"])
                except HttpError as exc:
                    group_entry["error"] = f"账号 {account['name']} 查询群列表失败: {exc}"
                    continue
                if room:
                    conv = first_text(room.get("conversation_id"))
                    group_entry["resolved_conversation_id"] = True
                    reporter(f"群「{entry['群名称']}」经账号 {account['name']} 自动识别 "
                             f"conversation_id={conv}")
                    break
            if not conv:
                group_entry["ok"] = False
                group_entry["error"] = (f"未在任何已启用 WeLing 账号的群列表中找到群「{entry['群名称']}」，"
                                        "请先填写 conversation_id 或在该群所在账号的电脑上运行")
                stats["groups"].append(group_entry)
                stats["errors"].append(f"群「{entry['群名称']}」: {group_entry['error']}")
                continue
            conversation_updates.append((entry["record_id"], {"WeLing conversation_id": conv}))
        group_entry["conversation_id"] = conv
        roster_sources: list[dict] = []
        for account, client in account_clients:
            room_raw: list[dict] = []
            try:
                for member in client.group_members(conv, account["client_id"]):
                    stats["weling_room_members"] += 1
                    if isinstance(member, dict):
                        room_raw.append(member)
            except HttpError as exc:
                stats["errors"].append(f"账号 {account['name']} 拉取群「{entry['群名称']}」成员失败: {exc}")
            # 空列表视为无效扫描（账号可能不在该群），不参与实况缺席计数，防止误标退群。
            room_ok = bool(room_raw)
            roster_sources.append({"name": account["name"], "room_raw": room_raw,
                                   "room_ok": room_ok})
        group_sources.append(({**entry, "conversation_id": conv,
                               "internal_user_ids": internal_user_ids_for(entry, usable)},
                              roster_sources))
        if tag not in tag_cache:
            tag_ids = weibang.tag_ids([tag])
            if not tag_ids:
                group_entry["ok"] = False
                group_entry["error"] = f"微伴标签未找到: {tag}"
                stats["groups"].append(group_entry)
                stats["errors"].append(f"群「{entry['群名称']}」: {group_entry['error']}")
                continue
            rows: list[dict] = []
            seen: set[str] = set()
            for customer in weibang.tag_customers(tag_ids, config["weibang_tags_union"],
                                                  member_limit=member_limit):
                stats["weibang_customers"] += 1
                row = weibang_tag_row(customer)
                if row is None:
                    stats["skipped_empty_nickname"] += 1
                    continue
                key = normalize_nickname(row["微信昵称"])
                if key in seen:
                    stats["skipped_duplicate_nickname"] += 1
                    continue
                seen.add(key)
                rows.append(row)
            tag_cache[tag] = rows
        weibang_rows = [{**row, "企业标签": tag, "来源群ID": conv, "来源群名称": entry["群名称"]}
                        for row in tag_cache[tag]]
        sources: list[dict] = []
        for account, client in account_clients:
            friends: list[dict] = []
            room: list[dict] = []
            try:
                for contact in client.external_contacts(account["client_id"]):
                    stats["weling_contacts"] += 1
                    row = weling_contact_row(contact, account["client_id"], nickname_fields)
                    if row is None:
                        stats["skipped_empty_nickname"] += 1
                        continue
                    friends.append(row)
            except HttpError as exc:
                stats["errors"].append(f"账号 {account['name']} 拉取好友列表失败: {exc}")
            room_raw = next((source["room_raw"] for source in roster_sources
                             if source["name"] == account["name"]), [])
            for member in room_raw:
                row = weling_room_member_row(member, account["client_id"], nickname_fields)
                if row is None:
                    stats["skipped_empty_nickname"] += 1
                    continue
                room.append(row)
            sources.append({"client_id": account["client_id"], "name": account["name"],
                            "friends": friends, "room": room})
        merged = merge_account_rows(weibang_rows, sources, nickname_fields, now_ms)
        for row in merged:
            state = row.get("匹配状态")
            if state == "已匹配":
                group_entry["matched"] += 1
            elif state == "冲突":
                group_entry["conflict"] += 1
            else:
                group_entry["unmatched"] += 1
        stats["groups"].append(group_entry)
        all_rows.extend(merged)

    count_rows(stats, all_rows)
    if verbose:
        preview = all_rows[:20]
        reporter(f"合并 {len(all_rows)} 行（仅显示前 {len(preview)} 行）:")
        for row in preview:
            reporter(" - " + str(row.get("微信昵称")) + " | " + str(row.get("匹配状态"))
                     + " | 群:" + first_text(row.get("来源群名称"), row.get("来源群ID"))
                     + " | WeLing:" + first_text(row.get("微信 user_id")))
    if dry_run:
        reporter("dry-run：跳过飞书群配置表与主表写入")
        if feishu_swap is not None:
            stats["account_swap"] = run_account_swap_phase(
                feishu_swap, feishu_main, dry_run=True, reporter=reporter)
        if feishu_roster is not None and group_sources:
            stats["roster"] = run_roster_phase(
                feishu_roster, feishu_main, group_sources,
                absence_rounds=int(config.get("roster_absence_rounds") or 3),
                internal_nicknames=set(config.get("internal_employee_nicknames") or []),
                dry_run=True, verbose=verbose, reporter=reporter)
        return stats
    if conversation_updates:
        feishu_config_table.batch_update(conversation_updates)
    if all_rows:
        apply_main_table(feishu_main, all_rows, config_mode=True, stats=stats,
                         dry_run=False, verbose=verbose, reporter=reporter)
    if feishu_swap is not None:
        stats["account_swap"] = run_account_swap_phase(
            feishu_swap, feishu_main, dry_run=False, reporter=reporter)
    if feishu_roster is not None and group_sources:
        stats["roster"] = run_roster_phase(
            feishu_roster, feishu_main, group_sources,
            absence_rounds=int(config.get("roster_absence_rounds") or 3),
            internal_nicknames=set(config.get("internal_employee_nicknames") or []),
            dry_run=False, verbose=verbose, reporter=reporter)
    return stats


def run_legacy_mode(config: dict, cookie: str, feishu_main, *, dry_run: bool,
                    verbose: bool, reporter: Callable[[str], None]) -> dict:
    """固定群模式：与旧版行为一致，--weiling-group 指定群、按昵称关联。"""
    stats = empty_stats()
    stats["mode"] = "legacy"
    now_ms = int(time.time() * 1000)
    member_limit = int(config["weibang_member_limit"] or 0)

    weibang_rows: list[dict] = []
    weling_rows: list[dict] = []
    room_rows: list[dict] = []

    weibang = WeibangClient(cookie, timeout=int(config["weibang_timeout_seconds"]),
                            page_size=int(config["weibang_page_size"]))
    tags = comma_list(config["weibang_tags"])
    if not tags:
        raise ValueError("微伴企业标签未配置（--tags / USER_CONFIG weibang_tags）")
    tag_ids = weibang.tag_ids(tags)
    if not tag_ids:
        raise ValueError(f"微伴标签未找到: {tags}")
    seen_nicknames: set[str] = set()
    for customer in weibang.tag_customers(tag_ids, config["weibang_tags_union"],
                                          member_limit=member_limit):
        stats["weibang_customers"] += 1
        row = weibang_tag_row(customer)
        if row is None:
            stats["skipped_empty_nickname"] += 1
            continue
        nickname_key = normalize_nickname(row["微信昵称"])
        if nickname_key in seen_nicknames:
            stats["skipped_duplicate_nickname"] += 1
            continue
        seen_nicknames.add(nickname_key)
        weibang_rows.append(row)

    weling = WeLingClient(config["weiling_base_url"],
                          timeout=int(config["weiling_timeout_seconds"]),
                          page_size=int(config["weiling_page_size"]))
    clients = comma_list(config["weiling_clients"])
    for client_id in clients:
        client_id = int(client_id)
        for contact in weling.external_contacts(client_id):
            stats["weling_contacts"] += 1
            row = weling_contact_row(contact, client_id, config["weiling_nickname_fields"])
            if row is None:
                stats["skipped_empty_nickname"] += 1
                continue
            weling_rows.append(row)
        for conversation_id in comma_list(config["weiling_groups"]):
            for member in weling.group_members(str(conversation_id), client_id):
                stats["weling_room_members"] += 1
                row = weling_room_member_row(member, client_id, config["weiling_nickname_fields"])
                if row is None:
                    stats["skipped_empty_nickname"] += 1
                    continue
                room_rows.append(row)

    rows = merge_rows(weibang_rows, weling_rows, room_rows,
                      config["weiling_nickname_fields"], now_ms)
    count_rows(stats, rows)
    if dry_run:
        preview = rows[:20]
        reporter(f"dry-run 预览 {len(rows)} 行（仅显示前 {len(preview)} 行）:")
        for row in preview:
            reporter(" - " + str(row.get("微信昵称")) + " | " + str(row.get("匹配状态"))
                     + " | 群:" + first_text(row.get("来源群名称"), row.get("来源群ID"))
                     + " | WeLing:" + first_text(row.get("微信 user_id")))
        return stats
    if feishu_main is None:
        raise ValueError("飞书多维表格未配置（FEISHU_APP_TOKEN / FEISHU_TABLE_ID）")
    apply_main_table(feishu_main, rows, config_mode=False, stats=stats,
                     dry_run=False, verbose=verbose, reporter=reporter)
    return stats


def make_feishu_backend(config: dict, table_id: str):
    feishu_via = (config.get("feishu_via") or "api").strip().lower()
    app_token = first_text(config.get("feishu_app_token"),
                           os.environ.get(config["feishu_app_token_env"], ""))
    if feishu_via == "cli":
        return FeishuCliBackend(app_token, table_id)
    return FeishuBitableClient(
        os.environ.get(config["feishu_app_id_env"], ""),
        os.environ.get(config["feishu_app_secret_env"], ""),
        app_token, table_id, timeout=int(config["feishu_timeout_seconds"]))


def run_sync(config: dict, *, dry_run: bool | None = None, verbose: bool | None = None,
             reporter: Callable[[str], None] | None = None) -> dict:
    """执行一次同步；config 覆盖 USER_CONFIG。返回统计字典（含 accounts/groups/errors）。"""
    settings = {**USER_CONFIG, **{key: value for key, value in (config or {}).items() if value is not None}}
    if dry_run is None:
        dry_run = bool(settings.get("dry_run"))
    if verbose is None:
        verbose = bool(settings.get("verbose"))
    report = reporter or (lambda message: None)
    cookie = load_weibang_cookie(settings.get("weibang_cookie"), settings)
    if not cookie:
        raise ValueError("微伴 Cookie 未配置（weibang_cookie / WB_COOKIE / cookie.txt）")
    app_token = first_text(settings.get("feishu_app_token"),
                           os.environ.get(settings["feishu_app_token_env"], ""))
    table_id = first_text(settings.get("feishu_table_id"),
                          os.environ.get(settings["feishu_table_id_env"], ""))
    group_table = first_text(settings.get("feishu_group_config_table_id"))
    mode = (settings.get("group_config_mode") or "auto").strip().lower()
    if mode not in {"on", "off", "auto"}:
        raise ValueError("group_config_mode 须为 on / off / auto")
    use_config_table = (mode == "on" or (mode == "auto" and group_table
                                         and not comma_list(settings.get("weiling_groups"))))
    if use_config_table:
        if not app_token or not table_id or not group_table:
            raise ValueError("飞书主表或群配置表未配置")
        roster_table = first_text(settings.get("feishu_roster_table_id"),
                                  os.environ.get(settings.get("feishu_roster_table_id_env", ""), ""))
        feishu_roster = make_feishu_backend(settings, roster_table) if roster_table else None
        swap_table = first_text(settings.get("feishu_account_swap_table_id"))
        feishu_swap = make_feishu_backend(settings, swap_table) if swap_table else None
        return run_config_mode(settings, cookie, make_feishu_backend(settings, table_id),
                               make_feishu_backend(settings, group_table),
                               feishu_roster=feishu_roster, feishu_swap=feishu_swap,
                               dry_run=dry_run, verbose=verbose, reporter=report)
    feishu_main = None
    if app_token and table_id:
        feishu_main = make_feishu_backend(settings, table_id)
    return run_legacy_mode(settings, cookie, feishu_main,
                           dry_run=dry_run, verbose=verbose, reporter=report)


INVITE_INVITE_STATUSES = ("待拉取", "失败")
INVITE_VERIFY_STATUSES = ("待确认",)
INVITE_GROUP_ID_PREFIX = "R:"


def member_user_ids(members: Iterable[dict]) -> set[str]:
    """11040 群成员里的候选 user_id 集合（兼容 uin 兜底）。"""
    ids: set[str] = set()
    for member in members:
        user_id = first_text(member.get("user_id"), member.get("uin"))
        if user_id:
            ids.add(user_id)
    return ids


def invite_status_update(record: dict, status: str, reason: str, now_ms: int) -> tuple[str, dict]:
    """构建一条主表状态回写：(record_id, 变更字段)。reason 为空表示清除失败原因。"""
    desired = {"拉人状态": status, "拉人失败原因": reason or None}
    if now_ms:
        desired["拉人时间"] = now_ms
    changes = changed_fields(record["fields"], desired, {})
    return record["record_id"], changes


def _safe_account(item: Any) -> dict | None:
    try:
        return parse_account_spec(item)
    except ValueError:
        return None


def run_group_invites(config: dict, *, dry_run: bool = False, max_per_run: int = 20,
                      max_daily_remaining: int = 100,
                      reporter: Callable[[str], None] | None = None) -> dict:
    """执行一次自动拉人（手动触发，不挂定时）。

    目标群由飞书群配置表的 conversation_id 驱动，候选来自主表「拉人状态」为
    待拉取/失败 且已有 微信 user_id 与 user_id来源账号 的行；调用来源账号的
    11060 拉人，再用 11040 复核是否真的进群并回写状态（已在群/待确认/失败/
    已在群跳过）。「是否已退群」勾选的行不参与拉人（违规被踢/主动退群不再
    自动拉回）；「待确认」行只做只读复核升级为「已在群」，不再触发拉人。
    dry_run 只读飞书、只出选人清单，不调用 WeLing、不写表。
    """
    settings = {**USER_CONFIG, **{key: value for key, value in (config or {}).items()
                                  if value is not None}}
    report = reporter or (lambda message: None)
    stats: dict[str, Any] = {
        "mode": "group_invite", "dry_run": bool(dry_run),
        "candidates": 0, "verify_candidates": 0, "invite_calls": 0,
        "skipped_retired": 0,
        "already_in_group": 0, "invited_ok": 0, "pending_confirm": 0,
        "verified_upgraded": 0, "failed": 0, "updated": 0,
        "plan": [], "groups": [], "errors": [],
    }
    app_token = first_text(settings.get("feishu_app_token"),
                           os.environ.get(settings["feishu_app_token_env"], ""))
    table_id = first_text(settings.get("feishu_table_id"),
                          os.environ.get(settings["feishu_table_id_env"], ""))
    group_table = first_text(settings.get("feishu_group_config_table_id"))
    if not app_token or not table_id or not group_table:
        raise ValueError("飞书主表或群配置表未配置，无法执行拉人")
    feishu_main = make_feishu_backend(settings, table_id)
    feishu_config_table = make_feishu_backend(settings, group_table)
    group_configs, skipped = read_group_configs(feishu_config_table)
    stats["errors"].extend(skipped)
    groups: dict[str, dict] = {}
    for entry in group_configs:
        conv = entry["conversation_id"]
        if not conv.startswith(INVITE_GROUP_ID_PREFIX):
            message = f"群「{entry['群名称']}」conversation_id 未填写或无效（须为 R: 开头），跳过"
            stats["errors"].append(message)
            continue
        groups[conv] = entry
    if not groups:
        report("群配置表中没有 conversation_id 有效的启用行")
        return stats

    records, _ = feishu_main.all_records()
    if isinstance(feishu_main, FeishuCliBackend):
        for record in records:
            record["fields"] = coerce_cli_fields(record)
    candidates: list[tuple[dict, dict, str, str]] = []
    verify_rows: list[tuple[dict, dict, str, str]] = []
    for record in records:
        fields = record["fields"]
        if swapped_away(fields):
            continue
        status = fields.get("拉人状态")
        conv = first_text(fields.get("来源群ID"))
        group = groups.get(conv)
        if group is None:
            continue
        user_id = first_text(fields.get("微信 user_id"))
        account_name = first_text(fields.get("user_id来源账号"))
        if status in INVITE_INVITE_STATUSES:
            if fields.get("是否已退群"):
                stats["skipped_retired"] += 1
                continue
            candidates.append((record, group, account_name, user_id))
        elif status in INVITE_VERIFY_STATUSES:
            verify_rows.append((record, group, account_name, user_id))

    configured_names: set[str] = set()
    for item in settings.get("weiling_accounts") or []:
        spec = _safe_account(item)
        if spec is not None and spec["enabled"]:
            configured_names.add(spec["name"])
    if dry_run:
        usable_accounts = {}
        for item in settings.get("weiling_accounts") or []:
            spec = _safe_account(item)
            if spec is not None and spec["enabled"]:
                usable_accounts[spec["name"]] = spec
    else:
        accounts = resolve_weling_accounts(settings)
        for account in accounts:
            if not account["ok"]:
                stats["errors"].append(f"账号 {account['name']} 不可用: {account['error']}")
        usable_accounts = {account["name"]: account for account in accounts if account["ok"]}

    clients: dict[str, WeLingClient] = {}

    def client_for(account: dict) -> WeLingClient:
        if account["name"] not in clients:
            clients[account["name"]] = WeLingClient(
                account["base_url"], timeout=int(settings["weiling_timeout_seconds"]),
                page_size=int(settings["weiling_page_size"]))
        return clients[account["name"]]

    member_cache: dict[tuple[str, str], set[str] | None] = {}

    def members_of(conv: str, account: dict) -> set[str] | None:
        key = (conv, account["name"])
        if key not in member_cache:
            try:
                members = client_for(account).group_members(conv, account["client_id"])
                member_cache[key] = member_user_ids(members)
            except HttpError as exc:
                stats["errors"].append(f"账号 {account['name']} 拉取群「{groups[conv]['群名称']}」成员失败: {exc}")
                member_cache[key] = None
        return member_cache[key]

    seen: set[tuple[str, str, str]] = set()
    selected: list[tuple[dict, dict, str, str]] = []
    updates: list[tuple[str, dict]] = []
    for record, group, account_name, user_id in candidates:
        key = (group["conversation_id"], account_name, user_id)
        if key in seen:
            continue
        seen.add(key)
        selected.append((record, group, account_name, user_id))
    stats["candidates"] = len(selected)
    verify_seen: set[tuple[str, str, str]] = set()
    selected_verify: list[tuple[dict, dict, str, str]] = []
    for record, group, account_name, user_id in verify_rows:
        if not user_id:
            continue
        key = (group["conversation_id"], account_name, user_id)
        if key in verify_seen:
            continue
        verify_seen.add(key)
        selected_verify.append((record, group, account_name, user_id))
    stats["verify_candidates"] = len(selected_verify)

    budget = min(int(max_per_run or 0), int(max_daily_remaining or 0))
    if budget <= 0:
        message = f"本次无可用拉人名额（单次上限 {max_per_run}，今日剩余 {max_daily_remaining}）"
        stats["errors"].append(message)
        report(message)
        return stats

    now_ms = int(time.time() * 1000)
    if dry_run:
        planned = 0
        for record, group, account_name, user_id in selected:
            if not user_id:
                state = "缺少 user_id，将标记失败"
            elif account_name not in configured_names:
                state = "账号未配置或缺失，将标记失败"
            else:
                state = "将执行 11060 拉人" if planned < budget else "超出本次名额"
                if state == "将执行 11060 拉人":
                    planned += 1
            stats["plan"].append(
                f"昵称「{first_text(record['fields'].get('微信昵称'))}」 user_id {user_id or '（缺失）'} "
                f"· 群「{group['群名称']}」 · 账号 {account_name or '（缺失）'} · {state}")
        for record, group, account_name, user_id in selected_verify:
            stats["plan"].append(
                f"昵称「{first_text(record['fields'].get('微信昵称'))}」 user_id {user_id} "
                f"· 群「{group['群名称']}」 · 账号 {account_name or '（缺失）'} · 待确认复核（只读升级）")
        report(f"dry-run 选人清单（共 {len(selected)} 名拉人候选，"
               f"{stats['skipped_retired']} 名已退群跳过，"
               f"{len(selected_verify)} 名待确认复核）:")
        for line in stats["plan"][:50]:
            report(" - " + line)
        return stats

    stats["invite_calls"] = 0
    pending: list[tuple[dict, dict, dict, str]] = []
    invited_groups: set[tuple[str, str]] = set()
    for record, group, account_name, user_id in selected:
        if not user_id:
            updates.append(invite_status_update(
                record, "失败", "缺少微信 user_id，请先执行同步补全", 0))
            stats["failed"] += 1
            continue
        if account_name not in configured_names:
            updates.append(invite_status_update(
                record, "失败", f"账号「{account_name or '未记录'}」未在 WeLing 账号组中启用", 0))
            stats["failed"] += 1
            continue
        account = usable_accounts.get(account_name)
        if account is None:
            updates.append(invite_status_update(
                record, "失败", f"账号「{account_name}」不可用，请先在账号组中测试连接", 0))
            stats["failed"] += 1
            continue
        members = members_of(group["conversation_id"], account)
        if members is None:
            updates.append(invite_status_update(
                record, "失败", "11040 拉取群成员失败，未执行拉人", now_ms))
            stats["failed"] += 1
            continue
        if user_id in members:
            updates.append(invite_status_update(record, "已在群跳过", "", now_ms))
            stats["already_in_group"] += 1
            continue
        if stats["invite_calls"] >= budget:
            stats["errors"].append("已达到本次拉人名额上限，其余候选保持待拉取，下次再执行")
            break
        try:
            result = client_for(account).invite_members(
                [user_id], group["conversation_id"], account["client_id"])
        except (HttpError, ValueError) as exc:
            stats["invite_calls"] += 1
            updates.append(invite_status_update(
                record, "失败", f"11060 拉人失败: {exc}", now_ms))
            stats["failed"] += 1
            continue
        stats["invite_calls"] += 1
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        state = first_text(data.get("state"))
        if state and state != "completed":
            updates.append(invite_status_update(
                record, "失败", f"11060 未完成: state={state}", now_ms))
            stats["failed"] += 1
            continue
        invited_groups.add((group["conversation_id"], account_name))
        pending.append((record, group, account, user_id))

    for conv, account_name in invited_groups:
        member_cache.pop((conv, account_name), None)
    for record, group, account, user_id in pending:
        members = members_of(group["conversation_id"], account)
        if members is not None and user_id in members:
            updates.append(invite_status_update(record, "已在群", "", now_ms))
            stats["invited_ok"] += 1
        else:
            updates.append(invite_status_update(record, "待确认", "", now_ms))
            stats["pending_confirm"] += 1

    for record, group, account_name, user_id in selected_verify:
        account = usable_accounts.get(account_name)
        if account is None:
            continue
        members = members_of(group["conversation_id"], account)
        if members is not None and user_id in members:
            updates.append(invite_status_update(record, "已在群", "", now_ms))
            stats["verified_upgraded"] += 1

    updates = [(record_id, changes) for record_id, changes in updates if changes]
    if updates:
        feishu_main.batch_update(updates, include_nulls=True)
        stats["updated"] = len(updates)
        report(f"主表状态回写 {len(updates)} 行")
    if stats["skipped_retired"]:
        report(f"已退群跳过 {stats['skipped_retired']} 名（不执行 11060）")
    return stats


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="微伴标签客户 + WeLing -> 飞书多维表格（微信昵称关联）")
    parser.add_argument("--cookie", help="微伴会话 Cookie（覆盖 WB_COOKIE / cookie.txt）")
    parser.add_argument("--tags", help="微伴企业标签名或标签 ext_id，逗号分隔（固定群模式）")
    parser.add_argument("--tags-union", choices=["or", "and", "not_or"], help="标签关系（默认 or）")
    parser.add_argument("--weiling-base-url", help="WeLing ExecCommand 地址")
    parser.add_argument("--weiling-client", dest="weiling_clients", action="append", type=int,
                        help="WeLing client_id，可重复（固定群模式）")
    parser.add_argument("--weiling-group", dest="weiling_groups", action="append",
                        help="固定群 conversation_id（R:xxx），提供后不再读群配置表")
    parser.add_argument("--account", dest="weiling_accounts", action="append",
                        help="WeLing 账号组：name,base_url,client_id,binding_user_id，可重复")
    parser.add_argument("--app-token", help="飞书多维表格 app_token")
    parser.add_argument("--table-id", help="飞书数据表 table_id")
    parser.add_argument("--group-config-table-id", help="飞书群配置表 table_id")
    parser.add_argument("--feishu-via", choices=["api", "cli"], default=None,
                        help="飞书写入方式：api=应用凭据直连；cli=本机 lark-cli 用户身份")
    parser.add_argument("--group-config", dest="group_config_mode", action="store_const", const="on",
                        help="强制使用群配置表模式")
    parser.add_argument("--no-group-config", dest="group_config_mode", action="store_const", const="off",
                        help="强制使用固定群模式")
    parser.add_argument("--member-limit", type=int, help="每次最多处理的微伴客户数，0 不限")
    parser.add_argument("--interval-minutes", type=int, help="循环模式间隔（分钟）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="只跑一次（默认）")
    mode.add_argument("--loop", action="store_true", help="按间隔循环运行")
    parser.add_argument("--dry-run", action="store_true", help="只拉取与计算，不写飞书")
    parser.add_argument("--verbose", action="store_true")
    return parser


def config_from_args(args: argparse.Namespace) -> dict:
    config = dict(USER_CONFIG)
    for key in ("weibang_cookie", "weibang_tags", "weibang_tags_union", "weiling_base_url",
                "weiling_clients", "weiling_groups", "weiling_accounts", "feishu_app_token",
                "feishu_table_id", "feishu_group_config_table_id", "feishu_via",
                "group_config_mode"):
        value = getattr(args, key, None)
        if value is not None:
            config[key] = value
    if args.tags is not None:
        config["weibang_tags"] = comma_list(args.tags)
    if args.cookie:
        config["weibang_cookie"] = args.cookie
    if args.member_limit is not None:
        config["weibang_member_limit"] = args.member_limit
    if args.interval_minutes is not None:
        config["interval_minutes"] = args.interval_minutes
    config["dry_run"] = config["dry_run"] or args.dry_run
    config["verbose"] = config["verbose"] or args.verbose
    return config


def main() -> int:
    args = build_parser().parse_args()
    config = config_from_args(args)
    try:
        while True:
            started = time.time()
            stats = run_sync(config, dry_run=config["dry_run"], verbose=config["verbose"],
                             reporter=print)
            write_summary = ("（dry-run，未写表）" if config["dry_run"]
                             else f"，新增 {stats['created']}，更新 {stats['updated']}，无变化 {stats['unchanged']}")
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 模式 {stats.get('mode', '-')}，"
                  f"微伴标签客户 {stats['weibang_customers']}，"
                  f"WeLing 好友 {stats['weling_contacts']}，"
                  f"WeLing 群成员 {stats['weling_room_members']}，"
                  f"合并 {stats['rows']} 行"
                  f"（已匹配 {stats['matched']}，冲突 {stats['conflict']}，待匹配 {stats['unmatched']}）"
                  + write_summary)
            for group in stats.get("groups") or []:
                if not group.get("ok"):
                    print(f"  群「{group.get('群名称') or group.get('微伴标签名')}」跳过: {group.get('error')}")
            for account in stats.get("accounts") or []:
                if not account.get("ok"):
                    print(f"  账号 {account.get('name')} 不可用: {account.get('error')}")
            if args.loop:
                interval = int(config["interval_minutes"] or 30)
                elapsed = time.time() - started
                time.sleep(max(0, interval * 60 - elapsed))
            else:
                break
    except (HttpError, ValueError, KeyError) as exc:
        print(f"运行失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
