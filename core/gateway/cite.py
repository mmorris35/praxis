"""The citation check: every answer sentence must cite a passage it was given, or it is dropped.

One function, one rule. The prompt asks the model to "cite each claim with its source number"; this enforces it
on the way out. A sentence counts as cited when it carries [N] or [Source N] (also [1, 3] / [Source 1-2]) with N
between 1 and the number of passages in the prompt (ranges are checked by their ends, never expanded). A
sentence without one, or citing a passage that wasn't given, is dropped. Sentence ends: see _BOUNDARY and
config/cite.yaml (abbreviations as data). Markdown headings and blank lines pass through. If nothing cited is left, the answer is the
domain's no_citation_message.

A citation alone is no answer: "[4]", "[3], [13], [14]", "Source: [17]" (words in config/cite.yaml reference_words)
and a copy of a source's own heading line or address from the prompt say nothing about the question. They are dropped like an
uncited sentence, so a reply of only references gives the no_citation_message.

Every answer path goes through llm.answer(), which calls check() on the model's FULL reply. No path streams; a
streamed path would have to buffer the whole reply and check it before release (test_p2_no_streaming_path).

Mappings (Mike 10-23 rule: exact or unmapped): NIST AI 600-1 GAI risk "Confabulation" (the risk this check
reduces); NIST AI RMF 1.0 MEASURE 2.5 (system output shown valid and reliable). The rule's other frameworks
(CWE, CISA SbD, NIST control catalogs, SSDF, CSF 2.0, ISO 27001 Annex A): unmapped.
"""

import re
from pathlib import Path

import yaml

DEFAULT_NO_CITATION = "The library has no cited answer to that question."
ABBREV_FILE = Path(__file__).resolve().parents[1] / "config" / "cite.yaml"

# A citation is "[n]" / "[Source n]", or "(Source n)" / "(Sources n, m)": the word Source is required in the
# parenthesised form, so list numbers "(2)" and years "(2020)" are never read as citations. Both are range-checked.
_NUMS = r"(\d{1,9}(?:\s*(?:[,–-]|and)\s*\d{1,9})*)"
_CITE = re.compile(r"\[(?:Sources?\s*)?" + _NUMS + r"\]|\(Sources?\s+" + _NUMS + r"\)", re.IGNORECASE)
# A sentence ends at . ! ? followed by whitespace and then a capital letter, a digit or "[" (B1: never before
# lower case, so "e.g. a key" holds together), and never after an abbreviation listed in config/cite.yaml.
_BOUNDARY = re.compile(r"[.!?]\s+(?=[A-Z0-9\[])")
_LEADING_CITES = re.compile(r"^((?:\[[^\]]*\]\s*)+)")
_abbrev = None
_reference = None
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_SOURCE_HEADING = re.compile(r"^\[Source \d+\] ")   # rag.format_context writes one for each passage


def _abbreviations() -> set:
    global _abbrev
    if _abbrev is None:
        data = yaml.safe_load(ABBREV_FILE.read_text(encoding="utf-8")) or {}
        _abbrev = {str(a).lower().rstrip(".") for a in data.get("abbreviations", [])}
    return _abbrev


def _reference_words() -> set:
    global _reference
    if _reference is None:
        data = yaml.safe_load(ABBREV_FILE.read_text(encoding="utf-8")) or {}
        _reference = {str(w).lower() for w in data.get("reference_words", [])}
    return _reference


def _words(text: str, known: set = frozenset()) -> list[str]:
    """The words of a text without its citations, lower case. An address is one word; one in `known` is none."""
    text = _CITE.sub(" ", text)
    urls = [u for u in (_address(m.group()) for m in _URL.finditer(text)) if u not in known]
    return [w.lower() for w in _WORD.findall(_URL.sub(" ", text))] + urls


def _address(url: str) -> str:
    return url.rstrip(".,;:!?)]>\"'")


def _headings(context: str) -> tuple[set, set]:
    """The passages' own heading lines in the prompt ("[Source 3] name — section — address"): each as words, and the
    addresses in them."""
    lines = [l for l in (context or "").split("\n") if _SOURCE_HEADING.match(l)]
    known = {_address(m.group()) for l in lines for m in _URL.finditer(l)}
    return {tuple(_words(l, known)) for l in lines}, known


