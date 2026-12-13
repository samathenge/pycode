"""Files that are not plain UTF-8 (PowerShell 5.1 UTF-16, Notepad UTF-8 BOM, cp1252) must be readable everywhere and
must keep their encoding and line endings when edited. Fixtures are built from explicit bytes, not platform defaults."""
import pytest

from pycode import config, memory, mentions, repl, textio
from pycode import tools as T
from pycode.agent import build_system_prompt
from pycode.errors import ToolError
from pycode.permissions import PermissionManager

TEXT = "héllo wörld £5 “quoted”\nsecond line needle\n"

# name -> (codec, BOM bytes, label fragment)
KINDS = {
    "utf16le": ("utf-16-le", b"\xff\xfe", "utf-16-le with BOM"),
    "utf16be": ("utf-16-be", b"\xfe\xff", "utf-16-be with BOM"),
    "utf32le": ("utf-32-le", b"\xff\xfe\x00\x00", "utf-32-le with BOM"),
    "utf32be": ("utf-32-be", b"\x00\x00\xfe\xff", "utf-32-be with BOM"),
    "utf8bom": ("utf-8", b"\xef\xbb\xbf", "utf-8 with BOM"),
    "cp1252": ("cp1252", b"", "cp1252"),
}
EOLS = {"lf": "\n", "crlf": "\r\n"}


def raw_bytes(kind, text=TEXT, eol="\n"):
    codec, bom, _ = KINDS[kind]
    return bom + text.replace("\n", eol).encode(codec)


@pytest.fixture(params=list(KINDS))
def kind(request):
    return request.param


@pytest.fixture(params=list(EOLS))
def eol(request):
    return EOLS[request.param]


def make(ws, kind, eol="\n", name="f.txt", text=TEXT):
    p = ws.root / name
    p.write_bytes(raw_bytes(kind, text, eol))
    return p


# -- reading ------------------------------------------------------------------------------------
def test_read_file_decodes_and_labels(ws, kind, eol):
    make(ws, kind, eol)
    out = T.t_read_file(ws, "f.txt")
    assert "héllo wörld £5 “quoted”" in out and "second line needle" in out
    assert "\r" not in out
    assert f"[file encoding: {KINDS[kind][2]}; it will be preserved when you edit]" in out.splitlines()[0]


def test_plain_utf8_has_no_note(ws):
    (ws.root / "f.txt").write_bytes(TEXT.encode("utf-8"))
    out = T.t_read_file(ws, "f.txt")
    assert "[file encoding" not in out and "héllo" in out


def test_textio_detects_each_kind(kind, eol):
    tf = textio.decode_bytes(raw_bytes(kind, eol=eol))
    assert tf[0].replace("\r\n", "\n") == TEXT and tf[1].label == KINDS[kind][2]


def test_empty_files(ws):
    (ws.root / "e0").write_bytes(b"")
    (ws.root / "e16").write_bytes(b"\xff\xfe")
    assert T.t_read_file(ws, "e0") == "[empty file]"
    assert "utf-16-le with BOM" in T.t_read_file(ws, "e16")
    T.t_write_file(ws, "e16", "hi\n")
    assert (ws.root / "e16").read_bytes() == b"\xff\xfe" + "hi\n".encode("utf-16-le")


def test_cp1252_undefined_byte_falls_back_to_latin1(ws):
    (ws.root / "f.txt").write_bytes(b"caf\xe9 \x81 end\n")          # 0x81 has no cp1252 mapping
    out = T.t_read_file(ws, "f.txt")
    assert "latin-1" in out.splitlines()[0] and "café" in out
    T.t_edit_file(ws, "f.txt", "end", "END")
    assert (ws.root / "f.txt").read_bytes() == b"caf\xe9 \x81 END\n"


# -- edit / write preserve the encoding and line endings -------------------------------------------------
def test_edit_roundtrip_keeps_everything_but_the_change(ws, kind, eol):
    p = make(ws, kind, eol)
    T.t_read_file(ws, "f.txt")
    T.t_edit_file(ws, "f.txt", "second line needle", "SECOND LINE £")
    expected = raw_bytes(kind, TEXT.replace("second line needle", "SECOND LINE £"), eol)
    assert p.read_bytes() == expected
    assert "SECOND LINE £" in T.t_read_file(ws, "f.txt")


