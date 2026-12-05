"""T7: the AMP server comes from config (amp.nellie_url). Unset means AMP is off:
learn() sends nothing. No private network address is hard-coded in core/."""

import json
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from conftest import ROOT


def _start_fake_amp():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append({"path": self.path, "body": body})
            payload = json.dumps({"content": {"id": "lesson-42"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, calls


def test_t7_amp_off_when_url_unset(configure, monkeypatch):
    configure("default")
    from gateway import amp

    def no_post(*args, **kwargs):
        raise AssertionError("AMP is off: nothing may be sent")

    monkeypatch.setattr(amp.requests, "post", no_post)
    assert amp.server_url() is None
    assert amp.learn("Q?", "R") is None


def test_t7_amp_uses_configured_url(configure):
    server, calls = _start_fake_amp()
    try:
        cfg = configure("default")
        cfg["amp"] = {"nellie_url": f"http://127.0.0.1:{server.server_address[1]}/"}
        from gateway import amp
        lesson_id = amp.learn("What is the scope?", "R")
    finally:
        server.shutdown()
        server.server_close()

    assert lesson_id == "lesson-42"
    assert len(calls) == 1
    assert calls[0]["path"] == "/mcp/invoke"
    assert calls[0]["body"]["name"] == "add_lesson"


def test_t7_no_private_address_in_core():
    out = subprocess.run(
        ["grep", "-rnE", "--exclude-dir=__pycache__", r"https?://[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+", "core/"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert out.returncode in (0, 1), out.stderr
    hits = [line for line in out.stdout.splitlines()
            if not re.search(r"https?://127\.0\.0\.1[:/]", line)]
    assert hits == []
