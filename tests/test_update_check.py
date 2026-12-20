"""The update notice (pycode/update_check.py): version rules, the fetch, the cache, the off switches, the UI.
Offline: the fetch function is injected, web.request is patched, and nothing reaches the network."""
import ast
import json
import stat
import sys
import threading
import time
from pathlib import Path

import pytest
from packaging.version import Version

from pycode import config, inputline, repl, update_check, web

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "pycode" / "update_check.py"


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(update_check, "__version__", "0.4.0b18")     # a known installed version for every test
    update_check.reset_for_tests()
    for var in ("PYCODE_NO_UPDATE_CHECK", "CI"):
        monkeypatch.delenv(var, raising=False)
    yield
    update_check.reset_for_tests()


def simple(*versions, yanked=(), no_files=()):
    """A Simple JSON reply (the shape of https://pypi.org/simple/pycode-terminal-agent/)."""
    files = []
    for v in versions:
        if v in no_files:
            continue
        files.append({"filename": f"pycode_terminal_agent-{v}-py3-none-any.whl", "yanked": True if v in yanked else False})
        files.append({"filename": f"pycode_terminal_agent-{v}.tar.gz", "yanked": f"bad build {v}" if v in yanked else False})
    return {"meta": {"api-version": "1.4"}, "name": "pycode-terminal-agent", "versions": list(versions), "files": files}


# -- version logic ---------------------------------------------------------------------------------------------------

def test_newer_beta_is_offered():
    v = update_check.latest_allowed(simple("0.4.0b17", "0.4.0b18", "0.4.0b19"), Version("0.4.0b18"))
    assert v == Version("0.4.0b19")


@pytest.mark.parametrize("keys", [("0.4.0b18",), ("0.4.0b18", "0.4.0b3"), ("0.4.0b17",)])
def test_same_or_older_is_not_offered(keys):
    assert update_check.latest_allowed(simple(*keys), Version("0.4.0b18")) is None


def test_a_beta_user_is_offered_a_newer_stable():
    assert update_check.latest_allowed(simple("0.4.0b18", "0.4.0"), Version("0.4.0b18")) == Version("0.4.0")


def test_a_stable_user_is_not_offered_only_newer_pre_releases():
    assert update_check.latest_allowed(simple("0.4.0", "0.5.0b1", "0.5.0rc1"), Version("0.4.0")) is None
    assert update_check.latest_allowed(simple("0.4.0", "0.4.1"), Version("0.4.0")) == Version("0.4.1")


def test_yanked_releases_are_ignored():
    data = simple("0.4.0b19", "0.4.0b20", yanked=("0.4.0b20",))
    assert update_check.latest_allowed(data, Version("0.4.0b18")) == Version("0.4.0b19")
    assert update_check.latest_allowed(simple("0.4.0b20", yanked=("0.4.0b20",)), Version("0.4.0b18")) is None
    partly = {"versions": ["0.4.0b19"], "files": [{"filename": "pycode_terminal_agent-0.4.0b19-py3-none-any.whl", "yanked": True},
                                                   {"filename": "pycode_terminal_agent-0.4.0b19.tar.gz", "yanked": False}]}
    assert update_check.latest_allowed(partly, Version("0.4.0b18")) == Version("0.4.0b19")    # one usable file is enough
    reason = {"versions": ["0.4.0b19"], "files": [{"filename": "pycode_terminal_agent-0.4.0b19.tar.gz", "yanked": "broken"}]}
    assert update_check.latest_allowed(reason, Version("0.4.0b18")) is None                  # a reason string counts as yanked
    unparsable = {"versions": ["0.4.0b19"], "files": [{"filename": "not a real name!!", "yanked": True}]}
    assert update_check.latest_allowed(unparsable, Version("0.4.0b18")) == Version("0.4.0b19")   # ignored, so not yanked


def test_a_version_with_no_files_is_not_yanked():
    data = simple("0.4.0b19", no_files=("0.4.0b19",))
    assert update_check.latest_allowed(data, Version("0.4.0b18")) == Version("0.4.0b19")      # nothing says it is yanked


