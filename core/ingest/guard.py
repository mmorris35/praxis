"""The one way chunks enter the retrieval index.

Every chunk must record where its text came from: a non-empty `source_url` in
its metadata (a web URL, a repository URL pinned to a commit, or a file:// URL).
add_chunks() refuses the whole batch if any chunk lacks one, before anything is
written. Every ingest script and the MCP ingest tool write through it.
"""

from collections import Counter
import subprocess
from pathlib import Path


def add_chunks(collection, ids: list, documents: list, metadatas: list, upsert: bool = False) -> int:
    """Write chunks to a Chroma collection; refuse the batch if any lacks source_url."""
    if not (len(ids) == len(documents) == len(metadatas)):
        raise ValueError("ids, documents and metadatas differ in length")
    missing = [ids[i] for i, meta in enumerate(metadatas)
               if not isinstance((meta or {}).get("source_url"), str) or not meta["source_url"].strip()]
    if missing:
        raise ValueError(f"refusing to index {len(missing)} chunk(s) without source_url, "
                         f"e.g. {missing[0]!r}: every chunk must record where its text came from")
    write = collection.upsert if upsert else collection.add
    write(ids=ids, documents=documents, metadatas=metadatas)
    return len(ids)


def replace_chunks(collection, value: str, ids: list, documents: list, metadatas: list, batch: int = 50,
                   field: str = "source") -> int:
    """The one writer: delete the chunks whose metadata `field` equals `value` (a re-ingest replaces), then
    add_chunks in batches. The scope is one exact (field, value), and every chunk written must carry that same
    value, so a write can only replace its own chunks (Bilby B1 on XOS C2a; the PR #13 class). Source plugins
    never choose it: ingest_vertical passes the row's name. Every ingest path writes through here."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"refusing to write: no {field} to scope the replace to")
    dupes = sorted(i for i, n in Counter(ids).items() if n > 1)
    if dupes:
        raise ValueError(f"refusing to write {field} {value!r}: chunk id(s) repeat within one write, so one chunk would "
                         f"silently replace another, e.g. {dupes[0]!r}")
    wrong = [ids[i] for i, m in enumerate(metadatas) if (m or {}).get(field) != value]
    if wrong:
        raise ValueError(f"refusing to write {len(wrong)} chunk(s) for {field} {value!r} whose metadata names a "
                         f"different {field}, e.g. {wrong[0]!r}")
    collection.delete(where={field: value})
    n = 0
    for b in range(0, len(ids), batch):
        n += add_chunks(collection, ids[b:b + batch], documents[b:b + batch], metadatas[b:b + batch], upsert=True)
    return n


def _git(path: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=30)
    return out.stdout.strip() if out.returncode == 0 else ""


def _web_repo(remote: str) -> str:
    """https://github.com/org/repo for an https or ssh remote, else ""."""
    remote = remote.strip()
    if remote.startswith("git@") and ":" in remote:
        host, path = remote[4:].split(":", 1)
        remote = f"https://{host}/{path}"
    if not remote.startswith("https://"):
        return ""
    return remote[:-4] if remote.endswith(".git") else remote


def file_source_url(path) -> str:
    """Where a local file came from: its repository URL pinned to the current
    commit when it is tracked in a git checkout with an https/ssh remote,
    otherwise a file:// URL."""
    path = Path(path).resolve()
    folder = path if path.is_dir() else path.parent
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top:
        repo = _web_repo(_git(folder, "remote", "get-url", "origin"))
        commit = _git(folder, "rev-parse", "HEAD")
        rel = path.relative_to(Path(top).resolve()).as_posix()
        if repo and commit and _git(folder, "ls-files", "--error-unmatch", str(path)):
            return f"{repo}/blob/{commit}/{rel}"
    return path.as_uri()


def clone_blob_base(clone_dir) -> str:
    """For a git clone: "<repo URL>/blob/<commit>", to which a file's path in the
    clone is appended. Raises if the clone's origin or commit can't be read."""
    clone_dir = Path(clone_dir)
    repo = _web_repo(_git(clone_dir, "remote", "get-url", "origin"))
    commit = _git(clone_dir, "rev-parse", "HEAD")
    if not repo or not commit:
        raise ValueError(f"{clone_dir}: cannot read the clone's origin URL and commit")
    return f"{repo}/blob/{commit}"
