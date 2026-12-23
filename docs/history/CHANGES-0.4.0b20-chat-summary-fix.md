# CHANGES-0.4.0b20-chat-summary-fix

## Fix: Ctrl-C during the naming call no longer quits pycode

- **What changed**: In `pycode/agent.py`, `_name_session()` now catches `KeyboardInterrupt`
  inside its try block (after `except Exception: return None`), returning `None` so the
  interrupt stops propagating and the REPL stays alive.
- **Why**: `KeyboardInterrupt` inherits from `BaseException`, not `Exception`, so it bypassed
  the existing `except Exception` and propagated up through `run_prompt` to `cli.main`, where
  it printed `Cancelled.` and called `sys.exit(130)`. Pressing Ctrl-C during the ~2–8s naming
  call after the first reply quit pycode instead of cancelling the turn.
- **Behaviour**: The heuristic title is kept, the `finally` block completes normally, and the
  interrupt is consumed at the naming call. `timeout=8` and `max_retries=0` are unchanged.
- **Files**:
  - `pycode/agent.py` (1 line added)
- **Tests run**: `CI=true python -m pytest tests/test_sessions.py -q -p no:cacheprovider` —
  87 passed. No new tests required (existing `_name_session` coverage exercises the path).

## Not verified

- A live Ctrl-C during a real naming call against a local/remote model (simulated via an
  inline unit test that raises `KeyboardInterrupt` from `client.chat.completions.create`
  and asserts `_name_session()` returns `None`).
- No `__version__` change; nothing published.
