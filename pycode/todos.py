"""The model's to-do list: `todo_write` replaces the whole list; /todos shows it.

The list lives on the Workspace (ws.todos) so it can be saved with the session and restored.
"""
import json

from rich.text import Text

from . import ui
from .errors import ToolError

STATUSES = ("pending", "in_progress", "completed")
MAX_ITEMS = 50
MAX_CONTENT = 200
_MARK = {"pending": "[ ]", "in_progress": "[>]", "completed": "[x]"}
_STYLE = {"pending": "", "in_progress": "bold yellow", "completed": "dim green"}


def normalize(todos):
    """Validate and clean a list of {content, status}. Raises ToolError with a message the model can act on."""
    if isinstance(todos, str):
        try:
            todos = json.loads(todos)
        except ValueError:
            raise ToolError("todos must be a JSON array of {content, status} objects.")
    if not isinstance(todos, list):
        raise ToolError("todos must be an array of {content, status} objects.")
    if len(todos) > MAX_ITEMS:
        raise ToolError(f"Too many items ({len(todos)}); keep the list to {MAX_ITEMS} or fewer.")
    out = []
    for i, item in enumerate(todos, 1):
        if not isinstance(item, dict):
            raise ToolError(f"Item {i} is not an object; each item needs content and status.")
        content = " ".join(str(item.get("content", "")).split())
        if not content:
            raise ToolError(f"Item {i} has no content.")
        status = str(item.get("status", "pending")).strip().lower().replace(" ", "_").replace("-", "_")
        if status not in STATUSES:
            raise ToolError(f"Item {i} has status {item.get('status')!r}; use one of: {', '.join(STATUSES)}.")
        out.append({"content": content[:MAX_CONTENT], "status": status})
    return out


def counts(todos):
    return {s: sum(1 for t in todos if t["status"] == s) for s in STATUSES}


def render(todos):
    """Print the list as a compact checklist. Uses Text objects so brackets in items can't be eaten by Rich markup."""
    c = ui.console
    if not todos:
        c.print("(no to-dos)", style="dim", markup=False, highlight=False)
        return
    n = counts(todos)
    c.print(Text(f"To-do ({n['completed']}/{len(todos)} done)", style="bold"))
    for t in todos:
        c.print(Text(f"  {_MARK[t['status']]} {t['content']}", style=_STYLE[t["status"]]))


def t_todo_write(ws, todos):
    """Replace the to-do list. Returns a factual summary for the model."""
    ws.todos = normalize(todos)
    render(ws.todos)
    n = counts(ws.todos)
    if not ws.todos:
        return "To-do list cleared."
    msg = (f"To-do list updated: {len(ws.todos)} item(s): {n['completed']} completed, "
           f"{n['in_progress']} in progress, {n['pending']} pending.")
    if n["in_progress"] > 1:
        msg += " Note: more than one item is in progress; keep a single item in progress at a time."
    return msg
