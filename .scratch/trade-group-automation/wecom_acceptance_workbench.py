"""受控 Q13 验收：单条约定样本，或指定企微测试群持续接收新文本。

--params-file 接收私有 JSON 对象，用下列 Q13_* 环境同名键；环境覆盖 JSON。
口令只从受保护的私有文件读取，不放入 JSON 或命令行。
--continuous 默认只收件；加 --recognize-purchases 可预览求购识别。
再加 --inventory-file 时使用普通求购流程查样本货盘，不安排外发。
--reply-templates 只在持续接收的样本货盘工作台启用引用回复文案配置；运营可查看，
--reply-admin-id 指定的独立账号使用 Q13_UI_REPLY_ADMIN_KEY_FILE，只能保存文案。
--ui-only 只监听所选工作台端口、使用同一验收账本，默认不接收企微新消息。
再加 --wecom-ingress 才开放同一端口的受鉴权 SCRM 收件入口，仍不外发。
启用识别须显式配置已获准的 HTTPS 模型和机型目录；--resume 仅恢复同一模式、范围和数据集。
先停止原预览进程；--resume --upgrade-preview 允许原范围一次性采用指定样本货盘，不补跑旧预览。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import socket
import sqlite3
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace


USER_CONFIG = {
    "scope": "",
    "data_dir": "",
    "params_file": "",
    "backend_port": 19482,
    "ui_port": 19481,
    "operator_id": "q13-operator",
    "continuous": False,
    "resume": False,
    "upgrade_preview": False,
    "recognize_purchases": False,
    "inventory_file": "",
    "reply_templates": False,
    "reply_admin_id": "",
    "ui_only": False,
    "wecom_ingress": False,
    "phone_catalog_file": "",
    "tablet_catalog_file": "",
    "purchase_model_url": "",
    "purchase_model_name": "",
    "purchase_poll_seconds": 2.0,
}
HOST = "127.0.0.1"
RESERVED_PORTS = {8060, 18079, 18082, 19350, 19360, 19450, 19460, 19470, 19480}
IDENTITY_KEYS = ("Q13_WECOM_BINDING_ID", "Q13_WECOM_ACCOUNT_ID", "Q13_WECOM_GROUP_ID",
                 "Q13_WECOM_SENDER_ID", "Q13_WECOM_SAMPLE_TEXT")
START_KEY = "Q13_WECOM_START_AT"
PURCHASE_MODEL_KEY = "Q13_PURCHASE_MODEL_KEY_FILE"
REPLY_ADMIN_KEY = "Q13_UI_REPLY_ADMIN_KEY_FILE"
MARKER = ".q13-acceptance"
ADOPTION_MARKER = ".q13-inventory-adoption"
CREDENTIAL_KEYS = {"api": "Q13_SOURCE_KEY_FILE", "internal": "Q13_INTERNAL_KEY_FILE",
                   "operator": "Q13_UPSTREAM_OPERATOR_KEY_FILE", "ui": "Q13_UI_OPERATOR_KEY_FILE"}
ALL_CREDENTIAL_KEYS = {**CREDENTIAL_KEYS, "model": PURCHASE_MODEL_KEY, "reply_admin": REPLY_ADMIN_KEY}

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from middle_platform.business import TradeService
from middle_platform.config import Settings, read_secret
from middle_platform.contracts import IntegrationUnavailable, JsonEndpoint, Messenger, MissingTradeBackend
from middle_platform.inbound import is_wecom_recovery
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogPurchaseTradeRecognizer, ControlledRecognizer
from middle_platform.scoped_inventory import MANIFEST_LIMIT, ScopedInventoryBackend
from middle_platform.store import TradeConflict, TradeStore
from middle_platform.workbench_remote import WorkbenchRemoteRuntime
from middle_platform.workbench_simulation import LimitedRecognizer


def valid_id(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and all(
        not character.isspace() and character.isprintable() for character in value)


class AcceptanceIdentity(MissingTradeBackend):
    def __init__(self, sender, group):
        self.sender, self.group = sender, group

    def resolve_member(self, wechat_id, group_id):
        approved = (wechat_id, group_id) == (self.sender, self.group)
        return {"approved": approved, "merchant_id": "q13-test-buyer" if approved else ""}


class AcceptanceTrade(TradeService):
    def __init__(self, store, settings, coordinates, *, start_at=None, purchase_catalog=None, inventory=None, clock=time.time):
        binding, account, group, sender, text = coordinates
        self.start_at = start_at
        self.inventory = inventory
        self.purchase_catalog = purchase_catalog if inventory is None else None
        if inventory is not None:
            if (start_at is None or purchase_catalog is None or settings.reply_planning_enabled or settings.send_enabled
                    or inventory.scope != settings.scope or inventory.group_id != group):
                raise ValueError("样本查数仅限指定的持续接收范围，且不得启用回复")
            backend = inventory
            endpoint = JsonEndpoint(settings.model_url, settings.model_key_file, timeout=settings.request_timeout_seconds)
            recognizer = CatalogPurchaseTradeRecognizer(endpoint, settings.model_name, purchase_catalog,
                                                        max_calls=settings.model_max_calls, max_tokens=settings.model_max_tokens)
        else:
            backend = AcceptanceIdentity(sender, group) if start_at is None else MissingTradeBackend()
            recognizer = LimitedRecognizer(store) if start_at is None else None
        super().__init__(store, backend, Messenger(JsonEndpoint("", ""), settings.scope, enabled=False),
                         recognizer, settings, clock=clock)
        self.expected = dict(scope=settings.scope, binding_id=binding, account_id=account, group_id=group,
                             conversation_id=group, type="wechat.message", direction="in")
        if start_at is None:
            self.expected.update(sender_id=sender, content={"text": text, "media": []})

    def _validate_source_event(self, event):
        required = {*self.expected, "sender_id", "content", "message_id", "event_id", "occurred_at"}
        if isinstance(event, dict) and self.start_at is not None and is_wecom_recovery(event):
            required.add("delivery_mode")
        if not isinstance(event, dict) or set(event) != required or any(
                event[key] != value for key, value in self.expected.items()):
            raise PermissionError("outside this WeCom acceptance scope")
        message_id, timestamp = event["message_id"], event["occurred_at"]
        if not valid_id(message_id) or type(timestamp) is not int or not 0 < timestamp <= 9_999_999_999:
            raise ValueError("invalid WeCom message identity or timestamp")
        if self.start_at is not None:
            if (timestamp <= self.start_at or not valid_id(event["sender_id"])
                    or event["sender_id"] == self.expected["account_id"]):
                raise PermissionError("outside this WeCom acceptance scope")
            content = event["content"]
            if not isinstance(content, dict) or set(content) != {"text", "media"} or content["media"] != []:
                raise ValueError("expected a WeCom text message")
            text = content["text"]
            if not isinstance(text, str) or not 0 < len(text) <= 65_536 or not text.strip():
                raise ValueError("invalid WeCom message text")
        identity = json.dumps([event[key] for key in ("binding_id", "account_id", "conversation_id", "message_id")],
                              separators=(",", ":"))
        event_id = "scrm:wecom:" + hashlib.sha256(identity.encode()).hexdigest()
        if event["event_id"] != event_id:
            raise ValueError("invalid WeCom event identity")
        return event_id

    def ingest(self, event):
        event_id = self._validate_source_event(event)
        if self.start_at is not None:
            receipt = super().ingest(event)
            if self.inventory is not None:
                self.inventory.resolve_member(event["sender_id"], event["group_id"])
            return receipt
        with self.store.transaction():
            if not self.store.event_record(event_id) and self.store.list("batch"):
                raise TradeConflict("this acceptance scope has already received its sample")
            return super().ingest(event)

    def restore_inventory_members(self):
        if self.inventory is None:
            return
        with self.store.transaction():
            for batch in self.store.list("batch"):
                events = batch.get("events")
                if not isinstance(events, list) or not events:
                    raise ValueError("验收批次缺少已接收的企微原始事件")
                for event in events:
                    try:
                        event_id = self._validate_source_event(event)
                    except (ValueError, PermissionError):
                        raise ValueError("验收批次存在不属于当前范围的企微原始事件") from None
                    record = self.store.event_record(event_id)
                    if (not record or record["payload"] != event or record["result"].get("accepted") is not True
                            or record["result"].get("event_id") != event_id or record["result"].get("batch_id") != batch["id"]
                            or any(batch.get(field) != event[field] for field in ("type", "sender_id", "group_id", "conversation_id"))):
                        raise ValueError("验收批次与已接收的企微原始事件不一致")
                    self.inventory.resolve_member(event["sender_id"], event["group_id"])

    def decide(self, kind, identifier, body, operator):
        if self.inventory is not None:
            with self.store.transaction():
                batch_id = identifier if kind == "batch" else None
                if kind == "issue":
                    issue = self.store.get("issue", identifier)
                    if issue and issue.get("kind") == "batch":
                        batch_id = issue["subject_id"]
                if batch_id and "purchase_intake" in (self.store.get("batch", batch_id) or {}):
                    raise PermissionError("历史预览仅作证据，不进入业务处理")
                return super().decide(kind, identifier, body, operator)
        return super().decide(kind, identifier, body, operator)

    def run(self, context):
        if self.start_at is not None and self.inventory is None:
            raise PermissionError("continuous WeCom acceptance only receives messages")
        return super().run(context)

    def state(self):
        state = super().state()
        return {**state, "wecom_acceptance": "purchase_preview"} if self.purchase_catalog is not None else state

    def _purchase_result(self, status, **fields):
        return {"status": status, "model": self.settings.model_name, "catalog_sha256": self.purchase_catalog.sha256, **fields}

    def _recognize_purchase_batch(self, batch):
        texts = [event["content"]["text"] for event in batch["events"]]
        if len(texts) > 20 or sum(map(len, texts)) > 10_000:
            return self._purchase_result("skipped", reason="input_too_large")
        endpoint = JsonEndpoint(self.settings.model_url, self.settings.model_key_file, timeout=self.settings.request_timeout_seconds)
        recognizer = ControlledRecognizer(endpoint, self.settings.model_name, mode="purchase", allow_no_purchase=True,
                                          max_calls=self.settings.model_max_calls, max_tokens=self.settings.model_max_tokens)
        try:
            result = recognizer.recognize_purchase([{"text": text} for text in texts], self.purchase_catalog, {})
        except (IntegrationUnavailable, OSError, ValueError, RecursionError):
            return self._purchase_result("unavailable", reason="model_unavailable")
        lookups = [{key: lookup[key] for key in ("query", "match_type", "total", "truncated")}
                   for lookup in recognizer.last_catalog_lookups]
        if not result["intents"]:
            return self._purchase_result("no_draft", lookups=lookups)
        return self._purchase_result("draft", intent=result["intents"][0], lookups=lookups)

    def _finish_purchase_batch(self, batch, action, outcome, *, recovered=False):
        failed = outcome["status"] == "unavailable"
        with self.store.transaction():
            if self.store.settle(action["action_key"], "failed" if failed else "confirmed",
                                 {"purchase_intake": outcome["status"]}, token=None if recovered else action["lease_token"]):
                self.store.put("batch", batch["id"], {**batch, "state": "blocked" if failed else "processed",
                                                       "purchase_intake": outcome})
                self.store.settle("batch:" + batch["id"], "cancelled", {"preview_only": True})

    def process_purchases(self, *, limit=1):
        if self.purchase_catalog is None:
            return 0
        for action in self.store.actions(("executing",)):
            if action["kind"] == "batch_work":
                with self.store.transaction():
                    if self.store.recover_expired(action["action_key"]):
                        batch = self.store.get("batch", action["payload"]["batch_id"])
                        self._finish_purchase_batch(batch, action, self._purchase_result("unavailable", reason="interrupted"), recovered=True)
        completed = 0
        for action in self.store.due(("batch_work",), limit=limit):
            with self.store.transaction():
                batch = self.store.get("batch", action["payload"]["batch_id"])
                if batch is None or batch["state"] != "waiting" or batch["quiet_at"] > self.clock():
                    continue
                claimed = self.store.claim(action["action_key"],
                    lease_seconds=self.settings.model_max_calls * self.settings.request_timeout_seconds + 60)
                if not claimed:
                    continue
                batch = self.store.put("batch", batch["id"], {**batch, "state": "processing"})
            outcome = self._recognize_purchase_batch(batch)
            self._finish_purchase_batch(batch, claimed, outcome)
            completed += 1
        return completed


def validate_reply_template_options(arguments):
    if arguments.wecom_ingress and not (arguments.ui_only and arguments.reply_templates):
        raise ValueError("--wecom-ingress 须与 --ui-only 及 --reply-templates 同用")
    if arguments.ui_only and not arguments.reply_templates:
        raise ValueError("--ui-only 须与 --reply-templates 同用")
    if not arguments.reply_templates:
        if arguments.reply_admin_id:
            raise ValueError("--reply-admin-id 仅可与 --reply-templates 同用")
        return
    if not (arguments.continuous and arguments.recognize_purchases and arguments.inventory_file):
        raise ValueError("--reply-templates 仅用于持续接收的求购样本货盘工作台")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", arguments.reply_admin_id) or arguments.reply_admin_id == arguments.operator_id:
        raise ValueError("--reply-admin-id 必须是 1–60 位 ASCII 字母、数字、短横线或下划线，且不得与运营账号相同")


def validate_options(arguments):
    if not re.fullmatch(r"q13-[A-Za-z0-9][A-Za-z0-9_.-]{0,84}", arguments.scope):
        raise ValueError("请使用新的 q13- 开头的验收作用域（ASCII 字母、数字、点、下划线或短横线）")
    ports = (arguments.ui_port,) if arguments.ui_only else (arguments.ui_port, arguments.backend_port)
    if len(set(ports)) != len(ports) or any(port in RESERVED_PORTS or not 1024 <= port <= 65535 for port in ports):
        raise ValueError("监听端口必须有效、互不相同且不占用保留端口")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", arguments.operator_id):
        raise ValueError("本地操作员名必须是 1–60 位 ASCII 字母、数字、短横线或下划线")
    if not arguments.data_dir:
        raise ValueError("请指定专用、空的 --data-dir，不复用既有工作台目录")
    if arguments.resume and not arguments.continuous:
        raise ValueError("--resume 仅可用于 --continuous 的专用接收库")
    validate_reply_template_options(arguments)
    if arguments.inventory_file and not (arguments.continuous and arguments.recognize_purchases):
        raise ValueError("--inventory-file 须与 --continuous 及 --recognize-purchases 同用")
    if arguments.upgrade_preview and not (arguments.resume and arguments.inventory_file):
        raise ValueError("--upgrade-preview 仅可与 --resume 和 --inventory-file 同用")
    if arguments.recognize_purchases and (not arguments.continuous or
            not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", arguments.purchase_model_name) or
            not 0.5 <= arguments.purchase_poll_seconds <= 30):
        raise ValueError("求购试识别须使用 --continuous、有效模型名及 0.5–30 秒轮询间隔")
    if arguments.recognize_purchases:
        if not arguments.purchase_model_url.startswith("https://"):
            raise ValueError("求购试识别须显式指定获准的 HTTPS 模型地址")
        JsonEndpoint(arguments.purchase_model_url, "")
        if not arguments.phone_catalog_file or not Path(arguments.phone_catalog_file).is_file():
            raise ValueError("求购试识别须显式指定可读的机型目录文件")
    if arguments.tablet_catalog_file and not Path(arguments.tablet_catalog_file).is_file():
        raise ValueError("平板目录文件不可读")
    directory = Path(arguments.data_dir).resolve()
    if not arguments.resume and directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise ValueError("验收数据目录必须不存在或为空")
    return directory


def read_credentials(paths):
    credentials = {}
    for role, path in paths.items():
        key = ALL_CREDENTIAL_KEYS[role]
        try:
            credentials[role] = read_secret(path)
        except (OSError, UnicodeError, ValueError):
            raise ValueError(f"无法读取凭据文件：{key}") from None
        if not re.fullmatch(r"[!-~]{32,1024}", credentials[role]):
            raise ValueError(f"凭据须使用 32–1024 位可见 ASCII 字符：{key}")
    if len(set(credentials.values())) != len(paths):
        raise ValueError("各用途的凭据必须互不相同")
    return credentials


def load_private(params_file, *, continuous=False, recognize_purchases=False, reply_templates=False):
    if recognize_purchases and not continuous:
        raise ValueError("求购试识别只用于持续接收")
    allowed = {*IDENTITY_KEYS, *ALL_CREDENTIAL_KEYS.values(), START_KEY}
    configuration = {}
    base = Path.cwd()
    if params_file:
        try:
            path = Path(params_file).resolve(strict=True)
            configuration = json.loads(path.read_text(encoding="utf-8-sig"))
            base = path.parent
        except (OSError, UnicodeError, ValueError):
            raise ValueError("无法读取验收参数 JSON") from None
        if not isinstance(configuration, dict) or set(configuration) - allowed:
            raise ValueError("验收参数 JSON 只接受约定的 Q13_* 字段")
    values = {key: os.environ.get(key, configuration.get(key)) for key in allowed}
    coordinates = tuple(values[key] for key in IDENTITY_KEYS)
    binding, account, group, sender, sample = coordinates
    if not all(map(valid_id, (binding, account, group))) or not group.startswith("R:") or len(group) <= 2:
        raise ValueError("必须提供指定测试绑定、接收账号和完整 R: 群 ID")
    start_at = None
    if continuous:
        if sender not in (None, "") or sample not in (None, ""):
            raise ValueError("持续接收模式不设置发送人或样本文本")
        start_at = values[START_KEY]
        if isinstance(start_at, str) and re.fullmatch(r"[0-9]{1,10}", start_at):
            start_at = int(start_at)
        if type(start_at) is not int or not 0 < start_at <= 9_999_999_999:
            raise ValueError(f"持续接收模式需要有效的启用起点 {START_KEY}，用于排除历史消息")
    else:
        if not valid_id(sender) or sender == account:
            raise ValueError("单条验收必须指定非自身的发送人 ID")
        if not isinstance(sample, str) or not 1 <= len(sample) <= 4000:
            raise ValueError("样本必须是一条有限识别器支持的明确新求购原文")
        try:
            recognized = LimitedRecognizer(SimpleNamespace(list=lambda kind: [])).recognize(
                [{"text": sample, "media": []}], {"merchant_id": "q13-test-buyer"})
        except ValueError:
            raise ValueError("样本不符合有限识别器的新求购格式") from None
        if [intent.get("intent") for intent in recognized["intents"]] != ["buy"]:
            raise ValueError("样本必须只产生一条新求购")
    paths = {}
    credential_keys = {**CREDENTIAL_KEYS, **({"model": PURCHASE_MODEL_KEY} if recognize_purchases else {})}
    if reply_templates:
        credential_keys["reply_admin"] = REPLY_ADMIN_KEY
    for role, key in credential_keys.items():
        if not isinstance(values[key], str) or not values[key]:
            raise ValueError(f"缺少受保护的凭据文件：{key}")
        try:
            paths[role] = str(((Path.cwd() if key in os.environ else base) / values[key]).resolve(strict=True))
        except (OSError, UnicodeError, ValueError):
            raise ValueError(f"无法读取凭据文件：{key}") from None
    credentials = read_credentials(paths)
    return coordinates, paths, credentials["ui"], start_at


def load_sample_inventory(arguments, group):
    if not arguments.inventory_file:
        return None, None
    if not (arguments.continuous and arguments.recognize_purchases):
        raise ValueError("--inventory-file 须与 --continuous 及 --recognize-purchases 同用")
    with Path(arguments.inventory_file).open("rb") as source:
        raw = source.read(MANIFEST_LIMIT + 1)
    if len(raw) > MANIFEST_LIMIT:
        raise ValueError("样本货盘文件超过大小限制")
    try:
        manifest = json.loads(raw)
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError("样本货盘不是有效 JSON 文件") from None
    backend = ScopedInventoryBackend(manifest, scope=arguments.scope, group_id=group)
    return backend, hashlib.sha256(raw).hexdigest()


def verify_preview_drained(database, scope):
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        active = connection.execute(
            "SELECT 1 FROM trade_actions WHERE scope=? AND kind='batch_work' AND state='executing' LIMIT 1",
            (scope,),
        ).fetchone()
        processing = connection.execute(
            "SELECT 1 FROM trade_entities WHERE scope=? AND kind='batch' AND json_extract(body,'$.state')='processing' LIMIT 1",
            (scope,),
        ).fetchone()
    finally:
        connection.close()
    if active or processing:
        raise ValueError("原预览仍有批次执行中，请先停止接入并在原模式处理完再升级")


def prepare_directory(arguments, directory, private, *, create=False):
    coordinates, paths, _, start_at = private
    validate_reply_template_options(arguments)
    if (arguments.continuous != (start_at is not None) or arguments.recognize_purchases != ("model" in paths)
            or arguments.reply_templates != ("reply_admin" in paths)):
        raise ValueError("验收参数与启动模式不一致")
    marker = directory / MARKER
    adoption = directory / ADOPTION_MARKER
    database = directory / "trade.sqlite3"
    inventory, inventory_fingerprint = load_sample_inventory(arguments, coordinates[2])
    if arguments.upgrade_preview and not (arguments.resume and inventory is not None):
        raise ValueError("--upgrade-preview 仅可与 --resume 和 --inventory-file 同用")

    def marker_value(mode, *dataset):
        return hashlib.sha256(json.dumps(
            (mode, arguments.scope, *coordinates[:3], start_at, *dataset), ensure_ascii=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()

    mode = "sample-inventory" if inventory is not None else "purchase-preview" if arguments.recognize_purchases else "continuous"
    dataset = (inventory.dataset_id, inventory_fingerprint) if inventory is not None else ()
    fingerprint = "" if start_at is None else marker_value(mode, *dataset)
    if arguments.resume:
        mismatch = "只能恢复相同作用域、模式、群、绑定、账号、起点和样本数据集的持续接收专用库"
        if (not fingerprint or not marker.is_file() or marker.is_symlink() or not database.is_file()
                or database.is_symlink() or adoption.is_symlink()):
            raise ValueError(mismatch)
        saved = marker.read_text(encoding="utf-8")
        preview = marker_value("purchase-preview")
        if arguments.upgrade_preview:
            if saved != preview or adoption.exists():
                raise ValueError(mismatch)
            verify_preview_drained(database, arguments.scope)
        elif adoption.exists():
            if (inventory is None or not adoption.is_file() or saved != preview
                    or adoption.read_text(encoding="utf-8") != fingerprint):
                raise ValueError(mismatch)
        elif saved != fingerprint:
            raise ValueError(mismatch)
        return inventory, fingerprint
    if create:
        directory.mkdir(parents=True, exist_ok=True)
        if any(directory.iterdir()):
            raise ValueError("验收数据目录必须为空")
        with marker.open("x", encoding="utf-8") as marker_file:
            marker_file.write(fingerprint)
    return inventory, fingerprint


class AcceptanceReplySettings:
    def wecom_reply_templates(self):
        with self.bridge.lock:
            return self.bridge.wecom_reply_templates()

    def save_wecom_reply_templates(self, payload, operator):
        if operator.get("id") != self.reply_admin_id or operator.get("role") != "reply_admin":
            raise PermissionError("仅文案配置账号可以保存企微回复文案")
        with self.bridge.lock:
            return self.bridge.save_wecom_reply_templates(payload, {"id": operator["id"], "role": "admin"})


class AcceptanceReplyRuntime(AcceptanceReplySettings, WorkbenchRemoteRuntime):
    def __init__(self, *, bridge, reply_admin_id, **options):
        super().__init__(**options)
        self.bridge = bridge
        self.reply_admin_id = reply_admin_id

    def snapshot(self, operator):
        if operator["role"] == "reply_admin":
            result = super().snapshot({**operator, "role": "operator"})
            return {**result, "operator": dict(operator)}
        return super().snapshot(operator)


class AcceptanceLocalRuntime(AcceptanceReplySettings):
    mode = "connected"

    def __init__(self, backend, *, ingress_enabled, reply_admin_id):
        self.bridge = backend.extensions["workbench_bridge"]
        self.lock = self.bridge.lock
        self.notifications = backend.extensions["notifications"]
        self.ingress_enabled = ingress_enabled
        self.reply_admin_id = reply_admin_id

    def snapshot(self, operator):
        result = self.bridge.snapshot({**operator, "role": "operator"})
        return {**result, "operator": dict(operator), "connection": {**result["connection"],
                "transport": "in_process", "ingress_enabled": self.ingress_enabled}}

    def detail(self, kind, identifier):
        return self.bridge.detail(kind, identifier)

    def decide(self, kind, identifier, payload, operator):
        if operator.get("role") != "operator":
            raise PermissionError("只有运营账号可以处理业务事项")
        actor = {"id": self.bridge.settings.operator_id + "/" + operator["id"], "role": "operator"}
        with self.lock:
            payload.pop("_operator", None)
            result = self.bridge.decide(kind, identifier, payload, actor)
            try:
                self.notifications.flush(limit=0)
            except Exception:
                logging.getLogger(__name__).error("待办通知未能入队，已保留原事项")
            return result

    def export(self):
        return self.bridge.export()


def build_apps(arguments, directory, private):
    from flask import abort, request

    from middle_platform.server import create_app as create_backend
    from middle_platform.workbench import create_app as create_workbench

    coordinates, paths, ui_password, start_at = private
    users = {arguments.operator_id: {"password": ui_password, "role": "operator"}}
    if arguments.reply_templates:
        credentials = read_credentials(paths)
        if "reply_admin" not in credentials or credentials["ui"] != ui_password:
            raise ValueError("文案配置凭据与启动预检不一致")
        users[arguments.reply_admin_id] = {"password": credentials["reply_admin"], "role": "reply_admin"}
    purchase_catalog = (PhoneCatalog.from_file(arguments.phone_catalog_file,
                                               tablet_path=arguments.tablet_catalog_file)
                        if arguments.recognize_purchases else None)
    inventory, inventory_fingerprint = prepare_directory(arguments, directory, private, create=True)
    settings = Settings(scope=arguments.scope, data_dir=str(directory), batch_seconds=30,
                        send_enabled=False, reply_planning_enabled=inventory is None, feishu_enabled=False,
                        background_enabled=False, sandbox_enabled=False,
                        api_key_file=paths["api"], internal_key_file=paths["internal"],
                        operator_key_file=paths["operator"], operator_id=arguments.operator_id,
                        model_url=arguments.purchase_model_url if purchase_catalog is not None else "", model_key_file=paths.get("model", ""),
                        model_name=arguments.purchase_model_name if purchase_catalog is not None else "")
    service = AcceptanceTrade(TradeStore(directory / "trade.sqlite3", settings.scope), settings, coordinates,
                              start_at=start_at, purchase_catalog=purchase_catalog, inventory=inventory)
    if arguments.resume:
        service.restore_inventory_members()
    backend = create_backend(settings, service=service)
    remote_url = "" if arguments.ui_only else f"http://{HOST}:{arguments.backend_port}"
    runtime = None
    if arguments.ui_only:
        runtime = AcceptanceLocalRuntime(backend, ingress_enabled=arguments.wecom_ingress,
                                         reply_admin_id=arguments.reply_admin_id)
    elif arguments.reply_templates:
        runtime = AcceptanceReplyRuntime(bridge=backend.extensions["workbench_bridge"], base_url=remote_url,
                                         username=settings.operator_id, password_file=paths["operator"],
                                         reply_admin_id=arguments.reply_admin_id)
    ui = create_workbench(directory / "ui", mode="connected", remote_url=remote_url,
                          remote_username=settings.operator_id, remote_password_file=paths["operator"],
                          users=users, runtime=runtime)
    backend.config["SESSION_COOKIE_NAME"] = f"q13_backend_{arguments.backend_port}"
    ui.config["SESSION_COOKIE_NAME"] = f"q13_ui_{arguments.ui_port}"

    @backend.before_request
    def backend_routes():
        allowed = {"health", "login", "ingest", "bridge_state", "bridge_detail", "bridge_export"}
        if start_at is None:
            allowed.add("run")
        if inventory is not None:
            allowed.add("bridge_decide")
        if request.endpoint not in allowed:
            abort(404)

    @ui.before_request
    def ui_routes():
        if arguments.ui_only and request.endpoint in {"buyer_result", "buyer_goods"}:
            abort(404)
        if request.endpoint == "wecom_reply_templates" and not arguments.reply_templates:
            abort(404)
        allowed = {"login", "logout", "resume_remembered_session"} | ({"decide"} if inventory is not None else set())
        if arguments.reply_templates:
            allowed.add("save_wecom_reply_templates")
        if arguments.wecom_ingress:
            allowed.add("wecom_ingest")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.endpoint not in allowed:
            abort(403)

    if arguments.wecom_ingress:
        @ui.post("/api/events", provide_automatic_options=False, merge_slashes=False)
        def wecom_ingest():
            return ui.response_class.from_app(backend.wsgi_app, request.environ)

    if arguments.upgrade_preview:
        with (directory / ADOPTION_MARKER).open("x", encoding="utf-8") as adoption:
            adoption.write(inventory_fingerprint)
    return backend, ui


def serve(arguments, directory, private):
    from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler

    class QuietHandler(WSGIRequestHandler):
        def log_request(self, code="-", size="-"):
            return None

    class ExclusiveServer(ThreadedWSGIServer):
        allow_reuse_address = False

        def server_bind(self):
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    with ExitStack() as servers:
        upstream = None if arguments.ui_only else servers.enter_context(
            ExclusiveServer(HOST, arguments.backend_port, None, QuietHandler))
        frontend = servers.enter_context(ExclusiveServer(HOST, arguments.ui_port, None, QuietHandler))
        backend, frontend.app = build_apps(arguments, directory, private)
        if upstream is not None:
            upstream.app = backend
            thread = Thread(target=upstream.serve_forever, name="q13-backend", daemon=True)
            thread.start()
        worker_stop = Event()
        if arguments.recognize_purchases:
            service = backend.extensions["trade_service"]
            bridge = backend.extensions["workbench_bridge"]

            def purchase_worker():
                while not worker_stop.wait(arguments.purchase_poll_seconds):
                    try:
                        if service.inventory is None:
                            service.process_purchases()
                        else:
                            with bridge.lock:
                                service.run({})
                    except sqlite3.Error:
                        logging.getLogger(__name__).warning("求购处理暂无法读写账本，保留原文")

            Thread(target=purchase_worker, name="q13-purchases", daemon=True).start()
        try:
            print(f"验收工作台：http://{HOST}:{arguments.ui_port}/", flush=True)
            if arguments.wecom_ingress:
                print("仅监听工作台端口；开放指定企微群收件入口，用样本货盘查数，不外发。", flush=True)
            elif arguments.ui_only:
                print("仅监听工作台端口；使用同一验收账本，不接收企微新消息或外发。", flush=True)
            else:
                print(f"来源接入端口：http://{HOST}:{arguments.backend_port}", flush=True)
                if arguments.inventory_file:
                    print("测试群新文本持续进入普通求购流程，用样本货盘查数，只预览引用回复，不外发。", flush=True)
                elif arguments.recognize_purchases:
                    print("测试群新文本持续接收并试识别；仅生成测试草稿，不查库存、建正式事项或外发。", flush=True)
                elif arguments.continuous:
                    print("测试群新文本持续接收；不启动识别 Worker、自动回复或外发。", flush=True)
                else:
                    print("仅本地有限识别和只读验收；30 秒静默后由持有专用 Worker 凭据的工程人员触发 /internal/run。", flush=True)
            frontend.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            worker_stop.set()
            if upstream is not None:
                upstream.shutdown()
                thread.join()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name, help_text in (("scope", "新的 q13- 前缀验收作用域"), ("data_dir", "专用、空且受保护的数据目录"),
                            ("params_file", "受保护的参数 JSON，敏感值不经命令行"),
                            ("inventory_file", "群范围内的样本货盘 JSON；与持续接收和求购识别同用"),
                            ("operator_id", "本地工作台操作员名"), ("backend_port", "来源及 Worker 专用回环端口"),
                            ("ui_port", "同一工作台 UI 的专用回环端口")):
        parser.add_argument("--" + name.replace("_", "-"), default=USER_CONFIG[name],
                            type=type(USER_CONFIG[name]), help=help_text)
    parser.add_argument("--serve", action="store_true", help="显式启动；缺省仅预检，不建库、不监听")
    parser.add_argument("--continuous", action=argparse.BooleanOptionalAction, default=USER_CONFIG["continuous"],
                        help="持续接收指定企微测试群的新入站文本；默认只收件")
    parser.add_argument("--resume", action=argparse.BooleanOptionalAction, default=USER_CONFIG["resume"],
                        help="只重开先前的同一持续接收专用库")
    parser.add_argument("--upgrade-preview", action=argparse.BooleanOptionalAction, default=USER_CONFIG["upgrade_preview"],
                        help="停止原预览后一次性采用样本货盘，不补跑历史预览")
    parser.add_argument("--recognize-purchases", action=argparse.BooleanOptionalAction, default=USER_CONFIG["recognize_purchases"],
                        help="复用获准模型和现有机型目录；不指定样本货盘时仅预览识别")
    parser.add_argument("--reply-templates", action=argparse.BooleanOptionalAction, default=USER_CONFIG["reply_templates"],
                        help="仅在持续接收的样本货盘工作台启用引用回复文案配置，不启用外发")
    parser.add_argument("--reply-admin-id", default=USER_CONFIG["reply_admin_id"], help="独立的文案配置账号名")
    parser.add_argument("--ui-only", action=argparse.BooleanOptionalAction, default=USER_CONFIG["ui_only"],
                        help="仅监听 --ui-port 并使用同一验收账本；默认不开放来源接入")
    parser.add_argument("--wecom-ingress", action=argparse.BooleanOptionalAction, default=USER_CONFIG["wecom_ingress"],
                        help="只在单端口工作台开放指定企微群的 SCRM 收件入口；不开放其他后端路由，不外发")
    parser.add_argument("--purchase-model-url", default=USER_CONFIG["purchase_model_url"], help="已获准使用的 HTTPS 模型地址")
    parser.add_argument("--purchase-model-name", default=USER_CONFIG["purchase_model_name"], help="已获准使用的模型名")
    parser.add_argument("--phone-catalog-file", default=USER_CONFIG["phone_catalog_file"], help="已获准使用的机型目录 JSON")
    parser.add_argument("--tablet-catalog-file", default=USER_CONFIG["tablet_catalog_file"], help="可选的已获准平板目录 JSON")
    parser.add_argument("--purchase-poll-seconds", type=float, default=USER_CONFIG["purchase_poll_seconds"], help="试识别 Worker 轮询秒数")
    argv = sys.argv[1:] if argv is None else argv
    arguments = parser.parse_args(argv)
    if not argv:
        parser.print_help()
        return 0
    try:
        directory = validate_options(arguments)
        private = load_private(arguments.params_file, continuous=arguments.continuous,
                               recognize_purchases=arguments.recognize_purchases, reply_templates=arguments.reply_templates)
        if arguments.serve:
            serve(arguments, directory, private)
        else:
            prepare_directory(arguments, directory, private)
            print("预检通过：未创建数据目录、未监听端口、未连接 SCRM；服务只在显式 --serve 时启动。")
    except ValueError as error:
        parser.error(str(error))
    except OSError:
        parser.error("无法初始化独立验收数据目录或监听；未接入 SCRM")
    except sqlite3.Error:
        parser.error("无法核对既有验收账本，未接入 SCRM")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
