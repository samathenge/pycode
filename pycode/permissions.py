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


def suggest(name, args):
    """The rule we offer for 'always allow this', or None if we don't offer one."""
    if name == "delete_file":
        return None
    if name != "bash":
        return name
    cmd = _target(name, args)
    if not cmd or not is_simple(cmd) or len(split_command(cmd)) != 1:
        return None
    toks = cmd.split()
    first = toks[0]
    if first in ("python", "python3", "py") and len(toks) >= 3 and toks[1] == "-m":
        return f"bash({' '.join(toks[:3])}*)"
    if first in _SUBCOMMAND_TOOLS and len(toks) >= 2 and not toks[1].startswith("-"):
        return f"bash({first} {toks[1]}*)"
    return f"bash({first}*)" if len(toks) > 1 else f"bash({first})"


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