def _says_something(sentence: str, known: set) -> bool:
    """Whether more than citations, reference words and the sources' own addresses is left of a sentence."""
    return any(w not in _reference_words() for w in _words(sentence, known))


def _ranges(group: str):
    """(low, high) pairs from "1, 3-5 and 7". Ranges are never expanded (B2): a [1-30000000] costs nothing."""
    for part in re.split(r"\s*(?:,|and)\s*", group):
        if not part.strip():
            continue
        ends = [int(x) for x in re.split(r"\s*[–-]\s*", part.strip())]
        yield (ends[0], ends[-1])


def _cited(sentence: str, n_sources: int) -> bool:
    spans = [r for m in _CITE.finditer(sentence) for r in _ranges(m.group(1) or m.group(2))]
    return bool(spans) and all(1 <= lo <= hi <= n_sources for lo, hi in spans)


def _sentences(line: str) -> list[str]:
    parts, start = [], 0
    for m in _BOUNDARY.finditer(line):
        word = re.search(r"([A-Za-z][A-Za-z.]*)$", line[start:m.start()])
        if word and word.group(1).lower().rstrip(".") in _abbreviations():
            continue
        parts.append(line[start:m.start() + 1])
        start = m.end()
    parts.append(line[start:])
    merged = []
    for p in parts:
        lead = _LEADING_CITES.match(p)
        if lead and merged:
            merged[-1] += " " + lead.group(1).strip()
            p = p[lead.end():]
        if p.strip():
            merged.append(p)
    return merged


def check(answer: str, n_sources: int, no_citation_message: str = "", *, context: str) -> tuple[str, int]:
    """Return (the answer with uncited sentences and bare references dropped, how many were dropped). context: the
    passages as the prompt holds them, to know a copied source heading (required, so no caller forgets it).
    A fenced code block (``` ... ```) is one unit: kept whole if any line in it cites a passage, else dropped
    whole (counted once), so a half fence is never left behind."""
    kept_lines, dropped, kept_any = [], 0, False
    headings, known = _headings(context)
    fence = None
    for line in (answer or "").split("\n"):
        if fence is not None:
            fence.append(line)
            if line.lstrip().startswith("```"):
                if any(_cited(l, n_sources) and _says_something(l, known) for l in fence):
                    kept_lines.extend(fence)
                    kept_any = True
                else:
                    dropped += 1
                fence = None
            continue
        if line.lstrip().startswith("```"):
            fence = [line]
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            kept_lines.append(line)
            continue
        indent = line[: len(line) - len(line.lstrip())]
        bullet = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", line)
        prefix = bullet.group(0) if bullet else indent
        body = line[len(prefix):]
        # A source's heading line, copied: its citation stands in front. An answer has it behind ("Aspirin [1]").
        if _CITE.match(body.lstrip(" *_>")) and tuple(_words(body, known)) in headings:
            dropped += 1
            continue
        keep = []
        for s in _sentences(body):
            if _cited(s, n_sources) and _says_something(s, known):
                keep.append(s.strip())
            else:
                dropped += 1
        if keep:
            kept_any = True
            kept_lines.append(prefix + " ".join(keep))
    if fence is not None:  # an unclosed fence is dropped whole
        dropped += 1
    if not kept_any:
        return (no_citation_message or DEFAULT_NO_CITATION), dropped
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept_lines)).strip()
    return text, dropped


def cited_refs(answer: str, n_sources: int) -> list[int]:
    """The passage numbers a CHECKED answer cites, sorted, from the same grammar check() enforces (one parser: a
    caller listing "the sources this answer used" never re-parses citations). Only citations whose every range lies in
    1..n_sources count, so expanding a range costs at most n_sources numbers. The no-citation message cites nothing."""
    refs = set()
    for line in (answer or "").split("\n"):
        for s in _sentences(line):
            if not _cited(s, n_sources):
                continue
            for m in _CITE.finditer(s):
                for lo, hi in _ranges(m.group(1) or m.group(2)):
                    refs.update(range(lo, hi + 1))
    return sorted(refs)
