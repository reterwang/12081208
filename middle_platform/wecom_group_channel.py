"""Named loopback transport with independently permitted native quote purposes."""

import http.client
import json
import re
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

from .contracts import IntegrationUnavailable
from .workbench_group_send import (identifier, normalize_target_mapping, stable_target_source, target_digest,
                                   target_technical_evidence)


PATH = "/v1/channel/wecom-group-native"
PURPOSE = "first_lookup_empty"
NEW_SELLER_PURPOSE = "new_seller"
MATCHED_PURPOSE = "first_lookup_matched"
ARRIVAL_PURPOSE = "same_day_arrival"
CORRECTION_PURPOSE = "posting_publication_correction"
TRANSPORT = "scrm_wecom_native"
ACTION_FIELDS = ("action_key", "route", "operation", "mention_member_ids", "quote", "text")


class ScrmWeComGroupChannel:
    def __init__(self, settings, *, target_reader=None, backend=None, clock=time.time):
        self.settings = settings
        self.target_reader, self.backend, self.clock = target_reader, backend, clock
        self.observed_capabilities = {}

    def _technical(self, route):
        if self.target_reader is None:
            raise IntegrationUnavailable("native_matched_target_reader_missing")
        try:
            return target_technical_evidence(self.target_reader(dict(route)), route, self.clock())
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError):
            raise IntegrationUnavailable("native_matched_target_unverified") from None

    def _mappings(self, route, members):
        try:
            mappings = [normalize_target_mapping(self.backend.resolve_member(member, route["group_id"]), route,
                member, getattr(self.backend, "data_source", None), self.clock()) for member in members]
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError, AttributeError):
            raise IntegrationUnavailable("native_matched_mapping_unverified") from None
        known = [mapping["merchant_id"] for mapping in mappings if mapping["merchant_id"]]
        if len(known) != len(set(known)):
            raise IntegrationUnavailable("native_matched_mapping_ambiguous")
        return sorted(({**mapping, "source": stable_target_source(mapping["source"])} for mapping in mappings),
                      key=lambda mapping: mapping["member_id"])

    def target(self, route, merchant, sender, epoch):
        technical = self._technical(route)
        mappings = self._mappings(route, technical["members"])
        current = self._technical(route)
        if current["stable"] != technical["stable"] or self._mappings(route, current["members"]) != mappings:
            raise IntegrationUnavailable("native_matched_target_changed")
        targets = [mapping for mapping in mappings if mapping["merchant_id"] == merchant]
        if (not isinstance(epoch, dict) or not epoch.get("id") or len(targets) != 1
                or targets[0]["member_id"] != sender or targets[0]["approved"] is not True
                or current["permissions"].get(sender, {}).get("mentionable") is not True):
            raise IntegrationUnavailable("native_matched_target_unverified")
        membership = current["members"][sender]["membership_id"]
        return {"merchant_id": merchant, "member_id": sender, "membership_id": membership,
            "target_epoch": epoch["id"], "target_revision": target_digest({"route": route, "epoch": epoch,
                "technical": current["stable"], "mappings": mappings, "merchant_id": merchant,
                "member_id": sender, "membership_id": membership}),
            "target_proof": {**current["stable"], "identity_source": targets[0]["source"]}}

    def member_target(self, route, sender, epoch):
        try:
            technical = self._technical(route)
            current = self._technical(route)
        except IntegrationUnavailable as problem:
            reason = ("native_correction_target_reader_missing" if str(problem) == "native_matched_target_reader_missing"
                      else "native_correction_target_unverified")
            raise IntegrationUnavailable(reason) from None
        if current["stable"] != technical["stable"]:
            raise IntegrationUnavailable("native_correction_target_changed")
        if (not isinstance(epoch, dict) or not identifier(epoch.get("id")) or not identifier(sender)
                or sender not in current["members"]
                or current["permissions"].get(sender, {}).get("mentionable") is not True):
            raise IntegrationUnavailable("native_correction_target_unverified")
        membership = current["members"][sender]["membership_id"]
        return {"member_id": sender, "membership_id": membership, "target_epoch": epoch["id"],
            "target_revision": target_digest({"route": route, "epoch": epoch, "technical": current["stable"],
                "member_id": sender, "membership_id": membership}), "target_proof": current["stable"]}

    def configuration(self):
        settings = self.settings
        if not settings.wecom_group_native_enabled:
            raise IntegrationUnavailable("native_quote_disabled")
        origin = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/?", settings.wecom_group_native_url)
        path = Path(settings.wecom_group_native_key_file)
        if not origin or not 1 <= int(origin[1]) <= 65535 or not path.is_absolute() or settings.sandbox_enabled:
            raise IntegrationUnavailable("native_quote_configuration_incomplete")
        try:
            with path.open("rb") as stream:
                raw = stream.read(513)
            token = raw.decode("ascii").strip()
            if len(raw) > 512 or not re.fullmatch(r"[!-~]{32,256}", token):
                raise ValueError
            for field in settings.__dataclass_fields__:
                configured = getattr(settings, field)
                if not field.endswith("_key_file") or field == "wecom_group_native_key_file" or not configured:
                    continue
                other = Path(configured)
                if path.resolve() == other.resolve():
                    raise ValueError
                if other.is_file():
                    with other.open("rb") as stream:
                        if stream.read(513).strip() == token.encode("ascii"):
                            raise ValueError
        except (OSError, ValueError, UnicodeError):
            raise IntegrationUnavailable("native_quote_key_unavailable") from None
        return int(origin[1]), token, settings.request_timeout_seconds

    def _request(self, body, *, submit=False):
        port, token, timeout = self.configuration()
        try:
            headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)) as connection:
                if submit:
                    connection.request("POST", PATH, json.dumps(body, ensure_ascii=False, allow_nan=False).encode(),
                                       {**headers, "Content-Type": "application/json"})
                else:
                    connection.request("GET", PATH + "?" + urlencode(body), headers=headers)
                with connection.getresponse() as response:
                    raw, status = response.read(65537), response.status
            if len(raw) > 65536:
                raise ValueError
            result = json.loads(raw)
            if not isinstance(result, dict) or token in json.dumps(result, allow_nan=False):
                raise ValueError
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            raise IntegrationUnavailable("native_quote_transport_outcome_unknown" if submit else "native_quote_transport_unavailable") from None
        return status, result

    def capabilities(self, route, purpose=PURPOSE):
        cache_key = json.dumps([route, purpose], sort_keys=True)
        operation = "native_mention_and_quote" if purpose in (MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE) else "native_quote"
        if purpose not in (PURPOSE, NEW_SELLER_PURPOSE, MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE) or (
                purpose == NEW_SELLER_PURPOSE and not self.settings.wecom_new_seller_native_enabled) or (
                purpose == MATCHED_PURPOSE and not self.settings.wecom_matched_native_enabled) or (
                purpose == ARRIVAL_PURPOSE and not self.settings.wecom_arrival_native_enabled) or (
                purpose == CORRECTION_PURPOSE and not self.settings.wecom_correction_native_enabled):
            self.observed_capabilities.pop(cache_key, None)
            return {"route": dict(route), "operations": [], "purposes": [], "transport": TRANSPORT,
                    "reason": "native_quote_purpose_not_supported"}
        try:
            status, proof = self._request({**route, "purpose": purpose, "operation": operation})
        except IntegrationUnavailable as error:
            proof = {"reason": str(error)}
        else:
            contract = proof.get("contract")
            if (status == 200 and proof.get("route") == route and proof.get("operations") == [operation]
                    and proof.get("purposes") == [purpose] and proof.get("transport") == TRANSPORT
                    and proof.get("receiver_visible") is False and isinstance(contract, dict)
                    and contract.keys() == {"source", "domain", "version"} and contract["domain"] in ("synthetic", "provider_verified")
                    and all(isinstance(contract[field], str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", contract[field])
                            for field in ("source", "version"))):
                proof = {field: proof[field] for field in ("route", "operations", "purposes", "transport", "contract", "receiver_visible")}
                self.observed_capabilities[cache_key] = proof
                return proof
            reason = proof.get("error")
            proof = {"reason": reason if isinstance(reason, str) and re.fullmatch(r"native_(?:quote|matched|arrival|correction)_[a-z_]{1,80}", reason)
                     else "native_quote_capability_unverified"}
        self.observed_capabilities.pop(cache_key, None)
        return {"route": dict(route), "operations": [], "purposes": [], "transport": TRANSPORT, **proof}

    @staticmethod
    def _wire(action):
        return {"purpose": action["purpose"], "action": {field: action[field] for field in ACTION_FIELDS},
                "decision": action["decision"], "contract": action["contract"]}

    def _receipt(self, action, result):
        receipt_id = result.get("receipt_id")
        if (json.dumps(result.get("request"), sort_keys=True, separators=(",", ":")) != json.dumps(self._wire(action), sort_keys=True, separators=(",", ":"))
                or result.get("id") != action["action_key"]
                or result.get("action_key") != action["action_key"] or result.get("receiver_visible") is not False
                or result.get("transport") != TRANSPORT or result.get("contract") != action["contract"]
                or result.get("status") not in ("submitted", "failed", "unknown", "not_sent")
                or result["status"] in ("submitted", "failed") and (not isinstance(receipt_id, str)
                    or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", receipt_id))):
            return None
        return {"action": action, "status": result["status"], "receipt_id": receipt_id,
                "transport": TRANSPORT, "contract": result["contract"], "receiver_visible": False,
                "reason": result.get("reason") if result.get("reason") in {
                    "native_quote_delivery_unverified", "native_quote_provider_rejected", "native_quote_submission_uncertain",
                    "native_quote_provider_receipt_unverified", "native_quote_provider_outcome_unknown",
                    "native_quote_contract_changed", "native_quote_provider_contract_unverified",
                    "native_quote_reply_handoff_pending", "native_quote_source_unverified", "native_quote_identity_changed",
                    "native_quote_purpose_not_supported", "native_matched_target_reader_missing",
                    "native_matched_target_unverified", "native_matched_target_changed",
                    "native_matched_purchase_source_unverified", "native_arrival_target_reader_missing",
                    "native_arrival_target_unverified", "native_arrival_target_changed",
                    "native_arrival_purchase_source_unverified", "native_arrival_trigger_source_unverified",
                    "native_correction_target_reader_missing", "native_correction_target_unverified",
                    "native_correction_target_changed"} else "native_quote_not_submitted"}

    def submit(self, action):
        purpose = action.get("purpose")
        matched = purpose in (MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE)
        target = action.get("decision", {}).get("target", {})
        if (purpose not in (PURPOSE, NEW_SELLER_PURPOSE, MATCHED_PURPOSE, ARRIVAL_PURPOSE, CORRECTION_PURPOSE)
                or action.get("operation") != ("native_mention_and_quote" if matched else "native_quote")
                or action.get("mention_member_ids") != ([target.get("member_id")] if matched else [])
                or purpose == NEW_SELLER_PURPOSE and not self.settings.wecom_new_seller_native_enabled
                or purpose == MATCHED_PURPOSE and not self.settings.wecom_matched_native_enabled
                or purpose == ARRIVAL_PURPOSE and not self.settings.wecom_arrival_native_enabled
                or purpose == CORRECTION_PURPOSE and not self.settings.wecom_correction_native_enabled):
            return None
        status, result = self._request(self._wire(action), submit=True)
        return self._receipt(action, result) if status == 200 else None

    def receipt(self, action):
        status, result = self._request({**action["route"], "action_key": action["action_key"]})
        return self._receipt(action, result) if status == 200 else None
