"""Automatic vision: images and scanned PDF pages, refusals, message order, what is kept, and rendering safety."""
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from pycode import actionlog, context as C, pdfrender, repl, richfiles, tools, vision
from pycode.diagnostics import describe_error
from pycode.sessions import SessionStore

from test_images import png_bytes

NO_VISION = {"status": 400, "message": "Invalid content type. image_url is only supported by certain models."}
ROOT = Path(__file__).resolve().parent.parent


# -- helpers --------------------------------------------------------------------------
def make_pdf(path, pages, **kw):
    """pages: "scan" for a page that is only a picture, anything else is that page's text."""
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas
    c = Canvas(str(path), **kw)
    for p in pages:
        if p == "scan":
            c.drawImage(ImageReader(Image.new("RGB", (60, 80), (20, 90, 160))), 50, 300, 300, 400)
        else:
            c.drawString(72, 700, p)
        c.showPage()
    c.save()


def raw_pdf(path, media="[0 0 612 792]", catalog="", page="", extra=()):
    """A one-page PDF written by hand, with a correct xref table."""
    objs = [f"<< /Type /Catalog /Pages 2 0 R {catalog} >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            f"<< /Type /Page /Parent 2 0 R /MediaBox {media} {page} >>", *extra]
    out, offsets = bytearray(b"%PDF-1.7\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    path.write_bytes(out)


def images_in(request):
    return [p for m in request["messages"] if isinstance(m.get("content"), list) for p in m["content"] if p["type"] == "image_url"]


def text_of(request):
    return "\n".join(C.content_text(m.get("content")) for m in request["messages"])


def check_order(requests):
    """What the strictest providers insist on."""
    for r in requests:
        prev, pending = None, set()
        for m in r["messages"]:
            role = m["role"]
            assert "_images" not in m
            if role == "tool":
                assert isinstance(m["content"], str) and m["tool_call_id"] in pending
                pending.remove(m["tool_call_id"])
            else:
                assert not pending, "a tool call was not answered first"
                assert not (role == "user" and prev in ("user", "tool")), (prev, role)
                pending = {c["id"] for c in m.get("tool_calls") or []}
            prev = role


def read(*paths):
    return {"tool_calls": [{"name": "read_file", "args": {"path": p} if isinstance(p, str) else p} for p in paths]}


@pytest.fixture
def png(ws):
    (ws.root / "a.png").write_bytes(png_bytes(8, 8))
    return "a.png"


@pytest.fixture
def scan(ws):
    make_pdf(ws.root / "scan.pdf", ["scan"] * 8)
    return "scan.pdf"


# -- what a provider's error means -------------------------------------------------------
class Err(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status_code = status


@pytest.mark.parametrize("status,text", [
    (400, "Invalid content type. image_url is only supported by certain models."),
    (404, "No endpoints found that support image input"),
    (400, "messages[1].content must be a string"),
    (400, "'messages.1' : for 'role:user' the following must be satisfied[('messages.1.content' : value must be a string)]"),
    (400, "Failed to deserialize the JSON body into the target type: messages[1]: unknown variant `image_url`, expected `text`"),
    (500, "image input is not supported - hint: you may need to provide the mmproj"),
    (400, "registry.ollama.ai/library/qwen does not support image input"),
    (400, "this model is missing data required for image input"),
    (400, "Model does not support images. Please use a model that does."),
    (400, "qwen2.5-coder is not a multimodal model"),
    (422, "Image input is not enabled for this model"),
])
def test_refusals_that_mean_no_vision(status, text):
    assert vision.classify(Err(status, text)) == "unsupported"


@pytest.mark.parametrize("status,text,kind", [
    (400, "You uploaded an unsupported image. Please make sure it is valid.", "bad"),
    (400, "Invalid base64 image_url.", None),
    (400, "Could not process image", "bad"),
    (400, "image exceeds 5 MB maximum", "bad"),
    (400, "At most 1 image(s) may be provided in one request", "bad"),
    (400, "This model does not support image format webp", "bad"),
    (413, "Request Entity Too Large", "bad"),
    (429, "image input is not supported right now: rate limit", None),
    (401, "does not support images", None),
    (403, "vision is not supported on your plan", None),
    (400, "This model's maximum context length is 8192 tokens", None),
    (404, "model not found", None),
    (500, "internal error", None),
    (None, "connection reset", None),
    (400, "Provider returned error", "maybe"),
])
def test_other_errors_are_not_taken_for_no_vision(status, text, kind):
    got = vision.classify(Err(status, text))
    assert got != "unsupported"
    if text != "Invalid base64 image_url.":          # either "bad" or "maybe" is safe: neither is remembered
        assert got == kind


# -- auto ---------------------------------------------------------------------------------
def test_auto_sends_a_labelled_image(agent, server, png):
    agent.run_turn("what is @a.png")
    assert len(images_in(server.requests[-1])) == 1
    sent = text_of(server.requests[-1])
    assert "[attached image: a.png]" in sent and "never guess" in sent
    assert isinstance(agent.messages[1]["content"], str)          # history holds no base64
    assert "base64" not in agent.messages[1]["content"]


def test_refusal_retries_once_tells_both_and_is_remembered(agent, server, png, capsys):
    server.script = [NO_VISION, {"text": "I can't see it"}, {"text": "again"}, {"text": "other"}, {"text": "back"}]
    agent.run_turn("what is @a.png")
    assert len(server.requests) == 2 and images_in(server.requests[0]) and not images_in(server.requests[1])
    assert "can't view images" in capsys.readouterr().out
    assert "You have not seen this" in text_of(server.requests[1])
    agent.run_turn("try @a.png again")
    assert len(server.requests) == 3 and not images_in(server.requests[2])
    agent.model = "another-model"                                  # /model: a different model may see them
    agent.run_turn("and you?")
    assert images_in(server.requests[3])
    agent.model = "fake-model-back"
    agent.no_vision.add(agent._vision_key())
    agent.run_turn("and now?")
    assert not images_in(server.requests[4])
    check_order(server.requests)


def test_vision_on_retries_but_does_not_remember(agent, server, png):
    agent.vision = "on"
    server.script = [NO_VISION, {"text": "ok"}]
    agent.run_turn("what is @a.png")
    assert len(server.requests) == 2 and not images_in(server.requests[1]) and not agent.no_vision
    agent.run_turn("next")
    assert not images_in(server.requests[2])                      # the refused image is gone: the chat works


def test_off_sends_nothing_and_says_so(agent, server, png):
    agent.vision = False
    agent.run_turn("what is @a.png")
    assert not images_in(server.requests[-1]) and "Not attached because image sending is off" in text_of(server.requests[-1])


def test_bad_image_is_dropped_not_remembered(agent, server, png):
    server.script = [{"status": 400, "message": "Could not process image"}, {"text": "ok"}, {"text": "fine"}]
    agent.run_turn("what is @a.png")
    assert not agent.no_vision and "does not mean the model lacks vision" in text_of(server.requests[1])
    agent.run_turn("what is @a.png")
    assert images_in(server.requests[2])


def test_unexplained_400_keeps_images_when_they_were_not_the_cause(agent, server, png):
    server.script = [{"status": 400, "message": "Provider returned error"}] * 2
    with pytest.raises(Exception, match="Provider returned error"):
        agent.run_turn("what is @a.png")
    assert not agent.no_vision and vision.count(agent.messages) == 1


def test_rate_limit_is_not_a_refusal(agent, server, png, monkeypatch):
    from pycode import agent as A
    monkeypatch.setattr(A, "RETRY_DELAYS", ())
    agent.client = agent.client.with_options(max_retries=0)
    server.script = [{"status": 429, "message": "slow down"}]
    with pytest.raises(Exception):
        agent.run_turn("what is @a.png")
    assert not agent.no_vision and vision.count(agent.messages) == 1 and len(server.requests) == 1


# -- tools and scanned PDFs ----------------------------------------------------------------
def test_scanned_pages_go_after_all_tool_results(agent, server, ws, png, scan):
    server.script = [read("a.png", "scan.pdf"), {"text": "done"}, {"text": "again"}]
    agent.run_turn("read both")
    req = server.requests[1]
    assert [m["role"] for m in req["messages"][-5:]] == ["assistant", "tool", "tool", "assistant", "user"]
    assert len(images_in(req)) == 5                                # 1 image + 4 pages: five per step
    sent = text_of(req)
    assert "[attached image: scan.pdf page 4]" in sent and "page(s) 5-8" in sent and 'pages="5-8"' in sent
    agent.run_turn("thanks")
    check_order(server.requests)


def test_five_pages_per_call_then_the_rest_and_nothing_piles_up(agent, server, scan):
    server.script = [read("scan.pdf"), read({"path": "scan.pdf", "pages": "6-8"}), {"text": "done"}]
    agent.run_turn("read it all")
    assert len(images_in(server.requests[1])) == 5 and 'pages="6-8"' in text_of(server.requests[1])
    last = server.requests[2]
    assert len(images_in(last)) == 5 and vision.count(agent.messages) == 5
    assert "No longer attached" in text_of(last) and "[attached image: scan.pdf page 8]" in text_of(last)
    assert agent.context_tokens() < 12_000
    check_order(server.requests)


def test_text_pages_stay_text(ws, agent, server):
    make_pdf(ws.root / "mix.pdf", ["Hello words", "scan"])
    server.script = [read("mix.pdf"), {"text": "ok"}]
    agent.run_turn("read")
    assert len(images_in(server.requests[1])) == 1 and "Hello words" in text_of(server.requests[1])
    assert "[attached image: mix.pdf page 2]" in text_of(server.requests[1])


def test_at_mention_of_a_scan(agent, server, scan):
    agent.run_turn("what is in @scan.pdf")
    assert len(images_in(server.requests[-1])) == 5 and "[attached image: scan.pdf page 5]" in text_of(server.requests[-1])


def test_without_vision_the_text_is_as_before_plus_one_note(ws, agent, server, scan):
    before = tools.t_read_file(ws, scan)
    agent.vision = "off"
    server.script = [read("scan.pdf"), {"text": "ok"}]
    agent.run_turn("read")
    result = server.requests[1]["messages"][-1]["content"]
    assert result == before + "\n[Page images not sent: image sending is off (/vision).]"


def test_direct_read_without_an_agent_is_unchanged(ws, scan):
    out = tools.t_read_file(ws, scan)
    assert richfiles.NO_TEXT in out and "not sent" not in out and not hasattr(out, "images")


def test_refused_tool_images_leave_the_chat_usable_after_resume(agent, server, ws, scan):
    agent.sessions = SessionStore(ws.root)
    server.script = [read("scan.pdf"), NO_VISION, {"text": "can't see"}]
    agent.run_turn("read")
    assert not images_in(server.requests[2]) and "You have not seen this" in text_of(server.requests[2])
    check_order(server.requests)
    saved = next(agent.sessions.dir.glob("*.json")).read_text(encoding="utf-8")
    assert "base64" not in saved and '"_images"' not in saved and "scan.pdf page 1" in saved
    fresh = type(agent)("custom", "fake", agent.base_url, "k", ws, agent.perms, mode="auto")
    fresh.sessions = agent.sessions
    fresh.resume(fresh.sessions.latest())
    fresh.run_turn("and now?")
    assert not images_in(server.requests[-1])
    check_order(server.requests[-1:])
    assert not list(ws.root.glob("*.jpg"))


def test_images_key_in_a_session_file_is_ignored(ws):
    store = SessionStore(ws.root)
    store.dir.mkdir(parents=True)
    (store.dir / "x.json").write_text(json.dumps({"messages": [{"role": "user", "content": "hi", "_images": [1]}]}))
    assert "_images" not in store.load("x")["messages"][0]


def test_log_debug_and_print_output_hold_no_image_data(agent, server, scan, capsys):
    from pycode.providers import make_client
    agent.client = make_client("k", agent.base_url, debug=True)
    events = []
    agent.events = lambda *a: events.append(a)
    server.script = [read("scan.pdf"), {"text": "ok"}]
    agent.run_turn("read")
    repl.handle_command(agent, "/log 1")
    blob = capsys.readouterr().out + str(events) + str(actionlog.actions(agent.messages))
    assert "base64" not in blob and "/9j/" not in blob


def test_error_text_is_redacted():
    e = Exception("bad request: data:image/jpeg;base64," + "A" * 3000 + " and " + "B" * 3000)
    out = describe_error(e)
    assert len(out) < 200 and "<omitted>" in out


def test_compaction_counts_and_drops_images():
    img = object()
    msg = {"role": "user", "content": "hi", "_images": [img, img]}
    assert C.estimate_tokens([msg]) >= 2 * C.IMAGE_TOKENS
    msgs = [{"role": "system", "content": "s"}, msg, {"role": "assistant", "content": "a"}, {"role": "user", "content": "q"}]
    C.truncate_fallback(msgs, 500)
    assert vision.count(msgs) == 0


def test_deny_rule_still_applies(agent, server, scan):
    agent.perms.add("deny", "read_file", "session")
    server.script = [read("scan.pdf"), {"text": "ok"}]
    agent.run_turn("read")
    assert not images_in(server.requests[1])


def test_subagent_reads_a_scan_and_shares_what_it_learns(agent, server, scan):
    server.script = [{"tool_calls": [{"name": "task", "args": {"description": "look", "prompt": "read scan.pdf"}}]},
                     read("scan.pdf"), NO_VISION, {"text": "sub cannot see"}, {"text": "parent done"}]
    agent.run_turn("delegate")
    assert images_in(server.requests[2]) and not images_in(server.requests[3])
    assert agent.no_vision and vision.count(agent.messages) == 0
    check_order(server.requests)


# -- rendering safety -----------------------------------------------------------------------
def test_huge_and_tiny_declared_pages_are_capped(tmp_path):
    from io import BytesIO
    from PIL import Image
    for name, media in (("huge", "[0 0 10000000 10000000]"), ("thin", "[0 0 1 10000000]"), ("tiny", "[0 0 2 2]")):
        raw_pdf(tmp_path / f"{name}.pdf", media)
        got, _problem = pdfrender.render(tmp_path / f"{name}.pdf", [1])
        for data in got.values():
            w, h = Image.open(BytesIO(data)).size
            assert max(w, h) <= pdfrender.MAX_SIDE + 1 and w * h <= pdfrender.MAX_PIXELS * 1.01


def test_scale_for_unusable_sizes():
    for size in ((0, 10), (10, -1), (float("nan"), 5), (float("inf"), 5)):
        assert pdfrender.scale_for(*size) is None


def test_timeout_kills_the_child(tmp_path, monkeypatch):
    make_pdf(tmp_path / "s.pdf", ["scan"])
    started = []
    real = subprocess.Popen
    monkeypatch.setattr(pdfrender.subprocess, "Popen", lambda *a, **k: started.append(real(*a, **k)) or started[-1])
    monkeypatch.setattr(pdfrender, "TIMEOUT", 0.001)
    got, problem = pdfrender.render(tmp_path / "s.pdf", [1])
    assert got == {} and "longer than" in problem and started[0].poll() is not None


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS does not enforce an address-space limit")
def test_child_memory_is_limited():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from pycode import pdfrender; pdfrender._limit_memory()\n"
            "try:\n    x = bytearray(2 * 1024 ** 3); print('allocated')\nexcept MemoryError:\n    pass\n")
    r = subprocess.run([sys.executable, "-c", code, str(ROOT)], capture_output=True, text=True, timeout=60)
    assert "allocated" not in r.stdout, r.stdout + r.stderr          # refused: MemoryError, or the process ended


def test_scripts_links_and_external_files_are_not_followed(tmp_path):
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(404)
            self.end_headers()
        do_POST = do_GET

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    stream = "<< /Length 8 >>\nstream\nq /X Do Q\nendstream"
    external = (f"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 "
                f"/Length 0 /F << /FS /URL /F ({url}/image) >> >>\nstream\n\nendstream")
    raw_pdf(tmp_path / "x.pdf",
            catalog=f"/OpenAction << /S /JavaScript /JS (app.launchURL\\('{url}/js'\\)) >>",
            page=f"/Contents 4 0 R /Resources << /XObject << /X 5 0 R >> >> "
                 f"/AA << /O << /S /URI /URI ({url}/open) >> >> "
                 f"/Annots [<< /Type /Annot /Subtype /Link /Rect [0 0 612 792] /A << /S /URI /URI ({url}/link) >> >>]",
            extra=(stream, external))
    got, _ = pdfrender.render(tmp_path / "x.pdf", [1])
    srv.shutdown()
    assert got and hits == []


def test_encrypted_and_corrupt_give_a_short_message(ws, agent, server):
    make_pdf(ws.root / "locked.pdf", ["scan"], encrypt="secret")
    (ws.root / "broken.pdf").write_bytes(b"%PDF-1.7\nnot really")
    server.script = [read("locked.pdf", "broken.pdf"), {"text": "ok"}]
    agent.run_turn("read")
    a, b = [m["content"] for m in server.requests[1]["messages"] if m["role"] == "tool"]
    assert "password-protected" in a and b.startswith("Error:") and len(a) < 300 and len(b) < 300


def test_renderer_failure_falls_back_to_text(ws, agent, server, scan, monkeypatch):
    monkeypatch.setattr(pdfrender, "TIMEOUT", 0.001)
    server.script = [read("scan.pdf"), {"text": "ok"}]
    agent.run_turn("read")
    assert not images_in(server.requests[1]) and "page images missing" in text_of(server.requests[1])
