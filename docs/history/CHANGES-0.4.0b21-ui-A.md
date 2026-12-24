# 0.4.0b21, terminal UI, Part A (narration, step rows, answer)

Display only: nothing sent to the model, permissions or tool behaviour changed.

## Added
- `ui_style` (`"rich"` default, `"plain"`) and `ui_accent` (`#RRGGBB`, default `#FDFBD4`) in the user config.
- `✦ pycode` label before the reply. It is printed before streaming starts; if the reply turns out to be narration,
  the redraw removes it and leaves at most two dim `|` lines. This is the simplest way that never loses or repeats text.
- One row per tool call (also in `/auto` quiet mode), with up to 3 error lines and `full output: /last` on failure.
- `/last` (memory only, capped at 100,000 characters). `/log` shows narration.
- New module `pycode/style.py`; tests in `tests/test_ui_style.py`.

## Behaviour to know about
- The rich look is off for `-p`, JSON, pipes, `TERM=dumb` and when `CI` is set.
- If a reply has scrolled off screen, or the console can't redraw (legacy Windows console), it stays as printed,
  including its `✦ pycode` label even if it was narration.
- Streamed text is redacted when redrawn, so a reply that can't be redrawn shows as today.
- Subagent calls keep their `subagent 'name': tool` line; they get a row only when they fail, are denied or blocked.
- The "Done: ..." quiet-mode line stays until Part B. Cream becomes colour 230 (256 colours) or bright white (16).
- The quiet-mode system prompt still says the user can't see tool calls (not changed: it is sent to the model).
- `/last` holds what the tool returned; output a tool had already clipped is not recovered.

## Tested
Full suite on Linux, Python 3.12: 1938 passed, 2 skipped. A scripted run in a pseudo-terminal checked the layout.

## Not tested
Windows 11, PowerShell 5.1, Windows Terminal, conhost, Python 3.15, resizing while a reply streams, a real model,
`NO_COLOR` (left to Rich), and a light background.

## Review fixes
- Ordinary words after "password", "token", "secret" or "authorization" were replaced with [redacted] in replies, /last
  and /log. Guesswork redaction now applies only to command text in step rows; known keys and key-shaped strings are
  still hidden everywhere.
- A reply that was only blank lines before a tool call no longer prints a label.
- The interrupt test waits for the child process to exit instead of a fixed 0.3 s.
