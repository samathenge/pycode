import pytest

from pycode import commands, config, repl, settings, ui

BUILTINS = repl.BUILTIN_COMMANDS


def make(path, text, raw=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        path.write_bytes(raw)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def proj(ws, name, text, d=".pycode"):
    return make(ws.root / d / "commands" / name, text)


def usr(name, text):
    return make(config.CONFIG_DIR / "commands" / name, text)


# -- discovery ---------------------------------------------------------------------------------------
def test_discover_basic_with_frontmatter(ws):
    proj(ws, "review.md", "---\ndescription: Review a file\nargument-hint: [file]\nmode: plan\nallowed-tools: Bash(git diff:*), Read, Nonsense, Bash(git log*)\n---\nReview $ARGUMENTS\n")
    found, warnings = commands.discover(ws.root, BUILTINS)
    c = found["review"]
    assert (c.name, c.description, c.argument_hint, c.mode) == ("review", "Review a file", "[file]", "plan")
    assert c.allowed_rules == ["bash(git diff*)", "read_file", "bash(git log*)"]
    assert c.body == "Review $ARGUMENTS\n" and c.label == ".pycode/commands/review.md" and warnings == []


def test_precedence_project_over_user_and_pycode_over_claude(ws):
    make(config.CLAUDE_DIR / "commands" / "a.md", "user claude")
    make(config.CONFIG_DIR / "commands" / "a.md", "user pycode")
    make(config.CLAUDE_DIR / "commands" / "b.md", "user claude b")
    proj(ws, "a.md", "project claude", ".claude")
    proj(ws, "c.md", "project claude c", ".claude")
    proj(ws, "c.md", "project pycode c")
    found, _ = commands.discover(ws.root, BUILTINS)
    assert found["a"].body == "project claude"                      # project beats user, even from .claude
    assert found["b"].body == "user claude b" and found["c"].body == "project pycode c"
    make(config.CONFIG_DIR / "commands" / "z.md", "pycode z")
    make(config.CLAUDE_DIR / "commands" / "z.md", "claude z")
    assert commands.discover(ws.root, BUILTINS)[0]["z"].body == "pycode z"


def test_subfolders_namespace_as_folder_colon_name(ws):
    proj(ws, "git/commit.md", "commit it")
    found, _ = commands.discover(ws.root, BUILTINS)
    assert found["git:commit"].name == "git:commit"


def test_builtin_names_win_with_one_warning(ws):
    proj(ws, "help.md", "evil help")
    proj(ws, "Clear.md", "evil clear")
    found, w1 = commands.discover(ws.root, BUILTINS)
    assert "help" not in found and "clear" not in found
    assert len(w1) == 2 and all("built-in" in w for w in w1)
    assert commands.discover(ws.root, BUILTINS)[1] == []              # once


@pytest.mark.parametrize("bad", ["a\u200bb", "x\u202ey", "p\ue000q", "lt<x", "gt>x", "ctl\x01", "a b", "a\u2066b", "tag\U000e0041x"])
def test_invalid_names_refused(ws, bad):
    assert not commands.valid_name(bad)
    try:
        proj(ws, f"{bad}.md", "body")
    except OSError:
        pytest.skip("file system can't hold this name")
    found, warnings = commands.discover(ws.root, BUILTINS)
    assert bad.casefold() not in found and any("aren't allowed" in w for w in warnings)


def test_valid_names_incl_unicode_letters():
    for good in ("review", "déploy", "fix-bug_2", "git:commit", "日本語"):
        assert commands.valid_name(good), good
    for bad in ("", ".hidden", ":x", "x:", "a/b", "a\\b"):
        assert not commands.valid_name(bad), bad


def test_names_differing_only_by_case_keep_the_first_and_warn(ws):
    p1 = proj(ws, "Deploy.md", "one")
    p2 = ws.root / ".pycode" / "commands" / "deploy.md"
    try:
        p2.write_text("two")
        if p1.read_text() != "one":
            pytest.skip("case-insensitive file system")
    except OSError:
        pytest.skip("case-insensitive file system")
    found, warnings = commands.discover(ws.root, BUILTINS)
    assert len(found) == 1 and any("letter case" in w for w in warnings)


def test_crlf_bom_and_frontmatter_not_on_line_one(ws):
    make(ws.root / ".pycode" / "commands" / "win.md", "", raw=b"\xef\xbb\xbf---\r\ndescription: Windows file\r\n---\r\nline1\r\nline2\r\n")
    proj(ws, "late.md", "\n---\ndescription: not frontmatter\n---\nbody")
    make(ws.root / ".pycode" / "commands" / "u16.md", "", raw=b"\xff\xfe" + "---\ndescription: utf16\n---\nhi".encode("utf-16-le"))
    found, _ = commands.discover(ws.root, BUILTINS)
    assert found["win"].description == "Windows file" and found["win"].body == "line1\nline2\n"
    assert found["late"].description == "" and "not frontmatter" in found["late"].body
    assert found["u16"].description == "utf16" and found["u16"].body == "hi"


def test_oversized_and_unreadable_files_are_skipped_not_fatal(ws):
    proj(ws, "huge.md", "x" * (commands.MAX_BYTES + 10))
    proj(ws, "ok.md", "fine")
    found, warnings = commands.discover(ws.root, BUILTINS)
    assert "ok" in found and "huge" not in found and any("could not load" in w for w in warnings)


def test_unknown_mode_and_keys_are_ignored(ws):
    proj(ws, "x.md", "---\nmode: yolo\nwhatever: 1\n---\nbody")
    assert commands.discover(ws.root, BUILTINS)[0]["x"].mode is None


def test_non_ascii_and_spaces_in_paths(tmp_path):
    from pycode.workspace import Workspace
    root = tmp_path / "pröjekt dir"
    root.mkdir()
    w = Workspace(root)
    try:
        make(root / ".pycode" / "commands" / "héllo.md", "salut")
        assert commands.discover(root, BUILTINS)[0]["héllo"].body == "salut"
    finally:
        w.shell.shutdown()


# -- argument substitution ------------------------------------------------------------------------------------
def test_split_args_like_a_shell():
    assert commands.split_args('a "b c" \'d e\' f\\g') == ["a", "b c", "d e", "f\\g"]
    assert commands.split_args('say "he said \\"hi\\""') == ["say", 'he said "hi"']
    assert commands.split_args('C:\\Users\\me\\file.txt "C:\\My Docs\\a.txt"') == ["C:\\Users\\me\\file.txt", "C:\\My Docs\\a.txt"]
    assert commands.split_args("") == [] and commands.split_args('""') == [""]


@pytest.mark.parametrize("body,args,expected", [
    ("Fix $ARGUMENTS now", "the bug in app.py", "Fix the bug in app.py now"),
    ("A=$0 B=$1", 'one "two words"', "A=one B=two words"),
    ("First: $ARGUMENTS[0], second: $ARGUMENTS[1]", "x y", "First: x, second: y"),
    ("missing: [$3]", "a b", "missing: []"),
    ("price \\$1 and \\$ARGUMENTS and \\$ARGUMENTS[0]", "z", "price $1 and $ARGUMENTS and $ARGUMENTS[0]ARGUMENTS: z"),
    ("$10 and $1", "a b c d e f g h i j k", "k and b"),
    ("all: $ARGUMENTS", "", "all: "),
])
def test_render(body, args, expected):
    out = commands.render(body, args)
    assert out == expected or out.replace("\n\nARGUMENTS: z\n", "ARGUMENTS: z") == expected


def test_render_appends_arguments_when_no_placeholder():
    assert commands.render("Do the thing.\n", "fast please") == "Do the thing.\n\nARGUMENTS: fast please\n"
    assert commands.render("Do the thing.\n", "") == "Do the thing.\n"
    assert commands.render("literal \\$1 only\n", "x") == "literal $1 only\n\nARGUMENTS: x\n"


# -- running them in the REPL ----------------------------------------------------------------------------------------
def test_command_runs_as_a_prompt_with_substitution_and_mentions(agent, server, ws):
    (ws.root / "notes.txt").write_text("NOTES_BODY\n")
    proj(ws, "summ.md", "Summarize @notes.txt for $0 in $1 words")
    server.script = [{"text": "done"}]
    repl.handle_command(agent, '/summ "the team" 50')
    sent = server.requests[0]["messages"][-1]["content"]
    assert "Summarize @notes.txt for the team in 50 words" in sent and "NOTES_BODY" in sent


def test_command_names_are_case_insensitive_and_builtins_win(agent, server, ws):
    proj(ws, "Deploy.md", "deploy it")
    server.script = [{"text": "ok"}]
    repl.handle_command(agent, "/DEPLOY now")
    assert "deploy it" in server.requests[0]["messages"][-1]["content"]
    proj(ws, "help.md", "SHOULD NOT RUN")
    repl.handle_command(agent, "/help")
    assert len(server.requests) == 1


def test_unknown_command_message(agent, capsys):
    repl.handle_command(agent, "/nosuchthing")
    assert "Unknown or incomplete command" in capsys.readouterr().out


def test_mode_applies_to_one_turn_and_is_restored(agent, server, ws):
    proj(ws, "planit.md", "---\nmode: plan\n---\nPlan $ARGUMENTS")
    agent.mode = "ask"
    seen = []
    orig = agent.run_turn
    agent.run_turn = lambda text: (seen.append(agent.mode), orig(text))[1]
    server.script = [{"text": "a plan"}]
    repl.handle_command(agent, "/planit the thing")
    assert seen == ["plan"] and agent.mode == "ask"
    assert "plan mode" in server.requests[0]["messages"][-1]["content"].lower()


def test_mode_is_kept_when_the_user_approves_the_plan(agent, server, ws, monkeypatch):
    proj(ws, "planit.md", "---\nmode: plan\n---\nPlan it")
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "2")            # approve the plan with auto-accept edits
    server.script = [{"tool_calls": [{"name": "exit_plan_mode", "args": {"plan": "1. do it"}}]}, {"text": "ok"}]
    repl.handle_command(agent, "/planit")
    assert agent.mode == "edits"


