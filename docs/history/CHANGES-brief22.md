# Brief 22: no leftover helper scripts

## Changes
- `tools.py`: a failed `bash` call (or background job) in PowerShell that wraps `powershell`/`pwsh -Command "..."`
  with a `$` inside gets a hint to run the inner script directly. The command runs exactly as written.
- `agent.py` prompt: create only files the user asked for, run one-off work inline, run PowerShell directly, keep
  scripts the user asked for. Dropped the PowerShell advice to "put a longer script in a file and run it".
- Script location differs from the brief by default. `write_file` and `delete_file` refuse paths outside the project,
  and the shell delete guard blocks removal there, so system temp cannot be used and cleaned up without loosening a
  rule. Default stays `.pycode/scratch/` (auto-cleared). With `--allow-outside` the prompt names system temp and
  `delete_file`.
- Removed from the prompt (no safety rule): "Use grep/glob/list_dir to explore before assuming where things are.",
  "Do not use a tool just because it exists.", "Do not create files when an answer is enough."

## Prompt length (simulated Windows: PowerShell, project `C:\Users\someone\Downloads`; limit 11,000)
- Before 10,823. After 10,735 (10,750 with `--allow-outside` on Linux, where the temp path is short).

## Tests
- New `tests/test_brief22.py`. Full `tests` folder on Linux, Python 3.12, run in three parts (time limit): 3315 passed, 13 skipped.
- By hand with PowerShell 7.4 on Linux: the reported error reproduced and got the hint; the direct form succeeded.

## Not verified
- Windows and Windows PowerShell 5.1.
- Whether a live model now follows the prompt. Nothing enforces "no helper scripts".
- `.pycode/scratch/` sits inside the project: an empty `.pycode` folder can remain (in Downloads, say), cleared scripts
  go to the Recycle Bin / Trash, and only scripts newly created there by `write_file` are cleared.
