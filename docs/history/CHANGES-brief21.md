# Brief 21: tell the model today's date

No version bump.

## Changes
- `agent.py`: `- Today's date: YYYY-MM-DD` under the working directory line. Local date, no time, no locale use.
- Before every model request only that date is rewritten, so the prompt is unchanged within a day. After midnight
  (also mid-turn) the next request has the new date, and the prompt cache is re-read once.
- `subagent.py`: subagents get the same line, refreshed the same way.
- A resumed session rebuilds the system prompt, so it gets the current date.
- Tools, permissions and the rest of the prompt are unchanged.

## Length (limit: under 11,000)
- Adds 27 characters. Simulated Windows CI worst case (PowerShell, long temp and Python paths, bundled skills):
  10,907, leaving 92 characters. A longer working directory path uses that up one for one.

## Tests
- New `tests/test_date.py` (6): date only, same day identical, midnight between and within turns, resume, subagent,
  a date line in a memory file is left alone.
- Linux, Python 3.12, `pytest tests -q -n 8`: 3,298 passed, 13 skipped. The untouched base gives 3,292 and 13 here.

## Not verified
- Windows and macOS (the length figure is simulated on Linux).
- A serial run (without `-n 8`).
- A real provider: whether the model now uses the date, and the cache behaviour.
