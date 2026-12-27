<!-- Adapted from obra/superpowers (MIT) and changed for pycode. See ../NOTICE.md. -->
# Tracing a bad value back to its source

The line that raises the error is often not where the mistake is.

1. Note the symptom: the error and the line.
2. Find the direct cause: which value is wrong on that line?
3. Ask who passed it in. `grep` for the callers and read them.
4. Repeat until you reach the place that created the wrong value. Fix it there.

Example: a file appears in the wrong folder. The write used `Path(folder) / name` with `folder = ""`, which means the current
folder. `""` came from a config default that was read before the config file was loaded. The fix belongs in the load order.

When reading is not enough, log just before the failing operation, run once, and read the output:
```python
import os, sys, traceback
print(f"DEBUG folder={folder!r} cwd={os.getcwd()!r}", file=sys.stderr)
traceback.print_stack()
```
Remove the logging afterwards.

After fixing the source, consider one check at the boundary where bad input first enters (for example refuse an empty
folder), so the same mistake fails early with a clear message.
