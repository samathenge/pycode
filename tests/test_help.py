import re

from pycode import repl


def test_help_keeps_literal_brackets_and_lists_every_command(agent, capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "300")
    from pycode import ui
    from rich.console import Console
    monkeypatch.setattr(ui, "console", Console(width=300))
    repl.handle_command(agent, "/help")
    out = capsys.readouterr().out
    assert "[project|local|user]" in out            # Rich must not swallow it as markup
    assert "[focus]" in out and "[filter]" in out
    for cmd in ("todos", "init", "memory", "resume", "sessions", "clear", "undo", "compact"):
        assert re.search(rf"/{cmd}\b", out), cmd
