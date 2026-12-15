"""C2c: the `docs` source type. Clones are third-party content (Bilby W1, W2): pinned commit, right origin, every
listed path present, no symlink or submodule or file outside the clone ever read; fetch writes no symlinks."""

import os
import subprocess
import sys

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT))
from core.ingest import docs, guard, sources  # noqa: E402
from test_i1_pdf_ingest import MemoryCollection  # noqa: E402

BODY = "# Title\n\nSome documentation text that is long enough to be kept as a chunk.\n\n## Part\n\nMore text.\n"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def upstream(tmp_path):
    """A 'third-party' repo: docs/a.md, docs/sub/b.md, other/c.md, a symlink docs/link.md -> ../secret.md; 2 commits."""
    up = tmp_path / "up"
    (up / "docs" / "sub").mkdir(parents=True)
    (up / "other").mkdir()
    git(tmp_path, "init", "-q", "-b", "main", str(up))
    git(up, "config", "user.email", "t@example.org"); git(up, "config", "user.name", "t")
    git(up, "config", "uploadpack.allowAnySHA1InWant", "true"); git(up, "config", "uploadpack.allowFilter", "true")
    (up / "docs" / "a.md").write_text(BODY)
    (up / "docs" / "sub" / "b.md").write_text(BODY.replace("Title", "Sub"))
    (up / "docs" / "skip.txt").write_text(BODY)
    (up / "other" / "c.md").write_text(BODY)
    git(up, "add", "."); git(up, "commit", "-q", "-m", "one")
    first = git(up, "rev-parse", "HEAD")
    (up / "secret.md").write_text("PRIVATE KEY MATERIAL " * 10)
    os.symlink("../secret.md", up / "docs" / "link.md")
    git(up, "add", "."); git(up, "commit", "-q", "-m", "two")
    return up, first, git(up, "rev-parse", "HEAD")


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv(docs.CACHE_ENV, str(tmp_path / "cache"))
    return tmp_path / "cache"


def row(up, commit, **kw):
    return {"name": "d", "url": up.as_uri(), "licence": "public", "type": "docs", "commit": commit, "paths": "docs",
            **kw}


def test_c2c_fetch_and_chunks_at_the_pinned_commit(upstream, cache):
    up, first, _ = upstream
    r = row(up, first)
    clone = docs.fetch(r)
    assert git(clone, "rev-parse", "HEAD") == first and not (clone / "other").exists()  # sparse to the row's paths
    ids, texts, metas = docs.docs_chunks(r, docs.check(r))
    assert sorted({m["file"] for m in metas}) == ["docs/a.md", "docs/sub/b.md"]  # .md only, paths only
    assert ids[0] == "d_docs_a.md_0" and len(set(ids)) == len(ids)
    assert all(m["source_url"] == f"{up.as_uri()}/blob/{first}/{m['file']}" and m["source"] == "d" for m in metas)
    assert all(len(m["source_sha256"]) == 64 for m in metas)


def test_c2c_symlink_in_the_clone_refused_and_fetch_writes_none(upstream, cache):
    up, _, second = upstream
    r = row(up, second)
    clone = docs.fetch(r)
    assert not (clone / "docs" / "link.md").is_symlink()  # core.symlinks=false: never a live link on disk
    with pytest.raises(docs.DocsError, match=r"docs/link.md is a symlink in a third-party clone"):
        docs.docs_chunks(r, docs.check(r))


def test_c2c_tampered_file_that_resolves_outside_refused(upstream, cache, tmp_path):
    up, first, _ = upstream
    r = row(up, first)
    clone = docs.fetch(r)
    outside = tmp_path / "outside.md"
    outside.write_text("NOT FROM THE REPO " * 10)
    (clone / "docs" / "a.md").unlink()
    os.symlink(outside, clone / "docs" / "a.md")  # git still records a regular file; the disk says otherwise
    with pytest.raises(docs.DocsError, match=r"differs from the pinned commit"):
        docs.check(r)  # W1a catches it first
    with pytest.raises(docs.DocsError, match=r"docs/a.md is a symlink or resolves outside the clone"):
        docs.docs_chunks(r, clone)  # and the read refuses it on its own (defence in depth)


def test_c2c_edited_file_after_fetch_refused(upstream, cache):
    """W1a (Bilby): a file edited in the clone after fetch is never read under the commit's URL."""
    up, first, _ = upstream
    r = row(up, first)
    clone = docs.fetch(r)
    (clone / "docs" / "a.md").write_text(BODY + "\nINJECTED TEXT NOT IN THE COMMIT\n")
    with pytest.raises(docs.DocsError, match=r"differs from the pinned commit under its paths .*docs/a.md"):
        docs.check(r)
    docs.fetch(r)  # a re-fetch restores the commit's files
    ids, texts, _ = docs.docs_chunks(r, docs.check(r))
    assert not any("INJECTED" in t for t in texts)


