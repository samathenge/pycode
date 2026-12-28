"""The calmer terminal look (ui_style "rich"): narration, answer label, one row per tool call, /last.

Display only. Nothing here changes what is sent to the model, what tools do, or what is saved. It is off unless the
interactive CLI turns it on (ui.rich_ui), and even then only draws on a real, non-dumb terminal."""
import os
import re

from rich.cells import cell_len, set_cell_size
from rich.panel import Panel
from rich.segment import Segment
from rich.syntax import Syntax
from rich.text import Text
from rich.theme import Theme

from . import keyguard, ui


DEFAULT_ACCENT = "#FDFBD4"      # cream. Rich and (Part B) prompt_toolkit both read ui.accent, set from this one place
LAST_LIMIT = 100_000            # characters of the latest tool output kept in memory for /last
ERROR_LINES = 3

_HEX = re.compile(r"#[0-9a-fA-F]{6}")
# Only for command lines and targets in a row: a value handed to a secret-named flag, variable or header. Ordinary prose and
# code (replies, /last, /log) must not be rewritten by guesswork, so they only get known secrets and key-shaped strings.
_ASSIGNED = re.compile(r"(?i)((?:(?:api[_-]?key|token|secret|password|passwd)[\"']?\s*[=:]\s*[\"']?"
                       r"|--(?:api[_-]?key|token|secret|password)\s+[\"']?"
                       r"|authorization[\"']?\s*[=:]\s*[\"']?(?:(?:bearer|basic|token)\s+)?))([^\s\"']{6,})")
_EXIT = re.compile(r"exit code (-?\d+)")


def configure(cfg, interactive, secrets=()):
    """Read ui_style / ui_accent. `interactive` is False for -p and JSON output, which keep today's output exactly."""
    accent = cfg.get("ui_accent")
    ui.accent = accent if isinstance(accent, str) and _HEX.fullmatch(accent) else DEFAULT_ACCENT
    ui.rich_ui = bool(interactive) and cfg.get("ui_style") != "plain" and not os.environ.get("CI")
    ui.secrets = set(secrets)


def active():
    from . import render
    return ui.rich_ui and render.terminal_ok(ui.console)


def symbols():
    try:
        "\u2713\u2717\u2726".encode(getattr(ui.console, "encoding", "") or "ascii")
        if not getattr(ui.console, "legacy_windows", False):
            return {"ok": "\u2713", "fail": "\u2717", "run": "*", "label": "\u2726", "rule": "\u2500", "edge": "\u2503",
                    "dot": "\u00b7", "prompt": "\u203a"}
    except (UnicodeError, LookupError):
        pass
    return {"ok": "+", "fail": "x", "run": "*", "label": "*", "rule": "-", "edge": "|", "dot": "|", "prompt": ">"}


def redact(text, key=None, commands=False):
    """Sanitised text with known secrets, and things shaped like keys or tokens, replaced. `commands` also hides values
    assigned to secret-named flags and headers."""
    from . import render
    text = render.redact(keyguard.redact(ui.sanitize(text)), set(ui.secrets) | ({key} if key else set()))
    if commands:
        text = _ASSIGNED.sub(lambda m: m.group(1) + "[redacted]", text)
    from .inputline import SECRET_PATTERNS
    for p in SECRET_PATTERNS:
        text = p.sub("[redacted]", text)
    return text


def clip_cells(text, width):
    if cell_len(text) <= width:
        return text
    if width <= 3:
        return set_cell_size(text, max(0, width))
    return set_cell_size(text, width - 3).rstrip() + "..."


# -- narration and answer ------------------------------------------------------------------------------------------
def rule_width(width=None):
    return max(1, min(48, (width or ui.console.width) - 1))


def label():
    """The top rule of a reply: the label in the accent colour, then a short dim green line."""
    sym = symbols()
    out = Text(f"{sym['label']} pycode", style=f"bold {ui.accent}")
    out.append(" " + sym["rule"] * max(0, rule_width() - out.cell_len - 1), style="not bold dim green")
    return out


def closing_rule():
    return Text(symbols()["rule"] * rule_width(), style="dim green")


def markdown_theme():
    """Rich's default inline code has a black background; the rich look uses none."""
    return Theme({"markdown.code": "bold cyan", "markdown.code_block": "cyan"})


def narration_lines(text, width):
    """At most two screen lines of the narration, each with the gutter; the last ends in '...' when text was cut."""
    body = " ".join(text.split())
    if not body:
        return []
    room = max(8, width - 5)
    lines = [ln.plain.rstrip() for ln in Text(body).wrap(ui.console, room)]
    if len(lines) > 2:
        lines = [lines[0], set_cell_size(lines[1], min(cell_len(lines[1]), room - 3)).rstrip(" .,") + "..."]
    return [f"  | {ln}" for ln in lines]


