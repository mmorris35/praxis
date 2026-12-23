import os
import requests
import chromadb
import yaml
from pathlib import Path
from chromadb.api.types import EmbeddingFunction, Documents, Embeddings

from .domain import gateway_config_path, get_domain

_client = None
_collections = {}
_config = None
_embedding_fn = None
_reranker = None


class LocalEmbeddingFunction(EmbeddingFunction):
    """Embedding function using sentence-transformers (no external server needed)."""
    def __init__(self, model="all-MiniLM-L6-v2"):
        self._model_name = model
        self._model = None

    def _load(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self._model_name)

    def __call__(self, input: Documents) -> Embeddings:
        self._load()
        return self._model.encode(list(input)).tolist()

    def name(self) -> str:
        return f"st-{self._model_name}"


def _load_config():
    global _config
    if _config is None:
        with open(gateway_config_path()) as f:  # the one resolver (verticals or core), domain.py
            _config = yaml.safe_load(f)
    return _config


# rag.query_rewrite: 1 = one extra model call per question for up to 3 more search queries (rewrite.py);
# 0 (default) = search the user's question alone.
QUERY_REWRITE_VALUES = (0, 1)


def query_rewrite(cfg: dict = None) -> int:
    """rag.query_rewrite as data: 0 or 1. Anything else (true, 2, -1, "1") raises ValueError naming the key."""
    if cfg is None:
        cfg = _load_config()
    value = ((cfg or {}).get("rag") or {}).get("query_rewrite", 0)
    if isinstance(value, bool) or not isinstance(value, int) or value not in QUERY_REWRITE_VALUES:
        raise ValueError(f"rag.query_rewrite must be 0 or 1, not {value!r}")
    return value


def _get_embedding_fn():
    global _embedding_fn
    if _embedding_fn is None:
        _embedding_fn = LocalEmbeddingFunction()
    return _embedding_fn


def _get_reranker():
    global _reranker
    if _reranker is None:
        from sentence_transformers import CrossEncoder
        _reranker = CrossEncoder("cross-encoder/ms-marco-MiniLM-L-6-v2")
    return _reranker


def _rerank(query: str, chunks: list[dict], top_k: int, extra_queries=()) -> list[dict]:
    """Rerank chunks using cross-encoder for better relevance ordering.

    With extra_queries (rag.query_rewrite), a chunk's score is its best score over the question and every extra
    query; with none, exactly the question's score, as before."""
    if not chunks:
        return chunks
    reranker = _get_reranker()
    queries = [query, *extra_queries]
    pairs = [(q, c["text"]) for q in queries for c in chunks]
    scores = reranker.predict(pairs)
    best = [max(float(scores[qi * len(chunks) + i]) for qi in range(len(queries))) for i in range(len(chunks))]
    scored = sorted(zip(best, chunks), key=lambda x: x[0], reverse=True)
    for score, c in scored:
        c["score"] = score
    return [c for _, c in scored[:top_k]]


def _get_client():
    global _client
    if _client is None:
        cfg = _load_config()["rag"]
        chroma_path = str(Path(__file__).parent.parent / cfg["chroma_path"])
        _client = chromadb.PersistentClient(path=chroma_path)
    return _client


def _get_collection(name=None):
    """Get a ChromaDB collection by name. Defaults to primary collection from config."""
    global _collections
    if name is None:
        cfg = _load_config()["rag"]
        name = cfg["collection"]
    if name not in _collections:
        client = _get_client()
        _collections[name] = client.get_collection(
            name, embedding_function=_get_embedding_fn()
        )
    return _collections[name]


def _get_all_collection_names():
    """Return list of all collection names to search."""
    cfg = _load_config()["rag"]
    names = [cfg["collection"]]
    extra = cfg.get("extra_collections", [])
    names.extend(extra)
    return names


