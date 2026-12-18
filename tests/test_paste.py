"""Ctrl+V paste, the clipboard reader, the resize redraw and the distribution rename. Offline; no real clipboard."""
import ctypes
import subprocess
import types

import pytest

pytest.importorskip("prompt_toolkit")
from prompt_toolkit.input import create_pipe_input  # noqa: E402
from prompt_toolkit.output import DummyOutput  # noqa: E402

from pycode import clipboard, inputline  # noqa: E402
from pycode.inputline import InputLine, make_history  # noqa: E402
from test_inputline import BUILTINS, ENTER, send_later  # noqa: E402
from test_packaging import DIST_NAME, ROOT  # noqa: E402

CTRL_V = "\x16"


@pytest.fixture
def agent(tmp_path):
    return types.SimpleNamespace(mode="ask", model="m", ws=types.SimpleNamespace(root=tmp_path), context_info=dict,
                                 save_sessions=False)


def paste(agent, clip, keys=CTRL_V + ENTER, history=None, hints=None):
    with create_pipe_input() as inp:
        il = InputLine(agent, BUILTINS, {}, history=history, input=inp, output=DummyOutput(), clipboard_reader=lambda: clip,
                       on_hint=(hints.append if hints is not None else lambda t: None))
        send_later(inp, keys)
        return il.ask()


@pytest.mark.parametrize("clip,expected", [
    ("hello", "hello"),
    ("one\ntwo\n", "one\ntwo\n"),
    ("a\r\nb\rc", "a\nb\nc"),
    ("a\x1b[31mb\x1b]0;t\x07c\x9bd\x00\te", "a[31mb]0;tcd\te"),
    ("x\ud800y", "x?y"),
    ("/exit\nplease", "/exit\nplease"),       # multi-line: the REPL does not run it as a command
    ("@a", "@a"),                              # no completion pop-up that would swallow Enter
])
def test_paste_then_enter_submits_the_cleaned_text(agent, clip, expected):
    assert paste(agent, clip) == expected


def test_paste_does_not_submit_and_leaves_the_cursor_at_the_end(agent):
    assert paste(agent, "one\ntwo", CTRL_V + "!" + ENTER) == "one\ntwo!"


def test_shift_insert_is_bound(agent):
    from prompt_toolkit.keys import Keys            # the Windows reader reports this key; a Linux pipe cannot send it
    with create_pipe_input() as inp:
        il = InputLine(agent, BUILTINS, {}, input=inp, output=DummyOutput())
        assert il.session.key_bindings.get_bindings_for_keys((Keys.ShiftInsert,))


def test_long_paste_is_capped(agent):
    assert paste(agent, "a" * (inputline.PASTE_CAP + 50)) == "a" * inputline.PASTE_CAP


@pytest.mark.parametrize("clip", [None, ""])
def test_nothing_to_paste(agent, clip, monkeypatch):
    hints = []
    monkeypatch.setattr(clipboard, "is_windows", lambda: False)
    assert paste(agent, clip, CTRL_V + "z" + ENTER, hints=hints) == "z" and hints == []
    monkeypatch.setattr(clipboard, "is_windows", lambda: True)
    assert paste(agent, clip, CTRL_V + "z" + ENTER, hints=hints) == "z" and hints == [inputline.PASTE_HINT]


def test_pasted_secret_is_not_written_to_history(agent, tmp_path):
    p = tmp_path / "history"
    assert paste(agent, "my password is\nhunter2", history=make_history(p)) == "my password is\nhunter2"
    assert not p.exists()


# -- the ctypes reader ---------------------------------------------------------------------------------------------

class Fn:
    def __init__(self, name, calls, result):
        self.name, self.calls, self.result = name, calls, result
        self.argtypes = self.restype = None

    def __call__(self, *args):
        self.calls.append(self.name)
        assert self.argtypes is not None and self.restype is not None
        r = self.result
        if isinstance(r, list):
            r = r.pop(0) if len(r) > 1 else r[0]
        if isinstance(r, Exception):
            raise r
        return r


def fake_windll(monkeypatch, **results):
    buf = ctypes.create_unicode_buffer("héllo")
    calls = []
    values = dict(OpenClipboard=1, GetClipboardData=1234, CloseClipboard=1, GlobalLock=ctypes.addressof(buf),
                  GlobalUnlock=1, GlobalSize=ctypes.sizeof(buf), **{})
    values.update(results)
    fns = {n: Fn(n, calls, v) for n, v in values.items()}
    user = ("OpenClipboard", "GetClipboardData", "CloseClipboard")
    windll = types.SimpleNamespace(user32=types.SimpleNamespace(**{n: fns[n] for n in user}),
                                   kernel32=types.SimpleNamespace(**{n: f for n, f in fns.items() if n not in user}))
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)
    monkeypatch.setattr(clipboard, "is_windows", lambda: True)
    monkeypatch.setattr(clipboard, "RETRY_DELAY", 0)
    return calls, fns, buf


