from pycode import context as C


def msgs(n_pairs=10, size=200):
    m = [{"role": "system", "content": "sys"}]
    for i in range(n_pairs):
        m.append({"role": "user", "content": f"q{i} " + "x" * size})
        m.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
        m.append({"role": "tool", "tool_call_id": f"c{i}", "content": "r" * size})
        m.append({"role": "assistant", "content": f"a{i}"})
    return m


def test_estimate_grows():
    assert C.estimate_tokens(msgs(10)) > C.estimate_tokens(msgs(2)) > 0


def test_split_never_on_tool():
    m = msgs(10)
    for keep in range(1, 12):
        i = C.find_split(m, keep)
        if i is not None:
            assert m[i]["role"] != "tool" and i >= 2


def test_apply_summary_keeps_alternation_and_pairs():
    m = msgs(10)
    for keep in (4, 5, 6, 7):
        i = C.find_split(m, keep)
        new = C.apply_summary(m, i, "SUMMARY")
        assert new[0]["role"] == "system" and "SUMMARY" in str(new[1]["content"])
        roles = [x["role"] for x in new[1:]]
        assert roles[0] == "user"
        assert not any(a == b == "user" for a, b in zip(roles, roles[1:]))
        # every tool message follows an assistant with tool_calls
        ids = set()
        for x in new:
            for tc in x.get("tool_calls") or []:
                ids.add(tc["id"])
            if x["role"] == "tool":
                assert x["tool_call_id"] in ids
        assert len(new) < len(m)


def test_truncate_fallback_shrinks():
    m = msgs(20, 2000)
    before = C.estimate_tokens(m)
    C.truncate_fallback(m, before // 3)
    assert C.estimate_tokens(m) <= before // 3 + 50 or len(m) <= 8
    for i, x in enumerate(m[1:], 1):
        assert x["role"] != "tool" or m[i - 1]["role"] in ("assistant", "tool")
