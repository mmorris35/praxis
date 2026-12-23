"""P5a: the gateway's answer endpoints (/api/chat, /v1/chat/completions) can require a bearer key from a 0600
file (server.api_key_file), the Hearth seam (design v1b B1); a Hearth-only vertical must set one; the vertical's
on_praxis_outage is served to callers (Bilby, P5 plan v2 key 0e64be9e)."""

import asyncio
import importlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from conftest import ROOT

REPLY = "Access is limited [1]. Also, call the vendor."


def req(auth=None):
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"authorization": auth} if auth else {})


def keyfile(tmp_path, text="the-key\n", mode=0o600, name="key"):
    p = tmp_path / name
    p.write_text(text)
    p.chmod(mode)
    return p


def keyed_main(configure, monkeypatch, server=None, outage=None):
    """gateway.main with this config's server section (and on_praxis_outage), imported fresh."""
    import gateway.rag  # noqa: F401
    cfg = configure("default", provider="anthropic")
    if server is not None:
        cfg["server"] = server
    if outage is not None:
        cfg["on_praxis_outage"] = outage
    sys.modules.pop("gateway.main", None)
    try:
        return _main_with(cfg, configure, monkeypatch)
    except Exception:
        sys.modules.pop("gateway.main", None)
        raise


def _main_with(cfg, configure, monkeypatch):
    import gateway.rag as rag
    from gateway import llm
    from test_p2_citation import OnePassage
    from conftest import FakeAnthropic
    fake = FakeAnthropic(text=REPLY)
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: OnePassage())
    monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
    monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)
    main = importlib.import_module("gateway.main")
    main._fake = fake
    return main


def both(main, auth):
    chat = asyncio.run(main.api_chat(main.ChatRequest(message="What does 3.1.1 require?"), req(auth)))
    comp = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content="What does 3.1.1 require?")])
    compat = asyncio.run(main.openai_compat(comp, req(auth)))
    return chat, compat


def status(resp):
    return getattr(resp, "status_code", 200)


def http_both(main, auth):
    """Both answering endpoints through the app (middleware, router, dependency), as a caller sees them."""
    from fastapi.testclient import TestClient
    headers = {"authorization": auth} if auth else {}
    with TestClient(main.app) as c:
        chat = c.post("/api/chat", json={"message": "What does 3.1.1 require?"}, headers=headers)
        compat = c.post("/v1/chat/completions", headers=headers,
                        json={"messages": [{"role": "user", "content": "What does 3.1.1 require?"}]})
    return chat, compat


def test_p5a_key_set_both_endpoints_refuse_before_anything_runs(configure, monkeypatch, tmp_path):
    main = keyed_main(configure, monkeypatch, {"api_key_file": str(keyfile(tmp_path))})
    try:
        for auth in (None, "Bearer wrong", "the-key", "Basic the-key"):
            chat, compat = http_both(main, auth)
            assert (chat.status_code, compat.status_code) == (401, 401), auth
        assert main._fake.calls == []  # the model was never called on a 401
        chat, compat = http_both(main, "Bearer the-key")
        # the same citation check on both endpoints (the uncited sentence is dropped)
        assert chat.json()["response"] == "Access is limited [1]." and chat.json()["uncited_dropped"] == 1
        assert compat.json()["choices"][0]["message"]["content"] == "Access is limited [1]."
        assert len(main._fake.calls) == 2
    finally:
        sys.modules.pop("gateway.main", None)


def test_p5a_key_unset_is_today(configure, monkeypatch):
    main = keyed_main(configure, monkeypatch)
    try:
        chat, compat = both(main, None)
        assert chat["response"] == "Access is limited [1]." and status(compat) == 200
    finally:
        sys.modules.pop("gateway.main", None)


@pytest.mark.parametrize("case, err", [
    ("open", "readable by group or others"), ("empty", "is empty"), ("missing", "does not exist"),
    ("relative", "must be an absolute path"), ("link", "without following a link"), ("dir", "not a regular file"),
])
def test_p5a_bad_key_file_stops_the_gateway(configure, monkeypatch, tmp_path, case, err):
    good = keyfile(tmp_path)
    path = {"open": lambda: keyfile(tmp_path, mode=0o644, name="open"),
            "empty": lambda: keyfile(tmp_path, text=" \n", name="empty"),
            "missing": lambda: tmp_path / "nope",
            "relative": lambda: Path("data/key"),
            "link": lambda: (tmp_path / "link").symlink_to(good) or tmp_path / "link",
            "dir": lambda: tmp_path}[case]()
    from gateway.access import AccessError
    with pytest.raises(AccessError, match=err):
        keyed_main(configure, monkeypatch, {"api_key_file": str(path)})


