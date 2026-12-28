"""Verification: after the agent changed files, run the cheapest check that actually proves they still work.

What is checked depends on the file type:
- Python:     `compile()` every changed file (syntax), then `pytest -q` if a tests folder exists.
- JavaScript/TypeScript: `node --check` (or `tsc --noEmit` for .ts) when the runtime is installed, else skipped.
- Go / Rust:  `go build ./...` / `cargo check` when a go.mod / Cargo.toml is at the project root.
- C/C++:      `gcc -fsyntax-only` / `clang++ -fsyntax-only` on the changed file when a compiler is installed.

Only checks whose tool is actually installed run: a missing tool is reported as skipped, never as a failure.
Every external command (pytest, node, tsc, go, cargo, gcc) is run as an ordinary `bash` tool call by the agent, so the
permission modes, allow/ask/deny rules, hooks and the /log record apply exactly as for the model's own commands; a refused
or declined command is reported as skipped, never as a failure. Only the Python syntax check runs in-process (compile()
only parses; it never executes the file). File names with shell-special characters are not passed to a shell at all.
"""
import re
import shutil
from pathlib import Path

from . import safefs
from . import keyguard

PY_EXT = {".py"}
JS_EXT = {".js", ".mjs", ".cjs", ".jsx"}
TS_EXT = {".ts", ".tsx"}
GO_EXT = {".go"}
RUST_EXT = {".rs"}
C_EXT = {".c", ".h"}
CPP_EXT = {".cc", ".cpp", ".cxx", ".hpp", ".hh"}
CODE_EXT = PY_EXT | JS_EXT | TS_EXT | GO_EXT | RUST_EXT | C_EXT | CPP_EXT
MAX_FILES = 20             # files per language handed to an external checker
MAX_C_FILES = 5
MAX_PY_FILES = 500         # compile() runs in-process and is cheap
MAX_PY_BYTES = 5_000_000
NAMES_SHOWN = 10
MISSING = "no longer exists"
OUTPUT_CAP = 3000
# a name that is safe inside a double-quoted shell argument (PowerShell and POSIX): no quote, $, backtick, ;, &, |, <, >,
# parentheses, newline, and no leading '-' (it would read as an option)
SAFE_NAME = re.compile(r"^[\w./\\][\w .\\/:@+=,-]*$")


def safe_name(f):
    return bool(SAFE_NAME.match(str(f)))


def is_code(path):
    return Path(path).suffix.lower() in CODE_EXT


def languages(paths):
    """The language families among the given files: {'python', 'javascript', ...}."""
    found = set()
    for p in paths:
        ext = Path(p).suffix.lower()
        for name, group in (("python", PY_EXT), ("javascript", JS_EXT), ("typescript", TS_EXT), ("go", GO_EXT),
                            ("rust", RUST_EXT), ("c", C_EXT), ("c++", CPP_EXT)):
            if ext in group:
                found.add(name)
    return found


def _which(*names):
    return next((shutil.which(n) for n in names if shutil.which(n)), None)


def _path(root, f):
    return Path(f) if Path(f).is_absolute() else Path(root) / f


def _why_not(root, f):
    """Why a changed file can't be checked, or None."""
    p = _path(root, f)
    if Path(root) in p.parents and not safefs.readable(p, root):
        return "is a link that leads outside the project, or loops"
    if not p.exists():
        return MISSING
    if not p.is_file():
        return "not a regular file"
    try:
        with open(p, "rb") as fh:
            fh.read(1)
    except OSError:
        return "unreadable"
    return None


