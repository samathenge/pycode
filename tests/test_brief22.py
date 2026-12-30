"""Brief 22: PowerShell run directly, and no leftover helper scripts."""
import tempfile

import pytest

from pycode import agent, tools
from pycode.shell import ShellSpec
from pycode.workspace import Workspace

NESTED = [
    'powershell -Command " $dest = \'C:\\x\'; foreach ($f in $files) { $f } "',
    'powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$a = 1"',
    'pwsh -c "Get-ChildItem | Where-Object { $_.Length }"',
    'cd sub; PowerShell -command "$x"',
    'Get-Date\npowershell -Command "\n$x = 1\n"',
    '& "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -Command "$x"',
    'powershell -Command "Write-Output \\"a\\"; $x"',
]
NOT_NESTED = [
    '$dest = "C:\\x"; Move-Item a $dest',                      # direct
    "powershell -Command '$a = 1'",                            # single quotes: nothing is expanded outside
    'powershell -Command "Get-Date"',                          # no $
    'powershell -Command "Get-Date"; Write-Output $x',         # the $ is outside the wrapped script
    'powershell -File run.ps1 "$x"',
    'Write-Output \'powershell -Command "$x"\'',
    'git commit -m "$msg"',
]


class _Shell:
    def __init__(self, rc, name="powershell"):
        self.spec, self.rc, self.ran = ShellSpec(name, name), rc, []

    def run(self, command, timeout=120, on_line=None):
        self.ran.append(command)
        return self.rc, "ParserError", False, ""

    def cwd_label(self):
        return "."


class _Ws:
    on_output = None

    def __init__(self, shell):
        self.shell = shell


@pytest.mark.parametrize("command", NESTED)
def test_failed_nested_powershell_says_to_run_it_directly(command):
    sh = _Shell(1)
    assert tools.NESTED_PS_HINT in tools.t_bash(_Ws(sh), command)
    assert sh.ran == [command]                    # run exactly as written: never rewritten or unwrapped


@pytest.mark.parametrize("command", NOT_NESTED)
def test_other_failures_get_no_hint(command):
    assert tools.NESTED_PS_HINT not in tools.t_bash(_Ws(_Shell(1)), command)


def test_no_hint_on_success_or_in_another_shell():
    assert tools.NESTED_PS_HINT not in tools.t_bash(_Ws(_Shell(0)), NESTED[0])
    for name in ("bash", "cmd"):
        assert tools.NESTED_PS_HINT not in tools.t_bash(_Ws(_Shell(1, name)), NESTED[0])


def test_prompt_forbids_leftover_scripts(tmp_path):
    ws = Workspace(tmp_path)
    p = agent.build_system_prompt(ws)
    assert "Create only files the user asked for; run one-off work inline" in p
    assert "a script the user asked for goes where they want and is kept" in p
    assert "save it in .pycode/scratch/ (auto-cleared)" in p and tempfile.gettempdir() + " and" not in p
    assert "put a longer script in a file" not in p
    ws.shell.spec = ShellSpec("powershell", "powershell")
    assert "Run PowerShell directly, not via `powershell -Command`" in agent.build_system_prompt(ws)


def test_prompt_uses_system_temp_only_when_outside_access_is_allowed(tmp_path):
    p = agent.build_system_prompt(Workspace(tmp_path, allow_outside=True))
    assert f"save it in {tempfile.gettempdir()} and delete it afterwards with delete_file" in p
    assert ".pycode/scratch" not in p
