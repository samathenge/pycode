"""Brief 18: permissions of new files, and the warning when auto mode and MCP tools are both active."""
import json
import os
import stat
import sys
import threading

import pytest

from pycode import config, repl, ui
from test_mcp import entry, script, start  # noqa: F401  (fixtures: the fake MCP server)
from test_output import run_cli

posix = pytest.mark.skipif(os.name == "nt", reason="mode bits are POSIX only")
WARN = "Warning: auto mode is on"


def mode_of(p):
    return stat.S_IMODE(os.stat(p).st_mode)


@pytest.fixture
def umask():
    old = os.umask(0o022)
    yield os.umask
    os.umask(old)


@posix
@pytest.mark.parametrize("mask", [0o022, 0o002, 0o077])
def test_new_file_follows_the_umask(tmp_path, umask, mask):
    umask(mask)
    config.atomic_write(tmp_path / "f.json", "{}")
    assert mode_of(tmp_path / "f.json") == 0o666 & ~mask
    assert os.listdir(tmp_path) == ["f.json"]


@posix
@pytest.mark.parametrize("mode", [0o600, 0o640, 0o755])
def test_existing_file_keeps_its_mode(tmp_path, umask, mode):
    p = tmp_path / "f"
    p.write_text("old")
    p.chmod(mode)
    config.atomic_write(p, "new")
    assert mode_of(p) == mode and p.read_text() == "new"


@posix
@pytest.mark.parametrize("private,existing,temp_mode", [(True, None, 0o600), (True, 0o644, 0o600), (False, 0o600, 0o600)])
def test_secret_content_is_never_readable_by_others(tmp_path, umask, monkeypatch, private, existing, temp_mode):
    umask(0)
    p = tmp_path / "f"
    if existing is not None:
        p.write_text("old")
        p.chmod(existing)
    seen, real = [], os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: seen.append(mode_of(a)) or real(a, b))
    config.atomic_write(p, "secret", private=private)
    assert seen == [temp_mode] and mode_of(p) == (0o600 if private else existing)


@posix
def test_failed_write_of_a_new_file_leaves_nothing(tmp_path, monkeypatch):
    def boom(fd):
        raise OSError("disk full")
    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(OSError):
        config.atomic_write(tmp_path / "f", "x")
    assert os.listdir(tmp_path) == []


@posix
def test_dangling_link_creates_its_target_with_the_umask(tmp_path, umask):
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "target")
    config.atomic_write(link, "x")
    assert link.is_symlink() and mode_of(tmp_path / "target") == 0o644


# -- the warning -----------------------------------------------------------------------------------------------------------
def warnings(capsys):
    got = capsys.readouterr()
    return [l for l in (got.out + got.err).splitlines() if l.startswith(WARN)]


@pytest.fixture
def quiet_agent(agent, start, capsys):
    """An agent in `mode` with a manager over `servers`, wired as the CLI does it."""
    def do(servers, mode="ask", **kw):
        agent.mcp = start(servers, **kw)
        agent.mode = mode
        ui.quiet = True
        return agent
    return do


@pytest.mark.parametrize("command", ["/auto", "/mode auto"])
def test_switching_to_auto_warns_once_per_period(quiet_agent, script, monkeypatch, capsys, command):
    a = quiet_agent({"good": entry(script), "two": entry(script)})
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "n")
    capsys.readouterr()
    repl.handle_command(a, command)
    got = warnings(capsys)
    assert len(got) == 1 and "from good, two can act" in got[0]
    repl.handle_command(a, command)
    a.mcp.warn_auto()
    assert warnings(capsys) == []
    repl.handle_command(a, "/mode ask")
    repl.handle_command(a, command)
    assert len(warnings(capsys)) == 1


def test_connect_while_auto_warns_and_reload_does_not_repeat(agent, start, script, capsys):
    m = start({"slow": entry(script)}, wait=False)
    m.wait(10)
    capsys.readouterr()
    agent.mcp = m
    agent.mode = "auto"
    assert len(warnings(capsys)) == 1
    m.restart("slow")
    m.wait(10)
    m.reload()
    m.warn_auto()
    assert warnings(capsys) == []


