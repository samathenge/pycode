"""End-to-end: run the real CLI in a pseudo-terminal against the fake server."""
import json
import os
import sys

import pytest

pexpect = pytest.importorskip("pexpect")
pytestmark = pytest.mark.skipif(os.name == "nt", reason="pexpect needs a POSIX terminal")


def last_chat(server):
    """The last streaming (chat) request: after a new session's first turn there is also one plain
    title/summary request, which is not streamed."""
    return next(r for r in reversed(server.requests) if r.get("stream"))


def spawn(tmp_path, server, *extra, rich=False):
    home = tmp_path / "h"
    work = tmp_path / "w"
    work.mkdir(exist_ok=True)
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    env.update(HOME=str(home), USERPROFILE=str(home), COLUMNS="200", PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env.pop("CI", None)
    if not rich:
        env["CI"] = "1"           # these tests are about behaviour: keep the plain look (ui_style tests cover rich)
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


# -- slice 2B: hooks, trust, settings fallbacks, custom commands --------------------------------------------------------
def _hook_script(tmp_path, name, code):
    p = tmp_path / name
    p.write_text(code, encoding="utf-8")
    return f'"{sys.executable}" "{p}"'


def _write_settings(path, hooks_cfg):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"hooks": hooks_cfg}))


def test_p_mode_never_runs_untrusted_project_hooks(tmp_path, server):
    marker = tmp_path / "marker.txt"
    cmd = _hook_script(tmp_path, "m.py", f"open({str(marker)!r}, 'a').write('ran')")
    (tmp_path / "w").mkdir()
    _write_settings(tmp_path / "w" / ".pycode" / "settings.json", {"UserPromptSubmit": [{"hooks": [{"command": cmd}]}]})
    server.script = [{"text": "answer from model"}]
    c, work, home = spawn(tmp_path, server, "-p", "hello")
    c.expect("answer from model"); c.expect(pexpect.EOF)
    out = " ".join(c.before.split()) if c.before else ""
    assert not marker.exists()
    c2, *_ = spawn(tmp_path, server, "-p", "hello")          # the notice is printed before the answer
    server.script = [{"text": "again"}]
    c2.expect("isn't trusted"); c2.expect(pexpect.EOF)


def test_interactive_trust_prompt_is_asked_once_and_remembered(tmp_path, server):
    marker = tmp_path / "marker.txt"
    cmd = _hook_script(tmp_path, "m.py", f"open({str(marker)!r}, 'a').write('x')")
    (tmp_path / "w").mkdir()
    _write_settings(tmp_path / "w" / ".claude" / "settings.json", {"UserPromptSubmit": [{"hooks": [{"command": cmd}]}]})
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("can run code or skip"); c.expect("Trust and run"); c.sendline("y"); c.expect("> ")
    server.script = [{"text": "first reply"}]
    c.sendline("hi"); c.expect("first reply"); c.expect("> ")
    assert marker.read_text() == "x"
    assert "trusted_projects" in (home / ".pycode" / "config.json").read_text()
    c.sendline("/exit"); c.expect(pexpect.EOF)

    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    assert "Trust and run" not in c.before                    # remembered: no second prompt
    server.script = [{"text": "second reply"}]
    c.sendline("hi again"); c.expect("second reply"); c.expect("> ")
    assert marker.read_text() == "xx"
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_declining_the_trust_prompt_keeps_hooks_off_and_asks_again_next_time(tmp_path, server):
    marker = tmp_path / "marker.txt"
    cmd = _hook_script(tmp_path, "m.py", f"open({str(marker)!r}, 'a').write('x')")
    (tmp_path / "w").mkdir()
    _write_settings(tmp_path / "w" / ".pycode" / "settings.json", {"UserPromptSubmit": [{"hooks": [{"command": cmd}]}]})
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("Trust and run"); c.sendline("n"); c.expect("> ")
    server.script = [{"text": "reply"}]
    c.sendline("hi"); c.expect("reply"); c.expect("> ")
    c.sendline("/hooks"); c.expect("untrusted"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)
    assert not marker.exists()
    c, work, home = spawn(tmp_path, server)
    c.expect("Trust and run"); c.sendline("n"); c.expect("> "); c.sendline("/exit"); c.expect(pexpect.EOF)


