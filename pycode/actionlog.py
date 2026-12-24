"""A readable list of what the model did, rebuilt from the conversation history (which is what sessions save).

Every tool call and its result is already in the messages, so this works for the current conversation and for a resumed
session. Nothing extra is stored, and nothing is hidden: quiet mode only changes what is printed live.
"""
import json


def actions(messages):
    """[{n, name, args (dict), result (str)}] in the order the tools ran."""
    results = {m.get("tool_call_id"): m.get("content") for m in messages if isinstance(m, dict) and m.get("role") == "tool"}
    out = []
    for m in messages:
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        said = m.get("content") if isinstance(m.get("content"), str) else ""
        for i, tc in enumerate(m.get("tool_calls") or []):
            fn = tc.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
                if not isinstance(args, dict):
                    args = {"arguments": args}
            except ValueError:
                args = {"arguments": str(fn.get("arguments"))}
            res = results.get(tc.get("id"))
            out.append({"n": len(out) + 1, "say": said.strip() if i == 0 else "", "name": fn.get("name", "?"), "args": args,
                        "result": res if isinstance(res, str) else ("" if res is None else str(res))})
    return out


def one_line(a, width=110):
    """Short description: tool name and its main argument (the command, path, url or query), clipped."""
    args = a["args"]
    main = next((str(args[k]) for k in ("command", "path", "url", "query", "pattern", "prompt") if k in args), "")
    main = " ".join(main.split())
    if len(main) > width:
        main = main[:width - 3] + "..."
    failed = a["result"].startswith("Error") or a["result"].startswith("Blocked") or "was denied" in a["result"][:60]
    return f"{a['n']:>3}. {a['name']}{' (failed)' if failed else ''}: {main}"


def detail(a, limit=3000):
    lines = [f"#{a['n']} {a['name']}"]
    for k, v in a["args"].items():
        v = str(v)
        lines.append(f"  {k}: {v if len(v) <= limit else v[:limit] + ' ...[clipped]'}")
    res = a["result"]
    lines.append("  result:")
    lines.append("    " + (res if len(res) <= limit else res[:limit] + " ...[clipped]").replace("\n", "\n    "))
    return "\n".join(lines)
