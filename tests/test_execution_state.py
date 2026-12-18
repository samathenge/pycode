"""Structured execution state: what it records, how it is bounded, and that it survives compaction and a saved session."""
import json

import pytest

from pycode import execution_state as estate
from pycode import sessions
from pycode.agent import Agent


# -- the pure module -----------------------------------------------------------------------
def test_new_and_objective():
    st = estate.new("  fix\n the  login bug ")
    assert st["objective"] == "fix the login bug"
    assert st["modified_files"] == [] and st["errors"] == [] and st["next_action"] is None


def test_note_tool_records_writes_errors_and_notes():
    st = estate.new("work")
    estate.note_tool(st, "write_file", {"path": "a.py"}, "Wrote a.py")
    estate.note_tool(st, "edit_file", {"path": "b.py"}, "Edited b.py")
    estate.note_tool(st, "edit_file", {"path": "c.py"}, "Error: no match")      # failed: not recorded as changed
    estate.note_tool(st, "bash", {"command": "pytest -q"}, "exit code 1\n2 failed")
    estate.note_tool(st, "bash", {"command": "git status"}, "exit code 0\nclean")   # ok: no error recorded
    estate.note_tool(st, "todo_write", {}, "To-do list updated: 2 item(s)")
    assert st["modified_files"] == ["a.py", "b.py"]
    assert len(st["errors"]) == 1 and "pytest -q" in st["errors"][0]
    assert st["decisions"][0].startswith("todo_write:")


def test_read_only_tools_are_not_recorded():
    st = estate.new("x")
    for name in estate.READ_TOOLS:
        estate.note_tool(st, name, {"path": "f.py"}, "contents")
    assert st == estate.new("x")


def test_lists_are_bounded_and_deduplicated():
    st = estate.new()
    for i in range(50):
        estate.note_tool(st, "write_file", {"path": f"f{i}.py"}, "ok")
    assert len(st["modified_files"]) == estate.MAX_FILES
    assert st["modified_files"][-1] == "f49.py"
    estate.note_tool(st, "write_file", {"path": "f49.py"}, "ok")       # moved to the end, not duplicated
    assert st["modified_files"].count("f49.py") == 1
    for i in range(20):
        estate.note_decision(st, f"decision {i}")
    assert len(st["decisions"]) == estate.MAX_DECISIONS


def test_bad_input_never_raises():
    assert estate.note_tool(None, "bash", {}, "x") is None
    assert estate.note_tool(estate.new(), "bash", "not a dict", "x") is not None
    assert estate.render(None) == "" and estate.render("x") == ""
    estate.set_next(None, "x")
    estate.note_decision(None, "x")


def test_render():
    st = estate.new("refactor auth")
    assert estate.render(st) == ""                       # objective alone is not worth a block
    estate.note_tool(st, "edit_file", {"path": "auth.py"}, "ok")
    estate.note_tool(st, "bash", {"command": "pytest"}, "exit code 1\nE   boom")
    estate.set_next(st, "fix the failing test")
    text = estate.render(st)
    assert "Objective: refactor auth" in text
    assert "Files changed: auth.py" in text
    assert "Unresolved errors:" in text and "boom" in text
    assert "Next action: fix the failing test" in text


def test_normalize():
    odd = {"objective": "  go ", "decisions": ["a", "a", 3, None], "modified_files": "not a list",
           "errors": ["e"], "next_action": "", "unknown": "dropped"}
    st = estate.normalize(odd)
    assert st["objective"] == "go"
    assert st["decisions"] == ["a", "3"]
    assert st["modified_files"] == [] and st["errors"] == ["e"] and st["next_action"] is None
    assert "unknown" not in st
    assert estate.normalize(None) == estate.new()


# -- integration with the agent -----------------------------------------------------------
def test_tool_results_update_the_state_without_breaking_the_history(agent, server):
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "made.txt", "content": "hi"}}]}, {"text": "done"}]
    agent.run_turn("create made.txt")
    st = agent.execution_state
    assert st["objective"] == "create made.txt"
    assert "made.txt" in st["modified_files"]
    assert [m["role"] for m in agent.messages][-3:] == ["assistant", "tool", "assistant"]
    assert (agent.ws.root / "made.txt").read_text() == "hi"


def test_objective_kept_during_a_turn_and_replaced_after(agent, server):
    server.script = [{"tool_calls": [{"name": "todo_write", "args": {"todos": [{"content": "x"}]}}]}, {"text": "ok"}]
    agent.run_turn("first task")
    assert agent.execution_state["objective"] == "first task"
    server.script = [{"text": "ok"}]
    agent.run_turn("second task")
    assert agent.execution_state["objective"] == "second task"


def test_state_is_reattached_after_compaction(agent, server):
    agent.execution_state = estate.new("big refactor")
    estate.note_tool(agent.execution_state, "edit_file", {"path": "kept.py"}, "ok")
    agent.messages += [{"role": "user", "content": "go on"}, {"role": "assistant", "content": "x" * 40_000}]
    server.script = [{"text": "a summary"}]
    agent.messages += [{"role": "user", "content": "next"}]
    agent.compact(manual=True)
    joined = "\n".join(str(m.get("content")) for m in agent.messages if m["role"] == "user")
    assert "Objective: big refactor" in joined and "kept.py" in joined


def test_state_saved_and_resumed(agent, server, ws):
    store = sessions.SessionStore(ws.root)
    agent.sessions = store
    agent.execution_state = estate.new("saved work")
    estate.note_tool(agent.execution_state, "write_file", {"path": "s.py"}, "ok")
    agent.messages += [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    agent.save_session()
    data = store.load(agent.session_id)
    assert data["execution_state"]["objective"] == "saved work"

    fresh = Agent("custom", "fake", agent.base_url, "k", ws, agent.perms, mode="auto", window=100_000)
    fresh.sessions = store
    fresh.resume(store.latest())
    assert fresh.execution_state["modified_files"] == ["s.py"]

    info = store.latest()
    assert info.execution_state["objective"] == "saved work"


def test_old_session_without_state_still_resumes(agent, ws):
    store = sessions.SessionStore(ws.root)
    sid = "20260101-000000-aaaa"
    store.dir.mkdir(parents=True, exist_ok=True)
    (store.dir / f"{sid}.json").write_text(json.dumps({
        "version": 1, "id": sid, "created": 1, "updated": 1, "cwd": str(ws.root), "provider": "custom", "model": "fake",
        "first_prompt": "old", "todos": [], "messages": [{"role": "user", "content": "hi"},
                                                          {"role": "assistant", "content": "hello"}]}), encoding="utf-8")
    agent.sessions = store
    agent.resume(store.latest())
    assert agent.execution_state == estate.new()
    assert store.latest().label().count("goal:") == 0        # nothing to show for an old session

