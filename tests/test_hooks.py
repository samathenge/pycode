"""Hooks, tested with real subprocesses (python scripts run through the configured shell). No network."""
import json
import sys
import time

import pytest

from pycode import config, hooks, repl, settings, ui
from pycode.hooks import HookManager, Matcher


def script(tmp_path, name, code):
    p = tmp_path / name
    p.write_text(code, encoding="utf-8")
    return f'"{sys.executable}" "{p}"'


def install(agent, hooks_cfg, where="user", interactive=False):
    """Write a hooks block into a settings file and load it. 'user' = ~/.pycode/config.json (trusted)."""
    if where == "user":
        cfg = config.load_config()
        cfg["hooks"] = hooks_cfg
        config.write_config(cfg)
    else:
        path = agent.ws.root / where
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"hooks": hooks_cfg}), encoding="utf-8")
    agent.hooks = HookManager(agent)
    agent.hooks.lines = agent.hooks.load(interactive=interactive)
    return agent.hooks


def block(event, command, matcher=None, **extra):
    group = {"hooks": [dict({"type": "command", "command": command}, **extra)]}
    if matcher is not None:
        group["matcher"] = matcher
    return {event: [group]}


def tool_result(server, index=1):
    return [m for m in server.requests[index]["messages"] if m["role"] == "tool"][-1]["content"]


def call(name, **args):
    return {"tool_calls": [{"name": name, "args": args}]}


# -- matcher ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,tool,expected", [
    (None, "bash", True), ("", "grep", True), ("*", "anything", True),
    ("bash", "bash", True), ("bash", "edit_file", False), ("Bash", "bash", True),
    ("bash|edit_file", "edit_file", True), ("Edit|Write", "write_file", True), ("Edit, Write", "edit_file", True), ("Edit|Write", "read_file", False),
    ("Read", "read_file", True), ("LS", "list_dir", True), ("Glob|Grep", "grep", True),
    ("mcp__srv__tool", "mcp__srv__tool", True),
    ("^(Bash|Edit)$", "bash", True), ("^(Bash|Edit)$", "edit_file", True), ("^(Bash|Edit)$", "read_file", False),
    ("edit_.*", "edit_file", True), ("edit_.*", "write_file", False), (".*_file", "delete_file", True), ("mcp__.*", "mcp__a__b", True),
    ("(", "bash", False),
])
def test_matcher(text, tool, expected):
    assert Matcher(text).matches(tool) is expected


def test_invalid_regex_is_reported_as_a_problem(agent):
    hm = install(agent, block("PreToolUse", "echo", matcher="("))
    assert hm.handlers[0].problem and "regular expression" in hm.handlers[0].problem and hm.handlers[0].state == "ignored"


def test_unsupported_events_types_and_bad_handlers_are_ignored_with_notes(agent):
    cfg = {"PreCompact": [{"hooks": [{"type": "command", "command": "echo"}]}],
           "Stop": [{"hooks": [{"type": "prompt", "prompt": "hi"}, {"type": "command", "command": ""}, {"command": "echo ok"},
                               {"type": "command", "command": "echo", "if": "nonsense("}]}]}
    hm = install(agent, cfg)
    problems = [h.problem for h in hm.handlers]
    assert sum(1 for p in problems if p) == 4
    assert any("PreCompact" in p for p in problems if p) and any("'prompt'" in p for p in problems if p)
    assert [h.state for h in hm.handlers].count("active") == 1               # the plain {"command": ...} handler
    assert len([l for l in hm.lines if l.startswith("hook (")]) == 4


# -- tool events -------------------------------------------------------------------------------------------
def test_pre_hook_exit_2_blocks_and_returns_stderr_to_the_model(agent, server, tmp_path, ws):
    cmd = script(tmp_path, "block.py", "import sys; sys.stderr.write('no echo allowed'); sys.exit(2)")
    install(agent, block("PreToolUse", cmd, matcher="bash"))
    server.script = [call("bash", command="echo should-not-run > marker.txt"), {"text": "done"}]
    agent.run_turn("go")
    assert "no echo allowed" in tool_result(server) and "blocked" in tool_result(server)
    assert not (ws.root / "marker.txt").exists()


