"""T8: exact-ID first. A control number in the question is looked up through the
domain's exact_id rules before semantic search, in EVERY collection a rule
applies to (not only the primary), and those chunks lead the results even when
the reranker scores them lowest. The patterns come from the profile, not code."""

import pytest

_EMPTY = {"documents": [], "ids": [], "metadatas": []}


class FakeCollection:
    """`controls` maps control_id -> chunk id held here; query() returns `semantic` ids."""

    def __init__(self, name, controls=None, semantic=(), log=None):
        self.name, self.controls, self.semantic = name, controls or {}, list(semantic)
        self.log = log if log is not None else []

    def get(self, ids=None, where=None):
        self.log.append((self.name, "ids" if ids is not None else "where", ids or where))
        if where is not None:
            ((field, ref),) = where.items()
            if field == "control_id" and ref in self.controls:
                cid = self.controls[ref]
                return {"documents": [f"text of {cid}"], "ids": [cid],
                        "metadatas": [{"source": self.name, "control_id": ref}]}
        return _EMPTY

    def query(self, query_texts, n_results):
        ids = self.semantic[:n_results]
        return {"ids": [ids], "documents": [[f"text of {i}" for i in ids]],
                "metadatas": [[{"source": self.name} for _ in ids]],
                "distances": [[0.2 + n / 100 for n in range(len(ids))]]}


def _run(rag, monkeypatch, cols, query, top_k, scores):
    cfg = {"collection": cols[0].name, "top_k": 12, "extra_collections": [c.name for c in cols[1:]]}
    by_name = {c.name: c for c in cols}
    monkeypatch.setattr(rag, "_load_config", lambda: {"rag": cfg})
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: by_name[name or cfg["collection"]])

    def fake_rerank(q, chunks, k):
        for c in chunks:
            c["score"] = scores.get(c["id"], 0.0)
        return sorted(chunks, key=lambda c: -c["score"])[:k]

    monkeypatch.setattr(rag, "_rerank", fake_rerank)
    return rag.retrieve(query, top_k=top_k)


def test_t8_exact_id_in_non_primary_collection(configure, monkeypatch):
    configure("default")
    import gateway.rag as rag

    cols = [FakeCollection("kb", semantic=["kb-a", "kb-b"]),
            FakeCollection("standards", controls={"3.13.11": "std-3.13.11"}, semantic=["std-x"])]
    # The reranker likes the semantic hits best and the exact chunk least.
    scores = {"kb-a": 9.0, "kb-b": 8.0, "std-x": 7.0, "std-3.13.11": -5.0}
    out = _run(rag, monkeypatch, cols, "What does control 3.13.11 require?", 2, scores)

    assert [c["id"] for c in out] == ["std-3.13.11", "kb-a"]
    assert out[0]["exact"] is True and out[0]["section"] == "3.13.11"


def test_t8_every_reference_every_collection(configure, monkeypatch):
    configure("default")
    import gateway.rag as rag

    log = []
    cols = [FakeCollection("kb", controls={"3.1.1": "kb-3.1.1"}, semantic=["kb-a"], log=log),
            FakeCollection("extra", controls={"AU-6": "ex-AU-6", "3.1.2": "ex-3.1.2"}, semantic=["ex-a"], log=log)]
    out = _run(rag, monkeypatch, cols, "How do 3.1.1 and 3.1.2 differ, and AU-6?", 3,
               {"kb-a": 5.0, "ex-a": 4.0})

    assert sorted(c["id"] for c in out) == ["ex-3.1.2", "ex-AU-6", "kb-3.1.1"]
    looked_up = {(name, ref["control_id"]) for name, kind, ref in log if kind == "where"}
    assert looked_up == {(n, r) for n in ("kb", "extra") for r in ("3.1.1", "3.1.2", "AU-6")}


def test_t8_patterns_come_from_the_profile(configure, monkeypatch):
    configure("default")
    import re
    import gateway.domain as domain
    import gateway.rag as rag

    profile = dict(domain.get_domain())
    profile["exact_id"] = [{"collection_match": ["@all"], "metadata_field": "control_id",
                            "ref_regexes": [re.compile(r"\bQ-\d+\b")]}]
    monkeypatch.setattr(domain, "_active", profile)
    cols = [FakeCollection("kb", controls={"Q-7": "kb-q7", "3.1.1": "kb-3.1.1"}, semantic=["kb-a"])]
    out = _run(rag, monkeypatch, cols, "Explain Q-7 and 3.1.1", 3, {"kb-a": 5.0})

    ids = [c["id"] for c in out]
    assert ids[0] == "kb-q7"
    assert "kb-3.1.1" not in ids  # the code itself knows no control-number format


def test_t8_no_rule_no_lookup(configure, monkeypatch):
    configure("default")
    import gateway.domain as domain
    import gateway.rag as rag

    monkeypatch.setattr(domain, "_active", {**domain.get_domain(), "exact_id": []})
    log = []
    cols = [FakeCollection("kb", controls={"3.1.1": "kb-3.1.1"}, semantic=["kb-a"], log=log)]
    out = _run(rag, monkeypatch, cols, "What is 3.1.1?", 3, {"kb-a": 1.0})
    assert [c["id"] for c in out] == ["kb-a"] and log == []


@pytest.mark.parametrize("rule, name", [
    ({"collection_match": ["@all"], "metadata_field": "control_id"}, "ref_patterns"),
    ({"collection_match": ["@all"], "ref_patterns": ["("], "metadata_field": "control_id"}, "regex"),
    ({"collection_match": ["@all"], "ref_patterns": ["x"]}, "id_pattern or metadata_field"),
    ({"ref_patterns": ["x"], "metadata_field": "control_id"}, "collection_match"),
])
def test_t8_bad_rule_refused_by_name(tmp_path, monkeypatch, rule, name):
    import yaml
    import gateway.domain as domain

    base = yaml.safe_load((domain.DOMAINS_DIR / "default.yaml").read_text())
    (tmp_path / "broken.yaml").write_text(yaml.safe_dump({**base, "exact_id": [rule]}))
    monkeypatch.setattr(domain, "DOMAINS_DIR", tmp_path)
    with pytest.raises(ValueError, match=name):
        domain.load_domain("broken")
