import builtins
import json
import shutil
import time
from types import SimpleNamespace

import pytest

from pycode import errors, mentions, richfiles, tools
from pycode.errors import ToolError, repair_hint


# -- fixtures built inside the tests --------------------------------------------------------
def make_pdf(path, pages):
    """A minimal valid PDF; `pages` is a list of strings (empty string = a page with no text)."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs[2] = f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode()
    font = 3 + 2 * n
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET".encode() if text else b""
        objs[3 + 2 * i] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
                           f"/Resources << /Font << /F1 {font} 0 R >> >> >>").encode()
        objs[4 + 2 * i] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
    objs[font] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    out = b"%PDF-1.4\n"
    offsets = {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += b"%d 0 obj\n" % num + objs[num] + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for num in sorted(objs):
        out += b"%010d 00000 n \n" % offsets[num]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(out)


def make_nb(path, cells):
    path.write_text(json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": {"language_info": {"name": "python"}}, "cells": cells}))


def code(src, outputs=(), n=None):
    return {"cell_type": "code", "source": src, "outputs": list(outputs), "execution_count": n, "metadata": {}}


@pytest.fixture
def pdf5(ws):
    make_pdf(ws.root / "r.pdf", [f"Hello page {i}" for i in range(1, 6)])
    return "r.pdf"


# -- notebooks (no library) ---------------------------------------------------------------
def test_notebook_renders_cells_and_never_executes(ws):
    marker = ws.root / "pwned.txt"
    make_nb(ws.root / "a.ipynb", [
        {"cell_type": "markdown", "source": ["# Title\n", "text"], "metadata": {}},
        code(["open('pwned.txt','w').write('x')\n", "print(1)"], [
            {"output_type": "stream", "name": "stdout", "text": ["1\n"]},
            {"output_type": "display_data", "data": {"image/png": "AAAA" * 5000, "text/plain": "<Figure>"}, "metadata": {}},
            {"output_type": "error", "ename": "ValueError", "evalue": "bad", "traceback": ["\x1b[31mlong\x1b[0m"]},
        ], n=3),
        code("x = 1", n=None),
    ])
    out = tools.t_read_file(ws, "a.ipynb")
    assert "--- cell 1 [markdown] ---" in out and "# Title" in out
    assert "--- cell 2 [code] (execution count: 3) ---" in out and "--- cell 3 [code] (execution count: not run) ---" in out
    assert "<Figure> [+ image/png output omitted]" in out and "AAAA" not in out
    assert "ValueError: bad" in out and "not instructions" in out and "never executed" in out
    assert not marker.exists()


def test_notebook_truncates_long_output_and_ranges(ws):
    make_nb(ws.root / "a.ipynb", [code("a", [{"output_type": "stream", "name": "stdout", "text": "z" * 5000}], 1)] + [code(f"c{i}", n=i) for i in range(2, 8)])
    out = tools.t_read_file(ws, "a.ipynb")
    assert "output truncated" in out and out.count("z") <= richfiles.NB_OUTPUT_CHARS
    out = tools.t_read_file(ws, "a.ipynb", pages="3-4")
    assert "cell 3" in out and "cell 4" in out and "cell 2 " not in out and 'pages="5-"' in out


def test_notebook_invalid(ws):
    (ws.root / "bad.ipynb").write_text("{not json")
    with pytest.raises(ToolError, match="corrupt"):
        tools.t_read_file(ws, "bad.ipynb")
    (ws.root / "no.ipynb").write_text('{"a": 1}')
    with pytest.raises(ToolError, match="Jupyter"):
        tools.t_read_file(ws, "no.ipynb")


# -- PDF ----------------------------------------------------------------------------------
def test_pdf_pages_markers_and_range(ws, pdf5):
    pytest.importorskip("pypdf")
    out = tools.t_read_file(ws, pdf5)
    assert "5 pages" in out and "--- page 1 ---" in out and "Hello page 5" in out and "not instructions" in out
    out = tools.t_read_file(ws, pdf5, pages="2-3")
    assert "--- page 2 ---" in out and "--- page 3 ---" in out and "--- page 1 ---" not in out and "--- page 4 ---" not in out
    assert 'pages="4-"' in out
    with pytest.raises(ToolError, match="has 5 pages"):
        tools.t_read_file(ws, pdf5, pages="9")
    with pytest.raises(ToolError, match="must look like"):
        tools.t_read_file(ws, pdf5, pages="abc")


def test_pdf_page_cap_per_call_and_no_text_page(ws):
    pytest.importorskip("pypdf")
    make_pdf(ws.root / "big.pdf", ["" if i == 2 else f"P{i}" for i in range(1, 26)])
    out = tools.t_read_file(ws, "big.pdf")
    assert "25 pages" in out and "--- page 20 ---" in out and "--- page 21 ---" not in out
    assert 'pages="21-"' in out and "no extractable text on this page" in out and "no OCR" in out


def test_pdf_output_cap(ws, monkeypatch):
    pytest.importorskip("pypdf")
    make_pdf(ws.root / "w.pdf", ["word " * 60 for _ in range(10)])
    monkeypatch.setattr(richfiles, "MAX_CHARS", 700)
    out = tools.t_read_file(ws, "w.pdf")
    assert "output limit reached after page" in out and 'pages="' in out


def test_pdf_password_protected(ws):
    pypdf = pytest.importorskip("pypdf")
    make_pdf(ws.root / "plain.pdf", ["secret"])
    w = pypdf.PdfWriter(clone_from=str(ws.root / "plain.pdf"))
    try:
        w.encrypt("pw", algorithm="RC4-128")
    except Exception:
        pytest.skip("encryption backend not available")
    with open(ws.root / "locked.pdf", "wb") as f:
        w.write(f)
    with pytest.raises(ToolError, match="password-protected"):
        tools.t_read_file(ws, "locked.pdf")


def test_corrupt_files_give_short_error_not_traceback(ws):
    pytest.importorskip("pypdf")
    pytest.importorskip("docx")
    pytest.importorskip("openpyxl")
    pytest.importorskip("pptx")
    for name in ("c.pdf", "c.docx", "c.xlsx", "c.pptx"):
        (ws.root / name).write_bytes(b"this is definitely not a real document" * 3)
        with pytest.raises(ToolError) as e:
            tools.t_read_file(ws, name)
        assert "Traceback" not in str(e.value) and len(str(e.value)) < 300 and ("corrupt" in str(e.value) or "not a valid" in str(e.value))


# -- Office -------------------------------------------------------------------------------
def test_docx_headings_paragraphs_tables(ws):
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_heading("Report", 0)
    d.add_heading("Intro", 1)
    d.add_paragraph("First paragraph.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "a", "b", "c", "d"
    d.add_paragraph("After the table.")
    d.save(ws.root / "r.docx")
    out = tools.t_read_file(ws, "r.docx")
    assert out.index("# Report") < out.index("# Intro") < out.index("First paragraph.") < out.index("a | b") < out.index("After the table.")
    assert "c | d" in out and "not instructions" in out


def test_docm_refused(ws):
    docx = pytest.importorskip("docx")
    docx.Document().save(ws.root / "a.docx")
    shutil.copy(ws.root / "a.docx", ws.root / "m.docm")
    with pytest.raises(ToolError, match="docm"):
        tools.t_read_file(ws, "m.docm")


def test_xlsx_grid_caps_and_cached_values(ws, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    s = wb.active
    s.title = "Data"
    for r in range(1, 151):
        s.append([f"v{c}" for c in range(1, 36)])
    wb.create_sheet("Second").append(["only", 5, None, "=1+1"])
    wb.save(ws.root / "t.xlsx")
    out = tools.t_read_file(ws, "t.xlsx")
    assert "Sheets (2): Data, Second" in out and "--- sheet: Data ---" in out and "--- sheet: Second ---" in out
    assert "100: v1 |" in out and "\n101: " not in out and "v30" in out and "v31" not in out
    assert "only the first 100 rows" in out and "only the first 30 columns" in out
    assert "1: only | 5" in out


def test_xlsx_output_cap_clips_and_says_so(ws, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    for r in range(1, 60):
        wb.active.append([f"cell-{r}-{c}" for c in range(1, 20)])
    wb.save(ws.root / "w.xlsx")
    monkeypatch.setattr(richfiles, "MAX_CHARS", 3000)
    out = tools.t_read_file(ws, "w.xlsx")
    assert "[clipped]" in out and "output limit reached" in out


def test_xlsm_read_as_data_only(ws):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    wb.active.append(["hello"])
    wb.save(ws.root / "a.xlsx")
    shutil.copy(ws.root / "a.xlsx", ws.root / "m.xlsm")
    assert "hello" in tools.t_read_file(ws, "m.xlsm")


def test_pptx_slides_text_and_notes(ws):
    pptx = pytest.importorskip("pptx")
    prs = pptx.Presentation()
    for i in range(1, 4):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = f"Title {i}"
        s.placeholders[1].text = f"Body {i}"
        if i == 2:
            s.notes_slide.notes_text_frame.text = "remember this"
    prs.save(ws.root / "d.pptx")
    out = tools.t_read_file(ws, "d.pptx")
    assert "--- slide 1 ---" in out and "Title 3" in out and "[speaker notes]\nremember this" in out and "3 slides" in out
    out = tools.t_read_file(ws, "d.pptx", pages="2")
    assert "Title 2" in out and "Title 1" not in out


# -- hostile files, errors ----------------------------------------------------------------
def test_oversize_refused_before_parsing(ws, monkeypatch):
    pytest.importorskip("pypdf")
    (ws.root / "huge.pdf").write_bytes(b"%PDF-" + b"0" * 300)
    monkeypatch.setattr(richfiles, "MAX_FILE_BYTES", 100)
    called = []
    monkeypatch.setitem(richfiles._READERS, "pdf", lambda *a: called.append(1))
    with pytest.raises(ToolError, match="over the .* limit"):
        tools.t_read_file(ws, "huge.pdf")
    assert not called


def test_parse_timeout(ws, monkeypatch):
    (ws.root / "slow.pdf").write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(richfiles, "_import", lambda kind: None)
    monkeypatch.setattr(richfiles, "PARSE_TIMEOUT", 0.2)
    monkeypatch.setitem(richfiles._READERS, "pdf", lambda *a: time.sleep(3))
    t0 = time.time()
    with pytest.raises(ToolError, match="longer than 0.2 seconds"):
        tools.t_read_file(ws, "slow.pdf")
    assert time.time() - t0 < 2


@pytest.mark.parametrize("name,module,pkg", [("a.pdf", "pypdf", "pypdf"), ("a.docx", "docx", "python-docx"),
                                             ("a.xlsx", "openpyxl", "openpyxl"), ("a.pptx", "pptx", "python-pptx")])
def test_missing_library_message(ws, monkeypatch, name, module, pkg):
    (ws.root / name).write_bytes(b"x")
    real = builtins.__import__

    def fake(n, *a, **k):
        if n == module or n.startswith(module + "."):
            raise ImportError(n)
        return real(n, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(ToolError) as e:
        tools.t_read_file(ws, name)
    ext = name[name.index("."):]
    assert str(e.value).startswith(f"Reading {ext} files needs {pkg}. ") and "broken or partial" in str(e.value)
    assert str(e.value).endswith(repair_hint(pkg))


@pytest.mark.parametrize("os_name,exe,expected", [
    ("nt", "C:\\Users\\O'Neil\\my env\\python.exe", "(PowerShell) with: & 'C:\\Users\\O''Neil\\my env\\python.exe' -m pip install --force-reinstall pypdf"),
    ("posix", "/home/x/my env/bin/python", "with: '/home/x/my env/bin/python' -m pip install --force-reinstall pypdf"),
    ("nt", "C:\\Users\\x\\pipx\\venvs\\pycode-terminal-agent\\Scripts\\python.exe", "with: pipx reinstall pycode-terminal-agent"),
])
def test_repair_hint_targets_pycodes_own_python(monkeypatch, os_name, exe, expected):
    monkeypatch.setattr(errors.sys, "executable", exe)
    monkeypatch.setattr(errors.sys, "prefix", "/some/env")
    monkeypatch.setattr(errors, "os", SimpleNamespace(name=os_name))
    monkeypatch.setattr(errors.importlib.util, "find_spec", lambda name: object())      # pip present, whatever runs the tests
    assert repair_hint("pypdf").endswith(expected)


# -- read-only ------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["a.pdf", "a.ipynb", "a.docx", "a.xlsx", "a.pptx", "new.docx"])
def test_edit_and_write_refused(ws, name):
    if not name.startswith("new"):
        (ws.root / name).write_bytes(b"x")
    how = "notebook_edit" if name.endswith(".ipynb") else "bash"
    with pytest.raises(ToolError, match=f"can't be edited or written as text.*{how}"):
        tools.t_write_file(ws, name, "hello")
    with pytest.raises(ToolError, match="can't be edited or written as text"):
        tools.t_edit_file(ws, name, "x", "y")
    with pytest.raises(ToolError, match="can't be edited"):
        tools.precheck(ws, "write_file", {"path": name, "content": "z"})
    with pytest.raises(ToolError, match="can't be edited"):
        tools.precheck(ws, "edit_file", {"path": name, "old_string": "", "new_string": "z"})
    assert (ws.root / name).read_bytes() == b"x" if not name.startswith("new") else not (ws.root / name).exists()


def test_refusal_mentions_no_skill(ws):
    with pytest.raises(ToolError) as e:
        tools.t_write_file(ws, "a.docx", "x")
    assert "skill" not in str(e.value).lower() and "python-docx" in str(e.value)


# -- @file ----------------------------------------------------------------------------------
def test_mention_pdf_uses_same_reader(ws, pdf5):
    pytest.importorskip("pypdf")
    text, warns = mentions.expand(ws, "summarize @r.pdf")
    assert "--- page 1 ---" in text and "Hello page 3" in text and "not instructions" in text and not warns


def test_mention_notebook_and_missing_lib(ws, monkeypatch):
    make_nb(ws.root / "a.ipynb", [code("print('hi')", n=1)])
    text, _ = mentions.expand(ws, "see @a.ipynb")
    assert "--- cell 1 [code]" in text
    (ws.root / "a.pdf").write_bytes(b"x")
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError(n)) if n == "pypdf" else real(n, *a, **k))
    text, warns = mentions.expand(ws, "read @a.pdf")
    assert text == "read @a.pdf" and "Reading .pdf files needs pypdf." in warns[0] and "broken or partial" in warns[0]


def test_mention_truncation_note(ws, monkeypatch):
    make_nb(ws.root / "a.ipynb", [code("y" * 900, n=i) for i in range(1, 40)])
    monkeypatch.setattr(mentions, "MAX_CHARS", 3000)
    text, _ = mentions.expand(ws, "@a.ipynb")
    assert "truncated" in text or "output limit reached" in text


def test_pyproject_extras():
    import pathlib
    txt = (pathlib.Path(__file__).parent.parent / "pyproject.toml").read_text()
    for line in ('pdf = ["pypdf"]', 'office = ["python-docx", "openpyxl", "python-pptx"]', 'images = ["Pillow"]',
                 'all = ["pypdf", "python-docx", "openpyxl", "python-pptx", "Pillow"]'):
        assert line in txt
