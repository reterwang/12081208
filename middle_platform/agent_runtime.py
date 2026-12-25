"""Small OpenAI-compatible tool agent runtime with durable merchant sessions.

The runtime owns only the model/tool loop and session persistence. Business
tools decide what data an agent can read; callers still own authorization and
side effects.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .contracts import IntegrationUnavailable


MAX_TOOL_RESULT_CHARS = 32000


class AgentUnavailable(IntegrationUnavailable):
    """The configured model could not complete a valid agent turn."""

    def __init__(self, message: str, *, trace: dict | None = None):
        super().__init__(message)
        self.trace = trace or {}


@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    parameters: dict
    handler: Callable[[dict], Any]


class AgentSessionStore:
    """Bounded conversation memory, isolated by caller-supplied session key."""

    def __init__(self, filename: str | Path, *, retention_seconds: int = 30 * 86400,
                 max_history_messages: int = 30):
        if type(retention_seconds) is not int or retention_seconds < 60:
            raise ValueError("agent session retention must be at least 60 seconds")
        if type(max_history_messages) is not int or not 2 <= max_history_messages <= 200:
            raise ValueError("agent history bound must be between 2 and 200 messages")
        self.filename = Path(filename).resolve()
        self.filename.parent.mkdir(parents=True, exist_ok=True)
        self.retention_seconds = retention_seconds
        self.max_history_messages = max_history_messages
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS agent_history ("
                "session_key TEXT NOT NULL, event_id TEXT NOT NULL, role TEXT NOT NULL, "
                "content TEXT NOT NULL, created_at REAL NOT NULL, "
                "PRIMARY KEY(session_key,event_id,role))")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS agent_runs ("
                "run_id TEXT PRIMARY KEY, session_key TEXT NOT NULL, event_id TEXT NOT NULL, "
                "created_at REAL NOT NULL, input TEXT NOT NULL, output TEXT NOT NULL, trace TEXT NOT NULL)")
            connection.execute("CREATE INDEX IF NOT EXISTS agent_history_key ON agent_history(session_key,created_at)")

    def connect(self, *, read_only: bool = False):
        if read_only:
            return sqlite3.connect(self.filename.as_uri() + "?mode=ro", uri=True, timeout=10)
        return sqlite3.connect(str(self.filename), timeout=10)

    def purge_expired(self, now: float) -> None:
        cutoff = now - self.retention_seconds
        with closing(self.connect()) as connection, connection:
            connection.execute("DELETE FROM agent_history WHERE created_at < ?", (cutoff,))

    def history(self, session_key: str, *, now: float, within_seconds: int | None = None) -> list[dict[str, str]]:
        self.purge_expired(now)
        cutoff = now - min(within_seconds or self.retention_seconds, self.retention_seconds)
        with closing(self.connect(read_only=True)) as connection:
            rows = connection.execute(
                "SELECT role,content FROM agent_history WHERE session_key=? AND created_at BETWEEN ? AND ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (session_key, cutoff, now, self.max_history_messages)).fetchall()
        return [{"role": role, "content": content} for role, content in reversed(rows)]

    def append(self, session_key: str, event_id: str, *, user: str, assistant: str, now: float) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "INSERT OR IGNORE INTO agent_history(session_key,event_id,role,content,created_at) "
                "VALUES(?,?,'user',?,?)", (session_key, event_id, user, now))
            connection.execute(
                "INSERT OR IGNORE INTO agent_history(session_key,event_id,role,content,created_at) "
                "VALUES(?,?,'assistant',?,?)", (session_key, event_id, assistant, now))

    def clear_session(self, session_key: str) -> int:
        with closing(self.connect()) as connection, connection:
            return connection.execute("DELETE FROM agent_history WHERE session_key=?", (session_key,)).rowcount

    def record_run(self, *, session_key: str, event_id: str, now: float, messages: list[dict],
                   output: dict, trace: dict) -> str:
        run_id = uuid.uuid4().hex
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "INSERT INTO agent_runs(run_id,session_key,event_id,created_at,input,output,trace) "
                "VALUES(?,?,?,?,?,?,?)",
                (run_id, session_key, event_id, now, json.dumps(messages, ensure_ascii=False),
                 json.dumps(output, ensure_ascii=False), json.dumps(trace, ensure_ascii=False)))
        return run_id

    def runs(self, session_key: str, *, limit: int = 20) -> list[dict]:
        with closing(self.connect(read_only=True)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM agent_runs WHERE session_key=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (session_key, limit)).fetchall()
        return [{**dict(row), "input": json.loads(row["input"]),
                 "output": json.loads(row["output"]), "trace": json.loads(row["trace"])} for row in rows]


def _tool_spec(tool: AgentTool) -> dict:
    return {"type": "function", "function": {
        "name": tool.name, "description": tool.description, "parameters": tool.parameters}}


def _calls(message: dict, declared: dict[str, AgentTool]) -> list[dict]:
    result = []
    for raw_call in message.get("tool_calls") or []:
        if not isinstance(raw_call, dict):
            continue
        identifier = raw_call.get("id")
        function = raw_call.get("function")
        if not isinstance(identifier, str) or not identifier or not isinstance(function, dict):
            continue
        name = function.get("name")
        raw_arguments = function.get("arguments")
        call = {"id": identifier, "name": name if isinstance(name, str) and name in declared else "invalid", "arguments": None,
                "argument_error": None}
        try:
            arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
            if not isinstance(arguments, dict):
                raise ValueError("tool arguments must be a JSON object")
            call["arguments"] = arguments
        except (ValueError, TypeError):
            call["argument_error"] = "invalid_json_arguments"
        result.append(call)
    return result


def run_tool_agent(endpoint, model: str, system_prompt: str, messages: list[dict], tools: list[AgentTool], *,
                   max_steps: int = 8, deadline_seconds: int = 60, max_tokens: int = 4096,
                   request_timeout_seconds: int = 25, submit_tool: str = "submit_response") -> dict:
    """Run one bounded model/tool turn and return the submitted tool arguments."""
    if not endpoint or not model:
        raise AgentUnavailable("agent model is not configured")
    declared = {tool.name: tool for tool in tools}
    if submit_tool not in declared or len(declared) != len(tools):
        raise ValueError("agent tools require unique names and the submit tool")
    if not 1 <= max_steps <= 20 or deadline_seconds < 1:
        raise ValueError("invalid agent step or deadline budget")
    deadline = time.monotonic() + deadline_seconds
    conversation = list(messages)
    trace = {"model": model, "steps": [], "tool_calls": [], "usage": {}, "started_at": time.time()}
    started = time.monotonic()
    total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    for step in range(1, max_steps + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0.1:
            break
        finalizing = max_steps >= 4 and step > max_steps - 2
        available = {submit_tool: declared[submit_tool]} if finalizing else declared
        instruction = system_prompt
        final_instruction = f"查询已结束，不再翻页。立即单独调用 {submit_tool}，根据已取得的证据提交最终决定。"
        if finalizing:
            instruction += "\n" + final_instruction
        payload = {
            "model": model, "messages": [{"role": "system", "content": instruction}, *conversation],
            "tools": [_tool_spec(tool) for tool in available.values()],
            "tool_choice": {"type": "function", "function": {"name": submit_tool}} if finalizing else "auto",
            "max_tokens": max_tokens, "stream": False,
        }
        if model.casefold().startswith("deepseek"):
            payload["thinking"] = {"type": "disabled"}
            payload["temperature"] = 0
        round_started = time.monotonic()
        try:
            response = endpoint.request("POST", "/chat/completions", payload,
                                        timeout=min(request_timeout_seconds, max(0.2, remaining)))
            choice = response["choices"][0]
            message = choice["message"]
            if not isinstance(message, dict):
                raise ValueError("model message is not an object")
        except IntegrationUnavailable as error:
            trace.update(usage=total_usage, elapsed_ms=round((time.monotonic() - started) * 1000),
                         stop_reason="model_unavailable", error=type(error).__name__)
            raise AgentUnavailable("agent model request failed", trace=trace) from error
        except (OSError, TypeError, KeyError, IndexError, ValueError) as error:
            trace.update(usage=total_usage, elapsed_ms=round((time.monotonic() - started) * 1000),
                         stop_reason="invalid_model_response", error=type(error).__name__)
            raise AgentUnavailable("agent model returned an invalid response", trace=trace) from error
        usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
        for key in total_usage:
            value = usage.get(key)
            if type(value) is int and value >= 0:
                total_usage[key] += value
        calls = _calls(message, available)
        round_trace = {"step": step, "elapsed_ms": round((time.monotonic() - round_started) * 1000),
                       "finish_reason": choice.get("finish_reason"),
                       "tools": [{"name": call["name"], "arguments": call["arguments"]} for call in calls]}
        trace["steps"].append(round_trace)
        if not calls:
            content = message.get("content") if isinstance(message.get("content"), str) else ""
            conversation.append({"role": "assistant", "content": content})
            conversation.append({"role": "user", "content": final_instruction if finalizing else (
                "还没有收到最终决定。先按需要调用工具；完成时只能调用 "
                f"{submit_tool} 提交符合 Schema 的最终结果。")})
            continue
        assistant_calls = [{"id": call["id"], "type": "function", "function": {
            "name": call["name"] if call["name"] != "invalid" else "invalid",
            "arguments": json.dumps(call["arguments"] if call["argument_error"] is None else {},
                                    ensure_ascii=False)}} for call in calls]
        conversation.append({"role": "assistant", "content": message.get("content"),
                             "tool_calls": assistant_calls})
        for call in calls:
            tool_result = {"error": call["argument_error"]}
            if call["name"] == submit_tool and len(calls) > 1:
                tool_result = {"error": f"请单独调用 {submit_tool}，不能与查询一起提交"}
            elif call["name"] == "invalid":
                valid_names = ", ".join(available)
                tool_result = {"error": final_instruction if finalizing else (
                    f"无效工具调用。当前可用工具：{valid_names}。请只调用这些工具，"
                    f"完成时单独调用 {submit_tool}。")}
            elif call["argument_error"] is None:
                try:
                    tool_result = declared[call["name"]].handler(call["arguments"])
                except (ValueError, TypeError, KeyError, OSError, sqlite3.Error,
                        IntegrationUnavailable) as error:
                    tool_result = {"error": str(error)[:500]}
                except Exception as error:
                    tool_result = {"error": "tool_execution_failed", "type": type(error).__name__}
            encoded = json.dumps(tool_result, ensure_ascii=False, separators=(",", ":"), default=str)
            trace["tool_calls"].append({"step": step, "id": call["id"], "name": call["name"],
                                        "arguments": call["arguments"], "result": tool_result})
            if len(encoded) > MAX_TOOL_RESULT_CHARS:
                encoded = json.dumps({"error": "tool_result_too_large", "bytes": len(encoded)})
            conversation.append({"role": "tool", "tool_call_id": call["id"], "content": encoded})
        if len(calls) == 1 and calls[0]["name"] == submit_tool and calls[0]["argument_error"] is None:
            submitted = trace["tool_calls"][-1]["result"]
            if isinstance(submitted, dict) and submitted.get("accepted") is True:
                trace.update(usage=total_usage, elapsed_ms=round((time.monotonic() - started) * 1000))
                return {"output": submitted["result"], "trace": trace}
    trace.update(usage=total_usage, elapsed_ms=round((time.monotonic() - started) * 1000),
                 stop_reason="budget_exhausted")
    raise AgentUnavailable("agent did not submit a valid decision within its budget", trace=trace)
