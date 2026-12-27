"""Workspace: the project folder plus everything the tools share (path safety, which files
the model has read, checkpoints, the shell)."""
import os
from pathlib import Path

from . import safefs
from .checkpoints import Checkpoints
from .errors import ToolError
from .shell import ShellManager


class Workspace:
    image_budget = None      # images read_file may hand to the model in this call; None = images can't be sent
    image_why = ""           # why they can't, for the note the model gets
    upload_gate = None       # set by the agent for one call: (path, asked_for) -> (transcription settings or None, why)
    progress = None          # set by the agent: show a line about a long step
    read_block = None        # set by the agent: (tool, paths, is_link) -> True if a read rule covers a file a search would open

    def __init__(self, root=None, allow_outside=False, shell="auto", checkpoint_base=None, on_output=None):
        self.root = Path(root or Path.cwd()).resolve()
        self.allow_outside = allow_outside
        safefs.set_outside(self.root, allow_outside)
        self.on_output = on_output          # called with each line of live shell output
        self.shell = ShellManager(self.root, allow_outside=allow_outside, pref=shell)
        self.checkpoints = Checkpoints(self.root, base=checkpoint_base)
        self.todos = []                     # the model's to-do list: [{content, status}]
        self.allow_local_web = False        # --allow-local-web: web_fetch may reach loopback/private addresses
        self.skill_roots = set()            # folders of skills loaded this session: read_file may read inside them (never write)
        self._known = {}                    # path -> (mtime_ns, size) as of the last read/write by the agent

    # -- paths -----------------------------------------------------------------
    def safe_path(self, p):
        full = Path(p) if os.path.isabs(p) else self.root / p
        full = safefs.real(full)
        if full is None:
            raise ToolError(f"Can't resolve path (a link loop?): {p}")
        if not self.allow_outside and full != self.root and self.root not in full.parents:
            raise ToolError(f"Path is outside the project directory: {p}")
        return full

    def safe_read_path(self, p):
        """safe_path, or (for reading only) a path inside the folder of a skill loaded in this session."""
        try:
            return self.safe_path(p)
        except ToolError:
            full = safefs.real(Path(p) if os.path.isabs(p) else self.root / p)
            if full is not None and any(r == full or r in full.parents for r in self.skill_roots):
                return full
            raise

    def rel(self, p):
        try:
            return Path(p).relative_to(self.root).as_posix()
        except ValueError:
            return str(p)

    # -- read-before-edit tracking ------------------------------------------------
    @staticmethod
    def _stamp(p):
        st = Path(p).stat()
        return (st.st_mtime_ns, st.st_size)

    def mark_known(self, p):
        try:
            self._known[Path(p)] = self._stamp(p)
        except OSError:
            self._known.pop(Path(p), None)

    def forget(self, p):
        self._known.pop(Path(p), None)

    def require_fresh(self, p, verb):
        """An existing file may only be changed if the model has read it and it hasn't changed since."""
        p = Path(p)
        name = self.rel(p)
        if p not in self._known:
            raise ToolError(f"You have not read {name} yet. Use read_file on it before you {verb} it.")
        try:
            changed = self._stamp(p) != self._known[p]
        except OSError:
            changed = True
        if changed:
            raise ToolError(f"{name} changed on disk since you last read it. Use read_file again before you {verb} it.")
