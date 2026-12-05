"""Named loopback transport with independently permitted native quote purposes."""

import http.client
import json
import re
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

from .contracts import IntegrationUnavailable


PATH = "/v1/channel/wecom-group-native"
PURPOSE = "first_lookup_empty"
NEW_SELLER_PURPOSE = "new_seller"
TRANSPORT = "scrm_wecom_native"
ACTION_FIELDS = ("action_key", "route", "operation", "mention_member_ids", "quote", "text")


class ScrmWeComGroupChannel:
    def __init__(self, settings):
        self.settings = settings
        self.observed_capabilities = {}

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
        if purpose not in (PURPOSE, NEW_SELLER_PURPOSE) or (
                purpose == NEW_SELLER_PURPOSE and not self.settings.wecom_new_seller_native_enabled):
            self.observed_capabilities.pop(cache_key, None)
            return {"route": dict(route), "operations": [], "purposes": [], "transport": TRANSPORT,
                    "reason": "native_quote_purpose_not_supported"}
        try:
            status, proof = self._request({**route, "purpose": purpose, "operation": "native_quote"})
        except IntegrationUnavailable as error:
            proof = {"reason": str(error)}
        else:
            contract = proof.get("contract")
            if (status == 200 and proof.get("route") == route and proof.get("operations") == ["native_quote"]
                    and proof.get("purposes") == [purpose] and proof.get("transport") == TRANSPORT
                    and proof.get("receiver_visible") is False and isinstance(contract, dict)
                    and contract.keys() == {"source", "domain", "version"} and contract["domain"] in ("synthetic", "provider_verified")
                    and all(isinstance(contract[field], str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", contract[field])
                            for field in ("source", "version"))):
                proof = {field: proof[field] for field in ("route", "operations", "purposes", "transport", "contract", "receiver_visible")}
                self.observed_capabilities[cache_key] = proof
                return proof
            reason = proof.get("error")
            proof = {"reason": reason if isinstance(reason, str) and re.fullmatch(r"native_quote_[a-z_]{1,80}", reason)
                     else "native_quote_capability_unverified"}
        self.observed_capabilities.pop(cache_key, None)
        return {"route": dict(route), "operations": [], "purposes": [], "transport": TRANSPORT, **proof}

    @staticmethod
    def _wire(action):
        return {"purpose": action["purpose"], "action": {field: action[field] for field in ACTION_FIELDS},
                "decision": action["decision"], "contract": action["contract"]}

    def _receipt(self, action, result):
        receipt_id = result.get("receipt_id")
        if (result.get("request") != self._wire(action) or result.get("id") != action["action_key"]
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
                    "native_quote_contract_changed", "native_quote_provider_contract_unverified"} else "native_quote_not_submitted"}

    def submit(self, action):
        purpose = action.get("purpose")
        if (purpose not in (PURPOSE, NEW_SELLER_PURPOSE) or action.get("operation") != "native_quote"
                or action.get("mention_member_ids") != []
                or purpose == NEW_SELLER_PURPOSE and not self.settings.wecom_new_seller_native_enabled):
            return None
        status, result = self._request(self._wire(action), submit=True)
        return self._receipt(action, result) if status == 200 else None

    def receipt(self, action):
        status, result = self._request({**action["route"], "action_key": action["action_key"]})
        return self._receipt(action, result) if status == 200 else None
