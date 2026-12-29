"""User config (~/.pycode/config.json) and per-project settings (<project>/.pycode/settings.json)."""
import json
import os
import stat
import tempfile
import time
from pathlib import Path

from . import keyguard, safefs, textio


CONFIG_DIR = Path.home() / ".pycode"
CONFIG_PATH = CONFIG_DIR / "config.json"


def load_json(path):
    try:
        data = json.loads(textio.read_loose(path))      # tolerates a BOM / UTF-16 from Notepad or PowerShell
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def atomic_write(path, data, encoding="utf-8", private=False):
    """Write `data` to `path` atomically: a temp file in the same folder, flush, fsync, then os.replace.

    A symlink is preserved: if `path` is a link, the write goes to its real target, never through
    the link itself (the caller has already checked the link's target is allowed to be written).
    Any failure (a write or fsync, or a replace that is not retryable) leaves the existing file
    untouched and removes the temp file. os.replace is retried only for PermissionError (the file
    is held open; mainly on Windows) and only three times, briefly.

    private=True forces 0o600 on the result (private files such as the user config). Any other file
    keeps its current permissions.
    """
    raw = Path(path)
    # Keep a link: write to its real target, never through the link itself.
    if safefs.is_name_link(raw):
        try:
            real = Path(os.path.realpath(raw))
        except OSError:
            real = raw
    else:
        real = raw
    real.parent.mkdir(parents=True, exist_ok=True)

    # Remember the target's current mode so we can restore it for non-private writes.
    old_mode = None
    if real.is_file():
        try:
            old_mode = stat.S_IMODE(os.stat(real).st_mode)
        except OSError:
            pass

    fd, tmp = tempfile.mkstemp(prefix=real.name + ".tmp.", dir=str(real.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(3):
            try:
                os.replace(tmp, str(real))
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05)
        if private:
            try:
                os.chmod(str(real), 0o600)
            except OSError:
                pass
        elif old_mode is not None:
            try:
                os.chmod(str(real), old_mode)
            except OSError:
                pass
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def write_json_private(path, data):
    """Write JSON readable only by the current user (permissions are a no-op on Windows)."""
    atomic_write(path, json.dumps(data, indent=2) + "\n", private=True)


def load_config():
    data = load_json(CONFIG_PATH)
    keyguard.register_config(data)
    return data


def write_config(cfg):
    write_json_private(CONFIG_PATH, cfg)


def project_settings_path(root):
    return Path(root) / ".pycode" / "settings.json"


# Claude Code's folder, read (never written) for the files pycode can also use: settings, commands, skills, agents, memory.
CLAUDE_DIR = Path.home() / ".claude"
