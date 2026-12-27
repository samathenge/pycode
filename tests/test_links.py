"""Nothing may read outside the project through a symlink or junction (brief 13, item 1)."""
import os
import shutil
import subprocess

import pytest

from pycode import commands, agents, memory, mentions, safefs, settings, skills
from pycode import tools as T
from pycode.errors import ToolError
from pycode.permissions import PermissionManager
from pycode.workspace import Workspace

SECRET = "TOPSECRET-4711"


def link(at, to, folder=False):
    at.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(to, at, target_is_directory=folder)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"can't create symlinks here: {e}")


@pytest.fixture
def outside(tmp_path):
    d = tmp_path / "outside"
    d.mkdir()
    (d / "secret.txt").write_text(f"{SECRET}\n", encoding="utf-8")
    return d


@pytest.fixture(params=["walk", "git"])
def project(request, ws):
    if request.param == "git":
        if not shutil.which("git"):
            pytest.skip("git is not installed")
        subprocess.run(["git", "init", "-q", str(ws.root)], check=True, capture_output=True)
    return ws


def test_grep_glob_and_list_dir_do_not_follow_links_out(project, outside):
    ws = project
    link(ws.root / "file.txt", outside / "secret.txt")
    link(ws.root / "folder", outside, folder=True)
    (ws.root / "ok.txt").write_text("hello\n", encoding="utf-8")
    found = T.t_grep(ws, SECRET)
    assert found.startswith("No matches") and "lead outside the project" in found
    names = T.t_glob(ws, "*")
    assert "ok.txt" in names and "file.txt" not in names and "secret" not in names and "skipped" in names
    listing = T.t_list_dir(ws)
    assert "ok.txt" in listing and "file.txt" not in listing and "folder" not in listing and "skipped 2" in listing
    for call in (lambda: T.t_read_file(ws, "file.txt"), lambda: T.t_grep(ws, SECRET, path="folder"),
                 lambda: T.t_list_dir(ws, "folder")):
        with pytest.raises(ToolError):
            call()


def test_links_inside_the_project_keep_working(project):
    ws = project
    (ws.root / "real.txt").write_text("needle\n", encoding="utf-8")
    link(ws.root / "alias.txt", ws.root / "real.txt")
    found = T.t_grep(ws, "needle")
    assert "alias.txt:1: needle" in found and "real.txt:1: needle" in found and "skipped" not in found
    assert "needle" in T.t_read_file(ws, "alias.txt")


def test_broken_links_and_loops_do_not_crash(project, outside):
    ws = project
    link(ws.root / "broken", outside / "missing")
    link(ws.root / "loop", ws.root / "loop")
    link(ws.root / "a", ws.root / "b")
    link(ws.root / "b", ws.root / "a")
    assert T.t_grep(ws, "x").startswith("No matches")
    T.t_glob(ws, "*")
    T.t_list_dir(ws)
    with pytest.raises(ToolError):
        T.t_read_file(ws, "loop")
    _text, warnings = mentions.expand(ws, "see @loop and @broken")
    assert warnings


def test_allow_outside_still_follows(tmp_path, outside):
    root = tmp_path / "open"
    root.mkdir()
    link(root / "file.txt", outside / "secret.txt")
    link(root / "PYCODE.md", outside / "secret.txt")
    ws = Workspace(root, allow_outside=True)
    try:
        assert f"file.txt:1: {SECRET}" in T.t_grep(ws, SECRET)
        assert any(SECRET in text for _s, _n, text in memory.load(ws))
    finally:
        safefs.set_outside(ws.root, False)
        ws.shell.shutdown()


def test_mentions_refuse_links_out(ws, outside):
    link(ws.root / "file.txt", outside / "secret.txt")
    link(ws.root / "sub" / "folder", outside, folder=True)
    text, warnings = mentions.expand(ws, "read @file.txt and @sub/")
    assert SECRET not in text and "secret.txt" not in text and warnings


def test_instruction_files(ws, outside):
    link(ws.root / "PYCODE.md", outside / "secret.txt")
    assert SECRET not in memory.system_prompt_sections(ws)
    assert "PYCODE.md" in memory.skipped_note(ws.root)
    assert memory.append_note(ws.root / "PYCODE.md", "note", root=ws.root)
    assert (outside / "secret.txt").read_text(encoding="utf-8") == f"{SECRET}\n"
    (ws.root / "AGENTS.md").write_text("use tabs", encoding="utf-8")       # the next name is used instead
    assert "use tabs" in memory.system_prompt_sections(ws)


def test_project_commands_agents_and_skills(ws, outside):
    (outside / "x.md").write_text(f"---\ndescription: {SECRET}\n---\n{SECRET}\n", encoding="utf-8")
    (outside / "sk").mkdir()
    (outside / "sk" / "SKILL.md").write_text(f"---\nname: sk\ndescription: {SECRET}\n---\nbody\n", encoding="utf-8")
    link(ws.root / ".pycode" / "commands" / "x.md", outside / "x.md")
    link(ws.root / ".pycode" / "agents" / "x.md", outside / "x.md")
    link(ws.root / ".claude" / "skills", outside, folder=True)
    cmds, warn_c = commands.discover(ws.root)
    defs, warn_a = agents.discover(ws.root)
    found, warn_s = skills.discover(ws.root)
    assert "x" not in cmds and "x" not in defs and "sk" not in found
    assert warn_c and warn_a and warn_s


def test_linked_settings_keep_only_deny_and_ask(ws, outside):
    (outside / "s.json").write_text('{"permissions": {"allow": ["bash"], "deny": ["read_file(x)"]},'
                                    ' "mcpServers": {"m": {"command": "x"}}}', encoding="utf-8")
    link(ws.root / ".pycode" / "settings.json", outside / "s.json")
    st = settings.load(ws.root)
    assert [(k, r) for k, r, _s in st.permission_rules()] == [("deny", "read_file(x)")]
    assert not st.mcp_servers() and st.warnings
    assert PermissionManager(ws.root).add("allow", "bash(ls)", "project")


def test_read_rules_cover_the_target(ws):
    (ws.root / "private").mkdir()
    (ws.root / "private" / "key.txt").write_text("needle\n", encoding="utf-8")
    link(ws.root / "alias.txt", ws.root / "private" / "key.txt")
    perms = PermissionManager(ws.root)
    perms.add("deny", "read_file(private/*)")
    assert perms.check("read_file", {"path": "alias.txt"}) == "deny"
    assert perms.check("read_file", {"path": "./private/key.txt"}) == "deny"
    ws.read_block = perms.read_blocked
    found = T.t_grep(ws, "needle")
    assert found.startswith("No matches") and "read rule" in found
    other = PermissionManager(ws.root)
    other.add("ask", "read_file(private/*)")
    assert other.check("read_file", {"path": "alias.txt"}) == "prompt"
    ws.read_block = other.read_blocked
    found = T.t_grep(ws, "needle")
    assert "alias.txt" not in found and "private/key.txt" in found


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_windows_junction(project, outside):
    ws = project
    for name, to in (("out", outside), ("up", ws.root)):
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(ws.root / name), str(to)], capture_output=True)
        if r.returncode:
            pytest.skip("can't create a junction here")
    try:
        assert SECRET not in T.t_grep(ws, SECRET)
        assert "secret" not in T.t_glob(ws, "*")
        assert "out" not in T.t_list_dir(ws).split("\n")
        with pytest.raises(ToolError):
            T.t_read_file(ws, "out/secret.txt")
    finally:
        os.rmdir(ws.root / "out")
        os.rmdir(ws.root / "up")
