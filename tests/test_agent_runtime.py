import json

import pytest

from middle_platform.agent_runtime import AgentSessionStore, AgentTool, AgentUnavailable, run_tool_agent


class ScriptedEndpoint:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def request(self, method, path, body, *, timeout=None):
        self.requests.append(body)
        return self.responses.pop(0)


def tool_call(name, arguments, identifier="call-1"):
    return {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{
        "id": identifier, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments)},
    }]}}], "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}


def test_tool_agent_returns_only_accepted_submit_and_keeps_trace():
    endpoint = ScriptedEndpoint([
        tool_call("lookup", {"query": "x6"}),
        tool_call("submit_response", {"answer": "done"}, "call-2"),
    ])
    called = []
    tools = [
        AgentTool("lookup", "read", {"type": "object", "properties": {"query": {"type": "string"}}},
                  lambda arguments: called.append(arguments) or {"matches": 1}),
        AgentTool("submit_response", "submit", {"type": "object", "properties": {"answer": {"type": "string"}}},
                  lambda arguments: {"accepted": True, "result": arguments}),
    ]

    result = run_tool_agent(endpoint, "test-model", "system", [{"role": "user", "content": "find"}], tools,
                            max_steps=2, deadline_seconds=10, request_timeout_seconds=2)

    assert result["output"] == {"answer": "done"}
    assert called == [{"query": "x6"}]
    assert result["trace"]["usage"]["total_tokens"] == 24
    assert [step["tools"][0]["name"] for step in result["trace"]["steps"]] == ["lookup", "submit_response"]


def test_tool_agent_budget_failure_carries_tool_trace():
    endpoint = ScriptedEndpoint([tool_call("lookup", {"query": "x6"})])
    tools = [AgentTool("lookup", "read", {"type": "object"}, lambda _arguments: {"matches": 1}),
             AgentTool("submit_response", "submit", {"type": "object"}, lambda _arguments: {})]

    with pytest.raises(AgentUnavailable) as caught:
        run_tool_agent(endpoint, "test-model", "system", [], tools, max_steps=1)

    assert caught.value.trace["tool_calls"][0]["name"] == "lookup"
    assert caught.value.trace["stop_reason"] == "budget_exhausted"


def test_final_rounds_request_only_the_named_submit_tool_and_validate_again():
    endpoint = ScriptedEndpoint([
        tool_call("lookup", {"offset": 0}, "first"),
        tool_call("lookup", {"offset": 1}, "second"),
        tool_call("finish", {"ids": ["unseen"]}, "rejected"),
        tool_call("finish", {"ids": ["first"]}, "corrected"),
    ])
    received = []

    def submit(arguments):
        received.append(arguments)
        if arguments["ids"] != ["first"]:
            raise ValueError("only reviewed items are eligible")
        return {"accepted": True, "result": arguments}

    tools = [AgentTool("lookup", "read", {"type": "object"}, lambda args: {"next_offset": args["offset"] + 1}),
             AgentTool("finish", "submit", {"type": "object"}, submit)]
    result = run_tool_agent(endpoint, "test-model", "system", [], tools, max_steps=4, submit_tool="finish")
    assert [request["tool_choice"] for request in endpoint.requests[:2]] == ["auto", "auto"]
    for request in endpoint.requests[2:]:
        assert request["tool_choice"] == {"type": "function", "function": {"name": "finish"}}
        assert [tool["function"]["name"] for tool in request["tools"]] == ["finish"]
    assert received == [{"ids": ["unseen"]}, {"ids": ["first"]}]
    assert "only reviewed" in endpoint.requests[-1]["messages"][-1]["content"]
    assert result["output"] == {"ids": ["first"]}


def test_final_rounds_never_execute_late_lookups_when_model_ignores_tool_choice():
    endpoint = ScriptedEndpoint([tool_call("lookup", {"offset": offset}, f"call-{offset}") for offset in range(4)])
    offsets = []
    tools = [AgentTool("lookup", "read", {"type": "object"}, lambda args: offsets.append(args["offset"]) or {}),
             AgentTool("submit_response", "submit", {"type": "object"}, lambda args: {"accepted": True, "result": args})]
    with pytest.raises(AgentUnavailable) as caught:
        run_tool_agent(endpoint, "test-model", "system", [], tools, max_steps=4)
    assert offsets == [0, 1]
    assert len(endpoint.requests) == 4
    assert "submit_response" in endpoint.requests[-1]["messages"][-1]["content"]
    assert caught.value.trace["stop_reason"] == "budget_exhausted"


def test_invalid_tool_call_explains_available_tools():
    endpoint = ScriptedEndpoint([
        tool_call("not_declared", {}, "bad"),
        tool_call("submit_response", {"answer": "done"}, "good"),
    ])
    tools = [AgentTool("submit_response", "submit", {"type": "object"},
                       lambda arguments: {"accepted": True, "result": arguments})]

    result = run_tool_agent(endpoint, "test-model", "system", [], tools, max_steps=2)

    invalid = result["trace"]["tool_calls"][0]["result"]["error"]
    assert "无效工具调用" in invalid
    assert "submit_response" in invalid


def test_agent_sessions_are_isolated_and_retained_by_session(tmp_path):
    sessions = AgentSessionStore(tmp_path / "sessions.sqlite3", retention_seconds=60, max_history_messages=4)
    sessions.append("merchant-a:group-1", "event-1", user="first", assistant="reply", now=100)
    sessions.append("merchant-a:group-2", "event-2", user="other group", assistant="reply", now=100)

    assert [item["content"] for item in sessions.history("merchant-a:group-1", now=101)] == ["first", "reply"]
    assert sessions.history("merchant-b:group-1", now=101) == []
    assert sessions.history("merchant-a:group-1", now=161) == []


def test_run_records_preserve_input_output_and_trace(tmp_path):
    sessions = AgentSessionStore(tmp_path / "sessions.sqlite3")
    run_id = sessions.record_run(session_key="merchant:group", event_id="event", now=10,
                                 messages=[{"role": "user", "content": "find"}],
                                 output={"action": "no_match"}, trace={"steps": []})

    record = sessions.runs("merchant:group")[0]

    assert record["run_id"] == run_id
    assert record["input"][0]["content"] == "find"
    assert record["output"]["action"] == "no_match"
    assert record["trace"] == {"steps": []}
