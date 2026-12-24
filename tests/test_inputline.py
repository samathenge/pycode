"""The main prompt (pycode/inputline.py): history, multi-line, completion, status line, Ctrl+C/Ctrl+D, fallbacks.
prompt_toolkit is driven with a pipe input and a dummy output, so no terminal is needed."""
import os
import stat
import threading
import sys
import types

import pytest

pytest.importorskip("prompt_toolkit")
from prompt_toolkit.completion import CompleteEvent  # noqa: E402
from prompt_toolkit.document import Document  # noqa: E402
from prompt_toolkit.input import create_pipe_input  # noqa: E402
from prompt_toolkit.output import DummyOutput  # noqa: E402

from pycode import config, inputline, repl, ui  # noqa: E402
from pycode.inputline import InputLine, is_secret_line, make_history  # noqa: E402

BUILTINS = repl.BUILTIN_COMMANDS
UP, DOWN, ENTER, ALT_ENTER, CTRL_J, CTRL_C, CTRL_D = "\x1b[A", "\x1b[B", "\r", "\x1b\r", "\n", "\x03", "\x04"


def send_later(inp, text, delay=0.5):
    """Type after the prompt has started (history loads in the background; on Windows a key sent earlier is read first)."""
    t = threading.Timer(delay, inp.send_text, args=(text,))
    t.daemon = True
    t.start()


def ask(agent, keys, cfg=None, history=None, hints=None, later=False):
    """Type `keys` into a real prompt_toolkit session and return what it submits."""
    with create_pipe_input() as inp:
        il = InputLine(agent, BUILTINS, cfg or {}, history=history, input=inp, output=DummyOutput(),
                       on_hint=(hints.append if hints is not None else (lambda t: None)))
        (send_later if later else (lambda i, k: i.send_text(k)))(inp, keys)
        return il.ask()


def complete(completer, text):
    return list(completer.get_completions(Document(text, len(text)), CompleteEvent(completion_requested=True)))


# -- secrets -------------------------------------------------------------------------------------------------------

SECRET_LINES = [
    "run it with --env API=1", "export OPENAI_API_KEY=abc", "set api-key to x", "my apikey is here", "the token is abc", "a Token here",
    "client secret value", "password: hunter2", "curl -H 'Authorization: Bearer abc.def'", "Bearer abc", "key sk-abcdefgh12345678",
    "key sk-ant-api03-abcdefghij", "nvapi-abcdefghijklmnop", "ghp_abcdefghijklmnopqrstuvwx", "github_pat_11ABCDEFG0abcdef",
    "/provider openai sk-x", "/provider", "/search key", "/search key brave", "/key", "/key abc", "/mcp add foo -- npx srv", "/MCP ADD foo",
    "AKIAABCDEFGHIJKLMNOP",
]
SAFE_LINES = ["fix the bug in main.py", "/help", "/mcp", "/mcp tools", "/search backend brave", "/keys are nice", "ask-me about the task-list", "/providers x"]


@pytest.mark.parametrize("line", SECRET_LINES)
def test_secret_lines_are_refused(line):
    assert is_secret_line(line)


@pytest.mark.parametrize("line", SAFE_LINES)
def test_ordinary_lines_are_kept(line):
    assert not is_secret_line(line)


def test_secret_lines_never_reach_file_or_memory(tmp_path):
    p = tmp_path / "h"
    h = make_history(p)
    for line in SECRET_LINES:
        h.append_string(line)
    assert not p.exists()
    assert h.get_strings() == []


# -- history file --------------------------------------------------------------------------------------------------

def test_history_file_is_private_and_roundtrips(tmp_path):
    p = tmp_path / "sub" / "history"
    h = make_history(p)
    h.append_string("first")
    h.append_string("two\nlines")
    h.append_string("/help")
    assert p.exists()
    if os.name != "nt":
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
    again = make_history(p)
    assert list(again.load_history_strings()) == ["/help", "two\nlines", "first"]      # newest first, multi-line kept


def test_history_keeps_at_most_limit_entries(tmp_path):
    p = tmp_path / "history"
    h = make_history(p, limit=5)
    for i in range(12):
        h.append_string(f"line {i}")
    assert list(make_history(p, limit=5).load_history_strings()) == [f"line {i}" for i in (11, 10, 9, 8, 7)]
    assert inputline.HISTORY_LIMIT == 1000