def print_narration(text):
    for line in narration_lines(text, ui.console.width):
        ui.console.print(Text(line, style="dim italic"), soft_wrap=True)


# -- step rows -----------------------------------------------------------------------------------------------------
_NAMES = {"read_file": "read", "write_file": "write", "edit_file": "edit", "notebook_edit": "notebook", "delete_file": "delete", "list_dir": "list",
          "web_fetch": "fetch", "web_search": "search", "bash_output": "output", "bash_kill": "kill", "todo_write": "todos"}
_FILE_TOOLS = ("read_file", "write_file", "edit_file", "notebook_edit", "delete_file", "list_dir")


def describe(agent, name, args, key=None):
    """(tool label, target) for a row. MCP rows are 'server: tool' and never show arguments."""
    if agent.mcp is not None and agent.mcp.owns(name):
        server, tool = agent.mcp.label(name)
        return redact(f"{server}: {tool}", key).replace("\n", " "), ""
    keys = {"bash": ("command",), "grep": ("pattern",), "glob": ("pattern",), "web_fetch": ("url",),
            "web_search": ("query",), "task": ("description", "prompt"), "skill": ("name",),
            "bash_output": ("job_id",), "bash_kill": ("job_id",)}.get(name, ("path",))
    value = next((args[k] for k in keys if args.get(k)), "")
    target = " ".join(redact(str(value), key, commands=True).split())
    if name == "grep" and target:
        target = f'"{target}"'
    return _NAMES.get(name, ui.sanitize(name).replace("\n", " ")), target


def row(mark, mark_style, tool, target, seconds=None, note="", indent=2, file_target=False):
    """One line, truncated to the current width."""
    width = ui.console.width - 1
    tail = note if note else ("" if seconds is None else f"{seconds:.1f}s")
    tool = clip_cells(tool, max(6, width - indent - 12))
    name = tool + " " * max(0, 6 - cell_len(tool))
    room = width - indent - 2 - cell_len(name) - 1 - (cell_len(tail) + 2 if tail else 0)
    out = Text(" " * indent)
    out.append(mark, style=mark_style)
    out.append(" ")
    out.append(name, style="cyan")
    if room >= 4:
        shown = clip_cells(target, room)
        out.append(" ")
        out.append(shown, style="cyan" if file_target else "")
        out.append(" " * max(0, min(room, 34) - cell_len(shown)))
    if tail:
        out.append("  " + tail, style="dim")
    out.truncate(width)
    return out


def outcome(result):
    """'ok', 'failed', 'denied' or 'blocked', read from the tool's result text."""
    if result.startswith(("The user denied", "No terminal to ask", "Blocked by a deny rule")):
        return "denied"
    if result.startswith(("Blocked", "Error: a PreToolUse hook blocked")):
        return "blocked"
    first = result.partition("\n")[0]
    m = _EXIT.match(first)
    if result.startswith("Error") or first.startswith("Command timed out") or (m and m.group(1) != "0"):
        return "failed"
    return "ok"


def print_step(agent, name, args, result, seconds, key=None):
    tool, target = describe(agent, name, args, key)
    state = outcome(result)
    if agent.actor and state == "ok":      # a subagent's call already has its own "subagent 'x': tool" line
        return
    indent = 4 if agent.actor else 2
    sym = symbols()
    ui.console.print(row(sym["ok" if state == "ok" else "fail"], "green" if state == "ok" else "red", tool, target,
                         seconds, note=state if state in ("denied", "blocked") else "", indent=indent,
                         file_target=name in _FILE_TOOLS), soft_wrap=True)
    if state not in ("failed", "blocked"):
        return
    lines = [ln.rstrip() for ln in redact(result, key).split("\n") if ln.strip() and not ln.startswith("[shell:")]
    if name == "bash" and len(lines) > 1 and _EXIT.match(lines[0]):
        lines = lines[1:]
    for line in lines[-ERROR_LINES:]:
        ui.console.print(Text(clip_cells(f"{' ' * indent}  | {line.expandtabs(4)}", ui.console.width - 1), style="dim"),
                         soft_wrap=True)
    ui.console.print(Text(f"{' ' * indent}  full output: /last", style="dim"))


def running_label(agent, name, args, key=None):
    tool, target = describe(agent, name, args, key)
    return clip_cells(f"{tool}  {target}".rstrip(), max(10, ui.console.width - 12))


