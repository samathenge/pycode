"""Output polish: Markdown re-render, spinner, usage line, untrusted text, interrupts, --output-format."""
import io
import json
import os
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from rich.console import Console

from pycode import cli, render, repl, ui

HIDE, SHOW = "\x1b[?25l", "\x1b[?25h"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def mk(monkeypatch, terminal=True, width=80, height=40):
    buf = io.StringIO()
    c = Console(file=buf, force_terminal=terminal, width=width, height=height, color_system="standard" if terminal else None, legacy_windows=False)
    monkeypatch.setattr(ui, "console", c)
    return buf


@pytest.fixture
def quietagent(agent):
    agent.spinner = False
    return agent


# -- markdown -------------------------------------------------------------------------------------------------
def test_markdown_replaces_streamed_text(quietagent, server, monkeypatch):
    buf = mk(monkeypatch)
    server.default = {"text": "# Hello\n\n- one\n- two\n\n`code`"}
    quietagent.run_turn("x")
    raw = buf.getvalue()
    assert "# Hello" in raw                                   # streamed plain first
    before, _, after = raw.partition("\x1b[J")                # then erased ...
    assert "\x1b[" in before and "A\r" in before
    assert "# Hello" not in after and "Hello" in after and "\u2022" in after      # ... and redrawn as Markdown


@pytest.mark.parametrize("case", ["pipe", "quiet", "subagent", "off", "tall"])
def test_markdown_not_applied(quietagent, server, monkeypatch, case):
    buf = mk(monkeypatch, terminal=case != "pipe", height=4 if case == "tall" else 40)
    server.default = {"text": "# Hello\n\nline\nline\nline\nline\nline\nline"}
    if case == "quiet":
        monkeypatch.setattr(ui, "quiet", True)
    if case == "subagent":
        quietagent.stream_output = False
    if case == "off":
        quietagent.markdown = False
    quietagent.run_turn("x")
    raw = buf.getvalue()
    assert "\x1b[J" not in raw
    if case in ("pipe", "off", "tall", "quiet"):
        assert "# Hello" in raw                                # streamed plain, never replaced
    if case == "pipe":
        assert "\x1b" not in raw
    if case == "subagent":
        assert "Hello" not in raw


def test_markdown_error_falls_back_to_plain(quietagent, server, monkeypatch):
    buf = mk(monkeypatch)
    monkeypatch.setattr(render, "PyMarkdown", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    server.default = {"text": "# Hello"}
    quietagent.run_turn("x")
    assert "\x1b[J" not in buf.getvalue() and "# Hello" in buf.getvalue()
    assert quietagent.messages[-1]["content"] == "# Hello"


def test_markdown_code_block_text_is_exact(monkeypatch):
    buf = mk(monkeypatch, width=100)
    rs = render.ReplyStream(ui.console, True)
    rs.feed("```python\nx = 1\n```\n")
    rs.finish()
    shown = buf.getvalue().partition("\x1b[J")[2]
    assert "x" in shown and "\u2502" not in shown and "\u250c" not in shown       # no box characters


# -- untrusted text --------------------------------------------------------------------------------------------
EVIL = "[red]x[/red] [link=http://e.com]l[/link] \x1b]0;pwned\x07 \x1b[31mred\x9b31m \x9d0;t\x9c ok"


@pytest.mark.parametrize("md", [False, True])
def test_reply_text_is_neutralised(quietagent, server, monkeypatch, md):
    buf = mk(monkeypatch, terminal=md)
    server.default = {"text": EVIL}
    quietagent.run_turn("x")
    raw = buf.getvalue()
    for bad in ("\x1b]", "\x07", "\x9b", "\x9d", "\x9c"):
        assert bad not in raw
    if not md:
        assert "\x1b" not in raw
    assert "[red]x[/red]" in raw or "[red]x[/red]" in raw.replace("\n", "")
    assert quietagent.messages[-1]["content"] == EVIL        # history keeps what the model said


def test_ui_helpers_strip_controls():
    s = ui.sanitize("a\x1b]0;t\x07b\tc\nd\x85\x9be\r")
    assert s == "a]0;tb\tc\nde"
    assert "\x1b" not in ui.escape("\x1b[31m[red]")


def test_tool_output_and_errors_are_neutralised(monkeypatch, agent):
    buf = mk(monkeypatch, terminal=False)
    cli.live_output("out \x1b]0;t\x07 \x9b1m [red]x[/red]\n")
    monkeypatch.setattr(agent, "run_turn", lambda t: (_ for _ in ()).throw(RuntimeError("bad \x1b]0;t\x07 \x1b[31m")))
    repl.run_prompt(agent, "x")
    raw = buf.getvalue()
    assert "\x1b" not in raw and "\x07" not in raw and "\x9b" not in raw
    assert "[red]x[/red]" in raw and "bad" in raw


# -- spinner ---------------------------------------------------------------------------------------------------
def test_spinner_before_text_and_during_tool(agent, server, monkeypatch):
    buf = mk(monkeypatch)
    agent.markdown = False
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]}, {"text": "all-done"}]
    agent.run_turn("x")
    raw = buf.getvalue()
    assert raw.count(HIDE) >= 3                                   # model wait, tool, model wait
    assert raw.count(HIDE) == raw.count(SHOW)                     # every spinner was stopped
    assert raw.rindex(SHOW, 0, raw.index("all-done")) > raw.rindex(HIDE, 0, raw.index("all-done"))   # stopped before the text