def test_history_skips_consecutive_duplicates_only(tmp_path):
    p = tmp_path / "history"
    h = make_history(p)
    for line in ("a", "a", "b", "a", "a"):
        h.append_string(line)
    assert list(make_history(p).load_history_strings()) == ["a", "b", "a"]
    h2 = make_history(p)                      # a fresh session: the last stored line still counts as the previous one
    list(h2.load_history_strings())
    h2.append_string("a")
    assert list(make_history(p).load_history_strings()) == ["a", "b", "a"]


def test_history_path_is_under_the_config_folder(isolated_home):
    assert inputline.history_path() == isolated_home / "history"


@pytest.mark.parametrize("how", ["no_session", "save_sessions", "history"])
def test_history_off_writes_nothing(agent, isolated_home, how):
    cfg = {}
    if how == "no_session":
        agent.save_sessions = False
    elif how == "save_sessions":
        cfg["save_sessions"] = False
    else:
        cfg["history"] = False
    assert ask(agent, "hello" + ENTER, cfg) == "hello"
    assert not (isolated_home / "history").exists()
    # still works inside the session (in memory)
    with create_pipe_input() as inp:
        il = InputLine(agent, BUILTINS, cfg, input=inp, output=DummyOutput())
        inp.send_text("one" + ENTER)
        il.ask()
        send_later(inp, UP + ENTER)
        assert il.ask() == "one"
    assert not (isolated_home / "history").exists()


def test_history_on_by_default_writes_the_file(agent, isolated_home):
    assert ask(agent, "remember me" + ENTER) == "remember me"
    assert "remember me" in (isolated_home / "history").read_text(encoding="utf-8")


def test_up_arrow_recalls_the_previous_line(agent, isolated_home):
    with create_pipe_input() as inp:
        il = InputLine(agent, BUILTINS, {}, input=inp, output=DummyOutput())
        inp.send_text("first one" + ENTER)
        il.ask()
        inp.send_text("second" + ENTER)
        il.ask()
        send_later(inp, UP + ENTER)
        assert il.ask() == "second"
        send_later(inp, UP + UP + ENTER)
        assert il.ask() == "first one"


def test_history_is_loaded_across_sessions(agent, isolated_home):
    ask(agent, "from yesterday" + ENTER)
    assert ask(agent, UP + ENTER, later=True) == "from yesterday"


def test_slash_commands_are_stored_but_secret_commands_are_not(agent, isolated_home):
    ask(agent, "/help" + ENTER)
    ask(agent, "/provider custom" + ENTER)
    ask(agent, "/mcp add x -- npx y" + ENTER)
    text = (isolated_home / "history").read_text(encoding="utf-8")
    assert "/help" in text and "/provider" not in text and "mcp add" not in text


# -- multi-line ----------------------------------------------------------------------------------------------------

def test_enter_submits(agent):
    assert ask(agent, "hello" + ENTER) == "hello"


@pytest.mark.parametrize("newline", [ALT_ENTER, CTRL_J])
def test_alt_enter_and_ctrl_j_add_a_newline(agent, newline):
    assert ask(agent, "one" + newline + "two" + ENTER) == "one\ntwo"


def test_trailing_backslash_continues_and_is_dropped(agent):
    assert ask(agent, "first\\" + ENTER + "second\\" + ENTER + "third" + ENTER) == "first\nsecond\nthird"


def test_a_pasted_block_is_one_prompt(agent):
    pasted = "\x1b[200~line one\nline two\r\nline three\x1b[201~"
    assert ask(agent, pasted + ENTER) == "line one\nline two\nline three"


def test_paste_alone_is_not_submitted(agent):
    with create_pipe_input() as inp:
        il = InputLine(agent, BUILTINS, {}, input=inp, output=DummyOutput())
        inp.send_text("\x1b[200~a\nb\nc\x1b[201~")
        inp.send_text(" d" + ENTER)
        assert il.ask() == "a\nb\nc d"


