"""Structured execution state: the objective, decisions, changed files and open errors of the work in progress.

A free-text summary of the conversation can lose *why* work was done; this keeps the machine-readable core
and puts it back after every compaction, and it is saved with the session. Bounded on purpose: each list
keeps only its newest entries, so the state can never grow into a context problem of its own.
"""

MAX_OBJECTIVE = 300
MAX_ITEM = 200
MAX_DECISIONS = 8
MAX_FILES = 20
MAX_ERRORS = 5
MAX_NEXT = 300

WRITE_TOOLS = ("write_file", "edit_file")
NOTE_TOOLS = ("todo_write", "exit_plan_mode", "skill")
READ_TOOLS = ("read_file", "grep", "glob", "list_dir")


def new(objective=""):
    return {"objective": clean(objective, MAX_OBJECTIVE), "decisions": [], "modified_files": [], "errors": [], "next_action": None}


def clean(text, limit):
    return " ".join(str(text or "").split())[:limit]


def _add(items, text, limit, max_items):
    text = clean(text, limit)
    if not text:
        return
    if text in items:
        items.remove(text)
    items.append(text)
    del items[:-max_items]


def _path(args):
    return args.get("path") or args.get("file_path") or ""


def note_tool(state, name, args, result):
    """Record one tool call and its result. Read-only tools are left out: their results are already in the history."""
    if not isinstance(state, dict) or not isinstance(args, dict):
        return state
    ok = not str(result or "").startswith("Error")
    if name in WRITE_TOOLS:
        if ok:
            _add(state["modified_files"], _path(args), MAX_ITEM, MAX_FILES)
    elif name == "bash":
        first = str(result or "").split("\n", 1)[0]
        failed = not ok or (first.startswith("exit code ") and first != "exit code 0") or "timed out" in first
        if failed:
            tail = str(result or "").split("\n", 1)[1] if "\n" in str(result or "") else ""
            _add(state["errors"], f"bash {clean(args.get('command'), 80)}: {clean(first + ' ' + tail, MAX_ITEM)}", MAX_ITEM, MAX_ERRORS)
    elif name == "task":
        _add(state["decisions"], f"subagent {clean(args.get('description') or args.get('agent'), 60)}: {clean(result, 120)}",
             MAX_ITEM, MAX_DECISIONS)
    elif name in NOTE_TOOLS:
        _add(state["decisions"], f"{name}: {clean(result, MAX_ITEM)}", MAX_ITEM, MAX_DECISIONS)
    return state


def note_decision(state, text):
    if isinstance(state, dict):
        _add(state["decisions"], text, MAX_ITEM, MAX_DECISIONS)
    return state


def set_next(state, text):
    if isinstance(state, dict):
        state["next_action"] = clean(text, MAX_NEXT) or None
    return state


def render(state, max_files=8, max_decisions=4):
    """A short block for the model, or '' when there is nothing worth saying."""
    if not isinstance(state, dict):
        return ""
    lines = []
    if state.get("objective"):
        lines.append(f"Objective: {state['objective']}")
    files = state.get("modified_files") or []
    if files:
        shown = ", ".join(files[-max_files:])
        lines.append(f"Files changed: {shown}" + (f" (+{len(files) - max_files} earlier)" if len(files) > max_files else ""))
    dec = state.get("decisions") or []
    if dec:
        lines.append("Decisions and notes:")
        lines += [f"- {d}" for d in dec[-max_decisions:]]
    errs = state.get("errors") or []
    if errs:
        lines.append("Unresolved errors:")
        lines += [f"- {e}" for e in errs[-3:]]
    if state.get("next_action"):
        lines.append(f"Next action: {state['next_action']}")
    if len(lines) <= 1:
        return ""
    return "[Execution state, kept across compaction]\n" + "\n".join(lines)


def normalize(data):
    """A saved or partial dict made valid (unknown keys dropped, types checked). Always returns a usable state."""
    if not isinstance(data, dict):
        return new()

    def strs(key, limit, max_items):
        val = data.get(key)
        out = []
        for item in val if isinstance(val, list) else []:
            _add(out, item, limit, max_items)
        return out
    return {"objective": clean(data.get("objective"), MAX_OBJECTIVE),
            "decisions": strs("decisions", MAX_ITEM, MAX_DECISIONS),
            "modified_files": strs("modified_files", MAX_ITEM, MAX_FILES),
            "errors": strs("errors", MAX_ITEM, MAX_ERRORS),
            "next_action": clean(data.get("next_action"), MAX_NEXT) or None}
