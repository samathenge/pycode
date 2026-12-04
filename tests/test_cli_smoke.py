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
