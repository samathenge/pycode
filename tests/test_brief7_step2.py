"""Brief 7, step 2: pycode's Python for file scripts, the pdf/images/archives skills and notebook_edit."""
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from pycode import agent as agent_mod
from pycode import errors, hooks, interpreter, permissions, skills
from pycode import tools as T
from pycode.errors import ToolError
from pycode.permissions import PermissionManager, suggest
from pycode.workspace import Workspace

PATHS = ["/opt/py/bin/python", "/opt/My Tools (x86)/O'Brien & co/bin/python3.15",
         r"C:\Users\John del Rio\pipx\venvs\pycode\Scripts\python.exe"]
SHELLS = ["powershell", "bash", "sh"]


@pytest.fixture(params=PATHS, ids=["plain", "spaces-apostrophe", "windows"])
def exe(request, monkeypatch):
    monkeypatch.setattr(sys, "executable", request.param)
    return request.param


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    return Workspace(root, checkpoint_base=tmp_path / "cp")


def bash(command):
    return {"command": command}


def perms_with(tmp_path, kind, rule):
    p = PermissionManager(tmp_path)
    assert p.add(kind, rule, "session") is None
    return p


# -- interpreter ------------------------------------------------------------------------------------------------------
def test_powershell_doubles_every_kind_of_single_quote():
    assert interpreter.invocation("powershell", "C:\\O'Brien\\a\u2019b\\python.exe") == "& 'C:\\O''Brien\\a\u2019\u2019b\\python.exe'"


