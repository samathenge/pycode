"""Keep API keys out of child processes and out of what is shown, sent to the model or saved.

Two jobs:
- child_env(): the environment for every process pycode starts, without the keys pycode uses. MCP servers are the one
  exception: they already get their own short list (mcp.child_env).
- redact() and friends: replace known key values in text.

This is not a sandbox. A command can still read a key from a file (or the registry) and encode it.
"""
import os
import re

PLACEHOLDER = "[pycode-" + "hidden-key]"      # split, so that this file can be edited by pycode itself
MIN_LEN = 8                                   # shorter values are not keys, and replacing them would garble text

KEY_NAMES = frozenset("""
OPENAI_API_KEY GROQ_API_KEY GEMINI_API_KEY OPENROUTER_API_KEY DEEPSEEK_API_KEY MISTRAL_API_KEY TOGETHER_API_KEY
BRAVE_API_KEY TAVILY_API_KEY GITHUB_TOKEN GH_TOKEN
ANTHROPIC_API_KEY GOOGLE_API_KEY GOOGLE_GENERATIVE_AI_API_KEY AZURE_OPENAI_API_KEY OPENAI_ADMIN_KEY XAI_API_KEY
COHERE_API_KEY PERPLEXITY_API_KEY FIREWORKS_API_KEY CEREBRAS_API_KEY TOGETHERAI_API_KEY HF_TOKEN HUGGINGFACEHUB_API_TOKEN
""".split())
_SECRET_SUFFIX = ("_API_KEY", "_TOKEN", "_SECRET")      # other people's secrets: redacted, but still passed on

_keys = set()           # pycode's own keys seen so far: from the config file, --api-key and the key prompt


def register(*values):
    for v in values:
        if isinstance(v, str) and len(v.strip()) >= MIN_LEN:
            _keys.add(v.strip())


def register_config(data):
    """Every "api_key" at any depth of the user's config.json."""
    if isinstance(data, dict):
        for k, v in data.items():
            if str(k).lower() == "api_key":
                register(v)
            else:
                register_config(v)
    elif isinstance(data, list):
        for v in data:
            register_config(v)


def own_keys():
    """The values of the keys pycode itself uses."""
    out = set(_keys)
    for name, value in os.environ.items():
        if name.upper() in KEY_NAMES and len(value.strip()) >= MIN_LEN:
            out.add(value.strip())
    return out


def secrets():
    """Every value to redact, longest first (so that a key containing another is replaced whole)."""
    out = own_keys()
    for name, value in os.environ.items():
        value = value.strip()
        # a folder or file name in such a variable (SSH_..., a token *file*) is not a secret
        if name.upper().endswith(_SECRET_SUFFIX) and len(value) >= MIN_LEN and not os.path.isabs(value):
            out.add(value)
    return sorted(out, key=len, reverse=True)


# -- child processes ------------------------------------------------------------------------------------------------
_allowed = {}           # read once per run, so that a command that edits the config can't open the door for the next one


def passthrough():
    """Variable names the user lets through: "env_passthrough" in ~/.pycode/config.json. Never a project file."""
    from . import config
    where = str(config.CONFIG_PATH)
    if where not in _allowed:
        names = config.load_config().get("env_passthrough")
        _allowed[where] = {n.strip().upper() for n in names if isinstance(n, str)} if isinstance(names, list) else set()
    return _allowed[where]


def _split(environ):
    allowed, keys = passthrough(), own_keys()
    env, withheld = {}, []
    for name, value in environ.items():
        if name.upper() not in allowed and (name.upper() in KEY_NAMES or any(k in value for k in keys)):
            withheld.append(name)
        else:
            env[name] = value
    return env, withheld


def child_env(**extra):
    env = _split(os.environ)[0]
    env.update(extra)
    return env


