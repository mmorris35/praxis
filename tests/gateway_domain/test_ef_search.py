"""HNSW ef_search: one value per vertical (gateway.yaml rag.ef_search). Ingest applies it to every collection the
vertical serves or writes and reads it back; the gateway only reads and names a mismatch (Bilby, ef key 1570290c)."""

import sys

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT))


def _store(tmp_path, names=("main", "kept", "docs")):
    import chromadb
    client = chromadb.PersistentClient(path=str(tmp_path / "chroma"))
    for n in names:
        client.create_collection(n)
    return str(tmp_path / "chroma"), client


def _ef(client, name):
    return ((client.get_collection(name).configuration_json or {}).get("hnsw") or {}).get("ef_search")


def test_apply_sets_and_reads_back_and_names_missing(tmp_path):
    from core.ingest.pdf import apply_search_config
    path, client = _store(tmp_path)
    lines = apply_search_config(path, ["main", "kept", "absent", "main"], 2000)
    assert lines == ["main: ef_search 2000", "kept: ef_search 2000", "absent: not in the store (nothing set)"]
    assert (_ef(client, "main"), _ef(client, "kept"), _ef(client, "docs")) == (2000, 2000, 100)
    assert "absent" not in {getattr(c, "name", c) for c in client.list_collections()}  # named, never created
    for bad in (0, -5, "2000", True, None):
        with pytest.raises(ValueError, match="rag.ef_search must be a whole number"):
            apply_search_config(path, ["main"], bad)


def test_apply_refuses_a_value_that_does_not_read_back(tmp_path, monkeypatch):
    """A store that accepts modify() but keeps the old value is refused, naming the collection."""
    import chromadb
    from core.ingest.pdf import apply_search_config
    path, client = _store(tmp_path, names=("main",))
    real = chromadb.PersistentClient

    class Stuck:
        def __init__(self, path):
            self._c = real(path=path)

        def list_collections(self):
            return self._c.list_collections()

        def get_collection(self, name):
            col = self._c.get_collection(name)
            col.modify = lambda **kw: None  # accepted, never stored
            return col

    monkeypatch.setattr(chromadb, "PersistentClient", Stuck)
    with pytest.raises(ValueError, match=r"read back wrong on: main: ef_search 100 \(wanted 2000\)"):
        apply_search_config(path, ["main"], 2000)


def test_ingest_applies_to_served_collections_it_never_writes(tmp_path, monkeypatch):
    """Condition 3: a served collection that no row writes (carried over) still gets the value."""
    from core.ingest import cli, sources
    path, client = _store(tmp_path)
    vdir = tmp_path / "repo" / "verticals" / "t"
    vdir.mkdir(parents=True)
    (vdir / "sources.tsv").write_text("name\turl\tlicence\ttype\tcollection\nr\thttps://example.org\tpublic\tdocs\tdocs\n")
    monkeypatch.setattr(sources, "ROOT", tmp_path / "repo")
    cfg = {"rag": {"collection": "main", "extra_collections": ["kept"], "ef_search": 1500}}
    cli._search_config("t", cfg, path, [])
    assert (_ef(client, "main"), _ef(client, "kept"), _ef(client, "docs")) == (1500, 1500, 1500)
    cli._search_config("t", {"rag": {"collection": "main"}}, path, [])  # no value set: nothing applied
    assert _ef(client, "main") == 1500


def _gateway_rag(path, ef, extra=("kept",)):
    import gateway.rag as rag
    cfg = {"domain": "default", "rag": {"collection": "main", "extra_collections": list(extra), "top_k": 4,
                                        "chroma_path": path, **({"ef_search": ef} if ef is not None else {})}}
    rag._config, rag._client, rag._collections = cfg, None, {}
    return rag


def test_gateway_names_every_mismatch_and_writes_nothing(tmp_path, configure):
    from core.ingest.pdf import apply_search_config
    configure("default", provider="anthropic")
    path, client = _store(tmp_path)
    apply_search_config(path, ["main"], 2000)
    rag = _gateway_rag(path, 2000, extra=("kept", "gone"))
    got = rag.search_config_mismatches()
    assert got == ["kept: ef_search 100, gateway.yaml says 2000", "gone: missing from the store"]
    assert _ef(client, "kept") == 100  # the gateway named it; it did not fix it
    assert _gateway_rag(path, None).search_config_mismatches() == []  # no value set: no requirement
    apply_search_config(path, ["kept"], 2000)
    assert _gateway_rag(path, 2000, extra=("kept",)).search_config_mismatches() == []
