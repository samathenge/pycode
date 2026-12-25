# Brief 8: allow rules don't cover hidden commands

No version bump.

- An allow rule now asks when the shell could run something inside the command: unquoted `( )` in PowerShell and bash,
  `{ }` in PowerShell, and quoting tricks that hide a separator (PowerShell curly quotes and `--%`, bash `\"` and `$'...'`,
  cmd single quotes and `^`), plus `${x@P}`, bash's `${ cmd; }`, cmd `%VAR%`, and cmd `for`/`if`/`(` forms. An
  unclosed quote also asks. "Always" is not offered for these.
- The shell in use is taken from pycode. Code that gives none must pass the check for all three.
- Still allowed: quoted parentheses, `${NAME}`, comments, bash `\(` and `stash@{0}`, cmd parentheses in arguments.
- Now asks, though harmless: unquoted `stash@{0}` in PowerShell, unquoted `( )` in PowerShell or bash arguments.
- Deny and ask rules are unchanged. Every change only adds asking.
- A hook matching `notebook_edit` only as a file edit (`Edit`, `write_file`, an `edit_file(...)` condition) can block or
  ask; its `allow` is ignored.
- The two repair-hint tests no longer depend on pip. Some earlier tests now state which shell they model.
- Follow-up: in cmd, `%VAR:...%` now asks whatever follows the `:` (it could remove quotes and expose a command). So
  does a quoted format such as `"%h: %s"`, in cmd only. Full suite on 3.15.3: 2,606 passed, 4 skipped. Not run in real cmd.exe.

Tested on Linux with PowerShell 7.4.6 and bash. Python 3.15.3: 2,580 passed, 4 skipped. Python 3.12: 2,579 passed,
4 skipped, and 1 terminal test (`test_real_terminal_session`) timed out in the full run but passed 3 times alone.
Not tested: Windows, PowerShell 5.1, cmd.exe (its rules come from documented parsing, never run), Git Bash on Windows,
macOS, a live model.

Noticed, not changed:
- A deny rule such as `bash(git push*)` does not see `git status (git push)`, so auto mode runs it.
- A hook `if` condition can still approve a command with hidden parts; the hook script is given the full command.
- A whole-tool `bash` allow rule still allows everything.