def search_config_mismatches() -> list[str]:
    """Served collections whose stored HNSW ef_search differs from the vertical's rag.ef_search (gateway.yaml), or
    that are missing. Read-only: the gateway names a mismatch, never fixes it (`praxis ingest search-config` does).
    An unset rag.ef_search means no requirement."""
    want = _load_config()["rag"].get("ef_search")
    if want is None:
        return []
    client = _get_client()
    present = {getattr(c, "name", c) for c in client.list_collections()}
    out = []
    for name in _get_all_collection_names():
        if name not in present:
            out.append(f"{name}: missing from the store")
            continue
        col = client.get_collection(name)  # configuration only: no embedding function, nothing written
        got = ((getattr(col, "configuration_json", None) or {}).get("hnsw") or {}).get("ef_search")
        if got != want:
            out.append(f"{name}: ef_search {got}, gateway.yaml says {want}")
    return out


def _exact_id_rules(col_name: str, primary: str) -> list[dict]:
    """The domain's exact-ID rules that apply to this collection."""
    rules = []
    for rule in get_domain()["exact_id"]:
        hit = any(
            True if m == "@all" else col_name == primary if m == "@primary" else m in col_name
            for m in rule["collection_match"]
        )
        if hit:
            rules.append(rule)
    return rules


def _refs(rule: dict, query: str) -> list[str]:
    """References in the query found by the rule's ref_patterns (deduplicated)."""
    return list({m.group(0) for rx in rule["ref_regexes"] for m in rx.finditer(query)})


def is_wiki_chunk(chunk_id: str, meta: dict) -> bool:
    """A wiki page that older Praxis versions wrote into the index. Wiki pages
    are model output, not a source: retrieval and the wiki generator skip them."""
    meta = meta or {}
    return (chunk_id.startswith("wiki:") or meta.get("source") == "wiki"
            or meta.get("layer") == "wiki-generated")


def _chunk(chunk_id, doc, meta, distance, exact=False) -> dict:
    meta = meta or {}
    chunk = {
        "id": chunk_id,
        "text": doc,
        "source": meta.get("source", ""),
        "agency": meta.get("source", ""),
        "section": meta.get("control_id", meta.get("section", meta.get("category", ""))),
        "control_id": meta.get("control_id", meta.get("title", "")),
        "control_title": meta.get("control_title", meta.get("title", "")),
        "source_url": meta.get("source_url", ""),
        "file": meta.get("file", meta.get("filename", "")),
        "start_page": "",
        "end_page": "",
        "distance": distance,
    }
    if exact:
        chunk["exact"] = True
    return chunk


def _exact_lookup(col, rule: dict, query: str, seen_ids: dict) -> None:
    """Fetch the chunks the rule names for each reference in the query.

    An id hit (distance 0) replaces an earlier entry for the same id; a metadata
    hit (distance 0.1) only fills an empty slot.
    """
    for ref in _refs(rule, query):
        lookups = []
        if rule.get("id_pattern"):
            lookups.append(({"ids": [rule["id_pattern"].replace("{ref}", ref.upper())]}, 0))
        if rule.get("metadata_field"):
            lookups.append(({"where": {rule["metadata_field"]: ref}}, 0.1))
        for kwargs, distance in lookups:
            try:
                found = col.get(**kwargs)
            except Exception:
                continue
            for i, doc in enumerate(found["documents"] or []):
                chunk_id = found["ids"][i]
                if is_wiki_chunk(chunk_id, found["metadatas"][i]):
                    continue
                if distance == 0 or chunk_id not in seen_ids:
                    seen_ids[chunk_id] = (_chunk(chunk_id, doc, found["metadatas"][i], distance, exact=True), distance)


