# Changelog

All notable changes to pycode are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [PEP 440](https://peps.python.org/pep-0440/) (pre-releases look like `0.4.0b13`). No release dates are recorded yet.

## [Unreleased]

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
