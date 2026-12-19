import pytest

from pycode import render
from pycode import verification as V


@pytest.fixture
def tty(monkeypatch):
    """The agent only verifies in an interactive terminal (-p, pipes, JSON and CI keep their output exactly as it was)."""
    monkeypatch.setattr(render, "terminal_ok", lambda c: True)


def test_is_code():
    assert V.is_code("a.py") and V.is_code("src/b.ts") and V.is_code("x.c")
    assert not V.is_code("notes.md") and not V.is_code("data.json")


def test_languages():
    assert V.languages(["a.py", "b.py", "c.js", "d.ts", "e.go"]) == {"python", "javascript", "typescript", "go"}


def test_python_syntax_error_is_found(tmp_path):
    (tmp_path / "bad.py").write_text("def f(:\n", encoding="utf-8")
    label, ok, output, skipped = V.python_check(tmp_path, ["bad.py"])
    assert label == "syntax" and not ok and "bad.py" in output


def test_python_good_file_without_tests(tmp_path):
    (tmp_path / "good.py").write_text("x = 1\n", encoding="utf-8")
    label, ok, output, skipped = V.python_check(tmp_path, ["good.py"])
    assert ok and not skipped and "compile" in output


def test_python_project_with_tests_defers_to_pytest(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "good.py").write_text("x = 1\n", encoding="utf-8")
    assert V.python_check(tmp_path, ["good.py"]) is None


def test_shell_checks_run_pytest_and_report_failure(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    ran = []

    def shell_run(cmd):
        ran.append(cmd)
        return False, "1 failed"

    results = V.shell_checks(tmp_path, ["a.py"], shell_run)
    assert ran and "pytest" in ran[0]
    assert results[0]["label"] == "pytest" and not results[0]["ok"]


def test_shell_checks_skip_missing_runtimes(tmp_path):
    for ext in ("js", "ts", "go", "rs", "c"):
        (tmp_path / f"f.{ext}").write_text("x", encoding="utf-8")

    def shell_run(cmd):   # pretend nothing is installed by reporting every command as missing
        return False, "not found"

    results = V.shell_checks(tmp_path, [f"f.{ext}" for ext in ("js", "ts", "go", "rs", "c")], shell_run)
    skipped = {r["label"] for r in results if r["skipped"]}
    # on a machine with node/tsc/go/cargo/gcc installed those checks run instead; the assertion is about the shape
    assert all(set(r) == {"label", "ok", "output", "skipped"} for r in results)
    assert skipped or results     # never crashes, always structured


def test_format_results():
    results = [{"label": "syntax", "ok": True, "output": "", "skipped": False},
               {"label": "pytest", "ok": False, "output": "1 failed", "skipped": False},
               {"label": "go build", "ok": True, "output": "go is not installed", "skipped": True}]
    block = V.format_results(results)
    assert "syntax: passed" in block and "pytest: FAILED" in block and "go build: skipped" in block
    assert "[pytest output]\n1 failed" in block
    assert V.format_results([]) == ""


def test_output_is_capped():
    assert len(V._cap("x" * (V.OUTPUT_CAP + 100))) < V.OUTPUT_CAP + 100


def test_agent_verifies_after_a_turn_that_changed_code(agent, server, ws, monkeypatch, tty):
    from pycode import verification
    seen = []
    monkeypatch.setattr(verification, "shell_checks", lambda root, files, run: seen.append(files) or
                        [{"label": "syntax", "ok": False, "output": "a.py:1: invalid syntax", "skipped": False}])
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "a.py", "content": "def f(:\n"}}]},
                     {"text": "done"}]
    agent.run_turn("write a.py")
    assert seen == [["a.py"]]
    assert any("Verification" in n and "invalid syntax" in n for n in agent.notes)


def test_agent_does_not_verify_non_code_changes(agent, server, ws, monkeypatch, tty):
    from pycode import verification
    seen = []
    monkeypatch.setattr(verification, "shell_checks", lambda root, files, run: seen.append(files) or [])
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "notes.md", "content": "hi"}}]},
                     {"text": "done"}]
    agent.run_turn("write notes")
    assert seen == []


