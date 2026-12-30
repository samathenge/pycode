"""The interactive prompt and its slash commands."""
import argparse
import sys

try:
    import readline  # noqa: F401  (input history on Unix)
except ImportError:
    pass

from rich.panel import Panel

from . import __version__, commands, config, hooks, inputline, mcp, mcpconfig, memory, permissions, render, sessions, settings, skillinstall, skills, trust, ui, update_check, vision
from . import agents as agents_mod
from . import style
from . import context as ctx_mod
from . import websearch
from . import execution_state as estate
from . import todos as todos_mod
from .diagnostics import describe_error, run_checks
from .providers import PROVIDERS, make_client, prompt_custom, resolve, save_provider
from .ui import escape

HELP = """[bold]Commands[/]

[bold]Getting started[/]
  /help                  show this help
  /mode ask|edits|auto|plan    permission mode (ask = confirm edits+shell, edits = auto-accept edits,
                         auto = no prompts, plan = read-only: the model investigates and proposes a plan)
  /plan                  shortcut for /mode plan
  /clear                 reset the conversation (starts a new saved session)
  /exit                  quit

[bold]Modes and permissions[/]
  /auto \\[off]            hands-off: no prompts and no command output on screen, just short progress lines; /auto off goes back to ask;
                         asks whether to keep auto as the default for every start
  /ask                   back to ask mode (asks before edits and commands); same default question; /ask <rule> adds an always-ask rule
  /permissions           show allow/ask/deny rules and where each came from; /permissions rm <rule> removes one
  /allow <rule> \\[project|local|user]    always allow, e.g. /allow bash(git status*)  or  /allow edit_file
  /deny <rule> \\[project|local|user]     always block, e.g. /deny bash(git push*)
  /ask <rule> \\[project|local|user]      always ask first, even if an allow rule or the mode would let it through
  /trust                 review and trust this project's hooks, allow rules and MCP servers (asks once; /hooks trust does the same)

[bold]Provider and model[/]
  /models \\[filter]       list the models your provider offers
  /model <name>          switch model (this session only)
  /provider <name>       switch provider (this session only)
  /custom                enter your own base URL, model name and API key
  /save                  make the current provider and model your default
  /test                  check what your provider supports (plain, streaming, tool calling, usage)
  /debug                 toggle printing of every HTTP request and response (secrets redacted)
  /vision \\[on|off|auto]  send images and scanned PDF pages to the model (auto, the default, stops if the model refuses them)
  /window <tokens>       set the model's context size and show where it came from (also: --window, providers.<name>.window or context_window in the config)

[bold]Context and history[/]
  /context               show how full the conversation is, plus session token totals (and cost if "pricing" is set)
  /metrics               show per-turn tokens, time and cost for this session (cost needs "pricing" in the config)
  /compact \\[focus]       summarize older conversation to free context
  /log \\[n]              list what the model ran (newest last); /log <number> shows one action in full
  /last                  show the full output of the latest tool call (kept in memory only)
  /undo                  roll back the file changes of your last prompt (write_file/edit_file/notebook_edit only)
  /checkpoints           list the prompts that changed files (kept across restarts, newest last)
  /todos                 show the model's current to-do list
  /jobs                  list background jobs; /kill <id> stops one

[bold]Conversations and files[/]
  /resume                pick an earlier conversation from this folder to continue (same as /chats)
  /chats                 pick a previous conversation to continue (same picker as /resume)
  /sessions              list this folder's saved conversations; /sessions clear moves them to the Trash
  /memory                show which memory files (PYCODE.md) are loaded
  /init                  have the model explore the project and write a PYCODE.md for it

[bold]Skills, agents and search[/]
  /commands              list your custom slash commands (markdown files in .pycode/commands)
  /skills \\[name]        list skills (folders with a SKILL.md) and their state; /skills <name> shows one in full; /<name> \\[args] runs a skill
  /skill install <source>  install a skill from GitHub (owner/repo, owner/repo/path, a github.com URL) or a local folder; asks first
  /skill update <name>   look for a newer version of an installed skill (never automatic); /skill remove <name> moves it to the Trash
  /agents                list the subagents the task tool can use (built-in and your own) and their state
  /search                show the web_search setup; /search backend <name> \\[url]; /search key \\[backend] (hidden input)

[bold]Hooks and MCP[/]
  /hooks                 list configured hooks and whether each is active
  /mcp                   list MCP servers and their state; /mcp restart <name>; /mcp tools \\[name] shows the tools a server offers
                         /mcp add <name> \\[--user|--project|--local] -- <command> \\[args]   add a server (asks before writing); /mcp remove <name>; /mcp logs <name>

[bold]Updating[/]
  /update                check for a newer pycode and show the command to install it (never runs it)

[bold]Output keys[/] (in ~/.pycode/config.json): "markdown" (false = plain replies), "spinner" (false = no thinking indicator),
  "usage_line" (false = no per-turn token line), "pricing" {"input_per_million": n, "output_per_million": n} (your own prices; shows cost),
  "cache_discount" (what a cached input token costs as a fraction of a normal one, e.g. 0.1; used for the cost when your provider reports cached tokens).
  "ui_style" ("rich" or "plain"), "ui_accent" ("#RRGGBB" for the pycode label; try a darker one on light themes).
  Ctrl+C interrupts a turn. pycode -p "..." --output-format json|stream-json prints JSON for scripts.
[dim]Input line: Enter sends; Alt+Enter or Ctrl+J adds a line (or end a line with \\); Up/Down and Ctrl+R browse history; / and @ complete (Tab opens the list);
On Windows Ctrl+V and right-click paste (Ctrl+Shift+V is handled by Windows Terminal itself).
Ctrl+C clears the line (twice on an empty line exits); Ctrl+D on an empty line exits. History is never kept for lines that look like secrets.[/]
[dim]Mention files with @path (or @"a path with spaces") to include them in your message. Start a line with "# " to save a note to your PYCODE.md.
Rules: bash(<pattern>), edit_file(<path pattern>), or just a tool name.[/]"""


