"""Refuse a release unless the git tag is exactly "v" + the package version.

    python scripts/check_version_tag.py v0.4.0b13

Only the standard library and `packaging` are used. The package version is read from
pycode/__init__.py as text (importing pycode would need its dependencies). Versions are
compared as PEP 440 versions, so v0.4.0b13 matches 0.4.0b13, while a tag like
v0.4.0-beta (which normalises to 0.4.0b0) does not.
"""
import re
import sys
from pathlib import Path

from packaging.version import InvalidVersion, Version

INIT = Path(__file__).resolve().parent.parent / "pycode" / "__init__.py"


def package_version(init_path=INIT):
    m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', Path(init_path).read_text(encoding="utf-8"), re.M)
    if not m:
        raise ValueError(f"no __version__ found in {init_path}")
    return m.group(1)


def check(tag, version=None):
    """Return (ok, message)."""
    version = version or package_version()
    tag = (tag or "").strip()
    if not tag:
        return False, "No tag given. Run this with the tag name, for example: v" + version
    if not tag.startswith("v"):
        return False, f"Tag {tag!r} must start with 'v' (expected v{version})."
    if not tag[1:2].isdigit():
        return False, f"Tag {tag!r} must be 'v' followed by the version (expected v{version})."
    try:
        tag_v, pkg_v = Version(tag[1:]), Version(version)
    except InvalidVersion as e:
        return False, f"Tag {tag!r} or package version {version!r} is not a valid PEP 440 version ({e})."
    if tag_v != pkg_v:
        return False, (f"Tag {tag!r} means version {tag_v}, but pycode/__init__.py says {pkg_v}. "
                       f"Bump __version__ and re-tag as v{version}, or fix the tag.")
    return True, f"OK: tag {tag} matches package version {version}."


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ok, msg = check(argv[0] if argv else "")
    print(msg, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
