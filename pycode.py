#!/usr/bin/env python3
"""pycode - a Claude Code-style terminal coding agent for any OpenAI-compatible
API (OpenAI, Groq, Gemini, OpenRouter, DeepSeek, Mistral, Together...) or local
model (Ollama, LM Studio, llama.cpp server, vLLM).

Usage:
    python pycode.py                       # interactive
    python pycode.py -p "fix the failing test"   # one-shot
    python pycode.py --provider ollama --model qwen2.5-coder:7b
"""
import argparse
import difflib
import fnmatch
import getpass
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

try:
    import readline  # noqa: F401  (input history on Unix)
except ImportError:
    pass

from openai import OpenAI
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.syntax import Syntax

VERSION = "0.1.0"
CONFIG_PATH = Path.home() / ".pycode" / "config.json"
MAX_STEPS = 40            # max model calls per user message
MAX_TOOL_OUTPUT = 20_000  # chars returned to the model per tool call

# name: (base_url, api-key env var, default model). Models change often, so
# override with --model or in the config file.
PROVIDERS = {
    "openai":     ("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4.1"),
    "groq":       ("https://api.groq.com/openai/v1", "GROQ_API_KEY", "llama-3.3-70b-versatile"),
    "gemini":     ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY", "gemini-2.5-pro"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "openai/gpt-4.1"),
    "deepseek":   ("https://api.deepseek.com", "DEEPSEEK_API_KEY", "deepseek-chat"),
    "mistral":    ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", "mistral-large-latest"),
    "together":   ("https://api.together.xyz/v1", "TOGETHER_API_KEY", "Qwen/Qwen2.5-Coder-32B-Instruct"),
    "ollama":     ("http://localhost:11434/v1", None, "qwen2.5-coder:7b"),
    "lmstudio":   ("http://localhost:1234/v1", None, "local-model"),
}

console = Console()
ROOT = Path.cwd().resolve()
ALLOW_OUTSIDE = False


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------
class ToolError(Exception):
    pass


def safe_path(p: str) -> Path:
    full = Path(p) if os.path.isabs(p) else ROOT / p
    full = full.resolve()
    if not ALLOW_OUTSIDE and full != ROOT and ROOT not in full.parents:
        raise ToolError(f"Path is outside the project directory: {p}")
    return full


