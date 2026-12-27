# Brief 13: links out of the project, unbounded output, false verification passes

## 1. Links that lead outside the project
New `pycode/safefs.py` resolves a path before it is opened. It is used by `grep`, `glob`, `list_dir`, the read and write
tools (through `Workspace.safe_path`), project instruction files, project commands, agents, skills and settings, `@`
completion, the branch shown in the toolbar (a linked `.git/HEAD` is ignored) and verification.

- Links that stay inside the project work as before. Broken links and loops no longer crash (a loop raised
  `RuntimeError` on Python below 3.13).
- `grep`, `glob` and `list_dir` add one line saying how many entries they skipped. Instruction files are reported at
  startup and by `/memory`; commands, agents and skills through their existing warnings. No prompt text was added.
- Deny and ask rules are checked against the name as given, the tidied name and the link's target. This also means
  `./secret.env` no longer gets past a rule for `secret.env`.
- `--allow-outside` behaves as before.

Judgement calls:
- `grep` now leaves out any file covered by a `read_file` (or `grep`) deny rule that has a pattern, linked or not.
  Before, blocking a file did not stop `grep` from showing it. For links, `ask` rules leave the file out too.
- A project settings file that links outside still has its `deny` and `ask` rules read, because they only restrict.
  Its `allow` rules, hooks and MCP servers are ignored. This departs from "read nothing outside".

## 2. Shell output
New `pycode/outbuf.py` keeps the first and last 100,000 bytes and says how much was dropped.

- Output is read in 64 KB pieces instead of by line. On screen, a line longer than 64 KB is cut.
- The working-directory marker is remembered as it goes by, so later output can't push it out.
- Background jobs are drained into memory; they no longer write a log file.
- Hooks keep the start and end of their output, with a marker.

## 3. Verification
- Python is compiled from bytes, so BOMs and coding lines work. All changed files are compiled (up to 500, 5 MB each).
- Files that are unreadable, over a limit, missing, linked outside, unsafe to pass to a shell, or left out by the
  checker (Go test files and build constraints; Rust `tests/`, `benches/`, `examples/`) are listed, and the result is
  marked `PARTIAL` on screen (also in quiet mode) and in the note to the model.
- A missing or declined tool also makes the result `PARTIAL`.
- A failure found before a later `node --check` was declined is no longer lost.
- Files removed with `delete_file` and scratch scripts are not counted as missing.
- `-p` without a terminal, and JSON output, still run no verification.

## Tests
`tests/test_links.py`, `tests/test_bounded_output.py`, `tests/test_partial_verification.py`. No existing test changed.

On Linux, Python 3.11 to 3.15: 3099 passed, 11 skipped on each. Python 3.10: 3098 passed, 11 skipped, and
`test_real_terminal_session` failed once with 16 parallel workers; it passed when run alone.

## Not tested
- Anything on Windows: the junction test, symlink skipping, PowerShell and cmd.
- PowerShell on any system.

## Found and not fixed
- Whole files are loaded into memory by `read_file`, `grep`, `@import`, memory files and settings files.
- `/undo` writes through a link if a file was replaced by one after it was saved. `delete_file` on a link inside the
  project removes the target.
- A `.git` folder that is itself a link is followed. Hard links are not detected. A file swapped for a link between
  the check and the open is not caught.
- `ask` rules do not stop `grep` from reading a matching ordinary file. `@` mentions apply no read rules. Hook `if`
  conditions see the link's name only.
- Shell commands, including `pytest`, `go build`, `cargo check` and `tsc`, follow links themselves.
- Files changed by shell commands are not verified. `tsc` and `cargo check` can pass without covering a changed file
  (excluded by `tsconfig.json`, or a Rust file that no module includes).
