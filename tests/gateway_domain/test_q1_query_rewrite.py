"""Q1: search-query rewrite. With rag.query_rewrite 1, before searching, the gateway asks the model once (the fixed
text core/config/rewrite.txt, through llm.complete) for up to 3 search queries and searches the question AND those
queries, ranking every candidate by its best score. Off (0, or the key absent, as in every committed vertical) nothing
differs: no extra model call, retrieve called exactly as before. The rewrites only find passages: never shown, never
logged, never in the answering prompt; exact-ID lookup reads the user's question only; a failed rewrite call falls
back to the question alone (counted), but a local-only refusal is not swallowed."""

import asyncio
import importlib
import json
import logging
import random
import sys
import uuid

import pytest
import yaml

from conftest import BASE_LLM, DEFAULT_PROMPT, ROOT, FakeAnthropic, FakeOpenAI, _reset
from test_p2_citation import REQ

QUESTION = "Why does my account stop letting me in after a few wrong tries?"
R1, R2, R3 = "account lockout threshold", "failed sign-in limit", "session timeout after inactivity"
REWRITE_REPLY = f"{R1}\n{R2}\n{R3}\n"
ANSWER = "Accounts lock after five failed sign-ins [1]."
REWRITE_TEXT = (ROOT / "core" / "config" / "rewrite.txt").read_text(encoding="utf-8").strip()

# The fake store's passages: id -> (text, control_id). Which query texts return which ids is per test (`hits`).
PASSAGES = {
    "p-plain": ("Users sign in with a password.", ""),
    "p-lockout": ("The lockout threshold is five failed sign-ins; the account unlocks after fifteen minutes.", ""),
    "p-timeout": ("Sessions time out after fifteen idle minutes.", ""),
    "p-3.1.2": ("Limit system access to the types of transactions and functions that authorized users are permitted "
                "to execute.", "3.1.2"),
}


class FakeStore:
    """query() answers by query text: `hits` maps a query text to the ids it returns (first = nearest). get() by
    control_id serves exact-ID lookup. `log` records every call: ("query", text) or ("get", where/ids)."""

    def __init__(self, hits, log=None):
        self.hits = hits
        self.log = log if log is not None else []

    def _row(self, cid):
        text, control = PASSAGES[cid]
        return text, {"source": "policy", "control_id": control, "source_url": f"https://example.org/{cid}"}

    def get(self, ids=None, where=None):
        self.log.append(("get", ids if ids is not None else where))
        if where is not None:
            ((field, ref),) = where.items()
            found = [cid for cid, (_, control) in PASSAGES.items() if field == "control_id" and control == ref]
            rows = [self._row(cid) for cid in found]
            return {"ids": found, "documents": [t for t, _ in rows], "metadatas": [m for _, m in rows]}
        return {"ids": [], "documents": [], "metadatas": []}

    def query(self, query_texts, n_results):
        (text,) = query_texts
        self.log.append(("query", text))
        ids = list(self.hits.get(text, []))[:n_results]
        rows = [self._row(cid) for cid in ids]
        return {"ids": [ids], "documents": [[t for t, _ in rows]], "metadatas": [[m for _, m in rows]],
                "distances": [[0.2 + n / 10 for n in range(len(ids))]]}

    def queries(self):
        return [text for kind, text in self.log if kind == "query"]


def _rerank_as_is(q, chunks, k, extra_queries=()):
    return chunks[:k]


def _main(configure, monkeypatch, replies, hits, query_rewrite=1, provider="anthropic", **llm_cfg):
    """gateway.main fresh on the default domain with a scripted model and a FakeStore; query_rewrite None = key absent."""
    import gateway.rag as rag
    from gateway import llm
    extra = {"base_url": "http://127.0.0.1:9/v1"} if provider == "openai_compat" else {}
    cfg = configure("default", provider=provider, **extra, **llm_cfg)
    if query_rewrite is not None:
        cfg["rag"]["query_rewrite"] = query_rewrite
    sys.modules.pop("gateway.main", None)
    main = importlib.import_module("gateway.main")
    store = FakeStore(hits)
    fake = (FakeOpenAI if provider != "anthropic" else FakeAnthropic)(replies=replies)
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: store)
    monkeypatch.setattr(rag, "_rerank", _rerank_as_is)
    monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)
    main._fake, main._store = fake, store
    return main


