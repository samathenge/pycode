"""The model's to-do list: `todo_write` replaces the whole list; /todos shows it.

The list lives on the Workspace (ws.todos) so it can be saved with the session and restored.

Each item is {content, status}; it may also carry a short `id` and `depends_on` (a list of ids).
An item whose dependencies are not all completed is blocked: shown as [~] and reported by
`blocked_by()`, even if its stored status says pending. Lists saved before ids/dependencies
existed still load unchanged.
"""
import json
import re

from rich.text import Text

from . import ui
from .errors import ToolError

STATUSES = ("pending", "in_progress", "completed", "blocked")
MARK = {"pending": "[ ]", "in_progress": "[>]", "completed": "[x]", "blocked": "[~]"}
_STYLE = {"pending": "", "in_progress": "bold yellow", "completed": "dim green", "blocked": "bold red"}
MAX_ITEMS = 50
MAX_CONTENT = 200
MAX_ID = 32
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _clean_id(value):
    return str(value).strip() if value is not None else ""


def normalize(todos):
    """Validate and clean a list of {content, status[, id, depends_on]}. Raises ToolError the model can act on."""
    if isinstance(todos, str):
        try:
            todos = json.loads(todos)
        except ValueError:
            raise ToolError("todos must be a JSON array of {content, status} objects.")
    if not isinstance(todos, list):
        raise ToolError("todos must be an array of {content, status} objects.")
    if len(todos) > MAX_ITEMS:
        raise ToolError(f"Too many items ({len(todos)}); keep the list to {MAX_ITEMS} or fewer.")
    out, seen = [], {}
    for i, item in enumerate(todos, 1):
        if not isinstance(item, dict):
            raise ToolError(f"Item {i} is not an object; each item needs content and status.")
        content = " ".join(str(item.get("content", "")).split())
        if not content:
            raise ToolError(f"Item {i} has no content.")
        status = str(item.get("status", "pending")).strip().lower().replace(" ", "_").replace("-", "_")
        if status not in STATUSES:
            raise ToolError(f"Item {i} has status {item.get('status')!r}; use one of: {', '.join(STATUSES)}.")
        tid = _clean_id(item.get("id"))
        if tid:
            if len(tid) > MAX_ID or not _ID_RE.match(tid):
                raise ToolError(f"Item {i} has id {tid!r}; ids are 1-{MAX_ID} letters, digits, '.', '_' or '-'.")
            if tid in seen:
                raise ToolError(f"Item {i} reuses id {tid!r} (item {seen[tid]} already has it); ids must be unique.")
            seen[tid] = i
        deps = item.get("depends_on") or []
        if isinstance(deps, str):
            deps = [deps]
        if not isinstance(deps, list):
            raise ToolError(f"Item {i}: depends_on must be a list of ids.")
        deps = [_clean_id(d) for d in deps if _clean_id(d)]
        if deps and not tid:
            raise ToolError(f"Item {i} has depends_on but no id; give it an id so other items can refer to it.")
        if tid and tid in deps:
            raise ToolError(f"Item {i} ({tid}) depends on itself.")
        entry = {"content": content[:MAX_CONTENT], "status": status}
        if tid:
            entry["id"] = tid
            if deps:
                entry["depends_on"] = list(dict.fromkeys(deps))
        out.append(entry)
    for i, entry in enumerate(out, 1):
        for dep in entry.get("depends_on", []):
            if dep not in seen:
                raise ToolError(f"Item {i} ({entry['id']}) depends on {dep!r}, which is not an id in this list.")
    _check_cycles(out)
    for i, entry in enumerate(out, 1):
        waiting = blocked_by(out, entry)
        if waiting and entry["status"] in ("completed", "in_progress"):
            raise ToolError(f"Item {i} ({entry['id']}) is {entry['status']} but is still blocked by: {', '.join(waiting)}.")
    return out


def _check_cycles(todos):
    by_id = {t["id"]: t for t in todos if t.get("id")}

    def walk(tid, stack):
        if tid in stack:
            raise ToolError(f"Dependency cycle: {' -> '.join(stack[stack.index(tid):] + [tid])}.")
        for dep in by_id[tid].get("depends_on", []):
            walk(dep, stack + [tid])

    for tid in by_id:
        walk(tid, [])


def blocked_by(todos, item):
    """Ids of this item's dependencies that are not completed (empty when it is free to start)."""
    deps = item.get("depends_on") or []
    if not deps:
        return []
    done = {t["id"] for t in todos if t.get("id") and t["status"] == "completed"}
    return [d for d in deps if d not in done]


def is_blocked(todos, item):
    return item["status"] == "blocked" or bool(blocked_by(todos, item))


def effective(todos, item):
    """The status to show: blocked when a dependency is not completed."""
    return "blocked" if is_blocked(todos, item) else item["status"]


def counts(todos):
    n = {s: 0 for s in STATUSES}
    for t in todos:
        n[effective(todos, t)] += 1
    return n


def _label(t):
    return f"{t['id']}: {t['content']}" if t.get("id") else t["content"]


def render(todos):
    """Print the list as a compact checklist. Uses Text objects so brackets in items can't be eaten by Rich markup."""
    c = ui.console
    if not todos:
        c.print("(no to-dos)", style="dim", markup=False, highlight=False)
        return
    n = counts(todos)
    c.print(Text(f"To-do ({n['completed']}/{len(todos)} done)", style="bold"))
    for t in todos:
        status = effective(todos, t)
        extra = ""
        if status == "blocked":
            waiting = blocked_by(todos, t)
            extra = f"  (blocked by {', '.join(waiting)})" if waiting else "  (blocked)"
        c.print(Text(f"  {MARK[status]} {_label(t)}{extra}", style=_STYLE[status]))


def t_todo_write(ws, todos):
    """Replace the to-do list. Returns a factual summary for the model."""
    ws.todos = normalize(todos)
    render(ws.todos)
    n = counts(ws.todos)
    if not ws.todos:
        return "To-do list cleared."
    msg = (f"To-do list updated: {len(ws.todos)} item(s): {n['completed']} completed, "
           f"{n['in_progress']} in progress, {n['pending']} pending, {n['blocked']} blocked.")
    ready = [t for t in ws.todos if effective(ws.todos, t) == "pending"]
    if n["blocked"]:
        msg += " Blocked: " + "; ".join(
            f"{t['id'] or t['content'][:30]} waits on {', '.join(blocked_by(ws.todos, t)) or '?'}"
            for t in ws.todos if effective(ws.todos, t) == "blocked") + "."
    if n["in_progress"] == 0 and ready:
        msg += f" Next ready: {ready[0].get('id') or ready[0]['content'][:60]}."
    if n["in_progress"] > 1:
        msg += " Note: more than one item is in progress; keep a single item in progress at a time."
    return msg