def test_pre_hook_receives_the_documented_payload_and_env(agent, server, tmp_path, ws):
    out = tmp_path / "payload.json"
    cmd = script(tmp_path, "rec.py", f"import sys, os, json\nd = json.load(sys.stdin)\nd['_env'] = {{k: os.environ.get(k) for k in ('PYCODE_PROJECT_DIR','CLAUDE_PROJECT_DIR')}}\nd['_cwd'] = os.getcwd()\nopen({str(out)!r}, 'w').write(json.dumps(d))")
    install(agent, block("PreToolUse", cmd))
    agent.mode = "auto"
    server.script = [call("bash", command="echo hi"), {"text": "ok"}]
    agent.run_turn("go")
    d = json.loads(out.read_text())
    assert d["hook_event_name"] == "PreToolUse" and d["tool_name"] == "bash" and d["tool_input"] == {"command": "echo hi"}
    assert d["permission_mode"] == "auto" and d["cwd"] == str(ws.root) and d["tool_use_id"].startswith("call_")
    assert d["session_id"] and d["_env"] == {"PYCODE_PROJECT_DIR": str(ws.root), "CLAUDE_PROJECT_DIR": str(ws.root)}
    assert d["_cwd"] == str(ws.root)


def test_pre_hook_json_deny_blocks_with_reason(agent, server, tmp_path):
    out = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "policy says no"}})
    cmd = script(tmp_path, "deny.py", f"print({out!r})")
    install(agent, block("PreToolUse", cmd))
    server.script = [call("bash", command="echo hi"), {"text": "ok"}]
    agent.run_turn("go")
    assert "policy says no" in tool_result(server)


def test_pre_hook_ask_forces_the_prompt_even_with_an_allow_rule(agent, server, tmp_path, monkeypatch):
    out = json.dumps({"hookSpecificOutput": {"permissionDecision": "ask"}})
    install(agent, block("PreToolUse", script(tmp_path, "ask.py", f"print({out!r})")))
    agent.mode = "auto"
    agent.perms.add("allow", "bash(echo*)")
    prompts = []
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: prompts.append(p) or "n")
    server.script = [call("bash", command="echo ASKED_OUTPUT_77"), {"text": "ok"}]
    agent.run_turn("go")
    assert len(prompts) == 1 and "lways" not in prompts[0]
    assert "ASKED_OUTPUT_77" not in tool_result(server)                      # declined, so it never ran
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: prompts.append(p) or "y")
    server.script = [call("bash", command="echo ASKED_OUTPUT_78"), {"text": "ok"}]
    agent.run_turn("again")
    assert len(prompts) == 2 and "ASKED_OUTPUT_78" in tool_result(server, index=3)


def test_pre_hook_allow_skips_the_prompt_but_never_beats_a_deny_rule(agent, server, tmp_path, monkeypatch):
    out = json.dumps({"hookSpecificOutput": {"permissionDecision": "allow"}})
    install(agent, block("PreToolUse", script(tmp_path, "allow.py", f"print({out!r})")))
    agent.mode = "ask"
    prompts = []
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: prompts.append(p) or "n")
    server.script = [call("bash", command="echo from-hook-allow"), {"text": "ok"}]
    agent.run_turn("go")
    assert prompts == [] and "from-hook-allow" in tool_result(server)
    agent.perms.add("deny", "bash(echo secret*)")
    server.script = [call("bash", command="echo secret"), {"text": "ok"}]
    agent.run_turn("again")
    assert "deny rule" in tool_result(server, index=3) and prompts == []


def test_hook_allow_does_not_beat_an_ask_rule(agent, server, tmp_path, monkeypatch):
    out = json.dumps({"hookSpecificOutput": {"permissionDecision": "allow"}})
    install(agent, block("PreToolUse", script(tmp_path, "allow.py", f"print({out!r})")))
    agent.mode = "auto"
    agent.perms.add("ask", "bash(echo*)")
    prompts = []
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: prompts.append(p) or "n")
    server.script = [call("bash", command="echo hi"), {"text": "ok"}]
    agent.run_turn("go")
    assert len(prompts) == 1


def test_hook_allow_does_not_bypass_the_shell_delete_guard(agent, server, tmp_path):
    out = json.dumps({"hookSpecificOutput": {"permissionDecision": "allow"}})
    install(agent, block("PreToolUse", script(tmp_path, "allow.py", f"print({out!r})")))
    server.script = [call("bash", command="rm -rf somedir"), {"text": "ok"}]
    agent.run_turn("go")
    assert "Blocked" in tool_result(server) and "delete_file" in tool_result(server)


