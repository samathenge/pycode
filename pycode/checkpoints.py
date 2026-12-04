"""Checkpoints: back up files before the agent changes them, so /undo can roll a turn back.

Backups live under ~/.pycode/checkpoints/<project>/<session>/ (outside your project, so nothing
to gitignore). Only changes made through write_file / edit_file are tracked; changes made by
shell commands are not.
"""
import hashlib
import shutil
import time
import uuid
from pathlib import Path

from . import config


class Checkpoints:
    def __init__(self, root, base=None, keep_days=14):
        self.root = Path(root)
        base = Path(base) if base else config.CONFIG_DIR / "checkpoints"
        self.project_dir = base / hashlib.sha1(str(self.root).encode()).hexdigest()[:10]
        self.dir = self.project_dir / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
        self.turns = []        # oldest first; only turns that changed something
        self._current = None
        self._counter = 0
        self._prune(keep_days)

    def _prune(self, keep_days):
        """Delete session backup folders older than keep_days (best effort)."""
        try:
            cutoff = time.time() - keep_days * 86400
            for d in self.project_dir.iterdir():
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass

    def begin_turn(self, label):
        self._current = {"label": " ".join(str(label).split())[:80], "ts": time.time(), "files": {}}

    def record(self, path):
        """Call BEFORE modifying `path`. Saves the original once per turn."""
        path = Path(path)
        if self._current is None:
            self.begin_turn("(no prompt)")
        turn = self._current
        if path in turn["files"]:
            return
        if path.is_file():
            self.dir.mkdir(parents=True, exist_ok=True)
            self._counter += 1
            backup = self.dir / f"{self._counter}-{path.name}"
            shutil.copy2(path, backup)
            turn["files"][path] = backup
        else:
            turn["files"][path] = None   # did not exist: undo removes it
        if turn not in self.turns:
            self.turns.append(turn)

    def describe(self):
        """[(number, label, [relative file names])], oldest first."""
        out = []
        for i, t in enumerate(self.turns, 1):
            out.append((i, t["label"], [self._rel(p) for p in t["files"]]))
        return out

    def _rel(self, p):
        try:
            return Path(p).relative_to(self.root).as_posix()
        except ValueError:
            return str(p)

    def undo_last(self):
        """Roll back the most recent turn that changed files. Returns (messages, changed_paths)."""
        if not self.turns:
            return [], []
        turn = self.turns.pop()
        msgs, changed = [], []
        for path, backup in reversed(list(turn["files"].items())):
            rel = self._rel(path)
            try:
                if backup is None:
                    if path.exists():
                        try:
                            from send2trash import send2trash
                            send2trash(str(path))
                            msgs.append(f"removed {rel} (it was created in that turn; moved to the Recycle Bin/Trash)")
                        except Exception as e:
                            msgs.append(f"could NOT remove {rel}: {type(e).__name__}: {e}. Delete it yourself if you want it gone.")
                            continue
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(backup, path)
                    msgs.append(f"restored {rel}")
                changed.append(path)
            except OSError as e:
                msgs.append(f"could NOT restore {rel}: {e}")
        return [f"Undid: {turn['label']}"] + msgs, changed
