"""按微伴企业标签同步客户名单，独立于群邀请和群实况。"""
from __future__ import annotations

import hashlib
import json
import re
import socket
import time
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlsplit

from . import sync_group_members as sync


REQUIRED_FIELDS = ("微信昵称", "报名来源", "external_userid", "微信 user_id", "来源企微账号", "匹配结果", "同步键")
SIGNUP_FIELDS = (
    "侠客汇 UID",
    "小程序昵称",
    "是否报名",
    "报名时间",
    "店铺名称",
    "审核状态",
    "报名有效性",
    "端内匹配状态",
    "端内匹配说明",
)
OPTIONAL_FIELDS = (
    "微伴客户ID",
    "微伴跟进员工",
    "备注名",
    "WeLing 微信昵称",
    "企微账号ID",
    "私聊会话ID",
    "acctid",
    "匹配说明",
    *SIGNUP_FIELDS,
)
ENTRY_TIME = "首次入表时间"
FRIEND_FIELDS = ("微信 user_id", "来源企微账号", "WeLing 微信昵称", "企微账号ID", "私聊会话ID", "acctid")
SIGNUP_ADVISOR_IDS = ("1688854726912521", "1688854726912077", "1688855052829309", "1688854341820944")
AUDIT_STATUS = {0: "未审", 1: "通过", 2: "驳回"}
VALIDITY_STATUS = {1: "有效", 2: "已失效", 3: "待核实"}
DEFAULT_NICKNAME_RE = re.compile(r"^用户_\d+$")


class SyncError(ValueError):
    pass


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def table_coordinates(url):
    if not isinstance(url, str) or len(url) > 2048:
        raise SyncError("请填写飞书数据表链接")
    parsed = urlsplit(url.strip())
    table_ids = parse_qs(parsed.query).get("table", [])
    path = re.fullmatch(r"/(base|wiki)/([A-Za-z0-9]+)/?", parsed.path)
    if (parsed.scheme != "https" or not re.fullmatch(r"[a-zA-Z0-9-]+\.(feishu\.cn|larkoffice\.com)", parsed.netloc)
            or not path or len(table_ids) != 1 or not re.fullmatch(r"tbl[A-Za-z0-9]+", table_ids[0])):
        raise SyncError("请复制带有 table 参数的飞书多维表格数据表链接")
    return f"https://{parsed.netloc}/{path[1]}/{path[2]}?table={table_ids[0]}", path[2], table_ids[0]


def select_accounts(selections, configured):
    if not isinstance(selections, dict) or not selections:
        raise SyncError("请至少选择一个已绑定的企微账号")
    accounts = [account for account in configured if account.get("enabled") and account.get("binding_user_id")
                and account["binding_user_id"] in selections]
    available = {account["binding_user_id"]: account for account in accounts}
    if len(available) != len(accounts) or selections.keys() - available.keys() - set(SIGNUP_ADVISOR_IDS):
        raise SyncError("所选企微账号已停用、未绑定或重复，请核对账号配置")
    if any(not isinstance(value, str) or len(value) > 100 for value in selections.values()):
        raise SyncError("所选企微账号配置无效")
    return accounts


def _staff_details(relation):
    staff = relation.get("staff") or {}
    if not isinstance(staff, dict):
        staff = {}
    identifiers = (relation.get("staff_id"), staff.get("id"), relation.get("staff_userid"),
                   relation.get("staff_user_id"), staff.get("userid"), staff.get("user_id"), staff.get("ext_id"))
    staff_ids = [text for value in identifiers if (text := sync.first_text(value))]
    return staff_ids, sync.first_text(relation.get("staff_name"), staff.get("name"))


def _advisor_name(value):
    return re.sub(r"[·•‐–—]", "-", sync.normalize_nickname(value))


def advisor_bindings(customers, profiles, selected, unavailable, saved):
    names = defaultdict(set)
    for binding, profile in profiles.items():
        for name in profile:
            names[name].add(binding)
    candidates = defaultdict(set)
    for entry in customers.values():
        for owner, name in entry["owners"]:
            if owner not in saved and name:
                candidates[owner].update(names.get(_advisor_name(name), ()))

    links = dict(saved)
    if not unavailable:
        claims = Counter(saved.values())
        for bindings in candidates.values():
            claims.update(bindings)
        for owner, bindings in candidates.items():
            if len(bindings) == 1:
                binding = next(iter(bindings))
                if claims[binding] == 1:
                    links[owner] = binding

    for entry in customers.values():
        owners = {owner for owner, _ in entry["owners"] if owner in links or owner in candidates}
        if not owners:
            entry["bindings"] = selected
        elif owners <= links.keys():
            entry["bindings"] = {links[owner] for owner in owners} & selected
        else:
            entry["bindings"] = set()
    return links


