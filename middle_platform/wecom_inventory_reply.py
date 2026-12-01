"""Compose a WeCom reply from findings the workbench has already verified."""
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal


DEFAULT_REPLY_TEMPLATES = {
    "matched": "{group_result}{other_result}。",
    "empty": "{group_result}{other_result}。可按同一条件稍后再查。",
}
_GROUP_RESULT = "{group_result}"
_OTHER_RESULT = "{other_result}"
_LINK_OR_PROMISE = re.compile(
    r"[\\/@]|[a-z0-9-]+[.．][a-z0-9-]+|https?\s*[:：]|可(?:直接)?下单|保证(?:有货|可售)|包(?:有货|到货)|真实可售",
    re.IGNORECASE,
)
_FIXED_UNKNOWN = "暂未能核实"


@dataclass(frozen=True)
class InventoryFinding:
    """An authorized, deduplicated finding; empty requires a complete query."""

    state: Literal["matched", "empty", "unknown"]
    verified_quantity: int | None = None


def _message_coordinate(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and all(
        character.isprintable() and not character.isspace() for character in value)


def resolve_purchase_quote(store, demand, *, synthetic):
    """Use the original accepted event, never a later message or an ambiguous batch."""
    sources = demand.get("source_batch_ids", [])
    if (not sources or demand.get("source") != "buyer_request"
            or demand.get("parent_demand_id") or demand.get("merged_from")):
        return None
    batch = store.get("batch", sources[0])
    if (not batch or batch.get("state") != "processed" or batch.get("merchant_id") != demand["merchant_id"]
            or batch.get("group_id") != demand.get("group_id") or batch.get("conversation_id") != demand.get("conversation_id")
            or len(batch.get("events", [])) != 1):
        return None
    event = batch["events"][0]
    event_id = event.get("event_id")
    sender, group = event.get("sender_id"), event.get("group_id")
    if (not all(map(_message_coordinate, (event_id, sender, group)))
            or event.get("type") != "wechat.message" or event.get("direction") != "in"
            or event.get("scope") != store.scope or event.get("conversation_id") != group
            or sender != batch.get("sender_id") or group != batch.get("group_id")):
        return None
    message_id = event.get("message_id", event_id if synthetic else None)
    if not _message_coordinate(message_id):
        return None
    if not synthetic:
        binding, account = event.get("binding_id"), event.get("account_id")
        if not all(map(_message_coordinate, (binding, account))) or account == sender:
            return None
        identity = json.dumps([binding, account, group, message_id], separators=(",", ":"))
        if event_id != "scrm:wecom:" + hashlib.sha256(identity.encode()).hexdigest():
            return None
    record = store.event_record(event_id)
    if (not record or record["payload"] != event or record["result"].get("accepted") is not True
            or record["result"].get("batch_id") != batch["id"] or record["result"].get("event_id") != event_id):
        return None
    return {"message_id": message_id, "event_id": event_id, "sender_id": sender, "conversation_id": group}


def group_inventory_finding(check):
    """Extract only the current group's validated, deduplicated stock."""
    count, total = check.get("group_count"), check.get("count")
    quantity, reliable = check.get("group_quantity"), check.get("quantity_reliable")
    if (type(count) is not int or type(total) is not int or not 0 <= count <= total or type(reliable) is not bool
            or reliable and (type(quantity) is not int or quantity < count or count == 0 and quantity != 0)
            or not reliable and quantity is not None):
        return InventoryFinding("unknown")
    if count == 0:
        return InventoryFinding("empty")
    return InventoryFinding("matched", quantity)


def _describe(finding: InventoryFinding, stock_label: str) -> str:
    if finding.state == "unknown":
        return _FIXED_UNKNOWN
    if finding.state == "empty" and finding.verified_quantity is None:
        return f"已核实，未找到符合条件的{stock_label}"
    if finding.state != "matched":
        raise ValueError("invalid inventory finding")
    quantity = finding.verified_quantity
    if quantity is None:
        return f"有符合条件的{stock_label}，台数未核实"
    if type(quantity) is not int or quantity <= 0:
        return _FIXED_UNKNOWN
    return f"有符合条件的{stock_label}，已核实 {quantity} 台"


def validate_reply_templates(templates: dict) -> dict:
    if not isinstance(templates, dict) or set(templates) != set(DEFAULT_REPLY_TEMPLATES):
        raise ValueError("both WeCom reply templates are required")
    validated = {}
    for branch, template in templates.items():
        if not isinstance(template, str) or not 1 <= len(template.strip()) <= 500:
            raise ValueError("WeCom reply templates must be between 1 and 500 characters")
        if (template.count(_GROUP_RESULT) != 1 or template.count(_OTHER_RESULT) != 1
                or template.index(_GROUP_RESULT) > template.index(_OTHER_RESULT)):
            raise ValueError("WeCom reply templates must retain each verified result in order")
        literal = unicodedata.normalize("NFKC", template.replace(_GROUP_RESULT, "").replace(_OTHER_RESULT, ""))
        if (any(character in "{}" or (not character.isprintable() and character != "\n")
                for character in literal) or re.search(r"[0-9]|[一二两三四五六七八九十百千万]+\s*[台部件个套]", literal)
                or _LINK_OR_PROMISE.search(literal)):
            raise ValueError("WeCom reply templates cannot add unverified numbers, links or sale promises")
        validated[branch] = template.strip()
    return validated


def render_wecom_inventory_reply(
    *, data_domain: Literal["formal", "sample"], current_group: InventoryFinding,
    other_viewable: InventoryFinding | None = None, templates: dict | None = None,
) -> str:
    """Build a text-only preview; omit other stock when group disclosure is not approved."""
    if data_domain == "formal":
        prefix, stock_label, other_label = "", "在架货源", "其他可查货源"
    elif data_domain == "sample":
        prefix = "【样本库存｜仅供演练，不代表真实可售库存，不可下单】"
        stock_label, other_label = "库存样本", "其他可查样本"
    else:
        raise ValueError("an explicit inventory data domain is required")
    current = _describe(current_group, stock_label)
    other = _describe(other_viewable, stock_label) if other_viewable is not None else None
    current_text = f"本群：{current}"
    other_text = f"；{other_label}：{other}" if other is not None else ""
    if templates is None or _FIXED_UNKNOWN in (current, other):
        return prefix + current_text + other_text + "。"
    branch = "matched" if any(finding and finding.state == "matched" for finding in (current_group, other_viewable)) else "empty"
    template = validate_reply_templates(templates)[branch]
    return prefix + template.replace(_GROUP_RESULT, current_text).replace(_OTHER_RESULT, other_text)
