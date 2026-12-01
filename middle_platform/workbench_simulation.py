"""Finite offline message templates and synthetic workbench scenarios."""
from __future__ import annotations

import copy
import re

from .contracts import IntegrationUnavailable, normalize_filters, validate_filters
from .sandbox_state import DEFAULT_PERMISSIONS


DIRECTORY = {
    "accounts": [{"id": "A01", "name": "华南接入账号"}, {"id": "A02", "name": "华东接入账号"}],
    "groups": [
        {"id": "G01", "name": "华南贸易群", "account_id": "A01", "member_ids": ["M01", "M02", "M03"]},
        {"id": "G02", "name": "华东贸易群", "account_id": "A02", "member_ids": ["M01", "M04", "M05"]},
    ],
    "merchants": [
        {"id": merchant, "name": name, "groups": copy.deepcopy(DEFAULT_PERMISSIONS[merchant])}
        for merchant, name in (("M01", "跨群采购商"), ("M02", "华南采购商"), ("M03", "华南供货商"),
                               ("M04", "华东供货商"), ("M05", "华东采购商"))
    ],
}

DEFAULT_PRODUCTS = [
    {"id": "P01", "stock_id": "S01", "seller_id": "M03", "group_id": "G01", "model": "iPhone 15 Pro",
     "capacity": "256G", "condition": "靓机", "color": "黑色", "price": 2900, "quantity": 6,
     "status": "available", "version": 1},
    {"id": "P02", "stock_id": "S02", "seller_id": "M04", "group_id": "G02", "model": "iPhone 15 Pro",
     "capacity": "256G", "condition": "95新", "color": "黑色", "price": 2800, "quantity": 4,
     "status": "available", "version": 1},
    {"id": "P03", "stock_id": "S03", "seller_id": "M03", "group_id": "G01", "model": "iPhone 16 Pro",
     "capacity": "256G", "condition": "靓机", "color": "原色", "price": 4500, "quantity": 3,
     "status": "available", "version": 1},
    {"id": "P04", "stock_id": "S04", "seller_id": "M04", "group_id": "G02", "model": "iPhone 16 Pro",
     "capacity": "256G", "condition": "95新", "color": "白色", "price": 4300, "quantity": 2,
     "status": "available", "version": 1},
]


def _step(text, sender_id, group_id="G01"):
    return {"text": text, "sender_id": sender_id, "group_id": group_id,
            "account_id": "A01" if group_id == "G01" else "A02"}


SCENARIOS = [
    {"id": "overview", "title": "工作台总览", "description": "正常求购、原文链接货源与一条需要人工确认的消息。",
     "steps": [
         _step("求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台", "M01"),
         _step("出货 iPhone 15 Pro 256G 黑色 靓机 报价2900元 6台 http://example.local/goods/P01", "M03"),
         _step("那批机器改一下，合适的话就先收两台", "M02"),
     ]},
    {"id": "matching", "title": "正常撮合", "description": "分别演练先发布货源和先登记求购，结果按当前库存与权限查询。",
     "steps": [
         _step("出货 iPhone 15 Pro 256G 黑色 靓机 报价2900元 6台 http://example.local/goods/P01", "M03"),
         _step("求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台", "M01"),
         _step("求购 iPhone 16 Pro 256G 白色 95新 4400以内 2台", "M05", "G02"),
         _step("出货 iPhone 16 Pro 256G 白色 95新 报价4300元 2台 http://example.local/goods/P04", "M04", "G02"),
     ]},
    {"id": "changes", "title": "条件与库存变化", "description": "修改数量与预算、反馈部分完成，再报告货源售出并结束求购。",
     "steps": [
         _step("求购 iPhone 15 Pro 256G 黑色 靓机 3000以内 5台", "M01"),
         _step("出货 iPhone 15 Pro 256G 黑色 靓机 报价2900元 6台 http://example.local/goods/P01", "M03"),
         _step("修改求购 3100以内 4台", "M01"),
         _step("部分完成 2台", "M01"),
         _step("售出 2台", "M03"),
         _step("全部售完", "M03"),
         _step("求购已完成", "M01"),
     ]},
    {"id": "review", "title": "人工确认", "description": "未能唯一确定的条件与复合意图保留原文，进入团队待办。",
     "steps": [
         _step("那批机器改一下，合适的话就先收两台", "M01"),
         _step("求购 iPhone 15 Pro 或 iPhone 16 Pro，预算待定", "M02"),
     ]},
    {"id": "control", "title": "跨群范围控制", "description": "同一买家跨两群表达相同求购；可分别暂停账号或群并检查其他范围。",
     "steps": [
         _step("求购 iPhone 15 Pro 256G 3000以内 5台", "M01"),
         _step("求购 iPhone 15 Pro 256G 3000以内 5台", "M01", "G02"),
         _step("出货 iPhone 15 Pro 256G 黑色 靓机 报价2900元 6台 http://example.local/goods/P01", "M03"),
         _step("出货 iPhone 15 Pro 256G 黑色 95新 报价2800元 4台 http://example.local/goods/P02", "M04", "G02"),
     ]},
    {"id": "empty", "title": "空白演练", "description": "保留合成货盘，从没有业务消息的新演练开始。", "steps": []},
]