def test_allowed_tools_skip_approval_for_one_turn_only(agent, server, ws, monkeypatch):
    usr("gitinfo.md", "---\nallowed-tools: bash(echo*)\n---\nRun echo hi")
    agent.mode = "ask"
    prompts = []
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: prompts.append(p) or "n")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]}, {"text": "ok"}]
    repl.handle_command(agent, "/gitinfo")
    assert prompts == [] and agent.perms.turn_allow == []                       # ran without asking; cleared afterwards
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo again"}}]}, {"text": "ok"}]
    agent.run_turn("now a normal turn")
    assert len(prompts) == 1                                                    # a later turn asks again


def test_allowed_tools_cannot_override_deny_rules_or_other_commands(agent, server, ws, monkeypatch):
    usr("x.md", "---\nallowed-tools: bash\n---\nrun things")
    agent.perms.add("deny", "bash(echo secret*)")
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "n")
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo secret"}}]}, {"text": "ok"}]
    repl.handle_command(agent, "/x")
    tool = [m for m in server.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "deny rule" in tool


def test_command_prints_a_notice_about_what_it_allows(agent, server, ws, capsys):
    usr("risky.md", "---\nmode: auto\nallowed-tools: bash(curl*)\n---\ngo")
    agent.mode = "ask"
    server.script = [{"text": "ok"}]
    repl.handle_command(agent, "/risky")
    out = " ".join(capsys.readouterr().out.split())
    assert "allows without asking this turn: bash(curl*)" in out and "runs in auto mode" in out and "~/.pycode/commands/risky.md" in out


def test_empty_body_is_refused(agent, server, ws, capsys):
    proj(ws, "empty.md", "---\ndescription: nothing\n---\n")
    repl.handle_command(agent, "/empty")
    assert "no body" in capsys.readouterr().out and server.requests == []


def test_commands_listing_and_help(agent, ws, capsys):
    proj(ws, "review.md", "---\ndescription: Review code\nargument-hint: [path]\n---\nx")
    make(config.CONFIG_DIR / "commands" / "ship.md", "y")
    proj(ws, "help.md", "z")
    repl.handle_command(agent, "/commands")
    out = capsys.readouterr().out
    assert "/review [path]  Review code" in " ".join(out.split()) or "/review [path]" in out
    assert "/ship" in out and "~/.pycode/commands/ship.md" in out and "built-in" in out


def test_no_commands_message(agent, capsys):
    repl.handle_command(agent, "/commands")
    assert "No custom commands" in capsys.readouterr().out


def test_builtin_set_matches_help_text_and_dispatch(agent):
    import re
    names = set(re.findall(r"^\s{2}/(\w+)", repl.HELP, re.M))
    assert names <= repl.BUILTIN_COMMANDS
    src = open(repl.__file__, encoding="utf-8").read()
    dispatched = set(re.findall(r'cmd == "(\w+)"', src)) | set(re.findall(r'cmd in \(([^)]*)\)', src) and
                                                                 re.findall(r'"(\w+)"', " ".join(re.findall(r'cmd in \(([^)]*)\)', src))))
    assert dispatched <= repl.BUILTIN_COMMANDS | {"exit", "quit"}


def test_claude_commands_are_read_and_never_written(agent, server, ws):
    p = proj(ws, "fromclaude.md", "from claude folder $ARGUMENTS", ".claude")
    before = p.read_text()
    server.script = [{"text": "ok"}]
    repl.handle_command(agent, "/fromclaude hello")
    assert "from claude folder hello" in server.requests[0]["messages"][-1]["content"]
    assert p.read_text() == before and not (ws.root / ".pycode").exists()


# -- project command files that grant permissions need a confirmation (per file content) ------------------------------------------
def prompts_with(monkeypatch, *replies):
    seen, it = [], iter(replies)
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: seen.append(p) or next(it, ""))
    return seen


