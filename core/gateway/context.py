"""Assemble the LLM context from lessons and retrieved chunks, within an optional token budget."""

from .amp import format_lessons_for_prompt
from .domain import get_domain
from .llm import _load_config, estimate_tokens, user_message
from .rag import format_context


def _combine(lessons: list[dict], chunks: list[dict]) -> str:
    amp_context = format_lessons_for_prompt(lessons)
    rag_context = format_context(chunks)
    if amp_context:
        return amp_context + "\n\n---\n\n" + rag_context
    return rag_context


def build_context(question: str, lessons: list[dict], chunks: list[dict]):
    """Return (context, lessons_used, chunks_used).

    Without llm.max_context_tokens everything is used, as before. With it, items
    are added in priority order -- lessons first, then chunks from highest score
    down -- and adding stops at the first that would not fit, so the lowest-scored
    chunks are the ones dropped. "Fit" means system prompt + user message (context
    and question) <= max_context_tokens - max_tokens.
    """
    cfg = _load_config()["llm"]
    budget = cfg.get("max_context_tokens")
    if not budget:
        return _combine(lessons, chunks), lessons, chunks

    room = budget - cfg["max_tokens"] - estimate_tokens(get_domain()["system_prompt"])

    def fits(ls, cs):
        return estimate_tokens(user_message(question, _combine(ls, cs))) <= room

    if all("score" in c for c in chunks):
        ranked = sorted(range(len(chunks)), key=lambda i: -chunks[i]["score"])
    else:
        ranked = list(range(len(chunks)))  # retrieve() returns best first

    queue = [("lesson", l) for l in lessons] + [("chunk", i) for i in ranked]
    kept_lessons, kept_idx = [], []
    for kind, item in queue:
        trial_lessons = kept_lessons + [item] if kind == "lesson" else kept_lessons
        trial_idx = sorted(kept_idx + [item]) if kind == "chunk" else kept_idx
        if not fits(trial_lessons, [chunks[i] for i in trial_idx]):
            break
        kept_lessons, kept_idx = trial_lessons, trial_idx

    kept_chunks = [chunks[i] for i in kept_idx]
    return _combine(kept_lessons, kept_chunks), kept_lessons, kept_chunks
