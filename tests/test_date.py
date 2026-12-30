"""The system prompt states today's local date, and keeps it right past midnight."""
import datetime
import re

from pycode import agent as agent_mod
from pycode import agents
from pycode.sessions import SessionStore
from pycode.subagent import SubAgent


class Clock:
    def __init__(self, monkeypatch):
        self.day = datetime.date(2026, 12, 31)
        clock = self

        class Date(datetime.date):
            @classmethod
            def today(cls):
                return clock.day

        monkeypatch.setattr(agent_mod.datetime, "date", Date)

    def midnight(self):
        self.day = datetime.date(2027, 1, 1)      # the month and year change too


def system(request):
    return request["messages"][0]["content"]


def dates(prompt):
    return re.findall(r"Today's date: (.*)", prompt)


def test_prompt_states_the_date_only(ws, monkeypatch):
    Clock(monkeypatch)
    assert dates(agent_mod.build_system_prompt(ws)) == ["2026-12-31"]


def test_same_day_is_identical_and_midnight_changes_only_the_date(agent, server, monkeypatch):
    clock = Clock(monkeypatch)
    agent.reset()
    agent.run_turn("one")
    agent.run_turn("two")
    clock.midnight()
    agent.run_turn("three")
    first, second, third = [system(r) for r in server.requests if r.get("tools")]
    assert first == second
    assert dates(third) == ["2027-01-01"]
    assert third == second.replace("2026-12-31", "2027-01-01")


def test_midnight_in_the_middle_of_a_turn(agent, server, monkeypatch):
    clock = Clock(monkeypatch)
    agent.reset()
    server.script = [{"tool_calls": [{"name": "list_dir", "args": {"path": "."}}]}, {"text": "done"}]
    run = agent.exec_tool
    monkeypatch.setattr(agent, "exec_tool", lambda call: (clock.midnight(), run(call))[1])
    agent.run_turn("go")
    assert [dates(system(r)) for r in server.requests if r.get("tools")] == [["2026-12-31"], ["2027-01-01"]]


def test_resumed_session_gets_the_new_date(agent, server, ws, monkeypatch):
    clock = Clock(monkeypatch)
    agent.reset()
    agent.sessions = SessionStore(ws.root)
    agent.run_turn("hello")
    clock.midnight()
    agent.resume(agent.sessions.latest())
    assert dates(agent.messages[0]["content"]) == ["2027-01-01"]
    agent.run_turn("again")
    assert dates(system([r for r in server.requests if r.get("tools")][-1])) == ["2027-01-01"]


def test_subagent_gets_the_date_and_follows_midnight(agent, server, monkeypatch):
    clock = Clock(monkeypatch)
    sub = SubAgent(agent, agents.BUILTINS["explore"])
    assert dates(sub.messages[0]["content"]) == ["2026-12-31"]
    clock.midnight()
    sub.run("look")
    assert dates(system(server.requests[-1])) == ["2027-01-01"]


def test_a_date_written_in_a_memory_file_is_left_alone(agent, server, ws, monkeypatch):
    clock = Clock(monkeypatch)
    (ws.root / "PYCODE.md").write_text("- Today's date: 1999-01-01\n", encoding="utf-8")
    agent.reset()
    clock.midnight()
    agent.run_turn("hi")
    assert dates(system([r for r in server.requests if r.get("tools")][-1])) == ["2027-01-01", "1999-01-01"]
