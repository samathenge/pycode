# Brief 20: MCP search fallback when web_search is not configured

## Changes
- No backend and the agent has MCP tools: `web_search` stays offered, its description says it is not configured and
  points to a suitable MCP search or browser tool; calling it anyway returns an error saying the same, with setup steps.
- Decided per request (`Agent._tool_schemas`, `SubAgent`) and again at call time; a subagent counts only its own MCP tools.
- Configured, or no MCP tools: description and error unchanged. "Configured" means a backend is chosen, even if its
  key or URL is missing (that backend's own error reports it).
- System prompt: two short wording changes so it defers to tool descriptions. README and CHANGELOG updated.
- Unchanged: approvals, permission rules, plan mode, MCP result wrapping, `web_fetch`. No MCP tool is called automatically.

## Behaviour to know about
- The MCP route is governed by MCP rules. `web_search` deny rules and `WebSearch` hooks do not apply to it.
- If the model calls `web_search` anyway, you are still asked to approve it before it fails, as before.

## Tests run
- `tests/test_search_fallback.py`: 14 passed.
- Full suite on Linux, Python 3.12, as root, `-n 8` (pytest-xdist): 3,292 passed, 13 skipped.

## Not verified
- No real model or real MCP server (Obscura included): whether a model picks a suitable tool and follows the wording.
- Windows and macOS. Windows prompt length was only simulated (about 10,800 characters with a short project path).
- The suite was not run serially after the change.
