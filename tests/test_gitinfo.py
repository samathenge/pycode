import shutil
import subprocess

import pytest

from pycode import gitinfo
from pycode import tools as T
from pycode.agent import build_system_prompt

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-C", str(root), *args],
                   check=True, capture_output=True)


@pytest.fixture
def repo(ws):
    git(ws.root, "init", "-q")
    (ws.root / ".gitignore").write_text("secret/\n*.log\n")
    (ws.root / "a.py").write_text("needle = 1\n")
    (ws.root / "secret").mkdir()
    (ws.root / "secret" / "keys.txt").write_text("needle in secret\n")
    (ws.root / "run.log").write_text("needle in log\n")
    git(ws.root, "add", ".gitignore", "a.py")
    git(ws.root, "commit", "-q", "-m", "first commit")
    return ws


def test_not_a_repo(ws):
    assert gitinfo.status_block(ws.root) == ""
    assert gitinfo.list_files(ws.root) is None
    assert "Git status" not in build_system_prompt(ws)


def test_status_block_clean_then_dirty(repo):
    block = gitinfo.status_block(repo.root)
    assert "Branch:" in block and "clean" in block and "first commit" in block
    (repo.root / "a.py").write_text("changed\n")
    (repo.root / "new.py").write_text("")
    block = gitinfo.status_block(repo.root)
    assert "2 changed/untracked" in block and "a.py" in block and "new.py" in block
    assert "Git status" in build_system_prompt(repo)


def test_status_block_no_commits_and_detached(ws):
    git(ws.root, "init", "-q")
    assert "no commits yet" in gitinfo.status_block(ws.root)
    (ws.root / "f").write_text("x")
    git(ws.root, "add", "f")
    git(ws.root, "commit", "-q", "-m", "c1")
    git(ws.root, "checkout", "-q", "--detach")
    assert "detached HEAD" in gitinfo.status_block(ws.root)


def test_glob_grep_list_dir_respect_gitignore(repo):
    assert T.t_glob(repo, "**/*.txt") == "No matches"
    assert "run.log" not in T.t_glob(repo, "*")
    out = T.t_grep(repo, "needle")
    assert "a.py:1" in out and "secret" not in out and "run.log" not in out
    listing = T.t_list_dir(repo, ".").splitlines()
    assert "a.py" in listing and "secret/" not in listing and "run.log" not in listing


def test_untracked_unignored_files_are_found(repo):
    (repo.root / "fresh.py").write_text("needle = 2\n")
    assert "fresh.py" in T.t_glob(repo, "*.py")


def test_deleted_tracked_file_not_listed(repo):
    (repo.root / "a.py").unlink()
    assert "a.py" not in T.t_glob(repo, "*.py")


def test_node_modules_skipped_even_if_untracked(repo):
    (repo.root / "node_modules" / "pkg").mkdir(parents=True)
    (repo.root / "node_modules" / "pkg" / "x.js").write_text("needle")
    assert "node_modules" not in T.t_grep(repo, "needle")


def test_subfolder_scope(repo):
    (repo.root / "sub").mkdir()
    (repo.root / "sub" / "b.py").write_text("needle = 3\n")
    out = T.t_grep(repo, "needle", path="sub")
    assert out.strip() == "sub/b.py:1: needle = 3"


def test_fallback_when_git_missing(repo, monkeypatch):
    monkeypatch.setattr(gitinfo.shutil, "which", lambda name: None)
    assert gitinfo.list_files(repo.root) is None
    assert gitinfo.status_block(repo.root) == ""
    assert "run.log" in T.t_glob(repo, "*.log")          # old behaviour: ignore rules not applied
    assert "secret/keys.txt" in T.t_glob(repo, "secret/*")


def test_workspace_in_subfolder_of_repo(ws):
    git(ws.root, "init", "-q")
    sub = ws.root / "pkg"
    sub.mkdir()
    (sub / "m.py").write_text("needle")
    (ws.root / "top.py").write_text("needle")
    from pycode.workspace import Workspace
    w2 = Workspace(sub)
    try:
        assert gitinfo.list_files(w2.root) == [sub / "m.py"]
        assert T.t_grep(w2, "needle").strip() == "m.py:1: needle"
    finally:
        w2.shell.shutdown()


# -- SKIP_DIRS applies in git mode too (regression fix) ---------------------------------------
def test_skip_dirs_apply_to_untracked_unignored_folders(repo):
    for d in ("venv", ".venv", "build", "dist", ".idea", ".mypy_cache", ".pytest_cache"):
        (repo.root / d).mkdir()
        (repo.root / d / "x.py").write_text("needle = 9\n")
    (repo.root / "src").mkdir()
    (repo.root / "src" / "ok.py").write_text("needle = 5\n")
    globbed = T.t_glob(repo, "**/*.py")
    grepped = T.t_grep(repo, "needle")
    for d in ("venv", ".venv", "build", "dist", ".idea", ".mypy_cache", ".pytest_cache"):
        assert d + "/" not in globbed and d + "/" not in grepped, d
    assert "src/ok.py" in globbed and "src/ok.py:1" in grepped


def test_skip_dirs_also_hide_tracked_files_inside_them(repo):
    (repo.root / "build").mkdir()
    (repo.root / "build" / "t.py").write_text("needle = 1\n")
    git(repo.root, "add", "build/t.py")
    assert "build/t.py" not in T.t_glob(repo, "**/*.py")


def test_file_named_like_a_skip_dir_is_not_skipped(repo):
    (repo.root / "build").write_text("needle in a file called build\n")
    assert "build:1" in T.t_grep(repo, "needle")


def test_list_dir_still_shows_build_folder(repo):
    (repo.root / "build").mkdir()
    (repo.root / "build" / "b.py").write_text("")
    assert "build/" in T.t_list_dir(repo, ".").splitlines()      # list_dir never filtered by SKIP_DIRS; unchanged


def test_one_skip_set_shared_by_both_paths():
    assert T.SKIP_DIRS is gitinfo.SKIP_DIRS


# -- notice when git refuses to run ------------------------------------------------------------
def test_refusal_notice_when_git_cannot_run(ws, monkeypatch):
    (ws.root / ".git").mkdir()
    monkeypatch.setattr(gitinfo, "_git", lambda *a, **k: None)
    note = gitinfo.refusal_notice(ws.root)
    assert "refused to run" in note and "safe.directory" in note and ws.root.resolve().as_posix() in note


def test_refusal_notice_silent_cases(ws, monkeypatch):
    assert gitinfo.refusal_notice(ws.root) is None                       # no .git folder
    (ws.root / ".git").mkdir()
    monkeypatch.setattr(gitinfo, "_git", lambda *a, **k: b"true\n")
    assert gitinfo.refusal_notice(ws.root) is None                       # git works
    monkeypatch.setattr(gitinfo, "_git", lambda *a, **k: None)
    monkeypatch.setattr(gitinfo.shutil, "which", lambda n: None)
    assert gitinfo.refusal_notice(ws.root) is None                       # git not installed


def test_refusal_notice_found_from_subfolder_and_real_repo_is_silent(repo):
    sub = repo.root / "pkg"
    sub.mkdir()
    assert gitinfo.refusal_notice(sub) is None                           # real repo, git works