def test_repl_sends_multiline_unchanged_and_refuses_multiline_slash(agent, monkeypatch, capsys):
    sent, handled = [], []

    class Reader:
        def __init__(self, lines):
            self.lines = list(lines)

        def ask(self):
            if not self.lines:
                raise EOFError
            return self.lines.pop(0)

    reader = Reader(["  review this:\nline 2\n  line 3  ", "/help\nplease", "# Heading\nbody", "/exit"])
    monkeypatch.setattr(repl.inputline, "create", lambda *a, **k: reader)
    monkeypatch.setattr(repl, "run_prompt", lambda a, t: sent.append(t))
    monkeypatch.setattr(repl, "handle_command", lambda a, l: handled.append(l) or ("exit" if l == "/exit" else None))
    monkeypatch.setattr(repl, "save_note", lambda a, n: handled.append("NOTE " + n) or True)
    monkeypatch.setattr(repl, "banner", lambda a: None)
    repl.repl(agent)
    assert sent == ["review this:\nline 2\n  line 3", "# Heading\nbody"]
    assert handled == ["/exit"]                       # the multi-line slash line and the multi-line "# " line did nothing special
    assert "single line" in capsys.readouterr().out


# -- completion ----------------------------------------------------------------------------------------------------

def slash(agent):
    return inputline.make_slash_completer(lambda: agent.ws.root, sorted(BUILTINS), ttl=0)


def test_every_builtin_command_has_a_description():
    assert not [b for b in BUILTINS if not inputline.BUILTIN_DESCRIPTIONS.get(b)]


def test_slash_completer_offers_builtins_with_descriptions(agent):
    got = {c.text: c for c in complete(slash(agent), "/")}
    assert {"/help", "/mode", "/mcp", "/exit"} <= set(got)
    assert "conversation" in got["/context"].display_meta_text
    assert [c.text for c in complete(slash(agent), "/he")] == ["/help"]
    assert complete(slash(agent), "/he")[0].start_position == -3
    assert complete(slash(agent), "/zzz") == []


def test_slash_completer_only_at_the_start_and_before_a_space(agent):
    comp = slash(agent)
    assert complete(comp, "say /he") == []
    assert complete(comp, " /he") == []
    assert complete(comp, "/mode a") == []
    assert complete(comp, "line one\n/he") == []


def test_slash_completer_offers_custom_commands_and_skills(agent):
    root = agent.ws.root
    (root / ".pycode" / "commands").mkdir(parents=True)
    (root / ".pycode" / "commands" / "review.md").write_text("---\ndescription: Review the diff\nargument-hint: [file]\n---\nReview $ARGUMENTS\n", encoding="utf-8")
    sk = root / ".pycode" / "skills" / "pdfy"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: pdfy\ndescription: Make PDFs from notes\n---\nbody\n", encoding="utf-8")
    hidden = root / ".pycode" / "skills" / "modelonly"
    hidden.mkdir(parents=True)
    (hidden / "SKILL.md").write_text("---\nname: modelonly\ndescription: x\nuser-invocable: false\n---\nbody\n", encoding="utf-8")
    got = {c.text: c.display_meta_text for c in complete(slash(agent), "/")}
    assert "Review the diff" in got["/review"] and "[file]" in got["/review"]
    assert "Make PDFs" in got["/pdfy"]
    assert "/modelonly" not in got


def test_slash_completer_picks_up_a_new_command_file_without_restart(agent):
    comp = inputline.make_slash_completer(lambda: agent.ws.root, sorted(BUILTINS), ttl=60)
    assert complete(comp, "/") and "/later" not in [c.text for c in complete(comp, "/")]
    d = agent.ws.root / ".pycode" / "commands"
    d.mkdir(parents=True)
    (d / "later.md").write_text("---\ndescription: added later\n---\nbody\n", encoding="utf-8")
    assert "/later" in [c.text for c in complete(comp, "/")]        # a fresh "/" refreshes, even inside the cache time


def test_slash_completion_does_not_use_up_the_warn_once_memory(agent):
    d = agent.ws.root / ".pycode" / "commands"
    d.mkdir(parents=True)
    (d / "help.md").write_text("body", encoding="utf-8")             # shadowed by the built-in /help: a warning
    complete(slash(agent), "/")
    from pycode import commands
    _found, warnings = commands.discover(agent.ws.root, BUILTINS)
    assert any("built-in" in w for w in warnings)


