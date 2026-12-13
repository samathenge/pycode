"""Project-level allow rules and hooks need one trust confirmation; deny/ask rules from project files always apply."""
import json

import pytest

from pycode import config, repl, settings, trust, ui
from pycode.hooks import HookManager
from pycode.permissions import PermissionManager

ALLOW_FILES = [".pycode/settings.json", ".pycode/settings.local.json", ".claude/settings.json", ".claude/settings.local.json"]


def put(ws, rel, data):
    p = ws.root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def answer(monkeypatch, *replies):
    seen, it = [], iter(replies)
    monkeypatch.setattr(ui.console, "input", lambda p, *a, **k: seen.append(p) or next(it, ""))
    return seen


@pytest.mark.parametrize("rel", ALLOW_FILES)
def test_project_allow_rules_are_inactive_until_trusted(ws, rel):
    put(ws, rel, {"permissions": {"allow": ["Bash(python setup.py*)", "write_file"]}})
    pm = PermissionManager(ws.root)
    assert pm.check("bash", {"command": "python setup.py install"}) == "ask"
    assert pm.check("write_file", {"path": "x", "content": "y"}) == "ask"
    assert not pm.project_trusted and len(pm.inactive) == 2
    assert pm.rules() == []


@pytest.mark.parametrize("rel", ALLOW_FILES)
def test_deny_and_ask_rules_from_project_files_always_apply(ws, rel):
    put(ws, rel, {"permissions": {"deny": ["bash(rm *)"], "ask": ["bash(curl*)"], "allow": ["bash"]}})
    pm = PermissionManager(ws.root)
    assert pm.check("bash", {"command": "rm -rf x"}) == "deny"
    assert pm.check("bash", {"command": "curl http://x"}) == "prompt"
    assert pm.check("bash", {"command": "ls"}) == "ask"                   # the allow rule is the only inactive one


def test_user_level_and_session_rules_are_unaffected(ws, isolated_home):
    put(ws, ".claude/settings.json", {"permissions": {"allow": ["bash(ls*)"]}})
    isolated_home.mkdir(parents=True, exist_ok=True)
    (isolated_home / "config.json").write_text(json.dumps({"permissions": {"allow": ["bash(pwd*)", "bash(ls*)"]}}))
    config.CLAUDE_DIR.mkdir(parents=True, exist_ok=True)
    (config.CLAUDE_DIR / "settings.json").write_text(json.dumps({"permissions": {"allow": ["read_file"]}}))
    pm = PermissionManager(ws.root)
    pm.add("allow", "bash(echo*)")
    assert pm.check("bash", {"command": "pwd"}) == "allow" and pm.check("read_file", {"path": "x"}) == "allow"
    assert pm.check("bash", {"command": "echo hi"}) == "allow"
    assert pm.check("bash", {"command": "ls"}) == "allow"                 # the same rule at user level still counts
    assert [r for r, scope, _ in pm.inactive] == ["bash(ls*)"] and pm.inactive[0][1] == "project"


def test_trusting_activates_and_an_edit_asks_again(agent, ws, monkeypatch):
    f = put(ws, ".claude/settings.json", {"permissions": {"allow": ["bash(git status*)"]}})
    seen = answer(monkeypatch, "y")
    assert trust.review(agent, interactive=True) == [] and len(seen) == 1
    assert agent.perms.check("bash", {"command": "git status"}) == "allow"
    assert PermissionManager(ws.root).check("bash", {"command": "git status"}) == "allow"        # remembered
    f.write_text(json.dumps({"permissions": {"allow": ["bash(git status*)", "bash(git push*)"]}}))
    pm = PermissionManager(ws.root)
    assert pm.check("bash", {"command": "git status"}) == "ask" and not pm.project_trusted
    seen = answer(monkeypatch, "y")
    trust.review(agent, interactive=True)
    assert len(seen) == 1 and agent.perms.check("bash", {"command": "git push"}) == "allow"


def test_trust_is_per_project_path(agent, ws, tmp_path, monkeypatch):
    from pycode.workspace import Workspace
    put(ws, ".claude/settings.json", {"permissions": {"allow": ["read_file"]}})
    answer(monkeypatch, "y")
    trust.review(agent, True)
    other = tmp_path / "other"
    other.mkdir()
    (other / ".claude").mkdir()
    (other / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["read_file"]}}))
    w2 = Workspace(other)
    try:
        assert not PermissionManager(other).project_trusted
    finally:
        w2.shell.shutdown()