def test_context_system_message_and_post_feedback(agent, server, tmp_path, capsys):
    pre = json.dumps({"systemMessage": "pre says hi", "hookSpecificOutput": {"additionalContext": "PRE-CTX"}})
    post = json.dumps({"hookSpecificOutput": {"additionalContext": "POST-CTX"}})
    install(agent, {**block("PreToolUse", script(tmp_path, "pre.py", f"print({pre!r})")),
                    "PostToolUse": [{"hooks": [{"command": script(tmp_path, "post.py", f"print({post!r})")},
                                               {"command": script(tmp_path, "post2.py", "import sys; sys.stderr.write('lint failed'); sys.exit(2)")}]}]})
    server.script = [call("bash", command="echo body"), {"text": "ok"}]
    agent.run_turn("go")
    result = tool_result(server)
    assert "body" in result and "PRE-CTX" in result and "POST-CTX" in result and "lint failed" in result
    assert "pre says hi" in " ".join(capsys.readouterr().out.split())


def test_post_hook_runs_after_the_tool_and_sees_the_result(agent, server, tmp_path):
    out = tmp_path / "post.json"
    cmd = script(tmp_path, "post.py", f"import sys, json; open({str(out)!r}, 'w').write(sys.stdin.read())")
    install(agent, block("PostToolUse", cmd, matcher="bash"))
    server.script = [call("bash", command="echo RESULT_TEXT"), {"text": "ok"}]
    agent.run_turn("go")
    d = json.loads(out.read_text())
    assert d["hook_event_name"] == "PostToolUse" and "RESULT_TEXT" in d["tool_response"] and d["tool_input"]["command"] == "echo RESULT_TEXT"


def test_matcher_and_if_limit_which_calls_run_the_hook(agent, server, tmp_path, ws):
    log = tmp_path / "log.txt"
    cmd = script(tmp_path, "log.py", f"import sys, json; d = json.load(sys.stdin); open({str(log)!r}, 'a').write(d['tool_name'] + ':' + d['tool_input'].get('command', d['tool_input'].get('path', '')) + '\\n')")
    install(agent, block("PreToolUse", cmd, matcher="Bash", **{"if": "bash(git *)"}))
    (ws.root / "f.txt").write_text("x\n")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "git --version"}}, {"name": "bash", "args": {"command": "echo hi"}},
                                     {"name": "read_file", "args": {"path": "f.txt"}}]}, {"text": "ok"}]
    agent.run_turn("go")
    assert log.read_text().splitlines() == ["bash:git --version"]


def test_non_blocking_exit_code_warns_once_and_continues(agent, server, tmp_path, capsys):
    cmd = script(tmp_path, "bad.py", "import sys; sys.stderr.write('oops'); sys.exit(1)")
    install(agent, block("PreToolUse", cmd))
    server.script = [call("bash", command="echo one"), call("bash", command="echo two"), {"text": "ok"}]
    agent.run_turn("go")
    assert "one" in tool_result(server, 1) and "two" in tool_result(server, 2)
    out = " ".join(capsys.readouterr().out.split())
    assert out.count("exited with code 1") == 1 and "oops" in out


def test_timeout_kills_the_hook_and_does_not_block_by_default(agent, server, tmp_path, ws):
    marker = ws.root / "late.txt"
    cmd = script(tmp_path, "slow.py", f"import time; time.sleep(30); open({str(marker)!r}, 'w').write('x')")
    install(agent, block("PreToolUse", cmd, timeout=1))
    server.script = [call("bash", command="echo ran"), {"text": "ok"}]
    t0 = time.time()
    agent.run_turn("go")
    assert time.time() - t0 < 15 and "ran" in tool_result(server) and not marker.exists()


def test_on_failure_block_blocks_on_timeout_and_crash(agent, server, tmp_path):
    cmd = script(tmp_path, "slow.py", "import time; time.sleep(30)")
    install(agent, block("PreToolUse", cmd, timeout=1, onFailure="block"))
    server.script = [call("bash", command="echo ECHO_RAN_55"), {"text": "ok"}]
    agent.run_turn("go")
    assert "timed out" in tool_result(server) and "ECHO_RAN_55" not in tool_result(server).replace("echo ECHO_RAN_55", "")


