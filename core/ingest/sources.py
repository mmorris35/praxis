"""The source registry: one ingest path, many source types (XOS C2a; design xos-sources-design-v2, Bilby key cedb8613).

A vertical lists its sources in verticals/<id>/sources.tsv, one row each:
name, url, licence, type, file (relative to the repo root), optional collection, notes.
`praxis ingest vertical <id>` gives each row to the adapter registered for its `type`, and every chunk is written
through guard.replace_chunks (G1 refuses a chunk without source_url). No adapter touches the store.

Built-in types live here. Third-party types come from the entry-point group "praxis.sources", but ONLY from
distributions named in the deployment's allow-list (--allow-plugin / PRAXIS_SOURCE_PLUGINS); an entry point from
any other distribution is refused by name. Plugins load only here, in the ingest CLI; the serving gateway never
imports this module. Everything else that could go quietly wrong is refused by name instead:
an unknown type, a plugin that fails to load, a plugin for another API version, a plugin that shadows a built-in
or another plugin, a vertical that requires an overlay ingested without one, and a row whose licence is
"unconfirmed" (unless --allow-unconfirmed).
"""

import csv
import os
from pathlib import Path

API = 1
ENTRY_POINT_GROUP = "praxis.sources"
PLUGIN_ENV = "PRAXIS_SOURCE_PLUGINS"
REQUIRED_COLUMNS = ("name", "url", "licence", "type")
ROOT = Path(__file__).resolve().parents[2]


class SourceError(ValueError):
    """A refusal, naming what was refused and why."""


class PdfSource:
    """type: pdf. file = a PDF; url = its official URL (#page=N is added per chunk)."""
    api = API
    name = "pdf"

    def check(self, row: dict):
        f = (row.get("file") or "").strip()
        path = (ROOT / f).resolve()
        if not f or not path.is_file() or ROOT not in path.parents:
            raise SourceError(f"source {row['name']!r}: type pdf needs `file`, a PDF inside the repo; "
                              f"got {f or 'nothing'!r} (skip it with --skip {row['name']})")

    def chunks(self, row: dict, ctx: dict):
        from core.ingest.pdf import pdf_chunks
        return pdf_chunks(ROOT / row["file"], ctx["collection"], row["url"], ctx.get("chunking"), row["name"])
    # Contract (api 1): chunks(row, ctx) -> (ids, documents, metadatas); every chunk's metadata source == row name.


class OscalSource:
    """An OSCAL catalog (JSON) inside the repo: one chunk per control. Optional column `ids`: blank or
    "normalized" (03.01.01 -> 3.1.1), or "published" (the catalog's own sort-ids)."""
    api = API
    name = "oscal"

    def check(self, row: dict) -> None:
        f = (row.get("file") or "").strip()
        path = (ROOT / f).resolve() if f else None
        if not path or path.suffix.lower() != ".json" or not path.is_file() or ROOT not in path.parents:
            raise SourceError(f"source {row['name']!r}: type oscal needs `file`, an OSCAL JSON inside the repo; "
                              f"got {f or 'nothing'!r} (skip it with --skip {row['name']})")
        if (row.get("ids") or "").strip() not in ("", "normalized", "published"):
            raise SourceError(f"source {row['name']!r}: ids must be blank, normalized or published; "
                              f"got {row['ids']!r}")

    def chunks(self, row: dict, ctx: dict):
        from core.ingest.oscal import oscal_chunks
        return oscal_chunks(ROOT / row["file"], row["name"], row["url"], (row.get("ids") or "").strip())


class DocsSource:
    """A git repository's docs at one pinned commit (core/ingest/docs.py): one chunk per header section. Columns:
    url (the repo), commit (40-hex), paths (comma-separated dirs), ext (default .md), chunk_max (default 2000).
    The clone comes from `praxis ingest fetch`; ingest itself never fetches."""
    api = API
    name = "docs"

    def check(self, row: dict) -> None:
        from core.ingest import docs
        try:
            docs.check(row)
        except docs.DocsError as e:
            raise SourceError(str(e)) from None

    def chunks(self, row: dict, ctx: dict):
        from core.ingest import docs
        try:
            return docs.docs_chunks(row, docs.check(row))
        except docs.DocsError as e:
            raise SourceError(str(e)) from None


BUILTINS = {"pdf": PdfSource(), "oscal": OscalSource(), "docs": DocsSource()}


def _allowed(extra: tuple = ()) -> set:
    env = [d.strip() for d in os.environ.get(PLUGIN_ENV, "").split(",") if d.strip()]
    return set(env) | set(extra)


def registry(allow_plugins: tuple = ()) -> dict:
    """{type: adapter}: the built-ins plus plugins from allow-listed distributions only."""
    from importlib.metadata import entry_points
    allowed = _allowed(allow_plugins)
    adapters = dict(BUILTINS)
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        dist = ep.dist.name if getattr(ep, "dist", None) else None
        if dist not in allowed:
            raise SourceError(f"source plugin {ep.name!r} from distribution {dist!r} is not allow-listed "
                              f"({PLUGIN_ENV} / --allow-plugin): refused")
        try:
            obj = ep.load()
            adapter = obj() if isinstance(obj, type) else obj
        except Exception as e:
            raise SourceError(f"source plugin {ep.name!r} from {dist!r} failed to load: {e}") from None
        if getattr(adapter, "api", None) != API:
            raise SourceError(f"source plugin {ep.name!r} from {dist!r} is for api {getattr(adapter, 'api', None)!r}, "
                              f"this praxis speaks api {API}: refused")
        name = getattr(adapter, "name", ep.name)
        if name in adapters:
            raise SourceError(f"source plugin {ep.name!r} from {dist!r} would shadow source type {name!r}: refused")
        adapters[name] = adapter
    return adapters


