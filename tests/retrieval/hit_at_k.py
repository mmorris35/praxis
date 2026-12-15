#!/usr/bin/env python3
"""Report retrieval hit@k for verticals/cmmc/cases.yaml (default; --cases for another vertical) against a Chroma store.

Runs the gateway's own rag.retrieve() (same embedding model, reranker and
exact-ID rules as the gateway) with a config built from the arguments, so the
number measures the code in this checkout against the given index.

    python tests/retrieval/hit_at_k.py --chroma /path/to/chroma \\
        --primary <collection> [--extra a,b,c] [--domain default] [--k 4]

--extra defaults to every other collection in the store. Chroma may write to
the store when it opens it, so point --chroma at a copy of a live index.
Exit status is 0 whatever the score; this is a measurement, not a gate.

--exact replaces each collection's approximate (HNSW) search with a brute-force
search over its stored vectors, in the collection's own distance space. Use it
for parity reads: identical builds of one index can rank a borderline document
37th or 1st (XOS C2c), while the exact read is the same every time.
"""

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CASES = Path(__file__).resolve().parents[2] / "verticals" / "cmmc" / "cases.yaml"  # the cmmc vertical's set


def load_cases(path: Path = CASES) -> tuple[int, list[dict]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data["k"], data["cases"]


def matches(chunk: dict, want: dict) -> bool:
    return all(chunk.get(key) == value for key, value in want.items())


def is_hit(chunks: list[dict], expect: list[dict]) -> bool:
    """Every expect entry has at least one `any` alternative matching some chunk."""
    return all(any(matches(c, alt) for alt in entry["any"] for c in chunks) for entry in expect)


def label(chunk: dict) -> str:
    if chunk.get("section"):
        return f"{chunk.get('source', '')} {chunk['section']}"
    return chunk.get("id", "")


class ExactCollection:
    """A Chroma collection whose query() is brute force over its stored vectors (same space, same embedding
    function); every other call goes to the collection itself."""

    def __init__(self, col, embed):
        import numpy as np
        self._col, self._embed, self._np = col, embed, np
        self.ids, self.docs, self.metas, parts = [], [], [], []
        while True:
            g = col.get(include=["documents", "metadatas", "embeddings"], limit=5000, offset=len(self.ids))
            if not len(g["ids"]):
                break
            self.ids += list(g["ids"]); self.docs += list(g["documents"]); self.metas += list(g["metadatas"])
            parts.append(np.asarray(g["embeddings"], dtype=np.float32))
        self.vectors = np.vstack(parts) if parts else np.zeros((0, 0), dtype=np.float32)
        cfg = getattr(col, "configuration_json", None) or {}
        self.space = (cfg.get("hnsw") or {}).get("space") or (col.metadata or {}).get("hnsw:space")
        if self.space not in ("l2", "cosine", "ip"):
            raise ValueError(f"{getattr(col, 'name', '?')}: distance space {self.space!r} unknown (no hnsw space in "
                             f"its configuration or metadata): refused, never guessed")

    def distances(self, qv):
        np, v = self._np, self.vectors
        if self.space == "cosine":
            return 1 - (v @ qv) / (np.linalg.norm(v, axis=1) * np.linalg.norm(qv) + 1e-12)
        if self.space == "ip":
            return 1 - v @ qv
        return ((v - qv) ** 2).sum(axis=1)

    def query(self, query_texts, n_results=10, **kwargs):
        if kwargs:
            raise TypeError(f"ExactCollection.query: {', '.join(sorted(kwargs))} not supported; refused, so a filter "
                            f"is never silently dropped")
        np = self._np
        out = {"ids": [], "documents": [], "metadatas": [], "distances": []}
        for text in query_texts:
            d = self.distances(np.asarray(self._embed([text])[0], dtype=np.float32)) if len(self.ids) else np.zeros(0)
            order = np.argsort(d, kind="stable")[:n_results]
            out["ids"].append([self.ids[i] for i in order]); out["documents"].append([self.docs[i] for i in order])
            out["metadatas"].append([self.metas[i] for i in order]); out["distances"].append([float(d[i]) for i in order])
        return out

    def __getattr__(self, name):
        return getattr(self._col, name)


def configure(chroma: Path, primary: str, extra: list[str], domain_id: str, k: int, exact: bool = False):
    core = ROOT / "core"
    if str(core) not in sys.path:
        sys.path.insert(0, str(core))
    import gateway.domain as domain
    import gateway.llm as llm
    import gateway.rag as rag

    cfg = {
        "domain": domain_id,
        "rag": {"collection": primary, "extra_collections": extra, "top_k": k,
                "chroma_path": str(chroma.resolve())},
        "llm": {"provider": "anthropic", "model": "unused", "temperature": 0, "max_tokens": 1},
    }
    domain._config, domain._active, llm._config, rag._config = cfg, None, cfg, cfg
    rag._client, rag._collections = None, {}
    if exact:
        embed = rag._get_embedding_fn()
        client = rag._get_client()
        rag._collections = {n: ExactCollection(client.get_collection(n, embedding_function=embed), embed)
                            for n in [primary, *extra]}
    return rag


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chroma", required=True, type=Path, help="Chroma persistent store (use a copy)")
    ap.add_argument("--primary", required=True, help="primary collection (rag.collection)")
    ap.add_argument("--extra", default=None, help="comma-separated extra collections, in order")
    ap.add_argument("--domain", default="default", help="domain profile id (default: default)")
    ap.add_argument("--k", type=int, default=None, help="override k from cases.yaml")
    ap.add_argument("--cases", type=Path, default=CASES)
    ap.add_argument("--exact", action="store_true", help="brute-force search instead of the approximate index")
    args = ap.parse_args(argv)

    k, cases = load_cases(args.cases)
    k = args.k or k
    if args.extra is None:
        import chromadb
        names = [getattr(c, "name", c) for c in chromadb.PersistentClient(path=str(args.chroma)).list_collections()]
        extra = sorted(n for n in names if n != args.primary)
    else:
        extra = [n for n in args.extra.split(",") if n]

    rag = configure(args.chroma, args.primary, extra, args.domain, k, exact=args.exact)
    hits = 0
    print(f"| case | hit@{k} | top {k} retrieved |")
    print("|---|---|---|")
    for case in cases:
        chunks = rag.retrieve(case["question"], top_k=k)
        hit = is_hit(chunks[:k], case["expect"])
        hits += hit
        print(f"| {case['id']} | {'yes' if hit else 'no'} | {'; '.join(label(c) for c in chunks[:k])} |")
    print(f"\nhit@{k}: {hits}/{len(cases)} (domain {args.domain}, primary {args.primary}, "
          f"{len(extra)} extra collections, {'exact' if args.exact else 'approximate'} search)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
