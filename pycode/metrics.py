"""Session metrics: what each turn cost in tokens, time and money, kept for /metrics.

The counts come from what the provider reports (usage in agent.total_in/total_out) plus a
clock around each turn. Nothing here talks to the network or writes to disk: the record
lives on the Agent (agent.metrics) for the life of the session, so /metrics can show
per-turn rows, totals and averages without re-parsing the conversation.

Cost is only computed when the user configured "pricing" (see render.parse_pricing);
otherwise the cost fields stay None and are simply not shown.
"""
from . import render, ui

MAX_TURNS = 500          # a very long session keeps its newest rows; totals stay exact
MAX_LABEL = 60


def new():
    return {"turns": [], "total_in": 0, "total_out": 0, "cost": 0.0, "cost_known": False,
            "started": None, "seconds": 0.0}


def _clean_label(text):
    return " ".join(str(text or "").split())[:MAX_LABEL]


def record(metrics, label, tokens_in, tokens_out, seconds, cost=None):
    """Add one turn. tokens_in/out are ints (0 when the provider reports no usage); cost is
    a float or None when no pricing is configured. Returns the metrics dict."""
    if not isinstance(metrics, dict):
        return metrics
    tokens_in, tokens_out = max(0, int(tokens_in or 0)), max(0, int(tokens_out or 0))
    seconds = max(0.0, float(seconds or 0.0))
    row = {"label": _clean_label(label), "in": tokens_in, "out": tokens_out, "seconds": round(seconds, 1),
           "cost": None if cost is None else round(float(cost), 6)}
    metrics["turns"].append(row)
    del metrics["turns"][:-MAX_TURNS]
    metrics["total_in"] += tokens_in
    metrics["total_out"] += tokens_out
    metrics["seconds"] = round(metrics.get("seconds", 0.0) + seconds, 1)
    if cost is not None:
        metrics["cost"] = round(metrics.get("cost", 0.0) + float(cost), 6)
        metrics["cost_known"] = True
    return metrics


def _fmt_seconds(s):
    s = int(round(s or 0))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60:02d}s"
    return f"{s // 3600}h {s % 3600 // 60:02d}m"


def lines(metrics, pricing=None, model="", window=None):
    """The /metrics report as plain lines (no markup). Empty session is one friendly line."""
    if not isinstance(metrics, dict) or not metrics.get("turns"):
        return ["No turns yet. Tokens, time and cost are recorded as you chat; /metrics shows them."]
    turns = metrics["turns"]
    out = [f"Session metrics for {model}" if model else "Session metrics"]
    out.append(f"  {len(turns)} turn(s), {_fmt_seconds(metrics['seconds'])} total")
    out.append(f"  tokens: {metrics['total_in']:,} in, {metrics['total_out']:,} out")
    if metrics.get("cost_known"):
        out.append(f"  cost:   {render.fmt_cost(metrics['cost'])} (from your \"pricing\" setting)")
    else:
        out.append("  cost:   not computed (set \"pricing\" in ~/.pycode/config.json)")
    avg_in = metrics["total_in"] / len(turns)
    avg_out = metrics["total_out"] / len(turns)
    out.append(f"  average per turn: {avg_in:,.0f} in, {avg_out:,.0f} out, {_fmt_seconds(metrics['seconds'] / len(turns))}")
    if window:
        share = 100 * metrics["total_in"] / window if window else 0
        out.append(f"  {share:.1f}% of a {window:,}-token context window was sent in total")
    slowest = max(turns, key=lambda t: t["seconds"])
    if slowest["seconds"] > 0:
        out.append(f"  slowest turn: {slowest['seconds']:.1f}s ({slowest['label'] or 'no prompt'})")
    out.append("")
    out.append("  last turns (newest last):")
    for i, t in enumerate(turns[-10:], max(1, len(turns) - 9)):
        cost = f"  {render.fmt_cost(t['cost'])}" if t.get("cost") is not None else ""
        out.append(f"  {i:>3}. in {t['in']:>7,}  out {t['out']:>7,}  {_fmt_seconds(t['seconds']):>7}{cost}  {t['label'] or '(no prompt)'}")
    if len(turns) > 10:
        out.append(f"  ({len(turns) - 10} earlier turns not shown)")
    return out


def render_metrics(agent):
    """Print /metrics for an agent."""
    from . import promptcache
    text = "\n".join(lines(getattr(agent, "metrics", None), getattr(agent, "pricing", None),
                           getattr(agent, "model", ""), getattr(agent, "window", None))
                      + promptcache.lines(getattr(agent, "cache", None), getattr(agent, "pricing", None),
                                          getattr(agent, "cache_discount", None)))
    ui.console.print(text, markup=False, highlight=False)
