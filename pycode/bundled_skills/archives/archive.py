"""List, create and safely extract zip/tar archives. Standard library only (send2trash, part of pycode, for --replace).

Extraction is all or nothing as far as checks go: every entry is checked first and unpacked into a temporary folder, and
only then moved into the target. Links and special files are refused. Nothing from an archive is ever run.
"""
import argparse
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import unicodedata
import zipfile
from pathlib import Path

MAX_FILES = 10_000
MAX_BYTES = 1024 ** 3
SHOWN = 200
_RESERVED = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?", re.I)


# Folders whose contents can later run code or change settings; the `~1` names are their Windows short names.
_PROTECTED = {".git", ".pycode", ".claude", "git~1", "pycode~1", "claude~1"}
_KEY_FILE = re.compile(r"\.env.*|.*\.env|.*\.(pem|key|pfx|p12|ppk|keystore|jks)|id_(rsa|dsa|ecdsa|ed25519)|\.(netrc|npmrc|pypirc)", re.I)


class Refused(Exception):
    pass


def protected(parts):
    """Is any path part one of the protected folders? Ignores case and invisible characters (macOS drops some)."""
    return any("".join(c for c in p if unicodedata.category(c) != "Cf").casefold() in _PROTECTED for p in parts)


def safe_parts(name):
    """The path parts of an entry name, or Refused. The rules are the strictest of Windows and POSIX, on every system."""
    text = name.replace("\\", "/")
    if text.startswith("/"):
        raise Refused(f"absolute path in the archive: {name!r}")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    for p in parts:
        if p == "..":
            raise Refused(f"path that leaves the target folder: {name!r}")
        if ":" in p or "\0" in p:
            raise Refused(f"drive letter, stream or NUL in a name: {name!r}")
        if p != p.rstrip(" .") or _RESERVED.fullmatch(p.split(".")[0].rstrip()):
            raise Refused(f"name that Windows would change or treat as a device: {name!r}")
    return parts


def entries(path, max_files, max_bytes):
    """Yield (name, kind, size, opener) with kind file | dir | link | other, stopping as soon as a limit is passed."""
    count = total = 0

    def check(size):
        nonlocal count, total
        count += 1
        total += size
        if count > max_files:
            raise Refused(f"more than {max_files} entries")
        if total > max_bytes:
            raise Refused(f"unpacks to more than {max_bytes} bytes")

    if zipfile.is_zipfile(path) and not str(path).lower().endswith((".tar", ".tgz", ".gz", ".bz2", ".xz")):
        with zipfile.ZipFile(path) as z:
            for i in z.infolist():
                check(i.file_size)
                mode = i.external_attr >> 16
                kind = "link" if stat.S_ISLNK(mode) else "dir" if i.is_dir() else "file"
                if i.flag_bits & 1:
                    raise Refused("the archive is encrypted; this script does not take passwords")
                yield i.filename, kind, i.file_size, (lambda i=i: z.open(i))
    else:
        with tarfile.open(path) as t:
            for m in t:
                size = m.size if m.isreg() else 0
                check(size)
                kind = "file" if m.isreg() else "dir" if m.isdir() else "link" if (m.issym() or m.islnk()) else "other"
                yield m.name, kind, size, (lambda m=m: t.extractfile(m))


def list_archive(args):
    total = n = 0
    for name, kind, size, _ in entries(args.archive, args.max_files, args.max_bytes):
        n += 1
        total += size
        try:
            safe_parts(name)
            flag = "" if kind in ("file", "dir") else f"  [UNSAFE: {kind}]"
        except Refused:
            flag = "  [UNSAFE: path]"
        if n <= SHOWN or flag:
            print(f"{size:>12}  {name!r}{flag}")
    if n > SHOWN:
        print(f"... {n - SHOWN} more entries not shown")
    print(f"{n} entries, {total} bytes unpacked")


