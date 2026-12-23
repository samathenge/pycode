# pycode 0.4.0b4: local skills (builder brief 2)

**Status: all parts of the brief are done** (items 1-6). GitHub install, MCP etc. not started, as instructed.

## Files changed
- NEW `pycode/skills.py` (discovery, hashing, trust prompt, rendering, prompt list, turn grants, compaction block)
- NEW `pycode/bundled_skills/{docx,xlsx,pptx}/SKILL.md` (own wording, SKILL.md only); `pyproject.toml` package-data
- `agent.py` (skill tool dispatch, prompt section, per-turn re-scan, compaction re-attach, turn-end cleanup), `subagent.py`
- `tools.py` (`skill` schema, READONLY, 130 KB output limit for skill), `permissions.py` (`skill` rule name/target, `skill_allow`)
- `workspace.py` (`skill_roots`, `safe_read_path`), `commands.py` (`render(..., append=True)` flag only), `repl.py` (`/skills`, `/name`)
- `__init__.py` 0.4.0b4, README "Skills" section, `/help`
- Existing tests edited (expectations only): `test_subagents.py` (3 spots) and `test_agent.py::test_plan_mode_flow` now include the new `skill` tool.

## Tests
88 new in `tests/test_skills.py` (all items in the brief's list). Full suite: **1,126 passed**, run in 3 foreground chunks
(307 + 367 + 452), about 5 min total. The wheel test builds offline; it skips itself if pip cannot.

## Decisions to check
1. `read_file` may read (never write) inside the folder of a skill **loaded this session**, even outside the project (needed for ~/.pycode and bundled skills). Symlinks/junctions are skipped from listings and hashes; `resolve()` blocks escapes.
2. Trust prompt triggers for project skills on `allowed-tools`, any `mode` except `plan` (plan only restricts), or supporting files the body names (file name/path) or via `${..._SKILL_DIR}`. Unreferenced extra files alone do not prompt, but are still hashed.
3. Trust reuses `settings.trust_file` with a new `skills` bucket keyed by folder path; hash = SKILL.md + sorted (relpath, size, sha256) + truncation flag. `trust.py` untouched.
4. Model-loaded `mode` really switches the mode for the rest of the turn (restored at turn end); `allowed-tools` use a separate `skill_allow` list cleared at turn end. Neither applies in plan mode or inside a subagent (a note says so).
5. A skill named like a built-in/custom command stays loadable by the model; only `/name` loses. Cross-scope shadowing also warns once.
6. Per-turn re-scan compares the prompt skill list and rebuilds the system prompt when it changed. Prompt-build discovery does not "use up" warnings; `/skills` and `/name` show them once.
7. `*` in a subagent's `tools` includes `skill`; the default read-only set does not. A project agent file listing `skill` counts as "beyond read-only" (asks).
8. Resumed sessions do not rebuild the "loaded skills" memory, so compaction re-attach covers skills loaded after resume only.
9. A skill with no `description` uses its first body line.

## Not verified
- A real model choosing and following a skill
- Windows paths and PowerShell script runs (reserved names, junctions are unit-tested on Linux only)
- Long skill lists on small-context models
- The trust prompt's look in a real terminal / wide paths wrapping
