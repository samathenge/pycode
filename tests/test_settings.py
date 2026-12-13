import json

import pytest

from pycode import config, settings
from pycode.permissions import PermissionManager


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def paths(ws, isolated_home):
    return {
        "user_claude": config.CLAUDE_DIR / "settings.json",
        "user": isolated_home / "config.json",
        "project_claude": ws.root / ".claude" / "settings.json",
        "project": ws.root / ".pycode" / "settings.json",
        "local_claude": ws.root / ".claude" / "settings.local.json",
        "local": ws.root / ".pycode" / "settings.local.json",
    }


def test_locations_order_and_scopes(ws):
    locs = settings.locations(ws.root)
    assert [(s, o) for _p, s, o in locs] == [("user", "claude"), ("user", "pycode"), ("project", "claude"), ("project", "pycode"),
                                             ("local", "claude"), ("local", "pycode")]


def test_all_six_files_merge_lists_and_dedupe(ws, isolated_home):
    p = paths(ws, isolated_home)
    for i, key in enumerate(p):
        put(p[key], {"permissions": {"allow": [f"bash(cmd{i}*)", "read_file"]}})
    s = settings.load(ws.root)
    allow = [r for k, r, _ in s.permission_rules() if k == "allow"]
    assert allow == [f"bash(cmd{i}*)" for i in range(6)] + ["read_file"] or sorted(allow) == sorted([f"bash(cmd{i}*)" for i in range(6)] + ["read_file"])
    assert allow.count("read_file") == 1
    src = {r: s_ for _k, r, s_ in s.permission_rules()}
    assert src["read_file"].label == ".pycode/settings.local.json"        # highest precedence source is kept


def test_unknown_keys_ignored_silently(ws, isolated_home):
    put(paths(ws, isolated_home)["project_claude"], {"model": "x", "env": {"A": "1"}, "statusLine": {}, "permissions": {"allow": ["read_file"]},
                                                     "enabledPlugins": {"a": True}})
    s = settings.load(ws.root)
    assert s.warnings == [] and set(s.sources[0].data) == {"permissions"}


def test_malformed_json_does_not_disable_other_files_and_warns_once(ws, isolated_home):
    p = paths(ws, isolated_home)
    put(p["project_claude"], "{not json")
    put(p["project"], {"permissions": {"deny": ["bash(rm*)"]}})
    s1 = settings.load(ws.root)
    assert any("not valid JSON" in w and "settings.json" in w for w in s1.warnings)
    assert [r for k, r, _ in s1.permission_rules()] == ["bash(rm*)"]
    assert settings.load(ws.root).warnings == []                          # warned once per process


def test_wrong_shapes_are_ignored_with_a_warning(ws, isolated_home):
    p = paths(ws, isolated_home)
    put(p["project"], {"permissions": ["not", "an", "object"], "hooks": {"Stop": []}})
    put(p["local"], [1, 2])
    s = settings.load(ws.root)
    assert any("'permissions' must be an object" in w for w in s.warnings) and any("does not contain a JSON object" in w for w in s.warnings)
    assert "hooks" in s.sources[0].data


def test_bom_utf16_and_crlf_settings_files(ws, isolated_home):
    p = paths(ws, isolated_home)
    body = '{\r\n  "permissions": {"allow": ["read_file"]}\r\n}'
    p["project"].parent.mkdir(parents=True)
    p["project"].write_bytes(b"\xef\xbb\xbf" + body.encode())
    p["project_claude"].parent.mkdir(parents=True)
    p["project_claude"].write_bytes(b"\xff\xfe" + '{"permissions": {"deny": ["bash(rm*)"]}}'.encode("utf-16-le"))
    kinds = {(k, r) for k, r, _ in settings.load(ws.root).permission_rules()}
    assert kinds == {("allow", "read_file"), ("deny", "bash(rm*)")}


def test_deep_merge_rules():
    m = settings.deep_merge({"a": 1, "l": [1, 2], "d": {"x": 1}}, {"a": 2, "l": [2, 3], "d": {"y": 2}})
    assert m == {"a": 2, "l": [1, 2, 3], "d": {"x": 1, "y": 2}}


def test_scalar_precedence_local_over_project_over_user(ws, isolated_home):
    p = paths(ws, isolated_home)
    put(p["user"], {"mcpServers": {"a": {"command": "user"}}})
    put(p["project"], {"mcpServers": {"a": {"command": "project"}, "b": {"command": "b"}}})
    put(p["local"], {"mcpServers": {"a": {"command": "local"}}})
    servers = settings.load(ws.root).mcp_servers()
    assert servers["a"][0]["command"] == "local" and servers["a"][1].scope == "local" and servers["b"][1].scope == "project"
    assert settings.load(ws.root).value("mcpServers")["a"]["command"] == "local"


