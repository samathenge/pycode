"""pycode's own Python, for file scripts only (never for the user's project).

Under pipx, uv tool or a venv that isn't activated, `python` on PATH may lack the bundled file libraries, so the model
is told the full path of the interpreter pycode runs in. The permission code recognises that same spelling, so that a
long path does not slip past rules written for `python` or `pip`. PATH is never changed.
"""
import os
import re
import sys

_PS_QUOTES = "'\u2018\u2019\u201a\u201b"       # PowerShell treats all of these as a single quote


def quote(text, shell):
    """`text` as one literal argument for `shell` (powershell | cmd | bash | sh)."""
    if shell == "powershell":
        return "'" + "".join(c * 2 if c in _PS_QUOTES else c for c in text) + "'"
    if shell == "cmd":
        return '"' + text + '"'
    if os.name == "nt":                 # Git Bash takes forward slashes
        text = text.replace("\\", "/")
    return "'" + text.replace("'", "'\"'\"'") + "'"


def invocation(shell, path=None):
    """How to start pycode's Python in `shell`. PowerShell needs `&` to run a quoted path."""
    q = quote(path or sys.executable, shell)
    return "& " + q if shell == "powershell" else q


def _forms():
    """Every literal spelling of the interpreter that counts as "pycode's Python", longest first."""
    exe = sys.executable
    if not exe:
        return []
    out = {quote(exe, "powershell"), quote(exe, "bash"), quote(exe, "cmd"), "'" + exe + "'"}
    if not re.search(r"""[\s'"&;|]""", exe):
        out.update({exe, exe.replace("\\", "/")})
    return sorted(out, key=len, reverse=True)


def _pattern():
    forms = "|".join(map(re.escape, _forms()))
    if not forms:
        return None
    return re.compile(r"(?:&[ \t]*)?(?<![^\s&;|(])(?:" + forms + r")(?![^\s;|&)])", re.I if os.name == "nt" else 0)


def rest_after(segment):
    """What follows the interpreter if `segment` starts with it, else None."""
    rx = _pattern()
    m = rx.match(segment.strip()) if rx else None
    return segment.strip()[m.end():] if m else None


def aliases(segment):
    """The same command written with a bare `python` / `pip`. ONLY for deny and ask rules (and hook conditions): those
    restrict. Allow rules never see these, so no existing allow rule becomes broader."""
    rest = rest_after(segment)
    if rest is None:
        return []
    out = [name + rest for name in ("python", "python3")]
    m = re.match(r"\s+-m\s+pip3?(?=\s|$)", rest)
    if m:
        out += [name + rest[m.end():] for name in ("pip", "pip3")]
    return out


def mask(command):
    """The command with the interpreter path replaced by `python`, so that words inside the path (a user folder such as
    "Del Rio") don't look like a delete command. Only the path itself is replaced."""
    rx = _pattern()
    return rx.sub("python", command) if rx else command
