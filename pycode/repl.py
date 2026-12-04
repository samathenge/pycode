"""The interactive prompt and its slash commands."""
import argparse

try:
    import readline  # noqa: F401  (input history on Unix)
except ImportError:
    pass

from rich.panel import Panel

from . import __version__, config, ui
from .diagnostics import describe_error, run_checks
from .providers import PROVIDERS, make_client, prompt_custom, resolve, save_provider
from .ui import escape

HELP = """[bold]Commands[/]
  /help                  show this help
  /mode ask|edits|auto|plan   permission mode (ask = confirm edits+shell, edits = auto-accept edits,
                         auto = no prompts, plan = read-only: the model investigates and proposes a plan)
  /plan                  shortcut for /mode plan
  /undo                  roll back the file changes of your last prompt (write_file/edit_file only)
  /checkpoints           list the prompts that changed files (newest last)
  /permissions           show allow/deny rules; /permissions rm <rule> removes one
  /allow <rule> [project|user]   always allow, e.g. /allow bash(git status*)  or  /allow edit_file
  /deny <rule> [project|user]    always block, e.g. /deny bash(git push*)
  /context               show how full the conversation is
  /window <tokens>       set the model's context size (default 100000; 16000 for local models)
  /compact \\[focus]       summarize older conversation to free context
  /jobs                  list background jobs; /kill <id> stops one
  /models \\[filter]       list the models your provider offers
  /model <name>          switch model (this session only)
  /provider <name>       switch provider (this session only)
  /custom                enter your own base URL, model name and API key
  /save                  make the current provider and model your default
  /test                  check what your provider supports (plain, streaming, tool calling, usage)
  /debug                 toggle printing of every HTTP request and response (secrets redacted)
  /clear                 reset the conversation
  /exit                  quit
[dim]Ctrl-C interrupts the current turn. Put project notes in PYCODE.md. Rules: bash(<pattern>), edit_file(<path pattern>), or just a tool name.[/]"""


def switch_provider(agent, provider, url, key, model):
    agent.provider, agent.base_url, agent.api_key, agent.model = provider, url, key, model
    agent.client = make_client(key, url, agent.debug)


def banner(agent):
    ws = agent.ws
    ui.console.print(Panel(
        f"[bold]pycode[/] v{__version__}\nprovider [cyan]{escape(agent.provider)}[/]  model [cyan]{escape(agent.model)}[/]  "
        f"mode [cyan]{agent.mode}[/]  shell [cyan]{escape(ws.shell.spec.label)}[/]\n"
        f"dir {escape(str(ws.root))}\n[dim]/help for commands[/]", border_style="cyan"))


def _scope_split(rest):
    parts = rest.rsplit(None, 1)
    if len(parts) == 2 and parts[1] in ("project", "user", "session"):
        return parts[0], parts[1]
    return rest, "session"


