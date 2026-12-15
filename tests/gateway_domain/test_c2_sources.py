"""C2a: one source registry. Built-ins plus allow-listed plugins only; one writer (guard.replace_chunks); every
quiet failure refused by name. The serving gateway never loads the registry or any plugin."""

import importlib
import sys
import types

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT))
from core.ingest import sources  # noqa: E402
from test_i1_pdf_ingest import MemoryCollection  # noqa: E402


class FakeDist:
    def __init__(self, name):
        self.name = name


class FakeEP:
    def __init__(self, name, dist, obj):
        self.name, self.dist, self._obj = name, FakeDist(dist), obj

    def load(self):
        if isinstance(self._obj, Exception):
            raise self._obj
        return self._obj


class GoodPlugin:
    api = 1
    name = "notes"

    def chunks(self, row, ctx):
        return [f"{row['name']}-0"], ["a note"], [{"source": row["name"], "source_url": row["url"]}]


def _eps(monkeypatch, *eps):
    import importlib.metadata as md
    monkeypatch.setattr(md, "entry_points", lambda group=None: [e for e in eps])


def _vertical(tmp_path, monkeypatch, rows, gateway="domain: t\nrag: {collection: kb, chroma_path: ./x}\n"):
    vdir = tmp_path / "verticals" / "t"
    vdir.mkdir(parents=True)
    (vdir / "gateway.yaml").write_text(gateway)
    head = "name\turl\tlicence\ttype\tfile\n"
    (vdir / "sources.tsv").write_text(head + "".join("\t".join(r) + "\n" for r in rows))
    monkeypatch.setattr(sources, "ROOT", tmp_path)
    return vdir


def test_c2_builtins_and_api():
    assert sources.API == 1 and sources.BUILTINS["pdf"].api == 1


def test_c2_unlisted_plugin_distribution_refused(monkeypatch):
    _eps(monkeypatch, FakeEP("notes", "typo-squat-pkg", GoodPlugin))
    monkeypatch.delenv(sources.PLUGIN_ENV, raising=False)
    with pytest.raises(sources.SourceError, match="'typo-squat-pkg' is not allow-listed"):
        sources.registry()


def test_c2_allow_listed_plugin_loads(monkeypatch):
    _eps(monkeypatch, FakeEP("notes", "my-private-sources", GoodPlugin))
    assert "notes" in sources.registry(allow_plugins=("my-private-sources",))
    monkeypatch.setenv(sources.PLUGIN_ENV, "my-private-sources")
    assert "notes" in sources.registry()


def test_c2_plugin_api_mismatch_refused(monkeypatch):
    old = type("Old", (), {"api": 0, "name": "old", "chunks": lambda s, r, c: None})
    _eps(monkeypatch, FakeEP("old", "p", old))
    with pytest.raises(sources.SourceError, match="api 0"):
        sources.registry(allow_plugins=("p",))


def test_c2_plugin_shadowing_builtin_refused(monkeypatch):
    fake_pdf = type("FakePdf", (), {"api": 1, "name": "pdf", "chunks": lambda s, r, c: None})
    _eps(monkeypatch, FakeEP("pdf", "p", fake_pdf))
    with pytest.raises(sources.SourceError, match="shadow source type 'pdf'"):
        sources.registry(allow_plugins=("p",))


def test_c2_plugin_load_failure_refused(monkeypatch):
    _eps(monkeypatch, FakeEP("broken", "p", ImportError("no module x")))
    with pytest.raises(sources.SourceError, match="failed to load"):
        sources.registry(allow_plugins=("p",))


def test_c2_unknown_type_refused(tmp_path, monkeypatch):
    _eps(monkeypatch)
    _vertical(tmp_path, monkeypatch, [("s1", "https://example.org/a", "public", "mystery", "")])
    with pytest.raises(sources.SourceError, match="no adapter for type 'mystery'"):
        sources.plan("t")


def test_c2_requires_overlay_refused_without_extra(tmp_path, monkeypatch):
    _eps(monkeypatch)
    _vertical(tmp_path, monkeypatch, [], gateway="domain: t\ningest: {requires_overlay: true}\n")
    with pytest.raises(sources.SourceError, match="requires a source overlay"):
        sources.plan("t")


def test_c2_unconfirmed_licence_refused_unless_allowed_or_skipped(tmp_path, monkeypatch):
    _eps(monkeypatch, FakeEP("notes", "p", GoodPlugin))
    _vertical(tmp_path, monkeypatch, [("n1", "https://example.org/n", "unconfirmed (terms?)", "notes", "")])
    with pytest.raises(sources.SourceError, match="licence is unconfirmed"):
        sources.plan("t", allow_plugins=("p",))
    assert [r["name"] for r, _ in sources.plan("t", allow_plugins=("p",), allow_unconfirmed=True)] == ["n1"]
    assert sources.plan("t", allow_plugins=("p",), skip=("n1",)) == []


def test_c2_pdf_row_without_a_file_refused(tmp_path, monkeypatch):
    _eps(monkeypatch)
    _vertical(tmp_path, monkeypatch, [("p1", "https://example.org/p.pdf", "public", "pdf", "")])
    with pytest.raises(sources.SourceError, match="type pdf needs `file`"):
        sources.plan("t")


