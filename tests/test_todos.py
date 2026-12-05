import json

import pytest

from pycode import todos, ui
from pycode.errors import ToolError
from pycode import tools as T


def test_normalize_accepts_valid_and_cleans():
    out = todos.normalize([{"content": "  write   tests ", "status": "In Progress"}, {"content": "ship"}])
    assert out == [{"content": "write tests", "status": "in_progress"}, {"content": "ship", "status": "pending"}]


def test_normalize_accepts_json_string():
    assert todos.normalize(json.dumps([{"content": "a", "status": "completed"}]))[0]["status"] == "completed"


@pytest.mark.parametrize("bad", ["not json", {"content": "x"}, [1], [{"status": "pending"}], [{"content": "a", "status": "done"}], [{"content": "x"}] * 51])
def test_normalize_rejects(bad):
    with pytest.raises(ToolError):
        todos.normalize(bad)


def test_tool_stores_and_renders(ws, capsys):
    msg = T.t_todo_write(ws, [{"content": "step [one]", "status": "completed"}, {"content": "step two", "status": "in_progress"},
                              {"content": "step three", "status": "pending"}])
    out = capsys.readouterr().out
    assert "1 completed, 1 in progress, 1 pending" in msg
    assert "[x] step [one]" in out and "[>] step two" in out and "[ ] step three" in out
    assert "1/3 done" in out
    assert [t["status"] for t in ws.todos] == ["completed", "in_progress", "pending"]


def test_tool_warns_on_multiple_in_progress(ws):
    msg = T.t_todo_write(ws, [{"content": "a", "status": "in_progress"}, {"content": "b", "status": "in_progress"}])
    assert "single item" in msg


def test_empty_list_clears(ws):
    T.t_todo_write(ws, [{"content": "a", "status": "pending"}])
    assert T.t_todo_write(ws, []) == "To-do list cleared."
    assert ws.todos == []


def test_agent_runs_todo_write_without_approval_even_in_plan_mode(agent, server, monkeypatch):
    agent.mode = "plan"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt"))
    server.script = [{"tool_calls": [{"name": "todo_write", "args": {"todos": [{"content": "look around", "status": "in_progress"}]}}]},
                     {"text": "ok"}]
    agent.run_turn("plan it")
    tool = [m for m in server.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "To-do list updated" in tool
    assert agent.ws.todos[0]["content"] == "look around"
    assert "todo_write" in {t["function"]["name"] for t in server.requests[0]["tools"]}


def test_bad_todo_args_return_error_to_model(agent, server):
    server.script = [{"tool_calls": [{"name": "todo_write", "args": {"todos": [{"content": "a", "status": "nope"}]}}]}, {"text": "ok"}]
    agent.run_turn("go")
    tool = [m for m in server.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert tool.startswith("Error:") and "status" in tool


def test_system_prompt_mentions_todo_write(agent):
    assert "todo_write" in agent.messages[0]["content"]
