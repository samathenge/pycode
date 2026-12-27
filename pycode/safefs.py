"""Where a path really leads. Anything that opens or walks files in the project asks here, so a symlink or Windows
junction can't carry a read outside it unless outside access is allowed (--allow-outside)."""
import errno
import os
import stat
from pathlib import Path

_OPEN = set()          # project roots whose Workspace allows outside access; loaders that only get `root` look here


def set_outside(root, allowed):
    (_OPEN.add if allowed else _OPEN.discard)(os.path.normcase(str(root)))


def is_link(p):
    """Symlink, or Windows junction / other reparse point."""
    try:
        st = os.lstat(p)
    except (OSError, ValueError):
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def is_name_link(p):
    """A symlink or junction: a name that stands for another place. Unlike is_link, not other reparse points (such as a
    OneDrive file that is only online), which are the file itself."""
    try:
        st = os.lstat(p)
    except (OSError, ValueError):
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == 0xA0000003      # IO_REPARSE_TAG_MOUNT_POINT


def moved(p):
    """For a path that was fully resolved earlier: is it, or a folder above it, now a link leading somewhere else?"""
    if is_name_link(p):
        return True
    parent = real(Path(p).parent)
    return parent is None or os.path.normcase(str(parent)) != os.path.normcase(str(Path(p).parent))


def real(p):
    """The fully resolved path, or None for a link loop or a path that can't be resolved. A broken link resolves to the
    missing target."""
    try:
        out = os.path.realpath(p)
        try:
            os.stat(out)
        except OSError as e:
            if e.errno == errno.ELOOP or getattr(e, "winerror", None) == 1921:
                return None
    except (OSError, ValueError, RuntimeError):
        return None
    return Path(out)


def within(path, root):
    return path == root or root in path.parents


def readable(p, root):
    """May `p`, a file of the project at `root`, be opened? True if it resolves inside the project."""
    if os.path.normcase(str(root)) in _OPEN:
        return True
    target, base = real(p), real(root)
    if target is not None and base is not None and within(target, base):
        return True
    try:
        return os.path.normcase(str(Path(root).resolve())) in _OPEN
    except (OSError, RuntimeError):
        return False