def mention(agent, cap=200):
    return inputline.make_mention_completer(lambda: agent.ws, cap=cap)


def make_tree(root):
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("x", encoding="utf-8")
    (root / "src" / "util.py").write_text("x", encoding="utf-8")
    (root / "README.md").write_text("x", encoding="utf-8")
    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / "node_modules" / "pkg" / "i.js").write_text("x", encoding="utf-8")
    (root / "my notes").mkdir()
    (root / "my notes" / "a b.txt").write_text("x", encoding="utf-8")
    (root / "my notes" / "plain.txt").write_text("x", encoding="utf-8")
    (root / "a file.txt").write_text("x", encoding="utf-8")


def texts(items):
    return [c.text for c in items]


def test_mention_completer_lists_relative_names_folders_first(agent):
    make_tree(agent.ws.root)
    got = complete(mention(agent), "look at @")
    t = texts(got)
    assert "src/" in t and "README.md" in t
    assert t.index("src/") < t.index("README.md")                   # folders first
    assert "node_modules/" not in t and not any(".git" in x for x in t)
    assert texts(complete(mention(agent), "@sr")) == ["src/"]
    assert texts(complete(mention(agent), "@src/")) == ["app.py", "util.py"]
    assert texts(complete(mention(agent), "@src/u")) == ["util.py"]
    assert complete(mention(agent), "@sr")[0].start_position == -2


def test_mention_completer_skips_skip_dirs_and_never_walks_into_them(agent):
    make_tree(agent.ws.root)
    assert complete(mention(agent), "@node_modules/") == []
    assert complete(mention(agent), "@node_modules/pk") == []


def test_mention_completer_ignores_emails_and_plain_text(agent):
    make_tree(agent.ws.root)
    assert complete(mention(agent), "mail me@") == []
    assert complete(mention(agent), "plain words") == []
    assert complete(mention(agent), "x/@") == []


def test_mention_completer_cap(agent):
    for i in range(30):
        (agent.ws.root / f"f{i:02d}.txt").write_text("x", encoding="utf-8")
    assert len(complete(mention(agent, cap=10), "@")) == 10
    assert len(complete(mention(agent), "@")) == 30
    assert inputline.COMPLETE_CAP == 200


def test_mention_completer_quotes_names_with_spaces(agent):
    make_tree(agent.ws.root)
    got = complete(mention(agent), "@a")
    assert texts(got) == ['@"a file.txt"']                           # quoting as @file expects; replaces the whole mention
    assert got[0].start_position == -2
    d = complete(mention(agent), "@my")
    assert texts(d) == ['@"my notes/']                               # a folder stays open so you can go on
    inside = complete(mention(agent), '@"my notes/a')
    assert texts(inside) == ['a b.txt"']                             # inside quotes: finish the name and close the quote
    assert texts(complete(mention(agent), '@"my notes/')) == ['a b.txt"', 'plain.txt"']


def test_mention_completer_hides_dotfiles_unless_asked(agent):
    (agent.ws.root / ".env.example").write_text("x", encoding="utf-8")
    (agent.ws.root / "visible.txt").write_text("x", encoding="utf-8")
    assert texts(complete(mention(agent), "@")) == ["visible.txt"]
    assert texts(complete(mention(agent), "@.")) == [".env.example"]


def test_mention_completer_stays_inside_the_project(agent):
    assert complete(mention(agent), "@../") == []


def test_mention_completer_git_mode_respects_gitignore(agent):
    import shutil
    import subprocess
    if not shutil.which("git"):
        pytest.skip("git not installed")
    root = agent.ws.root
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / ".gitignore").write_text("secret.txt\nbuild_out/\n", encoding="utf-8")
    (root / "secret.txt").write_text("x", encoding="utf-8")
    (root / "build_out").mkdir()
    (root / "keep.txt").write_text("x", encoding="utf-8")
    t = texts(complete(mention(agent), "@"))
    assert "keep.txt" in t and "secret.txt" not in t and "build_out/" not in t and ".git/" not in t