def switch_provider(agent, provider, url, key, model):
    agent.provider, agent.base_url, agent.api_key, agent.model = provider, url, key, model
    agent.client = make_client(key, url, agent.debug)
    agent.vision = config.load_config().get("providers", {}).get(provider, {}).get("vision")


def update_command(latest=None, check=None):
    """The text /update prints: both versions, the command to run (chosen by how pycode was installed) and the releases
    page. pycode never runs the command itself."""
    installed = update_check.installed_version()
    known = latest is not None
    if not known:
        latest = (check or update_check.check)(timeout=update_check.MANUAL_TIMEOUT)   # cached for an hour; None = failed
        known = latest is not None
    shown_installed = str(installed) if installed is not None else __version__
    pre = bool(installed is not None and installed.is_prerelease)
    if not known:
        lines = [f"{update_check.failure_line()} You have pycode {shown_installed}."]
    elif installed is not None and latest > installed:
        lines = [f"A newer pycode is available: {latest} (you have {shown_installed})."]
    else:
        newest = f" (the newest release PyPI offers you is {latest})" if latest != installed else ""
        lines = [f"pycode {shown_installed} is up to date{newest}."]
    if "pipx" in (str(sys.prefix) + " " + str(sys.executable)).lower():
        cmd = f'pipx upgrade --pip-args="--pre" {update_check.DIST_NAME}' if pre else f"pipx upgrade {update_check.DIST_NAME}"
    else:
        cmd = f"python -m pip install -U --pre {update_check.DIST_NAME}" if pre else f"python -m pip install -U {update_check.DIST_NAME}"
    lines.append(f"To install it, run: {cmd}")
    lines.append(f"Releases: {update_check.RELEASES_URL}")
    return "\n".join(lines)


def banner(agent):
    ws = agent.ws
    ui.console.print(Panel(
        f"[bold]pycode[/] v{__version__}\nprovider [cyan]{escape(agent.provider)}[/]  model [cyan]{escape(agent.model)}[/]  "
        f"mode [cyan]{agent.mode}[/]  shell [cyan]{escape(ws.shell.spec.label)}[/]  "
        f"window [cyan]{agent.window:,}[/]" + (" [dim](assumed)[/]" if agent.window_source == "assumed" else "") + "\n"
        f"dir {escape(str(ws.root))}\n[dim]/help for commands[/]", border_style="cyan"))


def _scope_split(rest):
    parts = rest.rsplit(None, 1)
    if len(parts) == 2 and parts[1] in ("project", "user", "session", "local"):
        return parts[0], parts[1]
    return rest, "session"


BUILTIN_COMMANDS = frozenset({
    "exit", "quit", "help", "clear", "mode", "plan", "model", "models", "test", "debug", "save", "custom", "provider", "compact",
    "context", "window", "vision", "undo", "checkpoints", "permissions", "allow", "deny", "ask", "todos", "memory", "init", "resume", "chats",
    "sessions", "jobs", "kill", "commands", "hooks", "trust", "agents", "search", "auto", "log", "last", "skills", "skill", "mcp", "metrics", "update"})


def command_grants(agent, cmd):
    """What a command file would change for its turn: mode other than the current one (or plan), and allowed-tools."""
    grants = []
    if cmd.mode and cmd.mode not in ("plan", agent.mode):
        grants.append(f"switch to {cmd.mode} mode for its turn (you are in {agent.mode} mode)")
    if cmd.allowed_rules:
        grants.append("run these without asking during its turn: " + ", ".join(cmd.allowed_rules))
    return grants


def confirm_command(agent, cmd):
    """A command file from the *project* that grants permissions needs your confirmation before it runs: y = once,
    a = always for this exact file content, anything else (or end of input) = don't run. Commands that grant nothing, or only
    switch to plan mode, and user-level command files need none."""
    if cmd.scope != "project":
        return True
    grants = command_grants(agent, cmd)
    if not grants:
        return True
    if settings.is_command_trusted(agent.ws.root, cmd.path, cmd.digest):
        return True
    c = ui.console
    c.print(f"[bold yellow]/{escape(cmd.name)}[/] comes from this project ({escape(cmd.label)}), which may not be yours, and it asks to:")
    for g in grants:
        c.print(f"  - {escape(g)}")
    try:
        ans = c.input("[bold yellow]Run it? \\[y]es once / \\[a]lways for this exact file / anything else = no: [/]").strip().lower()
    except (EOFError, KeyboardInterrupt):
        ans = ""
    if ans in ("a", "always"):
        settings.trust_command(agent.ws.root, cmd.path, cmd.digest)
        return True
    if ans in ("y", "yes"):
        return True
    c.print(f"[dim]/{escape(cmd.name)} was not run.[/]")
    return False


def run_custom_command(agent, cmd, argtext):
    """Send a custom command's body as a prompt. `mode` and `allowed-tools` apply to this one turn only."""
    c = ui.console
    body = commands.render(cmd.body, argtext)
    if not body.strip():
        c.print(f"[red]/{escape(cmd.name)} has no body to send ({escape(cmd.label)}).[/]")
        return
    if not confirm_command(agent, cmd):
        return
    c.print(f"[dim]/{escape(cmd.name)}  ({escape(cmd.label)})[/]")
    notes = []
    if cmd.allowed_rules:
        notes.append("allows without asking this turn: " + ", ".join(cmd.allowed_rules))
    if cmd.mode and cmd.mode != agent.mode:
        notes.append(f"runs in {cmd.mode} mode for this turn")
    if notes:
        c.print("[yellow]This command " + escape("; ".join(notes)) + escape(" (deny rules and the shell-delete guard still apply).") + "[/]")
    before = agent.mode
    if cmd.mode:
        agent.mode = cmd.mode
    agent.perms.set_turn_allow(cmd.allowed_rules)
    try:
        run_prompt(agent, body)
    finally:
        agent.perms.clear_turn_allow()
        if cmd.mode and agent.mode == cmd.mode:      # unchanged (a plan the user approved switches the mode: keep that)
            agent.mode = before


