"""Permission rules: decide whether a tool call is allowed, denied, or needs asking.

Rule syntax:  tool            matches every call of that tool       e.g.  edit_file
              tool(pattern)   matches calls whose target matches    e.g.  bash(git status*)
                              (target = the command for bash, the path for file tools;
                               patterns use * and ? wildcards)
Precedence: deny beats allow beats ask. Rules live in three places: this session only,
<project>/.pycode/settings.json ("project"), and ~/.pycode/config.json ("user").
"""
import fnmatch
import json
import re

from . import config

ALIASES = {"bash": "bash", "shell": "bash", "edit": "edit_file", "write": "write_file", "read": "read_file",
           "delete": "delete_file", "edit_file": "edit_file", "write_file": "write_file",
           "read_file": "read_file", "delete_file": "delete_file", "grep": "grep", "glob": "glob",
           "list_dir": "list_dir", "bash_output": "bash_output", "bash_kill": "bash_kill"}

_COMPLEX = re.compile(r"\$\(|`|<|>|\n|\r")
_SUBCOMMAND_TOOLS = {"git", "npm", "npx", "pnpm", "yarn", "pip", "pip3", "docker", "cargo", "go", "kubectl", "make", "uv", "poetry", "gh", "dotnet"}


def parse_rule(text):
    """'Bash(git status*)' -> ('bash', 'git status*'); 'edit_file' -> ('edit_file', None). None if invalid."""
    m = re.fullmatch(r"\s*([A-Za-z_]+)\s*(?:\((.*)\))?\s*", text or "", re.S)
    if not m:
        return None
    tool = ALIASES.get(m.group(1).lower())
    if not tool:
        return None
    pat = m.group(2)
    return tool, (pat.strip() if pat is not None and pat.strip() else None)


def split_command(command):
    """Split a shell command on && || ; | & (outside quotes) into segments."""
    segs, cur, quote, i = [], [], None, 0
    while i < len(command):
        ch = command[i]
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in ";|&":
            segs.append("".join(cur))
            cur = []
            if command[i:i + 2] in ("&&", "||"):
                i += 1
        else:
            cur.append(ch)
        i += 1
    segs.append("".join(cur))
    return [s.strip() for s in segs if s.strip()]


def is_simple(command):
    return not _COMPLEX.search(command)


def _target(name, args):
    if name == "bash":
        return str(args.get("command", "")).strip()
    return str(args.get("path", "") or args.get("pattern", "") or "").replace("\\", "/")


def _match(pattern, text):
    return fnmatch.fnmatchcase(text, pattern) or fnmatch.fnmatchcase(text.replace("\\", "/"), pattern)


# Programs that run whatever code or command they are given. A rule like bash(python*) would let the model run
# `python -c "..."` without asking, so for these we only ever suggest a rule pinned to one script or module.
_PY = re.compile(r"python[0-9.]*|pythonw[0-9.]*|pypy[0-9.]*|py")
_POWERSHELL = {"powershell", "pwsh"}
_INTERPRETERS = {"node", "nodejs", "deno", "bun", "ruby", "perl", "php", "java", "lua", "rscript", "julia", "bash", "sh", "zsh", "dash",
                 "ksh", "csh", "tcsh", "fish", "cmd", "powershell", "pwsh", "awk", "gawk", "osascript", "wscript", "cscript", "tclsh"}
# Launchers that run another command: no "always" suggestion at all.
_WRAPPERS = {"env", "sudo", "doas", "su", "runas", "nohup", "setsid", "xargs", "timeout", "nice", "time", "exec", "eval", "command",
             "builtin", "wsl", "busybox", "start", "call", "stdbuf", "watch"}
_GLOB = re.compile(r"[*?\[]")