def test_user_level_hooks_run_in_p_mode_in_the_documented_order(tmp_path, server):
    log = tmp_path / "events.log"
    mk = lambda ev: {"hooks": [{"command": _hook_script(tmp_path, f"{ev}.py", f"import sys, json; d = json.load(sys.stdin); open({str(log)!r}, 'a').write(d['hook_event_name'] + '\\n')")}]}
    (tmp_path / "h" / ".pycode").mkdir(parents=True)
    (tmp_path / "h" / ".pycode" / "config.json").write_text(json.dumps(
        {"hooks": {ev: [mk(ev)] for ev in ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd")}}))
    server.script = [{"text": "ok then"}]
    c, work, home = spawn(tmp_path, server, "--mode", "auto", "-p", "hello")
    c.expect("ok then"); c.expect(pexpect.EOF)
    assert log.read_text().split() == ["SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"]


def test_session_end_hook_runs_when_the_repl_exits(tmp_path, server):
    log = tmp_path / "events.log"
    cmd = _hook_script(tmp_path, "end.py", f"import sys, json; d = json.load(sys.stdin); open({str(log)!r}, 'a').write(d['hook_event_name'] + ':' + d['reason'] + '\\n')")
    (tmp_path / "h" / ".pycode").mkdir(parents=True)
    (tmp_path / "h" / ".pycode" / "config.json").write_text(json.dumps({"hooks": {"SessionEnd": [{"hooks": [{"command": cmd}]}]}}))
    c, work, home = spawn(tmp_path, server)
    c.expect("> "); c.sendline("/exit"); c.expect(pexpect.EOF)
    assert log.read_text().strip() == "SessionEnd:exit"


def test_claude_project_allow_rules_are_inactive_until_trusted(tmp_path, server):
    (tmp_path / "w" / ".claude").mkdir(parents=True)
    (tmp_path / "w" / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(python*)", "Read"]}, "model": "x"}))
    c, work, home = spawn(tmp_path, server)
    c.expect("Allow rules"); c.expect("Trust and run"); c.sendline("n"); c.expect("inactive because this folder isn't trusted"); c.expect("> ")
    c.sendline("/permissions"); c.expect("Read"); c.expect("inactive: project not trusted"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)
    assert not (work / ".pycode").exists()                     # nothing written
    c, work, home = spawn(tmp_path, server)                    # declined: asked again next time
    c.expect("Trust and run"); c.sendline("y"); c.expect("> ")
    c.sendline("/permissions"); c.expect("Read"); c.expect("> ")
    assert "inactive" not in c.before
    c.sendline("/exit"); c.expect(pexpect.EOF)
    c, work, home = spawn(tmp_path, server)                    # trusted: no prompt
    c.expect("> ")
    assert "Trust and run" not in c.before
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_p_mode_never_trusts_project_allow_rules(tmp_path, server):
    (tmp_path / "w" / ".pycode").mkdir(parents=True)
    (tmp_path / "w" / ".pycode" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["bash"]}}))
    server.script = [{"text": "answer"}]
    c, work, home = spawn(tmp_path, server, "-p", "hello")
    c.expect("can't ask without a terminal"); c.expect("answer"); c.expect(pexpect.EOF)
    cfg = home / ".pycode" / "config.json"
    assert not cfg.exists() or "trusted_projects" not in cfg.read_text()


def test_one_combined_trust_prompt_for_hooks_and_allow_rules(tmp_path, server):
    marker = tmp_path / "marker.txt"
    cmd = _hook_script(tmp_path, "m.py", f"open({str(marker)!r}, 'a').write('x')")
    (tmp_path / "w" / ".claude").mkdir(parents=True)
    _write_settings(tmp_path / "w" / ".claude" / "settings.json", {"UserPromptSubmit": [{"hooks": [{"command": cmd}]}]})
    (tmp_path / "w" / ".pycode").mkdir(parents=True)
    (tmp_path / "w" / ".pycode" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["read_file"]}}))
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("Trust and run"); c.sendline("y"); c.expect("> ")
    assert c.before.count("Trust and run") == 0 and "Hooks (" not in c.before and "Allow rules" not in c.before     # listed before the one question
    cfg = json.loads((home / ".pycode" / "config.json").read_text())
    entry = list(cfg["trusted_projects"].values())[0]
    assert set(entry) == {"hooks", "permissions"}
    server.script = [{"text": "ok"}]
    c.sendline("hi"); c.expect("ok"); c.expect("> ")
    assert marker.read_text() == "x"
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_malformed_settings_file_warns_once_and_the_rest_still_work(tmp_path, server):
    (tmp_path / "w" / ".claude").mkdir(parents=True)
    (tmp_path / "w" / ".claude" / "settings.json").write_text("{broken")
    (tmp_path / "w" / ".pycode").mkdir()
    (tmp_path / "w" / ".pycode" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["read_file"]}}))
    c, work, home = spawn(tmp_path, server)
    c.expect("Trust and run"); c.sendline("y"); c.expect("not valid JSON"); c.expect("> ")
    c.sendline("/permissions"); c.expect("read_file"); c.expect("> ")
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_custom_command_through_the_real_cli(tmp_path, server):
    (tmp_path / "w" / ".pycode" / "commands").mkdir(parents=True)
    (tmp_path / "w" / ".pycode" / "commands" / "greet.md").write_text("---\ndescription: Say hi\n---\nGreet $ARGUMENTS warmly")
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    c.sendline("/commands"); c.expect("Say hi"); c.expect("> ")
    server.script = [{"text": "hello there"}]
    c.sendline("/greet Ada Lovelace"); c.expect("hello there"); c.expect("> ")
    assert "Greet Ada Lovelace warmly" in json.dumps(server.requests[-1]["messages"])
    c.sendline("/exit"); c.expect(pexpect.EOF)


