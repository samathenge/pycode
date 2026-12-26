"""Old .xls/.doc/.ppt reading. LibreOffice is faked; the one real run needs PYCODE_TEST_SOFFICE=1."""
import builtins
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from pycode import mentions, oldoffice, richfiles, tools, xlsguard
from pycode.errors import ToolError


# -- hand-built old-format files (no writer library needed) --------------------------------------
def ole(streams, pad=True):
    """A minimal OLE2 file with these top-level streams. pad=False keeps small streams in the mini stream."""
    end, free = 0xFFFFFFFE, 0xFFFFFFFF
    items = [(n, d.ljust(4096, b"\0") if pad else d) for n, d in streams.items()]
    sectors, fat = [], []

    def add(data):
        if not data:
            return end
        first = len(sectors)
        parts = [data[i:i + 512].ljust(512, b"\0") for i in range(0, len(data), 512)]
        for i, part in enumerate(parts):
            sectors.append(part)
            fat.append(first + i + 1 if i + 1 < len(parts) else end)
        return first

    mini, mini_fat, starts = b"", [], []
    for _, data in items:
        if len(data) < 4096:
            first, count = len(mini) // 64, -(-len(data) // 64)
            starts.append(first)
            mini += data.ljust(count * 64, b"\0")
            mini_fat += [first + i + 1 if i + 1 < count else end for i in range(count)]
        else:
            starts.append(add(data))
    mini_start = add(mini)
    packed = struct.pack(f"<{len(mini_fat)}I", *mini_fat)
    mini_fat_start = add(packed.ljust(-(-len(packed) // 512) * 512, b"\xff"))

    def entry(name, kind, right, child, start, size):
        raw = name.encode("utf-16-le")
        return (raw.ljust(64, b"\0") + struct.pack("<HBBIII", len(raw) + 2, kind, 1, free, right, child)
                + b"\0" * 36 + struct.pack("<III", start, size, 0))

    directory = entry("Root Entry", 5, free, 1 if items else free, mini_start, len(mini))
    for i, ((name, data), start) in enumerate(zip(items, starts), 1):
        directory += entry(name, 2, i + 1 if i < len(items) else free, free, start, len(data))
    first_dir = add(directory)
    fat_at = len(sectors)
    fat.append(0xFFFFFFFD)
    assert len(fat) <= 128
    header = (oldoffice.OLE_MAGIC + b"\0" * 16 + struct.pack("<HHHHH", 62, 3, 0xFFFE, 9, 6) + b"\0" * 6
              + struct.pack("<IIIIIIIII", 0, 1, first_dir, 0, 4096, mini_fat_start, -(-len(packed) // 512), end, 0)
              + struct.pack("<109I", fat_at, *[free] * 108))
    return header + b"".join(sectors) + struct.pack(f"<{len(fat)}I", *fat).ljust(512, b"\xff")


def rec(code, data=b""):
    return struct.pack("<HH", code, len(data)) + data


def ustr(text, size="<H"):
    return struct.pack(size, len(text)) + b"\x01" + text.encode("utf-16-le")


def biff(sheets, encrypted=False):
    """A BIFF8 workbook stream. sheets: {name: [(row, col, value)]}; value may be ("date"|"elapsed", number) or ("error", code)."""
    bof = lambda kind: rec(0x0809, struct.pack("<HHHHII", 0x0600, kind, 0, 0, 0, 0))
    bodies = []
    for cells in sheets.values():
        body = bof(0x10)
        for r, c, v in cells:
            at = lambda xf: struct.pack("<HHH", r, c, xf)
            if isinstance(v, bool):
                body += rec(0x0205, at(0) + bytes([v, 0]))
            elif isinstance(v, str):
                body += rec(0x0204, at(0) + ustr(v))
            elif isinstance(v, tuple) and v[0] == "error":
                body += rec(0x0205, at(0) + bytes([v[1], 1]))
            else:
                xf, n = (0, v) if not isinstance(v, tuple) else ({"date": 1, "elapsed": 2}[v[0]], v[1])
                body += rec(0x0203, at(xf) + struct.pack("<d", n))
        bodies.append(body + rec(0x0A))
    head = bof(0x05) + (rec(0x002F, b"\0" * 54) if encrypted else b"") + rec(0x0042, struct.pack("<H", 1200))
    head += rec(0x0022, b"\0\0") + rec(0x0031, struct.pack("<HHHHHBBBB", 200, 0, 0x7FFF, 400, 0, 0, 0, 0, 0) + ustr("Arial", "<B"))
    head += rec(0x041E, struct.pack("<H", 164) + ustr("[h]:mm"))
    for fmt in (0, 14, 164):
        head += rec(0x00E0, struct.pack("<HHH", 0, fmt, 0) + b"\0" * 14)
    offset = len(head) + sum(len(rec(0x0085, b"\0" * 6 + ustr(n, "<B"))) for n in sheets) + 4
    for name, body in zip(sheets, bodies):
        head += rec(0x0085, struct.pack("<IBB", offset, 0, 0) + ustr(name, "<B"))
        offset += len(body)
    return head + rec(0x0A) + b"".join(bodies)


def make_xls(path, sheets, **kw):
    path.write_bytes(ole({"Workbook": biff(sheets, **kw)}))


def doc_bytes(encrypted=False, pad=True):
    header = struct.pack("<HHHHHH", 0xA5EC, 0xC1, 0, 0x409, 0, 0x0100 if encrypted else 0)
    return ole({"WordDocument": header + b"\0" * 20}, pad=pad)


def ppt_bytes(token=0xE391C05F):
    atom = struct.pack("<HHIII", 0, 0x0FF6, 24, 20, token) + b"\0" * 12
    return ole({"Current User": atom, "PowerPoint Document": b"\0" * 64})


# -- .xls ----------------------------------------------------------------------------------------
def test_xls_values_dates_and_sheets(ws):
    make_xls(ws.root / "bøk one.xls", {"Données": [
        (0, 0, "name"), (0, 1, "héllo 中"), (1, 0, ("date", 45356)), (1, 1, ("date", 45356.5)), (1, 2, ("date", 0.25)),
        (1, 3, 5.0), (1, 4, 2.5), (1, 5, True), (1, 6, ("error", 0x07)), (2, 0, ("date", 15)), (2, 1, ("elapsed", 1.5)),
        (2, 2, ("date", -1.0))], "Empty": []})
    out = tools.t_read_file(ws, "bøk one.xls")
    assert "Excel workbook, 2 sheets" in out and "Sheets (2): Données, Empty" in out
    assert "1: name | héllo 中" in out
    assert "2: 2024-03-05 00:00:00 | 2024-03-05 12:00:00 | 06:00:00 | 5 | 2.5 | True | #DIV/0!" in out
    assert "3: 1900-01-15 00:00:00 | 1 day, 12:00:00 | -1" in out
    assert "--- sheet: Empty ---\n[no data]" in out


def test_xls_without_an_ole_container_is_still_read(ws):
    (ws.root / "raw.xls").write_bytes(biff({"S": [(0, 0, "bare")]}))
    assert "1: bare" in tools.t_read_file(ws, "raw.xls")


def test_xls_caps_and_notes(ws):
    sheets = {f"s{i}": [(0, 0, i)] for i in range(12)}
    sheets["s0"] = [(r, 0, r) for r in range(150)] + [(0, 40, 1)]
    make_xls(ws.root / "big.xls", sheets)
    out = richfiles.read_rich(ws.root / "big.xls").text
    assert "only the first 100 rows are shown" in out and "only the first 30 columns are shown" in out
    assert "[2 more sheets not shown]" in out and "101: 100" not in out


def test_xls_character_cap(ws):
    make_xls(ws.root / "w.xls", {"s": [(r, c, "x" * 90) for r in range(14) for c in range(20)]})
    out = richfiles.read_rich(ws.root / "w.xls").text
    assert len(out) < richfiles.MAX_CHARS + 300 and "output limit reached" in out


def test_xls_needs_xlrd(ws, monkeypatch):
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "xlrd":
            raise ImportError(name)
        return real(name, *a, **k)

    make_xls(ws.root / "a.xls", {"s": []})
    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(ToolError, match="needs xlrd"):
        tools.t_read_file(ws, "a.xls")


# -- wrong extension, encrypted, corrupt ----------------------------------------------------------
def zipped(path, member):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(member, "x")
    return path.read_bytes()


@pytest.fixture
def no_libreoffice(monkeypatch):
    monkeypatch.setattr(oldoffice, "find_soffice", lambda root=None: pytest.fail("must be rejected before LibreOffice"))


@pytest.mark.parametrize("name,data,message", [
    ("a.xls", b"<html><table></table></html>", "HTML or XML"),
    ("a.xls", "<?xml version='1.0'?><Workbook/>".encode("utf-16"), "HTML or XML"),
    ("a.doc", b"{\\rtf1 hi}", "RTF"),
    ("a.doc", b"just words", "plain text"),
    ("a.xls", b"a\tb\n1\t2\n", "plain text"),
    ("a.ppt", b"%PDF-1.4", "it is a PDF"),
    ("a.doc", b"\x00\x01\x02\x03" * 50, "corrupt"),
    ("a.ppt", b"", "is empty"),
    ("a.doc", oldoffice.OLE_MAGIC + b"\x00" * 40, "corrupt"),
    ("a.xls", oldoffice.OLE_MAGIC + b"\xff" * 3000, "corrupt"),
    ("a.doc", ole({"Workbook": b"x"}), "old Excel file"),
    ("a.ppt", ole({"WordDocument": b"x"}), "old Word file"),
    ("a.xls", ole({"PowerPoint Document": b"x"}), "old PowerPoint file"),
    ("a.doc", ole({"Something": b"x"}), "not a Word file"),
    ("a.doc", ole({"EncryptedPackage": b"x"}), "password-protected"),
    ("a.doc", doc_bytes(encrypted=True), "password-protected"),
    ("a.doc", doc_bytes(encrypted=True, pad=False), "password-protected"),
    ("a.ppt", ppt_bytes(token=0xF3D1C4DF), "password-protected"),
    ("a.xls", ole({"Workbook": biff({"s": []}, encrypted=True)}), "password-protected"),
    ("a.xls", ole({"Workbook": b"\x09\x08\x10\x00garbage"}), "corrupt"),
])
def test_bad_files_give_a_clear_error(ws, no_libreoffice, name, data, message):
    (ws.root / name).write_bytes(data)
    with pytest.raises(ToolError, match=message):
        tools.t_read_file(ws, name)


@pytest.mark.parametrize("member,ext", [("xl/workbook.xml", "xlsx"), ("word/document.xml", "docx"), ("ppt/presentation.xml", "pptx")])
def test_new_format_saved_with_an_old_name(ws, no_libreoffice, member, ext):
    (ws.root / "a.xls").write_bytes(zipped(ws.root / "z.zip", member))
    with pytest.raises(ToolError, match=rf"it is a \.{ext} file"):
        tools.t_read_file(ws, "a.xls")


def test_damaged_container_never_raises_anything_else(ws):
    good = ole({"Workbook": biff({"s": [(0, 0, "v")]})})
    for cut in range(0, len(good), 97):
        for data in (good[:cut], good[:cut] + b"\xab" * (len(good) - cut)):
            (ws.root / "f.xls").write_bytes(data)
            try:
                richfiles.read_rich(ws.root / "f.xls")
            except ToolError:
                pass


def test_size_limit_applies(ws, no_libreoffice, monkeypatch):
    monkeypatch.setattr(richfiles, "MAX_FILE_BYTES", 100)
    (ws.root / "a.doc").write_bytes(doc_bytes())
    with pytest.raises(ToolError, match="limit for document files"):
        tools.t_read_file(ws, "a.doc")


@pytest.mark.parametrize("name", ["a.xls", "a.doc", "A.PPT"])
def test_old_formats_are_read_only(ws, name):
    with pytest.raises(ToolError, match="read-only"):
        tools.compute_write(ws, name, "text")


# -- .xls files built to make xlrd run away --------------------------------------------------------
# A regression here means unbounded memory, so xlrd is either never reached or runs in a limited child process.
END = 0xFFFFFFFE


def looping_mini_stream():
    """The workbook is a small stream whose first mini sector names itself as the next one."""
    data = bytearray(ole({"Workbook": biff({"s": [(0, 0, "v")]})}, pad=False))
    mini_fat = (struct.unpack_from("<I", data, 60)[0] + 1) * 512
    struct.pack_into("<I", data, mini_fat, 0)
    return bytes(data)


def directory_ladder(rungs=40):
    """Directory entries whose left and right links both lead to the next one: 2**rungs paths for xlrd to walk."""
    names = {"Workbook": biff({"s": []}), **{f"n{i}": b"x" for i in range(rungs)}}
    data = bytearray(ole(names, pad=False))
    at = (struct.unpack_from("<I", data, 48)[0] + 1) * 512      # the directory's sectors are consecutive here
    for i in range(1, rungs + 1):
        following = i + 1
        struct.pack_into("<II", data, at + 128 * i + 68, following, following)
    return bytes(data)


def looping_fat_chain():
    data = bytearray(ole({"Workbook": biff({"s": [(0, 0, "v")]})}))
    fat = (struct.unpack_from("<I", data, 76)[0] + 1) * 512
    struct.pack_into("<I", data, fat + 4, 0)                    # sector 1 of the workbook leads back to sector 0
    return bytes(data)


def patched(data, offset, value):
    return data[:offset] + struct.pack("<I", value) + data[offset + 4:]


def workbook_entry(data, field, value):
    at = data.index("Workbook".encode("utf-16-le")) + field
    return patched(data, at, value)


def bad_chains():
    good = ole({"Workbook": biff({"s": [(0, 0, "v")]})})
    mini = ole({"Workbook": biff({"s": [(0, 0, "v")]})}, pad=False)
    mini_fat = (struct.unpack_from("<I", mini, 60)[0] + 1) * 512
    return {
        "empty stream loop": workbook_entry(looping_mini_stream(), 120, 0),      # size 0: xlrd still walks the chain
        "mini stream loop": looping_mini_stream(),
        "mini sector out of range": patched(mini, mini_fat, 100),
        "directory links": directory_ladder(),
        "fat loop": looping_fat_chain(),
        "start out of range": workbook_entry(good, 116, 9999),
        "size over file": workbook_entry(good, 120, len(good) * 2),
    }


@pytest.mark.parametrize("case", list(bad_chains()))
def test_bad_sector_chains_are_rejected_before_xlrd(ws, monkeypatch, case):
    xlrd = pytest.importorskip("xlrd")
    monkeypatch.setattr(xlrd, "open_workbook", lambda *a, **k: pytest.fail("xlrd must not see this file"))
    (ws.root / "loop.xls").write_bytes(bad_chains()[case])
    start = time.time()
    with pytest.raises(ToolError, match="corrupt or incomplete"):
        tools.t_read_file(ws, "loop.xls")
    assert time.time() - start < 1.0


def test_sound_chains_still_read(ws):
    for pad in (True, False):
        (ws.root / "g.xls").write_bytes(ole({"Workbook": biff({"s": [(0, 0, "kept")]}), "Other": b"z" * 300}, pad=pad))
        assert "1: kept" in tools.t_read_file(ws, "g.xls")


def stream(records=b"", globals_records=b"", sheets=1):
    """A raw BIFF8 workbook whose sheets all share one body."""
    bof = lambda kind: rec(0x0809, struct.pack("<HHHHII", 0x0600, kind, 0, 0, 0, 0))
    font_and_xf = (rec(0x0031, struct.pack("<HHHHHBBBB", 200, 0, 0x7FFF, 400, 0, 0, 0, 0, 0) + ustr("Arial", "<B"))
                   + rec(0x00E0, struct.pack("<HHH", 0, 0, 0) + b"\0" * 14))
    head = bof(0x05) + rec(0x0042, struct.pack("<H", 1200)) + font_and_xf + globals_records
    names = [f"s{i}" for i in range(sheets)]
    offset = len(head) + sum(len(rec(0x0085, b"\0" * 6 + ustr(n, "<B"))) for n in names) + 4
    for name in names:
        head += rec(0x0085, struct.pack("<IBB", offset, 0, 0) + ustr(name, "<B"))
    return head + rec(0x0A) + bof(0x10) + records + rec(0x0A)


def number(row, col):
    return rec(0x0203, struct.pack("<HHHd", row, col, 0, 1.0))


def defined_names(count):
    """n0 is a constant; every later name is the previous one twice, joined: the value doubles each time."""
    def name(i, formula):
        label = f"n{i}".encode()
        return rec(0x0018, struct.pack("<HBBHHHBBBB", 0, 0, len(label), len(formula), 0, 0, 0, 0, 0, 0)
                   + b"\0" + label + formula)
    out = name(0, b"\x17\xc8\x00" + b"x" * 200)
    for i in range(1, count):
        previous = b"\x23" + struct.pack("<HH", i, 0)
        out += name(i, previous + previous + b"\x08")
    return out


def excel4_workspace(sheets):
    bof = lambda kind: rec(0x0409, struct.pack("<HHH", 0x0400, kind, 0))
    short = lambda text: bytes([len(text)]) + text.encode()
    names = [f"w{i}" for i in range(sheets)]
    out = bof(0x100) + rec(0x0042, struct.pack("<H", 1252)) + rec(0x008E, struct.pack("<i", 0))
    out += b"".join(rec(0x0085, short(n)) for n in names)
    for n in names:
        body = bof(0x10) + number(0, 0) + rec(0x0A)
        out += rec(0x008F, struct.pack("<i", len(body)) + short(n)) + body
    return out + rec(0x0A)


HYPERLINK = (struct.pack("<HHHH", 0, 65535, 0, 65535) + bytes.fromhex("d0c9ea79f9bace118c8200aa004ba90b")
             + struct.pack("<II", 2, 0))


def amplifiers():
    """A few bytes each that made xlrd ask for gigabytes, with or without an OLE2 container."""
    return {
        "far cells": stream(number(0, 255) + number(65535, 0), sheets=10),
        "hyperlink range": stream(rec(0x01B8, HYPERLINK)),
        "merged range": stream(rec(0x00E5, struct.pack("<HHHHH", 1, 0, 65535, 0, 65535))),
        "doubling names": stream(globals_records=defined_names(30)),
        "strings going backwards": stream(globals_records=rec(
            0x00FC, struct.pack("<iiHBi", 0x7FFFFFFF, 0x7FFFFFFF, 0, 0x04, -7))),
    }


def run_limited(code, timeout):
    """Run test code in a child with a time limit and, where the OS allows, a memory limit."""
    limit = ("try:\n    import resource\n    resource.setrlimit(resource.RLIMIT_AS, (1_000_000_000,) * 2)\n"
             "except (ImportError, ValueError, OSError):\n    pass\n")
    here = Path(__file__).parent
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(here.parent), str(here)]), "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-c", limit + code], env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=timeout)
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


@pytest.mark.parametrize("container", ["raw", "ole"])
def test_small_files_cannot_make_the_record_parser_run_away(tmp_path, container):
    for name, data in amplifiers().items():
        (tmp_path / f"{name}.xls").write_bytes(data if container == "raw" else ole({"Workbook": data}))
    out = run_limited(f"""
import time
from pathlib import Path
from pycode import richfiles
from pycode.errors import ToolError
for path in sorted(Path({str(tmp_path)!r}).glob("*.xls")):
    start = time.time()
    try:
        richfiles.read_rich(path)
    except ToolError as e:
        assert "abandoned" not in str(e), path.name
    assert time.time() - start < 5, path.name
    print("done", path.name)
""", timeout=60)
    assert out.count("done") == len(amplifiers())


def test_excel4_workspace_reads_and_is_capped(ws):
    (ws.root / "w.xls").write_bytes(excel4_workspace(2))
    assert "Excel workbook, 2 sheets" in tools.t_read_file(ws, "w.xls")
    (ws.root / "many.xls").write_bytes(excel4_workspace(xlsguard.MAX_4W_SHEETS + 1))
    with pytest.raises(ToolError, match="corrupt"):
        tools.t_read_file(ws, "many.xls")


def test_mutated_files_stay_within_a_time_bound(tmp_path):
    out = run_limited(f"""
import random, struct, time
from pathlib import Path
from test_oldoffice import biff, ole, excel4_workspace, stream, number, looping_mini_stream, directory_ladder
from pycode import richfiles
from pycode.errors import ToolError
book = biff({{"s": [(r, c, "v") for r in range(20) for c in range(3)]}})
seeds = [ole({{"Workbook": book}}), ole({{"Workbook": biff({{"s": [(0, 0, "x" * 200)]}}), "Other": b"z" * 300}}, pad=False),
         book, stream(number(3, 3), sheets=3), excel4_workspace(2), looping_mini_stream(), directory_ladder()]
words = [0, 1, 2, 7, 64, 511, 4096, 65535, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFC, 0xFFFFFFFD, 0xFFFFFFFE, 0xFFFFFFFF]
path = Path({str(tmp_path / "m.xls")!r})
slowest = 0
for case in range(1500):
    r = random.Random(case)
    data = bytearray(r.choice(seeds))
    for _ in range(r.choice((1, 2, 3, 6))):
        # the header and the structures at the end of the file matter most
        at = r.choice((r.randrange(len(data)), r.randrange(min(len(data), 1024)),
                       len(data) - 1 - r.randrange(min(len(data), 1536))))
        if r.random() < 0.5:
            struct.pack_into("<I", data, min(at & ~3, len(data) - 4), r.choice(words + [r.randrange(200)]))
        else:
            data[at] = r.randrange(256)
    path.write_bytes(data)
    start = time.time()
    try:
        richfiles.read_rich(path)
    except ToolError as e:
        assert "abandoned" not in str(e), case
    took = time.time() - start
    assert took < 5, (case, took)
    slowest = max(slowest, took)
print("slowest", slowest)
""", timeout=150)
    assert "slowest" in out


# -- .doc / .ppt with a fake LibreOffice ----------------------------------------------------------
class Fake:
    def __init__(self, monkeypatch, code=0, output=True, error=None):
        self.code, self.output, self.error, self.argv, self.work = code, output, error, None, None
        monkeypatch.setattr(oldoffice, "find_soffice", lambda root=None: "soffice")
        monkeypatch.setattr(oldoffice, "_run", self.run)

    def run(self, argv, cwd):
        self.argv, self.work = argv, Path(cwd)
        source = Path(argv[-1])
        assert source.parent == self.work and source.is_file()
        self.profile = (self.work / "profile" / "user" / "registrymodifications.xcu").read_text(encoding="utf-8")
        if self.error:
            raise self.error
        out = Path(argv[argv.index("--outdir") + 1])
        if self.output and source.suffix == ".doc":
            import docx
            d = docx.Document()
            d.add_heading("Head", 1)
            d.add_paragraph("héllo from doc")
            d.save(str(out / "input.docx"))
        elif self.output:
            import pptx
            p = pptx.Presentation()
            for i in (1, 2, 3):
                p.slides.add_slide(p.slide_layouts[1]).shapes.title.text = f"slide title {i}"
            p.save(str(out / "input.pptx"))
        return self.code


def test_doc_is_converted_safely_and_cleaned_up(ws, monkeypatch):
    fake = Fake(monkeypatch)
    folder = ws.root / "my docs ünï"
    folder.mkdir()
    original = folder / "-résumé 中.doc"
    original.write_bytes(doc_bytes())
    out = tools.t_read_file(ws, "my docs ünï/-résumé 中.doc")
    assert "Word document, 2 text blocks" in out and "# Head" in out and "héllo from doc" in out
    assert original.read_bytes() == doc_bytes() and list(folder.iterdir()) == [original]
    assert "--headless" in fake.argv and "--infilter=MS Word 97" in fake.argv
    assert fake.argv[1].startswith("-env:UserInstallation=file:")
    assert "DisableMacrosExecution" in fake.profile and "<value>3</value>" in fake.profile
    assert not fake.work.exists() and ws.root not in fake.work.parents


def test_ppt_supports_pages(ws, monkeypatch):
    fake = Fake(monkeypatch)
    (ws.root / "d.ppt").write_bytes(ppt_bytes())
    out = tools.t_read_file(ws, "d.ppt", pages="2")
    assert "PowerPoint, 3 slides" in out and "slide title 2" in out and "slide title 1" not in out and 'pages="3-"' in out
    assert "--infilter=MS PowerPoint 97" in fake.argv
    with pytest.raises(ToolError, match="starts past the end"):
        tools.t_read_file(ws, "d.ppt", pages="9")
    assert not fake.work.exists()


def test_at_mention_reads_a_doc(ws, monkeypatch):
    Fake(monkeypatch)
    (ws.root / "m.doc").write_bytes(doc_bytes())
    assert "héllo from doc" in str(mentions.expand(ws, "see @m.doc"))


@pytest.mark.parametrize("kw,raised,message", [
    ({"code": 1}, ToolError, "could not convert"),
    ({"output": False}, ToolError, "could not convert"),
    ({"error": ToolError("took too long")}, ToolError, "took too long"),
    ({"error": KeyboardInterrupt()}, KeyboardInterrupt, None),
])
def test_failed_conversions_leave_nothing_behind(ws, monkeypatch, kw, raised, message):
    fake = Fake(monkeypatch, **kw)
    (ws.root / "a.doc").write_bytes(doc_bytes())
    with pytest.raises(raised, match=message):
        tools.t_read_file(ws, "a.doc")
    assert not fake.work.exists()


def test_missing_libreoffice_says_what_to_do(ws, monkeypatch):
    monkeypatch.setattr(oldoffice, "find_soffice", lambda root=None: None)
    (ws.root / "a.ppt").write_bytes(ppt_bytes())
    with pytest.raises(ToolError, match=r"Install LibreOffice, or open the file and save it as \.pptx"):
        tools.t_read_file(ws, "a.ppt")


# -- finding and running soffice ------------------------------------------------------------------
def program(folder):
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / ("soffice.com" if os.name == "nt" else "soffice")
    exe.write_text("")
    exe.chmod(0o755)
    return str(exe)


def test_soffice_is_never_taken_from_the_project_or_current_folder(tmp_path, monkeypatch):
    project, current, good = tmp_path / "project", tmp_path / "current", tmp_path / "installed dir"
    bad = [program(project), program(project / "bin"), program(current)]
    wanted = program(good)
    monkeypatch.chdir(current)
    monkeypatch.setattr(oldoffice, "_standard_locations", lambda: [])
    path = ["", ".", "bin", str(project), str(project / "bin"), str(current)]
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    assert oldoffice.find_soffice(project) is None
    monkeypatch.setenv("PATH", os.pathsep.join(path + [str(good)]))
    assert oldoffice.find_soffice(project) == wanted and wanted not in bad


def test_standard_folder_is_used_when_path_has_none(tmp_path, monkeypatch):
    wanted = program(tmp_path / "LibreOffice" / "program")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(oldoffice, "_standard_locations", lambda: [wanted])
    assert oldoffice.find_soffice(tmp_path / "project") == wanted


def test_timeout_kills_the_whole_process_tree(tmp_path, monkeypatch):
    beat = tmp_path / "beat"
    child = f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('.'); time.sleep(0.05)"
    parent = f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"
    monkeypatch.setattr(oldoffice, "CONVERT_TIMEOUT", 5.0)
    with pytest.raises(ToolError, match="was stopped"):
        oldoffice._run([sys.executable, "-c", parent], str(tmp_path))
    time.sleep(0.5)
    size = beat.stat().st_size
    time.sleep(0.5)
    assert size > 0 and beat.stat().st_size == size


@pytest.mark.skipif(os.environ.get("PYCODE_TEST_SOFFICE") != "1", reason="real LibreOffice run: set PYCODE_TEST_SOFFICE=1")
def test_real_libreoffice_round_trip(ws):
    soffice = oldoffice.find_soffice(ws.root)
    assert soffice
    (ws.root / "t.html").write_text("<html><body><p>real run</p></body></html>", encoding="utf-8")
    subprocess.run([soffice, "--headless", "--infilter=HTML (StarWriter)", "--convert-to", "doc:MS Word 97",
                    "--outdir", str(ws.root), str(ws.root / "t.html")], check=True, capture_output=True, timeout=120)
    assert "real run" in tools.t_read_file(ws, "t.doc")
