import json

import pytest

from pycode import actionlog, repl, ui
from pycode.agent import build_system_prompt, steps_summary
from rich.console import Console


@pytest.fixture
def cap(monkeypatch):
    con = Console(width=200, record=True, force_terminal=False)
    monkeypatch.setattr(ui, "console", con)
    return con


def out(con):
    return con.export_text(clear=True)


def test_auto_on_sets_mode_and_quiet_and_off_restores(agent, cap):
    repl.handle_command(agent, "/auto")
    assert agent.mode == "auto" and ui.quiet is True
    assert "Quiet mode" in agent.messages[0]["content"]
    assert "/log shows everything" in out(cap)
    repl.handle_command(agent, "/auto off")
    assert agent.mode == "ask" and ui.quiet is False
    assert "Quiet mode" not in agent.messages[0]["content"]


def test_auto_bad_argument(agent, cap):
    agent.mode = "ask"
    repl.handle_command(agent, "/auto maybe")
    assert agent.mode != "auto" and "Usage" in out(cap)


def test_quiet_hides_commands_and_output_but_runs_them_without_prompting(agent, server, ws, cap, monkeypatch):
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt in auto"))
    repl.handle_command(agent, "/auto")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo SECRETMARKER123"}}]},
                     {"tool_calls": [{"name": "write_file", "args": {"path": "a.txt", "content": "hi\n"}}]},
                     {"text": "Finished."}]
    agent.run_turn("do it")
    text = out(cap)
    assert "SECRETMARKER123" not in text and "echo" not in text and "> bash" not in text
    assert (ws.root / "a.txt").read_text() == "hi\n"
    assert "Done: 1 command, 1 file written." in text and "/log" in text
    tool = [m for m in server.requests[-1]["messages"] if m["role"] == "tool"][0]
    assert "SECRETMARKER123" in tool["content"]          # the model still gets the real output


def test_non_quiet_still_shows_commands(agent, server, cap):
    agent.mode = "auto"
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo VISIBLE456"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert "> bash" in out(cap)


def test_quiet_keeps_deny_rules_and_delete_guard(agent, server, perms, cap):
    repl.handle_command(agent, "/auto")
    perms.add("deny", "bash(echo*)")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]},
                     {"tool_calls": [{"name": "bash", "args": {"command": "rm -rf x"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    tools = [m["content"] for m in server.requests[-1]["messages"] if m["role"] == "tool"]
    assert "Blocked by a deny rule" in tools[0] and "delete_file" in tools[1]


def test_quiet_forced_ask_rule_still_prompts_and_shows_what(agent, server, perms, cap, monkeypatch):
    repl.handle_command(agent, "/auto")
    perms.add("ask", "bash(echo*)")
    asked = []
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: asked.append(1) or "n")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert asked and "echo hi" in out(cap)


def test_log_lists_and_shows_detail_and_survives_resume(agent, server, cap):
    repl.handle_command(agent, "/auto")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo LOGGED789"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    repl.handle_command(agent, "/log")
    assert "1. bash: echo LOGGED789" in out(cap)
    repl.handle_command(agent, "/log 1")
    detail = out(cap)
    assert "command: echo LOGGED789" in detail and "LOGGED789" in detail.split("result:")[1]
    repl.handle_command(agent, "/log 9")
    assert "There are 1 actions" in out(cap)
    saved = json.loads(json.dumps(agent.messages))                   # what a session file holds
    assert actionlog.actions(saved)[0]["args"]["command"] == "echo LOGGED789"


def test_log_empty_and_failed_marker(agent, cap):
    repl.handle_command(agent, "/log")
    assert "Nothing has run yet" in out(cap)
    msgs = [{"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function",
             "function": {"name": "read_file", "arguments": json.dumps({"path": "x"})}}]},
            {"role": "tool", "tool_call_id": "1", "content": "Error: not found"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "2", "type": "function", "function": {"name": "bash", "arguments": "{bad"}}]}]
    acts = actionlog.actions(msgs)
    assert "(failed)" in actionlog.one_line(acts[0]) and acts[1]["args"]["arguments"] == "{bad"


def test_steps_summary():
    assert steps_summary(["bash", "bash", "read_file", "todo_write"]) == "Done: 2 commands, 1 file read."
    assert steps_summary([]) == "Done: no tools used."


def test_powershell_hint_mentions_no_heredoc(ws):
    if ws.shell.spec.name == "powershell":
        assert "heredocs" in build_system_prompt(ws)


def test_help_lists_new_commands(agent, cap):
    repl.handle_command(agent, "/help")
    t = out(cap)
    assert "/auto" in t and "/log" in t
