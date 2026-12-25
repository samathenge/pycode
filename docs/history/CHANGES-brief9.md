# Brief 9: deny and ask rules see hidden commands

No version bump. Only stricter.

## Changed
- A deny or ask rule also matches a command the shell would run from inside another: brackets, `$( )`, `@( )`, script
  blocks, `@{ }`, bash backticks, `<( )`, `>( )`, `${ cmd; }`, here-document and here-string substitutions, control
  statements, `case`, and cmd's `( )`, `for` (including the quoted command of `for /f`) and `if`/`else`. Nested too.
- Also matched now, because the same parsing covers them: a command on a later line, `$x = git push` (PowerShell),
  `! git push` and `time git push` (bash), `@git push` (cmd).
- Each shell reads by its own rules; an unknown shell gets all three. New module: `pycode/nested.py`.
- Text that cannot run is not matched: quoted text, comments, quoted here-documents.
- Hook `if` conditions that block or ask see hidden commands. A hook **with an `if` condition** cannot approve a command
  that could run something hidden. A hook without `if` is unchanged: it gets the whole command and decides.
- Allow rules, the delete guard, rule precedence, the system prompt, skills and the version are unchanged.

## Per shell
- Backticks run commands in bash only. In PowerShell they escape; in cmd they are text (except `for /f "usebackq"`).
- `if (1) {git push}` is matched for PowerShell and unknown shells. It is a syntax error in bash and cmd.
- Unquoted `( )` is treated as a bracket in PowerShell and bash, even where bash would reject the line.
- In cmd, brackets count only where a command is expected, so `echo (git push)` is not matched.

## Limits: deny rules are not a sandbox
- Strings run by another program are not decoded: `cmd /c "..."`, `bash -c "..."`, `pwsh -c`, `iex`, `eval '...'`,
  a here-document fed to a shell, scripts and aliases.
- Variables and `%VAR%` / `!VAR!` are not expanded, including as command names (`& $g push`).
- A disguised program name is not recognised (`\git push`, `` `git push ``, `"git" push`, `g^it push` at top level).
- Words before the program are not stripped: `FOO=1 git push`, `> log git push`, `sudo git push`, `call`, `start`.
- A deny rule without a trailing `*`, such as `bash(git push)`, still matches that text anywhere, even in quotes. That
  is older behaviour; narrowing it would make something less strict.

## Tested
Linux, Python 3.12.3: 2,887 passed, 6 skipped (before this change: 2,577 passed, 6 skipped).
- New: `tests/test_hidden_commands.py`. Its one real-bash test is skipped on Windows. It needs no other tools.
- Not in the zip: comparisons with real bash and PowerShell 7.4.6 using a fake `git` (every listed wrapper form, many
  nested two deep, plus random fragments). The only misses left were disguised names and leading words, as above.
- Before/after on random commands: the only decision changes were `ask` to `deny` or `prompt`.

Not tested: **cmd.exe (its rules come from documented parsing, never run)**, Windows, PowerShell 5.1, Git Bash, macOS,
bash 5.3's `${ cmd; }`, Python 3.15, a live model.

Review fix: a command after a PowerShell `param(...)` block is now matched too.
