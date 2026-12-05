from pycode import mentions
from pycode import tools as T


def test_expands_file_and_marks_known(ws):
    (ws.root / "a.py").write_text("print(1)\nprint(2)\n")
    text, warns = mentions.expand(ws, "explain @a.py please")
    assert text.startswith("explain @a.py please")
    assert "--- a.py (2 lines) ---\nprint(1)\nprint(2)\n--- end a.py ---" in text
    assert warns == []
    # known => edit_file works without read_file
    assert T.t_edit_file(ws, "a.py", "print(1)", "print(3)") == "Edited a.py"


def test_quoted_path_with_spaces(ws):
    (ws.root / "my dir").mkdir()
    (ws.root / "my dir" / "n o.txt").write_text("hello")
    text, warns = mentions.expand(ws, 'read @"my dir/n o.txt" now')
    assert "--- my dir/n o.txt" in text and "hello" in text and not warns


def test_unknown_path_left_alone_with_warning(ws):
    text, warns = mentions.expand(ws, "see @missing/file.py")
    assert text == "see @missing/file.py"
    assert len(warns) == 1 and "no such file" in warns[0]


def test_non_path_tokens_are_ignored_silently(ws):
    for t in ("use @property here", "ask @alice", "mail bob@example.com", "x = a@b"):
        text, warns = mentions.expand(ws, t)
        assert text == t and warns == [], t


def test_trailing_punctuation_is_forgiven(ws):
    (ws.root / "a.py").write_text("x")
    text, warns = mentions.expand(ws, "look at (@a.py), and @a.py.")
    assert text.count("--- a.py") == 1      # same file twice -> inlined once
    assert not warns


def test_outside_project_is_refused(ws, tmp_path):
    (tmp_path / "secret.txt").write_text("nope")
    text, warns = mentions.expand(ws, "read @../secret.txt")
    assert "nope" not in text and warns and "outside the project" in warns[0]


def test_large_file_is_truncated_and_not_marked_known(ws):
    (ws.root / "big.txt").write_text("\n".join(f"line {i}" for i in range(5000)))
    text, warns = mentions.expand(ws, "@big.txt")
    assert "TRUNCATED" in text and "line 4999" not in text
    assert warns and "only the first" in warns[0]
    assert (ws.root / "big.txt") not in ws._known


def test_max_files(ws):
    names = [f"f{i}.txt" for i in range(7)]
    for n in names:
        (ws.root / n).write_text(n)
    text, warns = mentions.expand(ws, " ".join("@" + n for n in names))
    assert text.count("--- end ") == mentions.MAX_FILES
    assert any("only the first 5" in w for w in warns)


def test_binary_file_skipped(ws):
    (ws.root / "b.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x80\x81")   # NUL bytes, no BOM: binary
    text, warns = mentions.expand(ws, "@b.bin")
    assert text == "@b.bin" and warns and "binary?" in warns[0]


def test_directory_listing(ws):
    (ws.root / "src").mkdir()
    (ws.root / "src" / "m.py").write_text("")
    text, _ = mentions.expand(ws, "@src")
    assert "directory listing" in text and "m.py" in text


def test_agent_sends_expanded_message(agent, server, ws):
    (ws.root / "a.py").write_text("SECRET_MARKER = 1\n")
    server.script = [{"text": "ok"}]
    agent.run_turn("what is in @a.py?")
    sent = server.requests[0]["messages"][-1]["content"]
    assert "SECRET_MARKER = 1" in sent
    assert ws.checkpoints.turns == [] and agent.first_prompt == "what is in @a.py?"
