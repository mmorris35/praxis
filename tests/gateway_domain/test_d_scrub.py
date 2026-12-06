"""D1 / D3 / finding 7 and 10: the synthetic and unsourced data is gone, the
cmmc exact-ID rule can only pin real source chunks, wiki pages never enter the
index or the generator, and scrub_index.py removes such chunks from an old index."""

import importlib.util
import re
import sys

from conftest import ROOT

STRUCTURED = ROOT / "examples" / "cmmc-buddy" / "data" / "structured"
SYNTHETIC = re.compile(r"assessor_guidance|what_assessor_wants|assessor_tips|Automation Possible|Maps to 800-53")


def test_d1_only_source_catalogs_remain():
    assert sorted(p.name for p in STRUCTURED.iterdir()) == [
        "800-171-rev3.json", "800-53-rev5.json", "csf-2.0.json", "fedramp-high.json"]
    hits = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
            if p.is_file() and p.suffix in (".py", ".json", ".yaml", ".html")
            and not {".git", ".venv", "tests"} & set(p.relative_to(ROOT).parts)
            and SYNTHETIC.search(p.read_text(errors="ignore"))]
    assert hits == []


def test_d1_cmmc_exact_id_has_no_synthetic_id_lookup(configure):
    configure("cmmc")
    from gateway import domain
    for rule in domain.load_domain("cmmc")["exact_id"]:
        assert "id_pattern" not in rule
        assert rule["metadata_field"] == "control_id"


def test_d3_wiki_never_writes_the_index():
    writes = re.compile(r"\.(add|upsert)\(\s*(ids\s*=|$)|create_collection\(|\.delete\(\s*(ids|where)", re.M)
    for p in (ROOT / "core" / "wiki").glob("*.py"):
        m = writes.search(p.read_text())
        assert m is None, f"{p.name} writes to the index: {m.group(0)!r}"
    assert not (ROOT / "core" / "wiki" / "feedback.py").exists()


class _WikiAndSource:
    def count(self):
        return 2

    def get(self, limit, offset, include):
        if offset:
            return {"ids": [], "documents": [], "metadatas": []}
        return {"ids": ["800-53_AC-2", "wiki:account-management"],
                "documents": ["Account management text.", "WIKI-MARKER page"],
                "metadatas": [{"source": "800-53", "control_id": "AC-2"},
                              {"source": "wiki", "layer": "wiki-generated", "control_id": "account-management"}]}


def test_d3_generator_never_reads_wiki_chunks():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from core.wiki.generator import WikiGenerator
    from core.wiki.models import WikiConfig

    gen = WikiGenerator(WikiConfig(chroma_path="/nonexistent"))
    gen._collection = _WikiAndSource()
    assert [c["id"] for c in gen.extract_chunks()] == ["800-53_AC-2"]


def _scrub_module():
    path = ROOT / "examples" / "cmmc-buddy" / "ingest" / "scrub_index.py"
    spec = importlib.util.spec_from_file_location("scrub_index", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Col:
    def __init__(self, name, chunks):
        self.name, self.chunks = name, dict(chunks)

    def count(self):
        return len(self.chunks)

    def get(self, limit, offset, include):
        ids = list(self.chunks)[offset:offset + limit]
        return {"ids": ids, "metadatas": [self.chunks[i] for i in ids]}

    def delete(self, ids):
        for i in ids:
            del self.chunks[i]


class _Client:
    def __init__(self, cols):
        self.cols = {c.name: c for c in cols}

    def list_collections(self):
        return list(self.cols)

    def get_collection(self, name):
        return self.cols[name]


def test_scrub_removes_only_non_source_chunks():
    scrub = _scrub_module()
    kept = {"800-53_AC-2": {"source": "800-53"},
            "kb_1": {"source": "NIST", "file": "800-53-rev5.json"},
            "msgraph_user-list_0": {"source": "MS Graph API"}}
    doomed = {"CMMC_AC.L2-3.1.1": {"source": "CMMC-L2"},
              "kb_2": {"source": "NIST", "file": "cmmc-objectives-graph.json"},
              "kb_3": {"source": "NIST", "file": "800-171-to-800-53-mapping.json"},
              "msgraph_ps-new-mguser-ref_0": {"source": "MS Graph PowerShell"},
              "wiki:ac": {"source": "wiki"}}
    client = _Client([_Col("kb", {**kept, **doomed})])

    dry = scrub.scrub(client, dry_run=True)
    assert dry["kb"]["after"] == 8 and client.cols["kb"].count() == 8
    report = scrub.scrub(client)
    assert set(client.cols["kb"].chunks) == set(kept)
    assert report["kb"]["before"] == 8 and report["kb"]["after"] == 3
    assert sum(report["kb"]["removed"].values()) == 5


def test_retrieval_skips_a_deleted_chunk_without_text(configure, monkeypatch):
    import gateway.rag as rag  # loaded first, so configure() reaches its config
    configure("default")

    class Ghosty:
        def get(self, **kw):
            return {"ids": [], "documents": [], "metadatas": []}

        def query(self, query_texts, n_results):
            return {"ids": [["gone", "kept"]], "documents": [[None, "real text"]],
                    "metadatas": [[None, {"source": "s", "source_url": "https://example.org/k"}]],
                    "distances": [[0.1, 0.2]]}

    monkeypatch.setattr(rag, "_get_collection", lambda name=None: Ghosty())
    monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
    assert [c["id"] for c in rag.retrieve("anything")] == ["kept"]
