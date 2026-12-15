"""OSCAL catalog JSON -> one chunk per control (enhancements included), for the `oscal` source type.

Moved from an example vertical's own ingest script (XOS C2b), text and metadata unchanged: a control's text is
"Control <id>: <title>", its family, then its prose. Ids are normalised (03.01.01 -> 3.1.1) unless the row asks
for the catalog's published ids (`ids: published`), so a later revision never takes an earlier one's ids.
Writes nothing: sources.ingest_vertical writes through guard.replace_chunks."""
import hashlib
import json
import re
from pathlib import Path

from core.ingest.guard import file_source_url


def normalize_id(oscal_id: str) -> str | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", oscal_id)
    if match:
        return ".".join(str(int(p)) for p in match.groups())
    return None


def published_id(control: dict) -> str | None:
    """The control's id as the catalog publishes it (its sort-id, e.g. 03.01.01)."""
    for prop in control.get("props", []):
        if prop.get("name") == "sort-id":
            return prop["value"]
    return None


def extract_prose(parts) -> str:
    if not parts:
        return ""
    texts = []
    for part in parts:
        if part.get("prose"):
            texts.append(part["prose"])
        if part.get("parts"):
            texts.append(extract_prose(part["parts"]))
    return "\n".join(texts)


def extract_controls(data: dict, ids: str = "") -> list[dict]:
    """[{key, text, control_id, control_title, family}] for every control in the catalog's groups."""
    out = []

    def control(c, family_id, family_title):
        key = c.get("id", "").upper()
        title = c.get("title", "")
        cid = (published_id(c) or key) if ids == "published" else (normalize_id(key) or key)
        parts = [f"Control {cid}: {title}"]
        if family_title:
            parts.append(f"Family: {family_title}")
        prose = extract_prose(c.get("parts", []))
        if prose:
            parts.append(prose)
        text = "\n\n".join(parts)
        if text.strip():
            out.append({"key": key, "text": text, "control_id": cid, "control_title": title, "family": family_id})
        for enhancement in c.get("controls", []):
            control(enhancement, family_id, family_title)

    for group in data.get("catalog", {}).get("groups", []):
        for c in group.get("controls", []):
            control(c, group.get("id", "").upper(), group.get("title", ""))
    return out


def oscal_chunks(path, label: str, source_url: str, ids: str = "") -> tuple[list, list, list]:
    """(ids, documents, metadatas) for one catalog. source = label; source_url = where the catalog is published;
    source_copy = the copy read here; source_sha256 = that copy's sha256."""
    path = Path(path)
    raw = path.read_bytes()
    copy = file_source_url(path)
    sha = hashlib.sha256(raw).hexdigest()
    chunk_ids, docs, metas = [], [], []
    for c in extract_controls(json.loads(raw), ids):
        chunk_ids.append(f"{label}_{c['key']}")
        docs.append(c["text"])
        metas.append({"source": label, "source_url": source_url, "source_copy": copy, "source_sha256": sha,
                      "section": c["control_id"], "control_id": c["control_id"],
                      "control_title": c["control_title"], "family": c["family"]})
    return chunk_ids, docs, metas
