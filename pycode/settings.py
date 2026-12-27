"""One reader for the settings pycode shares with Claude Code: permissions, hooks and MCP servers.

Files, lowest to highest precedence (later wins for scalars; lists are concatenated and de-duplicated; objects merge):

    ~/.claude/settings.json            user,    read only   (Claude Code's file)
    ~/.pycode/config.json              user                  (pycode's own, 0600)
    <project>/.claude/settings.json    project, read only
    <project>/.pycode/settings.json    project               (may be committed)
    <project>/.claude/settings.local.json   local, read only
    <project>/.pycode/settings.local.json   local           (personal; should be gitignored)

Only the keys `hooks`, `permissions` and `mcpServers` are taken from any of them; other keys are ignored silently. A file that
isn't valid JSON is reported once and skipped; the other files still load. pycode never writes to a `.claude/` location.

Hooks and MCP servers that come from a project or local file run code chosen by whoever wrote the folder, so they need a one-time
trust decision per project path and per content hash (stored in the user config). See `is_trusted` / `set_trust`.
"""
import hashlib
import json
import os
from collections import namedtuple
from pathlib import Path

from . import config, safefs, textio

SUPPORTED = ("hooks", "permissions", "mcpServers")
_WARNED = set()          # messages already shown in this process ("warn once")

HookEntry = namedtuple("HookEntry", "event matcher handler source")


class Source:
    def __init__(self, path, scope, origin, data, root):
        self.path, self.scope, self.origin, self.data = Path(path), scope, origin, data
        if scope == "user":
            self.label = ("~/.claude/" if origin == "claude" else "~/.pycode/") + self.path.name
        else:
            try:
                self.label = self.path.relative_to(root).as_posix()
            except ValueError:
                self.label = str(self.path)

    @property
    def writable(self):
        return self.origin == "pycode"

    @property
    def project_level(self):
        return self.scope in ("project", "local")


def locations(root):
    """[(path, scope, origin)] from lowest to highest precedence. Directories are looked up at call time (tests redirect them)."""
    root = Path(root)
    return [
        (config.CLAUDE_DIR / "settings.json", "user", "claude"),
        (config.CONFIG_PATH, "user", "pycode"),
        (root / ".claude" / "settings.json", "project", "claude"),
        (root / ".pycode" / "settings.json", "project", "pycode"),
        (root / ".claude" / "settings.local.json", "local", "claude"),
        (root / ".pycode" / "settings.local.json", "local", "pycode"),
    ]


def local_settings_path(root):
    return Path(root) / ".pycode" / "settings.local.json"


def _shape_ok(key, value):
    return isinstance(value, dict)


def deep_merge(low, high):
    """Merge two JSON-like values: objects recursively, lists concatenated without duplicates, anything else: `high` wins."""
    if isinstance(low, dict) and isinstance(high, dict):
        out = dict(low)
        for k, v in high.items():
            out[k] = deep_merge(low[k], v) if k in low else v
        return out
    if isinstance(low, list) and isinstance(high, list):
        out = list(low)
        for x in high:
            if x not in out:
                out.append(x)
        return out
    return high


class Settings:
    def __init__(self, root, sources, warnings):
        self.root, self.sources, self.warnings = Path(root), sources, warnings

    def value(self, key):
        """The merged value of a supported key across all files (None if no file has it)."""
        out = None
        for s in self.sources:
            if key in s.data:
                out = s.data[key] if out is None else deep_merge(out, s.data[key])
        return out

    # -- permissions ----------------------------------------------------------------------
    def permission_rules(self, scoped=False):
        """[(kind, rule, Source)] for kind in allow/deny/ask, in precedence order. A rule that appears in several files keeps the
        highest source; with scoped=True it is kept once per scope (user/project/local), which the permission manager needs so a
        user-level rule is never mistaken for the project-level copy of it."""
        seen = {}
        for s in self.sources:
            perms = s.data.get("permissions")
            if not isinstance(perms, dict):
                continue
            for kind in ("allow", "deny", "ask"):
                vals = perms.get(kind, [])
                for r in vals if isinstance(vals, list) else []:
                    if isinstance(r, str) and r.strip():
                        seen[(kind, r, s.scope if scoped else None)] = s
        return [(k, r, s) for (k, r, _scope), s in seen.items()]

    def project_allow_entries(self):
        """[(rule, Source)] for `allow` rules that come from project or local files (the ones that need trust)."""
        out = {}
        for kind, rule, src in self.permission_rules(scoped=True):
            if kind == "allow" and src.project_level:
                out[rule] = src
        return list(out.items())

    # -- hooks ----------------------------------------------------------------------------
    def hook_entries(self):
        """[HookEntry] in config order (user files first), identical entries from several files collapsed."""
        out = {}
        for s in self.sources:
            hooks = s.data.get("hooks")
            if not isinstance(hooks, dict):
                continue
            for event, groups in hooks.items():
                for g in groups if isinstance(groups, list) else []:
                    if not isinstance(g, dict):
                        continue
                    matcher = g.get("matcher") if isinstance(g.get("matcher"), str) else None
                    handlers = g.get("hooks") if isinstance(g.get("hooks"), list) else ([g] if "command" in g else [])
                    for h in handlers:
                        if isinstance(h, dict):
                            key = json.dumps([event, matcher, h], sort_keys=True, default=str)
                            if key in out:
                                out[key] = out[key]._replace(source=s)        # keep the highest-precedence file as the source
                            else:
                                out[key] = HookEntry(str(event), matcher, h, s)
        return list(out.values())

    # -- MCP servers ------------------------------------------------------------------------
    def mcp_servers(self):
        """{name: (config dict, Source)}; a server defined in several files comes from the highest one."""
        out = {}
        for s in self.sources:
            servers = s.data.get("mcpServers")
            if isinstance(servers, dict):
                for name, cfg in servers.items():
                    if isinstance(cfg, dict):
                        out[str(name)] = (cfg, s)
        return out


