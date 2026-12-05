"""Context management: estimate size, summarize old messages, fall back to truncation."""
import json

CHARS_PER_TOKEN = 3.5

SUMMARY_PROMPT = """You are condensing the earlier part of a coding-assistant conversation so work can continue with less context.
Write a compact but complete summary covering:
1. What the user asked for and any decisions or preferences they stated.
2. What has been done: files created/changed (with paths) and commands run, and their outcomes.
3. Important facts learned about the project (structure, conventions, errors seen).
4. What is still unfinished or planned next.
Keep exact file paths, names, error messages and numbers that matter. Do not invent anything. Plain text, no preamble."""


def message_chars(m):
    n = len(str(m.get("content") or ""))
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function", {})
        n += len(fn.get("name", "")) + len(fn.get("arguments", ""))
    return n + 16


def estimate_tokens(messages):
    return int(sum(message_chars(m) for m in messages) / CHARS_PER_TOKEN)


def find_split(messages, keep_recent=6):
    """Index where the 'kept' tail starts. messages[1:index] get summarized. None if nothing to summarize.
    The split never lands on a tool message (that would orphan it from its assistant tool call)."""
    i = len(messages) - keep_recent
    while i >= 2:
        if messages[i]["role"] in ("user", "assistant"):
            return i
        i -= 1
    return None


def render_transcript(msgs, per_message=1500, total=60_000):
    out = []
    for m in msgs:
        role = m["role"]
        body = str(m.get("content") or "")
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
        tail[0]["content"] = note + "\n\n[Latest message]\n" + str(tail[0].get("content") or "")
        return [head] + tail
    return [head, {"role": "user", "content": note}] + tail


def truncate_fallback(messages, budget_tokens, keep_recent=6):
    """No-LLM fallback: blank old tool output first, then drop the oldest messages."""
    def size():
        return estimate_tokens(messages)
    for m in messages[1:-keep_recent]:
        if m["role"] == "tool" and len(m["content"]) > 300:
            m["content"] = "[old tool output removed to save context]"
        if size() <= budget_tokens * 0.8:
            return
    while size() > budget_tokens and len(messages) > keep_recent + 2:
        del messages[1]
        while len(messages) > 1 and messages[1]["role"] == "tool":
            del messages[1]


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
