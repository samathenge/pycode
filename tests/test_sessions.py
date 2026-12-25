import json
import os
import time

import pytest

from pycode import context as ctx
from pycode import repl, sessions, ui
from pycode.agent import Agent
from pycode.sessions import SessionStore


@pytest.fixture
def store(ws):
    return SessionStore(ws.root)


@pytest.fixture
def sagent(agent, store):
    agent.sessions = store
    return agent


def u(t):
    return {"role": "user", "content": t}


def a(t, calls=()):
    m = {"role": "assistant", "content": t}
    if calls:
        m["tool_calls"] = [{"id": i, "type": "function", "function": {"name": "bash", "arguments": "{}"}} for i in calls]
    return m


def tool(i):
    return {"role": "tool", "tool_call_id": i, "content": "r"}


# -- history validation ------------------------------------------------------------------
@pytest.mark.parametrize("msgs,expect_len", [
    ([u("a"), a("b")], 2),
    ([u("a"), a("", ["1", "2"]), tool("1"), tool("2"), a("done")], 5),
    ([u("a"), a("b"), u("c")], 2),                                   # dangling user dropped
    ([u("a"), a("x"), u("b"), u("c"), a("d")], 2),                   # consecutive users: cut before them
    ([u("a"), a("", ["1", "2"]), tool("1"), a("x")], 0),              # unanswered call
    ([u("a"), a("b"), tool("9")], 2),                                # orphan tool message
    ([a("b"), u("a")], 0),                                           # must start with a user message
    ([u("a"), a("", ["1"]), tool("1")], 3),                          # ends on a tool result: fine
    ([], 0),
])
def test_trim_history(msgs, expect_len):
    kept, dropped = ctx.trim_history(msgs)
    assert len(kept) == expect_len and dropped == len(msgs) - expect_len
    assert ctx.first_problem(kept) is None


# -- titles for the picker -----------------------------------------------------------------
@pytest.mark.parametrize("prompt,expect", [
    ("hello, what is the tallest mountain?", "what is the tallest mountain"),
    ("Hi there! Can you fix the failing login test", "Can you fix the failing login test"),
    ("good morning", None),                                         # a pure greeting leaves nothing
    ("thanks", None),
    ("", None),
    ("   \n\t  ", None),
    ("\x1b[31mred\x07\nline2", "red line2"),                         # ANSI and controls stripped, one line
    ("what is the capital of Kenya. And tell me more.", "what is the capital of Kenya"),   # first sentence only
    ("check example.com please", "check example.com please"),        # a dot inside a word is not a sentence end
    ("there is a bug in parser.py", "there is a bug in parser.py"),  # only greeting PHRASES are dropped
    ("good luck with the deploy", "good luck with the deploy"),      # "good" alone is not a greeting
    ("   ", None),
])
def test_make_title(prompt, expect):
    assert sessions.make_title(prompt) == expect


def test_make_title_clamps_long_input():
    title = sessions.make_title("word " * 60)
    assert title is not None and len(title) <= sessions.MAX_TITLE + 3 and title.endswith("...")
    assert "  " not in title
    long_word = sessions.make_title("x" * 200)
    assert long_word == "x" * sessions.MAX_TITLE + "..."


def test_make_title_limit_parameter():
    # the cut at 10 lands on a space: the word is complete, so it is kept
    assert sessions.make_title("alpha beta gamma", limit=10) == "alpha beta..."
    # a mid-word cut still backtracks to the last space
    assert sessions.make_title("alpha beta gamma", limit=7) == "alpha..."
    # no space to backtrack to: the long word is cut as it is
    assert sessions.make_title("alphabetical beta", limit=10) == "alphabetic..."


def test_clamp_keeps_a_word_that_ends_exactly_at_the_limit():
    exact = "confirm for when the channel Nickelodeon"          # exactly 40 characters
    assert len(exact) == sessions.MAX_TITLE
    assert sessions.make_title(exact) == exact
    assert sessions.make_title(exact + " rocks") == exact + "..."  # the cut lands on the space after it
    assert sessions.make_title("word " * 60).startswith("word word")


