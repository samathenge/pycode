"""Argv shape for shells we can't run on Linux (PowerShell, cmd). Real runs must be checked on Windows."""
from pycode.shell import MARKER, ShellSpec


def test_powershell_argv():
    a = ShellSpec("powershell", "pwsh.exe").argv("Get-ChildItem")
    assert a[:4] == ["pwsh.exe", "-NoProfile", "-NonInteractive", "-Command"]
    assert "Get-ChildItem" in a[4] and MARKER in a[4] and "exit $__rc" in a[4]
    assert MARKER not in ShellSpec("powershell", "p").argv("x", track_cwd=False)[4]


def test_cmd_argv():
    a = ShellSpec("cmd", "cmd.exe").argv("dir")
    assert a[:4] == ["cmd.exe", "/d", "/s", "/c"] and MARKER in a[4]


def test_posix_argv_traps_cwd():
    a = ShellSpec("bash", "/bin/bash").argv("ls")
    assert a[1] == "-c" and "trap" in a[2] and a[2].endswith("ls")
