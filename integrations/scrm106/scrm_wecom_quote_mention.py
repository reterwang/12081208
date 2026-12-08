"""Sequential native quote and author mention with durable, per-step receipts."""

import hashlib
import http.client
import json
import sqlite3
from copy import deepcopy

from scrm_middle_platform import ChannelExecutionError, MiddlePlatformExecutor, _wecom_positive_int


OPERATION = "native_quote_then_mention"
MENTION_TEXT = "请查看上面的回复。"
COMMANDS = {"quote": 11068, "mention": 11069}


def initial_steps(mention_author=True, *, quote_enabled=True, retain_disabled=False):
    enabled = {"quote": quote_enabled, "mention": mention_author}
    return {name: {"command": command, "state": "not_sent", "proof_level": "none",
                   "reason": ("configured_disabled" if not enabled[name] else "not_attempted" if name == "quote"
                              else "quote_not_submitted" if quote_enabled else "mention_not_attempted")}
            for name, command in COMMANDS.items() if enabled[name] or retain_disabled}


def combined_result(steps):
    enabled = [step for step in steps.values()
               if not (step["state"] == "not_sent" and step["reason"] == "configured_disabled")]
    if not enabled:
        return "blocked", "configured_disabled", "none"
    incomplete = next((step for step in enabled if step["state"] != "submitted"), None)
    if incomplete is None:
        return "submitted", "", "submission"
    if any(step["state"] == "submitted" for step in enabled):
        return "partial", incomplete["reason"], "submission"
    return ("blocked" if incomplete["state"] in ("blocked", "not_sent") else "unknown"), incomplete["reason"], "none"


def _submitted(response, command, client):
    return (MiddlePlatformExecutor._wecom_submitted(response)
            and ("type" not in response or type(response["type"]) in (int, str)
                 and response["type"] in (command, str(command)))
            and ("client" not in response or _wecom_positive_int(response["client"], "client") == client))


def _json_kind(value):
    return {dict: "object", list: "array", str: "string", int: "number", float: "number",
            bool: "boolean", type(None): "null"}.get(type(value), "other")


def _response_diagnostic(response):
    diagnostic = {"response_kind": _json_kind(response)}
    try:
        canonical = json.dumps(response, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        diagnostic["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    except (TypeError, ValueError, RecursionError):
        pass
    if not isinstance(response, dict):
        return diagnostic
    data = response.get("data")
    diagnostic["data_kind"] = _json_kind(data)
    for prefix, layer in (("", response), ("data_", data)):
        if not isinstance(layer, dict):
            continue
        for field in (("code", "type", "client") if not prefix else ("code",)):
            value = layer.get(field)
            if ((type(value) is int and len(str(value)) <= 20)
                    or isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 20):
                diagnostic[prefix + field] = value
        diagnostic[prefix + "error"] = bool(layer.get("error"))
        diagnostic[prefix + "error_code"] = layer.get("error_code") not in (None, "", 0, "0")
        if "success" in layer:
            diagnostic[prefix + "success"] = layer["success"] is True
    return diagnostic


def _exception_diagnostic(exception):
    diagnostic = {"exception_type": type(exception).__name__[:80]}
    response = getattr(exception, "response_diagnostic", None)
    if isinstance(response, dict):
        for field, maximum in (("http_status", 599), ("response_bytes", 65537)):
            value = response.get(field)
            if type(value) is int and 0 <= value <= maximum:
                diagnostic[field] = value
        digest = response.get("sha256")
        if isinstance(digest, str) and len(digest) == 64 and all(char in "0123456789abcdef" for char in digest):
            diagnostic["sha256"] = digest
    return diagnostic


def quote_then_mention(command, client, *, conversation_id, message_id, sender_id, text, verify, save,
                       confirm_quote=None, mention_author=True, quote_enabled=True, mention_text=MENTION_TEXT,
                       retain_disabled=False):
    steps = initial_steps(mention_author, quote_enabled=quote_enabled, retain_disabled=retain_disabled)
    payloads = {"quote": {"conversation_id": conversation_id, "message_id": message_id, "text": text},
                "mention": {"conversation_id": conversation_id, "content": mention_text, "at_list": [sender_id]}}
    for name, step in steps.items():
        if step["reason"] == "configured_disabled":
            continue
        operation = COMMANDS[name]
        step.update(state="unknown", reason=f"native_{name}_submission_unknown")
        save(deepcopy(steps))
        try:
            response = command(client, operation, payloads[name], verify=verify)
            step["response_diagnostic"] = _response_diagnostic(response)
            if _submitted(response, operation, client):
                step.update(state="submitted", reason="", proof_level="submission")
        except ChannelExecutionError as exc:
            step.update(state="blocked", reason=exc.code)
            step["response_diagnostic"] = _exception_diagnostic(exc)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            if "response_diagnostic" not in step:
                step["response_diagnostic"] = _exception_diagnostic(exc)
            else:
                step["response_diagnostic"].update(_exception_diagnostic(exc))
        if name == "quote" and step["state"] == "unknown" and confirm_quote is not None:
            step["synchronous_result"] = {field: step[field] for field in ("state", "reason", "proof_level")}
            save(deepcopy(steps))
            try:
                echo = confirm_quote()
                if isinstance(echo, dict) and echo.get("status") == "confirmed":
                    step.update(state="submitted", reason="", proof_level="submission",
                                confirmation="local_outbound_echo", local_echo=echo)
            except (ChannelExecutionError, OSError, ValueError, sqlite3.Error, http.client.HTTPException) as exc:
                step["confirmation_diagnostic"] = _exception_diagnostic(exc)
        if name == "quote" and step["state"] == "submitted" and mention_author:
            steps["mention"]["reason"] = "mention_not_attempted"
        save(deepcopy(steps))
        if step["state"] != "submitted":
            break
    return steps