def test_save_stores_title_and_label_shows_it(store):
    store.save("s1", [u("hello, what is the tallest mountain?"), a("Everest")], "p", "m", [],
               "hello, what is the tallest mountain?")
    data = json.loads(store.path("s1").read_text())
    assert data["title"] == "what is the tallest mountain"
    info = store.list()[0]
    assert info.title == "what is the tallest mountain"
    label = info.label()
    assert "what is the tallest mountain" in label and "hello" not in label
    assert "2 msgs" in label                                        # timestamp and count stay


def test_save_with_greeting_only_prompt_stores_no_title(store):
    store.save("s1", [u("hi"), a("hello!")], "p", "m", [], "hi")
    info = store.list()[0]
    assert info.title is None
    assert "hi" in info.label()                                      # falls back to the first prompt


def test_old_session_without_title_falls_back(store):
    store.dir.mkdir(parents=True)
    (store.dir / "old.json").write_text(json.dumps({
        "version": 1, "id": "old", "created": 1, "updated": 1, "first_prompt": "earlier work",
        "messages": [u("earlier work"), a("done")]}))
    info = store.list()[0]
    assert info.title is None
    assert "earlier work" in info.label()
    assert "title" not in json.loads((store.dir / "old.json").read_text())   # old file not rewritten


def test_hostile_title_renders_clean(store):
    store.dir.mkdir(parents=True)
    (store.dir / "evil.json").write_text(json.dumps({
        "version": 1, "id": "evil", "created": 1, "updated": 1, "first_prompt": "p",
        "title": "\x1b[31mred\x07\nline2", "messages": [u("p"), a("r")]}))
    label = store.list()[0].label()
    assert "\x1b" not in label and "\x07" not in label and "\n" not in label
    assert "red line2" in label


# -- model-made title + summary ------------------------------------------------------------
@pytest.mark.parametrize("reply,expect", [
    ("Title: Fix login test\nSummary: Repaired the failing login test in auth.py.", ("Fix login test", "Repaired the failing login test in auth.py.")),
    ("title: lower case\nsummary: still accepted.", ("lower case", "still accepted.")),
    ("Title: Only a title", ("Only a title", None)),                    # missing Summary line
    ("Summary: only a summary", (None, "only a summary")),
    ("Hello there, no prefixes at all", (None, None)),
    ("", (None, None)),
    (None, (None, None)),
    ("\x1b[31mTitle:\x1b[0m \x07red\x07 title\nSummary: \x1b[1mbold\x1b[0m summary", ("red title", "bold summary")),
    ("Title:\nSummary:", (None, None)),                                 # empty after the prefix
    ("Title: " + "t " * 100, ("t t t t t t t t t t t t t t t t t t t t...", None)),   # clamped to ~40 chars
])
def test_parse_title_summary(reply, expect):
    assert sessions.parse_title_summary(reply) == expect


def test_parse_clamps_a_very_long_reply():
    title, summary = sessions.parse_title_summary("Title: " + "a" * 300 + "\nSummary: " + "b" * 500)
    assert len(title) <= sessions.MAX_TITLE + 3 and title.endswith("...")
    assert len(summary) <= sessions.MAX_SUMMARY + 3 and summary.endswith("...")
    assert "\n" not in title and "\n" not in summary


# -- store ---------------------------------------------------------------------------------
def test_store_roundtrip_list_and_latest(store):
    store.save("20260101-000001-aaaa", [u("hello"), a("hi")], "p", "m", [], "hello")
    time.sleep(0.01)
    store.save("20260101-000002-bbbb", [u("second"), a("ok"), u("more"), a("ok")], "p", "m", [], "second")
    infos = store.list()
    assert [i.id for i in infos] == ["20260101-000002-bbbb", "20260101-000001-aaaa"]
    assert infos[0].count == 4 and "second" in infos[0].label()
    assert store.latest().id == "20260101-000002-bbbb"
    assert store.load("20260101-000001-aaaa")["messages"][0]["content"] == "hello"


