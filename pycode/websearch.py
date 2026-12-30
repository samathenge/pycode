"""web_search with a pluggable backend.

Configuration lives in the *user* config only (`~/.pycode/config.json`, mode 0600), never in a project settings file, because a
project could otherwise point your queries (and key) at a server of its choosing:

    "search": {"backend": "brave", "brave": {"api_key": "..."}}        # or the flat form {"backend": "brave", "api_key": "..."}

Backends:
  brave       Brave Search API. Needs an API key (BRAVE_API_KEY or search.brave.api_key).
  tavily      Tavily search API. Needs an API key (TAVILY_API_KEY or search.tavily.api_key).
  searxng     Your own SearXNG instance with the JSON format enabled. Needs search.searxng.base_url; no key.
  duckduckgo  Scrapes DuckDuckGo's HTML page. No key, but EXPERIMENTAL: it can be blocked or change without notice.

`base_url` can also be set for brave/tavily (a proxy or a test server). Keys are never printed, logged or sent anywhere except to
the backend you chose. Results are returned as untrusted web content.
"""
import html.parser
import json
import os
import re
from collections import namedtuple
from urllib.parse import parse_qs, urlencode, urlsplit

from . import config, web
from .errors import ToolError

BACKENDS = ("brave", "tavily", "searxng", "duckduckgo")
ENV_KEYS = {"brave": "BRAVE_API_KEY", "tavily": "TAVILY_API_KEY"}
DEFAULT_URLS = {"brave": "https://api.search.brave.com/res/v1/web/search", "tavily": "https://api.tavily.com/search",
                "duckduckgo": "https://html.duckduckgo.com/html/"}
Result = namedtuple("Result", "title url snippet")

# Used only when no backend is set up and the agent has MCP tools: the model judges which of them, if any, can search.
_SETUP = "/search backend <brave|tavily|searxng|duckduckgo> (searxng also takes its URL), then /search key for brave or tavily"
_FALLBACK = ("To search the web, first use a suitable connected MCP search or browser tool, if you have not tried one yet. "
             "If none is suitable, or it fails, tell the user (a subagent: say in your report) that web search is not configured "
             "and how to set it up: " + _SETUP + ".")
MCP_FALLBACK_DESCRIPTION = "NOT CONFIGURED: do not call web_search. " + _FALLBACK


def settings():
    cfg = config.load_config().get("search")
    return cfg if isinstance(cfg, dict) else {}


def _sub(cfg, backend):
    s = cfg.get(backend)
    return s if isinstance(s, dict) else {}


def api_key(cfg, backend):
    return _sub(cfg, backend).get("api_key") or cfg.get("api_key") or os.environ.get(ENV_KEYS.get(backend, ""), "") or ""


def custom_base(cfg, backend):
    """A base_url the user set themselves (nested or flat form). Such an address may be local; the built-in default hosts may not."""
    return _sub(cfg, backend).get("base_url") or (cfg.get("base_url") if backend == str(cfg.get("backend") or "").lower() else None)


def base_url(cfg, backend):
    return custom_base(cfg, backend) or DEFAULT_URLS.get(backend)


def configured():
    """Has the user chosen a backend? (A chosen backend that lacks its key or URL counts: it reports that itself.)"""
    return bool(settings().get("backend"))


def status_lines():
    """For /search: what is configured, without ever showing a key."""
    cfg = settings()
    backend = cfg.get("backend")
    if not backend:
        return ["web_search is not set up. Choose a backend: /search backend brave|tavily|searxng|duckduckgo"]
    lines = [f"backend: {backend}"]
    if backend in ENV_KEYS:
        where = "config" if (_sub(cfg, backend).get("api_key") or cfg.get("api_key")) else ("environment" if os.environ.get(ENV_KEYS[backend]) else None)
        lines.append(f"API key: {'set (' + where + ')' if where else 'NOT set (use /search key, or set ' + ENV_KEYS[backend] + ')'}")
    if backend == "searxng" or custom_base(cfg, backend):
        lines.append(f"base url: {base_url(cfg, backend) or 'NOT set'}")
    return lines


