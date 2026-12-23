"""Query rewrite (rag.query_rewrite, 0 or 1, default 0): before searching, ask the configured model for up to 3
search queries for the user's question, so a question in everyday words can reach a passage written in technical
terms. The rewrites only find passages (rag.retrieve extra_queries): they are never shown, logged, or sent to the
answering prompt, which stays the instruction, the passages and the user's own question.

One fixed instruction for every vertical, core/config/rewrite.txt; one model call through llm.complete (so
local_only holds for it too). The reply is parsed, never trusted: at most MAX_QUERIES queries of 1 to MAX_CHARS
characters, none repeating another or the question (ignoring case), control characters removed.
"""

import unicodedata

from . import llm
from .domain import CONFIG_DIR

REWRITE_FILE = CONFIG_DIR / "rewrite.txt"
MAX_QUERIES = 3
MAX_CHARS = 200
MAX_TOKENS = 120


def rewrite_instruction() -> str:
    """The one system text of the rewrite call (core/config/rewrite.txt)."""
    return REWRITE_FILE.read_text(encoding="utf-8").strip()


def parse(reply: str, question: str) -> list[str]:
    """The search queries in a model reply: one per line, stripped, control characters removed, empty lines and
    lines without a letter or digit dropped, each cut to MAX_CHARS, repeats (of each other or of the question,
    ignoring case) dropped, the first MAX_QUERIES kept. Anything else in the reply is ignored."""
    out = []
    seen = {question.strip().casefold()}
    for line in (reply or "").splitlines():
        text = "".join(ch for ch in line if unicodedata.category(ch) != "Cc").strip()[:MAX_CHARS].rstrip()
        if not text or not any(ch.isalnum() for ch in text):
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) == MAX_QUERIES:
            break
    return out


async def extra_queries(question: str) -> list[str]:
    """Up to MAX_QUERIES extra search queries for the question, from one model call (llm.complete, the one model
    path). The caller searches them alongside the question; a failure here is the caller's to handle."""
    reply = await llm.complete(question, system=rewrite_instruction(), max_tokens=MAX_TOKENS)
    return parse(reply, question)
