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
  "providers": {
    "groq":   { "api_key": "gsk_...", "model": "llama-3.3-70b-versatile" },
    "ollama": { "model": "qwen2.5-coder:7b" },
    "custom": { "base_url": "http://host:8000/v1", "api_key": "sk-...", "model": "my-model" }
  }
}
```

Priority: command-line flags > environment variables > config file > defaults. Env vars are safer than putting keys in the config file or on the command line.

## Tools the model gets

`read_file`, `write_file`, `edit_file` (exact string replace), `list_dir`, `glob`, `grep`, `bash` (with `background` mode), `bash_output`, `bash_kill`, `delete_file`, and `exit_plan_mode` (plan mode only).

**Read before edit.** The model must `read_file` an existing file before it can edit or overwrite it, and if the file changed on disk since it was read (you edited it, a tool rewrote it), the edit is refused until it reads again. Line endings (CRLF/LF) are preserved.

## Permissions

| Mode    | Behaviour                                                        |
|---------|------------------------------------------------------------------|
| `ask`   | Confirm every file write/edit (with diff) and every shell command |
| `edits` | Auto-accept file edits, still confirm shell commands             |
| `auto`  | No prompts. Only use in a throwaway or version-controlled project |
| `plan`  | Read-only. The model investigates, then proposes a plan for you to approve |

Switch with `/mode <name>`, `/plan`, or `--mode`.

At a prompt: `y` allow, `n` deny, `a` always allow *that kind of call* for this session, `p` save that rule to the project (`.pycode/settings.json`), or type feedback to deny and tell the model why.

### Rules

Rules say what is always allowed or always blocked, without asking:

```
/allow bash(git status*)          # this session
/allow bash(pytest*) project      # saved in <project>/.pycode/settings.json
/deny  bash(git push*) user       # saved in ~/.pycode/config.json
/allow edit_file(src/*)
/permissions                      # list rules;  /permissions rm <rule>  removes one
```

`tool(pattern)` uses `*` and `?` wildcards; the target is the command for `bash` and the path for file tools. A bare tool name (`edit_file`) matches every call. **Deny beats allow beats ask.** For shell commands, an allow rule only applies when *every* part of a chained command (`a && b | c`) matches an allow rule, and never for commands with `$(...)`, backticks, redirects or newlines; deny rules match any part. Allow rules are a convenience, not a sandbox.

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

`/help`, `/mode`, `/plan`, `/undo`, `/checkpoints`, `/permissions`, `/allow`, `/deny`, `/context`, `/window`, `/compact [focus]`, `/jobs`, `/kill`, `/models`, `/model`, `/provider`, `/custom`, `/save`, `/test`, `/debug`, `/clear`, `/exit`. Ctrl-C interrupts the current turn.

## Project instructions

Put notes for the agent in `PYCODE.md` (or `AGENTS.md` / `CLAUDE.md`) in the project root. It is added to the system prompt.

## Context management

pycode tracks how full the conversation is, using the token counts your provider reports (and an estimate when it doesn't). At 80% of the context window it asks the model to summarize the older part of the conversation and keeps the recent messages; if summarizing fails it falls back to dropping old tool output. `/context` shows usage, `/compact [what to keep]` does it on demand, and `/window <tokens>` sets the window (default 100000; 16000 for local models; or `"context_window"` / `providers.<name>.window` in the config). If the provider reports a context-length error, pycode compacts and retries. Network errors, rate limits and 5xx responses are retried automatically.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest
```

## Notes on local models

Tool calling is the weak spot for small models. Expect malformed calls or loops from ~7B models; prefer Qwen2.5-Coder 14B+/32B or Llama 3.1+ builds with tool support. Invalid tool JSON is returned to the model as an error so it can retry. For small context windows, set `/window` (e.g. 8000) so compaction kicks in early.
