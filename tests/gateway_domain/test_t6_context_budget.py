"""T6: with llm.max_context_tokens the context drops the lowest-scored chunks
first, keeps lessons, and fits the budget. Without it, the context is unchanged."""

from conftest import BASE_LLM

QUESTION = "What does the guideline require?"
LESSONS = [{"content": "LESSON " + "y" * 300}]


def _chunk(i, score):
    return {"id": f"c{i}", "text": f"chunk-{i} " + "x" * 300, "source": f"src{i}",
            "section": f"s{i}", "control_id": "", "control_title": "", "score": score}


def _chunks():
    # The lowest score is in the middle, so position alone would pick the wrong one.
    return [_chunk(0, 0.9), _chunk(1, 0.1), _chunk(2, 0.5)]


def test_t6_without_budget_context_unchanged(configure):
    configure("default", provider="anthropic")
    from gateway.amp import format_lessons_for_prompt
    from gateway.context import build_context
    from gateway.rag import format_context

    chunks = _chunks()
    ctx, lessons, kept = build_context(QUESTION, LESSONS, chunks)
    assert ctx == format_lessons_for_prompt(LESSONS) + "\n\n---\n\n" + format_context(chunks)
    assert lessons == LESSONS and kept == chunks

    ctx, _, _ = build_context(QUESTION, [], chunks)
    assert ctx == format_context(chunks)


def test_t6_budget_drops_lowest_score_keeps_lessons(configure):
    from gateway import domain, llm
    from gateway.context import _combine, build_context

    configure("default", provider="anthropic")
    chunks = _chunks()
    system = domain.get_domain()["system_prompt"]
    # Budget sized to hold exactly: the lesson + the two best chunks.
    target = _combine(LESSONS, [chunks[0], chunks[2]])
    budget = (BASE_LLM["max_tokens"] + llm.estimate_tokens(system)
              + llm.estimate_tokens(llm.user_message(QUESTION, target)))
    configure("default", provider="anthropic", max_context_tokens=budget)

    ctx, lessons, kept = build_context(QUESTION, LESSONS, chunks)

    assert lessons == LESSONS
    assert LESSONS[0]["content"] in ctx
    assert [c["id"] for c in kept] == ["c0", "c2"]
    assert "chunk-1 " not in ctx
    total = (llm.estimate_tokens(system) + llm.estimate_tokens(llm.user_message(QUESTION, ctx))
             + BASE_LLM["max_tokens"])
    assert total <= budget


def _budget_for(question, lessons, chunks):
    """The smallest budget that holds exactly these lessons and chunks."""
    from gateway import domain, llm
    from gateway.context import _combine
    system = domain.get_domain()["system_prompt"]
    return (BASE_LLM["max_tokens"] + llm.estimate_tokens(system)
            + llm.estimate_tokens(llm.user_message(question, _combine(lessons, chunks))))


def _total(ctx):
    from gateway import domain, llm
    return (llm.estimate_tokens(domain.get_domain()["system_prompt"])
            + llm.estimate_tokens(llm.user_message(QUESTION, ctx)) + BASE_LLM["max_tokens"])


def test_t6_budget_skips_a_big_chunk_and_keeps_filling(configure):
    configure("default", provider="anthropic")
    big = {**_chunk(1, 0.8), "text": "chunk-1 " + "x" * 3000}
    chunks = [_chunk(0, 0.9), big, _chunk(2, 0.5)]
    budget = _budget_for(QUESTION, [], [chunks[0], chunks[2]])
    configure("default", provider="anthropic", max_context_tokens=budget)
    from gateway.context import build_context

    ctx, _, kept = build_context(QUESTION, [], chunks)

    # The second-best chunk does not fit; the third still gets in after it.
    assert [c["id"] for c in kept] == ["c0", "c2"]
    assert "chunk-2 " in ctx and "chunk-1 " not in ctx
    assert _total(ctx) <= budget


def test_t6_budget_truncates_top_chunk_when_nothing_fits(configure):
    configure("default", provider="anthropic")
    chunks = [{**_chunk(0, 0.2), "text": "chunk-0 " + "a" * 4000},
              {**_chunk(1, 0.9), "text": "chunk-1 " + "b" * 5000}]
    budget = _budget_for(QUESTION, [], [_chunk(9, 0)]) + 20
    configure("default", provider="anthropic", max_context_tokens=budget)
    from gateway.context import TRUNCATED, build_context

    ctx, _, kept = build_context(QUESTION, [], chunks)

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
                  max_context_tokens=_budget_for(QUESTION, [], [_chunk(9, 0)]) + extra)
        ctx, _, kept = build_context(QUESTION, [], chunks)
        assert kept and kept[0]["id"] == "c1" and "[Source 1]" in ctx