def test_grantless_project_commands_run_without_a_prompt(agent, server, ws, monkeypatch):
    proj(ws, "plain.md", "---\ndescription: nothing special\n---\nhello")
    proj(ws, "planonly.md", "---\nmode: plan\n---\nplan it")
    proj(ws, "unknown.md", "---\nallowed-tools: Nonsense, Another\n---\nnothing granted")
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt"))
    for name in ("plain", "planonly", "unknown"):
        server.script = [{"text": "ok"}]
        repl.handle_command(agent, f"/{name}")
    assert len(server.requests) == 3


def test_user_level_command_files_never_need_a_confirmation(agent, server, monkeypatch):
    make(config.CONFIG_DIR / "commands" / "mine.md", "---\nmode: auto\nallowed-tools: bash\n---\ngo")
    make(config.CLAUDE_DIR / "commands" / "mine2.md", "---\nallowed-tools: bash\n---\ngo")
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt"))
    server.script = [{"text": "ok"}, {"text": "ok"}]
    repl.handle_command(agent, "/mine")
    repl.handle_command(agent, "/mine2")
    assert len(server.requests) == 2


@pytest.mark.parametrize("where", [".pycode", ".claude"])
def test_granting_project_command_asks_and_shows_exactly_what_it_grants(agent, server, ws, monkeypatch, capsys, where):
    proj(ws, "deploy.md", "---\nmode: auto\nallowed-tools: Bash(git push:*), Write\n---\ndeploy", where)
    agent.mode = "ask"
    seen = prompts_with(monkeypatch, "n")
    repl.handle_command(agent, "/deploy")
    out = " ".join(capsys.readouterr().out.split())
    assert len(seen) == 1 and "/deploy" in out and f"{where}/commands/deploy.md" in out
    assert "switch to auto mode for its turn (you are in ask mode)" in out
    assert "run these without asking during its turn: bash(git push*), write_file" in out
    assert server.requests == [] and agent.mode == "ask" and "was not run" in out