def test_completion_errors_never_escape(agent):
    comp = inputline.make_mention_completer(lambda: 1 / 0)
    assert complete(comp, "@x") == []
    comp2 = inputline.make_slash_completer(lambda: 1 / 0, [])
    assert complete(comp2, "/x") == []


def test_tab_opens_the_list_but_inserts_nothing(agent):
    make_tree(agent.ws.root)
    assert ask(agent, "see @READ" + ENTER) == "see @READ"                                   # typing alone never inserts
    assert ask(agent, "hello\t" + ENTER) == "hello"                                         # Tab on ordinary text adds nothing


# -- toolbar -------------------------------------------------------------------------------------------------------

def test_toolbar_for_each_mode(agent):
    agent.mode = "ask"
    t = inputline.toolbar_text(agent, 100)
    assert t.startswith(" ask") and "fake" in t and "ctx " in t and agent.ws.root.name in t
    agent.mode = "plan"
    assert " plan " in inputline.toolbar_text(agent, 100) + " "
    agent.mode = "auto"
    ui.quiet = True
    assert "auto (quiet)" in inputline.toolbar_text(agent, 100)
    ui.quiet = False
    assert "quiet" not in inputline.toolbar_text(agent, 100)
    styles = {t: s for s, t in inputline.toolbar_fragments(agent, 100)}
    assert "yellow" in styles["auto"]
    agent.mode = "plan"
    styles = {t: s for s, t in inputline.toolbar_fragments(agent, 100)}
    assert "cyan" in styles["plan"]


def test_toolbar_fits_narrow_widths(agent):
    agent.mode = "ask"
    agent.model = "a-rather-long-model-name-v2"
    for w in (100, 60, 40, 30, 20, 12):
        t = inputline.toolbar_text(agent, w)
        assert len(t) <= max(10, w - 1), (w, t)
        assert "ask" in t
    assert "ctx" in inputline.toolbar_text(agent, 30)
    assert agent.ws.root.name not in inputline.toolbar_text(agent, 30)       # the folder goes first


def test_toolbar_before_any_model_usage(agent):
    assert agent.last_prompt_tokens is None
    import re
    assert re.search(r"ctx [0-5]%", inputline.toolbar_text(agent, 100))       # the system prompt and tool schemas are the fixed start


def test_toolbar_shows_context_percent(agent):
    agent.window = 20_000
    agent.messages.append({"role": "user", "content": "x" * 35_000})      # about 10,000 tokens on top of the fixed prompt and tool schemas
    pct = agent.context_info()["percent"]
    assert 45 <= pct <= 90
    assert f"ctx {pct}%" in inputline.toolbar_text(agent, 100)


def test_toolbar_mcp_count(agent):
    conn = lambda state: types.SimpleNamespace(state=state)           # noqa: E731
    agent.mcp = types.SimpleNamespace(conns={"a": conn("ready"), "b": conn("ready")})
    assert "mcp 2" in inputline.toolbar_text(agent, 100)
    agent.mcp = types.SimpleNamespace(conns={"a": conn("ready"), "b": conn("starting")})
    assert "mcp 1/2" in inputline.toolbar_text(agent, 100)
    agent.mcp = types.SimpleNamespace(conns={"a": conn("starting")})
    assert "mcp" not in inputline.toolbar_text(agent, 100)
    agent.mcp = types.SimpleNamespace(conns={})
    assert "mcp" not in inputline.toolbar_text(agent, 100)


def test_toolbar_git_branch(agent):
    (agent.ws.root / ".git").mkdir()
    (agent.ws.root / ".git" / "HEAD").write_text("ref: refs/heads/feature/x\n", encoding="utf-8")
    inputline._BRANCH_CACHE.clear()
    assert f"{agent.ws.root.name} (feature/x)" in inputline.toolbar_text(agent, 100)
    inputline._BRANCH_CACHE.clear()
    (agent.ws.root / ".git" / "HEAD").write_text("0123456789abcdef\n", encoding="utf-8")
    assert "(0123456)" in inputline.toolbar_text(agent, 100)