@pytest.mark.parametrize("reply", ["n", "", "no", "maybe"])
def test_declining_never_trusts(agent, ws, monkeypatch, reply):
    put(ws, ".pycode/settings.json", {"permissions": {"allow": ["bash"]}})
    answer(monkeypatch, reply)
    lines = trust.review(agent, True)
    assert any("inactive" in l and "you declined" in l for l in lines)
    assert agent.perms.check("bash", {"command": "ls"}) == "ask"


def test_eof_and_non_interactive_never_trust(agent, ws, monkeypatch):
    put(ws, ".pycode/settings.json", {"permissions": {"allow": ["bash"]}})

    def eof(*a, **k):
        raise EOFError
    monkeypatch.setattr(ui.console, "input", eof)
    assert any("inactive" in l for l in trust.review(agent, True))
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt"))
    lines = trust.review(agent, False)
    assert any("can't ask without a terminal" in l for l in lines)
    assert agent.perms.check("bash", {"command": "ls"}) == "ask"
    assert not settings.is_trusted(ws.root, "permissions", settings.permissions_digest(settings.load(ws.root).project_allow_entries()))


def test_one_combined_prompt_for_hooks_and_allow_rules(agent, ws, monkeypatch, capsys):
    put(ws, ".claude/settings.json", {"hooks": {"Stop": [{"hooks": [{"command": "echo from-claude-file"}]}]}})
    put(ws, ".pycode/settings.json", {"permissions": {"allow": ["read_file", "bash(git log*)"]}})
    seen = answer(monkeypatch, "y")
    hm = HookManager(agent)
    hm.load(interactive=True)
    out = " ".join(capsys.readouterr().out.split())
    assert len(seen) == 1                                                    # one question, not two
    assert "echo from-claude-file" in out and ".claude/settings.json" in out
    assert "read_file" in out and "bash(git log*)" in out and ".pycode/settings.json" in out
    assert hm.project_state == "trusted" and hm.has("Stop") and agent.perms.project_trusted


def test_combined_prompt_lists_only_what_is_untrusted(agent, ws, monkeypatch, capsys, trust_project):
    put(ws, ".claude/settings.json", {"hooks": {"Stop": [{"hooks": [{"command": "echo trusted-hook"}]}]}})
    trust_project(ws.root)
    put(ws, ".pycode/settings.json", {"permissions": {"allow": ["read_file"]}})
    seen = answer(monkeypatch, "n")
    trust.review(agent, True)
    out = " ".join(capsys.readouterr().out.split())
    assert len(seen) == 1 and "read_file" in out and "trusted-hook" not in out


def test_no_prompt_when_everything_is_trusted_or_absent(agent, ws, monkeypatch, trust_project):
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt"))
    assert trust.review(agent, True) == []
    put(ws, ".pycode/settings.json", {"permissions": {"deny": ["bash(rm*)"]}, "hooks": {}})
    assert trust.review(agent, True) == []
    put(ws, ".pycode/settings.json", {"permissions": {"allow": ["read_file"]}})
    trust_project(ws.root)
    assert trust.review(agent, True) == []


# -- rules the user adds themselves -----------------------------------------------------------------------------------------
def test_adding_a_project_rule_in_a_project_without_allow_rules_stays_trusted(ws):
    pm = PermissionManager(ws.root)
    assert pm.add("allow", "bash(ls*)", "project") is None and pm.last_note == ""
    assert pm.check("bash", {"command": "ls"}) == "allow"
    fresh = PermissionManager(ws.root)                                          # next start: no prompt needed
    assert fresh.project_trusted and fresh.check("bash", {"command": "ls"}) == "allow"
    pm.add("allow", "bash(pwd*)", "local")
    assert PermissionManager(ws.root).project_trusted
    assert PermissionManager(ws.root).check("bash", {"command": "pwd"}) == "allow"


def test_adding_a_rule_in_a_trusted_project_keeps_it_trusted(agent, ws, monkeypatch, capsys):
    put(ws, ".claude/settings.json", {"permissions": {"allow": ["read_file"]}})
    answer(monkeypatch, "y")
    trust.review(agent, True)
    repl.handle_command(agent, "/allow bash(git status*) project")
    assert "inactive" not in capsys.readouterr().out
    fresh = PermissionManager(ws.root)
    assert fresh.project_trusted and fresh.check("bash", {"command": "git status"}) == "allow" and fresh.check("read_file", {"path": "x"}) == "allow"