_NUMBER = r"\d+(?:\.\d{1,2})?"
_SEPARATORS = re.compile(r"[\s,，;；。:：]+")
_TOKENS = [
    ("reference", re.compile(r"https?://[^\s<>\"'，。；！？（）]+|/goods/[A-Za-z0-9_.-]+", re.IGNORECASE)),
    ("target_id", re.compile(r"#([A-Za-z0-9][A-Za-z0-9_.:@/-]{0,199})")),
    ("model", re.compile(r"(?:iPhone\s*)?(15|16)\s*Pro(?![A-Za-z0-9])", re.IGNORECASE)),
    ("capacity", re.compile(r"(\d{2,4})\s*(?:GB|G)(?![A-Za-z0-9])", re.IGNORECASE)),
    ("terabytes", re.compile(r"(\d)\s*(?:TB|T)(?![A-Za-z0-9])", re.IGNORECASE)),
    ("condition", re.compile(r"靓机|95新|99新|9新|全新")),
    ("color", re.compile(r"黑色|白色|原色|蓝色|金色|紫色|银色|灰色|绿色")),
    ("price_max", re.compile(r"(?:预算(?:最高|不超过)?|最高|不超过|不高于|上限)\s*(" + _NUMBER + r")\s*元?\s*(?:以内|以下)?")),
    ("price_max", re.compile(r"(" + _NUMBER + r")\s*元?\s*(?:以内|以下)")),
    ("price_min", re.compile(r"(?:最低|不低于)\s*(" + _NUMBER + r")\s*元?")),
    ("quoted_price", re.compile(r"(?:报价|单价|价格)\s*(" + _NUMBER + r")\s*元?")),
    ("quantity", re.compile(r"(?:数量|需要|要|需|共)?\s*(\d+)\s*台")),
]
_PREFIXES = [
    ("cancel", re.compile(r"(?:取消求购|结束求购|不再求购)")),
    ("complete", re.compile(r"(?:求购已完成|求购完成|已收齐|收齐了|全部完成)")),
    ("partial", re.compile(r"(?:部分完成|已收到|已收|已完成)")),
    ("revise", re.compile(r"(?:修改求购|更新求购|求购改为)")),
    ("sell", re.compile(r"(?:出货|卖货|出售)")),
    ("all_sold", re.compile(r"(?:已全部售完|全部售完|已售完|售完了|售完)")),
    ("sold", re.compile(r"(?:已售出|售出|卖出)")),
    ("buy", re.compile(r"求购")),
]


