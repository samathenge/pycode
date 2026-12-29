# Brief 16: config and settings writes are atomic

No version bump. The system prompt is unchanged.

## What changed
- `pycode/config.py`: new `atomic_write(path, data)` (temp file in same folder, flush, fsync, `os.replace`, temp file removed on failure). Used by `write_json_private` and everything that calls it.
- `pycode/permissions.py`: project/local settings writes (`add`, `remove`) now go through `config.atomic_write` instead of `path.write_text`, so an interrupted write can no longer truncate `.pycode/settings.json` or `.pycode/settings.local.json`.
- `.github/workflows/ci.yml`: added Python 3.11 and 3.13 to the test matrix.
- New `tests/test_atomic_writes.py`: tests for the atomic pattern - creation, permissions, no truncation on interrupt, string fsync, directory creation, retry on Windows lock.
- `CHANGELOG.md`: unreleased entry.

## Windows: retry and link preservation
- On Windows, `os.replace` can fail while another program has the file open (sharing violation). The atomic write retries three times with 50 ms sleeps before raising and leaving the old file intact.
- The target of a symlink is preserved: the temp file replaces the symlink itself, not the file it points to.

## Permissions
- `0600` is kept on private files (`~/.pycode/config.json` and other config files written with `write_json_private`). Existing project settings files keep their current permissions.

## Follow-up fixes (do not ship the first version)
- A failure while writing or fsync-ing (e.g. disk full) no longer replaces the good file with a partial temp file: only a failed `os.replace` may be retried; any earlier failure removes the temp file and leaves the target untouched.
- `os.replace` is retried only for `PermissionError` (file held open; mainly on Windows), and a successful retry no longer reports an error.
- The temp file is removed on any exception, including `KeyboardInterrupt`, so it can't be left holding the API key. Temp files also use `tempfile.mkstemp` (unique name, no PID-only collisions) in the target's folder.
- A symlink is kept: the write goes to its real target, never through the link itself.
- Project settings keep their mode; `0600` is applied only to private files (private=True) and to existing files only where the mode can be restored.
- The non-private write path preserves the target's existing permissions on POSIX.

## Not tested
- Windows: only the atomic pattern itself ran there; the mode-bit assertions are skipped because `os.chmod` on Windows only toggles the read-only flag. The os.replace retry path was tested by monkeypatch, not a real held-open file.
- Linux (with the follow-up fixes) and Python 3.10/3.11/3.13/3.14/3.15: not run locally.
- The interactive terminal, real key storage, and MCP/settings flow end-to-end.