def test_highest_of_several_releases_wins():
    data = simple("0.4.0b19", "0.4.0b20", "0.4.1", "0.5.0a1")
    assert update_check.latest_allowed(data, Version("0.4.0b18")) == Version("0.5.0a1")    # a beta user may get pre-releases
    assert update_check.latest_allowed(data, Version("0.4.0")) == Version("0.4.1")        # a stable user never gets 0.5.0a1
    assert update_check.latest_allowed(data, Version("0.5.0a0")) == Version("0.5.0a1")
    assert update_check.latest_allowed(simple("0.4.0b19", "0.4.0b20"), Version("0.4.0b18")) == Version("0.4.0b20")


@pytest.mark.parametrize("junk", [
    "1.0; rm -rf /", "1.0\x1b[31m", "\x07", "x" * 5000, "", "latest", "0.4.0b19\n", "0.4.0 b19", None, 7, 3.5, True, ["0.4.0b19"],
])
def test_garbage_version_strings_are_ignored(junk):
    assert update_check.parse_version(junk) is None
    data = {"versions": [junk, "0.4.0b19"], "files": []} if not isinstance(junk, (list, dict)) else {"versions": []}
    v = update_check.latest_allowed(data, Version("0.4.0b18"))
    assert v in (None, Version("0.4.0b19"))


def test_wrong_shapes_give_nothing():
    for data in (None, [], "x", {}, {"versions": None}, {"versions": "0.4.0b19"}, {"releases": {"0.4.0b19": []}}, {"info": {"version": "9.9"}}):
        assert update_check.latest_allowed(data, Version("0.4.0b18")) is None
    assert update_check.latest_allowed(simple("9.9"), None) is None


# -- fetch -----------------------------------------------------------------------------------------------------------

def test_request_is_https_to_the_fixed_host_with_only_the_two_headers(monkeypatch):
    seen = {}

    def fake_request(method, url, headers=None, body=None, **kw):
        seen.update(method=method, url=url, headers=headers, body=body, kw=kw)
        return web.Response(200, "OK", {}, json.dumps(simple("0.4.0b19")).encode(), False)

    monkeypatch.setattr(web, "request", fake_request)
    assert update_check.fetch_json() == simple("0.4.0b19")
    assert seen["method"] == "GET" and seen["body"] is None
    assert seen["url"] == update_check.SIMPLE_URL == "https://pypi.org/simple/pycode-terminal-agent/"
    assert seen["headers"] == {"User-Agent": web.USER_AGENT, "Accept": "application/vnd.pypi.simple.v1+json"}
    assert web.USER_AGENT.startswith("pycode/")
    assert seen["kw"]["timeout"] <= 3
    assert "verify" not in seen["kw"] and seen["kw"].get("allow_local") is not True


def test_fetch_never_disables_verification_or_follows_redirects():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    for call in calls:
        assert not (isinstance(call.func, ast.Attribute) and call.func.attr in ("follow_redirects",)), "no redirect following"
        for kw in call.keywords:
            assert kw.arg != "verify", "verification is never passed as an option"
            assert not (kw.arg == "follow_redirects" and getattr(kw.value, "value", True)), "no redirects"
    src = MODULE.read_text(encoding="utf-8")
    assert "ssl" not in src.split("Guarantees")[1].split('"""')[1]       # the module text: no TLS of its own
    assert "CERT_NONE" not in src and "check_hostname = False" not in src


@pytest.mark.parametrize("resp", [
    web.Response(500, "err", {}, b"{}", False),
    web.Response(404, "nf", {}, b"{}", False),
    web.Response(200, "ok", {}, b"not json", False),
    web.Response(200, "ok", {}, b'["a list"]', False),
    web.Response(200, "ok", {}, b'{"versions": []}' + b" " * 100, True),        # truncated at the size cap
    web.Response(200, "ok", {}, b"\xff\xfe\x00", False),
])
def test_bad_responses_give_no_result(monkeypatch, resp):
    monkeypatch.setattr(web, "request", lambda *a, **k: resp)
    assert update_check.fetch_json() is None


@pytest.mark.parametrize("err", [TimeoutError("slow"), ConnectionError("no"), OSError("dns"), RuntimeError("x")])
def test_errors_give_no_result_and_never_raise(monkeypatch, err):
    def boom(*a, **k):
        raise err
    monkeypatch.setattr(web, "request", boom)
    assert update_check.fetch_json() is None


def test_tls_error_gives_no_result(monkeypatch):
    import ssl
    def boom(*a, **k):
        raise ssl.SSLCertVerificationError("bad chain")
    monkeypatch.setattr(web, "request", boom)
    assert update_check.fetch_json() is None