def _chat(main, question=QUESTION):
    return asyncio.run(main.api_chat(main.ChatRequest(message=question), REQ))


def _compat(main, question=QUESTION):
    req = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content=question)])
    return asyncio.run(main.openai_compat(req, REQ))


def _user(call):
    """(system, user content) of a recorded FakeAnthropic call."""
    (msg,) = call["messages"]
    assert msg["role"] == "user"
    return call["system"], msg["content"]


@pytest.fixture
def cleanup():
    yield
    sys.modules.pop("gateway.main", None)
    _reset(None)


# --- 1: off means unchanged ---

@pytest.mark.parametrize("value", [None, 0])
def test_q1_off_means_no_extra_model_call_and_retrieve_as_before(configure, monkeypatch, cleanup, value):
    main = _main(configure, monkeypatch, [ANSWER, ANSWER], {QUESTION: ["p-plain"], R1: ["p-lockout"]}, value)
    out = _chat(main)
    assert out["response"] == ANSWER and out["rewrites"] == 0
    assert main._store.queries() == [QUESTION]
    assert len(main._fake.calls) == 1 and _user(main._fake.calls[0])[0] == DEFAULT_PROMPT  # the answer only
    _compat(main)
    assert main._store.queries() == [QUESTION, QUESTION] and len(main._fake.calls) == 2
    # retrieve is called exactly as before: a one-argument stand-in (as G4 uses) still fits
    seen = []
    monkeypatch.setattr(main, "retrieve", lambda q: seen.append(q) or [])
    _chat(main)
    assert seen == [QUESTION]


def test_q1_rerank_without_extra_queries_is_the_question_score(configure, monkeypatch):
    """The real _rerank, one query: each chunk's score is the cross-encoder's score for (question, text)."""
    configure("default")
    import gateway.rag as rag
    table = {("q", "a"): 0.3, ("q", "b"): 0.9}
    monkeypatch.setattr(rag, "_get_reranker", lambda: type("CE", (), {"predict": lambda self, pairs: [table[p] for p in pairs]})())
    out = rag._rerank("q", [{"id": "a", "text": "a"}, {"id": "b", "text": "b"}], 2)
    assert [(c["id"], c["score"]) for c in out] == [("b", 0.9), ("a", 0.3)]


# --- 2 and 3: on, both endpoints search the question (first) and the rewrites ---

def test_q1_on_both_endpoints_search_the_question_then_the_rewrites(configure, monkeypatch, cleanup):
    hits = {QUESTION: ["p-plain"], R1: ["p-lockout"], R3: ["p-timeout"]}
    main = _main(configure, monkeypatch, [REWRITE_REPLY, ANSWER, REWRITE_REPLY, ANSWER], hits)
    out = _chat(main)
    assert out["response"] == ANSWER and out["rewrites"] == 3
    assert main._store.queries() == [QUESTION, R1, R2, R3]  # the question first, then each rewrite, in order
    assert sorted(s["source_url"].rsplit("/", 1)[1] for s in out["sources"]) == ["p-lockout", "p-plain", "p-timeout"]
    # the rewrite call: the one fixed text as system, the question as the user turn, max_tokens 120
    system, user = _user(main._fake.calls[0])
    assert system == REWRITE_TEXT and user == QUESTION and main._fake.calls[0]["max_tokens"] == 120
    assert len(main._fake.calls) == 2

    out2 = _compat(main)
    assert out2["choices"][0]["message"]["content"] == ANSWER
    assert main._store.queries()[4:] == [QUESTION, R1, R2, R3]
    _, prompt = _user(main._fake.calls[3])
    assert PASSAGES["p-lockout"][0] in prompt and PASSAGES["p-timeout"][0] in prompt  # found only through a rewrite
    assert len(main._fake.calls) == 4


