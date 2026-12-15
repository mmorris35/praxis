"""Markdown (or other text) docs from a git clone pinned to one commit, for the `docs` source type (XOS C2c).

A row names a repository (url), a full commit sha, the directories to read (paths, comma-separated), the file
extensions (ext, default .md) and the chunk size (chunk_max, default 2000). Clones are THIRD-PARTY content:
- `fetch` clones with no submodules, no LFS smudge, no symlinks written, sparse to the row's paths, at the row's
  commit, then checks HEAD;
- `check` refuses a clone that isn't at the row's commit or from the row's url, or that lacks one of its paths;
- `docs_chunks` reads only regular files git tracks under those paths, and refuses a symlink (git mode 120000 or on
  disk), a submodule, or any file that resolves outside the clone.
Ingest never fetches, so it's offline and reproducible. Writes nothing: the writer is guard.replace_chunks."""
import hashlib
import os
import re
import subprocess
from pathlib import Path

SHA = re.compile(r"^[0-9a-f]{40}$")
NAME = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")  # the clone's folder name as is: no "/", no leading "."
GLOB = re.compile(r"[*?\[\]!:\\]")  # paths are literal folders, never patterns
CACHE_ENV = "PRAXIS_DOCS_CACHE"
SAFE_GIT = ["-c", "core.symlinks=false", "-c", "submodule.recurse=false", "-c", "filter.lfs.smudge=",
            "-c", "filter.lfs.process=", "-c", "filter.lfs.required=false", "-c", "core.hooksPath=/dev/null"]


class DocsError(ValueError):
    pass


def cache_dir() -> Path:
    return Path(os.environ.get(CACHE_ENV) or Path.home() / ".cache" / "praxis" / "docs")


def clone_path(row: dict) -> Path:
    """The row's clone: <cache>/<row name>, the name used as is. A name that could leave the cache (empty, ".",
    "..", a leading ".", "/") or be rewritten into another row's folder is refused, so every row has its own."""
    name = row["name"]
    if not NAME.match(name or ""):
        raise DocsError(f"source {name!r}: a docs row's name must be letters, digits, '_', '-' or '.', and not start "
                        f"with '.': refused")
    return cache_dir() / name


def row_paths(row: dict) -> list[str]:
    return [p.strip().strip("/") for p in (row.get("paths") or "").split(",") if p.strip()]


def _git(clone: Path, *args) -> str:
    env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_LITERAL_PATHSPECS": "1"}
    out = subprocess.run(["git", *SAFE_GIT, "-C", str(clone), *args], capture_output=True, text=True, env=env)
    if out.returncode:
        raise DocsError(f"{clone}: git {args[0]} failed: {out.stderr.strip()[:300]}")
    return out.stdout


def _norm_url(url: str) -> str:
    return re.sub(r"\.git$", "", (url or "").strip().rstrip("/")).lower()


def check(row: dict) -> Path:
    """The row's clone, verified: right repo, right commit, every listed path present. Raises DocsError."""
    name, commit, paths = row["name"], (row.get("commit") or "").strip(), row_paths(row)
    if not SHA.match(commit):
        raise DocsError(f"source {name!r}: type docs needs `commit`, a full 40-hex sha (no branch, no @main)")
    if not paths or any(p.startswith(("/", "..")) or "/../" in f"/{p}/" for p in paths):
        raise DocsError(f"source {name!r}: type docs needs `paths`, directories inside the repo")
    if any(GLOB.search(p) for p in paths):
        raise DocsError(f"source {name!r}: paths are literal folders; a glob or pathspec character is refused")
    if not str(row.get("chunk_max") or "2000").strip().isdigit():
        raise DocsError(f"source {name!r}: chunk_max must be a whole number")
    clone = clone_path(row)
    if not (clone / ".git").exists():
        raise DocsError(f"source {name!r}: no clone at {clone}; run `praxis ingest fetch` for this vertical")
    head = _git(clone, "rev-parse", "HEAD").strip()
    if head != commit:
        raise DocsError(f"source {name!r}: clone {clone} is at {head[:12]}, the row pins {commit[:12]}: refused")
    origin = _git(clone, "remote", "get-url", "origin").strip()
    if _norm_url(origin) != _norm_url(row["url"]):
        raise DocsError(f"source {name!r}: clone {clone} comes from {origin}, the row names {row['url']}: refused")
    missing = [p for p in paths if not (clone / p).is_dir()]
    if missing:
        raise DocsError(f"source {name!r}: clone {clone} lacks {', '.join(missing)} (a mis-sparse clone?): refused")
    changed = _git(clone, "status", "--porcelain", "--untracked-files=no", "--", *paths).strip()
    if changed:
        raise DocsError(f"source {name!r}: clone {clone} differs from the pinned commit under its paths "
                        f"({changed.splitlines()[0].strip()}): refused; re-run `praxis ingest fetch`")
    return clone


