"""The main prompt: history, multi-line input, completion, a status line and Ctrl+C/Ctrl+D handling (prompt_toolkit).

Only the main `> ` prompt uses this. Approval and trust questions keep using plain `console.input`. When stdin or stdout is
not a terminal (pipes, `-p`, CI) or prompt_toolkit cannot start, `create()` returns None and the REPL uses its plain prompt.
Nothing here may raise into the REPL: completion and the status line swallow their own errors.
"""
import inspect
import os
import re
import shutil
import sys
import time
from itertools import islice
from pathlib import Path

from . import clipboard, commands, config, gitinfo, keyguard, safefs, skills, ui, update_check
from . import style as style_mod
from .clipboard import read_clipboard_text

HISTORY_LIMIT = 1000
COMPLETE_CAP = 200              # most candidates offered for one @ completion
SCAN_CAP = 5000                 # most directory entries looked at for one @ completion
DOUBLE_CTRL_C = 2.0             # seconds
HINT = "Press Ctrl+C again (or Ctrl+D) to exit"
PLAIN_ENV = "PYCODE_PLAIN_INPUT"   # set to anything non-empty to force the plain prompt
PASTE_CAP = 200_000             # most characters one Ctrl+V inserts
PASTE_HINT = "Nothing to paste (the clipboard holds no text)"

# -- what never goes into the history file -------------------------------------------------------------------------
# One place for the list. A line is kept out of the history (file and memory) if it matches any of these.
SECRET_WORDS = ("--env", "api_key", "api-key", "apikey", "token", "secret", "password", "bearer ", "authorization")
SECRET_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])(?:sk-|nvapi-|github_pat_|gh[pousr]_)[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9\-]{8,})"),
)
SECRET_COMMANDS = (                  # commands whose arguments are credentials or launch commands that may carry them
    re.compile(r"^/(?:provider|key)(?:\s|$)", re.I),
    re.compile(r"^/search\s+key(?:\s|$)", re.I),
    re.compile(r"^/mcp\s+add(?:\s|$)", re.I),
)


def is_secret_line(line):
    """True if `line` must not be remembered (it may hold a key, a token, a password or an env assignment)."""
    s = (line or "").strip()
    low = s.lower()
    if keyguard.redact(s) != s:          # a key pycode knows, whatever it looks like
        return True
    if any(w in low for w in SECRET_WORDS):
        return True
    if any(p.search(s) for p in SECRET_PATTERNS):
        return True
    return any(p.search(s) for p in SECRET_COMMANDS)


# -- history -------------------------------------------------------------------------------------------------------

def history_path():
    return config.CONFIG_DIR / "history"       # looked up at call time so tests can redirect the config folder


def history_enabled(agent, cfg):
    """No history file with --no-session, "save_sessions": false or "history": false."""
    return bool(getattr(agent, "save_sessions", True)) and cfg.get("save_sessions", True) is not False and cfg.get("history", True) is not False


