import os
import shlex
import sys


class ToolError(Exception):
    """A problem with a tool call that should be reported back to the model."""


def repair_hint(package):
    """How to repair a file library that is part of the normal install but cannot be imported. Only ever shown, never run."""
    if "pipx" in f"{sys.prefix} {sys.executable}".lower():
        return "Close pycode, then repair the install with: pipx reinstall pycode-terminal-agent"
    if os.name == "nt":      # PowerShell: `&` runs a quoted path
        python, shell = "& '" + sys.executable.replace("'", "''") + "'", " (PowerShell)"
    else:
        python, shell = shlex.quote(sys.executable), ""
    return f"Close pycode, then repair the install{shell} with: {python} -m pip install --force-reinstall {package}"
