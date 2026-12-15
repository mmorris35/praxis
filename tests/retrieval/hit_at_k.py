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


def configure(chroma: Path, primary: str, extra: list[str], domain_id: str, k: int):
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
    return rag


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chroma", required=True, type=Path, help="Chroma persistent store (use a copy)")
    ap.add_argument("--primary", required=True, help="primary collection (rag.collection)")
    ap.add_argument("--extra", default=None, help="comma-separated extra collections, in order")
    ap.add_argument("--domain", default="default", help="domain profile id (default: default)")
    ap.add_argument("--k", type=int, default=None, help="override k from cases.yaml")
    ap.add_argument("--cases", type=Path, default=CASES)
    args = ap.parse_args(argv)

    k, cases = load_cases(args.cases)
    k = args.k or k
    if args.extra is None:
        import chromadb
        names = [getattr(c, "name", c) for c in chromadb.PersistentClient(path=str(args.chroma)).list_collections()]
        extra = sorted(n for n in names if n != args.primary)
    else:
        extra = [n for n in args.extra.split(",") if n]

    rag = configure(args.chroma, args.primary, extra, args.domain, k)
    hits = 0
    print(f"| case | hit@{k} | top {k} retrieved |")
    print("|---|---|---|")
    for case in cases:
        chunks = rag.retrieve(case["question"], top_k=k)
        hit = is_hit(chunks[:k], case["expect"])
        hits += hit
        print(f"| {case['id']} | {'yes' if hit else 'no'} | {'; '.join(label(c) for c in chunks[:k])} |")
    print(f"\nhit@{k}: {hits}/{len(cases)} (domain {args.domain}, primary {args.primary}, "
          f"{len(extra)} extra collections)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