def not_configured_error(mcp_tools=False):
    """mcp_tools: the calling agent has MCP tools, so point the model at them before giving up."""
    if mcp_tools:
        return ToolError("web_search is not configured; don't call it again. " + _FALLBACK)
    return ToolError("web_search isn't set up. The user can pick a backend with /search backend <brave|tavily|searxng|duckduckgo> and "
                     "store a key with /search key (kept in ~/.pycode/config.json, never in project files), or edit that file: "
                     '{"search": {"backend": "brave", "brave": {"api_key": "..."}}}. Use web_fetch if you know the URL.')


def _strip_tags(s):
    return " ".join(re.sub(r"<[^>]+>", "", s or "").replace("&amp;", "&").replace("&quot;", '"').replace("&#x27;", "'").split())


def _get_json(resp, backend):
    if resp.status in (401, 403):
        raise ToolError(f"{backend} rejected the request (HTTP {resp.status}); check the API key with /search.")
    if resp.status == 429:
        raise ToolError(f"{backend} is rate limiting this key (HTTP 429); try again later.")
    if not 200 <= resp.status < 300:
        raise ToolError(f"{backend} search failed: HTTP {resp.status} {resp.reason}")
    try:
        data = json.loads(resp.body.decode("utf-8", errors="replace"))
    except ValueError:
        raise ToolError(f"{backend} returned something that isn't JSON.")
    if not isinstance(data, dict):
        raise ToolError(f"{backend} returned an unexpected response.")
    return data


def _brave(query, count, cfg):
    key = api_key(cfg, "brave")
    if not key:
        raise ToolError("Brave search needs an API key: run /search key brave (stored in ~/.pycode/config.json) or set BRAVE_API_KEY.")
    url = base_url(cfg, "brave") + "?" + urlencode({"q": query, "count": count})
    resp = web.request("GET", url, {"Accept": "application/json", "X-Subscription-Token": key}, allow_local=bool(custom_base(cfg, "brave")))
    items = (_get_json(resp, "brave").get("web") or {}).get("results") or []
    return [Result(_strip_tags(i.get("title")), str(i.get("url", "")), _strip_tags(i.get("description"))) for i in items if isinstance(i, dict)]


def _tavily(query, count, cfg):
    key = api_key(cfg, "tavily")
    if not key:
        raise ToolError("Tavily search needs an API key: run /search key tavily (stored in ~/.pycode/config.json) or set TAVILY_API_KEY.")
    body = json.dumps({"query": query, "max_results": count}).encode("utf-8")
    resp = web.request("POST", base_url(cfg, "tavily"), {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                                        "Accept": "application/json"}, body, allow_local=bool(custom_base(cfg, "tavily")))
    items = _get_json(resp, "tavily").get("results") or []
    return [Result(_strip_tags(i.get("title")), str(i.get("url", "")), _strip_tags(i.get("content"))) for i in items if isinstance(i, dict)]


def _searxng(query, count, cfg):
    base = base_url(cfg, "searxng")
    if not base:
        raise ToolError("SearXNG needs the address of your instance: /search backend searxng http://localhost:8080")
    url = base.rstrip("/") + "/search?" + urlencode({"q": query, "format": "json"})
    resp = web.request("GET", url, {"Accept": "application/json"}, allow_local=True)       # the address is yours, so local is fine
    if resp.status == 403:
        raise ToolError("SearXNG refused the request (HTTP 403): the JSON format is probably not enabled in its settings.yml.")
    items = _get_json(resp, "searxng").get("results") or []
    return [Result(_strip_tags(i.get("title")), str(i.get("url", "")), _strip_tags(i.get("content"))) for i in items[:count] if isinstance(i, dict)]


