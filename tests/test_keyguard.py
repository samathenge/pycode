"""Keys must not reach child processes, the screen, the model or disk (brief 15)."""
import ast
import json
import os
import shutil
from pathlib import Path

import pytest

from pycode import config, keyguard, render, sessions, tools as T
from pycode.errors import ToolError
from pycode.shell import ShellManager, detect_shell

KEY = "sk-test-0123456789abcdefghij"
P = keyguard.PLACEHOLDER
windows = os.name == "nt"


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(keyguard, "_keys", set())
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "home" / "config.json")
    for name in list(os.environ):
        if name.upper() in keyguard.KEY_NAMES or name.upper().endswith(("_API_KEY", "_TOKEN", "_SECRET")):
            monkeypatch.delenv(name)


def test_child_env_withholds_keys_in_any_case(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("Groq_Api_Key", "gsk_abcdefgh12345")
    monkeypatch.setenv("MY_ALIAS", "Bearer " + KEY)
    monkeypatch.setenv("HARMLESS", "yes")
    env = keyguard.child_env()
    assert env["HARMLESS"] == "yes"
    assert not {n.upper() for n in env} & {"OPENAI_API_KEY", "GROQ_API_KEY", "MY_ALIAS"}


def test_config_keys_and_passthrough(monkeypatch):
    config.write_config({"providers": {"custom": {"api_key": "config-key-abcdef123"}}, "env_passthrough": ["gh_token"]})
    config.load_config()
    monkeypatch.setenv("GH_TOKEN", "ghp_abcdefgh12345678")
    monkeypatch.setenv("COPY", "config-key-abcdef123")
    env = keyguard.child_env()
    assert "GH_TOKEN" in env and "COPY" not in env
    assert keyguard.redact("x config-key-abcdef123 y") == f"x {P} y"
    config.write_config({"env_passthrough": ["COPY"]})          # changed mid-run: not picked up
    assert "COPY" not in keyguard.child_env()


def test_short_and_ordinary_text_is_untouched(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "abc")
    assert keyguard.redact("the abc of it") == "the abc of it"


@pytest.mark.parametrize("binary", [False, True])
def test_every_split_point_is_redacted(monkeypatch, binary):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("GROQ_API_KEY", KEY[:12])           # one key that begins another
    text = f"before {KEY} middle {KEY[:12]} after sk-t"
    if binary:
        text = text.encode()
    want = keyguard.redact(text.decode() if binary else text)
    for i in range(len(text) + 1):
        for j in range(i, len(text) + 1, 7):
            s = keyguard.Stream(binary)
            out = s.feed(text[:i]) + s.feed(text[i:j]) + s.feed(text[j:]) + s.flush()
            assert (out.decode() if binary else out) == want, (i, j)


def shell(tmp_path):
    return ShellManager(tmp_path)


def test_shell_does_not_see_the_key(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    sh = shell(tmp_path)
    command = {"powershell": "Write-Output \"[$env:OPENAI_API_KEY] [$env:openai_api_key]\"",
               "cmd": "echo [%OPENAI_API_KEY%]"}.get(sh.spec.name, 'echo "[$OPENAI_API_KEY]"')
    assert KEY not in sh.run(command)[1]


@pytest.mark.skipif(windows, reason="real bash")
def test_reported_reproduction_and_note(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    ws = type("W", (), {"shell": shell(tmp_path), "on_output": None})()
    assert KEY not in T.t_bash(ws, "env | grep -i api_key")
    failed = T.t_bash(ws, 'test -n "$OPENAI_API_KEY"')
    assert "did not pass OPENAI_API_KEY" in failed
    assert "did not pass" not in T.t_bash(ws, "false")


@pytest.mark.skipif(windows, reason="real bash")
def test_key_read_from_disk_is_redacted_at_the_output_limits(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    from pycode.outbuf import HEAD_MAX
    (tmp_path / "f").write_text("x" * (HEAD_MAX - 10) + KEY + "y" * 300_000 + KEY + "z" * 99_990)
    lines = []
    out = shell(tmp_path).run("cat f", on_line=lines.append)[1]
    for text in [out, *lines]:
        assert KEY[:12] not in text and KEY[-12:] not in text


def test_saved_session_has_no_key(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    store = sessions.SessionStore(tmp_path, base=tmp_path / "s")
    call = {"id": "1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": KEY})}}
    store.save("a", [{"role": "user", "content": KEY}, {"role": "assistant", "content": KEY, "tool_calls": [call]}],
               "p", "m", [{"content": KEY}], "x" * 50 + KEY, execution_state={"objective": KEY})
    store.set_names("a", title=KEY, summary=KEY)
    assert KEY[:8] not in store.path("a").read_text()


def test_json_output_is_redacted(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    import io
    out = io.StringIO()
    render.JsonOut("json", out)._write({"result": KEY, "list": [KEY]})
    assert KEY not in out.getvalue()


class WS:
    def __init__(self, root):
        self.root = root

    def safe_path(self, p):
        return self.root / p


def test_placeholder_is_never_written(tmp_path):
    ws = WS(tmp_path)
    assert keyguard.write_problem(ws, "write_file", {"path": "a", "content": f"K={P}"})
    assert keyguard.write_problem(ws, "edit_file", {"old_string": "x", "new_string": P})
    assert keyguard.write_problem(ws, "bash", {"command": f"echo {P} > .env"})
    (tmp_path / "a").write_text(P)                       # a file that really contains the text may keep it
    assert not keyguard.write_problem(ws, "write_file", {"path": "a", "content": P})
    assert not keyguard.write_problem(ws, "write_file", {"path": "b", "content": "plain [redacted] text"})


def test_read_and_grep_hide_the_key_and_leave_the_file(monkeypatch, tmp_path):
    from pycode.workspace import Workspace
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    f = tmp_path / ".env"
    f.write_text("x" * 190 + KEY + "\nOTHER=1\n")
    ws = Workspace(tmp_path)
    for text in (T.t_read_file(ws, ".env"), T.t_grep(ws, "x+"), T.t_grep(ws, "OTHER|x")):
        assert KEY[:8] not in str(text)
    assert T.t_grep(ws, "sk-test") == "No matches"
    with pytest.raises(ToolError, match="holds a key"):
        T.compute_edit(ws, ".env", P, "new")
    T.t_edit_file(ws, ".env", "OTHER=1", "OTHER=2")
    assert KEY in f.read_text() and P not in f.read_text()


def test_every_process_gets_an_explicit_environment():
    """A new subprocess call without env= would inherit every key."""
    bad = []
    for path in (Path(keyguard.__file__).parent).glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and ast.unparse(node.func) in ("subprocess.run", "subprocess.Popen")
                    and not any(k.arg in ("env", None) for k in node.keywords)):
                bad.append(f"{path.name}:{node.lineno}")
    assert not bad


def test_agent_end_to_end(monkeypatch, tmp_path, agent, server, ws):
    """A full turn: nothing sent to the model or saved holds the key; a file the model writes keeps its exact text."""
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    (ws.root / "leak.txt").write_text("OPENAI=" + KEY)
    agent.sessions = sessions.SessionStore(ws.root, base=tmp_path / "s")
    events = []
    agent.events = lambda kind, *a: events.append(a)
    server.script = [
        {"tool_calls": [{"name": "read_file", "args": {"path": "leak.txt"}}]},
        {"tool_calls": [{"name": "write_file", "args": {"path": "out.txt", "content": KEY}}]},
        {"text": "the key is " + KEY},
    ]
    agent.run_turn("my key is " + KEY)
    assert (ws.root / "out.txt").read_text() == KEY
    assert KEY not in json.dumps(server.requests)
    assert KEY not in json.dumps(agent.messages)
    assert KEY not in str(events)
    saved = "".join(p.read_text() for p in agent.sessions.dir.glob("*.json"))
    assert saved and KEY not in saved


@pytest.mark.skipif(not (shutil.which("pwsh") or shutil.which("powershell")), reason="no PowerShell")
def test_powershell_variable_names(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    sh = ShellManager(tmp_path, pref="powershell")
    ws = type("W", (), {"shell": sh, "on_output": None})()
    out = T.t_bash(ws, 'Write-Output "[$env:OPENAI_API_KEY][${env:openai_api_key}]"; Get-ChildItem Env: | Out-String -Width 200')
    assert KEY not in out and "[][]" in out
    failed = T.t_bash(ws, "if (-not $env:OpenAI_Api_Key) { exit 3 }")
    assert "did not pass OPENAI_API_KEY" in failed
