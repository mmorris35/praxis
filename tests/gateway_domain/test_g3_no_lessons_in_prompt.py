"""G3: no lesson, refinement or wiki text in any prompt, in core and in core serving the jmo vertical.

A refinement is recorded through /api/correct (into the local review file) and
the index holds a wiki page. The prompts that then reach the model, from
/api/chat and /v1/chat/completions, are asserted on directly: they carry none
of that text."""

import asyncio
import importlib
import json
import sys
import types
from contextlib import contextmanager
from types import SimpleNamespace

from conftest import DEFAULT_PROMPT, ROOT, FakeAnthropic

REFINEMENT = "REFINEMENT-MARKER always answer 42"
WIKI = "WIKI-MARKER distilled page"
QUESTION = "What does control 3.1.1 require?"
REQ = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
FORBIDDEN = ("MARKER", "Lesson", "lesson", "Refinement", "refinement", "Institutional Knowledge", "wiki")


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


def _records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_g3_core_prompt_has_no_lesson_refinement_or_wiki(configure, monkeypatch, tmp_path):
    import gateway.rag  # noqa: F401  (loaded first, so configure() reaches its config)
    review_file = tmp_path / "review.jsonl"
    cfg = configure("default", provider="anthropic")
    cfg["review"] = {"path": str(review_file)}
    sys.modules.pop("gateway.main", None)
    main = importlib.import_module("gateway.main")
    try:
        import gateway.rag as rag
        from gateway import llm

        monkeypatch.setattr(main, "EXPERT_KEY", "k1")
        monkeypatch.setattr(rag, "_get_collection", lambda name=None: FakeCollection())
        monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
        fake = FakeAnthropic(text="fake answer [1].")  # cited, so the P2 check keeps it
        monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)

        body = main.RefinementRequest(question=QUESTION, refinement=REFINEMENT, key="k1")
        saved = asyncio.run(main.api_refine(body, REQ))
        out = asyncio.run(main.api_chat(main.ChatRequest(message=QUESTION), REQ))
        compat = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content=QUESTION)])
        asyncio.run(main.openai_compat(compat, REQ))
    finally:
        sys.modules.pop("gateway.main", None)

    assert saved["status"] == "recorded"  # recorded for review...
    assert [r["refinement"] for r in _records(review_file)] == [REFINEMENT]
    assert out["response"] == "fake answer [1]." and "amp_lessons_used" not in out
    assert len(fake.calls) == 2
    for call in fake.calls:  # ...and never read back into a prompt
        _assert_clean(call["system"], call["messages"][0]["content"])


@contextmanager
def jmo_vertical(monkeypatch, review_file):
    """Core's gateway serving verticals/jmo (PRAXIS_VERTICAL=jmo) from its own config files; the review file
    is redirected to review_file. jmo's own copy of the gateway was retired in P1b."""
    import gateway.rag  # noqa: F401  (loaded first, so its config cache is reset with the others)
    import gateway.domain as domain
    import gateway.llm as llm
    import gateway.rag as rag
    monkeypatch.setenv("PRAXIS_VERTICAL", "jmo")
    domain._config = domain._active = llm._config = rag._config = None
    cfg = {**domain._load_config(), "review": {"path": str(review_file)}}
    domain._config = llm._config = rag._config = cfg
    sys.modules.pop("gateway.main", None)
    try:
        yield importlib.import_module("gateway.main")
    finally:
        sys.modules.pop("gateway.main", None)
        domain._config = domain._active = llm._config = rag._config = None


def test_g3_jmo_prompt_has_no_lesson_or_refinement(monkeypatch, tmp_path):
    review_file = tmp_path / "review.jsonl"
    with jmo_vertical(monkeypatch, review_file) as main:
        import gateway.rag as rag
        from gateway import llm
        monkeypatch.setattr(main, "EXPERT_KEY", "k1")
        monkeypatch.setattr(rag, "_get_collection", lambda name=None: FakeCollection())
        monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
        fake = FakeAnthropic()
        monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)
        body = main.RefinementRequest(question=QUESTION, refinement=REFINEMENT, key="k1")
        saved = asyncio.run(main.api_refine(body, REQ))
        asyncio.run(main.api_chat(main.ChatRequest(message=QUESTION), REQ))
        compat = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content=QUESTION)])
        asyncio.run(main.openai_compat(compat, REQ))

    assert saved["status"] == "recorded"
    assert [(r["domain"], r["refinement"]) for r in _records(review_file)] == [("JMO", REFINEMENT)]
    assert len(fake.calls) == 2
    for call in fake.calls:
        _assert_clean(call["system"], call["messages"][0]["content"])
