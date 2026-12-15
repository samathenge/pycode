"""Print the CHANGELOG.md section for one version (used for the GitHub Release body).

    python scripts/changelog_notes.py 0.4.0b13

Looks for a heading that starts with "## [<version>]" (Keep a Changelog style). If there is no
section for that version, it falls back to "## [Unreleased]". Exit code 1 if neither exists.
Standard library only.
"""
import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parent.parent / "CHANGELOG.md"


def section(text, version):
    for name in (version, "Unreleased"):
        m = re.search(r"^## \[" + re.escape(name) + r"\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print("usage: changelog_notes.py <version>", file=sys.stderr)
        return 2
    body = section(CHANGELOG.read_text(encoding="utf-8"), argv[0])
    if body is None:
        print(f"No CHANGELOG section for {argv[0]} (or Unreleased).", file=sys.stderr)
        return 1
    print(body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
