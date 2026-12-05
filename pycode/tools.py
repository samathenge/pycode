"""The tools the model can call. Every tool function takes the Workspace first."""
import difflib
import fnmatch
import os
import platform
import re
from pathlib import Path

from . import gitinfo, textio, ui
from . import todos as todolist
from .errors import ToolError
from .ui import escape

MAX_TOOL_OUTPUT = 20_000
BIN_NAME = "Recycle Bin" if platform.system() == "Windows" else "Trash"
SKIP_DIRS = gitinfo.SKIP_DIRS      # one set for both the git and the plain-walk paths


def clip(text, limit=MAX_TOOL_OUTPUT):
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + f"\n... [{len(text) - limit} chars truncated] ...\n" + text[-half:]


# -- reading / searching -----------------------------------------------------------------
def t_read_file(ws, path, offset=1, limit=2000):
    p = ws.safe_path(path)
    if not p.is_file():
        raise ToolError(f"Not a file: {path}")
    tf = textio.read(p)
    text = tf.text
    ws.mark_known(p)
    lines = text.splitlines()
    offset = max(1, int(offset))
    chunk = lines[offset - 1: offset - 1 + int(limit)]
    out = "\n".join(f"{i:>6}\t{l}" for i, l in enumerate(chunk, start=offset))
    if offset - 1 + len(chunk) < len(lines):
        out += f"\n[... {len(lines) - (offset - 1 + len(chunk))} more lines; use offset/limit]"
    out = out or "[empty file]"
    note = textio.describe(tf.enc)
    return f"{note}\n{out}" if note else out


def t_list_dir(ws, path="."):
    p = ws.safe_path(path)
    if not p.is_dir():
        raise ToolError(f"Not a directory: {path}")
    items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    if items:
        ignored = gitinfo.ignored_paths(ws.root, items)
        items = [i for i in items if i not in ignored]
    return "\n".join(f"{i.name}/" if i.is_dir() else i.name for i in items[:500]) or "[empty]"


def _walk(base):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            yield Path(dirpath) / f


def iter_files(ws, base):
    """Files under base. In a git repository: tracked and untracked-but-not-ignored files (so .gitignore is
    respected); otherwise a plain walk that skips SKIP_DIRS."""
    found = gitinfo.list_files(ws.root, base)
    if found is not None:
        return found
    return _walk(base)


def t_glob(ws, pattern):
    pats = {pattern}
    if pattern.startswith("**/"):
        pats.add(pattern[3:])
    matches = []
    for f in iter_files(ws, ws.root):
        rel = f.relative_to(ws.root).as_posix()
        if any(fnmatch.fnmatch(rel, x) or fnmatch.fnmatch(f.name, x) for x in pats):
            matches.append(rel)
    return "\n".join(sorted(matches)[:500]) or "No matches"


def t_grep(ws, pattern, path=".", glob=None):
    try:
        rx = re.compile(pattern)
    except re.error as e:
        raise ToolError(f"Bad regex: {e}")
    base = ws.safe_path(path)
    files = [base] if base.is_file() else iter_files(ws, base)
    out = []
    for f in files:
        if glob and not fnmatch.fnmatch(f.name, glob):
            continue
        try:
            for n, line in enumerate(textio.decode_bytes(f.read_bytes())[0].splitlines(), 1):
                if rx.search(line):
                    out.append(f"{ws.rel(f)}:{n}: {line.strip()[:200]}")
                    if len(out) >= 300:
                        return "\n".join(out) + "\n[truncated at 300 matches]"
        except (ToolError, OSError):      # real binaries and unreadable files are skipped; UTF-16/BOM/cp1252 text is searched
            continue
    return "\n".join(out) or "No matches"


# -- writing ----------------------------------------------------------------------------
def compute_write(ws, path, content):
    """Validate a write and return (path, old_text, new_text, layout); layout is (eol, encoding) of the existing file."""
    p = ws.safe_path(path)
    if p.is_dir():
        raise ToolError(f"{path} is a directory")
    if p.exists():
        ws.require_fresh(p, "overwrite")
        old, eol, enc = textio.read(p)
    else:
        old, eol, enc = "", "\n", textio.UTF8
    new = content.replace("\r\n", "\n")
    textio.encode(new, enc, eol)       # fail now (before asking for approval) if the file's encoding can't hold the text
    return p, old, new, (eol, enc)