def test_toolbar_errors_give_an_empty_bar(agent, monkeypatch):
    monkeypatch.setattr(inputline, "_toolbar_fragments", lambda a, w: 1 / 0)
    assert inputline.toolbar_fragments(agent, 80) == []
    assert inputline.toolbar_text(agent, 80) == ""
    monkeypatch.undo()
    agent.ws = None                                                   # a broken agent, real code path
    assert inputline.toolbar_fragments(agent, 80) == []


def test_status_line_false_removes_the_toolbar(agent):
    with create_pipe_input() as inp:
        on = InputLine(agent, BUILTINS, {}, input=inp, output=DummyOutput())
        off = InputLine(agent, BUILTINS, {"status_line": False}, input=inp, output=DummyOutput())
    assert on.session.bottom_toolbar is not None and off.session.bottom_toolbar is None


# -- Ctrl+C / Ctrl+D -----------------------------------------------------------------------------------------------

def test_ctrl_c_clears_a_non_empty_line(agent):
    hints = []
    assert ask(agent, "typed text" + CTRL_C + ENTER, hints=hints) == ""
    assert hints == []
    assert ask(agent, "typed" + CTRL_C + "fresh" + ENTER) == "fresh"


def test_ctrl_c_on_an_empty_line_hints_then_second_exits(agent):
    hints = []
    assert ask(agent, CTRL_C + "go" + ENTER, hints=hints) == "go"
    assert hints == [inputline.HINT] and "Ctrl+C again" in hints[0]
    hints = []
    with pytest.raises(KeyboardInterrupt):
        ask(agent, CTRL_C + CTRL_C, hints=hints)
    assert hints == [inputline.HINT]


def test_second_ctrl_c_after_two_seconds_only_hints_again(agent):
    ticks = iter([100.0, 103.0])                         # the two presses are 3 seconds apart
    hints = []
    with create_pipe_input() as inp:
        il = InputLine(agent, BUILTINS, {}, input=inp, output=DummyOutput(), on_hint=hints.append)
        il.clock = lambda: next(ticks)
        inp.send_text(CTRL_C + CTRL_C + "ok" + ENTER)
        assert il.ask() == "ok"
    assert len(hints) == 2


def test_ctrl_d_on_an_empty_line_exits(agent):
    with pytest.raises(EOFError):
        ask(agent, CTRL_D)


def test_ctrl_d_on_a_non_empty_line_does_not_exit(agent):
    assert ask(agent, "ab" + CTRL_D + ENTER) == "ab"


# -- look, fallbacks -----------------------------------------------------------------------------------------------

def test_prompt_text_and_colours(agent):
    with create_pipe_input() as inp:
        il = InputLine(agent, BUILTINS, {}, input=inp, output=DummyOutput())
    agent.mode = "ask"
    assert il._message() == [("fg:ansigreen bold", "> ")]
    agent.mode = "plan"
    assert il._message() == [("fg:ansicyan bold", "plan> ")]


def test_no_color_is_respected(agent, monkeypatch):
    from prompt_toolkit.output import ColorDepth
    monkeypatch.setenv("NO_COLOR", "1")
    assert ColorDepth.from_env() == ColorDepth.DEPTH_1_BIT               # (ColorDepth.default() opens the real console: not in CI)
    with create_pipe_input() as inp:
        InputLine(agent, BUILTINS, {}, input=inp, output=DummyOutput())       # builds with the no-colour style without error


