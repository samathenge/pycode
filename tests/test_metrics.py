"""Session metrics: recorded per turn (tokens, time, cost), bounded, and shown by /metrics."""
from pycode import metrics, render, repl, ui


# -- the pure module -----------------------------------------------------------------------
def test_new_and_empty_report():
    m = metrics.new()
    assert m["turns"] == [] and m["total_in"] == 0 and m["cost_known"] is False
    lines = metrics.lines(m)
    assert len(lines) == 1 and "No turns yet" in lines[0]
    assert "No turns yet" in metrics.lines(None)[0]           # a missing record never raises


def test_record_accumulates_and_rounds():
    m = metrics.new()
    metrics.record(m, "  fix\n the  bug ", 1000, 200, 1.234, cost=0.0123)
    metrics.record(m, "second", 500, 100, 2.5)                # no cost: pricing not configured
    assert m["total_in"] == 1500 and m["total_out"] == 300
    assert m["seconds"] == 3.7
    assert m["turns"][0] == {"label": "fix the bug", "in": 1000, "out": 200, "seconds": 1.2, "cost": 0.0123}
    assert m["turns"][1]["cost"] is None
    assert m["cost_known"] is True and m["cost"] == 0.0123


def test_record_keeps_newest_rows_but_exact_totals():
    m = metrics.new()
    for i in range(metrics.MAX_TURNS + 20):
        metrics.record(m, f"t{i}", 10, 1, 0.1)
    assert len(m["turns"]) == metrics.MAX_TURNS
    assert m["turns"][-1]["label"] == f"t{metrics.MAX_TURNS + 19}"
    assert m["total_in"] == (metrics.MAX_TURNS + 20) * 10


def test_record_clamps_bad_numbers():
    m = metrics.new()
    metrics.record(m, None, -5, -1, -3)
    assert m["turns"][0] == {"label": "", "in": 0, "out": 0, "seconds": 0.0, "cost": None}
    assert metrics.record("not a dict", "x", 1, 1, 1) == "not a dict"


def test_lines_report():
    m = metrics.new()
    metrics.record(m, "make hello.py", 3000, 500, 65, cost=0.5)
    metrics.record(m, "fix it", 1000, 250, 5, cost=0.25)
    text = "\n".join(metrics.lines(m, pricing=(1.0, 2.0), model="fake", window=100_000))
    assert "Session metrics for fake" in text
    assert "2 turn(s), 1m 10s total" in text
    assert "4,000 in, 750 out" in text
    assert "$0.750" in text
    assert "average per turn: 2,000 in, 375 out" in text
    assert "4.0% of a 100,000-token context window" in text
    assert "slowest turn: 65.0s (make hello.py)" in text
    row = next(ln for ln in text.splitlines() if ln.strip().startswith("1."))
    assert "in   3,000" in row and "out     500" in row and "1m 05s" in row and "$0.500" in row and "make hello.py" in row


def test_lines_without_pricing_says_so():
    m = metrics.new()
    metrics.record(m, "x", 10, 5, 1)
    text = "\n".join(metrics.lines(m))
    assert "not computed" in text and "$" not in text


# -- through the agent ----------------------------------------------------------------------
def test_agent_records_each_turn(agent, server):
    server.script = [{"text": "hi", "usage": {"prompt_tokens": 5000, "completion_tokens": 7, "total_tokens": 5007}},
                     {"text": "again", "usage": {"prompt_tokens": 6000, "completion_tokens": 9, "total_tokens": 6009}}]
    agent.run_turn("hello")
    agent.run_turn("more")
    turns = agent.metrics["turns"]
    assert [t["in"] for t in turns] == [5000, 6000]
    assert [t["out"] for t in turns] == [7, 9]
    assert turns[0]["label"] == "hello"
    assert all(t["seconds"] >= 0 for t in turns)


def test_agent_records_cost_only_with_pricing(agent, server):
    server.script = [{"text": "hi", "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0, "total_tokens": 1_000_000}}]
    agent.run_turn("hello")
    assert agent.metrics["turns"][0]["cost"] is None           # no "pricing" in the config
    agent.pricing = (3.0, 15.0)
    server.script = [{"text": "hi", "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0, "total_tokens": 1_000_000}}]
    agent.run_turn("again")
    assert agent.metrics["turns"][1]["cost"] == 3.0
    assert agent.metrics["cost"] == 3.0


def test_agent_records_estimated_turn_without_usage(agent, server):
    server.script = [{"text": "hi"}]                          # the server reports no usage
    agent.run_turn("hello")
    row = agent.metrics["turns"][0]
    assert row["cost"] is None                               # an estimate is never turned into money
    assert row["in"] >= 0 and row["out"] >= 0


# -- the command ----------------------------------------------------------------------------
def test_metrics_command(agent, server, capsys):
    server.script = [{"text": "hi", "usage": {"prompt_tokens": 5000, "completion_tokens": 7, "total_tokens": 5007}}]
    agent.run_turn("hello")
    capsys.readouterr()
    assert repl.handle_command(agent, "/metrics") is None
    out = capsys.readouterr().out
    assert "Session metrics" in out and "5,000 in" in out and "hello" in out
    assert "metrics" in repl.BUILTIN_COMMANDS and "/metrics" in repl.HELP
