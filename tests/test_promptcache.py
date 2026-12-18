"""Prompt-cache awareness: stable prefix fingerprinting, reuse statistics and cache-aware cost."""
from types import SimpleNamespace

from pycode import promptcache as pc


# -- usage shapes --------------------------------------------------------------------------
def test_cached_tokens_reads_the_known_shapes():
    assert pc.cached_tokens(None) == 0
    assert pc.cached_tokens(SimpleNamespace(prompt_tokens=10)) == 0
    openai_style = SimpleNamespace(prompt_tokens=100, prompt_tokens_details=SimpleNamespace(cached_tokens=60))
    assert pc.cached_tokens(openai_style) == 60
    assert pc.cached_tokens(SimpleNamespace(cache_read_input_tokens=42)) == 42
    assert pc.cached_tokens(SimpleNamespace(cached_content_token_count=7)) == 7
    assert pc.cached_tokens({"prompt_tokens_details": {"cached_tokens": 5}}) == 5
    assert pc.cached_tokens(SimpleNamespace(cache_read_input_tokens=-3)) == 0      # nonsense is ignored


# -- fingerprinting ------------------------------------------------------------------------
def test_fingerprint_is_stable_and_sensitive():
    msgs = [{"role": "user", "content": "hi"}]
    a = pc.fingerprint(msgs, [{"name": "bash"}], "m")
    assert a == pc.fingerprint([dict(m) for m in msgs], [{"name": "bash"}], "m")
    assert a != pc.fingerprint(msgs, [{"name": "bash"}], "other-model")
    assert a != pc.fingerprint(msgs, [{"name": "read_file"}], "m")
    assert a != pc.fingerprint(msgs + [{"role": "assistant", "content": "x"}], [{"name": "bash"}], "m")


def test_note_tracks_prefix_breaks_and_reuse():
    rec = pc.new()
    msgs = [{"role": "user", "content": "one"}]
    assert pc.note(rec, msgs, prompt_tokens=100, cached=0) == (False, 0)
    broken, shared = pc.note(rec, msgs + [{"role": "assistant", "content": "a"}, {"role": "user", "content": "two"}],
                             prompt_tokens=200, cached=150)
    assert broken is False and shared == 1                  # same prefix, extended conversation: the cache still works
    broken, shared = pc.note(rec, [{"role": "system", "content": "new"}, {"role": "user", "content": "one"}],
                             prompt_tokens=120, cached=0)
    assert broken is True and shared == 0                   # the prefix itself was rewritten
    assert rec["cached_in"] == 150 and rec["uncached_in"] == 270 and rec["cache_hits"] == 1


def test_note_clamps_and_never_raises():
    rec = pc.new()
    pc.note(rec, None, prompt_tokens=-5, cached=10 ** 9)    # cached can never exceed the prompt
    assert rec["turns"][0] == {"in": 0, "cached": 0, "broken": False}
    assert pc.note(None, [], prompt_tokens=1) == (False, 0)


def test_note_keeps_recent_turns():
    rec = pc.new()
    for i in range(pc.MAX_TURNS + 5):
        pc.note(rec, [{"role": "user", "content": str(i)}], prompt_tokens=1)
    assert len(rec["turns"]) == pc.MAX_TURNS


# -- cost ----------------------------------------------------------------------------------
def test_cost_of():
    assert pc.cost_of(None, 100, 10) is None
    total, new_in, cached, out = pc.cost_of((3.0, 15.0), 1_000_000, 0)
    assert (round(new_in, 6), cached, out, round(total, 6)) == (3.0, 0.0, 0.0, 3.0)
    total, new_in, cached, out = pc.cost_of((3.0, 15.0), 1_000_000, 0, cached=800_000, cache_discount=0.1)
    assert round(new_in, 6) == 0.6 and round(cached, 6) == 0.24 and round(total, 6) == 0.84
    # no discount configured: cached tokens count at full price (never cheaper than reality)
    assert round(pc.cost_of((3.0, 15.0), 1_000_000, 0, cached=800_000)[0], 6) == 3.0
    assert pc.cost_of((3.0, 15.0), 0, 1_000_000, cached=5)[3] == 15.0


# -- report --------------------------------------------------------------------------------
def test_lines_report():
    rec = pc.new()
    pc.note(rec, [{"role": "user", "content": "a"}], prompt_tokens=1000, cached=900)
    pc.note(rec, [{"role": "user", "content": "b"}], prompt_tokens=1000, cached=800)
    text = "\n".join(pc.lines(rec, pricing=(3.0, 15.0), cache_discount=0.1))
    assert "1,700 of 2,000 input tokens reused (85%)" in text
    assert "2 of 2 call(s) served from cache" in text
    assert "saved by the cache: $0.005" in text             # 1,700 * $3/M * 0.9
    assert "prefix broken" in text                          # the second request had a different prefix
    assert pc.lines(pc.new()) == [] and pc.lines(None) == []


# -- through the agent ---------------------------------------------------------------------
def test_agent_records_cache_usage(agent, server):
    usage = {"prompt_tokens": 1000, "completion_tokens": 10, "total_tokens": 1010}
    server.script = [{"text": "hi", "usage": usage}]
    agent.run_turn("hello")
    assert agent.cache["turns"][0]["in"] == 1000
    assert agent.cache["turns"][0]["cached"] == 0            # the fake server reports no cache details
    assert agent.cache["prefix"] is not None


def test_session_cost_uses_the_cache_discount(agent, server):
    agent.pricing = (3.0, 15.0)
    agent.total_in, agent.total_out = 1_000_000, 0
    assert agent.session_cost() == 3.0
    agent.cache["cached_in"] = 800_000
    agent.cache_discount = 0.1
    assert round(agent.session_cost(), 6) == 0.84
