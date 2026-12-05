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
