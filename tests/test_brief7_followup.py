"""Review fixes for brief 7, step 2: offers, archive rules and checks, hook conditions, deny/ask spellings."""
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from pycode import hooks, interpreter, permissions, skills
from pycode.permissions import PermissionManager, suggest

from test_brief7_step2 import PATHS, archive

SHELLS = ["powershell", "bash", "sh"]
SKILL = str(skills.BUNDLED_DIR / "archives" / "archive.py")


@pytest.fixture(params=PATHS, ids=["plain", "spaces-apostrophe", "windows"])
def exe(request, monkeypatch):
    monkeypatch.setattr(sys, "executable", request.param)


def bash(command):
    return {"command": command}


def perms(tmp_path, kind, rule, shell=None):
    p = PermissionManager(tmp_path)
    p.shell = shell
    assert p.add(kind, rule, "session") is None
    return p


# -- every offered rule matches its command (item 1) ----------------------------------------------------------------
OFFERED = ["{py} make_pdf.py", "{py}  make_pdf.py  out.pdf", "{py}", "{py} -m pytest -q", "{py}  -m   pytest",
           "{py} -m pip list", "{py} -m pip --version", "{py} -m pip install", "{py} -m pip install -r req.txt",
           "git status", "git   status -s", "make", "make  test", "npm run build", "npm  run", "docker  compose up",
           "pip --version", "pip install", "uv  pip list", "python hello.py", "python -m pip  show rich", "cargo build",
           "node x.js", "powershell -File  a.ps1", "deno run  a.ts", "composer install", "ls -la", "whoami"]


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("template", OFFERED)
def test_every_offer_matches_its_command_and_does_not_warn(exe, template, shell, tmp_path):
    command = template.replace("{py}", interpreter.invocation(shell))
    for scope in ("session", "project"):
        rule = suggest("bash", bash(command), scope, shell)
        assert rule, command
        assert perms(tmp_path, "allow", rule, shell).check("bash", bash(command)) == "allow", rule
        assert permissions.rule_warning(rule) is None, rule


def test_exact_offer_after_ampersand_covers_only_that_command(tmp_path):
    rule = suggest("bash", bash("& '/o/python' -m pip --version"))
    assert rule == "bash('/o/python' -m pip --version)"
    assert perms(tmp_path, "allow", rule).check("bash", bash("& '/o/python' -m pip --version x")) == "ask"


# -- archive.py offers (item 2) -------------------------------------------------------------------------------------
def command_for(shell, rest, quoted=True):
    script = interpreter.quote(SKILL, shell) if quoted else "skills/archives/archive.py"
    return f"{interpreter.invocation(shell)} {script} {rest}"


@pytest.mark.parametrize("quoted", [True, False])
@pytest.mark.parametrize("shell", SHELLS)
def test_list_offer_covers_only_list(exe, shell, quoted, tmp_path):
    rule = suggest("bash", bash(command_for(shell, "list a.zip", quoted)), shell=shell)
    assert rule and rule.endswith("list *)") and permissions.rule_warning(rule) is None
    p = perms(tmp_path, "allow", rule, shell)
    assert p.check("bash", bash(command_for(shell, "list b.zip", quoted))) == "allow"
    for other in ("extract evil.zip . --replace --max-bytes 9999999999", "extract a.zip out", "create n.zip x"):
        assert p.check("bash", bash(command_for(shell, other, quoted))) == "ask", other


@pytest.mark.parametrize("shell", SHELLS)
def test_extract_and_create_get_exact_offers_or_none(exe, shell, tmp_path):
    for rest in ("extract a.zip out", "create n.zip src"):
        command = command_for(shell, rest)
        rule = suggest("bash", bash(command), shell=shell)
        assert rule and "*" not in rule and permissions.rule_warning(rule) is None
        p = perms(tmp_path, "allow", rule, shell)
        assert p.check("bash", bash(command)) == "allow"
        assert p.check("bash", bash(command + " --replace")) == "ask"
    for rest in ("extract a.zip . --replace", "extract a.zip . '--replace'", "extract a.zip . --max-bytes 99",
                 "extract a.zip . --max-files=99", "list a.zip --max-bytes 99", "create n.zip .git --include-git",
                 "extract a.zip $flags", "extract *.zip out"):
        assert suggest("bash", bash(command_for(shell, rest)), shell=shell) is None, rest


