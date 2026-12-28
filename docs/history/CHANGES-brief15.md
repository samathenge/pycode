# Brief 15: API keys leaking through commands and saved chats

No version bump. The system prompt is unchanged.

## What changed
- New `pycode/keyguard.py`: the environment for child processes, and redaction of known key values.
- Every `subprocess` call gets an explicit environment without pycode's keys (a test fails if a new call omits `env=`).
- Output is redacted as a stream before any buffer cuts it, and again where results are clipped (read, grep, web, MCP,
  Office and notebook files, `@file`, memory files, verification).
- Messages are redacted before each model call and each save. Prompts are redacted at the start of the turn.
- `env_passthrough` in the user config. Read once at start.

## Hooks and MCP servers
- **Hooks, before:** pycode's whole environment, every key included. **After:** the same environment as shell commands,
  without the keys. A hook that needs one now needs `env_passthrough`.
- **MCP servers, before and after:** a short list of harmless variables plus the server's own `env` entries, including
  any `${NAME}` you wrote there. Unchanged.

## Judgement calls
- `GITHUB_TOKEN` and `GH_TOKEN` are withheld, so `gh` and token-based git helpers need `env_passthrough`.
- A variable under another name that contains a pycode key is withheld too.
- Other `*_API_KEY`, `*_TOKEN` and `*_SECRET` values are redacted but still passed to commands: they are yours.
- The placeholder is `[pycode-hidden-key]`. `write_file`, `edit_file`, `notebook_edit` and `bash` refuse text that would
  put it where a real value was. A key you paste into chat is hidden from the model, so it can't write it to a file for you.
- The "not passed" line appears only when a command fails and names a withheld variable in its text or output. It does not
  claim that was the cause. A program that fails without naming the variable gets no line.
- Resuming an old session saves it again with keys hidden. No other old file is touched.

## Where a key can still leak
- A command that reads a key and transforms it (base64, reversed, spaced out, one character per line), or sends it
  straight over the network without printing it.
- Sources a command can read: `~/.pycode/config.json`, `.env` files, shell profiles, on Windows the user environment in
  the registry (`[Environment]::GetEnvironmentVariable(name, 'User')`), on Linux `/proc/<pycode's pid>/environ`.
  Plain output is redacted; the two points above are not.
- Output in an encoding other than UTF-8 or ASCII (for example UTF-16).
- `/undo` backups in `~/.pycode/checkpoints/` are exact copies of files, keys included (redacting them would corrupt undo).
- Files that commands or background jobs write (logs, copies of `.env`).
- `PreToolUse` hooks see the tool arguments unredacted, so that a secret-scanning hook still works.
- A key in a picture or a scanned PDF page sent to a vision model.
- MCP tool names and descriptions are not redacted (relevant only if you gave that server the key).
- A key pycode does not know: a different variable name (such as `AWS_SECRET_ACCESS_KEY`), or a value under 8 characters.
- `/test` still shows the last 4 characters of the current key.
- Prompt history and sessions written before this change.

## Not tested
- Windows: nothing ran there. PowerShell variable names were tested with PowerShell 7.4.6 on Linux, not Windows
  PowerShell 5.1. `cmd.exe` `%NAME%` was not run.
- Python 3.11 and 3.14 (3.10, 3.12 and 3.15 were run).
- Real providers, real MCP servers, LibreOffice and ffmpeg with real keys, and the interactive terminal by hand.