def handle_command(agent, line):
    """Run one slash command. Returns 'exit' to quit, otherwise None."""
    c = ui.console
    ws = agent.ws
    cmd, _, rest = line[1:].partition(" ")
    rest = rest.strip()
    if cmd in ("exit", "quit"):
        return "exit"
    elif cmd == "help":
        c.print(HELP)
    elif cmd == "clear":
        agent.reset()
        c.print("Conversation cleared.")
    elif cmd == "mode" and rest in ("ask", "edits", "auto", "plan"):
        agent.mode = rest
        c.print(f"Mode: {rest}" + ("  (read-only; the model will propose a plan)" if rest == "plan" else ""))
    elif cmd == "plan":
        agent.mode = "plan"
        c.print("Mode: plan (read-only; the model will propose a plan)")
    elif cmd == "model" and rest:
        agent.model = rest
        c.print(f"Model: {escape(rest)}")
    elif cmd == "models":
        try:
            ids = sorted(m.id for m in agent.client.models.list())
        except Exception as e:
            c.print(f"[red]Could not list models: {type(e).__name__}: {escape(str(e))}[/]")
            return
        if rest:
            ids = [i for i in ids if rest.lower() in i.lower()]
        shown = ids[:100]
        c.print("\n".join(shown) or "No models found.", markup=False, highlight=False)
        if len(ids) > len(shown):
            c.print(f"[dim]... {len(ids) - len(shown)} more. Narrow it with /models <text>[/]")
        c.print("[dim]Switch with /model <name>[/]")
    elif cmd == "test":
        run_checks(agent)
    elif cmd == "debug":
        agent.debug = not agent.debug
        agent.client = make_client(agent.api_key, agent.base_url, agent.debug)
        c.print(f"HTTP debug output: {'on' if agent.debug else 'off'}")
    elif cmd == "save":
        fields = {"model": agent.model}
        if agent.provider not in PROVIDERS:  # custom: keep the connection details too
            fields.update(base_url=agent.base_url, api_key=agent.api_key or "none")
        save_provider(agent.provider, make_default=True, **fields)
        c.print(f"Saved. Next time pycode starts with {escape(agent.provider)} / {escape(agent.model)}.")
    elif cmd == "custom":
        try:
            url, key, model = prompt_custom()
        except SystemExit as e:
            c.print(escape(str(e)))
            return
        switch_provider(agent, "custom", url, key, model)
        c.print(f"Provider: custom, model: {escape(model)}")
    elif cmd == "provider" and rest:
        ns = argparse.Namespace(base_url=None, api_key=None, model=None)
        try:
            url, key, model = resolve(rest, config.load_config(), ns)
        except SystemExit as e:
            c.print(f"[red]{escape(str(e))}[/]")
            return
        switch_provider(agent, rest, url, key, model)
        c.print(f"Provider: {escape(rest)}, model: {escape(model)}")
    elif cmd == "compact":
        c.print(escape(agent.compact(focus=rest or None)))
    elif cmd == "context":
        i = agent.context_info()
        src = "measured from the provider" if i["measured"] else "estimated"
        c.print(f"{i['messages']} messages, about {i['tokens']:,} of {i['window']:,} tokens ({i['percent']}%), {src}. "
                f"Auto-compacts at 80%.\nSession totals: {i['total_in']:,} tokens in, {i['total_out']:,} out "
                f"(only counted if the provider reports usage).", markup=False, highlight=False)
    elif cmd == "window":
        if rest.isdigit() and int(rest) >= 1000:
            agent.window = int(rest)
            c.print(f"Context window: {agent.window:,} tokens", highlight=False)
        else:
            c.print(f"Context window is {agent.window:,} tokens. Change it with /window <tokens>.", highlight=False)
    elif cmd == "undo":
        msgs, changed = ws.checkpoints.undo_last()
        if not msgs:
            c.print("Nothing to undo (no file changes recorded this session).")
            return
        for m in msgs:
            c.print(escape(m))
        for p in changed:
            ws.forget(p)
        agent.notes.append("The user undid your last file changes with /undo, so files may differ from what you remember; re-read before editing.")
    elif cmd == "checkpoints":
        rows = ws.checkpoints.describe()
        if not rows:
            c.print("No checkpoints yet. They are created when a prompt changes files.")
        for n, label, files in rows:
            c.print(f"{n}. {label}\n     " + ", ".join(files), markup=False, highlight=False)
        if rows:
            c.print("[dim]/undo rolls back the newest one.[/]")
    elif cmd == "permissions":
        if rest.startswith("rm "):
            rule = rest[3:].strip()
            c.print("Removed." if agent.perms.remove(rule) else "No such rule.")
            return
        rules = agent.perms.rules()
        if not rules:
            c.print("No rules yet. Add one with /allow bash(git status*) or /deny bash(git push*).")
        for kind, rule, scope in rules:
            c.print(f"{kind:<6} {rule}   ({scope})", markup=False, highlight=False)
    elif cmd in ("allow", "deny") and rest:
        rule, scope = _scope_split(rest)
        err = agent.perms.add(cmd, rule, scope)
        c.print(f"[red]{escape(err)}[/]" if err else f"Added {cmd} rule ({scope}): {escape(rule)}")
    elif cmd == "jobs":
        jobs = ws.shell.list_jobs()
        if not jobs:
            c.print("No background jobs.")
        for jid, status, command in jobs:
            c.print(f"{jid}  {status}  {command}", markup=False, highlight=False)
    elif cmd == "kill" and rest:
        try:
            c.print(escape(f"{rest}: {ws.shell.kill(rest)}"))
        except Exception as e:
            c.print(f"[red]{escape(str(e))}[/]")
    else:
        c.print("Unknown or incomplete command. /help")


def repl(agent):
    c = ui.console
    banner(agent)
    while True:
        try:
            prompt = "[bold green]> [/]" if agent.mode != "plan" else "[bold cyan]plan> [/]"
            line = c.input("\n" + prompt).strip()
        except (EOFError, KeyboardInterrupt):
            c.print()
            return
        if not line:
            continue
        if line.startswith("/"):
            if handle_command(agent, line) == "exit":
                return
            continue
        try:
            agent.run_turn(line)
        except Exception as e:  # API errors, network errors, etc.
            c.print(f"[red]Error: {escape(describe_error(e))}[/]")
            if "400" in str(e)[:20]:
                c.print("[dim]Tip: a 400 means the provider rejected the request, often tool calling or streaming. /test shows which.[/]")
            if "404" in str(e):
                c.print("[dim]Tip: the model name may be wrong or retired. /models lists what your provider offers; then /model <name>.[/]")
            if agent.messages and agent.messages[-1]["role"] == "user":
                agent.messages.pop()  # keep history valid so the user can retry
