"""Command-line entry point."""
import argparse
import os
import sys

from . import __version__, config, gitinfo, hooks, mcp, memory, providers, render, sessions, style, ui, update_check
from .agent import Agent, resolve_max_steps
from .permissions import PermissionManager
from .providers import PROVIDERS, is_local_url, pick_provider, prompt_custom, resolve, server_context_window
from .repl import repl
from .ui import escape
from .workspace import Workspace

LOCAL_PROVIDERS = ("ollama", "lmstudio")


def _steps_flag(text):
    """--max-steps value: an int, or None for anything that is not one (never an error; resolve_max_steps decides)."""
    try:
        return int(str(text).strip())
    except ValueError:
        return None


def build_parser():
    ap = argparse.ArgumentParser(prog="pycode", description="Claude Code-style coding agent for any OpenAI-compatible API or local model")
    ap.add_argument("--version", action="version", version=f"pycode {__version__}")
    ap.add_argument("-p", "--prompt", help="run one prompt non-interactively and exit")
    ap.add_argument("--output-format", choices=["text", "json", "stream-json"], help="with -p: text (default), json (one object on stdout) or stream-json (one JSON object per line)")
    ap.add_argument("--provider", help=f"one of: {', '.join(PROVIDERS)}, or 'custom' (with --base-url, or entered interactively)")
    ap.add_argument("--debug", action="store_true", help="print every HTTP request and response (secrets redacted)")
    ap.add_argument("--choose", action="store_true", help="show the provider menu even if a default provider is saved")
    ap.add_argument("--model")
    ap.add_argument("--base-url")
    ap.add_argument("--api-key", help="prefer the prompt, env vars or the config file; this shows up in shell history")
    ap.add_argument("--ask-key", action="store_true", help="always prompt for the API key (hidden input), ignoring env vars and config")
    ap.add_argument("--mode", choices=["ask", "edits", "auto", "plan"], help="permission mode (default ask)")
    ap.add_argument("--window", type=int, help="the model's context window in tokens (default 100000, or 16000 for local models)")
    ap.add_argument("--shell", choices=["auto", "bash", "sh", "powershell", "cmd"], help="shell for the bash tool (default: PowerShell on Windows, bash elsewhere)")
    ap.add_argument("--dir", help="project directory (default: current)")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--continue", dest="continue_session", action="store_true", help="continue the most recent saved conversation for this folder")
    grp.add_argument("--resume", nargs="?", const="", metavar="ID", help="pick a saved conversation for this folder to continue (or give its id)")
    ap.add_argument("--no-session", action="store_true", help="don't save this conversation to disk (also: \"save_sessions\": false in config.json)")
    ap.add_argument("--allow-outside", action="store_true", help="let tools touch files outside the project dir")
    ap.add_argument("--no-mcp", action="store_true", help="don't review or start any MCP servers (also: \"mcp\": false in config.json)")
    ap.add_argument("--allow-local-web", action="store_true", help="let web_fetch reach localhost and private-network addresses (link-local and cloud metadata stay blocked)")
    ap.add_argument("--no-verify", action="store_true", help="skip the verification pass after code changes (same as 'verify': false in config.json)")
    ap.add_argument("--max-steps", type=_steps_flag, metavar="N", help="model/tool rounds per turn, 5 to 200 (default 40; also: \"max_steps\" in config.json)")
    ap.add_argument("--check-update", action="store_true", help="check PyPI for a newer pycode, print one line and exit (does not start the agent)")
    return ap


ASSUMED_HINT = ("Context window assumed: {n:,} tokens. Set the real size with /window <tokens> "
                "or \"context_window\" in ~/.pycode/config.json.")


def resolve_window(cfg, provider, base_url, args):
    """(tokens, source). Priority: --window, providers.<name>.window, context_window; else a guess by provider."""
    if args.window:
        return args.window, "flag"
    pcfg = cfg.get("providers", {}).get(provider, {})
    if pcfg.get("window"):
        return int(pcfg["window"]), "provider config"
    if cfg.get("context_window"):
        return int(cfg["context_window"]), "config"
    local = provider in LOCAL_PROVIDERS or is_local_url(base_url)
    return (16_000 if local else 100_000), "assumed"


def default_window(cfg, provider, base_url, args):
    return resolve_window(cfg, provider, base_url, args)[0]