def clip(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + f"\n... [{len(text) - limit} chars truncated] ...\n" + text[-half:]


def t_read_file(path, offset=1, limit=2000):
    p = safe_path(path)
    if not p.is_file():
        raise ToolError(f"Not a file: {path}")
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        raise ToolError("File is not valid UTF-8 text (binary?)")
    offset = max(1, int(offset))
    chunk = lines[offset - 1: offset - 1 + int(limit)]
    out = "\n".join(f"{i:>6}\t{l}" for i, l in enumerate(chunk, start=offset))
    if offset - 1 + len(chunk) < len(lines):
        out += f"\n[... {len(lines) - (offset - 1 + len(chunk))} more lines; use offset/limit]"
    return out or "[empty file]"


def _compute_write(path, content):
    p = safe_path(path)
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    return p, old, content


def _compute_edit(path, old_string, new_string, replace_all=False):
    p = safe_path(path)
    if not p.is_file():
        if old_string == "":
            return p, "", new_string
        raise ToolError(f"File not found: {path}")
    old = p.read_text(encoding="utf-8")
    if old_string == "":
        raise ToolError("old_string is empty; use write_file to replace a whole file")
    count = old.count(old_string)
    if count == 0:
        raise ToolError("old_string not found. It must match exactly, including whitespace. Re-read the file.")
    if count > 1 and not replace_all:
        raise ToolError(f"old_string matches {count} places. Add more context to make it unique, or set replace_all.")
    new = old.replace(old_string, new_string) if replace_all else old.replace(old_string, new_string, 1)
    return p, old, new


def _apply(p: Path, new: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(new, encoding="utf-8")


def t_write_file(path, content):
    p, old, new = _compute_write(path, content)
    _apply(p, new)
    return f"Wrote {len(new.splitlines())} lines to {path}"


def t_edit_file(path, old_string, new_string, replace_all=False):
    p, old, new = _compute_edit(path, old_string, new_string, replace_all)
    _apply(p, new)
    return f"Edited {path}"


def t_list_dir(path="."):
    p = safe_path(path)
    if not p.is_dir():
        raise ToolError(f"Not a directory: {path}")
    items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    return "\n".join(f"{i.name}/" if i.is_dir() else i.name for i in items[:500]) or "[empty]"


SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".idea", "dist", "build"}


def _walk(base: Path):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            yield Path(dirpath) / f


def t_glob(pattern):
    matches = []
    for f in _walk(ROOT):
        rel = f.relative_to(ROOT).as_posix()
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(f.name, pattern):
            matches.append(rel)
    return "\n".join(sorted(matches)[:500]) or "No matches"


def t_grep(pattern, path=".", glob=None):
    try:
        rx = re.compile(pattern)
    except re.error as e:
        raise ToolError(f"Bad regex: {e}")
    base = safe_path(path)
    files = [base] if base.is_file() else _walk(base)
    out = []
    for f in files:
        if glob and not fnmatch.fnmatch(f.name, glob):
            continue
        try:
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if rx.search(line):
                    out.append(f"{f.relative_to(ROOT).as_posix()}:{n}: {line.strip()[:200]}")
                    if len(out) >= 300:
                        return "\n".join(out) + "\n[truncated at 300 matches]"
        except (UnicodeDecodeError, OSError):
            continue
    return "\n".join(out) or "No matches"


def t_bash(command, timeout=120):
    try:
        r = subprocess.run(command, shell=True, cwd=ROOT, capture_output=True, text=True,
                           errors="replace", timeout=min(int(timeout), 600))
    except subprocess.TimeoutExpired:
        raise ToolError(f"Command timed out after {timeout}s")
    out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
    return f"exit code {r.returncode}\n{out}".strip()


def _fn(name, desc, props, required):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": required}}}


S = {"type": "string"}
TOOLS = {
    "read_file": (t_read_file, _fn("read_file", "Read a text file with line numbers.",
                  {"path": S, "offset": {"type": "integer", "description": "1-based start line"},
                   "limit": {"type": "integer", "description": "max lines (default 2000)"}}, ["path"])),
    "write_file": (t_write_file, _fn("write_file", "Create or fully overwrite a file.",
                   {"path": S, "content": S}, ["path", "content"])),
    "edit_file": (t_edit_file, _fn("edit_file", "Replace an exact string in a file. old_string must be unique unless replace_all is true. Read the file first.",
                  {"path": S, "old_string": S, "new_string": S, "replace_all": {"type": "boolean"}},
                  ["path", "old_string", "new_string"])),
    "list_dir": (t_list_dir, _fn("list_dir", "List files in a directory.", {"path": S}, [])),
    "glob": (t_glob, _fn("glob", "Find files by glob pattern, e.g. '**/*.py' or '*.md'.", {"pattern": S}, ["pattern"])),
    "grep": (t_grep, _fn("grep", "Regex search file contents.",
             {"pattern": S, "path": S, "glob": {"type": "string", "description": "filename filter, e.g. *.py"}}, ["pattern"])),
    "bash": (t_bash, _fn("bash", "Run a shell command in the project directory.",
             {"command": S, "timeout": {"type": "integer", "description": "seconds, default 120"}}, ["command"])),
}
TOOL_SCHEMAS = [v[1] for v in TOOLS.values()]
NEEDS_APPROVAL = {"write_file", "edit_file", "bash"}


def preview(name, args):
    """Show the user what a risky tool call is about to do."""
    if name == "bash":
        console.print(Panel(Syntax(args.get("command", ""), "bash", word_wrap=True), title="bash", border_style="yellow"))
        return
    try:
        if name == "write_file":
            p, old, new = _compute_write(args["path"], args["content"])
        else:
            p, old, new = _compute_edit(args["path"], args["old_string"], args["new_string"], args.get("replace_all", False))
    except (ToolError, KeyError):
        return  # the real call will report the error to the model
    diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        f"a/{args['path']}", f"b/{args['path']}", n=2))
    console.print(Panel(Syntax(diff or "(no changes)", "diff", word_wrap=True), title=name, border_style="yellow"))