@pytest.mark.parametrize("rule", ["bash('/o/python' s/archive.py*)", "bash(python archive.py *)",
                                  "bash('/o/python' '/s/archive.py' extract *)"])
def test_broad_archive_rules_warn(rule):
    assert "--replace" in (permissions.rule_warning(rule) or "")


@pytest.mark.parametrize("argv", [["list", "a.zip", "--max-bytes", "9"], ["extract", "a.zip", "o", "--repl"]])
def test_script_takes_no_limits_on_list_and_no_short_flags(argv):
    with pytest.raises(SystemExit):
        archive.main(argv)


# -- protected folders and file/folder clashes (items 3 and 5) ------------------------------------------------------
def make(path, names):
    if path.suffix == ".zip":
        with zipfile.ZipFile(path, "w") as z:
            for n in names:
                z.writestr(n, "x")
    else:
        with tarfile.open(path, "w") as t:
            for n in names:
                info = tarfile.TarInfo(n)
                info.size = 1
                t.addfile(info, io.BytesIO(b"x"))
    return str(path)


@pytest.mark.parametrize("ext", ["zip", "tar"])
@pytest.mark.parametrize("entry", [".git/hooks/pre-commit", ".pycode/settings.json", ".claude/settings.json",
                                   "a/b/.GIT/config", "a\\.PyCode\\x", ".Claude", "git~1/config", ".g\u200cit/config"])
def test_protected_entries_refuse_the_whole_archive(tmp_path, capsys, ext, entry):
    source = make(tmp_path / f"a.{ext}", ["ok.txt", entry])
    out = tmp_path / "out"
    assert archive.main(["extract", source, str(out)]) == 2
    err = capsys.readouterr().err
    assert "Refused:" in err and ".git, .pycode or .claude" in err
    assert not out.exists() and not list(tmp_path.glob(".pycode-unpack-*"))


@pytest.mark.parametrize("ext", ["zip", "tar"])
@pytest.mark.parametrize("folder", [".git", ".Git/hooks", "p/.pycode", "p/.CLAUDE/x"])
def test_protected_target_folder_is_refused(tmp_path, capsys, ext, folder):
    source = make(tmp_path / f"a.{ext}", ["pre-commit"])
    assert archive.main(["extract", source, str(tmp_path / folder), "--replace"]) == 2
    assert "inside .git" in capsys.readouterr().err and not (tmp_path / folder).exists()


@pytest.mark.parametrize("ext", ["zip", "tar"])
def test_names_that_only_resemble_protected_folders_extract(tmp_path, ext):
    names = [".gitignore", ".github/x.yml", "git/y", ".claude.md"]
    assert archive.main(["extract", make(tmp_path / f"a.{ext}", names), str(tmp_path / "out")]) == 0


@pytest.mark.parametrize("ext", ["zip", "tar"])
@pytest.mark.parametrize("names", [["a", "a/b"], ["a/b", "a"], ["A", "a/b/c"]])
def test_file_and_folder_with_one_name(tmp_path, capsys, ext, names):
    assert archive.main(["extract", make(tmp_path / f"c.{ext}", names), str(tmp_path / "out")]) == 2
    err = capsys.readouterr().err
    assert "Refused:" in err and repr(names[1]) in err and "pycode-unpack" not in err