def saved_auto_quiet(args, cfg, out=None):
    """A saved "mode": "auto" in the config (from the /auto prompt) means auto mode by default: the interactive
    session starts quiet, exactly like typing /auto. --mode, -p and JSON output are not affected."""
    return not args.mode and cfg.get("mode") == "auto" and out is None and not args.prompt


def settle_window(agent, quiet=False):
    """When no window was configured, ask the server once (best effort); else say once that the size is a guess."""
    if agent.window_source != "assumed":
        return
    found = server_context_window(agent.client, agent.model)
    if found:
        agent.window, agent.window_source = found, "server"
    elif not quiet:
        ui.console.print(ASSUMED_HINT.format(n=agent.window), style="dim", markup=False, highlight=False)


def main(argv=None):
    try:
        _main(argv)
    except KeyboardInterrupt:
        ui.console.print("\nCancelled.")
        sys.exit(130)


def live_output(line):
    """A line of shell output, shown dim as it arrives (the command's text is untrusted: control characters are dropped)."""
    if ui.quiet:
        return
    ui.console.print(ui.sanitize(line.rstrip("\n")), markup=False, highlight=False, style="dim")


def _main(argv=None):
    cfg = config.load_config()
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.output_format and not args.prompt:
        ap.error("--output-format only works with -p/--prompt, for example: pycode -p \"your prompt\" --output-format json")
    if args.check_update:
        return _check_update()
    if (args.output_format or "text") == "text":
        return _run(args, cfg, None, {})
    return _run_json(args, cfg, args.output_format)


def _check_update():
    """`pycode --check-update`: one live check (3 s), one line, exit code 0 in every case. The agent never starts."""
    latest = update_check.check(force=True, timeout=update_check.MANUAL_TIMEOUT)      # the user is waiting for this one
    installed = update_check.installed_version()
    shown = str(installed) if installed is not None else __version__
    if latest is None:
        ui.console.print(update_check.failure_line(), markup=False, highlight=False)
    elif installed is not None and latest > installed:
        ui.console.print(f"Update available: {latest} (you have {shown}). Type /update for how to install it.",
                         markup=False, highlight=False)
    else:
        ui.console.print(f"pycode {shown} is up to date.", markup=False, highlight=False)
    return 0


def _run_json(args, cfg, fmt):
    """-p with --output-format json|stream-json: stdout carries only JSON; banners and tool lines go to stderr; nothing prompts."""
    from rich.console import Console
    out = render.JsonOut(fmt)
    ui.console = Console(stderr=True)
    providers.prompt_for_key = lambda provider: None        # never ask for a key
    holder, error = {}, None
    try:
        _run(args, cfg, out, holder)
    except SystemExit as e:
        error = e.code if isinstance(e.code, str) else f"exited with code {e.code}"
    except Exception as e:
        from .diagnostics import describe_error
        error = describe_error(e)
    secrets = render.collect_secrets(args, cfg, holder.get("key"))
    if error is not None:
        error = render.short_error(error, secrets)
    agent = holder.get("agent")
    obj = out.result(agent, error)
    if obj["error"]:
        obj["error"] = render.short_error(obj["error"], secrets)
    out.final(obj)
    sys.exit(1 if obj["is_error"] else 0)