# --------------------------------------------------------------------------
# Agent
# --------------------------------------------------------------------------
def build_system_prompt():
    prompt = f"""You are pycode, an interactive command-line coding agent. You help the user with software engineering tasks by reading, searching, editing and running code in their project using the provided tools.

Environment:
- Working directory: {ROOT}
- Platform: {platform.system()} ({platform.release()})

Guidelines:
- Be concise and direct. Do the task; don't narrate every step.
- Always read a file before editing it. Prefer edit_file over rewriting whole files.
- Use grep/glob/list_dir to explore before assuming where things are.
- After making changes, verify them when practical (run tests, run the script, lint).
- Never invent file contents or command output. If a tool fails, read the error and adjust.
- If the user denies a tool call, do not retry it; ask what they'd prefer.
- Paths are relative to the working directory.
"""
    for name in ("PYCODE.md", "AGENTS.md", "CLAUDE.md"):
        f = ROOT / name
        if f.is_file():
            prompt += f"\nProject instructions from {name}:\n{f.read_text(encoding='utf-8', errors='replace')[:8000]}\n"
            break
    return prompt


class Agent:
    def __init__(self, provider, model, base_url, api_key, mode="ask", context_chars=400_000, debug=False):
        self.provider, self.model, self.base_url, self.api_key = provider, model, base_url, api_key
        self.mode = mode
        self.context_chars = context_chars
        self.debug = debug
        self.always = set()
        self.client = make_client(api_key, base_url, debug)
        self.messages = [{"role": "system", "content": build_system_prompt()}]

    # -- model call ---------------------------------------------------------
    def chat_once(self):
        """One streamed model call. Returns (text, tool_calls)."""
        stream = self.client.chat.completions.create(
            model=self.model, messages=self.messages, tools=TOOL_SCHEMAS, stream=True)
        text, calls = "", {}
        for chunk in stream:
            if not chunk.choices:
                continue
            d = chunk.choices[0].delta
            if d.content:
                text += d.content
                console.print(d.content, end="", markup=False, highlight=False)
            for tc in d.tool_calls or []:
                idx = tc.index if tc.index is not None else len(calls)
                c = calls.setdefault(idx, {"id": "", "name": "", "args": ""})
                if tc.id:
                    c["id"] = tc.id
                if tc.function:
                    if tc.function.name and not c["name"]:
                        c["name"] = tc.function.name
                    if tc.function.arguments:
                        c["args"] += tc.function.arguments
        if text:
            console.print()
        out = []
        for i, c in sorted(calls.items()):
            out.append({"id": c["id"] or f"call_{len(self.messages)}_{i}", "name": c["name"], "args": c["args"] or "{}"})
        return text, out

    # -- tools --------------------------------------------------------------
    def approve(self, name, args):
        if self.mode == "auto" or name not in NEEDS_APPROVAL or name in self.always:
            return True, ""
        if self.mode == "edits" and name in ("write_file", "edit_file"):
            return True, ""
        preview(name, args)
        ans = console.input(r"[bold yellow]Allow? \[y]es / \[n]o / \[a]lways this tool (or type feedback): [/]").strip()
        low = ans.lower()
        if low in ("y", "yes", ""):
            return True, ""
        if low in ("a", "always"):
            self.always.add(name)
            return True, ""
        if low in ("n", "no"):
            return False, "The user denied this action."
        return False, f"The user denied this action and said: {ans}"

    def exec_tool(self, call):
        name = call["name"]
        if name not in TOOLS:
            return f"Error: unknown tool '{name}'. Available: {', '.join(TOOLS)}"
        try:
            args = json.loads(call["args"])
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            return "Error: tool arguments were not valid JSON. Retry with a valid JSON object."
        summary = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in args.items() if k != "content")
        console.print(f"[bold cyan]> {name}[/] [dim]{escape(summary)}[/]")
        ok, reason = self.approve(name, args)
        if not ok:
            return reason
        try:
            result = TOOLS[name][0](**args)
        except ToolError as e:
            result = f"Error: {e}"
        except TypeError as e:
            result = f"Error: bad arguments for {name}: {e}"
        except Exception as e:  # keep the loop alive on any tool failure
            result = f"Error: {type(e).__name__}: {e}"
        if name == "bash":
            console.print(f"[dim]{escape(clip(result, 1500))}[/]", highlight=False)
        return clip(result)

    # -- context management ---------------------------------------------------
    def compact_if_needed(self):
        def size():
            return sum(len(str(m.get("content") or "")) for m in self.messages)
        if size() <= self.context_chars:
            return
        # Shrink old tool results first (oldest to newest), keep the last 6 messages intact.
        for m in self.messages[1:-6]:
            if m["role"] == "tool" and len(m["content"]) > 300:
                m["content"] = "[old tool output removed to save context]"
            if size() <= self.context_chars * 0.8:
                return
        # Still too big: drop oldest non-system messages, keeping tool-call pairs consistent.
        while size() > self.context_chars and len(self.messages) > 8:
            del self.messages[1]
            while len(self.messages) > 1 and self.messages[1]["role"] == "tool":
                del self.messages[1]

    def _repair(self):
        """After an interrupt, make sure every tool call has a response."""
        for i in range(len(self.messages) - 1, 0, -1):
            m = self.messages[i]
            if m["role"] == "assistant" and m.get("tool_calls"):
                answered = {x.get("tool_call_id") for x in self.messages[i + 1:] if x["role"] == "tool"}
                for tc in m["tool_calls"]:
                    if tc["id"] not in answered:
                        self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": "Interrupted by user."})
                return

    # -- main loop ------------------------------------------------------------
    def run_turn(self, user_text):
        self.messages.append({"role": "user", "content": user_text})
        try:
            for _ in range(MAX_STEPS):
                self.compact_if_needed()
                text, calls = self.chat_once()
                msg = {"role": "assistant", "content": text or ""}
                if calls:
                    msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                          "function": {"name": c["name"], "arguments": c["args"]}} for c in calls]
                self.messages.append(msg)
                if not calls:
                    return
                for c in calls:
                    self.messages.append({"role": "tool", "tool_call_id": c["id"], "content": self.exec_tool(c)})
            console.print(f"[yellow]Stopped after {MAX_STEPS} steps. Send another message to continue.[/]")
        except KeyboardInterrupt:
            self._repair()
            console.print("\n[yellow]Interrupted.[/]")