def _external_id(record):
    identifiers = {value.strip() for name in ("external_userid", "external_user_id", "external_id", "ext_id")
                   if isinstance(value := record.get(name), str) and re.fullmatch(r"wm[A-Za-z0-9_-]+", value.strip())}
    if len(identifiers) > 1:
        raise SyncError("同一联系人返回多个不同的 wm 外部联系人 ID，请核对数据来源")
    return next(iter(identifiers), "")


def _customer_id(customer):
    return sync.first_text(customer.get("id"), customer.get("external_user_id"), customer.get("ext_id"),
                           customer.get("external_userid"), customer.get("external_id"))


def read_customers(client, tags):
    catalog = client.tag_catalog()
    resolved = {}
    for tag in tags:
        matches = {ext_id for ext_id, name in catalog if tag == ext_id or tag == name}
        if not matches:
            raise SyncError(f"未找到微伴标签「{tag}」，请检查标签及微伴登录状态")
        if len(matches) != 1:
            raise SyncError(f"微伴标签「{tag}」重名，请改填标签 ID")
        resolved.setdefault(matches.pop(), tag)

    batches = {}
    external_by_id = {}
    for tag_id, label in resolved.items():
        batches[tag_id] = client.tag_customers([tag_id], "or", strict=True)
        for customer in batches[tag_id]:
            customer_id, external = _customer_id(customer), _external_id(customer)
            if external and customer_id and external_by_id.setdefault(customer_id, external) != external:
                raise SyncError("同一微伴客户对应多个 wm 外部联系人 ID，请核对后重试")

    customers = {}
    counts = {}
    occurrences = Counter()
    for tag_id, label in resolved.items():
        counts[label] = len(batches[tag_id])
        for customer in batches[tag_id]:
            nickname = sync.first_text(customer.get("name"))
            relation = customer.get("staff_relation") or {}
            relations = relation if isinstance(relation, list) else [relation]
            relations = [item for item in relations if isinstance(item, dict)]
            owners, staff_names, identifiers = set(), set(), set()
            for item in [customer, *relations]:
                staff_ids, staff_name = _staff_details(item)
                if staff_ids:
                    owners.add((staff_ids[0], staff_name))
                    identifiers.update(staff_ids)
                if staff_name:
                    staff_names.add(staff_name)
            if len(relations) == 1 and len(owners) == 1 and len(staff_names) == 1:
                owners = {(owner, next(iter(staff_names))) for owner, _ in owners}
            remark = sync.first_text(*(item.get("remark") for item in relations))
            customer_id = _customer_id(customer)
            external = external_by_id.get(customer_id, "")
            if external or customer_id:
                key = "external:" + external if external else "customer:" + customer_id
            else:
                signature = digest([tag_id, nickname, remark, sorted(identifiers | staff_names)])
                occurrences[signature] += 1
                key = f"unverified:{signature}:{occurrences[signature]}"
            entry = customers.setdefault(key, {"同步键": key, "微伴客户ID": customer_id, "external_userid": external,
                                               "微信昵称": nickname, "备注名": remark, "tags": set(), "owners": set(),
                                               "staff_names": set(), "renamed": False})
            entry["tags"].add(label)
            entry["owners"].update(owners)
            entry["staff_names"].update(staff_names)
            entry["备注名"] = entry["备注名"] or remark
            entry["renamed"] |= sync.normalize_nickname(entry["微信昵称"]) != sync.normalize_nickname(nickname)
    return customers, counts


