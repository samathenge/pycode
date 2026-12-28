"""User config (~/.pycode/config.json) and per-project settings (<project>/.pycode/settings.json)."""
import json
import os
from pathlib import Path

from . import keyguard, textio

CONFIG_DIR = Path.home() / ".pycode"
CONFIG_PATH = CONFIG_DIR / "config.json"


def load_json(path):
    try:
        data = json.loads(textio.read_loose(path))      # tolerates a BOM / UTF-16 from Notepad or PowerShell
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json_private(path, data):
    """Write JSON readable only by the current user (permissions are a no-op on Windows)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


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