# --------------------------------------------------------------------------
# Config + CLI
# --------------------------------------------------------------------------
def load_config():
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def clean_key(key):
    """Remove whitespace, terminal paste markers and control characters from a pasted key."""
    if not key:
        return key
    key = re.sub(r"\x1b\[[0-9;]*[~A-Za-z]", "", key)
    return "".join(ch for ch in key if ch.isprintable() and not ch.isspace())


def make_client(api_key, base_url, debug=False):
    """OpenAI client; with debug=True, print each request and response (secrets redacted)."""
    kwargs = {}
    if debug:
        try:
            from openai import DefaultHttpxClient

            def on_request(req):
                lines = [f">> {req.method} {req.url}"]
                for k, v in req.headers.items():
                    lines.append(f"   {k}: " + ("<redacted>" if k.lower() in ("authorization", "x-api-key", "api-key") else v))
                console.print("\n".join(lines), markup=False, highlight=False, style="dim")

            def on_response(resp):
                lines = [f"<< {resp.status_code} {resp.reason_phrase}"]
                lines += [f"   {k}: {v}" for k, v in resp.headers.items()]
                console.print("\n".join(lines), markup=False, highlight=False, style="dim")

            kwargs["http_client"] = DefaultHttpxClient(event_hooks={"request": [on_request], "response": [on_response]})
        except Exception as e:
            console.print(f"[yellow]Debug logging unavailable: {escape(str(e))}[/]")
    return OpenAI(api_key=api_key or "not-needed", base_url=base_url, **kwargs)


def is_local_url(url):
    return (urlparse(url).hostname or "") in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


def save_key(provider, key):
    save_provider(provider, api_key=key)


def save_provider(provider, make_default=False, **fields):
    """Store provider settings in the config file, readable only by the current user."""
    cfg = load_config()
    cfg.setdefault("providers", {}).setdefault(provider, {}).update(fields)
    if make_default:
        cfg["provider"] = provider
    else:
        cfg.setdefault("provider", provider)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass  # e.g. Windows


def prompt_for_key(provider):
    """Ask for an API key with hidden input. Returns None if there's no terminal."""
    if not sys.stdin.isatty():
        return None
    try:
        key = clean_key(getpass.getpass(f"Enter your {provider} API key (input is hidden): "))
        if not key:
            return None
        save = console.input(rf"Save it to {escape(str(CONFIG_PATH))} for next time? (stored as plain text) \[y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelled.")
    if save in ("y", "yes"):
        save_key(provider, key)
        console.print(f"[dim]Saved to {CONFIG_PATH}[/]")
    return key


