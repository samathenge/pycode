"""`/mcp add` and `/mcp remove`: edit the `mcpServers` block of a settings file you own, and nothing else.

Where entries go: user scope is `~/.pycode/config.json` (private to you, no trust prompt); `--project` is `.pycode/settings.json` and
`--local` is `.pycode/settings.local.json` (both go through the normal trust prompt before anything starts). pycode never writes
into a `.claude/` folder. Environment values are never shown; in a project or local file they must be `${VAR}` references, so a
secret is never written into a file that may be committed.
"""
import json
import os
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

from . import config, safefs, settings
from .mcp import NAME_RE, Spec, clean_line

SCOPES = ("user", "project", "local")
_VAR_ONLY = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")


class ConfigError(Exception):
    pass


def split_words(text):
    """Split a command line into words. Double and single quotes group words; backslashes are literal (Windows paths)."""
    words, cur, quote, started = [], [], None, False
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
            else:
                cur.append(ch)
        elif ch in "\"'":
            quote, started = ch, True
        elif ch.isspace():
            if cur or started:
                words.append("".join(cur))
            cur, started = [], False
        else:
            cur.append(ch)
    if quote:
        raise ConfigError("a quote is not closed")
    if cur or started:
        words.append("".join(cur))
    return words


def parse_add(text):
    """-> (name, scope, env dict, argv list). Form: <name> [--user|--project|--local] [--env KEY=VALUE]... -- <command> [args...]"""
    words = split_words(text)
    if "--" not in words:
        raise ConfigError("put -- before the command, for example: /mcp add files -- npx -y @modelcontextprotocol/server-filesystem .")
    cut = words.index("--")
    head, argv = words[:cut], words[cut + 1:]
    if not argv:
        raise ConfigError("there is no command after --")
    name, scope, env, i = None, None, {}, 0
    while i < len(head):
        w = head[i]
        if w in ("--user", "--project", "--local"):
            if scope and scope != w[2:]:
                raise ConfigError("choose only one of --user, --project, --local")
            scope = w[2:]
        elif w == "--env":
            i += 1
            if i >= len(head) or "=" not in head[i] or head[i].startswith("="):
                raise ConfigError("--env needs KEY=VALUE")
            k, v = head[i].split("=", 1)
            env[k] = v
        elif w.startswith("--"):
            raise ConfigError(f"unknown option {clean_line(w, 30)}")
        elif name is None:
            name = w
        else:
            raise ConfigError(f"unexpected word {clean_line(w, 30)!r} before --")
        i += 1
    if not name:
        raise ConfigError("give the server a name")
    scope = scope or "user"
    if scope != "user":
        for k, v in env.items():
            if not _VAR_ONLY.fullmatch(v):
                raise ConfigError(f"{k}: a {scope} settings file may be committed, so it can't hold a secret value. Use "
                                  f"--env {k}='${{{k}}}' to read it from your environment, or add the server with --user.")
    return name, scope, env, argv


def make_entry(name, argv, env):
    entry = {"command": argv[0]}
    if argv[1:]:
        entry["args"] = argv[1:]
    if env:
        entry["env"] = dict(env)
    spec = Spec(name, entry, SimpleNamespace(project_level=False, label="new"))
    if spec.kind != "stdio":
        raise ConfigError(spec.problem if spec.kind == "invalid" else "only stdio servers are supported")
    return entry


def target_path(scope, root):
    if scope == "user":
        return config.CONFIG_PATH
    if scope == "project":
        return config.project_settings_path(root)
    return settings.local_settings_path(root)


def _load(path, root):
    """A project settings file's JSON; {} for one that links outside the project."""
    return config.load_json(path) if safefs.readable(path, root) else {}


def defined_in(root, name):
    """Scopes (of the three files pycode may write) that define `name`."""
    out = []
    for scope in SCOPES:
        path = target_path(scope, root)
        data = config.load_json(path) if scope == "user" else _load(path, root)
        servers = data.get("mcpServers")
        if isinstance(servers, dict) and name in servers:
            out.append(scope)
    return out


def claude_files_defining(root, name):
    out = []
    for path in (config.CLAUDE_DIR / "settings.json", Path(root) / ".claude" / "settings.json", Path(root) / ".claude" / "settings.local.json"):
        data = config.load_json(path) if path.parent == config.CLAUDE_DIR else _load(path, root)
        servers = data.get("mcpServers")
        if isinstance(servers, dict) and name in servers:
            out.append(path)
    return out


def masked(entry):
    """The entry as shown to the user: env values hidden (a ${VAR} reference is shown, it is not a secret)."""
    shown = json.loads(json.dumps(entry))
    for k, v in (shown.get("env") or {}).items():
        shown["env"][k] = v if _VAR_ONLY.fullmatch(v) else "***"
    return json.dumps(shown, indent=2)


def _write(scope, path, data):
    if scope == "user":
        config.write_config(data)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def add(root, name, entry, scope):
    """Write the entry. Raises ConfigError if that name already exists in that file."""
    path = target_path(scope, root)
    if scope != "user" and not safefs.readable(path, root):
        raise ConfigError(f"{path} links outside the project; pycode will not read or write it")
    data = config.load_config() if scope == "user" else config.load_json(path)
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ConfigError(f"'mcpServers' in {path} is not an object; fix it by hand first")
    if name in servers:
        raise ConfigError(f"{name!r} already exists in that file. /mcp remove {name} --{scope} first, or pick another name.")
    servers[name] = entry
    _write(scope, path, data)
    return path


def remove(root, name, scope):
    path = target_path(scope, root)
    if scope != "user" and not safefs.readable(path, root):
        raise ConfigError(f"{path} links outside the project; pycode will not read or write it")
    data = config.load_config() if scope == "user" else config.load_json(path)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or name not in servers:
        raise ConfigError(f"{name!r} is not in {path}")
    del servers[name]
    if not servers:
        del data["mcpServers"]
    _write(scope, path, data)
    return path


def command_note(argv):
    """A warning when the command can't be found on PATH right now (it is still written; the user may install it later)."""
    c = argv[0]
    if os.path.isabs(c) or "/" in c or "\\" in c:
        return "" if Path(c).exists() else f"note: {c} does not exist right now."
    return "" if shutil.which(c) else f"note: {c!r} was not found on PATH right now (the server will fail to start until it is installed)."
