#!/usr/bin/env python3
"""Remove from an existing index every chunk that is not quoted from a source.

Indexes built before the suggestion scrub can hold text that was hand-written,
synthetic or model-generated but stored as if it were a source. This deletes
those chunks and prints the counts removed per collection and source label:

- chunks ingested from the synthetic or unsourced files deleted from
  data/structured (metadata `file`);
- the synthetic CMMC objective chunks (ids "CMMC_<objective>");
- the hand-written PowerShell "reference" docs (ids "msgraph_<slug>_<n>");
- wiki pages written back into the index (core.gateway.rag.is_wiki_chunk).

    python examples/cmmc-buddy/ingest/scrub_index.py --chroma PATH [--dry-run]

Chunks that stay but were indexed before source_url existed are not changed;
re-run the ingest scripts to give them a source_url.
"""

import argparse
import sys
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from core.gateway.rag import is_wiki_chunk

# Files deleted from data/structured: no recorded origin, or hand-built.
UNSOURCED_FILES = {
    "cmmc-objectives-graph.json",
    "cmmc-v2.json",
    "graph-endpoints.json",
    "800-171-to-800-53-mapping.json",
}
SYNTHETIC_ID_PREFIXES = ("CMMC_",)
# Slugs of the hand-written PowerShell docs once in core/ingest/ingest_msgraph.py.
CURATED_SLUGS = (
    "ps-connect-mggraph-ref", "ps-get-mguser-ref", "ps-get-mggroup-ref", "ps-new-mguser-ref",
    "ps-update-mguser-ref", "ps-common-patterns", "ps-mail-ref",
)


def why_removed(chunk_id: str, meta: dict) -> str:
    """The reason this chunk is not a source, or "" to keep it."""
    meta = meta or {}
    if meta.get("file") in UNSOURCED_FILES:
        return f"file {meta['file']}"
    if chunk_id.startswith(SYNTHETIC_ID_PREFIXES):
        return "synthetic CMMC objective"
    if any(chunk_id.startswith(f"msgraph_{slug}_") for slug in CURATED_SLUGS):
        return "hand-written PowerShell reference"
    if is_wiki_chunk(chunk_id, meta):
        return "wiki page"
    return ""


@contextmanager
def _hnsw_synced_per_write(client, name):
    """The collection, set to persist its vector index on every write; restored after.

    With Chroma's default sync_threshold (1000), fewer deletes than that stay
    in memory only: the next process still finds the deleted vectors and
    query() returns their ids with no document. The setting takes effect on a
    collection fetched after the change, so the collection is fetched again."""
    hnsw = (getattr(client.get_collection(name), "configuration_json", None) or {}).get("hnsw")
    if not hnsw:
        yield client.get_collection(name)
        return
    client.get_collection(name).modify(configuration={"hnsw": {"sync_threshold": 2, "batch_size": 2}})
    try:
        yield client.get_collection(name)
    finally:
        client.get_collection(name).modify(configuration={"hnsw": {
            "sync_threshold": hnsw.get("sync_threshold", 1000), "batch_size": hnsw.get("batch_size", 100)}})


def scrub(client, dry_run: bool = False, page: int = 5000) -> dict:
    """Delete non-source chunks from every collection. Returns
    {collection: {"before": n, "after": n, "removed": Counter((source, reason) -> n)}}."""
    report = {}
    for col in client.list_collections():
        name = col if isinstance(col, str) else col.name
        collection = client.get_collection(name)
        before = collection.count()
        doomed, removed = [], Counter()
        for offset in range(0, before, page):
            got = collection.get(limit=page, offset=offset, include=["metadatas"])
            for chunk_id, meta in zip(got["ids"], got["metadatas"]):
                reason = why_removed(chunk_id, meta)
                if reason:
                    doomed.append(chunk_id)
                    removed[((meta or {}).get("source", ""), reason)] += 1
        if doomed and not dry_run:
            with _hnsw_synced_per_write(client, name) as writable:
                for i in range(0, len(doomed), page):
                    writable.delete(ids=doomed[i:i + page])
        report[name] = {"before": before, "after": before - (0 if dry_run else len(doomed)),
                        "removed": removed}
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--chroma", required=True, help="Path of the Chroma index to scrub.")
    ap.add_argument("--dry-run", action="store_true", help="Count only; delete nothing.")
    args = ap.parse_args()

    import chromadb
    report = scrub(chromadb.PersistentClient(path=args.chroma), dry_run=args.dry_run)
    total = 0
    for name, r in sorted(report.items()):
        print(f"{name}: {r['before']} -> {r['after']}")
        for (source, reason), n in sorted(r["removed"].items()):
            print(f"    removed {n:5d}  source={source!r}  ({reason})")
            total += n
    print(f"{'would remove' if args.dry_run else 'removed'} {total} chunks")


if __name__ == "__main__":
    main()
