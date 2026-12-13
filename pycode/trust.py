"""The one trust decision for a project folder: its hooks and its `allow` permission rules.

Both come from files inside the project (`.pycode/settings*.json`, `.claude/settings*.json`), which may have been written by
someone else, and both make pycode do things without asking you: hooks run commands, allow rules approve tool calls. So they
take effect only after you confirm them once. The answer is remembered per project path and per content hash (user config,
`trusted_projects`): change either block and you are asked again. `deny` and `ask` rules from project files only restrict, so
they always apply. User-level files and rules you add yourself in a trusted project never need this.

When pycode can't ask (`-p`, end of input) nothing is trusted: the hooks don't run and the allow rules stay inactive.
"""
from . import settings, ui


def _describe(entries_hooks, entries_allow):
    c = ui.console
    c.print("[bold yellow]This folder has settings that can run code or skip confirmations.[/] They come from files in the "
            "project, which may not be yours:")
    if entries_hooks:
        c.print("Hooks (commands pycode runs automatically, with your permissions):")
        for e in entries_hooks:
            cmd = " ".join(str(e.handler.get("command", "")).split())
            c.print(f"  {e.event}  {e.matcher or '*'}: {cmd[:100]}   ({e.source.label})", markup=False, highlight=False)
    if entries_allow:
        c.print("Allow rules (tool calls approved without asking):")
        for rule, src in entries_allow:
            c.print(f"  {rule}   ({src.label})", markup=False, highlight=False)


def review(agent, interactive):
    """Ask (once, interactively) about whatever project hooks / allow rules aren't trusted yet. Returns lines to show the user.
    Always reloads the permission manager afterwards so it sees the new trust state."""
    root = agent.ws.root
    st = settings.load(root)
    hook_entries = [e for e in st.hook_entries() if e.source.project_level]
    allow_entries = st.project_allow_entries()
    hooks_dig = settings.hooks_digest(hook_entries) if hook_entries else None
    perm_dig = settings.permissions_digest(allow_entries) if allow_entries else None
    hooks_ok = hooks_dig is None or settings.is_trusted(root, "hooks", hooks_dig)
    perms_ok = perm_dig is None or settings.is_trusted(root, "permissions", perm_dig)
    lines = []
    if not (hooks_ok and perms_ok):
        granted = False
        if interactive:
            _describe([] if hooks_ok else hook_entries, [] if perms_ok else allow_entries)
            try:
                granted = ui.console.input("[bold yellow]Trust and run these project settings? \\[y/N]: [/]").strip().lower() in ("y", "yes")
            except (EOFError, KeyboardInterrupt):
                granted = False
        if granted:
            if hooks_dig:
                settings.set_trust(root, "hooks", hooks_dig)
            if perm_dig:
                settings.set_trust(root, "permissions", perm_dig)
        elif not perms_ok:
            why = " (you declined)" if interactive else " (pycode can't ask without a terminal; start it interactively in this folder to review them)"
            lines.append(f"{len(allow_entries)} project allow rule(s) are inactive because this folder isn't trusted{why}. /permissions shows them; /trust asks again.")
    agent.perms.reload()
    return lines