def test_spinner_off_or_not_terminal(agent, monkeypatch):
    buf = mk(monkeypatch)
    agent.spinner = False
    agent.run_turn("x")
    assert HIDE not in buf.getvalue()
    buf = mk(monkeypatch, terminal=False)
    agent.spinner = True
    agent.run_turn("x")
    assert "\x1b" not in buf.getvalue()


def test_spinner_not_in_quiet_mode(agent, monkeypatch):
    buf = mk(monkeypatch)
    monkeypatch.setattr(ui, "quiet", True)
    agent.run_turn("x")
    assert HIDE not in buf.getvalue()


def test_spinner_stopped_before_approval_prompt(agent, server, monkeypatch):
    buf = mk(monkeypatch)
    agent.mode = "ask"
    seen = []

    def fake_input(prompt=""):
        raw = buf.getvalue()
        seen.append(raw.count(HIDE) == raw.count(SHOW))
        return "y"
    monkeypatch.setattr(ui.console, "input", fake_input)
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]}, {"text": "fin"}]
    agent.run_turn("x")
    assert seen == [True]


def test_indicator_never_raises(monkeypatch):
    ind = render.Indicator(mk_console_plain(monkeypatch))
    ind.start(); ind.stop(); ind.stop()


def mk_console_plain(monkeypatch):
    return Console(file=io.StringIO(), force_terminal=True)


# -- interrupt -------------------------------------------------------------------------------------------------
def test_interrupt_mid_stream(quietagent, monkeypatch):
    buf = mk(monkeypatch)
    quietagent.spinner = True

    def stream():
        yield SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(content="part", tool_calls=None))])
        raise KeyboardInterrupt
    monkeypatch.setattr(quietagent.client.chat.completions, "create", lambda **kw: stream())
    quietagent.run_turn("hello")
    raw = buf.getvalue()
    assert "Interrupted." in raw and raw.count(HIDE) == raw.count(SHOW)
    assert "in " not in raw.split("Interrupted.")[1]                # no usage line after an interrupt
    assert quietagent.messages[-1] == {"role": "user", "content": "hello"}
    assert all(m["role"] != "tool" for m in quietagent.messages)


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX pid probe")
def test_interrupt_mid_tool_kills_process_tree_and_undo_works(quietagent, server, ws, monkeypatch):
    mk(monkeypatch, terminal=False)
    pidfile = ws.root / "pid.txt"
    cmd = f"{sys.executable} -c \"import os,time;open('pid.txt','w').write(str(os.getpid()));time.sleep(60)\""
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "a.txt", "content": "A\n"}},
                                     {"name": "bash", "args": {"command": cmd, "timeout": 100}}]}]

    def kicker():
        for _ in range(200):
            if pidfile.exists() and pidfile.read_text():
                break
            time.sleep(0.05)
        import _thread
        _thread.interrupt_main()
    threading.Thread(target=kicker, daemon=True).start()
    quietagent.run_turn("go")
    assert (ws.root / "a.txt").exists()
    pid = int(pidfile.read_text())
    deadline = time.time() + 10
    with pytest.raises(OSError):                                   # the child is gone (allow it a moment to be reaped)
        while time.time() < deadline:
            os.kill(pid, 0)
            time.sleep(0.1)
    calls = [c["id"] for m in quietagent.messages if m.get("tool_calls") for c in m["tool_calls"]]
    answered = [m["tool_call_id"] for m in quietagent.messages if m["role"] == "tool"]
    assert sorted(calls) == sorted(answered)                       # no half tool-calls
    repl.handle_command(quietagent, "/undo")
    assert not (ws.root / "a.txt").exists()


