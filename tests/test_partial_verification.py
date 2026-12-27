"""A check that did not cover every changed file never reads as a full pass (brief 13, item 3)."""
import pytest

from pycode import render
from pycode import verification as V


def check(root, files, ran=(True, "")):
    return V.shell_checks(root, files, lambda cmd: ran)


def partial(results):
    block = V.format_results(results)
    return "PARTIAL" in block and "not a full pass" in block


@pytest.mark.parametrize("data", [b"\xef\xbb\xbfx = 1\n", b"# -*- coding: cp1252 -*-\nx = '\x93'\n"])
def test_bom_and_declared_encodings_compile(tmp_path, data):
    (tmp_path / "a.py").write_bytes(data)
    results = check(tmp_path, ["a.py"])
    assert results[0]["ok"] and results[0]["output"] == "1 file(s) compile" and not V.is_partial(results)


@pytest.mark.parametrize("data", [b"x = '\xe9'\n", b"\xff\xfex\x00", b"# coding: nonsense\n", b"x\x00=1"])
def test_files_python_cannot_load_fail(tmp_path, data):
    (tmp_path / "a.py").write_bytes(data)
    assert not check(tmp_path, ["a.py"])[0]["ok"]


def test_error_in_the_25th_file_is_found(tmp_path):
    names = [f"f{i:02}.py" for i in range(25)]
    for i, n in enumerate(names):
        (tmp_path / n).write_text("(" if i == 24 else "x = 1\n", encoding="utf-8")
    r = check(tmp_path, names)[0]
    assert not r["ok"] and "f24.py" in r["output"]


@pytest.mark.parametrize("tests_folder", [False, True])
def test_unchecked_python_files_are_reported(tmp_path, monkeypatch, tests_folder):
    if tests_folder:
        (tmp_path / "tests").mkdir()
    monkeypatch.setattr(V, "MAX_PY_BYTES", 10)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "big.py").write_text("x = 1\n" * 10, encoding="utf-8")
    (tmp_path / "dir.py").mkdir()
    block = V.format_results(check(tmp_path, ["a.py", "big.py", "dir.py", "gone.py"]))
    assert "3 changed file(s) not checked" in block and "PARTIAL" in block
    assert all(n in block for n in ("big.py", "dir.py", "gone.py"))


def test_nothing_compiled_is_not_a_pass(tmp_path):
    r = check(tmp_path, ["gone.py"])
    assert r[0]["skipped"] and "syntax: passed" not in V.format_results(r)


@pytest.mark.parametrize("ext, limit", [("js", V.MAX_FILES), ("c", V.MAX_C_FILES), ("cpp", V.MAX_C_FILES)])
def test_over_limit_files_are_reported(tmp_path, monkeypatch, ext, limit):
    monkeypatch.setattr(V, "_which", lambda *n: "/usr/bin/" + n[0])
    names = [f"f{i:02}.{ext}" for i in range(limit + 2)]
    for n in names:
        (tmp_path / n).write_text("", encoding="utf-8")
    results = check(tmp_path, names)
    assert partial(results) and "2 changed file(s) not checked" in V.format_results(results)


def test_skipped_languages_and_left_out_files(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "_which", lambda *n: "/usr/bin/" + n[0])
    (tmp_path / "go.mod").write_text("module m\n", encoding="utf-8")
    (tmp_path / "a.go").write_text("package m\n", encoding="utf-8")
    (tmp_path / "a_test.go").write_text("package m\n", encoding="utf-8")
    (tmp_path / "w.go").write_text("//go:build windows\n\npackage m\n", encoding="utf-8")
    results = check(tmp_path, ["a.go", "a_test.go", "w.go"])
    assert partial(results) and "a_test.go" in V.format_results(results) and "w.go" in V.format_results(results)
    monkeypatch.setattr(V, "_which", lambda *n: None)
    for name in ("x.js", "x.ts", "x.rs", "x.c"):
        (tmp_path / name).write_text("", encoding="utf-8")
        results = check(tmp_path, [name])
        assert partial(results) and name in V.format_results(results)


def test_a_failure_before_a_declined_command_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "_which", lambda *n: "/usr/bin/" + n[0])
    for n in ("a.js", "b.js"):
        (tmp_path / n).write_text("", encoding="utf-8")
    answers = iter([(False, "boom"), (None, "declined")])
    results = V.shell_checks(tmp_path, ["a.js", "b.js"], lambda cmd: next(answers))
    assert not results[0]["ok"] and partial(results) and "b.js" in V.format_results(results)


@pytest.mark.parametrize("quiet", [False, True])
def test_partial_reaches_the_terminal_and_the_model(agent, server, ws, monkeypatch, capsys, quiet):
    from pycode import ui
    monkeypatch.setattr(render, "terminal_ok", lambda c: True)
    monkeypatch.setattr(V, "MAX_PY_BYTES", 3)
    ui.quiet = quiet
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "a.py", "content": "x = 1\n"}}]}, {"text": "done"}]
    with ui.console.capture() as shown:
        agent.run_turn("write a.py")
    assert "PARTIAL" in shown.get()
    assert any("PARTIAL: do not report this as fully verified" in n for n in agent.notes)


def test_deleted_files_and_scratch_scripts_do_not_make_it_partial(agent, ws):
    agent._deleted = frozenset({"old.py"})
    assert agent._meant_to_be_gone("old.py") and agent._meant_to_be_gone(".pycode/scratch/make.py")
    assert not agent._meant_to_be_gone("vanished.py")