def test_q1_rewrite_text_is_the_fixed_file(configure):
    from gateway import rewrite
    assert rewrite.rewrite_instruction() == REWRITE_TEXT
    assert REWRITE_TEXT == ("Rewrite the user's question as search queries for a reference library. The user may "
                            "describe something in everyday words; the library uses technical terms. Write up to 3 "
                            "queries, one per line, each naming a likely technical term or topic for what is described. "
                            "Write only the queries: no numbering, no explanation, no answer.")


@pytest.mark.parametrize("reply", ["", "\n\n   \n", "---\n***\n\x00\x07\n", QUESTION.upper(), f"  {QUESTION}  \n"])
def test_q1_an_empty_or_junk_rewrite_reply_gives_todays_result(configure, monkeypatch, cleanup, reply):
    main = _main(configure, monkeypatch, [reply, ANSWER], {QUESTION: ["p-plain"]})
    out = _chat(main)
    assert out["response"] == ANSWER and out["rewrites"] == 0
    assert main._store.queries() == [QUESTION] and len(main._fake.calls) == 2
    # with nothing to add, retrieve is called exactly as before (a one-argument stand-in still fits)
    main2 = _main(configure, monkeypatch, [reply, ANSWER], {})
    seen = []
    monkeypatch.setattr(main2, "retrieve", lambda q: seen.append(q) or [])
    _chat(main2)
    assert seen == [QUESTION]


# --- 4: the rewrites never enter the answering prompt ---

def test_q1_rewrites_never_enter_the_answering_prompt(configure, monkeypatch, cleanup):
    import gateway.rag as rag
    from gateway.llm import user_message
    hits = {QUESTION: ["p-plain"], R1: ["p-lockout"]}
    main = _main(configure, monkeypatch, [REWRITE_REPLY, ANSWER, REWRITE_REPLY, ANSWER], hits)
    _chat(main)
    _compat(main)
    store = FakeStore(hits)
    expected = [rag._chunk(cid, *store._row(cid), 0.2) for cid in ("p-plain", "p-lockout")]  # found, in distance order
    for call in (main._fake.calls[1], main._fake.calls[3]):
        system, user = _user(call)
        assert system == DEFAULT_PROMPT  # the one instruction, no rewrite text
        assert user == user_message(QUESTION, rag.format_context(expected))  # the passages and the question, exactly
        for r in (R1, R2, R3):
            assert r not in system and r not in user and r not in json.dumps(call)
    # and the rewrite call carries no passage: the question alone
    assert _user(main._fake.calls[0])[1] == QUESTION


# --- 5: exact-ID lookup reads the user's question only ---

def test_q1_exact_id_lookup_reads_the_question_only(configure, monkeypatch, cleanup):
    hits = {QUESTION: ["p-plain"]}
    main = _main(configure, monkeypatch, [f"{R1}\ncontrol 3.1.2\n", ANSWER], hits)
    out = _chat(main)
    assert out["rewrites"] == 2
    assert [e for e in main._store.log if e[0] == "get"] == []  # no lookup from the rewrite's reference
    assert [s["source_url"].rsplit("/", 1)[1] for s in out["sources"]] == ["p-plain"]
    # positive control: the same reference in the user's own question is looked up and leads
    main2 = _main(configure, monkeypatch, [f"{R1}\n", ANSWER], {})
    out2 = _chat(main2, "What does 3.1.2 require?")
    assert [e for e in main2._store.log if e[0] == "get"] == [("get", {"control_id": "3.1.2"})]
    assert [s["source_url"].rsplit("/", 1)[1] for s in out2["sources"]] == ["p-3.1.2"]


# --- 6: the rewrites only add: the question's own passages first and unchanged, then the rewrites' best ---

