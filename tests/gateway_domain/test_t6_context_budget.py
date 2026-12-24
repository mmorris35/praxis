"""T6: with llm.max_context_tokens the context drops the lowest-scored chunks
first and fits the budget. Without it, the context is every chunk, unchanged."""

from conftest import BASE_LLM

QUESTION = "What does the guideline require?"


def _chunk(i, score):
    return {"id": f"c{i}", "text": f"chunk-{i} " + "x" * 300, "source": f"src{i}",
            "section": f"s{i}", "control_id": "", "control_title": "", "score": score,
            "source_url": f"https://example.org/doc{i}"}


def _chunks():
    # The lowest score is in the middle, so position alone would pick the wrong one.
    return [_chunk(0, 0.9), _chunk(1, 0.1), _chunk(2, 0.5)]


def _budget_for(question, chunks):
    """The smallest budget that holds exactly these chunks."""
    from gateway import domain, llm
    from gateway.rag import format_context
    return (BASE_LLM["max_tokens"] + llm.count_tokens(domain.instruction())
            + llm.count_tokens(llm.user_message(question, format_context(chunks))))


def _total(ctx):
    from gateway import domain, llm
    return (llm.count_tokens(domain.instruction())
            + llm.count_tokens(llm.user_message(QUESTION, ctx)) + BASE_LLM["max_tokens"])


def test_t6_without_budget_context_unchanged(configure):
    configure("default", provider="anthropic")
    from gateway.context import build_context
    from gateway.rag import format_context

    chunks = _chunks()
    ctx, kept = build_context(QUESTION, chunks)
    assert ctx == format_context(chunks)
    assert kept == chunks


def test_t6_budget_drops_lowest_score(configure):
    configure("default", provider="anthropic")
    chunks = _chunks()
    budget = _budget_for(QUESTION, [chunks[0], chunks[2]])
    configure("default", provider="anthropic", max_context_tokens=budget)
    from gateway.context import build_context

    ctx, kept = build_context(QUESTION, chunks)

    assert [c["id"] for c in kept] == ["c0", "c2"]
    assert "chunk-1 " not in ctx
    assert _total(ctx) <= budget


def test_t6_budget_skips_a_big_chunk_and_keeps_filling(configure):
    configure("default", provider="anthropic")
    big = {**_chunk(1, 0.8), "text": "chunk-1 " + "x" * 3000}
    chunks = [_chunk(0, 0.9), big, _chunk(2, 0.5)]
    budget = _budget_for(QUESTION, [chunks[0], chunks[2]])
    configure("default", provider="anthropic", max_context_tokens=budget)
    from gateway.context import build_context

    ctx, kept = build_context(QUESTION, chunks)

    # The second-best chunk does not fit; the third still gets in after it.
    assert [c["id"] for c in kept] == ["c0", "c2"]
    assert "chunk-2 " in ctx and "chunk-1 " not in ctx
    assert _total(ctx) <= budget


def test_t6_budget_truncates_top_chunk_when_nothing_fits(configure):
    configure("default", provider="anthropic")
    chunks = [{**_chunk(0, 0.2), "text": "chunk-0 " + "a" * 4000},
              {**_chunk(1, 0.9), "text": "chunk-1 " + "b" * 5000}]
    budget = _budget_for(QUESTION, [_chunk(9, 0)]) + 20
    configure("default", provider="anthropic", max_context_tokens=budget)
    from gateway.context import TRUNCATED, build_context

    ctx, kept = build_context(QUESTION, chunks)

    assert len(kept) == 1 and kept[0]["id"] == "c1"  # the top-scored chunk
    assert kept[0]["text"].startswith("chunk-1 bbb") and kept[0]["text"].endswith(TRUNCATED)
    assert len(kept[0]["text"]) < len(chunks[1]["text"])
    assert ctx.strip() and _total(ctx) <= budget
    assert chunks[1]["text"].endswith("b")  # the caller's chunk is not modified


def test_t6_budget_never_sends_empty_context(configure):
    configure("default", provider="anthropic")
    chunks = [{**_chunk(i, s), "text": f"chunk-{i} " + "z" * 2000} for i, s in enumerate((0.3, 0.6, 0.1))]
    from gateway.context import build_context
    for extra in (5, 40, 200):
        configure("default", provider="anthropic",
                  max_context_tokens=_budget_for(QUESTION, [_chunk(9, 0)]) + extra)
        ctx, kept = build_context(QUESTION, chunks)
        assert kept and kept[0]["id"] == "c1" and "[Source 1]" in ctx


# --- passages the extra queries added (rag.retrieve "added"): higher scores, still after the question's own ---

def _added(i, score, size=300):
    return {**_chunk(i, score), "text": f"chunk-{i} " + "x" * size, "added": True}


def _kept(configure, budget, chunks):
    configure("default", provider="anthropic", max_context_tokens=budget)
    from gateway.context import build_context
    ctx, kept = build_context(QUESTION, chunks)
    assert _total(ctx) <= budget
    return [c["id"] for c in kept], ctx


def test_t6_added_passages_only_take_the_room_the_own_ones_leave(configure):
    configure("default", provider="anthropic")
    own, more = [_chunk(0, -4), _chunk(1, -5), _chunk(2, -6)], [_added(3, 9), _added(4, 8)]
    for held, want in ((own, ["c0", "c1", "c2"]), (own + more[:1], ["c0", "c1", "c2", "c3"]), (own[:2], ["c0", "c1"])):
        assert _kept(configure, _budget_for(QUESTION, held), own + more)[0] == want


def test_t6_a_small_added_passage_never_replaces_the_truncated_own_one(configure):
    configure("default", provider="anthropic")
    own, small = _chunk(0, -4), _added(1, 9, size=1)
    budget = _budget_for(QUESTION, [small])
    assert _budget_for(QUESTION, [own]) > budget
    ids, ctx = _kept(configure, budget, [own, small])
    assert ids == ["c0"] and " [...]" in ctx and (ids, ctx) == _kept(configure, budget, [own])
    # the question itself found nothing: then the added ones are the context
    assert _kept(configure, budget, [small])[0] == ["c1"]


def test_t6_own_passages_are_the_same_with_and_without_added_ones_at_any_budget(configure):
    import random
    rng = random.Random(20261224)
    configure("default", provider="anthropic")
    for _ in range(60):
        own = [{**_chunk(i, rng.uniform(-9, 9)), "text": f"chunk-{i} " + "x" * rng.randrange(1, 900)} for i in range(rng.randrange(1, 6))]
        more = [_added(10 + i, rng.uniform(-9, 9), rng.randrange(1, 900)) for i in range(rng.randrange(1, 5))]
        budget = rng.randrange(_budget_for(QUESTION, [{**own[0], "text": " [...]"}]), _budget_for(QUESTION, own + more) + 5)
        alone, both = _kept(configure, budget, own)[0], _kept(configure, budget, own + more)[0]
        assert [i for i in both if int(i[1:]) < 10] == alone
