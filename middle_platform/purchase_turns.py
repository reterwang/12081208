"""Bounded purchase conversations, tied to verified sources and quote receipts."""

from .purchase_guidance import adjustment_locked
from .wecom_group_outbound import WeComGroupOutbound, outbound_key
from .wecom_group_whitelist import route_key


DIALOG = "wecom_purchase_dialog"
REPLY_KIND = "wecom_group_alliance_reply"
WINDOW = 3
QUESTION_LIMIT = 2


def reply_key(route, source):
    return outbound_key(REPLY_KIND, route_key(route), "event", source)


def question_status(attempt):
    if attempt.get("status") == "unknown" and not (attempt.get("steps") or attempt.get("attempted_at")):
        return "not_sent"
    quote = attempt.get("steps", {}).get("quote", attempt.get("status"))
    if quote == "submitted":
        return "submitted"
    if quote == "unknown":
        return "unknown"
    return "not_sent"


def resume(store, dialog, demand):
    """Fold the last durable action into the window, even after a lost callback."""
    turn = demand["purchase_turn"]
    attempt = store.get(WeComGroupOutbound.kind, dialog["reply_key"]) or {}
    history = [dict(item) for item in dialog["history"]]
    questions = list(turn["questions"])
    status = question_status(attempt)
    history[-1].update(result=attempt.get("purchase_result") if status == "submitted" else None, quote=status)
    pending = {}
    question = attempt.get("purchase_question")
    if (question and status != "not_sent" and attempt.get("purchase_event_id") == turn["source"]
            and attempt.get("demand_id") == demand["id"]):
        questions.append({"field": question["field"], "status": status})
        history[-1]["question"] = question["field"]
        if status == "submitted" and demand["condition_version"] == attempt.get("condition_version"):
            pending = question
    return {"filters": demand["filters"], "history": history, "questions": questions, "pending": pending,
            "unresolved": bool(demand.get("clarify_requested")), "locked": turn["locked"],
            "obstacle": turn.get("obstacle"), "browse": turn.get("browse"), "cheap_first": turn.get("cheap_first", False)}


def can_ask(turn, field):
    return (not turn.get("stop_asking") and len(turn["questions"]) < QUESTION_LIMIT
            and not any(item["field"] == field for item in turn["questions"]))


def question_totals(turn, question, quote):
    statuses = [item["status"] for item in turn["questions"]]
    if question:
        statuses.append(quote)
    return {"question_count": statuses.count("submitted"), "unconfirmed_questions": statuses.count("unknown")}


def current_turn(store, demand):
    turn = demand.get("purchase_turn")
    if not turn:
        return True
    dialog = store.get(DIALOG, turn["dialog_id"]) or {}
    return dialog.get("demand_id") == demand["id"] and dialog.get("source") == turn["source"]


def advance(store, guard, demand, previous, decision, text):
    """Called inside the same transaction as the demand and intent receipt."""
    action = decision.get("action", "new")
    if action == "new":
        previous = {}
    old = previous.get("filters", {})
    changed = sorted(key for key in old.keys() | demand["filters"].keys() if old.get(key) != demand["filters"].get(key))
    questions = previous.get("questions", [])
    turn = {"dialog_id": guard["id"], "source": guard["source"], "action": action, "changed": changed,
            "questions": questions, "locked": bool(previous.get("locked") or adjustment_locked(text)),
            "stop_asking": bool(decision.get("stop_asking") or action in ("reject", "repeat", "cancel")
                                or questions and not changed and action != "new" and not decision.get("choices")),
            "cheap_first": bool(previous.get("cheap_first") or decision.get("cheap_first"))}
    if decision.get("browse"):
        turn["browse"] = decision["browse"]
    if decision.get("obstacle"):
        turn["obstacle"] = decision["obstacle"]
    if decision.get("choices"):
        turn["choices"] = decision["choices"]
    ended = action == "cancel"
    values = {field: demand["filters"].get(field) for field in changed}
    history = [*previous.get("history", []), {"action": action, "changes": values}][-WINDOW:]
    store.put(DIALOG, guard["id"], {"source": guard["source"], "order": guard["order"],
              "demand_id": None if ended else demand["id"], "history": [] if ended else history,
              "reply_key": guard["reply_key"]}, expected_version=guard["version"])
    store.put("demand", demand["id"], {**demand, "purchase_turn": turn, "source_message_ids": [guard["source"]]})
    store.audit("purchase_turn:" + guard["source"], "purchase_turn", demand["group_id"], demand["id"], action,
                {"changed": changed, "condition_version": demand["condition_version"], "prior_questions": len(questions)})
