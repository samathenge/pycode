import os
import time

import pytest

from pycode import tools as T
from pycode.checkpoints import Checkpoints


def test_turns_survive_a_restart(ws):
    (ws.root / "a.txt").write_text("orig\n")
    T.t_read_file(ws, "a.txt")
    ws.checkpoints.begin_turn("first change")
    T.t_edit_file(ws, "a.txt", "orig", "changed")
    T.t_write_file(ws, "new.txt", "n")

    # a new session (new Checkpoints object) still sees the earlier turns
    restarted = Checkpoints(ws.root)
    rows = restarted.describe()
    assert len(rows) == 1 and rows[0][1] == "first change"
    assert set(rows[0][2]) == {"a.txt", "new.txt"}

    msgs, changed = restarted.undo_last()
    if any("could NOT remove" in m for m in msgs):
        pytest.skip("no trash in this environment")
    assert (ws.root / "a.txt").read_text() == "orig\n"
    assert not (ws.root / "new.txt").exists()


def test_manifest_is_updated_after_undo(ws):
    ws.checkpoints.begin_turn("only turn")
    T.t_write_file(ws, "x.txt", "1\n")
    ws.checkpoints.undo_last()
    assert Checkpoints(ws.root).describe() == []


def test_turns_of_several_sessions_are_kept_in_order(ws):
    ws.checkpoints.begin_turn("older session turn")
    T.t_write_file(ws, "one.txt", "1\n")
    second = Checkpoints(ws.root)
    second.begin_turn("newer session turn")
    second.record(ws.root / "two.txt")
    labels = [row[1] for row in Checkpoints(ws.root).describe()]
    assert labels == ["older session turn", "newer session turn"]


def test_a_broken_manifest_is_ignored(ws):
    ws.checkpoints.begin_turn("good turn")
    T.t_write_file(ws, "a.txt", "1\n")
    (ws.checkpoints.dir / "turns.json").write_text("{not json", encoding="utf-8")
    assert Checkpoints(ws.root).describe() == []


def test_missing_backup_is_reported_not_crashed(ws):
    (ws.root / "a.txt").write_text("orig\n")
    T.t_read_file(ws, "a.txt")
    ws.checkpoints.begin_turn("turn")
    T.t_edit_file(ws, "a.txt", "orig", "changed")     # creates a real backup
    for backup in ws.checkpoints.dir.glob("*a.txt"):
        backup.unlink()                               # then the backup disappears
    restarted = Checkpoints(ws.root)
    msgs, changed = restarted.undo_last()
    assert any("backup is gone" in m for m in msgs) and changed == []


def test_prune_old_sessions(ws, tmp_path):
    old = ws.checkpoints.project_dir / "old-session"
    old.mkdir(parents=True)
    t = time.time() - 40 * 86400
    os.utime(old, (t, t))
    Checkpoints(ws.root)
    assert not old.exists()
