"""P2: the citation check. One function (cite.check) on the one answer path (llm.answer), used by /api/chat and
/v1/chat/completions. An uncited sentence, or one citing a passage that wasn't given, never reaches the user."""

import asyncio
import importlib
import re
import sys
from types import SimpleNamespace

from conftest import ROOT, FakeAnthropic

REQ = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))


def check(text, n=2, msg=""):
    from gateway.cite import check as c
    return c(text, n, msg, context="")


def test_p2_all_cited_kept():
    text = "MFA is required for privileged accounts [1]. Sessions lock after inactivity [Source 2]."
    assert check(text) == (text, 0)


def test_p2_uncited_sentence_dropped():
    out, dropped = check("MFA is required [1]. Everyone knows passwords are weak. Lock after 15 minutes [2].")
    assert out == "MFA is required [1]. Lock after 15 minutes [2]." and dropped == 1


def test_p2_nothing_cited_gives_the_domain_message():
    assert check("I think it depends.", msg="Not in the library.") == ("Not in the library.", 1)
    from gateway.cite import DEFAULT_NO_CITATION
    assert check("The passages don't contain the answer.")[0] == DEFAULT_NO_CITATION


def test_p2_citation_to_a_passage_not_given_is_dropped():
    out, dropped = check("Real claim [1]. Invented claim [9]. Mixed claim [1, 7].")
    assert out == "Real claim [1]." and dropped == 2


def test_p2_trailing_citation_after_full_stop_counts():
    assert check("The rule applies to all users. [2] Nothing else.")[0] == "The rule applies to all users. [2]"


def test_p2_ranges_bullets_and_headings():
    text = "## Answer\n\n- Encrypt data at rest [Source 1-2].\n- Unsupported tip.\n1. Review logs weekly [1]."
    out, dropped = check(text)
    assert out == "## Answer\n\n- Encrypt data at rest [Source 1-2].\n1. Review logs weekly [1]." and dropped == 1


class OnePassage:
    def get(self, ids=None, where=None):
        return {"ids": [], "documents": [], "metadatas": []}

    def query(self, query_texts, n_results):
        meta = {"source": "800-171", "control_id": "3.1.1", "control_title": "Account Management",
                "source_url": "https://example.org/sp800-171.json"}
        return {"ids": [["c1"]], "documents": [["Limit system access."]], "metadatas": [[meta]], "distances": [[0.1]]}


def _main(configure, monkeypatch, reply):
    import gateway.rag  # noqa: F401
    configure("default", provider="anthropic")
    sys.modules.pop("gateway.main", None)
    main = importlib.import_module("gateway.main")
    import gateway.rag as rag
    from gateway import llm
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: OnePassage())
    monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
    monkeypatch.setattr(llm, "_make_client", lambda p, c: FakeAnthropic(text=reply))
    return main


def test_p2_api_chat_applies_the_check(configure, monkeypatch):
    main = _main(configure, monkeypatch, "Access is limited [1]. Also, call the vendor.")
    try:
        out = asyncio.run(main.api_chat(main.ChatRequest(message="What does 3.1.1 require?"), REQ))
    finally:
        sys.modules.pop("gateway.main", None)
    assert out["response"] == "Access is limited [1]." and out["uncited_dropped"] == 1


def test_p2_openai_compat_applies_the_check(configure, monkeypatch):
    main = _main(configure, monkeypatch, "Access is limited [1]. Invented [5].")
    try:
        req = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content="What does 3.1.1 require?")])
        out = asyncio.run(main.openai_compat(req, REQ))
    finally:
        sys.modules.pop("gateway.main", None)
    assert out["choices"][0]["message"]["content"] == "Access is limited [1]."


def test_p2_one_answer_path():
    src = (ROOT / "core/gateway/main.py").read_text()
    assert not re.search(r"\bchat\(", src.replace("api_chat(", "")), "main.py calls chat() directly, around the check"
    assert len(re.findall(r"await answer\(", src)) == 2


def test_p2_no_streaming_path():
    src = (ROOT / "core/gateway/main.py").read_text()
    for word in ("StreamingResponse", "EventSourceResponse", "text/event-stream"):
        assert word not in src, f"{word}: a streamed path must buffer and check the whole reply first (cite.py)"


def test_p2_abbreviations_and_lowercase_never_split():
    for text in ("Per NIST SP 800-171 Rev. 2, MFA is required for privileged accounts [1].",
                 "Use a phishing-resistant authenticator, e.g. a FIDO2 key [2].",
                 "See Sec. 3 and No. 5 of the guide for the procedure [1].",
                 "Version 2.0 of the baseline applies to all tenants [2].",
                 "The U.S. Army requires it in every enclave [1].",
                 "Call the std. library routine for hashing [2]."):  # not listed: only the lower-case rule holds it
        assert check(text) == (text, 0), text


def test_p2_real_boundaries_still_split():
    out, dropped = check("Encrypt at rest [1]. Rev. 2 also says so [2]. Nobody checks this. 3 owners sign it [1].")
    assert out == "Encrypt at rest [1]. Rev. 2 also says so [2]. 3 owners sign it [1]." and dropped == 1


def test_p2_huge_or_reversed_range_is_cheap_and_dropped():
    import time
    t0 = time.monotonic()
    out, dropped = check("Poisoned claim [1-30000000]. Reversed [2-1]. Fine [1-2].")
    assert time.monotonic() - t0 < 0.5
    assert out == "Fine [1-2]." and dropped == 2


def test_p2_code_fence_is_one_unit():
    uncited = "Run this [1].\n```\nset-policy -strict\n```\nDone [2]."
    assert check(uncited) == ("Run this [1].\nDone [2].", 1)
    cited = "Steps:\n```\nset-policy -strict  # [1]\n```"
    assert check(cited)[0] == "```\nset-policy -strict  # [1]\n```"


def test_p2_parenthesised_source_citation_counts():
    """A local 8B model cites as "(Source n)"; the check reads it, range-checked like "[n]"."""
    text = "The sky is blue (Source 2). Water boils at 100 C at sea level (Sources 1, 3). Unsupported claim."
    out, dropped = check(text, 3)
    assert out == "The sky is blue (Source 2). Water boils at 100 C at sea level (Sources 1, 3)." and dropped == 1


def test_p2_parenthesised_source_out_of_range_or_bare_number_is_not_a_citation():
    """Positive controls: "(Source 9)" with 3 passages, a bare "(2)" and a year "(2020)" never count."""
    for text in ("A claim (Source 9).", "A claim (2).", "A study found this (2020)."):
        out, dropped = check(text, 3, "Not in the library.")
        assert out == "Not in the library." and dropped == 1, text


def test_p2_parenthesised_and_bracket_forms_resolve_the_same():
    """Same result: "(Source 3)" and "[3]" keep the same sentence against the same passages."""
    assert check("The meeting is on Tuesday (Source 3).", 3) == ("The meeting is on Tuesday (Source 3).", 0)
    assert check("The meeting is on Tuesday [3].", 3) == ("The meeting is on Tuesday [3].", 0)


def test_p2_parenthesised_form_keeps_every_range_rule():
    """(Source 99), (Source 0) and a bare (Source) are refused exactly as [99], [0] and [] are; no form, still dropped."""
    for text in ("A claim (Source 99).", "A claim (Source 0).", "A claim (Source).", "A claim [99].", "A claim [0].",
                 "A claim [].", "A claim with no citation at all."):
        assert check(text, 3, "Not in the library.") == ("Not in the library.", 1), text
