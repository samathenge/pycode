"""Context management: estimate size, summarize old messages, fall back to truncation."""
import json

CHARS_PER_TOKEN = 3.5
IMAGE_TOKENS = 1000          # fixed estimate per attached image (never count base64 characters)
TOOL_LIMIT = 4000            # tool results longer than this (characters) are shortened to head + tail
TOOL_HEAD, TOOL_TAIL = 1500, 1000
TRIGGER = 0.8                # compact when the context passes this share of the window
TARGET = 0.5                 # after compacting, aim for at most this share
BIG_TAIL = 0.3               # a kept tail larger than this share of the window gets its huge tool results shortened
REGROW = 0.2                 # after a failed summary, wait until the context grew by this share of the window
SUMMARY_RESERVE = 1000       # rough size (tokens) assumed for a summary when planning how much to keep

WINDOW_SOURCES = {
    "flag": "set with --window",
    "provider config": "set with providers.{provider}.window in the config",
    "config": "set with context_window in the config",
    "server": "reported by the server",
    "command": "set with /window",
    "assumed": "assumed, not known",
}


def describe_window(source, provider=""):
    return WINDOW_SOURCES.get(source, source or "unknown").replace("{provider}", provider or "<name>")

SUMMARY_PROMPT = """You are condensing the earlier part of a coding-assistant conversation so work can continue with less context.
Write a compact but complete summary covering:
1. What the user asked for and any decisions or preferences they stated.
2. What has been done: files created/changed (with paths) and commands run, and their outcomes.
3. Important facts learned about the project (structure, conventions, errors seen).
4. What is still unfinished or planned next.
Keep exact file paths, names, error messages and numbers that matter. Do not invent anything. Plain text, no preamble."""


def _is_image_part(p):
    return isinstance(p, dict) and p.get("type") in ("image_url", "image")


def content_text(content):
    """Plain text of message content (a string, or a list of parts; images become a short marker)."""
    if isinstance(content, list):
        return "\n".join("[image]" if _is_image_part(p) else str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


def prepend_text(content, prefix):
    """`prefix` put in front of message content, keeping list content (and its images) intact."""
    if isinstance(content, list):
        for i, p in enumerate(content):
            if isinstance(p, dict) and p.get("type") == "text":
                return content[:i] + [dict(p, text=prefix + str(p.get("text", "")))] + content[i + 1:]
        return [{"type": "text", "text": prefix}] + list(content)
    return prefix + str(content or "")


def message_chars(m):
    content = m.get("content")
    if isinstance(content, list):
        n = sum(int(IMAGE_TOKENS * CHARS_PER_TOKEN) if _is_image_part(p) else len(str(p.get("text", "") if isinstance(p, dict) else p))
                for p in content)
    else:
        n = len(str(content or ""))
    n += int(IMAGE_TOKENS * CHARS_PER_TOKEN) * len(m.get("_images") or [])
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function", {})
        n += len(fn.get("name", "")) + len(fn.get("arguments", ""))
    return n + 16


def estimate_tokens(messages):
    return int(sum(message_chars(m) for m in messages) / CHARS_PER_TOKEN)


def last_user_index(messages):
    for i in range(len(messages) - 1, 0, -1):
        if messages[i].get("role") == "user":
            return i
    return None


def find_split(messages, keep_recent=6):
    """Index where the 'kept' tail starts. messages[1:index] get summarized. None if nothing to summarize.
    The split never lands on a tool message (that would orphan it from its assistant tool call), and never
    after the latest user message (that message always stays in the kept part)."""
    i = len(messages) - keep_recent
    lu = last_user_index(messages)
    if lu is not None:
        i = min(i, lu)
    while i >= 2:
        if messages[i]["role"] in ("user", "assistant"):
            return i
        i -= 1
    return None


def shorten_text(text, limit=TOOL_LIMIT, head=TOOL_HEAD, tail=TOOL_TAIL):
    if len(text) <= limit:
        return text
    return text[:head] + f"\n[output truncated: {len(text) - head - tail:,} characters omitted]\n" + text[-tail:]


def shrink_tool_results(messages, start=0, end=None, limit=TOOL_LIMIT):
    """A new list in which `tool` messages in messages[start:end] with very long text keep only their head and tail.
    Only the content of tool messages changes; roles, ids and order stay. The input list is not modified."""
    out = list(messages)
    for i in range(start, len(out) if end is None else min(end, len(out))):
        m = out[i]
        if m.get("role") == "tool" and isinstance(m.get("content"), str) and len(m["content"]) > limit:
            out[i] = dict(m, content=shorten_text(m["content"], limit))
    return out


def plan_split(messages, window, keep_options=(6, 4, 3, 2)):
    """Choose how much recent conversation to keep verbatim so a summary lands near TARGET of `window`
    (estimator units). Prefers keeping more; returns a split index or None."""
    best = None
    for keep in keep_options:
        split = find_split(messages, keep)
        if split is None:
            continue
        best = split
        tail = prepare_tail(messages, split, window)
        if estimate_tokens(messages[:1]) + estimate_tokens(tail[split:]) + SUMMARY_RESERVE <= window * TARGET:
            return split
    return best


def prepare_tail(messages, split, window):
    """messages with the huge tool results of the kept tail shortened, when that tail alone is bigger than BIG_TAIL."""
    if estimate_tokens(messages[split:]) > window * BIG_TAIL:
        return shrink_tool_results(messages, split)
    return list(messages)


def render_transcript(msgs, per_message=1500, total=60_000):
    out = []
    for m in msgs:
        role = m["role"]
        body = content_text(m.get("content")) + " [image]" * len(m.get("_images") or [])
        if role == "tool":
            body = body if len(body) <= per_message else body[:per_message] + " ...[clipped]"
            out.append(f"[tool result] {body}")
            continue
        if len(body) > per_message * 2:
            body = body[:per_message * 2] + " ...[clipped]"
        line = f"[{role}] {body}".strip()
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function", {})
            args = fn.get("arguments", "")
            out_args = args if len(args) <= 400 else args[:400] + "...[clipped]"
            line += f"\n  -> called {fn.get('name')}({out_args})"
        out.append(line)
    text = "\n".join(out)
    if len(text) > total:
        text = text[:total // 2] + "\n...[middle omitted]...\n" + text[-total // 2:]
    return text


def summarize(client, model, msgs, focus=None):
    """Ask the model for a summary of msgs. Raises on API failure; returns non-empty text."""
    prompt = SUMMARY_PROMPT + (f"\nPay special attention to: {focus}" if focus else "")
    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": prompt},
                  {"role": "user", "content": "Conversation to condense:\n\n" + render_transcript(msgs)}],
    )
    text = (resp.choices[0].message.content or "").strip()
    if not text:
        raise ValueError("the model returned an empty summary")
    return text


