"""Command-line entry point."""
import argparse
import os
import sys

from . import config, ui
from .agent import Agent
from .permissions import PermissionManager
from .providers import PROVIDERS, is_local_url, pick_provider, prompt_custom, resolve
from .repl import repl
from .ui import escape
from .workspace import Workspace

LOCAL_PROVIDERS = ("ollama", "lmstudio")


def build_parser():
    ap = argparse.ArgumentParser(prog="pycode", description="Claude Code-style coding agent for any OpenAI-compatible API or local model")
    ap.add_argument("-p", "--prompt", help="run one prompt non-interactively and exit")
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
    ap.add_argument("--allow-outside", action="store_true", help="let tools touch files outside the project dir")
    return ap


def default_window(cfg, provider, base_url, args):
    if args.window:
        return args.window
    pcfg = cfg.get("providers", {}).get(provider, {})
    if pcfg.get("window"):
        return int(pcfg["window"])
    if cfg.get("context_window"):
        return int(cfg["context_window"])
    return 16_000 if provider in LOCAL_PROVIDERS or is_local_url(base_url) else 100_000


def main(argv=None):
    try:
        _main(argv)
    except KeyboardInterrupt:
        ui.console.print("\nCancelled.")
        sys.exit(130)


def _main(argv=None):
    cfg = config.load_config()
    args = build_parser().parse_args(argv)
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

    def live(line):
        ui.console.print(line.rstrip("\n"), markup=False, highlight=False, style="dim")

    ws = Workspace(os.getcwd(), allow_outside=args.allow_outside, shell=args.shell or cfg.get("shell", "auto"), on_output=live)
    perms = PermissionManager(ws.root)
    mode = args.mode or cfg.get("mode", "ask")
    agent = Agent(provider, model, base_url, key, ws, perms, mode=mode,
                  window=default_window(cfg, provider, base_url, args), debug=args.debug,
                  block_shell_delete=not cfg.get("allow_shell_delete", False))
    if args.prompt:
        agent.run_turn(args.prompt)
    else:
        repl(agent)


if __name__ == "__main__":
    main()
