# Security policy

## Reporting a vulnerability

Please report it privately through a GitHub private security advisory: open
<https://github.com/samathenge/pycode/security/advisories/new> (the repository's Security tab, "Report a vulnerability").
Do not open a public issue for a vulnerability. Say what you found, how to reproduce it, and the pycode version (`pycode --version`).

## Supported versions

pycode is in beta. Only the latest release (currently the `0.4.0` betas) receives fixes.

## Trust model in three lines

- By default pycode asks before every file write and shell command; `bash` is not sandboxed, and allow rules are a convenience, not a sandbox.
- Project hooks, project allow rules and project-level MCP servers do nothing until you trust them, and project skills that ask for extra
  grants prompt first; text from the web, files and model output is treated as data and cannot change permissions.
- Deletes go to the Recycle Bin/Trash, there is no telemetry, and your prompts and what the model read go only to the provider you chose. The only automatic network request is the PyPI update check (a version query with no identifiers), and it can be turned off (`"update_check": false` or `PYCODE_NO_UPDATE_CHECK`; see the README's "Updates").

Details are in the README: "Safety model on one screen", "Permissions", "Trust: project hooks and project allow rules", "Network access",
"Deleting files is safe" and "Saved sessions" (session files are unencrypted).
