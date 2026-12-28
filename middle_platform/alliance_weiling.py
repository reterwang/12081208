"""Bind alliance replies to the current manager registration and native WeCom account."""

from .contracts import IntegrationUnavailable
from .wecom_group_outbound import WeComExecChannel, WeComGroupOutbound


def _receipt(response, client, command, route):
    """Classify synchronous evidence only. Never persist vendor text, IDs or exception details."""
    if not isinstance(response, dict):
        return "unknown", "response_invalid"
    data = response.get("data")
    layers = (response, data) if isinstance(data, dict) else (response,)
    expected = {"client": client, "type": command, "conversation_id": route["group_id"],
                "group_id": route["group_id"], "account_id": route["account_id"], "binding_id": route["binding_id"]}
    for layer in layers:
        for field, value in expected.items():
            if field in layer and str(layer[field]) != str(value):
                return "unknown", field + "_mismatch"
    if WeComExecChannel._submitted(response, client, command):
        return "submitted", ""
    for layer in layers:
        if layer.get("success") is False:
            return "failed", "rejected"
        if layer.get("error_code") not in (None, "", 0, "0"):
            return "failed", "error_code"
        if layer.get("error"):
            return "unknown", "error_reported"
    if response.get("code") is None:
        return "unknown", "code_missing"
    if response["code"] not in (200, "200"):
        return "unknown", "code_unverified"
    if isinstance(data, str):
        return "unknown", "data_empty" if not data.strip() else "data_string"
    if data is not None and not isinstance(data, dict):
        return "unknown", "data_invalid"
    return "unknown", "result_unverified"


def alliance_outbound(service, options, *, directory, purpose="demand_reply"):
    if purpose not in ("demand_reply", "sale_announcement"):
        raise ValueError("unknown alliance action")
    endpoint = options["endpoint"]
    if endpoint.lower() != "http://127.0.0.1:8060/api/client/execcommand":
        raise ValueError("alliance replies require the local Weiling endpoint")
    timeout = options.get("timeout", 5)

    def client_for(route):
        if (route["scope"] != service.store.scope or not service.group_whitelist.managed
                or service.settings.send_enabled is not True
                or not service.group_whitelist.permit(route, sending=True, purpose=purpose)):
            raise IntegrationUnavailable("group outbound disabled")
        registration = directory.read_registry(options["registry_db"], route["binding_id"], timeout)
        if (registration["state"] != "active" or registration["weling_user_id"] != route["account_id"]
                or registration["binding_id"] != route["binding_id"] or registration["endpoint"] != endpoint):
            raise IntegrationUnavailable("Weiling binding changed")
        client = int(registration["client_id"])
        profile = directory.post_command(endpoint, {"type": 11035, "getData": True, "data": {},
                                                    "client": client}, timeout)
        if (client <= 0 or not WeComExecChannel._identity_submitted(profile, client, 11035)
                or str((profile.get("data") or {}).get("user_id")) != route["account_id"]):
            raise IntegrationUnavailable("Weiling account changed")
        return client

    def read_roster(route):
        client = client_for(route)
        reader = directory.WeComMembers({**options, "route": route, "client_id": client})
        members = reader._members(route)
        if client_for(route) != client:
            raise IntegrationUnavailable("Weiling client changed during group read")
        return {"route": route, "members": members}

    def roster(route):
        if purpose == "demand_reply" and hasattr(type(service.group_whitelist), "catalog_context"):
            with service.group_whitelist.catalog_context(fresh=True):
                return read_roster(route)
        return read_roster(route)

    def merchant_for(route, sender):
        member = service.backend.resolve_member(sender, route["group_id"])
        return member.get("merchant_id") if member.get("approved") is True else None

    def transport(client, command, data):
        return directory.post_command(endpoint, {"client": client, "type": command, "data": data}, timeout)

    channel = WeComExecChannel(transport=transport, client_for=client_for, roster_reader=roster,
                               merchant_for=merchant_for, receipt_check=_receipt,
                               mention_text="请查看引用您消息的那条回复。")
    return WeComGroupOutbound(service.store, service.clock, channel, service.wecom_source_current)