@pytest.mark.parametrize("name", ["..", ".", "", ".hidden", "a/b", "../escape", "a\\b", "d\n"])
def test_c2c_row_name_that_could_leave_or_share_the_cache_refused(upstream, cache, name):
    """W1b (Bilby): a docs row's name is its clone folder, used as is; anything that could leave the cache or be
    rewritten into another row's folder is refused before git runs."""
    up, first, _ = upstream
    with pytest.raises(docs.DocsError, match="a docs row's name must be"):
        docs.fetch({**row(up, first), "name": name})
    assert not (cache.parent / ".git").exists()  # nothing was initialised beside or above the cache
    assert {p.name for p in cache.parent.iterdir()} <= {"cache", "up"}


@pytest.mark.parametrize("paths", ["do*", "docs,ot?er", "[d]ocs", ":(glob)docs"])
def test_c2c_glob_paths_refused(upstream, cache, paths):
    """N1: paths are literal folders; a glob or pathspec character is refused (fetch and check)."""
    up, first, _ = upstream
    with pytest.raises(docs.DocsError, match="literal folders"):
        docs.fetch(row(up, first, paths=paths))
    with pytest.raises(docs.DocsError, match="literal folders"):
        docs.check(row(up, first, paths=paths))


def test_c2c_wrong_commit_refused(upstream, cache):
    up, first, second = upstream
    docs.fetch(row(up, first))
    with pytest.raises(docs.DocsError, match=r"is at .*, the row pins"):
        docs.check(row(up, second))


def test_c2c_missing_listed_path_refused(upstream, cache):
    up, first, _ = upstream
    docs.fetch(row(up, first))
    with pytest.raises(docs.DocsError, match=r"lacks nowhere"):
        docs.check(row(up, first, paths="docs,nowhere"))


def test_c2c_other_origin_refused(upstream, cache, tmp_path):
    up, first, _ = upstream
    docs.fetch(row(up, first))
    with pytest.raises(docs.DocsError, match="comes from"):
        docs.check(row(up, first, url=(tmp_path / "elsewhere").as_uri()))


@pytest.mark.parametrize("bad, err", [({"commit": "main"}, "full 40-hex sha"), ({"paths": ""}, "needs `paths`"),
                                      ({"paths": "../up"}, "needs `paths`"), ({"chunk_max": "big"}, "whole number")])
def test_c2c_row_values_refused(upstream, cache, bad, err):
    """One validation for fetch and check (N2): a bad row is refused by both, and fetch runs no git for it."""
    up, first, _ = upstream
    with pytest.raises(docs.DocsError, match=err):
        docs.check({**row(up, first), **bad})
    with pytest.raises(docs.DocsError, match=err):
        docs.fetch({**row(up, first), **bad})
    assert not (cache / "d").exists()


def test_c2c_no_clone_refused_by_name_through_plan(upstream, cache, tmp_path, monkeypatch):
    up, first, _ = upstream
    vdir = tmp_path / "repo" / "verticals" / "t"
    vdir.mkdir(parents=True)
    (vdir / "gateway.yaml").write_text("domain: t\nrag: {collection: kb, chroma_path: ./x}\n")
    (vdir / "sources.tsv").write_text("name\turl\tlicence\ttype\tcommit\tpaths\n"
                                      f"d\t{up.as_uri()}\tpublic\tdocs\t{first}\tdocs\n")
    monkeypatch.setattr(sources, "ROOT", tmp_path / "repo")
    with pytest.raises(sources.SourceError, match=r"source 'd': no clone .* `praxis ingest fetch`"):
        sources.plan("t")
    assert [r["name"] for r in sources.fetch_rows("t")] == ["d"]
    docs.fetch(sources.fetch_rows("t")[0])
    assert [r["name"] for r, _ in sources.plan("t")] == ["d"]


def test_c2c_writer_refuses_repeated_ids():
    col = MemoryCollection()
    meta = {"source": "d", "source_url": "https://example.org/d"}
    with pytest.raises(ValueError, match=r"repeat within one write.*'x'"):
        guard.replace_chunks(col, "d", ["x", "y", "x"], ["1", "2", "3"], [meta] * 3)
    assert col.rows == {}
