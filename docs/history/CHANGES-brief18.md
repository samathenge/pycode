# Brief 18: file permissions, changelog wording, MCP warning in auto

No version bump, nothing published. The system prompt is unchanged.

## Changes
- `config.py`: a new `private=False` file on Linux/macOS follows the umask (temp file opened 0666, `O_EXCL`, random name). Private and existing files still use a 0600 temp file. Windows still uses `mkstemp`.
- `mcp.py`, `agent.py`, `cli.py`, `repl.py`, `inputline.py`: one warning naming the servers when `auto` and MCP tools are both active; once per server per auto period; shown in quiet mode; stderr with `-p`.
- Timing: printed at once when idle (above an open input line). During a turn it is held until the next model request, tool approval or turn end, so it precedes any MCP call without breaking streamed output.
- A server that connects but offers no usable tools is not named.
- `CHANGES-brief16.md`: corrected the symlink statement. `CHANGELOG.md`: entry under Unreleased.

## Behaviour to know
- New project/local settings files (including MCP entries with literal `--env` values) are now readable by others if the umask allows, as the brief asks. Existing files keep their mode.

## Tests run (Linux, Python 3.12, as root)
- Before: 3,248 passed, 13 skipped. After: 3,278 passed, 13 skipped (30 new in `tests/test_brief18.py`), with `-n 8` (pytest-xdist).
- One-off real-terminal probe: a slow server's warning appeared at an open input line and typed text was redrawn.

## Not verified
- Windows and macOS; other Python versions; the suite run serially.
- A real MCP server and a real model provider (fakes only).
- Filesystems with default ACLs.
