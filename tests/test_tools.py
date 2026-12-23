import pytest

from pycode import tools as T
from pycode.errors import ToolError


def write(ws, name, text):
    p = ws.root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="") as f:
        f.write(text)
    return p


def test_read_then_edit(ws):
    write(ws, "a.py", "x = 1\ny = 2\n")
    assert "x = 1" in T.t_read_file(ws, "a.py")
    T.t_edit_file(ws, "a.py", "x = 1", "x = 10")
    assert (ws.root / "a.py").read_text() == "x = 10\ny = 2\n"


def test_edit_requires_read(ws):
    write(ws, "a.py", "x = 1\n")
    with pytest.raises(ToolError, match="not read"):
        T.t_edit_file(ws, "a.py", "x", "z")
    with pytest.raises(ToolError, match="not read"):
        T.t_write_file(ws, "a.py", "new")


def test_new_file_needs_no_read(ws):
    T.t_write_file(ws, "sub/new.txt", "hi\n")
    assert (ws.root / "sub" / "new.txt").read_text() == "hi\n"


def test_stale_file_rejected(ws):
    p = write(ws, "a.py", "x = 1\n")
    T.t_read_file(ws, "a.py")
    write(ws, "a.py", "x = 1\nchanged = True\n")
    import os
    os.utime(p, ns=(1, 1))
    with pytest.raises(ToolError, match="changed on disk"):
        T.t_edit_file(ws, "a.py", "x = 1", "x = 2")
    T.t_read_file(ws, "a.py")
    T.t_edit_file(ws, "a.py", "x = 1", "x = 2")


def test_edit_after_own_write_ok(ws):
    T.t_write_file(ws, "a.txt", "one\n")
    T.t_edit_file(ws, "a.txt", "one", "two")
    assert (ws.root / "a.txt").read_text() == "two\n"


def test_crlf_preserved(ws):
    write(ws, "w.txt", "a\r\nb\r\n")
    T.t_read_file(ws, "w.txt")
    T.t_edit_file(ws, "w.txt", "a", "A")
    assert (ws.root / "w.txt").read_bytes() == b"A\r\nb\r\n"


def test_edit_errors(ws):
    write(ws, "a.txt", "x\nx\n")
    T.t_read_file(ws, "a.txt")
    with pytest.raises(ToolError, match="2 places"):
        T.t_edit_file(ws, "a.txt", "x", "y")
    with pytest.raises(ToolError, match="not found"):
        T.t_edit_file(ws, "a.txt", "zzz", "y")
    T.t_edit_file(ws, "a.txt", "x", "y", replace_all=True)
    assert (ws.root / "a.txt").read_text() == "y\ny\n"


def test_path_outside_blocked(ws):
    with pytest.raises(ToolError, match="outside"):
        T.t_read_file(ws, "../x")
    with pytest.raises(ToolError, match="outside"):
        T.t_write_file(ws, "/etc/pycode-test", "x")


def test_glob_grep(ws):
    write(ws, "a.py", "hello\n")
    write(ws, "pkg/b.py", "hello world\n")
    write(ws, "node_modules/c.py", "hello\n")
    assert T.t_glob(ws, "**/*.py").splitlines() == ["a.py", "pkg/b.py"]
    out = T.t_grep(ws, "hello", glob="*.py")
    assert "a.py:1" in out and "pkg/b.py:1" in out and "node_modules" not in out


def test_delete_goes_to_trash(ws):
    write(ws, "gone.txt", "x")
    T.t_read_file(ws, "gone.txt")
    try:
        msg = T.t_delete_file(ws, "gone.txt")
    except ToolError as e:
        pytest.skip(f"no trash in this environment: {e}")
    assert not (ws.root / "gone.txt").exists() and "restored" in msg


def test_delete_root_refused(ws):
    with pytest.raises(ToolError):
        T.t_delete_file(ws, ".")


def test_looks_like_delete():
    for c in ["rm -rf x", "del a.txt", "Remove-Item a", "git clean -fd", "python -c 'import shutil; shutil.rmtree(1)'"]:
        assert T.looks_like_delete(c), c
    for c in ["ls", "git status", "echo format", "pytest -k rm_test"]:
        assert not T.looks_like_delete(c), c


def test_bash_basic_and_cwd_persists(ws):
    (ws.root / "sub").mkdir()
    out = T.t_bash(ws, "echo hi")
    assert "exit code 0" in out and "hi" in out
    T.t_bash(ws, "cd sub")
    assert ws.shell.cwd == ws.root / "sub"
    assert "sub" in T.t_bash(ws, "pwd")
    assert "exit code 3" in T.t_bash(ws, "exit 3")


def test_bash_cd_outside_undone(ws):
    T.t_bash(ws, "cd /")
    assert ws.shell.cwd == ws.root


def test_bash_timeout_kills(ws):
    import time
    t = time.time()
    out = T.t_bash(ws, "sleep 30", timeout=1)
    assert "timed out" in out and time.time() - t < 10


def test_bash_streams_lines(ws):
    seen = []
    ws.on_output = seen.append
    T.t_bash(ws, "echo one; echo two")
    assert [s.strip() for s in seen] == ["one", "two"]


def test_background_jobs(ws):
    import time
    out = T.t_bash(ws, "echo started; sleep 30", background=True)
    jid = "bg1"
    assert jid in out
    # Wait for the first line instead of a fixed sleep: starting a shell on a busy Windows machine can take seconds.
    o = ""
    deadline = time.time() + 15
    while "started" not in o and time.time() < deadline:
        time.sleep(0.2)
        o += T.t_bash_output(ws, jid)
    assert "running" in o and "started" in o
    assert "no new output" in T.t_bash_output(ws, jid)
    assert "exited" in T.t_bash_kill(ws, jid)
    with pytest.raises(ToolError):
        T.t_bash_output(ws, "bg99")
