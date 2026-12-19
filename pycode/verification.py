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

PY_EXT = {".py"}
JS_EXT = {".js", ".mjs", ".cjs", ".jsx"}
TS_EXT = {".ts", ".tsx"}
GO_EXT = {".go"}
RUST_EXT = {".rs"}
C_EXT = {".c", ".h"}
CPP_EXT = {".cc", ".cpp", ".cxx", ".hpp", ".hh"}
CODE_EXT = PY_EXT | JS_EXT | TS_EXT | GO_EXT | RUST_EXT | C_EXT | CPP_EXT
MAX_FILES = 20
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


def python_check(root, files):
    """(label, ok, output, skipped): compile() each file, then pytest if the project has tests."""
    bad, lines = [], []
    for f in files[:MAX_FILES]:
        p = Path(f) if Path(f).is_absolute() else Path(root) / f
        try:
            compile(p.read_text(encoding="utf-8"), str(p), "exec")
        except SyntaxError as e:
            bad.append(str(e) or f"{p}:{e.lineno}: syntax error")
            lines.append(f"{p.name}:{e.lineno}: {e.msg}")
        except (OSError, UnicodeDecodeError):
            continue                   # not readable as Python source: nothing to prove
        except (ValueError, RecursionError, MemoryError) as e:     # e.g. a null byte, or absurdly nested source
            bad.append(f"{p}: {type(e).__name__}")
    if bad:
        return "syntax", False, "\n".join(lines), False
    has_tests = any((Path(root) / d).is_dir() for d in ("tests", "test"))
    if not has_tests:
        return "syntax", True, f"{len(files[:MAX_FILES])} file(s) compile", False
    return None                         # caller runs pytest through the shell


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
    out = []

    def add(label, ok, text, skipped=False):
        out.append({"label": label, "ok": ok, "output": _cap(text), "skipped": skipped})

    def run(cmd):
        """(ok, text). ok is None when the command was not run (refused by a rule, a hook or the user): a skipped check."""
        return shell_run(cmd)

    if "python" in langs:
        r = python_check(root, files)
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
        js = [f for f in files if Path(f).suffix.lower() in JS_EXT and safe_name(f)][:MAX_FILES]
        ts = [f for f in files if Path(f).suffix.lower() in TS_EXT][:MAX_FILES]
        node = _which("node")
        if js and node:
            bad, not_run = [], None
            for f in js:
                ok, text = run(f'node --check "{f}"')
                if ok is None:
                    not_run = text
                    break
                if not ok:
                    bad.append(f"{f}: {text}")
            if not_run is not None:
                add("node --check", True, not_run, True)
            else:
                add("node --check", not bad, "\n".join(bad) or f"{len(js)} file(s) parsed")
        elif js:
            add("node --check", True, "node is not installed", True)
        tsc = _which("tsc")
        if ts and tsc:
            ok, text = run("tsc --noEmit")
            add("tsc --noEmit", True if ok is None else ok, text, ok is None)
        elif ts:
            add("tsc --noEmit", True, "tsc is not installed", True)
    if "go" in langs:
        if (root / "go.mod").is_file() and _which("go"):
            ok, text = run("go build ./...")
            add("go build", True if ok is None else ok, text, ok is None)
        else:
            add("go build", True, "no go.mod at the project root or go is not installed", True)
    if "rust" in langs:
        if (root / "Cargo.toml").is_file() and _which("cargo"):
            ok, text = run("cargo check --quiet")
            add("cargo check", True if ok is None else ok, text, ok is None)
        else:
            add("cargo check", True, "no Cargo.toml at the project root or cargo is not installed", True)
    if "c" in langs or "c++" in langs:
        for f in [f for f in files if Path(f).suffix.lower() in C_EXT | CPP_EXT and safe_name(f)][:5]:
            cxx = Path(f).suffix.lower() in CPP_EXT
            cc = _which("clang++" if cxx else "clang", "g++" if cxx else "gcc")
            if not cc:
                add(f"syntax check {Path(f).name}", True, "no C/C++ compiler is installed", True)
                continue
            ok, text = run(f'"{cc}" -fsyntax-only "{f}"')
            add(f"compile {Path(f).name}", True if ok is None else ok, text, ok is None)
    return out


def _cap(text):
    text = str(text or "").strip()
    return text if len(text) <= OUTPUT_CAP else text[:OUTPUT_CAP] + "\n[... output truncated ...]"


def format_results(results):
    """A short block for the model (and the user): one line per check, then the output of the failing ones."""
    if not results:
        return ""
    lines = []
    for r in results:
        state = "skipped" if r["skipped"] else ("passed" if r["ok"] else "FAILED")
        lines.append(f"- {r['label']}: {state}")
    failed = [r for r in results if not r["ok"]]
    if failed:
        lines.append("")
        for r in failed:
            lines.append(f"[{r['label']} output]")
            lines.append(r["output"] or "(no output)")
    return "\n".join(lines)
