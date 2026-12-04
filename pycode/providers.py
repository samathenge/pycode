"""Providers, API keys and the OpenAI-compatible client."""
import getpass
import os
import re
import sys
from urllib.parse import urlparse

from openai import OpenAI

from . import config, ui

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


def clean_key(key):
    """Remove whitespace, terminal paste markers and control characters from a pasted key."""
    if not key:
        return key
    key = re.sub(r"\x1b\[[0-9;]*[~A-Za-z]", "", key)
    return "".join(ch for ch in key if ch.isprintable() and not ch.isspace())


def is_local_url(url):
    return (urlparse(url).hostname or "") in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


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
                ui.console.print("\n".join(lines), markup=False, highlight=False, style="dim")

            def on_response(resp):
                lines = [f"<< {resp.status_code} {resp.reason_phrase}"]
                lines += [f"   {k}: {v}" for k, v in resp.headers.items()]
                ui.console.print("\n".join(lines), markup=False, highlight=False, style="dim")

            kwargs["http_client"] = DefaultHttpxClient(event_hooks={"request": [on_request], "response": [on_response]})
        except Exception as e:
            ui.console.print(f"[yellow]Debug logging unavailable: {ui.escape(str(e))}[/]")
    return OpenAI(api_key=api_key or "not-needed", base_url=base_url, max_retries=5, timeout=300.0, **kwargs)


def save_key(provider, key):
    save_provider(provider, api_key=key)


def save_provider(provider, make_default=False, **fields):
    """Store provider settings in the config file, readable only by the current user."""
    cfg = config.load_config()
    cfg.setdefault("providers", {}).setdefault(provider, {}).update(fields)
    if make_default:
        cfg["provider"] = provider
    else:
        cfg.setdefault("provider", provider)
    config.write_config(cfg)


def prompt_for_key(provider):
    """Ask for an API key with hidden input. Returns None if there's no terminal."""
    if not sys.stdin.isatty():
        return None
    try:
        key = clean_key(getpass.getpass(f"Enter your {provider} API key (input is hidden): "))
        if not key:
            return None
        save = ui.console.input(rf"Save it to {ui.escape(str(config.CONFIG_PATH))} for next time? (stored as plain text) \[y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelled.")
    if save in ("y", "yes"):
        save_key(provider, key)
        ui.console.print(f"[dim]Saved to {ui.escape(str(config.CONFIG_PATH))}[/]")
    return key


def prompt_custom(model=None, key=None):
    """Ask for the base URL, model name and API key of any OpenAI-compatible provider."""
    if not sys.stdin.isatty():
        sys.exit("Custom provider setup needs a terminal. Pass --base-url, --model and --api-key instead.")
    try:
        ui.console.print("[bold]Custom provider[/] [dim](any OpenAI-compatible API)[/]")
        while True:
            url = ui.console.input("Base URL (e.g. https://api.example.com/v1): ").strip().strip("'\"").rstrip("/")
            if url.startswith(("http://", "https://")):
                break
            ui.console.print("[red]The URL must start with http:// or https://[/]")
        if url.endswith("/chat/completions"):  # people often paste the full endpoint
            url = url[: -len("/chat/completions")]
        while not model:
            model = ui.console.input("Model name (exactly as the provider names it): ").strip()
        if not key:
            key = clean_key(getpass.getpass("API key (input is hidden; leave blank only for servers that need none): "))
            if not key and not is_local_url(url):
                ui.console.print("[yellow]Hosted providers almost always need a key. Paste it now, or press Enter again to continue without one.[/]")
                key = clean_key(getpass.getpass("API key (hidden): "))
            key = key or "none"
        save = ui.console.input(rf"Save these settings as your default in {ui.escape(str(config.CONFIG_PATH))}? (key is stored as plain text) \[y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelled.")
    if save in ("y", "yes"):
        save_provider("custom", make_default=True, base_url=url, model=model, api_key=key)
        ui.console.print("[dim]Saved. pycode will start with this provider from now on.[/]")
    return url, key, model


def pick_provider():
    names = list(PROVIDERS) + ["custom"]
    ui.console.print("[bold]Choose a provider:[/]")
    for i, n in enumerate(names, 1):
        note = "  [dim](enter your own base URL, model and key)[/]" if n == "custom" else ""
        ui.console.print(f"  {i}. {n}{note}")
    while True:
        try:
            ans = ui.console.input("Number or name: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            sys.exit("\nCancelled.")
        if ans.isdigit() and 1 <= int(ans) <= len(names):
            return names[int(ans) - 1]
        if ans in names:
            return ans
        ui.console.print("[red]Not a valid choice.[/]")


def resolve(provider, cfg, args, ask_key=False):
    """Work out (base_url, api_key, model). CLI > env > config > prompt/defaults.
    ask_key=True skips env/config and always prompts for the key."""
    pcfg = cfg.get("providers", {}).get(provider, {})
    default_url, env_var, default_model = PROVIDERS.get(provider, (None, None, None))
    base_url = args.base_url or pcfg.get("base_url") or default_url
    if not base_url:
        if provider == "custom":
            sys.exit("No custom provider saved yet. Use /custom, or start with: pycode --choose")
        sys.exit(f"Unknown provider '{provider}'. Use one of {', '.join(PROVIDERS)}, 'custom', or set base_url in {config.CONFIG_PATH}.")
    needs_key = provider not in ("ollama", "lmstudio") and not is_local_url(base_url)
    key = args.api_key
    if not key and not ask_key:
        key = (os.environ.get(env_var) if env_var else None) or pcfg.get("api_key")
    if not key and needs_key:
        key = prompt_for_key(provider)
        if not key and provider == "custom":
            key = "none"  # some self-hosted servers need no key
        if not key:
            hint = f"set {env_var}" if env_var else f"add providers.{provider}.api_key to {config.CONFIG_PATH}"
            sys.exit(f"No API key for '{provider}'. {hint}, or pass --api-key.")
    model = args.model or pcfg.get("model") or default_model
    if not model:
        sys.exit(f"No model set for '{provider}'. Pass --model or set providers.{provider}.model in {config.CONFIG_PATH}.")
    return base_url, clean_key(key), model
