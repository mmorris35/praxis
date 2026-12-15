"""I2: NIST SP 800-171 Rev 3 (OSCAL) is labeled Rev 3 and keeps Rev 3's own ids
(03.01.01). CMMC Level 2 assesses Rev 2, loaded from NIST's PDFs with control_id
3.1.1 etc. into their own collection; the cmmc profile's exact-ID rule, given a
Rev 2 id, pins only Rev 2 chunks and never the Rev 3 control, and rebuilding
cmmc-guidelines with ingest_full never drops Rev 2."""

import json
import re

import yaml

from conftest import ROOT
from test_i1_pdf_ingest import A_PAGES, REGION, MemoryCollection, _ingest_fixtures, cmmc_chunking, write_pdf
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


EXAMPLE = ROOT / "examples" / "cmmc-buddy"


def _readme_pdf_targets():
    """{PDF file name: --collection} from the README's `praxis ingest pdf` commands."""
    text = (EXAMPLE / "README.md").read_text(encoding="utf-8").replace("\\\n", " ")
    return dict(re.findall(r"praxis ingest pdf (\S+\.pdf) --collection (\S+)", text))


class FakeClient:
    """Enough of a Chroma client for ingest_full.rebuild and the gateway."""

    def __init__(self):
        self.cols = {}

    def get_or_create(self, name):
        return self.cols.setdefault(name, MemoryCollection(name))

    def get_collection(self, name, embedding_function=None):
        return self.cols[name]

    def delete_collection(self, name):
        del self.cols[name]

    def create_collection(self, name, embedding_function=None):
        assert name not in self.cols
        return self.get_or_create(name)


R2_PAGES = [["3.1   ACCESS CONTROL", "3.1.1 Limit system access to authorized users, processes acting on behalf of",
             "authorized users, and devices (including other systems).", "DISCUSSION", "Access control policies."],
            ["APPENDIX A", "REFERENCES"]]


def test_i2_r1_ingest_full_rebuild_keeps_rev2(tmp_path, monkeypatch, configure):
    targets = _readme_pdf_targets()
    cfg = yaml.safe_load((ROOT / "verticals" / "cmmc" / "gateway.yaml").read_text(encoding="utf-8"))
    searched = [cfg["rag"]["collection"], *cfg["rag"].get("extra_collections", [])]
    assert set(targets) == {"NIST.SP.800-171r2.pdf", "NIST.SP.800-171a.pdf"}
    assert all(t in searched for t in targets.values()), (targets, searched)

    # Rev 2 + 171A loaded where the README says
    from core.ingest import pdf as ingest
    client = FakeClient()
    r2 = write_pdf(tmp_path / "NIST.SP.800-171r2.pdf", R2_PAGES)
    a = write_pdf(tmp_path / "NIST.SP.800-171a.pdf", A_PAGES)
    chunking = cmmc_chunking(tmp_path, monkeypatch, [{"document": r2.name, **REGION}, {"document": a.name, **REGION}])
    for f, label in ((r2, "800-171 Rev 2"), (a, "800-171A")):
        ingest.ingest_pdf(client.get_or_create(targets[f.name]), f, targets[f.name],
                          f"https://example.org/{f.name}", chunking, label)

    # then ingest_full rebuilds cmmc-guidelines from (fixture) catalogs
    mod = _ingest_full()
    structured = tmp_path / "structured"
    structured.mkdir()
    rev3 = json.loads((STRUCTURED / REV3).read_text(encoding="utf-8"))
    rev3["catalog"]["groups"] = [dict(rev3["catalog"]["groups"][0], controls=rev3["catalog"]["groups"][0]["controls"][:1])]
    (structured / REV3).write_text(json.dumps(rev3), encoding="utf-8")
    mod.rebuild(client, mod.load_chunks(structured))
    assert [c["control_id"] for c in client.cols["cmmc-guidelines"].chunks()] == ["03.01.01"]

    # the cmmc exact-ID rule applies to the Rev 2 collection (confirmed, not assumed)
    configure(cfg["domain"])
    import gateway.rag as rag
    for t in targets.values():
        assert rag._exact_id_rules(t, cfg["rag"]["collection"]), t

    monkeypatch.setattr(rag, "_load_config", lambda: {"rag": {**cfg["rag"], "top_k": 8}})
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: client.get_collection(name or cfg["rag"]["collection"]))
    monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
    out = rag.retrieve("What does 3.1.1 require?", top_k=8)
    assert sorted((c["source"], c["control_id"]) for c in out) == [("800-171 Rev 2", "3.1.1"), ("800-171A", "3.1.1")]
    assert all(c["exact"] for c in out)
