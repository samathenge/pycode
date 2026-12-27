"""Process output is kept in bounded memory (brief 13, item 2)."""
import os
import sys
import time

import pytest

from pycode import hooks, outbuf, shell


def python(ws, script):
    (ws.root / "gen.py").write_text(script, encoding="utf-8")
    call = "& " if ws.shell.spec.name == "powershell" else ""
    return f'{call}"{sys.executable}" gen.py'


def test_headtail_keeps_both_ends():
    b = outbuf.HeadTail(10, 10)
    for i in range(1000):
        b.add(b"%04d," % i)
    out = b.take(reset=True)
    assert out.startswith(b"0000,0001,") and out.endswith(b"0998,0999,")
    assert b"4980 bytes of output dropped" in out and b.take() == b""


@pytest.mark.parametrize("payload", ["'a' * 5_000_000", "'line\\n' * 1_000_000", "'\\x00\\xff\\n' * 1_000_000"])
def test_huge_output_is_bounded_and_exit_code_and_cwd_survive(ws, payload):
    (ws.root / "sub").mkdir()
    cmd = python(ws, f"import sys\nsys.stdout.write({payload})\nsys.exit(3)\n")
    seen = []
    rc, out, timed_out, _note = ws.shell.run("cd sub; cd ..; cd sub; cd .." if os.name == "nt" else "cd sub", on_line=seen.append)
    assert rc == 0
    rc, out, timed_out, _note = ws.shell.run(cmd.replace("gen.py", "../gen.py") if ws.shell.cwd != ws.root else cmd,
                                             on_line=seen.append)
    assert not timed_out and (rc == 3 or not ws.shell.spec.reports_exit_code)
    assert len(out) < outbuf.HEAD_MAX * 3 + outbuf.TAIL_MAX * 3 and "bytes of output dropped" in out
    assert shell.MARKER not in out
    assert max(map(len, seen)) <= shell.LINE_MAX + 100


def test_streaming_is_unchanged_for_ordinary_output(ws):
    seen = []
    rc, out, _t, _n = ws.shell.run(python(ws, "print('one')\nprint()\nprint('two')\n"), on_line=seen.append)
    assert rc == 0 and [s.strip() for s in seen] == ["one", "", "two"] and out.split() == ["one", "two"]


@pytest.mark.skipif(os.name == "nt", reason="needs a real POSIX shell")
def test_cwd_survives_output_printed_after_the_marker(ws):
    (ws.root / "sub").mkdir()
    # a child that is still writing when the shell has already printed its cwd trailer
    ws.shell.run("cd sub; (sleep 0.3; head -c 500000 /dev/zero | tr '\\0' x) &")
    assert ws.shell.cwd == ws.root / "sub"


def test_background_job_output_is_bounded_and_writes_no_file(ws):
    jid = ws.shell.start_background(python(ws, "import sys\nsys.stdout.write('b' * 5_000_000 + 'END')\n"))
    job = ws.shell.jobs[jid]
    job.proc.wait(60)
    status, out = ws.shell.output(jid)
    assert "exited" in status and out.endswith("END") and "bytes of output dropped" in out
    assert len(out) <= outbuf.HEAD_MAX + outbuf.TAIL_MAX + 100
    assert ws.shell.output(jid)[1] == "" and not hasattr(job, "log_path")


def test_background_output_arrives_while_the_job_runs(ws):
    jid = ws.shell.start_background(python(ws, "import time\nprint('ready', flush=True)\ntime.sleep(30)\n"))
    got = ""
    deadline = time.monotonic() + 20
    while "ready" not in got and time.monotonic() < deadline:
        time.sleep(0.1)
        got += ws.shell.output(jid)[1]
    assert "ready" in got
    ws.shell.kill(jid)


def test_hook_output_is_bounded(ws):
    cmd = python(ws, "import sys\nsys.stdout.write('A' + 'h' * 5_000_000 + 'Z')\n"
                     "sys.stderr.write('e' * 5_000_000)\nsys.exit(2)\n")
    o = hooks.run_command(ws.shell.spec, cmd, b"{}", 60, ws.root, dict(os.environ))
    assert o.rc == 2 and len(o.out) < hooks.OUT_CAP * 5 and len(o.err) < hooks.OUT_CAP * 5
    clipped = hooks._clip(o.out.decode())
    assert clipped.startswith("A") and clipped.endswith("Z") and "dropped" in clipped
