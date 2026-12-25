"""P7: a citation alone is no answer. A reply that only names its sources ("[4]", "Source: [17]", a source's heading
line copied from the prompt) gives the domain's message, like a reply that cites nothing, and may be asked once more
when llm.cite_retry is on. A real sentence keeps its place, however short."""

import pytest

from test_m8_cite_retry import CITED, NO_CITE, _answer

HEADINGS = ("[Source 1] handbook — Access Control — https://example.org/a/#s1\nLimit system access.\n\n---\n\n"
            "[Source 2] handbook — Audit Logs. Part 2\nKeep the logs.")


def check(text, n=18, context=HEADINGS):
    from gateway.cite import check as c
    return c(text, n, NO_CITE, context=context)


@pytest.mark.parametrize("reply", [
    "[9]", "[Source 10]", "[6] and [16]", "Source: [17]", "Sources: [1], [2].", "[3], [13], [14]", "- [1]\n- [2]",
    "[" + ", ".join(str(i) for i in range(1, 19)) + "]", "See also [2].", "```\n[1]\n```", "## Sources\n\n[1]",
    "[1] https://example.org/a/#s1",
])
def test_p7_only_references_is_no_answer(reply):
    out, dropped = check(reply)
    assert out == NO_CITE and dropped >= 1


def test_p7_a_copied_source_heading_is_no_answer():
    copied = "[Source 1] handbook — Access Control — https://example.org/a/#s1\n\n[Source 2] handbook — Audit Logs. Part 2"
    assert check(copied) == (NO_CITE, 2)
    # twin: the same words that are no heading of this prompt stay
    assert check("[Source 1] handbook — Access Control rules")[1] == 0


@pytest.mark.parametrize("reply", ["5 mg [1].", "Yes [2].", "Aspirin [1]", "- Aspirin [1]\n- Ibuprofen [2]",
                                   "Access is limited [1]. See the logs [2]."])
def test_p7_a_short_real_answer_stays(reply):
    assert check(reply) == (reply, 0)


def test_p7_an_answer_that_is_the_name_of_its_source_stays():
    named = "[Source 1] Aspirin\nIt thins the blood.\n\n---\n\n[Source 2] Ibuprofen — https://example.org/ibu\nFor pain."
    for reply in ("Aspirin [1].", "- Aspirin [1]\n- Ibuprofen [2]", "Aspirin [Source 1]"):
        assert check(reply, context=named) == (reply, 0)
    assert check("[Source 1] Aspirin\n[2] Ibuprofen — https://example.org/ibu", context=named) == (NO_CITE, 2)   # twin: copied
    assert check("**[Source 1] Aspirin**", context=named) == (NO_CITE, 1)


def test_p7_an_address_the_passage_gives_is_an_answer_and_the_sources_own_is_not():
    reply = "https://example.org/forms/reset [1]."
    assert check(reply) == (reply, 0)
    assert check("https://example.org/a/#s1 [1].") == (NO_CITE, 1)


def test_p7_a_bare_reference_beside_a_sentence_goes_and_the_sentence_stays():
    assert check("Access is limited [1].\n\n[2]") == ("Access is limited [1].", 1)
    assert check("Access is limited. [1]") == ("Access is limited. [1]", 0)   # a citation after the full stop


def test_p7_the_answer_path_and_the_retry(configure, monkeypatch):
    for reply in ("[1]", "[Source 1] policy"):   # "policy" is the heading of the one passage in _answer's prompt
        (text, dropped, retried, _), fake = _answer(configure, monkeypatch, [reply, CITED])
        assert (dropped, retried, len(fake.calls)) == (1, False, 1) and text != reply and "[1]" not in text
        (text, dropped, retried, first), fake = _answer(configure, monkeypatch, [reply, CITED], cite_retry=1)
        assert (text, dropped, retried, first) == (CITED, 0, True, 1) and len(fake.calls) == 2
