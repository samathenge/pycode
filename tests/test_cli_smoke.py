"""End-to-end: run the real CLI in a pseudo-terminal against the fake server."""
import json
import os
import sys

import pytest

pexpect = pytest.importorskip("pexpect")
pytestmark = pytest.mark.skipif(os.name == "nt", reason="pexpect needs a POSIX terminal")


def spawn(tmp_path, server, *extra):
    home = tmp_path / "h"
    work = tmp_path / "w"
    work.mkdir(exist_ok=True)
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    env.update(HOME=str(home), USERPROFILE=str(home), COLUMNS="200", PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = ["-m", "pycode", "--provider", "custom", "--base-url", server.url, "--model", "fake", "--api-key", "k", *extra]
    return pexpect.spawn(sys.executable, args, env=env, encoding="utf-8", timeout=20, cwd=str(work)), work, home


def test_repl_commands(tmp_path, server):
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    c.sendline("/context"); c.expect("tokens"); c.expect("> ")
    c.sendline("/allow bash(git status*)"); c.expect("Added allow rule"); c.expect("> ")
    c.sendline("/deny bash(git push*) project"); c.expect("Added deny rule"); c.expect("> ")
    c.sendline("/permissions"); c.expect("git push"); c.expect("> ")
    assert "git push" in (work / ".pycode" / "settings.json").read_text()
    c.sendline("/allow nonsense(("); c.expect("Not a valid rule"); c.expect("> ")
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "hello.py", "content": "print(42)\n"}}]}, {"text": "All finished."}]
    c.sendline("make hello"); c.expect("finished"); c.expect("> ")
    assert (work / "hello.py").read_text() == "print(42)\n"
    c.sendline("/checkpoints"); c.expect("make hello"); c.expect("> ")
    c.sendline("/undo"); c.expect("Undid"); c.expect("> ")
    assert not (work / "hello.py").exists()
    c.sendline("/undo"); c.expect("Nothing to undo"); c.expect("> ")
    c.sendline("/plan"); c.expect("plan"); c.expect("plan> ")
    c.sendline("/mode auto"); c.expect("> ")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo streamed-output", "timeout": 5}}]}, {"text": "bash done"}]
    c.sendline("run it"); c.expect("streamed-output"); c.expect("bash done"); c.expect("> ")
    c.sendline("/jobs"); c.expect("No background jobs"); c.expect("> ")
    c.sendline("/window 32000"); c.expect("Context window"); c.expect("> ")
    c.sendline("/compact"); c.expect("Context"); c.expect("> ")
    c.sendline("/test"); c.expect("Everything pycode needs is supported"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_ask_mode_prompt_and_always(tmp_path, server):
    c, work, home = spawn(tmp_path, server)
    c.expect("> ")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hello-ask"}}]}, {"text": "finished"}]
    c.sendline("go")
    c.expect("feedback"); c.sendline("a")
    c.expect("finished"); c.expect("> ")
    c.sendline("/permissions"); c.expect("allow"); c.expect("session"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_one_shot_prompt(tmp_path, server):
    server.script = [{"text": "one-shot reply"}]
    c, work, home = spawn(tmp_path, server, "-p", "hello", "--mode", "auto")
    c.expect("one-shot reply"); c.expect(pexpect.EOF)


def test_continue_resumes_previous_conversation(tmp_path, server):
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    server.script = [{"text": "apples noted"}]
    c.sendline("remember apples"); c.expect("noted"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)

    c, work, home = spawn(tmp_path, server, "--mode", "auto", "--continue")
    c.expect("Resumed"); c.expect("> ")
    server.script = [{"text": "still here"}]
    c.sendline("what did I say?"); c.expect("still here"); c.expect("> ")
    sent = json.dumps(server.requests[-1]["messages"])
    assert "remember apples" in sent and "what did I say?" in sent
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_continue_with_nothing_saved_starts_fresh(tmp_path, server):
    c, work, home = spawn(tmp_path, server, "--continue")
    c.expect("starting a new one"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_resume_picker_and_noninteractive_refusal(tmp_path, server):
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    server.script = [{"text": "first answer"}]
    c.sendline("first question"); c.expect("first answer"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)

    c, work, home = spawn(tmp_path, server, "--resume")
    c.expect("first question"); c.expect("Resume which")
    c.sendline("1"); c.expect("Resumed"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)

    c, work, home = spawn(tmp_path, server, "--resume", "-p", "hi")
    c.expect("needs a terminal"); c.expect(pexpect.EOF)


def test_todos_memory_and_hash_note(tmp_path, server):
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    c.sendline("/todos"); c.expect("no to-dos"); c.expect("> ")
    server.script = [{"tool_calls": [{"name": "todo_write", "args": {"todos": [{"content": "write code", "status": "in_progress"}]}}]},
                     {"text": "listed"}]
    c.sendline("plan it"); c.expect("write code"); c.expect("listed"); c.expect("> ")
    c.sendline("/todos"); c.expect("write code"); c.expect("> ")
    c.sendline("# prefer tabs"); c.expect("cancels"); c.sendline("p"); c.expect("Added to"); c.expect("> ")
    assert "prefer tabs" in (work / "PYCODE.md").read_text()
    c.sendline("/memory"); c.expect("PYCODE.md"); c.expect("> ")
    (work / "note.txt").write_text("MENTIONED_CONTENT\n")
    server.script = [{"text": "read it"}]
    c.sendline("summarize @note.txt"); c.expect("read it"); c.expect("> ")
    assert "MENTIONED_CONTENT" in json.dumps(server.requests[-1]["messages"])
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_no_session_flag_writes_nothing_and_continue_says_so(tmp_path, server):
    c, work, home = spawn(tmp_path, server, "--mode", "auto", "--no-session")
    c.expect("> ")
    server.script = [{"text": "private chat"}]
    c.sendline("secret stuff"); c.expect("private chat"); c.expect("> ")
    c.sendline("/sessions"); c.expect("turned off"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)
    assert not list((home / ".pycode" / "sessions").glob("*/*.json")) if (home / ".pycode" / "sessions").exists() else True

    c, work, home = spawn(tmp_path, server, "--continue", "--no-session")
    c.expect("turned off"); c.expect("> ")
    c.sendline("/resume"); c.expect("nothing to resume"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_save_sessions_false_in_config(tmp_path, server):
    (tmp_path / "h" / ".pycode").mkdir(parents=True)
    (tmp_path / "h" / ".pycode" / "config.json").write_text(json.dumps({"save_sessions": False}))
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    server.script = [{"text": "hello back"}]
    c.sendline("hello"); c.expect("hello back"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)
    assert not list((home / ".pycode").glob("sessions/*/*.json"))


def test_sessions_clear_through_the_cli(tmp_path, server):
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    server.script = [{"text": "kept for now"}]
    c.sendline("hello"); c.expect("kept for now"); c.expect("> ")
    assert list((home / ".pycode").glob("sessions/*/*.json"))
    c.sendline("/sessions"); c.expect("1 sessions|msgs"); c.expect("> ")
    c.sendline("/sessions clear"); c.expect("Type yes"); c.sendline("no"); c.expect("Nothing was moved"); c.expect("> ")
    assert list((home / ".pycode").glob("sessions/*/*.json"))
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_git_refusal_notice_printed_once(tmp_path, server):
    (tmp_path / "w" / ".git").mkdir(parents=True)          # a .git folder git can't use
    c, work, home = spawn(tmp_path, server)
    c.expect("refused to run"); c.expect("> ")
    c.sendline("/clear"); c.expect("cleared"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)
    assert "refused to run" not in c.before               # not repeated after the start
    assert "safe.directory" not in (work / ".git" / "config").read_text() if (work / ".git" / "config").exists() else True
