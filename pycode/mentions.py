"""@file references: `@src/app.py` or `@"my folder/a b.txt"` in a prompt is replaced by the file's
contents appended to the message, and the file counts as read for read-before-edit.

Unknown paths are left exactly as typed. A warning is shown unless the token doesn't look like a
path at all (a bare `@property` or `@someone` is silently ignored).
"""
import re

from . import textio
from .errors import ToolError
from .tools import t_list_dir

MAX_FILES = 5
MAX_CHARS = 20_000          # per file
MAX_BYTES = 5_000_000       # files bigger than this are not read at all
_TRAILING = ".,;:!?)]}>'\""

# `@` must not follow a word character or path character, so emails (a@b.com) and `x/@y` are ignored.
_MENTION = re.compile(r"(?<![\w@/\\.\-])@(?:\"([^\"\n]+)\"|'([^'\n]+)'|([^\s\"']+))")


def find_mentions(text):
    """[(match, token, quoted)] in order of appearance."""
    out = []
    for m in _MENTION.finditer(text):
        quoted = m.group(1) is not None or m.group(2) is not None
        out.append((m, m.group(1) or m.group(2) or m.group(3), quoted))
    return out


def _resolve(ws, token, quoted):
    """Return (path, token_used) for an existing file/folder inside the workspace, else (None, error or None)."""
    candidates = [token]
    if not quoted:
        stripped = token.rstrip(_TRAILING)
        if stripped and stripped != token:
            candidates.append(stripped)
    err = None
    for cand in candidates:
        try:
            p = ws.safe_path(cand)
        except ToolError as e:
            err = str(e)
            continue
        except OSError:
            continue
        if p.exists():
            return p, cand
    return None, err


def _looks_like_path(token, quoted):
    return quoted or any(ch in token for ch in "/\\.")


def expand(ws, text):
    """Return (new_text, warnings). new_text is `text` plus a block with the referenced files."""
    mentions = find_mentions(text)
    if not mentions:
        return text, []
    warnings, blocks, seen = [], [], set()
    for _m, token, quoted in mentions:
        p, used = _resolve(ws, token, quoted)
        if p is None:
            if used:                                   # a real error, e.g. outside the project
                warnings.append(f"@{token}: {used}. Left as typed.")
            elif _looks_like_path(token, quoted):
                warnings.append(f"@{token}: no such file or folder. Left as typed.")
            continue
        if p in seen:
            continue
        seen.add(p)
        if len(blocks) >= MAX_FILES:
            warnings.append(f"@{used}: only the first {MAX_FILES} references are expanded; ask the model to read_file it.")
            continue
        name = ws.rel(p)
        if p.is_dir():
            try:
                listing = t_list_dir(ws, name)
            except ToolError as e:
                warnings.append(f"@{used}: {e}")
                continue
            blocks.append(f"--- {name}/ (directory listing) ---\n{listing}\n--- end {name}/ ---")
            continue
        try:
            if p.stat().st_size > MAX_BYTES:
                warnings.append(f"@{used}: file is larger than {MAX_BYTES // 1_000_000} MB; not included. Ask the model to read_file parts of it.")
                continue
            tf = textio.read(p)
            body = tf.text
            enc_note = f"; file encoding: {tf.enc.label}, preserved when you edit" if tf.enc.label else ""
        except OSError as e:
            warnings.append(f"@{used}: could not read ({type(e).__name__}).")
            continue
        except ToolError as e:
            warnings.append(f"@{used}: {e}; not included.")
            continue
        truncated = len(body) > MAX_CHARS
        if truncated:
            cut = body[:MAX_CHARS]
            body = cut[: cut.rfind("\n")] if "\n" in cut else cut
            lines = body.count("\n") + 1
            head = f"--- {name} (TRUNCATED: first {len(body):,} characters, about {lines} lines{enc_note}; use read_file for the rest) ---"
            warnings.append(f"@{used}: file is large; only the first {MAX_CHARS:,} characters were included.")
        else:
            ws.mark_known(p)           # the model has seen the whole file, so it may edit it without read_file
            head = f"--- {name} ({body.count(chr(10)) + (0 if body.endswith(chr(10)) or not body else 1)} lines{enc_note}) ---"
        blocks.append(f"{head}\n{body.rstrip(chr(10))}\n--- end {name} ---")
    if not blocks:
        return text, warnings
    note = "[Files referenced with @ in the message above; their contents were inlined by pycode]"
    return text + "\n\n" + note + "\n" + "\n\n".join(blocks), warnings
