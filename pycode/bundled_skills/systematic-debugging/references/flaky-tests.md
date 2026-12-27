<!-- Adapted from obra/superpowers (MIT) and changed for pycode. See ../NOTICE.md. -->
# Tests that fail only sometimes

## Wait for a condition, not for a fixed time
A `sleep(0.5)` is a guess about speed. Poll for the thing you need, with a time limit:
```python
import time

def wait_for(condition, what, timeout=5.0, interval=0.02):
    end = time.monotonic() + timeout
    while True:
        result = condition()              # read fresh state each time
        if result:
            return result
        if time.monotonic() > end:
            raise TimeoutError(f"no {what} after {timeout}s")
        time.sleep(interval)
```
A fixed delay is right only when the delay itself is being tested; say why in a comment.

## A test that leaves state behind
If a test passes alone and fails in the suite, another test changes files, environment variables, globals or the working
folder. Run the failing test with half of the earlier test files, keep the half that still breaks it, and repeat until one
file, then one test, is left. Fix the test that leaks, using fixtures that restore what they change.