# -- usage line ------------------------------------------------------------------------------------------------
USAGE = {"prompt_tokens": 12300, "completion_tokens": 800, "total_tokens": 13100}


def run_usage(agent, server, monkeypatch, step, **attrs):
    buf = mk(monkeypatch)
    agent.spinner = agent.markdown = False
    for k, v in attrs.items():
        setattr(agent, k, v)
    server.script = [step]
    agent.run_turn("x")
    return buf.getvalue()


def test_usage_line_with_server_usage(agent, server, monkeypatch):
    raw = run_usage(agent, server, monkeypatch, {"text": "hi", "usage": USAGE})
    assert "in 12.3k \u00b7 out 0.8k \u00b7 ctx " in raw and "$" not in raw and "~" not in raw


def test_usage_line_estimate_marked(agent, server, monkeypatch):
    raw = run_usage(agent, server, monkeypatch, {"text": "hi"})
    assert "in ~" in raw and "out ~" in raw and "$" not in raw


def test_usage_line_with_pricing(agent, server, monkeypatch):
    raw = run_usage(agent, server, monkeypatch, {"text": "hi", "usage": USAGE}, pricing=(1.0, 2.0))
    assert "\u00b7 $0.014 \u00b7 session $0.014" in raw
    assert agent.session_cost() == pytest.approx(0.0139)


def test_usage_line_off_quiet_pipe_subagent(agent, server, monkeypatch):
    assert "ctx" not in run_usage(agent, server, monkeypatch, {"text": "hi", "usage": USAGE}, usage_line=False)
    monkeypatch.setattr(ui, "quiet", True)
    assert "ctx" not in run_usage(agent, server, monkeypatch, {"text": "hi", "usage": USAGE})
    monkeypatch.setattr(ui, "quiet", False)
    assert "ctx" not in run_usage(agent, server, monkeypatch, {"text": "hi", "usage": USAGE}, stream_output=False)
    buf = mk(monkeypatch, terminal=False)
    agent.stream_output = True
    server.script = [{"text": "hi", "usage": USAGE}]
    agent.run_turn("x")
    assert "ctx" not in buf.getvalue()


def test_usage_counts_subagent_once(agent, server, monkeypatch):
    u = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
    buf = mk(monkeypatch)
    agent.spinner = agent.markdown = False
    server.script = [{"tool_calls": [{"name": "task", "args": {"agent": "explore", "prompt": "p", "description": "d"}}], "usage": u},
                     {"text": "sub report", "usage": u}, {"text": "fin", "usage": u}]
    agent.run_turn("x")
    assert (agent.total_in, agent.total_out) == (300, 30)
    assert "in 0.3k \u00b7 out 30" in buf.getvalue()


def test_pricing_parse():
    assert render.parse_pricing({}) is None
    assert render.parse_pricing({"pricing": {"input_per_million": 0.0, "output_per_million": 0.0}}) is None
    assert render.parse_pricing({"pricing": {"input_per_million": "x"}}) is None
    assert render.parse_pricing({"pricing": {"input_per_million": 3, "output_per_million": 15}}) == (3.0, 15.0)
    assert render.fmt_tokens(12345) == "12.3k" and render.fmt_tokens(42) == "42"


def test_context_shows_totals_and_cost(agent, monkeypatch, capsys):
    from rich.console import Console as C
    monkeypatch.setattr(ui, "console", C(width=200))
    agent.total_in, agent.total_out, agent.pricing = 1_000_000, 0, (3.0, 15.0)
    repl.handle_command(agent, "/context")
    out = capsys.readouterr().out
    assert "1,000,000 tokens in" in out and "$3.00" in out


