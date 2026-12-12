"""Pair WeLing senders with Doris merchant UIDs through decrypted WeChat nicknames.

The authoritative Doris member table stores the joined WeChat nickname encrypted
as ``ENC:v1:<hex>`` (AES-128-CBC, zero IV, PKCS7 padding). The workbench decrypts
the column locally, compares each value with the native WeLing group directory
nickname by exact equality, and freezes the first successful ``sender -> uid``
pairing so later nickname changes do not break it. A human-maintained Feishu
table remains the read-only override layer; manual rows always win.
"""

from __future__ import annotations

import hashlib
import re
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

from .contracts import IntegrationUnavailable


ENCRYPTED_PREFIX = "ENC:v1:"
PAIRING_KIND = "supply_bridge_pairing"


def decrypt_wx_nickname(value, aes_key_hex):
    """Decrypt one ``ENC:v1:<hex>`` joined-WeChat nickname with AES-128-CBC."""
    if value is None:
        return None
    if (not isinstance(value, str) or not value.startswith(ENCRYPTED_PREFIX)
            or not re.fullmatch(r"[0-9a-fA-F]+", value[len(ENCRYPTED_PREFIX):])):
        raise ValueError("encrypted nickname has an unsupported envelope")
    key = bytes.fromhex(aes_key_hex)
    if len(key) != 16:
        raise ValueError("bridge AES key must decode to 16 bytes")
    cipher = AES.new(key, AES.MODE_CBC, iv=b"\x00" * 16)
    plain = unpad(cipher.decrypt(bytes.fromhex(value[len(ENCRYPTED_PREFIX):])), 16)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("decrypted nickname is not valid UTF-8") from error


def member_rows(rows):
    """Normalize Doris member rows into ``uid -> nickname`` candidates."""
    members = {}
    for row in rows:
        uid = row.get("uid")
        nickname = row.get("joined_wx_nickname")
        if uid is None or not nickname:
            continue
        members.setdefault(str(uid), nickname)
    return members


class SupplyBridge:
    """Nickname-based sender/UID pairing with frozen results and Feishu overrides."""

    def __init__(self, store, clock, *, aes_key_hex, member_reader, directory_reader,
                 feishu_reader=None, member_cache_seconds=3600, directory_cache_seconds=300):
        if not isinstance(aes_key_hex, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", aes_key_hex):
            raise ValueError("bridge AES key must be 32 hexadecimal characters")
        self.store = store
        self.clock = clock
        self.aes_key_hex = aes_key_hex
        self.member_reader = member_reader
        self.directory_reader = directory_reader
        self.feishu_reader = feishu_reader
        self.member_cache_seconds = member_cache_seconds
        self.directory_cache_seconds = directory_cache_seconds
        self._member_cache = None
        self._directory_cache = {}
        self._feishu_cache = None

    def _members(self):
        if self._member_cache and self._member_cache[0] > self.clock() - self.member_cache_seconds:
            return self._member_cache[1]
        rows = self.member_reader()
        if not isinstance(rows, list):
            raise IntegrationUnavailable("Doris member rows are unavailable")
        members = member_rows(rows)
        for uid, nickname in members.items():
            try:
                members[uid] = decrypt_wx_nickname(nickname, self.aes_key_hex)
            except ValueError:
                continue
        self._member_cache = (self.clock(), members)
        return members

    def refresh_members(self):
        """Drop the cached member snapshot and re-pull the Doris member table."""
        self._member_cache = None
        return self._members()

    def _directory(self, group_id):
        cached = self._directory_cache.get(group_id)
        if cached and cached[0] > self.clock() - self.directory_cache_seconds:
            return cached[1]
        directory = self.directory_reader(group_id)
        if not isinstance(directory, dict):
            raise IntegrationUnavailable("native group directory is unavailable")
        self._directory_cache[group_id] = (self.clock(), directory)
        return directory

    def _feishu_rows(self):
        if self.feishu_reader is None:
            return []
        if self._feishu_cache and self._feishu_cache[0] > self.clock() - self.directory_cache_seconds:
            return self._feishu_cache[1]
        rows = self.feishu_reader()
        if not isinstance(rows, list):
            raise IntegrationUnavailable("Feishu bridge table is unavailable")
        self._feishu_cache = (self.clock(), rows)
        return rows

    @staticmethod
    def _feishu_mapping(rows):
        mapping = {}
        for row in rows:
            sender = row.get("weling_user_id")
            uid = row.get("doris_uid")
            if not sender or not uid or row.get("status") not in (None, "active"):
                continue
            mapping[str(sender)] = str(uid)
        return mapping

    def _frozen(self, sender_id):
        row = self.store.get(PAIRING_KIND, sender_id)
        return row or {}

    def _freeze(self, sender_id, uid, *, source, nickname="", group_id=""):
        previous = self._frozen(sender_id)
        if previous.get("doris_uid") == uid and previous.get("source") == source:
            return previous
        row = self.store.put(PAIRING_KIND, sender_id, {
            "sender_id": sender_id, "doris_uid": uid, "source": source,
            "wechat_nickname": nickname, "group_id": group_id, "paired_at": self.clock(),
        }, expected_version=previous.get("_version", 0))
        self.store.audit("supply-bridge:" + sender_id, "supply_bridge_paired", group_id, sender_id, source,
                         {"doris_uid": uid, "nickname": nickname})
        return row

    def _auto_pair(self, sender_id, group_id):
        """Exact-nickname pairing; ambiguous, fuzzy or missing names never auto-pair."""
        directory = self._directory(group_id)
        nickname = directory.get(sender_id)
        if not nickname:
            return None
        members = self._members()
        candidates = [uid for uid, candidate in members.items() if candidate == nickname]
        if len(candidates) != 1:
            return None
        return self._freeze(sender_id, candidates[0], source="auto", nickname=nickname, group_id=group_id)

    def resolve(self, sender_id, group_id):
        """Return the authoritative Doris UID for a sender, or None when unpaired."""
        feishu = self._feishu_mapping(self._feishu_rows())
        if sender_id in feishu:
            return self._freeze(sender_id, feishu[sender_id], source="feishu", group_id=group_id)
        frozen = self._frozen(sender_id)
        if frozen.get("doris_uid"):
            return frozen
        try:
            return self._auto_pair(sender_id, group_id)
        except (IntegrationUnavailable, OSError, ValueError, TypeError):
            return None

    def repair(self, group_id, *, limit=None):
        """Daily re-run: re-pull the member table and pair new unpaired senders."""
        members = self.refresh_members()
        directory = self._directory(group_id)
        by_nickname = {}
        for uid, nickname in members.items():
            by_nickname.setdefault(nickname, []).append(uid)
        paired = []
        for sender_id, nickname in directory.items():
            if limit is not None and len(paired) >= limit:
                break
            if self._frozen(sender_id).get("doris_uid"):
                continue
            candidates = by_nickname.get(nickname, [])
            if len(candidates) != 1:
                continue
            paired.append(self._freeze(sender_id, candidates[0], source="auto",
                                       nickname=nickname, group_id=group_id))
        return {"members": len(members), "paired": len(paired)}