def test_reader_reads_text_and_closes(monkeypatch):
    calls, fns, _buf = fake_windll(monkeypatch)
    assert clipboard.read_clipboard_text() == "héllo"
    assert calls[-2:] == ["GlobalUnlock", "CloseClipboard"]
    assert all(f.argtypes is not None and f.restype is not None for f in fns.values())


def test_reader_retries_a_busy_clipboard(monkeypatch):
    calls, _f, _buf = fake_windll(monkeypatch, OpenClipboard=[0, 0, 1])
    assert clipboard.read_clipboard_text() == "héllo" and calls.count("OpenClipboard") == 3


def test_reader_gives_up_without_closing_what_it_never_opened(monkeypatch):
    calls, _f, _buf = fake_windll(monkeypatch, OpenClipboard=0)
    assert clipboard.read_clipboard_text() is None
    assert calls == ["OpenClipboard"] * clipboard.TRIES


@pytest.mark.parametrize("broken", [{"GetClipboardData": None}, {"GlobalLock": None}, {"GetClipboardData": OSError()},
                                    {"GlobalSize": OSError()}, {"GlobalSize": 0}])
def test_reader_returns_none_and_closes_on_errors(monkeypatch, broken):
    calls, _f, _buf = fake_windll(monkeypatch, **broken)
    assert clipboard.read_clipboard_text() is None and calls[-1] == "CloseClipboard"


def test_reader_is_none_off_windows(monkeypatch):
    monkeypatch.setattr(clipboard, "is_windows", lambda: False)
    assert clipboard.read_clipboard_text() is None


# -- resize --------------------------------------------------------------------------------------------------------

def make(agent, inp, monkeypatch, cfg, windows=True, tty=True):
    monkeypatch.setattr(clipboard, "is_windows", lambda: windows)
    monkeypatch.setattr(inputline, "terminal_ok", lambda: tty)
    return InputLine(agent, BUILTINS, cfg, input=inp, output=DummyOutput())


@pytest.mark.parametrize("kw", [{"cfg": {"resize_redraw": False}}, {"cfg": {}, "windows": False}, {"cfg": {}, "tty": False}])
def test_resize_handler_not_installed(agent, monkeypatch, kw):
    with create_pipe_input() as inp:
        assert "_on_resize" not in vars(make(agent, inp, monkeypatch, **kw).session.app)


@pytest.mark.parametrize("fail", [False, True])
def test_resize_while_prompting(agent, monkeypatch, fail):
    with create_pipe_input() as inp:
        il = make(agent, inp, monkeypatch, {})
        app = il.session.app
        assert "_on_resize" in vars(app)
        seen = []

        def resize():
            if fail:                                  # our redraw breaks: the prompt must stay usable
                app.renderer.erase = lambda **kw: (_ for _ in ()).throw(OSError())
            app._on_resize()
            seen.append(True)
            app.renderer.__dict__.pop("erase", None)
            inp.send_text("ok" + ENTER)

        def schedule():
            app.loop.call_later(0.3, resize)

        assert app.run(pre_run=schedule) == "ok" and seen == [True]
        app._on_resize()                              # after the prompt has ended: does nothing, raises nothing


def test_resize_erases_the_prompt_rows_not_just_the_cursor_row(agent, monkeypatch):
    """The prompt's own rows are erased (up by its height) before the redraw: clearing from the cursor row
    down leaves the rows above it behind, which is what scattered the screen on Windows."""
    with create_pipe_input() as inp:
        il = make(agent, inp, monkeypatch, {})
        app = il.session.app
        calls = []

        def resize():
            real_redraw = app._redraw
            app.renderer.erase = lambda **kw: calls.append(("erase", kw))
            app._request_absolute_cursor_position = lambda: calls.append(("cpr",))
            app._redraw = lambda *a, **kw: calls.append(("redraw",))
            app._on_resize()
            app._redraw = real_redraw          # the render on Enter is not part of what we assert
            inp.send_text("ok" + ENTER)

        def schedule():
            app.loop.call_later(0.3, resize)

        assert app.run(pre_run=schedule) == "ok"
        assert calls == [("erase", {"leave_alternate_screen": False}), ("cpr",), ("redraw",)]


# -- rename --------------------------------------------------------------------------------------------------------

def test_old_distribution_name_and_hints_are_gone():
    assert DIST_NAME == "pycode-terminal-agent"
    old, hint = "pycode" + "-agent", "pip install \"pycode" + "["
    files = [ROOT / n for n in ("README.md", "RELEASING.md", "CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md", "pyproject.toml")]
    for folder in ("pycode", ".github", "tests", "scripts"):
        files += [p for p in (ROOT / folder).rglob("*") if p.suffix in (".py", ".md", ".yml", ".toml")]
    for p in files:
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace")
            assert old not in text and hint not in text, p
