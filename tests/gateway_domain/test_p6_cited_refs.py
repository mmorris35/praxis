"""P6: /api/chat says which passages the checked answer cites (cited_refs), from cite.py's own grammar, so a caller that
lists "sources for this answer" never re-parses citations with a second copy of the rules."""

import asyncio
import importlib
import sys

from test_p2_citation import REQ, _main


def refs(text, n=12):
    from gateway.cite import cited_refs
    return cited_refs(text, n)


def test_p6_every_form_and_range_counted_once():
    text = "Accounts lock after failed sign-ins [3]. Sessions time out when idle (Source 5). Logs are kept a year [Sources 3, 7-8]."
    assert refs(text) == [3, 5, 7, 8]


def test_p6_out_of_range_citation_counts_nothing():
    assert refs("A claim [1, 40].") == []          # 40 > 12: the sentence isn't validly cited, so nothing from it
    assert refs("A claim [1-30000000].", n=12) == []   # never expanded past n_sources


def test_p6_no_citation_message_cites_nothing():
    assert refs("Not in the library.") == []


def test_p6_api_chat_returns_cited_refs(configure, monkeypatch):
    main = _main(configure, monkeypatch, "Access is limited [1]. Also, call the vendor.")
    try:
        out = asyncio.run(main.api_chat(main.ChatRequest(message="What does 3.1.1 require?"), REQ))
    finally:
        sys.modules.pop("gateway.main", None)
    assert out["response"] == "Access is limited [1]." and out["cited_refs"] == [1]