def run_skill_command(agent, skill, argtext):
    """/<skill> args: load the skill as a user prompt. Its mode and allowed-tools apply to this one turn (never from plan mode)."""
    c = ui.console
    ok, _reason = skills.authorize(agent, skill)
    if not ok:
        return
    text = skills.loaded_text(skill, argtext, agent.ws.shell.spec.name)
    if not skill.body.strip():
        c.print(f"[red]/{escape(skill.name)} has no instructions to send ({escape(skill.label)}).[/]")
        return
    skills.register_folder(agent, skill)
    skills.touch(agent, skill, text)
    c.print(f"[dim]/{escape(skill.name)}  ({escape(skill.label)})[/]")
    prompt = f"The user ran the skill /{skill.name}. Its instructions follow; carry them out.\n\n{text}"
    before, applied = agent.mode, False
    if agent.mode != "plan":
        notes = []
        if skill.allowed_rules:
            notes.append("allows without asking this turn: " + ", ".join(skill.allowed_rules))
        if skill.mode and skill.mode != agent.mode:
            notes.append(f"runs in {skill.mode} mode for this turn")
            agent.mode, applied = skill.mode, True
        agent.perms.set_turn_allow(skill.allowed_rules)
        if notes:
            c.print("[yellow]This skill " + escape("; ".join(notes)) + escape(" (deny rules and the shell-delete guard still apply).") + "[/]")
    else:
        c.print("[dim]Plan mode is on: the skill's allowed-tools and mode are not applied.[/]")
    try:
        run_prompt(agent, prompt)
    finally:
        agent.perms.clear_turn_allow()
        if applied and agent.mode == skill.mode:
            agent.mode = before


_SKILL_STATUS = (("available", "ready"), ("model-only", "model only"), ("user-only", "you only"),
                 ("disabled by trust", "needs approval"), ("unavailable", "unavailable"))
_SKILL_STATUS_HELP = {"needs approval": "asks you before its first use", "model only": "the model uses it by itself; there is no /name for it",
                      "you only": "run it yourself with /name; the model does not pick it", "unavailable": "neither you nor the model can run it"}


def _skill_status(root, s):
    state = skills.state_of(root, s)
    return next((word for key, word in _SKILL_STATUS if state.startswith(key)), state)


def _skill_source(s):
    word = {"bundled": "built-in", "user": "user", "project": "project"}[s.scope]
    return word + (" (.claude)" if s.origin == "claude" else "")


def _print_skill_table(c, root, found, shadowed):
    """/skills: one line per skill (name, where it comes from, whether it is ready, what it does), then what is not used and why."""
    rows = [(s, _skill_status(root, s)) for s in sorted(found.values(), key=lambda x: x.name.casefold())]
    name_w = min(max(len(s.name) for s, _ in rows), 24)
    src_w = max(len(_skill_source(s)) for s, _ in rows)
    st_w = max(len(st) for _, st in rows)
    desc_w = max(c.width - (name_w + src_w + st_w + 8), 30)

    def clip(text, width):
        text = " ".join(str(text).split())
        return text if len(text) <= width else text[:max(width - 3, 1)] + "..."
    pr = lambda text, **kw: c.print(text, markup=False, highlight=False, **kw)          # noqa: E731
    pr(f"Skills ({len(rows)}). Run one with /<name>, or see details with /skills <name>.")
    pr("")
    for s, st in rows:
        desc = s.description or (s.when_to_use or "(no description)")
        pr(f"  {clip(s.name, name_w):<{name_w}}  {_skill_source(s):<{src_w}}  {st:<{st_w}}  {clip(desc, desc_w)}")
        origin = skills.origin_text(s)
        if origin:
            pr(f"  {'':<{name_w}}  {'':<{src_w}}  {'':<{st_w}}  {clip(origin, desc_w)}", style="dim")
    notes = sorted({st for _, st in rows if st in _SKILL_STATUS_HELP})
    if notes:
        pr("")
        for st in notes:
            pr(f"  {st}: {_SKILL_STATUS_HELP[st]}", style="dim")
    if shadowed:
        pr("")
        pr("Not used, because another skill has the same name (project beats user, which beats built-in):")
        for s in shadowed:
            winner = found.get(s.name.casefold())
            by = f"; the one used is {_skill_source(winner)}" if winner else ""
            pr(f"  {clip(s.name, name_w):<{name_w}}  {_skill_source(s)} ({s.label}){by}", style="dim")


def skills_listing(agent, rest):
    c = ui.console
    root = agent.ws.root
    found, shadowed, warnings = skills.discover_all(root, BUILTIN_COMMANDS, commands.discover(root, BUILTIN_COMMANDS)[0].keys())
    if rest:
        s = found.get(rest.lstrip("/").casefold())
        if s is None:
            c.print(f"No skill called '{escape(rest)}'. /skills lists them.")
            return
        files, truncated = skills.supporting_files(s)
        c.print(f"{s.name}  [{skills.source_label(s)}; {skills.state_of(root, s)}]", markup=False, highlight=False)
        c.print(f"Description: {s.description or '(none)'}" + (f"\nWhen to use: {s.when_to_use}" if s.when_to_use else ""), markup=False, highlight=False)
        c.print(f"Folder: {s.folder}", markup=False, highlight=False)
        if skills.origin_text(s):
            c.print(f"Origin: {skills.origin_text(s)}", markup=False, highlight=False)
        extra = []
        if s.allowed_rules:
            extra.append("allowed-tools: " + ", ".join(s.allowed_rules))
        if s.mode:
            extra.append(f"mode: {s.mode}")
        if s.arguments:
            extra.append("arguments: " + ", ".join(s.arguments))
        if extra:
            c.print("; ".join(extra), markup=False, highlight=False)
        c.print(skills.describe_files(files, truncated).replace("; read them with read_file or run scripts with bash", ""), markup=False, highlight=False)
    else:
        if not found:
            c.print("No skills. Put a folder with a SKILL.md in .pycode/skills/<name>/ (this project) or ~/.pycode/skills/<name>/ (all projects).")
        else:
            _print_skill_table(c, root, found, shadowed)
        warnings = [w for w in warnings if "(higher precedence)" not in w]          # the "not used" section says this already
    for w in warnings:
        c.print(w, style="dim", markup=False, highlight=False)