@pytest.mark.parametrize("ext", ["zip", "tar.gz"])
def test_create_skips_git_and_names_secret_files(tmp_path, capsys, ext):
    src = tmp_path / "src"
    for name in (".git/config", "sub/.git/HEAD", ".env", "sub/.env.local", "certs/server.pem", "id_rsa", "id_rsa.pub", "a.py"):
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text("x")
    assert archive.main(["create", str(tmp_path / f"n.{ext}"), str(src)]) == 0
    out = capsys.readouterr().out
    listed = out.split("may hold secrets")[1]
    assert "Skipped .git" in out and "5" not in listed.split("\n")[0]
    for name in ("src/.env", "src/sub/.env.local", "src/certs/server.pem", "src/id_rsa"):
        assert repr(name) in listed
    assert "id_rsa.pub" not in listed and "a.py" not in listed
    archive.main(["list", str(tmp_path / f"n.{ext}")])
    assert "/.git/" not in capsys.readouterr().out
    assert archive.main(["create", str(tmp_path / f"g.{ext}"), str(src), "--include-git"]) == 0
    archive.main(["list", str(tmp_path / f"g.{ext}")])
    assert "src/.git/config" in capsys.readouterr().out


# -- hook conditions (item 4) ---------------------------------------------------------------------------------------
def run_hook(monkeypatch, condition, command, decision):
    """Run one PreToolUse hook with `if: condition` that answers `decision`; returns the HookResult."""
    reply = json.dumps({"hookSpecificOutput": {"permissionDecision": decision}}).encode()
    monkeypatch.setattr(hooks, "run_command", lambda *a: hooks.Outcome(0, reply, b"", False, None))
    handler = SimpleNamespace(if_rule=condition, command="h", timeout=5, matcher=SimpleNamespace(matches=lambda t, extended=True: True),
                              short=lambda n=70: "h", on_failure="continue")
    ws = SimpleNamespace(root=Path("."), shell=SimpleNamespace(spec=None, _env=dict))
    runner = hooks.HookManager.__new__(hooks.HookManager)
    runner.agent = SimpleNamespace(ws=ws, session_id="s", run_id="r", mode="ask")
    runner.active = lambda event: [handler]
    return runner.run("PreToolUse", {}, "bash", bash(command))


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("condition, rest", [("bash(python*)", " make.py"), ("bash(pip install*)", " -m pip install x"),
                                             ("bash(pip install*)", " -I -m pip install x")])
def test_hook_cannot_approve_through_the_bare_spelling(exe, monkeypatch, shell, condition, rest):
    command = interpreter.invocation(shell) + rest
    assert run_hook(monkeypatch, condition, command, "allow").decision is None
    assert run_hook(monkeypatch, condition, command, "ask").decision == "ask"
    assert run_hook(monkeypatch, condition, command, "deny").blocked


@pytest.mark.parametrize("condition, command", [("bash(python*)", "python make.py"), ("bash(pip install*)", "cd x; pip install y")])
def test_hook_still_approves_what_its_condition_names(monkeypatch, condition, command):
    assert run_hook(monkeypatch, condition, command, "allow").decision == "allow"


# -- deny and ask spellings (item 5) --------------------------------------------------------------------------------
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("rest", [" -I -m pip install x", " -u -m pip install x", "  -m  pip   install  x",
                                  " -X utf8 -W error -m pip install x", " -Im pip install x", " -mpip install x"])
def test_deny_and_ask_see_past_options_and_spacing(exe, shell, rest, tmp_path):
    command = bash(interpreter.invocation(shell) + rest)
    assert perms(tmp_path, "deny", "bash(pip install*)").check("bash", command) == "deny"
    assert perms(tmp_path, "ask", "bash(pip install*)").check("bash", command) == "prompt"
    assert perms(tmp_path, "allow", "bash(pip install*)").check("bash", command) == "ask"


def test_normalising_does_not_touch_other_scripts(exe, tmp_path):
    command = bash(interpreter.invocation("bash") + " tool.py -m pip install x")
    assert perms(tmp_path, "deny", "bash(pip install*)").check("bash", command) == "ask"