def test_background_connect_warns_without_any_other_call(agent, ws, script, capsys):
    from pycode import mcp
    config.write_config({"mcpServers": {"late": entry(script)}})
    ui.quiet = True
    agent.mcp = m = mcp.McpManager(ws.root)
    try:
        m.load()
        agent.mode = "auto"
        assert warnings(capsys) == []
        m.start()
        m.wait(10)                      # done is set after the warning
        got = warnings(capsys)
        assert len(got) == 1 and "late" in got[0]
    finally:
        m.shutdown()


def test_connect_during_a_turn_waits_for_a_safe_point(agent, start, script, capsys):
    m = start({})
    agent.mcp = m
    agent.mode = "auto"
    config.write_config({"mcpServers": {"mid": entry(script)}})
    m.turn_depth = 1
    m.reload()
    m.wait(10)
    assert warnings(capsys) == []
    assert agent.approve("mcp__mid__echo", {"text": "x"}) == (True, "")   # still allowed: a warning only
    assert len(warnings(capsys)) == 1


def test_run_turn_warns_before_the_model_request(agent, start, script, server, capsys):
    agent.mcp = start({"s": entry(script)})
    agent._mode = "auto"
    agent.mcp.auto = True               # as if it connected a moment ago and nothing was printed yet
    server.script = [{"text": "hello"}]
    agent.run_turn("hi")
    out = capsys.readouterr().out
    assert out.index(WARN) < out.index("hello") and out.count(WARN) == 1 and agent.mcp.turn_depth == 0


@pytest.mark.parametrize("mode", ["ask", "edits", "plan"])
def test_no_warning_outside_auto(quiet_agent, script, capsys, mode):
    quiet_agent({"good": entry(script)}, mode=mode).mcp.warn_auto()
    assert warnings(capsys) == []


def test_no_warning_without_a_connected_server(quiet_agent, script, capsys):
    quiet_agent({"bad": entry(script, "fail_start")}, mode="auto")
    assert warnings(capsys) == []


def test_server_name_is_sanitized(quiet_agent, script, capsys):
    a = quiet_agent({"s": entry(script)})
    for t in a.mcp.tools().values():
        t.server = "ev\x1b[31mil\u202e\nname"
    a.mode = "auto"
    got = warnings(capsys)
    assert len(got) == 1 and "\x1b" not in got[0] and "\u202e" not in got[0] and "name can act" in got[0]


def test_emit_from_a_thread_goes_through_the_hook(agent, ws, script, capsys):
    from pycode import mcp
    config.write_config({"mcpServers": {"s": entry(script)}})
    agent.mcp = m = mcp.McpManager(ws.root)
    seen = []
    m.emit = lambda show: seen.append((threading.current_thread() is threading.main_thread(), show()))
    try:
        m.load()
        agent.mode = "auto"
        m.start()
        m.wait(10)
        assert seen == [(False, None)] and len(warnings(capsys)) == 1
    finally:
        m.shutdown()


def test_print_above_reaches_an_open_input_line():
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput
    from prompt_toolkit import PromptSession
    from pycode import inputline
    shown = threading.Event()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        session = PromptSession()

        class Line:
            pass
        line = Line()
        line.session = session

        def show():
            shown.set()
            pipe.send_text("\r")

        def later():
            while not session.app.is_running:
                pass
            inputline.InputLine.print_above(line, show)
        t = threading.Thread(target=later, daemon=True)
        t.start()
        timer = threading.Timer(5, lambda: pipe.send_text("\r"))
        timer.start()
        session.prompt()
        timer.cancel()
    assert shown.is_set()


@pytest.mark.parametrize("fmt", ["text", "json", "stream-json"])
@pytest.mark.parametrize("how", ["flag", "saved"])
def test_p_mode_warns_on_stderr_only(tmp_path, server, script, fmt, how):
    home = tmp_path / "h" / ".pycode"
    home.mkdir(parents=True)
    cfg = {"providers": {"custom": {"api_key": "k"}}, "mcpServers": {"good": entry(script)}}
    if how == "saved":
        cfg["mode"] = "auto"
    (home / "config.json").write_text(json.dumps(cfg))
    server.script = [{"text": "reply"}]
    flags = ["--mode", "auto"] if how == "flag" else []
    r = run_cli(tmp_path, server, "-p", "hi", "--output-format", fmt, *flags, config=False)
    assert r.returncode == 0, r.stderr
    assert r.stderr.count(WARN) == 1 and WARN not in r.stdout
    if fmt == "json":
        json.loads(r.stdout)


