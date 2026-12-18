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


# -- ids, dependencies, blocked -------------------------------------------------------

def test_ids_and_dependencies_are_optional_and_round_trip():
    out = todos.normalize([{"content": "read", "status": "completed", "id": "t1"},
                           {"content": "write", "status": "in_progress", "id": "t2", "depends_on": ["t1"]},
                           {"content": "test", "id": "t3", "depends_on": "t2"}])
    assert out[0] == {"content": "read", "status": "completed", "id": "t1"}
    assert out[1]["depends_on"] == ["t1"]
    assert out[2]["depends_on"] == ["t2"]
    assert todos.effective(out, out[1]) == "in_progress"
    assert todos.blocked_by(out, out[1]) == []
    assert todos.blocked_by(out, out[2]) == ["t2"]
    assert todos.effective(out, out[2]) == "blocked"


def test_blocked_item_is_marked_even_if_pending(ws, capsys):
    msg = T.t_todo_write(ws, [{"content": "scaffold", "status": "in_progress", "id": "a"},
                              {"content": "implement", "status": "pending", "id": "b", "depends_on": ["a"]},
                              {"content": "tests", "status": "pending", "id": "c", "depends_on": ["b"]}])
    out = capsys.readouterr().out
    assert "[>] a: scaffold" in out and "[~] b: implement  (blocked by a)" in out and "[~] c: tests  (blocked by b)" in out
    assert "0 completed, 1 in progress, 0 pending, 2 blocked" in msg
    assert "b waits on a" in msg and "c waits on b" in msg


def test_completing_a_dependency_unblocks(ws):
    T.t_todo_write(ws, [{"content": "a", "status": "in_progress", "id": "a"},
                        {"content": "b", "status": "pending", "id": "b", "depends_on": ["a"]}])
    assert todos.effective(ws.todos, ws.todos[1]) == "blocked"
    T.t_todo_write(ws, [{"content": "a", "status": "completed", "id": "a"},
                        {"content": "b", "status": "pending", "id": "b", "depends_on": ["a"]}])
    assert todos.effective(ws.todos, ws.todos[1]) == "pending"


def test_next_ready_hint_skips_blocked_items(ws, capsys):
    msg = T.t_todo_write(ws, [{"content": "a", "status": "pending", "id": "a", "depends_on": ["b"]},
                              {"content": "b", "status": "pending", "id": "b"},
                              {"content": "c", "status": "pending", "id": "c"}])
    assert "Next ready: b." in msg


@pytest.mark.parametrize("todos_list", [
    [{"content": "a", "status": "pending", "id": "a", "id_dup": "a"},
     {"content": "b", "status": "pending", "id": "a"}],                                     # duplicate id
    [{"content": "a", "status": "pending", "id": "a", "depends_on": ["nope"]}],             # unknown dependency
    [{"content": "a", "status": "pending", "id": "a", "depends_on": ["a"]}],                # self dependency
    [{"content": "a", "status": "pending", "id": "a", "depends_on": ["b"]},
     {"content": "b", "status": "pending", "id": "b", "depends_on": ["a"]}],                # cycle
    [{"content": "a", "status": "pending", "depends_on": ["b"]}],                           # depends_on without id
    [{"content": "a", "status": "completed", "id": "a", "depends_on": ["b"]},
     {"content": "b", "status": "pending", "id": "b"}],                                     # completed but blocked
    [{"content": "a", "status": "pending", "id": "a b"}],                                   # id with space
])
def test_invalid_dependencies_rejected(todos_list):
    with pytest.raises(ToolError):
        todos.normalize(todos_list)


def test_old_lists_without_ids_still_load():
    assert todos.normalize([{"content": "x", "status": "pending"}]) == [{"content": "x", "status": "pending"}]
