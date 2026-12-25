"""Local model identities learned from verified company lookups, separate from the supplied catalog."""

from __future__ import annotations

import sqlite3
import re
from contextlib import closing
from threading import Lock

from .alliance_specs import model_identity, normalized_choice
from .phone_catalog import PhoneCatalog, model_aliases, normalize_name
from .pricing_text import matched_candidate
from .tablet_specs import tablet_scope


IDENTITY_FIELDS = ("category", "brand_id", "brand", "model_id", "model")
COMPANY = "company_parsePricingText"


def _aliases(device):
    aliases = model_aliases(device)
    return aliases | {alias[:-1] for alias in aliases if alias.endswith("版")}


def covers_model(device, brand, query, category):
    if category and device["category"] != category:
        return False
    if brand and normalized_choice("brand", brand) != normalized_choice("brand", device["brand"]):
        return False
    if normalize_name(query) in _aliases(device):
        return True
    if device["category"] != "phone" or not brand:
        return False
    identity = model_identity(brand, query)
    return identity is not None and identity == model_identity(device["brand"], device["model"])


def confirmed_device(candidates, query, brand=""):
    """Validate the provider's identity against this tool query, not the whole conversation."""
    if len(candidates) != 1:
        return None
    candidate = candidates[0]
    if not all(candidate.get(field) for field in IDENTITY_FIELDS):
        return None
    if brand and normalized_choice("brand", brand) != normalized_choice("brand", candidate["brand"]):
        return None
    scope = tablet_scope(query)
    if candidate["category"] == "tablet":
        return matched_candidate(query, candidates, tablet=scope)[1]
    if candidate["category"] != "phone" or scope is not None or (not brand and normalize_name(query).isdecimal()):
        return None
    if covers_model(candidate, brand, query, "phone"):
        return candidate
    return matched_candidate(query, candidates, brand=brand)[1]


def _key(record):
    return record.get("category", "phone"), normalize_name(record["brand"]), normalize_name(record["model"])


class AgentCatalog:
    def __init__(self, base, sessions):
        self.sessions = sessions
        self.base = base
        self.lock = Lock()
        self.known = {_key(record): record["model_id"] for record in base.records} if base else {}
        with closing(sessions.connect()) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS company_models (category TEXT NOT NULL, brand_id TEXT NOT NULL, "
                "brand TEXT NOT NULL, model_id TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(category, model_id))")
            self._load(connection)

    def _load(self, connection):
        rows = connection.execute("SELECT category,brand_id,brand,model_id,model FROM company_models ORDER BY rowid")
        identities = (dict(zip(IDENTITY_FIELDS, row)) for row in rows)
        learned = {_key(item): item for item in identities}
        self.added = {key: item["model_id"] for key, item in learned.items()
                      if self.known.get(key) != item["model_id"]}
        if not self.added:
            self.current = self.base
            return
        records = [item for item in self.base.records if _key(item) not in self.added] if self.base else []
        records.extend({**learned[key], "series": "", "series_id": "", "attributes": {}, "provider": COMPANY}
                       for key in self.added)
        self.current = PhoneCatalog({"records": records}, "agent-supplemented")

    def supplement(self, device):
        key = _key(device)
        with self.lock:
            if self.added.get(key, self.known.get(key)) == device["model_id"]:
                return "existing"
            try:
                with closing(self.sessions.connect()) as connection:
                    with connection:
                        connection.execute(
                            "INSERT OR REPLACE INTO company_models(category,brand_id,brand,model_id,model) "
                            "VALUES(?,?,?,?,?)", tuple(device[field] for field in IDENTITY_FIELDS))
                    self._load(connection)
            except sqlite3.Error:
                return "write_failed"
            return "added"

    def hints(self, text: str, limit: int = 24) -> list[dict]:
        if not self.current or not isinstance(text, str):
            return []
        normalized = normalize_name(text)
        terms = set(re.findall(r"[a-z]+\d+[a-z0-9+]*|\d+[a-z]+[a-z0-9+]*|\d{2,}", normalized))
        matches = []
        for record in self.current.records:
            aliases = _aliases(record)
            score = max((len(alias) for alias in aliases if alias and alias in normalized), default=0)
            score = max(score, max((len(term) for term in terms if term in aliases), default=0))
            if score:
                matches.append((score, record))
        matches.sort(key=lambda item: (-item[0], item[1].get("category", "phone"),
                                      item[1].get("brand", ""), item[1].get("model", "")))
        return [{field: record.get(field) or ("phone" if field == "category" else "")
                 for field in IDENTITY_FIELDS} for _, record in matches[:limit]]
