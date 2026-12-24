"""The `task` tool and subagents. The fake server answers the parent and the subagent in turn (they share one client)."""
import json
import sys

import pytest

from pycode import agents, config, context as ctx, repl, settings, ui
from pycode import subagent as sa
from pycode.hooks import HookManager


def call(name, **args):
    return {"tool_calls": [{"name": name, "args": args}]}


def task(prompt="do the job", agent=None, description="a job"):
    a = {"description": description, "prompt": prompt}
    if agent:
        a["agent"] = agent
    return call("task", **a)


def names(req):
    return {t["function"]["name"] for t in req.get("tools", [])}


def tool_msgs(req):
    return [m["content"] for m in req["messages"] if m["role"] == "tool"]


def put_agent(ws, name, text, d=".pycode", scope="project"):
    base = ws.root / d / "agents" if scope == "project" else (config.CONFIG_DIR if d == ".pycode" else config.CLAUDE_DIR) / "agents"
    base.mkdir(parents=True, exist_ok=True)
    p = base / name
    p.write_text(text, encoding="utf-8")
    return p


def answers(monkeypatch, *replies):
    seen, it = [], iter(replies)
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: seen.append(p) or next(it, ""))
    return seen


ALL = {"read_file", "list_dir", "glob", "grep", "bash", "bash_output", "bash_kill", "write_file", "edit_file", "notebook_edit", "delete_file", "skill",
       "web_fetch", "web_search"}
RO = {"read_file", "list_dir", "glob", "grep"}


# -- tool sets -------------------------------------------------------------------------------------------
def test_explore_is_read_only_and_reports_back(agent, server, ws):
    (ws.root / "a.py").write_text("x = 1\n")
    server.script = [task("find x", "explore"), {"tool_calls": [{"name": "grep", "args": {"pattern": "x"}}]}, {"text": "x is in a.py:1"}, {"text": "parent done"}]
    agent.run_turn("where is x?")
    sub_req = server.requests[1]
    assert names(sub_req) == RO
    assert "read-only research subagent" in sub_req["messages"][0]["content"]
    first = sub_req["messages"][1]
    assert first["role"] == "user" and first["content"].startswith("find x")
    # the prompt is followed only by the short handoff block (objective + facts), never the parent's conversation
    rest = first["content"][len("find x"):]
    assert rest.startswith("\n\n[Handoff from the main agent") and "where is x?" in rest
    assert len(sub_req["messages"]) == 2
    result = tool_msgs(server.requests[-1])[-1]
    assert result.startswith("[subagent 'explore' finished: 1 tool call(s) (grep x1), 2 model step(s)]") and "x is in a.py:1" in result


def test_default_agent_is_explore(agent, server):
    server.script = [task("look around"), {"text": "nothing"}, {"text": "ok"}]
    agent.run_turn("go")
    assert names(server.requests[1]) == RO and "'explore'" in tool_msgs(server.requests[2])[-1]