def test_p5a_hearth_only_vertical_never_runs_open(configure, monkeypatch, tmp_path):
    from gateway.access import AccessError
    with pytest.raises(AccessError, match="Hearth-only vertical never runs open"):
        keyed_main(configure, monkeypatch, {"front_end": "hearth"})
    main = keyed_main(configure, monkeypatch, {"front_end": "hearth", "api_key_file": str(keyfile(tmp_path))})
    sys.modules.pop("gateway.main", None)
    assert main.CHAT_KEY == "the-key"


def test_p5a_every_hearth_only_vertical_commits_a_key_file(tmp_path):
    """The planner (P4) will declare server.front_end: hearth; this binds it when it lands (med is local_only, M5). Positive
    control: a fixture vertical without the key is caught."""
    def offenders(root):
        out = []
        for gw in sorted(root.glob("verticals/*/gateway.yaml")):
            server = (yaml.safe_load(gw.read_text()) or {}).get("server") or {}
            if server.get("front_end") == "hearth" and not server.get("api_key_file"):
                out.append(gw.parent.name)
        return out
    assert offenders(ROOT) == []
    (tmp_path / "verticals" / "x").mkdir(parents=True)
    (tmp_path / "verticals" / "x" / "gateway.yaml").write_text("server: {front_end: hearth}\n")
    assert offenders(tmp_path) == ["x"]


def test_p5a_outage_policy_is_served_and_checked(configure, monkeypatch):
    main = keyed_main(configure, monkeypatch, outage="refuse")
    try:
        chat, _ = both(main, None)
        assert chat["on_praxis_outage"] == "refuse"
        monkeypatch.setattr(main, "search_config", lambda: [])
        assert asyncio.run(main.health())["on_praxis_outage"] == "refuse"
    finally:
        sys.modules.pop("gateway.main", None)
    from gateway.access import AccessError
    with pytest.raises(AccessError, match="on_praxis_outage must be one of"):
        keyed_main(configure, monkeypatch, outage="maybe")


class ThreeChunks:
    """Chunks 1 and 2 share a section; chunk 3 is another document. Deduplication must not renumber chunk 3."""

    def get(self, ids=None, where=None):
        return {"ids": [], "documents": [], "metadatas": []}

    def query(self, query_texts, n_results):
        a = {"source": "800-171 Rev 2", "control_id": "3.1.1", "source_url": "https://example.org/r2.pdf#page=10"}
        b = {"source": "800-53", "control_id": "AC-2", "source_url": "https://example.org/53.json"}
        return {"ids": [["c1", "c2", "c3"]], "documents": [["Part one.", "Part two.", "Account management."]],
                "metadatas": [[a, a, b]], "distances": [[0.1, 0.2, 0.3]]}


def test_p5a_sources_carry_the_chunk_numbers_the_answer_cites(configure, monkeypatch):
    """Bilby W2: the answer cites [Source n] by chunk; the source list is deduplicated, so each entry carries
    its chunk numbers (refs) and nobody renumbers it 1..m."""
    from gateway.rag import extract_sources, format_context
    chunks = [{"source": "s", "section": "1", "source_url": "u1", "text": "x"},
              {"source": "s", "section": "1", "source_url": "u1", "text": "y"},
              {"source": "t", "section": "2", "source_url": "u2", "text": "z"}]
    assert [s["refs"] for s in extract_sources(chunks)] == [[1, 2], [3]]
    assert "[Source 3] t" in format_context(chunks)  # the number the refs name is the one the model saw
    main = keyed_main(configure, monkeypatch)
    import gateway.rag as rag
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: ThreeChunks())
    from gateway import llm
    from conftest import FakeAnthropic
    monkeypatch.setattr(llm, "_make_client", lambda p, c: FakeAnthropic(text="Accounts are managed [3]. Access is limited [1]."))
    try:
        out = asyncio.run(main.api_chat(main.ChatRequest(message="What does 3.1.1 require?"), req()))
    finally:
        sys.modules.pop("gateway.main", None)
    by_doc = {s["source"]: s["refs"] for s in out["sources"]}
    assert by_doc == {"800-171 Rev 2": [1, 2], "800-53": [3]}
    assert "[3]" in out["response"]  # [3] is 800-53, whose refs say 3, not position 2 in the deduplicated list


def test_search_config_is_checked_and_logged_at_startup(configure, monkeypatch, caplog):
    """Bilby (ef key N1): the check runs and logs at boot, not at the first /api/health poll."""
    import logging
    from fastapi.testclient import TestClient
    main = keyed_main(configure, monkeypatch)
    import gateway.rag as rag
    monkeypatch.setattr(rag, "search_config_mismatches", lambda: ["kb: ef_search 100, gateway.yaml says 500"])
    try:
        with caplog.at_level(logging.WARNING, logger="praxis.security"), TestClient(main.app):
            pass  # startup and shutdown only; no request is made
        assert main._search_config == ["kb: ef_search 100, gateway.yaml says 500"]
        assert any("SEARCH_CONFIG_MISMATCH kb" in r.getMessage() for r in caplog.records)
    finally:
        sys.modules.pop("gateway.main", None)


