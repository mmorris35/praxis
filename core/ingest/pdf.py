"""PDF ingest: verbatim page text, the official source URL, optional
one-chunk-per-requirement inside regions a domain profile declares.

    praxis ingest pdf <file> --collection <c> --source-url <official URL> [--domain <id>]

Every chunk records source_url = the given URL + "#page=N" (N = the PDF page
the chunk starts on) and source_sha256 = the sha256 of the file. Writes go
through core.ingest.guard.add_chunks.

Chunking comes from the profile (see core/gateway/domain.py, check_chunking).
Without `chunking: requirement`, or outside every region declared for this
document, a chunk is one page with no control_id. Inside a region, a chunk runs
from one line matching the profile's requirement_id pattern to the next, across
page breaks, and carries control_id = that id. Region text before the first id
stays with its page.
"""

import hashlib
from pathlib import Path

from core.ingest.guard import replace_chunks


def file_sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def extract_pages(path) -> list[str]:
    """The text of each page, verbatim, line breaks kept."""
    from pypdf import PdfReader
    return [page.extract_text() or "" for page in PdfReader(str(path)).pages]


def _regions_for(chunking: dict, sha256: str, filename: str) -> list[dict]:
    return [r for r in chunking["regions"] if r["document"] in (sha256, filename)]


def _in_region_flags(lines: list[tuple[int, str]], regions: list[dict]) -> list[bool]:
    """For each (page, line): is it inside one of the regions? A heading region
    starts at the first line matching `start` and ends before the first later
    line matching `end`; a page region covers whole pages first..last."""
    flags = [False] * len(lines)
    for region in regions:
        if "pages" in region:
            first, last = region["pages"]
            for i, (page, _) in enumerate(lines):
                if first <= page <= last:
                    flags[i] = True
            continue
        start = next((i for i, (_, line) in enumerate(lines) if region["start_rx"].search(line)), None)
        if start is None:
            raise ValueError(f"region start {region['start']!r} not found in {region['document']}")
        end = next((i for i in range(start + 1, len(lines)) if region["end_rx"].search(lines[i][1])), None)
        if end is None:
            raise ValueError(f"region end {region['end']!r} not found after its start in {region['document']}")
        for i in range(start, end):
            flags[i] = True
    return flags


def chunk_pages(pages: list[str], chunking: dict | None, sha256: str = "", filename: str = "") -> list[dict]:
    """Split page texts into chunks: [{text, page, end_page, control_id?}] in
    document order. Pages are numbered from 1."""
    lines = [(n, line) for n, text in enumerate(pages, 1) for line in text.split("\n")]
    regions = _regions_for(chunking, sha256, filename) if chunking else []
    in_region = _in_region_flags(lines, regions) if regions else [False] * len(lines)
    rx = chunking["requirement_rx"] if regions else None

    requirements = []          # [control_id, first page, last page, lines]
    page_lines = {n: [] for n in range(1, len(pages) + 1)}
    order = []                 # ("page", n) / ("req", index) by first line
    current = None
    for (page, line), inside in zip(lines, in_region):
        if inside:
            m = rx.search(line)
            if m:
                current = [m.group(1) if rx.groups else m.group(0).strip(), page, page, []]
                requirements.append(current)
                order.append(("req", len(requirements) - 1))
            if current is not None:
                current[2] = page
                current[3].append(line)
                continue
        else:
            current = None
        if not page_lines[page]:
            order.append(("page", page))
        page_lines[page].append(line)

    chunks = []
    for kind, key in order:
        if kind == "req":
            control_id, first, last, body = requirements[key]
            chunks.append({"text": "\n".join(body), "page": first, "end_page": last, "control_id": control_id})
        else:
            text = "\n".join(page_lines[key])
            if text.strip():
                chunks.append({"text": text, "page": key, "end_page": key})
    return chunks


def pdf_chunks(path, collection: str, source_url: str, chunking: dict | None = None,
               label: str | None = None) -> tuple[list, list, list]:
    """Chunk one PDF: (ids, documents, metadatas), each chunk's source = label or the file name. Writes nothing."""
    source_url = (source_url or "").strip()
    if not source_url.startswith(("https://", "http://")) or "#" in source_url:
        raise ValueError("refusing to ingest a PDF without --source-url: give the document's official "
                         "http(s) URL, without a #fragment (#page=N is added per chunk)")
    path = Path(path)
    sha256 = file_sha256(path)
    chunks = chunk_pages(extract_pages(path), chunking, sha256, path.name)
    ids, docs, metas = [], [], []
    for i, c in enumerate(chunks):
        meta = {"source": label or path.name, "source_url": f"{source_url}#page={c['page']}",
                "source_sha256": sha256, "file": path.name, "page": c["page"],
                "end_page": c["end_page"], "chunk_index": i}
        if "control_id" in c:
            meta["control_id"] = c["control_id"]
        ids.append(f"{collection}_{sha256[:16]}_{i}")
        docs.append(c["text"])
        metas.append(meta)
    return ids, docs, metas


def ingest_pdf(col, path, collection: str, source_url: str, chunking: dict | None = None,
               label: str | None = None) -> list[dict]:
    """Chunk one PDF and write it to `col` (re-ingesting a file replaces its
    chunks). Returns the chunk metadata written."""
    ids, docs, metas = pdf_chunks(path, collection, source_url, chunking, label)
    replace_chunks(col, file_sha256(path), ids, docs, metas, field="source_sha256")
    return metas


def open_collection(chroma_path: str, name: str):
    """The named collection in a Chroma store, created if new, with the
    embedding model retrieval uses."""
    import chromadb
    from core.gateway.rag import LocalEmbeddingFunction
    client = chromadb.PersistentClient(path=chroma_path)
    return client.get_or_create_collection(name=name, embedding_function=LocalEmbeddingFunction())


def apply_search_config(chroma_path: str, names: list[str], ef_search: int) -> list[str]:
    """Set HNSW ef_search on each named collection and read it back; a name not in the store is named, never
    created. Returns one line per collection. Raises if a read-back differs (nothing is left half-claimed)."""
    import chromadb
    if not isinstance(ef_search, int) or isinstance(ef_search, bool) or ef_search < 1:
        raise ValueError(f"rag.ef_search must be a whole number >= 1, got {ef_search!r}")
    client = chromadb.PersistentClient(path=chroma_path)
    present = {getattr(c, "name", c) for c in client.list_collections()}
    lines, wrong = [], []
    for name in dict.fromkeys(names):
        if name not in present:
            lines.append(f"{name}: not in the store (nothing set)")
            continue
        client.get_collection(name).modify(configuration={"hnsw": {"ef_search": ef_search}})
        got = ((client.get_collection(name).configuration_json or {}).get("hnsw") or {}).get("ef_search")
        (lines if got == ef_search else wrong).append(f"{name}: ef_search {got}")
    if wrong:
        raise ValueError(f"ef_search read back wrong on: {'; '.join(wrong)} (wanted {ef_search})")
    return lines
