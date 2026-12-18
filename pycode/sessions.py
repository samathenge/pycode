"""Saved sessions: every conversation is written to ~/.pycode/sessions/<project-hash>/<id>.json so
`pycode --continue` / `--resume` (and /resume) can pick it up later.

A session file holds the messages (without the system prompt, which is rebuilt on resume so it
reflects the current memory files and git state), the provider and model names, the working
directory and the to-do list. It never holds the API key. Files are readable only by you.
"""
import hashlib
import os
import time
import uuid
from pathlib import Path

from . import config, images
from .config import write_json_private

KEEP = 30                  # sessions kept per project; older ones are deleted
VERSION = 1


def project_hash(root):
    return hashlib.sha1(str(Path(root)).encode()).hexdigest()[:10]


class SessionInfo:
    def __init__(self, path, data):
        self.path = Path(path)
        self.id = self.path.stem
        self.created = data.get("created", 0)
        self.updated = data.get("updated", 0)
        self.first_prompt = data.get("first_prompt", "")
        self.count = len(data.get("messages", []))
        self.model = data.get("model", "")
        self.provider = data.get("provider", "")
        self.execution_state = data.get("execution_state") if isinstance(data.get("execution_state"), dict) else None

    def label(self):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.updated or self.created))
        first = " ".join(str(self.first_prompt).split())
        first = first if len(first) <= 60 else first[:57] + "..."
        objective = " ".join(str((self.execution_state or {}).get("objective") or "").split())
        goal = f"  goal: {objective[:60]}" if objective and objective != first else ""
        return f"{when}  {self.count:>3} msgs  {first or '(no prompt)'}{goal}"


class SessionStore:
    def __init__(self, root, base=None, keep=KEEP):
        self.root = Path(root)
        self.dir = (Path(base) if base else config.CONFIG_DIR / "sessions") / project_hash(root)
        self.keep = keep

    def new_id(self):
        return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]

    def path(self, sid):
        return self.dir / f"{sid}.json"

    # -- writing ------------------------------------------------------------------------
    def save(self, sid, messages, provider, model, todos, first_prompt, created=None, execution_state=None):
        """Write the session atomically. `messages` must not include the system prompt."""
        data = {"version": VERSION, "id": sid, "created": created or time.time(), "updated": time.time(),
                "cwd": str(self.root), "provider": provider, "model": model, "first_prompt": first_prompt,
                "todos": todos, "messages": images.strip_for_save(messages)}
        if execution_state:
            data["execution_state"] = execution_state
        target = self.path(sid)
        tmp = target.with_suffix(".tmp")
        write_json_private(tmp, data)
        os.replace(tmp, target)
        self._prune()

    def _prune(self):
        try:
            files = sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in files[self.keep:]:
                old.unlink()
        except OSError:
            pass

    # -- reading ------------------------------------------------------------------------
    def load(self, sid):
        """The raw session dict, or None if missing or unreadable."""
        data = config.load_json(self.path(sid))
        if not isinstance(data.get("messages"), list):
            return None
        data["messages"] = images.sanitize_loaded(data["messages"])
        return data

    def list(self):
        """SessionInfo for each readable session of this project, newest first."""
        out = []
        for p in self.dir.glob("*.json") if self.dir.is_dir() else []:
            data = config.load_json(p)
            if isinstance(data.get("messages"), list) and data["messages"]:
                out.append(SessionInfo(p, data))
        return sorted(out, key=lambda s: s.updated or s.created, reverse=True)

    def latest(self):
        found = self.list()
        return found[0] if found else None


def pick(infos, input_fn, print_fn):
    """Show a numbered list and return the chosen SessionInfo, or None (cancel / no input)."""
    if not infos:
        return None
    shown = infos[:20]
    for i, s in enumerate(shown, 1):
        print_fn(f"{i:>2}. {s.label()}")
    try:
        ans = input_fn("Resume which one? (number, Enter to cancel): ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if ans.isdigit() and 1 <= int(ans) <= len(shown):
        return shown[int(ans) - 1]
    return None

