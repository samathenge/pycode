"""Error descriptions and the /test provider check."""
import re

from . import keyguard
from . import tools as T
from . import ui


def redact(text):
    """Without keys or image data: some servers quote the request back in their error."""
    text = keyguard.redact(text)
    text = re.sub(r"(data:image/[\w.+-]+;base64,)[A-Za-z0-9+/=\\]+", r"\1<omitted>", text)
    return re.sub(r"[A-Za-z0-9+/\\]{500,}={0,2}", "<long data omitted>", text)


def describe_error(e):
    """Error text plus whatever the server actually said."""
    msg = redact(f"{type(e).__name__}: {e}")
    resp = getattr(e, "response", None)
    if resp is not None:
        body = None
        try:
            body = redact((resp.text or "").strip())    # redacted before it is cut to 800 characters
        except Exception:
            pass
        if body and body not in msg:
            msg += f"\nServer response: {body[:800]}"
        elif body == "":
            msg += "\nServer response: (empty body)"
    return msg


def run_checks(agent):
    """Try the request shapes the agent relies on, so you can see what a provider supports."""
    c = ui.console
    schemas = T.schemas()
    checks = [
        ("plain request", dict(stream=False)),
        ("streaming", dict(stream=True)),
        ("tool calling", dict(stream=False, tools=schemas)),
        ("streaming + tools", dict(stream=True, tools=schemas)),
        ("streaming usage", dict(stream=True, stream_options={"include_usage": True})),
    ]
    k = agent.api_key
    shown = "NONE (no key is being sent)" if not k or k == "none" else f"set, {len(k)} characters, ends in ...{k[-4:]}"
    c.print(f"Testing {agent.base_url}  model {agent.model}  key: {shown}", markup=False, highlight=False)
    results = {}
    for name, kw in checks:
        try:
            r = agent.client.chat.completions.create(
                model=agent.model, messages=[{"role": "user", "content": "Say OK."}], **kw)
            if kw["stream"]:
                for _ in r:
                    pass
            results[name] = None
            c.print(f"{name:<20}ok", markup=False, highlight=False)
        except Exception as e:
            results[name] = describe_error(e)
            c.print(f"{name:<20}FAILED\n    " + results[name].replace("\n", "\n    "), markup=False, highlight=False)
    if results["plain request"]:
        c.print("[yellow]Even a plain request fails: check the base URL, model name and API key (/models, /custom).[/]")
    elif results["streaming + tools"]:
        if results["tool calling"]:
            c.print("[yellow]This model/provider rejects tool calling, which pycode needs. Try a different model (/models).[/]")
        elif results["streaming"]:
            c.print("[yellow]This provider rejects streaming. Tell me and I'll add a non-streaming mode.[/]")
        else:
            c.print("[yellow]Tools and streaming work separately but not together.[/]")
    else:
        c.print("[green]Everything pycode needs is supported.[/]")
    if results["streaming usage"]:
        c.print("[dim]Note: this provider doesn't report token usage while streaming; pycode will estimate context size instead.[/]")
