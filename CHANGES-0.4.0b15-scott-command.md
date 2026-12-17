# 0.4.0b15: `scott` command alias

Files: pyproject.toml (`scott = "pycode.cli:main"`, same target as pycode), pycode/__init__.py (0.4.0b15),
README.md (2 lines in Quickstart: pycode or scott, plus the PATH-clash sentence), CHANGELOG.md (0.4.0b15 / Added),
.github/workflows/ci.yml (build job: `scott --version` must equal `pycode --version`), tests/test_packaging.py.
No other code touched. argparse `prog`, banner and help text are still `pycode`. No new package, no shell aliases.

Tests added (test_packaging.py): both scripts present; same target; CI runs `scott --version`; scott is only an alias
(no `scott/` dir, dist name and packages unchanged, README sentence present). The existing wheel test now also checks
entry_points.txt lists both.

Pytest (Linux, Python 3.12): test_packaging + test_cli_smoke 63 passed. Full suite in 3 chunks: 326+1 skip, 537+13 skips, 712+1 skip.
One failure in chunk 2: tests/test_output.py::test_interrupt_mid_tool_kills_process_tree_and_undo_works. It passed on 2 isolated
reruns; the whole file then passed (33 passed). Looks timing-flaky under load, unrelated to this change; please check.
Built wheel, clean venv: `pycode --version` and `scott --version` both print `pycode 0.4.0b15`; `scott --help` shows `usage: pycode`.

Decisions to check:
- Adjusted one existing assertion in test_packaging.py that hard-coded `scripts == {"pycode": ...}`; now checks the `pycode` entry only.
- README grep for "run pycode"/"type pycode" found nothing; "the command is still `pycode`" lines left as is (still true).
- RELEASING.md names the command only as `pycode`; left unchanged.

Not verified:
- `scott.exe` on a real Windows PATH after `pipx install`.
- The CI build job (never run with the new step; the shell comparison is only syntax-checked by reading).
- Windows runs of any test.
