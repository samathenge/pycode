"""The old binary Office formats (.xls, .doc, .ppt): what a file really is, and .doc/.ppt conversion with LibreOffice.

Files are untrusted. A file is checked by its content before any parser sees it, so RTF or HTML named .doc never
reaches LibreOffice (whose other import filters can follow links). Conversion works on a private copy, with a
throwaway profile that has macros disabled, and only with a LibreOffice that is already installed. Nothing is
downloaded or installed, and Microsoft Office is never used.
"""
import glob
import os
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

from . import keyguard
from .errors import ToolError

CONVERT_TIMEOUT = 60.0          # seconds for one LibreOffice run (a first start with a fresh profile is slow)
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
RAW_BIFF = (b"\x09\x00", b"\x09\x02", b"\x09\x04", b"\x09\x08")    # very old .xls with no OLE container

NEW_EXT = {"xls": "xlsx", "doc": "docx", "ppt": "pptx"}
_STREAMS = {"xls": ("Workbook", "Book"), "doc": ("WordDocument",), "ppt": ("PowerPoint Document",)}
_APP = {"xls": "Excel", "doc": "Word", "ppt": "PowerPoint"}
_FILTERS = {"doc": ("MS Word 97", "docx:MS Word 2007 XML"),
            "ppt": ("MS PowerPoint 97", "pptx:Impress MS PowerPoint 2007 XML")}

