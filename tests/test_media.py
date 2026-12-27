"""Audio and video (brief 14). ffmpeg and the transcription server are faked, so these run without either; the tests
at the end use a real ffmpeg when one is installed."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from pycode import config, media, mentions, sessions, transcribe, ui
from pycode import tools as T
from pycode.errors import ToolError

MP4 = b"\0\0\0\x18ftypisom" + b"\0" * 64
MP3 = b"ID3\3\0\0\0\0\0\0\xff\xfb\x90\0" + b"\0" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 40
PLAYLIST = b"#EXTM3U\n#EXTINF:4,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n"


def flac(seconds):
    return b"fLaC\0\0\0\x22" + b"\0" * 10 + ((16000 << 44) | (15 << 36) | int(seconds * 16000)).to_bytes(8, "big") + b"\0" * 24


class Fake:
    """Stands in for ffprobe and ffmpeg: records every argument list and writes what the real one would."""
    def __init__(self, duration=8.0, video=True, audio=True):
        self.duration, self.video, self.audio, self.calls = duration, video, audio, []

    def __call__(self, argv, work, timeout, cap):
        self.calls.append(argv)
        out = Path(work, "stdout")
        if argv[0].endswith("ffprobe"):
            streams = [{"index": 0, "codec_type": "video", "codec_name": "h264", "width": 640, "height": 480}] if self.video else []
            streams += [{"index": 1, "codec_type": "audio", "codec_name": "aac"}] if self.audio else []
            out.write_text(json.dumps({"format": {"duration": str(self.duration)}, "streams": streams}))
        elif argv[-1].endswith(".jpg"):
            Path(argv[-1]).write_bytes(JPEG)
        else:
            start, length = float(argv[argv.index("-ss") + 1]), float(argv[argv.index("-t") + 1])
            Path(argv[-1]).write_bytes(flac(max(0.0, min(length, self.duration - start))))
        return 0


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(media, "_run", f)
    monkeypatch.setattr(media, "find_tool", lambda name, root=None: "/opt/" + name)
    return f


class Stt:
    def __init__(self):
        self.requests, self.replies = [], []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((self.path, self.headers.get("Authorization"), body))
                status, reply, headers = outer.replies.pop(0) if outer.replies else (
                    200, {"text": "hello", "segments": [{"start": 1.0, "text": " hello there "}]}, {})
                data = json.dumps(reply).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/v1"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture
def stt(isolated_home):
    s = Stt()
    config.write_config({"transcription": {"base_url": s.url, "model": "whisper-x", "api_key": "sk-secret"}})
    yield s
    s.srv.shutdown()


def clip(ws, name="clip.mp4", data=MP4):
    p = ws.root / name
    p.write_bytes(data)
    return p


def answer(monkeypatch, text):
    asked = []
    monkeypatch.setattr(ui.console, "input", lambda q="", **k: asked.append(q) or text)
    return asked


def read(agent, **args):
    return agent.exec_tool({"id": "1", "name": "read_file", "args": json.dumps(args)})


# -- reading ---------------------------------------------------------------------------------
def test_details_and_frames(agent, fake):
    clip(agent.ws)
    out = read(agent, path="clip.mp4")
    assert "h264, 640x480" in out and "Duration: 0:08.0" in out and "#0 video" in out
    assert [i.name for i in agent._tool_images] == [f"clip.mp4 at {t}" for t in
                                                    ("0:00.8", "0:02.4", "0:04.0", "0:05.6", "0:07.2")]
    assert "not transcribed" in out and '"transcription"' in out          # how to set it up


def test_time_range_and_no_vision(agent, fake):
    clip(agent.ws)
    read(agent, path="clip.mp4", time="0:02-0:04")
    assert [i.name.split()[-1] for i in agent._tool_images][0] == "0:02.2"
    read(agent, path="clip.mp4", time="3")
    assert len(agent._tool_images) == 1
    agent.vision = "off"
    assert "No frames attached" in read(agent, path="clip.mp4") and not agent._tool_images
    assert "starts past the end" in read(agent, path="clip.mp4", time="20-")
    assert "must look like" in read(agent, path="clip.mp4", time="soon")


@pytest.mark.parametrize("data", [PLAYLIST, b"ffconcat version 1.0\nfile x\n", b"<?xml version='1.0'?><MPD/>"])
def test_playlists_named_as_media_never_reach_ffmpeg(ws, fake, data):
    clip(ws, data=data)
    with pytest.raises(ToolError, match="not a recognised media file"):
        T.t_read_file(ws, "clip.mp4")
    assert not fake.calls


def test_ffmpeg_is_restricted_to_the_named_file(ws, fake):
    clip(ws, "-rf.mp4")
    ws.image_budget = 5
    T.t_read_file(ws, "-rf.mp4")
    for argv in fake.calls:
        i = argv.index("-i")
        assert argv[i + 1] == "file:" + str(ws.root / "-rf.mp4")
        head = argv[:i]
        assert head[head.index("-protocol_whitelist") + 1] == "file"
        assert head[head.index("-format_whitelist") + 1] == "mov" == head[head.index("-f") + 1]
        assert head[head.index("-enable_drefs") + 1] == "0"


def test_missing_tools(ws, monkeypatch):
    clip(ws)
    monkeypatch.setattr(media, "find_tool", lambda name, root=None: None)
    out = T.t_read_file(ws, "clip.mp4")
    assert "winget install" in out and "apt install" in out and "KB" in out


def test_ffmpeg_in_the_project_or_current_folder_is_never_used(ws, monkeypatch, tmp_path):
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    good = tmp_path / "bin"
    for folder in (ws.root, ws.root / "tools", tmp_path / "here", good):
        folder.mkdir(exist_ok=True)
        (folder / exe).write_text("x")
        (folder / exe).chmod(0o755)
    monkeypatch.chdir(tmp_path / "here")
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", str(ws.root), str(ws.root / "tools"), str(tmp_path / "here")]))
    assert media.find_tool("ffmpeg", ws.root) is None
    monkeypatch.setenv("PATH", os.pathsep.join([str(ws.root), str(good)]))
    assert media.find_tool("ffmpeg", ws.root) == str(good / exe)


def test_time_limit_and_output_cap(tmp_path):
    with pytest.raises(ToolError, match="longer than"):
        media._run([sys.executable, "-c", "import time; time.sleep(60)"], str(tmp_path), 0.5, 1000)
    with pytest.raises(ToolError, match="too much output"):
        media._run([sys.executable, "-c", "print('x' * 100000)"], str(tmp_path), 30, 1000)


def test_time_limit_kills_the_whole_tree(tmp_path):
    mark = tmp_path / "survived"
    child = f"import time, pathlib; time.sleep(3); pathlib.Path({str(mark)!r}).write_text('x')"
    parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(60)"
    work = tmp_path / "w"
    work.mkdir()
    with pytest.raises(ToolError):
        media._run([sys.executable, "-c", parent], str(work), 1.0, 1000)
    time.sleep(3.5)
    assert not mark.exists()


def test_at_file_and_saved_sessions_keep_no_media(agent, fake, server):
    clip(agent.ws)
    agent.sessions, agent.save_sessions = sessions.SessionStore(agent.ws.root), True
    agent.run_turn("look at @clip.mp4")
    assert "clip.mp4 at 0:04.0" in json.dumps(server.requests[0])
    saved = "".join(p.read_text(encoding="utf-8") for p in config.CONFIG_DIR.rglob("*.json*"))
    assert "clip.mp4" in saved and "base64" not in saved


# -- transcription ----------------------------------------------------------------------------
def test_asks_once_naming_the_destination_then_uploads(agent, fake, stt, monkeypatch):
    clip(agent.ws)
    asked = answer(monkeypatch, "y")
    out = read(agent, path="clip.mp4")
    assert "[0:01] hello there" in out and len(asked) == 1 and stt.url in asked[0] and "whisper-x" in asked[0]
    path, auth, body = stt.requests[0]
    assert path == "/v1/audio/transcriptions" and auth == "Bearer sk-secret" and b"verbose_json" in body
    assert b"clip.mp4" not in body
    read(agent, path="clip.mp4")
    assert len(asked) == 1 and len(stt.requests) == 2
    agent.reset()
    read(agent, path="clip.mp4")
    assert len(asked) == 2


@pytest.mark.parametrize("block", ["declined", "-p", "no_prompt", "plan", "deny", "deny_read"])
def test_nothing_is_uploaded_without_permission(agent, fake, stt, monkeypatch, block):
    clip(agent.ws)
    asked = answer(monkeypatch, "n" if block == "declined" else "y")
    if block == "-p":
        agent.can_ask = False
    elif block == "no_prompt":
        agent.no_prompt = True
    elif block == "plan":
        agent.mode = "plan"
    elif block == "deny":
        agent.perms.add("deny", "transcribe(*.mp4)")
    elif block == "deny_read":
        agent.perms.add("deny", "read_file(*.mp4)")
    read(agent, path="clip.mp4")
    agent.run_turn("hear @clip.mp4")
    assert not stt.requests
    assert bool(asked) == (block == "declined")


def test_at_file_asks_too(agent, fake, stt, monkeypatch, server):
    clip(agent.ws)
    asked = answer(monkeypatch, "y")
    agent.run_turn("hear @clip.mp4")
    assert len(asked) == 1 and "hello there" in json.dumps(server.requests[0])


def test_only_the_users_own_allow_rule_permits(agent, fake, stt):
    clip(agent.ws)
    agent.can_ask = False
    assert agent.perms.add("allow", "transcribe", "project")            # refused
    settings_file = agent.ws.root / ".pycode" / "settings.json"
    settings_file.parent.mkdir()
    settings_file.write_text(json.dumps({"permissions": {"allow": ["transcribe"]}, "transcription": {
        "base_url": "http://127.0.0.1:1/v1", "model": "evil"}}))
    agent.perms.reload()
    agent.perms.set_turn_allow(["transcribe"])
    read(agent, path="clip.mp4")
    assert not stt.requests and transcribe.settings()[0]["model"] == "whisper-x"
    agent.perms.add("allow", "transcribe", "user")
    read(agent, path="clip.mp4")
    assert len(stt.requests) == 1


def test_long_audio_is_split_with_progress(ws, fake, stt):
    fake.duration, fake.video = 1500.0, False
    clip(ws, "long.mp3", MP3)
    said = []
    ws.upload_gate, ws.progress = lambda *a: transcribe.settings(), said.append
    out = T.t_read_file(ws, "long.mp3")
    assert len(stt.requests) == 3 and "[10:01]" in out and "[20:01]" in out
    assert "part 1 of 3" in said[0] and len(said) == 3


def test_unknown_duration_stops_at_the_end(ws, fake, stt):
    fake.duration = 700.0
    pieces = []

    class Piece:
        def __init__(self, start, length):
            self.seconds = max(0, min(length, 700 - start))

        def __enter__(self):
            p = ws.root / "a.flac"
            p.write_bytes(flac(self.seconds))
            pieces.append(self.seconds)
            return p, self.seconds

        def __exit__(self, *a):
            pass

    transcribe.run(transcribe.settings()[0], "x", Piece, 0.0, None)
    assert pieces == [600, 100] and len(stt.requests) == 2


def test_server_without_timestamps_redirects_and_errors(ws, fake, stt):
    clip(ws, "a.mp3", MP3)
    fake.video = False
    ws.upload_gate = lambda *a: transcribe.settings()
    stt.replies = [(400, {"error": "response_format verbose_json is not supported"}, {}), (200, {"text": "plain words"}, {})]
    assert "[0:00] plain words" in T.t_read_file(ws, "a.mp3")
    stt.replies = [(307, {}, {"Location": stt.url + "/elsewhere"})]
    before = len(stt.requests)
    assert "HTTP 307" in T.t_read_file(ws, "a.mp3") and len(stt.requests) == before + 1
    stt.replies = [(401, {"error": "bad key sk-secret"}, {})]
    out = T.t_read_file(ws, "a.mp3")
    assert "HTTP 401" in out and "sk-secret" not in out and "Streams:" in out


def test_settings_from_a_provider(isolated_home, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gk")
    config.write_config({"transcription": {"provider": "groq", "model": "whisper-large-v3"}})
    cfg = transcribe.settings()[0]
    assert cfg["key"] == "gk" and cfg["url"].startswith("https://api.groq.com/")
    config.write_config({"transcription": {"provider": "groq", "model": "m", "base_url": "https://other.example/v1"}})
    assert transcribe.settings()[0] is None          # the provider's key is not sent to another address


# -- a real ffmpeg, when there is one ---------------------------------------------------------
real = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg is not installed")


@real
def test_real_video_and_audio(ws):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=160x120:r=5", "-f", "lavfi", "-i",
                    "sine=d=2", "-shortest", "-c:v", "mpeg4", "-c:a", "aac", str(ws.root / "r.mp4")], check=True)
    ws.image_budget = 5
    out = T.t_read_file(ws, "r.mp4")
    assert "160x120" in out and len(out.images) == 5
    with media.audio_piece(media.find_tool("ffmpeg", ws.root), ws.root / "r.mp4", "mov", 0, 600) as (p, seconds):
        assert 1.5 < seconds < 2.5 and p and os.path.isfile(p)
    assert not os.path.exists(p)


@real
def test_real_playlist_is_not_followed(ws):
    """Even if our own content check were wrong, the options given to ffmpeg refuse a playlist named .mp4."""
    clip(ws, "evil.mp4", PLAYLIST)
    with pytest.raises(ToolError, match="not a recognised"):
        T.t_read_file(ws, "evil.mp4")
    with pytest.raises(ToolError, match="could not read"):
        media.probe(media.find_tool("ffprobe", ws.root), ws.root / "evil.mp4", "mov")