def contact_index(accounts, selected):
    index = defaultdict(list)
    profiles = {}
    unavailable = set(selected)
    for account in accounts:
        binding = account["binding_user_id"]
        try:
            client_id, info = sync.probe_weling_client(account["base_url"], binding, account["client_id"],
                                                       stop_on_transport_error=True)
            if client_id is None or sync.first_text(info.get("user_id")) != binding:
                continue
            client = sync.WeLingClient(account["base_url"])
            client.timeout = account.get("weiling_timeout_seconds", 5)
            contacts = client.external_contacts(client_id, strict=True)
            verified = client.self_info(client_id)
            if sync.first_text(verified.get("user_id")) != binding:
                continue
        except (sync.HttpError, ValueError, TypeError, OSError, TimeoutError, socket.timeout):
            continue
        unavailable.remove(binding)
        profiles[binding] = {_advisor_name(info.get(field)) for field in ("username", "nickname", "name")
                             if info.get(field) and info.get(field) == verified.get(field)} - {""}
        for contact in contacts:
            nickname = sync.first_text(contact.get("username"), contact.get("realname"),
                                       contact.get("nickname"), contact.get("name"))
            user_id = sync.first_text(contact.get("user_id"))
            external = _external_id(contact)
            hit = {"微信 user_id": user_id, "来源企微账号": account["name"], "企微账号ID": binding,
                   "WeLing 微信昵称": nickname, "私聊会话ID": sync.first_text(contact.get("conversation_id")),
                   "acctid": sync.first_text(contact.get("acctid")), "external_userid": external}
            for field, value in (("name", sync.normalize_nickname(nickname)), ("user", user_id), ("wm", external)):
                if value:
                    index[field, value].append(hit)
    return index, profiles, unavailable


def _identity_conflicts(rows, existing, field):
    previous = defaultdict(set)
    current = defaultdict(set)
    for key, record in existing.items():
        if value := record["fields"].get(field):
            previous[value].add(key)
    for row in rows:
        if value := row[field]:
            current[value].add(row["同步键"])
    return {key for value, keys in current.items() for key in keys if (previous.get(value) or keys) != {key}}


def _match_friend(row, entry, contacts, unavailable, name_counts):
    external = row["external_userid"]
    bound = row["微信 user_id"]
    if external and entry["external_userid"] and external != entry["external_userid"]:
        return "冲突", "与历史记录的 wm 外部联系人 ID 不一致"
    wm_hits = contacts.get(("wm", external), [])
    if bound:
        if any(hit["微信 user_id"] != bound for hit in wm_hits):
            return "冲突", "wm 外部联系人 ID 与已关联的微信 user_id 不一致"
        candidates = contacts.get(("user", bound), [])
        if not candidates or unavailable.intersection(row["企微账号ID"].splitlines()):
            return "待匹配", "本轮未能核对已关联的微信 user_id，保留上次好友信息"
    elif wm_hits:
        candidates = wm_hits
    else:
        nickname = sync.normalize_nickname(row["微信昵称"])
        bindings = entry["bindings"]
        if not bindings:
            return "待匹配", "微伴员工 ID 未能唯一关联到所选微零账号"
        if not nickname:
            return "待匹配", "微伴未返回微信昵称"
        if entry["renamed"] or any(name_counts[binding, nickname] > 1 for binding in bindings):
            return "冲突", "微伴客户同名或同一客户昵称不一致"
        if unavailable.intersection(bindings):
            return "待匹配", "微零账号或好友列表暂不可用，待下次同步核对"
        namesakes = contacts.get(("name", nickname), [])
        candidates = [hit for hit in namesakes if hit["企微账号ID"] in bindings]
        if namesakes and not candidates:
            return "冲突", "仅在其他顾问账号下找到同名好友，不跨账号关联"

    ids = {hit["微信 user_id"] for hit in candidates}
    if len(ids) > 1:
        return "冲突", "所选账号存在多个候选微信 user_id"
    if not ids or "" in ids:
        return "待匹配", "未找到具有 user_id 的同名好友"
    hits = contacts["user", ids.pop()]
    externals = {hit["external_userid"] for hit in [row, *hits]} - {""}
    if len(externals) > 1:
        return "冲突", "联系人的 wm 外部联系人 ID 不一致"
    by_account = {hit["企微账号ID"]: hit for hit in hits}
    ordered = [by_account[binding] for binding in sorted(by_account)]
    row.update(ordered[0])
    row["external_userid"] = next(iter(externals), "")
    for field in ("来源企微账号", "企微账号ID", "私聊会话ID"):
        row[field] = "\n".join(hit[field] for hit in ordered) if any(hit[field] for hit in ordered) else ""
    return "已匹配", ""


