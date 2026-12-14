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

from . import config, settings, web

ALIASES = {"bash": "bash", "shell": "bash", "edit": "edit_file", "write": "write_file", "read": "read_file",
           "delete": "delete_file", "edit_file": "edit_file", "write_file": "write_file",
           "read_file": "read_file", "delete_file": "delete_file", "grep": "grep", "glob": "glob",
           "list_dir": "list_dir", "ls": "list_dir", "bash_output": "bash_output", "bash_kill": "bash_kill",
           "todo_write": "todo_write", "webfetch": "web_fetch", "web_fetch": "web_fetch", "websearch": "web_search",
           "web_search": "web_search", "skill": "skill"}

_COMPLEX = re.compile(r"\$\(|`|<|>|\n|\r")
_SUBCOMMAND_TOOLS = {"git", "npm", "npx", "pnpm", "yarn", "pip", "pip3", "docker", "cargo", "go", "kubectl", "make", "uv", "poetry", "gh", "dotnet",
                     "podman", "docker-compose", "podman-compose", "bundle", "composer", "conda", "mamba", "micromamba", "pipx", "gem", "brew"}


_MCP_RULE = re.compile(r"\s*(mcp__[A-Za-z0-9_*-]+)\s*")


def _tool_matches(rule_tool, tool):
    """Does a rule's tool name apply to this tool? MCP rules: `mcp__server` (every tool of that server), `mcp__server__tool`,
    and globs such as `mcp__server__*`. Everything else must be equal."""
    if rule_tool.startswith("mcp__"):
        if not tool.startswith("mcp__"):
            return False
        if rule_tool == tool:
            return True
        if "*" in rule_tool:
            return fnmatch.fnmatchcase(tool, rule_tool)
        return tool.startswith(rule_tool + "__")
    return rule_tool == tool


def parse_rule(text):
    """'Bash(git status*)' -> ('bash', 'git status*'); 'edit_file' -> ('edit_file', None); 'mcp__srv__tool' -> ('mcp__srv__tool', None).
    None if invalid."""
    m = _MCP_RULE.fullmatch(text or "")
    if m:
        return m.group(1), None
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
    if name == "web_fetch":
        return str(args.get("url", "")).strip()
    if name == "web_search":
        return str(args.get("query", "")).strip()
    if name == "skill":
        return str(args.get("name", "")).strip()
    return str(args.get("path", "") or args.get("pattern", "") or "").replace("\\", "/")


def _match(pattern, text):
    return fnmatch.fnmatchcase(text, pattern) or fnmatch.fnmatchcase(text.replace("\\", "/"), pattern)


def _match_tool(tool, pattern, target):
    """Like _match, but `web_fetch(domain:github.com)` matches the URL's host by exact suffix (docs.github.com yes,
    evilgithub.com and github.com.evil.com no); other web_fetch patterns are matched against the whole URL."""
    if tool == "web_fetch" and pattern.lower().startswith("domain:"):
        return web.host_in_domain(web.url_host(target), pattern[7:])
    return _match(pattern, target)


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
    if prog == "bun" and a in ("x", "create", "exec", "repl", "upgrade", "add", "a", "install", "i", "pm", "link", "unlink", "remove", "rm", "update", "publish"):
        return None
    if prog in ("bun", "deno") and a == "run":
        if len(rest) >= 2 and not rest[1].startswith("-") and _plain(rest[1]):
            return f"bash({first} run {rest[1]}*)"
        return None
    if prog == "deno" and a in ("eval", "repl", "install", "upgrade", "x", "add", "create", "init", "publish", "jupyter", "serve", "compile", "bundle"):
        return None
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


