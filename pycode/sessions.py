"""Saved sessions: every conversation is written to ~/.pycode/sessions/<project-hash>/<id>.json so
`pycode --continue` / `--resume` (and /resume) can pick it up later.

A session file holds the messages (without the system prompt, which is rebuilt on resume so it
reflects the current memory files and git state), the provider and model names, the working
directory, the to-do list and a short title made from the first prompt (plus, once a model has
named the session, a model-made title and one-line summary). It never holds the API key. Files
are readable only by you.
"""
import hashlib
import os
import threading
import re
import time
import uuid
from pathlib import Path

from . import config, images, keyguard
from .config import write_json_private

KEEP = 30                  # sessions kept per project; older ones are deleted
VERSION = 1
MAX_TITLE = 40             # a title is at most this many characters, plus "..."


# -- titles for the session picker ------------------------------------------------------
# ANSI escapes (CSI, OSC, and the short two-character forms) followed by any other control
# character: a prompt is untrusted text, so nothing that could move the cursor or ring the
# bell may reach the stored title or the picker.
_ANSI = re.compile(r"(?:\x1b\[|\x9b)[0-9;?]*[ -/]*[@-~]"                 # CSI (7-bit and 8-bit forms)
                   r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"  # OSC ... BEL / ST
                   r"|\x1b[@-Z\\-_]")                                   # the short two-character escapes
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")

# Opening words that carry no topic, as whole phrases: the longest match wins, so "good
# morning" goes before "morning" and "hi there" before "hi". Only a prefix is stripped, so a
# prompt that merely starts with "there" or "good" keeps its words.
_GREETINGS = tuple(sorted((
    "good morning", "good afternoon", "good evening", "good night",
    "hi there", "hello there", "hey there",
    "hi everyone", "hello everyone", "hey everyone", "hi all", "hello all", "hey all",
    "hi", "hello", "hey", "heya", "hiya", "yo", "howdy", "greetings", "hola",
    "thanks for", "thank you for", "thanks so much", "thanks a lot", "thanks", "thank you", "thx", "cheers",
    "ok so", "okay so", "ok", "okay", "please",
), key=len, reverse=True))
_GREETING_END = ",.!?;:'\"-"
# Connector words left dangling after a greeting ("thanks for the help" -> "the help" -> "help").
_FILLER = frozenset({"the", "a", "an", "for", "so", "much", "lot", "and", "just", "again", "but", "also"})


def _strip_greetings(text):
    """Drop leading greeting-only phrases ("hello, ", "good morning ", "thanks! ")."""
    stripped = False
    changed = True
    while changed and text:
        changed = False
        low = text.lower()
        for phrase in _GREETINGS:
            if low.startswith(phrase) and (len(text) == len(phrase) or text[len(phrase)] in _GREETING_END or text[len(phrase)].isspace()):
                text = text[len(phrase):].lstrip(_GREETING_END + " \t")
                stripped, changed = True, True
                break
    if stripped:
        words = text.split(" ")
        while len(words) > 1 and words[0].lower().strip(",.!?") in _FILLER:
            words.pop(0)
        text = " ".join(words)
    return text


def _clean_line(text):
    """One line of plain text: ANSI escapes and control characters gone, whitespace collapsed."""
    text = _ANSI.sub("", str(text or ""))
    text = _CONTROL.sub(" ", text)
    return " ".join(text.split())


def make_title(first_prompt, limit=MAX_TITLE):
    """A short title for the session picker, or None when nothing is left after cleaning.

    Local heuristic, no model call: drop leading greeting-only words, keep the first sentence
    or clause, and clamp to `limit` characters (word boundary when possible) plus "...".
    """
    text = _strip_greetings(_clean_line(first_prompt))
    if not text:
        return None
    m = re.search(r"[.!?](?=\s|$)", text)          # first sentence: a dot inside "example.com" does not count
    if m:
        text = text[:m.start()]
    text = text.strip(" ,;:-")
    if not text:
        return None
    return clamp(text, limit)


def clamp(text, limit):
    """`text` cut to `limit` characters plus "...", backtracking to the last space only when the cut
    lands mid-word (the character at `limit` is neither a space nor the end). Idempotent: a text
    already clamped to `limit` is returned unchanged."""
    if len(text) <= limit or (text.endswith("...") and len(text) <= limit + 3):
        return text
    cut = text[:limit]
    if text[limit] != " ":
        space = cut.rfind(" ")
        if space >= limit // 2:
            cut = cut[:space]
    return cut.rstrip(" ,;:-") + "..."


MAX_SUMMARY = 120          # the summary line under a picker entry: one sentence


def _clean_summary(text):
    """A stored or model-made summary made safe: one clean line, at most MAX_SUMMARY + 3 characters, or None.
    Idempotent, so reading back a stored summary never shortens it again."""
    cleaned = _clean_line(text) if isinstance(text, str) else ""
    return cleaned[:MAX_SUMMARY + 3] if cleaned else None


