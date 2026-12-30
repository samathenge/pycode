# Changelog

All notable changes to pycode are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [PEP 440](https://peps.python.org/pep-0440/) (pre-releases look like `0.4.0b13`). No release dates are recorded yet.

## [Unreleased]

## [0.4.0b28]

### Added
- The system prompt, including a subagent's, now states today's local date (`YYYY-MM-DD`), so the model no longer
  assumes its training cutoff. The date is updated after midnight and when a session is resumed.

### Changed
- With no search backend configured, the model is now told to use a suitable connected MCP search or browser tool
  instead of calling `web_search`, and to say search is not configured (and how to set it up) if none works.
- No leftover helper scripts: the model is told to run one-off work inline, create only files you asked for and run
  PowerShell directly. A failed `powershell -Command "...$..."` now says to run the inner script directly.

## [0.4.0b27]

### Security
- The shell delete guard now also blocks .NET and `.Delete()` calls, `Clear-Content`, `Clear-RecycleBin`, `robocopy /MIR`
  and `/PURGE`, `rsync --delete` and `truncate` to size 0.
- Config and settings writes are now atomic (temp file + flush + fsync + rename): an interrupted write can no longer
  truncate `~/.pycode/config.json` (including any saved API keys). Project and local settings in `.pycode/` use the
  same pattern. On Windows, the rename is retried briefly if the target file is held open by another program.

### Changed
- A warning now names the connected MCP servers when `auto` mode and MCP tools are both active. New non-private files
  written by pycode follow the umask on Linux and macOS instead of being created 0600.

## [0.4.0b26]

### Security
- Processes pycode starts no longer receive the API keys pycode uses. Hooks used to receive them all; if a hook or
  command needs one, add its name to `env_passthrough` in `~/.pycode/config.json`.
- Known key values are hidden from the screen, the model, saved sessions, logs and JSON output.
- **Keys may already be saved in plain text in `~/.pycode/sessions/*.json`.** Existing files are not rewritten (resuming
  one saves it again with keys hidden). Delete old sessions, and replace any key that may have been exposed.

## [0.4.0b25]

### Added
- `read_file` and `@file` read audio and video (mp3, wav, m4a, ogg, flac, mp4, mkv, mov, webm): details with `ffprobe`, a few timestamped video frames with `ffmpeg`, and a `time` range. Both tools are used only if already installed.
- Optional speech transcription through an OpenAI-compatible endpoint, set up in the user config only. Asks before the first upload; new `transcribe` permission rule.

### Fixed
- `/undo` no longer writes or removes through a file or folder that has since become a link or junction.
- `delete_file` on a link removes the link, not its target.

## [0.4.0b24]

### Security
- Searching, listing, instruction files and project commands, agents, skills and settings no longer follow a symlink or junction out of the project (unless `--allow-outside`). Deny and ask rules also apply to a link's target.
- `grep` now leaves out files that a `read_file` deny rule covers.

### Fixed
- Shell, background job and hook output is kept in bounded memory: the start and the end, with a note of what was dropped.
- Verification compiles Python files that have a BOM or a declared encoding, checks every changed Python file (not only the first 20), and says `PARTIAL` when anything was not checked.
- A symlink loop no longer crashes a file tool.

## [0.4.0b23]

- Four new bundled skills: `systematic-debugging`, `verification-before-completion`, `hallmark` (web/UI design) and `humanizer` (only when asked).
- The `docx`, `xlsx`, `pptx` and `pdf` skills have more guidance and reference files read when needed. `pdf` now also covers watermarks, form filling, passwords and rendering a page.
- `/skill install` no longer refuses a whole repository because of a symlink outside the requested skill folder. Links are never followed or extracted; a link in the skill folder is still refused.
- Vision is now automatic (`/vision auto`, the new default): image files, `@image` and scanned PDF pages are sent to the model, which means they go to your provider; `/vision off` stops it. Uses the new dependency `pypdfium2`.

### Fixed
- Making or converting a file no longer leaves the helper `.py` script in your project: scripts go in `.pycode/scratch/` and move to the Recycle Bin / Trash after the turn.

## [0.4.0b22]

### Added
- `read_file` and `@file` read old `.xls`, `.doc` and `.ppt` files (read-only). `.xls` uses the new dependency `xlrd`; `.doc` and `.ppt` need LibreOffice to be installed already.

### Fixed
- The prompt no longer waits (up to 8 seconds) while a new chat is being named: that call now runs in the background, with longer to finish.

## [0.4.0b21]

### Security
- **"Allow" rules now ask when a command could run something hidden inside it**, such as `git status (git push)` under `bash(git status*)`. This covers PowerShell, bash and cmd syntax; ordinary quoted text still works.
- **Deny and ask rules now see hidden commands** (brackets, `$( )`, script blocks, control statements and similar). They are a guard rail, not a sandbox: strings handed to another program (`cmd /c "..."`, `bash -c "..."`) are not decoded.
- Hooks: a hook matched to `notebook_edit` only as a file edit, or one with an `if` condition facing a command with hidden parts, can block or ask but not approve.

### Added
- Calmer terminal UI, part A: answer label, shortened narration, one row per tool call, `/last`, `ui_style`, `ui_accent`.
- Calmer terminal UI, part B: green rules around the reply, turn summary, left-edged permission prompts, a rule and `›` at the input line, dim toolbar.
- Bundled skills `pdf`, `images` and `archives` (the last with a checked extraction script).
- `notebook_edit`: replace, insert and delete Jupyter notebook cells, with approval, preview and `/undo`. Cells are never run.
- **Model-made session title and summary in the `/chats` and `/resume` picker.** After the first completed turn of a new saved session, one short non-streaming model call (8 s timeout, no retries) asks for two lines, `Title: ...` and `Summary: ...`. Both are parsed strictly, stripped of ANSI/control characters and clamped (title ~40, summary ~120 chars); only the first user message and the first assistant reply are sent (about 2,000 chars). Stored as `title` and `summary` in the session file; `SessionInfo.detail()` returns the summary and `pick()` prints it dimmed under the entry. Any failure keeps the heuristic title and stores no summary. Off with `"chats_summary": false`, `--no-session` or `"save_sessions": false`.

### Changed
- File scripts run with pycode's own Python, so they work under pipx, uv tool and unactivated venvs. Deny and ask rules for `python`/`pip` cover that path too.
- "Always allow" no longer offers `bash(&*)` for PowerShell `&` commands.
- "Always allow" for `pip`, `pipx` and `uv` (also via `python -m`) no longer offers rules that cover installs, and broad saved rules such as `bash(python -m pip*)` are now flagged by `/allow`.
- **File support is in the normal install.** `pypdf`, `python-docx`, `openpyxl`, `python-pptx`, `Pillow` and `reportlab` are now ordinary dependencies. The `pdf`, `office`, `images` and `all` extras remain as names. A missing library is now reported as a broken or partial install, with a repair command.
- Python 3.15 is listed as supported and tested in CI.

### Fixed
- `make_title` no longer drops the last word when the 40-character cut lands exactly at a word boundary (the cut only backtracks when it lands mid-word). `"confirm for when the channel Nickelodeon"` keeps `Nickelodeon`.
- `--check-update` and `/update` said "Could not check for updates" when pycode was already the newest version: a successful check that finds nothing newer now returns the installed version, so only a failed fetch is reported as "could not check".
- The update check no longer fails on slow connections: it reads PyPI's Simple JSON page (a few KB instead of the 86 KB project JSON), the quiet startup check gets 8 seconds, `--check-update` and `/update` get 15, and a failed manual check says why (`Could not check for updates (timed out).`).

## [0.4.0b20]

### Added
- **Titles in the `/chats` and `/resume` picker.** Each saved session now stores a short title made locally from its first prompt (`make_title` in `pycode/sessions.py`): leading greetings are dropped, the first sentence is kept, ANSI escapes and control characters are stripped and the result is clamped to 40 characters. Old session files without a title keep showing the first prompt, and a hostile stored title renders as clean single-line text.

## [0.4.0b19]

### Added
- **"A newer version is available" notice.** On an interactive start, one background check (a daemon thread; it never delays the prompt) asks PyPI for `pycode-terminal-agent` and, when a newer release exists, a yellow `update <version>` segment appears in the status line (kept even on a narrow window). The next start also prints one dim line after the banner. The result is cached for an hour in `~/.pycode/update-check.json` (private, only `checked_at` and `latest`). Only a plain GET with `User-Agent: pycode/<version>` is sent: no keys, no identifiers, no telemetry, no cookies. Off with `"update_check": false`, `PYCODE_NO_UPDATE_CHECK`, `CI`, `-p`, JSON output or a non-terminal. Pre-releases are offered only when the installed version is itself a pre-release; yanked releases are ignored.
- **`/update`.** Shows the installed and latest version (checking now if the cache is stale), the command to run (pipx or pip, with `--pre` only for a pre-release install) and the releases page. pycode never runs that command itself.
- **`--check-update`.** Runs the check synchronously, prints one line and exits 0 (up to date, update available, or could not check) without starting the agent.
- **`max_steps` setting.** The per-turn limit of model/tool rounds (`MAX_STEPS` was a fixed 40) can be set with `"max_steps"` in the config or `--max-steps N` (the flag wins), accepted from 5 to 200. Invalid values fall back to 40 (or clamp into range) instead of raising. When the limit is hit the message names it, e.g. `Stopped after 80 steps (limit: "max_steps" = 80, default 40). Type "continue" to go on.` Subagents keep their own limits (default 15, at most 40).

### Fixed
- Update-check cache: an entry stamped more than 5 minutes in the future (a wrong clock once) counts as stale, so the check runs instead of waiting until that date.

## [0.4.0b18]

### Added
- **Structured execution state.** The agent keeps the current objective, decisions, files changed and unresolved errors (bounded) next to the conversation. It is put back after every compaction, so a summary no longer loses *why* work was done, and it is saved with the session (resumed with it, shown by `/context` and in the `/resume` list as `goal:`).
- **Checkpoints survive a restart.** Each session's checkpoint folder now keeps a manifest (`turns.json`), so a new run still lists earlier prompts in `/checkpoints` and `/undo` can roll back the newest change made in an earlier run.
- **To-do items can depend on each other.** `todo_write` items accept an optional `id` and `depends_on` (list of ids): an item whose dependencies are not all completed is shown as blocked (`[~]`, with what it waits on) and counted as blocked in the tool's reply, which also names the next ready item. Duplicate ids, unknown or self dependencies, dependency cycles, and marking a blocked item completed/in_progress are rejected with an explanation. Lists without ids work as before.
- **Verification pass after code changes.** When a turn changed code files in an interactive terminal, the main agent checks them before the turn ends: Python files are compiled in-process (syntax only; nothing is executed), and the project's own checks (`pytest` when a tests folder exists, `node --check`, `tsc --noEmit`, `go build`, `cargo check`, `gcc/g++ -fsyntax-only`) run when the tool is installed. Every external command is an ordinary `bash` tool call: the permission mode, allow/ask/deny rules, hooks and `/log` apply, a refused or declined check is reported as skipped, and nothing runs in `-p`/JSON/CI output or in subagents. Failures are added to the notes so the model can fix them. Off with `--no-verify` or `"verify": false`.
- **Richer delegation handoffs.** A subagent's prompt now ends with a short handoff block built from the main agent's execution state (objective, recent decisions, files already changed, known errors) and its open to-do items, plus an optional `context` argument on the `task` tool for facts the parent already found. The subagent still gets none of the parent's conversation, so isolation is unchanged.
- **Capability metadata for agents.** An agent file may carry a `capabilities:` frontmatter line (a comma list, e.g. `capabilities: code_review, debugging`), shown by `/agents`. It is descriptive only: it does not change what an agent may do, and agents without it work as before.
- **Session metrics and `/metrics`.** Each turn's input/output tokens, duration and cost are kept for the session; `/metrics` shows totals, averages, the slowest turn and the last ten turns (cost needs `"pricing"` in config.json, and is never shown for estimated counts). Kept in `pycode/metrics.py`.
- **Prompt-cache awareness.** Usage that reports cached prompt tokens (OpenAI-compatible `prompt_tokens_details.cached_tokens`, Anthropic `cache_read_input_tokens`, Gemini `cached_content_token_count`) is tracked separately: `/metrics` shows how much of the input was reused, how many calls were served from cache, and the money the cache saved. A new `"cache_discount"` config key (what a cached input token costs as a fraction of a normal one, e.g. `0.1`) makes the session cost reflect the cache instead of charging cached tokens at full price. The system prompt is left untouched between turns, so the cached prefix survives an ordinary conversation.

### Fixed
- **Windows: the screen is no longer scattered when the window is resized.** The prompt's own rows are erased (up by its height) before it is redrawn, instead of clearing only from the cursor row down, which left the rows above it behind at the old width.

### Security
- The execution-state block that is re-inserted after compaction labels its notes and errors as quoted tool output (data, never instructions), strips control characters and keeps only a short excerpt of a failing command's output.
- Checkpoint manifests are treated as untrusted data on disk: backup names must be bare file names and relative paths must stay inside the project.

### Changed
- GitHub Actions in the CI and release workflows are pinned to commit SHAs (checkout v7, setup-python v7, upload-artifact v7, download-artifact v8, pypi-publish v1.14.3); a test enforces it.

## [0.4.0b17]

### Fixed
- **Endless summarizing with a small assumed window.** Compaction now shortens very long tool output (head and tail kept) before summarizing, discards a summary that is larger than what it replaced or does not shrink the context by 10%, tries at most one summary per prompt, waits for 20% growth after a failed one, and aims for 50% of the window afterwards. The latest user message is never summarized away or dropped.

### Added
- The context window is looked up from the server at startup when none is configured (`GET models/<id>`, then the models list; short timeout, silent on failure). Its source (`--window`, provider config, `context_window`, server, assumed) is shown by `/window` and `/context`; the banner shows `window N`, the status line `ctx N%?` and a one-time hint when the size is only assumed.

## [0.4.0b16]

### Fixed
- **Windows: Ctrl+V (and Shift+Insert) now paste into the prompt.** A multi-line paste stays one prompt and is not sent.
- **Windows: resizing the window** redraws the prompt from the cursor row (`"resize_redraw": false` turns this off), and less
  blank space is reserved for the completion menu, so the status line stays closer to the prompt.

### Changed
- The PyPI distribution is renamed to `pycode-terminal-agent`. The commands, the import package and config folders are unchanged.
  Install hints now say `pip install "pycode-terminal-agent[...]"`.

## [0.4.0b15]

### Added
- **`scott` command alias.** Typing `scott` now starts the same program as `pycode` (same options, same `~/.pycode` and `.pycode/` folders).
  Nothing is renamed: the package, the distribution (`pycode-terminal-agent`) and all help text stay `pycode`.

## [0.4.0b14]

### Fixed
- **Windows (PowerShell): a hook that exits with code 2 now blocks, as documented.** `powershell -Command` reported every non-zero
  program exit code as 1, so blocking hooks (PreToolUse, UserPromptSubmit, ...) were silently ignored on Windows. The exit code of
  hooks and background commands is now passed through.

### Changed
- With `history: false` a line submitted before the first history load is no longer dropped from the in-session history.
- Tests: the Windows CI run found test-harness differences (process checks, history timing, console detection); they are fixed.

## [0.4.0b13]

### Added
- `pycode --version` prints `pycode <version>` and exits.
- Packaging for PyPI: the distribution is named `pycode-terminal-agent` (a placeholder until the name is confirmed free; the command and the
  import package are still `pycode`), SPDX license metadata, classifiers, project URLs, a `release` extra, `MANIFEST.in`.
- GitHub Actions: `ci.yml` (tests on Linux and Windows, Python 3.10, 3.12 and 3.14, plus a build-and-install check) and `release.yml`
  (tag `v<version>` publishes to PyPI by Trusted Publishing and creates a GitHub Release; a manual run publishes to TestPyPI).
- `scripts/check_version_tag.py` refuses a release unless the tag equals `v` + the package version.
- Documentation: `RELEASING.md`, `CONTRIBUTING.md`, `SECURITY.md`, and a README quickstart, providers table, extras, file locations
  and a one-screen safety summary.
- Tests for the packaging metadata, the workflows, the release script and the README tables (`tests/test_packaging.py`).

### Changed
- The minimum Python version is now **3.10** (it was declared as 3.9). On 3.9 two `web_fetch` timeout tests fail, because the code
  catches `TimeoutError`, which is not the socket timeout type before 3.10.
- The README install instructions use the distribution name `pycode-terminal-agent`.

### Known issues
- Some built-in messages and the bundled `docx`/`xlsx`/`pptx` skills still tell you to install `pycode-terminal-agent[office]` (or `[pdf]`, `[images]`).
  The extra names are right; the distribution name to use is `pycode-terminal-agent`.

## [0.4.0 betas]

Condensed from the README; the individual beta builds are not listed separately.

### Added
- **Agent and tools:** read, write, edit (exact string replace), list, glob and grep tools; `bash` with background jobs; `delete_file`;
  a to-do list; subagents (`task`); `web_fetch` and `web_search`; plan mode. Files must be read before they are edited, and encodings
  and line endings (UTF-8, UTF-16, cp1252, CRLF/LF) are preserved.
- **Providers:** any OpenAI-compatible API or local model (built-in entries for openai, groq, gemini, openrouter, deepseek, mistral,
  together, ollama, lmstudio, plus a custom endpoint), `/test`, `/models`, `--debug` with secrets redacted.
- **Input line:** a prompt_toolkit line editor with multi-line input, history, key bindings and a status line.
- **Output polish:** Markdown replies, a spinner, and model text treated as untrusted (control characters removed).
- **`/auto` and `/log`:** hands-off mode with quiet display and a log of everything that ran.
- **Skills:** local `SKILL.md` skills (project, user, `.claude`, bundled `docx`, `xlsx`, `pptx`) and `/skill install`, `update` and `remove`.
- **MCP servers:** configured per user, project or local scope, started only after you trust them.
- **Sessions:** saved conversations with `--continue`, `--resume`, `/sessions`, and `--no-session`.
- **Working context:** `@file` references, images with `/vision`, PDF, notebook and Office files (`pycode-terminal-agent[pdf]`, `[office]`, `[images]`),
  `PYCODE.md` memory files, git awareness, context compaction, checkpoints and `/undo`.
- **Customisation:** settings files compatible with Claude Code's formats, custom slash commands, hooks.
- **Trust model:** permission modes (`ask`, `edits`, `auto`, `plan`), allow/deny/ask rules, trust prompts for project hooks and allow
  rules, deletes that go to the Recycle Bin or Trash, no telemetry, and no way to turn off TLS certificate checks.

[Unreleased]: https://github.com/samathenge/pycode/compare/v0.4.0b13...HEAD
[0.4.0b13]: https://github.com/samathenge/pycode/releases/tag/v0.4.0b13