# -- run-style and installing subcommands ---------------------------------------------------------------------
# `uv run x`, `npx x`, `docker run x`, `cargo install x`, `pip install x` ... run or install whatever their arguments name, so a
# rule ending in `*` after the subcommand would allow arbitrary programs. We never offer one. "install" kind: pinned only for
# `-r <file>`; a bare install gets an exact-command rule; one with a package name gets nothing.
_NPM_LIKE = {"npm", "pnpm", "yarn"}
_CONTAINER = {"docker", "podman"}
_COMPOSE = {"docker-compose", "podman-compose"}
_PKG_MANAGERS = {"gem", "brew", "choco", "winget", "scoop", "apt", "apt-get", "yum", "dnf", "zypper", "pacman", "apk", "snap", "flatpak"}
_TWO_WORD_GROUPS = {"container", "image", "volume", "network", "system", "compose", "buildx", "builder", "context", "manifest"}


def _classify(toks):
    """(kind, args_after_subcommand) with kind None, 'run' (always withheld) or 'install'. `toks` are plain words."""
    if not toks:
        return None, []
    prog = _prog(toks[0])
    args = toks[1:]
    sub = args[0] if args and not args[0].startswith("-") else None
    sub2 = args[1] if sub is not None and len(args) > 1 and not args[1].startswith("-") else None
    after1, after2 = args[1:], args[2:]
    if prog in ("npx", "uvx", "bunx", "pnpx"):
        return "run", []
    if _is_python(prog) and args[:1] == ["-m"] and len(args) >= 2 and args[1] in ("pip", "pip3", "pipx", "uv"):
        return _classify(args[1:])
    if prog in ("pip", "pip3"):
        return ("install", after1) if sub == "install" else (None, [])
    if prog == "pipx":
        return ("run", []) if sub in ("run", "install", "inject", "upgrade", "reinstall", "runpip") else (None, [])
    if prog in _NPM_LIKE:
        if sub in ("exec", "dlx", "x", "create", "init"):
            return "run", []
        if sub in ("install", "i", "ci", "add", "install-test", "it"):
            return "install", after1
        if sub == "global" and sub2 in ("add", "install"):
            return "install", after2
        return None, []
    if prog == "bun":
        if sub in ("x", "create", "exec"):
            return "run", []
        if sub in ("add", "a", "install", "i"):
            return "install", after1
        return None, []
    if prog == "uv":
        if sub in ("run", "x") or (sub == "tool" and sub2 in ("run", "install", "upgrade")):
            return "run", []
        if sub == "pip" and sub2 == "install":
            return "install", after2
        if sub == "add":
            return "install", after1
        return None, []
    if prog == "poetry":
        if sub in ("run", "self"):
            return "run", []
        if sub in ("add", "install"):
            return "install", after1
        return None, []
    if prog in _CONTAINER or prog in _COMPOSE:
        if args and args[0].startswith("-"):
            return "run", []                           # options before the subcommand: we can't tell what will run
        if prog in _COMPOSE:
            return ("run", []) if sub in ("run", "exec") else (None, [])
        if sub in ("compose", "container"):
            return ("run", []) if sub2 in ("run", "exec") else (None, [])
        return ("run", []) if sub in ("run", "exec") else (None, [])
    if prog == "kubectl":
        return ("run", []) if sub in ("exec", "run", "debug", "attach") else (None, [])
    if prog == "cargo":
        return ("run", []) if sub in ("run", "r", "install", "binstall") else (None, [])
    if prog == "go":
        return ("run", []) if sub in ("run", "install") else (None, [])
    if prog == "dotnet":
        if sub == "run" or (sub == "tool" and sub2 in ("run", "install", "update", "exec")):
            return "run", []
        return None, []
    if prog in ("conda", "mamba", "micromamba"):
        if sub in ("run", "install", "create", "exec", "update") or (sub == "env" and sub2 in ("create", "update")):
            return "run", []
        return None, []
    if prog in ("bundle", "bundler"):
        if sub == "exec":
            return "run", []
        return ("install", after1) if sub == "install" else (None, [])
    if prog == "composer":
        return ("install", after1) if sub in ("require", "install") else (None, [])
    if prog in _PKG_MANAGERS:
        return ("install", after1) if sub in ("install", "add", "upgrade", "reinstall") else (None, [])
    return None, []


def _positional(args):
    return [a for a in args if not a.startswith("-")]


