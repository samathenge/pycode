"""Reading and writing project text files without assuming UTF-8.

On Windows, files made by PowerShell 5.1 (`>`, `Out-File`, `Set-Content`), Notepad and older tools are
often UTF-16 or UTF-8 with a BOM, or cp1252. Every place that reads project text goes through here, so
the same file is readable everywhere and an edit writes the file back in the encoding it had.

Detection order for an existing file: BOM (UTF-8, UTF-32 LE/BE, UTF-16 LE/BE), then strict UTF-8, then
cp1252, then latin-1 (only if cp1252 can't decode a byte). A file with NUL bytes and no BOM is binary and
is refused. New files are UTF-8 without a BOM.
"""
from collections import namedtuple
from pathlib import Path

from .errors import ToolError

# codec: Python codec name WITHOUT BOM handling (we add the BOM bytes ourselves); label: shown to the model, None = plain UTF-8
Encoding = namedtuple("Encoding", "codec bom label")
TextFile = namedtuple("TextFile", "text eol enc")

UTF8 = Encoding("utf-8", b"", None)
_BOMS = (   # longest first: the UTF-32 LE BOM starts with the UTF-16 LE BOM
    (b"\xff\xfe\x00\x00", Encoding("utf-32-le", b"\xff\xfe\x00\x00", "utf-32-le with BOM")),
    (b"\x00\x00\xfe\xff", Encoding("utf-32-be", b"\x00\x00\xfe\xff", "utf-32-be with BOM")),
    (b"\xef\xbb\xbf", Encoding("utf-8", b"\xef\xbb\xbf", "utf-8 with BOM")),
    (b"\xff\xfe", Encoding("utf-16-le", b"\xff\xfe", "utf-16-le with BOM")),
    (b"\xfe\xff", Encoding("utf-16-be", b"\xfe\xff", "utf-16-be with BOM")),
)
CP1252 = Encoding("cp1252", b"", "cp1252")
LATIN1 = Encoding("latin-1", b"", "latin-1")


def _binary(why=""):
    return ToolError("File looks like binary data, not text (binary?)" + (f": {why}" if why else ""))


def decode_bytes(raw):
    """Return (text, Encoding) for the bytes of a text file. Raises ToolError for binary data. Newlines are untouched."""
    for bom, enc in _BOMS:
        if raw.startswith(bom):
            body = raw[len(bom):]
            try:
                return body.decode(enc.codec), enc
            except UnicodeDecodeError:
                if enc.codec.startswith("utf-32"):
                    continue                  # the UTF-32 LE BOM is also the start of a UTF-16 LE BOM: try the next rule
                raise _binary(f"it starts like {enc.label} but isn't valid {enc.codec}")
    if b"\x00" in raw:
        raise _binary("contains NUL bytes")
    try:
        return raw.decode("utf-8"), UTF8
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp1252"), CP1252
    except UnicodeDecodeError:
        return raw.decode("latin-1"), LATIN1   # latin-1 decodes every byte


def read(path):
    """Read a text file. Returns TextFile(text with \\n newlines, eol of the file, Encoding)."""
    text, enc = decode_bytes(Path(path).read_bytes())
    eol = "\r\n" if "\r\n" in text else "\n"
    return TextFile(text.replace("\r\n", "\n"), eol, enc)


def read_loose(path, limit=None):
    """Best-effort text for prompt material (memory files): decoded properly if possible, else UTF-8 with replacement."""
    raw = Path(path).read_bytes()
    try:
        text = decode_bytes(raw)[0]
    except ToolError:
        text = raw.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n")
    return text if limit is None else text[:limit]


def encode(text, enc=UTF8, eol="\n"):
    """Bytes for `text` (which uses \\n) in `enc` with line ending `eol`. Raises ToolError, writing nothing, if the
    encoding can't represent the text."""
    if eol != "\n":
        text = text.replace("\n", eol)
    try:
        return enc.bom + text.encode(enc.codec)
    except UnicodeEncodeError:
        bad = []
        for ch in dict.fromkeys(text):
            try:
                ch.encode(enc.codec)
            except UnicodeEncodeError:
                bad.append(ch)
        shown = " ".join(repr(c) for c in bad[:6]) + (" ..." if len(bad) > 6 else "")
        raise ToolError(f"This file is encoded as {enc.label or enc.codec}, which can't represent {shown}. Nothing was written. "
                        "Use characters that fit that encoding; converting the file to UTF-8 is a decision for the user.")


def write(path, text, eol="\n", enc=UTF8):
    """Write text (using \\n) to path in the given encoding and line ending."""
    data = encode(text, enc, eol)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def describe(enc):
    """One-line note for the model, or '' for plain UTF-8."""
    return f"[file encoding: {enc.label}; it will be preserved when you edit]" if enc.label else ""
