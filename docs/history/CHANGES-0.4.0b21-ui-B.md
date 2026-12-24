# 0.4.0b21, terminal UI, Part B (reply rules, summary, prompts, input)

Display only. Applies on top of the reviewed Part A.

## Added (rich style only)
- B0: the label is now the top rule (`✦ pycode ────`); a dim green rule closes a finished answer. Both are at most 48
  columns. Narration and interrupted replies get no closing rule.
- B1: `─ N steps · N files changed · tests P/T · 12s ─`, replacing "Done: ...".
- B2: `pycode wants to run <tool>` title and a left edge instead of boxes; previews have no background. The choices,
  keys and default are unchanged. Plan panel is only recoloured (inline code loses its black background).
- B3: a thin accent rule above a `›` prompt, plus the placeholder. **No frame**: a framed input draws a full-width box
  that is liable to break on resize and stay broken in scrollback.
- B4: dim toolbar.

## Choices to know about
- Steps are the main agent's tool calls, including denied and failed ones; a subagent counts as one step.
- Files changed counts write/edit/delete tools. Changes made by shell commands are not counted.
- Test counts are read from pytest and unittest output only, latest run wins, skipped tests are left out, and they are
  dropped if a file was written, edited or deleted (or a subagent ran) afterwards. Shell edits don't drop them.
- The time includes waiting at permission prompts.
- Existing real-terminal tests now set `CI=1`, so they keep testing the plain look; one new test covers the rich look.

## Not tested
Windows 11, PowerShell 5.1, Windows Terminal, conhost, Python 3.15, the Windows resize redraw with the two-line prompt,
resize while typing, real paste, the completion menu by eye, older prompt_toolkit 3.0.x releases, light backgrounds,
a real model.
