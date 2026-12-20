# Fix-up: "up to date" reported as "Could not check"

- `update_check.check()` now returns the installed version when a successful check finds nothing newer (None only on failure, never for "up to date"); the cache write and the background worker are unchanged, and the notice still shows only when something is newer.
- `repl.update_command()` and `cli._check_update()` distinguish the three outcomes from that one value.
- Tests: new cases run the real `check()`, `_check_update` and `/update` with only the fetch faked, live and cached, for up to date / newer / failed fetch / no `releases`.
- Checked: no real pytest here, so I ran the file in the sandbox harness: 84/84 pass; the two new outcome tests fail when Target 1 is reverted. Not verified under real pytest.
