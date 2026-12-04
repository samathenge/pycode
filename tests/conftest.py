import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pycode import config, ui
from pycode.agent import Agent
from pycode.permissions import PermissionManager
from pycode.workspace import Workspace


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home" / ".pycode"
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(config, "CONFIG_PATH", home / "config.json")
    return home


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    w = Workspace(root, shell="auto")
    yield w
    w.shell.shutdown()


@pytest.fixture
def perms(ws):
    return PermissionManager(ws.root)


class FakeServer:
    """Scripted OpenAI-compatible server. script: list of dicts, one per request."""
    def __init__(self):
        self.script, self.requests, self.default = [], [], {"text": "ok"}
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                step = outer.script.pop(0) if outer.script else outer.default
                if step.get("status"):
                    data = json.dumps({"error": {"message": step.get("message", "boom")}}).encode()
                    self.send_response(step["status"])
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if not body.get("stream"):
                    data = json.dumps({"id": "c", "object": "chat.completion", "created": 0, "model": "f", "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": step.get("text", "")}, "finish_reason": "stop"}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if step.get("reject_usage") and "stream_options" in body:
                    data = b'{"error":{"message":"unknown parameter stream_options"}}'
                    self.send_response(400)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                def chunk(delta, fin=None, **extra):
                    d = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "f",
                         "choices": [{"index": 0, "delta": delta, "finish_reason": fin}] if delta is not None else []}
                    d.update(extra)
                    return "data: " + json.dumps(d) + "\n\n"
                out = [chunk({"role": "assistant", "content": ""})]
                if step.get("text"):
                    out.append(chunk({"content": step["text"]}))
                for i, tc in enumerate(step.get("tool_calls", [])):
                    args = json.dumps(tc["args"])
                    out.append(chunk({"tool_calls": [{"index": i, "id": f"call_{len(outer.requests)}_{i}", "type": "function",
                                                      "function": {"name": tc["name"], "arguments": ""}}]}))
                    out.append(chunk({"tool_calls": [{"index": i, "function": {"arguments": args}}]}))
                out.append(chunk({}, "tool_calls" if step.get("tool_calls") else "stop"))
                if step.get("usage") and "stream_options" in body:
                    out.append(chunk(None, usage=step["usage"]))
                out.append("data: [DONE]\n\n")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for o in out:
                    self.wfile.write(o.encode())

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/v1"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture
def server():
    s = FakeServer()
    yield s
    s.srv.shutdown()


@pytest.fixture
def agent(ws, perms, server, monkeypatch):
    monkeypatch.setattr("pycode.agent.RETRY_DELAYS", (0, 0, 0))
    a = Agent("custom", "fake", server.url, "k", ws, perms, mode="auto", window=100_000)
    return a
