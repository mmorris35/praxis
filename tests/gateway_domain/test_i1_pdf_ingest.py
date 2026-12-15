"""I1: PDF ingest. Every chunk records the official source URL with #page=N and
the file's sha256; a PDF without --source-url is refused. Inside the regions a
profile declares for a document, one chunk per requirement, across page breaks,
with control_id = exactly the requirement id; outside them, page chunks with no
control_id. The chunking data is the cmmc profile's (requirement_id), with
regions for the fixture documents."""

import hashlib
import json
import re
import sys

import pytest
import yaml

from conftest import ROOT

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ingest import pdf as ingest  # noqa: E402

URL = "https://example.org/pubs/doc.pdf"
FIXTURES = ROOT / "tests" / "gateway_domain" / "fixtures"


def write_pdf(path, pages: list[list[str]]):
    """A minimal PDF, one text line per entry, that pypdf extracts line by line."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    n = len(pages)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            ("<< /Type /Pages /Kids [%s] /Count %d >>"
             % (" ".join(f"{4 + 2 * i} 0 R" for i in range(n)), n)).encode(),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, lines in enumerate(pages):
        stream = ("BT /F1 10 Tf 12 TL 40 800 Td " + " ".join(f"({esc(l)}) Tj T*" for l in lines) + " ET").encode()
        objs.append(("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 3 0 R >> >> "
                     "/Contents %d 0 R >>" % (5 + 2 * i)).encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for k, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % k + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))
    return path


class MemoryCollection:
    """Enough of a Chroma collection for ingest and the exact-ID lookup."""

    def __init__(self, name="kb"):
        self.name, self.rows = name, {}

    def upsert(self, ids, documents, metadatas):
        for i, d, m in zip(ids, documents, metadatas):
            self.rows[i] = (d, m)

    add = upsert

    def delete(self, where):
        ((field, value),) = where.items()
        self.rows = {i: r for i, r in self.rows.items() if r[1].get(field) != value}

    def get(self, ids=None, where=None):
        keep = [(i, d, m) for i, (d, m) in self.rows.items()
                if (ids is None or i in ids) and all(m.get(k) == v for k, v in (where or {}).items())]
        return {"ids": [k[0] for k in keep], "documents": [k[1] for k in keep], "metadatas": [k[2] for k in keep]}

    def query(self, query_texts, n_results):
        return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

    def chunks(self):
        return [{"id": i, "text": d, **m} for i, (d, m) in self.rows.items()]


def cmmc_chunking(tmp_path, monkeypatch, regions):
    """The cmmc profile's chunking data, with regions for the fixture documents."""
    import gateway.domain as domain
    base = yaml.safe_load((domain.VERTICALS_DIR / "cmmc" / "domain.yaml").read_text())
    (tmp_path / "fixture.yaml").write_text(yaml.safe_dump({**base, "regions": regions}))
    with monkeypatch.context() as m:
        m.setattr(domain, "DOMAINS_DIR", tmp_path)
        return domain.load_domain("fixture")["chunking"]


HEADER = "SP 800-171 FIXTURE   CHAPTER THREE   PAGE"
R2_PAGES = [
    ["Introduction to the fixture.", "Requirement 3.1.8 is described in Chapter Three."],
    [f"{HEADER} 2", "3.1   ACCESS CONTROL", "3.1.7 Prevent non-privileged users from executing privileged functions.",
     "DISCUSSION", "Privileged functions include establishing system accounts.",
     "3.1.8 Limit unsuccessful logon", "attempts. DISCUSSION This requirement applies regardless of whether the"],
    [f"{HEADER} 3", "logon occurs via a local or network connection, alpha-tail.",
     "3.13.11 Employ FIPS-validated cryptography when used to protect the confidentiality of CUI."],
    ["APPENDIX A", "REFERENCES", "3.1.8 Limit unsuccessful logon attempts. (table row)"],
]
A_PAGES = [
    ["3.1   ACCESS CONTROL", "3.1.1 SECURITY REQUIREMENT", "Limit system access to authorized users.",
     "ASSESSMENT OBJECTIVE", "Determine if:", "3.1.1[a] authorized users are identified.",
     "3.1.1[b] processes acting on behalf of authorized users are identified."],
    ["171A FIXTURE   PAGE 2", "3.1.1[c] devices authorized to connect to the system are identified.",
     "POTENTIAL ASSESSMENT METHODS AND OBJECTS", "Examine: [SELECT FROM: Access control policy].",
     "3.13.11 SECURITY REQUIREMENT", "Employ FIPS-validated cryptography when used to protect the confidentiality of CUI.",
     "ASSESSMENT OBJECTIVE", "Determine if FIPS-validated cryptography is employed to protect the confidentiality of CUI.",
     "Examine: [SELECT FROM: cryptographic mechanisms and associated configuration documentation]."],
    ["APPENDIX A", "REFERENCES"],
]
REGION = {"start": r"^3\.1\s+ACCESS CONTROL\s*$", "end": r"^APPENDIX A\s*$"}


