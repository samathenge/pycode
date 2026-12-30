"""web_search with no backend: the model is sent to a connected MCP search/browser tool first. Which tool that is, is the model's
call, so pycode only changes web_search's description and error, per request. The fake MCP server is the one from test_mcp."""
import pytest

from pycode import config, websearch
from pycode import tools as T
from test_mcp import call, entry, make_sub, script, start  # noqa: F401  (fixtures and helpers)

PLAIN = T.TOOLS["web_search"][1]["function"]["description"]


def desc(schemas):
    return next(s["function"]["description"] for s in schemas if s["function"]["name"] == "web_search")


def names(schemas):
    return [s["function"]["name"] for s in schemas]


def use_backend(value):
    cfg = config.load_config()
    cfg["search"] = {"backend": value} if value else {}
    config.write_config(cfg)


def assert_plain(agent):
    assert desc(agent._tool_schemas()) == PLAIN
    out = call(agent, "web_search", {"query": "q"})
    assert out == f"Error: {websearch.not_configured_error()}" and "MCP" not in out


def assert_fallback(agent):
    d = desc(agent._tool_schemas())
    assert d == websearch.MCP_FALLBACK_DESCRIPTION
    out = call(agent, "web_search", {"query": "q"})
    for text in (d, out.removeprefix("Error: ")):
        assert "not configured" in text.lower() and "MCP search or browser tool" in text
        assert "tell the user" in text and "/search backend" in text and "/search key" in text
    assert out.startswith("Error: web_search is not configured")


@pytest.mark.parametrize("manager", [False, True])
def test_unconfigured_without_mcp_tools_is_unchanged(agent, start, manager):
    if manager:                                    # a manager with no servers offers nothing
        agent.mcp = start({})
    assert_plain(agent)


def test_unconfigured_with_mcp_tools(agent, start, script, monkeypatch):
    agent.mcp = start({"s": entry(script)})
    called = []
    monkeypatch.setattr(agent.mcp, "call", lambda *a: called.append(a))
    assert_fallback(agent)
    assert not called                              # pycode never calls an MCP tool by itself
    assert "web_search" in names(agent._tool_schemas())
    assert desc(T.schemas()) == PLAIN              # the shared definition was not edited


def test_the_request_to_the_model_carries_the_fallback(agent, server, start, script):
    agent.mcp = start({"s": entry(script)})
    agent.run_turn("hi")
    sent = server.requests[0]["tools"]
    assert desc(sent) == websearch.MCP_FALLBACK_DESCRIPTION and "mcp__s__echo" in names(sent)


@pytest.mark.parametrize("backend", ["brave", "duckduckgo"])      # brave has no key here: chosen is what counts
def test_configured_with_mcp_tools_is_unchanged(agent, start, script, monkeypatch, backend):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    agent.mcp = start({"s": entry(script)})
    use_backend(backend)
    assert desc(agent._tool_schemas()) == PLAIN


def test_configuring_search_mid_session(agent, start, script):
    agent.mcp = start({"s": entry(script)})
    assert desc(agent._tool_schemas()) == websearch.MCP_FALLBACK_DESCRIPTION
    use_backend("duckduckgo")
    assert desc(agent._tool_schemas()) == PLAIN
    use_backend(None)
    assert_fallback(agent)


def test_late_connect_reload_and_disconnect(agent, start, script):
    agent.mcp = start({})
    assert_plain(agent)
    config.write_config({"mcpServers": {"s": entry(script)}})
    agent.mcp.reload()
    assert agent.mcp.wait(20)
    assert_fallback(agent)
    agent.mcp.shutdown()
    assert_plain(agent)


@pytest.mark.parametrize("tools, fallback", [(("web_search", "mcp__s__echo"), True), (("*", "mcp__s"), True),
                                             (("web_search",), False), (("*",), False)])
def test_subagent_is_judged_by_its_own_mcp_tools(agent, start, script, tools, fallback):
    agent.mcp = start({"s": entry(script)})
    agent.mode = "auto"
    (assert_fallback if fallback else assert_plain)(make_sub(agent, tools))


def test_plan_mode_gains_nothing(agent, start, script):
    agent.mcp = start({"s": entry(script)})
    agent.mode = "plan"
    for a in (agent, make_sub(agent, ("*", "mcp__s"))):
        sent = names(a._tool_schemas())
        assert "web_search" not in sent and not any(n.startswith("mcp__") for n in sent)


def test_system_prompt_defers_to_the_description(agent):
    p = agent.messages[0]["content"]
    assert "web_search (unless its description says otherwise)" in p and "as their descriptions direct" in p