def _store_and_scores(configure, monkeypatch, hits, scores, **rag_cfg):
    """rag over a FakeStore of made-up passages; scores {(query, id): score}, 0 when not named."""
    configure("default")
    import gateway.rag as rag
    names = {cid for ids in hits.values() for cid in ids}
    for cid in names:
        monkeypatch.setitem(PASSAGES, cid, (f"text {cid}", ""))
    monkeypatch.setitem(PASSAGES, "exact", ("text exact", "AC-2"))
    ce = type("CE", (), {"predict": lambda self, pairs: [scores.get((q, t.removeprefix("text ")), 0.0) for q, t in pairs]})
    monkeypatch.setattr(rag, "_load_config", lambda: {"rag": {"collection": "kb", "top_k": 3, **rag_cfg}})
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: FakeStore(hits))
    monkeypatch.setattr(rag, "_get_reranker", lambda: ce())
    return rag


def test_q1_the_rewrites_never_push_out_the_questions_own_passages(configure, monkeypatch):
    """The fault of the shared ranking: every rewrite passage scores higher than every passage of the question."""
    hits = {"q": ["q1", "q2", "q3", "q4"], "r": ["r1", "r2"], "q AC-2": ["q1", "q2", "q3"]}
    scores = {("q", "q1"): -5, ("q", "q2"): -4, ("q", "q3"): -6, ("q", "q4"): -7, ("r", "r1"): 8, ("r", "r2"): 9}
    rag = _store_and_scores(configure, monkeypatch, hits, scores)
    alone = [c["id"] for c in rag.retrieve("q")]
    assert alone == ["q2", "q1", "q3"]
    out = rag.retrieve("q", extra_queries=["r"])
    assert [(c["id"], c.get("added", False)) for c in out] == [(i, False) for i in alone] + [("r2", True), ("r1", True)]
    # an exact-ID hit still leads, and still only for the user's own words
    out = rag.retrieve("q AC-2", extra_queries=["r"])
    assert out[0]["id"] == "exact" and out[0]["exact"] is True and [c["id"] for c in out[-2:]] == ["r2", "r1"]


def test_q1_added_passages_are_new_ranked_by_the_best_rewrite_score_and_capped(configure, monkeypatch):
    # q1 is found by the question and a rewrite: it stays in its own place, once. q4 missed the question's top 3 and a
    # rewrite finds it: it may be added. r1 is weak for r and strong for s: its best score counts.
    hits = {"q": ["q1", "q2", "q3", "q4"], "r": ["q1", "r1", "r2"], "s": ["r1", "q4"]}
    scores = {("q", "q1"): 4, ("q", "q2"): 3, ("q", "q3"): 2, ("q", "q4"): 1, ("r", "q1"): 9, ("r", "r1"): 1,
              ("r", "r2"): 5, ("s", "r1"): 7, ("s", "q4"): 6}
    for add, want in ((1, ["r1"]), (2, ["r1", "q4"]), (12, ["r1", "q4", "r2"])):
        rag = _store_and_scores(configure, monkeypatch, hits, scores, query_rewrite_add=add)
        assert [c["id"] for c in rag.retrieve("q", extra_queries=["r", "s"])] == ["q1", "q2", "q3"] + want
    # unset: 6
    many = {"q": ["q1"], "r": [f"r{n}" for n in range(9)]}
    rag = _store_and_scores(configure, monkeypatch, many, {})
    assert len(rag.retrieve("q", extra_queries=["r"])) == 1 + 6


def test_q1_own_passages_first_holds_over_generated_scores(configure, monkeypatch):
    """For any hits and any scores: with rewrites, the first top_k is the question's own list, ids and order."""
    rng = random.Random(20261224)
    for _ in range(200):
        pool = [f"p{n}" for n in range(rng.randrange(1, 15))]
        hits = {q: rng.sample(pool, rng.randrange(0, len(pool) + 1)) for q in ("q", "r", "s", "t")}
        scores = {(q, cid): rng.uniform(-10, 10) for q in hits for cid in pool}
        rag = _store_and_scores(configure, monkeypatch, hits, scores)
        extra = rng.sample(["r", "s", "t"], rng.randrange(1, 4))
        alone, both = ([c["id"] for c in rag.retrieve("q", extra_queries=e)] for e in ((), extra))
        assert both[:len(alone)] == alone and len(set(both)) == len(both) and len(both) <= len(alone) + 6


# --- 7: output limits (property) ---

