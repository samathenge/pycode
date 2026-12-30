# Brief 17: gaps in the shell delete guard

## Changes
- `pycode/tools.py`: new `_DELETE_MORE_RE`, checked by `looks_like_delete()` alongside the unchanged `_DELETE_RE`.
- Blocks `[IO.File]`/`[IO.Directory]`/`[File]`/`[Directory]::Delete`, VisualBasic `DeleteFile`/`DeleteDirectory`, `.Delete()`/`.Delete($bool)`, `Clear-Content`/`clc`, `Clear-RecycleBin`, `robocopy /MIR`/`/PURGE`, `rsync --del`/`--delete*`, `truncate` to size 0.
- `tests/test_brief17_delete_guard.py`: blocked and allowed cases.

## Tests run
- Linux, Python 3.12, `python -m pytest tests -q -n 8` (pytest-xdist, to fit a time limit): 3248 passed, 13 skipped (includes 84 new).
- Baseline run the same way before the change: 3164 passed, 13 skipped.

## Not verified / still gets past
- Not run on Windows or macOS; no command was run in a real shell. The tests check matching only.
- Encoded (`-EncodedCommand`), concatenated or variable-built commands; deletes inside script files.
- `::Delete.Invoke(...)`, `::"Delete"(...)`, type held in a variable.
- Moves that remove the source: `robocopy /MOV` `/MOVE`, `rsync --remove-source-files`, `.MoveTo()`.
- Other ways to empty a file: `> a`, `Set-Content a $null`, `WriteAllText(a,"")`, `os.truncate`, `.truncate(0)`, `truncate -s -5`/`-r ref`.

## Possible false alarms
- Any argument-less `.delete()` (e.g. Django `qs.delete()`), and these words quoted in `echo`, `grep` or commit messages.
