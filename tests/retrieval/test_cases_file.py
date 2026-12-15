"""The retrieval regression set is well-formed, and the hit@k scoring is right.
(The measurement itself needs a real index: run tests/retrieval/hit_at_k.py.)"""

import hit_at_k
import pytest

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


class _PagedCollection:
    """A fake Chroma collection: get() pages 2 rows at a time whatever the limit, like a store bigger than a page."""

    def __init__(self, vectors, space):
        self.rows = [(f"c{i}", f"doc {i}", {"source": "s", "n": i}, v) for i, v in enumerate(vectors)]
        self.configuration_json = {"hnsw": {"space": space}}
        self.metadata = {}

    def get(self, include=None, limit=None, offset=0):
        page = self.rows[offset:offset + 2]
        return {"ids": [r[0] for r in page], "documents": [r[1] for r in page],
                "metadatas": [r[2] for r in page], "embeddings": [r[3] for r in page]}


# c0 is nearest by L2, c2 by angle (cosine): the two spaces disagree on purpose
VECTORS = [[0.9, 0.5], [0.0, 3.0], [5.0, 0.1], [-1.0, 0.0], [0.2, 2.0]]
QUERY = [1.0, 0.0]


def test_exact_search_ranks_every_vector_by_true_distance_in_its_space():
    embed = lambda texts: [QUERY for _ in texts]  # noqa: E731
    l2 = hit_at_k.ExactCollection(_PagedCollection(VECTORS, "l2"), embed)
    assert len(l2.ids) == 5  # every page read, not just the first
    got = l2.query(query_texts=["q"], n_results=5)
    assert got["ids"] == [["c0", "c3", "c4", "c1", "c2"]] and got["distances"][0] == sorted(got["distances"][0])
    cos = hit_at_k.ExactCollection(_PagedCollection(VECTORS, "cosine"), embed)
    assert cos.query(query_texts=["q"], n_results=2)["ids"] == [["c2", "c0"]]


def test_exact_search_matches_chroma_on_a_store_small_enough_to_be_exact(tmp_path):
    import chromadb
    import numpy as np

    class Embed:
        def __call__(self, input):
            return [np.array([len(t), t.count("a"), t.count("e")], dtype=np.float32) for t in input]

        def embed_query(self, input):
            return self(input)

        def name(self):
            return "test-embed"

    texts = ["alpha", "beta", "gamma delta", "epsilon", "a", "eee", "banana", "kale"]
    col = chromadb.PersistentClient(path=str(tmp_path)).create_collection("tiny", embedding_function=Embed())
    col.add(ids=[f"i{n}" for n in range(len(texts))], documents=texts, metadatas=[{"n": n} for n in range(len(texts))])
    exact = hit_at_k.ExactCollection(col, Embed())
    want = col.query(query_texts=["banana bread"], n_results=8)["ids"]
    assert exact.query(query_texts=["banana bread"], n_results=8)["ids"] == want


def test_exact_search_refuses_what_it_would_otherwise_drop_or_guess():
    """N1/N2 (--exact key): an unknown keyword (a filter) is refused, never dropped; an unknown space is refused,
    never guessed as l2."""
    embed = lambda texts: [QUERY for _ in texts]  # noqa: E731
    exact = hit_at_k.ExactCollection(_PagedCollection(VECTORS, "l2"), embed)
    with pytest.raises(TypeError, match="where not supported"):
        exact.query(query_texts=["q"], n_results=2, where={"source": "s"})
    for space in (None, "dot"):
        col = _PagedCollection(VECTORS, "l2")
        col.configuration_json = {"hnsw": {"space": space}} if space else {}
        with pytest.raises(ValueError, match="distance space .* unknown"):
            hit_at_k.ExactCollection(col, embed)