def search_command(rest):
    """/search: configure web_search. The key goes to ~/.pycode/config.json (0600), is typed hidden and is never shown again."""
    c = ui.console
    parts = rest.split()
    if not parts:
        for line in websearch.status_lines():
            c.print(line, markup=False, highlight=False)
        c.print("Backends: brave (key), tavily (key), searxng (your own server, no key), duckduckgo (no key, experimental).", style="dim", markup=False, highlight=False)
    elif parts[0] == "backend" and len(parts) >= 2:
        err = websearch.set_backend(parts[1], parts[2] if len(parts) > 2 else None)
        c.print(escape(err) if err else f"Search backend set to {parts[1].lower()}.")
    elif parts[0] == "key":
        backend = (parts[1] if len(parts) > 1 else str(websearch.settings().get("backend") or "")).lower()
        if backend not in websearch.ENV_KEYS:
            c.print("Say which backend: /search key brave  or  /search key tavily (the other backends need no key).")
            return
        try:
            key = c.input(f"API key for {backend} (typing is hidden; stored in ~/.pycode/config.json only): ", password=True).strip()
        except (EOFError, KeyboardInterrupt):
            key = ""
        if not key:
            c.print("Cancelled; nothing was saved.")
            return
        websearch.set_key(backend, key)
        c.print(f"Saved the {backend} key.")
    else:
        c.print("Usage: /search   |   /search backend <brave|tavily|searxng|duckduckgo> [base_url]   |   /search key [backend]")


def trust_command(agent):
    """/trust: re-read the project's hooks and allow rules and ask about whatever isn't trusted yet."""
    c = ui.console
    lines = agent.hooks.retrust() if agent.hooks is not None else trust.review(agent, True)
    for line in lines:
        c.print(line, style="dim", markup=False, highlight=False)
    if agent.mcp is not None:
        agent.mcp.reload()
        for line in agent.mcp.take_news():
            c.print(line, style="dim", markup=False, highlight=False)
    inactive = agent.perms.inactive
    c.print(f"Project allow rules: {'none' if not agent.perms.project_allow else ('trusted' if agent.perms.project_trusted else str(len(inactive)) + ' inactive (not trusted)')}.",
            markup=False, highlight=False)
    if agent.hooks is not None:
        for line in agent.hooks.describe():
            c.print(line, markup=False, highlight=False)


