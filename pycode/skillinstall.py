"""/skill install | update | remove: skills from GitHub (or a local folder), only ever typed by the user.

Rules this module keeps (each has tests in tests/test_skillinstall.py):
- Nothing downloaded is run, imported or evaluated. Installing = download, inspect, show, copy files.
- Every install and update is confirmed by the user after the review screen. No flag or setting skips it; -p / no terminal / end of
  input = no. The prompt is shown in /auto quiet mode too.
- No automatic updates: nothing here runs unless the user types /skill. No tool the model can call reaches this module.
- Network: only web.request, only to api.github.com and codeload.github.com. GITHUB_TOKEN (optional) goes to those two hosts only and
  is never printed, logged or stored.
- Zip archives are checked from the central directory before anything is written; the chosen folder is extracted into a staging
  folder inside the destination's parent, which is removed on every exit path.
"""
import difflib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
import zipfile
import zlib
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from . import commands, config, frontmatter, settings, skills, textio, ui, web
from .errors import ToolError
from .ui import escape

ALLOWED_HOSTS = ("api.github.com", "codeload.github.com")
MAX_DOWNLOAD = 20 * 1024 * 1024          # bytes of archive
MAX_ENTRIES = 20_000                     # entries in the archive
MAX_ARCHIVE_BYTES = 200 * 1024 * 1024    # declared size of everything in the archive
MAX_RATIO = 200                          # declared size : compressed size, per entry ...
RATIO_FLOOR = 64 * 1024                  # ... for entries larger than this (tiny files can legitimately compress 300:1)
MAX_PATH = 200                           # characters in an entry name
MAX_SKILL_FILES = 500
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_SKILL_TOTAL = 15 * 1024 * 1024
MAX_FOLDER_DEPTH = 6
SEARCH_DEPTH = 4
WIN_PATH_LIMIT = 250                     # longest full path we create (Windows stops at 260)
PREVIEW_LINES = 40
LIST_CAP = 60
CODE_EXT = frozenset({".py", ".ps1", ".psm1", ".bat", ".cmd", ".sh", ".bash", ".js", ".mjs", ".ts", ".exe", ".dll", ".msi", ".vbs",
                      ".jar", ".com", ".scr", ".rb", ".pl", ".php", ".lnk", ".reg", ".wsf", ".so", ".dylib", ".app"})
BIN = "Recycle Bin" if os.name == "nt" else "Trash"

USAGE = """Usage:
  /skill install <source> [--project] [--name <name>] [--ref <branch|tag|sha>] [--force]
  /skill update <name>
  /skill remove <name>
<source> is owner/repo, owner/repo/path/to/skill-folder, a github.com URL (https://github.com/owner/repo/tree/<ref>/path), or a local
folder starting with ./ ../ / ~ or a drive letter. Installing shows what is in the skill and asks before anything is copied; nothing
that is downloaded is ever run. Skills go to ~/.pycode/skills/<name> (or <project>/.pycode/skills/<name> with --project)."""


class InstallError(Exception):
    """A problem with a short, plain message for the user."""


class Cancelled(InstallError):
    """The user said no (or pycode could not ask). Nothing was changed."""


