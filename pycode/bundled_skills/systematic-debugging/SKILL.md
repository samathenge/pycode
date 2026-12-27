---
name: systematic-debugging
description: Find a bug's root cause before changing code.
license: MIT (see LICENSE.txt)
changes: Adapted from obra/superpowers and rewritten for pycode (see NOTICE.md)
---
# Systematic debugging

Do not change code to fix a bug until you can say what causes it. A guessed fix that hides the symptom is a failure.
This applies to bugs, failing tests, broken builds and unexpected behaviour, including "simple" and urgent ones.

## 1. Investigate
- Read the whole error and stack trace: file, line, exit code.
- Reproduce it. Record the exact command and result. If you cannot reproduce it, gather more data.
- Check what changed: `git status`, `git diff`, recent commits, new dependencies, settings, environment.
- With several parts (script, service, database), log what goes into and out of each, run once, and see where it first goes wrong.
- For a bad value deep in the code, trace it back to where it was created: read `references/tracing.md`.

## 2. Compare
Find similar code that works (`grep`). Read it fully and list every difference from the broken code, including small ones.

## 3. Test one idea
State it: "I think X causes this because Y." Make the smallest change or check that would show whether that is true. Change
one thing at a time. If it was wrong, undo your change and form a new idea; do not pile fixes on top.

## 4. Fix and verify
- First reproduce the bug in a test, or a small script if there is no test setup, and watch it fail.
- Make one fix at the cause. No unrelated cleanup.
- Run the test again, then the other tests. Check that the original symptom is gone.

**After three failed fixes, stop.** The design or your understanding is probably wrong. Tell the user what you tried, what
you saw and what you now suspect, and ask how to proceed.

If the cause really is outside the code (timing, another service), say what you checked, handle it (retry, timeout, clear
error) and add logging. For tests that fail only sometimes, read `references/flaky-tests.md`.

Say "I don't know yet" when that is the truth.