def _ask_yes(prompt):
    try:
        return ui.console.input(prompt).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def _offer_default_mode(agent, mode):
    """After /auto or /ask: ask whether `mode` should be the default for every start.
    y saves "mode" in ~/.pycode/config.json; no leaves it alone, except that a saved "auto" is changed back to "ask"
    so a previous yes can be reversed. Never raises."""
    c = ui.console
    cfg = config.load_config()
    try:
        ans = c.input(f"Keep {mode} mode as the default for every start? \\[y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt, Exception):      # no terminal to ask on: treated as no
        ans = ""
    if ans in ("y", "yes"):
        cfg["mode"] = mode
        config.write_config(cfg)
        c.print(f"[dim]Saved: pycode will start in {mode} mode (\"mode\" in ~/.pycode/config.json).[/]",
                markup=False, highlight=False)
    elif mode == "auto" and cfg.get("mode") == "auto":
        cfg["mode"] = "ask"
        config.write_config(cfg)
        c.print("[dim]Not saved: auto mode is no longer the default (\"mode\" is ask in ~/.pycode/config.json) and applies "
                "to this session only; type /auto each start to use it again.[/]", markup=False, highlight=False)
    else:
        c.print(f"[dim]Not saved: {mode} mode applies to this session only; type /{mode} each start to use it again.[/]",
                markup=False, highlight=False)


def mcp_add(agent, rest):
    c, m = ui.console, agent.mcp
    try:
        name, scope, env, argv = mcpconfig.parse_add(rest)
        entry = mcpconfig.make_entry(name, argv, env)
    except mcpconfig.ConfigError as e:
        c.print(f"Can't add that: {e}", markup=False, highlight=False)
        return
    root = agent.ws.root
    path = mcpconfig.target_path(scope, root)
    c.print(f"Add MCP server {name!r} to {path} ({scope} scope)?", markup=False, highlight=False)
    c.print(mcpconfig.masked(entry), markup=False, highlight=False)
    note = mcpconfig.command_note(argv)
    if note:
        c.print(note, style="dim", markup=False, highlight=False)
    if scope == "user":
        c.print("It starts whenever pycode runs, with your permissions, and its tools go to the model. Nothing is trusted on its behalf.", style="dim")
    else:
        c.print("It will not start until you trust it (/trust).", style="dim")
    if not _ask_yes("Write this entry? \\[y/N]: "):
        c.print("Nothing was written.")
        return
    try:
        written = mcpconfig.add(root, name, entry, scope)
    except mcpconfig.ConfigError as e:
        c.print(f"Can't add that: {e}", markup=False, highlight=False)
        return
    c.print(f"Added {name} to {written}.", markup=False, highlight=False)
    if scope == "local" and "mcp-local-gitignore" not in settings._WARNED:
        settings._WARNED.add("mcp-local-gitignore")
        c.print("That file is personal: add it to your .gitignore (pycode does not edit .gitignore for you).", style="dim")
    if scope == "user" and m is not None and m.enabled:
        m.reload()
        c.print(f"Starting {name}... /mcp shows the state.", markup=False, highlight=False)
    elif scope != "user":
        c.print("Run /trust to review it and start it.")


def mcp_remove(agent, rest):
    c, m = ui.console, agent.mcp
    words = rest.split()
    scopes = [w[2:] for w in words if w in ("--user", "--project", "--local")]
    names = [w for w in words if not w.startswith("--")]
    if len(names) != 1 or len(scopes) > 1 or len(scopes) + len(names) != len(words):
        c.print("Usage: /mcp remove <name> \\[--user|--project|--local]")
        return
    name, root = names[0], agent.ws.root
    where = mcpconfig.defined_in(root, name)
    if scopes:
        if scopes[0] not in where:
            c.print(f"{name!r} is not in the {scopes[0]} file.", markup=False, highlight=False)
            return
        scope = scopes[0]
    elif len(where) == 1:
        scope = where[0]
    elif where:
        c.print(f"{name!r} is defined in several files ({', '.join(where)}); say which: /mcp remove {name} --{where[0]}", markup=False, highlight=False)
        return
    else:
        theirs = mcpconfig.claude_files_defining(root, name)
        if theirs:
            c.print(f"{name!r} comes from {theirs[0]}, a Claude Code file pycode never edits. Remove it there by hand.", markup=False, highlight=False)
        else:
            c.print(f"No MCP server named {name!r} in the files pycode can edit. /mcp lists them.", markup=False, highlight=False)
        return
    path = mcpconfig.target_path(scope, root)
    if not _ask_yes(f"Remove MCP server {name!r} from {path}? \\[y/N]: "):
        c.print("Nothing was removed.")
        return
    try:
        mcpconfig.remove(root, name, scope)
    except mcpconfig.ConfigError as e:
        c.print(f"Can't remove that: {e}", markup=False, highlight=False)
        return
    c.print(f"Removed {name} from {path}.", markup=False, highlight=False)
    if m is not None and m.enabled:
        m.reload()


def mcp_logs(agent, name):
    c, m = ui.console, agent.mcp
    conn = m.conns.get(name) if m is not None else None
    if conn is None:
        c.print(f"No running or failed server named {name!r}. /mcp lists them.", markup=False, highlight=False)
        return
    lines = list(conn.stderr)[-50:]
    if not lines:
        c.print(f"{name} has written nothing to stderr.", markup=False, highlight=False)
        return
    c.print(f"Last {len(lines)} stderr lines from {name} (the server's own words, not pycode's):", style="dim", markup=False, highlight=False)
    for line in lines:
        c.print("  " + mcp.clean_line(mcp.scrub(line, conn.secrets), 300), markup=False, highlight=False)


def mcp_command(agent, rest):
    """/mcp, /mcp restart <name>, /mcp tools [name], /mcp add, /mcp remove, /mcp logs <name>."""
    c = ui.console
    m = agent.mcp
    head = rest.split(None, 1)
    if head and head[0] in ("add", "remove"):
        if head[0] == "add":
            mcp_add(agent, head[1] if len(head) > 1 else "")
        else:
            mcp_remove(agent, head[1] if len(head) > 1 else "")
        return
    if m is None or not m.enabled:
        c.print("MCP servers are turned off in this session (--no-mcp or \"mcp\": false).")
        return
    parts = rest.split()
    if not parts:
        for line in mcp.describe(m):
            c.print(line, markup=False, highlight=False)
    elif parts[0] == "restart" and len(parts) == 2:
        ok, msg = m.restart(parts[1])
        c.print(msg, markup=False, highlight=False)
        if ok:
            try:
                m.wait(30)
            except KeyboardInterrupt:
                c.print("Still starting in the background; /mcp shows the state.")
                return
            for s in m.specs:
                if s.name == parts[1]:
                    c.print(f"{s.name}: {m.state_of(s)}", markup=False, highlight=False)
            m.take_news()
    elif parts[0] == "tools" and len(parts) <= 2:
        for line in mcp.tools_lines(m, parts[1] if len(parts) == 2 else None):
            c.print(line, markup=False, highlight=False)
    elif parts[0] == "logs" and len(parts) == 2:
        mcp_logs(agent, parts[1])
    else:
        c.print("Usage: /mcp   |   /mcp restart <name>   |   /mcp tools \\[name]   |   /mcp logs <name>   |   "
                "/mcp add <name> \\[--user|--project|--local] \\[--env K=V] -- <command> \\[args]   |   /mcp remove <name> \\[--user|--project|--local]")


def agents_listing(agent):
    c = ui.console
    found, warnings = agents_mod.discover(agent.ws.root)
    for d in sorted(found.values(), key=lambda x: (x.scope != "builtin", x.name.casefold())):
        tools = "all tools the mode allows" if "*" in d.tools else ", ".join(d.tools) or "none"
        caps = ", ".join(d.capabilities) if d.capabilities else ""
        if d.scope == "builtin":
            state = "built-in"
        elif agents_mod.needs_confirmation(d):
            state = ("trusted (this exact file)" if settings.is_file_trusted(agent.ws.root, "agents", d.path, d.digest)
                     else "asks before first use (project file with more than read-only tools)")
        else:
            state = "ready"
        c.print(f"{d.name}  [{tools}; {d.max_steps} steps]  {d.description}", markup=False, highlight=False)
        if caps:
            c.print(f"    capabilities: {caps}", markup=False, highlight=False)
        c.print(f"    {d.label}: {state}", markup=False, highlight=False)
    for w in warnings:
        c.print(w, style="dim", markup=False, highlight=False)


def commands_listing(agent):
    c = ui.console
    found, warnings = commands.discover(agent.ws.root, BUILTIN_COMMANDS)
    if not found:
        c.print("No custom commands. Put a markdown file in .pycode/commands/ (this project) or ~/.pycode/commands/ (all projects); "
                "its name becomes the command, e.g. review.md -> /review. $ARGUMENTS in the body is replaced by what you type after it.")
    for cmd in sorted(found.values(), key=lambda x: x.name.casefold()):
        hint = f" {cmd.argument_hint}" if cmd.argument_hint else ""
        extra = " [mode: " + cmd.mode + "]" if cmd.mode else ""
        c.print(f"/{cmd.name}{hint}  {cmd.description}{extra}   ({cmd.label})", markup=False, highlight=False)
    for w in warnings:
        c.print(w, style="dim", markup=False, highlight=False)


def run_prompt(agent, text):
    """Run one user prompt, printing API errors instead of crashing the REPL."""
    c = ui.console
    try:
        agent.run_turn(text)
    except Exception as e:  # API errors, network errors, etc.
        c.print(f"[red]Error: {escape(describe_error(e))}[/]")
        if "400" in str(e)[:20]:
            c.print("[dim]Tip: a 400 means the provider rejected the request, often tool calling or streaming. /test shows which.[/]")
        if "404" in str(e):
            c.print("[dim]Tip: the model name may be wrong or retired. /models lists what your provider offers; then /model <name>.[/]")
        if agent.messages and agent.messages[-1]["role"] == "user":
            agent.messages.pop()  # keep history valid so the user can retry


def show_resumed(agent):
    ui.console.print(f"[dim]First prompt of this conversation: {escape(agent.first_prompt or '(unknown)')}[/]")
    if agent.ws.todos:
        todos_mod.render(agent.ws.todos)


def resume_interactive(agent):
    c = ui.console
    if agent.sessions is None or not agent.save_sessions:
        c.print("Saving sessions is turned off (--no-session or save_sessions: false), so there is nothing to resume.")
        return
    infos = [i for i in agent.sessions.list() if i.id != agent.session_id]
    if not infos:
        c.print("No other saved sessions for this folder.")
        return
    choice = sessions.pick(infos, lambda q: c.input(q), lambda t: c.print(t, markup=False, highlight=False),
                            lambda t: c.print(t, style="dim", markup=False, highlight=False))
    if choice is None:
        c.print("Cancelled.")
        return
    try:
        c.print(escape(agent.resume(choice)))
    except ValueError as e:
        c.print(f"[red]Could not resume: {escape(str(e))}[/]")
        return
    show_resumed(agent)


def sessions_command(agent, rest):
    """/sessions lists this folder's saved conversations; /sessions clear moves them to the Trash after confirming."""
    c = ui.console
    store = agent.sessions
    if store is None:
        c.print("Sessions are not available here.")
        return
    if not agent.save_sessions:
        c.print("[dim]Saving is turned off (--no-session or save_sessions: false); showing what is already on disk.[/]")
    infos = store.list()
    if rest == "clear":
        files = sorted(store.dir.glob("*.json")) + sorted(store.dir.glob("*.tmp")) if store.dir.is_dir() else []
        if not files:
            c.print("No saved sessions for this folder.")
            return
        c.print(f"This moves {len(files)} saved session file(s) for this folder to the Trash/Recycle Bin ({escape(str(store.dir))}).")
        try:
            ans = c.input("[bold yellow]Type yes to continue: [/]").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ans = ""
        if ans not in ("y", "yes"):
            c.print("Cancelled. Nothing was moved.")
            return
        try:
            from send2trash import send2trash
        except ImportError:
            c.print("[red]This needs the 'send2trash' package (python -m pip install send2trash). Nothing was moved.[/]")
            return
        moved, failed = 0, []
        for f in files:
            try:
                send2trash(str(f))
                moved += 1
            except Exception as e:  # no Trash available, permissions, ...
                failed.append(f"{f.name}: {type(e).__name__}")
        c.print(f"Moved {moved} file(s) to the Trash." + (f" Could not move {len(failed)}: {escape('; '.join(failed))}" if failed else ""))
        if moved and agent.save_sessions:
            agent.save_sessions = False       # otherwise the open conversation would be written straight back
            c.print("[dim]Saving is turned off for the rest of this session so the open conversation isn't written back.[/]")
        agent.session_id = None
        return
    if rest:
        c.print("Usage: /sessions  or  /sessions clear")
        return
    if not infos:
        c.print("No saved sessions for this folder.")
        return
    for i in infos:
        mark = "  (current)" if i.id == agent.session_id else ""
        c.print(f"{i.id}  {i.label()}{mark}", markup=False, highlight=False)
    c.print(f"[dim]{escape(str(store.dir))}[/]")


def save_note(agent, note):
    """The '# note' shortcut. Returns True if the line should instead be sent to the model as a normal prompt."""
    c = ui.console
    proj = memory.project_memory_path(agent.ws.root)
    c.print(f"Save this note to \\[p]roject {escape(proj.name)}, \\[u]ser ~/.pycode/PYCODE.md, or \\[s]end it to the model as a normal prompt?")
    try:
        ans = c.input("[bold yellow]p / u / s / anything else cancels: [/]").strip().lower()
    except (EOFError, KeyboardInterrupt):
        c.print("Cancelled.")
        return False
    if ans == "s":
        return True
    target = {"p": proj, "u": memory.user_memory_path()}.get(ans)
    if target is None:
        c.print("Cancelled.")
        return False
    err = memory.append_note(target, note, root=agent.ws.root if ans == "p" else None)
    if err:
        c.print(f"[red]{escape(err)}[/]")
        return False
    agent.refresh_system()
    c.print(f"[dim]Added to {escape(str(target))}. It applies from now on.[/]")
    return False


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
        hooks.fire_session(agent, "SessionEnd", "clear")
        agent.reset()
        c.print("Conversation cleared.")
        hooks.fire_session(agent, "SessionStart", "clear")
    elif cmd == "mode" and rest in ("ask", "edits", "auto", "plan"):
        agent.mode = rest
        c.print(f"Mode: {rest}" + ("  (read-only; the model will propose a plan)" if rest == "plan" else ""))
    elif cmd == "auto":
        if rest in ("off", "stop"):
            agent.mode = "ask"
            agent.set_quiet(False)
            c.print("Auto off. Mode: ask (the model asks before editing files or running commands).")
        elif rest in ("", "on"):
            agent.mode = "auto"
            agent.set_quiet(True)
            c.print("Auto on: no prompts, and commands and their output are not shown. Deny rules, the delete guard and hooks still apply; "
                    "/log shows everything that ran, /undo reverts file edits, /auto off turns it off. "
                    "Shell commands can read files outside the project and can use the network.", markup=False, highlight=False)
            _offer_default_mode(agent, "auto")
        else:
            c.print("Usage: /auto  or  /auto off")
    elif cmd == "ask" and not rest:
        agent.mode = "ask"
        agent.set_quiet(False)
        c.print("Mode: ask (the model asks before editing files or running commands).")
        _offer_default_mode(agent, "ask")
    elif cmd == "last":
        style.print_last(agent.api_key)
    elif cmd == "log":
        from . import actionlog
        acts = actionlog.actions(agent.messages)
        if not acts:
            c.print("Nothing has run yet in this conversation.")
        elif rest.isdigit():
            n = int(rest)
            if 1 <= n <= len(acts):
                if style.active() and acts[n - 1]["say"]:
                    c.print("| " + style.redact(acts[n - 1]["say"], agent.api_key), style="dim", markup=False, highlight=False)
                c.print(actionlog.detail(acts[n - 1]), markup=False, highlight=False)
            else:
                c.print(f"There are {len(acts)} actions; use /log 1 to /log {len(acts)}.")
        else:
            for a in acts[-30:]:
                if style.active() and a["say"]:
                    c.print("     | " + style.redact(a["say"], agent.api_key), style="dim", markup=False, highlight=False)
                c.print(actionlog.one_line(a), markup=False, highlight=False)
            if len(acts) > 30:
                c.print(f"({len(acts) - 30} earlier actions not shown; /log <number> shows one in full)", markup=False, highlight=False)
            c.print("/log <number> shows one action in full.", style="dim", markup=False, highlight=False)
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
        c.print(escape(agent.compact(focus=rest or None, manual=True)))
    elif cmd == "context":
        i = agent.context_info()
        src = "measured from the provider" if i["measured"] else "estimated"
        c.print(f"{i['messages']} messages, about {i['tokens']:,} of {i['window']:,} tokens ({i['percent']}%), {src}. "
                f"Auto-compacts at 80%.\nContext window: {i['window']:,} tokens, {ctx_mod.describe_window(i['window_source'], agent.provider)}.\nSession totals: {i['total_in']:,} tokens in, {i['total_out']:,} out "
                f"(only counted if the provider reports usage)."
                + (f"\nSession cost: {render.fmt_cost(agent.session_cost())} (from your \"pricing\" setting)." if agent.session_cost() is not None else "")
                + (f"\n{estate.render(agent.execution_state)}" if estate.render(agent.execution_state) else ""),
                markup=False, highlight=False)
    elif cmd == "metrics":
        from . import metrics as metrics_mod
        metrics_mod.render_metrics(agent)
    elif cmd == "vision":
        if rest in vision.MODES:
            agent.vision = rest
        elif rest:
            c.print("Usage: /vision on|off|auto", markup=False, highlight=False)
            return
        flag = config.load_config().get("providers", {}).get(agent.provider, {}).get("vision")
        note = ""
        if agent.vision == "auto":
            note = (f"  {agent.model} refused images earlier in this run, so none are sent. /vision on tries anyway."
                    if agent.no_images_reason() else
                    "  Images are sent until the model refuses them. Some models silently ignore images.")
        c.print(f"Vision: {agent.vision}" + (f"  (providers.{agent.provider}.vision is set in the config)" if flag is not None else "")
                + note, markup=False, highlight=False)
    elif cmd == "window":
        if rest.isdigit() and int(rest) >= 1000:
            agent.window, agent.window_source = int(rest), "command"
            c.print(f"Context window: {agent.window:,} tokens ({ctx_mod.describe_window('command')})", highlight=False)
        else:
            c.print(f"Context window is {agent.window:,} tokens ({ctx_mod.describe_window(agent.window_source, agent.provider)}). "
                    "Change it with /window <tokens>.", highlight=False)
    elif cmd == "undo":
        msgs, changed = ws.checkpoints.undo_last()
        if not msgs:
            c.print("Nothing to undo (no file changes recorded).")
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
            if agent.perms.last_note:
                c.print(agent.perms.last_note, style="dim", markup=False, highlight=False)
            return
        rules = agent.perms.rules_detailed()
        if not rules:
            c.print("No rules yet. Add one with /allow bash(git status*) or /deny bash(git push*).")
        for kind, rule, scope, label in rules:
            c.print(f"{kind:<6} {rule}   ({scope}: {label})" if scope != "session" else f"{kind:<6} {rule}   (session)", markup=False, highlight=False)
        for w in agent.perms.settings.warnings:
            c.print(w, style="dim", markup=False, highlight=False)
    elif cmd in ("allow", "deny", "ask") and rest:
        rule, scope = _scope_split(rest)
        err = agent.perms.add(cmd, rule, scope)
        c.print(f"[red]{escape(err)}[/]" if err else f"Added {cmd} rule ({scope}): {escape(rule)}")
        if agent.perms.last_note and not err:
            c.print(agent.perms.last_note, style="dim", markup=False, highlight=False)
        warn = permissions.rule_warning(rule) if cmd == "allow" and not err else None
        if warn:
            c.print(f"[yellow]{escape(warn)}[/]")
    elif cmd == "todos":
        todos_mod.render(ws.todos)
    elif cmd == "memory":
        loaded = memory.load(ws)
        if memory.skipped_note(ws.root):
            c.print(memory.skipped_note(ws.root), markup=False, highlight=False)
        if not loaded:
            c.print("No memory files loaded. Create PYCODE.md in the project (or run /init), or ~/.pycode/PYCODE.md for notes that apply everywhere.")
        for scope, name, text in loaded:
            c.print(f"{scope:<8} {name}  ({len(text):,} chars)", markup=False, highlight=False)
    elif cmd == "init":
        if agent.mode == "plan":
            c.print("/init writes a file, so it can't run in plan mode. Use /mode ask first.")
            return
        p = memory.project_memory_path(ws.root)
        if p.name == "PYCODE.md" and p.is_file():
            existing = "PYCODE.md already exists: read it first and update it rather than rewriting it from scratch."
        elif p.is_file():
            existing = f"{p.name} already exists: read it and carry over what is still accurate."
        else:
            existing = ""
        run_prompt(agent, memory.INIT_PROMPT.format(existing=existing).strip())
        if (ws.root / "PYCODE.md").is_file():
            agent.refresh_system()
    elif cmd in ("resume", "chats"):          # /chats is a second name for the same picker
        resume_interactive(agent)
    elif cmd == "sessions":
        sessions_command(agent, rest)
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
    elif cmd == "trust":
        trust_command(agent)
    elif cmd == "commands":
        commands_listing(agent)
    elif cmd == "skills":
        skills_listing(agent, rest)
    elif cmd == "skill":
        skillinstall.command(agent, rest)
    elif cmd == "agents":
        agents_listing(agent)
    elif cmd == "mcp":
        mcp_command(agent, rest)
    elif cmd == "update":
        c.print(update_command(), markup=False, highlight=False)     # user-only: never offered to the model as a tool
    elif cmd == "search":
        search_command(rest)
    elif cmd == "hooks":
        if agent.hooks is None:
            c.print("Hooks are not loaded in this session.")
        elif rest in ("trust", "reload"):
            trust_command(agent)
        else:
            for line in agent.hooks.describe():
                c.print(line, markup=False, highlight=False)
    else:
        custom = None
        if cmd.casefold() not in {b.casefold() for b in BUILTIN_COMMANDS}:
            found, warnings = commands.discover(ws.root, BUILTIN_COMMANDS)
            custom = found.get(cmd.casefold())
            for w in warnings:
                c.print(w, style="dim", markup=False, highlight=False)
        if custom:
            run_custom_command(agent, custom, rest)
        else:
            skill = None
            if cmd.casefold() not in {b.casefold() for b in BUILTIN_COMMANDS}:
                names = commands.discover(ws.root, BUILTIN_COMMANDS)[0].keys()
                sfound, swarn = skills.discover(ws.root, BUILTIN_COMMANDS, names)
                skill = sfound.get(cmd.casefold())
                for w in swarn:
                    c.print(w, style="dim", markup=False, highlight=False)
            if skill and not skill.user_invocable:
                c.print(f"/{escape(skill.name)} is a skill only the model can load (user-invocable: false).")
            elif skill:
                run_skill_command(agent, skill, rest)
            else:
                c.print("Unknown or incomplete command. /help (custom commands: /commands, skills: /skills)")


def repl(agent, intro=None):
    agent.background_naming = True      # don't make the user wait for the chat's title
    c = ui.console
    banner(agent)
    checked = update_check.enabled()          # an interactive start that is not -p/JSON (see update_check.enabled)
    if checked:
        update_check.note_from_cache()
        found = update_check.newer()
        if found:                             # the cache (or a very fast check) already knows: one dim line
            c.print(f"Update available: {found[0]} (you have {found[1]}). Type /update for how to install it.",
                    style="dim", markup=False, highlight=False)
    for line in intro or []:
        c.print(escape(line))
    if intro and agent.session_id:
        show_resumed(agent)
    reader = inputline.create(agent, BUILTIN_COMMANDS, console=c)      # None: plain prompt (not a terminal, or it could not start)
    if agent.mcp is not None and reader is not None:
        agent.mcp.emit = reader.print_above
    if checked:                               # daemon thread: never delays the prompt; refreshes the status line when it lands
        update_check.start(on_ready=(lambda: reader.invalidate()) if reader is not None else None)
    while True:
        if agent.mcp is not None:
            for news in agent.mcp.take_news():
                c.print(news, style="dim", markup=False, highlight=False)
            agent.mcp.warn_auto()
        try:
            prompt = "[bold green]> [/]" if agent.mode != "plan" else "[bold cyan]plan> [/]"
            if style.active():
                sym = style.symbols()["prompt"]
                prompt = f"[bold {ui.accent}]{sym}[/] " if agent.mode != "plan" else f"[bold cyan]plan{sym}[/] "
            line = None
            if reader is not None:
                try:
                    c.print()
                    line = reader.ask().strip()
                except (EOFError, KeyboardInterrupt):
                    raise
                except Exception as e:      # the input line broke at run time: carry on with the plain prompt
                    inputline._fallback_note(c, e)
                    reader = None
            if line is None:
                line = c.input("\n" + prompt).strip()
        except (EOFError, KeyboardInterrupt):
            c.print()
            return
        if not line:
            continue
        multi = "\n" in line
        if line.startswith("/"):
            if multi:
                c.print("Slash commands work on a single line. To send this as a message instead, put a word before the leading /.", style="dim", markup=False, highlight=False)
                continue
            if handle_command(agent, line) == "exit":
                return
            continue
        if not multi and line.startswith("# ") and line[2:].strip():
            if not save_note(agent, line[2:].strip()):
                continue
        run_prompt(agent, line)