@pytest.mark.parametrize("err,reason", [(TimeoutError("slow"), "timed out"),
                                       (ConnectionError("refused"), "no connection"),
                                       (OSError("dns boom"), "no connection"),
                                       (RuntimeError("x"), "unexpected reply")])
def test_a_failed_fetch_records_one_fixed_reason(monkeypatch, err, reason):
    def boom(*a, **k):
        raise err
    monkeypatch.setattr(web, "request", boom)
    assert update_check.fetch_json() is None
    assert update_check.last_error == reason


def test_a_tls_failure_records_a_tls_reason(monkeypatch):
    import ssl
    def boom(*a, **k):
        raise ssl.SSLCertVerificationError("bad chain")
    monkeypatch.setattr(web, "request", boom)
    update_check.fetch_json()
    assert update_check.last_error == "TLS error"


@pytest.mark.parametrize("resp", [web.Response(200, "ok", {}, b"not json", False),
                                 web.Response(200, "ok", {}, b'{"name": "x"}', False),
                                 web.Response(500, "err", {}, b"{}", False)])
def test_a_bad_reply_records_the_unexpected_reply_reason(monkeypatch, resp):
    monkeypatch.setattr(web, "request", lambda *a, **k: resp)
    update_check.fetch_json()
    assert update_check.last_error == "unexpected reply"


def test_server_text_never_reaches_the_reason(monkeypatch, capsys):
    from pycode import ui
    secret = "SECRET-SERVER-TEXT \x1b[31m"
    def boom(*a, **k):
        raise OSError(secret)
    monkeypatch.setattr(web, "request", boom)
    update_check.fetch_json()
    assert secret.strip() not in update_check.last_error
    line = update_check.failure_line()
    assert "\x1b" not in line and "SECRET" not in line and "(" in line
    print(line)
    assert secret.strip() not in capsys.readouterr().out


