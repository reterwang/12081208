"""Check whether a confirmed product post includes a verified product link."""

import re
from urllib.parse import urlsplit

from .inbound import extract_source_links


ROUTE_FIELDS = ("scope", "account_id", "binding_id", "group_id")
MINI_PROGRAM_LINK = re.compile(r"(?:#小程序|weixin)://[^\s<>\"'，。；！？（）]+", re.IGNORECASE)
UNPARSED_REFERENCE = re.compile(
    r"https?\s*[:：/／]|(?:[a-z][a-z0-9+.-]*|小程序)\s*[:：]\s*[/／]{2}"
    r"|#\s*小程序|[\[【]\s*(?:微信小程序|小程序|卡片|链接)\s*[\]】]"
    r"|小程序\s*(?:卡片|码)|(?:[a-z0-9-]+[.．])+[a-z]{2,}\b",
    re.IGNORECASE,
)
UNVERIFIED = ("review", "publication_link_unverified")
MISSING = ("violation", "publication_link_missing")


def _link_candidates(text):
    links = []
    for link in extract_source_links(text):
        try:
            hostname = urlsplit(link).hostname
        except ValueError:
            continue
        if hostname:
            links.append(link)
    for match in MINI_PROGRAM_LINK.finditer(text):
        link = match.group().rstrip(".,;:!?，。；：！？）)]}>")
        if link.partition("://")[2]:
            links.append(link)
    return sorted(dict.fromkeys(links), key=text.index)


class PostingPublication:
    def __init__(self, reader=None):
        self.reader = reader

    def check(self, event, text):
        if not isinstance(event, dict) or not isinstance(text, str) or not text.strip():
            return UNVERIFIED
        content = event.get("content", {})
        route = {field: event.get(field) for field in ROUTE_FIELDS}
        event_id = event.get("event_id")
        if (not isinstance(content, dict) or content.get("media")
                or not all(isinstance(value, str) and value.strip() for value in (*route.values(), event_id))):
            return UNVERIFIED
        links = _link_candidates(text)
        remainder = text
        for link in sorted(links, key=len, reverse=True):
            remainder = remainder.replace(link, " ")
        unparsed = UNPARSED_REFERENCE.search(remainder) is not None
        if not links:
            return UNVERIFIED if unparsed else MISSING
        if self.reader is None:
            return UNVERIFIED
        try:
            proof = self.reader(dict(route), event_id, list(links))
        except Exception:
            return UNVERIFIED
        if (not isinstance(proof, dict) or proof.get("route") != route or proof.get("event_id") != event_id
                or proof.get("links") != links):
            return UNVERIFIED
        status = proof.get("status")
        if status == "verified_product_link":
            return "allowed", "publication"
        return MISSING if status == "no_product_link" and not unparsed else UNVERIFIED