def test_q1_parse_limits_hold_over_generated_replies():
    from gateway import rewrite
    rng = random.Random(20261223)
    control = "".join(chr(i) for i in range(32)) + "\x7f"
    words = ["lockout", "session", "timeout", "threshold", "policy", "access", "MFA", "ÄÖÜ", "日本語", QUESTION, "3.1.2"]

    def line():
        kind = rng.randrange(9)
        if kind == 0:
            return ""
        if kind == 1:
            return " " * rng.randrange(1, 6)
        if kind == 2:
            return rng.choice(words) * rng.randrange(20, 60)  # long: 100 to 2400+ characters
        if kind == 3:
            return "".join(rng.choice(control) for _ in range(rng.randrange(1, 8)))
        if kind == 4:
            return "".join(rng.choice(control + "ab ") for _ in range(rng.randrange(1, 30)))
        if kind == 5:
            q = QUESTION
            return rng.choice([q, q.upper(), q.lower(), f"  {q}\t", q.swapcase()])
        if kind == 6:
            return rng.choice(["---", "***", "1.", "???", "\u200b", "“”"])
        return " ".join(rng.choice(words) for _ in range(rng.randrange(1, 5)))

    n = 0
    for _ in range(600):
        lines = [line() for _ in range(rng.choice([0, 1, 2, 3, 5, 10, 50]))]
        if lines and rng.random() < 0.5:
            lines += [rng.choice(lines) for _ in range(rng.randrange(1, 4))]  # repeats
        reply = rng.choice(["\n", "\r\n"]).join(lines)
        out = rewrite.parse(reply, QUESTION)
        n += 1
        assert len(out) <= 3
        assert len({q.casefold() for q in out}) == len(out)
        for q in out:
            assert 1 <= len(q) <= 200 and q == q.strip() and any(ch.isalnum() for ch in q)
            assert q.casefold() != QUESTION.casefold()
            assert not any(ord(ch) < 32 or ord(ch) == 127 for ch in q)
    assert n >= 500
    # the plain case, for shape
    assert rewrite.parse(" one \n\ntwo\nONE\nthree\nfour\n", "zero") == ["one", "two", "three"]
    assert rewrite.parse("x" * 250, "q") == ["x" * 200]


# --- 8: failure ---

@pytest.mark.parametrize("error", [RuntimeError("model down"), TimeoutError("timed out"), asyncio.TimeoutError()])
def test_q1_a_failed_rewrite_falls_back_to_the_question_alone(configure, monkeypatch, cleanup, caplog, error):
    main = _main(configure, monkeypatch, [ANSWER], {QUESTION: ["p-plain"], R1: ["p-lockout"]})
    real_create = main._fake.messages.create
    state = {"first": True}

    async def fail_first(**kwargs):
        if state.pop("first", False):
            raise error
        return await real_create(**kwargs)

    monkeypatch.setattr(main._fake.messages, "create", fail_first)
    caplog.set_level(logging.DEBUG)
    out = _chat(main)
    assert out["response"] == ANSWER and out["rewrites"] == 0
    assert main._store.queries() == [QUESTION]
    cite = [r.getMessage() for r in caplog.records if r.getMessage().startswith("CITE ")]
    assert cite == ["CITE path=/api/chat sources=1 dropped=0 retried=0 dropped_first=0 rewrites=0 rewrite_failed=1"]
    assert "model down" not in "\n".join(r.getMessage() for r in caplog.records)  # the type only, never a message


def test_q1_a_local_only_refusal_is_not_swallowed(monkeypatch, tmp_path, cleanup):
    """The rewrite call runs through llm.complete, so a local-only vertical whose model is no longer on this machine
    is refused there, and the refusal stops the ask: no fallback search, no answer call."""
    from gateway.privacy import PrivacyError
    from test_m5_med_private import med_cfg, med_main
    import gateway.rag as rag
    cfg = med_cfg()
    cfg["rag"]["query_rewrite"] = 1
    main = med_main(monkeypatch, tmp_path, cfg)
    store = FakeStore({QUESTION: ["p-plain"]})
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: store)
    cfg["llm"]["base_url"] = "http://100.64.0.1:8080/v1"  # after startup: the model is no longer local
    with pytest.raises(PrivacyError, match="llm.base_url must be http"):
        asyncio.run(main.find_passages(QUESTION))
    assert store.log == [] and main._fake.calls == []
    req = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content=QUESTION)])
    with pytest.raises(PrivacyError):
        asyncio.run(main.openai_compat(req, REQ))
    assert store.log == [] and main._fake.calls == []


