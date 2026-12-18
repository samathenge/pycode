"""Prompt-cache awareness: a stable prefix, reuse statistics and cache-aware cost.

Providers that cache prompts (Anthropic, OpenAI, Gemini, ...) charge much less for the part of
the request they have already seen, but only when the beginning of the request is byte-for-byte
the same as last time. Two things follow:

* the system prompt is only rebuilt when what it says actually changed (skills, memory files,
  quiet mode, ...), so the cached prefix survives ordinary turns;
* usage that reports cached tokens is counted separately, so the session cost reflects what
  was really paid (new input tokens), and /metrics can show how much was reused.

Nothing here talks to the network: the fields are read from the usage object when a provider
sends them, and are zero otherwise (no cache, or a provider that does not report it).
"""
import hashlib
import json

MAX_TURNS = 20          # recent reuse rows kept for the report


def fingerprint(messages, tools=None, model=""):
    """A short hash of everything that must stay identical for a cached prefix to be reused:
    the model, the tool schemas and the message list as sent."""
    h = hashlib.sha256()
    h.update(str(model or "").encode("utf-8", "replace"))
    h.update(b"\x00tools\x00")
    h.update(json.dumps(tools or [], sort_keys=True, default=str).encode("utf-8", "replace"))
    h.update(b"\x00messages\x00")
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        h.update(json.dumps([m.get("role"), m.get("content"), m.get("tool_calls"), m.get("tool_call_id")],
                            sort_keys=True, default=str).encode("utf-8", "replace"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def _sig(m):
    """A stable, small signature of one message (role, content, tool calls, tool id)."""
    if not isinstance(m, dict):
        return ""
    return hashlib.sha256(json.dumps([m.get("role"), m.get("content"), m.get("tool_calls"), m.get("tool_call_id")],
                                     sort_keys=True, default=str).encode("utf-8", "replace")).hexdigest()[:16]


def common_prefix(a, b):
    """How many messages of two signature lists are the same, in order."""
    n = 0
    for x, y in zip(a or [], b or []):
        if x != y:
            break
        n += 1
    return n


def new():
    return {"prefix": None, "sigs": [], "turns": [], "cached_in": 0, "uncached_in": 0, "cache_hits": 0}


def _num(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else 0


def cached_tokens(usage):
    """Tokens the provider says it served from its prompt cache (0 when it reports nothing).

    Understands the shapes in use: prompt_tokens_details.cached_tokens (OpenAI and compatible
    servers), cache_read_input_tokens (Anthropic), cached_content_token_count (Gemini)."""
    if usage is None:
        return 0

    def get(src, key):
        if src is None:
            return None
        return src.get(key) if isinstance(src, dict) else getattr(src, key, None)

    for key in ("cache_read_input_tokens", "cached_content_token_count"):
        n = _num(get(usage, key))
        if n:
            return n
    return _num(get(get(usage, "prompt_tokens_details"), "cached_tokens"))


def note(record, messages, tools=None, model="", prompt_tokens=0, cached=0):
    """Record one model call: the request's fingerprint, its input tokens and how many were cached.
    Returns (prefix_broken, messages_in_common): prefix_broken is True when the new request no longer
    starts with the previous one (a growing conversation keeps its prefix, so appending is not a break)."""
    if not isinstance(record, dict):
        return False, 0
    sigs = [_sig(m) for m in messages or []]
    fp = fingerprint(messages, tools, model)
    shared = common_prefix(sigs, record.get("sigs"))
    first = record["prefix"] is None
    broken = not first and shared < len(record.get("sigs") or [])
    record["prefix"], record["sigs"] = fp, sigs
    prompt_tokens, cached = _num(prompt_tokens), min(_num(cached), _num(prompt_tokens))
    record["cached_in"] += cached
    record["uncached_in"] += prompt_tokens - cached
    if cached:
        record["cache_hits"] += 1
    record["turns"].append({"in": prompt_tokens, "cached": cached, "broken": broken})
    del record["turns"][:-MAX_TURNS]
    return broken, shared


def cost_of(pricing, prompt_tokens, completion_tokens, cached=0, cache_discount=None):
    """(total, new_input_cost, cached_input_cost, output_cost) for one call, or None without pricing.

    pricing: (input_per_million, output_per_million). cache_discount: the cached input price as a
    fraction of the input price (0.1 is typical); None means cached tokens are counted at full price."""
    if not pricing:
        return None
    pin, pout = pricing
    cached = min(_num(cached), _num(prompt_tokens))
    frac = 1.0 if cache_discount is None else max(0.0, min(1.0, float(cache_discount)))
    new_in = (prompt_tokens - cached) / 1e6 * pin
    cached_cost = cached / 1e6 * pin * frac
    out = _num(completion_tokens) / 1e6 * pout
    return new_in + cached_cost + out, new_in, cached_cost, out


def lines(record, pricing=None, cache_discount=None):
    """The prompt-cache part of /metrics: reuse totals and per-turn rows."""
    if not isinstance(record, dict) or not record.get("turns"):
        return []
    turns = record["turns"]
    total_in = record["cached_in"] + record["uncached_in"]
    share = 100 * record["cached_in"] / total_in if total_in else 0
    out = [f"  prompt cache: {record['cached_in']:,} of {total_in:,} input tokens reused ({share:.0f}%), "
           f"{record['cache_hits']} of {len(turns)} call(s) served from cache"]
    if pricing and cache_discount is not None and record["cached_in"]:
        saved = record["cached_in"] / 1e6 * pricing[0] * (1 - cache_discount)
        out.append(f"  saved by the cache: ${saved:.3f} (cached input at {cache_discount:.0%} of the input price)")
    for i, t in enumerate(turns[-5:], max(1, len(turns) - 4)):
        flag = "  prefix broken" if t["broken"] else ""
        out.append(f"  {i:>3}. in {t['in']:>7,}  cached {t['cached']:>7,}{flag}")
    if any(t["broken"] for t in turns):
        out.append("  (a broken prefix means the provider had to re-read the conversation: the system prompt or tools changed)")
    return out
