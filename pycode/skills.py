"""Skills: a folder with a SKILL.md (instructions for the model) plus optional supporting files and scripts.

Looked up (lowest to highest precedence; a higher one replaces a lower one with the same name):

    bundled (inside the pycode package)
    ~/.claude/skills/<name>/SKILL.md        (read only)
    ~/.pycode/skills/<name>/SKILL.md
    <project>/.claude/skills/<name>/SKILL.md   (read only)
    <project>/.pycode/skills/<name>/SKILL.md

Frontmatter (all optional): name (default: the folder name), description, when_to_use, disable-model-invocation: true (only
you can run it, with /name; the model is not told about it), user-invocable: false (only the model can load it), allowed-tools,
mode, argument-hint, arguments (names for $name placeholders, matched to the typed arguments by position).

Progressive loading: the system prompt lists only name + description; the `skill` tool (or /name) loads the body.
A *project* or *third-party* (installed with /skill install, see MARKER) skill that grants anything (allowed-tools, mode) or points the model at scripts/templates in its folder asks for
confirmation before its first load (see authorize). A skill body can never change permissions, trust, hooks or settings by itself.
"""
import hashlib
import json
import os
import re
import stat
from collections import namedtuple
from pathlib import Path

from . import commands, config, frontmatter, interpreter, safefs, settings, textio, ui
from .errors import repair_hint
from .ui import escape

