import builtins
import json
import struct
import zlib

import pytest

from pycode import context as C
from pycode import images, mentions, repl, tools
from pycode.errors import ToolError
from pycode.sessions import SessionStore


def png_bytes(w=2, h=2, noise=False):
    rows = b"".join(b"\x00" + (bytes((x * 7 + y * 13 + i) % 256 for i in range(w * 3)) if noise else b"\x10\x20\x30" * w) for x, y in [(0, yy) for yy in range(h)])

    def chunk(kind, data):
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def gif_bytes():
    return b"GIF89a" + struct.pack("<HH", 3, 2) + b"\x00\x00\x00" + b";"


def put(ws, name, data):
    (ws.root / name).write_bytes(data)
    return ws.root / name


def last_user(server):
    return [m for m in server.requests[-1]["messages"] if m["role"] == "user"][-1]


@pytest.fixture
def store(ws):
    return SessionStore(ws.root)


# -- Part A: attach -------------------------------------------------------------------
def test_vision_off_warns_once_and_sends_no_image(ws):
    put(ws, "a.png", png_bytes())
    put(ws, "b.png", png_bytes())
    text, warns, imgs = mentions.expand_ex(ws, "look @a.png and @b.png", vision=False)
    assert imgs == [] and len(warns) == 1 and "image sending is off (/vision)" in warns[0]
    assert "base64" not in text


def test_agent_vision_off_default_sends_plain_string(agent, server, ws, capsys):
    put(ws, "a.png", png_bytes())
    assert agent.vision == "auto"                # the default now sends images
    agent.vision = "off"
    agent.run_turn("what is @a.png")
    assert isinstance(last_user(server)["content"], str)
    assert "(/vision)" in capsys.readouterr().out


def test_agent_vision_on_sends_image_part(agent, server, ws):
    raw = png_bytes()
    put(ws, "a.png", raw)
    agent.vision = True
    agent.run_turn("what is @a.png")
    content = last_user(server)["content"]
    assert isinstance(content, list) and content[0]["type"] == "text" and "what is @a.png" in content[0]["text"]
    parts = [p for p in content if p["type"] == "image_url"]
    assert len(parts) == 1
    assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")
    import base64
    assert base64.b64decode(parts[0]["image_url"]["url"].split(",", 1)[1]) == raw


def test_quoted_path_and_gif(ws):
    (ws.root / "my pics").mkdir()
    put(ws, "my pics/x y.gif", gif_bytes())
    _t, warns, imgs = mentions.expand_ex(ws, 'see @"my pics/x y.gif"', vision=True)
    assert not warns and imgs[0].mime == "image/gif" and imgs[0].name == "my pics/x y.gif"


def test_magic_mismatch_refused(ws):
    put(ws, "fake.png", b"this is not a png at all")
    put(ws, "wrong.png", gif_bytes())
    _t, warns, imgs = mentions.expand_ex(ws, "@fake.png @wrong.png", vision=True)
    assert imgs == [] and len(warns) == 2
    assert "not a PNG" in warns[0] and "contents are GIF" in warns[1]


def test_size_cap_without_pillow_refuses(ws, monkeypatch):
    put(ws, "big.png", png_bytes(40, 40, noise=True))
    monkeypatch.setattr(images, "MAX_IMAGE_BYTES", 500)
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError(n)) if n.startswith("PIL") else real(n, *a, **k))
    _t, warns, imgs = mentions.expand_ex(ws, "@big.png", vision=True)
    assert imgs == [] and "broken or partial" in warns[0] and ("--force-reinstall Pillow" in warns[0] or "pipx reinstall" in warns[0])