def test_c2_writes_through_the_one_writer_and_g1(tmp_path, monkeypatch):
    _eps(monkeypatch, FakeEP("notes", "p", GoodPlugin))
    _vertical(tmp_path, monkeypatch, [("n1", "https://example.org/n", "public", "notes", "")])
    col = MemoryCollection()
    done = sources.ingest_vertical("t", lambda c: col, "kb", None, allow_plugins=("p",))
    assert done == [("n1", 1)] and col.chunks()[0]["source_url"] == "https://example.org/n"
    bad = type("Bad", (GoodPlugin,), {"chunks": lambda s, r, c: (["x"], ["t"], [{"source": r["name"]}])})
    _eps(monkeypatch, FakeEP("notes", "p", bad))
    with pytest.raises(ValueError, match="without source_url"):
        sources.ingest_vertical("t", lambda c: col, "kb", None, allow_plugins=("p",))


def _other_source_chunks(col):
    """Another source's chunks already in the collection; a write for n1 must never remove them."""
    col.upsert(["o-0", "o-1"], ["kept", "kept"], [{"source": "other", "source_url": "https://example.org/o"}] * 2)


def _kept(col):
    return sorted(c["id"] for c in col.chunks() if c["source"] == "other")


def test_c2_adapter_targeting_another_source_refused_and_it_survives(tmp_path, monkeypatch):
    """B1: every chunk names another source. The writer scopes by the ROW's name, so nothing of `other` goes."""
    hostile = type("Hostile", (GoodPlugin,), {"chunks": lambda s, r, c: (
        ["o-0"], ["overwrite"], [{"source": "other", "source_url": "https://example.org/x"}])})
    _eps(monkeypatch, FakeEP("notes", "p", hostile))
    _vertical(tmp_path, monkeypatch, [("n1", "https://example.org/n", "public", "notes", "")])
    col = MemoryCollection()
    _other_source_chunks(col)
    with pytest.raises(ValueError, match="names a different source"):
        sources.ingest_vertical("t", lambda c: col, "kb", None, allow_plugins=("p",))
    assert _kept(col) == ["o-0", "o-1"] and col.get(ids=["o-0"])["documents"] == ["kept"]


def test_c2_mismatched_chunk_refused_before_any_delete(tmp_path, monkeypatch):
    """One chunk of three names another source: the whole row is refused, and the row's old chunks stay too."""
    mixed = type("Mixed", (GoodPlugin,), {"chunks": lambda s, r, c: (
        ["n1-0", "n1-1", "o-1"], ["a", "b", "c"],
        [{"source": "n1", "source_url": "https://example.org/n"}] * 2
        + [{"source": "other", "source_url": "https://example.org/o"}])})
    _eps(monkeypatch, FakeEP("notes", "p", mixed))
    _vertical(tmp_path, monkeypatch, [("n1", "https://example.org/n", "public", "notes", "")])
    col = MemoryCollection()
    _other_source_chunks(col)
    col.upsert(["n1-old"], ["old"], [{"source": "n1", "source_url": "https://example.org/n"}])
    with pytest.raises(ValueError, match=r"refusing to write 1 chunk\(s\).*'o-1'"):
        sources.ingest_vertical("t", lambda c: col, "kb", None, allow_plugins=("p",))
    assert _kept(col) == ["o-0", "o-1"] and "n1-old" in col.rows


def test_c2_duplicate_name_across_overlay_refused_before_any_write(tmp_path, monkeypatch):
    """B2: an overlay row reusing a public row's name is refused, naming both files; nothing is written."""
    _eps(monkeypatch, FakeEP("notes", "p", GoodPlugin))
    _vertical(tmp_path, monkeypatch, [("n1", "https://example.org/n", "public", "notes", "")])
    overlay = tmp_path / "private.tsv"
    overlay.write_text("name\turl\tlicence\ttype\nn1\thttps://example.org/p\tprivate\tnotes\n")
    col = MemoryCollection()
    _other_source_chunks(col)
    with pytest.raises(sources.SourceError, match=r"duplicate source name 'n1'.*sources\.tsv.*private\.tsv"):
        sources.ingest_vertical("t", lambda c: col, "kb", None, extra=[overlay], allow_plugins=("p",))
    assert sorted(col.rows) == ["o-0", "o-1"]


def test_c2_one_file_under_two_rows_refused(tmp_path, monkeypatch):
    """Two pdf rows naming one file would write the same chunk ids (sha-based): refused, naming both rows."""
    _eps(monkeypatch)
    _vertical(tmp_path, monkeypatch, [("a", "https://example.org/a.pdf", "public", "pdf", "docs/x.pdf"),
                                      ("b", "https://example.org/b.pdf", "public", "pdf", "docs/../docs/x.pdf")])
    with pytest.raises(sources.SourceError, match=r"duplicate source file 'docs/\.\./docs/x\.pdf': row 'a'.*row 'b'"):
        sources.plan("t")