def _prog(tok):
    """'C:\\Python\\Python312\\PYTHON.EXE' -> 'python'; './venv/bin/python3' -> 'python3'."""
    name = re.split(r"[\\/]", tok.strip("\"'"))[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _is_python(prog):
    return bool(_PY.fullmatch(prog))


def is_interpreter(prog):
    return prog in _INTERPRETERS or _is_python(prog)


def _suggest_interpreter(first, prog, rest):
    """A rule pinned to one script/module for an interpreter command, or None if the command is inline code or unclear."""
    if not rest:
        return f"bash({first})"                       # exact match only: the bare interpreter
    a = rest[0]
    if prog == "cmd":
        return None                                    # cmd /c ... runs an arbitrary command line
    if _is_python(prog) and a == "-m" and len(rest) >= 2 and not rest[1].startswith(("-", "\"", "'")) and not _GLOB.search(rest[1]):
        return f"bash({first} -m {rest[1]}*)"
    if prog in _POWERSHELL and a.lower() in ("-file", "-f") and len(rest) >= 2:
        a, rest = rest[1], rest[1:]                    # powershell -File script.ps1
        if a.startswith(("-", "\"", "'")) or _GLOB.search(a):
            return None
        return f"bash({first} -File {a}*)"
    if a.startswith(("-", "\"", "'", "$", "(", "@", "{", "%")) or _GLOB.search(a):
        return None                                    # -c, -e, -Command, -EncodedCommand, inline code, quoted/odd paths
    return f"bash({first} {a}*)"


def _suggest_path_rule(name, args):
    """Project-scoped rule for write_file/edit_file: the file's folder (src/*), or the exact path for a top-level file."""
    path = str(args.get("path", "")).replace("\\", "/").strip()
    while path.startswith("./"):
        path = path[2:]
    if not path or _GLOB.search(path):
        return None
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    return f"{name}({parent}/*)" if parent else f"{name}({path})"


def suggest(name, args, scope="session"):
    """The rule we offer for 'always allow this', or None if we don't offer one.

    scope 'session' (the 'a' choice) may be tool-wide for file edits; scope 'project' (the 'p' choice, saved to
    .pycode/settings.json) is narrowed to the file's folder.
    """
    if name == "delete_file":
        return None
    if name != "bash":
        if scope != "session" and name in ("write_file", "edit_file"):
            return _suggest_path_rule(name, args)
        return name
    cmd = _target(name, args)
    if not cmd or not is_simple(cmd) or len(split_command(cmd)) != 1:
        return None
    toks = cmd.split()
    first = toks[0]
    prog = _prog(first)
    if prog in _WRAPPERS:
        return None
    if is_interpreter(prog):
        return _suggest_interpreter(first, prog, toks[1:])
    if first in _SUBCOMMAND_TOOLS and len(toks) >= 2 and not toks[1].startswith("-"):
        return f"bash({first} {toks[1]}*)"
    return f"bash({first}*)" if len(toks) > 1 else f"bash({first})"


def rule_warning(rule):
    """A one-line warning if an allow rule would let an interpreter run arbitrary code, else None."""
    p = parse_rule(rule)
    if not p or p[0] != "bash" or not p[1]:
        return None
    toks = p[1].split()
    first = toks[0].rstrip("*?")
    prog = _prog(first) if first else ""
    if prog in _WRAPPERS:
        return f"Warning: this rule lets '{prog}' run whatever command follows it, without asking."
    if not is_interpreter(prog):
        return None
    second = toks[1] if len(toks) > 1 else ""
    pinned = False
    if second and not second.startswith("-") and second.strip("*?"):
        pinned = prog != "cmd"
    elif _is_python(prog) and second == "-m" and len(toks) > 2 and toks[2].strip("*?"):
        pinned = True
    elif prog in _POWERSHELL and second.lower() in ("-file", "-f") and len(toks) > 2 and toks[2].strip("*?"):
        pinned = True
    if pinned:
        return None
    return (f"Warning: this rule lets any {prog} code run without asking, including inline code (for example with -c, -e or -Command). "
            f"A narrower rule is bash({prog} <script>*).")


class PermissionManager:
    def __init__(self, root):
        self.root = root
        self.session = {"allow": [], "deny": []}
        self.reload()

    # -- loading / saving ---------------------------------------------------------------
    def reload(self):
        self.stored = {"user": self._read(config.load_config()), "project": self._read(config.load_json(config.project_settings_path(self.root)))}

    @staticmethod
    def _read(data):
        perms = data.get("permissions", {}) if isinstance(data, dict) else {}
        out = {}
        for kind in ("allow", "deny"):
            vals = perms.get(kind, []) if isinstance(perms, dict) else []
            out[kind] = [v for v in vals if isinstance(v, str)]
        return out

    def _scoped(self):
        yield "session", self.session
        yield "project", self.stored["project"]
        yield "user", self.stored["user"]

    def rules(self):
        """[(kind, rule, scope)]"""
        return [(k, r, scope) for scope, d in self._scoped() for k in ("deny", "allow") for r in d[k]]

    def add(self, kind, rule, scope="session"):
        """Returns an error string, or None on success."""
        if kind not in ("allow", "deny"):
            return "kind must be allow or deny"
        if not parse_rule(rule):
            return f"Not a valid rule: {rule!r}. Examples: bash(git status*), edit_file, write_file(src/*)"
        if scope == "session":
            lst = self.session[kind]
            if rule not in lst:
                lst.append(rule)
            return None
        if scope == "project":
            path = config.project_settings_path(self.root)
            data = config.load_json(path)
            perms = data.setdefault("permissions", {})
            lst = perms.setdefault(kind, [])
            if rule not in lst:
                lst.append(rule)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        elif scope == "user":
            data = config.load_config()
            perms = data.setdefault("permissions", {})
            lst = perms.setdefault(kind, [])
            if rule not in lst:
                lst.append(rule)
            config.write_config(data)
        else:
            return "scope must be session, project or user"
        self.reload()
        return None

    def remove(self, rule):
        """Remove a rule everywhere. Returns True if something was removed."""
        found = False
        for scope, d in self._scoped():
            for kind in ("allow", "deny"):
                if rule in d[kind]:
                    d[kind].remove(rule)
                    found = True
                    if scope == "project":
                        path = config.project_settings_path(self.root)
                        data = config.load_json(path)
                        data.get("permissions", {}).get(kind, []) and data["permissions"][kind].remove(rule)
                        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                    elif scope == "user":
                        data = config.load_config()
                        data.get("permissions", {}).get(kind, []) and data["permissions"][kind].remove(rule)
                        config.write_config(data)
        return found

    # -- decisions --------------------------------------------------------------------------
    def _all(self, kind):
        out = []
        for _, d in self._scoped():
            for r in d[kind]:
                p = parse_rule(r)
                if p:
                    out.append(p)
        return out

    def check(self, name, args):
        """Return 'allow', 'deny' or 'ask' (no rule applies)."""
        target = _target(name, args)
        if self._denied(name, target):
            return "deny"
        if self._allowed(name, target):
            return "allow"
        return "ask"

    def _denied(self, tool, target):
        for t, pat in self._all("deny"):
            if t != tool:
                continue
            if pat is None:
                return True
            if tool == "bash":
                cands = [target] + split_command(target)
                if any(_match(pat, c) or (pat.endswith("*") is False and pat in c) for c in cands):
                    return True
                # a deny prefix like "rm*" also blocks "rm" embedded in a segment
                if any(_match(pat, seg) for seg in split_command(target)):
                    return True
            elif _match(pat, target):
                return True
        return False

    def _allowed(self, tool, target):
        pats = [p for t, p in self._all("allow") if t == tool]
        if not pats:
            return False
        if any(p is None for p in pats):
            return True
        if tool == "bash":
            if not target or not is_simple(target):
                return False
            segs = split_command(target)
            return bool(segs) and all(any(_match(p, s) for p in pats) for s in segs)
        return any(_match(p, target) for p in pats)