def withheld_note(command, output):
    """One line for a failed command that names a variable pycode did not pass on, else "". The name has to appear in the
    command or in its output; we can't know that this is why it failed, so the line doesn't claim it."""
    text = f"{command}\n{output}"
    named = sorted(n for n in _split(os.environ)[1]
                   if re.search(r"(?<![A-Za-z0-9_])" + re.escape(n) + r"(?![A-Za-z0-9_])", text, re.I))
    if not named:
        return ""
    return (f"[pycode did not pass {', '.join(named)} to this command. If it needs that, the user can add the name to "
            f"\"env_passthrough\" in ~/.pycode/config.json.]")


# -- redaction ------------------------------------------------------------------------------------------------------
def redact(text, keys=None):
    for s in secrets() if keys is None else keys:
        if s in text:
            text = text.replace(s, PLACEHOLDER)
    return text


def redact_obj(obj, keys=None):
    """A copy of JSON-like data with every string redacted. Unchanged parts keep their identity."""
    keys = secrets() if keys is None else keys
    if not keys:
        return obj
    if isinstance(obj, str):
        if obj.startswith("data:"):             # an attached picture
            return obj
        out = redact(obj, keys)
        return obj if out == obj else out
    if isinstance(obj, dict):
        new = {redact_obj(k, keys): redact_obj(v, keys) for k, v in obj.items()}
        return obj if all(a is b for kv, nv in zip(obj.items(), new.items()) for a, b in zip(kv, nv)) else new
    if isinstance(obj, (list, tuple)):
        new = [redact_obj(v, keys) for v in obj]
        return obj if all(a is b for a, b in zip(obj, new)) else new
    return obj


def scrub_messages(messages):
    """Redact a conversation in place: the list stays, changed messages are replaced."""
    keys = secrets()
    if keys:
        for i, m in enumerate(messages):
            messages[i] = redact_obj(m, keys)


class Stream:
    """Redacts text (or bytes) that arrives in pieces. Only an ending that could be the start of a key is held back."""

    def __init__(self, binary=False):
        keys = secrets()
        self.keys = [k.encode("utf-8", "replace") for k in keys] if binary else keys
        self.mark = PLACEHOLDER.encode() if binary else PLACEHOLDER
        self.empty = b"" if binary else ""
        self.buf = self.empty

    def _replace(self, data):
        for k in self.keys:
            data = data.replace(k, self.mark)
        return data

    def feed(self, chunk):
        data = self.buf + chunk
        cut = len(data)
        for k in self.keys:                              # the longest ending that is an unfinished key
            for n in range(min(len(k) - 1, len(data)), 0, -1):
                if data.endswith(k[:n]):
                    cut = min(cut, len(data) - n)
                    break
        moved = True
        while moved:                                     # don't cut through a key that is already complete
            moved = False
            for k in self.keys:
                at = data.find(k, max(0, cut - len(k) + 1))
                if 0 <= at < cut < at + len(k):
                    cut, moved = at, True
        self.buf = data[cut:]
        return self._replace(data[:cut])

    def flush(self):
        out, self.buf = self._replace(self.buf), self.empty
        return out


# -- the placeholder must never reach a file ---------------------------------------------------------------------------
def write_problem(ws, name, args):
    """Why this tool call would put the placeholder where a real value belongs, or ""."""
    why = (f"The text contains {PLACEHOLDER}, which is pycode's stand-in for a key it hides from you; writing it would "
           f"destroy the real value. ")
    if name == "bash":
        return why + "Do not put it in a command." if PLACEHOLDER in str(args.get("command", "")) else ""
    field = {"write_file": "content", "edit_file": "new_string", "notebook_edit": "source"}.get(name)
    if not field:
        return ""
    new = str(args.get(field) or "").count(PLACEHOLDER)
    if not new:
        return ""
    if name == "edit_file":
        old = str(args.get("old_string") or "").count(PLACEHOLDER)
    else:
        try:                                    # a file that really contains this text may keep it
            old = ws.safe_path(str(args.get("path", ""))).read_text(encoding="utf-8", errors="replace").count(PLACEHOLDER)
        except Exception:
            old = 0
    if new <= old:
        return ""
    return why + "Use edit_file on the lines around it, leaving the key's line untouched, or ask the user to edit it."