def match_customers(customers, contacts, unavailable, existing):
    name_counts = Counter((binding, sync.normalize_nickname(entry["微信昵称"]))
                          for entry in customers.values() for binding in entry["bindings"])
    rows = []
    for key, entry in customers.items():
        previous = existing.get(key, {}).get("fields", {})
        row = {name: "" for name in REQUIRED_FIELDS + OPTIONAL_FIELDS}
        row.update({name: entry[name] for name in ("同步键", "微伴客户ID", "微信昵称", "备注名", "external_userid")})
        row["报名来源"] = sorted(entry["tags"].union(previous.get("报名来源", [])))
        row["微伴跟进员工"] = "\n".join(sorted(entry["staff_names"]))
        row["external_userid"] = _external_id(previous) or entry["external_userid"]
        if row["微伴客户ID"] == entry["external_userid"] and previous.get("微伴客户ID"):
            row["微伴客户ID"] = previous["微伴客户ID"]
        if previous.get("微信 user_id"):
            row.update({field: previous.get(field, "") for field in FRIEND_FIELDS})
        row["匹配结果"], row["匹配说明"] = _match_friend(row, entry, contacts, unavailable, name_counts)
        rows.append(row)
    conflicts = _identity_conflicts(rows, existing, "微信 user_id") | _identity_conflicts(rows, existing, "external_userid")
    for row in rows:
        key = row["同步键"]
        if key in conflicts:
            previous = existing.get(key, {}).get("fields", {})
            row.update({field: previous.get(field, "") for field in FRIEND_FIELDS})
            row["external_userid"] = _external_id(previous) or customers[key]["external_userid"]
            row.update({"匹配结果": "冲突", "匹配说明": "同一好友 ID 对应多个微伴客户，不自动改绑"})
    return rows


def load_signup_data(reader):
    if reader is None:
        raise SyncError("端内报名数据源尚未配置，请核对 Doris 接入")
    try:
        payload = reader() if callable(reader) else reader.read()
    except SyncError:
        raise
    except Exception:
        raise SyncError("读取端内报名与登录数据失败，请核对 Doris 连接和权限") from None
    if (not isinstance(payload, dict) or not isinstance(payload.get("logins"), list)
            or not isinstance(payload.get("applications"), list)):
        raise SyncError("端内报名数据源返回格式无效")
    return payload


def _uid_text(value):
    return sync.first_text(value)


def _time_text(value):
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value).strip().replace("T", " ")


def _enum_text(value, labels):
    text = sync.first_text(value)
    try:
        return labels.get(int(text), "待核实")
    except ValueError:
        return "待核实"


def _application_time(value):
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat(sep=" ", timespec="microseconds")
    return str(value).strip().replace("T", " ", 1)


def _application_order(application):
    application_no = sync.first_text(application.get("application_no"))
    row_id = sync.first_text(application.get("id"))
    return (
        _application_time(application.get("submitted_at")),
        int(application_no) if application_no.isdigit() else -1,
        int(row_id) if row_id.isdigit() else -1,
        application_no,
        row_id,
    )


def signup_index(payload):
    logins = {}
    by_uid = defaultdict(set)
    placeholders = set()
    for record in payload["logins"]:
        if not isinstance(record, dict):
            raise SyncError("端内报名数据源返回格式无效")
        uid = _uid_text(record.get("uid"))
        nickname = sync.first_text(record.get("nickname"))
        normalized = sync.normalize_nickname(nickname)
        if not uid:
            continue
        by_uid[uid].add(nickname)
        if not normalized:
            continue
        if DEFAULT_NICKNAME_RE.fullmatch(normalized):
            placeholders.add(normalized)
            continue
        logins.setdefault(normalized, {}).setdefault(uid, set()).add(nickname)

    applications = defaultdict(list)
    for record in payload["applications"]:
        if not isinstance(record, dict):
            raise SyncError("端内报名数据源返回格式无效")
        uid = _uid_text(record.get("uid"))
        if not uid:
            continue
        applications[uid].append(record)
    for records in applications.values():
        records.sort(key=_application_order, reverse=True)
    return {
        "logins": {name: {uid: sorted(nicknames) for uid, nicknames in uids.items()}
                   for name, uids in logins.items()},
        "by_uid": by_uid,
        "applications": dict(applications),
        "placeholders": placeholders,
    }


