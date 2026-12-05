# pycode

A Claude Code-style terminal coding agent that works with **any OpenAI-compatible API** (OpenAI, Groq, Gemini, OpenRouter, DeepSeek, Mistral, Together) or **local model** (Ollama, LM Studio, llama.cpp, vLLM). Bring your own key.

## Install

```bash
python -m pip install -e .        # installs the `pycode` command (run from the repo folder)
```

## Run

Just start it. With no provider configured it asks which one to use, then asks for your API key (hidden as you type) and offers to save it:

```bash
pycode                  # pick provider, paste key
pycode --provider groq  # skip the menu; asks for the key if none is set
pycode --ask-key        # always ask for the key, ignoring env vars/config
```

### Using a provider that isn't in the list

Pick **custom** in the menu (or run `pycode --choose` to bring the menu back, or `/custom` inside a session). You enter three things:

1. **Base URL**: the provider's OpenAI-compatible endpoint, e.g. `https://api.example.com/v1`. If you paste the full `.../chat/completions` URL, the ending is trimmed for you.
2. **Model name**: exactly as the provider names it.
3. **API key**: hidden as you type. Leave it blank for servers that need none.

You can save these, then start it again later with `pycode --provider custom`. Without the menu: `pycode --provider custom --base-url https://api.example.com/v1 --model my-model`.

### Picking a valid model

Model names change often. Inside a session, `/models` lists what your provider offers (`/models llama` filters), and `/model <name>` switches to one. A "404 model not found" error means the name is wrong or retired.

### Making a choice stick

`/model` and `/provider` only last for the current session. Run `/save` to make the current provider and model your default. Saving a custom provider (the "Save these settings" question) makes it the default straight away.

### If a provider gives errors

`/test` inside a session tries a plain request, streaming, tool calling, and streaming with tools, and tells you which one the provider rejects. pycode needs tool calling to work as an agent, so a model that rejects it can't be used. Pick another model with `/models`.

`pycode --debug` (or `/debug` inside a session) prints every HTTP request and response with the key redacted. This shows exactly what is sent, which helps when a provider returns an unexplained error. `/test` also shows how many characters your key has, so you can compare it with the one in your provider's dashboard.

A saved key goes in `~/.pycode/config.json` as plain text (file permissions set to owner-only). Say no at the save prompt to be asked every run.

Other ways to supply a key:

```bash
# Hosted provider: set its key, then go
export GROQ_API_KEY=...            # Windows (PowerShell): $env:GROQ_API_KEY="..."
pycode --provider groq

# Local model via Ollama
ollama pull qwen2.5-coder:7b
pycode --provider ollama --model qwen2.5-coder:7b

# Any other OpenAI-compatible endpoint
pycode --provider custom --base-url http://host:8000/v1 --api-key sk-... --model my-model

# One-shot
pycode -p "add type hints to utils.py"
```

Built-in providers and their key env vars: `openai` (OPENAI_API_KEY), `groq` (GROQ_API_KEY), `gemini` (GEMINI_API_KEY), `openrouter` (OPENROUTER_API_KEY), `deepseek` (DEEPSEEK_API_KEY), `mistral` (MISTRAL_API_KEY), `together` (TOGETHER_API_KEY), `ollama`, `lmstudio` (no key).

Default model names go stale quickly, so pass `--model` or set one in the config.

## Config (optional): `~/.pycode/config.json`

```json
{
  "provider": "groq",
  "mode": "ask",
  "save_sessions": true,
  "providers": {
    "groq":   { "api_key": "gsk_...", "model": "llama-3.3-70b-versatile" },
    "ollama": { "model": "qwen2.5-coder:7b" },
    "custom": { "base_url": "http://host:8000/v1", "api_key": "sk-...", "model": "my-model" }
  }
}
```

Priority: command-line flags > environment variables > config file > defaults. Project settings (`<project>/.pycode/settings.json`, may be committed) currently hold permission rules only; never put keys there. Env vars are safer than putting keys in the config file or on the command line.

## Tools the model gets

