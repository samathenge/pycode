import pytest

from pycode import ui


def tool_msgs(server, req_index=-1):
    return [m for m in server.requests[req_index]["messages"] if m["role"] == "tool"]


def test_tool_call_loop_writes_file_and_checkpoints(agent, server, ws):
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "hello.py", "content": "print(42)\n"}}]},
                     {"text": "All finished."}]
    agent.run_turn("make hello.py")
    assert (ws.root / "hello.py").read_text() == "print(42)\n"
    assert ws.checkpoints.describe()[0][1] == "make hello.py"
    assert "Wrote 1 lines" in tool_msgs(server)[0]["content"]


def test_edit_without_read_is_rejected_without_prompt(agent, server, ws, monkeypatch):
    (ws.root / "a.txt").write_text("x\n")
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("should not prompt"))
    server.script = [{"tool_calls": [{"name": "edit_file", "args": {"path": "a.txt", "old_string": "x", "new_string": "y"}}]},
                     {"text": "ok"}]
    agent.run_turn("edit it")
    assert "not read" in tool_msgs(server)[0]["content"]
    assert (ws.root / "a.txt").read_text() == "x\n"


def test_deny_rule_blocks(agent, server, perms):
    perms.add("deny", "bash(echo*)")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert "Blocked by a deny rule" in tool_msgs(server)[0]["content"]


def test_shell_delete_blocked(agent, server):
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "rm -rf x"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert "Blocked" in tool_msgs(server)[0]["content"] and "delete_file" in tool_msgs(server)[0]["content"]


@pytest.mark.parametrize("answer,expect_run", [("n", False), ("y", True), ("fix it", False)])
def test_ask_mode_prompt(agent, server, ws, monkeypatch, answer, expect_run):
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: answer)
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "n.txt", "content": "x"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert (ws.root / "n.txt").exists() == expect_run
    if answer == "fix it":
        assert "fix it" in tool_msgs(server)[0]["content"]


def test_always_adds_session_rule(agent, server, perms, monkeypatch):
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "a")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert ("allow", "bash(echo*)", "session") in perms.rules()
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("no prompt expected"))
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo again"}}]}, {"text": "ok"}]
    agent.run_turn("again")


def test_project_rule_saved(agent, server, ws, monkeypatch):
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "p")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "git status"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert "bash(git status*)" in (ws.root / ".pycode" / "settings.json").read_text()