def test_pycode_wins_over_claude_in_the_same_scope(ws, isolated_home):
    p = paths(ws, isolated_home)
    put(p["project_claude"], {"mcpServers": {"a": {"command": "claude"}}})
    put(p["project"], {"mcpServers": {"a": {"command": "pycode"}}})
    assert settings.load(ws.root).mcp_servers()["a"][0]["command"] == "pycode"


# -- hooks entries --------------------------------------------------------------------------------------
HOOKS = {"PreToolUse": [{"matcher": "bash", "hooks": [{"type": "command", "command": "echo hi"}]}]}


def test_hook_entries_flatten_and_dedupe_across_files(ws, isolated_home):
    p = paths(ws, isolated_home)
    put(p["project_claude"], {"hooks": HOOKS})
    put(p["project"], {"hooks": HOOKS})
    entries = settings.load(ws.root).hook_entries()
    assert len(entries) == 1 and entries[0].event == "PreToolUse" and entries[0].matcher == "bash"
    assert entries[0].source.label == ".pycode/settings.json"


def test_hook_entries_accept_the_flat_shape(ws, isolated_home):
    put(paths(ws, isolated_home)["project"], {"hooks": {"Stop": [{"command": "echo done"}], "Bad": "nope"}})
    entries = settings.load(ws.root).hook_entries()
    assert [(e.event, e.handler["command"]) for e in entries] == [("Stop", "echo done")]


# -- trust -----------------------------------------------------------------------------------------------
def test_trust_is_per_project_and_per_content(ws, tmp_path):
    entries = [settings.HookEntry("Stop", None, {"command": "a"}, None)]
    d = settings.hooks_digest(entries)
    assert not settings.is_trusted(ws.root, "hooks", d)
    settings.set_trust(ws.root, "hooks", d)
    assert settings.is_trusted(ws.root, "hooks", d)
    assert not settings.is_trusted(tmp_path / "other", "hooks", d)                      # another project
    assert not settings.is_trusted(ws.root, "hooks", settings.hooks_digest([settings.HookEntry("Stop", None, {"command": "b"}, None)]))
    assert not settings.is_trusted(ws.root, "mcp", d)                                   # another kind
    assert settings.clear_trust(ws.root, "hooks") and not settings.is_trusted(ws.root, "hooks", d)


def test_digest_is_order_independent_and_changes_with_content():
    a, b = ["x", {"k": 1}], ["y", {"k": 2}]
    assert settings.digest([a, b]) == settings.digest([b, a]) != settings.digest([a])


def test_trust_file_is_in_user_config_only(ws):
    settings.set_trust(ws.root, "hooks", "abc")
    assert "trusted_projects" in config.load_config()
    assert not (ws.root / ".pycode").exists()


# -- permissions on top of settings ------------------------------------------------------------------------
def test_permissions_read_claude_files_but_never_write_them(ws, isolated_home, trust_project):
    p = paths(ws, isolated_home)
    put(p["project_claude"], {"permissions": {"allow": ["bash(git status*)"], "deny": ["bash(git push*)"]}})
    before = p["project_claude"].read_text()
    pm = PermissionManager(ws.root)
    assert pm.check("bash", {"command": "git push origin"}) == "deny"                 # deny from a project file always applies
    assert pm.check("bash", {"command": "git status"}) == "ask"                       # the allow rule waits for trust
    trust_project(ws.root)
    pm = PermissionManager(ws.root)
    assert pm.check("bash", {"command": "git status"}) == "allow"
    assert pm.add("allow", "read_file", "project") is None
    assert p["project"].is_file() and p["project_claude"].read_text() == before
    assert ("allow", "bash(git status*)", "project", ".claude/settings.json") in pm.rules_detailed()


def test_remove_never_edits_claude_files_and_says_so(ws, isolated_home):
    p = paths(ws, isolated_home)
    put(p["project_claude"], {"permissions": {"allow": ["bash(git status*)"]}})
    before = p["project_claude"].read_text()
    pm = PermissionManager(ws.root)
    assert pm.remove("bash(git status*)") is False                      # nothing pycode owns was removed
    assert "never edits" in pm.last_note and ".claude/settings.json" in pm.last_note
    assert p["project_claude"].read_text() == before