# -- --output-format ---------------------------------------------------------------------------------------------
KEY = "sk-secret-123456"


def run_cli(tmp_path, server, *args, config=True):
    home, work = tmp_path / "h", tmp_path / "w"
    (home / ".pycode").mkdir(parents=True, exist_ok=True)
    work.mkdir(exist_ok=True)
    if config:
        (home / ".pycode" / "config.json").write_text(json.dumps({"providers": {"custom": {"api_key": KEY}}}))
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=ROOT)
    return subprocess.run([sys.executable, "-m", "pycode", "--provider", "custom", "--base-url", server.url, "--model", "fake", *args],
                          cwd=str(work), env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)


def test_json_output(tmp_path, server):
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}},
                     {"text": "done \u00e9", "usage": {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12}}]
    r = run_cli(tmp_path, server, "-p", "hi", "--output-format", "json")
    assert r.returncode == 0, r.stderr
    obj = json.loads(r.stdout)                                      # the whole of stdout is one JSON object
    assert obj["result"] == "done \u00e9" and obj["model"] == "fake" and obj["turns"] == 2
    assert obj["tool_calls"] == [{"name": "bash", "ok": False}]     # ask mode in -p: denied, as today
    assert obj["usage"] == {"input_tokens": 14, "output_tokens": 5}
    assert obj["cost_usd"] is None and obj["is_error"] is False and obj["error"] is None
    assert set(obj) == {"result", "session_id", "model", "turns", "tool_calls", "usage", "cost_usd", "is_error", "error"}
    assert KEY not in r.stdout and "echo hi" not in r.stdout


def test_stream_json_output(tmp_path, server):
    server.script = [{"tool_calls": [{"name": "list_dir", "args": {"path": "."}}]}, {"text": "hello there"}]
    r = run_cli(tmp_path, server, "-p", "hi", "--output-format", "stream-json", "--mode", "auto")
    assert r.returncode == 0, r.stderr
    rows = [json.loads(line) for line in r.stdout.splitlines()]
    assert [x["type"] for x in rows] == ["tool", "text", "result"]
    assert rows[0] == {"type": "tool", "name": "list_dir", "ok": True}
    assert rows[-1]["result"] == "hello there" and rows[-1]["is_error"] is False
    assert KEY not in r.stdout


def test_json_failed_turn(tmp_path, server):
    server.script = [{"status": 401, "message": f"bad key {KEY}"}]
    r = run_cli(tmp_path, server, "-p", "hi", "--output-format", "json")
    assert r.returncode == 1
    obj = json.loads(r.stdout)
    assert obj["is_error"] is True and obj["error"] and KEY not in r.stdout


def test_json_missing_key_is_json_error(tmp_path, server):
    r = run_cli(tmp_path, server, "-p", "hi", "--output-format", "json", "--provider", "openai", "--base-url", "https://example.invalid/v1", config=False)
    assert r.returncode == 1 and json.loads(r.stdout)["is_error"] is True


def test_output_format_needs_p(tmp_path, server):
    r = run_cli(tmp_path, server, "--output-format", "json")
    assert r.returncode == 2 and "-p" in r.stderr and r.stdout == ""


def test_text_format_is_todays_output(tmp_path, server):
    a = run_cli(tmp_path, server, "-p", "hi")
    b = run_cli(tmp_path, server, "-p", "hi", "--output-format", "text")
    assert a.returncode == b.returncode == 0 and a.stdout == b.stdout == "ok\n"


def test_json_mode_never_prompts(agent, server, monkeypatch):
    agent.mode = "ask"
    agent.no_prompt = True
    agent.markdown = False
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: (_ for _ in ()).throw(AssertionError("prompted")))
    seen = []
    agent.events = lambda *a: seen.append(a)
    server.script = [{"tool_calls": [{"name": "bash", "args": {"command": "echo hi"}}]}, {"text": "fin"}]
    agent.run_turn("x")
    assert ("tool", "bash", False) in seen and agent.final_text() == "fin"