def test_size_cap_downscales_with_pillow(ws, monkeypatch):
    pytest.importorskip("PIL")
    put(ws, "big.png", png_bytes(300, 300, noise=True))
    raw = (ws.root / "big.png").stat().st_size
    monkeypatch.setattr(images, "MAX_IMAGE_BYTES", raw // 3)
    _t, warns, imgs = mentions.expand_ex(ws, "@big.png", vision=True)
    assert len(imgs) == 1 and len(imgs[0].data) <= raw // 3 and images.sniff(imgs[0].data) == "image/png"
    assert any("downscaled" in w for w in warns)


def test_fourth_image_dropped_with_note(ws):
    for n in "abcd":
        put(ws, f"{n}.png", png_bytes())
    _t, warns, imgs = mentions.expand_ex(ws, "@a.png @b.png @c.png @d.png", vision=True)
    assert [i.name for i in imgs] == ["a.png", "b.png", "c.png"]
    assert any("d.png" in w and "only 3 images" in w for w in warns)


def test_image_outside_project_refused(ws, tmp_path):
    (tmp_path / "out.png").write_bytes(png_bytes())
    _t, warns, imgs = mentions.expand_ex(ws, "@../out.png", vision=True)
    assert imgs == [] and "outside the project" in warns[0]
    ws.allow_outside = True
    _t, warns, imgs = mentions.expand_ex(ws, "@../out.png", vision=True)
    assert len(imgs) == 1


def test_plain_expand_still_two_tuple(ws):
    put(ws, "a.png", png_bytes())
    out = mentions.expand(ws, "@a.png")
    assert len(out) == 2


# -- read_file on an image ------------------------------------------------------------
def test_read_file_image_describes_without_bytes(ws):
    put(ws, "a.png", png_bytes(5, 4))
    out = tools.t_read_file(ws, "a.png")
    assert "PNG image, 5x4 pixels" in out and "@a.png" in out and "/vision" in out and "\x89" not in out
    put(ws, "g.gif", gif_bytes())
    assert "GIF image, 3x2 pixels" in tools.t_read_file(ws, "g.gif")
    put(ws, "bad.png", b"text")
    with pytest.raises(ToolError, match="not a PNG"):
        tools.t_read_file(ws, "bad.png")


# -- sessions and context -------------------------------------------------------------
def test_session_round_trip_has_placeholder_no_base64(agent, server, ws, store):
    agent.sessions = store
    put(ws, "shot.png", png_bytes(8, 8, noise=True))
    agent.vision = True
    server.script = [{"text": "I see it"}, {"text": "second"}]
    agent.run_turn("describe @shot.png")
    raw = next(store.dir.glob("*.json")).read_text()
    assert "base64" not in raw and "data:image" not in raw
    saved = json.loads(raw)["messages"][0]["content"]
    assert isinstance(saved, str) and "[image: shot.png, 1 KB]" in saved
    assert any(m.get("_images") for m in agent.messages if m["role"] == "user")   # live copy keeps the bytes

    fresh = type(agent)("custom", "fake", agent.base_url, "k", ws, agent.perms, mode="auto")
    fresh.sessions = store
    fresh.resume(store.latest())                      # must not crash
    fresh.run_turn("and now?")
    sent = server.requests[-1]["messages"]
    assert not any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"]) for m in sent)
    assert any("[image: shot.png" in str(m.get("content")) for m in sent)


def test_load_replaces_placeholder_image_parts(store):
    store.dir.mkdir(parents=True)
    msgs = [{"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {"url": "[image: a.png, 3 KB]"}}]},
            {"role": "assistant", "content": "ok"}]
    (store.dir / "s1.json").write_text(json.dumps({"messages": msgs}))
    data = store.load("s1")
    content = data["messages"][0]["content"]
    assert isinstance(content, str) and "hi" in content and "[image: no longer available]" in content


def test_estimate_uses_fixed_cost_not_base64_length():
    big = "A" * 400_000
    img = {"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64," + big}}]}
    tokens = C.estimate_tokens([img])
    assert C.IMAGE_TOKENS <= tokens < C.IMAGE_TOKENS + 50
    assert C.estimate_tokens([img, img]) > 2 * C.IMAGE_TOKENS


def test_trim_history_with_list_content():
    u = {"role": "user", "content": [{"type": "text", "text": "q"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}
    a = {"role": "assistant", "content": "a"}
    kept, dropped = C.trim_history([u, a, u])
    assert kept == [u, a] and dropped == 1
    kept, dropped = C.trim_history([u, a, {"role": "user", "content": {"oops": 1}}])
    assert dropped == 1


def test_summary_and_transcript_keep_list_content():
    u = {"role": "user", "content": [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}
    assert "[image]" in C.render_transcript([u]) and "AAAA" not in C.render_transcript([u])
    out = C.apply_summary([{"role": "system", "content": "s"}, {"role": "user", "content": "old"}, u], 2, "SUMMARY")
    content = out[1]["content"]
    assert isinstance(content, list) and content[0]["text"].startswith("[Summary") and "look" in content[0]["text"]
    assert any(p["type"] == "image_url" for p in content)


def test_truncate_fallback_handles_list_content():
    u = {"role": "user", "content": [{"type": "text", "text": "x" * 1000}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}
    msgs = [{"role": "system", "content": "s"}] + [u, {"role": "assistant", "content": "a"}] * 8
    C.truncate_fallback(msgs, 3000)
    assert msgs[0]["role"] == "system" and len(msgs) < 17


# -- /vision --------------------------------------------------------------------------
def test_vision_command(agent, capsys):
    repl.handle_command(agent, "/vision")
    assert "Vision: auto" in capsys.readouterr().out
    repl.handle_command(agent, "/vision on")
    assert agent.vision == "on" and "Vision: on" in capsys.readouterr().out
    repl.handle_command(agent, "/vision off")
    assert agent.vision == "off"
    repl.handle_command(agent, "/vision auto")
    assert agent.vision == "auto"
    repl.handle_command(agent, "/vision maybe")
    assert "Usage: /vision on|off|auto" in capsys.readouterr().out


def test_provider_config_flag_sets_vision(agent, monkeypatch):
    from pycode import config
    config.write_config({"providers": {"openai": {"vision": True}}})
    repl.switch_provider(agent, "openai", "http://x/v1", "k", "m")
    assert agent.vision == "on"
    repl.switch_provider(agent, "groq", "http://x/v1", "k", "m")
    assert agent.vision == "auto"
    config.write_config({"providers": {"groq": {"vision": False}}})
    repl.switch_provider(agent, "groq", "http://x/v1", "k", "m")
    assert agent.vision == "off"


def test_help_lists_vision(agent, capsys):
    repl.handle_command(agent, "/help")
    assert "/vision" in capsys.readouterr().out