def enrich_signup(rows, customers, directory, existing):
    weiban_names = Counter(sync.normalize_nickname(entry["微信昵称"]) for entry in customers.values())
    for row in rows:
        key = row["同步键"]
        previous = existing.get(key, {}).get("fields", {})
        bound = previous.get("侠客汇 UID")
        normalized = sync.normalize_nickname(row["微信昵称"])
        if bound:
            if bound not in directory["by_uid"]:
                row.update({field: previous.get(field, "") for field in SIGNUP_FIELDS})
                row.update({"是否报名": "待核实", "端内匹配状态": "待核实",
                            "端内匹配说明": "登录表本轮未返回已关联 UID，保留原关联"})
                continue
            row["侠客汇 UID"] = bound
            names = directory["logins"].get(normalized, {}).get(bound) or directory["by_uid"][bound]
            row["小程序昵称"] = row["微信昵称"] if row["微信昵称"] in names else min(filter(bool, names), default="")
            continue
        if not normalized:
            row.update({"是否报名": "待核实", "端内匹配状态": "待核实",
                        "端内匹配说明": "微伴未返回可用微信昵称"})
            continue
        if customers[key]["renamed"]:
            row.update({"是否报名": "待核实", "端内匹配状态": "待核实",
                        "端内匹配说明": "同一微伴客户昵称不一致，不自动关联端内 UID"})
            continue
        if weiban_names[normalized] > 1:
            row.update({"是否报名": "待核实", "端内匹配状态": "重名待核实",
                        "端内匹配说明": f"微伴名单中有 {weiban_names[normalized]} 名同名客户，不自动关联端内 UID"})
            continue
        candidates = directory["logins"].get(normalized, {})
        if not candidates:
            if normalized in directory["placeholders"]:
                row.update({"是否报名": "待核实", "端内匹配状态": "待核实",
                            "端内匹配说明": "端内登录昵称为默认占位，不能用于关联"})
            else:
                row.update({"是否报名": "待核实", "端内匹配状态": "未匹配到端内用户",
                            "端内匹配说明": "端内登录昵称中没有同名用户"})
            continue
        if len(candidates) > 1:
            row.update({"是否报名": "待核实", "端内匹配状态": "重名待核实",
                        "端内匹配说明": f"端内登录表有 {len(candidates)} 个同名 UID，不自动选取"})
            continue
        uid, nicknames = next(iter(candidates.items()))
        matched_nickname = row["微信昵称"] if row["微信昵称"] in nicknames else nicknames[0]
        row.update({"侠客汇 UID": uid, "小程序昵称": matched_nickname})

    conflicts = _identity_conflicts(rows, existing, "侠客汇 UID")
    for row in rows:
        key = row["同步键"]
        if key in conflicts:
            previous = existing.get(key, {}).get("fields", {})
            row.update({"侠客汇 UID": previous.get("侠客汇 UID", ""), "小程序昵称": previous.get("小程序昵称", ""),
                        "是否报名": "待核实", "端内匹配状态": "重名待核实",
                        "端内匹配说明": "同一端内 UID 对应多个微伴客户，不自动改绑"})
            continue
        uid = row["侠客汇 UID"]
        if not uid or row["是否报名"] == "待核实":
            continue
        reason = ("昵称精确匹配到端内登录 UID" if sync.normalize_nickname(row["微信昵称"]) == sync.normalize_nickname(row["小程序昵称"])
                  else "按已关联的端内登录 UID 核对")
        applications = directory["applications"].get(uid, [])
        if not applications:
            row.update({"是否报名": "否", "端内匹配状态": "疑似未报名",
                        "端内匹配说明": reason + "，但该 UID 没有报名申请记录"})
            continue
        latest = applications[0]
        if len(applications) > 1:
            reason += f"；该 UID 共 {len(applications)} 条申请记录，展示最新一条"
        row.update({
            "是否报名": "是",
            "报名时间": _time_text(latest.get("submitted_at")),
            "店铺名称": sync.first_text(latest.get("store_name")),
            "审核状态": _enum_text(latest.get("audit_status"), AUDIT_STATUS),
            "报名有效性": _enum_text(latest.get("validity"), VALIDITY_STATUS),
            "端内匹配状态": "疑似已报名",
            "端内匹配说明": reason,
        })
    return rows


