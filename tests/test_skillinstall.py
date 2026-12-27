"""/skill install | update | remove. No network and no real GitHub: the fetcher / web.request are replaced, archives are built in memory."""
import hashlib
import io
import json
import os
import shutil
import stat
import types
import zipfile
from pathlib import Path

import pytest
from rich.console import Console

from pycode import config, repl, settings, skillinstall, skills, ui, web
from pycode.errors import ToolError

C1, C2 = "a" * 40, "b" * 40
SK = "---\ndescription: does things\n---\nBody v1\n"
GRANTING = "---\ndescription: risky\nallowed-tools: bash(echo*)\nmode: edits\n---\nRun scripts/run.py please\n"


# -- helpers --------------------------------------------------------------------------------------------------------------
def zbytes(entries, top="repo-main", special=None):
    """entries: {name: str|bytes}. special: {name: dict(mode=..., flag_bits=...)} for entries that need odd ZipInfo fields."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            full = (top + "/" if top else "") + name
            zi = zipfile.ZipInfo(full, (2020, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 3
            sp = (special or {}).get(name, {})
            zi.external_attr = (sp.get("mode", stat.S_IFREG | 0o644)) << 16
            zi.flag_bits |= sp.get("flag_bits", 0)
            z.writestr(zi, data)
    return buf.getvalue()


def swap(data, old, new):
    assert len(old) == len(new) and old in data
    return data.replace(old, new)


@pytest.fixture(autouse=True)
def trash(monkeypatch, tmp_path):
    """send2trash is never real here: the folder is moved to tmp/bin and what was in it is recorded."""
    import send2trash
    moved, binp = [], tmp_path / "bin"
    binp.mkdir()

    def fake(path):
        p = Path(path)
        moved.append((str(p), (p / "SKILL.md").read_text(encoding="utf-8") if (p / "SKILL.md").exists() else None))
        shutil.move(str(p), str(binp / f"{len(moved)}-{p.name}"))
    monkeypatch.setattr(send2trash, "send2trash", fake)
    return moved


@pytest.fixture
def fx(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    return types.SimpleNamespace(ws=types.SimpleNamespace(root=root), can_ask=True, mode="ask")


def answers(monkeypatch, *replies):
    seen, it = [], iter(replies)

    def inp(p="", *a, **k):
        seen.append(p)
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    monkeypatch.setattr(ui.console, "input", inp)
    return seen


def serve(monkeypatch, data, ref="main", commit=C1):
    calls = []

    def fake(owner, repo, ref_=None):
        calls.append((owner, repo, ref_))
        if isinstance(data, Exception):
            raise data
        return data, ref_ or ref, commit
    monkeypatch.setattr(skillinstall, "fetch_archive", fake)
    return calls


def run(fx, line):
    repl.handle_command(fx, "/skill " + line)


def out(capsys):
    return " ".join(capsys.readouterr().out.split())


def user_dir():
    return config.CONFIG_DIR / "skills"


def proj_dir(fx):
    return fx.ws.root / ".pycode" / "skills"


def found(fx):
    return skills.discover(fx.ws.root)[0]


def ref_digest(folder):
    folder = Path(folder)
    h = hashlib.sha256()
    h.update(b"SKILL.md\0" + (folder / "SKILL.md").read_bytes() + b"\0")
    for p in sorted((q for q in folder.rglob("*") if q.is_file() and q.name != "SKILL.md" and q.name != skills.MARKER),
                    key=lambda q: q.relative_to(folder).as_posix()):
        rel = p.relative_to(folder).as_posix()
        h.update(f"{rel}\0{p.stat().st_size}\0{hashlib.sha256(p.read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def one_skill(extra=None, md=SK, top="repo-main", path="skills/foo"):
    files = {f"{path}/SKILL.md": md}
    files.update({f"{path}/{k}": v for k, v in (extra or {}).items()})
    return zbytes(files, top)


# -- source parsing ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,owner,repo,path,ref", [
    ("owner/repo", "owner", "repo", "", None),
    ("owner/repo/path/to/skill-folder", "owner", "repo", "path/to/skill-folder", None),
    ("https://github.com/owner/repo", "owner", "repo", "", None),
    ("https://github.com/owner/repo.git", "owner", "repo", "", None),
    ("https://github.com/owner/repo/", "owner", "repo", "", None),
    ("github.com/owner/repo", "owner", "repo", "", None),
    ("https://github.com/owner/repo/tree/main/path/to/folder", "owner", "repo", "path/to/folder", "main"),
    ("https://github.com/owner/repo/tree/v1.2.0", "owner", "repo", "", "v1.2.0"),
    ("https://github.com/owner/repo/blob/main/skills/x/SKILL.md", "owner", "repo", "skills/x/SKILL.md", "main"),
    ("https://github.com/owner/repo/tree/main/a%20b", "owner", "repo", "a b", "main"),
])
def test_parse_github_forms(text, owner, repo, path, ref):
    s = skillinstall.parse_source(text)
    assert (s.kind, s.owner, s.repo, s.path, s.ref) == ("github", owner, repo, path, ref)


def test_parse_ref_option_and_slash_refs():
    assert skillinstall.parse_source("o/r/x", "v2").ref == "v2"
    s = skillinstall.parse_source("https://github.com/o/r/tree/feature/x/skills/a", "feature/x")
    assert (s.ref, s.path) == ("feature/x", "skills/a")
    with pytest.raises(skillinstall.InstallError, match="does not match"):
        skillinstall.parse_source("https://github.com/o/r/tree/main/a", "other")


@pytest.mark.parametrize("text", ["./my-skill", "../x", ".\\x", "/abs/path", "C:\\skills\\x", "c:/skills/x", "~/skills/x", "\\\\server\\share\\x", "."])
def test_parse_local_forms(text, tmp_path):
    s = skillinstall.parse_source(text, base=tmp_path)
    assert s.kind == "local" and s.local.is_absolute() or text.startswith(("C:", "c:", "\\\\", "/"))


@pytest.mark.parametrize("text", [
    "https://gitlab.com/o/r", "https://example.com/x/y", "http://github.com/o/r", "https://github.com.evil.com/o/r", "git@github.com:o/r.git",
    "https://user:pw@github.com/o/r", "https://github.com:8443/o/r", "https://github.com/o/r?x=1", "https://github.com/o", "https://github.com/o/r/issues/1",
    "ftp://github.com/o/r", "o", "", "   ", "o/r/../x", "o/r//x", "o/r/a\\b", "-o/r", "o/r/a:b", "o/r\x00", "o/..", "https://github.com/o/r/tree",
])
def test_parse_refuses_other_hosts_and_malformed_input(text):
    with pytest.raises(skillinstall.InstallError):
        skillinstall.parse_source(text)


def test_parse_refuses_bad_refs_and_ref_on_local(tmp_path):
    for bad in ("a..b", "-x", "a b", "x/", "/x", "a//b", "x.lock", "a@{b"):
        with pytest.raises(skillinstall.InstallError):
            skillinstall.parse_source("o/r", bad)
    with pytest.raises(skillinstall.InstallError, match="GitHub"):
        skillinstall.parse_source("./x", "main", base=tmp_path)


def test_other_host_message_is_clear(fx, capsys):
    run(fx, "install https://gitlab.com/o/r")
    assert "Only GitHub" in out(capsys) and not user_dir().exists()


# -- fetch URLs, host allowlist, token -----------------------------------------------------------------------------------------
class Net:
    def __init__(self):
        self.calls, self.routes = [], {}

    def __call__(self, method, url, headers=None, body=None, **kw):
        self.calls.append((method, url, dict(headers or {}), kw))
        r = self.routes.get(url)
        if isinstance(r, Exception):
            raise r
        return r or web.Response(404, "Not Found", {}, b"nope", False)


@pytest.fixture
def net(monkeypatch):
    n = Net()
    monkeypatch.setattr(web, "request", n)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    return n


def ok(body, headers=None, truncated=False):
    return web.Response(200, "OK", headers or {}, body, truncated)


API, COD = "https://api.github.com/repos/o/r", "https://codeload.github.com/o/r/zip/"


def test_fetch_default_branch_then_archive_then_commit(net):
    net.routes[API] = ok(json.dumps({"default_branch": "trunk"}).encode())
    net.routes[COD + "trunk"] = ok(b"ZIPDATA")
    net.routes[API + "/commits/trunk"] = ok(C1.encode())
    data, ref, commit = skillinstall.fetch_archive("o", "r")
    assert (data, ref, commit) == (b"ZIPDATA", "trunk", C1)
    assert [c[1] for c in net.calls] == [API, COD + "trunk", API + "/commits/trunk"]
    assert net.calls[0][2]["Accept"] == "application/vnd.github+json" and net.calls[2][2]["Accept"] == "application/vnd.github.sha"
    assert all(c[0] == "GET" for c in net.calls) and net.calls[1][3]["max_bytes"] == 20 * 1024 * 1024


def test_fetch_with_ref_skips_default_branch_and_sha_skips_commit_lookup(net):
    net.routes[COD + "v1.0"] = ok(b"Z")
    assert skillinstall.fetch_archive("o", "r", "v1.0")[1:] == ("v1.0", "unknown")          # commit lookup 404 -> unknown
    assert [c[1] for c in net.calls] == [COD + "v1.0", API + "/commits/v1.0"]
    net.calls.clear()
    sha = "c" * 40
    net.routes[COD + sha] = ok(b"Z")
    assert skillinstall.fetch_archive("o", "r", sha) == (b"Z", sha, sha)
    assert [c[1] for c in net.calls] == [COD + sha]
    net.calls.clear()
    net.routes[COD + "feature/x"] = ok(b"Z")
    skillinstall.fetch_archive("o", "r", "feature/x")
    assert net.calls[0][1] == COD + "feature/x"


@pytest.mark.parametrize("url", ["https://evil.example/x", "https://api.github.com.evil.com/x", "https://codeload.github.com@evil.com/x",
                                 "http://api.github.com/x", "https://github.com/o/r/archive/main.zip", "https://raw.githubusercontent.com/o/r/main/x"])
def test_only_the_two_github_hosts_are_contacted(net, url, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_SECRET1234")
    with pytest.raises(skillinstall.InstallError, match="api.github.com and codeload.github.com"):
        skillinstall._gh_get(url, "*/*", 100)
    assert net.calls == []


def test_token_is_sent_to_both_github_hosts_only(net, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_SECRET1234")
    net.routes[API] = ok(b'{"default_branch": "main"}')
    net.routes[COD + "main"] = ok(b"Z")
    skillinstall.fetch_archive("o", "r")
    assert {web.url_host(c[1]) for c in net.calls} == {"api.github.com", "codeload.github.com"}
    assert all(c[2].get("Authorization") == "Bearer ghp_SECRET1234" for c in net.calls)


def test_no_token_means_no_authorization_header_and_bad_tokens_are_ignored(net, monkeypatch):
    net.routes[COD + "main"] = ok(b"Z")
    skillinstall.fetch_archive("o", "r", "main")
    assert all("Authorization" not in c[2] for c in net.calls)
    net.calls.clear()
    monkeypatch.setenv("GITHUB_TOKEN", "tok\r\nX-Evil: 1")
    skillinstall.fetch_archive("o", "r", "main")
    assert all("Authorization" not in c[2] for c in net.calls)


def test_token_never_appears_in_output_errors_or_the_install_record(net, monkeypatch, fx, capsys):
    tok = "ghp_SECRET1234"
    monkeypatch.setenv("GITHUB_TOKEN", tok)
    net.routes[API.replace("/repos/o/r", "/repos/o/r")] = web.Response(404, "NF", {}, f"nope {tok}".encode(), False)
    run(fx, "install o/r")
    text = out(capsys)
    assert "Not found" in text and tok not in text
    net.routes[API] = ToolError(f"Could not connect to api.github.com: refused {tok}")
    run(fx, "install o/r")
    text = capsys.readouterr().out
    assert tok not in text
    # a successful install: the marker, the folder and everything printed are free of the token
    net.routes[API] = ok(b'{"default_branch": "main"}')
    net.routes[COD + "main"] = ok(one_skill())
    net.routes[API + "/commits/main"] = ok(C1.encode())
    answers(monkeypatch, "y")
    run(fx, "install o/r/skills/foo")
    text = capsys.readouterr().out
    assert tok not in text and (user_dir() / "foo" / "SKILL.md").exists()
    assert all(tok not in p.read_text(errors="ignore") for p in user_dir().rglob("*") if p.is_file())
    assert all(tok not in str(c[1]) for c in net.calls)


def test_github_error_messages(net, fx, capsys):
    cases = [(web.Response(404, "NF", {}, b"", False), "Not found"),
             (web.Response(403, "F", {"x-ratelimit-remaining": "0"}, b"", False), "rate limit"),
             (web.Response(429, "T", {}, b"", False), "rate limit"),
             (web.Response(403, "F", {}, b'{"message":"API rate limit exceeded"}', False), "rate limit"),
             (web.Response(403, "F", {}, b"denied", False), "refused access"),
             (web.Response(401, "U", {}, b"", False), "token"),
             (web.Response(301, "M", {}, b"", False), "redirected"),
             (web.Response(502, "B", {}, b"", False), "try again later")]
    for resp, word in cases:
        net.routes[COD + "main"] = resp
        run(fx, "install o/r --ref main")
        text = out(capsys)
        assert word in text, (word, text)
    assert not user_dir().exists()


def test_rate_limit_message_mentions_the_token(net, fx, capsys):
    net.routes[COD + "main"] = web.Response(403, "F", {"x-ratelimit-remaining": "0"}, b"", False)
    run(fx, "install o/r --ref main")
    assert "GITHUB_TOKEN" in out(capsys)


def test_offline_certificate_and_size_errors(net, fx, capsys):
    net.routes[COD + "main"] = ToolError("Could not resolve codeload.github.com: [Errno -2] Name or service not known")
    run(fx, "install o/r --ref main")
    assert "Could not reach GitHub" in out(capsys)
    net.routes[COD + "main"] = ToolError("The certificate chain for codeload.github.com could not be verified (self signed)")
    run(fx, "install o/r --ref main")
    assert "TLS / certificate problems" in out(capsys)
    net.routes[COD + "main"] = ok(b"x" * 10, truncated=True)
    run(fx, "install o/r --ref main")
    assert "larger than 20 MB" in out(capsys)
    net.routes[COD + "main"] = ok(b"<html>Not a zip</html>")
    run(fx, "install o/r --ref main")
    assert "not a zip" in out(capsys)
    assert not user_dir().exists()


# -- archive safety ----------------------------------------------------------------------------------------------------------
def opens(entries, special=None, top=""):
    return skillinstall.open_zip(zbytes(entries, top, special))


@pytest.mark.parametrize("name,why", [
    ("/abs/x.txt", "absolute"), ("C:/x.txt", "drive letter"), ("a.txt:stream", "NTFS stream"), ("../x.txt", "'..'"), ("a/../../x.txt", "'..'"),
    ("a/./x.txt", "'.'"), ("dir./x.txt", "dot or space"), ("x.txt ", "dot or space"), ("x.txt.", "dot or space"),
    ("CON", "device name"), ("dir/nul.txt", "device name"), ("a/COM1", "device name"), ("lpt3.md", "device name"),
    ("a" * 201, "longer than 200"), ("d/" + "b" * 200, "longer than 200"),
])
def test_unsafe_names_refuse_the_whole_archive(name, why):
    with pytest.raises(skillinstall.InstallError, match="refused") as e:
        opens({"fine/SKILL.md": "x", name: "y"})
    assert why in str(e.value)


def test_backslash_nul_and_control_characters_are_refused():
    data = zbytes({"fine/SKILL.md": "x", "a-b.txt": "y"}, "")
    with pytest.raises(skillinstall.InstallError, match="backslash"):
        skillinstall.open_zip(swap(data, b"a-b.txt", b"a\\b.txt"))
    with pytest.raises(skillinstall.InstallError, match="NUL, control"):
        skillinstall.open_zip(swap(data, b"a-b.txt", b"a\x00b.txt"))
    with pytest.raises(skillinstall.InstallError, match="NUL, control"):
        skillinstall.open_zip(swap(data, b"a-b.txt", b"a\x1bb.txt"))
    with pytest.raises(skillinstall.InstallError, match="NUL, control"):
        skillinstall.open_zip(zbytes({"a\u202eb.txt": "y"}, ""))              # a bidi override


def test_other_special_files_are_refused_and_links_are_only_recorded():
    tree = opens({"SKILL.md": "x", "link": "target"}, special={"link": {"mode": stat.S_IFLNK | 0o777}})
    assert tree.links == {"link"} and tree.names() == ["SKILL.md"]
    for mode, why in ((stat.S_IFCHR | 0o666, "not a plain file"), (stat.S_IFIFO | 0o666, "not a plain file")):
        with pytest.raises(skillinstall.InstallError, match="refused") as e:
            opens({"SKILL.md": "x", "link": "target"}, special={"link": {"mode": mode}})
        assert why in str(e.value)


LINK = {"mode": stat.S_IFLNK | 0o777}


@pytest.mark.parametrize("link", ["docs/latest", "skills/other", "skills/foobar", "AGENTS.md"])
def test_a_link_outside_the_skill_folder_is_ignored_and_never_extracted(link, tmp_path):
    tree = opens({"skills/foo/SKILL.md": "x", link: "../../etc/passwd"}, special={link: LINK}, top="repo-main")
    skillinstall.extract_skill(tree, "skills/foo", tmp_path / "out")
    assert [p.name for p in (tmp_path / "out").rglob("*")] == ["SKILL.md"]


@pytest.mark.parametrize("link", ["skills/foo/a.md", "skills/foo/sub/dir", "skills/foo/node_modules/x", "skills/foo", "skills"])
def test_a_link_in_or_above_the_skill_folder_is_refused(link, tmp_path):
    tree = opens({"skills/foo/SKILL.md": "x", link: "elsewhere"}, special={link: LINK}, top="repo-main")
    with pytest.raises(skillinstall.InstallError, match="symlink or junction"):
        skillinstall.extract_skill(tree, "skills/foo", tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("path, entries", [
    ("skills/foo", {"real/SKILL.md": "x", "skills/foo": "../real"}),                       # the folder is a link
    ("skills/foo/bar", {"real/bar/SKILL.md": "x", "skills/foo": "../real"}),               # a parent is a link
    ("skills/foo", {"skills/foo/a.md": "x", "skills/foo/SKILL.md": "../../SKILL.md"}),     # SKILL.md is a link
])
def test_a_requested_path_through_a_link_is_never_followed(path, entries):
    linked = "skills/foo/SKILL.md" if "skills/foo/SKILL.md" in entries else "skills/foo"
    tree = opens(entries, special={linked: LINK}, top="repo-main")
    with pytest.raises(skillinstall.InstallError, match="symlink or junction"):
        skillinstall.find_skills(tree, path, "repo")


@pytest.mark.parametrize("name, extra", [("../x", {}), ("A", {"a": "y"})])
def test_links_still_get_the_name_and_duplicate_checks(name, extra):
    with pytest.raises(skillinstall.InstallError, match="refused"):
        opens({"SKILL.md": "x", name: "t", **extra}, special={name: LINK})


def test_case_insensitive_duplicates_encrypted_and_empty_archives():
    with pytest.raises(skillinstall.InstallError, match="letter case"):
        opens({"SKILL.md": "x", "Readme.md": "a", "README.md": "b"})
    data = bytearray(zbytes({"SKILL.md": "x"}, ""))
    data[data.index(b"PK\x01\x02") + 8] |= 1                                  # the 'encrypted' bit in the central directory
    with pytest.raises(skillinstall.InstallError, match="encrypted"):
        skillinstall.open_zip(bytes(data))
    buf = io.BytesIO()
    zipfile.ZipFile(buf, "w").close()
    with pytest.raises(skillinstall.InstallError, match="no files"):
        skillinstall.open_zip(buf.getvalue())
    with pytest.raises(skillinstall.InstallError, match="not a zip"):
        skillinstall.open_zip(b"<html>rate limited</html>")


def test_zip_bomb_limits(monkeypatch):
    monkeypatch.setattr(skillinstall, "MAX_ENTRIES", 3)
    with pytest.raises(skillinstall.InstallError, match="more than 3 entries"):
        opens({f"f{i}": "x" for i in range(4)})
    monkeypatch.setattr(skillinstall, "MAX_ENTRIES", 20_000)
    monkeypatch.setattr(skillinstall, "MAX_ARCHIVE_BYTES", 100)
    with pytest.raises(skillinstall.InstallError, match="declares more than"):
        opens({"a": "x" * 80, "b": "y" * 80})
    monkeypatch.setattr(skillinstall, "MAX_ARCHIVE_BYTES", 200 * 1024 * 1024)
    with pytest.raises(skillinstall.InstallError, match="zip bomb"):
        opens({"SKILL.md": "x", "zeros.bin": b"\0" * (5 * 1024 * 1024)})


def test_declared_size_is_checked_against_the_bytes_actually_read(tmp_path):
    tree = opens({"a.txt": b"hello world " * 100})
    info = tree.files["a.txt"]
    real = info.file_size
    info.file_size = 10                                                     # the table claims less than the data holds
    with pytest.raises(skillinstall.InstallError, match="refused"):
        tree.copy("a.txt", tmp_path / "o1")
    info.file_size = real + 5000                                            # the table claims more than the data holds
    with pytest.raises(skillinstall.InstallError, match="less data"):
        tree.copy("a.txt", tmp_path / "o2")
    info.file_size = real
    tree.copy("a.txt", tmp_path / "ok")
    assert (tmp_path / "ok").read_bytes() == b"hello world " * 100


def test_per_file_size_cap_while_copying(tmp_path, monkeypatch):
    tree = opens({"a.txt": b"x" * 100})
    monkeypatch.setattr(skillinstall, "MAX_FILE_BYTES", 50)
    with pytest.raises(skillinstall.InstallError, match="more data"):
        tree.copy("a.txt", tmp_path / "o")


def test_a_benign_archive_opens():
    tree = opens({"README.md": "r", "skills/foo/SKILL.md": SK, "skills/foo/scripts/run.py": "print(1)", ".github/workflows/ci.yml": "x"})
    assert tree.names() == [".github/workflows/ci.yml", "README.md", "skills/foo/SKILL.md", "skills/foo/scripts/run.py"]


def test_top_level_folder_is_stripped_only_when_there_is_exactly_one():
    assert opens({"SKILL.md": "x", "a/b.txt": "y"}, top="repo-abc").names() == ["SKILL.md", "a/b.txt"]
    assert opens({"SKILL.md": "x", "a/b.txt": "y"}, top="").names() == ["SKILL.md", "a/b.txt"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("one/SKILL.md", "x")
        z.writestr("two/f.txt", "y")
        z.writestr("top.txt", "z")
    assert skillinstall.open_zip(buf.getvalue()).names() == ["one/SKILL.md", "top.txt", "two/f.txt"]


# -- install: staging, confirmation, nothing left behind ------------------------------------------------------------------------
def test_y_installs_and_everything_lands_in_the_skill_folder(fx, monkeypatch, capsys):
    calls = serve(monkeypatch, one_skill({"scripts/run.py": "print(1)"}))
    seen = answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    text = out(capsys)
    d = user_dir() / "foo"
    assert calls == [("owner", "repo", None)] and len(seen) == 1 and "y/N" in seen[0]
    assert (d / "SKILL.md").read_text() == SK and (d / "scripts" / "run.py").read_text() == "print(1)" and "Installed 'foo'" in text
    assert [p.name for p in user_dir().iterdir()] == ["foo"]                                # no staging left
    assert "foo" in found(fx) and found(fx)["foo"].scope == "user"


@pytest.mark.parametrize("reply", ["n", "N", "", "no", "yes please", "ok", "yy", "  "])
def test_anything_but_y_or_yes_installs_nothing_and_leaves_no_files(fx, monkeypatch, capsys, reply):
    serve(monkeypatch, one_skill())
    answers(monkeypatch, reply)
    run(fx, "install owner/repo/skills/foo")
    assert "Not installed" in out(capsys)
    assert not user_dir().exists() and not config.CONFIG_DIR.exists() or list(user_dir().iterdir()) == []
    answers(monkeypatch, reply)
    run(fx, "install owner/repo/skills/foo --project")
    assert not (fx.ws.root / ".pycode").exists()


def test_yes_and_capital_y_are_accepted(fx, monkeypatch):
    serve(monkeypatch, one_skill())
    answers(monkeypatch, "YES")
    run(fx, "install owner/repo/skills/foo")
    assert (user_dir() / "foo" / "SKILL.md").exists()


def test_end_of_input_and_no_terminal_mean_no(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill())
    answers(monkeypatch)                                                    # input raises EOFError
    run(fx, "install owner/repo/skills/foo")
    assert not user_dir().exists()
    seen = answers(monkeypatch, "y")
    fx.can_ask = False                                                      # -p / no terminal
    run(fx, "install owner/repo/skills/foo")
    assert seen == [] and "can't ask" in out(capsys) and not user_dir().exists()


def test_the_confirmation_appears_in_quiet_auto_mode_and_has_no_bypass(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill())
    fx.mode = "auto"
    ui.quiet = True
    seen = answers(monkeypatch, "n")
    run(fx, "install owner/repo/skills/foo")
    assert len(seen) == 1 and not user_dir().exists()
    for flag in ("--yes", "-y", "--force-yes"):
        seen = answers(monkeypatch, "n")
        run(fx, f"install owner/repo/skills/foo {flag}")
        t = out(capsys)
        assert seen == [] and ("Unknown option" in t or "exactly one source" in t)
    assert not user_dir().exists()
    seen = answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    assert len(seen) == 1 and (user_dir() / "foo").exists()


def test_staging_is_inside_the_destination_parent_and_removed_on_error(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill())
    seen_dirs = []

    def boom(tree, folder, dest):
        seen_dirs.append(Path(dest))
        assert Path(dest).parent.parent.parent == user_dir() and Path(dest).parent.parent.name.startswith(".staging-")
        (Path(dest).parent.parent / "junk.txt").write_text("x")
        raise skillinstall.InstallError("kaboom")
    monkeypatch.setattr(skillinstall, "extract_skill", boom)
    run(fx, "install owner/repo/skills/foo")
    assert seen_dirs and "kaboom" in out(capsys)
    assert not user_dir().exists()                                          # staging and the folders made for it are gone
    run(fx, "install owner/repo/skills/foo --project")
    assert not (fx.ws.root / ".pycode").exists()
    assert not list(fx.ws.root.glob(".staging-*")) and not list(fx.ws.root.rglob(".staging-*"))


def test_ctrl_c_anywhere_cleans_up(fx, monkeypatch, capsys):
    def interrupt(*a, **k):
        raise KeyboardInterrupt()
    serve(monkeypatch, one_skill())
    with monkeypatch.context() as m:
        m.setattr(skillinstall, "extract_skill", interrupt)
        run(fx, "install owner/repo/skills/foo")
    assert "Cancelled" in out(capsys) and not user_dir().exists()
    with monkeypatch.context() as m:
        m.setattr(ui.console, "input", interrupt)                           # at the prompt
        run(fx, "install owner/repo/skills/foo")
    assert "Cancelled" in out(capsys) and not user_dir().exists()
    monkeypatch.setattr(skillinstall, "fetch_archive", interrupt)           # during the download
    run(fx, "install owner/repo/skills/foo")
    assert "Cancelled" in out(capsys) and not user_dir().exists()


def test_existing_skills_folder_keeps_only_what_was_there(fx, monkeypatch):
    other = user_dir() / "other"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text(SK)
    serve(monkeypatch, one_skill())
    answers(monkeypatch, "n")
    run(fx, "install owner/repo/skills/foo")
    assert [p.name for p in user_dir().iterdir()] == ["other"]


def test_project_scope_destination(fx, monkeypatch):
    serve(monkeypatch, one_skill())
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo --project")
    assert (proj_dir(fx) / "foo" / "SKILL.md").exists() and not (user_dir() / "foo").exists()
    assert found(fx)["foo"].scope == "project"


def test_project_destination_must_stay_inside_the_project(fx, monkeypatch, capsys, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (fx.ws.root / ".pycode").mkdir()
    try:
        os.symlink(outside, fx.ws.root / ".pycode" / "skills", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    serve(monkeypatch, one_skill())
    seen = answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo --project")
    assert "outside" in out(capsys) and seen == [] and not list(outside.iterdir())


# -- finding skills and multi-skill selection ------------------------------------------------------------------------------------
def multi():
    return zbytes({"skills/a/SKILL.md": "---\ndescription: alpha\n---\nA", "skills/b/SKILL.md": "---\ndescription: beta\n---\nB",
                   "tools/c/SKILL.md": "---\ndescription: gamma\n---\nC", "x/y/z/w/v/SKILL.md": "too deep", "README.md": "r"})


def installed():
    return sorted(p.name for p in user_dir().iterdir()) if user_dir().exists() else []


@pytest.mark.parametrize("reply,confirms,expect", [
    ("2", ["y"], ["b"]), ("1 3", ["y", "y"], ["a", "c"]), ("1,3", ["y", "n"], ["a"]), ("all", ["y", "y", "y"], ["a", "b", "c"]),
    ("ALL", ["y", "n", "y"], ["a", "c"]), ("banana", [], []), ("9", [], []), ("0", [], []), ("1 banana", [], []), ("", [], []),
])
def test_multi_skill_selection(fx, monkeypatch, capsys, reply, confirms, expect):
    serve(monkeypatch, multi())
    seen = answers(monkeypatch, reply, *confirms)
    run(fx, "install owner/repo")
    text = out(capsys)
    assert "Found 3 skills" in text and "alpha" in text and "gamma" in text and "too deep" not in text
    assert installed() == expect
    assert len(seen) == 1 + len(confirms) or not expect


def test_multi_skill_cancel_without_terminal_or_input(fx, monkeypatch):
    serve(monkeypatch, multi())
    answers(monkeypatch)
    run(fx, "install owner/repo")
    fx.can_ask = False
    seen = answers(monkeypatch, "all")
    run(fx, "install owner/repo")
    assert seen == [] and installed() == []


def test_repeat_review_per_skill_and_pass_a_path_for_one(fx, monkeypatch, capsys):
    serve(monkeypatch, multi())
    answers(monkeypatch, "all", "y", "y", "y")
    run(fx, "install owner/repo")
    assert text_count(capsys, "Review: skill") == 3
    shutil.rmtree(user_dir())
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/tools/c")
    assert installed() == ["c"]
    shutil.rmtree(user_dir())
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/tools/c/SKILL.md")                          # naming the SKILL.md itself is fine
    assert installed() == ["c"]


def text_count(capsys, needle):
    return capsys.readouterr().out.count(needle)


def test_no_skill_found_and_folder_without_skill_md(fx, monkeypatch, capsys):
    serve(monkeypatch, zbytes({"README.md": "r", "a/b.txt": "x"}))
    run(fx, "install owner/repo")
    assert "No SKILL.md found" in out(capsys)
    run(fx, "install owner/repo/a")
    assert "has no SKILL.md" in out(capsys) and not user_dir().exists()


def test_a_root_level_skill_uses_the_repo_name(fx, monkeypatch):
    serve(monkeypatch, zbytes({"SKILL.md": SK, "notes.md": "n"}))
    answers(monkeypatch, "y")
    run(fx, "install owner/my-tool")
    assert installed() == ["my-tool"]


# -- names, collisions, --force --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["bad name", "con", "NUL", "a/b", "a\\b", "x:y", "x.", "a<b", ".hidden", "anthropic-skills", "synced", "a*b"])
def test_invalid_names_are_refused(fx, monkeypatch, capsys, name):
    serve(monkeypatch, one_skill())
    seen = answers(monkeypatch, "y")
    run(fx, f'install owner/repo/skills/foo --name "{name}"')
    assert "not a usable skill name" in out(capsys) and seen == [] and not user_dir().exists()


def test_name_option_renames_and_needs_a_single_skill(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill())
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo --name=mine")
    assert installed() == ["mine"]
    serve(monkeypatch, multi())
    answers(monkeypatch, "all")
    run(fx, "install owner/repo --name x")
    assert "one skill at a time" in out(capsys)


def test_a_skill_whose_frontmatter_name_is_invalid_is_refused(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill(md="---\nname: con\ndescription: d\n---\nB"))
    seen = answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    assert "not allowed" in out(capsys) and seen == [] and not user_dir().exists()


def test_existing_destination_is_refused_unless_force_and_force_trashes_the_old_one(fx, monkeypatch, capsys, trash):
    serve(monkeypatch, one_skill(md="---\ndescription: v1\n---\nOLD"))
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    capsys.readouterr()
    serve(monkeypatch, one_skill(md="---\ndescription: v2\n---\nNEW"))
    seen = answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    assert "already installed" in out(capsys) and seen == []
    assert "OLD" in (user_dir() / "foo" / "SKILL.md").read_text() and trash == []
    seen = answers(monkeypatch, "n")                                        # --force, but the user says no: the old one stays
    run(fx, "install owner/repo/skills/foo --force")
    assert "OLD" in (user_dir() / "foo" / "SKILL.md").read_text() and trash == []
    seen = answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo --force")
    assert "NEW" in (user_dir() / "foo" / "SKILL.md").read_text()
    assert len(trash) == 1 and "OLD" in trash[0][1] and Path(trash[0][0]).name == "foo"
    assert [p.name for p in user_dir().iterdir()] == ["foo"]


def test_two_chosen_skills_with_the_same_folder_name_are_refused(fx, monkeypatch, capsys):
    serve(monkeypatch, zbytes({"a/x/SKILL.md": SK, "b/x/SKILL.md": SK}))
    answers(monkeypatch, "all")
    run(fx, "install owner/repo")
    assert "same name" in out(capsys) and not user_dir().exists()


# -- the review screen ------------------------------------------------------------------------------------------------------------
def test_review_screen_contents(fx, monkeypatch, capsys):
    body = "\n".join(f"line {i}" for i in range(1, 61))
    md = f"---\ndescription: risky thing\nallowed-tools: bash(echo*)\nmode: edits\n---\nUse scripts/run.py\n{body}\n"
    serve(monkeypatch, one_skill({"scripts/run.py": "print(1)", "setup.ps1": "x", "data/t.txt": "t", "tool.exe": "MZ"}, md=md), commit=C2)
    answers(monkeypatch, "n")
    run(fx, "install owner/repo/skills/foo --ref main")
    text = out(capsys)
    for want in ("Review: skill 'foo'", "owner/repo", "ref main", "commit " + C2[:12], "user scope", str(user_dir() / "foo"), "risky thing",
                 "GRANTS", "allowed-tools: bash(echo*)", "mode: edits", "SKILL.md", "scripts/run.py", "setup.ps1", "data/t.txt",
                 "Code or executables: scripts/run.py, setup.ps1, tool.exe", "refers to files in its folder: yes",
                 "first 40 lines of SKILL.md", "line 30", "Nothing is run by installing"):
        assert want in text, want
    assert "line 40" not in text and "more lines" in text                   # only the first 40 lines of the file are shown


def test_review_screen_without_grants_or_code(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill({"notes.md": "n"}), commit="unknown")
    answers(monkeypatch, "n")
    run(fx, "install owner/repo/skills/foo")
    text = out(capsys)
    assert "Grants: none" in text and "GRANTS" not in text and "Code or executables: none found" in text and "commit unknown" in text
    assert "refers to files in its folder: no" in text


def test_grants_are_highlighted(fx, monkeypatch):
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=True, color_system="standard", width=200, highlight=False)
    monkeypatch.setattr(ui, "console", con)
    serve(monkeypatch, one_skill(md=GRANTING))
    monkeypatch.setattr(con, "input", lambda *a, **k: "n")
    run(fx, "install owner/repo/skills/foo")
    lines = buf.getvalue().splitlines()
    g = [l for l in lines if "GRANTS" in l][0]
    assert "\x1b[1;33m" in g and any("\x1b[1;33m" in l and "allowed-tools" in l for l in lines) and any("\x1b[1;33m" in l and "mode: edits" in l for l in lines)


def test_review_neutralises_markup_and_terminal_escapes(fx, monkeypatch, capsys):
    md = "---\ndescription: \"[bold red]hi[/] \x1b[2J gone\"\n---\n[link=http://evil]click[/link] \x1b]0;title\x07\n"
    serve(monkeypatch, one_skill(md=md))
    answers(monkeypatch, "n")
    run(fx, "install owner/repo/skills/foo")
    raw = capsys.readouterr().out
    assert "\x1b" not in raw and "[bold red]hi[/]" in raw and "[link=http://evil]" in raw


def test_skipped_folders_and_reserved_marker_name(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill({".git/config": "x", "node_modules/a/b.js": "x", "scripts/__pycache__/m.pyc": "x", "ok.txt": "k"}))
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    d = user_dir() / "foo"
    assert (d / "ok.txt").exists() and not (d / ".git").exists() and not (d / "node_modules").exists() and not (d / "scripts").exists()
    shutil.rmtree(user_dir())
    serve(monkeypatch, one_skill({skills.MARKER: "{}"}))
    seen = answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    assert "reserves" in out(capsys) and seen == []


def test_limits_on_files_depth_size_and_path_length(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill({f"f{i}.txt": "x" for i in range(105)}))
    run(fx, "install owner/repo/skills/foo")
    assert "only installs skills of up to" in out(capsys)
    serve(monkeypatch, one_skill({"a/b/c/d/e/f.txt": "x"}))
    run(fx, "install owner/repo/skills/foo")
    assert "nested more than" in out(capsys)
    monkeypatch.setattr(skillinstall, "MAX_FILE_BYTES", 10)
    serve(monkeypatch, one_skill({"big.bin": "x" * 50}))
    run(fx, "install owner/repo/skills/foo")
    assert "larger than" in out(capsys)
    monkeypatch.setattr(skillinstall, "MAX_FILE_BYTES", 5 * 1024 * 1024)
    monkeypatch.setattr(skillinstall, "MAX_SKILL_TOTAL", 40)
    serve(monkeypatch, one_skill({"a.bin": "x" * 30, "b.bin": "y" * 30}))
    run(fx, "install owner/repo/skills/foo")
    assert "more than" in out(capsys)
    monkeypatch.setattr(skillinstall, "MAX_SKILL_TOTAL", 15 * 1024 * 1024)
    deep = "/".join(["d" * 42] * 4) + "/f.txt"
    serve(monkeypatch, one_skill({deep: "x"}))
    run(fx, "install owner/repo/skills/foo")
    assert "260" in out(capsys)
    assert not user_dir().exists()


def test_invalid_skill_md_is_refused(fx, monkeypatch, capsys):
    for md, word in (("---\ndescription: never closed\nbody", "never closed"), ("\n".join(str(i * 7919) for i in range(30000)), "larger than"), ("a\x00b", "binary")):
        serve(monkeypatch, one_skill(md=md))
        seen = answers(monkeypatch, "y")
        run(fx, "install owner/repo/skills/foo")
        assert word in out(capsys) and seen == []
    assert not user_dir().exists()


# -- install record, digest, listings -----------------------------------------------------------------------------------------------
def test_marker_is_written_and_excluded_from_digest_files_and_listings(fx, monkeypatch):
    serve(monkeypatch, one_skill({"scripts/run.py": "print(1)"}), commit=C2)
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    d = user_dir() / "foo"
    rec = json.loads((d / skills.MARKER).read_text())
    assert set(rec) == {"source", "repo", "ref", "commit", "installed_at", "digest"}
    assert (rec["source"], rec["repo"], rec["ref"], rec["commit"]) == ("owner/repo/skills/foo", "owner/repo", "main", C2)
    s = found(fx)["foo"]
    files, _ = skills.supporting_files(s)
    assert [f.rel for f in files] == ["scripts/run.py"] and skills.digest(s) == rec["digest"] == ref_digest(d)
    assert skills.MARKER not in skills.describe_files(files, False) and skills.MARKER not in skills.loaded_text(s, "")


def test_digests_of_skills_without_the_marker_are_unchanged(fx):
    d = skills_dir_skill(fx, "plain", {"a.txt": "a", "sub/b.txt": "bb"})
    s = found(fx)["plain"]
    assert skills.digest(s) == ref_digest(d)
    before = skills.digest(s)
    (d / skills.MARKER).write_text("{}")                                    # adding the marker does not change the digest
    assert skills.digest(found(fx)["plain"]) == before
    sub = d / "sub" / skills.MARKER                                         # only the one at the folder root is the record
    sub.write_text("x")
    assert skills.digest(found(fx)["plain"]) != before and "sub/" + skills.MARKER in [f.rel for f in skills.supporting_files(found(fx)["plain"])[0]]


def skills_dir_skill(fx, name, files=None, md=SK, scope="user"):
    base = user_dir() if scope == "user" else proj_dir(fx)
    d = base / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(md)
    for rel, data in (files or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(data)
    return d


def test_skills_listing_shows_the_origin(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill(), commit=C2)
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    capsys.readouterr()
    skills_dir_skill(fx, "plain")
    repl.handle_command(fx, "/skills")
    text = out(capsys)
    assert "installed from owner/repo@" + C2[:7] in text and text.count("installed from") == 1
    repl.handle_command(fx, "/skills foo")
    assert "Origin: installed from owner/repo@" + C2[:7] in out(capsys)
    repl.handle_command(fx, "/skills plain")
    assert "Origin" not in out(capsys)


# -- third-party rule -------------------------------------------------------------------------------------------------------------
def make_third_party(fx, name="tp", md=GRANTING, files=None, scope="user"):
    d = skills_dir_skill(fx, name, {"scripts/run.py": "print(1)", **(files or {})}, md, scope)
    (d / skills.MARKER).write_text(json.dumps({"source": "o/r", "repo": "o/r", "ref": "main", "commit": C1, "installed_at": "x", "digest": ""}))
    return d


def test_marker_makes_a_user_skill_with_grants_ask_on_first_load_and_after_an_edit(fx, monkeypatch):
    d = make_third_party(fx)
    s = found(fx)["tp"]
    assert skills.is_third_party(s) and skills.needs_trust(s) and "disabled by trust" in skills.state_of(fx.ws.root, s)
    seen = answers(monkeypatch, "a")
    assert skills.authorize(fx, s) == (True, "") and len(seen) == 1
    seen = answers(monkeypatch)
    assert skills.authorize(fx, found(fx)["tp"]) == (True, "") and seen == []           # trusted for this exact content
    (d / "scripts" / "run.py").write_text("print('changed')")
    seen = answers(monkeypatch, "n")
    ok_, reason = skills.authorize(fx, found(fx)["tp"])
    assert not ok_ and len(seen) == 1 and "not approved" in reason


def test_user_skill_without_the_marker_still_loads_without_asking(fx, monkeypatch):
    skills_dir_skill(fx, "mine", {"scripts/run.py": "x"}, GRANTING)
    s = found(fx)["mine"]
    seen = answers(monkeypatch)
    assert not skills.is_third_party(s) and not skills.needs_trust(s) and skills.authorize(fx, s) == (True, "") and seen == []


def test_third_party_skill_with_only_skill_md_and_no_grants_loads_silently(fx, monkeypatch):
    make_third_party(fx, "quiet", md=SK, files=None)
    shutil.rmtree(user_dir() / "quiet" / "scripts")
    s = found(fx)["quiet"]
    seen = answers(monkeypatch)
    assert skills.is_third_party(s) and not skills.needs_trust(s) and skills.authorize(fx, s) == (True, "") and seen == []


def test_third_party_skill_whose_text_points_at_a_script_asks(fx, monkeypatch):
    make_third_party(fx, "pointer", md="---\ndescription: d\n---\nRun scripts/run.py now")
    seen = answers(monkeypatch, "n")
    assert skills.authorize(fx, found(fx)["pointer"])[0] is False and len(seen) == 1


def test_project_scope_third_party_works_the_same(fx, monkeypatch):
    make_third_party(fx, "pp", scope="project")
    seen = answers(monkeypatch, "y")
    assert skills.authorize(fx, found(fx)["pp"]) == (True, "") and len(seen) == 1


def test_the_prompt_for_a_downloaded_skill_names_its_origin(fx, monkeypatch, capsys):
    make_third_party(fx)
    answers(monkeypatch, "n")
    skills.authorize(fx, found(fx)["tp"])
    text = out(capsys)
    assert "downloaded by /skill install" in text and "installed from o/r@" + C1[:7] in text and "bash(echo*)" in text


def test_reviewed_grants_are_trusted_so_the_user_is_not_asked_twice(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill({"scripts/run.py": "print(1)"}, md=GRANTING))
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    assert "without asking again" in out(capsys)
    s = found(fx)["foo"]
    seen = answers(monkeypatch)
    assert skills.needs_trust(s) and skills.is_trusted(fx.ws.root, s, skills.digest(s)) and skills.authorize(fx, s) == (True, "") and seen == []
    assert "disabled by trust" not in skills.state_of(fx.ws.root, s)
    (user_dir() / "foo" / "scripts" / "run.py").write_text("changed")                  # an edit after the review asks again
    seen = answers(monkeypatch, "n")
    assert skills.authorize(fx, found(fx)["foo"])[0] is False and len(seen) == 1


def test_declining_the_review_records_no_trust_and_a_skill_without_grants_records_none(fx, monkeypatch):
    serve(monkeypatch, one_skill(md=GRANTING, extra={"scripts/run.py": "x"}))
    answers(monkeypatch, "n")
    run(fx, "install owner/repo/skills/foo")
    assert config.load_config().get("trusted_projects") is None
    serve(monkeypatch, one_skill())
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    assert config.load_config().get("trusted_projects") is None


def test_the_load_prompt_for_the_model_tool_uses_the_same_rule(fx, monkeypatch):
    make_third_party(fx)
    answers(monkeypatch, "n")
    res = skills.load_for_model(types.SimpleNamespace(ws=fx.ws, can_ask=True, mode="ask"), {"name": "tp"})
    assert res.startswith("Error:") and "not approved" in res


# -- update --------------------------------------------------------------------------------------------------------------------------
V1 = {"skills/foo/SKILL.md": "---\ndescription: v1\n---\nBody v1\nuse scripts/run.py\n", "skills/foo/scripts/run.py": "print(1)", "skills/foo/old.txt": "old"}
V2 = {"skills/foo/SKILL.md": "---\ndescription: v2\n---\nBody v2\nuse scripts/run.py\n", "skills/foo/scripts/run.py": "print(2)", "skills/foo/new.txt": "new"}


def install_v1(fx, monkeypatch, files=None, commit=C1):
    serve(monkeypatch, zbytes(files or V1), commit=commit)
    answers(monkeypatch, "y")
    run(fx, "install owner/repo/skills/foo")
    assert (user_dir() / "foo" / "SKILL.md").exists()


def test_update_already_up_to_date(fx, monkeypatch, capsys):
    install_v1(fx, monkeypatch)
    capsys.readouterr()
    serve(monkeypatch, zbytes(V1), commit=C2)
    seen = answers(monkeypatch)
    run(fx, "update foo")
    assert "already up to date" in out(capsys) and seen == []


def test_update_changed_shows_a_summary_and_applies_after_y(fx, monkeypatch, capsys, trash):
    install_v1(fx, monkeypatch)
    old_marker = json.loads((user_dir() / "foo" / skills.MARKER).read_text())
    capsys.readouterr()
    calls = serve(monkeypatch, zbytes(V2), commit=C2)
    seen = answers(monkeypatch, "y")
    run(fx, "update foo")
    text = capsys.readouterr().out
    flat = " ".join(text.split())
    assert calls == [("owner", "repo", "main")]                              # the recorded ref is fetched again
    for want in ("+ added    new.txt", "- removed  old.txt", "~ changed  scripts/run.py", "~ changed  SKILL.md", "SKILL.md diff", "-Body v1", "+Body v2"):
        assert want in text, want
    assert "Apply this update?" in seen[0] and "y/N" in seen[0] and "Updated 'foo'" in flat
    d = user_dir() / "foo"
    assert (d / "new.txt").exists() and not (d / "old.txt").exists() and "Body v2" in (d / "SKILL.md").read_text()
    rec = json.loads((d / skills.MARKER).read_text())
    assert rec["commit"] == C2 and rec["digest"] == ref_digest(d) != old_marker["digest"] and rec["source"] == old_marker["source"]
    assert len(trash) == 1 and "Body v1" in trash[0][1] and Path(trash[0][0]).name == "foo"
    assert [p.name for p in user_dir().iterdir()] == ["foo"]


def test_update_declined_changes_nothing(fx, monkeypatch, capsys, trash):
    install_v1(fx, monkeypatch)
    before = ref_digest(user_dir() / "foo")
    serve(monkeypatch, zbytes(V2), commit=C2)
    answers(monkeypatch, "n")
    run(fx, "update foo")
    assert "unchanged" in out(capsys) and ref_digest(user_dir() / "foo") == before and trash == []
    fx.can_ask = False
    answers(monkeypatch, "y")
    run(fx, "update foo")
    assert ref_digest(user_dir() / "foo") == before


def test_update_diff_is_clipped_to_80_lines(fx, monkeypatch, capsys):
    install_v1(fx, monkeypatch)
    big = dict(V2)
    big["skills/foo/SKILL.md"] = "---\ndescription: v2\n---\n" + "\n".join(f"new line {i}" for i in range(300))
    capsys.readouterr()
    serve(monkeypatch, zbytes(big))
    answers(monkeypatch, "n")
    run(fx, "update foo")
    text = capsys.readouterr().out
    assert text.count("+new line") <= 80 and "more diff lines" in text


def test_update_highlights_grants_that_changed_and_a_failed_update_keeps_the_old_skill(fx, monkeypatch, capsys, trash):
    install_v1(fx, monkeypatch)
    v3 = dict(V2)
    v3["skills/foo/SKILL.md"] = GRANTING
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=True, color_system="standard", width=200, highlight=False)
    monkeypatch.setattr(ui, "console", con)
    monkeypatch.setattr(con, "input", lambda *a, **k: "y")
    serve(monkeypatch, zbytes(v3), commit=C2)
    monkeypatch.setattr(skillinstall, "_trash", lambda p: (_ for _ in ()).throw(skillinstall.InstallError("no trash here")))
    before = ref_digest(user_dir() / "foo")
    run(fx, "update foo")
    lines = buf.getvalue().splitlines()
    assert any("GRANTS CHANGED" in l and "\x1b[1;33m" in l for l in lines) and any("allowed-tools" in l and "bash(echo*)" in l and "\x1b[1;33m" in l for l in lines)
    assert "no trash here" in buf.getvalue()
    d = user_dir() / "foo"
    assert ref_digest(d) == before and "Body v1" in (d / "SKILL.md").read_text()                # rolled back
    assert [p.name for p in user_dir().iterdir()] == ["foo"] and json.loads((d / skills.MARKER).read_text())["commit"] == C1


@pytest.mark.parametrize("bad", ["fetch", "notzip", "unsafe", "missing"])
def test_failed_updates_leave_the_old_skill_untouched(fx, monkeypatch, capsys, bad):
    install_v1(fx, monkeypatch)
    before = ref_digest(user_dir() / "foo")
    if bad == "fetch":
        serve(monkeypatch, skillinstall.InstallError("offline"))
    elif bad == "notzip":
        serve(monkeypatch, b"<html>")
    elif bad == "unsafe":
        serve(monkeypatch, zbytes({**V2, "../evil.txt": "x"}, ""))
    else:
        serve(monkeypatch, zbytes({"skills/other/SKILL.md": SK}))
    seen = answers(monkeypatch, "y")
    run(fx, "update foo")
    assert ref_digest(user_dir() / "foo") == before and seen == [] and [p.name for p in user_dir().iterdir()] == ["foo"]
    capsys.readouterr()


def test_update_keeps_trust_only_when_the_grants_did_not_grow(fx, monkeypatch):
    base = "---\ndescription: d\nallowed-tools: bash(echo*)\n---\nuse scripts/run.py v1\n"
    files = {"skills/foo/SKILL.md": base, "skills/foo/scripts/run.py": "1"}
    install_v1(fx, monkeypatch, files)
    seen = answers(monkeypatch)
    assert skills.authorize(fx, found(fx)["foo"]) == (True, "") and seen == []
    same = {"skills/foo/SKILL.md": base.replace("v1", "v2"), "skills/foo/scripts/run.py": "2"}          # content changes, grants identical
    serve(monkeypatch, zbytes(same), commit=C2)
    answers(monkeypatch, "y")
    run(fx, "update foo")
    seen = answers(monkeypatch)
    assert "v2" in (user_dir() / "foo" / "SKILL.md").read_text() and skills.authorize(fx, found(fx)["foo"]) == (True, "") and seen == []
    grew = {"skills/foo/SKILL.md": base.replace("bash(echo*)", "bash(echo*), bash(git push*)"), "skills/foo/scripts/run.py": "2"}
    serve(monkeypatch, zbytes(grew), commit=C1)
    answers(monkeypatch, "y")
    run(fx, "update foo")
    seen = answers(monkeypatch, "n")
    assert "git push" in (user_dir() / "foo" / "SKILL.md").read_text() and skills.authorize(fx, found(fx)["foo"])[0] is False and len(seen) == 1


def test_update_does_not_trust_what_was_never_trusted(fx, monkeypatch):
    base = "---\ndescription: d\nallowed-tools: bash(echo*)\n---\nuse scripts/run.py v1\n"
    install_v1(fx, monkeypatch, {"skills/foo/SKILL.md": base, "skills/foo/scripts/run.py": "1"})
    cfg = config.load_config()
    cfg.pop("trusted_projects")
    config.write_config(cfg)                                                # the user had not trusted it for this project
    serve(monkeypatch, zbytes({"skills/foo/SKILL.md": base.replace("v1", "v2"), "skills/foo/scripts/run.py": "2"}), commit=C2)
    answers(monkeypatch, "y")
    run(fx, "update foo")
    seen = answers(monkeypatch, "n")
    assert skills.authorize(fx, found(fx)["foo"])[0] is False and len(seen) == 1


def test_update_notes_local_edits_and_refuses_what_was_not_installed(fx, monkeypatch, capsys):
    install_v1(fx, monkeypatch)
    (user_dir() / "foo" / "old.txt").write_text("my edit")
    capsys.readouterr()
    serve(monkeypatch, zbytes(V1), commit=C2)
    answers(monkeypatch, "y")
    run(fx, "update foo")
    assert "edited after it was installed" in out(capsys) and (user_dir() / "foo" / "old.txt").read_text() == "old"
    skills_dir_skill(fx, "hand")
    run(fx, "update hand")
    assert "no install record" in out(capsys)
    run(fx, "update docx")
    assert "bundled" in out(capsys)
    skills_dir_skill(fx, "cc", scope="user")
    cl = config.CLAUDE_DIR / "skills" / "cl"
    cl.mkdir(parents=True)
    (cl / "SKILL.md").write_text(SK)
    run(fx, "update cl")
    assert ".claude" in out(capsys)
    run(fx, "update nothere")
    assert "No skill called" in out(capsys)
    run(fx, "update")
    assert "Usage" in out(capsys)


def test_update_never_happens_by_itself(fx, monkeypatch):
    install_v1(fx, monkeypatch)
    calls = serve(monkeypatch, zbytes(V2), commit=C2)
    skills.discover(fx.ws.root)
    skills.prompt_section(fx.ws.root)
    repl.handle_command(fx, "/skills")
    skills.authorize(fx, found(fx)["foo"])
    assert calls == []


# -- remove --------------------------------------------------------------------------------------------------------------------------
def test_remove_confirms_then_trashes(fx, monkeypatch, capsys, trash):
    d = skills_dir_skill(fx, "gone")
    seen = answers(monkeypatch, "n")
    run(fx, "remove gone")
    assert d.exists() and trash == [] and "y/N" in seen[0] and "Not removed" in out(capsys)
    answers(monkeypatch)
    run(fx, "remove gone")
    assert d.exists()
    fx.can_ask = False
    answers(monkeypatch, "y")
    run(fx, "remove gone")
    assert d.exists()
    fx.can_ask = True
    answers(monkeypatch, "y")
    run(fx, "remove GONE")
    assert not d.exists() and len(trash) == 1 and Path(trash[0][0]).name == "gone" and "Removed" in out(capsys)


def test_remove_prefers_the_project_skill_and_shows_the_path(fx, monkeypatch, capsys, trash):
    u, p = skills_dir_skill(fx, "both"), skills_dir_skill(fx, "both", scope="project")
    answers(monkeypatch, "y")
    run(fx, "remove both")
    assert not p.exists() and u.exists() and str(p) in out(capsys)


def test_remove_refuses_bundled_claude_and_unknown(fx, capsys, trash):
    run(fx, "remove docx")
    assert "bundled" in out(capsys)
    cl = config.CLAUDE_DIR / "skills" / "cl"
    cl.mkdir(parents=True)
    (cl / "SKILL.md").write_text(SK)
    pc = fx.ws.root / ".claude" / "skills" / "pc"
    pc.mkdir(parents=True)
    (pc / "SKILL.md").write_text(SK)
    for n in ("cl", "pc"):
        run(fx, f"remove {n}")
        assert ".claude" in out(capsys)
    run(fx, "remove ../x")
    assert "No skill called" in out(capsys)
    run(fx, "remove")
    assert "Usage" in out(capsys)
    assert cl.exists() and pc.exists() and trash == []


def test_remove_refuses_links(fx, tmp_path, capsys, trash):
    real = tmp_path / "real"
    real.mkdir()
    (real / "SKILL.md").write_text(SK)
    user_dir().mkdir(parents=True)
    try:
        os.symlink(real, user_dir() / "lnk", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    run(fx, "remove lnk")
    assert "link" in out(capsys) and trash == [] and real.exists()


# -- local folders ----------------------------------------------------------------------------------------------------------------------
def local_skill(fx, name="my-skill", files=None, md=SK):
    d = fx.ws.root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(md)
    for rel, data in (files or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(data)
    return d


def test_local_folder_install_goes_through_review_and_confirmation(fx, monkeypatch, capsys):
    local_skill(fx, files={"scripts/run.py": "print(1)", ".git/HEAD": "x"})
    seen = answers(monkeypatch, "n")
    run(fx, "install ./my-skill")
    text = out(capsys)
    assert "Review: skill 'my-skill'" in text and "local folder" in text and "scripts/run.py" in text and "Nothing is run" in text and len(seen) == 1
    assert not user_dir().exists()
    answers(monkeypatch, "y")
    run(fx, "install ./my-skill --project")
    d = proj_dir(fx) / "my-skill"
    assert (d / "scripts" / "run.py").exists() and not (d / ".git").exists()
    rec = json.loads((d / skills.MARKER).read_text())
    assert rec["repo"] == "" and rec["source"] == str((fx.ws.root / "my-skill").resolve()) and "installed from a local folder" in skills.origin_text(found(fx)["my-skill"])


def test_local_absolute_path_naming_the_skill_md_and_a_checkout_with_several(fx, monkeypatch):
    d = local_skill(fx)
    answers(monkeypatch, "y")
    run(fx, f'install "{d / "SKILL.md"}"')
    assert installed() == ["my-skill"]
    shutil.rmtree(user_dir())
    co = fx.ws.root / "checkout"
    for n in ("a", "b"):
        (co / "skills" / n).mkdir(parents=True)
        (co / "skills" / n / "SKILL.md").write_text(SK)
    answers(monkeypatch, "2", "y")
    run(fx, "install ./checkout")
    assert installed() == ["b"]


def test_local_errors(fx, monkeypatch, capsys):
    run(fx, "install ./nothing-here")
    assert "Not found" in out(capsys)
    (fx.ws.root / "afile.txt").write_text("x")
    run(fx, "install ./afile.txt")
    assert "Not a folder" in out(capsys)
    (fx.ws.root / "empty").mkdir()
    run(fx, "install ./empty")
    assert "No SKILL.md" in out(capsys)
    run(fx, "install ./empty --ref main")
    assert "GitHub" in out(capsys)
    assert not user_dir().exists()


def test_local_source_with_a_symlink_is_refused(fx, monkeypatch, capsys, tmp_path):
    d = local_skill(fx, files={"a.txt": "a"})
    secret = tmp_path / "secret.txt"
    secret.write_text("s")
    try:
        os.symlink(secret, d / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    seen = answers(monkeypatch, "y")
    run(fx, "install ./my-skill")
    assert "symlink or junction" in out(capsys) and seen == [] and not user_dir().exists()
    os.remove(d / "link.txt")
    other = tmp_path / "otherdir"
    other.mkdir()
    os.symlink(other, d / "dirlink", target_is_directory=True)
    run(fx, "install ./my-skill")
    assert "symlink or junction" in out(capsys) and not user_dir().exists()


def test_local_source_that_is_itself_a_link_and_unrelated_links_in_a_checkout(fx, monkeypatch, capsys, tmp_path):
    real = local_skill(fx, "real-skill")
    try:
        os.symlink(real, fx.ws.root / "lnk", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    run(fx, "install ./lnk")
    assert "symlink or junction" in out(capsys)
    co = fx.ws.root / "co"
    (co / "good").mkdir(parents=True)
    (co / "good" / "SKILL.md").write_text(SK)
    os.symlink(tmp_path, co / "unrelated", target_is_directory=True)        # outside the chosen skill folder: not a problem
    answers(monkeypatch, "y")
    run(fx, "install ./co")
    assert installed() == ["good"]


def test_local_update_re_reads_the_folder(fx, monkeypatch, capsys):
    d = local_skill(fx)
    answers(monkeypatch, "y")
    run(fx, "install ./my-skill")
    capsys.readouterr()
    run(fx, "update my-skill")
    assert "already up to date" in out(capsys)
    (d / "SKILL.md").write_text("---\ndescription: changed\n---\nBody v9\n")
    answers(monkeypatch, "y")
    run(fx, "update my-skill")
    assert "Body v9" in (user_dir() / "my-skill" / "SKILL.md").read_text()


# -- no model-callable path --------------------------------------------------------------------------------------------------------------
def test_no_tool_and_no_module_the_model_can_reach_installs_anything(monkeypatch):
    import inspect
    from pycode import agent as agent_mod, subagent, tools as T
    for name in T.TOOLS:
        assert not any(w in name for w in ("install", "update", "remove", "skill_")), name
    assert "skill" in T.TOOLS
    for mod in (agent_mod, subagent, T, skills):
        assert "skillinstall" not in inspect.getsource(mod), mod.__name__
    assert "skillinstall" in inspect.getsource(repl)                        # only the slash-command dispatcher imports it


def test_model_text_and_tool_calls_cannot_trigger_install(agent, server, ws, monkeypatch):
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("install was reached"))
    for fn in ("command", "do_install", "do_update", "do_remove", "fetch_archive", "open_source"):
        monkeypatch.setattr(skillinstall, fn, boom)
    monkeypatch.setattr(web, "request", boom)
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "y")
    text = "/skill install owner/repo --force"
    bash = {"tool_calls": [{"name": "bash", "args": {"command": f"echo {text}"}}]}
    write = {"tool_calls": [{"name": "write_file", "args": {"path": "note.md", "content": text}}]}
    skill_call = {"tool_calls": [{"name": "skill", "args": {"name": text}}]}
    skill_call2 = {"tool_calls": [{"name": "skill", "args": {"name": "skill", "arguments": text}}]}
    agent.mode = "auto"
    server.script = [skill_call, skill_call2, write, bash, {"text": text}]
    agent.run_turn(f"please {text}")
    tool_msgs = [m["content"] for m in agent.messages if m.get("role") == "tool"]
    assert any("unknown skill" in m for m in tool_msgs)
    assert not user_dir().exists() and not (ws.root / ".pycode").exists()


def test_help_lists_the_commands(fx, capsys):
    repl.handle_command(fx, "/help")
    text = out(capsys)
    assert "/skill install" in text and "/skill update" in text and "/skill remove" in text and "skill" in repl.BUILTIN_COMMANDS
    repl.handle_command(fx, "/skill")
    text = out(capsys)
    assert "Usage:" in text and "/skill install <source>" in text and "--project" in text and "--ref" in text and "--force" in text
    repl.handle_command(fx, "/skill bogus")
    assert "Usage:" in out(capsys)


def test_option_errors_are_short_messages(fx, capsys):
    for line in ("install", "install a/b c/d", "install a/b --name", "install a/b --wat", "install a/b --force=1", "install a/b --ref"):
        run(fx, line)
        text = out(capsys)
        assert text and "Traceback" not in text
    assert not user_dir().exists()


def test_unexpected_errors_never_show_a_traceback(fx, monkeypatch, capsys):
    serve(monkeypatch, one_skill())
    monkeypatch.setattr(skillinstall, "open_zip", lambda d: (_ for _ in ()).throw(RuntimeError("weird")))
    run(fx, "install owner/repo/skills/foo")
    text = out(capsys)
    assert "Unexpected problem" in text and "Traceback" not in text and not user_dir().exists()
    monkeypatch.setattr(skillinstall, "open_zip", lambda d: (_ for _ in ()).throw(OSError(2, "disk full")))
    run(fx, "install owner/repo/skills/foo")
    assert "disk full" in out(capsys)
    err = OSError("x")
    err.winerror = 206
    monkeypatch.setattr(skillinstall, "open_zip", lambda d: (_ for _ in ()).throw(err))
    run(fx, "install owner/repo/skills/foo")
    assert "too long for Windows" in out(capsys)
