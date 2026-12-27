import pytest

from pycode import tools
from pycode.workspace import Workspace


def test_scratch_scripts_are_cleared_and_nothing_else(tmp_path, monkeypatch):
    send2trash = pytest.importorskip("send2trash")
    trashed = []
    monkeypatch.setattr(send2trash, "send2trash", lambda p: (trashed.append(p), __import__("os").remove(p)))
    ws = Workspace(tmp_path)
    (tmp_path / ".pycode" / "scratch").mkdir(parents=True)
    (tmp_path / ".pycode" / "scratch" / "users.py").write_text("keep")
    tools.t_write_file(ws, ".pycode/scratch/make.py", "print(1)")
    tools.t_write_file(ws, "wanted.py", "print(2)")
    tools.clear_scratch(ws)
    assert [p.rsplit("make", 1)[-1] for p in trashed] == [".py"]
    assert (tmp_path / "wanted.py").exists() and (tmp_path / ".pycode" / "scratch" / "users.py").exists()