def prompt_custom(model=None, key=None):
    """Ask for the base URL, model name and API key of any OpenAI-compatible provider."""
    if not sys.stdin.isatty():
        sys.exit("Custom provider setup needs a terminal. Pass --base-url, --model and --api-key instead.")
    try:
        console.print("[bold]Custom provider[/] [dim](any OpenAI-compatible API)[/]")
        while True:
            url = console.input("Base URL (e.g. https://api.example.com/v1): ").strip().strip("'\"").rstrip("/")
            if url.startswith(("http://", "https://")):
                break
            console.print("[red]The URL must start with http:// or https://[/]")
        if url.endswith("/chat/completions"):  # people often paste the full endpoint
            url = url[: -len("/chat/completions")]
        while not model:
            model = console.input("Model name (exactly as the provider names it): ").strip()
        if not key:
            key = clean_key(getpass.getpass("API key (input is hidden; leave blank only for servers that need none): "))
            if not key and not is_local_url(url):
                console.print("[yellow]Hosted providers almost always need a key. Paste it now, or press Enter again to continue without one.[/]")
                key = clean_key(getpass.getpass("API key (hidden): "))
            key = key or "none"
        save = console.input(rf"Save these settings as your default in {escape(str(CONFIG_PATH))}? (key is stored as plain text) \[y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelled.")
    if save in ("y", "yes"):
        save_provider("custom", make_default=True, base_url=url, model=model, api_key=key)
        console.print("[dim]Saved. pycode will start with this provider from now on.[/]")
    return url, key, model


