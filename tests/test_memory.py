import pytest

from pycode import memory, repl, ui
from pycode.agent import build_system_prompt


def test_no_memory_files(ws):
    assert memory.load(ws) == []
    assert "instructions from" not in build_system_prompt(ws)


def test_user_then_project_order(ws, isolated_home):
    isolated_home.mkdir(parents=True)
    (isolated_home / "PYCODE.md").write_text("USER RULE")
    (ws.root / "AGENTS.md").write_text("PROJECT RULE")
    prompt = build_system_prompt(ws)
    assert prompt.index("USER RULE") < prompt.index("PROJECT RULE")
    assert "Project instructions from AGENTS.md" in prompt


def test_project_file_precedence(ws):
    (ws.root / "CLAUDE.md").write_text("from claude")
    (ws.root / "PYCODE.md").write_text("from pycode")
    text = memory.system_prompt_sections(ws)
    assert "from pycode" in text and "from claude" not in text


def test_import_expands_relative_file(ws):
    (ws.root / "docs").mkdir()
    (ws.root / "docs" / "style.md").write_text("use tabs\n")
    (ws.root / "PYCODE.md").write_text("intro\n@import docs/style.md\noutro\n")
    text = memory.load(ws)[0][2]
    assert "use tabs" in text and "intro" in text and "outro" in text and "@import" not in text


def test_import_is_one_level_only(ws):
    (ws.root / "a.md").write_text("A\n@import b.md\n")
    (ws.root / "b.md").write_text("B-CONTENT")
    (ws.root / "PYCODE.md").write_text("@import a.md\n")
    text = memory.load(ws)[0][2]
    assert "A" in text and "B-CONTENT" not in text


def test_import_cannot_escape_folder_or_missing(ws, tmp_path):
    (tmp_path / "outside.md").write_text("TOP SECRET")
    (ws.root / "PYCODE.md").write_text("@import ../outside.md\n@import nope.md\n")
    text = memory.load(ws)[0][2]
    assert "TOP SECRET" not in text and "outside the memory file's folder" in text and "not found" in text


def test_caps(ws):
    (ws.root / "PYCODE.md").write_text("x" * 20000)
    text = memory.load(ws)[0][2]
    assert len(text) < memory.PROJECT_LIMIT + 100 and "truncated" in text


def test_append_note_creates_and_appends(tmp_path):
    p = tmp_path / "PYCODE.md"
    assert memory.append_note(p, "first   note") is None
    (p).write_text(p.read_text().rstrip("\n"))   # no trailing newline
    memory.append_note(p, "second")
    assert p.read_text() == "- first note\n- second\n"


def test_hash_note_flow(agent, ws, monkeypatch, capsys):
    answers = iter(["p"])
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: next(answers))
    assert repl.save_note(agent, "always use pytest") is False
    assert "always use pytest" in (ws.root / "PYCODE.md").read_text()
    assert "always use pytest" in agent.messages[0]["content"]     # applies immediately


def test_hash_note_user_scope_and_cancel(agent, ws, monkeypatch, isolated_home):
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "u")
    repl.save_note(agent, "global note")
    assert "global note" in (isolated_home / "PYCODE.md").read_text()
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "x")
    repl.save_note(agent, "dropped")
    assert not (ws.root / "PYCODE.md").exists()


def test_hash_note_send_as_prompt_and_eof(agent, monkeypatch):
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "s")
    assert repl.save_note(agent, "treat as prompt") is True

    def eof(*a, **k):
        raise EOFError
    monkeypatch.setattr(ui.console, "input", eof)
    assert repl.save_note(agent, "x") is False


def test_init_sends_prompt_and_reloads_memory(agent, server, ws):
    agent.mode = "auto"
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "PYCODE.md", "content": "# Notes\nrun: pytest\n"}}]},
                     {"text": "done"}]
    repl.handle_command(agent, "/init")
    first = server.requests[0]["messages"][-1]["content"]
    assert "PYCODE.md" in first and "write_file" in first
    assert (ws.root / "PYCODE.md").read_text().startswith("# Notes")
    assert "run: pytest" in agent.messages[0]["content"]          # system prompt refreshed with the new file


def test_init_mentions_existing_file(agent, server, ws):
    (ws.root / "PYCODE.md").write_text("old")
    server.script = [{"text": "ok"}]
    repl.handle_command(agent, "/init")
    assert "already exists" in server.requests[0]["messages"][-1]["content"]


def test_init_refused_in_plan_mode(agent, server):
    agent.mode = "plan"
    repl.handle_command(agent, "/init")
    assert server.requests == []