def compute_edit(ws, path, old_string, new_string, replace_all=False):
    p = ws.safe_path(path)
    if not p.is_file():
        if old_string == "":
            textio.encode(new_string)
            return p, "", new_string, ("\n", textio.UTF8)
        raise ToolError(f"File not found: {path}")
    if old_string == "":
        raise ToolError("old_string is empty; use write_file to replace a whole file")
    ws.require_fresh(p, "edit")
    old, eol, enc = textio.read(p)
    old_string = old_string.replace("\r\n", "\n")
    new_string = new_string.replace("\r\n", "\n")
    if old_string == new_string:
        raise ToolError("old_string and new_string are identical; nothing to change")
    count = old.count(old_string)
    if count == 0:
        raise ToolError("old_string not found. It must match exactly, including whitespace. Re-read the file.")
    if count > 1 and not replace_all:
        raise ToolError(f"old_string matches {count} places. Add more context to make it unique, or set replace_all.")
    new = old.replace(old_string, new_string) if replace_all else old.replace(old_string, new_string, 1)
    textio.encode(new, enc, eol)       # same early check as write_file
    return p, old, new, (eol, enc)


def _commit(ws, p, new, layout):
    eol, enc = layout
    data = textio.encode(new, enc, eol)     # may raise ToolError: nothing has been touched yet
    ws.checkpoints.record(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    ws.mark_known(p)


def t_write_file(ws, path, content):
    p, old, new, layout = compute_write(ws, path, content)
    _commit(ws, p, new, layout)
    return f"Wrote {len(new.splitlines())} lines to {path}"


def t_edit_file(ws, path, old_string, new_string, replace_all=False):
    p, old, new, layout = compute_edit(ws, path, old_string, new_string, replace_all)
    _commit(ws, p, new, layout)
    return f"Edited {path}"


def t_delete_file(ws, path):
    """Move a file or folder to the Recycle Bin / Trash. Never deletes permanently."""
    p = ws.safe_path(path)
    if p == ws.root:
        raise ToolError("Refusing to delete the project folder itself.")
    if not p.exists():
        raise ToolError(f"Not found: {path}")
    try:
        from send2trash import send2trash
    except ImportError:
        raise ToolError("Safe delete needs the 'send2trash' package (python -m pip install send2trash). Nothing was deleted.")
    kind = "folder" if p.is_dir() else "file"
    try:
        send2trash(str(p))
    except Exception as e:
        raise ToolError(f"Could not move {path} to the {BIN_NAME} ({type(e).__name__}: {e}). Nothing was deleted.")
    if p.exists():
        raise ToolError(f"{path} is still there after the move, so it was NOT deleted.")
    ws.forget(p)
    return f"Moved {kind} {path} to the {BIN_NAME}. It can be restored from there."


# -- shell ------------------------------------------------------------------------------
def t_bash(ws, command, timeout=120, background=False):
    sh = ws.shell
    if background:
        jid = sh.start_background(command)
        return (f"Started background job {jid}. Use bash_output with job_id '{jid}' to read its output "
                f"and bash_kill to stop it.")
    timeout = max(1, min(int(timeout), 600))
    rc, out, timed_out, note = sh.run(command, timeout=timeout, on_line=ws.on_output)
    parts = []
    if timed_out:
        parts.append(f"Command timed out after {timeout}s and was killed. "
                     f"For long-running or never-ending commands (servers, watchers) use background=true.")
    elif sh.spec.reports_exit_code:
        parts.append(f"exit code {rc}")
    else:
        parts.append("exit code unknown (cmd.exe does not report it reliably)")
    if out.strip():
        parts.append(out)
    if note:
        parts.append(note)
    parts.append(f"[shell: {sh.spec.label}; cwd: {sh.cwd_label()}]")
    return "\n".join(parts)


def t_bash_output(ws, job_id):
    status, out = ws.shell.output(job_id)
    return f"[job {job_id}: {status}]\n" + (out if out.strip() else "(no new output)")


def t_bash_kill(ws, job_id):
    return f"Job {job_id}: {ws.shell.kill(job_id)}"


def t_todo_write(ws, todos):
    return todolist.t_todo_write(ws, todos)


def t_exit_plan_mode(ws, plan):
    return "Plan submitted."   # the agent intercepts this call


# -- BIN-style delete detection for shell commands -----------------------------------------
_DELETE_RE = re.compile(
    r"(?<![\w.\\/-])(rm|rmdir|del|erase|rd|unlink|shred|ri|remove-item)(?=\s|$)"
    r"|\bshutil\.rmtree\b|\bos\.(remove|unlink|rmdir|removedirs)\b|\.unlink\(|\brmtree\b"
    r"|\s-delete\b|\bgit\s+clean\b",
    re.IGNORECASE,
)


def looks_like_delete(command):
    return bool(_DELETE_RE.search(command or ""))


# -- registry -----------------------------------------------------------------------------
def _fn(name, desc, props, required):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": required}}}


S = {"type": "string"}
TOOLS = {
    "read_file": (t_read_file, _fn("read_file", "Read a text file with line numbers. You must read a file before editing or overwriting it.",
                  {"path": S, "offset": {"type": "integer", "description": "1-based start line"},
                   "limit": {"type": "integer", "description": "max lines (default 2000)"}}, ["path"])),
    "write_file": (t_write_file, _fn("write_file", "Create a file or fully overwrite one. An existing file must have been read first.",
                   {"path": S, "content": S}, ["path", "content"])),
    "edit_file": (t_edit_file, _fn("edit_file", "Replace an exact string in a file. old_string must be unique unless replace_all is true. The file must have been read first.",
                  {"path": S, "old_string": S, "new_string": S, "replace_all": {"type": "boolean"}},
                  ["path", "old_string", "new_string"])),
    "list_dir": (t_list_dir, _fn("list_dir", "List files in a directory.", {"path": S}, [])),
    "glob": (t_glob, _fn("glob", "Find files by glob pattern, e.g. '**/*.py' or '*.md'.", {"pattern": S}, ["pattern"])),
    "grep": (t_grep, _fn("grep", "Regex search file contents.",
             {"pattern": S, "path": S, "glob": {"type": "string", "description": "filename filter, e.g. *.py"}}, ["pattern"])),
    "bash": (t_bash, _fn("bash", "Run a shell command in the project directory. The working directory persists between calls; environment variables do not. "
             "Use background=true for servers/watchers. Do not use it to delete files; use delete_file.",
             {"command": S, "timeout": {"type": "integer", "description": "seconds, default 120, max 600"},
              "background": {"type": "boolean", "description": "run without waiting; read output with bash_output"}}, ["command"])),
    "bash_output": (t_bash_output, _fn("bash_output", "Read new output from a background job started with bash(background=true).",
                    {"job_id": S}, ["job_id"])),
    "bash_kill": (t_bash_kill, _fn("bash_kill", "Stop a background job.", {"job_id": S}, ["job_id"])),
    "delete_file": (t_delete_file, _fn("delete_file", f"Delete a file or folder by moving it to the {BIN_NAME} so it can be restored. Always use this instead of rm/del/Remove-Item.",
                    {"path": S}, ["path"])),
    "todo_write": (t_todo_write, _fn("todo_write",
                   "Create or update your to-do list for the current task. Send the FULL list every time: a list of "
                   "{content, status} with status pending, in_progress or completed. Use it for tasks with 3 or more steps; "
                   "keep one item in_progress; mark an item completed only when it is really done.",
                   {"todos": {"type": "array", "description": "the complete list",
                              "items": {"type": "object",
                                        "properties": {"content": S, "status": {"type": "string", "enum": list(todolist.STATUSES)}},
                                        "required": ["content", "status"]}}}, ["todos"])),
    "exit_plan_mode": (t_exit_plan_mode, _fn("exit_plan_mode", "Plan mode only: present your finished plan to the user for approval. Call this when you have finished researching.",
                       {"plan": {"type": "string", "description": "the plan, in markdown"}}, ["plan"])),
}
READONLY = {"read_file", "list_dir", "glob", "grep", "bash_output", "todo_write"}   # todo_write only changes in-memory state
PLAN_TOOLS = READONLY | {"exit_plan_mode"}
NEEDS_APPROVAL = {"write_file", "edit_file", "bash", "delete_file"}


def schemas(names=None):
    return [v[1] for k, v in TOOLS.items() if names is None or k in names]


def precheck(ws, name, args):
    """Raise ToolError if a write/edit can't work, before bothering the user for approval."""
    if name == "write_file":
        compute_write(ws, args["path"], args["content"])
    elif name == "edit_file":
        compute_edit(ws, args["path"], args["old_string"], args["new_string"], args.get("replace_all", False))


def preview(ws, name, args):
    """Show the user what a risky tool call is about to do."""
    from rich.panel import Panel
    from rich.syntax import Syntax
    c = ui.console
    if name == "bash":
        c.print(Panel(Syntax(args.get("command", ""), "bash", word_wrap=True),
                      title="bash" + (" (background)" if args.get("background") else ""), border_style="yellow"))
        return
    if name == "delete_file":
        try:
            p = ws.safe_path(args["path"])
            what = f"folder ({sum(len(f) for _, _, f in os.walk(p))} files inside)" if p.is_dir() else "file"
        except (ToolError, KeyError):
            return
        c.print(Panel(f"Move {what} to the {BIN_NAME}:\n{escape(str(args['path']))}", title="delete_file", border_style="red"))
        return
    try:
        if name == "write_file":
            p, old, new, _ = compute_write(ws, args["path"], args["content"])
        else:
            p, old, new, _ = compute_edit(ws, args["path"], args["old_string"], args["new_string"], args.get("replace_all", False))
    except (ToolError, KeyError):
        return
    diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        f"a/{args['path']}", f"b/{args['path']}", n=2))
    c.print(Panel(Syntax(diff or "(no changes)", "diff", word_wrap=True), title=name, border_style="yellow"))