def _is_link(p):
    junction = getattr(os.path, "isjunction", None)
    if os.path.islink(p) or (junction and junction(p)):
        return True
    try:                                   # junctions before Python 3.12
        return bool(getattr(os.lstat(p), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def _target(dest, parts):
    """dest/parts, refusing to go through a link or junction that already exists inside the target folder."""
    p = dest
    for part in parts:
        p = p / part
        if _is_link(p):
            raise Refused(f"the target folder already holds a link at {p}; not writing through it")
    return p


def extract(args):
    dest = Path(args.dest).resolve()
    if protected(dest.parts) or protected(Path(os.path.abspath(args.dest)).parts):
        raise Refused(f"the target folder {str(dest)!r} is inside .git, .pycode or .claude")
    if dest.exists() and not dest.is_dir():
        raise Refused(f"{dest} is a file, not a folder")
    anchor = dest
    while not anchor.is_dir():
        anchor = anchor.parent
    staging = Path(tempfile.mkdtemp(prefix=".pycode-unpack-", dir=anchor))
    try:
        files, dirs, seen, folders, written = [], [], {}, set(), 0
        for name, kind, size, opener in entries(args.archive, args.max_files, args.max_bytes):
            parts = safe_parts(name)
            if protected(parts):
                raise Refused(f"entry {name!r} is inside .git, .pycode or .claude; nothing from this archive was extracted")
            if kind not in ("file", "dir"):
                raise Refused(f"{kind} entry {name!r} (links and special files are never extracted)")
            if not parts:
                continue
            key = "/".join(parts).casefold()
            if key in seen and (kind == "file" or seen[key] == "file"):
                raise Refused(f"two entries for the same path: {name!r}")
            above = ["/".join(parts[:i]).casefold() for i in range(1, len(parts))]
            if any(seen.get(a) == "file" for a in above) or (kind == "file" and key in folders):
                raise Refused(f"entry {name!r} makes one name both a file and a folder")
            seen[key] = kind
            folders.update(above)
            out = staging.joinpath(*parts)
            if kind == "dir":
                out.mkdir(parents=True, exist_ok=True)
                dirs.append(parts)
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            with opener() as src, open(out, "xb") as dst:
                while True:
                    block = src.read(1 << 16)
                    if not block:
                        break
                    written += len(block)
                    if written > args.max_bytes:          # headers can lie
                        raise Refused(f"unpacks to more than {args.max_bytes} bytes")
                    dst.write(block)
            files.append((parts, out.stat().st_size))

        existing, blocked = [], []
        for parts, _ in files:
            target = _target(dest, parts)
            if target.is_dir() or any(a.is_file() for a in target.parents if dest in a.parents):
                blocked.append(str(target))
            elif target.exists():
                existing.append(target)
        for parts in dirs:
            if _target(dest, parts).is_file():
                blocked.append(str(dest.joinpath(*parts)))
        if blocked:
            raise Refused("a file and a folder have the same name: " + ", ".join(blocked[:10]))
        if existing and not args.replace:
            raise Refused(f"{len(existing)} file(s) already exist, for example " + ", ".join(map(str, existing[:10]))
                          + ". Ask the user; --replace moves the old files to the Recycle Bin/Trash first")
        if existing:
            from send2trash import send2trash
            for target in existing:
                send2trash(str(target))
                if target.exists():
                    raise Refused(f"could not move {target} to the Recycle Bin/Trash")

        dest.mkdir(parents=True, exist_ok=True)
        for parts in dirs:
            _target(dest, parts).mkdir(parents=True, exist_ok=True)
        for parts, size in files:
            target = _target(dest, parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(staging.joinpath(*parts), "rb") as src, open(target, "xb") as dst:      # "x": never overwrite
                shutil.copyfileobj(src, dst)
            if target.stat().st_size != size:
                raise Refused(f"{target} has the wrong size after writing")
        print(f"Extracted {len(files)} file(s), {written} bytes, into {dest}. Nothing was run.")
    finally:
        shutil.rmtree(staging, ignore_errors=True)      # only the temporary folder made above


_MODES = ((".zip", None), (".tar", "x"), (".tar.gz", "x:gz"), (".tgz", "x:gz"), (".tar.bz2", "x:bz2"), (".tar.xz", "x:xz"))


def create(args):
    out = Path(args.archive).resolve()
    matches = [mode for end, mode in _MODES if out.name.lower().endswith(end)]
    if not matches:
        raise Refused("the new archive must end in .zip, .tar, .tar.gz, .tgz, .tar.bz2 or .tar.xz")
    if out.exists() or os.path.islink(out):
        raise Refused(f"{out} already exists; choose a new name")
    items, names, skipped, git = [], set(), [], []

    def is_git(path):
        if args.include_git or path.name.casefold() != ".git":
            return False
        git.append(str(path))
        return True

    def add(path, name):
        if is_git(path):
            return
        if _is_link(path):
            skipped.append(str(path))
        elif path.resolve() != out:
            if name.casefold() in names:
                raise Refused(f"two inputs would both be stored as {name!r}")
            names.add(name.casefold())
            items.append((path, name))

    for source in map(Path, args.sources):
        source = Path(os.path.abspath(source))
        if _is_link(source):
            raise Refused(f"{source} is a link")
        if is_git(source):
            continue
        if source.is_file():
            add(source, source.name)
        elif source.is_dir():
            for folder, dirs, files in os.walk(source):
                for d in list(dirs):
                    if is_git(Path(folder) / d):
                        dirs.remove(d)
                    elif _is_link(Path(folder) / d):
                        skipped.append(str(Path(folder) / d))
                        dirs.remove(d)
                for f in sorted(files):
                    p = Path(folder) / f
                    add(p, p.relative_to(source.parent).as_posix())
        else:
            raise Refused(f"not found: {source}")
    if not items:
        raise Refused("nothing to add")
    if matches[0] is None:
        with zipfile.ZipFile(out, "x", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            for path, name in items:
                z.write(path, name)
        with zipfile.ZipFile(out) as z:
            if z.testzip() is not None or len(z.namelist()) != len(items):
                raise Refused("the new archive did not verify")
    else:
        with tarfile.open(out, matches[0]) as t:
            for path, name in items:
                t.add(path, name, recursive=False)
        with tarfile.open(out) as t:
            if len(t.getnames()) != len(items):
                raise Refused("the new archive did not verify")
    print(f"Created {out}: {len(items)} file(s), verified.")
    if skipped:
        print(f"Skipped {len(skipped)} link(s): " + ", ".join(skipped[:10]))
    if git:
        print(f"Skipped .git (add --include-git to pack it): " + ", ".join(git[:10]))
    secrets = [name for _, name in items if _KEY_FILE.fullmatch(name.rsplit("/", 1)[-1])]
    if secrets:
        print(f"WARNING: {len(secrets)} included file(s) may hold secrets. Tell the user before this archive is shared:")
        for name in secrets:
            print(f"  {name!r}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "extract", "create"):
        p = sub.add_parser(action, allow_abbrev=False)
        p.add_argument("archive")
        if action == "extract":
            p.add_argument("dest")
            p.add_argument("--replace", action="store_true")
        if action == "create":
            p.add_argument("sources", nargs="+")
            p.add_argument("--include-git", action="store_true")
        elif action == "list":
            p.set_defaults(max_files=MAX_FILES, max_bytes=MAX_BYTES)      # no flags: "always list" stays harmless
        else:
            p.add_argument("--max-files", type=int, default=MAX_FILES)
            p.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    args = parser.parse_args(argv)
    try:
        {"list": list_archive, "extract": extract, "create": create}[args.action](args)
    except Refused as e:
        print(f"Refused: {e}", file=sys.stderr)
        return 2
    except (OSError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile, tarfile.TarError) as e:
        print(f"Failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