# Macros off, and no loading of linked content from untrusted places.
_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>
</oor:items>
"""


# -- what is this file really? --------------------------------------------------------------
def _ole_streams(data):
    """(names of the top-level entries of an OLE2 file, the first bytes of its WordDocument stream); None if damaged.
    Only the top level: a Word file with an embedded sheet has a nested 'Workbook' that must not count."""
    try:
        size = 1 << struct.unpack_from("<H", data, 30)[0]
        if size not in (512, 4096):
            return None
        per = size // 4

        def sector(n):
            chunk = data[(n + 1) * size:(n + 2) * size]
            if n >= 0xFFFFFFFA or not chunk:
                raise ValueError
            return chunk

        fat_count, first_dir = struct.unpack_from("<II", data, 44)
        difat_next = struct.unpack_from("<I", data, 68)[0]
        difat = list(struct.unpack_from("<109I", data, 76))
        limit = len(data) // size + 1
        for _ in range(limit):
            if len(difat) >= fat_count or difat_next >= 0xFFFFFFFA:
                break
            values = struct.unpack(f"<{per}I", sector(difat_next))
            difat.extend(values[:-1])
            difat_next = values[-1]
        fat = []
        for n in difat[:min(fat_count, limit)]:
            fat.extend(struct.unpack(f"<{per}I", sector(n)))
        def chain(n):
            seen = set()
            while n < 0xFFFFFFFA:
                if n in seen:
                    raise ValueError
                seen.add(n)
                yield n
                n = fat[n]

        directory = b"".join(sector(n) for n in chain(first_dir))
        entries = [directory[i:i + 128] for i in range(0, len(directory) - 127, 128)]
        out, todo, seen = {}, [struct.unpack_from("<I", entries[0], 76)[0]], set()
        while todo:
            i = todo.pop()
            if i >= len(entries) or i in seen:
                continue
            seen.add(i)
            e = entries[i]
            length = struct.unpack_from("<H", e, 64)[0]
            name = e[:max(0, min(length, 64) - 2)].decode("utf-16-le", "replace")
            out[name] = struct.unpack_from("<II", e, 116)
            todo.extend(struct.unpack_from("<II", e, 68))       # left and right siblings
        head = b""
        if "WordDocument" in out:
            start, stream_size = out["WordDocument"]
            if stream_size >= 4096:
                head = sector(start)[:12]
            else:      # small streams live in 64-byte pieces inside the root entry's own stream
                holders = list(chain(struct.unpack_from("<I", entries[0], 116)[0]))
                at = start * 64
                head = sector(holders[at // size])[at % size:][:12]
        return set(out), head
    except (struct.error, ValueError, IndexError):
        return None


def _other_content(data, path, kind):
    """A message for a file that is plainly not the old format its name says."""
    new = NEW_EXT[kind]
    wrong = f"{path.name} is not really an old .{kind} file: "
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
        except (zipfile.BadZipFile, OSError):
            names = []
        real = next((ext for top, ext in (("xl/", "xlsx"), ("word/", "docx"), ("ppt/", "pptx"))
                     if any(n.startswith(top) for n in names)), None)
        if real:
            return wrong + f"it is a .{real} file. Rename a copy to .{real} and read that."
        return wrong + "it is a zip archive."
    if data.startswith(b"%PDF"):
        return wrong + "it is a PDF. Rename a copy to .pdf and read that."
    head = data[:4096]
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        head = head.decode("utf-16", "replace").encode("utf-8", "replace")
    low = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if low.startswith(b"{\\rtf"):
        return wrong + f"it is RTF text. Open it and save it as .{new}, or rename a copy to .rtf to read the raw text."
    if low.startswith((b"<!doctype", b"<html", b"<table", b"<?xml", b"<meta", b"mime-version")):
        return wrong + "it is HTML or XML text. Rename a copy to .html to read it as text."
    if head and b"\0" not in head:
        as_what = ".csv or .txt" if kind == "xls" else ".txt"
        return wrong + f"it is plain text. Rename a copy to {as_what} and read that."
    return f"Could not read {path.name}; it is not a .{kind} file, or it is corrupt."


def check_content(path, kind):
    """Read `path` and raise ToolError unless it looks like a readable old-format file of this kind. Returns its bytes."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as e:
        raise ToolError(f"Could not read {path.name} ({type(e).__name__}).")
    if not data:
        raise ToolError(f"{path.name} is empty.")
    if not data.startswith(OLE_MAGIC):
        if kind == "xls" and data[:2] in RAW_BIFF:
            return data
        raise ToolError(_other_content(data, path, kind))
    locked = f"{path.name} is password-protected (encrypted); it can't be read."
    parsed = _ole_streams(data)
    if parsed is None:
        raise ToolError(f"Could not read {path.name}; it is corrupt or incomplete.")
    streams, word_head = parsed
    if "EncryptedPackage" in streams:
        raise ToolError(locked)
    if not any(s in streams for s in _STREAMS[kind]):
        for other, names in _STREAMS.items():
            if any(s in streams for s in names):
                raise ToolError(f"{path.name} is not really a .{kind} file: it is an old {_APP[other]} file. "
                                f"Rename a copy to .{other} and read that.")
        raise ToolError(f"{path.name} is not a {_APP[kind]} file (or it is corrupt).")
    if kind == "doc" and len(word_head) == 12 and word_head[11] & 0x01:      # fEncrypted in the file header's flags
        raise ToolError(locked)
    if kind == "ppt" and re.search(rb"\x00\x00\xf6\x0f.{4}\x14\x00\x00\x00\xdf\xc4\xd1\xf3", data, re.DOTALL):
        raise ToolError(locked)
    return data


# -- finding LibreOffice ----------------------------------------------------------------------
def _inside(path, base):
    """Is `path` in `base`? A drive root or the home folder contains ordinary installs, so only an exact match counts there."""
    path, base = Path(os.path.normcase(path)), Path(os.path.normcase(base))
    if path == base:
        return True
    broad = base == Path(base.anchor) or base == Path(os.path.normcase(os.path.expanduser("~")))
    return not broad and base in path.parents


