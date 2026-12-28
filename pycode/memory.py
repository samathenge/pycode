"""Memory files: instructions pycode adds to the system prompt.

Loaded in order: ~/.pycode/PYCODE.md (yours, for every project), then the first of PYCODE.md /
AGENTS.md / CLAUDE.md in the project root. A line `@import some/file.md` inside a memory file is
replaced by that file's contents (path relative to the memory file, must stay inside the memory
file's folder, one level deep, size-capped).
"""
import re
from pathlib import Path

from . import config, keyguard, safefs, textio
from .errors import ToolError

PROJECT_NAMES = ("PYCODE.md", "AGENTS.md", "CLAUDE.md")
USER_LIMIT = 4000
PROJECT_LIMIT = 8000
IMPORT_LIMIT = 4000
_IMPORT = re.compile(r"^[ \t]*@import[ \t]+(.+?)[ \t]*$", re.M)


def user_memory_path():
    return config.CONFIG_DIR / "PYCODE.md"      # looked up at call time (tests redirect CONFIG_DIR)


def project_memory_path(root):
    """The project's memory file: the first of PYCODE.md/AGENTS.md/CLAUDE.md that exists, else PYCODE.md."""
    root = Path(root)
    for name in PROJECT_NAMES:
        if (root / name).is_file() and safefs.readable(root / name, root):
            return root / name
    return root / "PYCODE.md"


def skipped(root):
    """Names of project memory files that are not used because they are links leading outside the project."""
    root = Path(root)
    return [n for n in PROJECT_NAMES if safefs.is_link(root / n) and not safefs.readable(root / n, root)]


def skipped_note(root):
    names = skipped(root)
    return f"Skipped {len(names)} project instruction file(s) that link outside the project: {', '.join(names)}." if names else ""


def _read(p, limit):
    return keyguard.redact(textio.read_loose(p))[:limit]      # redacted before the cut; handles UTF-16 / BOM / cp1252 memory files made by Windows tools


def _cap(text, limit):
    return text if len(text) <= limit else text[:limit] + "\n[... memory file truncated ...]"


def expand_imports(path, text):
    """Replace `@import file` lines. Imported files are not scanned for further imports."""
    base = Path(path).parent.resolve()

    def repl(m):
        arg = m.group(1).strip().strip("\"'")
        try:
            target = (base / arg).resolve()
            target.relative_to(base)
        except (ValueError, OSError):
            return f"[import skipped: {arg} is outside the memory file's folder]"
        if not target.is_file():
            return f"[import skipped: {arg} not found]"
        try:
            body = _read(target, IMPORT_LIMIT)
        except OSError as e:
            return f"[import failed: {arg} ({type(e).__name__})]"
        return f"[Imported from {arg}]\n{body.rstrip()}\n[End of {arg}]"

    return _IMPORT.sub(repl, text)


def load(ws):
    """[(scope, display_name, text)] for each memory file that exists, in load order."""
    out = []
    u = user_memory_path()
    label = "~/.pycode/PYCODE.md"
    if not u.is_file() and (config.CLAUDE_DIR / "CLAUDE.md").is_file():     # Claude Code's user memory, read only, used when ours is absent
        u, label = config.CLAUDE_DIR / "CLAUDE.md", "~/.claude/CLAUDE.md"
    if u.is_file():
        try:
            out.append(("user", label, _cap(expand_imports(u, _read(u, USER_LIMIT * 4)), USER_LIMIT)))
        except OSError:
            pass
    p = project_memory_path(ws.root)
    if p.is_file() and safefs.readable(p, ws.root):
        try:
            out.append(("project", p.name, _cap(expand_imports(p, _read(p, PROJECT_LIMIT * 4)), PROJECT_LIMIT)))
        except OSError:
            pass
    return out


def system_prompt_sections(ws):
    """The text appended to the system prompt ('' when there are no memory files)."""
    parts = []
    for scope, name, text in load(ws):
        if not text.strip():
            continue
        label = f"User instructions from {name}" if scope == "user" else f"Project instructions from {name}"
        parts.append(f"\n{label}:\n{text}\n")
    return "".join(parts)


def append_note(path, note, root=None):
    """Add `- note` as a new line at the end of a memory file (creating it). Returns an error string or None."""
    path = Path(path)
    note = " ".join(note.split())
    if root is not None and safefs.is_link(path) and not safefs.readable(path, root):
        return f"Could not write {path}: it is a link that leads outside the project."
    try:
        if path.is_file():
            tf = textio.read(path)               # keep the file's own encoding and line endings
            text, eol, enc = tf.text, tf.eol, tf.enc
        else:
            text, eol, enc = "", "\n", textio.UTF8
        sep = "" if not text or text.endswith("\n") else "\n"
        textio.write(path, f"{text}{sep}- {note}\n", eol, enc)
    except (OSError, ToolError) as e:
        return f"Could not write {path}: {type(e).__name__}: {e}"
    return None


INIT_PROMPT = """Create a PYCODE.md file in the project root that will help future sessions work in this repository.
First explore the project with list_dir, glob, grep and read_file (README, package/build files, a few source files, tests, CI config).
Then write PYCODE.md with write_file. Keep it under about 80 lines and include only what you verified:
- what the project is, in one or two sentences
- how to install, build, run and test (exact commands)
- the architecture: main folders/modules and what each is for
- coding conventions and gotchas you noticed
Do not invent commands or facts. {existing}"""