# --- 9: config is data ---

@pytest.mark.parametrize("value", [True, 2, -1, "1", False, 1.0, None, [1]])
def test_q1_query_rewrite_values_other_than_0_and_1_are_refused_by_name(value):
    import gateway.rag as rag
    with pytest.raises(ValueError, match="rag.query_rewrite must be 0 or 1") as err:
        rag.query_rewrite({"rag": {"collection": "kb", "query_rewrite": value}})
    assert repr(value) in str(err.value)
    assert rag.query_rewrite({"rag": {"collection": "kb", "query_rewrite": 1}}) == 1
    assert rag.query_rewrite({"rag": {"collection": "kb", "query_rewrite": 0}}) == 0
    assert rag.query_rewrite({"rag": {"collection": "kb"}}) == 0


@pytest.mark.parametrize("value", [True, 2, -1, "1"])
def test_q1_bad_query_rewrite_stops_the_gateway_at_startup(configure, cleanup, value):
    cfg = configure("default", provider="anthropic")
    cfg["rag"]["query_rewrite"] = value
    sys.modules.pop("gateway.main", None)
    with pytest.raises(ValueError, match="rag.query_rewrite must be 0 or 1"):
        importlib.import_module("gateway.main")


def test_q1_no_committed_vertical_turns_the_rewrite_on():
    files = sorted((ROOT / "verticals").glob("*/gateway.yaml"))
    assert len(files) >= 3
    for gw in files:
        assert yaml.safe_load(gw.read_text())["rag"].get("query_rewrite", 0) == 0, gw
    core_template = yaml.safe_load((ROOT / "core" / "config" / "gateway.yaml.template").read_text())
    assert core_template["rag"].get("query_rewrite", 0) == 0


# --- 10: counts only ---

@pytest.mark.parametrize("log_text", [True, False])
def test_q1_logs_and_response_carry_counts_never_a_rewrite(configure, monkeypatch, cleanup, caplog, log_text):
    marker = f"MARK{uuid.uuid4().hex}"
    reply = f"lockout {marker}\nsession timeout {marker}\n"
    hits = {QUESTION: ["p-plain"], f"lockout {marker}": ["p-lockout"]}
    main = _main(configure, monkeypatch, [reply, ANSWER, reply, ANSWER], hits)
    main.LOG_REQUEST_TEXT = log_text
    caplog.set_level(logging.DEBUG)
    out = _chat(main)
    assert out["rewrites"] == 2 and marker not in json.dumps(out)
    out2 = _compat(main)
    assert marker not in json.dumps(out2) and "rewrites" not in out2
    cite = [r.getMessage() for r in caplog.records if r.getMessage().startswith("CITE ")]
    assert cite == ["CITE path=/api/chat sources=2 dropped=0 retried=0 dropped_first=0 rewrites=2 rewrite_failed=0",
                    "CITE path=/v1/chat/completions sources=2 dropped=0 retried=0 dropped_first=0 rewrites=2 "
                    "rewrite_failed=0"]
    logged = [r.getMessage() for r in caplog.records]
    logged += [p.read_text(errors="replace") for p in main.LOG_DIR.rglob("*") if p.is_file()]
    assert not any(marker in line for line in logged)


@pytest.mark.parametrize("value", [0, 13, -1, True, 1.5, "6", None])
def test_q1_a_bad_query_rewrite_add_stops_the_start_by_name(configure, cleanup, value):
    cfg = configure("default", provider="anthropic")
    cfg["rag"]["query_rewrite_add"] = value
    sys.modules.pop("gateway.main", None)
    with pytest.raises(ValueError, match="rag.query_rewrite_add must be 1 to 12"):
        importlib.import_module("gateway.main")