def python_check(root, files, unchecked=None):
    """(label, ok, output, skipped): compile() each file, then pytest if the project has tests (then None is returned).
    Files that could not be checked are appended to `unchecked` as (file, reason)."""
    unchecked = [] if unchecked is None else unchecked
    bad, compiled = [], 0
    for i, f in enumerate(files):
        why = _why_not(root, f) if i < MAX_PY_FILES else f"over the limit of {MAX_PY_FILES} files"
        if why is None:
            p = _path(root, f)
            try:
                with open(p, "rb") as fh:
                    source = fh.read(MAX_PY_BYTES + 1)
                if len(source) > MAX_PY_BYTES:
                    why = f"larger than {MAX_PY_BYTES // 1_000_000} MB"
                else:
                    compile(source, str(p), "exec", dont_inherit=True)      # bytes: BOMs and coding lines work
                    compiled += 1
            except SyntaxError as e:
                bad.append(f"{p.name}:{e.lineno}: {e.msg}")
            except OSError:
                why = "unreadable"
            except (ValueError, RecursionError, MemoryError) as e:     # e.g. a null byte, or absurdly nested source
                bad.append(f"{p.name}: {type(e).__name__}: {e}")
        if why:
            unchecked.append((f, why))
    if bad:
        return "syntax", False, "\n".join(bad), False
    if any((Path(root) / d).is_dir() for d in ("tests", "test")):
        return None                     # caller runs pytest through the shell
    return "syntax", True, f"{compiled} file(s) compile" if compiled else "no file could be compiled", not compiled


def pytest_command(root):
    """`python -m pytest -q` with the interpreter found on PATH (the project's own, not the one pycode runs in), or None."""
    py = _which("python", "python3")
    if not py:
        return None
    name = re.sub(r"\.(exe|bat|cmd)$", "", re.split(r"[\\/]", py)[-1], flags=re.I)      # a bare command name: no path, no spaces to quote
    return f"{name} -m pytest -q"


def shell_checks(root, files, shell_run):
    """Run the project-level checks that need a shell. `shell_run(cmd)` returns (ok, output). Returns a list of
    dicts {label, ok, output, skipped}."""
    root = Path(root)
    langs = languages(files)
    out, unchecked = [], []

    def checkable(group, limit, unsafe=False):
        """The files of `group` that an external checker can be given; the others are noted as unchecked."""
        ok = []
        for f in group:
            why = _why_not(root, f)
            if why == MISSING and unsafe:       # node and the compilers fail loudly on a missing file, so let them
                why = None
            if why is None and unsafe and not safe_name(f):
                why = "file name can't be passed to a shell safely"
            if why is None and len(ok) >= limit:
                why = f"over the limit of {limit} files"
            if why:
                unchecked.append((f, why))
            else:
                ok.append(f)
        return ok

    def of(exts):
        return [f for f in files if Path(f).suffix.lower() in exts]

    def add(label, ok, text, skipped=False):
        out.append({"label": label, "ok": ok, "output": _cap(text), "skipped": skipped})

    def run(cmd):
        """(ok, text). ok is None when the command was not run (refused by a rule, a hook or the user): a skipped check."""
        return shell_run(cmd)

    if "python" in langs:
        r = python_check(root, of(PY_EXT), unchecked)
        if r is not None:
            add(r[0], r[1], r[2], r[3])
        else:
            cmd = pytest_command(root)
            if cmd is None:
                add("pytest", True, "python is not installed on PATH", True)
            else:
                ok, text = run(cmd)
                if ok is None:
                    add("pytest", True, text, True)
                elif not ok and "No module named pytest" in text:
                    add("pytest", True, "pytest is not installed for the python on PATH", True)
                else:
                    add("pytest", ok, text)
    if "javascript" in langs or "typescript" in langs:
        node, tsc = _which("node"), _which("tsc")
        js = checkable(of(JS_EXT), MAX_FILES, unsafe=True)
        ts = checkable(of(TS_EXT), len(files))          # tsc checks the whole project, so no per-file limit
        if js and node:
            bad, parsed, not_run = [], 0, None
            for f in js:
                ok, text = run(f'node --check "{f}"')
                if ok is None:
                    not_run = text
                    unchecked.extend((g, "node --check was not run") for g in js[parsed + len(bad):])
                    break
                if ok:
                    parsed += 1
                else:
                    bad.append(f"{f}: {text}")
            if bad:
                add("node --check", False, "\n".join(bad))
            elif not_run is None:
                add("node --check", True, f"{parsed} file(s) parsed")
            if not_run is not None:
                add("node --check", True, not_run, True)
        elif js:
            add("node --check", True, "node is not installed", True)
            unchecked.extend((f, "node is not installed") for f in js)
        if ts and tsc:
            ok, text = run("tsc --noEmit")
            add("tsc --noEmit", True if ok is None else ok, text, ok is None)
            if ok is None:
                unchecked.extend((f, "tsc was not run") for f in ts)
        elif ts:
            add("tsc --noEmit", True, "tsc is not installed", True)
            unchecked.extend((f, "tsc is not installed") for f in ts)
    if "go" in langs:
        go = []
        for f in checkable(of(GO_EXT), len(files)):
            why = _go_leaves_out(_path(root, f))
            if why:
                unchecked.append((f, why))
            else:
                go.append(f)
        if go:
            _project_check(add, run, unchecked, go, (root / "go.mod").is_file() and _which("go"),
                           "go build", "go build ./...", "no go.mod at the project root or go is not installed")
    if "rust" in langs:
        rust = []
        for f in checkable(of(RUST_EXT), len(files)):
            p = _path(root, f)
            top = p.relative_to(root).parts[0] if root in p.parents else ""
            if top in ("tests", "benches", "examples"):
                unchecked.append((f, "cargo check does not build this folder"))
            else:
                rust.append(f)
        if rust:
            _project_check(add, run, unchecked, rust, (root / "Cargo.toml").is_file() and _which("cargo"),
                           "cargo check", "cargo check --quiet", "no Cargo.toml at the project root or cargo is not installed")
    if "c" in langs or "c++" in langs:
        for f in checkable(of(C_EXT | CPP_EXT), MAX_C_FILES, unsafe=True):
            cxx = Path(f).suffix.lower() in CPP_EXT
            cc = _which("clang++" if cxx else "clang", "g++" if cxx else "gcc")
            if not cc:
                add(f"syntax check {Path(f).name}", True, "no C/C++ compiler is installed", True)
                unchecked.append((f, "no C/C++ compiler is installed"))
                continue
            ok, text = run(f'"{cc}" -fsyntax-only "{f}"')
            add(f"compile {Path(f).name}", True if ok is None else ok, text, ok is None)
            if ok is None:
                unchecked.append((f, "the compiler was not run"))
    if unchecked:
        shown = ", ".join(f"{_shown(f)} ({why})" for f, why in unchecked[:NAMES_SHOWN])
        more = f", and {len(unchecked) - NAMES_SHOWN} more" if len(unchecked) > NAMES_SHOWN else ""
        add(f"{len(unchecked)} changed file(s) not checked", True, shown + more, True)
    return out