# -- slice 2B part 2a: subagents --------------------------------------------------------------------------------------------------
def test_agents_command_and_a_task_run_through_the_real_cli(tmp_path, server):
    (tmp_path / "w" / ".pycode" / "agents").mkdir(parents=True)
    (tmp_path / "w" / ".pycode" / "agents" / "scout.md").write_text("---\ndescription: Scouts files\ntools: read_file, grep\n---\nYou scout.")
    (tmp_path / "w" / "hello.txt").write_text("hi there\n")
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> ")
    c.sendline("/agents"); c.expect("scout"); c.expect("Scouts files"); c.expect("ready"); c.expect("> ")
    server.script = [{"tool_calls": [{"name": "task", "args": {"description": "look", "prompt": "read hello.txt", "agent": "scout"}}]},
                     {"tool_calls": [{"name": "read_file", "args": {"path": "hello.txt"}}]}, {"text": "SUBREPORT it says hi"}, {"text": "parent summary"}]
    c.sendline("scout the file"); c.expect("subagent 'scout' started"); c.expect("subagent 'scout': read_file"); c.expect("parent summary"); c.expect("> ")
    assert "SUBREPORT" not in c.before                                  # the subagent's own text is not streamed
    assert "SUBREPORT it says hi" in json.dumps(last_chat(server)["messages"])
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_p_mode_subagent_runs_and_a_project_agent_with_tools_is_declined(tmp_path, server):
    (tmp_path / "w" / ".pycode" / "agents").mkdir(parents=True)
    (tmp_path / "w" / ".pycode" / "agents" / "builder.md").write_text("---\ntools: bash\n---\nYou build.")
    server.script = [{"tool_calls": [{"name": "task", "args": {"description": "a", "prompt": "p"}}]}, {"text": "explored"}, {"text": "first done"}]
    c, work, home = spawn(tmp_path, server, "--mode", "auto", "-p", "go")
    c.expect("first done"); c.expect(pexpect.EOF)
    assert "explored" in json.dumps(last_chat(server)["messages"])
    server.script = [{"tool_calls": [{"name": "task", "args": {"description": "a", "prompt": "p", "agent": "builder"}}]}, {"text": "gave up"}]
    c, work, home = spawn(tmp_path, server, "--mode", "auto", "-p", "go")
    c.expect("gave up"); c.expect(pexpect.EOF)
    assert "did not allow the agent 'builder'" in json.dumps(last_chat(server)["messages"])
    # first run: 3 chat requests + 1 title/summary request, second: 2 + 1 (no subagent request)
    assert len(server.requests) == 7


