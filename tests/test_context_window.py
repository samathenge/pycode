"""Context window size (source, server lookup, hint) and the compaction guards. Offline."""
import argparse
import copy

import pytest
from rich.console import Console

from pycode import cli, inputline, repl, ui
from pycode import context as C
from pycode.providers import server_context_window


def args(window=None):
    return argparse.Namespace(window=window)


# -- source and priority ------------------------------------------------------------------------------
def test_window_priority_flag_provider_config_global_then_assumed():
    cfg = {"context_window": 30_000, "providers": {"custom": {"window": 20_000}}}
    assert cli.resolve_window(cfg, "custom", "http://x/v1", args(10_000)) == (10_000, "flag")
    assert cli.resolve_window(cfg, "custom", "http://x/v1", args()) == (20_000, "provider config")
    assert cli.resolve_window({"context_window": 30_000}, "custom", "http://x/v1", args()) == (30_000, "config")
    assert cli.resolve_window({}, "custom", "http://localhost:20128/v1", args()) == (16_000, "assumed")
    assert cli.resolve_window({}, "ollama", "http://example.com/v1", args()) == (16_000, "assumed")
    assert cli.resolve_window({}, "openai", "https://api.openai.com/v1", args()) == (100_000, "assumed")
    assert cli.default_window({}, "openai", "https://x/v1", args()) == 100_000


def test_explicit_window_beats_the_server(agent, monkeypatch, capsys):
    monkeypatch.setattr(cli, "server_context_window", lambda *a, **k: pytest.fail("must not ask the server"))
    agent.window_source = "config"
    cli.settle_window(agent)
    assert agent.window == 100_000 and agent.window_source == "config"


def test_server_window_is_used_when_nothing_is_configured(agent, monkeypatch):
    monkeypatch.setattr(cli, "server_context_window", lambda client, model: 131_072)
    agent.window, agent.window_source = 16_000, "assumed"
    cli.settle_window(agent)
    assert (agent.window, agent.window_source) == (131_072, "server")


def test_assumed_hint_is_printed_once_and_only_when_assumed(agent, monkeypatch, capsys):
    monkeypatch.setattr(ui, "console", Console(width=300))
    monkeypatch.setattr(cli, "server_context_window", lambda client, model: None)
    agent.window, agent.window_source = 16_000, "assumed"
    cli.settle_window(agent)
    out = capsys.readouterr().out
    assert out.count("Context window assumed: 16,000 tokens.") == 1
    assert "/window <tokens>" in out and "context_window" in out
    cli.settle_window(agent, quiet=True)                      # structured output: nothing printed
    assert capsys.readouterr().out == ""
    agent.window_source = "flag"
    cli.settle_window(agent)
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(cli, "server_context_window", lambda client, model: 64_000)
    agent.window_source = "assumed"
    cli.settle_window(agent)                                   # known from the server: no hint
    assert capsys.readouterr().out == ""


def test_banner_context_window_commands_and_toolbar(agent, monkeypatch, capsys):
    monkeypatch.setattr(ui, "console", Console(width=300))
    agent.window, agent.window_source = 16_000, "assumed"
    repl.banner(agent)
    assert "window 16,000 (assumed)" in capsys.readouterr().out
    assert "?" in inputline.toolbar_text(agent, 120).split("ctx")[1].split()[0]
    repl.handle_command(agent, "/context")
    assert "assumed" in capsys.readouterr().out
    repl.handle_command(agent, "/window")
    out = capsys.readouterr().out
    assert "16,000" in out and "assumed" in out
    repl.handle_command(agent, "/window 32000")
    out = capsys.readouterr().out
    assert "32,000" in out and "/window" in out
    assert agent.window_source == "command"
    assert "?" not in inputline.toolbar_text(agent, 120).split("ctx")[1].split()[0]
    repl.banner(agent)
    out = capsys.readouterr().out
    assert "window 32,000" in out and "assumed" not in out
    agent.window_source = "server"
    repl.handle_command(agent, "/context")
    assert "reported by the server" in capsys.readouterr().out


# -- server lookup with a fake client ---------------------------------------------------------------------
class FakeClient:
    def __init__(self, routes):
        self.routes, self.paths = routes, []

    def with_options(self, **kw):
        self.opts = kw
        return self

    def get(self, path, cast_to=object):
        self.paths.append(path)
        r = self.routes.get(path)
        if isinstance(r, BaseException):
            raise r
        if r is None:
            raise KeyError(path)
        return r


@pytest.mark.parametrize("key", ["context_length", "context_window", "max_context_length", "max_model_len", "max_input_tokens"])
def test_lookup_reads_each_key_from_the_model_entry(key):
    c = FakeClient({"/models/m1": {"id": "m1", key: 32_768}})
    assert server_context_window(c, "m1") == 32_768
    assert c.paths == ["/models/m1"] and c.opts["max_retries"] == 0 and c.opts["timeout"] <= 3.0


def test_lookup_reads_nested_keys():
    assert server_context_window(FakeClient({"/models/m": {"top_provider": {"context_length": 200_000}}}), "m") == 200_000
    assert server_context_window(FakeClient({"/models/m": {"capabilities": {"max_input_tokens": 8_192}}}), "m") == 8_192


