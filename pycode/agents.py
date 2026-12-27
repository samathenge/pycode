"""Subagent definitions: two built-ins plus markdown files you write.

A user-defined agent is a markdown file whose body is the subagent's system prompt, with optional frontmatter:

    ---
    name: reviewer              (default: the file name)
    description: Reviews a diff for bugs
    tools: read_file, grep      (comma list or YAML list; Claude Code names like Read, Grep, Bash also work; * = every tool)
    model: some-model-name      (optional; same provider as the main agent; inherit/sonnet/opus/haiku mean "use the main model")
    max-steps: 12               (optional, default 15, at most 40)
    capabilities: review, debugging   (optional tags; /agents shows them)
    ---

Looked up in ~/.claude/agents, ~/.pycode/agents, <project>/.claude/agents, <project>/.pycode/agents (later wins; project beats user;
pycode beats Claude Code). A subagent can never have more tools than the main agent's current mode allows, whatever the file says,
and never `task`, `exit_plan_mode` or `todo_write`. With no `tools` line an agent is read-only (read_file, list_dir, glob, grep).
A *project* agent file that lists anything beyond those read-only tools needs a confirmation before its first use
(see subagent.confirm_agent).
"""
import re
from collections import namedtuple
from pathlib import Path

from . import commands, config, frontmatter, permissions, safefs, settings, textio
from . import tools as T

READONLY_TOOLS = ("read_file", "list_dir", "glob", "grep")
NEVER = frozenset({"task", "exit_plan_mode", "todo_write"})        # a subagent never gets these
DEFAULT_STEPS, HARD_MAX_STEPS = 15, 40
MAX_FILES, MAX_BYTES = 200, 100_000
_MODEL_ALIASES = {"", "inherit", "sonnet", "opus", "haiku"}
_WARNED = set()

AgentDef = namedtuple("AgentDef", "name description tools prompt max_steps model scope label path digest capabilities")
AgentDef.__new__.__defaults__ = ((),)   # capabilities: descriptive tags; new field, old callers stay valid

EXPLORE_PROMPT = """You are a read-only research subagent of pycode. Your job is to find things out in this project and report back.
Search with glob and grep, read what matters, follow references. You cannot modify anything. Work efficiently: prefer a few targeted
searches over reading everything. Finish with a concise report: what you found, the file paths and line numbers that matter, and
anything you could not determine."""

GENERAL_PROMPT = """You are a general-purpose subagent of pycode. You were given one self-contained job: do it with the tools you have,
check your work, and finish with a short report of what you did and what you found (file paths, commands run, results, open problems)."""

BUILTINS = {
    "explore": AgentDef("explore", "Read-only search and reading across the project; returns a short report", READONLY_TOOLS,
                        EXPLORE_PROMPT, DEFAULT_STEPS, None, "builtin", "built-in", None, ""),
    "general": AgentDef("general", "Does a multi-step job with any tool the current mode allows; returns a short report", ("*",),
                        GENERAL_PROMPT, DEFAULT_STEPS, None, "builtin", "built-in", None, ""),
}


def locations(root):
    root = Path(root)
    return [(config.CLAUDE_DIR / "agents", "claude", "user"), (config.CONFIG_DIR / "agents", "pycode", "user"),
            (root / ".claude" / "agents", "claude", "project"), (root / ".pycode" / "agents", "pycode", "project")]


def _label(path, scope, origin, root):
    if scope == "user":
        return ("~/.claude/agents/" if origin == "claude" else "~/.pycode/agents/") + path.name
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _warn_once(warnings, msg):
    if msg not in _WARNED:
        _WARNED.add(msg)
        warnings.append(msg)


def parse_tools(value, warnings, label):
    """Canonical tool names from a `tools` value. Unknown names are dropped with one warning; never-allowed ones too."""
    if value is None or value == "":
        return READONLY_TOOLS
    out = []
    for raw in frontmatter.as_list(value):
        if raw.strip() == "*" or raw.strip().lower() in ("all",):
            return ("*",)
        if raw.strip().lower().startswith("mcp__"):          # an MCP tool (or `mcp__server`, `mcp__server__*`): only if named here
            if re.fullmatch(r"mcp__[A-Za-z0-9_*-]+", raw.strip()):
                if raw.strip() not in out:
                    out.append(raw.strip())
            else:
                _warn_once(warnings, f"{label}: '{raw}' is not a valid MCP tool name; ignored.")
            continue
        name = permissions.ALIASES.get(raw.strip().lower(), raw.strip().lower())
        if name in NEVER:
            _warn_once(warnings, f"{label}: a subagent can't have the tool '{raw}'; ignored.")
        elif name not in T.TOOLS:
            _warn_once(warnings, f"{label}: unknown tool '{raw}'; ignored.")
        elif name not in out:
            out.append(name)
    return tuple(out)


def _load(path, scope, label, name_hint, warnings):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"larger than {MAX_BYTES // 1000} KB")
    meta, body = frontmatter.parse(textio.read_loose(path))
    name = str(meta.get("name") or name_hint).strip()
    steps = DEFAULT_STEPS
    for key in ("max-steps", "max_steps", "maxsteps"):
        if isinstance(meta.get(key), int) and not isinstance(meta.get(key), bool):
            steps = min(max(meta[key], 1), HARD_MAX_STEPS)
    model = str(meta.get("model", "")).strip()
    capabilities = frontmatter.as_list(meta.get("capabilities"))
    return AgentDef(name, " ".join(str(meta.get("description", "")).split())[:300], parse_tools(meta.get("tools"), warnings, label),
                    body.strip(), steps, None if model.lower() in _MODEL_ALIASES else model, scope, label, path, settings.file_digest(path),
                    capabilities=capabilities if capabilities else ())


def discover(root):
    """Return ({casefolded name: AgentDef} including the built-ins, [warnings]). Never raises."""
    root, found, warnings = Path(root), {k: v for k, v in BUILTINS.items()}, []
    for directory, origin, scope in locations(root):
        try:
            if not directory.is_dir():
                continue
            files = sorted(p for p in directory.glob("*.md") if p.is_file())[:MAX_FILES]
        except OSError:
            continue
        seen_here = {}
        if scope == "project":
            outside = [p for p in files if not safefs.readable(p, root)]
            if outside:
                _warn_once(warnings, f"{directory.parent.name}/{directory.name}: skipped {len(outside)} file(s) that link outside the project.")
                files = [p for p in files if p not in outside]
        for path in files:
            label = _label(path, scope, origin, root)
            try:
                d = _load(path, scope, label, path.stem, warnings)
            except (OSError, ValueError) as e:
                _warn_once(warnings, f"{label}: could not load ({e}); skipped.")
                continue
            if not commands.valid_name(d.name):
                _warn_once(warnings, f"{label}: the agent name {d.name!r} contains characters that aren't allowed; skipped.")
                continue
            key = d.name.casefold()
            if key in seen_here:
                _warn_once(warnings, f"{label}: differs only by letter case from {seen_here[key]}; skipped.")
                continue
            seen_here[key] = label
            if key in BUILTINS:
                _warn_once(warnings, f"{label}: '{d.name}' is a built-in agent and always wins; this file is ignored.")
                continue
            found[key] = d
    return found, warnings


def beyond_readonly(defn):
    """Does this agent list anything besides plain read-only search/reading tools?"""
    return "*" in defn.tools or any(t not in READONLY_TOOLS and t != "bash_output" for t in defn.tools)


def needs_confirmation(defn):
    return defn.scope == "project" and beyond_readonly(defn)
