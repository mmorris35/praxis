"""G1: the index refuses any chunk without source_url. No exceptions.

Every write to a collection goes through core.ingest.guard.add_chunks, which
refuses the whole batch, before writing anything, if one chunk does not record
where its text came from."""

import re

import pytest

from conftest import ROOT


class FakeCollection:
    def __init__(self):
        self.added, self.upserted = [], []

    def add(self, ids, documents, metadatas):
        self.added.extend(zip(ids, documents, metadatas))

    def upsert(self, ids, documents, metadatas):
        self.upserted.extend(zip(ids, documents, metadatas))


def _guard():
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from core.ingest import guard
    return guard


@pytest.mark.parametrize("bad", [{}, {"source_url": ""}, {"source_url": "   "}, {"source_url": None}, None])
def test_g1_refuses_chunk_without_source_url(bad):
    guard = _guard()
    col = FakeCollection()
    good = {"source": "s", "source_url": "https://example.org/a"}
    with pytest.raises(ValueError, match="source_url"):
        guard.add_chunks(col, ["a", "b"], ["text a", "text b"], [good, bad])
    with pytest.raises(ValueError, match="source_url"):
        guard.add_chunks(col, ["b"], ["text b"], [bad], upsert=True)
    assert col.added == [] and col.upserted == []  # nothing of the batch was written


def test_g1_twin_accepts_chunks_with_source_url():
    guard = _guard()
    col = FakeCollection()
    metas = [{"source": "s", "source_url": "https://example.org/a"},
             {"source": "s", "source_url": "file:///srv/docs/b.md"}]
    assert guard.add_chunks(col, ["a", "b"], ["text a", "text b"], metas) == 2
    assert guard.add_chunks(col, ["c"], ["text c"], metas[:1], upsert=True) == 1
    assert [i for i, _, _ in col.added] == ["a", "b"] and [i for i, _, _ in col.upserted] == ["c"]


def test_g1_local_file_url(tmp_path):
    guard = _guard()
    f = tmp_path / "notes.md"
    f.write_text("hello")
    assert guard.file_source_url(f) == f.resolve().as_uri()


# A direct write: `<collection>.add(` / `.upsert(` opening a call with ids=.
WRITE = re.compile(r"\.(add|upsert)\(\s*(ids\s*=|$)", re.M)


def _python_sources():
    skip = {".git", ".venv", "venv", "tests", "__pycache__"}
    for path in sorted(ROOT.rglob("*.py")):
        if not skip & set(path.relative_to(ROOT).parts):
            yield path


def test_g1_every_index_write_goes_through_the_guard():
    direct = [str(p.relative_to(ROOT)) for p in _python_sources()
              if p.relative_to(ROOT).as_posix() != "core/ingest/guard.py" and WRITE.search(p.read_text())]
    assert direct == [], f"index writes that bypass core.ingest.guard.add_chunks: {direct}"
    writers = [p for p in _python_sources()
               if re.search(r"create_collection\(|get_or_create_collection\(", p.read_text())]
    assert writers, "found no ingest code to check"
    for p in writers:
        assert "add_chunks" in p.read_text(), f"{p.relative_to(ROOT)} creates a collection but never calls add_chunks"


def test_g1_twin_write_detector_sees_a_direct_write():
    assert WRITE.search("        collection.add(\n            ids=ids,\n")
    assert WRITE.search("col.upsert(ids=[1], documents=['x'], metadatas=[{}])")
    assert not WRITE.search("seen.add(c['id'])")