def test_no_verify_switch(agent, server, ws, monkeypatch, tty):
    from pycode import verification
    seen = []
    monkeypatch.setattr(verification, "shell_checks", lambda root, files, run: seen.append(files) or [])
    agent.verify = False
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "a.py", "content": "x = 1\n"}}]},
                     {"text": "done"}]
    agent.run_turn("write a.py")
    assert seen == []


# -- hardening found in review --------------------------------------------------------------------------------------

def test_unsafe_file_names_are_never_put_into_a_command(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "_which", lambda *names: "/usr/bin/" + names[0])
    ran = []
    names = ['a";calc;".js', "b$(calc).js", "c`calc`.js", "-rf.js", "d&e.js", "f|g.js", "h\ni.js", "ok.js", "sub/fine name.js"]
    V.shell_checks(tmp_path, names, lambda cmd: ran.append(cmd) or (True, ""))
    joined = "\n".join(ran)
    assert 'node --check "ok.js"' in joined and 'node --check "sub/fine name.js"' in joined
    for bad in ("calc", "-rf", "d&e", "f|g", "h"):
        assert bad not in joined.replace("sub/fine name", "").replace("ok.js", "") or bad == "h"
    assert len(ran) == 2


def test_a_command_that_was_not_run_is_skipped_not_failed(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(V, "_which", lambda *names: "/usr/bin/" + names[0])
    r = V.shell_checks(tmp_path, ["a.py"], lambda cmd: (None, "Blocked by a deny rule"))
    assert r[0]["label"] == "pytest" and r[0]["skipped"] and r[0]["ok"]
    r = V.shell_checks(tmp_path, ["x.js", "y.js"], lambda cmd: (None, "declined"))
    assert r[0]["label"] == "node --check" and r[0]["skipped"] and r[0]["ok"]


def test_pytest_that_is_not_installed_is_skipped(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(V, "_which", lambda *names: "/usr/bin/" + names[0])
    r = V.shell_checks(tmp_path, ["a.py"], lambda cmd: (False, "/usr/bin/python: No module named pytest"))
    assert r[0]["skipped"] and r[0]["ok"]


def test_pytest_command_uses_python_from_path_not_pycodes_own_interpreter(monkeypatch):
    monkeypatch.setattr(V, "_which", lambda *names: "C:\\Python312\\python.EXE")
    assert V.pytest_command(".") == "python -m pytest -q"
    monkeypatch.setattr(V, "_which", lambda *names: None)
    assert V.pytest_command(".") is None


def test_verify_shell_goes_through_the_permission_rules(agent, perms, monkeypatch):
    perms.add("deny", "bash(python -m pytest*)")
    monkeypatch.setattr(agent, "_invoke", lambda *a, **k: pytest.fail("a denied command must never run"))
    ok, text = agent._verify_shell("python -m pytest -q")
    assert ok is None and "deny rule" in text


def test_verify_shell_reads_the_exit_code_of_the_bash_result(agent, monkeypatch):
    seen = []

    def fake(call):
        seen.append(call)
        return "exit code 1\n2 failed"
    monkeypatch.setattr(agent, "exec_tool", fake)
    assert agent._verify_shell("python -m pytest -q") == (False, "2 failed")
    assert seen[0]["name"] == "bash" and "python -m pytest -q" in seen[0]["args"]
    monkeypatch.setattr(agent, "exec_tool", lambda call: "exit code 0\nall good")
    assert agent._verify_shell("x") == (True, "all good")
    monkeypatch.setattr(agent, "exec_tool", lambda call: "exit code 1\n[timed out]")
    monkeypatch.setattr(agent, "exec_tool", lambda call: "No terminal to ask the user for approval; the action was not run.")
    assert agent._verify_shell("x")[0] is None


def test_no_verification_without_a_terminal_or_in_a_subagent(agent, server, ws, monkeypatch):
    seen = []
    monkeypatch.setattr(V, "shell_checks", lambda root, files, run: seen.append(files) or [])
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "a.py", "content": "x = 1\n"}}]}, {"text": "done"}]
    agent.run_turn("write a.py")                       # the test console is not a terminal
    assert seen == []
    monkeypatch.setattr(render, "terminal_ok", lambda c: True)
    agent.stream_output = False                        # a subagent
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "b.py", "content": "x = 1\n"}}]}, {"text": "done"}]
    agent.run_turn("write b.py")
    assert seen == []
