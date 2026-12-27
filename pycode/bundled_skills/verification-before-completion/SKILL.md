---
name: verification-before-completion
description: Check with fresh output before saying done.
license: MIT (see LICENSE.txt)
changes: Adapted from obra/superpowers and rewritten for pycode (see NOTICE.md)
---
# Verification before completion

Do not say something works, passes, is fixed or is finished unless output you got **after your last change** shows it.

Before each such claim:
1. Decide what would prove it.
2. Run that check in full.
3. Read the output: exit code, failure count, warnings, skipped items.
4. State what it actually showed. If it failed or covers only part, say that.

| Claim | Needs | Not enough |
| --- | --- | --- |
| Tests pass | a test run with 0 failures | an earlier run, "should pass" |
| Build works | the build exits 0 | the linter passing |
| Bug fixed | the original reproduction now succeeds | the code was changed |
| Regression test is useful | it fails without the fix and passes with it | it passes once |
| Requirements met | each one checked against the request | tests passing |
| A subagent did the work | you checked the files or `git diff` | its report |
| A file was made | you read it back | the script exited |

Words like "should", "probably" or "seems" mean you have not checked yet.

If you cannot run the check (the user declined, plan mode, missing tool, other operating system), do not work around it.
Say plainly: what was changed, what was not verified, and how the user can check it.