# -- /last ---------------------------------------------------------------------------------------------------------
def remember(name, result, key=None):
    text = redact(result, key)
    if len(text) > LAST_LIMIT:
        half = LAST_LIMIT // 2
        text = f"{text[:half]}\n...[{len(text) - LAST_LIMIT} characters left out]...\n{text[-half:]}"
    ui.last = (ui.sanitize(name), text)


def print_last(key=None):
    if ui.last is None:
        ui.console.print("No tool has run yet.")
        return
    name, text = ui.last
    ui.console.print(f"{name}:", style="dim", markup=False, highlight=False)
    ui.console.print(redact(text, key), markup=False, highlight=False)


# -- turn summary --------------------------------------------------------------------------------------------------
_PYTEST_LINE = re.compile(r"^(?:=+ )?((?:\d+ [a-z]+(?:, )?)+) in [\d.]+s\b")
_UNITTEST = re.compile(r"^Ran (\d+) tests? in [\d.]+s\s+(OK|FAILED)(?: \((.*)\))?\s*$", re.M)


def parse_tests(command, output):
    """(passed, total) parsed from a pytest or unittest run, or None. Skipped tests are in neither number."""
    if "pytest" not in command and "unittest" not in command:
        return None
    output = ui.sanitize(output)
    for line in reversed(output.split("\n")):
        m = _PYTEST_LINE.match(line.strip())
        if m:
            n = {word: int(num) for num, word in re.findall(r"(\d+) ([a-z]+)", m.group(1))}
            passed = n.get("passed", 0)
            total = passed + n.get("failed", 0) + n.get("error", 0) + n.get("errors", 0)
            return (passed, total) if total else None
    found = _UNITTEST.findall(output)
    if found:
        ran, _state, extra = found[-1]
        n = {k.strip(): int(v) for k, _, v in (p.partition("=") for p in extra.split(",")) if v.isdigit()}
        total = int(ran) - n.get("skipped", 0) - n.get("expected failures", 0)
        passed = total - n.get("failures", 0) - n.get("errors", 0) - n.get("unexpected successes", 0)
        return (max(0, passed), total) if total > 0 else None
    return None


def summary_line(steps, files, tests, seconds):
    """'- 3 steps . 1 file changed . tests 38/38 . 12s -'; anything zero or unknown is left out."""
    if not steps:
        return None
    sym = symbols()
    parts = [f"{steps} step{'' if steps == 1 else 's'}"]
    if files:
        parts.append(f"{files} file{'' if files == 1 else 's'} changed")
    if tests:
        parts.append(f"tests {tests[0]}/{tests[1]}")
    if seconds >= 1:
        parts.append(f"{int(seconds)}s" if seconds < 60 else f"{int(seconds) // 60}m {int(seconds) % 60}s")
    return f"  {sym['rule']} " + f" {sym['dot']} ".join(parts) + f" {sym['rule']}"


def print_summary(steps, files, tests, seconds):
    line = summary_line(steps, files, tests, seconds)
    if line is None:
        return
    ui.console.print(Text(clip_cells(line, ui.console.width - 1), style="dim"), soft_wrap=True)
    if ui.quiet:
        ui.console.print(Text("  /log shows exactly what ran", style="dim"))


# -- permission prompts --------------------------------------------------------------------------------------------
def syntax(code, lexer):
    """A code or diff preview. The rich look has no background and shows no control characters or known secrets."""
    if not active():
        return Syntax(code, lexer, word_wrap=True)
    from . import render
    return Syntax(render.redact(ui.sanitize(code), ui.secrets), lexer, word_wrap=True, theme="ansi_dark",
                  background_color="default")


class _Edge:
    """A left edge beside `body`, re-wrapped to the width at print time: no closed box."""

    def __init__(self, body, style):
        self.body, self.style = body, style

    def __rich_console__(self, console, options):
        edge = console.get_style(self.style)
        inner = options.update(width=max(10, options.max_width - 5), height=None)
        for line in console.render_lines(self.body, inner, pad=False):
            yield Segment(f"  {symbols()['edge']} ", edge)
            yield from line
            yield Segment.line()


def boxed(body, title, border_style, tool=None):
    """Today's Panel, or in the rich look a left edge (with the title kept when it says more than the tool's name)."""
    if not active():
        return Panel(body, title=title, border_style=border_style)
    from . import render
    if isinstance(body, str):
        body = Text.from_markup(render.redact(ui.sanitize(body), ui.secrets))
    elif isinstance(body, Text) and render.redact(body.plain, ui.secrets) != body.plain:
        body = Text(render.redact(body.plain, ui.secrets))
    if title != tool:
        ui.console.print(Text(f"  {title}", style="dim"))
    return _Edge(body, border_style)