def apply_summary(messages, split, summary):
    """Replace messages[1:split] with the summary, keeping role alternation valid."""
    head = messages[0]
    tail = [dict(m) for m in messages[split:]]
    note = "[Summary of the earlier conversation, condensed to save space]\n" + summary
    if tail and tail[0]["role"] == "user":
        tail[0]["content"] = prepend_text(tail[0].get("content"), note + "\n\n[Latest message]\n")
        return [head] + tail
    return [head, {"role": "user", "content": note}] + tail


def truncate_fallback(messages, budget_tokens, keep_recent=6):
    """No-LLM fallback: shorten huge tool output, blank old tool output, then drop the oldest messages.
    Edits the list in place. The system message and the latest user message are never dropped."""
    def size():
        return estimate_tokens(messages)
    if size() <= budget_tokens:
        return
    messages[:] = shrink_tool_results(messages, 1)
    for i in range(1, max(1, len(messages) - keep_recent)):
        m = messages[i]
        if m["role"] == "tool" and len(str(m.get("content") or "")) > 300:
            messages[i] = {k: v for k, v in m.items() if k != "_images"}
            messages[i]["content"] = "[old tool output removed to save context]"
        if size() <= budget_tokens * 0.8:
            return
    while size() > budget_tokens and len(messages) > keep_recent + 2 and last_user_index(messages) != 1:
        del messages[1]
        while len(messages) > 1 and messages[1]["role"] == "tool":
            del messages[1]
    if size() > budget_tokens:           # still too big: images the model has already seen go too
        seen = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=0)
        for i in range(1, seen):
            if messages[i].get("_images"):
                messages[i] = {k: v for k, v in messages[i].items() if k != "_images"}
                messages[i]["content"] = prepend_text(messages[i].get("content"), "[images removed to save context]\n")


# -- history validity (used when resuming a saved session) --------------------------------
def first_problem(msgs):
    """Index of the first message (excluding the system prompt) that makes the history invalid, or None.

    Rules: starts with a user message; no two user messages in a row; every assistant tool call is
    answered by tool messages straight after it; no tool message without a matching call.
    """
    pending = set()     # tool call ids from the latest assistant message that still need a tool message
    owner = None        # index of that assistant message
    prev = None
    for i, m in enumerate(msgs):
        role = m.get("role") if isinstance(m, dict) else None
        if role not in ("user", "assistant", "tool"):
            return i
        if not isinstance(m.get("content"), (str, list, type(None))):
            return i
        if i == 0 and role != "user":
            return i
        if pending and role != "tool":
            return owner                      # the tool calls were never answered
        if role == "user":
            if prev == "user":
                return i
        elif role == "assistant":
            calls = m.get("tool_calls") or []
            ids = [c.get("id") if isinstance(c, dict) else None for c in calls]
            if calls and not all(ids):
                return i
            pending, owner = set(ids), i
        else:
            if m.get("tool_call_id") not in pending:
                return i
            pending.discard(m.get("tool_call_id"))
        prev = role
    return owner if pending else None


def trim_history(msgs):
    """Return (valid_messages, dropped_count): the longest valid prefix that doesn't end on a dangling user message."""
    original = len(msgs)
    msgs = list(msgs)
    while msgs:
        bad = first_problem(msgs)
        if bad is not None:
            msgs = msgs[:bad]
        elif msgs[-1].get("role") == "user":
            msgs.pop()
        else:
            break
    return msgs, original - len(msgs)