def test_store_prunes_old_sessions(ws):
    s = SessionStore(ws.root, keep=3)
    for i in range(6):
        s.save(f"s{i}", [u("x"), a("y")], "p", "m", [], "x")
        os.utime(s.path(f"s{i}"), (1000 + i, 1000 + i))
    s._prune()
    assert sorted(p.stem for p in s.dir.glob("*.json")) == ["s3", "s4", "s5"]


def test_corrupt_files_are_skipped(store):
    store.dir.mkdir(parents=True)
    (store.dir / "bad.json").write_text("{not json")
    (store.dir / "empty.json").write_text(json.dumps({"messages": []}))
    assert store.list() == []
    assert store.latest() is None


def test_different_projects_do_not_mix(tmp_path):
    assert SessionStore(tmp_path / "a").dir != SessionStore(tmp_path / "b").dir


def test_pick(store):
    store.save("s1", [u("one"), a("1")], "p", "m", [], "one")
    infos = store.list()
    shown = []
    assert sessions.pick(infos, lambda q: "1", shown.append).id == "s1"
    assert sessions.pick(infos, lambda q: "9", shown.append) is None
    assert sessions.pick(infos, lambda q: "", shown.append) is None
    assert sessions.pick([], lambda q: "1", shown.append) is None

    def eof(q):
        raise EOFError
    assert sessions.pick(infos, eof, shown.append) is None


def test_pick_prints_the_summary_under_the_entry(store):
    store.save("s1", [u("one"), a("1")], "p", "m", [], "one", summary="Did the first thing.")
    time.sleep(0.02)
    store.save("s2", [u("two"), a("2")], "p", "m", [], "two")
    shown = []
    sessions.pick(store.list(), lambda q: "", shown.append)
    # newest first: s2 (no summary) then s1 (summary on its own line under the entry)
    assert shown[0].startswith(" 1. ") and not shown[0].lstrip(" 1.").startswith("Did")
    assert shown[1].startswith(" 2. ") and shown[2] == "    Did the first thing."


def test_pick_uses_the_detail_printer_when_given(store):
    store.save("s1", [u("one"), a("1")], "p", "m", [], "one", summary="Did the first thing.")
    lines, details = [], []
    sessions.pick(store.list(), lambda q: "", lines.append, details.append)
    assert len(lines) == 1 and lines[0].startswith(" 1. ")
    assert details == ["    Did the first thing."]


def test_session_info_summary_is_sanitized(store):
    store.dir.mkdir(parents=True)
    (store.dir / "evil.json").write_text(json.dumps({
        "version": 1, "id": "evil", "created": 1, "updated": 1, "first_prompt": "p",
        "summary": "\x1b[31mred\x07\nline2", "messages": [u("p"), a("r")]}))
    info = store.list()[0]
    assert info.summary == "red line2" and "\x1b" not in info.detail() and "\n" not in info.detail()


# -- agent integration ----------------------------------------------------------------------
def test_turn_saves_session_without_key_and_private(sagent, server, store, ws):
    sagent.api_key = "sk-very-secret-key"
    server.script = [{"text": "hi there"}]
    sagent.run_turn("hello")
    files = list(store.dir.glob("*.json"))
    assert len(files) == 1
    raw = files[0].read_text()
    assert "sk-very-secret-key" not in raw
    data = json.loads(raw)
    assert data["first_prompt"] == "hello" and data["cwd"] == str(ws.root) and data["model"] == "fake"
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]       # no system prompt stored
    if os.name != "nt":
        assert oct(files[0].stat().st_mode & 0o777) == "0o600"
    assert not list(store.dir.glob("*.tmp"))


def test_second_turn_updates_same_file(sagent, server, store):
    server.script = [{"text": "1"}, {"text": "2"}]
    sagent.run_turn("one")
    sagent.run_turn("two")
    files = list(store.dir.glob("*.json"))
    assert len(files) == 1 and len(json.loads(files[0].read_text())["messages"]) == 4