def parse_title_summary(reply):
    """(title, summary) from a model reply of the form "Title: ..." / "Summary: ...".

    Strict: only lines starting with those prefixes count (case-insensitive), each is sanitized
    with _clean_line and clamped; a missing, empty or unusable line gives None. Never raises."""
    title = summary = None
    for raw in str(reply or "").splitlines():
        line = _clean_line(raw)
        low = line.lower()
        if title is None and low.startswith("title:"):
            title = clamp(line[len("title:"):].strip(" :,-"), MAX_TITLE) or None
        elif summary is None and low.startswith("summary:"):
            summary = clamp(line[len("summary:"):].strip(" :,-"), MAX_SUMMARY) or None
    return title, summary


def project_hash(root):
    return hashlib.sha1(str(Path(root)).encode()).hexdigest()[:10]


class SessionInfo:
    def __init__(self, path, data):
        self.path = Path(path)
        self.id = self.path.stem
        self.created = data.get("created", 0)
        self.updated = data.get("updated", 0)
        self.first_prompt = data.get("first_prompt", "")
        title = data.get("title")
        self.title = _clean_line(title) if isinstance(title, str) and title.strip() else None
        self.summary = _clean_summary(data.get("summary"))
        self.count = len(data.get("messages", []))
        self.model = data.get("model", "")
        self.provider = data.get("provider", "")
        self.execution_state = data.get("execution_state") if isinstance(data.get("execution_state"), dict) else None

    def label(self):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.updated or self.created))
        prompt = _clean_line(self.first_prompt)
        first = _clean_line(self.title) if self.title else prompt   # old files have no title: first prompt, as before
        first = first if len(first) <= 60 else first[:57] + "..."
        objective = " ".join(str((self.execution_state or {}).get("objective") or "").split())
        repeats = objective and (objective == first or objective == prompt or objective == self.title
                                 or (prompt and objective.startswith(prompt)))
        goal = f"  goal: {objective[:60]}" if objective and not repeats else ""
        return f"{when}  {self.count:>3} msgs  {first or '(no prompt)'}{goal}"

    def detail(self):
        """The model-made summary as one line to print under the entry, or None (label() stays one line)."""
        return self.summary or None


class SessionStore:
    def __init__(self, root, base=None, keep=KEEP):
        self.root = Path(root)
        self.dir = (Path(base) if base else config.CONFIG_DIR / "sessions") / project_hash(root)
        self.keep = keep
        self.lock = threading.RLock()       # a chat is also named from a background thread

    def new_id(self):
        return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]

    def path(self, sid):
        return self.dir / f"{sid}.json"

    # -- writing ------------------------------------------------------------------------
    def save(self, sid, messages, provider, model, todos, first_prompt, created=None, execution_state=None,
             title=None, summary=None):
        """Write the session atomically. `messages` must not include the system prompt.

        `title`/`summary` are the model-made ones (untrusted: sanitized here too); None keeps what
        the file already has, so a later save never drops them, and the heuristic title is the fallback."""
        with self.lock:
            self._save(sid, messages, provider, model, todos, first_prompt, created, execution_state, title, summary)

    def set_names(self, sid, title=None, summary=None):
        """Add a model-made title and summary to a session already on disk, leaving the rest alone.
        Does nothing if the session has been deleted or moved in the meantime."""
        title = clamp(_clean_line(title), MAX_TITLE) if isinstance(title, str) else ""
        summary = _clean_summary(summary)
        with self.lock:
            target = self.path(sid)
            data = config.load_json(target)
            if not isinstance(data.get("messages"), list):
                return
            if title:
                data["title"] = title
            if summary:
                data["summary"] = summary
            tmp = target.with_suffix(".tmp")
            write_json_private(tmp, keyguard.redact_obj(data))
            os.replace(tmp, target)

    def _save(self, sid, messages, provider, model, todos, first_prompt, created, execution_state, title, summary):
        title = clamp(_clean_line(title), MAX_TITLE) or None if isinstance(title, str) else None
        summary = _clean_summary(summary)
        first_prompt = keyguard.redact(first_prompt or "")       # before a title is cut from it
        previous = config.load_json(self.path(sid))
        if title is None and isinstance(previous.get("title"), str) and previous["title"].strip():
            title = _clean_line(previous["title"]) or None
        if summary is None:
            summary = _clean_summary(previous.get("summary"))
        data = {"version": VERSION, "id": sid, "created": created or time.time(), "updated": time.time(),
                "cwd": str(self.root), "provider": provider, "model": model, "first_prompt": first_prompt,
                "title": title or make_title(first_prompt), "todos": todos,
                "messages": images.strip_for_save(messages)}
        if summary:
            data["summary"] = summary
        if execution_state:
            data["execution_state"] = execution_state
        target = self.path(sid)
        tmp = target.with_suffix(".tmp")
        write_json_private(tmp, keyguard.redact_obj(data))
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


def pick(infos, input_fn, print_fn, detail_fn=None):
    """Show a numbered list and return the chosen SessionInfo, or None (cancel / no input).

    `detail_fn` prints the summary line under an entry (the dimmed line); without it, `print_fn` is used."""
    if not infos:
        return None
    shown = infos[:20]
    for i, s in enumerate(shown, 1):
        print_fn(f"{i:>2}. {s.label()}")
        detail = s.detail()
        if detail:
            (detail_fn or print_fn)(f"    {detail}")
    try:
        ans = input_fn("Resume which one? (number, Enter to cancel): ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if ans.isdigit() and 1 <= int(ans) <= len(shown):
        return shown[int(ans) - 1]
    return None

