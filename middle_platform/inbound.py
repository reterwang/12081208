"""Local synthetic product references and immutable message provenance."""
from __future__ import annotations

import re
from urllib.parse import quote, unquote, urlsplit


SANDBOX_PRODUCT_ORIGIN = "http://127.0.0.1:19460"
SCRM_HANDOFF_PROBE = "scrm.handoff.probe"
SCRM_ONBOARDING_PROBE = "scrm.onboarding.v1"
WECOM_RECOVERY_MODE = "recovery"


def is_wecom_recovery(event):
    return event.get("delivery_mode") == WECOM_RECOVERY_MODE


def _reference_identifier(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 200 or value in {".", ".."}
            or any(character.isspace() or ord(character) < 32 or 127 <= ord(character) <= 159
                   or character in "/?#,\\%" for character in value)):
        raise ValueError("invalid synthetic reference identity")
    return value


def sandbox_product_reference(scope, product_ids):
    scope = _reference_identifier(scope)
    if (not isinstance(product_ids, list) or not 1 <= len(product_ids) <= 100
            or any(not isinstance(identifier, str) for identifier in product_ids)
            or len(set(product_ids)) != len(product_ids)):
        raise ValueError("synthetic reference requires unique product identities")
    encoded = ",".join(quote(_reference_identifier(identifier), safe="") for identifier in product_ids)
    return SANDBOX_PRODUCT_ORIGIN + "/sandbox/goods/" + quote(scope, safe="") + "/" + encoded


def parse_sandbox_product_reference(reference, scope):
    if not isinstance(reference, str) or not 1 <= len(reference) <= 65536:
        raise ValueError("invalid synthetic product reference")
    parsed = urlsplit(reference)
    parts = parsed.path.split("/")
    if (parsed.scheme != "http" or parsed.netloc != "127.0.0.1:19460" or parsed.query or parsed.fragment
            or len(parts) != 5 or parts[:3] != ["", "sandbox", "goods"]):
        raise ValueError("reference is outside the synthetic product route")
    if unquote(parts[3], errors="strict") != scope:
        raise PermissionError("product reference belongs to another sandbox scope")
    product_ids = [unquote(identifier, errors="strict") for identifier in parts[4].split(",")]
    if sandbox_product_reference(scope, product_ids) != reference:
        raise ValueError("product reference is not canonical")
    return product_ids


SOURCE_LINK = re.compile(r"(?:https?://|(?:#小程序|weixin)://)[^\s<>\"'，。；！？（）]+", re.IGNORECASE)


def extract_source_links(text):
    if not isinstance(text, str):
        raise ValueError("source message text must be a string")
    return list(dict.fromkeys(match.rstrip(".,;:!?，。；：！？）)]}>") for match in
                             SOURCE_LINK.findall(text)))


def native_reply_text_matches(text, reply, original):
    if not all(isinstance(value, str) for value in (text, reply, original)):
        return False
    raw = text.replace("\r\n", "\n").strip()
    normalized_reply = reply.replace("\r\n", "\n").strip()
    return raw in (normalized_reply, f"[引用消息] {normalized_reply}") or bool(
        original.strip() and raw == f"引用：{original}\n{reply}".replace("\r\n", "\n").strip())


def source_message_evidence(messages):
    evidence = []
    for message in messages:
        identifier = message.get("message_id")
        text = message.get("text", "")
        if not isinstance(identifier, str) or not identifier or not isinstance(text, str):
            raise ValueError("source message identity and text are required")
        evidence.append({"message_id": identifier, "text": text, "source_links": extract_source_links(text)})
    return evidence


def select_source_references(intent, sources, *, allow_fallback, allow_no_link=False):
    links = intent.get("source_links", [])
    message_ids = intent.get("source_message_ids", [])
    for values, maximum in ((links, 65536), (message_ids, 200)):
        if (not isinstance(values, list) or len(values) > 100
                or any(not isinstance(value, str) or not 1 <= len(value) <= maximum for value in values)
                or len(set(values)) != len(values)):
            raise ValueError("invalid source reference mapping")
    all_links = list(dict.fromkeys(link for source in sources for link in source["source_links"]))
    if allow_fallback and len(all_links) == 1:
        links = links or all_links
        message_ids = message_ids or [source["message_id"] for source in sources]
    if allow_no_link and not links:
        message_ids = message_ids or [source["message_id"] for source in sources]
    if not links and not allow_no_link:
        raise ValueError("publication requires a source link")
    if not message_ids or not set(message_ids).issubset({source["message_id"] for source in sources}):
        raise ValueError("publication requires explicit original message identities")
    selected_links = {link for source in sources if source["message_id"] in message_ids for link in source["source_links"]}
    if not set(links).issubset(selected_links):
        raise ValueError("publication links must occur in the selected original messages")
    return list(links), list(message_ids)