# -- slice 2B part 2b: web tools ---------------------------------------------------------------------------------------------------------
def test_web_fetch_through_the_real_cli_needs_the_local_flag_for_a_local_server(tmp_path, server, site):
    site.add("/page", "<html><head><title>Local page</title></head><body><h1>Hello web</h1><p>Some body text.</p></body></html>")
    script = [{"tool_calls": [{"name": "web_fetch", "args": {"url": site.url("/page")}}]}, {"text": "fetched it"}]
    server.script = list(script)
    c, work, home = spawn(tmp_path, server, "--mode", "auto")
    c.expect("> "); c.sendline("read the page"); c.expect("fetched it"); c.expect("> ")
    assert "Refusing to fetch" in json.dumps(last_chat(server)["messages"]) and site.requests == []
    c.sendline("/exit"); c.expect(pexpect.EOF)

    server.script = list(script)
    c, work, home = spawn(tmp_path, server, "--mode", "auto", "--allow-local-web")
    c.expect("> "); c.sendline("read the page"); c.expect("fetched it"); c.expect("> ")
    sent = json.dumps(last_chat(server)["messages"])
    assert "# Hello web" in sent and "Some body text." in sent and "[untrusted web content from" in sent and "[end untrusted content]" in sent
    assert len(site.requests) == 1 and site.requests[0]["headers"]["user-agent"].startswith("pycode/")
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_web_fetch_asks_first_in_ask_mode_and_shows_the_domain(tmp_path, server, site):
    site.add("/page", "<p>ok</p>")
    server.script = [{"tool_calls": [{"name": "web_fetch", "args": {"url": site.url("/page")}}]}, {"text": "done"}]
    c, work, home = spawn(tmp_path, server, "--mode", "ask", "--allow-local-web")
    c.expect("> "); c.sendline("read it")
    c.expect("Fetch http://127.0.0.1"); c.expect("host: 127.0.0.1"); c.expect("Allow"); c.sendline("n"); c.expect("done"); c.expect("> ")
    assert site.requests == []
    c.sendline("/exit"); c.expect(pexpect.EOF)


def test_search_key_is_hidden_and_never_echoed(tmp_path, server):
    key = "sk-HIDDEN-KEY-98765"
    c, work, home = spawn(tmp_path, server)
    c.expect("> ")
    c.sendline("/search"); c.expect("not set up"); c.expect("> ")
    c.sendline("/search backend brave"); c.expect("Search backend set to brave"); c.expect("> ")
    c.sendline("/search key"); c.expect("typing is hidden"); c.sendline(key); c.expect("Saved the brave key"); c.expect("> ")
    assert key not in c.before
    c.sendline("/search"); c.expect("API key: set"); c.expect("> ")
    assert key not in c.before
    c.sendline("/exit"); c.expect(pexpect.EOF)
    cfg = home / ".pycode" / "config.json"
    assert json.loads(cfg.read_text())["search"]["brave"]["api_key"] == key and oct(cfg.stat().st_mode & 0o777) == "0o600"
    assert not (work / ".pycode").exists()


def test_help_lists_the_web_flag_and_search_command(tmp_path, server):
    c, work, home = spawn(tmp_path, server, "--help")
    c.expect("--allow-local-web"); c.expect(pexpect.EOF)


def test_rich_look_in_a_real_terminal(tmp_path, server):
    server.script = [{"text": "Running it.", "tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]}, {"text": "all finished"}]
    c, _work, _home = spawn(tmp_path, server, "--mode", "auto", rich=True)
    c.expect("\u203a")
    c.sendline("make hello")
    c.expect("\u2713"); c.expect("all finished"); c.expect("1 step"); c.expect("\u203a")
    c.sendline("/last"); c.expect("exit code 0"); c.expect("\u203a")
    c.sendline("/exit"); c.expect(pexpect.EOF)