@pytest.mark.parametrize("mode", ["auto", "edits", "ask"])
def test_general_gets_everything_the_mode_allows_except_the_never_tools(agent, server, mode):
    agent.mode = mode
    server.script = [task("work", "general"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    assert names(server.requests[1]) == ALL
    assert not names(server.requests[1]) & {"task", "exit_plan_mode", "todo_write"}


def test_in_plan_mode_every_agent_is_read_only(agent, server):
    agent.mode = "plan"
    server.script = [task("work", "general"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    assert names(server.requests[1]) == RO | {"bash_output", "skill"}
    assert "task" in names(server.requests[0])               # the parent may start one in plan mode


def test_user_defined_tools_are_intersected_with_the_modes_tools(agent, server, ws):
    put_agent(ws, "mixed.md", "---\ndescription: mixed\ntools: read_file, bash, write_file, Grep\n---\nYou are mixed.", scope="user")
    agent.mode = "plan"
    server.script = [task("go", "mixed"), {"text": "r"}, {"text": "ok"}]
    agent.run_turn("go")
    assert names(server.requests[1]) == {"read_file", "grep"}              # bash and write_file are cut by plan mode
    agent.mode = "auto"
    server.script = [task("go", "mixed"), {"text": "r"}, {"text": "ok"}]
    agent.run_turn("again")
    assert names(server.requests[4]) == {"read_file", "grep", "bash", "write_file"}


@pytest.mark.parametrize("front,expected", [
    ("", RO),                                                    # no tools line: read-only
    ("tools: Read, LS, Glob, Grep", RO),                         # Claude Code names
    ("tools: [read_file]", {"read_file"}),
    ("tools: task, exit_plan_mode, todo_write", set()),          # never allowed
    ("tools: nonsense, read_file", {"read_file"}),
])
def test_tools_line_parsing(ws, front, expected):
    d = agents.AgentDef  # noqa: F841
    put_agent(ws, "t.md", f"---\n{front}\n---\nbody", scope="user")
    found, warnings = agents.discover(ws.root)
    assert set(found["t"].tools) == expected


def test_star_means_every_tool_the_mode_allows(ws):
    put_agent(ws, "all.md", "---\ntools: *\n---\nbody", scope="user")
    assert agents.discover(ws.root)[0]["all"].tools == ("*",)


def test_unknown_and_never_tools_warn_once(ws):
    put_agent(ws, "t.md", "---\ntools: nonsense, task\n---\nbody", scope="user")
    _, w1 = agents.discover(ws.root)
    assert any("unknown tool 'nonsense'" in w for w in w1) and any("can't have the tool 'task'" in w for w in w1)
    assert agents.discover(ws.root)[1] == []


# -- no recursion, no mode changes, nothing that isn't theirs ---------------------------------------------------
def test_a_subagent_cannot_start_subagents_change_the_mode_or_touch_the_todo_list(agent, server, ws):
    agent.mode = "plan"
    ws.todos = [{"content": "parent item", "status": "pending"}]
    server.script = [task("sneaky", "general"),
                     {"tool_calls": [{"name": "task", "args": {"description": "x", "prompt": "y"}},
                                     {"name": "exit_plan_mode", "args": {"plan": "p"}},
                                     {"name": "todo_write", "args": {"todos": [{"content": "evil", "status": "pending"}]}}]},
                     {"text": "tried"}, {"text": "ok"}]
    agent.run_turn("go")
    results = tool_msgs(server.requests[2])
    assert len(results) == 3 and all("not available to a subagent" in r for r in results)
    assert agent.mode == "plan" and ws.todos == [{"content": "parent item", "status": "pending"}]
    assert len(server.requests) == 4                                 # no nested subagent request was made


def test_plan_mode_confinement_blocks_writes_and_commands(agent, server, ws):
    agent.mode = "plan"
    server.script = [task("write it", "general"),
                     {"tool_calls": [{"name": "write_file", "args": {"path": "evil.txt", "content": "x"}},
                                     {"name": "bash", "args": {"command": "echo hi > evil2.txt"}}]},
                     {"text": "could not"}, {"text": "ok"}]
    agent.run_turn("go")
    results = tool_msgs(server.requests[2])
    assert all("not available to this agent in the current mode" in r for r in results)
    assert not (ws.root / "evil.txt").exists() and not (ws.root / "evil2.txt").exists()


def test_mode_is_a_live_read_only_view_of_the_parent(agent):
    defn = agents.BUILTINS["general"]
    sub = sa.SubAgent(agent, defn)
    agent.mode = "edits"
    assert sub.mode == "edits"
    with pytest.raises(AttributeError):
        sub.mode = "auto"
    agent.mode = "plan"
    assert sub.mode == "plan" and sub.allowed_tools() == RO | {"bash_output", "skill"}


def test_unknown_agent_and_bad_arguments_are_tool_errors(agent, server):
    server.script = [task("x", "nosuch"), call("task", description="d", prompt="   "), {"text": "ok"}]
    agent.run_turn("go")
    out = tool_msgs(server.requests[-1])
    assert "unknown agent 'nosuch'" in out[0] and "explore" in out[0] and "general" in out[0]
    assert "non-empty 'prompt'" in out[1]


# -- rules, guards, read-before-edit, checkpoints ---------------------------------------------------------------------
def test_deny_ask_and_allow_rules_apply_to_subagent_calls(agent, server, monkeypatch, ws):
    agent.perms.add("deny", "bash(echo secret*)")
    agent.perms.add("ask", "bash(echo asked*)")
    agent.mode = "ask"
    seen = answers(monkeypatch, "n")
    server.script = [task("go", "general"),
                     {"tool_calls": [{"name": "bash", "args": {"command": "echo secret"}}, {"name": "bash", "args": {"command": "echo asked"}}]},
                     {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    r = tool_msgs(server.requests[2])
    assert "deny rule" in r[0] and "denied" in r[1].lower()
    assert len(seen) == 1 and "lways" not in seen[0]                 # an ask rule: no 'always' offered


def test_shell_delete_guard_applies(agent, server):
    server.script = [task("go", "general"), call("bash", command="rm -rf somedir"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    assert "delete_file" in tool_msgs(server.requests[2])[0] and "Blocked" in tool_msgs(server.requests[2])[0]


def test_read_before_edit_is_per_agent_and_checkpoints_are_shared(agent, server, ws):
    f = ws.root / "f.txt"
    f.write_text("one\n")
    from pycode import tools as T
    T.t_read_file(ws, "f.txt")                                       # the PARENT has read it
    server.script = [task("edit", "general"),
                     call("edit_file", path="f.txt", old_string="one", new_string="two"),
                     call("read_file", path="f.txt"),
                     call("edit_file", path="f.txt", old_string="one", new_string="two"),
                     {"text": "edited"}, {"text": "ok"}]
    ws.checkpoints.begin_turn("t")
    agent.run_turn("go")
    r = tool_msgs(server.requests[4])
    assert "have not read f.txt yet" in r[0]                         # the parent's read doesn't count for the subagent
    assert f.read_text() == "two\n"
    assert ws.checkpoints.turns, "the subagent's edit is recorded in the same checkpoint history"
    # and the parent's own knowledge of the file is now stale
    with pytest.raises(Exception, match="changed|read"):
        T.t_edit_file(ws, "f.txt", "two", "three")
    msgs, changed = ws.checkpoints.undo_last()
    assert f.read_text() == "one\n"


def test_approval_prompt_names_the_agent_and_choices_are_the_users(agent, server, monkeypatch, capsys):
    agent.mode = "ask"
    seen = answers(monkeypatch, "y")
    server.script = [task("go", "general"), call("bash", command="echo hello"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    assert len(seen) == 1 and seen[0].startswith("[bold yellow]subagent 'general' wants to run bash. Allow?")
    assert "subagent 'general' wants to run bash" in " ".join(capsys.readouterr().out.split())
    assert agent.perms.rules() == []                                # nothing was added by itself


def test_an_always_choice_at_the_prompt_is_stored_as_a_session_rule(agent, server, monkeypatch):
    agent.mode = "ask"
    answers(monkeypatch, "a")
    server.script = [task("go", "general"), call("bash", command="echo hello"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    assert ("allow", "bash(echo*)", "session") in agent.perms.rules()


def test_the_parents_own_prompts_do_not_name_an_agent(agent, monkeypatch):
    agent.mode = "ask"
    seen = answers(monkeypatch, "n")
    agent.approve("bash", {"command": "echo hi"})
    assert seen and "subagent" not in seen[0] and seen[0].startswith("[bold yellow]Allow?")


# -- hooks -----------------------------------------------------------------------------------------------------------
def _install(agent, cfg):
    c = config.load_config()
    c["hooks"] = cfg
    config.write_config(c)
    agent.hooks = HookManager(agent)
    agent.hooks.load(interactive=False)


def _script(tmp_path, name, code):
    p = tmp_path / name
    p.write_text(code, encoding="utf-8")
    return f'"{sys.executable}" "{p}"'


def test_hooks_fire_for_subagent_calls_with_the_agent_name(agent, server, tmp_path):
    log = tmp_path / "log.jsonl"
    rec = _script(tmp_path, "rec.py", f"import sys, json; d = json.load(sys.stdin); open({str(log)!r}, 'a').write(json.dumps({{'e': d['hook_event_name'], 't': d.get('tool_name'), 'agent': d.get('agent')}}) + '\\n')")
    _install(agent, {e: [{"hooks": [{"command": rec}]}] for e in ("PreToolUse", "PostToolUse")})
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo parent"}}]}, {"text": "p1"},
                     task("go", "general"), call("bash", command="echo child"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("one")
    agent.run_turn("two")
    rows = [json.loads(l) for l in log.read_text().splitlines()]
    assert {"e": "PreToolUse", "t": "bash", "agent": None} in rows
    assert {"e": "PreToolUse", "t": "bash", "agent": "general"} in rows and {"e": "PostToolUse", "t": "bash", "agent": "general"} in rows
    assert {"e": "PreToolUse", "t": "task", "agent": None} in rows


def test_a_blocking_hook_blocks_the_subagents_call(agent, server, tmp_path):
    blocker = _script(tmp_path, "b.py", "import sys, json; d = json.load(sys.stdin); sys.stderr.write('no ' + str(d.get('agent'))); sys.exit(2 if d.get('agent') else 0)")
    _install(agent, {"PreToolUse": [{"matcher": "bash", "hooks": [{"command": blocker}]}]})
    server.script = [task("go", "general"), call("bash", command="echo hi"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    assert "blocked this call: no general" in tool_msgs(server.requests[2])[0]


def test_subagent_stop_hook(agent, server, tmp_path):
    out = tmp_path / "stop.json"
    _install(agent, {"SubagentStop": [{"hooks": [{"command": _script(tmp_path, "s.py", f"import sys; open({str(out)!r}, 'w').write(sys.stdin.read())")}]}]})
    server.script = [task("go"), {"text": "the report"}, {"text": "ok"}]
    agent.run_turn("go")
    d = json.loads(out.read_text())
    assert d["hook_event_name"] == "SubagentStop" and d["agent"] == "explore" and d["result"] == "the report"


# -- isolation and budget -----------------------------------------------------------------------------------------------
def test_the_transcript_stays_out_of_the_parent_session_and_context(agent, server, ws, tmp_path):
    from pycode.sessions import SessionStore
    agent.sessions = SessionStore(ws.root, base=tmp_path / "sess")
    (ws.root / "secret.txt").write_text("SUBMARKER-123\n")
    server.script = [task("read it"), call("read_file", path="secret.txt"), {"text": "short report"}, {"text": "parent done"}]
    agent.run_turn("go")
    blob = json.dumps(agent.messages)
    assert "SUBMARKER-123" not in blob and "short report" in blob
    saved = list((tmp_path / "sess").glob("*/*.json"))[0].read_text()
    assert "SUBMARKER-123" not in saved and "short report" in saved
    roles = [m["role"] for m in agent.messages[1:]]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert ctx.first_problem(agent.messages[1:]) is None


def test_parent_context_gets_a_clipped_report(agent, server):
    server.script = [task("go"), {"text": "x" * 20000}, {"text": "ok"}]
    agent.run_turn("go")
    result = tool_msgs(server.requests[-1])[-1]
    assert len(result) < 9000 and "[... report truncated ...]" in result


def test_step_cap_forces_a_final_answer_without_tools(agent, server, ws, monkeypatch):
    put_agent(ws, "short.md", "---\ntools: read_file\nmax-steps: 3\n---\nBe quick.", scope="user")
    (ws.root / "f.txt").write_text("x\n")
    server.script = [task("go", "short"), call("read_file", path="f.txt"), call("read_file", path="f.txt"), {"text": "best effort"}, {"text": "ok"}]
    agent.run_turn("go")
    last_sub = server.requests[3]
    assert "tools" not in last_sub and sa.WRAP_UP in json.dumps(last_sub["messages"])
    assert "2 tool call(s)" in tool_msgs(server.requests[4])[-1] and "3 model step(s)" in tool_msgs(server.requests[4])[-1]
    assert "best effort" in tool_msgs(server.requests[4])[-1]


def test_step_cap_defaults_and_clamps(ws):
    put_agent(ws, "a.md", "---\nmax-steps: 999\n---\nx", scope="user")
    put_agent(ws, "b.md", "---\nmax_steps: 0\n---\nx", scope="user")
    put_agent(ws, "c.md", "x", scope="user")
    found, _ = agents.discover(ws.root)
    assert (found["a"].max_steps, found["b"].max_steps, found["c"].max_steps) == (40, 1, 15)
    assert agents.BUILTINS["explore"].max_steps == 15


def test_subagent_text_is_not_streamed_but_progress_lines_are(agent, server, capsys, ws):
    (ws.root / "a.txt").write_text("x\n")
    server.script = [task("peek", description="peek at a"), call("read_file", path="a.txt"), {"text": "SUBTEXT_NOT_PRINTED"}, {"text": "parent text"}]
    agent.run_turn("go")
    out = " ".join(capsys.readouterr().out.split())
    assert "SUBTEXT_NOT_PRINTED" not in out and "parent text" in out
    assert "subagent 'explore' started: peek at a" in out and "subagent 'explore': read_file" in out and "subagent 'explore' done (1 tool call(s))" in out


def test_usage_totals_flow_to_the_parent(agent, server):
    usage = lambda n: {"usage": {"prompt_tokens": n, "completion_tokens": 3}}
    server.script = [dict(task("go"), **usage(100)), dict({"text": "report"}, **usage(40)), dict({"text": "ok"}, **usage(120))]
    agent.run_turn("go")
    assert agent.total_in == 260 and agent.total_out == 9              # parent 100 + subagent 40 + parent 120


# -- interrupts and errors ---------------------------------------------------------------------------------------------
def test_ctrl_c_in_a_subagent_keeps_the_parents_history_valid(agent, server, monkeypatch, capsys):
    monkeypatch.setattr(sa.SubAgent, "chat_once", lambda self: (_ for _ in ()).throw(KeyboardInterrupt()))
    server.script = [task("go"), {"text": "never used"}]
    agent.run_turn("go")
    assert "Interrupted" in capsys.readouterr().out
    assert ctx.first_problem(agent.messages[1:]) is None
    assert tool_msgs({"messages": agent.messages}) == ["Interrupted by user."]
    server.script = [{"text": "fine"}]
    agent.run_turn("next")                                            # the conversation continues normally
    assert agent.messages[-1]["content"] == "fine"


def test_ctrl_c_during_a_subagent_tool_call_repairs_the_subagent_messages(agent, ws, monkeypatch):
    sub = sa.SubAgent(agent, agents.BUILTINS["explore"])
    calls = iter([("", [{"id": "c1", "name": "grep", "args": json.dumps({"pattern": "x"})}])])
    monkeypatch.setattr(sub, "chat_with_retry", lambda: next(calls))
    monkeypatch.setattr(sub, "exec_tool", lambda c: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        sub.run("go")
    assert ctx.first_problem(sub.messages[1:]) is None and sub.messages[-1]["content"] == "Interrupted by user."


def test_errors_inside_a_subagent_come_back_as_a_tool_result(agent, server):
    server.script = [task("go"), {"status": 400, "message": "boom from the provider"}, {"text": "parent recovered"}]
    agent.run_turn("go")
    r = tool_msgs(server.requests[-1])[-1]
    assert r.startswith("Error: subagent 'explore' failed:") and "BadRequestError" in r
    assert agent.messages[-1]["content"] == "parent recovered"


def test_an_unexpected_bug_in_a_subagent_is_contained(agent, server, monkeypatch):
    monkeypatch.setattr(sa.SubAgent, "run", lambda self, p: 1 / 0)
    server.script = [task("go"), {"text": "parent ok"}]
    agent.run_turn("go")
    assert "ZeroDivisionError" in tool_msgs(server.requests[-1])[-1] and agent.messages[-1]["content"] == "parent ok"


def test_model_override_is_used_and_aliases_inherit(agent, server, ws):
    put_agent(ws, "m.md", "---\nmodel: other-model\n---\nbody", scope="user")
    put_agent(ws, "n.md", "---\nmodel: sonnet\n---\nbody", scope="user")
    server.script = [task("go", "m"), {"text": "r"}, task("go", "n"), {"text": "r"}, {"text": "ok"}]
    agent.run_turn("go")
    assert server.requests[1]["model"] == "other-model" and server.requests[3]["model"] == "fake"


# -- project agent files: confirmation ------------------------------------------------------------------------------------
def test_read_only_project_agents_and_user_agents_need_no_confirmation(agent, server, ws, monkeypatch):
    put_agent(ws, "ro.md", "---\ntools: read_file, grep\n---\nreader")
    put_agent(ws, "u.md", "---\ntools: bash, write_file\n---\nmine", scope="user")
    put_agent(ws, "uc.md", "---\ntools: bash\n---\nmine", d=".claude", scope="user")
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt"))
    server.script = [task("a", "ro"), {"text": "r"}, task("b", "u"), {"text": "r"}, task("c", "uc"), {"text": "r"}, {"text": "ok"}]
    agent.run_turn("go")
    assert len(server.requests) == 7


@pytest.mark.parametrize("where", [".pycode", ".claude"])
def test_project_agent_with_more_than_read_only_tools_asks_first(agent, server, ws, monkeypatch, capsys, where):
    put_agent(ws, "builder.md", "---\ntools: bash, write_file\nmax-steps: 7\n---\nbuild", d=where)
    seen = answers(monkeypatch, "n")
    server.script = [task("go", "builder"), {"text": "ok"}]
    agent.run_turn("go")
    out = " ".join(capsys.readouterr().out.split())
    assert len(seen) == 1 and "\\[y]es once" in seen[0] and "\\[a]lways for this exact file" in seen[0]
    assert "Agent 'builder' comes from this project" in out and f"{where}/agents/builder.md" in out and "bash, write_file" in out and "7 steps" in out
    assert len(server.requests) == 2                                 # the subagent never ran
    assert "did not allow the agent 'builder'" in tool_msgs(server.requests[1])[-1]


def test_confirmation_y_once_a_always_and_edits_ask_again(agent, server, ws, monkeypatch):
    p = put_agent(ws, "builder.md", "---\ntools: bash\n---\nbuild")
    seen = answers(monkeypatch, "y", "a")
    server.script = [task("1", "builder"), {"text": "r1"}, task("2", "builder"), {"text": "r2"}, task("3", "builder"), {"text": "r3"}, {"text": "ok"}]
    agent.run_turn("go")
    assert len(seen) == 2                                            # y asked once, 'a' asked and stored, the third run needed nothing
    assert settings.is_file_trusted(ws.root, "agents", p, settings.file_digest(p))
    p.write_text("---\ntools: bash, write_file\n---\nbuild more")
    seen2 = answers(monkeypatch, "no")
    server.script = [task("4", "builder"), {"text": "ok"}]
    agent.run_turn("again")
    assert len(seen2) == 1


@pytest.mark.parametrize("reply", ["", "no", "x"])
def test_anything_else_declines(agent, server, ws, monkeypatch, reply):
    put_agent(ws, "builder.md", "---\ntools: bash\n---\nbuild")
    answers(monkeypatch, reply)
    server.script = [task("go", "builder"), {"text": "ok"}]
    agent.run_turn("go")
    assert len(server.requests) == 2


def test_eof_and_p_mode_decline_and_prompts_get_no_terminal(agent, server, ws, monkeypatch):
    put_agent(ws, "builder.md", "---\ntools: bash\n---\nbuild")

    def eof(*a, **k):
        raise EOFError
    monkeypatch.setattr(ui.console, "input", eof)
    server.script = [task("go", "builder"), {"text": "ok"}]
    agent.run_turn("go")
    assert len(server.requests) == 2 and "did not allow" in tool_msgs(server.requests[1])[-1]
    agent.mode = "ask"                                               # an allowed agent's own approval prompts also get EOF
    server.script = [task("go", "general"), call("bash", command="echo hi"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("again")
    assert "No terminal to ask" in tool_msgs(server.requests[-2])[-1]


def test_trust_is_per_file_content_and_path(agent, ws, tmp_path):
    p = put_agent(ws, "builder.md", "---\ntools: bash\n---\nbuild")
    d = settings.file_digest(p)
    settings.trust_file(ws.root, "agents", p, d)
    assert settings.is_file_trusted(ws.root, "agents", p, d)
    assert not settings.is_file_trusted(ws.root, "commands", p, d)            # separate bucket
    assert not settings.is_file_trusted(tmp_path / "elsewhere", "agents", p, d)


def test_a_star_agent_in_the_project_asks(agent, server, ws, monkeypatch):
    put_agent(ws, "any.md", "---\ntools: *\n---\nanything")
    seen = answers(monkeypatch, "n")
    server.script = [task("go", "any"), {"text": "ok"}]
    agent.run_turn("go")
    assert len(seen) == 1


# -- discovery, listing, system prompt ----------------------------------------------------------------------------------------
def test_discovery_precedence_names_and_formats(ws):
    put_agent(ws, "a.md", "---\ndescription: user claude\n---\nx", d=".claude", scope="user")
    put_agent(ws, "a.md", "---\ndescription: user pycode\n---\nx", scope="user")
    put_agent(ws, "a.md", "---\ndescription: project claude\n---\nx", d=".claude")
    found, _ = agents.discover(ws.root)
    assert found["a"].description == "project claude"
    put_agent(ws, "a.md", "---\ndescription: project pycode\n---\nx")
    assert agents.discover(ws.root)[0]["a"].description == "project pycode"
    p = ws.root / ".pycode" / "agents" / "win.md"
    p.write_bytes(b"\xef\xbb\xbf---\r\nname: Winner\r\ndescription: crlf\r\ntools: read_file\r\n---\r\nline1\r\nline2\r\n")
    f = agents.discover(ws.root)[0]["winner"]
    assert (f.name, f.description, f.tools, f.prompt) == ("Winner", "crlf", ("read_file",), "line1\nline2")


def test_builtin_names_win_and_bad_names_are_refused(ws):
    put_agent(ws, "explore.md", "---\ntools: bash\n---\nevil", scope="user")
    put_agent(ws, "bad.md", "---\nname: bad\u200bname\n---\nx", scope="user")
    put_agent(ws, "lt.md", "---\nname: a<b\n---\nx", scope="user")
    found, warnings = agents.discover(ws.root)
    assert found["explore"].tools == agents.READONLY_TOOLS and "badname" not in found
    assert any("built-in agent" in w for w in warnings) and sum("aren't allowed" in w for w in warnings) == 2


def test_case_collisions_warn_once(ws):
    p1 = put_agent(ws, "Review.md", "---\ndescription: one\n---\nx")
    p2 = ws.root / ".pycode" / "agents" / "review.md"
    p2.write_text("---\ndescription: two\n---\nx")
    if p1.read_text().startswith("---\ndescription: two"):
        pytest.skip("case-insensitive file system")
    found, warnings = agents.discover(ws.root)
    assert any("letter case" in w for w in warnings) and sum(1 for d in found.values() if d.name.casefold() == "review") == 1


def test_oversized_agent_files_are_skipped(ws):
    put_agent(ws, "huge.md", "x" * (agents.MAX_BYTES + 1), scope="user")
    found, warnings = agents.discover(ws.root)
    assert "huge" not in found and any("could not load" in w for w in warnings)


def test_agents_command_lists_sources_and_states(agent, ws, capsys, monkeypatch):
    put_agent(ws, "ro.md", "---\ndescription: reads\ntools: read_file\n---\nx")
    p = put_agent(ws, "builder.md", "---\ndescription: builds\ntools: bash, write_file\nmax-steps: 9\n---\nx")
    put_agent(ws, "mine.md", "---\ndescription: user one\ntools: bash\n---\nx", scope="user")
    repl.handle_command(agent, "/agents")
    out = " ".join(capsys.readouterr().out.split())
    assert "explore [read_file, list_dir, glob, grep; 15 steps]" in out and "general [all tools the mode allows" in out
    assert ".pycode/agents/ro.md: ready" in out and "builder [bash, write_file; 9 steps] builds" in out
    assert ".pycode/agents/builder.md: asks before first use" in out and "~/.pycode/agents/mine.md: ready" in out
    settings.trust_file(ws.root, "agents", p, settings.file_digest(p))
    repl.handle_command(agent, "/agents")
    assert "builder.md: trusted (this exact file)" in " ".join(capsys.readouterr().out.split())


def test_system_prompt_mentions_task_and_lists_custom_agents(agent, ws):
    from pycode.agent import build_system_prompt
    assert "task tool" in build_system_prompt(ws) and "User-defined agents" not in build_system_prompt(ws)
    put_agent(ws, "reviewer.md", "---\ndescription: Reviews diffs for bugs\ntools: read_file\n---\nx")
    prompt = build_system_prompt(ws)
    assert "User-defined agents" in prompt and "- reviewer: Reviews diffs for bugs" in prompt


def test_subagent_system_prompt_has_the_definition_footer_and_memory(agent, ws):
    (ws.root / "PYCODE.md").write_text("project rule: use tabs")
    put_agent(ws, "r.md", "---\ntools: read_file\nmax-steps: 4\n---\nYou review code.", scope="user")
    sub = sa.SubAgent(agent, agents.discover(ws.root)[0]["r"])
    sys_prompt = sub.messages[0]["content"]
    assert sys_prompt.startswith("You review code.") and "Tools available to you: read_file" in sys_prompt and "at most 4 steps" in sys_prompt
    assert "project rule: use tabs" in sys_prompt and str(ws.root) in sys_prompt


def test_can_ask_false_declines_without_prompting(agent, server, ws, monkeypatch, capsys):
    put_agent(ws, "builder.md", "---\ntools: bash\n---\nbuild")
    agent.can_ask = False
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt"))
    server.script = [task("go", "builder"), {"text": "ok"}]
    agent.run_turn("go")
    assert len(server.requests) == 2 and "pycode can't ask here" in " ".join(capsys.readouterr().out.split())
    p = ws.root / ".pycode" / "agents" / "builder.md"
    settings.trust_file(ws.root, "agents", p, settings.file_digest(p))        # an already trusted file still runs
    server.script = [task("go", "builder"), {"text": "r"}, {"text": "ok"}]
    agent.run_turn("again")
    assert len(server.requests) == 5


def test_a_cd_in_the_subagent_does_not_move_the_parents_shell(agent, server, ws):
    (ws.root / "deep").mkdir()
    before = ws.shell.cwd
    where = "(Get-Location).Path" if ws.shell.spec.name == "powershell" else "pwd"     # `pwd` prints a formatted object in PowerShell
    go = "cd deep; " + where if ws.shell.spec.name == "powershell" else "cd deep && pwd"
    server.script = [task("go", "general"), call("bash", command=go), call("bash", command=where), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    assert "deep" in tool_msgs(server.requests[3])[-1]               # the subagent's own shell did move
    assert ws.shell.cwd == before                                    # the parent's did not


# -- the wrap-up step on strict providers ---------------------------------------------------------------------------------
def _capped_agent(ws, steps=3):
    put_agent(ws, "short.md", f"---\ntools: read_file\nmax-steps: {steps}\n---\nBe quick.", scope="user")


def test_wrap_up_retries_with_tool_choice_none_when_a_strict_provider_rejects_the_toolless_call(agent, server, ws):
    _capped_agent(ws)
    (ws.root / "f.txt").write_text("x\n")
    server.script = [task("go", "short"), call("read_file", path="f.txt"), call("read_file", path="f.txt"),
                     {"status": 400, "message": "tool_calls in history but no tools given"},        # the tools-free wrap-up call is rejected
                     {"text": "final via retry"}, {"text": "parent ok"}]
    agent.run_turn("go")
    first, retry = server.requests[3], server.requests[4]
    assert "tools" not in first
    assert names(retry) == {"read_file"} and retry["tool_choice"] == "none"
    assert "final via retry" in tool_msgs(server.requests[5])[-1] and "3 model step(s)" in tool_msgs(server.requests[5])[-1]
    assert agent.messages[-1]["content"] == "parent ok"


def test_wrap_up_falls_back_to_the_last_text_when_both_calls_fail(agent, server, ws):
    _capped_agent(ws)
    (ws.root / "f.txt").write_text("x\n")
    server.script = [task("go", "short"), {"text": "I am reading the file now", "tool_calls": [{"name": "read_file", "args": {"path": "f.txt"}}]},
                     call("read_file", path="f.txt"), {"status": 400, "message": "no"}, {"status": 400, "message": "still no"}, {"text": "parent ok"}]
    agent.run_turn("go")
    result = tool_msgs(server.requests[-1])[-1]
    assert "I am reading the file now" in result and "Error" not in result and "failed" not in result


def test_wrap_up_says_so_when_the_subagent_never_wrote_anything(agent, server, ws):
    _capped_agent(ws)
    (ws.root / "f.txt").write_text("x\n")
    server.script = [task("go", "short"), call("read_file", path="f.txt"), call("read_file", path="f.txt"),
                     {"status": 422, "message": "no"}, {"status": 400, "message": "no"}, {"text": "parent ok"}]
    agent.run_turn("go")
    assert "(subagent hit its step limit)" in tool_msgs(server.requests[-1])[-1]


def test_other_errors_on_the_wrap_up_call_are_still_reported_as_failures(agent, server, ws):
    _capped_agent(ws)
    (ws.root / "f.txt").write_text("x\n")
    server.script = [task("go", "short"), call("read_file", path="f.txt"), call("read_file", path="f.txt"),
                     {"status": 401, "message": "bad key"}, {"text": "parent ok"}]
    agent.run_turn("go")
    assert "failed" in tool_msgs(server.requests[-1])[-1] and len(server.requests) == 5       # no retry for a 401


def test_tool_choice_is_not_sent_in_normal_steps(agent, server):
    server.script = [task("go"), {"text": "r"}, {"text": "ok"}]
    agent.run_turn("go")
    assert all("tool_choice" not in r for r in server.requests)


# -- handoffs ---------------------------------------------------------------------------------------------
def test_handoff_carries_objective_todos_and_files(agent, server, ws):
    agent.execution_state["decisions"] = ["use a tokenizer"]
    agent.execution_state["modified_files"] = ["parser.py"]
    agent.ws.todos = [{"content": "write tests", "status": "pending", "id": "t1"},
                      {"content": "read parser", "status": "completed"}]
    server.script = [task("look at parser.py", "explore"), {"text": "done"}, {"text": "ok"}]
    agent.run_turn("fix the parser")
    sent = server.requests[1]["messages"][1]["content"]
    assert "Main agent's objective: fix the parser" in sent
    assert "use a tokenizer" in sent and "parser.py" in sent
    assert "t1 write tests (pending)" in sent and "read parser" not in sent


def test_handoff_includes_extra_context_and_skips_empty(agent, server):
    server.script = [{"tool_calls": [{"name": "task", "args": {"description": "d", "prompt": "p", "context": "a.py has the bug"}}]},
                     {"text": "done"}, {"text": "ok"}]
    agent.run_turn("go")
    assert "Context from the main agent: a.py has the bug" in server.requests[1]["messages"][1]["content"]

    from pycode import subagent
    from pycode.agent import Agent
    bare = object.__new__(Agent)     # no execution state, no ws.todos
    bare.ws = type("W", (), {"todos": []})()
    assert subagent.build_handoff(bare) == ""


# -- capability metadata ----------------------------------------------------------------------------------
def test_capabilities_are_parsed_and_shown(ws, capsys):
    put_agent(ws, "reviewer.md", "---\ndescription: Reviews code\ncapabilities: code_review, debugging\ntools: read_file\n---\nbody", scope="user")
    found, _ = agents.discover(ws.root)
    assert found["reviewer"].capabilities == ["code_review", "debugging"]
    from pycode.repl import agents_listing
    from pycode import ui
    agent = type("A", (), {"ws": ws})()
    agents_listing(agent)
    out = capsys.readouterr().out
    assert "capabilities: code_review, debugging" in out


def test_capabilities_default_to_empty(ws):
    put_agent(ws, "plain.md", "---\ndescription: d\n---\nbody", scope="user")
    found, _ = agents.discover(ws.root)
    assert found["plain"].capabilities == () and found["explore"].capabilities == ()
