"""Sequential native quote and author mention with durable, per-step receipts."""

import http.client
from copy import deepcopy

from scrm_middle_platform import ChannelExecutionError, MiddlePlatformExecutor, _wecom_positive_int


OPERATION = "native_quote_then_mention"
MENTION_TEXT = "请查看上面的回复。"
COMMANDS = {"quote": 11068, "mention": 11069}


def initial_steps():
    return {name: {"command": command, "state": "not_sent", "proof_level": "none",
                   "reason": "not_attempted" if name == "quote" else "quote_not_submitted"}
            for name, command in COMMANDS.items()}


def combined_result(steps):
    quote, mention = steps["quote"], steps["mention"]
    if quote["state"] == "submitted":
        if mention["state"] == "submitted":
            return "submitted", "", "submission"
        return "partial", mention["reason"], "submission"
    return ("blocked" if quote["state"] in ("blocked", "not_sent") else "unknown"), quote["reason"], "none"


def _submitted(response, command, client):
    return (MiddlePlatformExecutor._wecom_submitted(response)
            and ("type" not in response or type(response["type"]) in (int, str)
                 and response["type"] in (command, str(command)))
            and ("client" not in response or _wecom_positive_int(response["client"], "client") == client))


def quote_then_mention(command, client, *, conversation_id, message_id, sender_id, text, verify, save):
    steps = initial_steps()
    payloads = {"quote": {"conversation_id": conversation_id, "message_id": message_id, "text": text},
                "mention": {"conversation_id": conversation_id, "content": MENTION_TEXT, "at_list": [sender_id]}}
    for name, operation in COMMANDS.items():
        step = steps[name]
        step.update(state="unknown", reason=f"native_{name}_submission_unknown")
        save(deepcopy(steps))
        try:
            response = command(client, operation, payloads[name], verify=verify)
            step["response"] = response
            if _submitted(response, operation, client):
                step.update(state="submitted", reason="", proof_level="submission")
        except ChannelExecutionError as exc:
            step.update(state="blocked", reason=exc.code)
        except (OSError, ValueError, http.client.HTTPException):
            pass
        if name == "quote" and step["state"] == "submitted":
            steps["mention"]["reason"] = "mention_not_attempted"
        save(deepcopy(steps))
        if step["state"] != "submitted":
            break
    return steps