def _open_private(path, flags):
    """Open like config.write_json_private: owner-only on POSIX, a no-op on Windows."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, flags, 0o600)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return os.fdopen(fd, "w", encoding="utf-8", newline="\n")


def _parse(text):
    out, cur = [], []
    for line in text.split("\n"):
        if line.startswith("+"):
            cur.append(line[1:])
        elif cur:
            out.append("\n".join(cur))
            cur = []
    if cur:
        out.append("\n".join(cur))
    return out


def _format(entry):
    return "\n# " + time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + "".join(f"+{l}\n" for l in entry.split("\n"))


def make_history(path=None, limit=HISTORY_LIMIT):
    """A prompt_toolkit History. path=None keeps it in memory only (nothing is written)."""
    from prompt_toolkit.history import History

    class SafeHistory(History):
        def __init__(self):
            super().__init__()
            self.path = Path(path) if path else None
            self.limit = limit
            self._count = None
            self._last = None

        def _read(self):
            if self.path is None:
                return []
            try:
                return _parse(self.path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                return []

        def load_history_strings(self):
            if self.path is None:                   # memory only: keep what this session already added (a line can be
                yield from list(self._loaded_strings)   # submitted before the first background load runs)
                return
            entries = self._read()[-self.limit:]
            if entries:
                self._last = entries[-1]
            for e in reversed(entries):             # newest first
                yield e

        def append_string(self, string):
            if not string or not string.strip() or is_secret_line(string):
                return
            if self._loaded and self._loaded_strings:
                if self._loaded_strings[0] == string:
                    return
            elif self._last == string:
                return
            self._last = string
            super().append_string(string)

        def store_string(self, string):
            if self.path is None:
                return
            try:
                if self._count is None:
                    self._count = len(self._read())
                with _open_private(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND) as f:
                    f.write(_format(string))
                self._count += 1
                if self._count > self.limit:
                    entries = self._read()[-self.limit:]
                    with _open_private(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC) as f:
                        f.write("".join(_format(e) for e in entries))
                    self._count = len(entries)
            except OSError:
                pass                                # history is a convenience; never break the prompt

    return SafeHistory()


# -- completion ----------------------------------------------------------------------------------------------------

BUILTIN_DESCRIPTIONS = {
    "help": "show help", "exit": "quit", "quit": "quit (same as /exit)", "clear": "reset the conversation",
    "mode": "set the permission mode: ask, edits, auto or plan", "plan": "read-only plan mode", "auto": "hands-off quiet mode (/auto off to leave)",
    "log": "list what the model ran", "last": "full output of the latest tool call", "undo": "roll back the file changes of your last prompt", "checkpoints": "list prompts that changed files",
    "permissions": "show allow/ask/deny rules", "allow": "always allow a tool or command pattern", "deny": "always block a pattern",
    "ask": "always ask first for a pattern", "context": "show how full the conversation is", "metrics": "tokens, time and cost per turn", "vision": "send images to the model (on, off, auto)",
    "window": "set the model's context size", "compact": "summarize older conversation to free context", "jobs": "list background jobs",
    "kill": "stop a background job", "models": "list the models your provider offers", "model": "switch model (this session)",
    "provider": "switch provider (this session)", "custom": "enter your own base URL, model and key", "save": "make this provider and model your default",
    "test": "check what your provider supports", "debug": "toggle printing of HTTP requests", "todos": "show the model's to-do list",
    "init": "have the model write a PYCODE.md", "memory": "show loaded memory files", "resume": "continue an earlier conversation", "chats": "pick a previous conversation to continue",
    "sessions": "list saved conversations", "commands": "list your custom commands", "skills": "list skills and their state",
    "skill": "install, update or remove a skill", "agents": "list subagents", "search": "web_search setup", "hooks": "list hooks",
    "trust": "review and trust this project's settings", "mcp": "list and manage MCP servers", "update": "check for a newer pycode and how to install it",
}


def _short(text, n=70):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def _discover_quietly(root, builtins):
    """(custom commands, user-invocable skills) without using up the 'warn once' memory the /commands and /skills listings rely on."""
    kept = set(commands._WARNED)
    try:
        found, _w = commands.discover(root, builtins)
    finally:
        commands._WARNED.clear()
        commands._WARNED.update(kept)
    sfound, _sw = skills.discover(root, builtins, found.keys(), mark=False)
    return found, sfound


def make_slash_completer(root_fn, builtins, ttl=2.0):
    from prompt_toolkit.completion import Completer, Completion

    class SlashCompleter(Completer):
        """/ at the very start of the input: built-in commands, custom commands and user-invocable skills."""

        def __init__(self):
            self.ttl = ttl
            self._cache = None        # (time, word, entries)

        def entries(self, word):
            now = time.monotonic()
            c = self._cache
            if c and word and word.startswith(c[1]) and now - c[0] < self.ttl:      # same typing run: reuse; a bare "/" starts afresh
                return c[2]
            root = root_fn()
            out = {b.casefold(): (b, BUILTIN_DESCRIPTIONS.get(b, ""), "") for b in builtins}
            found, sfound = _discover_quietly(root, builtins)
            for key, cmd in found.items():
                out.setdefault(key, (cmd.name, cmd.description, cmd.argument_hint or ""))
            for key, s in sfound.items():
                if s.user_invocable:
                    out.setdefault(key, (s.name, s.description, s.argument_hint or ""))
            entries = sorted(out.values(), key=lambda e: e[0].casefold())
            self._cache = (now, word, entries)
            return entries

        def get_completions(self, document, complete_event):
            try:
                text = document.text_before_cursor
                if not text.startswith("/") or any(ch.isspace() for ch in text):
                    return
                word = text[1:]
                for name, desc, hint in self.entries(word):
                    if name.casefold().startswith(word.casefold()):
                        meta = _short((hint + "  " if hint else "") + desc)
                        yield Completion("/" + name, start_position=-len(text), display="/" + name, display_meta=meta)
            except Exception:
                return

    return SlashCompleter()


_MENTION_AT_END = re.compile(r"(?<![\w@/\\.\-])@(?:\"([^\"\n]*)|'([^'\n]*)|([^\s\"']*))$")


def mention_context(text_before):
    """(partial path typed after the @, quote char or None) if the cursor is inside an @file mention, else None."""
    m = _MENTION_AT_END.search(text_before)
    if not m:
        return None
    if m.group(1) is not None:
        return m.group(1), '"'
    if m.group(2) is not None:
        return m.group(2), "'"
    return m.group(3), None


def list_candidates(ws, dir_part, cache=None, ttl=3.0):
    """[(name, is_dir)] of the entries in project folder `dir_part` that an @file mention could name: .gitignore'd entries and
    SKIP_DIRS are left out, nothing is walked recursively, and at most SCAN_CAP entries are looked at."""
    from .errors import ToolError
    parts = [p for p in re.split(r"[\\/]+", dir_part) if p]
    if any(p in gitinfo.SKIP_DIRS for p in parts):
        return []
    try:
        base = ws.safe_path("/".join(parts) or ".")
    except (ToolError, OSError):
        return []
    key = str(base)
    now = time.monotonic()
    if cache is not None and key in cache and now - cache[key][0] < ttl:
        return cache[key][1]
    try:
        with os.scandir(base) as it:
            raw = list(islice(it, SCAN_CAP))
    except OSError:
        return []
    items = []
    for e in raw:
        if safefs.is_link(e.path) and not safefs.readable(e.path, ws.root):
            continue
        try:
            d = e.is_dir()
        except OSError:
            d = False
        if d and e.name in gitinfo.SKIP_DIRS:
            continue
        items.append((e.name, d, Path(e.path)))
    if items:
        try:
            ignored = gitinfo.ignored_paths(ws.root, [p for _n, _d, p in items])      # git mode: respect .gitignore
        except Exception:
            ignored = set()
        items = [i for i in items if i[2] not in ignored and Path(os.path.normpath(i[2])) not in ignored]
    items.sort(key=lambda i: (not i[1], i[0].casefold()))
    result = [(n, d) for n, d, _p in items]
    if cache is not None:
        cache[key] = (now, result)
    return result


def make_mention_completer(ws_fn, cap=COMPLETE_CAP):
    from prompt_toolkit.completion import Completer, Completion

    class MentionCompleter(Completer):
        """@ followed by a path: project files and folders, one folder level at a time, relative to the project root."""

        def __init__(self):
            self.cap = cap
            self._cache = {}

        def get_completions(self, document, complete_event):
            try:
                ctx = mention_context(document.text_before_cursor)
                if ctx is None:
                    return
                partial, quote = ctx
                cut = max(partial.rfind("/"), partial.rfind("\\"))
                dir_part, prefix = partial[:cut + 1], partial[cut + 1:]
                dir_part = dir_part.replace("\\", "/")
                shown_dir = partial[:cut + 1]
                entries = list_candidates(ws_fn(), dir_part, self._cache)
                n = 0
                for name, is_dir in entries:
                    if n >= self.cap:
                        break
                    if not name.casefold().startswith(prefix.casefold()):
                        continue
                    if name.startswith(".") and not prefix.startswith("."):
                        continue
                    tail = "/" if is_dir else ""
                    awkward = any(ch.isspace() for ch in name) or "'" in name or '"' in name
                    if quote is not None:                    # already inside quotes: finish the name, close the quote on files
                        text = name + (tail if is_dir else quote)
                        start = -len(prefix)
                    elif awkward:                            # needs quotes: rewrite the whole mention
                        q = '"' if '"' not in name else "'"
                        if q in name:
                            continue
                        text = "@" + q + shown_dir + name + (tail if is_dir else q)
                        start = -(len(partial) + 1)
                    else:
                        text = name + tail
                        start = -len(prefix)
                    n += 1
                    yield Completion(text, start_position=start, display=name + tail, display_meta="folder" if is_dir else "")
            except Exception:
                return

    return MentionCompleter()


# -- the status line -----------------------------------------------------------------------------------------------

_BRANCH_CACHE = {}


def git_branch(root):
    """Current branch (or short commit when detached) read straight from .git/HEAD; None if not cheaply known."""
    try:
        now = time.monotonic()
        hit = _BRANCH_CACHE.get(str(root))
        if hit and now - hit[0] < 3.0:
            return hit[1]
        gitdir = Path(root) / ".git"
        if gitdir.is_file():                                  # worktree or submodule: ".git" is a file pointing at the real folder
            line = gitdir.read_text(encoding="utf-8", errors="replace").strip()
            gitdir = (Path(root) / line[len("gitdir:"):].strip()) if line.startswith("gitdir:") else None
        branch = None
        if gitdir is not None and gitdir.is_dir() and not safefs.is_link(gitdir / "HEAD"):
            head = (gitdir / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
            if head.startswith("ref:"):
                branch = head.split("/", 2)[-1] if head.startswith("ref: refs/heads/") else head[4:].strip()
            elif head:
                branch = head[:7]
        _BRANCH_CACHE[str(root)] = (now, branch)
        return branch
    except Exception:
        return None


MODE_STYLE = {"plan": "fg:ansicyan bold", "auto": "fg:ansiyellow bold"}


def toolbar_fragments(agent, width=80):
    """[(style, text)] for the one-line status bar. Parts are dropped from the least important end when `width` is small.
    Never raises: any error gives an empty list."""
    try:
        return _toolbar_fragments(agent, width)
    except Exception:
        return []


def _toolbar_fragments(agent, width):
    mode = str(agent.mode)
    mode_text = mode + (" (quiet)" if mode == "auto" and ui.quiet else "")
    parts = {"mode": (MODE_STYLE.get(mode, ""), mode_text)}
    try:
        info = agent.context_info()
        if info.get("window"):
            pct = int(info.get("percent", 0))
            parts["ctx"] = ("fg:ansired" if pct >= 90 else "fg:ansiyellow" if pct >= 75 else "", f"ctx {pct}%" + ("?" if info.get("assumed") else ""))
    except Exception:
        pass
    model = str(getattr(agent, "model", "") or "")
    if model:
        parts["model"] = ("", model)
    mgr = getattr(agent, "mcp", None)
    if mgr is not None and getattr(mgr, "conns", None):
        conns = list(mgr.conns.values())
        ready = sum(1 for c in conns if c.state == "ready")
        if ready:
            parts["mcp"] = ("", f"mcp {ready}" if ready == len(conns) else f"mcp {ready}/{len(conns)}")
    root = agent.ws.root
    folder = root.name or str(root)
    branch = git_branch(root)
    parts["folder"] = ("", folder)
    if branch:
        parts["branch"] = ("", f"({branch})")
    seg = update_check.segment()
    if seg:
        parts["update"] = ("fg:ansiyellow", seg)            # only when a newer version is known

    order = ["mode", "ctx", "model", "mcp", "update", "folder", "branch"]
    drop = ["branch", "folder", "mcp", "model", "ctx"]      # least important first: the update notice outlives them
    room = max(10, width - 1)

    def render(keys, model_text):
        out = [("", " ")]
        for i, k in enumerate(keys):
            if k == "branch":
                out.append(("", " "))
            elif i:
                out.append(("fg:ansibrightblack", " | "))
            out.append((parts[k][0], model_text if k == "model" else parts[k][1]))
        return out

    def size(frags):
        return sum(len(t) for _s, t in frags)

    keys = [k for k in order if k in parts]
    model_text = parts.get("model", ("", ""))[1]
    for d in drop:
        if size(render(keys, model_text)) <= room:
            break
        if d in keys:
            keys.remove(d)
    while "model" in keys and size(render(keys, model_text)) > room and len(model_text) > 4:
        model_text = model_text[:-2].rstrip("-_. ") + "…" if not model_text.endswith("…") else model_text[:-2] + "…"
    for d in ("model", "ctx"):                              # very narrow: the mode alone is what is left
        if size(render(keys, model_text)) > room and d in keys:
            keys.remove(d)
    if size(render(keys, model_text)) > room and "update" in keys and "mode" in keys:
        keys.remove("mode")                                # the update notice is kept even over the mode
    if "update" in keys:
        upd = parts["update"][1]
        while size(render(keys, model_text)) > room and len(upd) > len("update"):
            upd = upd[:-2] + "…" if not upd.endswith("…") else upd[:-2]
            parts["update"] = (parts["update"][0], upd)     # very narrow: 'update 0.4…', never wider than the window
    return render(keys, model_text)


def toolbar_text(agent, width=80):
    return "".join(t for _s, t in toolbar_fragments(agent, width))


def clean_paste(text):
    """Clipboard text made safe to insert: one newline style, no control characters (except newline and tab), capped."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.encode("utf-8", "replace").decode("utf-8")          # a lone surrogate could not be saved to the history
    return ui.sanitize(text)[:PASTE_CAP]