def test_write_file_over_existing_keeps_encoding_and_eol(ws, kind, eol):
    p = make(ws, kind, eol)
    T.t_read_file(ws, "f.txt")
    T.t_write_file(ws, "f.txt", "new “text”\nline 2\n")
    assert p.read_bytes() == raw_bytes(kind, "new “text”\nline 2\n", eol)


def test_new_files_are_utf8_without_bom(ws):
    T.t_write_file(ws, "new.txt", "héllo\n")
    assert (ws.root / "new.txt").read_bytes() == "héllo\n".encode("utf-8")
    T.t_edit_file(ws, "made.txt", "", "ünï\n")
    assert (ws.root / "made.txt").read_bytes() == "ünï\n".encode("utf-8")


def test_unencodable_text_is_refused_and_nothing_is_written(ws):
    p = make(ws, "cp1252")
    before = p.read_bytes()
    T.t_read_file(ws, "f.txt")
    with pytest.raises(ToolError, match="cp1252.*can't represent.*'日'"):
        T.t_edit_file(ws, "f.txt", "second line needle", "日本語")
    with pytest.raises(ToolError, match="can't represent"):
        T.t_write_file(ws, "f.txt", "日本語\n")
    assert p.read_bytes() == before
    assert ws.checkpoints.turns == []                       # not even a checkpoint was taken


def test_precheck_refuses_before_asking_for_approval(ws):
    make(ws, "cp1252")
    T.t_read_file(ws, "f.txt")
    with pytest.raises(ToolError, match="can't represent"):
        T.precheck(ws, "edit_file", {"path": "f.txt", "old_string": "needle", "new_string": "→", "replace_all": False})


def test_wide_encodings_accept_any_character(ws):
    p = make(ws, "utf16le")
    T.t_read_file(ws, "f.txt")
    T.t_edit_file(ws, "f.txt", "needle", "日本語 😀")
    assert "日本語 😀" in T.t_read_file(ws, "f.txt")
    assert p.read_bytes().startswith(b"\xff\xfe")


def test_crlf_is_not_doubled_by_edits(ws):
    p = make(ws, "utf16le", "\r\n")
    T.t_read_file(ws, "f.txt")
    T.t_edit_file(ws, "f.txt", "héllo", "hello")
    assert b"\r\x00\r\x00" not in p.read_bytes() and p.read_bytes().count("\r\n".encode("utf-16-le")) == 2


# -- binary stays refused ---------------------------------------------------------------------------------
BINARY = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x01"


def test_binary_with_nul_bytes_is_refused(ws):
    (ws.root / "b.bin").write_bytes(BINARY)
    with pytest.raises(ToolError, match=r"binary\?"):
        T.t_read_file(ws, "b.bin")
    ws.mark_known(ws.root / "b.bin")                           # get past the read-before-write check
    with pytest.raises(ToolError, match=r"binary\?"):
        T.t_write_file(ws, "b.bin", "text")
    with pytest.raises(ToolError, match=r"binary\?"):
        T.t_edit_file(ws, "b.bin", "a", "b")


def test_utf16_without_bom_counts_as_binary(ws):
    (ws.root / "n.txt").write_bytes("hello".encode("utf-16-le"))
    with pytest.raises(ToolError, match=r"binary\?"):
        T.t_read_file(ws, "n.txt")


def test_bom_with_invalid_body_is_refused(ws):
    (ws.root / "x").write_bytes(b"\xff\xfe\x00")                   # odd length: not valid UTF-16
    with pytest.raises(ToolError, match=r"binary\?"):
        T.t_read_file(ws, "x")