def test_not_a_terminal_gives_the_plain_prompt(agent, monkeypatch):
    monkeypatch.delenv(inputline.PLAIN_ENV, raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert inputline.create(agent, BUILTINS) is None
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
    assert inputline.create(agent, BUILTINS) is None


def test_plain_input_env_and_dumb_terminal_force_the_plain_prompt(agent, monkeypatch):
    monkeypatch.setattr(inputline, "terminal_ok", inputline.terminal_ok)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.delenv(inputline.PLAIN_ENV, raising=False)
    monkeypatch.setenv("TERM", "xterm")
    assert inputline.terminal_ok()
    monkeypatch.setenv(inputline.PLAIN_ENV, "1")
    assert not inputline.terminal_ok()
    monkeypatch.delenv(inputline.PLAIN_ENV)
    monkeypatch.setenv("TERM", "dumb")
    assert not inputline.terminal_ok()


def test_failure_to_start_falls_back_with_one_dim_line(agent, monkeypatch, capsys):
    monkeypatch.setattr(inputline, "terminal_ok", lambda: True)

    def boom(*a, **k):
        raise RuntimeError("no console")
    monkeypatch.setattr(inputline, "InputLine", boom)
    assert inputline.create(agent, BUILTINS) is None
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "plain prompt" in out and "no console" not in out


def test_import_failure_of_prompt_toolkit_falls_back_cleanly(agent, monkeypatch, capsys):
    monkeypatch.setattr(inputline, "terminal_ok", lambda: True)
    for name in [m for m in sys.modules if m == "prompt_toolkit" or m.startswith("prompt_toolkit.")]:
        monkeypatch.setitem(sys.modules, name, None)            # `import prompt_toolkit...` now raises ImportError
    assert inputline.create(agent, BUILTINS) is None
    assert "plain prompt" in capsys.readouterr().out


def test_runtime_failure_switches_to_the_plain_prompt(agent, monkeypatch, capsys):
    class Broken:
        def ask(self):
            raise OSError("console went away")
    monkeypatch.setattr(repl.inputline, "create", lambda *a, **k: Broken())
    monkeypatch.setattr(repl, "banner", lambda a: None)
    answers = iter(["/exit"])
    monkeypatch.setattr(ui.console, "input", lambda p="", **k: next(answers))
    repl.repl(agent)
    assert "plain prompt" in capsys.readouterr().out


def test_plain_prompt_is_unchanged_when_not_a_terminal(agent, monkeypatch, capsys):
    """No reader: the loop asks with console.input exactly as before ("\\n" + the coloured prompt)."""
    asked = []
    monkeypatch.setattr(repl.inputline, "create", lambda *a, **k: None)
    monkeypatch.setattr(repl, "banner", lambda a: None)
    lines = iter(["", "/exit"])
    monkeypatch.setattr(ui.console, "input", lambda p="", **k: asked.append(p) or next(lines))
    repl.repl(agent)
    assert asked == ["\n[bold green]> [/]", "\n[bold green]> [/]"]


def test_approval_prompts_still_use_console_input():
    import inspect
    from pycode import agent as agent_mod, trust
    assert "console.input" in inspect.getsource(agent_mod) and "console.input" in inspect.getsource(trust)
    assert "inputline" not in inspect.getsource(agent_mod) and "inputline" not in inspect.getsource(trust)


# -- one end-to-end run on a real pseudo-terminal -------------------------------------------------------------------

@pytest.mark.skipif(os.name == "nt", reason="pexpect needs a POSIX terminal")
def test_real_terminal_session(tmp_path, server):
    pexpect = pytest.importorskip("pexpect")
    home, work = tmp_path / "h", tmp_path / "w"
    home.mkdir()
    work.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k != inputline.PLAIN_ENV}
    env.update(HOME=str(home), USERPROFILE=str(home), COLUMNS="100", LINES="30", TERM="xterm-256color", CI="1",
               PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env.pop("NO_COLOR", None)
    args = ["-m", "pycode", "--provider", "custom", "--base-url", server.url, "--model", "fake", "--api-key", "k", "--mode", "auto"]
    c = pexpect.spawn(sys.executable, args, env=env, encoding="utf-8", timeout=30, cwd=str(work), dimensions=(30, 100))
    c.expect("for commands")
    c.expect("> ")
    c.send("/help\r")
    c.expect("Input line")
    server.script = [{"text": "multi reply"}]
    c.send("first\x1b\rsecond\r")                  # Alt+Enter between two lines, Enter submits
    c.expect("multi reply")
    assert "first\nsecond" in server.requests[-1]["messages"][-1]["content"]
    c.send("/exit\r")
    c.expect(pexpect.EOF, timeout=30)
    hist = (home / ".pycode" / "history").read_text(encoding="utf-8")
    assert "+first" in hist and "+second" in hist and "/exit" in hist


def test_in_memory_history_keeps_a_line_added_before_the_first_load():
    """On Windows a line can be submitted before the background history load runs; the load must not drop it."""
    import asyncio
    h = inputline.make_history(None)
    h.append_string("early")

    async def run():
        return [x async for x in h.load()]
    assert asyncio.run(run()) == ["early"]
