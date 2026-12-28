"""Output polish: Markdown re-render of replies, the thinking indicator, usage/cost line, JSON output for -p.

Everything here treats model text as untrusted: it is stripped of control characters (ui.sanitize) and is never parsed
as Rich markup. Terminal-only features switch themselves off when stdout is not a terminal."""
import json
import math
import os
import sys
import time

from rich.cells import cell_len
from rich.live import Live
from rich.markdown import CodeBlock, Markdown
from rich.segment import Segments
from rich.spinner import Spinner
from rich.syntax import Syntax
from rich.text import Text

from . import keyguard, style, ui


# -- helpers ---------------------------------------------------------------------------------------------
def terminal_ok(console):
    """True when we may draw (spinner, erase and redraw): a real terminal that is not 'dumb'."""
    try:
        return bool(console.is_terminal) and not console.is_dumb_terminal
    except Exception:
        return False


def can_redraw(console):
    return terminal_ok(console) and not getattr(console, "legacy_windows", False)


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0 else None


def parse_pricing(cfg):
    """(input_per_million, output_per_million) from the user's own config, or None. All-zero counts as not set."""
    p = (cfg or {}).get("pricing")
    if not isinstance(p, dict):
        return None
    a, b = _num(p.get("input_per_million")), _num(p.get("output_per_million"))
    if a is None and b is None:
        return None
    a, b = a or 0.0, b or 0.0
    return None if a == 0 and b == 0 else (a, b)


def cost_of(pricing, tokens_in, tokens_out):
    if not pricing:
        return None
    return tokens_in / 1e6 * pricing[0] + tokens_out / 1e6 * pricing[1]


def fmt_tokens(n):
    n = int(n)
    if n >= 1_000_000:
        return f"{n / 1e6:.1f}M"
    return f"{n / 1000:.1f}k" if n >= 100 else str(n)


def fmt_cost(c):
    return f"${c:.3f}" if c < 1 else f"${c:.2f}"


def usage_line(tokens_in, tokens_out, ctx_percent, estimated=False, cost=None, session_cost=None):
    t = "~" if estimated else ""
    parts = [f"in {t}{fmt_tokens(tokens_in)}", f"out {t}{fmt_tokens(tokens_out)}", f"ctx {ctx_percent}%"]
    if cost is not None and not estimated:
        parts.append(fmt_cost(cost))
        if session_cost is not None:
            parts.append(f"session {fmt_cost(session_cost)}")
    return " \u00b7 ".join(parts)


# -- markdown re-render --------------------------------------------------------------------------------------
class _PlainCode(CodeBlock):
    """Code block without the padding and box: the text stays exactly as the model wrote it (copy-friendly)."""

    def __rich_console__(self, console, options):
        code = str(self.text).rstrip()
        yield Syntax(code, self.lexer_name, theme=self.theme, word_wrap=True, padding=0, line_numbers=False,
                     background_color="default")


class PyMarkdown(Markdown):
    elements = {**Markdown.elements, "code_block": _PlainCode, "fence": _PlainCode}


def rows_for(text, width):
    """How many terminal rows the plain streamed text took (terminal wrap, tabs to 8 columns)."""
    width = max(1, int(width))
    return sum(max(1, math.ceil(cell_len(line.expandtabs(8)) / width)) for line in text.split("\n"))


class ReplyStream:
    """Prints a reply as it streams (plain, untrusted-safe); finish() swaps it for a Markdown rendering when that is safe."""

    def __init__(self, console, rerender=False, styled=False, key=None):
        self.console, self.rerender = console, bool(rerender)
        self.styled, self.key = bool(styled), key
        self.text = ""          # sanitized text shown so far
        self.any = False

    def feed(self, chunk):
        if not chunk:
            return
        safe = ui.sanitize(chunk)
        if self.styled and not self.text:
            safe = safe.lstrip("\n") if safe.strip() else ""     # no label for a reply that is only blank space
        if not safe:
            return
        self.any = True
        if self.styled and not self.text:        # the label goes out first; finish() removes it again for narration
            self.console.print()
            self.console.print(style.label())
        self.text += safe
        # soft_wrap lets the terminal wrap, so the row count used for the erase is reliable
        self.console.print(safe, end="", markup=False, highlight=False, **({"soft_wrap": True} if self.rerender or self.styled else {}))

    def finish(self, narration=False):
        """narration: the reply ended in a tool call, so (styled only) it is shrunk to two dim lines."""
        if not self.any:
            return
        self.console.print()
        if self.styled:
            was_narration = self.text and can_redraw(self.console) and self._restyle(narration)
            if not narration and not was_narration:
                self.console.print(style.closing_rule(), soft_wrap=True)
        elif self.rerender and self.text.strip():
            self._redraw()

    def _restyle(self, narration):
        c = self.console
        try:
            width, height = c.size
            rows = rows_for(self.text, width) + 2            # + the blank line and the label
            shown = style.redact(self.text, self.key)
            markdown = self.rerender and not narration and shown.strip()
            if rows >= height - 1 or not (narration or markdown or shown != self.text):
                return                                       # scrolled off, or nothing to change
            body = None
            if markdown:
                with c.use_theme(style.markdown_theme()):
                    body = list(c.render(PyMarkdown(shown, hyperlinks=False, code_theme="ansi_dark",
                                                    inline_code_theme="ansi_dark")))
        except Exception:
            return
        try:
            c.file.write(f"\x1b[{rows}A\r\x1b[J")
            c.file.flush()
            if narration:
                style.print_narration(shown)
                return
            c.print()
            c.print(style.label())
            if body is not None:
                c.print(Segments(body), end="")
            else:
                c.print(shown, markup=False, highlight=False)
        except Exception:
            try:
                c.print(shown, markup=False, highlight=False)
            except Exception:
                pass

    def _redraw(self):
        c = self.console
        try:
            width, height = c.size
            rows = rows_for(self.text, width)
            if rows >= height - 1:          # scrolled off the screen: cannot be erased reliably
                return
            segments = list(c.render(PyMarkdown(self.text, hyperlinks=False, code_theme="ansi_dark")))
        except Exception:
            return                          # plain text stays
        try:
            c.file.write(f"\x1b[{rows}A\r\x1b[J")
            c.file.flush()
            c.print(Segments(segments), end="")
        except Exception:
            try:
                c.print(self.text, markup=False, highlight=False)
            except Exception:
                pass