def signup_stats(rows):
    states = Counter(row["端内匹配状态"] for row in rows)
    return {
        "signup_matched": states["疑似已报名"] + states["疑似未报名"],
        "signup_reported": states["疑似已报名"],
        "signup_not_reported": states["疑似未报名"],
        "signup_conflict": states["重名待核实"],
        "signup_unmatched": states["未匹配到端内用户"],
        "signup_needs_review": states["待核实"],
    }


def open_table(target):
    url, token, table_id = table_coordinates(target)
    table = sync.FeishuCliBackend(token, table_id)
    resolved = table._run("+url-resolve", extra=["--url", url]).get("data") or {}
    base = resolved.get("base_token") or resolved.get("app_token")
    target_id = resolved.get("table_id") or resolved.get("selected_block_id")
    if target_id != table_id or not isinstance(base, str) or not re.fullmatch(r"[a-zA-Z0-9]+", base):
        raise SyncError("无法确认飞书链接对应的数据表，请复制目标表的完整链接")
    table.app_token = base
    return table


def table_fields(table):
    info = table._run("+field-list").get("data") or {}
    columns = info if isinstance(info, list) else info.get("fields") or info.get("items") or []
    schema = {item.get("name") or item.get("field_name"): item for item in columns}
    if not schema or None in schema:
        raise SyncError("无法读取飞书字段，请核对数据表链接及权限")
    managed = REQUIRED_FIELDS + OPTIONAL_FIELDS
    fields = [name for name in managed if name in schema]
    missing = [name for name in (*managed, ENTRY_TIME) if name not in schema]
    invalid = [name for name in fields if name != "报名来源" and schema[name].get("type") not in ("text", "Text", 1)]
    if invalid:
        raise SyncError("以下同名列不是文本类型，请核对目标表：" + "、".join(invalid))
    source = schema.get("报名来源")
    if source and not (source.get("type") == "select" and source.get("multiple") is True or source.get("type") == 4):
        raise SyncError("请使用多选类型的「报名来源」字段")
    if ENTRY_TIME in schema and schema[ENTRY_TIME].get("type") not in ("created_at", 1001):
        raise SyncError("请使用创建时间类型的「首次入表时间」字段")
    return fields, missing


def field_schema(name, labels):
    if name == "报名来源":
        return {"name": name, "type": "select", "multiple": True, "options": [{"name": tag} for tag in labels]}
    return {"name": name, "type": "created_at" if name == ENTRY_TIME else "text"}


def read_table(table, fields):
    if "同步键" not in fields:
        return {}
    records, _ = table.all_records(fields=fields)
    index = {}
    for record in records:
        key = record["fields"].get("同步键")
        if not key:
            continue
        if key in index or not record["record_id"]:
            raise SyncError("飞书名单中同步键重复或缺少记录 ID，请核对后重新预览")
        labels = record["fields"].get("报名来源") or []
        if not isinstance(labels, list) or any(not isinstance(label, str) for label in labels):
            raise SyncError("无法核对飞书报名来源多选值，请检查表结构")
        record["fields"]["报名来源"] = sorted(set(labels))
        index[key] = record
    return index


def merge_history(customers, existing):
    by_id = defaultdict(set)
    for key, record in existing.items():
        for field in ("微伴客户ID", "external_userid"):
            value = record["fields"].get(field)
            if value:
                by_id[field, value].add(key)
    merged = {}
    for key, entry in customers.items():
        keys = {key} if key in existing else set()
        for field in ("微伴客户ID", "external_userid"):
            if entry[field]:
                keys.update(by_id[field, entry[field]])
        if len(keys) > 1 or merged.keys() & keys:
            raise SyncError("微伴客户标识与飞书记录无法一一对应，请核对同步键和外部联系人 ID")
        entry["同步键"] = next(iter(keys), key)
        merged[entry["同步键"]] = entry
    return merged


def changes(rows, fields, existing):
    creates, updates = [], []
    for row in rows:
        desired = {name: row[name] for name in fields}
        record = existing.get(row["同步键"])
        if not record:
            creates.append(desired)
            continue
        different = {name: value or None for name, value in desired.items()
                     if (record["fields"].get(name) or "") != value}
        if different:
            updates.append((record["record_id"], different))
    return creates, updates