def _standard_locations():
    if os.name == "nt":
        roots = [os.environ.get(v) for v in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")]
        local = os.environ.get("LOCALAPPDATA")
        roots.append(os.path.join(local, "Programs") if local else None)
        return [os.path.join(r, "LibreOffice", "program", exe) for r in roots if r for exe in ("soffice.com", "soffice.exe")]
    mac = "LibreOffice.app/Contents/MacOS/soffice"
    return ["/usr/bin/soffice", "/usr/local/bin/soffice", "/snap/bin/soffice", *sorted(glob.glob("/opt/libreoffice*/program/soffice")),
            os.path.join("/Applications", mac), os.path.join(os.path.expanduser("~"), "Applications", mac)]


def _runnable(path):
    return os.path.isfile(path) and (os.name == "nt" or os.access(path, os.X_OK))


def find_soffice(root=None):
    """Full path of an installed soffice, or None. PATH is searched by hand: shutil.which looks in the current folder
    first on Windows. Nothing in the project folder or current folder is ever returned."""
    unsafe = []
    for base in (root, os.getcwd()):
        if base:
            unsafe.append(os.path.realpath(base))
    names = ("soffice.com", "soffice.exe") if os.name == "nt" else ("soffice", "libreoffice")
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip('"')
        if not folder or not os.path.isabs(folder):
            continue
        for name in names:
            found = os.path.join(folder, name)
            if not _runnable(found):
                continue
            places = (os.path.realpath(folder), os.path.realpath(found))
            if not any(_inside(p, base) for p in places for base in unsafe):
                return found
    for found in _standard_locations():
        # Fixed system folders are trusted even when the project is a whole drive; only the folder itself is refused.
        if os.path.isabs(found) and _runnable(found) and os.path.normcase(os.path.dirname(os.path.realpath(found))) not in map(os.path.normcase, unsafe):
            return found
    return None


# -- conversion -------------------------------------------------------------------------------
def _kill_tree(proc):
    try:
        if os.name == "nt":      # full path: a bare "taskkill" would be looked for in the current folder first
            exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
            subprocess.run([exe, "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15, env=keyguard.child_env())
        else:
            os.killpg(proc.pid, signal.SIGKILL)       # its own session, so the group id is its pid
    except Exception:
        pass
    try:
        proc.kill()
        proc.wait(timeout=5)
    except Exception:
        pass


def _remove(folder):
    for _ in range(10):                    # Windows frees a killed process's files a moment late
        shutil.rmtree(folder, ignore_errors=True)
        if not os.path.exists(folder):
            return
        time.sleep(0.2)


def _run(argv, cwd):
    kw = dict(cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
              env=keyguard.child_env())
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(argv, **kw)
    except OSError as e:
        raise ToolError(f"LibreOffice could not be started ({type(e).__name__}).")
    try:
        proc.wait(timeout=CONVERT_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ToolError(f"LibreOffice took longer than {CONVERT_TIMEOUT:g} seconds and was stopped "
                        f"(the file may be damaged or hostile).")
    finally:
        if proc.poll() is None:            # timeout, Ctrl-C or anything else
            _kill_tree(proc)
    return proc.returncode


def convert(path, kind, read, root=None):
    """Convert a .doc/.ppt to the new format in a temporary folder and return read(converted_path)."""
    path = Path(path)
    data = check_content(path, kind)
    soffice = find_soffice(root)
    new = NEW_EXT[kind]
    if not soffice:
        raise ToolError(f"Reading .{kind} files needs LibreOffice, which was not found. Install LibreOffice, "
                        f"or open the file and save it as .{new}.")
    infilter, outfilter = _FILTERS[kind]
    work = Path(tempfile.mkdtemp(prefix="pycode-office-")).resolve()
    try:
        profile, out = work / "profile", work / "out"
        (profile / "user").mkdir(parents=True)
        out.mkdir()
        (profile / "user" / "registrymodifications.xcu").write_text(_PROFILE, encoding="utf-8")
        source = work / f"input.{kind}"        # a copy: the original is never opened, locked or changed
        source.write_bytes(data)
        code = _run([soffice, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--invisible", "--nologo",
                     "--nodefault", "--nolockcheck", "--norestore", f"--infilter={infilter}",
                     "--convert-to", outfilter, "--outdir", str(out), str(source)], str(work))
        result = out / f"input.{new}"
        if code != 0 or not result.is_file():
            raise ToolError(f"LibreOffice could not convert {path.name}; it may be corrupt or password-protected.")
        return read(result)
    finally:
        _remove(work)