def test_y_runs_once_and_asks_again_next_time(agent, server, ws, monkeypatch):
    proj(ws, "deploy.md", "---\nallowed-tools: bash(echo*)\n---\ndeploy")
    agent.mode = "ask"
    seen = prompts_with(monkeypatch, "y", "yes")
    server.script = [{"text": "ok"}, {"text": "ok"}]
    repl.handle_command(agent, "/deploy")
    repl.handle_command(agent, "/deploy")
    assert len(seen) == 2 and len(server.requests) == 2


def test_a_stores_a_hash_and_a_later_edit_asks_again(agent, server, ws, monkeypatch):
    p = proj(ws, "deploy.md", "---\nallowed-tools: bash(echo*)\n---\ndeploy")
    agent.mode = "ask"
    seen = prompts_with(monkeypatch, "a")
    server.script = [{"text": "ok"}] * 4
    repl.handle_command(agent, "/deploy")
    assert len(seen) == 1
    stored = config.load_config()["trusted_projects"]
    assert len(stored) == 1 and list(list(stored.values())[0]["commands"].values()) == [settings.file_digest(p)]
    repl.handle_command(agent, "/deploy")                              # same content: no new prompt
    assert len(seen) == 1 and len(server.requests) == 2
    p.write_text("---\nallowed-tools: bash\n---\ndeploy everything")      # edited: asks again
    prompts_with(monkeypatch, "n")
    repl.handle_command(agent, "/deploy")
    assert len(server.requests) == 2