def fetch(row: dict) -> Path:
    """Clone the row's repo at its commit, sparse to its paths, safely; then check() it."""
    clone = clone_path(row)
    commit = (row.get("commit") or "").strip()
    if any(GLOB.search(p) for p in row_paths(row)):
        raise DocsError(f"source {row['name']!r}: paths are literal folders; a glob or pathspec character is refused")
    if not SHA.match(commit):
        raise DocsError(f"source {row['name']!r}: type docs needs `commit`, a full 40-hex sha")
    clone.mkdir(parents=True, exist_ok=True)
    if not (clone / ".git").exists():
        _git(clone, "init", "-q")
        _git(clone, "remote", "add", "origin", row["url"])
    _git(clone, "sparse-checkout", "set", "--no-cone", *[f"/{p}/" for p in row_paths(row)])
    _git(clone, "fetch", "-q", "--depth", "1", "--filter=blob:none", "--no-recurse-submodules", "origin", commit)
    _git(clone, "checkout", "-q", "--force", "--detach", commit)  # a re-fetch restores the commit's files
    return check(row)


def chunk_text(text: str, max_size: int = 2000) -> list[str]:
    """Split on #, ## and ### headers, then on blank lines outside code fences, capped at max_size characters."""
    chunks = []
    current = ""
    for section in re.split(r"(?=^#{1,3}\s)", text, flags=re.MULTILINE):
        if not section.strip():
            continue
        if len(current) + len(section) <= max_size:
            current += section
            continue
        if current.strip():
            chunks.append(current.strip())
        if len(section) > max_size:
            sub = ""
            for part in re.split(r"\n\n(?!```)", section):
                if len(sub) + len(part) <= max_size:
                    sub += "\n\n" + part
                else:
                    if sub.strip():
                        chunks.append(sub.strip())
                    sub = part
            if sub.strip():
                chunks.append(sub.strip())
            current = ""
        else:
            current = section
    if current.strip():
        chunks.append(current.strip())
    return chunks or [text[:max_size]]


def _tracked(clone: Path, paths: list[str]) -> list[tuple[str, str]]:
    """[(mode, path)] git tracks under paths."""
    out = _git(clone, "ls-files", "-s", "-z", "--", *paths)
    rows = []
    for entry in filter(None, out.split("\0")):
        meta, path = entry.split("\t", 1)
        rows.append((meta.split()[0], path))
    return rows


def docs_chunks(row: dict, clone: Path) -> tuple[list, list, list]:
    name, url, commit = row["name"], row["url"].strip().rstrip("/"), row["commit"].strip()
    url = re.sub(r"\.git$", "", url)
    exts = tuple(e.strip() for e in (row.get("ext") or ".md").split(",") if e.strip())
    max_size = int(str(row.get("chunk_max") or "2000").strip())
    root = clone.resolve()
    ids, docs, metas = [], [], []
    for mode, rel in sorted(_tracked(clone, row_paths(row)), key=lambda t: t[1]):
        if not rel.endswith(exts):
            continue
        if mode in ("120000", "160000"):
            kind = "a symlink" if mode == "120000" else "a submodule"
            raise DocsError(f"source {name!r}: {rel} is {kind} in a third-party clone: refused")
        path = clone / rel
        if path.is_symlink() or root not in path.resolve().parents:
            raise DocsError(f"source {name!r}: {rel} is a symlink or resolves outside the clone: refused")
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="ignore")
        if len(text.strip()) <= 50:
            continue
        sha = hashlib.sha256(raw).hexdigest()
        for i, chunk in enumerate(chunk_text(text, max_size)):
            ids.append(re.sub(r"[^a-zA-Z0-9_.-]", "_", f"{name}_{rel}_{i}")[:200])
            docs.append(chunk)
            metas.append({"source": name, "file": rel, "source_url": f"{url}/blob/{commit}/{rel}",
                          "source_sha256": sha, "chunk_index": i})
    return ids, docs, metas