def _safe(text):
    """Text from a download made safe to print: control and invisible characters (terminal escapes, bidi tricks) become '?'."""
    return "".join("?" if (unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co") and ch not in "\n\t") else ch for ch in str(text))


def _p(text="", style=None):
    ui.console.print(_safe(text), style=style, markup=False, highlight=False, soft_wrap=True)


def _err(text):
    ui.console.print(f"[red]{escape(_safe(text))}[/]", highlight=False, soft_wrap=True)


# -- source parsing --------------------------------------------------------------------------------------------------
Source = namedtuple("Source", "kind owner repo path ref local")      # kind: 'github' | 'local'
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_REF = re.compile(r"^[A-Za-z0-9._/@+-]{1,200}$")
_SHA = re.compile(r"^[0-9a-fA-F]{40}$")


def _check_ref(ref):
    if (not _REF.match(ref) or ".." in ref or "//" in ref or ref.startswith(("/", "-", ".")) or ref.endswith(("/", ".", ".lock"))
            or "@{" in ref):
        raise InstallError(f"'{_safe(ref)[:80]}' is not a valid branch, tag or commit name.")
    return ref


def _clean_path_segments(segs):
    out = []
    for s in segs:
        s = unquote(s)
        if s in ("", ".", "..") or "\\" in s or ":" in s or any(unicodedata.category(c) in ("Cc", "Cf") for c in s):
            raise InstallError("The path inside the repository has an empty, '..' or unsafe part.")
        out.append(s)
    return out


def _is_local(text):
    return (text in (".", "..") or text.startswith(("./", "../", ".\\", "..\\", "/", "\\", "~"))
            or re.match(r"^[A-Za-z]:[\\/]", text) is not None)


def parse_source(text, ref=None, base=None):
    """Turn what the user typed into a Source, or raise InstallError (other hosts, malformed input)."""
    text = str(text or "").strip()
    if not text:
        raise InstallError("Say where the skill is: owner/repo, owner/repo/path, a github.com URL or a local folder.")
    if len(text) > 2048 or any(unicodedata.category(c) in ("Cc", "Cf") for c in text):
        raise InstallError("That source has control characters or is too long.")
    if ref is not None:
        ref = _check_ref(str(ref))
    if _is_local(text):
        if ref:
            raise InstallError("--ref only applies to GitHub sources.")
        p = Path(os.path.expanduser(text))
        if not p.is_absolute() and base is not None:
            p = Path(base) / p
        return Source("local", "", "", "", None, p)
    if "://" in text or text.lower().startswith(("github.com/", "www.github.com/")):
        if "://" not in text:
            text = "https://" + text
        try:
            parts = urlsplit(text)
            host = (parts.hostname or "").lower()
        except ValueError:
            raise InstallError("That is not a valid URL.")
        if host not in ("github.com", "www.github.com"):
            raise InstallError(f"Only GitHub (github.com) and local folders are supported, not '{_safe(host or text)[:60]}'.")
        if parts.scheme != "https":
            raise InstallError("Use an https://github.com/... URL.")
        try:
            port = parts.port
        except ValueError:
            port = -1
        if parts.username or parts.password or "@" in parts.netloc or port or parts.query:
            raise InstallError("Use a plain https://github.com/owner/repo[/tree/<ref>/path] URL (no login, port or query).")
        segs = [s for s in parts.path.split("/") if s != ""]
        if len(segs) < 2:
            raise InstallError("A GitHub URL needs an owner and a repository: https://github.com/owner/repo.")
        owner, repo, rest = segs[0], segs[1], segs[2:]
        url_ref = None
        if rest:
            if rest[0] not in ("tree", "blob") or len(rest) < 2:
                raise InstallError("Unsupported GitHub URL. Use https://github.com/owner/repo or .../tree/<ref>/path/to/folder.")
            tail = [unquote(s) for s in rest[1:]]
            if ref:                                  # --ref may contain slashes (feature/x): the URL then has to start with it
                want = ref.split("/")
                if tail[:len(want)] != want:
                    raise InstallError("--ref does not match the ref in the URL.")
                url_ref, rest = ref, tail[len(want):]
            else:
                url_ref, rest = _check_ref(tail[0]), tail[1:]
        ref = url_ref or ref
    else:
        if "\\" in text:
            raise InstallError("Use / between parts (owner/repo/path). Local folders start with ./ or a drive letter.")
        segs = text.split("/")
        if len(segs) < 2:
            raise InstallError("Use owner/repo (GitHub) or a local folder such as ./my-skill.")
        owner, repo, rest = segs[0], segs[1], segs[2:]
    repo = repo[:-4] if repo.lower().endswith(".git") else repo
    if not _OWNER.match(owner) or not _REPO.match(repo) or repo in (".", ".."):
        raise InstallError(f"'{_safe(owner)[:50]}/{_safe(repo)[:50]}' is not a valid GitHub owner/repository.")
    return Source("github", owner, repo, "/".join(_clean_path_segments(rest)), ref, None)


def canonical(src, path=None):
    if src.kind == "local":
        return str(src.local)
    p = src.path if path is None else path
    return f"{src.owner}/{src.repo}" + (f"/{p}" if p else "")


# -- fetching (GitHub) ---------------------------------------------------------------------------------------------------
def _token():
    t = os.environ.get("GITHUB_TOKEN", "").strip()
    return t if t and re.fullmatch(r"[\x21-\x7e]+", t) else None      # anything odd (spaces, newlines) is ignored, never sent


def _scrub(text):
    t = os.environ.get("GITHUB_TOKEN", "").strip()
    return str(text).replace(t, "***") if len(t) >= 4 else str(text)


def _gh_get(url, accept, max_bytes, timeout=None):
    """One GET through web.request. Only api.github.com and codeload.github.com over https; the token goes to those two only."""
    if not url.startswith("https://") or web.url_host(url) not in ALLOWED_HOSTS:
        raise InstallError("Refusing to contact any host except api.github.com and codeload.github.com.")
    headers = {"Accept": accept}
    if web.url_host(url) == "api.github.com":
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    tok = _token()
    if tok:
        headers["Authorization"] = "Bearer " + tok
    try:
        return web.request("GET", url, headers=headers, max_bytes=max_bytes, timeout=timeout)
    except ToolError as e:
        msg = _scrub(e)
        if "certificate" in msg.lower() or "TLS" in msg:
            raise InstallError(msg + " (See \"TLS / certificate problems\" in the README.)")
        if "resolve" in msg.lower() or "connect" in msg.lower():
            raise InstallError("Could not reach GitHub (offline, or a DNS/firewall problem): " + msg)
        raise InstallError(msg)


def _raise_for(resp, what):
    st = resp.status
    if st == 200:
        return
    hint = "" if _token() else " For a private repository or a higher limit, set the GITHUB_TOKEN environment variable."
    low = (resp.body or b"")[:2000].lower()
    if st in (301, 302, 307, 308):
        raise InstallError(f"GitHub redirected the request for {what} (the repository may have been renamed or moved). Use its current name.")
    if st == 401:
        raise InstallError("GitHub did not accept the token in GITHUB_TOKEN.")
    if st == 429 or (st == 403 and (resp.headers.get("x-ratelimit-remaining") == "0" or b"rate limit" in low)):
        raise InstallError("GitHub's rate limit was reached; try again later." + hint)
    if st == 403:
        raise InstallError(f"GitHub refused access to {what} (HTTP 403)." + hint)
    if st == 404:
        raise InstallError(f"Not found on GitHub: {what}. Check the owner, repository, branch/tag/commit and path." + hint)
    if st >= 500:
        raise InstallError(f"GitHub had a problem (HTTP {st}); try again later.")
    raise InstallError(f"GitHub answered HTTP {st} for {what}.")


def fetch_archive(owner, repo, ref=None):
    """-> (zip bytes, resolved ref, commit sha or 'unknown'). The one place that talks to the network (tests replace it)."""
    o, r = quote(owner, safe=""), quote(repo, safe="")
    if not ref:
        resp = _gh_get(f"https://api.github.com/repos/{o}/{r}", "application/vnd.github+json", 1_000_000)
        _raise_for(resp, f"the repository {owner}/{repo}")
        try:
            ref = _check_ref(str(json.loads(resp.body.decode("utf-8"))["default_branch"]))
        except (ValueError, KeyError, TypeError):
            raise InstallError("GitHub's answer about the repository was not understood.")
    resp = _gh_get(f"https://codeload.github.com/{o}/{r}/zip/{quote(ref, safe='/')}", "application/zip", MAX_DOWNLOAD, timeout=90)
    _raise_for(resp, f"{owner}/{repo} at '{ref}'")
    if resp.truncated:
        raise InstallError(f"The archive is larger than {MAX_DOWNLOAD // 1048576} MB; refused. Clone the repository and install from the folder.")
    commit = "unknown"
    if _SHA.match(ref):
        commit = ref.lower()
    else:
        try:
            r2 = _gh_get(f"https://api.github.com/repos/{o}/{r}/commits/{quote(ref, safe='/')}", "application/vnd.github.sha", 200)
            body = r2.body.decode("ascii", "ignore").strip()
            if r2.status == 200 and _SHA.match(body):
                commit = body.lower()
        except InstallError:
            pass
    return resp.body, ref, commit


# -- safe unpacking ------------------------------------------------------------------------------------------------------
def _refuse(info_name, why, kind="Archive"):
    raise InstallError(f"{kind} refused: '{_safe(info_name)[:100]}' {why}.")


def _check_component(raw, comp, kind):
    if comp in ("", ".", ".."):
        _refuse(raw, "has an empty, '.' or '..' path part", kind)
    if comp[-1] in ". ":
        _refuse(raw, "has a name that ends with a dot or space", kind)
    if comp.split(".")[0].strip().casefold() in skills._WIN_DEVICES:
        _refuse(raw, "uses a Windows device name (CON, NUL, COM1, ...)", kind)


def check_name(raw, kind="Archive"):
    """Refuse an entry name that is unsafe to create on Windows or anywhere else. Returns the name without a trailing slash."""
    if not raw:
        _refuse("(empty name)", "has no name", kind)
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co") for c in raw):
        _refuse(raw, "contains a NUL, control or invisible character", kind)
    if "\\" in raw:
        _refuse(raw, "uses a backslash as a path separator", kind)
    if raw.startswith("/"):
        _refuse(raw, "is an absolute path", kind)
    if re.match(r"^[A-Za-z]:", raw):
        _refuse(raw, "starts with a drive letter", kind)
    if ":" in raw:
        _refuse(raw, "contains ':' (an NTFS stream)", kind)
    if len(raw) > MAX_PATH:
        _refuse(raw, f"has a path longer than {MAX_PATH} characters", kind)
    name = raw[:-1] if raw.endswith("/") else raw
    for comp in name.split("/"):
        _check_component(raw, comp, kind)
    return name


class Tree:
    """The regular files of a source, by path relative to the repository (or local folder) root."""
    files = None
    links = frozenset()                   # symlinks (and junctions): never read, followed or copied
    skipped_dirs = ()

    def names(self):
        return sorted(self.files)

    def size(self, rel):
        raise NotImplementedError

    def peek(self, rel, limit):
        raise NotImplementedError

    def copy(self, rel, dest):
        raise NotImplementedError


def _copy_stream(src, dest, declared, rel):
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with open(dest, "xb") as out:
        while True:
            chunk = src.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > declared or total > MAX_FILE_BYTES:
                raise InstallError(f"Archive refused: '{_safe(rel)[:100]}' holds more data than its table says.")
            out.write(chunk)
    if total != declared:
        raise InstallError(f"Archive refused: '{_safe(rel)[:100]}' holds less data than its table says.")


class ZipTree(Tree):
    def __init__(self, zf, files, comment="", links=()):
        self.zf, self.files, self.comment = zf, files, comment          # files: rel -> ZipInfo
        self.links = frozenset(links)

    def size(self, rel):
        return self.files[rel].file_size

    def peek(self, rel, limit):
        with self.zf.open(self.files[rel]) as f:
            return f.read(limit + 1)

    def copy(self, rel, dest):
        info = self.files[rel]
        try:
            with self.zf.open(info) as f:
                _copy_stream(f, dest, info.file_size, rel)
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError):
            raise InstallError(f"Archive refused: '{_safe(rel)[:100]}' is damaged or does not match the archive's own file table.")


class LocalTree(Tree):
    def __init__(self, root):
        self.root, self.files, self.links, self.skipped_dirs = Path(root), {}, set(), []
        count = 0
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            rel_dir = Path(dirpath).relative_to(self.root).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir
            keep = []
            for d in sorted(dirnames):
                rel = f"{rel_dir}/{d}" if rel_dir else d
                if skills._is_link(Path(dirpath) / d):
                    self.links.add(rel)
                elif d in skills._SKIP_DIRS:
                    self.skipped_dirs.append(rel)
                else:
                    keep.append(d)
            dirnames[:] = keep
            for f in sorted(filenames):
                count += 1
                if count > MAX_ENTRIES:
                    raise InstallError("That folder has more than 20,000 files; point at the skill folder itself.")
                rel = f"{rel_dir}/{f}" if rel_dir else f
                if skills._is_link(Path(dirpath) / f):
                    self.links.add(rel)
                else:
                    self.files[rel] = Path(dirpath) / f
        seen = {}
        for rel in self.files:
            check_name(rel, "Folder")
            if rel.casefold() in seen:
                _refuse(rel, "differs from another file only by letter case", "Folder")
            seen[rel.casefold()] = rel

    def size(self, rel):
        return self.files[rel].stat().st_size

    def peek(self, rel, limit):
        with open(self.files[rel], "rb") as f:
            return f.read(limit + 1)

    def copy(self, rel, dest):
        with open(self.files[rel], "rb") as f:
            _copy_stream(f, dest, self.size(rel), rel)


def open_zip(data):
    """Check the whole archive from its central directory; nothing is extracted. Returns a ZipTree."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError, EOFError):
        raise InstallError("That download is not a zip archive (GitHub may have sent an error page).")
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise InstallError(f"Archive refused: it has more than {MAX_ENTRIES} entries.")
    if sum(i.file_size for i in infos) > MAX_ARCHIVE_BYTES:
        raise InstallError(f"Archive refused: it declares more than {MAX_ARCHIVE_BYTES // 1048576} MB of content.")
    seen, entries = {}, []
    for i in infos:
        raw = i.orig_filename               # before zipfile cuts at NUL or turns backslashes into '/'
        is_dir = raw.endswith("/")
        name = check_name(raw)
        mode = (i.external_attr >> 16) & 0xFFFF
        fmt = stat.S_IFMT(mode)
        is_link = fmt == stat.S_IFLNK and not is_dir       # refused later, and only if it is in the folder being installed
        if fmt and not is_link and fmt != (stat.S_IFDIR if is_dir else stat.S_IFREG):
            _refuse(raw, "is a symlink or another kind of file that is not a plain file or folder")
        if i.flag_bits & 0x1:
            _refuse(raw, "is encrypted")
        if not is_dir and i.file_size > RATIO_FLOOR and i.file_size > MAX_RATIO * max(i.compress_size, 1):
            _refuse(raw, f"compresses more than {MAX_RATIO}:1 (a zip bomb?)")
        key = name.casefold()
        if key in seen:
            _refuse(raw, f"has the same name as '{_safe(seen[key])[:60]}' apart from letter case")
        seen[key] = name
        entries.append((name, is_dir, is_link, i))
    firsts = {n.split("/")[0] for n, _d, _l, _i in entries}
    strip = len(firsts) == 1 and all(("/" in n or d) for n, d, _l, _i in entries)  # GitHub's single 'repo-ref/' folder
    files, links = {}, []
    for name, is_dir, is_link, info in entries:
        if is_dir:
            continue
        rel = name.split("/", 1)[1] if strip else name
        if not rel:
            continue
        if is_link:
            links.append(rel)
        else:
            files[rel] = info
    if not files:
        raise InstallError("The archive has no files in it.")
    return ZipTree(zf, files, zf.comment.decode("ascii", "ignore").strip(), links)


# -- finding skills ------------------------------------------------------------------------------------------------------
def _link_in_the_way(tree, folder):
    """A link that is `folder`, is above it or is inside it (compared ignoring letter case), or None."""
    want = folder.casefold()
    for link in sorted(tree.links):
        cf = link.casefold()
        if not want or cf == want or cf.startswith(want + "/") or want.startswith(cf + "/"):
            return link
    return None


def _refuse_links(tree, folder):
    bad = _link_in_the_way(tree, folder)
    if bad:
        raise InstallError(f"The skill folder is, or contains, a symlink or junction ('{_safe(bad)[:80]}'); refused. "
                           f"Point at the folder that holds the real files.")


def _md_of(names_cf, folder):
    key = (folder + "/SKILL.md" if folder else "SKILL.md").casefold()
    return names_cf.get(key)


def find_skills(tree, path, root_name, search=True):
    """[(folder rel path, default name)]. With a path that folder (or the folder of a SKILL.md it names) must hold a SKILL.md;
    without one, folders with a SKILL.md up to SEARCH_DEPTH levels deep (the root alone if it has one)."""
    names = tree.names()
    cf = {n.casefold(): n for n in names}
    if path:
        folder = path.strip("/")
        if folder.rsplit("/", 1)[-1].casefold() == "skill.md" and folder.casefold() in cf:
            folder = folder.rsplit("/", 1)[0] if "/" in folder else ""
        md = _md_of(cf, folder)
        if md is None:
            _refuse_links(tree, folder)          # say why, when the path or its SKILL.md is a link
            raise InstallError(f"'{_safe(path)[:100]}' has no SKILL.md in it.")
        folder = md.rsplit("/", 1)[0] if "/" in md else ""
        return [(folder, folder.rsplit("/", 1)[-1] if folder else root_name)]
    if _md_of(cf, "") is not None:
        return [("", root_name)]
    if not search:
        raise InstallError("The skill's folder no longer has a SKILL.md in the repository.")
    out = []
    for n in names:
        if n.rsplit("/", 1)[-1].casefold() == "skill.md" and "/" in n:
            folder = n.rsplit("/", 1)[0]
            if len(folder.split("/")) <= SEARCH_DEPTH:
                out.append((folder, folder.rsplit("/", 1)[-1]))
    if not out:
        raise InstallError("No SKILL.md found (looked up to 4 folders deep). Nothing to install.")
    return sorted(out, key=lambda t: t[0].casefold())


def _describe(tree, folder):
    """(name, description) for the pick list; never raises."""
    try:
        rel = next(n for n in tree.names() if n.casefold() == ((folder + "/" if folder else "") + "skill.md"))
        text = tree.peek(rel, skills.MAX_SKILL_BYTES).decode("utf-8", "replace")
        meta, body = frontmatter.parse(text)
        desc = " ".join(str(meta.get("description", "")).split())
        if not desc:
            desc = next((l.strip().lstrip("#").strip() for l in body.splitlines() if l.strip()), "")
        return str(meta.get("name") or "").strip(), desc[:120]
    except (OSError, StopIteration, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        return "", "(could not read)"


# -- staging -------------------------------------------------------------------------------------------------------------
def _rmtree(path):
    def fix(func, p, *_):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=fix)
    else:
        shutil.rmtree(path, onerror=fix)


class Staging:
    """A '.staging-<random>' folder inside the destination's parent (same filesystem, never the project root). Removed on exit,
    including errors and Ctrl+C, together with any parent folders it had to create."""

    def __init__(self, parent):
        self.parent, self.path, self.made = Path(parent), None, []

    def __enter__(self):
        p = self.parent
        while not p.exists():
            self.made.append(p)
            p = p.parent
        self.parent.mkdir(parents=True, exist_ok=True)
        self.path = Path(tempfile.mkdtemp(prefix=".staging-", dir=self.parent))
        return self

    def __exit__(self, *_exc):
        if self.path is not None:
            _rmtree(self.path)
        for d in self.made:                        # deepest first; stops at the first folder that is not empty
            try:
                d.rmdir()
            except OSError:
                break
        return False


def _trash(path):
    try:
        from send2trash import send2trash
    except ImportError:
        raise InstallError("This needs the 'send2trash' package (python -m pip install send2trash). Nothing was changed.")
    try:
        send2trash(str(path))
    except Exception as e:
        raise InstallError(f"Could not move {path} to the {BIN} ({type(e).__name__}: {e}). Nothing was changed.")


def extract_skill(tree, folder, dest):
    """Copy one skill folder out of `tree` into the new folder `dest`. Returns the number of files not copied (.git, node_modules...)."""
    prefix = folder + "/" if folder else ""
    _refuse_links(tree, folder)
    picks, skipped = [], 0
    for rel in tree.names():
        if prefix and not rel.startswith(prefix):
            continue
        sub = rel[len(prefix):]
        parts = sub.split("/")
        if any(p in skills._SKIP_DIRS for p in parts[:-1]):
            skipped += 1
            continue
        if sub == skills.MARKER:
            raise InstallError(f"The skill folder contains '{skills.MARKER}', which pycode reserves for its own install record; refused.")
        picks.append((rel, sub, parts))
    limit = min(MAX_SKILL_FILES, skills.MAX_FILES + 1)       # beyond that the skill digest (and so trust) would not cover every file
    if len(picks) > limit:
        raise InstallError(f"The skill folder has {len(picks)} files; pycode only installs skills of up to {limit - 1} files besides "
                           f"SKILL.md (its change detection looks at no more). Point at a smaller folder.")
    depth = min(MAX_FOLDER_DEPTH, skills.MAX_DEPTH)
    total = 0
    for rel, sub, parts in picks:
        if len(parts) - 1 > depth:
            raise InstallError(f"'{_safe(sub)[:100]}' is nested more than {depth} folders deep; refused.")
        size = tree.size(rel)
        if size > MAX_FILE_BYTES:
            raise InstallError(f"'{_safe(sub)[:100]}' is larger than {MAX_FILE_BYTES // 1048576} MB; refused.")
        total += size
        if len(str(Path(dest) / sub)) >= WIN_PATH_LIMIT:
            raise InstallError(f"'{_safe(sub)[:60]}...' would make a path longer than Windows allows (260 characters). "
                               f"Install with a shorter --name or from a shorter path.")
    if total > MAX_SKILL_TOTAL:
        raise InstallError(f"The skill folder holds more than {MAX_SKILL_TOTAL // 1048576} MB; refused.")
    Path(dest).mkdir(parents=True)
    for rel, sub, _parts in picks:
        target = Path(dest) / sub
        if not skills._inside(target, dest):
            raise InstallError("A file would land outside the skill folder; refused.")
        tree.copy(rel, target)
    return skipped


# -- opening a source ----------------------------------------------------------------------------------------------------
Opened = namedtuple("Opened", "tree ref commit label root_name search")


def open_source(src, base):
    """Fetch (GitHub) or scan (local folder). Returns Opened."""
    if src.kind == "local":
        p = src.local
        if p.is_file() and p.name.casefold() == "skill.md":
            p = p.parent
        if not p.exists():
            raise InstallError(f"Not found: {p}")
        if not p.is_dir():
            raise InstallError(f"Not a folder: {p}")
        if skills._is_link(p):
            raise InstallError("That folder is a symlink or junction; give the real folder.")
        p = p.resolve()
        return Opened(LocalTree(p), "", "", f"local folder {p}", p.name, True)
    data, ref, commit = fetch_archive(src.owner, src.repo, src.ref)
    tree = open_zip(data)
    if commit == "unknown" and _SHA.match(tree.comment or ""):
        commit = tree.comment.lower()                 # codeload puts the commit in the zip comment
    return Opened(tree, ref, commit, f"{src.owner}/{src.repo}", src.repo, True)


# -- asking --------------------------------------------------------------------------------------------------------------
def _can_ask(agent):
    top = getattr(agent, "parent", None) or agent
    return getattr(top, "can_ask", True)


def _ask(agent, prompt):
    """The typed answer (lower case), or '' when pycode can't ask (-p / no terminal) or input ended. Ctrl+C propagates."""
    if not _can_ask(agent):
        _p("pycode can't ask here (no terminal), so the answer is no.", "dim")
        return ""
    try:
        return str(ui.console.input(prompt)).strip().lower()
    except EOFError:
        return ""


def _confirm(agent, prompt):
    return _ask(agent, prompt) in ("y", "yes")


# -- the review screen ---------------------------------------------------------------------------------------------------
Staged = namedtuple("Staged", "name skill files truncated digest folder final scope label ref commit source skipped replaces")


def _code_files(files):
    return [f.rel for f in files if os.path.splitext(f.rel)[1].casefold() in CODE_EXT]


def _check_frontmatter(path):
    raw = Path(path).read_bytes()
    if b"\x00" in raw[:4096]:
        raise InstallError("SKILL.md looks like a binary file, not text; refused.")
    text = raw.decode("utf-8", "replace").lstrip("\ufeff").replace("\r\n", "\n")
    lines = text.split("\n")
    if lines and lines[0].rstrip() == "---" and not any(l.rstrip() in ("---", "...") for l in lines[1:]):
        raise InstallError("SKILL.md starts a frontmatter block (---) that is never closed; refused.")


def load_staged(folder, scope, root):
    md = skills._skill_md(folder)
    if md is None:
        raise InstallError("The folder has no SKILL.md.")
    _check_frontmatter(md)
    try:
        s = skills._load(Path(folder), md, scope, "pycode", Path(root))
    except (OSError, ValueError) as e:
        raise InstallError(f"SKILL.md can't be used: {e}.")
    if not skills.valid_skill_name(s.name):
        raise InstallError(f"The skill's name {_safe(s.name)[:60]!r} is not allowed (reserved, a Windows device name, or odd characters).")
    return s


def show_review(st):
    s, files = st.skill, st.files
    _p(f"Review: skill '{st.name}'", "bold")
    _p(f"  Source:       {st.label}" + (f"  (ref {st.ref}, commit {st.commit[:12] if st.commit != 'unknown' else 'unknown'})" if st.ref or st.commit else ""))
    _p(f"  Installs to:  {st.scope} scope: {st.final}" + ("  (replaces the folder that is there now; the old one goes to the " + BIN + ")" if st.replaces else ""))
    _p(f"  Description:  {s.description or '(none)'}")
    if s.name.casefold() != st.name.casefold():
        _p(f"  Note: SKILL.md says name: {s.name}, so it is called /{s.name} whatever the folder is called.", "yellow")
    pf = skills.pointed_files(s, files)
    if s.allowed_rules or s.mode or pf:
        _p("  GRANTS (what this skill could do without asking you):", "bold yellow")
        if s.allowed_rules:
            _p("    allowed-tools: " + ", ".join(s.allowed_rules) + "   (run without asking while the skill is loaded)", "bold yellow")
        if s.mode:
            _p(f"    mode: {s.mode}" + ("   (plan = read-only)" if s.mode == "plan" else "   (the turn runs in this mode)"), "bold yellow")
        if pf:
            _p(f"    points the model at {len(pf)} file(s) in its folder (scripts or templates it may read or run with bash, which still asks you)",
               "yellow")
    else:
        _p("  Grants:       none (no allowed-tools, no mode, nothing in its folder that the text points at)")
    skill_size = Path(s.path).stat().st_size
    _p(f"  Size:         {len(files) + 1} file(s), {skills._size(skill_size + sum(f.size for f in files))}")
    _p("  Files:")
    _p(f"    SKILL.md  ({skills._size(skill_size)})")
    for f in files[:LIST_CAP]:
        _p(f"    {f.rel}  ({skills._size(f.size)})")
    if len(files) > LIST_CAP:
        _p(f"    ... and {len(files) - LIST_CAP} more")
    code = _code_files(files)
    if code:
        _p(f"  Code or executables: {', '.join(code[:20])}" + (f" (+{len(code) - 20} more)" if len(code) > 20 else ""), "yellow")
    else:
        _p("  Code or executables: none found")
    _p("  SKILL.md refers to files in its folder: " + (f"yes ({', '.join(f.rel for f in pf[:10])})" if pf else "no"))
    if st.skipped:
        _p(f"  Not copied: {st.skipped} file(s)/folder(s) inside .git, node_modules or __pycache__ folders.", "dim")
    text = textio.read_loose(s.path).split("\n")
    _p(f"  --- first {PREVIEW_LINES} lines of SKILL.md ---")
    for line in text[:PREVIEW_LINES]:
        _p("  | " + (line if len(line) <= 200 else line[:197] + "..."))
    if len(text) > PREVIEW_LINES:
        _p(f"  | ... ({len(text) - PREVIEW_LINES} more lines)", "dim")
    _p("  Nothing is run by installing: the files are only copied. Scripts in the folder run only if the model uses the bash tool,", "bold")
    _p("  and that asks you first.", "bold")


# -- install -------------------------------------------------------------------------------------------------------------
def _scope_dirs(root, project):
    root = Path(root)
    if project:
        return root / ".pycode" / "skills", "project"
    return Path(config.CONFIG_DIR) / "skills", "user"


def _check_folder_name(name):
    if not skills.valid_skill_name(name) or any(ch in name for ch in '<>:"/\\|?*') or name != name.strip() or name.endswith("."):
        raise InstallError(f"'{_safe(name)[:60]}' is not a usable skill name (no / \\ : * ? \" < > |, no Windows device names).")
    return name


def _check_dest(final, scope_dir, root, project, force):
    if not skills._inside(final, scope_dir) or (project and not skills._inside(final, root)):
        raise InstallError(f"{final} would be outside the skills folder; refused.")
    if os.path.lexists(final):
        if skills._is_link(final) or not Path(final).is_dir():
            raise InstallError(f"{final} exists and is a link or a file; remove it yourself first.")
        if not force:
            raise InstallError(f"'{final.name}' is already installed at {final}. Use --force to replace it (the old folder goes to the "
                               f"{BIN} after you confirm) or --name to pick another name.")
        return True
    return False


def _marker(folder, rec):
    (Path(folder) / skills.MARKER).write_text(json.dumps(rec, indent=2), encoding="utf-8")


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _swap(final, staged, st):
    """Put the staged folder at `final`. An existing folder is first moved aside inside the staging folder, then to the Trash; any
    failure puts everything back."""
    final, staged = Path(final), Path(staged)
    aside = None
    if os.path.lexists(final):
        aside = st.path / "old" / final.name
        aside.parent.mkdir(parents=True, exist_ok=True)
        os.replace(final, aside)
    try:
        os.replace(staged, final)
    except OSError:
        if aside is not None:
            os.replace(aside, final)
        raise
    if aside is not None:
        try:
            _trash(aside)
        except InstallError:
            os.replace(final, staged)
            os.replace(aside, final)
            raise


def _stage(opened, folder, name, st, scope, root, final, replaces, source_str):
    dest = st.path / "new" / name
    skipped = extract_skill(opened.tree, folder, dest)
    if isinstance(opened.tree, LocalTree):
        pre = folder + "/" if folder else ""
        skipped += sum(1 for d in opened.tree.skipped_dirs if d.startswith(pre))
    s = load_staged(dest, scope, root)
    files, truncated = skills.supporting_files(s)
    dig = skills.digest(s, files, truncated)
    return Staged(name, s, files, truncated, dig, dest, Path(final), scope, opened.label, opened.ref, opened.commit, source_str, skipped, replaces)


def _record_trust(agent, st, final, dig, grants_present):
    if grants_present:
        try:
            settings.trust_file(agent.ws.root, "skills", final, dig)
            return True
        except OSError:
            return False
    return False


def _parse_args(args):
    opts, pos, i = {"project": False, "force": False, "name": None, "ref": None}, [], 0
    while i < len(args):
        a = args[i]
        if a.startswith("--"):
            k, eq, v = a[2:].partition("=")
            if k in ("project", "force"):
                if eq:
                    raise InstallError(f"--{k} takes no value.")
                opts[k] = True
            elif k in ("name", "ref"):
                if not eq:
                    i += 1
                    if i >= len(args):
                        raise InstallError(f"--{k} needs a value.")
                    v = args[i]
                opts[k] = v
            else:
                raise InstallError(f"Unknown option --{_safe(k)[:30]}.\n" + USAGE)
        else:
            pos.append(a)
        i += 1
    return opts, pos


def _select(agent, found, opened):
    if len(found) == 1:
        return found
    _p(f"Found {len(found)} skills in {opened.label}:", "bold")
    for n, (folder, default) in enumerate(found, 1):
        nm, desc = _describe(opened.tree, folder)
        _p(f"  {n}. {nm or default}  [{folder or '.'}]  {desc}")
    ans = _ask(agent, "Install which? Type a number, several numbers (1 3), or 'all'; anything else cancels: ")
    if ans == "all":
        return found
    picks = []
    for tok in [t for t in re.split(r"[,\s]+", ans) if t]:
        if not tok.isdigit() or not 1 <= int(tok) <= len(found):
            raise Cancelled("Cancelled. Nothing was installed.")
        if int(tok) - 1 not in picks:
            picks.append(int(tok) - 1)
    if not picks:
        raise Cancelled("Cancelled. Nothing was installed.")
    return [found[i] for i in picks]


def do_install(agent, args):
    opts, pos = _parse_args(args)
    if len(pos) != 1:
        raise InstallError("Give exactly one source (put paths with spaces in quotes).\n" + USAGE)
    root = Path(agent.ws.root)
    src = parse_source(pos[0], opts["ref"], base=root)
    scope_dir, scope = _scope_dirs(root, opts["project"])
    if opts["name"] is not None:
        _check_folder_name(opts["name"])
    opened = open_source(src, root)
    found = find_skills(opened.tree, src.path if src.kind == "github" else "", opened.root_name, opened.search)
    chosen = _select(agent, found, opened)
    if opts["name"] and len(chosen) != 1:
        raise InstallError("--name works with one skill at a time.")
    names = [(folder, _check_folder_name(opts["name"] or default)) for folder, default in chosen]
    if len({n.casefold() for _f, n in names}) != len(names):
        raise InstallError("Two of the chosen skills have the same name; install them one at a time with --name.")
    finals = {}
    for folder, name in names:
        final = scope_dir / name
        finals[name] = (final, _check_dest(final, scope_dir, root, opts["project"], opts["force"]))
    done, skipped_names = [], []
    with Staging(scope_dir) as st:
        for folder, name in names:
            final, replaces = finals[name]
            if os.path.lexists(final) != replaces:
                raise InstallError(f"'{name}' changed on disk while installing; run the command again.")
            sstr = canonical(src, folder) if src.kind == "github" else str(opened.tree.root / folder if folder else opened.tree.root)
            staged = _stage(opened, folder, name, st, scope, root, final, replaces, sstr)
            show_review(staged)
            if not _confirm(agent, "Install this skill? \\[y/N] "):
                _p(f"Not installed: {name}.", "dim")
                skipped_names.append(name)
                _rmtree(staged.folder.parent)
                continue
            rec = {"source": staged.source, "repo": f"{src.owner}/{src.repo}" if src.kind == "github" else "", "ref": opened.ref,
                   "commit": opened.commit or "", "installed_at": _now(), "digest": staged.digest}
            _marker(staged.folder, rec)
            _swap(final, staged.folder, st)
            trusted = _record_trust(agent, staged, final, staged.digest, bool(skills.grants(staged.skill, staged.files)))
            _p(f"Installed '{name}' at {final}. Nothing was run." + (" You reviewed its grants, so it loads without asking again in this project "
                                                                    "until a file in it changes." if trusted else ""), "green")
            done.append(name)
    if done:
        _p("Use /skills to see it, /<name> to run it. /skill update <name> checks for a newer version (it never updates by itself).", "dim")
    elif not skipped_names:
        _p("Nothing was installed.", "dim")


# -- update ----------------------------------------------------------------------------------------------------------------
def _managed(skill, root):
    for d, scope in (_scope_dirs(root, False), _scope_dirs(root, True)):
        try:
            if Path(skill.folder).resolve().parent == d.resolve() and not skills._is_link(skill.folder):
                return d
        except OSError:
            pass
    return None


def _find_installed(root, name, verb):
    found, _sh, _w = skills.discover_all(root, mark=False)
    s = found.get(str(name).lstrip("/").casefold())
    if s is None:
        raise InstallError(f"No skill called '{_safe(name)[:60]}'. /skills lists them.")
    if s.scope == "bundled":
        raise InstallError(f"'{s.name}' is bundled with pycode, so it can't be {verb}d. (A skill with the same name in your own skills folder would replace it.)")
    if s.origin == "claude":
        where = "~/.claude/skills" if s.scope == "user" else "<project>/.claude/skills"
        raise InstallError(f"'{s.name}' lives in a .claude folder ({where}), which belongs to Claude Code; pycode never changes it. Do that yourself.")
    d = _managed(s, root)
    if d is None:
        raise InstallError(f"'{s.name}' is not inside ~/.pycode/skills or <project>/.pycode/skills; pycode will not touch it.")
    return s, d


def _file_map(skill, files):
    out = {"SKILL.md": (Path(skill.path).stat().st_size, hashlib.sha256(Path(skill.path).read_bytes()).hexdigest())}
    for f in files:
        out[f.rel] = (f.size, hashlib.sha256(Path(f.path).read_bytes()).hexdigest())
    return out


def _sig(skill, files):
    return (frozenset(skill.allowed_rules), skill.mode or None, frozenset(f.rel for f in skills.pointed_files(skill, files)))


def _grew(old, new):
    return bool(new[0] - old[0]) or (new[1] is not None and new[1] != old[1]) or bool(new[2] - old[2])


def show_changes(old_s, old_files, new_s, new_files):
    """Print the change summary; returns True when the grants grew."""
    om, nm = _file_map(old_s, old_files), _file_map(new_s, new_files)
    added, removed = sorted(set(nm) - set(om)), sorted(set(om) - set(nm))
    changed = sorted(k for k in set(om) & set(nm) if om[k] != nm[k])
    _p(f"Changes to '{old_s.name}':", "bold")
    for k in added:
        _p(f"  + added    {k}  ({skills._size(nm[k][0])})", "green")
    for k in removed:
        _p(f"  - removed  {k}  ({skills._size(om[k][0])})", "red")
    for k in changed:
        _p(f"  ~ changed  {k}  ({skills._size(om[k][0])} -> {skills._size(nm[k][0])})", "yellow")
    if not (added or removed or changed):
        _p("  (only the version changed; the files are identical)")
    old_sig, new_sig = _sig(old_s, old_files), _sig(new_s, new_files)
    grew = _grew(old_sig, new_sig)
    if old_sig != new_sig:
        _p("  GRANTS CHANGED:", "bold yellow")
        _p(f"    allowed-tools: {', '.join(old_s.allowed_rules) or '(none)'}  ->  {', '.join(new_s.allowed_rules) or '(none)'}", "bold yellow")
        _p(f"    mode: {old_s.mode or '(none)'}  ->  {new_s.mode or '(none)'}", "bold yellow")
        _p(f"    files the text points at: {len(old_sig[2])}  ->  {len(new_sig[2])}", "bold yellow")
    else:
        _p("  Grants: unchanged" + (f" (allowed-tools: {', '.join(new_s.allowed_rules)}; mode: {new_s.mode or 'none'})" if (new_s.allowed_rules or new_s.mode) else " (none)"))
    code = [k for k in added + changed if os.path.splitext(k)[1].casefold() in CODE_EXT]
    if code:
        _p(f"  Code or executables added or changed: {', '.join(code[:20])}", "yellow")
    diff = list(difflib.unified_diff(textio.read_loose(old_s.path).split("\n"), textio.read_loose(new_s.path).split("\n"),
                                     "SKILL.md (installed)", "SKILL.md (update)", lineterm="", n=2))
    if diff:
        _p("  --- SKILL.md diff ---")
        for line in diff[:80]:
            _p("  " + (line if len(line) <= 200 else line[:197] + "..."))
        if len(diff) > 80:
            _p(f"  ... ({len(diff) - 80} more diff lines)", "dim")
    return grew


def do_update(agent, args):
    if len(args) != 1:
        raise InstallError("Usage: /skill update <name>")
    root = Path(agent.ws.root)
    s, parent = _find_installed(root, args[0], "update")
    rec = skills.read_install_record(s.folder)
    if not rec or not rec.get("source"):
        raise InstallError(f"'{s.name}' was not installed with /skill install (no install record), so there is nothing to update from.")
    src = parse_source(str(rec["source"]), str(rec.get("ref") or "") or None, base=root) if rec.get("repo") else \
        Source("local", "", "", "", None, Path(str(rec["source"])))
    opened = open_source(src, root)
    folder = find_skills(opened.tree, src.path if src.kind == "github" else "", opened.root_name, search=False)[0][0]
    scope = s.scope
    final = Path(s.folder)
    old_files, old_trunc = skills.supporting_files(s)
    old_dig = skills.digest(s, old_files, old_trunc)
    with Staging(parent) as st:
        staged = _stage(opened, folder, final.name, st, scope, root, final, True, str(rec["source"]))
        if staged.digest == old_dig:
            _p(f"'{s.name}' is already up to date ({src.owner + '/' + src.repo + ' at ' + opened.ref if src.kind == 'github' else 'local folder'}).")
            return
        if str(rec.get("digest") or "") != old_dig:
            _p("Note: the installed folder was edited after it was installed; the update replaces those edits (the old folder goes to the " + BIN + ").", "yellow")
        _p(f"Update available for '{s.name}' from {opened.label}" + (f" (ref {opened.ref}, commit {opened.commit[:12]})" if opened.ref else "") + ".")
        grew = show_changes(s, old_files, staged.skill, staged.files)
        if not _confirm(agent, "Apply this update? \\[y/N] "):
            _p("Not updated; the installed skill is unchanged.", "dim")
            return
        was_trusted = skills.is_trusted(root, s, old_dig)
        new_rec = {"source": str(rec["source"]), "repo": str(rec.get("repo") or ""), "ref": opened.ref, "commit": opened.commit or "",
                   "installed_at": _now(), "digest": staged.digest}
        _marker(staged.folder, new_rec)
        _swap(final, staged.folder, st)
        retrust = was_trusted and not grew and bool(skills.grants(staged.skill, staged.files))
        if retrust:
            _record_trust(agent, staged, final, staged.digest, True)
        _p(f"Updated '{s.name}'. Nothing was run." + ("" if retrust or not skills.grants(staged.skill, staged.files)
                                                      else " It asks before its next load, because it has grants you have not approved in this form."), "green")


# -- remove ----------------------------------------------------------------------------------------------------------------
def do_remove(agent, args):
    if len(args) != 1:
        raise InstallError("Usage: /skill remove <name>")
    root, want = Path(agent.ws.root), args[0].lstrip("/")
    for d, scope in (_scope_dirs(root, True), _scope_dirs(root, False)):          # the project one wins, as it does when loading
        try:
            entries = [e for e in os.scandir(d) if e.name.casefold() == want.casefold() and not e.name.startswith(".staging-")]
        except OSError:
            continue
        for e in entries:
            if e.is_symlink() or skills._is_link(e.path) or not e.is_dir(follow_symlinks=False):
                raise InstallError(f"{e.path} is a link or a file; remove it yourself.")
            _p(f"Remove the {scope} skill '{e.name}'?", "bold")
            _p(f"  Folder: {e.path}  (it goes to the {BIN}, so you can get it back)")
            if not _confirm(agent, "Remove it? \\[y/N] "):
                raise Cancelled("Not removed.")
            _trash(e.path)
            _p(f"Removed '{e.name}' (moved to the {BIN}).", "green")
            return
    found, _sh, _w = skills.discover_all(root, mark=False)
    s = found.get(want.casefold())
    if s is not None and s.scope == "bundled":
        raise InstallError(f"'{s.name}' is bundled with pycode and can't be removed. A skill of your own with the same name replaces it.")
    if s is not None and s.origin == "claude":
        raise InstallError(f"'{s.name}' lives in a .claude folder (~/.claude/skills or <project>/.claude/skills), which belongs to Claude Code; "
                           f"pycode never changes it. Delete it yourself.")
    raise InstallError(f"No skill called '{_safe(want)[:60]}' in ~/.pycode/skills or <project>/.pycode/skills. /skills lists them.")


# -- entry point -----------------------------------------------------------------------------------------------------------
def command(agent, rest):
    """/skill ... typed by the user. Never raises."""
    try:
        args = commands.split_args(rest)
        sub = args[0].casefold() if args else ""
        if sub == "install":
            do_install(agent, args[1:])
        elif sub == "update":
            do_update(agent, args[1:])
        elif sub in ("remove", "uninstall"):
            do_remove(agent, args[1:])
        else:
            _p(USAGE)
    except Cancelled as e:
        _p(str(e), "dim")
    except InstallError as e:
        _err(str(e))
    except KeyboardInterrupt:
        _p("Cancelled. Nothing was installed or changed.", "dim")
    except OSError as e:
        if getattr(e, "winerror", None) == 206 or "too long" in str(e).lower():
            _err("A path was too long for Windows. Install with a shorter --name, or from a shorter path.")
        else:
            _err(f"Could not write the files: {_scrub(e.strerror or e)}. Nothing was installed.")
    except Exception as e:                                   # last resort: never a traceback in the REPL
        _err(f"Unexpected problem ({type(e).__name__}: {_scrub(e)}). Nothing was installed.")