MAX_SKILLS = 200
MAX_SKILL_BYTES = 100_000
MAX_FILES = 100
MAX_WALK = 2000                    # directory entries looked at per skill folder
MAX_DEPTH = 4
LINE_CAP = 1500                    # characters per skill line in the system prompt
LIST_MAX_SKILLS = 60
LIST_MAX_CHARS = 8000
REATTACH_PER_SKILL = 8000
REATTACH_TOTAL = 24000
RESERVED = frozenset({"anthropic-skills", "synced"})
_WIN_DEVICES = frozenset({"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)})
_SKIP_DIRS = frozenset({"__pycache__", ".git", ".hg", ".svn", "node_modules"})
_WARNED = set()

BUNDLED_DIR = Path(__file__).resolve().parent / "bundled_skills"
MARKER = ".pycode-install.json"     # written by /skill install; its presence makes a skill "third-party" (see is_third_party)

Skill = namedtuple("Skill", "name description when_to_use model_invocable user_invocable allowed_rules mode argument_hint "
                            "arguments body label folder path scope origin")
SupportFile = namedtuple("SupportFile", "rel path size")
LOADED_MARK = "[Skill loaded: "


# -- names ------------------------------------------------------------------------------------------------
def valid_skill_name(name):
    """commands.valid_name plus: not a Windows device name (CON, NUL, COM1, ...; also with an extension), no trailing dot,
    and not one of the reserved names."""
    if not commands.valid_name(name) or name.endswith("."):
        return False
    stem = name.split(".")[0].strip().casefold()
    return stem not in _WIN_DEVICES and name.casefold() not in RESERVED


def _warn_once(warnings, msg, mark=True):
    if mark:
        if msg in _WARNED:
            return
        _WARNED.add(msg)
    warnings.append(msg)


def source_label(s):
    if s.scope == "bundled":
        return "bundled"
    base = "user" if s.scope == "user" else "project"
    return base + (" (.claude)" if s.origin == "claude" else "")


def locations(root):
    """[(directory, origin, scope)] from lowest to highest precedence."""
    root = Path(root)
    return [(BUNDLED_DIR, "pycode", "bundled"), (config.CLAUDE_DIR / "skills", "claude", "user"),
            (config.CONFIG_DIR / "skills", "pycode", "user"), (root / ".claude" / "skills", "claude", "project"),
            (root / ".pycode" / "skills", "pycode", "project")]


def _label(folder, scope, origin, root):
    if scope == "bundled":
        return f"bundled:{folder.name}"
    if scope == "user":
        return ("~/.claude/skills/" if origin == "claude" else "~/.pycode/skills/") + folder.name
    try:
        return folder.relative_to(root).as_posix()
    except ValueError:
        return str(folder)


def _is_link(p):
    """Symlink or Windows junction/reparse point."""
    try:
        if os.path.islink(p):
            return True
        st = os.lstat(p)
        return bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except OSError:
        return True


def _inside(child, parent):
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
        return True
    except (ValueError, OSError):
        return False


def _skill_md(folder):
    try:
        for e in os.scandir(folder):
            if e.name.casefold() == "skill.md" and e.is_file(follow_symlinks=False):
                return Path(e.path)
    except OSError:
        pass
    return None


def _arg_names(value):
    if value in (None, ""):
        return []
    out = []
    for n in re.split(r"[,\s]+", " ".join(frontmatter.as_list(value))):
        if re.fullmatch(r"[A-Za-z_]\w*", n) and n.upper() != "ARGUMENTS" and n not in out:
            out.append(n)
    return out


def _flag(meta, key, default):
    v = meta.get(key)
    return v if isinstance(v, bool) else default


def _load(folder, md, scope, origin, root):
    if md.stat().st_size > MAX_SKILL_BYTES:
        raise ValueError(f"SKILL.md is larger than {MAX_SKILL_BYTES // 1000} KB")
    if not _inside(md, folder):
        raise ValueError("SKILL.md points outside its folder")
    meta, body = frontmatter.parse(textio.read_loose(md))
    name = str(meta.get("name") or folder.name).strip()
    desc = " ".join(str(meta.get("description", "")).split())
    if not desc:
        first = next((l.strip().lstrip("#").strip() for l in body.splitlines() if l.strip()), "")
        desc = " ".join(first.split())[:200]
    hint = meta.get("argument-hint", "")
    if isinstance(hint, list):
        hint = "[" + ", ".join(str(h) for h in hint) + "]"
    mode = str(meta.get("mode", "")).strip().lower()
    return Skill(name, desc, " ".join(str(meta.get("when_to_use", meta.get("when-to-use", ""))).split()),
                 not _flag(meta, "disable-model-invocation", False), _flag(meta, "user-invocable", True),
                 commands.parse_allowed(meta.get("allowed-tools")), mode if mode in commands.MODES else None, str(hint),
                 _arg_names(meta.get("arguments")), body, _label(folder, scope, origin, root), folder, md, scope, origin)


def discover_all(root, builtins=(), command_names=(), mark=True):
    """Return ({casefolded name: Skill}, [shadowed Skills], [warnings]). Never raises: a bad folder is reported once and skipped.
    mark=False returns warnings without marking them as shown (used when the system prompt is built)."""
    root, found, shadowed, warnings = Path(root), {}, [], []
    builtin_keys = {b.casefold() for b in builtins}
    command_keys = {c.casefold() for c in command_names}
    for directory, origin, scope in locations(root):
        try:
            if not directory.is_dir():
                continue
            folders = sorted((e for e in os.scandir(directory) if e.is_dir(follow_symlinks=True)),
                             key=lambda e: e.name.casefold())[:MAX_SKILLS * 2]
        except OSError:
            continue
        seen_here = {}
        for e in folders:
            folder = Path(e.path)
            label = _label(folder, scope, origin, root)
            md = _skill_md(folder)
            if md is None:
                continue
            if scope == "project" and not safefs.readable(folder, root):
                _warn_once(warnings, f"{label}: the folder links outside the project; skipped.", mark)
                continue
            if scope != "bundled" and not _inside(folder, directory):
                _warn_once(warnings, f"{label}: the folder points outside {directory}; skipped.", mark)
                continue
            try:
                s = _load(folder, md, scope, origin, root)
            except (OSError, ValueError) as err:
                _warn_once(warnings, f"{label}: could not load ({err}); skipped.", mark)
                continue
            if not valid_skill_name(s.name):
                why = "is reserved" if s.name.casefold() in RESERVED else "contains characters or is a name that isn't allowed"
                _warn_once(warnings, f"{label}: the skill name {s.name!r} {why}; skipped.", mark)
                continue
            key = s.name.casefold()
            if key in seen_here:
                _warn_once(warnings, f"{label}: has the same name as {seen_here[key]} (letter case ignored); skipped.", mark)
                continue
            seen_here[key] = label
            if key in found:
                old = found[key]
                _warn_once(warnings, f"{label}: the skill '{s.name}' replaces {old.label} (higher precedence).", mark)
                shadowed.append(old)
            elif len(found) >= MAX_SKILLS:
                _warn_once(warnings, f"{label}: more than {MAX_SKILLS} skills; this one is skipped.", mark)
                continue
            found[key] = s
    for key, s in found.items():
        if s.user_invocable and key in builtin_keys:
            _warn_once(warnings, f"{s.label}: /{s.name} is a built-in command and always wins; the skill can still be loaded by the model.", mark)
        elif s.user_invocable and key in command_keys:
            _warn_once(warnings, f"{s.label}: /{s.name} is also a custom command, which wins; the skill can still be loaded by the model.", mark)
    return found, shadowed, warnings


def discover(root, builtins=(), command_names=(), mark=True):
    found, _shadowed, warnings = discover_all(root, builtins, command_names, mark)
    return found, warnings


# -- supporting files, hashing, trust ------------------------------------------------------------------------------
def supporting_files(skill):
    """(files, truncated): files in the skill folder other than SKILL.md, as SupportFile(rel, path, size), sorted, at most
    MAX_FILES. Symlinks/junctions and anything resolving outside the folder are ignored."""
    folder, out, seen, truncated = Path(skill.folder), [], 0, False
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        depth = len(Path(dirpath).relative_to(folder).parts)
        dirnames[:] = (sorted(d for d in dirnames if d not in _SKIP_DIRS and not _is_link(Path(dirpath) / d))
                       if depth < MAX_DEPTH else [])
        for f in sorted(filenames):
            seen += 1
            if seen > MAX_WALK:
                truncated = True
                break
            p = Path(dirpath) / f
            if p == Path(skill.path) or _is_link(p) or not _inside(p, folder):
                continue
            if f == MARKER and Path(dirpath) == folder:      # the install record is not part of the skill's content
                continue
            try:
                size = p.stat().st_size
            except OSError:
                continue
            out.append(SupportFile(p.relative_to(folder).as_posix(), p, size))
        if truncated:
            break
    out.sort(key=lambda x: x.rel)
    if len(out) > MAX_FILES:
        out, truncated = out[:MAX_FILES], True
    return out, truncated


def digest(skill, files=None, truncated=None):
    """SHA-256 over SKILL.md plus the sorted list of supporting files with their sizes and hashes."""
    if files is None:
        files, truncated = supporting_files(skill)
    h = hashlib.sha256()
    h.update(b"SKILL.md\0" + Path(skill.path).read_bytes() + b"\0")
    for f in files:
        fh = hashlib.sha256()
        try:
            with open(f.path, "rb") as fp:
                for chunk in iter(lambda: fp.read(1 << 20), b""):
                    fh.update(chunk)
            hv = fh.hexdigest()
        except OSError:
            hv = "unreadable"
        h.update(f"{f.rel}\0{f.size}\0{hv}\n".encode("utf-8"))
    if truncated:
        h.update(b"truncated\n")
    return h.hexdigest()


def pointed_files(skill, files):
    """Supporting files the body points the model at: named by relative path or file name, or the body uses the folder variable."""
    body = skill.body
    if "${PYCODE_SKILL_DIR}" in body or "${CLAUDE_SKILL_DIR}" in body:
        return list(files)
    low = body.casefold()
    return [f for f in files if f.rel.casefold() in low or Path(f.rel).name.casefold() in low]


def grants(skill, files):
    """What a project skill would be given or would point the model at. Empty = nothing that needs confirming."""
    out = []
    if skill.mode and skill.mode != "plan":
        out.append(f"switch to {skill.mode} mode for the turn it is loaded")
    if skill.allowed_rules:
        out.append("run these without asking during the turn it is loaded: " + ", ".join(skill.allowed_rules))
    pf = pointed_files(skill, files)
    if pf:
        out.append(f"point the model at {len(pf)} file(s) in its folder (scripts or templates it can read, or run with the bash tool, "
                   f"which still asks you)")
    return out


def read_install_record(folder):
    """The dict in <folder>/.pycode-install.json, or None (no marker, a link, unreadable or not a JSON object)."""
    p = Path(folder) / MARKER
    try:
        if _is_link(p) or not p.is_file() or p.stat().st_size > 20_000:
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_third_party(skill):
    """Installed from somewhere else by /skill install (the folder has the install marker). Treated like a project skill."""
    return skill.scope in ("user", "project") and (Path(skill.folder) / MARKER).is_file() and not _is_link(Path(skill.folder) / MARKER)


def _asks_first(skill):
    """Does this skill's first load need the user's confirmation when it has grants?"""
    return skill.scope == "project" or is_third_party(skill)


def origin_text(skill):
    """'installed from owner/repo@abc1234' for a skill installed with /skill install, else ''."""
    rec = read_install_record(skill.folder)
    if not rec:
        return ""
    repo, commit, ref = str(rec.get("repo") or ""), str(rec.get("commit") or ""), str(rec.get("ref") or "")
    if not repo:
        return "installed from a local folder: " + str(rec.get("source") or "?")
    at = commit[:7] if commit and commit != "unknown" else (ref or "unknown")
    return f"installed from {repo}@{at}"


def needs_trust(skill):
    if not _asks_first(skill):
        return False
    files, _ = supporting_files(skill)
    return bool(grants(skill, files))


def is_trusted(root, skill, dig):
    return settings.is_file_trusted(root, "skills", skill.folder, dig)


def _size(n):
    return f"{n} B" if n < 1024 else f"{n / 1024:.1f} KB" if n < 1024 * 1024 else f"{n / 1048576:.1f} MB"


def state_of(root, skill):
    """available, model-only, user-only, or disabled by trust."""
    if needs_trust(skill) and not is_trusted(root, skill, digest(skill)):
        return "disabled by trust (not approved yet; asks before its first load)"
    if skill.model_invocable and skill.user_invocable:
        return "available"
    if skill.model_invocable:
        return "model-only"
    if skill.user_invocable:
        return "user-only"
    return "unavailable (neither the model nor you can run it)"


def authorize(agent, skill):
    """Confirm a project skill's first load. Returns (ok, reason). y = once, a = always for this exact content (SKILL.md plus the
    supporting files), anything else or end of input = no. -p / no terminal = no. The prompt is shown in quiet mode too."""
    if not _asks_first(skill):
        return True, ""
    root = agent.ws.root
    files, truncated = supporting_files(skill)
    g = grants(skill, files)
    if not g:
        return True, ""
    dig = digest(skill, files, truncated)
    if is_trusted(root, skill, dig):
        return True, ""
    c = ui.console
    top = getattr(agent, "parent", None) or agent
    if not getattr(top, "can_ask", True):
        c.print(f"Skill '{skill.name}' ({skill.label}) needs your confirmation and pycode can't ask here; not loaded.",
                style="dim", markup=False, highlight=False)
        return False, "this skill was not approved by the user (pycode could not ask), so it was not loaded"
    if skill.scope == "project":
        c.print(f"[bold yellow]Skill '{escape(skill.name)}'[/] comes from this project ({escape(skill.label)}), which may not be yours.")
    else:
        c.print(f"[bold yellow]Skill '{escape(skill.name)}'[/] ({escape(skill.label)}) was downloaded by /skill install "
                f"({escape(origin_text(skill) or 'third-party')}); it is not your own.")
    c.print(f"Folder: {escape(str(skill.folder))}", highlight=False)
    c.print("Loading it would:")
    for line in g:
        c.print(f"  - {escape(line)}", highlight=False)
    c.print(f"Files in the folder (SKILL.md {_size(Path(skill.path).stat().st_size)}, plus {len(files)}{'+' if truncated else ''} more):")
    for f in files:
        c.print(f"  {escape(f.rel)}  ({_size(f.size)})", highlight=False)
    try:
        ans = c.input("[bold yellow]Load it? \\[y]es once / \\[a]lways for this exact content / anything else = no: [/]").strip().lower()
    except (EOFError, KeyboardInterrupt):
        ans = ""
    if ans in ("a", "always"):
        settings.trust_file(root, "skills", skill.folder, dig)
        return True, ""
    if ans in ("y", "yes"):
        return True, ""
    c.print(f"[dim]Skill '{escape(skill.name)}' was not loaded.[/]")
    return False, "this skill was not approved by the user, so it was not loaded. Do not retry; continue without it or ask the user."


# -- rendering a skill ---------------------------------------------------------------------------------------------
def render(skill, argtext, folder=None, shell=None):
    """Body with ${PYCODE_SKILL_DIR} / ${CLAUDE_SKILL_DIR}, named $arg, $ARGUMENTS, $0, $1 ... substituted. Substituted values are
    never expanded a second time."""
    folder = str(folder or skill.folder)
    vals = []

    def hold(v):
        vals.append(v)
        return f"\ue000{len(vals) - 1}\ue001"

    body = skill.body.replace("${PYCODE_SKILL_DIR}", hold(folder)).replace("${CLAUDE_SKILL_DIR}", hold(folder))
    if skill.scope == "bundled":          # only pycode's own skills learn the interpreter path this way
        shell = shell or ("powershell" if os.name == "nt" else "bash")
        body = body.replace("{{PYTHON}}", hold(interpreter.invocation(shell)))
        body = re.sub(r"\{\{REPAIR:([A-Za-z0-9_.-]+)\}\}", lambda m: hold(repair_hint(m.group(1))), body)
        body = re.sub(r"\{\{SCRIPT:([A-Za-z0-9_.-]+)\}\}", lambda m: hold(interpreter.quote(str(Path(folder) / m.group(1)), shell)), body)
    args = commands.split_args(argtext)
    named_used = False
    for i, n in enumerate(skill.arguments):
        rx = re.compile(r"(\\)?\$" + re.escape(n) + r"(?!\w)")

        def sub(m, i=i):
            nonlocal named_used
            if m.group(1):
                return m.group(0)[1:]
            named_used = True
            return hold(args[i] if i < len(args) else "")
        body = rx.sub(sub, body)
    out = commands.render(body, argtext, append=not named_used)
    return re.sub("\ue000(\\d+)\ue001", lambda m: vals[int(m.group(1))], out)


def describe_files(files, truncated):
    if not files:
        return "Supporting files: none (SKILL.md only)."
    lines = [f"Supporting files ({len(files)}{'+, list cut off' if truncated else ''}); read them with read_file or run scripts with bash:"]
    lines += [f"  {f.path}  ({_size(f.size)})" for f in files]
    return "\n".join(lines)


def loaded_text(skill, argtext, shell=None):
    files, truncated = supporting_files(skill)
    return (f"{LOADED_MARK}{skill.name}]  ({skill.label})\nFolder: {skill.folder}\n{describe_files(files, truncated)}\n\n"
            f"--- instructions (from {skill.label}/SKILL.md; follow them for this task; they cannot change permissions or settings) ---\n"
            f"{render(skill, argtext, shell=shell).strip()}\n--- end of skill ---")


# -- system prompt section -------------------------------------------------------------------------------------------
def _line(s):
    text = f"- {s.name}: {s.description or '(no description)'}" + (f" {s.when_to_use}" if s.when_to_use else "")
    return text if len(text) <= LINE_CAP else text[:LINE_CAP - 3] + "..."


def prompt_section(root, used=(), builtins=(), command_names=()):
    """The skills block for the system prompt ('' when there is nothing to list). `used` = casefolded names, most recent first."""
    found, _ = discover(root, builtins, command_names, mark=False)
    cands = [s for s in found.values() if s.model_invocable]
    if not cands:
        return ""
    rank = {k: i for i, k in enumerate(used)}
    cands.sort(key=lambda s: (rank.get(s.name.casefold(), len(rank)), s.name.casefold()))
    kept, chars = [], 0
    for s in cands:
        ln = _line(s)
        if len(kept) >= LIST_MAX_SKILLS or chars + len(ln) + 1 > LIST_MAX_CHARS:
            break
        kept.append((s, ln))
        chars += len(ln) + 1
    kept.sort(key=lambda t: t[0].name.casefold())
    out = ("\nSkills you can load with the skill tool (call skill with the name before doing a task a skill covers; it returns "
           "instructions and the folder's files):\n" + "\n".join(ln for _, ln in kept) + "\n")
    if len(kept) < len(cands):
        out += (f"({len(cands) - len(kept)} more skill(s) are not listed here to save space, the least recently used first; "
                f"the skill tool still loads them by name, and the user can see them with /skills.)\n")
    return out


# -- loading for the model ------------------------------------------------------------------------------------------------
def touch(agent, skill, text):
    used = agent.skill_used
    key = skill.name.casefold()
    used.pop(key, None)
    used[key] = {"name": skill.name, "text": text[:MAX_SKILL_BYTES + 20_000]}


def used_order(agent):
    """Casefolded names of skills loaded this session, most recent first."""
    return list(reversed(list(getattr(agent, "skill_used", {}))))


def register_folder(agent, skill):
    roots = getattr(agent.ws, "skill_roots", None)
    if roots is not None:
        roots.add(Path(skill.folder).resolve())


def parse_argtext(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(str(a) for a in value)
    return str(value)


def load_for_model(agent, args, builtins=()):
    """The `skill` tool. Returns the tool result text."""
    name = str(args.get("name") or "").strip().lstrip("/")
    argtext = parse_argtext(args.get("arguments"))
    found, _ = discover(agent.ws.root, mark=False)
    s = found.get(name.casefold())
    if s is None:
        avail = sorted(x.name for x in found.values() if x.model_invocable)
        return f"Error: unknown skill '{name}'. Available: {', '.join(avail) or 'none'}."
    if not s.model_invocable:
        return f"Error: the skill '{s.name}' can only be run by the user (with /{s.name}); you cannot load it."
    ok, reason = authorize(agent, s)
    if not ok:
        return f"Error: {reason}"
    text = loaded_text(s, argtext, agent.ws.shell.spec.name)
    register_folder(agent, s)
    touch(agent, s, text)
    return text + apply_turn_grants(agent, s)


def apply_turn_grants(agent, s):
    """allowed-tools and mode of a model-loaded skill apply to the rest of this turn only. Never in plan mode, never in a subagent."""
    if not (s.allowed_rules or (s.mode and s.mode != agent.mode)):
        return ""
    if getattr(agent, "parent", None) is not None:
        return "\n[Note: this skill's allowed-tools/mode are not applied inside a subagent.]"
    if agent.mode == "plan":
        return "\n[Note: plan mode is on, so this skill's allowed-tools/mode were not applied; only read-only tools work.]"
    notes = []
    if s.allowed_rules:
        agent.perms.extend_skill_allow(s.allowed_rules)
        notes.append("these run without asking for the rest of this turn: " + ", ".join(s.allowed_rules) + " (deny rules still apply)")
        ui.console.print(f"[yellow]Skill '{escape(s.name)}' allows without asking this turn: {escape(', '.join(s.allowed_rules))} "
                         f"(deny rules and the shell-delete guard still apply).[/]")
    if s.mode and s.mode != agent.mode:
        prev = agent.skill_mode_restore[1] if agent.skill_mode_restore else agent.mode
        agent.skill_mode_restore = (s.mode, prev)
        agent.mode = s.mode
        notes.append(f"mode is {s.mode} for the rest of this turn")
        ui.console.print(f"[yellow]Skill '{escape(s.name)}' runs this turn in {escape(s.mode)} mode.[/]")
    return ("\n[Granted by the skill file: " + "; ".join(notes) + "]") if notes else ""


def end_turn(agent):
    """Called when a turn ends: drop a skill's turn-only grants and restore the mode it changed."""
    agent.perms.clear_skill_allow()
    pending = agent.skill_mode_restore
    if pending:
        granted, before = pending
        if agent.mode == granted:         # unchanged (a plan the user approved switches the mode: keep that)
            agent.mode = before
        agent.skill_mode_restore = None


# -- compaction ----------------------------------------------------------------------------------------------------------
def _present(messages, name):
    mark = f"{LOADED_MARK}{name}]"
    return any(m.get("role") == "tool" and str(m.get("content") or "").startswith(mark) for m in messages)


def reattach_block(agent):
    """Text re-attaching the bodies of skills loaded earlier in this session whose load result is no longer in the conversation,
    most recent first, within a per-skill and a total character budget. '' when there is nothing to add."""
    used = getattr(agent, "skill_used", {})
    parts, total, dropped = [], 0, []
    for key in reversed(list(used)):
        item = used[key]
        if _present(agent.messages, item["name"]):
            continue
        text = item["text"]
        if len(text) > REATTACH_PER_SKILL:
            text = text[:REATTACH_PER_SKILL] + "\n[... skill text cut to fit; call skill again for the rest ...]"
        if total + len(text) > REATTACH_TOTAL:
            dropped.append(item["name"])
            continue
        parts.append(text)
        total += len(text)
    if not parts and not dropped:
        return ""
    out = "[Skills loaded earlier in this conversation, re-attached after compaction (most recent first)]\n\n" + "\n\n".join(parts)
    if dropped:
        out += ("\n\n[Not re-attached because of the size budget: " + ", ".join(dropped) +
                ". Call the skill tool again if you still need them.]")
    return out + "\n"