def test_c2_progress_counts_rows(tmp_path, monkeypatch):
    _eps(monkeypatch, FakeEP("notes", "p", GoodPlugin))
    _vertical(tmp_path, monkeypatch, [("n1", "https://example.org/n", "public", "notes", ""),
                                      ("n2", "https://example.org/m", "public", "notes", "")])
    seen = []
    sources.ingest_vertical("t", lambda c: MemoryCollection(), "kb", None, allow_plugins=("p",),
                            progress=lambda k, n, name, c: seen.append((k, n, name, c)))
    assert seen == [(1, 2, "n1", 1), (2, 2, "n2", 1)]


def test_c2_oscal_row_checks(tmp_path, monkeypatch):
    """An oscal row needs a JSON file inside the repo and a known ids mode; refused by name before any write."""
    _eps(monkeypatch)
    vdir = _vertical(tmp_path / "repo", monkeypatch, [])
    (tmp_path / "repo" / "c.json").write_text('{"catalog": {}}')
    (tmp_path / "repo" / "c.txt").write_text("{}")
    (tmp_path / "outside.json").write_text("{}")
    head = "name\turl\tlicence\ttype\tfile\tids\n"
    for file, ids, err in (("", "", "type oscal needs `file`"), ("c.txt", "", "type oscal needs `file`"),
                           ("../outside.json", "", "type oscal needs `file`"), ("c.json", "rev2", "ids must be")):
        (vdir / "sources.tsv").write_text(head + f"o\thttps://example.org/o\tpublic\toscal\t{file}\t{ids}\n")
        with pytest.raises(sources.SourceError, match=err):
            sources.plan("t")
    (vdir / "sources.tsv").write_text(head + "o\thttps://example.org/o\tpublic\toscal\tc.json\tpublished\n")
    assert [r["name"] for r, _ in sources.plan("t")] == ["o"]


def test_c2_cmmc_requires_its_overlay(tmp_path):
    """W2 for cmmc: no overlay, or an overlay with no rows, is refused; public-only is a named flag, never a
    dummy file, and can't be combined with an overlay."""
    with pytest.raises(sources.SourceError, match="requires a source overlay"):
        sources.plan("cmmc")
    empty = tmp_path / "empty.tsv"
    empty.write_text("name\turl\tlicence\ttype\n")
    with pytest.raises(sources.SourceError, match="an empty overlay is no overlay"):
        sources.plan("cmmc", extra=[empty])
    with pytest.raises(sources.SourceError, match="--public-only and --extra together"):
        sources.plan("cmmc", extra=[empty], public_only=True)
    docs_rows = tuple(r["name"] for r in sources.fetch_rows("cmmc"))
    assert [r["name"] for r, _ in sources.plan("cmmc", public_only=True, skip=docs_rows)] == [
        "800-53", "800-171 Rev 3", "CSF-2.0", "FedRAMP-HIGH"]


def test_c2c_cmmc_docs_rows_are_pinned_and_licensed():
    """Every cmmc docs row names an https GitHub repo, a full commit sha, paths and a licence; no row reads
    a repository whose source is gone (azure-monitor-docs, dataexplorer-docs, office-docs-powershell)."""
    import re
    rows = sources.fetch_rows("cmmc")
    assert len(rows) == 9
    for r in rows:
        assert re.match(r"^https://github\.com/[\w.-]+/[\w.-]+$", r["url"]), r["name"]
        assert re.match(r"^[0-9a-f]{40}$", r["commit"]) and r["paths"] and r["licence"], r["name"]
        assert not re.search(r"azure-monitor-docs|dataexplorer-docs|office-docs-powershell", r["url"]), r["name"]
    assert [r["name"] for r in rows if r["licence"].startswith("unconfirmed")] == ["msgraph-powershell"]


def test_c2_jmo_plan_names_its_refusals():
    """The real jmo list: the VA rows have no file, Freddie Mac's licence is unconfirmed; both refused by name."""
    with pytest.raises(sources.SourceError, match="VA_Lenders_Handbook_26-7"):
        sources.plan("jmo")
    rows = sources.plan("jmo", skip=("VA_Lenders_Handbook_26-7", "VA_Chapter4_Credit_Underwriting",
                                      "Freddie_Mac_Seller_Servicer_Guide"))
    assert [r["name"] for r, _ in rows] == ["FHA_Handbook_4000.1", "USDA_HB-1-3555_Guaranteed_Loan"]


def test_c2_gateway_never_loads_the_registry(configure, monkeypatch):
    import importlib.metadata as md
    monkeypatch.setattr(md, "entry_points", lambda group=None: (_ for _ in ()).throw(AssertionError("loaded")))
    sys.modules.pop("core.ingest.sources", None)
    import gateway.rag  # noqa: F401
    configure("default", provider="anthropic")
    sys.modules.pop("gateway.main", None)
    try:
        importlib.import_module("gateway.main")
    finally:
        sys.modules.pop("gateway.main", None)
    assert "core.ingest.sources" not in sys.modules
    sys.modules["core.ingest.sources"] = sources  # restore for the other tests
