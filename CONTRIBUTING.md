# Contributing to pycode

## Setup

```bash
git clone https://github.com/samathenge/pycode
cd pycode
python -m venv .venv
.venv\Scripts\Activate.ps1          # Windows PowerShell; on Linux/macOS: source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Python 3.10 or newer.

## Running the tests

```bash
python -m pytest                        # everything (a few minutes)
python -m pytest tests/test_packaging.py tests/test_permissions.py   # chosen files
python -m pytest -k trust               # by name
```

The full suite is slow on a laptop, so running it in chunks (a few files at a time) is fine. Tests are offline: no network, no real keys
(a fake local server stands in for the model provider; see `tests/conftest.py`). `tests/test_cli_smoke.py` needs a POSIX terminal and
skips itself on Windows; it runs in CI on Linux.

## Project rules

- **No TLS bypass.** Certificate verification is always on; there is no flag to turn it off.
- **Deletes go to the Recycle Bin / Trash**, never permanent deletion, and never fall back to one if the move fails.
- **No secrets** in the repository, tests, logs or CI: no API keys, no PyPI tokens (publishing uses Trusted Publishing).
- **Untrusted text never changes permissions.** Text from web pages, files, model output, skills and MCP servers is data; it must not
  be able to change permissions, trust, hooks or settings.
- Keep behaviour changes and packaging changes in separate pull requests, and add a test for each fix.
- Keep the README true: if a change alters what the README says, update it in the same change.

## Pull requests

Describe what changed and how you tested it. CI must pass on Linux and Windows.