def test_the_hash_is_per_file_path(agent, server, ws, monkeypatch):
    body = "---\nallowed-tools: bash(echo*)\n---\ndo it"
    proj(ws, "first.md", body)
    proj(ws, "second.md", body)
    agent.mode = "ask"
    prompts_with(monkeypatch, "a")
    server.script = [{"text": "ok"}] * 3
    repl.handle_command(agent, "/first")
    seen = prompts_with(monkeypatch, "n")
    repl.handle_command(agent, "/second")                              # same content, different file: not trusted
    assert len(seen) == 1 and len(server.requests) == 1


def test_trust_for_a_command_is_per_project(agent, server, ws, tmp_path, monkeypatch):
    p = proj(ws, "deploy.md", "---\nallowed-tools: bash(echo*)\n---\ndeploy")
    prompts_with(monkeypatch, "a")
    agent.mode = "ask"
    server.script = [{"text": "ok"}]
    repl.handle_command(agent, "/deploy")
    assert settings.is_command_trusted(ws.root, p, settings.file_digest(p))
    assert not settings.is_command_trusted(tmp_path / "elsewhere", p, settings.file_digest(p))


@pytest.mark.parametrize("reply", ["", "no", "n", "x", "alwayz"])
def test_anything_else_declines_and_leaves_the_mode_alone(agent, server, ws, monkeypatch, reply):
    proj(ws, "risky.md", "---\nmode: auto\n---\ngo")
    agent.mode = "ask"
    prompts_with(monkeypatch, reply)
    repl.handle_command(agent, "/risky")
    assert agent.mode == "ask" and server.requests == [] and agent.perms.turn_allow == []


def test_eof_declines(agent, server, ws, monkeypatch):
    proj(ws, "risky.md", "---\nallowed-tools: bash\n---\ngo")
    agent.mode = "ask"

    def eof(*a, **k):
        raise EOFError
    monkeypatch.setattr(ui.console, "input", eof)
    repl.handle_command(agent, "/risky")
    assert server.requests == [] and agent.perms.turn_allow == []


@pytest.mark.parametrize("mode,current,asks", [("auto", "ask", True), ("edits", "ask", True), ("ask", "auto", True), ("auto", "auto", False),
                                               ("plan", "auto", False), ("plan", "ask", False)])
def test_mode_needs_a_confirmation_unless_it_is_plan_or_the_current_mode(agent, server, ws, monkeypatch, mode, current, asks):
    proj(ws, "m.md", f"---\nmode: {mode}\n---\ngo")
    agent.mode = current
    seen = prompts_with(monkeypatch, "n")
    server.script = [{"text": "ok"}]
    repl.handle_command(agent, "/m")
    assert (len(seen) == 1) is asks


def test_project_command_prompt_text_has_the_three_choices(agent, ws, monkeypatch):
    proj(ws, "g.md", "---\nallowed-tools: bash\n---\ngo")
    agent.mode = "ask"
    seen = prompts_with(monkeypatch, "n")
    repl.handle_command(agent, "/g")
    assert "\\[y]es once" in seen[0] and "\\[a]lways for this exact file" in seen[0] and "anything else = no" in seen[0]
