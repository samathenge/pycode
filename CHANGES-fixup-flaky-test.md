# Fix-up: flaky test

- `tests/test_mcp.py`: `alive(pid)` now reads `/proc/<pid>/stat` inside a `try` and returns `False` on `OSError` (the process exited between the exists check and the read). The zombie check and the Windows branch are unchanged; it was the only `/proc/` use under `tests/`.
- Checked: no real pytest here (its Python lacks pytest and the project's dependencies), so I used the same sandbox harness as before: `test_a_stubborn_server_and_its_children_are_killed` and `test_shutdown_leaves_no_running_child` passed 40/40 runs; the whole `test_mcp.py` shows no new failures against the unmodified tree. Not verified under real pytest.
