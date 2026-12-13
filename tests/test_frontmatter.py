from pycode import frontmatter as fm


def test_basic_fields_and_body():
    meta, body = fm.parse("---\ndescription: Review code\nmode: plan\nenabled: true\ncount: 3\nquoted: 'a: b'\n---\nBody line\n")
    assert meta == {"description": "Review code", "mode": "plan", "enabled": True, "count": 3, "quoted": "a: b"}
    assert body == "Body line\n"


def test_lists_inline_block_and_comma_strings():
    meta, _ = fm.parse("---\ntools: [read_file, grep]\nallowed-tools:\n  - Bash(git diff:*)\n  - Read\nplain: a, b\n---\nx")
    assert meta["tools"] == ["read_file", "grep"] and meta["allowed-tools"] == ["Bash(git diff:*)", "Read"]
    assert fm.as_list(meta["plain"]) == ["a", "b"] and fm.as_list(meta["tools"]) == ["read_file", "grep"]
    assert fm.as_list("") == [] and fm.as_list(None) == []


def test_folded_and_literal_blocks():
    meta, _ = fm.parse("---\ndescription: >\n  one\n  two\nnotes: |\n  a\n  b\n---\nx")
    assert meta["description"] == "one two" and meta["notes"] == "a\nb"


def test_keys_are_lowercased_and_unknown_kept():
    meta, _ = fm.parse("---\nArgument-Hint: [file]\nWeird_Key: 1\n---\nx")
    assert "argument-hint" in meta and meta["weird_key"] == 1


def test_crlf_and_bom():
    meta, body = fm.parse("\ufeff---\r\nname: x\r\ndescription: hi\r\n---\r\nline1\r\nline2\r\n")
    assert meta == {"name": "x", "description": "hi"} and body == "line1\nline2\n"


def test_not_on_first_line_means_no_frontmatter():
    text = "\n---\na: b\n---\nbody"
    assert fm.parse(text) == ({}, text)
    text = "intro\n---\na: b\n---\nbody"
    assert fm.parse(text) == ({}, text)


def test_unclosed_block_means_no_frontmatter():
    text = "---\na: b\nno closing line"
    assert fm.parse(text) == ({}, text)


def test_malformed_lines_are_ignored():
    meta, body = fm.parse("---\n???\n  indented junk\nok: yes\n---\nbody")
    assert meta == {"ok": True} and body == "body"


def test_empty_and_horizontal_rule_documents():
    assert fm.parse("") == ({}, "")
    assert fm.parse("# Title\n\n---\n\ntext")[0] == {}