def test_a_good_fetch_clears_the_reason(monkeypatch):
    monkeypatch.setattr(web, "request", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    update_check.fetch_json()
    assert update_check.last_error == "no connection"
    monkeypatch.setattr(web, "request", lambda *a, **k: web.Response(200, "OK", {}, json.dumps(simple("0.4.0b19")).encode(), False))
    assert update_check.fetch_json() is not None
    assert update_check.last_error is None


def test_oversize_body_is_cut_at_the_cap(monkeypatch):
    seen = {}

    def fake_request(method, url, headers=None, body=None, **kw):
        seen.update(kw)
        return web.Response(200, "OK", {}, b"{}", True)

    monkeypatch.setattr(web, "request", fake_request)
    assert update_check.fetch_json() is None
    assert seen["max_bytes"] <= 256_000


# -- cache -----------------------------------------------------------------------------------------------------------

def test_cache_is_written_private_with_only_two_keys(isolated_home):
    update_check.write_cache(Version("0.4.0b19"), now=1_700_000_000)
    path = isolated_home / "update-check.json"
    data = json.loads(path.read_text())
    assert data == {"checked_at": 1_700_000_000, "latest": "0.4.0b19"}
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_fresh_cache_means_no_network_call(isolated_home):
    now = time.time()
    update_check.write_cache(Version("0.4.0b19"), now=now)
    calls = []
    assert update_check.check(fetch=lambda **k: calls.append(1) or simple("0.4.0b20"), now=now + 60) == Version("0.4.0b19")
    assert calls == []


def test_a_stale_cache_means_one_call(isolated_home):
    now = time.time()
    update_check.write_cache(Version("0.4.0b19"), now=now)
    calls = []
    got = update_check.check(fetch=lambda **k: calls.append(1) or simple("0.4.0b20"), now=now + update_check.CACHE_TTL + 1)
    assert got == Version("0.4.0b20") and len(calls) == 1
    assert json.loads((isolated_home / "update-check.json").read_text()) == {"checked_at": int(now + update_check.CACHE_TTL + 1), "latest": "0.4.0b20"}


def test_a_cache_stamped_far_in_the_future_is_stale(isolated_home):
    now = time.time()
    update_check.write_cache(Version("0.4.0b19"), now=now + 10 * 24 * 3600)      # a wrong clock once
    entry = update_check.read_cache()
    assert update_check.fresh(entry, now=now) is False
    calls = []
    assert update_check.check(fetch=lambda **k: calls.append(1) or simple("0.4.0b20"), now=now) == Version("0.4.0b20")
    assert calls == [1]


def test_a_cache_sixty_seconds_ahead_is_still_fresh(isolated_home):
    now = time.time()
    update_check.write_cache(Version("0.4.0b19"), now=now + 60)                 # small skew: tolerated
    calls = []
    assert update_check.check(fetch=lambda **k: calls.append(1) or simple("0.4.0b20"), now=now) == Version("0.4.0b19")
    assert calls == []


def test_a_failed_check_keeps_the_cache(isolated_home):
    update_check.write_cache(Version("0.4.0b19"), now=0)
    assert update_check.check(fetch=lambda **k: None, now=10 ** 9) is None
    assert json.loads((isolated_home / "update-check.json").read_text())["latest"] == "0.4.0b19"


@pytest.mark.parametrize("text", ["{not json", '["a list"]', '{"checked_at": "yesterday", "latest": "0.4.0b19"}',
                                 '{"checked_at": 5, "latest": "not a version!"}', '{"checked_at": true, "latest": "1.0"}',
                                 '{"checked_at": 5}', ""])
def test_a_corrupt_cache_file_is_ignored_and_rewritten(isolated_home, text):
    isolated_home.mkdir(parents=True, exist_ok=True)
    path = isolated_home / "update-check.json"
    path.write_text(text)
    assert update_check.read_cache() is None
    calls = []
    assert update_check.check(fetch=lambda **k: calls.append(1) or simple("0.4.0b19"), now=1000) == Version("0.4.0b19")
    assert calls == [1]
    assert json.loads(path.read_text())["latest"] == "0.4.0b19"


def test_an_unwritable_folder_is_ignored(isolated_home, monkeypatch):
    def refuse(*a, **k):
        raise OSError("read-only")
    monkeypatch.setattr(config, "write_json_private", refuse)
    update_check.write_cache(Version("0.4.0b19"))                     # no exception
    assert update_check.check(fetch=lambda **k: simple("0.4.0b19"), now=1) == Version("0.4.0b19")
    monkeypatch.setattr(config, "CONFIG_DIR", isolated_home / "nope" / "\x00bad")
    assert update_check.read_cache() is None


# -- off switches ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["config", "env", "ci"])
def test_switches_turn_the_check_off(monkeypatch, how, capsys):
    clean_env(monkeypatch)
    cfg = {"update_check": False} if how == "config" else {}
    if how == "env":
        monkeypatch.setenv("PYCODE_NO_UPDATE_CHECK", "1")
    if how == "ci":
        monkeypatch.setenv("CI", "true")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    assert update_check.enabled(cfg, argv=[]) is (how != "config" and how != "env" and how != "ci")
    calls = []
    monkeypatch.setattr(update_check, "fetch_json", lambda *a, **k: calls.append(1))
    assert update_check.start(cfg=cfg, argv=[]) is None
    assert calls == [] and update_check.segment() == ""
    assert not (config.CONFIG_DIR / "update-check.json").exists()


@pytest.mark.parametrize("argv", [["-p", "hi"], ["--prompt", "hi"], ["--prompt=hi"], ["--output-format", "json"],
                                 ["--output-format", "stream-json"], ["x", "--output-format=json"]])
def test_p_and_json_modes_turn_the_check_off(monkeypatch, argv):
    clean_env(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    assert update_check.enabled({}, argv=argv) is False
    assert update_check.enabled({}, argv=["--output-format", "text"]) is True


def test_a_non_terminal_turns_the_check_off(monkeypatch):
    clean_env(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    assert update_check.enabled({}, argv=[]) is False
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    assert update_check.enabled({}, argv=[]) is False


def clean_env(monkeypatch):
    """Isolate the switches: no CI, no PYCODE_NO_UPDATE_CHECK from the machine running the tests."""
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("PYCODE_NO_UPDATE_CHECK", raising=False)
    update_check.reset_for_tests()


def test_start_runs_the_check_in_a_daemon_thread_and_is_silent(monkeypatch):
    clean_env(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    done = threading.Event()
    t = update_check.start(cfg={}, argv=[], fetch=lambda **k: simple("0.4.0b19"), on_ready=done.set)
    assert t is not None and t.daemon and done.wait(5)
    assert update_check.segment() == "update 0.4.0b19"
    assert update_check.start(cfg={}, argv=[], fetch=lambda **k: simple("0.4.0b19")) is None        # once per process


def test_the_manual_callers_pass_15_seconds(monkeypatch):
    from pycode import cli
    seen = []

    def fake_check(**kw):
        seen.append(kw.get("timeout"))
        return Version("0.4.0b19")

    monkeypatch.setattr(update_check, "installed_version", lambda: Version("0.4.0b19"))
    monkeypatch.setattr(update_check, "check", fake_check)
    cli._check_update()
    repl.update_command()
    assert seen == [update_check.MANUAL_TIMEOUT, update_check.MANUAL_TIMEOUT] == [15.0, 15.0]


def test_the_background_worker_fetches_with_8_seconds(monkeypatch):
    got = []

    def fetch(timeout=None):
        got.append(timeout)
        return simple("0.4.0b19")
    clean_env(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    t = update_check.start(cfg={}, argv=[], fetch=fetch)
    t.join(5)
    assert got == [update_check.BACKGROUND_TIMEOUT] == [8.0]


def test_a_failing_worker_is_silent(monkeypatch):
    clean_env(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    ready = []
    t = update_check.start(cfg={}, argv=[], fetch=lambda **k: 1 / 0, on_ready=lambda: ready.append(1))
    t.join(5)
    assert ready == [] and update_check.segment() == ""


def test_enabled_is_decided_by_its_arguments_not_the_process_environment(monkeypatch):
    clean_env(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    assert update_check.enabled(cfg={}, argv=[]) is True
    monkeypatch.setenv("CI", "true")
    assert update_check.enabled(cfg={}, argv=[]) is False
    monkeypatch.delenv("CI")
    monkeypatch.setattr(sys, "argv", ["pycode", "-p", "hi"])      # what pytest's own command line can look like
    assert update_check.enabled(cfg={}, argv=[]) is True


# -- --check-update --------------------------------------------------------------------------------------------------

def test_check_update_prints_the_three_messages_and_exits_0(monkeypatch, capsys):
    from pycode import cli
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)              # works without a terminal
    monkeypatch.setattr(update_check, "check", lambda **k: Version("0.4.0b19"))
    assert cli.main(["--check-update"]) is None                          # returns normally: exit code 0
    out = capsys.readouterr().out
    assert "Update available: 0.4.0b19 (you have 0.4.0b18)" in out and "/update" in out
    monkeypatch.setattr(update_check, "check", lambda **k: None)
    assert cli.main(["--check-update"]) is None
    assert "Could not check for updates." in capsys.readouterr().out
    monkeypatch.setattr(update_check, "check", lambda **k: Version("0.4.0b18"))
    assert cli.main(["--check-update"]) is None
    assert "pycode 0.4.0b18 is up to date." in capsys.readouterr().out


def test_check_update_never_starts_the_agent(monkeypatch, capsys):
    from pycode import cli
    monkeypatch.setattr(update_check, "check", lambda **k: Version("0.4.0b19"))
    called = []
    monkeypatch.setattr(cli, "_run", lambda *a: called.append(1))
    cli.main(["--check-update"])
    assert called == [] and "Update available" in capsys.readouterr().out


# -- the three outcomes, with the real check() (only the fetch is faked) ---------------------------------------------

PYPI_SHAPE = {"meta": {"api-version": "1.4"}, "name": "pycode-terminal-agent", "versions": ["0.4.0b16", "0.4.0b17", "0.4.0b19"],
              "files": [{"filename": f"pycode_terminal_agent-{v}-py3-none-any.whl", "yanked": False} for v in ("0.4.0b16", "0.4.0b17", "0.4.0b19")]}


def test_real_check_three_outcomes_live_and_cached(monkeypatch):
    from pycode import cli
    monkeypatch.setattr(update_check, "installed_version", lambda: Version("0.4.0b19"))
    def fetch(timeout=None):
        return PYPI_SHAPE
    first = update_check.check(fetch=fetch)                 # live
    assert first == Version("0.4.0b19")                     # nothing newer: the installed version, not None
    second = update_check.check(fetch=lambda **k: 1 / 0)        # from the fresh cache; the fetch is not called
    assert second == Version("0.4.0b19")

    monkeypatch.setattr(update_check, "installed_version", lambda: Version("0.4.0b17"))
    update_check.reset_for_tests()
    assert update_check.check(fetch=lambda **k: PYPI_SHAPE) == Version("0.4.0b19")
    assert update_check.check(fetch=lambda **k: 1 / 0) == Version("0.4.0b19")

    assert update_check.check(fetch=lambda **k: None, force=True) is None    # a failed fetch
    assert update_check.check(fetch=lambda **k: {"info": {}}, force=True) is None    # no versions


def test_check_update_reports_up_to_date_for_the_newest_version(monkeypatch, capsys):
    from pycode import cli
    monkeypatch.setattr(update_check, "installed_version", lambda: Version("0.4.0b19"))
    for data, expected in ((PYPI_SHAPE, "pycode 0.4.0b19 is up to date."),
                           (None, "Could not check for updates."),
                           ({"info": {"version": "0.4.0b19"}}, "Could not check for updates.")):
        update_check.reset_for_tests()
        monkeypatch.setattr(update_check, "fetch_json", lambda data=data, *a, **k: data)
        cli._check_update()
        assert expected in capsys.readouterr().out
        cli._check_update()                                # again, from the cache the first call may have written
        assert expected in capsys.readouterr().out


def test_check_update_reports_a_newer_version(monkeypatch, capsys):
    from pycode import cli
    monkeypatch.setattr(update_check, "installed_version", lambda: Version("0.4.0b17"))
    monkeypatch.setattr(update_check, "fetch_json", lambda *a, **k: PYPI_SHAPE)
    cli._check_update()
    out = " ".join(capsys.readouterr().out.split())
    assert "Update available: 0.4.0b19 (you have 0.4.0b17)" in out
    cli._check_update()
    assert "Update available: 0.4.0b19 (you have 0.4.0b17)" in " ".join(capsys.readouterr().out.split())


def test_update_command_three_outcomes(monkeypatch):
    monkeypatch.setattr(update_check, "installed_version", lambda: Version("0.4.0b19"))
    monkeypatch.setattr(update_check, "fetch_json", lambda *a, **k: PYPI_SHAPE)
    for _ in range(2):                                      # live, then cached
        line = repl.update_command()
        assert "up to date" in line and "Could not" not in line
    monkeypatch.setattr(update_check, "installed_version", lambda: Version("0.4.0b17"))
    update_check.reset_for_tests()
    assert "A newer pycode is available: 0.4.0b19 (you have 0.4.0b17)" in repl.update_command()
    update_check.write_cache(Version("0.4.0b19"), now=0)          # a stale cache: the fetch runs and fails
    monkeypatch.setattr(update_check, "fetch_json", lambda *a, **k: None)
    assert "Could not check for updates." in repl.update_command()


def test_the_status_line_never_shows_an_update_when_up_to_date(monkeypatch):
    monkeypatch.setattr(update_check, "installed_version", lambda: Version("0.4.0b19"))
    monkeypatch.setattr(update_check, "fetch_json", lambda *a, **k: PYPI_SHAPE)
    update_check.check()
    update_check.note_from_cache()
    assert update_check.segment() == ""


# -- UI --------------------------------------------------------------------------------------------------------------

@pytest.fixture
def agent(ws, perms, server):
    from pycode.agent import Agent
    return Agent("custom", "fake", server.url, "k", ws, perms, mode="auto", window=100_000)


def test_the_status_line_segment_appears_only_when_newer(agent):
    assert "update" not in inputline.toolbar_text(agent, 100)
    update_check._notice = (Version("0.4.0b19"), Version("0.4.0b18"))
    t = inputline.toolbar_text(agent, 100)
    assert "update 0.4.0b19" in t
    styles = {text: style for style, text in inputline.toolbar_fragments(agent, 100)}
    assert "yellow" in styles["update 0.4.0b19"]


def test_the_segment_survives_a_narrow_width(agent):
    agent.model = "a-rather-long-model-name-v2"
    update_check._notice = (Version("0.4.0b19"), Version("0.4.0b18"))
    for w in (60, 40, 24, 20):
        t = inputline.toolbar_text(agent, w)
        assert "update 0.4.0b19" in t, (w, t)
        assert len(t) <= max(10, w - 1), (w, t)


def test_the_segment_appears_when_the_result_arrives_after_the_prompt():
    class FakeApp:
        def __init__(self):
            self.calls = 0
        def invalidate(self):
            self.calls += 1
    class FakeSession:
        app = FakeApp()
    il = inputline.InputLine.__new__(inputline.InputLine)
    il.session, il._tb = FakeSession(), (1.0, 80, [])
    il.invalidate()                                                       # thread-safe refresh, no exception
    assert il.session.app.calls == 1 and il._tb == (0.0, None, None)


def test_the_startup_line_only_when_the_cache_is_newer(isolated_home, monkeypatch, capsys):
    from pycode import ui

    class Plain:
        def print(self, *objs, **kw):
            print(*objs)

    class Reader:                                            # one read, then Ctrl+D
        def __init__(self):
            self.reads = 0

        def ask(self):
            self.reads += 1
            if self.reads > 1:
                raise EOFError
            return "/exit"

    monkeypatch.setattr(ui, "console", Plain())
    monkeypatch.setattr(sys, "argv", ["pycode"])            # an interactive start, whatever flags pytest itself runs with
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(inputline, "create", lambda *a, **k: Reader())
    monkeypatch.setattr(repl, "banner", lambda agent: None)
    monkeypatch.setattr(update_check, "start", lambda **k: None)
    update_check.write_cache(Version("0.4.0b17"), now=time.time())        # older than installed: nothing
    repl.repl(_QuitAgent())
    assert "Update available" not in capsys.readouterr().out
    update_check.write_cache(Version("0.4.0b19"), now=time.time())
    repl.repl(_QuitAgent())
    out = " ".join(capsys.readouterr().out.split())      # the console wraps long lines; compare as one line
    assert "Update available: 0.4.0b19 (you have 0.4.0b18). Type /update for how to install it." in out


class _QuitAgent:
    """Just enough agent for repl(): /exit ends the loop."""
    session_id = None
    mcp = None
    mode = "ask"
    hooks = None

    def __init__(self):
        self.ws = None

    def __getattr__(self, name):
        return None


# -- /update ---------------------------------------------------------------------------------------------------------

def _run_update(monkeypatch, capsys, prefix, executable, latest=Version("0.4.0b19"), installed="0.4.0b18"):
    from rich.console import Console
    from pycode import ui
    monkeypatch.setattr(ui, "console", Console(width=200))
    monkeypatch.setattr(update_check, "installed_version", lambda: Version(installed))
    monkeypatch.setattr(sys, "prefix", prefix)
    monkeypatch.setattr(sys, "executable", executable)
    line = repl.update_command(latest=latest)
    return line


@pytest.mark.parametrize("prefix,exe,pipx", [("C:\\Users\\x\\.local\\pipx\\venvs\\pycode", "python.exe", True),
                                            ("/home/x/.local/pipx/venvs/pycode", "/usr/bin/python3", True),
                                            ("/usr", "/usr/bin/python3", False)])
def test_update_command_chooses_pipx_or_pip(monkeypatch, capsys, prefix, exe, pipx):
    line = _run_update(monkeypatch, capsys, prefix, exe)
    if pipx:
        assert 'pipx upgrade --pip-args="--pre" pycode-terminal-agent' in line
    else:
        assert "python -m pip install -U --pre pycode-terminal-agent" in line
    assert "0.4.0b19" in line and "0.4.0b18" in line and update_check.RELEASES_URL in line


@pytest.mark.parametrize("installed,pre", [("0.4.0", False), ("0.4.0b18", True)])
def test_update_command_drops_pre_for_a_final_install(monkeypatch, capsys, installed, pre):
    line = _run_update(monkeypatch, capsys, "/usr", "/usr/bin/python3", latest=Version("0.5.0" if not pre else "0.4.0"), installed=installed)
    assert ("--pre" in line) is pre


def test_update_never_runs_the_command():
    src = ROOT.joinpath("pycode", "repl.py").read_text(encoding="utf-8")
    start = src.index("def update_command")
    body = src[start:src.index("\ndef ", start + 10)]
    assert "subprocess" not in body and "os.system" not in body and "Popen" not in body


def test_update_is_a_builtin_with_help_and_completion():
    assert "update" in repl.BUILTIN_COMMANDS
    assert "/update " in repl.HELP or "/update" in repl.HELP
    assert inputline.BUILTIN_DESCRIPTIONS.get("update")


def test_the_model_cannot_call_update():
    from pycode import tools
    names = set(tools.TOOLS) | {"task", "skill", "todo_write", "exit_plan_mode"}
    assert "update" not in names and "/update" not in names
    src = ROOT.joinpath("pycode", "repl.py").read_text(encoding="utf-8")
    assert 'cmd == "update"' in src                       # it is handled only in the slash-command dispatcher


def test_no_subprocess_usage_in_the_module():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            imported.add(n.module or "")
    assert not imported & {"subprocess", "os.system", "pty", "multiprocessing"}