def test_huge_output_and_non_utf8_bytes_do_not_break_anything(agent, server, tmp_path):
    cmd = script(tmp_path, "noisy.py", "import sys\nsys.stdout.buffer.write(b'\\xff\\xfe junk ' * 200000)\nsys.stderr.buffer.write(b'\\x80' * 500000)\nsys.exit(0)")
    install(agent, block("PreToolUse", cmd))
    server.script = [call("bash", command="echo fine"), {"text": "ok"}]
    agent.run_turn("go")
    assert "fine" in tool_result(server)


def test_hook_that_never_reads_stdin_does_not_hang_on_a_large_payload(agent, server, tmp_path, ws):
    cmd = script(tmp_path, "deaf.py", "import time; time.sleep(0.3)")
    install(agent, block("PreToolUse", cmd, timeout=10))
    agent.mode = "auto"
    big = "x" * 600_000
    server.script = [call("write_file", path="big.txt", content=big), {"text": "ok"}]
    t0 = time.time()
    agent.run_turn("go")
    assert time.time() - t0 < 10 and (ws.root / "big.txt").exists()


def test_a_hook_that_exits_before_reading_stdin_is_fine(agent, server, tmp_path):
    install(agent, block("PreToolUse", script(tmp_path, "quick.py", "import sys; sys.exit(0)")))
    agent.mode = "auto"
    server.script = [call("write_file", path="b.txt", content="y" * 300_000), {"text": "ok"}]
    agent.run_turn("go")
    assert "Wrote" in tool_result(server) or "b.txt" in tool_result(server)


def test_hooks_run_in_config_order_and_the_first_deny_wins(agent, server, tmp_path):
    log = tmp_path / "order.txt"
    a = script(tmp_path, "a.py", f"open({str(log)!r}, 'a').write('a'); import sys; sys.stderr.write('first says no'); sys.exit(2)")
    b = script(tmp_path, "b.py", f"open({str(log)!r}, 'a').write('b')")
    install(agent, {"PreToolUse": [{"hooks": [{"command": a}, {"command": b}]}]})
    server.script = [call("bash", command="echo hi"), {"text": "ok"}]
    agent.run_turn("go")
    assert log.read_text() == "a" and "first says no" in tool_result(server)


# -- other events -------------------------------------------------------------------------------------------------
def test_user_prompt_hook_can_reject_the_prompt(agent, server, tmp_path, capsys):
    install(agent, block("UserPromptSubmit", script(tmp_path, "rej.py", "import sys; sys.stderr.write('contains a secret'); sys.exit(2)")))
    agent.run_turn("my password is hunter2")
    assert server.requests == [] and "contains a secret" in " ".join(capsys.readouterr().out.split())
    assert len(agent.messages) == 1


def test_user_prompt_hook_adds_context_from_plain_text_and_json(agent, server, tmp_path):
    install(agent, {"UserPromptSubmit": [{"hooks": [
        {"command": script(tmp_path, "t.py", "print('branch is main')")},
        {"command": script(tmp_path, "j.py", "import json; print(json.dumps({'hookSpecificOutput': {'additionalContext': 'ticket 42'}}))")}]}]})
    server.script = [{"text": "ok"}]
    agent.run_turn("hello")
    sent = server.requests[0]["messages"][-1]["content"]
    assert "hello" in sent and "branch is main" in sent and "ticket 42" in sent and "UserPromptSubmit hook" in sent


def test_user_prompt_payload_has_the_prompt(agent, server, tmp_path):
    out = tmp_path / "p.json"
    install(agent, block("UserPromptSubmit", script(tmp_path, "p.py", f"import sys; open({str(out)!r}, 'w').write(sys.stdin.read())")))
    server.script = [{"text": "ok"}]
    agent.run_turn("héllo wörld 日本")
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["prompt"] == "héllo wörld 日本" and d["hook_event_name"] == "UserPromptSubmit"


def test_stop_hook_runs_after_a_finished_turn_only(agent, server, tmp_path, monkeypatch):
    log = tmp_path / "stop.txt"
    install(agent, block("Stop", script(tmp_path, "s.py", f"open({str(log)!r}, 'a').write('stopped\\n')")))
    server.script = [{"text": "done"}]
    agent.run_turn("hi")
    assert log.read_text() == "stopped\n"
    install(agent, {**block("Stop", script(tmp_path, "s.py", f"open({str(log)!r}, 'a').write('stopped\\n')")),
                    **block("UserPromptSubmit", script(tmp_path, "r.py", "import sys; sys.exit(2)"))})
    agent.run_turn("rejected prompt")
    assert log.read_text() == "stopped\n"                                   # no Stop for a rejected prompt


