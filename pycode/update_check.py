"""The "a newer version is available" notice: one background check against PyPI, a small cache, and the version rules.

Guarantees (each one is tested):
- One plain HTTPS GET to the fixed PyPI JSON URL through web.request (the project's TLS setup: verification is never
  disabled, no redirects, at most 5 MB read). The only headers pycode passes are User-Agent `pycode/<version>` and
  Accept: application/json (web.request adds its usual Accept-Encoding: identity and Connection: close plumbing).
- Everything from PyPI is untrusted data: only version strings that parse with packaging.version.Version are kept, and
  they are shown in normalised form. No other text from the response is used, stored or shown.
- The cache (~/.pycode/update-check.json) holds only {"checked_at": unix time, "latest": "<version>"}, written with
  config.write_json_private. A corrupt or odd file is ignored and rewritten.
- The check runs in a daemon thread: it never delays startup, the first prompt or exit. Every failure is silent.
- No check, notice or cache write when update_check is false, PYCODE_NO_UPDATE_CHECK is set, CI is set, the output is
  -p/JSON, or stdin/stdout is not a terminal (see enabled()).
"""
import json
import os
import sys
import threading
import time

from packaging.version import InvalidVersion, Version

from . import __version__, config, web

PYPI_JSON_URL = "https://pypi.org/pypi/pycode-terminal-agent/json"
RELEASES_URL = "https://github.com/samathenge/pycode/releases"
DIST_NAME = "pycode-terminal-agent"
CACHE_TTL = 3600                # a successful check is reused for an hour
TIMEOUT = 3.0                   # seconds in total; no retries
MAX_BYTES = 5_000_000            # ignore responses over about 5 MB
OFF_ENV = "PYCODE_NO_UPDATE_CHECK"

_notice = None                  # (latest, installed) for this session, from the cache or the background result
_notice_lock = threading.Lock()
_started = False


# -- versions ----------------------------------------------------------------------------------------------------
def installed_version():
    try:
        return Version(__version__)
    except InvalidVersion:
        return None


def parse_version(text):
    """A version string from anywhere untrusted, normalised, or None: short printable ASCII that parses."""
    if not isinstance(text, str):
        return None
    if not 0 < len(text) <= 64 or not all(32 < ord(c) < 127 for c in text):
        return None
    try:
        return Version(text)
    except InvalidVersion:
        return None


def _yanked(info):
    return isinstance(info, dict) and bool(info.get("yanked"))


def latest_allowed(data, installed):
    """The highest version in the `releases` keys that may be offered to `installed`, or None. Releases with no files
    or with every file yanked are ignored; a release must be newer than `installed`, and pre-releases are candidates
    only when `installed` is itself a pre-release."""
    if not isinstance(data, dict) or installed is None:
        return None
    releases = data.get("releases")
    if not isinstance(releases, dict):
        return None
    allow_pre = installed.is_prerelease
    best = None
    for key, files in releases.items():
        v = parse_version(key)
        if v is None or v <= installed or (v.is_prerelease and not allow_pre):
            continue
        if isinstance(files, list) and (not files or all(_yanked(f) for f in files)):
            continue                      # nothing installable: every file yanked (or no files at all)
        if best is None or v > best:
            best = v
    return best


