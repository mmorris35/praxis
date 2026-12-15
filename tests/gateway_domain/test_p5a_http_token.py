"""P5a: the HTTP search server answers only callers that send its bearer token (Bilby, P5 key cacda59b). A real
FastMCP server runs in a subprocess (tests/mcp fakes fastmcp for its own tests), started through the CLI's own
path (read_token, make_search_server, run); only rag.retrieve is replaced, by a counter, so 'the tool was never
reached' is measured, not assumed."""

import json
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from conftest import ROOT

SERVER = r'''
import sys
sys.path.insert(0, sys.argv[1])  # the repo root only, as praxis_cli.py runs: core/ on the path would shadow `mcp`
counter, token_file, port = sys.argv[2], sys.argv[3], sys.argv[4]
import core.gateway.rag as rag
def counting_retrieve(query, top_k=None, **kw):
    open(counter, "a").write("x")
    return []
rag.retrieve = counting_retrieve
rag._load_config = lambda: {"rag": {"top_k": 4, "collection": "kb"}}
import core.mcp.cli as cli
cli._check_domain = lambda: None
from core.mcp.server import make_search_server
print("ROUTES", [r.path for r in make_search_server("probe").http_app(transport="streamable-http").routes], flush=True)
cli.mcp(["http", "--token-file", token_file, "--port", port], standalone_mode=False)
'''


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path):
    token = tmp_path / "token"
    token.write_text("right-token\n")
    token.chmod(0o600)
    counter = tmp_path / "count"
    counter.write_text("")
    port = _port()
    proc = subprocess.Popen([sys.executable, "-c", SERVER, str(ROOT), str(counter), str(token), str(port)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    routes = proc.stdout.readline()
    if not routes.startswith("ROUTES"):
        proc.kill()
        pytest.fail("the server did not start: " + routes + proc.stdout.read()[-2000:])
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", counter, routes
    proc.kill()
    proc.wait()


def call(url, method="POST", token=None, body=None, session=None):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if session:
        headers["mcp-session-id"] = session
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "twin", "version": "1"}}}
CALL = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "knowledge_search", "arguments": {"query": "account management"}}}


def test_p5a_every_route_and_method_needs_the_token_and_the_tool_is_never_reached(server):
    base, counter, routes = server
    assert routes.strip() == "ROUTES ['/mcp']"  # the app serves one route; it is the one checked below
    for method in ("POST", "GET", "DELETE"):
        for token in (None, "wrong-token"):
            status, _, _ = call(f"{base}/mcp", method, token, INIT if method == "POST" else None)
            assert status == 401, (method, token, status)
    status, _, _ = call(f"{base}/mcp", "POST", "wrong-token", CALL)
    assert status == 401
    assert counter.read_text() == ""  # knowledge_search never ran
    assert call(f"{base}/anything-else", "GET", "right-token")[0] == 404  # nothing else is served


def test_p5a_the_right_token_reaches_knowledge_search(server):
    base, counter, _ = server
    status, headers, _ = call(f"{base}/mcp", "POST", "right-token", INIT)
    assert status == 200, status
    session = {k.lower(): v for k, v in headers.items()}.get("mcp-session-id")
    call(f"{base}/mcp", "POST", "right-token", {"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
    status, _, body = call(f"{base}/mcp", "POST", "right-token", CALL, session)
    assert status == 200 and "No relevant results" in body, (status, body[:300])
    assert counter.read_text() == "x"  # reached exactly once
