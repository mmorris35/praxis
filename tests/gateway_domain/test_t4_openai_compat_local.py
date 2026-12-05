"""T4: provider openai_compat sends exactly one chat request to a local server
and returns its answer. The server is a fake on 127.0.0.1 inside the test."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from conftest import DEFAULT_PROMPT


def _start_fake_server():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append({"path": self.path, "headers": dict(self.headers), "body": body})
            payload = json.dumps({
                "id": "chatcmpl-local", "object": "chat.completion", "created": 0,
                "model": body.get("model", ""),
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "local answer"}}],
            }).encode()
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


def test_t4_openai_compat_hits_local_server_once(configure, monkeypatch):
    # Keys for the hosted providers are present: they must be ignored.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-must-not-be-used")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-must-not-be-used")
    server, calls = _start_fake_server()
    try:
        port = server.server_address[1]
        configure("default", provider="openai_compat",
                  base_url=f"http://127.0.0.1:{port}/v1", model="local-test")
        from gateway import llm
        answer = asyncio.run(llm.chat("What does it say?", "[Source 1] doc"))
    finally:
        server.shutdown()
        server.server_close()

    assert answer == "local answer"
    assert len(calls) == 1
    call = calls[0]
    assert call["path"] == "/v1/chat/completions"
    assert call["body"]["model"] == "local-test"
    assert call["body"]["messages"][0] == {"role": "system", "content": DEFAULT_PROMPT}
    auth = {k.lower(): v for k, v in call["headers"].items()}.get("authorization", "")
    assert "must-not-be-used" not in auth