def retrieve(query: str, top_k: int = None, expand: bool = False, extra_queries=()) -> list[dict]:
    """Hybrid retrieval across all configured collections.

    Exact-ID first: in every collection one of the domain's exact_id rules
    applies to, references found in the query (by the rule's ref_patterns)
    are looked up by id / metadata before semantic search. Those chunks are
    returned ahead of the semantic results, so the reranker can order them
    but never push them out of the top_k.

    extra_queries (rag.query_rewrite, rewrite.py): more search queries for the
    same question. Each runs the same semantic search over the same collections
    into the same candidate set, after the query itself; a candidate's rerank
    score is its best over the query and the extra queries. Exact-ID lookup
    reads the query (the user's own words) only. With none, nothing differs.
    """
    cfg = _load_config()["rag"]
    if top_k is None:
        top_k = cfg["top_k"]

    seen_ids = {}
    collection_names = _get_all_collection_names()
    queries = [query, *extra_queries]

    for col_name in collection_names:
        try:
            col = _get_collection(col_name)
        except Exception:
            continue

        rules = _exact_id_rules(col_name, cfg["collection"])
        for rule in rules:
            _exact_lookup(col, rule, query, seen_ids)

        # Semantic search: the query first, then each extra query, into the same candidate set
        ann_k = max(top_k, 20)
        for q in queries:
            results = col.query(query_texts=[q], n_results=ann_k)
            for i in range(len(results["ids"][0])):
                chunk_id = results["ids"][0][i]
                if results["documents"][0][i] is None:
                    continue  # a deleted chunk the vector index still returns: no text, no passage
                if is_wiki_chunk(chunk_id, results["metadatas"][0][i]):
                    continue
                distance = results["distances"][0][i] if results.get("distances") else 999
                known = seen_ids.get(chunk_id)
                if known is None or (not known[0].get("exact") and distance < known[1]):
                    seen_ids[chunk_id] = (_chunk(chunk_id, results["documents"][0][i],
                                                 results["metadatas"][0][i], distance), distance)

    all_chunks = [v[0] for v in sorted(seen_ids.values(), key=lambda x: x[1])]
    # Without extra queries the rerank call is exactly as before (a caller's stand-in may take three arguments).
    ranked = (_rerank(query, all_chunks, len(all_chunks), extra_queries=extra_queries) if extra_queries
              else _rerank(query, all_chunks, len(all_chunks)))
    exact = [c for c in ranked if c.get("exact")]
    rest = [c for c in ranked if not c.get("exact")]
    return (exact + rest)[:top_k]


def where_from(chunk: dict) -> str:
    """Where a passage came from, as recorded on its chunk at ingest: the source
    URL, else (chunks indexed before source_url existed) the recorded file."""
    if chunk.get("source_url"):
        return chunk["source_url"]
    if chunk.get("file"):
        return f"file {chunk['file']} (no source URL recorded)"
    return "no source URL recorded"


def format_context(chunks: list[dict]) -> str:
    parts = []
    for i, c in enumerate(chunks, 1):
        header = " — ".join(x for x in (f"[Source {i}] {c['source']}", c.get("section"), where_from(c)) if x)
        lines = [header]
        if c.get("control_title"):
            lines.append(f"Control {c['control_id']}: {c['control_title']}")
        parts.append("\n".join(lines + [c["text"]]))
    return "\n\n---\n\n".join(parts)


def extract_sources(chunks: list[dict]) -> list[dict]:
    """One entry per distinct (source, section, url), in first-seen order. `refs` lists the [Source n] numbers
    format_context gave the chunks it covers (n = position in `chunks`, from 1), so a caller can show the
    numbers the answer cites; the list itself is deduplicated and must never be renumbered 1..m."""
    seen = {}
    sources = []
    for n, c in enumerate(chunks, 1):
        key = (c.get("source", ""), c.get("control_id", c.get("section", "")), c.get("source_url", ""))
        if key in seen:
            seen[key]["refs"].append(n)
            continue
        seen[key] = {
            "source": c.get("source", ""),
            "section": c.get("control_id", c.get("section", "")),
            "control_id": c.get("control_id", ""),
            "control_title": c.get("control_title", ""),
            "source_url": c.get("source_url", ""),
            "page": "",
            "refs": [n],
        }
        sources.append(seen[key])
    return sources
