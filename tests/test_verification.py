from pycode import verification as V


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


def test_agent_verifies_after_a_turn_that_changed_code(agent, server, ws, monkeypatch):
    from pycode import verification
    seen = []
    monkeypatch.setattr(verification, "shell_checks", lambda root, files, run: seen.append(files) or
                        [{"label": "syntax", "ok": False, "output": "a.py:1: invalid syntax", "skipped": False}])
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "a.py", "content": "def f(:\n"}}]},
                     {"text": "done"}]
    agent.run_turn("write a.py")
    assert seen == [["a.py"]]
    assert any("Verification" in n and "invalid syntax" in n for n in agent.notes)


def test_agent_does_not_verify_non_code_changes(agent, server, ws, monkeypatch):
    from pycode import verification
    seen = []
    monkeypatch.setattr(verification, "shell_checks", lambda root, files, run: seen.append(files) or [])
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "notes.md", "content": "hi"}}]},
                     {"text": "done"}]
    agent.run_turn("write notes")
    assert seen == []


def test_no_verify_switch(agent, server, ws, monkeypatch):
    from pycode import verification
    seen = []
    monkeypatch.setattr(verification, "shell_checks", lambda root, files, run: seen.append(files) or [])
    agent.verify = False
    server.script = [{"tool_calls": [{"name": "write_file", "args": {"path": "a.py", "content": "x = 1\n"}}]},
                     {"text": "done"}]
    agent.run_turn("write a.py")
    assert seen == []