class LimitedRecognizer:
    """Parse only explicit demonstration templates, leaving uncertainty for review."""

    def __init__(self, store):
        self.store = store

    def recognize(self, messages, context):
        if (not isinstance(context, dict) or not isinstance(context.get("merchant_id"), str)
                or not context["merchant_id"].strip()):
            raise ValueError("演练识别需要已核验的商户身份")
        if not isinstance(messages, list) or not 1 <= len(messages) <= 20:
            raise ValueError("演练识别需要一至二十条明确文本消息")
        intents = []
        for message in messages:
            if (not isinstance(message, dict) or not isinstance(message.get("text"), str)
                    or not 1 <= len(message["text"].strip()) <= 4000 or message.get("media")):
                raise ValueError("有限演练仅识别明确文本，图片或缺失内容需要人工确认")
            intents.append(self._recognize_one(message["text"].strip(), context))
        return {"intents": intents, "source": "simulation_rules", "synthetic": True}

    def answer(self, messages, context):
        raise IntegrationUnavailable("本地有限演练未连接客服模型，答复需要人工处理")

    @staticmethod
    def _details(text):
        details = {"filters": {}, "references": []}
        remaining = text
        while remaining:
            separator = _SEPARATORS.match(remaining)
            if separator:
                remaining = remaining[separator.end():]
                continue
            for field, pattern in _TOKENS:
                match = pattern.match(remaining)
                if match is None:
                    continue
                if field == "reference":
                    details["references"].append(match[0].rstrip(".,;:!?）)]}>"))
                else:
                    target = details["filters"] if field in {"model", "capacity", "terabytes", "condition", "color", "price_min", "price_max"} else details
                    key = "capacity" if field == "terabytes" else field
                    if key in target:
                        raise ValueError("同一字段重复或冲突，需要人工确认")
                    if field == "model":
                        value = ("iPhone " if match[0].lower().startswith("iphone") else "") + match[1] + " Pro"
                    elif field in {"capacity", "terabytes"}:
                        value = match[1] + ("T" if field == "terabytes" else "G")
                    elif field in {"price_min", "price_max", "quoted_price"}:
                        value = float(match[1])
                    elif field == "quantity":
                        value = int(match[1])
                        if not 1 <= value <= 1000000:
                            raise ValueError("数量必须是明确的正整数")
                    else:
                        value = match[1] if field == "target_id" else match[0]
                    target[key] = value
                remaining = remaining[match.end():]
                break
            else:
                raise ValueError("消息不符合有限演练模板或包含未能确认的条件，需要人工确认")
        validate_filters(details["filters"])
        return details

    def _target(self, kind, details, context, *, changing_filters=False):
        candidates = [item for item in self.store.list(kind)
                      if item.get("merchant_id", item.get("buyer_id")) == context["merchant_id"]]
        if kind == "publication":
            candidates = [item for item in candidates if item.get("state") in {"linked", "partially_sold"}]
        else:
            candidates = [item for item in candidates if item.get("state") not in {"completed", "cancelled", "split", "merged"}]
        if details.get("target_id"):
            candidates = [item for item in candidates if item["id"] == details["target_id"]]
        if not changing_filters and details["filters"]:
            filters = normalize_filters(details["filters"])
            candidates = [item for item in candidates if all(normalize_filters(item.get("filters", {})).get(key) == value
                                                            for key, value in filters.items())]
        if details["references"]:
            candidates = [item for item in candidates if set(details["references"]).issubset(item.get("source_links", []))]
        if len(candidates) != 1:
            raise ValueError("当前商户的对应事项不存在或不唯一，需要明确事项编号")
        return candidates[0]["id"]

    def _recognize_one(self, text, context):
        for name, prefix in _PREFIXES:
            match = prefix.match(text)
            if match is not None:
                break
        else:
            raise ValueError("消息不符合有限演练模板，需要人工确认")
        details = self._details(text[match.end():])
        intent = {"intent": "sold" if name == "all_sold" else name}
        if name in {"buy", "revise", "sell"}:
            intent["filters"] = details["filters"]
        if "quantity" in details:
            intent["quantity"] = details["quantity"]
        if name == "sell":
            if len(details["references"]) != 1 or details.get("target_id"):
                raise ValueError("演练卖货需要一条明确的原文商品链接")
            if "quoted_price" in details:
                intent["quoted_price"] = details["quoted_price"]
            return intent
        if "quoted_price" in details or details["references"] and name not in {"sold", "all_sold"}:
            raise ValueError("当前模板不支持此报价或链接条件，需要人工确认")
        if name == "buy":
            if not details["filters"] or details.get("target_id"):
                raise ValueError("新求购需要明确条件，已有事项变更请使用修改求购模板")
            return intent
        if name == "cancel" and "quantity" in details:
            raise ValueError("部分取消不能由有限模板确定，需要人工确认")
        if name == "revise" and not details["filters"] and "quantity" not in details:
            raise ValueError("修改求购需要明确的新条件或数量")
        if name in {"partial", "sold"} and "quantity" not in details:
            raise ValueError("部分完成或部分售出需要明确数量")
        kind = "publication" if name in {"sold", "all_sold"} else "demand"
        intent[kind + "_id"] = self._target(kind, details, context, changing_filters=name == "revise")
        if name == "all_sold":
            intent["all_sold"] = True
        return intent
