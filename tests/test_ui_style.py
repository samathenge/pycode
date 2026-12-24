"""Part A of the calmer terminal look: narration, answer label, step rows, /last."""
import io
import json

import pytest
from rich.console import Console

from pycode import render, style, ui
from pycode.agent import Agent
from pycode.permissions import PermissionManager
from pycode.workspace import Workspace


def make_console(width=80, terminal=True, encoding="utf-8"):
    buf = io.TextIOWrapper(io.BytesIO(), encoding=encoding, newline="")
    con = Console(file=buf, width=width, height=40, force_terminal=terminal, color_system="truecolor" if terminal else None,
                  legacy_windows=False, _environ={})

    def text():
        buf.flush()
        return buf.buffer.getvalue().decode(encoding)
    return con, text


@pytest.fixture(autouse=True)
def look(monkeypatch):
    for name, value in (("rich_ui", True), ("quiet", False), ("secrets", set()), ("last", None), ("accent", style.DEFAULT_ACCENT)):
        monkeypatch.setattr(ui, name, value)


def use(monkeypatch, **kw):
    con, text = make_console(**kw)
    monkeypatch.setattr(ui, "console", con)
    return text


def agent(tmp_path, mode="auto"):
    a = Agent("openai", "m", "http://127.0.0.1:1/v1", "k", Workspace(str(tmp_path)), PermissionManager(tmp_path), mode=mode)
    a.spinner = False
    return a


def call(name, **args):
    return {"id": "1", "name": name, "args": json.dumps(args)}


def test_narration_is_capped_at_two_lines(monkeypatch):
    use(monkeypatch, width=40)
    lines = style.narration_lines("word " * 100, 40)
    assert len(lines) == 2 and lines[1].endswith("...") and all(len(x) < 40 and x.startswith("  | ") for x in lines)
    assert style.narration_lines("short", 40) == ["  | short"]


@pytest.mark.parametrize("narration", [True, False])
def test_restyle(monkeypatch, narration):
    text = use(monkeypatch)
    s = render.ReplyStream(ui.console, styled=True)
    s.feed("Hello there.")
    assert "pycode" in text()                       # label is out before the reply ends
    s.finish(narration=narration)
    after = text().split("\x1b[J")[-1] if narration else text()
    assert "Hello there." in after
    assert ("  | Hello there." in after) == narration
    if narration:
        assert "pycode" not in after


def test_scrolled_off_narration_stays_as_printed(monkeypatch):
    text = use(monkeypatch)
    s = render.ReplyStream(ui.console, styled=True)
    s.feed("line\n" * 60)
    s.finish(narration=True)
    assert "\x1b[J" not in text()


def test_success_and_failure_rows(tmp_path, monkeypatch):
    text = use(monkeypatch, terminal=True)
    monkeypatch.setattr(ui.console, "no_color", True)
    a = agent(tmp_path)
    style.print_step(a, "bash", {"command": "pytest -q"}, "exit code 0\nsecret output", 1.25)
    style.print_step(a, "bash", {"command": "pytest -q"}, "exit code 1\none\ntwo\nthree\nfour", 3.0)
    out = text()
    assert "1.2s" in out and "secret output" not in out and "full output: /last" in out
    assert "four" in out and "one" not in out


def test_denied_call(tmp_path, monkeypatch):
    text = use(monkeypatch)
    a = agent(tmp_path, mode="ask")
    a.no_prompt = True
    a.exec_tool(call("bash", command="echo hi"))
    assert "denied" in text() and "full output" not in text()
    assert style.outcome("Blocked: no") == "blocked" and style.outcome("The user denied this action.") == "denied"


def test_row_redacts_and_fits_narrow_width(tmp_path, monkeypatch):
    use(monkeypatch, width=30)
    ui.secrets = {"hunter2hunter2"}
    a = agent(tmp_path)
    tool, target = style.describe(a, "bash", {"command": "curl -H 'Authorization: Bearer abcdef123456' hunter2hunter2\n" + "x" * 200})
    assert "hunter2" not in target and "abcdef123456" not in target and "\n" not in target
    r = style.row("+", "green", tool, target, 0.2)
    assert r.cell_len <= 29 and r.plain.endswith("0.2s")


def test_ascii_symbols(monkeypatch):
    use(monkeypatch, encoding="cp437")
    assert style.symbols() == {"ok": "+", "fail": "x", "run": "*", "label": "*"}


@pytest.mark.parametrize("kw", [{"interactive": False}, {"interactive": True, "cfg": {"ui_style": "plain"}}])
def test_off_for_print_mode_and_plain(monkeypatch, kw):
    monkeypatch.delenv("CI", raising=False)
    use(monkeypatch)
    style.configure(kw.get("cfg", {}), kw["interactive"])
    assert not style.active()


def test_off_for_pipes(monkeypatch):
    use(monkeypatch, terminal=False)
    assert not style.active()


@pytest.mark.parametrize("value,want", [(None, style.DEFAULT_ACCENT), ("#336699", "#336699"), ("red", style.DEFAULT_ACCENT), (5, style.DEFAULT_ACCENT)])
def test_accent(value, want):
    style.configure({"ui_accent": value}, True)
    assert ui.accent == want


def test_last_keeps_the_unclipped_redacted_output(tmp_path, monkeypatch):
    text = use(monkeypatch)
    ui.secrets = {"topsecretvalue"}
    (tmp_path / "a.txt").write_text("topsecretvalue\n\x1b]0;x\x07end-marker\n")
    agent(tmp_path).exec_tool(call("read_file", path="a.txt"))
    style.print_last()
    out = text()
    assert "end-marker" in out and "topsecretvalue" not in out and "\x1b]0" not in out


def test_quiet_mode_shows_rows(tmp_path, monkeypatch):
    text = use(monkeypatch)
    ui.quiet = True
    (tmp_path / "a.txt").write_text("body-text\n")
    agent(tmp_path).exec_tool(call("read_file", path="a.txt"))
    assert "a.txt" in text() and "body-text" not in text()


@pytest.mark.parametrize("text", ["Your password should contain at least 12 characters.", "Token authentication is enabled.",
                                  "token = get_token(user)", "Set Authorization header first."])
def test_ordinary_text_is_not_rewritten(text):
    assert style.redact(text) == text


def test_command_values_are_hidden():
    for cmd in ("login --password hunter2abc", "API_KEY=abcdef123456 run", "curl -H 'Authorization: Bearer abcdef123456'"):
        out = style.redact(cmd, commands=True)
        assert "[redacted]" in out and "hunter2abc" not in out and "abcdef123456" not in out


def test_blank_reply_before_a_tool_call_prints_no_label(monkeypatch):
    text = use(monkeypatch)
    s = render.ReplyStream(ui.console, styled=True)
    s.feed("\n\n")
    s.finish(narration=True)
    assert "pycode" not in text()
