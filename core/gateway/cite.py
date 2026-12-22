"""The citation check: every answer sentence must cite a passage it was given, or it is dropped.

One function, one rule. The prompt asks the model to "cite each claim with its source number"; this enforces it
on the way out. A sentence counts as cited when it carries [N] or [Source N] (also [1, 3] / [Source 1-2]) with N
between 1 and the number of passages in the prompt (ranges are checked by their ends, never expanded). A
sentence without one, or citing a passage that wasn't given, is dropped. Sentence ends: see _BOUNDARY and
config/cite.yaml (abbreviations as data). Markdown headings and blank lines pass through. If nothing cited is left, the answer is the
domain's no_citation_message.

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


def _abbreviations() -> set:
    global _abbrev
    if _abbrev is None:
        data = yaml.safe_load(ABBREV_FILE.read_text(encoding="utf-8")) or {}
        _abbrev = {str(a).lower().rstrip(".") for a in data.get("abbreviations", [])}
    return _abbrev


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


def check(answer: str, n_sources: int, no_citation_message: str = "") -> tuple[str, int]:
    """Return (the answer with uncited sentences dropped, how many were dropped).
    A fenced code block (``` ... ```) is one unit: kept whole if any line in it cites a passage, else dropped
    whole (counted once), so a half fence is never left behind."""
    kept_lines, dropped, kept_any = [], 0, False
    fence = None
    for line in (answer or "").split("\n"):
        if fence is not None:
            fence.append(line)
            if line.lstrip().startswith("```"):
                if any(_cited(l, n_sources) for l in fence):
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
        keep = []
        for s in _sentences(body):
            if _cited(s, n_sources):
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