def test_resume_restores_messages_and_todos_but_not_read_state(sagent, server, store, ws, agent):
    (ws.root / "f.txt").write_text("x\n")
    server.script = [{"tool_calls": [{"name": "todo_write", "args": {"todos": [{"content": "t1", "status": "pending"}]}}]},
                     {"tool_calls": [{"name": "read_file", "args": {"path": "f.txt"}}]}, {"text": "done"}]
    sagent.run_turn("do stuff")
    assert ws._known

    fresh = Agent("custom", "fake", server.url, "k", ws, sagent.perms, mode="auto")
    fresh.sessions = store
    ws.todos = []
    line = fresh.resume(store.latest())
    assert "Resumed session" in line
    assert len(fresh.messages) == len(sagent.messages)
    assert fresh.messages[0]["role"] == "system"
    assert ws.todos == [{"content": "t1", "status": "pending"}]
    assert not ws._known                                   # must read again before editing
    assert fresh.session_id == sagent.session_id
    server.script = [{"text": "continuing"}]
    fresh.run_turn("next")
    sent = server.requests[-1]["messages"]
    assert any("resumed from a saved session" in str(m.get("content")) for m in sent)
    assert len(list(store.dir.glob("*.json"))) == 1       # same file keeps being updated


def test_resume_trims_invalid_history(sagent, store, ws, server):
    store.save("bad", [u("a"), a("b"), u("c"), u("d"), a("e")], "p", "m", [], "a")
    msg = sagent.resume(store.latest())
    assert "dropped" in msg
    assert [m["role"] for m in sagent.messages[1:]] == ["user", "assistant"]


def test_resume_repairs_interrupted_tool_call(sagent, store):
    store.save("int", [u("a"), a("", ["z"])], "p", "m", [], "a")
    sagent.resume(store.latest())
    roles = [m["role"] for m in sagent.messages[1:]]
    assert roles == ["user", "assistant", "tool"] and "Interrupted" in sagent.messages[-1]["content"]


def test_resume_refuses_unusable(sagent, store):
    store.save("junk", [{"role": "tool", "tool_call_id": "x", "content": "?"}], "p", "m", [], "")
    with pytest.raises(ValueError, match="damaged"):
        sagent.resume(store.latest())
    assert len(sagent.messages) == 1


def test_clear_starts_new_session(sagent, server, store):
    server.script = [{"text": "1"}, {"text": "2"}]
    sagent.run_turn("one")
    repl.handle_command(sagent, "/clear")
    sagent.run_turn("two")
    assert len(list(store.dir.glob("*.json"))) == 2
    assert sagent.ws.todos == []


def test_resume_command_picks_other_session(sagent, server, store, monkeypatch):
    store.save("old", [u("earlier work"), a("done")], "p", "m", [{"content": "x", "status": "pending"}], "earlier work")
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "1")
    repl.handle_command(sagent, "/resume")
    assert sagent.messages[1]["content"] == "earlier work" and sagent.session_id == "old"
    assert sagent.ws.todos[0]["content"] == "x"


def test_resume_command_when_nothing_saved(sagent, capsys):
    repl.handle_command(sagent, "/resume")
    assert "No other saved sessions" in capsys.readouterr().out


# -- /chats: a second entry to the same picker ------------------------------------------------------
def test_chats_command_picks_other_session(sagent, server, store, monkeypatch):
    store.save("old", [u("earlier work"), a("done")], "p", "m", [], "earlier work")
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "1")
    repl.handle_command(sagent, "/chats")
    assert sagent.messages[1]["content"] == "earlier work" and sagent.session_id == "old"


def test_chats_uses_the_same_picker_as_resume(sagent, monkeypatch):
    calls = []
    monkeypatch.setattr(repl, "resume_interactive", lambda agent: calls.append(agent))
    repl.handle_command(sagent, "/chats")
    repl.handle_command(sagent, "/resume")
    assert calls == [sagent, sagent]


def test_chats_command_when_nothing_saved(sagent, capsys):
    repl.handle_command(sagent, "/chats")
    assert "No other saved sessions" in capsys.readouterr().out


def test_chats_with_no_sessions_at_all(ws, perms, server, capsys):
    a2 = Agent("custom", "fake", server.url, "k", ws, perms, mode="auto")
    a2.sessions = SessionStore(ws.root)
    repl.handle_command(a2, "/chats")
    assert "No other saved sessions" in capsys.readouterr().out


