# Releasing pycode

Releases are published by GitHub Actions (`.github/workflows/release.yml`) using PyPI **Trusted Publishing**: no token or password is
stored anywhere. The PyPI *distribution* name is set in one place, `pyproject.toml` (`name = ...`; currently
`pycode-terminal-agent`). The command and the import package are `pycode`.

## One-time setup (do this by hand, once)

1. **Confirm the name is free.** Open `https://pypi.org/project/pycode-terminal-agent/` and `https://test.pypi.org/project/pycode-terminal-agent/`. A 404 means
   the name is free. If you pick a different name, change `name` in `pyproject.toml` and the README commands (the tests will tell you what
   still uses the old name), and the `url:` lines of the environments in `release.yml`. (The name `pycode` itself is taken on PyPI.)
2. **Create accounts** on PyPI and TestPyPI (they are separate), with two-factor authentication.
3. **Add a pending Trusted Publisher** on each (this creates the project on first upload):
   - PyPI: <https://pypi.org/manage/account/publishing/>; TestPyPI: <https://test.pypi.org/manage/account/publishing/>
   - Project name: your distribution name; Owner: `samathenge`; Repository: `pycode`; Workflow filename: `release.yml`;
     Environment name: `pypi` on PyPI and `testpypi` on TestPyPI.
4. **Create two GitHub environments** (repository Settings, Environments): `pypi` and `testpypi`. On each, add yourself as a
   **required reviewer** so every publish waits for your approval. Optionally restrict `pypi` to tags matching `v*`.
5. The actions in the workflows are pinned to commit SHAs (a test enforces it). To update one: look up the new release tag, run `git ls-remote https://github.com/<owner>/<repo>.git "refs/tags/<tag>" "refs/tags/<tag>^{}"`, use the commit SHA (the line ending in `^{}` for annotated tags), keep the `# vX.Y.Z` comment, push, and check CI. Prefer versions that are at least two weeks old.
6. **Rehearse on TestPyPI**: Actions, Release, "Run workflow" (it publishes to TestPyPI only), approve `testpypi`, then try the install
   command below.

## Cutting a release

1. Bump `__version__` in `pycode/__init__.py` (for example `0.4.0b14`).
2. In `CHANGELOG.md`, rename the `Unreleased` entries into a new `## [0.4.0b14]` section (its text becomes the GitHub Release notes).
3. Run the tests (`python -m pytest`) and commit.
4. Tag exactly `v` + the version and push the tag:

   ```powershell
   git tag v0.4.0b14
   git push origin main
   git push origin v0.4.0b14
   ```

   The release refuses to run if the tag differs from `v` + the package version. A tag such as `v0.4.0-beta` normalises to `0.4.0b0`,
   so it is rejected; `v0.4.0b14` matches `0.4.0b14`. If you tagged wrongly, delete the tag (`git tag -d`, `git push origin :refs/tags/<tag>`)
   and tag again.
5. In GitHub, open the run (Actions, Release). Approve the `pypi` environment when it asks.
6. The workflow then creates a GitHub Release with the built files and the CHANGELOG notes, marked as a pre-release when the version
   contains `a`, `b` or `rc`.

PyPI never lets you upload the same version twice, even after deleting it, so a mistake means a new version number.

## Installing a pre-release

```bash
pipx install --pip-args="--pre" pycode-terminal-agent
python -m pip install --pre pycode-terminal-agent
# from TestPyPI (dependencies come from PyPI):
python -m pip install --pre --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ pycode-terminal-agent
```