# -- fetch -------------------------------------------------------------------------------------------------------
def fetch_json(url=PYPI_JSON_URL, timeout=TIMEOUT):
    """The parsed PyPI JSON, or None on any failure (offline, DNS, TLS, timeout, non-200, bad JSON, oversize)."""
    try:
        resp = web.request("GET", url, headers={"User-Agent": web.USER_AGENT, "Accept": "application/json"},
                           max_bytes=MAX_BYTES, timeout=timeout)
        if resp.status != 200 or resp.truncated:
            return None
        data = json.loads(resp.body.decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


# -- cache -------------------------------------------------------------------------------------------------------
def cache_path():
    return config.CONFIG_DIR / "update-check.json"


def read_cache():
    """{"checked_at": float, "latest": Version} or None. Anything odd is ignored (the file is rewritten later)."""
    try:
        data = json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    checked, latest = data.get("checked_at"), parse_version(data.get("latest"))
    if isinstance(checked, bool) or not isinstance(checked, (int, float)) or latest is None:
        return None
    return {"checked_at": float(checked), "latest": latest}


def write_cache(latest, now=None):
    """Store {"checked_at": now, "latest": "<version>"} privately. A failure (read-only home, ...) is ignored."""
    try:
        config.write_json_private(cache_path(), {"checked_at": int(now if now is not None else time.time()),
                                                 "latest": str(Version(str(latest)))})
    except Exception:
        pass


FUTURE_SKEW = 300               # a cache stamped more than this far ahead of now is stale (a wrong clock once)


def fresh(entry, now=None):
    now = now if now is not None else time.time()
    return entry is not None and -FUTURE_SKEW <= now - entry["checked_at"] < CACHE_TTL


def check(fetch=None, now=None, force=False):
    """One check, from the cache when it is fresh (unless forced), else over the network. Returns the newest Version
    that may be offered (the installed one when nothing is newer), or None when the check failed. So None always
    means "could not check", never "up to date". The cache is written only after a successful network check."""
    fetch = fetch or fetch_json        # looked up at call time, so tests can replace it
    entry = read_cache()
    if not force and fresh(entry, now):
        return entry["latest"]
    installed = installed_version()
    data = fetch()
    if data is None or not isinstance(data.get("releases"), dict):
        return None
    latest = latest_allowed(data, installed)
    written = latest or installed
    if written is not None:
        write_cache(written, now)
    return written


# -- what the session shows --------------------------------------------------------------------------------------
def note_from_cache():
    """Seed the session notice from the cache (only called when the check is enabled)."""
    global _notice
    entry, installed = read_cache(), installed_version()
    if entry and installed is not None and entry["latest"] > installed:
        with _notice_lock:
            _notice = (entry["latest"], installed)


def newer():
    """(latest, installed) when a newer version is known in this session, else None."""
    with _notice_lock:
        return _notice


def segment():
    """The short status-line text ('update 0.4.0b19') or ''."""
    found = newer()
    return f"update {found[0]}" if found else ""


# -- the background check ----------------------------------------------------------------------------------------
def enabled(cfg=None, argv=None):
    """May the automatic check run at all? Off with update_check false, PYCODE_NO_UPDATE_CHECK, CI, -p, a JSON output
    format, or a non-terminal stdin/stdout."""
    try:
        if os.environ.get(OFF_ENV) or os.environ.get("CI"):
            return False
        cfg = config.load_config() if cfg is None else cfg
        if cfg.get("update_check", True) is False:
            return False
        args = list(sys.argv[1:] if argv is None else argv)
        if "-p" in args or "--prompt" in args or any(a.startswith("--prompt=") for a in args):
            return False
        for i, a in enumerate(args):
            if a == "--output-format" and i + 1 < len(args) and args[i + 1] in ("json", "stream-json"):
                return False
            if a.startswith("--output-format=") and a.split("=", 1)[1] in ("json", "stream-json"):
                return False
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except Exception:
        return False


def start(on_ready=None, cfg=None, argv=None, fetch=fetch_json):
    """Begin the background check (once per process) when enabled(). `on_ready` runs in the worker once a newer
    version is known. Returns the thread, or None when nothing was started. Never blocks, never raises."""
    global _started
    try:
        if _started or not enabled(cfg, argv):
            return None
        _started = True
        note_from_cache()
        t = threading.Thread(target=_worker, args=(on_ready, fetch), name="update-check", daemon=True)
        t.start()
        return t
    except Exception:
        return None


def _worker(on_ready, fetch):
    global _notice
    try:
        latest = check(fetch=fetch)
        installed = installed_version()
        if latest is not None and installed is not None and latest > installed:
            with _notice_lock:
                _notice = (latest, installed)
            if on_ready is not None:
                on_ready()
    except Exception:
        pass


def reset_for_tests():
    global _notice, _started
    with _notice_lock:
        _notice = None
    _started = False