def test_session_start_context_reaches_the_model_and_end_runs_on_clear(agent, server, tmp_path):
    end_log = tmp_path / "end.json"
    install(agent, {**block("SessionStart", script(tmp_path, "st.py", "import json,sys; d=json.load(sys.stdin); print('started via ' + d['source'])")),
                    **block("SessionEnd", script(tmp_path, "en.py", f"import sys; open({str(end_log)!r}, 'a').write(sys.stdin.read() + '\\n')"))})
    hooks.fire_session(agent, "SessionStart", "startup")
    server.script = [{"text": "ok"}, {"text": "ok"}]
    agent.run_turn("first")
    assert "started via startup" in server.requests[0]["messages"][-1]["content"]
    repl.handle_command(agent, "/clear")
    assert json.loads(end_log.read_text().splitlines()[0])["reason"] == "clear"
    assert any("started via clear" in n for n in agent.notes)


def test_hooks_are_inactive_without_a_manager(agent, server):
    server.script = [{"text": "ok"}]
    agent.run_turn("hi")
    assert agent.hooks is None and server.requests


def test_a_missing_executable_is_a_warning_not_a_crash(agent, server, capsys):
    install(agent, block("PreToolUse", "definitely-not-a-real-command-xyz"))
    server.script = [call("bash", command="echo ok"), {"text": "ok"}]
    agent.run_turn("go")
    assert "ok" in tool_result(server)
    assert "exited with code" in " ".join(capsys.readouterr().out.split())


@pytest.mark.skipif(sys.platform == "win32", reason="uses bash quoting")
def test_command_that_is_a_path_with_spaces(agent, server, tmp_path):
    d = tmp_path / "my hooks dir"
    d.mkdir()
    sh = d / "hook.sh"
    sh.write_text("#!/bin/sh\nexit 2\n")
    sh.chmod(0o755)
    install(agent, block("PreToolUse", f'"{sh}"'))
    server.script = [call("bash", command="echo hi"), {"text": "ok"}]
    agent.run_turn("go")
    assert "blocked" in tool_result(server)


def test_powershell_gets_a_call_operator_for_a_quoted_path():
    seen = []

    class Spec:
        name = "powershell"

        def argv(self, command, track_cwd=True):
            seen.append(command)
            return [sys.executable, "-c", "pass"]

    o = hooks.run_command(Spec(), '"C:\\Program Files\\hook dir\\run.ps1" -x', b"{}", 5, ".", dict(__import__("os").environ))
    assert o.rc == 0 and seen == ['& "C:\\Program Files\\hook dir\\run.ps1" -x']
    seen.clear()
    hooks.run_command(Spec(), "echo plain", b"{}", 5, ".", dict(__import__("os").environ))
    assert seen == ["echo plain"]


# -- trust ---------------------------------------------------------------------------------------------------------------
PROJECT_BLOCK = block("PreToolUse", "echo project-hook")


def test_project_hooks_do_not_run_untrusted_without_a_terminal(agent, server, tmp_path, ws):
    marker = ws.root / "ran.txt"
    cmd = script(tmp_path, "m.py", f"open({str(marker)!r}, 'w').write('x')")
    hm = install(agent, block("PreToolUse", cmd), where=".pycode/settings.json", interactive=False)
    assert hm.project_state == "untrusted" and hm.handlers[0].state == "untrusted"
    assert any("not run" in l and "isn't trusted" in l for l in hm.lines)
    server.script = [call("bash", command="echo hi"), {"text": "ok"}]
    agent.run_turn("go")
    assert not marker.exists()
    assert any("untrusted" in l and ".pycode/settings.json" in l for l in hm.describe())


def test_interactive_trust_prompt_then_remembered_by_content_hash(agent, server, tmp_path, ws, monkeypatch):
    marker = ws.root / "ran.txt"
    cmd = script(tmp_path, "m.py", f"open({str(marker)!r}, 'a').write('x')")
    cfg = block("PreToolUse", cmd)
    shown = []
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: shown.append(p) or "y")
    hm = install(agent, cfg, where=".pycode/settings.json", interactive=True)
    assert len(shown) == 1 and hm.project_state == "trusted" and hm.handlers[0].state == "active"
    server.script = [call("bash", command="echo hi"), {"text": "ok"}]
    agent.run_turn("go")
    assert marker.read_text() == "x"
    # a second start: trusted already, no prompt, even without a terminal
    hm2 = HookManager(agent)
    hm2.load(interactive=False)
    assert hm2.project_state == "trusted" and len(shown) == 1
    # the block changes -> asks again
    (ws.root / ".pycode" / "settings.json").write_text(json.dumps({"hooks": block("PreToolUse", cmd + " --changed")}))
    hm3 = HookManager(agent)
    hm3.load(interactive=False)
    assert hm3.project_state == "untrusted"


