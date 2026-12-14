"""The one trust decision for a project folder: its hooks, its `allow` permission rules and its MCP servers.

All three come from files inside the project (`.pycode/settings*.json`, `.claude/settings*.json`), which may have been written by
someone else, and all make pycode do things without asking you: hooks run commands, allow rules approve tool calls, MCP servers
are programs pycode starts and keeps running. So they take effect only after you confirm them once. The answer is remembered per project path and per content hash (user config,
`trusted_projects`): change any block and you are asked again (an MCP server's command, arguments, folder or environment values count). `deny` and `ask` rules from project files only restrict, so
they always apply. User-level files and rules you add yourself in a trusted project never need this.

When pycode can't ask (`-p`, end of input) nothing is trusted: the hooks don't run, the allow rules stay inactive and the MCP
servers are not started. The prompt shows each server's name, command line, folder and the NAMES (never values) of its env variables.
"""
import re

from . import mcp, settings, ui


def _describe(entries_hooks, entries_allow, mcp_specs=()):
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
    if mcp_specs:
        c.print("MCP servers (programs pycode starts and keeps running with your permissions; the tools they offer go to the model):")
        for s in mcp_specs:
            c.print(f"  {s.name}   ({s.source.label})", markup=False, highlight=False)
            c.print(f"    command: {s.command_line()}", markup=False, highlight=False)
            c.print(f"    folder:  {s.cwd or '(the project folder)'}", markup=False, highlight=False)
            c.print(f"    sets environment variables: {', '.join(sorted(s.env)) if s.env else '(none)'}   (names only)", markup=False, highlight=False)
            refs = sorted({(k, r) for k, v in s.env.items() for r in re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", str(v))})
            if refs:
                c.print("    copies YOUR environment variables into the server: " + ", ".join(f"{k} <- ${{{r}}}" for k, r in refs)
                        + "   (the server will see their values)", style="bold yellow", markup=False, highlight=False)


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
    mcp_specs = mcp.trust_specs(st) if getattr(agent, "mcp_enabled", True) else []
    mcp_dig = mcp.trust_digest(mcp_specs) if mcp_specs else None
    mcp_ok = mcp_dig is None or settings.is_trusted(root, "mcp", mcp_dig)
    lines = []
    if not (hooks_ok and perms_ok and mcp_ok):
        granted = False
        if interactive:
            _describe([] if hooks_ok else hook_entries, [] if perms_ok else allow_entries, [] if mcp_ok else mcp_specs)
            try:
                granted = ui.console.input("[bold yellow]Trust and run these project settings? \\[y/N]: [/]").strip().lower() in ("y", "yes")
            except (EOFError, KeyboardInterrupt):
                granted = False
        if granted:
            if hooks_dig:
                settings.set_trust(root, "hooks", hooks_dig)
            if perm_dig:
                settings.set_trust(root, "permissions", perm_dig)
            if mcp_dig:
                settings.set_trust(root, "mcp", mcp_dig)
        if not granted and not mcp_ok:
            why = " (you declined)" if interactive else " (pycode can't ask without a terminal; start it interactively in this folder to review them)"
            lines.append(f"{len(mcp_specs)} project MCP server(s) were not started because this folder isn't trusted{why}. /mcp shows them; /trust asks again.")
        if not granted and not perms_ok:
            why = " (you declined)" if interactive else " (pycode can't ask without a terminal; start it interactively in this folder to review them)"
            lines.append(f"{len(allow_entries)} project allow rule(s) are inactive because this folder isn't trusted{why}. /permissions shows them; /trust asks again.")
    agent.perms.reload()
    return lines
