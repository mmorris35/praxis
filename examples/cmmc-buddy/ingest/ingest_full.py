#!/usr/bin/env python3
"""Full ingest of the OSCAL catalogs in data/structured (one chunk per control).

Every chunk records where its text was published (source_url) and the copy in
this repository it was read from (source_copy).

NIST SP 800-171 Rev 3 is reference only: CMMC Level 2 assesses against Rev 2,
which is loaded from NIST's PDFs with `praxis ingest pdf --domain cmmc` into
its own collection, nist-800-171r2, that this script never rebuilds (see the
README). Rev 3 chunks are labeled "800-171 Rev 3" and keep Rev 3's own ids as
published (03.01.01), so an exact-ID lookup for a Rev 2 id (3.1.1) never pins
Rev 3 text."""
import json
import re
import sys
import chromadb
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

DATA_DIR = Path(__file__).parent.parent / "data"
STRUCTURED_DIR = DATA_DIR / "structured"
CHROMA_DIR = Path(__file__).parent.parent / "data" / "chroma"

SOURCES = {
    "800-53-rev5.json": {"name": "NIST SP 800-53 Rev 5", "short": "800-53"},
    "800-171-rev3.json": {"name": "NIST SP 800-171 Rev 3", "short": "800-171 Rev 3", "ids": "published"},
    "csf-2.0.json": {"name": "NIST CSF 2.0", "short": "CSF-2.0"},
    "fedramp-high.json": {"name": "FedRAMP HIGH Baseline", "short": "FedRAMP-HIGH"},
}

from core.gateway.rag import LocalEmbeddingFunction
from core.ingest.guard import add_chunks, file_source_url

# Where NIST publishes each catalog: usnistgov/oscal-content at the commit whose
# file is identical (JSON-equal) to the copy in data/structured. FedRAMP's
# publisher repository (GSA/fedramp-automation) no longer resolves, so FedRAMP
# chunks record the repository copy as their source_url.
NIST_OSCAL = ("https://github.com/usnistgov/oscal-content/blob/"
              "bc8a528770033611df899b3d52703fb3dc91a20d/nist.gov")
PUBLISHED = {
    "800-53-rev5.json": f"{NIST_OSCAL}/SP800-53/rev5/json/NIST_SP-800-53_rev5_catalog.json",
    "800-171-rev3.json": f"{NIST_OSCAL}/SP800-171/rev3/json/NIST_SP800-171_rev3_catalog.json",
    "csf-2.0.json": f"{NIST_OSCAL}/CSF/v2.0/json/NIST_CSF_v2.0_catalog.json",
}


def provenance(filename, filepath) -> dict:
    """source_url: the published catalog; source_copy: the copy read here."""
    copy = file_source_url(filepath)
    return {"source_url": PUBLISHED.get(filename, copy), "source_copy": copy}

class LocalEmbedding:
    def __init__(self):
        self._fn = LocalEmbeddingFunction()
    def __call__(self, input):
        return self._fn(input)
    def name(self): return self._fn.name()

def normalize_id(oscal_id):
    match = re.search(r'(\d+)\.(\d+)\.(\d+)', oscal_id)
    if match:
        return '.'.join(str(int(p)) for p in match.groups())
    return None

def published_id(control):
    """The control's id as the catalog publishes it (its sort-id, e.g. 03.01.01)."""
    for prop in control.get("props", []):
        if prop.get("name") == "sort-id":
            return prop["value"]
    return None

def extract_prose(parts):
    if not parts: return ""
    texts = []
    for part in parts:
        if part.get("prose"): texts.append(part["prose"])
        if part.get("parts"): texts.append(extract_prose(part["parts"]))
    return "\n".join(texts)

def extract_controls(data, source_info):
    chunks = []
    catalog = data.get("catalog", {})
    
    def process_control(control, family_id="", family_title=""):
        ctrl_id = control.get("id", "").upper()
        title = control.get("title", "")
        if source_info.get("ids") == "published":
            trad_id = published_id(control) or ctrl_id
        else:
            trad_id = normalize_id(ctrl_id) or ctrl_id
        
        parts = [f"Control {trad_id}: {title}"]
        if family_title:
            parts.append(f"Family: {family_title}")
        
        prose = extract_prose(control.get("parts", []))
        if prose:
            parts.append(prose)
        
        text = "\n\n".join(parts)
        if text.strip():
            chunks.append({
                "id": f"{source_info['short']}_{ctrl_id}",
                "text": text,
                "source": source_info["short"],
                "source_url": source_info["source_url"],
                "source_copy": source_info["source_copy"],
                "control_id": trad_id,
                "control_title": title,
                "family": family_id,
                "family_title": family_title,
            })
        
        for enh in control.get("controls", []):
            process_control(enh, family_id, family_title)
    
    for group in catalog.get("groups", []):
        for control in group.get("controls", []):
            process_control(control, group.get("id", "").upper(), group.get("title", ""))
    
    return chunks

def metadata(c) -> dict:
    """The index metadata of a chunk; control_id is what the exact-ID rule matches."""
    return {
        "source": c["source"],
        "source_url": c["source_url"],
        "source_copy": c["source_copy"],
        "section": c["control_id"],
        "control_id": c["control_id"],
        "control_title": c["control_title"],
        "family": c["family"],
    }

COLLECTION = "cmmc-guidelines"

def load_chunks(structured_dir=STRUCTURED_DIR):
    all_chunks = []
    for filename, source_info in SOURCES.items():
        filepath = structured_dir / filename
        if not filepath.exists():
            print(f"Skipping: {filename} (not found)")
            continue
        print(f"Processing: {source_info['name']}")
        with open(filepath) as f:
            data = json.load(f)
        chunks = extract_controls(data, {**source_info, **provenance(filename, filepath)})
        print(f"  {len(chunks)} controls")
        all_chunks.extend(chunks)
    print(f"\nTotal: {len(all_chunks)} controls")
    return all_chunks

def rebuild(client, all_chunks, ef=None):
    """Delete cmmc-guidelines and index all_chunks into a new one. Only this
    collection is touched: NIST SP 800-171 Rev 2 lives in its own collection."""
    try: client.delete_collection(COLLECTION)
    except: pass
    
    collection = client.create_collection(name=COLLECTION, embedding_function=ef)
    
    print("Indexing...")
    batch_size = 50
    for i in range(0, len(all_chunks), batch_size):
        batch = all_chunks[i:i+batch_size]
        add_chunks(
            collection,
            ids=[c["id"] for c in batch],
            documents=[c["text"] for c in batch],
            metadatas=[metadata(c) for c in batch],
        )
        print(f"  Batch {i//batch_size + 1}: {len(batch)} indexed")
    
    print(f"\nDone! {len(all_chunks)} controls indexed")
    return collection

def main():
    all_chunks = load_chunks()
    # Create the collection with the gateway's embedding function
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    rebuild(client, all_chunks, LocalEmbedding())

if __name__ == "__main__":
    main()