# -- grep and @file ----------------------------------------------------------------------------------------
def test_grep_searches_every_text_encoding_and_skips_binary(ws):
    for k in KINDS:
        make(ws, k, name=f"{k}.txt")
    (ws.root / "b.bin").write_bytes(BINARY + b"needle")
    out = T.t_grep(ws, "needle")
    for k in KINDS:
        assert f"{k}.txt:2: second line needle" in out, k
    assert "b.bin" not in out
    assert f"cp1252.txt:1: héllo" in T.t_grep(ws, "héllo")


def test_mention_expands_each_encoding_and_marks_known(ws, kind, eol):
    p = make(ws, kind, eol)
    text, warns = mentions.expand(ws, "look at @f.txt")
    assert not warns and "héllo wörld £5 “quoted”" in text and f"file encoding: {KINDS[kind][2]}" in text
    T.t_edit_file(ws, "f.txt", "needle", "NEEDLE")               # known: no read_file needed
    assert p.read_bytes() == raw_bytes(kind, TEXT.replace("needle", "NEEDLE"), eol)


def test_mention_of_binary_is_refused(ws):
    (ws.root / "b.bin").write_bytes(BINARY)
    text, warns = mentions.expand(ws, "@b.bin")
    assert text == "@b.bin" and "binary?" in warns[0]


# -- /undo restores the bytes exactly -------------------------------------------------------------------------
def test_undo_restores_byte_identical_files(ws, kind, eol):
    p = make(ws, kind, eol)
    original = p.read_bytes()
    ws.checkpoints.begin_turn("edit it")
    T.t_read_file(ws, "f.txt")
    T.t_edit_file(ws, "f.txt", "needle", "changed")
    assert p.read_bytes() != original
    msgs, changed = ws.checkpoints.undo_last()
    assert p.read_bytes() == original and changed == [p]


# -- other readers of project text ---------------------------------------------------------------------------------
def test_memory_file_in_utf16_is_loaded_and_notes_keep_the_encoding(ws):
    p = ws.root / "PYCODE.md"
    p.write_bytes(b"\xff\xfe" + "use tabs é\r\n".encode("utf-16-le"))
    assert "use tabs é" in build_system_prompt(ws) and "\x00" not in build_system_prompt(ws)
    assert memory.append_note(p, "run pytest") is None
    assert p.read_bytes() == b"\xff\xfe" + "use tabs é\r\n- run pytest\r\n".encode("utf-16-le")


def test_memory_import_in_cp1252(ws):
    (ws.root / "style.md").write_bytes("naïve £ rule\n".encode("cp1252"))
    (ws.root / "PYCODE.md").write_text("@import style.md\n")
    assert "naïve £ rule" in memory.load(ws)[0][2]


def test_settings_json_with_bom_or_utf16_still_loads(ws, trust_project):
    (ws.root / ".pycode").mkdir()
    settings = ws.root / ".pycode" / "settings.json"
    body = '{"permissions": {"allow": ["bash(git status*)"]}}'
    settings.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
    trust_project(ws.root)                                   # project allow rules need the one-time trust
    assert PermissionManager(ws.root).check("bash", {"command": "git status"}) == "allow"
    settings.write_bytes(b"\xff\xfe" + body.encode("utf-16-le"))
    assert PermissionManager(ws.root).check("bash", {"command": "git status"}) == "allow"
    assert config.load_json(settings)["permissions"]["allow"] == ["bash(git status*)"]


# -- system prompt hint ---------------------------------------------------------------------------------------------
def test_powershell_prompt_hint(ws, monkeypatch):
    monkeypatch.setattr(ws.shell.spec, "name", "powershell")
    prompt = build_system_prompt(ws)
    assert "UTF-16" in prompt and "write_file" in prompt and "Set-Content -Encoding utf8" in prompt
    monkeypatch.setattr(ws.shell.spec, "name", "bash")
    assert "UTF-16" not in build_system_prompt(ws)


def test_agent_tool_call_reads_utf16_file(agent, server, ws):
    make(ws, "utf16le")
    server.script = [{"tool_calls": [{"name": "read_file", "args": {"path": "f.txt"}}]}, {"text": "ok"}]
    agent.run_turn("read it")
    tool = [m for m in server.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "héllo wörld" in tool and "utf-16-le with BOM" in tool
