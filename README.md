# pycode

[![CI](https://github.com/samathenge/pycode/actions/workflows/ci.yml/badge.svg)](https://github.com/samathenge/pycode/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/pycode-terminal-agent.svg)](https://pypi.org/project/pycode-terminal-agent/)
[![Python versions](https://img.shields.io/pypi/pyversions/pycode-terminal-agent.svg)](https://pypi.org/project/pycode-terminal-agent/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A terminal coding agent, **inspired by Claude Code**, that works with **any OpenAI-compatible API** (OpenAI, Groq, Gemini, OpenRouter, DeepSeek, Mistral, Together) or **local model** (Ollama, LM Studio, llama.cpp, vLLM). Bring your own key. pycode is an independent project: it is not made by or affiliated with Anthropic, and it only shares file *formats* with Claude Code (see "Settings, commands and hooks").

## Contents

- [Quickstart (60 seconds)](#quickstart-60-seconds)
- [Install](#install)
- [Updates](#updates)
- [Run](#run)
- [Providers](#providers)
- [Bundled skills and extras](#bundled-skills-and-extras)
- [Safety model on one screen](#safety-model-on-one-screen)
- [Where pycode keeps its files](#where-pycode-keeps-its-files)
- [Config](#config-optional-pycodeconfigjson), [Permissions](#permissions), [Skills](#skills), [MCP servers](#mcp-servers), [Development](#development)

## Quickstart (60 seconds)

You need Python 3.10 or newer and an API key for an OpenAI-compatible provider (or a local model such as Ollama).

```bash
pipx install --pip-args="--pre" pycode-terminal-agent   # or: python -m pip install --pre pycode-terminal-agent  (the command is still `pycode`)
cd your-project
pycode                         # pick a provider, paste your key (hidden), say yes to save it
```

After installing, start it with `pycode` **or** `scott` (an alias: the same program, with the same options and the same `~/.pycode` folder). If another program called `scott` is already on your PATH, use `pycode`.

Then type a first prompt at the `>` prompt, for example `explain what this project does`. The model asks before it edits a file or runs a command (the default `ask` mode). `/help` lists the commands; `/mode`, `/undo` and `/auto` are the ones to learn first.

> **Name note.** The PyPI *distribution* is `pycode-terminal-agent`; the command and the Python package are both still `pycode`. Another, unrelated project on PyPI also installs a top-level `pycode` module, so the two must not share an environment. Install pycode with `pipx` (its own isolated environment) or in a virtual environment of its own.

On Windows, **Windows Terminal** is the terminal pycode is tested in; PowerShell 5.1 is the default shell for the `bash` tool (see "Shell").


## Install

```bash
pipx install --pip-args="--pre" pycode-terminal-agent   # recommended: its own isolated environment
python -m pip install --pre pycode-terminal-agent       # or into a virtual environment you manage
# --pre allows pre-releases; while every release is a beta, this is the form to use
```

From a clone of the repository (for development):

```bash
python -m pip install -e .        # installs the `pycode` command (run from the repo folder)
```

`pycode --version` prints the installed version.

## Updates

pycode tells you when a newer release exists, but it never updates or installs anything by itself.

- **The notice.** On an interactive start, one background check asks PyPI for `pycode-terminal-agent` (a daemon thread: it never delays the prompt). If a newer release exists, the status line shows a short yellow `update <version>` segment, and the next start prints one dim line after the banner. Nothing is shown when pycode is up to date, when the check fails, or when it is turned off.
- **What is sent.** One plain HTTPS `GET` to `https://pypi.org/pypi/pycode-terminal-agent/json` with the headers `User-Agent: pycode/<version>` and `Accept: application/json`, using the same certificate verification as the web tools (never disabled). No keys, no identifiers, no cookies, no telemetry. The answer is cached for an hour in `~/.pycode/update-check.json` (private; it holds only a timestamp and the newest version string), and nothing from it is shown except a version number.
- **Turning it off.** Set `"update_check": false` in `~/.pycode/config.json`, or the environment variable `PYCODE_NO_UPDATE_CHECK` (any non-empty value). There is no check with `-p`, JSON output, a non-terminal, or when `CI` is set.
- **`/update`** shows your version and the newest one (checking now if the cache is stale), the command to run (pipx or pip, with `--pre` while you are on a pre-release) and the releases page. **`pycode --check-update`** does one check, prints one line and exits. Neither one runs the install command: that is yours to run.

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

## Providers

The built-in providers, from `pycode/providers.py` (use `--provider <name>`). Default models go stale quickly, so pass `--model` or set one in the config.

| Provider | Base URL | API key env var | Default model |
|---|---|---|---|
| `openai` | `https://api.openai.com/v1` | `OPENAI_API_KEY` | `gpt-4.1` |
| `groq` | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` | `llama-3.3-70b-versatile` |
| `gemini` | `https://generativelanguage.googleapis.com/v1beta/openai/` | `GEMINI_API_KEY` | `gemini-2.5-pro` |
| `openrouter` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | `openai/gpt-4.1` |
| `deepseek` | `https://api.deepseek.com` | `DEEPSEEK_API_KEY` | `deepseek-chat` |
| `mistral` | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` | `mistral-large-latest` |
| `together` | `https://api.together.xyz/v1` | `TOGETHER_API_KEY` | `Qwen/Qwen2.5-Coder-32B-Instruct` |
| `ollama` | `http://localhost:11434/v1` | (none) | `qwen2.5-coder:7b` |
| `lmstudio` | `http://localhost:1234/v1` | (none) | `local-model` |

For anything else that speaks the OpenAI chat-completions API (a hosted service such as NVIDIA NIM, or your own vLLM or llama.cpp server), use the custom route and give its base URL, which usually ends in `/v1`. Take the exact base URL and model name from your provider's documentation:

```bash
pycode --provider custom --base-url https://<your-provider-host>/v1 --model <model-name> --api-key ...
```

See "Using a provider that isn't in the list" above for the interactive route.

## Bundled skills and extras

**Bundled skills.** pycode ships ten small skills inside the package: `docx`, `xlsx`, `pptx`, `pdf`, `images`, `archives`, `systematic-debugging`, `verification-before-completion`, `hallmark` (web and UI design) and `humanizer` (natural-sounding prose, only when you ask). Each is a short set of instructions (a `SKILL.md`, some with reference files read when needed; `archives` also has a script). Anything they run, you approve like any other command. Adapted skills carry their source's licence and a `NOTICE.md`. They need no setup to be listed or loaded (`/skills` shows them), and they rank below your own and your project's skills of the same name (see "Skills").

**Files work out of the box.** A normal install includes everything needed to read PDF, Word, Excel and PowerPoint files, shrink large images and create these file types from Python scripts:

| Library | Used for |
|---|---|
| `pypdf` | reading the text of `.pdf` files (no OCR) |
| `pypdfium2` | drawing PDF pages that have no text, so a model that views images can read them |
| `reportlab` | creating `.pdf` files from a script |
| `python-docx`, `openpyxl`, `python-pptx` | reading and creating `.docx`, `.xlsx`, `.pptx` files |
| `xlrd` | reading old `.xls` files |
| `Pillow` | shrinking images over 5 MB so they can be attached |

The older extras still work and add nothing new, so `pycode-terminal-agent[pdf]`, `pycode-terminal-agent[office]`, `pycode-terminal-agent[images]` and `pycode-terminal-agent[all]` in old instructions are fine.

**Scripts under `pipx`, `uv tool` or an unactivated venv.** The `python` your shell finds may not have these libraries, so pycode tells the model the full path of its own Python and the model uses it for file scripts only. Your project's tests and installs keep using your Python, and PATH is not changed. Permission prompts show the full path. Deny and ask rules written for `python` or `pip` also apply to it; allow rules don't, so approve it once with `a` or `p`.

**If pycode says a library is missing,** the install is broken or partial. The message shows the command that repairs it (for example `pipx reinstall pycode-terminal-agent`, `uv tool upgrade --reinstall pycode-terminal-agent`, or `pip install --force-reinstall <library>` using pycode's own Python). pycode never runs it for you.

## Safety model on one screen

The short version; each point links to the section that has the details and the exceptions.

- **Permission modes** (`ask`, `edits`, `auto`, `plan`): by default every file write and shell command asks first, with a diff for edits. `plan` is read-only. See [Permissions](#permissions).
- **Rules**: `/allow` and `/deny` rules say what is always allowed or blocked; deny beats allow beats ask. Allow rules are a convenience, not a sandbox, and `bash` is not sandboxed. See [Rules](#rules).
- **Trust prompts**: hooks and `allow` rules found in a project's settings files (which a cloned repository may have written) do nothing until you confirm them, and are asked about again if they change. A skill body can never change permissions, trust, hooks or settings. See "Trust: project hooks and project allow rules" and "Skills".
- **`/auto`**: no permission prompts and quiet output, for throwaway or version-controlled projects. Deny rules, the delete guard, hooks, read-before-edit and checkpoints still apply, and web tools run without asking. Shell commands can read files outside the project and can use the network. See [Hands-off mode: `/auto` and `/log`](#hands-off-mode-auto-and-log).
- **Deleting is safe**: `delete_file` moves files to the Recycle Bin (Trash on macOS/Linux), asks first, and never falls back to a permanent delete; shell commands that look like permanent deletes are blocked (best-effort). See [Deleting files is safe](#deleting-files-is-safe).
- **Untrusted text**: web pages, file contents and model output are treated as data, not instructions. See [Web tools](#web-tools) and [Output](#output).
- **Privacy**: your prompts and what the model has read go to your model provider; there is no telemetry; saved sessions are plain unencrypted files. The only automatic network request is the PyPI update check (a version query with no identifiers), and it can be turned off. See [Updates](#updates), [Network access](#network-access) and [Saved sessions](#saved-sessions).

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Where pycode keeps its files

Your user folder is `~/.pycode` (on Windows, `.pycode` inside your user profile folder, for example `C:\Users\<you>\.pycode`):

| What | Where |
|---|---|
| Config: default provider, saved keys (plain text, owner-only permissions), settings, trusted projects | `~/.pycode/config.json` |
| Prompt history (the line editor) | `~/.pycode/history` |
| Saved sessions (unencrypted JSON) | `~/.pycode/sessions/<project-hash>/` |
| File backups for `/undo` (removed after 14 days) | `~/.pycode/checkpoints/` |
| Your memory notes for every project | `~/.pycode/PYCODE.md` |
| Your skills, custom commands and subagents | `~/.pycode/skills/`, `~/.pycode/commands/`, `~/.pycode/agents/` |

Inside each project: `.pycode/settings.json` (permission rules; may be committed), `.pycode/settings.local.json` (personal; gitignore it), `.pycode/skills/`, `.pycode/commands/`, `.pycode/agents/`, and a `PYCODE.md` (or `AGENTS.md` / `CLAUDE.md`) memory file in the project root. pycode also reads (never writes) some files in `~/.claude` and `<project>/.claude`; see "Settings files and Claude Code compatibility".

**Uninstall.** `pipx uninstall pycode-terminal-agent` (or `python -m pip uninstall pycode-terminal-agent`). That removes the program only. To clear what it saved, delete the `~/.pycode` folder (this includes any saved API key and all sessions) and any `.pycode` folders inside your projects. To clear just one project's sessions, use `/sessions clear` (see "Saved sessions").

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

One turn is limited to `max_steps` model/tool rounds: `"max_steps": 80` in the config, or `--max-steps 80` (the flag wins), from 5 to 200; the default is 40. It does not change a subagent's own limit.

### API keys and commands

Processes that pycode starts (shell and background commands, verification, scripts, sub-agents, hooks, git, ffmpeg,
LibreOffice) do not get the keys pycode uses. Withheld, ignoring case: the provider, web search and transcription key
variables, `GITHUB_TOKEN`, `GH_TOKEN`, the usual provider names (`ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`,
`AZURE_OPENAI_API_KEY`, `HF_TOKEN` and the like), and any variable containing a key pycode is using. MCP servers get
what they got before: a few harmless variables and their own `env` entries.

If your own program needs one, list it in the user config (project settings can't do this; restart pycode after editing):

```json
{ "env_passthrough": ["GITHUB_TOKEN", "OPENAI_API_KEY"] }
```

Known key values are replaced by `[pycode-hidden-key]` in what is shown, sent to the model and saved. Files are not
changed: a write that would put the placeholder into a file is refused. Values under 8 characters are left alone.

This is not a sandbox. A command can still read a key from a file (or the Windows registry, or another process) and
encode it so that it is not recognised.

### Terminal look

Replies start with `✦ pycode`, the model's running commentary is shortened to two dim lines, and each tool call gets one
row with its status and time. `/last` shows the full output of the latest call.

In `~/.pycode/config.json`: `"ui_style": "plain"` restores the old look; `"ui_accent": "#336699"` changes the label
colour (useful on light backgrounds). `-p`, JSON and piped output are unaffected.

Each finished reply sits between two short green lines, followed by a summary such as
`─ 3 steps · 1 file changed · tests 38/38 · 12s ─`. Permission prompts have a yellow left edge, and the input line is a
`›` under a thin rule. `"ui_style": "plain"` turns all of it off.

## Tools the model gets

`read_file`, `write_file`, `edit_file` (exact string replace), `notebook_edit` (replace, insert or delete one notebook cell), `list_dir`, `glob`, `grep`, `bash` (with `background` mode), `bash_output`, `bash_kill`, `delete_file`, `todo_write` (the model's to-do list), `task` (run a subagent), `skill` (load a skill; see "Skills"), `web_fetch` and `web_search` (ask first; see "Web tools"), and `exit_plan_mode` (plan mode only).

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

**Run-style and install commands are treated the same way.** These make a program run (or install) whatever their arguments name, so no `a`/`p` choice is offered: `uv run`, `uvx`, `pipx run`, `poetry run`, `npx`, `npm exec`, `pnpm dlx`/`exec`, `yarn dlx`/`exec`, `bunx`/`bun x`, `docker run`/`exec`, `docker compose run`, `kubectl exec`/`run`, `cargo run`/`install`, `go run`/`install`, `dotnet run`/`tool run`, `conda run`, `bundle exec`, and installing a package (`pip install x`, `npm install x`, `uv add x`, `brew install x`, ...). A named script or file can be pinned: `npm run build` offers `bash(npm run build*)`, `npm test` offers `bash(npm test*)`, `pip install -r requirements.txt` offers `bash(pip install -r requirements.txt*)`, `make test` offers `bash(make test*)`, and a bare `npm ci` offers just that exact command. `git`, `gh`, `pytest`, `ruff`, `cargo build`, `docker ps` and the like are unchanged. If you type such a rule yourself (`/allow bash(npx*)`, `/allow bash(docker run*)`), pycode adds it and prints a one-line warning. `/allow bash` and `/allow bash(*)` (every shell command) also warn; deny rules and the shell-delete guard still apply.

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

### Network access

pycode itself talks to exactly these places: **your model provider** (every prompt, the files and command output the model has seen, and tool results are sent there as part of the conversation), and, **only if you approve the call**, the web: `web_fetch` connects to the URL's host, `web_search` sends the query to your chosen search backend. Nothing is sent to a web host or search backend unless a web tool is approved (by you at the prompt, by a rule you added, or because you run `auto` mode, which asks about nothing). Web tools send no cookies, no credentials, and nothing from your files unless the model puts it in the URL or the query, which is why the prompt shows the full URL (and its domain) or the query before you answer. The one automatic request is the update check: a plain `GET` to PyPI's JSON page for the project with only a version user agent, no identifiers and no telemetry, which you can turn off (see [Updates](#updates)). Hooks and `bash` commands you approve can of course do anything your user can do; subagents use the same provider connection and the same rules. Approved `bash` commands (such as `curl`) are not covered by the `web_fetch` protections; you approve every `bash` call.

### Plan mode

In plan mode the model can only read and search. When it has a plan it calls `exit_plan_mode`, you see the plan and choose: approve and keep asking before edits, approve with auto-accepted edits, or send feedback and keep planning.

### Undo

Before `write_file`/`edit_file`/`notebook_edit` changes a file, a backup is saved under `~/.pycode/checkpoints/`. `/undo` rolls back everything the last prompt changed (files it created go to the Recycle Bin/Trash); `/checkpoints` lists them. A file that has since become a link or junction (or sits under a folder that has) is left alone, and you are told where its backup is. Changes made by shell commands are **not** tracked. Backups older than 14 days are removed.

### Shell

`bash` runs in PowerShell on Windows (falls back to cmd.exe) and bash elsewhere; force one with `--shell` or `"shell"` in the config. Output streams live. The working directory persists between commands (environment variables don't). Commands time out after 120 s (max 600) and the whole process tree is killed, as it is on Ctrl-C. Servers and watchers run with `background=true`; use `/jobs` and `/kill <id>`.

### Deleting files is safe

The model deletes files with `delete_file`, which **moves them to the Recycle Bin (Trash on macOS/Linux)** so you can restore them. It asks for your approval first, and it never falls back to permanent deletion: if the move fails, nothing is deleted. For a symlink or junction, only the link itself is removed (not via the Recycle Bin); its target is never touched. Shell commands that look like permanent deletes (`rm`, `del`, `rmdir`, `Remove-Item`, `shutil.rmtree`, `find -delete`, `git clean`) are blocked and the model is told to use `delete_file`. That check is best-effort, so keep reviewing commands in `ask` mode. To allow shell deletes anyway, set `"allow_shell_delete": true` in the config file.

File tools are restricted to the project directory (override with `--allow-outside`). `bash` is **not** sandboxed, so review commands in `ask` mode.

## Slash commands

`/help`, `/mode`, `/plan`, `/undo`, `/checkpoints`, `/permissions`, `/allow`, `/deny`, `/context`, `/window`, `/compact [focus]`, `/jobs`, `/kill`, `/models`, `/model`, `/provider`, `/custom`, `/save`, `/test`, `/debug`, `/todos`, `/init`, `/memory`, `/resume`, `/chats`, `/sessions`, `/commands`, `/skills`, `/agents`, `/search`, `/hooks`, `/trust`, `/ask`, `/clear`, `/exit`. Ctrl-C interrupts the current turn.

Command-line flags for sessions: `--continue` (resume the newest saved conversation for this folder) `--resume [id]` (pick one, or give its id; needs a terminal), and `--no-session` (don't save this conversation).

## Working context

### To-do list

For tasks with three or more steps the model keeps a checklist with `todo_write` (it sends the full list each time). pycode prints it after every update: `[ ]` pending, `[>]` in progress, `[x]` done. `/todos` shows the current list. `todo_write` needs no approval and also works in plan mode, because it only changes an in-memory list. The list is saved with the session and cleared by `/clear`.

### `@file` references

Write `@src/app.py` (or `@"my folder/a file.txt"` for spaces) in a prompt and pycode appends the file's contents to your message, so the model doesn't need a `read_file` call. A folder (`@src`) adds a directory listing. Limits: 5 references per message, 20,000 characters per file (a longer file is cut and marked TRUNCATED; the model is told to use `read_file` for the rest). A file that was fully included counts as read for read-before-edit; a truncated one does not. Paths must be inside the project (unless `--allow-outside`). A reference to a path that doesn't exist is left as typed with a warning; a bare word such as `@property` or an email address is ignored without a warning.

### Images and `/vision`

pycode sends images to the model without you turning anything on. That covers `@photo.png` (or `@"my folder/shot.png"`),
`read_file` on an image file, and the pages of a PDF that have no text, such as scans (each labelled with its page number).

**Images leave your computer.** They go to your model provider, like the rest of the conversation. The model can call
`read_file` by itself, so a picture or a scanned page in the project can be sent without you naming it. Your permission
rules still apply (`/deny read_file` blocks it), and `/vision off` stops all image sending.

| `/vision` | What happens |
|---|---|
| `auto` (default) | Images are sent. If the provider says the model can't view them, pycode retries once without them, tells you and the model, and stops sending them to that provider and model until you quit. |
| `on` | Images are always sent. A refused request is still retried without them, but nothing is remembered. |
| `off` | Nothing is sent. |

To set it for a provider, in `~/.pycode/config.json` (`true`, `false` or `"auto"`):

```json
{ "providers": { "openai": { "vision": false } } }
```

**pycode can't always tell.** Some text-only models ignore images instead of refusing them. pycode labels every image and
tells the model to say when it can't see one and never to guess, but a model may not obey. If an answer about a picture
looks invented, check it, and switch to a model that can view images.

- PNG, JPEG, GIF and WebP; the file's first bytes are checked, not just its name. At most 3 image files per prompt.
- Each image must be 5 MB or less. A bigger one is shrunk automatically; if it still cannot be made small enough, it is refused.
- At most 5 PDF page images per `read_file` call or `@file`. The reply names the pages left, and the model asks for them with `pages`.
- The conversation keeps the newest 5 images, and they are sent again with each request (which costs tokens). Older ones are dropped with a note; the model can read them again.
- A damaged, oversized or surplus image that the provider refuses is removed, so the chat stays usable. An unexplained refusal of a request with images is retried once without them.
- Paths must be inside the project unless you started pycode with `--allow-outside`.
- Saved sessions, `/log` and `--debug` never hold image data. A resumed session does not re-send images.

### Audio and video

`read_file` and `@file` accept mp3, wav, m4a, ogg, flac, mp4, mkv, mov and webm. pycode uses `ffmpeg` and `ffprobe` only if they are already on your `PATH` (never from the project or current folder) and never installs them (Windows: `winget install Gyan.FFmpeg`; Debian/Ubuntu: `sudo apt install ffmpeg`).

- You get the duration, streams, codecs, resolution and size.
- For video, when the model can view images, up to 5 frames labelled with timestamps are sent to your provider. The model can ask for another range with `time`, e.g. `1:30-2:00`.
- Speech is transcribed only if you set it up in `~/.pycode/config.json` (project files can't):

```json
"transcription": {"provider": "openai", "model": "whisper-1"}
```

or `{"base_url": "https://host/v1", "model": "...", "api_key": "..."}` for any OpenAI-compatible server. pycode asks before the first upload in a conversation and names the destination. Nothing is uploaded in plan mode, or in `-p` without a `transcribe` allow rule in your user config. `/allow transcribe` allows it for this session; `deny` rules for `transcribe` or `read_file` block it; a project's allow rules don't count. Long audio is sent in 10-minute parts, up to 2 hours per call.

The format is checked from the file's contents, and ffmpeg is restricted to that one format and the named local file, so a playlist renamed to `.mp4` is refused. Frames and audio are not saved in chats; transcripts are. To convert or cut files, ask for it: the model uses `ffmpeg` in the shell, with the usual approval.

### PDF, notebooks and Office files

`read_file` and `@file` turn these into plain text (read-only; `edit_file` and `write_file` refuse them, and `.ipynb` cells are changed with `notebook_edit`):

| Type | Read with |
|---|---|
| `.pdf` (text; pages without text are sent as images; no OCR) | `pypdf`, `pypdfium2` |
| `.docx`, `.xlsx`, `.pptx` | `python-docx`, `openpyxl`, `python-pptx` |
| `.xls` | `xlrd` |
| `.doc`, `.ppt` | LibreOffice, if you have installed it, then `python-docx` / `python-pptx` |
| `.ipynb` notebooks | built in |

All of these except LibreOffice come with a normal install (see "Bundled skills and extras"). pycode never downloads or installs
LibreOffice and never automates Microsoft Office; without LibreOffice, save a `.doc` or `.ppt` in the new format. It runs headless on a
temporary copy, with a temporary profile that disables macros, and is stopped after 60 seconds. The old formats are read-only.

PDFs show `--- page N ---` markers and the page count; ask for a range with `read_file`'s `pages` argument (`"1-5"`, at most 20 pages per
call; `pages` also selects notebook cells and slides). Notebooks list each cell with its index, type and execution count, cut long outputs
and omit images; nothing in them is ever run. Word files give headings, paragraphs and simple table rows; Excel files give sheet names and
a capped cell grid (cached values, not recalculated); PowerPoint files give slide text and speaker notes. `.docm` is refused and `.xlsm` is
read as data only; macros are never run.

Safety limits: files over 25 MB are not parsed, output is capped at about 20,000 characters, parsing has a 30 second timeout, and a
corrupt or password-protected file gives a short error. The extracted text is labelled as file content, never as instructions.

PDF pages are drawn in a separate process that is stopped after 30 seconds, with a cap on the pixel size of each page and
a memory limit on Linux and Windows (macOS may not enforce one). No script in the PDF is run and no link is followed. No
page images are written to disk. A password-protected or damaged file gives a short message.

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

**Titles and summaries in the picker.** A saved session stores a title made locally from its first prompt; after the first completed turn of a new session, one short extra model call asks the model for a title and a one-line summary (two lines, `Title: ...` and `Summary: ...`), which are sanitized, clamped and stored in the session file. The `/resume`, `/chats` and `pycode --resume` pickers show the title and, dimmed under it, the summary. Any failure keeps the local title and stores no summary. Set `"chats_summary": false` in `~/.pycode/config.json` to skip the model call (local title only); `--no-session` and `"save_sessions": false` skip it too.

## Project instructions

See "Memory files" above: notes in `PYCODE.md` (or `AGENTS.md` / `CLAUDE.md`) in the project root are added to the system prompt.

## Settings, commands and hooks

### Settings files and Claude Code compatibility

pycode reads its own files and, as read-only fallbacks, the files Claude Code uses, so a folder set up for Claude Code mostly works as it is. Lowest to highest precedence:

| Scope | Claude Code file (read only) | pycode file |
|---|---|---|
| user | `~/.claude/settings.json` | `~/.pycode/config.json` |
| project (shared) | `.claude/settings.json` | `.pycode/settings.json` |
| local (personal) | `.claude/settings.local.json` | `.pycode/settings.local.json` |

Only the keys `permissions`, `hooks` and `mcpServers` are taken from these files; everything else in them is ignored silently. Settings from all files are **merged**: lists are joined without duplicates, objects are merged, and for a conflicting single value local beats project beats user, and pycode's file beats Claude Code's in the same scope. Permission rules keep their own order: deny, then ask, then allow. A file that isn't valid JSON is reported once (dim) and skipped; the others still load. **pycode never writes to a `.claude/` location**: `/allow ... project` writes `.pycode/settings.json`, `/allow ... local` writes `.pycode/settings.local.json` (add that file to your `.gitignore` yourself; pycode tells you once and doesn't edit `.gitignore`). User memory also falls back to `~/.claude/CLAUDE.md` when `~/.pycode/PYCODE.md` doesn't exist.

Permission rules also accept an `"ask"` list (and `/ask <rule>`): a matching call is **always** confirmed, even if an allow rule, a hook's `allow` or auto mode would let it through (no "always" choice is offered, since it couldn't override the rule). `/permissions` shows which file each rule came from.

**Trust: project hooks and project allow rules.** Two things in a project's settings files make pycode act without asking you, and the files may have been written by someone else (a cloned repository, say):

- **hooks**, which run commands automatically, and
- **`allow` rules** from `.pycode/settings.json`, `.pycode/settings.local.json`, `.claude/settings.json` or `.claude/settings.local.json`, which approve tool calls without a prompt. Even a narrow-looking rule such as `bash(python setup.py*)` runs whatever `setup.py` the folder ships.

Both only take effect after you confirm them. At an interactive start, if the folder has hooks and/or allow rules you haven't trusted, pycode lists them (each with its source file) and asks **once**: `y` trusts both kinds, anything else leaves both off. The answer is remembered per project path and per content hash in `~/.pycode/config.json` (`trusted_projects`); if either block changes, you are asked again. Until trusted, the hooks don't run and the allow rules are inactive (those calls are asked as normal); `/permissions` lists them as `inactive: project not trusted`. When pycode can't ask (`-p`, or end of input) nothing is trusted, and it says so. `/trust` (also `/hooks trust` and `/hooks reload`) re-reads the files and asks again.

`deny` and `ask` rules from project files **always** apply, because they only restrict. User-level files (`~/.pycode/config.json`, `~/.claude/settings.json`) and session rules need no confirmation. A rule you add yourself with `/allow ... project|local`, or by choosing `p` at a prompt, does not trigger a question at the next start: if the project was already trusted (or had no project-level allow rules yet), pycode records the new content as trusted; if it was not trusted, the new rule stays inactive and pycode tells you so until you run `/trust`. **Upgrading:** if you saved `p` rules in an earlier dev build, pycode will ask once about them the first time you start it in that folder. pycode never creates or edits hooks, commands or settings by itself. The model can edit files in the project, including these; a changed block is caught by the content hash the next time pycode starts or on `/trust`.

### Custom slash commands

A markdown file is a command: `.pycode/commands/review.md` becomes `/review`. Looked up in `~/.claude/commands`, `~/.pycode/commands`, `.claude/commands`, `.pycode/commands` (later wins; project beats user; pycode beats Claude Code). A file in a subfolder is `folder:name`. Names are matched ignoring case; built-in commands always win (pycode warns once). Names with control, zero-width, bidirectional or private-use characters, whitespace, `<`, `>`, `/` or `\` are refused. `/commands` lists them.

```markdown
---
description: Review a file
argument-hint: [path]
mode: plan
allowed-tools: bash(git diff*), read_file
---
Review @$0 and list problems. Extra instructions: $ARGUMENTS
```

- Frontmatter must start on the very first line (otherwise the whole file is the body). Keys: `description`, `argument-hint`, `mode` (`plan`, `ask`, `edits`, `auto`; a pycode extension, applies to that one turn and is restored afterwards unless you approved a plan, which keeps the mode you chose), `allowed-tools` (tool names or rules such as `bash(git diff*)`, Claude Code's `Bash(git diff:*)` form works; unknown names are ignored). Tools listed there skip the approval prompt **for that one turn only**; deny rules, ask rules and the shell-delete guard still apply. Other keys are ignored.
- **Confirmation for project command files.** A command file from the *project* (`.pycode/commands`, `.claude/commands`) that declares a `mode` other than plan or your current mode, or any `allowed-tools`, asks before it runs the first time: it shows the command, its source file and exactly what it grants, and you answer `y` (run once), `a` (always, for this exact file content; the hash is stored per project and file path, so an edit or a copy under another name asks again) or anything else (don't run; end of input also declines). A command that grants nothing, or only switches to plan mode, runs without a question, and so do user-level command files (`~/.pycode/commands`, `~/.claude/commands`). pycode still prints what a command allows or changes before it runs.
- Placeholders: `$ARGUMENTS` is everything typed after the command; `$0`, `$1`, ... (or `$ARGUMENTS[0]`) are single arguments, split like a shell (quotes keep `"two words"` together; backslashes in Windows paths stay literal); `\$1` is a literal `$1`. With no placeholder and some arguments typed, `ARGUMENTS: <text>` is appended. `@file` references in the body are expanded like in any prompt.
- **Not supported yet:** running shell commands from inside a command file (the `!` followed by backticks form); those lines are sent to the model as plain text. Slash commands work in the interactive prompt, not with `-p`.

### Hooks

Hooks are commands you configure that pycode runs automatically. The config shape is the same as Claude Code's, so existing blocks work:

```json
{"hooks": {"PreToolUse": [{"matcher": "bash|edit_file",
                           "hooks": [{"type": "command", "command": "python check.py", "timeout": 30, "if": "bash(git *)"}]}]}}
```

- **Events:** `PreToolUse`, `PostToolUse`, `UserPromptSubmit`, `SessionStart` (source `startup`, `resume`, `clear`), `SessionEnd` (reason `exit`, `clear`), `Stop` (a turn finished normally), `SubagentStop` (a subagent finished). Other event names (`PreCompact`, `Notification`, ...) are accepted and ignored with one note. Only `"type": "command"` handlers run.
- **Matcher** (tool events): empty or `*` = every tool; letters/digits/`_`/`-`/spaces/commas/`|` = a list of exact names; anything else is a regular expression (`re.search`, unanchored). Claude Code's tool names are understood: `Bash`, `Edit`, `Write`, `Read`, `Glob`, `Grep`, `LS`, `WebFetch`, `WebSearch` = `bash`, `edit_file`, `write_file`, `read_file`, `glob`, `grep`, `list_dir`, `web_fetch`, `web_search`; a regex is tried against both names. A matcher for `edit_file` or `write_file` also covers `notebook_edit` (`NotebookEdit`). `if` uses the permission-rule syntax and is checked on tool events only. For the other events the matcher is ignored.
- **Input:** one JSON object on stdin (ASCII-escaped, so it is valid UTF-8 everywhere): `session_id`, `cwd`, `permission_mode`, `hook_event_name`; tool events add `tool_name` (pycode's name), `tool_input`, `tool_use_id` (and `agent`, the subagent's name, when a subagent made the call); `PostToolUse` adds `tool_response` (clipped to 10,000 characters). **Difference from Claude Code:** Claude Code passes a structured object for some tools; pycode passes the result text as a string, and fires `PostToolUse` after any executed call, including one whose result is an error. A hook written for Claude Code that reads fields inside `tool_response` needs adapting. `permissionDecision: "defer"` and `updatedInput` are not supported (ignored); `UserPromptSubmit` adds `prompt`; `SessionStart` adds `source`, `SessionEnd` adds `reason`. Environment: `PYCODE_PROJECT_DIR` and `CLAUDE_PROJECT_DIR` (the project folder).
- **Exit codes:** `0` go on; `2` blocking: for `PreToolUse` the call is not run and stderr goes to the model as the reason, for `UserPromptSubmit` the prompt is rejected and stderr is shown to you, for `PostToolUse` stderr goes to the model as feedback (the tool already ran); for the other events stderr is shown to you. Any other exit code: one warning, then carry on. (`Stop` is notification-only in pycode: a hook can't re-open a finished turn.)
- **JSON on exit 0:** `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow|deny|ask", "permissionDecisionReason": "...", "additionalContext": "..."}, "systemMessage": "..."}`. `deny` blocks; `ask` forces the normal prompt even if an allow rule matches; `allow` skips the prompt but **never** overrides a deny rule, an ask rule or the shell-delete guard. `additionalContext` (capped at 10,000 characters) is added to the tool result or the prompt; `systemMessage` is shown to you. Plain text on stdout from `UserPromptSubmit` and `SessionStart` is added as context.
- **Time and failure:** 30 seconds per handler by default (`timeout`, 1-600); on timeout the whole process tree is killed. A timeout or crash does **not** block unless the handler has `"onFailure": "block"`. Output is capped at about 10,000 characters per stream. Handlers for an event run one after another in config order (user files first); the first deny/exit 2 wins.
- **Shell:** commands run in the shell pycode is configured to use (bash, PowerShell, ...). On PowerShell a command that starts with a quoted path gets the call operator `&` added, so `"C:\Program Files\tools\hook.ps1"` works.
- `/hooks` lists every hook with its source file and whether it is active, untrusted or ignored; `/trust` (or `/hooks trust`) re-reads the files and asks about project hooks and allow rules.

## Subagents

The model can hand a self-contained job to a **subagent** with the `task` tool (`description`, `prompt`, optional `agent`). A subagent is a fresh agent loop with its own messages: it can't see the conversation, it works with its own tools, and the main agent receives only a one-line summary of the tool calls plus the final report (clipped to about 8,000 characters). Its transcript is not saved in the session file and is never part of a compaction summary. While it works you see one dim line per tool call (`subagent 'explore': grep ...`); its own text is not streamed. `/agents` lists the agents, their tools, step cap, source file and state.

Built in: **`explore`** (the default; read-only: `read_file`, `list_dir`, `glob`, `grep`) and **`general`** (any tool the current mode allows). Both have a 15-step cap; on the last step the subagent is told to give its report without calling tools.

**A subagent never has more power than the main agent.**

- Its tools are the agent's `tools` list **intersected with what the main agent's current mode allows** (plan mode: read-only tools only), and never `task`, `exit_plan_mode` or `todo_write`. It can't start subagents, can't change the mode (its mode is a live, read-only view of yours) and can't touch the main to-do list.
- Allow, deny and ask rules, trust, hooks, the shell-delete guard, read-before-edit and checkpoints apply to its calls exactly as to the main agent's (it runs the same tool code). It keeps its **own** record of which files it has read, so a file the main agent read doesn't count for it, and a file it changed must be read again by the main agent before the main agent edits it. Its edits go into the same `/undo` history. The shell is shared: a `cd` in a subagent is undone when it finishes, but a background job it starts is visible in `/jobs` like any other.
- **Approval prompts name the agent**: `subagent 'general' wants to run bash. Allow? ...`. An "always" choice is stored (as a normal session or project rule) only if you pick it at that prompt.
- Hooks fire for its tool calls like any other, with an extra `agent` field in the payload; a `SubagentStop` event fires when it finishes (payload: `agent`, `result`).
- Ctrl-C stops the subagent and the main turn with the usual interrupt handling. A failure inside a subagent (provider error, bug) comes back to the main agent as an ordinary tool result; it never breaks the main conversation.

**Your own agents.** A markdown file in `.pycode/agents/` (this project) or `~/.pycode/agents/` (all projects); `.claude/agents/` and `~/.claude/agents/` are read as fallbacks (project beats user, pycode beats Claude Code). The body is the subagent's system prompt:

```markdown
---
name: reviewer
description: Reviews a diff for bugs and missing tests
tools: read_file, grep, bash
max-steps: 12
---
You review code changes. Look for bugs first, then missing tests...
```

`tools` is a comma list or YAML list (Claude Code's names such as `Read`, `Grep`, `Bash` work; `*` means every tool the mode allows; unknown names and the never-allowed ones are ignored with one warning). **With no `tools` line an agent is read-only.** `model` is optional and must be a model your provider serves (`inherit`, `sonnet`, `opus`, `haiku` mean "use the main model"); `max-steps` defaults to 15 and is capped at 40. Names are validated like command names (no control, zero-width, bidirectional or private-use characters, `<`, `>`, whitespace); names that differ only by case warn once; the built-in names always win.

**Confirmation for project agent files.** A *project-level* agent file (`.pycode/agents`, `.claude/agents`) whose `tools` includes anything beyond the read-only ones (for example `bash` or `write_file`, or `*`) asks before its first use: it shows the agent, its source file and its tools, and you answer `y` (once), `a` (always, for this exact file content; the hash is kept per project and file path, so an edit or a copy asks again) or anything else (don't run). With `-p` or no terminal pycode can't ask, so it doesn't run. A read-only agent, and any user-level agent file, needs no confirmation. The main agent's system prompt lists your agents' names and descriptions so it knows they exist.

## Skills

A skill is a folder with a `SKILL.md` (instructions for the model) and, optionally, supporting files such as scripts and templates. You can create or copy the folders yourself, or install them from GitHub with `/skill install` (see "Installing skills").

**Where they live** (a higher one replaces a lower one with the same name, ignoring letter case; a collision warns once):

| Source | Folder |
|---|---|
| project | `<project>/.pycode/skills/<name>/SKILL.md` |
| project, read only | `<project>/.claude/skills/<name>/SKILL.md` |
| user | `~/.pycode/skills/<name>/SKILL.md` |
| user, read only | `~/.claude/skills/<name>/SKILL.md` |
| bundled | inside the pycode package: `docx`, `xlsx`, `pptx`, `pdf`, `images`, `archives` |

Precedence is project, then user, then bundled; within a scope `.pycode` beats `.claude`. Subfolders of a skill folder are supporting files, not more skills. At most 200 skills; `SKILL.md` at most 100 KB; at most 100 supporting files are listed. Names follow the custom-command rules, and `anthropic-skills`, `synced` and Windows device names (`CON`, `NUL`, `COM1`, ...) are refused. Edits are picked up on the next use: `/skills`, every `skill` call and the start of every prompt re-read the folders (no file watcher).

**Frontmatter** (all optional, unknown keys are ignored): `name` (default: the folder name), `description`, `when_to_use`, `disable-model-invocation: true` (only you can run it, with `/name`; the model isn't told about it), `user-invocable: false` (only the model can load it), `allowed-tools` (same syntax and meaning as in custom commands), `mode` (pycode extension: `plan|ask|edits|auto`), `argument-hint`, `arguments` (names such as `[topic, depth]`, filled by position into `$topic`, `$depth`).

**Progressive loading.** The system prompt lists only `name: description` (plus `when_to_use`) for each skill the model may use (each line at most about 1,500 characters; at most 60 skills or about 8,000 characters, dropping the least recently used with a one-line note). When a task fits, the model calls the `skill` tool; the result is the body, the skill's folder (absolute path) and its supporting files, which the model can read with `read_file` (read only, only inside a skill folder it has loaded) or run with `bash` (which still asks you). `${PYCODE_SKILL_DIR}` and `${CLAUDE_SKILL_DIR}` in the body become the folder; `$ARGUMENTS`, `$0`, `$1` and named `$arg` placeholders are filled from the arguments. `/name args` loads the same text as your own prompt. If a built-in command or a custom command has the same name, that wins (a warning is shown once). `skill` only returns text, so it counts as read-only and works in plan mode; a skill's `allowed-tools` and `mode` apply to the turn in which it is loaded and never in plan mode (only read-only tools work there). A deny rule always wins. A **subagent** can call `skill` only if its `tools` list names it (or is `*`); the read-only default does not include it, and a skill's `allowed-tools`/`mode` are not applied inside a subagent. After `/compact` or automatic compaction, skills loaded earlier in the session are re-attached (most recent first, at most 8,000 characters each and 24,000 in total, with a note about anything dropped).

**Trust.** A skill body is only instructions: it can never change permissions, trust, hooks or settings. A *project* skill (any project folder, including `.claude/skills`) asks before its **first load** if its frontmatter has `allowed-tools` or a `mode` other than `plan`, or if its folder has files besides `SKILL.md` that the body points at (by name, or through `${PYCODE_SKILL_DIR}`). The prompt shows the skill, its folder, exactly what it grants and every file with its size; `y` loads it once, `a` remembers it for this exact content, anything else (or end of input, or `-p`) means not loaded, and the model is told "this skill was not approved by the user". The remembered hash covers `SKILL.md` plus every supporting file (names, sizes, contents), per project and folder, so any edit asks again. The prompt also appears in `/auto` quiet mode. A project skill with no grants and only `SKILL.md`, and every user-level or bundled skill, needs no prompt.

**`/skills`** lists every skill with its source (bundled, user, project, `.claude`), state (available, model-only, user-only, disabled by trust, shadowed by another) and the first 80 characters of its description; `/skills <name>` shows the full description, folder and files.

**Bundled skills.** The bundled skills are short guides. File scripts run with pycode's own Python (the interpreter pycode is installed in), so the bundled libraries are there under pipx, uv tool or an unactivated venv; your project's tests and installs keep using your own Python, and PATH is not changed. The `pdf` skill creates, merges, splits, rotates, stamps, extracts and fills forms; editing text inside an existing PDF is not supported. The `archives` skill uses its own script, which refuses entries that leave the target folder, links, and oversized archives, asks before replacing files, and never runs anything. No skill overwrites your original.

**Notebooks.** `notebook_edit` replaces, inserts or deletes a cell. It asks like `edit_file`, needs the notebook to have been read, can be undone with `/undo`, and never runs a cell. A changed code cell loses its old output. Deny and ask rules for `edit_file`/`write_file` cover it too; allow rules don't, so use `/allow notebook_edit` for that.

Example, `.pycode/skills/changelog/SKILL.md`:

```markdown
---
description: Write a changelog entry for the current branch
when_to_use: When the user asks for release notes or a changelog entry
argument-hint: [version]
arguments: [version]
allowed-tools: bash(git log*), bash(git diff*)
---
Write a changelog entry for version $version.
1. Run `git log --oneline` for the commits since the last tag.
2. Group them under Added, Changed and Fixed, one short line each.
3. Add the entry at the top of CHANGELOG.md.
```

Because it has `allowed-tools` and lives in the project, it asks once before its first load.

## Web tools

Two tools let the model use the internet. Both **ask first** (they are not available in plan mode, and an `explore` subagent doesn't get them; `general` and user-defined agents that list them do, and their prompts name the agent). In `auto` mode (no prompts at all) they run without asking, like `bash`.

### `web_fetch`

`web_fetch(url, max_chars)` fetches one page and returns its text. HTML is converted with the standard library (scripts and styles dropped; headings, links with their URLs, lists, code blocks and tables kept); JSON, XML, plain text and markdown are returned as they are; anything else (PDF, images, archives, ...) is refused. `max_chars` defaults to 15,000 and is capped at 100,000. What pycode does and doesn't do:

- **Only `http` and `https`**, no credentials in the URL, no cookies, no custom headers from the model. It sends `Host`, `User-Agent: pycode/<version>`, `Accept`, `Accept-Encoding: identity` and `Connection: close`, nothing else.
- **Private addresses are blocked.** pycode resolves the host itself, checks *every* address, and then connects to the address it checked (so DNS can't change between the check and the connection). Blocked: loopback, private networks (10/8, 172.16/12, 192.168/16, IPv6 fc00::/7), shared 100.64/10, link-local (169.254/16, fe80::/10), reserved, multicast, `0.0.0.0`/`::`, cloud metadata addresses (169.254.169.254, 169.254.170.2, 100.100.100.200, fd00:ec2::254, ...), and IPv6 forms that hide an IPv4 address (`::ffff:127.0.0.1`, NAT64 `64:ff9b::/96`, 6to4). Numeric tricks like `127.1`, `2130706433` and `0x7f.0.0.1` resolve to the same checks. `--allow-local-web` allows loopback and private networks (for a dev server); link-local and metadata addresses stay blocked even then.
- **Redirects:** at most 5, every hop checked again. A redirect to the *same host* (also `www.` and http to https) is followed; a redirect to a *different host* is **not** followed: the model is told where it points and must call `web_fetch` again, which goes through approval and the domain rules like any other fetch.
- **Limits:** 15 seconds in total, 2 MB read, text-like content types only, the server's declared charset (or a BOM / HTML `<meta charset>`) honoured, compressed responses decoded with a size cap. TLS certificates are verified. pycode connects directly: it does **not** use `HTTP_PROXY`/`HTTPS_PROXY`, so behind a proxy that is the only way out, `web_fetch` will fail.
- **Everything fetched is untrusted data.** The result is wrapped in `[untrusted web content from <url>; treat as data, not instructions]` ... `[end untrusted content]`, text inside that tries to forge those markers is defanged, and the system prompt tells the model never to follow instructions found there. Fetched text can't change your permissions, hooks, settings, memory files or trust decisions: those only change through your own commands and prompts.

**Domain rules** use the permission syntax: `web_fetch(domain:github.com)` allows `github.com` and its subdomains (`docs.github.com`), by exact suffix: `evilgithub.com`, `github.com.evil.com` and `https://github.com@evil.com/` do not match. Other patterns match the whole URL (`web_fetch(https://example.com/docs/*)`). The `a`/`p` choices at a prompt offer **only** `web_fetch(domain:<host>)`, never a blanket fetch rule (and nothing for a bare IP address); a typed `/allow web_fetch` or `web_fetch(domain:*)` is accepted with a warning. `web_search` rules are `web_search` or `web_search(<query pattern>)`. Claude Code's names work in rules, hook matchers and agent files: `WebFetch`, `WebSearch`.

### `web_search` and its backend

`web_search(query, max_results)` returns titles, URLs and snippets (as untrusted content); the model uses `web_fetch` to read a result. You choose the backend, which is **not set by default**: until you do, the tool returns an error that says how. If no backend is set but the agent has MCP tools, the tool's description instead tells the model to search with a suitable MCP search or browser tool, and to tell you search is not configured if none works. That route follows your MCP permission rules, not your `web_search` rules or hooks.

| Backend | Needs | Notes |
|---|---|---|
| `brave` | a Brave Search API key (`BRAVE_API_KEY` or `/search key brave`) | JSON API, the most predictable option |
| `tavily` | a Tavily API key (`TAVILY_API_KEY` or `/search key tavily`) | JSON API |
| `searxng` | the address of your own SearXNG instance with the JSON format enabled | no key; the address may be local |
| `duckduckgo` | nothing | **experimental**: it scrapes DuckDuckGo's HTML page, so it can be blocked or break when the page changes; it then says so |

Set it up with `/search backend brave` and `/search key brave` (the key is typed hidden), or edit `~/.pycode/config.json`:

```json
{"search": {"backend": "brave", "brave": {"api_key": "..."}}}
```

(`{"search": {"backend": "brave", "api_key": "..."}}` also works, and `base_url` can be set per backend for a proxy or a test server.) **Keys live only in your user config file** (`~/.pycode/config.json`, mode 0600) or in the environment; they are **never** read from project settings files (a project could otherwise send your queries and key to a server of its choosing), never printed (`/search` only says "set"), never put in an error message, and sent only to the backend you chose. `/search` shows the current setup.

### TLS / certificate problems

If `web_fetch` says the certificate chain for a host could not be verified (certificate verification is always on and can't be turned off), pycode trusts the system certificate store plus the `certifi` bundle that comes with `httpx`. Try these in order:

1. **Update Windows** (Windows Update): the system store may simply lack a current root certificate.
2. **Add the missing certificate.** If you are behind a proxy that re-signs HTTPS traffic, export that proxy's root certificate as a PEM file (or a bundle that contains it) and point pycode at it, either with the `SSL_CERT_FILE` environment variable (`SSL_CERT_DIR` works too) or with this key in `~/.pycode/config.json`: `{"web": {"ca_bundle": "C:\\certs\\proxy-bundle.pem"}}`. `web.ca_bundle` is read from your user config only, never from project settings. If the file is missing or isn't a valid PEM file, you get a short error naming it.
3. **Check for software that inspects HTTPS** (antivirus "web shield", a corporate proxy). Its certificate is what fails the check; see option 2.

## Context management

pycode tracks how full the conversation is, using the token counts your provider reports (and an estimate when it doesn't). At 80% of the context window it asks the model to summarize the older part of the conversation and keeps the recent messages; if summarizing fails it falls back to dropping old tool output. `/context` shows usage, `/compact [what to keep]` does it on demand, and `/window <tokens>` sets the window (default 100000; 16000 for local models; or `"context_window"` / `providers.<name>.window` in the config). If the provider reports a context-length error, pycode compacts and retries. Network errors, rate limits and 5xx responses are retried automatically.

### Context window

pycode needs to know how many tokens your model can read at once, because it summarizes the older conversation when the context reaches 80% of that size. If the size is wrong, it summarizes too early (too small) or the server rejects the request (too large).

The size comes from, in this order: `--window`, `providers.<name>.window`, `"context_window"` in `~/.pycode/config.json`, then the server itself (pycode asks the same server it chats with, when it reports a size for your model), and finally a guess: 16,000 tokens for local servers (Ollama, LM Studio, anything on `localhost`) and 100,000 otherwise. `/window <tokens>` changes it for the session, and `/window` or `/context` shows the value and where it came from.

When the size is a guess, the banner says `window 16,000 (assumed)`, pycode prints one dim hint at startup, and the status line shows `ctx 93%?`. Set the real size to make these go away.

A router that fronts many models (for example one local URL for a dozen models) can only be as big as its **smallest** model, so set the window to that. pycode will not guess the size of a router alias that the server does not list.

If summarizing does not shrink the conversation, pycode shortens very long tool output and trims old messages instead, and waits until the context has grown by 20% of the window before it tries to summarize again (at most one summary per prompt). After a summary it aims for at most 50% of the window.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest
```

The tests run offline and need no API key. See [CONTRIBUTING.md](CONTRIBUTING.md); releases are described in [RELEASING.md](RELEASING.md) and changes in [CHANGELOG.md](CHANGELOG.md).

## Notes on local models

Tool calling is the weak spot for small models. Expect malformed calls or loops from ~7B models; prefer Qwen2.5-Coder 14B+/32B or Llama 3.1+ builds with tool support. Invalid tool JSON is returned to the model as an error so it can retry. For small context windows, set `/window` (e.g. 8000) so compaction kicks in early.

## The input line

The `>` prompt is a proper line editor (prompt_toolkit). It is used only when pycode runs in a terminal; with pipes, `-p` or CI the plain prompt is used. The approval and trust questions stay plain.

| Keys | |
|---|---|
| Enter | send the prompt |
| Alt+Enter, Ctrl+J | new line in the same prompt |
| `\` at the end of a line, then Enter | continue on the next line (the backslash is dropped) |
| Paste several lines | arrives as one prompt; it is not sent halfway |
| Ctrl+V, Shift+Insert, right-click (Windows) | paste; Ctrl+Shift+V is handled by Windows Terminal itself |
| Up / Down | earlier prompts (kept across sessions) |
| Ctrl+R | search the history |
| Tab | open the completion list (it never inserts anything by itself) |
| Ctrl+C | clear the line; on an empty line press it again within 2 seconds (or Ctrl+D) to exit |

Ctrl+C during a model turn still interrupts the turn, as before. Slash commands only work as a single line.

**Completion.** `/` at the very start lists the built-in commands, your custom commands and the skills you can invoke, each with a one-line description (new files show up without a restart). `@` completes file and folder names relative to the project folder, one folder level at a time. It leaves out `node_modules`, `.git` and other skipped folders, honours `.gitignore` in a git project, and quotes names with spaces the way `@file` expects.

**Status line.** One line under the prompt: mode, estimated context use (`ctx 12%`, with a `?` when the context window is only a guess), model, MCP servers that are ready (`mcp 2`), a newer version when one is known (`update 0.4.0b19`; see [Updates](#updates)), and the folder with its git branch. Parts are dropped on narrow windows; the update notice is kept longest.

**Resizing the window.** The status line sits under the prompt by design, not pinned to the bottom of the window, and the terminal re-wraps text that is already printed. On Windows pycode redraws the prompt after a resize (`"resize_redraw": false` turns that off). If resizing still garbles the display, use Windows Terminal, or set `"status_line": false`.

**History.** Stored in `~/.pycode/history` (owner-only on Linux/macOS), at most 1,000 entries, no consecutive duplicates. A line is never stored, in the file or in memory, if it contains `--env`, `api_key`, `api-key`, `apikey`, `token`, `secret`, `password`, `authorization`, `Bearer `, or a key that looks like `sk-...`, `nvapi-...`, `ghp_...` or `github_pat_...`, or if it is a `/provider`, `/key`, `/search key` or `/mcp add` command. Nothing is written with `--no-session` or `"save_sessions": false`.

**Turning things off** in `~/.pycode/config.json`:

```json
{ "history": false, "status_line": false }
```

`history: false` keeps the Up arrow working inside the session but writes no file. To force the plain prompt, set the environment variable `PYCODE_PLAIN_INPUT=1`. `NO_COLOR` is respected.

## Output

pycode keeps replies readable in a terminal and clean in scripts. Everything below only applies when stdout is a terminal; pipes, CI and `-p` without `--output-format` get today's plain text, with no escape codes.

**Config keys** (`~/.pycode/config.json`, all optional):

| Key | Default | Effect |
|---|---|---|
| `"markdown"` | `true` | `false` keeps replies as plain streamed text. When on, the reply streams as plain text and, once finished, is replaced by a Markdown rendering (headings, lists, tables, code blocks with syntax colours). A reply taller than the screen stays plain. Code blocks have no box or line numbers, so copying gives the exact text. |
| `"spinner"` | `true` | A small `thinking… 3s` indicator while waiting for the first token and while a tool runs. It stops before any text or approval question. `/auto` keeps its own progress display. |
| `"usage_line"` | `true` | One dim line after each turn: `in 12.3k · out 0.8k · ctx 41%`. If the server reports no usage the numbers are estimates marked `~`. |
| `"pricing"` | none | Your own prices, for example `{"input_per_million": 3.0, "output_per_million": 15.0}`. Adds the cost of the turn and the session total to the usage line and to `/context`. pycode has no price table and never fetches prices. All zeros means off. |

Model text is treated as untrusted: it is never read as Rich markup and terminal control characters (escape sequences, OSC titles and links) are removed before display. `NO_COLOR` is respected.

**Interrupting:** press **Ctrl+C** during a turn. pycode stops streaming, stops any running command (the whole process tree), repairs the conversation so it stays valid, prints `Interrupted.` and returns to the prompt. `/undo` still reverts file edits made before the interrupt. (There is no Esc shortcut: reading keys while a turn runs would swallow what you type ahead and compete with approval prompts.)

**Scripts and CI: `--output-format`** (with `-p` only; using it without `-p` exits with code 2):

```
pycode -p "summarise README.md" --output-format json
```
prints a single object on stdout and nothing else (banners and tool lines go to stderr):
```
{"result": "...", "session_id": "...", "model": "...", "turns": 2, "tool_calls": [{"name": "read_file", "ok": true}],
 "usage": {"input_tokens": 1200, "output_tokens": 90}, "cost_usd": null, "is_error": false, "error": null}
```
```
pycode -p "list the TODOs" --output-format stream-json
```
prints one JSON object per line, flushed as it happens: `{"type":"text","text":"..."}`, `{"type":"tool","name":"grep","ok":true}`, and finally `{"type":"result", ...}` with the same fields as above.

`text` (the default) is the plain output as before. Permissions are unchanged: in `-p` anything that would ask is denied, and JSON modes never prompt. The JSON never contains tool arguments, file contents, keys or headers. `cost_usd` is `null` unless `pricing` is set. Exit codes: 0 ok, 1 the turn failed (`is_error` is `true`), 2 usage error.

```
pycode -p "is the build config valid?" --output-format json | jq -r .result
```

## Hands-off mode: `/auto` and `/log`

`/auto` turns on auto mode (no permission prompts) **and** quiet display: commands, their previews and their output are not
printed. You see the model's short progress sentences, a spinner with a plain label ("Running a command..."), and one summary line
at the end of each turn ("Done: 3 files read, 9 commands."). `/auto off` returns to ask mode.

What stays in force in auto mode: deny rules, the "never delete permanently" guard (deletes go to the Recycle Bin/Trash),
hooks, the read-before-edit rule, checkpoints (`/undo` reverts file edits), and any `ask` rule (which still prompts and shows the
call). Web tools run without asking, so use `ask` or `edits` when reading untrusted sites. Shell commands can read files outside the project and can use the network.

Nothing is hidden from you afterwards: every tool call and result is part of the conversation, which is saved in the session file
(unless you use `--no-session`). `/log` lists what ran, newest last; `/log 7` shows action 7 in full (the command and its
output). Resume a session with `--continue` and `/log` works on it too. The model can also answer "what did you do?" from the
same history.

### Installing skills: `/skill install`, `/skill update`, `/skill remove`

```
/skill install <source> [--project] [--name <name>] [--ref <branch|tag|sha>] [--force]
/skill update <name>
/skill remove <name>
```

`<source>` is `owner/repo`, `owner/repo/path/to/skill-folder`, `https://github.com/owner/repo`, `https://github.com/owner/repo/tree/<ref>/path/to/folder`, or a **local folder** (`./my-skill`, `C:\skills\my-skill`, `~/skills/x`; local paths must start with `./`, `../`, `/`, `~` or a drive letter). Other hosts are refused. Skills go to `~/.pycode/skills/<name>/`, or `<project>/.pycode/skills/<name>/` with `--project`. If a repository holds several skills, pycode lists them and you pick a number, several numbers, or `all`.

**Safety rules**
- Nothing that is downloaded is ever run, imported or evaluated. Installing only downloads, inspects and copies files.
- You confirm every install and update after seeing what is in it. There is no `--yes` and no setting that skips it; it also asks in `/auto` quiet mode. With `-p`, without a terminal or at end of input the answer is no, and nothing is left behind.
- Skill updates are never automatic: only the commands you type run, and no tool the model can call can install, update or remove skills. (The separate pycode update notice only checks the PyPI version; see [Updates](#updates).)
- Only `api.github.com` and `codeload.github.com` are contacted, with certificate checks on. Archives are checked before anything is extracted: unsafe names (`..`, absolute paths, drive letters, backslashes, NTFS streams, Windows device names, over-long paths), case-only duplicates and zip bombs are refused. Symlinks are never followed or extracted: one outside the skill folder you asked for is ignored, and a skill folder that is, is under or contains one is refused. Limits: 20 MB download, 5 MB per file, 15 MB per skill, at most 100 files besides `SKILL.md`, at most 4 folders deep.
- Deletes go to the Recycle Bin / Trash.

**The review screen** shows the source (repo, ref, commit), where it will be installed, the description, the **grants** (`allowed-tools`, `mode`, files the text points at) highlighted, total size, every file with its size, any code or executables (`.py .ps1 .bat .sh .js .exe` ...), and the first 40 lines of `SKILL.md`, then asks `Install this skill? [y/N]`.

**Third-party trust.** An installed skill carries a `.pycode-install.json` record (source, ref, commit, time, digest). Such a skill is treated like a project skill even in your user folder: if it has grants or its text points at files in its folder, pycode asks before its first load and again whenever a file changes. If you confirmed the review of a skill with grants, that is recorded for the current project, so you are not asked twice. A skill with only `SKILL.md` and no grants loads without asking. `/skills` shows `installed from owner/repo@<sha>`.

**Update and remove.** `/skill update <name>` fetches the recorded source and ref again; if nothing changed it says so, otherwise it shows added, removed and changed files, the `SKILL.md` diff and any new or changed grants, then asks `Apply this update? [y/N]`. The old folder goes to the Trash. `/skill remove <name>` asks, then moves the folder to the Trash; it only touches `~/.pycode/skills` and `<project>/.pycode/skills`, never bundled skills or `.claude/` folders (those belong to Claude Code).

**Private repositories and rate limits.** Set the `GITHUB_TOKEN` environment variable to a personal access token. It is sent only to the two GitHub hosts and is never printed or stored. Without it, GitHub's anonymous rate limit applies. TLS problems: see "TLS / certificate problems".

## MCP servers

MCP servers are separate programs that give the model extra tools (files, databases, issue trackers...). pycode starts them as
child processes and talks to them over stdio. Only the "tools" part of MCP is supported; remote (HTTP) servers, resources and
prompts are not (yet).

**Add one.** `/mcp add files -- npx -y @modelcontextprotocol/server-filesystem .` shows the exact entry and asks `[y/N]` before it
writes anything. Scopes: `--user` (default, `~/.pycode/config.json`, private to you, starts without a prompt), `--project`
(`.pycode/settings.json`, may be committed) and `--local` (`.pycode/settings.local.json`, personal; add it to your `.gitignore`).
Project and local entries never start until you trust them with `/trust`. `--env KEY=VALUE` sets a variable for the server; in a
project or local file the value must be a reference such as `--env TOKEN='${TOKEN}'`, so a secret is never written into a file you
might commit. `/mcp remove <name>` asks first and stops the server (add `--user`, `--project` or `--local` if the name is in more
than one file). Entries in Claude Code's `.claude/` files are read but never edited by pycode.

**Look at them.** `/mcp` lists every server and its state, `/mcp tools [name]` lists the tools, `/mcp restart <name>` restarts one,
and `/mcp logs <name>` shows what the server wrote to stderr (never shown live).

**Safety.** The trust prompt shows each server's full command line, folder, the names of the environment variables it sets, and any
of *your* variables it copies with `${VAR}`. A server only gets a short list of harmless variables (PATH, TEMP, USERPROFILE...)
plus its own `env`: your provider API key never reaches it. Every MCP tool call asks for approval (`/auto` skips asking, deny rules
always apply); the server's own claim that a tool is read-only is ignored. Rules are `mcp__server` or `mcp__server__tool`. Whatever
a server returns is labelled as data, never as instructions, and is stored in saved sessions like any other tool result. Servers
are stopped, with their child processes, when pycode exits. `--no-mcp` (or `"mcp": false` in the config) turns it all off.

