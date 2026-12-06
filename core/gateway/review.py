"""Refinements for a person to review, kept in a local file only.

A refinement sent to /api/correct is appended as one JSON line to the review
file (`review.path` in gateway.yaml). Nothing is sent anywhere: no memory
server, no index, no prompt. Every record has the same fixed fields; nothing
the caller sends besides the question and the refinement is stored.

This module imports nothing from the gateway, so the examples' gateways use it too.
"""

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

FIELDS = ("id", "time", "domain", "question", "refinement")
DEFAULT_NAME = "refinements-for-review.jsonl"

_lock = threading.Lock()


def resolve_path(configured, base_dir) -> Path:
    """The review file: `configured` (relative to base_dir), else base_dir/data/DEFAULT_NAME."""
    base_dir = Path(base_dir)
    if not configured:
        return base_dir / "data" / DEFAULT_NAME
    path = Path(configured)
    return path if path.is_absolute() else base_dir / path


def record(path, domain: str, question: str, refinement: str) -> str:
    """Append one refinement to the review file; return its id."""
    entry = {
        "id": uuid.uuid4().hex,
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "domain": domain,
        "question": question,
        "refinement": refinement,
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry["id"]