def pick_provider():
    names = list(PROVIDERS) + ["custom"]
    console.print("[bold]Choose a provider:[/]")
    for i, n in enumerate(names, 1):
        note = "  [dim](enter your own base URL, model and key)[/]" if n == "custom" else ""
        console.print(f"  {i}. {n}{note}")
    while True:
        try:
            ans = console.input("Number or name: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            sys.exit("\nCancelled.")
        if ans.isdigit() and 1 <= int(ans) <= len(names):
            return names[int(ans) - 1]
        if ans in names:
            return ans
        console.print("[red]Not a valid choice.[/]")


def resolve(provider, cfg, args, ask_key=False):
    """Work out (base_url, api_key, model). CLI > env > config > prompt/defaults.
    ask_key=True skips env/config and always prompts for the key."""
    pcfg = cfg.get("providers", {}).get(provider, {})
    default_url, env_var, default_model = PROVIDERS.get(provider, (None, None, None))
    base_url = args.base_url or pcfg.get("base_url") or default_url
    if not base_url:
        if provider == "custom":
            sys.exit("No custom provider saved yet. Use /custom, or start with: pycode --choose")
        sys.exit(f"Unknown provider '{provider}'. Use one of {', '.join(PROVIDERS)}, 'custom', or set base_url in {CONFIG_PATH}.")
    needs_key = provider not in ("ollama", "lmstudio") and not is_local_url(base_url)
    key = args.api_key
    if not key and not ask_key:
        key = (os.environ.get(env_var) if env_var else None) or pcfg.get("api_key")
    if not key and needs_key:
        key = prompt_for_key(provider)
        if not key and provider == "custom":
            key = "none"  # some self-hosted servers need no key
        if not key:
            hint = f"set {env_var}" if env_var else f"add providers.{provider}.api_key to {CONFIG_PATH}"
            sys.exit(f"No API key for '{provider}'. {hint}, or pass --api-key.")
    model = args.model or pcfg.get("model") or default_model
    if not model:
        sys.exit(f"No model set for '{provider}'. Pass --model or set providers.{provider}.model in {CONFIG_PATH}.")
    return base_url, clean_key(key), model


HELP ="""[bold]Commands[/]
  /help                show this help
  /mode ask|edits|auto permission mode (ask = confirm edits+shell, edits = auto-accept edits, auto = no prompts)
  /models \\[filter]     list the models your provider offers
  /model <name>        switch model (this session only)
  /provider <name>     switch provider (this session only)
  /custom              enter your own base URL, model name and API key
  /save                make the current provider and model your default
  /test                check what your provider supports (plain, streaming, tool calling)
  /debug               toggle printing of every HTTP request and response (secrets redacted)
  /compact            drop old tool output to free context
  /clear               reset the conversation
  /exit                quit
[dim]Ctrl-C interrupts the current turn. Put project notes in PYCODE.md.[/]"""


def describe_error(e):
    """Error text plus whatever the server actually said."""
    msg = f"{type(e).__name__}: {e}"
    resp = getattr(e, "response", None)
    if resp is not None:
        body = None
        try:
            body = (resp.text or "").strip()
        except Exception:
            pass
        if body and body not in msg:
            msg += f"\nServer response: {body[:800]}"
        elif body == "":
            msg += "\nServer response: (empty body)"
    return msg


def run_checks(agent):
    """Try the request shapes the agent relies on, so you can see what a provider supports."""
    checks = [
        ("plain request", dict(stream=False)),
        ("streaming", dict(stream=True)),
        ("tool calling", dict(stream=False, tools=TOOL_SCHEMAS)),
        ("streaming + tools", dict(stream=True, tools=TOOL_SCHEMAS)),
    ]
    k = agent.api_key
    shown = "NONE (no key is being sent)" if not k or k == "none" else f"set, {len(k)} characters, ends in ...{k[-4:]}"
    console.print(f"Testing {agent.base_url}  model {agent.model}  key: {shown}", markup=False, highlight=False)
    results = {}
    for name, kw in checks:
        try:
            r = agent.client.chat.completions.create(
                model=agent.model, messages=[{"role": "user", "content": "Say OK."}], **kw)
            if kw["stream"]:
                for _ in r:
                    pass
            results[name] = None
            console.print(f"{name:<20}ok", markup=False, highlight=False)
        except Exception as e:
            results[name] = describe_error(e)
            console.print(f"{name:<20}FAILED\n    " + results[name].replace("\n", "\n    "), markup=False, highlight=False)
    if results["plain request"]:
        console.print("[yellow]Even a plain request fails: check the base URL, model name and API key (/models, /custom).[/]")
    elif results["streaming + tools"]:
        if results["tool calling"]:
            console.print("[yellow]This model/provider rejects tool calling, which pycode needs. Try a different model (/models).[/]")
        elif results["streaming"]:
            console.print("[yellow]This provider rejects streaming. Tell me and I'll add a non-streaming mode.[/]")
        else:
            console.print("[yellow]Tools and streaming work separately but not together.[/]")
    else:
        console.print("[green]Everything pycode needs is supported.[/]")


def switch_provider(agent, provider, url, key, model):
    agent.provider, agent.base_url, agent.api_key, agent.model = provider, url, key, model
    agent.client = make_client(key, url, agent.debug)


def repl(agent, cfg, args):
    console.print(Panel(f"[bold]pycode[/] v{VERSION}\nprovider [cyan]{agent.provider}[/]  model [cyan]{agent.model}[/]  mode [cyan]{agent.mode}[/]\n"
                        f"dir {escape(str(ROOT))}\n[dim]/help for commands[/]", border_style="cyan"))
    while True:
        try:
            line = console.input("\n[bold green]> [/]").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            return
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, rest = line[1:].partition(" ")
            rest = rest.strip()
            if cmd in ("exit", "quit"):
                return
            elif cmd == "help":
                console.print(HELP)
            elif cmd == "clear":
                agent.messages = agent.messages[:1]
                console.print("Conversation cleared.")
            elif cmd == "mode" and rest in ("ask", "edits", "auto"):
                agent.mode = rest
                console.print(f"Mode: {rest}")
            elif cmd == "model" and rest:
                agent.model = rest
                console.print(f"Model: {rest}")
            elif cmd == "models":
                try:
                    ids = sorted(m.id for m in agent.client.models.list())
                except Exception as e:
                    console.print(f"[red]Could not list models: {type(e).__name__}: {escape(str(e))}[/]")
                    continue
                if rest:
                    ids = [i for i in ids if rest.lower() in i.lower()]
                shown = ids[:100]
                console.print("\n".join(shown) or "No models found.", markup=False, highlight=False)
                if len(ids) > len(shown):
                    console.print(f"[dim]... {len(ids) - len(shown)} more. Narrow it with /models <text>[/]")
                console.print("[dim]Switch with /model <name>[/]")
            elif cmd == "test":
                run_checks(agent)
            elif cmd == "debug":
                agent.debug = not agent.debug
                agent.client = make_client(agent.api_key, agent.base_url, agent.debug)
                console.print(f"HTTP debug output: {'on' if agent.debug else 'off'}")
            elif cmd == "save":
                fields = {"model": agent.model}
                if agent.provider not in PROVIDERS:  # custom: keep the connection details too
                    fields.update(base_url=agent.base_url, api_key=agent.api_key or "none")
                save_provider(agent.provider, make_default=True, **fields)
                console.print(f"Saved. Next time pycode starts with {escape(agent.provider)} / {escape(agent.model)}.")
            elif cmd == "custom":
                try:
                    url, key, model = prompt_custom()
                except SystemExit as e:
                    console.print(escape(str(e)))
                    continue
                switch_provider(agent, "custom", url, key, model)
                console.print(f"Provider: custom, model: {escape(model)}")
            elif cmd == "provider" and rest:
                ns = argparse.Namespace(base_url=None, api_key=None, model=None)
                try:
                    url, key, model = resolve(rest, load_config(), ns)
                except SystemExit as e:
                    console.print(f"[red]{escape(str(e))}[/]")
                    continue
                switch_provider(agent, rest, url, key, model)
                console.print(f"Provider: {escape(rest)}, model: {escape(model)}")
            elif cmd == "compact":
                agent.context_chars, saved = 0, agent.context_chars
                agent.compact_if_needed()
                agent.context_chars = saved
                console.print("Compacted.")
            else:
                console.print("Unknown or incomplete command. /help")
            continue
        try:
            agent.run_turn(line)
        except Exception as e:  # API errors, network errors, etc.
            console.print(f"[red]Error: {escape(describe_error(e))}[/]")
            if "400" in str(e)[:20]:
                console.print("[dim]Tip: a 400 means the provider rejected the request, often tool calling or streaming. /test shows which.[/]")
            if "404" in str(e):
                console.print("[dim]Tip: the model name may be wrong or retired. /models lists what your provider offers; then /model <name>.[/]")
            if agent.messages and agent.messages[-1]["role"] == "user":
                agent.messages.pop()  # keep history valid so the user can retry


def main():
    try:
        _main()
    except KeyboardInterrupt:
        console.print("\nCancelled.")
        sys.exit(130)


def _main():
    global ROOT, ALLOW_OUTSIDE
    cfg = load_config()
    ap = argparse.ArgumentParser(description="Claude Code-style coding agent for any OpenAI-compatible API or local model")
    ap.add_argument("-p", "--prompt", help="run one prompt non-interactively and exit")
    ap.add_argument("--provider", help=f"one of: {', '.join(PROVIDERS)}, or 'custom' (with --base-url, or entered interactively)")
    ap.add_argument("--debug", action="store_true", help="print every HTTP request and response (secrets redacted)")
    ap.add_argument("--choose", action="store_true", help="show the provider menu even if a default provider is saved")
    ap.add_argument("--model")
    ap.add_argument("--base-url")
    ap.add_argument("--api-key", help="prefer the prompt, env vars or the config file; this shows up in shell history")
    ap.add_argument("--ask-key", action="store_true", help="always prompt for the API key (hidden input), ignoring env vars and config")
    ap.add_argument("--mode", choices=["ask", "edits", "auto"], help="permission mode (default ask)")
    ap.add_argument("--dir", help="project directory (default: current)")
    ap.add_argument("--allow-outside", action="store_true", help="let tools touch files outside the project dir")
    args = ap.parse_args()

    if args.dir:
        os.chdir(args.dir)
    ROOT = Path.cwd().resolve()
    ALLOW_OUTSIDE = args.allow_outside

    provider = args.provider or (None if args.choose else cfg.get("provider"))
    via_menu = False
    if not provider:
        if args.base_url:
            provider = "custom"
        elif sys.stdin.isatty() and not args.prompt:
            provider = pick_provider()
            via_menu = True
            if provider != "custom" and not args.model:
                default_model = PROVIDERS[provider][2]
                try:
                    ans = console.input(f"Model \\[{escape(default_model)}]: ").strip()
                except (EOFError, KeyboardInterrupt):
                    sys.exit("\nCancelled.")
                args.model = ans or None
        else:
            provider = "openai"
    if provider == "custom" and sys.stdin.isatty() and not args.prompt:
        saved = cfg.get("providers", {}).get("custom", {})
        if via_menu or not (args.base_url or saved.get("base_url")):
            args.base_url, args.api_key, args.model = prompt_custom(args.model, args.api_key)
    base_url, key, model = resolve(provider, cfg, args, ask_key=args.ask_key)
    mode = args.mode or cfg.get("mode", "ask")
    agent = Agent(provider, model, base_url, key, mode, int(cfg.get("context_chars", 400_000)), debug=args.debug)

    if args.prompt:
        agent.run_turn(args.prompt)
    else:
        repl(agent, cfg, args)


if __name__ == "__main__":
    main()