def test_remove_deletes_from_pycode_files_and_survives_missing_rule(ws, isolated_home):
    pm = PermissionManager(ws.root)
    pm.add("allow", "bash(git status*)", "project")
    pm.add("allow", "bash(ls*)", "local")
    pm.add("deny", "bash(rm*)", "user")
    assert pm.remove("bash(git status*)") and pm.remove("bash(ls*)") and pm.remove("bash(rm*)")
    assert not pm.remove("bash(nothing*)")
    assert pm.rules() == []


def test_ask_rules_precedence_deny_ask_allow(ws):
    pm = PermissionManager(ws.root)
    pm.add("allow", "bash(git *)")
    assert pm.check("bash", {"command": "git status"}) == "allow"
    pm.add("ask", "bash(git push*)")
    assert pm.check("bash", {"command": "git push"}) == "prompt" and pm.check("bash", {"command": "git status"}) == "allow"
    pm.add("deny", "bash(git push*)")
    assert pm.check("bash", {"command": "git push"}) == "deny"
    assert pm.check("bash", {"command": "git status && git push"}) == "deny"
    assert pm.add("maybe", "bash") == "kind must be allow, deny or ask"


def test_ask_rule_matches_any_segment_of_a_compound_command(ws):
    pm = PermissionManager(ws.root)
    pm.add("allow", "bash")
    pm.add("ask", "bash(curl*)")
    assert pm.check("bash", {"command": "ls && curl http://x"}) == "prompt"
    assert pm.check("bash", {"command": "ls"}) == "allow"


def test_ask_rule_for_a_read_tool_forces_the_prompt(agent, ws, monkeypatch):
    from pycode import ui
    (ws.root / ".env").write_text("SECRET=1\n")
    agent.perms.add("ask", "read_file(.env)")
    agent.mode = "auto"
    prompts = []
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: prompts.append(p) or "n")
    ok, _ = agent.approve("read_file", {"path": ".env"})
    assert not ok and len(prompts) == 1 and "lways" not in prompts[0]       # no 'always' offered: it couldn't override the rule
    ok, _ = agent.approve("read_file", {"path": "other.txt"})
    assert ok and len(prompts) == 1


def test_local_scope_writes_settings_local_and_notes_gitignore_once(ws):
    pm = PermissionManager(ws.root)
    assert pm.add("allow", "bash(ls*)", "local") is None
    assert (ws.root / ".pycode" / "settings.local.json").is_file()
    assert "gitignore" in pm.last_note and not (ws.root / ".gitignore").exists()
    pm.add("allow", "bash(pwd*)", "local")
    assert pm.last_note == ""
    assert pm.check("bash", {"command": "pwd"}) == "allow"


def test_turn_allow_rules_apply_only_until_cleared(ws):
    pm = PermissionManager(ws.root)
    pm.set_turn_allow(["bash(git diff*)", "not a rule", "read_file"])
    assert pm.check("bash", {"command": "git diff HEAD"}) == "allow" and pm.check("read_file", {"path": "x"}) == "allow"
    pm.add("deny", "bash(git diff*)")
    assert pm.check("bash", {"command": "git diff"}) == "deny"                 # deny still wins
    pm.clear_turn_allow()
    assert pm.check("read_file", {"path": "x"}) == "ask"


def test_permissions_command_shows_source_and_warnings(agent, ws, isolated_home, capsys):
    from pycode import repl
    put(paths(ws, isolated_home)["project_claude"], {"permissions": {"allow": ["read_file"]}})
    put(paths(ws, isolated_home)["local_claude"], "{broken")
    agent.perms.reload()
    repl.handle_command(agent, "/permissions")
    out = " ".join(capsys.readouterr().out.split())
    assert "read_file" in out and "project: .claude/settings.json" in out and "inactive: project not trusted" in out and "not valid JSON" in out


def test_ask_and_local_slash_commands(agent, capsys):
    from pycode import repl
    repl.handle_command(agent, "/ask bash(git push*) local")
    out = " ".join(capsys.readouterr().out.split())
    assert "Added ask rule (local)" in out and "gitignore" in out
    assert ("ask", "bash(git push*)", "local") in agent.perms.rules()


def test_user_memory_falls_back_to_claude_dir(ws):
    from pycode import memory
    config.CLAUDE_DIR.mkdir(parents=True)
    (config.CLAUDE_DIR / "CLAUDE.md").write_text("claude-user-rule")
    assert "claude-user-rule" in memory.system_prompt_sections(ws) and "~/.claude/CLAUDE.md" in memory.system_prompt_sections(ws)
    config.CONFIG_DIR.mkdir(parents=True)
    (config.CONFIG_DIR / "PYCODE.md").write_text("pycode-user-rule")
    text = memory.system_prompt_sections(ws)
    assert "pycode-user-rule" in text and "claude-user-rule" not in text