def test_chats_says_saving_is_off(sagent, store, capsys):
    store.save("old", [u("x"), a("y")], "p", "m", [], "x")
    sagent.save_sessions = False
    repl.handle_command(sagent, "/chats")
    assert "turned off" in capsys.readouterr().out
    assert sagent.session_id is None


def test_chats_is_a_builtin_and_in_the_help():
    assert "chats" in repl.BUILTIN_COMMANDS
    assert "/chats" in repl.HELP
    from pycode import inputline
    assert inputline.BUILTIN_DESCRIPTIONS.get("chats")


# -- privacy controls: --no-session, config key, /sessions ----------------------------------------
def test_no_save_when_disabled(sagent, server, store):
    sagent.save_sessions = False
    server.script = [{"text": "hi"}]
    sagent.run_turn("hello")
    assert not store.dir.exists() or not list(store.dir.glob("*"))


# -- the model-made title + summary: when it runs and when it does not -------------------------------
def test_first_turn_names_the_session(sagent, server, store):
    server.script = [{"text": "Everest, 8,849 m."},
                     {"text": "Title: Tallest mountain\nSummary: Answered with Everest and its height."}]
    sagent.run_turn("what is the tallest mountain?")
    assert len(server.requests) == 2
    naming = server.requests[1]
    assert naming.get("stream") in (None, False)                       # one plain, non-streaming call
    sent = json.dumps(naming["messages"])
    assert "what is the tallest mountain?" in sent and "Everest, 8,849 m." in sent
    assert "Title:" in sent and "Summary:" in sent                     # the format is asked for
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["title"] == "Tallest mountain"
    assert data["summary"] == "Answered with Everest and its height."
    assert store.list()[0].detail() == "Answered with Everest and its height."


def test_second_turn_does_not_call_the_model_again(sagent, server, store):
    server.script = [{"text": "one"}, {"text": "Title: T one\nSummary: S one."}, {"text": "two"}]
    sagent.run_turn("first")
    sagent.run_turn("second")
    assert len(server.requests) == 3                                   # the naming call did not repeat
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["summary"] == "S one." and data["title"] == "T one"     # kept across the later save


def test_resumed_session_is_not_named(sagent, server, store):
    store.save("old", [u("earlier work"), a("done")], "p", "m", [], "earlier work")
    sagent.resume(store.latest())
    server.script = [{"text": "continuing"}]
    sagent.run_turn("next")
    assert len(server.requests) == 1
    assert "summary" not in json.loads(store.path("old").read_text())


def test_no_naming_when_saving_is_off(sagent, server, store):
    sagent.save_sessions = False
    server.script = [{"text": "hi"}]
    sagent.run_turn("hello")
    assert len(server.requests) == 1


def test_config_knob_turns_naming_off(sagent, server, store, monkeypatch):
    from pycode import config
    monkeypatch.setattr(config, "load_config", lambda: {"chats_summary": False})
    server.script = [{"text": "hi there, a longer reply"}]
    sagent.run_turn("what is the tallest mountain?")
    assert len(server.requests) == 1
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["title"] == "what is the tallest mountain" and "summary" not in data    # heuristic title only


def test_naming_failure_never_breaks_the_turn(sagent, server, store):
    server.script = [{"text": "an answer"}, {"status": 500, "message": "boom"}]
    sagent.run_turn("what is the tallest mountain?")
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["title"] == "what is the tallest mountain" and "summary" not in data    # kept the heuristic, no raise
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]


def test_malformed_naming_reply_stores_nothing(sagent, server, store):
    server.script = [{"text": "an answer"}, {"text": "Sure! Here is a great title: Fixing things"}]
    sagent.run_turn("what is the tallest mountain?")
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["title"] == "what is the tallest mountain" and "summary" not in data


def test_partial_naming_reply_keeps_only_the_summary(sagent, server, store):
    server.script = [{"text": "an answer"}, {"text": "Summary: Just the summary."}]
    sagent.run_turn("what is the tallest mountain?")
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["title"] == "what is the tallest mountain" and data["summary"] == "Just the summary."