def _ingest_fixtures(tmp_path, monkeypatch):
    r2 = write_pdf(tmp_path / "r2.pdf", R2_PAGES)
    a = write_pdf(tmp_path / "171a.pdf", A_PAGES)
    sha_a = hashlib.sha256(a.read_bytes()).hexdigest()
    # one region named by file name, one by sha256
    chunking = cmmc_chunking(tmp_path, monkeypatch, [{"document": "r2.pdf", **REGION},
                                                     {"document": sha_a, **REGION}])
    col = MemoryCollection()
    ingest.ingest_pdf(col, r2, "kb", URL, chunking, "r2")
    ingest.ingest_pdf(col, a, "kb", "https://example.org/pubs/171a.pdf", chunking, "171A")
    return col


def test_i1_requirement_split_across_page_break_is_one_chunk(tmp_path, monkeypatch):
    col = _ingest_fixtures(tmp_path, monkeypatch)
    r2 = [c for c in col.chunks() if c["source"] == "r2"]
    hits = [c for c in r2 if c.get("control_id") == "3.1.8"]
    assert len(hits) == 1
    c = hits[0]
    assert c["text"].startswith("3.1.8 Limit unsuccessful logon")
    assert "regardless of whether the" in c["text"] and "alpha-tail." in c["text"]  # both halves
    assert f"{HEADER} 3" in c["text"]  # the running header stays, verbatim (N1)
    assert "3.13.11" not in c["text"]  # it ends where the next requirement starts
    assert (c["page"], c["end_page"], c["source_url"]) == (2, 3, f"{URL}#page=2")
    # the part of page 3 after the spanning chunk is a requirement too, not a page chunk
    assert [x["control_id"] for x in r2 if "control_id" in x] == ["3.1.7", "3.1.8", "3.13.11"]


def test_i1_every_chunk_records_source_url_with_page_and_sha256(tmp_path, monkeypatch):
    col = _ingest_fixtures(tmp_path, monkeypatch)
    shas = {n: hashlib.sha256((tmp_path / n).read_bytes()).hexdigest() for n in ("r2.pdf", "171a.pdf")}
    chunks = col.chunks()
    assert chunks
    for c in chunks:
        base = URL if c["file"] == "r2.pdf" else "https://example.org/pubs/171a.pdf"
        assert c["source_url"] == f"{base}#page={c['page']}"
        assert c["source_sha256"] == shas[c["file"]]
    # outside the region: page chunks without control_id (page 1 and the appendix page)
    pages = sorted((c["file"], c["page"]) for c in chunks if "control_id" not in c)
    assert pages == [("171a.pdf", 1), ("171a.pdf", 3), ("r2.pdf", 1), ("r2.pdf", 2), ("r2.pdf", 4)]
    # re-ingesting a file replaces its chunks
    before = len(col.rows)
    ingest.ingest_pdf(col, tmp_path / "r2.pdf", "kb", URL, None, "r2")
    r2 = [c for c in col.chunks() if c["file"] == "r2.pdf"]
    assert len(r2) == 4 and len(col.rows) == before - 6 + 4  # 3 requirement + 3 page chunks -> 4 pages


@pytest.mark.parametrize("bad", ["", "   ", None, "file:///tmp/doc.pdf", f"{URL}#page=3"])
def test_i1_refuses_pdf_without_source_url(tmp_path, bad):
    f = write_pdf(tmp_path / "doc.pdf", [["3.1.1 Limit system access."]])
    col = MemoryCollection()
    with pytest.raises(ValueError, match="source-url"):
        ingest.ingest_pdf(col, f, "kb", bad)
    assert col.rows == {}


def test_i1_cli_refuses_without_source_url(tmp_path, monkeypatch):
    from click.testing import CliRunner
    from core.ingest.cli import ingest as ingest_cli

    opened = []
    monkeypatch.setattr(ingest, "open_collection", lambda *a: opened.append(a))
    f = write_pdf(tmp_path / "doc.pdf", [["text"]])
    result = CliRunner().invoke(ingest_cli, ["pdf", str(f), "--collection", "kb"])
    assert result.exit_code != 0 and "--source-url" in result.output and opened == []


def test_i1_r1_appendix_table_stays_a_page_chunk(tmp_path, monkeypatch):
    """Real extracted r2 pages: Chapter Three states 3.1.1 and 3.1.2; Appendix D's
    mapping table repeats them. Only the Chapter Three text gets the control_id."""
    fixture = json.loads((FIXTURES / "r2_extracted_pages.json").read_text(encoding="utf-8"))
    pages = [p["text"] for p in fixture["pages"]]
    chunking = cmmc_chunking(tmp_path, monkeypatch,
                             [{"document": "NIST.SP.800-171r2.pdf", "start": r"^3\.1\s+ACCESS CONTROL\s*$",
                               "end": r"^APPENDIX A\s*$"}])
    chunks = ingest.chunk_pages(pages, chunking, "0" * 64, "NIST.SP.800-171r2.pdf")

    assert [(c["control_id"], c["page"]) for c in chunks if "control_id" in c] == [("3.1.1", 1), ("3.1.2", 1)]
    table = [c for c in chunks if c["page"] == 3]
    assert len(table) == 1 and "control_id" not in table[0]
    assert "3.1.1     Limit system access to" in table[0]["text"] and table[0]["text"] == pages[2]
    stated = next(c for c in chunks if c.get("control_id") == "3.1.1")
    assert stated["text"].startswith("3.1.1 Limit system access to authorized users")
    assert "requirement 3.1.2." in stated["text"] and "3.1.2 Limit" not in stated["text"]