def _warn(warnings, msg):
    if msg not in _WARNED:
        _WARNED.add(msg)
        warnings.append(msg)


def load(root):
    """Read and merge every settings file for `root`. Never raises."""
    root, sources, warnings = Path(root), [], []
    for path, scope, origin in locations(root):
        try:
            if not path.is_file():
                continue
            text = textio.read_loose(path)
        except OSError:
            continue
        try:
            data = json.loads(text)
        except ValueError as e:
            _warn(warnings, f"{path} is not valid JSON ({e}); ignored.")
            continue
        if not isinstance(data, dict):
            _warn(warnings, f"{path} does not contain a JSON object; ignored.")
            continue
        kept = {}
        if scope != "user" and not safefs.readable(path, root):
            # A link out of the project: nothing in it may grant or run anything. Deny and ask rules only restrict, so
            # they are still honoured rather than silently lost.
            perms = data.get("permissions")
            data = {"permissions": {k: perms[k] for k in ("deny", "ask") if k in perms}} if isinstance(perms, dict) else {}
            _warn(warnings, f"{path} links outside the project; only its deny and ask rules are used.")
        for key in SUPPORTED:
            if key in data:
                if _shape_ok(key, data[key]):
                    kept[key] = data[key]
                else:
                    _warn(warnings, f"{path}: '{key}' must be an object; ignored.")
        sources.append(Source(path, scope, origin, kept, root))
    return Settings(root, sources, warnings)


# -- trust for project-level hooks / MCP servers ---------------------------------------------------------------
def _project_key(root):
    return os.path.normcase(str(Path(root).resolve()))


def digest(items):
    """Stable SHA-256 of a list of JSON-able items (order independent)."""
    canon = sorted(json.dumps(i, sort_keys=True, default=str, ensure_ascii=False) for i in items)
    return hashlib.sha256("\n".join(canon).encode("utf-8")).hexdigest()


def hooks_digest(entries):
    return digest([[e.event, e.matcher, e.handler] for e in entries])


def permissions_digest(entries):
    """Digest of project-level allow rules; `entries` is [(rule, Source)] from Settings.project_allow_entries()."""
    return digest([["allow", rule] for rule, _src in entries])


def mcp_digest(servers):
    return digest([[name, cfg] for name, (cfg, _src) in servers.items()])


def is_trusted(root, kind, dig):
    trusted = config.load_config().get("trusted_projects", {})
    entry = trusted.get(_project_key(root), {}) if isinstance(trusted, dict) else {}
    return isinstance(entry, dict) and entry.get(kind) == dig


def set_trust(root, kind, dig):
    cfg = config.load_config()
    trusted = cfg.setdefault("trusted_projects", {})
    trusted.setdefault(_project_key(root), {})[kind] = dig
    config.write_config(cfg)


def clear_trust(root, kind=None):
    cfg = config.load_config()
    trusted = cfg.get("trusted_projects", {})
    entry = trusted.get(_project_key(root))
    if not isinstance(entry, dict):
        return False
    if kind is None:
        del trusted[_project_key(root)]
    else:
        entry.pop(kind, None)
    config.write_config(cfg)
    return True


# -- trust for command files that grant permissions (per project path + file path + content) ----------------------------------------
def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def is_file_trusted(root, bucket, path, dig):
    """Has this exact file content been trusted for this project? bucket: 'commands' or 'agents'."""
    trusted = config.load_config().get("trusted_projects", {})
    entry = trusted.get(_project_key(root), {}) if isinstance(trusted, dict) else {}
    files = entry.get(bucket, {}) if isinstance(entry, dict) else {}
    return isinstance(files, dict) and files.get(os.path.normcase(str(Path(path).resolve()))) == dig


def trust_file(root, bucket, path, dig):
    cfg = config.load_config()
    entry = cfg.setdefault("trusted_projects", {}).setdefault(_project_key(root), {})
    if not isinstance(entry.get(bucket), dict):
        entry[bucket] = {}
    entry[bucket][os.path.normcase(str(Path(path).resolve()))] = dig
    config.write_config(cfg)


def is_command_trusted(root, path, dig):
    return is_file_trusted(root, "commands", path, dig)


def trust_command(root, path, dig):
    trust_file(root, "commands", path, dig)