def test_missing_summary_line_keeps_the_model_title_only(sagent, server, store):
    server.script = [{"text": "an answer"}, {"text": "Title: Mountain height"}]
    sagent.run_turn("what is the tallest mountain?")
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["title"] == "Mountain height" and "summary" not in data


def test_name_session_skips_when_a_summary_is_already_stored(sagent, server, store):
    store.save("s1", [u("q"), a("r")], "p", "m", [], "q", summary="Already stored.")
    sagent.session_id = "s1"
    sagent.messages = [sagent.messages[0], u("q"), a("r")]
    sagent._turn_done = True
    assert sagent._name_session() is None
    assert server.requests == []


def test_no_naming_without_an_assistant_reply(sagent, server, store):
    # a turn that never produced an assistant message (only a user message is saved)
    sagent.messages = [sagent.messages[0], {"role": "user", "content": "hello"}]
    sagent._turn_done = True
    assert sagent._name_session() is None
    assert server.requests == []


def test_hostile_naming_reply_is_stored_clean(sagent, server, store):
    long_title = "Title: \x1b[31m" + "t " * 60 + "\x07\x1b[0m"
    long_summary = "Summary: \x1b[1m" + "s" * 400 + "\x1b[0m"
    server.script = [{"text": "an answer"}, {"text": long_title + "\n" + long_summary}]
    sagent.run_turn("what is the tallest mountain?")
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert "\x1b" not in data["title"] and "\x1b" not in data["summary"] and "\x07" not in data["title"]
    assert len(data["title"]) <= sessions.MAX_TITLE + 3 and data["title"].endswith("...")
    assert len(data["summary"]) <= sessions.MAX_SUMMARY + 3 and data["summary"].endswith("...")
    info = store.list()[0]
    assert info.detail() == data["summary"] and "\x1b" not in info.detail()


def test_client_exception_keeps_heuristic_title_and_does_not_raise(sagent, server, store):
    real, calls = sagent.client, []

    class FakeCompletions:
        def create(self, **kw):
            if kw.get("stream"):
                return real.chat.completions.create(**kw)
            calls.append(kw)
            raise RuntimeError("client exploded")

    class FakeClient:
        chat = type("Chat", (), {"completions": FakeCompletions()})()

        def with_options(self, **kw):
            return self

    sagent.client = FakeClient()
    server.script = [{"text": "an answer"}]
    sagent.run_turn("what is the tallest mountain?")
    assert len(calls) == 1                              # one attempt, no retry
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["title"] == "what is the tallest mountain" and "summary" not in data
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]


def test_naming_sends_only_the_first_exchange_truncated(sagent, server, store):
    server.script = [{"text": "R" * 5000}, {"text": "Title: Big one\nSummary: Big reply."}]
    sagent.run_turn("U" * 5000)
    naming = server.requests[1]
    text = naming["messages"][-1]["content"]
    assert "U" * 1000 in text and "U" * 1001 not in text
    assert "R" * 1000 in text and "R" * 1001 not in text
    assert len(text) < 2100
    data = json.loads(next(store.dir.glob("*.json")).read_text())
    assert data["title"] == "Big one" and data["summary"] == "Big reply."
    assert "Big one" in store.list()[0].label()


def test_resume_and_sessions_say_saving_is_off(sagent, store, capsys):
    store.save("old", [u("x"), a("y")], "p", "m", [], "x")
    sagent.save_sessions = False
    repl.handle_command(sagent, "/resume")
    assert "turned off" in capsys.readouterr().out
    assert sagent.session_id is None


def test_cli_restore_refuses_when_off(sagent):
    from argparse import Namespace
    from pycode import cli
    sagent.save_sessions = False
    out = cli.restore_session(sagent, Namespace(continue_session=True, resume=None, prompt=None))
    assert "turned off" in out[0] and "starting a new" in out[0]
    out = cli.restore_session(sagent, Namespace(continue_session=False, resume="", prompt=None))
    assert "turned off" in out[0]


