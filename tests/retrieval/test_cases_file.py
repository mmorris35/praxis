"""The retrieval regression set is well-formed, and the hit@k scoring is right.
(The measurement itself needs a real index: run tests/retrieval/hit_at_k.py.)"""

import hit_at_k

KEYS = {"id", "source", "section", "file"}  # file: a docs answer, matched by document (XOS C2c)


def test_cases_file_is_well_formed():
    k, cases = hit_at_k.load_cases()
    assert isinstance(k, int) and k > 0
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        assert set(case) == {"id", "question", "expect"}, case["id"]
        assert case["question"].strip() and case["expect"], case["id"]
        for entry in case["expect"]:
            assert set(entry) == {"any"} and entry["any"], case["id"]
            for alt in entry["any"]:
                assert alt and set(alt) <= KEYS, case["id"]


def test_hit_needs_every_entry():
    chunks = [{"id": "a", "source": "s", "section": "1"}, {"id": "b", "source": "s", "section": "2"}]
    one = [{"any": [{"source": "s", "section": "1"}]}]
    both = one + [{"any": [{"source": "s", "section": "2"}, {"id": "zz"}]}]
    missing = one + [{"any": [{"source": "s", "section": "3"}]}]
    assert hit_at_k.is_hit(chunks, one)
    assert hit_at_k.is_hit(chunks, both)
    assert not hit_at_k.is_hit(chunks, missing)
    assert not hit_at_k.is_hit(chunks, [{"any": [{"source": "other", "section": "1"}]}])