def _run(args, cfg, out, holder):
    if args.dir:
        os.chdir(args.dir)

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
                    ans = ui.console.input(f"Model \\[{escape(default_model)}]: ").strip()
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
    holder["key"] = key

    ws = Workspace(os.getcwd(), allow_outside=args.allow_outside, shell=args.shell or cfg.get("shell", "auto"), on_output=live_output)
    ws.allow_local_web = args.allow_local_web
    perms = PermissionManager(ws.root)
    mode = args.mode or cfg.get("mode", "ask")
    window, window_source = resolve_window(cfg, provider, base_url, args)
    agent = Agent(provider, model, base_url, key, ws, perms, mode=mode,
                  window=window, window_source=window_source, debug=args.debug,
                  block_shell_delete=not cfg.get("allow_shell_delete", False))
    agent.max_steps = resolve_max_steps(args.max_steps, cfg.get("max_steps"))     # the flag wins over the config
    holder["agent"] = agent
    agent.verify = not args.no_verify and bool(cfg.get("verify", True)) and out is None
    settle_window(agent, quiet=out is not None or bool(args.prompt))      # -p: stdout carries only the reply
    agent.apply_output_config(cfg)
    style.configure(cfg, interactive=out is None and not args.prompt, secrets=render.collect_secrets(args, cfg, key))
    # A saved "mode": "auto" in the config (from the /auto prompt) means auto mode by default: set quiet so it
    # matches typing /auto. A --mode auto flag does not, as before.
    if saved_auto_quiet(args, cfg, out):
        agent.set_quiet(True)
        ui.console.print("Auto on (saved default). Shell commands can read files outside the project and can use the network.", markup=False, highlight=False)
    if out is not None:
        agent.stream_output = False         # the reply goes to JSON, not to the screen
        agent.no_prompt = True
        agent.markdown = agent.spinner = agent.usage_line = False
        agent.events = out.on_event
    agent.vision = cfg.get("providers", {}).get(provider, {}).get("vision")
    agent.sessions = sessions.SessionStore(ws.root)
    agent.save_sessions = not args.no_session and cfg.get("save_sessions", True) is not False
    note = gitinfo.refusal_notice(ws.root)
    if note:
        ui.console.print(note, style="dim", markup=False, highlight=False)
    note = memory.skipped_note(ws.root)
    if note:
        ui.console.print(note, style="dim", markup=False, highlight=False)
    intro = restore_session(agent, args)
    startup_notes(agent, args)
    started = "resume" if agent.session_id else "startup"
    hooks.fire_session(agent, "SessionStart", started)
    try:
        if args.prompt:
            for line in intro or []:
                ui.console.print(escape(line))
            agent.run_turn(args.prompt)
        else:
            repl(agent, intro)
    finally:
        hooks.fire_session(agent, "SessionEnd", "exit")
        if agent.mcp is not None:
            agent.mcp.shutdown()


def startup_notes(agent, args):
    """Hooks (with the trust prompt for project hooks) and one-time notices about settings files."""
    agent.hooks = hooks.HookManager(agent)
    interactive = sys.stdin.isatty() and not args.prompt
    agent.can_ask = interactive
    agent.mcp_enabled = not getattr(args, "no_mcp", False) and config.load_config().get("mcp", True) is not False
    lines = list(agent.perms.settings.warnings) + agent.hooks.load(interactive=interactive)      # the trust prompt (hooks, rules, MCP servers)
    agent.mcp = mcp.McpManager(agent.ws.root, enabled=agent.mcp_enabled)
    mcp_lines = agent.mcp.load()                 # always read, so /mcp can list servers as "disabled"
    agent.mcp.to_stderr = bool(args.prompt)
    agent.mcp.set_auto(agent.mode == "auto")     # before start: a server that connects from now on is warned about
    if agent.mcp_enabled:
        lines += mcp_lines
        agent.mcp.start()                       # background threads: a slow server never delays the prompt
        if args.prompt:                         # -p has no later prompt: give the servers a moment so the one turn can use them
            agent.mcp.wait(mcp.START_TIMEOUT + 2)
            lines += agent.mcp.take_news()
    for line in lines:
        ui.console.print(line, style="dim", markup=False, highlight=False)


SAVING_OFF = "Saving sessions is turned off (--no-session or save_sessions: false)."


def restore_session(agent, args):
    """Handle --continue / --resume. Returns lines to show after the banner (or None)."""
    if not (args.continue_session or args.resume is not None):
        return None
    if not agent.save_sessions:
        return [SAVING_OFF + " There is nothing to continue; starting a new conversation."]
    store = agent.sessions
    infos = store.list()
    if args.continue_session:
        info = infos[0] if infos else None
        if info is None:
            return ["No saved conversation for this folder yet; starting a new one."]
    elif args.resume:
        info = next((i for i in infos if i.id == args.resume or i.id.startswith(args.resume)), None)
        if info is None:
            sys.exit(f"No saved session matching '{args.resume}' for this folder.")
    else:
        if args.prompt or not sys.stdin.isatty():
            sys.exit("--resume needs a terminal to show the picker. Use --continue, or --resume <id>.")
        if not infos:
            return ["No saved conversation for this folder yet; starting a new one."]
        info = sessions.pick(infos, lambda q: ui.console.input(q), lambda t: ui.console.print(t, markup=False, highlight=False),
                              lambda t: ui.console.print(t, style="dim", markup=False, highlight=False))
        if info is None:
            return ["Nothing chosen; starting a new conversation."]
    try:
        return [agent.resume(info)]
    except ValueError as e:
        return [f"Could not resume ({e}); starting a new conversation."]


if __name__ == "__main__":
    main()