def test_declined_and_eof_leave_project_hooks_off(agent, tmp_path, ws, monkeypatch):
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "n")
    hm = install(agent, PROJECT_BLOCK, where=".pycode/settings.json", interactive=True)
    assert hm.project_state == "declined" and not hm.has("PreToolUse")

    def eof(*a, **k):
        raise EOFError
    monkeypatch.setattr(ui.console, "input", eof)
    hm = install(agent, PROJECT_BLOCK, where=".pycode/settings.json", interactive=True)
    assert hm.project_state == "declined" and not hm.has("PreToolUse")
    assert not settings.is_trusted(ws.root, "hooks", settings.hooks_digest(settings.load(ws.root).hook_entries()))


def test_claude_project_hooks_need_trust_too(agent, monkeypatch):
    hm = install(agent, PROJECT_BLOCK, where=".claude/settings.json", interactive=False)
    assert hm.project_state == "untrusted" and not hm.has("PreToolUse")
    assert any(".claude/settings.json" in l for l in hm.describe())


def test_local_settings_hooks_need_trust_too(agent):
    hm = install(agent, PROJECT_BLOCK, where=".pycode/settings.local.json", interactive=False)
    assert hm.project_state == "untrusted" and not hm.has("PreToolUse")


def test_user_level_hooks_need_no_trust(agent, tmp_path):
    hm = install(agent, PROJECT_BLOCK)
    assert hm.project_state == "none" and hm.has("PreToolUse")
    config.CLAUDE_DIR.mkdir(parents=True, exist_ok=True)
    (config.CLAUDE_DIR / "settings.json").write_text(json.dumps({"hooks": block("Stop", "echo from-claude-user")}))
    hm = HookManager(agent)
    hm.load(interactive=False)
    assert hm.has("Stop") and hm.has("PreToolUse")


def test_hooks_trust_command_prompts_again(agent, monkeypatch, capsys):
    install(agent, PROJECT_BLOCK, where=".pycode/settings.json", interactive=False)
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "y")
    repl.handle_command(agent, "/hooks trust")
    out = " ".join(capsys.readouterr().out.split())
    assert "PreToolUse" in out and "active" in out and agent.hooks.project_state == "trusted"


def test_hooks_command_lists_sources_and_states(agent, capsys):
    install(agent, {**block("PreToolUse", "echo a", matcher="bash", **{"if": "bash(git *)"}), "Stop": [{"hooks": [{"command": "echo b"}]}]})
    repl.handle_command(agent, "/hooks")
    out = " ".join(capsys.readouterr().out.split())
    assert "PreToolUse" in out and "bash" in out and "[if bash(git *)]" in out and "~/.pycode/config.json" in out and "active" in out


def test_hooks_command_without_hooks(agent, capsys):
    agent.hooks = HookManager(agent)
    agent.hooks.load()
    repl.handle_command(agent, "/hooks")
    assert "No hooks configured" in capsys.readouterr().out


def test_broken_hook_entries_never_crash_the_repl(agent, server):
    cfg = {"PreToolUse": [None, 5, {"hooks": "nope"}, {"hooks": [7, None, {"command": 3}, {"command": "echo ok", "timeout": "soon"}]}]}
    install(agent, cfg)
    server.script = [call("bash", command="echo works"), {"text": "ok"}]
    agent.run_turn("go")
    assert "works" in tool_result(server)


def test_powershell_hooks_pass_the_exit_code_through():
    """powershell -Command turns every native exit code into 1 unless the script ends with `exit`; hooks need the real code (2 = block)."""
    from pycode.shell import ShellSpec
    script = ShellSpec("powershell", "pwsh").argv('& "tool.exe" arg', track_cwd=False)[-1]
    assert script.rstrip().endswith("exit $__rc") and "$LASTEXITCODE" in script
    assert "$__rc = if ($null -ne $LASTEXITCODE -and $LASTEXITCODE -ne 0)" in script
