# 0.4.0b19 fixup

- `pycode/update_check.py`: `fresh()` treats an entry stamped more than 300 s in the future as stale (`FUTURE_SKEW`).
- `tests/test_update_check.py`: `clean_env()` isolates `CI`, `PYCODE_NO_UPDATE_CHECK` and the module state in every test that
  calls `start()`/`enabled()`; `start()` is called with `cfg={}, argv=[]`; new test for `enabled()` with/without `CI` and a
  `-p` in `sys.argv`; new cache tests (now + 10 days is stale, now + 60 s is fresh); long messages compared with `" ".join(out.split())`.
- `tests/test_step_limit.py`: the 80-step stop message is compared the same way (the console wraps at 80 columns).
- `CHANGELOG.md`: one `Fixed` line under `## [0.4.0b19]`.

How checked: no real pytest in this environment (its Python lacks pytest and the project's dependencies, and there is no
network), so I ran the two touched files case by case with the same sandbox harness as before, with `CI=true` set:
79/79 and 38/38 pass. I am not claiming they pass under real pytest; the reviewer runs that.