def test_delete_never_offers_always(agent, server, ws, monkeypatch):
    agent.mode = "ask"
    (ws.root / "d.txt").write_text("x")
    answers = iter(["a", "n"])   # "a" is not valid for delete_file, so it counts as feedback -> denied
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: next(answers))
    server.script = [{"tool_calls": [{"name": "delete_file", "args": {"path": "d.txt"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert (ws.root / "d.txt").exists()
    assert not [r for r in agent.perms.rules() if "delete" in r[1]]


def test_plan_mode_flow(agent, server, ws, monkeypatch):
    agent.mode = "plan"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "2")
    server.script = [
        {"tool_calls": [{"name": "write_file", "args": {"path": "x.txt", "content": "no"}}]},
        {"tool_calls": [{"name": "exit_plan_mode", "args": {"plan": "1. do it"}}]},
        {"text": "implementing"},
    ]
    agent.run_turn("plan something")
    names = {t["function"]["name"] for t in server.requests[0]["tools"]}
    assert names == {"read_file", "list_dir", "glob", "grep", "bash_output", "todo_write", "exit_plan_mode", "task", "skill"}
    assert "not available in plan mode" in server.requests[1]["messages"][-1]["content"]
    assert not (ws.root / "x.txt").exists()
    assert agent.mode == "edits"
    assert "approved the plan" in server.requests[2]["messages"][-1]["content"]
    assert "write_file" in {t["function"]["name"] for t in server.requests[2]["tools"]}


def test_plan_rejected_keeps_plan_mode(agent, server, monkeypatch):
    agent.mode = "plan"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "use sqlite instead")
    server.script = [{"tool_calls": [{"name": "exit_plan_mode", "args": {"plan": "p"}}]}, {"text": "ok"}]
    agent.run_turn("plan")
    assert agent.mode == "plan"
    assert "use sqlite instead" in tool_msgs(server)[0]["content"]


def test_usage_tracking_and_calibration(agent, server):
    server.script = [{"text": "hi", "usage": {"prompt_tokens": 5000, "completion_tokens": 7, "total_tokens": 5007}}]
    agent.run_turn("hello")
    assert agent.last_prompt_tokens == 5000 and agent.total_out == 7
    assert agent.context_info()["measured"] and agent.calib > 1


def test_usage_option_rejected_falls_back(agent, server):
    server.script = [{"text": "hi", "reject_usage": True}, {"text": "hi"}]
    agent.run_turn("hello")
    assert agent.use_usage is False
    assert "stream_options" in server.requests[0] and "stream_options" not in server.requests[1]
    assert agent.messages[-1]["content"] == "hi"


def test_transient_error_retried(agent, server):
    server.script = [{"status": 500, "message": "oops"}] * 1 + [{"text": "recovered"}]
    agent.run_turn("hello")
    assert agent.messages[-1]["content"] == "recovered"


def test_non_transient_error_raises(agent, server):
    import openai
    server.script = [{"status": 401, "message": "bad key"}]
    with pytest.raises(openai.AuthenticationError):
        agent.run_turn("hello")
    assert len(server.requests) == 1


def test_auto_compaction_summarizes(agent, server):
    agent.window = 2000
    for i in range(10):
        agent.messages.append({"role": "user", "content": f"question {i} " + "x" * 600})
        agent.messages.append({"role": "assistant", "content": f"answer {i} " + "y" * 600})
    n = len(agent.messages)
    server.script = [{"text": "THE SUMMARY"}, {"text": "done"}]
    agent.run_turn("next")
    assert server.requests[0].get("stream") in (None, False)         # summary call
    assert len(agent.messages) < n
    assert any("THE SUMMARY" in str(m["content"]) for m in agent.messages)
    assert agent.messages[-1]["content"] == "done"
    roles = [m["role"] for m in agent.messages[1:]]
    assert not any(a == b == "user" for a, b in zip(roles, roles[1:]))


def test_compaction_falls_back_when_summary_fails(agent, server):
    agent.window = 6000       # comfortably above the fixed overhead (system prompt + tool schemas), which grows with features
    for i in range(14):
        agent.messages.append({"role": "user", "content": "q" * 800})
        agent.messages.append({"role": "assistant", "content": "a" * 800})
    server.script = [{"status": 400, "message": "nope"}, {"text": "done"}]
    agent.run_turn("next")
    assert agent.messages[-1]["content"] == "done"
    assert agent.context_tokens() < 6000


def test_context_overflow_error_triggers_compaction(agent, server):
    for i in range(10):
        agent.messages.append({"role": "user", "content": f"q{i} " + "x" * 100})
        agent.messages.append({"role": "assistant", "content": f"a{i}"})
    server.script = [{"status": 400, "message": "This model's maximum context length is 8192 tokens"},
                     {"text": "SUM"}, {"text": "fine"}]
    agent.run_turn("go")
    assert agent.messages[-1]["content"] == "fine"


def test_repair_after_interrupt(agent):
    agent.messages.append({"role": "assistant", "content": "", "tool_calls": [
        {"id": "a", "type": "function", "function": {"name": "bash", "arguments": "{}"}},
        {"id": "b", "type": "function", "function": {"name": "bash", "arguments": "{}"}}]})
    agent.messages.append({"role": "tool", "tool_call_id": "a", "content": "done"})
    agent._repair()
    assert [m["tool_call_id"] for m in agent.messages if m["role"] == "tool"] == ["a", "b"]


def test_notes_prefix_next_prompt(agent, server):
    agent.notes.append("the user undid things")
    server.script = [{"text": "ok"}]
    agent.run_turn("hi")
    assert "the user undid things" in server.requests[0]["messages"][-1]["content"]
    assert agent.notes == []
