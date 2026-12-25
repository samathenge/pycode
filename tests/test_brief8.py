"""Brief 8: allow rules don't cover commands hidden inside another; notebook_edit hook approvals."""
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from pycode import hooks, permissions
from pycode.permissions import PermissionManager, suggest

SHELLS = ["powershell", "bash", "sh", "cmd", None]


def check(tmp_path, shell, command, rule="bash(git*)", kind="allow"):
    p = PermissionManager(tmp_path)
    p.shell = shell
    assert p.add(kind, rule, "session") is None
    return p.check("bash", {"command": command})


@pytest.mark.parametrize("shell, command", [
    ("powershell", "git status (git push)"), ("powershell", "git status @(git push)"), ("powershell", "git status @{a=git push}"),
    ("powershell", "git status | git foreach {git push}"), ("powershell", "git -x:(git push)"),
    ("powershell", 'git log "a\u201d (git push) \u201cb"'), ("powershell", "git log \u2018a\u2019; git push \u2018"),
    ("powershell", 'git log "C:\\" (git push)'), ("powershell", "git --% status"), ("powershell", "git status $(git push)"),
    ("bash", "git status (git push)"), ("bash", "git diff <(git push)"), ("bash", 'git log "$(git push)"'),
    ("bash", 'git log "\\"" ; git push "x"'), ("bash", 'git log \\" ; git push \\"'), ("bash", "git log $'\\'' ; git push '"),
    ("bash", 'git log "${ git push; }"'), ("bash", 'git log "${x@P}"'), ("bash", "git log 'unterminated"),
    ("bash", 'git log \\ # \\"; git push \\"'), ("cmd", "git status 'a & git push'"), ("cmd", "git status ^\" & git push ^\""), ("cmd", "git status %EXTRA%"),
    ("cmd", "git status & (git push)"), ("sh", "git status (git push)"),
    (None, "git status (git push)"), (None, "git status 'a & git push'"),
])
def test_hidden_commands_ask(tmp_path, shell, command):
    assert check(tmp_path, shell, command) == "ask"
    assert suggest("bash", {"command": command}, shell=shell) is None


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("command", [
    'git commit -m "fix (again) {x}"', 'git -C "C:\\Program Files (x86)\\app" status', "git log ${HOME}",
    'git commit -m "say \\"hi\\""', "git status # see (notes)", "git status",
])
def test_ordinary_text_still_allowed(tmp_path, shell, command):
    if shell in ("cmd", None) and '\\"' in command:
        pytest.skip("cmd has no backslash escape")
    assert check(tmp_path, shell, command) == "allow"


@pytest.mark.parametrize("shell, command", [
    ("powershell", "git commit -m 'fix (again)'"), ("powershell", "git log \u201ca (b)\u201d"), ("powershell", "git commit -m 'it''s (ok)'"),
    ("bash", "git commit -m 'fix (again)'"), ("bash", "git stash show stash@{0}"), ("bash", "git log \\(x\\)"),
    ("cmd", "git log (x)"),
])
def test_shell_specific_text_still_allowed(tmp_path, shell, command):
    assert check(tmp_path, shell, command) == "allow"
    assert suggest("bash", {"command": command}, shell=shell)


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("kind, result", [("deny", "deny"), ("ask", "prompt")])
def test_deny_and_ask_are_unchanged(tmp_path, shell, kind, result):
    assert check(tmp_path, shell, "git push (x)", "bash(git push*)", kind) == result


@pytest.mark.skipif(not shutil.which("pwsh"), reason="no PowerShell")
@pytest.mark.parametrize("command", ["echo (echo RAN)", "echo @(echo RAN)", 'echo "a\u201d (echo RAN) \u201cb"'])
def test_real_powershell_runs_these_and_we_ask(command):
    out = subprocess.run(["pwsh", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=60).stdout
    assert "RAN" in out.split() and not permissions.is_simple(command, "powershell")


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="no real bash (on Windows it may be the WSL launcher)")
def test_real_bash_runs_this_and_we_ask():
    command = 'true "\\"" ; echo RAN "x"'
    out = subprocess.run(["bash", "-c", command], capture_output=True, text=True, timeout=60).stdout
    assert out.startswith("RAN") and not permissions.is_simple(command, "bash")


# -- cmd expands %...% before it reads quotes ------------------------------------------------------------------------
@pytest.mark.parametrize("shell", ["cmd", None])
@pytest.mark.parametrize("command", [
    'git status %OS:"=% & git push & %OS:"=%', "git status %OS:a b=%", 'git status %OS:"=%', "git status %OS:~0,1%",
    "git status %OS:~-3%", "git status %OS:*N=x y%", "git status %My Var:a=b%", 'git status "%OS:a=b%"',
    "git status 100% %OS:a b=%", "git status %OS%",
])
def test_cmd_percent_expansion_asks(tmp_path, shell, command):
    assert check(tmp_path, shell, command) == "ask"
    assert suggest("bash", {"command": command}, shell=shell) is None


@pytest.mark.parametrize("command", ["git status 100%", "git log --format=%h", "git status C:\\x 50%"])
def test_cmd_single_percent_still_allowed(tmp_path, command):
    assert check(tmp_path, "cmd", command) == "allow"


@pytest.mark.parametrize("shell", ["powershell", "bash", "sh"])
def test_percent_means_nothing_special_elsewhere(tmp_path, shell):
    assert check(tmp_path, shell, 'git log --format="%h: %s"') == "allow"


# -- notebook_edit and hooks ----------------------------------------------------------------------------------------
def run_hook(monkeypatch, matcher, condition, tool, decision):
    reply = json.dumps({"hookSpecificOutput": {"permissionDecision": decision}}).encode()
    monkeypatch.setattr(hooks, "run_command", lambda *a: hooks.Outcome(0, reply, b"", False, None))
    handler = SimpleNamespace(if_rule=condition, command="h", timeout=5, matcher=hooks.Matcher(matcher),
                              short=lambda n=70: "h", on_failure="continue")
    ws = SimpleNamespace(root=Path("."), shell=SimpleNamespace(spec=None, _env=dict))
    runner = hooks.HookManager.__new__(hooks.HookManager)
    runner.agent = SimpleNamespace(ws=ws, session_id="s", run_id="r", mode="ask")
    runner.active = lambda event: [handler]
    return runner.run("PreToolUse", {}, tool, {"path": "a.ipynb"})


@pytest.mark.parametrize("matcher, condition", [("Edit", None), ("write_file", None), ("Edit|Write", None),
                                                ("^edit_file$", None), ("*", "edit_file(*.ipynb)")])
def test_extension_may_block_or_ask_but_not_approve(monkeypatch, matcher, condition):
    assert run_hook(monkeypatch, matcher, condition, "notebook_edit", "allow").decision is None
    assert run_hook(monkeypatch, matcher, condition, "notebook_edit", "ask").decision == "ask"
    assert run_hook(monkeypatch, matcher, condition, "notebook_edit", "deny").blocked


@pytest.mark.parametrize("matcher, condition", [("notebook_edit", None), ("NotebookEdit", None), ("*", None),
                                                ("*", "notebook_edit(*.ipynb)")])
def test_a_direct_match_still_approves(monkeypatch, matcher, condition):
    assert run_hook(monkeypatch, matcher, condition, "notebook_edit", "allow").decision == "allow"
