"""/undo never writes through a link; delete_file removes a link, never its target (brief 14, item 2)."""
import os
import subprocess

import pytest

from pycode import safefs
from pycode import tools as T

from test_links import link


@pytest.fixture(autouse=True)
def no_real_bin(monkeypatch):
    send2trash = pytest.importorskip("send2trash")
    monkeypatch.setattr(send2trash, "send2trash", lambda p: pytest.fail(f"a link or its target was sent to the bin: {p}"))


def changed(ws, rel, new):
    p = ws.safe_path(rel)
    ws.mark_known(p)
    ws.checkpoints.begin_turn("t")
    T.t_write_file(ws, rel, new)
    return p


@pytest.mark.parametrize("where", ["inside", "outside", "broken"])
def test_undo_does_not_write_through_a_file_link(ws, tmp_path, where):
    (ws.root / "a.txt").write_text("old")
    p = changed(ws, "a.txt", "new")
    target = (ws.root if where == "inside" else tmp_path) / "victim.txt"
    if where != "broken":
        target.write_text("victim")
    p.unlink()
    link(p, target)
    msgs, done = ws.checkpoints.undo_last()
    assert any("did NOT change a.txt" in m for m in msgs) and not done
    assert target.read_text() == "victim" if where != "broken" else not target.exists()


def test_undo_does_not_write_through_a_linked_folder(ws, tmp_path):
    (ws.root / "d").mkdir()
    (ws.root / "d" / "a.txt").write_text("old")
    changed(ws, "d/a.txt", "new")
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.txt").write_text("victim")
    os.rename(ws.root / "d", ws.root / "d2")
    link(ws.root / "d", other, folder=True)
    ws.checkpoints.undo_last()
    assert (other / "a.txt").read_text() == "victim"


def test_undo_does_not_remove_through_a_linked_folder(ws, tmp_path):
    (ws.root / "d").mkdir()
    changed(ws, "d/new.txt", "x")
    other = tmp_path / "other"
    other.mkdir()
    (other / "new.txt").write_text("victim")
    os.rename(ws.root / "d", ws.root / "d2")
    link(ws.root / "d", other, folder=True)
    ws.checkpoints.undo_last()
    assert (other / "new.txt").read_text() == "victim"


@pytest.mark.parametrize("kind", ["file", "folder", "outside", "broken"])
def test_delete_removes_the_link_only(ws, tmp_path, kind):
    target = (tmp_path if kind == "outside" else ws.root) / "target"
    if kind == "folder":
        target.mkdir()
        (target / "keep.txt").write_text("keep")
    elif kind != "broken":
        target.write_text("keep")
    link(ws.root / "ln", target, folder=kind == "folder")
    out = T.t_delete_file(ws, "ln")
    assert "Removed the link" in out and not os.path.lexists(ws.root / "ln")
    if kind == "folder":
        assert (target / "keep.txt").read_text() == "keep"
    elif kind != "broken":
        assert target.read_text() == "keep"


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_delete_and_undo_with_a_junction(ws, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.txt").write_text("victim")
    (ws.root / "d").mkdir()
    (ws.root / "d" / "a.txt").write_text("old")
    changed(ws, "d/a.txt", "new")
    os.rename(ws.root / "d", ws.root / "d2")
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(ws.root / "d"), str(other)], capture_output=True)
    if r.returncode:
        pytest.skip("can't create a junction here")
    assert safefs.is_name_link(ws.root / "d")
    ws.checkpoints.undo_last()
    assert (other / "a.txt").read_text() == "victim"
    assert "Removed the link" in T.t_delete_file(ws, "d")
    assert (other / "a.txt").read_text() == "victim" and not os.path.lexists(ws.root / "d")