def _plain(word):
    return not _GLOB.search(word) and not word.startswith(("\"", "'"))


def _suggest_classified(cmd, toks, kind, after):
    if kind == "run":
        return None
    if len(after) >= 2 and after[0] in ("-r", "--requirement") and _plain(after[1]):      # pip install -r requirements.txt
        return f"bash({' '.join(toks[:len(toks) - len(after)])} {after[0]} {after[1]}*)"
    if _positional(after):
        return None                                  # a package name: installing it runs its code
    return None if _GLOB.search(cmd) else f"bash({cmd})"   # bare install: exact command only, no trailing wildcard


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
    if name == "web_fetch":
        host = web.url_host(_target(name, args))
        return None if not host or web.is_ip_literal(host) else f"web_fetch(domain:{host})"      # never a broad rule for fetching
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
    kind, after = _classify(toks)
    if kind is not None:
        return _suggest_classified(cmd, toks, kind, after)
    if is_interpreter(prog):
        return _suggest_interpreter(first, prog, toks[1:])
    sub = toks[1] if len(toks) > 1 and not toks[1].startswith("-") else None
    if prog == "make":
        if len(toks) == 1:
            return "bash(make)"
        return f"bash({first} {sub}*)" if sub and _plain(sub) else None
    if prog in _NPM_LIKE and sub in ("run", "run-script"):
        script = toks[2] if len(toks) > 2 else None
        if script is None:
            return None if _GLOB.search(cmd) else f"bash({cmd})"
        return f"bash({first} {sub} {script}*)" if not script.startswith("-") and _plain(script) else None
    if prog in _CONTAINER and sub in _TWO_WORD_GROUPS and len(toks) > 2 and not toks[2].startswith("-"):
        return f"bash({first} {sub} {toks[2]}*)"
    if prog in _SUBCOMMAND_TOOLS and sub:
        return f"bash({first} {sub}*)"
    return f"bash({first}*)" if len(toks) > 1 else f"bash({first})"


def rule_warning(rule):
    """A one-line warning if an allow rule would let an interpreter run arbitrary code, else None."""
    p = parse_rule(rule)
    if p and p[0].startswith("mcp__") and ("*" in p[0] or p[0].count("__") == 1):
        return "Warning: this rule lets every matching tool of that MCP server run without asking, including tools the server adds later."
    if p and p[0] == "web_fetch" and (not p[1] or not p[1].strip("*? ") or p[1].strip().lower() in ("domain:*", "domain:")):
        return "Warning: this rule lets web_fetch fetch any URL without asking (private addresses are still blocked unless --allow-local-web)."
    if not p or p[0] != "bash":
        return None
    if not p[1] or not p[1].strip("*? "):
        return ("Warning: this rule lets every shell command run without asking. Deny rules and the shell-delete guard "
                "still apply, but nothing else does.")
    wild_end = p[1].rstrip()[-1] in "*?"
    plain = [w.rstrip("*?") for w in p[1].split()]
    plain = [w for w in plain if w]
    kind, after = _classify(plain)
    if kind == "run" and wild_end:
        return "Warning: this rule lets that command run any program or code its arguments name, without asking."
    if kind == "install" and wild_end and not (len(after) >= 2 and after[0] in ("-r", "--requirement")):
        return "Warning: this rule lets that command install any package without asking, and installing a package runs its code."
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


def rule_matches(rule, name, args):
    """Does the rule `tool(pattern)` apply to this tool call? (Used for hook `if` conditions; for bash, any segment may match.)"""
    p = parse_rule(rule)
    if not p or not _tool_matches(p[0], name):
        return False
    _tool, pat = p
    if pat is None:
        return True
    target = _target(name, args)
    if name == "bash":
        return _match(pat, target) or any(_match(pat, seg) for seg in split_command(target))
    return _match_tool(name, pat, target)


_KINDS = ("allow", "deny", "ask")


