"""I2: NIST SP 800-171 Rev 3 (OSCAL) is labeled Rev 3 and keeps Rev 3's own ids
(03.01.01). CMMC Level 2 assesses Rev 2, loaded from NIST's PDFs with control_id
3.1.1 etc.; the cmmc profile's exact-ID rule, given a Rev 2 id, pins only Rev 2
chunks and never the Rev 3 control."""

import json

from conftest import ROOT
from test_i1_pdf_ingest import _ingest_fixtures
from test_n_followups import _ingest_full

STRUCTURED = ROOT / "examples" / "cmmc-buddy" / "data" / "structured"
REV3 = "800-171-rev3.json"


def _rev3_chunks():
    mod = _ingest_full()
    data = json.loads((STRUCTURED / REV3).read_text(encoding="utf-8"))
    info = {**mod.SOURCES[REV3], **mod.provenance(REV3, STRUCTURED / REV3)}
    return mod, mod.extract_controls(data, info)


def test_i2_rev3_chunk_is_labeled_rev3_with_its_own_id():
    mod, chunks = _rev3_chunks()
    (c,) = [c for c in chunks if c["control_title"] == "Account Management"]
    assert c["source"] == "800-171 Rev 3"
    assert c["control_id"] == "03.01.01"
    assert c["text"].startswith("Control 03.01.01: Account Management")
    meta = mod.metadata(c)
    assert (meta["source"], meta["control_id"], meta["section"]) == ("800-171 Rev 3", "03.01.01", "03.01.01")
    assert len(chunks) == 130 and not [c for c in chunks if c["control_id"] in ("3.1.1", "3.3.5")]

    # 800-53 keeps its source label and ids
    catalog = {"catalog": {"groups": [{"id": "ac", "title": "Access Control", "controls": [
        {"id": "ac-2", "title": "Account Management", "props": [{"name": "sort-id", "value": "ac-02"}],
         "parts": [{"prose": "Manage accounts."}]}]}]}}
    info = {**mod.SOURCES["800-53-rev5.json"], **mod.provenance("800-53-rev5.json", STRUCTURED / "800-53-rev5.json")}
    (c53,) = mod.extract_controls(catalog, info)
    assert (c53["source"], c53["control_id"]) == ("800-53", "AC-2")


def _collection_with_rev2_and_rev3(tmp_path, monkeypatch):
    col = _ingest_fixtures(tmp_path, monkeypatch)  # Rev 2 + 171A fixture PDFs
    mod, chunks = _rev3_chunks()
    for c in chunks:
        if c["control_id"] in ("03.01.01", "03.13.11"):
            col.add(ids=[c["id"]], documents=[c["text"]], metadatas=[mod.metadata(c)])
    return col


def _retrieve(col, monkeypatch, configure, question):
    configure("cmmc")
    import gateway.rag as rag

    monkeypatch.setattr(rag, "_load_config", lambda: {"rag": {"collection": "kb", "top_k": 8}})
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: col)
    monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
    return rag.retrieve(question, top_k=8)


def test_i2_rev2_question_never_pins_rev3(tmp_path, monkeypatch, configure):
    col = _collection_with_rev2_and_rev3(tmp_path, monkeypatch)
    out = _retrieve(col, monkeypatch, configure, "What does 3.1.1 require?")
    assert [(c["source"], c["control_id"]) for c in out] == [("171A", "3.1.1")]
    assert all(c["exact"] for c in out)

    out = _retrieve(col, monkeypatch, configure, "What does 3.13.11 require?")
    assert sorted((c["source"], c["control_id"]) for c in out) == [("171A", "3.13.11"), ("r2", "3.13.11")]

    # the Rev 3 control is in the collection, reachable by its own id
    out = _retrieve(col, monkeypatch, configure, "What does 03.01.01 require?")
    assert [(c["source"], c["control_id"]) for c in out] == [("800-171 Rev 3", "03.01.01")]
