# Brief 19: Ctrl-C during the naming call must not quit pycode

You are a builder on **pycode**. Build this to your full capabilities: read what you need, write thorough code and tests, and verify everything you can. Deliver only the files that need to change.

Project state: `__version__` is `0.4.0b20` (already set; do not touch it or publish anything).

## The bug

`Agent._name_session()` (agent.py:738+) runs in `run_turn()`'s `finally` block (line 819) after the first completed turn of a new session. Its try/except catches only `Exception`, so `KeyboardInterrupt` — which inherits from `BaseException` — passes through:

1. Ctrl-C during the naming call → `_name_session` returns nothing, propagates up → `run_turn`'s `finally` continues, `_print_usage_line` is called (it checks `self._interrupted` which is False), the usage line prints → `_name_session`'s own `except Exception` is bypassed → `_name_session` returns nothing
2. The `finally` completes, `run_turn` returns
3. `run_prompt` (repl.py:544+) catches only `except Exception` → the interrupt keeps propagating
4. The main REPL loop at repl.py:946 catches only `(EOFError, KeyboardInterrupt)` in the `input_fn` call, not here
5. Top-level: `cli.main` (cli.py:89) catches `except KeyboardInterrupt` → prints `"\nCancelled."` and `sys.exit(130)`

Result: pressing Ctrl-C in the ~2–8 seconds after the first reply quits pycode entirely instead of cancelling the current turn.

## The fix

One line added inside `_name_session`'s try block, after the existing `except Exception` block. It returns `None` — the heuristic title is kept, the `finally` completes normally, and the interrupt stops propagating so the REPL stays alive:

```python
except KeyboardInterrupt:
    return None
```

Place it after `except Exception: return None` inside the outer `try` of `_name_session`. Nothing else changes: the return value is already `(None, None)` in that case, and the callers already handle `None`.

## Existing tests check this path

`tests/test_sessions.py` has comprehensive coverage for `_name_session`: the naming call, the no-call cases (resumed session, saving off, knob off, later turns), failure cases, and sanitization. No new tests are required if the fix is correct. Run the suite:

```
CI=true python -m pytest tests/test_sessions.py -q -p no:cacheprovider
```

## Hard rules
- Do not touch `__version__` or publish anything.
- The fix must not change any behaviour other than suppressing `KeyboardInterrupt` inside `_name_session`.
- The naming call's `timeout=8` and `max_retries=0` stay as-is.
- No new dependencies.

## Delivery
- A zip of only the changed file(s) — `pycode/agent.py` (and `tests/test_sessions.py` only if you add new tests).
- `CHANGES-0.4.0b20-chat-summary-fix.md`, at most 30 lines: what changed, files, tests run, and a short **Not verified** list.