class _DDG(html.parser.HTMLParser):
    """Pulls result links and snippets out of DuckDuckGo's HTML results page (class names result__a / result__snippet)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results, self.cap, self.depth, self.cur = [], None, 0, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if self.cap:
            self.depth += 1
            return
        if tag == "a" and "result__a" in classes:
            self.cur = {"title": "", "url": self._real(a.get("href") or ""), "snippet": ""}
            self.cap, self.depth = "title", 0
        elif "result__snippet" in classes and self.cur is not None:
            self.cap, self.depth = "snippet", 0

    def handle_endtag(self, tag):
        if not self.cap:
            return
        if self.depth:
            self.depth -= 1
            return
        if self.cap == "title":
            self.results.append(self.cur)
        self.cap = None

    def handle_data(self, data):
        if self.cap and self.cur is not None:
            self.cur[self.cap] += data

    @staticmethod
    def _real(href):
        if href.startswith("//"):
            href = "https:" + href
        q = parse_qs(urlsplit(href).query)
        return q["uddg"][0] if "uddg" in q else href


_DDG_CHALLENGE = re.compile(r"anomaly|captcha|unusual traffic|bots", re.I)


def _ddg_blocked(status):
    return ToolError(f"DuckDuckGo is asking for a human check (HTTP {status}) and blocked this request; this backend is experimental. "
                     "Use a keyed backend (/search backend brave|tavily) or a SearXNG instance.")


def _duckduckgo(query, count, cfg):
    url = base_url(cfg, "duckduckgo") + "?" + urlencode({"q": query})
    resp = web.request("GET", url, {"Accept": "text/html"}, allow_local=bool(custom_base(cfg, "duckduckgo")))
    page = resp.body.decode("utf-8", errors="replace")
    challenge = bool(_DDG_CHALLENGE.search(page))
    if resp.status in (202, 429) or (resp.status != 200 and challenge):
        raise _ddg_blocked(resp.status)
    if resp.status != 200:
        raise ToolError(f"DuckDuckGo answered HTTP {resp.status}; the no-key backend is experimental and may be blocked. Try another backend.")
    p = _DDG()
    p.feed(page)
    out = [Result(" ".join(r["title"].split()), r["url"], " ".join(r["snippet"].split())) for r in p.results
           if r["url"] and "/y.js" not in r["url"] and r["title"].strip()]
    if not out and challenge:
        raise _ddg_blocked(resp.status)
    return out[:count]


_FUNCS = {"brave": _brave, "tavily": _tavily, "searxng": _searxng, "duckduckgo": _duckduckgo}


def search(query, count=5):
    """Run a search with the configured backend. Returns (backend name, [Result]). Raises ToolError."""
    query = " ".join(str(query or "").split())
    if not query:
        raise ToolError("web_search needs a query")
    if len(query) > 500:
        raise ToolError("The query is longer than 500 characters.")
    try:
        count = min(max(int(count), 1), 10)
    except (TypeError, ValueError):
        count = 5
    cfg = settings()
    backend = str(cfg.get("backend") or "").lower()
    if not backend:
        raise not_configured_error()
    if backend not in _FUNCS:
        raise ToolError(f"Unknown search backend '{backend}'. Use one of: {', '.join(BACKENDS)} (see /search).")
    return backend, _FUNCS[backend](query, count, cfg)


def format_results(query, backend, results):
    if not results:
        body = "No results."
    else:
        body = "\n\n".join(f"{i}. {r.title or '(no title)'}\n   {r.url}" + (f"\n   {r.snippet}" if r.snippet else "") for i, r in enumerate(results, 1))
    return web.wrap(f'web_search "{query}" via {backend}', body)


def set_backend(name, base=None):
    """/search backend <name> [base_url]. Returns an error string or None."""
    name = name.strip().lower()
    if name not in BACKENDS:
        return f"Unknown backend '{name}'. Choose one of: {', '.join(BACKENDS)}."
    cfg = config.load_config()
    s = cfg.setdefault("search", {})
    if not isinstance(s, dict):
        s = cfg["search"] = {}
    s["backend"] = name
    if base:
        s.setdefault(name, {})["base_url"] = base
    config.write_config(cfg)
    return None


def set_key(backend, key):
    cfg = config.load_config()
    s = cfg.setdefault("search", {})
    if not isinstance(s, dict):
        s = cfg["search"] = {}
    s.setdefault(backend, {})["api_key"] = key.strip()
    config.write_config(cfg)