def test_i1_r2_lookup_returns_r2_and_171a_chunks(tmp_path, monkeypatch, configure):
    """The default profile's exact-ID rule, unchanged, pins both documents'
    3.13.11 chunks; 171A's objectives stay inside their requirement's chunk."""
    col = _ingest_fixtures(tmp_path, monkeypatch)
    configure("default")
    import gateway.rag as rag

    monkeypatch.setattr(rag, "_load_config", lambda: {"rag": {"collection": "kb", "top_k": 4}})
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: col)
    monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])

    out = rag.retrieve("What does 3.13.11 require?", top_k=4)
    assert sorted((c["source"], c["control_id"]) for c in out) == [("171A", "3.13.11"), ("r2", "3.13.11")]
    assert all(c["exact"] for c in out)

    ids = [c["control_id"] for c in col.chunks() if "control_id" in c]
    assert all(re.fullmatch(r"\d+\.\d+\.\d+", i) for i in ids)
    (a311,) = [c for c in col.chunks() if c["source"] == "171A" and c.get("control_id") == "3.1.1"]
    for objective in ("3.1.1[a]", "3.1.1[b]", "3.1.1[c]", "Examine: [SELECT FROM: Access control policy]"):
        assert objective in a311["text"]


def test_i1_n2_long_requirement_is_kept_whole_and_truncated_by_the_budget(tmp_path, monkeypatch, configure):
    """Ingest never cuts a long requirement; #9's budget truncation does, at query time."""
    body = [f"line {i} of the discussion, words words words words words." for i in range(400)]
    pages = ["3.1   ACCESS CONTROL\n3.1.1 Limit system access.\n" + "\n".join(body[:200]),
             "\n".join(body[200:]) + "\n3.1.2 Limit transactions.\nAPPENDIX A"]
    chunking = cmmc_chunking(tmp_path, monkeypatch, [{"document": "long.pdf", **REGION}])
    (long_chunk,) = [c for c in ingest.chunk_pages(pages, chunking, "0" * 64, "long.pdf")
                     if c.get("control_id") == "3.1.1"]
    assert long_chunk["text"].endswith("line 399 of the discussion, words words words words words.")

    configure("default", provider="anthropic")
    from gateway import domain, llm
    from gateway.context import TRUNCATED, build_context
    budget = 200 + llm.count_tokens(domain.instruction()) + 300
    configure("default", provider="anthropic", max_tokens=200, max_context_tokens=budget)
    chunk = {"id": "c1", "text": long_chunk["text"], "source": "r2", "section": "3.1.1", "control_id": "3.1.1",
             "control_title": "", "source_url": f"{URL}#page=1", "exact": True}
    ctx, kept = build_context("What does 3.1.1 require?", [chunk])
    assert len(kept) == 1 and kept[0]["text"].endswith(TRUNCATED)
    assert kept[0]["text"].startswith("3.1.1 Limit system access.")


@pytest.mark.parametrize("extra, name", [
    ({"chunking": "sentences"}, "'page' or 'requirement'"),
    ({"chunking": "requirement", "regions": [{"document": "a.pdf", "pages": [1, 2]}]}, "requirement_id"),
    ({"chunking": "requirement", "requirement_id": "^(\\d+)(x) "}, "at most one group"),
    ({"chunking": "requirement", "requirement_id": "^(\\d+) "}, "regions"),
    ({"chunking": "requirement", "requirement_id": "^(\\d+) ", "regions": [{"document": "a.pdf"}]}, "start and end"),
    ({"chunking": "requirement", "requirement_id": "^(\\d+) ",
      "regions": [{"document": "a.pdf", "pages": [3, 1]}]}, "first <= last"),
    ({"requirement_id": "^(\\d+) "}, "chunking is not 'requirement'"),
])
def test_i1_bad_chunking_refused_by_name(tmp_path, monkeypatch, extra, name):
    import gateway.domain as domain
    base = yaml.safe_load((domain.DOMAINS_DIR / "default.yaml").read_text())
    (tmp_path / "broken.yaml").write_text(yaml.safe_dump({**base, **extra}))
    monkeypatch.setattr(domain, "DOMAINS_DIR", tmp_path)
    with pytest.raises(ValueError, match=re.escape(name)):
        domain.load_domain("broken")