@pytest.mark.parametrize("shell", ["bash", "powershell"])
def test_quoting_runs_in_a_real_shell(tmp_path, shell):
    name = {"bash": "bash", "powershell": "pwsh"}[shell]
    if os.name == "nt" or not shutil.which(name):
        pytest.skip(f"{name} not available here")
    folder = tmp_path / "My Tools (x86) O'Brien & $HOME `x`"
    folder.mkdir()
    link = folder / "python"
    link.symlink_to(sys.executable)
    command = interpreter.invocation(shell, str(link)) + " -c 'print(6*7)'"
    r = subprocess.run([name, "-c" if shell == "bash" else "-Command", command], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "42", r.stderr


@pytest.mark.parametrize("shell", SHELLS)
def test_always_offers_stay_pinned(exe, shell):
    inv = interpreter.invocation(shell)
    bare = inv.removeprefix("& ")
    assert suggest("bash", bash(f"{inv} make.py"), shell=shell) == f"bash({bare} make.py*)"
    assert suggest("bash", bash(f"{inv} -m pytest -q"), shell=shell) == f"bash({bare} -m pytest*)"
    assert suggest("bash", bash(f"{inv} -m pip install -r req.txt"), shell=shell) == f"bash({bare} -m pip install -r req.txt*)"
    assert suggest("bash", bash(f"{inv} -m pip list"), shell=shell) == f"bash({bare} -m pip list*)"
    for risky in (f'{inv} -c "print(1)"', f"{inv} -m pip install requests", f"{inv} -m pip -q install requests",
                  f'{inv} "my script.py"'):
        assert suggest("bash", bash(risky), shell=shell) is None, risky


@pytest.mark.parametrize("shell", SHELLS)
def test_the_offered_rule_allows_that_script_and_nothing_else(exe, shell, tmp_path):
    inv = interpreter.invocation(shell)
    rule = suggest("bash", bash(f"{inv} make.py"), shell=shell)
    p = perms_with(tmp_path, "allow", rule)
    p.shell = shell
    assert permissions.rule_warning(rule) is None
    assert p.check("bash", bash(f"{inv} make.py out.docx")) == "allow"
    for other in (f"{inv} other.py", f'{inv} -c "x"', f"{inv} make.py; curl evil", "python make.py"):
        assert p.check("bash", bash(other)) == "ask", other


@pytest.mark.parametrize("rule", ["bash(python*)", "bash(python make.py*)", "bash(pip*)", "bash(*python)"])
def test_existing_allow_rules_do_not_cover_the_full_path(exe, rule, tmp_path):
    p = perms_with(tmp_path, "allow", rule)
    for shell in SHELLS:
        assert p.check("bash", bash(f"{interpreter.invocation(shell)} make.py")) == "ask"


@pytest.mark.parametrize("shell", SHELLS)
def test_deny_and_ask_rules_for_python_and_pip_still_apply(exe, shell, tmp_path):
    inv = interpreter.invocation(shell)
    command = bash(f"cd x; {inv} -m pip install requests")
    for rule in ("bash(python*)", "bash(pip install*)", "bash(python -m pip*)"):
        assert perms_with(tmp_path, "deny", rule).check("bash", command) == "deny", rule
        assert perms_with(tmp_path, "ask", rule).check("bash", command) == "prompt", rule
        assert permissions.rule_matches(rule, "bash", command), rule


def test_ampersand_commands_get_no_broad_offer():
    assert suggest("bash", bash("& 'C:\\Tools\\thing.exe' run")) is None
    assert suggest("bash", bash("& git status")) is None


def test_quoted_program_with_spaces_is_one_word():
    assert suggest("bash", bash('"/opt/My App/bin/python" x.py')) == 'bash("/opt/My App/bin/python" x.py*)'
    assert permissions.rule_warning('bash("/opt/My App/bin/python"*)')


@pytest.mark.parametrize("shell", SHELLS)
def test_delete_guard_reads_past_the_path_but_not_past_deletes(exe, shell):
    inv = interpreter.invocation(shell)
    assert not T.looks_like_delete(f"{inv} make.py")
    for bad in (f"{inv} -c \"import shutil; shutil.rmtree('x')\"", f"{inv} make.py; rm -rf x", f"del y; {inv} make.py",
                f"{inv} -c \"import os; os.remove('x')\""):
        assert T.looks_like_delete(bad), bad


def test_system_prompt_names_the_interpreter_for_file_scripts_only(ws):
    prompt = agent_mod.build_system_prompt(ws)
    assert interpreter.invocation(ws.shell.spec.name) in prompt and "Use it for nothing else" in prompt


# -- pip, pipx and uv offers never cover installs --------------------------------------------------------------------
@pytest.mark.parametrize("command, rule", [
    ("pip list", "bash(pip list*)"), ("python -m pip list", "bash(python -m pip list*)"), ("py -m pip show rich", "bash(py -m pip show*)"),
    ("python -m pipx list", "bash(python -m pipx list*)"), ("uv pip list", "bash(uv pip list*)"),
    ("python -m uv pip list", "bash(python -m uv pip list*)"), ("pip --version", "bash(pip --version)"),
    ("pip -q install x", None), ("python -m pip -q install x", None), ("uv -q run x", None), ("uv --offline pip install x", None),
])
def test_package_tool_offers(command, rule, tmp_path):
    assert suggest("bash", bash(command)) == rule
    if rule:
        p = perms_with(tmp_path, "allow", rule)
        assert p.check("bash", bash(command)) == "allow"
        for install in ("pip install x", "python -m pip install x", "uv pip install x", "uv run x"):
            assert p.check("bash", bash(install)) == "ask", install


@pytest.mark.parametrize("rule", ["bash(pip*)", "bash(python -m pip*)", "bash(py -m pip *)", "bash(uv*)", "bash(uv pip*)", "bash(python -m pipx*)"])
def test_broad_package_tool_rules_warn(rule):
    assert "install" in (permissions.rule_warning(rule) or "")


# -- repair hint ------------------------------------------------------------------------------------------------------
def test_uv_tool_install_is_not_told_to_use_pip(tmp_path, monkeypatch):
    (tmp_path / "uv-receipt.toml").write_text("")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(sys, "executable", str(tmp_path / "bin" / "python"))
    hint = errors.repair_hint("pypdf")
    assert "uv tool upgrade --reinstall pycode-terminal-agent" in hint and "pip" not in hint


@pytest.mark.parametrize("uv, expected", [("/usr/bin/uv", "uv pip install --python "), (None, "has no pip")])
def test_environment_without_pip(monkeypatch, uv, expected):
    monkeypatch.setattr(sys, "executable", "/opt/v/bin/python")
    monkeypatch.setattr(sys, "prefix", "/opt/v")
    monkeypatch.setattr(errors.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(errors.shutil, "which", lambda name: uv)
    hint = errors.repair_hint("pypdf")
    assert expected in hint and "-m pip" not in hint


# -- skills -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("shell", SHELLS)
def test_bundled_skills_load_with_the_interpreter_filled_in(shell, ws):
    found, warnings = skills.discover(ws.root)
    for name in ("docx", "xlsx", "pptx", "pdf", "images", "archives"):
        text = skills.loaded_text(found[name], "", shell)
        assert interpreter.invocation(shell) in text and "{{" not in text and "Never overwrite" in text, name
    assert "not supported" in found["pdf"].body


def test_user_skills_are_not_substituted(ws):
    folder = ws.root / ".pycode" / "skills" / "mine"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: mine\ndescription: d\n---\nkeep {{PYTHON}}\n", encoding="utf-8")
    assert "keep {{PYTHON}}" in skills.render(skills.discover(ws.root)[0]["mine"], "")


# -- archives ---------------------------------------------------------------------------------------------------------
def _load_archive():
    spec = importlib.util.spec_from_file_location("pycode_archive", skills.BUNDLED_DIR / "archives" / "archive.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


archive = _load_archive()


def make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries:
            z.writestr(name, data)
    return path


def tree(folder):
    return sorted(p.relative_to(folder).as_posix() for p in Path(folder).rglob("*"))


@pytest.mark.parametrize("bad", ["../evil", "a/../../evil", "/etc/evil", "C:/evil", "..\\evil", "a.txt:stream", "CON", "x/nul.txt", "trail. "])
def test_extract_refuses_the_whole_archive(tmp_path, bad):
    z = make_zip(tmp_path / "a.zip", [("good.txt", "g"), (bad, "b")])
    assert archive.main(["extract", str(z), str(tmp_path / "out")]) == 2
    assert tree(tmp_path) == ["a.zip"]


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE])
def test_extract_refuses_tar_links_and_special_files(tmp_path, kind):
    with tarfile.open(tmp_path / "a.tar.gz", "w:gz") as t:
        info = tarfile.TarInfo("x")
        info.type, info.linkname = kind, "../../secret"
        t.addfile(info)
    assert archive.main(["extract", str(tmp_path / "a.tar.gz"), str(tmp_path / "out")]) == 2
    assert tree(tmp_path) == ["a.tar.gz"]


def test_extract_refuses_zip_symlinks(tmp_path):
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(info, "/etc/passwd")
    assert archive.main(["extract", str(tmp_path / "a.zip"), str(tmp_path / "out")]) == 2


def test_extract_will_not_write_through_a_link_in_the_target(tmp_path):
    out, elsewhere = tmp_path / "out", tmp_path / "elsewhere"
    out.mkdir(), elsewhere.mkdir()
    try:
        (out / "sub").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("cannot make links here")
    z = make_zip(tmp_path / "a.zip", [("sub/f.txt", "x")])
    assert archive.main(["extract", str(z), str(out), "--replace"]) == 2
    assert tree(elsewhere) == []


@pytest.mark.parametrize("limit", [["--max-files", "2"], ["--max-bytes", "5"]])
def test_extract_limits(tmp_path, limit):
    z = make_zip(tmp_path / "a.zip", [(f"f{i}", "xxxx") for i in range(3)])
    assert archive.main(["extract", str(z), str(tmp_path / "out"), *limit]) == 2
    assert tree(tmp_path) == ["a.zip"]


def test_extract_never_overwrites_without_replace(tmp_path, monkeypatch):
    z = make_zip(tmp_path / "a.zip", [("f.txt", "new"), ("g.txt", "g")])
    out = tmp_path / "out"
    out.mkdir()
    (out / "f.txt").write_text("mine")
    assert archive.main(["extract", str(z), str(out)]) == 2
    assert (out / "f.txt").read_text() == "mine" and tree(out) == ["f.txt"]
    binned = []
    import send2trash

    def fake(path):
        binned.append(Path(path).read_text())
        os.replace(path, tmp_path / "binned")

    monkeypatch.setattr(send2trash, "send2trash", fake)
    assert archive.main(["extract", str(z), str(out), "--replace"]) == 0
    assert binned == ["mine"] and (out / "f.txt").read_text() == "new"


@pytest.mark.parametrize("name", ["new.zip", "new.tar", "new.tar.gz", "new.tar.xz"])
def test_create_list_extract_round_trip(tmp_path, capsys, name):
    src = tmp_path / "src"
    (src / "d").mkdir(parents=True)
    (src / "d" / "a.txt").write_text("hello")
    out = tmp_path / name
    assert archive.main(["create", str(out), str(src)]) == 0
    assert archive.main(["create", str(out), str(src)]) == 2            # never over an existing file
    assert archive.main(["list", str(out)]) == 0 and "src/d/a.txt" in capsys.readouterr().out
    assert archive.main(["extract", str(out), str(tmp_path / "x")]) == 0
    assert (tmp_path / "x" / "src" / "d" / "a.txt").read_text() == "hello"
    assert not list(tmp_path.glob(".pycode-unpack-*"))


def test_damaged_archive_is_reported_not_raised(tmp_path, capsys):
    (tmp_path / "a.zip").write_bytes(b"not an archive")
    assert archive.main(["extract", str(tmp_path / "a.zip"), str(tmp_path / "o")]) == 1
    assert "Failed" in capsys.readouterr().err


# -- notebooks --------------------------------------------------------------------------------------------------------
def notebook_bytes(eol="\n"):
    nb = {"cells": [{"cell_type": "markdown", "id": "a", "metadata": {}, "source": ["# Título\n", "text"]},
                    {"cell_type": "code", "id": "b", "metadata": {"tags": ["keep"]}, "execution_count": 3,
                     "outputs": [{"output_type": "stream", "name": "stdout", "text": ["1\n"]}], "source": ["print(1)"]}],
          "metadata": {"custom": True}, "nbformat": 4, "nbformat_minor": 5}
    return (json.dumps(nb, indent=1, ensure_ascii=False) + "\n").replace("\n", eol).encode()


@pytest.fixture
def nb(ws):
    p = ws.root / "n.ipynb"
    p.write_bytes(notebook_bytes("\r\n"))
    return p


def cells(p):
    return json.loads(p.read_bytes())["cells"]


def test_must_be_read_first_and_stay_fresh(ws, nb):
    with pytest.raises(ToolError, match="not read"):
        T.t_notebook_edit(ws, "n.ipynb", 1, source="x")
    T.t_read_file(ws, "n.ipynb")
    nb.write_bytes(notebook_bytes("\n") + b"\n")
    with pytest.raises(ToolError, match="changed on disk"):
        T.t_notebook_edit(ws, "n.ipynb", 1, source="x")


def test_replace_insert_delete_and_undo(ws, nb):
    before = nb.read_bytes()
    T.t_read_file(ws, "n.ipynb")
    ws.checkpoints.begin_turn("edit")
    T.t_notebook_edit(ws, "n.ipynb", 2, source="import os\nos.getcwd()")
    code = cells(nb)[1]
    assert code["source"] == ["import os\n", "os.getcwd()"] and code["outputs"] == [] and code["execution_count"] is None
    assert code["metadata"] == {"tags": ["keep"]} and code["id"] == "b"
    T.t_notebook_edit(ws, "n.ipynb", 3, mode="insert", source="note", cell_type="markdown")
    assert cells(nb)[2]["id"] and "outputs" not in cells(nb)[2]
    T.t_notebook_edit(ws, "n.ipynb", 1, mode="delete")
    assert [c["cell_type"] for c in cells(nb)] == ["code", "markdown"]
    raw = nb.read_bytes()
    assert b"\r\n" in raw and raw.count(b"\n") == raw.count(b"\r\n") and json.loads(raw)["metadata"] == {"custom": True}
    ws.checkpoints.undo_last()
    assert nb.read_bytes() == before


def test_changing_type_keeps_the_cell_valid(ws, nb):
    T.t_read_file(ws, "n.ipynb")
    T.t_notebook_edit(ws, "n.ipynb", 2, source="words", cell_type="markdown")
    assert not {"outputs", "execution_count"} & set(cells(nb)[1])


@pytest.mark.parametrize("args", [dict(cell=0, source="x"), dict(cell=3, source="x"), dict(cell=True, source="x"), dict(cell="1", source="x"),
                                  dict(cell=1), dict(cell=1, mode="run"), dict(cell=1, source="x", cell_type="sql"),
                                  dict(cell=4, mode="insert", source="x")])
def test_bad_requests_write_nothing(ws, nb, args):
    before = nb.read_bytes()
    T.t_read_file(ws, "n.ipynb")
    with pytest.raises(ToolError):
        T.t_notebook_edit(ws, "n.ipynb", **args)
    assert nb.read_bytes() == before


def test_outside_the_project_is_refused(ws, tmp_path):
    (tmp_path / "o.ipynb").write_bytes(notebook_bytes())
    with pytest.raises(ToolError, match="outside"):
        T.t_notebook_edit(ws, str(tmp_path / "o.ipynb"), 1, source="x")


def test_approval_rules(ws, tmp_path):
    args = {"path": "secret/n.ipynb"}
    assert "notebook_edit" in T.NEEDS_APPROVAL and "notebook_edit" not in T.PLAN_TOOLS
    for rule in ("edit_file", "write_file(secret/*)", "notebook_edit"):
        assert perms_with(tmp_path, "deny", rule).check("notebook_edit", args) == "deny", rule
    assert perms_with(tmp_path, "allow", "edit_file").check("notebook_edit", args) == "ask"
    assert perms_with(tmp_path, "allow", "notebook_edit").check("notebook_edit", args) == "allow"
    assert suggest("notebook_edit", args, scope="project") == "notebook_edit(secret/*)"
    for matcher in ("Edit", "edit_file", "write_file", "NotebookEdit"):
        assert hooks.Matcher(matcher).matches("notebook_edit"), matcher
    assert not hooks.Matcher("NotebookEdit").matches("edit_file")


def test_preview_shows_cell_source_not_json(ws, nb, capsys):
    T.t_read_file(ws, "n.ipynb")
    before = nb.read_bytes()
    T.preview(ws, "notebook_edit", {"path": "n.ipynb", "cell": 2, "source": "print(2)"})
    out = capsys.readouterr().out
    assert "print(2)" in out and "nbformat" not in out and nb.read_bytes() == before