# -- thinking indicator ---------------------------------------------------------------------------------------
class _Elapsed:
    def __init__(self, label, name):
        self.t0, self.label = time.monotonic(), label
        self.spinner = Spinner(name, text=Text(label, style="dim"), style="dim")

    def __rich__(self):
        self.spinner.update(text=Text(f"{self.label} {int(time.monotonic() - self.t0)}s", style="dim"))
        return self.spinner


class Indicator:
    """A transient spinner with elapsed seconds. start()/stop() are safe to call in any order and never raise."""

    def __init__(self, console, enabled=True):
        self.console, self.enabled, self.live = console, bool(enabled) and terminal_ok(console), None

    def start(self, label=None):
        if not self.enabled or self.live is not None:
            return
        utf = "utf" in (getattr(self.console, "encoding", "") or "").lower() and not getattr(self.console, "legacy_windows", False)
        label = label or ("thinking\u2026" if utf else "thinking...")
        try:
            live = Live(_Elapsed(label, "dots" if utf else "line"), console=self.console, transient=True,
                        refresh_per_second=8, redirect_stdout=False, redirect_stderr=False)
            live.start()
            self.live = live
        except Exception:
            self.live = None

    def stop(self):
        live, self.live = self.live, None
        if live is not None:
            try:
                live.stop()
            except Exception:
                pass


# -- JSON output for -p ------------------------------------------------------------------------------------------
def redact(text, secrets):
    for s in secrets:
        if s and len(s) >= 4:
            text = text.replace(s, "[redacted]")
    return text


def collect_secrets(args, cfg, key):
    keyguard.register(key, getattr(args, "api_key", None))
    keyguard.register_config(cfg)
    out = {key, getattr(args, "api_key", None), *keyguard.secrets()}
    for k, v in os.environ.items():
        if k.upper().endswith(("_API_KEY", "_TOKEN", "_SECRET")):
            out.add(v)
    if isinstance(cfg, dict):
        out.add(cfg.get("api_key"))
        for p in (cfg.get("providers") or {}).values():
            if isinstance(p, dict):
                out.add(p.get("api_key"))
    return {s for s in out if isinstance(s, str) and len(s) >= 4}


def short_error(e_text, secrets):
    text = ui.sanitize(redact(str(e_text), secrets)).strip().replace("\n", " ")
    return text[:300] or "unknown error"


class JsonOut:
    """Collects what a -p run did and writes it to stdout as one JSON object (json) or JSON lines (stream-json)."""

    def __init__(self, fmt, stream=None):
        self.fmt, self.stream = fmt, stream
        self.tools = []

    def _write(self, obj):
        out = self.stream or sys.stdout
        out.write(json.dumps(keyguard.redact_obj(obj), ensure_ascii=True) + "\n")
        out.flush()

    def on_event(self, kind, *a):
        if kind == "text":
            if self.fmt == "stream-json":
                self._write({"type": "text", "text": a[0]})
        elif kind == "tool":
            self.tools.append({"name": a[0], "ok": bool(a[1])})
            if self.fmt == "stream-json":
                self._write({"type": "tool", "name": a[0], "ok": bool(a[1])})

    def result(self, agent, error=None):
        tin = getattr(agent, "total_in", 0) if agent else 0
        tout = getattr(agent, "total_out", 0) if agent else 0
        pricing = getattr(agent, "pricing", None) if agent else None
        cost = cost_of(pricing, tin, tout) if (pricing and (tin or tout)) else None
        if error is None and agent is not None and agent.turn_error:
            error = agent.turn_error
        return {"result": agent.final_text() if agent else "", "session_id": getattr(agent, "session_id", None) if agent else None,
                "model": getattr(agent, "model", None) if agent else None,
                "turns": getattr(agent, "model_calls", 0) if agent else 0, "tool_calls": list(self.tools),
                "usage": {"input_tokens": tin, "output_tokens": tout},
                "cost_usd": None if cost is None else round(cost, 6), "is_error": error is not None, "error": error}

    def final(self, obj):
        self._write(dict(type="result", **obj) if self.fmt == "stream-json" else obj)
