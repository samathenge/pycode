"""The configurable step limit (agent.max_steps, "max_steps" in the config, --max-steps). Offline: the fake server
scripts the rounds."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from pycode import agents as agents_mod
from pycode.agent import MAX_STEPS, resolve_max_steps
from pycode.agent import Agent
from pycode.subagent import SubAgent

ROOT = Path(__file__).resolve().parent.parent


# -- resolve_max_steps ---------------------------------------------------------------------------------------------

def test_the_default_is_still_40():
    assert MAX_STEPS == 40
    assert resolve_max_steps(None) == 40
    assert resolve_max_steps(None, None) == 40


@pytest.mark.parametrize("flag,cfg,expected", [
    (80, None, 80), (None, 80, 80), (80, 20, 80),                 # the flag beats the config
    (0, None, 5), (-3, None, 5), (None, 0, 5),                    # clamped into range
    (10 ** 6, None, 200), (None, 10 ** 9, 200),
    (5, None, 5), (200, None, 200), (4, None, 5), (201, None, 200),
    ("abc", None, 40), (None, "abc", 40), (True, None, 40), (None, True, 40),   # a bool is not a count
    (2.5, None, 40), (None, 2.5, 40), (None, [80], 40), (None, {"n": 80}, 40),
    ("abc", 60, 60),                                             # a bad flag falls through to the config
])
def test_resolve_max_steps(flag, cfg, expected):
    assert resolve_max_steps(flag, cfg) == expected


def test_resolve_never_raises_for_odd_values():
    for v in (None, "", " ", [], {}, object(), float("nan"), float("inf"), 10 ** 100, -10 ** 100, b"80"):
        n = resolve_max_steps(v, v)
        assert isinstance(n, int) and 5 <= n <= 200 or n == 40


# -- the loop --------------------------------------------------------------------------------------------------------

def test_the_agent_starts_at_40(agent):
    assert agent.max_steps == 40


def test_max_steps_80_lets_the_server_run_80_rounds_then_stops(agent, server, capsys):
    agent.max_steps = 80
    server.script = []
    server.default = {"tool_calls": [{"name": "list_dir", "args": {"path": "."}}]}
    agent.run_turn("go")
    out = " ".join(capsys.readouterr().out.split())      # the console wraps long lines; compare as one line
    assert len(server.requests) == 80
    assert 'Stopped after 80 steps (limit: "max_steps" = 80, default 40). Type "continue" to go on.' in out
    assert agent.turn_error == "stopped after 80 steps"


def test_the_default_stops_at_40_with_the_old_numbers(agent, server, capsys):
    server.default = {"tool_calls": [{"name": "list_dir", "args": {"path": "."}}]}
    agent.run_turn("go")
    out = capsys.readouterr().out
    assert len(server.requests) == 40
    m = re.search(r"Stopped after (\d+) steps", out)
    assert m and int(m.group(1)) == 40
    assert "max_steps" in out and "default 40" in out


def test_a_finished_turn_is_summarized_as_before(agent, server, capsys):
    server.script = [{"tool_calls": [{"name": "list_dir", "args": {"path": "."}}]}, {"text": "all done"}]
    agent.run_turn("go")
    out = capsys.readouterr().out
    assert "all done" in out and "Stopped after" not in out


def test_the_flag_beats_the_config(tmp_path, server):
    home, work = tmp_path / "h", tmp_path / "w"
    (home / ".pycode").mkdir(parents=True)
    work.mkdir()
    (home / ".pycode" / "config.json").write_text(json.dumps({"max_steps": 10, "providers": {"custom": {"api_key": "k"}}}))
    env = {k: v for k, v in __import__("os").environ.items() if not k.endswith("_API_KEY")}
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(ROOT))
    server.default = {"tool_calls": [{"name": "list_dir", "args": {"path": "."}}]}
    r = subprocess.run([sys.executable, "-m", "pycode", "--provider", "custom", "--base-url", server.url, "--model", "fake",
                        "--mode", "auto", "--max-steps", "6", "-p", "go"],
                       cwd=str(work), env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert len(server.requests) == 6, (len(server.requests), r.stdout[-500:])


def test_the_config_is_used_without_the_flag(tmp_path, server):
    home, work = tmp_path / "h", tmp_path / "w"
    (home / ".pycode").mkdir(parents=True)
    work.mkdir()
    (home / ".pycode" / "config.json").write_text(json.dumps({"max_steps": 7, "providers": {"custom": {"api_key": "k"}}}))
    env = {k: v for k, v in __import__("os").environ.items() if not k.endswith("_API_KEY")}
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(ROOT))
    server.default = {"tool_calls": [{"name": "list_dir", "args": {"path": "."}}]}
    r = subprocess.run([sys.executable, "-m", "pycode", "--provider", "custom", "--base-url", server.url, "--model", "fake",
                        "--mode", "auto", "-p", "go"],
                       cwd=str(work), env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert len(server.requests) == 7


def test_the_flag_accepts_odd_text_without_an_argparse_error():
    from pycode import cli
    for text in ("abc", "0", "-3", "2.5", "", "10**6"):
        args = cli.build_parser().parse_args(["--max-steps", text])
        n = resolve_max_steps(args.max_steps, None)
        assert isinstance(n, int) and (n == 40 or 5 <= n <= 200), (text, n)
    assert cli.build_parser().parse_args(["--max-steps", "80"]).max_steps == 80
    assert cli.build_parser().parse_args([]).max_steps is None


@pytest.mark.parametrize("bad", [0, -3, "abc", True, 2.5, 10 ** 6])
def test_invalid_values_never_raise_at_start(tmp_path, server, bad):
    home, work = tmp_path / "h", tmp_path / "w"
    (home / ".pycode").mkdir(parents=True)
    work.mkdir()
    (home / ".pycode" / "config.json").write_text(json.dumps({"max_steps": bad, "providers": {"custom": {"api_key": "k"}}}))
    server.script = [{"text": "ok"}]
    env = {k: v for k, v in __import__("os").environ.items() if not k.endswith("_API_KEY")}
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(ROOT))
    r = subprocess.run([sys.executable, "-m", "pycode", "--provider", "custom", "--base-url", server.url, "--model", "fake",
                        "--mode", "auto", "-p", "hi"],
                       cwd=str(work), env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert "ok" in r.stdout


def test_p_json_mode_still_reports_stopped_after_n_steps(tmp_path, server):
    home, work = tmp_path / "h", tmp_path / "w"
    (home / ".pycode").mkdir(parents=True)
    work.mkdir()
    (home / ".pycode" / "config.json").write_text(json.dumps({"providers": {"custom": {"api_key": "k"}}}))
    env = {k: v for k, v in __import__("os").environ.items() if not k.endswith("_API_KEY")}
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(ROOT))
    server.default = {"tool_calls": [{"name": "list_dir", "args": {"path": "."}}]}
    r = subprocess.run([sys.executable, "-m", "pycode", "--provider", "custom", "--base-url", server.url, "--model", "fake",
                        "--mode", "auto", "--max-steps", "5", "-p", "go", "--output-format", "json"],
                       cwd=str(work), env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 1
    obj = json.loads(r.stdout)
    assert obj["error"] == "stopped after 5 steps" and obj["is_error"] is True


# -- subagents are not affected --------------------------------------------------------------------------------------

def test_subagent_limits_are_unchanged(agent, server):
    defn = agents_mod.BUILTINS["explore"]
    sub = SubAgent(agent, defn)
    agent.max_steps = 200
    assert sub.max_steps == defn.max_steps == 15
    assert agents_mod.DEFAULT_STEPS == 15 and agents_mod.HARD_MAX_STEPS == 40
