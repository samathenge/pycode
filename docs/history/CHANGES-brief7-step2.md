# Brief 7, step 2: creating and editing everyday files

No version bump, no new dependencies.

## File scripts run with pycode's Python
- New `pycode/interpreter.py`. The system prompt and the bundled skills give `sys.executable`, quoted for PowerShell
  (`& '...'`, curly quotes doubled too), Git Bash/POSIX and cmd. PATH is unchanged; the prompt limits it to file scripts.
- **Allow rules:** not broadened. `bash(python*)` does not match the full path, so the first run asks. "Always" offers are
  pinned to one script or module. No `-m pip*` offer for pycode's Python.
- **Deny and ask rules, and hook `if` conditions:** also compared with the bare `python`/`pip` spelling, so
  `deny bash(pip install*)` still applies. A hook with such a condition that auto-approves will approve this path too.
- **Delete guard:** the interpreter path is ignored (a folder such as "Del Rio" would otherwise trip it); the rest of the
  command is checked as before.
- **Fixed on the way:** `& <program>` used to be offered as `bash(&*)`. Non-Python `&` commands now get no offer. A quoted
  program path with spaces is now treated as one word.
- **Repair hint:** uv tool installs get `uv tool upgrade --reinstall pycode-terminal-agent`; other environments without
  pip get `uv pip install --python ...`, or plain advice to reinstall.

## Skills
`pdf`, `images`, `archives`; `docx`/`xlsx`/`pptx` now use `{{PYTHON}}` and `{{REPAIR:...}}`, filled in for bundled skills only.

`archives` ships a script (`archive.py`) instead of prose alone, so its safety rules are fixed code with tests. It refuses
the whole archive for escaping paths, **any** link or special file (stricter than the brief), Windows device names,
duplicate names, encryption, or more than 10,000 entries / 1 GiB. `--replace` sends old files to the Recycle Bin first.

## Notebooks: a new tool, `notebook_edit`
`edit_file` matches strings in the file's text; in a notebook that is JSON, and an edit there can break it. Cells are
addressed by number, with replace/insert/delete, so a separate schema is clearer for the model and leaves `edit_file` alone.
- Same precheck, approval, preview (cell source diff), read-first, checkpoint and `/undo`. Not available in plan mode.
- Deny/ask rules and hook matchers for `edit_file`/`write_file` cover it. Allow rules don't carry over.
- A changed code cell loses its outputs and execution count. Cells are never run. nbformat 4 only.
- JSON keeps its key order, indent, encoding and line endings; number spelling and escapes may be normalised.

## Changed existing tests
Skill list and repair text (`test_skills.py`), `.ipynb` refusal message (`test_richfiles.py`), subagent tool set
(`test_subagents.py`). The system prompt stays under the existing 11,000 limit (10,685 measured here).

## Tested (Linux)
- Full suite, Python 3.15.0b4: 2,073 passed, 2 skipped. Before this step: 1,977 passed, 1 skipped.
- Python 3.10, the affected test files: 574 passed, 2 skipped.
- PowerShell 7.4.6 and bash: quoting with spaces, apostrophe, `$` and backticks; skill commands run end to end.
- Real `uv tool` install: deleted pypdf, saw the hint, the printed command repaired it.
- Built wheel and sdist contain `archive.py`; `twine check` passed.

## Not tested
- Windows 11, PowerShell 5.1, Git Bash on Windows, macOS. Junction handling and Recycle Bin in `--replace` (faked in tests).
- cmd.exe: only the quoting text. pycode passes commands to cmd in a way that may mangle quoted paths.
- Python 3.15 final (a beta was used), pipx, a live model using the prompt, skills or `notebook_edit`, GitHub CI.

## Limits and one older issue
- Deny rules recognise the spellings pycode gives (and plain or double-quoted forms), not a variable or short path that
  points at the same interpreter. As before, rules are not a sandbox.
- A disk error during the final copy of an extraction can leave some files in the target.
- `@notebook.ipynb` alone does not count as read; the model must use `read_file`.

## Follow-up: package-tool "always" offers
`pip`, `pipx` and `uv` offers, also via `python -m`, are now pinned to the subcommand (`bash(python -m pip list*)`,
`bash(uv pip list*)`) or to the exact command. Installs behind leading options get no offer. `/allow` warns about the old
broad rules; rules already saved still apply until removed. This replaces the earlier "no `-m pip*` offer" special case.

Full suite after this follow-up (Python 3.15.0b4, Linux): 2,090 passed, 2 skipped. Not rerun on 3.10.

## Review fixes
1. **Offers that never matched.** Two causes: exact-command offers kept PowerShell's `&`, and offers were rebuilt with
   single spaces. Offers now use the command's own text, and one that would not match it is not made. A bare-interpreter
   offer no longer triggers the `/allow` warning. The reviewer's example (`& '<python>' make_pdf.py`) already matched
   here on Linux, so if Windows still asks again, please record the command and the offered rule.
2. **`archive.py` offers.** `list` gets `... list *` (also when the script path is quoted, as the skill writes it, which
   got no offer before). `extract` and `create` get an exact-command offer; with any flag or variable, none. `list` no
   longer takes `--max-files`/`--max-bytes`, and short flags such as `--repl` are rejected. `/allow` warns about broad
   `archive.py` rules. Rules saved earlier still apply until removed.
3. **Protected folders.** Extraction refuses the whole archive for an entry or target inside `.git`, `.pycode` or
   `.claude`, with no override. Also refused: the Windows short names (`git~1` and so on) and names hiding invisible
   characters. So a target such as `.claude/worktrees/x` is refused too.
4. **Hook conditions.** A condition met only through the bare or normalised spelling can block or ask; its `allow` is
   ignored.
5. Deny/ask rules see past Python options before `-m` and repeated spaces. A name that is both file and folder gets
   `Refused:`. `create` skips `.git` (new `--include-git`) and names `.env*` and key files; the skill says to warn.

Tested on Linux: Python 3.12, 2,494 passed, 3 skipped; Python 3.15.3 with PowerShell 7.4.6, 2,495 passed, 2 skipped.
Not tested: Windows, PowerShell 5.1, Git Bash on Windows, macOS, 3.10, a live model.

Noticed, not changed:
- A hook matching `edit_file` with no bare-spelling involved can also approve `notebook_edit`.
- Prefix rules don't detect PowerShell `( ... )` subexpressions in arguments.
- Two `test_richfiles.py` repair-hint tests fail in an environment without pip (such as a plain `uv venv`).
