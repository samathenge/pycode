"""Checkpoints: back up files before the agent changes them, so /undo can roll a turn back.

Backups live under ~/.pycode/checkpoints/<project>/<session>/ (outside your project, so nothing
to gitignore). Only changes made through write_file / edit_file are tracked; changes made by
shell commands are not.

Each session folder also holds a manifest (turns.json) with the label, time and files of every
turn, so after a restart /checkpoints still lists the turns and /undo can still roll the newest
one back (the backups themselves are on disk either way).
"""
import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from . import config, safefs

MANIFEST = "turns.json"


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
        self._dirs = set()     # session folders whose manifest we manage
        self._load()           # turns from earlier sessions, so undo still works after a restart

    # -- session folders -----------------------------------------------------------
    def _prune(self, keep_days):
        """Delete session backup folders older than keep_days (best effort)."""
        try:
            cutoff = time.time() - keep_days * 86400
            for d in self.project_dir.iterdir():
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass

    def _load(self):
        """Read the manifests of earlier sessions (oldest first) so their turns can be listed and undone."""
        try:
            dirs = sorted(d for d in self.project_dir.iterdir() if d.is_dir() and d != self.dir)
        except OSError:
            return
        for d in dirs:
            self._dirs.add(d)
            try:
                data = json.loads((d / MANIFEST).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for entry in data if isinstance(data, list) else []:
                turn = self._from_manifest(d, entry)
                if turn:
                    self.turns.append(turn)
        self.turns.sort(key=lambda t: t["ts"])     # folders sort by name; turns sort by time

    def _from_manifest(self, d, entry):
        try:
            files = {}
            for rel, backup in entry["files"]:
                if backup and Path(str(backup)).name != str(backup):        # a backup is a bare file name in its session folder
                    return None
                path = Path(rel) if Path(rel).is_absolute() else self.root / rel
                if not Path(rel).is_absolute() and ".." in Path(rel).parts:  # a relative path stays inside the project
                    return None
                files[path] = (d / backup) if backup else None
            return {"label": str(entry.get("label", "")), "ts": float(entry.get("ts", 0)),
                    "files": files, "dir": d}
        except (KeyError, TypeError, ValueError):
            return None

    def _save(self):
        """Rewrite the manifest of every session folder we manage (best effort)."""
        by_dir = {d: [] for d in self._dirs | {self.dir}}
        for t in self.turns:
            by_dir.setdefault(t["dir"], []).append(t)
        for d, turns in by_dir.items():
            data = [{"label": t["label"], "ts": t["ts"],
                     "files": [[self._rel(p), Path(b).name if b else None] for p, b in t["files"].items()]}
                    for t in turns]
            try:
                d.mkdir(parents=True, exist_ok=True)
                tmp = d / (MANIFEST + ".tmp")
                tmp.write_text(json.dumps(data), encoding="utf-8")
                tmp.replace(d / MANIFEST)
            except OSError:
                pass

    # -- recording -----------------------------------------------------------------
    def begin_turn(self, label):
        self._current = {"label": " ".join(str(label).split())[:80], "ts": time.time(), "files": {}, "dir": self.dir}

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
        self._save()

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
                if safefs.moved(path) and (backup is not None or os.path.lexists(path)):
                    kept = f" The earlier content is in {backup}." if backup is not None else ""
                    msgs.append(f"did NOT change {rel}: it, or a folder above it, is now a link or junction.{kept}")
                    continue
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
                    if not Path(backup).is_file():
                        msgs.append(f"could NOT restore {rel}: the backup is gone ({backup}).")
                        continue
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(backup, path)
                    msgs.append(f"restored {rel}")
                changed.append(path)
            except OSError as e:
                msgs.append(f"could NOT restore {rel}: {e}")
        self._save()
        return [f"Undid: {turn['label']}"] + msgs, changed