def test_lookup_falls_back_to_the_models_list():
    c = FakeClient({"/models": {"data": [{"id": "other", "context_length": 4_000}, {"id": "m", "max_model_len": 65_536}]}})
    assert server_context_window(c, "m") == 65_536
    assert c.paths == ["/models/m", "/models"]
    c = FakeClient({"/models/m": {"object": "list", "data": [{"id": "x", "context_length": 5_000}]},   # a list answered instead
                    "/models": {"data": [{"id": "m", "context_length": 9_000}]}})
    assert server_context_window(c, "m") == 9_000


def test_router_alias_not_in_the_list_stays_unknown():
    c = FakeClient({"/models": {"data": [{"id": "gpt-x", "context_length": 128_000}, {"id": "small", "context_length": 8_192}]}})
    assert server_context_window(c, "my-router-alias") is None


@pytest.mark.parametrize("bad", [0, -5, 999, 10_000_001, 10 ** 12, "lots", "8192", None, True, 3.5, [], {}])
def test_lookup_rejects_bogus_values(bad):
    assert server_context_window(FakeClient({"/models/m": {"id": "m", "context_length": bad}, "/models": {"data": []}}), "m") is None
    assert server_context_window(FakeClient({"/models": {"data": [{"id": "m", "context_length": bad}]}}), "m") is None


def test_lookup_accepts_the_limits():
    assert server_context_window(FakeClient({"/models/m": {"context_length": 1_000}}), "m") == 1_000
    assert server_context_window(FakeClient({"/models/m": {"context_length": 10_000_000}}), "m") == 10_000_000


def test_lookup_never_raises():
    for exc in (TimeoutError("slow"), ConnectionError("down"), ValueError("x"), RuntimeError("y")):
        assert server_context_window(FakeClient({"/models/m": exc, "/models": exc}), "m") is None
    assert server_context_window(FakeClient({"/models/m": "<html>", "/models": "<html>"}), "m") is None
    assert server_context_window(FakeClient({"/models": {"data": "nope"}}), "m") is None
    assert server_context_window(object(), "m") is None


def test_lookup_stops_when_the_time_is_up(monkeypatch):
    import time
    t = iter([0.0, 10.0, 10.0, 10.0])
    monkeypatch.setattr(time, "monotonic", lambda: next(t))
    c = FakeClient({"/models/m": {"context_length": 8_192}})
    assert server_context_window(c, "m") is None and c.paths == []


# -- compaction ------------------------------------------------------------------------------------------------
def big(n=9000):
    return ("head-" + "z" * n + "-tail")


def tool_turn(i, size=9000):
    return [{"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function",
             "function": {"name": "read_file", "arguments": "{\"path\": \"f%d\"}" % i}}]},
            {"role": "tool", "tool_call_id": f"c{i}", "content": big(size)}]


def loaded_agent(agent, window=16_000, turns=6, size=9000):
    agent.window = window
    agent.messages.append({"role": "user", "content": "old question"})
    agent.messages.append({"role": "assistant", "content": "old answer"})
    agent.messages.append({"role": "user", "content": "THE LATEST REQUEST"})
    for i in range(turns):
        agent.messages += tool_turn(i, size)
    return agent


def valid(messages):
    assert C.first_problem(messages[1:]) is None, C.first_problem(messages[1:])


class Summ:
    def __init__(self, text="short summary"):
        self.n, self.text = 0, text

    def __call__(self, client, model, msgs, focus=None):
        self.n += 1
        self.seen = msgs
        return self.text


def test_shrink_tool_results_keeps_structure_and_only_changes_tool_content():
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": big()}] + tool_turn(1) + tool_turn(2, 100)
    before = copy.deepcopy(msgs)
    out = C.shrink_tool_results(msgs, 1)
    assert msgs == before                                       # input untouched
    assert [(m["role"], m.get("tool_call_id"), m.get("tool_calls")) for m in out] == [(m["role"], m.get("tool_call_id"), m.get("tool_calls")) for m in msgs]
    assert out[1]["content"] == msgs[1]["content"]              # user text is never shortened
    t = out[3]["content"]
    assert t.startswith("head-") and t.endswith("-tail") and "[output truncated: " in t and "characters omitted]" in t
    assert len(t) < 4000 and out[5]["content"] == msgs[5]["content"]


def test_summary_input_and_big_tail_are_shortened_without_breaking_structure(agent, monkeypatch):
    summ = Summ()
    monkeypatch.setattr(C, "summarize", summ)
    loaded_agent(agent, turns=2)
    for i in range(2, 6):
        agent.messages += tool_turn(i)
    agent.messages.append({"role": "user", "content": "follow-up"})
    system, last = dict(agent.messages[0]), dict(agent.messages[-1])
    agent.window = 12_000
    agent.compact(manual=True)
    valid(agent.messages)
    assert agent.messages[0] == system
    assert last["content"] in str(agent.messages[-1]["content"])
    assert all(len(str(m["content"])) < 5000 for m in agent.messages if m["role"] == "tool")
    assert all(len(str(m.content if hasattr(m, "content") else m["content"])) < 5000 for m in summ.seen if m["role"] == "tool")


