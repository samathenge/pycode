"""Custom slash commands: markdown files whose body becomes a prompt.

Looked up (lowest to highest precedence; a higher one replaces a lower one with the same name):

    ~/.claude/commands/   (Claude Code's folder, read only)
    ~/.pycode/commands/
    <project>/.claude/commands/   (read only)
    <project>/.pycode/commands/

The name is the file name without `.md`; a file in a subfolder is `folder:name`. Names are matched ignoring case.
Optional frontmatter (first line must be `---`): `description`, `argument-hint`, `mode` (plan|ask|edits|auto, a pycode
extension; applies to that one turn), `allowed-tools` (rules such as `bash(git diff*)` or tool names that skip the approval
prompt for that one turn only; unknown names are ignored). Unknown keys are ignored.

Body placeholders: `$ARGUMENTS` (everything typed after the command), `$0`, `$1`, ... or `$ARGUMENTS[0]` (the arguments split
like a shell, quotes keep a multi-word value together), `\\$1` for a literal `$1`. With no placeholder and arguments typed,
`ARGUMENTS: <text>` is appended. `@file` references in the body are expanded like in any prompt.

Not supported in this slice: running shell commands from inside a command file (the `!` + backticks form). Such lines are sent
to the model as plain text.
"""
import re
import unicodedata
from collections import namedtuple
from pathlib import Path

from . import config, frontmatter, safefs, settings, textio
from .permissions import parse_rule

MAX_FILES = 500
MAX_BYTES = 200_000
MODES = ("plan", "ask", "edits", "auto")
_WARNED = set()

Command = namedtuple("Command", "name description argument_hint mode allowed_rules body label path scope digest")


def valid_name(name):
    """Names that can be typed after a slash. Control, zero-width, bidirectional, private-use and whitespace characters,
    `<`, `>`, `/` and `\\` are refused (they could hide what a command is called)."""
    if not name or len(name) > 80 or name.startswith((".", ":")) or name.endswith(":"):
        return False
    for ch in name:
        if ch in "<>/\\" or unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Cn", "Zs", "Zl", "Zp"):
            return False
    return True


def locations(root):
    """[(directory, origin, scope)] from lowest to highest precedence."""
    root = Path(root)
    return [(config.CLAUDE_DIR / "commands", "claude", "user"), (config.CONFIG_DIR / "commands", "pycode", "user"),
            (root / ".claude" / "commands", "claude", "project"), (root / ".pycode" / "commands", "pycode", "project")]


def _label(path, scope, origin, root):
    if scope == "user":
        return ("~/.claude/commands/" if origin == "claude" else "~/.pycode/commands/") + path.name
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _warn_once(warnings, msg):
    if msg not in _WARNED:
        _WARNED.add(msg)
        warnings.append(msg)


def parse_allowed(values):
    """Rules from an `allowed-tools` value; entries that aren't a known tool (or rule) are dropped."""
    rules = []
    for v in frontmatter.as_list(values):
        v = re.sub(r":\*\)$", "*)", v)               # Claude Code's `Bash(git diff:*)` prefix form
        parsed = parse_rule(v)
        if parsed:
            rules.append(parsed[0] + (f"({parsed[1]})" if parsed[1] else ""))      # canonical: Bash(...) -> bash(...), Read -> read_file
    return rules


def _load_file(path, name, label, scope):
    raw = path.stat().st_size
    if raw > MAX_BYTES:
        raise ValueError(f"larger than {MAX_BYTES // 1000} KB")
    meta, body = frontmatter.parse(textio.read_loose(path))
    hint = meta.get("argument-hint", "")
    if isinstance(hint, list):
        hint = "[" + ", ".join(str(h) for h in hint) + "]"
    mode = str(meta.get("mode", "")).strip().lower()
    return Command(name, " ".join(str(meta.get("description", "")).split()), str(hint),
                   mode if mode in MODES else None, parse_allowed(meta.get("allowed-tools")), body, label, path, scope,
                   settings.file_digest(path))


def discover(root, builtins=()):
    """Return ({casefolded name: Command}, [warnings]). Never raises: a bad file is reported once and skipped."""
    root, found, warnings = Path(root), {}, []
    builtin_keys = {b.casefold() for b in builtins}
    for directory, origin, scope in locations(root):
        try:
            if not directory.is_dir():
                continue
            files = sorted(p for p in directory.rglob("*.md") if p.is_file())[:MAX_FILES]
        except OSError:
            continue
        seen_here = {}
        if scope == "project":
            outside = [p for p in files if not safefs.readable(p, root)]
            if outside:
                _warn_once(warnings, f"{directory.parent.name}/{directory.name}: skipped {len(outside)} file(s) that link outside the project.")
                files = [p for p in files if p not in outside]
        for path in files:
            rel = path.relative_to(directory).with_suffix("")
            if len(rel.parts) > 4:
                continue
            name = ":".join(rel.parts)
            label = _label(path, scope, origin, root)
            if not valid_name(name):
                _warn_once(warnings, f"{label}: the command name {name!r} contains characters that aren't allowed; skipped.")
                continue
            key = name.casefold()
            if key in seen_here:
                _warn_once(warnings, f"{label}: differs only by letter case from {seen_here[key]}; skipped.")
                continue
            seen_here[key] = label
            if key in builtin_keys:
                _warn_once(warnings, f"{label}: /{name} is a built-in command and always wins; this file is ignored.")
                continue
            try:
                found[key] = _load_file(path, name, label, scope)
            except (OSError, ValueError) as e:
                _warn_once(warnings, f"{label}: could not load ({e}); skipped.")
    return found, warnings


def split_args(text):
    """Split like a shell: whitespace separates, single or double quotes keep a multi-word value together. A backslash is
    literal (Windows paths), except `\\"` inside double quotes."""
    out, cur, quote, started, i = [], [], None, False, 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and text[i + 1:i + 2] == '"':
                cur.append('"')
                i += 1
            else:
                cur.append(ch)
        elif ch in "\"'":
            quote, started = ch, True
        elif ch.isspace():
            if started or cur:
                out.append("".join(cur))
                cur, started = [], False
        else:
            cur.append(ch)
        i += 1
    if started or cur:
        out.append("".join(cur))
    return out


_PLACEHOLDER = re.compile(r"\\(\$(?:ARGUMENTS(?:\[\d+\])?|\d+))|\$ARGUMENTS\[(\d+)\]|\$ARGUMENTS|\$(\d+)")


def render(body, argtext, append=True):
    """Substitute the placeholders in a command body."""
    args = split_args(argtext)
    used = False

    def repl(m):
        nonlocal used
        if m.group(1):
            return m.group(1)                        # \$1 -> literal $1
        used = True
        idx = m.group(2) if m.group(2) is not None else m.group(3)
        if idx is None:
            return argtext.strip()
        i = int(idx)
        return args[i] if i < len(args) else ""

    out = _PLACEHOLDER.sub(repl, body)
    if append and not used and argtext.strip():
        out = out.rstrip("\n") + "\n\nARGUMENTS: " + argtext.strip() + "\n"
    return out