def execute(values, request, expected_digest=None, *, scheduled=False, signup_reader=None, advisor_links=None):
    stage = "读取飞书名单表"
    try:
        table = open_table(request["target"]) if request["target"] else None
        if not table and (scheduled or expected_digest is not None):
            raise SyncError("请先指定飞书报名表并重新预览")
        fields, missing = table_fields(table) if table else ([], [])
        if scheduled and missing:
            raise SyncError("飞书名单字段缺失，请暂停定时同步并重新预览")
        selected_fields = REQUIRED_FIELDS + OPTIONAL_FIELDS
        stage = "拉取微伴标签客户"
        client = sync.WeibangClient(values["weibang_cookie"])
        customers, counts = read_customers(client, request["tags"])
        stage = "核对飞书已有记录"
        existing = read_table(table, fields) if table else {}
        customers = merge_history(customers, existing)
        stage = "读取微零外部联系人"
        accounts = select_accounts(request["accounts"], values["accounts"])
        selected = set(request["accounts"])
        contacts, profiles, unavailable = contact_index(accounts, selected)
        links = advisor_bindings(customers, profiles, selected, unavailable, advisor_links or {})
        rows = match_customers(customers, contacts, unavailable, existing)
        stage = "读取端内报名与登录数据"
        directory = signup_index(load_signup_data(signup_reader))
        enrich_signup(rows, customers, directory, existing)
        rows.sort(key=lambda row: row["同步键"])
        states = Counter(row["匹配结果"] for row in rows)
        stats = {"tags": counts, "rows": len(rows), "matched": states["已匹配"], "conflict": states["冲突"],
                 "unmapped": sum(not entry["bindings"] for entry in customers.values()),
                 "unmatched": states["待匹配"], "missing_id": sum(not item["微伴客户ID"] for item in rows),
                 "weiban_wm": sum(bool(entry["external_userid"]) for entry in customers.values()),
                 "missing_wm": sum(not item["external_userid"] for item in rows), **signup_stats(rows)}
        if unavailable:
            stats["unavailable_accounts"] = sorted(unavailable)
        if links:
            stats["new_advisor_links"] = len(links) - len(advisor_links or {})
        if not table:
            return stats, None
        creates, updates = changes(rows, selected_fields, existing)
        stats.update(created=len(creates), updated=len(updates), unchanged=len(rows) - len(creates) - len(updates))
        if missing:
            stats["new_fields"] = missing
        if not scheduled:
            revision = digest([request, table.app_token, fields, missing, links, rows, creates, updates])
            if expected_digest is None:
                return stats, revision
            if revision != expected_digest:
                raise SyncError("客户、账号或目标表内容已变化，请重新预览")
        if missing:
            stage = "补齐飞书字段，部分列可能已创建，请重新预览"
            table._run("+field-create", [field_schema(name, counts) for name in missing])
            actual, still_missing = table_fields(table)
            if still_missing or changes(rows, actual, read_table(table, actual)) != (creates, updates):
                raise SyncError("补列后飞书表结构或记录与预览不一致，请重新预览")
        if creates or updates:
            stage = "写入飞书名单，部分记录可能已写入，请重新预览"
            if creates:
                table.batch_create(creates)
            if updates:
                table.batch_update(updates, include_nulls=True)
            stage = "回读飞书名单，请重新预览核对结果"
            for delay in (0, 1, 2):
                if delay:
                    time.sleep(delay)
                pending = changes(rows, selected_fields, read_table(table, selected_fields))
                if not any(pending):
                    break
            else:
                raise SyncError("飞书回读与预览不一致，部分记录可能已写入，请重新预览")
        if advisor_links is not None:
            advisor_links.update(links)
        return stats, None
    except SyncError:
        raise
    except sync.HttpError as exc:
        if stage == "拉取微伴标签客户" and str(exc.code) == "10031":
            raise SyncError("微伴找不到用户凭据（10031），请在群邀请同步中更新微伴接入后重试") from None
        raise SyncError(f"{stage}失败，请核对连接、登录状态及权限") from None
    except Exception:
        raise SyncError(f"{stage}失败，请核对连接、登录状态及权限") from None