def read_rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    for r in rows:
        missing = [c for c in REQUIRED_COLUMNS if not (r.get(c) or "").strip()]
        if missing:
            raise SourceError(f"{path}: row {r.get('name')!r} is missing {', '.join(missing)}")
    return rows


def _refuse_duplicates(tagged: list[tuple[Path, dict]]) -> None:
    """A row's name is its replace scope, so a reused name would make the second row silently replace the first's
    chunks; one file under two rows gives both the same chunk ids (Bilby B2). Both refused across every file,
    skipped rows included, before anything is written."""
    for key, label in (("name", "name"), ("file", "file")):
        seen = {}
        for f, r in tagged:
            value = (r.get(key) or "").strip()
            if not value:
                continue
            value = str((ROOT / value).resolve()) if key == "file" else value
            if value in seen:
                (f0, r0) = seen[value]
                raise SourceError(f"duplicate source {label} {r.get(key).strip()!r}: row {r0['name']!r} in {f0} and "
                                  f"row {r['name']!r} in {f}: refused, so one row never replaces another's chunks")
            seen[value] = (f, r)


def fetch_rows(vertical: str, extra: list = (), skip: tuple = ()) -> list[dict]:
    """The vertical's `docs` rows (sources.tsv + overlays), duplicates refused, for `praxis ingest fetch`."""
    vdir = ROOT / "verticals" / vertical
    tagged = [(f, r) for f in [vdir / "sources.tsv"] + [Path(p) for p in extra] for r in read_rows(f)]
    _refuse_duplicates(tagged)
    return [r for _, r in tagged if r["type"] == "docs" and r["name"] not in skip]


def plan(vertical: str, extra: list = (), allow_plugins: tuple = (), skip: tuple = (),
         allow_unconfirmed: bool = False, public_only: bool = False) -> list[tuple[dict, object]]:
    """[(row, adapter)] for a vertical, every refusal raised before anything is written. A vertical that declares
    ingest.requires_overlay needs overlay rows (an overlay with none is no overlay), or public_only, said on
    purpose; never both."""
    import yaml
    vdir = ROOT / "verticals" / vertical
    cfg = yaml.safe_load((vdir / "gateway.yaml").read_text(encoding="utf-8")) or {}
    if public_only and extra:
        raise SourceError("--public-only and --extra together: a build is public-only or it has an overlay; refused")
    files = [vdir / "sources.tsv"] + [Path(p) for p in extra]
    tagged = [(f, r) for f in files for r in read_rows(f)]
    if (cfg.get("ingest") or {}).get("requires_overlay") and not public_only:
        if not extra:
            raise SourceError(f"vertical {vertical!r} requires a source overlay (ingest.requires_overlay) and none "
                              f"was given (--extra): refused, so a partial store is never built silently; "
                              f"--public-only builds the public rows alone, on purpose")
        if not any(f != files[0] for f, _ in tagged):
            raise SourceError(f"vertical {vertical!r} requires a source overlay, and the overlay given has no rows "
                              f"({', '.join(str(p) for p in extra)}): an empty overlay is no overlay; refused")
    _refuse_duplicates(tagged)
    rows = [r for _, r in tagged]
    adapters = registry(allow_plugins)
    out = []
    for r in rows:
        if r["name"] in skip:
            continue
        if r["type"] not in adapters:
            raise SourceError(f"source {r['name']!r}: no adapter for type {r['type']!r} "
                              f"(known: {', '.join(sorted(adapters))}): refused")
        if r["licence"].strip().lower().startswith("unconfirmed") and not allow_unconfirmed:
            raise SourceError(f"source {r['name']!r}: licence is unconfirmed ({r['licence']!r}); confirm it, "
                              f"skip it (--skip {r['name']}) or pass --allow-unconfirmed")
        check = getattr(adapters[r["type"]], "check", None)
        if check:
            check(r)  # an adapter's own row checks, before anything is written
        out.append((r, adapters[r["type"]]))
    return out


def ingest_vertical(vertical: str, open_collection, primary: str, chunking: dict | None, progress=None,
                    **kw) -> list[tuple[str, int]]:
    """Plan (all refusals first), then write each row through guard.replace_chunks, scoped to the row's name (the
    writer decides what is replaced, never the adapter). Returns [(name, chunks)]; progress(k, n, name, chunks)."""
    from core.ingest.guard import replace_chunks
    rows, done = plan(vertical, **kw), []
    for k, (row, adapter) in enumerate(rows, 1):
        collection = (row.get("collection") or "").strip() or primary
        ids, docs, metas = adapter.chunks(row, {"collection": collection, "chunking": chunking})
        done.append((row["name"], replace_chunks(open_collection(collection), row["name"], ids, docs, metas)))
        if progress:
            progress(k, len(rows), row["name"], done[-1][1])
    return done
