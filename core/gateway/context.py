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


def _rank(chunks: list[dict]) -> list[int]:
    """Chunk indices best first: exact-ID hits, then by score (or retrieval order)."""
    if all("score" in c for c in chunks):
        return sorted(range(len(chunks)), key=lambda i: (not chunks[i].get("exact"), -chunks[i]["score"]))
    return sorted(range(len(chunks)), key=lambda i: (not chunks[i].get("exact"), i))


def build_context(question: str, lessons: list[dict], chunks: list[dict]):
    """Return (context, lessons_used, chunks_used).

    Without llm.max_context_tokens everything is used, as before. With it, items
    are tried in priority order -- lessons first, then chunks best first -- and
    an item that does not fit is skipped while filling continues, so smaller
    chunks further down still get in. If no chunk fits at all, the top chunk is
    truncated to fit and marked " [...]": the context is never empty when
    retrieval returned something. "Fit" means system prompt + user message
    (context and question) <= max_context_tokens - max_tokens.
    """
    cfg = _load_config()["llm"]
    budget = cfg.get("max_context_tokens")
    if not budget:
        return _combine(lessons, chunks), lessons, chunks

    room = budget - cfg["max_tokens"] - estimate_tokens(get_domain()["system_prompt"])

    def fits(ls, cs):
        return estimate_tokens(user_message(question, _combine(ls, cs))) <= room

    ranked = _rank(chunks)
    queue = [("lesson", l) for l in lessons] + [("chunk", i) for i in ranked]
    kept_lessons, kept_idx = [], []
    for kind, item in queue:
        trial_lessons = kept_lessons + [item] if kind == "lesson" else kept_lessons
        trial_idx = sorted(kept_idx + [item]) if kind == "chunk" else kept_idx
        if not fits(trial_lessons, [chunks[i] for i in trial_idx]):
            continue
        kept_lessons, kept_idx = trial_lessons, trial_idx

    kept_chunks = [chunks[i] for i in kept_idx]
    if chunks and not kept_chunks:
        kept_chunks = [_truncate_to_fit(chunks[ranked[0]], lambda c: fits(kept_lessons, [c]))]
    return _combine(kept_lessons, kept_chunks), kept_lessons, kept_chunks


TRUNCATED = " [...]"


def _truncate_to_fit(chunk: dict, fits) -> dict:
    """A copy of chunk with the longest text prefix that fits, marked TRUNCATED.
    If not even an empty prefix fits, the chunk is sent cut to nothing but its
    header and the marker."""
    text = chunk["text"]

    def cut(n):
        return {**chunk, "text": text[:n].rstrip() + TRUNCATED, "truncated": True}

    lo, hi = 0, len(text)  # invariant: cut(lo) fits, or lo == 0
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fits(cut(mid)):
            lo = mid
        else:
            hi = mid - 1
    return cut(lo)