def test_every_route_that_answers_is_behind_the_key_dependency(configure, monkeypatch, tmp_path):
    """Bilby (hardening key 46f7f9b0): the key check is a dependency of answer_router, so no handler on it can
    skip it, whatever it calls. Behavioural: every route on the router answers 401 without the key and retrieval
    never runs. Structural: retrieval and the model are reached only from handlers on that router (a route added
    elsewhere fails), with a positive control."""
    import inspect
    import re
    from fastapi.testclient import TestClient
    main = keyed_main(configure, monkeypatch, {"api_key_file": str(keyfile(tmp_path))})
    import gateway.rag as rag
    reached = []
    monkeypatch.setattr(rag, "retrieve", lambda *a, **k: reached.append(1) or [])
    monkeypatch.setattr(main, "retrieve", lambda *a, **k: reached.append(1) or [])
    try:
        on_router = {r.path for r in main.answer_router.routes}
        assert on_router == {"/api/chat", "/v1/chat/completions"}
        with TestClient(main.app) as c:
            for path in sorted(on_router):
                for auth in ({}, {"authorization": "Bearer wrong"}):
                    assert c.post(path, json={}, headers=auth).status_code == 401, (path, auth)
        assert reached == [] and main._fake.calls == []

        def offenders(handlers):
            return [path for path, src, routed in handlers
                    if re.search(r"\b(retrieve|answer|build_context|find_passages)\(", src) and not routed]

        handlers = [(r.path, inspect.getsource(r.endpoint), r.path in on_router)
                    for r in main.app.routes if hasattr(r, "endpoint")]
        assert offenders(handlers) == []
        assert offenders([("/new", "async def h(req):\n    chunks = retrieve(req.q)\n", False)]) == ["/new"]
    finally:
        sys.modules.pop("gateway.main", None)


# find_passages: main.py's one retrieval helper for both answer endpoints (it calls retrieve and build_context); as an
# answering name, any caller of it outside the router fails the check too, so the guarantee holds through it.
ANSWERING = {"retrieve", "answer", "build_context", "find_passages"}
# The other entries that retrieve: find_passages itself (called only from the two routed handlers, checked above
# through ANSWERING), and the MCP server's knowledge_search tool, behind its own bearer-token verifier
# (StaticTokenVerifier, the P5a MCP token). Any other caller anywhere in core/ fails the check below.
OTHER_ENTRIES = {("core/gateway/main.py", "find_passages"), ("core/mcp/server.py", "knowledge_search")}


def answering_call_sites(root):
    """Every call to retrieve/answer/build_context in core/, as (file, enclosing function, routed): routed means
    the enclosing function is decorated @answer_router.<method>. Calls by name or attribute both count."""
    import ast
    out = []
    for py in sorted((root / "core").rglob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        rel = py.relative_to(root).as_posix()

        def walk(node, fn, routed):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = node.name
                routed = any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                             and isinstance(d.func.value, ast.Name) and d.func.value.id == "answer_router"
                             for d in node.decorator_list)
            if isinstance(node, ast.Call):
                f = node.func
                name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
                if name in ANSWERING:
                    out.append((rel, fn, routed))
            for child in ast.iter_child_nodes(node):
                walk(child, fn, routed)
        walk(tree, None, False)
    return out


def test_retrieval_and_the_model_are_called_only_from_the_answer_router(tmp_path):
    """Skippy (XOS continue, 12-15): a source check over all of core/, so a helper or a new module that reaches
    retrieval or the model outside answer_router (and so outside the key check) fails, not only a route handler.
    Positive controls: an @app route and a plain helper that call retrieve are both caught."""
    def offenders(root):
        return sorted({(f, fn) for f, fn, routed in answering_call_sites(root)
                       if not routed and (f, fn) not in OTHER_ENTRIES})
    sites = answering_call_sites(ROOT)
    assert offenders(ROOT) == []
    assert {fn for f, fn, routed in sites if routed} == {"api_chat", "openai_compat"}
    bad = tmp_path / "core" / "gateway"
    bad.mkdir(parents=True)
    (bad / "extra.py").write_text(
        "@app.post('/x')\nasync def leak(q):\n    return retrieve(q)\n\n"
        "def helper(q):\n    return rag.retrieve(q)\n\n"
        "@answer_router.post('/ok')\nasync def fine(q):\n    return await answer(q, '', 0)\n")
    assert offenders(tmp_path) == [("core/gateway/extra.py", "helper"), ("core/gateway/extra.py", "leak")]