def test_parser_has_no_session_flag():
    from pycode import cli
    assert cli.build_parser().parse_args(["--no-session"]).no_session is True
    assert cli.build_parser().parse_args([]).no_session is False


def test_sessions_list(sagent, store, capsys):
    store.save("20260101-000001-aaaa", [u("first thing"), a("ok")], "p", "m", [], "first thing")
    repl.handle_command(sagent, "/sessions")
    out = capsys.readouterr().out
    assert "20260101-000001-aaaa" in out and "first thing" in out and "2 msgs" in out


def test_sessions_list_empty(sagent, capsys):
    repl.handle_command(sagent, "/sessions")
    assert "No saved sessions" in capsys.readouterr().out


def test_sessions_clear_cancelled_keeps_files(sagent, store, monkeypatch, capsys):
    store.save("s1", [u("x"), a("y")], "p", "m", [], "x")
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "no")
    repl.handle_command(sagent, "/sessions clear")
    assert store.path("s1").exists() and "Nothing was moved" in capsys.readouterr().out


def test_sessions_clear_eof_cancels(sagent, store, monkeypatch):
    store.save("s1", [u("x"), a("y")], "p", "m", [], "x")

    def eof(*a, **k):
        raise EOFError
    monkeypatch.setattr(ui.console, "input", eof)
    repl.handle_command(sagent, "/sessions clear")
    assert store.path("s1").exists()


def test_sessions_clear_moves_to_trash(sagent, store, monkeypatch, capsys):
    store.save("s1", [u("x"), a("y")], "p", "m", [], "x")
    store.save("s2", [u("x"), a("y")], "p", "m", [], "x")
    other = SessionStore(store.root.parent / "elsewhere")
    other.save("keep", [u("x"), a("y")], "p", "m", [], "x")
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "yes")
    repl.handle_command(sagent, "/sessions clear")
    out = capsys.readouterr().out
    if "Could not move" in out:
        pytest.skip("no trash in this environment")
    assert not list(store.dir.glob("*.json")) and "Moved 2 file(s)" in out
    assert other.path("keep").exists()                    # other projects untouched
    assert sagent.save_sessions is False                  # the open conversation is not written straight back


def test_sessions_clear_never_hard_deletes_without_send2trash(sagent, store, monkeypatch, capsys):
    import builtins
    store.save("s1", [u("x"), a("y")], "p", "m", [], "x")
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "yes")
    real_import = builtins.__import__

    def fake_import(name, *args, **kw):
        if name == "send2trash":
            raise ImportError
        return real_import(name, *args, **kw)
    monkeypatch.setattr(builtins, "__import__", fake_import)
    repl.handle_command(sagent, "/sessions clear")
    assert store.path("s1").exists() and "Nothing was moved" in " ".join(capsys.readouterr().out.split())


def test_sessions_usage_on_bad_argument(sagent, capsys):
    repl.handle_command(sagent, "/sessions wipe")
    assert "Usage" in capsys.readouterr().out


def test_background_naming_does_not_block_and_still_names(sagent, server, store):
    import threading
    release = threading.Event()
    real = sagent._ask_name

    def slow(*args):
        release.wait(10)
        return real(*args) and ("Named later", "A summary.")

    sagent._ask_name = slow
    sagent.background_naming = True
    server.script = [{"text": "done"}, {"text": "Title: x\nSummary: y"}]
    sagent.run_turn("fix the login bug")
    assert sagent._naming_thread.is_alive()            # the turn returned without waiting
    assert store.load(sagent.session_id)["title"] == "fix the login bug"
    release.set()
    sagent._naming_thread.join(10)
    assert store.load(sagent.session_id)["title"] == "Named later"


def test_set_names_keeps_the_conversation_and_ignores_deleted_sessions(store):
    sid = store.new_id()
    store.save(sid, [{"role": "user", "content": "hi"}], "custom", "m", [], "hi")
    store.set_names(sid, "A title", "A summary.")
    data = store.load(sid)
    assert (data["title"], data["summary"], len(data["messages"])) == ("A title", "A summary.", 1)
    store.path(sid).unlink()
    store.set_names(sid, "Again")
    assert not store.path(sid).exists()
