"""A small YAML-frontmatter reader for command, skill and agent files (no PyYAML dependency).

The first line of the file must be exactly `---`; the block ends at the next line that is `---`. Anything else
(no frontmatter, frontmatter that doesn't start on line 1, a block that is never closed) means "no frontmatter" and the
whole file is the body. Supported values: plain/quoted strings, true/false, integers, inline lists `[a, b]`, block lists
(`- item`), and folded/literal blocks (`>` / `|`). Keys are lower-cased; unknown keys are the caller's to ignore.
"""
import re

_KEY = re.compile(r"^([A-Za-z_][\w\-]*)\s*:\s*(.*)$")


def _scalar(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    low = v.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    return v


def _inline_list(v):
    inner = v.strip()[1:-1]
    items, cur, quote = [], [], None
    for ch in inner:
        if quote:
            if ch == quote:
                quote = None
            else:
                cur.append(ch)
        elif ch in "\"'":
            quote = ch
        elif ch == ",":
            items.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    items.append("".join(cur).strip())
    return [i for i in items if i]


def parse(text):
    """Return (meta dict, body). `text` may carry a BOM and CRLF line endings."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != "---":
        return {}, text
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() in ("---", "...")), None)
    if end is None:
        return {}, text
    meta, key, i = {}, None, 1
    block = lines[1:end]
    while i <= len(block):
        raw = block[i - 1]
        i += 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        m = _KEY.match(raw) if not raw[0].isspace() else None
        if not m:
            continue                                   # indented junk or a malformed line: ignore
        key, val = m.group(1).lower(), m.group(2).strip()
        if val in (">", "|", ">-", "|-"):
            parts = []
            while i <= len(block) and (not block[i - 1].strip() or block[i - 1][0].isspace()):
                parts.append(block[i - 1].strip())
                i += 1
            meta[key] = (" " if val.startswith(">") else "\n").join(p for p in parts if p).strip()
        elif val == "":
            items = []
            while i <= len(block) and (not block[i - 1].strip() or block[i - 1].lstrip().startswith("-") or block[i - 1][0].isspace()):
                s = block[i - 1].strip()
                i += 1
                if s.startswith("-"):
                    items.append(_scalar(s[1:]))
            meta[key] = items if items else ""
        elif val.startswith("[") and val.endswith("]"):
            meta[key] = _inline_list(val)
        else:
            meta[key] = _scalar(val)
    return meta, "\n".join(lines[end + 1:]).lstrip("\n")


def as_list(value):
    """A frontmatter value as a list of strings: a list stays a list, 'a, b' splits on commas, empty -> []."""
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in str(value).split(",") if p.strip()]