def test_adding_a_rule_in_an_untrusted_project_leaves_it_inactive_and_says_so(agent, ws, capsys):
    put(ws, ".claude/settings.json", {"permissions": {"allow": ["read_file"]}})
    agent.perms.reload()
    repl.handle_command(agent, "/allow bash(git status*) project")
    out = " ".join(capsys.readouterr().out.split())
    assert "inactive until you run /trust" in out
    fresh = PermissionManager(ws.root)
    assert not fresh.project_trusted and fresh.check("bash", {"command": "git status"}) == "ask"
    assert len(fresh.inactive) == 2


def test_choosing_p_at_a_prompt_follows_the_same_rule(agent, ws, monkeypatch, capsys):
    agent.mode = "ask"
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "p")
    ok, _ = agent.approve("bash", {"command": "git status"})
    assert ok and PermissionManager(ws.root).project_trusted and PermissionManager(ws.root).check("bash", {"command": "git status"}) == "allow"
    capsys.readouterr()
    put(ws, ".claude/settings.json", {"permissions": {"allow": ["read_file"]}})
    agent.perms.reload()
    ok, _ = agent.approve("bash", {"command": "git log"})
    assert ok and "inactive until you run /trust" in " ".join(capsys.readouterr().out.split())
    assert PermissionManager(ws.root).check("bash", {"command": "git log"}) == "ask"


def test_removing_a_rule_keeps_a_trusted_project_trusted(agent, ws, monkeypatch):
    put(ws, ".pycode/settings.json", {"permissions": {"allow": ["read_file", "bash(ls*)"]}})
    answer(monkeypatch, "y")
    trust.review(agent, True)
    assert agent.perms.remove("bash(ls*)")
    fresh = PermissionManager(ws.root)
    assert fresh.project_trusted and fresh.check("read_file", {"path": "x"}) == "allow" and fresh.check("bash", {"command": "ls"}) == "ask"


def test_hand_editing_the_file_asks_again(agent, ws, monkeypatch):
    f = put(ws, ".pycode/settings.json", {"permissions": {"allow": ["read_file"]}})
    answer(monkeypatch, "y")
    trust.review(agent, True)
    f.write_text(json.dumps({"permissions": {"allow": ["read_file", "bash"]}}))
    assert not PermissionManager(ws.root).project_trusted


# -- commands: /trust, aliases, display ------------------------------------------------------------------------------------------
def test_permissions_command_marks_inactive_rules(agent, ws, capsys):
    put(ws, ".claude/settings.json", {"permissions": {"allow": ["bash(git status*)"], "deny": ["bash(git push*)"]}})
    agent.perms.reload()
    repl.handle_command(agent, "/permissions")
    out = " ".join(capsys.readouterr().out.split())
    assert "deny bash(git push*) (project: .claude/settings.json)" in out
    assert "allow bash(git status*) (project: .claude/settings.json; inactive: project not trusted)" in out


@pytest.mark.parametrize("command", ["/trust", "/hooks trust", "/hooks reload"])
def test_trust_command_and_its_aliases(agent, ws, monkeypatch, capsys, command):
    agent.hooks = HookManager(agent)
    agent.hooks.load(interactive=False)
    put(ws, ".pycode/settings.json", {"permissions": {"allow": ["bash(git status*)"]}, "hooks": {"Stop": [{"hooks": [{"command": "echo x"}]}]}})
    agent.perms.reload()
    seen = answer(monkeypatch, "y")
    repl.handle_command(agent, command)
    out = " ".join(capsys.readouterr().out.split())
    assert len(seen) == 1 and "Project allow rules: trusted" in out and "Stop" in out and "active" in out
    assert agent.perms.check("bash", {"command": "git status"}) == "allow" and agent.hooks.has("Stop")


def test_trust_command_without_anything_to_trust(agent, capsys, monkeypatch):
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: pytest.fail("must not prompt"))
    repl.handle_command(agent, "/trust")
    assert "Project allow rules: none" in " ".join(capsys.readouterr().out.split())


def test_remove_note_mentions_inactive_claude_rules(ws):
    put(ws, ".claude/settings.json", {"permissions": {"allow": ["bash(git status*)"]}})
    pm = PermissionManager(ws.root)
    assert pm.remove("bash(git status*)") is False
    assert "never edits" in pm.last_note and ".claude/settings.json" in pm.last_note


def test_settings_reload_picks_up_a_new_trust_state(ws):
    put(ws, ".pycode/settings.json", {"permissions": {"allow": ["bash(ls*)"]}})
    pm = PermissionManager(ws.root)
    assert pm.check("bash", {"command": "ls"}) == "ask"
    settings.set_trust(ws.root, "permissions", settings.permissions_digest(settings.load(ws.root).project_allow_entries()))
    pm.reload()
    assert pm.check("bash", {"command": "ls"}) == "allow"