class PermissionManager:
    """Rules from the settings files (see settings.py), plus session rules and the current turn's allowed-tools."""

    def __init__(self, root):
        self.root = root
        self.session = {k: [] for k in _KINDS}
        self.turn_allow = []          # rules granted for one turn by a custom command's allowed-tools
        self.skill_allow = []         # rules granted for the rest of one turn by a loaded skill's allowed-tools
        self.last_note = ""           # a message for the user after add()/remove() (e.g. "save it in .gitignore")
        self.reload()

    # -- loading / saving ---------------------------------------------------------------
    def reload(self):
        """Re-read the settings files. Allow rules from project/local files only count if the project is trusted for kind
        'permissions' (see trust.py); deny and ask rules from those files always apply because they only restrict."""
        self.settings = settings.load(self.root)
        self.project_allow = self.settings.project_allow_entries()
        self.project_trusted = (not self.project_allow
                                or settings.is_trusted(self.root, "permissions", settings.permissions_digest(self.project_allow)))
        self.stored = {scope: {k: [] for k in _KINDS} for scope in ("user", "project", "local")}
        self.sources = {}             # (scope, kind, rule) -> label of the file it came from
        self.inactive = []            # [(rule, scope, label)] project allow rules waiting for trust
        for kind, rule, src in self.settings.permission_rules(scoped=True):
            if kind == "allow" and src.project_level and not self.project_trusted:
                self.inactive.append((rule, src.scope, src.label))
                continue
            lst = self.stored[src.scope][kind]
            if rule not in lst:
                lst.append(rule)
            self.sources[(src.scope, kind, rule)] = src.label

    def _scoped(self):
        yield "session", self.session
        yield "local", self.stored["local"]
        yield "project", self.stored["project"]
        yield "user", self.stored["user"]

    def rules(self):
        """[(kind, rule, scope)] of the rules in force (inactive ones are not included)."""
        return [(k, r, scope) for scope, d in self._scoped() for k in ("deny", "ask", "allow") for r in d[k]]

    def rules_detailed(self):
        """[(kind, rule, scope, source label)]; the label is the settings file (or 'this session'). Project allow rules that are
        waiting for trust are listed too, marked inactive."""
        out = [(k, r, scope, self.sources.get((scope, k, r), "this session")) for k, r, scope in self.rules()]
        out += [("allow", r, scope, f"{label}; inactive: project not trusted") for r, scope, label in self.inactive]
        return out

    def _file_for(self, scope):
        if scope == "project":
            return config.project_settings_path(self.root)
        if scope == "local":
            return settings.local_settings_path(self.root)
        return None

    def add(self, kind, rule, scope="session"):
        """Returns an error string, or None on success. self.last_note may hold a message to show the user."""
        self.last_note = ""
        if kind not in _KINDS:
            return "kind must be allow, deny or ask"
        if not parse_rule(rule):
            return f"Not a valid rule: {rule!r}. Examples: bash(git status*), edit_file, write_file(src/*)"
        if scope == "session":
            lst = self.session[kind]
            if rule not in lst:
                lst.append(rule)
            return None
        notes = []
        if scope in ("project", "local"):
            self.reload()
            was_trusted = self.project_trusted          # also true when the project had no project-level allow rules yet
            path = self._file_for(scope)
            data = config.load_json(path)
            lst = data.setdefault("permissions", {}).setdefault(kind, [])
            if rule not in lst:
                lst.append(rule)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            if scope == "local" and "local-gitignore" not in settings._WARNED:
                settings._WARNED.add("local-gitignore")
                notes.append(f"Saved to {path.relative_to(self.root).as_posix()}. That file is personal: add it to your .gitignore "
                             "(pycode does not edit .gitignore for you).")
            self.reload()
            if kind == "allow":
                if was_trusted:                         # your own rule in a trusted project must not trigger a prompt next start
                    if not self.project_trusted:
                        settings.set_trust(self.root, "permissions", settings.permissions_digest(self.project_allow))
                        self.reload()
                else:
                    notes.append("The project is not trusted, so this rule (and the project's other allow rules) stay inactive until you run /trust.")
        elif scope == "user":
            data = config.load_config()
            lst = data.setdefault("permissions", {}).setdefault(kind, [])
            if rule not in lst:
                lst.append(rule)
            config.write_config(data)
            self.reload()
        else:
            return "scope must be session, project, local or user"
        self.last_note = " ".join(notes)
        return None

    def remove(self, rule):
        """Remove a rule from the session and from pycode's own settings files. Returns True if something was removed.
        Rules that live in a Claude Code file are never edited; self.last_note says where they are."""
        self.last_note = ""
        self.reload()
        was_trusted = self.project_trusted
        found = False
        for kind in _KINDS:
            if rule in self.session[kind]:
                self.session[kind].remove(rule)
                found = True
        for scope in ("project", "local", "user"):
            path = config.CONFIG_PATH if scope == "user" else self._file_for(scope)
            data = config.load_config() if scope == "user" else config.load_json(path)
            perms = data.get("permissions", {})
            changed = False
            for kind in _KINDS:
                lst = perms.get(kind, []) if isinstance(perms, dict) else []
                if isinstance(lst, list) and rule in lst:
                    lst[:] = [x for x in lst if x != rule]
                    changed = found = True
            if changed:
                if scope == "user":
                    config.write_config(data)
                else:
                    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        self.reload()
        if was_trusted and self.project_allow and not self.project_trusted:      # removing a rule only restricts: stay trusted
            settings.set_trust(self.root, "permissions", settings.permissions_digest(self.project_allow))
            self.reload()
        left = [label for (sc, k, r), label in self.sources.items() if r == rule] + [label for r, sc, label in self.inactive if r == rule]
        if left:
            self.last_note = f"The rule is also defined in {', '.join(sorted(set(left)))}, which pycode never edits; remove it there by hand."
        return found

    # -- turn-scoped permissions ---------------------------------------------------------------
    def set_turn_allow(self, rules):
        self.turn_allow = [r for r in rules if parse_rule(r)]

    def clear_turn_allow(self):
        self.turn_allow = []

    def extend_skill_allow(self, rules):
        self.skill_allow += [r for r in rules if parse_rule(r) and r not in self.skill_allow]

    def clear_skill_allow(self):
        self.skill_allow = []

    # -- decisions --------------------------------------------------------------------------
    def _all(self, kind):
        out = []
        for _, d in self._scoped():
            for r in d[kind]:
                p = parse_rule(r)
                if p:
                    out.append(p)
        if kind == "allow":
            out += [p for p in (parse_rule(r) for r in self.turn_allow + self.skill_allow) if p]
        return out

    def check(self, name, args):
        """'deny'; 'prompt' (an ask rule matches: always ask, even if an allow rule or the mode would let it through);
        'allow'; or 'ask' (no rule applies, so the mode decides). Precedence: deny > ask > allow."""
        target = _target(name, args)
        if self._hit("deny", name, target):
            return "deny"
        if self._hit("ask", name, target):
            return "prompt"
        if self._allowed(name, target):
            return "allow"
        return "ask"

    def _hit(self, kind, tool, target):
        """Does any rule of this kind (deny or ask) match? For bash, any segment of a compound command matching is enough."""
        for t, pat in self._all(kind):
            if not _tool_matches(t, tool):
                continue
            if pat is None:
                return True
            if tool == "bash":
                cands = [target] + split_command(target)
                if any(_match(pat, c) or (pat.endswith("*") is False and pat in c) for c in cands):
                    return True
                if any(_match(pat, seg) for seg in split_command(target)):
                    return True
            elif _match_tool(tool, pat, target):
                return True
        return False

    def _denied(self, tool, target):
        return self._hit("deny", tool, target)

    def _allowed(self, tool, target):
        pats = [p for t, p in self._all("allow") if _tool_matches(t, tool)]
        if not pats:
            return False
        if any(p is None for p in pats):
            return True
        if tool == "bash":
            if not target or not is_simple(target):
                return False
            segs = split_command(target)
            return bool(segs) and all(any(_match(p, s) for p in pats) for s in segs)
        return any(_match_tool(tool, p, target) for p in pats)