def test_latest_user_message_is_never_summarized_away_in_a_long_tool_loop(agent, monkeypatch):
    summ = Summ()
    monkeypatch.setattr(C, "summarize", summ)
    loaded_agent(agent, turns=12, size=200)
    agent.compact(manual=True)
    assert any("THE LATEST REQUEST" in str(m["content"]) for m in agent.messages if m["role"] == "user")
    valid(agent.messages)
    assert not any("THE LATEST REQUEST" in str(m["content"]) for m in summ.seen)


def test_fallback_keeps_system_and_latest_user_and_pairs(agent):
    loaded_agent(agent, turns=20, size=2000)
    agent.messages[0] = {"role": "system", "content": "SYSTEM"}
    C.truncate_fallback(agent.messages, 500)
    assert agent.messages[0]["content"] == "SYSTEM"
    assert any(m["role"] == "user" and "THE LATEST REQUEST" in str(m["content"]) for m in agent.messages)
    valid(agent.messages)


def test_a_loop_of_huge_tool_results_summarizes_at_most_once_per_turn(agent, monkeypatch):
    summ = Summ("S " * 40)
    monkeypatch.setattr(C, "summarize", summ)
    loaded_agent(agent, window=16_000, turns=8)
    for _ in range(6):                                          # six model steps in one user turn
        agent.compact_if_needed()
        agent.messages += tool_turn(len(agent.messages), 9000)
    assert summ.n <= 1
    valid(agent.messages)
    assert any("THE LATEST REQUEST" in str(m["content"]) for m in agent.messages)


def test_summary_that_does_not_help_is_discarded_and_not_retried_until_growth(agent, monkeypatch):
    summ = Summ("W" * 60_000)                                   # bigger than anything it replaced
    monkeypatch.setattr(C, "summarize", summ)
    loaded_agent(agent, window=16_000, turns=8)
    agent._turn_summarized = False
    msg = agent.compact()
    assert summ.n == 1 and "Context summarized" not in msg and "without a summary" in msg
    assert not any("W" * 1000 in str(m["content"]) for m in agent.messages)
    assert agent._summary_gate >= agent.context_tokens() + int(16_000 * 0.2) - 5
    valid(agent.messages)
    # next user turn: still below the gate -> no new summary attempt
    agent._turn_summarized = False
    agent.messages.append({"role": "user", "content": "next request"})
    agent.compact_if_needed()
    assert summ.n == 1
    # grow the context by more than 20% of the window: the summary is tried again
    agent.messages += [{"role": "assistant", "content": "x" * 40_000}, {"role": "user", "content": "again"}]
    agent._turn_summarized = False
    agent.compact()
    assert summ.n == 2


def test_summary_that_saves_less_than_ten_percent_is_discarded(agent, monkeypatch):
    summ = Summ("tiny")
    monkeypatch.setattr(C, "summarize", summ)
    agent.window = 100_000
    for i in range(4):
        agent.messages += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
    agent.messages.append({"role": "user", "content": "last"})
    before = copy.deepcopy(agent.messages)
    line = agent.compact()                                      # system prompt dominates: well under a 10% drop
    assert summ.n == 1 and "Context summarized" not in line
    assert not any("tiny" in str(m["content"]) for m in agent.messages)
    assert [m["content"] for m in agent.messages][-1] == "last" and len(agent.messages) == len(before)


def test_second_turn_does_not_summarize_again_and_hysteresis_target(agent, monkeypatch):
    summ = Summ("short summary")
    monkeypatch.setattr(C, "summarize", summ)
    loaded_agent(agent, window=16_000, turns=8)
    agent.compact()
    assert summ.n == 1 and agent.context_tokens() <= 16_000 * 0.5 + 100
    agent._turn_summarized = True                               # same turn: no second summary
    agent.messages += tool_turn(50) + tool_turn(51)
    agent.compact()
    assert summ.n == 1


def test_manual_compact_always_tries_to_summarize_once(agent, monkeypatch):
    summ = Summ("MANUAL SUMMARY")
    monkeypatch.setattr(C, "summarize", summ)
    for i in range(10):
        agent.messages += [{"role": "user", "content": f"question {i} " + "x" * 500}, {"role": "assistant", "content": f"answer {i} " + "y" * 500}]
    agent._turn_summarized = True
    agent._summary_gate = 10 ** 9                               # automatic summaries are blocked
    line = agent.compact(manual=True)
    assert summ.n == 1 and line.startswith("Context summarized")
    assert any("MANUAL SUMMARY" in str(m["content"]) for m in agent.messages)
    assert agent._summary_gate == 0


def test_automatic_truncation_prints_a_different_line(agent, monkeypatch, capsys):
    monkeypatch.setattr(ui, "console", Console(width=300))
    monkeypatch.setattr(C, "summarize", Summ("W" * 60_000))
    loaded_agent(agent, window=16_000, turns=8)
    agent.compact_if_needed()
    out = capsys.readouterr().out
    assert "Context shortened without a summary" in out and "Context summarized" not in out
