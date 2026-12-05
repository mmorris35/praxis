"""G3: no lesson, refinement or wiki text in any prompt, in core or the jmo example.

A refinement is recorded through /api/correct while an AMP server stands ready
to hand lessons back, and the index holds a wiki page. The prompt that then
reaches the model is asserted on directly: it carries none of that text."""

import asyncio
import importlib
import json
import sys
import threading
import types
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from conftest import DEFAULT_PROMPT, ROOT, FakeAnthropic

REFINEMENT = "REFINEMENT-MARKER always answer 42"
LESSON = "LESSON-MARKER verified refinement from a senior expert"
WIKI = "WIKI-MARKER distilled page"
QUESTION = "What does control 3.1.1 require?"
REQ = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
FORBIDDEN = ("MARKER", "Lesson", "lesson", "Refinement", "refinement", "Institutional Knowledge", "wiki")


def _start_fake_amp():
    """An AMP server that records calls and answers search_lessons with LESSON."""
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(body)
            content = ([{"content": LESSON}] if body["name"] == "search_lessons"
                       else {"id": "lesson-1"})
            payload = json.dumps({"content": content}).encode()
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


class FakeCollection:
    """One source chunk and one wiki page written by an older version."""
    DOCS = {
        "800-171_3.1.1": ("Limit system access to authorized users.",
                          {"source": "800-171", "control_id": "3.1.1", "control_title": "Account Management",
                           "source_url": "https://example.org/sp800-171.json"}),
        "wiki:account-management": (WIKI, {"source": "wiki", "layer": "wiki-generated",
                                           "control_id": "3.1.1", "control_title": "Account Management"}),
    }

    def get(self, ids=None, where=None):
        hits = [i for i, (_, m) in self.DOCS.items()
                if (ids and i in ids) or (where and all(m.get(k) == v for k, v in where.items()))]
        return {"ids": hits, "documents": [self.DOCS[i][0] for i in hits],
                "metadatas": [self.DOCS[i][1] for i in hits]}

    def query(self, query_texts, n_results):
        ids = list(self.DOCS)[:n_results]
        return {"ids": [ids], "documents": [[self.DOCS[i][0] for i in ids]],
                "metadatas": [[self.DOCS[i][1] for i in ids]], "distances": [[0.1] * len(ids)]}


def _assert_clean(system, user, question=QUESTION):
    assert system == DEFAULT_PROMPT
    prompt = system + "\n" + user
    for word in FORBIDDEN:
        assert word not in prompt, f"{word!r} reached the prompt:\n{prompt}"
    assert user.startswith("## Sources\n\n[Source 1] ") and user.endswith(f"\n\n## Question\n\n{question}")


def test_g3_core_prompt_has_no_lesson_refinement_or_wiki(configure, monkeypatch):
    import gateway.rag  # noqa: F401  (loaded first, so configure() reaches its config)
    server, amp_calls = _start_fake_amp()
    try:
        cfg = configure("default", provider="anthropic")
        cfg["amp"] = {"nellie_url": f"http://127.0.0.1:{server.server_address[1]}"}
        sys.modules.pop("gateway.main", None)
        main = importlib.import_module("gateway.main")
        import gateway.rag as rag
        from gateway import llm

        monkeypatch.setattr(main, "EXPERT_KEY", "")
        monkeypatch.setattr(rag, "_get_collection", lambda name=None: FakeCollection())
        monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
        fake = FakeAnthropic()
        monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)

        saved = asyncio.run(main.api_refine(main.RefinementRequest(question=QUESTION, refinement=REFINEMENT), REQ))
        assert saved == {"status": "recorded", "lesson_id": "lesson-1"}  # recorded for review...
        out = asyncio.run(main.api_chat(main.ChatRequest(message=QUESTION), REQ))
        compat = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content=QUESTION)])
        asyncio.run(main.openai_compat(compat, REQ))
    finally:
        server.shutdown()
        server.server_close()
        sys.modules.pop("gateway.main", None)

    assert out["response"] == "fake answer" and "amp_lessons_used" not in out
    assert len(fake.calls) == 2
    for call in fake.calls:  # ...and never read back into a prompt
        _assert_clean(call["system"], call["messages"][0]["content"])
    assert [c["name"] for c in amp_calls] == ["add_lesson"]
    assert REFINEMENT in amp_calls[0]["arguments"]["content"]


def test_g3_core_refinement_stores_no_model_answer(configure, monkeypatch):
    configure("default")
    from gateway import amp
    sent = {}
    monkeypatch.setattr(amp, "_invoke", lambda tool, args: sent.update(args) or {"id": "x"})
    amp.learn("Q?", "R")
    assert sent["content"] == "Q: Q?\n\nRefinement (user-submitted, for review): R"


JMO = ROOT / "examples" / "jmo"


@contextmanager
def jmo_gateway():
    """Import the jmo example's own `gateway` package in place of core's, then restore."""
    def ours():
        return {k: v for k, v in sys.modules.items() if k == "gateway" or k.startswith("gateway.")}
    saved = ours()
    for k in saved:
        del sys.modules[k]
    sys.path.insert(0, str(JMO))
    try:
        yield importlib.import_module("gateway.main")
    finally:
        for k in ours():
            del sys.modules[k]
        sys.modules.update(saved)
        sys.path.remove(str(JMO))


def test_g3_jmo_prompt_has_no_lesson_or_refinement(monkeypatch):
    fake = FakeAnthropic()
    monkeypatch.setitem(sys.modules, "anthropic",
                        types.SimpleNamespace(AsyncAnthropic=lambda api_key: fake))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    amp_calls = []

    def fake_invoke(tool, args):
        amp_calls.append(tool)
        return [{"content": LESSON}] if tool == "search_lessons" else {"id": "lesson-1"}

    chunk = {"id": "c1", "text": "The minimum decision credit score is 500.", "source": "FHA Handbook 4000.1",
             "agency": "FHA", "section": "II.A.1", "start_page": 10, "end_page": 11,
             "source_url": "https://example.org/4000.1.pdf#page=10", "distance": 0.1}
    question = "What is the minimum credit score?"
    with jmo_gateway() as main:
        import gateway.amp as jmo_amp
        monkeypatch.setattr(jmo_amp, "_invoke", fake_invoke)
        monkeypatch.setattr(main, "retrieve", lambda q: [dict(chunk)])
        monkeypatch.setattr(main, "EXPERT_KEY", "")
        saved = asyncio.run(main.api_refine(main.RefinementRequest(question=question, refinement=REFINEMENT), REQ))
        asyncio.run(main.api_chat(main.ChatRequest(message=question), REQ))
        compat = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content=question)])
        asyncio.run(main.openai_compat(compat, REQ))

    assert saved["status"] == "recorded"
    assert amp_calls == ["add_lesson"]
    assert len(fake.calls) == 2
    for call in fake.calls:
        _assert_clean(call["system"], call["messages"][0]["content"], question)
        assert "https://example.org/4000.1.pdf#page=10" in call["messages"][0]["content"]