`read_file`, `write_file`, `edit_file` (exact string replace), `list_dir`, `glob`, `grep`, `bash` (with `background` mode), `bash_output`, `bash_kill`, `delete_file`, `todo_write` (the model's to-do list), and `exit_plan_mode` (plan mode only).

**Read before edit.** The model must `read_file` an existing file before it can edit or overwrite it, and if the file changed on disk since it was read (you edited it, a tool rewrote it), the edit is refused until it reads again. Line endings (CRLF/LF) are preserved.

## Permissions

| Mode    | Behaviour                                                        |
|---------|------------------------------------------------------------------|
| `ask`   | Confirm every file write/edit (with diff) and every shell command |
| `edits` | Auto-accept file edits, still confirm shell commands             |
| `auto`  | No prompts. Only use in a throwaway or version-controlled project |
| `plan`  | Read-only. The model investigates, then proposes a plan for you to approve |

Switch with `/mode <name>`, `/plan`, or `--mode`.

At a prompt: `y` allow, `n` deny, `a` always allow *that kind of call* for this session, `p` save that rule to the project (`.pycode/settings.json`), or type feedback to deny and tell the model why. The prompt shows the exact rule `a` and `p` would add. They can differ: `a` for a file edit is tool-wide for this session only (`edit_file`), while `p` saves a rule limited to the file's folder (`edit_file(src/*)`, or the exact path for a top-level file), so a saved rule never silently allows edits everywhere.

**Interpreters never get a blanket rule.** After you approve `python hello.py`, the offered rule is `bash(python hello.py*)`, not `bash(python*)` (which would also run `python -c "..."` without asking). For `python -m pytest` it is `bash(python -m pytest*)`. For inline code (`-c`, `-e`, `-Command`, `-EncodedCommand`, `cmd /c`, quoted arguments, or options before the script) and for launchers that run another command (`env`, `sudo`, `xargs`, `nohup`, `wsl`, ...) no `a`/`p` choice is offered at all. This applies to `python`/`py`, `node`, `deno`, `bun`, `ruby`, `perl`, `php`, `java`, `bash`/`sh`/`zsh`, `cmd`, `powershell`/`pwsh` and similar, however the program is spelled (`python3.12`, `C:\\Python\\python.exe`).

### Rules

Rules say what is always allowed or always blocked, without asking:

```
/allow bash(git status*)          # this session
/allow bash(pytest*) project      # saved in <project>/.pycode/settings.json
/deny  bash(git push*) user       # saved in ~/.pycode/config.json
/allow edit_file(src/*)
/permissions                      # list rules;  /permissions rm <rule>  removes one
```

If you type a broad interpreter rule yourself, for example `/allow bash(python*)`, pycode adds it (it is your choice) and prints a one-line warning that it allows running any Python code.

`tool(pattern)` uses `*` and `?` wildcards; the target is the command for `bash` and the path for file tools. A bare tool name (`edit_file`) matches every call. **Deny beats allow beats ask.** For shell commands, an allow rule only applies when *every* part of a chained command (`a && b | c`) matches an allow rule, and never for commands with `$(...)`, backticks, redirects or newlines; deny rules match any part. Allow rules are a convenience, not a sandbox.

### Text encodings and line endings

Project text is not assumed to be UTF-8. On Windows, PowerShell 5.1 (`>`, `>>`, `Out-File`, `Set-Content`), Notepad and older tools create UTF-16, UTF-8-with-BOM and cp1252 files, and pycode reads them everywhere: `read_file`, `edit_file`, `write_file` over an existing file, `grep`, `@file`, memory files and the settings files. An existing file is detected by its BOM (UTF-8, UTF-16 LE/BE, UTF-32 LE/BE), then as strict UTF-8, then as cp1252 (latin-1 only if cp1252 can't decode a byte). A file with NUL bytes and no BOM (including UTF-16 saved without a BOM) is treated as binary and refused with a "binary?" error; `grep` skips it.

When an existing file is edited or overwritten, it is written back in the **same encoding, BOM and line endings** it had (CRLF or LF). If the new text has characters that encoding can't represent (for example `日本` in a cp1252 file) the edit is refused before you are asked to approve it, and nothing is written; converting a file to UTF-8 is left to you. New files are UTF-8 without a BOM. `read_file` and `@file` tell the model when a file isn't plain UTF-8, and on PowerShell the system prompt tells it to create text files with `write_file` rather than `>` / `Out-File`. `/undo` restores the original bytes exactly. Mixed line endings inside one file are normalised to one style (CRLF if the file contains any CRLF, otherwise LF) when that file is written.

### Plan mode

In plan mode the model can only read and search. When it has a plan it calls `exit_plan_mode`, you see the plan and choose: approve and keep asking before edits, approve with auto-accepted edits, or send feedback and keep planning.

### Undo

Before `write_file`/`edit_file` changes a file, a backup is saved under `~/.pycode/checkpoints/`. `/undo` rolls back everything the last prompt changed (files it created go to the Recycle Bin/Trash); `/checkpoints` lists them. Changes made by shell commands are **not** tracked. Backups older than 14 days are removed.

### Shell

`bash` runs in PowerShell on Windows (falls back to cmd.exe) and bash elsewhere; force one with `--shell` or `"shell"` in the config. Output streams live. The working directory persists between commands (environment variables don't). Commands time out after 120 s (max 600) and the whole process tree is killed, as it is on Ctrl-C. Servers and watchers run with `background=true`; use `/jobs` and `/kill <id>`.

### Deleting files is safe

The model deletes files with `delete_file`, which **moves them to the Recycle Bin (Trash on macOS/Linux)** so you can restore them. It asks for your approval first, and it never falls back to permanent deletion: if the move fails, nothing is deleted. Shell commands that look like permanent deletes (`rm`, `del`, `rmdir`, `Remove-Item`, `shutil.rmtree`, `find -delete`, `git clean`) are blocked and the model is told to use `delete_file`. That check is best-effort, so keep reviewing commands in `ask` mode. To allow shell deletes anyway, set `"allow_shell_delete": true` in the config file.

File tools are restricted to the project directory (override with `--allow-outside`). `bash` is **not** sandboxed, so review commands in `ask` mode.

## Slash commands

`/help`, `/mode`, `/plan`, `/undo`, `/checkpoints`, `/permissions`, `/allow`, `/deny`, `/context`, `/window`, `/compact [focus]`, `/jobs`, `/kill`, `/models`, `/model`, `/provider`, `/custom`, `/save`, `/test`, `/debug`, `/todos`, `/init`, `/memory`, `/resume`, `/sessions`, `/clear`, `/exit`. Ctrl-C interrupts the current turn.

Command-line flags for sessions: `--continue` (resume the newest saved conversation for this folder) `--resume [id]` (pick one, or give its id; needs a terminal), and `--no-session` (don't save this conversation).

## Working context

### To-do list

For tasks with three or more steps the model keeps a checklist with `todo_write` (it sends the full list each time). pycode prints it after every update: `[ ]` pending, `[>]` in progress, `[x]` done. `/todos` shows the current list. `todo_write` needs no approval and also works in plan mode, because it only changes an in-memory list. The list is saved with the session and cleared by `/clear`.

### `@file` references

Write `@src/app.py` (or `@"my folder/a file.txt"` for spaces) in a prompt and pycode appends the file's contents to your message, so the model doesn't need a `read_file` call. A folder (`@src`) adds a directory listing. Limits: 5 references per message, 20,000 characters per file (a longer file is cut and marked TRUNCATED; the model is told to use `read_file` for the rest). A file that was fully included counts as read for read-before-edit; a truncated one does not. Paths must be inside the project (unless `--allow-outside`). A reference to a path that doesn't exist is left as typed with a warning; a bare word such as `@property` or an email address is ignored without a warning.

### Memory files: `PYCODE.md`

Instructions for the agent, loaded into the system prompt in this order:

1. `~/.pycode/PYCODE.md`: yours, for every project (capped at 4,000 characters)
2. the first of `PYCODE.md`, `AGENTS.md`, `CLAUDE.md` in the project root (capped at 8,000 characters)

A line `@import docs/style.md` inside a memory file is replaced by that file's contents. The path is relative to the memory file, must stay inside the memory file's folder, and imports are one level deep (an imported file's own `@import` lines are not followed). The caps include the imported text. `/memory` shows what is loaded.

`/init` asks the model to explore the project and write a `PYCODE.md` (build/test commands, architecture, conventions) with `write_file`, so you approve the write like any other. If a memory file already exists, the model is told to update it. `/init` doesn't run in plan mode.

A line that starts with `# ` (hash and a space) is a quick note: pycode asks whether to append it to the project memory file, to `~/.pycode/PYCODE.md`, or to send it to the model as an ordinary prompt; anything else cancels. The note applies from the next message.

### Git awareness

If the project folder is inside a git repository, the system prompt gets a short snapshot at session start (and after `/clear`): branch, clean or dirty, the last 5 commit subjects and up to 10 changed paths. It is a snapshot and the model is told so. `glob`, `grep` and `list_dir` respect `.gitignore` (they list tracked files plus untracked files that aren't ignored; `.git`, `node_modules` and `__pycache__` are always skipped). `glob` and `grep` also always skip the folders `.git`, `node_modules`, `__pycache__`, `.venv`, `venv`, `.idea`, `dist`, `build`, `.pytest_cache` and `.mypy_cache`, even inside a repository and even for files git tracks there (a file that is merely *named* like one of them is not skipped). `list_dir` still shows such folders, as before. Outside a repository, or if git is missing, slow, or can't run, pycode uses a plain walk with the same skip list and no `.gitignore`. If git is installed and a `.git` folder exists but git refuses to run (typically "dubious ownership" on another drive or a network share), pycode prints one dim line at startup saying `.gitignore` is not applied and showing the `git config --global --add safe.directory <path>` command you can run yourself if you trust the folder; pycode never runs it or changes your git config. pycode never changes your git configuration.

### Saved sessions

> **Privacy: read this.** A saved session is a plain, **unencrypted** JSON file in `~/.pycode/sessions/<project-hash>/<timestamp>.json` (`<project-hash>` is derived from the project folder). It contains the *whole conversation*: your prompts, the model's replies, **every tool output** (file contents the model read, command output), anything you inlined with `@file`, the provider and model names, the working directory and the to-do list. If the model read a `.env` file or printed a secret, that text is in the session file. The API key itself is never written. pycode asks for `0600` permissions, but that does nothing on Windows: there the file is protected only by your user profile folder's permissions. Anyone who can read your profile folder (or a backup of it) can read your sessions.

To turn saving off: start with `pycode --no-session`, or set `"save_sessions": false` in `~/.pycode/config.json`. With saving off nothing is written, and `--continue`, `--resume` and `/resume` say so instead of resuming. To see or remove what is already saved: `/sessions` lists this folder's sessions (id, date, messages, first prompt) and `/sessions clear` asks for confirmation, then moves this folder's session files to the Recycle Bin / Trash (never a permanent delete; it needs the `send2trash` package, and if it can't, nothing is removed). After a successful clear, saving stays off for the rest of that session so the open conversation isn't written straight back.

Otherwise, the newest 30 sessions per project are kept. The system prompt is not stored; it is rebuilt on resume so it reflects your current memory files and git state.

```
pycode --continue        # resume the newest session for this folder
pycode --resume          # pick one (date, first prompt, message count)
pycode --resume 20261204 # or give an id / id prefix
pycode --no-session      # don't save this conversation
```

Inside a session, `/resume` switches to another saved conversation of this folder. `/clear` starts a new session and leaves the old one on disk. On resume pycode repairs or trims a broken history (a tool call with no answer, two user messages in a row, a dangling last prompt) and says what it dropped; if nothing usable is left it refuses with a message. Which files the model has read is **not** restored, so it must read a file again before editing it. Shell-made changes and checkpoints are not part of a session.

## Project instructions

See "Memory files" above: notes in `PYCODE.md` (or `AGENTS.md` / `CLAUDE.md`) in the project root are added to the system prompt.

## Context management

pycode tracks how full the conversation is, using the token counts your provider reports (and an estimate when it doesn't). At 80% of the context window it asks the model to summarize the older part of the conversation and keeps the recent messages; if summarizing fails it falls back to dropping old tool output. `/context` shows usage, `/compact [what to keep]` does it on demand, and `/window <tokens>` sets the window (default 100000; 16000 for local models; or `"context_window"` / `providers.<name>.window` in the config). If the provider reports a context-length error, pycode compacts and retries. Network errors, rate limits and 5xx responses are retried automatically.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest
```

## Notes on local models

Tool calling is the weak spot for small models. Expect malformed calls or loops from ~7B models; prefer Qwen2.5-Coder 14B+/32B or Llama 3.1+ builds with tool support. Invalid tool JSON is returned to the model as an error so it can retry. For small context windows, set `/window` (e.g. 8000) so compaction kicks in early.
