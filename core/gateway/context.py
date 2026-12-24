"""Assemble the LLM context from retrieved chunks, within an optional token budget."""

from .domain import instruction
from .llm import _load_config, count_tokens, user_message
from .rag import format_context


def _rank(chunks: list[dict]) -> list[int]:
    """Chunk indices best first: exact-ID hits, then by score (or retrieval order); passages the extra queries added
    (rag.retrieve "added") after all of the question's own, whose scores theirs can't be compared with."""
    scored = all("score" in c for c in chunks)
    return sorted(range(len(chunks)), key=lambda i: (bool(chunks[i].get("added")), not chunks[i].get("exact"),
                                                     -chunks[i]["score"] if scored else i))


def build_context(question: str, chunks: list[dict]):
    """Return (context, chunks_used). The context is the retrieved passages only.

    Without llm.max_context_tokens every chunk is used. With it, chunks are
    tried best first and a chunk that does not fit is skipped while filling
    continues, so smaller chunks further down still get in. If no chunk fits at
    all, the top chunk is truncated to fit and marked " [...]": the context is
    never empty when retrieval returned something. The question's own chunks
    are settled first, as if there were no added ones (rag.retrieve "added");
    those only take room that is left. "Fit" means instruction +
    user message (context and question) <= max_context_tokens - max_tokens.
    """
    cfg = _load_config()["llm"]
    budget = cfg.get("max_context_tokens")
    if not budget:
        return format_context(chunks), chunks

    room = budget - cfg["max_tokens"] - count_tokens(instruction())

    def fits(cs):
        return count_tokens(user_message(question, format_context(cs))) <= room

    ranked = _rank(chunks)
    kept_idx = []
    for i in ranked:
        trial_idx = sorted(kept_idx + [i])
        if not fits([chunks[j] for j in trial_idx]):
            continue
        kept_idx = trial_idx

    kept_chunks = [chunks[i] for i in kept_idx]
    # ranked[0] is one of the question's own unless it found none: an added passage never stands in for them
    if chunks and all(c.get("added") for c in kept_chunks) and not (kept_chunks and chunks[ranked[0]].get("added")):
        kept_chunks = [_truncate_to_fit(chunks[ranked[0]], lambda c: fits([c]))]
    return format_context(kept_chunks), kept_chunks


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