def _shown(f):
    return "".join(c if c.isprintable() else "?" for c in str(f))


def _go_leaves_out(p):
    """Why `go build ./...` would not compile this file, or None."""
    if p.name.endswith("_test.go"):
        return "go build does not compile test files"
    if p.name.startswith(("_", ".")):
        return "go ignores files starting with _ or ."
    try:
        with open(p, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return "unreadable"
    if re.search(rb"^//(go:build| \+build)\b", head, re.M):
        return "has a build constraint, so it may not be compiled"
    return None


def _project_check(add, run, unchecked, files, available, label, command, missing):
    if available:
        ok, text = run(command)
        add(label, True if ok is None else ok, text, ok is None)
        why = f"{label} was not run" if ok is None else None
    else:
        add(label, True, missing, True)
        why = missing
    if why:
        unchecked.extend((f, why) for f in files)


def _cap(text):
    text = str(text or "").strip()
    text = keyguard.redact(text)             # before the cut
    return text if len(text) <= OUTPUT_CAP else text[:OUTPUT_CAP] + "\n[... output truncated ...]"


def is_partial(results):
    return any(r["skipped"] for r in results)


def format_results(results):
    """A short block for the model (and the user): one line per check, then the output of the failing ones. A check that
    was skipped, for any reason, makes the whole result partial and the block says so."""
    if not results:
        return ""
    lines = []
    for r in results:
        state = "skipped" if r["skipped"] else ("passed" if r["ok"] else "FAILED")
        why = " ".join(str(r["output"]).split())[:600] if r["skipped"] else ""
        lines.append(f"- {r['label']}: {state}" + (f" ({why})" if why else ""))
    if is_partial(results):
        lines.append("PARTIAL verification: not everything was checked. This is not a full pass.")
    failed = [r for r in results if not r["ok"]]
    if failed:
        lines.append("")
        for r in failed:
            lines.append(f"[{r['label']} output]")
            lines.append(r["output"] or "(no output)")
    return "\n".join(lines)
