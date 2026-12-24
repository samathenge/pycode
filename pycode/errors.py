import importlib.util
import os
import shlex
import shutil
import sys
from pathlib import Path


class ToolError(Exception):
    """A problem with a tool call that should be reported back to the model."""


def repair_hint(package):
    """How to repair a file library that is part of the normal install but cannot be imported. Only ever shown, never run."""
    if "pipx" in f"{sys.prefix} {sys.executable}".lower():
        return "Close pycode, then repair the install with: pipx reinstall pycode-terminal-agent"
    if Path(sys.prefix, "uv-receipt.toml").is_file():      # `uv tool install`: there is no pip in there
        return "Close pycode, then repair the install with: uv tool upgrade --reinstall pycode-terminal-agent"
    has_pip = importlib.util.find_spec("pip") is not None
    if not has_pip and not shutil.which("uv"):
        return "This environment has no pip, so reinstall pycode the same way you installed it."
    if os.name == "nt":      # PowerShell: `&` runs a quoted path
        python, shell = "& '" + sys.executable.replace("'", "''") + "'", " (PowerShell)"
    else:
        python, shell = shlex.quote(sys.executable), ""
    if not has_pip:          # a venv made by uv
        command = f"uv pip install --python {python.removeprefix('& ')} --force-reinstall {package}"
    else:
        command = f"{python} -m pip install --force-reinstall {package}"
    return f"Close pycode, then repair the install{shell} with: {command}"
