import pytest

from pycode import tools as T


def test_undo_restores_and_removes_new(ws):
    (ws.root / "a.txt").write_text("orig\n")
    ws.checkpoints.begin_turn("change things")
    T.t_read_file(ws, "a.txt")
    T.t_edit_file(ws, "a.txt", "orig", "changed")
    T.t_write_file(ws, "new.txt", "n")
    T.t_edit_file(ws, "a.txt", "changed", "changed2")   # second change same turn
    assert len(ws.checkpoints.turns) == 1
    msgs, changed = ws.checkpoints.undo_last()
    if any("could NOT remove" in m for m in msgs):
        pytest.skip("no trash in this environment")
    assert (ws.root / "a.txt").read_text() == "orig\n"
    assert not (ws.root / "new.txt").exists()
    assert ws.checkpoints.undo_last() == ([], [])


def test_turns_are_separate(ws):
    ws.checkpoints.begin_turn("one")
    T.t_write_file(ws, "a.txt", "1\n")
    ws.checkpoints.begin_turn("two (no changes)")
    ws.checkpoints.begin_turn("three")
    T.t_read_file(ws, "a.txt")
    T.t_write_file(ws, "a.txt", "3\n")
    assert [d[1] for d in ws.checkpoints.describe()] == ["one", "three"]
    ws.checkpoints.undo_last()
    assert (ws.root / "a.txt").read_text() == "1\n"


def test_prune_old_sessions(ws, tmp_path):
    import os, time
    from pycode.checkpoints import Checkpoints
    old = ws.checkpoints.project_dir / "old-session"
    old.mkdir(parents=True)
    t = time.time() - 40 * 86400
    os.utime(old, (t, t))
    Checkpoints(ws.root)
    assert not old.exists()
