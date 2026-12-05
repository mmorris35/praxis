"""T9: the budget counts tokens the way the model does. With llm.tokenize_url
(openai_compat) a fake tokenizer on 127.0.0.1 that counts 2 chars/token decides
the fit, and the fitted prompt stays under the budget by that count. Without it,
llm.chars_per_token (default 3) sets the estimate."""

import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import BASE_LLM

QUESTION = "What does the guideline require?"


def _start_fake_tokenizer(chars_per_token=2):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(self.path)
            n = math.ceil(len(body["content"]) / chars_per_token)
            payload = json.dumps({"tokens": list(range(n))}).encode()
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


def _chunks():
    return [{"id": f"c{i}", "text": f"chunk-{i} " + "x" * 600, "source": f"src{i}", "section": f"s{i}",
             "control_id": "", "control_title": "", "score": 1.0 - i / 10} for i in range(4)]


def _true_total(system, ctx):
    two = lambda s: math.ceil(len(s) / 2)
    from gateway import llm
    return two(system) + two(llm.user_message(QUESTION, ctx)) + BASE_LLM["max_tokens"]


def test_t9_tokenizer_count_keeps_prompt_under_budget(configure):
    server, calls = _start_fake_tokenizer(2)
    try:
        port = server.server_address[1]
        budget = 1100
        configure("default", provider="openai_compat", base_url=f"http://127.0.0.1:{port}/v1",
                  tokenize_url=f"http://127.0.0.1:{port}/tokenize", max_context_tokens=budget)
        from gateway import domain
        from gateway.context import build_context
        system = domain.get_domain()["system_prompt"]
        ctx, _, kept = build_context(QUESTION, [], _chunks())
    finally:
        server.shutdown()
        server.server_close()

    assert calls and set(calls) == {"/tokenize"}
    assert kept and _true_total(system, ctx) <= budget


def test_t9_estimate_alone_would_overflow(configure):
    # Same budget, no tokenizer: the 3 chars/token estimate lets in a prompt
    # that is over budget at the model's real 2 chars/token.
    configure("default", provider="openai_compat", base_url="http://127.0.0.1:9/v1", max_context_tokens=1100)
    from gateway import domain
    from gateway.context import build_context
    ctx, _, _ = build_context(QUESTION, [], _chunks())
    assert _true_total(domain.get_domain()["system_prompt"], ctx) > 1100


def test_t9_chars_per_token_from_config(configure):
    from gateway import llm
    configure("default", provider="anthropic")
    assert llm.count_tokens("x" * 9) == 3
    configure("default", provider="anthropic", chars_per_token=2)
    assert llm.count_tokens("x" * 9) == 5


@pytest.mark.parametrize("llm_cfg, name", [
    ({"provider": "anthropic", "tokenize_url": "http://127.0.0.1:8080/tokenize"}, "tokenize_url"),
    ({"provider": "anthropic", "chars_per_token": 0}, "chars_per_token"),
    ({"provider": "anthropic", "chars_per_token": "3"}, "chars_per_token"),
])
def test_t9_bad_token_config_refused_by_name(llm_cfg, name):
    from gateway import llm
    with pytest.raises(ValueError, match=name):
        llm.check_config({**BASE_LLM, **llm_cfg})


def test_t9_tokenizer_failure_names_the_url(configure):
    configure("default", provider="openai_compat", base_url="http://127.0.0.1:9/v1",
              tokenize_url="http://127.0.0.1:9/tokenize")
    from gateway import llm
    with pytest.raises(RuntimeError, match="tokenize_url"):
        llm.count_tokens("hello")