# -- the input line itself -----------------------------------------------------------------------------------------

def terminal_ok():
    """True when both stdin and stdout are terminals and nothing asks for the plain prompt."""
    if os.environ.get(PLAIN_ENV):
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError, OSError):
        return False


class InputLine:
    def __init__(self, agent, builtins, cfg=None, *, history=None, input=None, output=None, on_hint=None, clipboard_reader=None):
        from prompt_toolkit import PromptSession
        from prompt_toolkit.styles import Style

        cfg = config.load_config() if cfg is None else cfg
        self.agent = agent
        self.on_hint = on_hint
        self.clipboard_reader = clipboard_reader or read_clipboard_text
        self.last_ctrl_c = None
        self.clock = time.monotonic
        self.status = cfg.get("status_line", True) is not False
        self._tb = (0.0, None, None)
        if history is None:
            history = make_history(history_path() if history_enabled(agent, cfg) else None)
        no_color = bool(os.environ.get("NO_COLOR"))
        style = Style.from_dict({"bottom-toolbar": "noreverse", "bottom-toolbar.text": "noreverse",
                                 **({"completion-menu.completion.current": "reverse", "completion-menu.completion": "noreverse"} if no_color else {})})
        if style_mod.active() and not no_color:       # dim toolbar; warning colours in its fragments still apply
            style = Style.from_dict({"bottom-toolbar": "noreverse", "bottom-toolbar.text": "noreverse fg:ansibrightblack"})
        from prompt_toolkit.completion import merge_completers
        extra = {}
        if style_mod.active() and "placeholder" in inspect.signature(PromptSession).parameters:
            extra["placeholder"] = self._placeholder
        completer = merge_completers([make_slash_completer(lambda: self.agent.ws.root, sorted(builtins)),
                                      make_mention_completer(lambda: self.agent.ws)])
        self.session = PromptSession(
            message=self._message, multiline=True, history=history, completer=completer, complete_while_typing=True,
            complete_in_thread=True, key_bindings=self._bindings(), bottom_toolbar=self._toolbar if self.status else None,
            prompt_continuation=self._continuation, style=style, include_default_pygments_style=False,
            mouse_support=False, enable_history_search=False, reserve_space_for_menu=3, input=input, output=output, **extra)
        if clipboard.is_windows() and cfg.get("resize_redraw", True) is not False and terminal_ok():
            self._install_resize_handler()

    # -- pieces ----------------------------------------------------------------------------------------------------
    def _width(self):
        try:
            return self.session.app.output.get_size().columns
        except Exception:
            return shutil.get_terminal_size((80, 24)).columns

    def _message(self):
        plan = self.agent.mode == "plan"
        if style_mod.active():
            # a thin rule above the input rather than a frame: a frame's fixed-width box breaks on resize
            sym = style_mod.symbols()
            colour = "" if os.environ.get("NO_COLOR") else f"fg:{ui.accent}"
            rule = (colour, sym["rule"] * style_mod.rule_width(self._width()) + "\n")
            if plan:
                return [rule, ("" if os.environ.get("NO_COLOR") else "fg:ansicyan bold", f"plan{sym['prompt']} ")]
            return [rule, (f"{colour} bold", f"{sym['prompt']} ")]
        return [("fg:ansicyan bold" if plan else "fg:ansigreen bold", "plan> " if plan else "> ")]

    def _placeholder(self):
        if not style_mod.active():
            return ""
        text = style_mod.clip_cells("Ask me anything... (/ for commands)", max(0, self._width() - 8))
        return [("" if os.environ.get("NO_COLOR") else "fg:ansibrightblack", text)]

    @staticmethod
    def _continuation(width, line_number, wrap_count):
        return [("fg:ansibrightblack", " " * max(0, width - 2) + (". " if wrap_count == 0 else "  "))]

    def _toolbar(self):
        try:
            from prompt_toolkit.application import get_app
            try:
                width = get_app().output.get_size().columns
            except Exception:
                width = shutil.get_terminal_size((80, 24)).columns
            now = time.monotonic()
            if now - self._tb[0] < 1.0 and self._tb[1] == width:
                return self._tb[2]
            frags = toolbar_fragments(self.agent, width)
            self._tb = (now, width, frags)
            return frags
        except Exception:
            return []

    def _install_resize_handler(self):
        """Windows re-wraps printed text on resize, so the renderer's remembered cursor position can be wrong.
        Erase the prompt's own rows (the renderer knows how tall it drew itself), then redraw from its top:
        clearing only from the cursor row down leaves the rows above it behind, which is what scatters the
        screen. Best effort: never raises."""
        try:
            app = self.session.app
            original = app._on_resize

            def on_resize():
                try:
                    if not app.is_running or app.is_done:
                        return
                    app.renderer.erase(leave_alternate_screen=False)   # up by the prompt height, clear down, reset
                    app._request_absolute_cursor_position()
                    app._redraw()
                except Exception:
                    try:
                        original()                      # prompt_toolkit's own handling
                    except Exception:
                        pass

            app._on_resize = on_resize
        except Exception:
            pass

    def _paste(self, event):
        try:
            text = clean_paste(self.clipboard_reader())
            if text:
                # one edit, never submitted; no completion pop-up, so the next Enter sends the prompt as pasted
                event.current_buffer.insert_text(text, fire_event=False)
            elif clipboard.is_windows():
                self._hint(event, PASTE_HINT)
        except Exception:
            pass

    def _hint(self, event, message=HINT):
        if self.on_hint is not None:
            self.on_hint(message)
            return
        from prompt_toolkit.formatted_text import FormattedText
        from prompt_toolkit.application import run_in_terminal
        from prompt_toolkit.shortcuts import print_formatted_text
        out = event.app.output
        run_in_terminal(lambda: print_formatted_text(FormattedText([("fg:ansibrightblack", message)]), output=out))

    def _bindings(self):
        from prompt_toolkit.application import get_app
        from prompt_toolkit.enums import DEFAULT_BUFFER
        from prompt_toolkit.filters import Condition, has_focus
        from prompt_toolkit.key_binding import KeyBindings

        kb = KeyBindings()
        menu_open = Condition(lambda: get_app().current_buffer.complete_state is not None)

        @kb.add("enter")
        def _enter(event):
            b = event.current_buffer
            cs = b.complete_state
            if cs is not None and cs.current_completion is not None and mention_context(b.document.text_before_cursor) is not None:
                b.complete_state = None                       # Enter on a highlighted @file: accept it, don't submit
                return
            doc = b.document
            if doc.current_line_before_cursor.endswith("\\") and not doc.current_line_after_cursor:
                b.delete_before_cursor(1)                      # a trailing backslash continues on the next line
                b.insert_text("\n")
                return
            b.validate_and_handle()

        @kb.add("c-v", filter=has_focus(DEFAULT_BUFFER))
        @kb.add("s-insert", filter=has_focus(DEFAULT_BUFFER))
        def _paste(event):
            self._paste(event)

        @kb.add("escape", "enter")
        @kb.add("c-j")
        def _newline(event):
            event.current_buffer.insert_text("\n")

        @kb.add("tab")
        def _tab(event):
            b = event.current_buffer
            if b.complete_state:
                b.complete_next()
            else:
                b.start_completion(select_first=False, insert_common_part=False)

        @kb.add("s-tab", filter=menu_open)
        def _shift_tab(event):
            event.current_buffer.complete_previous()

        @kb.add("down", filter=menu_open)
        def _down(event):
            event.current_buffer.complete_next()

        @kb.add("up", filter=menu_open)
        def _up(event):
            event.current_buffer.complete_previous()

        @kb.add("c-c")
        def _ctrl_c(event):
            b = event.current_buffer
            if b.text:
                b.reset()
                return
            now = self.clock()
            if self.last_ctrl_c is not None and now - self.last_ctrl_c < DOUBLE_CTRL_C:
                event.app.exit(exception=KeyboardInterrupt, style="class:aborting")
                return
            self.last_ctrl_c = now
            self._hint(event)

        return kb

    # -- public ----------------------------------------------------------------------------------------------------
    def invalidate(self):
        """Redraw the prompt and its status line now (thread-safe; used when a background result arrives)."""
        try:
            self._tb = (0.0, None, None)
            self.session.app.invalidate()
        except Exception:
            pass

    def print_above(self, show):
        """Call `show` (which prints) from any thread, above the input line if one is open."""
        app = self.session.app
        loop = app.loop
        if app.is_running and loop is not None:
            from prompt_toolkit.application import run_in_terminal
            try:
                loop.call_soon_threadsafe(lambda: app.is_running and run_in_terminal(show))
                return
            except RuntimeError:        # the input line closed meanwhile
                pass
        show()

    def ask(self):
        """One line of input (newlines kept). Raises EOFError (Ctrl+D) or KeyboardInterrupt (second Ctrl+C)."""
        self.last_ctrl_c = None
        self._tb = (0.0, None, None)
        return self.session.prompt()


def create(agent, builtins, cfg=None, console=None, **kw):
    """An InputLine for the main prompt, or None to use the plain prompt (not a terminal, PYCODE_PLAIN_INPUT, no prompt_toolkit,
    or it failed to start). Prints at most one dim line when it falls back for a real problem."""
    if not terminal_ok() and not kw.get("input"):
        return None
    try:
        return InputLine(agent, builtins, cfg, **kw)
    except Exception as e:               # ImportError, NoConsoleScreenBufferError, ...
        _fallback_note(console, e)
        return None


def _fallback_note(console, err):
    try:
        c = console or ui.console
        c.print(f"Input line unavailable ({type(err).__name__}); using the plain prompt.", style="dim", markup=False, highlight=False)
    except Exception:
        pass
